"""Generate the Luozi v2 brand icon assets.

The mark is a modern "Luozi orb": a deep indigo -> violet glass squircle with a
cyan/violet aurora, a luminous white-cyan stone at its centre, a tilted orbit
ring wrapping around it, and a small sparkle.  It keeps the "falling stone"
idea of the old Luozi icon but is a completely new, original drawing.

Outputs (all in this directory):
    luozi-v2.ico          multi-size Windows icon: 16, 24, 32, 48, 64, 128, 256
                           (16/24/32 use a bolder "small" drawing so the ring
                           stays legible at tiny sizes)
    luozi-v2.png          512 x 512
    luozi-v2-1024.png     1024 x 1024
    luozi-v2-256.png      256 x 256 (handy for README / GitHub)
    icon-preview.png      contact sheet on dark + light backgrounds for review

Run (from the repository root):
    python assets\\v2\\make_icon.py

Dependencies: Pillow + numpy (same venv as the app / tests).
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent

DESIGN = 1024  # design space
SUPERSAMPLE = 2  # render at 2048 then LANCZOS-downsample
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
SMALL_SIZES = {(16, 16), (24, 24), (32, 32)}
RNG_SEED = 20261219


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _smooth(e0: float, e1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _screen(rgb: np.ndarray, color: tuple[int, int, int], glow: np.ndarray, strength: float) -> np.ndarray:
    """Screen-blend a coloured glow (glow in 0..1) onto an rgb float array."""
    c = np.array(color, dtype=np.float32) / 255.0
    g = np.clip(glow * strength, 0.0, 1.0)[..., None]
    return 1.0 - (1.0 - rgb) * (1.0 - c[None, None, :] * g)


def _radial(s: int, cx: float, cy: float, radius: float) -> np.ndarray:
    """Gaussian radial falloff around (cx, cy) in pixel coordinates."""
    yy, xx = np.mgrid[0:s, 0:s].astype(np.float32)
    d2 = ((xx - cx) ** 2 + (yy - cy) ** 2) / (radius * radius)
    return np.exp(-d2)


def _rounded_mask(s: int, inset: float, radius: float) -> np.ndarray:
    layer = Image.new("L", (s, s), 0)
    ImageDraw.Draw(layer).rounded_rectangle((inset, inset, s - inset, s - inset), radius=radius, fill=255)
    return np.asarray(layer, dtype=np.float32) / 255.0


# ---------------------------------------------------------------------------
# layers
# ---------------------------------------------------------------------------
def _background(s: int) -> np.ndarray:
    """Deep indigo -> violet glass tile with cyan / magenta aurora and grain."""
    yy, xx = np.mgrid[0:s, 0:s].astype(np.float32)
    u = (xx + 0.5) / s
    v = (yy + 0.5) / s

    # diagonal gradient (top-left navy -> bottom-right violet)
    t = np.clip(0.5 + (u - 0.5) * 0.66 + (v - 0.5) * 0.86, 0.0, 1.0)
    stops = [
        (0.00, (7, 12, 43)),      # #070C2B
        (0.34, (22, 20, 92)),     # #16145C
        (0.66, (64, 28, 150)),    # #401C96
        (0.88, (111, 44, 203)),   # #6F2CCB
        (1.00, (148, 62, 224)),   # #943EE0
    ]
    rgb = np.zeros((s, s, 3), dtype=np.float32)
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        w = np.clip((t - t0) / (t1 - t0), 0.0, 1.0)
        seg = (t >= t0) & (t <= t1) if i < len(stops) - 2 else (t >= t0)
        a = np.array(c0, dtype=np.float32) / 255.0
        b = np.array(c1, dtype=np.float32) / 255.0
        col = a[None, None, :] * (1.0 - w[..., None]) + b[None, None, :] * w[..., None]
        rgb[seg] = col[seg]
    rgb[t <= stops[0][0]] = np.array(stops[0][1], dtype=np.float32) / 255.0

    # aurora glows
    rgb = _screen(rgb, (56, 214, 255), _radial(s, 0.20 * s, 0.14 * s, 0.36 * s), 0.62)  # cyan top-left
    rgb = _screen(rgb, (86, 108, 255), _radial(s, 0.70 * s, 0.44 * s, 0.42 * s), 0.34)  # electric blue centre
    rgb = _screen(rgb, (232, 78, 255), _radial(s, 0.88 * s, 0.90 * s, 0.34 * s), 0.36)  # magenta bottom-right
    rgb = _screen(rgb, (255, 255, 255), _radial(s, 0.30 * s, -0.06 * s, 0.34 * s), 0.16)  # soft top sheen

    # gentle vignette toward the tile edges for depth
    edge_d = np.sqrt((u - 0.5) ** 2 + (v - 0.5) ** 2) / 0.7071
    rgb *= (1.0 - 0.24 * _smooth(0.55, 1.0, edge_d))[..., None]

    # fine grain to prevent gradient banding in 8-bit PNG
    rng = np.random.default_rng(RNG_SEED)
    rgb += rng.normal(0.0, 0.0045, rgb.shape).astype(np.float32)
    return np.clip(rgb, 0.0, 1.0)


def _ring_masks(s: int, cx: float, cy: float, rx: float, ry: float, width: float, angle: float) -> tuple[np.ndarray, np.ndarray]:
    """Return (full_ring, front_arc) alpha masks for a tilted ellipse, in 0..1."""
    def _draw(front: bool) -> np.ndarray:
        layer = Image.new("L", (s, s), 0)
        d = ImageDraw.Draw(layer)
        bbox = (cx - rx, cy - ry, cx + rx, cy + ry)
        w = max(2, int(round(width)))
        if front:
            d.arc(bbox, start=2, end=178, fill=255, width=w)
        else:
            d.ellipse(bbox, outline=255, width=w)
        layer = layer.rotate(angle, resample=Image.Resampling.BICUBIC, center=(cx, cy))
        return np.asarray(layer, dtype=np.float32) / 255.0

    return _draw(False), _draw(True)


def _ring_color(s: int, cx: float, rx: float) -> np.ndarray:
    """Horizontal white-cyan -> cyan -> violet gradient for the orbit ring."""
    xx = np.arange(s, dtype=np.float32)[None, :]
    t = np.clip((xx - (cx - rx)) / (2.0 * rx), 0.0, 1.0)
    t = np.broadcast_to(t, (s, s))
    c0 = np.array([234, 253, 255], dtype=np.float32) / 255.0
    c1 = np.array([104, 236, 255], dtype=np.float32) / 255.0
    c2 = np.array([170, 146, 255], dtype=np.float32) / 255.0
    left = c0[None, None, :] * (1 - np.clip(t / 0.45, 0, 1))[..., None] + c1[None, None, :] * np.clip(t / 0.45, 0, 1)[..., None]
    right = c1[None, None, :] * (1 - np.clip((t - 0.55) / 0.45, 0, 1))[..., None] + c2[None, None, :] * np.clip((t - 0.55) / 0.45, 0, 1)[..., None]
    return np.where((t < 0.5)[..., None], left, right)


def _ring_layer(s: int, cx: float, cy: float, rx: float, ry: float, width: float, angle: float,
                front: bool, color: np.ndarray, strength: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    """Return (color rgb, alpha) for the ring (front arc or full ellipse) with glow."""
    full, arc = _ring_masks(s, cx, cy, rx, ry, width, angle)
    mask = arc if front else full
    glow = np.asarray(
        Image.fromarray((np.clip(mask, 0, 1) * 255).astype(np.uint8), "L").filter(
            ImageFilter.GaussianBlur(max(1.0, width * 1.15))
        ),
        dtype=np.float32,
    ) / 255.0
    # glow colour: cyan near the middle/right, white-ish left
    glow_rgb = np.array([90, 226, 255], dtype=np.float32) / 255.0
    return color * 1.0, np.clip(mask * strength + glow * 0.0, 0, 1), glow_rgb, glow


def _composite(rgb: np.ndarray, color: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    a = np.clip(alpha, 0.0, 1.0)[..., None]
    return rgb * (1.0 - a) + color * a


def _add_glow(rgb: np.ndarray, glow: np.ndarray, color: tuple[int, int, int], strength: float) -> np.ndarray:
    return _screen(rgb, color, glow, strength)


def _sphere(s: int, cx: float, cy: float, radius: float, rgb: np.ndarray) -> np.ndarray:
    """Shade a glossy luminous sphere directly into rgb."""
    y0 = max(0, int(math.floor(cy - radius - 3)))
    y1 = min(s, int(math.ceil(cy + radius + 4)))
    x0 = max(0, int(math.floor(cx - radius - 3)))
    x1 = min(s, int(math.ceil(cx + radius + 4)))
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    nx = (xx - cx) / radius
    ny = (yy - cy) / radius
    r2 = nx * nx + ny * ny
    nz = np.sqrt(np.clip(1.0 - r2, 0.0, 1.0))

    light = np.array([-0.46, -0.56, 0.69], dtype=np.float32)
    light /= np.linalg.norm(light)
    diff = np.clip(nx * light[0] + ny * light[1] + nz * light[2], 0.0, 1.0)

    half = light + np.array([0.0, 0.0, 1.0], dtype=np.float32)
    half /= np.linalg.norm(half)
    spec = np.clip(nx * half[0] + ny * half[1] + nz * half[2], 0.0, 1.0) ** 46

    c_shadow = np.array([23, 30, 128], dtype=np.float32) / 255.0   # deep indigo
    c_mid = np.array([52, 178, 255], dtype=np.float32) / 255.0     # bright azure
    c_hi = np.array([219, 252, 255], dtype=np.float32) / 255.0     # icy white-cyan
    d = diff[..., None]
    lo = c_shadow[None, None, :] * (1.0 - np.clip(d / 0.58, 0, 1)) + c_mid[None, None, :] * np.clip(d / 0.58, 0, 1)
    hi = c_mid[None, None, :] * (1.0 - np.clip((d - 0.58) / 0.42, 0, 1)) + c_hi[None, None, :] * np.clip((d - 0.58) / 0.42, 0, 1)
    col = np.where((d < 0.58), lo, hi)

    # cyan fresnel rim + violet reflected rim bottom-right
    fres = (1.0 - nz) ** 3
    col += np.array([124, 240, 255], dtype=np.float32)[None, None, :] / 255.0 * (fres[..., None] * 0.52)
    br = np.clip(nx * 0.55 + ny * 0.80, 0.0, 1.0) ** 2 * (1.0 - nz) ** 1.5
    col += np.array([170, 118, 255], dtype=np.float32)[None, None, :] / 255.0 * (br[..., None] * 0.62)

    # specular highlight + glossy hotspot
    col += (spec[..., None] * 1.05)
    hx = (xx - (cx - 0.34 * radius)) / (0.30 * radius)
    hy = (yy - (cy - 0.40 * radius)) / (0.21 * radius)
    hot = np.exp(-(hx * hx + hy * hy) * 1.15)
    col += hot[..., None] * 0.62

    # antialiased edge
    feath = 1.6
    edge = np.clip((1.0 - np.sqrt(r2)) * radius / feath, 0.0, 1.0)
    alpha = np.where(r2 <= 1.0, edge, 0.0).astype(np.float32)
    col = np.clip(col, 0.0, 1.0)

    region = rgb[y0:y1, x0:x1]
    rgb[y0:y1, x0:x1] = region * (1.0 - alpha[..., None]) + col * alpha[..., None]
    return rgb


def _sparkle(s: int, cx: float, cy: float, size: float, rgb: np.ndarray) -> np.ndarray:
    """Add a four-point star sparkle with a soft cyan halo."""
    yy, xx = np.mgrid[0:s, 0:s].astype(np.float32)
    dx = xx - cx
    dy = yy - cy
    reach = size * 2.6
    x0, x1 = max(0, int(cx - reach)), min(s, int(cx + reach) + 1)
    y0, y1 = max(0, int(cy - reach)), min(s, int(cy + reach) + 1)
    dxr = dx[y0:y1, x0:x1]
    dyr = dy[y0:y1, x0:x1]
    core = np.exp(-(dxr * dxr + dyr * dyr) / (2.0 * (size * 0.20) ** 2))
    hbar = np.exp(-(dyr / (size * 0.10)) ** 2) * np.exp(-(dxr / (size * 0.95)) ** 2)
    vbar = np.exp(-(dxr / (size * 0.10)) ** 2) * np.exp(-(dyr / (size * 0.95)) ** 2)
    star = np.clip(core * 1.1 + hbar * 0.95 + vbar * 0.95, 0.0, 1.6)
    halo = np.exp(-(dxr * dxr + dyr * dyr) / (2.0 * (size * 0.62) ** 2))
    region = rgb[y0:y1, x0:x1]
    # cyan halo then white-cyan star
    region = _screen(region, (120, 236, 255), halo * 0.55, 1.0)
    col = np.array([236, 253, 255], dtype=np.float32) / 255.0
    a = np.clip(star, 0.0, 1.0)[..., None]
    region = region * (1.0 - a * 0.92) + col[None, None, :] * (a * 0.92)
    rgb[y0:y1, x0:x1] = region
    return rgb


def _small_bead(s: int, cx: float, cy: float, radius: float, rgb: np.ndarray) -> np.ndarray:
    """Tiny bright bead (like a placed stone) sitting on the ring."""
    glow = _radial(s, cx, cy, radius * 3.4)
    rgb = _add_glow(rgb, glow, (110, 232, 255), 0.55)
    return _sphere(s, cx, cy, radius, rgb)


# ---------------------------------------------------------------------------
# master render
# ---------------------------------------------------------------------------
def render(bold: bool = False) -> Image.Image:
    s = DESIGN * SUPERSAMPLE
    k = s / DESIGN  # design units -> pixels
    inset = 30.0 * k
    tile_radius = 236.0 * k
    mask = _rounded_mask(s, inset, tile_radius)

    rgb = _background(s)

    cx = 512.0 * k
    cy = (500.0 if not bold else 488.0) * k
    if not bold:
        sphere_r = 166.0 * k
        ring_rx, ring_ry, ring_w = 352.0 * k, 128.0 * k, 21.0 * k
        ring_angle = -21.0
        sparkle_at = (808.0 * k, 218.0 * k, 46.0 * k)
        sparkle2_at = (872.0 * k, 292.0 * k, 17.0 * k)
        bead_angle = 205.0
        bead_r = 13.0 * k
    else:
        sphere_r = 198.0 * k
        ring_rx, ring_ry, ring_w = 370.0 * k, 152.0 * k, 50.0 * k
        ring_angle = -21.0
        sparkle_at = (806.0 * k, 214.0 * k, 62.0 * k)
        sparkle2_at = None
        bead_angle = None
        bead_r = 0.0

    # --- halo behind the orb
    halo = _radial(s, cx, cy, 420.0 * k)
    rgb = _add_glow(rgb, halo, (92, 190, 255), 0.55 if not bold else 0.66)
    halo2 = _radial(s, cx - 70.0 * k, cy - 90.0 * k, 240.0 * k)
    rgb = _add_glow(rgb, halo2, (170, 240, 255), 0.34)

    ring_color = _ring_color(s, cx, ring_rx)

    # --- orbit ring: full ellipse sits BEHIND the orb (top half) and the front
    # arc is re-drawn ON TOP of the orb (bottom half), so the ring wraps it.
    _, _, glow_rgb, glow = _ring_layer(s, cx, cy, ring_rx, ring_ry, ring_w, ring_angle, False, ring_color, 1.0)
    rgb = _screen(rgb, (82, 222, 255), glow, 0.78 if not bold else 0.95)
    full, _arc = _ring_masks(s, cx, cy, ring_rx, ring_ry, ring_w, ring_angle)
    rgb = _composite(rgb, ring_color, full * 0.97)

    # --- outer thin halo ring for extra depth (normal drawing only)
    if not bold:
        full2, _ = _ring_masks(s, cx, cy, 420.0 * k, 172.0 * k, 5.0 * k, 21.0)
        rgb = _screen(rgb, (120, 220, 255), np.asarray(
            Image.fromarray((full2 * 255).astype(np.uint8), "L").filter(ImageFilter.GaussianBlur(7.0 * k)),
            dtype=np.float32,
        ) / 255.0, 0.40)
        rgb = _composite(rgb, np.array([150, 220, 255], dtype=np.float32) / 255.0, full2 * 0.34)

    # --- the orb / stone
    rgb = _sphere(s, cx, cy, sphere_r, rgb)

    # --- front arc of the orbit ring, in front of the orb
    _, arc = _ring_masks(s, cx, cy, ring_rx, ring_ry, ring_w, ring_angle)
    arc_glow = np.asarray(
        Image.fromarray((arc * 255).astype(np.uint8), "L").filter(ImageFilter.GaussianBlur(max(1.0, ring_w * 1.25))),
        dtype=np.float32,
    ) / 255.0
    rgb = _screen(rgb, (100, 232, 255), arc_glow, 0.42 if not bold else 0.55)
    rgb = _composite(rgb, np.clip(ring_color * 1.06, 0, 1), arc * 0.98)

    # --- small bead on the ring (upper-left), like a just-placed Go stone
    if bead_angle is not None:
        a = math.radians(bead_angle)
        lx, ly = ring_rx * math.cos(a), ring_ry * math.sin(a)
        ar = math.radians(ring_angle)
        bx = cx + lx * math.cos(ar) - ly * math.sin(ar)
        by = cy + lx * math.sin(ar) + ly * math.cos(ar)
        rgb = _small_bead(s, bx, by, bead_r, rgb)

    # --- sparkles
    rgb = _sparkle(s, sparkle_at[0], sparkle_at[1], sparkle_at[2], rgb)
    if sparkle2_at is not None:
        rgb = _sparkle(s, sparkle2_at[0], sparkle2_at[1], sparkle2_at[2], rgb)

    # --- glassy inner rim (thin light edge, stronger on top)
    inner = _rounded_mask(s, inset + 6.0 * k, tile_radius - 6.0 * k)
    rim = np.clip(mask - inner, 0.0, 1.0)
    yy = np.mgrid[0:s, 0:s][0].astype(np.float32) / s
    rim_strength = 0.42 * (1.0 - yy) ** 1.4 + 0.05
    rgb = _composite(rgb, np.ones((s, s, 3), dtype=np.float32), rim * rim_strength)

    rgb = np.clip(rgb, 0.0, 1.0)
    rgba = np.dstack([(rgb * 255.0 + 0.5).astype(np.uint8), (mask * 255.0 + 0.5).astype(np.uint8)])
    out = Image.fromarray(rgba, "RGBA")
    return out.resize((DESIGN, DESIGN), Image.Resampling.LANCZOS)


# ---------------------------------------------------------------------------
# preview sheet
# ---------------------------------------------------------------------------
def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = []
    fonts = Path(r"C:\Windows\Fonts")
    if bold:
        candidates += [fonts / "msyhbd.ttc", fonts / "segoeuib.ttf", fonts / "arialbd.ttf"]
    candidates += [fonts / "msyh.ttc", fonts / "segoeui.ttf", fonts / "arial.ttf"]
    for c in candidates:
        try:
            if c.is_file():
                return ImageFont.truetype(str(c), size)
        except Exception:
            continue
    return ImageFont.load_default()


def _text(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, font: ImageFont.FreeTypeFont, fill: tuple[int, ...]) -> None:
    draw.text(xy, text, font=font, fill=fill)


def make_preview(master: Image.Image, bold_master: Image.Image) -> Image.Image:
    W, H = 1680, 1072
    img = Image.new("RGB", (W, H), (7, 11, 26))
    # dark aurora background
    grad = np.zeros((H, W, 3), dtype=np.float32)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    u, v = xx / W, yy / H
    base = np.array([7, 11, 26], dtype=np.float32) / 255.0
    grad[:] = base
    for (gx, gy, gr, col, st) in [
        (0.12, 0.10, 0.42, (52, 80, 230), 0.30),
        (0.55, 0.06, 0.40, (128, 56, 220), 0.20),
        (0.92, 0.86, 0.40, (22, 160, 190), 0.16),
    ]:
        g = np.exp(-(((u - gx) ** 2 + (v - gy) ** 2) / (gr * gr)))
        c = np.array(col, dtype=np.float32) / 255.0
        grad = 1.0 - (1.0 - grad) * (1.0 - c[None, None, :] * (g * st)[..., None])
    img = Image.fromarray((np.clip(grad, 0, 1) * 255 + 0.5).astype(np.uint8), "RGB").convert("RGBA")

    # translucent "glass" cards are drawn on an overlay and alpha-composited
    # (ImageDraw on RGBA replaces pixels, it does not blend).
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle((72, 180, 1608, 182), radius=1, fill=(255, 255, 255, 30))
    od.rounded_rectangle((612, 220, 1608, 600), radius=26, fill=(255, 255, 255, 16), outline=(255, 255, 255, 44), width=1)
    od.rounded_rectangle((612, 614, 1608, 894), radius=26, fill=(255, 255, 255, 13), outline=(255, 255, 255, 38), width=1)
    od.rounded_rectangle((72, 908, 1608, 1048), radius=24, fill=(244, 246, 252, 255), outline=(255, 255, 255, 90), width=1)
    img.alpha_composite(overlay)
    draw = ImageDraw.Draw(img)

    white = (241, 245, 255)
    muted = (150, 165, 200)
    cyan = (120, 232, 248)

    # header
    _text(draw, (72, 54), "Luozi v2", _font(58, bold=True), white)
    _text(draw, (322, 76), "图标预览", _font(32, bold=True), (180, 190, 230))
    _text(draw, (76, 134), "落子 Luozi v2  ·  深蓝紫玻璃 + 青白光球 + 轨道环（落子）  ·  原创重绘，未使用旧图标", _font(20), muted)
    # ---- hero icon with soft shadow/glow
    hero = master.resize((410, 410), Image.Resampling.LANCZOS)
    glow_src = hero.filter(ImageFilter.GaussianBlur(34))
    glow_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    glow_layer.paste(glow_src, (128, 312), glow_src)
    glow_layer.putalpha(glow_layer.getchannel("A").point(lambda a: int(a * 0.55)))
    img.alpha_composite(glow_layer)
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle((166, 704, 546, 760), radius=28, fill=(0, 0, 0, 175))
    shadow = shadow.filter(ImageFilter.GaussianBlur(22))
    img.alpha_composite(shadow)
    img.alpha_composite(hero, (126, 300))
    _text(draw, (128, 748), "luozi-v2-1024.png  ·  luozi-v2.png (512)", _font(19), muted)
    _text(draw, (128, 782), "luozi-v2.ico: 16 / 24 / 32 / 48 / 64 / 128 / 256", _font(19), cyan)

    # ---- card 1: actual sizes on dark
    _text(draw, (646, 238), "实际尺寸（1:1）", _font(22, bold=True), white)
    x = 660
    baseline = 546
    for size, label in [(256, "256"), (128, "128"), (64, "64"), (48, "48"), (32, "32"), (24, "24"), (16, "16")]:
        src = bold_master if (size, size) in SMALL_SIZES else master
        ico = src.resize((size, size), Image.Resampling.LANCZOS)
        img.alpha_composite(ico, (x, baseline - size))
        _text(draw, (x, 554), label, _font(17, bold=size == 256), cyan if size == 256 else muted)
        x += size + 30
    _text(draw, (660, 578), "小尺寸（16/24/32）使用加粗版绘制：光球更大、轨道环更粗，避免任务栏/标题栏里糊成一团。", _font(15), muted)

    # ---- card 2: zoomed small sizes
    _text(draw, (646, 638), "小尺寸放大检查（3× 最近邻）", _font(22, bold=True), white)
    x = 668
    for size in (16, 24, 32):
        ico = bold_master.resize((size, size), Image.Resampling.LANCZOS).resize((size * 3, size * 3), Image.Resampling.NEAREST)
        img.alpha_composite(ico, (x, 692))
        _text(draw, (x, 692 + size * 3 + 12), f"{size}px → {size * 3}px", _font(16), muted)
        x += size * 3 + 52
    _text(draw, (1010, 704), "16px 仍能读出发光石 + 环", _font(20, bold=True), cyan)
    _text(draw, (1010, 744), "轨道环下弧从光球前方绕过，", _font(17), muted)
    _text(draw, (1010, 774), "上弧藏在光球身后，形成“环绕 / 落子”的层次。", _font(17), muted)
    _text(draw, (1010, 824), "配色：#070C2B → #401C96 → #943EE0；青 #5FE7FF；白 #EAFDFF", _font(15), (135, 150, 185))

    # ---- card 3: light background (taskbar / explorer / README)
    _text(draw, (104, 940), "浅色背景（资源管理器 / 任务栏 / README）", _font(20, bold=True), (34, 42, 74))
    x = 700
    for size in (16, 24, 32, 48, 64, 128):
        src = bold_master if (size, size) in SMALL_SIZES else master
        ico = src.resize((size, size), Image.Resampling.LANCZOS)
        img.alpha_composite(ico, (x, 974 - size // 2))
        x += size + 40
    _text(draw, (1226, 964), "浅色下 16–128px 仍保留青白核心与紫色底。", _font(17), (86, 96, 128))

    return img.convert("RGB")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main() -> int:
    print("rendering normal master ...")
    master = render(bold=False)
    print("rendering bold (small-size) master ...")
    bold_master = render(bold=True)

    # PNGs
    master.save(HERE / "luozi-v2-1024.png", format="PNG", optimize=True)
    master.resize((512, 512), Image.Resampling.LANCZOS).save(HERE / "luozi-v2.png", format="PNG", optimize=True)
    master.resize((256, 256), Image.Resampling.LANCZOS).save(HERE / "luozi-v2-256.png", format="PNG", optimize=True)

    # per-size frames: bolder drawing for the tiny sizes
    frames: list[Image.Image] = []
    for size, _ in ICO_SIZES:
        src = bold_master if (size, size) in SMALL_SIZES else master
        frames.append(src.resize((size, size), Image.Resampling.LANCZOS))
    # Pillow's ICO writer picks the provided frame when its size matches exactly.
    by_size = {f.size: f for f in frames}
    main_im = by_size[(256, 256)]
    ico_path = HERE / "luozi-v2.ico"
    main_im.save(
        ico_path,
        format="ICO",
        sizes=ICO_SIZES,
        append_images=[by_size[s] for s in ICO_SIZES if s != (256, 256)],
    )

    # preview sheet
    preview = make_preview(master, bold_master)
    preview.save(HERE / "icon-preview.png", format="PNG", optimize=True)

    # sanity readback
    with Image.open(ico_path) as ico:
        got = sorted(ico.ico.sizes())
        print("ico sizes:", got)
        if got != sorted(ICO_SIZES):
            raise SystemExit(f"ICO size mismatch: {got}")
        ico.size = (256, 256)
    for name in ("luozi-v2.ico", "luozi-v2.png", "luozi-v2-1024.png", "luozi-v2-256.png", "icon-preview.png"):
        p = HERE / name
        with Image.open(p) as im:
            print(f"wrote {p.name}: {p.stat().st_size} bytes, {im.size[0]}x{im.size[1]}, {im.mode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
