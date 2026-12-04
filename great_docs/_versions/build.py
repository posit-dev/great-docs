from __future__ import annotations

import copy
import json
import os
import re
import re as _re
import shutil
import subprocess
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from great_docs._build import quarto
from great_docs._build.freeze import write_page_metadata
from great_docs._build.ownership import (
    is_great_docs_build_dir,
    record_site_ownership,
    validate_build_dir,
    validate_layout_outputs,
    validate_site_dir,
    validate_tree_symlinks,
)
from great_docs._content.naming import is_private_path
from great_docs._content.pages import section_destination
from great_docs._subprocess import TEXT_MODE_KWARGS
from great_docs._versions.model import (
    VersionEntry,
    build_version_map,
    evaluate_version_expr,
    get_latest_version,
    is_page_upcoming,
    is_page_upcoming_for_version,
    page_matches_version,
    parse_versions_config,
    process_version_fences,
    version_url_segment,
)
from great_docs._website import page_status, quarto_yml
from great_docs._website.homepage import aliases as homepage_aliases
from great_docs._website.navigation import shared_sidebar

if TYPE_CHECKING:
    from great_docs._api_evolution.model import ApiSnapshot
    from great_docs._interlinks import AliasClaims
    from great_docs._interlinks.sphinx_inventory import InventoryEntry
    from great_docs._project.layout import Layout
    from great_docs._versions.model import BadgeExpiry
    from great_docs._website.seo.structured_data import StructuredData
    from great_docs.config import Config

# ---------------------------------------------------------------------------
# Stage 1: Preprocess — create version-specific build directories
# ---------------------------------------------------------------------------


_UNSAFE_TAG_CHARS = re.compile(r"[^A-Za-z0-9._-]")
_PAGE_SUFFIXES = (".qmd", ".md", ".ipynb")


def _safe_tag_dirname(tag: str) -> str:
    """Return `tag` with unsafe directory-name characters replaced by `-`"""
    return _UNSAFE_TAG_CHARS.sub("-", tag)


def _version_build_dir(
    source_dir: Path, entry: VersionEntry, latest_tag: str, layout: Layout | None = None
) -> Path:
    """
    Return the Quarto project directory for a version

    The latest version uses `source_dir`. Each historical version uses a
    sibling directory. This keeps every version at the same depth below the
    project root, so relative paths resolve consistently with or without a
    `versions:` block.

    Parameters
    ----------
    source_dir
        Build directory for the latest version.
    entry
        Version to locate.
    latest_tag
        The tag of the latest version.

    Returns
    -------
    :
        Quarto project directory for the version.
    """
    if layout is not None:
        return layout.build_dir_for(entry.tag, latest_tag)
    if entry.tag == latest_tag:
        return source_dir
    return source_dir.parent / f"{source_dir.name}-{_safe_tag_dirname(entry.tag)}"


def check_build_dir_collisions(
    source_dir: Path,
    targets: list[VersionEntry],
    latest_tag: str,
    layout: Layout | None = None,
) -> None:
    """
    Reject version tags with conflicting build directories or published URLs

    Sanitising directory names can map distinct tags, such as `release/1.0`
    and `release-1.0`, to one directory. Building both would publish one
    version's pages under the other version's tag.

    Parameters
    ----------
    source_dir
        Build directory for the latest version.
    targets
        Versions to build.
    latest_tag
        The tag of the latest version.

    Raises
    ------
    ValueError
        If tags have conflicting or unsafe build or URL paths.
    """
    seen: dict[Path, str] = {}
    segments: dict[str, str] = {}
    for entry in targets:
        segment = version_url_segment(entry.tag)
        if segment in segments:
            raise ValueError(
                f"Version tags {segments[segment]!r} and {entry.tag!r} both map to "
                f"URL segment {segment!r}. Rename one of the tags."
            )
        if not segment or any(part in {"", ".", ".."} for part in segment.split("/")):
            raise ValueError(f"Version tag {entry.tag!r} has an unsafe URL path")
        segments[segment] = entry.tag
        ver_dir = _version_build_dir(source_dir, entry, latest_tag, layout)
        if ver_dir in seen:
            raise ValueError(
                f"Version tags {seen[ver_dir]!r} and {entry.tag!r} both map to "
                f"build directory {ver_dir.name!r}. Rename one of the tags."
            )
        seen[ver_dir] = entry.tag


def _clean_stale_version_dirs(source_dir: Path, layout: Layout | None = None) -> list[str]:
    """
    Remove version build directories left behind by earlier builds

    Remove only directories whose `_quarto.yml` contains the Great Docs
    marker. Keep and report matching directories that may contain user files.

    Parameters
    ----------
    source_dir
        Build directory for the latest version. Matching sibling directories
        are cleanup candidates.

    Returns
    -------
    :
        Warnings for matching directories retained because they lacked the marker.
    """
    warnings: list[str] = []
    pattern = "*" if layout and layout.source_dir != layout.package_root else f"{source_dir.name}-*"
    for candidate in sorted(source_dir.parent.glob(pattern)):
        if candidate == source_dir:
            continue
        if not candidate.is_dir() or candidate.is_symlink():
            continue
        if is_great_docs_build_dir(candidate):
            validate_tree_symlinks(candidate)
            shutil.rmtree(candidate)
        else:
            warnings.append(
                f"Kept {candidate.name}/ because it does not contain a Great Docs-generated "
                f"_quarto.yml. Delete it manually if it is a leftover build directory."
            )
    return warnings


def _collect_qmd_files(source_dir: Path) -> list[Path]:
    """Recursively collect all .qmd and .md files under *source_dir*."""
    files: list[Path] = []
    for ext in ("*.qmd", "*.md"):
        files.extend(source_dir.rglob(ext))
    return sorted(files)


_FRONTMATTER_VALUE_RE = _re.compile(r"^---\s*\n(.*?)\n---\s*\n", _re.DOTALL)


def _extract_frontmatter_value(content: str, key: str) -> str | None:
    """Extract a scalar value for *key* from YAML frontmatter, or `None`."""
    m = _FRONTMATTER_VALUE_RE.match(content)
    if not m:
        return None
    fm = m.group(1)
    # Simple line-based extraction that handles `key: value` and `key: "value"`
    pattern = _re.compile(rf"^{_re.escape(key)}\s*:\s*(.+)$", _re.MULTILINE)
    km = pattern.search(fm)
    if not km:
        return None
    val = km.group(1).strip().strip('"').strip("'")
    return val


def _inject_upcoming_status(content: str) -> str:
    """Inject `status: upcoming` into YAML frontmatter if no status is already set.

    Used only for pages scoped exclusively to prerelease versions that have no explicit status.
    Pages with an existing status (e.g. `experimental`) keep their status and the upcoming indicator
    renders independently.
    """
    m = _FRONTMATTER_VALUE_RE.match(content)
    if not m:
        return content
    fm = m.group(1)
    if _re.search(r"^status\s*:", fm, _re.MULTILINE):
        return content
    new_fm = fm + "\nstatus: upcoming"
    return content[: m.start(1)] + new_fm + content[m.end(1) :]


def _update_page_status_json(dest_dir: Path, upcoming_pages: list[tuple[str, str | None]]) -> None:
    """Update `_page_status.json` in the per-version build dir with upcoming page data.

    Upcoming pages are stored in a separate `upcoming_pages` key so they render independently from
    the regular `page_statuses` (which tracks status like `experimental`, `new`, etc.).

    Parameters
    ----------
    dest_dir
        Per-version build directory containing the JSON file.
    upcoming_pages
        List of `(page_href, version)` tuples. *version* is the upcoming version string (e.g.,
        `"0.8"`) or None if inferred from version scoping.
    """
    status_path = dest_dir / "_page_status.json"
    if not status_path.exists():
        return
    try:
        data = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return

    upcoming_map = data.get("upcoming_pages", {})
    for page_href, version in upcoming_pages:
        qmd_href = page_href.replace(".html", ".qmd")
        upcoming_map[qmd_href] = version or True

    data["upcoming_pages"] = upcoming_map
    status_path.write_text(json.dumps(data), encoding="utf-8")


def _add_upcoming_status_data(quarto_config: dict[str, Any], dest_dir: Path) -> None:
    """
    Add the version's upcoming badge data to its Quarto configuration

    Parameters
    ----------
    quarto_config
        The version's Quarto configuration, changed in place.
    dest_dir
        Quarto project directory for the version, whose `_page_status.json`
        lists the upcoming pages.

    Returns
    -------
    :
    """
    status_path = dest_dir / "_page_status.json"
    if not status_path.exists():
        return
    try:
        data = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    upcoming = data.get("upcoming_pages")
    if not upcoming:
        return
    page_status.add_upcoming(quarto_config, upcoming)


def _reference_dir(config: Config | None) -> str:
    """
    Read the reference directory, which a build without a configuration leaves at `reference`

    Parameters
    ----------
    config
        The project configuration, or `None`.

    Returns
    -------
    :
        The directory of the API, CLI and MCP references.
    """
    return config.reference_output if config is not None else "reference"


def _is_private_page(path: Path, reference_dir: Path) -> bool:
    """Identify paths that stay private after an explicit reference directory is enabled"""
    if path.is_relative_to(reference_dir):
        return is_private_path(path.relative_to(reference_dir))
    return path.parts[0].startswith("_")


