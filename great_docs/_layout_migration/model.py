"""Immutable migration operations and source fingerprints"""

from __future__ import annotations

import hashlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path


class MigrationError(ValueError):
    """Input that cannot be migrated without changing its meaning"""


class DuplicateYAMLKey(MigrationError):
    """
    A mapping with competing values for one key
    """


class Note(str):
    """A follow-up item or blocking conflict, grouped by category with an optional excerpt"""

    category: str
    path: Path | None
    line: int | None
    snippet: str | None

    def __new__(
        cls,
        message: str,
        *,
        category: str = "",
        path: Path | None = None,
        line: int | None = None,
        snippet: str | None = None,
    ) -> "Note":
        self = super().__new__(cls, message)
        self.category = category
        self.path = path
        self.line = line
        self.snippet = snippet
        return self


@dataclass(frozen=True)
class Move:
    """A source and its proposed destination"""

    source: Path
    destination: Path


@dataclass(frozen=True)
class Link:
    """A relative symlink to create at `path`, naming a file that stays where it is"""

    path: Path
    target: Path

    @property
    def text(self) -> str:
        """The link's contents: `target` relative to the directory that holds `path`"""
        return Path(os.path.relpath(self.target, self.path.parent)).as_posix()


@dataclass(frozen=True)
class Edit:
    """Proposed file bytes at the original path, before any moves"""

    path: Path
    before: bytes | None
    after: bytes


@dataclass(frozen=True)
class Migration:
    """A read-only migration preview with conflicts and retained inputs"""

    package_root: Path
    config_path: Path
    moves: tuple[Move, ...]
    edits: tuple[Edit, ...]
    fingerprints: tuple[tuple[Path, str], ...]
    blockers: tuple[Note, ...]
    follow_up: tuple[Note, ...]
    links: tuple[Link, ...] = ()


def fingerprint(path: Path) -> str:
    """
    Hash bytes, modes, and the complete directory inventory without following links

    Include missing paths and symlink targets as distinct states. Directory
    digests include every descendant's full relative path and state in sorted
    order, so changed hierarchy, added files, and removed files invalidate a
    preview. Ignore timestamps. Propagate read errors so callers cannot accept
    an incomplete inventory.

    Treat a character device that yields no bytes, such as `/dev/null`, as an
    empty input identified by its device number. Git reads such a device as an
    empty configuration file, and `GIT_CONFIG_GLOBAL=/dev/null` is its
    documented way to skip a configuration level. Reject other devices, FIFOs
    and sockets: what they yield can differ between reads.
    """
    digest = hashlib.sha256()

    def add(value: bytes) -> None:
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)

    def reads_empty(device: Path) -> bool:
        # Read without blocking, and without adopting a terminal as the
        # controlling terminal, so a terminal device cannot stall the check.
        descriptor = os.open(device, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY)
        try:
            return not os.read(descriptor, 1)
        finally:
            os.close(descriptor)

    def visit(item: Path) -> None:
        add(os.fsencode(item.relative_to(path).as_posix()))
        try:
            status = item.lstat()
        except FileNotFoundError:
            add(b"missing")
            return
        mode = status.st_mode
        add(str(mode).encode())
        if stat.S_ISLNK(mode):
            add(os.fsencode(os.readlink(item)))
        elif stat.S_ISREG(mode):
            try:
                add(item.read_bytes())
            except OSError as error:
                raise MigrationError(f"Cannot fingerprint {item}: {error}") from error
        elif stat.S_ISDIR(mode):
            for child in sorted(item.iterdir()):
                visit(child)
        elif stat.S_ISCHR(mode):
            try:
                empty = reads_empty(item)
            except OSError as error:
                raise MigrationError(f"Cannot fingerprint {item}: {error}") from error
            if not empty:
                raise MigrationError(f"Unsupported filesystem input: {item}")
            add(str(status.st_rdev).encode())
        else:
            raise MigrationError(f"Unsupported filesystem input: {item}")

    visit(path)
    return digest.hexdigest()


def absolute_path(path: Path) -> Path:
    """Normalise a path without concealing symlink components"""
    return Path(os.path.abspath(path))


def moved_path(path: Path, moves: tuple[Move, ...]) -> Path:
    """Resolve a source through its most specific directory move"""
    for move in sorted(moves, key=lambda move: len(move.source.parts), reverse=True):
        if path.is_relative_to(move.source):
            return move.destination / path.relative_to(move.source)
    return path


def check_symlinks(path: Path) -> None:
    """Reject linked path components before reading migration inputs"""
    for component in (path, *path.parents):
        if component.is_symlink():
            raise MigrationError(f"Migration path contains a symlink: {component}")


def tree_files(path: Path) -> list[Path]:
    """Inventory regular files and reject symlinks or unreadable directories"""
    check_symlinks(path)
    if path.is_file():
        return [path]
    if not path.is_dir():
        raise MigrationError(f"Migration source is not a file or directory: {path}")
    files: list[Path] = []
    for child in sorted(path.iterdir()):
        if child.name == "__pycache__":
            continue
        files.extend(tree_files(child))
    return files
