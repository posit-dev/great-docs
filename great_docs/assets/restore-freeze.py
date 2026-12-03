import json
import os
import re
import shutil
from pathlib import Path

# Restore the persisted freeze cache before rendering this Quarto project.
# Version projects share a depth, so the relative cache path also applies to
# historical copies. Older generated projects use ancestor discovery.
#
# Historical caches live under `_versions/<build directory name>/`. Fall back to
# the latest version's cache at the root when a version has no cache of its own.
# Quarto reuses a cached result only when the page's source hash matches.
VERSIONS_DIR = "_versions"
RESOURCES_DIR = "_gd_resources"
build_dir = Path.cwd()


def _find_project_root(start: Path) -> Path:
    """
    Find the project root at or above `start`

    Parameters
    ----------
    start
        Directory where the search begins.

    Returns
    -------
    :
        Nearest directory containing `great-docs.yml`.

    Raises
    ------
    RuntimeError
        If the search reaches its directory limit without finding the file.
    """
    current = start
    for _ in range(10):  # safety limit
        if (current / "great-docs.yml").is_file():
            return current
        parent = current.parent
        if parent == current:
            break
        current = parent
    # Fallback: assume one level up (original behavior)
    return start.parent


project_root = _find_project_root(build_dir)
freeze_source = project_root / "_freeze"
options_path = build_dir / "_gd_options.json"
options = json.loads(options_path.read_text(encoding="utf-8")) if options_path.is_file() else {}
if options.get("freeze_dir"):
    freeze_source = (build_dir / options["freeze_dir"]).resolve()

version_source = freeze_source / VERSIONS_DIR / build_dir.name
if version_source.is_dir():
    freeze_source = version_source


def _skip_private_caches(directory: str, names: list[str]) -> list[str]:
    """
    Exclude historical caches and generated resources from Quarto's cache

    Parameters
    ----------
    directory
        Directory whose entries are about to be copied.
    names
        Names of the entries in `directory`.

    Returns
    -------
    :
        Entry names to exclude from the copy.
    """
    return [VERSIONS_DIR, RESOURCES_DIR] if Path(directory) == freeze_source else []


def _restore_resources(digest: str, resources: list[str]) -> None:
    """Restore declared files whose page can reuse a matching frozen result"""
    if not re.fullmatch(r"[0-9a-f]{32}", digest):
        return
    cache = freeze_source / RESOURCES_DIR / digest
    for name in resources:
        path = Path(name)
        if path.is_absolute() or ".." in path.parts:
            continue
        asset = cache / path
        target = build_dir / path
        if (
            asset.resolve() == asset
            and asset.is_file()
            and target.resolve() == target
            and not target.exists()
        ):
            target.parent.mkdir(parents=True, exist_ok=True)
            _ = shutil.copy2(asset, target)


def _restore_hashes(cache: Path, pages: dict[str, dict[str, str | list[str] | None]]) -> None:
    """
    Match reusable freeze results to the page sources Quarto will render

    Keep other results intact so Quarto applies its own invalidation rules.
    """
    full_render = os.environ.get("QUARTO_PROJECT_RENDER_ALL") == "1"
    for stem, page in pages.items():
        results = (cache / stem / "execute-results").resolve()
        if not results.is_relative_to(cache):
            continue
        for path in results.glob("*.json"):
            if path.is_symlink():
                continue
            try:
                result = json.loads(path.read_text(encoding="utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            frozen_hash = result.get("hash") if isinstance(result, dict) else None
            if not isinstance(frozen_hash, str) or frozen_hash not in (
                page["prepared"],
                page["authored"],
            ):
                continue
            resources = page.get("resources")
            if full_render and path.name == "html.json" and isinstance(resources, list):
                _restore_resources(frozen_hash, resources)
            if frozen_hash != page["rendered"]:
                result["hash"] = page["rendered"]
                _ = path.write_text(
                    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
                )


if freeze_source.is_dir():
    freeze_dest = build_dir / "_freeze"
    if freeze_dest.exists():
        shutil.rmtree(freeze_dest)
    shutil.copytree(freeze_source, freeze_dest, ignore=_skip_private_caches)
    _restore_hashes(freeze_dest, options.get("freeze_inputs", {}))
    n_items = sum(1 for _ in freeze_dest.rglob("*") if _.is_file())
    print(f"[pre-render] Restored _freeze/ ({n_items} cached files)")
else:
    print("[pre-render] No _freeze/ found, skipping")
