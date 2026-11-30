"""Build distributable neutral sample clips with the export compositor and an original illustrated set."""
import math
from pathlib import Path
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw

from tce.hooks import edit_open
from tce.hooks.catalog import HOOKS
from tce.production.creatorz.engine.creatorz_reel.opening import OpeningRenderer

SIZE = 216, 384
FPS = 12
ROOT = Path(__file__).resolve().parents[1] / "src/tce/hooks/studio_demos"


def subject(t, mask=False):
    image = Image.new("L", SIZE, 0) if mask else Image.new("RGBA", SIZE)
    pen = ImageDraw.Draw(image)
    def fill(color):
        return 255 if mask else color
    x = round(102 + 12 * math.sin(t * 1.5))
    pen.rounded_rectangle((x-39,138,x+40,285),radius=23,fill=fill("#3f735e"))
    pen.ellipse((x-24,83,x+24,147),fill=fill("#bb7353"))
    pen.pieslice((x-29,67,x+26,130),171,352,fill=fill("#332d30"))
    pen.line([(x-23,160),(x-43,206),(53+round(t*9),228)],fill=fill("#ba7453"),width=13)
    pen.line([(x+23,163),(x+43,199),(155-round(t*7),231)],fill=fill("#be7853"),width=13)
    if not mask:
        pen.ellipse((x+8,107,x+11,110),fill="#25282f")
        pen.arc((x-1,111,x+12,125),30,130,fill="#432e30",width=2)
    return image


def frame(t):
    palette = ("#decba3", "#bbd4bf", "#f5c8a8")
    image = Image.new("RGBA", SIZE, palette[min(2,int(t//1.1))])
    p=ImageDraw.Draw(image)
    p.rectangle((12,25,62,95),fill="#f7eddc")
    p.rectangle((19,32,55,89),fill="#7aa2a0")
    p.line((37,31,37,92),fill="#f7eddc",width=3)
    p.rectangle((0,222,216,384),fill="#94644b")
    image.alpha_composite(subject(t))
    p=ImageDraw.Draw(image)
    p.ellipse((37,246,164,285),fill="#805943")
    p.polygon([(81,245),(122,245),(116,276),(88,276)],fill="#edb472")
    for i,(dx,dy,color) in enumerate([(-18,-4,"#ca4f55"),(3,-17,"#e78965"),(20,-5,"#be4857")]):
        y=210+dy+round(math.sin(t*2+i)*3)
        p.line((103,248,103+dx,y),fill="#355b45",width=3)
        for k in range(5):
            ang=k*math.tau/5
            ax=103+dx+round(math.cos(ang)*7); ay=y+round(math.sin(ang)*7)
            p.ellipse((ax-5,ay-5,ax+5,ay+5),fill=color)
        p.ellipse((100+dx,y-3,106+dx,y+3),fill="#ffdb88")
    return image


def render():
    ROOT.mkdir(parents=True,exist_ok=True)
    line="Eighty percent of this arrangement is greenery".split()
    words=[{"text":s,"s":i*.34,"e":i*.34+.30} for i,s in enumerate(line)]
    shots=[{"pick":1,"out_in":0,"out_out":3.6,"text":" ".join(line),"owords":words}]
    inputs={"title":"Fresh flowers","keyword":"arrangement","proof_picture":"result","background_picture":"result",
            "comment":"How much greenery do you use?","result_s":2.5,"a_s":.1,"b_s":2.2,"winner":"B",
            "mistake_s":.7,"correction_s":2.4,"action_s":0,"original_action_audio":True,
            "challenge_start_s":0,"challenge_end_s":2.6,"before_s":0,"after_s":2.4}
    proof=frame(2.8).crop((40,160,165,285)).resize((216,216))
    for hook in HOOKS:
        spec=edit_open.recipe(hook,shots,[{"id":"result"}],inputs)
        assert spec["state"]=="ready",(hook.id,spec["reason"])
        compositor=OpeningRenderer(spec,SIZE,frame,lambda t:subject(t,True),{"result":proof},"#ffcf71")
        with tempfile.TemporaryDirectory() as td:
            raw=Path(td)/"frames.rgb"
            with raw.open("wb") as out:
                for i in range(36):
                    t=i/FPS
                    out.write(compositor.draw(frame(t),t).convert("RGB").tobytes())
            assert compositor.receipt()["state"]=="applied", (hook.id,compositor.receipt())
            cmd=["ffmpeg","-loglevel","error","-y","-f","rawvideo","-pix_fmt","rgb24","-s","216x384",
                 "-r",str(FPS),"-i",str(raw),"-f","lavfi","-i","aevalsrc=0.025*sin(2*PI*730*t)*exp(-20*mod(t\\,0.8)):s=22050",
                 "-t","3","-c:a","aac","-c:v","libx264","-threads","2","-crf","24","-pix_fmt","yuv420p",
                 "-movflags","+faststart",str(ROOT/(hook.id+".mp4"))]
            subprocess.run(cmd,check=True)
        print(hook.id,compositor.receipt()["frames"],flush=True)


if __name__ == "__main__":
    try:
        render()
    except Exception as exc:
        sys.exit(str(exc))
