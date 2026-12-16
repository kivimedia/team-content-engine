"""Rebuild the twelve pilot examples. Usage: PYTHONPATH=src python scripts/render_trend_demos.py

Original illustrated motion, plus synthetic narration recovered from our versioned
examples (never a live upload). No stock/API or remote assets. Pass slugs to render a subset.
"""

import asyncio
from functools import lru_cache
from math import cos, pi, sin
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFilter

from tce.hooks import montage
from tce.production.creatorz.engine.creatorz_reel import draw, layout

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "1a528ec1e2c0dfc3b3b9cef6c35a978b560952df"
OUTPUT = Path("src/tce/hooks/studio_demos/formats")
W, H = 540, 960
INK = (23, 40, 44)
PAPER = (255, 249, 231)
OCHRE = (242, 166, 46)
BLUE = (41, 117, 159)
DARK = (72, 66, 65)
CLAY = (187, 107, 77)
IVORY = (226, 211, 182)
TEAL = (38, 113, 107)


def ease(t):
    t = max(0.0, min(t, 1.0))
    return t * t * (3 - 2*t)


def shade(col, amount):
    return tuple(max(0, min(255, int(c * amount))) for c in col)


def blend(a, b, p):
    return tuple(round(x * (1-p) + y*p) for x, y in zip(a, b, strict=True))


@lru_cache(8)
def studio(cool):
    """Sunlight on plaster and a warm, full-bleed wooden workbench."""
    top, wall = ((219, 239, 224), (123, 166, 162)) if cool else ((255, 228, 193), (196, 122, 82))
    board = Image.new("RGB", (W, H))
    pen = ImageDraw.Draw(board)
    for y in range(H):
        color = blend(top, wall, y/440) if y < 440 else blend((221, 172, 122), (151, 91, 63), (y-440)/520)
        pen.line((0, y, W, y), color)
    light = Image.new("RGBA", board.size)
    pen = ImageDraw.Draw(light)
    for x in (50, 245, 440, 635):
        pen.polygon([(x, -50), (x+165, -50), (x-210, 475), (x-375, 475)], (255, 250, 216, 78))
    board.paste(light.filter(ImageFilter.GaussianBlur(6)), mask=light.filter(ImageFilter.GaussianBlur(6)))
    pen = ImageDraw.Draw(board, "RGBA")
    rng = random.Random(31)
    for _ in range(1250):
        x, y = rng.randrange(-190, W), rng.randrange(442, H)
        pen.line((x, y, x+rng.randrange(40, 250), y-3), (65, 28, 18, rng.randrange(3, 16)))
    for y in (494, 630, 865):
        pen.line((0, y, W, y-12), (101, 48, 30, 80), width=2)
        pen.line((0, y+3, W, y-9), (255, 235, 198, 85), width=2)
    return board


def ellipse(pen, x, y, w, h, color):
    pen.ellipse((round(x-w), round(y-h), round(x+w), round(y+h)), color)


def shadow(img, x, y, radius):
    area = int(radius * 2.8), int(radius * 0.68)
    mask = Image.new("L", area)
    ellipse(ImageDraw.Draw(mask), area[0]/2, area[1]/2, radius, radius * 0.15, 150)
    img.paste((50, 20, 15), (int(x-radius*1.15), int(y-radius*0.31),
                             int(x-radius*1.15)+area[0], int(y-radius*0.31)+area[1]),
              mask.filter(ImageFilter.GaussianBlur(max(1, int(radius*0.09)))))


def label(img, text, x, y, size, max_w=450, fg=PAPER, bg=INK):
    pen = ImageDraw.Draw(img)
    f = draw.fit(text, 780, size, max_w, min_size=15)
    if bg:
        r = round(f.getlength(text) * 0.5) + 17
        h = round(size * 0.54) + 9
        pen.rounded_rectangle((x-r, y-h, x+r, y+h), 14, bg)
    pen.text((x, y - 1), text, font=f, fill=fg, anchor="mm")


def brush(img, x, y):
    pen = ImageDraw.Draw(img)
    pen.line((x, y, x+255, y-280), INK, 24)
    pen.line((x+24, y-27, x+252, y-278), OCHRE, 17)
    pen.line((x+16, y-18, x+68, y-76), (89, 110, 101), 30)
    pen.line((x+13, y-20, x+64, y-75), PAPER, 5)
    pen.polygon([(x-14, y+9), (x+7, y-32), (x+32, y-9), (x, y+16)], (89, 47, 31))
    ellipse(pen, x-6, y+9, 12, 9, BLUE)


