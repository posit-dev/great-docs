"""
User settings from `quarto.website` merged over the generated `website` block

The merge follows these rules:

- Mappings merge key by key, and the user's value wins.
- A list replaces the generated list. The string `{{ contents }}` in it stands for the
  generated items.
- A sidebar merges with the generated sidebar of the same `id`. The user's sidebars come
  first, so a page listed in one of them shows it.
- The footer's centre slot ends with the Great Docs credit while `attribution` is on.
- `null` removes the generated value.

Links may name an authored page by its source path, which becomes the page's published path.
"""

from __future__ import annotations

import copy
import html
from collections.abc import Callable, Iterator, Mapping
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import unquote

from .._content import notebooks
from . import footer, quarto_yml

if TYPE_CHECKING:
    from pathlib import Path

    from .._content.pages import PageMap
    from .._project.layout import Layout
    from ..config import Config

__all__ = ["CONTENTS", "apply", "merge", "navbar_sources", "replaces_navbar_links"]

CONTENTS = "{{ contents }}"
"""The list item that stands for the items Great Docs generates in that list"""

_PAGE_SUFFIXES = {".qmd", ".md", notebooks.SUFFIX}

REPOSITORY_ICON_META = "gd-repository-icon"
"""
The name of the header meta tag that gives the address of the repository icon

`navbar-widgets.js` moves only that icon into the widget tray when the tag is present, and
the first icon-only navbar item otherwise.
"""


def apply(
    quarto_config: dict[str, Any],
    config: Config,
    layout: Layout,
    pages: PageMap,
    *,
    report: Callable[[str], None],
) -> None:
    """
    Merge the user's `quarto.website` settings over the generated `website` block

    Replace links to authored sources with their published paths. Warn when
    `navbar_order` no longer applies or a page or section that had a generated
    navbar link becomes unreachable from the new navigation.

    Parameters
    ----------
    quarto_config
        Contents of `_quarto.yml`, updated in place.
    config
        Project configuration.
    layout
        The project's directories, for finding linked source pages.
    pages
        The published paths of authored pages.
    report
        Callback for the warnings.

    Returns
    -------
    :
    """
    if not config.quarto_website:
        return
    overlay = cast(
        "dict[str, Any]",
        map_links(config.quarto_website, lambda href: _published(href, layout, pages)),
    )
    website = cast("dict[str, Any]", quarto_config.setdefault("website", {}))
    generated_navbar = cast("dict[str, Any]", website.get("navbar") or {})
    generated_left = cast("list[Any]", generated_navbar.get("left") or [])
    generated_right = cast("list[Any]", generated_navbar.get("right") or [])
    generated_sidebars = website.get("sidebar")
    _warn_unmatched_splices(generated_sidebars, overlay.get("sidebar"), report)

    merged = merge(
        website, overlay, attribute=lambda center: footer.with_attribution(center, config)
    )
    website.clear()
    website.update(merged)

    if replaces_navbar_links(config):
        if config.navbar_order:
            report(
                f"Warning: navbar_order has no effect because quarto.website.navbar.left "
                f'replaces the generated navbar items. Add "{CONTENTS}" to the list to keep them.'
            )
        _warn_unlinked(generated_left, generated_sidebars, website, layout.build_dir, pages, report)
    _mark_repository_icon(quarto_config, generated_right, overlay)


def merge(
    website: Mapping[str, Any],
    overlay: Mapping[str, Any],
    *,
    attribute: Callable[[Any], Any],
) -> dict[str, Any]:
    """
    Merge user settings over a generated `website` block

    Parameters
    ----------
    website
        The generated `website` block. It is not changed.
    overlay
        The user's `quarto.website` settings.
    attribute
        Adds the Great Docs credit to the footer's centre slot when the user sets that slot.
        It receives the slot's text, items or `None`, and returns the slot's new value.

    Returns
    -------
    :
        The merged block. Generated keys keep their position and new keys follow them.
    """
    result = dict(website)
    for key, value in overlay.items():
        if value is None:
            _ = result.pop(key, None)
        elif key == "sidebar":
            result[key] = _merge_sidebars(result.get(key), value)
        elif key == "page-footer":
            page_footer = _merge_footer(result.get(key), value, attribute)
            if page_footer:
                result[key] = page_footer
            else:
                _ = result.pop(key, None)
        else:
            result[key] = _merge_value(result.get(key), value)
    return result


