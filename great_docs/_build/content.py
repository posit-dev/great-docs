"""
Build steps for publishing authored pages and assets

Publish the homepage, user guide, configured sections, custom pages, the pages and files
beside the configuration and project assets into the build directory, with their sidebars,
navbar links and Quarto resources. In blended homepage mode, the first user guide page
becomes the homepage. Map source paths to published paths so
links between pages point to their published destinations.
Plan homepage links to the API reference and the text export from configuration, so
publishing authored pages never runs the API reference extension's `setup`.
"""

from __future__ import annotations

import json
import shutil
from functools import partial
from glob import escape, has_magic
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from .._content import custom_pages as authored_pages
from .._content import homepage as homepage_source
from .._content import notebooks, publish, site_root
from .._content import sections as authored_sections
from .._content import user_guide as authored_guide
from .._content.naming import title_from_name
from .._content.pages import PageMap, output_destination
from .._contribution import Contribution, NavbarLink, Sidebar
from .._website import page_dates, quarto_yml, social_cards, website_overlay
from .._website.ai_agents import llms_txt as llms_files
from .._website.homepage import page as homepage_page
from .._website.navigation import navbar as nav_navbar
from .._website.project_pages import citation, licence, package_info
from . import site
from .facts import source_ref
from .ownership import RENDER_SCRIPTS_DIR
from .steps import Outcome, Skipped, print_warning

if TYPE_CHECKING:
    from .._apiref.spec import ReferenceSpec
    from .._content.user_guide import UserGuide
    from .._project import Project
    from .._project.layout import Layout
    from .._project.remote import Remote
    from .._website.identity import Identity
    from .._website.seo.structured_data import StructuredData
    from ..config import Config
    from .pipeline import Run

__all__ = [
    "assets",
    "custom_pages",
    "homepage",
    "page_map",
    "sections",
    "site_root_files",
    "site_root_pages",
    "user_guide",
]


def page_map(config: Config, layout: Layout, guide: UserGuide | None) -> PageMap:
    """
    Map authored pages to their published paths for this build

    Parameters
    ----------
    config
        The project's configuration.
    layout
        The project's directories.
    guide
        The discovered user guide, or `None` when it has no pages.

    Returns
    -------
    :
        The page map for the current sources and configuration.
    """
    homepage = homepage_source.find(layout)[:1]
    homepage_name = "index.qmd"
    if (
        guide is not None
        and config.homepage == "user_guide"
        and guide["files"][0]["path"].suffix != notebooks.SUFFIX
    ):
        homepage.append(guide["files"][0]["path"])
    elif homepage and homepage[0].name == homepage_source.NOTEBOOK_INDEX:
        homepage_name = homepage_source.NOTEBOOK_INDEX
    return PageMap.make(
        config,
        layout,
        guide,
        homepage,
        homepage_name=homepage_name,
        navbar_sources=website_overlay.navbar_sources(config, layout),
    )


def homepage(
    run: Run,
    config: Config,
    layout: Layout,
    *,
    page_authors: list[dict[str, Any]],
    remote: Remote,
    fallback: bool = False,
) -> None:
    """
    Write project pages and the homepage from authored content or package metadata

    Write licence, citation and package information pages when enabled and their sources are
    available. Recreate `index.qmd` from the project's index page or README, or generate a
    landing page from package metadata. A notebook homepage keeps its native format.
    With `homepage: user_guide`, leave the homepage to the user guide step unless
    `fallback` is `True`.

    Decide from the API reference configuration whether the homepage links to the
    reference and the text export. Object and docstring hooks run later, when the
    reference is generated.

    Parameters
    ----------
    run
        The current build, including the package name and metadata, discovered user guide
        and API reference availability and configuration for homepage links.
    config
        The project's configuration.
    layout
        The project's directories.
    page_authors
        The site's authors, added to the written pages.
    remote
        The source of PyPI release dates for the package information page.
    fallback
        Whether to write a homepage from authored content or package metadata even with
        `homepage: user_guide`. Use when no guide pages can supply the homepage.

    Returns
    -------
    :
    """
    metadata = run.project.manifest

    _ = licence.write_page(config, layout, metadata["license"], page_authors, report=print)
    citation_ref = (
        source_ref(config, layout.package_root, warn=print_warning)
        if config.show_citation
        and run.project.repository is not None
        and (layout.package_root / citation.SOURCE_FILENAME).is_file()
        else "main"
    )
    _ = citation.write_page(
        config,
        layout,
        run.project.name,
        page_authors,
        repository=run.project.repository,
        ref=citation_ref,
        report=print,
    )
    _ = package_info.write_page(config, layout, metadata, remote, report=print)

    if config.homepage == "user_guide" and not fallback:
        return

    guide = run.user_guide
    pages = page_map(config, layout, guide)
    if pages.homepage.name == homepage_source.NOTEBOOK_INDEX:
        _ = publish.page(
            layout.source_dir / homepage_source.NOTEBOOK_INDEX,
            pages.homepage,
            layout=layout,
            pages=pages,
            add_dates=partial(page_dates.add_to_page, config=config, authors=page_authors),
            strip_prefix=False,
            show_breadcrumbs=True,
        )
        return
    _ = homepage_page.write_readme(
        config,
        layout,
        metadata=metadata,
        repository=run.project.repository,
        package_name=run.project.name,
        pages=pages,
        page_authors=page_authors,
        has_api_reference=run.api_spec is not None,
        user_guide_entry=lambda: (
            authored_guide.entry(guide, output=config.user_guide_output) if guide else None
        ),
        llms_txt=llms_files.published(config, run.api_spec),
        report=print,
    )


