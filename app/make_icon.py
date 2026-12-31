"""生成 app/gui/icon.ico（桌面快捷方式用的图标）。和 icon.svg 是同一个图案。

各种缩放比例（100% 到 300%）用到的大小都放进去，Windows 不用自己缩放。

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


def boat():
    """小帆船：主帆、前帆、船身，和 icon.svg 里的三条路径一样。"""
    main_sail = cubic((34, 10.5), (43, 20.1), (48.6, 31.1), (50, 43)) + [(34, 43)]
    jib = cubic((30, 18), (25.8, 28), (20.8, 36.4), (14, 43)) + [(30, 43)]
    hull = (cubic((52.5, 47), (49.9, 52.2), (45.3, 55), (39.5, 55))
            + cubic((24.5, 55), (18.7, 55), (14.1, 52.2), (11.5, 47)))
    return (main_sail, 255), (jib, 204), (hull, 255)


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
    for shape, alpha in boat():
        layer = Image.new("RGBA", (S, S), (255, 255, 255, 0))
        ImageDraw.Draw(layer).polygon([(x * k, y * k) for x, y in shape], fill=(255, 255, 255, alpha))
        img = Image.alpha_composite(img, layer)
    img = img.resize((256, 256), Image.LANCZOS)
    img.save(OUT, sizes=[(z, z) for z in (16, 20, 24, 28, 32, 36, 40, 48, 56, 64, 72, 80, 96, 128, 256)])
    print("wrote", OUT)


if __name__ == "__main__":
    main()
