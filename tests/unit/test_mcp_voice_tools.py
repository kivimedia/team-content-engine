"""The voice agent's tools, driven with a fake engine through Node.

Each scenario runs a SEQUENCE of tool calls in one Node process, because "undo
the last thing I changed" and "is the script ready yet" only mean something
across calls. The fake records every request, so the tests can check what the
tools sent (attribution included), not only what they said.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "mcp-server"

HARNESS = r"""
import { register as registerVoice, parsePart } from './tools/voice.mjs';
import { register as registerVideo } from './tools/video.mjs';
import { reply, failure, shortId, authHeaders, identityFromEnv, familyFilter } from './tools.mjs';

// Both files are the "voice" family: the call seat loads them together.
const register = (server, call, helpers) => {
  registerVoice(server, call, helpers);
  registerVideo(server, call, helpers);
};

const scenario = JSON.parse(process.argv[2]);
if (scenario.unit) {
  const out = {
    parts: (scenario.parts || []).map((p) => parsePart(p)),
    bearer: authHeaders({ key: 'k1', workspaceId: 'ws1' }),
    basic: authHeaders({ user: 'ziv', password: 'pw' }),
    envBearer: identityFromEnv({
      TCE_PRIVATE_KEY: 'k1', TCE_WORKSPACE_ID: 'ws1', TCE_BASIC_USER: 'u', TCE_BASIC_PASS: 'p',
    }),
    envBasic: identityFromEnv({ TCE_BASIC_USER: 'u', TCE_BASIC_PASS: 'p' }),
    envNone: identityFromEnv({}),
    families: familyFilter({ TCE_MCP_FAMILIES: 'voice, ideas' }),
    noFamilies: familyFilter({}),
  };
  console.log(JSON.stringify(out));
  process.exit(0);
}
const tools = {};
const descs = {};
const schemas = {};
const sent = [];
const counters = {};
register({ tool: (name, d, s, fn) => { tools[name] = fn; descs[name] = d; schemas[name] = s; } },
  async (method, path, body) => {
    const key = `${method} ${path}`;
    sent.push({ key, body: body ?? null });
    const hits = Object.keys(scenario.responses).filter((k) => key.startsWith(k));
    hits.sort((a, b) => b.length - a.length);
    if (!hits.length) return { ok: false, status: 404, data: { detail: 'no fake for ' + key } };
    const value = scenario.responses[hits[0]];
    if (Array.isArray(value)) {
      const n = counters[hits[0]] = (counters[hits[0]] ?? -1) + 1;
      return value[Math.min(n, value.length - 1)];
    }
    return value;
  },
  { reply, failure, shortId });
const texts = [];
const seen = [];
for (const step of scenario.steps) {
  const out = await tools[step.tool](step.args || {});
  texts.push(out.content[0].text);
  // What Claude Code hands the model: structuredContent alone when it is set.
  seen.push(out.structuredContent !== undefined
    ? JSON.stringify(out.structuredContent)
    : out.content.map((c) => c.text).join(' '));
}
console.log(JSON.stringify({ texts, seen, sent, descs, schemas, names: Object.keys(tools).sort() }));
"""


def run(scenario, env=None):
    if shutil.which("node") is None:  # pragma: no cover
        pytest.skip("node is not installed")
    script = ROOT / f"_voice_harness_{uuid.uuid4().hex[:8]}.mjs"
    script.write_text(HARNESS, encoding="utf-8")
    # A call id from the shell running the tests must not leak into them.
    base_env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("TCE_VOICE_CALL_ID", "KMBOT_VOICE_SESSION", "TCE_VOICE_STATE_DIR",
                     "TCE_REHEARSAL")
    }
    try:
        proc = subprocess.run(
            ["node", str(script), json.dumps(scenario)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=180,
            encoding="utf-8",
            env={**base_env, **(env or {})},
        )
    finally:
        script.unlink(missing_ok=True)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


CID = "11111111-2222-3333-4444-555555555555"
SID = CID[:8]
CS = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

TOPIC = {
    "candidate_id": CID,
    "short_id": CID[:8],
    "title": "Nobody opens the report",
    "status": "proposed",
    "decision": "this_week",
    "in_this_week": True,
    "put_away": False,
    "brief": {"version": 2, "values": {"big_idea": "Check the result.", "takeaway": "Open it."}},
    "script": {
        "packet_id": "99999999-8888-7777-6666-555555555555",
        "version": 3,
        "status": "ready",
        "opening": "Your AI said done.",
        "points": ["One.", "Two.", "Three."],
        "script_phrases": ["Your AI said done.", "Line two."],
        "hooks": [
            {"n": 1, "id": "h1", "text": "Your AI said done.", "chosen": True},
            {"n": 2, "id": "h2", "text": "Nobody checks.", "chosen": False},
        ],
    },
    "research": None,
}

FOUND = {"ok": True, "status": 200, "data": {"status": "found", "topic": TOPIC, "candidates": []}}


def change_ok(said, short="aaaaaaaa", changes=None):
    return {
        "ok": True,
        "status": 200,
        "data": {
            "change_set_id": CS,
            "short_id": short,
            "said": said,
            "changes": changes or [],
            "warnings": [],
            "version": 4,
        },
    }


def step(tool, **args):
    return {"tool": tool, "args": args}


# ------------------------------------------------------------------ plumbing


def test_the_voice_family_registers_every_tool():
    out = run({"steps": [], "responses": {}})
    assert out["names"] == sorted(
        [
            "tce_week",
            "tce_trend_action",
            "tce_trends",
            "tce_topic",
            "tce_edit",
            "tce_decide",
            "tce_put_away",
            "tce_restore_idea",
            "tce_choose_hook",
            # 9-Dec: his visual openings, up to three per video (T-28289).
            "tce_openings",
            "tce_set_openings",
            "tce_reorder_week",
            "tce_undo",
            "tce_set_length",
            "tce_write_script",
            "tce_more_hooks",
            "tce_research",
            "tce_jobs",
            "tce_new_idea",
            "tce_find_ideas",
            "tce_recordings",
            "tce_video_posts",
            "tce_publish",
            "tce_video_moment",
            "tce_video_note",
            "tce_video_notes",
            "tce_video_make",
            "tce_video_undo_version",
            # 3-Oct: what Jennifer's check found, and the rules she learned.
            "tce_video_check",
            "tce_video_rules",
            # 15-Oct: what she got and what her edit does overall (T-11694).
            "tce_video_plan",
            "tce_video_settle_hold",
        ]
    )


def test_parts_he_names_map_to_fields_and_the_vps_key_is_a_bearer():
    out = run(
        {
            "unit": True,
            "parts": [
                "point 3",
                "Line 5",
                "the opening",
                "Big idea",
                "your angle",
                "facebook post",
                "call to action",
                "the moon",
            ],
        }
    )
    fields = [p["field"] if p else None for p in out["parts"]]
    assert fields == [
        "bullets.2",
        "script_phrases.4",
        "script_phrases.0",
        "big_idea",
        "distinctive_perspective",
        "facebook_post",
        "cta",
        None,
    ]
    assert out["parts"][0]["target"] == "script" and out["parts"][3]["target"] == "brief"
    assert out["bearer"] == {"Authorization": "Bearer k1", "X-Workspace-Id": "ws1"}
    assert out["basic"]["Authorization"].startswith("Basic ")
    assert out["envBearer"]["mode"] == "bearer", "the private key wins on the VPS"
    assert out["envBasic"]["mode"] == "basic"
    assert out["envNone"]["ok"] is False
    assert out["families"] == ["voice", "ideas"] and out["noFamilies"] is None


# ------------------------------------------------------------------ reading


def test_the_week_says_the_order_the_script_states_and_what_needs_deciding():
    out = run(
        {
            "steps": [step("tce_week")],
            "responses": {
                "GET /editorial/today": {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "week": {
                            "primary": [
                                {
                                    "candidate_id": CID,
                                    "title": "First topic",
                                    "script_state": "ready",
                                    "rank": 1,
                                },
                                {
                                    "candidate_id": "22222222-0000-0000-0000-000000000000",
                                    "title": "Second topic",
                                    "script_state": "none",
                                    "rank": 2,
                                },
                            ],
                            "reserve": [],
                        },
                        "attention": {"waiting": 2, "pending_reviews": 0},
                        "next_action": {
                            "label": "Start recording",
                            "detail": "First topic is first.",
                        },
                    },
                },
                "GET /editorial/topics": {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "topics": [
                            {
                                "candidate_id": "33333333-0000-0000-0000-000000000000",
                                "title": "Undecided A",
                                "decision": None,
                            },
                            {
                                "candidate_id": "44444444-0000-0000-0000-000000000000",
                                "title": "Undecided B",
                                "decision": None,
                            },
                        ]
                    },
                },
            },
        }
    )
    text = out["texts"][0]
    assert "1. First topic - script ready (id 11111111)" in text
    assert "2. Second topic - no script yet" in text
    assert "2 ideas need a decision" in text and "- Undecided A (id 33333333)" in text
    assert "Next: Start recording." in text


def test_the_week_brings_up_a_trend_he_said_yes_to_with_tces_idea():
    """T-26074 (Ziv, 27-Nov): "The next time I talk with TCE, it tells me ... I noticed you
    wanted to do this trend, so after research, I came up with an idea about how we would
    do it." The week read carries each yes and, when ready, the idea to say and confirm."""
    week = {"ok": True, "status": 200, "data": {"week": {"primary": [], "reserve": []},
                                                "attention": {"waiting": 0, "pending_reviews": 0}}}
    trends = {"ok": True, "status": 200, "data": {"trends": [
        {"trend": "Good, better, best", "trend_id": "good-better-best", "idea_state": "ready",
         "idea": {"state": "ready", "pillar": "Coaching", "topic": "How to price a package",
                  "why": "Three prices fit three steps.", "idea": "Three ways to price a package.",
                  "steps": [{"step": "good", "label": "Good", "line": "An hourly rate."}],
                  "confirm": ["That you moved to a monthly plan"]}},
        {"trend": "Another trend", "trend_id": "another", "idea_state": "writing"},
    ]}}
    out = run({"steps": [step("tce_week")], "responses": {
        "GET /editorial/today": week, "GET /editorial/topics": {"ok": True, "status": 200, "data": {"topics": []}},
        "GET /hooks/trend-ideas": trends,
    }})
    text = out["texts"][0]
    assert "Trends he said yes to on the Trends page" in text
    assert "- Good, better, best: Three ways to price a package. Topic: How to price a package (Coaching)." in text
    assert "Steps: Good: An hourly rate." in text and "To confirm with him: That you moved to a monthly plan." in text
    assert "- Another trend: the idea is still being worked out." in text
    # a client's key is refused there: the week reads exactly as before
    out = run({"steps": [step("tce_week")], "responses": {
        "GET /editorial/today": week, "GET /editorial/topics": {"ok": True, "status": 200, "data": {"topics": []}},
    }})
    assert "Trends he said yes to" not in out["texts"][0]


# T-29568 (Ziv, 16-Dec): the workshop read came back about 80,000 characters and the call
# named one trend. Twelve trends and ten full ideas, the way the engine sends them.
TREND_NAMES = ["Good, better, best", "Things I would never do again", "What it really costs",
               "Answer a search with a demo", "What they think vs the reality", "Test a viewer's comment",
               "Follow a progress challenge", "A day in my life", "Run a blind A/B comparison",
               "Build a beat-timed montage", "React with a source on screen", "A book for every letter"]


def _trend_rows():
    return [{"trend_id": f"t{n}", "trend": name, "what": "A way to film it, said in one long line. " * 6,
             "decision": "want" if n == 0 else None, "idea_state": "ready" if n else "writing"}
            for n, name in enumerate(TREND_NAMES)]


def _trend_ideas():
    return [{"trend_id": f"t{n}", "trend": TREND_NAMES[n], "at": "2026-12-16T10:00:00+00:00", "idea": {
        "pillar": "Build", "topic": f"Topic {n} " + "x" * 150, "why": "Why it fits. " * 20,
        "idea": f"Idea {n}. " + "It goes like this. " * 30, "said": "You ranked AI agents on six qualities.",
        "from_calls": [{"id": "11111111", "moment_id": "m", "on": "2026-12-16", "where": "a talk with TCE",
                        "said": "Ranks agents"}],
        "steps": [{"step": f"s{k}", "label": f"Step {k}", "line": "Film it.", "say": "Say this. " * 30}
                  for k in range(10)],
        "confirm": ["The six qualities, in your order", "Which agent you rank best"]}}
        for n in range(1, 11)]


def test_the_call_reads_every_trend_and_tces_ideas_small():
    trends = {"ok": True, "status": 200, "data": {"supported": 12, "trends": _trend_rows(),
                                                "ideas_ready": 10, "suggestions": _trend_ideas()}}
    out = run({"steps": [step("tce_trends"), step("tce_trends", trend="t3"), step("tce_trends", trend="t0"),
                         step("tce_trends", trend="nope")],
               "responses": {"GET /hooks/trend-list": trends}})
    text, seen = out["texts"][0], out["seen"][0]
    assert text.startswith("TCE supports 12 trends. In order:")
    assert all(f"{n + 1}. {name}:" in text for n, name in enumerate(TREND_NAMES))
    assert "(he said yes, idea being written; trend ID t0)" in text and "(not decided, idea ready; trend ID t3)" in text
    assert "TCE has 10 trend ideas ready for trends he has not decided on:" in text
    assert "Builds on: You ranked AI agents on six qualities.." in text and "To confirm: The six qualities" in text
    assert "Say this." not in text  # no steps in the list: one trend in full is its own read
    assert len(seen) < 12000, len(seen)  # what the model is handed, against the 80,000 of the workshop
    one = out["texts"][1]
    assert one.startswith("Answer a search with a demo (trend ID t3). TCE's idea: Idea 3.")
    assert "- Step 0: Say this." in one and "To confirm with him, one at a time: The six qualities" in one
    assert "What it builds on: You ranked AI agents on six qualities." in one
    assert out["texts"][2] == ("Good, better, best: TCE has no idea of its own ready for it. "
                               "He said yes to it: its idea is in tce_week.")
    assert out["texts"][3].startswith("That is not one of the trends TCE supports.")
    assert [s["key"] for s in out["sent"]] == ["GET /hooks/trend-list"] * 4  # read only
    empty = run({"steps": [step("tce_trends")], "responses": {"GET /hooks/trend-list": {"ok": True, "status": 200, "data": {
        "supported": 12, "trends": _trend_rows(), "suggestions": []}}}})
    assert "No trend idea of TCE's own is ready yet; they are being written." in empty["texts"][0]


def test_the_week_always_names_every_trend_tce_supports():
    week = {"ok": True, "status": 200, "data": {"week": {"primary": [], "reserve": []},
                                                "attention": {"waiting": 0, "pending_reviews": 0}}}
    trends = {"ok": True, "status": 200, "data": {"trends": [], "supported": TREND_NAMES, "suggestions_ready": 9}}
    out = run({"steps": [step("tce_week")], "responses": {
        "GET /editorial/today": week, "GET /editorial/topics": {"ok": True, "status": 200, "data": {"topics": []}},
        "GET /hooks/trend-ideas": trends,
    }})
    text = out["texts"][0]
    assert ("TCE supports 12 trends: Good, better, best, Things I would never do again, What it really costs, "
            "Answer a search with a demo,") in text
    assert ("TCE has 9 trend ideas of its own ready for ones he has not decided on. "
            "Read every trend and those ideas with tce_trends.") in text
    assert "tce_trends, not the workshop" in out["descs"]["tce_week"]


def test_the_week_counts_the_waiting_ideas_per_pillar_for_a_lane_client():
    """3-Nov, Tim's call: "My list doesn't tell me which lane each idea is in, so I
    can't split that count by lane for you." A lane client hears the count per
    pillar and each listed idea's pillar."""

    def topic(n, lane, label):
        return {
            "candidate_id": f"{n}{n}{n}{n}{n}{n}{n}{n}-0000-0000-0000-000000000000",
            "title": f"Idea {n}",
            "decision": None,
            "lane": lane,
            "lane_label": label,
        }

    out = run(
        {
            "steps": [step("tce_week")],
            "responses": {
                "GET /editorial/today": {
                    "ok": True,
                    "status": 200,
                    "data": {"week": {"primary": [], "reserve": []}, "attention": {"waiting": 3}},
                },
                "GET /editorial/topics": {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "total": 3,
                        "topics": [
                            topic(3, "from_my_courses", "From your courses"),
                            topic(4, "smart_ideas", "Smart ideas from other shops"),
                            topic(5, "from_my_courses", "From your courses"),
                        ],
                    },
                },
            },
        }
    )
    text = out["texts"][0]
    assert "By pillar: 2 From your courses, 1 Smart ideas from other shops." in text
    assert "- Idea 3 [From your courses] (id 33333333)" in text
    assert "- Idea 4 [Smart ideas from other shops] (id 44444444)" in text
    assert "smart_ideas" in out["seen"][0]


def test_the_week_says_a_filmed_topic_is_filmed_not_script_ready():
    """28-Sep review: Today tags a topic he filmed "Filmed" and leaves it out of
    "scripts ready", but the call read it as "script ready" and dropped `filmed`
    from what the model sees, so the call counted one more script to film than
    the screen in his hand."""
    out = run(
        {
            "steps": [step("tce_week")],
            "responses": {
                "GET /editorial/today": {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "week": {
                            "primary": [
                                {
                                    "candidate_id": CID,
                                    "title": "Filmed on Sunday",
                                    "script_state": "ready",
                                    "filmed": True,
                                    "rank": 1,
                                },
                                {
                                    "candidate_id": "22222222-0000-0000-0000-000000000000",
                                    "title": "Next to film",
                                    "script_state": "ready",
                                    "filmed": False,
                                    "rank": 2,
                                },
                            ],
                            "reserve": [
                                {
                                    "candidate_id": "33333333-0000-0000-0000-000000000000",
                                    "title": "Spare, filmed too",
                                    "script_state": "none",
                                    "filmed": True,
                                },
                            ],
                        },
                        "attention": {"waiting": 0, "pending_reviews": 0, "scripts_ready": 1},
                        "next_action": {
                            "label": "Start recording",
                            "detail": "Next to film is first.",
                        },
                    },
                },
                "GET /editorial/topics": {"ok": True, "status": 200, "data": {"topics": []}},
            },
        }
    )
    text = out["texts"][0]
    assert "1. Filmed on Sunday - filmed already (id 11111111)" in text
    assert "2. Next to film - script ready (id 22222222)" in text
    assert text.count("script ready") == 1, "the same count as Today's scripts ready"
    assert "- Spare, filmed too - filmed already (id 33333333)" in text
    data = json.loads(out["seen"][0])["data"]
    assert [row["filmed"] for row in data["week"]] == [True, False]
    assert [row["filmed"] for row in data["reserve"]] == [True]


def test_a_topic_reads_its_opening_points_and_numbered_options():
    out = run(
        {
            "steps": [step("tce_topic", topic="report")],
            "responses": {"GET /editorial/voice/topic": FOUND},
        }
    )
    text = out["texts"][0]
    assert text.startswith("Nobody opens the report (id 11111111)")
    assert 'Opening: "Your AI said done."' in text
    assert "  3. Three." in text
    assert "  2. Nobody checks." in text and "(in use)" in text
    assert out["sent"][0]["key"] == "GET /editorial/voice/topic?q=report"


def test_ambiguous_words_ask_which_one():
    out = run(
        {
            "steps": [step("tce_topic", topic="follow up")],
            "responses": {
                "GET /editorial/voice/topic": {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "status": "ambiguous",
                        "topic": None,
                        "candidates": [
                            {"title": "Follow up fast", "short_id": "aaaa1111"},
                            {"title": "Follow up after", "short_id": "bbbb2222"},
                        ],
                    },
                }
            },
        }
    )
    text = out["texts"][0]
    assert "More than one topic matches" in text and "2. Follow up after (id bbbb2222)" in text


def test_a_close_but_unsure_match_is_read_back_as_a_question_with_its_id():
    out = run(
        {
            "steps": [step("tce_topic", topic="pricing fennel")],
            "responses": {
                "GET /editorial/voice/topic": {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "status": "ambiguous",
                        "topic": None,
                        "candidates": [{"title": "How I set my pricing", "short_id": "cccc3333"}],
                    },
                },
            },
        }
    )
    text = out["texts"][0]
    assert "More than one" not in text
    assert '"How I set my pricing" (id cccc3333)' in text and "Ask him if that is the one" in text


WRITES = {
    "tce_edit": {"part": "takeaway", "text": "Charge more."},
    "tce_decide": {"decision": "approve"},
    "tce_put_away": {},
    "tce_restore_idea": {},
    "tce_choose_hook": {"option": "2", "expect": "Nobody checks."},
    "tce_reorder_week": {"move": "first"},
    "tce_write_script": {"replace": True},
    "tce_more_hooks": {},
    "tce_research": {},
}

# What the verifier heard steer a write to the wrong title, and a few more.
NOT_AN_ID = ["the first one", "זה שדיברנו עליו", "הראשון", "the one about the book", "report"]


@pytest.mark.parametrize("tool", sorted(WRITES))
def test_every_write_tool_takes_an_id_and_never_words(tool):
    out = run(
        {
            "steps": [step(tool, topic=words, **WRITES[tool]) for words in NOT_AN_ID],
            "responses": {"GET /editorial/voice/topic": FOUND},
        }
    )
    assert out["sent"] == [], "words never reach a lookup, let alone a write"
    for text in out["texts"]:
        assert "tce_topic" in text and "read its title back to him" in text, text
        assert "Nothing was changed" in text
    desc = out["descs"][tool]
    assert "Find the topic with tce_topic, read its title back to him, then pass its id." in desc


def test_a_write_looks_its_topic_up_by_id_alone():
    out = run(
        {
            "steps": [
                step("tce_topic", topic="report"),
                step("tce_decide", topic=SID, decision="later"),
                step("tce_put_away", topic=f"id {SID}"),
                step("tce_write_script", topic=CID),
                step("tce_research", topic=f"({SID})"),
            ],
            "responses": {"GET /editorial/voice/topic": FOUND},
        }
    )
    finds = [s["key"] for s in out["sent"] if s["key"].startswith("GET /editorial/voice/topic")]
    assert finds[0] == "GET /editorial/voice/topic?q=report"
    assert finds[1:] == [
        f"GET /editorial/voice/topic?id={SID}",
        f"GET /editorial/voice/topic?id={SID}",
        f"GET /editorial/voice/topic?id={CID}",
        f"GET /editorial/voice/topic?id={SID}",
    ]


def test_an_id_that_names_no_topic_says_so_and_writes_nothing():
    out = run(
        {
            "steps": [step("tce_decide", topic="deadbeef", decision="approve")],
            "responses": {
                "GET /editorial/voice/topic": {
                    "ok": False,
                    "status": 404,
                    "data": {
                        "detail": {
                            "code": "unknown_topic",
                            "message": 'No topic has the id "deadbeef". Nothing was changed.',
                        }
                    },
                }
            },
        }
    )
    assert 'No topic has the id "deadbeef"' in out["texts"][0]
    assert "tce_topic" in out["texts"][0]
    assert [s["key"] for s in out["sent"]] == ["GET /editorial/voice/topic?id=deadbeef"]


def test_every_write_reply_names_the_topic_it_changed():
    out = run(
        {
            "steps": [
                step("tce_edit", topic=SID, part="point 3", text="Sharper.", expect="Three."),
                step("tce_choose_hook", topic=SID, option="2", expect="Nobody checks."),
            ],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/voice/change": change_ok(
                    ['Point 3 now says "Sharper." (it said "Three.").'],
                    changes=[{"field": "script_phrases.0", "after": "Nobody checks."}],
                ),
            },
        }
    )
    for text in out["texts"]:
        assert '"Nobody opens the report"' in text, text


def test_no_match_says_so():
    out = run(
        {
            "steps": [step("tce_topic", topic="zebra")],
            "responses": {
                "GET /editorial/voice/topic": {
                    "ok": True,
                    "status": 200,
                    "data": {"status": "none", "candidates": []},
                }
            },
        }
    )
    assert out["texts"][0].startswith('No topic matches "zebra"')


