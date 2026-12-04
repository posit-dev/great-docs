"""
The Quarto command-line tool as great-docs runs it

Every command that runs Quarto first calls `ensure_installed`. A render runs in the Quarto
project's directory with the environment from `environment`, and reports the pages Quarto
starts, its warnings and how long each page took.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, cast

from .._subprocess import TEXT_MODE_KWARGS
from .steps import BuildError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from ..config import Config

__all__ = [
    "MIN_VERSION",
    "Progress",
    "QuartoNotFoundError",
    "RenderOutput",
    "QuartoVersionError",
    "RenderResult",
    "ensure_installed",
    "environment",
    "inspect_project",
    "installed_version",
    "is_transient_error",
    "page_timings",
    "parse_progress",
    "render",
    "render_error_detail",
]

# The bundled extensions set the stage at which their filters run, which
# Quarto's extension schema accepts from this release
MIN_VERSION = (1, 9, 18)
NO_FREEZE_ARGS = ("-M", "freeze:false")

# Quarto can fail while copying output in large projects when one process renames
# a file as another removes it. A retry can succeed after the filesystem race ends.
_MISSING_FILE = r"(?:No such file or directory(?: \(os error 2\))?|os error 2)"
_FAILED_RENAME = re.compile(rf"{_MISSING_FILE}[:,][ \t]+rename(?:[ \t]|$)", re.I | re.M)
_RENAME_FRAME = re.compile(r"^\s+at (?:[\w.]+\.)?renameSync\b", re.M)
_MISSING_BUILD_INPUT = re.compile(
    r"^ERROR\b.*? cannot open (.+): No such file or directory$"
    r"|^ERROR: .* \(os error 2\): (?:lstat|stat|open|readfile) '(.+)'$"
    r"|^could not find file (.+)\.$"
)

_PROGRESS = re.compile(r"\[\s*(\d+)/(\d+)\]\s+(.+)")
_ANSI = re.compile(r"\033\[[0-9;]*m")
_COLOUR_END = re.compile(r"\033\[(?:0|39)?m\s*$")
_WARNING = re.compile(r"^WARN(?:ING)?\b")
_WARNING_HEADING = re.compile(r"WARN(?:ING)?(?:\s+\(.*\))?\s*:?")
_OTHER_MESSAGE = re.compile(r"^(?:(?:error|fatal|info|debug|trace)\s*[:(]|Running script )", re.I)


class QuartoNotFoundError(BuildError):
    """A missing Quarto CLI"""


class QuartoVersionError(BuildError):
    """An installed Quarto CLI older than great-docs supports"""


def installed_version() -> tuple[int, ...] | None:
    """
    Read the version of the Quarto CLI on the `PATH`

    Returns
    -------
    :
        The version components, or `None` if Quarto fails to report a recognisable version.
    """
    try:
        proc = subprocess.run(
            ["quarto", "--version"],
            capture_output=True,
            timeout=30,
            check=True,
            **TEXT_MODE_KWARGS,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.match(r"\s*(\d+(?:\.\d+)*)", proc.stdout)
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def ensure_installed() -> None:
    """
    Check that a supported Quarto CLI is on the `PATH`

    A Quarto whose version cannot be read passes the check.

    Raises
    ------
    QuartoNotFoundError
        If Quarto is not on the `PATH`.
    QuartoVersionError
        If Quarto is older than `MIN_VERSION`.
    """
    if shutil.which("quarto") is None:
        raise QuartoNotFoundError(
            "Quarto was not found on your system. Quarto is a system-level "
            "dependency of great-docs and is not bundled with the Python package.\n\n"
            "See the troubleshooting guide:\n"
            "  https://posit-dev.github.io/great-docs/recipes/fix-common-build-errors.html\n\n"
            "Or fetch the binary programmatically by using your OS package (brew, yum, winget)."
        )
    version = installed_version()
    if version is not None and version < MIN_VERSION:
        found = ".".join(map(str, version))
        required = ".".join(map(str, MIN_VERSION))
        raise QuartoVersionError(
            f"great-docs requires Quarto {required} or later, but found Quarto {found}. "
            "Upgrade Quarto from https://quarto.org/docs/get-started/"
        )


def environment(config: Config) -> dict[str, str]:
    """
    Create the environment for Quarto and the Python it runs

    Use Python from a virtual environment in the project root (`.venv` or `venv`), falling
    back to the running interpreter. Prepend the project root and any existing `src/` and
    `python/` directories to `PYTHONPATH` so notebooks and pre-render scripts can import the
    package without installing it. Set `GREAT_DOCS_SOURCE_DIR` and `GREAT_DOCS_PACKAGE_ROOT`
    to the absolute paths of the configuration directory and the package root.

    Parameters
    ----------
    config
        The project's configuration.

    Returns
    -------
    :
        A copy of this process's environment with the source directories, `QUARTO_PYTHON`
        and `PYTHONPATH` set. `PYTHONUTF8` defaults to `1` so Python reads and writes UTF-8.
    """
    env = os.environ.copy()
    root = config.project_root
    env["GREAT_DOCS_SOURCE_DIR"] = str(config.config_path.resolve().parent)
    env["GREAT_DOCS_PACKAGE_ROOT"] = str(root.resolve())
    venv_pythons = (
        root / ".venv" / "bin" / "python",
        root / ".venv" / "Scripts" / "python.exe",
        root / "venv" / "bin" / "python",
        root / "venv" / "Scripts" / "python.exe",
    )
    env["QUARTO_PYTHON"] = next(
        (str(python) for python in venv_pythons if python.exists()), sys.executable
    )

    package_dirs = [str(root)]
    package_dirs += [str(root / name) for name in ("src", "python") if (root / name).is_dir()]
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join([*package_dirs, existing] if existing else package_dirs)

    _ = env.setdefault("PYTHONUTF8", "1")
    return env


class Progress(NamedTuple):
    """A page that Quarto has started to render"""

    current: int
    """Position of the page in the render, from 1"""

    total: int
    """Number of pages in the render"""

    page: str
    """Path of the page's output, relative to the project"""


