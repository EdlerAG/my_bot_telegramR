import aiohttp
from aiohttp import ClientTimeout
import json
import base64
import re
from datetime import datetime
import pytz
from config import GEMINI_KEY, TIMEZONE, logger
from utils import clean_json_response, get_weather, get_video_transcript
from locales import t

# Google час від часу вимикає моделі: https://ai.google.dev/gemini-api/docs/deprecations
# Друга модель легша: відповідає, коли перша перевантажена, вичерпала ліміт або її вже вимкнули.
MODELS = ("gemini-3.8-flash", "gemini-3.5-flash-lite")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
REQUEST_TIMEOUT = ClientTimeout(total=40, connect=10)

REPLY_FIELDS = {
    "type": "object",
    "properties": {
        "is_reminder": {"type": "boolean"},
        "task": {"type": ["string", "null"]},
        "time": {"type": ["string", "null"], "description": "YYYY-MM-DD HH:MM:SS"},
        "recurrence": {"type": ["string", "null"], "description": "daily, weekly or null"},
        "save_note": {"type": ["string", "null"]},
        "reply": {"type": "string"},
    },
    "required": ["is_reminder", "task", "time", "recurrence", "save_note", "reply"],
}

def turn(role, *parts):
    return {"role": role, "parts": [{"text": p} if isinstance(p, str) else p for p in parts]}

def file_part(path, mime):
    with open(path, "rb") as f:
        return {"inlineData": {"mimeType": mime, "data": base64.b64encode(f.read()).decode()}}

async def gemini(contents, system, **config):
    """Відповідь моделі текстом. Відмову (ключ, вимкнена модель, ліміт) видно в журналі разом із причиною."""
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": contents,
        "generationConfig": {"thinkingConfig": {"thinkingLevel": "LOW"}, **config},
    }
    async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT, headers={"x-goog-api-key": GEMINI_KEY}) as session:
        for model in MODELS:
            async with session.post(f"{GEMINI_URL}/models/{model}:generateContent", json=body) as resp:
                data = await resp.json(content_type=None) or {}
                if resp.status == 200:
                    return answer_text(data)
                error = data.get("error") or {}
                refusal = f"Gemini {resp.status} {model}: {error.get('status')} {error.get('message')}"
                if resp.status not in (404, 429, 500, 503):
                    break
                logger.warning(refusal)
    raise RuntimeError(refusal)

def answer_text(data):
    candidate = (data.get("candidates") or [{}])[0]
    parts = (candidate.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not text:
        reason = candidate.get("finishReason") or (data.get("promptFeedback") or {}).get("blockReason")
        raise RuntimeError(f"Gemini: порожня відповідь, {reason}")
    return text

def no_key(lang):
    return "Вибач, ШІ тимчасово недоступний." if lang == "uk" else "Sorry, the AI is temporarily unavailable."

def sanitize_ai_reply(text: str, lang: str) -> str:
    if not text:
        return text

    cleaned = text.replace("�", "").strip()
    if lang != "uk":
        return cleaned

    cjk_chars = len(re.findall(r"[\u4e00-\u9fff\u3400-\u4dbf]", cleaned))
    if cjk_chars >= 3:
        return "Вибач, попередня відповідь пошкодилась. Напиши ще раз коротко — відповім чистою українською 🙌"
    return cleaned

async def transcribe(file_path, lang="uk"):
    if not GEMINI_KEY:
        return ""

    system = f"""You write down speech. Return only the words that were said, in the language of the speaker
(most likely {lang}), with normal punctuation. Do not answer them, do not translate, do not add anything."""
    try:
        text = await gemini([turn("user", file_part(file_path, "audio/ogg"), "Write down this voice message.")], system)
        return text.strip()
    except Exception as e:
        logger.error(f"Transcribe error: {e}")
        return ""

async def analyze_image(text_prompt, image_path, is_toxic, lang="uk"):
    if not GEMINI_KEY:
        return no_key(lang)

    persona = t("ai_persona_toxic", lang) if is_toxic else t("ai_persona_nice", lang)
    system = f"{persona}. Language: {lang}. Answer briefly, up to 100 words, plain text without Markdown."
    try:
        return await gemini([turn("user", file_part(image_path, "image/jpeg"), text_prompt)], system)
    except Exception as e:
        logger.error(f"Vision error: {e}")
        return t("ai_error", lang)

async def summarize_video(video_id, lang="uk"):
    if not GEMINI_KEY:
        return None

    transcript = await get_video_transcript(video_id, lang)
    if not transcript:
        return None
    
    system_prompt = f"""
    You are a helpful assistant. 
    Analyze the provided video transcript and create a concise summary.
    Language of output: {lang}.
    Structure:
    1. 🎯 Main Topic (1 sentence).
    2. 🔑 Key Takeaways (3-5 bullet points).
    3. 💡 Interesting insight.
    """
    
    try:
        return await gemini([turn("user", f"Transcript: {transcript}")], system_prompt)
    except Exception as e:
        logger.error(f"Summarize error: {e}")
        return None

async def text_brain(text, user_id, is_toxic, lat, lon, lang="uk", is_forwarded=False):
    if not GEMINI_KEY:
        return {
            "is_reminder": False,
            "task": None,
            "time": None,
            "recurrence": None,
            "save_note": None,
            "reply": no_key(lang),
        }

    from database import Database
    
    notes = await Database.get_recent_notes(user_id)
    history = await Database.get_context(user_id)
    
    weather_info = "Unknown"
    if lat and lon:
        w = await get_weather(lat, lon)
        if w: weather_info = f"{w['temp']}°C, Rain: {w['rain']}%"

    now = datetime.now(pytz.timezone(TIMEZONE))
    persona = t("ai_persona_toxic", lang) if is_toxic else t("ai_persona_nice", lang)

    system_prompt = f"""
    {persona}. 
    User Language: {lang}.
    IMPORTANT: Always respond with clean natural {lang} text only.
    Never output garbled symbols, mojibake, replacement characters, hieroglyphs, or mixed scripts.
    Time: {now.strftime("%Y-%m-%d %H:%M:%S")}. Weather: {weather_info}.
    User Notes (Second Brain): {notes}. Forwarded message: {is_forwarded}.
    
    INSTRUCTION: 
    1. If user asks to save something -> return "save_note": "text".
    2. If user asks to remind -> return "is_reminder": true, "task": "short desc", "time": "YYYY-MM-DD HH:MM:SS" (convert relative time to exact timestamp).
    3. Else -> just chat.
    
    JSON OUTPUT ONLY:
    {{
        "is_reminder": boolean,
        "task": "string|null",
        "time": "YYYY-MM-DD HH:MM:SS|null",
        "recurrence": "daily"|"weekly"|null,
        "save_note": "string|null",
        "reply": "string"
    }}
    """
    
    contents = [turn("model" if m["role"] == "assistant" else "user", m["content"]) for m in history]
    contents.append(turn("user", text))
    
    try:
        content = await gemini(
            contents, system_prompt,
            responseMimeType="application/json",
            responseJsonSchema=REPLY_FIELDS,
        )
        parsed = json.loads(clean_json_response(content))
        parsed['reply'] = sanitize_ai_reply(parsed.get('reply', ''), lang)
        return parsed
    except Exception as e:
        logger.error(f"Brain error: {e}")
        return None
