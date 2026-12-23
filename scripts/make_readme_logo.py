"""
Write the animated "GREAT DOCS" wordmark that tops the README

The wordmark starts as the two-letter GD mark (`docs/assets/logo.svg`), then the G and
the D slide apart and the rest of each word unfolds from behind them. The new letters
are drawn in the mark's own construction: the same cap height, bar heights, stem
width and corner radii, so the expanded logo reads as one family with the mark.

The animation is plain CSS inside the SVG, so it plays on GitHub and PyPI (which show
README images through `<img>`). Viewers who prefer reduced motion get the finished
wordmark straight away.

Usage:

    python scripts/make_readme_logo.py [DEST_DIR]

DEST_DIR defaults to `assets/readme`; the script writes `logo.light.svg` and
`logo.dark.svg` there.
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

# Colors of `docs/assets/logo.svg` and `docs/assets/logo-dark.svg`
COLORS = {"light": "#318BFC", "dark": "#C0DCFF"}

# Vertical bands taken from the G of the mark: top bar, middle bar and bottom bar
Y0, Y1 = 18.0, 74.75
Y2, Y3 = 98.6113612, 153.133721
Y4, Y5 = 179.25, 233.0

STEM = 56.0  # vertical stroke width
R_OUT = 82.0  # outer corner radius
R_IN = 32.0  # inner (counter) corner radius
GAP = 17.0  # space between letters, as between the G and the D of the mark
WORD_GAP = 74.0  # space between GREAT and DOCS
MARK_WIDTH = 272.5  # width of the G and the D of the mark
PAD = 15.5  # side margin, as in the mark
# Widths of the new letters: the O matches the D, and the open E and S are a little
# narrower so the word has an even rhythm
WIDTHS = {"R": 250.0, "E": 224.0, "A": 250.0, "T": 244.0, "O": MARK_WIDTH, "C": 250.0, "S": 240.0}
LEG_END = 18.0  # height of the R's leg where it stands upright at the bottom right

# The G and the D of the mark, shifted so each starts at x = 0
G_PATH = (
    "M92.186047,74.75 L91.656868,74.7542871 C74.4021198,75.0340465 60.4672209,88.9706776 "
    "60.1902484,106.226103 L60.1860465,106.75 L60.1860465,147.75 L60.1903336,148.279179 "
    "C60.470093,165.533927 74.4067241,179.468826 91.66215,179.745798 L92.186047,179.75 "
    "L215.313953,179.75 L215.313953,153.133721 L126,153.133721 L126,98.6113612 "
    "L272.5,98.6113612 L272.5,233 L82,233 C36.7126505,233 0,196.287349 0,151 L0,100 "
    "C0,54.7126505 36.7126505,18 82,18 L272.5,18 L272.5,74.75 L92.186047,74.75 Z"
)
D_PATH = (
    "M190.5,18 C235.787349,18 272.5,54.7126505 272.5,100 L272.5,151 "
    "C272.5,196.287349 235.787349,233 190.5,233 L0,233 L0,18 L190.5,18 Z "
    "M179.127907,71.75 L56,71.75 L56,179.25 L179.127907,179.25 "
    "C196.801019,179.25 211.127907,164.923112 211.127907,147.25 L211.127907,103.75 "
    "C211.127907,86.076888 196.801019,71.75 179.127907,71.75 Z"
)

# Pieces overlap their neighbors by this much so no hairline seams show where they meet
OVERLAP = 0.5


def _n(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def rect(x0: float, y0: float, x1: float, y1: float) -> str:
    return f"M{_n(x0)},{_n(y0)}H{_n(x1)}V{_n(y1)}H{_n(x0)}Z"


def corner(x: float, y: float, where: str, bar: float) -> str:
    """A rounded corner piece whose outer corner sits at (x, y).

    `where` is one of "tl", "tr", "bl", "br"; `bar` is the thickness of the horizontal
    bar the corner joins (the vertical stem is always `STEM` wide). The piece spans
    `R_OUT` along both edges, with a convex outer arc and a concave inner arc.
    """
    sx = 1 if where[1] == "l" else -1
    sy = 1 if where[0] == "t" else -1

    def p(dx: float, dy: float) -> str:
        return f"{_n(x + sx * dx)},{_n(y + sy * dy)}"

    r_out = _n(R_OUT)
    r_in = _n(R_IN)
    if sx * sy > 0:
        return (
            f"M{p(0, R_OUT)}A{r_out},{r_out} 0 0 1 {p(R_OUT, 0)}"
            f"L{p(R_OUT, bar)}L{p(STEM + R_IN, bar)}"
            f"A{r_in},{r_in} 0 0 0 {p(STEM, bar + R_IN)}"
            f"L{p(STEM, R_OUT)}Z"
        )
    # A mirrored piece would wind the other way, so trace it backwards to keep every
    # piece clockwise; that lets one nonzero-filled path hold a whole letter
    return (
        f"M{p(STEM, R_OUT)}L{p(STEM, bar + R_IN)}"
        f"A{r_in},{r_in} 0 0 0 {p(STEM + R_IN, bar)}"
        f"L{p(R_OUT, bar)}L{p(R_OUT, 0)}"
        f"A{r_out},{r_out} 0 0 1 {p(0, R_OUT)}Z"
    )


def r_glyph(w: float) -> str:
    """The R as one path: a rounded bowl with a diagonal leg.

    The bowl's lower corner takes the largest radius that fits under the upper one. The
    leg leaves the bowl where that corner's arc begins and runs down to the right,
    `STEM` thick (measured square to the stroke), until it meets the right edge and
    stands upright for the last `LEG_END`. The counter is traced the other way round,
    so it cuts out of the bowl.
    """
    r_low = Y3 - Y0 - R_OUT
    leg_top = w - r_low
    rise = Y5 - Y3
    run = r_low / (rise - LEG_END)  # horizontal travel of the leg per unit of height
    leg_left = leg_top - STEM * math.hypot(1, run)
    foot = leg_left + run * rise
    outer = (
        f"M0,{_n(Y0)}H{_n(w - R_OUT)}"
        f"A{_n(R_OUT)},{_n(R_OUT)} 0 0 1 {_n(w)},{_n(Y0 + R_OUT)}"
        f"A{_n(r_low)},{_n(r_low)} 0 0 1 {_n(leg_top)},{_n(Y3)}"
        f"L{_n(w)},{_n(Y5 - LEG_END)}V{_n(Y5)}H{_n(foot)}L{_n(leg_left)},{_n(Y3)}"
        f"H{_n(STEM)}V{_n(Y5)}H0Z"
    )
    # The counter is shorter than the inner radius, so its rounded corner is cut off
    # by the bar under it, just as in the counters of the A and the E
    cx = w - STEM - R_IN
    cut = cx + math.sqrt(R_IN**2 - (Y1 + R_IN - Y2) ** 2)
    counter = (
        f"M{_n(STEM)},{_n(Y1)}V{_n(Y2)}H{_n(cut)}A{_n(R_IN)},{_n(R_IN)} 0 0 0 {_n(cx)},{_n(Y1)}Z"
    )
    return outer + counter


def glyph_paths(letter: str, w: float) -> list[str]:
    """The pieces of one letter, in a box from x = 0 to `w` and y = Y0 to Y5."""
    top = Y1 - Y0
    bottom = Y5 - Y4
    o = OVERLAP
    left_stem = rect(0, Y0 + R_OUT - o, STEM, Y5 - R_OUT + o)
    right_stem = rect(w - STEM, Y0 + R_OUT - o, w, Y5 - R_OUT + o)

    if letter == "R":
        return [r_glyph(w)]
    if letter == "E":
        return [
            corner(0, Y0, "tl", top),
            corner(0, Y5, "bl", bottom),
            left_stem,
            rect(R_OUT - o, Y0, w, Y1),
            rect(STEM - o, Y2, w - 18, Y3),
            rect(R_OUT - o, Y4, w, Y5),
        ]
    if letter == "A":
        return [
            corner(0, Y0, "tl", top),
            corner(w, Y0, "tr", top),
            rect(0, Y0 + R_OUT - o, STEM, Y5),
            rect(w - STEM, Y0 + R_OUT - o, w, Y5),
            rect(R_OUT - o, Y0, w - R_OUT + o, Y1),
            rect(STEM - o, Y2, w - STEM + o, Y3),
        ]
    if letter == "T":
        mid = w / 2
        return [
            rect(0, Y0, w, Y1),
            rect(mid - STEM / 2, Y1 - o, mid + STEM / 2, Y5),
        ]
    if letter == "O":
        return [
            corner(0, Y0, "tl", top),
            corner(w, Y0, "tr", top),
            corner(0, Y5, "bl", bottom),
            corner(w, Y5, "br", bottom),
            left_stem,
            right_stem,
            rect(R_OUT - o, Y0, w - R_OUT + o, Y1),
            rect(R_OUT - o, Y4, w - R_OUT + o, Y5),
        ]
    if letter == "C":
        return [
            corner(0, Y0, "tl", top),
            corner(0, Y5, "bl", bottom),
            left_stem,
            rect(R_OUT - o, Y0, w, Y1),
            rect(R_OUT - o, Y4, w, Y5),
        ]
    if letter == "S":
        return [
            corner(0, Y0, "tl", top),
            rect(R_OUT - o, Y0, w, Y1),
            rect(0, Y0 + R_OUT - o, STEM, Y3),
            rect(0, Y2, w, Y3),
            rect(w - STEM, Y2, w, Y5 - R_OUT + o),
            corner(w, Y5, "br", bottom),
            rect(0, Y4, w - R_OUT + o, Y5),
        ]
    raise ValueError(f"no glyph for {letter!r}")


def layout() -> tuple[list[tuple[str, float, float]], float]:
    """Final x and width of every letter, and the total width of the wordmark."""
    placed = []
    x = PAD
    for word_i, word in enumerate(("GREAT", "DOCS")):
        if word_i:
            x += WORD_GAP - GAP
        for letter in word:
            w = MARK_WIDTH if letter in "GD" else WIDTHS[letter]
            placed.append((letter, x, w))
            x += w + GAP
    total = x - GAP + PAD
    return placed, total


def build_svg(color: str) -> str:
    placed, total = layout()
    height = 249
    pos = {letter: (x, w) for letter, x, w in placed}
    x_g = pos["G"][0]
    x_d = pos["D"][0]
    x_s, w_s = pos["S"]

    # At the start the D sits right beside the G, as in the mark. REAT rides along
    # with the D, so it begins tucked under the G and unrolls from behind it; OCS
    # rides on top of the D's motion and unrolls from behind the D in the same way.
    # A clip at the right edge of each capital hides a word's letters until they
    # come out from under it.
    shift_d = x_d - (x_g + MARK_WIDTH + GAP)
    shift_ocs = (x_s + w_s) - (x_d + MARK_WIDTH)

    # The whole wordmark slides as well, so whatever is showing stays centered
    start_width = 2 * MARK_WIDTH + GAP
    shift_all = (total - start_width) / 2 - PAD

    def path(d: str) -> str:
        return f'<path d="{d}"/>'

    def letters(word: str) -> str:
        return "".join(
            f'<g transform="translate({_n(pos[c][0])} 0)">'
            f"{path(''.join(glyph_paths(c, pos[c][1])))}</g>"
            for c in word
        )

    def slides(dx: float) -> str:
        return f'class="s" style="--dx: {_n(-dx)}px"'

    # Each clip starts a hair past its capital so no sliver shows before the unroll
    clip_reat = x_g + MARK_WIDTH + 2
    clip_ocs = x_d + MARK_WIDTH + 2
    body = (
        "<defs>"
        f'<clipPath id="after-g"><rect x="{_n(clip_reat)}" y="0" '
        f'width="{_n(total)}" height="{height}"/></clipPath>'
        f'<clipPath id="after-d"><rect x="{_n(clip_ocs)}" y="0" '
        f'width="{_n(total)}" height="{height}"/></clipPath>'
        "</defs>\n"
        f'<g fill="{color}"><g {slides(-shift_all)}>\n'
        f'<g clip-path="url(#after-g)"><g {slides(shift_d)}>{letters("REAT")}</g></g>\n'
        f'<g transform="translate({_n(x_g)} 0)">{path(G_PATH)}</g>\n'
        f"<g {slides(shift_d)}>"
        f'<g transform="translate({_n(x_d)} 0)">{path(D_PATH)}</g>\n'
        f'<g clip-path="url(#after-d)"><g {slides(shift_ocs)}>{letters("OCS")}</g></g>'
        "</g>\n"
        "</g></g>"
    )

    css = (
        ".s { animation: unroll 1.6s cubic-bezier(0.65, 0, 0.25, 1) 0.6s both; }\n"
        "@keyframes unroll { from { transform: translateX(var(--dx)); } }\n"
        "@media (prefers-reduced-motion: reduce) { .s { animation: none; } }"
    )

    title = "Great Docs"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{_n(total)}" height="{height}" '
        f'viewBox="0 0 {_n(total)} {height}" role="img" aria-label="{title}">\n'
        f"<title>{title}</title>\n"
        f"<style>\n{css}\n</style>\n"
        f"{body}\n</svg>\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("dest", nargs="?", default="assets/readme", type=Path)
    args = parser.parse_args()
    args.dest.mkdir(parents=True, exist_ok=True)
    for scheme, color in COLORS.items():
        out = args.dest / f"logo.{scheme}.svg"
        out.write_text(build_svg(color), encoding="utf-8")
        print(f"wrote {out}")


if __name__ == "__main__":
    main()
