"""Named spoken hooks reach the script writer (T-26443).

Ziv, 29-Nov-2026, picked a reel whose opening is outcome, three pains back to back,
then the solution, and asked for it in TCE's scripting. It is a spoken hook (words),
not a visual opening, so it lives beside the hook rule, not in catalog.HOOKS.
"""

from __future__ import annotations

import re

from tce.editorial import packets, spoken_hooks, voice
from tce.hooks import catalog


def test_outcome_and_three_pains_is_a_named_spoken_hook():
    hook = spoken_hooks.BY_ID["outcome-three-pains"]
    assert hook.name == "Outcome and three pains"
    assert [p.id for p in hook.parts] == ["outcome", "pains", "solution"]
    # The template carries the three back-to-back pains between the outcome and the solution.
    t = hook.template
    assert t.startswith("If you want [the outcome")
    assert t.index("[pain one]") < t.index("[pain two]") < t.index("[pain three]") < t.index("[the solution")
    assert hook.source == "https://www.facebook.com/share/r/1E716eXBGU/"


def test_the_event_owner_example_has_an_outcome_three_pains_and_the_solution():
    ex = spoken_hooks.OUTCOME_PAIN.example
    assert ex.startswith("If you want a party where every kid stays busy")
    m = re.search(r"instead of (.+?) - you will love this$", ex)
    assert m, ex
    pains = [p.strip() for p in re.split(r",\s*(?:or\s+)?", m.group(1)) if p.strip()]
    assert pains == ["chaos at the cake", "bored older kids", "parents checking the clock"]


def test_the_example_passes_his_voice_rules():
    for text in (spoken_hooks.OUTCOME_PAIN.example, spoken_hooks.OUTCOME_PAIN.template):
        assert voice.banned_hits(text) == [], text
        assert "?" not in text


def test_it_is_not_a_visual_opening():
    visual_ids = {h.id for h in catalog.HOOKS}
    assert not visual_ids & set(spoken_hooks.BY_ID)


def test_the_packet_writer_gets_it_and_keeps_the_hook_rule():
    system = packets.SYSTEM_PROMPT
    assert voice.HOOK_RULE in system
    assert '"Outcome and three pains"' in system
    assert spoken_hooks.OUTCOME_PAIN.template in system
    assert spoken_hooks.OUTCOME_PAIN.example in system
    assert "AT MOST ONE opening" in system
    assert "never the first (selected) opening" in system
    # The hook rule still comes first: a named hook is an allowed shape, not the default.
    assert system.index(voice.HOOK_RULE) < system.index("Named spoken hooks")


def test_more_openings_and_the_voice_critic_know_it():
    assert spoken_hooks.OUTCOME_PAIN.template in packets.MORE_HOOKS_SYSTEM
    assert packets.MORE_HOOKS_SYSTEM.rstrip().endswith("Return only JSON matching the schema.")
    assert "Outcome and three pains" in packets.VOICE_PASS_SYSTEM
    assert packets.VOICE_PASS_SYSTEM.rstrip().endswith("Return only JSON matching the schema.")


def test_an_opening_says_which_spoken_hook_it_uses():
    assert spoken_hooks.named_in("Outcome and three pains: the planner's own words") is spoken_hooks.OUTCOME_PAIN
    assert spoken_hooks.named_in("  outcome and three pains: lower case") is spoken_hooks.OUTCOME_PAIN
    assert spoken_hooks.named_in("Contradicts the belief that kids need more games") is None
    assert spoken_hooks.named_in(None) is None
