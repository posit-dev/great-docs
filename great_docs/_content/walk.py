"""File discovery under a documentation source directory"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from pathlib import Path

from .notebooks import SUFFIX as NOTEBOOK_SUFFIX

MARKDOWN_PAGE_SUFFIXES = (".qmd", ".md")
_PAGE_SUFFIXES = (*MARKDOWN_PAGE_SUFFIXES, NOTEBOOK_SUFFIX)

# Directories in a root-layout project that hold no documentation pages but
# may contain `.qmd` files or other files resembling documentation sources
# (virtual environments, installed packages and test fixtures)
NON_DOC_DIRS = frozenset(
    {"__pycache__", "node_modules", "site-packages", "build", "dist", "tests", "test"}
)


def find_files(
    root: Path,
    suffix: str,
    *,
    skip: Iterable[Path] = (),
    prune_non_doc: bool,
) -> list[Path]:
    """
    Find the files under `root` whose names end with `suffix`

    Hidden directories are never searched.

    Parameters
    ----------
    root
        Directory to search.
    suffix
        Filename suffix to match, such as `.qmd`.
    skip
        Directories to exclude with all their contents, such as the build output.
    prune_non_doc
        Whether to exclude directories without documentation when the source directory
        is the package root: those named in `NON_DOC_DIRS`, `*.egg-info` directories
        and virtual environments.

    Returns
    -------
    :
        The matching files in sorted path order.
    """
    skipped = [d.resolve() for d in skip]
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        # Prune in place so `os.walk` never descends into these directories
        dirnames[:] = [
            d
            for d in dirnames
            if not d.startswith(".")
            and not (
                prune_non_doc
                and (
                    d in NON_DOC_DIRS
                    or d.endswith(".egg-info")
                    or (current / d / "pyvenv.cfg").exists()
                )
            )
            and not any((current / d).resolve().is_relative_to(s) for s in skipped)
        ]
        found.extend(current / name for name in filenames if name.endswith(suffix))
    return sorted(found)


def is_asset_dir(directory: Path, *, page_suffixes: tuple[str, ...] = _PAGE_SUFFIXES) -> bool:
    """
    Decide whether a directory holds supporting files rather than pages

    Asset directories are copied whole rather than published as pages. A directory
    qualifies if its name starts with `_` or it contains no pages at any depth.
    The `_` prefix lets authors keep `.qmd` snippets for `code-include` alongside
    images and data.

    Parameters
    ----------
    directory
        The directory to classify.
    page_suffixes
        The suffixes that classify a file as a page.

    Returns
    -------
    :
        Whether the directory is an asset directory.
    """
    if directory.name.startswith("_"):
        return True
    return not any(f.suffix in page_suffixes and f.is_file() for f in directory.rglob("*"))


def find_asset_dirs(
    root: Path,
    *,
    skip: Callable[[Path], bool] | None = None,
    page_suffixes: tuple[str, ...] = _PAGE_SUFFIXES,
) -> list[Path]:
    """
    Find the asset directories at every depth below `root`

    The search descends into directories of pages and stops at each asset directory,
    because an asset directory is copied whole.

    Parameters
    ----------
    root
        A directory of pages.
    skip
        Whether to exclude a directory with all its contents, such as the build directory.
    page_suffixes
        The suffixes that classify a file as a page.

    Returns
    -------
    :
        The asset directories in sorted path order.
    """
    found: list[Path] = []
    for item in sorted(root.iterdir()):
        if not item.is_dir() or (skip is not None and skip(item)):
            continue
        if is_asset_dir(item, page_suffixes=page_suffixes):
            found.append(item)
        else:
            found.extend(find_asset_dirs(item, skip=skip, page_suffixes=page_suffixes))
    return found
