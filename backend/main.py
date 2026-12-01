import os
import re
import json
import subprocess
import tempfile
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from faster_whisper import WhisperModel
import yt_dlp
from translate import router as translate_router
from community_store import router as community_router
from rate_limit import check_ip_rate_limit

try:
    from youtube_transcript_api import YouTubeTranscriptApi
except ImportError:
    YouTubeTranscriptApi = None

try:
    from google import genai
except ImportError:
    genai = None

app = FastAPI(title="HanFlow Chinese Caption Extractor")

DEFAULT_ALLOWED_ORIGINS = [
    "https://vusam23.github.io",
    "http://localhost:5500",
    "http://127.0.0.1:5500",
]
_raw_origins = os.getenv("ALLOWED_ORIGINS", "").strip()
_parsed_origins = [
    o.strip().rstrip("/")
    for o in _raw_origins.split(",")
    if o.strip() and o.strip() != "*"
]
allowed_origins = _parsed_origins if _parsed_origins else DEFAULT_ALLOWED_ORIGINS

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)

app.include_router(translate_router)
app.include_router(community_router)

# Tải sẵn mô hình Whisper nhỏ gọn (tự động dùng CPU int8 hoặc GPU nếu có)
whisper_model = WhisperModel("tiny", device="cpu", compute_type="int8")


class FetchRequest(BaseModel):
    youtube_url: str
    use_whisper_fallback: bool = True
    start_sec: Optional[float] = None
    end_sec: Optional[float] = None


_HANZI_RE = re.compile(r"[\u4e00-\u9fff]")
_JP_KR_RE = re.compile(r"[\u3040-\u30ff\uac00-\ud7af]")
_TONED_PINYIN_RE = re.compile(r"[āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜüĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙǕǗǙǛÜ]")
_LATIN_ONLY_LINE_RE = re.compile(r"^[A-Za-zāáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜüĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙǕǗǙǛÜ0-9\s.,!?;:'\"()\[\]\-–—…/]+$")


def clean_bilingual_cue_text(raw_text: str) -> str:
    """
    Strip Pinyin/Latin-only lines and inline Pinyin runs from bilingual YouTube cues,
    returning clean Hanzi text. Returns '' if the cue has no Hanzi at all.
    """
    if not raw_text:
        return ""
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in str(raw_text).replace("\r\n", "\n").split("\n")]
    lines = [ln for ln in lines if ln]
    if not lines:
        return ""

    hanzi_lines = [ln for ln in lines if _HANZI_RE.search(ln)]
    if not hanzi_lines:
        return ""

    cleaned_parts = []
    for ln in hanzi_lines:
        # Remove leading/trailing Latin/Pinyin segments around Hanzi
        s = re.sub(
            r"^(?:[A-Za-zāáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜüĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙǕǗǙǛÜ][A-Za-zāáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜüĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙǕǗǙǛÜ0-9\s.,!?;:'\"()\-]*?\s+)(?=[\u4e00-\u9fff“\"‘'(（《【])",
            "",
            ln,
        )
        s = re.sub(
            r"(?<=[\u4e00-\u9fff。！？，、；：”\"’')）》】])\s+[A-Za-zāáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜüĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙǕǗǙǛÜ][A-Za-zāáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜüĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙǕǗǙǛÜ0-9\s.,!?;:'\"()\-]*$",
            "",
            s,
        )
        # Also strip any remaining toned-pinyin tokens
        s = re.sub(r"\b[A-Za-z]*[āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜüĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙǕǗǙǛÜ][A-Za-zāáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜüĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙǕǗǙǛÜ]*[.,!?;:]*\b", "", s)
        s = re.sub(r"\s+", " ", s).strip()
        if s and _HANZI_RE.search(s):
            cleaned_parts.append(s)
    return " ".join(cleaned_parts).strip()


MAX_VIDEO_DURATION_SEC = 900
MAX_CUES_PER_LESSON = 120
MAX_HANZI_PER_CUE = 60
MIN_HANZI_DENSITY_RATIO = 0.30


_SPEAKER_LABEL_RE = re.compile(r"^\s*([A-Za-z0-9\u4e00-\u9fff]{1,12})\s*[:：]\s*")


