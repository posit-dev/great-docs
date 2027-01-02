"""
The `llms.txt` and `llms-full.txt` files that describe the documentation to language models

`llms.txt` links to each user guide page, in the guide's sidebar order, and to each reference
page with the summary (the first paragraph) of each object's prepared docstring and, when the
site has WebMCP tools, lists them. The links go to the pages' Markdown companions when the site
writes them. `llms-full.txt` contains the prepared API documentation, followed by command-line help
and the user guide. Both files come from the build's prepared reference, unless the project
supplies its own file through `llms_txt.index` or `llms_txt.full`. The homepage decides from
the configuration which files to link to, before that reference exists.
"""

from __future__ import annotations

import inspect
import re
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, cast

from ..._build.steps import USER_CODE_ERRORS
from ..._content import user_guide as guide_pages
from ..._content.naming import DEFAULT_USER_GUIDE_OUTPUT, title_from_name
from ..._interlinks.sphinx_inventory import CALLABLE_ROLES
from ..._project.manifest import Manifest
from ..._yaml import locate_front_matter
from .webmcp_manifest import MANIFEST_FILE

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from ..._apiref.api_reference import APIReference
    from ..._apiref.spec import ReferenceSpec
    from ..._content.user_guide import UserGuide
    from ..._contribution import SidebarItem
    from ..._interlinks.index import Index, IndexEntry
    from ..._project.layout import Layout
    from ...config import Config
    from .webmcp_tools import WebMCPTool

__all__ = [
    "FULL",
    "INDEX",
    "configured",
    "docstring_summary",
    "project_files",
    "published",
    "reference_index",
    "write_full",
    "write_index",
]

INDEX = "llms.txt"
"""The compact index of the API reference"""

FULL = "llms-full.txt"
"""The API documentation, command-line help and user guide as one text"""

_SETTINGS = {INDEX: "llms_txt.index", FULL: "llms_txt.full"}
"""The setting that names the project's own copy of each file"""

_SEPARATOR = "-" * 70

_INTERLINK = re.compile(r"\[([^\]]*)\]\(`([^`\s]+)`\)")
"""An explicit reference, written as `[text](`pkg.name`)` or `[](`~pkg.name`)`"""

_SHORTENED_CODE = re.compile(r"`~~(\.?)([A-Za-z_][\w.]*?)(\(\))?`")
"""A code span with a display prefix, written as `~~pkg.name()` or `~~.pkg.name`"""

# Inputs for the example call in the WebMCP section; the first listed tool is used.
_WEBMCP_EXAMPLES = (
    ("search_docs", '{ query: "install" }'),
    ("get_site_overview", "{}"),
    ("list_pages", "{}"),
    ("get_current_page", "{}"),
)


def published(config: Config, spec: ReferenceSpec | None) -> list[str]:
    """
    List the `llms.txt` files that the site publishes, for the pages that link to them

    The homepage asks before either file exists and before the extension's `setup` runs.
    A file the project supplies always publishes. A generated file requires an importable
    package and at least one reference section. With `llms_txt.enabled: false`, neither
    file publishes.

    Parameters
    ----------
    config
        The project's configuration.
    spec
        The package and sections, or `None` when the site has no API reference.

    Returns
    -------
    :
        The published file names, `llms.txt` before `llms-full.txt`.
    """
    generated = _can_generate(spec)
    return [name for name, path in configured(config).items() if path is not None or generated]


def project_files(config: Config, layout: Layout) -> dict[str, Path]:
    """
    Find the files the project supplies in place of generated `llms.txt` files

    Parameters
    ----------
    config
        The project's configuration.
    layout
        The project's directories; configured paths are relative to its configuration.

    Returns
    -------
    :
        Each supplied file by the name it publishes as. Empty when `llms_txt.enabled` is
        false.

    Raises
    ------
    ValueError
        If a configured file does not exist.
    """
    files: dict[str, Path] = {}
    for name, path in configured(config).items():
        if path is None:
            continue
        source = layout.source_dir / path
        if not source.is_file():
            setting = _SETTINGS[name]
            raise ValueError(
                f"{setting}: {source} is not a file. Create it before the build, or set "
                f"{setting} to null to generate {name}"
            )
        files[name] = source
    return files


def configured(config: Config) -> dict[str, str | None]:
    """
    Pair each file the site may publish with the project's path for it

    Parameters
    ----------
    config
        The project's configuration.

    Returns
    -------
    :
        For `llms.txt` and then `llms-full.txt`, the project's path relative to the
        configuration, or `None` to generate the file. Empty when `llms_txt.enabled` is
        false.
    """
    if not config.llms_txt_enabled:
        return {}
    return {INDEX: config.llms_txt_index, FULL: config.llms_txt_full}


