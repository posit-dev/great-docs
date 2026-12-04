"""
Repository links that name each page's authored source

Quarto composes the edit and source links of `website.repo-actions`, and the code-tools
source button of `code-tools: {source: repo}`, from each page's path in the build directory.
Those paths drop numeric prefixes and rename directories, such as `user_guide/01-overview.qmd`
becoming `user-guide/overview.qmd`, so they name no file in the repository. Before rendering,
Great Docs lists the authored source of every page, relative to the package root. After
rendering, `repo-links.py` replaces the build path in each of those links with the page's
authored source, and removes the links from pages that have no authored source, such as the
API reference. The issue link is left alone.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .._build.ownership import RENDER_SCRIPTS_DIR
from .._yaml import YamlValue

if TYPE_CHECKING:
    from .._content.pages import PageMap

__all__ = ["MANIFEST", "SCRIPT", "prepare"]

SCRIPT = "repo-links.py"
"""The post-render script that corrects links to authored pages"""

MANIFEST = "_gd_page_sources.json"
"""The authored source of each page, written to the build directory for the script"""

# Quarto's input formats that Great Docs publishes as pages
_INPUT_SUFFIXES = (".qmd", ".md", ".ipynb")


def prepare(
    build_dir: Path, quarto_config: dict[str, Any], pages: PageMap, package_root: Path
) -> int:
    """
    Arrange for the repository links to name each page's authored source

    Register the post-render script in `quarto_config` and write the script and its manifest
    into `build_dir`. Do nothing unless `website.repo-url` is set. No site-wide setting is
    needed, since a page can turn on the code-tools source button in its front matter or its
    directory's `_metadata.yml`. Run once every page is in the build directory.

    Parameters
    ----------
    build_dir
        The Quarto project directory.
    quarto_config
        The project's Quarto configuration, changed in place.
    pages
        The published paths of the authored pages.
    package_root
        The directory that the repository's file paths start from.

    Returns
    -------
    :
        The number of pages whose links name an authored source.
    """
    website: YamlValue = quarto_config.get("website")
    if not (isinstance(website, dict) and website.get("repo-url")):
        return 0

    # Custom page destinations are resolved paths, while the others follow `build_dir`
    project_dir, root = build_dir.resolve(), package_root.resolve()
    sources = {
        published.relative_to(project_dir).as_posix(): source.relative_to(root).as_posix()
        for destination, source in pages.sources().items()
        if destination.suffix in _INPUT_SUFFIXES
        and destination.is_file()
        and (published := destination.resolve()).is_relative_to(project_dir)
        and source.is_relative_to(root)
    }

    project: dict[str, Any] = quarto_config.setdefault("project", {})
    entry = f"{RENDER_SCRIPTS_DIR}/{SCRIPT}"
    post_render: YamlValue = project.get("post-render")
    if post_render is None:
        project["post-render"] = entry
    else:
        scripts: list[YamlValue] = post_render if isinstance(post_render, list) else [post_render]
        if entry not in scripts:
            project["post-render"] = [*scripts, entry]

    scripts_dir = build_dir / RENDER_SCRIPTS_DIR
    scripts_dir.mkdir(exist_ok=True)
    _ = shutil.copy2(Path(__file__).parents[1] / "assets" / SCRIPT, scripts_dir / SCRIPT)
    _ = (build_dir / MANIFEST).write_text(
        json.dumps(dict(sorted(sources.items())), indent=2) + "\n", encoding="utf-8"
    )
    return len(sources)
