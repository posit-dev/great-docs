"""Preserve navigation links when relocating documentation sources"""

from collections.abc import Iterator
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from great_docs._yaml import YamlValue

from .content import GENERATED_REFERENCE, ConfigMapping, ConfigPath
from .model import Link, MigrationError, Move, Note, absolute_path, check_symlinks, moved_path

_NAVIGATION_PAGES = (".qmd", ".md", ".ipynb")


def _navigation_links(config: ConfigMapping) -> Iterator[tuple[ConfigPath, str]]:
    """Find link values in navbar menus, sidebar contents and footer items"""

    def walk(value: YamlValue, path: ConfigPath) -> Iterator[tuple[ConfigPath, str]]:
        if isinstance(value, list):
            for index, item in enumerate(value):
                if isinstance(item, str):
                    yield (*path, index), item
                else:
                    yield from walk(item, (*path, index))
        elif isinstance(value, dict):
            for key in ("href", "file"):
                item = value.get(key)
                if isinstance(item, str):
                    yield (*path, key), item
            for key in ("left", "right", "center", "tools", "menu", "contents"):
                yield from walk(value.get(key), (*path, key))

    quarto = config.get("quarto")
    website = quarto.get("website") if isinstance(quarto, dict) else None
    if isinstance(website, dict):
        for section in ("navbar", "sidebar", "page-footer"):
            yield from walk(website.get(section), ("quarto", "website", section))


def _navigation_source(target: Path) -> Path | None:
    check_symlinks(target)
    if target.is_file():
        return target
    if target.suffix == ".html":
        candidates = [target.with_suffix(suffix) for suffix in _NAVIGATION_PAGES]
        pages = [candidate for candidate in candidates if candidate.is_file()]
        if len(pages) == 1:
            check_symlinks(pages[0])
            return pages[0]
    return None


def rebase_navigation(
    config: ConfigMapping,
    config_path: Path,
    destination: Path,
    moves: tuple[Move, ...],
    links: list[Link],
) -> tuple[dict[ConfigPath, str], set[Path], list[Note]]:
    """
    Rebase local navigation links whose targets can be found in the migrated source tree

    Return the YAML edits, the sources they depend on and review notes for links whose
    destination cannot be established. A leading slash refers to the site root.
    """
    replacements: dict[ConfigPath, str] = {}
    inputs: set[Path] = set()
    notes: list[Note] = []
    linked = {link.target: link.path for link in links}
    for option, value in _navigation_links(config):
        name = ".".join(map(str, option))
        try:
            url = urlsplit(value)
            if url.scheme or url.netloc or url.path in {"", "/"} or value.startswith("//"):
                continue
            path = unquote(url.path).lstrip("/")
            unresolved = f"Confirm the published target for {value!r} after the move"
            if "\x00" in path:
                raise MigrationError(unresolved)
            source_path = config_path.parent / path
            check_symlinks(source_path)
            target = absolute_path(source_path)
            source = _navigation_source(target)
            if source is None:
                new_target = absolute_path(destination / path)
                if new_target.is_relative_to(destination):
                    in_place = _navigation_source(new_target)
                    if in_place is not None and moved_path(in_place, moves) == in_place:
                        inputs.add(in_place)
                        continue
                if GENERATED_REFERENCE.fullmatch(path):
                    continue
                if isinstance(option[-1], int) and target.suffix not in (
                    *_NAVIGATION_PAGES,
                    ".html",
                ):
                    continue
                raise MigrationError(unresolved)
            moved = linked.get(source) or moved_path(source, moves)
            if not moved.is_relative_to(destination):
                raise MigrationError(unresolved)
        except (ValueError, OSError, MigrationError) as error:
            notes.append(
                Note(
                    f"Review navigation link {name} in {config_path}. {error}.",
                    category="Navigation Links to Verify",
                    path=config_path,
                )
            )
            continue
        inputs.add(source)
        if source != target:
            moved = moved.with_suffix(target.suffix)
        if moved == absolute_path(destination / path):
            continue
        rebased = moved.relative_to(destination).as_posix()
        if url.path.startswith("/"):
            rebased = "/" + rebased
        safe = "/ " if " " in url.path else "/"
        replacements[option] = urlunsplit(
            ("", "", quote(rebased, safe=safe), url.query, url.fragment)
        )
    return replacements, inputs, notes
