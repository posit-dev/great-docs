"""
Finish the pages a Quarto 2 render wrote (post-render, experimental)

Quarto 1 rewrites an `href`, `src` or `poster` that starts with `/` relative to each page,
in header includes and raw HTML alike. Quarto 2 leaves them as written, so they load only
when the site is served from the root of a domain, and never from a file. This script does
the rewriting. Script and style element contents, and comments, are left alone.

Quarto 2 also leaves `.column-margin` content out of the page grid, so the homepage's
metadata sidebar sits in the body column. This script puts it in the right margin, in the
container Quarto 1 writes around it.

Quarto 1 gives the HTML tables of pandas and R data frames Bootstrap's table classes, and
removes the border and styles pandas writes. Quarto 2 leaves them as written, so this script
does the same.
"""

import os
import re
from pathlib import Path, PurePosixPath

build_dir = Path.cwd()

_TOKEN = re.compile(
    r"(?P<script><script\b[^>]*>)(?:.*?)</script\s*>"
    r"|<!--.*?-->"
    r"|<style\b.*?</style\s*>"
    r"|(?P<tag><[a-zA-Z][^>]*>)",
    re.DOTALL | re.IGNORECASE,
)
# A token, or the end of a `<div>`
_ELEMENT = re.compile(_TOKEN.pattern + r"|(?P<div_end></div\s*>)", _TOKEN.flags)
_SIDEBAR_CONTAINER = '<div class="no-row-height column-margin column-container">'
_ATTRIBUTE = re.compile(r"""(\s(?:href|src|poster)=)(["'])/(?!/)""", re.IGNORECASE)
_CLASS = re.compile(r"""\sclass=(["'])(?P<classes>[^"']*)\1""", re.IGNORECASE)
_TAG_NAME = re.compile(r"<([a-zA-Z][a-zA-Z0-9-]*)")
_BORDER = re.compile(r"""\sborder=(?:(["']).*?\1|[^\s>]+)""", re.IGNORECASE)
_STYLE = re.compile(r"""\sstyle=(?:(["']).*?\1|[^\s>]+)""", re.IGNORECASE)
_TABLE_END = re.compile(r"</table\s*>", re.IGNORECASE)
# The classes Quarto 1 gives a computational table
_FRAME_CLASSES = ("table", "table-sm", "table-striped", "small")


def _output_dir():
    """Return the site's output directory"""
    output = os.environ.get("QUARTO_PROJECT_OUTPUT_DIR", "_site")
    return (build_dir / output).resolve()


def _rendered_pages(output_dir):
    """Return the HTML pages this render wrote"""
    listing = os.environ.get("QUARTO_USE_FILE_FOR_PROJECT_OUTPUT_FILES")
    if os.environ.get("QUARTO_PROJECT_RENDER_ALL"):
        text = ""
    elif listing:
        text = Path(listing).read_text(encoding="utf-8")
    else:
        text = os.environ.get("QUARTO_PROJECT_OUTPUT_FILES", "")
    pages = []
    for line in text.splitlines():
        if line.strip().endswith(".html"):
            path = (build_dir / line.strip()).resolve()
            if path.is_file() and path.is_relative_to(output_dir):
                pages.append(path)
    return pages or list(output_dir.rglob("*.html"))


def _offset(page, output_dir):
    """Return the prefix that leads from a page to the site root"""
    depth = len(PurePosixPath(page.relative_to(output_dir).as_posix()).parts) - 1
    return "../" * depth


def rewrite(html, offset):
    """Make each root-relative address in a page's markup start with `offset`"""

    def tag(markup):
        return _ATTRIBUTE.sub(lambda m: m.group(1) + m.group(2) + (offset or "./"), markup)

    def token(match):
        if match.group("script"):
            opening = match.group("script")
            return tag(opening) + match.group(0)[len(opening) :]
        if match.group("tag"):
            return tag(match.group("tag"))
        return match.group(0)

    return _TOKEN.sub(token, html)


def _classes(markup):
    """Return the classes in a tag's markup"""
    match = _CLASS.search(markup)
    return match.group("classes").split() if match else []