# ------------------------------------------------------------------ writing


def test_an_edit_applies_at_once_as_voice_and_names_the_change():
    out = run(
        {
            "steps": [
                step("tce_edit", topic=SID, part="point 3", text="Sharper.", expect="Three.")
            ],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/voice/change": change_ok(
                    ['Point 3 now says "Sharper." (it said "Three.").']
                ),
            },
        }
    )
    text = out["texts"][0]
    assert text.startswith('Done on "Nobody opens the report": Point 3 now says "Sharper."')
    assert "change aaaaaaaa" in text
    body = out["sent"][1]["body"]
    assert body["target"] == "script" and body["by"] == "voice"
    assert body["operations"] == [
        {"op": "set_field", "field": "bullets.2", "after": "Sharper.", "expect": "Three."}
    ]


def test_an_edit_that_lost_a_race_reads_back_the_new_text():
    out = run(
        {
            "steps": [step("tce_edit", topic=SID, part="the opening", text="New.", expect="Old.")],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/voice/change": {
                    "ok": False,
                    "status": 409,
                    "data": {
                        "detail": {
                            "code": "changed",
                            "message": (
                                "The opening line was changed since you read it. "
                                "Nothing was written."
                            ),
                            "current": "Someone else's opening.",
                        }
                    },
                },
            },
        }
    )
    text = out["texts"][0]
    assert "Nothing was written." in text
    assert 'It now says: "Someone else\'s opening."' in text


def test_an_unknown_part_lists_what_can_be_changed_and_calls_nothing():
    out = run({"steps": [step("tce_edit", topic=SID, part="the moon", text="x")], "responses": {}})
    assert "I do not know which part" in out["texts"][0]
    assert out["sent"] == []


def test_decide_approve_means_this_week_and_is_attributed():
    out = run(
        {
            "steps": [step("tce_decide", topic=SID, decision="approve")],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/topics/": {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "decision": "this_week",
                        "previous_decision": None,
                        "placed": {"slot": "primary", "rank": 2},
                    },
                },
            },
        }
    )
    assert out["texts"][0] == '"Nobody opens the report" is in this week\'s list, place 2.'
    assert out["sent"][1]["body"] == {"decision": "this_week", "by": "voice"}


def test_put_away_then_undo_brings_it_back_by_its_change_id():
    away = "cccccccc-0000-0000-0000-000000000000"
    out = run(
        {
            "steps": [step("tce_put_away", topic=SID), step("tce_undo")],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/topics/" + CID + "/decide": {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "decision": "away",
                        "previous_decision": "this_week",
                        "changed": True,
                        "change_id": away,
                    },
                },
                "POST /editorial/topics/" + CID + "/undo-decision": {
                    "ok": True,
                    "status": 200,
                    "data": {"said": '"Nobody opens the report" is back in this week\'s list.'},
                },
            },
        }
    )
    assert out["texts"][0].startswith(
        'Put away: "Nobody opens the report". It can be brought back.'
    )
    assert out["texts"][1] == 'Undone. "Nobody opens the report" is back in this week\'s list.'
    assert out["sent"][-1]["key"] == f"POST /editorial/topics/{CID}/undo-decision"
    assert out["sent"][-1]["body"] == {"change_id": away, "by": "voice"}


def test_an_idea_the_engine_withdrew_that_is_still_chosen_and_listed_is_not_already_away():
    """RP11: withdrawn, but still chosen for this week and on its list. The read says it is
    in this week, and a put-away is sent, not answered "already put away"."""
    withdrawn_listed = {
        **TOPIC,
        "status": "withdrawn",
        "put_away": True,
        "in_this_week": True,
        "decision": "this_week",
    }
    away = "cccccccc-0000-0000-0000-000000000000"
    out = run(
        {
            "steps": [step("tce_topic", topic=SID), step("tce_put_away", topic=SID)],
            "responses": {
                "GET /editorial/voice/topic": {
                    "ok": True,
                    "status": 200,
                    "data": {"status": "found", "topic": withdrawn_listed},
                },
                "POST /editorial/topics/" + CID + "/decide": {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "decision": "away",
                        "previous_decision": "this_week",
                        "changed": True,
                        "change_id": away,
                        "removed_from_week": {"slot": "primary", "rank": 2},
                    },
                },
            },
        }
    )
    assert "In this week." in out["texts"][0]
    assert "Put away." not in out["texts"][0]
    assert "already" not in out["texts"][1]
    assert out["texts"][1].startswith('Put away: "Nobody opens the report".')
    assert f"(change {away[:8]})" in out["texts"][1]
    assert out["sent"][-1]["key"] == f"POST /editorial/topics/{CID}/decide"
    assert out["sent"][-1]["body"] == {"decision": "away", "by": "voice"}


def test_restore_idea_says_where_it_went():
    out = run(
        {
            "steps": [step("tce_restore_idea", topic=SID)],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/topics/": {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "restored": True,
                        "said": '"Nobody opens the report" is back in saved for later.',
                    },
                },
            },
        }
    )
    assert out["texts"][0] == '"Nobody opens the report" is back in saved for later.'


def test_choose_hook_sends_the_option_number_and_the_opening_he_heard():
    out = run(
        {
            "steps": [step("tce_choose_hook", topic=SID, option="2", expect="Nobody checks.")],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/voice/change": change_ok(
                    ["A different opening was chosen."],
                    changes=[{"field": "script_phrases.0", "after": "Nobody checks."}],
                ),
            },
        }
    )
    assert out["texts"][0].startswith(
        'Done. The opening of "Nobody opens the report" is now option 2: "Nobody checks."'
    )
    body = out["sent"][1]["body"]
    assert body["target"] == "script" and body["operations"] == [
        {"op": "choose_hook", "after": "2", "expect": "Nobody checks."}
    ]
    assert "expect" in out["descs"]["tce_choose_hook"]


def test_an_opening_he_did_not_hear_reads_the_options_as_they_are_now():
    out = run(
        {
            "steps": [step("tce_choose_hook", topic=SID, option="2", expect="Old two.")],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/voice/change": {
                    "ok": False,
                    "status": 409,
                    "data": {
                        "detail": {
                            "code": "changed",
                            "message": "The opening options changed since you read them.",
                            "current": [{"n": 1, "text": "New one."}, {"n": 2, "text": "New two."}],
                        }
                    },
                },
            },
        }
    )
    text = out["texts"][0]
    assert "changed since you read them" in text
    assert '1. "New one."' in text and '2. "New two."' in text


def test_reorder_week_turns_words_into_a_move():
    out = run(
        {
            "steps": [step("tce_reorder_week", topic=SID, move="First")],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/voice/change": change_ok(
                    ["Nobody opens the report moved to first in the week."]
                ),
            },
        }
    )
    assert "moved to first" in out["texts"][0]
    op = out["sent"][1]["body"]["operations"][0]
    assert op == {"op": "move_topic", "after": {"action": "first", "candidate_id": CID}}


def test_a_bad_move_is_refused_without_calling_anything():
    out = run({"steps": [step("tce_reorder_week", topic=SID, move="sideways")], "responses": {}})
    assert '"sideways" is not a move' in out["texts"][0] and out["sent"] == []


# ------------------------------------------------------------------ undo


def test_undo_with_no_id_takes_back_the_last_change_of_this_call():
    out = run(
        {
            "steps": [
                step("tce_edit", topic=SID, part="takeaway", text="Open the result."),
                step("tce_undo"),
                step("tce_undo"),
            ],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/voice/change": change_ok(["The takeaway now says ..."]),
                "POST /editorial/change-sets/": {
                    "ok": True,
                    "status": 200,
                    "data": {"said": 'Undone: "Takeaway".', "already": False},
                },
            },
        }
    )
    assert out["texts"][1] == 'Undone: "Takeaway".'
    assert out["sent"][2]["key"] == f"POST /editorial/change-sets/{CS}/undo"
    assert out["sent"][2]["body"] == {"by": "voice"}
    assert out["texts"][2].startswith("Nothing has been changed in this call")


def test_undo_by_short_id_finds_a_change_from_earlier_today():
    out = run(
        {
            "steps": [step("tce_undo", change_id="aaaaaaaa")],
            "responses": {
                "GET /editorial/voice/activity": {
                    "ok": True,
                    "status": 200,
                    "data": {"items": [{"kind": "change", "id": CS, "title": "x"}]},
                },
                "POST /editorial/change-sets/": {
                    "ok": True,
                    "status": 200,
                    "data": {"said": "Undone: x."},
                },
            },
        }
    )
    assert out["texts"][0] == "Undone: x."
    assert out["sent"][-1]["key"] == f"POST /editorial/change-sets/{CS}/undo"


DECIDE = f"POST /editorial/topics/{CID}/decide"
UNDO_DECISION = f"POST /editorial/topics/{CID}/undo-decision"
CHANGE = "dddddddd-0000-0000-0000-000000000000"
LATER = "12121212-1111-0000-0000-000000000000"


def decided(decision, previous, change_id=CHANGE, *, added=False, removed=None, changed=True):
    return {
        "ok": True,
        "status": 200,
        "data": {
            "decision": decision,
            "previous_decision": previous,
            "changed": changed,
            "added_to_week": added,
            "removed_from_week": removed,
            "change_id": change_id,
            "placed": {"slot": "primary", "rank": 1} if decision == "this_week" else None,
        },
    }


def approved(previous, added=True, change_id=CHANGE):
    return decided("this_week", previous, change_id, added=added)


UNDONE = {"ok": True, "status": 200, "data": {"said": '"Nobody opens the report" is back.'}}


def test_undoing_a_decision_sends_its_own_change_id():
    out = run(
        {
            "steps": [step("tce_decide", topic=SID, decision="approve"), step("tce_undo")],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                DECIDE: approved("this_week"),
                UNDO_DECISION: {
                    "ok": True,
                    "status": 200,
                    "data": {"said": '"Nobody opens the report" is off this week\'s list again.'},
                },
            },
        }
    )
    assert f"change {CHANGE[:8]}" in out["texts"][0]
    sent = [s for s in out["sent"] if s["key"] == UNDO_DECISION]
    # The server holds what the decision did (the week included); the call sends
    # only which write it means.
    assert sent and sent[0]["body"] == {"change_id": CHANGE, "by": "voice"}
    assert not [s for s in out["sent"][2:] if s["key"] == DECIDE], "one route does both"
    assert "off this week's list" in out["texts"][1]


def test_approving_twice_then_undo_takes_back_the_approval_that_did_it():
    out = run(
        {
            "steps": [
                step("tce_decide", topic=SID, decision="approve"),
                step("tce_decide", topic=SID, decision="this_week"),
                step("tce_undo"),
                step("tce_undo"),
            ],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                DECIDE: [
                    approved("undecided"),
                    decided("this_week", "this_week", None, changed=False),
                ],
                UNDO_DECISION: UNDONE,
            },
        }
    )
    assert "already" in out["texts"][1] and "nothing" in out["texts"][1].lower()
    assert "change" not in out["texts"][1].replace("changed", "")
    undos = [s for s in out["sent"] if s["key"] == UNDO_DECISION]
    assert [u["body"]["change_id"] for u in undos] == [CHANGE], "the no-op left nothing to undo"
    assert out["texts"][3].startswith("Nothing has been changed in this call")


def test_undo_by_id_reaches_that_decision_and_not_a_later_one_on_the_same_topic():
    out = run(
        {
            "steps": [
                step("tce_decide", topic=SID, decision="approve"),
                step("tce_decide", topic=SID, decision="later"),
                step("tce_undo", change_id=CHANGE[:8]),
            ],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                DECIDE: [approved("undecided"), decided("later", "this_week", LATER)],
                UNDO_DECISION: UNDONE,
            },
        }
    )
    undos = [s for s in out["sent"] if s["key"] == UNDO_DECISION]
    assert [u["body"]["change_id"] for u in undos] == [CHANGE]


def test_undo_by_the_id_of_a_decision_from_an_earlier_call_finds_it_in_the_log():
    out = run(
        {
            "steps": [step("tce_undo", change_id=CHANGE[:8])],
            "responses": {
                "GET /editorial/voice/activity": {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "items": [
                            {
                                "kind": "decision",
                                "id": CHANGE,
                                "candidate_id": CID,
                                "title": "Nobody opens the report",
                                "decision": "this_week",
                            }
                        ]
                    },
                },
                UNDO_DECISION: UNDONE,
            },
        }
    )
    assert out["sent"][-1] == {"key": UNDO_DECISION, "body": {"change_id": CHANGE, "by": "voice"}}
    assert out["texts"][0] == 'Undone. "Nobody opens the report" is back.'


def test_a_refused_undo_lets_the_next_undo_move_on():
    out = run(
        {
            "steps": [
                step("tce_edit", topic=SID, part="takeaway", text="Open the result."),
                step("tce_decide", topic=SID, decision="approve"),
                step("tce_undo"),
                step("tce_undo"),
                step("tce_undo", change_id=CHANGE[:8]),
            ],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/voice/change": change_ok(["The takeaway now says ..."]),
                DECIDE: approved("undecided"),
                UNDO_DECISION: {
                    "ok": False,
                    "status": 409,
                    "data": {
                        "detail": {
                            "code": "changed",
                            "message": "It was decided again since. Nothing was changed.",
                        }
                    },
                },
                "POST /editorial/change-sets/": {
                    "ok": True,
                    "status": 200,
                    "data": {"said": 'Undone: "Takeaway".'},
                },
            },
        }
    )
    assert "Nothing was changed." in out["texts"][2]
    assert "next undo" in out["texts"][2]
    # The second plain undo goes to the edit before it, not the refused one again.
    assert out["texts"][3] == 'Undone: "Takeaway".'
    assert out["sent"][-2]["key"] == f"POST /editorial/change-sets/{CS}/undo"
    # The refused one is still reachable by its id.
    assert out["sent"][-1]["key"] == UNDO_DECISION


def test_undo_refused_because_it_changed_again_reads_the_current_text():
    out = run(
        {
            "steps": [step("tce_undo", change_id=CS)],
            "responses": {
                "POST /editorial/change-sets/": {
                    "ok": False,
                    "status": 409,
                    "data": {
                        "detail": {
                            "code": "changed",
                            "message": "Point 1 was changed again after that. Nothing was written.",
                            "current": "Three.",
                        }
                    },
                }
            },
        }
    )
    assert 'It now says: "Three."' in out["texts"][0]


# ------------------------------------------------------------------ jobs


def test_a_script_starts_and_jobs_announces_it_once_when_ready():
    running = {
        "ok": True,
        "status": 200,
        "data": {"job": {"state": "running", "current_activity": "Queued packet"}},
    }
    done = {"ok": True, "status": 200, "data": {"job": {"state": "done"}}}
    out = run(
        {
            "steps": [
                step("tce_write_script", topic=SID, replace=True),
                step("tce_jobs"),
                step("tce_jobs", new_only=True),
                step("tce_jobs", new_only=True),
            ],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/candidates/": {
                    "ok": True,
                    "status": 200,
                    "data": {"status": "running"},
                },
                "GET /editorial/candidates/": [running, done, done],
            },
        }
    )
    assert out["texts"][0].startswith('Started the script for "Nobody opens the report"')
    assert "is still going (Queued packet)" in out["texts"][1]
    assert out["texts"][2] == 'The script for "Nobody opens the report" is ready.'
    assert out["texts"][3] == "Nothing new has finished yet."


def test_a_script_already_being_written_is_still_tracked():
    out = run(
        {
            "steps": [step("tce_write_script", topic=SID, replace=True), step("tce_jobs")],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/candidates/": {
                    "ok": False,
                    "status": 409,
                    "data": {"detail": "packet already being written"},
                },
                "GET /editorial/candidates/": {
                    "ok": True,
                    "status": 200,
                    "data": {"job": {"state": "done"}},
                },
            },
        }
    )
    assert "already being written" in out["texts"][0]
    assert "is ready" in out["texts"][1]


def test_more_hooks_uses_the_current_script():
    out = run(
        {
            "steps": [step("tce_more_hooks", topic=SID), step("tce_jobs")],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/packets/": {
                    "ok": True,
                    "status": 202,
                    "data": {"status": "running"},
                },
                "GET /editorial/packets/": {"ok": True, "status": 200, "data": {"state": "done"}},
            },
        }
    )
    assert (
        out["sent"][1]["key"]
        == "POST /editorial/packets/99999999-8888-7777-6666-555555555555/more-hooks"
    )
    assert out["texts"][1] == 'More openings for "Nobody opens the report" are ready.'


def test_research_starts_and_its_summary_is_read_when_done():
    rid = "77777777-0000-0000-0000-000000000000"
    out = run(
        {
            "steps": [step("tce_research", topic=SID), step("tce_jobs")],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/candidates/": {
                    "ok": True,
                    "status": 202,
                    "data": {"research_id": rid, "state": "running", "already_running": False},
                },
                "GET /editorial/research/": {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "state": "done",
                        "summary": (
                            "Research on it is ready: 2 pieces of your own evidence, "
                            "and no web search."
                        ),
                    },
                },
            },
        }
    )
    assert out["texts"][0].startswith('Started research on "Nobody opens the report"')
    assert out["sent"][1]["body"] == {"by": "voice"}
    assert "2 pieces of your own evidence" in out["texts"][1]


def test_jobs_with_nothing_started_says_so():
    out = run({"steps": [step("tce_jobs")], "responses": {}})
    assert out["texts"][0] == "Nothing was started in this call."


# ------------------------------------------------------------------ what the model hears


def test_every_reply_the_model_sees_carries_the_spoken_words():
    """Claude Code gives the model structuredContent alone, so `said` must be in it."""
    out = run(
        {
            "steps": [
                step("tce_decide", topic=SID, decision="sideways"),
                step("tce_reorder_week", topic=SID, move="sideways"),
                step("tce_put_away", topic=SID),
                step("tce_more_hooks", topic=SID),
                step("tce_research", topic=SID),
                step("tce_jobs"),
            ],
            "responses": {
                "GET /editorial/voice/topic": [
                    {
                        "ok": True,
                        "status": 200,
                        # A put-away idea: away, and off this week's list.
                        "data": {
                            "status": "found",
                            "topic": {
                                **TOPIC,
                                "put_away": True,
                                "in_this_week": False,
                                "decision": "away",
                            },
                        },
                    },
                    {
                        "ok": True,
                        "status": 200,
                        "data": {"status": "found", "topic": {**TOPIC, "script": None}},
                    },
                    FOUND,
                ],
                "POST /editorial/candidates/": {
                    "ok": True,
                    "status": 202,
                    "data": {"research_id": "r1", "state": "running", "already_running": False},
                },
                "GET /editorial/research/": {
                    "ok": True,
                    "status": 200,
                    "data": {"state": "done", "summary": "No web search: no search key is set."},
                },
            },
        }
    )
    seen = [json.loads(s) for s in out["seen"]]
    assert all(s["said"] == t for s, t in zip(seen, out["texts"], strict=True))
    assert '"sideways" is not a decision' in seen[0]["said"]
    assert '"sideways" is not a move' in seen[1]["said"]
    assert "already put away" in seen[2]["said"]
    assert "has no script yet" in seen[3]["said"]
    assert "No web search: no search key is set." in seen[5]["said"]


def test_a_failed_request_tells_the_model_nothing_was_changed():
    out = run(
        {
            "steps": [step("tce_week")],
            "responses": {
                "GET /editorial/today": {
                    "ok": False,
                    "status": 0,
                    "data": {
                        "error": "could not reach TCE",
                        "hint": (
                            "The request never got there: refused. "
                            "Nothing was read and nothing was changed."
                        ),
                    },
                }
            },
        }
    )
    seen = json.loads(out["seen"][0])
    assert "could not reach TCE" in seen["said"] and "nothing was changed" in seen["said"]
    assert seen["data"] == {"ok": False, "status": 0}


# ------------------------------------------------------------------ a restart mid-call


def test_undo_after_a_restart_names_the_last_voice_change_and_asks_first():
    """A fresh process with no record must not say nothing changed, nor undo blindly."""
    out = run(
        {
            "steps": [step("tce_undo")],
            "responses": {
                "GET /editorial/voice/activity": {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "items": [
                            {
                                "kind": "change",
                                "id": "bbbbbbbb-0000-0000-0000-000000000000",
                                "short_id": "bbbbbbbb",
                                "title": "Old undo",
                                "lines": ["An undo."],
                                "is_undo": True,
                                "undone": False,
                                "can_undo": True,
                            },
                            {
                                "kind": "change",
                                "id": CS,
                                "short_id": CS[:8],
                                "title": "Nobody opens the report",
                                "lines": ['The takeaway now says "Open the result."'],
                                "is_undo": False,
                                "undone": False,
                                "can_undo": True,
                            },
                        ]
                    },
                }
            },
        }
    )
    text = out["texts"][0]
    assert "Nothing has been changed" not in text
    assert 'The takeaway now says "Open the result."' in text
    assert "Nobody opens the report" in text
    assert "aaaaaaaa" in text and "Is that the one" in text
    assert [s["key"] for s in out["sent"]] == ["GET /editorial/voice/activity?hours=1"]
    assert json.loads(out["seen"][0])["data"]["change_id"] == CS


def test_the_call_ledger_survives_a_new_process(tmp_path):
    env = {"TCE_VOICE_CALL_ID": "call/one", "TCE_VOICE_STATE_DIR": str(tmp_path)}
    responses = {
        "GET /editorial/voice/topic": FOUND,
        "POST /editorial/voice/change": change_ok(["The takeaway now says ..."]),
        "POST /editorial/candidates/": {"ok": True, "status": 200, "data": {"status": "running"}},
        "GET /editorial/candidates/": {
            "ok": True,
            "status": 200,
            "data": {"job": {"state": "done"}},
        },
        "POST /editorial/change-sets/": {"ok": True, "status": 200, "data": {"said": "Undone."}},
    }
    first = run(
        {
            "steps": [
                step("tce_edit", topic=SID, part="takeaway", text="Open the result."),
                step("tce_write_script", topic=SID, replace=True),
            ],
            "responses": responses,
        },
        env=env,
    )
    assert first["texts"][0].startswith('Done on "Nobody opens the report"')
    second = run(
        {"steps": [step("tce_jobs", new_only=True), step("tce_undo")], "responses": responses},
        env=env,
    )
    assert second["texts"][0] == 'The script for "Nobody opens the report" is ready.'
    assert second["texts"][1] == "Undone."
    assert second["sent"][-1]["key"] == f"POST /editorial/change-sets/{CS}/undo"
    # Another call's id starts with an empty ledger of its own.
    other = run(
        {"steps": [step("tce_jobs")], "responses": responses},
        env={**env, "TCE_VOICE_CALL_ID": "call-two"},
    )
    assert other["texts"][0] == "Nothing was started in this call."


# ------------------------------------------------------------------ the last place


WEEK4 = {
    "ok": True,
    "status": 200,
    "data": {
        "week": {
            "primary": [
                {"candidate_id": "a0000000-0000-0000-0000-000000000000", "title": "A", "rank": 1},
                {"candidate_id": CID, "title": "Nobody opens the report", "rank": 2},
                {"candidate_id": "c0000000-0000-0000-0000-000000000000", "title": "C", "rank": 3},
                {"candidate_id": "d0000000-0000-0000-0000-000000000000", "title": "D", "rank": 4},
            ],
            "reserve": [],
        }
    },
}


def test_move_to_last_names_the_real_last_place_not_99():
    out = run(
        {
            "steps": [
                step("tce_reorder_week", topic=SID, move="last"),
                step("tce_reorder_week", topic=SID, move="7"),
            ],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "GET /editorial/today": WEEK4,
                "POST /editorial/voice/change": change_ok(
                    ["Nobody opens the report moved to place 4 in the week."]
                ),
            },
        }
    )
    moves = [s["body"]["operations"][0]["after"] for s in out["sent"] if s["body"]]
    assert moves == [
        {"action": "rank", "rank": 4, "candidate_id": CID},
        {"action": "rank", "rank": 4, "candidate_id": CID},
    ]
    assert "99" not in out["texts"][0]
    assert "last place in the week (place 4)" in out["texts"][0]
    assert "place 4" in out["texts"][1] and "7" not in out["texts"][1]