def _prune_cli_pages(
    dest_dir: Path, snap: object, *, quarto_config: dict[str, Any], reference_dir: str
) -> None:
    """
    Remove CLI reference pages for commands absent from the snapshot

    The main build uses the currently installed CLI. For an older version,
    remove pages for commands that did not exist in that release. Update the
    CLI index's embedded help text and the configuration's CLI sidebar to
    list only commands in the snapshot.

    Parameters
    ----------
    dest_dir
        Quarto project directory for the version.
    snap
        Snapshot describing the version's CLI commands.
    quarto_config
        The version's Quarto configuration, changed in place.
    reference_dir
        The directory of the API, CLI and MCP references.

    Returns
    -------
    :
    """
    cli_ref_dir = dest_dir / reference_dir / "cli"
    if not cli_ref_dir.is_dir():
        return

    cli_commands = getattr(snap, "cli_commands", None)
    if cli_commands is None:
        return

    # Build the set of valid command file stems from the snapshot.
    # CliCommandInfo.subcommands holds the actual commands; the index page maps to `index.qmd`
    # and the root command's own page maps to the entry point's safe name.
    valid_stems: set[str] = {"index"}
    entry_name = getattr(cli_commands, "name", "") or ""
    if entry_name:
        valid_stems.add(entry_name.replace("-", "_"))
    for sub in getattr(cli_commands, "subcommands", []):
        # Click command names use hyphens; file stems use underscores
        valid_stems.add(sub.name.replace("-", "_"))

    # Remove QMD files for commands not present at this version
    for qmd_file in list(cli_ref_dir.iterdir()):
        if qmd_file.suffix not in (".qmd", ".md"):
            continue
        if qmd_file.stem not in valid_stems:
            qmd_file.unlink()

    # Rewrite the index.qmd to remove stale commands from the listing
    index_qmd = cli_ref_dir / "index.qmd"
    if index_qmd.exists():
        _rewrite_cli_index(index_qmd, valid_stems)

    _prune_quarto_cli_sidebar(quarto_config, valid_stems, reference_dir)


def _rewrite_cli_index(index_qmd: Path, valid_stems: set[str]) -> None:
    """Remove command entries for non-existent commands from the CLI index listing.

    The index is a definition list of ``[name](href){...}`` entries. An entry is kept when the
    first path component of its href (e.g. ``init`` from ``init.qmd``, or ``skill`` from
    ``skill/install.qmd``) is a valid command stem at this version. Dropping an entry also drops
    its ``:   description`` line and the trailing blank line.
    """
    content = index_qmd.read_text(encoding="utf-8")
    lines = content.split("\n")
    entry_re = re.compile(r"^\[[^\]]+\]\((?P<href>[^)]+)\)\{")

    new_lines: list[str] = []
    i = 0
    n = len(lines)
    while i < n:
        match = entry_re.match(lines[i].strip())
        if match:
            stem = match.group("href").split("/")[0]
            if stem.endswith(".qmd"):
                stem = stem[:-4]
            elif stem.endswith(".md"):
                stem = stem[:-3]

            if stem in valid_stems:
                new_lines.append(lines[i])
                i += 1
            else:
                # Skip the link line, its ":   description" line, and one trailing blank line.
                i += 1
                if i < n and lines[i].lstrip().startswith(":"):
                    i += 1
                if i < n and not lines[i].strip():
                    i += 1
            continue

        new_lines.append(lines[i])
        i += 1

    index_qmd.write_text("\n".join(new_lines), encoding="utf-8")


def _prune_quarto_cli_sidebar(
    quarto_config: dict[str, Any], valid_stems: set[str], reference_dir: str
) -> None:
    """
    Remove CLI sidebar entries for commands the version lacks

    Parameters
    ----------
    quarto_config
        The version's Quarto configuration, changed in place.
    valid_stems
        File stems of the command pages to keep.
    reference_dir
        The directory of the API, CLI and MCP references.

    Returns
    -------
    :
    """
    for sidebar in quarto_config.get("website", {}).get("sidebar", []):
        if sidebar.get("id") != "cli-reference":
            continue
        contents = sidebar.get("contents", [])
        kept = [
            item
            for item in contents
            if not (isinstance(item, str) and item.startswith(f"{reference_dir}/cli/"))
            or Path(item).stem in valid_stems
        ]
        if kept != contents:
            sidebar["contents"] = kept
        break


def _prune_missing_sidebar_pages(quarto_config: dict[str, Any], dest_dir: Path) -> None:
    """
    Remove sidebar entries whose pages are missing from the version

    Version scoping can delete page sources still listed in the sidebars.
    Quarto displays these entries as raw paths instead of links. Remove the
    entries and any sections left empty.

    Parameters
    ----------
    quarto_config
        The version's Quarto configuration, changed in place.
    dest_dir
        Quarto project directory for the version.

    Returns
    -------
    :
    """
    for sidebar in quarto_config.get("website", {}).get("sidebar", []):
        pruned = _prune_sidebar_contents(sidebar.get("contents", []), dest_dir)
        if pruned != sidebar.get("contents", []):
            sidebar["contents"] = pruned


def _prune_sidebar_contents(contents: list, dest_dir: Path) -> list:
    """
    Remove sidebar links to missing local page sources and any empty groups
    """
    result = []
    for item in contents:
        if isinstance(item, dict) and "section" in item:
            inner = _prune_sidebar_contents(item.get("contents", []), dest_dir)
            if inner:
                result.append({**item, "contents": inner})
            continue
        href = item.get("href") if isinstance(item, dict) else item
        if isinstance(href, str) and _missing_sidebar_page(href, dest_dir):
            continue
        result.append(item)
    return result


def _missing_sidebar_page(href: str, dest_dir: Path) -> bool:
    """
    Check whether a local link names a page source missing from this version
    """
    target = href.split("#", 1)[0].split("?", 1)[0]
    if not target.endswith(_PAGE_SUFFIXES) or target.startswith("//"):
        return False
    if ":" in target.split("/", 1)[0]:
        return False
    return not (dest_dir / target.lstrip("/")).exists()


def _prune_cli_pages_for_version(
    dest_dir: Path,
    project_root: Path,
    entry: VersionEntry,
    config: Config | None = None,
    *,
    quarto_config: dict[str, Any],
) -> None:
    """
    Load a version's cached snapshot and remove obsolete CLI pages

    The pruning is skipped when the cache cannot be read, is not JSON or
    lacks a snapshot's required keys, or when a page cannot be removed or
    rewritten. Other errors stop the build.

    Parameters
    ----------
    dest_dir
        The version's build directory.
    project_root
        Project root (git repo root).
    entry
        The version entry with `git_ref` set.
    config
        Optional project configuration. Selects the snapshot cache location and the
        reference directory; defaults to `project_root / ".great-docs-cache"` and
        `reference` when omitted.
    quarto_config
        The version's Quarto configuration, changed in place to remove CLI
        sidebar entries for pruned pages.

    Returns
    -------
    :
    """
    git_ref = entry.git_ref
    if not git_ref:
        return

    cache_dir = config.cache_dir if config is not None else project_root / ".great-docs-cache"
    cache_path = _snapshot_cache_path(cache_dir, git_ref)
    if not cache_path.exists():
        return

    from great_docs._api_evolution.model import ApiSnapshot

    try:
        snap = ApiSnapshot.load(cache_path)
        _prune_cli_pages(
            dest_dir, snap, quarto_config=quarto_config, reference_dir=_reference_dir(config)
        )
    except (OSError, ValueError, KeyError):
        pass


