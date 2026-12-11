"""One login, two people (7-Dec, T-28066, The Integral Approach). Synthetic keys.

The switch is drawn only on a client login whose workspace is in a switch group AND
whose proxy says it maps the person cookie (X-TCE-Person-Switch: on). It never widens
a key: each scoped key still reaches only its own workspace.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from tce.api import dashboard
from tce.api.private_access import ScopedEditorGuard, require_private_workspace, scoped_path_allowed
from tce.settings import settings

OWNER_KEY = "owner-key-" + uuid.uuid4().hex
LEOR_KEY = "leor-key-" + uuid.uuid4().hex
FAYE_KEY = "faye-key-" + uuid.uuid4().hex
OTHER_KEY = "other-key-" + uuid.uuid4().hex
OWNER_WS = uuid.UUID("3e8c3f9c-0213-57cd-ab30-173d5700090f")
LEOR_WS = uuid.UUID("1451e686-0000-4000-8000-000000000001")
FAYE_WS = uuid.UUID("d32ff9dd-0000-4000-8000-000000000002")
OTHER_WS = uuid.UUID("f3b9618a-0000-4000-8000-000000000003")
GROUP = f"leor:Leor:{LEOR_WS},faye:Faye:{FAYE_WS}"
SWITCH_ON = {"X-TCE-Person-Switch": "on"}
API = Path(dashboard.__file__).parent


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setattr(settings, "private_access_key", SecretStr(OWNER_KEY))
    monkeypatch.setattr(settings, "editor_default_workspace_id", str(OWNER_WS))
    monkeypatch.setattr(
        settings,
        "editor_workspace_keys",
        SecretStr(f"{LEOR_KEY}:{LEOR_WS},{FAYE_KEY}:{FAYE_WS},{OTHER_KEY}:{OTHER_WS}"),
    )
    monkeypatch.setattr(settings, "person_switch_groups", GROUP)
    monkeypatch.setattr(settings, "client_voice_seats", "")
    monkeypatch.setattr(settings, "workspace_languages", "")
    monkeypatch.setattr(settings, "workspace_lane_profiles", "")


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(dashboard.router)

    @app.get("/api/v1/editorial/whoami")
    async def whoami(ws: uuid.UUID = Depends(require_private_workspace)):
        return {"ws": str(ws)}

    app.add_middleware(ScopedEditorGuard)
    return TestClient(app)


def _persons(html: str):
    import json

    match = re.search(r"window\.TCE_PERSONS = (\[.*?\]);</script>", html)
    return json.loads(match.group(1)) if match else None


# --- Who gets the switch -----------------------------------------------------------

def test_leor_page_carries_both_people_with_leor_current(keys):
    r = _client().get("/record", headers={"X-TCE-Editor-Key": LEOR_KEY, **SWITCH_ON})
    assert r.status_code == 200
    assert _persons(r.text) == [
        {"slug": "leor", "label": "Leor", "current": True},
        {"slug": "faye", "label": "Faye", "current": False},
    ]
    assert 'href="person-switch.css"' in r.text and 'src="person-switch.js"' in r.text
    # Inside <head>, before the scoped flag, so it loads before the page's own scripts run.
    head = r.text.split("</head>", 1)[0]
    assert "TCE_PERSONS" in head and "window.TCE_SCOPED = true" in head


def test_faye_page_marks_faye_current(keys):
    r = _client().get("/record", headers={"X-TCE-Editor-Key": FAYE_KEY, **SWITCH_ON})
    assert [p["current"] for p in _persons(r.text)] == [False, True]


def test_no_switch_without_the_proxy_saying_it_maps_the_cookie(keys):
    # The two separate sites as they are today: same keys, no switch header.
    r = _client().get("/record", headers={"X-TCE-Editor-Key": LEOR_KEY})
    assert r.status_code == 200 and "TCE_PERSONS" not in r.text and "person-switch" not in r.text


def test_no_switch_for_a_workspace_in_no_group(keys):
    r = _client().get("/record", headers={"X-TCE-Editor-Key": OTHER_KEY, **SWITCH_ON})
    assert r.status_code == 200 and "TCE_PERSONS" not in r.text


def test_owner_pages_stay_byte_for_byte_the_file(keys):
    r = _client().get("/record", headers={"X-TCE-Editor-Key": OWNER_KEY, **SWITCH_ON})
    assert r.text == (API / "recording.html").read_text(encoding="utf-8")


def test_empty_setting_means_no_switch_anywhere(keys, monkeypatch):
    monkeypatch.setattr(settings, "person_switch_groups", "")
    r = _client().get("/record", headers={"X-TCE-Editor-Key": LEOR_KEY, **SWITCH_ON})
    assert "TCE_PERSONS" not in r.text


@pytest.mark.parametrize(
    "bad",
    [
        f"leor:Leor:{LEOR_WS}",  # one person is not a switch
        f"leor:Leor:{LEOR_WS},leor:Faye:{FAYE_WS}",  # repeated slug
        f"leor:Leor:{LEOR_WS},Faye:Faye:{FAYE_WS}",  # slug must be lowercase
        f"leor:Leor:{LEOR_WS},faye:<b>Faye</b>:{FAYE_WS}",  # label is a plain name
        f"leor:Leor:{LEOR_WS},faye:Faye:not-a-uuid",
        f"leor:Leor:{LEOR_WS},faye:Faye",
    ],
)
def test_a_bad_group_is_ignored_whole(keys, monkeypatch, bad):
    monkeypatch.setattr(settings, "person_switch_groups", bad)
    assert dashboard.person_switch_group(LEOR_WS) == []


def test_second_group_is_found(keys, monkeypatch):
    other = uuid.uuid4()
    monkeypatch.setattr(settings, "person_switch_groups", f"a:Ann:{other},b:Bo:{uuid.uuid4()};{GROUP}")
    assert [p["slug"] for p in dashboard.person_switch_group(FAYE_WS)] == ["leor", "faye"]


# --- The fence does not move ---------------------------------------------------------

def test_each_key_still_reads_only_its_own_workspace_with_the_switch_on(keys):
    c = _client()
    for key, ws in ((LEOR_KEY, LEOR_WS), (FAYE_KEY, FAYE_WS)):
        r = c.get("/api/v1/editorial/whoami", headers={"X-TCE-Editor-Key": key, **SWITCH_ON})
        assert r.json() == {"ws": str(ws)}
    # Leor's key asking for Faye's workspace is still refused, cookie or not.
    r = c.get(
        "/api/v1/editorial/whoami",
        headers={"X-TCE-Editor-Key": LEOR_KEY, "X-Workspace-Id": str(FAYE_WS), **SWITCH_ON},
        cookies={"tce_person": "faye"},
    )
    assert r.status_code == 403


def test_switch_assets_are_served_to_a_client_login(keys):
    assert scoped_path_allowed("/person-switch.js") and scoped_path_allowed("/person-switch.css")
    c = _client()
    js = c.get("/person-switch.js", headers={"X-TCE-Editor-Key": LEOR_KEY})
    css = c.get("/person-switch.css", headers={"X-TCE-Editor-Key": LEOR_KEY})
    assert js.status_code == 200 and "application/javascript" in js.headers["content-type"]
    assert css.status_code == 200 and "text/css" in css.headers["content-type"]
    assert "tce_person" in js.text


# --- The script --------------------------------------------------------------------

def test_switch_script_parses():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    out = subprocess.run([node, "--check", str(API / "person-switch.js")], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr


def test_switch_script_refuses_while_a_take_is_saving_and_never_overlays():
    js = (API / "person-switch.js").read_text(encoding="utf-8")
    css = (API / "person-switch.css").read_text(encoding="utf-8")
    assert "tce-recording-pending" in js and "tce-camera-active" in js
    assert "insertBefore(bar, document.body.firstChild)" in js
    assert "position: fixed" not in css and "position: absolute" not in css
    for text in (js, css):
        assert chr(0x2014) not in text and "--" not in re.sub(r"var\(--[a-z-]+\)", "", text)
