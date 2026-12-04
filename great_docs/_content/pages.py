"""Published destinations of authored pages"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from . import notebooks, site_root
from .naming import is_private_path, published_path, section_slug, section_strips_prefix

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from .._project.layout import Layout
    from ..config import Config
    from .user_guide import UserGuide


def output_destination(layout: Layout, output: str) -> Path:
    """
    Resolve a configured output path within the build directory

    Parameters
    ----------
    layout
        The project's directories.
    output
        A path relative to the build directory, such as a custom page directory's `output`.

    Returns
    -------
    :
        The resolved destination.

    Raises
    ------
    ValueError
        If `output` is absolute, contains `..` or resolves outside the build directory.
    """
    path = Path(output)
    destination = (layout.build_dir / path).resolve()
    if (
        path.is_absolute()
        or ".." in path.parts
        or not destination.is_relative_to(layout.build_dir.resolve())
    ):
        raise ValueError(f"Output path must remain inside the build directory: {output}")
    return destination


def section_destination(layout: Layout, section: Mapping[str, object]) -> Path | None:
    """
    Resolve a section's destination directory in the build tree

    Use `output` when set. Otherwise slug the section's `dir`. If `dir` is absolute or
    contains `..`, use its path relative to the package root. This preserves the name of a shared
    section when documentation sources are in a subdirectory. For a section outside the
    package, use only the directory name.

    Parameters
    ----------
    layout
        The project's directories.
    section
        An entry in the `sections` setting.

    Returns
    -------
    :
        The destination, or `None` when the entry has no string `dir`.
    """
    directory = section.get("dir")
    if not directory or not isinstance(directory, str):
        return None
    output = section.get("output")
    if isinstance(output, str):
        return output_destination(layout, output)
    source = Path(directory)
    if source.is_absolute() or ".." in source.parts:
        resolved = (layout.source_dir / source).resolve()
        source = (
            resolved.relative_to(layout.package_root)
            if resolved.is_relative_to(layout.package_root)
            else Path(source.name)
        )
    return output_destination(layout, section_slug(source.as_posix()))


@dataclass(frozen=True)
class PageRoot:
    """An authored page directory and its destination directory in the build tree"""

    source: Path
    """The resolved source directory"""

    destination: Path
    """The directory that receives the pages"""

    strip_prefix: bool
    """Whether published paths drop the numeric ordering prefix of every component"""

    prefer_markdown_index: bool = False
    """Whether a Markdown index takes the published address of a notebook index"""

    exclude_private: bool = False
    """Whether published page lookup omits dot-prefixed and underscore-prefixed paths"""


@dataclass(frozen=True)
class PageMap:
    """Published page paths indexed by their source paths"""

    homepage: Path
    """The page that the homepage sources publish as"""

    homepage_sources: frozenset[Path]
    """The resolved sources that publish as the homepage"""

    roots: tuple[PageRoot, ...]
    """The page directories, in the order a source is matched against them"""

    site_root: Mapping[Path, Path]
    """The destination of each page beside the configuration, by its resolved source"""

    navbar: Mapping[Path, Path]
    """Nested pages published at their source paths because a navbar entry links to them"""

    generated: tuple[site_root.GeneratedName, ...]
    """Paths reserved for generated files and configured content directories"""

    build_files: Mapping[Path, Path]
    """Execution inputs and their build paths, keyed by resolved source"""

    @classmethod
    def make(
        cls,
        config: Config,
        layout: Layout,
        guide: UserGuide | None,
        homepage: Iterable[Path],
        *,
        homepage_name: str = "index.qmd",
        navbar_sources: Iterable[Path] = (),
    ) -> PageMap:
        """
        Map a project's pages to their published paths

        The map covers the user guide, sections, custom pages, pages beside the
        configuration and nested pages named by navbar links.

        Parameters
        ----------
        config
            The project's configuration.
        layout
            The project's directories.
        guide
            The user guide, or `None` when the project has no guide pages.
        homepage
            The sources that publish as the homepage.
        homepage_name
            The file name of the published homepage.
        navbar_sources
            Existing nested pages named in navbar links.

        Returns
        -------
        :
            The page map, with roots ordered as user guide, sections, then custom pages. A
            page in more than one root publishes under the first matching root. A custom page
            directory whose `output` lies outside the build directory has no root.
        """
        roots: list[PageRoot] = []
        if guide is not None:
            roots.append(
                PageRoot(
                    guide["source_dir"].resolve(),
                    output_destination(layout, config.user_guide_output),
                    not guide.get("explicit", False),
                )
            )
        for entry in cast("list[object]", config.sections or []):
            if not isinstance(entry, dict):
                continue
            section = cast("Mapping[str, object]", entry)
            destination = section_destination(layout, section)
            if destination is not None:
                roots.append(
                    PageRoot(
                        (layout.source_dir / str(section["dir"])).resolve(),
                        destination,
                        section_strips_prefix(section),
                        prefer_markdown_index=True,
                        exclude_private=True,
                    )
                )
        for page in config.custom_pages:
            try:
                destination = output_destination(layout, page["output"])
            except ValueError:
                # Publishing the custom pages reports the escaping output as the build's failure
                continue
            roots.append(PageRoot((layout.source_dir / page["dir"]).resolve(), destination, False))
        source_dir = layout.source_dir.resolve()
        build_files = {
            (source_dir / path).resolve(): layout.build_dir / path
            for path in site_root.build_files(config, layout)
        }
        navbar_paths = {
            source: source.relative_to(source_dir)
            for source in navbar_sources
            if not any(source.is_relative_to(root.source) for root in roots)
        }
        raw_paths: set[str] = (
            set(site_root.select_files(config, layout).copies)
            if navbar_paths and config.site_root_files
            else set()
        )
        return cls(
            layout.build_dir / homepage_name,
            frozenset(source.resolve() for source in homepage),
            tuple(roots),
            {
                page.resolve(): layout.build_dir / page.name
                for page in site_root.find_pages(config, layout)
            },
            {
                source: layout.build_dir / relative
                for source, relative in navbar_paths.items()
                if relative.as_posix() not in raw_paths and source not in build_files
            },
            tuple(site_root.generated_names(config, layout)),
            build_files,
        )

    def destination(self, source: Path) -> Path | None:
        """
        Find the published path of an authored page

        Parameters
        ----------
        source
            The resolved path of the page's source.

        Returns
        -------
        :
            The page's destination in the build tree, or `None` if the page does not publish.
        """
        if source in self.homepage_sources:
            return self.homepage
        markdown_index = notebooks.markdown_index(source)
        if markdown_index is not None and markdown_index.resolve() in self.homepage_sources:
            return self.homepage
        if source in self.site_root:
            return self.site_root[source]
        for root in self.roots:
            if source.is_relative_to(root.source):
                canonical = markdown_index if root.prefer_markdown_index else None
                relative = (canonical or source).relative_to(root.source)
                published = published_path(relative, strip_prefix=root.strip_prefix)
                if root.exclude_private and is_private_path(published):
                    return None
                return root.destination / published
        return self.navbar.get(source)

    def private_include(self, destination: Path) -> Path | None:
        """
        Find the source of a private Markdown include named by its section's build path

        Quarto's project-root include syntax names a path relative to the build directory.
        Resolve it through the same path and ordering rules as a section's pages.
        """
        if destination.suffix not in {".qmd", ".md"}:
            return None
        for root in self.roots:
            if not root.exclude_private or not destination.is_relative_to(root.destination):
                continue
            relative = destination.relative_to(root.destination)
            if not is_private_path(relative):
                continue
            source = max(
                (
                    file
                    for file in root.source.rglob(f"*{relative.suffix}")
                    if file.is_file()
                    and published_path(
                        file.relative_to(root.source), strip_prefix=root.strip_prefix
                    )
                    == relative
                ),
                default=None,
            )
            if source is not None:
                return source
        return None

    def sources(self) -> dict[Path, Path]:
        """
        Find the authored source of each published file

        Files and directories whose names start with `_` or `.` are left out, as Quarto
        renders none of them.

        Returns
        -------
        :
            The resolved source of each file, by its destination in the build tree. When
            several sources publish to one destination, a homepage source wins, then a page
            beside the configuration, then the first in path order.
        """
        candidates = [*sorted(self.homepage_sources), *self.site_root]
        for root in self.roots:
            for directory, subdirectories, files in os.walk(root.source):
                subdirectories[:] = sorted(
                    d for d in subdirectories if not d.startswith(("_", "."))
                )
                candidates.extend(
                    Path(directory, name)
                    for name in sorted(files)
                    if not name.startswith(("_", "."))
                )
        candidates.extend(self.navbar)
        found: dict[Path, Path] = {}
        for source in candidates:
            destination = self.destination(source)
            if destination is not None and (
                source.name != notebooks.INDEX or destination.suffix == notebooks.SUFFIX
            ):
                _ = found.setdefault(destination, source)
        return found
