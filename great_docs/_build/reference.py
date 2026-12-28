"""
Build steps for reference pages and cross-reference links

Write API, Blood API, Click, Go CLI, Rust CLI, Blood CLI and MCP reference pages with their
sidebars and navbar links. Keep the Python API reference on the build state for the text export and
interlinks, and close a failed attempt before retrying. Index documented names to resolve
cross-reference links. A selected member that cannot be imported is documented from static
analysis. An API reference extension error stops the build; only other failures of dynamic
introspection lead to the static-analysis retry.
"""

from __future__ import annotations

import os
import shutil
import sys
from typing import TYPE_CHECKING, cast

from yaml12 import read_yaml, write_yaml

from .._apiref.spec import ReferenceSpec
from .._cliref import click as cli_click
from .._cliref import render as cli_render
from .._reference import block as reference_block
from .._reference import discovery_cache
from .._reference import sections as reference_sections
from . import quarto
from .facts import source_links
from .steps import USER_CODE_ERRORS, Outcome, Skipped, StepError, print_warning

if TYPE_CHECKING:
    from pathlib import Path

    from .._apiref.api_reference import APIReference
    from .._cliref.model import CliCommand
    from .._project.layout import Layout
    from .._yaml import YamlScalar, YamlValue
    from ..config import Config
    from .log import BuildLog
    from .pipeline import Run

__all__ = [
    "add_api_block",
    "api",
    "api_config",
    "blood_api",
    "blood_cli",
    "cli",
    "copy_directory_metadata",
    "go_cli",
    "interlinks",
    "mcp",
    "rust_cli",
]


def _prepare_imports(config: Config) -> None:
    """
    Make the project's packages importable using Quarto's source paths

    Parameters
    ----------
    config
        The project's configuration.
    """
    for path in quarto.environment(config).get("PYTHONPATH", "").split(os.pathsep):
        if path and path not in sys.path:
            sys.path.insert(0, path)


def add_api_block(run: Run, config: Config, *, refresh: bool) -> None:
    """
    Discover the reference sections and record them in the Quarto project

    Skip the reference when disabled, when the project is not Python, or when no package name
    is detected. Warn for a missing package name. Use an explicit `reference` configuration
    when supplied; otherwise discover sections from the package's exports. When `refresh`
    is false, reuse valid cached sections. Skip when no sections are found. Record the
    reference specification for the remaining build steps.

    Parameters
    ----------
    run
        The build state, updated with the reference specification and the Quarto project
        metadata.
    config
        The project's configuration.
    refresh
        Whether to discover sections even when the cached sections are valid.

    Returns
    -------
    :
    """
    # An explicit `reference: false` disables API reference generation.
    if not config.reference_enabled:
        print("API reference disabled (reference: false), skipping")
        return

    # Non-Python projects have no importable Python package to introspect.
    if not config.is_python_project:
        print("API reference skipped (non-Python project)")
        return

    project = run.project
    if not project.name or not (importable_name := project.importable_name):
        print_warning("Could not detect the package name; skipping the API reference")
        return

    print(f"Adding API reference configuration for package: {project.name}")

    # Report module names that differ even after hyphens are replaced with underscores.
    if importable_name not in (project.name, project.name.replace("-", "_")):
        print(f"Detected module name: {importable_name}")

    if project.compiled_extension:
        print("Detected compiled extension package (PyO3/Rust/Cython)")
        print("Note: The package must be installed (`pip install -e .` or `maturin develop`)")
        print("      for API reference generation.")

    discovery = discovery_cache.sections(run.exports, importable_name, reuse=not refresh)
    run.api_discovery_reused = discovery.reused
    sections = discovery.sections
    if not sections:
        print("No documentable exports found — skipping API reference")
        return

    run.api_spec = ReferenceSpec(importable_name, sections)
    reference_block.configure(config, run.quarto_config, run.api_spec)
    # Navigation allocates collision suffixes before the reference pages are written.
    # Both stages need to resolve the same objects to choose the same labels.
    _prepare_imports(config)
    print("Added API reference configuration")


def copy_directory_metadata(source: Path, destination: Path) -> None:
    """
    Stage authored metadata for generated reference pages

    Prefer `_metadata.yml` when both spellings exist. Keep metadata already
    written by the build so generated pages retain their build markers.

    Parameters
    ----------
    source
        The reference output directory beside the documentation configuration.
    destination
        The generated reference directory in the Quarto project.
    """
    target = destination / "_metadata.yml"
    for name in ("_metadata.yml", "_metadata.yaml"):
        authored = source / name
        if authored.is_file():
            break
    else:
        return

    if not target.is_file():
        _ = shutil.copy2(authored, target)
        return

    metadata = read_yaml(authored)
    if metadata is None:
        return
    if not isinstance(metadata, dict):
        raise ValueError(f"Reference directory metadata must be a YAML mapping in {authored}")
    generated = cast("dict[YamlScalar, YamlValue]", read_yaml(target))
    write_yaml({**metadata, **generated}, target)


