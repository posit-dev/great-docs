"""Inspect migration inputs and produce operations without writing files"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from great_docs._build.ownership import is_great_docs_build_dir, recognised_build_dirs
from great_docs._content import homepage as homepage_source
from great_docs._content import site_root
from great_docs._content.naming import (
    DEFAULT_USER_GUIDE_OUTPUT,
    section_slug,
    section_strips_prefix,
)
from great_docs._project import manifest as _manifest
from great_docs._project.layout import CONVENTIONAL_DOC_DIRS, Layout
from great_docs._project.manifest import ManifestError
from great_docs._project.model import package_name
from great_docs._website import branding, quarto_defaults
from great_docs._yaml import YamlMapping, YamlValue

from .content import (
    QUARTO_HTML_SETTINGS,
    ConfigMapping,
    ConfigPath,
    ContentDirectory,
    config_paths,
    local_path,
    read_config,
    rewrite_config,
    rewrite_document,
    set_config_values,
)
from .model import (
    DuplicateYAMLKey,
    Edit,
    Link,
    Migration,
    MigrationError,
    Move,
    Note,
    absolute_path,
    check_symlinks,
    fingerprint,
    moved_path,
    tree_files,
)
from .navigation import rebase_navigation

_OLD_SITE_PATH = re.compile(r"great-docs(?:-[\w.-]+)?[/\\]_site")
_OLD_BUILD_DIR = re.compile(r"great-docs(?:-[\w.-]+)?/")
_DOCUMENT_SUFFIXES = {".md", ".qmd", ".html", ".htm"}
_MANIFESTS = ("pyproject.toml", "setup.py", "setup.cfg", "go.mod", "Cargo.toml")
_RESERVED = {
    ".git",
    ".venv",
    ".great-docs-cache",
    "great-docs",
    "_quarto",
    "_site",
    "_freeze",
    "tests",
    "test-packages",
    "scripts",
}
# Maps each conventional discovery name checked below to the config field whose
# resolved source, sitting there already, is what that name would legitimately
# discover. An in-place source under any other field is not that role, however
# the two happen to overlap on disk today: it still gains this name's discovery
# once its own field stops pinning `source_dir` to somewhere else.
_DISCOVERY_ROLES: dict[str, ConfigPath] = {
    "user_guide": ("user_guide",),
    "user-guide": ("user_guide",),
    "custom": ("custom_pages",),
    "notebooks": ("marimo",),
    **{name: ("index",) for name in homepage_source.INDEX_NAMES},
}


def _git(root: Path, *args: str, input_bytes: bytes | None = None) -> bytes:
    result = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(root), *args],
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode not in {0, 1}:
        raise MigrationError(
            f"Cannot run git {args[0]}: local Git check exited {result.returncode}"
        )
    return result.stdout


def _ignored_paths(root: Path) -> frozenset[Path] | None:
    """
    Return every path Git ignores under `root`, or `None` outside a worktree

    `None` means "no ignore information available" rather than "nothing is
    ignored" — callers must treat it as "skip this check", matching how
    `_check_freeze_ignore_policy` already falls back outside a Git worktree.
    """
    if not any((parent / ".git").exists() for parent in (root, *root.parents)):
        return None
    output = _git(
        root, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z"
    )
    return frozenset(root / os.fsdecode(path).rstrip("/") for path in output.split(b"\0") if path)


def _check_freeze_ignore_policy(
    root: Path,
    destination: Path,
    paths: set[Path],
    retain: Callable[[Path], None],
    retain_policy: Callable[[Path], None],
) -> tuple[Path, ...]:
    """
    Refuse cache relocation when effective ignore rules would change

    Compare rules independently of the index so tracked cache files and
    untracked exceptions keep their existing policy. Retain the local and
    external rule inputs for application-time revalidation.
    """
    source = root / "_freeze"
    if any(path.name == ".gitignore" for path in paths):
        raise MigrationError(
            "Cannot preserve freeze ignore policy with nested cache .gitignore files; "
            "move those rules to the package .gitignore and preview again"
        )
    pairs = [(source / path, destination / "_freeze" / path) for path in paths | {Path(".")}]
    rules = {
        parent / ".gitignore"
        for pair in pairs
        for path in pair
        for parent in path.parents
        if parent.is_relative_to(root)
    }
    for path in sorted(rules):
        retain(path)
    if not any((parent / ".git").exists() for parent in (root, *root.parents)):
        harmless = {"great-docs/", "/great-docs/"}
        if any(
            line.strip() and not line.lstrip().startswith("#") and line.strip() not in harmless
            for path in rules
            if path.is_file()
            for line in path.read_text(encoding="utf-8").splitlines()
        ):
            raise MigrationError(
                "Cannot verify freeze ignore policy outside a Git worktree; "
                "initialise Git, check destination cache rules, and preview again"
            )
        return ()

    repository = Path(os.fsdecode(_git(root, "rev-parse", "--show-toplevel")).strip())
    for path in (root, *root.parents):
        if path.is_relative_to(repository):
            retain_policy(path / ".gitignore")
    for name in ("info/exclude", "config", "config.worktree", "HEAD", "index"):
        retain_policy(
            absolute_path(root / os.fsdecode(_git(root, "rev-parse", "--git-path", name)).strip())
        )
    shared_index = os.fsdecode(_git(root, "rev-parse", "--shared-index-path")).strip()
    if shared_index:
        retain_policy(absolute_path(root / shared_index))
    tracked = {
        root / os.fsdecode(path)
        for path in _git(root, "ls-files", "--cached", "-z", "--", "_freeze").split(b"\0")
        if path
    }
    config = _git(root, "config", "--show-origin", "--list").decode("utf-8")
    for line in config.splitlines():
        origin, separator, entry = line.partition("\t")
        if not separator or not origin.startswith("file:"):
            raise MigrationError(
                "Cannot verify freeze ignore policy from non-file Git configuration"
            )
        config_file = absolute_path(root / Path(origin[5:]).expanduser())
        retain_policy(config_file)
        key, _, value = entry.partition("=")
        if key.lower().startswith("includeif."):
            raise MigrationError(
                "Cannot verify freeze ignore policy with conditional Git includes; "
                "use unconditional policy configuration and preview again"
            )
        if key.lower() == "include.path":
            retain_policy(absolute_path(config_file.parent / Path(value).expanduser()))
    user_root = Path.home()
    xdg = Path(os.environ.get("XDG_CONFIG_HOME", str(user_root / ".config")))
    global_config = os.environ.get("GIT_CONFIG_GLOBAL")
    defaults = [xdg / "git/ignore"]
    defaults.extend(
        [Path(global_config)] if global_config else [user_root / ".gitconfig", xdg / "git/config"]
    )
    for path in defaults:
        retain_policy(path)
    excludes = os.fsdecode(_git(root, "config", "--path", "--get", "core.excludesFile")).strip()
    if excludes:
        retain_policy(absolute_path(root / Path(excludes).expanduser()))
    queries = [
        str(path.relative_to(root)) + ("/" if before.is_dir() or before == source else "")
        for before, after in pairs
        for path in (before, after)
    ]
    ignored = set(
        _git(
            root,
            "check-ignore",
            "--no-index",
            "-z",
            "--stdin",
            input_bytes=b"\0".join(os.fsencode(path) for path in queries) + b"\0",
        ).split(b"\0")
    )
    exceptions: set[Path] = set()
    tracked_destinations: set[Path] = set()
    unignored_untracked: set[Path] = set()
    for index in range(0, len(queries), 2):
        before, after = queries[index : index + 2]
        original = root / before
        if original in tracked:
            tracked_destinations.add(Path(after))
        elif original.is_file() and os.fsencode(after) not in ignored:
            unignored_untracked.add(Path(after))
        if original in tracked and os.fsencode(after) in ignored:
            details = _git(
                root,
                "check-ignore",
                "--no-index",
                "--verbose",
                "-z",
                "--stdin",
                input_bytes=os.fsencode(after) + b"\0",
            )
            fields = details.split(b"\0")
            relative = Path(after)
            freeze_root = destination.relative_to(root) / "_freeze"
            destination_parents = [parent for parent in freeze_root.parents if parent != Path(".")]
            ignored_parents = _git(
                root,
                "check-ignore",
                "--no-index",
                "-z",
                "--stdin",
                input_bytes=b"\0".join(
                    os.fsencode(parent.as_posix() + "/") for parent in destination_parents
                )
                + b"\0",
            )
            if (
                len(fields) < 4
                or os.fsdecode(fields[0]) != ".gitignore"
                or ignored_parents.strip(b"\0")
                or any(
                    (root / parent / ".gitignore").is_file()
                    for parent in relative.parents
                    if parent != Path(".")
                )
            ):
                raise MigrationError(
                    f"Migration would lose tracked cache status: {before} -> {after}. "
                    "Make the destination cache file addable in .gitignore and preview again"
                )
            exceptions.add(relative)
            continue
        if original.is_dir() and any(path.is_relative_to(original) for path in tracked):
            continue
        if original in tracked:
            continue
        if (os.fsencode(before) in ignored) != (os.fsencode(after) in ignored):
            raise MigrationError(
                f"Migration would change freeze ignore policy: {before} -> {after}. "
                "Adjust destination .gitignore rules to preserve ignored files and "
                "tracked exceptions, then preview again"
            )
    if exceptions and unignored_untracked:
        raise MigrationError(
            "Cannot preserve freeze ignore policy for untracked destination cache files; "
            "adjust destination .gitignore rules and preview again"
        )
    if exceptions and any(
        not all(re.fullmatch(r"[A-Za-z0-9._-]+", part) for part in path.parts)
        for path in tracked_destinations
    ):
        raise MigrationError(
            "Migration would lose tracked cache status with Git pattern characters in a "
            "destination path; make those cache files addable in .gitignore and preview again"
        )
    return tuple(sorted(tracked_destinations)) if exceptions else ()


def _overlaps(left: Path, right: Path) -> bool:
    return left.is_relative_to(right) or right.is_relative_to(left)


def _package_metadata(root: Path) -> tuple[str, list[Path]]:
    """
    Find the package name and source paths protected from migration

    Parameters
    ----------
    root
        The project root.

    Returns
    -------
    :
        The distribution name and the paths a migration must not move into or over. If no
        name is declared, the name is the only package directory at the root, or an empty
        string if there is no single package directory. The protected paths are `src`, the
        declared packages and package directories, every package directory at the root and
        the directory named after the package.

    Raises
    ------
    ManifestError
        A packaging file cannot be read or parsed.
    OSError
        The root cannot be listed.
    """
    manifest = _manifest.read(root)
    name = package_name(root, manifest) or ""
    sources: list[Path] = [root / "src"]
    sources.extend(
        absolute_path(root / directory)
        for directory in manifest["package_dirs"]
        if directory not in {"", "."}
    )
    sources.extend(root / package for package in manifest["declared_packages"])
    packages = [
        child
        for child in sorted(root.iterdir())
        if not child.name.startswith(".") and (child / "__init__.py").is_file()
    ]
    sources.extend(packages)
    if name:
        sources.append(root / name.replace("-", "_"))
    return name, sources


def _relative_section_dirs(sections: list[YamlValue]) -> list[tuple[int, str, YamlMapping]]:
    """
    Find the narrative sections whose directory is relative to the project

    Parameters
    ----------
    sections
        The configured `sections` entries.

    Returns
    -------
    :
        The position, directory, and options of each mapping entry whose
        `dir` is a relative path.
    """
    found: list[tuple[int, str, YamlMapping]] = []
    for index, section in enumerate(sections):
        if not isinstance(section, dict):
            continue
        options = YamlMapping(section)
        directory = options.string("dir")
        if directory is not None and not Path(directory).is_absolute():
            found.append((index, directory, options))
    return found


def _guide_source(
    config: ConfigMapping, root: Path, section_dirs: set[Path]
) -> tuple[Path, ConfigPath] | None:
    """Find the guide's relative source directory and its configuration field"""
    guide = config.get("user_guide")
    field: ConfigPath = ("user_guide",)
    if isinstance(guide, dict):
        field = ("user_guide", "dir")
        guide = guide.get("dir")
    if isinstance(guide, str):
        return (root / guide, field) if not Path(guide).is_absolute() else None
    for name in ("user_guide", DEFAULT_USER_GUIDE_OUTPUT):
        path = root / name
        if path not in section_dirs and (path.exists() or path.is_symlink()):
            return path, field
    return None


