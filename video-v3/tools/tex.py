"""Textures for the v3 film: junk fragments, the lines that matter, and the rotor face.
Writes PNGs to $TX_TEX and the fragment table to spin/chips.blood."""
import os, sys
from PIL import Image, ImageDraw, ImageFont, ImageFilter

OUT = os.environ.get("TX_TEX", os.path.expanduser("~/.cache/transfusion-video-v3/tex"))
FONTS = os.path.expanduser("~/.cache/transfusion-video/fonts")
HERE = os.path.dirname(os.path.abspath(__file__))
os.makedirs(OUT, exist_ok=True)

MONO = os.path.join(FONTS, "jbr.ttf")
MONOB = os.path.join(FONTS, "jbb.ttf")
ROMAN = os.path.join(FONTS, "Cinzel%5Bwght%5D.ttf")

JUNK = [
    "npm WARN deprecated", "Downloading 47%", "[=====>       ]", "\u2588\u2588\u2588\u2588\u2588\u2588\u2591\u2591\u2591\u2591",
    "DEBUG pool.acquire()", "at Object.<anonymous>", "added 1,284 packages", "Compiling serde v1.0",
    "GET /health 200", "INFO heartbeat ok", "lockfileVersion: 3", "resolved 1832",
    "warning: unused import", "node_modules/.cache", "Fetching 12 of 309", "sha512-9a2fe81c",
    "Retrying in 3s", "WARN peer dep", "100%  12.4 MB/s", "[INFO] tick 4097",
    "yarn.lock", "dist/bundle.min.js", "webpack --watch", "Done in 41.2s",
    "{ \"packages\": {", "at processTicks", "TRACE span enter", "2.1 MB minified",
    "DEBUG gc pause 4ms", "fetch metadata", "\u2591\u2591\u2591\u2591\u2591\u2591\u2591\u2591", "INFO  GET /assets",
]
KEEP = ["error: mismatched types", "--> src/cache.blood:142", "fn settle(turn)"]

ROW = 96      # pixels per fragment row
W = 1024

def atlas(lines, font_path, size, name, bold_glow):
    f = ImageFont.truetype(font_path, size)
    img = Image.new("RGB", (W, ROW * len(lines)), (0, 0, 0))
    d = ImageDraw.Draw(img)
    widths = []
    for i, s in enumerate(lines):
        x0, y0, x1, y1 = d.textbbox((0, 0), s, font=f)
        w = x1 - x0 + 24
        widths.append(min(w, W) / W)
        d.text((12 - x0, i * ROW + (ROW - (y1 - y0)) // 2 - y0), s, font=f, fill=(255, 255, 255))
    if bold_glow:
        halo = img.filter(ImageFilter.GaussianBlur(6)).point(lambda p: int(p * 0.55))
        img = Image.composite(img, halo, img.convert("L"))
    img.save(os.path.join(OUT, name + ".png"))
    return widths

def ring_face():
    """The rotor face as a strip: u runs clockwise seen from above, the image top is the outer edge."""
    SW, SH = 8192, 640
    glow = Image.new("L", (SW, SH), 0)
    d = ImageDraw.Draw(glow)
    # Bezel ticks on the outer edge, every degree, longer each ten.
    for k in range(360):
        x = int((k + 0.5) / 360 * SW)
        long = k % 10 == 0
        h = 70 if long else 34
        d.rectangle([x - (4 if long else 2), 8, x + (4 if long else 2), 8 + h], fill=200 if long else 120)
    d.rectangle([0, 0, SW, 5], fill=160)
    # The name, centred at the top of the frame (u = 0.75).
    f = ImageFont.truetype(ROMAN, 230)
    try:
        f.set_variation_by_axes([700])
    except Exception:
        pass
    name = "BLOOD  TRANSFUSION"
    track = 34
    ws = [d.textbbox((0, 0), c, font=f)[2] for c in name]
    total = sum(ws) + track * (len(name) - 1)
    x = int(0.75 * SW - total / 2)
    for c, w in zip(name, ws):
        d.text((x, 150), c, font=f, fill=255)
        x += w + track
    # A developer's mark at the bottom, turned to read upright from below.
    sub = Image.new("L", (SW // 2, SH), 0)
    ds = ImageDraw.Draw(sub)
    g = ImageFont.truetype(MONOB, 150)
    s = "127.0.0.1 : 7777"
    x0, y0, x1, y1 = ds.textbbox((0, 0), s, font=g)
    ds.text((SW // 4 - (x1 - x0) // 2 - x0, 250), s, font=g, fill=210)
    sub = sub.rotate(180)
    glow.paste(Image.composite(sub, glow.crop((0, 0, SW // 2, SH)), sub), (0, 0))
    # Two small marks between them.
    for u in (0.0, 0.5):
        cx = int(u * SW) % SW
        d.rectangle([cx - 90, 322, cx + 90, 338], fill=230)
    glow.save(os.path.join(OUT, "ring_glow.png"))
    # The metal: brushed, with the letters cut dark.
    import random
    random.seed(7)
    base = Image.new("L", (SW, SH), 200)
    db = ImageDraw.Draw(base)
    for y in range(SH):
        k = 188 + int(random.random() * 26)
        db.line([0, y, SW, y], fill=k)
    cut = glow.point(lambda p: 255 - int(p * 0.92))
    metal = Image.composite(Image.new("L", (SW, SH), 0), base, glow.point(lambda p: min(255, p * 2)))
    metal = Image.merge("RGB", (metal, metal, metal))
    metal.save(os.path.join(OUT, "ring_metal.png"))

jw = atlas(JUNK, MONOB, 64, "junk", True)
kw = atlas(KEEP, MONOB, 64, "keep", False)
ring_face()

with open(os.path.join(HERE, "..", "spin", "chips.blood"), "w") as o:
    o.write("/// Written by tools/tex.py: how much of each atlas row the text fills.\nnamespace bloodshot.spin\n\n")
    o.write("pub const JUNK_N: u64 = %d\n" % len(JUNK))
    o.write("pub const JUNK_U: [f32; %d] = [%s]\n" % (len(jw), ", ".join("%.4f" % w for w in jw)))
    o.write("pub const KEEP_N: u64 = %d\n" % len(KEEP))
    o.write("pub const KEEP_U: [f32; %d] = [%s]\n" % (len(kw), ", ".join("%.4f" % w for w in kw)))
print("ok", OUT)
