"""설계안 09의 검증 시나리오 D1~D4와 API 계약 예외 처리."""
import uuid

from app.learning import SERVABLE


def aid():
    return uuid.uuid4().hex


def answer_key(client):
    import json
    from app import db, config
    conn = db.connect()
    rows = conn.execute("SELECT id, choices_json FROM questions").fetchall()
    key = {}
    for r in rows:
        ch = json.loads(r["choices_json"])
        key[r["id"]] = {
            "right": next(c["id"] for c in ch if c["correct"]),
            "wrong": next(c["id"] for c in ch if not c["correct"]),
        }
    return key


def setup_user(c, uid="u1", level="beginner"):
    assert c.post("/users", json={"user_id": uid, "level": level}).status_code == 200


def attempt(c, qid, choice, purpose, uid="u1", now=None, attempt_id=None):
    body = {"user_id": uid, "question_id": qid, "choice_id": choice,
            "attempt_id": attempt_id or aid(), "purpose": purpose}
    if now:
        body["now"] = now
    return c.post("/attempts", json=body)


def test_d1_repeat_candidate_and_confirm(make_client):
    c = make_client()
    setup_user(c)
    k = answer_key(c)
    r1 = attempt(c, "Q-T01-PRE-1", k["Q-T01-PRE-1"]["wrong"], "pre").json()
    assert r1["is_correct"] is False and r1["chosen_tag"] == "T01"
    assert r1["repeat_candidate"] is False
    # 같은 문항을 또 틀려도 서로 다른 문항이 아니므로 후보 아님
    r1b = attempt(c, "Q-T01-PRE-1", k["Q-T01-PRE-1"]["wrong"], "pre").json()
    assert r1b["repeat_candidate"] is False
    r2 = attempt(c, "Q-T01-PRE-2", k["Q-T01-PRE-2"]["wrong"], "pre").json()
    assert r2["repeat_candidate"] is True and r2["state_change"] == "candidate"
    assert r2["confirm_available"] is True
    q = c.get("/questions", params={"user_id": "u1", "tag": "T01", "purpose": "confirm"}).json()
    assert q["items"][0]["question_id"] == "Q-T01-CONFIRM-1"
    assert "correct" not in q["items"][0]["choices"][0]
    r3 = attempt(c, "Q-T01-CONFIRM-1", k["Q-T01-CONFIRM-1"]["wrong"], "confirm").json()
    assert r3["state_change"] == "confirmed" and r3["tag_state"]["state"] == "confirmed"


def test_d1_confirm_correct_releases(make_client):
    c = make_client()
    setup_user(c)
    k = answer_key(c)
    attempt(c, "Q-T03-PRE-1", k["Q-T03-PRE-1"]["wrong"], "pre")
    attempt(c, "Q-T03-PRE-2", k["Q-T03-PRE-2"]["wrong"], "pre")
    r = attempt(c, "Q-T03-CONFIRM-1", k["Q-T03-CONFIRM-1"]["right"], "confirm").json()
    assert r["state_change"] == "released"
    assert r["tag_state"]["wrong_count"] == 0


def test_d2_explanation_ok_with_source(make_client):
    from tests.conftest import FakeLLM
    c = make_client(FakeLLM())
    setup_user(c)
    k = answer_key(c)
    a = aid()
    attempt(c, "Q-T02-PRE-2", k["Q-T02-PRE-2"]["wrong"], "pre", attempt_id=a)
    r = c.post("/ask", json={"user_id": "u1", "attempt_id": a}).json()
    assert r["status"] == "ok", r
    assert r["citations"] and r["citations"][0]["doc_id"].startswith("D-T02")
    assert all(e["doc_id"].startswith("D-T02") for e in r["evidence"])
    r2 = c.post("/ask", json={"user_id": "u1", "attempt_id": a}).json()
    assert r2["cached"] is True


def test_d2_no_evidence_needs_review(make_client):
    from tests.conftest import FakeLLM
    llm = FakeLLM()
    c = make_client(llm)
    setup_user(c)
    r = c.post("/ask", json={"user_id": "u1",
                             "question": "Quantum chromodynamics gluon confinement lattice"}).json()
    assert r["status"] == "needs_review" and r["reason"] == "no_evidence"
    assert llm.calls == 0


def test_d2_bad_quote_and_judge_fail_and_outage(make_client):
    from tests.conftest import FakeLLM
    for llm, expect in [(FakeLLM(bad_quote=True), "quote_mismatch"),
                        (FakeLLM(judge_ok=False), "semantic_mismatch"),
                        (FakeLLM(fail=True), "api_error")]:
        c = make_client(llm)
        setup_user(c)
        k = answer_key(c)
        a = aid()
        attempt(c, "Q-T04-PRE-1", k["Q-T04-PRE-1"]["wrong"], "pre", attempt_id=a)
        r = c.post("/ask", json={"user_id": "u1", "attempt_id": a, "level": "intermediate"}).json()
        assert r["reason"].startswith(expect), r
        assert r["explanation"] is None
        assert r["status"] == ("error" if expect == "api_error" else "needs_review")
        # 채점·복습 기록은 유지
        s = c.get("/users/u1/summary").json()
        assert any(t["review"] for t in s["tags"] if t["id"] == "T04")


