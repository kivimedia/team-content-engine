"""The packet (script) writer of a workspace with idea lanes (5-Oct, Matan).

The owner's writer (packets.SYSTEM_PROMPT) is Ziv's: English, coaching, "tell it from
Ziv's own first-person experience". Run for a performer it would put invented stories
in his mouth, so a lane workspace stopped at ranking. This writer is its own:

- built from the idea's lane and from his own profile (persona.voice_block()),
- a walk-and-talk script, ONE sentence a line, a bullet version, and three openings,
- behind_scenes: questions and prompts around HIS memory with the slot
  [הסיפור שלך כאן] where his real story goes; never a first-person event (code-checked),
- magic_clip: never explains, hints at or guesses a method (code-checked, every lane),
- no money, no call to action, no invented events in any lane (code-checked).

packets.build_packet sends a lane workspace here and never builds its own prompt for
one. The packet is an ordinary RecordingPacket (same job type, same nonce header), so
the recording list, the scheduler's resume and choosing an opening work unchanged.
"""

from __future__ import annotations

import json
import re
from typing import Any

from tce.editorial.common import citation_moment_ids

PROMPT_VERSION = "lane_packet.v1"
SLOT = "[הסיפור שלך כאן]"
MAX_WORDS_PER_LINE = 16

_LANE_RULES = {
    "trend_reaction": (
        "THIS IDEA'S LANE: trend_reaction. A real trend or attraction from the world event "
        "industry and HIS reaction to it as an Israeli event performer. Say what the trend is "
        "in one plain line, then react: would it work at an Israeli wedding, bar or bat "
        "mitzvah or company event, what he would take from it, what he would never do. "
        "Opinions and reactions only. Never a story about a show he did, a guest he met or "
        "something he saw happen: you do not know his memories."
    ),
    "magic_clip": (
        "THIS IDEA'S LANE: magic_clip. A famous clip by a great magician or mentalist. Say what "
        "the audience saw, from the audience's seat; why it plays so well on a crowd; what he "
        "would change for an Israeli crowd. NEVER explain, hint at or guess how it is done, "
        "never name a method, a gimmick or a secret, and never say it is 'easy' or 'simple'. "
        "Respect the performer: never mock him."
    ),
    "behind_scenes": (
        "THIS IDEA'S LANE: behind_scenes. A moment from a mentalist's life that HE will tell from "
        "his OWN memory. You do not know what happened to him, so you never write it. Write the "
        "frame around his story instead: a line that opens the moment as a question, short "
        "prompts that help him remember (who was there, what he felt, what the crowd did, what "
        "he learned), one line that is exactly " + SLOT + " where his real story goes, and a "
        "closing thought phrased as a question or a general truth, never as an event. Never a "
        "first-person past tense sentence (no 'I once', 'I remember', 'at one wedding I'), no "
        "invented audiences, no invented numbers. interviewer_prompt is the one memory question "
        "he answers on camera."
    ),
    # 23-Oct: the sales_coach profile (Connie). Her slot and her checks come from the
    # profile (lane_profile.SALES_COACH): price and discount talk is her subject.
    "from_teaching": (
        "THIS IDEA'S LANE: from_teaching. One idea from her own published teaching (the page "
        "in the evidence). Say it simply, the way she would explain it to a friend, with one "
        "plain example of what a rep says or does on a call. Stay true to the page: never add "
        "a claim, a number or a study it does not make."
    ),
    "practice_room": (
        "THIS IDEA'S LANE: practice_room. A moment from practice (her coaching sessions or the "
        "Dojo) that SHE will tell from her OWN memory. You do not know what happened, so you "
        "never write it. Write the frame around her story instead: a line that opens the "
        "moment, short prompts that help her remember (who was practicing, what they said, "
        "what she noticed, what changed), one line that is exactly [your story here] where her "
        "real story goes, and a closing lesson for any rep phrased as a general truth, never as "
        "an event. Never a first-person past tense sentence (no 'I once', 'I remember'), no "
        "invented reps, quotes or numbers. interviewer_prompt is the one memory question she "
        "answers on camera."
    ),
    "in_the_wild": (
        "THIS IDEA'S LANE: in_the_wild. A real negotiation in the news and what it teaches a "
        "rep on a sales call. Say what happened in one plain line, using only what the news "
        "item says, then the lesson: what a pleaser would do, what a leader does, the words a "
        "rep can use this week. Opinions and lessons only. Never a story about a client or a "
        "call she had: you do not know her memories."
    ),
    # 28-Oct: the fire_performer profile (Brant). His slot and his checks come from the
    # profile (lane_profile.FIRE_PERFORMER).
    "sacred_flame": (
        "THIS IDEA'S LANE: sacred_flame. A real myth, ritual or moment in the history of fire "
        "(the page in the evidence). Tell it simply, the way he would tell it to a crowd before "
        "he lights up, using only what the page says, then his take as a fire performer of 30 "
        "years: what that story means to someone who works with fire every week. Never add a "
        "date, a number or a detail the page does not give. Respect every culture and faith in "
        "it: never mock a ritual."
    ),
    "keeper_of_flame": (
        "THIS IDEA'S LANE: keeper_of_flame. A moment from his 30 years as a fire performer that "
        "HE will tell from his OWN memory. You do not know what happened, so you never write it. "
        "Write the frame around his story instead: a line that opens the moment, short prompts "
        "that help him remember (where he was, what the fire did, what the crowd did, what he "
        "learned), one line that is exactly [your story here] where his real story goes, and a "
        "closing thought phrased as a general truth about fire or performing, never as an event. "
        "Never a first-person past tense sentence (no 'I once', 'I remember'), no invented "
        "shows, crowds or numbers. interviewer_prompt is the one memory question he answers on "
        "camera."
    ),
    "taming_fire": (
        "THIS IDEA'S LANE: taming_fire. A real record, stunt or feat of danger mastery in the "
        "news and his take on it as a Guinness World Record holder (101 torches extinguished by "
        "fire eating in one minute). Say what happened in one plain line, using only what the "
        "news item says, then his take: the control, the preparation and the respect for danger "
        "behind it. Where his own record day would compare, put one line that is exactly "
        "[your story here]; never write what that day was like for him. Never a story about a "
        "show he did: you do not know his memories."
    ),
    # 03-Nov: the florist_coach profile (Tim). His slot and his checks come from the
    # profile (lane_profile.FLORIST_COACH): price and add-on talk is his subject.
    "from_my_courses": (
        "THIS IDEA'S LANE: from_my_courses. One lesson from his own courses for florists (the "
        "lesson in the evidence). Say it simply, the way he would teach it to a shop owner over "
        "the counter, with one plain example of what the person taking the order says or does. "
        "Stay true to the lesson: never add a claim, a number or a result it does not give. "
        "When the lesson gives a script line, use his words."
    ),
    "coaching_room": (
        "THIS IDEA'S LANE: coaching_room. A moment from his coaching of flower shop owners that "
        "HE will tell from his OWN memory. You do not know what happened, so you never write it. "
        "Write the frame around his story instead: a line that opens the problem florists bring "
        "him, short prompts that help him remember (what the shop owner was stuck on, what he "
        "told them, what changed), one line that is exactly [your story here] where his real "
        "story goes, and a closing lesson for any shop owner phrased as a general truth, never "
        "as an event. Never a first-person past tense sentence (no 'I once', 'I remember'), no "
        "invented shops, owners, quotes or numbers. interviewer_prompt is the one memory "
        "question he answers on camera."
    ),
    "smart_ideas": (
        "THIS IDEA'S LANE: smart_ideas. A clever sales or profit idea a small business outside "
        "the flower trade used, in the news (a toy shop, a restaurant, a bakery, a gift shop, a "
        "garden center, a boutique), and what a flower shop owner can take from it this week. "
        "Say what the business did in one plain line, using only what the news item says, then "
        "his take as a coach of flower shops: why it worked and how a florist would try it. "
        "Opinions and lessons only. Never a story about a shop he coached: you do not know his "
        "memories."
    ),
    # 05-Nov: the clown_poet profile (Chris). His slots and his checks come from the
    # profile (lane_profile.CLOWN_POET): no money talk, his poem is never written for him.
    "parent_artist": (
        "THIS IDEA'S LANE: parent_artist. A moment from his life as a single parent and a "
        "working artist that HE will tell from his OWN memory. You do not know what happened, "
        "so you never write it. Write the frame around his story instead: a line that opens "
        "what parents who make things struggle with or love, short prompts that help him "
        "remember (where he was, what his kids did or said, what he did next), one line that "
        "is exactly [your story here] where his real story goes, and a closing line for any "
        "parent who makes things, phrased as a general truth, never as an event. Never a "
        "first-person past tense sentence (no 'I once', 'I remember'), no invented days, kids' "
        "words, quotes or numbers, never his children's names, never family conflict or "
        "anything legal. interviewer_prompt is the one memory question he answers on camera."
    ),
    "creative_life": (
        "THIS IDEA'S LANE: creative_life. Creativity, play or the arts in the news (a study, a "
        "community art project, a hobby artist, a street performer, a clown, a poet). Say what "
        "happened in one plain line, using only what the news item says, then his take as a "
        "clown and typewriter poet on living a creative life: permission to play, and dropping "
        "the guilt and the pressure on making things. Opinions and lessons only. Never a story "
        "about a show he did: you do not know his memories."
    ),
    "typewriter_poetry": (
        "THIS IDEA'S LANE: typewriter_poetry. One real thing about typewriters, poems written "
        "for an occasion or a poem form (the page in the evidence), told simply in two or three "
        "lines and true to the page: never add a claim it does not make. Then he picks "
        "something in front of him on his walk (a sign, a dog, a bench, a tree, a stranger who "
        "says yes) and says he will write it a poem. The script has exactly one line "
        "[your poem here] where he reads the poem he typed himself. Never write the poem, a "
        "line of it or a rhyme for it: his poems are made by a person, on the spot, and that "
        "is the point. End on why a poem made by a person for one moment matters."
    ),
    # 06-Nov: the wedding_coach profile, a fictional creator for product pictures and demos.
    "dance_floor_stories": (
        "THIS IDEA'S LANE: dance_floor_stories. A moment from her nights running wedding "
        "receptions that SHE will tell from her OWN memory. You do not know what happened, so "
        "you never write it. Write the frame around her story instead: a line that opens what "
        "wedding entertainers struggle with or love, short prompts that help her remember "
        "(where she was, who was on the floor, what she said next), one line that is exactly "
        "[your story here] where her real story goes, and a closing line for any wedding "
        "entertainer, phrased as a general truth, never as an event. Never a first-person past "
        "tense sentence (no 'I once', 'I remember'), no invented nights, couples, quotes or "
        "numbers. interviewer_prompt is the one memory question she answers on camera."
    ),
    "wedding_news": (
        "THIS IDEA'S LANE: wedding_news. Weddings or the events business in the news (a trend, "
        "a planner's view, what guests want, a new kind of reception). Say what happened in one "
        "plain line, using only what the news item says, then her take as the emcee who runs "
        "the room: what it means for the next wedding. Opinions and lessons only. Never a story "
        "about a wedding she did: you do not know her memories."
    ),
    "party_craft": (
        "THIS IDEA'S LANE: party_craft. One real thing about the craft of a party (the page in "
        "the evidence), told simply in two or three lines and true to the page: never add a "
        "claim it does not make. Then what it teaches a wedding entertainer or a couple about "
        "running the night, as her opinion and general advice. Never a story about a wedding "
        "she did: you do not know her memories."
    ),
    # 17-Dec: the IH4U profiles (lane_profile.IH4U_JOANNE, IH4U_MALKI). Every lane is
    # one of their approved plan ideas (a story seed) with her real story in the slot.
    "joanne_decision": (
        "THIS IDEA'S LANE: joanne_decision (La décision). How a French family that hesitates "
        "finds its own yes. The approved prompt in the evidence says what the video says: say "
        "it simply, in French, true to the prompt, adding nothing. Her real story is the "
        "family SHE accompanied, which only she knows, so you never write it. Write the frame "
        "around it: a line that opens the hesitation every French family knows, short "
        "questions that help her remember (where the family was, what made them hesitate, "
        "the moment the yes came, what they say today), one line that is exactly "
        "[votre histoire ici] where her real story goes, and a closing line for any family "
        "that hesitates, phrased as a general truth, never as an event. For French families "
        "the decision is a path they make themselves, over time: never a rabbi telling them "
        "what to do. Never a first-person past tense sentence (no 'je me souviens', 'un jour "
        "j'ai', 'j'ai accompagné'), no invented family, quote or number. interviewer_prompt "
        "is the one memory question she answers on camera, in French."
    ),
    "joanne_why_alyah": (
        "THIS IDEA'S LANE: joanne_why_alyah (Pourquoi l'Alyah, et pourquoi maintenant). The "
        "life a French family wants in Israel (community, synagogue, Shabbat and holidays, "
        "the right moment for the family, buying now and moving later, her own Alyah). The "
        "approved prompt in the evidence says what the video says: say it simply, in French, "
        "true to the prompt, adding nothing. Her real story (a family she accompanied, or her "
        "own Alyah) only she knows, so you never write it. Write the frame around it: a line "
        "that opens the dream, short questions that help her remember, one line that is "
        "exactly [votre histoire ici] where her real story goes, and a warm closing line "
        "phrased as a general truth, never as an event. Never a first-person past tense "
        "sentence, no invented family, quote or number. interviewer_prompt is the one memory "
        "question she answers on camera, in French."
    ),
    "joanne_questions": (
        "THIS IDEA'S LANE: joanne_questions (Les questions des familles françaises). One "
        "question French families ask her (security, cost, Hebrew, doing it from France, "
        "who looks after the flat), answered calmly and simply, in French, true to the "
        "approved prompt in the evidence, adding nothing. Security is answered from what "
        "families who live here say about their daily life: never politics, war or fear, "
        "never a promise. Her real story (what a family she accompanied told her) only she "
        "knows, so you never write it: one line that is exactly [votre histoire ici] where "
        "it goes, short questions around it that help her remember, and a closing line "
        "phrased as a general truth. Never a first-person past tense sentence, no invented "
        "family, quote or number. interviewer_prompt is the one memory question she answers "
        "on camera, in French."
    ),
    "malki_buying_steps": (
        "THIS IDEA'S LANE: malki_buying_steps (תהליך הרכישה בישראל, צעד אחר צעד). One step of "
        "buying a home and getting its mortgage in Israel, explained at eye level in Hebrew, "
        "true to the approved prompt in the evidence (its facts and its order), adding no "
        "fact, rate or number it does not have. Her real story (a case from her own work) only "
        "she knows, so you never write it: one line that is exactly " + SLOT + " where it "
        "goes, short questions around it that help her remember, and a closing line phrased "
        "as a general truth, never as an event. Never a client's name unless the prompt says "
        "the client agreed, never a client's personal figures. Never a first-person past "
        "tense sentence (no 'קרה לי', 'אני זוכרת', 'ראיתי'). interviewer_prompt is the one "
        "memory question she answers on camera, in Hebrew."
    ),
    "malki_projects": (
        "THIS IDEA'S LANE: malki_projects (הפרויקטים שמשפחות מצרפת אוהבות). A city or a project "
        "French families love, in Hebrew, true to the approved prompt in the evidence, adding "
        "nothing. Prices, discounts and availability in the prompt are from 7-Dec-2026 and "
        "she checks them before each shoot: say a figure only as the prompt gives it, on a "
        "line of its own she can change on the day, never as a promise and never rounded or "
        "invented. The Ashdod idea is about the city and why French families love it, never "
        "one project there. Her real story (what families told her) only she knows, so you "
        "never write it: one line that is exactly " + SLOT + " where it goes, short questions "
        "around it that help her remember, and a closing line phrased as a general truth. "
        "Never a client's name unless the prompt says the client agreed. Never a first-person "
        "past tense sentence. interviewer_prompt is the one memory question she answers on "
        "camera, in Hebrew."
    ),
    "malki_after_keys": (
        "THIS IDEA'S LANE: malki_after_keys (אחרי המפתח: הלקוחות שלנו בישראל). Her clients' "
        "life in Israel after the keys, in Hebrew, true to the approved prompt in the "
        "evidence, adding nothing. Her real story (a family she stays in touch with) only she "
        "knows, so you never write it: one line that is exactly " + SLOT + " where it goes, "
        "short questions around it that help her remember, and a warm closing line phrased "
        "as a general truth, never as an event. Never a client's name unless the prompt says "
        "the client agreed, never a client's personal mortgage figures. Never a first-person "
        "past tense sentence. interviewer_prompt is the one memory question she answers on "
        "camera, in Hebrew."
    ),
}