def parse_progress(line: str) -> Progress | None:
    """
    Read page progress from a line of Quarto's output

    Parameters
    ----------
    line
        A line of output, which may contain terminal colour codes.

    Returns
    -------
    :
        The page's position, total page count and path, or `None` if the line contains no
        progress report.
    """
    match = _PROGRESS.search(_ANSI.sub("", line))
    if match is None:
        return None
    return Progress(int(match.group(1)), int(match.group(2)), match.group(3).strip())


@dataclass
class _Warning:
    """A diagnostic in progress and the page being rendered when it began"""

    page: str | None
    lines: list[str]
    allows_unindented: bool


class RenderOutput:
    """
    Read page progress, warnings and the output summary from a Quarto render

    A warning keeps the page active when its heading appeared. Its continuation lines
    come from the same stream as the heading, even when both streams report progress.
    Set `page` for a command that renders one input and omits page progress. A render
    with neither uses Quarto's output filename when available.
    """

    def __init__(
        self,
        on_page: Callable[[Progress], None],
        on_warning: Callable[[str], None] | None,
        *,
        page: str | None = None,
    ) -> None:
        self.on_page = on_page
        self.on_warning = on_warning
        self.page = page
        self.output_file: str | None = None
        self._warnings: dict[str, _Warning] = {}
        self._completed: list[_Warning] = []

    def feed(self, line: str, *, stream: str) -> None:
        """
        Read one line from stdout or stderr

        Quarto spans a multiline warning with a colour sequence and can put unindented
        paragraphs after a bare warning heading. Ordinary warnings accept indented
        continuations. A new diagnostic or progress report ends the previous warning.
        """
        plain = _ANSI.sub("", line).rstrip()
        text = plain.lstrip()
        progress = parse_progress(text) if text.startswith("[") else None
        if progress is not None:
            self._flush(stream)
            self.page = progress.page
            self.on_page(progress)
            return
        if text.startswith("Output created: "):
            self._flush(stream)
            self.output_file = text.removeprefix("Output created: ")
            return
        if _OTHER_MESSAGE.match(text):
            self._flush(stream)
            return
        if _WARNING.match(text):
            self._flush(stream)
            accepts_unindented = bool(
                _ANSI.match(line.lstrip()) or _WARNING_HEADING.fullmatch(text)
            )
            self._warnings[stream] = _Warning(self.page, [text], accepts_unindented)
        elif (warning := self._warnings.get(stream)) is not None:
            if not text or plain != text or warning.allows_unindented:
                warning.lines.append(plain)
            else:
                self._flush(stream)
        if _COLOUR_END.search(line):
            self._flush(stream)

    def finish(self) -> None:
        """Report collected warnings after both streams reach EOF"""
        for stream in tuple(self._warnings):
            self._flush(stream)
        if self.on_warning is None:
            return
        for warning in self._completed:
            text = "\n".join(warning.lines).rstrip()
            page = warning.page
            if page is None and self.page is None:
                page = self.output_file
            self.on_warning(f"{page}: {text}" if page else text)

    def _flush(self, stream: str) -> None:
        warning = self._warnings.pop(stream, None)
        if warning is not None:
            self._completed.append(warning)