def _dedicated_directories(config: ConfigMapping, root: Path) -> list[tuple[Path, ConfigPath]]:
    selected: list[tuple[Path, ConfigPath]] = []
    sections = config.get("sections") or []
    if not isinstance(sections, list):
        raise MigrationError("Narrative sections must be a list of directory mappings")
    relative_sections = _relative_section_dirs(sections)
    section_dirs = {root / directory for _, directory, _ in relative_sections}
    if (guide := _guide_source(config, root, section_dirs)) is not None:
        selected.append(guide)
    for index, directory, _ in relative_sections:
        selected.append((root / directory, ("sections", index, "dir")))
    custom = config.get("custom_pages")
    if custom is None:
        if (root / "custom").exists() or (root / "custom").is_symlink():
            selected.append((root / "custom", ("custom_pages",)))
    else:
        for entry in custom if isinstance(custom, list) else [custom]:
            directory = entry.get("dir") if isinstance(entry, dict) else entry
            if isinstance(directory, str) and not Path(directory).is_absolute():
                selected.append((root / directory, ("custom_pages",)))
    marimo = config.get("marimo", False)
    if marimo is True or isinstance(marimo, dict) and marimo.get("enabled"):
        if (root / "notebooks").exists() or (root / "notebooks").is_symlink():
            # ("marimo",) is a sentinel tag, not a real YAML config path: the
            # notebook directory name ("notebooks") is a hardcoded convention, not a
            # string stored under the "marimo" key, so it never appears in
            # `content._PATH_FIELDS` and `rewrite_config` never rewrites it.
            selected.append((root / "notebooks", ("marimo",)))
    for path, _ in selected:
        check_symlinks(path)
    return [(absolute_path(path), field) for path, field in selected]