def preprocess_version(
    source_dir: Path,
    dest_dir: Path,
    entry: VersionEntry,
    all_versions: list[VersionEntry],
    project_root: Path | None = None,
    section_configs: list[dict] | None = None,
    badge_expiry: "BadgeExpiry | None" = None,
    config: Config | None = None,
    *,
    layout: Layout,
    quarto_config: dict[str, Any],
    documented_symbols: Callable[[str], list[str]] | None = None,
) -> list[str]:
    """
    Prepare the documentation source for one version

    Copy `source_dir` to `dest_dir` unless they are the same directory. Then:

    1. Remove pages whose front matter excludes the version.
    2. Remove pages and notebooks in sections whose configuration excludes
       the version, along with their navbar links.
    3. Process version fences in the remaining `.qmd` files.
    4. Expand version badges and callouts.
    5. Generate API reference pages from a configured snapshot, and rebuild
       the inventory and interlinks index to match them.
    6. Generate API reference pages from a configured Git tag, and rebuild
       the inventory and interlinks index to match them.

    Parameters
    ----------
    source_dir
        Prepared documentation tree before version-specific filtering.
    dest_dir
        Quarto project directory for the version. When it equals `source_dir`,
        prepare the latest version in place.
    entry
        Version to prepare.
    all_versions
        All configured versions in display order.
    project_root
        Project root used to resolve snapshot paths.
    section_configs
        Section configuration entries from `great-docs.yml`.
    badge_expiry
        Default expiry policy for `new` badges.
    config
        Project configuration, forwarded to steps 5 and 6 for rebuilding the
        inventory and interlinks index. Skipped for a version that keeps the
        live inventory when omitted.
    layout
        Resolved project paths used to locate sections in the build tree.
    quarto_config
        The version's Quarto configuration. Changed in place to drop navbar
        links to removed sections and sidebar entries for removed reference
        and CLI pages.
    documented_symbols
        Callable that returns the working tree's documented reference page
        stems for a project name; used in step 6. If omitted or it returns no
        stems, a new snapshot contains only the package's top-level exports.

    Returns
    -------
    :
        HTML paths for retained Markdown sources relative to `dest_dir`.
    """
    # Build a set of directories excluded by section-level version scoping
    excluded_dirs = _compute_excluded_section_dirs(entry.tag, all_versions, section_configs, layout)

    # The latest version uses `source_dir` directly; only historical versions
    # need a copy.
    if dest_dir.resolve() != source_dir.resolve():
        if dest_dir.exists():
            shutil.rmtree(dest_dir)
        shutil.copytree(source_dir, dest_dir, dirs_exist_ok=False)

    included_pages: list[str] = []
    upcoming_pages: list[tuple[str, str | None]] = []
    reference_dir = Path(_reference_dir(config))

    page_files = sorted([*_collect_qmd_files(dest_dir), *dest_dir.rglob("*.ipynb")])
    for page_file in page_files:
        rel = page_file.relative_to(dest_dir)

        if _is_private_page(rel, reference_dir):
            continue

        # 0. Section-level version scoping
        if _in_excluded_section(rel, excluded_dirs):
            page_file.unlink()
            continue

        if rel.suffix == ".ipynb":
            continue

        content = page_file.read_text(encoding="utf-8", errors="replace")

        # 1. Page-level version scoping
        if not page_matches_version(content, entry.tag, all_versions):
            page_file.unlink()
            continue

        # 2. Process version fences
        processed = process_version_fences(content, entry.tag, all_versions)

        # 3. Detect upcoming pages (independent of status: badge).
        #    Two mechanisms: (a) page scoped exclusively to prerelease versions,
        #    (b) page has `upcoming: "0.8"` and current build is older than 0.8.
        is_upcoming = False
        upcoming_val: str | None = None
        if is_page_upcoming(content, all_versions):
            is_upcoming = True
            # For pages with no existing status, inject status: upcoming
            processed = _inject_upcoming_status(processed)
        else:
            upcoming_val = _extract_frontmatter_value(content, "upcoming")
            if upcoming_val and is_page_upcoming_for_version(upcoming_val, entry.tag, all_versions):
                is_upcoming = True

        if is_upcoming:
            page_href = str(rel).replace(".qmd", ".html").replace(".md", ".html")
            upcoming_pages.append((page_href, upcoming_val))

        if processed != content:
            page_file.write_text(processed, encoding="utf-8")

        # Track included page (convert .qmd → .html for the manifest)
        html_rel = str(rel).replace(".qmd", ".html").replace(".md", ".html")
        included_pages.append(html_rel)

    _prune_excluded_section_navbar(quarto_config, excluded_dirs)

    # 3. Strategy A: regenerate API reference from snapshot if configured
    if entry.api_snapshot and project_root:
        snap_path = project_root / entry.api_snapshot
        if snap_path.exists():
            api_pages = _rebuild_api_from_snapshot(
                dest_dir, snap_path, entry, config, quarto_config=quarto_config
            )
            included_pages.extend(api_pages)

    # 4. Strategy B: git-ref introspection with caching
    elif entry.git_ref and project_root:
        api_pages = _rebuild_api_from_git_ref(
            dest_dir,
            project_root,
            entry,
            config,
            quarto_config=quarto_config,
            documented_symbols=documented_symbols,
        )
        included_pages.extend(api_pages)

    # 5. Prune CLI pages that don't exist at this version
    if entry.git_ref and project_root:
        _prune_cli_pages_for_version(
            dest_dir, project_root, entry, config, quarto_config=quarto_config
        )

    # 6. Expand inline [version-badge] markers and version callouts
    for qmd_file in _collect_qmd_files(dest_dir):
        content = qmd_file.read_text(encoding="utf-8", errors="replace")

        # Per-page new-is-old override
        page_expiry = badge_expiry
        page_override = _extract_frontmatter_value(content, "new-is-old")
        if page_override is not None:
            from great_docs._versions.model import parse_badge_expiry

            page_expiry = parse_badge_expiry(page_override)

        updated = expand_version_badges(content, entry, all_versions, page_expiry)
        updated = expand_version_callouts(updated, entry)
        if updated != content:
            qmd_file.write_text(updated, encoding="utf-8")

    # 7. Update _page_status.json with upcoming pages for this version
    if upcoming_pages:
        _update_page_status_json(dest_dir, upcoming_pages)

    # Historical API rebuilding can remove pages collected before introspection.
    return [
        page
        for page in dict.fromkeys(included_pages)
        if any((dest_dir / page).with_suffix(suffix).is_file() for suffix in (".qmd", ".md"))
    ]


def _compute_excluded_section_dirs(
    target_tag: str,
    all_versions: list[VersionEntry],
    section_configs: list[dict] | None,
    layout: Layout,
) -> set[Path]:
    """
    Locate section directories excluded from the target version

    Exclude sections whose non-empty `versions` value does not match
    `target_tag`. As in page front matter, the value can be a tag, a version
    expression such as `">=0.5"`, or a list of either. Resolve published paths
    so nested and slugged directories match the pages in the build tree.

    Parameters
    ----------
    target_tag
        Version tag to check against each section's `versions` value.
    all_versions
        Configured versions in display order, used to evaluate version expressions.
    section_configs
        Entries from the `sections` setting.
    layout
        Resolved project paths used to locate sections in the build tree.

    Returns
    -------
    :
        Published section directories relative to the build directory.
    """
    if not section_configs:
        return set()

    excluded: set[Path] = set()
    for section in section_configs:
        # The section reader reports and skips entries that are not mappings
        if not isinstance(section, dict):
            continue
        section_versions = section.get("versions")
        if not section_versions:
            continue
        if not isinstance(section_versions, list):
            section_versions = [section_versions]
        # Use the same expression syntax as page front matter.
        expr = ",".join(str(item) for item in section_versions)
        if evaluate_version_expr(expr, target_tag, all_versions):
            continue
        destination = section_destination(layout, section)
        if destination is not None:
            excluded.add(destination.relative_to(layout.build_dir.resolve()))

    return excluded


def _in_excluded_section(rel_path: Path, excluded_dirs: set[Path]) -> bool:
    """
    Check whether a path lies within an excluded section directory

    Both the file path and section directories are relative to the build directory.
    """
    return any(rel_path.is_relative_to(directory) for directory in excluded_dirs)


def _prune_excluded_section_navbar(quarto_config: dict[str, Any], excluded_dirs: set[Path]) -> None:
    """
    Remove navbar links into excluded section directories

    Remove matching links from both sides of the navbar and from nested
    menus. Remove menus that become empty.

    Parameters
    ----------
    quarto_config
        The version's Quarto configuration, changed in place.
    excluded_dirs
        Published section directories relative to the version's project
        directory.

    Returns
    -------
    :
    """
    if not excluded_dirs:
        return

    navbar = quarto_config.get("website", {}).get("navbar")
    if not isinstance(navbar, dict):
        return

    for side in ("left", "right"):
        items = navbar.get(side)
        if isinstance(items, list):
            kept = _prune_navbar_items(items, excluded_dirs)
            if kept != items:
                navbar[side] = kept


def _prune_navbar_items(items: list[Any], excluded_dirs: set[Path]) -> list[Any]:
    """
    Remove navbar items that link into excluded section directories

    Parameters
    ----------
    items
        Navbar items or menu items, each an `href` string or a mapping.
    excluded_dirs
        Published section directories relative to the build directory.

    Returns
    -------
    :
        Remaining items, with matching links removed from nested menus.
        Menus that become empty are omitted.
    """
    kept: list[Any] = []
    for item in items:
        href = item.get("href") if isinstance(item, dict) else item
        if isinstance(href, str) and _in_excluded_section(Path(href), excluded_dirs):
            continue
        if isinstance(item, dict) and isinstance(item.get("menu"), list) and item["menu"]:
            menu = _prune_navbar_items(item["menu"], excluded_dirs)
            if not menu:
                continue
            item = {**item, "menu": menu}
        kept.append(item)
    return kept


def _rebuild_api_from_snapshot(
    dest_dir: Path,
    snapshot_path: Path,
    entry: VersionEntry,
    config: Config | None = None,
    *,
    quarto_config: dict[str, Any],
) -> list[str]:
    """
    Rebuild API reference pages from a snapshot and remove pages it lacks

    Regenerate existing pages for symbols in the snapshot and remove pages
    for symbols absent from it. If no reference directory exists, generate
    the pages from scratch.

    When `config` is given, rebuild the version's inventory and interlinks
    index from the same snapshot so they match the generated pages.

    Parameters
    ----------
    dest_dir
        The version's build directory.
    snapshot_path
        Path to the snapshot JSON file.
    entry
        The version being built.
    config
        Project configuration, for the reference directory and for rebuilding the
        inventory and interlinks index. Without it, the pages are in `reference/` and
        the inventory and index are left unchanged.
    quarto_config
        The version's Quarto configuration, changed in place to remove
        reference sidebar entries for pruned pages.

    Returns
    -------
    :
        Relative paths of API pages, with `.html` extensions.
    """
    from great_docs._api_evolution.model import ApiSnapshot
    from great_docs._apiref.spec import SpecPage

    snap = ApiSnapshot.load(snapshot_path)
    directory = _reference_dir(config)
    ref_dir = dest_dir / directory

    snapshot_symbols = set(snap.symbols.keys())
    reference_config = quarto_config.get("api-reference") or {}
    grouped_paths = {
        SpecPage.make(item).path
        for section in reference_config.get("sections") or ()
        for item in section.get("contents") or ()
        if isinstance(item, dict) and item.get("kind") == "page"
    }
    # The historical snapshot cannot establish every object on a live grouped page.
    for path in grouped_paths:
        (ref_dir / f"{path}.qmd").unlink(missing_ok=True)

    # --- Prune existing pages not in the snapshot ---
    if ref_dir.exists():
        for qmd_file in list(ref_dir.iterdir()):
            if qmd_file.is_dir():
                continue
            if qmd_file.suffix not in (".qmd", ".md"):
                continue
            stem = qmd_file.stem
            if stem == "index":
                continue
            if not _is_valid_ref_name(stem, snapshot_symbols):
                qmd_file.unlink()
    else:
        ref_dir.mkdir(parents=True, exist_ok=True)

    # --- Generate / overwrite pages for each symbol in the snapshot ---
    generated: list[str] = []

    for name, sym in snap.symbols.items():
        qmd_path = ref_dir / f"{name}.qmd"

        # Preserve existing rich renderer-generated pages (they contain full docstrings,
        # examples, attributes, etc.). Only generate a minimal fallback page when no rich
        # page exists.
        if qmd_path.exists():
            existing_content = qmd_path.read_text(encoding="utf-8")
            if "{.doc-" in existing_content:
                generated.append(f"{directory}/{name}.html")
                continue

        sig = _format_signature(name, sym)

        lines = [
            "---",
            f'title: "{name}"',
            "body-classes: doc-api-page doc-py-api-page",
            "---",
            "",
            f"# {name} {{.doc-heading}}",
            "",
            f"`{sig}`",
            "",
            f"*Kind:* {sym.kind}",
            "",
        ]

        if sym.bases:
            bases_str = ", ".join(sym.bases)
            lines.append(f"*Bases:* {bases_str}")
            lines.append("")

        if sym.parameters:
            lines.append("## Parameters")
            lines.append("")
            for p in sym.parameters:
                ann = f": {p.annotation}" if p.annotation else ""
                default = f" = {p.default}" if p.default else ""
                lines.append(f"- **{p.name}**{ann}{default}")
            lines.append("")

        if sym.return_annotation:
            lines.append("## Returns")
            lines.append("")
            lines.append(f"`{sym.return_annotation}`")
            lines.append("")

        qmd_path.write_text("\n".join(lines), encoding="utf-8")
        generated.append(f"{directory}/{name}.html")

    # --- Update or generate index page ---
    index_path = ref_dir / "index.qmd"

    # Detect whether the existing index is a rich renderer-generated page (has Pandoc attribute
    # classes like {.doc-label ...}) vs. a plain placeholder. Rich pages are preserved and pruned;
    # plain/missing pages are regenerated from the snapshot.
    _has_rich_index = False
    if index_path.exists() and not grouped_paths:
        _idx_content = index_path.read_text(encoding="utf-8")
        _has_rich_index = "{.doc-" in _idx_content

    if _has_rich_index:
        # Preserve the styled index — just remove entries for symbols not in this version
        _prune_reference_index(index_path, snapshot_symbols)
    else:
        # No existing index or it's a plain placeholder; generate from snapshot
        index_lines = [
            "---",
            f'title: "API Reference ({entry.label})"',
            "body-classes: doc-reference doc-py-reference",
            "---",
            "",
        ]

        classes = [(n, s) for n, s in snap.symbols.items() if s.kind == "class"]
        functions = [(n, s) for n, s in snap.symbols.items() if s.kind == "function"]

        if classes:
            index_lines.append("## Classes")
            index_lines.append("")
            for name, _ in sorted(classes):
                index_lines.append(f"- [{name}]({name}.qmd)")
            index_lines.append("")

        if functions:
            index_lines.append("## Functions")
            index_lines.append("")
            for name, _ in sorted(functions):
                index_lines.append(f"- [{name}]({name}.qmd)")
            index_lines.append("")

        index_path.write_text("\n".join(index_lines), encoding="utf-8")

    generated.append(f"{directory}/index.html")

    _prune_quarto_sidebar(
        quarto_config,
        directory,
        snapshot_symbols,
        excluded_paths={f"{directory}/{path}.qmd" for path in grouped_paths - snapshot_symbols},
    )

    if config is not None:
        _write_snapshot_inventory(dest_dir, snap, config)

    return generated


