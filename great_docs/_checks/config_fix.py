"""
Rewrite deprecated `great-docs.yml` spellings in place

Each rewrite edits only the lines of the keys it moves or renames, so comments and layout
elsewhere in the file stay as written. A rewrite is kept only when the rewritten file loads
to the same configuration as the original and lint no longer reports the spelling it
replaced. Every other finding stays for the user to resolve.
"""

from __future__ import annotations

import contextlib
import io
import tempfile
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from yaml import BaseLoader, YAMLError
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode
from yaml12 import read_yaml

from ..config import LEGACY_SITE_KEYS, Config, ConfigError
from .lint import LintIssue, LintResult, check_config_keys

ConfigPath = tuple[str, ...]

_NULLS = {"", "~", "null", "Null", "NULL"}
"""Plain scalars that YAML reads as null"""


class _Unsafe(Exception):
    """A rewrite that cannot keep the file's meaning, comments or layout"""


@dataclass(frozen=True)
class _Entry:
    """A key of a block mapping and the lines it occupies"""

    key: ScalarNode
    value: Node
    lead: int
    """The first line, which is a comment directly above the key or the key itself"""
    end: int
    """The last line, including comments indented under the entry after its value"""

    @property
    def column(self) -> int:
        """The column of the key"""
        return self.key.start_mark.column

    @property
    def key_line(self) -> int:
        """The line of the key"""
        return self.key.start_mark.line


def _blank(line: str) -> bool:
    """
    Check whether a line holds only whitespace

    Parameters
    ----------
    line
        The line, with or without its line break.

    Returns
    -------
    :
    """
    return not line.strip()


def _comment(line: str) -> bool:
    """
    Check whether a line holds only a comment

    Parameters
    ----------
    line
        The line, with or without its line break.

    Returns
    -------
    :
    """
    return line.lstrip().startswith("#")


def _indent(line: str) -> int:
    """
    Count the spaces that indent a line

    Parameters
    ----------
    line
        The line.

    Returns
    -------
    :
    """
    return len(line) - len(line.lstrip(" "))


def _is_null(node: Node) -> bool:
    """
    Check whether a node is a plain null scalar

    Parameters
    ----------
    node
        The node.

    Returns
    -------
    :
    """
    return isinstance(node, ScalarNode) and node.style is None and node.value in _NULLS


def _is_block_mapping(node: Node) -> bool:
    """
    Check whether a node is a non-empty block-style mapping

    Parameters
    ----------
    node
        The node.

    Returns
    -------
    :
    """
    return isinstance(node, MappingNode) and not node.flow_style and bool(node.value)


