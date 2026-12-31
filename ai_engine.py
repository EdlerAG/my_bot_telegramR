import aiohttp
from aiohttp import ClientTimeout
import json
import base64
import re
from datetime import datetime
import pytz
from config import GROQ_KEY, TIMEZONE, logger
from utils import clean_json_response, get_weather, get_video_transcript
from locales import t

# Groq час від часу вимикає моделі: https://console.groq.com/docs/deprecations
MODEL_TEXT = "openai/gpt-oss-120b"
MODEL_VISION = "qwen/qwen3.8-27b"
MODEL_AUDIO = "whisper-large-v3"
GROQ_URL = "https://api.groq.com/openai/v1"
REQUEST_TIMEOUT = ClientTimeout(total=25, connect=10)

async def groq_post(path, **body):
    """Один запит до Groq. Відмову (ключ, вимкнена модель, ліміт) видно в журналі разом із причиною."""
    async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as session:
        async with session.post(f"{GROQ_URL}/{path}", headers={"Authorization": f"Bearer {GROQ_KEY}"}, **body) as resp:
            data = await resp.json(content_type=None)
            if resp.status != 200:
                error = (data or {}).get("error") or {}
                raise RuntimeError(f"Groq {resp.status}: {error.get('code') or error.get('message')}")
            return data

async def groq_chat(**payload):
    data = await groq_post("chat/completions", json=payload)
    return data["choices"][0]["message"]["content"]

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

async def groq_transcribe(file_path, lang="uk"):
    if not GROQ_KEY:
        return ""

    try:
        with open(file_path, 'rb') as f:
            data = aiohttp.FormData()
            data.add_field('file', f)
            data.add_field('model', MODEL_AUDIO)
            return (await groq_post("audio/transcriptions", data=data)).get('text', '')
    except Exception as e:
        logger.error(f"Transcribe error: {e}")
        return ""

async def groq_analyze_image(text_prompt, image_path, is_toxic, lang="uk"):
    if not GROQ_KEY:
        return "AI недоступний: відсутній GROQ_API_KEY." if lang == "uk" else "AI is unavailable: missing GROQ_API_KEY."

    with open(image_path, "rb") as f:
        encoded = base64.b64encode(f.read()).decode('utf-8')
    
    base_style = t("ai_persona_toxic", lang) if is_toxic else t("ai_persona_nice", lang)
    
    payload = {
        "model": MODEL_VISION,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": f"{text_prompt}. System instruction: {base_style}. Language: {lang}"},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}
        ]}],
        "max_tokens": 400,
        "reasoning_effort": "none"
    }
    try:
        return await groq_chat(**payload)
    except Exception as e:
        logger.error(f"Vision error: {e}")
        return t("ai_error", lang)

async def groq_summarize_video(video_id, lang="uk"):
    if not GROQ_KEY:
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
    
    payload = {
        "model": MODEL_TEXT,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Transcript: {transcript}"}
        ]
    }
    try:
        return await groq_chat(**payload)
    except Exception as e:
        logger.error(f"Summarize error: {e}")
        return None

async def groq_text_brain(text, user_id, is_toxic, lat, lon, lang="uk", is_forwarded=False):
    if not GROQ_KEY:
        fallback = "Вибач, AI-модуль тимчасово недоступний (нема GROQ_API_KEY)." if lang == "uk" else "Sorry, AI module is temporarily unavailable (missing GROQ_API_KEY)."
        return {
            "is_reminder": False,
            "task": None,
            "time": None,
            "recurrence": None,
            "save_note": None,
            "reply": fallback,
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
    
    messages = [{"role": "system", "content": system_prompt}] + history + [{"role": "user", "content": text}]
    
    try:
        content = await groq_chat(
            model=MODEL_TEXT,
            messages=messages,
            response_format={"type": "json_object"},
            temperature=0.2,
        )
        parsed = json.loads(clean_json_response(content))
        parsed['reply'] = sanitize_ai_reply(parsed.get('reply', ''), lang)
        return parsed
    except Exception as e:
        logger.error(f"Brain error: {e}")
        return None