def _published_claims(snap: ApiSnapshot, stems: Iterable[str]) -> AliasClaims:
    """
    Build short-name claims for a version inventory

    The live build reads claims from its resolved API reference.
    A historical version cannot run that resolution. Derive claims from its
    inventory stems. Each stem claims its bare name. A member of a recorded
    class also claims its class-qualified name.

    Parameters
    ----------
    snap
        The snapshot that identifies class owners.
    stems
        Dotted names of all objects in the version's
        inventory.

    Returns
    -------
    :
        Claims accepted by
        `build_project_index`.
    """
    from .._interlinks import AliasClaims

    claimed: list[tuple[str, str]] = []
    published: list[str] = []
    for stem in stems:
        full = f"{snap.package_name}.{stem}"
        published.append(full)
        claimed.append((stem, full))
        owner, _, bare = stem.rpartition(".")
        if not owner:
            continue
        claimed.append((bare, full))
        owner_bare = owner.rpartition(".")[2]
        owner_sym = snap.symbols.get(owner)
        if owner_bare != owner and owner_sym is not None and owner_sym.kind == "class":
            claimed.append((f"{owner_bare}.{bare}", full))
    return AliasClaims(claimed=tuple(claimed), published=frozenset(published))


def _retained_entries(
    dest_dir: Path, snap: ApiSnapshot, reference_dir: str
) -> tuple[InventoryEntry, ...]:
    """
    Return inventory entries for reference pages retained by pruning

    A shallow snapshot can name only top-level exports. Pruning can then retain
    a member page such as `Cache.flush.qmd`, which the snapshot cannot assess.
    Rebuilding from the snapshot alone would omit that page's inventory entry
    and make its references unlinked. The live build's outgoing inventory
    records the retained page's target.

    Keep an entry only if its target page exists directly in the reference
    directory. This also preserves a member published as an anchor on its
    class page. Snapshot pruning reviews only that directory, so existing
    pages elsewhere are not evidence that the historical version retained
    them.

    Parameters
    ----------
    dest_dir
        The build directory containing the outgoing inventory and the pages
        pruning has already processed.
    snap
        The snapshot used to rebuild the version's
        reference pages.
    reference_dir
        The directory of the API reference pages.

    Returns
    -------
    :
        Entries for retained pages that are absent from the
        snapshot.
    """
    import zlib

    from .._interlinks.sphinx_inventory import INVENTORY_FILENAME, decode

    try:
        published = decode((dest_dir / INVENTORY_FILENAME).read_bytes())
    except (OSError, ValueError, zlib.error):
        return ()

    prefix = f"{snap.package_name}."
    retained: list[InventoryEntry] = []
    for entry in published.entries:
        if entry.domain != "py" or not entry.uri or not entry.name.startswith(prefix):
            continue
        if entry.name[len(prefix) :] in snap.symbols:
            continue
        page = dest_dir / Path(entry.uri.split("#", 1)[0])
        if page.parent != dest_dir / reference_dir:
            continue
        if page.with_suffix(".qmd").exists() or page.with_suffix(".md").exists():
            retained.append(entry)
    return tuple(retained)


def _snapshot_exceptions(snap: ApiSnapshot) -> set[str]:
    """
    Find the stems of the classes a snapshot records as exceptions

    A snapshot records each class's bases as they were written, so a class
    deriving straight from one of Python's exceptions is recognised by name,
    and one deriving from another class the snapshot holds by following that
    class's own bases. The live build publishes an exception as
    `py:exception`, and a version's own inventory has to say the same or an
    `:exc:` reference to it resolves nowhere.

    Parameters
    ----------
    snap
        The snapshot the version's reference pages were rebuilt from.

    Returns
    -------
    :
        Stems of the exception classes.
    """
    from .._interlinks.sphinx_inventory import is_builtin_exception

    # A base is written as it was spelled at the point of use, which is
    # rarely the stem the snapshot files the class under.
    by_bare_name = {stem.rpartition(".")[2]: stem for stem in snap.symbols}

    def derives_from_an_exception(stem: str, seen: set[str]) -> bool:
        sym = snap.symbols.get(stem)
        if sym is None or sym.kind != "class" or stem in seen:
            return False
        seen.add(stem)
        for base in sym.bases:
            if is_builtin_exception(base):
                return True
            owner = by_bare_name.get(base.rpartition(".")[2])
            if owner is not None and derives_from_an_exception(owner, seen):
                return True
        return False

    return {stem for stem in snap.symbols if derives_from_an_exception(stem, set())}


def _write_snapshot_inventory(dest_dir: Path, snap: ApiSnapshot, config: Config) -> None:
    """
    Publish this version's own inventory and interlinks index

    The inventory and interlinks index copied into `dest_dir` describe the
    live checkout's API, not this version's. Since `_rebuild_api_from_snapshot`
    has just pruned and regenerated `dest_dir`'s reference pages to match
    *snap*, rebuild both from the same snapshot so they describe what this
    version actually publishes rather than what the live build did.

    The claims come from the snapshot's own stems rather than from a resolved
    API reference, which a historical version has no way to run. A stem yields
    the bare name, and a member yields the class-qualified one, so the two
    paths claim the same spellings for the same object. Out of reach is any
    claim that depends on the object behind the stem: a name written into an
    `api-reference:` config that differs from the object's path, and an object
    documented under a name other than its own.

    Entries for pages pruning retains come from the live inventory. Include
    their claims too, so the inventory and index describe the same reference
    pages.

    Parameters
    ----------
    dest_dir
        The version's build directory.
    snap
        The snapshot the version's reference pages were rebuilt from.
    config
        Project configuration, for the reference directory and the interlinks
        sources and cache.
    """
    from .._apiref.inventory import reference_uri
    from .._interlinks import build_project_index
    from .._interlinks.sphinx_inventory import (
        INVENTORY_FILENAME,
        Inventory,
        InventoryEntry,
        encode,
        role_for_kind,
    )

    classes = {name for name, sym in snap.symbols.items() if sym.kind == "class"}
    exceptions = _snapshot_exceptions(snap)

    entries = [
        InventoryEntry(
            name=f"{snap.package_name}.{name}",
            domain="py",
            role=role_for_kind(
                sym.kind,
                in_class=name.rpartition(".")[0] in classes,
                is_exception=name in exceptions,
            ),
            priority=1,
            uri=reference_uri(config.reference_output, name),
            dispname=f"{snap.package_name}.{name}",
        )
        for name, sym in snap.symbols.items()
    ]
    # Read the live inventory before replacing it with the historical
    # inventory.
    entries.extend(_retained_entries(dest_dir, snap, config.reference_output))
    inv = Inventory(project=snap.package_name, version=snap.version, entries=tuple(entries))
    (dest_dir / INVENTORY_FILENAME).write_bytes(encode(inv))

    # Derive claims from the final inventory so the index names the same
    # pages. A second entry with another display name identifies a canonical
    # path for a re-exported object. It shares the public page target.
    # It must not claim short names: the public and canonical entries would
    # otherwise make each short name ambiguous.
    prefix = f"{snap.package_name}."
    stems = [
        e.name[len(prefix) :]
        for e in inv.entries
        if e.name.startswith(prefix) and e.dispname == e.name
    ]
    build_project_index(dest_dir, config, snap.package_name, _published_claims(snap, stems))


