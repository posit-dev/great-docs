"""
Homepage writing from an index page, README or the first user guide page

Both homepage modes use the same wrapper for `index.qmd`: front matter, the hero as a raw
HTML block, the body and the metadata sidebar. Each mode keeps its own sidebar placement.
"""

from __future__ import annotations

import json
import re
from enum import Enum
from typing import TYPE_CHECKING, Any

from yaml12 import format_yaml

from ..._content import homepage as source
from ..._content import metadata as text_metadata
from ..._content import publish
from ..._content.shortcodes import Shortcodes
from ..._project.manifest import Manifest
from ..._yaml import YamlMapping, YamlValue, locate_front_matter, set_front_matter_option
from ..project_pages import community
from . import hero, landing, margin, readme

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from ..._content.pages import PageMap
    from ..._project.layout import Layout
    from ..._project.repository import Repository
    from ...config import Config

__all__ = ["Placement", "write", "write_blended", "write_readme"]


class Placement(Enum):
    """
    The position of the metadata sidebar on the homepage
    """

    MARGIN_COLUMN = "margin-column"
    """
    Quarto's margin column, written before the body, for the README homepage

    The page also gets a style rule that removes most of the top margin of its first heading,
    which would otherwise sit below the hero with a gap.
    """

    AFTER_BODY = "after-body"
    """
    A sidebar written after the body and positioned in the margin by the theme, for a user
    guide page

    A margin column would change Quarto's grid on a user guide page. On a narrow screen the
    sidebar falls back into the page flow, and writing it after the body keeps the content
    above it.
    """


_FIRST_HEADING_STYLE = """<style>
section.level1:first-of-type > h1:first-child,
section.level2:first-of-type > h2:first-child,
.column-body-outset-right > section.level1:first-of-type > h1,
#quarto-document-content > section:first-of-type > h1 {
  margin-top: 4px !important;
}
</style>

"""


def write(
    layout: Layout,
    *,
    front_matter: str,
    hero: str,
    body: str,
    sidebar: str,
    placement: Placement,
) -> Path:
    """
    Write the homepage to `index.qmd`

    Parameters
    ----------
    layout
        Project directories, including the build directory for `index.qmd`.
    front_matter
        The page's front matter with its `---` fences, or `""` for none.
    hero
        The hero HTML, or `""` for a page without a hero.
    body
        The page's Markdown.
    sidebar
        The metadata sidebar's Markdown, or `""` for a page without one.
    placement
        Where the sidebar goes.

    Returns
    -------
    :
        The path to the written `index.qmd`.
    """
    hero_block = f"```{{=html}}\n{hero}```\n\n" if hero else ""
    content = front_matter + "\n"
    if placement is Placement.MARGIN_COLUMN:
        content += _FIRST_HEADING_STYLE + hero_block
        if sidebar:
            content += f"::: {{.column-margin .gd-homepage-sidebar}}\n{sidebar}\n:::\n\n"
        content += body + "\n"
    else:
        content += hero_block + body
        if sidebar:
            content += f"\n\n::: {{.gd-meta-sidebar .gd-homepage-sidebar}}\n{sidebar}\n:::\n"

    index_qmd = layout.build_dir / "index.qmd"
    _ = index_qmd.write_text(content, encoding="utf-8")
    return index_qmd