def user_guide(
    run: Run,
    config: Config,
    layout: Layout,
    *,
    page_authors: list[dict[str, Any]],
    remote: Remote,
) -> Outcome:
    """
    Publish the user guide and record its sidebar and navbar link

    With `homepage: user_guide`, publish the guide's first page as the homepage. In that mode,
    warn and fall back to the project's index page, README or generated landing page if the
    guide has no pages or starts with a notebook.

    Parameters
    ----------
    run
        The current build, which holds the discovered user guide and the project's name,
        metadata and API reference configuration for a blended homepage, and records the
        guide's navigation.
    config
        The project's configuration.
    layout
        The project's directories.
    page_authors
        The site's authors, added to published pages.
    remote
        The source of PyPI release dates for the package information page when writing the
        fallback homepage and project pages.

    Returns
    -------
    :
        The result line or skip reason.
    """
    guide = run.user_guide
    if not guide:
        if config.homepage == "user_guide":
            print(
                "   ⚠️  homepage: user_guide is set but no user guide pages found; "
                "falling back to index mode"
            )
            homepage(run, config, layout, page_authors=page_authors, remote=remote, fallback=True)
        return Skipped("no user guide found")

    print("\n📖 Processing User Guide...")

    if guide.get("explicit", False):
        print("   Using explicit section ordering from great-docs.yml")

    print(f"   Found {len(guide['files'])} page(s)")

    blend_homepage = config.homepage == "user_guide"
    if blend_homepage and guide["files"][0]["path"].suffix == notebooks.SUFFIX:
        print_warning(
            "homepage: user_guide needs a Markdown page first. "
            "Using the project's homepage and publishing the notebook in the guide"
        )
        homepage(run, config, layout, page_authors=page_authors, remote=remote, fallback=True)
        blend_homepage = False

    copied_files, resources = _publish_guide_pages(config, layout, guide, page_authors=page_authors)
    print(f"   Copied {len(copied_files)} file(s) to {config.user_guide_output}/")

    blended_first_page = None
    if blend_homepage:
        blended_first_page = _promote_first_page(
            config,
            layout,
            run.project,
            guide,
            page_authors=page_authors,
            api_spec=run.api_spec,
        )

    run.contributions.append(_guide_navigation(config, guide, blended_first_page))
    if resources:
        run.contributions.append(Contribution(resources=tuple(resources)))

    if guide["sections"]:
        print(f"   Sections: {', '.join(guide['sections'])}")

    print("✅ User Guide configured")
    return "User Guide configured"


