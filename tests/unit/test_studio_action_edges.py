"""Timeline boundaries reproduced from short phone recordings, with no private media."""
from PIL import Image

from tce.production.creatorz.engine.creatorz_reel import opening

SIZE = (270, 480)
LIVE = Image.new("RGBA", SIZE, "navy")
AFTER = Image.new("RGBA", SIZE, "crimson")


def test_comparison_returns_to_speaking_face_after_the_silent_lead():
    plan = dict(id="split-screen", state="ready", before_s=2.8, after_s=9.35, end_s=3,
                duration=10, words=[dict(s=1.78, e=1.86, text="I")])
    painter = opening.OpeningRenderer(plan, SIZE, lambda t: LIVE if t < 5 else AFTER, None, {})
    assert painter.draw(LIVE, 1.5).getpixel((10, 80)) == AFTER.getpixel((10, 80))
    assert painter.draw(LIVE, 1.80).getpixel((10, 80)) == LIVE.getpixel((10, 80))


def test_countdown_reaches_zero_at_deadline_on_phone_clock(monkeypatch):
    labels = []
    monkeypatch.setattr(opening, "_text", lambda f, text, *a, **kw: labels.append(text))
    plan = dict(id="beat-the-clock", state="ready", target="Mix", challenge_start_s=0,
                challenge_end_s=10, duration=10+1/30, end_s=10+1/30, frame_s=1/30)
    painter = opening.OpeningRenderer(plan, SIZE, lambda t: LIVE, None, {})
    painter.draw(LIVE, 9.8)
    assert "0 s" not in labels
    painter.draw(LIVE, 10 - 1/30)
    assert "0 s" in labels


def test_outline_does_not_cross_centered_speakers_mouth_or_the_caption():
    from PIL import ImageChops, ImageDraw
    plan = dict(id="outline-behind-title", state="ready", title="Big Ideas", end_s=3)
    mask = Image.new("L", SIZE)
    ImageDraw.Draw(mask).rectangle((80, 45, 190, 479), fill=255)
    painter = opening.OpeningRenderer(plan, SIZE, lambda t: LIVE, lambda t: mask, {})
    frame = painter.draw(LIVE, 0.2)
    box = ImageChops.difference(frame.convert("RGB"), LIVE.convert("RGB")).getbbox()
    # The previous band crossed the lower lip and chin on close-ups.
    # The outline now sits over the hairline with clear top padding.
    assert box and 0.02 * SIZE[1] <= box[1] < box[3] < 0.13 * SIZE[1]
    assert box[2] - box[0] > 0.75 * SIZE[0]
