"""
Write the animated showcase of Great Docs sites that plays in the README

The script takes a screenshot of each site's homepage in light and dark mode, sets each
one in a browser window with the site's address in the URL bar, and joins the slides
into one looping animated WebP per color scheme. Between slides the window "navigates":
the address changes, a loading bar runs and the next page paints in from the top.

It needs `nokap` (for the screenshots; it drives the Chrome you already have) and
`Pillow`. Screenshots are cached in the work directory, so pass `--recapture` to take
fresh ones.

Usage:

    python scripts/make_readme_showcase.py [--dest assets/readme] [--work /tmp/gd-showcase]

The script writes `showcase.light.webp` and `showcase.dark.webp` to DEST.
"""

from __future__ import annotations

import argparse
import base64
import html
from pathlib import Path

import nokap
from PIL import Image

SITES = [
    ("edgecase", "https://rich-iannone.github.io/edgecase/"),
    ("great-tables", "https://posit-dev.github.io/great-tables/"),
    ("pointblank", "https://posit-dev.github.io/pointblank/"),
    ("multimark", "https://posit-dev.github.io/multimark/"),
    ("nokap", "https://posit-dev.github.io/nokap/"),
    ("greenwood", "https://rich-iannone.github.io/greenwood/"),
    ("whittaker", "https://rich-iannone.github.io/whittaker/"),
    ("sweet-data", "https://rich-iannone.github.io/sweet-data/"),
]
SCHEMES = ("light", "dark")

VIEWPORT = (1440, 900)  # the browser window the homepages are captured in
SETTLE = 4.0  # seconds to wait so count-ups and entrance animations finish
# Layout of a slide, in pixels: the screenshot is shown at 1160 x 725 inside a window
# with a 1px border and a 40px title bar, on a canvas padded for the drop shadow
SHOT_SIZE = (1160, 725)
PAD_TOP, PAD_SIDE, PAD_BOTTOM = 16, 20, 30
BAR_HEIGHT = 40
CANVAS_WIDTH = SHOT_SIZE[0] + 2 + 2 * PAD_SIDE
CONTENT_LEFT = PAD_SIDE + 1
CONTENT_TOP = PAD_TOP + 1 + BAR_HEIGHT + 1

HOLD_MS = 2600  # how long each slide stays up
NAV_FRAMES = 3  # the address changes and the loading bar starts
PAINT_FRAMES = 9  # the new page paints in from the top
FRAME_MS = 40
LOADING_BAR = (3, "#318BFC")  # height and color of the loading bar under the URL

CHROME = {
    "light": {
        "bar": "#eef0f3",
        "border": "#d0d7de",
        "pill": "#ffffff",
        "text": "#57606a",
        "host": "#1f2328",
        "shadow": "rgba(31, 35, 40, 0.18)",
    },
    "dark": {
        "bar": "#1c2128",
        "border": "#3d444d",
        "pill": "#2d333b",
        "text": "#9198a1",
        "host": "#e6edf3",
        "shadow": "rgba(0, 0, 0, 0.55)",
    },
}

LOCK_SVG = (
    '<svg width="11" height="13" viewBox="0 0 11 13" fill="currentColor">'
    '<path d="M2 5.5V4a3.5 3.5 0 0 1 7 0v1.5h.5A1.5 1.5 0 0 1 11 7v4.5A1.5 1.5 0 0 1 '
    "9.5 13h-8A1.5 1.5 0 0 1 0 11.5V7a1.5 1.5 0 0 1 1.5-1.5H2Zm1.5 0h4V4a2 2 0 0 0-4 0v1.5Z"
    '"/></svg>'
)


def capture(work: Path, recapture: bool) -> None:
    """Screenshot the top of every homepage in both color schemes."""
    raw = work / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    for name, url in SITES:
        for scheme in SCHEMES:
            out = raw / f"{name}.{scheme}.png"
            if out.exists() and not recapture:
                continue
            nokap.webshot(
                url,
                out,
                vwidth=VIEWPORT[0],
                vheight=VIEWPORT[1],
                cliprect=(0, 0, VIEWPORT[0], VIEWPORT[1]),
                delay=SETTLE,
                color_scheme=scheme,
                timeout=60,
            )
            print(f"captured {out}")