# ------------------------------------------------------------------ stuck jobs


def test_an_interrupted_script_says_ask_again_not_still_going():
    out = run(
        {
            "steps": [
                step("tce_write_script", topic=SID, replace=True),
                step("tce_jobs", new_only=True),
                step("tce_jobs"),
            ],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/candidates/": {"ok": True, "status": 200, "data": {}},
                "GET /editorial/candidates/": {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "job": {
                            "state": "interrupted",
                            "current_activity": (
                                "Packet written but never saved (the request ended first)."
                            ),
                        }
                    },
                },
            },
        }
    )
    assert "stopped before it was saved" in out["texts"][1]
    assert "still going" not in out["texts"][1]
    assert "stopped before it was saved" in out["texts"][2]


def test_more_openings_lost_to_a_restart_say_ask_again():
    out = run(
        {
            "steps": [step("tce_more_hooks", topic=SID), step("tce_jobs", new_only=True)],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/packets/": {"ok": True, "status": 202, "data": {}},
                "GET /editorial/packets/": {
                    "ok": True,
                    "status": 200,
                    "data": {"state": "idle", "current_activity": "Nothing asked for yet"},
                },
            },
        }
    )
    assert "stopped when the server restarted" in out["texts"][1]
    assert "still being written" not in out["texts"][1]


# ------------------------------------------------------------------ a rewrite replaces


def test_write_script_tells_the_brain_a_rewrite_replaces_the_current_script():
    out = run({"steps": [], "responses": {}})
    desc = out["descs"]["tce_write_script"]
    assert "replaces the current script" in desc
    assert "replace" in out["descs"]["tce_write_script"] and "yes" in desc


PACKET = f"POST /editorial/candidates/{CID}/packet"
RESTORE = f"POST /editorial/candidates/{CID}/script/restore"
UNDO_REWRITE = f"POST /editorial/candidates/{CID}/script/undo-rewrite"
RW = "eeeeeeee-1111-2222-3333-444444444444"
REWRITE_STARTED = {
    "ok": True,
    "status": 200,
    "data": {"status": "running", "replaces_version": 3, "rewrite_id": RW},
}


def test_a_script_over_an_existing_one_is_read_back_and_nothing_starts():
    out = run(
        {
            "steps": [step("tce_write_script", topic=SID)],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                PACKET: {"ok": True, "status": 200, "data": {"status": "running"}},
            },
        }
    )
    text = out["texts"][0]
    assert '"Nobody opens the report" already has a script (version 3, ready)' in text
    assert "replace" in text
    assert not [s for s in out["sent"] if s["key"] == PACKET], "nothing may start before a yes"
    assert json.loads(out["seen"][0])["data"]["code"] == "has_script"


def test_a_script_the_server_says_exists_is_read_back_too():
    # He read the topic before the first script was saved: the tool thinks there is
    # none, the server knows better and refuses.
    fresh = json.loads(json.dumps(FOUND))
    fresh["data"]["topic"]["script"] = None
    out = run(
        {
            "steps": [step("tce_write_script", topic=SID)],
            "responses": {
                "GET /editorial/voice/topic": fresh,
                PACKET: {
                    "ok": False,
                    "status": 409,
                    "data": {
                        "detail": {
                            "code": "has_script",
                            "message": "It already has a script.",
                            "version": 1,
                            "status": "ready",
                        }
                    },
                },
            },
        }
    )
    sent = [s for s in out["sent"] if s["key"] == PACKET]
    assert sent[0]["body"] == {"replace": False, "by": "voice"}
    assert "already has a script (version 1, ready)" in out["texts"][0]
    assert "replace" in out["texts"][0]
    assert "Started" not in out["texts"][0]


def test_a_rewrite_he_agreed_to_names_what_it_replaces_and_undo_puts_it_back():
    out = run(
        {
            "steps": [
                step("tce_write_script", topic=SID, replace=True),
                step("tce_undo"),
            ],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                PACKET: REWRITE_STARTED,
                UNDO_REWRITE: {
                    "ok": True,
                    "status": 200,
                    "data": {"said": 'The script of "Nobody opens the report" is back.'},
                },
            },
        }
    )
    started = [s for s in out["sent"] if s["key"] == PACKET]
    assert started[0]["body"] == {"replace": True, "by": "voice"}
    assert "replaces version 3" in out["texts"][0] and f"change {RW[:8]}" in out["texts"][0]
    undone = [s for s in out["sent"] if s["key"] == UNDO_REWRITE]
    # With the version the call was told it replaces, so the server can say
    # whether that is still what a missing record means.
    assert undone and undone[0]["body"] == {"rewrite_id": RW, "replaced_version": 3, "by": "voice"}
    assert out["texts"][1] == 'The script of "Nobody opens the report" is back.'


def test_a_rewrite_is_undone_by_its_id_and_the_next_undo_goes_further_back():
    out = run(
        {
            "steps": [
                step("tce_edit", topic=SID, part="takeaway", text="Open the result."),
                step("tce_write_script", topic=SID, replace=True),
                step("tce_undo", change_id=RW[:8]),
                step("tce_undo"),
            ],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/voice/change": change_ok(["The takeaway now says ..."]),
                PACKET: REWRITE_STARTED,
                UNDO_REWRITE: {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "said": "The earlier script is back.",
                        "change_set_id": "ffffffff-0000-0000-0000-000000000000",
                    },
                },
                "POST /editorial/change-sets/": {
                    "ok": True,
                    "status": 200,
                    "data": {"said": 'Undone: "Takeaway".'},
                },
            },
        }
    )
    assert out["texts"][2] == "The earlier script is back."
    assert [s["key"] for s in out["sent"] if s["key"] == UNDO_REWRITE] == [UNDO_REWRITE]
    # The second undo steps back to the edit; it does not take back the undo and
    # bring the new script back.
    assert out["sent"][-1]["key"] == f"POST /editorial/change-sets/{CS}/undo"
    assert out["texts"][3] == 'Undone: "Takeaway".'


def test_undoing_a_rewrite_that_is_still_being_written_says_so_and_stays_next():
    out = run(
        {
            "steps": [
                step("tce_write_script", topic=SID, replace=True),
                step("tce_undo"),
                step("tce_undo"),
            ],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                PACKET: REWRITE_STARTED,
                UNDO_REWRITE: {
                    "ok": False,
                    "status": 409,
                    "data": {
                        "detail": {
                            "code": "still_writing",
                            "message": "The new script is still being written.",
                        }
                    },
                },
            },
        }
    )
    assert "still being written" in out["texts"][1]
    assert json.loads(out["seen"][1])["data"]["ok"] is False
    # "Not yet" is not "never": the rewrite is still the next thing undo takes.
    assert [s["key"] for s in out["sent"] if s["key"] == UNDO_REWRITE] == [UNDO_REWRITE] * 2


def test_a_rewrite_the_script_moved_on_from_offers_the_version_and_puts_it_back():
    out = run(
        {
            "steps": [
                step("tce_write_script", topic=SID, replace=True),
                step("tce_undo"),
                step("tce_undo", change_id=RW[:8], restore_version=4),
                step("tce_undo"),
            ],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                PACKET: REWRITE_STARTED,
                UNDO_REWRITE: {
                    "ok": False,
                    "status": 409,
                    "data": {
                        "detail": {
                            "code": "replaced_since",
                            "message": (
                                'The script of "Nobody opens the report" is now version 5. '
                                "Nothing was undone."
                            ),
                            "current_version": 5,
                            "previous_version": 4,
                            "asked_version": 3,
                        }
                    },
                },
                RESTORE: {
                    "ok": True,
                    "status": 200,
                    "data": {
                        "restored": True,
                        "change_set_id": CS,
                        "short_id": CS[:8],
                        "said": 'Script version 4 of "Nobody opens the report" is back.',
                    },
                },
                "POST /editorial/change-sets/": {
                    "ok": True,
                    "status": 200,
                    "data": {"said": "Undone: the put-back."},
                },
            },
        }
    )
    assert "now version 5" in out["texts"][1]
    assert "restore_version 4" in out["texts"][1] and RW[:8] in out["texts"][1]
    restores = [s for s in out["sent"] if s["key"] == RESTORE]
    assert restores and restores[0]["body"] == {"version": 4, "by": "voice"}
    assert out["texts"][2] == 'Script version 4 of "Nobody opens the report" is back.'
    # Putting it back is a change of this call like any other: undo takes it back.
    assert out["sent"][-1]["key"] == f"POST /editorial/change-sets/{CS}/undo"


def test_more_openings_while_a_script_is_written_are_refused_in_words():
    out = run(
        {
            "steps": [step("tce_more_hooks", topic=SID), step("tce_jobs")],
            "responses": {
                "GET /editorial/voice/topic": FOUND,
                "POST /editorial/packets/": {
                    "ok": False,
                    "status": 409,
                    "data": {
                        "detail": {
                            "code": "still_writing",
                            "message": (
                                'A new script for "Nobody opens the report" is being written. '
                                "Nothing was asked for."
                            ),
                        }
                    },
                },
            },
        }
    )
    assert "is being written" in out["texts"][0] and "Nothing was asked for" in out["texts"][0]
    assert out["texts"][1] == "Nothing was started in this call.", "a refusal is not a job"


# ------------------------------------------------------------------ the real API behind it

BRIDGE = r"""
import { createInterface } from 'node:readline';
import { register as registerVoice } from './tools/voice.mjs';
import { register as registerVideo } from './tools/video.mjs';
import { reply, failure, shortId } from './tools.mjs';

const register = (server, call, helpers) => {
  registerVoice(server, call, helpers);
  registerVideo(server, call, helpers);
};

const rl = createInterface({ input: process.stdin });
const lines = [];
let waiter = null;
rl.on('line', (l) => {
  if (waiter) { const w = waiter; waiter = null; w(l); } else lines.push(l);
});
const next = () => (lines.length
  ? Promise.resolve(lines.shift())
  : new Promise((r) => { waiter = r; }));
const send = (o) => process.stdout.write(`${JSON.stringify(o)}\n`);
const tools = {};
register(
  { tool: (name, d, s, fn) => { tools[name] = fn; } },
  async (method, path, body) => {
    send({ type: 'req', method, path, body: body ?? null });
    return JSON.parse(await next());
  },
  { reply, failure, shortId },
);
send({ type: 'ready' });
for (;;) {
  const cmd = JSON.parse(await next());
  if (cmd.type === 'quit') break;
  const out = await tools[cmd.tool](cmd.args || {});
  send({ type: 'result', text: out.content[0].text, data: out.structuredContent ?? null });
}
process.exit(0);
"""


class Live:
    """The real voice tools in Node, every request answered by the real API."""

    def __init__(self, http, proc):
        self.http = http
        self.proc = proc

    async def tool(self, name, **args):
        self.proc.stdin.write(
            (json.dumps({"type": "step", "tool": name, "args": args}) + "\n").encode()
        )
        await self.proc.stdin.drain()
        while True:
            line = await asyncio.wait_for(self.proc.stdout.readline(), 60)
            if not line:
                raise RuntimeError((await self.proc.stderr.read()).decode(errors="replace"))
            msg = json.loads(line)
            if msg["type"] == "result":
                return msg["text"], (msg["data"] or {}).get("data") or {}
            r = await self.http.request(msg["method"], "/api/v1" + msg["path"], json=msg["body"])
            try:
                data = r.json() if r.content else {}
            except ValueError:
                data = {"error": "not json", "body": r.text[:400]}
            answer = {"ok": r.is_success, "status": r.status_code, "data": data}
            self.proc.stdin.write((json.dumps(answer) + "\n").encode())
            await self.proc.stdin.drain()


@pytest.fixture
async def live(editorial_sessionmaker, monkeypatch):
    if shutil.which("node") is None:  # pragma: no cover
        pytest.skip("node is not installed")
    import httpx
    from fastapi import FastAPI
    from pydantic import SecretStr

    from tce.api.routers import editorial as editorial_router
    from tce.api.routers import editorial_voice as voice_router
    from tce.api.routers import editorial_workspace as workspace_router
    from tce.editorial import voice_agent
    from tce.settings import settings

    key = "synthetic-test-key"
    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "private_access_key", SecretStr(key))
    monkeypatch.setattr(settings, "editor_default_workspace_id", "")
    monkeypatch.setattr(voice_agent, "make_searcher", lambda: None)
    app = FastAPI()
    app.include_router(workspace_router.router, prefix="/api/v1")
    app.include_router(voice_router.router, prefix="/api/v1")
    app.dependency_overrides[editorial_router.get_editorial_sessionmaker] = lambda: (
        editorial_sessionmaker
    )
    script = ROOT / f"_voice_bridge_{uuid.uuid4().hex[:8]}.mjs"
    script.write_text(BRIDGE, encoding="utf-8")
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("TCE_VOICE_CALL_ID", "KMBOT_VOICE_SESSION", "TCE_VOICE_STATE_DIR",
                     "TCE_REHEARSAL")
    }
    proc = await asyncio.create_subprocess_exec(
        "node",
        str(script),
        cwd=str(ROOT),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
        limit=2**24,
    )
    try:
        ready = json.loads(await asyncio.wait_for(proc.stdout.readline(), 60))
        assert ready["type"] == "ready", ready
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {key}", "X-Workspace-Id": str(ws)},
        ) as http:
            world = Live(http, proc)
            world.ws = ws
            world.sm = editorial_sessionmaker
            yield world
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        script.unlink(missing_ok=True)


async def live_topic(world, title):
    from tests.unit.test_editorial_voice_agent import add_candidate

    return str(await add_candidate(world.sm, world.ws, title))


async def live_week(world):
    body = (await world.http.get("/api/v1/editorial/weeks/current/lineup")).json()
    return [row["candidate_id"] for row in body["primary"] + body["reserve"]]


async def live_decision(world, cid):
    from sqlalchemy import select

    from tce.models.editorial_workspace import TopicDecision

    async with world.sm() as s:
        row = (
            await s.execute(
                select(TopicDecision).where(TopicDecision.candidate_id == uuid.UUID(cid))
            )
        ).scalar_one_or_none()
    return row.decision if row is not None else None


async def test_live_approving_twice_then_one_undo_takes_it_out_of_the_week(live):
    cid = await live_topic(live, "Invoices nobody opens")
    await live.tool("tce_decide", topic=cid[:8], decision="approve")
    again, _ = await live.tool("tce_decide", topic=cid[:8], decision="approve")
    assert "already" in again
    undone, _ = await live.tool("tce_undo")
    assert cid not in await live_week(live), undone
    assert await live_decision(live, cid) is None
    assert "Invoices nobody opens" in undone


async def test_live_undo_by_the_approvals_id_reaches_the_approval(live):
    cid = await live_topic(live, "Invoices nobody opens")
    _, approve = await live.tool("tce_decide", topic=cid[:8], decision="approve")
    await live.tool("tce_decide", topic=cid[:8], decision="later")

    # The approval by its id while the later stands: refused, nothing goes INTO the week.
    early, _ = await live.tool("tce_undo", change_id=approve["change_id"][:8])
    assert "Nothing was changed" in early
    assert cid not in await live_week(live) and await live_decision(live, cid) == "later"

    await live.tool("tce_undo")  # the later: back in the week
    assert cid in await live_week(live) and await live_decision(live, cid) == "this_week"
    back, _ = await live.tool("tce_undo", change_id=approve["change_id"][:8])
    assert cid not in await live_week(live), back
    assert await live_decision(live, cid) is None


async def test_live_a_voice_approval_he_changed_himself_is_not_undone(live):
    cid = await live_topic(live, "Invoices nobody opens")
    await live.tool("tce_decide", topic=cid[:8], decision="approve")
    for decision in ("later", "this_week"):  # on his phone
        r = await live.http.post(
            f"/api/v1/editorial/topics/{cid}/decide", json={"decision": decision, "by": "ziv"}
        )
        assert r.status_code == 200, r.text
    said, _ = await live.tool("tce_undo")
    assert "himself" in said
    assert cid in await live_week(live) and await live_decision(live, cid) == "this_week"


async def test_live_undo_after_the_week_rolled_over_takes_it_off_the_week_it_was_added_to(
    live, monkeypatch
):
    from datetime import timedelta

    from tce.editorial import common as common_service
    from tce.editorial import lineup as lineup_service

    cid = await live_topic(live, "Invoices nobody opens")
    first = common_service.current_week_start()
    monkeypatch.setattr(lineup_service, "current_week_start", lambda today=None: first)
    await live.tool("tce_decide", topic=cid[:8], decision="approve")
    assert cid in await live_week(live)
    monkeypatch.setattr(
        lineup_service, "current_week_start", lambda today=None: first + timedelta(days=7)
    )
    said, _ = await live.tool("tce_undo")
    monkeypatch.setattr(lineup_service, "current_week_start", lambda today=None: first)
    assert cid not in await live_week(live), said
    assert "week of" in said


async def live_superseded(world, title):
    """An undecided idea the weekly selection run replaced: withdrawn, no 'away'."""
    from tests.unit.test_editorial_voice_agent import add_candidate

    return str(
        await add_candidate(
            world.sm,
            world.ws,
            title,
            status="withdrawn",
            editor_notes="superseded by selection run 1234",
        )
    )


async def live_status(world, cid):
    from tce.models.editorial import TopicCandidate

    async with world.sm() as s:
        return (await s.get(TopicCandidate, uuid.UUID(cid))).status


async def live_set_status(world, cid, status):
    """What the engine does on its own (a selection re-run, a stale news idea, Archive)."""
    from tce.models.editorial import TopicCandidate

    async with world.sm() as s:
        (await s.get(TopicCandidate, uuid.UUID(cid))).status = status
        await s.commit()


async def test_live_restoring_a_superseded_idea_is_undone_by_its_id(live):
    cid = await live_superseded(live, "Invoices nobody opens")
    said, data = await live.tool("tce_restore_idea", topic=cid[:8])
    assert data.get("change_id"), said
    assert f"(change {data['change_id'][:8]})" in said
    assert await live_status(live, cid) == "proposed"

    undone, _ = await live.tool("tce_undo", change_id=data["change_id"][:8])
    assert await live_status(live, cid) == "withdrawn", undone
    assert "Invoices nobody opens" in undone and "put away again" in undone


async def test_live_restoring_a_superseded_idea_then_plain_undo_withdraws_it(live):
    cid = await live_superseded(live, "Invoices nobody opens")
    await live.tool("tce_restore_idea", topic=cid[:8])
    assert await live_status(live, cid) == "proposed"

    undone, _ = await live.tool("tce_undo")
    assert "Nothing has been changed" not in undone
    assert await live_status(live, cid) == "withdrawn", undone
    assert "put away again" in undone


async def test_live_plain_undo_after_a_restore_takes_back_the_restore_not_an_earlier_approval(
    live,
):
    approved = await live_topic(live, "Receptionist at night")
    await live.tool("tce_decide", topic=approved[:8], decision="approve")
    assert approved in await live_week(live)
    cid = await live_superseded(live, "Invoices nobody opens")
    await live.tool("tce_restore_idea", topic=cid[:8])

    undone, _ = await live.tool("tce_undo")
    assert await live_status(live, cid) == "withdrawn", undone
    assert "Invoices nobody opens" in undone
    assert approved in await live_week(live), "the approval stands"
    assert await live_decision(live, approved) == "this_week"


async def test_live_later_approve_undo_undo_keeps_the_place_in_the_week(live):
    ids = [
        await live_topic(live, title)
        for title in ("Receptionist at night", "Invoices nobody opens", "Funnel leaks")
    ]
    for cid in ids:
        await live.tool("tce_decide", topic=cid[:8], decision="approve")
    assert await live_week(live) == ids
    await live.tool("tce_decide", topic=ids[1][:8], decision="later")
    await live.tool("tce_decide", topic=ids[1][:8], decision="approve")
    await live.tool("tce_undo")
    assert await live_week(live) == [ids[0], ids[2]]
    said, _ = await live.tool("tce_undo")
    assert await live_week(live) == ids, said
    assert "place 2" in said


async def live_stale_later(world, title):
    """Saved for later on his phone, then withdrawn by a re-run of the week's selection."""
    from tce.models.editorial import TopicCandidate

    cid = await live_topic(world, title)
    r = await world.http.post(
        f"/api/v1/editorial/topics/{cid}/decide", json={"decision": "later", "by": "ziv"}
    )
    assert r.status_code == 200, r.text
    async with world.sm() as s:
        (await s.get(TopicCandidate, uuid.UUID(cid))).status = "withdrawn"
        await s.commit()
    return cid


async def test_live_later_on_a_stale_later_idea_says_it_came_back_and_plain_undo_takes_that_back(
    live,
):
    """D1: an earlier approval in the call stands; the plain undo takes back the D1 change."""
    approved = await live_topic(live, "Receptionist at night")
    await live.tool("tce_decide", topic=approved[:8], decision="approve")
    assert approved in await live_week(live)
    cid = await live_stale_later(live, "Invoices nobody opens")

    said, data = await live.tool("tce_decide", topic=cid[:8], decision="later")
    assert data.get("change_id"), said
    assert "Nothing was changed" not in said
    assert "back" in said and "saved for later" in said
    assert f"(change {data['change_id'][:8]})" in said
    assert await live_status(live, cid) == "proposed"

    undone, _ = await live.tool("tce_undo")
    assert await live_status(live, cid) == "withdrawn", undone
    assert await live_decision(live, cid) == "later"
    assert "Invoices nobody opens" in undone
    assert approved in await live_week(live), "the approval stands"
    assert await live_decision(live, approved) == "this_week"


async def test_live_discuss_on_a_stale_later_idea_then_plain_undo_is_later_and_withdrawn(live):
    """D5."""
    cid = await live_stale_later(live, "Invoices nobody opens")
    said, data = await live.tool("tce_decide", topic=cid[:8], decision="discuss")
    assert data.get("change_id"), said
    assert await live_status(live, cid) == "proposed"

    undone, _ = await live.tool("tce_undo")
    assert await live_status(live, cid) == "withdrawn", undone
    assert await live_decision(live, cid) == "later"


async def test_live_approve_on_a_superseded_idea_then_plain_undo_withdraws_it(live):
    """D3 (and D2 with later) through the real voice call."""
    for decision in ("approve", "later"):
        cid = await live_superseded(live, f"Invoices nobody opens {decision}")
        said, data = await live.tool("tce_decide", topic=cid[:8], decision=decision)
        assert data.get("change_id"), said
        assert await live_status(live, cid) == "proposed"

        undone, _ = await live.tool("tce_undo")
        assert await live_status(live, cid) == "withdrawn", undone
        assert await live_decision(live, cid) is None
        assert cid not in await live_week(live)


async def test_live_away_on_a_superseded_idea_is_already_put_away(live):
    """D4: nothing written, so the plain undo after it has nothing of this idea to undo."""
    approved = await live_topic(live, "Receptionist at night")
    await live.tool("tce_decide", topic=approved[:8], decision="approve")
    cid = await live_superseded(live, "Invoices nobody opens")

    said, data = await live.tool("tce_decide", topic=cid[:8], decision="away")
    assert "already put away" in said
    assert not data.get("change_id")
    assert await live_status(live, cid) == "withdrawn"
    assert await live_decision(live, cid) is None

    undone, _ = await live.tool("tce_undo")
    assert await live_status(live, cid) == "withdrawn", undone
    assert approved not in await live_week(live), "the plain undo reached the approval"


