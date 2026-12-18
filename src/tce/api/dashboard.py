"""Operator dashboard - serves pre-rendered HTML from file.

The HTML was extracted from the original inline Python string to avoid
escape sequence corruption. Edit dashboard.html directly for changes.
"""

import re
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from tce.settings import settings

router = APIRouter(tags=["dashboard"])

_HTML_PATH = Path(__file__).parent / "dashboard.html"
_RECORDING_HTML_PATH = Path(__file__).parent / "recording.html"
_RECORDING_CSS_PATH = Path(__file__).parent / "recording.css"
_RECORDING_JS_PATH = Path(__file__).parent / "recording.js"
_TAKE_REWARD_JS_PATH = Path(__file__).parent / "take-reward.js"
# 15-Oct (T-11436): the save that carries on after he leaves the studio, on every page.
_RECORDING_RESUME_JS_PATH = Path(__file__).parent / "recording-resume.js"
# 12-Oct: Record without a script.
_SOLO_HTML_PATH = Path(__file__).parent / "recording-solo.html"
_SOLO_JS_PATH = Path(__file__).parent / "recording-solo.js"
_WORKSPACE_HTML_PATH = Path(__file__).parent / "workspace.html"
_BOOK_HTML_PATH = Path(__file__).parent / "book.html"
_BOOK_JS_PATH = Path(__file__).parent / "book.js"
_BOOK_CSS_PATH = Path(__file__).parent / "book.css"
_WORKSPACE_CSS_PATH = Path(__file__).parent / "workspace.css"
_WORKSPACE_JS_PATH = Path(__file__).parent / "workspace.js"
_WORKSPACE_SW_PATH = Path(__file__).parent / "workspace-sw.js"
# Talk to the editor (1-Oct): the hold-to-talk half of the notes sheet. Its own files,
# so the call's code stays apart from the workspace it is drawn into.
_TALK_VOICE_JS_PATH = Path(__file__).parent / "talk-voice.js"
_TALK_VOICE_CSS_PATH = Path(__file__).parent / "talk-voice.css"
_I18N_HE_JS_PATH = Path(__file__).parent / "i18n-he.js"
_I18N_HE_CSS_PATH = Path(__file__).parent / "i18n-he.css"
_I18N_FR_JS_PATH = Path(__file__).parent / "i18n-fr.js"
_CACHE: str | None = None
# These files previously had Last-Modified without a freshness policy. The new
# URLs in workspace.html leave those still-fresh browser entries behind.
_STUDIO_ASSET_HEADERS = {"Cache-Control": "private, no-cache"}

# 5-Oct: a Hebrew workspace's own login gets its screens right to left, with a
# Hebrew-capable face and the Hebrew UI layer, loaded before the page's scripts.
# Only a scoped editor key (a client login) can switch this on: the owner's pages
# are never rewritten, so they stay byte for byte the files on disk.
HE_HEAD = (
    '<link rel="preconnect" href="https://fonts.googleapis.com">'
    '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
    '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Heebo:wght@400;700;800;900&display=swap">'
    '<link rel="stylesheet" href="i18n-he.css">'
    '<script src="i18n-he.js"></script>'
    "</head>"
)

# 8-Dec-2026 (IH4U, T-14573): a French workspace's own login gets its screens in French,
# left to right, the French UI layer loaded before the page's scripts. Latin letters need
# no other face, so there is no stylesheet. Hebrew and English pages are not touched.
FR_HEAD = '<script src="i18n-fr.js"></script></head>'


def _scoped_workspace(request: Request):
    from tce.api.private_access import scoped_editor_workspace

    return scoped_editor_workspace(request.headers.get("x-tce-editor-key"))


def _page_language(request: Request) -> str:
    ws = _scoped_workspace(request)
    if ws is None:
        return "en"
    from tce.db.workspace_filter import workspace_language

    return workspace_language(ws)


