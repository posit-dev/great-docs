"""
Page freezing and freeze cache persistence

Quarto reuses a page's cached results only while its source is unchanged. Pages are frozen
from the same sources a build renders. Each build stores its cache in its Quarto project.
The persisted cache beside the configuration preserves results for later builds. It stores
the latest version's results at its root and historical results in a subdirectory per version.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from functools import cache
from glob import has_magic
from pathlib import Path
from typing import TYPE_CHECKING, Any, NotRequired, TypedDict, cast
from urllib.parse import unquote, urlsplit

from yaml12 import read_yaml

from .._content.naming import strip_numeric_prefix
from .._subprocess import TEXT_MODE_KWARGS
from .._website import page_metadata
from .._yaml import split_front_matter
from . import quarto
from .ownership import RENDER_SCRIPTS_DIR, recognised_build_dirs, validate_tree_symlinks
from .steps import count_listed, run_steps

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from .._project.layout import Layout
    from .._website.seo.structured_data import StructuredData
    from ..config import Config
    from .log import BuildLog
    from .steps import Step

__all__ = [
    "find_page",
    "merge",
    "prepare",
    "record_edits",
    "render_page",
    "save",
    "write_page_metadata",
]

# Keep these names in sync with the restore script copied into Quarto projects.
_VERSIONS_DIR = "_versions"
_RESOURCES_DIR = "_gd_resources"
_OPTIONS = "_gd_options.json"
_PRESENTATION_KEYS = {"author", "body-classes", "bread-crumbs", "date", "date-modified"}


class _PageInput(TypedDict):
    """Hashes and source front matter before and after adding page metadata"""

    prepared: str
    rendered: str
    authored: str | None
    prepared_yaml: str
    rendered_yaml: str
    resources: NotRequired[list[str]]


def _quarto_hash(source: str) -> str:
    """Hash UTF-8 source with LF line endings, as Quarto does"""
    return hashlib.md5(source.replace("\r\n", "\n").encode(), usedforsecurity=False).hexdigest()


def _authored_hash(path: Path, page: page_metadata.Page) -> str | None:
    """Find the hash of an authored file with the same body and execution settings"""
    if not path.is_file():
        return None
    authored = path.read_bytes().decode("utf-8")
    metadata, body = split_front_matter(authored.replace("\r\n", "\n"))
    if body != page.body:
        return None
    original = {k: v for k, v in metadata.data.items() if k not in _PRESENTATION_KEYS}
    prepared = {k: v for k, v in page.front_matter.data.items() if k not in _PRESENTATION_KEYS}
    return _quarto_hash(authored) if original == prepared else None


def _freeze_mode(metadata: object) -> str | bool | None:
    if not isinstance(metadata, dict):
        return None
    data = cast("dict[object, object]", metadata)
    execute = data.get("execute")
    if execute is False:
        return False
    if isinstance(execute, dict):
        settings = cast("dict[object, object]", execute)
        if settings.get("enabled") is False:
            return False
        mode = settings.get("freeze", data.get("freeze"))
    else:
        mode = data.get("freeze")
    if isinstance(mode, bool):
        return mode
    return "auto" if mode == "auto" else None


def _missing_resources(
    page: page_metadata.Page, project_dir: Path, authored_dir: Path | None
) -> list[str]:
    """Find missing local files the page declares as images or resources"""
    paths = page.front_matter.strings("resources")
    if (image := page.front_matter.string("image")) and image != "auto":
        paths.append(image)
    candidates: list[str] = []
    for value in paths:
        if not value or not value.strip():
            continue
        try:
            url = urlsplit(value)
        except ValueError:
            continue
        name = unquote(url.path)
        if url.scheme or url.netloc or not name or has_magic(name) or "\x00" in name:
            continue
        root = project_dir if name.startswith("/") else page.path.parent
        target = (root / name.lstrip("/")).resolve()
        if not target.is_relative_to(project_dir) or target.exists() or target == project_dir:
            continue
        relative = target.relative_to(project_dir)
        if authored_dir is not None and (authored_dir / relative).exists():
            continue
        if relative.parts[0] in {"_freeze", "_site", ".quarto", RENDER_SCRIPTS_DIR} or (
            relative.name.startswith(("_", "."))
            or relative.suffix.lower() in {".qmd", ".md", ".rmd", ".ipynb"}
        ):
            continue
        candidates.append(relative.as_posix())
    return list(dict.fromkeys(candidates))


def write_page_metadata(
    project_dir: Path,
    quarto_config: dict[str, Any],
    config: Config,
    default: str | None,
    structured_data: StructuredData | None,
    *,
    authored_dir: Path | None = None,
    no_freeze: bool = False,
) -> None:
    """
    Write page metadata and record the source hashes used to reuse frozen results

    Keep the hash from before adding metadata as the cache identity, so changes to
    generated descriptions and social cards do not execute the page again.

    Parameters
    ----------
    project_dir
        The Quarto project to render.
    quarto_config
        Its Quarto configuration.
    config
        The Great Docs configuration.
    default
        The default description for pages with none of their own.
    structured_data
        The JSON-LD to add to eligible pages.
    authored_dir
        Documentation sources, when available, including their native Quarto cache.
    no_freeze
        Whether to write page metadata without checking or recording frozen results.
    """
    inputs: dict[str, _PageInput] = {}
    project_root = project_dir.resolve()

    @cache
    def directory_freeze(directory: Path) -> str | bool | None:
        if directory == project_dir.parent:
            return _freeze_mode(quarto_config)
        for name in ("_metadata.yml", "_metadata.yaml"):
            if (path := directory / name).is_file():
                try:
                    mode = _freeze_mode(read_yaml(path))
                except (OSError, ValueError):
                    break
                if mode is not None:
                    return mode
                break
        return directory_freeze(directory.parent)

    def record(page: page_metadata.Page, content: str) -> None:
        relative = page.path.relative_to(project_dir)
        stem = relative.with_suffix("")
        mode = _freeze_mode(page.front_matter.data)
        if mode is None:
            mode = directory_freeze(page.path.parent)
        resources = _missing_resources(page, project_root, authored_dir) if mode else []
        authored = None
        if authored_dir and (authored_dir / "_freeze" / stem / "execute-results").is_dir():
            authored = _authored_hash(authored_dir / relative, page)
        if content == page.content and authored is None and not resources:
            return
        prepared = _quarto_hash(page.content)
        inputs[stem.as_posix()] = {
            "prepared": prepared,
            "rendered": _quarto_hash(content),
            "authored": authored,
            "prepared_yaml": page.content.removesuffix(page.body),
            "rendered_yaml": content.removesuffix(page.body),
        }
        if resources:
            inputs[stem.as_posix()]["resources"] = resources

    _ = page_metadata.write_to_pages(
        project_dir,
        quarto_config,
        config,
        default,
        structured_data,
        record=None if no_freeze else record,
    )
    if inputs:
        options_path = project_dir / _OPTIONS
        options = _restore_options(project_dir)
        options["freeze_inputs"] = inputs
        _ = options_path.write_text(json.dumps(options), encoding="utf-8")


def record_edits(project_dir: Path, edits: Mapping[str, tuple[str, str]]) -> None:
    """
    Record changes to pages' front matter made after their page metadata

    Quarto renders the changed sources, so each page's frozen results must carry its new
    hash, while the cache keeps the identity the page had before the change.

    Parameters
    ----------
    project_dir
        The Quarto project to render.
    edits
        The source of each changed page before and after the change, which keeps its body,
        by input relative to the project.
    """
    if not edits:
        return
    options = _restore_options(project_dir)
    inputs: dict[str, _PageInput] = options.setdefault("freeze_inputs", {})
    for page, (before, after) in edits.items():
        body = split_front_matter(before)[1]
        stem = Path(page).with_suffix("").as_posix()
        if stem not in inputs:
            inputs[stem] = {
                "prepared": _quarto_hash(before),
                "rendered": "",
                "authored": None,
                "prepared_yaml": before.removesuffix(body),
                "rendered_yaml": "",
            }
        inputs[stem]["rendered"] = _quarto_hash(after)
        inputs[stem]["rendered_yaml"] = after.removesuffix(body)
    _ = (project_dir / _OPTIONS).write_text(json.dumps(options), encoding="utf-8")


def _restore_options(project_dir: Path) -> dict[str, Any]:
    """Read the options for restoring this build's freeze cache"""
    path = project_dir / _OPTIONS
    if not path.is_file():
        return {}
    return cast("dict[str, Any]", json.loads(path.read_text(encoding="utf-8")))


