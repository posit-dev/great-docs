"""Preserve source formatting while rebasing recognised documentation inputs"""

from __future__ import annotations

import copy
import io
import json
import os
import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeAlias
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from yaml import BaseLoader, YAMLError
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode
from yaml12 import read_yaml

from great_docs._content.naming import strip_numeric_prefix
from great_docs._source_refs import fenced_code_spans, inline_code_spans, source_reference_spans
from great_docs._website import quarto_defaults
from great_docs._yaml import YamlScalar, YamlValue

from . import frontmatter_paths
from .model import (
    DuplicateYAMLKey,
    MigrationError,
    Move,
    Note,
    absolute_path,
    check_symlinks,
    moved_path,
)

ConfigPath = tuple[str | int, ...]
ConfigMapping: TypeAlias = dict[YamlScalar, YamlValue]


@dataclass(frozen=True)
class ContentDirectory:
    """A recognised content root and how the build renames it for publishing"""

    source: Path
    output_name: str
    strip_prefix: bool

    output_move: Move | None = None
    """The published directory before and after relocation when `output` is set"""


def _denormalize(
    target: Path, content_directories: tuple[ContentDirectory, ...], moves: tuple[Move, ...]
) -> tuple[Path, Path] | None:
    """
    Resolve a target through the build's own directory rename and prefix rule

    Return both the real, on-disk source file (to fingerprint and validate
    against) and the target's republished path: the same renamed/stripped
    shape the reference was written in, relocated only by however much its
    content directory itself moves. The build reapplies that rename and
    prefix strip regardless of where the source directory lives, so
    rewriting through the real, still-prefixed filename would silently
    reinstate or remove a transform the reference never asked for.

    Parameters
    ----------
    target
        A path that does not exist literally on disk.
    content_directories
        Recognised content roots, in the shape `analyse()` builds them.
    moves
        The migration's directory moves, used to relocate the republished path.

    Returns
    -------
    :
        `(real_source_file, republished_path)`, or `None` if `target` doesn't
        match any recognised content directory.
    """
    for directory in content_directories:
        output = directory.output_move
        renamed = (
            output.source if output is not None else directory.source.parent / directory.output_name
        )
        if target.is_relative_to(renamed):
            relative = target.relative_to(renamed)
            if output is not None:
                republished_root = output.destination if moves else output.source
            else:
                republished_root = (
                    moved_path(directory.source, moves).parent / directory.output_name
                )
        elif target.is_relative_to(directory.source):
            relative = target.relative_to(directory.source)
            republished_root = moved_path(directory.source, moves)
        else:
            continue
        if not relative.parts:
            return None
        republished = republished_root / relative
        if not directory.strip_prefix:
            candidate = directory.source / relative
            return (candidate, republished) if candidate.is_file() else None
        current = directory.source
        for part in relative.parts[:-1]:
            if not current.is_dir():
                return None
            matches = [
                child
                for child in current.iterdir()
                if child.is_dir() and strip_numeric_prefix(child.name) == part
            ]
            if len(matches) != 1:
                return None
            current = matches[0]
        if not current.is_dir():
            return None
        last = relative.parts[-1]
        stems = {last, Path(last).with_suffix(".qmd").name, Path(last).with_suffix(".md").name}
        matches = [
            child
            for child in current.iterdir()
            if child.is_file() and strip_numeric_prefix(child.name) in stems
        ]
        return (matches[0], republished) if len(matches) == 1 else None
    return None


GENERATED_REFERENCE = re.compile(
    r"(?:\.\.?/)*(?:reference/[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\.(?:html|qmd)|llms(?:-full)?\.txt)\Z"
)
_PATH_FIELDS = (
    ("user_guide",),
    ("user_guide", "dir"),
    ("sections", "*", "dir"),
    ("custom_pages",),
    ("custom_pages", "dir"),
    ("custom_pages", "*"),
    ("custom_pages", "*", "dir"),
    ("bibliography",),
    ("bibliography", "*"),
    ("csl",),
    ("site", "css"),
    ("site", "css", "*"),
    ("quarto", "format", "html", "css"),
    ("quarto", "format", "html", "css", "*"),
    ("pre_render",),
    ("pre_render", "*"),
    ("freeze", "pre_render"),
    ("freeze", "pre_render", "*"),
    ("quarto", "project", "post-render"),
    ("quarto", "project", "post-render", "*"),
    ("logo",),
    ("logo", "light"),
    ("logo", "dark"),
    ("hero", "logo"),
    ("hero", "logo", "light"),
    ("hero", "logo", "dark"),
    ("favicon",),
    ("favicon", "icon"),
    ("favicon", "apple_touch"),
    ("favicon", "og_image"),
    ("include_in_header", "*", "file"),
    ("llms_txt", "index"),
    ("llms_txt", "full"),
    ("skill", "file"),
    ("skill", "extra_body"),
    ("skill", "skills", "*", "file"),
    ("social_cards", "image"),
    ("authors", "*", "image"),
)
QUARTO_HTML_SETTINGS = (("site",), ("quarto", "format", "html"))
"""Where the configuration holds Quarto HTML settings, the first being deprecated"""