def test_d2_without_llm_reports_error(make_client):
    c = make_client(None)
    setup_user(c)
    k = answer_key(c)
    a = aid()
    attempt(c, "Q-T04-PRE-1", k["Q-T04-PRE-1"]["wrong"], "pre", attempt_id=a)
    r = c.post("/ask", json={"user_id": "u1", "attempt_id": a}).json()
    assert r["status"] == "error" and r["reason"] == "llm_unavailable"
    assert r["evidence"]


def test_d3_isomorphic_practice_no_eval_leak(make_client):
    c = make_client()
    setup_user(c)
    k = answer_key(c)
    q = c.get("/questions", params={"user_id": "u1", "tag": "T03", "purpose": "practice"}).json()
    ids = [i["question_id"] for i in q["items"]]
    assert ids and all("-PRACTICE-" in i for i in ids)
    r = attempt(c, ids[0], k[ids[0]]["right"], "practice").json()
    assert r["is_correct"] is True
    q2 = c.get("/questions", params={"user_id": "u1", "tag": "T03", "purpose": "practice"}).json()
    assert ids[0] not in [i["question_id"] for i in q2["items"]]
    for i in q2["items"]:
        attempt(c, i["question_id"], k[i["question_id"]]["right"], "practice")
    q3 = c.get("/questions", params={"user_id": "u1", "tag": "T03", "purpose": "practice"}).json()
    assert q3["available"] is False and q3["message"]
    # 평가 문항을 연습 용도로 제출하면 거부
    assert attempt(c, "Q-T03-POST-1", k["Q-T03-POST-1"]["right"], "practice").status_code == 422


def test_d4_fixed_schedule(make_client):
    c = make_client()
    setup_user(c)
    k = answer_key(c)
    day = lambda d: f"2026-12-{d:02d}T10:00:00+09:00"
    attempt(c, "Q-T04-PRE-2", k["Q-T04-PRE-2"]["wrong"], "pre", now=day(10))
    rv = c.get("/reviews", params={"user_id": "u1", "now": day(10)}).json()
    assert len(rv["due"]) == 1 and rv["due"][0]["stage"] == 0
    q = rv["due"][0]["question"]["question_id"]
    assert q == "Q-T04-REVIEW-1"
    r = attempt(c, q, k[q]["right"], "review", now=day(10)).json()
    assert r["review"]["stage"] == 1 and r["review"]["due_at"].startswith("2026-12-11")
    assert c.get("/reviews", params={"user_id": "u1", "now": day(10)}).json()["due"] == []
    # 1일 후: 정답 → 다음은 +2일 (3일차)
    rv = c.get("/reviews", params={"user_id": "u1", "now": day(11)}).json()
    q = rv["due"][0]["question"]["question_id"]
    r = attempt(c, q, k[q]["right"], "review", now=day(11)).json()
    assert r["review"]["stage"] == 2 and r["review"]["due_at"].startswith("2026-12-13")
    # 3일차 오답 → 당일 단계 재등록
    rv = c.get("/reviews", params={"user_id": "u1", "now": day(13)}).json()
    q = rv["due"][0]["question"]["question_id"]
    r = attempt(c, q, k[q]["wrong"], "review", now=day(13)).json()
    assert r["review"]["stage"] == 0 and r["review"]["due_at"].startswith("2026-12-13")
    # 문항이 떨어지면 기존 연습 문항 재사용 표시
    rv = c.get("/reviews", params={"user_id": "u1", "now": day(13)}).json()
    assert rv["due"][0]["question"] is not None and rv["due"][0]["reused"] is True
    # 정상 진행: 0 → 1 → 3 → 7일 후 완료
    for d, stage_after in [(13, 1), (14, 2), (16, 3), (20, 4)]:
        rv = c.get("/reviews", params={"user_id": "u1", "now": day(d)}).json()
        q = rv["due"][0]["question"]["question_id"]
        r = attempt(c, q, k[q]["right"], "review", now=day(d)).json()
        assert r["review"]["stage"] == stage_after
    assert r["review"]["status"] == "done"
    assert c.get("/users/u1/summary").json()["reviews_done"] == 1


def test_d4_daily_max_three(make_client):
    c = make_client()
    setup_user(c)
    k = answer_key(c)
    for t in ("T01", "T02", "T03", "T04"):
        q = f"Q-{t}-PRE-1"
        attempt(c, q, k[q]["wrong"], "pre")
    rv = c.get("/reviews", params={"user_id": "u1"}).json()
    assert len(rv["due"]) == 3 and rv["due_total"] == 4