def _format_signature(name: str, sym) -> str:
    """Format a Python-like signature string from a SymbolInfo."""
    if sym.kind == "class":
        if sym.parameters:
            params = ", ".join(_format_param(p) for p in sym.parameters)
            return f"class {name}({params})"
        return f"class {name}"
    elif sym.kind == "function":
        params = ", ".join(_format_param(p) for p in sym.parameters)
        ret = f" -> {sym.return_annotation}" if sym.return_annotation else ""
        prefix = "async " if sym.is_async else ""
        return f"{prefix}def {name}({params}){ret}"
    else:
        return name


def _format_param(p) -> str:
    """Format a single parameter for display."""
    parts = [p.name]
    if p.annotation:
        parts.append(f": {p.annotation}")
    if p.default:
        parts.append(f" = {p.default}")
    return "".join(parts)


def _is_valid_ref_name(name: str, valid_symbols: set[str]) -> bool:
    """
    Check whether a reference page stem is valid for a version's snapshot

    A *deep* snapshot lists every valid stem explicitly, including method
    stems such as `Class.method` and submodule-qualified names such as
    `sub.Widget`. Exact set membership determines whether a stem is valid.

    A *shallow* snapshot holds only the package's top-level exports. It is the
    backwards-compatible fallback when no documented set can be resolved,
    for example when the reference documents nothing. Such a snapshot has no
    dotted keys, so exact membership would wrongly prune a `Class.method`
    page. In that case only, a dotted stem is valid when its top-level prefix
    is present. This preserves pages that the shallow snapshot cannot rule
    out and matches the behaviour before deep snapshots were introduced.

    Parameters
    ----------
    name
        Reference page stem to check.
    valid_symbols
        Symbol names in the version's snapshot.

    Returns
    -------
    :
        Whether the stem is `index`, is in the snapshot, or has a top-level
        prefix in a snapshot without dotted keys.
    """
    if name == "index" or name in valid_symbols:
        return True
    # Shallow-snapshot safety net: a snapshot with no dotted keys cannot speak
    # to method/submodule pages, so keep `Prefix.rest` when `Prefix` is known.
    if "." in name and not any("." in symbol for symbol in valid_symbols):
        return name.split(".")[0] in valid_symbols
    return False


def _prune_reference_index(index_qmd: Path, valid_symbols: set[str]) -> None:
    """Remove links/rows for symbols not in the snapshot from the reference index page.

    This handles three levels of cleanup:
    1. Remove link lines referencing symbols not in the snapshot.
    2. Remove orphaned definition-list descriptions (`:   ...`) that followed a removed link.
    3. Remove empty section headers (`## Title {.doc-group}` plus their `.doc-description` divs)
       when all entries in the section have been removed.
    """
    import re

    content = index_qmd.read_text(encoding="utf-8")
    lines = content.split("\n")

    # --- Pass 1: mark link lines for removal and their trailing description lines ---
    remove_indices: set[int] = set()

    for i, line in enumerate(lines):
        stripped = line.strip()

        qmd_ref = re.search(r"\(([^)]+)\.qmd(?:#[^)]*)?\)", stripped)
        if qmd_ref:
            symbol_name = qmd_ref.group(1)
            if not _is_valid_ref_name(symbol_name, valid_symbols):
                remove_indices.add(i)
                # Also remove the following definition-list description line(s)
                # Pattern: `:   description text` (Pandoc definition list)
                j = i + 1
                while j < len(lines):
                    next_stripped = lines[j].strip()
                    if next_stripped == "":
                        # Blank line between entries — remove it too
                        remove_indices.add(j)
                        j += 1
                        continue
                    if next_stripped.startswith(":"):
                        remove_indices.add(j)
                        j += 1
                        continue
                    break
                continue

        bare_ref = re.match(r"^\s*-\s+(\S+)\.qmd\s*$", stripped)
        if bare_ref:
            symbol_name = bare_ref.group(1)
            if not _is_valid_ref_name(symbol_name, valid_symbols):
                remove_indices.add(i)

    filtered = [line for i, line in enumerate(lines) if i not in remove_indices]

    # --- Pass 2: remove empty sections ---
    # A section block looks like:
    #   ## Title {.doc-group}
    #   <blank>
    #   ::: {.doc-description}
    #   description text
    #   :::
    #   <blank>
    #   (entries would follow here)
    #
    # If the next non-blank content after the closing ::: is another ## heading or EOF,
    # the section is empty and should be removed entirely.
    result: list[str] = []
    idx = 0
    while idx < len(filtered):
        line = filtered[idx]
        stripped = line.strip()

        # Detect a section header with {.doc-group}
        if stripped.startswith("##") and "{.doc-group}" in stripped:
            # Collect the entire section header block (header + optional blank +
            # description div + optional trailing blank)
            block_start = idx
            idx += 1

            # Skip blank lines after header
            while idx < len(filtered) and filtered[idx].strip() == "":
                idx += 1

            # If there's a ::: {.doc-description} div, consume it
            if idx < len(filtered) and filtered[idx].strip().startswith("::: {.doc-description"):
                idx += 1
                # Consume lines until closing :::
                while idx < len(filtered) and filtered[idx].strip() != ":::":
                    idx += 1
                if idx < len(filtered):
                    idx += 1  # skip the closing :::

            # Skip trailing blank lines
            while idx < len(filtered) and filtered[idx].strip() == "":
                idx += 1

            # Now check if the section has any content: the next line should be
            # something other than another ## heading or EOF
            if idx >= len(filtered) or filtered[idx].strip().startswith("##"):
                # Empty section — drop the entire block by not appending it
                continue
            else:
                # Non-empty section — keep the block
                result.extend(filtered[block_start:idx])
        else:
            result.append(line)
            idx += 1

    index_qmd.write_text("\n".join(result), encoding="utf-8")


def _prune_quarto_sidebar(
    quarto_config: dict[str, Any],
    section: str,
    valid_symbols: set[str],
    *,
    excluded_paths: set[str] | None = None,
) -> None:
    """
    Remove sidebar entries for section pages absent from the version

    Handle flat entries (`<section>/Name.qmd`) and nested section groups
    (`section: Title` with `contents: [...]`). Remove empty section groups.
    Keep entries in subdirectories of the section, such as `<section>/cli/`.

    Parameters
    ----------
    quarto_config
        The version's Quarto configuration, changed in place.
    section
        Directory of the section's pages, such as `reference`.
    valid_symbols
        Names of the symbols the version has.
    excluded_paths
        Additional page paths relative to the Quarto project to remove from navigation.

    Returns
    -------
    :
    """
    excluded_paths = excluded_paths or set()
    for sidebar in quarto_config.get("website", {}).get("sidebar", []):
        contents = sidebar.get("contents", [])
        if not contents:
            continue

        def _has_section_ref(items: list) -> bool:
            for c in items:
                if isinstance(c, str) and c.startswith(f"{section}/"):
                    return True
                if isinstance(c, dict):
                    href = c.get("href")
                    if isinstance(href, str) and href in excluded_paths:
                        return True
                    sub = c.get("contents", [])
                    if sub and _has_section_ref(sub):
                        return True
            return False

        if not _has_section_ref(contents):
            continue

        def _prune_contents(items: list) -> tuple[list, bool]:
            """Remove unavailable pages recursively and report whether entries changed"""
            new_items: list = []
            changed = False
            for item in items:
                href = item.get("href") if isinstance(item, dict) else item
                if isinstance(href, str) and href in excluded_paths:
                    changed = True
                    if not isinstance(item, dict) or not item.get("contents"):
                        continue
                    item = {key: value for key, value in item.items() if key != "href"}
                if isinstance(item, str) and item.startswith(f"{section}/"):
                    if "/" in item.replace(f"{section}/", "", 1):
                        # Keep entries in subdirectories such as `<section>/cli/`.
                        new_items.append(item)
                    else:
                        stem = Path(item).stem
                        if _is_valid_ref_name(stem, valid_symbols):
                            new_items.append(item)
                        else:
                            changed = True
                elif isinstance(item, dict) and "section" in item:
                    sub_contents = item.get("contents", [])
                    pruned_sub, sub_changed = _prune_contents(sub_contents)
                    if sub_changed:
                        changed = True
                    if pruned_sub:
                        new_item = dict(item)
                        new_item["contents"] = pruned_sub
                        new_items.append(new_item)
                    else:
                        changed = True
                else:
                    new_items.append(item)
            return new_items, changed

        new_contents, was_modified = _prune_contents(contents)
        if was_modified:
            sidebar["contents"] = new_contents


# ---------------------------------------------------------------------------
# Strategy B: Git-ref introspection with caching
# ---------------------------------------------------------------------------

import re as _re

_GIT_TAG_RE = _re.compile(r"^v?\d+[\w.\-]*$")


def _validate_git_ref_is_tag(project_root: Path, git_ref: str) -> bool:
    """
    Validate that *git_ref* is an existing git tag.

    Only tags are accepted (not branches or arbitrary SHAs) to avoid executing setup code from
    untrusted or in-progress work.
    """
    if not _GIT_TAG_RE.match(git_ref):
        return False

    try:
        result = subprocess.run(
            ["git", "tag", "--list", git_ref],
            cwd=project_root,
            capture_output=True,
            **TEXT_MODE_KWARGS,
            timeout=10,
        )
        return result.returncode == 0 and git_ref in result.stdout.strip().split("\n")
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return False


def _snapshot_cache_path(cache_dir: Path, git_ref: str) -> Path:
    """Return the cache file path for a git-ref snapshot."""
    return cache_dir / "snapshots" / f"{git_ref}.json"