def _content_directories(
    config: ConfigMapping, root: Path, destination: Path | None = None
) -> tuple[ContentDirectory, ...]:
    """
    Map each recognised content root to its build-time rename and prefix rule

    An explicit output is relative to the configuration directory in each layout.
    """
    directories: list[ContentDirectory] = []
    sections = config.get("sections")
    relative_sections = _relative_section_dirs(sections if isinstance(sections, list) else [])
    section_dirs = {root / directory for _, directory, _ in relative_sections}
    if (guide := _guide_source(config, root, section_dirs)) is not None:
        settings = config.get("user_guide")
        output = YamlMapping(settings).string("output") if isinstance(settings, dict) else None
        order = settings.get("sections") if isinstance(settings, dict) else settings
        directories.append(
            ContentDirectory(
                guide[0],
                DEFAULT_USER_GUIDE_OUTPUT,
                not isinstance(order, list),
                Move(root / output, (destination or root) / output) if output else None,
            )
        )
    for _, directory, options in relative_sections:
        output = options.string("output")
        directories.append(
            ContentDirectory(
                root / directory,
                section_slug(directory),
                section_strips_prefix(options.data),
                Move(root / output, (destination or root) / output) if output else None,
            )
        )
    return tuple(directories)


def _exclusive_to_moving_content(
    candidates: list[Path],
    root: Path,
    moves: list[Move],
    content_directories: tuple[ContentDirectory, ...],
    generated: list[Path],
    blockers: list[Note],
) -> set[Path]:
    """Return which candidates are referenced only from content already moving"""
    try:
        ignored = _ignored_paths(root)
    except (OSError, MigrationError) as error:
        blockers.append(
            Note(
                f"Cannot inspect git ignore rules: {error}",
                category="Inputs That Could Not Be Inspected",
            )
        )
        ignored = None
    non_moving: set[Path] = set()
    for directory, children, names in os.walk(root, followlinks=False):
        parent = Path(directory)
        children[:] = [name for name in children if _walk_into(parent / name, generated, ignored)]
        for name in names:
            path = parent / name
            # A `documents` membership check is not enough here: `documents` also
            # holds README-style files that are *edited in place* rather than moved
            # (see `analyse`'s README loop), so it cannot distinguish moving content
            # from content that merely stays put and gets its links patched. Whether
            # a move would relocate the file is the only reliable test. Every
            # candidate's own subtree is included here too, so a file inside one
            # not-yet-decided candidate can still prove another candidate is
            # externally referenced.
            if (
                path.suffix.lower() in _DOCUMENT_SUFFIXES
                and moved_path(path, tuple(moves)) == path
                and not path.is_symlink()
            ):
                non_moving.add(path)
    referenced_externally: set[Path] = set()
    for doc in non_moving:
        try:
            text = doc.read_bytes().decode("utf-8")
        except (OSError, UnicodeError):
            continue
        _, inputs, _, _ = rewrite_document(text, doc, (), content_directories=content_directories)
        for target in inputs:
            for candidate in candidates:
                # A reference from inside the candidate's own subtree to itself
                # isn't external: once the candidate folds in, both files move
                # together as one unit.
                if target.is_relative_to(candidate) and not doc.is_relative_to(candidate):
                    referenced_externally.add(candidate)
    return {candidate for candidate in candidates if candidate not in referenced_externally}


def _categorize_move_contents(
    source: Path,
    config_path: Path,
    documents: set[Path],
    blockers: list[Note],
    follow_up: list[Note],
) -> None:
    """Classify every file a documentation source brings in, moved or left in place"""
    try:
        for path in tree_files(source):
            if path == config_path:
                continue
            # A manifest name only signals real package metadata at the documentation
            # source's own top level; the same name several directories deeper (e.g. a
            # `setup.py` helper script under an `_includes` folder) is a coincidence.
            if path.name == "__init__.py" or (path.name in _MANIFESTS and path.parent == source):
                blockers.append(
                    Note(
                        f"Documentation directory contains package sources or metadata: {path}",
                        category="Package Files Mixed Into Docs",
                        path=path,
                    )
                )
            if path.suffix.lower() in _DOCUMENT_SUFFIXES:
                documents.add(path)
            elif path.suffix.lower() in {".ipynb", ".py", ".r", ".jl"}:
                follow_up.append(
                    Note(
                        f"Review dynamic code, notebook references, and working-directory assumptions in {path}",
                        category="Scripts and Notebooks to Verify",
                        path=path,
                    )
                )
            elif path.suffix.lower() == ".rst":
                follow_up.append(
                    Note(
                        f"Review reStructuredText references in {path}",
                        category="reStructuredText Files to Check",
                        path=path,
                    )
                )
    except (OSError, MigrationError) as error:
        blockers.append(
            Note(
                f"Cannot inspect {source}: {error}",
                category="Inputs That Could Not Be Inspected",
                path=source,
            )
        )


def _fold_in_static_directories(
    root: Path,
    destination: Path,
    config_path: Path,
    documents: set[Path],
    moves: list[Move],
    protected: list[Path],
    content_directories: tuple[ContentDirectory, ...],
    config_referenced: set[Path],
    never_fold_in: set[Path],
    retained: Callable[[Path], bool],
    generated: list[Path],
    blockers: list[Note],
) -> list[Note]:
    """
    Move a top-level directory into the destination when only moving content needs it

    Repeat until no further directory qualifies, since folding one directory
    in can pull its own files into `documents` and reveal new references. Fingerprint
    and classify every folded-in directory the same way the original move-set loop
    already does, since that loop only runs over the *original* move-set, before this
    pass adds to it. Return the follow-up notes for directories deliberately left in
    place, alongside the per-file notes the folded-in directories raise.
    """
    follow_up: list[Note] = []
    folded: set[Path] = {move.source for move in moves}
    while True:
        referenced: set[Path] = set(config_referenced)
        for doc in sorted(documents):
            try:
                text = doc.read_bytes().decode("utf-8")
            except (OSError, UnicodeError):
                continue
            _, inputs, _, _ = rewrite_document(
                text, doc, tuple(moves), content_directories=content_directories
            )
            referenced.update(inputs)
        candidates: dict[Path, Path] = {}
        for target in sorted(referenced):
            if not target.is_relative_to(root) or moved_path(target, tuple(moves)) != target:
                continue
            relative = target.relative_to(root)
            if not relative.parts:
                continue
            top = root / relative.parts[0]
            if top not in folded and top.name not in _RESERVED and top.is_dir():
                candidates[top] = top
        to_fold = [
            candidate
            for candidate in candidates
            if not any(_overlaps(candidate, path) for path in protected)
            and not any(_overlaps(candidate, path) for path in never_fold_in)
            and not _overlaps(candidate, destination)
            # A page that moves on its own keeps its directory from moving as a whole,
            # which would overlap that move.
            and not any(move.source.is_relative_to(candidate) for move in moves)
        ]
        if not to_fold:
            break
        exclusive = _exclusive_to_moving_content(
            to_fold, root, moves, content_directories, generated, blockers
        )
        for candidate in to_fold:
            if candidate not in exclusive:
                follow_up.append(
                    Note(
                        f"Retain {candidate} in place; something outside the moving documentation still references it",
                        category="Files Retained As-Is",
                        path=candidate,
                    )
                )
                folded.add(candidate)
                continue
            move = Move(candidate, destination / candidate.relative_to(root))
            moves.append(move)
            folded.add(candidate)
            if retained(candidate):
                _categorize_move_contents(move.source, config_path, documents, blockers, follow_up)
    return follow_up