# 5-Oct (Ziv): a client's own login never sees the microphone (the call is KM BOT's
# /voice) or "Back to KM BOT": both lead outside its fence. Hidden by CSS before the
# first paint (the scripts still find the elements they set), and the flag tells
# workspace.js not to draw the bar's voice-call button. Owner pages never get it.
SCOPED_HEAD = (
    # 12-Oct: .solo-entry too - Record without a script is the owner's until Ziv says a
    # client gets it (then: this selector, /record/solo in SCOPED_PAGE_PATHS and the
    # production_solo_for_clients setting).
    '<style id="tce-scoped">.kmbot-link,#talkHeader,#talkFab,.book-entry,.hooks-entry,.solo-entry{display:none!important}</style>'
    "<script>window.TCE_SCOPED = true;</script>"
    "</head>"
)

# 29-Oct (Ziv, Connie: "all talk to features on tce need to work for her!"): a client
# login whose workspace has its own call seat (settings.client_voice_seats) keeps every
# Talk button. They open that seat on the client's own host, never the owner's tce seat;
# "Back to KM BOT" and Record without a script stay hidden.
SEAT_ID = re.compile(r"^[a-z][a-z0-9-]{0,40}$")


def voice_seat(ws) -> str:
    """The KM BOT seat a client workspace talks to, or "" (no mic, as before)."""
    for part in (settings.client_voice_seats or "").split(","):
        ws_text, sep, seat = part.strip().partition(":")
        if sep and ws_text.strip() == str(ws) and SEAT_ID.match(seat.strip()):
            return seat.strip()
    return ""


def _scoped_head(ws) -> str:
    from tce.api.private_access import story_test

    head = _scoped_seat_head(ws)
    if story_test(ws):  # 18-Dec (T-29878): an internal test workspace draws the Storytelling tab
        head = head.replace("</head>", "<script>window.TCE_STORY_TEST = true;</script></head>")
    return head


def _scoped_seat_head(ws) -> str:
    seat = voice_seat(ws)
    if not seat:
        return SCOPED_HEAD
    return (
        '<style id="tce-scoped">.kmbot-link,.book-entry,.hooks-entry,.solo-entry{display:none!important}</style>'
        f'<script>window.TCE_SCOPED = true; window.TCE_VOICE_SEAT = "{seat}";</script>'
        "</head>"
    )


def _lane_tabs_head(ws) -> str:
    """23-Oct: a workspace whose Topics tabs are its lanes (Connie) gets the same lanes
    as the week's filter chips: [[key, label], ...]. Nothing for any other workspace."""
    import json

    from tce.editorial.inbox import lane_tab_profile
    from tce.editorial.lineup import LANE_LABELS

    profile = lane_tab_profile(ws)
    if profile is None:
        return ""
    tabs = [[lane.key, LANE_LABELS.get(lane.key, lane.label)] for lane in profile.lanes]
    return "<script>window.TCE_LANE_TABS = " + json.dumps(tabs) + ";</script>"


def _lengths_head(ws) -> str:
    """17-Dec: a client workspace whose ideas carry a planned length gets the three names
    and their seconds in its own language: {key: [name, seconds]}. Nothing for any other."""
    import json

    from tce.editorial.lane_profile import profile_for

    profile = profile_for(ws)
    if profile is None or profile.length_names is None:
        return ""
    names = {key: list(value) for key, value in profile.length_names.items()}
    return "<script>window.TCE_LENGTHS = " + json.dumps(names) + ";</script>"


PERSON_SLUG = re.compile(r"^[a-z][a-z0-9-]{0,20}$")
PERSON_LABEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.'-]{0,23}$")


def person_switch_group(ws) -> list[dict]:
    """7-Dec (T-28066): the people a client login can switch between, the current one
    marked, or [] when the workspace is in no group. A group with any bad entry, a
    repeated slug or fewer than two people is ignored whole (never half drawn)."""
    import uuid

    for group in (settings.person_switch_groups or "").split(";"):
        people: list[dict] = []
        for part in group.split(","):
            bits = [bit.strip() for bit in part.strip().split(":")]
            if len(bits) != 3 or not PERSON_SLUG.match(bits[0]) or not PERSON_LABEL.match(bits[1]):
                people = []
                break
            try:
                person_ws = uuid.UUID(bits[2])
            except ValueError:
                people = []
                break
            people.append({"slug": bits[0], "label": bits[1], "current": str(person_ws) == str(ws)})
        slugs = {person["slug"] for person in people}
        if len(people) >= 2 and len(slugs) == len(people) and any(p["current"] for p in people):
            return people
    return []


