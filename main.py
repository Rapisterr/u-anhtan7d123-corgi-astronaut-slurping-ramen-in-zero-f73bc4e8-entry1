#!/usr/bin/env python3
"""Corgi astronaut slurping ramen in zero gravity.

Pure-stdlib procedural illustration: a small scanline rasterizer draws the
scene at 2x and box-downsamples to a 1024x1024 PNG written to
/output/entry.png. Deterministic: no randomness, no clock, no fonts.
"""
import math
import os
import struct
import zlib

SS = 2                 # supersampling factor
W = H = 1024           # final size
RW, RH = W * SS, H * SS

# ---------------------------------------------------------------- canvas
px = bytearray(RW * RH * 3)
clip_circle = None     # (cx, cy, r) in design coords, or None


def C(hexs):
    return (int(hexs[1:3], 16), int(hexs[3:5], 16), int(hexs[5:7], 16))


def _span(y, x0, x1, col, alpha):
    """Fill one scanline span (render pixels)."""
    if x1 < x0 or y < 0 or y >= RH:
        return
    x0 = max(0, x0)
    x1 = min(RW - 1, x1)
    if x1 < x0:
        return
    if clip_circle is not None:
        cx, cy, r = clip_circle
        dy = (y + 0.5) / SS - cy
        if abs(dy) >= r:
            return
        dx = math.sqrt(r * r - dy * dy)
        x0 = max(x0, int(math.ceil((cx - dx) * SS - 0.5)))
        x1 = min(x1, int(math.floor((cx + dx) * SS - 0.5)))
        if x1 < x0:
            return
    base = (y * RW + x0) * 3
    n = x1 - x0 + 1
    if alpha >= 0.999:
        px[base:base + n * 3] = bytes(col) * n
    else:
        a = alpha
        ia = 1.0 - a
        r, g, b = col
        for i in range(base, base + n * 3, 3):
            px[i] = int(px[i] * ia + r * a)
            px[i + 1] = int(px[i + 1] * ia + g * a)
            px[i + 2] = int(px[i + 2] * ia + b * a)


def fill_poly(pts, col, alpha=1.0):
    """Scanline polygon fill. pts in design coords."""
    P = [(x * SS, y * SS) for x, y in pts]
    ys = [p[1] for p in P]
    y0 = max(0, int(math.floor(min(ys))))
    y1 = min(RH - 1, int(math.ceil(max(ys))))
    n = len(P)
    for y in range(y0, y1 + 1):
        yc = y + 0.5
        xs = []
        for i in range(n):
            x1, yy1 = P[i]
            x2, yy2 = P[(i + 1) % n]
            if (yy1 <= yc < yy2) or (yy2 <= yc < yy1):
                xs.append(x1 + (yc - yy1) / (yy2 - yy1) * (x2 - x1))
        xs.sort()
        for i in range(0, len(xs) - 1, 2):
            _span(y, int(math.ceil(xs[i] - 0.5)),
                  int(math.floor(xs[i + 1] - 0.5)), col, alpha)


def ellipse_pts(cx, cy, rx, ry, rot=0.0, a0=0.0, a1=2 * math.pi, seg=72):
    cr, sr = math.cos(rot), math.sin(rot)
    out = []
    for i in range(seg + 1):
        t = a0 + (a1 - a0) * i / seg
        ex, ey = rx * math.cos(t), ry * math.sin(t)
        out.append((cx + ex * cr - ey * sr, cy + ex * sr + ey * cr))
    return out


def ellipse(cx, cy, rx, ry, col, alpha=1.0, rot=0.0):
    fill_poly(ellipse_pts(cx, cy, rx, ry, rot), col, alpha)


def circle(cx, cy, r, col, alpha=1.0):
    ellipse(cx, cy, r, r, col, alpha)


def stroke(pts, width, col, alpha=1.0, closed=False):
    """Thick polyline with round joints/caps, design coords."""
    if closed:
        pts = pts + [pts[0]]
    hw = width / 2.0
    for i in range(len(pts) - 1):
        (x1, y1), (x2, y2) = pts[i], pts[i + 1]
        dx, dy = x2 - x1, y2 - y1
        L = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / L * hw, dx / L * hw
        fill_poly([(x1 + nx, y1 + ny), (x2 + nx, y2 + ny),
                   (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)], col, alpha)
    for (x, y) in pts:
        circle(x, y, hw, col, alpha)