def write_readme(
    config: Config,
    layout: Layout,
    *,
    metadata: Manifest,
    repository: Repository | None,
    package_name: str | None,
    pages: PageMap,
    page_authors: list[dict[str, Any]],
    has_api_reference: bool,
    has_user_guide: Callable[[], bool],
    llms_txt: Sequence[str],
    report: Callable[[str], None],
) -> Path:
    """
    Write the homepage from the project's index page or README

    Preserve an index page's title and headings, and let it inherit an explicit site
    table of contents setting. Lower README headings to fit the homepage layout.
    Generate a landing page from package metadata when there is no source. Add
    `gd-homepage` to the page's `body-classes`.

    Parameters
    ----------
    config
        The Great Docs configuration.
    layout
        The source directory and package root to search for homepage content, and
        the build directory to write the homepage, community pages and local logo
        copies into.
    metadata
        The package metadata.
    repository
        The selected repository, used for GitHub author-profile fallbacks.
    package_name
        The package name, or `None` if it is unknown.
    pages
        The published paths of the authored pages.
    page_authors
        The configured authors, with local portrait paths replaced by site URLs.
    has_api_reference
        Whether the site has an API reference, which a landing page links to.
    has_user_guide
        A callback that reports whether the site has a user guide. User guide discovery
        reports directory problems, so the callback is called only for a landing page,
        which links to the guide when present.
    llms_txt
        The `llms.txt` files the site publishes, which the sidebar links to.
    report
        A callback that receives progress messages and warnings.

    Returns
    -------
    :
        The path to the written `index.qmd`.
    """
    index_qmd = layout.build_dir / "index.qmd"
    sources = source.find(layout)
    authored_index = bool(sources and sources[0].name in source.INDEX_NAMES)
    if len(sources) > 1:
        others = ", ".join(path.name for path in sources[1:])
        report(
            f"⚠️  Multiple index source files detected. Using {sources[0].name} (ignoring {others})"
        )

    # An empty title keeps "Home" off a generated landing page.
    title = ""
    page_description: dict[str, YamlValue] = {}
    options: dict[str, YamlValue] = {}
    if not sources:
        report("No index source file found (index.qmd, index.md, README.md, or README.rst)")
        report("Generating landing page from package metadata...")
        body = landing.markdown(
            package_name,
            metadata.get("description", ""),
            reference_index=f"{config.reference_output}/index.qmd" if has_api_reference else None,
            has_user_guide=has_user_guide(),
        )
    else:
        source_file = sources[0]
        report(f"Rebuilding index.qmd from {source_file.name}...")
        authored = source.read(source_file, report=report)
        title = authored.title
        page_description = dict(authored.description)
        options = dict(authored.options)
        body = publish.rebase_references(
            authored.body, source_file, index_qmd, layout=layout, pages=pages
        )

    # Extract the hero before changing heading levels so README badges can move into it.
    hero_html, without_badges = _hero(
        config,
        layout,
        body,
        metadata=metadata,
        package_name=package_name,
        pages=pages,
    )
    if without_badges is not None:
        body = without_badges

    # Test that the hero rendered, not `hero.enabled`: a logo-hero file or a README hero
    # block also turns the hero on.
    if hero_html and not authored_index:
        hero_name = config.hero_name
        if hero_name is None:
            hero_name = metadata.get("name") or package_name
        if isinstance(hero_name, str) and hero_name:
            body = readme.strip_duplicate_title(body, hero_name)

    # Read the README's opening paragraph before the page wrapper adds markup above it.
    if config.seo_enabled and not page_description:
        shortcodes = Shortcodes.from_config(layout.build_dir, config).for_page(
            YamlMapping({"title": title, **options})
        )
        opening = text_metadata.first_paragraph(
            body, citations=bool(config.bibliography), shortcodes=shortcodes
        ).text
        if opening:
            page_description = {"description-meta": text_metadata.as_metadata(opening)}

    if sources and not authored_index:
        # README headings sit below the homepage title.
        body = readme.bump_heading_levels(body)

    sidebar = _sidebar(
        config,
        layout,
        metadata=metadata,
        repository=repository,
        package_name=package_name,
        page_authors=page_authors,
        llms_txt=llms_txt,
    )

    page_keys: dict[str, YamlValue] = {"title": title, **page_description, **options}
    site_settings = YamlMapping(config.user_settings)
    site_html = site_settings.mapping("quarto").mapping("format").mapping("html")
    toc_configured = "toc" in site_html or "toc" in site_settings.mapping("site")
    if not authored_index or not toc_configured:
        _ = page_keys.setdefault("toc", False)
    if authored_index and "shift-heading-level-by" not in config.quarto_html:
        # Cancel the site default shift used to render title-first documentation pages.
        _ = page_keys.setdefault("shift-heading-level-by", 0)

    # Homepage styles require `gd-homepage` alongside any classes the source sets.
    authored_classes = page_keys.pop("body-classes", None)
    items = authored_classes if isinstance(authored_classes, list) else [authored_classes]
    classes = " ".join(item for item in items if isinstance(item, str)).split()
    if "gd-homepage" not in classes:
        classes.append("gd-homepage")

    # Preserve quotes and colons in front matter and write an empty title as `title: ""`.
    # JSON quoting also produces a valid YAML scalar for the body classes.
    front_matter = (
        f"---\n{format_yaml(page_keys).rstrip()}\n"
        f"body-classes: {json.dumps(' '.join(classes))}\n---\n"
    )
    index_qmd = write(
        layout,
        front_matter=front_matter,
        hero=hero_html,
        body=body,
        sidebar=sidebar,
        placement=Placement.MARGIN_COLUMN,
    )
    report(f"Created {index_qmd}")
    return index_qmd


