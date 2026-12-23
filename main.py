#!/usr/bin/env python3
"""Corgi Astronaut Slurping Ramen in Zero Gravity.

Pure-stdlib cartoon renderer: draws the scene with layered vector-style
shapes into a supersampled pixel buffer, downsamples for anti-aliasing,
and writes a 1024x1024 PNG to /output/entry.png (or ./entry.png locally).
"""
import math
import os
import random
import struct
import sys
import zlib

W = H = 1024          # final image size
SS = 2                # supersampling factor for anti-aliasing
CW, CH = W * SS, H * SS
buf = bytearray(CW * CH * 3)
clip = None           # optional (cx, cy, r) circular clip, in final coords


def C(hexstr):
    h = hexstr.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def mix(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def span(y, x0, x1, col, alpha=1.0):
    """Fill one horizontal span (final coords) on supersampled row y*SS.."""
    if x1 < x0:
        x0, x1 = x1, x0
    if clip is not None:
        cx, cy, r = clip
        dy = y - cy
        if abs(dy) >= r:
            return
        dx = math.sqrt(r * r - dy * dy)
        x0 = max(x0, cx - dx)
        x1 = min(x1, cx + dx)
        if x1 < x0:
            return
    xa = max(0, int(round(x0 * SS)))
    xb = min(CW - 1, int(round(x1 * SS)))
    if xb < xa:
        return
    pix = bytes(col)
    for yy in range(int(round(y * SS)), int(round(y * SS)) + SS):
        if yy < 0 or yy >= CH:
            continue
        base = (yy * CW + xa) * 3
        n = xb - xa + 1
        if alpha >= 1.0:
            buf[base:base + n * 3] = pix * n
        else:
            ia = 1.0 - alpha
            for i in range(base, base + n * 3, 3):
                buf[i] = int(buf[i] * ia + col[0] * alpha)
                buf[i + 1] = int(buf[i + 1] * ia + col[1] * alpha)
                buf[i + 2] = int(buf[i + 2] * ia + col[2] * alpha)


def rect(x0, y0, x1, y1, col, alpha=1.0):
    y = y0
    while y <= y1:
        span(y, x0, x1, col, alpha)
        y += 1.0 / SS


def ellipse(cx, cy, rx, ry, col, alpha=1.0, rot=0.0):
    """Filled ellipse, optionally rotated (degrees)."""
    if rot == 0.0:
        y = cy - ry
        while y <= cy + ry:
            t = (y - cy) / ry
            dx = rx * math.sqrt(max(0.0, 1.0 - t * t))
            span(y, cx - dx, cx + dx, col, alpha)
            y += 1.0 / SS
        return
    th = math.radians(rot)
    ct, st = math.cos(th), math.sin(th)
    R = max(rx, ry)
    # quadratic coefficients for rotated ellipse, solved per row
    A = (ct / rx) ** 2 + (st / ry) ** 2
    y = cy - R
    while y <= cy + R:
        dy = y - cy
        B = 2 * dy * ct * st * (1.0 / rx ** 2 - 1.0 / ry ** 2)
        Cc = dy * dy * ((st / rx) ** 2 + (ct / ry) ** 2) - 1.0
        disc = B * B - 4 * A * Cc
        if disc >= 0:
            sq = math.sqrt(disc)
            span(y, cx + (-B - sq) / (2 * A), cx + (-B + sq) / (2 * A),
                 col, alpha)
        y += 1.0 / SS


def ell(cx, cy, rx, ry, col, outline=None, ow=5.0, rot=0.0, alpha=1.0):
    if outline is not None:
        ellipse(cx, cy, rx + ow, ry + ow, outline, alpha, rot)
    ellipse(cx, cy, rx, ry, col, alpha, rot)


def circle(cx, cy, r, col, outline=None, ow=5.0, alpha=1.0):
    ell(cx, cy, r, r, col, outline, ow, 0.0, alpha)


def polygon(pts, col, alpha=1.0):
    ys = [p[1] for p in pts]
    y = math.floor(min(ys))
    n = len(pts)
    while y <= max(ys):
        xs = []
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            if (y1 <= y < y2) or (y2 <= y < y1):
                xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
        xs.sort()
        for i in range(0, len(xs) - 1, 2):
            span(y, xs[i], xs[i + 1], col, alpha)
        y += 1.0 / SS


def poly(pts, col, outline=None, ow=5.0, alpha=1.0):
    if outline is not None:
        stroke(pts + [pts[0]], ow * 2, outline, alpha)
    polygon(pts, col, alpha)


def stroke(pts, width, col, alpha=1.0):
    """Thick polyline with round joins/caps (stamped circles)."""
    r = width / 2.0
    for i in range(len(pts) - 1):
        x1, y1 = pts[i]
        x2, y2 = pts[i + 1]
        dist = math.hypot(x2 - x1, y2 - y1)
        steps = max(1, int(dist / max(1.0, r * 0.45)))
        for s in range(steps + 1):
            t = s / steps
            ellipse(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, r, r, col, alpha)


def bez(p0, p1, p2, p3, width, col, alpha=1.0):
    pts = []
    for i in range(41):
        t = i / 40
        u = 1 - t
        pts.append((
            u**3 * p0[0] + 3 * u * u * t * p1[0] +
            3 * u * t * t * p2[0] + t**3 * p3[0],
            u**3 * p0[1] + 3 * u * u * t * p1[1] +
            3 * u * t * t * p2[1] + t**3 * p3[1]))
    stroke(pts, width, col, alpha)


def arc(cx, cy, rx, ry, a0, a1, width, col, alpha=1.0):
    """Elliptical arc stroke, angles in degrees (0 = +x, clockwise)."""
    steps = max(8, int(abs(a1 - a0) / 3))
    pts = []
    for i in range(steps + 1):
        a = math.radians(a0 + (a1 - a0) * i / steps)
        pts.append((cx + rx * math.cos(a), cy + ry * math.sin(a)))
    stroke(pts, width, col, alpha)


def ring(cx, cy, r, width, col, alpha=1.0):
    arc(cx, cy, r, r, 0, 360, width, col, alpha)


def noodle(pts_list, width=13.0):
    """A ramen strand: golden-brown casing under a pale noodle core.
    pts_list is a list of cubic-bezier control-point tuples."""
    for p in pts_list:
        bez(*p, width + 5, NOODLE_EDGE)
    for p in pts_list:
        bez(*p, width, NOODLE)


# palette -----------------------------------------------------------------
INK = C("2b2118")        # warm dark outline
WALL_TOP = C("173a4d")
WALL_BOT = C("0d2436")
PANEL = C("1f4a61")
RIVET = C("7fb2c9")
SPACE = C("071527")
STAR = C("fff6d8")
EARTH = C("2f7fd0")
EARTH_DK = C("1d5aa8")
LAND = C("57b06a")
LAND2 = C("8fce62")
CLOUD = C("ffffff")
ATMO = C("8fe3ff")
METAL = C("c8d6de")
METAL_DK = C("7e97a6")
SUIT = C("f4f7f9")
SUIT_SH = C("cfdde6")
ORANGE = C("e8913a")     # corgi coat
ORANGE_DK = C("c96f24")
CREAM = C("fff3e0")      # corgi white markings
PINK = C("f7a8b8")
TONGUE = C("f2799b")
MOUTH = C("7a2e35")
CUP_RED = C("d93b3b")
CUP_CREAM = C("fff1d6")
BROTH = C("f2a541")
NOODLE = C("ffd873")
NOODLE_EDGE = C("d99a2b")
EGG_WHITE = C("fffaf0")
YOLK = C("ff9d1c")
GREEN = C("4caf50")
TEAL = C("2ec4b6")

# tiny 5x7 bitmap font, just the letters the cup label needs -------------
FONT = {
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "!": ["00100", "00100", "00100", "00100", "00100", "00000", "00100"],
}


def text(s, cx, cy, px, col):
    w = len(s) * 6 * px - px
    x = cx - w / 2
    for ch in s:
        glyph = FONT[ch]
        for row in range(7):
            for cidx in range(5):
                if glyph[row][cidx] == "1":
                    rect(x + cidx * px, cy - 3.5 * px + row * px,
                         x + (cidx + 1) * px - 1, cy - 3.5 * px + (row + 1) * px - 1,
                         col)
        x += 6 * px


def sparkle(cx, cy, r, col=STAR, alpha=1.0):
    poly([(cx, cy - r), (cx + r * 0.22, cy - r * 0.22), (cx + r, cy),
          (cx + r * 0.22, cy + r * 0.22), (cx, cy + r),
          (cx - r * 0.22, cy + r * 0.22), (cx - r, cy),
          (cx - r * 0.22, cy - r * 0.22)], col, alpha=alpha)


def droplet(cx, cy, r):
    """A floating sphere of broth, amber with a bright highlight."""
    circle(cx, cy, r, BROTH, outline=NOODLE_EDGE, ow=2.5)
    circle(cx - r * 0.35, cy - r * 0.4, r * 0.32, C("ffe9b0"))


def draw_cabin():
    # wall gradient
    for y in range(H):
        span(y, 0, W, mix(WALL_TOP, WALL_BOT, y / H))
    # wall panels
    for x in (128, 896):
        rect(x, 0, x + 4, H, PANEL)
    rect(0, 884, W, 888, PANEL)
    for (x, y) in [(64, 64), (64, 820), (960, 64), (960, 820), (64, 440)]:
        circle(x, y, 7, METAL_DK)
        circle(x - 2, y - 2, 2.5, METAL)
    # soft glow behind the porthole
    ellipse(700, 332, 352, 352, C("2a6a8a"), alpha=0.35)
    ellipse(700, 332, 318, 318, C("3d8ab0"), alpha=0.30)


def draw_porthole():
    global clip
    cx, cy, r = 700, 332, 288
    # frame
    circle(cx, cy, r + 26, METAL_DK, outline=INK, ow=6)
    circle(cx, cy, r + 8, METAL)
    clip = (cx, cy, r)
    # space inside
    rect(cx - r, cy - r, cx + r, cy + r, SPACE)
    rng = random.Random(7)
    for _ in range(90):
        x = cx + rng.uniform(-r, r)
        y = cy + rng.uniform(-r, r)
        if math.hypot(x - cx, y - cy) < r - 6:
            circle(x, y, rng.uniform(1.2, 3.2), STAR,
                   alpha=rng.uniform(0.5, 1.0))
    sparkle(cx - 168, cy - 150, 16)
    sparkle(cx + 196, cy - 196, 12)
    sparkle(cx + 236, cy - 60, 9)
    # little moon, top right of the window where the helmet cannot hide it
    circle(cx + 168, cy - 208, 30, C("e8e4d2"), outline=INK, ow=4)
    circle(cx + 158, cy - 218, 7, C("cfc9ae"))
    circle(cx + 178, cy - 196, 5, C("cfc9ae"))
    circle(cx + 182, cy - 222, 4, C("cfc9ae"))
    # Earth: big limb rising through the lower half of the window, biased
    # right so a generous slice stays visible beside the helmet
    ex, ey, er = cx + 96, cy + 316, 356
    circle(ex, ey, er, EARTH)
    ellipse(ex - 170, ey - 190, 180, 116, EARTH_DK, alpha=0.5, rot=-18)
    # continents (chunky blobs)
    for (bx, by, brx, bry, rot, col) in [
            (ex - 220, ey - 246, 100, 60, -24, LAND),
            (ex - 128, ey - 166, 74, 92, 18, LAND2),
            (ex + 30, ey - 292, 104, 58, 10, LAND),
            (ex + 178, ey - 188, 74, 54, -14, LAND2),
            (ex - 36, ey - 130, 92, 52, 6, LAND),
            (ex + 108, ey - 96, 70, 46, 20, LAND)]:
        ellipse(bx, by, brx, bry, col, rot=rot)
    # cloud swirls
    for (bx, by, brx, bry, rot) in [
            (ex - 230, ey - 296, 116, 25, -16), (ex - 10, ey - 332, 146, 29, -6),
            (ex + 196, ey - 286, 104, 23, 12), (ex - 90, ey - 212, 126, 23, 8),
            (ex + 130, ey - 140, 116, 21, -10), (ex - 260, ey - 160, 86, 19, 14)]:
        ellipse(bx, by, brx, bry, CLOUD, alpha=0.92, rot=rot)
    arc(ex - 80, ey - 252, 86, 38, 180, 350, 15, CLOUD, alpha=0.85)
    arc(ex + 150, ey - 232, 66, 30, 190, 360, 13, CLOUD, alpha=0.85)
    # night-side shading + atmosphere rim
    ellipse(ex + 320, ey - 40, 280, 340, C("0a2c52"), alpha=0.30, rot=24)
    arc(ex, ey, er - 4, er - 4, 180, 360, 13, ATMO, alpha=0.95)
    arc(ex, ey, er + 9, er + 9, 195, 345, 7, ATMO, alpha=0.45)
    clip = None
    # inner frame shadow + bolts
    ring(cx, cy, r + 2, 10, METAL_DK)
    ring(cx, cy, r + 20, 5, C("e6f0f5"))
    for i in range(12):
        a = math.radians(i * 30 + 15)
        bx, by = cx + (r + 17) * math.cos(a), cy + (r + 17) * math.sin(a)
        circle(bx, by, 8, METAL_DK, outline=INK, ow=2.5)
        circle(bx - 2, by - 2, 2.5, C("eef6fa"))


def paw(cx, cy, r, rot=0.0):
    """Orange paw with pink toe beans, seen from the pad side."""
    ell(cx, cy, r, r * 0.92, ORANGE, outline=INK, ow=5, rot=rot)
    ell(cx, cy + r * 0.28, r * 0.42, r * 0.3, PINK, rot=rot)
    for dx, dy in [(-0.58, -0.34), (-0.2, -0.52), (0.2, -0.52), (0.58, -0.34)]:
        ell(cx + dx * r, cy + dy * r, r * 0.17, r * 0.23, PINK, rot=rot)


def limb(p0, p1, p2, width=72):
    """A suit limb: ink casing, white suit, soft shading stripe."""
    bez(p0, p1, p2, p2, width + 11, INK)
    bez(p0, p1, p2, p2, width, SUIT)
    bez((p0[0] + 8, p0[1] + 10), (p1[0] + 8, p1[1] + 12),
        (p2[0] + 4, p2[1] + 8), (p2[0] + 4, p2[1] + 8), width * 0.34, SUIT_SH)


def draw_corgi_body():
    # backpack with two tanks, peeking out behind the left shoulder
    poly([(188, 606), (296, 586), (312, 812), (202, 838)], TEAL,
         outline=INK, ow=5)
    ell(232, 700, 30, 96, METAL, outline=INK, ow=4)
    ell(232, 622, 30, 20, CUP_RED, outline=INK, ow=3)
    circle(232, 700, 13, C("fff3c4"), outline=INK, ow=3)
    # air hose from backpack up to the helmet
    bez((300, 620), (206, 560), (196, 470), (238, 420), 21, INK)
    bez((300, 620), (206, 560), (196, 470), (238, 420), 13, C("9fc6d8"))
    # stubby legs kicking in zero-G, paw beans showing
    limb((356, 862), (292, 918), (252, 952), 78)
    limb((536, 862), (604, 902), (644, 928), 78)
    paw(238, 958, 46, rot=-18)
    paw(660, 934, 46, rot=16)
    # tail nub wiggling out behind the body
    circle(240, 812, 36, ORANGE, outline=INK, ow=5)
    circle(226, 798, 16, CREAM)
    arc(196, 776, 26, 26, 120, 250, 6, STAR, alpha=0.9)
    arc(192, 836, 22, 22, 110, 240, 6, STAR, alpha=0.9)
    # round suit body (corgi loaf in a spacesuit)
    ell(438, 758, 192, 176, SUIT, outline=INK, ow=6, rot=-5)
    ell(516, 806, 128, 118, SUIT_SH, alpha=0.55, rot=-5)
    ell(368, 688, 104, 78, CLOUD, alpha=0.8, rot=-14)
    # left arm waving hello, right arm reaching for the ramen
    limb((292, 706), (196, 640), (168, 556), 70)
    paw(162, 528, 44, rot=-12)
    limb((586, 706), (656, 664), (692, 618), 70)
    # collar ring where the helmet locks on
    ell(438, 642, 128, 40, METAL, outline=INK, ow=5)
    ell(438, 634, 128, 36, C("e6f0f5"))
    for x in (356, 438, 520):
        circle(x, 646, 8, METAL_DK, outline=INK, ow=2.5)
    # chest control panel with chunky buttons
    poly([(380, 716), (500, 716), (512, 802), (368, 802)], SUIT_SH,
         outline=INK, ow=5)
    poly([(398, 732), (466, 732), (470, 762), (394, 762)], C("123c46"),
         outline=INK, ow=3)
    sparkle(432, 747, 11, C("7df9d4"))
    circle(488, 744, 11, CUP_RED, outline=INK, ow=3)
    circle(412, 782, 11, TEAL, outline=INK, ow=3)
    circle(448, 782, 11, C("ffc93c"), outline=INK, ow=3)
    circle(484, 782, 11, C("4d96ff"), outline=INK, ow=3)
    # mission patch: paw print among stars
    circle(322, 724, 34, C("1d3557"), outline=INK, ow=4)
    ring(322, 724, 27, 3, C("ffc93c"))
    ell(322, 732, 11, 9, CREAM)
    for dx, dy in [(-13, -6), (-4.5, -11), (4.5, -11), (13, -6)]:
        ell(322 + dx, 724 + dy, 4.6, 6, CREAM)
    # belt + buckle (the ramen cup tethers here)
    arc(438, 742, 188, 168, 32, 148, 26, C("e4572e"))
    poly([(414, 884), (466, 884), (466, 916), (414, 916)], C("ffc93c"),
         outline=INK, ow=4)
    sparkle(440, 900, 10, INK)


def draw_corgi_head():
    # tall corgi ears (inside the bubble), pink inners
    poly([(300, 392), (328, 244), (352, 232), (424, 322)], ORANGE,
         outline=INK, ow=6)
    poly([(576, 392), (548, 244), (524, 232), (452, 322)], ORANGE,
         outline=INK, ow=6)
    poly([(328, 356), (342, 268), (398, 322)], PINK)
    poly([(548, 356), (534, 268), (478, 322)], PINK)
    # cheek fluff scallops
    for (x, y, r) in [(272, 478, 44), (282, 540, 42), (604, 478, 44),
                      (594, 540, 42)]:
        circle(x, y, r, ORANGE)
    # head
    ell(438, 454, 182, 162, ORANGE, outline=INK, ow=6)
    ell(438, 356, 150, 74, C("f2a54e"), alpha=0.65)      # forehead light
    # white blaze + muzzle
    ell(438, 398, 46, 104, CREAM)
    ell(438, 528, 102, 92, CREAM)
    ell(350, 404, 30, 15, CREAM, rot=-12)                # eyebrow dots
    ell(526, 404, 30, 15, CREAM, rot=12)
    # blush
    ell(318, 522, 36, 19, PINK, alpha=0.75, rot=-8)
    ell(558, 522, 36, 19, PINK, alpha=0.75, rot=8)
    # happy closed eyes (∩ ∩) with tiny lashes
    arc(356, 458, 36, 30, 185, 355, 12, INK)
    arc(520, 458, 36, 30, 185, 355, 12, INK)
    stroke([(318, 442), (304, 430)], 8, INK)
    stroke([(558, 442), (572, 430)], 8, INK)
    # nose
    ell(438, 510, 36, 25, INK)
    ell(424, 500, 12, 7, C("6b5a4a"), rot=-18)
    stroke([(438, 534), (438, 548)], 7, INK)
    # wide-open slurping mouth, tongue out
    ell(438, 584, 52, 44, MOUTH, outline=INK, ow=5)
    ell(430, 614, 34, 27, TONGUE, outline=INK, ow=4, rot=10)
    stroke([(424, 596), (428, 622)], 5, C("d95d84"))
    # freckles
    for (x, y) in [(372, 528), (390, 540), (504, 528), (486, 540)]:
        circle(x, y, 3.5, ORANGE_DK)


def draw_helmet():
    cx, cy, r = 438, 428, 240
    # antenna with a red beacon ball
    stroke([(292, 246), (238, 152)], 10, INK)
    stroke([(292, 246), (238, 152)], 5, METAL)
    circle(234, 144, 17, CUP_RED, outline=INK, ow=4)
    circle(228, 138, 5, C("ffb3ab"))
    sparkle(196, 108, 15)
    # glass bubble
    circle(cx, cy, r, CLOUD, alpha=0.10)
    # rim: chunky metal ring with an ink edge
    ring(cx, cy, r + 6, 9, INK)
    ring(cx, cy, r, 17, METAL)
    ring(cx, cy, r - 10, 4, C("eef6fa"))
    # side pods (comms + lamp)
    circle(cx - r - 2, cy + 44, 30, TEAL, outline=INK, ow=5)
    circle(cx - r - 2, cy + 44, 13, C("123c46"))
    circle(cx + r + 2, cy + 44, 30, C("ffc93c"), outline=INK, ow=5)
    circle(cx + r + 2, cy + 44, 13, C("fff3c4"))
    # glass highlights
    arc(cx, cy, r - 34, r - 34, 196, 262, 17, CLOUD, alpha=0.75)
    arc(cx, cy, r - 62, r - 62, 210, 248, 10, CLOUD, alpha=0.55)
    arc(cx, cy, r - 30, r - 30, 24, 58, 10, CLOUD, alpha=0.4)
    # noodle hatch: a little port in the glass the noodles thread through
    circle(622, 566, 27, METAL_DK, outline=INK, ow=4)
    circle(622, 566, 17, C("123c46"))


def draw_ramen_cup():
    # tether string from the belt to the cup (dashed, wavy)
    pts = []
    for i in range(41):
        t = i / 40
        u = 1 - t
        pts.append((u**3 * 566 + 3 * u * u * t * 612 +
                    3 * u * t * t * 596 + t**3 * 656,
                    u**3 * 876 + 3 * u * u * t * 934 +
                    3 * u * t * t * 806 + t**3 * 812))
    for i in range(0, 40, 4):
        stroke(pts[i:i + 3], 6, STAR)
    circle(656, 812, 10, METAL_DK, outline=INK, ow=3)
    # cup body: tapered, red with a cream label band
    poly([(642, 706), (874, 706), (846, 884), (670, 884)], CUP_CREAM,
         outline=INK, ow=6)
    poly([(642, 706), (874, 706), (868, 762), (648, 762)], CUP_RED)
    poly([(662, 828), (854, 828), (846, 884), (670, 884)], CUP_RED)
    stroke([(648, 762), (868, 762)], 5, INK)
    stroke([(662, 828), (854, 828)], 5, INK)
    # label: RAMEN! plus a paw print
    text("RAMEN!", 758, 790, 5.5, CUP_RED)
    ell(758, 858, 15, 12, CUP_CREAM)
    for dx, dy in [(-18, -9), (-6, -15), (6, -15), (18, -9)]:
        ell(758 + dx, 856 + dy, 6, 8, CUP_CREAM)
    # broth surface with a noodle mound, narutomaki and spring onions
    ell(758, 706, 116, 36, BROTH, outline=INK, ow=6)
    ell(758, 700, 92, 27, C("f7bc5e"))
    for (x, y, r) in [(700, 694, 30), (758, 686, 36), (816, 694, 30),
                      (730, 706, 28), (788, 706, 28)]:
        circle(x, y, r, NOODLE, outline=NOODLE_EDGE, ow=4)
    arc(758, 686, 22, 13, 0, 300, 6, NOODLE_EDGE)
    arc(700, 694, 16, 9, 40, 340, 5, NOODLE_EDGE)
    arc(816, 694, 16, 9, 200, 500, 5, NOODLE_EDGE)
    arc(730, 706, 17, 9, 120, 420, 5, NOODLE_EDGE)
    arc(788, 706, 17, 9, 300, 600, 5, NOODLE_EDGE)
    arc(758, 700, 34, 16, 180, 360, 6, C("ffe9a8"))
    # narutomaki slice bobbing in the broth
    circle(824, 682, 21, CLOUD, outline=INK, ow=3.5)
    arc(824, 682, 12, 12, 0, 300, 6, PINK)
    arc(824, 682, 5, 5, 90, 420, 5, PINK)
    for (x, y) in [(688, 712), (726, 676), (796, 672), (846, 706)]:
        ring(x, y, 7, 5, GREEN)
    # peeled lid floating away, still dripping
    ell(896, 612, 72, 23, CUP_CREAM, outline=INK, ow=5, rot=-24)
    ell(896, 612, 52, 14, CUP_CREAM, outline=CUP_RED, ow=4, rot=-24)
    ell(896, 612, 20, 7, CUP_RED, rot=-24)
    droplet(856, 652, 9)
    droplet(928, 668, 7)


def draw_noodles_and_chopsticks():
    # escaping strands first (behind chopsticks): zero-G noodle chaos
    noodle([((790, 678), (856, 596), (806, 512), (880, 452)),
            ((880, 452), (928, 412), (902, 362), (946, 330))], 12)
    noodle([((706, 676), (640, 612), (668, 528), (596, 478)),
            ((596, 478), (540, 440), (566, 392), (520, 356))], 11)
    # one strand has looped itself around the right ear, inside the bubble
    noodle([((520, 356), (498, 322), (506, 288), (536, 292)),
            ((536, 292), (566, 296), (572, 332), (546, 350)),
            ((546, 350), (528, 362), (512, 348), (520, 356))], 11)
    # a free strand curled into a heart, top right
    noodle([((946, 330), (918, 292), (962, 262), (982, 300)),
            ((982, 300), (996, 330), (968, 356), (946, 330))], 10)
    # main slurp bundle: cup -> noodle hatch -> mouth
    noodle([((736, 684), (676, 640), (648, 606), (624, 570)),
            ((624, 570), (566, 552), (516, 566), (470, 578))], 14)
    noodle([((766, 680), (706, 622), (664, 596), (628, 560)),
            ((628, 560), (560, 534), (508, 552), (462, 566))], 12)
    noodle([((712, 690), (660, 652), (640, 614), (618, 580)),
            ((618, 580), (556, 576), (512, 592), (476, 592))], 11)
    # chopsticks chasing the runaway egg half (chunky, so they read small)
    stroke([(668, 648), (896, 496)], 17, INK)
    stroke([(668, 648), (896, 496)], 11, C("d99a4e"))
    stroke([(656, 606), (908, 556)], 17, INK)
    stroke([(656, 606), (908, 556)], 11, C("e8b06a"))
    # a strand snagged on the chopstick tips
    noodle([((856, 522), (896, 556), (852, 596), (812, 566)),
            ((812, 566), (782, 544), (800, 508), (836, 516))], 10)
    # the egg half, making its escape
    ell(902, 498, 46, 38, EGG_WHITE, outline=INK, ow=5, rot=-18)
    circle(906, 496, 21, YOLK, outline=NOODLE_EDGE, ow=3.5)
    circle(898, 488, 6, C("ffd873"))
    arc(902, 498, 66, 54, 300, 392, 6, STAR, alpha=0.9)
    arc(902, 498, 84, 70, 312, 380, 6, STAR, alpha=0.6)
    # paw gripping the chopsticks
    paw(682, 624, 42, rot=14)
    # broth droplets drifting everywhere
    for (x, y, r) in [(640, 500, 11), (584, 640, 9), (700, 556, 8),
                      (826, 640, 10), (936, 586, 8), (612, 726, 9),
                      (520, 668, 7), (964, 448, 9), (660, 420, 7)]:
        droplet(x, y, r)
    # stray spring-onion rings + sparkles
    for (x, y) in [(604, 452), (720, 470), (946, 700), (560, 730)]:
        ring(x, y, 9, 6, GREEN)
    # zero-G bounce arcs by the waving paw and kicking feet
    arc(162, 528, 66, 60, 150, 235, 7, STAR, alpha=0.85)
    arc(238, 958, 68, 62, 96, 178, 7, STAR, alpha=0.7)
    arc(660, 934, 68, 62, 8, 84, 7, STAR, alpha=0.7)
    sparkle(120, 300, 17)
    sparkle(92, 700, 13)
    sparkle(962, 180, 15)
    sparkle(150, 920, 12)


def draw_floating_bits():
    # a sauce packet drifting by, bottom left
    poly([(96, 812), (172, 788), (192, 862), (116, 888)], CUP_RED,
         outline=INK, ow=5)
    poly([(108, 828), (168, 810), (178, 846), (118, 864)], CUP_CREAM)
    droplet(144, 836, 13)
    arc(96, 812, 30, 30, 140, 260, 6, STAR, alpha=0.8)
    # a tiny flag patch sign on the wall, top left
    poly([(56, 120), (196, 120), (196, 196), (56, 196)], C("1d3557"),
         outline=INK, ow=5)
    ell(96, 166, 17, 14, CREAM)
    for dx, dy in [(-21, -11), (-7, -18), (7, -18), (21, -11)]:
        ell(96 + dx, 162 + dy, 7, 9.5, CREAM)
    sparkle(158, 146, 13, C("ffc93c"))
    sparkle(170, 178, 9, C("ffc93c"))
    # soft floor shadow glow so the corgi floats above something
    ellipse(512, 972, 420, 44, C("06182a"), alpha=0.55)


def render():
    draw_cabin()
    draw_porthole()
    draw_floating_bits()
    draw_corgi_body()
    draw_corgi_head()
    draw_helmet()
    draw_ramen_cup()
    draw_noodles_and_chopsticks()


def downsample():
    """Box-downsample the supersampled buffer to the final size."""
    out = bytearray(W * H * 3)
    area = SS * SS
    for y in range(H):
        for x in range(W):
            r = g = b = 0
            for dy in range(SS):
                base = ((y * SS + dy) * CW + x * SS) * 3
                for dx in range(SS):
                    i = base + dx * 3
                    r += buf[i]
                    g += buf[i + 1]
                    b += buf[i + 2]
            o = (y * W + x) * 3
            out[o] = r // area
            out[o + 1] = g // area
            out[o + 2] = b // area
    return out


def write_png(path, pixels):
    raw = bytearray()
    stride = W * 3
    for y in range(H):
        raw.append(0)  # filter: none
        raw += pixels[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)
    return len(png)


def main():
    render()
    if len(sys.argv) > 1:
        out = sys.argv[1]
    elif os.path.isdir("/output"):
        out = "/output/entry.png"
    else:
        out = "entry.png"
    size = write_png(out, downsample())
    print(f"wrote {out} ({W}x{H}, {size} bytes)")


if __name__ == "__main__":
    main()