def _rebuild_api_from_git_ref(
    dest_dir: Path,
    project_root: Path,
    entry: VersionEntry,
    config: Config | None = None,
    *,
    quarto_config: dict[str, Any],
    documented_symbols: Callable[[str], list[str]] | None = None,
) -> list[str]:
    """
    Generate API reference pages from a package at a Git tag

    Strategy B reuses the tag's cached snapshot when available. Otherwise, it
    introspects the package at the tag and caches the snapshot.

    Parameters
    ----------
    dest_dir
        The version's build directory.
    project_root
        Root of the Git repository.
    entry
        The version entry with `git_ref` set.
    config
        Project configuration for the snapshot cache location and for
        rebuilding the inventory and interlinks index. When omitted, the
        cache is at `project_root / ".great-docs-cache"`.
    quarto_config
        The version's Quarto configuration, changed in place to remove
        reference sidebar entries for pages absent from the tag.
    documented_symbols
        Callable that returns the working tree's documented reference page
        stems for a project name. Called on a cache miss after the package
        name is detected. The new snapshot captures these stems; if the
        callable is omitted or returns no stems, the snapshot contains only
        the package's top-level exports.

    Returns
    -------
    :
        Relative paths of generated API pages, with `.html` extensions.
    """
    from great_docs._api_evolution.model import ApiSnapshot
    from great_docs._api_evolution.snapshot import _detect_package_name, snapshot_at_tag

    git_ref = entry.git_ref
    if not git_ref:
        return []

    # Security: validate that git_ref is an actual tag
    if not _validate_git_ref_is_tag(project_root, git_ref):
        import warnings

        warnings.warn(
            f"git_ref '{git_ref}' is not a valid tag in this repository. "
            f"Skipping API introspection for version {entry.tag}.",
            stacklevel=2,
        )
        return []

    # Check cache first
    cache_dir = config.cache_dir if config is not None else project_root / ".great-docs-cache"
    cache_path = _snapshot_cache_path(cache_dir, git_ref)
    if cache_path.exists():
        snap = ApiSnapshot.load(cache_path)
    else:
        pkg_name = _detect_package_name(project_root, config.config_path if config else None)
        if not pkg_name:
            return []

        documented = documented_symbols(pkg_name) if documented_symbols is not None else None

        snap = snapshot_at_tag(project_root, git_ref, pkg_name, documented_names=documented or None)
        if snap is None:
            return []

        # Save to cache for future builds
        snap.save(cache_path)

    # Reuse the snapshot-based builder
    return _rebuild_api_from_snapshot(
        dest_dir, cache_path, entry, config, quarto_config=quarto_config
    )


# ---------------------------------------------------------------------------
# Phase 3: Inline version-badge expansion & version callouts
# ---------------------------------------------------------------------------

_VERSION_BADGE_RE = _re.compile(
    r"\[version-badge\s+(new|changed|deprecated)(?:\s+(\S+))?\]",
    _re.IGNORECASE,
)

_VERSION_NOTE_RE = _re.compile(
    r"^:::\s*\{\.version-note(?:\s+versions?=\"([^\"]*)\")?\}\s*$",
    _re.MULTILINE,
)

_VERSION_DEPRECATED_RE = _re.compile(
    r"^:::\s*\{\.version-deprecated(?:\s+versions?=\"([^\"]*)\")?\}\s*$",
    _re.MULTILINE,
)


def expand_version_badges(
    content: str,
    entry: VersionEntry,
    versions: list[VersionEntry] | None = None,
    expiry: "BadgeExpiry | None" = None,
) -> str:
    """
    Expand `[version-badge new]` and `[version-badge changed 0.3]` inline markers into HTML `<span>`
    badges.

    If no version is specified in the marker, the current entry's label is used.

    When *expiry* is provided and a `new` badge is expired, the marker is removed entirely (no HTML
    emitted). `changed` and `deprecated` badges are never affected by expiry.

    Parameters
    ----------
    content
        The `.qmd` file content.
    entry
        The version being built.
    versions
        The full ordered list of version entries (needed for expiry evaluation).
    expiry
        Badge expiry policy. `None` means never expire.

    Returns
    -------
    :
        Content with markers replaced by HTML spans.
    """
    from great_docs._versions.model import BADGE_EXPIRY_NEVER, _find_entry, is_badge_expired

    effective_expiry = expiry or BADGE_EXPIRY_NEVER

    def _replace(m: _re.Match) -> str:
        badge_type = m.group(1).lower()
        version = m.group(2) or entry.label

        # Check expiry for "new" badges only
        if badge_type == "new" and versions and effective_expiry.mode != "never":
            if is_badge_expired(version, entry, versions, effective_expiry):
                return ""

        # Determine if badge version refers to a prerelease entry
        is_upcoming = False
        if badge_type == "new" and versions:
            badge_entry = _find_entry(version, versions)
            if badge_entry is None:
                # Try matching by label (author may write the label, e.g. "0.8")
                badge_entry = _find_entry(m.group(2) or entry.tag, versions)
            if badge_entry and badge_entry.prerelease and badge_entry.tag != entry.tag:
                is_upcoming = True

        if is_upcoming:
            css_class = "gd-badge gd-badge-upcoming"
            label = f"Upcoming in {version}"
        else:
            css_class = f"gd-badge gd-badge-{badge_type}"
            label = f"{badge_type.capitalize()} in {version}"

        return f'<span class="{css_class}">{label}</span>'

    # Split content into code-block and non-code-block segments so that
    # version-badge markers inside fenced code examples are left untouched.
    _fence_re = _re.compile(r"^(`{3,}|~{3,})", _re.MULTILINE)
    parts: list[str] = []
    in_fence = False
    fence_marker = ""
    last_end = 0

    for m_fence in _fence_re.finditer(content):
        marker = m_fence.group(1)
        if not in_fence:
            # Opening fence — expand badges in the text before the fence
            parts.append(_VERSION_BADGE_RE.sub(_replace, content[last_end : m_fence.start()]))
            in_fence = True
            fence_marker = marker[0] * len(marker)
            last_end = m_fence.start()
        else:
            # Potential closing fence — must use same char and at least as many
            if marker[0] == fence_marker[0] and len(marker) >= len(fence_marker):
                # Include through end of this line (closing fence)
                line_end = content.find("\n", m_fence.end())
                if line_end == -1:
                    line_end = len(content)
                else:
                    line_end += 1
                parts.append(content[last_end:line_end])
                last_end = line_end
                in_fence = False
                fence_marker = ""

    # Remaining text after the last fence (or all text if no fences)
    parts.append(_VERSION_BADGE_RE.sub(_replace, content[last_end:]))
    return "".join(parts)


def expand_version_callouts(content: str, entry: VersionEntry) -> str:
    """
    Convert `.version-note` and `.version-deprecated` fenced divs into Quarto callout blocks

    Transforms::

        ::: {.version-note version="0.3"}
        This feature was added in 0.3.
        :::

    Into::

        ::: {.callout-note title="Added in 0.3"}
        This feature was added in 0.3.
        :::

    And::

        ::: {.version-deprecated version="0.2"}
        Use `new_func()` instead.
        :::

    Into::

        ::: {.callout-warning title="Deprecated since 0.2"}
        Use `new_func()` instead.
        :::

    Parameters
    ----------
    content
        The `.qmd` file content.
    entry
        The version being built.

    Returns
    -------
    :
        Content with version callouts converted to Quarto callouts.
    """

    def _replace_note(m: _re.Match) -> str:
        version = m.group(1) or entry.label
        return f'::: {{.callout-note title="Added in {version}"}}'

    def _replace_deprecated(m: _re.Match) -> str:
        version = m.group(1) or entry.label
        return f'::: {{.callout-warning title="Deprecated since {version}"}}'

    result = _VERSION_NOTE_RE.sub(_replace_note, content)
    result = _VERSION_DEPRECATED_RE.sub(_replace_deprecated, result)
    return result


def _adjust_quarto_config_for_version(
    quarto_config: dict[str, Any],
    entry: VersionEntry,
    latest_tag: str,
) -> None:
    """
    Adjust the Quarto configuration for a documentation version

    For older versions, add the version prefix to `site-url` so root-relative
    asset paths resolve within that version. Use the latest version's base
    address for canonical links and `og:url` tags to matching pages.

    Parameters
    ----------
    quarto_config
        The version's Quarto configuration, changed in place.
    entry
        Version being configured.
    latest_tag
        Tag of the latest version.

    Returns
    -------
    :
    """
    # For non-latest versions, set output-dir so Quarto writes to _site/
    # (it defaults to _site anyway, but be explicit)
    quarto_config.setdefault("project", {})["output-dir"] = "_site"

    # Adjust site-url for non-latest versions: append the /v/<tag>/ prefix
    # so that Quarto generates correct root-relative asset paths for versioned subpaths.
    existing_site_url = quarto_config.get("website", {}).get("site-url")
    if entry.tag != latest_tag and not entry.latest and existing_site_url:
        base = existing_site_url.rstrip("/")
        quarto_config.setdefault("website", {})["site-url"] = (
            f"{base}/v/{version_url_segment(entry.tag)}/"
        )

    # Set a version-specific title suffix
    if entry.tag != latest_tag and not entry.latest:
        title = quarto_config.get("website", {}).get("title", "")
        if title and f"({entry.label})" not in title:
            quarto_config.setdefault("website", {})["title"] = f"{title} ({entry.label})"
            # An explicit navbar title, such as one with a release badge,
            # overrides the site title, so it needs the version suffix too
            navbar_title = quarto_config["website"].get("navbar", {}).get("title")
            if isinstance(navbar_title, str) and navbar_title.startswith(title):
                quarto_config["website"]["navbar"]["title"] = (
                    f"{title} ({entry.label}){navbar_title[len(title) :]}"
                )


# ---------------------------------------------------------------------------
# Stage 2: Parallel Quarto renders
# ---------------------------------------------------------------------------


