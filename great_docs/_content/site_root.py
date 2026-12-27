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

from .._build.ownership import RENDER_SCRIPTS_DIR
from .._yaml import locate_front_matter
from . import homepage as homepage_source
from . import notebooks
from . import pages as page_paths
from .naming import published_path

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from .._project.layout import Layout
    from ..config import Config
    from .sections import Section

__all__ = [
    "NOT_FOUND_PAGE",
    "Files",
    "GeneratedName",
    "build_files",
    "community_page_enabled",
    "find_generated",
    "find_pages",
    "generated_names",
    "generator_off_switch",
    "reference_name",
    "render_inputs",
    "remove_generated_page",
    "select_files",
    "strip_navbar_options",
    "unmatched_page_patterns",
    "user_guide_name",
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

    section_source: Path | None = None
    """The source directory whose files may share this section's output"""


_COMMUNITY_PAGE_SETTINGS = {
    "citation": "show_citation",
    "code-of-conduct": "show_code_of_conduct",
    "contributing": "show_contributing",
    "license": "show_licence",
    "roadmap": "show_roadmap",
    "security": "show_security",
}

_PROJECT_PAGES = {
    "changelog": "changelog.enabled",
    "package-info": "package_info_page.enabled",
    **_COMMUNITY_PAGE_SETTINGS,
}
"""The stems of replaceable project pages and the settings for their generators"""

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
    "assets": "copies `assets/` beside the configuration to `assets/`",
    RENDER_SCRIPTS_DIR: f"stages render scripts under `{RENDER_SCRIPTS_DIR}/`",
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
        if stem not in _COMMUNITY_PAGE_SETTINGS or community_page_enabled(config, stem)
    )
    names.extend(_llms_txt_names(config))
    if config.is_blood_project:
        names.append(GeneratedName("blood.xml", "writes `blood.xml` for Blood highlighting"))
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
    names.append(user_guide_name(config))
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
                        f"{directory}/",
                        f"publishes the section `{section['dir']}` there",
                        section_source=(layout.source_dir / str(section["dir"])).resolve(),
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


def user_guide_name(config: Config) -> GeneratedName:
    """Name the generated user guide directory for output validation"""
    directory = f"{config.user_guide_output}/"
    return GeneratedName(directory, f"writes the user guide under `{directory}`")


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


def find_generated(
    path: str, names: Iterable[GeneratedName], *, source: Path | None = None
) -> GeneratedName | None:
    """
    Find what Great Docs writes at a path relative to the site root

    Parameters
    ----------
    path
        The path, in POSIX form.
    names
        The names Great Docs writes, from `generated_names`.
    source
        The resolved source of a listed file. A section's files may share that section's
        output directory.

    Returns
    -------
    :
        The generated file at `path`, or a generated directory that contains it
        or needs it as a parent. Return `None` when Great Docs needs neither.
    """
    parts = PurePosixPath(path).parts
    for name in names:
        if (
            source is not None
            and name.section_source is not None
            and source.is_relative_to(name.section_source)
        ):
            continue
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
    either file setting lists, and files another setting reads, such as `skill.file`, are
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
    private = set(build_files(config, layout))
    return [
        path
        for path in sorted(source_dir.iterdir())
        if path.suffix in _PAGE_SUFFIXES
        and path.is_file()
        and not path.name.startswith(("_", "."))
        and path.name not in homepage_source.NAMES
        and path.resolve() not in consumed
        and path.name not in private
        and not any(fnmatch.fnmatch(path.name, pattern) for pattern in files)
    ]


@dataclass(frozen=True)
class Files:
    """The files that `site_root.files` publishes, relative to the configuration"""

    copy_sources: dict[str, str]
    """The source files to copy, keyed by their build paths"""

    resources_by_entry: dict[str, list[str]]
    """The paths and globs for Quarto to publish, keyed by the configured entry"""

    @property
    def copies(self) -> list[str]:
        """List the source paths of the files to copy"""
        return list(dict.fromkeys(self.copy_sources.values()))

    @property
    def resources(self) -> list[str]:
        """List the paths and globs Quarto publishes, in configured order"""
        return list(
            dict.fromkeys(path for paths in self.resources_by_entry.values() for path in paths)
        )

    @property
    def render_excludes(self) -> list[str]:
        """List the copied files Quarto publishes without rendering"""
        return render_inputs(self.copy_sources)


def render_inputs(paths: Iterable[str]) -> list[str]:
    """
    Select paths with extensions Quarto renders as pages
    """
    return [path for path in paths if Path(path).suffix.lower() in _RENDERED_SUFFIXES]


def build_files(config: Config, layout: Layout) -> list[str]:
    """
    Find execution inputs at their paths relative to the configuration
    """
    if not config.site_root_build_files:
        return []
    generated_dirs = layout.generated_dirs()
    return list(
        dict.fromkeys(
            PurePosixPath(path).as_posix()
            for entry in config.site_root_build_files
            for path in _matching_files(layout, entry, generated_dirs, setting="build_files")
        )
    )


def _matching_files(
    layout: Layout, entry: str, generated_dirs: Iterable[Path], *, setting: str
) -> list[str]:
    """
    Find files matched by a path or glob beside the configuration
    """
    root = layout.source_dir
    entry = entry.replace("\\", "/")
    if _GLOB.search(entry):
        return [
            path.relative_to(root).as_posix()
            for path in sorted(root.glob(entry))
            if path.is_file() and not any(path.resolve().is_relative_to(d) for d in generated_dirs)
        ]
    path = root / entry
    if path.is_dir():
        raise ValueError(
            f"site_root.{setting}: {entry} is a directory; list its files or a glob such as "
            f"{entry}/**"
        )
    return [entry] if path.is_file() else []