@pytest.mark.parametrize(
    ("tool", "extra"), [("tce_put_away", {}), ("tce_decide", {"decision": "away"})]
)
async def test_live_away_on_a_withdrawn_idea_still_in_the_week_then_undo_puts_it_back(
    live, tool, extra
):
    """RP11 through the real voice call: chosen for this week at place 2, withdrawn by the
    engine (it stays on the list), then put away by voice. It comes off the list with a
    change id, and the plain undo puts it back at place 2, withdrawn and chosen as before."""
    ids = [
        await live_topic(live, title)
        for title in ("Receptionist at night", "Invoices nobody opens", "Funnel leaks")
    ]
    for chosen in ids:  # on his phone
        r = await live.http.post(
            f"/api/v1/editorial/topics/{chosen}/decide",
            json={"decision": "this_week", "by": "ziv"},
        )
        assert r.status_code == 200, r.text
    cid = ids[1]
    await live_set_status(live, cid, "withdrawn")
    assert await live_week(live) == ids, "withdrawn, and still on this week's list"

    read, _ = await live.tool("tce_topic", topic=cid[:8])
    assert "In this week." in read and "Put away." not in read

    said, data = await live.tool(tool, topic=cid[:8], **extra)
    assert data.get("change_id"), said
    assert "already" not in said
    assert f"(change {data['change_id'][:8]})" in said
    assert await live_week(live) == [ids[0], ids[2]]
    assert await live_status(live, cid) == "withdrawn"
    assert await live_decision(live, cid) == "away"

    undone, _ = await live.tool("tce_undo")
    assert await live_week(live) == ids, undone
    assert await live_status(live, cid) == "withdrawn"
    assert await live_decision(live, cid) == "this_week"
    assert "place 2" in undone
    assert "brought back" not in undone


async def test_live_words_find_candidates_to_read_back_and_only_an_id_writes(live):
    first = await live_topic(live, "Your first client is the hardest")
    talked = await live_topic(live, "מה שדיברנו עליו בפגישה")
    for words in ("the first one", "זה שדיברנו עליו", "הראשון"):
        said, _ = await live.tool("tce_decide", topic=words, decision="approve")
        assert "tce_topic" in said and "Nothing was changed" in said
        read, data = await live.tool("tce_topic", topic=words)
        assert data.get("status") in ("none", "ambiguous"), (words, read)
    assert await live_decision(live, first) is None and await live_decision(live, talked) is None

    read, data = await live.tool("tce_topic", topic="first client")
    assert data["candidate_id"] == first and f"(id {first[:8]})" in read
    said, _ = await live.tool("tce_decide", topic=first[:8], decision="approve")
    assert '"Your first client is the hardest"' in said
    assert await live_decision(live, first) == "this_week"


def test_a_failed_request_that_is_not_json_says_what_came_back():
    out = run(
        {
            "steps": [step("tce_week")],
            "responses": {
                "GET /editorial/today": {
                    "ok": False,
                    "status": 502,
                    "data": {
                        "error": "TCE did not answer with JSON",
                        "body": "<html><head><title>502 Bad Gateway</title></head>"
                        "<body><h1>502 Bad Gateway</h1><p>nginx</p></body></html>",
                    },
                }
            },
        }
    )
    text = out["texts"][0]
    assert "did not answer with JSON" in text
    assert "502 Bad Gateway" in text and "<" not in text


# ------------------------------------------------------------------ new ideas

RUN = "12121212-3434-5656-7878-909090909090"


def test_a_new_idea_is_read_back_first_and_nothing_is_saved():
    out = run({
        "steps": [step("tce_new_idea", said="a video about selling outcomes not hours",
                       idea="Coaches should price the outcome, not the hours")],
        "responses": {},
    })
    assert out["sent"] == []
    assert out["texts"][0].startswith('Read this back to him and ask if it is right: "Coaches should price')  # noqa: E501
    assert "Nothing is saved until" in out["texts"][0]


def test_a_confirmed_idea_is_saved_through_the_gates_and_its_script_is_followed():
    out = run({
        "steps": [
            step("tce_new_idea", said="a video about selling outcomes not hours",
                 idea="Coaches should price the outcome, not the hours", confirmed=True),
            step("tce_jobs"),
            step("tce_jobs"),
        ],
        "responses": {
            "POST /editorial/spoken-idea": {"ok": True, "status": 202, "data": {"run_id": RUN}},
            f"GET /editorial/idea-runs/{RUN}": {"ok": True, "status": 200, "data": {
                "state": "done", "said": 'is saved as "Price the outcome"; its script is being written now',  # noqa: E501
                "result": {"saved": True, "candidate_id": CID, "title": "Price the outcome",
                           "script_started": True},
            }},
            f"GET /editorial/candidates/{CID}/packet-status": [
                {"ok": True, "status": 200, "data": {"job": {"state": "running", "current_activity": "Writing"}}},  # noqa: E501
                {"ok": True, "status": 200, "data": {"job": {"state": "done", "result": {}}}},
            ],
        },
    })
    post = [s for s in out["sent"] if s["key"] == "POST /editorial/spoken-idea"][0]["body"]
    assert post["said"] == "a video about selling outcomes not hours"
    assert post["write_script"] is True and post["by"] == "voice"
    assert out["texts"][0].startswith('Checking "Coaches should price the outcome, not the hours"')
    assert 'Your idea for "Coaches should price the outcome, not the hours" is saved as "Price the outcome"' in out["texts"][1]  # noqa: E501
    assert 'The script for "Price the outcome" is still going' in out["texts"][1]
    assert 'The script for "Price the outcome" is ready.' in out["texts"][2]


def test_a_refused_idea_says_which_check_it_failed():
    out = run({
        "steps": [
            step("tce_new_idea", said="funding news", idea="Funding news", confirmed=True),
            step("tce_jobs"),
        ],
        "responses": {
            "POST /editorial/spoken-idea": {"ok": True, "status": 202, "data": {"run_id": RUN}},
            f"GET /editorial/idea-runs/{RUN}": {"ok": True, "status": 200, "data": {
                "state": "done",
                "said": "was not saved. It did not pass the owner relevance check: not for coaches",
                "result": {"saved": False},
            }},
        },
    })
    assert "did not pass the owner relevance check" in out["texts"][1]
    assert not any("packet-status" in s["key"] for s in out["sent"])


def test_find_ideas_starts_research_and_reports_what_it_found():
    out = run({
        "steps": [step("tce_find_ideas", topic="pricing for coaches"), step("tce_find_ideas"),
                  step("tce_jobs")],
        "responses": {
            "POST /editorial/idea-research": {"ok": True, "status": 202, "data": {"run_id": RUN}},
            f"GET /editorial/idea-runs/{RUN}": {"ok": True, "status": 200, "data": {
                "state": "done", "said": 'looked at 6 pages: New on your list: "X".', "result": {},
            }},
        },
    })
    bodies = [s["body"] for s in out["sent"] if s["key"] == "POST /editorial/idea-research"]
    assert bodies == [
        {"topic": "pricing for coaches", "by": "voice", "count": 3, "type": "any", "days": 21},
        {"topic": None, "by": "voice", "count": 3, "type": "any", "days": 21},
    ]
    assert 'about "pricing for coaches"' in out["texts"][0]
    assert "what you have been working on lately" in out["texts"][1]
    assert 'Looking for ideas for "pricing for coaches" looked at 6 pages' in out["texts"][2]


def test_find_ideas_build_window_reaches_300_days_and_says_when_it_cuts():
    """T-27536: "last three months of commits" was sent as 60 days and said back as
    60. Ziv, 5-Dec: "I need it to be 180 days." Past 180 the call says so."""
    out = run({
        "steps": [step("tce_find_ideas", type="build", days=90),
                  step("tce_find_ideas", type="build", days=180),
                  step("tce_find_ideas", type="build", days=365)],
        "responses": {
            "POST /editorial/idea-research": {"ok": True, "status": 202, "data": {"run_id": RUN}},
        },
    })
    bodies = [s["body"]["days"] for s in out["sent"] if s["key"] == "POST /editorial/idea-research"]
    assert bodies == [90, 180, 300]
    assert "commits of the last 90 days" in out["texts"][0]
    assert "commits of the last 180 days" in out["texts"][1]
    assert "commits of the last 300 days" in out["texts"][2]
    assert "furthest" in out["texts"][2] and "furthest" not in out["texts"][0]


def test_find_ideas_takes_how_many_and_what_type():
    """27-Sep: "research new topics, decide how many, choose a specific type of videos"."""
    out = run({
        "steps": [step("tce_find_ideas", count=5, type="coaching", days=14)],
        "responses": {
            "POST /editorial/idea-research": {"ok": True, "status": 202, "data": {"run_id": RUN}},
        },
    })
    bodies = [s["body"] for s in out["sent"] if s["key"] == "POST /editorial/idea-research"]
    assert bodies == [{"topic": None, "by": "voice", "count": 5, "type": "coaching", "days": 14}]
    assert "last 14 days" in out["texts"][0]
    assert "5 new coaching topics" in out["texts"][0]
    assert "notification" in out["texts"][0].lower() or "topics page" in out["texts"][0].lower()


def test_an_idea_run_lost_to_a_restart_says_so():
    out = run({
        "steps": [step("tce_find_ideas", topic="x"), step("tce_jobs")],
        "responses": {
            "POST /editorial/idea-research": {"ok": True, "status": 202, "data": {"run_id": RUN}},
            f"GET /editorial/idea-runs/{RUN}": {"ok": False, "status": 404, "data": {"detail": "gone"}},  # noqa: E501
        },
    })
    assert "stopped when the server restarted" in out["texts"][1]


# 27-Oct (T-fa0f): the voice test call's own service sets TCE_REHEARSAL=1 and the
# call inherits it. Its idea is heard but never kept, and its hunt reads where it
# would start and stops. A real call never has the variable, so it never asks.
IDEA_STEPS = [
    step("tce_new_idea", said="a video about selling outcomes not hours",
         idea="Coaches should price the outcome, not the hours", confirmed=True),
    step("tce_find_ideas", count=2, type="coaching", days=14),
]
IDEA_RESPONSES = {
    "POST /editorial/spoken-idea": {"ok": True, "status": 202, "data": {"run_id": RUN}},
    "POST /editorial/idea-research": {"ok": True, "status": 202, "data": {"run_id": RUN}},
}


def test_a_test_call_rehearses_its_idea_and_its_hunt():
    out = run({"steps": IDEA_STEPS, "responses": IDEA_RESPONSES}, env={"TCE_REHEARSAL": "1"})
    posts = {s["key"]: s["body"] for s in out["sent"] if s["key"].startswith("POST ")}
    assert posts["POST /editorial/spoken-idea"]["rehearsal"] is True
    assert posts["POST /editorial/idea-research"]["rehearsal"] is True
    # What the brain is told carries it too, so the call's record shows a rehearsal.
    assert all('"rehearsal":true' in seen for seen in out["seen"])
    # And it says the same words a real call hears.
    assert out["texts"][0].startswith('Checking "Coaches should price the outcome, not the hours"')
    assert "2 new coaching topics" in out["texts"][1]


@pytest.mark.parametrize("value", [None, "", "0", "yes", "true"])
def test_a_real_call_never_asks_for_a_rehearsal(value):
    env = {} if value is None else {"TCE_REHEARSAL": value}
    out = run({"steps": IDEA_STEPS, "responses": IDEA_RESPONSES}, env=env)
    posts = [s["body"] for s in out["sent"] if s["key"].startswith("POST ")]
    assert len(posts) == 2
    assert all("rehearsal" not in body for body in posts)
    assert not any("rehearsal" in seen for seen in out["seen"])


def test_the_call_seat_allows_exactly_the_tools_the_voice_family_registers():
    """deploy/voice-seat/tce.json is what the release copies into the call's seat.
    A tool missing there cannot be called on a call; one extra names nothing."""
    seat = json.loads((ROOT.parent / "deploy" / "voice-seat" / "tce.json").read_text())
    out = run({"steps": [], "responses": {}})
    assert sorted(t.split("__")[-1] for t in seat["allowedTools"]) == out["names"]
    assert len(seat["allowedTools"]) == len(set(seat["allowedTools"]))
    # KM BOT refuses a seat that allows more than 64 tools (validateSeat), and then
    # every TCE call fails, not just the new tools.
    assert len(seat["allowedTools"]) < 64


# ------------------------------------------- recorded videos, posts, publishing
#
# 28-Sep call: how many videos he recorded today, where each stands, the posts
# once editing is done, and approving one to go out. Publishing really posts,
# so it reads back the exact post and platform and needs his yes, and refuses
# when the words changed after the read-back.

EDITED = "11111111-2222-4333-8444-555555555555"
EDITING = "99999999-2222-4333-8444-555555555555"
OLD = "77777777-2222-4333-8444-555555555555"


def _library(today_iso):
    return {"ok": True, "status": 200, "data": {"items": [
        {"upload_id": EDITED, "title": "Charge what you are worth", "recorded_at": today_iso, "status": "edited",
         "state_sentence": "Ready."},
        {"upload_id": EDITING, "title": "The first ten seconds", "recorded_at": today_iso, "status": "rendering",
         "state_sentence": "Rendering the cut."},
        {"upload_id": OLD, "title": "Last week's talk", "recorded_at": "2020-01-01T10:00:00", "status": "edited"},
    ]}}


def _posts(caption="Stop discounting. Here is why."):
    return {"ok": True, "status": 200, "data": {"upload_id": EDITED, "platforms": [
        {"platform": "instagram", "label": "Instagram", "status": "draft", "copy": {"caption": caption}},
        {"platform": "facebook", "label": "Facebook", "status": "none", "copy": {}},
        {"platform": "youtube", "label": "YouTube", "status": "draft",
         "copy": {"title": "Charge more", "description": "Why discounts cost you."}},
        {"platform": "linkedin", "label": "LinkedIn", "status": "posted", "copy": {"message": "Out already."}},
    ]}}


def _now_utc_naive():
    # The server sends naive UTC; "today" is his day in Israel.
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat()


QUEUE = {"ok": True, "status": 200, "data": {"ideas": [
    {"title": "Pricing for coaches", "active_session_status": "recording", "active_session_id": "abcdef12-0000"},
    {"title": "Not started", "active_session_status": None},
]}}


def test_recordings_counts_today_says_where_each_stands_and_who_is_still_recording():
    out = run({"steps": [step("tce_recordings"), step("tce_recordings", when="all")],
               "responses": {"GET /production/library": _library(_now_utc_naive()),
                             "GET /production/recording-queue": QUEUE}})
    today, every = out["texts"]
    assert today.startswith("You recorded 2 videos today."), today
    assert "Charge what you are worth: editing done." in today
    assert "The first ten seconds: in editing." in today
    assert "Last week's talk" not in today
    assert "Still recording: Pricing for coaches." in today
    assert every.startswith("There are 3 recordings in your library."), every
    assert EDITED not in today, "ids are for tools, never read out"


def test_the_day_is_israel_not_utc():
    # 22:30 UTC on 27-Sep is already 28-Sep in Israel (UTC+3).
    harness = ROOT / f"_voice_day_{uuid.uuid4().hex[:8]}.mjs"
    harness.write_text(
        "import { localDay } from './tools/voice.mjs';\n"
        "console.log(JSON.stringify([localDay('2026-09-27T22:30:00'), localDay('2026-09-27T20:59:00Z')]));\n"
    )
    try:
        got = subprocess.run(["node", str(harness)], cwd=ROOT, capture_output=True, text=True, timeout=60)
    finally:
        harness.unlink(missing_ok=True)
    assert json.loads(got.stdout) == ["2026-09-28", "2026-09-27"], got.stdout + got.stderr


def test_video_posts_reads_each_written_post_and_waits_for_the_edit():
    out = run({"steps": [step("tce_video_posts", video=EDITED[:8]), step("tce_video_posts", video=EDITING[:8]),
                         step("tce_video_posts", video="the pricing one")],
               "responses": {"GET /production/library": _library(_now_utc_naive()),
                             "GET /production/uploads/": _posts()}})
    posts, not_yet, words = out["texts"]
    assert "Instagram, a draft: Stop discounting. Here is why." in posts
    assert "YouTube, a draft: Charge more. Why discounts cost you." in posts
    assert "LinkedIn, posted" in posts and "Facebook" not in posts
    assert "in editing" in not_yet and "not written yet" in not_yet
    assert "not an id" in words


def test_publish_reads_back_first_and_posts_only_after_a_yes_with_the_same_words():
    base = {"GET /production/library": _library(_now_utc_naive()), "GET /production/uploads/": _posts()}
    first = run({"steps": [step("tce_publish", video=EDITED[:8], platform="instagram")], "responses": base})
    said = first["texts"][0]
    assert 'Publish the Instagram post for "Charge what you are worth" now' in said
    assert "Stop discounting. Here is why." in said
    assert not any(s["key"].startswith("POST") for s in first["sent"]), "nothing goes out on the read-back"
    code = json.loads(first["seen"][0])["data"]["check"]

    yes = run({"steps": [step("tce_publish", video=EDITED[:8], platform="instagram", confirmed=True, check=code)],
               "responses": {**base, "POST /production/uploads/": {"ok": True, "status": 202, "data": {"ok": True}}}})
    posts = [s for s in yes["sent"] if s["key"].startswith("POST")]
    assert posts == [{"key": f"POST /production/uploads/{EDITED}/publishing/publish", "body": {"platforms": ["instagram"]}}]
    assert "Publishing the Instagram post" in yes["texts"][0]


def test_publish_refuses_changed_words_a_missing_check_and_anything_not_a_draft():
    changed = {"GET /production/library": _library(_now_utc_naive()),
               "GET /production/uploads/": _posts(caption="Different words now.")}
    first = run({"steps": [step("tce_publish", video=EDITED[:8], platform="instagram")],
                 "responses": {"GET /production/library": _library(_now_utc_naive()), "GET /production/uploads/": _posts()}})
    code = json.loads(first["seen"][0])["data"]["check"]
    out = run({"steps": [
        step("tce_publish", video=EDITED[:8], platform="instagram", confirmed=True, check=code),
        step("tce_publish", video=EDITED[:8], platform="instagram", confirmed=True),
        step("tce_publish", video=EDITED[:8], platform="linkedin", confirmed=True, check=code),
        step("tce_publish", video=EDITED[:8], platform="facebook"),
        step("tce_publish", video=EDITING[:8], platform="instagram", confirmed=True, check=code),
        step("tce_publish", video="the pricing one", platform="instagram", confirmed=True, check=code),
        step("tce_publish", video=EDITED[:8], platform="tiktok", confirmed=True, check=code),
    ], "responses": changed})
    t = out["texts"]
    assert "not the one you read back" in t[0] and "Different words now." in t[0]
    assert "not the one you read back" in t[1]
    assert "already posted" in t[2]
    assert "no Facebook post written" in t[3]
    assert "once editing is done" in t[4]
    assert "not an id" in t[5]
    assert "Which platform" in t[6]
    assert not any(s["key"].startswith("POST") for s in out["sent"]), "none of these publishes anything"



# ------------------------------------------- talk to the editor: the video tools
#
# Design of 30-Sep, section 4 (step 7). He pauses the edit, holds a button and
# says what is wrong; his notes sheet pins the paused second and saves his words.
# The call brain reads the moment, saves a one-line reading and says it back.
# Nothing renders until he says make it, and that has a read-back and a check
# code, like a publish. A call never opens a sitting and never pins a note.

VID = "abcdef12-2222-4333-8444-555555555555"
SITTING = "5e5e5e5e-1111-4222-8333-444444444444"
MADE = "6f6f6f6f-1111-4222-8333-444444444444"
NOTE1 = "a0a0a0a0-1111-4222-8333-444444444444"
NOTE2 = "b0b0b0b0-1111-4222-8333-444444444444"
TITLE = "Charge what you are worth"
FIND = f"GET /production/recordings/{VID}/talk"
MOMENT = f"GET /production/talk/{SITTING}/moment"
VIDEO_TOOLS = [
    "tce_video_moment",
    "tce_video_note",
    "tce_video_notes",
    "tce_video_make",
    "tce_video_undo_version",
]


def _note(
    nid,
    where="at 0:38",
    state="held",
    request="cut the second basically",
    understood=None,
    result=None,
):
    return {
        "id": nid,
        "upload_id": VID,
        "session_id": SITTING,
        "scope": "moment",
        "where": where,
        "start_s": 38.25,
        "end_s": None,
        "source_s": 40.1,
        "section_ref": None,
        "request": request,
        "understood": understood,
        "created_by": "ziv",
        "state": state,
        "result": result,
        "created_at": "2026-10-01T08:00:00",
        "resolved_at": None,
    }


def _sitting(state="open", notes=(), result=None, video_step=None, sid=SITTING):
    notes = list(notes)
    return {
        "session_id": sid,
        "upload_id": VID,
        "state": state,
        "render_ref": "r1",
        "file_url": f"/api/v1/production/uploads/{VID}/edited?v=r1",
        "edit_length_s": 120.0,
        "last_seen": None,
        "submitted_at": None,
        "finished_at": None,
        "summary": None,
        "result": result,
        "notes": notes,
        "waiting": sum(1 for n in notes if n["state"] in ("listening", "held")),
        "video_status": "edited",
        "video_step": video_step,
        "can_undo": False,
    }


def _found(live=None, made=None):
    return {
        "ok": True,
        "status": 200,
        "data": {"upload_id": VID, "title": TITLE, "status": "edited", "live": live, "made": made},
    }


def _moment(note=None, heard="cut the second basically", waiting=None, in_edit=True):
    note = note or _note(NOTE1)
    return {
        "ok": True,
        "status": 200,
        "data": {
            "session_id": SITTING,
            "video": VID,
            "state": "open",
            "note": note,
            "heard": heard,
            "waited_for_words": False,
            "at": {"edit_s": 38.25, "source_s": 40.1, "clock": "0:38", "in_edit": in_edit},
            "window": {"from_edit_s": 30.25, "to_edit_s": 46.25},
            "transcript": (
                "[0:36 in the edit] 70:so 71:basically ~~72:basically~~ /cut 0.4s/ "
                "73:what 74:I 75:do"
            ),
            "words": [{"index": 70, "text": "so", "source_s": 37.0, "edit_s": 36.1, "cut": False}],
            "marks": [
                {"index": 75, "text": "do", "mark": "your phone cut the end of this word short"}
            ],
            "waiting": waiting
            if waiting is not None
            else [{"id": note["id"], "where": note["where"], "heard": heard}],
            "earlier": [],
            "rules": "Standing rules: keep the pauses short.",
        },
    }


def _refused(code, message, status=409, **extra):
    return {
        "ok": False,
        "status": status,
        "data": {"detail": {"code": code, "message": message, **extra}},
    }


def test_the_moment_reads_his_note_with_the_words_around_it_and_the_rules_once():
    out = run(
        {
            "steps": [
                step("tce_video_moment", video=f"video:{VID}"),
                step("tce_video_moment", video=VID, note=NOTE1[:8]),
            ],
            "responses": {FIND: _found(live=_sitting(notes=[_note(NOTE1)])), MOMENT: _moment()},
        }
    )
    first, _second = out["texts"]
    keys = [s["key"] for s in out["sent"]]
    assert keys == [FIND, f"{MOMENT}?rules=1", FIND, f"{MOMENT}?note={NOTE1}"], (
        "rules ride on the first moment only"
    )
    assert first.startswith(f'Note at 0:38 on "{TITLE}" (note id {NOTE1}).'), first
    assert 'He said: "cut the second basically".' in first
    assert "~~72:basically~~ /cut 0.4s/" in first
    assert 'Word 75 "do": your phone cut the end of this word short' in first
    assert f"tce_video_note (note {NOTE1})" in first and "Do not ask him first" in first
    data = json.loads(out["seen"][0])["data"]
    assert data["rules"] == "Standing rules: keep the pauses short." and data["note"]["id"] == NOTE1
    assert "words" not in data, "the numbered transcript already carries them"
    assert not any(k.startswith(("POST", "PATCH")) for k in keys), (
        "reading a moment changes nothing"
    )


def test_the_moment_says_which_other_notes_wait_and_when_the_new_version_cut_the_second():
    waiting = [
        {"id": NOTE1, "where": "at 0:38", "heard": "cut the second basically"},
        {"id": NOTE2, "where": "at 1:09", "heard": "trim the pause"},
    ]
    out = run(
        {
            "steps": [step("tce_video_moment", video=VID)],
            "responses": {
                FIND: _found(live=_sitting(notes=[_note(NOTE1)])),
                MOMENT: _moment(waiting=waiting, in_edit=False, heard=None),
            },
        }
    )
    said = out["texts"][0]
    assert "His words for this note are not saved yet" in said
    assert "cut this moment" in said
    assert f'Also waiting for your reading: at 1:09 (note id {NOTE2}): "trim the pause".' in said