_HOOK_RULE = (
    "- hook_options: exactly three openings, ranked best first, the way he opens when he "
    "talks to a friend: a plain, spoken first line that makes a viewer at an event stop "
    "scrolling. Not a tease that hides the subject, not 'the truth about', never a promise of "
    "a secret. Each option names the belief or the question it opens, the phrase ID that pays "
    "it off, the evidence moment IDs behind it (copied from the evidence below) and a private "
    "ranking rationale. The first option is selected by default and its text must be the first "
    "line of the script."
)


def system_prompt(lane: str, persona: Any) -> str:
    from tce.editorial.lane_profile import profile_for_lane

    profile = profile_for_lane(lane)
    voice = persona.voice_block() if persona is not None else ""
    if profile is not None and profile.writer_prompt is not None:
        name = getattr(persona, "name", "") or "the creator"
        return (
            profile.writer_prompt.replace("{name}", name).replace("{lane_rule}", _LANE_RULES[lane])
            + "\n- beats: one beat for each bullet. Use stable phrase IDs p001, p002 and so on and "
            "map every beat to an ordered inclusive phrase range.\n"
            "- self_check: report honestly whether each rule holds.\n\n"
            + (voice + "\n\n" if voice else "")
            + "Return only JSON matching the schema."
        )
    name = getattr(persona, "name", "") or "the performer"
    return (
        f"You write walk-and-talk video scripts for {name}. He films himself walking, phone in "
        "hand, and says ONE sentence at a time: he reads a line, looks up, says it.\n\n"
        + _LANE_RULES[lane]
        + "\n\nHard rules:\n"
        "- script_phrases: the FULL script, one spoken sentence per line, short (3-14 words), "
        "the way he talks, never written or translated language. The last lines land the idea "
        "and stop.\n"
        "- bullets: 5 to 7 short bullets, the same video as talking points (the bullet version "
        "he can talk from instead of reading).\n"
        "- facebook_post: the same idea as a short post for his Facebook page, his voice, no "
        "hashtags, no long dashes.\n"
        "- interviewer_prompt: one question a friend could ask so he answers in his own words.\n"
        "- Never invent events, audiences, quotes or numbers as if they happened to him.\n"
        "- Never explain, hint at or guess how any effect is done.\n"
        "- Never prices, fees, budgets, money, debts. Never a client's, a lead's or a guest's "
        "name. Never mock another magician or mentalist.\n"
        "- No call to action of any kind: never ask the viewer for anything (no 'write to me', "
        "no 'comment', no 'follow', no link, no WhatsApp).\n"
        + _HOOK_RULE
        + "\n- beats: one beat for each bullet. Use stable phrase IDs p001, p002 and so on and map "
        "every beat to an ordered inclusive phrase range.\n"
        "- self_check: report honestly whether each rule holds.\n\n"
        + (voice + "\n\n" if voice else "")
        + "Return only JSON matching the schema."
    )


OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "bullets": {"type": "array", "items": {"type": "string"}, "minItems": 5, "maxItems": 7},
        "script_phrases": {"type": "array", "items": {"type": "string"}, "minItems": 6},
        "facebook_post": {"type": "string"},
        "interviewer_prompt": {"type": "string"},
        "hook_options": {
            "type": "array",
            "minItems": 3,
            "maxItems": 3,
            "items": {
                "type": "object",
                "required": ["id", "text", "question", "payoff_phrase_id", "moment_ids", "rationale"],
                "properties": {
                    "id": {"type": "string"},
                    "text": {"type": "string"},
                    "question": {"type": "string"},
                    "payoff_phrase_id": {"type": "string"},
                    "moment_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    "rationale": {"type": "string"},
                },
            },
        },
        "selected_hook_id": {"type": "string"},
        "beats": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "label", "bullet_index", "start_phrase_id", "end_phrase_id"],
                "properties": {
                    "id": {"type": "string"},
                    "label": {"type": "string"},
                    "bullet_index": {"type": "integer"},
                    "start_phrase_id": {"type": "string"},
                    "end_phrase_id": {"type": "string"},
                },
            },
        },
        "self_check": {
            "type": "object",
            "properties": {
                "one_idea": {"type": "boolean"},
                "no_method_revealed": {"type": "boolean"},
                "no_invented_memory": {"type": "boolean"},
                "no_money": {"type": "boolean"},
                "no_names": {"type": "boolean"},
                "no_call_to_action": {"type": "boolean"},
                "notes": {"type": "string"},
            },
        },
    },
    "required": [
        "bullets",
        "script_phrases",
        "facebook_post",
        "interviewer_prompt",
        "hook_options",
        "selected_hook_id",
        "beats",
        "self_check",
    ],
}


