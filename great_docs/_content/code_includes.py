"""
Files included in pages with Quarto's `include` shortcode

In prose, an include of a code file or one that sets `lang` or `lines` becomes a fenced
code block. Quarto handles includes within existing code fences and ordinary Markdown
includes. Their paths are rewritten when the page moves to the build directory.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from .._source_refs import fenced_code_spans

if TYPE_CHECKING:
    from collections.abc import Callable

    from .._project.layout import Layout

__all__ = ["expand", "project_file", "rewrite_paths"]

# `{{{< include ... >}}}` is Quarto's escape for showing a shortcode literally
_INCLUDE = re.compile(r"(?<!\{)\{\{<\s*include\s+(.*?)\s*>\}\}(?!\})")
_KEYWORD = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
# Quarto expands an include only when the shortcode is alone on its line, even in a code
# block. `{{</* include */>}}` fails the match because `/*` follows `{{<`.
_BLOCK_INCLUDE = re.compile(
    r"""^(?P<head>[ \t]*\{\{<\s+include\s+)"""
    r"""(?P<path>"[^"\n]*"|'[^'\n]*'|[^\s"']\S*)"""
    r"""(?P<tail>[^\n]*\s>\}\}[ \t]*)$""",
    re.MULTILINE,
)

_CONTENT_SUFFIXES = {".qmd", ".md"}

_LANGUAGES: dict[str, str] = {
    ".py": "python",
    ".r": "r",
    ".js": "javascript",
    ".ts": "typescript",
    ".jsx": "jsx",
    ".tsx": "tsx",
    ".rb": "ruby",
    ".rs": "rust",
    ".go": "go",
    ".java": "java",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".c": "c",
    ".h": "c",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".css": "css",
    ".scss": "scss",
    ".html": "html",
    ".sql": "sql",
    ".sh": "bash",
    ".bash": "bash",
    ".zsh": "bash",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    ".toml": "toml",
    ".xml": "xml",
    ".lua": "lua",
    ".swift": "swift",
    ".kt": "kotlin",
    ".scala": "scala",
    ".jl": "julia",
    ".m": "matlab",
    ".pl": "perl",
    ".php": "php",
}


def expand(
    content: str,
    page_dir: Path,
    layout: Layout,
    *,
    report_missing: Callable[[str], None] | None = None,
) -> str:
    """
    Replace code-file includes in prose with fenced code blocks

    An include is expanded when it names a file other than `.qmd` or `.md`, or when it sets
    `lang` or `lines`. `lang="text"` overrides the language taken from the file's suffix.
    `lines="5-10"` selects a 1-based, inclusive range; `lines="5"` selects one line. The
    fence is longer than any run of backticks in the included text.

    Parameters
    ----------
    content
        The page source.
    page_dir
        The directory of the page's source file.
    layout
        The project layout. A path beginning with `/` is relative to the directory
        containing the configuration. A relative path is looked up from `page_dir`, then
        from the documentation source directory, then from the package root.
    report_missing
        Receives the path of a missing project-root code include.

    Returns
    -------
    :
        The page with code includes replaced by fenced blocks. An include whose file is
        missing or unreadable, or whose `lines` value is malformed, becomes an HTML comment
        that states the error.
    """

    def _replace(m: re.Match[str]) -> str:
        file_path_str, lang, lines_spec = _parse_args(m.group(1))

        if not file_path_str:
            return m.group(0)

        ext = Path(file_path_str).suffix.lower()
        is_content_file = ext in _CONTENT_SUFFIXES

        if is_content_file and not lang and not lines_spec:
            return m.group(0)

        resolved = _resolve(file_path_str, page_dir, layout)
        if resolved is None:
            if file_path_str.startswith("/") and report_missing is not None:
                report_missing(file_path_str)
            return f"<!-- include error: file not found: {file_path_str} -->"

        try:
            file_content = resolved.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            return f"<!-- include error: {e} -->"

        if lines_spec:
            selected = _select_lines(file_content, lines_spec)
            if selected is None:
                return (
                    f'<!-- include error: lines="{lines_spec}" is not N or N-M: {file_path_str} -->'
                )
            file_content = selected

        if not lang:
            lang = _LANGUAGES.get(resolved.suffix.lower(), "")

        longest_run = 0
        current_run = 0
        for ch in file_content:
            if ch == "`":
                current_run += 1
                longest_run = max(longest_run, current_run)
            else:
                current_run = 0
        fence = "`" * max(3, longest_run + 1)
        return f"{fence}{lang}\n{file_content.rstrip()}\n{fence}"

    parts: list[str] = []
    offset = 0
    for start, end in fenced_code_spans(content):
        parts.append(_INCLUDE.sub(_replace, content[offset:start]))
        parts.append(content[start:end])
        offset = end
    parts.append(_INCLUDE.sub(_replace, content[offset:]))
    return "".join(parts)


def project_file(path: str, layout: Layout) -> Path | None:
    """
    Find the source of an include that begins with `/`

    Resolve the include from the configuration directory. A path such as
    `/../examples/demo.py` can reach a file beside the documentation directory.
    Return `None` if the file is absent.
    """
    target = (layout.source_dir / path.lstrip("/")).resolve()
    return target if target.is_file() else None


def rewrite_paths(content: str, rewrite: Callable[[str], str]) -> str:
    """
    Replace the path of each include that Quarto expands

    Quarto expands an include whose shortcode is alone on its line, inside or outside a
    code block. An include within a line of text, or escaped as `{{</* include */>}}`, is
    shown as written and keeps its path.

    Parameters
    ----------
    content
        The page source.
    rewrite
        A callable that receives the path an include names, without quotes, and returns
        the path to write in its place.

    Returns
    -------
    :
        The page with each include's path replaced. A replacement keeps the original's
        quotes, and gains double quotes when it contains whitespace.
    """

    def _replace(m: re.Match[str]) -> str:
        written = m.group("path")
        quote = written[0] if written[0] in "\"'" else ""
        path = written[1:-1] if quote else written
        replacement = rewrite(path)
        if replacement == path:
            return m.group(0)
        if not quote and any(ch.isspace() for ch in replacement):
            quote = '"'
        return f"{m.group('head')}{quote}{replacement}{quote}{m.group('tail')}"

    return _BLOCK_INCLUDE.sub(_replace, content)


def _parse_args(raw: str) -> tuple[str, str, str]:
    """
    Split the arguments of an `include` shortcode

    Parameters
    ----------
    raw
        The text between `include` and `>}}`.

    Returns
    -------
    :
        The file path without surrounding quotes, the `lang` value and the `lines` value.
        Missing arguments are returned as empty strings.
    """
    lang = ""
    lines = ""
    for kw_match in _KEYWORD.finditer(raw):
        key, value = kw_match.group(1), kw_match.group(2)
        if key == "lang":
            lang = value
        elif key == "lines":
            lines = value

    file_path = _KEYWORD.sub("", raw).strip()
    if file_path and file_path[0] in ('"', "'") and file_path[-1] == file_path[0]:
        file_path = file_path[1:-1]

    return file_path, lang, lines


def _resolve(file_path_str: str, page_dir: Path, layout: Layout) -> Path | None:
    """
    Find an included file

    Parameters
    ----------
    file_path_str
        The path the include names.
    page_dir
        The directory of the including page.
    layout
        The project layout, for the documentation source directory and the package root.

    Returns
    -------
    :
        The first existing file, or `None` if the file is absent. Relative paths are
        searched from the page directory, documentation source directory and package root.
    """
    if file_path_str.startswith("/"):
        return project_file(file_path_str, layout)
    candidates = [
        page_dir / file_path_str,
        layout.source_dir / file_path_str,
        layout.package_root / file_path_str,
    ]
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved.is_file():
            return resolved
    return None


def _select_lines(content: str, lines_spec: str) -> str | None:
    """
    Select a range of lines

    Parameters
    ----------
    content
        The included text.
    lines_spec
        `"start-end"`, 1-based and inclusive, or `"N"` for one line. The range is clipped to
        the lines that exist.

    Returns
    -------
    :
        The selected lines with their line endings, or `None` when `lines_spec` is neither
        an integer nor a pair of integers joined by `-`.
    """
    all_lines = content.splitlines(keepends=True)

    try:
        if "-" in lines_spec:
            first, last = lines_spec.split("-", 1)
            start = int(first) - 1
            end = int(last)
        else:
            start = int(lines_spec) - 1
            end = start + 1
    except ValueError:
        return None

    start = max(0, start)
    end = min(len(all_lines), end)
    return "".join(all_lines[start:end])
