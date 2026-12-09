"""C2/F2 근거 기반 해설: 검색 → 생성 → 검사 → 반환.

검증 절차
 ① 인용한 근거 ID가 이번 검색 결과이자 실제 저장소에 있는지 코드로 검사
 ② 인용문이 원문에 그대로 있는지 코드로 검사
 ③ 설명이 근거와 의미상 일치하는지 LLM 판정 (사람 평가로 보완)
하나라도 실패하면 확정 설명을 보류하고 needs_review를 반환한다.
API 실패 시 error를 반환하되, 채점·복습 기록은 /attempts에서 이미 저장되어 있다.
"""
import hashlib
import json
import re
import time
from typing import Optional

from . import config
from .clock import iso
from .learning import ApiError, get_question, get_user
from .llm import LLMError, Usage, cost_usd

LEVEL_GUIDE = {
    "beginner": "초급 학습자: 문법 용어를 최소화하고 짧은 문장 3~4개로 설명한다. 쉬운 예문 1개.",
    "intermediate": "중급 학습자: 문법 용어(현재완료, 수일치 등)를 써도 되며, 왜 틀렸는지와 구별 기준을 4~6문장으로 설명한다. 예문 1개.",
}

GEN_SYSTEM = """너는 한국인 영어 학습자를 돕는 문법 튜터다.
반드시 아래 [근거] 안의 내용만 사용해 한국어로 설명한다. 근거에 없는 규칙을 지어내지 않는다.
학습자가 고른 오답이 왜 틀렸는지, 정답을 고르는 기준이 무엇인지 설명한다.
인용(quote)은 근거 원문에서 한 문장을 글자 그대로 복사한다.
근거만으로 설명할 수 없으면 insufficient를 true로 한다.
JSON으로만 답한다: {"explanation": str, "example": str, "citations": [{"doc_id": str, "quote": str}], "insufficient": bool}"""

JUDGE_SYSTEM = """너는 문법 해설 검수자다. [설명]의 모든 문법 주장이 [근거]로 뒷받침되는지 판정한다.
근거와 모순되거나 근거에 없는 규칙을 단정하면 supported=false.
JSON으로만 답한다: {"supported": bool, "reason": str}"""

NO_RAG_SYSTEM = """너는 한국인 영어 학습자를 돕는 문법 튜터다. 학습자가 고른 오답이 왜 틀렸는지 한국어로 설명한다.
JSON으로만 답한다: {"explanation": str, "example": str}"""


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _build_context(conn, user_id: str, attempt_id: Optional[str], question: Optional[str]):
    if attempt_id:
        a = conn.execute("SELECT * FROM attempts WHERE attempt_id=? AND user_id=?",
                         (attempt_id, user_id)).fetchone()
        if not a:
            raise ApiError(404, "unknown_attempt", "해당 사용자의 풀이 기록이 없습니다")
        q = get_question(conn, a["question_id"])
        chosen = next(c for c in q["choices"] if c["id"] == a["choice_id"])
        correct = next(c for c in q["choices"] if c["correct"])
        tag = conn.execute("SELECT * FROM tags WHERE id=?", (q["tag"],)).fetchone()
        prompt = (f"문항: {q['stem']}\n학습자 선택: {chosen['text']}"
                  f" ({'정답' if chosen['correct'] else '오답'})\n정답: {correct['text']}\n"
                  f"오개념 태그: {tag['id']} {tag['name']} ({tag['short']})")
        query = f"{tag['name']} {tag['short']} {q['stem'].replace('___', chosen['text'])} {chosen['text']} {correct['text']}"
        key_src = f"q={q['id']}|c={chosen['id']}"
        return prompt, query, [q["tag"]], key_src
    if question and question.strip():
        text = question.strip()[:500]
        return f"학습자 질문: {text}", text, None, f"free={text}"
    raise ApiError(422, "missing_input", "attempt_id 또는 question 중 하나가 필요합니다")