def _extract_speaker_label(text: str) -> str:
    m = _SPEAKER_LABEL_RE.match(str(text or ""))
    return m.group(1).strip().lower() if m else ""


def _strip_speaker_label(text: str) -> str:
    return _SPEAKER_LABEL_RE.sub("", str(text or ""), count=1).strip()


def _normalize_hanzi_for_dedupe(text: str) -> str:
    no_speaker = _strip_speaker_label(text)
    return re.sub(r"[\s.,!?;:\"'。！？，、；：“”‘’（）()《》【】—…·\-]+", "", no_speaker)


def _levenshtein_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a):
        curr = [i + 1]
        for j, cb in enumerate(b):
            curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + (0 if ca == cb else 1)))
        prev = curr
    return prev[-1]


def _are_cues_repeat_match(prev_cue: dict, cur_cue: dict) -> bool:
    if (float(cur_cue["start"]) - float(prev_cue["end"])) > 4.0:
        return False
    sp1 = _extract_speaker_label(prev_cue["text"])
    sp2 = _extract_speaker_label(cur_cue["text"])
    if sp1 and sp2 and sp1 != sp2:
        return False
    n1 = _normalize_hanzi_for_dedupe(prev_cue["text"])
    n2 = _normalize_hanzi_for_dedupe(cur_cue["text"])
    if not n1 or not n2:
        return False
    if n1 == n2:
        return True
    if len(n1) >= 6 and len(n2) >= 6 and abs(len(n1) - len(n2)) <= 1:
        return _levenshtein_distance(n1, n2) <= 1
    return False


def detect_repeat_clusters(cues: list) -> list:
    """
    Non-destructive 0-token repeat detection: keeps all cues with their own start/end,
    annotating repeat_group, repeat_index, same_as, and cue_speed ('slow'|'normal').
    """
    if not cues:
        return []
    n = len(cues)
    for c in cues:
        c.pop("repeat_group", None)
        c.pop("repeat_index", None)
        c.pop("same_as", None)
        c.pop("cue_speed", None)
        c.pop("repeatCount", None)

    i = 0
    group_counter = 0
    while i < n:
        j = i
        while (j + 1) < n and (j - i + 1) < 4 and _are_cues_repeat_match(cues[j], cues[j + 1]):
            j += 1
        if j > i:
            group_counter += 1
            gid = f"rg-{group_counter}"
            cluster = cues[i : j + 1]
            # Estimate duration per Hanzi char to detect slow vs normal reading
            rates = []
            for c in cluster:
                hz_len = max(1, len(_HANZI_RE.findall(c["text"])))
                rates.append(max(0.1, float(c["end"]) - float(c["start"])) / hz_len)
            min_rate = min(rates) if rates else 1.0
            for offset, c in enumerate(cluster):
                c["repeat_group"] = gid
                c["repeat_index"] = offset
                c["same_as"] = i if offset > 0 else None
                c["cue_speed"] = "slow" if (rates[offset] >= min_rate * 1.25 and rates[offset] - min_rate >= 0.12) else "normal"
            cues[i]["repeatCount"] = len(cluster)
        i = j + 1
    return cues


def strip_punct_and_spaces(text: str) -> str:
    return re.sub(r"[\s.,!?;:\"'。！？，、；：“”‘’（）()《》【】—…·\-]+", "", str(text or ""))


