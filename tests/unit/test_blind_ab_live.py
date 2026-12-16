"""A ready-made A/B split must stay live from the first syllable to the vote."""

import pytest
from PIL import Image, ImageDraw

from tce.hooks import catalog, edit_open
from tce.production.creatorz.engine.creatorz_reel import cut
from tce.production.creatorz.engine.creatorz_reel.opening import OpeningRenderer


SIZE = (180, 320)


def selection(winner="B", sentence="I prefer the second one"):
    words = [{"text": text, "s": i * 0.25 + 5, "e": i * 0.25 + 5.2}
             for i, text in enumerate(sentence.split())]
    take = {"out_in": 0, "out_out": 8, "pick": 0, "text": sentence, "owords": words}
    return edit_open.recipe(catalog.BY_ID["blind-ab"], [take],
                            inputs={"a_s": .3, "b_s": 2.9, "winner": winner})


def shot(t, divider=True):
    img = Image.new("RGB", SIZE, (40 + round(10 * t), 25, 30))
    draw = ImageDraw.Draw(img)
    draw.rectangle((90, 0, 179, 319), fill=(50, 40, 30 + round(15 * t)))
    if divider:
        draw.rectangle((89, 0, 90, 319), fill="#ededed")
    return img


@pytest.mark.parametrize("winner,phrase", [("B", "I prefer the second one"), ("A", "The winner is A")])
def test_live_ab_preserves_both_speaking_sides_until_the_verified_choice(winner, phrase):
    recipe = selection(winner, phrase)
    renderer = OpeningRenderer(recipe, SIZE, shot, None, {})
    labels = []
    for t in (.1, .8, 2.4, 5.7, 5.8, 7.2):
        base = shot(t)
        picture = renderer.draw(base, t).convert("RGB")
        assert picture.crop((0, 65, 180, 320)).tobytes() == base.crop((0, 65, 180, 320)).tobytes()
        # Inspect the full badge. The letter itself can cover the center pixel.
        labels.append([picture.crop((x - 10, 29, x + 10, 44)).tobytes() for x in (45, 135)])
    assert recipe["ab_reveal_s"] == 5.75
    assert labels[0][0] != labels[0][1]
    assert all(label.count(bytes((20, 36, 54))) > 150 for label in labels[0])
    assert labels[:4] == [labels[0]] * 4
    changed = [side for side, a, b in zip("AB", labels[0], labels[4]) if a != b]
    assert changed == [winner]
    assert labels[5] == labels[4]


def test_ordinal_or_disagreement_cannot_move_the_verified_choice():
    assert "ab_reveal_s" not in selection("A", "I prefer the second one")
    assert "ab_reveal_s" not in selection("B", "Watch the second hand")


def test_single_camera_with_a_transient_divider_keeps_distinct_marked_views():
    renderer = OpeningRenderer(selection(), SIZE, lambda t: shot(t, t < 1), None, {})
    pair = renderer.draw(shot(.1), .1).convert("RGB")
    assert pair.getpixel((18, 150)) == shot(.3).getpixel((30, 150))
    assert pair.getpixel((108, 150)) == shot(2.9).getpixel((30, 150))


def test_ab_framing_never_punches_into_just_one_side():
    def frame(opening):
        plan = {"studio_opening": opening}
        return cut.frame_shots([{"src_in": 0, "src_out": 2}], [None], [1.3], 30, plan, None)[0]

    wide = frame(selection())
    assert wide["scale"] == 1 and wide["push"] == 0
    assert tuple(wide["crop"]) == (0, 0, cut.W, cut.H)
    assert frame({"id": "another"})["scale"] == 1.3
