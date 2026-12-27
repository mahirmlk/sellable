"""Render the SELLABLE launch film from this repository's brand and demo catalog.

Requires Pillow and FFmpeg on PATH. The film intentionally contains no digits,
prices, invented metrics, or stock footage.
"""

from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "media"
W, H, FPS, DURATION = 1280, 720, 24, 30
BG = (8, 8, 8)
PANEL = (16, 16, 16)
LINE = (46, 46, 43)
WHITE = (245, 245, 243)
MUTED = (154, 154, 149)
ORANGE = (255, 105, 0)
DIM_ORANGE = (104, 47, 15)


def font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont:
    name = "CascadiaMono.ttf" if mono else ("arialbd.ttf" if bold else "arial.ttf")
    return ImageFont.truetype(str(Path("C:/Windows/Fonts") / name), size)


def clamp(v: float) -> float:
    return max(0.0, min(1.0, v))


def ease(v: float) -> float:
    v = clamp(v)
    return 1 - (1 - v) ** 3


def smooth(v: float) -> float:
    v = clamp(v)
    return v * v * (3 - 2 * v)


def text(draw: ImageDraw.ImageDraw, xy: tuple[float, float], value: str, size: int, fill=WHITE, *, bold=False, mono=False, anchor=None) -> None:
    draw.text((int(xy[0]), int(xy[1])), value, font=font(size, bold, mono), fill=fill, anchor=anchor)


def label(draw: ImageDraw.ImageDraw, xy: tuple[float, float], value: str, fill=ORANGE) -> None:
    text(draw, xy, value.upper(), 15, fill, mono=True)


def panel(draw: ImageDraw.ImageDraw, box: tuple[float, float, float, float], *, accent=False, fill=PANEL) -> None:
    draw.rounded_rectangle(tuple(map(int, box)), radius=9, fill=fill, outline=DIM_ORANGE if accent else LINE, width=2 if accent else 1)


def hair(draw: ImageDraw.ImageDraw, points, fill=LINE, width=1) -> None:
    draw.line([(int(x), int(y)) for x, y in points], fill=fill, width=width, joint="curve")


def circle(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, fill=None, outline=None, width=1) -> None:
    draw.ellipse((int(cx-r), int(cy-r), int(cx+r), int(cy+r)), fill=fill, outline=outline, width=width)


def base(t: float) -> Image.Image:
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    drift = int((t * 13) % 80)
    for x in range(-80 + drift, W + 80, 80):
        hair(d, [(x, 0), (x, H)], (22, 22, 21))
    for y in range(-80 + drift, H + 80, 80):
        hair(d, [(0, y), (W, y)], (22, 22, 21))
    d.rectangle((0, 0, W, 76), fill=BG)
    hair(d, [(64, 76), (1216, 76)], LINE)
    circle(d, 72, 38, 5, ORANGE)
    label(d, (91, 30), "SELLABLE / COMMERCE IN MOTION", WHITE)
    d.rectangle((0, 656, W, H), fill=BG)
    hair(d, [(64, 656), (1216, 656)], LINE)
    label(d, (64, 677), "AGENTS PROPOSE · YOUR RULES DECIDE", MUTED)
    # Moving but unnumbered progress mark.
    hair(d, [(976, 690), (1216, 690)], LINE, 2)
    hair(d, [(976, 690), (976 + 240 * t / DURATION, 690)], ORANGE, 3)
    return im


