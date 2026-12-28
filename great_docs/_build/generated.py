"""
Build steps for generated site files and page data

Write `llms.txt` files, agent skills, a changelog from repository releases, a tags index and page
status badges, with their navbar links and page data. Prepare pages for the WebMCP tools. Warn
if skill installation instructions lack a site URL.
The text export reuses the API documentation that the build has already prepared.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .._cliref import click as cli_click
from .._content import publish
from .._content.user_guide import SIDEBAR_ID
from .._website import changelog as changelog_page
from .._website import page_status
from .._website import tags as page_tags
from .._website.ai_agents import llms_txt as llms_files
from .._website.ai_agents import webmcp_pages as webmcp_page_data
from .._website.ai_agents import webmcp_tools, well_known
from .._website.ai_agents.skills import SkillsWriter
from .steps import Outcome, Skipped

if TYPE_CHECKING:
    from .._cliref.model import CliCommand
    from .._contribution import SidebarItem
    from .._project.layout import Layout
    from .._project.remote import Remote
    from ..config import Config
    from .log import BuildLog
    from .pipeline import Run

__all__ = [
    "changelog",
    "check_site_url",
    "llms_txt",
    "page_statuses",
    "skills",
    "tags",
    "webmcp_pages",
]


def _webmcp_features(run: Run, config: Config) -> set[str]:
    """
    Name the site's features that the WebMCP tools listed in `llms.txt` need

    Configured features remain discoverable when their content is empty. A CLI
    reference counts even if its pages are empty; a changelog counts when the
    project has a repository; and skills count when discovery files are enabled.

    Parameters
    ----------
    run
        The current build, which supplies the project's repository.
    config
        The project's configuration.

    Returns
    -------
    :
        `site` and `api`; `cli` when a CLI reference is configured; `versions` for a versioned
        site; `changelog` when the changelog is enabled and the project has a supported
        repository; and `skills` when skills and their discovery files are enabled.
    """
    features = {"site", "api"}
    if (
        config.cli_enabled
        or config.go_cli_enabled
        or config.rust_cli_enabled
        or config.blood_cli_enabled
    ):
        features.add("cli")
    if config.has_versions:
        features.add("versions")
    if config.changelog_enabled and run.project.repository is not None:
        features.add("changelog")
    if config.skill_enabled and config.skill_well_known:
        features.add("skills")
    return features


def llms_txt(run: Run, config: Config, layout: Layout) -> Outcome:
    """
    Publish `llms.txt` and `llms-full.txt`, from the project or generated

    A file named by `llms_txt.index` or `llms_txt.full` is copied unchanged. Otherwise the
    file is generated: `llms.txt` lists the WebMCP tools when WebMCP is on, and
    `llms-full.txt` includes user guide pages and, when `cli.enabled` is set, Click
    command-line help. Both take API documentation from the reference the build has
    prepared, so they include docstring edits from object and docstring hooks.

    Parameters
    ----------
    run
        Build state containing the package's names and metadata, the prepared API
        reference and the discovered user guide.
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The result line, or a skip reason when the files are disabled, or when the
        project supplies neither and the build has no API reference.

    Raises
    ------
    ValueError
        If a configured file does not exist.
    """
    if not config.llms_txt_enabled:
        return Skipped("llms_txt.enabled is false")
    supplied = llms_files.project_files(config, layout)
    for name, source in supplied.items():
        _ = publish.copy_asset(layout, source, layout.build_dir / name)
        print(f"Copied {source} to {layout.build_dir / name}")
    copied = [f"Copied {name}" for name in supplied]

    reference = run.api_reference
    if reference is None or len(supplied) == 2:
        return "; ".join(copied) if copied else Skipped("no API reference")
    if llms_files.INDEX not in supplied:
        _ = llms_files.write_index(
            layout,
            reference,
            run.project.manifest,
            site_url=config.site_url,
            report=print,
            webmcp_tools=webmcp_tools.site_tools(config, _webmcp_features(run, config)),
            webmcp_js_api=config.webmcp_js_api,
            user_guide=run.user_guide,
            user_guide_output=config.user_guide_output,
            guide_sidebar=_guide_sidebar(run),
            markdown_pages=config.markdown_pages,
            links=llms_files.reference_index(reference, config),
        )
    if llms_files.FULL not in supplied:
        _ = llms_files.write_full(
            layout,
            reference,
            cli=_cli_help(run, config, layout),
            user_guide=run.user_guide,
            report=print,
        )
    created = " + ".join(
        name for name in (llms_files.INDEX, llms_files.FULL) if name not in supplied
    )
    return "; ".join([*copied, f"Created {created}"])


def _guide_sidebar(run: Run) -> tuple[SidebarItem, ...] | None:
    """
    Find the user guide's sidebar entries as the site shows them

    Parameters
    ----------
    run
        The build state, with the sidebars that preparation recorded.

    Returns
    -------
    :
        The entries of the last recorded user guide sidebar, or `None` when there is none.
    """
    sidebars = [
        sidebar
        for contribution in run.contributions
        for sidebar in contribution.sidebars
        if sidebar.id == SIDEBAR_ID
    ]
    return sidebars[-1].contents if sidebars else None


def _cli_help(run: Run, config: Config, layout: Layout) -> CliCommand | None:
    """
    Find the Click command whose help `llms-full.txt` includes

    Parameters
    ----------
    run
        Build state containing the package's names.
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The command, or `None` when `cli.enabled` is off or the command cannot be loaded.
    """
    package_name = run.project.name if config.cli_enabled else None
    module = run.project.importable_name
    if not package_name or not module:
        return None
    try:
        return cli_click.discover(
            module,
            layout.package_root,
            cli_module=config.cli_module,
            cli_name=config.cli_name,
            display_name=package_name,
            report=print,
        )
    except (ImportError, RuntimeError):
        # The CLI reference step reports import and Typer conversion failures.
        # Omit CLI help here so `llms-full.txt` is still written.
        return None


def skills(run: Run, config: Config, layout: Layout) -> Outcome:
    """
    Write the agent skill files and the skills page

    Parameters
    ----------
    run
        The current build, which supplies the package's name and metadata and the API
        reference configuration, and records whether the skills' index was published.
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The result line or skip reason.
    """
    if not config.skill_enabled:
        return Skipped("disabled in config")
    SkillsWriter(
        config, layout, run.project.name, run.project.manifest, run.project.repository
    ).write(run.api_spec)
    index = layout.build_dir / well_known.WELL_KNOWN_ROOT / well_known.INDEX_FILE
    run.has_skills = index.is_file()
    return "Created skill.md"


def check_site_url(run: Run, config: Config, log: BuildLog) -> Outcome:
    """
    Warn when the skills page has no site URL for its install instructions

    Parameters
    ----------
    run
        The current build, which supplies the package's project URLs.
    config
        The project's configuration, which supplies the site URL.
    log
        The build log.

    Returns
    -------
    :
        `None`; the warning belongs to the previous step.
    """
    if not config.skill_enabled:
        return None
    urls = run.project.manifest["urls"]
    if not (config.site_url or urls.get("Documentation", "")):
        log.warn(
            "No site URL found — skills page will show <site-url> placeholders. "
            "Set site_url in great-docs.yml or add a Documentation URL to "
            "[project.urls] in pyproject.toml."
        )
    return None


def changelog(run: Run, config: Config, layout: Layout, *, remote: Remote) -> Outcome:
    """
    Write the changelog page from repository releases and record its navbar link

    Parameters
    ----------
    run
        The current build, which supplies the project's repository and records the
        navbar link.
    config
        The project's configuration.
    layout
        The project's directories.
    remote
        The source of the repository's releases.

    Returns
    -------
    :
        The result line or skip reason.
    """
    if not config.changelog_enabled:
        return Skipped("disabled in config")
    repo = run.project.repository
    if repo is None:
        return Skipped("no repository info")
    contribution = changelog_page.write_page(config, layout, repo, remote, report=print)
    if contribution is None:
        return "No releases found; skipped"
    run.contributions.append(contribution)
    run.has_changelog = True
    return f"Changelog from {repo.label} Releases"


def tags(run: Run, config: Config, layout: Layout) -> Outcome:
    """
    Write the tags index and pill data, and record the navbar link and data to embed

    Parameters
    ----------
    run
        The current build, which records the navbar link and data to embed.
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The result line or skip reason.
    """
    if not config.tags_enabled:
        return Skipped("tags not enabled")
    contribution = page_tags.write(config, layout, report=print)
    if contribution is None:
        return Skipped("no tagged pages found")
    run.contributions.append(contribution)
    return "Tags processed"


def page_statuses(run: Run, config: Config, layout: Layout) -> Outcome:
    """
    Write the page status data and record it for embedding

    Parameters
    ----------
    run
        The current build, which records the page data.
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The result line or skip reason.
    """
    if not config.page_status_enabled:
        return Skipped("page status not enabled")
    contribution = page_status.process(config, layout)
    if contribution is None:
        return Skipped("no pages with status")
    run.contributions.append(contribution)
    return "Status badges processed"


def webmcp_pages(config: Config, layout: Layout) -> Outcome:
    """
    Mark the pages that opt out of WebMCP and write the authored pages' facts

    Parameters
    ----------
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The result line or skip reason.
    """
    if not config.webmcp_enabled:
        return Skipped("WebMCP not enabled")
    facts = webmcp_page_data.prepare(config, layout)
    opted_out = sum(not page.webmcp for page in facts.pages)
    if opted_out:
        return f"WebMCP pages prepared ({opted_out} opted out)"
    return "WebMCP pages prepared"