def _publish_guide_pages(
    config: Config,
    layout: Layout,
    guide: UserGuide,
    *,
    page_authors: list[dict[str, Any]],
) -> tuple[list[str], list[str]]:
    """
    Publish the user guide's pages, asset directories and directory metadata

    Parameters
    ----------
    config
        The project's configuration.
    layout
        The project's directories.
    guide
        The user guide.
    page_authors
        The site's authors, added to published pages.

    Returns
    -------
    :
        The copied pages in reading order, and resource paths for assets beside notebooks.
        Both are relative to the build directory.
    """
    source_dir = guide["source_dir"]
    target_dir = output_destination(layout, config.user_guide_output)
    strip_prefix = not guide.get("explicit", False)
    add_dates = partial(page_dates.add_to_page, config=config, authors=page_authors)
    pages = page_map(config, layout, guide)
    resources = publish.copy_asset_dirs(
        layout,
        source_dir,
        target_dir,
        strip_prefix=strip_prefix,
        pages=(page["path"] for page in guide["files"]),
        build_files=pages.build_files,
    )
    copied_files = authored_guide.copy_pages(
        guide,
        target_dir,
        layout=layout,
        pages=pages,
        add_dates=add_dates,
        show_breadcrumbs=config.show_breadcrumbs,
    )

    publish.copy_directory_metadata(
        layout,
        (page["path"] for page in guide["files"]),
        source_dir,
        target_dir,
        strip_prefix=strip_prefix,
        report=print_warning,
    )

    return copied_files, resources


def _promote_first_page(
    config: Config,
    layout: Layout,
    project: Project,
    guide: UserGuide,
    *,
    page_authors: list[dict[str, Any]],
    api_spec: ReferenceSpec | None,
) -> str | None:
    """
    Promote the first user guide page to `index.qmd` in blended homepage mode

    Remove the original page from the guide's directory after writing the homepage.

    Parameters
    ----------
    config
        The project's configuration.
    layout
        The project's directories.
    project
        The project's name and metadata for the homepage.
    guide
        The user guide.
    page_authors
        The site's authors, added to the homepage.
    api_spec
        The API reference configuration, which decides whether the homepage links to
        generated `llms.txt` files, or `None` for a site without an API reference.

    Returns
    -------
    :
        The promoted page's former path in the guide, or `None` when no page was
        promoted.
    """
    if not guide["files"]:
        return None

    dest_rel = authored_guide.published(guide, guide["files"][0])
    first_ug_path = layout.build_dir / config.user_guide_output / dest_rel

    if not first_ug_path.exists():
        print(f"   ⚠️  First UG page '{first_ug_path}' not found for blended homepage")
        return None

    _ = homepage_page.write_blended(
        config,
        layout,
        first_ug_path.read_text(encoding="utf-8"),
        metadata=project.manifest,
        repository=project.repository,
        package_name=project.name,
        pages=page_map(config, layout, guide),
        page_authors=page_authors,
        llms_txt=llms_files.published(config, api_spec),
    )

    first_ug_path.unlink()

    print("   📄 Blended homepage: first UG page → index.qmd")
    return first_ug_path.relative_to(layout.build_dir).as_posix()


def _guide_navigation(
    config: Config, guide: UserGuide, blended_first_page: str | None = None
) -> Contribution:
    """
    Make the user guide's sidebar and navbar link

    Parameters
    ----------
    config
        The project's configuration.
    guide
        The user guide.
    blended_first_page
        The promoted page's former path in the guide, or `None` when no page was
        promoted.

    Returns
    -------
    :
        The sidebar and, unless the guide's first page became the homepage, a navbar
        link to that page.
    """
    output = config.user_guide_output
    sidebar = authored_guide.sidebar(guide, output=output)

    # The sidebar must link to the homepage after the first guide page moves there.
    if blended_first_page:
        authored_guide.link_homepage(sidebar, blended_first_page)

    # In blended mode, the homepage replaces the guide's navbar link.
    navbar: tuple[NavbarLink, ...] = ()
    if not blended_first_page:
        label = nav_navbar.USER_GUIDE.label(config)
        navbar = (NavbarLink(label, authored_guide.entry(guide, output=output), kind="user_guide"),)
    return Contribution(navbar=navbar, sidebars=(_sidebar(sidebar),))


def _sidebar(entry: dict[str, Any]) -> Sidebar:
    """
    Make a sidebar from a `website.sidebar` entry

    Parameters
    ----------
    entry
        The entry, with its `id`, optional `title` and `contents`.

    Returns
    -------
    :
        The sidebar.
    """
    return Sidebar(entry["id"], entry.get("title"), tuple(entry["contents"]))