def read_config(text: str) -> ConfigMapping:
    """Read the unmerged configuration with the project's YAML 1.2 semantics"""
    try:
        value = read_yaml(io.StringIO(text))
    except (ValueError, TypeError, RecursionError) as error:
        raise MigrationError(f"Cannot read configuration: {error}") from error
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise MigrationError("The configuration must contain a mapping of options")
    return value


def config_paths(config: ConfigMapping, source_dir: Path) -> Iterator[tuple[ConfigPath, str]]:
    """
    Yield documented source-path scalars without treating ordering entries as paths

    A Quarto HTML setting that holds either a name or a path counts only when it
    names a file relative to `source_dir`, by the rule the build uses, so the
    migration rebases exactly the values that the build reads as paths.

    Parameters
    ----------
    config
        The unmerged configuration.
    source_dir
        The directory that holds the configuration.

    Returns
    -------
    :
        Each path scalar's location in `config`, with its value.
    """

    def descend(
        value: YamlValue, pattern: tuple[str, ...], path: ConfigPath
    ) -> Iterator[tuple[ConfigPath, str]]:
        if not pattern:
            if isinstance(value, str) and value:
                yield path, value
            return
        key, *tail = pattern
        if key == "*" and isinstance(value, list):
            for index, item in enumerate(value):
                yield from descend(item, tuple(tail), (*path, index))
        elif isinstance(value, dict) and key in value:
            yield from descend(value[key], tuple(tail), (*path, key))

    for pattern in _PATH_FIELDS:
        yield from descend(config, pattern, ())
    for prefix in QUARTO_HTML_SETTINGS:
        html: YamlValue = config
        for key in prefix:
            html = html.get(key) if isinstance(html, dict) else None
        if not isinstance(html, dict):
            continue
        for path, value in quarto_defaults.file_settings(html):
            if quarto_defaults.named_file(value, source_dir) is not None:
                yield (*prefix, *path), value


def local_path(value: str, source_dir: Path) -> Path | None:
    """Resolve literal configuration paths while leaving URLs outside migration"""
    url = urlsplit(value)
    if url.scheme or url.netloc or not url.path:
        return None
    return absolute_path(source_dir / value)


def _nodes(text: str) -> tuple[dict[ConfigPath, Node], set[int]]:
    try:
        root = BaseLoader(text).get_single_node()
    except YAMLError as error:
        raise MigrationError(f"Cannot locate configuration source spans: {error}") from error
    nodes: dict[ConfigPath, Node] = {}

    def visit(node: Node, path: ConfigPath, ancestors: frozenset[int]) -> None:
        if id(node) in ancestors:
            raise MigrationError("Recursive YAML aliases cannot be migrated")
        nodes[path] = node
        if isinstance(node, MappingNode):
            keys: set[str] = set()
            for key, value in node.value:
                if not isinstance(key, ScalarNode):
                    raise MigrationError("Complex YAML mapping keys cannot be migrated")
                if key.value in keys:
                    raise DuplicateYAMLKey(f"Duplicate YAML key: {key.value}")
                keys.add(key.value)
                visit(value, (*path, key.value), ancestors | {id(node)})
        elif isinstance(node, SequenceNode):
            for index, value in enumerate(node.value):
                visit(value, (*path, index), ancestors | {id(node)})

    if root is not None:
        visit(root, (), frozenset())
    # A node's span starts at its first property, so an anchored or tagged
    # node starts with its indicator. An alias composes to the anchored node.
    unsafe = {
        node.start_mark.index
        for node in nodes.values()
        if text[node.start_mark.index : node.start_mark.index + 1] in {"&", "!"}
    }
    return nodes, unsafe


