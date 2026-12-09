import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["APP_DB_PATH"] = os.path.join(_tmp, "import.db")
os.environ["OPENAI_API_KEY"] = ""
os.environ["EMBEDDING_BACKEND"] = "local"
os.environ["APP_SKIP_DOTENV"] = "1"

import pytest
from fastapi.testclient import TestClient

from app import config
from app.llm import Usage


class FakeLLM:
    """생성·판정 응답을 흉내 내는 가짜 LLM. 근거 문장을 그대로 인용한다."""
    model = "fake-llm"

    def __init__(self, judge_ok=True, bad_quote=False, fail=False):
        self.judge_ok, self.bad_quote, self.fail = judge_ok, bad_quote, fail
        self.calls = 0

    def complete_json(self, system, user):
        from app.llm import LLMError
        self.calls += 1
        if self.fail:
            raise LLMError("simulated outage")
        if "검수자" in system:
            return {"supported": self.judge_ok, "reason": "ok" if self.judge_ok else "불일치"}, Usage(100, 10)
        ev = user.split("[근거]\n", 1)[1]
        doc_id = ev.split("]", 1)[0].lstrip("[")
        body = ev.split("\n", 2)[1]
        quote = body.split(". ")[0] + "."
        if self.bad_quote:
            quote = "근거에 없는 문장이다."
        return {"explanation": "설명", "example": "예문",
                "citations": [{"doc_id": doc_id, "quote": quote}], "insufficient": False}, Usage(500, 120)


@pytest.fixture
def make_client(tmp_path, monkeypatch):
    def _make(llm=None):
        monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
        from app.main import create_app
        return TestClient(create_app(llm=llm, use_openai=False))
    return _make