class _Document:
    """A configuration file's lines and the position of each node in them"""

    def __init__(self, lines: list[str]):
        """
        Locate the nodes of a configuration

        Parameters
        ----------
        lines
            The file's lines, each ending in a line break.

        Raises
        ------
        _Unsafe
            If the file is not a block mapping that PyYAML can compose.
        """
        self.lines = lines
        try:
            root = BaseLoader("".join(lines)).get_single_node()
        except YAMLError as error:
            raise _Unsafe(str(error)) from error
        if root is None or not _is_block_mapping(root):
            raise _Unsafe("the configuration is not a block mapping")
        self.root: Node = root

    def last_line(self, node: Node) -> int:
        """
        Find the last line that holds part of a node's value

        Parameters
        ----------
        node
            The node.

        Returns
        -------
        :
            The line index. Block collections end where their last item ends, not where
            PyYAML closes them, which can be after trailing comments.
        """
        if isinstance(node, MappingNode) and _is_block_mapping(node):
            return self.last_line(node.value[-1][1])
        if isinstance(node, SequenceNode) and not node.flow_style and node.value:
            return self.last_line(node.value[-1])
        mark = node.end_mark
        line = mark.line if mark.column else mark.line - 1
        # A block scalar ends after the blank lines that follow it.
        while line > node.start_mark.line and _blank(self.lines[line]):
            line -= 1
        return line

    def _entry(self, key: ScalarNode, value: Node) -> _Entry:
        """
        Find the lines a mapping entry occupies

        Comments directly above the key, indented no deeper than it, belong to the entry.
        So do comments after its value that are indented deeper than the key.

        Parameters
        ----------
        key
            The entry's key.
        value
            The entry's value.

        Returns
        -------
        :
        """
        column = key.start_mark.column
        lead = key.start_mark.line
        while (
            lead > 0 and _comment(self.lines[lead - 1]) and _indent(self.lines[lead - 1]) <= column
        ):
            lead -= 1
        end = max(key.start_mark.line, self.last_line(value))
        for index in range(end + 1, len(self.lines)):
            line = self.lines[index]
            if _blank(line):
                continue
            if not (_comment(line) and _indent(line) > column):
                break
            end = index
        return _Entry(key, value, lead, end)

    def find(self, path: ConfigPath) -> _Entry | None:
        """
        Find the entry at a path of keys

        Parameters
        ----------
        path
            The keys from the top of the file.

        Returns
        -------
        :
            The entry, or `None` if a key along the path is absent or a parent is null.

        Raises
        ------
        _Unsafe
            If a parent is neither a block mapping nor null, or repeats a key.
        """
        node = self.root
        entry: _Entry | None = None
        for name in path:
            if _is_null(node):
                return None
            if not _is_block_mapping(node):
                raise _Unsafe(f"cannot edit inside `{name}`'s parent")
            assert isinstance(node, MappingNode)
            matches = [
                (key, value)
                for key, value in node.value
                if isinstance(key, ScalarNode) and key.value == name
            ]
            if not matches:
                return None
            if len(matches) > 1:
                raise _Unsafe(f"`{name}` is repeated")
            entry = self._entry(*matches[0])
            node = entry.value
        return entry

    def entry(self, path: ConfigPath) -> _Entry:
        """
        Find the entry at a path that must exist

        Parameters
        ----------
        path
            The keys from the top of the file.

        Returns
        -------
        :

        Raises
        ------
        _Unsafe
            If there is no such entry.
        """
        entry = self.find(path)
        if entry is None:
            raise _Unsafe(f"`{'.'.join(path)}` is missing")
        return entry

    def keys(self, path: ConfigPath) -> list[str]:
        """
        List the keys of the block mapping at a path

        Parameters
        ----------
        path
            The keys from the top of the file.

        Returns
        -------
        :
        """
        node = self.entry(path).value
        if not isinstance(node, MappingNode) or not _is_block_mapping(node):
            return []
        return [key.value for key, _ in node.value if isinstance(key, ScalarNode)]


class _Editor:
    """A configuration's text, edited line by line"""

    def __init__(self, text: str):
        """
        Split a configuration into lines

        Parameters
        ----------
        text
            The configuration as written.
        """
        self.newline = "\r\n" if "\r\n" in text else "\n"
        self.trailing_newline = text.endswith(("\n", "\r"))
        if text and not self.trailing_newline:
            text += self.newline
        self.lines = text.splitlines(keepends=True)

    @property
    def text(self) -> str:
        """The configuration as edited, ending as the original did"""
        text = "".join(self.lines)
        if not self.trailing_newline:
            text = text.removesuffix(self.newline)
        return text

    @property
    def document(self) -> _Document:
        """The nodes of the configuration as edited so far"""
        return _Document(self.lines)

    def rename(self, path: ConfigPath, name: str) -> None:
        """
        Rename the key at a path

        Parameters
        ----------
        path
            The keys from the top of the file.
        name
            The new key.

        Raises
        ------
        _Unsafe
            If the key is quoted or spans lines.
        """
        key = self.document.entry(path).key
        if key.style is not None or key.start_mark.line != key.end_mark.line:
            raise _Unsafe(f"cannot rename the key `{key.value}`")
        line = self.lines[key.start_mark.line]
        start, end = key.start_mark.column, key.end_mark.column
        self.lines[key.start_mark.line] = line[:start] + name + line[end:]

    def cut(self, path: ConfigPath) -> tuple[list[str], int]:
        """
        Remove the entry at a path, with its comments

        Parameters
        ----------
        path
            The keys from the top of the file.

        Returns
        -------
        :
            The removed lines and the column of the removed key.
        """
        entry = self.document.entry(path)
        removed = self.lines[entry.lead : entry.end + 1]
        del self.lines[entry.lead : entry.end + 1]
        self._close_gap(entry.lead)
        return removed, entry.column

    def drop(self, path: ConfigPath) -> None:
        """
        Remove the entry at a path, leaving the comments around it

        Parameters
        ----------
        path
            The keys from the top of the file.
        """
        document = self.document
        entry = document.entry(path)
        last = max(entry.key_line, document.last_line(entry.value))
        del self.lines[entry.key_line : last + 1]
        self._close_gap(entry.key_line)

    def drop_empty_key(self, path: ConfigPath) -> None:
        """
        Remove a key whose value is null, keeping a comment written after it

        Parameters
        ----------
        path
            The keys from the top of the file.

        Raises
        ------
        _Unsafe
            If the value is not null.
        """
        entry = self.document.entry(path)
        if not _is_null(entry.value):
            raise _Unsafe(f"`{entry.key.value}` still has settings")
        line = self.lines[entry.key_line]
        comment = line.find("#", entry.key.end_mark.column)
        if comment == -1:
            del self.lines[entry.key_line]
            self._close_gap(entry.key_line)
        else:
            self.lines[entry.key_line] = " " * entry.column + line[comment:]

    def _close_gap(self, index: int) -> None:
        """
        Remove a blank line left doubled by a removal

        Parameters
        ----------
        index
            The line where the removed lines stood.
        """
        if index < len(self.lines) and _blank(self.lines[index]):
            if index == 0 or _blank(self.lines[index - 1]):
                del self.lines[index]

    def insert(self, index: int, lines: list[str]) -> None:
        """
        Insert lines before a line

        Parameters
        ----------
        index
            The line to insert before; the number of lines appends.
        lines
            The lines to insert, each ending in a line break.
        """
        self.lines[index:index] = lines

    def append(self, path: ConfigPath, lines: list[str], column: int) -> None:
        """
        Add entries after the last entry of the block mapping at a path

        Parameters
        ----------
        path
            The keys from the top of the file to the mapping.
        lines
            The entries' lines.
        column
            The column the entries' keys are written at.

        Raises
        ------
        _Unsafe
            If the value at the path is not a non-empty block mapping.
        """
        document = self.document
        node = document.entry(path).value
        if not isinstance(node, MappingNode) or not _is_block_mapping(node):
            raise _Unsafe(f"`{'.'.join(path)}` is not a block mapping")
        last = document.entry((*path, node.value[-1][0].value)).end
        self.insert(last + 1, _shift(lines, node.start_mark.column - column))

    def line(self, column: int, text: str) -> str:
        """
        Write a new line in the file's style

        Parameters
        ----------
        column
            The indentation.
        text
            The line's content.

        Returns
        -------
        :
        """
        return " " * column + text + self.newline


