"""
Build a Blood program and read its command line

A Blood program is a package whose `package.blood` names an `entry` function. `blood build`
compiles it into a temporary directory, so the project is left unchanged, and the program's
`--help` output is read like clap's: the `cli` library of Blood's standard library prints help
in clap's layout.
"""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .._langref.blood import BloodError, member_directories, read_manifest
from .._subprocess import TEXT_MODE_KWARGS
from . import clap
from .model import CliCommand

__all__ = ["BloodProgram", "Builder", "find_program", "read"]

_TIMEOUT = 300
"""Seconds `blood build` may take"""


@dataclass(frozen=True)
class BloodProgram:
    """A Blood package that builds into a program"""

    root: Path
    """The project's root directory, where `blood` runs"""

    package: str
    """The package's name, such as `demo.app`"""

    entry: str
    """The function the program starts in, such as `demo.app.main`"""

    @property
    def binary_name(self) -> str:
        """The file name `blood build` gives the program: the last part of the package's name"""
        return self.package.rsplit(".", 1)[-1]


Builder = Callable[[BloodProgram, Path], clap.HelpRunner]
"""Builds a program into a directory and gives a runner for the built program"""


def find_program(root: Path, program: str | None = None) -> BloodProgram | None:
    """
    Find the program to document in a Blood workspace or package

    Parameters
    ----------
    root
        The project's root directory.
    program
        The `blood_cli.program` setting: the name of the program's package.

    Returns
    -------
    :
        The named program, else the project's only program. `None` when no package of the
        project has an `entry`.

    Raises
    ------
    BloodError
        If `program` names no package of the project or names a library, or if `program` is
        not set and the project has more than one program.
    """
    manifests = [
        manifest
        for manifest in (read_manifest(directory) for directory in member_directories(root))
        if manifest is not None
    ]
    if program:
        manifest = next((m for m in manifests if m.name == program), None)
        if manifest is None:
            raise BloodError(f"No package `{program}` in the project; `blood_cli.program` names it")
        if not manifest.entry:
            raise BloodError(
                f"`{program}` is a library, not a program: its `package.blood` has no `entry`"
            )
        return BloodProgram(root=root, package=manifest.name, entry=manifest.entry)

    programs = [
        BloodProgram(root=root, package=m.name, entry=m.entry) for m in manifests if m.entry
    ]
    if len(programs) > 1:
        names = ", ".join(f"`{p.package}`" for p in programs)
        raise BloodError(
            f"The project has several programs ({names}); set `blood_cli.program` to the one "
            "to document"
        )
    return programs[0] if programs else None


def read(program: BloodProgram, *, executable: str, build: Builder | None = None) -> CliCommand:
    """
    Build a Blood program and read its command tree from its help

    Parameters
    ----------
    program
        The program.
    executable
        The `blood` program.
    build
        Builds the program, in place of `blood build`.

    Returns
    -------
    :
        The root command, named as the program's usage line names it, with each subcommand
        read from its own `--help` output.

    Raises
    ------
    BloodError
        If the program does not build or does not run.
    """
    builder = build or _blood_builder(executable)
    with tempfile.TemporaryDirectory(prefix="great-docs-blood-") as directory:
        run = builder(program, Path(directory))
        help_text = run(["--help"])
        if help_text is None:
            raise BloodError(f"`{program.binary_name} --help` did not run")
        name = clap.program_name(help_text) or program.binary_name
        cli = clap.parse(help_text, name, run)
    cli["entry_point_name"] = name
    return cli


def _blood_builder(executable: str) -> Builder:
    """
    Make a builder that runs `blood build`

    Parameters
    ----------
    executable
        The `blood` program.

    Returns
    -------
    :
        A builder that compiles a program's entry function into the directory, in the
        project's root, and gives a runner for the result.
    """

    def build(program: BloodProgram, directory: Path) -> clap.HelpRunner:
        binary = directory / program.binary_name
        command = [executable, "build", program.entry, "-o", str(binary)]
        try:
            result = subprocess.run(
                command,
                cwd=program.root,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=_TIMEOUT,
                check=False,
                **TEXT_MODE_KWARGS,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise BloodError(f"Could not run `blood build {program.entry}`: {error}") from None
        if result.returncode != 0:
            detail = (result.stderr.strip() or result.stdout.strip()) or (
                f"exit status {result.returncode}"
            )
            raise BloodError(f"`blood build {program.entry}` failed: {detail}")
        if not binary.is_file():
            raise BloodError(f"`blood build {program.entry}` wrote no program to {binary}")
        return clap.binary_runner(binary)

    return build
