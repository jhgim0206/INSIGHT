"""SQLite 스키마와 문항·태그 시드."""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS tags (
    id TEXT PRIMARY KEY, area TEXT, name TEXT, short TEXT
);
CREATE TABLE IF NOT EXISTS questions (
    id TEXT PRIMARY KEY,
    tag TEXT NOT NULL,
    purpose TEXT NOT NULL,          -- pre | post | confirm | review | practice
    group_id TEXT NOT NULL,         -- 동형 그룹
    stem TEXT NOT NULL,
    choices_json TEXT NOT NULL      -- [{id,text,correct,tag}]
);
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    level TEXT NOT NULL DEFAULT 'beginner',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts (
    attempt_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    question_id TEXT NOT NULL,
    choice_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    is_correct INTEGER NOT NULL,
    choice_tag TEXT,
    question_tag TEXT NOT NULL,
    elapsed_ms INTEGER,
    reused INTEGER NOT NULL DEFAULT 0,  -- 복습에서 기존 연습 문항 재사용 (신규 평가로 집계 안 함)
    created_at TEXT NOT NULL,
    response_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_attempts_user ON attempts(user_id, question_tag);
CREATE TABLE IF NOT EXISTS tag_states (
    user_id TEXT NOT NULL,
    tag TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'none',   -- none | candidate | confirmed | released
    count_since TEXT NOT NULL,            -- 이 시각 이후 오답만 반복 판정에 셈
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, tag)
);
CREATE TABLE IF NOT EXISTS reviews (
    review_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    tag TEXT NOT NULL,
    stage INTEGER NOT NULL DEFAULT 0,     -- 0..3 (당일, 1일, 3일, 7일)
    due_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active', -- active | done
    last_result TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reviews_user ON reviews(user_id, status);
CREATE TABLE IF NOT EXISTS explanations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    attempt_id TEXT,
    level TEXT NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,                 -- ok | needs_review | error
    body_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS llm_cache (
    cache_key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS run_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint TEXT NOT NULL,
    status TEXT NOT NULL,
    latency_ms INTEGER NOT NULL,
    model TEXT,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    embed_tokens INTEGER DEFAULT 0,
    cost_usd REAL DEFAULT 0,
    detail TEXT,
    created_at TEXT NOT NULL
);
"""


def connect() -> sqlite3.Connection:
    Path(config.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection):
    """오류 시 롤백 (API 계약: DB 오류 롤백)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    tags = json.loads((config.CONTENT_DIR / "tags.json").read_text(encoding="utf-8"))
    questions = json.loads((config.CONTENT_DIR / "questions.json").read_text(encoding="utf-8"))
    with transaction(conn):
        for t in tags:
            conn.execute(
                "INSERT OR REPLACE INTO tags(id, area, name, short) VALUES (?,?,?,?)",
                (t["id"], t["area"], t["name"], t["short"]),
            )
        for q in questions:
            _validate_question(q)
            conn.execute(
                "INSERT OR REPLACE INTO questions(id, tag, purpose, group_id, stem, choices_json)"
                " VALUES (?,?,?,?,?,?)",
                (q["id"], q["tag"], q["purpose"], q["group"], q["stem"],
                 json.dumps(q["choices"], ensure_ascii=False)),
            )


def _validate_question(q: dict) -> None:
    """C1: 정답 1개, 오답 선택지마다 태그 1개."""
    correct = [c for c in q["choices"] if c["correct"]]
    if len(correct) != 1:
        raise ValueError(f"{q['id']}: 정답 선택지는 1개여야 합니다")
    for c in q["choices"]:
        if not c["correct"] and not c.get("tag"):
            raise ValueError(f"{q['id']}/{c['id']}: 오답 선택지에 태그가 없습니다")