def _shift(lines: list[str], delta: int) -> list[str]:
    """
    Change the indentation of lines

    Parameters
    ----------
    lines
        The lines.
    delta
        The number of spaces to add, or to remove when negative.

    Returns
    -------
    :
        The shifted lines. Blank lines stay blank.

    Raises
    ------
    _Unsafe
        If a line that is not a comment is indented less than the spaces to remove.
    """
    shifted: list[str] = []
    for line in lines:
        if _blank(line) or delta == 0:
            shifted.append(line)
        elif delta > 0:
            shifted.append(" " * delta + line)
        elif _indent(line) >= -delta:
            shifted.append(line[-delta:])
        elif _comment(line):
            shifted.append(line.lstrip(" "))
        else:
            raise _Unsafe("cannot reduce the indentation of a value")
    return shifted


Change = tuple[str, str]
"""A rewritten key, as a dotted path, and a sentence saying what happened to it"""


def _rename_or_drop(editor: _Editor, old: str, new: str) -> list[Change]:
    """
    Replace a top-level key with its current spelling

    Parameters
    ----------
    editor
        The configuration.
    old
        The deprecated key.
    new
        The current key. When it is already set, it wins, so the deprecated key is removed.

    Returns
    -------
    :
    """
    if editor.document.find((new,)) is not None:
        editor.drop((old,))
        return [(old, f"Removed `{old}`, which `{new}` overrides.")]
    editor.rename((old,), new)
    return [(old, f"Renamed `{old}` to `{new}`.")]


def _fix_github_style(editor: _Editor, config: dict[str, Any]) -> list[Change]:
    """
    Spell `github_style` as `repo_style`

    Parameters
    ----------
    editor
        The configuration.
    config
        The configuration as read.

    Returns
    -------
    :
    """
    if "github_style" not in config:
        return []
    return _rename_or_drop(editor, "github_style", "repo_style")


def _fix_inline_methods(editor: _Editor, config: dict[str, Any]) -> list[Change]:
    """
    Spell `inline_methods` as the placement key its value sets

    A boolean is `members_on_same_page` and a non-negative integer is
    `max_members_on_same_page`. Another value is left for the user unless the key it
    would set is already written, in which case it has no effect.

    Parameters
    ----------
    editor
        The configuration.
    config
        The configuration as read.

    Returns
    -------
    :
    """
    if "inline_methods" not in config:
        return []
    value = config["inline_methods"]
    if isinstance(value, bool):
        return _rename_or_drop(editor, "inline_methods", "members_on_same_page")
    if (isinstance(value, int) and value >= 0) or "max_members_on_same_page" in config:
        return _rename_or_drop(editor, "inline_methods", "max_members_on_same_page")
    return []


