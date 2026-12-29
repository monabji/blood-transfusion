"""Prints lines of text onto the picture a shot wraps around its bars. The last argument is the width in letters."""
import os
import sys

from PIL import Image, ImageDraw, ImageFont

text, font, out, wide = sys.argv[1:]
rows = open(text).read().rstrip("\n").split("\n")
face = ImageFont.truetype(font, 50)
page = Image.new("RGB", (int(wide) * 30, len(rows) * 72))
pen = ImageDraw.Draw(page)
for i, row in enumerate(rows):
    pen.text((44, i * 72 + 54), row, font=face, fill=(240, 232, 228), anchor="ls")
page.save(out)
