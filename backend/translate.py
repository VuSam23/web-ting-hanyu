import os
import re
import time
import json
import asyncio
from collections import defaultdict, deque
from typing import List, Optional
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from deep_translator import GoogleTranslator
from rate_limit import check_ip_rate_limit, consume_daily_ai_batch

try:
    from google import genai
except ImportError:
    genai = None

router = APIRouter()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
genai_client = genai.Client(api_key=GEMINI_API_KEY) if (genai and GEMINI_API_KEY) else None

# Bộ nhớ đệm (Cache) tránh gọi lại API cho cùng một câu hoặc từ
_TRANSLATE_CACHE: dict[str, str] = {}
_LOOKUP_CACHE: dict[str, dict] = {}

# Giới hạn tần suất theo IP (tối đa 25 lượt gọi / 60 giây)
_IP_HITS: dict[str, deque] = defaultdict(deque)
RATE_LIMIT_MAX = 25
RATE_LIMIT_WINDOW = 60.0

BATCH_PROMPT = (
    "Dịch các câu tiếng Trung sau sang tiếng Việt thoát ý, tự nhiên theo đúng ngữ cảnh hội thoại "
    "(tránh dịch từng chữ rời rạc), giữ nguyên tên riêng, không thêm giải thích và TUYỆT ĐỐI KHÔNG chứa ký tự chữ Hán trong bản dịch tiếng Việt. "
    "Trả về DUY NHẤT một mảng JSON các chuỗi, đúng thứ tự và đúng số lượng {n} phần tử. "
    "Câu nào không hiểu thì bắt đầu bằng dấu '?' thay vì đoán.\n\n{items}"
)

PUNCTUATE_ONLY_PROMPT = (
    "CHỈ thêm dấu câu tiếng Trung (。！？，) vào các câu sau để ngắt câu tự nhiên. "
    "TUYỆT ĐỐI KHÔNG thêm, bớt, sửa hoặc đổi bất kỳ chữ Hán nào. "
    "Trả về DUY NHẤT một mảng JSON gồm đúng {n} chuỗi theo đúng thứ tự.\n\n{items}"
)

LOOKUP_PROMPT = (
    "Giải thích ngắn gọn từ tiếng Trung '{word}' trong ngữ cảnh câu: '{context}'. "
    "Trả về DUY NHẤT JSON hợp lệ có dạng: "
    "{{\"meaning\": \"nghĩa tiếng Việt ngắn gọn trong ngữ cảnh này\", \"pos\": \"từ loại (vd: Danh từ, Động từ)\", \"note\": \"lưu ý cách dùng ngắn gọn 1 câu\"}}."
)


def _get_client_ip(request: Request) -> str:
    # Render/reverse-proxy đặt IP thật ở header X-Forwarded-For (chỉ tin cậy khi chạy sau proxy)
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        first_ip = xff.split(",")[0].strip()
        if first_ip:
            return first_ip
    return request.client.host if request.client else "unknown"


def _check_rate_limit(request: Request):
    ip = _get_client_ip(request)
    now = time.time()
    q = _IP_HITS[ip]
    while q and now - q[0] > RATE_LIMIT_WINDOW:
        q.popleft()
    if len(q) >= RATE_LIMIT_MAX:
        raise HTTPException(
            status_code=429,
            detail="Bạn thao tác quá nhanh. Vui lòng đợi 1 phút rồi thử lại."
        )
    q.append(now)


def _has_hanzi(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text))


def _get_gemini_model() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"


def _is_invalid_model_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        "404" in msg
        or "not_found" in msg
        or "not found" in msg
        or "invalid model" in msg
        or "does not exist" in msg
        or ("model" in msg and ("invalid" in msg or "unsupported" in msg))
    )


