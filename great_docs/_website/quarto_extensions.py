"""
Quarto extensions in the build: Great Docs' bundled extensions and the user's own

The user keeps extensions in `_extensions/` beside `great-docs.yml`, as a Quarto project
keeps them beside `_quarto.yml`, either as `_extensions/<name>/` or as
`_extensions/<organisation>/<name>/`. They merge into the build's `_extensions/` beside
the bundled extensions. Quarto finds an extension by its name whatever its organisation,
so a user extension may not share a name with a bundled one.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .._project.layout import Layout

__all__ = ["copy", "validate"]

_DIRECTORY = "_extensions"

_BUNDLED = Path(__file__).parents[1] / "assets" / _DIRECTORY

_EXTENSION_FILES = ("_extension.yml", "_extension.yaml")
"""The file whose presence makes a directory a Quarto extension rather than an organisation"""


def validate(layout: Layout) -> None:
    """
    Reject user extensions that share a name with a bundled extension

    Parameters
    ----------
    layout
        The project's directories.

    Raises
    ------
    ValueError
        If a user extension, or an organisation directory, has the name of a bundled
        extension. The message names every clash.
    """
    user = layout.source_dir / _DIRECTORY
    if not user.is_dir():
        return
    bundled = {path.name for path in _BUNDLED.iterdir() if path.is_dir()}
    clashes: list[tuple[str, str]] = []
    for entry in sorted(user.iterdir()):
        if entry.name in bundled:
            clashes.append((f"{entry.name}/", entry.name))
        elif entry.is_dir() and not _is_extension(entry):
            clashes.extend(
                (f"{entry.name}/{member.name}/", member.name)
                for member in sorted(entry.iterdir())
                if member.name in bundled and _is_extension(member)
            )
    if clashes:
        config_name = layout.config_path.name
        lines = [
            f"`{_DIRECTORY}/{path}` beside {config_name} has the name of Great Docs' "
            f"bundled extension `{_DIRECTORY}/{name}/`"
            for path, name in clashes
        ]
        raise ValueError(
            "\n".join(lines)
            + "\nQuarto finds extensions by name, so rename or remove your extension"
        )


def copy(layout: Layout) -> None:
    """
    Copy the bundled extensions and the user's extensions into the build directory

    Call `validate` first: a user extension named like a bundled one would merge
    into the bundled extension's directory.

    Parameters
    ----------
    layout
        The project's directories.
    """
    destination = layout.build_dir / _DIRECTORY
    _ = shutil.copytree(_BUNDLED, destination, dirs_exist_ok=True)
    user = layout.source_dir / _DIRECTORY
    if user.is_dir():
        _ = shutil.copytree(user, destination, dirs_exist_ok=True)


def _is_extension(directory: Path) -> bool:
    """
    Check whether a directory holds a Quarto extension

    Parameters
    ----------
    directory
        A directory under `_extensions/`.

    Returns
    -------
    :
        Whether the directory contains an extension file.
    """
    return any((directory / name).is_file() for name in _EXTENSION_FILES)
