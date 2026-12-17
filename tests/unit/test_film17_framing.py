"""Frame-safe H06 and H09 layouts. All fixtures are generated locally."""
import pytest
from PIL import Image, ImageDraw

from tce.production.creatorz.engine.creatorz_reel.opening import OpeningRenderer


SIZE = (360, 640)
CAMERA = (19, 109, 204, 255)
PROOF = (243, 73, 9, 255)


def region(frame, color):
    pixels = [(x, y) for y in range(frame.height) for x in range(frame.width)
              if frame.getpixel((x, y)) == color]
    assert pixels, f"missing {color}"
    xs, ys = zip(*pixels)
    return min(xs), min(ys), max(xs) + 1, max(ys) + 1


@pytest.mark.parametrize("voice", [1.78, 0.2])
def test_comparison_centers_quiet_pair_and_leaves_caption_space_on_speech(voice):
    first = Image.new("RGBA", SIZE, CAMERA)
    second = Image.new("RGBA", SIZE, PROOF)
    plan = dict(state="ready", id="split-screen", end_s=3, duration=10,
                before_s=2.8, after_s=9.35, words=[dict(text="I", s=voice, e=voice + 0.1)])
    renderer = OpeningRenderer(plan, SIZE, lambda t: first if t < 5 else second, None, {})
    frame = renderer.draw(first, 0.4)
    x0, y0, x1, y1 = region(frame, CAMERA)
    x2, y2, x3, y3 = region(frame, PROOF)
    assert x0 < 8 and x1 <= 180 <= x2 and x3 > 352
    assert (y0, y1) == (y2, y3)
    if voice > 1.35:
        # Center the complete board including the title row, not just its stills.
        assert abs((y0 - 58) - (640 - y1)) < 6
        assert renderer.draw(first, 1.8).getpixel((200, 155)) == CAMERA
    else:
        assert y1 <= 640 * 0.69


@pytest.mark.parametrize("shape", [(1024, 1536), (180, 320), (1000, 400)])
def test_proof_keeps_the_camera_edges_and_phone_entirely_visible(shape):
    camera = Image.new("RGBA", SIZE, CAMERA)
    inset = Image.new("RGBA", shape, PROOF)
    for picture, edge1, edge2 in ((camera, "lime", "cyan"), (inset, "magenta", "yellow")):
        w, h = picture.size
        brush = ImageDraw.Draw(picture)
        brush.rectangle((0, 0, w - 1, h // 15), fill=edge1)
        brush.rectangle((0, h - h // 15, w - 1, h - 1), fill=edge2)
    plan = dict(state="ready", id="proof-pop", cue_s=0.4, end_s=3.0, picture="p")
    renderer = OpeningRenderer(plan, SIZE, lambda t: camera, None, {"p": inset})
    before = renderer.draw(camera, 0.2)
    assert before.tobytes() == camera.tobytes()
    result = renderer.draw(camera, 1.0)
    _, top, _, _ = region(result, (0, 255, 0, 255))
    _, _, _, bottom = region(result, (0, 255, 255, 255))
    x0, proof_top, x1, _ = region(result, (255, 0, 255, 255))
    _, _, _, proof_bottom = region(result, (255, 255, 0, 255))
    assert top < proof_top
    assert bottom - top >= 640 * 0.32
    assert proof_bottom <= 640 * 0.76
    if shape[1] > shape[0]:
        assert proof_bottom - proof_top >= 640 * 0.48
        assert x1 - x0 >= 360 * 0.48
    else:
        assert x1 - x0 >= 360 * 0.85
    assert renderer.draw(camera, 3.1).tobytes() == camera.tobytes()
