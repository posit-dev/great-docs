from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from functools import lru_cache, singledispatch
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING, Literal, cast

import griffe as gf

from great_docs._subprocess import TEXT_MODE_KWARGS
from great_docs.pandoc.components import Attr
from great_docs.pandoc.inlines import Code, InterLink, Span

if TYPE_CHECKING:
    from typing import Any

    from . import content
    from .typing import DisplayNameFormat

HAS_RUFF = bool(shutil.which("ruff"))

# Pickout quoted strings from a string of code
STR_RE = re.compile(
    r"(?P<str>"  # group
    # Within quotes, match any character that has been backslashed
    # or that is not a double quote or backslash
    r'"(?:\\.|[^"\\])*"'  # double-quoted
    r"|"  # or
    r"'(?:\\.|[^'\\])*'"  # single-quoted
    ")",
    flags=re.UNICODE,
)
INT_RE = re.compile(r"^(?P<int>[+-]?\d+)$")
FLOAT_RE = re.compile(r"^(?P<float>[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?)$")
BOOL_RE = re.compile(r"^(?P<bool>True|False)$")
# Characters in code that Pandoc would read as Markdown, HTML or smart punctuation.
# Escaping the first mark of `--` or `...` is enough to break it.
_CODE_SYNTAX_RE = re.compile(r"[\\`*_$\[\]<>&^~@]|-(?=-)|\.(?=\.\.)")
# Quotes can change without escaping only if the content has no quotes or backslashes.
_SINGLE_QUOTED_RE = re.compile(r"(?P<prefix>[bBrRuUfF]{0,2})'(?P<content>[^'\"\\]*)'")
TYPE_RE_LOOKUP = {
    # The second element of the tuple are the respective pygments highlight classes
    "str": (STR_RE, "st"),
    "int": (INT_RE, "dv"),
    "float": (FLOAT_RE, "fl"),
    "bool": (BOOL_RE, "va"),
}

# Pickout qualified path names at the beginning of every line
_qualname = r"[a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)*"
QUALNAME_RE = re.compile(
    rf"^((?:{_qualname},\s*)+{_qualname})|" rf"^({_qualname})(?!,)",
    flags=re.MULTILINE,
)

_DOTTED_NAME_RE = re.compile(rf"^{_qualname}$")

SEE_ALSO_MULTILINEITEM_RE = re.compile(r"\n +")

# quotes in inline <code> are converted to curly quotes.
# This translation table maps the quotes to html escape sequences
QUOTES_TRANSLATION = str.maketrans({'"': "&quot;", "'": "&apos;"})

# Characters that can appear that the start of a markedup string
MARKDOWN_START_CHARS = {"_", "*"}


def escape_quotes(s: str) -> str:
    """
    Replace double & single quotes with html escape sequences

    Parameters
    ----------
    s
        Text to escape.

    Returns
    -------
    :
        The text with each quote replaced by its HTML entity.
    """
    return s.translate(QUOTES_TRANSLATION)


def escape_indents(s: str) -> str:
    """
    Convert indent spaces & newlines to &nbsp; and <br>

    The goal of this function is to convert a few spaces as is required
    to preserve the formatting.

    Parameters
    ----------
    s
        Text to convert.

    Returns
    -------
    :
        The text with each run of four spaces as four `&nbsp;` entities and each
        newline as `<br>`, a raw HTML inline for Quarto 2 as in `code_html`.
    """
    br = "`<br>`{=html}" if _is_q2() else "<br>"
    return s.replace(" " * 4, "&nbsp;" * 4).replace("\n", br)


def markdown_escape(s: str) -> str:
    """
    Escape a string that may be interpreted as markdown

    This function is deliberately not robust to all possibilities. It
    will improve as needed. Quarto 2 reports an unclosed emphasis as an
    error and reads the `[T]` of `Alias[T]` as a span, so for it every `_`,
    `*`, `$`, bracket and brace is escaped (experimental).

    Parameters
    ----------
    s
        Text to escape.

    Returns
    -------
    :
        The text with a backslash before a leading `_` or `*`, or with the
        Markdown syntax escaped by `escape_code_text` for Quarto 2.
    """
    if _is_q2():
        return escape_code_text(s)
    if s and s[0] in MARKDOWN_START_CHARS:
        s = rf"\{s}"
    return s


