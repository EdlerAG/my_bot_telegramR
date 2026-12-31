"""ШІ-частина бота без справжнього ключа: запити йдуть на локальний сервер-замінник."""
import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

os.environ["BOT_TOKEN"] = "1:test"
os.environ["GROQ_API_KEY"] = "test"
sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from aiohttp import web

import ai_engine
import handlers  # noqa: F401  бот має хоча б імпортуватися цілим
import utils
from database import Database


def with_groq(answer, call, status=200):
    """Піднімає замінник Groq, викликає функцію бота, повертає її відповідь і надіслані запити."""
    seen = []

    async def reply(request):
        seen.append(await request.json() if request.content_type == "application/json" else dict(await request.post()))
        return web.json_response(answer, status=status)

    async def run():
        app = web.Application()
        app.router.add_post("/{path:.*}", reply)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        ai_engine.GROQ_URL = "http://127.0.0.1:%d" % site._server.sockets[0].getsockname()[1]
        try:
            return await call()
        finally:
            await runner.cleanup()
    return asyncio.run(run()), seen


def chat(text):
    return {"choices": [{"message": {"content": text}}]}


@pytest.fixture(autouse=True)
def no_history(monkeypatch):
    async def empty(*a, **k):
        return []
    monkeypatch.setattr(Database, "get_recent_notes", empty)
    monkeypatch.setattr(Database, "get_context", empty)


def brain():
    return ai_engine.groq_text_brain("нагадай о шостій про хліб", 1, False, None, None)


def test_reminder_from_text():
    said = {"is_reminder": True, "task": "хліб", "time": "2026-09-01 18:00:00", "recurrence": None, "save_note": None, "reply": "Добре"}
    got, seen = with_groq(chat(json.dumps(said)), brain)
    assert got == said
    assert seen[0]["model"] == ai_engine.MODEL_TEXT and seen[0]["messages"][-1]["content"].startswith("нагадай")


@pytest.mark.parametrize("status, code", [(401, "invalid_api_key"), (404, "model_not_found")])
def test_refusal_is_visible_in_the_log(caplog, status, code):
    got, _ = with_groq({"error": {"code": code}}, brain, status)
    assert got is None
    assert f"Groq {status}: {code}" in caplog.text


def test_photo_and_voice(tmp_path):
    f = tmp_path / "f"
    f.write_bytes(b"123")
    got, seen = with_groq(chat("Кіт на вікні"), lambda: ai_engine.groq_analyze_image("Що це?", f, False))
    assert got == "Кіт на вікні" and seen[0]["model"] == ai_engine.MODEL_VISION
    got, seen = with_groq({"text": "привіт"}, lambda: ai_engine.groq_transcribe(f))
    assert got == "привіт" and seen[0]["model"] == ai_engine.MODEL_AUDIO
    got, _ = with_groq({"error": {}}, lambda: ai_engine.groq_analyze_image("Що це?", f, False), 500)
    assert "не відповідає" in got


def test_video_subtitles(monkeypatch):
    # fetch має існувати в справжній бібліотеці: раніше вона змінила назви, і конспекти тихо зламалися
    real = utils.YouTubeTranscriptApi.fetch
    assert callable(real)
    monkeypatch.setattr(utils.YouTubeTranscriptApi, "fetch",
                        lambda self, video_id, languages: [SimpleNamespace(text="перше"), SimpleNamespace(text="друге")])
    assert asyncio.run(utils.get_video_transcript("abcdefghijk")) == "перше друге"
    assert utils.get_youtube_id("https://youtu.be/abcdefghijk") == "abcdefghijk"


@pytest.mark.parametrize("typed, time", [("9.30", "09:30"), ("18:05", "18:05"), ("25:00", None), ("абв", None)])
def test_time_typed_by_hand(typed, time):
    assert handlers.normalize_time(typed) == time