def test_the_moment_never_opens_a_sitting_and_says_when_there_is_nothing_to_read():
    making = _sitting(
        state="rendering",
        notes=[_note(NOTE1)],
        result={"status": "Applying your notes"},
        video_step="Burning in your captions: 40%",
    )
    no_note = _refused(
        "no_moment",
        "There is no note waiting in this sitting, and no second was given.",
        status=404,
    )
    none = run({"steps": [step("tce_video_moment", video=VID)], "responses": {FIND: _found()}})
    assert "No notes are open" in none["texts"][0] and "notes sheet" in none["texts"][0]
    busy = run(
        {"steps": [step("tce_video_moment", video=VID)], "responses": {FIND: _found(live=making)}}
    )
    assert (
        "being made into a new version right now (Burning in your captions: 40%)"
        in busy["texts"][0]
    )
    empty = run(
        {
            "steps": [
                step("tce_video_moment", video=VID),
                step("tce_video_moment", video="the pricing one"),
            ],
            "responses": {FIND: _found(live=_sitting()), MOMENT: no_note},
        }
    )
    assert "No note is waiting" in empty["texts"][0]
    assert "not an id" in empty["texts"][1]
    for out in (none, busy, empty):
        assert all(s["key"].startswith("GET") for s in out["sent"]), (
            "a call never opens a sitting or pins"
        )


def test_a_note_is_saved_by_its_id_and_said_back_naming_the_time_and_never_renders():
    saved = {
        "ok": True,
        "status": 200,
        "data": _note(NOTE1, understood="you want the second basically gone"),
    }
    reading = "At 0:38 you want the second basically gone."
    out = run(
        {
            "steps": [
                step("tce_video_moment", video=VID),
                step("tce_video_note", note=NOTE1, understood=reading),
                # Live hands the same words over twice (it re-reads its last lines):
                # the same note again.
                step("tce_video_note", note=NOTE1, understood=reading),
            ],
            "responses": {
                FIND: _found(live=_sitting(notes=[_note(NOTE1)])),
                MOMENT: _moment(),
                f"PATCH /production/talk/{SITTING}/notes/{NOTE1}": saved,
            },
        }
    )
    _, said, again = out["texts"]
    assert (
        said
        == "At 0:38: you want the second basically gone. "
        "Saved; nothing changes until you say make it."
    )
    assert again == said
    patches = [s for s in out["sent"] if s["key"].startswith("PATCH")]
    assert (
        patches
        == [
            {
                "key": f"PATCH /production/talk/{SITTING}/notes/{NOTE1}",
                "body": {"understood": "you want the second basically gone"},
            }
        ]
        * 2
    )
    assert not any(s["key"].startswith("POST") for s in out["sent"]), (
        "a note never pins, submits or renders"
    )


def test_a_note_this_process_never_read_is_found_through_its_video():
    both = _sitting(notes=[_note(NOTE1), _note(NOTE2, where="at 1:09", request="trim the pause")])
    out = run(
        {
            "steps": [
                step("tce_video_note", note=NOTE2, understood="trim the pause"),
                step("tce_video_note", note=NOTE2[:8], understood="trim the pause", video=VID),
            ],
            "responses": {
                FIND: _found(live=both),
                f"PATCH /production/talk/{SITTING}/notes/{NOTE2}": {
                    "ok": True,
                    "status": 200,
                    "data": _note(NOTE2, where="at 1:09", understood="trim the pause"),
                },
            },
        }
    )
    assert "Which video?" in out["texts"][0]
    assert (
        out["texts"][1] == "At 1:09: trim the pause. Saved; nothing changes until you say make it."
    )
    assert [s["key"] for s in out["sent"]] == [
        FIND,
        f"PATCH /production/talk/{SITTING}/notes/{NOTE2}",
    ]


def test_scratch_that_takes_the_note_back_and_a_late_reading_saves_nothing():
    taken = _refused("not_waiting", "That note was taken back.")
    out = run(
        {
            "steps": [
                step("tce_video_note", note=NOTE1, drop=True, video=VID),
                step("tce_video_note", note=NOTE1, drop=True),
                step("tce_video_note", note=NOTE1, understood="cut it"),
                step("tce_video_note", note=NOTE1),
            ],
            "responses": {
                FIND: _found(live=_sitting(notes=[_note(NOTE1)])),
                f"PATCH /production/talk/{SITTING}/notes/{NOTE1}": [
                    {"ok": True, "status": 200, "data": _note(NOTE1, state="rejected")},
                    taken,
                    taken,
                ],
            },
        }
    )
    t = out["texts"]
    assert t[0] == "Took back the note at 0:38. Nothing changes until you say make it."
    assert t[1] == "That note was already taken back. Nothing else changed."
    assert t[2].startswith("That note was taken back.") and "Nothing was saved" in t[2]
    assert "in one line" in t[3]
    assert [s["body"] for s in out["sent"] if s["key"].startswith("PATCH")] == [
        {"drop": True},
        {"drop": True},
        {"understood": "cut it"},
    ]


def test_make_reads_every_note_back_and_submits_only_with_its_check_then_jobs_follows_it():
    notes = [
        _note(NOTE1, understood="you want the second basically gone"),
        _note(NOTE2, where="at 1:09", understood="trim the pause"),
    ]
    read_back = (
        "2 notes: at 0:38: you want the second basically gone; at 1:09: trim the pause. "
        "One re-render."
    )
    preview = {
        "ok": True,
        "status": 200,
        "data": {
            "session_id": SITTING,
            "read_back": read_back,
            "check": "c0ffee123456",
            "count": 2,
            "notes": notes,
            "left_out": [],
        },
    }
    thinking = _sitting(
        state="thinking",
        notes=notes,
        result={"status": "Reading your 2 notes on the subscription", "notes": [NOTE1, NOTE2]},
    )
    settled = [
        {**notes[0], "state": "done", "result": {"reply": "Cut the second basically."}},
        {
            **notes[1],
            "state": "needs_you",
            "result": {"question": "Which pause, the one before or after 'service'?"},
        },
    ]
    done = _sitting(
        state="needs_you",
        notes=settled,
        result={
            "status": "New version made from your 2 notes. 1 of them needs you.",
            "notes": [NOTE1, NOTE2],
        },
    )
    out = run(
        {
            "steps": [
                step("tce_video_make", video=VID),
                step("tce_video_make", video=VID, confirmed=True),
                step("tce_video_make", video=VID, confirmed=True, check="c0ffee123456"),
                step("tce_jobs"),
                step("tce_jobs", new_only=True),
                step("tce_jobs", new_only=True),
            ],
            "responses": {
                FIND: _found(live=_sitting(notes=notes)),
                f"GET /production/talk/{SITTING}/submit": preview,
                f"POST /production/talk/{SITTING}/submit": {
                    "ok": True,
                    "status": 200,
                    "data": {**thinking, "read_back": read_back},
                },
                f"GET /production/talk/{SITTING}": [
                    {"ok": True, "status": 200, "data": thinking},
                    {"ok": True, "status": 200, "data": done},
                ],
            },
        }
    )
    t = out["texts"]
    assert t[0] == (
        f'Read this back to him about "{TITLE}" and ask for a clear yes: "{read_back}" '
        "Nothing is made "
        "until you call tce_video_make again with confirmed true and check c0ffee123456."
    )
    assert "no check code" in t[1]
    assert t[2].startswith(f'Making the new version of "{TITLE}" from 2 notes now'), t[2]
    # The submit itself; the hold that asked for each step is taken back first (its own test).
    posts = [s for s in out["sent"] if s["key"].startswith("POST") and not s["key"].endswith("/command")]
    assert posts == [
        {
            "key": f"POST /production/talk/{SITTING}/submit",
            "body": {"check": "c0ffee123456", "by": "voice"},
        }
    ]
    assert (
        t[3]
        == f'The new version for "{TITLE}" is still being made '
        "(Reading your 2 notes on the subscription)."
    )
    assert t[4].startswith(
        f'The new version for "{TITLE}" is done: '
        "New version made from your 2 notes. 1 of them needs you."
    ), t[4]
    assert "What was done: at 0:38: Cut the second basically." in t[4]
    assert t[4].endswith(
        "1 note needs him: at 1:09: Which pause, the one before or after 'service'?"
    ), t[4]
    assert t[5] == "Nothing new has finished yet."


def test_make_refuses_a_yes_to_notes_that_changed_and_says_what_else_is_editing():
    changed = _refused(
        "changed",
        "The notes changed since the read-back.",
        check="beef00000000",
        read_back="3 notes: at 0:38: cut it; at 1:09: trim; at 1:30: louder. One re-render.",
    )
    busy = _refused(
        "busy", "An editing request you typed is being made right now (Reading your request)."
    )
    out = run(
        {
            "steps": [
                step("tce_video_make", video=VID, confirmed=True, check="c0ffee123456"),
                step("tce_video_make", video=VID),
            ],
            "responses": {
                FIND: _found(live=_sitting(notes=[_note(NOTE1)])),
                f"POST /production/talk/{SITTING}/submit": changed,
                f"GET /production/talk/{SITTING}/submit": busy,
            },
        }
    )
    t = out["texts"]
    assert (
        "changed since you read them back" in t[0]
        and "at 1:30: louder" in t[0]
        and "beef00000000" in t[0]
    )
    assert json.loads(out["seen"][0])["data"]["made"] is False
    assert (
        t[1]
        == "An editing request you typed is being made right now (Reading your request). "
        "Nothing was made."
    )


def test_a_hold_that_carried_an_instruction_is_taken_back_by_the_tool_that_carries_it_out():
    """1-Oct final review: every hold on the sheet is pinned, so "that's all, make it", the
    yes, "no, I meant...", "scratch that" and "go back" each became a note. The tool that
    acts on one takes its hold back first (by his words), and a yes is said with the
    read-back's as_of, so a yes hold never changes the check."""
    as_of = "2026-10-01T08:00:05.123456"
    preview = {
        "ok": True,
        "status": 200,
        "data": {
            "session_id": SITTING,
            "read_back": "1 note: at 0:38: you want the second basically gone. One re-render.",
            "check": "c0ffee123456",
            "count": 1,
            "notes": [],
            "left_out": [],
            "as_of": as_of,
        },
    }
    notes = [_note(NOTE1, understood="you want the second basically gone")]
    thinking = _sitting(state="thinking", notes=notes, result={"notes": [NOTE1]})
    taken = {"ok": True, "status": 200, "data": {"taken": _note(NOTE2, state="rejected")}}
    out = run(
        {
            "steps": [
                step("tce_video_moment", video=VID, said="Trim the pause here."),
                step("tce_video_note", note=NOTE1, understood="the first basically", correcting=True,
                     said="no, I meant the first one", video=VID),
                step("tce_video_note", note=NOTE1, understood="cut it", video=VID),
                step("tce_video_make", video=VID, said="that's all, make it"),
                step("tce_video_make", video=VID, confirmed=True, check="c0ffee123456", said="yes"),
                step("tce_video_note", note=NOTE1, drop=True, said="scratch that", video=VID),
            ],
            "responses": {
                FIND: _found(live=_sitting(notes=notes)),
                MOMENT: _moment(),
                f"PATCH /production/talk/{SITTING}/notes/{NOTE1}": {"ok": True, "status": 200, "data": notes[0]},
                f"POST /production/talk/{SITTING}/command": taken,
                f"GET /production/talk/{SITTING}/submit": preview,
                f"POST /production/talk/{SITTING}/submit": {"ok": True, "status": 200, "data": thinking},
            },
        }
    )
    keys = [s["key"] for s in out["sent"]]
    assert f"{MOMENT}?said=Trim%20the%20pause%20here.&rules=1" in keys
    commands = [s["body"] for s in out["sent"] if s["key"].endswith("/command")]
    assert commands == [
        {"said": "no, I meant the first one", "keep": NOTE1},
        {"said": "that's all, make it"},
        {"said": "yes"},
        {"said": "scratch that", "keep": NOTE1},
    ], "a plain save takes nothing back"
    # Each hold is taken back before the read-back and before the yes is sent.
    sent = out["sent"]

    def at(match):
        return next(i for i, s in enumerate(sent) if match(s))

    def command(said):
        return at(lambda s: s["key"].endswith("/command") and s["body"].get("said") == said)

    assert command("that's all, make it") < at(lambda s: s["key"] == f"GET /production/talk/{SITTING}/submit")
    assert command("yes") < at(lambda s: s["key"] == f"POST /production/talk/{SITTING}/submit")
    submit = next(s for s in out["sent"] if s["key"] == f"POST /production/talk/{SITTING}/submit")
    assert submit["body"] == {"check": "c0ffee123456", "by": "voice", "as_of": as_of}
    assert out["texts"][4].startswith(f'Making the new version of "{TITLE}" from 1 note now')

    # Going back: his "go back" hold, in the notes he has open now, is taken back too.
    made = _sitting(state="done", sid=MADE, result={"status": "New version made from your 1 note."})
    back = run(
        {
            "steps": [step("tce_video_undo_version", video=VID, said="go back to the version before")],
            "responses": {
                FIND: _found(live=_sitting(), made=made),
                f"GET /production/talk/{MADE}/undo": {
                    "ok": True, "status": 200,
                    "data": {"session_id": MADE, "possible": True, "code": None, "reason": None,
                             "read_back": "Put back the version from before your 1 note. One re-render."},
                },
            },
        }
    )
    assert [s for s in back["sent"] if s["key"].endswith("/command")] == [
        {"key": f"POST /production/talk/{SITTING}/command", "body": {"said": "go back to the version before"}}
    ]


def test_a_moment_for_words_no_hold_has_says_it_may_be_an_instruction():
    out = run(
        {
            "steps": [step("tce_video_moment", video=VID, said="yes")],
            "responses": {
                FIND: _found(live=_sitting(notes=[_note(NOTE1)])),
                MOMENT: _refused("no_moment", "No hold of his waiting for a reading has those words.",
                                 status=404, said=True),
            },
        }
    )
    assert "use the tool for it" in out["texts"][0] and "Nothing was done" in out["texts"][0]


def test_going_back_reads_back_first_and_goes_back_only_on_that_read_back():
    made = _sitting(
        state="done", sid=MADE, result={"status": "New version made from your 2 notes."}
    )
    rb = "Put back the version from before your 2 notes (cut basically). One re-render."
    preview = {
        "ok": True,
        "status": 200,
        "data": {
            "session_id": MADE,
            "possible": True,
            "code": None,
            "reason": None,
            "read_back": rb,
        },
    }
    base = {FIND: _found(live=_sitting(), made=made), f"GET /production/talk/{MADE}/undo": preview}
    first = run({"steps": [step("tce_video_undo_version", video=VID)], "responses": base})
    assert f'"{rb}"' in first["texts"][0] and f'about "{TITLE}"' in first["texts"][0]
    # Only his "go back" hold is taken back (it is not a note); the video is untouched.
    assert [s["key"] for s in first["sent"] if s["key"].startswith("POST")] == [
        f"POST /production/talk/{SITTING}/command"
    ], "nothing changes on the read-back"
    code = json.loads(first["seen"][0])["data"]["check"]

    going = {
        **made,
        "result": {
            **made["result"],
            "undo": {"state": "rendering", "status": "Putting back the version"},
        },
    }
    back = {
        **made,
        "result": {
            **made["result"],
            "undo": {"state": "done", "status": "The version from before your notes is back."},
        },
    }
    yes = run(
        {
            "steps": [
                step("tce_video_undo_version", video=VID, confirmed=True, check="000000000000"),
                step("tce_video_undo_version", video=VID, confirmed=True, check=code),
                step("tce_jobs"),
                step("tce_jobs"),
            ],
            "responses": {
                **base,
                f"POST /production/talk/{MADE}/undo": {"ok": True, "status": 200, "data": going},
                f"GET /production/talk/{MADE}": [
                    {"ok": True, "status": 200, "data": going},
                    {"ok": True, "status": 200, "data": back},
                ],
            },
        }
    )
    t = yes["texts"]
    assert "not the read-back he heard" in t[0] and code in t[0]
    assert t[1].startswith(f'Putting back the version of "{TITLE}" from before his notes now')
    assert [s["key"] for s in yes["sent"] if s["key"].startswith("POST") and "/command" not in s["key"]] == [
        f"POST /production/talk/{MADE}/undo"
    ]
    assert "is still going (Putting back the version)" in t[2]
    assert t[3] == (
        f'Going back to the version before the notes for "{TITLE}" is done: '
        "The version from before your notes is back."
    )


UNDO_CHANGED = (
    "The video was changed again after these notes, so going back would undo that too. "
    "Nothing was changed."
)


def test_going_back_says_why_not_when_it_cannot_and_changes_nothing():
    made = _sitting(state="done", sid=MADE)
    refusal = {
        "ok": True,
        "status": 200,
        "data": {
            "session_id": MADE,
            "possible": False,
            "code": "changed",
            "reason": UNDO_CHANGED,
            "read_back": UNDO_CHANGED,
        },
    }
    out = run(
        {
            "steps": [
                step("tce_video_undo_version", video=VID, confirmed=True, check="x"),
                step("tce_video_undo_version", video=VID),
            ],
            "responses": {
                FIND: [_found(made=made), _found()],
                f"GET /production/talk/{MADE}/undo": refusal,
            },
        }
    )
    assert out["texts"][0] == (
        "The video was changed again after these notes, so going back would undo that too. "
        "Nothing was changed."
    )
    assert "nothing to go back from" in out["texts"][1]
    assert not any(s["key"].startswith("POST") for s in out["sent"])


def test_the_notes_say_where_each_stands_and_a_short_id_is_found_in_the_library():
    notes = [
        _note(NOTE1, understood="you want the second basically gone"),
        _note(NOTE2, where="at 1:09", state="listening", request=""),
        _note(
            "c0c0c0c0-1111-4222-8333-444444444444",
            where="at 1:30",
            state="rejected",
            request="louder",
        ),
        # His "yes" on a hold: an instruction taken back, never a note he took back.
        _note(
            "d0d0d0d0-1111-4222-8333-444444444444",
            where="at 1:31",
            state="rejected",
            request="yes",
            result={"command": "yes", "taken": "This hold was an instruction to Jennifer, not a note."},
        ),
    ]
    lib = {
        "ok": True,
        "status": 200,
        "data": {"items": [{"upload_id": VID, "title": TITLE, "status": "edited"}]},
    }
    out = run(
        {
            "steps": [step("tce_video_notes", video=VID[:8])],
            "responses": {"GET /production/library": lib, FIND: _found(live=_sitting(notes=notes))},
        }
    )
    assert out["texts"][0].splitlines() == [
        f'2 notes on "{TITLE}"; nothing changes until he says make it.',
        "at 0:38: you want the second basically gone (saved, waiting for make it)",
        "at 1:09: no words yet (his words are on their way)",
        "1 note was taken back.",
    ]
    assert [s["key"] for s in out["sent"]] == ["GET /production/library?filter=all", FIND]


# ------------------------------------------- the call seat that carries them

KMBOT = ROOT.parents[1] / "kmbot-talk"
SEAT_FILE = ROOT.parent / "deploy" / "voice-seat" / "tce.json"
INSTALLER = ROOT.parent / "scripts" / "install-voice-seat.sh"
# KM BOT's pattern for a call's ?context= (bin/kmbot-voice-seats.mjs CONTEXT_RE). Pinned
# for a checkout with no KM BOT beside it; the next test holds it equal to the real one.
CONTEXT_RE = r"^([a-z][a-z0-9_]{0,23})(?::([0-9a-f-]{6,40}))?$"
# The tce seat's contexts on the box, read on 1-Oct. The installer now owns them, so
# the repo must carry every one of them or a deploy would change a call it never meant to.
BOX_CONTEXTS = {
    "default": "He opened a call about his content. Ask what he wants to work on.",
    "week": (
        "He opened the call from his week. "
        "Start with tce_week and tell him briefly what needs a decision."
    ),
    "topic": (
        "He opened the call on one topic, id {id}. "
        "Start with tce_topic for that id and tell him where it stands."
    ),
}


def test_the_seat_has_a_video_context_for_any_upload_and_keeps_the_ones_on_the_box():
    seat = json.loads(SEAT_FILE.read_text(encoding="utf-8"))
    contexts = seat["contexts"]
    for kind in ("default", "topic"):
        assert contexts[kind].startswith(BOX_CONTEXTS[kind])
    for kind in ("default", "week", "topic"):
        assert "10 to 20 seconds" in contexts[kind] and "30 to 60 seconds" in contexts[kind]
        assert "2 to 3 minutes" in contexts[kind] and "exclude regular" in contexts[kind]
    # His week context reaches the realtime speaker as well as the TCE brain.
    # In the Dec 7 rehearsal the brain wrote twelve and the speaker read three.
    assert contexts["week"].startswith(BOX_CONTEXTS["week"])
    assert "read every title aloud" in contexts["week"]
    assert "on this turn" in contexts["week"]
    assert "every source and date he requested" in contexts["week"]
    video = contexts["video"]
    assert "{id}" in video and "tce_video_moment" in video and "never answer it yourself" in video
    upload = str(uuid.uuid4())
    m = re.match(CONTEXT_RE, f"video:{upload}")
    assert m and m.group(1) == "video" and m.group(2) == upload
    for kind, text in contexts.items():
        assert kind == "default" or re.match(r"^[a-z][a-z0-9_]{0,23}$", kind)
        assert text.strip() and len(text) <= 2000
        assert "\u2014" not in text and "\u2013" not in text and "--" not in text
    assert all(f"mcp__tce__{name}" in seat["allowedTools"] for name in VIDEO_TOOLS)


# Wait-less F13: what a call opened on each screen reads while it is being set up, so its
# first answer needs no fetch. KM BOT keeps only a tool the seat's own allow-list names, for
# a kind the seat has a context for, and puts the call's id where the template says {id}.
READ_AHEAD = {
    "week": {"tool": "mcp__tce__tce_week"},
    "topic": {"tool": "mcp__tce__tce_topic", "args": {"topic": "{id}"}},
    "video": {"tool": "mcp__tce__tce_video_notes", "args": {"video": "{id}"}},
}


def test_every_seat_reads_its_screen_ahead_with_the_calls_own_id():
    schemas = run({"steps": [], "responses": {}})["schemas"]
    seats = sorted(SEAT_FILE.parent.glob("tce*.json"))
    assert len(seats) > 1
    for path in seats:
        seat = json.loads(path.read_text(encoding="utf-8"))
        assert seat["readAhead"] == READ_AHEAD, path.name
        for kind, spec in seat["readAhead"].items():
            assert kind in seat["contexts"] and spec["tool"] in seat["allowedTools"], path.name
            # The argument is the one the tool reads, and every one it requires is given.
            schema = schemas[spec["tool"].split("__")[-1]]
            args = set(spec.get("args", {}))
            assert args <= set(schema.get("properties", {})), (path.name, kind)
            assert set(schema.get("required", [])) <= args, (path.name, kind)


SEAT_CHECK = r"""
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
const [, , mod, seatFile, upload] = process.argv;
const m = await import(pathToFileURL(mod).href);
const repo = JSON.parse(readFileSync(seatFile, 'utf8'));
const errors = [];
const seat = m.validateSeat({
  id: 'tce', label: 'TCE', model: 'claude-opus-5-5', voice: 'gpt-live-1',
  brief: '/etc/kmbot/seats/tce-brief.md',
  mcpServers: { tce: {
    command: 'node', args: ['/home/ziv/team-content-engine/mcp-server/index.mjs'],
    env: { TCE_API_BASE: 'http://127.0.0.1:8200', TCE_MCP_FAMILIES: 'voice' },
  } },
  allowedTools: repo.allowedTools, contexts: repo.contexts, readAhead: repo.readAhead,
}, errors);
// A KM BOT from before read-ahead has no readAheadPlan; its calls read nothing ahead.
const plans = seat && m.readAheadPlan
  ? ['week', `topic:${upload}`, `video:${upload}`].map((c) => m.readAheadPlan(seat, m.resolveContext(seat, c)))
  : null;
console.log(JSON.stringify({
  errors, ok: Boolean(seat), re: String(m.CONTEXT_RE),
  video: seat && m.resolveContext(seat, `video:${upload}`),
  bare: seat && m.resolveContext(seat, 'video'),
  public: seat && m.publicSeat(seat),
  plans,
}));
"""


