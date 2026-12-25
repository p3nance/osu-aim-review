"""Cairo drawing primitives for the two-panel English review."""

import math

import cairocffi as ca
import numpy as np


def rgb(h):
    return tuple(int(h[n : n + 2], 16) / 255 for n in (0, 2, 4))


ink = rgb("090d15")
panel = rgb("121b28")
hi = rgb("1c2b39")
grid = rgb("2c3d50")
txt = rgb("f8fbff")
soft = rgb("afc0d6")
dim = rgb("8b9db3")
gold = rgb("ffcc55")
mint = rgb("46ebcc")
violet = rgb("b4a0ff")
coral = rgb("ff8276")
black = rgb("050911")


def canvas():
    v = np.zeros((1080, 1920, 4), np.uint8)
    c = ctx(v)
    rect(c, 0, 0, 1920, 1080, ink)
    return v, c


def ctx(v):
    c = ca.Context(ca.ImageSurface.create_for_data(v, ca.FORMAT_RGB24, v.shape[1], v.shape[0]))
    c.set_line_join(ca.LINE_JOIN_ROUND)
    c.set_line_cap(ca.LINE_CAP_ROUND)
    return c


def rect(c, x, y, w, h, col, op=1, r=0):
    if r and w >= 2 * r:
        c.new_sub_path()
        for j, (a, b) in enumerate(
            [
                (x + w - r, y + r),
                (x + w - r, y + h - r),
                (x + r, y + h - r),
                (x + r, y + r),
            ]
        ):
            c.arc(a, b, r, (j - 1) * math.pi / 2, j * math.pi / 2)
        c.close_path()
    else:
        c.rectangle(x, y, w, h)
    c.set_source_rgba(*col, op)
    c.fill()


def line(c, p, q, col=txt, w=1, op=1):
    c.move_to(*p)
    c.line_to(*q)
    c.set_source_rgba(*col, op)
    c.set_line_width(w)
    c.stroke()


def disk(c, p, r, col, stroke=0, op=1):
    c.new_sub_path()
    c.arc(*p, r, 0, math.tau)
    c.set_source_rgba(*col, op)
    if stroke:
        c.set_line_width(stroke)
        c.stroke()
    else:
        c.fill()


def label(c, x, y, s, sz=22, col=txt, b=True, mono=False, align=0, lim=0, op=1):
    c.select_font_face(
        "Noto Sans Mono" if mono else "Open Sans",
        ca.FONT_SLANT_NORMAL,
        ca.FONT_WEIGHT_BOLD if b else ca.FONT_WEIGHT_NORMAL,
    )
    c.set_font_size(sz)
    if align or lim:
        width = c.text_extents(s)[4]
        if lim and width > lim:
            c.set_font_size(sz * lim / width)
            width = c.text_extents(s)[4]
        x -= width * align
    c.move_to(round(x), round(y))
    c.set_source_rgba(*col, op)
    c.show_text(s)


def path(c, v, col, w, op=1):
    c.move_to(*v[0])
    for p in v[1:]:
        c.line_to(*p)
    c.set_source_rgba(*col, op)
    c.set_line_width(w)
    c.stroke()


def trace(c, w, g, m=1):
    path(c, w, black, 11 * m, 0.89)
    path(c, w, gold, 7 * m)
    path(c, g, black, 5 * m, 0.9)
    path(c, g, mint, 2.8 * m)
    disk(c, w[0], 6 * m, black)
    disk(c, w[0], 3.4 * m, txt)
    line(c, w[-1], g[-1], black, 6 * m)
    line(c, w[-1], g[-1], coral, 3.8 * m)
    disk(c, g[-1], 10.7 * m, black, 6.5 * m)
    disk(c, g[-1], 10.7 * m, mint, 3.4 * m)
    disk(c, w[-1], 6.6 * m, black)
    disk(c, w[-1], 4.3 * m, gold)


def dec(x, n=1):
    return f"{x:.{n}f}"


def pct(x):
    return dec(x) + "%" if x > 0.01 else "0%"


def clock(s):
    u = round(abs(s) * 1000)
    return ("-" if s < 0 else "") + f"{u // 60000:02}:{u // 1000 % 60:02}.{u % 1000:03}"


def clip(x):
    return min(1.0, max(0.0, x))


def ease(x):
    x = clip(x)
    return x * x * (3 - 2 * x)


def animbar(c, x, y, w, h, r, col):
    rect(c, x, y, w, h, grid, 1, h / 2)
    if r > 0:
        rect(c, x, y, max(3, w * r), h, col, 1, h / 2)
    else:
        disk(c, (x + 2, y + h / 2), h / 2 - 1, soft, 2)
