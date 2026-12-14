"""FastAPI 진입점. 화면(static)과 API를 함께 서빙한다.

실행: uvicorn app.main:app --reload  → http://127.0.0.1:8000
"""
import threading
from typing import Literal, Optional

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, db, learning, llm as llm_mod, rag, retrieval
from .clock import resolve_now
from .learning import ApiError


class State:
    conn = None
    llm = None
    retriever = None
    lock = threading.Lock()  # SQLite 단일 연결 직렬화 (로컬 시연 규모)


def create_app(llm=None, retriever=None, use_openai: bool = True) -> FastAPI:
    app = FastAPI(title="영어 문법 오개념 학습 MVP", version="0.1.0")
    st = State()
    st.conn = db.connect()
    db.init_db(st.conn)
    client = llm_mod.make_openai_client() if use_openai else None
    st.llm = llm if llm is not None else (llm_mod.OpenAILLM(client) if client else None)
    st.retriever = retriever or retrieval.build_retriever(client)
    app.state.s = st

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, e: ApiError):
        return JSONResponse(status_code=e.status, content={"error": e.code, "message": e.message})

    @app.exception_handler(ValueError)
    async def _value_error(_: Request, e: ValueError):
        return JSONResponse(status_code=422, content={"error": "invalid_input", "message": str(e)})

    def run(fn, tx=True):
        with st.lock:
            if tx:
                with db.transaction(st.conn):
                    return fn(st.conn)
            return fn(st.conn)

    # ---------- 사용자 (로그인 없이 ID만) ----------
    class UserIn(BaseModel):
        user_id: str
        level: Literal["beginner", "intermediate"] = "beginner"

    @app.post("/users")
    def upsert_user(body: UserIn):
        return run(lambda c: learning.upsert_user(c, body.user_id, body.level, resolve_now(None)))

    @app.get("/users/{user_id}/summary")
    def user_summary(user_id: str, now: Optional[str] = None):
        return run(lambda c: learning.summary(c, user_id=user_id, now=resolve_now(now)))

    @app.get("/users/{user_id}/dashboard")
    def user_dashboard(user_id: str, now: Optional[str] = None):
        return run(lambda c: learning.dashboard(c, user_id=user_id, now=resolve_now(now)))

    @app.get("/users/{user_id}/assessment")
    def user_assessment(user_id: str, purpose: str = "post"):
        return run(lambda c: learning.assessment_result(c, user_id=user_id, purpose=purpose), tx=False)

    @app.get("/tags")
    def tags():
        return run(lambda c: [dict(r) for r in c.execute("SELECT * FROM tags ORDER BY id")], tx=False)

    # ---------- C1·C3·C4 / POST /attempts ----------
    class AttemptIn(BaseModel):
        user_id: str
        question_id: str
        choice_id: str
        attempt_id: str = Field(min_length=8, max_length=64)
        purpose: str
        elapsed_ms: Optional[int] = Field(default=None, ge=0)
        now: Optional[str] = None  # 시연용 시각 이동

    @app.post("/attempts")
    def post_attempt(body: AttemptIn):
        return run(lambda c: learning.record_attempt(
            c, user_id=body.user_id, question_id=body.question_id, choice_id=body.choice_id,
            attempt_id=body.attempt_id, purpose=body.purpose, elapsed_ms=body.elapsed_ms,
            now=resolve_now(body.now)))

    # ---------- C3 / GET /questions ----------
    @app.get("/questions")
    def get_questions(user_id: str, purpose: str = "practice", tag: Optional[str] = None):
        return run(lambda c: learning.next_questions(c, user_id=user_id, tag=tag, purpose=purpose),
                   tx=False)

    # ---------- C4 / GET /reviews ----------
    @app.get("/reviews")
    def get_reviews(user_id: str, now: Optional[str] = Query(default=None)):
        return run(lambda c: learning.due_reviews(c, user_id=user_id, now=resolve_now(now)))

    # ---------- C2 / POST /ask ----------
    class AskIn(BaseModel):
        user_id: str
        attempt_id: Optional[str] = None
        question: Optional[str] = Field(default=None, max_length=500)
        level: Optional[Literal["beginner", "intermediate"]] = None
        mode: Literal["rag", "no_rag"] = "rag"

    @app.post("/ask")
    def ask(body: AskIn):
        return run(lambda c: rag.explain(
            c, llm=st.llm, retriever=st.retriever, user_id=body.user_id,
            attempt_id=body.attempt_id, question=body.question, level=body.level, mode=body.mode))

    # ---------- 운영 정보 ----------
    @app.get("/health")
    def health():
        return {"ok": True, "llm": st.llm.model if st.llm else None,
                "embedding": st.retriever.embedder.name, "docs_version": st.retriever.version}

    @app.get("/stats")
    def stats():
        def q(c):
            rows = c.execute(
                "SELECT status, COUNT(*) n, AVG(latency_ms) avg_ms, SUM(cost_usd) cost,"
                " AVG(cost_usd) avg_cost FROM run_logs GROUP BY status").fetchall()
            return {"by_status": [dict(r) for r in rows], "price_basis_date": config.PRICE_BASIS_DATE}
        return run(q, tx=False)

    # ---------- 화면 ----------
    @app.get("/")
    def index():
        return FileResponse(config.STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
    return app


app = create_app()