def replaces_navbar_links(config: Config) -> bool:
    """
    Check whether `quarto.website` drops the navbar links Great Docs generates

    Parameters
    ----------
    config
        Project configuration.

    Returns
    -------
    :
        Whether the user removes the navbar or `navbar.left`, or sets `navbar.left` to a
        list without `{{ contents }}`.
    """
    overlay = config.quarto_website
    if "navbar" not in overlay:
        return False
    navbar = overlay["navbar"]
    if navbar is None:
        return True
    if "left" not in navbar:
        return False
    left = navbar["left"]
    return not isinstance(left, list) or CONTENTS not in left


def map_links(value: Any, publish: Callable[[str], str]) -> Any:
    """
    Copy user settings with every link passed through `publish`

    Parameters
    ----------
    value
        User settings: a mapping, a list or a scalar.
    publish
        Maps a link to the link the site uses.

    Returns
    -------
    :
        A copy of `value`. Each `href` or `file` value and each text item in a list is
        replaced by its result from `publish`.
    """
    if isinstance(value, Mapping):
        mapping = cast("Mapping[str, Any]", value)
        return {
            key: publish(item)
            if key in ("href", "file") and isinstance(item, str)
            else map_links(item, publish)
            for key, item in mapping.items()
        }
    if isinstance(value, list):
        return [
            publish(item) if isinstance(item, str) else map_links(item, publish)
            for item in cast("list[Any]", value)
        ]
    return value


def navbar_sources(config: Config, layout: Layout) -> Iterator[Path]:
    """
    Find authored pages in subdirectories explicitly linked from the navbar

    Pages beside the configuration follow `site_root.pages`. Private files
    and generated directories are excluded from discovery.

    Parameters
    ----------
    config
        The configuration that declares the navbar.
    layout
        The project's source and generated directories.

    Yields
    ------
    :
        Resolved paths of existing Markdown pages and notebooks.
    """
    navbar = config.quarto_website.get("navbar")
    if not isinstance(navbar, Mapping):
        return
    items = cast("Mapping[str, object]", navbar)
    source_dir = layout.source_dir.resolve()
    generated = layout.generated_dirs()
    for href in _links([items.get("left"), items.get("right")]):
        linked = _linked_source(href, layout)
        if linked is None:
            continue
        _, source = linked
        if source.suffix not in _PAGE_SUFFIXES or not source.is_relative_to(source_dir):
            continue
        relative = source.relative_to(source_dir)
        if len(relative.parts) < 2 or any(part.startswith(("_", ".")) for part in relative.parts):
            continue
        if source.is_file() and not any(source.is_relative_to(path) for path in generated):
            yield source


def _local_link(href: str) -> str | None:
    """Read a local link target without its query or fragment"""
    target = href.split("#", 1)[0].split("?", 1)[0]
    if not target or target.startswith("//") or ":" in target.split("/", 1)[0]:
        return None
    return target


def _linked_source(href: str, layout: Layout) -> tuple[str, Path] | None:
    target = _local_link(href)
    if target is None:
        return None
    return target, (layout.source_dir / unquote(target.lstrip("/"))).resolve()