def _translate_via_gemini(
    texts: List[str],
    context_only: Optional[List[str]] = None,
    batch_ids: Optional[List[int]] = None,
) -> tuple[Optional[List[str]], Optional[str]]:
    if not genai_client or not texts:
        return None, None
    ids = batch_ids if (batch_ids and len(batch_ids) == len(texts)) else list(range(1, len(texts) + 1))
    items = "\n".join(f"[id={ids[i]}] {t}" for i, t in enumerate(texts))
    context_block = ""
    if context_only:
        ctx_lines = "\n".join(f"- {c}" for c in context_only[-2:] if str(c).strip())
        if ctx_lines:
            context_block = (
                "Ngữ cảnh 2 câu trước đó (CHỈ ĐỂ THAM KHẢO NGÔI XƯNG VÀ MẠCH HỘI THOẠI, "
                "TUYỆT ĐỐI KHÔNG DỊCH LẠI VÀ KHÔNG ĐƯA VÀO MẢNG KẾT QUẢ):\n"
                f"{ctx_lines}\n\n"
            )
    prompt = context_block + BATCH_PROMPT.format(n=len(texts), items=items)
    model_name = _get_gemini_model()

    for attempt in range(3):
        try:
            resp = genai_client.models.generate_content(
                model=model_name,
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "temperature": 0.2,
                },
            )
            raw = (resp.text or "").strip()
            parsed = json.loads(raw)
            if isinstance(parsed, list) and len(parsed) == len(texts):
                cleaned = [str(x).strip() for x in parsed]
                if all(c and not _has_hanzi(c) for c in cleaned):
                    return cleaned, None
        except Exception as exc:
            if _is_invalid_model_error(exc):
                return None, "invalid_model"
            if attempt < 2:
                time.sleep(1.5)
            continue
    return None, None


def _translate_via_fallback(texts: List[str]) -> Optional[List[str]]:
    if not texts:
        return []
    try:
        translator = GoogleTranslator(source="zh-CN", target="vi")
        res = translator.translate_batch(texts)
        if isinstance(res, list) and len(res) == len(texts):
            return [str(x or "").strip() for x in res]
    except Exception:
        pass

    # Thử dịch từng câu lẻ nếu translate_batch lỗi
    results = []
    for t in texts:
        try:
            translator = GoogleTranslator(source="zh-CN", target="vi")
            results.append(str(translator.translate(t) or "").strip())
        except Exception:
            results.append("")
    return results if any(results) else None


MAX_TRANSLATE_ITEMS = 60
MAX_TRANSLATE_CHARS = 6000


class TranslateRequest(BaseModel):
    texts: List[str] = Field(..., max_length=MAX_TRANSLATE_ITEMS)
    context_only: List[str] = Field(default_factory=list, max_length=4)
    batch_ids: Optional[List[int]] = None


@router.post("/api/translate")
async def api_translate(req: TranslateRequest, request: Request):
    check_ip_rate_limit(request)
    raw_texts = [t.strip() for t in req.texts]
    if sum(len(t) for t in raw_texts) > MAX_TRANSLATE_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"Tổng độ dài văn bản vượt quá giới hạn {MAX_TRANSLATE_CHARS} ký tự mỗi lượt."
        )
    if not raw_texts:
        return {"translations": [], "source": "empty", "draft": True}

    output: List[Optional[str]] = [None] * len(raw_texts)
    uncached_indices = []
    uncached_texts = []

    for idx, txt in enumerate(raw_texts):
        if not txt:
            output[idx] = ""
        elif txt in _TRANSLATE_CACHE:
            output[idx] = _TRANSLATE_CACHE[txt]
        else:
            uncached_indices.append(idx)
            uncached_texts.append(txt)

    source_used = "cache"
    if uncached_texts:
        batch_size = 25
        translated_all: List[str] = []
        used_gemini = False
        used_fallback = False

        invalid_model_err = False
        for start in range(0, len(uncached_texts), batch_size):
            consume_daily_ai_batch(1)
            if start > 0:
                await asyncio.sleep(1.5)
            chunk = uncached_texts[start : start + batch_size]
            ctx = uncached_texts[max(0, start - 2) : start] if start > 0 else req.context_only
            b_ids = req.batch_ids[start : start + batch_size] if (req.batch_ids and len(req.batch_ids) >= start + len(chunk)) else None
            gem_res, gem_err = _translate_via_gemini(chunk, context_only=ctx, batch_ids=b_ids)
            if gem_err == "invalid_model":
                invalid_model_err = True
            if gem_res is not None:
                translated_all.extend(gem_res)
                used_gemini = True
            else:
                fb_res = _translate_via_fallback(chunk)
                if fb_res is not None:
                    translated_all.extend(fb_res)
                    used_fallback = True
                else:
                    translated_all.extend([""] * len(chunk))

        for idx, tr_text in zip(uncached_indices, translated_all):
            output[idx] = tr_text
            if tr_text:
                _TRANSLATE_CACHE[raw_texts[idx]] = tr_text

        if used_gemini and not used_fallback:
            source_used = "gemini"
        elif used_fallback and not used_gemini:
            source_used = "deep_translator"
        elif used_gemini and used_fallback:
            source_used = "hybrid"
        else:
            return {
                "translations": [x or "" for x in output],
                "source": "failed",
                "draft": True,
                "error": "Không thể dịch tự động lúc này (chưa cấu hình GEMINI_API_KEY hoặc lỗi mạng). Vui lòng tự nhập bản dịch."
            }

    resp_payload = {
        "translations": [x or "" for x in output],
        "source": source_used,
        "draft": True,
    }
    if uncached_texts and invalid_model_err:
        resp_payload["error"] = "Tên model không hợp lệ"
    return resp_payload


