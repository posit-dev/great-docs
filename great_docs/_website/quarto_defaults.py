"""
Quarto project defaults and settings from `quarto.format.html`

Project defaults set the output directory, render scripts and freeze mode.
HTML defaults merge the user's `quarto.format.html` mapping into `format.html`
and add Great Docs' theme, signature grammar, stylesheets and header includes.
Extension settings register Great Docs' Lua filters and publish the interlinks
inventory.

The user's include entries follow the build's entries. User scripts can read
Great Docs' globals, and user styles can override Great Docs' styles.
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlsplit

from .._build.ownership import RENDER_SCRIPTS_DIR
from .._content import publish
from .._content.naming import is_private_path
from .._interlinks.sphinx_inventory import INVENTORY_FILENAME
from ..config import Config
from . import i18n, quarto_yml

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from .._project.layout import Layout

_FILTERS = ("output-title", "details", "gd-lightbox", "keys", "interlinks")
"""Great Docs' Lua filters, in the order Quarto runs them

`keys` draws `` `Ctrl+P`{.key} `` as key caps before `interlinks` can link the code span.
"""

_INCLUDES = ("include-in-header", "include-before-body", "include-after-body")
"""`format.html` keys whose user entries join the build's entries"""

PATH_KEYS = (
    "theme",
    *_INCLUDES,
    "syntax-definitions",
    "template",
    "template-partials",
    "highlight-style",
    "filters",
)
"""`format.html` keys whose values can name files"""

_PATH_ENTRY_KEYS = ("file", "light", "dark")
"""Keys of mapping entries, under `PATH_KEYS`, whose values can name files"""


def register(
    quarto_config: dict[str, Any], config: Config, layout: Layout, *, no_freeze: bool = False
) -> None:
    """
    Set the output directory, render inputs, scripts and freeze mode

    When the build uses the freeze cache, its restore script runs before
    `pre_render` scripts. The `quarto.project.post-render` scripts run after
    Quarto renders the site.

    Parameters
    ----------
    quarto_config
        Contents of `_quarto.yml`, updated in place. It must have a `project`
        mapping.
    config
        Project configuration.
    layout
        The project's directories.
    no_freeze
        Whether the build executes without a freeze cache.

    Returns
    -------
    :
    """
    project = cast("dict[str, Any]", quarto_config["project"])
    project["output-dir"] = "_site"
    if execute_dir := config.execute_dir:
        project["execute-dir"] = execute_dir

    if is_private_path(Path(config.reference_output)):
        # Quarto's render globs skip underscore directories.
        if project.get("render") is None:
            project["render"] = list(quarto_yml.RENDER_GLOBS)
        render = quarto_yml.entries(project, "render")
        reference = f"{config.reference_output}/"
        if reference not in render:
            render.append(reference)

    if render_excludes := config.render_excludes:
        quarto_yml.add_render_excludes(quarto_config, render_excludes)

    pre_render: list[str] = []
    if not no_freeze and (config.freeze is not None or layout.freeze_dir.is_dir()):
        pre_render.append(f"{RENDER_SCRIPTS_DIR}/restore-freeze.py")
    for script in config.pre_render:
        entry = f"{RENDER_SCRIPTS_DIR}/{Path(script).name}"
        if entry not in pre_render:
            pre_render.append(entry)
    if pre_render:
        project["pre-render"] = pre_render[0] if len(pre_render) == 1 else pre_render

    post_render = [f"{RENDER_SCRIPTS_DIR}/{Path(path).name}" for path in config.post_render]
    if post_render:
        entries = [f'"{entry}"' if " " in entry else entry for entry in post_render]
        project["post-render"] = entries[0] if len(entries) == 1 else entries

    if config.freeze is not None:
        execute = cast("dict[str, Any]", quarto_config.setdefault("execute", {}))
        execute["freeze"] = config.freeze