def _fix_site_language(editor: _Editor, config: dict[str, Any]) -> list[Change]:
    """
    Spell `site.language` as `site.lang`, Quarto's key

    Moving `site` then carries it to `quarto.format.html.lang`.

    Parameters
    ----------
    editor
        The configuration.
    config
        The configuration as read.

    Returns
    -------
    :
    """
    site = config.get("site")
    if not isinstance(site, dict) or "language" not in site:
        return []
    if "lang" in site:
        editor.drop(("site", "language"))
        return [("site.language", "Removed `site.language`, which `site.lang` overrides.")]
    editor.rename(("site", "language"), "lang")
    return [("site.language", "Renamed `site.language` to `site.lang`.")]


def _fix_site_top_level_keys(editor: _Editor, config: dict[str, Any]) -> list[Change]:
    """
    Move the Great Docs keys written under `site` to the top level

    A top-level key that is already set wins. A `site` emptied by the move is removed.

    Parameters
    ----------
    editor
        The configuration.
    config
        The configuration as read.

    Returns
    -------
    :
    """
    site = config.get("site")
    if not isinstance(site, dict):
        return []
    changes: list[Change] = []
    for key in LEGACY_SITE_KEYS:
        if key not in site:
            continue
        if key in config:
            editor.drop(("site", key))
            changes.append((f"site.{key}", f"Removed `site.{key}`, which `{key}` overrides."))
            continue
        lines, column = editor.cut(("site", key))
        editor.insert(editor.document.entry(("site",)).lead, _shift(lines, -column))
        changes.append((f"site.{key}", f"Moved `site.{key}` to `{key}`."))
    if changes and not editor.document.keys(("site",)):
        editor.drop_empty_key(("site",))
        changes.append(("site", "Removed `site`, which the move left empty."))
    return changes


def _fix_site(editor: _Editor, config: dict[str, Any]) -> list[Change]:
    """
    Move `site` to `quarto.format.html`

    Without a `quarto` key, `site` becomes `quarto` with `format` and `html` inserted
    above its settings. When `quarto.format.html` exists, each setting moves into it,
    and a setting it already has wins, as it does when the configuration loads.
    Otherwise `site` moves under `quarto`, creating `format` when needed.

    Parameters
    ----------
    editor
        The configuration.
    config
        The configuration as read.

    Returns
    -------
    :
    """
    site = config.get("site")
    if not isinstance(site, dict) or not site:
        return []
    document = editor.document
    if document.find(("quarto",)) is None:
        _site_to_quarto(editor)
        return [("site", "Moved `site` to `quarto.format.html`.")]
    if document.find(("quarto", "format", "html")) is None:
        _site_under_quarto(editor)
        return [("site", "Moved `site` to `quarto.format.html`.")]
    dropped = _merge(editor, ("site",), ("quarto", "format", "html"))
    message = "Moved `site` into `quarto.format.html`."
    for name in dropped:
        target = "quarto.format.html" + name.removeprefix("site")
        message += f" Removed `{name}`, which `{target}` overrides."
    return [("site", message)]


def _site_to_quarto(editor: _Editor) -> None:
    """
    Turn `site` into `quarto.format.html` where it stands

    Parameters
    ----------
    editor
        The configuration, which has `site` and no `quarto`.

    Raises
    ------
    _Unsafe
        If `site` is not a mapping on one line or below its key, or its key line holds
        anything but the key and a comment.
    """
    site = editor.document.entry(("site",))
    if not isinstance(site.value, MappingNode):
        raise _Unsafe("`site` is not a mapping")
    start, end = site.value.start_mark, site.value.end_mark
    if site.value.flow_style:
        if start.line != end.line:
            raise _Unsafe("`site` spans lines")
        line = editor.lines[start.line]
        editor.lines[start.line] = (
            line[: start.column]
            + "{format: {html: "
            + line[start.column : end.column]
            + "}}"
            + line[end.column :]
        )
        editor.rename(("site",), "quarto")
        return
    line = editor.lines[site.key_line]
    after_key = line[site.key.end_mark.column :].strip()
    after_colon = after_key[1:].strip()
    if not after_key.startswith(":") or (after_colon and not after_colon.startswith("#")):
        raise _Unsafe("cannot rename `site`")
    unit = start.column - site.column
    editor.rename(("site",), "quarto")
    body = _shift(editor.lines[site.key_line + 1 : site.end + 1], 2 * unit)
    header = [
        editor.line(site.column + unit, "format:"),
        editor.line(site.column + 2 * unit, "html:"),
    ]
    editor.lines[site.key_line + 1 : site.end + 1] = header + body


