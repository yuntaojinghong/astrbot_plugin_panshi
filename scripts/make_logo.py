"""生成「磐石 · 智能群管」的图标。

用法::

    python scripts/make_logo.py

产出（写入仓库）：

- ``logo.svg``            矢量源文件
- ``logo.png``            512×512，插件市场与面板品牌位用
- ``docs/favicon.png``    128×128，GitHub Pages 站点图标

设计：一枚切面宝石般的「磐石」——靛蓝墨色方砖上，一颗尖顶六边形宝石
按受光方向分成六块切面（左上最亮、右下最深），中央一枚浅色台面，
左上角有一粒四芒星高光。
配色与面板一致：靛蓝 #6E7BF2。
"""

from __future__ import annotations

import math
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
DOCS = os.path.join(REPO, "docs")

GRID = 256
TILE_RADIUS = 57

ACCENT = (110, 123, 242)        # #6E7BF2
R_OUT = 88.0
R_IN = 46.0
CX = CY = 128.0
GLINT_X, GLINT_Y, GLINT_R = 72.0, 72.0, 17.0

# 六块切面的颜色（按 12 点方向顺时针：左上、右上、右、右下、左下、左）
FACE_COLORS = [
    (180, 190, 255),   # top-right    #B4BEFF
    (135, 147, 249),   # right        #8793F9
    (98, 110, 234),    # bottom-right #626EEA
    (78, 89, 220),     # bottom-left  #4E59DC
    (94, 105, 232),    # left         #5E69E8
    (221, 226, 255),   # top-left     #DDE2FF
]
TABLE_TOP = (233, 236, 255)     # 台面亮部
TABLE_BOTTOM = (162, 172, 255)  # 台面暗部


def _hexagon(cx: float, cy: float, r: float) -> list[tuple[float, float]]:
    """尖顶六边形（顶角在正上方，顺时针）。"""
    pts = []
    for i in range(6):
        ang = math.radians(-90 + i * 60)
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


OUTER = _hexagon(CX, CY, R_OUT)
INNER = _hexagon(CX, CY, R_IN)

# 每块切面：外缘两点 + 内缘两点
FACES = [
    [OUTER[i], OUTER[(i + 1) % 6], INNER[(i + 1) % 6], INNER[i]]
    for i in range(6)
]


def _hex_str(pts: list[tuple[float, float]]) -> str:
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)


def _spark_d(cx: float, cy: float, r: float, pinch: float = 0.16) -> str:
    c = pinch * r
    out = []
    for q in range(4):
        a0 = math.radians(q * 90)
        a1 = math.radians((q + 1) * 90)
        p0 = (cx + r * math.cos(a0), cy + r * math.sin(a0))
        p2 = (cx + r * math.cos(a1), cy + r * math.sin(a1))
        pc = (cx + c * math.cos(a0 + math.pi / 4), cy + c * math.sin(a0 + math.pi / 4))
        if q == 0:
            out.append(f"M{p0[0]:.1f} {p0[1]:.1f}")
        out.append(f"Q{pc[0]:.1f} {pc[1]:.1f} {p2[0]:.1f} {p2[1]:.1f}")
    out.append("Z")
    return " ".join(out)


_SVG_FACES = "\n".join(
    f'  <polygon points="{_hex_str(p)}" fill="#{c[0]:02X}{c[1]:02X}{c[2]:02X}"/>'
    for p, c in zip(FACES, FACE_COLORS)
)