def register_site(
    quarto_config: dict[str, Any],
    config: Config,
    layout: Layout,
    *,
    report: Callable[[str], None],
) -> None:
    """
    Merge `quarto.format.html` into `format.html` and add Great Docs' HTML defaults

    The user's mapping overrides `format.html` key by key, except that its
    include entries are appended to the existing include lists. Its file paths
    are relative to `great-docs.yml`. Quarto's conventional brand files keep
    their paths in the build so Quarto can discover them.

    Great Docs disables Quarto's code-copy button and lightbox in favour of
    its own scripts, and HTML table processing to preserve styled tables.
    It adds its theme, signature grammar and stylesheets, and appends the
    user's `include_in_header` entries. The user's `tbl-colwidths` and
    any existing heading shift take precedence over the corresponding defaults.

    The Great Docs theme is inserted before the first user stylesheet, or
    after all built-in themes if there are no stylesheets. An existing Great
    Docs theme entry keeps its position. For a mapping with `light` and `dark`
    entries, these placement rules apply to each mode.

    Parameters
    ----------
    quarto_config
        Contents of `_quarto.yml`, updated in place. It must have a
        `format.html` mapping with a `theme`.
    config
        Project configuration.
    layout
        Project directories. Header include files are copied from the source
        directory to `_includes/` in the build directory.
    report
        Callback for messages naming the bibliography files used by the site.

    Returns
    -------
    :

    Raises
    ------
    FileNotFoundError
        If a header include file does not exist.
    """
    for name in ("_brand.yml", "_brand.yaml", "_brand/_brand.yml", "_brand/_brand.yaml"):
        source = layout.source_dir / name
        if source.is_file():
            _ = publish.copy_asset(layout, source, layout.build_dir / name)

    user_html = _user_settings(config, layout)
    settings = {key: value for key, value in user_html.items() if key not in _INCLUDES}
    formats = cast("dict[str, Any]", quarto_config["format"])
    html = Config._merge(formats["html"], settings)  # pyright: ignore[reportPrivateUsage]
    formats["html"] = html
    for key, user_entries in _user_includes(user_html).items():
        entries = quarto_yml.entries(html, key)
        for entry in user_entries:
            if entry not in entries:
                entries.append(entry)

    i18n.register_toc_title(quarto_config, config)

    html["code-copy"] = False
    quarto_config["lightbox"] = False

    # The build directory holds copies of these files under their basenames.
    # Quarto localises the references heading from `lang`. A custom
    # `reference-section-title` would become a paragraph after the heading
    # shift and duplicate Quarto's appendix heading.
    if config.bibliography:
        names = [Path(file).name for file in config.bibliography]
        quarto_config["bibliography"] = names[0] if len(names) == 1 else names
        report(f"Using bibliography: {', '.join(names)}")
    if config.csl:
        quarto_config["csl"] = Path(config.csl).name

    i18n.register_quarto_strings(quarto_config, config)

    # Bootstrap styling would alter tables that already have styles, such as GT tables.
    html["html-table-processing"] = "none"
    # Pandoc can derive column widths from the separator line of long pipe
    # tables. The browser and responsive table script size columns by content.
    if "tbl-colwidths" not in user_html:
        html["tbl-colwidths"] = False
    # Dark mode puts diagrams on a light background, so one theme serves both.
    html["mermaid"] = {"theme": "default"}

    # The `light` and `dark` keys select modes; their values name the themes.
    theme = cast("str | list[Any] | dict[str, Any]", html["theme"])
    if isinstance(theme, dict):
        html["theme"] = {mode: _with_great_docs_theme(entry) for mode, entry in theme.items()}
    else:
        html["theme"] = _with_great_docs_theme(theme)

    grammars = cast("str | list[Any]", html.get("syntax-definitions") or [])
    if isinstance(grammars, str):
        grammars = [grammars]
    if "pythonsignature.xml" not in grammars:
        grammars.append("pythonsignature.xml")
    # Pandoc has no Blood grammar of its own.
    if config.is_blood_project and "blood.xml" not in grammars:
        grammars.append("blood.xml")
    html["syntax-definitions"] = grammars

    if config.css:
        html["css"] = [Path(file).name for file in config.css]

    if "shift-heading-level-by" not in html:
        html["shift-heading-level-by"] = -1

    headers = quarto_yml.includes(quarto_config, "include-in-header")
    for entry in config.include_in_header:
        file = entry.get("file")
        if isinstance(file, str):
            source = layout.source_dir / file
            if not source.is_file():
                raise FileNotFoundError(f"Header include file not found: {source}")
            destination = layout.build_dir / "_includes" / source.name
            _ = publish.copy_asset(layout, source, destination)
            entry = {**entry, "file": destination.relative_to(layout.build_dir).as_posix()}
        if entry not in headers:
            headers.append(entry)


def register_extensions(quarto_config: dict[str, Any], *, has_api_reference: bool) -> None:
    """
    Register Great Docs' Lua filters and publish the interlinks inventory

    Quarto copies the inventory into the rendered site as a resource so
    other projects can link to its documented objects. Only the API reference
    writes an inventory, and Quarto 2 fails a render whose resources are missing.

    Parameters
    ----------
    quarto_config
        Contents of `_quarto.yml`, updated in place.
    has_api_reference
        Whether the site has an API reference, which writes the inventory.

    Returns
    -------
    :
    """
    quarto_yml.entries(quarto_config, "filters").extend(_FILTERS)
    if has_api_reference:
        quarto_yml.add_resources(quarto_config, [INVENTORY_FILENAME])


def register_site_includes(quarto_config: dict[str, Any], config: Config, layout: Layout) -> None:
    """
    Place the user's include entries after the build's entries

    Call this after all other include-list updates. The user's entries retain
    their order in `quarto.format.html`.

    Parameters
    ----------
    quarto_config
        Contents of `_quarto.yml`, updated in place. It must have a
        `format.html` mapping.
    config
        Project configuration.
    layout
        The project's directories.

    Returns
    -------
    :
    """
    html = cast("dict[str, Any]", quarto_config["format"]["html"])
    for key, user_entries in _user_includes(_user_settings(config, layout)).items():
        entries = quarto_yml.entries(html, key)
        entries[:] = [entry for entry in entries if entry not in user_entries] + user_entries