def _site_under_quarto(editor: _Editor) -> None:
    """
    Move `site` into `quarto` as `format.html`

    Parameters
    ----------
    editor
        The configuration, whose `quarto` has no `format.html`.

    Raises
    ------
    _Unsafe
        If `site` is not a block mapping, or `quarto` is not a block mapping without
        `format`. Validation accepts only `html` under `format`, so a `format` without
        it is empty.
    """
    document = editor.document
    site = document.entry(("site",))
    if not isinstance(site.value, MappingNode) or site.value.flow_style:
        raise _Unsafe("`site` is not a block mapping")
    if site.key.style is not None:
        raise _Unsafe("cannot rename `site`")
    if document.find(("quarto", "format")) is not None:
        raise _Unsafe("`quarto.format` is empty")
    lines, column = editor.cut(("site",))
    key_line = site.key_line - site.lead
    lines[key_line] = (
        lines[key_line][: site.column] + "html" + lines[key_line][site.key.end_mark.column :]
    )
    unit = site.value.start_mark.column - site.column
    lines = [*lines[:key_line], editor.line(column, "format:"), *_shift(lines[key_line:], unit)]
    editor.append(("quarto",), lines, column)


def _merge(editor: _Editor, source: ConfigPath, target: ConfigPath) -> list[str]:
    """
    Move each entry of one block mapping into another, keeping the target's values

    Parameters
    ----------
    editor
        The configuration.
    source
        The keys of the mapping to empty, which is then removed. Comments left inside
        it move to the target.
    target
        The keys of the mapping to fill.

    Returns
    -------
    :
        The dotted source keys that were removed because the target sets them.

    Raises
    ------
    _Unsafe
        If the target sets a key to null where the source has a mapping, since the
        source's mapping wins at load.
    """
    dropped: list[str] = []
    document = editor.document
    source_column = document.entry(source).value.start_mark.column
    for name in document.keys(source):
        document = editor.document
        moving = document.entry((*source, name))
        existing = document.find((*target, name))
        if existing is None:
            lines, column = editor.cut((*source, name))
            editor.append(target, lines, column)
        elif _is_block_mapping(moving.value) and _is_block_mapping(existing.value):
            dropped += _merge(editor, (*source, name), (*target, name))
        elif _is_null(existing.value) and isinstance(moving.value, MappingNode):
            raise _Unsafe(f"`{'.'.join((*target, name))}` is null")
        else:
            editor.drop((*source, name))
            dropped.append(".".join((*source, name)))
    entry = editor.document.entry(source)
    leftover = editor.lines[entry.key_line + 1 : entry.end + 1]
    del editor.lines[entry.key_line + 1 : entry.end + 1]
    editor.drop_empty_key(source)
    if leftover:
        editor.append(target, leftover, source_column)
    return dropped


def _fix_language(editor: _Editor, config: dict[str, Any]) -> list[Change]:
    """
    Move a top-level `language` tag to `quarto.format.html.lang`

    A `quarto.format.html.lang` already set wins, so `language` is removed. Without a
    `quarto` key, `language` becomes `quarto` with `format` and `html` inserted above it,
    leaving the comments above it in place. A `language` mapping is Quarto's string
    overrides, not a tag, and is left alone.

    Parameters
    ----------
    editor
        The configuration.
    config
        The configuration as read.

    Returns
    -------
    :

    Raises
    ------
    _Unsafe
        If `site` is still set, since its language would win over this one, or the
        `quarto` or `quarto.format.html` that would hold `lang` is not a block mapping.
    """
    if not isinstance(config.get("language"), str):
        return []
    if "site" in config:
        raise _Unsafe("`site` has not moved to `quarto.format.html`")
    document = editor.document
    if document.find(("quarto", "format", "html", "lang")) is not None:
        editor.drop(("language",))
        return [("language", "Removed `language`, which `quarto.format.html.lang` overrides.")]
    language = document.entry(("language",))
    editor.rename(("language",), "lang")
    if document.find(("quarto",)) is None:
        column = language.column
        header = [
            editor.line(column, "quarto:"),
            editor.line(column + 2, "format:"),
            editor.line(column + 4, "html:"),
        ]
        body = _shift(editor.lines[language.key_line : language.end + 1], 6)
        editor.lines[language.key_line : language.end + 1] = header + body
    elif document.find(("quarto", "format")) is None:
        lines, column = editor.cut(("lang",))
        block = [
            editor.line(column, "format:"),
            editor.line(column + 2, "html:"),
            *_shift(lines, 4),
        ]
        editor.append(("quarto",), block, column)
    else:
        lines, column = editor.cut(("lang",))
        editor.append(("quarto", "format", "html"), lines, column)
    return [("language", "Moved `language` to `quarto.format.html.lang`.")]


