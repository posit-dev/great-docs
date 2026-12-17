"""
Load each shared sidebar into the pages that show it (Quarto post-render)

Before rendering, Great Docs trims each long reference sidebar and adds a
template page that shows it in full (see `shared_sidebar.py`). This script
takes the full sidebar from the template and writes it once, into a copy of
`shared-sidebar.js` beside the template. Every page that shows the trimmed
sidebar loads the copy from inside the sidebar, and the copy swaps in the
full sidebar as the page loads, with the page's own link marked as current
and the sections around it open, as Quarto would. (Copying the full sidebar
into each page instead would grow the site with the square of its number of
pages.) This script also restores the search crumbs Quarto takes from the
sidebar and, unless the site is being previewed, removes the template.

During `quarto preview`, a re-render of one page doesn't render the
template again, so the full sidebar is cached in the project.

Quarto 1 writes sidebar links from the site root (`../reference/a.html`);
Quarto 2 (experimental) writes them from the page (`a.html`) and marks up
collapsed sections a little differently. `shared-sidebar.js` reads both.
"""

import html as html_lib
import json
import os
import posixpath
import re
from pathlib import Path, PurePosixPath

build_dir = Path.cwd()
manifest_path = build_dir / "_gd_sidebars.json"
cache_dir = build_dir / "_gd_sidebars"
browser_script = Path(__file__).with_name("shared-sidebar.js")

_NAV_OPEN = re.compile(r'<nav id="quarto-sidebar"[^>]*>')
_NAV_TAG = re.compile(r"<(/?)nav[\s>]")


def _nav_bounds(html):
    """Return where the sidebar's contents start and end, or `None`"""
    opening = _NAV_OPEN.search(html)
    if opening is None:
        return None
    depth = 1
    for tag in _NAV_TAG.finditer(html, opening.end()):
        depth += -1 if tag.group(1) else 1
        if depth == 0:
            return opening.end(), tag.start()
    return None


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


def _share(sidebar, output_dir, rendered):
    template = sidebar["template"]
    template_html = output_dir / template
    cached = cache_dir / f"{sidebar['id']}.html"
    if template_html.is_file():
        html = template_html.read_text(encoding="utf-8")
        bounds = _nav_bounds(html)
        if bounds is None:
            return 0
        nav = html[bounds[0] : bounds[1]]
        cache_dir.mkdir(exist_ok=True)
        cached.write_text(nav, encoding="utf-8")
        # `quarto preview` reads every page it rendered once this script is
        # done, so the template stays while Great Docs previews the site
        if not os.environ.get("GREAT_DOCS_PREVIEW"):
            template_html.unlink()
            template_html.with_suffix(".md").unlink(missing_ok=True)
    elif cached.is_file():
        nav = cached.read_text(encoding="utf-8")
    else:
        return 0

    script = PurePosixPath(template).with_suffix(".js").as_posix()
    (output_dir / script).write_text(_browser_code(nav, template), encoding="utf-8")

    count = 0
    for page in sidebar["pages"]:
        if rendered is not None and page not in rendered:
            continue
        path = output_dir / page
        if not path.is_file():
            continue
        html = path.read_text(encoding="utf-8")
        bounds = _nav_bounds(html)
        loader = _loader(script, page, sidebar.get("current", {}).get(page))
        if bounds is None or loader in html[bounds[0] : bounds[1]]:
            continue
        html = html[: bounds[1]] + loader + html[bounds[1] :]
        path.write_text(html, encoding="utf-8")
        count += 1
    return count


def _browser_code(nav, template):
    """Return the script that fills in the sidebar `nav`, rendered on page `template`"""
    data = json.dumps({"template": template, "nav": nav})
    code = browser_script.read_text(encoding="utf-8")
    return code.replace("(GD_SHARED_SIDEBAR)", f"({data})", 1)


def _loader(script, page, current=None):
    """
    Return the tag that loads the full sidebar on `page`, from inside its sidebar

    `current` is the page whose link to mark as current when the sidebar doesn't list `page`.
    """
    src = posixpath.relpath(script, posixpath.dirname(page) or ".")
    attributes = f'src="{html_lib.escape(src)}" data-page="{html_lib.escape(page)}"'
    if current:
        attributes += f' data-current="{html_lib.escape(current)}"'
    return f"<script {attributes}></script>\n"


def _restore_crumbs(output_dir, sidebars):
    """Give search entries the crumbs Quarto takes from the full sidebar"""
    path = output_dir / "search.json"
    if not path.is_file():
        return
    crumbs = {}
    for sidebar in sidebars:
        crumbs.update(sidebar["crumbs"])
    entries = json.loads(path.read_text(encoding="utf-8"))
    changed = False
    for entry in entries:
        trail = crumbs.get(str(entry.get("href", "")).split("#", 1)[0])
        if trail is not None and entry.get("crumbs") != trail:
            entry["crumbs"] = trail
            changed = True
    if changed:
        path.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")


def _drop_from_sitemap(output_dir, sidebars):
    path = output_dir / "sitemap.xml"
    if not path.is_file():
        return
    xml = path.read_text(encoding="utf-8")
    for sidebar in sidebars:
        xml = re.sub(
            r"\s*<url>\s*<loc>[^<]*/" + re.escape(sidebar["template"]) + r"</loc>.*?</url>",
            "",
            xml,
            flags=re.S,
        )
    path.write_text(xml, encoding="utf-8")


def main():
    if not manifest_path.is_file():
        return
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    output_dir = build_dir / manifest["output_dir"]
    rendered = _rendered_pages(output_dir)
    for sidebar in manifest["sidebars"]:
        count = _share(sidebar, output_dir, rendered)
        if count:
            print(f"[post-render] Shared the {sidebar['id']} sidebar with {count} page(s)")
    _restore_crumbs(output_dir, manifest["sidebars"])
    _drop_from_sitemap(output_dir, manifest["sidebars"])


if __name__ == "__main__":
    main()
