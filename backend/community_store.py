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

MAX_TITLE_LEN = 200
MAX_CUES_BYTES = 150000
VIDEO_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{11}$")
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


def _read_json_store() -> List[Dict[str, Any]]:
    path = _resolve_db_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict) and item.get("video_id")]
        if isinstance(data, dict):
            return [item for item in data.values() if isinstance(item, dict) and item.get("video_id")]
    except Exception:
        return []
    return []


def _write_json_store(records: List[Dict[str, Any]]) -> None:
    path = _resolve_db_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def _normalize_video_id(raw: str) -> str:
    val = (raw or "").strip()
    if VIDEO_ID_RE.fullmatch(val):
        return val
    m = re.search(r"(?:v=|/v/|youtu\.be/|/embed/|/shorts/|/live/)([A-Za-z0-9_-]{11})", val)
    return m.group(1) if m else ""


def _cache_priority_key(rec: Dict[str, Any]):
    status_rank = 0 if rec.get("status") == "reviewed" else 1
    return (status_rank, -int(rec.get("version") or 1), -int(rec.get("created_at") or 0))


def _pick_best_visible(records: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    visible = [r for r in records if not r.get("hidden", False)]
    if not visible:
        return None
    visible.sort(key=_cache_priority_key)
    return visible[0]


def _normalize_record(record: Dict[str, Any]) -> Dict[str, Any]:
    vid = str(record.get("video_id", "")).strip()
    lang = str(record.get("lang") or "zh").strip() or "zh"
    cues = record.get("cues") if isinstance(record.get("cues"), list) else []
    duration_sec = record.get("duration_sec")
    if duration_sec is None or float(duration_sec or 0) <= 0:
        duration_sec = float(cues[-1].get("end", 0)) if cues and isinstance(cues[-1], dict) else 0.0
    start_sec = max(0, int(round(float(record.get("start_sec") or 0))))
    raw_end = record.get("end_sec")
    end_sec = max(start_sec, int(round(float(raw_end)))) if raw_end not in (None, 0, "0") else max(start_sec, int(round(float(duration_sec or 0))))
    category = str(record.get("category") or "Khác").strip() or "Khác"
    if category not in ALLOWED_CATEGORIES:
        category = "Khác"
    hsk_level = str(record.get("hsk_level") or "HSK 3").strip() or "HSK 3"
    status = "reviewed" if record.get("status") == "reviewed" else "ai_draft"
    title = str(record.get("title") or f"Bài học YouTube ({vid})").strip()[:MAX_TITLE_LEN]
    return {
        "video_id": vid,
        "start_sec": start_sec,
        "end_sec": end_sec,
        "lang": lang,
        "version": max(1, int(record.get("version") or 1)),
        "status": status,
        "hidden": bool(record.get("hidden", False)),
        "title": title,
        "thumbnail_url": str(record.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg").strip(),
        "duration_sec": round(float(duration_sec or 0), 2),
        "hsk_level": hsk_level,
        "category": category,
        "plays_count": max(1, int(record.get("plays_count") or 1)),
        "created_at": int(record.get("created_at") or int(time.time() * 1000)),
        "cues": cues,
        "tingflow_lesson": record.get("tingflow_lesson"),
    }


def _validate_payload_limits(vid: str, title: str, cues_data: List[Dict[str, Any]]) -> None:
    if not VIDEO_ID_RE.fullmatch(vid):
        raise HTTPException(status_code=400, detail="video_id must match ^[a-zA-Z0-9_-]{11}$")
    clean_title = (title or "").strip()
    if len(clean_title) < 1 or len(clean_title) > MAX_TITLE_LEN:
        raise HTTPException(status_code=400, detail=f"title length must be between 1 and {MAX_TITLE_LEN} characters")
    cues_bytes = len(json.dumps(cues_data, ensure_ascii=False).encode("utf-8"))
    if cues_bytes > MAX_CUES_BYTES:
        raise HTTPException(status_code=413, detail=f"cues payload exceeds {MAX_CUES_BYTES} bytes limit")


class CueItem(BaseModel):
    start: float = 0.0
    end: float = 1.0
    text: str
    phonetic: str = ""
    translation: str = ""


class CommunityVideoCreate(BaseModel):
    video_id: str
    start_sec: int = 0
    end_sec: int = 0
    lang: str = "zh"
    status: str = "ai_draft"
    title: str = ""
    thumbnail_url: Optional[str] = None
    duration_sec: Optional[float] = None
    hsk_level: str = "HSK 3"
    category: str = "Khác"
    create_new_version: bool = False
    cues: List[CueItem] = Field(default_factory=list)
    tingflow_lesson: Optional[Dict[str, Any]] = None


def _get_all_best_records(lang: Optional[str] = None) -> List[Dict[str, Any]]:
    cfg = _supabase_config()
    if cfg:
        try:
            lang_q = f"&lang=eq.{urllib.parse.quote(lang, safe='')}" if lang else ""
            rows = _supabase_request(
                "GET",
                f"{cfg['table']}?select=*&hidden=eq.false{lang_q}",
            )
            if isinstance(rows, list):
                grouped: Dict[tuple, List[Dict[str, Any]]] = {}
                for r in rows:
                    if r.get("video_id"):
                        norm = _normalize_record(r)
                        grouped.setdefault((norm["video_id"], norm["start_sec"], norm["end_sec"], norm["lang"]), []).append(norm)
                return [best for recs in grouped.values() if (best := _pick_best_visible(recs))]
        except Exception:
            pass

    with _STORE_LOCK:
        raw_list = [_normalize_record(r) for r in _read_json_store() if r.get("video_id")]
    grouped_local: Dict[tuple, List[Dict[str, Any]]] = {}
    for norm in raw_list:
        if lang and norm["lang"] != lang:
            continue
        grouped_local.setdefault((norm["video_id"], norm["start_sec"], norm["end_sec"], norm["lang"]), []).append(norm)
    return [best for recs in grouped_local.values() if (best := _pick_best_visible(recs))]


def _get_best_record_by_id(
    video_id: str,
    lang: str = "zh",
    start_sec: Optional[int] = None,
    end_sec: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    has_seg = start_sec is not None and end_sec is not None and end_sec > start_sec
    cfg = _supabase_config()
    if cfg:
        try:
            q_id = urllib.parse.quote(video_id, safe="")
            q_lang = urllib.parse.quote(lang, safe="")
            seg_q = f"&start_sec=eq.{int(start_sec)}&end_sec=eq.{int(end_sec)}" if has_seg else ""
            rows = _supabase_request(
                "GET",
                f"{cfg['table']}?video_id=eq.{q_id}&lang=eq.{q_lang}{seg_q}&hidden=eq.false",
            )
            if isinstance(rows, list) and rows:
                return _pick_best_visible([_normalize_record(r) for r in rows])
            return None
        except Exception:
            pass

    with _STORE_LOCK:
        matches = []
        for r in _read_json_store():
            if r.get("video_id") != video_id or (r.get("lang") or "zh") != lang:
                continue
            norm = _normalize_record(r)
            if has_seg and (norm["start_sec"] != int(start_sec) or norm["end_sec"] != int(end_sec)):
                continue
            matches.append(norm)
    return _pick_best_visible(matches)


@router.get("/api/videos")
def list_community_videos(
    category: Optional[str] = Query(default=None),
    hsk_level: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    lang: Optional[str] = Query(default=None),
    sort: str = Query(default="newest"),
):
    items = _get_all_best_records(lang=lang)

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
def get_community_video(
    video_id: str,
    lang: str = Query(default="zh"),
    start_sec: Optional[int] = Query(default=None),
    end_sec: Optional[int] = Query(default=None),
):
    vid = _normalize_video_id(video_id)
    if not vid:
        return JSONResponse(
            status_code=400,
            content={"ok": False, "exists": False, "detail": "Invalid YouTube video_id"},
        )
    found = _get_best_record_by_id(vid, lang=lang or "zh", start_sec=start_sec, end_sec=end_sec)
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
    lang = (payload.lang or "zh").strip() or "zh"
    req_status = "reviewed" if payload.status == "reviewed" else "ai_draft"
    cues_data = [c.model_dump() for c in payload.cues if c.text and c.text.strip()]
    dur_val = float(payload.duration_sec or (cues_data[-1].get("end", 0) if cues_data else 0) or 0)
    seg_start = max(0, int(payload.start_sec or 0))
    seg_end = max(seg_start, int(payload.end_sec or round(dur_val)))

    cfg = _supabase_config()
    if cfg:
        try:
            existing = _get_best_record_by_id(vid, lang=lang, start_sec=seg_start, end_sec=seg_end)
            should_insert_new_version = (
                not existing
                or payload.create_new_version
                or (existing.get("status") == "ai_draft" and req_status == "reviewed" and bool(cues_data))
            )
            if not should_insert_new_version and existing:
                rpc_res = _supabase_request(
                    "POST",
                    "rpc/increment_community_video_plays",
                    {"p_video_id": vid, "p_start_sec": seg_start, "p_end_sec": seg_end, "p_lang": lang},
                )
                if isinstance(rpc_res, dict) and rpc_res.get("video_id"):
                    return {"ok": True, "created": False, "duplicate": True, "video": _normalize_record(rpc_res)}
                existing["plays_count"] = existing["plays_count"] + 1
                return {"ok": True, "created": False, "duplicate": True, "video": existing}

            if not cues_data:
                raise HTTPException(status_code=400, detail="cues must not be empty for new video")
            title_val = (payload.title or f"Bài học YouTube ({vid})").strip()
            _validate_payload_limits(vid, title_val, cues_data)
            rpc_row = _supabase_request(
                "POST",
                "rpc/publish_community_video",
                {
                    "p_video_id": vid,
                    "p_title": title_val,
                    "p_cues": cues_data,
                    "p_start_sec": seg_start,
                    "p_end_sec": seg_end,
                    "p_lang": lang,
                    "p_status": req_status,
                    "p_thumbnail_url": payload.thumbnail_url or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                    "p_duration_sec": dur_val,
                    "p_hsk_level": payload.hsk_level or "HSK 3",
                    "p_category": payload.category or "Khác",
                    "p_tingflow_lesson": payload.tingflow_lesson,
                },
            )
            if isinstance(rpc_row, dict) and rpc_row.get("video_id"):
                return {"ok": True, "created": True, "duplicate": False, "video": _normalize_record(rpc_row)}
        except HTTPException:
            raise
        except Exception:
            pass

    with _STORE_LOCK:
        records = [_normalize_record(r) for r in _read_json_store() if r.get("video_id")]
        same_pair = [
            r for r in records
            if r["video_id"] == vid and r["lang"] == lang and r["start_sec"] == seg_start and r["end_sec"] == seg_end
        ]
        best_existing = _pick_best_visible(same_pair)

        should_insert_new_version = (
            not best_existing
            or payload.create_new_version
            or (best_existing.get("status") == "ai_draft" and req_status == "reviewed" and bool(cues_data))
        )

        if not should_insert_new_version and best_existing:
            for r in records:
                if (
                    r["video_id"] == vid
                    and r["lang"] == lang
                    and r["start_sec"] == seg_start
                    and r["end_sec"] == seg_end
                    and r["version"] == best_existing["version"]
                ):
                    r["plays_count"] = r["plays_count"] + 1
                    best_existing = r
                    break
            _write_json_store(records)
            return {"ok": True, "created": False, "duplicate": True, "video": best_existing}

        if not cues_data:
            raise HTTPException(status_code=400, detail="cues must not be empty for new video")

        title_val = (payload.title or f"Bài học YouTube ({vid})").strip()
        _validate_payload_limits(vid, title_val, cues_data)
        next_version = max((r["version"] for r in same_pair), default=0) + 1

        record = _normalize_record(
            {
                "video_id": vid,
                "start_sec": seg_start,
                "end_sec": seg_end,
                "lang": lang,
                "version": next_version,
                "status": req_status,
                "hidden": False,
                "title": title_val,
                "thumbnail_url": payload.thumbnail_url,
                "duration_sec": dur_val,
                "hsk_level": payload.hsk_level,
                "category": payload.category,
                "plays_count": 1,
                "created_at": int(time.time() * 1000),
                "cues": cues_data,
                "tingflow_lesson": payload.tingflow_lesson,
            }
        )
        records.append(record)
        _write_json_store(records)
        return {"ok": True, "created": True, "duplicate": False, "video": record}