def split_cue_with_word_timestamps(cue: dict, punctuated_text: str) -> list:
    """
    Punctuate & split a long cue ONLY if:
    1) Invariant Check passes (strip_punct_and_spaces(punctuated) == strip_punct_and_spaces(orig))
    2) word_timestamps are present to assign accurate start/end per sub-cue.
    Otherwise keeps the original cue intact and flags needs_split=True if >= 12 Hanzi without punctuation.
    """
    orig_text = str(cue.get("text", "")).strip()
    if not orig_text:
        return [cue]

    if punctuated_text and strip_punct_and_spaces(punctuated_text) != strip_punct_and_spaces(orig_text):
        # Invariant violated -> discard AI output completely and keep original
        punctuated_text = ""

    target_text = punctuated_text.strip() if punctuated_text else orig_text
    parts = [p.strip() for p in re.split(r"(?<=[。！？!?])", target_text) if p.strip()]
    words = cue.get("word_timestamps") or []

    if len(parts) <= 1:
        hz_len = len(_HANZI_RE.findall(orig_text))
        has_punct = bool(re.search(r"[。！？!?]", orig_text))
        if hz_len >= 12 and not has_punct and not words:
            cue["needs_split"] = True
        return [cue]

    if not words:
        # No word_timestamps -> NEVER invent timestamps; keep original cue and flag needs_split
        cue["needs_split"] = True
        return [cue]

    # Map sub-sentences sequentially onto word_timestamps
    sub_cues = []
    w_idx = 0
    for part in parts:
        part_clean = strip_punct_and_spaces(part)
        if not part_clean:
            continue
        acc = ""
        part_start = None
        part_end = None
        while w_idx < len(words) and len(acc) < len(part_clean):
            w = words[w_idx]
            w_clean = strip_punct_and_spaces(w.get("word", ""))
            if part_start is None:
                part_start = float(w.get("start", cue["start"]))
            part_end = float(w.get("end", cue["end"]))
            acc += w_clean
            w_idx += 1
        if part_start is None:
            part_start = float(cue["start"])
        if part_end is None:
            part_end = float(cue["end"])
        sub_cues.append({
            "start": round(part_start, 2),
            "end": round(max(part_start + 0.3, part_end), 2),
            "text": part,
            "asr_original": part,
        })
    return sub_cues if sub_cues else [cue]


def _clamp_cue_hanzi(text: str, max_hanzi: int = MAX_HANZI_PER_CUE) -> str:
    if not text:
        return ""
    hanzi_count = 0
    out_chars = []
    for ch in text:
        if _HANZI_RE.match(ch):
            if hanzi_count >= max_hanzi:
                break
            hanzi_count += 1
        out_chars.append(ch)
    return "".join(out_chars).strip()


def check_hanzi_density(raw_cues: list, min_ratio: float = MIN_HANZI_DENSITY_RATIO) -> tuple:
    """
    1) Check JP/KR (>5% Hiragana/Katakana/Hangul) on RAW original text first.
    2) Measure Chinese coverage by CUE ratio: (cues with >= 2 Hanzi) / (total non-empty cues).
    Returns (ok: bool, ratio: float, reason: str, message: str).
    """
    total_alpha = 0
    total_jp_kr = 0
    valid_cues = 0
    chinese_cues = 0

    for item in raw_cues or []:
        txt = str(item.get("text", "") if isinstance(item, dict) else item).strip()
        if not txt:
            continue
        valid_cues += 1
        for ch in txt:
            if _JP_KR_RE.match(ch):
                total_jp_kr += 1
                total_alpha += 1
            elif _HANZI_RE.match(ch) or ch.isalpha():
                total_alpha += 1

        hanzi_clean = clean_bilingual_cue_text(txt)
        hanzi_count = len(_HANZI_RE.findall(hanzi_clean))
        if hanzi_count >= 2:
            chinese_cues += 1

    if total_alpha > 0 and (total_jp_kr / total_alpha) > 0.05:
        ratio = round(chinese_cues / valid_cues, 4) if valid_cues else 0.0
        return False, ratio, "non_chinese_jp_kr", "Video này chứa nhiều ký tự tiếng Nhật/Hàn (> 5%) — không phải nội dung tiếng Trung."

    if valid_cues == 0:
        return False, 0.0, "low_chinese_density", "Video này không phải nội dung tiếng Trung (độ phủ câu tiếng Trung < 30%)."

    cue_ratio = chinese_cues / valid_cues
    if cue_ratio < min_ratio:
        return False, round(cue_ratio, 4), "low_chinese_density", "Video này không phải nội dung tiếng Trung (độ phủ câu tiếng Trung < 30%)."
    return True, round(cue_ratio, 4), "", ""


