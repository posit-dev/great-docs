"""Check where page metadata paths resolve after a layout migration"""

from pathlib import Path
from urllib.parse import urlsplit

from .model import MigrationError, Move, absolute_path, check_symlinks, moved_path, tree_files


def verify_path(
    value: str, current: Path, relocated: Path, moves: tuple[Move, ...], *, resources: bool
) -> set[Path]:
    """
    Find the files a front-matter value will still reach after the move

    A resource glob requires its whole search directory to keep the same relative
    location and contents. Other file inputs need only keep their own location.
    """
    url = urlsplit(value)
    relative = Path(value)
    if (
        url.scheme
        or url.netloc
        or not url.path
        or relative.is_absolute()
        or value.startswith("!")
        or any(token in value for token in ("{{", "${", "<%"))
    ):
        raise MigrationError(f"{value!r} is not a supported page-relative path")

    glob_start = next(
        (index for index, part in enumerate(relative.parts) if any(c in part for c in "*?[")),
        len(relative.parts),
    )
    literal = Path(*relative.parts[:glob_start]) if resources else relative
    check_symlinks(current / literal)
    target = absolute_path(current / literal)
    check_symlinks(target)
    destination = absolute_path(relocated / literal)
    if resources and target.is_dir():
        pattern = relative.parts[glob_start:]
        if ".." in pattern:
            raise MigrationError(f"{value!r} can match files outside its search directory")
        _verify_directory(value, target, destination, moves)
        matches = list(target.glob(Path(*pattern).as_posix())) if pattern else [target]
        if not matches:
            raise MigrationError(f"{value!r} does not match any existing files")
        return {file for match in matches for file in tree_files(match)}
    if not target.is_file() or (resources and glob_start != len(relative.parts)):
        raise MigrationError(f"{value!r} does not name an existing file")
    if moved_path(target, moves) != destination:
        raise MigrationError(f"{value!r} would resolve to a different path after the move")
    return {target}


def _verify_directory(value: str, target: Path, destination: Path, moves: tuple[Move, ...]) -> None:
    if moved_path(target, moves) != destination:
        raise MigrationError(f"{value!r} would resolve to a different path after the move")
    for move in moves:
        source_inside = move.source.is_relative_to(target)
        destination_inside = move.destination.is_relative_to(destination)
        if source_inside != destination_inside or (
            source_inside
            and move.source.relative_to(target) != move.destination.relative_to(destination)
        ):
            raise MigrationError(f"{value!r} could match different files after the move")