def _kmbot(path):
    if shutil.which("node") is None:  # pragma: no cover
        pytest.skip("node is not installed")
    target = KMBOT / path
    if not target.exists():
        pytest.skip(f"KM BOT (kmbot-talk) is not beside this checkout: no {target}")
    return target


def test_km_bots_own_seat_check_takes_the_seat_and_opens_a_call_on_a_video():
    mod = _kmbot("bin/kmbot-voice-seats.mjs")
    upload = str(uuid.uuid4())
    script = ROOT / f"_seat_check_{uuid.uuid4().hex[:8]}.mjs"
    script.write_text(SEAT_CHECK, encoding="utf-8")
    try:
        proc = subprocess.run(
            ["node", str(script), str(mod), str(SEAT_FILE), upload],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            encoding="utf-8",
        )
    finally:
        script.unlink(missing_ok=True)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["errors"] == [] and out["ok"], out["errors"]
    assert out["re"] == f"/{CONTEXT_RE}/", (
        "the pinned copy of KM BOT's context pattern is out of date"
    )
    assert out["video"]["ok"] and out["video"]["kind"] == "video" and upload in out["video"]["text"]
    assert out["bare"]["ok"] is False, "a video call needs the video's id"
    # Scenario F's preflight reads exactly this: the seat lists a "video" context.
    assert "video" in out["public"]["contexts"]
    if out["plans"] is not None:
        week, topic, video = out["plans"]
        assert (week["name"], week["args"]) == ("tce_week", {})
        assert (topic["name"], topic["args"]) == ("tce_topic", {"topic": upload})
        assert (video["name"], video["args"]) == ("tce_video_notes", {"video": upload})


def test_scenario_f_in_km_bot_calls_only_tools_and_routes_this_repo_has():
    note_js = _kmbot("tools/voice-e2e/video-note.mjs")
    probe = ROOT / f"_f_probe_{uuid.uuid4().hex[:8]}.mjs"
    probe.write_text(
        "import { pathToFileURL } from 'node:url';\n"
        "const f = await import(pathToFileURL(process.argv[2]).href);\n"
        "console.log(JSON.stringify(\n"
        "  { video: f.VIDEO_TOOLS, allowed: f.F_ALLOWED_TOOLS, seat: f.TCE_SEAT }));\n",
        encoding="utf-8",
    )
    try:
        proc = subprocess.run(
            ["node", str(probe), str(note_js)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            encoding="utf-8",
        )
    finally:
        probe.unlink(missing_ok=True)
    assert proc.returncode == 0, proc.stderr
    f = json.loads(proc.stdout.strip().splitlines()[-1])
    seat = json.loads(SEAT_FILE.read_text(encoding="utf-8"))
    assert f["seat"] == "tce"
    assert set(f["video"]) <= set(seat["allowedTools"]), "F's preflight needs these on the seat"
    names = run({"steps": [], "responses": {}})["names"]
    assert {t for t in f["allowed"] if t != "ask_brain"} <= set(names)

    # Every TCE route F calls exists here, with that method.
    from tce.api.routers import editorial_workspace as workspace_router

    have = {
        (method, re.sub(r"\{[^}]+\}", "{}", route.path))
        for route in workspace_router.production_router.routes
        for method in route.methods
    }
    source = note_js.read_text(encoding="utf-8")
    calls = {
        (method, re.sub(r"\$\{[^}]+\}", "{}", path))
        for method, path in re.findall(
            r"tce\(\s*\"(GET|POST|PATCH)\",\s*[`\"](/production/[^`\"?]+)", source
        )
    }
    assert calls, "found no TCE calls in scenario F"
    assert calls <= have, sorted(calls - have)


# ------------------------------------------- the seat installer
#
# install-voice-seat.sh runs on every deploy. Its Python block decides what goes into
# /etc/kmbot/voice-seats.json; it runs here unchanged against copies shaped like the box.


def _installer_block() -> str:
    text = INSTALLER.read_text(encoding="utf-8")
    start = text.index("<<'PY'\n") + len("<<'PY'\n")
    return text[start : text.index("\nPY\n", start)]


# The call handle of KM BOT's web/voice-client.js, before and after K1 (the call's own
# mute and quiet, and startMuted), as far as the installer reads it.
OLD_CLIENT = """
    var greetFirst = true;
    return {
      send: function (text) { return sendText(text); },
      stop: function () { return stopCall(); },
      hush: function () { return hushNow(); },
    };
"""
K1_CLIENT = """
    var micMuted = Boolean(opts.startMuted);
    return {
      send: function (text) { return sendText(text); },
      mute: function (on) { return setMute(on === undefined ? true : Boolean(on)); },
      quiet: function (on) { return setQuiet(on === undefined ? true : Boolean(on)); },
    };
"""


def _client_file(tmp_path, text: str):
    path = tmp_path / f"voice-client-{uuid.uuid4().hex[:6]}.js"
    path.write_text(text, encoding="utf-8")
    return path


def _box_seats(**changes):
    repo = json.loads(SEAT_FILE.read_text(encoding="utf-8"))
    tce = {
        "id": "tce",
        "label": "TCE",
        "model": "claude-opus-5-5",
        "voice": "gpt-live-1",
        "brief": "/etc/kmbot/seats/tce-brief.md",
        "mcpServers": {
            "tce": {
                "command": "node",
                "args": ["/home/ziv/team-content-engine/mcp-server/index.mjs"],
                "env": {
                    "TCE_API_BASE": "http://127.0.0.1:8200",
                    "TCE_MCP_FAMILIES": "voice",
                    "TCE_PRIVATE_KEY": {"file": "/srv/tce/.env", "key": "TCE_PRIVATE_ACCESS_KEY"},
                },
            }
        },
        # The 18 tools and 3 contexts the box had on 1-Oct.
        "allowedTools": [t for t in repo["allowedTools"] if t.split("__")[-1] not in VIDEO_TOOLS],
        "contexts": dict(BOX_CONTEXTS),
    }
    tce.update(changes)
    other = {
        "id": "studio",
        "label": "Studio",
        "model": "claude-opus-5-5",
        "brief": "/etc/kmbot/seats/studio.md",
        "mcpServers": {"studio": {"command": "node"}},
        "allowedTools": ["mcp__studio__look"],
    }
    return {"seats": [other, tce]}


def _install(tmp_path, box, repo=None, name="candidate.json", client=None):
    seats = tmp_path / "voice-seats.json"
    seats.write_text(json.dumps(box, indent=2), encoding="utf-8")
    repo_file = tmp_path / "tce.json"
    repo_file.write_text(
        json.dumps(repo or json.loads(SEAT_FILE.read_text(encoding="utf-8"))), encoding="utf-8"
    )
    script = tmp_path / "seat_sync.py"
    script.write_text(_installer_block(), encoding="utf-8")
    out = tmp_path / name
    # The box's KM BOT voice client, as the installer passes it (K1_CLIENT by default).
    client = client or _client_file(tmp_path, K1_CLIENT)
    proc = subprocess.run(
        [sys.executable, str(script), str(seats), str(repo_file), str(out), str(client)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    return proc, out


def test_the_installer_syncs_tools_and_contexts_and_keeps_what_only_the_box_has(tmp_path):
    box = _box_seats(contexts={**BOX_CONTEXTS, "legacy": "Something only this box has."})
    proc, out = _install(tmp_path, box)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    after = json.loads(out.read_text(encoding="utf-8"))
    repo = json.loads(SEAT_FILE.read_text(encoding="utf-8"))
    tce = next(s for s in after["seats"] if s["id"] == "tce")
    assert tce["allowedTools"] == repo["allowedTools"]
    assert tce["contexts"] == {**repo["contexts"], "legacy": "Something only this box has."}
    assert (
        tce["mcpServers"] == box["seats"][1]["mcpServers"]
        and tce["brief"] == box["seats"][1]["brief"]
    )
    assert after["seats"][0] == box["seats"][0], "another app's seat is never touched"
    assert (
        "added ['video']" in proc.stdout
        and "kept as they are on this box ['legacy']" in proc.stdout
    )
    before_count = len(box["seats"][1]["allowedTools"])
    after_count = len(tce["allowedTools"])
    assert after_count - before_count == len(VIDEO_TOOLS)
    assert f"tools {before_count} -> {after_count}" in proc.stdout

    # Run again on what it wrote: nothing to do, and nothing written.
    again, second = _install(tmp_path, after, name="second.json")
    assert again.returncode == 3, again.stdout + again.stderr
    assert "already current" in again.stdout and not second.exists()


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda r: r["contexts"].update({"Video": "x"}), "not a short lowercase word"),
        (lambda r: r["contexts"].update({"video": "x" * 2001}), "at most 2000 characters"),
        (lambda r: r["contexts"].update({"week": "   "}), "at most 2000 characters"),
        (
            lambda r: r["allowedTools"].append("mcp__other__tce_week"),
            "a server the live seat does not define",
        ),
        (lambda r: r["allowedTools"].append("Bash"), "not an mcp__<server>__<tool> name"),
        (lambda r: r["allowedTools"].extend(f"mcp__tce__t{n}" for n in range(60)), "at most 64"),
    ],
)
def test_the_installer_writes_nothing_the_voice_service_would_refuse(tmp_path, change, why):
    """A seat KM BOT refuses is dropped from the file whole: every TCE call would fail."""
    repo = json.loads(SEAT_FILE.read_text(encoding="utf-8"))
    change(repo)
    proc, out = _install(tmp_path, _box_seats(), repo=repo)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "REFUSED, nothing written" in proc.stdout and why in proc.stdout
    assert not out.exists()


def test_the_installer_holds_the_video_context_until_km_bots_voice_client_can_mute_the_call(tmp_path):
    """1-Oct final review: a TCE deploy before KM BOT's K1 put the video context on the
    box, and the notes sheet then opened an unmuted call that greeted over the video and
    threw on every hold. The context waits for a client with the call's mute and quiet."""
    old = _client_file(tmp_path, OLD_CLIENT)
    proc, out = _install(tmp_path, _box_seats(), client=old)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    tce = next(s for s in json.loads(out.read_text(encoding="utf-8"))["seats"] if s["id"] == "tce")
    # The old client's mute capability gates the video context only. The
    # improved week read-back installs even while video waits for that client.
    repo_contexts = json.loads(SEAT_FILE.read_text(encoding="utf-8"))["contexts"]
    assert tce["contexts"] == {k: v for k, v in repo_contexts.items() if k != "video"}
    assert all(f"mcp__tce__{name}" in tce["allowedTools"] for name in VIDEO_TOOLS)
    assert "the video context waits" in proc.stdout and "KM BOT K1" in proc.stdout

    missing, out2 = _install(tmp_path, _box_seats(), client=tmp_path / "no-such-client.js", name="c2.json")
    assert "video" not in json.loads(out2.read_text(encoding="utf-8"))["seats"][1]["contexts"]
    assert "the video context waits" in missing.stdout

    k1, out3 = _install(tmp_path, _box_seats(), client=_client_file(tmp_path, K1_CLIENT), name="c3.json")
    assert "video" in json.loads(out3.read_text(encoding="utf-8"))["seats"][1]["contexts"]
    assert "waits" not in k1.stdout

    # The real client on KM BOT's talk-to-editor branch has it; the box's main before K1 does not.
    real = KMBOT / "web" / "voice-client.js"
    if real.exists():
        mine, out4 = _install(tmp_path, _box_seats(), client=real, name="c4.json")
        assert "video" in json.loads(out4.read_text(encoding="utf-8"))["seats"][1]["contexts"], mine.stdout
    text = INSTALLER.read_text(encoding="utf-8")
    assert 'VOICE_CLIENT_JS=/opt/kmbot/web/voice-client.js' in text
    assert '"$cand" "$VOICE_CLIENT_JS" "$id" <<\'PY\'' in text


def _seat_in(path, seat_id="tce"):
    return next(s for s in json.loads(path.read_text(encoding="utf-8"))["seats"] if s["id"] == seat_id)


def test_the_installer_carries_the_read_ahead_and_leaves_the_box_one_when_the_repo_names_none(tmp_path):
    """Wait-less F13, as KM BOT's own TCE deploy carries it: the repo's readAhead replaces
    the box's whole; a repo seat that names none leaves the box's exactly as it is."""
    box = _box_seats(readAhead={"default": {"tool": "mcp__tce__tce_week"}})
    proc, out = _install(tmp_path, box)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _seat_in(out)["readAhead"] == READ_AHEAD
    assert "read ahead: added ['topic', 'video', 'week']; changed []; removed ['default']" in proc.stdout

    # Run again on what it wrote: nothing to do. A box with everything but the read-ahead
    # is not current.
    after = json.loads(out.read_text(encoding="utf-8"))
    again, second = _install(tmp_path, after, name="second.json")
    assert again.returncode == 3 and not second.exists(), again.stdout
    del after["seats"][1]["readAhead"]
    stale, third = _install(tmp_path, after, name="third.json")
    assert stale.returncode == 0, stale.stdout + stale.stderr
    assert _seat_in(third)["readAhead"] == READ_AHEAD
    assert "tools already current" in stale.stdout and "read ahead: added" in stale.stdout

    repo = json.loads(SEAT_FILE.read_text(encoding="utf-8"))
    del repo["readAhead"]
    mine = {"week": {"tool": "mcp__tce__tce_week"}}
    kept, out2 = _install(tmp_path, _box_seats(readAhead=mine), repo=repo, name="kept.json")
    assert kept.returncode == 0, kept.stdout + kept.stderr
    assert _seat_in(out2)["readAhead"] == mine and "read ahead" not in kept.stdout
    none, out3 = _install(tmp_path, _box_seats(), repo=repo, name="none.json")
    assert none.returncode == 0 and "readAhead" not in _seat_in(out3)


def test_a_read_ahead_waits_with_the_video_context(tmp_path):
    """No K1 on the box: the video context waits, so the video read-ahead waits with it
    (KM BOT's loader would leave out a read-ahead for a kind the seat has no context for)."""
    proc, out = _install(tmp_path, _box_seats(), client=_client_file(tmp_path, OLD_CLIENT))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _seat_in(out)["readAhead"] == {k: v for k, v in READ_AHEAD.items() if k != "video"}
    assert "the read-ahead for ['video'] waits with its context" in proc.stdout


PLANTED = "tok_live_9f3b"


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda ra: ["week"], "readAhead must be an object of at most 16 kinds"),
        (lambda ra: {**ra, "week": "mcp__tce__tce_week"}, "readAhead entry 1 must be an object"),
        (
            lambda ra: {**ra, "topic": {"tool": "mcp__tce__tce_briefing"}},
            "readAhead entry 2 names a tool that is not in the seat's allowedTools",
        ),
        (lambda ra: {**ra, "week": {"tool": PLANTED}}, "readAhead entry 1 names a tool that is not"),
        (
            lambda ra: {**ra, "library": {"tool": "mcp__tce__tce_week"}},
            "readAhead entry 4 names a kind the seat has no context for",
        ),
        (
            lambda ra: {**ra, "Video": {"tool": "mcp__tce__tce_week"}},
            "readAhead entry 4 has a kind that is not a short lowercase word",
        ),
        (
            lambda ra: {**ra, "topic": {"tool": "mcp__tce__tce_topic", "args": ["{id}"]}},
            "readAhead entry 2 has args that are not an object",
        ),
        (
            lambda ra: {**ra, "topic": {"tool": "mcp__tce__tce_topic", "args": {"Topic": "{id}"}}},
            "readAhead entry 2 has an arg name that is not a short word",
        ),
        (
            lambda ra: {**ra, "video": {"tool": "mcp__tce__tce_video_notes", "args": {"video": PLANTED + "{x}"}}},
            "readAhead entry 3 has an arg that is not short text",
        ),
        (
            lambda ra: {**ra, "video": {"tool": "mcp__tce__tce_video_notes", "args": {"video": 7}}},
            "readAhead entry 3 has an arg that is not short text",
        ),
    ],
)
def test_the_installer_refuses_a_read_ahead_the_voice_service_would_leave_out(tmp_path, change, why):
    """Refused like a bad tool or context: nothing written, the live seat untouched, and
    the entry named by its place, never by what it holds (a value can be a pasted key)."""
    repo = json.loads(SEAT_FILE.read_text(encoding="utf-8"))
    repo["readAhead"] = change(repo["readAhead"])
    proc, out = _install(tmp_path, _box_seats(), repo=repo)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "REFUSED, nothing written" in proc.stdout and why in proc.stdout
    assert PLANTED not in proc.stdout
    assert not out.exists()


CLIENT_SEAT_FILE = SEAT_FILE.with_name("tce-connie.json")
CLIENT_BRIEF = SEAT_FILE.with_name("tce-connie-brief.md")


def _install_client(tmp_path, box, name="client.json"):
    """The installer block for Connie's seat, as sync_seat runs it (seat id last)."""
    seats = tmp_path / "voice-seats.json"
    seats.write_text(json.dumps(box, indent=2), encoding="utf-8")
    script = tmp_path / "seat_sync.py"
    script.write_text(_installer_block(), encoding="utf-8")
    out = tmp_path / name
    client = _client_file(tmp_path, K1_CLIENT)
    proc = subprocess.run(
        [sys.executable, str(script), str(seats), str(CLIENT_SEAT_FILE), str(out), str(client), "tce-connie"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    return proc, out


def test_a_client_seat_not_on_the_box_is_skipped_never_created(tmp_path):
    """29-Oct: Connie's seat signs in to TCE as her; that entry is set up once by hand."""
    proc, out = _install_client(tmp_path, _box_seats())
    assert proc.returncode == 4, proc.stdout + proc.stderr
    assert "[voice-seat tce-connie] not on this box yet" in proc.stdout and not out.exists()


def test_a_client_seat_on_the_box_gets_its_tools_and_contexts_and_keeps_its_login(tmp_path):
    box = _box_seats()
    connie = {
        **box["seats"][1],
        "id": "tce-connie",
        "brief": "/etc/kmbot/seats/tce-connie-brief.md",
        "mcpServers": {"tce": {"command": "node", "env": {
            "TCE_API_BASE": "https://connie.example", "TCE_BASIC_USER": {"file": "/x", "key": "U"}}}},
        "allowedTools": ["mcp__tce__tce_week"],
        "contexts": {"default": "old"},
    }
    box["seats"].append(connie)
    proc, out = _install_client(tmp_path, box)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    after = json.loads(out.read_text(encoding="utf-8"))["seats"]
    mine = next(s for s in after if s["id"] == "tce-connie")
    want = json.loads(CLIENT_SEAT_FILE.read_text(encoding="utf-8"))
    assert mine["allowedTools"] == want["allowedTools"] and mine["contexts"] == want["contexts"]
    assert mine["readAhead"] == want["readAhead"] == READ_AHEAD
    assert mine["mcpServers"] == connie["mcpServers"], "her login is never touched by a deploy"
    assert after[:2] == box["seats"][:2], "the owner's tce seat and other seats are untouched"
    assert "[voice-seat tce-connie] tools 1 -> " in proc.stdout


# T-29568: the trends read is the owner's too (the trend studio is his only).
OWNER_ACTIONS = {"mcp__tce__tce_trend_action", "mcp__tce__tce_set_length", "mcp__tce__tce_trends"}


def test_only_the_owner_seat_grants_the_studio_action():
    for path in SEAT_FILE.parent.glob("tce*.json"):
        tools = json.loads(path.read_text(encoding="utf-8"))["allowedTools"]
        assert OWNER_ACTIONS.intersection(tools) == (OWNER_ACTIONS if path == SEAT_FILE else set()), path.name


def test_connies_seat_has_the_shared_tools_in_her_words():
    """Every Talk feature works for her (Ziv, 29-Oct): the same tools as the tce seat, and
    nothing in her seat speaks of a "he" or of Ziv."""
    owner = json.loads(SEAT_FILE.read_text(encoding="utf-8"))
    connie = json.loads(CLIENT_SEAT_FILE.read_text(encoding="utf-8"))
    assert connie["allowedTools"] == [t for t in owner["allowedTools"] if t not in OWNER_ACTIONS]
    assert set(connie["contexts"]) == set(owner["contexts"]) and "week" in connie["contexts"]
    assert all(len(text) <= 2000 for text in connie["contexts"].values())
    he = re.compile(r"\b(he|his|him|Ziv)\b")
    assert not [k for k, text in connie["contexts"].items() if he.search(text)]
    brief = CLIENT_BRIEF.read_text(encoding="utf-8")
    assert "Connie" in brief and not he.search(brief)
    assert "laugh" in brief  # her laughs stay in (29-Oct)


CLIENT_SEATS = {"tce-connie": "Connie", "tce-matan": "Matan", "tce-brant": "Brant", "tce-tim": "Tim",
                "tce-chris": "Chris", "tce-malki": "Malki", "tce-joanne": "Joanne", "tce-elad": "Elad"}


@pytest.mark.parametrize(("seat_id", "person"), sorted(CLIENT_SEATS.items()))
def test_every_client_seat_has_shared_tools_and_its_own_brief(seat_id, person):
    """Ziv, 29-Oct: "everyone that got TCE from me need the talk to feature". Each client
    login's seat holds the shared tools, and its brief is about that person."""
    owner = json.loads(SEAT_FILE.read_text(encoding="utf-8"))
    seat = json.loads(SEAT_FILE.with_name(f"{seat_id}.json").read_text(encoding="utf-8"))
    assert seat["allowedTools"] == [t for t in owner["allowedTools"] if t not in OWNER_ACTIONS]
    assert set(seat["contexts"]) == set(owner["contexts"])
    assert all(len(text) <= 2000 for text in seat["contexts"].values())
    brief = SEAT_FILE.with_name(f"{seat_id}-brief.md").read_text(encoding="utf-8")
    assert person in brief and "Ziv" not in brief and "laughs stay in" in brief
    assert "never say where TCE runs or who else uses it" in brief


def test_the_installer_refuses_a_seat_file_with_no_tce_seat(tmp_path):
    box = _box_seats()
    box["seats"] = box["seats"][:1]
    proc, out = _install(tmp_path, box)
    assert proc.returncode == 2 and "no tce seat" in proc.stdout and not out.exists()


def test_the_installers_last_check_is_km_bots_own_module(tmp_path):
    """Before the new file replaces the live one, the voice service's own loader reads it."""
    mod = _kmbot("bin/kmbot-voice-seats.mjs")
    text = INSTALLER.read_text(encoding="utf-8")
    check = text[
        text.index("NODE_CHECK='") + len("NODE_CHECK='") : text.index(
            "\n'\n", text.index("NODE_CHECK='")
        )
    ]
    proc, good = _install(tmp_path, _box_seats())
    assert proc.returncode == 0, proc.stdout
    bad = tmp_path / "bad.json"
    broken = json.loads(good.read_text(encoding="utf-8"))
    broken["seats"][1]["contexts"]["Video"] = "x"
    bad.write_text(json.dumps(broken), encoding="utf-8")

    def verdict(path):
        return subprocess.run(
            ["node", "--input-type=module", "-e", check, str(mod), str(path)],
            capture_output=True,
            text=True,
            timeout=60,
            encoding="utf-8",
        )

    ok, refused, missing = verdict(good), verdict(bad), verdict(tmp_path / "nope.json")
    assert ok.returncode == 0, ok.stdout + ok.stderr
    expected_count = len(json.loads(SEAT_FILE.read_text(encoding="utf-8"))["allowedTools"])
    assert f"{expected_count} tools" in ok.stdout and "video" in ok.stdout
    assert refused.returncode == 2 and "would leave out the tce seat" in refused.stdout
    assert missing.returncode == 2, "a file it cannot read never goes live"


def test_the_installers_last_check_refuses_a_read_ahead_km_bots_loader_leaves_out(tmp_path):
    mod = _kmbot("bin/kmbot-voice-seats.mjs")
    if "readAheadPlan" not in mod.read_text(encoding="utf-8"):
        pytest.skip("the KM BOT beside this checkout has no read-ahead yet")
    text = INSTALLER.read_text(encoding="utf-8")
    start = text.index("NODE_CHECK='") + len("NODE_CHECK='")
    check = text[start : text.index("\n'\n", start)]
    proc, good = _install(tmp_path, _box_seats())
    assert proc.returncode == 0, proc.stdout
    bad = tmp_path / "bad.json"
    broken = json.loads(good.read_text(encoding="utf-8"))
    broken["seats"][1]["readAhead"]["topic"]["tool"] = "mcp__tce__tce_briefing"
    bad.write_text(json.dumps(broken), encoding="utf-8")

    def verdict(path):
        return subprocess.run(
            ["node", "--input-type=module", "-e", check, str(mod), str(path)],
            capture_output=True,
            text=True,
            timeout=60,
            encoding="utf-8",
        )

    ok, refused = verdict(good), verdict(bad)
    assert ok.returncode == 0 and "reads ahead week, topic, video" in ok.stdout, ok.stdout + ok.stderr
    assert refused.returncode == 2 and "leave out the read-ahead for topic" in refused.stdout


# ------------------------------------------- a scripted call on the real routes
#
# The sheet opens the sitting, pins the paused second and saves his words; the brain's
# tools then read the moment, save the reading, read every note back and make it, all
# answered by the real TCE routes on the test database. Nothing renders: the batch is
# replaced by a recorder, as the batch has its own tests.


@pytest.fixture
async def video_call(editorial_sessionmaker, monkeypatch, tmp_path):
    if shutil.which("node") is None:  # pragma: no cover
        pytest.skip("node is not installed")
    import httpx
    from fastapi import FastAPI
    from pydantic import SecretStr

    from tce.api.routers import editorial as editorial_router
    from tce.api.routers import editorial_workspace as workspace_router
    from tce.api.routers import production as prod
    from tce.db.session import get_db
    from tce.settings import settings
    from tests.unit.test_talk_to_editor import KEY, render_once, seed

    sm = editorial_sessionmaker
    monkeypatch.setattr(settings, "private_access_key", SecretStr(KEY))
    monkeypatch.setattr(settings, "editor_default_workspace_id", "")
    monkeypatch.setattr(prod, "session_factory", lambda: sm)

    async def fake_render_edit(src, keep, out, **_kw):
        Path(out).write_bytes(b"edited")
        return Path(out)

    async def fake_size(_src):
        return (1080, 1920)

    monkeypatch.setattr(prod.media, "render_edit", fake_render_edit)
    monkeypatch.setattr(prod.media, "probe_video_size", fake_size)
    monkeypatch.setattr(prod.wordbox, "usable", lambda *_a, **_k: False)
    started: list[uuid.UUID] = []
    monkeypatch.setattr(prod, "start_talk_session", lambda sid, ws_: started.append(sid))

    ws, uid = await seed(sm, tmp_path)
    row = await render_once(sm, ws, uid)
    assert row.status == "edited" and row.render_ref

    app = FastAPI()
    app.include_router(workspace_router.router, prefix="/api/v1")
    app.include_router(workspace_router.production_router, prefix="/api/v1")
    app.include_router(prod.router, prefix="/api/v1")
    app.dependency_overrides[editorial_router.get_editorial_sessionmaker] = lambda: sm

    async def _db():
        async with sm() as s:
            yield s
            await s.commit()

    app.dependency_overrides[get_db] = _db
    script = ROOT / f"_voice_bridge_{uuid.uuid4().hex[:8]}.mjs"
    script.write_text(BRIDGE, encoding="utf-8")
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("TCE_VOICE_CALL_ID", "KMBOT_VOICE_SESSION", "TCE_VOICE_STATE_DIR",
                     "TCE_REHEARSAL")
    }
    proc = await asyncio.create_subprocess_exec(
        "node",
        str(script),
        cwd=str(ROOT),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
        limit=2**24,
    )
    try:
        ready = json.loads(await asyncio.wait_for(proc.stdout.readline(), 60))
        assert ready["type"] == "ready", ready
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {KEY}", "X-Workspace-Id": str(ws)},
        ) as http:
            world = Live(http, proc)
            world.sm, world.ws, world.uid, world.row, world.started = sm, ws, uid, row, started
            yield world
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        script.unlink(missing_ok=True)


