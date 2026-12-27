"""
Write the reference pages of a language other than Python, and their navigation

The reference index lists each package and its items. Each package has a page with its overview
and summaries of its types, functions and constants, and each of those has a page of its own. A
type's page documents its fields or variants and its methods. A doc links to another item with
`[[name]]`, which resolves within the item's own scope first, then outward through its
namespaces, then as a qualified name.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from .._apiref._rendering._tables import summary_table
from .._content.metadata import metadata_value
from .._contribution import Contribution, NavbarLink, Sidebar, SidebarItem
from .._translations import translate
from .._website.head import raw_inline
from .._website.navigation import navbar
from .model import Item, Kind, Package, Reference

if TYPE_CHECKING:
    from .._apiref._settings import SourceLinks
    from ..config import Config

__all__ = ["Written", "contribution", "write_pages"]

_MIN_TOC_DEPTH = 3
"""The table-of-contents depth that shows a type's methods"""

_DEFAULT_SITE_TOC_DEPTH = 2

# A code span, which links are not looked for in, or a `[[name]]` link
_CODE_OR_LINK_RE = re.compile(
    r"(?P<code>(?P<ticks>`+)[\s\S]+?(?<!`)(?P=ticks)(?!`))|\[\[(?P<name>[A-Za-z_][\w.]*)\]\]"
)
_FENCE_RE = re.compile(r"^\s*(?P<fence>`{3,}|~{3,})")

# Characters that Markdown reads as markup, as numeric character references
_MARKDOWN_REFERENCES = str.maketrans({c: f"&#{ord(c)};" for c in "[]*_$"})

_LABEL_CLASS: dict[Kind, str] = {
    "struct": "doc-class",
    "enum": "doc-class",
    "trait": "doc-class",
    "function": "doc-function",
    "method": "doc-function",
    "constant": "doc-attribute",
}
"""The class of an item's name, which chooses its signature and heading styles"""


@dataclass
class Written:
    """The pages a reference wrote, and what its docs left unresolved"""

    sidebar: list[SidebarItem] = field(default_factory=list[SidebarItem])
    """The sidebar entries: the index, then a section per package"""

    paths: list[str] = field(default_factory=list[str])
    """The pages, relative to the build directory"""

    unresolved: dict[str, int] = field(default_factory=dict[str, int])
    """The `[[name]]` links that named nothing, with how often each appears"""

    undocumented: list[str] = field(default_factory=list[str])
    """The qualified names of items and methods without a doc"""


def write_pages(
    config: Config,
    build_dir: Path,
    reference: Reference,
    *,
    declaration: Callable[[Item], str],
    project_root: Path,
    source: SourceLinks,
) -> Written:
    """
    Write a reference's index, package pages and item pages

    Parameters
    ----------
    config
        The site configuration, for the reference directory, title, description and sidebar,
        `add_function_parentheses`, `show_breadcrumbs` and `lang`.
    build_dir
        The Quarto project directory.
    reference
        The packages to document.
    declaration
        Lays out an item's declaration for its page.
    project_root
        The directory item files are relative to.
    source
        Where source links point, if anywhere.

    Returns
    -------
    :
        The pages written, their sidebar entries and the links that resolved to nothing.
    """
    written = Written()
    if not reference.packages:
        return written
    directory = build_dir / config.reference_output
    directory.mkdir(parents=True, exist_ok=True)
    writer = _Writer(config, reference, declaration, project_root, source, written)

    def save(page: str, text: str) -> None:
        path = directory / f"{page}.qmd"
        _ = path.write_text(text, encoding="utf-8")
        written.paths.append(path.relative_to(build_dir).as_posix())

    save("index", writer.index_page())
    for package in reference.packages:
        save(writer.pages[package.name], writer.package_page(package))
        for item in package.items:
            save(writer.pages[item.name], writer.item_page(item))
            written.undocumented.extend(
                target.name for target in (item, *item.methods) if not target.doc.strip()
            )
    written.sidebar = writer.sidebar()
    return written