def _can_generate(spec: ReferenceSpec | None) -> bool:
    """
    Check whether the build can generate the files from the API reference

    Parameters
    ----------
    spec
        The package and sections, or `None` when the site has no API reference.

    Returns
    -------
    :
        Whether the package is importable and the reference has at least one section.
    """
    from ..._apiref.introspect import import_project_module

    if spec is None or not spec.package or not spec.sections:
        return False
    try:
        _ = import_project_module(spec.package.replace("-", "_"))
    except ImportError:
        return False
    return True


def reference_index(reference: APIReference, config: Config) -> Index:
    """
    Index the reference's objects for the references that `llms.txt` resolves

    Parameters
    ----------
    reference
        The build's prepared reference.
    config
        The project's configuration, with its interlinks aliases and whether links to
        functions show a trailing `()`.

    Returns
    -------
    :
        The index of this project's own objects. Other projects' inventories are left out,
        so a reference to one of their objects stays as its text.
    """
    from ..._apiref.inventory import create_inventory
    from ..._interlinks.index import AliasClaims, build_index

    items = reference.items
    return build_index(
        create_inventory(reference.package, "", items),
        AliasClaims.make(items),
        (),
        aliases=config.interlinks_aliases,
        add_function_parentheses=config.add_function_parentheses_links,
    )


def write_index(
    layout: Layout,
    reference: APIReference,
    metadata: Manifest,
    *,
    site_url: str | None,
    report: Callable[[str], None],
    webmcp_tools: Sequence[WebMCPTool] = (),
    webmcp_js_api: bool = False,
    user_guide: UserGuide | None = None,
    user_guide_output: str = DEFAULT_USER_GUIDE_OUTPUT,
    guide_sidebar: Sequence[SidebarItem] | None = None,
    markdown_pages: bool = False,
    links: Index | None = None,
) -> Path:
    """
    Write `llms.txt` with a link to each user guide page and API reference page

    The file follows the llms.txt format: the package name, its description, and a list of
    links: the user guide's pages, grouped by sidebar section, then the reference pages,
    grouped by reference section, each with a one-line summary. A guide page's summary is
    its `description`, and its drafts are left out. Links are absolute when the project
    has a documentation URL or a site URL, and go to the pages' Markdown companions when
    the site writes them. A "WebMCP tools" section follows when the site registers tools,
    so that an agent reading the file learns what a browser agent on the site can call.

    Parameters
    ----------
    layout
        Project directories, including the build directory for `llms.txt`.
    reference
        The build's prepared reference. Its exclusions, prepared docstrings and page
        destinations apply.
    metadata
        The package metadata, including `description` and the `Documentation` entry of `urls`.
    site_url
        The configured address of the site, or `None`.
    report
        A callback that receives the line announcing the written file.
    webmcp_tools
        The WebMCP tools the site registers, in registration order, or none.
    webmcp_js_api
        Whether pages expose the tools to scripts through `window.greatDocs.tools`.
    user_guide
        The discovered user guide, or `None` to leave out the user guide section.
    user_guide_output
        The guide's published directory relative to the site root.
    guide_sidebar
        The guide's sidebar entries as the site shows them, or `None` for the entries the
        guide makes. The site's entries link to the homepage instead of the guide page
        that became it.
    markdown_pages
        Whether the site writes a `.md` companion beside each page, for the links to go to.
    links
        The index that resolves references such as `[text](`pkg.name`)` in section
        descriptions and summaries, or `None` to keep only their text.

    Returns
    -------
    :
        The path written.

    Raises
    ------
    ExtensionError
        If the extension's `setup` or an object or docstring hook fails while the
        reference resolves.
    """
    from ..._apiref._export import summary
    from ..._apiref.content import Page

    sections = reference.resolved
    description = metadata.get("description", "")
    suffix = ".md" if markdown_pages else ".html"

    # The `Documentation` URL from `pyproject.toml` takes precedence over the site URL.
    urls = metadata.get("urls", {})
    site_url = urls.get("Documentation", "") or site_url or ""
    if site_url:
        # Drop an anchor such as `#readme`; links are appended to the base URL.
        if "#" in site_url:
            site_url = site_url.split("#")[0]
        if not site_url.endswith("/"):
            site_url += "/"

    def text(value: str) -> str:
        """Resolve the references in a description or summary"""
        return _resolve_references(value, links, site_url, markdown_pages=markdown_pages)

    lines = [f"# {reference.package}", ""]
    if description:
        lines += [f"> {description}", ""]
    lines += ["## Docs", ""]

    if user_guide is not None:
        contents = (
            guide_pages.sidebar(user_guide, output=user_guide_output)["contents"]
            if guide_sidebar is None
            else guide_sidebar
        )
        lines += _user_guide_lines(
            user_guide, contents, output=user_guide_output, site_url=site_url, suffix=suffix
        )

    lines += ["### API Reference", ""]

    for section in sections:
        section_title = section.title or section.subtitle or ""
        section_desc = (section.desc or "").strip()

        if len(sections) > 1 and section_title:
            lines.append(f"#### {section_title}")
            if section_desc:
                lines += [f"> {line}".rstrip() for line in text(section_desc).splitlines()]
            lines.append("")

        for entry in section.contents:
            if not isinstance(entry, Page):
                continue
            rows = (
                [(entry.summary.name, entry.summary.desc)]
                if entry.summary is not None
                else [(doc.name, summary(doc.obj)) for doc in entry.contents]
            )
            url = f"{site_url}{reference.settings.dir}/{entry.path}{suffix}"
            for item_name, item_desc in rows:
                if item_desc:
                    lines.append(f"- [{item_name}]({url}): {text(item_desc)}")
                else:
                    lines.append(f"- [{item_name}]({url})")

        lines.append("")

    if webmcp_tools:
        lines += _webmcp_lines(webmcp_tools, site_url, js_api=webmcp_js_api)

    path = layout.build_dir / INDEX
    _ = path.write_text("\n".join(lines), encoding="utf-8")
    report(f"Created {path}")
    return path