def _published(href: str, layout: Layout, pages: PageMap) -> str:
    """
    Replace a link to an authored page's source with the page's published path

    Parameters
    ----------
    href
        A link from `quarto.website`, relative to the documentation source directory or,
        with a leading `/`, to the site root.
    layout
        The project's directories.
    pages
        The published paths of authored pages.

    Returns
    -------
    :
        The published path, keeping a leading `/`, query and fragment, or `href`
        unchanged when it names no existing authored page.
    """
    linked = _linked_source(href, layout)
    if linked is None:
        return href
    target, source = linked
    root = "/" if target.startswith("/") else ""
    destination = pages.destination(source) if source.is_file() else None
    if destination is None:
        return href
    published = destination.relative_to(layout.build_dir).as_posix()
    return f"{root}{published}{href[len(target) :]}"


def _merge_value(generated: Any, value: Any) -> Any:
    """
    Merge one user value over the generated value at the same key

    Parameters
    ----------
    generated
        The generated value, or `None` when there is none.
    value
        The user's value, never `None`.

    Returns
    -------
    :
        Merged mappings, a list with `{{ contents }}` replaced by the generated items, or a
        copy of `value`.
    """
    if isinstance(value, Mapping) and isinstance(generated, Mapping):
        return _merge_mapping(
            cast("Mapping[str, Any]", generated), cast("Mapping[str, Any]", value)
        )
    if isinstance(value, list):
        return _splice(cast("list[Any]", value), generated)
    return copy.deepcopy(cast("Any", value))


def _merge_mapping(generated: Mapping[str, Any], overlay: Mapping[str, Any]) -> dict[str, Any]:
    """
    Merge user settings over generated settings key by key

    Parameters
    ----------
    generated
        The generated mapping. It is not changed.
    overlay
        The user's mapping. A `None` value removes the key.

    Returns
    -------
    :
        The merged mapping.
    """
    result = dict(generated)
    for key, value in overlay.items():
        if value is None:
            _ = result.pop(key, None)
        else:
            result[key] = _merge_value(result.get(key), value)
    return result


def _splice(items: list[Any], generated: Any) -> list[Any]:
    """
    Replace `{{ contents }}` in a list with the generated items

    Parameters
    ----------
    items
        The user's list.
    generated
        The generated list. Any other value has no items to insert.

    Returns
    -------
    :
        A copy of `items` with each `{{ contents }}` replaced.
    """
    inserted = cast("list[Any]", generated) if isinstance(generated, list) else []
    result: list[Any] = []
    for item in items:
        if item == CONTENTS:
            result.extend(copy.deepcopy(inserted))
        else:
            result.append(copy.deepcopy(item))
    return result


def _splice_tree(items: list[Any], generated: Any) -> list[Any]:
    """
    Replace `{{ contents }}` in sidebar contents and in its nested sections

    quartodoc accepts the placeholder inside a section, so sidebars written for it keep
    working.

    Parameters
    ----------
    items
        The user's sidebar contents.
    generated
        The generated sidebar contents.

    Returns
    -------
    :
        A copy of `items` with each `{{ contents }}` replaced.
    """
    result: list[Any] = []
    for item in _splice(items, generated):
        section = cast("dict[str, Any]", item) if isinstance(item, dict) else None
        if section is not None and isinstance(section.get("contents"), list):
            section["contents"] = _splice_tree(cast("list[Any]", section["contents"]), generated)
        result.append(item)
    return result


def _as_list(sidebars: Any) -> list[Any]:
    """
    Read `website.sidebar` as a list of sidebars

    Parameters
    ----------
    sidebars
        A list of sidebars, one sidebar, or `None`.

    Returns
    -------
    :
        The sidebars.
    """
    if sidebars is None:
        return []
    return cast("list[Any]", sidebars) if isinstance(sidebars, list) else [sidebars]


def _sidebar_id(sidebar: Any) -> Any:
    """
    Read a sidebar's `id`

    Parameters
    ----------
    sidebar
        A sidebar, or any other list entry.

    Returns
    -------
    :
        The `id`, or `None` when the entry is not a mapping or has none.
    """
    return cast("Mapping[str, Any]", sidebar).get("id") if isinstance(sidebar, Mapping) else None


