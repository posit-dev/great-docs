"""
Read clap-style `--help` output into the shared CLI page model

clap, the Rust argument parser, and the `cli` library of Blood's standard library print help in
one layout: the command's description, a `Usage:` line, then sections under headings such as
`Arguments:`, `Options:` and `Commands:`, and any text after them. Each row of a section is a
term, such as `-o, --output <PATH>`, then two or more spaces and its description, which
continues on lines indented to the description's column. Long help may put the description on
the lines below the term instead. Each subcommand prints its own help, so the tree is read by
running `--help` for every command.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .._subprocess import TEXT_MODE_KWARGS
from .model import CliArgument, CliCommand, CliOption, CliTerm

__all__ = [
    "HelpRunner",
    "binary_runner",
    "extract",
    "parse",
    "parse_option",
    "program_name",
    "short_help",
]

HelpRunner = Callable[[Sequence[str]], "str | None"]
"""Runs the program with arguments and gives its help output, or `None` if it could not run"""

_TIMEOUT = 10
"""Seconds a `--help` command may take"""

_MAX_DEPTH = 8
"""The deepest subcommand level read, which stops a program that lists commands at every level"""

_BUILTIN_COMMANDS = frozenset({"help"})
"""Subcommands that only print help, which get no page"""

# Headings under other names that mean the same section, by lower-case name
_HEADINGS = {
    "args": "Arguments",
    "arguments": "Arguments",
    "options": "Options",
    "flags": "Flags",
    "global options": "Global Options",
    "global flags": "Global Flags",
    "commands": "Commands",
    "subcommands": "Commands",
    "example": "Examples",
    "examples": "Examples",
    "aliases": "Aliases",
}

# Sections that hold only options, or only positional arguments
_OPTION_HEADINGS = frozenset({"Options", "Flags", "Global Options", "Global Flags"})
_ARGUMENT_HEADINGS = frozenset({"Arguments"})
# Sections that hold no rows of arguments, options or subcommands
_TEXT_HEADINGS = frozenset({"Examples"})
_NON_COMMAND_HEADINGS = frozenset({"Aliases", "Usage"})

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_USAGE_RE = re.compile(r"^usage:(?P<usage>.*)$", re.IGNORECASE)
_HEADING_RE = re.compile(r"^(?P<heading>[A-Za-z][\w ,/&()'-]{0,48}):$")

# A row's term and, after two or more spaces, the start of its description
_ROW_RE = re.compile(r"^(?P<term>\S(?:.*?\S)?)(?:\s{2,}(?P<text>\S.*))?$")

# A flag term: `-c, --config <PATH>`, `--config <PATH>`, `-c <PATH>`, `-v, --verbose...`,
# `-q, --[no-]quiet`, `--color [<WHEN>]` or `--color=<WHEN>`
_LONG = r"--(?:\[no-\])?[A-Za-z0-9][\w-]*(?:\.[\w-]+)*"
_OPTION_RE = re.compile(
    rf"^(?:(?P<short>-[A-Za-z0-9?@])(?![\w-])(?:,\s*(?P<long_after>{_LONG}))?|(?P<long>{_LONG}))"
    r"(?P<dots>\.{3})?"
    r"(?:[ =](?P<value>\S.*))?$"
)

# A positional argument term: `<INPUT>`, `[OUTPUT]`, `[PATHS]...` or a bare `INPUT`
_ARGUMENT_RE = re.compile(
    r"^(?:<(?P<required>[^<>]+)>|\[(?P<optional>[^\[\]]+)\]|(?P<bare>[A-Z][A-Z0-9_-]*))"
    r"(?P<dots>\.{3})?$"
)

# A subcommand term: a single word
_COMMAND_RE = re.compile(r"^[A-Za-z0-9][\w.:-]*$")

# The annotations clap and Blood's `cli` append to a description
_ANNOTATION_RE = re.compile(
    r"\s*\[(?P<key>default|possible values|env|aliases|alias|short aliases):[ ]*"
    r"(?P<value>[^\]]*)\]"
)
_POSSIBLE_VALUE_RE = re.compile(r"^- (?P<value>[^\s:]+)(?::|$)")

# Blood's `cli` ends a help page with a line pointing at the other help levels
_FOOTER_RE = re.compile(
    r"^Run '[^']*--help[^']*' (?:to include hidden options|for the full reference)\.$"
)


@dataclass
class _Row:
    """A row of a help section: a term and its description lines"""

    heading: str
    term: str
    indent: int
    column: int | None
    lines: list[str] = field(default_factory=list[str])


@dataclass
class _Help:
    """A help page split into its parts"""

    description: list[str] = field(default_factory=list[str])
    usage: list[str] = field(default_factory=list[str])
    headings: list[str] = field(default_factory=list[str])
    rows: list[_Row] = field(default_factory=list[_Row])
    examples: list[str] = field(default_factory=list[str])
    notes: list[str] = field(default_factory=list[str])


def binary_runner(binary: Path) -> HelpRunner:
    """
    Make a runner that starts a program as a subprocess

    Parameters
    ----------
    binary
        The program.

    Returns
    -------
    :
        A runner that gives the program's standard output, or its error output when the
        standard output is empty. The runner gives `None` when the program cannot start or
        takes longer than ten seconds.
    """

    def run(args: Sequence[str]) -> str | None:
        try:
            result = subprocess.run(
                [str(binary), *args],
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=_TIMEOUT,
                check=False,
                **TEXT_MODE_KWARGS,
            )
        except (subprocess.TimeoutExpired, OSError):
            return None
        # clap writes help to standard output; some programs write it to standard error.
        return result.stdout or result.stderr

    return run


def extract(
    run: HelpRunner,
    name: str,
    parent_args: Sequence[str] = (),
    display_path: str | None = None,
) -> CliCommand | None:
    """
    Read a command tree by running `--help` for each command

    Parameters
    ----------
    run
        Runs the program.
    name
        The command's name.
    parent_args
        The arguments that select the command, such as `["render", "svg"]`.
    display_path
        The full invocation, such as `"app render svg"`. `name` when `None`.

    Returns
    -------
    :
        The command tree, or `None` if the program could not run.
    """
    help_text = run([*parent_args, "--help"])
    if help_text is None:
        return None
    return parse(help_text, name, run, parent_args, display_path)


def parse(
    help_text: str,
    name: str,
    run: HelpRunner,
    parent_args: Sequence[str] = (),
    display_path: str | None = None,
) -> CliCommand:
    """
    Read a command's help page, then the help of each of its subcommands

    Parameters
    ----------
    help_text
        The command's `--help` output.
    name
        The command's name.
    run
        Runs the program, for the subcommands' help.
    parent_args
        The arguments that select the command.
    display_path
        The full invocation. `name` when `None`.

    Returns
    -------
    :
        The command with its options, arguments and subcommands. Each option and argument
        records the heading it is listed under, and the command lists those headings in
        order. Options in the usage line outside brackets are required. The `help`
        subcommand is left out, and a subcommand under a `Commands` heading whose help cannot
        be read keeps the description from its row. A word under another heading is a
        subcommand only if it has help of its own; otherwise its row is kept as a term.
    """
    help_text = _ANSI_RE.sub("", help_text)
    page = _read(help_text)
    full_path = display_path or name

    required = _required_flags(page.usage)
    options: list[CliOption] = []
    arguments: list[CliArgument] = []
    terms: list[CliTerm] = []
    subcommands: list[CliTerm] = []
    for row in page.rows:
        text = _paragraphs(row.lines)
        is_flag_row = row.term.startswith("-")
        if row.heading in _OPTION_HEADINGS or (
            is_flag_row and row.heading not in _ARGUMENT_HEADINGS
        ):
            option = _parse_option(row.term, text) if is_flag_row else None
            if option is not None:
                option["section"] = row.heading
                option["required"] = any(n in required for n in option["names"])
                options.append(option)
        elif row.heading in _ARGUMENT_HEADINGS or _ARGUMENT_RE.match(row.term):
            argument = _parse_argument(row.term, text)
            if argument is not None:
                argument["section"] = row.heading
                arguments.append(argument)
        elif row.heading not in _NON_COMMAND_HEADINGS and _COMMAND_RE.match(row.term):
            if row.term not in _BUILTIN_COMMANDS:
                subcommands.append(
                    {"term": row.term, "help": _strip_annotations(text)[0], "section": row.heading}
                )

    commands: list[CliCommand] = []
    for entry in subcommands:
        command_name = entry["term"]
        args = [*parent_args, command_name]
        path = f"{full_path} {command_name}"
        sub_text = run([*args, "--help"]) if len(args) <= _MAX_DEPTH else None
        # A program that ignores the subcommand prints the same page again.
        if sub_text is not None and _ANSI_RE.sub("", sub_text) != help_text:
            commands.append(parse(sub_text, command_name, run, args, path))
        elif entry["section"] == "Commands":
            commands.append(_stub(command_name, path, entry["help"]))
        else:
            # A word with no help of its own, under another heading, names no command.
            terms.append(entry)

    description = _paragraphs(_dedent(page.description))
    notes = _paragraphs([line for line in page.notes if not _FOOTER_RE.match(line)])
    if notes:
        description = f"{description}\n\n{notes}" if description else notes
    sections = [
        heading
        for heading in page.headings
        if any(p.get("section") == heading for p in [*arguments, *options, *terms])
    ]

    command: CliCommand = {
        "name": name,
        "full_path": full_path,
        "help": description,
        "short_help": short_help(_first_paragraph(description)),
        "help_text": help_text,
        "description": description,
        "examples": _dedent(page.examples),
        "commands": commands,
        "options": options,
        "arguments": arguments,
        "is_group": bool(commands),
        "deprecated": False,
        "hidden": False,
    }
    if page.usage:
        command["usage"] = "\n".join(page.usage)
    if terms:
        command["terms"] = terms
    if sections:
        command["param_sections"] = sections
    return command


def program_name(help_text: str) -> str | None:
    """
    Read the program's name from the usage line of its help

    Parameters
    ----------
    help_text
        The program's `--help` output.

    Returns
    -------
    :
        The usage line's first word, or `None` when the help has no usage line.
    """
    page = _read(_ANSI_RE.sub("", help_text))
    words = page.usage[0].split() if page.usage else []
    return words[0] if words else None


def parse_option(row: str) -> CliOption | None:
    """
    Read an option from a one-line row of an options section

    Parameters
    ----------
    row
        The row, such as `  -c, --config <PATH>  Config file [default: app.toml]`.

    Returns
    -------
    :
        The option, or `None` if the row does not start with a flag. See `parse` for what an
        option records.
    """
    match = _ROW_RE.match(row.strip())
    if not match:
        return None
    return _parse_option(match.group("term"), match.group("text") or "")


def _parse_option(term: str, text: str) -> CliOption | None:
    """
    Read an option from a row's term and description

    Parameters
    ----------
    term
        The row's term, such as `-c, --config <PATH>`, `-v, --verbose...` or
        `-q, --[no-]quiet`.
    text
        The row's description, with any `[default: ...]`, `[possible values: ...]` and
        `[env: ...]` annotations.

    Returns
    -------
    :
        The option, with its type as the value name in lower case, or `None` if the term is not
        a flag. A `--[no-]` flag has both names, and a flag or value followed by `...` may be
        repeated. The annotations become the default, choices and environment variable.
    """
    match = _OPTION_RE.match(" ".join(term.split()))
    if not match:
        return None
    short = match.group("short")
    long_name = match.group("long_after") or match.group("long")
    value = match.group("value") or ""

    names: list[str] = [short] if short else []
    if long_name and long_name.startswith("--[no-]"):
        stem = long_name.removeprefix("--[no-]")
        names += [f"--{stem}", f"--no-{stem}"]
    elif long_name:
        names.append(long_name)

    value_name = _value_name(value)
    help_text, default, choices, envvar = _strip_annotations(text)

    option: CliOption = {
        "names": names,
        "name_display": " ".join(term.split()),
        "type": value_name.lower() if value_name else None,
        "help": help_text,
        "default": default,
        "is_flag": not value,
        "multiple": bool(match.group("dots")) or value.endswith("..."),
        "required": False,
        "hidden": False,
    }
    if choices:
        option["choices"] = choices
    if envvar:
        option["envvar"] = envvar
    return option


def short_help(description: str, limit: int = 150) -> str:
    """
    Condense a command's description into a one-line summary

    Parameters
    ----------
    description
        The description.
    limit
        The longest summary kept whole.

    Returns
    -------
    :
        The first sentence without its full stop, or the description cut at a word boundary
        before `limit` characters and ended with `...`.
    """
    description = description.strip()
    if not description:
        return ""

    first_sentence = description.split(". ", 1)[0].rstrip(".")
    if len(first_sentence) <= limit:
        return first_sentence

    truncated = description[:limit].rsplit(" ", 1)[0].rstrip()
    return f"{truncated}..."


def _read(help_text: str) -> _Help:
    """
    Split a help page into its description, usage, section rows, examples and notes

    Parameters
    ----------
    help_text
        The page, without terminal colour codes.

    Returns
    -------
    :
        The parts. The description is the text before the usage line, or before the first
        heading when there is none. Lines indented under the usage line continue it. A line
        indented past a row's description column, or past the usual column of a description
        on its own line when the row has none, continues the row. Unindented text that is not
        a heading becomes a note.
    """
    lines = [line.rstrip() for line in help_text.expandtabs().splitlines()]
    page = _Help()

    usage_at = next((i for i, line in enumerate(lines) if _USAGE_RE.match(line)), None)
    if usage_at is None:
        start = next((i for i, line in enumerate(lines) if _HEADING_RE.match(line)), len(lines))
        page.description = lines[:start]
    else:
        page.description = lines[:usage_at]
        usage_match = _USAGE_RE.match(lines[usage_at])
        first = usage_match.group("usage").strip() if usage_match else ""
        if first:
            page.usage.append(first)
        start = usage_at + 1
        while start < len(lines) and lines[start][:1].isspace():
            page.usage.append(lines[start].strip())
            start += 1

    heading: str | None = None
    row: _Row | None = None
    blank = False
    for line in lines[start:]:
        if not line:
            blank = True
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0:
            row = None
            heading_match = _HEADING_RE.match(line)
            if heading_match:
                name = heading_match.group("heading")
                heading = _HEADINGS.get(name.lower(), name)
                if heading not in page.headings:
                    page.headings.append(heading)
            else:
                heading = None
                _add_line(page.notes, line, blank)
        elif heading is None:
            _add_line(page.notes, line, blank)
        elif heading in _TEXT_HEADINGS:
            _add_line(page.examples, line, blank)
        elif row is not None and _continues(row, indent):
            if row.column is None:
                row.column = indent
            if blank:
                row.lines.append("")
            row.lines.append(line[min(indent, row.column) :])
        else:
            row = _new_row(heading, line, indent)
            page.rows.append(row)
        blank = False
    return page


def _add_line(lines: list[str], line: str, blank: bool) -> None:
    """Append a line to a block of text, after a blank line if one came before it"""
    if blank and lines:
        lines.append("")
    lines.append(line)


def _new_row(heading: str, line: str, indent: int) -> _Row:
    """
    Start a section row from its first line

    Parameters
    ----------
    heading
        The section's heading.
    line
        The row's first line.
    indent
        The line's indentation.

    Returns
    -------
    :
        The row, with its description's column when the line has a description.
    """
    match = _ROW_RE.match(line[indent:])
    if match is None or match.group("text") is None:
        return _Row(heading=heading, term=line.strip(), indent=indent, column=None)
    return _Row(
        heading=heading,
        term=match.group("term"),
        indent=indent,
        column=indent + match.start("text"),
        lines=[match.group("text")],
    )


def _continues(row: _Row, indent: int) -> bool:
    """
    Check whether an indented line continues a row's description

    Parameters
    ----------
    row
        The row.
    indent
        The line's indentation.

    Returns
    -------
    :
        Whether the line reaches the row's description column. When the row has no
        description yet, whether the line is indented eight or more columns past the
        section's rows, where long help puts a description below its term; a long-only flag
        is indented four columns more than the section's rows.
    """
    if indent <= row.indent:
        return False
    if row.column is not None:
        return indent >= row.column
    base = row.indent - 4 if row.term.startswith("--") and row.indent >= 6 else row.indent
    return indent >= base + 8


def _paragraphs(lines: Sequence[str]) -> str:
    """
    Join wrapped lines into paragraphs

    Parameters
    ----------
    lines
        Lines of help text, dedented, with empty lines between paragraphs.

    Returns
    -------
    :
        The paragraphs, separated by blank lines. A paragraph of unindented prose becomes one
        line. A paragraph with indented lines or list items keeps its line breaks; prose
        before its first list item becomes a paragraph of its own.
    """
    blocks: list[list[str]] = [[]]
    for line in lines:
        if line.strip():
            blocks[-1].append(line)
        elif blocks[-1]:
            blocks.append([])

    paragraphs: list[str] = []
    for block in blocks:
        if not block:
            continue
        lead = 0
        while lead < len(block) and not block[lead].startswith((" ", "- ", "* ")):
            lead += 1
        if lead == len(block):
            paragraphs.append(" ".join(line.strip() for line in block))
        elif lead and block[lead].startswith(("- ", "* ")):
            paragraphs.append(" ".join(line.strip() for line in block[:lead]))
            paragraphs.append("\n".join(block[lead:]))
        else:
            paragraphs.append("\n".join(block))
    return "\n\n".join(paragraphs)


def _first_paragraph(text: str) -> str:
    """The first paragraph of a passage, on one line"""
    return " ".join(text.split("\n\n", 1)[0].split())


def _dedent(lines: Sequence[str]) -> list[str]:
    """
    Remove the indentation that a block's lines share, and its leading and trailing blank lines

    Parameters
    ----------
    lines
        The block's lines.

    Returns
    -------
    :
        The lines.
    """
    filled = [index for index, line in enumerate(lines) if line.strip()]
    kept = list(lines[filled[0] : filled[-1] + 1]) if filled else []
    indents = [len(line) - len(line.lstrip()) for line in kept if line.strip()]
    shared = min(indents, default=0)
    return [line[shared:] for line in kept]


def _strip_annotations(text: str) -> tuple[str, str | None, list[str], str | None]:
    """
    Take the bracketed annotations and any list of possible values out of a description

    Parameters
    ----------
    text
        The description.

    Returns
    -------
    :
        The description without its `[default: ...]`, `[possible values: ...]`, `[env: ...]`
        and `[aliases: ...]` annotations; the default; the possible values, from the
        annotation or from a long-help `Possible values:` list, which stays in the
        description; and the environment variable's name.
    """
    default: str | None = None
    choices: list[str] = []
    envvar: str | None = None
    for match in _ANNOTATION_RE.finditer(text):
        key, value = match.group("key"), match.group("value").strip()
        if key == "default" and value:
            default = value
        elif key == "possible values":
            choices = [choice.strip() for choice in value.split(",") if choice.strip()]
        elif key == "env" and value:
            envvar = value.split("=", 1)[0]
    stripped = _ANNOTATION_RE.sub("", text)
    # Annotations on their own line leave an empty paragraph behind.
    stripped = re.sub(r"\n{3,}", "\n\n", stripped).strip()

    if not choices:
        lines = stripped.splitlines()
        for index, line in enumerate(lines):
            if line.strip() == "Possible values:":
                for item in lines[index + 1 :]:
                    value_match = _POSSIBLE_VALUE_RE.match(item.strip())
                    if value_match is not None:
                        choices.append(value_match.group("value"))
                    elif item.strip() or choices:
                        break
                break
    return stripped, default, choices, envvar


def _value_name(value: str) -> str | None:
    """
    Name the value an option takes

    Parameters
    ----------
    value
        The term's text after the flags, such as `<PATH>`, `[<WHEN>]`, `<X> <Y>` or `PATH`.

    Returns
    -------
    :
        The first value's name, without its brackets, or `None` when there is no value.
    """
    angled = re.search(r"<([^<>]+)>", value)
    if angled:
        return angled.group(1)
    word = value.split()[0].strip("[]{}.") if value.split() else ""
    return word or None


def _parse_argument(term: str, text: str) -> CliArgument | None:
    """
    Read a positional argument from a row's term and description

    Parameters
    ----------
    term
        The row's term: `<INPUT>` for a required argument, `[OUTPUT]` for an optional one or a
        bare `INPUT`, each followed by `...` when the argument takes any number of values.
    text
        The row's description.

    Returns
    -------
    :
        The argument, or `None` if the term names no argument.
    """
    match = _ARGUMENT_RE.match(term)
    if not match:
        return None
    name = match.group("required") or match.group("optional") or match.group("bare")
    help_text, default, choices, _ = _strip_annotations(text)
    argument: CliArgument = {
        "name": name,
        "help": help_text,
        "required": match.group("optional") is None and default is None,
        "default": default,
        "nargs": -1 if match.group("dots") else 1,
    }
    if choices:
        argument["choices"] = choices
    return argument


def _required_flags(usage: Sequence[str]) -> set[str]:
    """
    Find the options that every usage line names outside brackets

    Parameters
    ----------
    usage
        The usage lines.

    Returns
    -------
    :
        The flags, such as `--bbox`.
    """
    found: set[str] | None = None
    for line in usage:
        text = re.sub(r"<[^<>]*>", " ", line)
        while re.search(r"\[[^\[\]]*\]", text):
            text = re.sub(r"\[[^\[\]]*\]", " ", text)
        flags = set(re.findall(r"(?<!\S)(--?[A-Za-z0-9][\w-]*)", text))
        found = flags if found is None else found & flags
    return found or set()


def _stub(name: str, full_path: str, text: str) -> CliCommand:
    """
    Describe a subcommand whose help could not be read

    Parameters
    ----------
    name
        The subcommand's name.
    full_path
        Its full invocation.
    text
        The description from its row in the parent's help.

    Returns
    -------
    :
        The subcommand, with no options, arguments or subcommands.
    """
    summary = short_help(_first_paragraph(text))
    return {
        "name": name,
        "full_path": full_path,
        "help": text,
        "short_help": summary,
        "help_text": "",
        "description": text,
        "examples": [],
        "commands": [],
        "options": [],
        "arguments": [],
        "is_group": False,
        "deprecated": False,
        "hidden": False,
    }