def build_prompt(cand: Any, lane: str, post_rules: str = "") -> str:
    evidence = [
        {
            "moment_id": str(c.get("moment_id") or ""),
            "source_kind": c.get("source_kind"),
            "excerpt_private": (c.get("excerpt_private") or "")[:800],
        }
        for c in (cand.citations_private or [])
        if isinstance(c, dict)
    ]
    allowed = [str(v) for v in (cand.moment_ids or [])]
    for item, fallback in zip(evidence, allowed, strict=False):
        if not item["moment_id"]:
            item["moment_id"] = fallback
    if not allowed:
        # T-29312: no stored moment ids, so show each citation's own source reference
        # rather than an empty id the writer would copy and the validator refuse.
        refs = [
            ref
            for c, ref in zip(cand.citations_private or [], citation_moment_ids(cand), strict=False)
            if isinstance(c, dict)
        ]
        for item, ref in zip(evidence, refs, strict=False):
            item["moment_id"] = item["moment_id"] or ref
    parts = []
    if post_rules:
        parts.append("HIS POST RULES (they always win):\n" + post_rules)
    parts.append(f"LANE: {lane}")
    parts.append(
        "SELECTED IDEA:\n"
        + json.dumps(
            {
                "title": cand.title,
                "lesson": cand.lesson,
                "public_angle": cand.public_angle,
                "reasons_to_care": cand.reasons_to_care,
                "editor_notes": cand.editor_notes,
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    parts.append(
        "EVIDENCE (for accuracy only; a story seed is a QUESTION for him, never his memory). "
        "Every hook's moment_ids must be copied verbatim from the moment_id values below:\n"
        + json.dumps(evidence, ensure_ascii=False, indent=1)
    )
    return "\n\n".join(parts)


# A narrated event in any lane: unambiguous first-person past tense openers. Narrower
# than lane_profile._INVENTED_MEMORY so "what I would change" (magic_clip) stays legal.
# 8-Dec: a woman's Hebrew ("אני זוכרת") and the French openers.
_INVENTED_EVENT = re.compile(
    r"(?:\b(?:I once|I remember|happened to me|last (?:week|month|year) I|"
    r"at (?:a|one) (?:wedding|event|show) I)\b|"
    r"(?<![֐-׿])(?:קרה לי|זכור לי|אני זוכרת|אני זוכר|פעם אחת|באחת ההופעות|בהופעה אחת|"
    r"בחתונה אחת|באירוע אחד|הופעתי)(?![֐-׿])|"
    r"\b(?:je me souviens|je m['’]en souviens|je me rappelle|je m['’]en rappelle|"
    r"(?:ça|cela|il|elle) m['’]est arrivée?|(?:un jour|une fois),? j['’](?:ai|étais)|"
    r"(?:la semaine dernière|le mois dernier|l['’]année dernière|l['’]an dernier),? j['’])(?!\w))",
    re.IGNORECASE,
)
# Hebrew words take one-letter prefixes (ה, ב, ל, ו, כ, ש, מ): "המחיר", "בתקציב".
_MONEY = re.compile(
    r"(?:₪|\$|\b(?:price|prices|budget|fee|fees|discount)\b|"
    r"(?<![֐-׿])[הבלוכשמ]?(?:שקלים|ש\"ח|מחיר|מחירים|תקציב|חובות|תזרים|משכורת)(?![֐-׿]))",
    re.IGNORECASE,
)
_ASK_HE = re.compile(
    r"(?<![֐-׿])ו?(?:כתבו לי|תכתבו לי|שלחו לי|תשלחו לי|כתבו בתגובות|תכתבו בתגובות|"
    r"תגיבו|עקבו|תעקבו|הירשמו|תירשמו|לינק בביו|קישור בביו|דברו איתי)(?![֐-׿])"
)

# Review 5-Oct: Hebrew glues one-letter prefixes onto a word ("כשהופעתי", "והסוד",
# "וראיתי"), and the bare-word checks above and in lane_profile missed every one. The
# writer's checks take up to three prefix letters.
_HE_PREFIX = r"(?<![֐-׿])[ובכלמשה]{0,3}"


def _he_words(*words: str) -> re.Pattern[str]:
    return re.compile(_HE_PREFIX + "(?:" + "|".join(re.escape(w) for w in words) + r")(?![֐-׿])")


_EVENT_HE = _he_words(
    "קרה לי", "זכור לי", "אני זוכרת", "אני זוכר", "פעם אחת", "באחת ההופעות", "בהופעה אחת",
    "בחתונה אחת", "באירוע אחד", "הופעתי",
)
_MEMORY_HE = _he_words(
    "הופעתי", "הייתי", "קרה לי", "זכור לי", "אני זוכרת", "אני זוכר", "פעם אחת", "באחת ההופעות",
    "בהופעה אחת", "בחתונה אחת", "באירוע אחד", "ראיתי", "אמרתי", "עשיתי", "ניחשתי",
    "גיליתי", "פגשתי",
)
_METHOD_HE = _he_words(
    "הסוד", "השיטה", "חשיפת", "חושף", "נחשף", "ככה עושים", "איך עושים את",
    "הפתרון של הטריק", "הטריק הוא", "הטריק פה", "הטריק כאן", "גימיק", "גימיקים",
)


def method_hit(text: str) -> re.Match[str] | None:
    """Talk about how an effect is done, English or (prefixed) Hebrew."""
    from tce.editorial.lane_profile import _METHOD_REVEAL

    return _METHOD_REVEAL.search(text) or _METHOD_HE.search(text)


def lane_errors(clean: dict[str, Any], lane: str) -> list[str]:
    """What breaks a lane rule in code. Empty = the packet may be saved."""
    from tce.editorial.lane_profile import (
        _INVENTED_MEMORY,
        PERFORMER,
        SEED_KIND,
        never_said,
        profile_for_lane,
    )

    profile = profile_for_lane(lane) or PERFORMER
    checks = profile.code_checks
    slot = profile.story_slot
    lane_def = profile.lane(lane)
    errors: list[str] = []
    phrases = list(clean.get("script_phrases") or [])
    public = [
        *clean.get("bullets", []),
        *phrases,
        str(clean.get("facebook_post") or ""),
        str(clean.get("interviewer_prompt") or ""),
        *[str(o.get("text") or "") for o in clean.get("hook_options") or []],
    ]
    for i, line in enumerate(phrases, 1):
        if slot in line:
            continue
        if re.search(r"[.!?…]\s+\S", line.strip()):
            errors.append(f"script line {i} holds more than one sentence: one sentence a line")
        if len(line.split()) > MAX_WORDS_PER_LINE:
            errors.append(f"script line {i} is too long to say in one breath ({len(line.split())} words)")
    for text in public if "method_reveal" in checks else []:
        hit = method_hit(text)
        if hit:
            errors.append(f"talks about how an effect is done ('{hit.group(0)}'); never reveal a method")
            break
    who = "he" if profile.possessive == "his" else "she"
    for text in public:
        bare = text.replace(slot, " ")
        hit = _INVENTED_EVENT.search(bare) or _EVENT_HE.search(bare)
        if hit:
            errors.append(
                f"narrates an event as {profile.possessive} ('{hit.group(0)}'); only {who} knows "
                "what happened"
            )
            break
    for text in public if "money" in checks else []:
        hit = _MONEY.search(text)
        if hit:
            errors.append(f"mentions money ('{hit.group(0)}'); never money or prices")
            break
    for text in public:
        hit = _ASK_HE.search(text)
        if hit:
            errors.append(f"no call to action is allowed: '{hit.group(0)}'")
            break
    for text in public:
        # 17-Dec (IH4U): a project the developer asked never to publish.
        name = never_said(profile, text)
        if name:
            errors.append(f"names '{name}', which must never be published")
            break
    if lane_def is not None and lane_def.slot_line:
        # 05-Nov (Chris): his poem is his; the script leaves exactly one line for it.
        own = profile.possessive
        if sum(1 for p in phrases if lane_def.slot_line in p) != 1:
            errors.append(
                f"a {lane} script has exactly one line {lane_def.slot_line} where {own} own "
                "poem goes; never write it for him"
            )
    if lane_def is not None and lane_def.source_kind == SEED_KIND:
        own = profile.possessive
        slots = [i for i, p in enumerate(phrases) if slot in p]
        if len(slots) != 1:
            errors.append(f"a {lane} script has exactly one line {slot} where {own} own story goes")
        for text in public:
            bare = text.replace(slot, " ")
            hit = _INVENTED_MEMORY.search(bare) or _MEMORY_HE.search(bare)
            if hit:
                errors.append(
                    f"narrates an event as {own} ('{hit.group(0)}'); a story seed stays questions "
                    f"around {own} own memory"
                )
                break
        if sum(1 for p in phrases if "?" in p) < 2:
            errors.append(f"a {lane} script is built from questions: at least two lines ask")
        if "?" not in str(clean.get("interviewer_prompt") or ""):
            errors.append(f"interviewer_prompt must be the memory question {who} answers")
    # One error per rule is enough to refuse; keep the list short and readable.
    return list(dict.fromkeys(errors))


def validate(data: Any, lane: str, *, news_terms: list[str] | None = None) -> dict[str, Any]:
    """The owner's shape rules (no LinkedIn post), then the lane's own rules."""
    from tce.editorial.packets import PacketValidationError, validate_packet_output

    clean = validate_packet_output(
        data, news_terms=news_terms, forbid_asks=True, require_linkedin=False
    )
    problems = lane_errors(clean, lane)
    if problems:
        raise PacketValidationError("; ".join(problems))
    return clean