def _merge_sidebars(generated: Any, overlay: Any) -> list[Any]:
    """
    Merge the user's sidebars with the generated sidebars of the same `id`

    Parameters
    ----------
    generated
        The generated sidebars.
    overlay
        The user's sidebars: a list or one sidebar.

    Returns
    -------
    :
        The user's sidebars in their order, each merged over the generated sidebar with its
        `id`, followed by the other generated sidebars.
    """
    generated_sidebars = _as_list(generated)
    by_id = {
        sidebar_id: cast("Mapping[str, Any]", sidebar)
        for sidebar in generated_sidebars
        if (sidebar_id := _sidebar_id(sidebar)) is not None
    }
    merged: list[Any] = []
    taken: set[Any] = set()
    for sidebar in _as_list(overlay):
        sidebar = cast("Mapping[str, Any]", sidebar)
        sidebar_id = _sidebar_id(sidebar)
        base: Mapping[str, Any] = by_id.get(sidebar_id, {}) if sidebar_id is not None else {}
        if base:
            taken.add(sidebar_id)
        entry = _merge_mapping(base, sidebar)
        contents = sidebar.get("contents")
        if isinstance(contents, list):
            entry["contents"] = _splice_tree(cast("list[Any]", contents), base.get("contents"))
        merged.append(entry)
    merged.extend(s for s in generated_sidebars if _sidebar_id(s) not in taken)
    return merged


def _merge_footer(generated: Any, value: Any, attribute: Callable[[Any], Any]) -> dict[str, Any]:
    """
    Merge the user's footer slots over the generated footer

    Parameters
    ----------
    generated
        The generated footer: a mapping of slots, text for the centre slot, or `None`.
    value
        The user's footer, in the same forms.
    attribute
        Adds the Great Docs credit to a centre slot that the user sets.

    Returns
    -------
    :
        The merged slots, empty when no slot has content.
    """
    base: Mapping[str, Any] = (
        {"center": generated}
        if isinstance(generated, str)
        else cast("Mapping[str, Any]", generated or {})
    )
    slots: Mapping[str, Any] = (
        {"center": value} if isinstance(value, str) else cast("Mapping[str, Any]", value)
    )
    result = _merge_mapping(base, slots)
    if "center" in slots:
        center = attribute(result.get("center"))
        if center:
            result["center"] = center
        else:
            _ = result.pop("center", None)
    return result


def _links(value: Any) -> Iterator[str]:
    """
    Yield every link target in navigation items, sidebars or their contents

    Parameters
    ----------
    value
        A navigation item, a sidebar, or a list or mapping that holds them.

    Yields
    ------
    :
        Each `href` or `file` value, and each item given as a bare path.
    """
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in cast("list[Any]", value):
            yield from _links(item)
    elif isinstance(value, Mapping):
        mapping = cast("Mapping[str, Any]", value)
        for key, item in mapping.items():
            if key in ("href", "file") and isinstance(item, str):
                yield from _links(item)
            elif isinstance(item, (list, Mapping)):
                yield from _links(item)


def _warn_unmatched_splices(generated: Any, overlay: Any, report: Callable[[str], None]) -> None:
    """
    Warn about user sidebars that ask for generated contents no sidebar has

    Parameters
    ----------
    generated
        The generated sidebars.
    overlay
        The user's sidebars, or `None`.
    report
        Callback for the warnings.

    Returns
    -------
    :
    """
    generated_ids = {_sidebar_id(sidebar) for sidebar in _as_list(generated)} - {None}
    for sidebar in _as_list(overlay):
        sidebar_id = _sidebar_id(sidebar)
        if sidebar_id in generated_ids:
            continue
        contents = cast("Mapping[str, Any]", sidebar).get("contents")
        if CONTENTS in _links(contents):
            report(
                f'Warning: quarto.website.sidebar {sidebar_id or "(no id)"} uses "{CONTENTS}", '
                "but Great Docs generates no sidebar with that id. Known ids: "
                f"{', '.join(sorted(map(str, generated_ids))) or 'none'}."
            )