def _user_guide_lines(
    guide: UserGuide, contents: Sequence[SidebarItem], *, output: str, site_url: str, suffix: str
) -> list[str]:
    """
    List the user guide's pages for `llms.txt`, as its sidebar orders and labels them

    Parameters
    ----------
    guide
        The discovered user guide.
    contents
        The guide's sidebar entries.
    output
        The guide's published directory relative to the site root.
    site_url
        The base of the site's links, ending in `/`, or `""` for relative links.
    suffix
        The suffix of the linked files, `.md` or `.html`.

    Returns
    -------
    :
        The section's lines, ending with a blank line: the pages outside a sidebar section
        first, then a heading and the pages of each section. Empty when the guide lists no
        page that is published.
    """
    pages = {
        f"{output}/{guide_pages.published(guide, page).as_posix()}": page for page in guide["files"]
    }
    # A blended homepage is the guide's first page.
    if guide["files"]:
        pages["index.qmd"] = guide["files"][0]

    def link(item: Any) -> str | None:
        """
        Format a sidebar entry as a list item, or `None` for a draft

        Parameters
        ----------
        item
            The entry: the page's path, or its path and label.

        Returns
        -------
        :
            The list item.
        """
        href, label = (item, None) if isinstance(item, str) else (item["href"], item.get("text"))
        page = pages.get(href)
        front_matter = guide_pages.read_front_matter(page["path"]) if page else None
        if front_matter is not None and front_matter.get("draft") is True:
            return None
        path = PurePosixPath(href)
        title = label or (page["title"] if page else "") or title_from_name(path.stem)
        url = f"{site_url}{path.with_suffix(suffix).as_posix()}"
        desc = front_matter.string("description") if front_matter is not None else None
        return f"- [{title}]({url}): {' '.join(desc.split())}" if desc else f"- [{title}]({url})"

    loose: list[str] = []
    sections: list[str] = []
    for item in contents:
        if isinstance(item, dict) and "section" in item:
            section_contents = cast("list[Any]", item["contents"])
            entries = [line for entry in section_contents if (line := link(entry))]
            if entries:
                sections += [f"#### {item['section']}", "", *entries, ""]
        elif line := link(item):
            loose.append(line)

    if not loose and not sections:
        return []
    return ["### User Guide", "", *([*loose, ""] if loose else []), *sections]