def api_config(run: Run) -> Outcome:
    """
    Report whether API reference discovery ran, reused the cache or was skipped

    Parameters
    ----------
    run
        The build state, including the discovered reference and cache reuse.

    Returns
    -------
    :
        The result line or skip reason.
    """
    if run.api_spec is None:
        return Skipped("no API reference")
    if run.api_discovery_reused:
        return "Reused cached API discovery"
    return "API reference discovered"


def api(
    run: Run, config: Config, layout: Layout, log: BuildLog
) -> tuple[Outcome, APIReference | None]:
    """
    Write the API reference pages and the inventory of documented objects

    Store each attempt's reference on `run` before generating it, and close an attempt
    that fails. Warn for each selected member that cannot be imported, which the
    reference documents from static analysis. When dynamic introspection fails elsewhere,
    such as for an object the configuration names, retry the whole reference once with
    static analysis and record the change in the generated Quarto metadata. An API reference
    extension failure propagates without a retry. Leave a successful reference open for
    the text export and interlinks; the build closes it.

    The reference sidebar links only to generated pages, so it leaves out the objects
    that the extension excludes.

    Parameters
    ----------
    run
        The build's reference specification and repository details for source links.
        Receives the reference for later steps and cleanup.
    config
        The project's configuration.
    layout
        The project's directories.
    log
        The build log.

    Returns
    -------
    :
        The result line or skip reason, and the API reference if one was generated.

    Raises
    ------
    StepError
        If the API reference cannot be generated.
    ExtensionError
        If the API reference extension fails during loading, setup, preparation,
        rendering or input fingerprinting.
    """
    spec = run.api_spec
    if spec is None:
        return Skipped("API reference disabled"), None

    from .._apiref._extension_loading import _ExtensionSource
    from .._apiref.api_reference import APIReference

    _prepare_imports(config)

    from .._apiref.resolve import ObjectNotFoundError

    # `ExtensionError` derives from none of these types, so a failing extension escapes
    # both attempts and is never retried with static analysis.
    failures = (*USER_CODE_ERRORS, ObjectNotFoundError)
    links = source_links(config, layout.package_root, run.project.repository, warn=print_warning)

    def build_reference(*, dynamic: bool | None = None) -> APIReference:
        """
        Generate the API reference and record it on the run

        Parameters
        ----------
        dynamic
            The introspection mode for this attempt, or `None` to use the site setting.

        Returns
        -------
        :
            The generated reference, after its members that fell back to static analysis
            are reported. A failed build closes its extension before the error propagates.
        """
        ref = APIReference(
            config,
            spec,
            dynamic=dynamic,
            source_links=links,
            extension_source=_ExtensionSource.make(config, layout.source_dir),
            output_root=layout.build_dir,
        )
        run.api_reference = ref
        try:
            ref.build()
        except BaseException:
            ref.close()
            raise
        reference_sections.prune_sidebar(run.quarto_config, ref)
        for fallback in ref.static_fallbacks:
            log.warn(f"Could not import {fallback.path}; documented it from static analysis")
            log.detail(fallback.reason)
        return ref

    try:
        ref = build_reference()
        return "API reference generated", ref
    except failures as e:
        if not config.dynamic:
            message = f"API reference build failed: {e}"
            raise StepError(message, detail=str(e)) from e
        failed = run.api_reference.failed_import if run.api_reference is not None else None
        cause = f"Could not import {failed}" if failed else "Dynamic introspection failed"
        log.warn(f"{cause}; documenting the whole API reference from static analysis")
        log.detail(str(e))
        if "api-reference" in run.quarto_config:
            run.quarto_config["api-reference"]["dynamic"] = False
    try:
        ref = build_reference(dynamic=False)
    except failures as e:
        raise StepError(f"API reference build failed: {e}") from e
    return "API reference generated (static analysis)", ref


