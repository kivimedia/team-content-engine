"""TCE publishes the edited video itself: post copy, the four platforms, the live links.

26-Sep: "I want tce to be able to do the full publishing and to show me the post in
the library". The copy is written on the subscription (job `video_post_copy`) from what
he actually says in the edit - not from the script, which on the first walk used a
car-rental example he never said. He reads and edits it on the Library card; his tap
posts through the schedule-* skills already on this server (one tested path per
platform, no new Meta/YouTube/LinkedIn API code).

This module is pure where it can be: prompt, schema, validation, the exact command per
platform and reading the result back. The router owns the background work.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from tce.production.retakes import map_to_edit

PLATFORMS = ("instagram", "facebook", "youtube", "linkedin")
LABELS = {
    "instagram": "Instagram Reel",
    "facebook": "Facebook Page",
    "youtube": "YouTube Short",
    "linkedin": "LinkedIn",
}
COPY_JOB = "video_post_copy"
REVISE_JOB = "video_post_revise"

# 26-Sep: "I dont see TJ use CTAs on the posts. I want to build an audience without
# asking anyone for anything." His rules until he writes his own on the Settings page.
DEFAULT_POST_RULES = (
    "No call to action, ever. Never ask the reader for anything: no booking link, no "
    "'book a call', no 'comment below', no 'DM me', no 'follow for more', no 'link in bio', "
    "no 'share this'. Give the idea and stop. Build the audience by being worth following."
)
AGENT_NAME = "video_publisher"
PROMPT_VERSION = "post-copy-v2"

SKILLS = {
    "instagram": "schedule-insta-post-skill",
    "facebook": "schedule-fb-page-post-skill",
    "youtube": "schedule-youtube-short-skill",
    "linkedin": "schedule-linkedin-post-skill",
}

# His writing rules: never an em or en dash, a plain hyphen instead.
_DASHES = re.compile("[–—]")

# 9-Nov: "I keep clicking on the write post on ONE post but when I come back to the TCE
# library, no copy was made and the write post button available again." Where a write
# stands lives on the server, so the card still says it after he leaves and comes back:
# "writing", or "failed" with the reason. One process runs the writes (start.sh starts one
# uvicorn), so this lives where they do; a restart stops both and the card offers the
# button again, which is then true.
_WRITES: dict[str, dict[str, Any]] = {}


def note_write(upload_id: Any, state: str, detail: str | None = None) -> None:
    _WRITES[str(upload_id)] = {"state": state, "detail": detail}


def clear_write(upload_id: Any) -> None:
    _WRITES.pop(str(upload_id), None)


def write_state(upload_id: Any) -> dict[str, Any] | None:
    """{"state": "writing" | "failed", "detail": ...} while there is something to say."""
    got = _WRITES.get(str(upload_id))
    return dict(got) if got else None


def write_failed_detail(status: str, reason: str, language: str, *, owner: bool) -> str:
    """What the card says when the posts were not written. `status` is the queue's
    (failed | cancelled | timeout | waiting_capacity); the reason is shown only to him."""
    waiting = status in ("timeout", "waiting_capacity")
    if language == "he":
        return (
            "הכותב עוד לא הגיע לפוסטים האלה. הם נשארים בתור; לוחצים שוב על לכתוב את הפוסטים בעוד כמה דקות."
            if waiting
            else "לא הצלחתי לכתוב את הפוסטים. לוחצים שוב על לכתוב את הפוסטים כדי לנסות שוב."
        )
    if waiting:
        said = (
            "The writer has not reached these posts yet. They stay in the queue; tap Write the "
            "posts again in a few minutes and they fill in as soon as the answer is ready."
        )
    else:
        said = "The posts could not be written. Tap Write the posts to try again."
    if owner and reason and not waiting:
        said += f" What the writer said: {_DASHES.sub('-', reason.strip())[:200]}"
    return said


def _kept_indices(
    words: list[dict[str, Any]], keep: list[list[float]], kept: list[dict[str, Any]] | None
) -> list[int]:
    """The transcript indices of the words heard in the edited video, in order."""
    if kept:
        indices = {int(w["index"]) for w in kept if "index" in w}
        return [i for i, w in enumerate(words) if i in indices and not w.get("sound")]
    out = []
    for i, w in enumerate(words):
        mid = (float(w["start_s"]) + float(w["end_s"])) / 2
        if map_to_edit(mid, keep) is not None:
            out.append(i)
    return out


def spoken_text(
    words: list[dict[str, Any]], keep: list[list[float]], kept: list[dict[str, Any]] | None = None
) -> str:
    """What he actually says in the edited video, in order.

    `kept` is the plan's own list of kept words (28-Sep): the cut follows the audio, so
    a kept word's recogniser midpoint can sit in trimmed silence and must not be lost.
    """
    return " ".join(str(words[i]["text"]) for i in _kept_indices(words, keep, kept))


# 30-Nov: a filmed talk with an agent ("Talk with TCE", "Talk with Jack") is a
# conversation, not a walk. Its posts were written as if every word were his, from a
# title that is only the agent and the day. They now say what the talk is about: what
# the agent is, what he uses it for in this talk, and how it helps.
def spoken_dialogue(
    words: list[dict[str, Any]],
    keep: list[list[float]],
    kept: list[dict[str, Any]] | None,
    speakers: dict[int, str] | None,
    agent: str,
    host: str = "Ziv",
) -> str:
    """The edited talk as lines, "Ziv: ..." and "<Agent>: ...", in order. With no
    speakers (the call's transcript did not line up) it is the plain words."""
    indices = _kept_indices(words, keep, kept)
    if not speakers:
        return " ".join(str(words[i]["text"]) for i in indices)
    lines: list[tuple[str, list[str]]] = []
    for i in indices:
        who = agent if speakers.get(i) == "agent" else host
        if lines and lines[-1][0] == who:
            lines[-1][1].append(str(words[i]["text"]))
        else:
            lines.append((who, [str(words[i]["text"])]))
    return "\n".join(f"{who}: {' '.join(said)}" for who, said in lines)


def talk_brief(agent: str, host: str = "Ziv", known: bool = True) -> str:
    """What a talk video is, for the post writer, in place of its title."""
    who = (
        f"Each line below says who speaks: {host} or {agent}."
        if known
        else f"The words below are both voices together; tell {host}'s from {agent}'s by what is said."
    )
    return (
        f"This video is not a walk. {host} filmed a voice call with {agent}, an AI agent he "
        f"built and uses in his business. {who} Write the posts about what the talk is "
        f"about: what {agent} is, what {host} uses it for in this talk (the job or feature "
        f"the talk shows), and how it helps him, and how it could help a business like his "
        f"reader's. Write as {host}, first person, telling his audience about the agent and "
        f"the conversation. Use only what is said in the talk: never invent a feature, a "
        f"number or a result. Never present {agent}'s words as {host}'s own; quote or "
        f"paraphrase them as {agent}'s. The video's name (\"Talk with {agent}\" and a date) "
        f"is not the topic."
    )


COPY_SYSTEM = (
    "You write the social posts for Ziv Raviv's walking videos (he coaches event-business "
    "owners and coaches on growing their business). Write from what he SAYS in the video - "
    "never add examples, numbers or claims he did not say. Plain, direct, first person, his "
    "voice. Never use an em dash or en dash; use a plain hyphen. No emojis. HIS POST RULES "
    "(given with the video) come first and override anything below. House style per platform:\n"
    "- instagram.caption: a hook line, short paragraphs or a short numbered list, then two "
    "lines each containing a single '.', then 5-8 lowercase hashtags.\n"
    "- facebook.message: the fullest version, short paragraphs. No hashtags.\n"
    "- youtube.title: under 60 characters, the idea not clickbait. youtube.description: one or "
    "two sentences, a blank line, 3-5 hashtags including #shorts. youtube.tags: 5-8 plain "
    "tags, the last one 'shorts'.\n"
    "- linkedin.message: professional, short paragraphs, no hashtags in the text. "
    "linkedin.hashtags: 3-5 CamelCase words without '#'."
)

COPY_SCHEMA = {
    "type": "object",
    "properties": {
        "instagram": {"type": "object", "properties": {"caption": {"type": "string"}}, "required": ["caption"]},
        "facebook": {"type": "object", "properties": {"message": {"type": "string"}}, "required": ["message"]},
        "youtube": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "description": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["title", "description", "tags"],
        },
        "linkedin": {
            "type": "object",
            "properties": {
                "message": {"type": "string"},
                "hashtags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["message", "hashtags"],
        },
    },
    "required": list(PLATFORMS),
}


def copy_prompt(
    title: str, spoken: str, rules: str, script_posts: dict[str, str], talk: str | None = None
) -> str:
    """`talk`: a talk video's brief (talk_brief), in place of its title."""
    if talk:
        return (
            f"His post rules (obey exactly):\n{rules}\n\nWhat this video is:\n{talk}\n\n"
            f"The talk as it is in the edited video:\n{spoken}"
        )
    ref = "\n\n".join(
        f"{k} (written from the script BEFORE he recorded - use only for tone, not content):\n{v}"
        for k, v in script_posts.items()
        if v
    )
    return (
        f"His post rules (obey exactly):\n{rules}\n\nVideo topic: {title}\n\n"
        f"What he says in the edited video:\n{spoken}\n\n{ref}".strip()
    )


REVISE_SUFFIX = (
    "\n\nYou are REVISING posts he already has. Apply his change request to every post "
    "given, keep everything he did not ask to change, and still obey his post rules. Return "
    "all four platforms; a platform marked 'already out' is returned unchanged."
)
REVISE_SYSTEM = COPY_SYSTEM + REVISE_SUFFIX


# ---------------------------------------------------------------------------
# A client workspace (5-Oct, Matan): his own four platforms, in his voice and his
# language. TCE never posts these for him: the schedule-* skills on this server post to
# the owner's accounts. He copies the post and posts it from his own.

CLIENT_PLATFORMS = ("instagram", "facebook", "youtube", "tiktok")
LABELS["tiktok"] = "TikTok"
CLIENT_PROMPT_VERSION = "post-copy-client-v1"

# Hard limits per platform, applied in code after the model.
LIMITS = {
    "instagram": {"chars": 2200, "hashtags": 10},
    "facebook": {"chars": 5000, "hashtags": 3},
    "youtube_title": 95,
    "youtube_description": {"chars": 5000, "hashtags": 5},
    "tiktok": {"chars": 2200, "hashtags": 5},
}
_HASHTAG = re.compile(r"(?<![\w#])#[\w֐-׿]+")


# 14-Dec, James on the new-client test: "TCE posts only to the owner's own accounts" made
# a client ask "am I the owner? does it post for me?". Said like the Hebrew line already is.
CLIENT_POSTING_DETAIL = (
    "TCE does not post for you. Download the finished video, copy the post for each platform, "
    "and post it from your own Instagram, Facebook page, YouTube and TikTok."
)
CLIENT_POSTING_DETAIL_HE = (
    "TCE לא מפרסם בשבילך. מורידים את הסרטון המוכן, מעתיקים את הפוסט של כל פלטפורמה, "
    "ומפרסמים מהאינסטגרם, הפייסבוק, היוטיוב והטיקטוק שלך."
)


def client_posting_detail(language: str) -> str:
    return CLIENT_POSTING_DETAIL_HE if language == "he" else CLIENT_POSTING_DETAIL


def is_client_workspace(ws: Any, persona: Any = None) -> bool:
    """A client workspace: not an owner workspace, and with its own client login, a
    persona, idea lanes or its own language (config, so it holds even when its profile
    cannot be read). TCE never posts for one: the schedule-* skills post to the owner's
    accounts."""
    from tce.api.private_access import scoped_editor_keys
    from tce.db.workspace_filter import owner_workspace_ids, workspace_language
    from tce.editorial.lane_profile import profile_for

    if ws is None or ws in owner_workspace_ids():
        return False
    # 9-Dec (T-28067): a workspace with its own client login is a client's from the day
    # the login exists, before its profile is written. The Integral Approach had a login
    # and no profile, so its Library offered posting through the owner's own accounts.
    if any(str(login_ws) == str(ws) for _key, login_ws in scoped_editor_keys()):
        return True
    return persona is not None or profile_for(ws) is not None or workspace_language(ws) != "en"


def platforms_for(persona: Any = None) -> tuple[str, ...]:
    return PLATFORMS if persona is None else CLIENT_PLATFORMS


def copy_system(persona: Any = None) -> str:
    """COPY_SYSTEM for an owner workspace; his own rules for a client workspace."""
    if persona is None:
        return COPY_SYSTEM
    language = getattr(persona, "language", "en")
    lang = {
        "he": "Write in natural spoken Israeli Hebrew, the way he talks to a friend - never "
        "translated, never formal. Hashtags may be Hebrew or English. ",
        "fr": "Write in natural spoken French, the way he talks to a friend - never "
        "translated, never formal. Hashtags may be French or English. ",
    }.get(language, "")
    return (
        f"You write the social posts for {persona.name}'s walk-and-talk videos. Write from what "
        "he SAYS in the video - never add examples, events, audiences, numbers or claims he did "
        "not say, and never write anything as something that happened to him unless he says it "
        "in the video. Plain, direct, first person, his voice. " + lang + "Never explain, "
        "hint at or guess how an effect is done. Never mention money, prices, leads or "
        "clients by name, and never mock another performer. Never use an em dash or en dash; "
        "use a plain hyphen. HIS POST RULES (given with the video) come first and override "
        "anything below.\n\n"
        f"{persona.voice_block()}\n\n"
        "House style per platform:\n"
        "- instagram.caption: a hook line, then 2-5 short lines, then 5-10 hashtags on the last "
        f"line. At most {LIMITS['instagram']['chars']} characters.\n"
        "- facebook.message: the fullest version for his Facebook page, short paragraphs, at "
        f"most {LIMITS['facebook']['hashtags']} hashtags (none is fine).\n"
        "- youtube.title: under 60 characters, the idea not clickbait. youtube.description: one "
        "or two sentences, a blank line, 3-5 hashtags including #shorts. youtube.tags: 5-8 "
        "plain tags, the last one 'shorts'.\n"
        "- tiktok.caption: one or two short punchy lines (under 150 characters before the "
        "hashtags), then 3-5 hashtags."
    )


def revise_system(persona: Any = None) -> str:
    return REVISE_SYSTEM if persona is None else copy_system(persona) + REVISE_SUFFIX


def copy_schema(persona: Any = None) -> dict[str, Any]:
    if persona is None:
        return COPY_SCHEMA
    import copy

    props = {p: copy.deepcopy(COPY_SCHEMA["properties"][p]) for p in ("instagram", "facebook", "youtube")}
    props["tiktok"] = {"type": "object", "properties": {"caption": {"type": "string"}}, "required": ["caption"]}
    return {"type": "object", "properties": props, "required": list(CLIENT_PLATFORMS)}


def _cap_hashtags(text: str, most: int) -> str:
    """Keep the first `most` hashtags; the rest are taken out with their space."""
    seen = 0

    def keep(m: re.Match[str]) -> str:
        nonlocal seen
        seen += 1
        return m.group(0) if seen <= most else ""

    out = _HASHTAG.sub(keep, text)
    return re.sub(r"[ \t]{2,}", " ", out).strip()


def _cap(text: str, limit: dict[str, int]) -> str:
    text = _cap_hashtags(text, limit["hashtags"])
    return text[: limit["chars"]].rstrip()


def clean_client_copy(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """A client workspace's four posts, each held to its platform's limits."""
    base = clean_copy(raw)
    tt = raw.get("tiktok") or {}
    out = {
        "instagram": {"caption": _cap(base["instagram"]["caption"], LIMITS["instagram"])},
        "facebook": {"message": _cap(base["facebook"]["message"], LIMITS["facebook"])},
        "youtube": {
            "title": base["youtube"]["title"][: LIMITS["youtube_title"]],
            "description": _cap(base["youtube"]["description"], LIMITS["youtube_description"]),
            "tags": base["youtube"]["tags"][:8],
        },
        "tiktok": {"caption": _cap(_DASHES.sub("-", str(tt.get("caption") or "")).strip(), LIMITS["tiktok"])},
    }
    return out


def copy_problems(copies: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Per platform, what in a client's post breaks one of his rules in code: a
    method explained. The card shows it; nothing is posted by TCE anyway."""
    from tce.editorial.lane_packets import method_hit

    out: dict[str, str] = {}
    for platform, fields in copies.items():
        text = " ".join(str(v) for v in fields.values() if isinstance(v, str))
        hit = method_hit(text)
        if hit:
            out[platform] = f"Check before posting: it talks about how an effect is done ('{hit.group(0)}')"
    return out


def revise_prompt(
    title: str, spoken: str, rules: str, current: dict[str, dict[str, Any]],
    locked: list[str], request: str, talk: str | None = None,
) -> str:
    import json

    lines = [
        f"His change request:\n{request.strip()}",
        f"His post rules (obey exactly):\n{rules}",
        *(
            [f"What this video is:\n{talk}", f"The talk as it is in the edited video:\n{spoken}"]
            if talk
            else [f"Video topic: {title}", f"What he says in the edited video:\n{spoken}"]
        ),
        "The posts as they are now (JSON):\n" + json.dumps(current, ensure_ascii=False, indent=1),
    ]
    if locked:
        lines.append("Already out, return unchanged: " + ", ".join(locked))
    return "\n\n".join(lines)


def clean_copy(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Keep only the fields each platform takes, with his dash rule applied."""

    def text(value: Any) -> str:
        return _DASHES.sub("-", str(value or "")).strip()

    out: dict[str, dict[str, Any]] = {}
    ig = raw.get("instagram") or {}
    out["instagram"] = {"caption": text(ig.get("caption"))}
    fb = raw.get("facebook") or {}
    out["facebook"] = {"message": text(fb.get("message"))}
    yt = raw.get("youtube") or {}
    tags = [text(t).lstrip("#") for t in (yt.get("tags") or []) if text(t)]
    out["youtube"] = {
        "title": text(yt.get("title"))[:95],
        "description": text(yt.get("description")),
        "tags": tags[:12],
    }
    li = raw.get("linkedin") or {}
    out["linkedin"] = {
        "message": text(li.get("message")),
        "hashtags": [text(h).lstrip("#").replace(" ", "") for h in (li.get("hashtags") or []) if text(h)][:6],
    }
    return out


def missing(platform: str, copy: dict[str, Any]) -> str | None:
    """Why this copy cannot be posted yet, or None."""
    need = {
        "instagram": ("caption",),
        "facebook": ("message",),
        "youtube": ("title", "description"),
        "linkedin": ("message",),
        "tiktok": ("caption",),
    }[platform]
    empty = [k for k in need if not str(copy.get(k) or "").strip()]
    return f"{LABELS[platform]} has no {', '.join(empty)}" if empty else None


def command(
    platform: str,
    copy: dict[str, Any],
    *,
    media_path: str,
    media_url: str,
    at_iso: str | None,
) -> list[str]:
    """The exact CLI call for one platform ('publish' now, or 'schedule --at')."""
    verb = ["schedule", "--at", at_iso] if at_iso else ["publish"]
    if platform == "linkedin" and not at_iso:
        # 27-Sep: the skill's `publish` calls kmboards /api/linkedin/one-off-publish-now,
        # which does not exist (404) - LinkedIn failed while the other three went out.
        # `schedule --at now` uses the route that exists; kmboards' LinkedIn publisher
        # posts it within about five minutes.
        verb = ["schedule", "--at", "now"]
    base = ["node", "dist/cli.js", *verb]
    if platform == "instagram":
        return [*base, "--type", "reel", "--media", media_path, "--caption", copy["caption"]]
    if platform == "facebook":
        return [*base, "--media", media_path, "--message", copy["message"]]
    if platform == "youtube":
        return [
            *base, "--media", media_path, "--title", copy["title"],
            "--description", copy["description"], "--tags", ",".join(copy.get("tags") or []),
            "--privacy", "public",
        ]
    if platform == "linkedin":
        args = [*base, "--type", "video", "--media", media_url, "--message", copy["message"]]
        if copy.get("hashtags"):
            args += ["--hashtags", ",".join(copy["hashtags"])]
        return args
    raise ValueError(f"unknown platform {platform}")


_PATTERNS = {
    "instagram": re.compile(r"ig_post=(\S+)"),
    "facebook": re.compile(r"fb_post_id=(\S+)"),
    "youtube": re.compile(r"video id=(\S+)"),
    "linkedin": re.compile(r"linkedin_post_id=(\S+)"),
}
# 3-Dec (T-27266): the YouTube skill names its row on "Queued: id=" before the upload;
# without it a scheduled Short kept no row id, and its outcome could not be asked.
_ROW = re.compile(r"(?:Row created: id=|Queued: id=|db_id=|post_id=|Scheduled[^\n]*?id=)([0-9a-f-]{8,})")


def read_result(platform: str, stdout: str) -> dict[str, Any]:
    """What a finished CLI run says: the platform's post id and a link to it."""
    m = _PATTERNS[platform].search(stdout or "")
    post_id = m.group(1).strip() if m else None
    if post_id and post_id.startswith("("):  # "(not returned by service)"
        post_id = None
    url = None
    if post_id:
        if platform == "facebook":
            url = f"https://www.facebook.com/{post_id}"
        elif platform == "youtube":
            url = f"https://youtube.com/shorts/{post_id}"
        elif platform == "linkedin":
            url = f"https://www.linkedin.com/feed/update/{post_id}/"
    row = _ROW.search(stdout or "")
    return {"post_id": post_id, "url": url, "row_id": row.group(1) if row else None}


def social_encode_args(src: Path, out: Path, speed: Any = None) -> list[str]:
    """One upload-sized copy for every platform: Instagram Reels refuse files over
    100 MB, and the edit of a 3-minute walk is ~190 MB (ig-skill-video-flow recipe).
    `speed` (T-27469): the render's speed, so what is posted plays at it (1.25x by default)."""
    from tce.production.media import speed_args

    return [
        "-y", "-i", str(src), *speed_args(speed),
        "-c:v", "libx264", "-preset", "medium", "-b:v", "2800k", "-maxrate", "3500k",
        "-bufsize", "5000k", "-profile:v", "high", "-level", "4.0", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-map", "0:v:0", "-map", "0:a:0",
        "-movflags", "+faststart", str(out),
    ]


_LI_BAD = {"failed", "rolled_back", "canceled", "cancelled"}
LI_STALE_MINUTES = 30


def read_linkedin_state(stdout: str) -> dict[str, Any] | None:
    """What `status <row id>` of the LinkedIn skill says about the row kmboards holds:
    {state: posted|failed|waiting, linkedin_post_id, url, reason}. None when unreadable."""
    text = stdout or ""
    start = text.find("{")
    if start < 0:
        return None
    try:
        row = json.loads(text[start : text.rindex("}") + 1])
    except ValueError:
        return None
    if not isinstance(row, dict):
        return None
    status = str(row.get("status") or "").lower()
    post_id = row.get("linkedin_post_id")
    if status == "published" or (post_id and status not in _LI_BAD):
        return {
            "state": "posted", "linkedin_post_id": post_id, "reason": None,
            "url": f"https://www.linkedin.com/feed/update/{post_id}/" if post_id else None,
        }
    if status in _LI_BAD:
        reason = next(
            (str(row[k])[:300] for k in ("failure_reason", "error", "last_error", "error_message") if row.get(k)),
            None,
        )
        return {"state": "failed", "linkedin_post_id": None, "url": None, "reason": reason}
    return {"state": "waiting", "linkedin_post_id": None, "url": None, "reason": None}
