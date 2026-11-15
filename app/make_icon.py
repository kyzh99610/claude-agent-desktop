"""生成 app/gui/icon.ico（桌面快捷方式用的图标）。和 icon.svg 是同一个图案。

用法：.venv-tools\\Scripts\\python.exe app\\make_icon.py   （需要 Pillow，setup 时已装在 .venv-tools 里）
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "gui" / "icon.ico"
S = 1024  # 先画大图再缩小，边缘更平滑


def cubic(p0, c1, c2, p3, n=24):
    pts = []
    for i in range(n + 1):
        t = i / n
        mt = 1 - t
        x = mt**3 * p0[0] + 3 * mt**2 * t * c1[0] + 3 * mt * t**2 * c2[0] + t**3 * p3[0]
        y = mt**3 * p0[1] + 3 * mt**2 * t * c1[1] + 3 * mt * t**2 * c2[1] + t**3 * p3[1]
        pts.append((x, y))
    return pts


def star(cx, cy, r):
    """四角星：和 SVG 里的曲线一样（控制点比例 0.113 / 0.62 / 0.38 / 0.887）。"""
    a, b, c, d = 0.113 * r, 0.62 * r, 0.38 * r, 0.887 * r
    pts = []
    pts += cubic((cx, cy - r), (cx + a, cy - r + b), (cx + c, cy - r + d), (cx + r, cy))
    pts += cubic((cx + r, cy), (cx + r - b, cy + a), (cx + r - d, cy + c), (cx, cy + r))
    pts += cubic((cx, cy + r), (cx - a, cy + r - b), (cx - c, cy + r - d), (cx - r, cy))
    pts += cubic((cx - r, cy), (cx - r + b, cy - a), (cx - r + d, cy - c), (cx, cy - r))
    return pts


def main() -> None:
    k = S / 64
    grad = Image.new("RGBA", (S, S))
    top, bottom = (0x6D, 0x7C, 0xFF), (0x3F, 0xB6, 0xC8)
    px = grad.load()
    for y in range(S):
        for x in range(S):
            t = (x + y) / (2 * (S - 1))
            px[x, y] = tuple(round(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), radius=round(16 * k), fill=255)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)
    draw = ImageDraw.Draw(img)
    draw.polygon([(x * k, y * k) for x, y in star(30, 28, 15)], fill=(255, 255, 255, 255))
    draw.polygon([(x * k, y * k) for x, y in star(46, 44.8, 6.8)], fill=(255, 255, 255, 220))
    img = img.resize((256, 256), Image.LANCZOS)
    img.save(OUT, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote", OUT)


if __name__ == "__main__":
    main()