def ellipse_o(cx, cy, rx, ry, col, line, lw=5.0, alpha=1.0, rot=0.0):
    ellipse(cx, cy, rx, ry, col, alpha, rot)
    stroke(ellipse_pts(cx, cy, rx, ry, rot, seg=72), lw, line, 1.0, closed=True)


def bez(p0, p1, p2, p3, n=40):
    out = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        out.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] +
                    3 * u * t * t * p2[0] + t ** 3 * p3[0],
                    u ** 3 * p0[1] + 3 * u * u * t * p1[1] +
                    3 * u * t * t * p2[1] + t ** 3 * p3[1]))
    return out


def catmull(pts, n=24):
    """Smooth curve through pts."""
    P = [pts[0]] + list(pts) + [pts[-1]]
    out = []
    for i in range(len(P) - 3):
        p0, p1, p2, p3 = P[i], P[i + 1], P[i + 2], P[i + 3]
        for j in range(n):
            t = j / n
            t2, t3 = t * t, t * t * t
            out.append(tuple(
                0.5 * ((2 * p1[k]) + (-p0[k] + p2[k]) * t +
                       (2 * p0[k] - 5 * p1[k] + 4 * p2[k] - p3[k]) * t2 +
                       (-p0[k] + 3 * p1[k] - 3 * p2[k] + p3[k]) * t3)
                for k in (0, 1)))
    out.append(pts[-1])
    return out


def rrect(x, y, w, h, r, col, alpha=1.0):
    pts = []
    for cx, cy, a0 in ((x + w - r, y + r, -math.pi / 2), (x + w - r, y + h - r, 0),
                       (x + r, y + h - r, math.pi / 2), (x + r, y + r, math.pi)):
        pts += ellipse_pts(cx, cy, r, r, 0, a0, a0 + math.pi / 2, 12)
    fill_poly(pts, col, alpha)
    return pts


def grad_bg(top, bottom):
    for y in range(RH):
        t = y / (RH - 1)
        col = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        _span(y, 0, RW - 1, col, 1.0)