def _person_switch_head(ws, request: Request) -> str:
    """The switch at the top of a client's pages, only where the proxy maps the
    tce_person cookie to each person's own key (it says so with X-TCE-Person-Switch)."""
    import json

    if (request.headers.get("x-tce-person-switch") or "").strip().lower() != "on":
        return ""
    people = person_switch_group(ws)
    if not people:
        return ""
    return (
        '<link rel="stylesheet" href="person-switch.css">'
        "<script>window.TCE_PERSONS = " + json.dumps(people).replace("<", "\\u003c") + ";</script>"
        '<script src="person-switch.js" defer></script>'
    )


def _localize(html: str, request: Request) -> str:
    ws = _scoped_workspace(request)
    if ws is None:
        return html
    from tce.api.private_access import hootsuite_workspace, solo_allowed, studio_pilot

    scoped_head = _scoped_head(ws)
    if hootsuite_workspace(ws):
        scoped_head = scoped_head.replace(
            "</head>", "<script>window.TCE_HOOTSUITE = true;</script></head>"
        )
    if studio_pilot(ws):
        scoped_head = scoped_head.replace(",.hooks-entry", "").replace(
            "</head>", "<script>window.TCE_STUDIO_PILOT = true;</script></head>"
        )
    if solo_allowed(ws):
        scoped_head = scoped_head.replace(",.solo-entry", "").replace(
            "</head>", "<script>window.TCE_SOLO = true;</script></head>"
        )
    html = html.replace(
        "</head>",
        _lane_tabs_head(ws) + _lengths_head(ws) + _person_switch_head(ws, request) + scoped_head,
        1,
    )
    language = _page_language(request)
    if language == "fr":
        html = html.replace('<html lang="en">', '<html lang="fr">', 1)
        return html.replace("</head>", FR_HEAD, 1)
    if language != "he":
        return html
    html = html.replace('<html lang="en">', '<html lang="he" dir="rtl">', 1)
    return html.replace("</head>", HE_HEAD, 1)

# Every editorial workspace path serves the same shell; the page reads the URL
# and renders itself. They are real paths, not hash fragments, so the back
# button, a bookmark and a link in a message all behave the way he expects.
WORKSPACE_PATHS = ("/today", "/topics", "/week", "/library", "/settings")


def _load_html() -> str:
    global _CACHE
    if _CACHE is None:
        _CACHE = _HTML_PATH.read_text(encoding="utf-8")
    return _CACHE


@router.get("/", include_in_schema=False)
async def root_redirect(request: Request):
    # A client login has no operator dashboard; its home is its own Today.
    if _scoped_workspace(request) is not None:
        return RedirectResponse(url="/today")
    if not request.url.query:
        # A relative target also stays under the reverse proxy's /tce/ mount.
        return RedirectResponse(url="today")
    # Keep the query (e.g. ?week=2026-09-07) so deep links survive; the page validates it.
    # The path is fixed, so the query can never redirect anywhere else.
    query = request.url.query
    return RedirectResponse(url="/dashboard" + (f"?{query}" if query else ""))


@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard():
    return _load_html()


@router.get("/record", response_class=HTMLResponse)
async def recording_studio(request: Request):
    return HTMLResponse(_localize(_RECORDING_HTML_PATH.read_text(encoding="utf-8"), request))


