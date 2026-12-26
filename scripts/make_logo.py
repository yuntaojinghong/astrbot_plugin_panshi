"""生成「磐石 · 智能群管」的极简图标。

用法::

    python scripts/make_logo.py

产出（写入仓库）：

- ``logo.svg``            矢量源文件
- ``logo.png``            512×512，插件市场与面板品牌位用
- ``docs/favicon.png``    128×128，GitHub Pages 站点图标

设计：一枚六边形「磐石」——外圈是留白描边的石形轮廓，中心嵌一块靛色
实心小石，像管理中心里那块压舱石。没有渐变、切面、星光与光晕，
只用墨色 #0F1013、石白 #F2F3F5、靛蓝 #6E7BF2 三色。
"""

from __future__ import annotations

import math
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
DOCS = os.path.join(REPO, "docs")

GRID = 256
TILE_RADIUS = 56
INK = (15, 16, 19)              # #0F1013
STONE = (242, 243, 245)         # #F2F3F5
ACCENT = (110, 123, 242)        # #6E7BF2
BORDER = (255, 255, 255, 20)

OUTER_R = 80
OUTER_W = 15
INNER_R = 34


def _hexagon(cx: float, cy: float, r: float) -> list[tuple[float, float]]:
    """尖顶六边形（顶角在上、底角在下）。"""
    pts = []
    for i in range(6):
        ang = math.radians(-90 + i * 60)
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


OUTER_PTS = _hexagon(128, 128, OUTER_R)
INNER_PTS = _hexagon(128, 128, INNER_R)

SVG = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="256" height="256" role="img" aria-label="磐石">
  <rect x="1" y="1" width="254" height="254" rx="{TILE_RADIUS - 1}" fill="#0F1013" stroke="#FFFFFF" stroke-opacity="0.08" stroke-width="2"/>
  <polygon points="{' '.join(f'{x:.1f},{y:.1f}' for x, y in OUTER_PTS)}" fill="none" stroke="#F2F3F5" stroke-width="{OUTER_W}" stroke-linejoin="round"/>
  <polygon points="{' '.join(f'{x:.1f},{y:.1f}' for x, y in INNER_PTS)}" fill="#6E7BF2"/>
</svg>
"""


def render(size: int) -> Image.Image:
    ss = 4
    s = size * ss
    k = s / GRID

    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    d.rounded_rectangle([0, 0, s - 1, s - 1], radius=TILE_RADIUS * k, fill=INK + (255,))
    inset = 1 * k
    d.rounded_rectangle(
        [inset, inset, s - 1 - inset, s - 1 - inset],
        radius=(TILE_RADIUS - 1) * k,
        outline=BORDER,
        width=max(1, round(2 * k)),
    )

    outer = [(x * k, y * k) for x, y in OUTER_PTS]
    inner = [(x * k, y * k) for x, y in INNER_PTS]

    # 外圈：闭合折线，圆角拐点
    d.line(outer + [outer[0]], fill=STONE + (255,), width=round(OUTER_W * k), joint="curve")
    # 每段端头补齐（line 的 joint 只作用于内部拐点）
    cap = OUTER_W * k / 2
    for x, y in outer:
        d.ellipse([x - cap, y - cap, x + cap, y + cap], fill=STONE + (255,))
    # 中心小石
    d.polygon(inner, fill=ACCENT + (255,))

    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    svg_path = os.path.join(REPO, "logo.svg")
    with open(svg_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(SVG)
    print(f"logo.svg  -> {svg_path}")

    logo = render(512)
    logo_path = os.path.join(REPO, "logo.png")
    logo.save(logo_path, "PNG")
    print(f"logo.png  -> {logo_path}")

    os.makedirs(DOCS, exist_ok=True)
    favicon = render(128)
    favicon_path = os.path.join(DOCS, "favicon.png")
    favicon.save(favicon_path, "PNG")
    print(f"favicon   -> {favicon_path}")


if __name__ == "__main__":
    main()