def page_timings(stamps: Sequence[tuple[str, float]], ended: float) -> list[dict[str, Any]]:
    """
    Compute how long each page took to render

    Measure each page from its start until the next page starts. Measure the last page
    until the render ends.

    Parameters
    ----------
    stamps
        Each page and the `time.monotonic()` reading when Quarto started it, in order.
    ended
        The `time.monotonic()` reading when the render ended.

    Returns
    -------
    :
        One `{"page": ..., "seconds": ...}` entry per page, in order, with seconds rounded to
        milliseconds.
    """
    ends = [stamp for _, stamp in stamps[1:]] + [ended]
    return [
        {"page": page, "seconds": round(end - stamp, 3)}
        for (page, stamp), end in zip(stamps, ends, strict=False)
    ]


def is_transient_error(stderr: str) -> bool:
    """
    Recognise a missing-file failure during an output rename

    Parameters
    ----------
    stderr
        Quarto's standard error from the failed render.

    Returns
    -------
    :
        Whether Quarto failed on a filesystem race while copying its output.
    """
    plain = _ANSI.sub("", stderr)
    return bool(
        _FAILED_RENAME.search(plain)
        or (re.search(_MISSING_FILE, plain, re.I) and _RENAME_FRAME.search(plain))
    )


def inspect_project(
    project: Path, env: Mapping[str, str] | None, *, timeout: float | None = None
) -> dict[str, Any]:
    """
    Read Quarto's inspection data for a project

    Parameters
    ----------
    project
        The directory holding the project's `_quarto.yml`.
    env
        The environment for Quarto. `None` passes on this process's environment.
    timeout
        The time in seconds to wait for inspection, or `None` to wait indefinitely.

    Returns
    -------
    :
        The inspection data Quarto printed as JSON.

    Raises
    ------
    RuntimeError
        If Quarto reports an unsuccessful inspection.
    """
    result = subprocess.run(
        ["quarto", "inspect"],
        cwd=project,
        env=env,
        capture_output=True,
        timeout=timeout,
        **TEXT_MODE_KWARGS,
    )
    if result.returncode != 0:
        raise RuntimeError("quarto inspect failed: " + result.stderr.strip()[-2000:])
    return cast("dict[str, Any]", json.loads(result.stdout))


