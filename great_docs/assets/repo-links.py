"""
Point each page's repository edit and source links at its authored source (Quarto post-render)

Quarto builds the edit and source links of `website.repo-actions` from the page's path in
the build directory, which names no file in the repository. `_gd_page_sources.json` gives
the authored source of each page, relative to the package root. This script swaps the build
path at the end of each edit and source link for that source, and removes both links from
pages that have none, such as the API reference. The repository icon moves to the first
remaining link, and an empty action list is removed.
"""

import json
import os
import re
from pathlib import Path
from urllib.parse import quote

build_dir = Path.cwd()
manifest_path = build_dir / "_gd_page_sources.json"

_INPUT_SUFFIXES = (".qmd", ".md", ".ipynb")
_ACTIONS = re.compile(
    r'<div class="toc-actions[^"]*">\s*<ul[^>]*>(?P<items>.*?)</ul>\s*</div>', re.S
)
_ITEM = re.compile(r"<li>.*?</li>", re.S)
_HREF = re.compile(r'<a href="(?P<href>[^"]*)"')
_ICON = re.compile(r'<i class="bi (?P<icon>[^"]*)"></i>')


def _attribute(text):
    """Escape text as Quarto's HTML writer does inside a double-quoted attribute"""
    return text.replace("&", "&amp;").replace('"', "&quot;")


def _rendered_pages(output_dir):
    """Return the pages this render wrote, relative to the output, or `None` for all"""
    if os.environ.get("QUARTO_PROJECT_RENDER_ALL"):
        return None
    listing = os.environ.get("QUARTO_USE_FILE_FOR_PROJECT_OUTPUT_FILES")
    if listing:
        text = Path(listing).read_text(encoding="utf-8")
    else:
        text = os.environ.get("QUARTO_PROJECT_OUTPUT_FILES", "")
    root = output_dir.resolve()
    pages = set()
    for line in text.splitlines():
        if not line.strip():
            continue
        path = (build_dir / line.strip()).resolve()
        try:
            pages.add(path.relative_to(root).as_posix())
        except ValueError:
            continue
    return pages or None


def _input(page):
    """Return the input that renders `page`, relative to the project, or `None`"""
    stem = Path(page).with_suffix("")
    for suffix in _INPUT_SUFFIXES:
        candidate = stem.with_suffix(suffix)
        if (build_dir / candidate).is_file():
            return candidate.as_posix()
    return None


def _relink(html, page_input, source):
    """
    Return `html` with the edit and source links of `page_input` naming `source`

    Quarto ends both links with the page's input path, which the issue link never does.
    Without a `source`, remove both links.
    """
    path = _attribute(page_input)

    def actions(match):
        items = _ITEM.findall(match.group("items"))
        kept = []
        for item in items:
            href = _HREF.search(item)
            if href is None or not href.group("href").endswith("/" + path):
                kept.append(item)
            elif source is not None:
                start, end = href.span("href")
                link = href.group("href")[: -len(path)] + quote(source, safe="/")
                kept.append(item[:start] + link + item[end:])
        if not kept:
            return ""
        # Quarto shows the repository icon on the first link only
        icon = _ICON.search(items[0])
        if icon is not None:
            kept[0] = _ICON.sub(icon.group(0), kept[0], count=1)
        whole = match.group(0)
        start, end = match.span("items")
        offset = match.start()
        return whole[: start - offset] + "".join(kept) + whole[end - offset :]

    return _ACTIONS.sub(actions, html)


def main():
    if not manifest_path.is_file():
        return
    sources = json.loads(manifest_path.read_text(encoding="utf-8"))
    output_dir = build_dir / os.environ.get("QUARTO_PROJECT_OUTPUT_DIR", "_site")
    rendered = _rendered_pages(output_dir)
    if rendered is None:
        rendered = sorted(p.relative_to(output_dir).as_posix() for p in output_dir.rglob("*.html"))
    for page in rendered:
        path = output_dir / page
        if not page.endswith(".html") or not path.is_file():
            continue
        page_input = _input(page)
        if page_input is None:
            continue
        html = path.read_text(encoding="utf-8")
        if "toc-action" not in html:
            continue
        updated = _relink(html, page_input, sources.get(page_input))
        if updated != html:
            path.write_text(updated, encoding="utf-8")


if __name__ == "__main__":
    main()