def clean_and_merge_cues(raw_cues: list) -> list:
    """
    Clean bilingual Pinyin+Hanzi cues, drop non-Hanzi intro/outro cues,
    merge consecutive repeated cues (same Hanzi within <= 4s gap) into 1 cue with repeatCount,
    clamp each cue to <= 60 Hanzi, and enforce 15-minute / 120-cue limits.
    """
    if not raw_cues:
        return []
    staged = []
    for item in raw_cues:
        raw_txt = str(item.get("text", "")).strip()
        if not raw_txt:
            continue
        start = round(float(item.get("start", 0.0)), 2)
        end = round(max(start + 0.5, float(item.get("end", start + 2.0))), 2)
        if start >= MAX_VIDEO_DURATION_SEC:
            continue
        end = min(end, float(MAX_VIDEO_DURATION_SEC))
        hanzi_txt = _clamp_cue_hanzi(clean_bilingual_cue_text(raw_txt), MAX_HANZI_PER_CUE)
        is_pinyin_only = (not hanzi_txt) and bool(_TONED_PINYIN_RE.search(raw_txt) or _LATIN_ONLY_LINE_RE.match(raw_txt))
        staged.append({
            "start": start,
            "end": end,
            "text": hanzi_txt,
            "is_pinyin_only": is_pinyin_only,
            "repeatCount": max(1, int(item.get("repeatCount") or 1)),
            "word_timestamps": item.get("word_timestamps") if isinstance(item.get("word_timestamps"), list) else None,
        })

    result = []
    for idx, cur in enumerate(staged):
        if cur["is_pinyin_only"] or not cur["text"]:
            # If adjacent Hanzi cue has same/overlapping timestamp, expand its window if needed and drop this Pinyin-only cue
            for adj_idx in (idx - 1, idx + 1):
                if 0 <= adj_idx < len(staged) and staged[adj_idx]["text"]:
                    adj = staged[adj_idx]
                    overlaps = (abs(cur["start"] - adj["start"]) <= 0.8) or (cur["start"] < adj["end"] and adj["start"] < cur["end"])
                    if overlaps:
                        adj["start"] = min(adj["start"], cur["start"])
                        adj["end"] = max(adj["end"], cur["end"])
                        break
            continue

        entry = {"start": cur["start"], "end": cur["end"], "text": cur["text"]}
        if item_words := cur.get("word_timestamps"):
            entry["word_timestamps"] = item_words
        hz_len = len(_HANZI_RE.findall(cur["text"]))
        if hz_len >= 12 and not re.search(r"[。！？!?]", cur["text"]) and not cur.get("word_timestamps"):
            entry["needs_split"] = True
        result.append(entry)
        if len(result) >= MAX_CUES_PER_LESSON:
            break
    return detect_repeat_clusters(result)


def parse_vtt_to_cues(vtt_content: str):
    lines = vtt_content.replace("\r\n", "\n").split("\n")
    cues = []
    time_pattern = re.compile(
        r"(\d{2}:)?(\d{2}):(\d{2})\.(\d{3})\s-->\s(\d{2}:)?(\d{2}):(\d{2})\.(\d{3})"
    )

    def to_sec(h, m, s, ms):
        hours = int(h[:-1]) if h else 0
        return round(hours * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0, 2)

    i = 0
    while i < len(lines):
        match = time_pattern.search(lines[i])
        if match:
            start = to_sec(match.group(1), match.group(2), match.group(3), match.group(4))
            end = to_sec(match.group(5), match.group(6), match.group(7), match.group(8))
            i += 1
            text_lines = []
            while i < len(lines) and lines[i].strip() != "":
                clean = re.sub(r"<[^>]+>", "", lines[i]).strip()
                if clean and (not text_lines or text_lines[-1] != clean):
                    text_lines.append(clean)
                i += 1
            full_text = "\n".join(text_lines).strip()
            if full_text:
                cues.append({"start": start, "end": end, "text": full_text})
        else:
            i += 1
    return clean_and_merge_cues(cues)


@app.get("/health")
def health_check():
    return {"status": "ok"}


ZH_SUB_LANGS = ["zh-Hans", "zh-CN", "zh-Hant", "zh-TW", "zh"]


def extract_youtube_id(url: str):
    patterns = [
        r"(?:v=|/v/|youtu\.be/|/embed/|/shorts/|/live/)([A-Za-z0-9_-]{11})",
        r"^([A-Za-z0-9_-]{11})$",
    ]
    for pat in patterns:
        m = re.search(pat, url)
        if m:
            return m.group(1)
    return None


