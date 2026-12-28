"""
Write the command-line reference pages and their sidebar entries

Pages go under `cli/` in the reference directory: an index listing every command, a page for
the root command, and one page per subcommand, nested in a directory per group.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable, Sequence
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from .._build import quarto
from .._contribution import Contribution, NavbarLink, Sidebar, SidebarItem
from .._translations import translate
from .._website.head import raw_inline
from .._website.navigation import navbar
from .model import CliArgument, CliCommand, CliOption, CliTerm

if TYPE_CHECKING:
    from .._project.layout import Layout
    from ..config import Config


def index_path(config: Config) -> str:
    """
    Locate the index page of the command-line reference

    Parameters
    ----------
    config
        The site configuration, which sets the reference directory.

    Returns
    -------
    :
        The index page relative to the Quarto project, such as `reference/cli/index.qmd`.
    """
    return f"{config.reference_output}/cli/index.qmd"


# A code span: a run of backticks, its content, and a closing run of the same length
_CODE_SPAN_RE = re.compile(r"(`+).+?(?<!`)\1(?!`)", flags=re.DOTALL)

# Characters that Markdown reads as markup, as numeric character references
_MARKDOWN_REFERENCES = str.maketrans({c: f"&#{ord(c)};" for c in "[]*_$"})


def write_pages(
    config: Config, layout: Layout, cli: CliCommand, *, report: Callable[[str], None]
) -> list[SidebarItem]:
    """
    Write the reference pages for a command line

    Parameters
    ----------
    config
        The site configuration, for the reference directory, `cli.sections`, `cli.title`,
        `cli.desc` and `lang`.
    layout
        Project directories, including the build directory for the CLI reference pages.
    cli
        The root command.
    report
        Receives the list of pages written.

    Returns
    -------
    :
        The sidebar entries: a labelled link to the index, the root command's page, then a path
        per leaf command and a section per group. When `cli.sections` is set, only the
        top-level commands it names get a page, in the order it names them.
    """
    if not cli:
        return []

    # Explicit `cli.sections` are authoritative, as `reference.sections` are for the API
    # reference: top-level commands they don't name get no page, sidebar entry or index entry.
    if config.cli_sections:
        listed = {name for section in config.cli_sections for name in section.get("contents", [])}
        cli = cli.copy()
        cli["commands"] = [c for c in cli.get("commands", []) if c["name"] in listed]

    build_dir = layout.build_dir
    cli_dir = f"{config.reference_output}/cli"
    cli_ref_dir = build_dir / cli_dir
    cli_ref_dir.mkdir(parents=True, exist_ok=True)

    generated_files: list[SidebarItem] = []
    generated_paths: list[str] = []

    entry_name = cli.get("entry_point_name") or cli["name"]
    entry_safe = entry_name.replace("-", "_")

    # The index lists every command, as the API reference index lists objects; the root
    # command's own `--help` goes on its own page.
    index_file = cli_ref_dir / "index.qmd"
    _ = index_file.write_text(index_page(config, cli, entry_safe), encoding="utf-8")
    # Label the index entry so it reads apart from the enclosing "CLI Reference" section title,
    # as the "API Index" link does.
    cli_index_label = translate("cli_index", config.lang)
    generated_files.append({"text": cli_index_label, "href": index_path(config)})
    generated_paths.append(str(index_file.relative_to(build_dir)))

    root_path = cli_ref_dir / f"{entry_safe}.qmd"
    _ = root_path.write_text(command_page(config, cli, is_main=True), encoding="utf-8")
    generated_files.append(f"{cli_dir}/{entry_safe}.qmd")
    generated_paths.append(str(root_path.relative_to(build_dir)))

    subcommand_items = _write_subcommand_pages(
        config, build_dir, cli, cli_ref_dir, cli_dir, generated_paths
    )

    if config.cli_sections:
        subcommand_items = order_sidebar_items(subcommand_items, config.cli_sections)
    generated_files.extend(subcommand_items)

    if generated_paths:
        report("Generating CLI reference .qmd files:")
        for p in generated_paths:
            report(f"  - {p}")

    return generated_files


def contribution(config: Config, items: Sequence[SidebarItem]) -> Contribution:
    """
    Build the navigation contribution for the command-line reference pages

    Parameters
    ----------
    config
        The site configuration, for the reference directory, `cli.title` and `lang`.
    items
        The sidebar entries for the generated pages.

    Returns
    -------
    :
        The `cli-reference` sidebar and a Reference navbar link to its index page.
        The sidebar uses `cli.title` when set; otherwise, it uses "CLI Reference" in the
        site's language. Applying the contribution does not add the link if the navbar
        already has a Reference item, such as one for the API reference.
    """
    title = config.cli_title or translate("cli_reference", config.lang)
    return Contribution(
        navbar=(NavbarLink(text=navbar.REFERENCE.label(config), href=index_path(config)),),
        sidebars=(Sidebar(id="cli-reference", title=title, contents=tuple(items)),),
    )


def _write_subcommand_pages(
    config: Config,
    build_dir: Path,
    cmd: CliCommand,
    output_dir: Path,
    rel_prefix: str,
    paths: list[str],
) -> list[SidebarItem]:
    """
    Write a page for each subcommand of a command, recursing into groups

    Parameters
    ----------
    config
        The site configuration, for `lang`.
    build_dir
        The build directory.
    cmd
        The command whose subcommands get pages.
    output_dir
        The directory for the pages.
    rel_prefix
        The sidebar path of `output_dir`, such as `reference/cli/task`.
    paths
        Receives the path of each page written, relative to the build directory.

    Returns
    -------
    :
        A path per leaf command and, per group, a section holding the group's own page and its
        subcommands.
    """
    sidebar_items: list[SidebarItem] = []

    for subcmd in cmd.get("commands", []):
        safe_name = subcmd["name"].replace("-", "_")
        page_path = output_dir / f"{safe_name}.qmd"

        _ = page_path.write_text(command_page(config, subcmd, is_main=False), encoding="utf-8")

        rel_path = f"{rel_prefix}/{safe_name}.qmd"
        paths.append(str(page_path.relative_to(build_dir)))

        if subcmd.get("commands"):
            subcmd_dir = output_dir / safe_name
            subcmd_dir.mkdir(exist_ok=True)
            nested = _write_subcommand_pages(
                config, build_dir, subcmd, subcmd_dir, f"{rel_prefix}/{safe_name}", paths
            )
            sidebar_items.append({"section": subcmd["name"], "contents": [rel_path, *nested]})
        else:
            sidebar_items.append(rel_path)

    return sidebar_items


def index_page(config: Config, cli: CliCommand, entry_safe: str) -> str:
    """
    Render the index page of the command-line reference

    The page links the root command, then one `## Section {.doc-group}` block per section, each
    a definition list of command links with their short help. `cli.sections` gives the
    sections; without it, leaf commands come first, in code order, then one section per group.

    Parameters
    ----------
    config
        The site configuration, for `cli.title`, `cli.desc`, `cli.sections` and `lang`.
    cli
        The root command.
    entry_safe
        The file name, without extension, of the root command's page.

    Returns
    -------
    :
        The Quarto Markdown for the index page.
    """
    lang = config.lang
    title = config.cli_title or translate("cli_reference", lang)

    lines: list[str] = []

    lines.append("---")
    lines.append(f"title: {_yaml_string(title)}")
    lines.append("body-classes: doc-reference doc-cli-reference")
    lines.append("sidebar: cli-reference")
    lines.append("page-navigation: false")
    lines.append("html-table-processing: none")
    lines.append("shift-heading-level-by: 0")
    # Disabling breadcrumbs lets Quarto use the page title in the narrow-screen
    # navigation bar; CSS adds the prefix for the reference type.
    if not config.show_breadcrumbs:
        lines.append("bread-crumbs: false")
    lines.append("---")
    lines.append("")

    # No body `# {title}` heading: the front matter title provides the page title block (as on
    # the API reference index), which keeps the `## {.doc-group}` sections at level 2.

    if config.cli_desc:
        lines.append("::: {.doc-description}")
        lines.append(config.cli_desc.strip())
        lines.append(":::")
        lines.append("")

    entry_name = cli.get("entry_point_name") or cli["name"]
    top_commands = [c for c in cli.get("commands", []) if not c.get("hidden")]
    by_name = {c["name"]: c for c in top_commands}

    def emit_entry(cmd: CliCommand, href: str) -> None:
        """
        Append a command's link and short help to the page

        Parameters
        ----------
        cmd
            The command.
        href
            The command page's path, relative to the index.

        Returns
        -------
        :
        """
        label = "doc-label-cli-group" if cmd.get("is_group") else "doc-label-cli"
        # Show the full invocation (e.g. `great-docs init`), as on the command page titles
        name = cmd.get("full_path") or cmd["name"]
        short = escape_markup((cmd.get("short_help") or "").strip())
        lines.append(f"[{name}]({href}){{.doc-function .doc-label .{label}}}")
        lines.append(f":   {short}" if short else ":   &nbsp;")
        lines.append("")

    def emit_section(section_title: str, section_desc: str | None = None) -> None:
        """
        Append a section heading and its optional description to the page

        Parameters
        ----------
        section_title
            The heading text.
        section_desc
            The paragraph under the heading.

        Returns
        -------
        :
        """
        lines.append(f"## {section_title} {{.doc-group}}")
        lines.append("")
        if section_desc:
            lines.append("::: {.doc-description}")
            lines.append(section_desc.strip())
            lines.append(":::")
            lines.append("")

    root_short = escape_markup((cli.get("short_help") or "").strip())
    lines.append(
        f"[{entry_name}]({entry_safe}.qmd){{.doc-function .doc-label .doc-label-cli-group}}"
    )
    lines.append(f":   {root_short}" if root_short else ":   &nbsp;")
    lines.append("")

    cli_sections = config.cli_sections
    if cli_sections:
        for section in cli_sections:
            emit_section(section.get("title", ""), section.get("desc"))
            for cmd_name in section.get("contents", []):
                cmd = by_name.get(cmd_name)
                if not cmd:
                    continue
                emit_entry(cmd, f"{cmd_name.replace('-', '_')}.qmd")
    else:
        leaf = [c for c in top_commands if not c.get("is_group")]
        groups = [c for c in top_commands if c.get("is_group")]

        if leaf:
            emit_section(translate("cli_commands", lang))
            for cmd in leaf:
                emit_entry(cmd, f"{cmd['name'].replace('-', '_')}.qmd")

        for group in groups:
            gsafe = group["name"].replace("-", "_")
            emit_section(group["name"], (group.get("short_help") or "").strip() or None)
            # The group's own overview page, then each subcommand.
            emit_entry(group, f"{gsafe}.qmd")
            for sub in group.get("commands", []):
                ssafe = sub["name"].replace("-", "_")
                emit_entry(sub, f"{gsafe}/{ssafe}.qmd")

    return "\n".join(lines)


def command_page(config: Config, cmd: CliCommand, is_main: bool = False) -> str:
    """
    Render the reference page of a command

    The page follows the API reference layout: a labelled title, a short description and a
    warning callout for a deprecated command. It then shows usage, the extended description
    and the full `--help` output in a collapsed block. Arguments, Options, Commands and
    Examples sections follow when present.

    Parameters
    ----------
    config
        The site configuration, for `lang`.
    cmd
        The command.
    is_main
        Whether the command is the root, whose title is its name rather than its invocation and
        whose subcommand pages sit beside its own.

    Returns
    -------
    :
        The Quarto Markdown for the page.
    """
    lines: list[str] = []

    title = cmd["full_path"] if not is_main else cmd["name"]
    label_class = "doc-label-cli-group" if cmd.get("is_group") else "doc-label-cli"

    lines.append("---")
    title_markup = f"[{title}]{{.doc-object-name .doc-function .doc-label .{label_class}}}"
    lines.append(f"title: {_yaml_string(title_markup)}")
    lines.append("body-classes: doc-api-page doc-cli-api-page")
    lines.append("sidebar: cli-reference")
    lines.append("page-navigation: false")
    lines.append("html-table-processing: none")
    # Front matter provides the page's only `h1`; render body sections at
    # their written levels.
    lines.append("shift-heading-level-by: 0")
    # Disabling breadcrumbs lets Quarto use the page title in the narrow-screen
    # navigation bar; CSS adds the prefix for the reference type.
    if not config.show_breadcrumbs:
        lines.append("bread-crumbs: false")
    lines.append("---")
    lines.append("")

    description = cmd.get("description", "") or cmd.get("help", "")
    option_names: set[str] = set()
    for opt in cmd.get("options", []):
        for n in opt.get("names", []):
            option_names.add(n)
    if description:
        # The first paragraph is the short subject
        paragraphs = description.split("\n\n")
        short_desc = paragraphs[0].replace("\n", " ").strip()
        short_desc = backtick_prose(short_desc, option_names)
        lines.append("::: {.doc-subject}")
        lines.append(short_desc)
        lines.append(":::")
        lines.append("")

    deprecated = cmd.get("deprecated")
    if deprecated:
        # A warning callout, as API pages render a `deprecated` directive.
        label = translate("status_label_deprecated", config.lang)
        lines.append(f'::: {{.callout-warning title="{label}"}}')
        if isinstance(deprecated, str):
            lines.append(backtick_prose(deprecated.strip(), option_names))
        lines.append(":::")
        lines.append("")

    lines.append("::: {.doc-signature .doc-function}")
    lines.append("```bash")
    lines.append(cmd.get("usage") or _usage(cmd, title))
    lines.append("```")
    lines.append(":::")
    lines.append("")

    if description:
        paragraphs = description.split("\n\n")
        extra = [p.strip() for p in paragraphs[1:] if p.strip()]
        if extra:
            lines.append("::: {.doc-text}")
            for para in extra:
                para_lines = para.split("\n")
                # Click help writes bullet lists with `•`, `-` or `*`
                if any(
                    line.strip().startswith(("•", "- ", "* "))
                    for line in para_lines
                    if line.strip()
                ):
                    for bline in para_lines:
                        stripped = bline.strip()
                        if not stripped:
                            continue
                        if stripped.startswith("•"):
                            stripped = stripped[1:].strip()
                        elif stripped.startswith(("- ", "* ")):
                            stripped = stripped[2:].strip()
                        if stripped:
                            stripped = backtick_prose(stripped, option_names)
                            lines.append(f"- {stripped}")
                # Keep the line breaks of blocks with indented content (e.g. "Quick start:")
                elif any(line.startswith("  ") for line in para_lines):
                    for bline in para_lines:
                        lines.append(backtick_prose(bline, option_names))
                else:
                    text = para.replace("\n", " ")
                    lines.append(backtick_prose(text, option_names))
                lines.append("")
            lines.append(":::")
            lines.append("")

    help_text = cmd.get("help_text", "")
    if help_text:
        help_summary = translate("cli_full_help", config.lang)
        lines.append(f'::: {{.details summary="{help_summary}"}}')
        lines.append("")
        lines.append("::: {.cli-manpage}")
        lines.append("")
        lines.append("```")
        lines.append(help_text.rstrip())
        lines.append("```")
        lines.append("")
        lines.append(":::")
        lines.append("")
        lines.append(":::")
        lines.append("")

    for heading, arguments, options, terms in _parameter_sections(cmd):
        lines.append(f"## {heading} {{.doc-parameters}}")
        lines.append("")
        lines.append("::: {.doc-definition-items}")
        for arg in arguments:
            lines.extend(_argument_item(arg, config, option_names))
        for opt in options:
            lines.extend(_option_item(opt, config, option_names))
        for term in terms:
            lines.extend(_term_item(term, option_names))
        lines.append(":::")
        lines.append("")

    commands = cmd.get("commands", [])
    if commands:
        lines.append("## Commands {.doc-parameters}")
        lines.append("")
        lines.append("::: {.doc-definition-items}")
        for subcmd in commands:
            subcmd_name = subcmd["name"]
            safe_name = subcmd_name.replace("-", "_")
            short_help = escape_markup(subcmd.get("short_help", "") or "")
            # The root's subcommand pages sit beside its own page; a group's sit in a directory
            # named after the group.
            if is_main:
                href = f"{safe_name}.qmd"
            else:
                parent_safe = cmd["name"].replace("-", "_")
                href = f"{parent_safe}/{safe_name}.qmd"
            name_html = f'<span class="doc-parameter-name">{_html_text(subcmd_name)}</span>'
            lines.append(raw_inline(f"<code>{name_html}</code>"))
            link_text = f"[{short_help}]({href})" if short_help else f"[{subcmd_name}]({href})"
            lines.append(f":   {link_text}")
            lines.append("")
        lines.append(":::")
        lines.append("")

    examples = cmd.get("examples", [])
    if examples:
        lines.append("## Examples {.doc-examples}")
        lines.append("")
        lines.append("```bash")
        for ex in examples:
            lines.append(ex)
        lines.append("```")
        lines.append("")

    return "\n".join(lines)


def _usage(cmd: CliCommand, title: str) -> str:
    """
    Build a usage line for a command whose help gives none

    Parameters
    ----------
    cmd
        The command.
    title
        The command's invocation, which starts the line.

    Returns
    -------
    :
        The invocation, then `[OPTIONS]` when the command has options, its arguments in upper
        case, in brackets when optional and followed by `...` when they take any number of
        values, then `COMMAND [ARGS]...` for a group.
    """
    parts = [title]
    if cmd.get("options"):
        parts.append("[OPTIONS]")
    for arg in cmd.get("arguments", []):
        display = arg.get("name_display", arg.get("name", "")).upper()
        if not arg.get("required", True):
            display = f"[{display}]"
        if arg.get("nargs", 1) == -1:
            display += "..."
        parts.append(display)
    if cmd.get("is_group") and cmd.get("commands"):
        parts.append("COMMAND [ARGS]...")
    return " ".join(parts)


def _parameter_sections(
    cmd: CliCommand,
) -> list[tuple[str, list[CliArgument], list[CliOption], list[CliTerm]]]:
    """
    Group a command's arguments, options and terms into the sections of its page

    Parameters
    ----------
    cmd
        The command.

    Returns
    -------
    :
        Each section's heading with its arguments, visible options and terms, for the headings
        in `param_sections` in order, then Arguments and Options, then the headings of terms
        that `param_sections` does not list. A parameter goes under the heading its `section`
        names, or under Arguments or Options when `param_sections` does not list that heading.
        Sections with nothing in them are left out.
    """
    headings = cmd.get("param_sections", [])
    sections: dict[str, tuple[list[CliArgument], list[CliOption], list[CliTerm]]] = {
        heading: ([], [], []) for heading in [*headings, "Arguments", "Options"]
    }
    for arg in cmd.get("arguments", []):
        heading = arg.get("section", "Arguments")
        sections[heading if heading in headings else "Arguments"][0].append(arg)
    for opt in cmd.get("options", []):
        if opt.get("hidden"):
            continue
        heading = opt.get("section", "Options")
        sections[heading if heading in headings else "Options"][1].append(opt)
    for term in cmd.get("terms", []):
        sections.setdefault(term["section"], ([], [], []))[2].append(term)
    return [(heading, *items) for heading, items in sections.items() if any(items)]


def _argument_item(arg: CliArgument, config: Config, option_names: set[str]) -> list[str]:
    """
    Render an argument as a definition-list item

    Parameters
    ----------
    arg
        The argument.
    config
        The site configuration, for `lang`.
    option_names
        The command's option flags, to format as code in the help.

    Returns
    -------
    :
        The lines of the item: the argument's name and type as code, then whether it is
        required and its help.
    """
    display = _html_text(arg.get("name_display", arg.get("name", "")).upper())
    type_str = _type_text(arg)
    term = f'<code><span class="doc-parameter-name">{display}</span>'
    if type_str:
        term += (
            f'<span class="doc-parameter-annotation-sep">:</span>'
            f' <span class="doc-parameter-annotation">{_html_text(type_str)}</span>'
        )
    arg_help = "Required." if arg.get("required", True) else "Optional."
    if arg_text := arg.get("help", "").strip():
        arg_help += " " + backtick_prose(arg_text, option_names)
    arg_help = _mark_deprecated(
        _indent_definition(arg_help), arg.get("deprecated"), config, option_names
    )
    # A raw inline, since Quarto 2 warns on each HTML tag in Markdown
    return [raw_inline(f"{term}</code>"), f":   {arg_help}", ""]


def _term_item(term: CliTerm, option_names: set[str]) -> list[str]:
    """
    Render a term as a definition-list item

    Parameters
    ----------
    term
        The term.
    option_names
        The command's option flags, to format as code in the help.

    Returns
    -------
    :
        The lines of the item: the term as code, then its help.
    """
    name = f'<code><span class="doc-parameter-name">{_html_text(term["term"])}</span></code>'
    term_help = _indent_definition(backtick_prose(term["help"].strip(), option_names))
    return [raw_inline(name), f":   {term_help}", ""]


def _option_item(opt: CliOption, config: Config, option_names: set[str]) -> list[str]:
    """
    Render an option as a definition-list item

    Parameters
    ----------
    opt
        The option.
    config
        The site configuration, for `lang`.
    option_names
        The command's option flags, to format as code in the help.

    Returns
    -------
    :
        The lines of the item: the option's flags, type and default as code, then its help,
        with its environment variable and whether it is required. The type is left out when
        the flags already show it as the value's name, as in `--config <PATH>`.
    """
    name_display = opt.get("name_display", "")
    type_str = _type_text(opt)
    if type_str and not opt.get("choices") and _shows_value_name(name_display, type_str):
        type_str = None

    # Pandoc's smart extension turns `--` into an en dash even inside inline HTML.
    name_display_html = _html_text(name_display).replace("--", "&#45;&#45;")

    code_parts = [f'<span class="doc-parameter-name">{name_display_html}</span>']
    if type_str and not opt.get("is_flag"):
        code_parts.append(
            f'<span class="doc-parameter-annotation-sep">:</span>'
            f' <span class="doc-parameter-annotation">{_html_text(type_str)}</span>'
        )
    default_val = opt.get("default")
    if default_val is not None and not opt.get("is_flag"):
        code_parts.append(
            f' <span class="doc-parameter-default-sep op">=</span>'
            f' <span class="doc-parameter-default">{_html_text(str(default_val))}</span>'
        )

    help_str = opt.get("help", "").strip()
    envvar = opt.get("envvar")
    if envvar:
        if isinstance(envvar, (list, tuple)):
            envvar = ", ".join(envvar)
        # After help of several paragraphs, the note is a paragraph of its own.
        separator = "\n\n" if "\n" in help_str else " "
        help_str += f"{separator}Environment variable: `{envvar}`."
    help_str = backtick_prose(help_str.strip(), option_names)
    if opt.get("required"):
        help_str = f"**Required.** {help_str}" if help_str else "**Required.**"
    help_str = _mark_deprecated(
        _indent_definition(help_str), opt.get("deprecated"), config, option_names
    )

    return [
        raw_inline(f"<code>{''.join(code_parts)}</code>"),
        f":   {help_str}" if help_str else ":   &nbsp;",
        "",
    ]


def _shows_value_name(name_display: str, type_str: str) -> bool:
    """
    Check whether an option's flags already show its type as the value's name

    Parameters
    ----------
    name_display
        The option's flags, such as `-c, --config <PATH>` or `--crs CRS`.
    type_str
        The option's type, such as `path`.

    Returns
    -------
    :
        Whether the flags hold the type, ignoring case, in angle brackets or as their last
        word.
    """
    display = name_display.lower()
    name = type_str.lower()
    return f"<{name}>" in display or display.endswith((f" {name}", f" {name}...", f"={name}"))


def _indent_definition(text: str) -> str:
    """
    Indent the lines after the first of a definition, so that they stay inside it

    Parameters
    ----------
    text
        The definition's Markdown, which may hold several paragraphs or a list.

    Returns
    -------
    :
        The text with four spaces before each non-empty line after the first.
    """
    first, *rest = text.split("\n")
    return "\n".join([first, *(f"    {line}" if line.strip() else "" for line in rest)])


def _html_text(text: str) -> str:
    """
    Escape text for the content of an HTML element

    Parameters
    ----------
    text
        Text from the command line, such as an option name or default.

    Returns
    -------
    :
        The text with `&`, `<` and `>` as character references, so that a value such as
        `<PATH>` shows instead of parsing as a tag. Quarto reads the text between tags as
        Markdown, so `[`, `]`, `*`, `_` and `$` are character references too: Quarto 2
        reads the brackets of `[json|yaml]` as a span, and an unclosed emphasis or math as
        an error.
    """
    return html.escape(text, quote=False).translate(_MARKDOWN_REFERENCES)


def _type_text(param: CliOption | CliArgument) -> str | None:
    """
    Format a parameter's accepted values for display beside its name

    Parameters
    ----------
    param
        An option or argument.

    Returns
    -------
    :
        The choices in Click's usage notation, such as `[json|yaml]`, when choices are
        non-empty; otherwise the parameter's type label, or `None` if absent.
    """
    choices = param.get("choices")
    if choices:
        return f"[{'|'.join(choices)}]"
    return param.get("type")


def _mark_deprecated(
    text: str, deprecated: bool | str | None, config: Config, option_names: set[str]
) -> str:
    """
    Prepend a deprecation notice to a parameter's description

    Parameters
    ----------
    text
        The parameter's formatted description.
    deprecated
        The deprecation status or Click's deprecation message.
    config
        The site configuration, which selects the notice's language.
    option_names
        The command's option flags to format as code in the notice.

    Returns
    -------
    :
        The unchanged description if the parameter is not deprecated. Otherwise, the bold
        deprecation label in the site's language and any message, followed by the description
        on a separate line if it is non-empty.
    """
    if not deprecated:
        return text
    notice = f"**{translate('status_label_deprecated', config.lang)}.**"
    if isinstance(deprecated, str) and deprecated.strip():
        notice += " " + backtick_prose(deprecated.strip(), option_names)
    # A hard line break keeps the description separate in a tight definition list, even
    # when the deprecation message has no final punctuation.
    return f"{notice}\\\n    {text}" if text else notice


def _yaml_string(text: str) -> str:
    """
    Quote text as a YAML scalar

    Parameters
    ----------
    text
        The text.

    Returns
    -------
    :
        A double-quoted scalar that YAML reads back as `text`, whatever quotes or backslashes it
        holds.
    """
    # A JSON string is a valid YAML double-quoted scalar.
    return json.dumps(text, ensure_ascii=False)


def backtick_prose(text: str, option_names: set[str]) -> str:
    """
    Format option names and single-quoted tokens in help prose as code

    Parameters
    ----------
    text
        A passage of help text.
    option_names
        The command's option flags, such as `--watch`.

    Returns
    -------
    :
        The text with each option name and each single-quoted token of two or more characters,
        such as `'great-docs/'`, wrapped in backticks. Tokens already in backticks, and
        apostrophes in words such as "package's", are left alone. For Quarto 2, the text
        outside code is also escaped with `escape_markup()`.
    """
    if not text:
        return text

    # The opening quote must follow whitespace or start the text, and the content must be at
    # least two characters, so possessives such as "package's" do not match.
    text = re.sub(r"(?<=\s)'([^']{2,})'(?=[\s,.\)!?;:]|$)", r"`\1`", text)
    text = re.sub(r"^'([^']{2,})'(?=[\s,.\)!?;:]|$)", r"`\1`", text)

    if option_names:
        sorted_names = sorted(option_names, key=len, reverse=True)
        pattern = "|".join(re.escape(n) for n in sorted_names)
        text = re.sub(
            rf"(?<!`)({pattern})(?!`)",
            r"`\1`",
            text,
        )

    return escape_markup(text)


def escape_markup(text: str) -> str:
    """
    Escape the `_`, `*`, `$`, `[` and `]` of help text outside code, for Quarto 2 (experimental)

    Click help is plain text, but the pages write it as Markdown. Quarto 2 reports an
    unclosed emphasis, as in `docs/_site)`, or unclosed math, as in `$SHELL`, as an error,
    and reads brackets, as in `[default: 2]`, as a span, while Pandoc reads them as text.

    Parameters
    ----------
    text
        A passage of help text, which may hold code spans.

    Returns
    -------
    :
        The text with a backslash before each of these characters outside code spans for
        Quarto 2, or the unchanged text for Quarto 1.
    """
    if not text or not quarto.is_q2():
        return text
    parts: list[str] = []
    start = 0
    for span in _CODE_SPAN_RE.finditer(text):
        parts.append(re.sub(r"([_*$\[\]])", r"\\\1", text[start : span.start()]))
        parts.append(span.group())
        start = span.end()
    parts.append(re.sub(r"([_*$\[\]])", r"\\\1", text[start:]))
    return "".join(parts)


def order_sidebar_items(
    items: list[SidebarItem], cli_sections: Sequence[dict[str, Any]]
) -> list[SidebarItem]:
    """
    Order top-level command entries as `cli.sections` lists them

    Parameters
    ----------
    items
        The sidebar entries of the top-level commands.
    cli_sections
        The `cli.sections` setting.

    Returns
    -------
    :
        The leaf command paths in the order the sections name them, then the paths the sections
        do not name, in code order, then the group sections, in their original order.
    """
    rank: dict[str, int] = {}
    for section in cli_sections:
        for cmd_name in section.get("contents", []):
            _ = rank.setdefault(cmd_name.replace("-", "_"), len(rank))

    strings = [i for i in items if isinstance(i, str)]
    groups = [i for i in items if not isinstance(i, str)]

    base = len(rank)
    ordered = sorted(
        enumerate(strings), key=lambda iv: (rank.get(PurePosixPath(iv[1]).stem, base + iv[0]),)
    )
    return [path for _, path in ordered] + groups


def count_pages(items: Sequence[SidebarItem]) -> int:
    """
    Count the pages in a reference sidebar

    Parameters
    ----------
    items
        Sidebar entries, which may nest sections.

    Returns
    -------
    :
        The number of page paths and labelled links, counted through every section.
    """
    count = 0
    for item in items:
        if isinstance(item, str):
            count += 1
        elif item.get("href"):
            count += 1
        else:
            count += count_pages(item.get("contents", []))
    return count
