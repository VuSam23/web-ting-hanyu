import os
import re
import tempfile
import subprocess
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from faster_whisper import WhisperModel
from translate import router as translate_router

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


@app.post("/api/fetch-captions")
def fetch_captions(req: FetchRequest):
    url = req.youtube_url.strip()
    if not url:
        raise HTTPException(status_code=400, detail="Thiếu đường dẫn YouTube.")

    with tempfile.TemporaryDirectory() as tmpdir:
        # BƯỚC 1: Thử lấy phụ đề tiếng Trung có sẵn (CC hoặc tự động) bằng yt-dlp
        sub_cmd = [
            "yt-dlp",
            "--skip-download",
            "--write-sub",
            "--write-auto-sub",
            "--sub-lang",
            "zh-Hans,zh-CN,zh,zh-Hant",
            "--sub-format",
            "vtt",
            "-o",
            os.path.join(tmpdir, "sub"),
            url,
        ]
        subprocess.run(sub_cmd, capture_output=True, text=True)

        vtt_files = [f for f in os.listdir(tmpdir) if f.endswith(".vtt")]
        if vtt_files:
            with open(os.path.join(tmpdir, vtt_files[0]), "r", encoding="utf-8") as f:
                cues = parse_vtt_to_cues(f.read())
            if cues:
                return {"source": "youtube_cc", "cues": cues}

        # BƯỚC 2: Nếu video không có CC, tải audio nhẹ và chép lời bằng Whisper
        if not req.use_whisper_fallback:
            raise HTTPException(status_code=404, detail="Video không có sẵn phụ đề tiếng Trung.")

        audio_path = os.path.join(tmpdir, "audio.m4a")
        audio_cmd = [
            "yt-dlp",
            "-f",
            "bestaudio[ext=m4a]/bestaudio",
            "-o",
            audio_path,
            url,
        ]
        res = subprocess.run(audio_cmd, capture_output=True, text=True)
        if res.returncode != 0 or not os.path.exists(audio_path):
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
