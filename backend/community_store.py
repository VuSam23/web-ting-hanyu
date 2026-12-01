import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

router = APIRouter(tags=["community-videos"])

ALLOWED_CATEGORIES = [
    "Mới bắt đầu",
    "Podcast",
    "Giao tiếp",
    "Tin tức",
    "Văn hóa",
    "Phim & Anime",
    "Khác",
]

_STORE_LOCK = threading.Lock()


def _resolve_db_path() -> str:
    env_path = os.getenv("COMMUNITY_VIDEOS_DB_PATH", "").strip()
    if env_path:
        return env_path
    default_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    try:
        os.makedirs(default_dir, exist_ok=True)
        return os.path.join(default_dir, "community_videos.json")
    except OSError:
        return os.path.join(tempfile.gettempdir(), "community_videos.json")


def _supabase_config() -> Optional[Dict[str, str]]:
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    key = (
        os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        or os.getenv("SUPABASE_KEY", "").strip()
    )
    table = os.getenv("SUPABASE_VIDEOS_TABLE", "community_videos").strip() or "community_videos"
    if url and key:
        return {"url": url, "key": key, "table": table}
    return None


def _supabase_request(
    method: str, path: str, payload: Optional[Any] = None, extra_headers: Optional[Dict[str, str]] = None
) -> Any:
    cfg = _supabase_config()
    if not cfg:
        return None
    headers = {
        "apikey": cfg["key"],
        "Authorization": f"Bearer {cfg['key']}",
        "Content-Type": "application/json",
    }
    if extra_headers:
        headers.update(extra_headers)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(f"{cfg['url']}/rest/v1/{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=8) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else []


def _read_json_store() -> Dict[str, Dict[str, Any]]:
    path = _resolve_db_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
        if isinstance(data, list):
            return {str(item["video_id"]): item for item in data if isinstance(item, dict) and item.get("video_id")}
    except Exception:
        return {}
    return {}


def _write_json_store(store: Dict[str, Dict[str, Any]]) -> None:
    path = _resolve_db_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def _normalize_video_id(raw: str) -> str:
    val = (raw or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", val):
        return val
    m = re.search(r"(?:v=|/v/|youtu\.be/|/embed/|/shorts/|/live/)([A-Za-z0-9_-]{11})", val)
    return m.group(1) if m else ""


def _normalize_record(record: Dict[str, Any]) -> Dict[str, Any]:
    vid = str(record.get("video_id", "")).strip()
    cues = record.get("cues") if isinstance(record.get("cues"), list) else []
    duration_sec = record.get("duration_sec")
    if duration_sec is None or float(duration_sec or 0) <= 0:
        duration_sec = float(cues[-1].get("end", 0)) if cues and isinstance(cues[-1], dict) else 0.0
    category = str(record.get("category") or "Khác").strip() or "Khác"
    if category not in ALLOWED_CATEGORIES:
        category = "Khác"
    hsk_level = str(record.get("hsk_level") or "HSK 3").strip() or "HSK 3"
    return {
        "video_id": vid,
        "title": str(record.get("title") or f"Bài học YouTube ({vid})").strip(),
        "thumbnail_url": str(record.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg").strip(),
        "duration_sec": round(float(duration_sec or 0), 2),
        "hsk_level": hsk_level,
        "category": category,
        "plays_count": max(1, int(record.get("plays_count") or 1)),
        "created_at": int(record.get("created_at") or int(time.time() * 1000)),
        "cues": cues,
    }


class CueItem(BaseModel):
    start: float = 0.0
    end: float = 1.0
    text: str
    phonetic: str = ""
    translation: str = ""


class CommunityVideoCreate(BaseModel):
    video_id: str
    title: str = ""
    thumbnail_url: Optional[str] = None
    duration_sec: Optional[float] = None
    hsk_level: str = "HSK 3"
    category: str = "Khác"
    cues: List[CueItem] = Field(default_factory=list)


def _get_all_records() -> List[Dict[str, Any]]:
    cfg = _supabase_config()
    if cfg:
        try:
            rows = _supabase_request("GET", f"{cfg['table']}?select=*")
            if isinstance(rows, list):
                return [_normalize_record(r) for r in rows if r.get("video_id")]
        except Exception:
            pass
    with _STORE_LOCK:
        store = _read_json_store()
        return [_normalize_record(v) for v in store.values() if v.get("video_id")]


def _get_record_by_id(video_id: str) -> Optional[Dict[str, Any]]:
    cfg = _supabase_config()
    if cfg:
        try:
            q_id = urllib.parse.quote(video_id, safe="")
            rows = _supabase_request("GET", f"{cfg['table']}?video_id=eq.{q_id}&limit=1")
            if isinstance(rows, list) and rows:
                return _normalize_record(rows[0])
            return None
        except Exception:
            pass
    with _STORE_LOCK:
        store = _read_json_store()
        found = store.get(video_id)
        return _normalize_record(found) if found else None


@router.get("/api/videos")
def list_community_videos(
    category: Optional[str] = Query(default=None),
    hsk_level: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    sort: str = Query(default="newest"),
):
    items = _get_all_records()

    cat_filter = (category or "").strip()
    if cat_filter and cat_filter.lower() not in ("all", "toàn bộ"):
        items = [x for x in items if x["category"].lower() == cat_filter.lower()]

    hsk_filter = (hsk_level or "").strip()
    if hsk_filter and hsk_filter.lower() not in ("all", "tất cả"):
        items = [x for x in items if x["hsk_level"].lower() == hsk_filter.lower()]

    query_text = (q or "").strip().lower()
    if query_text:
        items = [
            x
            for x in items
            if query_text in x["title"].lower()
            or query_text in x["video_id"].lower()
            or query_text in x["category"].lower()
            or query_text in x["hsk_level"].lower()
        ]

    if sort in ("popular", "plays", "plays_count"):
        items.sort(key=lambda x: (x["plays_count"], x["created_at"]), reverse=True)
    else:
        items.sort(key=lambda x: x["created_at"], reverse=True)

    return {"ok": True, "items": items, "total": len(items)}


@router.get("/api/videos/{video_id}")
def get_community_video(video_id: str):
    vid = _normalize_video_id(video_id)
    if not vid:
        return JSONResponse(
            status_code=400,
            content={"ok": False, "exists": False, "detail": "Invalid YouTube video_id"},
        )
    found = _get_record_by_id(vid)
    if not found:
        return JSONResponse(
            status_code=404,
            content={"ok": False, "exists": False, "detail": "Video not found"},
        )
    return {"ok": True, "exists": True, "video": found}


@router.post("/api/videos")
def save_or_increment_community_video(payload: CommunityVideoCreate):
    vid = _normalize_video_id(payload.video_id)
    if not vid:
        raise HTTPException(status_code=400, detail="Invalid YouTube video_id")

    cfg = _supabase_config()
    if cfg:
        try:
            existing = _get_record_by_id(vid)
            if existing:
                new_plays = existing["plays_count"] + 1
                q_id = urllib.parse.quote(vid, safe="")
                _supabase_request(
                    "PATCH",
                    f"{cfg['table']}?video_id=eq.{q_id}",
                    {"plays_count": new_plays},
                    {"Prefer": "return=representation"},
                )
                existing["plays_count"] = new_plays
                return {"ok": True, "created": False, "duplicate": True, "video": existing}

            cues_data = [c.model_dump() for c in payload.cues if c.text and c.text.strip()]
            if not cues_data:
                raise HTTPException(status_code=400, detail="cues must not be empty for new video")
            record = _normalize_record(
                {
                    "video_id": vid,
                    "title": payload.title,
                    "thumbnail_url": payload.thumbnail_url,
                    "duration_sec": payload.duration_sec,
                    "hsk_level": payload.hsk_level,
                    "category": payload.category,
                    "plays_count": 1,
                    "created_at": int(time.time() * 1000),
                    "cues": cues_data,
                }
            )
            _supabase_request(
                "POST",
                cfg["table"],
                record,
                {"Prefer": "return=representation"},
            )
            return {"ok": True, "created": True, "duplicate": False, "video": record}
        except HTTPException:
            raise
        except Exception:
            pass

    with _STORE_LOCK:
        store = _read_json_store()
        if vid in store:
            existing = _normalize_record(store[vid])
            existing["plays_count"] = existing["plays_count"] + 1
            store[vid] = existing
            _write_json_store(store)
            return {"ok": True, "created": False, "duplicate": True, "video": existing}

        cues_data = [c.model_dump() for c in payload.cues if c.text and c.text.strip()]
        if not cues_data:
            raise HTTPException(status_code=400, detail="cues must not be empty for new video")

        record = _normalize_record(
            {
                "video_id": vid,
                "title": payload.title,
                "thumbnail_url": payload.thumbnail_url,
                "duration_sec": payload.duration_sec,
                "hsk_level": payload.hsk_level,
                "category": payload.category,
                "plays_count": 1,
                "created_at": int(time.time() * 1000),
                "cues": cues_data,
            }
        )
        store[vid] = record
        _write_json_store(store)
        return {"ok": True, "created": True, "duplicate": False, "video": record}
