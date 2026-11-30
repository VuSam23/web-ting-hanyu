import os
import re
import tempfile
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from faster_whisper import WhisperModel
import yt_dlp
from translate import router as translate_router

try:
    from youtube_transcript_api import YouTubeTranscriptApi
except ImportError:
    YouTubeTranscriptApi = None

app = FastAPI(title="HanFlow Chinese Caption Extractor")

DEFAULT_ALLOWED_ORIGINS = [
    "https://vusam23.github.io",
    "http://localhost:5500",
    "http://127.0.0.1:5500",
]
_raw_origins = os.getenv("ALLOWED_ORIGINS", "").strip()
allowed_origins = (
    [o.strip().rstrip("/") for o in _raw_origins.split(",") if o.strip()]
    if _raw_origins
    else DEFAULT_ALLOWED_ORIGINS
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(translate_router)

# Tải sẵn mô hình Whisper nhỏ gọn (tự động dùng CPU int8 hoặc GPU nếu có)
whisper_model = WhisperModel("tiny", device="cpu", compute_type="int8")


class FetchRequest(BaseModel):
    youtube_url: str
    use_whisper_fallback: bool = True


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
            full_text = " ".join(text_lines).strip()
            if full_text and (not cues or cues[-1]["text"] != full_text):
                cues.append({"start": start, "end": end, "text": full_text})
        else:
            i += 1
    return cues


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


def fetch_via_transcript_api(video_id: str):
    if not YouTubeTranscriptApi or not video_id:
        return None
    try:
        transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
        transcript = None
        try:
            transcript = transcript_list.find_manually_created_transcript(ZH_SUB_LANGS)
        except Exception:
            try:
                transcript = transcript_list.find_generated_transcript(ZH_SUB_LANGS)
            except Exception:
                for t in transcript_list:
                    if (t.language_code or "").lower().startswith("zh"):
                        transcript = t
                        break
        if not transcript:
            return None

        raw_items = transcript.fetch()
        cues = []
        for item in raw_items:
            text = re.sub(r"\s+", " ", str(item.get("text", ""))).strip()
            if not text:
                continue
            start = round(float(item.get("start", 0.0)), 2)
            dur = float(item.get("duration", 2.0))
            end = round(max(start + 0.5, start + dur), 2)
            cues.append({"start": start, "end": end, "text": text})
        return cues or None
    except Exception:
        return None


@app.post("/api/fetch-captions")
def fetch_captions(req: FetchRequest):
    url = req.youtube_url.strip()
    if not url:
        raise HTTPException(status_code=400, detail="Thiếu đường dẫn YouTube.")

    # TẦNG 1: youtube-transcript-api (nhanh nhất, không tải video)
    video_id = extract_youtube_id(url)
    if video_id:
        t1_cues = fetch_via_transcript_api(video_id)
        if t1_cues:
            return {"source": "youtube_transcript_api", "cues": t1_cues}

    with tempfile.TemporaryDirectory() as tmpdir:
        # TẦNG 2 & 3: yt-dlp giả lập client di động/TV + Cookies tùy chọn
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

        # Thử lấy phụ đề tiếng Trung qua yt-dlp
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
        except Exception:
            pass

        vtt_files = [f for f in os.listdir(tmpdir) if f.endswith(".vtt")]
        if vtt_files:
            with open(os.path.join(tmpdir, vtt_files[0]), "r", encoding="utf-8") as f:
                cues = parse_vtt_to_cues(f.read())
            if cues:
                return {"source": "youtube_cc", "cues": cues}

        # Fallback: Tải luồng audio nhẹ và chép lời bằng faster-whisper
        if not req.use_whisper_fallback:
            raise HTTPException(status_code=404, detail="Video không có sẵn phụ đề tiếng Trung.")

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
        except Exception:
            audio_path = None

        if not audio_path or not os.path.exists(audio_path):
            raise HTTPException(status_code=502, detail="Không thể tải luồng âm thanh từ video này.")

        segments, _ = whisper_model.transcribe(
            audio_path,
            language="zh",
            vad_filter=True,
            beam_size=5,
        )
        cues = [
            {"start": round(seg.start, 2), "end": round(seg.end, 2), "text": seg.text.strip()}
            for seg in segments
            if seg.text.strip()
        ]
        return {"source": "faster_whisper", "cues": cues}