def interlinks(
    run: Run,
    config: Config,
    layout: Layout,
    log: BuildLog,
    *,
    api_reference: APIReference | None,
) -> Outcome:
    """
    Write the index that resolves cross-reference links to documented names

    Parameters
    ----------
    run
        The current build, which supplies the package name.
    config
        The project's configuration.
    layout
        The project's directories.
    log
        The build log.
    api_reference
        The build's prepared API reference, or `None` without one. Its inventory
        supplies the names that objects claim, without loading another extension or
        rendering docstring bodies.

    Returns
    -------
    :
        The step's result line.
    """
    from .._interlinks import AliasClaims, build_project_index

    index, notes = build_project_index(
        layout.build_dir,
        config,
        run.project.name or "",
        AliasClaims.make(api_reference.items) if api_reference is not None else AliasClaims(),
    )
    for note in notes:
        log.detail(note)
    # A collision matters only where a page names it, which this step can't see, so name no
    # aliases here. `great-docs lint` reports each reference that hits one.
    if index.dropped:
        log.detail(
            f"{len(index.dropped)} short name(s) are claimed by more than one object; run "
            "`great-docs lint --check cross-refs` to find the references to qualify"
        )
    return f"Indexed {len(index.names)} name(s)"


def cli(run: Run, config: Config, layout: Layout) -> Outcome:
    """
    Write reference pages for the package's Click command-line interface

    Parameters
    ----------
    run
        The current build, which supplies the package and module names and records the
        pages' sidebar and navbar link.
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The result line or skip reason.
    """
    if not config.cli_enabled:
        return Skipped("CLI not enabled")
    package_name = run.project.name
    module = run.project.importable_name
    if not package_name or not module:
        return Skipped("no package detected")
    cli_info = cli_click.discover(
        module,
        layout.package_root,
        cli_module=config.cli_module,
        cli_name=config.cli_name,
        display_name=package_name,
        report=print,
    )
    if not cli_info:
        return Skipped("no Click CLI found")
    return _write_cli_pages(run, config, layout, cli_info, "CLI")


def go_cli(run: Run, config: Config, layout: Layout) -> Outcome:
    """
    Write reference pages for the project's Go command-line interface

    Parameters
    ----------
    run
        The current build, which records the pages' sidebar and navbar link.
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The result line or skip reason.
    """
    if not config.go_cli_enabled:
        return Skipped("Go CLI not enabled")
    from .._cliref.go import detect_go_cli_project, introspect_cobra_cli

    project = detect_go_cli_project(layout.package_root)
    if not project:
        return Skipped("no Go CLI project detected")
    cli_info = introspect_cobra_cli(project)
    if not cli_info:
        return Skipped("Go CLI introspection failed (is 'go' on PATH?)")
    return _write_cli_pages(run, config, layout, cli_info, "Go CLI", f" ({project.binary_name})")


def rust_cli(run: Run, config: Config, layout: Layout) -> Outcome:
    """
    Write reference pages for the project's Rust command-line interface

    Parameters
    ----------
    run
        The current build, which records the pages' sidebar and navbar link.
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The result line or skip reason.
    """
    if not config.rust_cli_enabled:
        return Skipped("Rust CLI not enabled")
    from .._cliref.rust import detect_rust_cli_project, introspect_rust_cli

    project = detect_rust_cli_project(layout.package_root)
    if not project:
        return Skipped("no Rust CLI project detected")
    cli_info = introspect_rust_cli(project)
    if not cli_info:
        return Skipped("Rust CLI introspection failed (is 'cargo' on PATH?)")
    return _write_cli_pages(
        run, config, layout, cli_info, "Rust CLI", f" ({project.binary_names[0]})"
    )


def blood_api(run: Run, config: Config, layout: Layout) -> Outcome:
    """
    Write the API reference of a Blood workspace or package

    Parameters
    ----------
    run
        The current build, which supplies the repository for source links and records the
        pages' sidebar and navbar link.
    config
        The project's configuration, including the `blood` settings.
    layout
        The project's directories. The package root holds `workspace.blood` or
        `package.blood`.

    Returns
    -------
    :
        The result line or skip reason. Links that name nothing and items without a doc are
        reported as warnings.

    Raises
    ------
    BloodError
        If `blood` cannot be found, fails or gives output that cannot be read.
    """
    if not config.is_blood_project:
        return Skipped("not a Blood project")
    if not config.reference_enabled:
        return Skipped("API reference disabled")
    from .._langref import blood, blood_signature
    from .._langref import render as langref_render

    root = layout.package_root
    if not blood.is_blood_project(root):
        return Skipped(f"no {blood.WORKSPACE_FILE} or {blood.PACKAGE_FILE} in {root}")
    executable = blood.find_executable(config.blood_executable)
    if executable is None:
        raise blood.BloodError(
            "No `blood` program on PATH or in ~/.blood/bin; set `blood.executable`"
        )
    api = blood.read(
        root,
        executable=executable,
        packages=config.blood_packages,
        exclude=config.blood_exclude,
        report=print_warning,
    )
    if not api.packages:
        return "No Blood packages to document"
    links = source_links(config, root, run.project.repository, warn=print_warning)
    wrap = config.callable_signatures_wrap
    written = langref_render.write_pages(
        config,
        layout.build_dir,
        api,
        declaration=lambda item: blood_signature.declaration(item, wrap),
        project_root=root,
        source=links,
    )
    run.contributions.append(langref_render.contribution(config, written.sidebar))
    run.language_reference = api.language
    if written.unresolved:
        names = ", ".join(f"`{name}`" for name in sorted(written.unresolved))
        count = sum(written.unresolved.values())
        print_warning(f"{count} doc link(s) name nothing in the reference: {names}")
    if written.undocumented:
        print_warning(f"{len(written.undocumented)} public item(s) have no doc")
    n_items = sum(len(package.items) for package in api.packages)
    return (
        f"{len(written.paths)} Blood reference page(s): "
        f"{len(api.packages)} package(s), {n_items} item(s)"
    )