def product_icon(d: ImageDraw.ImageDraw, kind: str, x: float, y: float, scale: float = 1.0) -> None:
    # Abstract product silhouettes, drawn from the demo catalog's item types.
    s = scale
    if kind == "lamp":
        d.polygon([(x-64*s,y-38*s),(x+64*s,y-38*s),(x+38*s,y+22*s),(x-38*s,y+22*s)], fill=(190, 113, 49), outline=ORANGE)
        hair(d, [(x,y+22*s),(x,y+108*s)], WHITE, max(1,int(5*s)))
        hair(d, [(x-48*s,y+110*s),(x+48*s,y+110*s)], WHITE, max(1,int(5*s)))
        circle(d, x, y+19*s, 9*s, ORANGE)
    elif kind == "chai":
        d.arc((x-55*s,y-42*s,x+55*s,y+58*s), 0, 180, fill=WHITE, width=max(1,int(7*s)))
        d.rounded_rectangle((x-55*s,y-23*s,x+55*s,y+33*s), radius=int(12*s), fill=(59,49,42), outline=WHITE, width=max(1,int(3*s)))
        d.arc((x+43*s,y-18*s,x+92*s,y+25*s), 260, 100, fill=ORANGE, width=max(1,int(6*s)))
        hair(d, [(x-66*s,y+51*s),(x+68*s,y+51*s)], ORANGE, max(1,int(3*s)))
        for dx in (-21, 18):
            hair(d, [(x+dx*s,y-51*s),(x+(dx+8)*s,y-85*s)], MUTED, max(1,int(2*s)))
    elif kind == "throw":
        d.polygon([(x-78*s,y-67*s),(x+65*s,y-44*s),(x+80*s,y+87*s),(x-65*s,y+65*s)], fill=(90,68,53), outline=WHITE)
        for offset in (-40,-15,10,35):
            hair(d, [(x-66*s,y+offset*s),(x+69*s,y+(offset+21)*s)], ORANGE, max(1,int(2*s)))
        for dx in (-48,-20,8,36,64):
            hair(d, [(x+dx*s,y+70*s),(x+(dx+3)*s,y+94*s)], MUTED, max(1,int(2*s)))
    else:
        d.polygon([(x-64*s,y-78*s),(x+54*s,y-70*s),(x+59*s,y+84*s),(x-64*s,y+74*s)], fill=(64,43,35), outline=ORANGE)
        hair(d, [(x-48*s,y-70*s),(x-48*s,y+75*s)], WHITE, max(1,int(3*s)))
        hair(d, [(x-29*s,y-42*s),(x+35*s,y-38*s)], MUTED, max(1,int(3*s)))
        hair(d, [(x-29*s,y-25*s),(x+20*s,y-22*s)], MUTED, max(1,int(2*s)))