def _resolve_references(
    text: str, links: Index | None, site_url: str, *, markdown_pages: bool
) -> str:
    """
    Write a description's references as the interlinks filter renders them, in Markdown

    A reference to a documented object becomes a link to its page; one that does not
    resolve keeps its text, or its name as code. A code span's `~~` display prefix is
    applied, as on the site.

    Parameters
    ----------
    text
        A section description or a docstring summary.
    links
        The index that resolves the references, or `None` to resolve none.
    site_url
        The base of the site's links, ending in `/`, or `""` for relative links.
    markdown_pages
        Whether links to this site's pages go to their Markdown companions.

    Returns
    -------
    :
        The text with its references written out.
    """

    def reference(match: re.Match[str]) -> str:
        """Write one `[text](`name`)` reference"""
        content, target = match.group(1), match.group(2)
        name = target.removeprefix("~")
        shown = name.rpartition(".")[2] if target.startswith("~") else name
        entry = links.lookup(name) if links is not None else None
        if entry is None:
            return content or f"`{shown}`"
        url = _entry_url(entry, site_url, markdown_pages=markdown_pages)
        if content:
            return f"[{content}]({url})"
        if links is not None and links.add_function_parentheses and entry.role in CALLABLE_ROLES:
            shown += "()"
        return f"[`{shown}`]({url})"

    def shortened(match: re.Match[str]) -> str:
        """Apply a code span's display prefix"""
        dot, name, parens = match.group(1), match.group(2), match.group(3) or ""
        return f"`{dot}{name.rpartition('.')[2]}{parens}`"

    return _SHORTENED_CODE.sub(shortened, _INTERLINK.sub(reference, text))


def _entry_url(entry: IndexEntry, site_url: str, *, markdown_pages: bool) -> str:
    """
    Find where a resolved reference links to

    Parameters
    ----------
    entry
        The reference's target.
    site_url
        The base of the site's links, ending in `/`, or `""` for relative links.
    markdown_pages
        Whether a link to this site's page goes to its Markdown companion.

    Returns
    -------
    :
        The URL, with the target's anchor. Another project's URL is left as it is.
    """
    if not entry.is_local:
        return entry.uri
    page, hash_, anchor = entry.uri.lstrip("/").partition("#")
    if markdown_pages and page.endswith(".html"):
        page = page.removesuffix(".html") + ".md"
    return f"{site_url}{page}{hash_}{anchor}"


def _webmcp_lines(tools: Sequence[WebMCPTool], site_url: str, *, js_api: bool) -> list[str]:
    """
    Describe the site's WebMCP tools for `llms.txt`

    Parameters
    ----------
    tools
        The tools the site registers, in registration order.
    site_url
        The base of the site's links, ending in `/`, or `""` for relative links.
    js_api
        Whether to show how page scripts call the tools.

    Returns
    -------
    :
        The section's lines, ending with a blank line.
    """
    lines = [
        "## WebMCP tools",
        "",
        "An AI agent in a browser that supports WebMCP can call these tools on this site's "
        "pages. Results are JSON objects with absolute URLs.",
        "",
        f"- [WebMCP manifest]({site_url}{MANIFEST_FILE}): The site's sections, pages and API "
        "names, which the tools read",
        "",
    ]
    lines += [f"- `{tool.name}`: {tool.purpose}" for tool in tools]
    lines.append("")
    if js_api:
        names = {tool.name for tool in tools}
        call = next(
            (
                f'await window.greatDocs.tools.call("{name}", {example});'
                for name, example in _WEBMCP_EXAMPLES
                if name in names
            ),
            None,
        )
        lines += [
            "Scripts on the site's pages can call the same tools:",
            "",
            "```js",
            "window.greatDocs.tools.list();",
            *([call] if call else []),
            "```",
            "",
        ]
    return lines


def docstring_summary(package_name: str, item_name: str) -> str:
    """
    Return the docstring summary of an object in a package's top-level namespace

    The summary is the docstring's first paragraph, joined into one line. Importing the
    package runs its code. A failed import produces an empty summary, as do syntax,
    attribute, runtime, OS and griffe errors while reading the object.

    Parameters
    ----------
    package_name
        The name of the package; hyphens are read as underscores.
    item_name
        The name of the object in the package's top-level namespace.

    Returns
    -------
    :
        The summary without trailing periods, or `""` when the object is missing or
        undocumented, or a handled error occurs.
    """
    from ..._apiref._docstring_summary import summary_text
    from ..._apiref.introspect import import_project_module

    try:
        module = import_project_module(package_name.replace("-", "_"))
        obj = getattr(module, item_name, None)
        if obj is None:
            return ""
        docstring = getattr(obj, "__doc__", None)
        if not docstring:
            return ""
        return summary_text(inspect.cleandoc(docstring)).rstrip(".")
    except USER_CODE_ERRORS:
        return ""