class PunctuateRequest(BaseModel):
    texts: List[str] = Field(..., max_length=25)


def _strip_punct_and_spaces(text: str) -> str:
    return re.sub(r"[\s.,!?;:\"'。！？，、；：“”‘’（）()《》【】—…·\-]+", "", str(text or ""))


@router.post("/api/punctuate-split")
async def api_punctuate_split(req: PunctuateRequest, request: Request):
    check_ip_rate_limit(request)
    texts = [str(t or "").strip() for t in req.texts]
    if not texts:
        return {"ok": True, "punctuated": [], "invariant_passed": []}
    if not genai_client:
        return {"ok": True, "punctuated": texts, "invariant_passed": [True] * len(texts), "source": "no_ai"}

    consume_daily_ai_batch(1)
    items = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts))
    prompt = PUNCTUATE_ONLY_PROMPT.format(n=len(texts), items=items)
    model_name = _get_gemini_model()

    for attempt in range(2):
        try:
            resp = genai_client.models.generate_content(
                model=model_name,
                contents=prompt,
                config={"response_mime_type": "application/json", "temperature": 0.0},
            )
            parsed = json.loads((resp.text or "").strip())
            if isinstance(parsed, list) and len(parsed) == len(texts):
                out = []
                passed = []
                for orig, ai_txt in zip(texts, parsed):
                    cand = str(ai_txt or "").strip()
                    if cand and _strip_punct_and_spaces(cand) == _strip_punct_and_spaces(orig):
                        out.append(cand)
                        passed.append(True)
                    else:
                        out.append(orig)
                        passed.append(False)
                return {"ok": True, "punctuated": out, "invariant_passed": passed, "source": "gemini"}
        except Exception:
            if attempt == 0:
                await asyncio.sleep(1.0)
    return {"ok": True, "punctuated": texts, "invariant_passed": [False] * len(texts), "source": "fallback"}


@router.get("/api/lookup")
def api_lookup(word: str, request: Request, context: str = ""):
    check_ip_rate_limit(request)
    w = word.strip()
    ctx = context.strip()[:200]
    if not w:
        raise HTTPException(status_code=400, detail="Thiếu từ cần tra.")

    cache_key = f"{w}||{ctx}"
    if cache_key in _LOOKUP_CACHE:
        return _LOOKUP_CACHE[cache_key]

    # Tầng 1: Gemini tra từ theo đúng ngữ cảnh câu
    model_error = None
    if genai_client:
        try:
            prompt = LOOKUP_PROMPT.format(word=w, context=ctx or w)
            resp = genai_client.models.generate_content(
                model=_get_gemini_model(),
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "temperature": 0.2,
                },
            )
            data = json.loads((resp.text or "").strip())
            if isinstance(data, dict) and data.get("meaning"):
                result = {
                    "word": w,
                    "meaning": str(data.get("meaning", "")).strip(),
                    "pos": str(data.get("pos", "")).strip(),
                    "note": str(data.get("note", "")).strip(),
                    "source": "gemini",
                    "draft": True,
                }
                _LOOKUP_CACHE[cache_key] = result
                return result
        except Exception as exc:
            if _is_invalid_model_error(exc):
                model_error = "Tên model không hợp lệ"

    # Tầng 2: Fallback sang deep-translator
    try:
        meaning = GoogleTranslator(source="zh-CN", target="vi").translate(w)
        result = {
            "word": w,
            "meaning": str(meaning or "").strip(),
            "pos": "",
            "note": "",
            "source": "deep_translator",
            "draft": True,
        }
        if model_error:
            result["error"] = model_error
        _LOOKUP_CACHE[cache_key] = result
        return result
    except Exception:
        payload = {
            "word": w,
            "meaning": "",
            "pos": "",
            "note": "",
            "source": "failed",
            "draft": True,
        }
        if model_error:
            payload["error"] = model_error
        return payload