SVG = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="256" height="256" role="img" aria-label="磐石">
  <defs>
    <linearGradient id="p-bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#10142B"/>
      <stop offset=".6" stop-color="#0C0F1D"/>
      <stop offset="1" stop-color="#080A12"/>
    </linearGradient>
    <radialGradient id="p-halo" cx=".34" cy=".24" r=".7">
      <stop offset="0" stop-color="#6E7BF2" stop-opacity=".46"/>
      <stop offset=".6" stop-color="#6E7BF2" stop-opacity=".10"/>
      <stop offset="1" stop-color="#6E7BF2" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="p-table" x1=".15" y1="0" x2=".85" y2="1">
      <stop offset="0" stop-color="#EDF0FF"/>
      <stop offset="1" stop-color="#9FA9FF"/>
    </linearGradient>
    <filter id="p-glow" x="-60%" y="-60%" width="220%" height="220%">
      <feGaussianBlur stdDeviation="12"/>
    </filter>
    <filter id="p-glow-s" x="-60%" y="-60%" width="220%" height="220%">
      <feGaussianBlur stdDeviation="3.5"/>
    </filter>
  </defs>
  <rect x="1" y="1" width="254" height="254" rx="{TILE_RADIUS - 1}" fill="url(#p-bg)"/>
  <rect x="1" y="1" width="254" height="254" rx="{TILE_RADIUS - 1}" fill="url(#p-halo)"/>
  <polygon points="{_hex_str(OUTER)}" fill="#6E7BF2" opacity=".55" filter="url(#p-glow)"/>
{_SVG_FACES}
  <polygon points="{_hex_str(INNER)}" fill="url(#p-table)"/>
  <polygon points="{_hex_str(OUTER)}" fill="none" stroke="#E6EAFF" stroke-opacity=".75" stroke-width="3" stroke-linejoin="round"/>
  <polygon points="{_hex_str(INNER)}" fill="none" stroke="#FFFFFF" stroke-opacity=".35" stroke-width="2" stroke-linejoin="round"/>
  <path d="{_spark_d(GLINT_X, GLINT_Y, GLINT_R)}" fill="#FFFFFF" opacity=".8" filter="url(#p-glow-s)"/>
  <path d="{_spark_d(GLINT_X, GLINT_Y, GLINT_R)}" fill="#FFFFFF" opacity=".95"/>
  <rect x="1" y="1" width="254" height="254" rx="{TILE_RADIUS - 1}" fill="none" stroke="#FFFFFF" stroke-opacity=".11" stroke-width="2"/>