async def _sittings(world):
    from sqlalchemy import select

    from tce.models.editorial_workspace import EditingRequest, EditSession

    async with world.sm() as s:
        sittings = list(
            (
                await s.execute(select(EditSession).where(EditSession.upload_id == world.uid))
            ).scalars()
        )
        notes = list(
            (
                await s.execute(select(EditingRequest).where(EditingRequest.upload_id == world.uid))
            ).scalars()
        )
    return sittings, notes


async def test_live_a_scripted_note_call_pins_reads_saves_reads_back_and_makes_it_once(video_call):
    from tce.production import autoedit

    world = video_call
    uid = str(world.uid)

    # Before his sheet is open, the brain finds nothing, and opens nothing.
    nothing, _ = await world.tool("tce_video_moment", video=uid)
    assert "No notes are open" in nothing
    assert await _sittings(world) == ([], [])

    # The sheet: open the sitting, pin the paused second, save his words.
    opened = (await world.http.post(f"/api/v1/production/recordings/{uid}/talk")).json()
    sid = opened["session_id"]
    pin = await world.http.post(
        f"/api/v1/production/talk/{sid}/notes",
        json={"edit_s": 2.0, "render_ref": world.row.render_ref, "by": "voice"},
    )
    assert pin.status_code == 200, pin.text
    nid = pin.json()["note_id"]
    heard = "the pause after smart drags on, tighten it"
    assert (
        await world.http.patch(f"/api/v1/production/talk/{sid}/notes/{nid}", json={"heard": heard})
    ).status_code == 200

    # The brain: the moment (with his rules), the reading, said back naming the time.
    moment, data = await world.tool("tce_video_moment", video=f"video:{uid}")
    assert moment.startswith('Note at 0:02 on "Call them after the service"'), moment
    assert f'He said: "{heard}".' in moment and "in the edit]" in moment
    assert data["note"]["id"] == nid and data["rules"] == autoedit.editor_skill()
    reading = "At 0:02 you want the pause after smart shorter."
    said, _ = await world.tool("tce_video_note", note=nid, understood=reading)
    assert (
        said
        == "At 0:02: you want the pause after smart shorter. "
        "Saved; nothing changes until you say make it."
    )
    # Live hands the same words over twice: the same note, never a second one.
    again, _ = await world.tool("tce_video_note", note=nid, understood=reading)
    assert again == said
    sittings, notes = await _sittings(world)
    assert len(sittings) == 1 and [(n.id, n.state, n.request, n.understood) for n in notes] == [
        (uuid.UUID(nid), "held", heard, "you want the pause after smart shorter")
    ]
    assert world.started == [], "a note never renders"

    # "That's all, make it": the read-back and its check code, then his yes.
    listed, _ = await world.tool("tce_video_notes", video=uid)
    assert "at 0:02: you want the pause after smart shorter (saved, waiting for make it)" in listed
    back, rb = await world.tool("tce_video_make", video=uid)
    assert '"1 note: at 0:02: you want the pause after smart shorter. One re-render."' in back
    assert world.started == [] and rb["made"] is False
    wrong, _ = await world.tool("tce_video_make", video=uid, confirmed=True, check="000000000000")
    assert "changed since you read them back" in wrong and world.started == []
    made, _ = await world.tool("tce_video_make", video=uid, confirmed=True, check=rb["check"])
    assert made.startswith(
        'Making the new version of "Call them after the service" from 1 note now'
    ), made
    assert world.started == [uuid.UUID(sid)], "one job, started once"
    sittings, _ = await _sittings(world)
    assert sittings[0].state == "thinking" and sittings[0].result["by"] == "voice"
    assert sittings[0].result["notes"] == [nid]

    jobs, _ = await world.tool("tce_jobs")
    assert jobs == (
        'The new version for "Call them after the service" is still being made '
        "(Reading your 1 note on the subscription)."
    )
    # New notes wait until it is made.
    busy, _ = await world.tool("tce_video_moment", video=uid)
    assert "being made into a new version right now" in busy


async def test_live_every_hold_is_pinned_and_his_spoken_instructions_make_one_version_of_his_notes(video_call):
    """1-Oct final review, scripted the way the sheet really works: EVERY hold is pinned
    and saved, including "no, I meant...", "scratch that", "that's all, make it" and the
    yes. Before, the yes changed the check code each time (Make never started), the
    correction hold took the next note's reading, and "make it" went to the batch."""
    world = video_call
    uid = str(world.uid)
    opened = (await world.http.post(f"/api/v1/production/recordings/{uid}/talk")).json()
    sid = opened["session_id"]

    async def hold(edit_s: float, words: str) -> str:
        # The sheet: the pin at the press, his words saved when the voice flushes them,
        # which is when Live hands them to the brain (before the brain's turn).
        pin = await world.http.post(
            f"/api/v1/production/talk/{sid}/notes",
            json={"edit_s": edit_s, "render_ref": world.row.render_ref, "by": "voice"},
        )
        assert pin.status_code == 200, pin.text
        nid = pin.json()["note_id"]
        saved = await world.http.patch(f"/api/v1/production/talk/{sid}/notes/{nid}", json={"heard": words})
        assert saved.status_code == 200, saved.text
        return nid

    first_words = "the pause after smart drags on, tighten it"
    first = await hold(2.0, first_words)
    m, data = await world.tool("tce_video_moment", video=uid, said=first_words)
    assert data["note"]["id"] == first, m
    await world.tool("tce_video_note", note=first, understood="you want the pause after smart shorter")

    correction = await hold(2.1, "no, I meant the pause before smart")
    fixed, _ = await world.tool(
        "tce_video_note", note=first, understood="you want the pause before smart shorter",
        correcting=True, said="no, I meant the pause before smart",
    )
    assert fixed.startswith("At 0:02: you want the pause before smart shorter."), fixed

    # The next note is read at its own second, never at the correction's.
    last_words = "cut the last two words"
    last = await hold(5.0, last_words)
    m, data = await world.tool("tce_video_moment", video=uid, said=last_words)
    assert data["note"]["id"] == last and data["at"]["clock"] == "0:05", m
    await world.tool("tce_video_note", note=last, understood="you want the last two words cut")
    scratch = await hold(5.1, "scratch that")
    await world.tool("tce_video_note", note=last, drop=True, said="scratch that")

    make_it = await hold(5.2, "That's all, make it.")
    back, rb = await world.tool("tce_video_make", video=uid, said="that's all, make it")
    assert '"1 note: at 0:02: you want the pause before smart shorter. One re-render."' in back, back
    yes = await hold(5.2, "Yes.")
    made, _ = await world.tool("tce_video_make", video=uid, confirmed=True, check=rb["check"], said="yes")
    assert made.startswith('Making the new version of "Call them after the service" from 1 note now'), made
    assert world.started == [uuid.UUID(sid)], "one job, started on the first yes"

    sittings, notes = await _sittings(world)
    assert sittings[0].state == "thinking" and sittings[0].result["notes"] == [first]
    state = {str(n.id): n.state for n in notes}
    assert state == {
        first: "held", correction: "rejected", last: "rejected", scratch: "rejected",
        make_it: "rejected", yes: "rejected",
    }, state
    instructions = {str(n.id) for n in notes if (n.result or {}).get("command")}
    assert instructions == {correction, scratch, make_it, yes}


def test_find_ideas_passes_a_performers_lane_types():
    """5-Oct: "research 3 clip ideas" reaches the API as magic_clip, not "any"."""
    out = run({
        "steps": [step("tce_find_ideas", count=3, type="magic_clip"),
                  step("tce_find_ideas", count=2, type="behind_scenes"),
                  step("tce_find_ideas", count=1, type="trend_reaction")],
        "responses": {
            "POST /editorial/idea-research": {"ok": True, "status": 202, "data": {"run_id": RUN}},
        },
    })
    bodies = [s["body"]["type"] for s in out["sent"] if s["key"] == "POST /editorial/idea-research"]
    assert bodies == ["magic_clip", "behind_scenes", "trend_reaction"]
    assert "3 new clip topics" in out["texts"][0] and "clips" in out["texts"][0]
    assert "magic_clip" not in out["texts"][0]
    assert "story seeds" in out["texts"][1]
    assert "1 new trend topic" in out["texts"][2]


def test_find_ideas_passes_a_sales_coachs_lane_types():
    """29-Oct (Connie on her own call): her lanes reached the API only as "any" or "news"."""
    out = run({
        "steps": [step("tce_find_ideas", count=3, type="from_teaching"),
                  step("tce_find_ideas", count=2, type="practice_room"),
                  step("tce_find_ideas", count=1, type="in_the_wild")],
        "responses": {
            "POST /editorial/idea-research": {"ok": True, "status": 202, "data": {"run_id": RUN}},
        },
    })
    bodies = [s["body"]["type"] for s in out["sent"] if s["key"] == "POST /editorial/idea-research"]
    assert bodies == ["from_teaching", "practice_room", "in_the_wild"]
    assert "3 new teaching topics from your teaching" in out["texts"][0]
    assert "from your practice room" in out["texts"][1]
    assert "1 new negotiation topic" in out["texts"][2]
    assert not any("_" in t.split(".")[0] for t in out["texts"])


def test_find_ideas_passes_a_florist_coachs_lane_types():
    """03-Nov (Tim): his three lanes reach the API by name, and the spoken line says them plainly."""
    out = run({
        "steps": [step("tce_find_ideas", count=3, type="from_my_courses"),
                  step("tce_find_ideas", count=2, type="coaching_room"),
                  step("tce_find_ideas", count=1, type="smart_ideas")],
        "responses": {
            "POST /editorial/idea-research": {"ok": True, "status": 202, "data": {"run_id": RUN}},
        },
    })
    bodies = [s["body"]["type"] for s in out["sent"] if s["key"] == "POST /editorial/idea-research"]
    assert bodies == ["from_my_courses", "coaching_room", "smart_ideas"]
    assert "3 new course topics from your courses" in out["texts"][0]
    assert "from your coaching prompts" in out["texts"][1]
    assert "1 new smart idea topic" in out["texts"][2]
    assert not any("_" in t.split(".")[0] for t in out["texts"])


def test_find_ideas_passes_a_clown_poets_lane_types():
    """05-Nov (Chris): his three lanes reach the API by name, and the spoken line says them plainly."""
    out = run({
        "steps": [step("tce_find_ideas", count=3, type="typewriter_poetry"),
                  step("tce_find_ideas", count=2, type="parent_artist"),
                  step("tce_find_ideas", count=1, type="creative_life")],
        "responses": {
            "POST /editorial/idea-research": {"ok": True, "status": 202, "data": {"run_id": RUN}},
        },
    })
    bodies = [s["body"]["type"] for s in out["sent"] if s["key"] == "POST /editorial/idea-research"]
    assert bodies == ["typewriter_poetry", "parent_artist", "creative_life"]
    assert "3 new typewriter poetry topics from your typewriter and poem pages" in out["texts"][0]
    assert "from your parent and artist prompts" in out["texts"][1]
    assert "1 new creative life topic" in out["texts"][2]
    assert not any("_" in t.split(".")[0] for t in out["texts"])


def test_find_ideas_passes_a_reset_coachs_lane_types():
    """17-Dec (Elad): his three pillars reach the API by name, and the spoken line says them plainly."""
    out = run({
        "steps": [step("tce_find_ideas", count=3, type="tasty_enough"),
                  step("tce_find_ideas", count=2, type="consistency"),
                  step("tce_find_ideas", count=1, type="hidden_calories")],
        "responses": {
            "POST /editorial/idea-research": {"ok": True, "status": 202, "data": {"run_id": RUN}},
        },
    })
    bodies = [s["body"]["type"] for s in out["sent"] if s["key"] == "POST /editorial/idea-research"]
    assert bodies == ["tasty_enough", "consistency", "hidden_calories"]
    assert "3 new plate topics from your food and nutrition pages" in out["texts"][0]
    assert "from your consistency prompts" in out["texts"][1]
    assert "1 new hidden calories topic" in out["texts"][2]
    assert not any("_" in t.split(".")[0] for t in out["texts"])


def test_find_ideas_passes_a_wedding_coachs_lane_types():
    """06-Nov (demo creator): her three lanes reach the API by name, and the spoken line says them plainly."""
    out = run({
        "steps": [step("tce_find_ideas", count=3, type="party_craft"),
                  step("tce_find_ideas", count=2, type="dance_floor_stories"),
                  step("tce_find_ideas", count=1, type="wedding_news")],
        "responses": {
            "POST /editorial/idea-research": {"ok": True, "status": 202, "data": {"run_id": RUN}},
        },
    })
    bodies = [s["body"]["type"] for s in out["sent"] if s["key"] == "POST /editorial/idea-research"]
    assert bodies == ["party_craft", "dance_floor_stories", "wedding_news"]
    assert "3 new party craft topics from your party craft pages" in out["texts"][0]
    assert "from your dance floor prompts" in out["texts"][1]
    assert "1 new wedding news topic" in out["texts"][2]
    assert not any("_" in t.split(".")[0] for t in out["texts"])


def test_find_ideas_passes_a_home_advisers_pillars():
    """17-Dec: her three pillars reach the API by name, and the spoken line says them plainly."""
    out = run({
        "steps": [step("tce_find_ideas", count=3, type="family_decision"),
                  step("tce_find_ideas", count=2, type="after_the_keys")],
        "responses": {
            "POST /editorial/idea-research": {"ok": True, "status": 202, "data": {"run_id": RUN}},
        },
    })
    bodies = [s["body"]["type"] for s in out["sent"] if s["key"] == "POST /editorial/idea-research"]
    assert bodies == ["family_decision", "after_the_keys"]
    assert "3 new family decision topics from your pillar" in out["texts"][0]
    assert "2 new after the keys topics from your pillar" in out["texts"][1]


# 15-Oct (T-11694): "what did you get, what are you going to do overall" on the
# 13-Oct call had nothing to answer from: every video tool read only his notes.

PLAN_VID = "a953792f-0000-4000-8000-000000000001"


def _plan_talk(live=None, held=None):
    return {"ok": True, "status": 200, "data": {
        "upload_id": PLAN_VID, "title": "Nobody opens the report", "status": "edited",
        "check": None, "held": held, "live": live, "made": None}}


def test_the_plan_says_the_length_the_cuts_and_his_waiting_notes():
    upload = {"ok": True, "status": 200, "data": {
        "duration_s": 252.4, "status": "edited", "status_detail": "Edited",
        "edit_plan": {
            "keep": [[0.0, 60.0], [70.0, 130.0], [140.0, 190.0]],
            "stats": {"kept_seconds": 170.0},
            "dropped": [
                {"start": 60, "end": 70, "text": "no wait let me say that again", "reason": "retake"},
                {"start": 130, "end": 140, "text": "so um", "reason": "false_start"},
                {"start": 190, "end": 191, "text": "", "reason": "pause"},
                {"start": 192, "end": 193, "text": "", "reason": "pause"},
            ],
            "meaning_check": {"status": "ok", "issues": []},
        }}}
    live = {"session_id": "s1", "state": "open", "notes": [
        {"id": "n1", "where": "at 0:38", "understood": "cut the cough", "state": "held"},
        {"id": "n2", "where": "at 1:10", "understood": "x", "state": "rejected"}]}
    out = run({"steps": [step("tce_video_plan", video=PLAN_VID)], "responses": {
        "GET /production/recordings/": _plan_talk(live=live),
        f"GET /production/uploads/{PLAN_VID}": upload}})
    text = out["texts"][0]
    assert "You got 4:12 of video; your edit keeps 2:50 of it, in 3 pieces." in text
    assert "1 retakes, 1 false starts, 2 pauses shortened to a breath" in text
    assert '"no wait let me say that again"' in text
    assert "Nothing you cut changes what he means." in text
    assert "1 note from him is saved and waiting for make it" in text
    assert [s["key"] for s in out["sent"]] == [
        f"GET /production/recordings/{PLAN_VID}/talk", f"GET /production/uploads/{PLAN_VID}"]
    assert "tce_video_plan" in out["descs"] and "summarise" in out["descs"]["tce_video_plan"]


def test_a_video_with_no_plan_and_a_held_cut_say_so():
    none = {"ok": True, "status": 200, "data": {
        "duration_s": 30, "status": "transcribing", "status_detail": "Transcribing the audio", "edit_plan": None}}
    out = run({"steps": [step("tce_video_plan", video=PLAN_VID)], "responses": {
        "GET /production/recordings/": _plan_talk(), f"GET /production/uploads/{PLAN_VID}": none}})
    assert out["texts"][0] == 'There is no edit plan on "Nobody opens the report" yet: Transcribing the audio.'
    blocked = {"ok": True, "status": 200, "data": {"duration_s": 40, "edit_plan": {
        "keep": [[0, 30]], "dropped": [],
        "meaning_check": {"status": "blocked", "issues": [{"detail": "a cut drops a not"}]}}}}
    out = run({"steps": [step("tce_video_plan", video=PLAN_VID)], "responses": {
        "GET /production/recordings/": _plan_talk(held="a cut drops a not"), f"GET /production/uploads/{PLAN_VID}": blocked}})
    text = out["texts"][0]
    assert "holding the cut because it could change what he means: a cut drops a not." in text
    assert "Your own check is holding this edit" in text


# 18-Oct (T-13809): a first cut the meaning check blocked has no edit to give notes on;
# Jennifer settles it on the call.

_HOLD = {"sentence": 'At 0:33 you said "Few clicks came in, no leads." The script says "A few clicks came in." '
                     "Keep what you said, or use the script line?", "can_use_script": True}


def _hold_talk(hold=_HOLD):
    return {"ok": True, "status": 200, "data": {
        "upload_id": PLAN_VID, "title": "Nobody opens the report", "status": "needs_review",
        "check": None, "held": None, "meaning_hold": hold, "live": None, "made": None}}


def test_settle_hold_with_no_choice_only_reads_the_question_back():
    out = run({"steps": [step("tce_video_settle_hold", video=PLAN_VID)], "responses": {
        "GET /production/recordings/": _hold_talk()}})
    assert "At 0:33 you said" in out["texts"][0] and "keep what he said, or use the script line" in out["texts"][0]
    assert [s["key"] for s in out["sent"]] == [f"GET /production/recordings/{PLAN_VID}/talk"]


def test_settle_hold_posts_his_choice_and_a_video_with_no_hold_changes_nothing():
    out = run({"steps": [step("tce_video_settle_hold", video=PLAN_VID, choice="keep_mine")], "responses": {
        "GET /production/recordings/": _hold_talk(),
        f"POST /production/uploads/{PLAN_VID}/meaning-hold": {"ok": True, "status": 202, "data": {}}}})
    assert "what he said stays" in out["texts"][0]
    posts = [s for s in out["sent"] if s["key"].startswith("POST ")]
    assert len(posts) == 1 and posts[0]["body"] == {"choice": "keep_mine"}
    out = run({"steps": [step("tce_video_settle_hold", video=PLAN_VID, choice="keep_mine")], "responses": {
        "GET /production/recordings/": _hold_talk(hold=None)}})
    assert "not waiting on a choice" in out["texts"][0] and "Nothing was changed" in out["texts"][0]
    assert not [s for s in out["sent"] if s["key"].startswith("POST ")]


def test_week_workshop_reads_unsaved_formats_and_source_lanes():
    result = run({
        "steps": [{"tool": "tce_week", "args": {"workshop": True}}],
        "responses": {
            "GET /editorial/today": {"ok": True, "data": {"week": {"primary_slots": 12}}},
            "GET /editorial/topics?filter=best": {"ok": True, "data": {"topics": []}},
            "GET /editorial/topics?filter=software": {"ok": True, "data": {"topics": [
                {"candidate_id": CID, "title": "Show the lesson access check", "big_idea": "Compare access before moving a student."},
                {"candidate_id": CS, "title": "Parked", "decision": "discuss"},
            ]}},
            "GET /editorial/topics?filter=news": {"ok": True, "data": {"topics": []}},
            "GET /hooks/workshop": {"ok": True, "data": {"formats": [{"name": "Blind comparison"}],
                                                       "openings": [], "signals": []}},
        },
    })
    seen = result["seen"][0]
    assert "Blind comparison" in seen and "Show the lesson access check" in seen
    assert "Compare access before moving a student" in seen and "Parked" not in seen
    assert all(request["key"].startswith("GET ") for request in result["sent"])


