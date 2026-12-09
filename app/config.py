"""환경변수 기반 설정. API 키는 코드나 저장소에 두지 않는다."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CONTENT_DIR = BASE_DIR / "app" / "content"
STATIC_DIR = BASE_DIR / "static"


def _load_dotenv(path: Path) -> None:
    """프로젝트 루트의 .env를 읽어 환경변수 기본값으로 쓴다 (이미 설정된 값이 우선)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


if not os.getenv("APP_SKIP_DOTENV"):
    _load_dotenv(BASE_DIR / ".env")

DB_PATH = os.getenv("APP_DB_PATH", str(BASE_DIR / "data" / "app.db"))

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-5-mini")
OPENAI_REASONING_EFFORT = os.getenv("OPENAI_REASONING_EFFORT", "low")
OPENAI_EMBEDDING_MODEL = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
LLM_TIMEOUT_SEC = float(os.getenv("LLM_TIMEOUT_SEC", "60"))

# auto: 키가 있으면 OpenAI 임베딩, 없으면 로컬 n-gram 임베딩
EMBEDDING_BACKEND = os.getenv("EMBEDDING_BACKEND", "auto")

RETRIEVAL_TOP_K = int(os.getenv("RETRIEVAL_TOP_K", "3"))
# 검색 점수(코사인) 기준. 백엔드마다 분포가 달라 따로 둔다. 평가셋으로 조정할 값.
MIN_SCORE_OPENAI = float(os.getenv("MIN_SCORE_OPENAI", "0.30"))
MIN_SCORE_LOCAL = float(os.getenv("MIN_SCORE_LOCAL", "0.13"))

# 요청당 비용 계산용 단가 (USD / 100만 토큰). 사용 전 OpenAI 가격표로 기준일을 확인하고 갱신할 것.
PRICE_INPUT_PER_M = float(os.getenv("PRICE_INPUT_PER_M", "0.25"))
PRICE_OUTPUT_PER_M = float(os.getenv("PRICE_OUTPUT_PER_M", "2.00"))
PRICE_EMBED_PER_M = float(os.getenv("PRICE_EMBED_PER_M", "0.02"))
PRICE_BASIS_DATE = os.getenv("PRICE_BASIS_DATE", "미확인")

# 복습 정책 (C4): 성공 시 다음 단계까지 간격(일). 정상 진행 시 0·1·3·7일.
REVIEW_INTERVALS_DAYS = [1, 2, 4]
REVIEW_DAILY_MAX = 3
REPEAT_THRESHOLD = 2  # 서로 다른 문항에서 같은 태그 오답 2회 이상이면 반복 후보