def contribution(config: Config, items: Sequence[SidebarItem]) -> Contribution:
    """
    Build the navigation for a reference

    Parameters
    ----------
    config
        The site configuration, for the reference directory, `reference.sidebar` and `lang`.
    items
        The sidebar entries for the reference pages.

    Returns
    -------
    :
        A Reference navbar link to the index and, unless `reference.sidebar` is `false`, the
        `reference` sidebar.
    """
    return Contribution(
        navbar=(
            NavbarLink(
                text=navbar.REFERENCE.label(config),
                href=f"{config.reference_output}/index.qmd",
            ),
        ),
        sidebars=(
            (Sidebar(id="reference", title=None, contents=tuple(items)),)
            if config.reference_sidebar_enabled
            else ()
        ),
    )


class _Writer:
    """Renders a reference's pages, sharing their paths and link targets"""

    def __init__(
        self,
        config: Config,
        reference: Reference,
        declaration: Callable[[Item], str],
        project_root: Path,
        source: SourceLinks,
        written: Written,
    ) -> None:
        self.config = config
        self.reference = reference
        self.declaration = declaration
        self.project_root = project_root
        self.source = source
        self.written = written
        self.lang = config.lang
        self.slug = re.sub(r"[^a-z0-9]+", "-", reference.highlight.lower()).strip("-")

        self.pages: dict[str, str] = {}
        """Page paths, without a suffix, by package and item name"""

        self.anchors: dict[str, str] = {}
        """The page path of each method, field and variant, by qualified name"""

        claimed: dict[str, str] = {}
        for package in reference.packages:
            self.pages[package.name] = _claim(package.name, "package", claimed)
        for package in reference.packages:
            for item in package.items:
                self.pages[item.name] = _claim(item.name, item.kind, claimed)
        for package in reference.packages:
            for item in package.items:
                for member in item.members:
                    _ = self.anchors.setdefault(f"{item.name}.{member.name}", self.pages[item.name])
                for method in item.methods:
                    self.anchors[method.name] = self.pages[item.name]

        site_depth = config.quarto_html.get("toc-depth")
        self.site_toc_depth = site_depth if isinstance(site_depth, int) else _DEFAULT_SITE_TOC_DEPTH

    # Pages -----------------------------------------------------------------------------------

    def index_page(self) -> str:
        """
        Render the reference index

        Returns
        -------
        :
            A `.doc-group` section per package, headed by a link to the package's page, with
            the package's summary and then its types, functions and constants.
        """
        description = self.config.reference_desc
        lines = self._front_matter(
            title=self.config.reference_index_title,
            body_classes=f"doc-reference doc-{self.slug}-reference",
            description=description,
            toc_depth=self.site_toc_depth < _MIN_TOC_DEPTH,
        )
        if description:
            lines += ["::: {.doc-description}", description.strip(), ":::", ""]
        for package in self.reference.packages:
            heading = f"[{_markup_text(package.name)}]({self._href(package.name)})"
            lines += [f"## {heading} {{.doc-group}}", ""]
            if package.doc:
                summary = self._markdown(package.doc, package.name)
                lines += ["::: {.doc-description}", summary, ":::", ""]
            for item in package.items:
                lines += self._index_entry(
                    self._display_name(item, self.config.add_function_parentheses_summary_rows),
                    self._href(item.name),
                    self._label_classes(item),
                    self._markdown(item.summary, item.name),
                )
        return "\n".join(lines)

    def package_page(self, package: Package) -> str:
        """
        Render a package's page

        Parameters
        ----------
        package
            The package.

        Returns
        -------
        :
            The package's doc and overview, then summary tables of its types, functions and
            constants.
        """
        lines = self._front_matter(
            title=f"[{package.name}]{{.doc-object-name .doc-module .doc-label .doc-label-package}}",
            body_classes=f"doc-api-page doc-{self.slug}-api-page",
            description=package.doc,
            toc_depth=False,
        )
        lines += [f"::: {{#{package.name}}}", "", ":::", ""]
        if package.doc:
            lines += [
                "::: {.doc-subject}",
                "",
                self._markdown(package.doc, package.name),
                ":::",
                "",
            ]
        source = self._source_link(f"{package.directory}/package.blood", 1)
        if source:
            lines += ["::: {.doc-usage-source .doc-package-source}", source, ":::", ""]
        if package.overview:
            lines.append("::: {.doc-text}")
            for prose in package.overview:
                lines += ["", self._markdown(prose.text, prose.namespace)]
            lines += [":::", ""]
        groups: list[tuple[str, str, list[Item]]] = [
            ("types", "doc-classes", package.types),
            ("functions", "doc-functions", package.functions),
            ("constants", "doc-attributes", package.constants),
        ]
        for key, section_class, items in groups:
            if not items:
                continue
            lines += [f"## {translate(key, self.lang)} {{.{section_class} .doc-pages}}", ""]
            rows = [
                (
                    self._summary_link(item, self._href(item.name)),
                    self._markdown(item.summary, item.name),
                )
                for item in items
            ]
            lines += [summary_table(rows, self.lang), ""]
        return "\n".join(lines)

    def item_page(self, item: Item) -> str:
        """
        Render the page of a type, function or constant

        Parameters
        ----------
        item
            The item.

        Returns
        -------
        :
            The item's summary, source link, declaration and doc. A type's page adds the
            traits it implements, its fields or variants when any has a doc, and its methods.
        """
        title = self._display_name(
            item, self.config.add_function_parentheses_headings, qualified=True
        )
        lines = self._front_matter(
            title=f"[{_markup_text(title)}]{{.doc-object-name {self._label_classes(item)}}}",
            body_classes=f"doc-api-page doc-{self.slug}-api-page",
            description=item.summary,
            toc_depth=bool(item.methods) and self.site_toc_depth < _MIN_TOC_DEPTH,
        )
        lines += self._object(item)
        if any(member.doc for member in item.members):
            key = "fields" if item.kind == "struct" else "variants"
            lines += [f"## {translate(key, self.lang)} {{.doc-attributes}}", ""]
            lines += self._members(item)
        else:
            # The declaration lists undocumented members; links to them land on the page.
            for member in item.members:
                lines += [f"::: {{#{item.name}.{member.name}}}", "", ":::", ""]
        if item.methods:
            lines += [f"## {translate('methods', self.lang)} {{.doc-methods}}", ""]
            rows = [
                (
                    self._summary_link(method, f"#{method.name}"),
                    self._markdown(method.summary, method.name),
                )
                for method in item.methods
            ]
            lines += [summary_table(rows, self.lang), ""]
            for method in item.methods:
                name = self._display_name(method, self.config.add_function_parentheses_headings)
                lines += [f"::: {{#{method.name}}}", "", ":::", ""]
                lines += [
                    f"### [{_markup_text(name)}]{{.doc-object-name {self._label_classes(method)}}}",
                    "",
                ]
                lines += self._object(method, anchor=False)
        return "\n".join(lines)

    def sidebar(self) -> list[SidebarItem]:
        """
        List the reference pages for the sidebar

        Returns
        -------
        :
            The index, then a section per package that links to the package's page and holds
            its items.
        """
        directory = self.config.reference_output
        entries: list[SidebarItem] = [
            {"text": translate("api_index", self.lang), "href": f"{directory}/index.qmd"}
        ]
        for package in self.reference.packages:
            contents: list[SidebarItem] = [
                {
                    "text": self._display_name(item, self.config.add_function_parentheses_sidebar),
                    "href": f"{directory}/{self.pages[item.name]}.qmd",
                }
                for item in package.items
            ]
            entries.append(
                {
                    "section": package.name,
                    "href": f"{directory}/{self.pages[package.name]}.qmd",
                    "contents": contents,
                }
            )
        return entries

    # Page parts ------------------------------------------------------------------------------

    def _front_matter(
        self, *, title: str, body_classes: str, description: str | None, toc_depth: bool
    ) -> list[str]:
        """
        Write a page's front matter

        Parameters
        ----------
        title
            The page title, in Markdown.
        body_classes
            The page's body classes.
        description
            The text for the page's `description-meta`, in Markdown, if any.
        toc_depth
            Whether to raise the page's `toc-depth` so its table of contents shows level-3
            headings.

        Returns
        -------
        :
            The front matter's lines and a blank line.
        """
        lines = [
            "---",
            f"title: {_yaml_string(title)}",
            f"body-classes: {body_classes}",
            "page-navigation: false",
            "html-table-processing: none",
            "shift-heading-level-by: 0",
        ]
        # Disabling breadcrumbs lets Quarto use the page title in the narrow-screen
        # navigation bar; CSS adds the prefix for the reference type.
        if not self.config.show_breadcrumbs:
            lines.append("bread-crumbs: false")
        if toc_depth:
            lines.append(f"toc-depth: {_MIN_TOC_DEPTH}")
        if description and (meta := metadata_value(_link_text(description))):
            lines.append(f"description-meta: {_yaml_string(meta)}")
        return [*lines, "---", ""]

    def _object(self, item: Item, *, anchor: bool = True) -> list[str]:
        """
        Write an item's summary, source link, declaration and the rest of its doc

        Parameters
        ----------
        item
            The item.
        anchor
            Whether to start with an anchor for the item, which a method's heading has
            already.

        Returns
        -------
        :
            The lines, ending with a blank line.
        """
        lines: list[str] = []
        if anchor:
            lines += [f"::: {{#{item.name}}}", "", ":::", ""]
        if item.summary:
            lines += ["::: {.doc-subject}", "", self._markdown(item.summary, item.name), ":::", ""]
        source = self._source_link(item.file, item.line)
        lines += ["::: {.doc-usage-source}", translate("usage", self.lang), ""]
        if source:
            lines.append(source)
        lines += [":::", ""]
        signature_class = "doc-function" if item.kind in ("function", "method") else "doc-class"
        lines += [
            f"::: {{.doc-signature .{signature_class}}}",
            f"```{self.reference.highlight}",
            self.declaration(item),
            "```",
            ":::",
            "",
        ]
        rest = _after_first_paragraph(item.doc)
        implements = self._implements(item)
        if rest or implements:
            lines.append("::: {.doc-text}")
            if rest:
                lines += ["", self._markdown(rest, item.name)]
            if implements:
                lines += ["", implements]
            lines += [":::", ""]
        return lines

    def _members(self, item: Item) -> list[str]:
        """
        Write a type's fields or variants as definition items

        Parameters
        ----------
        item
            The struct or enum.

        Returns
        -------
        :
            The lines, ending with a blank line.
        """
        lines = ["::: {.doc-definition-items}"]
        for member in item.members:
            term = f'<code><span class="doc-parameter-name">{_html_text(member.name)}</span>'
            if member.type and item.kind == "struct":
                term += (
                    '<span class="doc-parameter-annotation-sep">:</span>'
                    f' <span class="doc-parameter-annotation">{_html_text(member.type)}</span>'
                )
            elif member.type:
                term += f'<span class="doc-parameter-annotation">{_html_text(member.type)}</span>'
            anchor = f"{item.name}.{member.name}"
            # An empty span gives each member a link target. A raw inline, since Quarto 2 warns
            # on each HTML tag in Markdown.
            lines += [
                f"[]{{#{anchor}}}{raw_inline(term + '</code>')}",
                f":   {self._markdown(_one_line(member.doc), item.name) or '&nbsp;'}",
                "",
            ]
        return [*lines, ":::", ""]

    def _implements(self, item: Item) -> str:
        """
        Write the traits a type implements

        Parameters
        ----------
        item
            The type.

        Returns
        -------
        :
            A paragraph that links each documented trait, or an empty string. A trait's name
            resolves as a `[[name]]` link in the type's doc does.
        """
        if not item.implements:
            return ""
        traits: list[str] = []
        for trait in item.implements:
            target = self._resolve(trait, item.name)
            if target in self.pages:
                code = _code(trait.rsplit(".", 1)[-1])
                traits.append(f"[{code}]({self._href(target)})")
            else:
                traits.append(f"{_code(trait)}{{.gd-no-link}}")
        label = translate("implements", self.lang)
        return f"[{label}:]{{.doc-class-bases}} {', '.join(traits)}"

    def _index_entry(self, text: str, href: str, classes: str, summary: str) -> list[str]:
        """
        Write a definition-list entry of the reference index

        Parameters
        ----------
        text
            The entry's link text.
        href
            The page the entry links to.
        classes
            The link's class attributes, such as `.doc-function .doc-label`, which label
            its kind.
        summary
            The entry's summary, in Markdown.

        Returns
        -------
        :
            The entry's lines, ending with a blank line.
        """
        return [
            f"[{_markup_text(text)}]({href}){{{classes}}}",
            "",
            f":   {summary or '&nbsp;'}",
            "",
        ]

    def _summary_link(self, item: Item, href: str) -> str:
        """Link an item in a summary table, labelled with its kind"""
        text = self._display_name(item, self.config.add_function_parentheses_summary_rows)
        return f"[{_markup_text(text)}]({href}){{{self._label_classes(item)}}}"

    def _label_classes(self, item: Item) -> str:
        """The class attributes that style an item's name and label its kind"""
        return f".{_LABEL_CLASS[item.kind]} .doc-label .doc-label-{item.kind}"

    def _display_name(self, item: Item, parentheses: bool, *, qualified: bool = False) -> str:
        """
        Name an item as a title, heading, link or sidebar entry shows it

        Parameters
        ----------
        item
            The item.
        parentheses
            Whether a function or method name ends with `()`.
        qualified
            Whether to use the qualified name rather than the last component.

        Returns
        -------
        :
            The name.
        """
        name = item.name if qualified else item.local_name
        callable_kind = item.kind in ("function", "method")
        return f"{name}()" if parentheses and callable_kind else name

    def _source_link(self, file: str | None, line: int | None) -> str | None:
        """
        Link a declaration to its source

        Parameters
        ----------
        file
            The file, relative to the project root.
        line
            The declaration's line.

        Returns
        -------
        :
            A Markdown link that opens in a new tab, or `None` without a repository, file or
            line.
        """
        links = self.source
        if links.repository is None or not file or line is None:
            return None
        if links.path:
            path = f"{links.path.strip('/')}/{Path(file).name}"
        else:
            base = (links.repository_root or links.package_root or self.project_root).resolve()
            try:
                path = (self.project_root / file).resolve().relative_to(base).as_posix()
            except ValueError:
                return None
        url = links.repository.file_url(path, links.ref, line)
        label = translate("source", self.lang)
        return f'[{label}]({url}){{target="_blank" rel="noopener"}}'

    # Links -----------------------------------------------------------------------------------

    def _href(self, name: str) -> str:
        """The link to a package, item, method or member, relative to a reference page"""
        if name in self.pages:
            return f"{self.pages[name]}.qmd"
        return f"{self.anchors[name]}.qmd#{name}"

    def _resolve(self, name: str, scope: str) -> str | None:
        """
        Find what a `[[name]]` link names

        Parameters
        ----------
        name
            The name in the link, such as `Length` or `gtx.geom.Geometry.validate`.
        scope
            The qualified name of the item or namespace whose doc holds the link.

        Returns
        -------
        :
            The qualified name, trying the scope's own members first and then each enclosing
            namespace, before the name as written. `None` when nothing has the name.
        """
        parts = scope.split(".") if scope else []
        for end in range(len(parts), 0, -1):
            candidate = ".".join([*parts[:end], name])
            if candidate in self.pages or candidate in self.anchors:
                return candidate
        return name if name in self.pages or name in self.anchors else None

    def _markdown(self, text: str, scope: str) -> str:
        """
        Turn a doc's `[[name]]` links into Markdown links

        Parameters
        ----------
        text
            The doc, in Markdown.
        scope
            The qualified name of the item or namespace the doc belongs to.

        Returns
        -------
        :
            The doc with each link that resolves as a link to its target's page, and each
            other link as code. Code spans and fenced code blocks are left as they are.
        """

        def replace(match: re.Match[str]) -> str:
            name = match.group("name")
            if name is None:
                return match.group(0)
            target = self._resolve(name, scope)
            if target is None:
                self.written.unresolved[name] = self.written.unresolved.get(name, 0) + 1
                return _code(name)
            return f"[{_code(name)}]({self._href(target)})"

        return _outside_fences(text.strip(), lambda chunk: _CODE_OR_LINK_RE.sub(replace, chunk))


