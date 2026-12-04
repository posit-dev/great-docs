"""
Validation and removal of a project's generated output

Builds replace the project's Quarto projects and site; uninstallation removes them. Both
operations refuse to touch a directory that Great Docs did not generate.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

from .._content import sections, site_root
from .._content.naming import section_strips_prefix, strip_numeric_prefix
from .._content.pages import output_destination, section_destination
from .._website import quarto_extensions
from .._website.ai_agents import llms_txt
from .ownership import recognised_build_dirs, validate_build_dir, validate_layout_outputs

if TYPE_CHECKING:
    from collections.abc import Callable

    from .._project.layout import Layout
    from ..config import Config

__all__ = ["remove", "validate"]


def validate(config: Config, layout: Layout) -> None:
    """
    Reject output conflicts and missing inputs before a build changes project files

    Parameters
    ----------
    config
        The project's configuration, which lists its versions, sections, user guide,
        custom pages and reference directory.
    layout
        The project's layout, which locates the build and site directories.

    Raises
    ------
    ValueError
        If a build, site or historical version directory exists but Great Docs did not
        generate it; if a version tag has an unsafe or shared directory or URL; or if
        `user_guide` or `custom_pages` names a directory that a `sections` entry publishes;
        or if a page or file beside the configuration would replace what Great Docs writes
        at the site root; or if `llms_txt.index` or `llms_txt.full` names a missing file;
        or if `reference.output` names a directory that Great Docs writes other pages into,
        or a section or custom pages directory publishes into the reference directory;
        or if a Quarto extension beside the configuration has the name of a bundled one.
    """
    validate_layout_outputs(layout)
    if config.versions:
        from .._versions.build import check_build_dir_collisions
        from .._versions.model import get_latest_version, parse_versions_config

        versions = parse_versions_config(config.versions)
        latest = get_latest_version(versions)
        latest_tag = latest.tag if latest else versions[0].tag
        check_build_dir_collisions(layout.build_dir, versions, latest_tag, layout)
        for entry in versions:
            validate_build_dir(layout.build_dir_for(entry.tag, latest_tag))
    _validate_section_claims(config, layout)
    _validate_content_outputs(config, layout)
    site_root.validate(config, layout)
    _ = llms_txt.project_files(config, layout)
    _validate_reference_output(config, layout)
    quarto_extensions.validate(layout)


def _validate_content_outputs(config: Config, layout: Layout) -> None:
    """Reject configured output directories that overlap another destination"""
    guide = config.user_guide
    guide_explicit = isinstance(guide, dict) and guide.get("output") is not None
    entries = cast("object", config.sections)
    sections_config = (
        [
            cast("dict[str, object]", entry)
            for entry in cast("list[object]", entries)
            if isinstance(entry, dict)
        ]
        if isinstance(entries, list)
        else []
    )
    if not guide_explicit and not any(entry.get("output") is not None for entry in sections_config):
        return

    generated = site_root.generated_names(config, layout, include_content_directories=False)
    guide_name = site_root.user_guide_name(config)
    reserved = [
        replace(name, path=name.path.casefold()) for name in generated if name != guide_name
    ]
    build_dir = layout.build_dir.resolve()
    destinations = [("user_guide.output", config.user_guide_output, guide_explicit)]
    for entry in sections_config:
        destination = section_destination(layout, entry)
        if destination is not None and destination != build_dir:
            destinations.append(
                (
                    f"sections ({entry['dir']})",
                    destination.relative_to(build_dir).as_posix(),
                    entry.get("output") is not None,
                )
            )

    for entry in config.custom_pages:
        if config["custom_pages"] is None and not (layout.source_dir / entry["dir"]).is_dir():
            continue
        try:
            destination = output_destination(layout, entry["output"])
        except ValueError:
            continue
        if destination != build_dir:
            destinations.append(
                (
                    f"custom_pages ({entry['dir']})",
                    destination.relative_to(build_dir).as_posix(),
                    False,
                )
            )

    for index, (key, output, configured) in enumerate(destinations):
        if not configured:
            continue
        if (clash := site_root.find_generated(output.casefold(), reserved)) is not None:
            raise ValueError(f"`{key}` publishes to '{output}/', but Great Docs {clash.writer}")
        directory = Path(output.casefold())
        for other_index, (other, other_output, _) in enumerate(destinations):
            if index == other_index:
                continue
            other_directory = Path(other_output.casefold())
            if directory.is_relative_to(other_directory) or other_directory.is_relative_to(
                directory
            ):
                raise ValueError(
                    f"`{key}` publishes to '{output}/', which overlaps "
                    f"'{other_output}/' from `{other}`"
                )


def _validate_reference_output(config: Config, layout: Layout) -> None:
    """
    Reject a reference directory that other pages publish into

    Parameters
    ----------
    config
        The project's configuration.
    layout
        The project's layout, which locates the build directory.

    Returns
    -------
    :

    Raises
    ------
    ValueError
        If a section or custom page directory publishes into the reference path,
        any of its parent directories would be a file, or the path lies in a
        directory reserved for other generated output.
    """
    reference_dir = output_destination(layout, config.reference_output)
    destinations = [
        (
            f"sections ({section.get('title') or section.get('dir')})",
            destination,
            layout.source_dir / section["dir"],
            section_strips_prefix(section),
        )
        for section in config.sections
        if (destination := section_destination(layout, section)) is not None
    ]
    explicit = config["custom_pages"] is not None
    for entry in config.custom_pages:
        source = layout.source_dir / entry["dir"]
        if not explicit and not source.is_dir():
            continue
        try:
            destination = output_destination(layout, entry["output"])
        except ValueError:
            # The custom pages step reports an output outside the build directory.
            continue
        destinations.append((f"custom_pages ({entry['dir']})", destination, source, False))
    for key, destination, source, strip_prefix in destinations:
        if destination.is_relative_to(reference_dir) or (
            reference_dir.is_relative_to(destination)
            and _content_occupies(source, reference_dir.relative_to(destination), strip_prefix)
        ):
            raise ValueError(
                f"`{key}` publishes into '{config.reference_output}/', the API reference "
                "directory; change its directory or `reference.output`"
            )
    reference = site_root.reference_name(config)
    generated = site_root.generated_names(config, layout, include_content_directories=False)
    other_names = (name for name in generated if name != reference)
    if (clash := site_root.find_generated(config.reference_output, other_names)) is not None:
        raise ValueError(
            f"`reference.output` is '{config.reference_output}', but Great Docs {clash.writer}; "
            "choose another name"
        )


def _content_occupies(source: Path, relative: Path, strip_prefix: bool) -> bool:
    """
    Check if authored content occupies a relative output directory or a parent file

    A section may publish a directory under its original name when it is an asset or
    under its unprefixed name when it contains pages. Reserve both possibilities.
    """
    candidates = [source]
    for part in relative.parts:
        candidates = [
            child
            for directory in candidates
            if directory.is_dir()
            for child in directory.iterdir()
            if child.name == part or (strip_prefix and strip_numeric_prefix(child.name) == part)
        ]
        if any(path.is_file() for path in candidates):
            return True
    return bool(candidates)


def _validate_section_claims(config: Config, layout: Layout) -> None:
    """
    Reject an explicit user guide or custom pages directory that is also a section

    Parameters
    ----------
    config
        The project's configuration.
    layout
        The project's layout, which locates the configured directories.

    Raises
    ------
    ValueError
        If `user_guide` or `custom_pages` names a directory that a `sections` entry
        publishes.
    """
    claimed = sections.source_dirs(config, layout)
    if not claimed:
        return

    package_root = layout.source_dir
    explicit: list[tuple[str, Path]] = []
    if config.user_guide_dir is not None:
        explicit.append(("user_guide", package_root / config.user_guide_dir))
    elif config.user_guide_is_explicit:
        # A list-form guide still reads its files from the conventional directory.
        for name in ("user_guide", "user-guide"):
            candidate = package_root / name
            if candidate.is_dir():
                explicit.append(("user_guide", candidate))
                break
    if config["custom_pages"] is not None:
        explicit.extend(
            ("custom_pages", package_root / entry["dir"]) for entry in config.custom_pages
        )

    for key, directory in explicit:
        if directory.resolve() in claimed:
            raise ValueError(
                f"Directory '{directory.relative_to(package_root)}' is claimed by both "
                f"`{key}` and `sections`; remove it from one of them"
            )


def remove(layout: Layout, *, report: Callable[[str], None]) -> None:
    """
    Remove the configuration and the output Great Docs generated

    Remove the configuration file, the default build directory and each historical version
    directory that Great Docs generated. If the configuration is in a subdirectory such as
    `docs/`, also remove its site directory and, if left empty, its build container. Keep
    historical directories that are symbolic links or that Great Docs did not generate.

    Parameters
    ----------
    layout
        The project's layout, which locates the configuration and the output.
    report
        A callback that receives a line for each path removed, except the site directory
        and the build container.

    Raises
    ------
    ValueError
        If the default build directory or the site directory exists but Great Docs did not
        generate it, or a generated directory contains a symbolic link. Nothing is removed.
    """
    validate_layout_outputs(layout)
    builds = [layout.build_dir, *recognised_build_dirs(layout)]

    config_path = layout.config_path
    if config_path.exists():
        config_path.unlink()
        report(f"Removed {os.path.relpath(config_path, layout.package_root)}")

    for build_dir in builds:
        if build_dir.exists():
            shutil.rmtree(build_dir)
            report(f"Removed {os.path.relpath(build_dir, layout.package_root)}/ directory")
    if layout.source_dir != layout.package_root:
        if layout.site_dir.exists():
            shutil.rmtree(layout.site_dir)
        container = layout.build_dir.parent
        if container.exists() and not any(container.iterdir()):
            container.rmdir()
