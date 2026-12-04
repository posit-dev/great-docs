"""Authored redirects at a Quarto website's root"""

from __future__ import annotations

import posixpath
from fnmatch import fnmatchcase
from functools import partial
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlsplit

from ..._content import notebooks
from ..._content.homepage import INDEX_NAMES
from ..._content.naming import is_private_path
from ..._source_refs import source_reference_spans
from ..._yaml import split_front_matter
from ..quarto_yml import RENDER_GLOBS
from ..website_overlay import map_links

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from pathlib import Path

    from ..._project.layout import Layout
    from ...config import Config


def preserve_root_alias(
    build_dir: Path,
    quarto_config: dict[str, Any],
    config: Config,
    layout: Layout,
    *,
    warn: Callable[[str], None],
) -> str | None:
    """
    Leave the site root to a single published page's alias

    A project with an authored index or `homepage: user_guide` keeps its explicit
    homepage. If different pages request the root, keep the homepage and report the
    conflicting targets. Quarto writes the redirect from the published page.

    Parameters
    ----------
    build_dir
        The prepared Quarto project, with its actual page paths.
    quarto_config
        The project's final render exclusions.
    config
        The documentation configuration.
    layout
        The project directories, including the source of any authored index page.
    warn
        A callback for competing claims to the homepage.

    Returns
    -------
    :
        The published source path Quarto will redirect to when the generated
        homepage yields, or `None` when the homepage stays in place.
    """
    homepage = build_dir / "index.qmd"
    staged_index = next(
        (name for name in INDEX_NAMES if name != homepage.name and (build_dir / name).is_file()),
        None,
    )
    if not homepage.is_file() and staged_index is None:
        return None

    pages = list(_rendered_sources(build_dir, quarto_config))
    targets = root_alias_sources(build_dir, pages)
    if not targets:
        return None

    names = ", ".join(f"`{target}`" for target in targets)
    if config.homepage == "user_guide":
        explicit_homepage = "`homepage: user_guide`"
    else:
        explicit = staged_index or next(
            (name for name in INDEX_NAMES if (layout.source_dir / name).is_file()), None
        )
        explicit_homepage = f"`{explicit}`" if explicit else None
    if explicit_homepage is not None:
        warn(
            f"Root alias in {names} conflicts with the homepage selected by {explicit_homepage}. "
            "Remove the root alias to keep the homepage, or remove the explicit homepage to use "
            "the redirect."
        )
    elif len(targets) > 1:
        warn(
            f"Pages {names} all request a root alias. "
            "Remove all but one root alias to use a redirect in place of the generated homepage."
        )
    else:
        _rebase_homepage_links(build_dir, pages, quarto_config)
        homepage.unlink()
        return targets[0]
    return None


def root_alias_sources(build_dir: Path, pages: Iterable[Path]) -> list[str]:
    """
    Find the published sources that declare an alias to the root URL

    Parameters
    ----------
    build_dir
        The prepared Quarto project.
    pages
        The staged files eligible for rendering.

    Returns
    -------
    :
        Claiming pages relative to the project directory, in path order.
    """
    return sorted(
        path.relative_to(build_dir).as_posix()
        for path in pages
        if _claims_root_alias(path, build_dir)
    )


def _rendered_sources(build_dir: Path, quarto_config: dict[str, Any]) -> Iterator[Path]:
    """Yield the staged pages that can declare or link to a root alias"""
    render = quarto_config.get("project", {}).get("render", [])
    excludes = [item[1:] for item in render if isinstance(item, str) and item.startswith("!")]
    render_dirs = [
        PurePosixPath(item)
        for item in render
        if isinstance(item, str) and item.endswith("/") and not item.startswith("!")
    ]
    suffixes = {PurePosixPath(pattern).suffix for pattern in RENDER_GLOBS}
    for path in build_dir.rglob("*"):
        relative = path.relative_to(build_dir)
        published = relative.as_posix()
        if path.suffix not in suffixes or not path.is_file() or published in INDEX_NAMES:
            continue
        if is_private_path(relative) and not any(
            relative.is_relative_to(directory)
            and not is_private_path(relative.relative_to(directory))
            for directory in render_dirs
        ):
            continue
        if any(fnmatchcase(published, exclude) for exclude in excludes):
            continue
        yield path


def _claims_root_alias(path: Path, build_dir: Path) -> bool:
    """Check whether the page declares an unfragmented alias for the site root"""
    if path.suffix == notebooks.SUFFIX:
        front_matter = notebooks.Notebook.read(path).front_matter()
    else:
        text = path.read_text(encoding="utf-8")
        if "aliases" not in text:
            return False
        front_matter, _ = split_front_matter(text)
    directory = path.relative_to(build_dir).parent.as_posix()
    return any(
        _redirects_site_root(alias, directory)
        for alias in front_matter.sequence("aliases")
        if isinstance(alias, str)
    )


def _rebase_homepage_links(
    build_dir: Path, pages: list[Path], quarto_config: dict[str, Any]
) -> None:
    """Point links to the homepage's HTML address when Quarto writes it as a redirect"""
    for path in pages:
        directory = path.relative_to(build_dir).parent.as_posix()
        rebase = partial(_rebase_homepage_link, page_directory=directory)
        if path.suffix == notebooks.SUFFIX:
            notebook = notebooks.Notebook.read(path)
            notebook.publish(path, lambda text: _rewrite_homepage_links(text, rebase))
        else:
            text = path.read_text(encoding="utf-8")
            rewritten = _rewrite_homepage_links(text, rebase)
            if rewritten != text:
                _ = path.write_text(rewritten, encoding="utf-8")

    website = quarto_config.get("website", {})
    for option in ("navbar", "sidebar", "page-footer"):
        if option in website:
            website[option] = map_links(
                website[option], partial(_rebase_homepage_link, page_directory=".")
            )


def _rewrite_homepage_links(text: str, rebase: Callable[[str], str]) -> str:
    """Rewrite link destinations while preserving the surrounding page text"""
    for start, end in reversed(source_reference_spans(text)):
        href = text[start:end]
        target = rebase(href)
        if target != href:
            text = text[:start] + target + text[end:]
    return text


def _rebase_homepage_link(href: str, *, page_directory: str) -> str:
    """Translate a link to the generated homepage source into a link to the redirect"""
    try:
        url = urlsplit(href)
    except ValueError:
        return href
    if url.scheme or url.netloc or not url.path:
        return href
    path = unquote(url.path)
    rooted = path.startswith("/")
    resolved = posixpath.normpath(
        path.lstrip("/") if rooted else posixpath.join(page_directory, path)
    )
    if resolved != "index.qmd":
        return href
    target = "/index.html" if rooted else posixpath.relpath("index.html", page_directory)
    source = href.partition("?")[0].partition("#")[0]
    return target + href[len(source) :]


def _redirects_site_root(alias: str, page_directory: str) -> bool:
    href, _, fragment = alias.partition("#")
    if fragment:
        return False
    if href.endswith("/") or not PurePosixPath(href).suffix:
        href = f"{href.rstrip('/')}/index.html"
    if href.startswith("/"):
        target = posixpath.normpath(href.lstrip("/"))
    else:
        target = posixpath.normpath(posixpath.join(page_directory, href))
    return target == "index.html"
