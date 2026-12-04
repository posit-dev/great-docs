"""
Sections and entries that specify an API reference

A reference specifies an importable package and its sections. A section's
entries select Python objects and members to document or supply text for the
index.
"""

from __future__ import annotations

import dataclasses
import re
import warnings
from collections.abc import Callable
from dataclasses import dataclass, field
from dataclasses import fields as dc_fields
from functools import partial
from typing import TYPE_CHECKING, Any, Final, Self, cast

from ._walkable import MISSING, MissingType, Walkable
from .content import SummaryItem
from .introspect import validate_dynamic

if TYPE_CHECKING:
    from .typing import DisplayNameFormat


@dataclass(frozen=True)
class ReferenceSpec:
    """The importable package and its discovered or authored API sections"""

    package: str
    sections: list[dict[str, Any]]


def _validate_members(members: list[str] | None, owner: object) -> None:
    """
    Reject member names that contain a module separator

    Parameters
    ----------
    members
        Names relative to the documented object, or `None` for no explicit list.
    owner
        Name of the documented object, or `None` for shared options.

    Raises
    ------
    ValueError
        If a member name contains `:`. Module separators are only valid in
        top-level entry names.
    """
    for member in members or ():
        if ":" in member:
            of_owner = f" of `{owner}`" if owner is not None else ""
            raise ValueError(
                f"Member `{member}`{of_owner} contains `:`. Member names must be "
                "relative to their parent object and cannot include a module separator."
            )


@dataclass(init=False)
class SpecOptions(Walkable):
    """Documentation options that apply to a `SpecObject` element and, optionally, its members"""

    signature_name: DisplayNameFormat | None = None
    members: list[str] | None = None
    include_private: bool = False
    include_imports: bool = False
    include_empty: bool = False
    include_inherited: bool = False

    include_attributes: bool = True
    include_classes: bool = True
    include_functions: bool = True

    include: str | None = None
    exclude: list[str] | None = None
    dynamic: bool | None = None
    members_on_same_page: bool = True
    package: str | MissingType | None = MISSING
    member_order: str = "alphabetical"
    member_options: SpecOptions | None = None

    # Names of fields the caller explicitly supplied — empty when every value
    # comes from a default.  Used by option-merging logic to distinguish
    # "caller set this to False" from "this is the default False".
    _fields_specified: tuple[str, ...] = field(default=(), init=False, repr=False, compare=False)

    def __init__(self, **kwargs: object) -> None:
        """
        Set the given options and record their names as caller-specified

        Parameters
        ----------
        **kwargs
            Option values by field name. A `member_options` dict becomes a `SpecOptions`.
            Fields not given take their defaults.

        Raises
        ------
        ValueError
            If `kwargs` holds `inline_methods` or `children`, or a `members_on_same_page`
            that is not a boolean.
        TypeError
            If `kwargs` holds a name that is not an option.
        """
        if "inline_methods" in kwargs:
            raise ValueError(
                "Per-entry `inline_methods` is unsupported. Use `members_on_same_page` "
                "to choose member placement."
            )
        if "children" in kwargs:
            raise ValueError(
                "`children` is no longer supported. Set `members_on_same_page: false` "
                "to give each member a page, or use `members` to select which members to document."
            )
        if "members_on_same_page" in kwargs and not isinstance(
            kwargs["members_on_same_page"], bool
        ):
            raise ValueError("Per-entry `members_on_same_page` must be true or false.")
        if isinstance(member_options := kwargs.get("member_options"), dict):
            kwargs["member_options"] = SpecOptions(**cast("dict[str, object]", member_options))
        # Custom __init__ to record which fields the caller supplied explicitly.
        # Subclasses must be decorated with `@dataclass(init=False)`; a plain
        # `@dataclass` regenerates `__init__` and leaves `_fields_specified`
        # permanently empty.
        field_names = {f.name for f in dc_fields(self.__class__) if not f.name.startswith("_")}
        if unknown := kwargs.keys() - field_names:
            names = ", ".join(sorted(unknown))
            raise TypeError(
                f"{self.__class__.__name__}() got unexpected keyword argument(s): {names}"
            )
        for f in dc_fields(self.__class__):
            if f.name.startswith("_"):
                continue
            if f.name in kwargs:
                object.__setattr__(self, f.name, kwargs[f.name])
            elif f.default is not dataclasses.MISSING:
                object.__setattr__(self, f.name, f.default)
            elif f.default_factory is not dataclasses.MISSING:
                object.__setattr__(self, f.name, f.default_factory())
            # else: field has no default — it must be in kwargs or will error
        object.__setattr__(self, "_fields_specified", tuple(kwargs.keys()))
        validate_dynamic(self.dynamic, allow_none=True)
        _validate_members(self.members, kwargs.get("name"))

    def specified_options(self) -> dict[str, object]:
        """
        Return explicitly supplied option names and their current values

        Returns
        -------
        :
            The current values, keyed by the names of the options the caller supplied.
        """
        return {name: getattr(self, name) for name in self._fields_specified}

    def replace(self, **changes: object) -> Self:
        """
        Return a copy with the given fields replaced

        A replaced field counts as caller-specified from then on; the
        untouched fields keep their original specified/default standing.
        (`dataclasses.replace` would instead re-run `__init__` with every
        field and mark them all as specified.)

        Parameters
        ----------
        **changes
            New values by field name. A `member_options` dict becomes a `SpecOptions`.

        Returns
        -------
        :
            The copy.

        Raises
        ------
        ValueError
            If `changes` holds a `members_on_same_page` that is not a boolean.
        """
        if "dynamic" in changes:
            validate_dynamic(changes["dynamic"], allow_none=True)
        if "members_on_same_page" in changes and not isinstance(
            changes["members_on_same_page"], bool
        ):
            raise ValueError("Per-entry `members_on_same_page` must be true or false.")

        if isinstance(member_options := changes.get("member_options"), dict):
            changes["member_options"] = SpecOptions(**cast("dict[str, object]", member_options))

        new = self.copy()
        for name, value in changes.items():
            object.__setattr__(new, name, value)
        specified = dict.fromkeys((*self._fields_specified, *changes))
        object.__setattr__(new, "_fields_specified", tuple(specified))
        return new

    def with_defaults(self, base: SpecOptions | None) -> Self:
        """
        Default this element's unspecified fields to `base`'s values

        A field the caller set explicitly — even to its default value —
        keeps this element's value; every other field takes the value
        `base` was explicitly given.

        Parameters
        ----------
        base
            The options to inherit from, or `None` to inherit nothing.

        Returns
        -------
        :
            A copy with the inherited values, or this element when `base` is `None`.
        """
        if base is None:
            return self
        inherited = {
            name: getattr(base, name)
            for name in base._fields_specified
            if name not in self._fields_specified
        }
        return self.replace(**inherited)


