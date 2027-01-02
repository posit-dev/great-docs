"""Built-in reStructuredText directives and their Quarto representation"""

from __future__ import annotations

import re

import griffe as gf

from great_docs._builtin.directives._callouts import (
    CALLOUT_DIRECTIVES,
    collect_indented_body,
    dedent_lines,
    join_content,
    render_callout,
)
from great_docs._source_refs import fenced_lines
from great_docs.hooks import on_object_resolved
from great_docs.pandoc.blocks import Div
from great_docs.pandoc.components import Attr

_CODE_DIRECTIVES = frozenset({"code", "code-block"})
# Directives whose output means the same in any docstring style
_PORTABLE_DIRECTIVES = CALLOUT_DIRECTIVES | _CODE_DIRECTIVES | {"math"}
_RST_DIRECTIVES = _PORTABLE_DIRECTIVES | {"seealso", "todo"}
_DIRECTIVE_NAME_PATTERN = "|".join(
    re.escape(name) for name in sorted(_RST_DIRECTIVES, key=len, reverse=True)
)
_DIRECTIVE_RE = re.compile(
    rf"^(?P<indent>[ \t]*)\.\.[ \t]+(?P<name>{_DIRECTIVE_NAME_PATTERN})::"
    r"(?:[ \t]+(?P<inline>.*?))?[ \t]*$"
)
# An option of a directive, such as `:linenos:` or `:label: euler`, but not a role, `:func:`x``
_OPTION_RE = re.compile(r"^[ \t]+:[\w-]+:(?:[ \t]|$)")


@on_object_resolved(priority=0)  # pyright: ignore[reportArgumentType]
def add_rst_directives(obj: gf.Object | gf.Alias) -> gf.Object | gf.Alias:
    """
    Replace RST directives in an object's docstring value with Quarto markup

    Convert every supported directive in Sphinx docstrings. For NumPy and Google
    docstrings, convert the callout, version, `math` and `code-block` directives,
    which NumPy-style docstrings written for Sphinx commonly use. `%` directives
    are the documented parser-independent form.

    Parameters
    ----------
    obj
        The resolved object.

    Returns
    -------
    :
        The object with supported RST directives replaced in its docstring value.
    """
    docstring = obj.docstring
    if docstring is None:
        return obj

    if docstring.parser == gf.Parser.sphinx:
        directives = _RST_DIRECTIVES
    elif docstring.parser in (gf.Parser.numpy, gf.Parser.google):
        directives = _PORTABLE_DIRECTIVES
    else:
        return obj

    converted = convert_rst_directives(docstring.value, directives)
    if converted != docstring.value:
        docstring.value = converted
    return obj


def convert_rst_directives(text: str, directives: frozenset[str] = _RST_DIRECTIVES) -> str:
    """
    Render recognized RST directives in docstring text as Quarto markup

    Parameters
    ----------
    text
        Docstring text containing RST directives.
    directives
        Directive names eligible for conversion.

    Returns
    -------
    :
        The text with supported directives replaced by Quarto markup.
    """
    if ".." not in text:
        return text

    lines, fenced = fenced_lines(text)
    protected = _protected_lines(lines, fenced)
    converted: list[str] = []
    index = 0

    while index < len(lines):
        line = lines[index]
        candidate = not protected[index] and line.lstrip().startswith("..")
        match = _DIRECTIVE_RE.match(line) if candidate else None
        if match is None or match.group("name") not in directives:
            converted.append(line)
            index += 1
            continue

        directive_index = index
        directive_indent = len(match.group("indent"))
        body_lines, index = collect_indented_body(lines, index + 1, directive_indent)
        inline = match.group("inline") or ""
        if not inline and not body_lines and index < len(lines):
            converted.append(lines[directive_index])
            index = directive_index + 1
            continue

        body = "\n".join(dedent_lines(_without_options(body_lines)))
        content = join_content(inline, body)
        name = match.group("name")
        if name == "math":
            replacement = f"$$\n{content.strip()}\n$$"
        elif name in _CODE_DIRECTIVES:
            # The directive line names the language; the body is the code
            code = body.strip("\n")
            replacement = f"```{inline.strip()}\n{code}\n```"
        elif name == "seealso":
            replacement = f"See Also\n--------\n{content.strip()}"
        elif name == "todo":
            replacement = str(
                Div(
                    content=content,
                    attr=Attr(
                        classes=["callout-note"],
                        attributes={"title": "Todo"},
                    ),
                )
            )
        else:
            replacement = render_callout(name, body, inline)
        # Keep a directive nested in a parameter's description inside it
        indent = match.group("indent")
        converted.extend(indent + part if part else part for part in replacement.splitlines())

    return "\n".join(converted)