def blood_cli(run: Run, config: Config, layout: Layout) -> Outcome:
    """
    Write reference pages for the command line of the project's Blood program

    Parameters
    ----------
    run
        The current build, which records the pages' sidebar and navbar link.
    config
        The project's configuration, including the `blood_cli` settings and
        `blood.executable`.
    layout
        The project's directories. The package root holds `workspace.blood` or
        `package.blood`.

    Returns
    -------
    :
        The result line or skip reason.

    Raises
    ------
    BloodError
        If `blood` cannot be found, `blood_cli.program` names no program of the project, the
        project has several programs and `blood_cli.program` is not set, or the program does
        not build or run.
    """
    if not config.blood_cli_enabled:
        return Skipped("Blood CLI not enabled")
    from .._cliref import blood as blood_cli_ref
    from .._langref import blood

    root = layout.package_root
    program = blood_cli_ref.find_program(root, config.blood_cli_program)
    if program is None:
        return Skipped(f"no Blood program in {root}")
    executable = blood.find_executable(config.blood_executable)
    if executable is None:
        raise blood.BloodError(
            "No `blood` program on PATH or in ~/.blood/bin; set `blood.executable`"
        )
    cli_info = blood_cli_ref.read(program, executable=executable)
    name = cli_info.get("entry_point_name") or cli_info["name"]
    return _write_cli_pages(run, config, layout, cli_info, "Blood CLI", f" ({name})")


def _write_cli_pages(
    run: Run, config: Config, layout: Layout, cli_info: CliCommand, kind: str, suffix: str = ""
) -> Outcome:
    """
    Write CLI reference pages and record their sidebar and the Reference navbar link

    Parameters
    ----------
    run
        The current build, which records the sidebar and navbar link.
    config
        The project's configuration.
    layout
        The project's directories.
    cli_info
        The command tree to document.
    kind
        The interface label in the result line, such as `"Go CLI"`.
    suffix
        Text appended to the result line, such as the binary's name.

    Returns
    -------
    :
        The step's result line.
    """
    cli_files = cli_render.write_pages(config, layout, cli_info, report=print)
    if not cli_files:
        return f"No {kind} pages generated"
    run.contributions.append(cli_render.contribution(config, cli_files))
    run.has_cli_reference = True
    n_pages = cli_render.count_pages(cli_files)
    print(f"Updated sidebar with {n_pages} CLI reference page(s)")
    return f"{n_pages} {kind} reference page(s){suffix}"


def mcp(run: Run, config: Config, layout: Layout) -> Outcome:
    """
    Write reference pages and a discovery manifest for the project's MCP server

    Parameters
    ----------
    run
        The current build, which supplies the package name and repository and records the
        pages' sidebar.
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The result line or skip reason.
    """
    if not config.mcp_enabled:
        return Skipped("MCP not enabled")
    from .._mcpref import build as mcp_build

    mcp_info = mcp_build.discover_server(config, run.project.importable_name)
    if not mcp_info:
        return Skipped("no MCP server found")
    repo_url = run.project.repository.url if run.project.repository else None
    mcp_files = mcp_build.build_mcp_reference(config, mcp_info, layout, run.project.name, repo_url)
    if not mcp_files:
        return "No MCP pages generated"
    run.contributions.append(mcp_build.contribution(config, mcp_files))
    print(f"Updated sidebar with {cli_render.count_pages(mcp_files)} MCP reference page(s)")
    return f"{len(mcp_info.get('tools', []))} MCP tool page(s) + manifest"