def escape_code_text(s: str) -> str:
    """
    Escape the Markdown syntax in code written as Markdown text, for Quarto 2 (experimental)

    Applies to code such as a parameter's default, `_DEFAULT_DEPTH` or `"$HOME"`, or its
    annotation, `list[str]`, which a page shows as text inside spans. Quarto 2 reports an
    unclosed emphasis or math as an error, and reads `[str]` inside a span as another span,
    while Pandoc mostly reads them as text. Escape every `_`, `*`, `$`, bracket and brace for
    Quarto 2, and return the code unchanged for Quarto 1, where `pretty_code` escapes it.
    """
    if not _is_q2():
        return s
    return re.sub(r"([_*$\[\]{}])", r"\\\1", s)


def code_html(content: str) -> str:
    """
    Wrap Markdown text, such as a parameter's spans, in a `<code>` element

    Quarto 2 warns about each HTML tag in Markdown text (experimental), so for it the tags
    are written as raw HTML inlines, which Pandoc reads as the same raw HTML.

    Parameters
    ----------
    content
        The Markdown text inside the element.

    Returns
    -------
    :
        The text between `<code>` and `</code>` tags.
    """
    if not _is_q2():
        return Code(content).html
    return f"`<code>`{{=html}}{content}`</code>`{{=html}}"


def type_link(text: str, path: str) -> str:
    """
    Write a name in a type annotation as a reference for the interlinks filter

    The filter links the name to the object's documentation, on this site or in a linked
    project. A name it cannot resolve, such as a builtin with no inventory, stays as its
    text, without the warning an unresolved reference in prose gets.

    Parameters
    ----------
    text
        The name as Markdown text.
    path
        The object's full path, such as `pandas.DataFrame`.

    Returns
    -------
    :
        The name as a Markdown link with the `gd-type-link` class, or the text alone when
        the path is not a dotted name, as for a type parameter's `pkg.Alias[T]`.
    """
    if not _DOTTED_NAME_RE.match(path):
        return text
    return str(InterLink(text, path, attr=Attr(classes=["gd-type-link"])))


_CODE_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
# A list item or a definition, whose indented lines continue it
_LIST_ITEM_RE = re.compile(r"^ {0,3}(?:[-*+:]|\d+[.)])(?:[ \t]|$)")


def _code_blocks(lines: list[str]) -> list[tuple[int, int, bool]]:
    """
    Find the code blocks of docstring Markdown, as the start and end of their lines

    A run of lines indented by four or more spaces is a code block when it follows a blank
    line and does not continue a list item or a definition. Each block is returned with
    whether it is indented; an indented block ends at its last non-blank line, and a fenced
    block includes its fences.
    """
    blocks: list[tuple[int, int, bool]] = []
    fence: str | None = None
    start = 0
    in_list = False
    i = 0
    while i < len(lines):
        line = lines[i]
        if fence is not None:
            if line.strip().startswith(fence) and not line.strip().lstrip(fence[0]):
                fence = None
                blocks.append((start, i + 1, False))
            i += 1
            continue
        opening = _CODE_FENCE_RE.match(line)
        if opening is not None:
            fence = opening.group(1)
            start = i
            i += 1
            continue
        indented = line.startswith(("    ", "\t"))
        after_blank = i == 0 or not lines[i - 1].strip()
        if indented and line.strip() and after_blank and not in_list:
            end = i
            while end < len(lines) and (
                not lines[end].strip() or lines[end].startswith(("    ", "\t"))
            ):
                end += 1
            while not lines[end - 1].strip():
                end -= 1
            blocks.append((i, end, True))
            i = end
            continue
        if _LIST_ITEM_RE.match(line):
            in_list = True
        elif line.strip() and not line[0].isspace() and after_blank:
            in_list = False
        i += 1
    # A fence that never closes runs to the end of the text
    if fence is not None:
        blocks.append((start, len(lines), False))
    return blocks