def _claim(name: str, kind: str, claimed: dict[str, str]) -> str:
    """
    Choose a page path that no other page shares on a case-insensitive filesystem

    Parameters
    ----------
    name
        The qualified name of the page's package or item.
    kind
        What the page documents, which suffixes a path that clashes, as in
        `gtx.io.csv.read-function` beside `gtx.io.csv.Read`.
    claimed
        The paths chosen so far, by their casefolded form. Updated in place.

    Returns
    -------
    :
        The path, without a directory or suffix.
    """
    candidate = name
    number = 2
    while candidate.casefold() in claimed:
        candidate = f"{name}-{kind}" if number == 2 else f"{name}-{kind}-{number - 1}"
        number += 1
    claimed[candidate.casefold()] = candidate
    return candidate


def _outside_fences(text: str, transform: Callable[[str], str]) -> str:
    """
    Apply a transformation to the parts of Markdown outside fenced code blocks

    Parameters
    ----------
    text
        The Markdown.
    transform
        Rewrites a run of lines outside code blocks.

    Returns
    -------
    :
        The Markdown, with code blocks unchanged.
    """
    output: list[str] = []
    prose: list[str] = []
    fence: str | None = None
    for line in text.split("\n"):
        match = _FENCE_RE.match(line)
        if fence is None:
            if match:
                if prose:
                    output.append(transform("\n".join(prose)))
                    prose = []
                fence = match.group("fence")
                output.append(line)
            else:
                prose.append(line)
        else:
            output.append(line)
            # A fence closes with a line of at least as many of the same characters.
            closing = match.group("fence") if match else ""
            if closing.startswith(fence) and line.strip() == closing:
                fence = None
    if prose:
        output.append(transform("\n".join(prose)))
    return "\n".join(output)


