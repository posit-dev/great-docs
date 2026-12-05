"""
Build API reference section descriptions
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import closing
from typing import TYPE_CHECKING, Any, cast

from .._contribution import Contribution, NavbarLink, Sidebar

if TYPE_CHECKING:
    from collections.abc import Iterator

    from .._apiref.api_reference import APIReference
    from .._apiref.spec import ReferenceSpec
    from ..config import Config
    from .discovery import Categories


def _configured_entry(item: dict[str, Any], *, dynamic: bool | None) -> str | dict[str, Any]:
    """
    Translate an authored entry to the reference options it supplies
    """
    if "inline_methods" in item:
        raise ValueError(
            "Per-entry `inline_methods` is unsupported. Use `members_on_same_page` "
            "to choose member placement."
        )
    if "children" in item:
        raise ValueError(
            "`children` is no longer supported. Set `members_on_same_page: false` "
            "to give each member a page, or use `members` to select which members to document."
        )
    name = item["name"]
    options = ("members_on_same_page", "include_empty", "dynamic", "signature_name", "package")
    if unsupported := item.keys() - {"name", "members", "include_inherited", *options}:
        keys = ", ".join(sorted(map(str, unsupported)))
        raise ValueError(f"Unsupported options for reference entry `{name}`: {keys}.")
    members = item.get("members", True)
    entry: dict[str, Any] = {"name": name}
    if members is False:
        entry["members"] = []
    elif isinstance(members, list):
        entry["members"] = members
    if members is not False and item.get("include_inherited") is not None:
        entry["include_inherited"] = item["include_inherited"]
    for key in ("members_on_same_page", "include_empty"):
        if key in item and not isinstance(item[key], bool):
            raise ValueError(f"Per-entry `{key}` must be true or false.")
    entry.update({key: item[key] for key in options if key in item})
    if dynamic is not None and entry.get("dynamic") is None:
        entry["dynamic"] = dynamic
    return entry if len(entry) > 1 else name


def configured_objects(contents: Sequence[object]) -> Iterator[object]:
    """List object entries in a section, including those on its named pages"""
    for entry in contents:
        item = cast("dict[str, object]", entry) if isinstance(entry, dict) else {}
        if item.get("kind") == "page":
            items = item.get("contents")
            if isinstance(items, list):
                yield from cast("list[object]", items)
        else:
            yield entry


def _configured_page(page: dict[str, Any], *, dynamic: bool | None) -> dict[str, Any]:
    """Apply the normal object options to the entries on an authored page"""
    contents = page.get("contents")
    if not isinstance(contents, list):
        return page
    objects: list[object] = []
    for entry in cast("list[object]", contents):
        value: object = entry
        if isinstance(entry, str):
            value = _configured_entry({"name": entry}, dynamic=dynamic)
        elif isinstance(entry, dict):
            item = cast("dict[str, Any]", entry)
            if item.get("name") and item.get("kind", "object") == "object":
                value = _configured_entry(
                    {key: val for key, val in item.items() if key != "kind"},
                    dynamic=dynamic,
                )
        objects.append(value)
    return {**page, "contents": objects}


def from_reference_config(
    reference_config: Sequence[object] | None,
    *,
    module_members: dict[str, list[str]] | None = None,
) -> list[dict[str, Any]] | None:
    """
    Build API sections from explicit configuration

    A heading with a description can stand alone on the reference index. Keep
    configured names when discovery does not provide members for them.

    Parameters
    ----------
    reference_config
        The reference configuration from `great-docs.yml`.
    module_members
        The names that replace a module entry, when its exports were discovered.

    Returns
    -------
    :
        Sections in their configured order, or `None` when none have content.
    """
    if not reference_config:
        return None

    module_members = module_members or {}
    sections: list[dict[str, Any]] = []

    for section_config in reference_config:
        if not isinstance(section_config, dict):
            continue
        section_config = cast("dict[str, Any]", section_config)
        title = section_config.get("title")
        subtitle = section_config.get("subtitle")
        desc = section_config.get("desc", "")
        dynamic = cast("bool | None", section_config.get("dynamic"))
        contents_config: list[object] = section_config.get("contents") or []

        section_contents: list[Any] = []

        for item in contents_config:
            if isinstance(item, str):
                section_contents.extend(
                    _configured_entry({"name": name}, dynamic=dynamic)
                    for name in module_members.get(item, [item])
                )
            elif isinstance(item, dict):
                item = cast("dict[str, Any]", item)
                if item.get("kind") == "page":
                    section_contents.append(_configured_page(item, dynamic=dynamic))
                    continue
                name = item.get("name", "")
                if not name:
                    continue

                section_contents.append(_configured_entry(item, dynamic=dynamic))

        has_description = isinstance(desc, str) and bool(desc.strip())
        if section_contents or (not contents_config and (title or subtitle) and has_description):
            sections.append(
                {
                    **(
                        {"subtitle": subtitle}
                        if subtitle is not None
                        else {"title": title or "Untitled"}
                    ),
                    **(
                        {"package": section_config["package"]}
                        if "package" in section_config
                        else {}
                    ),
                    "desc": desc,
                    "contents": section_contents,
                }
            )

    return sections if sections else None


def from_categories(config: Config, categories: Categories) -> list[dict[str, Any]] | None:
    """
    Build sections from discovered export categories
    """
    sections: list[dict[str, Any]] = []

    from .._translations import translate

    lang = config.lang

    def _t(key: str, fallback: str) -> str:
        return translate(key, lang) if lang != "en" else fallback

    def _make_class_section(title: str, desc: str, class_names: list[str]) -> list[dict[str, Any]]:
        """
        Keep documented classes in their API reference category
        """
        if not class_names:
            return []
        return [{"title": title, "desc": desc, "contents": list(class_names)}]

    sections.extend(
        _make_class_section(
            _t("classes", "Classes"),
            _t("core_classes_desc", "Core classes"),
            categories["classes"],
        )
    )
    sections.extend(
        _make_class_section(
            _t("dataclasses", "Dataclasses"),
            _t("data_classes_desc", "Data-holding classes"),
            categories["dataclasses"],
        )
    )
    sections.extend(
        _make_class_section(
            _t("abstract_classes", "Abstract Classes"),
            _t("abstract_classes_desc", "Abstract base classes"),
            categories["abstract_classes"],
        )
    )
    sections.extend(
        _make_class_section(
            _t("protocols", "Protocols"),
            _t("protocols_desc", "Structural typing protocols"),
            categories["protocols"],
        )
    )

    if categories["enums"]:
        sections.append(
            {
                "title": _t("enumerations", "Enumerations"),
                "desc": _t("enum_types_desc", "Enum types"),
                "contents": categories["enums"],
            }
        )
    if categories["exceptions"]:
        sections.append(
            {
                "title": _t("exceptions", "Exceptions"),
                "desc": _t("exception_classes_desc", "Exception classes"),
                "contents": categories["exceptions"],
            }
        )
    if categories["namedtuples"]:
        sections.append(
            {
                "title": _t("named_tuples", "Named Tuples"),
                "desc": _t("namedtuple_types_desc", "NamedTuple types"),
                "contents": categories["namedtuples"],
            }
        )
    if categories["typeddicts"]:
        sections.append(
            {
                "title": _t("typed_dicts", "Typed Dicts"),
                "desc": _t("typeddict_types_desc", "TypedDict types"),
                "contents": categories["typeddicts"],
            }
        )

    if categories["functions"]:
        sections.append(
            {
                "title": _t("functions", "Functions"),
                "desc": _t("public_functions_desc", "Public functions"),
                "contents": categories["functions"],
            }
        )

    if categories["async_functions"]:
        sections.append(
            {
                "title": _t("async_functions", "Async Functions"),
                "desc": _t("async_functions_desc", "Asynchronous functions"),
                "contents": categories["async_functions"],
            }
        )

    if categories["constants"]:
        sections.append(
            {
                "title": _t("constants", "Constants"),
                "desc": _t("constants_desc", "Module-level constants and data"),
                "contents": categories["constants"],
            }
        )

    if categories["type_aliases"]:
        sections.append(
            {
                "title": _t("type_aliases", "Type Aliases"),
                "desc": _t("type_alias_desc", "Type alias definitions"),
                "contents": categories["type_aliases"],
            }
        )

    if categories["other"]:
        sections.append(
            {
                "title": _t("other", "Other"),
                "desc": _t("additional_exports_desc", "Additional exports"),
                "contents": categories["other"],
            }
        )

    return sections if sections else None


def from_explicit_config(
    reference_config: Sequence[object], categories: Categories
) -> list[dict[str, Any]] | None:
    """
    Build sections from explicit reference entries and discovered categories
    """
    # A configured module name expands to the exports discovered within it.
    _MEMBER_CATS = [
        "classes",
        "dataclasses",
        "abstract_classes",
        "protocols",
        "enums",
        "exceptions",
        "namedtuples",
        "typeddicts",
        "functions",
        "async_functions",
        "constants",
        "type_aliases",
        "other",
    ]
    module_members: dict[str, list[str]] = {}
    for cat_key in _MEMBER_CATS:
        for qualified in categories.get(cat_key, []):
            if "." in qualified:
                mod_prefix = qualified.split(".")[0]
                module_members.setdefault(mod_prefix, []).append(qualified)

    return from_reference_config(reference_config, module_members=module_members)


def sidebar(config: Config, spec: ReferenceSpec) -> Sidebar:
    """
    Make the API reference sidebar

    The sidebar has no title. It lists the reference index first, then groups links to
    generated object pages by API reference section. A function or method entry shows
    `()` after its name when the configuration turns that on for the sidebar.

    Parameters
    ----------
    config
        The project's configuration, which sets the reference directory and the language
        of the index link.
    spec
        The package and sections to list in the sidebar.

    Returns
    -------
    :
        The sidebar, with `reference` as its `id`.
    """
    import griffe as gf

    from .._apiref import APIReference, SpecObject
    from .._apiref.spec import SpecPage
    from .._translations import translate

    directory = config.reference_output
    contents: list[dict[str, Any]] = [
        {"text": translate("api_index", config.lang), "href": f"{directory}/index.qmd"}
    ]
    with closing(APIReference(config, spec)) as reference:
        for section in reference.sections:
            heading = section.title or section.subtitle or ""
            links: list[dict[str, str]] = []
            for entry in section.contents:
                if isinstance(entry, SpecObject):
                    label, path = entry.name, entry.page_path
                    if (
                        config.add_function_parentheses_sidebar
                        and reference.entry_kind(section, entry) is gf.Kind.FUNCTION
                    ):
                        label += "()"
                elif isinstance(entry, SpecPage):
                    label, path = entry.summary.name, entry.path
                else:
                    continue
                links.append({"text": label, "href": _page_href(directory, path)})
            if links:
                contents.append({"section": heading, "contents": links})

    return Sidebar("reference", None, tuple(contents))


def _page_href(directory: str, page_path: str) -> str:
    """
    Make the sidebar link target of a reference page

    Parameters
    ----------
    directory
        The reference directory.
    page_path
        The page's path in the reference directory, without a suffix.

    Returns
    -------
    :
        The page's path relative to the Quarto project.
    """
    return f"{directory}/{page_path}.qmd"


def prune_sidebar(quarto_config: dict[str, Any], api_reference: APIReference) -> None:
    """
    Remove reference sidebar links to pages that the API reference did not generate

    The sidebar lists the configured objects before the extension runs, so it still
    links to objects that an object hook excludes. Keep the reference index and each
    section's surviving links, including links in nested sections.

    Parameters
    ----------
    quarto_config
        The Quarto configuration whose `reference` sidebar to update in place.
    api_reference
        The generated API reference.

    Returns
    -------
    :
    """
    website = cast("dict[str, Any]", quarto_config.get("website", {}))
    sidebars = cast("list[dict[str, Any]]", website.get("sidebar", []))
    reference = next((s for s in sidebars if s.get("id") == "reference"), None)
    if reference is None:
        return

    settings = api_reference.settings
    prefix = f"{settings.dir}/"
    published = {_page_href(settings.dir, page.path) for page in api_reference.manifest.pages}
    published.add(f"{prefix}{settings.out_index}")

    def prune(items: list[Any]) -> list[Any]:
        kept: list[Any] = []
        for item in items:
            if not isinstance(item, dict):
                kept.append(item)
                continue
            entry = cast("dict[str, Any]", item)
            href = entry.get("href")
            path = href.split("#", 1)[0].split("?", 1)[0] if isinstance(href, str) else ""
            missing = (
                path.startswith(prefix)
                and path.endswith(settings.out_page_suffix)
                and path not in published
            )
            contents = entry.get("contents")
            if isinstance(contents, list) and contents:
                contents = prune(cast("list[Any]", contents))
                if not contents and (not href or missing):
                    continue
                entry = {**entry, "contents": contents}
            if missing:
                if not contents:
                    continue
                entry = {key: value for key, value in entry.items() if key != "href"}
            kept.append(entry)
        return kept

    reference["contents"] = prune(cast("list[Any]", reference.get("contents") or []))


def contribution(config: Config, spec: ReferenceSpec) -> Contribution:
    """
    Build the API reference navbar link and optional sidebar

    Parameters
    ----------
    config
        The project's configuration, including the reference directory, the navbar label
        and the language of the navbar and sidebar links.
    spec
        The package and sections to list in the sidebar.

    Returns
    -------
    :
        A navbar link to the reference index and the `reference` sidebar when enabled.
        The navbar label is `reference.title` when set, otherwise "Reference" in the site's
        language.
    """
    from .._translations import translate

    label = config.reference_title or translate("reference", config.lang)
    return Contribution(
        navbar=(NavbarLink(text=label, href=f"{config.reference_output}/index.qmd"),),
        sidebars=(sidebar(config, spec),) if config.reference_sidebar_enabled else (),
    )