def fence_indented_code(s: str) -> str:
    """
    Rewrite the indented code blocks of docstring Markdown as fenced code blocks

    Quarto 2 reads no indented code blocks, and reports an error for the Markdown inside one,
    such as the formula under an RST `.. math::` directive (experimental). Pandoc reads both
    forms as the same code block, so for Quarto 1 the text is returned unchanged. A run of
    lines indented by four or more spaces is a code block when it follows a blank line and
    does not continue a list item or a definition.
    """
    if not _is_q2():
        return s
    lines = s.split("\n")
    output: list[str] = []
    pos = 0
    for start, end, indented in _code_blocks(lines):
        if not indented:
            continue
        output.extend(lines[pos:start])
        block = [row[1:] if row.startswith("\t") else row[4:] for row in lines[start:end]]
        longest = max((len(run) for run in re.findall(r"`+", "\n".join(block))), default=0)
        marker = "`" * max(3, longest + 1)
        output.extend([marker, *block, marker])
        pos = end
    output.extend(lines[pos:])
    return "\n".join(output)


# The tag-like text that `escape_placeholders` escapes, and the text it copies unchanged:
# backslash escapes, code spans, math, comments and shortcodes
_PLACEHOLDER_RE = re.compile(
    r"(?P<keep>\\[\s\S]"
    r"|(?<!`)(?P<ticks>`+)(?!`)[\s\S]*?(?<!`)(?P=ticks)(?!`)"
    r"|\$\$[\s\S]+?\$\$"
    r"|\$(?=[^\s$])[^$\n]*?(?<=[^\s$\\])\$(?!\d)"
    r"|<!--[\s\S]*?-->"
    r"|\{\{<[\s\S]*?>\}\})"
    r"|<(?P<name>/?[A-Za-z][A-Za-z0-9_]*)>"
)
# The elements a browser renders, so that a tag naming one is HTML the docstring means
_HTML_ELEMENTS = frozenset(
    "a abbr acronym address applet area article aside audio b base basefont bdi bdo big "
    "blink blockquote body br button canvas caption center cite code col colgroup data "
    "datalist dd del details dfn dialog dir div dl dt em embed fieldset figcaption figure "
    "font footer form frame frameset h1 h2 h3 h4 h5 h6 head header hgroup hr html i iframe "
    "img input ins kbd label legend li link main map mark marquee math menu menuitem meta "
    "meter nav nobr noframes noscript object ol optgroup option output p param picture pre "
    "progress q rp rt ruby s samp script search section select slot small source span "
    "strike strong style sub summary sup svg table tbody td template textarea tfoot th "
    "thead time title tr track tt u ul var video wbr".split()
)


def escape_placeholders(s: str) -> str:
    """
    Escape the placeholders in docstring Markdown that read as HTML tags

    A docstring may write a placeholder as `az://<container>/<path>` or a type as
    `List<i64>`. Markdown reads `<container>` as an HTML tag, and the browser shows nothing
    for an element it doesn't know. The `<` of a tag without attributes is escaped when its
    name is no HTML element and, having no hyphen, no custom element either. Fenced and
    indented code, code spans, math, comments and shortcodes are unchanged. Applies to
    Quarto 1 and Quarto 2.

    Parameters
    ----------
    s
        Docstring Markdown.

    Returns
    -------
    :
        The Markdown with a backslash before each placeholder's `<`.
    """
    if "<" not in s:
        return s

    def escape(match: re.Match[str]) -> str:
        name = match.group("name")
        if name is None or name.lstrip("/").lower() in _HTML_ELEMENTS:
            return match.group(0)
        return "\\" + match.group(0)

    lines = s.split("\n")
    output: list[str] = []
    pos = 0
    for start, end, _ in [*_code_blocks(lines), (len(lines), len(lines), False)]:
        if start > pos:
            output.append(_PLACEHOLDER_RE.sub(escape, "\n".join(lines[pos:start])))
        if end > start:
            output.append("\n".join(lines[start:end]))
        pos = end
    return "\n".join(output)