# ---------------------------------------------------------------- tiny font
FONT = {
    'R': ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    'A': [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    'M': ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    'E': ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    'N': ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
    'Z': ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
    'O': [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    '-': [".....", ".....", ".....", "#####", ".....", ".....", "....."],
    'G': [".####", "#....", "#....", "#.###", "#...#", "#...#", ".###."],
    'Y': ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
    'U': ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    '!': ["..#..", "..#..", "..#..", "..#..", "..#..", ".....", "..#.."],
    ' ': ["....."] * 7,
}


def text(s, cx, cy, scale, col, alpha=1.0):
    w = len(s) * 6 * scale - scale
    x = cx - w / 2
    y = cy - 3.5 * scale
    for ch in s:
        glyph = FONT[ch]
        for row in range(7):
            for cidx in range(5):
                if glyph[row][cidx] == '#':
                    fill_poly([(x + cidx * scale, y + row * scale),
                               (x + (cidx + 1) * scale, y + row * scale),
                               (x + (cidx + 1) * scale, y + (row + 1) * scale),
                               (x + cidx * scale, y + (row + 1) * scale)],
                              col, alpha)
        x += 6 * scale


# ---------------------------------------------------------------- palette
INK = C("#472a1e")        # warm dark brown outline
ORANGE = C("#e8913a")     # corgi coat
ORANGE_D = C("#c96f24")
CREAM = C("#fff4e0")
WHITE = C("#fdfbf6")
PINK = C("#f6a8a0")
SUIT_SH = C("#d8e2ea")
TEAL = C("#1f6f78")
TEAL_D = C("#15525c")
RED = C("#d64533")
YELLOW = C("#f7c948")
NOODLE = C("#f9d976")
NOODLE_D = C("#d99a2b")

# ---------------------------------------------------------------- scene
def draw():
    global clip_circle
    # cabin wall: warm gradient + panel seams + rivets
    grad_bg(C("#f6dcb2"), C("#e0aa72"))
    for x in (128, 896):
        stroke([(x, 0), (x, 1024)], 4, C("#c98d54"), 0.55)
    stroke([(0, 880), (1024, 880)], 4, C("#c98d54"), 0.55)
    for x in range(64, 1024, 128):
        for y in (44, 836):
            circle(x, y, 6, C("#b87c46"), 0.8)
            circle(x - 2, y - 2, 2.5, C("#f2cf9e"), 0.9)
    # soft vignette glow upper left
    ellipse(300, 300, 520, 460, C("#ffe9c4"), 0.35)

    # wall sign
    sign = rrect(56, 64, 300, 84, 20, TEAL)
    stroke(sign, 6, TEAL_D, 1.0, closed=True)
    text("ZERO-G", 206, 92, 5.0, CREAM)
    text("RAMEN", 206, 124, 3.8, YELLOW)
    circle(84, 106, 5, YELLOW)
    circle(328, 106, 5, YELLOW)

    # ---------------- porthole window with Earth
    wx, wy, wr = 688, 372, 306
    circle(wx + 10, wy + 16, wr + 6, C("#b87c46"), 0.45)      # wall shadow
    circle(wx, wy, wr, C("#8fa8b5"))                            # rim metal
    circle(wx, wy, wr - 26, C("#5f7d8c"))
    clip_circle = (wx, wy, wr - 44)
    # space
    for i in range(90):                                          # gradient rows
        t = i / 89
        col = tuple(int(a + (b - a) * t) for a, b in
                    zip(C("#0a1430"), C("#1d3a66")))
        y = wy - (wr - 44) + i * (2 * (wr - 44)) / 90
        fill_poly([(wx - wr, y), (wx + wr, y),
                   (wx + wr, y + 8), (wx - wr, y + 8)], col)
    # stars (fixed pseudo-random layout)
    seed = 1234567
    for _ in range(150):
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        sx = wx - 260 + (seed % 520)
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        sy = wy - 260 + (seed % 430)
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        sr = 1.6 + (seed % 30) / 12.0
        circle(sx, sy, sr, WHITE, 0.55 + (seed % 45) / 100.0)
    for sx, sy in ((560, 190), (830, 150), (905, 300), (620, 300)):
        stroke([(sx - 13, sy), (sx + 13, sy)], 3.5, WHITE, 0.9)
        stroke([(sx, sy - 13), (sx, sy + 13)], 3.5, WHITE, 0.9)
        circle(sx, sy, 4, WHITE)
    # little moon
    circle(858, 224, 26, C("#e8e4d2"))
    circle(850, 217, 6, C("#cfc9ae"))
    circle(868, 235, 5, C("#cfc9ae"))
    circle(870, 212, 4, C("#cfc9ae"))
    # Earth: big blue limb rising from lower right of the window
    ex, ey, er = 820, 700, 400
    circle(ex, ey, er + 14, C("#7fd4f2"), 0.55)                 # atmosphere
    circle(ex, ey, er, C("#2b7fd4"))
    circle(ex - 60, ey - 70, er - 40, C("#3d97e8"), 0.55)       # lit side
    # continents (blobby polygons on the visible limb)
    for pts in (
        [(716, 428), (796, 392), (872, 420), (886, 486), (812, 528),
         (736, 512), (700, 472)],
        [(812, 556), (900, 536), (952, 592), (924, 668), (836, 664),
         (792, 612)],
        [(636, 548), (700, 532), (732, 588), (678, 632), (630, 600)],
    ):
        fill_poly(catmull(pts + [pts[0]], 10), C("#4caf6d"))
        stroke(catmull(pts + [pts[0]], 10), 5, C("#2f7d49"), 0.8, closed=True)
        fill_poly(catmull([(x + 10, y + 12) for x, y in pts] +
                          [(pts[0][0] + 10, pts[0][1] + 12)], 10),
                  C("#69c784"), 0.55)
    # cloud blobs drifting over the limb
    ellipse(906, 398, 30, 20, C("#4caf6d"))                     # island
    ellipse(664, 452, 24, 16, C("#4caf6d"))
    for cx, cy, rx, ry in ((800, 452, 66, 15), (872, 528, 56, 14),
                           (742, 566, 50, 13), (908, 448, 42, 12),
                           (690, 486, 40, 11)):
        ellipse(cx, cy, rx, ry, WHITE, 0.82)
        ellipse(cx - rx * 0.4, cy - ry * 0.7, rx * 0.45, ry * 0.9, WHITE, 0.82)
    # atmosphere rim light along the limb
    stroke(ellipse_pts(ex, ey, er - 4, er - 4, 0, math.pi * 1.12,
                       math.pi * 1.88, 60), 11, C("#aee9ff"), 0.85)
    # terminator shade lower right
    circle(ex + 210, ey + 190, er - 80, C("#144a86"), 0.28)
    clip_circle = None
    # rim bolts + glass sheen
    for i in range(12):
        a = i * math.pi / 6 + 0.26
        bx, by = wx + (wr - 13) * math.cos(a), wy + (wr - 13) * math.sin(a)
        circle(bx, by, 9, C("#d7e5ec"))
        circle(bx, by, 9, C("#5f7d8c"), 0.0)
        stroke([(bx - 5, by), (bx + 5, by)], 3, C("#5f7d8c"))
    stroke(ellipse_pts(wx, wy, wr - 44, wr - 44, 0, math.pi * 1.05,
                       math.pi * 1.45, 30), 16, WHITE, 0.35)
    stroke(ellipse_pts(wx, wy, wr - 70, wr - 70, 0, math.pi * 1.12,
                       math.pi * 1.38, 30), 8, WHITE, 0.30)

    # ---------------- tether cord from wall to backpack
    tether = catmull([(96, 560), (150, 640), (110, 720), (185, 770),
                      (235, 720)])
    stroke(tether, 13, INK)
    stroke(tether, 8, C("#e8b13c"))
    ellipse_o(92, 552, 26, 34, C("#8fa8b5"), INK, 5)
    circle(92, 552, 10, RED)

    # soft shadow blob behind corgi
    ellipse(420, 700, 300, 270, C("#c98d54"), 0.35)

    # ---------------- backpack (behind body, left)
    bp = rrect(168, 520, 150, 230, 42, C("#cfdde6"))
    stroke(bp, 6, INK, 1.0, closed=True)
    rrect(190, 552, 106, 66, 16, TEAL)
    circle(216, 585, 13, RED)
    circle(252, 585, 13, YELLOW)
    circle(288, 585, 13, C("#4caf6d"))
    stroke([(243, 520), (243, 452)], 7, INK)                    # antenna
    circle(243, 444, 13, RED)
    circle(239, 440, 4, WHITE, 0.9)
    for i in range(3):
        stroke([(196, 660 + i * 26), (292, 660 + i * 26)], 7, C("#9db4c2"))

    # ---------------- legs (short, kicking) behind body bottom
    # left leg kicked out
    stroke(catmull([(330, 800), (268, 856), (216, 884)]), 74, INK)
    stroke(catmull([(330, 800), (268, 856), (216, 884)]), 62, WHITE)
    ellipse_o(196, 892, 52, 40, ORANGE, INK, 6, rot=0.45)       # boot
    ellipse(178, 906, 26, 17, C("#b34a2e"), 1.0, 0.45)          # sole
    # right leg bent down
    stroke(catmull([(478, 812), (512, 884), (488, 946)]), 74, INK)
    stroke(catmull([(478, 812), (512, 884), (488, 946)]), 62, WHITE)
    ellipse_o(484, 962, 54, 38, ORANGE, INK, 6, rot=-0.15)
    ellipse(480, 978, 30, 15, C("#b34a2e"), 1.0, -0.15)
    # motion arcs by feet
    for cx, cy, r in ((150, 830, 52), (150, 830, 82), (560, 930, 48)):
        stroke(ellipse_pts(cx, cy, r, r * 0.8, 0, math.pi * 0.7,
                           math.pi * 1.25, 24), 6, TEAL_D, 0.65)

    # ---------------- body suit (chubby loaf)
    ellipse_o(408, 688, 196, 168, WHITE, INK, 7, rot=-0.10)
    ellipse(408, 730, 150, 118, SUIT_SH, 0.55, -0.10)           # belly shade
    ellipse(392, 676, 128, 112, CREAM, 1.0, -0.10)              # belly patch
    # chest control pack
    pack = rrect(330, 596, 150, 96, 22, TEAL)
    stroke(pack, 6, INK, 1.0, closed=True)
    rrect(348, 614, 68, 34, 9, C("#bfe8ef"))
    stroke(catmull([(354, 638), (370, 624), (386, 640), (410, 626)]), 5,
           TEAL_D)
    circle(442, 626, 12, RED)
    circle(442, 660, 12, YELLOW)
    circle(404, 668, 10, C("#4caf6d"))
    circle(366, 668, 10, C("#7fd4f2"))
    # belt + buckle
    stroke(catmull([(252, 764), (408, 806), (562, 752)]), 30, INK)
    stroke(catmull([(252, 764), (408, 806), (562, 752)]), 21, ORANGE_D)
    rrect(380, 772, 58, 40, 10, YELLOW)
    stroke(rrect(380, 772, 58, 40, 10, YELLOW), 5, INK, 1.0, closed=True)
    # paw patch on shoulder
    circle(284, 714, 29, RED)
    stroke(ellipse_pts(284, 714, 29, 29, seg=40), 5, INK, 1.0, closed=True)
    ellipse(284, 722, 13, 10, CREAM)
    for dx, dy in ((-15, 704), (-5, 698), (6, 698), (15, 705)):
        ellipse(284 + dx, dy, 5.5, 7.5, CREAM)

    # ---------------- left arm waving (floating up)
    stroke(catmull([(262, 640), (186, 586), (150, 500)]), 70, INK)
    stroke(catmull([(262, 640), (186, 586), (150, 500)]), 58, WHITE)
    ellipse_o(146, 478, 44, 40, ORANGE, INK, 6, rot=0.4)        # glove paw
    ellipse(138, 486, 20, 15, CREAM, 1.0, 0.4)
    for dx, dy in ((-24, 452), (-4, 444), (16, 450)):
        stroke([(146 + dx * 0.5, 462), (146 + dx, dy)], 13, INK)
        stroke([(146 + dx * 0.5, 462), (146 + dx, dy)], 8, ORANGE)
    # wave motion arcs
    for r in (66, 96):
        stroke(ellipse_pts(146, 478, r, r, 0, math.pi * 1.08,
                           math.pi * 1.5, 24), 6, TEAL_D, 0.6)

    # ---------------- head (inside helmet)
    hx, hy = 428, 402
    # ears: tall corgi triangles, one pressed to the glass
    ear_l = catmull([(322, 330), (300, 196), (330, 158), (386, 252),
                     (398, 330)])
    fill_poly(ear_l, ORANGE)
    stroke(ear_l, 7, INK, 1.0, closed=True)
    fill_poly(catmull([(332, 308), (322, 216), (340, 196), (372, 262),
                       (378, 312)]), PINK)
    ear_r = catmull([(470, 322), (512, 196), (556, 178), (566, 300),
                     (532, 352)])
    fill_poly(ear_r, ORANGE)
    stroke(ear_r, 7, INK, 1.0, closed=True)
    fill_poly(catmull([(494, 306), (522, 220), (544, 212), (546, 296),
                       (522, 330)]), PINK)
    # skull
    ellipse_o(hx, hy, 162, 148, ORANGE, INK, 7)
    # white blaze + muzzle/cheeks
    fill_poly(catmull([(408, 268), (448, 268), (462, 380), (452, 500),
                       (404, 500), (394, 380)]), CREAM)
    ellipse(hx + 6, hy + 74, 128, 84, CREAM)
    ellipse(hx - 96, hy + 52, 52, 62, ORANGE)                   # cheek patches
    ellipse(hx + 104, hy + 46, 50, 60, ORANGE)
    ellipse(hx + 6, hy + 82, 104, 68, CREAM)
    # cheek fluff tufts
    for sx, sgn in ((hx - 150, -1), (hx + 152, 1)):
        fill_poly([(sx, hy + 30), (sx + sgn * 34, hy + 58), (sx, hy + 66),
                   (sx + sgn * 26, hy + 92), (sx - sgn * 6, hy + 96)],
                  ORANGE)
    # blush
    ellipse(hx - 104, hy + 78, 30, 17, PINK, 0.75, 0.2)
    ellipse(hx + 116, hy + 72, 28, 16, PINK, 0.75, -0.2)
    # eyes: big, shiny, glancing right at the noodles
    for exx in (hx - 62, hx + 66):
        ellipse_o(exx, hy - 6, 27, 34, C("#33231b"), INK, 4)
        circle(exx + 9, hy - 20, 10, WHITE)
        circle(exx - 7, hy + 10, 5, WHITE, 0.9)
    # raised happy brows
    stroke(catmull([(hx - 94, hy - 62), (hx - 62, hy - 78),
                    (hx - 30, hy - 64)]), 9, INK)
    stroke(catmull([(hx + 34, hy - 66), (hx + 68, hy - 82),
                    (hx + 100, hy - 66)]), 9, INK)
    # nose + slurping mouth (right of muzzle)
    ellipse_o(hx + 34, hy + 58, 30, 22, C("#33231b"), INK, 4)
    ellipse(hx + 24, hy + 50, 10, 6, WHITE, 0.85, -0.4)
    stroke(catmull([(hx + 34, hy + 78), (hx + 40, hy + 92),
                    (hx + 62, hy + 96)]), 6, INK)
    # open O mouth around the noodle
    ellipse_o(hx + 92, hy + 100, 24, 20, C("#7a2e22"), INK, 5)
    ellipse(hx + 92, hy + 110, 14, 8, PINK)                     # tongue
    # happy fang
    fill_poly([(hx + 74, hy + 88), (hx + 86, hy + 88), (hx + 80, hy + 104)],
              WHITE)

    # ---------------- helmet bubble over head
    gx, gy, gr = 428, 392, 224
    circle(gx, gy, gr, C("#bfe8ef"), 0.16)                      # glass tint
    # collar ring where helmet meets suit
    stroke(ellipse_pts(gx, gy + 178, 150, 44, 0, math.pi * 0.08,
                       math.pi * 0.92, 40), 26, INK)
    stroke(ellipse_pts(gx, gy + 178, 150, 44, 0, math.pi * 0.08,
                       math.pi * 0.92, 40), 17, C("#8fa8b5"))
    # rim
    stroke(ellipse_pts(gx, gy, gr, gr, seg=90), 15, INK, 1.0, closed=True)
    stroke(ellipse_pts(gx, gy, gr, gr, seg=90), 8, C("#d7e5ec"), 1.0,
           closed=True)
    # glass highlights
    stroke(ellipse_pts(gx, gy, gr - 34, gr - 34, 0, math.pi * 1.02,
                       math.pi * 1.42, 36), 20, WHITE, 0.55)
    stroke(ellipse_pts(gx, gy, gr - 66, gr - 66, 0, math.pi * 1.10,
                       math.pi * 1.34, 36), 9, WHITE, 0.45)
    stroke(ellipse_pts(gx, gy, gr - 30, gr - 30, 0, math.pi * 0.12,
                       math.pi * 0.34, 30), 10, WHITE, 0.30)

    # ---------------- ramen cup (floating, tilted) + chopsticks arm
    # right arm reaching to chopsticks
    stroke(catmull([(556, 648), (620, 622), (658, 572)]), 70, INK)
    stroke(catmull([(556, 648), (620, 622), (658, 572)]), 58, WHITE)
    # cup body: trapezoid, tilted, drawn as polygon
    cup_cx, cup_cy = 782, 642
    tilt = 0.17
    ct, st = math.cos(tilt), math.sin(tilt)

    def cup_pt(dx, dy):
        return (cup_cx + dx * ct - dy * st, cup_cy + dx * st + dy * ct)

    cup = [cup_pt(-104, -86), cup_pt(104, -86), cup_pt(76, 104),
           cup_pt(-76, 104)]
    fill_poly(cup, RED)
    stroke(cup, 7, INK, 1.0, closed=True)
    # cream label band
    band = [cup_pt(-96, -16), cup_pt(96, -16), cup_pt(88, 58),
            cup_pt(-88, 58)]
    fill_poly(band, CREAM)
    stroke([band[0], band[1]], 5, INK)
    stroke([band[3], band[2]], 5, INK)
    # label text follows tilt by drawing rotated pixel blocks manually:
    # (approximate: draw flat, cup tilt is mild)
    text("RAMEN", cup_cx + 2, cup_cy + 24, 5.2, RED)
    # paw logo above label
    px_, py_ = cup_pt(0, -52)
    ellipse(px_, py_, 17, 13, CREAM)
    for dx, dy in ((-20, -66), (-7, -72), (7, -72), (20, -66)):
        q = cup_pt(dx, dy)
        ellipse(q[0], q[1], 6.5, 8.5, CREAM)
    # cup rim + broth surface
    rim = ellipse_pts(cup_cx, cup_cy - 88, 108, 30, tilt, seg=60)
    fill_poly(rim, C("#f2a03d"))
    stroke(rim, 7, INK, 1.0, closed=True)
    broth = ellipse_pts(cup_cx, cup_cy - 90, 92, 23, tilt, seg=60)
    fill_poly(broth, C("#e07b2a"))
    # noodle mound heaped on top
    for dx, dy, r in ((-52, -104, 34), (0, -118, 40), (52, -104, 34),
                      (-24, -128, 30), (28, -130, 30)):
        q = cup_pt(dx, dy)
        circle(q[0], q[1], r, NOODLE)
    for dx, dy, r in ((-52, -104, 34), (0, -118, 40), (52, -104, 34)):
        q = cup_pt(dx, dy)
        stroke(ellipse_pts(q[0], q[1], r * 0.62, r * 0.4, 0.4, 0,
                           math.pi * 1.5, 24), 6, NOODLE_D)
        stroke(ellipse_pts(q[0] + 6, q[1] - 4, r * 0.4, r * 0.26, -0.5,
                           math.pi * 0.2, math.pi * 1.7, 24), 5, NOODLE_D)

    # chopsticks: long diagonal pair, butt ends high right, tips in bundle
    paw = (668, 560)
    stroke([(806, 404), (660, 542)], 16, INK)
    stroke([(806, 404), (660, 542)], 10, C("#8a4b21"))
    stroke([(842, 440), (696, 550)], 16, INK)
    stroke([(842, 440), (696, 550)], 10, C("#a05a2c"))
    # paw gripping sticks
    ellipse_o(paw[0], paw[1], 46, 42, ORANGE, INK, 6, rot=-0.4)
    ellipse(paw[0] + 8, paw[1] + 10, 22, 16, CREAM, 1.0, -0.4)
    for dx, dy in ((30, -34), (48, -18)):
        stroke([(paw[0] + dx * 0.4, paw[1] + dy * 0.4),
                (paw[0] + dx, paw[1] + dy)], 14, INK)
        stroke([(paw[0] + dx * 0.4, paw[1] + dy * 0.4),
                (paw[0] + dx, paw[1] + dy)], 9, ORANGE)

    # lifted noodle bundle between chopstick tips, strands dangling to cup
    for i, xoff in enumerate((-16, -6, 4, 14, 24)):
        top = (726 + xoff, 486 + abs(xoff) * 0.3)
        pts = catmull([top, (top[0] - 24 + i * 8, 538),
                       (top[0] + 26 - i * 6, 590),
                       (cup_cx - 40 + i * 22, cup_cy - 108)])
        stroke(pts, 11, NOODLE_D)
        stroke(pts, 7, NOODLE)
    ellipse_o(728, 484, 34, 20, NOODLE, NOODLE_D, 5, rot=0.15)

    # THE slurp strand: cup -> loops in zero-g -> snack port -> mouth
    slurp = catmull([(772, 524), (706, 414), (752, 328), (664, 306),
                     (602, 376), (622, 462), (600, 512), (548, 506),
                     (524, 502)])
    stroke(slurp, 16, NOODLE_D)
    stroke(slurp, 11, NOODLE)
    stroke(slurp, 4, C("#fff0bd"))
    # second thinner strand trailing just inside the loop
    slurp2 = catmull([(752, 536), (690, 440), (722, 362), (658, 342),
                      (616, 402), (632, 478), (598, 524), (552, 522),
                      (528, 514)])
    stroke(slurp2, 9, NOODLE_D)
    stroke(slurp2, 6, NOODLE)

    # snack port on helmet where noodles thread through (open flap)
    port = (622, 500)
    circle(port[0], port[1], 30, C("#5f7d8c"))
    stroke(ellipse_pts(port[0], port[1], 30, 30, seg=48), 6, INK, 1.0,
           closed=True)
    circle(port[0], port[1], 19, C("#274b57"))
    # redraw strand segment over the port hole so it reads as threading in
    seg = catmull([(652, 512), (622, 506), (588, 504), (548, 506),
                   (524, 502)])
    stroke(seg, 13, NOODLE_D)
    stroke(seg, 8, NOODLE)

    # ---------------- floating toppings & droplets (zero-g comedy)
    # narutomaki swirl
    ellipse_o(924, 664, 33, 33, WHITE, INK, 5)
    stroke(catmull([(924, 664), (940, 652), (942, 670), (926, 680),
                    (912, 668), (920, 656)]), 7, PINK)
    # halved egg
    ellipse_o(884, 812, 44, 54, WHITE, INK, 5, rot=0.5)
    ellipse(888, 806, 24, 28, YELLOW, 1.0, 0.5)
    ellipse(880, 794, 8, 10, C("#ffe9a8"), 1.0, 0.5)
    # green onion rings
    for cx, cy, r in ((640, 806, 14), (934, 470, 13)):
        stroke(ellipse_pts(cx, cy, r, r, seg=36), 8, C("#4caf6d"), 1.0,
               closed=True)
        stroke(ellipse_pts(cx, cy, r, r, seg=36), 3, C("#2f7d49"), 1.0,
               closed=True)
    # broth droplets with highlights
    for cx, cy, r in ((648, 716, 10), (902, 596, 12), (856, 330, 10)):
        circle(cx, cy, r, C("#e07b2a"))
        circle(cx - r * 0.35, cy - r * 0.35, r * 0.32, C("#ffd9a0"))
    # seasoning packet drifting
    pkt = [(150, 300), (222, 278), (240, 344), (168, 366)]
    fill_poly(pkt, C("#4caf6d"))
    stroke(pkt, 5, INK, 1.0, closed=True)
    stroke([(162, 322), (232, 300)], 6, CREAM)
    stroke([(168, 342), (238, 320)], 6, YELLOW)
    # stray noodle curl near tail
    curl = catmull([(640, 880), (700, 852), (736, 896), (696, 928),
                    (664, 902)])
    stroke(curl, 11, NOODLE_D)
    stroke(curl, 7, NOODLE)
    # sparkles of delight around head
    for sx, sy, s in ((196, 250, 18), (668, 176, 15), (252, 420, 13)):
        fill_poly([(sx, sy - s), (sx + s * 0.28, sy - s * 0.28),
                   (sx + s, sy), (sx + s * 0.28, sy + s * 0.28),
                   (sx, sy + s), (sx - s * 0.28, sy + s * 0.28),
                   (sx - s, sy), (sx - s * 0.28, sy - s * 0.28)], YELLOW)
    # "YUM!" speech bubble top-left of helmet
    bub = ellipse_pts(232, 196, 86, 52, -0.12, seg=56)
    fill_poly(bub, WHITE)
    stroke(bub, 6, INK, 1.0, closed=True)
    fill_poly([(292, 228), (332, 262), (272, 240)], WHITE)
    stroke([(292, 228), (332, 262)], 6, INK)
    stroke([(332, 262), (272, 240)], 6, INK)
    text("YUM!", 232, 196, 6.4, RED)


# ---------------------------------------------------------------- output
def downsample():
    out = bytearray(W * H * 3)
    for y in range(H):
        r0 = (2 * y) * RW * 3
        r1 = (2 * y + 1) * RW * 3
        ob = y * W * 3
        for x in range(W):
            i0 = r0 + 6 * x
            i1 = r1 + 6 * x
            o = ob + 3 * x
            out[o] = (px[i0] + px[i0 + 3] + px[i1] + px[i1 + 3]) >> 2
            out[o + 1] = (px[i0 + 1] + px[i0 + 4] + px[i1 + 1] +
                          px[i1 + 4]) >> 2
            out[o + 2] = (px[i0 + 2] + px[i0 + 5] + px[i1 + 2] +
                          px[i1 + 5]) >> 2
    return out


def png_bytes(rgb):
    raw = bytearray()
    stride = W * 3
    for y in range(H):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 9)) +
            chunk(b"IEND", b""))


def main():
    draw()
    data = png_bytes(downsample())
    out = "/output/entry.png"
    try:
        os.makedirs("/output", exist_ok=True)
    except OSError:
        out = "entry.png"
    with open(out, "wb") as f:
        f.write(data)


if __name__ == "__main__":
    main()