def _render_version(
    build_dir: str,
    env_vars: dict[str, str] | None,
    on_progress: Callable[[int, int], None] | None = None,
    *,
    no_execute: bool = False,
    no_freeze: bool = False,
) -> tuple[str, int, str, str, list[dict[str, Any]]]:
    """
    Render a version's Quarto project, retrying once after a transient failure

    Parameters
    ----------
    build_dir
        The version's build directory.
    env_vars
        Variables to set in Quarto's environment, over this process's.
    on_progress
        Called as each page starts, with its position and the total page count.
    no_execute
        Whether to render documentation pages without executing their code cells.
    no_freeze
        Whether to execute pages without using Quarto's freezer.

    Returns
    -------
    :
        `(build_dir, returncode, stdout, stderr, page_timings)`, with `stdout` always empty.
        If Quarto cannot start, the return code is `-1` and `stderr` contains the error.
    """
    env = {**os.environ, **(env_vars or {})}

    def on_page(progress: quarto.Progress) -> None:
        if on_progress is not None:
            on_progress(progress.current, progress.total)

    def render() -> quarto.RenderResult:
        return quarto.render(
            Path(build_dir), env, on_page=on_page, no_execute=no_execute, no_freeze=no_freeze
        )

    try:
        result = render()
        if result.failed_transiently:
            result = render()
    except OSError as e:
        return (build_dir, -1, "", str(e), [])
    return (build_dir, result.returncode, "", result.stderr, result.page_timings)


def render_versions_parallel(
    build_dirs: list[Path],
    env_vars: dict[str, str] | None = None,
    max_workers: int | None = None,
    progress_callback: Callable[[int, int, int], None] | None = None,
    *,
    no_execute: bool = False,
    no_freeze: bool = False,
) -> list[tuple[str, int, str, str, list[dict[str, Any]]]]:
    """
    Run `quarto render` in parallel for each version build directory

    Parameters
    ----------
    build_dirs
        List of per-version build directories.
    env_vars
        Environment variables to pass to Quarto (e.g., QUARTO_PYTHON).
    max_workers
        Max parallel renders. Defaults to `min(cpu_count, 4)`.
    progress_callback
        Optional callback called as each page starts, with
        `(slot_index, current_page, total_pages)`.
    no_execute
        Whether to render documentation pages without executing their code cells.
    no_freeze
        Whether to execute pages without using Quarto's freezer.

    Returns
    -------
    :
        List of `(build_dir, returncode, stdout, stderr, page_timings)` tuples in the same order
        as `build_dirs`.
    """
    if max_workers is None:
        max_workers = min(os.cpu_count() or 4, 4)

    def _run(slot: int, build_dir: Path) -> tuple[str, int, str, str, list[dict[str, Any]]]:
        def _on_progress(current: int, total: int) -> None:
            if progress_callback is not None:
                progress_callback(slot, current, total)

        return _render_version(
            str(build_dir), env_vars, _on_progress, no_execute=no_execute, no_freeze=no_freeze
        )

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        return list(pool.map(_run, range(len(build_dirs)), build_dirs))


# ---------------------------------------------------------------------------
# Stage 3: Assemble rendered output
# ---------------------------------------------------------------------------


def assemble_site(
    source_dir: Path,
    versions: list[VersionEntry],
    latest_tag: str,
    output_dir: Path,
    *,
    layout: Layout | None = None,
) -> None:
    """
    Merge per-version rendered sites into the final output directory

    Preserve the latest version when it has rendered directly into
    `output_dir`. Merge historical versions under their normalised `v/` URLs. If the latest
    version rendered elsewhere, replace `output_dir` before merging all sites.

    Parameters
    ----------
    source_dir
        Quarto project directory for the latest version.
    versions
        The ordered version entries.
    latest_tag
        The tag of the latest version, which becomes the site root.
    output_dir
        Final output directory, normally `great-docs/_site/`.
    layout
        Resolved project paths. Required for separate deployment output.
    """
    check_build_dir_collisions(source_dir, versions, latest_tag, layout)
    if layout is not None:
        validate_layout_outputs(layout)
    validate_tree_symlinks(source_dir / "_site")
    for entry in versions:
        validate_tree_symlinks(_version_build_dir(source_dir, entry, latest_tag, layout) / "_site")

    # The latest version may have rendered directly into `output_dir`. Preserve
    # it because build setup removed stale output before rendering began.
    in_place = (source_dir / "_site").resolve() == output_dir.resolve()

    if not in_place and layout is not None:
        validate_site_dir(output_dir)
    if not in_place and output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if not versions and not in_place and (source_dir / "_site").is_dir():
        _merge_tree(source_dir / "_site", output_dir)

    for entry in versions:
        site_dir = _version_build_dir(source_dir, entry, latest_tag, layout) / "_site"

        if not site_dir.exists():
            continue

        if entry.tag == latest_tag:
            if in_place:
                continue
            _merge_tree(site_dir, output_dir)
        else:
            dest = output_dir / "v" / version_url_segment(entry.tag)
            dest.mkdir(parents=True, exist_ok=True)
            _merge_tree(site_dir, dest)

    if not in_place and layout is not None:
        record_site_ownership(output_dir)


def _merge_tree(src: Path, dst: Path) -> None:
    """Recursively copy *src* into *dst*, merging with existing content."""
    for item in src.iterdir():
        dest_item = dst / item.name
        if item.is_dir():
            dest_item.mkdir(exist_ok=True)
            _merge_tree(item, dest_item)
        else:
            shutil.copy2(item, dest_item)


def create_version_aliases(
    output_dir: Path,
    versions: list[VersionEntry],
    latest_tag: str,
) -> None:
    """
    Create floating version alias directories with redirect stubs.

    Creates `v/latest/`, `v/stable/`, and `v/dev/` directories containing redirect HTML pages that
    point to the actual version.

    Parameters
    ----------
    output_dir
        The final `_site/` output directory.
    versions
        The ordered version entries.
    latest_tag
        The tag of the latest version.
    """
    latest = None
    dev = None
    for v in versions:
        if v.latest:
            latest = v
        if v.prerelease:
            dev = v

    aliases: dict[str, VersionEntry | None] = {
        "latest": latest,
        "stable": latest,  # stable = latest for now
    }
    if dev:
        aliases["dev"] = dev

    for alias_name, entry in aliases.items():
        if entry is None:
            continue

        # Don't create alias if it matches an actual version tag
        if any(version_url_segment(v.tag) == alias_name for v in versions):
            continue

        if entry.tag == latest_tag:
            target_prefix = "/"
        else:
            target_prefix = f"/v/{version_url_segment(entry.tag)}/"

        alias_dir = output_dir / "v" / alias_name
        alias_dir.mkdir(parents=True, exist_ok=True)

        # Write a redirect index.html
        redirect_html = _redirect_page(target_prefix)
        (alias_dir / "index.html").write_text(redirect_html, encoding="utf-8")


def _redirect_page(target_url: str) -> str:
    """Generate a minimal redirect HTML page."""
    return f"""\
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta http-equiv="refresh" content="0; url={target_url}">
  <link rel="canonical" href="{target_url}">
  <title>Redirecting…</title>
</head>
<body>
  <p>Redirecting to <a href="{target_url}">{target_url}</a>…</p>
</body>
</html>
"""


def write_version_map(
    output_dir: Path,
    versions: list[VersionEntry],
    pages_by_version: dict[str, list[str]],
    fallbacks: dict[str, str] | None = None,
) -> None:
    """Write `_version_map.json` to the site output directory."""
    manifest = build_version_map(versions, pages_by_version, fallbacks=fallbacks)
    out = output_dir / "_version_map.json"
    out.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Full orchestrator
# ---------------------------------------------------------------------------


