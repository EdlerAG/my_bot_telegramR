"""ШІ-частина бота без справжнього ключа: запити йдуть на локальний сервер-замінник."""
import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

os.environ["BOT_TOKEN"] = "1:test"
os.environ["GEMINI_API_KEY"] = "test"
sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from aiohttp import web

import ai_engine
import database
import handlers  # noqa: F401  бот має хоча б імпортуватися цілим
import utils
from database import Database


def with_gemini(call, *answers):
    """Піднімає замінник Gemini, викликає функцію бота, повертає її відповідь і надіслані запити.

    answers: (статус, тіло) по черзі; остання відповідь повторюється."""
    seen = []

    async def reply(request):
        assert request.headers["x-goog-api-key"] == "test" and not request.query  # ключ не в адресі
        status, body = answers[min(len(seen), len(answers) - 1)]
        seen.append((request.path, await request.json()))
        return web.json_response(body, status=status)

    async def run():
        app = web.Application(client_max_size=2**22)
        app.router.add_post("/{path:.*}", reply)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        ai_engine.GEMINI_URL = "http://127.0.0.1:%d" % site._server.sockets[0].getsockname()[1]
        try:
            return await call()
        finally:
            await runner.cleanup()
    return asyncio.run(run()), seen


def says(text):
    return 200, {"candidates": [{"content": {"role": "model", "parts": [{"text": "міркую", "thought": True}, {"text": text}]}}]}


def refuses(status, code):
    return status, {"error": {"code": status, "status": code, "message": "ні"}}


@pytest.fixture(autouse=True)
def no_history(monkeypatch):
    async def empty(*a, **k):
        return []
    monkeypatch.setattr(Database, "get_recent_notes", empty)
    monkeypatch.setattr(Database, "get_context", empty)


def brain():
    return ai_engine.text_brain("нагадай о шостій про хліб", 1, False, None, None)


SAID = {"is_reminder": True, "task": "хліб", "time": "2026-09-01 18:00:00", "recurrence": None, "save_note": None, "reply": "Добре"}


def test_reminder_from_text(monkeypatch):
    async def history(*a, **k):
        return [{"role": "user", "content": "привіт"}, {"role": "assistant", "content": "вітаю"}]
    monkeypatch.setattr(Database, "get_context", history)
    got, seen = with_gemini(brain, says(json.dumps(SAID)))
    assert got == SAID
    path, body = seen[0]
    assert path == f"/models/{ai_engine.MODELS[0]}:generateContent"
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert body["contents"][-1]["parts"][0]["text"].startswith("нагадай")
    assert body["generationConfig"]["responseMimeType"] == "application/json"


@pytest.mark.parametrize("status, code", [(404, "NOT_FOUND"), (429, "RESOURCE_EXHAUSTED"), (503, "UNAVAILABLE")])
def test_second_model_answers_when_the_first_cannot(status, code):
    got, seen = with_gemini(brain, refuses(status, code), says(json.dumps(SAID)))
    assert got == SAID
    assert [path.split("/")[-1].split(":")[0] for path, _ in seen] == list(ai_engine.MODELS)


@pytest.mark.parametrize("answer, tries, logged", [
    (refuses(400, "INVALID_ARGUMENT"), 1, "Gemini 400"),  # поганий ключ: друга модель не допоможе
    (refuses(429, "RESOURCE_EXHAUSTED"), 2, "RESOURCE_EXHAUSTED"),
    ((200, {"promptFeedback": {"blockReason": "SAFETY"}}), 1, "SAFETY"),
])
def test_refusal_is_visible_in_the_log(caplog, answer, tries, logged):
    got, seen = with_gemini(brain, answer)
    assert got is None and len(seen) == tries
    assert logged in caplog.text


def test_photo_and_voice(tmp_path):
    f = tmp_path / "f"
    f.write_bytes(b"123")
    got, seen = with_gemini(lambda: ai_engine.analyze_image("Що це?", f, False), says("Кіт на вікні"))
    assert got == "Кіт на вікні"
    assert seen[0][1]["contents"][0]["parts"][0]["inlineData"] == {"mimeType": "image/jpeg", "data": "MTIz"}
    got, seen = with_gemini(lambda: ai_engine.transcribe(f), says("привіт\n"))
    assert got == "привіт"
    assert seen[0][1]["contents"][0]["parts"][0]["inlineData"]["mimeType"] == "audio/ogg"
    got, _ = with_gemini(lambda: ai_engine.analyze_image("Що це?", f, False), refuses(500, "INTERNAL"))
    assert "не відповідає" in got


def test_remembers_the_latest_messages(tmp_path, monkeypatch):
    monkeypatch.undo()  # тут потрібна справжня база
    monkeypatch.setattr(database, "DB_NAME", str(tmp_path / "bot.db"))

    async def talk():
        async with database.aiosqlite.connect(database.DB_NAME) as db:
            await db.execute("CREATE TABLE context (id INTEGER PRIMARY KEY, user_id INTEGER, role TEXT, content TEXT)")
            await db.commit()
        for i in range(10):
            await Database.add_to_context(1, "user", str(i))
        return [m["content"] for m in await Database.get_context(1)]
    assert asyncio.run(talk()) == ["4", "5", "6", "7", "8", "9"]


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