def docstring_markdown(s: str) -> str:
    """
    Prepare docstring Markdown for the page

    Fence indented code for Quarto 2 (experimental), escape placeholders that read as HTML
    tags, as `escape_placeholders` does, then escape what Quarto 2 rejects or reads
    differently from Pandoc, as `escape_prose` does.
    """
    return escape_prose(escape_placeholders(fence_indented_code(s)))


# Text that `escape_prose` copies unchanged: backslash escapes, shortcodes, code spans,
# math, HTML tags and comments, autolinks, link destinations, attribute blocks after a
# span, link or code span, and attribute blocks that end a line, as on a heading
_PROSE_KEEP_RE = re.compile(
    r"\\[!-/:-@\[-`{-~]"
    r"|\{\{<[\s\S]*?>\}\}"
    r"|(?<!`)(?P<ticks>`+)(?!`)[\s\S]*?(?<!`)(?P=ticks)(?!`)"
    r"|\$\$[\s\S]+?\$\$"
    r"|\$(?=[^\s$])[^$\n]*?(?<=[^\s$\\])\$(?!\d)"
    r"|<!--[\s\S]*?-->"
    r"|<(?:https?|ftp|mailto):[^\s<>]+>"
    r"|</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>"
    r"|(?<=\])\([^\s()]*(?:\([^\s()]*\)[^\s()]*)*(?:\s+\"[^\"]*\")?\)"
    r"|(?<=[\]\)`])\{[^{}\n]*\}"
    r"|\{[#.][\w-][^{}\n]*\}(?=[ \t]*(?:\n|$))"
)
# A line that starts a block of its own: a list item, a definition, a heading or a div fence
_BLOCK_START_RE = re.compile(r"^[ \t]*(?:(?:[-*+:]|\d+[.)])(?:[ \t]|$)|#{1,6}[ \t]|:::)")
_DIV_FENCE_RE = re.compile(r"^[ \t]*:::")
_PUNCTUATION = frozenset("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
# Punctuation that Quarto 2 lets an apostrophe follow, as in `b.'s` and `` `x`'s ``
_APOSTROPHE_AFTER = frozenset('!"-.?`')


def escape_prose(s: str) -> str:
    """
    Escape the docstring Markdown that Quarto 2 rejects or reads differently (experimental)

    Quarto 2 reports an error for an unclosed emphasis such as `*args`, an unpaired double
    quote, a single quote it reads as opening a quotation, as in `(b)'s`, a lone `$` or a
    brace outside attribute syntax, and reads a bracketed `[x]` with
    no link as a span, dropping its brackets. Pandoc reads all of these as text. Escape them,
    and an unmatched backtick, in each paragraph, list item and heading outside fenced code,
    code spans, math, HTML tags, shortcodes and attribute blocks. For Quarto 1 the text is
    returned unchanged.
    """
    if not _is_q2():
        return s
    output: list[str] = []
    block: list[str] = []
    fence: str | None = None

    def flush() -> None:
        if block:
            output.append(_escape_prose_block("\n".join(block)))
            block.clear()

    for line in s.split("\n"):
        if fence is not None:
            if line.strip().startswith(fence) and not line.strip().lstrip(fence[0]):
                fence = None
            output.append(line)
            continue
        opening = _CODE_FENCE_RE.match(line)
        if opening is not None or _DIV_FENCE_RE.match(line) or not line.strip():
            flush()
            fence = opening.group(1) if opening is not None else None
            output.append(line)
            continue
        if _BLOCK_START_RE.match(line):
            flush()
        block.append(line)
    flush()
    return "\n".join(output)


def _escape_prose_block(text: str) -> str:
    """Escape the Markdown that Quarto 2 rejects in one paragraph, list item or heading"""
    kept = [False] * len(text)
    for match in _PROSE_KEEP_RE.finditer(text):
        kept[match.start() : match.end()] = [True] * (match.end() - match.start())
    free = [i for i in range(len(text)) if not kept[i]]
    escape: set[int] = set()

    # Brackets that are not a link, image, span, footnote or citation
    stack: list[int] = []
    for i in free:
        if text[i] == "[":
            stack.append(i)
        elif text[i] == "]":
            if not stack:
                escape.add(i)
                continue
            start = stack.pop()
            after = text[i + 1 : i + 2]
            before = text[start - 1 : start] if start else ""
            first = text[start + 1 : start + 2]
            if not (after in ("(", "{", "[") or before == "!" or first in ("^", "@")):
                escape.update((start, i))
    escape.update(stack)

    # Braces and dollar signs outside attribute blocks and math, and unmatched backticks
    escape.update(i for i in free if text[i] in "{}$`")

    # Double quotes, all of them when any cannot open or close a quotation
    quotes: list[int] = [i for i in free if text[i] == '"']
    is_open = unpaired = False
    for i in quotes:
        before = text[i - 1] if i else " "
        after = text[i + 1] if i + 1 < len(text) else " "
        if not is_open and not after.isspace() and (before.isspace() or before in _PUNCTUATION):
            is_open = True
        elif is_open and not before.isspace():
            is_open = False
        else:
            unpaired = True
            break
    if unpaired or is_open:
        escape.update(quotes)

    # Single quotes after other punctuation, as in `(b)'s`, all of them when any cannot
    # open or close a quotation. One after a letter is an apostrophe that may close one.
    quotes = []
    is_open = unpaired = False
    for i in free:
        if text[i] != "'":
            continue
        before = text[i - 1] if i else " "
        after = text[i + 1] if i + 1 < len(text) else " "
        if before.isalnum() or before in _APOSTROPHE_AFTER:
            if is_open and (after.isspace() or after in _PUNCTUATION):
                is_open = False
            continue
        quotes.append(i)
        if not is_open and not after.isspace():
            is_open = True
        elif is_open and not before.isspace():
            is_open = False
        else:
            unpaired = True
    if unpaired or is_open:
        escape.update(quotes)

    # Emphasis delimiters that open but are never closed
    escape.update(_unclosed_emphasis(text, free))

    return "".join(f"\\{char}" if i in escape else char for i, char in enumerate(text))


def _unclosed_emphasis(text: str, free: list[int]) -> set[int]:
    """Return the positions of `*` and `_` runs that can open emphasis but are never closed"""
    runs: list[tuple[int, int]] = []
    for i in free:
        if text[i] in "*_" and runs and runs[-1][1] == i and text[runs[-1][0]] == text[i]:
            runs[-1] = (runs[-1][0], i + 1)
        elif text[i] in "*_":
            runs.append((i, i + 1))

    openers: list[tuple[int, int]] = []
    for start, end in runs:
        char = text[start]
        before = text[start - 1] if start else " "
        after = text[end] if end < len(text) else " "
        left = not after.isspace() and (
            after not in _PUNCTUATION or before.isspace() or before in _PUNCTUATION
        )
        right = not before.isspace() and (
            before not in _PUNCTUATION or after.isspace() or after in _PUNCTUATION
        )
        if char == "_":
            left, right = left and not before.isalnum(), right and not after.isalnum()
        same = [k for k, (opener, _) in enumerate(openers) if text[opener] == char]
        if right and same:
            del openers[same[-1] :]
        elif left:
            openers.append((start, end))
    return {i for start, end in openers for i in range(start, end)}


def _is_q2() -> bool:
    from .._build import quarto

    return quarto.is_q2()


def _escape_doubled_braces(s: str) -> str:
    """
    Write runs of braces as character references, for Quarto 2 (experimental)

    Quarto 2 rejects `{{` and `}}` in Markdown.
    """
    if not _is_q2():
        return s
    s = re.sub(r"\{\{+", lambda m: "&#123;" * len(m.group()), s)
    return re.sub(r"\}\}+", lambda m: "&#125;" * len(m.group()), s)


def _highlight_func(m: re.Match[str], escape: bool) -> str:
    """
    Wrap the matched group in a `Span` for a string

    Helper function for highlight_repr_value

    Parameters
    ----------
    m
        A match of one of the value patterns, whose named group gives the value type.
    escape
        Whether to escape the Markdown syntax in the value.

    Returns
    -------
    :
        The matched value as a Markdown span with the Pygments class for its type.
    """
    matched_type = cast("str", m.lastgroup)
    klass = TYPE_RE_LOOKUP[matched_type][1]
    value = m.group(matched_type)
    return str(Span(_escape_syntax(value) if escape else value, Attr(classes=[klass])))


def _escape_syntax(code: str) -> str:
    """
    Escape the characters in code that Pandoc would read as markup
    """
    return _CODE_SYNTAX_RE.sub(r"\\\g<0>", code)


@lru_cache(2048)
def highlight_repr_value(value: str, escape: Literal["strings", "all"] | None = None) -> str:
    """
    Highlight a repr value

    Highlighting is done by creating a markdown span with a class
    that matches that used by pygments. This function only highlights
    values of type int, float and str, anything else is unmodified.

    Parameters
    ----------
    value
        A repr string value.
    escape
        What to escape, so that Pandoc shows a value such as `"\\n"` or `"<br>"` as written:
        only the strings in a value that has Markdown links around them, or all of a value
        that is only code. Leave it out for a value that is already escaped.

    Returns
    -------
    :
        Highlighted value. e.g.:
        - `"4"` becomes `'[4]{.dv}'`
        - `"3.14"` becomes `'[3.14]{.fl}'`
        - `'"some"'` becomes `"['some']{.st}"`
    """
    matches: list[re.Match[str]] = []
    for pattern, _ in TYPE_RE_LOOKUP.values():
        if matches := list(pattern.finditer(value)):
            break

    pieces: list[str] = []
    end = 0
    for m in matches:
        pieces += [value[end : m.start()], _highlight_func(m, escape is not None)]
        end = m.end()
    pieces.append(value[end:])
    if escape == "all":
        # The even pieces are the code between the highlighted values
        pieces[::2] = map(_escape_syntax, pieces[::2])
    return "".join(pieces)


def format_see_also(s: str) -> str:
    """
    Convert qualified names in see-also section content into interlinks

    Parameters
    ----------
    s
        The section content.

    Returns
    -------
    :
        The dedented content with the qualified names that start each line as
        interlinks and continuation lines joined to their item.
    """

    def replace_func(m: re.Match[str]) -> str:
        """
        Convert a comma-separated list of qualified names into interlinks

        Parameters
        ----------
        m
            A match of the qualified names at the start of a line.

        Returns
        -------
        :
            The interlinks, separated by commas.
        """
        # There should only one string in the groups
        txt = [g for g in m.groups() if g][0]
        res = ", ".join([str(InterLink(target=f"~{s.strip()}")) for s in txt.split(",")])
        return res

    content = QUALNAME_RE.sub(replace_func, dedent(s))
    return SEE_ALSO_MULTILINEITEM_RE.sub(" ", content)


def format_name(doc: content.Doc, format: DisplayNameFormat = "relative") -> str:
    """
    Build a name to use for the object

    Parameters
    ----------
    doc
        The documented object.
    format
        The format to use for the object's name.

    Returns
    -------
    :
        The name in that format.

    Raises
    ------
    ValueError
        If `format` is not a known name format.
    """
    obj = doc.obj
    if format == "doc":
        res = doc.name
    elif format in ("name", "short"):
        res = obj.name
    elif format == "relative":
        res = ".".join(obj.path.split(".")[1:])
    elif format == "full":
        res = obj.path
    elif format == "canonical":
        res = obj.canonical_path
    else:
        raise ValueError(f"Unknown format {format!r} for an object name.")
    return res


@singledispatch
def repr_obj(obj: Any) -> str:
    """
    Represent an object as code

    Parameters
    ----------
    obj
        The object.

    Returns
    -------
    :
        The code for the object; `repr(obj)` for types without a registered handler.
    """
    return repr(obj)


@repr_obj.register
def _(obj: gf.Expr) -> str:
    """
    Represent an expression as code

    Parameters
    ----------
    obj
        The expression.

    Returns
    -------
    :
        The code for each part of the expression, concatenated.
    """
    # We expect the obj expression to consist of
    # a combination of only strings and name expressions
    return "".join(repr_obj(x) for x in obj.iterate())


@repr_obj.register
def _(s: str) -> str:
    """
    Replace single quotes with double quotes when no escaping is needed

    Preserve any prefix, as in `b"raw"`. Leave literals containing double quotes
    or backslashes unchanged to preserve their value without adding escapes.

    Parameters
    ----------
    s
        Code, usually a string literal.

    Returns
    -------
    :
        The double-quoted literal, or `s` unchanged when it is not a single-quoted
        literal that can switch quotes.
    """
    if match := _SINGLE_QUOTED_RE.fullmatch(s):
        return f'{match["prefix"]}"{match["content"]}"'
    return s


@repr_obj.register
def _(obj: gf.ExprName) -> str:
    """
    Represent a named expression as its bare name

    Parameters
    ----------
    obj
        The named expression.

    Returns
    -------
    :
        The name, without its path.
    """
    return obj.name


def pretty_code(s: str, has_links: bool = True) -> str:
    """
    Make code that pandoc will not syntax-highlight presentable

    code inside html <code></code> tags (and without <pre> tags)
    makes it possible to have links & interlinks. But the white
    spaces and newlines in the code are squashed. And this code
    is also not highlighted by pandoc.

    Parameters
    ----------
    s
        Code to be modified. It should already have markdown for
        the links, but should not be wrapped inside the <code>
        tags. Those tags should wrap the output of this function.
    has_links
        Whether `s` can have markdown for links. Code without links is escaped in
        full, and code with links only within its strings.

    Returns
    -------
    :
        The dedented code with highlighted values, `&nbsp;` indents, `<br>` line
        breaks and escaped quotes.
    """
    # For Quarto 2, `escape_code_text` escapes the code instead
    escape = None if _is_q2() else "strings" if has_links else "all"
    highlighted = highlight_repr_value(_escape_doubled_braces(dedent(s)), escape)
    return escape_quotes(escape_indents(highlighted))


def render_formatted_expr(el: gf.Expr) -> str:
    """
    Render an expression as ruff-formatted code

    Uses ruff for formatting

    Parameters
    ----------
    el
        An expression. This expression will most likely represent an annotation or
        a value on the right hand side of an `=` operator.

    Returns
    -------
    :
        Expression formatted with ruff. Spaces are encoded as `&nbsp;` and
        newlines with the `<br>` tag.
    """
    el_str = format_str(str(el))
    return pretty_code(escape_code_text(el_str), has_links=False)


@lru_cache(1)
def _stdin_filename() -> str:
    """
    Create a temp filename for ruff to use when formatting code snippets

    The file serves mainly as virtual placeholder to infer things like
    the location of the config file or as a reference for warnings and
    errors. So a single filename should suffice for all calls to ruff.

    ref: https://github.com/astral-sh/ruff/issues/17307

    Returns
    -------
    :
        The name, without a directory, of a `.py` file in the current directory. The
        file itself does not exist.
    """
    with tempfile.NamedTemporaryFile(suffix=".py", dir=Path.cwd()) as f:
        filename = Path(f.name).name
    return filename


@lru_cache(maxsize=2048)
def format_str(source: str) -> str:
    """
    Format Python source code with ruff

    Parameters
    ----------
    source
        Python code to format. This is a snippet, e.g. an expression,
        rather than the contents of a file.

    Returns
    -------
    :
        Formatted code, with no trailing newline. Only a file needs a
        newline to terminate it, and `ruff format` adds one because it
        reads and writes whole files.
    """
    if not HAS_RUFF:
        return source

    proc = subprocess.run(
        [
            "ruff",
            "format",
            "--stdin-filename",
            _stdin_filename(),
            "-",
        ],
        input=source,
        **TEXT_MODE_KWARGS,
        capture_output=True,
    )

    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip())

    return proc.stdout.removesuffix("\n")


def format_value(value: str | gf.Expr | None = None) -> str:
    """
    Render a value as escaped, highlighted markdown

    Parameters
    ----------
    value
        A value that can appear on the right-hand-side of an `=`
        operator.

    Returns
    -------
    :
        Escaped and highlighted markdown represenation of the value.
        It is not markedup as code.
    """
    return pretty_code(escape_code_text(repr_obj(value)), has_links=False)