def select_files(config: Config, layout: Layout) -> Files:
    """
    Resolve the `site_root.files` entries against the files beside the configuration

    An entry that matches no file stays in the resources unchanged, so Quarto publishes
    the file a `pre_render` script writes into the build under that name. Files in a
    section follow its page directories to their published paths and retain an original
    path where the site already published them.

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
        If an entry names a directory or would replace another file or a section page.
    """
    return _select_files(config, layout)


def _select_files(
    config: Config, layout: Layout, names: list[GeneratedName] | None = None
) -> Files:
    copies: dict[str, str] = {}
    resources: dict[str, list[str]] = {}
    if not config.site_root_files:
        return Files(copies, resources)

    from . import sections as section_pages

    sections = section_pages.read(config, layout, report=lambda _: None)
    if names is None:
        names = generated_names(config, layout)
    section_directories: dict[Path, Path] = {}
    for section in sections:
        directories = {
            parent for page in section.files for parent in page.relative_to(section.source).parents
        }
        for directory in directories:
            published = section.destination / published_path(
                directory, strip_prefix=section.strip_prefix
            )
            _ = section_directories.setdefault((section.source / directory).resolve(), published)
    section_outputs = _section_page_outputs(sections, layout)

    generated_dirs = layout.generated_dirs()
    for entry in config.site_root_files:
        entry = entry.replace("\\", "/")
        matches = _matching_files(layout, entry, generated_dirs, setting="files")
        destinations: list[str] = []
        for source in matches:
            path = _support_file_path(source, layout, section_directories)
            # A section's source spelling may already be in use as a resource URL.
            keep_original = path != source and find_generated(source, names) is None
            writer = section_outputs.get(path)
            if writer is not None and not keep_original:
                raise ValueError(
                    f"Cannot publish {path} from site_root.files: {writer} publishes there"
                )
            paths = [source] if keep_original else []
            if writer is None:
                paths.append(path)
            for target in paths:
                previous = copies.setdefault(target, source)
                if previous != source and (
                    (layout.source_dir / previous).resolve()
                    != (layout.source_dir / source).resolve()
                ):
                    raise ValueError(
                        f"Cannot publish {previous} and {source} from site_root.files as {target}"
                    )
            destinations.extend(paths)
        resources[entry] = destinations or [entry]
    return Files(copies, resources)


def _support_file_path(source_path: str, layout: Layout, directories: Mapping[Path, Path]) -> str:
    source = layout.source_dir / source_path
    for directory in source.parents:
        destination = directories.get(directory.resolve())
        if destination is not None:
            published = destination / source.relative_to(directory)
            return published.relative_to(layout.build_dir).as_posix()
    return source_path


def _section_page_outputs(sections: list[Section], layout: Layout) -> dict[str, str]:
    outputs: dict[str, str] = {}
    for section in sections:
        for page in section.files:
            relative = published_path(
                page.relative_to(section.source), strip_prefix=section.strip_prefix
            )
            path = (section.destination / relative).relative_to(layout.build_dir)
            for output in (path, path.with_suffix(".html")):
                outputs[output.as_posix()] = f"{page.name} in section `{section.dir}`"
            for directory in path.parents:
                _ = outputs.setdefault(
                    directory.as_posix(), f"a page directory of section `{section.dir}`"
                )
        if section.index or section.blog:
            index = section.destination.relative_to(layout.build_dir) / "index.qmd"
            for output in (index, index.with_suffix(".html")):
                _ = outputs.setdefault(output.as_posix(), f"the index of section `{section.dir}`")
    return outputs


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
        other than a project page, or a file setting would conflict with another output.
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

    files = _select_files(config, layout, names)
    for path in files.resources:
        source_path = files.copy_sources.get(path)
        if source_path is None and _GLOB.search(path):
            continue
        source = (layout.source_dir / source_path).resolve() if source_path is not None else None
        generated = find_generated(path, names, source=source)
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

    private = build_files(config, layout)
    if not private:
        return

    from . import sections as section_pages
    from . import user_guide

    sections = section_pages.read(config, layout, report=lambda _: None)
    section_outputs = _section_page_outputs(sections, layout)
    page_sources = {source.resolve() for section in sections for source in section.files}
    if render_inputs(private) and (
        guide := user_guide.discover(config, layout, report=lambda _: None)
    ):
        page_sources.update(page["path"].resolve() for page in guide["files"])
    public_sources = {(layout.source_dir / source).resolve() for source in files.copies}
    public_resources = {PurePosixPath(path).as_posix() for path in files.resources}
    custom_pages = [(layout.source_dir / page["dir"]).resolve() for page in config.custom_pages]
    for path in private:
        source = (layout.source_dir / path).resolve()
        generated = find_generated(path, names, source=source)
        if generated is not None:
            raise ValueError(
                f"Cannot stage {path} from site_root.build_files: Great Docs {generated.writer}"
            )
        if path in public_resources or source in public_sources:
            raise ValueError(
                f"Cannot stage {path} from site_root.build_files: site_root.files publishes it"
            )
        if (
            path in published
            or path in section_outputs
            or source in page_sources
            or any(source.is_relative_to(directory) for directory in custom_pages)
        ):
            raise ValueError(
                f"Cannot stage {path} from site_root.build_files: a page publishes there"
            )


def community_page_enabled(config: Config, stem: str) -> bool:
    """Check whether the project enables the named community page generator"""
    return bool(config[_COMMUNITY_PAGE_SETTINGS[stem]])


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
        or `None` when `page` has no generated counterpart.
    """
    setting = _PROJECT_PAGES.get(page.stem)
    return f"{setting}: false" if setting is not None else None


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
