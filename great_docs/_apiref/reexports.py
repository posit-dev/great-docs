"""
Publish the package-level names of objects a reference documents under their modules
"""

from __future__ import annotations

import griffe as gf

from .inventory import InventoryItem


def reexport_items(
    package: gf.Object | gf.Alias, items: list[InventoryItem]
) -> list[InventoryItem]:
    """
    Publish the package-level names of documented objects that the package re-exports

    A reference laid out by module documents `pkg.mod.func`, while readers import and
    write `pkg.func`. Each re-exported object, and each documented member below it,
    gets an item under the package-level path that points at the documented one, so
    both spellings resolve. A path the reference already publishes keeps its own item,
    which leaves a reference that documents package-level names unchanged.

    Parameters
    ----------
    package
        The documented package.
    items
        The items for the documented objects.

    Returns
    -------
    :
        The new items, each showing its documented path. The item for a re-exported
        object outranks other claims on its package-level name when a submodule defines
        the object. The documented item makes every other claim.
    """
    published = {item.name for item in items}
    # An item with a display name is a secondary path of an object documented
    # elsewhere, so only the others are re-export targets.
    documented: dict[str, InventoryItem] = {}
    for item in items:
        if item.dispname is None:
            _ = documented.setdefault(_canonical_path(item.obj) or item.name, item)

    exported: dict[str, list[tuple[str, bool]]] = {}
    for name, member in package.members.items():
        path = f"{package.path}.{name}"
        if not member.is_alias or path in published or not _is_exported(package, name):
            continue
        target = documented.get(_canonical_path(member) or "")
        if target is not None:
            exported.setdefault(target.name, []).append(
                (path, is_submodule_reexport(package, member))
            )

    new: list[InventoryItem] = []
    for item in items:
        if item.dispname is not None:
            continue
        head = item.name
        while head and head not in exported:
            head = head.rpartition(".")[0]
        for path, from_submodule in exported.get(head, ()):
            name = path + item.name[len(head) :]
            if name not in published:
                new.append(
                    InventoryItem(
                        name=name,
                        obj=item.obj,
                        uri=item.uri,
                        dispname=item.name,
                        package_reexport=from_submodule and name == path,
                    )
                )
    return new


def is_submodule_reexport(package: gf.Object | gf.Alias, member: gf.Object | gf.Alias) -> bool:
    """
    Report whether a package member is an object that one of its submodules defines

    Parameters
    ----------
    package
        The package.
    member
        A member of the package.

    Returns
    -------
    :
        Whether the member is an alias to an object defined below the package. An object
        the package defines itself, or imports from elsewhere, is not.
    """
    if not isinstance(member, gf.Alias):
        return False
    try:
        module = member.final_target.module
    except (gf.AliasResolutionError, gf.CyclicAliasError):
        return False
    return module.path.startswith(f"{package.path}.")


def _is_exported(package: gf.Object | gf.Alias, name: str) -> bool:
    """
    Report whether a package offers a member name to its importers

    Griffe treats every imported name as private, yet importing is how a package
    re-exports. So follow `__all__` when the package declares it, and otherwise accept
    every name without a leading underscore.

    Parameters
    ----------
    package
        The package.
    name
        The member's name.

    Returns
    -------
    :
        Whether the name is exported.
    """
    exports = package.exports
    return name in exports if exports else not name.startswith("_")


def _canonical_path(obj: gf.Object | gf.Alias) -> str | None:
    """
    Find where an object is defined, through any chain of re-exports

    Parameters
    ----------
    obj
        The object or alias.

    Returns
    -------
    :
        The defining path, or `None` for an alias that does not resolve, such as one
        to a module outside the loaded packages.
    """
    try:
        return obj.canonical_path
    except (gf.AliasResolutionError, gf.CyclicAliasError):
        return None
