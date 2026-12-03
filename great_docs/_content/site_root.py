"""
Pages and files that publish at the site root from beside the configuration

A page beside the configuration publishes at its own name, as a Quarto project's root pages
do. Other files publish only when `site_root.files` lists them. Both share the site root
with what Great Docs writes there, which `generated_names` lists for every check that a
configured name must not replace.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, cast

from yaml12 import format_yaml

from .._yaml import locate_front_matter
from . import homepage as homepage_source
from . import notebooks
from . import pages as page_paths

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from .._project.layout import Layout
    from ..config import Config

__all__ = [
    "NOT_FOUND_PAGE",
    "Files",
    "GeneratedName",
    "find_generated",
    "find_pages",
    "generated_names",
    "generator_off_switch",
    "reference_name",
    "remove_generated_page",
    "select_files",
    "strip_navbar_options",
    "unmatched_page_patterns",
    "validate",
]

NOT_FOUND_PAGE = "404"
"""The stem of the page a web host serves for a missing address"""

_PAGE_SUFFIXES = (".qmd", ".md", notebooks.SUFFIX)
_RENDERED_SUFFIXES = {".qmd", ".md", ".markdown", ".rmd", ".rmarkdown", ".ipynb"}
_NAVBAR_OPTIONS = ("navbar", "navbar_after")
_GLOB = re.compile(r"[*?[]")


@dataclass(frozen=True)
class GeneratedName:
    """A file or directory that Great Docs writes at the site root"""

    path: str
    """The path relative to the site root, in POSIX form; a directory ends with `/`"""

    writer: str
    """
    What writes the path, as a clause that follows "Great Docs", such as "writes
    `sitemap.xml` while `seo.sitemap.enabled` is true"
    """

    replaceable: bool = False
    """Whether a page beside the configuration with the same stem replaces the generated page"""


_PROJECT_PAGES: dict[str, str | None] = {
    "changelog": "changelog.enabled: false",
    "citation": None,
    "code-of-conduct": None,
    "contributing": None,
    "license": None,
    "package-info": "package_info_page.enabled: false",
    "roadmap": None,
    "security": "show_security: false",
}
"""
The stems of the project pages that a page beside the configuration replaces, each with
the setting that stops Great Docs generating it, or `None` when no setting does
"""

_FILES = {
    "_quarto.yml": "writes the Quarto project configuration `_quarto.yml`",
    "index.qmd": "writes the homepage",
    "index.md": "writes the homepage",
    homepage_source.NOTEBOOK_INDEX: "writes the homepage",
    "index.html": "writes the homepage",
    "search.json": "has Quarto write the search index `search.json`",
    "objects.inv": "writes the interlinks inventory `objects.inv`",
    "gd-webmcp.json": "writes the WebMCP manifest `gd-webmcp.json`",
    "build-timings.json": "writes `build-timings.json`",
    "great-docs.scss": "writes the site's theme `great-docs.scss`",
    "pythonsignature.xml": "writes `pythonsignature.xml` for signature highlighting",
    "api-evolution-demo.json": "writes `api-evolution-demo.json`",
    "metadata.html": "writes the page metadata partial `metadata.html`",
    "reference-switcher.js": "writes `reference-switcher.js`",
    ".gitignore": "writes the build directory's `.gitignore`",
    "_gd_options.json": "writes `_gd_options.json`",
    "_gd_page_sources.json": "writes `_gd_page_sources.json`",
    "_gd_sidebars.json": "writes `_gd_sidebars.json`",
    "_gd_webmcp_pages.json": "writes `_gd_webmcp_pages.json`",
    "_page_status.json": "writes `_page_status.json`",
    "_tags.json": "writes `_tags.json`",
}
"""Files Great Docs may write at the site root in any build, with what writes each"""

_DIRECTORIES = {
    "user-guide": "writes the user guide under `user-guide/`",
    "assets": "copies `assets/` beside the configuration to `assets/`",
    "scripts": "writes its scripts and pre-render scripts under `scripts/`",
    "tags": "writes the tags index under `tags/`",
    "termshow": "writes rendered terminal recordings under `termshow/`",
    "notebooks": "writes marimo notebooks under `notebooks/`",
    "_shared": "writes files that pages share under `_shared/`",
    "_marimo_islands": "writes marimo islands under `_marimo_islands/`",
    "_extensions": (
        "writes Quarto extensions under `_extensions/`, its own and those in `_extensions/` "
        "beside the configuration"
    ),
    "_includes": "writes header includes under `_includes/`",
    "_gd_sidebars": "writes shared sidebars under `_gd_sidebars/`",
    "_freeze": "keeps Quarto's freeze cache under `_freeze/`",
    "_site": "renders the site into `_site/`",
    "site_libs": "has Quarto write the site's libraries under `site_libs/`",
    ".quarto": "has Quarto keep its state under `.quarto/`",
    ".well-known": "writes agent and MCP discovery files under `.well-known/`",
}
"""
Directories Great Docs may write at the site root in any build, with what writes each