def write_blended(
    config: Config,
    layout: Layout,
    content: str,
    *,
    metadata: Manifest,
    repository: Repository | None,
    package_name: str | None,
    pages: PageMap,
    page_authors: list[dict[str, Any]],
    llms_txt: Sequence[str],
) -> Path:
    """
    Write the homepage from the first user guide page

    Preserve the page's front matter, disable its table of contents and remove its first `#`
    heading.

    Parameters
    ----------
    config
        The Great Docs configuration.
    layout
        The source directory for logos, the package root for community pages and
        curated skills, and the build directory to write the homepage, community
        pages and local logo copies into.
    content
        The user guide page as copied into the build directory.
    metadata
        The package metadata.
    repository
        The selected repository, used for GitHub author-profile fallbacks.
    package_name
        The package name, or `None` if it is unknown.
    pages
        The published paths of the authored pages.
    page_authors
        The configured authors, with local portrait paths replaced by site URLs.
    llms_txt
        The `llms.txt` files the site publishes, which the sidebar links to.

    Returns
    -------
    :
        The path to the written `index.qmd`.
    """
    # Preserve the front matter title so Quarto's title block matches other user guide pages.
    content = set_front_matter_option(content, "toc", False)

    sidebar = _sidebar(
        config,
        layout,
        metadata=metadata,
        repository=repository,
        package_name=package_name,
        page_authors=page_authors,
        llms_txt=llms_txt,
    )
    hero_html, _ = _hero(
        config,
        layout,
        None,
        metadata=metadata,
        package_name=package_name,
        pages=pages,
    )

    # Keep user guide heading levels: Quarto takes the first body `#` heading as the title,
    # and `shift-heading-level-by: -1` turns the remaining `##` into `<h1>`, as on other
    # user guide pages.
    front_matter = ""
    body = content
    block = locate_front_matter(content)
    if block is not None:
        front_matter = content[: block.end]
        body = content[block.end :].lstrip("\n")

    # The front matter title provides the title block. Remove the first body `#` heading:
    # `shift-heading-level-by: -1` would turn it into a duplicate paragraph.
    body = re.sub(r"^#\s+[^\n]*\n?", "", body, count=1, flags=re.MULTILINE)

    return write(
        layout,
        front_matter=front_matter,
        hero=hero_html,
        body=body,
        sidebar=sidebar,
        placement=Placement.AFTER_BODY,
    )


def _hero(
    config: Config,
    layout: Layout,
    readme_text: str | None,
    *,
    metadata: Manifest,
    package_name: str | None,
    pages: PageMap,
) -> tuple[str, str | None]:
    """
    Render the homepage hero

    Parameters
    ----------
    config
        The Great Docs configuration.
    layout
        The source directory to search for logos, the configuration path for resolving
        logo references and the build directory for local logo copies and URLs
        relative to `index.qmd`.
    readme_text
        The homepage Markdown, or `None` for a page that is not a README.
    metadata
        The package metadata.
    package_name
        The package name, or `None` if it is unknown.
    pages
        The published paths of the authored pages.

    Returns
    -------
    :
        The hero HTML and the README with its badges removed. The HTML is `""` when no hero
        is rendered; the README is `None` when the hero leaves it unchanged.
    """
    found = hero.find(config, layout.source_dir, readme_text)
    if found is None:
        return "", None
    html = hero.render(
        found,
        config,
        layout,
        metadata=metadata,
        package_name=package_name,
        pages=pages,
    )
    return html, found.body if html else None


def _sidebar(
    config: Config,
    layout: Layout,
    *,
    metadata: Manifest,
    repository: Repository | None,
    package_name: str | None,
    page_authors: list[dict[str, Any]],
    llms_txt: Sequence[str],
) -> str:
    """
    Write the community pages and render the homepage's metadata sidebar

    Parameters
    ----------
    config
        The Great Docs configuration.
    layout
        The package root to read community pages and discover curated skills, and
        the build directory to write community pages and check for linked pages.
    metadata
        The package metadata.
    repository
        The selected repository, used for GitHub author-profile fallbacks.
    package_name
        The package name, or `None` if it is unknown.
    page_authors
        The configured authors, with local portrait paths replaced by site URLs.
    llms_txt
        The `llms.txt` files the site publishes.

    Returns
    -------
    :
        The sidebar's Markdown, or `""` when it has no sections.
    """
    return margin.render(
        config,
        layout,
        metadata=metadata,
        repository=repository,
        package_name=package_name,
        community_pages=community.write_pages(config, layout, page_authors),
        llms_txt=llms_txt,
    )