def _check_span(path: ConfigPath, nodes: dict[ConfigPath, Node], unsafe: set[int]) -> None:
    for length in range(len(path) + 1):
        node = nodes.get(path[:length])
        if node is not None and node.start_mark.index in unsafe:
            raise MigrationError(
                f"Cannot independently edit an anchored, aliased, or tagged option: {path}"
            )
    node = nodes.get(path)
    if isinstance(node, ScalarNode) and node.style in {"|", ">"}:
        raise MigrationError(f"Cannot independently edit a block scalar: {path}")


def _scalar(value: str, node: ScalarNode) -> str:
    if node.style == "'":
        return "'" + value.replace("'", "''") + "'"
    if node.style == '"':
        return json.dumps(value, ensure_ascii=False)
    if (
        not value
        or value != value.strip()
        or value[0] in "-?:,[]{}#&*!|>'\"%@`"
        or any(char in value for char in (": ", " #", "\n", "\r", ",", "[", "]", "{", "}"))
    ):
        return json.dumps(value, ensure_ascii=False)
    try:
        parsed = read_config("value: " + value)["value"]
    except MigrationError:
        return json.dumps(value, ensure_ascii=False)
    return (
        value
        if isinstance(parsed, str) and parsed == value
        else json.dumps(value, ensure_ascii=False)
    )


def _set(config: ConfigMapping, path: ConfigPath, value: Any) -> None:
    parent: Any = config
    for position, key in enumerate(path[:-1]):
        if isinstance(key, int):
            # An int key names an entry the caller already found in `config`
            # (e.g. a `sections[index]`); index into it rather than auto-vivifying,
            # which would discard the sibling entries around it.
            parent = parent[key]
            continue
        # Auto-vivify a container of whatever shape the *next* key needs, matching
        # how a newly discovered, previously unconfigured leaf gets nested. Judge
        # by the next key rather than the current value's type: an existing value
        # of the wrong shape (e.g. a list where a dict is needed) must still be
        # overwritten, the same as a missing one, rather than raising.
        wants_list = isinstance(path[position + 1], int)
        if not isinstance(parent.get(key), list if wants_list else dict):
            parent[key] = [] if wants_list else {}
        parent = parent[key]
    parent[path[-1]] = value


def rewrite_config(
    text: str,
    moves: tuple[Move, ...],
    source_dir: Path,
    destination: Path,
    *,
    pinned: Collection[ConfigPath] = (),
    navigation: dict[ConfigPath, str] | None = None,
) -> str:
    """
    Rebase documented path scalars while preserving all surrounding YAML bytes

    Apply the planned navigation edits alongside updates to relative filesystem
    paths. Validate the complete result with YAML 1.2 against an independently
    updated mapping. Reject spans shared by aliases, explicit tags, or block scalars.

    Parameters
    ----------
    text
        Original YAML text.
    moves
        Source files and directories to relocate.
    source_dir
        Current configuration directory.
    destination
        New configuration directory.
    pinned
        Fields whose inputs stay at their configured paths.
    navigation
        New navigation link values keyed by their YAML field locations.
    """
    config = read_config(text)
    expected = copy.deepcopy(config)
    nodes, unsafe = _nodes(text)
    replacements: list[tuple[int, int, str]] = []
    paths: dict[ConfigPath, str] = navigation.copy() if navigation is not None else {}
    for path, value in config_paths(config, source_dir):
        if path in pinned:
            continue
        target = local_path(value, source_dir)
        if target is None or Path(value).is_absolute():
            continue
        check_symlinks(source_dir / value)
        target = moved_path(target, moves)
        replacement = Path(os.path.relpath(target, destination)).as_posix()
        if replacement != value:
            paths[path] = replacement
    for path, replacement in paths.items():
        node = nodes.get(path)
        if not isinstance(node, ScalarNode):
            raise MigrationError(f"Cannot locate a scalar source span: {path}")
        _check_span(path, nodes, unsafe)
        replacements.append(
            (node.start_mark.index, node.end_mark.index, _scalar(replacement, node))
        )
        parent: Any = expected
        for key in path[:-1]:
            parent = parent[key]
        parent[path[-1]] = replacement
    for start, end, replacement in sorted(replacements, reverse=True):
        text = text[:start] + replacement + text[end:]
    if read_config(text) != expected:
        raise MigrationError("Rebasing paths changed unrelated configuration values")
    return text