def _navigation_target(href: str) -> PurePosixPath | str:
    """
    Match source and rendered links by their published page path

    Keep links outside the site as literal URLs.
    """
    target = _local_link(href)
    if target is None:
        return href
    path = PurePosixPath(unquote(target.lstrip("/")))
    if path.is_absolute() or ".." in path.parts:
        return href
    if target.endswith("/"):
        return path / "index.html"
    if path.suffix in _PAGE_SUFFIXES:
        return path.with_suffix(".html")
    return path


def _warn_unlinked(
    generated_left: list[Any],
    generated_sidebars: Any,
    website: Mapping[str, Any],
    build_dir: Path,
    pages: PageMap,
    report: Callable[[str], None],
) -> None:
    """
    Warn when no page of a generated navigation destination remains linked

    Authored sections use their most specific published directory. Generated
    sections, such as the reference, use the original sidebar's membership.
    Standalone pages require a link to the page itself.
    """
    linked = {
        _navigation_target(href) for href in _links([website.get("navbar"), website.get("sidebar")])
    }
    sidebar_targets = [
        {_navigation_target(href) for href in _links(sidebar)}
        for sidebar in _as_list(generated_sidebars)
    ]
    directories = sorted(
        {
            PurePosixPath(root.destination.relative_to(build_dir).as_posix())
            for root in pages.roots
            if root.destination != build_dir
        },
        key=lambda path: len(path.parts),
        reverse=True,
    )

    def section(target: PurePosixPath | str) -> PurePosixPath | None:
        if isinstance(target, PurePosixPath):
            return next((root for root in directories if target.is_relative_to(root)), None)
        return None

    published_pages = {
        _navigation_target(path.relative_to(build_dir).as_posix())
        for path in pages.sources()
        if path.suffix in _PAGE_SUFFIXES
    }
    linked_sections = {
        root for target in linked & published_pages if (root := section(target)) is not None
    }
    for item in generated_left:
        if not isinstance(item, Mapping):
            continue
        link = cast("Mapping[str, Any]", item)
        href = link.get("href")
        if not isinstance(href, str):
            continue
        target = _navigation_target(href)
        if target in linked:
            continue
        root = section(target)
        if root is not None:
            if root in linked_sections:
                continue
        elif any(target in members and linked & members for members in sidebar_targets):
            continue
        report(
            f"Warning: {link.get('text', href)} ({href}) is not linked from the navbar "
            "or a sidebar because quarto.website.navbar.left replaces the generated items."
        )


def _mark_repository_icon(
    quarto_config: dict[str, Any], generated_right: list[Any], overlay: Mapping[str, Any]
) -> None:
    """
    Name the repository icon for the widget tray when the user writes navbar items

    The tray takes the first icon-only navbar item as the repository icon, which is only
    right while the navbar items are all generated.

    Parameters
    ----------
    quarto_config
        Contents of `_quarto.yml`, updated in place.
    generated_right
        The navbar's right side before the merge.
    overlay
        The user's `quarto.website` settings.

    Returns
    -------
    :
    """
    navbar = overlay.get("navbar")
    if not isinstance(navbar, Mapping) or not {"left", "right"} & set(
        cast("Mapping[str, Any]", navbar)
    ):
        return
    icon = next(
        (
            cast("dict[str, Any]", item)
            for item in generated_right
            if isinstance(item, dict) and "icon" in item and "text" not in item
        ),
        None,
    )
    merged = cast("Mapping[str, Any]", quarto_config["website"].get("navbar") or {})
    items: list[Any] = [*(merged.get("left") or []), *(merged.get("right") or [])]
    href = str(icon.get("href", "")) if icon is not None and icon in items else ""
    quarto_yml.add_include(
        quarto_config,
        "include-in-header",
        {"text": f'<meta name="{REPOSITORY_ICON_META}" content="{html.escape(href)}">'},
        marker=REPOSITORY_ICON_META,
    )