@dataclass(init=False)
class SpecObject(SpecOptions):
    """A Python object to be located and documented, specified by name"""

    kind: str = "object"
    name: Final[str] = ""

    # A page path assigned by `unique_page_paths()` when the name-derived one
    # would share a file with another entry on a case-insensitive filesystem.
    _page_path: str | None = field(default=None, init=False, repr=False, compare=False)

    @property
    def page_path(self) -> str:
        """
        Return the entry's reference page path without a directory or suffix

        Replace the module separator in `module:Item` with a dot to produce
        `module.Item`. Keep the entry name unchanged for object lookup. A path
        assigned by `with_page_path()` takes precedence.
        """
        if self._page_path is not None:
            return self._page_path
        return self.name.replace(":", ".")

    def with_page_path(self, path: str) -> Self:
        """
        Return a copy whose reference page is written to `path`

        Parameters
        ----------
        path
            The page path, without a directory or suffix.

        Returns
        -------
        :
            The copy.
        """
        new = self.copy()
        object.__setattr__(new, "_page_path", path)
        return new


@dataclass
class SpecText(Walkable):
    """A block of free-form Markdown text embedded in a reference section"""

    kind: str = "text"
    contents: str = ""


@dataclass(kw_only=True)
class SpecPage(Walkable):
    """A reference page with an authored path and one or more named objects"""

    path: str
    contents: list[SpecObject]
    summary: SummaryItem = field(default_factory=SummaryItem)
    kind: str = "page"

    @classmethod
    def make(cls, raw: dict[str, Any]) -> SpecPage:
        """Validate a page path, summary and list of object entries"""
        path = raw.get("path")
        if (
            not isinstance(path, str)
            or path.casefold().endswith((".qmd", ".html"))
            or not all(
                re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part) and not part.endswith(".")
                for part in path.split("/")
            )
        ):
            raise ValueError(
                f"Reference page path {path!r} must be relative to the reference directory "
                "and omit the filename extension."
            )

        if unsupported := raw.keys() - {"kind", "path", "summary", "contents"}:
            keys = ", ".join(sorted(map(str, unsupported)))
            raise ValueError(f"Unsupported options for reference page `{path}`: {keys}.")

        contents = raw.get("contents")
        if not isinstance(contents, list) or not contents:
            raise ValueError(
                f"Reference page `{path}` must list at least one object in `contents`."
            )

        entries: list[SpecObject] = []
        for value in cast("list[object]", contents):
            if isinstance(value, SpecObject):
                entries.append(value)
                continue
            if isinstance(value, str) and value.strip():
                entries.append(SpecObject(name=value))
                continue
            if isinstance(value, dict):
                item = cast("dict[str, Any]", value)
                name = item.get("name")
                if (
                    item.get("kind", "object") == "object"
                    and isinstance(name, str)
                    and name.strip()
                ):
                    entries.append(_coerce_spec_object(item))
                    continue
            raise ValueError(f"Each entry on reference page `{path}` must name a Python object.")

        summary = raw.get("summary", {})
        if not isinstance(summary, dict) or summary.keys() - {"name", "desc"}:
            raise ValueError(
                f"Reference page `{path}` `summary` must be a mapping of `name` and `desc`."
            )
        summary = cast("dict[str, object]", summary)
        name = summary.get("name", path.rsplit("/", 1)[-1])
        desc = summary.get("desc", "")
        if not isinstance(name, str) or not name.strip() or not isinstance(desc, str):
            raise ValueError(
                f"Reference page `{path}` must have a non-empty name and a text description."
            )
        return cls(path=path, contents=entries, summary=SummaryItem(name=name, desc=desc))