def write_full(
    layout: Layout,
    reference: APIReference,
    *,
    cli: Mapping[str, Any] | None,
    user_guide: Mapping[str, Any] | None,
    report: Callable[[str], None],
) -> Path:
    """
    Write `llms-full.txt` with API documentation, command-line help and user guide pages

    Group each documented object's prepared signatures and docstring sections by
    reference section, followed by help text for visible commands and then user guide
    pages. The export formats the prepared docstrings with the built-in renderers and
    keeps their markup as text.

    Parameters
    ----------
    layout
        Project directories, including the build directory for `llms-full.txt`.
    reference
        The build's prepared reference, reused without running `setup` or the object and
        docstring hooks again. The caller closes it.
    cli
        The package's Click interface, discovered for the CLI reference, or `None` to omit
        the command-line section.
    user_guide
        The discovered user guide pages, or `None` to omit the user guide section.
    report
        A callback that receives the line announcing the written file.

    Returns
    -------
    :
        The path written.

    Raises
    ------
    ExtensionError
        If the extension's `setup` or an object or docstring hook fails while the
        reference resolves.
    """
    from ..._apiref._export import reference_text

    lines = [
        _SEPARATOR,
        f"This is the API documentation for the {reference.package} library.",
        _SEPARATOR,
        "",
        reference_text(reference),
        "",
    ]

    cli_text = _cli_text(cli) if cli else ""
    if cli_text:
        lines += [
            "",
            _SEPARATOR,
            "This is the CLI documentation for the package.",
            _SEPARATOR,
            "",
            cli_text,
        ]

    user_guide_text = _user_guide_text(user_guide) if user_guide else ""
    if user_guide_text:
        lines += [
            "",
            _SEPARATOR,
            "This is the User Guide documentation for the package.",
            _SEPARATOR,
            "",
            user_guide_text,
        ]

    path = layout.build_dir / FULL
    _ = path.write_text("\n".join(lines), encoding="utf-8")
    report(f"Created {path}")
    return path


def _cli_text(cli: Mapping[str, Any]) -> str:
    """
    Format command-line help for the interface and its visible subcommands as Markdown

    Parameters
    ----------
    cli
        The discovered Click interface, with its `entry_point_name`, `help_text` and nested
        `commands`.

    Returns
    -------
    :
        A section for the interface and each visible subcommand, with help text in code
        blocks.
    """
    lines = [
        f"## CLI: {cli['entry_point_name']}",
        "",
        "```",
        cli.get("help_text", ""),
        "```",
        "",
    ]

    def add_subcommands(command: Mapping[str, Any]) -> None:
        """
        Append help sections for visible subcommands, including nested commands

        Parameters
        ----------
        command
            The discovered Click command and its nested `commands`.

        Returns
        -------
        :
            Nothing; sections are appended to the enclosing list of lines.
        """
        for sub in command.get("commands", []):
            if sub.get("hidden"):
                continue
            lines.extend(
                [
                    f"### {sub.get('full_path', sub.get('name', ''))}",
                    "",
                    "```",
                    sub.get("help_text", ""),
                    "```",
                    "",
                ]
            )
            if sub.get("commands"):
                add_subcommands(sub)

    add_subcommands(cli)
    return "\n".join(lines)


def _user_guide_text(user_guide: Mapping[str, Any]) -> str:
    """
    Join user guide page sources in reading order, omitting closed front matter

    Parameters
    ----------
    user_guide
        The discovered user guide, with `files` that each have a `path`, a `title` and an
        optional `section`.

    Returns
    -------
    :
        The combined page text, with a heading for each new section and a title heading for
        each page that does not start with a heading. Drafts, missing pages and pages that
        cannot be read or decoded are omitted, and so is the heading of a section left
        without pages. A page without a closed front matter block retains its full source.
    """
    lines: list[str] = []
    current_section = None

    for file_info in user_guide.get("files", []):
        file_path: Path | None = file_info.get("path")
        title = file_info.get("title", "")
        section = file_info.get("section")

        if not file_path or not file_path.exists():
            continue

        metadata = guide_pages.read_front_matter(file_path)
        if metadata is not None and metadata.get("draft") is True:
            continue

        try:
            content = file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue

        front_matter = locate_front_matter(content)
        if front_matter is not None:
            content = content[front_matter.end :].lstrip()

        if section and section != current_section:
            lines.append(f"\n## {section}\n")
            current_section = section
        if not content.strip().startswith("#"):
            lines.append(f"### {title}\n")
        lines += [content, ""]

    return "\n".join(lines)