def sections(
    run: Run,
    config: Config,
    layout: Layout,
    *,
    page_authors: list[dict[str, Any]],
) -> Outcome:
    """
    Publish the configured sections and record their sidebars and navbar links

    Parameters
    ----------
    run
        The current build, which holds the discovered user guide for rewriting links and
        records the sections' navigation.
    config
        The project's configuration.
    layout
        The project's directories.
    page_authors
        The site's authors, added to published pages.

    Returns
    -------
    :
        The result line or skip reason.
    """
    if not config.sections:
        return Skipped("no sections configured")
    found = authored_sections.read(config, layout, report=print_warning)
    if not found:
        return "No sections to process"

    section_ids = {section.sidebar_id for section in found}
    generated_ids = {
        sidebar.id for contribution in run.contributions for sidebar in contribution.sidebars
    }
    # An API sidebar keeps its ID for overlays even when its pages publish elsewhere.
    reference_section_id = "reference"
    if run.api_spec is not None and "reference" in section_ids & generated_ids:
        reserved_ids = section_ids | generated_ids
        for entry in quarto_yml.entries(dict(config.quarto_website), "sidebar"):
            if isinstance(entry, dict):
                sidebar_id = cast("dict[str, object]", entry).get("id")
                if isinstance(sidebar_id, str):
                    reserved_ids.add(sidebar_id)
        reference_section_id = "reference-section"
        suffix = 2
        while reference_section_id in reserved_ids:
            reference_section_id = f"reference-section-{suffix}"
            suffix += 1

    pages = page_map(config, layout, run.user_guide)
    add_dates = partial(page_dates.add_to_page, config=config, authors=page_authors)
    for section in found:
        section.destination.mkdir(parents=True, exist_ok=True)
        resources = publish.copy_asset_dirs(
            layout,
            section.source,
            section.destination,
            strip_prefix=section.strip_prefix,
            pages=section.files,
            build_files=pages.build_files,
        )

        published = authored_sections.publish(
            section, config=config, layout=layout, pages=pages, add_dates=add_dates
        )
        if not section.blog:
            publish.copy_directory_metadata(
                layout,
                section.files,
                section.source,
                section.destination,
                strip_prefix=section.strip_prefix,
                report=print_warning,
            )

        link = published.navbar
        sidebar = published.sidebar
        if sidebar is not None and sidebar["id"] == "reference":
            sidebar = {**sidebar, "id": reference_section_id}
        run.contributions.append(
            Contribution(
                navbar=(
                    NavbarLink(link.text, link.href, kind="authored", after=published.navbar_after),
                ),
                sidebars=(_sidebar(sidebar),) if sidebar is not None else (),
                resources=tuple(resources),
            )
        )

        label = "📰" if section.blog else "📂"
        print(f"   {label} {section.title}: {len(published.pages)} post(s) from {section.dir}/")

    return f"{len(found)} section(s) processed"


def custom_pages(
    run: Run,
    config: Config,
    layout: Layout,
    *,
    page_authors: list[dict[str, Any]],
    identity: Identity,
    structured_data: StructuredData | None,
    default_description: str | None,
) -> Outcome:
    """
    Publish custom pages and record their navbar links, resources and render exclusions

    Parameters
    ----------
    run
        The current build, which holds the discovered user guide for rewriting links and
        records the pages' navbar links, resources and render exclusions.
    config
        The project's configuration.
    layout
        The project's directories.
    page_authors
        The site's authors, added to published pages.
    identity
        The site's name and addresses for the `<head>` of raw HTML pages.
    structured_data
        The site's structured data for raw HTML pages, or `None` to omit it.
    default_description
        The search description for raw HTML pages without their own, or `None` for no default.

    Returns
    -------
    :
        The result line or skip reason.
    """
    report = print_warning
    sources = authored_pages.find_sources(config, layout, report=report)
    if not sources:
        return Skipped("no custom pages")

    head = authored_pages.RawPageHead(
        base_url=identity.base_url,
        card_image_url=(
            social_cards.publish_image(config, layout, identity.base_url, report=report)
            if config.social_cards_enabled
            else None
        ),
        structured_data=structured_data,
        site_name=identity.name,
        default_description=default_description,
    )
    published = authored_pages.publish(
        sources,
        config=config,
        layout=layout,
        pages=page_map(config, layout, run.user_guide),
        head=head,
        add_dates=partial(page_dates.add_to_page, config=config, authors=page_authors),
        report=report,
    )
    run.contributions.append(
        Contribution(
            navbar=tuple(
                NavbarLink(link.text, link.href, kind="authored", after=after)
                for link, after in published.navbar
            ),
            resources=tuple(published.resources),
            render_excludes=tuple(published.render_excludes),
        )
    )
    if not published.pages:
        return Skipped("no custom pages")
    return f"{published.pages} custom page(s)"


