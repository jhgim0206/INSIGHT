"""시각 처리. 시연용으로 요청마다 '현재 시각'을 바꿀 수 있다 (GET /reviews 계약의 '현재 시각' 입력)."""
from datetime import datetime, timedelta, timezone
from typing import Optional

KST = timezone(timedelta(hours=9))


def resolve_now(now: Optional[str]) -> datetime:
    if not now:
        return datetime.now(KST)
    dt = datetime.fromisoformat(now.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def iso(dt: datetime) -> str:
    return dt.astimezone(KST).isoformat(timespec="seconds")


def parse(s: str) -> datetime:
    return datetime.fromisoformat(s).astimezone(KST)


def end_of_day(dt: datetime) -> datetime:
    """'당일'은 같은 날짜 안이면 기한 도래로 본다."""
    return dt.replace(hour=23, minute=59, second=59, microsecond=0)