def explain(conn, *, llm, retriever, user_id: str, attempt_id: Optional[str],
            question: Optional[str], level: Optional[str], mode: str = "rag") -> dict:
    t0 = time.monotonic()
    user = get_user(conn, user_id)
    level = level or user["level"]
    if level not in LEVEL_GUIDE:
        raise ApiError(422, "invalid_level", "level은 beginner 또는 intermediate입니다")
    if mode not in ("rag", "no_rag"):
        raise ApiError(422, "invalid_mode", "mode는 rag 또는 no_rag입니다")
    prompt, query, scope, key_src = _build_context(conn, user_id, attempt_id, question)

    usage = Usage()
    embed_tokens = 0
    result: dict = {"level": level, "mode": mode, "explanation": None, "example": None,
                    "citations": [], "evidence": [], "reason": None, "cached": False,
                    "model": getattr(llm, "model", None)}

    def finish(status: str, reason: Optional[str] = None, draft: Optional[dict] = None):
        result["status"], result["reason"] = status, reason
        latency = int((time.monotonic() - t0) * 1000)
        cost = cost_usd(usage, embed_tokens)
        result["latency_ms"], result["cost_usd"] = latency, round(cost, 6)
        result["usage"] = {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
                           "embed_tokens": embed_tokens}
        now = iso(_now())
        conn.execute(
            "INSERT INTO explanations(user_id, attempt_id, level, mode, status, body_json, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (user_id, attempt_id, level, mode, status,
             json.dumps({"result": result, "draft": draft}, ensure_ascii=False), now))
        conn.execute(
            "INSERT INTO run_logs(endpoint, status, latency_ms, model, input_tokens, output_tokens,"
            " embed_tokens, cost_usd, detail, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("/ask", status, latency, result["model"], usage.input_tokens, usage.output_tokens,
             embed_tokens, cost, reason, now))
        return result

    # 1) 검색
    hits = []
    if mode == "rag":
        try:
            hits, embed_tokens = retriever.search(query, tags=scope)
        except Exception as e:
            return finish("error", f"search_failed: {type(e).__name__}")
        result["evidence"] = [{"doc_id": h.doc.id, "title": h.doc.title, "score": round(h.score, 3)}
                              for h in hits]
        if not hits:
            return finish("needs_review", "no_evidence")

    # 캐시: 문항/선택/태그 범위/수준/자료 버전/모델 기준
    cache_key = hashlib.sha256(
        f"{key_src}|{level}|{mode}|{retriever.version}|{result['model']}".encode()).hexdigest()
    cached = conn.execute("SELECT value_json FROM llm_cache WHERE cache_key=?", (cache_key,)).fetchone()
    if cached:
        result.update(json.loads(cached["value_json"]))
        result["cached"] = True
        return finish("ok")

    if llm is None:
        return finish("error", "llm_unavailable")

    # 2) 생성
    if mode == "no_rag":  # M2 비교 실험용 기준선 (검증 없음, 화면에서는 쓰지 않음)
        try:
            data, u = llm.complete_json(NO_RAG_SYSTEM, f"{LEVEL_GUIDE[level]}\n\n{prompt}")
        except LLMError as e:
            return finish("error", f"api_error: {e}")
        usage.input_tokens += u.input_tokens; usage.output_tokens += u.output_tokens
        result["explanation"], result["example"] = data.get("explanation"), data.get("example")
        return finish("unverified")

    evidence_text = "\n\n".join(f"[{h.doc.id}] {h.doc.title}\n{h.doc.text}" for h in hits)
    user_msg = f"{LEVEL_GUIDE[level]}\n\n{prompt}\n\n[근거]\n{evidence_text}"
    try:
        draft, u = llm.complete_json(GEN_SYSTEM, user_msg)
    except LLMError as e:
        return finish("error", f"api_error: {e}")
    usage.input_tokens += u.input_tokens; usage.output_tokens += u.output_tokens

    if draft.get("insufficient") or not draft.get("explanation"):
        return finish("needs_review", "model_reported_insufficient", draft)

    # 3) 검사 ①②
    hit_ids = {h.doc.id for h in hits}
    citations = draft.get("citations") or []
    if not citations:
        return finish("needs_review", "no_citation", draft)
    checked = []
    for c in citations:
        doc_id, quote = c.get("doc_id"), _norm(c.get("quote") or "")
        doc = retriever.by_id.get(doc_id)
        if doc_id not in hit_ids or doc is None:
            return finish("needs_review", f"unknown_source:{doc_id}", draft)
        if not quote or quote not in _norm(doc.text):
            return finish("needs_review", f"quote_mismatch:{doc_id}", draft)
        checked.append({"doc_id": doc_id, "title": doc.title, "quote": quote})

    # 검사 ③ 의미 일치 (LLM 판정 보조)
    cited_text = "\n\n".join(f"[{d}] {retriever.by_id[d].text}" for d in {c['doc_id'] for c in checked})
    try:
        verdict, u = llm.complete_json(
            JUDGE_SYSTEM,
            f"[근거]\n{cited_text}\n\n[설명]\n{draft['explanation']}\n예문: {draft.get('example', '')}")
    except LLMError as e:
        return finish("error", f"api_error(judge): {e}", draft)
    usage.input_tokens += u.input_tokens; usage.output_tokens += u.output_tokens
    if not verdict.get("supported"):
        return finish("needs_review", f"semantic_mismatch: {verdict.get('reason', '')}"[:300], draft)

    result["explanation"], result["example"] = draft["explanation"], draft.get("example")
    result["citations"] = checked
    conn.execute("INSERT OR REPLACE INTO llm_cache(cache_key, value_json, created_at) VALUES (?,?,?)",
                 (cache_key, json.dumps({"explanation": result["explanation"],
                                         "example": result["example"],
                                         "citations": checked}, ensure_ascii=False), iso(_now())))
    return finish("ok")


def _now():
    from .clock import resolve_now
    return resolve_now(None)