def run_versioned_build(
    source_dir: Path,
    project_root: Path,
    versions_config: list[Any],
    quarto_env: dict[str, str] | None = None,
    version_tags: list[str] | None = None,
    latest_only: bool = False,
    max_workers: int | None = None,
    progress_callback: Callable[[int, int, int], None] | None = None,
    on_renders_done: Callable[[], None] | None = None,
    badge_expiry_raw: str | None = None,
    config: Config | None = None,
    default_description: str | None = None,
    structured_data: StructuredData | None = None,
    *,
    layout: Layout,
    quarto_config: dict[str, Any],
    documented_symbols: Callable[[str], list[str]] | None = None,
    no_execute: bool = False,
    no_freeze: bool = False,
) -> dict[str, Any]:
    """
    Build and assemble the configured documentation versions

    Parameters
    ----------
    source_dir
        Prepared documentation tree before version-specific filtering.
    project_root
        Project root containing build and cache directories.
    versions_config
        Entries from the `versions` configuration.
    quarto_env
        Environment variables for Quarto processes.
    version_tags
        Version tags to build. Build every configured version when omitted.
    latest_only
        Whether to build only the latest version.
    max_workers
        Maximum number of parallel Quarto renders.
    progress_callback
        Callback that receives the render slot, current page, and total pages.
    on_renders_done
        Callback invoked after rendering and before site assembly.
    badge_expiry_raw
        Global `new_is_old` configuration value.
    config
        Project configuration. Its sections' `versions` lists decide which
        versions publish each section. A historical version built from a
        snapshot or git tag uses it to rebuild its own inventory and
        interlinks index; omitting it leaves such a version publishing the
        live checkout's.
    default_description
        The site's default search description as plain text.
    structured_data
        The JSON-LD for each version's homepage and reference pages, or
        `None` when structured data is disabled.
    layout
        Resolved project paths for build directories and the assembled site.
    quarto_config
        The prepared site's Quarto configuration. Each version derives its own
        configuration from a separate copy and writes it to its build directory's
        `_quarto.yml`. The supplied mapping remains unchanged.
    documented_symbols
        Callable that returns the working tree's documented reference page
        stems for a project name. New snapshots for versions built from tags
        capture these stems. If the callable is omitted or returns no stems,
        those snapshots contain only the package's top-level exports.
    no_execute
        Whether to render documentation pages without executing their code cells.
    no_freeze
        Whether to execute pages without using Quarto's freezer.

    Returns
    -------
    :
        Build result containing `success`, `versions_built`, `pages_by_version`,
        `timings_by_version`, `warnings`, and `errors`.
    """
    versions = parse_versions_config(versions_config)
    latest = get_latest_version(versions)
    latest_tag = latest.tag if latest else versions[0].tag
    check_build_dir_collisions(source_dir, versions, latest_tag, layout)
    validate_layout_outputs(layout)

    # Parse badge expiry config
    from great_docs._versions.model import parse_badge_expiry

    badge_expiry = parse_badge_expiry(badge_expiry_raw)

    # Filter versions based on CLI flags
    if latest_only:
        targets = [v for v in versions if v.tag == latest_tag]
    elif version_tags:
        tag_set = set(version_tags)
        targets = [v for v in versions if v.tag in tag_set]
    else:
        targets = list(versions)

    if not targets:
        return {
            "success": False,
            "versions_built": [],
            "pages_by_version": {},
            "warnings": [],
            "errors": ["No matching versions to build"],
        }

    # Unmarked directories may contain user files. Check them before cleanup so
    # an aborted build also preserves existing, marked version output.
    for entry in targets:
        validate_build_dir(_version_build_dir(source_dir, entry, latest_tag, layout))

    warnings = _clean_stale_version_dirs(source_dir, layout)

    # --- Stage 1: Preprocess each version ---
    pages_by_version: dict[str, list[str]] = {}
    errors: list[str] = []

    # Copy historical trees before pruning `source_dir` for the latest version;
    # otherwise, historical copies inherit the latest version's exclusions.
    ordered_targets = [e for e in targets if e.tag != latest_tag]
    ordered_targets += [e for e in targets if e.tag == latest_tag]

    dir_by_tag: dict[str, Path] = {}
    redirected_homepages: set[Path] = set()
    for entry in ordered_targets:
        ver_dir = _version_build_dir(source_dir, entry, latest_tag, layout)
        # Isolate each version's in-place changes so later versions start from the same
        # prepared configuration.
        version_config = copy.deepcopy(quarto_config)
        pages = preprocess_version(
            source_dir,
            ver_dir,
            entry,
            versions,
            project_root=project_root,
            section_configs=config.sections if config is not None else None,
            badge_expiry=badge_expiry,
            config=config,
            layout=layout,
            quarto_config=version_config,
            documented_symbols=documented_symbols,
        )
        if config is not None:
            if homepage_aliases.preserve_root_alias(
                ver_dir, version_config, config, layout, warn=warnings.append
            ):
                redirected_homepages.add(ver_dir)
            # Social cards name the same site in every version.
            authored_dir = (
                layout.source_dir if layout is not None and ver_dir == layout.build_dir else None
            )
            write_page_metadata(
                ver_dir,
                version_config,
                config,
                default_description,
                structured_data,
                authored_dir=authored_dir,
                no_freeze=no_freeze,
            )
        _prune_missing_sidebar_pages(version_config, ver_dir)
        _adjust_quarto_config_for_version(version_config, entry, latest_tag)
        _add_upcoming_status_data(version_config, ver_dir)
        # Last, so the trimmed sidebars reflect every change above
        shared_sidebar.prepare(ver_dir, version_config, no_freeze=no_freeze)
        quarto_yml.write(ver_dir, version_config)
        pages_by_version[entry.tag] = pages
        dir_by_tag[entry.tag] = ver_dir

    # Restore the requested order so each progress slot keeps its version label.
    build_dirs = [dir_by_tag[e.tag] for e in targets]

    # Map build dir to version tag (for pre-render diagnostics)
    dir_to_tag_pre = {str(dir_by_tag[e.tag]): e.tag for e in targets}

    # --- Pre-render sanity check ---
    # Version scoping can remove every page. Stop before rendering an empty site.
    reference_dir = Path(_reference_dir(config))
    for ver_dir in build_dirs:
        if ver_dir in redirected_homepages:
            continue
        if not any(
            not _is_private_page(page.relative_to(ver_dir), reference_dir)
            for suffix in _PAGE_SUFFIXES
            for page in ver_dir.rglob(f"*{suffix}")
        ):
            tag = dir_to_tag_pre.get(str(ver_dir), str(ver_dir))
            errors.append(
                f"Version {tag}: No page sources found in build directory after preprocessing. "
                f"All pages may have been excluded by version scoping."
            )

    if errors:
        # All versions have fatal pre-render issues; abort early.
        if on_renders_done:
            on_renders_done()
        return {
            "success": False,
            "versions_built": [],
            "pages_by_version": pages_by_version,
            "timings_by_version": {},
            "warnings": warnings,
            "errors": errors,
        }

    # --- Stage 2: Parallel renders ---
    render_results = render_versions_parallel(
        build_dirs,
        env_vars=quarto_env,
        max_workers=max_workers,
        progress_callback=progress_callback,
        no_execute=no_execute,
        no_freeze=no_freeze,
    )

    errors_render: list[str] = []
    versions_built: list[str] = []
    timings_by_version: dict[str, list[dict[str, Any]]] = {}

    # Map build dir back to version tag
    dir_to_tag = {str(dir_by_tag[e.tag]): e.tag for e in targets}

    for build_dir, returncode, stdout, stderr, page_timings in render_results:
        tag = dir_to_tag.get(build_dir, build_dir)
        if returncode == 0:
            # Post-render validation: verify Quarto actually produced HTML pages.
            # Quarto may exit 0 without rendering anything (e.g. if it cannot find
            # renderable files or has a configuration issue). Detect this and report
            # a meaningful error instead of silently producing an empty site.
            version_dir = Path(build_dir)
            site_dir = version_dir / "_site"
            html_files = list(site_dir.rglob("*.html")) if site_dir.exists() else []
            if not html_files:
                # Gather diagnostic info
                qmd_files = list(Path(build_dir).rglob("*.qmd"))
                diag_parts = [
                    f"Version {tag}: Quarto exited successfully but produced no HTML pages.",
                    f"  Build directory: {build_dir}",
                    f"  .qmd files present: {len(qmd_files)}",
                ]
                if stderr.strip():
                    # Limit stderr to avoid flooding logs
                    stderr_preview = stderr.strip()[:500]
                    diag_parts.append(f"  Quarto stderr: {stderr_preview}")
                else:
                    diag_parts.append("  Quarto stderr: (empty)")
                diag_parts.append(
                    "  This may indicate a Quarto configuration issue, missing dependencies, "
                    "or an incompatibility with the build environment."
                )
                errors_render.append("\n".join(diag_parts))
            else:
                versions_built.append(tag)
                # Notebooks excluded from rendering can still be present as downloads.
                pages = pages_by_version[tag]
                for notebook in sorted(version_dir.rglob("*.ipynb")):
                    page = notebook.relative_to(version_dir).with_suffix(".html").as_posix()
                    if page not in pages and (site_dir / page).is_file():
                        pages.append(page)
                if page_timings:
                    timings_by_version[tag] = page_timings
        else:
            detail = quarto.render_error_detail(
                stderr, Path(build_dir), layout.source_dir, quarto_env
            )
            errors_render.append(
                f"Version {tag}: Quarto render failed (exit {returncode})\n{detail}"
            )

    errors.extend(errors_render)

    # Notify caller that rendering is complete (e.g. to finish progress bars)
    if on_renders_done:
        on_renders_done()

    if not versions_built:
        return {
            "success": False,
            "versions_built": [],
            "pages_by_version": pages_by_version,
            "timings_by_version": {},
            "warnings": warnings,
            "errors": errors,
        }

    # --- Stage 3: Assemble ---
    output_dir = layout.site_dir
    assemble_site(source_dir, targets, latest_tag, output_dir, layout=layout)

    # Write version map
    write_version_map(output_dir, versions, pages_by_version)

    # Create floating aliases
    create_version_aliases(output_dir, versions, latest_tag)

    # Generate platform redirect files (Netlify _redirects, Vercel vercel.json)
    generate_redirect_files(output_dir, versions, latest_tag)
    if layout.site_dir != source_dir / "_site":
        record_site_ownership(output_dir)

    return {
        "success": len(errors) == 0,
        "versions_built": versions_built,
        "pages_by_version": pages_by_version,
        "timings_by_version": timings_by_version,
        "warnings": warnings,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Platform redirect file generation
# ---------------------------------------------------------------------------


def generate_redirect_files(
    output_dir: Path,
    versions: list[VersionEntry],
    latest_tag: str,
) -> None:
    """
    Generate Netlify `_redirects` and Vercel `vercel.json` redirect files.

    Creates redirect rules for floating version aliases (`/v/latest/*`,
    `/v/stable/*`, `/v/dev/*`) that map to their target version paths.

    Parameters
    ----------
    output_dir
        The final `_site/` output directory.
    versions
        The ordered version entries.
    latest_tag
        The tag of the latest version.
    """
    latest = None
    dev = None
    for v in versions:
        if v.latest:
            latest = v
        if v.prerelease:
            dev = v

    aliases: dict[str, str] = {}
    if latest:
        target = "/" if latest.tag == latest_tag else f"/v/{version_url_segment(latest.tag)}/"
        aliases["latest"] = target
        aliases["stable"] = target
    if dev:
        target = "/" if dev.tag == latest_tag else f"/v/{version_url_segment(dev.tag)}/"
        aliases["dev"] = target

    # Skip aliases that collide with real version tags
    tag_set = {version_url_segment(v.tag) for v in versions}
    aliases = {k: v for k, v in aliases.items() if k not in tag_set}

    if not aliases:
        return

    # --- Netlify _redirects ---
    lines: list[str] = [
        "# Auto-generated by great-docs for version aliases",
        "# See: https://docs.netlify.com/routing/redirects/",
    ]
    for alias, target in sorted(aliases.items()):
        lines.append(f"/v/{alias}/*    {target}:splat    200")
    lines.append("")

    (output_dir / "_redirects").write_text("\n".join(lines), encoding="utf-8")

    # --- Vercel vercel.json ---
    rewrites = []
    for alias, target in sorted(aliases.items()):
        rewrites.append(
            {
                "source": f"/v/{alias}/:path*",
                "destination": f"{target}:path*",
            }
        )

    vercel_config: dict[str, Any] = {"rewrites": rewrites}
    (output_dir / "vercel.json").write_text(
        json.dumps(vercel_config, indent=2) + "\n", encoding="utf-8"
    )