def _change_classes(markup, add=(), remove=()):
    """Return a tag's markup with classes added to and removed from its `class` attribute"""
    match = _CLASS.search(markup)
    if match is None:
        return markup
    classes = [name for name in match.group("classes").split() if name not in remove]
    classes += [name for name in add if name not in classes]
    return markup[: match.start("classes")] + " ".join(classes) + markup[match.end("classes") :]


def place_homepage_sidebar(html):
    """
    Put the homepage's metadata sidebar in the right margin, as Quarto 1 does

    Quarto 2 counts no `.column-margin` content as using the right margin, so it marks the
    page `fullcontent` and leaves `<main>` off the page grid. Great Docs writes the sidebar
    directly in `<main>`, so the classes Quarto 1 writes on `<body>` and `<main>` place it.
    Quarto 1 also moves `column-margin` to a `column-container` div around the sidebar;
    Quarto pads each child of that div after the first, so the sidebar must be its only child.
    """
    tags = [match.group("tag") for match in _TOKEN.finditer(html) if match.group("tag")]
    if not any({"column-margin", "gd-homepage-sidebar"} <= set(_classes(tag)) for tag in tags):
        return html

    pieces = []
    pos = 0
    # The number of `<div>`s open in the sidebar, or `None` outside it
    depth = None
    for match in _ELEMENT.finditer(html):
        pieces.append(html[pos : match.start()])
        pos = match.end()
        markup = match.group("tag")
        if match.group("div_end"):
            if depth is not None:
                depth -= 1
                if depth == 0:
                    depth = None
                    pieces.append(match.group(0) + "</div>")
                    continue
            pieces.append(match.group(0))
            continue
        if markup is None:
            pieces.append(match.group(0))
            continue
        name = _TAG_NAME.match(markup).group(1).lower()
        classes = _classes(markup)
        if name == "main" and "content" in classes:
            markup = _change_classes(markup, add=("page-columns", "page-full"))
        elif name == "body":
            markup = _change_classes(markup, remove=("fullcontent",))
        elif name == "div" and depth is not None:
            depth += 1
        elif name == "div" and {"column-margin", "gd-homepage-sidebar"} <= set(classes):
            depth = 1
            markup = _SIDEBAR_CONTAINER + _change_classes(markup, remove=("column-margin",))
        pieces.append(markup)
    pieces.append(html[pos:])
    return "".join(pieces)


def style_data_frames(html):
    """
    Style the tables of pandas and R data frames as Quarto 1 does

    A pandas table (`table.dataframe`) loses its `border` attribute, the `style` of each row
    and the `<style>` element just before it, and gets Bootstrap's table classes. An R table
    (`table.data-frame`) gets the classes.
    """
    pieces = []
    pos = 0
    style = None
    in_frame = False
    for match in _TOKEN.finditer(html):
        between = html[pos : match.start()]
        pos = match.end()
        if in_frame and _TABLE_END.search(between):
            in_frame = False
        if between.strip():
            style = None
        pieces.append(between)
        markup = match.group("tag")
        if markup is None:
            # Comments aren't elements, so a `<style>` before one is still the table's sibling
            if match.group(0).startswith("<!--"):
                pieces.append(match.group(0))
                continue
            style = len(pieces) if match.group(0)[:6].lower() == "<style" else None
            pieces.append(match.group(0))
            continue
        name = _TAG_NAME.match(markup).group(1).lower()
        classes = _classes(markup)
        if name == "table" and "dataframe" in classes:
            markup = _change_classes(_BORDER.sub("", markup), add=_FRAME_CLASSES)
            if style is not None:
                pieces[style] = ""
            in_frame = True
        elif name == "table" and "data-frame" in classes:
            markup = _change_classes(markup, add=_FRAME_CLASSES)
        elif name == "tr" and in_frame:
            markup = _STYLE.sub("", markup)
        style = None
        pieces.append(markup)
    pieces.append(html[pos:])
    return "".join(pieces)


def main():
    output_dir = _output_dir()
    if not output_dir.is_dir():
        return
    for page in _rendered_pages(output_dir):
        html = page.read_text(encoding="utf-8")
        finished = style_data_frames(place_homepage_sidebar(html))
        finished = rewrite(finished, _offset(page, output_dir))
        if finished != html:
            page.write_text(finished, encoding="utf-8")


if __name__ == "__main__":
    main()
