"""
A changelog page generated from published repository releases
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from multimark import NodeType, parse
from yaml12 import format_yaml

from .._build import quarto
from .._content.metadata import leading_link_definitions
from .._contribution import Contribution, NavbarLink
from .._translations import translate
from . import page_dates
from .navigation import navbar

if TYPE_CHECKING:
    from collections.abc import Callable

    from .._project.layout import Layout
    from .._project.remote import ReleaseData, Remote
    from .._project.repository import Repository
    from ..config import Config

__all__ = ["FILENAME", "escape_dollar_signs", "linkify_references", "write_page"]

FILENAME = "changelog.qmd"

# A closing fence must use the same character as the opening fence and be at least as long.
# An unclosed fenced block continues to the end of the notes. Inline code spans use equal
# backtick runs and stay within one paragraph.
_CODE = re.compile(
    r"^[ ]{0,3}(?P<backticks>`{3,})[^`\n]*$.*?(?:^[ ]{0,3}(?P=backticks)`*[ \t]*$|\Z)"
    r"|^[ ]{0,3}(?P<tildes>~{3,}).*?$.*?(?:^[ ]{0,3}(?P=tildes)~*[ \t]*$|\Z)"
    r"|(?<!`)(?P<ticks>`+)(?!`)(?:(?!\n[ \t]*\n).)+?(?<!`)(?P=ticks)(?!`)",
    re.MULTILINE | re.DOTALL,
)

_LINK = re.compile(
    r"!?\[(?:\\.|[^\]\\]|\[[^\]]*\])*\]"
    r"(?:\((?:\\.|[^()\\]|\([^()]*\))*\)|\[[^\]]*\])"
    r"|<https?://[^>]+>"
    r"|^[ ]{0,3}\[[^\]]+\]:[^\n]*$",
    re.MULTILINE,
)

# A heading's `#` marks, or the line under the text of a heading that has none
_ATX_MARKS = re.compile(r"[ ]{0,3}#{1,6}(?=[ \t]|$)")
_SETEXT_UNDERLINE = re.compile(r"[ ]{0,3}(?:=+|-+)[ \t]*$")

# A shortcode not already escaped as `{{{< ... >}}}` or `{{</* ... */>}}`
_SHORTCODE = re.compile(r"(?<!\{)\{\{<(?!/\*)(.*?)>\}\}(?!\})", re.DOTALL)

# Text that keeps its `$` as written (code, backslash escapes, TeX math as Pandoc reads it,
# HTML comments and tags, autolinks, link destinations and link reference definitions), or
# else a `$`. Neither kind of math spans a blank line. Inline math opens before a non-space
# character, closes after one and isn't followed by a digit, so `$5 to $10` isn't math.
_DOLLAR = re.compile(
    rf"(?P<keep>{_CODE.pattern}"
    r"|\\."
    r"|\$\$(?:(?!\n[ \t]*\n).)+?\$\$"
    r"|\$(?![\s$])(?:\\.|[^\\$\n]|\n(?![ \t]*\n))*?(?<!\s)\$(?!\d)"
    r"|<!--.*?-->"
    r"|</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>"
    r"|<https?://[^>]+>"
    r"|(?<=\])\((?:\\.|[^()\\]|\([^()]*\))*\)"
    r"|^[ ]{0,3}\[[^\]]+\]:[^\n]*$)"
    r"|\$",
    re.MULTILINE | re.DOTALL,
)


def write_page(
    config: Config,
    layout: Layout,
    repo: Repository,
    remote: Remote,
    *,
    max_releases: int | None = None,
    report: Callable[[str], None],
) -> Contribution | None:
    """
    Write the changelog page from the repository's published releases

    The page lists releases newest first, with one section per release. Each section shows
    its date, a pre-release mark and a link to the release. Repository references in
    the notes become links, note headings move down to nest under the release heading, and
    shortcodes and dollar signs that aren't math in the notes show as written.

    Parameters
    ----------
    config
        The Great Docs configuration.
    layout
        Project directories, including the build directory for `changelog.qmd`.
    repo
        The repository whose releases the page lists.
    remote
        The source of the releases.
    max_releases
        The maximum number of releases to list. If `None`, use `changelog.max_releases`
        from the configuration.
    report
        A callback that receives the line announcing the written page.

    Returns
    -------
    :
        A contribution with a navbar link labelled in the site's language, or `None`
        if the repository has no releases. No page is written in that case.
    """
    if max_releases is None:
        max_releases = config.changelog_max_releases
    releases = remote.repository_releases(repo, max_releases)
    if not releases:
        return None

    toc_title = translate("releases", config.lang)

    # Pin the heading shift so release headings always render at level 1. This keeps the TOC
    # limited to release headings: without it, `toc-depth: 1` could include release-note
    # subsections or list nothing. Release notes are written on the repository host rather than
    # against this site, so the interlinks filter leaves their code spans unlinked.
    front_matter = format_yaml(
        {
            "title": "Changelog",
            page_dates.AUTO_GENERATED: True,
            "body-classes": "gd-changelog-page",
            "gd-autolink": False,
            "toc": True,
            "toc-depth": 1,
            "toc-title": toc_title,
            "shift-heading-level-by": -1,
        }
    )
    lines: list[str] = [
        "---",
        front_matter.rstrip(),
        "---",
        "",
        "This changelog is generated automatically from ",
        f"[{repo.label} Releases]({repo.releases_url}).",
        "",
    ]
    for release in releases:
        lines.extend(_release_lines(release, repo))

    page = layout.build_dir / FILENAME
    _ = page.write_text("\n".join(lines), encoding="utf-8")
    report(f"Created {page}")
    return Contribution(navbar=(NavbarLink(text=navbar.CHANGELOG.label(config), href=FILENAME),))


def _release_lines(release: ReleaseData, repo: Repository) -> list[str]:
    """
    Format the changelog section for one release

    Parameters
    ----------
    release
        The published release's normalised fields.
    repo
        The repository the release belongs to.

    Returns
    -------
    :
        The section's lines: the heading, the date and link line, and the release notes.
    """
    name = release["name"] or release["tag_name"]
    published = release["published_at"][:10] if release["published_at"] else ""

    details: list[str] = []
    if published:
        details.append(f"*{published}*")
    if release["prerelease"]:
        details.append("*(pre-release)*")
    details.append(f"[{repo.label}]({release['html_url']})")

    lines = [f"## {name}  {{.changelog-version}}", "", " · ".join(details), ""]

    # Notes written in the host's web editor can end their lines with CRLF. `_CODE` and
    # `_DOLLAR` find line ends and blank lines by LF alone, so use LF throughout.
    body = re.sub(r"\r\n?", "\n", release.get("body") or "").strip().lstrip("\ufeff")
    if body:
        body = _nest_headings(body)
        body = linkify_references(body, repo)
        # Quarto 2 can't parse a `$` that isn't math. Escape it after linking: linking turns
        # `\\` into `\`, which would undo the escape of the `$` in `\\$`
        body = escape_dollar_signs(body)
        # Notes are written for the repository host, so show their shortcodes as written
        # rather than running them, inside code too
        body = _SHORTCODE.sub(r"{{{<\1>}}}", body)
        lines.extend([body, ""])
    return lines


def _nest_headings(text: str) -> str:
    """
    Move the headings in release notes down to nest under the release's `##` heading

    The notes are parsed as GitHub parses them, so a `#` in code is not a heading. Each
    heading is written with `#` marks after a blank line, since Pandoc, unlike GitHub, reads
    a heading right after a paragraph as text. Headings in lists and quotes are unchanged.

    Parameters
    ----------
    text
        The Markdown text of a release's notes, with LF line ends.

    Returns
    -------
    :
        The notes with their headings nested.
    """
    source = text.split("\n")
    lines = source.copy()
    # Both `#` and `##` nest right under the release, but a `##` after a `#` belongs to it
    shift = 1
    # Text right above a table has no line number: the table's lines include it
    blocks = [block for block in parse(text, extensions=("table",)).children if block.start_line]

    for block, following in zip(blocks, [*blocks[1:], None], strict=False):
        start = block.start_line - 1
        end = following.start_line - 1 if following else len(source)
        if block.type == NodeType.HEADING:
            if marks := _ATX_MARKS.match(source[start]):
                title = source[start][marks.end() :].rstrip(" \t")
                # Pandoc, unlike GitHub, drops the last mark of a title such as `C#`
                title = re.sub(r"(?<![\s#\\])(#*)#$", r"\1\\#", title)
                # Pandoc reads a line of `-` or `=` right below as underlining this one, and
                # `---` after a blank line as the start of metadata
                if start + 1 < len(source) and _SETEXT_UNDERLINE.match(source[start + 1]):
                    below = source[start + 1]
                    lines[start + 1] = "\n***" if below.strip().startswith("---") else f"\n{below}"
            else:
                # Link definitions can come right before the text. Look for them in a few lines
                # first, since the search parses the lines many times.
                size = 20
                while (
                    count := leading_link_definitions(source[start : min(start + size, end)])
                ) > size - 10:
                    size *= 2
                start += count
                underline = next(
                    i for i in range(start + 1, end) if _SETEXT_UNDERLINE.match(source[i])
                )
                title = " " + " ".join(line.strip(" \t") for line in source[start:underline])
                title = re.sub(r"(?<!\\)#$", r"\\#", title)
                lines[start + 1 : underline + 1] = [""] * (underline - start)
            blank = "\n" if start and source[start - 1].strip(" \t") else ""
            if block.heading_level == 1:
                shift = 2
            lines[start] = f"{blank}{'#' * min(block.heading_level + shift, 6)}{title}"
        elif block.type == NodeType.HTML_BLOCK:
            # Pandoc reads headings in HTML, such as `<details>`, that GitHub doesn't
            for i in range(start, end):
                lines[i] = re.sub(r"^(#{2,6})(?=[ \t]|$)", r"\1#", source[i])
    return "\n".join(lines)


def linkify_references(text: str, repo: Repository) -> str:
    """
    Turn repository shorthand references into Markdown links

    Leave existing Markdown links, inline code and fenced code as written. In surrounding text,
    link bare `#123`, `gh issue #123` and `gh pr #123` to issues in the repository,
    `@username` to the same-instance profile, and bare compare URLs to themselves. For
    GitLab, also link `!123` to merge requests. Remove provider-added backslash escapes
    before reference markers, quotes and backslashes in that text.

    Parameters
    ----------
    text
        The Markdown text of a release's notes.
    repo
        The repository the issue numbers refer to.

    Returns
    -------
    :
        The text with references outside code written as Markdown links.
    """
    pieces: list[str] = []
    start = 0
    protected = re.compile(f"(?:{_CODE.pattern})|(?:{_LINK.pattern})", _CODE.flags)
    for code in protected.finditer(text):
        pieces.extend([_linkify_prose(text[start : code.start()], repo), code.group()])
        start = code.end()
    pieces.append(_linkify_prose(text[start:], repo))
    return "".join(pieces)


def _linkify_prose(text: str, repo: Repository) -> str:
    """
    Turn shorthand references outside code and Markdown links into links

    Parameters
    ----------
    text
        Markdown text without code spans or fenced code blocks.
    repo
        The repository the issue numbers refer to.

    Returns
    -------
    :
        The text with each reference written as a Markdown link.
    """
    base = repo.url

    # Remove escapes first. They hide `@` and `#` from the patterns below and break
    # Markdown rendering. Keep the escape of a `#` that isn't a reference, as in `\## Text`,
    # which would become a heading.
    text = re.sub(r"\\([\\@!'\"]|#(?=\d))", r"\1", text)

    # "gh issue #NNN" / "gh pr #NNN" (case-insensitive)
    if repo.provider == "github":
        text = re.sub(r"(?i)\bgh\s+(?:issue|pr)\s+#(\d+)", rf"[#\1]({repo.issues_url}/\1)", text)

    # Bare "#NNN", except as the text of a link made above or inside a URL
    text = re.sub(r"(?<![\w\[/])#(\d+)\b", rf"[#\1]({repo.issues_url}/\1)", text)
    if repo.provider == "gitlab":
        text = re.sub(r"(?<![\w\[/])!(\d+)\b", rf"[!\1]({repo.requests_url}/\1)", text)

    # "@username": 1-39 alphanumerics or inner hyphens; not preceded by a word character or
    # a dot, which excludes email addresses
    username = (
        r"[a-zA-Z0-9_](?:[a-zA-Z0-9_.-]*[a-zA-Z0-9_])?"
        r"(?:/[a-zA-Z0-9_](?:[a-zA-Z0-9_.-]*[a-zA-Z0-9_])?)*"
        if repo.provider == "gitlab"
        else r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,37}[a-zA-Z0-9])?"
    )
    text = re.sub(
        rf"(?<![\w.\[])@({username})",
        lambda match: f"[@{match[1]}]({repo.profile_url(match[1])})",
        text,
    )

    # Not every Markdown renderer links bare compare URLs ("Full Changelog: https://...").
    # Wrap them as links unless they are already linked.
    compare_route = "/-/compare/" if repo.provider == "gitlab" else "/compare/"
    compare_url = re.escape(base + compare_route) + r"[^\s)]+"
    return re.sub(rf"(?<!\[)(?<!\(){compare_url}", lambda m: f"[{m.group(0)}]({m.group(0)})", text)


def escape_dollar_signs(text: str) -> str:
    """
    Escape the dollar signs in release notes that aren't math, for Quarto 2 (experimental)

    Quarto 2 reports a `$` that doesn't open or close math as an error, as in `$1,234.50`
    or `$HOME`, and leaves the page out of the site. Pandoc reads such a `$` as text, as the
    repository host does. Leave code, TeX math such as `$x^2$` or `$$x = 1$$`, escaped
    dollar signs, HTML, autolinks and link destinations as written.

    Parameters
    ----------
    text
        The Markdown text of a release's notes.

    Returns
    -------
    :
        The text with a backslash before each `$` outside math, code, HTML, autolinks and
        link destinations for Quarto 2, or the unchanged text for Quarto 1.
    """
    if "$" not in text or not quarto.is_q2():
        return text
    return _DOLLAR.sub(lambda m: m.group() if m.group("keep") is not None else r"\$", text)
