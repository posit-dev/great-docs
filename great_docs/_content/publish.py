"""Publication of authored pages and their referenced files in the build directory"""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from yaml12 import format_yaml

from .._source_refs import source_reference_spans
from .._yaml import YamlMapping, locate_front_matter, set_front_matter_option, split_front_matter
from . import code_includes, notebooks, site_root, walk
from .naming import fix_numeric_prefix_links, published_path

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable

    from .._project.layout import Layout
    from .pages import PageMap

_PAGE_SUFFIXES = {".qmd", ".md", ".rst", ".html", ".htm", notebooks.SUFFIX}


def page(
    source: Path,
    destination: Path,
    *,
    layout: Layout,
    pages: PageMap,
    add_dates: Callable[[str, Path], str],
    strip_prefix: bool,
    show_breadcrumbs: bool,
    published: Path | None = None,
) -> YamlMapping:
    """
    Write an authored Markdown page or notebook to the build directory

    The page's code includes are expanded and its references are rewritten for its
    published path. Markdown pages gain dates unless they move to the homepage.
    Notebooks retain their cells and saved outputs.

    Parameters
    ----------
    source
        The page's source file.
    destination
        The path where the page is written.
    layout
        The project's directories.
    pages
        The published path of each authored page.
    add_dates
        A callable that adds the source page's dates and authors to its text.
    strip_prefix
        Whether the page's directory publishes names without numeric ordering prefixes.
        When true, links to missing `.qmd` pages also drop those prefixes.
    show_breadcrumbs
        Whether the page shows its breadcrumbs. When false, a page that does not set
        `bread-crumbs` gains `bread-crumbs: false`, and front matter if it has none.
    published
        The final published path if a later step moves the page from `destination`.
        References are rewritten for this path; the page is still written to
        `destination`. Dates are omitted when this path is the homepage.

    Returns
    -------
    :
        The page's front matter, without its dates.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    target = destination if published is None else published
    if source.suffix == notebooks.SUFFIX:
        notebook = notebooks.Notebook.read(source)
        front_matter = notebook.front_matter()
        notebook.publish(
            destination,
            lambda text: rebase_references(text, source, target, layout=layout, pages=pages),
        )
        return front_matter
    # Quarto doesn't read front matter after a UTF-8 BOM, so the copy drops it
    content = source.read_text(encoding="utf-8-sig")
    content = code_includes.expand(
        content,
        source.parent,
        layout,
        report_missing=lambda path: _warn_missing(source, "code include", path),
    )
    if strip_prefix:
        content = fix_numeric_prefix_links(content, source.parent)
    content = rebase_references(content, source, target, layout=layout, pages=pages)
    if not show_breadcrumbs and "bread-crumbs" not in split_front_matter(content)[0]:
        content = set_front_matter_option(content, "bread-crumbs", False)
    front_matter, _ = split_front_matter(content)
    # The page that becomes the homepage shows no dates
    if published != pages.homepage:
        content = add_dates(content, source)
    _ = destination.write_text(content, encoding="utf-8")
    return front_matter


def copy_asset(layout: Layout, source: Path, destination: Path) -> Path:
    """
    Copy a referenced file into the build directory

    Parameters
    ----------
    layout
        The project's directories.
    source
        The file to copy.
    destination
        The copy destination. An identical file at this path is kept.

    Returns
    -------
    :
        The resolved destination.

    Raises
    ------
    ValueError
        If `destination` lies outside the build directory or contains a different file.
    """
    destination = destination.resolve()
    if not destination.is_relative_to(layout.build_dir.resolve()):
        raise ValueError(f"Asset destination escapes the build directory: {destination}")
    if destination.exists():
        if not destination.is_file() or destination.read_bytes() != source.read_bytes():
            raise ValueError(f"Asset destination conflicts with an existing file: {destination}")
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        _ = shutil.copy2(source, destination)
    return destination


def copy_asset_dirs(
    layout: Layout,
    source_dir: Path,
    dest_dir: Path,
    *,
    strip_prefix: bool,
    pages: Iterable[Path],
    build_files: Collection[Path],
) -> list[str]:
    """
    Copy the asset directories at every depth below `source_dir` into the build

    Each copy replaces the previous build's copy. An asset directory keeps its own name
    and lands beside the pages of its parent directory, so the pages' relative
    references to it resolve. Copy supporting files beside notebook pages and list them
    individually as resources. This keeps the notebook pages out of the resource list.

    Parameters
    ----------
    layout
        The project's directories. Reserved directories are not searched.
    source_dir
        Root of the source tree of pages.
    dest_dir
        Build directory that mirrors `source_dir`.
    strip_prefix
        Whether to strip numeric prefixes from the names of the directories above each
        asset directory, to match the published page paths.
    pages
        The source pages. Notebooks published individually are omitted from the asset copy.
    build_files
        Resolved sources reserved for execution and staged at their own paths.

    Returns
    -------
    :
        Resource paths for assets in directories that will also contain notebook pages.
    """
    notebook_pages = {page for page in pages if page.suffix == notebooks.SUFFIX}
    resources: list[str] = []
    directories = walk.find_asset_dirs(
        source_dir, skip=layout.is_reserved_directory, page_suffixes=walk.MARKDOWN_PAGE_SUFFIXES
    )

    def ignore(directory: str, names: list[str]) -> set[str]:
        root = Path(directory)
        return {
            name
            for name in names
            if root / name in notebook_pages
            or (build_files and (root / name).resolve() in build_files)
        }

    for directory in directories:
        relative = directory.relative_to(source_dir)
        parent = published_path(relative.parent, strip_prefix=strip_prefix)
        destination = dest_dir / parent / relative.name
        if destination.exists():
            shutil.rmtree(destination)
        _ = shutil.copytree(directory, destination, ignore=ignore)
        # Resource discovery excludes directories that contain notebook pages.
        if not walk.is_asset_dir(directory):
            resources.extend(
                file.relative_to(layout.build_dir).as_posix()
                for file in sorted(destination.rglob("*"))
                if file.is_file()
            )
    return resources


def copy_directory_metadata(
    layout: Layout,
    pages: Iterable[Path],
    source_dir: Path,
    dest_dir: Path,
    *,
    strip_prefix: bool,
    report: Callable[[str], None],
) -> None:
    """
    Copy directory metadata alongside published pages

    Quarto applies directory metadata to the pages beneath it. Copy `_metadata.yml`
    and `_metadata.yaml` from `source_dir` and each ancestor directory of a page
    within that tree. Skip paths with directory names beginning with `_` or `.`,
    where Quarto renders no pages. Keep existing destination files to preserve
    metadata written by the build, and report each skipped source file.

    Parameters
    ----------
    layout
        The project's directories.
    pages
        Source pages that were copied into `dest_dir`.
    source_dir
        Root of the source tree the pages came from.
    dest_dir
        Build directory that mirrors `source_dir`.
    strip_prefix
        Whether to strip numeric prefixes from directory names to match the
        published page paths.
    report
        A callable that shows a warning for each skipped source file.

    Returns
    -------
    :
    """
    directories = {Path()}
    for page in pages:
        if page.is_relative_to(source_dir):
            directories.update(page.relative_to(source_dir).parents)

    for rel_dir in sorted(directories):
        if any(part.startswith(("_", ".")) for part in rel_dir.parts):
            continue
        dest_rel = published_path(rel_dir, strip_prefix=strip_prefix)
        for name in ("_metadata.yml", "_metadata.yaml"):
            src_file = source_dir / rel_dir / name
            if not src_file.is_file():
                continue
            dst_file = dest_dir / dest_rel / name
            if dst_file.exists():
                report(
                    f"Skipping {src_file}: the build already wrote "
                    f"{dst_file.relative_to(layout.build_dir).as_posix()}"
                )
                continue
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            _ = shutil.copy2(src_file, dst_file)


def rebase_references(
    content: str,
    source: Path,
    destination: Path,
    *,
    layout: Layout,
    pages: PageMap,
    record_root_resource: Callable[[str], None] | None = None,
) -> str:
    """
    Rewrite a page's local references relative to its published path

    A reference to another authored page points at that page's published path. A
    reference to any other local file points at a copy in the build directory: beside the
    page when the file lies in the documentation sources, otherwise under `_shared/`. A
    page's relative `bibliography` files are copied under `_shared/`. A path beginning
    with `/` names a file beside the configuration. Copy the file at its site-root
    path if the path is available and report missing files. Keep external URLs, anchors,
    queries and fragments.

    A relative include points at its original source or the published copy of an
    authored page. A project-root code include or private section fragment points to its
    original source.

    Parameters
    ----------
    content
        The page's text.
    source
        The page's source file. Relative references are resolved from its directory.
    destination
        The page's published path. Rewritten references are relative to its directory.
    layout
        The project's directories.
    pages
        The published path of each authored page.
    record_root_resource
        Receives the build paths of copied site-root resources for pages Quarto
        copies without processing their references.

    Returns
    -------
    :
        The page's text with its references rewritten.

    Raises
    ------
    ValueError
        If a copy would leave the build directory or replace a different file.
    """
    build_dir = layout.build_dir.resolve()

    def rebase(reference: str) -> str:
        url = urlsplit(reference)
        if url.scheme or url.netloc or not url.path:
            return reference
        root_reference = url.path.startswith("/")
        path = Path(unquote(url.path.lstrip("/") if root_reference else url.path))
        target = ((layout.source_dir if root_reference else source.parent) / path).resolve()
        if private := pages.build_files.get(target):
            return _relative_url(private, destination, url.query, url.fragment)
        if root_reference and (
            ".." in path.parts
            or not target.is_relative_to(layout.source_dir)
            or any(target.is_relative_to(directory) for directory in layout.generated_dirs())
        ):
            return reference
        if not target.is_file():
            if (
                root_reference
                and not url.path.endswith("/")
                and path.suffix
                and path.suffix.lower() not in _PAGE_SUFFIXES
                and site_root.find_generated(path.as_posix(), pages.generated) is None
            ):
                _warn_missing(source, "file reference", reference)
            return reference
        if target.suffix.lower() in _PAGE_SUFFIXES:
            page = pages.destination(target)
            if page is not None:
                return _relative_url(page, destination, url.query, url.fragment)
            if target.suffix.lower() != notebooks.SUFFIX:
                return reference
        if root_reference:
            generated = site_root.find_generated(path.as_posix(), pages.generated, source=target)
            # The build mirrors the source assets directory without changing its paths.
            if generated is not None and generated.path != "assets/":
                return reference
            copy = build_dir / path
        else:
            copy = (destination.parent / path).resolve()
            if not copy.is_relative_to(build_dir) or (
                layout.source_dir != layout.package_root
                and not target.is_relative_to(layout.source_dir)
            ):
                copy = _shared_destination(layout, target)
        copied = copy_asset(layout, target, copy)
        if root_reference and record_root_resource is not None:
            record_root_resource(f"/{path.as_posix()}")
        return _relative_url(copied, destination, url.query, url.fragment)

    def rebase_include(path: str) -> str:
        if path.startswith("/"):
            target = pages.private_include((build_dir / path.lstrip("/")).resolve())
            if target is None:
                if Path(path).suffix.lower() in (".md", ".qmd"):
                    return path
                target = code_includes.project_file(path, layout)
                if target is None:
                    _warn_missing(source, "code include", path)
                    return path
        else:
            target = (source.parent / path).resolve()
            if not target.is_file():
                return path
            page = pages.destination(target)
            if page is not None:
                return Path(
                    os.path.relpath(page.resolve(), destination.resolve().parent)
                ).as_posix()
        rendered = layout.rendered_path(destination)
        return Path(os.path.relpath(target, rendered.parent)).as_posix()

    html = source.suffix.lower() in {".html", ".htm"}
    spans = source_reference_spans(content, html=html)
    for start, end in reversed(spans):
        content = content[:start] + rebase(content[start:end]) + content[end:]
    if not html:
        content = code_includes.rewrite_paths(content, rebase_include)
    return _rebase_bibliography(content, source, destination, layout)


def _warn_missing(source: Path, kind: str, reference: str) -> None:
    print(f"   ⚠️  {source} refers to {kind} `{reference}`, which was not found from the site root")


def _rebase_bibliography(content: str, source: Path, destination: Path, layout: Layout) -> str:
    """
    Copy a page's bibliography files under `_shared/` and point its front matter at them

    Parameters
    ----------
    content
        The page's text.
    source
        The page's source file. Bibliography paths are resolved from its directory.
    destination
        The page's published path. Rewritten paths are relative to its directory.
    layout
        The project's directories.

    Returns
    -------
    :
        The page's text. Its front matter is rewritten only when a path changes, and only
        when `bibliography` is a string or a list of strings.
    """
    block = locate_front_matter(content)
    if block is None:
        return content
    bibliography = block.mapping.get("bibliography")
    if isinstance(bibliography, str):
        entries = [bibliography]
    elif isinstance(bibliography, list) and all(isinstance(item, str) for item in bibliography):
        entries = [str(item) for item in bibliography]
    else:
        return content

    rebased: list[str] = []
    changed = False
    for reference in entries:
        url = urlsplit(reference)
        if url.scheme or url.netloc or not url.path or reference.startswith("/"):
            rebased.append(reference)
            continue
        target = (source.parent / unquote(url.path)).resolve()
        if not target.is_file():
            rebased.append(reference)
            continue
        copied = copy_asset(layout, target, _shared_destination(layout, target))
        path = Path(os.path.relpath(copied, destination.parent)).as_posix()
        rebased.append(urlunsplit(("", "", quote(path, safe="/"), url.query, url.fragment)))
        changed = changed or path != reference

    if not changed:
        return content
    value = rebased if isinstance(bibliography, list) else rebased[0]
    front_matter = {**block.mapping.data, "bibliography": value}
    return f"---\n{format_yaml(front_matter)}\n---\n{content[block.end :]}"


def _shared_destination(layout: Layout, source: Path) -> Path:
    """
    Choose a destination under `_shared/` for a file shared by pages

    Parameters
    ----------
    layout
        The project's directories.
    source
        The resolved source path.

    Returns
    -------
    :
        The file's path relative to the package root, under `_shared/`. A file outside the
        package goes in a directory named by a hash of its path, so files with the same name
        do not collide.
    """
    if source.is_relative_to(layout.package_root):
        relative = source.relative_to(layout.package_root)
    else:
        relative = Path(hashlib.sha256(str(source).encode()).hexdigest()[:16]) / source.name
    return layout.build_dir / "_shared" / relative


def _relative_url(path: Path, page: Path, query: str, fragment: str) -> str:
    """
    Write a URL for a file relative to the page that refers to it

    Parameters
    ----------
    path
        The file.
    page
        The page that refers to it.
    query
        The query to keep.
    fragment
        The fragment to keep.

    Returns
    -------
    :
        The relative, percent-encoded URL.
    """
    relative = Path(os.path.relpath(path, page.parent)).as_posix()
    return urlunsplit(("", "", quote(relative, safe="/"), query, fragment))