def set_config_values(text: str, updates: dict[ConfigPath, Any]) -> str:
    """Materialise discovered inputs without serialising existing configuration"""
    expected = read_config(text)
    for path, value in updates.items():
        nodes, unsafe = _nodes(text)
        _check_span(path, nodes, unsafe)
        _set(expected, path, value)
        node = nodes.get(path)
        if node is not None:
            text = (
                text[: node.start_mark.index]
                + json.dumps(value, ensure_ascii=False)
                + text[node.end_mark.index :]
            )
            continue
        parent_path = path[:-1]
        parent = nodes.get(parent_path)
        if parent is not None and not isinstance(parent, MappingNode):
            nested: Any = {path[-1]: value}
            text = (
                text[: parent.start_mark.index]
                + json.dumps(nested, ensure_ascii=False)
                + text[parent.end_mark.index :]
            )
        elif parent is None and parent_path:
            nested = value
            ancestor = path
            while ancestor not in nodes and len(ancestor) > 1:
                nested = {ancestor[-1]: nested}
                ancestor = ancestor[:-1]
            text = set_config_values(text, {ancestor: nested})
        else:
            entry = f"{path[-1]}: {json.dumps(value, ensure_ascii=False)}"
            newline = "\r\n" if "\r\n" in text else "\n"
            if isinstance(parent, MappingNode) and parent.flow_style:
                index = parent.end_mark.index - 1
                insertion = (", " if parent.value else "") + entry
            else:
                index = parent.end_mark.index if parent is not None else len(text)
                indent = parent.start_mark.column if parent is not None else 0
                insertion = (
                    (newline if index and text[index - 1] != "\n" else "")
                    + " " * indent
                    + entry
                    + newline
                )
            text = text[:index] + insertion + text[index:]
    if read_config(text) != expected:
        raise MigrationError("Materialising inputs changed unrelated configuration values")
    return text


def _locate(text: str, offset: int) -> tuple[int, str]:
    """Find the line number and text containing an offset into a document"""
    line = text.count("\n", 0, offset) + 1
    start = text.rfind("\n", 0, offset) + 1
    end = text.find("\n", offset)
    return line, text[start : end if end != -1 else len(text)]


_SHORTCODE = re.compile(r"\{\{<\s*([\w-]+)\s+([^>]+?)\s*>}}")
_SHORTCODE_FILE_ARGUMENT = re.compile(
    r"[/\\]|\.(?:qmd|ipynb|py|r|jl|md|mp4|webm|mov|m4v|mp3|wav|ogg|pdf"
    r"|png|jpe?g|gif|svg|webp|csv|json|ya?ml)\b",
    re.IGNORECASE,
)


def _rewrite_bibliography(
    frontmatter: str, source: Path, relocated: Path, moves: tuple[Move, ...]
) -> tuple[str, set[Path]]:
    """
    Rebase local bibliography files without changing other frontmatter values

    Reject the entire field when any entry lacks an independent, valid scalar
    span or an existing local file.
    """
    config = read_config(frontmatter)
    value = config.get("bibliography")
    items = [item for item in value if isinstance(item, str)] if isinstance(value, list) else []
    if isinstance(value, str):
        entries: tuple[tuple[ConfigPath, str], ...] = ((("bibliography",), value),)
    elif isinstance(value, list) and value and len(items) == len(value):
        entries = tuple((("bibliography", index), item) for index, item in enumerate(items))
    else:
        raise MigrationError("Bibliography must be a path or a nonempty list of paths")
    nodes, unsafe = _nodes(frontmatter)
    _check_span(("bibliography",), nodes, unsafe)
    expected = copy.deepcopy(config)
    replacements: list[tuple[int, int, str]] = []
    rebased: list[YamlValue] = []
    inputs: set[Path] = set()
    for path, original in entries:
        target = local_path(original, source.parent)
        if target is None or Path(original).is_absolute():
            raise MigrationError(f"Unsupported bibliography path: {original}")
        check_symlinks(source.parent / original)
        if not target.is_file():
            raise MigrationError(f"Bibliography file does not exist: {original}")
        node = nodes.get(path)
        if not isinstance(node, ScalarNode):
            raise MigrationError(f"Cannot locate a bibliography path span: {path}")
        _check_span(path, nodes, unsafe)
        inputs.add(target)
        replacement = Path(os.path.relpath(moved_path(target, moves), relocated.parent)).as_posix()
        if replacement != original:
            replacements.append(
                (node.start_mark.index, node.end_mark.index, _scalar(replacement, node))
            )
        rebased.append(replacement)
    expected["bibliography"] = rebased[0] if isinstance(value, str) else rebased
    for start, end, replacement in sorted(replacements, reverse=True):
        frontmatter = frontmatter[:start] + replacement + frontmatter[end:]
    if read_config(frontmatter) != expected:
        raise MigrationError("Rebasing bibliography changed unrelated frontmatter values")
    return frontmatter, inputs


