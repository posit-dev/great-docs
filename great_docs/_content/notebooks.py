"""Publication and navigation metadata for Jupyter notebooks"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from .._yaml import YamlMapping, locate_front_matter

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

SUFFIX = ".ipynb"
INDEX = "index.ipynb"


def markdown_index(source: Path) -> Path | None:
    """Find the Markdown index that shares a notebook index's HTML address"""
    if source.name != INDEX:
        return None
    return next(
        (path for suffix in (".qmd", ".md") if (path := source.with_suffix(suffix)).is_file()),
        None,
    )


@dataclass
class Notebook:
    """A Jupyter notebook with its original cells, metadata and saved outputs"""

    source: Path
    data: dict[str, Any]

    @classmethod
    def read(cls, source: Path) -> Notebook:
        """
        Read a notebook and report JSON errors with its path

        Parameters
        ----------
        source
            The notebook file.
        """
        try:
            data = cast("object", json.loads(source.read_text(encoding="utf-8")))
        except json.JSONDecodeError as error:
            raise OSError(f"Cannot read notebook {source}: {error}") from error
        if isinstance(data, dict):
            notebook = cast("dict[str, Any]", data)
            if isinstance(notebook.get("cells"), list):
                return cls(source, notebook)
        raise OSError(f"Cannot read notebook {source}: expected a notebook with cells")

    def front_matter(self) -> YamlMapping:
        """
        Read the notebook's first YAML block and its title

        Quarto uses front matter in a raw or Markdown cell. A heading at the start of
        the first Markdown cell supplies the title when no title is declared.
        """
        cells = list(self._text_cells())
        front_matter = YamlMapping()
        for cell in cells:
            block = locate_front_matter(_text(cell))
            if block is not None:
                front_matter = block.mapping
                break
        if "title" in front_matter:
            return front_matter
        markdown = next((_text(cell) for cell in cells if cell["cell_type"] == "markdown"), "")
        lines = markdown.splitlines()
        if not lines:
            return front_matter
        heading = re.match(r"^#+[ \t]+(.+?)\s*#*\s*$", lines[0])
        title = heading.group(1) if heading else ""
        if not title and len(lines) > 1 and re.fullmatch(r"[=-]+[ \t]*", lines[1]):
            title = lines[0]
        if title:
            return YamlMapping({**front_matter.data, "title": title})
        return front_matter

    def publish(self, destination: Path, rewrite: Callable[[str], str]) -> None:
        """
        Copy a notebook, updating Markdown references for its published location

        The copy retains each cell's code and saved outputs. If the Markdown needs no
        changes, keep the source file byte for byte.

        Parameters
        ----------
        destination
            The notebook's path in the build directory.
        rewrite
            Translates the Markdown of a cell for the notebook's published location.
        """
        changed = False
        for cell in self._text_cells():
            if cell["cell_type"] != "markdown":
                continue
            content = _text(cell)
            updated = rewrite(content)
            if updated != content:
                cell["source"] = updated.splitlines(keepends=True)
                changed = True
        if changed:
            _ = destination.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
            )
        elif destination != self.source:
            _ = shutil.copy2(self.source, destination)

    def _text_cells(self) -> Iterator[dict[str, Any]]:
        for value in cast("list[object]", self.data["cells"]):
            if isinstance(value, dict):
                cell = cast("dict[str, Any]", value)
                if cell.get("cell_type") in ("markdown", "raw"):
                    yield cell


def _text(cell: dict[str, Any]) -> str:
    source = cast("str | list[str]", cell.get("source", ""))
    return "".join(source)