def _user_settings(config: Config, layout: Layout) -> dict[str, Any]:
    """
    Return `quarto.format.html` with its file paths written for the build directory

    Quarto resolves these paths from the directory that holds `_quarto.yml`, and
    the user writes them relative to `great-docs.yml`. A relative path that names
    a file is rewritten to reach that file from the rendered build directory.
    Quarto's built-in filter markers, URLs, absolute paths and values that
    name no file beside the config are left as written, so paths written
    for the build directory keep working.

    Parameters
    ----------
    config
        Project configuration.
    layout
        The project's directories.

    Returns
    -------
    :
        A copy of `quarto.format.html` with relative paths to existing files
        rewritten.
    """
    project_dir = layout.rendered_path(layout.build_dir / "_quarto.yml").parent
    settings = copy.deepcopy(config.quarto_html)
    for path, value in list(file_settings(settings)):
        source = named_file(value, layout.source_dir)
        if source is None:
            continue
        parent: Any = settings
        for key in path[:-1]:
            parent = parent[key]
        parent[path[-1]] = Path(os.path.relpath(source.resolve(), project_dir)).as_posix()
    return settings


def file_settings(html: Mapping[Any, Any]) -> Iterator[tuple[tuple[str | int, ...], str]]:
    """
    Find the strings in a `format.html` mapping that can name files

    Read theme names, include entries, syntax definitions, templates, highlight
    styles and filters. In a filter mapping, only `path` can name a file.
    The bare filter markers `quarto` and `citeproc` keep their special meaning
    even if files of the same names exist.

    Parameters
    ----------
    html
        A `format.html` mapping.

    Returns
    -------
    :
        The key path of each string within `html`, with the string.
    """

    def visit(
        value: Any, path: tuple[str | int, ...]
    ) -> Iterator[tuple[tuple[str | int, ...], str]]:
        filters = path[0] == "filters"
        if isinstance(value, str):
            if not (filters and path[-1] != "path" and value in ("quarto", "citeproc")):
                yield path, value
        elif isinstance(value, list):
            for index, entry in enumerate(cast("list[Any]", value)):
                yield from visit(entry, (*path, index))
        elif isinstance(value, dict):
            path_keys = ("path",) if filters else _PATH_ENTRY_KEYS
            for key, entry in cast("dict[Any, Any]", value).items():
                if key in path_keys:
                    yield from visit(entry, (*path, key))

    for key in PATH_KEYS:
        if key in html:
            yield from visit(html[key], (key,))


def named_file(value: str, source_dir: Path) -> Path | None:
    """
    Locate the file that a `format.html` setting names relative to `great-docs.yml`

    Parameters
    ----------
    value
        A setting that may name a file.
    source_dir
        The directory that holds `great-docs.yml`.

    Returns
    -------
    :
        The file, or `None` when `value` is a URL, an absolute path or anything
        other than a relative path to an existing file.
    """
    url = urlsplit(value)
    if url.scheme or url.netloc or Path(value).is_absolute():
        return None
    source = source_dir / value
    return source if source.is_file() else None


def _user_includes(user_html: dict[str, Any]) -> dict[str, list[Any]]:
    """
    Return the non-null include settings from `quarto.format.html` as lists

    Parameters
    ----------
    user_html
        The user's `quarto.format.html` settings.

    Returns
    -------
    :
        Each include key with a non-null value in `user_html`, mapped to a list of
        its entries.
    """
    includes: dict[str, list[Any]] = {}
    for key in _INCLUDES:
        value: Any = user_html.get(key)
        if value is not None:
            includes[key] = list(cast("list[Any]", value)) if isinstance(value, list) else [value]
    return includes


def _with_great_docs_theme(theme: str | list[Any]) -> str | list[Any]:
    """
    Add Great Docs' theme without moving an existing entry

    Later Quarto theme entries take precedence. User styles override Great Docs,
    which overrides preceding built-in themes.

    Parameters
    ----------
    theme
        A theme name or list shared by both modes, or used by one mode.

    Returns
    -------
    :
        `theme` unchanged if it contains `great-docs.scss`. Otherwise, a new list
        with `great-docs.scss` inserted before the first user stylesheet, or at
        the end if there are no user stylesheets.
    """
    themes = [theme] if isinstance(theme, str) else list(theme)
    if "great-docs.scss" in themes:
        return theme
    files = (i for i, entry in enumerate(themes) if _is_style_file(entry))
    themes.insert(next(files, len(themes)), "great-docs.scss")
    return themes


def _is_style_file(theme: object) -> bool:
    """
    Check whether a theme entry names a `.scss` or `.css` file

    Parameters
    ----------
    theme
        One entry of `format.html.theme`.

    Returns
    -------
    :
        `True` for a string with a `.scss` or `.css` suffix; `False` otherwise.
    """
    return isinstance(theme, str) and Path(theme).suffix in (".scss", ".css")