def test_contract_errors_and_idempotency(make_client):
    c = make_client()
    setup_user(c)
    k = answer_key(c)
    assert attempt(c, "Q-NOPE", "a", "pre").status_code == 404
    assert attempt(c, "Q-T01-PRE-1", "z", "pre").status_code == 422
    assert attempt(c, "Q-T01-PRE-1", "a", "pre", uid="ghost").status_code == 404
    assert attempt(c, "Q-T01-PRE-1", "a", "bogus").status_code == 422
    a = aid()
    r1 = attempt(c, "Q-T01-PRE-1", k["Q-T01-PRE-1"]["wrong"], "pre", attempt_id=a).json()
    r2 = attempt(c, "Q-T01-PRE-1", k["Q-T01-PRE-1"]["wrong"], "pre", attempt_id=a).json()
    assert r2["duplicate"] is True and r2["is_correct"] == r1["is_correct"]
    s = c.get("/users/u1/summary").json()
    assert len(s["recent_attempts"]) == 1
    assert c.get("/reviews", params={"user_id": "ghost"}).status_code == 404


def test_assessment_result_and_dashboard(make_client):
    c = make_client()
    setup_user(c)
    k = answer_key(c)
    pre = c.get("/questions", params={"user_id": "u1", "purpose": "pre"}).json()["items"]
    post = c.get("/questions", params={"user_id": "u1", "purpose": "post"}).json()["items"]
    assert len(pre) == 8 and len(post) == 8
    # 사전: T01·T02 개념만 맞힘 → 4/8 (T03·T04 오답)
    for q in pre:
        ok = q["tag"] in ("T01", "T02")
        attempt(c, q["question_id"], k[q["question_id"]]["right" if ok else "wrong"], "pre")
    r = c.get("/users/u1/assessment", params={"purpose": "pre"}).json()
    assert r["complete"] and r["correct"] == 4 and r["score"] == 50.0
    assert r["improvement"] is None and r["post"]["answered"] == 0  # 사후 미평가
    assert all(t["diff"] is None for t in r["tags"])
    assert [w["tag"] for w in r["remaining_weak"]] == ["T03", "T04"]
    assert all(w["review_scheduled"] for w in r["remaining_weak"])
    # 사후: T04 한 문항만 틀림 → 7/8
    wrong_once = next(q["question_id"] for q in post if q["tag"] == "T04")
    for i, q in enumerate(post):
        attempt(c, q["question_id"], k[q["question_id"]]["wrong" if q["question_id"] == wrong_once else "right"], "post")
        if i == 3:
            # 사후 평가를 다 마치기 전에는 개선 정도를 계산하지 않음(미평가)
            mid = c.get("/users/u1/assessment", params={"purpose": "post"}).json()
            assert mid["complete"] is False and mid["post"]["answered"] == 4
            assert mid["improvement"] is None and mid["improved_questions"] is None
            assert all(t["diff"] is None for t in mid["tags"] if not t["post"]["complete"])
    # 같은 문항을 다시 풀어도 평가 정답률은 첫 풀이만 센다
    attempt(c, wrong_once, k[wrong_once]["right"], "post")
    r = c.get("/users/u1/assessment", params={"purpose": "post"}).json()
    assert r["correct"] == 7 and r["score"] == 87.5
    assert r["improvement"] == 37.5 and r["improved_questions"] == 3
    t = {x["tag"]: x for x in r["tags"]}
    assert t["T03"]["diff"] == 100.0 and t["T04"]["diff"] == 50.0 and t["T01"]["diff"] == 0.0
    assert [w["tag"] for w in r["remaining_weak"]] == ["T04"]
    assert c.get("/users/u1/assessment", params={"purpose": "x"}).status_code == 422

    d = c.get("/users/u1/dashboard").json()
    assert d["total_attempts"] == 17 and d["correct"] == 12 and d["accuracy"] == 70.6
    assert d["avg_seconds"] is None  # 테스트는 풀이 시간을 보내지 않음
    weak = {w["tag"]: w["wrong_count"] for w in d["weak_tags"]}
    assert set(weak) <= {"T01", "T02", "T03", "T04"} and sum(weak.values()) <= 5
    assert d["today_review"]["done"] == 0 and d["today_review"]["remaining"] == 2
    # 복습 1문항 풀면 완료율 반영
    due = c.get("/reviews", params={"user_id": "u1"}).json()["due"][0]
    attempt(c, due["question"]["question_id"], k[due["question"]["question_id"]]["right"], "review")
    tr = c.get("/users/u1/dashboard").json()["today_review"]
    assert tr["done"] == 1 and tr["remaining"] == 1 and tr["rate"] == 50.0
    assert c.get("/users/nobody/dashboard").status_code == 404
