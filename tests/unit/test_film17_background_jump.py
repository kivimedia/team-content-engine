"""A loose foreground mask should not bring a blue backdrop between strands."""

from PIL import Image, ImageDraw

from tce.production.creatorz.engine.creatorz_reel.opening import OpeningRenderer


def test_blue_wall_replaced_through_loose_hair_matte_with_partial_strands():
    size = (240, 320)
    wall, target = (80, 170, 240, 255), (250, 240, 10, 255)
    frame = Image.new("RGBA", size, wall)
    photo = Image.new("RGB", size, target[:3])
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).rectangle((40, 42, 200, 290), fill=255)
    draw = ImageDraw.Draw(frame)
    draw.rectangle((56, 50, 188, 272), fill="#b9755b")
    draw.rectangle((95, 119, 136, 165), fill=wall)  # A matching blue detail on clothing
    draw.line((49, 70, 49, 210), fill=(50, 95, 130, 255))  # Half wall, half dark strand
    draw.line((50, 70, 50, 210), fill=(20, 20, 20, 255))
    plan = dict(id="background-jump", state="ready", picture="p", cue_s=1, end_s=4)
    renderer = OpeningRenderer(plan, size, None, lambda _: mask, {"p": photo})
    assert renderer.draw(frame, 0.9).tobytes() == frame.tobytes()
    midway = renderer.draw(frame, 1.08)
    result = renderer.draw(frame, 1.2)
    assert result.getpixel((45, 130)) == target  # The original mask leaves this gap blue.
    assert result.getpixel((52, 130)) == target
    assert wall[0] < midway.getpixel((45, 130))[0] < target[0]
    strand = result.getpixel((49, 130))
    expected = (135, 130, 15, 255)
    assert max(abs(a - b) for a, b in zip(strand, expected)) < 15
    for x in (50, 58, 119):
        assert result.getpixel((x, 130)) == frame.getpixel((x, 130))


def test_varied_backdrop_keeps_blue_foreground_edge():
    size = (240, 320)
    frame = Image.new("RGBA", size, "#aaa96a")
    ImageDraw.Draw(frame).rectangle((0, 0, 239, 180), fill="#50aaf0")
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).rectangle((40, 42, 200, 290), fill=255)
    plan = dict(id="background-jump", state="ready", picture="p", cue_s=1, end_s=4)
    renderer = OpeningRenderer(plan, size, None, lambda _: mask, {"p": Image.new("RGB", size, "red")})
    result = renderer.draw(frame, 1.3)
    assert result.getpixel((5, 130)) == (255, 0, 0, 255)
    assert result.getpixel((45, 130)) == frame.getpixel((45, 130))
