"""French screens for a French workspace's own login (8-Dec-2026, IH4U, T-14573).

Joanne's workspace is French since f00e1a23 (speech, edit, captions), but her pages were
English: dashboard._localize knew only Hebrew. A page served to a scoped key whose
workspace language is "fr" now comes back with <html lang="fr"> and the French UI layer
(i18n-fr.js), left to right. Every other page is exactly what it was: the owner's pages
are the files on disk, a Hebrew login (Matan, Malki) gets the Hebrew head and nothing
French, an English login gets only its scoped head.

The French file covers every key and every pattern of i18n-he.js, so a string the Hebrew
screens translate is never left English on hers. The browser walk at the end opens every
screen of her login at 390px and 1280px and fails on English words, on text the layer
should have translated, on a clipped label and on a page wider than the screen. It writes
screenshots to TCE_SHOT_DIR when set. Synthetic keys and data only.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from tce.api import dashboard
from tce.api.private_access import ScopedEditorGuard
from tce.settings import settings

API = Path(dashboard.__file__).parent
NODE = shutil.which("node")
OWNER_KEY = "owner-key-" + uuid.uuid4().hex
MATAN_KEY = "matan-key-" + uuid.uuid4().hex
MALKI_KEY = "malki-key-" + uuid.uuid4().hex
JOANNE_KEY = "joanne-key-" + uuid.uuid4().hex
ENGLISH_KEY = "english-key-" + uuid.uuid4().hex
OWNER_WS = "3e8c3f9c-0213-57cd-ab30-173d5700090f"
MATAN_WS = "40c0f179-7d5e-4397-b4de-b0b2f3e96fc2"
MALKI_WS = "7f6c2d1e-3a4b-4c5d-8e9f-0a1b2c3d4e5f"  # synthetic (her Hebrew workspace)
JOANNE_WS = "2b8e4f61-9c3d-4a7e-b5f0-6d1c8a2e9f34"  # synthetic (her French workspace)
ENGLISH_WS = "5b1f7f0e-8a52-4d0a-9d3e-2f6c1e0a7b44"
PAGES = ("/record", "/today", "/topics", "/week", "/library", "/settings",
         "/topics/abc", "/scripts/abc", "/library/abc/talk", "/library/rules")
FR_TAG = '<script src="i18n-fr.js"></script>'
# The IH4U shared login: one switch, each person fenced to her own workspace.
IH4U_GROUP = f"malki:Malki:{MALKI_WS},joanne:Joanne:{JOANNE_WS}"


def _file_for(path: str) -> str:
    name = "recording.html" if path == "/record" else "workspace.html"
    return (API / name).read_text(encoding="utf-8")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "private_access_key", SecretStr(OWNER_KEY))
    monkeypatch.setattr(settings, "editor_default_workspace_id", OWNER_WS)
    monkeypatch.setattr(settings, "editor_workspace_keys", SecretStr(
        f"{MATAN_KEY}:{MATAN_WS},{MALKI_KEY}:{MALKI_WS},{JOANNE_KEY}:{JOANNE_WS},{ENGLISH_KEY}:{ENGLISH_WS}"))
    monkeypatch.setattr(settings, "workspace_languages", f"{MATAN_WS}:he,{MALKI_WS}:he,{JOANNE_WS}:fr")
    monkeypatch.setattr(settings, "workspace_lane_profiles", "", raising=False)
    monkeypatch.setattr(settings, "client_voice_seats", "")
    monkeypatch.setattr(settings, "person_switch_groups", "")
    monkeypatch.setattr(settings, "studio_pilot_workspaces", "")

    async def enabled():
        return True

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    app = FastAPI()
    app.include_router(dashboard.router)
    app.add_middleware(ScopedEditorGuard)
    return TestClient(app)


# --- Her pages: French, left to right, the French layer before the page's scripts ----

@pytest.mark.parametrize("path", PAGES)
def test_a_french_login_gets_french_pages(client, path):
    r = client.get(path, headers={"X-TCE-Editor-Key": JOANNE_KEY})
    assert r.status_code == 200
    html = r.text
    assert '<html lang="fr">' in html and 'dir="rtl"' not in html
    assert FR_TAG in html and html.index(FR_TAG) < html.index("</head>")
    assert "i18n-he" not in html and "Heebo" not in html
    # Nothing else in the page changed: only her scoped head and the French tag.
    assert html == (_file_for(path).replace('<html lang="en">', '<html lang="fr">', 1)
                    .replace("</head>", dashboard.SCOPED_HEAD, 1).replace("</head>", dashboard.FR_HEAD, 1))


def test_her_shared_login_keeps_its_switch_and_her_voice_seat(client, monkeypatch):
    monkeypatch.setattr(settings, "client_voice_seats", f"{MALKI_WS}:tce-malki,{JOANNE_WS}:tce-joanne")
    monkeypatch.setattr(settings, "person_switch_groups", IH4U_GROUP)
    html = client.get("/today", headers={"X-TCE-Editor-Key": JOANNE_KEY, "X-TCE-Person-Switch": "on"}).text
    assert '<html lang="fr">' in html and FR_TAG in html
    assert 'window.TCE_VOICE_SEAT = "tce-joanne"' in html
    assert '"slug": "joanne", "label": "Joanne", "current": true' in html
    assert html.index("person-switch.js") < html.index(FR_TAG) < html.index("</head>")


def test_the_french_layer_is_served_to_her_login(client):
    r = client.get("/i18n-fr.js", headers={"X-TCE-Editor-Key": JOANNE_KEY})
    assert r.status_code == 200 and "javascript" in r.headers["content-type"]
    assert 'lang: "fr"' in r.text


# --- Everyone else: byte for byte what they got before -------------------------------

@pytest.mark.parametrize("path", PAGES)
@pytest.mark.parametrize("headers", [{}, {"X-TCE-Editor-Key": OWNER_KEY}])
def test_owner_pages_are_still_the_files(client, path, headers):
    r = client.get(path, headers=headers)
    assert r.status_code == 200
    assert r.text == _file_for(path)


@pytest.mark.parametrize("path", PAGES)
@pytest.mark.parametrize("key", [MATAN_KEY, MALKI_KEY])
def test_hebrew_logins_get_exactly_the_hebrew_pages_as_before(client, path, key):
    html = client.get(path, headers={"X-TCE-Editor-Key": key}).text
    assert "i18n-fr" not in html
    assert html == (_file_for(path).replace("</head>", dashboard.SCOPED_HEAD, 1)
                    .replace('<html lang="en">', '<html lang="he" dir="rtl">', 1)
                    .replace("</head>", dashboard.HE_HEAD, 1))


def test_malkis_shared_login_page_is_exactly_as_before(client, monkeypatch):
    """Her real settings: her voice seat and the IH4U switch. Every added byte spelled out."""
    monkeypatch.setattr(settings, "client_voice_seats", f"{MALKI_WS}:tce-malki,{JOANNE_WS}:tce-joanne")
    monkeypatch.setattr(settings, "person_switch_groups", IH4U_GROUP)
    people = [{"slug": "malki", "label": "Malki", "current": True},
              {"slug": "joanne", "label": "Joanne", "current": False}]
    switch = ('<link rel="stylesheet" href="person-switch.css">'
              "<script>window.TCE_PERSONS = " + json.dumps(people) + ";</script>"
              '<script src="person-switch.js" defer></script>')
    seat = ('<style id="tce-scoped">.kmbot-link,.book-entry,.hooks-entry,.solo-entry{display:none!important}</style>'
            '<script>window.TCE_SCOPED = true; window.TCE_VOICE_SEAT = "tce-malki";</script></head>')
    for path in PAGES:
        html = client.get(path, headers={"X-TCE-Editor-Key": MALKI_KEY, "X-TCE-Person-Switch": "on"}).text
        assert html == (_file_for(path).replace("</head>", switch + seat, 1)
                        .replace('<html lang="en">', '<html lang="he" dir="rtl">', 1)
                        .replace("</head>", dashboard.HE_HEAD, 1)), path


@pytest.mark.parametrize("path", PAGES)
def test_an_english_login_gets_exactly_the_english_pages_as_before(client, path):
    html = client.get(path, headers={"X-TCE-Editor-Key": ENGLISH_KEY}).text
    assert html == _file_for(path).replace("</head>", dashboard.SCOPED_HEAD, 1)


# --- The layer itself (Node) --------------------------------------------------------

needs_node = pytest.mark.skipif(not NODE, reason="node not installed")

# The Hebrew file exports its words but not its patterns: read them from its source.
HE_PATTERNS_JS = r"""
const fs = require("fs");
const src = fs.readFileSync(%s, "utf8");
const start = src.indexOf("var PATTERNS = [");
const end = src.indexOf("\n  ];", start);
const list = new Function("return " + src.slice(start + "var PATTERNS = ".length, end + 4))();
"""


def _node(script: str, **env):
    out = subprocess.run([NODE, "-e", script], check=True, capture_output=True, text=True, timeout=30,
                         env={**os.environ, **env}).stdout
    return json.loads(out)


@needs_node
def test_every_hebrew_word_has_a_french_entry():
    he, fr = json.dumps(str(API / "i18n-he.js")), json.dumps(str(API / "i18n-fr.js"))
    got = _node(
        f"const he = require({he}).EXACT, fr = require({fr}).EXACT;"
        "process.stdout.write(JSON.stringify({"
        " he: Object.keys(he).length,"
        " missing: Object.keys(he).filter((k) => !Object.prototype.hasOwnProperty.call(fr, k)),"
        " empty: Object.keys(fr).filter((k) => !String(fr[k]).trim())}));"
    )
    assert got["he"] > 700
    assert got["missing"] == [] and got["empty"] == []


@needs_node
def test_every_hebrew_pattern_has_a_french_twin():
    he, fr = json.dumps(str(API / "i18n-he.js")), json.dumps(str(API / "i18n-fr.js"))
    got = _node(
        HE_PATTERNS_JS % he
        + f"const frList = require({fr}).PATTERNS;"
        "const key = (p) => p[0].source + '/' + p[0].flags;"
        "const frKeys = new Set(frList.map(key));"
        "process.stdout.write(JSON.stringify({he: list.length,"
        " missing: list.map(key).filter((k) => !frKeys.has(k))}));"
    )
    assert got["he"] > 100
    assert got["missing"] == []


@needs_node
def test_the_french_layer_translates_the_interface_and_leaves_her_words_alone():
    path = json.dumps(str(API / "i18n-fr.js"))
    got = _node(
        f"const t = require({path}).translate;"
        "process.stdout.write(JSON.stringify(["
        "t('Record'), t('  Points '), t('Full script'), t('Point 3'), t('Resume'), t('Finish'),"
        "t('Why (private): it is short'), t('Today'), t('Needs you:'), t('3 rules'), t('1 rules'),"
        "t('Line 2 was flagged: le prix'), t('Save this clip before switching?'),"
        "t('Bonjour, voici mon script.'), t('Some English content line'), t('')]));"
    )
    nb, apos = chr(160), chr(8217)  # no-break space, typographic apostrophe
    assert got[:13] == ["Filmer", "  Points ", "Script complet", "Point 3", "Reprendre", "Terminer",
                        f"Pourquoi (privé){nb}: it is short", f"Aujourd{apos}hui", f"Vous attend{nb}:",
                        "3 règles", "1 règle", f"La phrase 2 a été signalée{nb}: le prix",
                        f"Enregistrer ce clip avant de changer{nb}?"]
    assert got[13:] == [None, None, None]


@needs_node
def test_french_text_has_no_dashes_no_hebrew_and_never_wraps_a_mark_alone():
    path = json.dumps(str(API / "i18n-fr.js"))
    got = _node(
        f"const api = require({path});"
        "const texts = Object.values(api.EXACT).concat(api.PATTERNS.map((p) => p[1]).filter((v) => typeof v === 'string'));"
        "process.stdout.write(JSON.stringify(texts.filter((v) =>"
        " /[\\u2013\\u2014\\u0590-\\u05ff]|--| [:;!?»]|« /.test(v))));"
    )
    assert got == []


@needs_node
@pytest.mark.parametrize("iso,want", [
    ("2026-10-07T22:00:00Z", "Le système fait une courte pause et reprend jeudi 8 octobre à 01:00"),
    ("2026-12-31T23:15:00", "Le système fait une courte pause et reprend vendredi 1 janvier à 01:15"),
])
def test_the_capacity_banner_is_one_french_line_in_israel_time(iso, want):
    path = json.dumps(str(API / "i18n-fr.js"))
    line = f"Subscription capacity: You've hit your weekly limit; resumes at {iso}"
    got = _node(f"process.stdout.write(JSON.stringify(require({path}).translate({json.dumps(line)})))", TZ="UTC")
    assert got == want


# --- Her Talk page (KM BOT's voice.html on her host, Ziv "talk + he", 8-Dec) --------------
# Her vhost swaps the page's /i18n-he.js tag for this file. These are the words KM BOT's
# web/voice.html (8-Dec-2026) writes on a client's call; the page is not in this repo, so
# its list lives here. A new Talk word or tool on KM BOT's side goes here and in i18n-fr.js.

TALK_PAGE = [
    # fixed labels
    "Talk to KM BOT", "Voice call", "Background", "Light", "Dark", "Console", "Back", "Talk to",
    "checking the box…", "board loads when you press Talk", "Talk", "Stop", "Mute", "Unmute",
    "Mute your microphone", "Unmute your microphone", "Your camera, as the video records it",
    "Keep listening in other apps", "Press Talk, allow the microphone, and just speak.",
    "Voice and language settings", "Updates waiting",
    "Finished while you were talking. I will offer them at the next pause, or read one here.",
    "Conversation", "The conversation will appear here.", "…or type it, if a name came out wrong",
    "Send", "You", "Work you handed over", "An update", "Read it", "Nothing came back.", "Show all", "Show less",
    "A spoken conversation. Say what you want changed; it will tell you what it did.",
    # the status line under Talk
    "Connecting…", "Natural voice connecting…", "Listening - just talk.", "Listening.", "Thinking…",
    "Speaking - press Esc to cut in.", "Listening mode - say over to you when you're done.",
    "Muted. The agent cannot hear you until you press Unmute.", "Hanging up…", "Call ended.",
    "Call ended. Press Talk to start again.",
    "This browser has no speech recognition, so type below instead. Chrome has it.",
    "Talk is in a small window now. Open Waze or any app and keep talking. Tap the window to come back.",
    "The voice service is not answering right now. Try again in a minute, or go Back.",
    "The voice service is not answering right now. Try again in a minute.",
    "The voice service is not answering right now. Try again in a moment.",
    "Part of what you said on the call did not reach me", "Say it again or type it here.",
    # the voice pill
    "Not connected", "Reconnecting…", "not signed in", "not answering", "Browser voice",
    "Browser voice · natural voice didn't connect", "The voice OpenAI reports it is using", "The voice asked for",
    # lines with a name, a number or a model in them
    "Talk to TCE", "Waking TCE…", "Moving you to jack…", "voice · marin", "2 waiting", "1 running", "3 finished",
    "Ready · offered by voice", "Did not go through · waiting for a pause",
    "Grok Voice 3 · Grok didn't connect", "GPT Live 1 did not connect, so this call is on the backup voice",
    "Your phone would not open the small window (NotAllowedError), so Talk stops hearing you about 10 seconds after "
    "you leave this screen.",
    "A spoken conversation with Doni. Ask about any open ticket, give instructions, and keep talking while the work runs.",
]
# The same word in French and in English: present in the dictionary, written as is.
TALK_SAME = {"Console", "Conversation"}
# KM BOT's TOOL_SAID (web/voice.html, 8-Dec-2026): what the call is doing, after "· ".
TALK_TOOLS = [
    "reading the ticket board", "opening that ticket", "handing that over", "checking what is running",
    "reading back what the agent did", "thinking it over", "moving the call", "reading the week",
    "opening the topic", "making the change", "recording the decision", "putting it away", "bringing it back",
    "choosing the hook", "reordering the week", "undoing that", "writing the script", "finding more hooks",
    "researching it", "saving the idea", "looking for ideas", "reading the recordings", "reading the posts",
    "publishing", "finding that moment", "saving the note", "reading the notes", "making the new version",
    "going back a version", "checking the edit", "reading the rules", "reading the edit", "settling the hold",
    "working on it", "call moved from tce to jack",
]


@needs_node
def test_every_word_of_her_talk_page_is_french():
    path = json.dumps(str(API / "i18n-fr.js"))
    lines = TALK_PAGE + ["· " + tool for tool in TALK_TOOLS]
    got = _node(f"const t = require({path}).translate;"
                f"process.stdout.write(JSON.stringify({json.dumps(lines)}.map((s) => t(s))));")
    left = [s for s, fr in zip(lines, got, strict=True)
            if fr is None or (fr == s and s not in TALK_SAME)]
    assert left == []
    said = dict(zip(lines, got, strict=True))
    assert said["Voice call"] == "Appel vocal"
    assert said["· reading the week"] == "· lecture de la semaine"
    assert said["Talk to TCE"] == "Parler à TCE"


# --- Every screen of her login in a real browser, phone and desktop ------------------

FR_DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]  # weekday() order
FR_MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
             "septembre", "octobre", "novembre", "décembre"]
SIZES = {"phone": {"width": 390, "height": 844}, "desktop": {"width": 1280, "height": 900}}
PROVIDER = "You've hit your weekly limit · resets Oct 8, 1am (Asia/Jerusalem)"
PARK = (datetime.now(UTC) + timedelta(days=2)).replace(tzinfo=None, minute=0, second=0, microsecond=0)


def expected_capacity_line(retry_at_utc: datetime) -> str:
    local = retry_at_utc.replace(tzinfo=UTC).astimezone(ZoneInfo("Asia/Jerusalem"))
    return (f"Le système fait une courte pause et reprend {FR_DAYS[local.weekday()]} "
            f"{local.day} {FR_MONTHS[local.month - 1]} à {local:%H:%M}")


# English left on her screens: words French never uses, plus any text the layer knows
# how to translate but did not. Product and platform names may stay as they are.
LEAK_JS = r"""
() => {
  const allowed = /\b(TCE|KM BOT|KM|BOT|AI|IA|Instagram|Facebook|YouTube|TikTok|LinkedIn|Reels?|Shorts?|MP4|Creatorz|Jennifer|Malki|Joanne)\b/g;
  const english = /\b(the|your|you|and|with|this|that|is|are|of|to|for|not|what|have|has|will|it|from|be|was|in|at|my|we|here|there|ideas?|week|today|record|save|open|edit|ready|waiting|choose|pick|ask|write|written|being|nothing|no|yet|again|first|more|new|next|back|done|loading|reading)\b/i;
  const vis = (el) => {
    if (!el || el.closest('[hidden]')) return false;
    // A closed <details> keeps its menu laid out: only what is really drawn counts.
    if (el.checkVisibility && !el.checkVisibility()) return false;
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none';
  };
  const leak = (s) => {
    const text = String(s || '').trim();
    if (!text) return false;
    if (english.test(text.replace(allowed, ''))) return true;
    const t = window.TCE_I18N && window.TCE_I18N.translate(text);
    return t !== null && t !== undefined && t.trim() !== text;
  };
  const out = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const el = node.parentElement;
    if (!el || el.closest('script, style, textarea, input') || !vis(el)) continue;
    if (leak(node.nodeValue)) out.push((node.nodeValue || '').trim().slice(0, 200));
  }
  document.querySelectorAll('[aria-label], [title], [placeholder]').forEach((el) => {
    if (!vis(el)) return;
    ['aria-label', 'title', 'placeholder'].forEach((a) => {
      const v = el.getAttribute(a);
      if (v && leak(v)) out.push(a + ': ' + v.slice(0, 200));
    });
  });
  if (leak(document.title)) out.push('title: ' + document.title);
  return Array.from(new Set(out));
}
"""

# French runs about a fifth longer than English: a label cut off, spilling out of its
# button, or a page wider than the screen.
FIT_JS = r"""
() => {
  const vw = document.documentElement.clientWidth;
  const out = [];
  const vis = (el) => {
    if (!el || el.closest('[hidden]')) return false;
    // A closed <details> keeps its menu laid out: only what is really drawn counts.
    if (el.checkVisibility && !el.checkVisibility()) return false;
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none';
  };
  const inScroller = (el) => {
    for (let p = el.parentElement; p; p = p.parentElement) {
      const o = getComputedStyle(p).overflowX;
      if ((o === 'auto' || o === 'scroll') && p.scrollWidth > p.clientWidth + 1) return true;
    }
    return false;
  };
  if (document.documentElement.scrollWidth > vw + 1) {
    out.push('page is ' + document.documentElement.scrollWidth + 'px wide on a ' + vw + 'px screen');
  }
  document.querySelectorAll('button, a, label, summary, [role="tab"], .chip, h1, h2, h3, h4, .kicker, .tab, .pill')
    .forEach((el) => {
      if (!vis(el) || !el.textContent.trim()) return;
      const st = getComputedStyle(el);
      if (st.display === 'inline') return;
      const text = el.textContent.trim().replace(/\s+/g, ' ').slice(0, 80);
      if (el.scrollWidth > el.clientWidth + 2) out.push('too wide for its box: ' + text);
      const r = el.getBoundingClientRect();
      if ((r.right > vw + 1 || r.left < -1) && !inScroller(el)) out.push('off the screen: ' + text);
    });
  return Array.from(new Set(out));
}
"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _seed(sm, full: bool, tmp_path: Path) -> dict:
    from tce.editorial.common import packet_key_text
    from tce.editorial.lineup import week_start_for
    from tce.llm import LLMRequest
    from tce.llm import queue as llm_queue
    from tce.models.content_run import WorkerGroupState
    from tce.models.editorial import RecordingPacket, RecordingUpload, TopicCandidate, VideoPublication
    from tce.models.editorial_workspace import WeeklyLineup, WeeklyLineupItem
    from tce.models.jennifer import EditorRule
    from tests.unit.test_editorial_packets import good_output

    ws = uuid.UUID(JOANNE_WS)

    def candidate(title: str, status: str = "selected") -> TopicCandidate:
        return TopicCandidate(
            id=uuid.uuid4(), workspace_id=ws, week_start=week_start_for(None),
            moment_ids=[str(uuid.uuid4())], title=title,
            lesson="Acheter en Israël se prépare depuis la France, pas à l'aéroport.",
            audience="Familles françaises qui préparent leur alya",
            reasons_to_care=["Elles veulent savoir par où commencer"],
            public_angle="Le premier pas, avant même de visiter.",
            gates={}, citations_private=[], status=status, origin="selector",
            freshness_role="evergreen", rank=1,
        )

    out: dict = {}
    async with sm() as s:
        s.add(WorkerGroupState(group_key=llm_queue.WORKER_GROUP_KEY, state="waiting_capacity",
                               retry_at=PARK, reason=f"{PROVIDER} {PROVIDER}"))
        lineup = WeeklyLineup(id=uuid.uuid4(), workspace_id=ws, week_start=week_start_for(None), primary_slots=3)
        s.add(lineup)
        await s.flush()
        if not full:
            await s.commit()
            return out
        ready = candidate("Pourquoi acheter en Israël maintenant")
        bare = candidate("Les trois questions à poser avant de signer")
        spare = candidate("Beit Shemesh ou Jérusalem")
        waiting = candidate("Ce que coûte vraiment un achat sur plan", status="candidate")
        filmed = candidate("Le jour où les clés arrivent", status="recorded")
        s.add_all([ready, bare, spare, waiting, filmed])
        await s.flush()
        output = good_output()
        hooks = output["hook_options"]
        for h, text in zip(hooks, ("Vous pensez que c'est trop tôt pour acheter ?",
                                   "Le prix n'est pas le vrai problème.",
                                   "J'ai vu une famille perdre six mois sur un détail."), strict=False):
            h["text"] = text
            h["question"] = "Par où commencer ?"
            h["rationale"] = "Une question que chaque famille se pose."
        for beat, label in zip(output["beats"], ("Résultat", "Question", "Problèmes", "Ordre", "Leçons"),
                               strict=False):
            beat["label"] = label
        packet = RecordingPacket(
            id=uuid.uuid4(), workspace_id=ws, candidate_id=ready.id, version=1,
            bullets=["Ce qui se passe quand on attend trop.", "Pourquoi tout commence par le financement."],
            script_phrases=["Vous pensez que c'est trop tôt pour acheter ?", "Pas du tout.", "Voici pourquoi."],
            facebook_post="Publication Facebook", linkedin_post="", interviewer_prompt="Question",
            hook_options=hooks, selected_hook_id=output["selected_hook_id"], beats=output["beats"],
            citations_private=[], public_safety={"status": "clean", "issues": []}, status="ready",
        )
        s.add(packet)
        for rank, (cand, slot) in enumerate(((ready, "primary"), (bare, "primary"), (spare, "reserve")), 1):
            s.add(WeeklyLineupItem(id=uuid.uuid4(), workspace_id=ws, lineup_id=lineup.id,
                                   candidate_id=cand.id, rank=rank, slot=slot, lane="other", status="planned"))
        edited = tmp_path / "edited.mp4"
        edited.write_bytes(b"\x00" * 64)
        upload = RecordingUpload(
            id=uuid.uuid4(), workspace_id=ws, candidate_id=filmed.id, original_filename="w.mp4",
            storage_path=str(edited), sha256=uuid.uuid4().hex * 2, status="edited",
            edited_path=str(edited), created_at=datetime(2026, 12, 7, 9, 0),
            render_ref="r1", rendered_keep=[[0.0, 6.0]], edit_plan={"keep": [[0.0, 6.0]]},
        )
        raw = RecordingUpload(
            id=uuid.uuid4(), workspace_id=ws, candidate_id=filmed.id, original_filename="r.mp4",
            storage_path=str(edited), sha256=uuid.uuid4().hex * 2, status="uploaded",
            created_at=datetime(2026, 12, 7, 10, 0),
        )
        s.add_all([upload, raw])
        await s.flush()
        for platform, copy in {"instagram": {"caption": "Les clés, enfin."},
                               "facebook": {"message": "Le jour où les clés arrivent."},
                               "youtube": {"title": "Les clés arrivent", "description": "Une phrase.",
                                           "tags": ["alya"]},
                               "tiktok": {"caption": "Les clés arrivent"}}.items():
            s.add(VideoPublication(workspace_id=ws, upload_id=upload.id, candidate_id=filmed.id,
                                   platform=platform, status="draft", copy=copy))
        nonce = str(uuid.uuid4())
        job = await llm_queue.enqueue(s, LLMRequest(
            job_type="recording_packet", agent_name="recording_packet_writer",
            messages=[{"role": "user", "content": f"PACKET REQUEST: {nonce}\n\nIDEA"}],
            workspace_id=ws, run_id=bare.id, idempotency_key=packet_key_text(ws, nonce)))
        job.status, job.error_code, job.retry_at = "waiting_capacity", "capacity", PARK
        s.add(EditorRule(workspace_id=ws, text="Couper les silences avant chaque chiffre.",
                         source_upload_id=upload.id, times_applied=2, applied_uploads=[]))
        await s.commit()
        out.update(candidate=str(ready.id), packet=str(packet.id), upload=str(upload.id))
    return out


