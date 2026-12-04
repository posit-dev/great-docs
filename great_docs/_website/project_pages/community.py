"""
Pages copied from a project's contributing guide, code of conduct, roadmap and security policy
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlsplit, urlunsplit

from ..._content import site_root
from ..._source_refs import source_reference_spans
from .. import page_dates
from . import citation, licence

if TYPE_CHECKING:
    from collections.abc import Mapping

    from ..._project.layout import Layout
    from ...config import Config

__all__ = ["Published", "write_pages"]


@dataclass(frozen=True, kw_only=True)
class CommunityPage:
    """A site page copied from a Markdown file in the project"""

    source: str
    """The source file name, such as `CONTRIBUTING.md`"""

    in_github_dir: bool
    """Whether the source file may sit in `.github/` when the project root has none"""

    filename: str
    """The page's file name in the Quarto project"""

    title: str
    """The page title"""

    label_key: str
    """The translation key of the page's link text on the homepage"""


_PAGES = (
    CommunityPage(
        source="CONTRIBUTING.md",
        in_github_dir=True,
        filename="contributing.qmd",
        title="Contributing",
        label_key="contributing_guide",
    ),
    CommunityPage(
        source="CODE_OF_CONDUCT.md",
        in_github_dir=True,
        filename="code-of-conduct.qmd",
        title="Code of Conduct",
        label_key="code_of_conduct",
    ),
    CommunityPage(
        source="ROADMAP.md",
        in_github_dir=False,
        filename="roadmap.qmd",
        title="Roadmap",
        label_key="project_roadmap",
    ),
    CommunityPage(
        source="SECURITY.md",
        in_github_dir=True,
        filename="security.qmd",
        title="Security Policy",
        label_key="security_policy",
    ),
)
"""The community pages, in the order the homepage links them"""


@dataclass(frozen=True, kw_only=True)
class Published:
    """The site's destinations for links to community pages"""

    policies: tuple[CommunityPage, ...]
    """The community Markdown pages, in homepage link order"""

    licence: str | None
    """The licence page filename if published"""

    citation: str | None
    """The citation page filename if published"""


def write_pages(config: Config, layout: Layout, authors: list[dict[str, Any]]) -> Published:
    """
    Publish community Markdown and find the site's community page links

    Use an authored site-root page when it replaces a generated page. Resolve
    repository-relative links to the community pages the site actually publishes.

    Parameters
    ----------
    config
        The Great Docs configuration, including the page generators to run.
    layout
        The package root with the community Markdown files and the build directory
        where community pages publish.
    authors
        The configured authors, with local portrait paths replaced by site URLs.

    Returns
    -------
    :
        The community destinations, including any licence and citation pages.
    """
    authored = {page.stem: page.name for page in site_root.find_pages(config, layout)}
    policy_sources: dict[CommunityPage, Path] = {}
    for page in _PAGES:
        source = layout.package_root / page.source
        if not source.is_file() and page.in_github_dir:
            source = layout.package_root / ".github" / page.source
        if not source.is_file():
            continue
        stem = Path(page.filename).stem
        if (replacement := authored.get(stem)) is not None:
            policy_sources[replace(page, filename=replacement)] = source
        elif site_root.community_page_enabled(config, stem):
            policy_sources[page] = source

    links = {source.resolve(): page.filename for page, source in policy_sources.items()}
    licence_page = _published_filename(config, layout, licence.FILENAME, authored)
    citation_page = _published_filename(config, layout, citation.FILENAME, authored)
    for source_name, output in (
        (licence.SOURCE_FILENAME, licence_page),
        (citation.SOURCE_FILENAME, citation_page),
    ):
        source = layout.package_root / source_name
        if output is not None and source.is_file():
            links[source.resolve()] = output

    for page, source in policy_sources.items():
        if Path(page.filename).stem in authored:
            continue
        text = source.read_text(encoding="utf-8")
        heading, _, body = text.partition("\n")
        if heading.startswith("# "):
            text = body.lstrip()
        text = _rebase_links(text, source.parent, links)
        content = f"""---
title: "{page.title}"
---

{text}
"""
        _ = (layout.build_dir / page.filename).write_text(
            page_dates.add_to_page(content, source, config, authors), encoding="utf-8"
        )
    return Published(policies=tuple(policy_sources), licence=licence_page, citation=citation_page)


def _published_filename(
    config: Config, layout: Layout, generated: str, authored: Mapping[str, str]
) -> str | None:
    """Find an authored or generated project page for a link"""
    stem = Path(generated).stem
    if (replacement := authored.get(stem)) is not None:
        return replacement
    if site_root.community_page_enabled(config, stem) and (layout.build_dir / generated).is_file():
        return generated
    return None


def _rebase_links(text: str, directory: Path, published: Mapping[Path, str]) -> str:
    """Point relative links to community files at their published pages"""
    for start, end in reversed(source_reference_spans(text)):
        try:
            url = urlsplit(text[start:end])
            path = unquote(url.path)
            if url.scheme or url.netloc or not path or path.startswith("/"):
                continue
            destination = published.get((directory / path).resolve())
        except (OSError, RuntimeError, ValueError):
            continue
        if destination is not None:
            # Quarto leaves URLs with queries as written, including their extensions.
            if url.query:
                destination = Path(destination).with_suffix(".html").name
            updated = urlunsplit(("", "", destination, url.query, url.fragment))
            text = text[:start] + updated + text[end:]
    return text