def slide_html(shot: Path, url: str, scheme: str) -> str:
    c = CHROME[scheme]
    data = base64.b64encode(shot.read_bytes()).decode("ascii")
    rest = url.removeprefix("https://")
    host, _, path = rest.partition("/")
    path = "/" + path
    return f"""<!doctype html>
<html><head><style>
html, body {{ margin: 0; background: transparent; }}
body {{ padding: {PAD_TOP}px {PAD_SIDE}px {PAD_BOTTOM}px; font-family: -apple-system,
  BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }}
.win {{ border: 1px solid {c["border"]}; border-radius: 12px; overflow: hidden;
  box-shadow: 0 12px 28px {c["shadow"]}; }}
.bar {{ height: {BAR_HEIGHT}px; background: {c["bar"]};
  border-bottom: 1px solid {c["border"]}; box-sizing: content-box;
  display: flex; align-items: center; padding: 0 14px; }}
.dots {{ display: flex; gap: 8px; width: 120px; }}
.dots i {{ width: 12px; height: 12px; border-radius: 50%; display: block; }}
.url {{ flex: 0 1 560px; margin: 0 auto; height: 26px; border-radius: 8px;
  background: {c["pill"]}; color: {c["text"]}; font-size: 13.5px; display: flex;
  align-items: center; justify-content: center; gap: 7px; }}
.url b {{ color: {c["host"]}; font-weight: 500; }}
.spacer {{ width: 120px; }}
img {{ display: block; width: {SHOT_SIZE[0]}px; height: {SHOT_SIZE[1]}px; }}
</style></head><body>
<div class="win">
  <div class="bar">
    <div class="dots"><i style="background:#ff5f57"></i><i style="background:#febc2e"></i>
      <i style="background:#28c840"></i></div>
    <div class="url">{LOCK_SVG}<span><b>{html.escape(host)}</b>{html.escape(path)}</span></div>
    <div class="spacer"></div>
  </div>
  <img src="data:image/png;base64,{data}">
</div>
</body></html>"""


def frame_slides(work: Path) -> dict[str, list[Image.Image]]:
    """Set every screenshot in a browser window, one slide per site and scheme."""
    slides_dir = work / "slides"
    slides_dir.mkdir(parents=True, exist_ok=True)
    slides: dict[str, list[Image.Image]] = {s: [] for s in SCHEMES}
    for name, url in SITES:
        for scheme in SCHEMES:
            out = slides_dir / f"{name}.{scheme}.png"
            nokap.capture(
                html=slide_html(work / "raw" / f"{name}.{scheme}.png", url, scheme),
                file=out,
                vwidth=CANVAS_WIDTH,
                vheight=200,
                delay=0.1,
                background="transparent",
            )
            slides[scheme].append(Image.open(out).convert("RGBA"))
    return slides


def _ease_out(t: float) -> float:
    return 1 - (1 - t) ** 3


def navigate(a: Image.Image, b: Image.Image) -> list[Image.Image]:
    """Frames that take the window from page `a` to page `b`, the way a browser does.

    The address changes first and a loading bar starts across under it, then the new
    page paints in from the top. Each frame differs from the last only in a band, which
    keeps the animation small.
    """
    w, h = a.size
    bar_h, bar_color = LOADING_BAR
    content_bottom = CONTENT_TOP + SHOT_SIZE[1]
    steps = NAV_FRAMES + PAINT_FRAMES
    frames = []
    for k in range(1, steps + 1):
        frame = a.copy()
        frame.paste(b.crop((0, 0, w, CONTENT_TOP)), (0, 0))
        if k > NAV_FRAMES:
            t = _ease_out((k - NAV_FRAMES) / PAINT_FRAMES)
            edge = CONTENT_TOP + round(t * SHOT_SIZE[1])
            frame.paste(b.crop((0, CONTENT_TOP, w, edge)), (0, CONTENT_TOP))
        if k < steps:
            done = 0.15 + 0.85 * _ease_out(k / steps)
            loading = Image.new("RGBA", (round(done * SHOT_SIZE[0]), bar_h), bar_color)
            frame.paste(loading, (CONTENT_LEFT, CONTENT_TOP - bar_h))
        frames.append(frame)
    assert content_bottom <= h
    return frames


def encode(slides: list[Image.Image], out: Path) -> None:
    size = slides[0].size
    assert all(s.size == size for s in slides)
    frames: list[Image.Image] = []
    durations: list[int] = []
    for i, slide in enumerate(slides):
        frames.append(slide)
        durations.append(HOLD_MS)
        steps = navigate(slide, slides[(i + 1) % len(slides)])
        # The last step is the next slide itself, which the next hold frame shows
        frames.extend(steps[:-1])
        durations.extend([FRAME_MS] * (len(steps) - 1))
    frames[0].save(
        out,
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        quality=82,
        alpha_quality=90,
        method=6,
        minimize_size=True,
        allow_mixed=True,
    )
    print(f"wrote {out} ({out.stat().st_size / 1e6:.2f} MB, {len(frames)} frames)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--dest", default="assets/readme", type=Path)
    parser.add_argument("--work", default="/tmp/gd-showcase", type=Path)
    parser.add_argument("--recapture", action="store_true", help="retake the screenshots")
    args = parser.parse_args()
    args.dest.mkdir(parents=True, exist_ok=True)
    capture(args.work, args.recapture)
    slides = frame_slides(args.work)
    for scheme in SCHEMES:
        encode(slides[scheme], args.dest / f"showcase.{scheme}.webp")


if __name__ == "__main__":
    main()
