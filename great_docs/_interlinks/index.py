"""
Merge every inventory into the lookup table the filter reads
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import urljoin

from .sources import Source
from .sphinx_inventory import Inventory

if TYPE_CHECKING:
    from .._apiref.inventory import InventoryItem


@dataclass(frozen=True)
class AliasResolution:
    """Resolved short names and names claimed by multiple objects"""

    kept: dict[str, str] = field(default_factory=dict[str, str])
    """Unambiguous short names mapped to their full names"""

    dropped: dict[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    """Ambiguous short names mapped to every full name that claims them"""


@dataclass(frozen=True)
class AliasClaims:
    """
    Short-name claims for one project's documented objects

    References may use a shortened object name. For example,
    `mypkg.store.Cache` claims `Cache`, while its `flush` method claims `flush`
    and `Cache.flush`. Resolution keeps a short-name claim only when it is
    unique and does not shadow a published full name.
    """

    claimed: tuple[tuple[str, str], ...] = ()
    """A `(short name, full name)` pair for each claim"""

    published: frozenset[str] = frozenset()
    """
    Full names the project's own inventory publishes

    A published full name always resolves to itself, even when another object
    claims the same spelling as a short name.
    """

    reexported: tuple[tuple[str, str], ...] = ()
    """
    A `(short name, full name)` pair for each name the package re-exports from a submodule

    A package-level name is the one readers import, so this claim outranks
    every claim in `claimed` on the same short name, such as a method's claim
    on its bare name. A name the package's `__init__` defines makes no such
    claim.
    """

    @classmethod
    def make(cls, items: Iterable[InventoryItem]) -> AliasClaims:
        """
        Collect short-name claims from documented objects

        Parameters
        ----------
        items :
            The documented objects, each carrying its full name and the short
            names it claims.

        Returns
        -------
        :
            The claims.
        """
        items = list(items)
        return cls(
            claimed=tuple((alias, item.name) for item in items for alias in item.aliases),
            published=frozenset(item.name for item in items),
            reexported=tuple(
                (item.name.rpartition(".")[2], item.name) for item in items if item.package_reexport
            ),
        )


def resolve_aliases(claims: AliasClaims) -> AliasResolution:
    """
    Keep the short names that exactly one object claims

    A name claimed by two objects is ambiguous, so it is dropped rather than
    resolved to whichever object happens to sort first. A name that is already
    a real name the project publishes is skipped without being reported,
    because the real name resolves it. A name the package re-exports from a
    submodule outranks the other claims on it, so `findinds` resolves to
    `mypkg.findinds` even when a method also claims `findinds`.

    Only this project's own names arbitrate. An external project publishing the
    same spelling does not take a local short name; the local claim outranks it
    in the index instead.

    Parameters
    ----------
    claims :
        What the project's objects claim and what they may not shadow.

    Returns
    -------
    :
        The aliases that resolve, and the ambiguous ones with their claimants.
    """
    reexported = {alias for alias, _ in claims.reexported}
    contending = [pair for pair in claims.claimed if pair[0] not in reexported]
    claimants: dict[str, set[str]] = {}
    for alias, target in (*claims.reexported, *contending):
        if alias in claims.published:
            continue
        claimants.setdefault(alias, set()).add(target)

    kept = {a: next(iter(t)) for a, t in claimants.items() if len(t) == 1}
    dropped = {a: tuple(sorted(t)) for a, t in claimants.items() if len(t) > 1}
    return AliasResolution(kept=kept, dropped=dropped)


@dataclass(frozen=True)
class IndexEntry:
    """A reference target and the page that documents it"""

    uri: str
    domain: str
    role: str
    source: str = ""
    is_local: bool = False


@dataclass(frozen=True)
class Index:
    """The names and targets needed to resolve references"""

    names: dict[str, tuple[IndexEntry, ...]] = field(
        default_factory=dict[str, tuple[IndexEntry, ...]]
    )
    prefixes: dict[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    dropped: dict[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    """Short names claimed by multiple local objects and their claimants"""

    add_function_parentheses: bool = True
    """Whether a link to a function or method shows a trailing `()`"""

    def resolves(self, name: str, scope: str = "") -> bool:
        """
        Report whether an unqualified reference resolves

        Match the filter for a reference with no role or source. It checks the
        name as written, then forms expanded from a module alias. A locally
        ambiguous name does not resolve as written. Inside an object's
        documentation, a name that does not resolve as written is tried in the
        object's scope, innermost first, against local objects.

        Parameters
        ----------
        name :
            The target name as written in the reference.
        scope :
            The qualified path of the object whose documentation holds the
            reference, or `""` outside the API reference.

        Returns
        -------
        :
            Whether the reference resolves in this index.
        """
        if self.lookup(name) is not None:
            return True
        path = scope
        while path:
            scoped = f"{path}.{name}"
            if scoped not in self.dropped and any(e.is_local for e in self.names.get(scoped, ())):
                return True
            path = path.rpartition(".")[0]
        return False

    def lookup(self, name: str) -> IndexEntry | None:
        """
        Find the target of an unqualified reference, without its scope

        Match the filter for a reference with no role or source: try the name as
        written, then the forms expanded from a module alias. A locally ambiguous name
        does not resolve.

        Parameters
        ----------
        name :
            The target name as written in the reference.

        Returns
        -------
        :
            The first candidate for the name or one of its expanded forms, or `None` when
            neither resolves.
        """
        if name in self.dropped:
            return None
        head, _, rest = name.partition(".")
        expanded = [f"{root}.{rest}" for root in self.prefixes.get(head, ())] if rest else []
        for form in (name, *expanded):
            entries = self.names.get(form)
            if entries and form not in self.dropped:
                return entries[0]
        return None


def root_modules(inv: Inventory) -> tuple[str, ...]:
    """
    Find the modules an inventory documents, most frequent first

    An alias is written against a module, not against the name the source is
    filed under, so a source keyed `scikit-learn` serving `sklearn.*` names
    still resolves. An entry outside the Python domain, such as a page in a
    source's narrative documentation, names no module and is not counted.

    Parameters
    ----------
    inv :
        The inventory to inspect.

    Returns
    -------
    :
        Root module names.
    """
    counts = Counter(e.name.split(".")[0] for e in inv.entries if e.domain == "py")
    return tuple(name for name, _ in counts.most_common())


def _resolve_uri(base: str, uri: str) -> str:
    """
    Resolve an inventory uri against the url its source is served from

    A url carrying a scheme gets URL resolution, so an inventory entry that is
    already absolute wins and a root-relative one lands at the host root, which
    is what a consumer of that inventory is meant to do with each. A url naming
    a directory has no such algebra: `urljoin` would normalise a leading `../`
    away, so join only a relative URI as written. A directory is not a host.
    A URI with a scheme or one beginning with `/`, including a protocol-relative
    URI, already identifies its own location.

    Parameters
    ----------
    base :
        The source's url, with a trailing slash.
    uri :
        The uri as the inventory publishes it.

    Returns
    -------
    :
        Where the link points.
    """
    if "://" in base:
        return urljoin(base, uri)
    if "://" in uri or uri.startswith("/"):
        return uri
    return f"{base}{uri}"


def build_index(
    local: Inventory,
    claims: AliasClaims,
    external: Sequence[tuple[Source, Inventory]],
    *,
    aliases: Sequence[str] | Mapping[str, str] = (),
    add_function_parentheses: bool = True,
) -> Index:
    """
    Merge every inventory into one lookup table

    Candidates for a name are ordered so that this project wins over another,
    and a higher priority wins within a project. A short name claimed by
    exactly one object is added as a candidate ranked below this project's real
    names and above any other project's; ambiguous ones are reported instead.

    A local alias stands for the project's root modules or a specific module
    named in the configuration. It replaces a source's alias of the same name.

    Parameters
    ----------
    local :
        This project's inventory.
    claims :
        The short names this project's documented objects claim.
    external :
        Each source and the inventory read for it.
    aliases :
        The names prose uses for this project's package, or a mapping from each
        alias to the full module path it stands for.
    add_function_parentheses :
        Whether a link to a function or method shows a trailing `()`.

    Returns
    -------
    :
        The index.
    """
    found: dict[str, list[tuple[tuple[int, int], IndexEntry]]] = {}

    # Sorted ascending on (rank, -priority): a local real name (0, -priority)
    # first, then a local alias (0, 0), then an external real name
    # (1, -priority). Prose in this project means this project's object.
    def add(name: str, rank: int, priority: int, entry: IndexEntry) -> None:
        found.setdefault(name, []).append(((rank, -priority), entry))

    for e in local.entries:
        add(
            e.name,
            0,
            e.priority,
            IndexEntry(uri=f"/{e.uri.lstrip('/')}", domain=e.domain, role=e.role, is_local=True),
        )

    prefixes: dict[str, tuple[str, ...]] = {}
    for source, inv in external:
        base = f"{source.link_prefix}/"
        for e in inv.entries:
            add(
                e.name,
                1,
                e.priority,
                IndexEntry(
                    uri=_resolve_uri(base, e.uri),
                    domain=e.domain,
                    role=e.role,
                    source=source.name,
                ),
            )
        roots = root_modules(inv)
        for alias in source.aliases:
            prefixes[alias] = roots

    if isinstance(aliases, Mapping):
        prefixes.update({alias: (module,) for alias, module in aliases.items()})
    else:
        local_roots = root_modules(local)
        for alias in aliases:
            # An alias spelt like a documented module adds nothing: the name as
            # written already resolves.
            if local_roots and alias not in local_roots:
                prefixes[alias] = local_roots

    ordered = {
        name: tuple(entry for _, entry in sorted(items, key=lambda pair: pair[0]))
        for name, items in found.items()
    }

    resolution = resolve_aliases(claims)
    for alias, target in resolution.kept.items():
        for entry in ordered.get(target, ()):
            found.setdefault(alias, []).append(((0, 0), entry))

    ordered = {
        name: tuple(entry for _, entry in sorted(items, key=lambda pair: pair[0]))
        for name, items in found.items()
    }

    return Index(
        names=ordered,
        prefixes=prefixes,
        dropped=resolution.dropped,
        add_function_parentheses=add_function_parentheses,
    )