def _after_first_paragraph(doc: str) -> str:
    """The paragraphs of a doc after its summary"""
    parts = doc.strip().split("\n\n", 1)
    return parts[1].strip() if len(parts) > 1 else ""


def _one_line(text: str) -> str:
    """Join a short doc's lines, so that it fits a definition"""
    return " ".join(text.split())


def _link_text(markdown: str) -> str:
    """Replace `[[name]]` links with code, for plain-text descriptions"""
    return re.sub(r"\[\[([A-Za-z_][\w.]*)\]\]", lambda m: _code(m.group(1)), markdown)


def _code(text: str) -> str:
    """Write text as a Markdown code span"""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    padding = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{padding}{text}{padding}{fence}"


def _markup_text(text: str) -> str:
    """Escape the characters of a name that Markdown reads as markup"""
    return re.sub(r"([\\`*_\[\]<>$])", r"\\\1", text)


def _html_text(text: str) -> str:
    """
    Escape text for the content of an HTML element

    Parameters
    ----------
    text
        Text such as a field's type, `std.Option<u8>`.

    Returns
    -------
    :
        The text with `&`, `<` and `>` as character references, so that a type's angle brackets
        show instead of parsing as a tag. Quarto reads the text between tags as Markdown, so
        `[`, `]`, `*`, `_` and `$` are character references too.
    """
    return html.escape(text, quote=False).translate(_MARKDOWN_REFERENCES)


def _yaml_string(text: str) -> str:
    """Quote text as a YAML scalar"""
    # A JSON string is a valid YAML double-quoted scalar.
    return json.dumps(text, ensure_ascii=False)