_INCLUDE_FIELDS = ("include-in-header", "include-before-body", "include-after-body")
_FRONTMATTER_FIELDS = ("image", "bibliography", "csl", "resources", *_INCLUDE_FIELDS)


def _frontmatter_fields(
    value: YamlValue, path: ConfigPath = ()
) -> Iterator[tuple[ConfigPath, YamlValue]]:
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(key, str):
                nested = (*path, key)
                if key in _FRONTMATTER_FIELDS:
                    yield nested, child
                else:
                    yield from _frontmatter_fields(child, nested)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _frontmatter_fields(child, (*path, index))


def _frontmatter_values(field: str, value: YamlValue) -> Iterator[YamlValue]:
    entries = (
        value
        if isinstance(value, list) and field in ("resources", "bibliography", *_INCLUDE_FIELDS)
        else [value]
    )
    for item in entries:
        if field in _INCLUDE_FIELDS and isinstance(item, dict):
            if item.keys() == {"text"} and isinstance(item["text"], str):
                continue
            if item.keys() == {"file"}:
                item = item["file"]
        yield item


def _rewrite_frontmatter(
    text: str, source: Path, relocated: Path, moves: tuple[Move, ...]
) -> tuple[str, set[Path], list[Note]]:
    """
    Rebase bibliography entries and verify other front-matter file references

    Return a located blocking reason for each value whose target cannot be preserved.
    """
    match = re.match(r"\A---\s*\n(.*?)\n---\s*(?:\n|$)", text, re.DOTALL)
    if match is None:
        return text, set(), []
    body = match[1]
    start = match.start(1)
    inputs: set[Path] = set()
    blockers: list[Note] = []

    def block(field: str, offset: int, reason: str) -> None:
        line, snippet = _locate(text, start + offset)
        blockers.append(
            Note(
                f"{source}: Check the front-matter {field} value. {reason}.",
                category="Frontmatter References to Resolve",
                path=source,
                line=line,
                snippet=snippet,
            )
        )

    bibliography_error: str | None = None
    try:
        config = read_config(body)
        nodes, unsafe = _nodes(body)
        if "bibliography" in config:
            try:
                rewritten, bibliography_inputs = _rewrite_bibliography(
                    body, source, relocated, moves
                )
            except (MigrationError, OSError, ValueError) as error:
                bibliography_error = str(error)
            else:
                inputs.update(bibliography_inputs)
                if rewritten != body:
                    text = text[:start] + rewritten + text[match.end(1) :]
                    nodes, unsafe = _nodes(rewritten)
    except MigrationError as error:
        fields = "|".join(_FRONTMATTER_FIELDS)
        for field_match in re.finditer(rf"(?m)^[ \t]*(?P<field>{fields})[ \t]*:", body):
            block(field_match["field"], field_match.start(), str(error))
        return text, inputs, blockers

    for path, value in _frontmatter_fields(config):
        field = str(path[-1])
        parent = nodes.get(path[:-1])
        keys: list[tuple[Node, Node]] = parent.value if isinstance(parent, MappingNode) else []
        key = next(
            (key for key, _ in keys if isinstance(key, ScalarNode) and key.value == field),
            None,
        )
        if key is None:
            offset = parent.start_mark.index if parent is not None else 0
            block(
                field, offset, "Make this inherited file reference explicit before moving the page"
            )
            continue
        offset = key.start_mark.index
        if path == ("bibliography",):
            if bibliography_error is not None:
                block(field, offset, bibliography_error)
            continue
        try:
            _check_span(path, nodes, unsafe)
        except MigrationError as error:
            block(field, offset, str(error))
            continue
        for item in _frontmatter_values(field, value):
            if not isinstance(item, str) or not item:
                block(field, offset, f"{item!r} is not a supported file value")
                continue
            try:
                inputs.update(
                    frontmatter_paths.verify_path(
                        item, source.parent, relocated.parent, moves, resources=field == "resources"
                    )
                )
            except (MigrationError, OSError, ValueError) as error:
                block(field, offset, str(error))
    return text, inputs, blockers