def classify_yt_error(exc: Exception) -> str:
    msg = str(exc).lower()
    if "429" in msg or "too many requests" in msg or "rate limit" in msg:
        return "rate_limited"
    if (
        "sign in to confirm" in msg
        or "not a bot" in msg
        or "bot" in msg
        or "captcha" in msg
        or "http error 403" in msg
        or "403: forbidden" in msg
    ):
        return "blocked_bot"
    if "private video" in msg or "this video is private" in msg or "members-only" in msg or "video unavailable" in msg:
        return "private"
    if "transcriptsdisabled" in msg or "subtitles are disabled" in msg or "no transcript" in msg:
        return "no_captions"
    return "unknown"


def _mask_secret(text: str) -> str:
    cleaned = re.sub(r"AIza[A-Za-z0-9_-]+", "AIza***", str(text or ""))
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if gemini_key:
        cleaned = cleaned.replace(gemini_key, "AIza***")
    cookies_txt = os.getenv("YOUTUBE_COOKIES_TXT", "").strip()
    if cookies_txt:
        cleaned = cleaned.replace(cookies_txt, "[COOKIES_REDACTED]")
    return cleaned


def _error_response(status_code: int, stage: str, reason: str, available_langs=None, detail: str = ""):
    masked_detail = _mask_secret(detail).strip()[:200]
    return JSONResponse(
        status_code=status_code,
        content={
            "ok": False,
            "stage": stage,
            "reason": reason,
            "available_langs": available_langs if available_langs is not None else [],
            "detail": masked_detail,
        },
    )


