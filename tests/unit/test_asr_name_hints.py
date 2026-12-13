"""Names the recogniser is told to listen for (9-Dec, IH4U, T-14573).

Joanne said "Malki" (her business partner) and the French transcript wrote "Maliki"
twice, so the captions did too. A client workspace can now list the names and brand
words its speakers use (TCE_ASR_HINT_WORDS); TCE sends them with every recording of
that workspace, and the worker hands them to faster-whisper as `hotwords`, which sits
in front of every 30-second window. A workspace with no list sends exactly what it
sent before, and the worker then asks the model exactly as before. Synthetic data.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import types
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from tce.db import workspace_filter
from tce.production import media
from tce.settings import settings

FR_WS = uuid.UUID("5f1a7c2e-0b3d-4e8f-9a61-2c4d6e8f0a13")
HE_WS = uuid.UUID("40c0f179-7d5e-4397-b4de-b0b2f3e96fc2")
OWNER_WS = uuid.UUID("30c13a7e-432f-4c3a-bade-52483262d793")
WORKER = Path(__file__).resolve().parents[2] / "scripts" / "tce_asr_worker.py"


@pytest.fixture
def hints_on(monkeypatch):
    monkeypatch.setattr(
        settings, "asr_hint_words", f"{FR_WS}:Malki Joanne IH4U; not-a-uuid:Nobody", raising=False,
    )
    monkeypatch.setattr(settings, "workspace_languages", f"{FR_WS}:fr,{HE_WS}:he", raising=False)


# --- the setting ---------------------------------------------------------------

def test_the_setting_gives_each_workspace_its_own_words(hints_on):
    assert workspace_filter.workspace_asr_hints(FR_WS) == "Malki Joanne IH4U"
    assert workspace_filter.workspace_asr_hints(str(FR_WS)) == "Malki Joanne IH4U"
    assert workspace_filter.workspace_asr_hints(HE_WS) == ""  # not listed: nothing
    assert workspace_filter.workspace_asr_hints(OWNER_WS) == ""
    assert workspace_filter.workspace_asr_hints(None) == ""


def test_an_empty_setting_means_no_words_anywhere(monkeypatch):
    monkeypatch.setattr(settings, "asr_hint_words", "", raising=False)
    assert workspace_filter.workspace_asr_hints(FR_WS) == ""


def test_a_long_list_is_cut_at_a_word_so_the_model_prompt_stays_small(monkeypatch):
    words = " ".join(f"Name{i}" for i in range(80))  # ~550 characters
    monkeypatch.setattr(settings, "asr_hint_words", f"{FR_WS}:{words}", raising=False)
    got = workspace_filter.workspace_asr_hints(FR_WS)
    assert 0 < len(got) <= workspace_filter.ASR_HINT_MAX_CHARS
    assert got.split() == words.split()[: len(got.split())]  # whole words only


# --- TCE sends them ------------------------------------------------------------

async def _fake_worker(unused_tcp_port, received):
    from aiohttp import web

    async def handler(request):
        ws = web.WebSocketResponse(max_msg_size=0)
        await ws.prepare(request)
        received.append(json.loads(await ws.receive_str()))
        await ws.receive_bytes()
        await ws.send_str(json.dumps({"status": "complete",
                                      "words": [{"start": 0.0, "end": 0.4, "word": "Malki"}]}))
        await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/transcribe", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    return runner


def test_a_recording_carries_its_workspace_words_and_others_carry_none(tmp_path, unused_tcp_port):
    received: list[dict] = []
    f = tmp_path / "take.wav"
    f.write_bytes(b"synthetic")

    async def status(text):
        return None

    async def go():
        runner = await _fake_worker(unused_tcp_port, received)
        try:
            url = f"ws://127.0.0.1:{unused_tcp_port}/transcribe"
            await media.transcribe_local(f, ws_url=url, language="fr", duration_s=1,
                                         on_status=status, hotwords="Malki Joanne IH4U")
            await media.transcribe_local(f, ws_url=url, language="he", duration_s=1, on_status=status)
        finally:
            await runner.cleanup()

    asyncio.run(go())
    assert received[0]["hotwords"] == "Malki Joanne IH4U"
    # No words: the request is the very one it was before, key and all.
    assert set(received[1]) == {"lesson_id", "title", "filename", "video_seconds", "language"}


@pytest.mark.skipif(not media.ffmpeg_path(), reason="ffmpeg not installed")
def test_a_stretch_heard_again_carries_the_words_too(tmp_path, unused_tcp_port):
    import subprocess

    wav = tmp_path / "tone.wav"
    subprocess.run([media.ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=1",
                    "-ac", "1", "-ar", "16000", str(wav)], check=True)
    received: list[dict] = []

    async def go():
        runner = await _fake_worker(unused_tcp_port, received)
        try:
            url = f"ws://127.0.0.1:{unused_tcp_port}/transcribe"
            await media.transcribe_clip(wav, 0.0, 0.8, ws_url=url, language="fr", hotwords="Malki")
            await media.transcribe_clip(wav, 0.0, 0.8, ws_url=url, language="fr")
        finally:
            await runner.cleanup()

    asyncio.run(go())
    assert received[0]["hotwords"] == "Malki" and received[0]["clip"] is True
    assert "hotwords" not in received[1]


def test_the_first_pass_and_the_render_check_both_send_the_workspace_words(
        hints_on, monkeypatch, tmp_path):
    from tce.api.routers import production as prod

    sent: list[tuple[str, object]] = []

    class Row:
        storage_path, duration_s = "/nowhere.mp4", 3.0

    class Ctx:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *a):
            return False

    async def load(s, upload_id, ws):
        return Row()

    async def transcribe_local(path, **kw):
        sent.append(("first pass", kw.get("hotwords")))
        raise RuntimeError("stop here")

    async def fake_clip(path, a, b, **kw):
        sent.append(("render check", kw.get("hotwords")))
        return {"words": [{"word": "Malki", "start": 0.0, "end": 0.4}]}

    async def status(*a, **k):
        return None

    monkeypatch.setattr(prod, "session_factory", lambda: (lambda: Ctx()))
    monkeypatch.setattr(prod, "_load", load)
    monkeypatch.setattr(prod, "_set_status", status)
    monkeypatch.setattr(prod.media, "transcribe_local", transcribe_local)
    monkeypatch.setattr(prod.media, "transcribe_clip", fake_clip)
    monkeypatch.setattr(prod.settings, "production_qc_listen", True, raising=False)
    monkeypatch.setattr(prod.settings, "production_transcribe_ws_url", "ws://x", raising=False)

    asyncio.run(prod._run_transcription(uuid.uuid4(), FR_WS, "a"))
    asyncio.run(prod._run_transcription(uuid.uuid4(), OWNER_WS, "b"))
    asyncio.run(prod._qc_listen(tmp_path / "x.mp4", 1.0, ws=FR_WS))
    asyncio.run(prod._qc_listen(tmp_path / "x.mp4", 1.0, ws=OWNER_WS))
    assert sent == [("first pass", "Malki Joanne IH4U"), ("first pass", None),
                    ("render check", "Malki Joanne IH4U"), ("render check", None)]
    assert prod._asr_hints(FR_WS) == {"hotwords": "Malki Joanne IH4U"}
    assert prod._asr_hints(OWNER_WS) == {}


# --- the worker hands them to the model ----------------------------------------

@pytest.fixture(scope="module")
def worker():
    stub = types.ModuleType("faster_whisper")
    stub.WhisperModel = object
    sys.modules.setdefault("faster_whisper", stub)
    spec = importlib.util.spec_from_file_location("tce_asr_worker_hints", WORKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Model:
    def __init__(self):
        self.asked: list[dict] = []

    def transcribe(self, path, **kw):
        self.asked.append(kw)
        word = SimpleNamespace(word=" Malki", start=0.0, end=0.4)
        seg = SimpleNamespace(start=0.0, end=0.4, text=" Malki", avg_logprob=-0.1, words=[word])
        info = SimpleNamespace(language="fr", language_probability=0.99, all_language_probs=[("fr", 0.99)],
                               duration=0.4)
        return iter([seg]), info


@pytest.mark.parametrize("clip", [False, True])
def test_the_worker_gives_the_words_to_the_model_and_asks_as_before_without(worker, monkeypatch, clip):
    from starlette.testclient import TestClient

    fake = _Model()
    monkeypatch.setattr(worker, "model", lambda: fake)
    client = TestClient(worker.app)
    for meta in ({"language": "fr", "clip": clip, "hotwords": "  Malki Joanne IH4U "},
                 {"language": "fr", "clip": clip}):
        with client.websocket_connect("/transcribe") as ws:
            ws.send_text(json.dumps({"lesson_id": "t", "filename": "a.wav", **meta}))
            assert ws.receive_json()["status"] == "receiving_audio"
            ws.send_bytes(b"synthetic")
            assert ws.receive_json()["status"] == "transcribing"
            assert ws.receive_json()["status"] == "complete"
    with_words, without = fake.asked
    assert with_words["hotwords"] == "Malki Joanne IH4U"
    assert "hotwords" not in without  # the model is asked exactly as before
    assert {k: v for k, v in with_words.items() if k != "hotwords"} == without


def test_the_worker_cuts_an_oversized_list(worker):
    assert worker.hint_words({"hotwords": "x" * 1000}) == "x" * worker.HINT_MAX_CHARS
    assert worker.hint_words({"hotwords": "   "}) is None
    assert worker.hint_words({"hotwords": 7}) is None
    assert worker.hint_words({}) is None