def rewrite_document(
    text: str,
    source: Path,
    moves: tuple[Move, ...],
    *,
    generated_homepage: Path | None = None,
    content_directories: tuple[ContentDirectory, ...] = (),
) -> tuple[str, tuple[Path, ...], tuple[Note, ...], tuple[Note, ...]]:
    """
    Rebase static document destinations against their original source targets

    Return edited text, source inputs, manual follow-up, and blocking references.
    The build stages source-correct references into its own output coordinates.
    Preserve surrounding Markdown, HTML, examples, URL queries, and fragments.
    """
    inputs: set[Path] = set()
    follow_up: list[Note] = []
    blockers: list[Note] = []
    relocated = moved_path(source, moves)
    spans = source_reference_spans(text, html=source.suffix.lower() in {".html", ".htm"})
    for start, end in reversed(spans):
        value = text[start:end]
        if any(token in value for token in ("{{", "${", "<%")):
            line, snippet = _locate(text, start)
            follow_up.append(
                Note(
                    f"Review dynamic reference in {source}: {value}",
                    category="Dynamic References to Review",
                    path=source,
                    line=line,
                    snippet=snippet,
                )
            )
            continue
        url = urlsplit(value)
        if url.scheme or url.netloc or not url.path or value.startswith("/"):
            continue
        target = absolute_path(source.parent / unquote(url.path))
        input_target = target
        republished: Path | None = None
        try:
            check_symlinks(source.parent / unquote(url.path))
            check_symlinks(target)
            if (
                generated_homepage is not None
                and target in {generated_homepage, generated_homepage.with_suffix(".html")}
                and not target.exists()
            ):
                # The README-backed homepage keeps its published identity after relocation.
                continue
            if not target.exists() and target.suffix.lower() == ".html":
                candidates = [target.with_suffix(suffix) for suffix in (".qmd", ".md")]
                matches = [candidate for candidate in candidates if candidate.is_file()]
                if matches:
                    if len(matches) == 1:
                        input_target = matches[0]
                        check_symlinks(input_target)
                    else:
                        raise MigrationError(
                            f"Cannot resolve rendered page reference in {source}: {value}"
                        )
                else:
                    resolved = {
                        found[0]: found[1]
                        for candidate in candidates
                        if (found := _denormalize(candidate, content_directories, moves))
                        is not None
                    }
                    if len(resolved) == 1:
                        input_target, republished = next(iter(resolved.items()))
                        republished = republished.with_suffix(target.suffix)
                        check_symlinks(input_target)
                    elif not resolved and GENERATED_REFERENCE.fullmatch(unquote(url.path)):
                        continue
                    elif not resolved:
                        # `target` was computed from `source`'s current, pre-move location, so
                        # a reference nothing here resolves was already broken before the move.
                        # The migration didn't break it and can't fix it either; leave the text
                        # untouched and flag it for manual review instead of blocking on it.
                        line, snippet = _locate(text, start)
                        follow_up.append(
                            Note(
                                f"Reference to a page that does not exist in {source}: {value}",
                                category="References Already Broken Before the Move",
                                path=source,
                                line=line,
                                snippet=snippet,
                            )
                        )
                        continue
                    else:
                        raise MigrationError(
                            f"Cannot resolve rendered page reference in {source}: {value}"
                        )
            if not input_target.exists():
                denormalized = _denormalize(input_target, content_directories, moves)
                if denormalized is not None:
                    input_target, republished = denormalized
                    check_symlinks(input_target)
                elif GENERATED_REFERENCE.fullmatch(unquote(url.path)):
                    # Generated API pages have published identities but no repository source.
                    continue
                else:
                    # Same reasoning as the rendered-page case above: already broken before
                    # the move, so not this migration's problem to fix.
                    line, snippet = _locate(text, start)
                    follow_up.append(
                        Note(
                            f"Reference to a file that does not exist in {source}: {value}",
                            category="References Already Broken Before the Move",
                            path=source,
                            line=line,
                            snippet=snippet,
                        )
                    )
                    continue
        except (OSError, MigrationError) as error:
            line, snippet = _locate(text, start)
            blockers.append(
                Note(
                    str(error),
                    category="Broken References to Fix",
                    path=source,
                    line=line,
                    snippet=snippet,
                )
            )
            continue
        inputs.add(input_target)
        if republished is not None:
            moved = republished
        else:
            moved = moved_path(input_target, moves)
            if input_target != target:
                moved = moved.with_suffix(target.suffix)
        candidate = absolute_path(relocated.parent / unquote(url.path))
        if candidate == moved:
            continue
        path = Path(os.path.relpath(moved, relocated.parent)).as_posix()
        safe = "/ " if " " in url.path else "/"
        replacement = urlunsplit(("", "", quote(path, safe=safe), url.query, url.fragment))
        text = text[:start] + replacement + text[end:]
    if relocated != source:
        code_match = re.search(r"(?:`{3,}|~{3,})\s*\{(?:python|r|julia|ojs|bash|sh)\b", text)
        if code_match:
            line, snippet = _locate(text, code_match.start())
            follow_up.append(
                Note(
                    f"Review dynamic code and working-directory assumptions in {source}",
                    category="Code Blocks to Verify",
                    path=source,
                    line=line,
                    snippet=snippet,
                )
            )
        if "{{<" in text:
            protected = fenced_code_spans(text) + inline_code_spans(text)
            flagged = next(
                (
                    shortcode
                    for shortcode in _SHORTCODE.finditer(text)
                    if shortcode[1] not in {"include", "code-include"}
                    and _SHORTCODE_FILE_ARGUMENT.search(shortcode[2])
                    and not any(start <= shortcode.start() < end for start, end in protected)
                ),
                None,
            )
            if flagged is not None:
                line, snippet = _locate(text, flagged.start())
                follow_up.append(
                    Note(
                        f"Review Quarto shortcode inputs in {source}",
                        category="Shortcodes to Check",
                        path=source,
                        line=line,
                        snippet=snippet,
                    )
                )
            matches = [
                match
                for match in re.finditer(r"\{\{<\s*(?:include|code-include)\s+([^>]+?)\s*>}}", text)
                if not any(start <= match.start() < end for start, end in protected)
            ]
            for match in reversed(matches):
                raw = match[1]
                reference = raw.strip().strip("\"'")
                target = local_path(reference, source.parent)
                if target is None:
                    continue
                inputs.add(target)
                if not target.exists():
                    line, snippet = _locate(text, match.start(1))
                    blockers.append(
                        Note(
                            f"Include target does not exist for {source}: {reference}. Check which file this include uses before and after the move.",
                            category="Include References to Resolve",
                            path=source,
                            line=line,
                            snippet=snippet,
                        )
                    )
                    continue
                moved = moved_path(target, moves)
                if absolute_path(relocated.parent / reference) == moved:
                    continue
                if raw.strip() != reference or " " in reference:
                    line, snippet = _locate(text, match.start(1))
                    blockers.append(
                        Note(
                            f"Cannot safely rewrite include in {source}: {reference}. Check which file this include uses before and after the move.",
                            category="Include References to Resolve",
                            path=source,
                            line=line,
                            snippet=snippet,
                        )
                    )
                    continue
                new_reference = Path(os.path.relpath(moved, relocated.parent)).as_posix()
                start, end = match.span(1)
                text = text[:start] + new_reference + text[end:]
        html_match = re.search(r"\b(?:srcset|data-src)\s*=", text) or re.search(
            r"""\bstyle\s*=\s*["'][^"']*\burl\(""", text
        )
        if html_match:
            line, snippet = _locate(text, html_match.start())
            follow_up.append(
                Note(
                    f"Review unsupported HTML file references in {source}",
                    category="HTML Attributes to Update Manually",
                    path=source,
                    line=line,
                    snippet=snippet,
                )
            )
        text, frontmatter_inputs, frontmatter_blockers = _rewrite_frontmatter(
            text, source, relocated, moves
        )
        inputs.update(frontmatter_inputs)
        blockers.extend(frontmatter_blockers)
    return text, tuple(sorted(inputs)), tuple(follow_up), tuple(blockers)