def _fetch_via_gemini_youtube(video_id: str):
    """
    Tầng dự phòng cuối dùng google-genai đọc trực tiếp URL YouTube nếu có GEMINI_API_KEY.
    Trả về (cues_or_none, reason_or_none, masked_detail).
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not genai or not api_key or not video_id:
        return None, "unknown", "Chưa cấu hình GEMINI_API_KEY trên máy chủ."

    model_name = os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"
    prompt = (
        "Hãy nghe và chép lại toàn bộ lời thoại tiếng Trung trong video YouTube này. "
        "Trả về DUY NHẤT một mảng JSON hợp lệ có dạng: "
        '[{"start": 0.0, "end": 3.5, "text": "câu tiếng Trung"}]. '
        "Không thêm giải thích hay markdown."
    )
    try:
        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=model_name,
            contents=[
                {"file_data": {"file_uri": f"https://www.youtube.com/watch?v={video_id}"}},
                prompt,
            ],
            config={
                "response_mime_type": "application/json",
                "temperature": 0.2,
            },
        )
        raw = (resp.text or "").strip()
        cleaned = re.sub(r"```json\s*|```", "", raw, flags=re.IGNORECASE).strip()
        m = re.search(r"\[[\s\S]*\]", cleaned)
        if not m:
            return None, "no_captions", _mask_secret(cleaned)[:200]
        parsed = json.loads(m.group(0))
        if not isinstance(parsed, list):
            return None, "no_captions", _mask_secret(cleaned)[:200]
        cues = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            txt = str(item.get("text", "")).strip()
            if not txt:
                continue
            s = round(float(item.get("start", 0.0) or 0.0), 2)
            e = round(max(s + 0.8, float(item.get("end", s + 3.0) or (s + 3.0))), 2)
            cues.append({"start": s, "end": e, "text": txt})
        cues = clean_and_merge_cues(cues)
        if cues:
            return cues, None, ""
        return None, "no_captions", "Gemini không trích xuất được câu tiếng Trung nào."
    except Exception as exc:
        reason = classify_yt_error(exc)
        return None, reason, _mask_secret(str(exc))[:200]


def fetch_via_transcript_api(video_id: str):
    """
    Returns tuple: (cues_or_none, failure_reason_or_none, available_langs, detail)
    """
    if not YouTubeTranscriptApi or not video_id:
        return None, "unknown", [], "youtube-transcript-api chưa sẵn sàng."
    available_langs = []
    try:
        transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
        available_langs = sorted(
            {t.language_code for t in transcript_list if getattr(t, "language_code", None)}
        )
        transcript = None
        try:
            transcript = transcript_list.find_manually_created_transcript(ZH_SUB_LANGS)
        except Exception:
            try:
                transcript = transcript_list.find_generated_transcript(ZH_SUB_LANGS)
            except Exception:
                for t in transcript_list:
                    if (getattr(t, "language_code", "") or "").lower().startswith("zh"):
                        transcript = t
                        break

        if not transcript:
            return None, "no_zh_caption", available_langs, "Không tìm thấy phụ đề tiếng Trung có sẵn — hãy thử Phương án A (Gemini), B (Audio/Video) hoặc D (Dán phụ đề thủ công)."

        raw_items = transcript.fetch()
        raw_for_density = [{"text": str(item.get("text", ""))} for item in raw_items if str(item.get("text", "")).strip()]
        density_ok, _, density_reason, density_msg = check_hanzi_density(raw_for_density)
        if not density_ok:
            return None, density_reason, available_langs, density_msg
        cues = []
        for item in raw_items:
            text = str(item.get("text", "")).strip()
            if not text:
                continue
            start = round(float(item.get("start", 0.0)), 2)
            dur = float(item.get("duration", 2.0))
            end = round(max(start + 0.5, start + dur), 2)
            cues.append({"start": start, "end": end, "text": text})
        cues = clean_and_merge_cues(cues)
        if cues:
            return cues, None, available_langs, ""
        return None, "no_captions", available_langs, "Transcript rỗng."
    except Exception as exc:
        return None, classify_yt_error(exc), available_langs, _mask_secret(str(exc))[:200]


def _has_chinese_lang(langs):
    zh_lower = {l.lower() for l in ZH_SUB_LANGS}
    return any(l.lower() in zh_lower or l.lower().startswith("zh") for l in langs)


def _detect_chinese_audio_via_samples(audio_path: str, tmpdir: str, duration_sec: float) -> tuple:
    """
    Sample 2 short 15s clips at 20% and 50% of video duration to avoid intro music / VI intros.
    Allows full transcription if at least 1 sample is Chinese (zh, zh-cn, zh-tw).
    """
    sample_paths = []
    if duration_sec > 30:
        for idx, ratio in enumerate((0.20, 0.50)):
            offset = max(0.0, round(duration_sec * ratio, 2))
            clip_dur = min(15.0, max(5.0, duration_sec - offset))
            out_sample = os.path.join(tmpdir, f"lang_sample_{idx}.wav")
            try:
                proc = subprocess.run(
                    [
                        "ffmpeg", "-y", "-ss", str(offset), "-t", str(clip_dur),
                        "-i", audio_path, "-ar", "16000", "-ac", "1", out_sample,
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20,
                )
                if proc.returncode == 0 and os.path.exists(out_sample) and os.path.getsize(out_sample) > 0:
                    sample_paths.append(out_sample)
            except Exception:
                pass

    if not sample_paths:
        sample_paths = [audio_path]

    detected_langs = []
    for sp in sample_paths:
        try:
            _, stt_info = whisper_model.transcribe(sp, vad_filter=True, beam_size=1)
            lang = str(getattr(stt_info, "language", "") or "").lower().strip()
            if lang:
                detected_langs.append(lang)
                if lang in ("zh", "zh-cn", "zh-tw") or lang.startswith("zh"):
                    return True, detected_langs
        except Exception:
            continue

    if detected_langs:
        return False, detected_langs
    return True, []


def _filter_cues_by_range(cues: list, start_sec: Optional[float], end_sec: Optional[float]) -> list:
    if not cues:
        return []
    if start_sec is None and end_sec is None:
        return cues
    s_min = float(start_sec) if start_sec is not None else 0.0
    e_max = float(end_sec) if end_sec is not None else float("inf")
    return [c for c in cues if float(c.get("start", 0)) >= s_min and float(c.get("start", 0)) < e_max][:MAX_CUES_PER_LESSON]


@app.post("/api/fetch-captions")
def fetch_captions(req: FetchRequest, request: Request):
    check_ip_rate_limit(request)
    url = req.youtube_url.strip()
    if not url:
        return _error_response(400, "transcript_api", "unknown", [], "Thiếu đường dẫn YouTube.")

    last_stage = "transcript_api"
    last_reason = "unknown"
    last_detail = ""
    last_langs = []
    last_status = 502

    # TẦNG 1: youtube-transcript-api (nhanh nhất, không tải video)
    video_id = extract_youtube_id(url)
    if video_id:
        t1_cues, t1_reason, t1_langs, t1_detail = fetch_via_transcript_api(video_id)
        if t1_cues:
            return {"ok": True, "source": "youtube_transcript_api", "cues": _filter_cues_by_range(t1_cues, req.start_sec, req.end_sec)}
        if t1_reason in ("no_zh_caption", "no_chinese_captions", "non_chinese_jp_kr", "low_chinese_density"):
            status = 422 if t1_reason in ("non_chinese_jp_kr", "low_chinese_density") else 404
            return _error_response(status, "transcript_api", t1_reason, t1_langs, t1_detail)
        last_reason = t1_reason or "unknown"
        last_detail = t1_detail
        last_langs = t1_langs

    with tempfile.TemporaryDirectory() as tmpdir:
        # TẦNG 2: yt-dlp giả lập client di động/TV + Cookies tùy chọn (không bao giờ log cookies)
        base_opts = {
            "quiet": True,
            "no_warnings": True,
            "extractor_args": {"youtube": {"player_client": ["tv_embedded", "android", "ios"]}},
        }
        cookies_txt = os.getenv("YOUTUBE_COOKIES_TXT", "").strip()
        if cookies_txt:
            cookie_path = os.path.join(tmpdir, "cookies.txt")
            with open(cookie_path, "w", encoding="utf-8") as cf:
                cf.write(cookies_txt)
            base_opts["cookiefile"] = cookie_path

        # Kiểm tra danh sách ngôn ngữ phụ đề trước (KHÔNG tải video/audio)
        available_langs = []
        video_duration = 0.0
        probe_failed = False
        try:
            probe_opts = {**base_opts, "skip_download": True}
            with yt_dlp.YoutubeDL(probe_opts) as ydl:
                info = ydl.extract_info(url, download=False) or {}
            video_duration = float(info.get("duration") or 0.0)
            subs = info.get("subtitles") or {}
            auto_subs = info.get("automatic_captions") or {}
            available_langs = sorted(
                {k for k in list(subs.keys()) + list(auto_subs.keys()) if k and k != "live_chat"}
            )
            last_langs = available_langs
        except Exception as exc:
            probe_failed = True
            last_stage = "ytdlp_subs"
            last_reason = classify_yt_error(exc)
            last_detail = _mask_secret(str(exc))[:200]
            last_status = 429 if last_reason == "rate_limited" else (403 if last_reason in ("blocked_bot", "private") else 502)

        if not probe_failed:
            # Nếu không có phụ đề tiếng Trung -> trả về no_zh_caption ngay, KHÔNG tự gọi Whisper/Gemini đốt token
            if not available_langs or not _has_chinese_lang(available_langs):
                return _error_response(
                    404,
                    "ytdlp_subs",
                    "no_zh_caption",
                    available_langs,
                    "Không tìm thấy phụ đề tiếng Trung có sẵn — hãy thử Phương án A (Gemini), B (Audio/Video) hoặc D (Dán phụ đề thủ công).",
                )

            # Nếu có phụ đề tiếng Trung -> tải phụ đề .vtt và KHÔNG tải âm thanh
            if available_langs and _has_chinese_lang(available_langs):
                try:
                    sub_opts = {
                        **base_opts,
                        "skip_download": True,
                        "writesubtitles": True,
                        "writeautomaticsub": True,
                        "subtitleslangs": ZH_SUB_LANGS,
                        "subtitlesformat": "vtt",
                        "outtmpl": os.path.join(tmpdir, "sub.%(ext)s"),
                    }
                    with yt_dlp.YoutubeDL(sub_opts) as ydl:
                        ydl.download([url])
                    vtt_files = [f for f in os.listdir(tmpdir) if f.endswith(".vtt")]
                    if vtt_files:
                        with open(os.path.join(tmpdir, vtt_files[0]), "r", encoding="utf-8") as f:
                            cues = parse_vtt_to_cues(f.read())
                        if cues:
                            return {"ok": True, "source": "youtube_cc", "cues": cues}
                    last_stage = "ytdlp_subs"
                    last_reason = "no_captions"
                    last_status = 404
                except Exception as exc:
                    last_stage = "ytdlp_subs"
                    last_reason = classify_yt_error(exc)
                    last_detail = _mask_secret(str(exc))[:200]
                    last_status = 429 if last_reason == "rate_limited" else (403 if last_reason in ("blocked_bot", "private") else 502)
            elif not req.use_whisper_fallback:
                last_stage = "ytdlp_subs"
                last_reason = "no_captions"
                last_status = 404
            else:
                # Chỉ tải âm thanh khi video thực sự không có phụ đề nào
                audio_path = None
                try:
                    audio_opts = {
                        **base_opts,
                        "format": "bestaudio[ext=m4a]/bestaudio/best",
                        "outtmpl": os.path.join(tmpdir, "audio.%(ext)s"),
                    }
                    with yt_dlp.YoutubeDL(audio_opts) as ydl:
                        ydl.download([url])
                    audio_files = [f for f in os.listdir(tmpdir) if f.startswith("audio.")]
                    if audio_files:
                        audio_path = os.path.join(tmpdir, audio_files[0])
                except Exception as exc:
                    last_stage = "ytdlp_audio"
                    last_reason = classify_yt_error(exc)
                    last_detail = _mask_secret(str(exc))[:200]
                    last_status = 429 if last_reason == "rate_limited" else (403 if last_reason in ("blocked_bot", "private") else 502)

                if audio_path and os.path.exists(audio_path):
                    is_zh_audio, detected_langs = _detect_chinese_audio_via_samples(audio_path, tmpdir, video_duration)
                    if not is_zh_audio:
                        return _error_response(
                            422,
                            "whisper_stt",
                            "non_chinese_audio",
                            detected_langs,
                            f"Cả 2 đoạn mẫu (20% & 50%) đều không phải tiếng Trung ({', '.join(detected_langs)}).",
                        )
                    segments, _ = whisper_model.transcribe(
                        audio_path,
                        language="zh",
                        word_timestamps=True,
                        vad_filter=True,
                        vad_parameters={
                            "min_silence_duration_ms": 250,
                            "speech_pad_ms": 150,
                            "min_speech_duration_ms": 120,
                        },
                        beam_size=5,
                    )
                    cues = []
                    for seg in segments:
                        seg_txt = seg.text.strip()
                        if not seg_txt:
                            continue
                        w_list = [
                            {
                                "word": str(getattr(w, "word", "")).strip(),
                                "start": round(float(getattr(w, "start", seg.start)), 2),
                                "end": round(float(getattr(w, "end", seg.end)), 2),
                            }
                            for w in (getattr(seg, "words", None) or [])
                            if str(getattr(w, "word", "")).strip()
                        ]
                        cues.append({
                            "start": round(seg.start, 2),
                            "end": round(seg.end, 2),
                            "text": seg_txt,
                            "asr_original": seg_txt,
                            "word_timestamps": w_list,
                        })
                    cues = clean_and_merge_cues(cues)
                    if cues:
                        post_ok, _, post_reason, post_msg = check_hanzi_density(cues)
                        if not post_ok:
                            return _error_response(422, "whisper_stt", post_reason, detected_langs, post_msg)
                        return {"ok": True, "source": "faster_whisper", "cues": _filter_cues_by_range(cues, req.start_sec, req.end_sec)}
                    last_stage = "ytdlp_audio"
                    last_reason = "no_captions"
                    last_status = 404
                elif last_stage != "ytdlp_audio":
                    last_stage = "ytdlp_audio"
                    last_reason = "unknown"
                    last_detail = "Không thể tải luồng âm thanh từ video này."
                    last_status = 502

    # TẦNG 3 (DỰ PHÒNG): Gọi Gemini đọc trực tiếp URL YouTube nếu có GEMINI_API_KEY trên Render
    if video_id and os.getenv("GEMINI_API_KEY", "").strip():
        gem_cues, gem_reason, gem_detail = _fetch_via_gemini_youtube(video_id)
        if gem_cues:
            return {"ok": True, "source": "backend_gemini", "cues": gem_cues}
        return _error_response(
            502 if gem_reason != "rate_limited" else 429,
            "backend_gemini",
            gem_reason or last_reason,
            last_langs,
            gem_detail or last_detail,
        )

    return _error_response(last_status, last_stage, last_reason, last_langs, last_detail)
