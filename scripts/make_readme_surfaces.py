"""
Write the README images that pair source code with the reference pages made from it

There is one image for each kind of reference Great Docs writes: a Python API (Great
Tables' `GT.fmt_number()`), a command-line interface (the `great-docs timings` command)
and an MCP server (Pointblank's). Each shows an excerpt of the real source in an editor
card, set in front of a browser window with the page that Great Docs builds from it.

It needs `nokap` (for the screenshots; it drives the Chrome you already have), `Pillow`
and `Pygments`. Screenshots are cached in the work directory, so pass `--recapture` to
take fresh ones.

Usage:

    python scripts/make_readme_surfaces.py [--dest assets/readme] [--work /tmp/gd-surfaces]

The script writes `surface-api.light.webp`, `surface-api.dark.webp` and the same pair for
`cli` and `mcp` to DEST.
"""

from __future__ import annotations

import argparse
import base64
import html
from pathlib import Path

import nokap
from make_readme_showcase import CHROME, LOCK_SVG
from PIL import Image
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import PythonLexer

SCHEMES = ("light", "dark")

SURFACES = {
    "api": {
        "url": "https://posit-dev.github.io/great-tables/reference/GT.fmt_number.html",
        "file": "great_tables/_formats.py",
        "code": '''\
def fmt_number(
    self: GTSelf,
    columns: SelectExpr = None,
    rows: RowSelectExpr = None,
    decimals: int = 2,
    n_sigfig: int | None = None,
    drop_trailing_zeros: bool = False,
    ...
    system: NumberSystem = "intl",
) -> GTSelf:
    """
    Format numeric values.

    Numbers in a table are easiest to read and compare when they share a consistent presentation,
    and [`fmt_number()`](`great_tables.GT.fmt_number`) is the general-purpose formatter for that
    task. It rounds each value to a fixed number of decimal places (two by default) and groups the
''',
    },
    "cli": {
        "url": "https://posit-dev.github.io/great-docs/reference/cli/timings.html",
        "file": "great_docs/_cli/build.py",
        "code": '''\
@click.command()
@click.option(
    "--top",
    type=int,
    default=None,
    help="Show only the N slowest pages.",
)
@click.option(
    "--json",
    "output_json",
    is_flag=True,
    help="Output raw JSON instead of a table.",
)
...
def timings(...) -> None:
    """Show page-level build timings from the last build.

    Reads the build-timings.json artifact generated during 'great-docs build' and
''',
    },
    "mcp": {
        "url": "https://posit-dev.github.io/pointblank/reference/mcp/index.html",
        "file": "pointblank/mcp/server.py",
        "code": """\
@mcp.tool(
    name="load_dataframe",
    description="Load a DataFrame from a CSV, Excel or Parquet file into the server's context.",
    tags={"Data Management"},
)
async def load_dataframe(
    ctx: Context,
    input_path: Annotated[str, "Path to the input CSV, Excel or Parquet file."],
    ...

@mcp.tool(
    name="create_validator",
    description="Create a Pointblank Validator for a previously loaded DataFrame.",
    tags={"Validation"},
)
def create_validator(
    ctx: Context,
    df_id: Annotated[str, "ID of the DataFrame to validate."],
""",
    },
}

VIEWPORT = (1280, 800)  # the browser window the pages are captured in
ZOOM = 2  # capture at twice the size so the page stays sharp when scaled down
SETTLE = 3.0  # seconds to wait for the page to finish drawing

# Layout of an image, in pixels: the window sits at the top right and the editor card
# overlaps its lower left, where the page's sidebar is
CANVAS = (1600, 804)
WINDOW_LEFT, WINDOW_TOP, WINDOW_WIDTH = 440, 16, 1140
BAR_HEIGHT = 40
CARD_LEFT, CARD_TOP, CARD_WIDTH, CARD_HEIGHT = 20, 172, 660, 600

# The editor card is dark in both schemes, so it stands out in front of a light page
EDITOR = {
    "light": {"bg": "#0d1117", "tab": "#161b22", "border": "#30363d", "edge": "transparent"},
    "dark": {"bg": "#0d1117", "tab": "#161b22", "border": "#3d444d", "edge": "#56606b"},
}


def capture(work: Path, recapture: bool) -> None:
    """Screenshot the top of every page in both color schemes."""
    raw = work / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    for key, surface in SURFACES.items():
        for scheme in SCHEMES:
            out = raw / f"{key}.{scheme}.png"
            if out.exists() and not recapture:
                continue
            nokap.webshot(
                surface["url"],
                out,
                vwidth=VIEWPORT[0],
                vheight=VIEWPORT[1],
                cliprect=(0, 0, VIEWPORT[0], VIEWPORT[1]),
                zoom=ZOOM,
                delay=SETTLE,
                color_scheme=scheme,
                timeout=60,
            )
            print(f"captured {out}")