def test_week_workshop_provides_unassigned_copy_topics_for_voice_planning():
    result = run({
        "steps": [step("tce_week", workshop=True)],
        "responses": {
            "GET /editorial/today": {"ok": True, "data": {"week": {"primary_slots": 10}}},
            "GET /editorial/topics?filter=copy": {"ok": True, "data": {"topics": [
                {"candidate_id": CID, "title": "Shortening copy can turn usually into a promise",
                 "big_idea": "Show the two versions of a guarantee.", "source_category_label": "From my calls"},
                {"candidate_id": CS, "title": "Saved for later", "decision": "later"},
            ]}},
            "GET /editorial/topics?filter=news": {"ok": True, "data": {"topics": [
                {"candidate_id": "first", "news_kind": "ai", "title": "A dated AI release"},
                {"candidate_id": "second", "news_kind": "ai", "title": "Expired", "freshness_note": "Went stale on Monday"},
                {"candidate_id": "third", "news_kind": "software", "title": "Ordinary software update"},
            ]}},
            "GET /hooks/workshop": {"ok": True, "data": {"formats": [], "signals": [], "openings": [],
                "primary_announcements": [{"title": "A stable release", "date": "2026-12-04"}]}},
        },
    })
    workshop = json.loads(result["seen"][0])["data"]["workshop"]
    assert [topic["candidate_id"] for topic in workshop["copy"]] == [CID]
    assert workshop["copy"][0]["source_category_label"] == "From my calls"
    assert [topic["title"] for topic in workshop["news"]] == ["A dated AI release"]
    assert workshop["studio"]["primary_announcements"][0]["date"] == "2026-12-04"
    assert all(request["key"].startswith("GET ") for request in result["sent"])


def test_requested_week_preserves_public_evidence_for_saved_news():
    source = {"publisher": "Google Workspace release notes", "date": "2026-12-03",
              "url": "https://workspaceupdates.googleblog.com/2026/12/meet-video-recaps.html"}
    result = run({"steps": [step("tce_week", workshop=True, mix={"build": 0, "copy": 0, "news": 2}),
                            step("tce_topic", topic=CID)], "responses": {
        "GET /editorial/voice/topic": {"ok": True, "data": {"status": "found",
            "topic": {**TOPIC, "news_source": source, "decision_pack": {"evidence": ["Mentioned again on December 4."]}}}},
        "GET /editorial/today": {"ok": True, "data": {"week": {"primary_slots": 12}}},
        "GET /editorial/topics?filter=news": {"ok": True, "data": {"topics": [
            {"candidate_id": "parked-story", "news_kind": "ai", "title": "Reworded previously parked story",
             "news_source": {**source, "url": "https://workspaceupdates.googleblog.com/previous-story"},
             "news_story_parked": True},
            {"candidate_id": CID, "news_kind": "ai", "title": "Watch a meeting recap", "news_source": source,
             "private_notes": "never repeat the private digest"},
            {"candidate_id": CS, "news_kind": "ai", "title": "An older story awaiting a primary source"},
        ]}},
    }})
    workshop = json.loads(result["seen"][0])["data"]["workshop"]
    assert workshop["news"][0]["news_source"] == source
    verified, legacy = workshop["draft"]["ideas"]
    assert verified["id"] == CID and verified["state"] == "topic"
    assert {key: verified[key] for key in source} == source
    assert "Watch a meeting recap" in result["texts"][0] and source["publisher"] in result["texts"][0]
    assert source["date"] in result["texts"][0]
    assert all(key not in legacy for key in source)
    assert "never repeat the private digest" not in result["seen"][0]
    assert "Reworded previously parked story" not in result["seen"][0]
    assert source["publisher"] in result["texts"][1] and source["date"] in result["texts"][1]
    assert source["url"] in result["texts"][1]


def test_requested_week_is_numbered_unique_and_prefers_demonstrable_builds():
    def topics(prefix, count, **fields):
        return [{"candidate_id": f"{prefix}-{i}", "title": f"{prefix} {i}", **fields} for i in range(count)]
    result = run({"steps": [step("tce_week", workshop=True, mix={"build": 4, "copy": 4, "news": 4})], "responses": {
        "GET /editorial/today": {"ok": True, "data": {"week": {"primary_slots": 10}}},
        "GET /editorial/topics?filter=copy": {"ok": True, "data": {"topics": topics("copy", 4)}},
        "GET /editorial/topics?filter=software": {"ok": True, "data": {"topics": topics("generic-coaching", 6)}},
        "GET /editorial/topics?filter=news": {"ok": True, "data": {"topics": topics("news", 2, news_kind="ai")}},
        "GET /hooks/workshop": {"ok": True, "data": {
            "build_demos": [{"moment_id": f"build-{i}", "product": f"Product {i}", "behavior": "Shows the changed screen."}
                            for i in range(4)],
            "primary_announcements": [{"url": f"https://example.org/change-{i}", "title": f"Official AI change {i}",
                                       "date": "2026-12-04"} for i in range(2)]}},
    }})
    plan = json.loads(result["seen"][0])["data"]["workshop"]["draft"]
    assert [row["number"] for row in plan["ideas"]] == list(range(1, 13))
    assert [row["subject"] for row in plan["ideas"]] == ["build"] * 4 + ["copy"] * 4 + ["news"] * 4
    assert all("generic-coaching" not in row["title"] for row in plan["ideas"])
    assert plan["ideas"][-1]["state"] == "proposed experiment"
    assert plan["missing"] == {"build": 0, "copy": 0, "news": 0}
    assert all(request["key"].startswith("GET ") for request in result["sent"])


def test_owner_week_does_not_present_a_login_code_as_the_code_review_queue():
    result = run({"steps": [step("tce_week"), step("tce_week", subject="code")], "responses": {
        "GET /editorial/today": {"ok": True, "data": {"week": {"source_counts": {"builds": 2}}}},
        "GET /editorial/topics?filter=best": {"ok": True, "data": {"total": 87, "topics": [
            {"candidate_id": CS, "title": "Use an email code to recover your account", "lane_label": "Build"}]}},
        "GET /editorial/topics?filter=software": {"ok": True, "data": {"filter": "software", "total": 2, "topics": [
            {"candidate_id": CID, "title": "Point at a button on the live page",
             "big_idea": "Mark the live button, then take the screenshot.",
             "source_category_label": "From my builds", "solution_label": "Feature Pointer"},
            {"candidate_id": "22222222-2222-3333-4444-555555555555", "title": "Find a page you visited yesterday",
             "source_category_label": "From my builds"}]}},
    }})
    default, focused = [json.loads(item)["data"] for item in result["seen"]]
    assert default["code_review"]["topics"][0]["candidate_id"] == CID
    assert "Point at a button" in result["texts"][0]
    assert focused["code_review"]["topics"][0]["candidate_id"] == CID
    assert focused["code_review"]["saved_total"] == 2
    assert "email code" not in result["seen"][1]
    assert "Mark the live button" in result["texts"][1]
    assert "From my builds" in result["texts"][1]
    assert "one at a time" in result["texts"][1].lower()
    assert all(request["key"].startswith("GET ") for request in result["sent"])


@pytest.mark.parametrize(("stock", "saved_total"), [
    ({"ok": True, "data": {"filter": "software", "topics": [], "total": 0}}, 0),
    ({"ok": False, "status": 503}, None),
])
def test_code_review_offers_an_actual_demo_without_making_it_a_saved_candidate(stock, saved_total):
    result = run({"steps": [step("tce_week", subject="code")], "responses": {
        "GET /editorial/topics?filter=software": stock,
        "GET /hooks/workshop": {"ok": True, "data": {"build_demos": [
            {"moment_id": CS, "product": "Feature Pointer", "behavior": "Marks the live button before taking a screenshot.",
             "public_url": "https://example.com/feature-pointer"}]}},
    }})
    review = json.loads(result["seen"][0])["data"]["code_review"]
    assert review["saved_total"] == saved_total and not review["topics"]
    assert review["proposals"][0]["moment_id"] == CS
    assert "candidate_id" not in review["proposals"][0]
    assert "proposed demo" in result["texts"][0].lower()
    assert "Marks the live button" in result["texts"][0]
    assert ("unavailable" in result["texts"][0].lower()) == (saved_total is None)
    assert all(request["key"].startswith("GET ") for request in result["sent"])


def test_done_build_research_keeps_candidate_ids_for_one_by_one_feedback():
    result = run({"steps": [step("tce_find_ideas", count=2, type="build"), step("tce_jobs")], "responses": {
        "POST /editorial/idea-research": {"ok": True, "status": 202, "data": {"run_id": RUN}},
        f"GET /editorial/idea-runs/{RUN}": {"ok": True, "data": {"state": "done", "said": "Two topics are saved.",
            "result": {"kind": "build", "ideas": [
                {"candidate_id": CID, "title": "Mark the button before taking the screenshot"},
                {"candidate_id": CS, "title": "Test the change before routing live calls"}]}}},
    }})
    job = json.loads(result["seen"][1])["data"]["jobs"][0]
    assert job["ideas"][0]["candidate_id"] == CID and job["ideas"][1]["candidate_id"] == CS
    assert "Open the first saved topic" in result["texts"][1]


def test_while_reviewing_code_a_news_job_does_not_interrupt_or_consume_the_next_build():
    news_run = "22222222-3333-4444-5555-666666666666"
    result = run({"steps": [step("tce_find_ideas", type="news"), step("tce_find_ideas", type="build"),
                            step("tce_jobs", idea_type="build"), step("tce_jobs", new_only=True)], "responses": {
        "POST /editorial/idea-research": [{"ok": True, "data": {"run_id": news_run}},
                                          {"ok": True, "data": {"run_id": RUN}}],
        f"GET /editorial/idea-runs/{RUN}": {"ok": True, "data": {"state": "done",
            "said": "Found a build.", "result": {"kind": "build", "ideas": [{"candidate_id": CID, "title": "The live page pointer"}]}}},
        f"GET /editorial/idea-runs/{news_run}": {"ok": True, "data": {"state": "done",
            "said": "Found news.", "result": {"kind": "news", "ideas": [{"candidate_id": CS, "title": "A news launch"}]}}},
    }})
    assert "Found a build" in result["texts"][2] and "Found news" not in result["texts"][2]
    assert "Found news" in result["texts"][3] and "Found a build" not in result["texts"][3]


def test_owner_studio_reads_only_when_opted_in_and_returns_evidence_to_the_brain():
    memory = {
        "preferences": [{"scope": "angle", "title": "Proof", "note": "Show the inbox first"}],
        "decisions": [{"decision": "away", "title": "Twelve tips"}],
    }
    out = run({
        "steps": [
            step("tce_week"),
            step("tce_topic", topic=SID),
            step("tce_week", studio=True),
            step("tce_topic", topic=SID, studio=True),
        ],
        "responses": {
            "GET /editorial/today": {"ok": True, "data": {"week": {"source_counts": {}}}},
            "GET /editorial/voice/topic": FOUND,
            "GET /hooks/studio-memory": {"ok": True, "data": memory},
        },
    })
    for tool in ("tce_week", "tce_topic"):
        assert out["schemas"][tool]["properties"]["studio"]["type"] == "boolean"
    reads = [r["key"] for r in out["sent"] if "studio-memory" in r["key"]]
    assert reads == ["GET /hooks/studio-memory", f"GET /hooks/studio-memory?topic={CID}"]
    for i in (0, 1):
        assert "Show the inbox first" not in out["seen"][i]
    for i in (2, 3):
        assert "Show the inbox first" in out["seen"][i]
        assert "Twelve tips" in out["seen"][i]
    assert "Nobody opens the report" in out["seen"][3]
    assert all(row["key"].startswith("GET ") for row in out["sent"])


def test_studio_memory_unavailable_or_denied_keeps_the_normal_answer():
    out = run({
        "steps": [
            step("tce_topic", topic=SID),
            step("tce_topic", topic=SID, studio=True),
            step("tce_topic", topic=SID, studio=True),
            step("tce_topic", topic=SID, studio="true"),
        ],
        "responses": {
            "GET /editorial/voice/topic": FOUND,
            "GET /hooks/studio-memory": [
                {"ok": False, "status": 403, "data": {"detail": "private owner material"}},
                {"ok": False, "status": 503, "data": {"detail": "offline"}},
            ],
        },
    })
    assert out["seen"] == [out["seen"][0]] * 4
    assert out["texts"] == [out["texts"][0]] * 4
    assert len([r for r in out["sent"] if "studio-memory" in r["key"]]) == 2


def test_talk_week_and_topic_name_actual_and_suggested_lengths_with_their_hooks():
    short = {"candidate_id": CID, "title": "Open the report", "video_format": "short",
             "video_length": "short", "video_length_suggested": False, "script_state": "ready",
             "assigned_visual_hook_name": "Big number", "assigned_trend_name": "One clear example"}
    medium = {"candidate_id": CS, "title": "Compare two offers", "video_length": "medium",
              "video_length_suggested": True}
    regular = {"candidate_id": RW, "title": "Show a full walkthrough", "video_length": "regular"}
    result = run({"steps": [step("tce_week"), step("tce_topic", topic=SID)], "responses": {
        "GET /editorial/today": {"ok": True, "data": {"week": {
            "source_counts": {}, "primary": [short], "reserve": [medium]}}},
        "GET /editorial/topics?filter=best": {"ok": True, "data": {"topics": [regular]}},
        "GET /editorial/voice/topic": {"ok": True, "data": {
            "status": "found", "topic": {**TOPIC, **short}}},
    }})
    weekly, detail = result["texts"]
    assert "Short" in weekly and "Medium" in weekly and "Regular" in weekly
    assert "suggested" in weekly.lower()
    assert "Big number" in weekly and "One clear example" in weekly
    assert "10 to 20 seconds" in detail and "Short" in detail
    data = json.loads(result["seen"][0])["data"]
    assert data["week"][0]["video_format"] == "short"
    assert data["reserve"][0]["video_length_suggested"] is True
    assert data["needs_decision"][0]["video_length"] == "regular"
    assert all(request["key"].startswith("GET ") for request in result["sent"])


def test_talk_resize_requires_consent_and_sends_one_rewrite_request():
    result = run({"steps": [
        step("tce_write_script", topic=SID, video_format="medium"),
        step("tce_write_script", topic=SID, video_format="medium", replace=True),
        step("tce_jobs"),
    ], "responses": {
        "GET /editorial/voice/topic": FOUND,
        PACKET: REWRITE_STARTED,
        f"GET /editorial/candidates/{CID}/packet-status": {"ok": True, "data": {
            "job": {"state": "waiting", "current_activity": "Waiting for a writer"}}},
    }})
    first, started, jobs = result["texts"]
    assert "Medium" in first and "version 3" in first and "Nothing was started" in first
    assert "Medium" in started and "replaces version 3" in started
    assert "still going" in jobs and "is ready" not in jobs
    assert [r["body"] for r in result["sent"] if r["key"].startswith("POST ")] == [
        {"replace": True, "by": "voice", "video_format": "medium",
         "expected_packet_id": TOPIC["script"]["packet_id"]}]


def test_talk_new_idea_reads_length_before_writing_and_tracks_it_in_research_results():
    result = run({"steps": [
        step("tce_new_idea", said="Make a one-minute video on feedback",
             idea="How to get useful feedback", video_format="medium"),
        step("tce_find_ideas", type="news", count=1, video_formats=["short"]),
        step("tce_jobs", idea_type="news"),
    ], "responses": {
        "POST /editorial/idea-research": {"ok": True, "status": 202, "data": {"run_id": RUN}},
        f"GET /editorial/idea-runs/{RUN}": {"ok": True, "data": {
            "state": "done", "said": "Saved one idea.", "result": {"kind": "news", "ideas": [
                {"candidate_id": CID, "title": "Show the new feature", "video_format": "short"}]}}},
    }})
    assert "Medium" in result["texts"][0] and "30 to 60 seconds" in result["texts"][0]
    assert "Nothing is saved" in result["texts"][0]
    assert [r["key"] for r in result["sent"] if r["key"].startswith("POST ")] == [
        "POST /editorial/idea-research"]
    assert json.loads(result["seen"][2])["data"]["jobs"][0]["ideas"][0]["video_format"] == "short"


def test_talk_scope_combines_builds_with_short_or_medium_in_list_and_week():
    rows = [{"candidate_id": CID, "title": "A release", "video_format": "short", "source_category": "builds"},
            {"candidate_id": CS, "title": "An upgrade", "video_length": "medium",
             "video_length_suggested": True, "source_category": "builds"},
            {"candidate_id": RW, "title": "Wrong length", "video_length": "regular", "source_category": "builds"},
            {"candidate_id": RUN, "title": "Wrong lane", "video_length": "short", "source_category": "calls"}]
    result = run({"steps": [step("tce_week", source="builds", video_formats=["short", "medium"], count=4)],
                  "responses": {
        "GET /editorial/today": {"ok": True, "data": {"week": {
            "source_counts": {}, "primary": [rows[0], *rows[2:]], "reserve": []}, "attention": {"waiting": 88}}},
        "GET /editorial/topics?filter=builds": {"ok": True, "data": {"topics": rows[1:], "total": 1}},
    }})
    keys = [request["key"] for request in result["sent"]]
    assert any("?filter=builds" in key and "video_formats=short,medium" in key for key in keys)
    assert all(key.startswith("GET ") for key in keys)
    data = json.loads(result["seen"][0])["data"]
    assert [t["candidate_id"] for t in data["week"]] == [CID]
    assert [t["candidate_id"] for t in data["needs_decision"]] == [CS]
    assert "Wrong" not in result["seen"][0] and "88" not in result["texts"][0]


def test_talk_scoped_workshop_never_pads_with_unsized_demos_or_other_lengths():
    result = run({"steps": [step("tce_week", workshop=True, video_formats=["short", "medium"],
                                 mix={"build": 2, "copy": 0, "news": 1})], "responses": {
        "GET /editorial/today": {"ok": True, "data": {"week": {"source_counts": {}}}},
        "GET /editorial/topics?filter=software": {"ok": True, "data": {"topics": [
            {"candidate_id": CID, "title": "Real demo", "video_format": "short", "about_software": True},
            {"candidate_id": RW, "title": "Long demo", "video_format": "regular", "about_software": True}]}},
        "GET /editorial/topics?filter=news": {"ok": True, "data": {"topics": []}},
        "GET /hooks/workshop": {"ok": True, "data": {
            "build_demos": [{"moment_id": "demo-1", "product": "App", "behavior": "Proposed demo."}],
            "primary_announcements": [{"url": "https://example.com/a", "title": "News"}]}},
    }})
    draft = json.loads(result["seen"][0])["data"]["workshop"]["draft"]
    assert [t["id"] for t in draft["ideas"]] == [CID]
    assert draft["ideas"][0]["video_format"] == "short"
    assert draft["missing"] == {"build": 1, "copy": 0, "news": 1}
    assert "Short" in result["texts"][0]


def test_talk_explicit_length_sets_only_one_topic_and_can_undo_before_scripting():
    found = {"ok": True, "data": {"status": "found", "topic": {
        **TOPIC, "script": None, "video_format": None, "video_length": "short", "video_length_suggested": True}}}
    path = f"POST /editorial/topics/{CID}/length"
    result = run({"steps": [step("tce_set_length", topic=SID, video_format="regular"),
                            step("tce_undo")], "responses": {
        "GET /editorial/voice/topic": found,
        path: {"ok": True, "data": {}},
    }})
    assert "Regular" in result["texts"][0] and "2 to 3 minutes" in result["texts"][0]
    assert [r for r in result["sent"] if r["key"].startswith("POST ")] == [
        {"key": path, "body": {"video_format": "regular", "by": "voice", "expect_video_format": "auto"}},
        {"key": path, "body": {"video_format": "auto", "by": "voice", "expect_video_format": "regular"}},
    ]


def test_talk_changing_a_scripted_topic_never_relabels_without_rewriting():
    result = run({"steps": [step("tce_set_length", topic=SID, video_format="short")],
                  "responses": {"GET /editorial/voice/topic": FOUND}})
    assert all(r["key"].startswith("GET ") for r in result["sent"])
    assert "tce_write_script" in result["texts"][0] and "Short" in result["texts"][0]


def test_talk_status_views_keep_length_and_source_outside_needs_review():
    result = run({"steps": [
        step("tce_week", view="improve", source="calls", video_formats=["short", "medium"]),
        step("tce_week", view="discuss", video_formats=["regular"]),
    ], "responses": {
        "GET /editorial/today": {"ok": True, "data": {"week": {"source_counts": {}}}},
        "GET /editorial/topics?filter=improve": {"ok": True, "data": {"topics": [
            {"candidate_id": CID, "title": "Try the pricing story", "video_format": "short",
             "source_category": "calls", "decision": "improve"},
            {"candidate_id": CS, "title": "Another source", "video_format": "medium",
             "source_category": "news", "decision": "improve"}]}},
        "GET /editorial/topics?filter=discuss": {"ok": True, "data": {"topics": [
            {"candidate_id": CS, "title": "Tell the backstory", "video_format": "regular",
             "source_category": "builds", "decision": "discuss"}]}},
    }})
    ai, thinking = [json.loads(item) for item in result["seen"]]
    assert [t["candidate_id"] for t in ai["data"]["view_topics"]] == [CID]
    assert "Needs AI work" in ai["said"] and "Another source" not in ai["said"]
    assert [t["candidate_id"] for t in thinking["data"]["view_topics"]] == [CS]
    assert "Needs my thinking" in thinking["said"]
    assert not ai["data"]["needs_decision"] and not thinking["data"]["needs_decision"]
    assert all(req["key"].startswith("GET ") for req in result["sent"])


def test_talk_length_rehearsal_cannot_rewrite_or_relabel_a_real_topic():
    fresh = {"ok": True, "data": {"status": "found", "topic": {**TOPIC, "script": None}}}
    result = run({"steps": [
        step("tce_set_length", topic=SID, video_format="regular"),
        step("tce_write_script", topic=SID, video_format="short", replace=True),
    ], "responses": {"GET /editorial/voice/topic": [fresh, FOUND]}}, env={"TCE_REHEARSAL": "1"})
    assert all(req["key"].startswith("GET ") for req in result["sent"])
    assert all(json.loads(item)["data"]["rehearsal"] for item in result["seen"])


def test_talk_resize_declines_stale_confirmation_after_a_script_change():
    result = run({"steps": [
        step("tce_write_script", topic=SID, video_format="medium", replace=True, expected_packet_id=CS),
    ], "responses": {"GET /editorial/voice/topic": FOUND, PACKET: REWRITE_STARTED}})
    assert not any(r["key"].startswith("POST ") for r in result["sent"])
    assert "changed" in result["texts"][0] and "version 3" in result["texts"][0]


def test_talk_script_keeps_suggested_length_after_a_filtered_read_unless_overridden():
    row = {**TOPIC, "script": None, "decision": None, "in_this_week": False,
           "video_length_suggested": True, "video_format": None, "video_length": "short"}
    result = run({"steps": [
        step("tce_week", view="best", video_formats=["short", "medium"]),
        step("tce_write_script", topic=SID),
        step("tce_write_script", topic=SID, video_format="medium"),
    ], "responses": {
        "GET /editorial/topics?filter=best": {"ok": True, "data": {"topics": [row]}},
        "GET /editorial/voice/topic": {"ok": True, "data": {"status": "found", "topic": row}},
        PACKET: {"ok": True, "status": 200, "data": {"status": "running"}},
    }})
    assert [req["body"]["video_format"] for req in result["sent"] if req["key"] == PACKET] == [
        "short", "medium"]