def scene_open(im: Image.Image, t: float, logo: Image.Image) -> None:
    d = ImageDraw.Draw(im)
    p = ease(t / 1.2)
    cx, cy = 640, 339
    for n in range(11):
        a = n * 2.399 + t * 0.65
        rad = (270 + 28 * math.sin(t + n)) * (1.1 - 0.25*p)
        x, y = cx + rad*math.cos(a), cy + rad*.58*math.sin(a)
        circle(d, x, y, 2 + (n % 3), ORANGE if n % 3 == 0 else DIM_ORANGE)
        if n % 2 == 0:
            hair(d, [(x,y),(cx,cy)], (46,28,17))
    r = 165 + 22*math.sin(t*.7)
    d.arc((cx-r,cy-r*.55,cx+r,cy+r*.55), 20+t*30, 300+t*30, fill=DIM_ORANGE, width=2)
    size = (min(850, int(850*p)), min(284, int(284*p)))
    if size[0] > 0 and size[1] > 0:
        mark = logo.resize(size, Image.Resampling.LANCZOS)
        im.paste(mark, (cx-size[0]//2, cy-size[1]//2-23), mark)
    if t > 1.25:
        q = ease((t-1.25)/.55)
        text(d, (640, 520 + (1-q)*30), "Your shop, ready for agent commerce.", 28, WHITE, anchor="mm")
    label(d, (89, 130), "MERCHANT-RUN AGENTIC COMMERCE")


def scene_catalog(im: Image.Image, t: float, products: list[str]) -> None:
    d = ImageDraw.Draw(im)
    xoff = 60 * (1-ease(t/.8))
    label(d, (88, 128), "CATALOG / SOURCE OF TRUTH")
    text(d, (88+xoff, 165), "The catalog", 62, WHITE, bold=True)
    text(d, (88+xoff, 231), "speaks for itself.", 62, WHITE, bold=True)
    text(d, (90, 314), "The Seller Agent quotes what your store actually carries.", 24, MUTED)
    kinds = ["lamp", "chai", "throw", "journal"]
    for i, (name, kind) in enumerate(zip(products, kinds)):
        delay = .35 + i*.17
        u = ease((t-delay)/.85)
        x = 92 + i*276
        y = 386 + (1-u)*180
        panel(d, (x, y, x+252, y+218), accent=i==1)
        product_icon(d, kind, x+126, y+93, .53)
        hair(d, [(x+18,y+160),(x+234,y+160)], LINE)
        text(d, (x+18,y+173), name, 16, WHITE)
        circle(d, x+229, y+186, 3, ORANGE)


def scene_agents(im: Image.Image, t: float) -> None:
    d = ImageDraw.Draw(im)
    label(d, (88, 128), "BUYER AGENT → GATEWAY → SELLER AGENT")
    text(d, (88, 170), "A request becomes a quote.", 48, WHITE, bold=True)
    boxes = [(90,306,382,558),(494,306,786,558),(898,306,1190,558)]
    titles = ["Outside shopping agent", "Agent gateway", "Seller Agent"]
    notes = ["asks for a product", "checks the connection", "quotes from the catalog"]
    for i, box in enumerate(boxes):
        u = ease((t-.2-i*.22)/.65)
        shifted = (box[0],box[1]+45*(1-u),box[2],box[3]+45*(1-u))
        panel(d, shifted, accent=i==1)
        label(d, (box[0]+22, shifted[1]+26), titles[i], ORANGE if i==1 else MUTED)
        text(d, (box[0]+22, shifted[1]+80), notes[i], 19, WHITE)
        if i==0:
            text(d, (box[0]+22, shifted[1]+145), "Ceramic Chai Set", 24, WHITE, bold=True)
        elif i==1:
            for j in range(3):
                circle(d, box[0]+108+j*39, shifted[1]+147, 8, ORANGE if j==1 else DIM_ORANGE)
        else:
            label(d, (box[0]+22, shifted[1]+151), "QUOTE READY")
    for a,b in [(382,494),(786,898)]:
        hair(d, [(a,430),(b,430)], DIM_ORANGE, 3)
        u = ((t*.5 + (a/800)) % 1)
        circle(d, a+(b-a)*u, 430, 7, ORANGE)
        d.polygon([(b-9,423),(b,430),(b-9,437)], fill=ORANGE)


def scene_policy(im: Image.Image, t: float) -> None:
    d = ImageDraw.Draw(im)
    label(d, (88, 128), "DETERMINISTIC COMMERCE CORE")
    text(d, (88, 171), "Policy decides.", 82, WHITE, bold=True)
    text(d, (91, 265), "The agent can suggest. Your rules authorize.", 26, MUTED)
    cx,cy = 356,474
    for rad in (84,116,148):
        d.arc((cx-rad,cy-rad,cx+rad,cy+rad), -120, -120+int(260*ease(t/3)), fill=ORANGE if rad==116 else DIM_ORANGE, width=4 if rad==116 else 2)
    circle(d,cx,cy,53,PANEL,ORANGE,3)
    # Merchant policy icon: intersecting checks rather than a stock shield.
    hair(d,[(cx-22,cy),(cx-3,cy+18),(cx+30,cy-20)],WHITE,5)
    gates = [("FLOOR PRICE",.55),("SPEND CAP",1.1),("APPROVAL",1.65)]
    for i,(name,delay) in enumerate(gates):
        x,y=615,343+i*84
        u=ease((t-delay)/.65)
        panel(d,(x,y,x+550,y+66),accent=u>.5)
        circle(d,x+31,y+33,10,ORANGE if u>.6 else DIM_ORANGE)
        if u>.6:
            hair(d,[(x+25,y+33),(x+30,y+38),(x+38,y+26)],BG,3)
        label(d,(x+56,y+25),name,WHITE)
        hair(d,[(x+422,y+33),(x+422+96*u,y+33)],ORANGE,3)


def scene_consent(im: Image.Image, t: float) -> None:
    d = ImageDraw.Draw(im)
    label(d,(88,128),"CONSENT / PAYMENT / WEBHOOK")
    text(d,(88,170),"Consent binds the payment.",55,WHITE,bold=True)
    text(d,(90,239),"Only a verified provider event settles the order.",25,MUTED)
    left=(102,365,450,564); right=(830,365,1178,564)
    panel(d,left,accent=True); panel(d,right,accent=t>2)
    label(d,(130,393),"SINGLE-USE CONSENT")
    label(d,(858,393),"VERIFIED WEBHOOK")
    text(d,(130,448),"Bound to this purchase",23,WHITE)
    text(d,(858,448),"Order marked paid",23,WHITE)
    for x,active in [(417,t>.8),(1145,t>2.4)]:
        circle(d,x,530,10,ORANGE if active else DIM_ORANGE)
    hair(d,[(450,464),(830,464)],DIM_ORANGE,3)
    p=clamp((t-.7)/2.4)
    if p>0:
        x=450+380*p
        circle(d,x,464,10,ORANGE)
        for j in range(4):
            xx=x-23-j*20
            if xx>450: circle(d,xx,464,3,DIM_ORANGE)
    label(d,(552,425),"RAZORPAY / STRIPE",MUTED)
    label(d,(603,495),"PAYMENT RAIL",MUTED)


def scene_ledger(im: Image.Image, t: float, logo: Image.Image) -> None:
    d=ImageDraw.Draw(im)
    if t<2.55:
        label(d,(88,128),"APPEND-ONLY LEDGER")
        text(d,(88,170),"Every action leaves a trace.",54,WHITE,bold=True)
        events=["catalog.search","quote.created","policy.checked","consent.used","payment.captured"]
        hair(d,[(127,345),(1150,345)],DIM_ORANGE,3)
        for i,event in enumerate(events):
            x=129+i*253
            u=ease((t-.18-i*.26)/.46)
            circle(d,x,345,13,ORANGE if u>.7 else DIM_ORANGE)
            if u>.7: circle(d,x,345,5,BG)
            text(d,(x-40,390+25*(1-u)),event,17,WHITE if u>.55 else MUTED,mono=True)
        panel(d,(86,487,1193,571),accent=True)
        label(d,(112,519),"MERCHANT CONSOLE")
        text(d,(373,515),"Replay the quote, decision, consent, and settlement.",22,WHITE)
    else:
        u=ease((t-2.55)/.7)
        mark=logo.resize((820,273),Image.Resampling.LANCZOS)
        im.paste(mark,(230,int(226+22*(1-u))),mark)
        text(d,(640,516),"Agents propose. Your rules decide.",29,WHITE,anchor="mm")


def render_frame(t: float, logo: Image.Image, products: list[str]) -> Image.Image:
    im=base(t)
    scene=int(min(5,t//5))
    local=t-scene*5
    funcs=(lambda x:scene_open(x,local,logo),lambda x:scene_catalog(x,local,products),lambda x:scene_agents(x,local),lambda x:scene_policy(x,local),lambda x:scene_consent(x,local),lambda x:scene_ledger(x,local,logo))
    funcs[scene](im)
    # A crisp burnt-orange vertical wipe ties the chapters together.
    if scene<5 and local>4.55:
        next_im=base(t)
        next_local=local-5
        next_funcs=(lambda x:scene_catalog(x,next_local,products),lambda x:scene_agents(x,next_local),lambda x:scene_policy(x,next_local),lambda x:scene_consent(x,next_local),lambda x:scene_ledger(x,next_local,logo))
        next_funcs[scene](next_im)
        p=smooth((local-4.55)/.45)
        cut=int(W*(1-p))
        im.paste(next_im.crop((cut,0,W,H)),(cut,0))
        ImageDraw.Draw(im).rectangle((cut-3,76,cut,656),fill=ORANGE)
    return im


def main() -> None:
    OUT.mkdir(parents=True,exist_ok=True)
    fixture=json.loads((ROOT/"apps/merchant-console/lib/demo/fixtures.json").read_text(encoding="utf-8"))
    names={p["title"] for p in fixture["catalog"]}
    products=["Brass Table Lamp","Ceramic Chai Set","Handloom Throw","Leather Journal"]
    assert all(name in names for name in products)
    # The source file is the actual website logo, with empty margins removed.
    logo=Image.open(ROOT/"apps/merchant-console/public/sellable-logo.png").convert("RGBA")
    logo=logo.crop(logo.getbbox())
    output=OUT/"sellable-launch.mp4"
    cmd=["ffmpeg","-y","-hide_banner","-loglevel","error","-f","rawvideo","-pix_fmt","rgb24","-s",f"{W}x{H}","-r",str(FPS),"-i","-","-an","-c:v","libx264","-preset","medium","-crf","19","-pix_fmt","yuv420p","-movflags","+faststart",str(output)]
    proc=subprocess.Popen(cmd,stdin=subprocess.PIPE)
    try:
        for frame in range(FPS*DURATION):
            t=frame/FPS
            im=render_frame(t,logo,products)
            if frame==FPS*28:
                im.save(OUT/"sellable-launch-poster.png",optimize=True)
            assert proc.stdin is not None
            proc.stdin.write(im.tobytes())
    finally:
        if proc.stdin: proc.stdin.close()
    if proc.wait()!=0:
        raise RuntimeError("FFmpeg failed")
    print(output)


if __name__=="__main__":
    main()