@router.get("/record/solo", response_class=HTMLResponse)
async def recording_solo(request: Request):
    """12-Oct: Record without a script. A client login reaches it only where Ziv said so:
    the setting for every client, or a workspace whose lane profile has it (17-Dec)."""
    from tce.api.private_access import solo_allowed

    ws = _scoped_workspace(request)
    if ws is not None and not solo_allowed(ws):
        return RedirectResponse(url="/record")
    html = _localize(_SOLO_HTML_PATH.read_text(encoding="utf-8"), request)
    if ws is not None:
        # This page sits one level down, so the head's own files are one level up.
        for name in ("i18n-he.js", "i18n-he.css", "i18n-fr.js", "person-switch.js", "person-switch.css"):
            html = html.replace(f'"{name}"', f'"../{name}"')
    return HTMLResponse(html)


@router.get("/book", response_class=HTMLResponse)
@router.get("/book/{chapter}", response_class=HTMLResponse)
async def book_page(request: Request, chapter: int | None = None):
    """9-Nov (T-19730): the Book, the owner's only. A client login never reaches it (the
    scoped fence lists no /book path); this sends one to its own Today as well."""
    if _scoped_workspace(request) is not None:
        return RedirectResponse(url="/today")
    return HTMLResponse(_BOOK_HTML_PATH.read_text(encoding="utf-8"))


@router.get("/book.js", include_in_schema=False)
async def book_js():
    from fastapi.responses import Response

    return Response(_BOOK_JS_PATH.read_text(encoding="utf-8"), media_type="application/javascript")


@router.get("/book.css", include_in_schema=False)
async def book_css():
    from fastapi.responses import Response

    return Response(_BOOK_CSS_PATH.read_text(encoding="utf-8"), media_type="text/css")


async def _workspace_enabled() -> bool:
    """Is the editorial workspace on for this install?

    Fail-closed on a database problem: the studio still works without any of
    this, and sending him to a half-loaded new surface when the DB is unhappy is
    worse than sending him to the one that has been working for weeks.
    """
    try:
        from tce.db.session import async_session
        from tce.services.feature_flags import FeatureFlagService

        async with async_session() as db:
            enabled = await FeatureFlagService(db).is_enabled("editorial_workspace_v2")
            await db.commit()
            return bool(enabled)
    except Exception:
        return False


async def _workspace_page(request: Request | None = None) -> HTMLResponse | RedirectResponse:
    if not await _workspace_enabled():
        return RedirectResponse(url="/record")
    # Read fresh each request, like /record. The dashboard's in-process cache
    # is why a dashboard edit needs a restart, and this surface changes often.
    html = _WORKSPACE_HTML_PATH.read_text(encoding="utf-8")
    return HTMLResponse(_localize(html, request) if request is not None else html)


@router.get("/growth", response_class=HTMLResponse, include_in_schema=False)
async def growth_screen(request: Request):
    from fastapi import HTTPException
    from tce.api.private_access import require_private_access, require_private_workspace
    from tce.hooks.opening_readback import is_owner

    key = request.headers.get("x-tce-editor-key")
    auth = request.headers.get("authorization")
    await require_private_access(auth, key)
    ws = await require_private_workspace(auth, key, request.headers.get("x-workspace-id"))
    if not is_owner(ws):
        raise HTTPException(403, "Private workspace only")
    return HTMLResponse(Path(__file__).with_name("growth.html").read_text(encoding="utf-8"),
                        headers={"Cache-Control": "private, no-store"})


@router.get("/today", response_class=HTMLResponse, include_in_schema=False)
@router.get("/topics", response_class=HTMLResponse, include_in_schema=False)
@router.get("/week", response_class=HTMLResponse, include_in_schema=False)
@router.get("/make", response_class=HTMLResponse, include_in_schema=False)
@router.get("/hooks", response_class=HTMLResponse, include_in_schema=False)
@router.get("/trends", response_class=HTMLResponse, include_in_schema=False)
@router.get("/library", response_class=HTMLResponse, include_in_schema=False)
@router.get("/settings", response_class=HTMLResponse, include_in_schema=False)
# 8-Dec (T-28067): the Connect Hootsuite link in his email; Settings, opened at that card.
@router.get("/hootsuite", response_class=HTMLResponse, include_in_schema=False)
async def workspace_shell(request: Request):
    return await _workspace_page(request)


