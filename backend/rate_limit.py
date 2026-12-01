import os
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from fastapi import HTTPException, Request

RATE_LIMIT_HOURLY_MAX = int(os.getenv("RATE_LIMIT_HOURLY_MAX", "10"))
RATE_LIMIT_DAILY_MAX = int(os.getenv("RATE_LIMIT_DAILY_MAX", "25"))
MAX_DAILY_AI_BATCHES = int(os.getenv("MAX_DAILY_AI_BATCHES", "300"))

_LOCK = threading.Lock()
_IP_HOURLY_HITS: dict[str, deque] = defaultdict(deque)
_IP_DAILY_COUNTS: dict[str, int] = defaultdict(int)
_CURRENT_UTC_DAY: str = ""
_GLOBAL_DAILY_AI_BATCHES: int = 0


def _reset_if_new_utc_day() -> None:
    global _CURRENT_UTC_DAY, _GLOBAL_DAILY_AI_BATCHES
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if today != _CURRENT_UTC_DAY:
        _CURRENT_UTC_DAY = today
        _IP_DAILY_COUNTS.clear()
        _GLOBAL_DAILY_AI_BATCHES = 0


def get_client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        first_ip = xff.split(",")[0].strip()
        if first_ip:
            return first_ip
    return request.client.host if request.client else "unknown"


def check_ip_rate_limit(request: Request) -> None:
    ip = get_client_ip(request)
    now = time.time()
    with _LOCK:
        _reset_if_new_utc_day()
        q = _IP_HOURLY_HITS[ip]
        while q and (now - q[0]) > 3600.0:
            q.popleft()
        if len(q) >= RATE_LIMIT_HOURLY_MAX:
            raise HTTPException(
                status_code=429,
                detail=f"Bạn đã vượt giới hạn {RATE_LIMIT_HOURLY_MAX} lượt gọi AI mỗi giờ. Vui lòng thử lại sau.",
            )
        if _IP_DAILY_COUNTS[ip] >= RATE_LIMIT_DAILY_MAX:
            raise HTTPException(
                status_code=429,
                detail=f"Bạn đã đạt giới hạn {RATE_LIMIT_DAILY_MAX} lượt gọi AI mỗi ngày (UTC). Vui lòng quay lại vào ngày mai.",
            )
        q.append(now)
        _IP_DAILY_COUNTS[ip] += 1


def consume_daily_ai_batch(count: int = 1) -> None:
    global _GLOBAL_DAILY_AI_BATCHES
    with _LOCK:
        _reset_if_new_utc_day()
        if _GLOBAL_DAILY_AI_BATCHES + count > MAX_DAILY_AI_BATCHES:
            raise HTTPException(
                status_code=429,
                detail=f"Hệ thống đã chạm trần {MAX_DAILY_AI_BATCHES} lô xử lý AI trong ngày để bảo vệ hạn mức. Vui lòng thử lại vào ngày mai.",
            )
        _GLOBAL_DAILY_AI_BATCHES += count