@dataclass
class SpecSection(Walkable):
    """A section of the reference index page, as written in the config"""

    kind: str = "section"
    title: str | None = None
    subtitle: str | None = None
    desc: str | None = None
    package: str | MissingType | None = MISSING
    # `SpecEntry` is defined below (it unions this class), so the factory
    # string is required — the name is not yet bound here.
    contents: list[SpecEntry] = field(default_factory=list["SpecEntry"])
    options: SpecOptions | None = None

    def __post_init__(self) -> None:
        """
        Validate the heading and turn raw config entries into spec objects

        Raises
        ------
        ValueError
            If the section has no title, subtitle or contents, or has both a title and
            a subtitle.
        """
        if self.title is None and self.subtitle is None and not self.contents:
            raise ValueError("Section must specify a title, subtitle, or contents field")
        elif self.title is not None and self.subtitle is not None:
            raise ValueError("Section cannot specify both title and subtitle fields.")
        raw_contents = cast("list[Any]", self.contents)
        self.contents = [_coerce_spec_entry(c) for c in raw_contents]


SpecEntry = SpecSection | SpecObject | SpecPage | SpecText


def _coerce_spec_entry(value: SpecEntry | str | dict[str, Any]) -> SpecEntry:
    """Turn a YAML entry into a single object or a named reference page"""
    if isinstance(value, Walkable):
        return value
    if isinstance(value, dict) and value.get("kind") == "page":
        return SpecPage.make(value)
    return _coerce_spec_object(value)


def _coerce_spec_object(value: str | dict[str, Any]) -> SpecObject:
    """
    Coerce a YAML string or dict entry into a `SpecObject`

    Parameters
    ----------
    value
        An object name, or a dict of the object's name and options.

    Returns
    -------
    :
        The spec object.
    """
    if isinstance(value, dict):
        return SpecObject(**value)
    return SpecObject(name=value)