def _protected_lines(lines: list[str], fenced: list[bool]) -> list[bool]:
    """
    Mark lines whose RST directives must stay as written

    Directives inside Markdown fences, doctest examples and RST literal
    blocks are examples, not markup to convert.
    """
    protected = list(fenced)
    _mark_doctest_lines(lines, protected)
    _mark_literal_lines(lines, protected)
    return protected


def _mark_doctest_lines(lines: list[str], protected: list[bool]) -> None:
    """Mark doctest prompts and the example lines that follow them"""
    index = 0
    while index < len(lines):
        if protected[index]:
            index += 1
            continue
        stripped = lines[index].lstrip()
        # A `...` line only continues an example, so alone it is prose
        if not (stripped.startswith(">>> ") or stripped == ">>>"):
            index += 1
            continue
        indent = len(lines[index]) - len(stripped)
        protected[index] = True
        index += 1
        while index < len(lines) and not protected[index]:
            current = lines[index]
            current_stripped = current.lstrip()
            if current_stripped and len(current) - len(current_stripped) >= indent:
                protected[index] = True
                index += 1
            else:
                break


def _mark_literal_lines(lines: list[str], protected: list[bool]) -> None:
    """Mark the indented body of an RST literal block introduced by `::`"""
    index = 0
    while index < len(lines):
        if protected[index]:
            index += 1
            continue
        line = lines[index]
        stripped = line.rstrip()
        if not stripped.endswith("::") or stripped.lstrip().startswith(".."):
            index += 1
            continue
        opener_indent = len(line) - len(line.lstrip())
        index += 1
        while index < len(lines) and not lines[index].strip():
            index += 1
        while index < len(lines) and not protected[index]:
            current = lines[index]
            if not current.strip():
                look = index
                while look < len(lines) and not lines[look].strip():
                    look += 1
                if look < len(lines) and (
                    len(lines[look]) - len(lines[look].lstrip()) > opener_indent
                ):
                    while index < look:
                        protected[index] = True
                        index += 1
                    continue
                break
            if len(current) - len(current.lstrip()) > opener_indent:
                protected[index] = True
                index += 1
            else:
                break


def _without_options(body_lines: list[str]) -> list[str]:
    """
    Drop the options that open a directive's body

    Parameters
    ----------
    body_lines
        The indented lines that follow the directive line.

    Returns
    -------
    :
        The lines after the options, which have no counterpart in Quarto markup.
    """
    count = 0
    while count < len(body_lines) and _OPTION_RE.match(body_lines[count]):
        option_indent = _indent_width(body_lines[count])
        count += 1
        # A long value goes on in the lines below its option, indented further
        while (
            count < len(body_lines)
            and body_lines[count].strip()
            and _indent_width(body_lines[count]) > option_indent
        ):
            count += 1
    return body_lines[count:]


def _indent_width(line: str) -> int:
    """
    Count the whitespace that opens a line

    Parameters
    ----------
    line
        A line of a directive's body.

    Returns
    -------
    :
        The number of leading space and tab characters.
    """
    return len(line) - len(line.lstrip())
