#!/usr/bin/env python3
"""Make the 1920x1080 test cards (apps/kvm/assets/hd1.jpg, hd2.jpg) for "cap_test 2".

They stand in for a 1080p capture device such as an MS2130: hd1 is 4:2:0 (the encoder's
direct JPEG -> YUV path), hd2 is 4:2:2 (decoded to RGB and converted by the PPA), the two
ways a 1080p source can arrive. Needs Pillow and the DejaVu fonts.
"""
import os
from PIL import Image, ImageDraw, ImageFont

W, H = 1920, 1080
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
OUT = os.path.join(os.path.dirname(__file__), "..", "apps", "kvm", "assets")


def card(n, sub, cx, bg):
    im = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(im)
    for x in range(0, W, 120):
        d.line([(x, 0), (x, H * 5 // 6)], fill=(230, 230, 230), width=2)
    for y in range(0, H * 5 // 6, 120):
        d.line([(0, y), (W, y)], fill=(230, 230, 230), width=2)
    bars = [(255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0),
            (255, 0, 255), (255, 0, 0), (0, 0, 255), (0, 0, 0)]
    for i, c in enumerate(bars):
        d.rectangle([i * W // 8, H * 5 // 6, (i + 1) * W // 8, H], fill=c)
    d.ellipse([cx - 300, 180, cx + 300, 780], outline=(255, 255, 255), width=8)
    big, small = ImageFont.truetype(FONT, 190), ImageFont.truetype(FONT, 56)
    d.text((W // 2, 450), f"HD {n}", font=big, fill=(255, 255, 255), anchor="mm")
    d.text((W // 2, 660), f"Sentinel KVM - 1920x1080 {sub} test card", font=small,
           fill=(235, 235, 235), anchor="mm")
    return im


# subsampling: 2 = 4:2:0, 1 = 4:2:2
card(1, "4:2:0", 520, (33, 64, 160)).save(os.path.join(OUT, "hd1.jpg"), quality=75, subsampling=2)
card(2, "4:2:2", 1400, (120, 40, 110)).save(os.path.join(OUT, "hd2.jpg"), quality=75, subsampling=1)