def image_html(shot: Path, surface: dict[str, str], scheme: str) -> str:
    c = CHROME[scheme]
    e = EDITOR[scheme]
    data = base64.b64encode(shot.read_bytes()).decode("ascii")
    host, _, path = surface["url"].removeprefix("https://").partition("/")
    code = highlight(
        surface["code"], PythonLexer(), HtmlFormatter(style="github-dark", nowrap=True)
    )
    styles = HtmlFormatter(style="github-dark").get_style_defs(".code")
    shot_height = round(WINDOW_WIDTH * VIEWPORT[1] / VIEWPORT[0])
    return f"""<!doctype html>
<html><head><style>
html, body {{ margin: 0; background: transparent; }}
body {{ position: relative; width: {CANVAS[0]}px; height: {CANVAS[1]}px;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }}
.win {{ position: absolute; left: {WINDOW_LEFT}px; top: {WINDOW_TOP}px; width: {WINDOW_WIDTH}px;
  border: 1px solid {c["border"]}; border-radius: 12px; overflow: hidden;
  box-shadow: 0 12px 28px {c["shadow"]}; }}
.bar {{ height: {BAR_HEIGHT}px; background: {c["bar"]}; border-bottom: 1px solid {c["border"]};
  display: flex; align-items: center; padding: 0 14px; }}
.dots {{ display: flex; gap: 8px; width: 120px; }}
.dots i {{ width: 12px; height: 12px; border-radius: 50%; display: block; }}
.url {{ flex: 0 1 600px; margin: 0 auto; height: 26px; border-radius: 8px;
  background: {c["pill"]}; color: {c["text"]}; font-size: 13.5px; display: flex;
  align-items: center; justify-content: center; gap: 7px; }}
.url b {{ color: {c["host"]}; font-weight: 500; }}
.spacer {{ width: 120px; }}
.win img {{ display: block; width: {WINDOW_WIDTH}px; height: {shot_height}px; }}
.card {{ position: absolute; left: {CARD_LEFT}px; top: {CARD_TOP}px; width: {CARD_WIDTH}px;
  height: {CARD_HEIGHT}px; background: {e["bg"]}; border: 1px solid {e["border"]};
  outline: 1px solid {e["edge"]}; border-radius: 12px; overflow: hidden;
  box-shadow: 0 18px 40px rgba(0, 0, 0, 0.45); }}
.tab {{ height: 38px; background: {e["tab"]}; border-bottom: 1px solid {e["border"]};
  display: flex; align-items: flex-end; padding-left: 14px; }}
.tab span {{ background: {e["bg"]}; color: #e6edf3; font-size: 13.5px; padding: 8px 16px 9px;
  border: 1px solid {e["border"]}; border-bottom: none; border-radius: 8px 8px 0 0;
  margin-bottom: -1px; }}
.code {{ margin: 0; padding: 18px 22px; font: 17px/1.6 "SF Mono", Menlo, Consolas, monospace;
  color: #e6edf3; white-space: pre; background: transparent;
  mask-image: linear-gradient(to right, #000 85%, transparent 99%); }}
{styles}
.code, .code span {{ background: transparent !important; }}
</style></head><body>
<div class="win">
  <div class="bar">
    <div class="dots"><i style="background:#ff5f57"></i><i style="background:#febc2e"></i>
      <i style="background:#28c840"></i></div>
    <div class="url">{LOCK_SVG}<span><b>{html.escape(host)}</b>/{html.escape(path)}</span></div>
    <div class="spacer"></div>
  </div>
  <img src="data:image/png;base64,{data}">
</div>
<div class="card">
  <div class="tab"><span>{html.escape(surface["file"])}</span></div>
  <pre class="code">{code}</pre>
</div>
</body></html>"""


def compose(work: Path, dest: Path) -> None:
    """Draw each image at twice its size, then scale it down and encode it."""
    frames = work / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    for key, surface in SURFACES.items():
        for scheme in SCHEMES:
            png = frames / f"{key}.{scheme}.png"
            nokap.capture(
                html=image_html(work / "raw" / f"{key}.{scheme}.png", surface, scheme),
                file=png,
                vwidth=CANVAS[0],
                vheight=CANVAS[1],
                zoom=2,
                delay=0.2,
                background="transparent",
            )
            out = dest / f"surface-{key}.{scheme}.webp"
            image = Image.open(png).convert("RGBA")
            image = image.resize(CANVAS, Image.Resampling.LANCZOS)
            image.save(out, quality=90, alpha_quality=90, method=6)
            print(f"wrote {out} ({out.stat().st_size / 1e3:.0f} kB)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--dest", default="assets/readme", type=Path)
    parser.add_argument("--work", default="/tmp/gd-surfaces", type=Path)
    parser.add_argument("--recapture", action="store_true", help="retake the screenshots")
    args = parser.parse_args()
    args.dest.mkdir(parents=True, exist_ok=True)
    capture(args.work, args.recapture)
    compose(args.work, args.dest)


if __name__ == "__main__":
    main()