def cup(img, x, y, r, phase, color=IVORY, *, height=1.50, rim=1, handle=1, spots=False, shine=True):
    """Turn the cup around its vertical axis. Glaze and pinholes travel with the clay."""
    base = y + round(r*0.72)
    top = base - round(r * height)
    shadow(img, x, base+round(r*0.17), r*1.15)
    pen = ImageDraw.Draw(img)
    if handle > 0:
        for k, col, thickness in ((1, shade(color, 0.62), 0.205), (0.98, color, 0.16), (1.02, shade(color, 1.18), 0.038)):
            pen.arc((x+int(0.45*r), top+int(r*0.17), x+int((0.98+0.51*handle)*r*k), base-int(r*0.18)),
                    253, 105, fill=col, width=max(1, int(thickness*r)))
    for dx in range(-r, r+1):
        s = dx / r
        perspective = (1-s*s)**0.5
        z = int(perspective * r * 0.22)
        light = 0.68 + 0.35 * perspective - 0.16*s + (0.13 * max(0, 1 - abs(s+0.52)*7) if shine else 0)
        pen.line((x+dx, top, x+dx, base+z), shade(color, light))
        if (s+1)*0.5 < rim:
            pen.line((x+dx, top, x+dx, top+z+int(r*(0.12+0.024*cos(15*s+phase)))), shade(BLUE, light))
    if spots:
        rng = random.Random(124)
        for _ in range(340):
            angle = phase + rng.uniform(-pi, pi)
            level = rng.uniform(0.10, 0.92)
            size = rng.uniform(0.002, 0.021)*r
            if cos(angle) > 0.05:
                ellipse(pen, x+sin(angle)*r*0.985, top + (base-top)*level + cos(angle)*r*0.22,
                        size*cos(angle), size, shade(color, 0.49))
    if not shine:
        for level in range(1, 9):
            yy = top + int(level/10 * (base-top))
            pen.arc((x-r, yy-r*0.22, x+r, yy+r*0.22), 10, 169, shade(color, 0.92), 2)
    ellipse(pen, x, top, r, r*0.22, BLUE if rim >= 1 else shade(color, 1.18))
    ellipse(pen, x, top, r*0.94, r*0.175, shade(color, 0.55))
    ellipse(pen, x, top+r*0.052, r*0.77, r*0.109, shade(color, 0.79))
    if rim >= 1:
        pen.arc((x-r+4, top-r*0.218, x+r-4, top+r*0.218), 105, 160, PAPER, max(1, r//37))
    if shine:
        pen.rounded_rectangle((x-r*0.65, top+r*0.41, x-r*0.61, min(base, top+r*1.02)), 5, shade(color, 1.20))


def tiles(img, p, compare=False, centers=(130, 270, 410)):
    pen = ImageDraw.Draw(img)
    for n, x in enumerate(centers):
        y = round(434-50*ease((p-0.14*n)*2)) if n == 1 else 434
        shadow(img, x, 562, 65)
        col = (OCHRE, BLUE, TEAL)[n]
        pen.rounded_rectangle((x-62, y-113, x+62, y+127), 18, (137, 80, 55))
        pen.rounded_rectangle((x-62, y-123, x+62, y+116), 18, IVORY)
        pen.rounded_rectangle((x-58, y-72, x+58, y+112), 12, col)
        ellipse(pen, x, y-96, 10, 10, (89, 59, 40))
        pen.line((x-46, y-46, x-46, y+78), shade(col, 1.28), 4)
        if compare:
            label(img, str(n+1), x, y+48, 32, bg=None)
    if compare and p > 0.45:
        x = centers[1]
        pen.rounded_rectangle((x-69, 254, x+69, 518), 22, outline=PAPER, width=4)


def wheel(img, p):
    pen = ImageDraw.Draw(img)
    ellipse(pen, 260, 562, 229, 74, INK)
    ellipse(pen, 260, 538, 229, 74, (172, 172, 155))
    for r in range(220, 40, -25):
        pen.ellipse((260-r, 538-r*0.32, 260+r, 538+r*0.32), outline=(88, 92, 80), width=2)
    for n in range(6):
        t = 2*pi*n/6 + p*10
        ellipse(pen, 260+202*cos(t), 538+64*sin(t), 10, 4, PAPER)
    grow = ease(p*1.3)
    cup(img, 260, 434, round(156-23*grow), 5*p, CLAY, height=0.52+1.1*grow,
        rim=0, handle=0, shine=False)


def paint(img, p):
    t = ease(p*1.2)
    cup(img, 234, 449, 150, 0, rim=t)
    x = 84+300*t
    y = 335+33*(1-(2*t-1)**2)**0.5
    brush(img, x+round(240*ease(6*p-5)), y-round(130*ease(6*p-5)))


def finish(img, p):
    cup(img, 232, 410+int(17*p), 148+int(13*p), 0.72*p, rim=1, spots=True, handle=0.64+0.36*ease(p*1.5))
    pen = ImageDraw.Draw(img)
    for i in range(3):
        t = (p*1.25+i/3) % 1
        x, y = 180+50*i+12*cos(6*t), 270-70*t
        r = 16*sin(t*pi)
        for j in range(4):
            a = pi/2 * j
            pen.line((x, y, x+r*cos(a), y+r*sin(a)), PAPER, max(1, round(4*sin(pi*t))))


def books(img, p, second):
    """Original type and drawing per title. They are illustrations, never copied covers."""
    cover = BLUE if second else CLAY
    obj = Image.new("RGBA", (310, 422))
    pen = ImageDraw.Draw(obj)
    pen.rounded_rectangle((0, 0, 308, 420), 11, INK)
    pen.rounded_rectangle((7, 8, 303, 415), 9, PAPER)
    pen.rounded_rectangle((0, 0, 308, 404), 9, cover)
    pen.rectangle((13, 1, 19, 403), shade(cover, 0.62))
    pen.rectangle((22, 1, 24, 403), shade(cover, 1.18))
    if second:
        for i in range(24):
            a = i*pi/12
            r = 100 if i%2 else 77
            pen.line((166+32*cos(a), 282+32*sin(a), 166+r*cos(a), 282+r*sin(a)), OCHRE, 7)
        ellipse(pen, 166, 282, 22, 22, PAPER)
    else:
        ellipse(pen, 166, 269, 89, 89, OCHRE)
        pen.polygon([(48, 347), (120, 222), (179, 347)], INK)
        pen.polygon([(125, 347), (215, 187), (281, 347)], TEAL)
        pen.polygon([(191, 230), (215, 187), (237, 240), (213, 227)], PAPER)
    label(obj, "BIG" if second else "ART AND", 164, 64, 51, 237, bg=None)
    label(obj, "MAGIC" if second else "FEAR", 164, 120, 54, 250, bg=None)
    angle = (-4 if second else 4) + 3*cos(p*pi)
    obj = obj.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    x = round(270 + (1-ease(p*7))*32)
    shadow(img, x, 646, 155)
    img.paste(obj, (x-obj.width//2, 425-obj.height//2), obj)
    label(img, "B" if second else "A", 270, 125, 58, bg=INK)


def draw_cost(img, n, p):
    if n == 0:
        wheel(img, p)
    elif n == 1:
        paint(img, p)
    elif n == 2:
        pen = ImageDraw.Draw(img)
        shadow(img, 270, 550, 160)
        pen.rectangle((132, 308, 408, 536), (184, 112, 54))
        cup(img, 235, round(316+154*ease(p*1.25)), 94, 0.2, rim=1, spots=True)
        pen.rectangle((132, 367, 408, 558), (219, 151, 79))
        pen.rectangle((240, 367, 295, 458), (249, 197, 133))
        d = min(1.0, p*1.6)
        for a, b in ((132, -1), (408, 1)):
            pen.polygon([(a, 367), (a, 310), (a+b*(72-176*d), 255+33*d),
                         (a+b*(72-176*d), 300+52*d)], (250, 198, 125))
    else:
        panel = ImageDraw.Draw(img)
        panel.rounded_rectangle((64, 221, 476, 605), 12, PAPER)
        for j, (item, amount) in enumerate((("Clay", "$3"), ("Glaze", "$2"), ("Packing", "$1"), ("Total", "$6"))):
            y = 288+j*79
            label(img, item, 172, y, 34, fg=INK, bg=None)
            label(img, amount, 376, y, 42, fg=TEAL if j == 3 else INK, bg=None)
        panel.line((106, 486, 434, 486), INK, 4)


def pair(img, p):
    for j, color in enumerate((DARK, BLUE)):
        cup(img, 118 + j*241, 425+int(12*sin((p+j)*pi)), 88, p, color,
            spots=bool(j), rim=0, shine=bool(j))


def presenter(second, p):
    """An illustrated potter looks towards the test and raises the fired mug."""
    inset = Image.new("RGB", (185, 301), (242, 218, 193))
    pen = ImageDraw.Draw(inset)
    y = round(114 + 4*sin(10*p))
    skin = (177, 101, 66)
    ellipse(pen, 103, y-22, 65, 85, INK)
    ellipse(pen, 111, 265, 109, 87, TEAL)
    pen.rounded_rectangle((80, y+32, 127, 212), 22, skin)
    ellipse(pen, 99, y, 52, 69, (206, 128, 82))
    ellipse(pen, 151, y+6, 9, 16, skin)
    ellipse(pen, 69, y-62, 34, 26, INK)
    ellipse(pen, 127, y-65, 41, 30, INK)
    for x in (73, 115):
        pen.arc((x-12, y-23, x+11, y-11), 180, 355, INK, 3)
        if 0.46 < p < 0.51:
            pen.line((x-7, y, x+7, y), INK, 3)
        else:
            ellipse(pen, x, y, 10, 7, PAPER)
            ellipse(pen, x-(1 if second else 5), y, 5, 6, INK)
    pen.line([(92, y+4), (88, y+17), (95, y+17)], skin, 3)
    speech = (second and p<0.68) or (not second and (p<0.16 or 0.35<p<0.78))
    if speech:
        ellipse(pen, 93, y+35, 11, 2+7*abs(sin(36*p)), INK)
    else:
        pen.arc((78, y+18, 110, y+40), 18, 162, INK, 3)
    if second:
        x = 69
        q = ease(3*p)
        h = round(351-121*q)
        cup(inset, x, h, 52, 0.28*p, rim=1, spots=True)
        for j in range(3):
            pen.rounded_rectangle((x-63, h+10*j, x-32+4*j, h+10*j+10), 6, (206, 128, 82))
    pen.rounded_rectangle((1, 1, 183, 299), 6, outline=PAPER, width=5)
    return inset


def shot(slug, n, p):
    img = studio(n % 2 == 0).copy()
    if slug == "book-alphabet":
        books(img, p, n == 1)
    elif slug == "sourced-reaction":
        # Keep the same test artifact and credit in view while attention shifts to the rim.
        img = studio(True).copy()
        label(img, "Source: Studio glaze test", 270, 121, 27)
        tiles(img, 1.0 if n else min(1.0, 0.32+p), compare=True, centers=(91, 229))
        img.paste(presenter(n, p), (318, 309))
    elif slug == "beat-montage":
        if n == 0:
            wheel(img, p)
        elif n == 1:
            paint(img, p)
        elif n == 2:
            # A hot kiln vents, the door opens and the fired clay cools to a clear finish.
            pen = ImageDraw.Draw(img)
            pen.rounded_rectangle((41, 182, 499, 630), 28, INK)
            pen.rounded_rectangle((62, 204, 478, 606), 22, blend(OCHRE, CLAY, p))
            cup(img, 244, 438, 122, 0.1, blend((248, 153, 45), IVORY, p), spots=True)
            left = round(56+456*ease(p*1.5))
            pen.rounded_rectangle((left, 192, left+424, 616), 20, (112, 136, 133))
            pen.rounded_rectangle((left+35, 347, left+62, 461), 12, INK)
            for i in range(4):
                pen.line((left+140, 347+25*i, left+290, 347+25*i), INK, 6)
        else:
            finish(img, p)
    elif slug == "what-it-costs":
        draw_cost(img, n, p)
    elif slug == "blind-comparison":
        if n < 2:
            cup(img, 231, 421, 157, 0.65*p, DARK if n == 0 else BLUE, rim=0,
                spots=n == 1, shine=n == 1, handle=0.68+0.32*sin(p*pi))
        else:
            # Reunite both anonymous cups, then bring the winner closer on the spoken verdict.
            q = ease((p-0.24)*3.2)
            cup(img, round(118-260*q), 425, 88, p, DARK, rim=0, shine=False)
            cup(img, round(359-129*q), 426, 88+int(76*q), 0.72*p, BLUE, rim=0, spots=True)
    elif slug == "progress-series":
        if n == 0:
            wheel(img, p)
        elif n == 1:
            pair(img, p)
        else:
            cup(img, 202, 424, 150, 0.12*p, rim=1)
            q = min(1.0, ease(1.5*p))
            pen = ImageDraw.Draw(img)
            pen.arc((269, 337, 426, 505), -68, -67+round(q*143), BLUE, 22)
            a = (-68+143*q)*pi/180
            brush(img, 347+70*cos(a), 421+78*sin(a))
    elif slug == "expectation-reality":
        if n == 0:
            wheel(img, p)
        else:
            finish(img, p)
    elif slug == "day-in-the-life":
        if n == 0:
            wheel(img, p)
        else:
            pair(img, p)
    elif slug == "comment-test":
        if n == 0:
            cup(img, 230, 425, 154, p, CLAY, rim=0, shine=False, handle=0.42+0.58*p)
        elif n == 1:
            paint(img, p)
        else:
            finish(img, p)
    elif slug == "never-again":
        if n == 0:
            tiles(img, p)
            for j in range(2):
                x, y = 202+136*j, 246
                t = ease((p-0.23*j-0.38)*4)
                ImageDraw.Draw(img).line((x, y, x+(1-2*j)*136*t, y+254*t), INK, 12)
        elif n == 1:
            pair(img, p)
            pen = ImageDraw.Draw(img, "RGBA")
            pen.rectangle((0, 200, 270, 590), (255, 189, 31, int(76*p)))
            pen.rectangle((270, 200, 539, 590), (29, 114, 228, int(76*p)))
        else:
            finish(img, p)
    elif slug == "search-demo":
        if n == 0:
            cup(img, 236, 457, 130, p, CLAY, rim=0, shine=False)
            label(img, "Which glaze?"[:1+int(12*ease(p*1.55))]+"|", 270, 235, 37, fg=INK, bg=PAPER)
        elif n == 1:
            tiles(img, p, compare=True, centers=(183, 355))
        else:
            finish(img, p)
    elif slug == "good-better-best":
        if n == 0:
            tiles(img, p)
        elif n == 1:
            pair(img, p)
        else:
            finish(img, p)
    else:
        raise ValueError(slug)
    return img


# Times measured in our narration tracks. The top label is independent of the
# spoken phrase, so a short headline never consumes the first clause of speech.
STORIES = {
    "beat-montage": (6, [(0, "SHAPE"), (1.5, "GLAZE"), (3, "FIRE"), (4.5, "REVEAL")], []),
    "sourced-reaction": (6.5, [(0, ""), (3.83, "")], [
        (0, "Source."), (1.39, "Here is our own glaze test."),
        (3.83, "Take a look at the color"), (4.75, "on the finished cup.")]),
    "book-alphabet": (5, [(0, ""), (2.5, "")], []),
    "good-better-best": (10.625, [(0, "GOOD"), (3.23, "BETTER"), (6.75, "BEST")], [
        (1.16, "Try a color swatch."), (3.23, ""), (4.33, "Compare two fired cups."),
        (6.75, ""), (7.98, "Check the glaze"), (8.71, "on your actual shape.")]),
    "never-again": (10.875, [(0, "01"), (3.33, "02"), (7.10, "03")], [
        (1.24, "Skipping the test tile."), (3.33, ""), (4.35, "Comparing colors"),
        (5.13, "under different lights."), (7.10, ""), (8.22, "Choosing before"),
        (8.88, "I see the fired cup.")]),
    "what-it-costs": (8.25, [(0, "CLAY"), (2.15, "GLAZE"), (4.22, "PACKING"), (6.21, "TOTAL")], [
        (0, "Clay is three dollars."), (2.15, "Glaze is two dollars."), (4.22, "Packing is one dollar."),
        (6.21, "Total, six dollars.")]),
    "search-demo": (9.625, [(0, "QUESTION"), (3.71, "TRY"), (6.2, "RESULT")], [
        (1.53, "How do I choose a glaze?"), (3.71, "Try two fired test tiles."), (6.2, ""),
        (7.39, "Choose the blue rim"), (8.22, "for this mug.")]),
    "expectation-reality": (7.75, [(0, "EXPECTATION"), (4.33, "REALITY")], [
        (1.76, "The raw clay tells"), (2.53, "the whole story."), (4.33, ""),
        (5.58, "The kiln gives it"), (6.25, "this blue rim.")]),
    "comment-test": (9.125, [(0, "COMMENT"), (3.71, "TEST"), (5.97, "VERDICT")], [
        (1.38, "Will that rim really"), (2.14, "turn blue?"), (3.71, "Test the glaze on a sample."),
        (5.97, ""), (7.25, "The fired rim is blue.")]),
    "progress-series": (11, [(0, "DAY ONE"), (3.34, "PROGRESS"), (7.21, "NEXT")], [
        (1.30, "Choose a cup finish."), (3.34, ""), (4.74, "Two samples have"),
        (5.37, "survived the kiln."), (7.21, ""), (8.53, "Test the same glaze"), (9.41, "on the handle.")]),
    "day-in-the-life": (6.625, [(0, "8:30 AM"), (3.08, "2:15 PM")], [
        (1.23, "We shape the first cup."), (3.08, ""), (4.42, "We compare"), (4.99, "the fired glazes.")]),
    "blind-comparison": (8.75, [(0, "A"), (2.73, "B"), (4.95, "REVEAL")], [
        (0.25, "The dark cup has"), (0.94, "a satin finish."), (2.73, "The blue cup is speckled."),
        (4.95, ""), (6.14, "Blue makes the texture"), (7.23, "easier to see.")]),
}


def frame(slug, t):
    length, actions, captions = STORIES[slug]
    index = max(i for i, (at, _) in enumerate(actions) if at <= t)
    at, title = actions[index]
    until = actions[index+1][0] if index+1 < len(actions) else length
    p = (t-at) / (until-at)
    img = shot(slug, index, p)
    if title:
        label(img, title, 264, 134, 49, fg=INK, bg=PAPER if index+1 < len(actions) else OCHRE)
    caption = next((text for start, text in reversed(captions) if start <= t), "")
    if caption:
        label(img, caption, 261, round(layout.CAP_Y*H/layout.H), 37, 423)
    return img


def render(slug):
    length = STORIES[slug][0]
    fps = 30 if slug == "beat-montage" else 24
    print(f"{slug}   {length:.2f} s", flush=True)
    path = ROOT / OUTPUT / (slug+".mp4")
    with TemporaryDirectory(dir=path.parent) as scratch:
        temp = Path(scratch)
        output = temp / "frames.mp4"
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
               "-r", str(fps), "-i", "-"]
        if slug != "beat-montage":
            old = temp / "narration.mp4"
            with old.open("wb") as stream:
                subprocess.run(["git", "show", f"{BASELINE}:{OUTPUT}/{slug}.mp4"], cwd=ROOT, stdout=stream, check=True)
            cmd += ["-i", str(old), "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "96k"]
            if slug == "book-alphabet":
                # Give each book 2.5 seconds without stretching the voice or cutting words.
                cmd += ["-af", "asplit=2[a][b];[a]atrim=end=1.5,apad=whole_dur=2.15[one];"
                        "[b]atrim=start=1.5,asetpts=PTS-STARTPTS[two];[one][two]concat=n=2:v=0:a=1,apad=whole_dur=5"]
        cmd += ["-threads", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
                "-crf", "17", "-movflags", "+faststart", "-t", str(length), str(output)]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as process:
            for k in range(round(length*fps)):
                process.stdin.write(frame(slug, k/fps).tobytes())
            process.stdin.close()
            if process.wait():
                raise RuntimeError(f"Encoding failed for {slug}")
        if slug == "beat-montage":
            spans = [[1.5*i, 1.5*(i+1)] for i in range(4)]
            chosen = asyncio.run(montage.select_spans(output, spans, length))
            if chosen != spans:
                raise RuntimeError("Missing a beat or a distinct shot in the demo.")
            asyncio.run(montage.render(output, path, chosen))
        else:
            output.replace(path)


if __name__ == "__main__":
    for slug in sys.argv[1:] or STORIES:
        render(slug)