@pytest.fixture
def server(monkeypatch, tmp_path, request):
    pytest.importorskip("playwright.sync_api")
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from tce.api.routers import content_runs as content_runs_router
    from tce.api.routers import editorial as editorial_router
    from tce.api.routers import editorial_workspace as ews_router
    from tce.api.routers import llm_jobs as llm_jobs_router
    from tce.api.routers import production as prod
    from tce.db.session import get_db
    from tests.editorial_db import create_tables

    full = request.param == "full"
    monkeypatch.setattr(settings, "private_access_key", SecretStr(OWNER_KEY))
    monkeypatch.setattr(settings, "editor_default_workspace_id", OWNER_WS)
    monkeypatch.setattr(settings, "editor_workspace_keys", SecretStr(f"{JOANNE_KEY}:{JOANNE_WS}"))
    monkeypatch.setattr(settings, "workspace_languages", f"{MALKI_WS}:he,{JOANNE_WS}:fr")
    monkeypatch.setattr(settings, "workspace_lane_profiles", "", raising=False)
    # Her live settings: her own voice seat and the IH4U person switch.
    monkeypatch.setattr(settings, "client_voice_seats", f"{MALKI_WS}:tce-malki,{JOANNE_WS}:tce-joanne")
    monkeypatch.setattr(settings, "person_switch_groups", IH4U_GROUP)
    monkeypatch.setattr(settings, "studio_pilot_workspaces", "")
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path / "rec"))
    monkeypatch.setattr(settings, "production_google_export", "off")

    async def enabled():
        return True

    async def no_workers():
        return {"workers": [], "latest": None}

    monkeypatch.setattr(dashboard, "_workspace_enabled", enabled)
    monkeypatch.setattr(llm_jobs_router, "get_worker_status", no_workers)
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'fr.db').as_posix()}", poolclass=NullPool)
    sm = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def prepare():
        await create_tables(engine)
        return await _seed(sm, full, tmp_path)

    seeded = asyncio.run(prepare())
    monkeypatch.setattr(prod, "session_factory", lambda: sm)
    app = FastAPI()
    app.include_router(dashboard.router)
    app.include_router(prod.router, prefix="/api/v1")
    app.include_router(editorial_router.router, prefix="/api/v1")
    app.include_router(ews_router.router, prefix="/api/v1")
    app.include_router(ews_router.production_router, prefix="/api/v1")
    app.include_router(content_runs_router.router, prefix="/api/v1")
    app.dependency_overrides[editorial_router.get_editorial_sessionmaker] = lambda: sm
    if hasattr(ews_router, "get_editorial_sessionmaker"):
        app.dependency_overrides[ews_router.get_editorial_sessionmaker] = lambda: sm

    async def _db():
        async with sm() as s:
            yield s
            await s.commit()

    app.dependency_overrides[get_db] = _db
    app.add_middleware(ScopedEditorGuard)

    async def proxy(scope, receive, send):
        # Her host's proxy: her scoped key, and the person switch is on.
        if scope["type"] == "http":
            drop = {b"x-tce-editor-key", b"x-tce-person-switch"}
            headers = [(k, v) for k, v in scope["headers"] if k.lower() not in drop]
            headers += [(b"x-tce-editor-key", JOANNE_KEY.encode()), (b"x-tce-person-switch", b"on")]
            scope = dict(scope, headers=headers)
        await app(scope, receive, send)

    import uvicorn

    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(proxy, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("server did not start")
    try:
        yield {"base": f"http://127.0.0.1:{port}", "full": full, **seeded}
    finally:
        srv.should_exit = True
        thread.join(timeout=10)
        asyncio.run(engine.dispose())


@pytest.mark.parametrize("server", ["full", "empty"], indirect=True)
@pytest.mark.parametrize("size", ["phone", "desktop"])
def test_every_screen_of_her_login_is_french_and_fits(server, tmp_path, size):
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    shots = Path(os.environ.get("TCE_SHOT_DIR") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    base = server["base"]
    kind = "full" if server["full"] else "empty"
    leaks: dict[str, list[str]] = {}
    misfits: dict[str, list[str]] = {}
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(
                headless=True, args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
        except PlaywrightError as exc:  # pragma: no cover - environment dependent
            pytest.skip(f"Chromium is not installed for Playwright: {exc}")
        context = browser.new_context(viewport=SIZES[size], device_scale_factor=2, locale="fr-FR",
                                      timezone_id="Asia/Jerusalem", is_mobile=size == "phone",
                                      has_touch=size == "phone", permissions=["camera", "microphone"])
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def check(name: str, settle: int = 900):
            page.wait_for_timeout(settle)
            assert page.evaluate("document.documentElement.lang") == "fr", name
            assert page.evaluate("document.documentElement.dir") != "rtl", name
            found = page.evaluate(LEAK_JS)
            if found:
                leaks[name] = found
            bad = page.evaluate(FIT_JS)
            if bad:
                misfits[name] = bad
            (shots / f"fr-{kind}-report-{size}.json").write_text(
                json.dumps({"english": leaks, "fit": misfits}, ensure_ascii=False, indent=1), encoding="utf-8")
            page.screenshot(path=str(shots / f"fr-{kind}-{name}-{size}.png"), full_page=True)

        def visit(path: str, name: str, wait: str | None = None):
            page.goto(base + path)
            page.wait_for_selector(wait or "#view .page-head, #view .empty")
            check(name)

        visit("/today", "today", "#view .next-action")
        banner = page.locator("#view p.notice").first.text_content().strip()
        if banner != expected_capacity_line(PARK):
            leaks["today-capacity-banner"] = [banner]
        assert page.locator("#personSwitch .person-switch-label").text_content() == "Contenu de"
        if size == "phone" and page.locator("#typeFab").count():
            page.click("#typeFab")
            page.wait_for_selector("#talkSheet:not([hidden])")
            check("today-talk")
            page.click("#talkClose")
        visit("/topics", "topics")
        visit("/week", "week")
        visit("/library", "library")
        visit("/library/rules", "rules")
        visit("/settings", "settings")
        if server["full"]:
            visit(f"/topics/{server['candidate']}", "topic-room", "#view .block")
            visit(f"/scripts/{server['packet']}", "script-outline", "#view [data-wtab]")
            for tab in ("script", "openings", "posts"):
                page.click(f'[data-wtab="{tab}"]')
                page.wait_for_selector(f'[data-wtab="{tab}"][aria-pressed="true"]')
                check(f"script-{tab}")
            page.goto(base + "/library?filter=all")
            page.wait_for_selector(".publish [data-pub-copy]")
            check("library-all")
            page.goto(f"{base}/library/{server['upload']}/talk")
            page.wait_for_selector("#notesSheet:not([hidden])")
            check("notes-sheet", 2500)
            page.goto(base + "/record")
            page.wait_for_selector(".idea-card")
            check("record-queue")
            page.click(".idea-card")
            page.wait_for_selector("#hookView:not([hidden]) .hook-use")
            check("record-openings")
            page.locator("#hookView .hook-option").first.locator(".hook-use").click()
            page.wait_for_selector("#reader .reader-line")
            check("record-points")
            page.click("#scriptTab")
            page.wait_for_function("document.getElementById('reader').classList.contains('script')")
            check("record-script")
        else:
            page.goto(base + "/record")
            page.wait_for_selector("#queueTitle")
            check("record-empty", 1500)
        browser.close()
    assert leaks == {}, leaks
    assert misfits == {}, misfits
    assert not errors, errors