def _walk_into(path: Path, generated: list[Path], ignored: frozenset[Path] | None) -> bool:
    """Whether a directory the implicit-input walk finds should be descended into"""
    return (
        not path.name.startswith(".")
        and path.name not in {"_quarto", "_site", "_freeze", "__pycache__"}
        and path not in generated
        and not path.is_symlink()
        and (ignored is None or path not in ignored)
    )


def analyse(layout: Layout, destination: Path) -> Migration:
    """
    Preview a root-layout migration without modifying the filesystem

    Resolve a relative destination against the package root. Record moves,
    edits at original paths, retained input fingerprints, blocking conflicts,
    and file-specific manual follow-up. Preserve generated trees and cache
    bytes. Report an already migrated matching layout without operations.
    """
    root = layout.package_root
    supplied_destination = root / destination
    destination = absolute_path(root / destination)
    config_path = layout.config_path
    moves: list[Move] = []
    edits: list[Edit] = []
    links: list[Link] = []
    fingerprints: dict[Path, str] = {}
    blockers: list[Note] = []
    follow_up: list[Note] = []

    def result() -> Migration:
        return Migration(
            root,
            config_path,
            tuple(moves),
            tuple(edits),
            tuple(sorted(fingerprints.items())),
            tuple(dict.fromkeys(blockers)),
            tuple(dict.fromkeys(follow_up)),
            tuple(links),
        )

    def retained(path: Path) -> bool:
        try:
            check_symlinks(path)
            if path.is_dir():
                _ = tree_files(path)
            fingerprints[path] = fingerprint(path)
            return True
        except (OSError, MigrationError) as error:
            blockers.append(
                Note(
                    f"Cannot inspect {path}: {error}",
                    category="Inputs That Could Not Be Inspected",
                    path=path,
                )
            )
            return False

    def retain(path: Path) -> None:
        _ = retained(path)

    def retain_policy(path: Path) -> None:
        if path.is_relative_to(root):
            retain(path)
            return
        seen: set[Path] = set()
        try:
            while True:
                link = next(
                    (part for part in reversed((path, *path.parents)) if part.is_symlink()), None
                )
                if link is None:
                    retain(path)
                    return
                if link in seen:
                    raise MigrationError(f"Ignore policy contains a symlink cycle: {link}")
                seen.add(link)
                fingerprints[link] = fingerprint(link)
                target = absolute_path(link.parent / os.readlink(link))
                path = target / path.relative_to(link)
        except (OSError, MigrationError) as error:
            blockers.append(
                Note(
                    f"Cannot inspect ignore policy {path}: {error}",
                    category="Inputs That Could Not Be Inspected",
                    path=path,
                )
            )

    if layout.source_dir != root:
        if destination == layout.source_dir:
            follow_up.append(
                Note(
                    f"Documentation already uses {layout.source_dir}; no migration is needed",
                    category="Already Migrated",
                    path=layout.source_dir,
                )
            )
        else:
            blockers.append(
                Note(
                    f"Relocating an already migrated project is unsupported: {layout.source_dir}",
                    category="Relocation Not Supported",
                    path=layout.source_dir,
                )
            )
        return result()
    if destination == root or not destination.is_relative_to(root):
        blockers.append(
            Note(
                f"The destination must be a descendant of the package root: {destination}",
                category="Destination Paths to Resolve",
                path=destination,
            )
        )
        return result()
    try:
        check_symlinks(supplied_destination)
        check_symlinks(destination)
        for component in (destination, *destination.parents):
            if component.exists() and not component.is_dir():
                blockers.append(
                    Note(
                        f"Destination component is not a directory: {component}",
                        category="Destination Paths to Resolve",
                        path=component,
                    )
                )
    except MigrationError as error:
        blockers.append(Note(str(error), category="Destination Paths to Resolve", path=destination))
    if not retained(config_path):
        return result()
    try:
        before = config_path.read_bytes()
        text = before.decode("utf-8")
        config = read_config(text)
        _ = rewrite_config(text, (), root, root)
    except DuplicateYAMLKey as error:
        blockers.append(
            Note(
                f"Configuration {config_path} has {error}. Ask the repository owner to choose the authoritative value.",
                category="Ambiguous Configuration",
                path=config_path,
            )
        )
        return result()
    except (OSError, UnicodeError, MigrationError) as error:
        blockers.append(
            Note(
                f"Cannot inspect configuration {config_path}: {error}",
                category="Inputs That Could Not Be Inspected",
                path=config_path,
            )
        )
        return result()

    for name in _MANIFESTS:
        retain(root / name)
    try:
        package, package_sources = _package_metadata(root)
    except (ManifestError, OSError) as error:
        blockers.append(
            Note(
                f"Cannot inspect package metadata: {error}",
                category="Inputs That Could Not Be Inspected",
            )
        )
        package, package_sources = "", [root / "src"]
    module = config.get("module")
    if isinstance(module, str):
        package_sources.append(root / module.split(".")[0])
    try:
        generated = recognised_build_dirs(layout)
        if is_great_docs_build_dir(layout.build_dir):
            generated.append(layout.build_dir)
    except OSError as error:
        blockers.append(
            Note(
                f"Cannot inspect generated projects: {error}",
                category="Inputs That Could Not Be Inspected",
            )
        )
        generated = []
    protected = [*package_sources, *(root / name for name in _RESERVED), *generated]
    for path in protected:
        if _overlaps(destination, path):
            blockers.append(
                Note(
                    f"Destination overlaps package sources, shared assets, or generated output: {path}",
                    category="Destination Paths to Resolve",
                    path=destination,
                )
            )

    try:
        selected = _dedicated_directories(config, root)
    except (OSError, MigrationError) as error:
        blockers.append(Note(str(error), category="Inputs That Could Not Be Inspected"))
        selected = []
    content_directories = _content_directories(config, root, destination)
    # ("index",), ("config",), ("extensions",) and ("site_root",) are sentinel tags, not real
    # YAML config paths: none names a field in `content._PATH_FIELDS`, so `exact_match`'s two-entry
    # allowlist below isn't the only thing keeping them out of `pinned_values`/`pinned_fields`.
    # `rewrite_config` never even considers rewriting a path under these tags. The same
    # is not true of ("custom_pages",), which does name a rewritable field and is kept
    # out of the allowlist deliberately.
    for name in homepage_source.INDEX_NAMES:
        if (root / name).exists() or (root / name).is_symlink():
            selected.append((root / name, ("index",)))
            break
    selected.append((config_path, ("config",)))
    # The build merges the user's Quarto extensions from `_extensions/` beside the
    # configuration, so the whole directory moves with it.
    extensions = root / "_extensions"
    if extensions.is_dir():
        selected.append((extensions, ("extensions",)))
    # Pages and `site_root.files` matches beside the configuration publish at the site
    # root. The build's own selection decides which those are. Pages move with the
    # configuration to keep their addresses. Listed files are often repository files
    # such as `CITATION.cff` that other tools read where they are, so they stay and
    # get a symlink beside the moved configuration instead (see `_site_root_links`).
    # A `site_root.files` entry stays as written: it is an address relative to the
    # configuration, not a path to rebase.
    site_root_files: list[Path] = []
    try:
        build_config = layout.load_config()
        site_root_files = [
            absolute_path(root / path)
            for path in site_root.select_files(build_config, layout).copies
        ]
        site_root_sources = [*site_root.find_pages(build_config, layout), *site_root_files]
    except (OSError, ValueError) as error:
        blockers.append(
            Note(
                f"Cannot inspect the pages and files published at the site root: {error}",
                category="Inputs That Could Not Be Inspected",
                path=config_path,
            )
        )
        site_root_sources = []
    for source in map(absolute_path, site_root_sources):
        if any(source.is_relative_to(other) for other, _ in selected):
            continue
        if source.is_relative_to(destination):
            blockers.append(
                Note(
                    f"A file that site_root.files publishes is inside the destination: "
                    f"{source}. Its address would change once the configuration moves there.",
                    category="Documentation Sources to Resolve",
                    path=source,
                )
            )
            continue
        if source not in site_root_files:
            selected.append((source, ("site_root",)))
    site_root_files = [
        source
        for source in site_root_files
        if not source.is_relative_to(destination)
        and not any(source.is_relative_to(other) for other, _ in selected)
    ]
    in_place_sources: dict[Path, ConfigPath] = {}
    pinned_values: dict[ConfigPath, str] = {}
    pinned_fields: set[ConfigPath] = set()
    for index, (source, config_field) in enumerate(selected):
        if source == root or not source.is_relative_to(root):
            blockers.append(
                Note(
                    f"Documentation source must be a package descendant: {source}",
                    category="Documentation Sources to Resolve",
                    path=source,
                )
            )
            continue
        in_place = source != destination and source.is_relative_to(destination)
        exact_match = source == destination and config_field[:1] in {
            ("user_guide",),
            ("sections",),
        }
        if _overlaps(source, destination) and not in_place and not exact_match:
            blockers.append(
                Note(
                    f"Documentation source overlaps the destination: {source} and {destination}. Inspect both paths before choosing a destination.",
                    category="Documentation Sources to Resolve",
                    path=source,
                )
            )
        for other, _ in selected[:index]:
            if _overlaps(source, other):
                blockers.append(
                    Note(
                        f"Selected documentation sources overlap: {other} and {source}. Choose one non-overlapping source layout.",
                        category="Documentation Sources to Resolve",
                        path=source,
                    )
                )
        for path in protected:
            if _overlaps(source, path):
                blockers.append(
                    Note(
                        f"Documentation source overlaps package sources, shared assets, or generated output: {source} and {path}",
                        category="Documentation Sources to Resolve",
                        path=source,
                    )
                )
        if not (source.exists() or source.is_symlink()):
            blockers.append(
                Note(
                    f"Documentation source does not exist: {source}. Check whether the configured path is stale or the source is missing.",
                    category="Documentation Sources to Resolve",
                    path=source,
                )
            )
        elif in_place:
            in_place_sources[source] = config_field
            follow_up.append(
                Note(
                    f"Documentation source already lives inside the destination; left in place: {source}",
                    category="Files Retained As-Is",
                    path=source,
                )
            )
            # An in-place directory's source path shortens. Only sections with a
            # derived output directory also change their URLs.
            if config_field[:1] == ("sections",) and not any(
                directory.source == source and directory.output_move is not None
                for directory in content_directories
            ):
                old_value = source.relative_to(root).as_posix()
                new_value = Path(os.path.relpath(source, destination)).as_posix()
                if old_value != new_value:
                    follow_up.append(
                        Note(
                            f"Published path for this section changes from "
                            f"{section_slug(old_value)} to {section_slug(new_value)}: {source}",
                            category="Configuration Paths and URLs to Resolve",
                            path=source,
                        )
                    )
        elif exact_match:
            nested_name = (
                DEFAULT_USER_GUIDE_OUTPUT
                if config_field[:1] == ("user_guide",)
                else source.relative_to(root).as_posix()
            )
            try:
                children = sorted(source.iterdir())
            except OSError as error:
                blockers.append(
                    Note(
                        f"Cannot inspect {source}: {error}",
                        category="Inputs That Could Not Be Inspected",
                        path=source,
                    )
                )
            else:
                if not children:
                    # Pin the field without a replacement value: the source stays on
                    # disk exactly where it is, so the generic rewrite pass must leave
                    # its text span untouched rather than rebasing it to "." (source
                    # relative to itself).
                    pinned_fields.add(config_field)
                    follow_up.append(
                        Note(
                            f"Documentation source is empty; nothing to migrate: {source}. "
                            f"No content is published from here until files are added.",
                            category="Files Retained As-Is",
                            path=source,
                        )
                    )
                else:
                    for child in children:
                        moves.append(Move(child, destination / nested_name / child.name))
                    pinned_fields.add(config_field)
                    pinned_values[config_field] = nested_name
                    follow_up.append(
                        Note(
                            f"Documentation source already at the destination; contents moved to "
                            f"{(destination / nested_name).relative_to(root)}",
                            category="Files Retained As-Is",
                            path=source,
                        )
                    )
        else:
            target = destination / source.relative_to(root)
            if source == config_path:
                target = destination / config_path.name
            moves.append(Move(source, target))

    for name in (
        "user_guide",
        "user-guide",
        "custom",
        "notebooks",
        *homepage_source.NAMES,
    ):
        if (root / name).is_file() or not (root / name).exists():
            retain(root / name)
        target = destination / name
        retain(target)
        # A discovery name at the destination is only a conflict when it will still be
        # there afterwards. It survives neither when something else moves onto it, nor
        # when it moves away itself (an exact-match source's per-child moves do that),
        # nor when it is already in place *as that name's own role* — an in-place source
        # configured under a different field only happens to share this path today.
        target_role = in_place_sources.get(target)
        if target_role == ("user_guide", "dir"):
            target_role = ("user_guide",)
        in_place_as_this_role = target_role is not None and target_role == _DISCOVERY_ROLES.get(
            name
        )
        if (
            target.exists()
            and not in_place_as_this_role
            and not any(move.destination == target or move.source == target for move in moves)
        ):
            blockers.append(
                Note(
                    f"Existing destination input would change source discovery: {target}. Compare the existing input with the proposed documentation before choosing a destination.",
                    category="Destination Paths to Resolve",
                    path=target,
                )
            )

    implicit: dict[ConfigPath, Any] = {}
    for path, hero in ((("logo",), False), (("hero", "logo"), True)):
        parent = config.get("hero") if hero else config
        existing = parent.get("logo") if isinstance(parent, dict) else None
        if hero and parent is False or existing is False:
            continue
        explicit = (
            isinstance(existing, str)
            or isinstance(existing, dict)
            and any(existing.get(key) for key in ("light", "dark"))
        )
        if explicit:
            continue
        candidates = branding.HERO_LOGO_CANDIDATES if hero else branding.logo_candidates(package)
        for candidate in candidates:
            candidate_path = root / candidate
            if not retained(candidate_path):
                break
            if candidate_path.is_file():
                dark = branding.dark_variant(candidate)
                retain(root / dark)
                variants = {
                    "light": candidate,
                    "dark": dark if (root / dark).is_file() else candidate,
                }
                if isinstance(existing, dict):
                    implicit.update({(*path, key): value for key, value in variants.items()})
                else:
                    implicit[path] = variants
                break
    try:
        materialised = set_config_values(text, implicit)
        amended = read_config(materialised)
    except DuplicateYAMLKey as error:
        blockers.append(
            Note(
                f"Configuration {config_path} has {error}. Ask the repository owner to choose the authoritative value.",
                category="Ambiguous Configuration",
                path=config_path,
            )
        )
        materialised, amended = text, config
    except MigrationError as error:
        blockers.append(
            Note(str(error), category="Configuration Paths and URLs to Resolve", path=config_path)
        )
        materialised, amended = text, config
    documents: set[Path] = set()
    config_referenced: set[Path] = set()
    # Directories that must never fold in, either because a config value pins them in
    # place absolutely, or because a render script path references
    # them and a directory-level move wouldn't safely update that reference.
    never_fold_in: set[Path] = set()
    llms_txt = amended.get("llms_txt")
    llms_txt_enabled = not isinstance(llms_txt, dict) or llms_txt.get("enabled") is not False
    for option, value in config_paths(amended, root):
        try:
            source = local_path(value, root)
            if source is None:
                continue
            check_symlinks(root / value)
            source_exists = source.exists()
            if Path(value).is_absolute():
                # An absolute config value is a deliberate opt-out of relocation
                # (`_dedicated_directories` already excludes it from `selected`/`moves`
                # on the same basis); folding it in would silently move something the
                # author pinned in place, however it's discovered as a candidate.
                never_fold_in.add(source)
            elif source_exists:
                config_referenced.add(source)
            readable = retained(source)
            if (
                readable
                and source.is_dir()
                and option[0] in {"sections", "user_guide", "custom_pages"}
            ):
                documents.update(
                    path for path in tree_files(source) if path.suffix.lower() in _DOCUMENT_SUFFIXES
                )
            input_required = llms_txt_enabled or option[0] != "llms_txt"
            if input_required and not source_exists:
                blockers.append(
                    Note(
                        f"Configured input does not exist for {'.'.join(map(str, option))}: {source}. Check the intended source before changing this field.",
                        category="Configuration Paths and URLs to Resolve",
                        path=source,
                    )
                )
            if not source.is_relative_to(root):
                follow_up.append(
                    Note(
                        f"Retain external input for {'.'.join(map(str, option))}: {source}",
                        category="Files Retained As-Is",
                        path=source,
                    )
                )
            if Path(value).is_absolute() and moved_path(source, tuple(moves)) != source:
                blockers.append(
                    Note(
                        f"An unchanged absolute reference for {'.'.join(map(str, option))} would point into a moved source: {source}. Check the intended post-move target.",
                        category="Configuration Paths and URLs to Resolve",
                        path=source,
                    )
                )
            if "pre_render" in option or option[:3] == ("quarto", "project", "post-render"):
                never_fold_in.add(source)
                follow_up.append(
                    Note(
                        f"Review working-directory assumptions in render script {source}",
                        category="Scripts and Notebooks to Verify",
                        path=source,
                    )
                )
        except (OSError, ValueError) as error:
            blockers.append(
                Note(
                    f"Cannot inspect configured input {option}: {error}",
                    category="Inputs That Could Not Be Inspected",
                )
            )

    for source in [move.source for move in moves] + list(in_place_sources):
        # Quarto reads extension files relative to their own directory, which moves whole,
        # so they are not documentation whose references the move would break.
        if not retained(source) or source == extensions:
            continue
        _categorize_move_contents(source, config_path, documents, blockers, follow_up)
    for name in (*homepage_source.README_NAMES, *homepage_source.INDEX_NAMES):
        path = root / name
        if path.is_file():
            retain(path)
            if path.suffix in _DOCUMENT_SUFFIXES:
                documents.add(path)
            elif moves:
                follow_up.append(
                    Note(
                        f"Review reStructuredText references to moved documentation in {path}",
                        category="reStructuredText Files to Check",
                        path=path,
                    )
                )
    follow_up.extend(
        _fold_in_static_directories(
            root,
            destination,
            config_path,
            documents,
            moves,
            protected,
            content_directories,
            config_referenced,
            # A listed site root file stays where it is, so its directory stays too.
            never_fold_in | set(site_root_files),
            retained,
            generated,
            blockers,
        )
    )

    navigation, navigation_sources, navigation_notes = rebase_navigation(
        amended, config_path, destination, tuple(moves)
    )
    for source in sorted(navigation_sources):
        retain(source)
    follow_up.extend(navigation_notes)
    referenced_inputs = config_referenced | navigation_sources
    for doc in sorted(documents):
        try:
            text = doc.read_bytes().decode("utf-8")
        except (OSError, UnicodeError):
            continue
        _, inputs, _, _ = rewrite_document(
            text, doc, tuple(moves), content_directories=content_directories
        )
        referenced_inputs.update(
            target
            for target in inputs
            if target.is_relative_to(root) and moved_path(target, tuple(moves)) == target
        )

    # Everything a moving document references, or that a dedicated source already
    # covers, is legitimate content at the destination. Anything else present there —
    # once dotfiles, empty directories, and great-docs' own build-artefact names are
    # excluded — means the destination already serves an unrelated purpose.
    if destination.exists() and destination not in generated:
        ignorable_names = {"_quarto", "_site", "_freeze", "__pycache__"}

        def is_ignorable_destination_child(child: Path) -> bool:
            if child.name.startswith(".") or child.name in ignorable_names:
                return True
            return child.is_dir() and not any(child.iterdir())

        meaningful = [
            child for child in destination.iterdir() if not is_ignorable_destination_child(child)
        ]
        if meaningful:
            accounted_for = any(
                source == destination or source.is_relative_to(destination)
                for source, _ in selected
            ) or any(target.is_relative_to(destination) for target in referenced_inputs)
            if not accounted_for:
                blockers.append(
                    Note(
                        f"Destination already contains unrelated content: {destination}. "
                        "Compare existing content and source discovery before choosing "
                        "another --to name or reconciling content.",
                        category="Destination Paths to Resolve",
                        path=destination,
                    )
                )

    try:
        final_text = set_config_values(materialised, pinned_values)
        rewritten = rewrite_config(
            final_text,
            tuple(moves),
            root,
            destination,
            pinned=frozenset(pinned_fields),
            navigation=navigation,
        ).encode("utf-8")
        if rewritten != before:
            edits.append(Edit(config_path, before, rewritten))
    except DuplicateYAMLKey as error:
        blockers.append(
            Note(
                f"Configuration {config_path} has {error}. Ask the repository owner to choose the authoritative value.",
                category="Ambiguous Configuration",
                path=config_path,
            )
        )
    except MigrationError as error:
        blockers.append(
            Note(str(error), category="Configuration Paths and URLs to Resolve", path=config_path)
        )

    generated_homepage = None
    if not any((root / name).exists() for name in homepage_source.INDEX_NAMES) and any(
        (root / name).is_file() for name in homepage_source.README_NAMES
    ):
        generated_homepage = root / "index.qmd"
    for path in sorted(documents):
        try:
            content = path.read_bytes()
            rewritten_text, inputs, notes, conflicts = rewrite_document(
                content.decode("utf-8"),
                path,
                tuple(moves),
                generated_homepage=generated_homepage,
                content_directories=content_directories,
            )
            follow_up.extend(notes)
            blockers.extend(conflicts)
            for source in inputs:
                retain(source)
            after = rewritten_text.encode("utf-8")
            if content != after:
                if path.is_relative_to(root):
                    edits.append(Edit(path, content, after))
                else:
                    blockers.append(
                        Note(
                            f"A retained external document needs reference edits before migration: {path}",
                            category="References to Edit Before Migrating",
                            path=path,
                        )
                    )
        except (OSError, UnicodeError, ValueError) as error:
            blockers.append(
                Note(
                    f"Cannot inspect document {path}: {error}",
                    category="Inputs That Could Not Be Inspected",
                    path=path,
                )
            )

    for doc in sorted(documents):
        try:
            text = doc.read_bytes().decode("utf-8")
        except (OSError, UnicodeError):
            continue
        _, inputs, _, _ = rewrite_document(
            text,
            doc,
            tuple(moves),
            generated_homepage=generated_homepage,
            content_directories=content_directories,
        )
        relocated_doc = moved_path(doc, tuple(moves))
        if not relocated_doc.is_relative_to(destination):
            continue
        for target in inputs:
            if moved_path(target, tuple(moves)) == target and (
                not target.is_relative_to(destination)
            ):
                follow_up.append(
                    Note(
                        f"Review: external reference from {doc} to {target}",
                        category="References Outside the Move",
                        path=doc,
                    )
                )

    assets = root / "assets"
    referenced = set(fingerprints)
    if assets.exists() and assets not in {move.source for move in moves} and retained(assets):
        for path in tree_files(assets):
            if path not in referenced:
                blockers.append(
                    Note(
                        f"Cannot prove how this asset is published: {path}. Inspect documentation, CSS, scripts, and Quarto resources before deciding whether it moves or stays.",
                        category="Assets Needing Publication Review",
                        path=path,
                    )
                )

    freeze = root / "_freeze"
    target_freeze = destination / "_freeze"
    freeze_paths: set[Path] = set()
    retain(freeze)
    if target_freeze.exists() or target_freeze.is_symlink():
        blockers.append(
            Note(
                f"Destination cache already exists: {target_freeze}",
                category="Cached Build Conflicts",
                path=target_freeze,
            )
        )
    if freeze.exists() or freeze.is_symlink():
        if not freeze.is_dir():
            blockers.append(
                Note(
                    f"Persistent cache must be a directory: {freeze}",
                    category="Cached Build Conflicts",
                    path=freeze,
                )
            )
        moves.append(Move(freeze, target_freeze))
        freeze_paths.update(path.relative_to(freeze) for path in freeze.rglob("*"))
    else:
        recovered: dict[Path, bytes] = {}
        for build in generated:
            cache = build / "_freeze"
            if not retained(cache) or not cache.exists():
                continue
            try:
                for path in tree_files(cache):
                    recovered[target_freeze / path.relative_to(cache)] = path.read_bytes()
            except (OSError, MigrationError) as error:
                blockers.append(
                    Note(
                        f"Cannot recover cache from {cache}: {error}",
                        category="Cached Build Conflicts",
                        path=cache,
                    )
                )
        for path, content in sorted(recovered.items()):
            if any(parent in recovered for parent in path.parents):
                blockers.append(
                    Note(
                        f"Recovered cache files overlap a directory: {path}",
                        category="Cached Build Conflicts",
                        path=path,
                    )
                )
            edits.append(Edit(path, None, content))
            freeze_paths.add(path.relative_to(target_freeze))
    freeze_exceptions: tuple[Path, ...] = ()
    if freeze.exists() or freeze_paths:
        try:
            freeze_exceptions = _check_freeze_ignore_policy(
                root, destination, freeze_paths, retain, retain_policy
            )
        except (OSError, UnicodeError, MigrationError) as error:
            blockers.append(Note(str(error), category="Cached Build Conflicts", path=freeze))
    cache_root = root / ".great-docs-cache"
    target_cache = destination / ".cache"
    # Move each cache separately. The root also contains this command's
    # recovery journal, and the apply step rejects overlapping moves.
    for name in ("d2", "interlinks", "snapshots"):
        source_cache = cache_root / name
        if not source_cache.exists() and not source_cache.is_symlink():
            continue
        retain(source_cache)
        dest_cache = target_cache / name
        if dest_cache.exists() or dest_cache.is_symlink():
            blockers.append(
                Note(
                    f"Destination cache already exists: {dest_cache}",
                    category="Cached Build Conflicts",
                    path=dest_cache,
                )
            )
        elif not source_cache.is_dir():
            blockers.append(
                Note(
                    f"Persistent cache must be a directory: {source_cache}",
                    category="Cached Build Conflicts",
                    path=source_cache,
                )
            )
        else:
            moves.append(Move(source_cache, dest_cache))
    for build in generated:
        retain(build / "_quarto.yml")
        follow_up.append(
            Note(
                f"Retain generated project {build}; the next build publishes to {destination / '_site'}",
                category="Files Retained As-Is",
                path=build,
            )
        )
    ignore = root / ".gitignore"
    if retained(ignore):
        try:
            original = ignore.read_bytes() if ignore.exists() else None
            ignore_text = (original or b"").decode("utf-8")
            newline = "\r\n" if "\r\n" in ignore_text else "\n"
            prefix = destination.relative_to(root).as_posix()
            additions = [
                f"/{prefix}/{name}/"
                for name in ("_quarto", "_site", ".cache")
                if f"/{prefix}/{name}/" not in ignore_text.splitlines()
            ]
            if freeze_exceptions:
                directories = {
                    parent
                    for path in freeze_exceptions
                    for parent in path.parents
                    if parent.is_relative_to(Path(prefix) / "_freeze")
                }
                for directory in sorted(directories, key=lambda path: (len(path.parts), path)):
                    additions.extend((f"!/{directory.as_posix()}/", f"/{directory.as_posix()}/*"))
                additions.extend(f"!/{path.as_posix()}" for path in freeze_exceptions)
            if additions:
                updated = (
                    ignore_text
                    + (newline if ignore_text and not ignore_text.endswith("\n") else "")
                    + newline.join(additions)
                    + newline
                )
                edits.append(Edit(ignore, original, updated.encode("utf-8")))
        except (OSError, UnicodeError) as error:
            blockers.append(
                Note(
                    f"Cannot inspect ignore rules {ignore}: {error}",
                    category="Inputs That Could Not Be Inspected",
                    path=ignore,
                )
            )

    automation = [root / "Makefile", root / "justfile", root / "tox.ini", root / "noxfile.py"]
    for directory in (root / ".github/workflows", root / "scripts"):
        if directory.exists() and retained(directory):
            automation.extend(tree_files(directory))
    for path in sorted(root.iterdir()):
        if path.suffix in {".sh", ".bash", ".zsh", ".ps1"}:
            automation.append(path)

    def report_walk_error(error: OSError) -> None:
        blockers.append(
            Note(
                f"Cannot inspect implicit documentation inputs: {error}",
                category="Inputs That Could Not Be Inspected",
            )
        )

    try:
        ignored = _ignored_paths(root)
    except (OSError, MigrationError) as error:
        blockers.append(
            Note(
                f"Cannot inspect git ignore rules: {error}",
                category="Inputs That Could Not Be Inspected",
            )
        )
        ignored = None
    for directory, children, names in os.walk(root, onerror=report_walk_error, followlinks=False):
        parent = Path(directory)
        children[:] = [name for name in children if _walk_into(parent / name, generated, ignored)]
        for name in names:
            path = parent / name
            if path.suffix == ".termshow":
                retain(path)
                retain(path.with_suffix(".yml"))
                retain(path.with_suffix(".yaml"))
                follow_up.append(
                    Note(
                        f"Review terminal recording and companion YAML paths in {path}",
                        category="Terminal Recordings to Check",
                        path=path,
                    )
                )
    auto_editable_automation = {root / "Makefile", root / "justfile"}
    workflows_dir = root / ".github" / "workflows"
    for path in dict.fromkeys(automation):
        if not path.is_file() or not retained(path):
            continue
        try:
            before = path.read_bytes()
            automation_text = before.decode("utf-8")
        except (OSError, UnicodeError) as error:
            blockers.append(
                Note(
                    f"Cannot inspect automation {path}: {error}",
                    category="Inputs That Could Not Be Inspected",
                    path=path,
                )
            )
            continue
        remaining_text = automation_text
        if path in auto_editable_automation or path.is_relative_to(workflows_dir):
            if _OLD_SITE_PATH.search(automation_text):
                new_site = os.path.relpath(destination / "_site", root).replace(os.sep, "/")
                remaining_text = _OLD_SITE_PATH.sub(new_site, automation_text)
                after = remaining_text.encode("utf-8")
                if after != before:
                    edits.append(Edit(path, before, after))
        if _OLD_SITE_PATH.search(remaining_text) or _OLD_BUILD_DIR.search(remaining_text):
            follow_up.append(
                Note(
                    f"Update old output paths in {path}; publish "
                    f"{os.path.relpath(destination / '_site', root)}",
                    category="Old Output Paths to Update",
                    path=path,
                )
            )
    skill = root / "skills" / package / "SKILL.md"
    if package and skill.is_file():
        retain(skill)
    sources = YamlMapping(config).mapping("interlinks").mapping("sources")
    for name, entry in sources.data.items():
        value = entry.get("url") if isinstance(entry, dict) else None
        if isinstance(value, str) and local_path(value, root) is not None:
            follow_up.append(
                Note(
                    f"Review inventory location and published URL together for interlinks.sources.{name}.url: {value}",
                    category="Configuration Paths and URLs to Resolve",
                )
            )
    for prefix in QUARTO_HTML_SETTINGS:
        settings = YamlMapping(config)
        for key in prefix:
            settings = settings.mapping(key)
        for name, value in settings.data.items():
            if (
                name != "css"
                and name not in quarto_defaults.PATH_KEYS
                and isinstance(value, str)
                and re.search(r"[/\\]|\.(?:html|qmd|css|js|png|svg)$", value)
                and local_path(value, root) is not None
            ):
                follow_up.append(
                    Note(
                        f"Review unsupported Quarto path option {'.'.join(prefix)}.{name}: {value}",
                        category="Configuration Paths and URLs to Resolve",
                    )
                )
        # A value that looks like a path but names no file beside the configuration
        # is left as written by both the migration and the build, so it may have
        # been written for the old build directory.
        for path, value in quarto_defaults.file_settings(settings.data):
            if (
                (re.search(r"[/\\]", value) or Path(value).suffix)
                and local_path(value, root) is not None
                and not Path(value).is_absolute()
                and quarto_defaults.named_file(value, root) is None
            ):
                option = ".".join(map(str, (*prefix, *path)))
                follow_up.append(
                    Note(
                        f"Review Quarto path option {option}: {value} names no file "
                        "relative to the configuration and is left as written",
                        category="Configuration Paths and URLs to Resolve",
                    )
                )
    links.extend(
        _site_root_links(root, destination, site_root_files, tuple(moves), retained, follow_up)
    )
    targets = [move.destination for move in moves]
    targets.extend(edit.path for edit in edits if edit.before is None)
    targets.extend(link.path for link in links)
    for target in targets:
        try:
            check_symlinks(target)
            if target.exists() or target.is_symlink():
                source = next((move.source for move in moves if move.destination == target), None)
                linked = next((link.target for link in links if link.path == target), None)
                detail = (
                    f" Proposed source: {source}. Compare both files before reconciling content."
                    if source is not None
                    else f" Proposed symlink to: {linked}. Remove one of the two files."
                    if linked is not None
                    else " Compare the existing file with the proposed new file before reconciling content."
                )
                blockers.append(
                    Note(
                        f"Destination already exists: {target}.{detail}",
                        category="Destination Paths to Resolve",
                        path=target,
                    )
                )
            for parent in target.parents:
                if parent.exists() and not parent.is_dir():
                    blockers.append(
                        Note(
                            f"Destination component is not a directory: {parent}",
                            category="Destination Paths to Resolve",
                            path=parent,
                        )
                    )
        except (OSError, MigrationError) as error:
            blockers.append(Note(str(error), category="Destination Paths to Resolve", path=target))
    return result()