@router.get("/topics/{candidate_id}", response_class=HTMLResponse, include_in_schema=False)
async def workspace_topic(candidate_id: str, request: Request):
    return await _workspace_page(request)


@router.get("/scripts/{packet_id}", response_class=HTMLResponse, include_in_schema=False)
async def workspace_script(packet_id: str, request: Request):
    return await _workspace_page(request)


# 1-Oct final review: the notes sheet's own address. Without it a reload of the sheet, a
# phone restoring the tab, a pasted link or the Back link of the voice's sign-in page
# all landed on {"detail":"Not Found"}. The shell's <base> keeps its assets working here.
@router.get("/library/{upload_id}/talk", response_class=HTMLResponse, include_in_schema=False)
async def workspace_notes_sheet(upload_id: str, request: Request):
    return await _workspace_page(request)


# 3-Oct: "Jennifer's rules", the rules she learned from his notes, each with the video it
# came from and a Delete button. Its own address, so a reload or a pasted link lands on it.
@router.get("/library/rules", response_class=HTMLResponse, include_in_schema=False)
async def workspace_rules(request: Request):
    return await _workspace_page(request)


@router.get("/story-shelf.js", include_in_schema=False)
async def story_shelf_js():
    from fastapi.responses import FileResponse

    return FileResponse(Path(__file__).with_name("story-shelf.js"), media_type="application/javascript",
                        headers=_STUDIO_ASSET_HEADERS)


@router.get("/story-shelf.css", include_in_schema=False)
async def story_shelf_css():
    from fastapi.responses import FileResponse

    return FileResponse(Path(__file__).with_name("story-shelf.css"), media_type="text/css",
                        headers=_STUDIO_ASSET_HEADERS)


@router.get("/creator-studio.js", include_in_schema=False)
async def creator_studio_js():
    from fastapi.responses import FileResponse

    return FileResponse(Path(__file__).with_name("creator-studio.js"), media_type="application/javascript",
                        headers=_STUDIO_ASSET_HEADERS)


@router.get("/creator-research.js", include_in_schema=False)
async def creator_research_js():
    from fastapi.responses import FileResponse

    return FileResponse(Path(__file__).with_name("creator-research.js"), media_type="application/javascript",
                        headers=_STUDIO_ASSET_HEADERS)


@router.get("/creator-studio.css", include_in_schema=False)
async def creator_studio_css():
    from fastapi.responses import FileResponse

    return FileResponse(Path(__file__).with_name("creator-studio.css"), media_type="text/css",
                        headers=_STUDIO_ASSET_HEADERS)


@router.get("/workspace.css", include_in_schema=False)
async def workspace_css():
    from fastapi.responses import Response

    return Response(_WORKSPACE_CSS_PATH.read_text(encoding="utf-8"), media_type="text/css")