def site_root_pages(
    run: Run,
    config: Config,
    layout: Layout,
    *,
    page_authors: list[dict[str, Any]],
) -> Outcome:
    """
    Publish root pages and nested navbar targets

    A page replaces the project page with the same stem, such as the one generated from
    `CONTRIBUTING.md`, so links to the project page open the author's page. A page gains
    a navbar link when its front matter asks for one, except `404.qmd`. Warn when
    `404.qmd` publishes without a `site_url`, because Quarto then writes links on it
    that break at any address below the site root.

    The navbar can also point to nested Markdown pages or notebooks that no
    section publishes. Write those pages at their source paths.

    Parameters
    ----------
    run
        The current build, which holds the discovered user guide for rewriting links and
        the site's address, and records the navbar links.
    config
        The project's configuration.
    layout
        The project's directories.
    page_authors
        The site's authors, added to published pages.

    Returns
    -------
    :
        The result line or skip reason.
    """
    config_name = layout.config_path.name
    for pattern in site_root.unmatched_page_patterns(config, layout):
        print_warning(f"site_root.pages: {pattern} matches no page beside {config_name}")
    found = site_root.find_pages(config, layout)
    pages = page_map(config, layout, run.user_guide)
    if not found and not pages.navbar:
        return Skipped("no pages beside the configuration")

    add_dates = partial(page_dates.add_to_page, config=config, authors=page_authors)
    if pages.navbar:
        generated = site_root.generated_names(config, layout)
        outputs: set[str] = set()
        for source, destination in pages.navbar.items():
            relative = destination.with_suffix(".html").relative_to(layout.build_dir).as_posix()
            if (
                site_root.find_generated(relative, generated) is not None
                or relative in outputs
                or destination.exists()
            ):
                raise ValueError(
                    f"Navbar target {source.relative_to(layout.source_dir.resolve())} "
                    f"conflicts with another page at {relative}"
                )
            _ = publish.page(
                source,
                destination,
                layout=layout,
                pages=pages,
                add_dates=add_dates,
                strip_prefix=False,
                show_breadcrumbs=True,
            )
            outputs.add(relative)
        print(f"   📄 Published {len(pages.navbar)} page(s) linked from the navbar")
    if not found:
        return f"{len(pages.navbar)} page(s) linked from the navbar"

    navbar: list[NavbarLink] = []
    for source in found:
        replaced = site_root.remove_generated_page(layout, source)
        if replaced is not None:
            message = (
                f"Using {source.name} beside {config_name} in place of the generated "
                f"{replaced.name}"
            )
            switch = site_root.generator_off_switch(source)
            if switch is None:
                print(f"   {message}")
            else:
                print_warning(f"{message}; set `{switch}` in {config_name} to stop generating it")
        destination = layout.build_dir / source.name
        original = source.resolve()
        # A linked repository page still refers to its neighbours at the package root.
        if original == layout.package_root / source.name:
            source = original
        front_matter = publish.page(
            source,
            destination,
            layout=layout,
            pages=pages,
            add_dates=add_dates,
            strip_prefix=False,
            show_breadcrumbs=True,
        )
        if source.suffix != notebooks.SUFFIX:
            content = destination.read_text(encoding="utf-8")
            stripped = site_root.strip_navbar_options(content)
            if stripped != content:
                _ = destination.write_text(stripped, encoding="utf-8")

        if source.stem == site_root.NOT_FOUND_PAGE:
            if not run.identity.url:
                print_warning(
                    f"{source.name} publishes without site_url, so its links break when a "
                    f"host serves it below the site root; set site_url in {config_name}"
                )
            continue
        title = front_matter.string("title") or title_from_name(source.stem)
        link = authored_pages.navbar_link(front_matter, title, source.name)
        if link is not None:
            text_link, after = link
            navbar.append(NavbarLink(text_link.text, text_link.href, kind="authored", after=after))

    run.contributions.append(Contribution(navbar=tuple(navbar)))
    print(f"   📄 Published {len(found)} page(s) beside {config_name}")
    return f"{len(found)} page(s) beside the configuration"