def _site_root_links(
    root: Path,
    destination: Path,
    files: list[Path],
    moves: tuple[Move, ...],
    retained: Callable[[Path], bool],
    follow_up: list[Note],
) -> list[Link]:
    """
    Link the files that `site_root.files` publishes from beside the moved configuration

    A listed file is often one that other tools read where it is, such as `CITATION.cff`
    or `LICENSE`, so it neither moves nor is copied, which would leave two copies to keep
    in step. A relative symlink at the same path beside the moved configuration keeps the
    entry naming a file there, and the build publishes the file it points to. A file
    inside a directory the migration moves travels with that directory instead.

    Parameters
    ----------
    root
        The package root, which holds the configuration before the migration.
    destination
        The directory the configuration moves into.
    files
        The listed files that stay beside the package root, as absolute paths.
    moves
        The migration's moves.
    retained
        Fingerprints a path for the reviewed inventory, reporting whether it could.
    follow_up
        Notes for the user, extended with each file that cannot be linked.

    Returns
    -------
    :
        One symlink for each listed file that stays where it is. Where symlinks cannot
        be created, none: each file is then reported instead.
    """
    staying = [path for path in files if moved_path(path, moves) == path and retained(path)]
    if not staying:
        return []
    if not _symlinks_supported():
        follow_up.extend(
            Note(
                f"Link or copy {path.relative_to(root)} beside the moved configuration to keep "
                f"publishing it; this system cannot create symlinks, so it stays at {path}",
                category="Site Root Files to Link",
                path=path,
            )
            for path in staying
        )
        return []
    return [Link(destination / path.relative_to(root), path) for path in staying]


def _symlinks_supported() -> bool:
    """
    Check whether this process can create symlinks

    Windows allows them only with a privilege or developer mode.

    Returns
    -------
    :
        Whether a test symlink could be created in a temporary directory.
    """
    with tempfile.TemporaryDirectory() as directory:
        try:
            os.symlink("target", Path(directory) / "probe")
        except (OSError, NotImplementedError):
            return False
    return True


def select_destination(layout: Layout) -> Path:
    """
    Pick the first conventional destination not already holding unrelated content

    Tries `CONVENTIONAL_DOC_DIRS` in order, using `analyse` itself to test each
    candidate. Only called for an unrequested destination — the caller must
    use an explicitly requested one as-is, so a deliberate choice that
    conflicts with existing content still surfaces today's blocker rather
    than being silently substituted.
    """
    for name in CONVENTIONAL_DOC_DIRS:
        candidate = layout.package_root / name
        if not any(
            "already contains unrelated content" in note
            for note in analyse(layout, candidate).blockers
        ):
            return candidate
    return layout.package_root / CONVENTIONAL_DOC_DIRS[-1]