@router.get("/workspace-sw.js", include_in_schema=False)
async def workspace_sw():
    """The push service worker.

    `Service-Worker-Allowed: /` lets it control the whole app even though it is
    served from a path, which is what makes a notification tap reuse the tab he
    already has open instead of stacking windows.
    """
    from fastapi.responses import Response

    return Response(
        _WORKSPACE_SW_PATH.read_text(encoding="utf-8"),
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


@router.get("/workspace-icon-{size}.png", include_in_schema=False)
async def workspace_icon(size: int):
    from fastapi import HTTPException
    from fastapi.responses import FileResponse

    if size not in (192, 512):
        raise HTTPException(status_code=404)
    return FileResponse(Path(__file__).with_name(f"workspace-icon-{size}.png"), media_type="image/png")


@router.get("/workspace.webmanifest", include_in_schema=False)
async def workspace_manifest():
    """Makes the workspace installable.

    This is not decoration on iOS: Safari only delivers web push to a site that
    has been added to the Home Screen, so without a manifest the notification
    feature would silently do nothing on the one device he actually uses.
    """
    from fastapi.responses import JSONResponse

    return JSONResponse(
        {
            "name": "TCE editorial workspace",
            "short_name": "TCE",
            "icons": [
                {"src": f"workspace-icon-{size}.png", "sizes": f"{size}x{size}", "type": "image/png"}
                for size in (192, 512)
            ],
            "start_url": "today",
            "scope": "./",
            "display": "standalone",
            "background_color": "#f7f3e8",
            "theme_color": "#10213b",
        },
        media_type="application/manifest+json",
    )


@router.get("/workspace.js", include_in_schema=False)
async def workspace_js():
    from fastapi.responses import Response

    return Response(
        _WORKSPACE_JS_PATH.read_text(encoding="utf-8"),
        media_type="application/javascript",
        headers=_STUDIO_ASSET_HEADERS,
    )


@router.get("/talk-voice.js", include_in_schema=False)
async def talk_voice_js():
    from fastapi.responses import Response

    return Response(
        _TALK_VOICE_JS_PATH.read_text(encoding="utf-8"),
        media_type="application/javascript",
    )


@router.get("/talk-voice.css", include_in_schema=False)
async def talk_voice_css():
    from fastapi.responses import Response

    return Response(_TALK_VOICE_CSS_PATH.read_text(encoding="utf-8"), media_type="text/css")


@router.get("/recording.css", include_in_schema=False)
async def recording_css():
    from fastapi.responses import Response

    return Response(_RECORDING_CSS_PATH.read_text(encoding="utf-8"), media_type="text/css")


@router.get("/recording.js", include_in_schema=False)
async def recording_js():
    from fastapi.responses import Response

    return Response(
        _RECORDING_JS_PATH.read_text(encoding="utf-8"),
        media_type="application/javascript",
    )


@router.get("/recording-resume.js", include_in_schema=False)
async def recording_resume_js():
    from fastapi.responses import Response

    return Response(_RECORDING_RESUME_JS_PATH.read_text(encoding="utf-8"), media_type="application/javascript")


@router.get("/take-reward.js", include_in_schema=False)
async def take_reward_js():
    from fastapi.responses import Response

    return Response(_TAKE_REWARD_JS_PATH.read_text(encoding="utf-8"), media_type="application/javascript")


@router.get("/recording-solo.js", include_in_schema=False)
async def recording_solo_js():
    from fastapi.responses import Response

    return Response(_SOLO_JS_PATH.read_text(encoding="utf-8"), media_type="application/javascript")


_PERSON_SWITCH_JS_PATH = Path(__file__).parent / "person-switch.js"
_PERSON_SWITCH_CSS_PATH = Path(__file__).parent / "person-switch.css"


@router.get("/person-switch.js", include_in_schema=False)
async def person_switch_js():
    from fastapi.responses import Response

    return Response(
        _PERSON_SWITCH_JS_PATH.read_text(encoding="utf-8"),
        media_type="application/javascript",
        headers=_STUDIO_ASSET_HEADERS,
    )


@router.get("/person-switch.css", include_in_schema=False)
async def person_switch_css():
    from fastapi.responses import Response

    return Response(
        _PERSON_SWITCH_CSS_PATH.read_text(encoding="utf-8"), media_type="text/css", headers=_STUDIO_ASSET_HEADERS
    )


@router.get("/i18n-he.js", include_in_schema=False)
async def i18n_he_js():
    from fastapi.responses import Response

    return Response(_I18N_HE_JS_PATH.read_text(encoding="utf-8"), media_type="application/javascript")


@router.get("/i18n-he.css", include_in_schema=False)
async def i18n_he_css():
    from fastapi.responses import Response

    return Response(_I18N_HE_CSS_PATH.read_text(encoding="utf-8"), media_type="text/css")


@router.get("/i18n-fr.js", include_in_schema=False)
async def i18n_fr_js():
    from fastapi.responses import Response

    return Response(_I18N_FR_JS_PATH.read_text(encoding="utf-8"), media_type="application/javascript")
