"""
Rust CLI project detection and command extraction

Projects using clap, structopt, argh or custom command parsers expose their command structure
through `--help`. The `clap` module reads that help into the shared page model, so the same
renderer can write pages for every language.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import clap
from .model import CliCommand


@dataclass
class RustCliProject:
    """Metadata about a detected Rust CLI project."""

    project_root: Path
    package_name: str  # from [package].name in Cargo.toml
    binary_names: list[str] = field(default_factory=list[str])  # [[bin]] names, or inferred
    uses_clap: bool = False  # True when clap appears in [dependencies]


def detect_rust_cli_project(project_root: Path) -> RustCliProject | None:
    """
    Detect whether *project_root* is a documentable Rust CLI project

    A project is considered documentable when it has a `Cargo.toml` at the root with a
    `[package]` section and at least one binary target (explicit `[[bin]]` or `src/main.rs`).

    Parameters
    ----------
    project_root
        Directory to inspect.

    Returns
    -------
    :
        Detected project info, or `None` if the directory is not a Rust CLI project.
    """
    cargo_toml = project_root / "Cargo.toml"
    if not cargo_toml.exists():
        return None

    cargo_text = _read_cargo_toml(cargo_toml)
    if cargo_text is None:
        return None

    package_name = _parse_package_name(cargo_text)
    if not package_name:
        return None

    binary_names = _find_binary_targets(project_root, cargo_text, package_name)
    if not binary_names:
        return None

    return RustCliProject(
        project_root=project_root,
        package_name=package_name,
        binary_names=binary_names,
        uses_clap=_uses_clap(cargo_text),
    )


# ---------------------------------------------------------------------------
# Internal helpers – file-system / static analysis
# ---------------------------------------------------------------------------


def _read_cargo_toml(cargo_toml: Path) -> str | None:
    """Read the Cargo.toml contents, returning ``None`` on failure."""
    try:
        return cargo_toml.read_text(encoding="utf-8")
    except OSError:
        return None


def _parse_package_name(cargo_text: str) -> str | None:
    """Extract the package name from Cargo.toml text.

    Looks for ``name = "..."`` under a ``[package]`` header. This is a lightweight regex-based
    parser that avoids requiring a TOML library.
    """
    in_package = False
    for line in cargo_text.splitlines():
        stripped = line.strip()
        if stripped == "[package]":
            in_package = True
            continue
        if in_package:
            if stripped.startswith("["):
                break
            m = re.match(r'^name\s*=\s*"([^"]+)"', stripped)
            if m:
                return m.group(1)
    return None


def _find_binary_targets(
    project_root: Path,
    cargo_text: str,
    package_name: str,
) -> list[str]:
    """
    Determine binary target names

    Search order:

    1. Explicit `[[bin]]` sections with `name = "..."`
    2. `src/main.rs` exists → binary name is the package name (Cargo default)

    Parameters
    ----------
    project_root
        Root of the Rust project.
    cargo_text
        Contents of Cargo.toml.
    package_name
        The [package].name value (used as fallback binary name).

    Returns
    -------
    :
        Binary names. Empty if no binary targets are found.
    """
    # Explicit [[bin]] entries
    bin_names: list[str] = []
    in_bin = False
    for line in cargo_text.splitlines():
        stripped = line.strip()
        if stripped == "[[bin]]":
            in_bin = True
            continue
        if in_bin:
            if stripped.startswith("["):
                in_bin = False
                continue
            m = re.match(r'^name\s*=\s*"([^"]+)"', stripped)
            if m:
                bin_names.append(m.group(1))
                in_bin = False

    if bin_names:
        return bin_names

    # Default: src/main.rs implies a single binary with the package name
    if (project_root / "src" / "main.rs").exists():
        return [package_name]

    return []


def _uses_clap(cargo_text: str) -> bool:
    """Return ``True`` when Cargo.toml lists ``clap`` as a dependency."""
    return bool(re.search(r"^\s*clap\s*=", cargo_text, re.MULTILINE))


# ---------------------------------------------------------------------------
# Binary build + CLI introspection
# ---------------------------------------------------------------------------


def build_rust_binary(
    rust_project: RustCliProject,
    binary_name: str | None = None,
    output_dir: Path | None = None,
) -> Path | None:
    """
    Compile a Rust CLI binary via `cargo build`

    Requires `cargo` to be on `PATH`.

    Parameters
    ----------
    rust_project
        The detected Rust CLI project.
    binary_name
        Which binary to build when the project produces multiple. Defaults to the first.
    output_dir
        Directory for the output binary. Defaults to a fresh tempdir so the project tree is
        never modified.

    Returns
    -------
    :
        Path to the compiled binary, or `None` if the build failed.
    """
    if output_dir is None:
        output_dir = Path(tempfile.mkdtemp(prefix="great-docs-rust-"))

    bin_name = binary_name or rust_project.binary_names[0]

    try:
        result = subprocess.run(
            [
                "cargo",
                "build",
                "--release",
                "--bin",
                bin_name,
                "--target-dir",
                str(output_dir / "_cargo_target"),
            ],
            cwd=str(rust_project.project_root),
            capture_output=True,
            text=True,
            timeout=300,
        )
    except FileNotFoundError:
        print("'cargo' not found on PATH; cannot build Rust binary")
        return None
    except subprocess.TimeoutExpired:
        print("cargo build timed out")
        return None

    if result.returncode != 0:
        print(f"cargo build failed:\n{result.stderr}")
        return None

    # cargo puts the binary under target-dir/release/<name>
    binary_path = output_dir / "_cargo_target" / "release" / bin_name
    if not binary_path.exists():
        print(f"Expected binary not found at {binary_path}")
        return None

    return binary_path


def introspect_rust_cli(rust_project: RustCliProject) -> CliCommand | None:
    """
    Build and run a Rust CLI to extract its command structure

    The command tree uses the shared CLI page model, so the same renderer can write pages
    for Click, Go and Rust commands.

    For projects with multiple binaries, the first binary is documented.

    Parameters
    ----------
    rust_project
        The detected Rust CLI project.

    Returns
    -------
    :
        CLI structure, or `None` if the binary could not be built or run.
    """
    bin_name = rust_project.binary_names[0]
    binary_path = build_rust_binary(rust_project, bin_name)
    if not binary_path:
        return None

    cli_info = _extract_clap_commands(binary_path, bin_name)
    if cli_info:
        cli_info["entry_point_name"] = bin_name
    return cli_info


# ---------------------------------------------------------------------------
# Help-text parsing (clap-flavoured)
# ---------------------------------------------------------------------------

# The helpers that read clap help, under the names they had here
_short_help = clap.short_help
_parse_clap_flag = clap.parse_option


def _extract_clap_commands(
    binary_path: Path,
    name: str,
    parent_args: list[str] | None = None,
    display_path: str | None = None,
) -> CliCommand | None:
    """
    Extract a clap command tree by running `--help` for each command

    Parameters
    ----------
    binary_path
        Path to the compiled binary.
    name
        Display name for this command node.
    parent_args
        Invocation tokens appended after the binary name to reach this subcommand.
    display_path
        Full command path, such as `"yamark git-filter"`. Use `name` when this is `None`.

    Returns
    -------
    :
        The command tree, or `None` if the help command times out or cannot run.
    """
    args = parent_args or []
    help_text = clap.binary_runner(binary_path)([*args, "--help"])
    if help_text is None:
        return None
    return _parse_clap_help(help_text, name, binary_path, args, display_path)


def _parse_clap_help(
    help_text: str,
    name: str,
    binary_path: Path,
    parent_args: list[str],
    display_path: str | None = None,
) -> CliCommand:
    """
    Parse clap help output into a command tree

    Subcommands are read by running the binary with `--help` after their names. See
    `clap.parse` for what the tree records.
    """
    return clap.parse(help_text, name, clap.binary_runner(binary_path), parent_args, display_path)