</svg>
"""


# --------------------------------------------------------------------------
# 位图渲染
# --------------------------------------------------------------------------

def _lin_gradient(size: int, angle_deg: float, stops: list[tuple[float, tuple[int, int, int]]]) -> Image.Image:
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    a = math.radians(angle_deg)
    dx, dy = math.sin(a), -math.cos(a)
    t = (xx - size / 2) * dx + (yy - size / 2) * dy
    t = (t - t.min()) / max(float(t.max() - t.min()), 1e-6)
    out = np.zeros((size, size, 4), np.float32)
    for (p0, c0), (p1, c1) in zip(stops, stops[1:]):
        f = np.clip((t - p0) / max(p1 - p0, 1e-6), 0, 1)[..., None]
        seg = ((t >= p0) & (t <= p1))[..., None]
        col = np.array(c0, np.float32) * (1 - f) + np.array(c1, np.float32) * f
        out[..., :3] = np.where(seg, col, out[..., :3])
    out[..., 3] = 255
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGBA")


def _radial(size: int, fx: float, fy: float, fr: float, color: tuple[int, int, int], alpha: float) -> Image.Image:
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    d = np.sqrt((xx - fx * size) ** 2 + (yy - fy * size) ** 2) / (fr * size)
    a = np.clip(1 - d, 0, 1) ** 2 * alpha
    out = np.zeros((size, size, 4), np.float32)
    out[..., 0], out[..., 1], out[..., 2] = color
    out[..., 3] = a * 255
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGBA")


def _tint(mask: Image.Image, color: tuple[int, int, int], strength: float = 1.0) -> Image.Image:
    a = mask.point(lambda v: min(255, int(v * strength)))
    layer = Image.new("RGBA", mask.size, color + (0,))
    layer.putalpha(a)
    return layer


def _poly_mask(size: int, pts: list[tuple[float, float]]) -> Image.Image:
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).polygon(pts, fill=255)
    return m


def _spark_pts(cx: float, cy: float, r: float, pinch: float = 0.16, steps: int = 20) -> list[tuple[float, float]]:
    pts = []
    c = pinch * r
    for q in range(4):
        a0 = math.radians(q * 90)
        a1 = math.radians((q + 1) * 90)
        p0 = (r * math.cos(a0), r * math.sin(a0))
        p2 = (r * math.cos(a1), r * math.sin(a1))
        px, py = c * math.cos(a0 + math.pi / 4), c * math.sin(a0 + math.pi / 4)
        for i in range(steps):
            t = i / steps
            u = 1 - t
            pts.append((cx + u * u * p0[0] + 2 * u * t * px + t * t * p2[0],
                        cy + u * u * p0[1] + 2 * u * t * py + t * t * p2[1]))
    return pts


def render(size: int) -> Image.Image:
    ss = 4
    s = size * ss
    k = s / GRID

    # 圆角方砖底 + 靛蓝氛围光
    tile = _lin_gradient(s, 135, [(0.0, (16, 20, 43)), (0.6, (12, 15, 29)), (1.0, (8, 10, 18))])
    tile = Image.alpha_composite(tile, _radial(s, 0.34, 0.24, 0.70, ACCENT, 0.46))
    tile = Image.alpha_composite(tile, _radial(s, 0.86, 0.92, 0.55, ACCENT, 0.18))
    tile_mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(tile_mask).rounded_rectangle([0, 0, s - 1, s - 1], radius=TILE_RADIUS * k, fill=255)
    tile.putalpha(tile_mask)

    outer = [(x * k, y * k) for x, y in OUTER]
    inner = [(x * k, y * k) for x, y in INNER]
    faces = [[(x * k, y * k) for x, y in f] for f in FACES]

    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    img = Image.alpha_composite(img, tile)

    # 宝石背后的靛蓝光晕
    halo_mask = _poly_mask(s, outer).filter(ImageFilter.GaussianBlur(12 * k))
    img = Image.alpha_composite(img, _tint(halo_mask, ACCENT, 0.55))

    # 六块切面
    layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for pts, col in zip(faces, FACE_COLORS):
        d.polygon(pts, fill=col + (255,))
    # 台面：左上亮、右下暗的渐变
    table_mask = _poly_mask(s, inner)
    table_grad = _lin_gradient(s, 135, [(0.0, TABLE_TOP), (1.0, TABLE_BOTTOM)])
    table = Image.composite(table_grad, Image.new("RGBA", (s, s), (0, 0, 0, 0)), table_mask)
    layer = Image.alpha_composite(layer, table)
    img = Image.alpha_composite(img, layer)

    # 轮廓与棱线
    edge = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ed = ImageDraw.Draw(edge)
    ed.line(outer + [outer[0]], fill=(230, 234, 255, 190), width=max(2, round(3 * k)), joint="curve")
    for p in outer:
        r = 1.5 * k
        ed.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=(230, 234, 255, 190))
    ed.line(inner + [inner[0]], fill=(255, 255, 255, 90), width=max(1, round(2 * k)), joint="curve")
    img = Image.alpha_composite(img, edge)

    # 高光星
    glint_pts = [(x * k, y * k) for x, y in _spark_pts(GLINT_X, GLINT_Y, GLINT_R)]
    glint_mask = _poly_mask(s, glint_pts)
    glint_glow = glint_mask.filter(ImageFilter.GaussianBlur(3.5 * k))
    img = Image.alpha_composite(img, _tint(glint_glow, (255, 255, 255), 0.8))
    img = Image.alpha_composite(img, _tint(glint_mask, (255, 255, 255), 0.95))

    # 内描边
    rim = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(rim).rounded_rectangle(
        [k, k, s - 1 - k, s - 1 - k],
        radius=(TILE_RADIUS - 1) * k,
        outline=(255, 255, 255, 28),
        width=max(1, round(2 * k)),
    )
    img = Image.alpha_composite(img, rim)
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