The API reference directory is left out because `reference.output` names it.
"""


def generated_names(
    config: Config, layout: Layout, *, include_content_directories: bool = True
) -> list[GeneratedName]:
    """
    List the files and directories that Great Docs writes at the site root in this build

    Parameters
    ----------
    config
        The project's configuration, which enables optional outputs and names the
        directories that the API reference, sections and custom pages publish into.
    layout
        The project's directories.
    include_content_directories
        Whether to reserve the full destination of each section and custom page
        directory, including paths where the content writes nothing.

    Returns
    -------
    :
        The names. Files a build copies under their own names, such as a logo or a
        bibliography, are left out.
    """
    from .._website import scripts

    names = [GeneratedName(path, writer) for path, writer in _FILES.items()]
    names.extend(
        GeneratedName(script.name, f"writes the script or stylesheet `{script.name}`")
        for script in scripts.SCRIPTS
    )
    names.extend(
        GeneratedName(
            f"{stem}.html",
            f"generates `{stem}.html`; put `{stem}.qmd` beside the configuration to replace it",
            replaceable=True,
        )
        for stem in _PROJECT_PAGES
    )
    names.extend(_llms_txt_names(config))
    if config.sitemap_enabled:
        names.append(
            GeneratedName("sitemap.xml", "writes `sitemap.xml` while `seo.sitemap.enabled` is true")
        )
    if config.robots_enabled:
        names.append(
            GeneratedName("robots.txt", "writes `robots.txt` while `seo.robots.enabled` is true")
        )
    if config.skill_enabled:
        writer = "writes the skills page and `skill.md` while `skill.enabled` is true"
        names.extend(GeneratedName(path, writer) for path in ("skill.md", "skills.html"))
    if config.has_versions:
        names.extend(
            GeneratedName(path, f"writes `{path}` for the site's versions")
            for path in ("v/", "_version_map.json", "_redirects", "vercel.json")
        )

    names.append(reference_name(config))
    names.extend(GeneratedName(f"{name}/", writer) for name, writer in _DIRECTORIES.items())
    if not include_content_directories:
        return names
    build_dir = layout.build_dir.resolve()
    for entry in cast("list[object]", config.sections or []):
        if isinstance(entry, dict):
            section = cast("Mapping[str, object]", entry)
            destination = page_paths.section_destination(layout, section)
            if destination is not None and destination != build_dir:
                directory = destination.relative_to(build_dir).as_posix()
                names.append(
                    GeneratedName(
                        f"{directory}/", f"publishes the section `{section['dir']}` there"
                    )
                )
    for page in config.custom_pages:
        try:
            destination = page_paths.output_destination(layout, page["output"])
        except ValueError:
            # Publishing the custom pages reports the escaping output
            continue
        if destination != build_dir:
            directory = destination.relative_to(build_dir).as_posix()
            names.append(
                GeneratedName(f"{directory}/", f"publishes the custom pages `{page['dir']}` there")
            )
    return names


def reference_name(config: Config) -> GeneratedName:
    """
    Name the directory that the API reference publishes into

    Parameters
    ----------
    config
        The project's configuration, whose `reference.output` names the directory.

    Returns
    -------
    :
        The directory, as `generated_names` lists it.
    """
    directory = f"{config.reference_output}/"
    return GeneratedName(directory, f"writes the API reference under `{directory}`")


def _llms_txt_names(config: Config) -> list[GeneratedName]:
    """
    Reserve `llms.txt` and `llms-full.txt` for the settings that publish them

    The names stay reserved while the files are off or supplied by the project, so
    `llms_txt` remains the one place that decides what publishes there.

    Parameters
    ----------
    config
        The project's configuration.

    Returns
    -------
    :
        The two names, each with a writer that names its setting.
    """
    names: list[GeneratedName] = []
    for name, setting, source in (
        ("llms.txt", "llms_txt.index", config.llms_txt_index),
        ("llms-full.txt", "llms_txt.full", config.llms_txt_full),
    ):
        if not config.llms_txt_enabled:
            writer = f"reserves `{name}` for `{setting}`, which publishes your own"
        elif source is None:
            writer = f"generates `{name}`; set `{setting}` to publish your own"
        else:
            writer = f"publishes `{name}` from `{setting}`"
        names.append(GeneratedName(name, writer))
    return names


def find_generated(path: str, names: Iterable[GeneratedName]) -> GeneratedName | None:
    """
    Find what Great Docs writes at a path relative to the site root

    Parameters
    ----------
    path
        The path, in POSIX form.
    names
        The names Great Docs writes, from `generated_names`.

    Returns
    -------
    :
        The generated file at `path`, or a generated directory that contains it
        or needs it as a parent. Return `None` when Great Docs needs neither.
    """
    parts = PurePosixPath(path).parts
    for name in names:
        if name.path.endswith("/"):
            directory = PurePosixPath(name.path).parts
            if parts[: len(directory)] == directory or directory[: len(parts)] == parts:
                return name
        elif name.path == path:
            return name
    return None


def find_pages(config: Config, layout: Layout) -> list[Path]:
    """
    Find the pages beside the configuration that publish at the site root

    With `site_root.pages: null`, every `.qmd`, `.md` and `.ipynb` page publishes.
    At the package root, `.md` files are treated as repository documents. A list publishes the pages that match its names or globs, and
    `false` publishes none. Homepage sources, names starting with `_` or `.`, files that
    `site_root.files` lists, and files another setting reads, such as `skill.file`, are
    never pages.

    Parameters
    ----------
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The pages, sorted by name.
    """
    patterns = config.site_root_pages
    if patterns is False:
        return []
    candidates = _candidates(config, layout)
    if isinstance(patterns, list):
        return [path for path in candidates if any(fnmatch.fnmatch(path.name, p) for p in patterns)]
    suffixes = (
        (".qmd", notebooks.SUFFIX) if layout.source_dir == layout.package_root else _PAGE_SUFFIXES
    )
    return [path for path in candidates if path.suffix in suffixes]


def unmatched_page_patterns(config: Config, layout: Layout) -> list[str]:
    """
    List the `site_root.pages` entries that match no page

    Parameters
    ----------
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The entries, in configured order, or an empty list unless `site_root.pages` is a
        list.
    """
    patterns = config.site_root_pages
    if not isinstance(patterns, list):
        return []
    names = [path.name for path in _candidates(config, layout)]
    return [pattern for pattern in patterns if not fnmatch.filter(names, pattern)]


def _candidates(config: Config, layout: Layout) -> list[Path]:
    """
    List the Markdown pages and notebooks beside the configuration that may publish

    Parameters
    ----------
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The candidate pages, sorted by name.
    """
    source_dir = layout.source_dir
    if not source_dir.is_dir():
        return []
    consumed = {
        (source_dir / name).resolve()
        for name in (
            config.skill_file,
            config.skill_extra_body,
            *(entry.get("file") for entry in config.skill_skills),
            *(entry.get("file") for entry in config.include_in_header),
            config.llms_txt_index,
            config.llms_txt_full,
        )
        if isinstance(name, str) and name
    }
    files = config.site_root_files
    return [
        path
        for path in sorted(source_dir.iterdir())
        if path.suffix in _PAGE_SUFFIXES
        and path.is_file()
        and not path.name.startswith(("_", "."))
        and path.name not in homepage_source.NAMES
        and path.resolve() not in consumed
        and not any(fnmatch.fnmatch(path.name, pattern) for pattern in files)
    ]


@dataclass(frozen=True)
class Files:
    """The files that `site_root.files` publishes, relative to the configuration"""

    copies: list[str]
    """The existing files, copied to the same paths in the build"""

    resources: list[str]
    """The paths and globs for Quarto to publish unchanged, including names no file matches"""

    render_excludes: list[str]
    """The listed Markdown and notebook files, which Quarto must publish without rendering"""


def select_files(config: Config, layout: Layout) -> Files:
    """
    Resolve the `site_root.files` entries against the files beside the configuration

    An entry that matches no file stays in the resources unchanged, so Quarto publishes
    the file a `pre_render` script writes into the build under that name.

    Parameters
    ----------
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The files to copy and the entries for `project.resources` and `project.render`.

    Raises
    ------
    ValueError
        If an entry names a directory.
    """
    copies: list[str] = []
    resources: list[str] = []
    generated_dirs = layout.generated_dirs()
    for entry in config.site_root_files:
        entry = entry.replace("\\", "/")
        if _GLOB.search(entry):
            matches = [
                path.relative_to(layout.source_dir).as_posix()
                for path in sorted(layout.source_dir.glob(entry))
                if path.is_file()
                and not any(path.resolve().is_relative_to(d) for d in generated_dirs)
            ]
        elif (layout.source_dir / entry).is_dir():
            raise ValueError(
                f"site_root.files: {entry} is a directory; list its files or a glob such as "
                f"{entry}/**"
            )
        else:
            matches = [entry] if (layout.source_dir / entry).is_file() else []
        copies.extend(path for path in matches if path not in copies)
        resources.extend(path for path in matches or [entry] if path not in resources)
    render_excludes = [path for path in copies if Path(path).suffix.lower() in _RENDERED_SUFFIXES]
    return Files(copies, resources, render_excludes)


def validate(config: Config, layout: Layout) -> None:
    """
    Reject pages and files beside the configuration that would replace generated output

    A page may replace a project page, such as `contributing.qmd`, but no other page
    Great Docs generates. A file may replace nothing Great Docs writes.

    Parameters
    ----------
    config
        The project's configuration.
    layout
        The project's directories.

    Raises
    ------
    ValueError
        If two pages publish at the same address, a page would replace a generated page
        other than a project page, or a `site_root.files` entry or one of its matches is
        a path Great Docs writes or a page's published address.
    """
    names = generated_names(config, layout)
    config_name = layout.config_path.name

    published: dict[str, Path] = {}
    for page in find_pages(config, layout):
        address = f"{page.stem}.html"
        if address in published:
            raise ValueError(
                f"{published[address].name} and {page.name} beside {config_name} both publish "
                f"as {address}; rename or remove one"
            )
        published[address] = page
        generated = find_generated(address, names)
        if generated is not None and not generated.replaceable:
            raise ValueError(
                f"Cannot publish {page.name} beside {config_name}: Great Docs "
                f"{generated.writer}. Rename the page or start its name with `_`"
            )

    files = select_files(config, layout)
    for path in dict.fromkeys([*files.copies, *files.resources]):
        if _GLOB.search(path):
            continue
        generated = find_generated(path, names)
        if generated is not None:
            raise ValueError(
                f"Cannot publish {path} from site_root.files: Great Docs {generated.writer}. "
                "Remove it from the list or rename the file"
            )
        if path in published:
            raise ValueError(
                f"Cannot publish {path} from site_root.files: {published[path].name} beside "
                f"{config_name} publishes there"
            )


def generator_off_switch(page: Path) -> str | None:
    """
    Find the setting that stops Great Docs generating the project page `page` replaces

    Parameters
    ----------
    page
        The page beside the configuration.

    Returns
    -------
    :
        The setting as written in the configuration, such as `changelog.enabled: false`,
        or `None` when `page` replaces no project page or no setting stops its generation.
    """
    return _PROJECT_PAGES.get(page.stem)


def remove_generated_page(layout: Layout, page: Path) -> Path | None:
    """
    Remove the generated project page that a page beside the configuration replaces

    Parameters
    ----------
    layout
        The project's directories.
    page
        The page beside the configuration.

    Returns
    -------
    :
        The removed page in the build, or `None` when `page` replaces no project page or
        the build has none with its stem.
    """
    if page.stem not in _PROJECT_PAGES:
        return None
    for suffix in _PAGE_SUFFIXES:
        generated = layout.build_dir / f"{page.stem}{suffix}"
        if generated.is_file():
            generated.unlink()
            return generated
    return None


def strip_navbar_options(content: str) -> str:
    """
    Remove the navbar link request from a page's front matter

    Quarto reads `navbar` in front matter as its own option, so the request must not
    reach the published page.

    Parameters
    ----------
    content
        The page's text.

    Returns
    -------
    :
        The text without `navbar` and `navbar_after`. Front matter without either keeps
        its text; otherwise it is rewritten without them.
    """
    block = locate_front_matter(content)
    if block is None or not any(key in block.mapping for key in _NAVBAR_OPTIONS):
        return content
    front_matter = {
        key: value for key, value in block.mapping.data.items() if key not in _NAVBAR_OPTIONS
    }
    yaml = f"{format_yaml(front_matter)}\n" if front_matter else ""
    return f"---\n{yaml}---\n{content[block.end :]}"
