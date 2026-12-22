# -*- coding: utf-8 -*-
"""生成桌面程序图标 pc/assets/icon.ico（蓝底 + 显示器 + 手机）。"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "pc" / "assets" / "icon.ico"
PREVIEW = Path(__file__).resolve().parent / "icon_preview.png"

S = 1024  # 在 4 倍画布上绘制再缩小，边缘平滑


def rounded(draw, box, radius, fill):
    draw.rounded_rectangle(box, radius=radius, fill=fill)


def main():
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 背景：上下渐变蓝 + 圆角
    grad = Image.new("RGB", (1, S))
    gp = grad.load()
    c1, c2 = (37, 99, 235), (29, 78, 216)
    for y in range(S):
        t = y / (S - 1)
        gp[0, y] = tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
    grad = grad.resize((S, S))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), radius=230, fill=255)
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)

    white = (255, 255, 255, 255)
    screen_fill = (30, 64, 175, 255)

    # 显示器：外框 + 屏幕 + 支架
    rounded(d, (120, 170, 770, 640), 54, white)
    rounded(d, (180, 230, 710, 580), 26, screen_fill)
    d.rectangle((398, 640, 492, 716), fill=white)
    rounded(d, (316, 704, 574, 750), 23, white)

    # 手机：叠在右下角
    rounded(d, (628, 396, 892, 888), 76, white)
    rounded(d, (666, 446, 854, 838), 46, screen_fill)
    rounded(d, (716, 414, 804, 432), 9, screen_fill)
    rounded(d, (734, 852, 786, 868), 8, (191, 219, 254, 255))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    base = img.resize((256, 256), Image.Resampling.LANCZOS)
    base.save(PREVIEW)
    base.save(OUT, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("saved", OUT, OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
