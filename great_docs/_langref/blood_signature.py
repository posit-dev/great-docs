"""
The layout of Blood declarations on reference pages

`blood map` gives each declaration on one line, such as
`pub fn read(src: [u8], move name: str) -> Read fails { Error }`. Pages show it without its
visibility, and break a function's parameters and clauses across lines as the
`callable_signatures.wrap` setting asks. A struct or enum shows its fields or variants.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .model import Item

__all__ = ["FunctionSignature", "declaration", "layout", "parse_function", "strip_visibility"]

_WIDTH = 78
"""The longest line a signature keeps whole"""

_INDENT = " " * 4

_OPENERS = {"(": ")", "[": "]", "{": "}", "<": ">"}

# The clauses that may follow a function's return type, each beginning a new line when the
# closing line is too long.
_CLAUSE_RE = re.compile(r"\s+(?=\b(?:needs|fails|requires|ensures|where)\b)")

_VISIBILITY_RE = re.compile(r"^\s*(?:pub|priv)\s+")


@dataclass(frozen=True)
class FunctionSignature:
    """A function declaration split at its parameter list"""

    head: str
    """Everything before the opening parenthesis, such as `fn Layer.get`"""

    params: tuple[str, ...]
    """The parameters as written, such as `move name: str`"""

    tail: str
    """Everything after the closing parenthesis, such as `-> Read fails { Error }`"""

    def one_line(self) -> str:
        """The declaration on a single line"""
        tail = f" {self.tail}" if self.tail else ""
        return f"{self.head}({', '.join(self.params)}){tail}"


def strip_visibility(signature: str) -> str:
    """
    Remove the `pub` or `priv` that begins a declaration

    Parameters
    ----------
    signature
        A declaration as `blood map` gives it.

    Returns
    -------
    :
        The declaration without its visibility and surrounding whitespace.
    """
    return _VISIBILITY_RE.sub("", signature).strip()


def parse_function(signature: str) -> FunctionSignature | None:
    """
    Split a function declaration at its parameter list

    Parameters
    ----------
    signature
        A declaration such as `fn Layer.add_column(mut l: Layer, move name: str) fails { Error }`.

    Returns
    -------
    :
        The declaration's head, parameters and tail, or `None` when it has no balanced
        parameter list.
    """
    start = signature.find("(")
    if start < 0:
        return None
    end = _closing(signature, start)
    if end is None:
        return None
    inside = signature[start + 1 : end]
    params = tuple(part.strip() for part in _split_top_level(inside) if part.strip())
    return FunctionSignature(
        head=signature[:start].rstrip(),
        params=params,
        tail=signature[end + 1 :].strip(),
    )


def layout(signature: str, wrap: str = "per_parameter") -> str:
    """
    Break a declaration across lines for a reference page

    Parameters
    ----------
    signature
        The declaration without its visibility, on one line.
    wrap
        `per_parameter` puts each parameter of a function with at least two on its own line;
        `width` breaks a function's parameters only when the declaration is longer than 78
        characters.

    Returns
    -------
    :
        The declaration. A closing line that is still too long has each `needs`, `fails`,
        `requires`, `ensures` or `where` clause on a line of its own. Declarations other than
        functions are unchanged.
    """
    function = parse_function(signature) if signature.startswith("fn ") else None
    if function is None:
        return signature
    one_line = function.one_line()
    params = function.params
    breaks = len(params) >= 2 if wrap == "per_parameter" else len(one_line) > _WIDTH
    if not breaks or not params:
        return _break_clauses(one_line)
    body = f",\n{_INDENT}".join(params)
    closing = f") {function.tail}" if function.tail else ")"
    return f"{function.head}(\n{_INDENT}{body}\n{_break_clauses(closing)}"


def declaration(item: Item, wrap: str = "per_parameter") -> str:
    """
    Write the declaration a reference page shows for an item

    Parameters
    ----------
    item
        The item.
    wrap
        How to break a function's parameters, as for `layout()`.

    Returns
    -------
    :
        A function's laid-out signature, or a struct or enum with its fields or variants in
        braces, one to a line. Other items show their signature.
    """
    if item.kind in ("function", "method"):
        return layout(item.signature, wrap)
    if item.kind not in ("struct", "enum") or not item.members:
        return item.signature
    lines: list[str] = []
    for member in item.members:
        if not member.type:
            lines.append(member.name)
        elif item.kind == "struct":
            lines.append(f"{member.name}: {member.type}")
        else:
            # A variant's payload is a tuple, as in `Point(Coord)`, or a record in braces.
            space = " " if member.type.startswith("{") else ""
            lines.append(f"{member.name}{space}{member.type}")
    body = "".join(f"\n{_INDENT}{line}" for line in lines)
    return f"{item.signature} {{{body}\n}}"


def _break_clauses(line: str) -> str:
    """
    Put each clause of a long closing line on its own indented line

    Parameters
    ----------
    line
        The last line of a declaration, such as `) -> Read fails { Error }`.

    Returns
    -------
    :
        The line as it is when it fits, and broken before each clause otherwise.
    """
    if len(line) <= _WIDTH:
        return line
    return _CLAUSE_RE.sub(f"\n{_INDENT}", line)


def _closing(text: str, start: int) -> int | None:
    """
    Find the bracket that closes the one at `start`

    Parameters
    ----------
    text
        The declaration.
    start
        The index of an opening bracket.

    Returns
    -------
    :
        The index of the matching closing bracket, or `None` when it is unbalanced. A `>`
        that ends `->` closes nothing.
    """
    stack: list[str] = []
    for index in range(start, len(text)):
        char = text[index]
        if char in _OPENERS:
            stack.append(_OPENERS[char])
        elif char == ">" and text[index - 1] == "-":
            continue
        elif stack and char == stack[-1]:
            _ = stack.pop()
            if not stack:
                return index
    return None


def _split_top_level(text: str) -> list[str]:
    """
    Split a parameter list at the commas outside brackets

    Parameters
    ----------
    text
        The text between a function's parentheses.

    Returns
    -------
    :
        The parameters, as written. Commas in types such as `(str, str)`, `Vec<(u8, u8)>` or
        `needs { A, B }` stay with their parameter.
    """
    parts: list[str] = []
    stack: list[str] = []
    current = 0
    for index, char in enumerate(text):
        if char in _OPENERS:
            stack.append(_OPENERS[char])
        elif char == ">" and index > 0 and text[index - 1] == "-":
            continue
        elif stack and char == stack[-1]:
            _ = stack.pop()
        elif char == "," and not stack:
            parts.append(text[current:index])
            current = index + 1
    parts.append(text[current:])
    return parts