def _persist_result(source: Path, target: Path, page: _PageInput) -> bool:
    """Persist a matching result with its stable hash and authored front matter"""
    try:
        decoded: object = json.loads(source.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(decoded, dict):
        return False
    result = cast("dict[str, Any]", decoded)
    if result.get("hash") != page["rendered"]:
        return False
    result["hash"] = page["prepared"]
    execution: object = result.get("result")
    front_matter = page["rendered_yaml"]
    if front_matter and isinstance(execution, dict):
        output = cast("dict[str, Any]", execution)
        markdown: object = output.get("markdown")
        if isinstance(markdown, str) and markdown.startswith(front_matter):
            output["markdown"] = page["prepared_yaml"] + markdown[len(front_matter) :]
    _ = target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return True


def _save_resources(destination: Path, resource_dir: Path, page: _PageInput) -> int:
    """Save published files belonging to a matching frozen HTML result"""
    resources = page.get("resources", [])
    if not resources:
        return 0
    copied = 0
    resource_dir = resource_dir.resolve()
    cache = destination.resolve() / _RESOURCES_DIR / page["prepared"]
    for name in resources:
        asset = resource_dir / name
        target = cache / name
        if not asset.resolve().is_relative_to(resource_dir) or target.resolve() != target:
            continue
        if asset.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            _ = shutil.copy2(asset, target)
            copied += 1
        elif target.is_file():
            target.unlink()
    return copied


def prepare(steps: Iterable[Step], log: BuildLog, build_dir: Path) -> None:
    """
    Prepare the Quarto project with the build's steps before rendering

    Run preparation steps in build order, excluding steps that publish remote content.
    Number listed steps consecutively and count only the listed steps that run.

    Parameters
    ----------
    steps
        The build's preparation steps.
    log
        The build log that the steps write to.
    build_dir
        The working directory for steps that run the project's code.

    Raises
    ------
    BuildError
        If a step reports a failure. The log already contains the report.
    """
    local = [step for step in steps if not step.remote_content]
    log.total_steps = count_listed(local)
    run_steps(local, log, build_dir)


def find_page(build_dir: Path, page: str) -> Path | None:
    """
    Find the build directory's copy of an authored page

    The build may publish a page under another name: underscores become hyphens and a
    numeric ordering prefix is dropped (`24-freeze_demo.qmd` becomes `freeze-demo.qmd`). Try
    the authored file name first, then each published form.

    Parameters
    ----------
    build_dir
        The Quarto project's directory.
    page
        The page's path as the user gave it.

    Returns
    -------
    :
        The first file in the build directory with a matching name, or `None` if none matches.
    """
    name = Path(page).name
    hyphenated = name.replace("_", "-")
    names = (name, hyphenated, strip_numeric_prefix(name), strip_numeric_prefix(hyphenated))
    for candidate in dict.fromkeys(names):
        found = next(build_dir.rglob(candidate), None)
        if found is not None:
            return found
    return None


def render_page(config: Config, build_dir: Path, page: Path) -> subprocess.CompletedProcess[str]:
    """
    Render one Quarto page and execute its code, even if it is frozen

    Use the build's Quarto environment so the page runs with the same Python and can import
    the project's package without installing it.

    Parameters
    ----------
    config
        The project's configuration.
    build_dir
        The Quarto project's directory.
    page
        The page's source in the build directory.

    Returns
    -------
    :
        Quarto's exit status and captured output.
    """
    return subprocess.run(
        [quarto.executable(), "render", str(page.relative_to(build_dir))],
        cwd=build_dir,
        env=quarto.environment(config),
        capture_output=True,
        check=False,
        **TEXT_MODE_KWARGS,
    )


def merge(source: Path, destination: Path, *, rendered_pages: Iterable[Path] | None = None) -> int:
    """
    Merge freeze cache files while preserving destination files absent from the source

    Quarto stores several pages' results in each section directory. Copy files individually
    to preserve other pages in the destination. Ensure each non-empty copied JavaScript file
    ends with a newline.

    Parameters
    ----------
    source
        The cache to copy.
    destination
        The cache to update, created if missing.
    rendered_pages
        Pages refreshed by a page-only render. Cache their generated files from the Quarto
        project, where it may leave listing thumbnails. A complete build instead caches
        the published files of every rendered page.

    Returns
    -------
    :
        The number of files copied.
    """
    inputs = cast("dict[str, _PageInput]", _restore_options(source.parent).get("freeze_inputs", {}))
    resource_dir = source.parent / "_site"
    resource_stems = None
    if rendered_pages is not None:
        resource_dir = source.parent
        resource_stems = {
            path.relative_to(resource_dir).with_suffix("").as_posix() for path in rendered_pages
        }
    copied = 0
    for item in source.rglob("*"):
        if not item.is_file():
            continue
        relative = item.relative_to(source)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        stem = relative.parent.parent.as_posix()
        page = inputs.get(stem)
        if (
            page is not None
            and relative.parent.name == "execute-results"
            and item.suffix == ".json"
            and _persist_result(item, target, page)
        ):
            if item.name == "html.json" and (resource_stems is None or stem in resource_stems):
                copied += _save_resources(destination, resource_dir, page)
        else:
            _ = shutil.copy2(item, target)
        if target.suffix == ".js":
            data = target.read_bytes()
            if data and not data.endswith(b"\n"):
                _ = target.write_bytes(data + b"\n")
        copied += 1
    return copied


def save(layout: Layout) -> int | None:
    """
    Replace the persisted freeze cache with separate caches for each build

    Store the latest version's cache, or a non-versioned build's cache, at the root of
    the persisted cache. Store each historical version's cache under
    `_versions/<build directory name>/` so versions can cache different results for the
    same page.

    Parameters
    ----------
    layout
        The project's layout, which locates the build directories and the persisted cache.

    Returns
    -------
    :
        The number of files in the persisted cache, or `None` when no build has a cache.

    Raises
    ------
    ValueError
        If a cache contains a symlink.
    """
    persisted = layout.freeze_dir
    destinations = {layout.build_dir: persisted} | {
        build: persisted / _VERSIONS_DIR / build.name for build in recognised_build_dirs(layout)
    }
    caches = {
        build / "_freeze": destination
        for build, destination in destinations.items()
        if (build / "_freeze").is_dir()
    }
    if not caches:
        return None

    for directory in (persisted, *caches):
        validate_tree_symlinks(directory)
    if persisted.exists():
        shutil.rmtree(persisted)
    persisted.mkdir(parents=True)
    for source, destination in caches.items():
        _ = merge(source, destination)
    return sum(1 for path in persisted.rglob("*") if path.is_file())