def render_error_detail(
    stderr: str,
    project: Path,
    source_dir: Path,
    env: Mapping[str, str] | None,
    *,
    page: str | None = None,
) -> str:
    """
    Explain how to stage a missing Quarto input that exists beside the configuration

    Keep Quarto's original error. Append a hint only when the reported path is
    absent from the build and a matching authored file exists.

    Parameters
    ----------
    stderr
        Quarto's standard error from the failed render.
    project
        The root of the generated project Quarto rendered.
    source_dir
        The directory containing the Great Docs configuration.
    env
        The environment for Quarto when inspection is needed to locate an input.
    page
        An individual input's path within the generated project when Quarto
        renders just that page and omits its usual progress lines.

    Returns
    -------
    :
        Quarto's error, with a staging hint when its missing path can be verified.
    """
    project = project.resolve()
    page_dir = Path(page).parent if page is not None else None
    for raw in stderr.splitlines():
        line = _ANSI.sub("", raw).strip()
        if progress := parse_progress(line):
            page_dir = Path(progress.page).parent
        match = _MISSING_BUILD_INPUT.fullmatch(line)
        if match is None:
            continue
        path = Path(next(group for group in match.groups() if group is not None))
        if not path.is_absolute():
            if page_dir is None:
                # Quarto omits progress when the project renders a single input.
                try:
                    inputs = inspect_project(project, env, timeout=10)["files"]["input"]
                    directories = {Path(item).parent for item in inputs}
                except (
                    OSError,
                    RuntimeError,
                    ValueError,
                    KeyError,
                    TypeError,
                    subprocess.TimeoutExpired,
                ):
                    return stderr
                if len(directories) != 1:
                    return stderr
                page_dir = directories.pop()
            path = project / page_dir / path
        try:
            missing = path.resolve()
            if not missing.is_relative_to(project) or missing.exists():
                continue
            relative = missing.relative_to(project)
            if (source_dir / relative).is_file():
                return (
                    f"{stderr}\n\nAdd `{relative.as_posix()}` to `site_root.files` "
                    "in your Great Docs configuration to copy it into the build."
                )
        except (OSError, RuntimeError, ValueError):
            continue
    return stderr


@dataclass(frozen=True)
class RenderResult:
    """The outcome of one `quarto render`"""

    returncode: int
    """Quarto's exit status"""

    stderr: str
    """Everything Quarto wrote to standard error"""

    page_timings: list[dict[str, Any]]
    """Each rendered page and its duration in seconds, as `page_timings` computes them"""

    reported_output: bool = False
    """Whether Quarto reported a final output file"""

    @property
    def failed_transiently(self) -> bool:
        """Whether the render failed in a way that a second attempt is likely to fix"""
        return self.returncode != 0 and is_transient_error(self.stderr)


def render(
    project: Path,
    env: Mapping[str, str] | None = None,
    *,
    on_page: Callable[[Progress], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
    no_execute: bool = False,
    no_freeze: bool = False,
) -> RenderResult:
    """
    Render a Quarto project once

    Report page starts and multiline warnings through callbacks, and discard other output.
    Keep standard error in the result. Page callbacks can run on either output thread.
    Warning callbacks run after the process output has been read.

    Parameters
    ----------
    project
        The directory holding the project's `_quarto.yml`.
    env
        The environment for Quarto. `None` passes on this process's environment.
    on_page
        Called as Quarto starts each page.
    on_warning
        Called with each warning and its page when known, without colour codes.
    no_execute
        Whether to render documentation pages without executing their code cells.
    no_freeze
        Whether to execute pages without using Quarto's freezer.

    Returns
    -------
    :
        Quarto's exit status, standard error, page timings and whether it reported
        an output file.

    Raises
    ------
    OSError
        If Quarto cannot be started.
    """
    command = ["quarto", "render"]
    if no_execute:
        command.append("--no-execute")
    if no_freeze:
        command.extend(NO_FREEZE_ARGS)
    process = subprocess.Popen(
        command,
        cwd=project,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        bufsize=1,
        **TEXT_MODE_KWARGS,
    )
    stamps: list[tuple[str, float]] = []
    stderr: list[str] = []

    def record_page(progress: Progress) -> None:
        stamps.append((progress.page, time.monotonic()))
        if on_page is not None:
            on_page(progress)

    output = RenderOutput(record_page, on_warning)

    def read_stderr() -> None:
        assert process.stderr is not None
        for line in process.stderr:
            stderr.append(line)
            output.feed(line, stream="stderr")

    reader = threading.Thread(target=read_stderr, daemon=True)
    reader.start()
    assert process.stdout is not None
    for line in process.stdout:
        output.feed(line, stream="stdout")
    _ = process.wait()
    reader.join(timeout=5)
    output.finish()
    return RenderResult(
        process.returncode,
        "".join(stderr),
        page_timings(stamps, time.monotonic()),
        output.output_file is not None,
    )