def site_root_files(run: Run, config: Config, layout: Layout) -> Outcome:
    """
    Stage the files listed beside the configuration

    Add public files to `project.resources`. Keep unmatched public entries so a
    `pre_render` script can create the files they name. Keep execution inputs out of the
    published tree even when Quarto copies a linked file.

    Parameters
    ----------
    run
        The current build, whose Quarto configuration is changed in place.
    config
        The project's configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        The result line or skip reason.

    Raises
    ------
    ValueError
        If a listed file would replace a different file the build already wrote, or an
        entry names a directory.
    """
    files = site_root.select_files(config, layout)
    for path, source in files.copy_sources.items():
        try:
            _ = publish.copy_asset(layout, layout.source_dir / source, layout.build_dir / path)
        except ValueError as error:
            raise ValueError(
                f"Cannot publish {path} from site_root.files: the build already wrote a "
                "different file there. Remove it from the list or rename the file"
            ) from error
    private = site_root.build_files(config, layout)
    if private:
        _stage_build_files(run, layout, private)
    paths = files.resources
    if not paths:
        return f"{len(private)} file(s) staged for execution" if private else Skipped("no files")
    # Quarto searches at every depth unless the resource path starts with `/`.
    resources = [f"/{path}" for path in paths]
    # Quarto's resource globs also match private directories.
    if any(has_magic(path) for path in paths):
        resources.append(f"!/{RENDER_SCRIPTS_DIR}/**")
    quarto_yml.apply(
        run.quarto_config,
        Contribution(resources=tuple(resources), render_excludes=tuple(files.render_excludes)),
        config,
    )
    return f"{len(paths)} file(s) published at the site root"


def _stage_build_files(run: Run, layout: Layout, paths: list[str]) -> None:
    """
    Stage execution inputs and omit their copies after Quarto renders the site
    """
    for path in paths:
        try:
            _ = publish.copy_asset(layout, layout.source_dir / path, layout.build_dir / path)
        except ValueError as error:
            raise ValueError(f"Cannot stage {path} from site_root.build_files: {error}") from error
    scripts = layout.build_dir / RENDER_SCRIPTS_DIR
    scripts.mkdir(exist_ok=True)
    hook = scripts / "omit-build-files.py"
    manifest = hook.with_suffix(".json")
    if hook.exists() or manifest.exists():
        raise ValueError(f"Cannot reserve {hook.name} for site_root.build_files")
    _ = shutil.copy2(Path(__file__).parent.parent / "assets" / hook.name, hook)
    _ = manifest.write_text(json.dumps(paths), encoding="utf-8")

    project = cast("dict[str, Any]", run.quarto_config["project"])
    quarto_yml.entries(project, "post-render").append(f"{RENDER_SCRIPTS_DIR}/{hook.name}")
    if inputs := site_root.render_inputs(paths):
        quarto_yml.add_render_excludes(run.quarto_config, map(escape, inputs))


def assets(run: Run, config: Config, layout: Layout, *, remote: Remote) -> Outcome:
    """
    Copy project assets and merge site settings into the build's Quarto configuration

    Merge settings even without an `assets/` directory so the configuration includes
    navigation and resources recorded by earlier build steps. Pages refer to copied assets
    under `assets/`.

    Parameters
    ----------
    run
        The current build, whose Quarto configuration is changed in place.
    config
        The project's configuration.
    layout
        The project's directories.
    remote
        The source of repository data for the Quarto configuration.

    Returns
    -------
    :
        The result line or skip reason.
    """
    source_assets = layout.source_dir / "assets"
    copied = source_assets.is_dir()
    if copied:
        dest_assets = layout.build_dir / "assets"
        # Replace the directory so files removed from the source do not survive a rebuild.
        if dest_assets.exists():
            shutil.rmtree(dest_assets)
        _ = shutil.copytree(source_assets, dest_assets)
        file_count = sum(1 for path in dest_assets.rglob("*") if path.is_file())
        print(f"\n📦 Copied {file_count} asset file(s) to great-docs/assets/")

    site.update_quarto_config(run, config, layout, remote=remote)
    if not copied:
        return Skipped("no assets directory")
    return "Assets copied"
