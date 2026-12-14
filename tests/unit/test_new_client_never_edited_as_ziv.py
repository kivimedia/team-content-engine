"""14-Dec (T-29120): a new client, before its profile is written, was edited as Ziv.

load_persona gave None for a client workspace with no profile rows of its own, and None
is the owner's text: Jennifer edited "Ziv Raviv's walking videos ... with his two dogs,
Maple and Rain" and cut "anything said to the dogs". A client workspace (its own login,
idea lanes or language) now gets a neutral persona until its own rows exist; the post
writer still refuses, since there is no voice to write in yet.
"""

from __future__ import annotations

import uuid

import pytest
from pydantic import SecretStr
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles

from tce.db.base import Base
from tce.db.workspace_filter import set_workspace_context
from tce.editorial import persona as persona_mod
from tce.settings import settings

NEW_CLIENT = uuid.UUID("5a1c6f3e-9b2d-4e8a-a1f0-2c3d4e5f6a7b")
OWNER_DEFAULT = uuid.UUID("3e8c3f9c-0213-57cd-ab30-173d5700090f")
BANNED = ("Ziv", "Maple", "Rain", "two dogs", "his dogs", "the dogs", "coaching and selling")


@compiles(ARRAY, "sqlite")
def _array_sqlite(_type, _compiler, **_kw):  # pragma: no cover - DDL only
    return "TEXT"


@compiles(JSONB, "sqlite")
def _jsonb_sqlite(_type, _compiler, **_kw):  # pragma: no cover - DDL only
    return "TEXT"


@pytest.fixture(autouse=True)
def client_login(monkeypatch):
    monkeypatch.setattr(settings, "owner_workspace_ids", "", raising=False)
    monkeypatch.setattr(settings, "editor_default_workspace_id", str(OWNER_DEFAULT), raising=False)
    monkeypatch.setattr(settings, "workspace_aside_names", "", raising=False)
    monkeypatch.setattr(settings, "workspace_languages", "", raising=False)
    monkeypatch.setattr(settings, "workspace_lane_profiles", "", raising=False)
    monkeypatch.setattr(
        settings, "editor_workspace_keys", SecretStr(f"new-client-login-key-0001:{NEW_CLIENT}"), raising=False
    )
    yield
    set_workspace_context(None)


@pytest.fixture
async def profile_sm(editorial_sessionmaker):
    engine = editorial_sessionmaker.kw["bind"]
    tables = [Base.metadata.tables[n] for n in ("creator_profiles", "brand_profiles", "founder_voice_profiles")]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables))
    return editorial_sessionmaker


async def _new_client_persona(sm):
    async with sm() as s:
        return await persona_mod.load_persona(s, NEW_CLIENT)


async def test_a_new_client_with_no_profile_still_gets_a_persona(profile_sm):
    p = await _new_client_persona(profile_sm)
    assert p is not None, "a client with a login and no profile fell back to the owner's text"
    assert "Ziv" not in p.name and "Ziv" not in p.voice_block()


@pytest.mark.parametrize("lang", ["en", "he"])
async def test_jennifer_never_edits_a_new_client_as_ziv_or_his_dogs(profile_sm, lang):
    from tce.api.routers import production
    from tce.production import autoedit, qc
    from tce.production import rules as rule_text

    p = await _new_client_persona(profile_sm)
    assert p is not None
    dogs = production.aside_names(p)
    assert dogs == []
    texts = {
        "review": autoedit.review_system(dogs, "", language=lang, persona=p),
        "asides": qc.asides_system(dogs, skill=autoedit.editor_skill(p), language=lang, persona=p),
        "request": autoedit.edit_request_system(p),
        "batch": autoedit.edit_batch_system(p),
        "distill": rule_text.distill_system(p),
        "skill": autoedit.editor_skill(p),
    }
    for name, text in texts.items():
        for banned in BANNED:
            assert banned not in text, f"{name} still says {banned!r}"


async def test_posts_for_a_new_client_still_wait_for_its_own_voice(profile_sm):
    from tce.api.routers import production

    p = await _new_client_persona(profile_sm)
    assert production._no_owner_writer(NEW_CLIENT, p), "posts would be written with no voice of its own"


async def test_an_unconfigured_workspace_with_no_rows_is_unchanged(profile_sm):
    async with profile_sm() as s:
        assert await persona_mod.load_persona(s, uuid.uuid4()) is None


async def test_a_new_clients_chat_never_runs_as_zivs_assistant(profile_sm, monkeypatch):
    """A client with a login only had no chat guard: with no profile it ran as Ziv's
    assistant. With the placeholder it is the client's assistant, never Ziv's."""
    from tce.editorial import conversation
    from tce.llm import LLMResult

    sent: list = []

    async def _complete(request, **kwargs):
        sent.append(request)
        return LLMResult(job_id=uuid.uuid4(), text="", structured={"reply": "ok", "proposal": None},
                         model="claude-opus-5-5")

    monkeypatch.setattr(conversation._llm, "complete", _complete)
    async with profile_sm() as s:
        thread = await conversation.ensure_thread(s, NEW_CLIENT, context_type="room", context_id=NEW_CLIENT)
        _editor, assistant = await conversation.post_message(s, NEW_CLIENT, thread, text="hi", mode="discuss")
        await s.commit()
        ids = (thread.id, assistant.id)
    await conversation.run_turn(profile_sm, NEW_CLIENT, *ids)
    assert sent, "the chat did not run"
    for r in sent:
        for banned in BANNED:
            assert banned not in (r.system or ""), f"chat system still says {banned!r}"