_FIXES: tuple[Callable[[_Editor, dict[str, Any]], list[Change]], ...] = (
    _fix_github_style,
    _fix_inline_methods,
    _fix_site_language,
    _fix_site_top_level_keys,
    _fix_site,
    _fix_language,
)
"""
The rewrites, in order

`site` moves after its own keys have their current spellings, and `language` moves last,
into the `quarto.format.html` that `site` may have become.
"""


def _read(text: str) -> dict[str, Any]:
    """
    Read a configuration as the build does

    Parameters
    ----------
    text
        The configuration.

    Returns
    -------
    :
        The settings, empty for a file that holds no mapping.
    """
    value = read_yaml(io.StringIO(text))
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _findings(config: dict[str, Any]) -> set[str]:
    """
    List the keys lint reports in a configuration

    Parameters
    ----------
    config
        The configuration as read.

    Returns
    -------
    :
        The reported keys, as dotted paths.
    """
    result = LintResult()
    check_config_keys(config, result)
    return {issue.symbol for issue in result.issues}


class _Loader:
    """Loads configuration text as the build would, from one scratch file"""

    def __init__(self, directory: Path):
        """
        Choose where configurations are written to be loaded

        Parameters
        ----------
        directory
            A scratch directory. Every load uses the same path, so a setting that depends
            on the file's location loads the same way each time.
        """
        self.path = directory / "great-docs.yml"

    def load(self, text: str) -> dict[str, Any]:
        """
        Load a configuration with defaults merged and legacy spellings translated

        Parameters
        ----------
        text
            The configuration.

        Returns
        -------
        :
        """
        _ = self.path.write_text(text, encoding="utf-8")
        with warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()):
            warnings.simplefilter("ignore")
            return Config(self.path.parent, config_path=self.path).to_dict()


def fix_config_text(text: str) -> tuple[str, list[LintIssue]]:
    """
    Rewrite the deprecated key spellings in a configuration

    Each rewrite is kept only if the configuration still loads to the same settings and
    lint reports fewer keys than before. A rewrite that fails either test, or that would
    disturb the YAML around the keys it edits, is skipped and its finding stays.

    Parameters
    ----------
    text
        The configuration as written.

    Returns
    -------
    :
        The rewritten configuration and one `config-key` issue per rewritten key, whose
        message says what changed.
    """
    try:
        config = _read(text)
    except ValueError:
        return text, []
    if not _findings(config):
        return text, []
    fixed: list[LintIssue] = []
    with tempfile.TemporaryDirectory() as directory:
        loader = _Loader(Path(directory))
        try:
            expected = loader.load(text)
        except ConfigError:
            return text, []
        for fix in _FIXES:
            editor = _Editor(text)
            try:
                changes = fix(editor, config)
                if not changes:
                    continue
                rewritten = editor.text
                rewritten_config = _read(rewritten)
                if not _findings(rewritten_config) < _findings(config):
                    continue
                if loader.load(rewritten) != expected:
                    continue
            except (_Unsafe, ValueError):
                continue
            text, config = rewritten, rewritten_config
            fixed += [
                LintIssue(check="config-key", severity="warning", symbol=symbol, message=message)
                for symbol, message in changes
            ]
    return text, fixed


def fix_config_file(path: Path) -> list[LintIssue]:
    """
    Rewrite the deprecated key spellings in a configuration file

    Parameters
    ----------
    path
        The configuration file. A missing file is left alone.

    Returns
    -------
    :
        One `config-key` issue per rewritten key, whose message says what changed.
    """
    if not path.is_file():
        return []
    with open(path, encoding="utf-8", newline="") as file:
        text = file.read()
    rewritten, fixed = fix_config_text(text)
    if rewritten != text:
        with open(path, "w", encoding="utf-8", newline="") as file:
            _ = file.write(rewritten)
    return fixed