def claim_page_path(
    path: str,
    claimed: dict[str, str],
    label: Callable[[], str | None] | None = None,
    *,
    allow_same: bool = True,
) -> str:
    """
    Claim a reference page path that no other page shares on a case-insensitive filesystem

    Two pages whose paths differ only by case (a `template()` function and a
    `Template` class) would be written to the same file on macOS and Windows,
    so the later page would silently replace the earlier one. The first path
    claimed keeps its name. A later path that matches it case-insensitively is
    suffixed with the label shown on its page (`template-function`), then with
    a number if that is taken too (`FOO-class-2`). Claiming the exact same path
    twice returns it unchanged unless `allow_same` is false.

    Parameters
    ----------
    path
        The page path to claim, without a directory or suffix.
    claimed
        Paths claimed so far, keyed by their casefolded form. Updated in place.
    label
        Returns the label of the object documented on the page, or `None` when
        it cannot be determined. Only called when `path` collides, so no object
        is looked up for a page that keeps its name.
    allow_same
        Whether a previously claimed path can be reused with identical spelling.

    Returns
    -------
    :
        `path`, or `path` with a suffix when its case-insensitive form is
        already claimed by a different path.
    """

    def is_free(candidate: str) -> bool:
        """
        Check whether a path is unclaimed or claimed by itself

        Parameters
        ----------
        candidate
            The path to check.

        Returns
        -------
        :
            Whether `candidate` can be claimed without a clash.
        """
        owner = claimed.get(candidate.casefold())
        return owner is None or (allow_same and owner == candidate)

    candidate = path
    if not is_free(path):
        kind = label() if label is not None else None
        slug = re.sub(r"[^a-z0-9]+", "-", kind.lower()).strip("-") if kind else ""
        base = f"{path}-{slug}" if slug else path
        candidate = base
        n = 2
        while not is_free(candidate):
            candidate = f"{base}-{n}"
            n += 1
        owner = claimed[path.casefold()]
        if owner == path:
            message = f"Reference page `{path}` is already in use; writing it to `{candidate}`."
        else:
            message = (
                f"Reference page `{path}` differs from `{owner}` only by case; writing it to "
                f"`{candidate}` so both pages survive on case-insensitive filesystems."
            )
        warnings.warn(message, stacklevel=2)
    claimed[candidate.casefold()] = candidate
    return candidate


def unique_page_paths(
    sections: list[SpecSection],
    label: Callable[[SpecSection, SpecObject], str | None] | None = None,
    *,
    index_path: str = "index",
) -> list[SpecSection]:
    """
    Give every documented entry a page path no other entry shares case-insensitively

    Entries are claimed in config order, so the first of two colliding entries
    keeps its usual page and only the later one moves (see `claim_page_path()`).

    Parameters
    ----------
    sections
        The reference sections from the config, in order.
    label
        Returns the label of the object that an entry of a section documents,
        or `None` when it cannot be determined. Only called for an entry whose
        page path collides.
    index_path
        The reference index's path without its filename suffix.

    Returns
    -------
    :
        The sections, with colliding entries carrying their assigned page path.
        Sections without a collision are returned as-is.
    """
    claimed: dict[str, str] = {}
    authored: dict[str, str] = {index_path.casefold(): index_path}
    grouped: dict[str, str] = {}

    def visit(section: SpecSection) -> SpecSection:
        """
        Claim page paths for the entries of a section and its subsections

        Parameters
        ----------
        section
            The section.

        Returns
        -------
        :
            The section, or a copy when an entry moved to another page path.
        """
        contents: list[SpecEntry] = []
        for entry in section.contents:
            if isinstance(entry, SpecSection):
                contents.append(visit(entry))
            elif isinstance(entry, SpecPage):
                path = entry.path
                key = path.casefold()
                if key in authored or key in grouped:
                    raise ValueError(
                        f"Reference page `{path}` conflicts with another reference page."
                    )
                grouped[key] = path
                contents.append(entry)
            elif isinstance(entry, SpecObject):
                entry_label = None if label is None else partial(label, section, entry)
                path = claim_page_path(entry.page_path, claimed, entry_label)
                for candidate in (entry.page_path, path):
                    key = candidate.casefold()
                    if key in grouped:
                        raise ValueError(
                            f"Reference page `{grouped[key]}` conflicts with an object page."
                        )
                    authored[key] = candidate
                contents.append(entry if path == entry.page_path else entry.with_page_path(path))
            else:
                contents.append(entry)
        if all(new is old for new, old in zip(contents, section.contents, strict=True)):
            return section
        return section.replace(contents=contents)

    return [visit(section) for section in sections]
