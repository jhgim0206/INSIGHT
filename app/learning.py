"""규칙 기반 학습 로직.

C1/F1 태그 분석: 채점, 태그 누적, 반복 후보, 확인 질문 결과 반영
C3/F3 동형 문항: 검수 문항 조회 (정답 정보 제외, 평가 문항 누출 방지)
C4/F4 복습 관리: 당일·1·3·7일 고정 일정, 기한 도래 문항 최대 3개
정답·태그·일정은 모두 이 코드와 DB가 결정한다. LLM은 관여하지 않는다.
"""
import json
import sqlite3
from datetime import datetime, timedelta
from typing import Optional

from . import config
from .clock import iso, parse

PURPOSES = {"pre", "post", "confirm", "review", "practice"}
# 연습 요청에서 꺼낼 수 있는 문항. 사전·사후 평가 문항은 절대 섞지 않는다.
SERVABLE = {
    "pre": {"pre"},
    "post": {"post"},
    "confirm": {"confirm"},
    "practice": {"practice"},
    "review": {"review", "practice"},
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


# ---------- 공통 조회 ----------

def get_user(conn, user_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        raise ApiError(404, "unknown_user", f"등록되지 않은 사용자 ID입니다: {user_id}")
    return row


def upsert_user(conn, user_id: str, level: str, now: datetime) -> dict:
    user_id = user_id.strip()
    if not user_id or len(user_id) > 40:
        raise ApiError(422, "invalid_user_id", "사용자 ID는 1~40자로 입력해 주세요")
    if level not in ("beginner", "intermediate"):
        raise ApiError(422, "invalid_level", "학습 수준은 beginner 또는 intermediate입니다")
    conn.execute(
        "INSERT INTO users(user_id, level, created_at) VALUES (?,?,?)"
        " ON CONFLICT(user_id) DO UPDATE SET level=excluded.level",
        (user_id, level, iso(now)),
    )
    return {"user_id": user_id, "level": level}


def get_question(conn, question_id: str) -> dict:
    row = conn.execute("SELECT * FROM questions WHERE id=?", (question_id,)).fetchone()
    if not row:
        raise ApiError(404, "unknown_question", f"존재하지 않는 문항입니다: {question_id}")
    q = dict(row)
    q["choices"] = json.loads(q.pop("choices_json"))
    return q


def public_question(q: dict) -> dict:
    """정답·선택지 태그를 뺀 문항."""
    return {
        "question_id": q["id"],
        "tag": q["tag"],
        "purpose": q["purpose"],
        "group": q["group_id"],
        "stem": q["stem"],
        "choices": [{"id": c["id"], "text": c["text"]} for c in q["choices"]],
    }


def tag_state(conn, user_id: str, tag: str, now: datetime) -> dict:
    row = conn.execute(
        "SELECT * FROM tag_states WHERE user_id=? AND tag=?", (user_id, tag)
    ).fetchone()
    if not row:
        conn.execute(
            "INSERT INTO tag_states(user_id, tag, state, count_since, updated_at) VALUES (?,?,?,?,?)",
            (user_id, tag, "none", "0000", iso(now)),
        )
        row = conn.execute(
            "SELECT * FROM tag_states WHERE user_id=? AND tag=?", (user_id, tag)
        ).fetchone()
    return dict(row)


def wrong_question_count(conn, user_id: str, tag: str, since: str) -> int:
    """서로 다른 문항에서 이 태그로 틀린 횟수 (확인 질문은 판정용이라 제외)."""
    return conn.execute(
        "SELECT COUNT(DISTINCT question_id) FROM attempts"
        " WHERE user_id=? AND choice_tag=? AND is_correct=0 AND purpose!='confirm' AND created_at>?",
        (user_id, tag, since),
    ).fetchone()[0]


# ---------- C1 / POST /attempts ----------

def record_attempt(conn, *, user_id, question_id, choice_id, attempt_id, purpose,
                   elapsed_ms: Optional[int], now: datetime) -> dict:
    existing = conn.execute(
        "SELECT response_json, user_id FROM attempts WHERE attempt_id=?", (attempt_id,)
    ).fetchone()
    if existing:
        if existing["user_id"] != user_id:
            raise ApiError(409, "attempt_conflict", "다른 사용자의 attempt_id입니다")
        resp = json.loads(existing["response_json"])
        resp["duplicate"] = True
        return resp

    if purpose not in PURPOSES:
        raise ApiError(422, "invalid_purpose", f"purpose는 {sorted(PURPOSES)} 중 하나입니다")
    get_user(conn, user_id)
    q = get_question(conn, question_id)
    if q["purpose"] not in SERVABLE[purpose]:
        raise ApiError(422, "purpose_mismatch",
                       f"{question_id}는 {purpose} 용도로 풀 수 없는 문항입니다")
    choice = next((c for c in q["choices"] if c["id"] == choice_id), None)
    if not choice:
        raise ApiError(422, "invalid_choice", f"선택지 {choice_id}가 문항에 없습니다")

    is_correct = bool(choice["correct"])
    choice_tag = None if is_correct else choice["tag"]
    tag = q["tag"]
    correct_id = next(c["id"] for c in q["choices"] if c["correct"])

    reused = 0
    if purpose == "review":
        solved_before = conn.execute(
            "SELECT 1 FROM attempts WHERE user_id=? AND question_id=? LIMIT 1", (user_id, question_id)
        ).fetchone()
        reused = 1 if solved_before else 0

    state = tag_state(conn, user_id, tag, now)
    conn.execute(
        "INSERT INTO attempts(attempt_id, user_id, question_id, choice_id, purpose, is_correct,"
        " choice_tag, question_tag, elapsed_ms, reused, created_at, response_json)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (attempt_id, user_id, question_id, choice_id, purpose, int(is_correct), choice_tag, tag,
         elapsed_ms, reused, iso(now), "{}"),
    )

    # 반복 후보 판정 / 확인 질문 결과 반영
    state_change = None
    if purpose == "confirm":
        if state["state"] == "candidate":
            if is_correct:
                _set_state(conn, user_id, tag, "released", now, reset_count=True)
                state_change = "released"
            else:
                _set_state(conn, user_id, tag, "confirmed", now)
                state_change = "confirmed"
    elif not is_correct and choice_tag:
        ts = tag_state(conn, user_id, choice_tag, now)
        n = wrong_question_count(conn, user_id, choice_tag, ts["count_since"])
        if n >= config.REPEAT_THRESHOLD and ts["state"] in ("none", "released"):
            _set_state(conn, user_id, choice_tag, "candidate", now)
            state_change = "candidate"

    # 복습 일정 (C4)
    review = None
    if purpose == "review":
        review = _apply_review_result(conn, user_id, tag, is_correct, now)
    elif not is_correct and purpose in ("pre", "practice", "confirm"):
        review = _ensure_review(conn, user_id, tag, now)
    else:
        review = _active_review(conn, user_id, tag)

    final_state = tag_state(conn, user_id, tag, now)
    resp = {
        "attempt_id": attempt_id,
        "question_id": question_id,
        "purpose": purpose,
        "is_correct": is_correct,
        "correct_choice_id": correct_id,
        "chosen_tag": choice_tag,
        "question_tag": tag,
        "tag_state": {
            "tag": tag,
            "state": final_state["state"],
            "wrong_count": wrong_question_count(conn, user_id, tag, final_state["count_since"]),
        },
        "state_change": state_change,
        "repeat_candidate": final_state["state"] == "candidate",
        "confirm_available": final_state["state"] == "candidate" and _has_unsolved(
            conn, user_id, tag, "confirm"),
        "reused_question": bool(reused),
        "review": review,
        "duplicate": False,
    }
    conn.execute("UPDATE attempts SET response_json=? WHERE attempt_id=?",
                 (json.dumps(resp, ensure_ascii=False), attempt_id))
    return resp


def _set_state(conn, user_id, tag, state, now, reset_count=False):
    if reset_count:
        conn.execute(
            "UPDATE tag_states SET state=?, count_since=?, updated_at=? WHERE user_id=? AND tag=?",
            (state, iso(now), iso(now), user_id, tag))
    else:
        conn.execute("UPDATE tag_states SET state=?, updated_at=? WHERE user_id=? AND tag=?",
                     (state, iso(now), user_id, tag))


def _has_unsolved(conn, user_id, tag, purpose) -> bool:
    return conn.execute(
        "SELECT 1 FROM questions q WHERE q.tag=? AND q.purpose=? AND NOT EXISTS"
        " (SELECT 1 FROM attempts a WHERE a.user_id=? AND a.question_id=q.id) LIMIT 1",
        (tag, purpose, user_id)).fetchone() is not None


# ---------- C3 / GET /questions ----------

def next_questions(conn, *, user_id: str, tag: Optional[str], purpose: str) -> dict:
    if purpose not in PURPOSES:
        raise ApiError(422, "invalid_purpose", f"purpose는 {sorted(PURPOSES)} 중 하나입니다")
    get_user(conn, user_id)
    if tag and not conn.execute("SELECT 1 FROM tags WHERE id=?", (tag,)).fetchone():
        raise ApiError(404, "unknown_tag", f"존재하지 않는 태그입니다: {tag}")
    allowed = sorted(SERVABLE[purpose] if purpose != "review" else {"review"})
    sql = ("SELECT * FROM questions q WHERE q.purpose IN (%s)" % ",".join("?" * len(allowed)))
    params: list = list(allowed)
    if tag:
        sql += " AND q.tag=?"
        params.append(tag)
    sql += (" AND NOT EXISTS (SELECT 1 FROM attempts a WHERE a.user_id=? AND a.question_id=q.id)"
            " ORDER BY q.tag, q.id")
    params.append(user_id)
    rows = conn.execute(sql, params).fetchall()
    items = []
    for r in rows:
        q = dict(r)
        q["choices"] = json.loads(q.pop("choices_json"))
        items.append(public_question(q))
    return {
        "available": bool(items),
        "items": items,
        "message": None if items else "풀 수 있는 검수 문항이 더 없습니다",
    }


# ---------- C4 / 복습 ----------

def _active_review(conn, user_id, tag) -> Optional[dict]:
    row = conn.execute(
        "SELECT * FROM reviews WHERE user_id=? AND tag=? AND status='active'", (user_id, tag)
    ).fetchone()
    return dict(row) if row else None


def _ensure_review(conn, user_id, tag, now) -> dict:
    """오답 후 당일 복습 등록. 이미 진행 중이면 당일 단계로 되돌린다."""
    r = _active_review(conn, user_id, tag)
    if r:
        conn.execute(
            "UPDATE reviews SET stage=0, due_at=?, last_result='wrong_elsewhere', updated_at=?"
            " WHERE review_id=?", (iso(now), iso(now), r["review_id"]))
    else:
        conn.execute(
            "INSERT INTO reviews(user_id, tag, stage, due_at, status, created_at, updated_at)"
            " VALUES (?,?,0,?, 'active', ?, ?)", (user_id, tag, iso(now), iso(now), iso(now)))
    return _active_review(conn, user_id, tag)


def is_due(review: dict, now: datetime) -> bool:
    return parse(review["due_at"]).date() <= now.date()


def _apply_review_result(conn, user_id, tag, is_correct, now) -> Optional[dict]:
    r = _active_review(conn, user_id, tag)
    if not r or not is_due(r, now):
        return r  # 기한 전 복습은 기록만 하고 일정은 바꾸지 않음
    if is_correct:
        stage = r["stage"]
        if stage >= len(config.REVIEW_INTERVALS_DAYS):
            conn.execute("UPDATE reviews SET status='done', stage=?, last_result='correct',"
                         " updated_at=? WHERE review_id=?", (stage + 1, iso(now), r["review_id"]))
            row = conn.execute("SELECT * FROM reviews WHERE review_id=?", (r["review_id"],)).fetchone()
            return dict(row)
        due = now + timedelta(days=config.REVIEW_INTERVALS_DAYS[stage])
        conn.execute("UPDATE reviews SET stage=?, due_at=?, last_result='correct', updated_at=?"
                     " WHERE review_id=?", (stage + 1, iso(due), iso(now), r["review_id"]))
    else:
        conn.execute("UPDATE reviews SET stage=0, due_at=?, last_result='wrong', updated_at=?"
                     " WHERE review_id=?", (iso(now), iso(now), r["review_id"]))
    return _active_review(conn, user_id, tag)


def _pick_review_question(conn, user_id, tag, exclude: set) -> tuple[Optional[dict], bool]:
    """지연 복습 문항 → 안 푼 연습 문항 → 기존 연습 문항 재사용 순."""
    for purpose in ("review", "practice"):
        row = conn.execute(
            "SELECT * FROM questions q WHERE q.tag=? AND q.purpose=? AND NOT EXISTS"
            " (SELECT 1 FROM attempts a WHERE a.user_id=? AND a.question_id=q.id) ORDER BY q.id",
            (tag, purpose, user_id)).fetchall()
        for r in row:
            if r["id"] not in exclude:
                q = dict(r); q["choices"] = json.loads(q.pop("choices_json"))
                return q, False
    # 재사용: 가장 오래전에 푼 연습·복습 문항
    row = conn.execute(
        "SELECT q.*, MAX(a.created_at) AS last FROM questions q JOIN attempts a"
        " ON a.question_id=q.id AND a.user_id=? WHERE q.tag=? AND q.purpose IN ('practice','review')"
        " GROUP BY q.id ORDER BY last ASC", (user_id, tag)).fetchall()
    for r in row:
        if r["id"] not in exclude:
            q = dict(r); q.pop("last", None); q["choices"] = json.loads(q.pop("choices_json"))
            return q, True
    return None, False


def due_reviews(conn, *, user_id: str, now: datetime) -> dict:
    get_user(conn, user_id)
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM reviews WHERE user_id=? AND status='active' ORDER BY due_at", (user_id,))]
    wrong_freq = {
        r["question_tag"]: r["n"] for r in conn.execute(
            "SELECT question_tag, COUNT(*) AS n FROM attempts WHERE user_id=? AND is_correct=0"
            " GROUP BY question_tag", (user_id,))
    }
    due = [r for r in rows if is_due(r, now)]
    due.sort(key=lambda r: (r["due_at"], -wrong_freq.get(r["tag"], 0)))
    items, used = [], set()
    for r in due[: config.REVIEW_DAILY_MAX]:
        q, reused = _pick_review_question(conn, user_id, r["tag"], used)
        if q:
            used.add(q["id"])
        items.append({
            "review_id": r["review_id"], "tag": r["tag"], "stage": r["stage"],
            "due_at": r["due_at"], "question": public_question(q) if q else None,
            "reused": reused,
        })
    upcoming = [
        {"review_id": r["review_id"], "tag": r["tag"], "stage": r["stage"], "due_at": r["due_at"]}
        for r in rows if not is_due(r, now)
    ]
    return {
        "now": iso(now),
        "due": items,
        "due_total": len(due),
        "upcoming": upcoming,
        "message": None if items else "오늘 복습할 문제가 없습니다",
    }


# ---------- 기록 요약 ----------

def summary(conn, *, user_id: str, now: datetime) -> dict:
    user = dict(get_user(conn, user_id))
    tags = [dict(t) for t in conn.execute("SELECT * FROM tags ORDER BY id")]
    out_tags = []
    for t in tags:
        st = tag_state(conn, user_id, t["id"], now)
        acc = {}
        for p in ("pre", "post"):
            row = conn.execute(
                "SELECT COUNT(*) n, COALESCE(SUM(is_correct),0) c FROM attempts"
                " WHERE user_id=? AND question_tag=? AND purpose=?", (user_id, t["id"], p)).fetchone()
            acc[p] = {"answered": row["n"], "correct": row["c"]}
        out_tags.append({
            **t, "state": st["state"],
            "wrong_count": wrong_question_count(conn, user_id, t["id"], st["count_since"]),
            "accuracy": acc,
            "review": _active_review(conn, user_id, t["id"]),
        })
    recent = [dict(r) for r in conn.execute(
        "SELECT attempt_id, question_id, choice_id, purpose, is_correct, choice_tag, question_tag,"
        " elapsed_ms, reused, created_at FROM attempts WHERE user_id=? ORDER BY created_at DESC LIMIT 20",
        (user_id,))]
    done = conn.execute("SELECT COUNT(*) FROM reviews WHERE user_id=? AND status='done'",
                        (user_id,)).fetchone()[0]
    return {"user": user, "tags": out_tags, "recent_attempts": recent, "reviews_done": done}
