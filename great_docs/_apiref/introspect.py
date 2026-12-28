"""
Loading of Griffe objects by static analysis or by importing the package

A caller can pass one loader to share its modules, parser defaults and alias targets
across lookups. Dynamic loading imports the package and replaces docstrings with the
runtime ones, except on objects that the loader's preparation check reports as already
prepared by object and docstring hooks. A docstring written under an alias in the source,
and an attribute declared without a value, are not mistaken for missing runtime values.
"""

from __future__ import annotations

import importlib
import inspect
import warnings
from copy import copy
from dataclasses import dataclass
from types import ModuleType
from typing import TYPE_CHECKING, Callable, cast
from weakref import WeakKeyDictionary

import griffe as gf

if TYPE_CHECKING:
    from griffe import DocstringOptions

# Parser defaults ==============================================================

DEFAULT_OPTIONS: dict[str, dict[str, object]] = {}

_PreparationCheck = Callable[[gf.Object | gf.Alias], bool]

_AUTHORED_DOCSTRINGS: WeakKeyDictionary[gf.GriffeLoader, dict[str, gf.Docstring]] = (
    WeakKeyDictionary()
)

_PREPARATION_CHECKS: WeakKeyDictionary[gf.GriffeLoader, _PreparationCheck] = WeakKeyDictionary()


def get_parser_defaults(name: str) -> dict[str, object]:
    """
    Get the default parser options registered for the named docstring style

    Parameters
    ----------
    name :
        Name of a docstring style, e.g. `numpy` or `google`.

    Returns
    -------
    :
        The registered options, or an empty dict when the style has none.
    """
    return DEFAULT_OPTIONS.get(name, {})


def make_loader(parser: str = "numpy") -> gf.GriffeLoader:
    """
    Configure a Griffe loader with the defaults for a docstring parser

    Parameters
    ----------
    parser :
        Name of the docstring style the loader parses with.

    Returns
    -------
    :
        A loader with its own module and line collections, so it shares no
        cached state with any other loader.
    """
    raw_defaults = get_parser_defaults(parser)
    docstring_options = cast("DocstringOptions", raw_defaults) if raw_defaults else None
    return gf.GriffeLoader(
        docstring_parser=gf.Parser(parser),
        docstring_options=docstring_options,
        modules_collection=gf.ModulesCollection(),
        lines_collection=gf.LinesCollection(),
    )


def register_preparation_check(loader: gf.GriffeLoader, is_prepared: _PreparationCheck) -> None:
    """
    Protect prepared documentation from dynamic loading through a loader

    Dynamic loading through `loader` keeps the docstrings of objects that `is_prepared`
    accepts and gives the others their runtime docstrings. The registration lasts as long
    as the loader.

    Parameters
    ----------
    loader :
        The loader that a reference loads its objects through.
    is_prepared :
        A check for objects whose documentation the reference has already prepared.
    """
    _PREPARATION_CHECKS[loader] = is_prepared


def _is_prepared(obj: gf.Object | gf.Alias, loader: gf.GriffeLoader | None) -> bool:
    """
    Check whether the reference that loads through `loader` has already prepared `obj`

    Parameters
    ----------
    obj :
        A node loaded through `loader`.
    loader :
        The loader the node came from, or `None` for a one-off lookup.

    Returns
    -------
    :
        Whether a preparation check is registered for `loader` and accepts `obj`.
    """
    is_prepared = _PREPARATION_CHECKS.get(loader) if loader is not None else None
    return is_prepared is not None and is_prepared(obj)


class ModuleImportError(ImportError):
    """An exception raised while importing a documented module"""


def import_project_module(module_path: str) -> ModuleType:
    """
    Translate failures during module initialisation into import errors

    Parameters
    ----------
    module_path
        The module's dotted import path.

    Returns
    -------
    :
        The imported module.

    Raises
    ------
    ImportError
        If the module cannot be imported. Existing import errors keep their type and name.
        Other exceptions from the import are reported as a chained import error.
    """
    try:
        return importlib.import_module(module_path)
    except ImportError:
        raise
    except BaseException as error:
        if not isinstance(error, Exception):
            raise
        raise ModuleImportError(
            f"Could not import '{module_path}' ({type(error).__name__}: {error})",
            name=module_path,
        ) from error


# Docstring loading / parsing =================================================


def get_object(
    path: str,
    parser: str | None = None,
    dynamic: bool = False,
    loader: gf.GriffeLoader | None = None,
) -> gf.Object | gf.Alias:
    """
    Get the Griffe object at the given import path

    Parameters
    ----------
    path :
        A `module:object` or dotted object path, such as
        `my_package:MyClass.render` or `my_package.MyClass.render`. In dynamic mode, a
        dotted path splits at the longest module that the loader has already loaded.
    parser :
        A docstring parser to configure a new loader with. Ignored, with a warning,
        when `loader` is given, since the loader already carries a parser.
    dynamic :
        Whether to dynamically import the object. Useful when the docstring is not
        hard-coded, but was set on the object by running python code.
    loader :
        An existing griffe loader to reuse. A fresh loader is created when omitted.
        Dynamic loading keeps the docstrings of objects that the loader's preparation
        check reports as prepared.

    Returns
    -------
    :
        The object modelled at `path`, or its authored alias when reached
        through a re-export.
    """
    validate_dynamic(dynamic)

    if loader is None:
        loader = make_loader(parser or "numpy")
    elif parser is not None:
        warnings.warn(
            f"Ignoring parser {parser!r} because `loader` was given; "
            "the loader already carries a docstring parser.",
            UserWarning,
            stacklevel=2,
        )

    module_path, object_path = _split_path(path)

    root_mod = module_path.split(".", 1)[0]
    if root_mod not in loader.modules_collection:
        # The runtime path may name an object absent from Griffe's model.
        _ = loader.load(root_mod if dynamic else module_path)

    if dynamic:
        return dynamic_alias(_dynamic_path(path, loader), loader=loader)

    return _static_object(module_path, object_path, loader)


def _dynamic_path(path: str, loader: gf.GriffeLoader) -> str:
    """
    Find the module to import before resolving a reference name

    Parameters
    ----------
    path
        A dotted path or an explicit `module:object` path. A class scope can also
        precede the separator, as in `package.models.Class:method`.
    loader
        The loader whose modules mark where the module part ends.

    Returns
    -------
    :
        The path in `module:object` form, a module path, or the original path
        when the loader has no matching module.
    """
    scope, separator, name = path.partition(":")
    if separator:
        try:
            module_scope = not loader.modules_collection[scope].is_class
        except KeyError:
            # Find the importable parent of a scope exposed only at runtime.
            module_scope = False
        except (gf.AliasResolutionError, gf.CyclicAliasError):
            return path
        if module_scope:
            return path
        path = f"{scope}.{name}"
    parts = path.split(".")
    for length in range(len(parts), 0, -1):
        module_path = ".".join(parts[:length])
        try:
            candidate = loader.modules_collection[module_path]
        except KeyError:
            continue
        if isinstance(candidate, gf.Module):
            object_path = ".".join(parts[length:])
            return f"{module_path}:{object_path}" if object_path else module_path
    return path


def _split_path(path: str) -> tuple[str, str | None]:
    """
    Split a `module:object` path into its module part and its object part

    Parameters
    ----------
    path :
        A path of the form `path.to.module:object`, or `path.to.module` alone.

    Returns
    -------
    :
        The module part, and the object part or `None` when the path names a
        module only.
    """
    module_path, _, object_path = path.partition(":")
    return module_path, object_path or None


def shadowing_reexport(module: gf.Module) -> gf.Alias | None:
    """
    Recover a function re-exported under its own submodule's name

    The static model keeps the submodule at that path. The parent still records
    the import of the function, which can be documented as a separate binding.
    """
    parent = module.parent
    if not isinstance(parent, gf.Module):
        return None
    imported = parent.imports.get(module.name, "")
    if not imported.startswith(f"{module.path}."):
        return None
    name = imported.removeprefix(f"{module.path}.")
    member = module.members.get(name)
    if member is not None:
        try:
            if member.kind is gf.Kind.FUNCTION:
                return gf.Alias(module.name, member, parent=parent)
        except (gf.AliasResolutionError, gf.CyclicAliasError, KeyError):
            return None
    return None


def _static_object(
    module_path: str,
    object_path: str | None,
    loader: gf.GriffeLoader,
) -> gf.Object | gf.Alias:
    """
    Look up the object or alias that static analysis models at a path

    An alias imported from elsewhere brings its target's module along, so the
    target can be resolved.

    Parameters
    ----------
    module_path :
        Dotted path of the module to read from.
    object_path :
        Dotted path of the object within that module, or `None` for the module
        itself.
    loader :
        Loader whose collection the module has already been loaded into.

    Returns
    -------
    :
        The node at the path. An imported name comes back as an alias, and a
        function or attribute reached through an aliased parent keeps that
        parent. An object path can name a function that shadows its submodule.

    Raises
    ------
    KeyError
        When the static model holds nothing at the path. The key names the
        object that was asked for, which callers turn into a user-facing error.
    """
    # griffe uses only periods for the path
    griffe_path = f"{module_path}.{object_path}" if object_path else module_path
    obj = loader.modules_collection[griffe_path]
    if object_path is not None and isinstance(obj, gf.Module):
        alias = shadowing_reexport(obj)
        if alias is not None:
            return alias
    parent = loader.modules_collection[griffe_path.rsplit(".", 1)[0]]

    if isinstance(parent, gf.Alias) and isinstance(obj, (gf.Function, gf.Attribute)):
        obj = gf.Alias(obj.name, obj, parent=parent)

    if isinstance(obj, gf.Alias):
        target_mod = obj.target_path.split(".")[0]
        if target_mod not in loader.modules_collection:
            _ = loader.load(target_mod)

    return obj


def resolve_alias(
    obj: gf.Alias | gf.Object,
    get_object: Callable[..., gf.Object | gf.Alias] | None = None,
) -> gf.Object:
    """
    Resolve the alias chain to the concrete `Object` at its end

    Follows `Alias.target` links until a non-alias node is reached. An
    unresolved link is re-loaded through `get_object` when one is provided;
    otherwise the `AliasResolutionError` propagates.

    Parameters
    ----------
    obj :
        The node to resolve. One that is not an alias is returned unchanged.
    get_object :
        Callable used to re-load a link whose target is absent from the
        collection. When omitted, such a link raises instead.

    Returns
    -------
    :
        The concrete object at the end of the chain.

    Raises
    ------
    ValueError
        When the chain appears to be infinitely recursive (> 100 hops).
    """
    count = 0
    while isinstance(obj, gf.Alias):
        count += 1
        if count > 100:
            raise ValueError("Attempted to resolve target, but may be infinitely recursing?")

        try:
            obj = obj.target
        except gf.AliasResolutionError as e:
            if get_object is None:
                raise
            obj = get_object(e.alias.target_path)

    return obj


def replace_docstring(
    obj: gf.Object | gf.Alias,
    runtime_obj: object = None,
    *,
    loader: gf.GriffeLoader | None = None,
) -> None:
    """
    Replace the Griffe object's docstring in place with the imported runtime docstring

    An attribute holding a function (the `method = some_function` pattern) is
    also promoted to one, so it renders with a signature. What stays an
    attribute keeps the docstring written beneath it, since a runtime `__doc__`
    reached through a name usually belongs to the value rather than the name.

    Parameters
    ----------
    obj :
        Object whose docstring is replaced.
    runtime_obj :
        The python object whose docstring to use in the replacement. If not
        specified, then attempt to import obj and use its docstring.
    loader :
        The loader `obj` came from. An object that the loader's preparation check
        reports as prepared keeps its docstring.
    """
    if isinstance(obj, gf.Alias):
        obj = resolve_alias(obj)

    if isinstance(obj, gf.Class):
        for child_obj in obj.members.values():
            replace_docstring(child_obj, loader=loader)

    if _is_prepared(obj, loader):
        return

    if runtime_obj is None:
        runtime_obj = _locate_runtime_object(obj)
        if runtime_obj is None:
            return

    doc: str | None = getattr(runtime_obj, "__doc__", None)

    # A name holding a function is a function, whatever griffe's static analysis
    # made of the assignment, so `method = some_function` renders with a
    # signature. The kind follows the value alone; an absent runtime docstring is
    # nothing for it to depend on.
    if isinstance(obj, gf.Attribute) and _is_function(runtime_obj) and obj.parent is not None:
        # A docstring under the assignment is the author writing about the name,
        # so it outranks the function's own even though the promotion stands.
        authored = obj.docstring.value if obj.docstring is not None else doc
        _promote_callable_attribute(obj, runtime_obj, authored)
        return

    if doc is None:
        return

    # Python discards a variable's docstring at runtime, so an attribute's
    # runtime `__doc__` is its value's and never the author's. Keep griffe's
    # statically-parsed docstring unless the value owns a `__doc__` of its own,
    # which is a deliberate assignment and so documents the attribute. This also
    # covers a PEP 695 alias (whose `__doc__` is CPython's prose about the
    # `type` statement) and an enum member (whose `__doc__` is its class's).
    if isinstance(obj, (gf.Attribute, gf.TypeAlias)) and not _owns_its_docstring(runtime_obj):
        return

    old = obj.docstring
    obj.docstring = _clone_docstring(old, doc, getattr(old, "parent", None))


def _is_function(value: object) -> bool:
    """
    Report whether `value` is a function, method or other callable routine

    `inspect.isroutine` alone also accepts a descriptor that cannot be called, such as a
    `functools.cached_property`.

    Parameters
    ----------
    value :
        The runtime value.

    Returns
    -------
    :
        Whether the value is a routine that can be called.
    """
    return inspect.isroutine(value) and callable(value)


def _locate_runtime_object(obj: gf.Object) -> object | None:
    """
    Locate the imported runtime object that `obj` documents, or return None if unreachable

    A member of a (possibly nested) class is reached by walking the class
    chain, e.g. `Node.add_child` inside `Tree` resolves to
    `mod.Tree.Node.add_child`.

    Parameters
    ----------
    obj :
        The documented node whose runtime counterpart is wanted.

    Returns
    -------
    :
        The imported object, or `None` when the class chain or the attribute
        itself cannot be reached at runtime.
    """
    mod = import_project_module(obj.module.canonical_path)

    if not isinstance(obj.parent, gf.Class):
        return getattr(mod, obj.name)

    parent_chain: list[str] = []
    p: gf.Object | gf.Alias | None = obj.parent
    while isinstance(p, gf.Class):
        parent_chain.append(p.name)
        p = p.parent
    parent_chain.reverse()

    try:
        parent_obj: object = mod
        for attr_name in parent_chain:
            parent_obj = getattr(parent_obj, attr_name)
    except AttributeError:
        return None

    try:
        return getattr(parent_obj, obj.name)
    except AttributeError:
        return None


def _promote_callable_attribute(obj: gf.Attribute, f: object, doc: str | None) -> None:
    """
    Re-register the attribute on its parent as a `gf.Function`

    The function carries the runtime signature when it is recoverable, so
    the member renders function-style instead of attribute-style.

    Parameters
    ----------
    obj :
        The attribute to replace on its parent.
    f :
        The runtime callable the attribute holds. Its signature is copied when
        `inspect` can read it, and omitted when it cannot.
    doc :
        Docstring for the replacement function, or `None` to leave it
        undocumented.
    """
    assert obj.parent is not None

    func_obj = gf.Function(
        name=obj.name,
        lineno=obj.lineno,
        endlineno=obj.endlineno,
        parent=obj.parent,
    )
    # Extract parameters from runtime signature
    try:
        sig = inspect.signature(cast("type", f))
        params: list[gf.Parameter] = []
        _kind_map = {
            inspect.Parameter.POSITIONAL_ONLY: gf.ParameterKind.positional_only,
            inspect.Parameter.POSITIONAL_OR_KEYWORD: gf.ParameterKind.positional_or_keyword,
            inspect.Parameter.VAR_POSITIONAL: gf.ParameterKind.var_positional,
            inspect.Parameter.KEYWORD_ONLY: gf.ParameterKind.keyword_only,
            inspect.Parameter.VAR_KEYWORD: gf.ParameterKind.var_keyword,
        }
        for pname, param in sig.parameters.items():
            kind = _kind_map.get(param.kind, gf.ParameterKind.positional_or_keyword)
            default = str(param.default) if param.default is not inspect.Parameter.empty else None
            params.append(gf.Parameter(name=pname, kind=kind, default=default))
        func_obj.parameters = gf.Parameters(*params)
    except (ValueError, TypeError):
        pass

    if doc is not None:
        func_obj.docstring = _clone_docstring(obj.docstring, doc, func_obj)
    obj.parent.set_member(obj.name, func_obj)


def _clone_docstring(
    old: gf.Docstring | None, value: str, parent: gf.Object | None
) -> gf.Docstring:
    """
    Clone a docstring with a new value, keeping the old one's position and parser

    Parameters
    ----------
    old :
        Docstring to copy the position and parser settings from. `None` yields
        a docstring with no position.
    value :
        Text of the new docstring.
    parent :
        Node the new docstring belongs to.

    Returns
    -------
    :
        A docstring carrying `value`.
    """
    return gf.Docstring(
        value=value,
        lineno=getattr(old, "lineno", None),
        endlineno=getattr(old, "endlineno", None),
        parent=parent,
        parser=getattr(old, "parser", None),
        parser_options=getattr(old, "parser_options", None),
    )


def _owns_its_docstring(value: object) -> bool:
    """
    Check whether a value has a `__doc__` of its own rather than one inherited from its type

    A class and a module both keep `__doc__` in their own `__dict__`, but it documents the
    class or module rather than the name it was assigned to, so both are excluded.

    Parameters
    ----------
    value :
        The runtime value held by an attribute.

    Returns
    -------
    :
        True when the docstring belongs to this value alone, which is the only
        case where it documents the attribute it was assigned to.
    """
    if isinstance(value, (type, ModuleType)):
        return False

    # `object.__getattribute__` rather than `getattr` so that a value which
    # forwards unknown attributes elsewhere cannot answer for its target: a
    # `types.GenericAlias` such as `list[int]` hands `__dict__` to `list`, and a
    # proxy hands it to whatever it wraps.
    try:
        own = object.__getattribute__(value, "__dict__")
    except AttributeError:
        return False
    return "__doc__" in own


@dataclass(frozen=True)
class _LocatedAttr:
    """
    A runtime attribute reached by walking an access path

    `canonical_path` is `None` when the attribute does not report where it
    lives, leaving `access_path` the only path known for it.
    """

    value: object
    name: str
    access_path: str
    canonical_path: str | None


@dataclass(frozen=True)
class _DeclarationOnly:
    """A path that names a declaration carrying no runtime value, e.g. an instance attribute"""

    obj: gf.Object | gf.Alias


@dataclass(frozen=True)
class _Documented:
    """
    The griffe object documenting an attribute, and the path it was loaded from

    `override` is the docstring written under the assignment when that is newer
    than the one the object came with, and `None` when the object's own stands.
    """

    obj: gf.Object | gf.Alias
    path: str
    override: gf.Docstring | None = None


def _same_path(one: str, other: str) -> bool:
    """
    Check whether two paths name the same object, ignoring the `:` or `.` separator

    Parameters
    ----------
    one, other :
        Paths to compare, each in either `module:object` or dotted form.

    Returns
    -------
    :
        True when both name the same object.
    """
    return one.replace(":", ".") == other.replace(":", ".")


def _member_now_at(obj: gf.Object | gf.Alias) -> gf.Object | gf.Alias:
    """
    Read the node that the parent now holds under an object's name

    `replace_docstring` promotes a callable attribute by registering a
    `gf.Function` in its place, which leaves the attribute it was handed stale.
    Only an attribute can be replaced that way, so nothing else is re-read.

    Parameters
    ----------
    obj :
        The node handed to `replace_docstring`.

    Returns
    -------
    :
        The replacement when there is one, otherwise `obj` itself.
    """
    if not isinstance(obj, gf.Attribute) or obj.parent is None:
        return obj
    return obj.parent.members.get(obj.name, obj)


def dynamic_alias(
    path: str,
    loader: gf.GriffeLoader | None = None,
) -> gf.Object | gf.Alias:
    """
    Resolve a Griffe object for `path` via a dynamic import

    Parameters
    ----------
    path :
        Full path to the object, such as `my_package:get_object`.
    loader :
        An existing griffe loader to reuse. A fresh loader is created when omitted.
        An object that the loader's preparation check reports as prepared keeps its
        docstring.

    Returns
    -------
    :
        The node Griffe models at `path`, carrying the runtime docstring. It
        comes back as an alias member of the thing it was accessed through only
        when it lives somewhere else.
    """
    module_path, object_path = _split_path(path)
    module = import_project_module(module_path)

    located = _locate_runtime_attr(module, module_path, object_path, path, loader)
    if isinstance(located, _DeclarationOnly):
        return located.obj

    documented = _load_documenting_object(located, loader)
    replace_docstring(documented.obj, located.value, loader=loader)
    obj = _member_now_at(documented.obj)
    if documented.override is not None and not _is_prepared(obj, loader):
        obj.docstring = _clone_docstring(
            documented.override,
            documented.override.value,
            cast("gf.Object", obj),
        )

    if _same_path(documented.path, located.access_path):
        return obj
    return _alias_into_parent(located, obj, loader)


def _locate_runtime_attr(
    module: ModuleType,
    module_path: str,
    object_path: str | None,
    path: str,
    loader: gf.GriffeLoader | None,
) -> _LocatedAttr | _DeclarationOnly:
    """
    Resolve a runtime attribute, importing requested submodules as needed

    Import a missing submodule if its parent is a package. If a module in the path
    was rebound, retry with the requested module from the static model. Other missing
    attributes fall back to static declarations.

    Parameters
    ----------
    module :
        The already-imported module the walk starts from.
    module_path :
        Dotted path `module` was imported by.
    object_path :
        Dotted path of the attribute within the module, or `None` for the
        module itself.
    path :
        The full path as written, used in error messages.
    loader :
        Loader to read the static model through when the walk finds no runtime
        value.

    Returns
    -------
    :
        The attribute together with the paths it is known by, or the static node
        when the path names a declaration that holds no runtime value.

    Raises
    ------
    KeyError
        When the path names neither a runtime attribute nor a declaration,
        from the static lookup that `_locate_declaration` falls back to.
    ImportError
        When an existing submodule or one of its dependencies cannot be imported.
    AttributeError
        The narrower case of a missing runtime attribute: raised only when
        the static model DOES carry a value for it, so the absence is a
        genuine error rather than a declaration to fall back to.
    """
    if object_path is None:
        return _LocatedAttr(module, module_path.rsplit(".", 1)[-1], module_path, module.__name__)

    names = object_path.split(".")
    value: object = module
    canonical_path: str | None = None

    for index, name in enumerate(names):
        home = _canonical_path(value, ".".join(names[index:]))
        if home is not None:
            canonical_path = home

        try:
            value = getattr(value, name)
        except AttributeError:
            if isinstance(value, ModuleType) and hasattr(value, "__path__"):
                import_path = f"{value.__name__}.{name}"
                try:
                    value = import_project_module(import_path)
                except ModuleNotFoundError as error:
                    # A missing dependency inside an existing submodule is an import failure.
                    if error.name != import_path:
                        raise
                else:
                    continue
            if loader is not None and (isinstance(value, ModuleType) or callable(value)):
                replacement_path = _dynamic_path(path.replace(":", "."), loader)
                modelled_module, remaining = _split_path(replacement_path)
                if isinstance(value, ModuleType):
                    retry = modelled_module not in (module_path, value.__name__)
                else:
                    # Only retry below the module whose binding the callable displaced.
                    binding_path = f"{module_path}.{'.'.join(names[:index])}"
                    retry = modelled_module == binding_path or modelled_module.startswith(
                        f"{binding_path}."
                    )
                if retry:
                    replacement = import_project_module(modelled_module)
                    return _locate_runtime_attr(
                        replacement, modelled_module, remaining, replacement_path, loader
                    )
            return _locate_declaration(canonical_path or path, name, path, loader)

    home = _canonical_path(value, "")
    if home is not None:
        canonical_path = home

    return _LocatedAttr(value, names[-1], path, canonical_path)


def _locate_declaration(
    static_path: str,
    name: str,
    path: str,
    loader: gf.GriffeLoader | None,
) -> _DeclarationOnly:
    """
    Fall back to Griffe's static model for an attribute with no runtime value

    Parameters
    ----------
    static_path :
        Path to read the static model at.
    name :
        Name of the attribute that was missing at runtime, for the error
        message.
    path :
        The full path as written, for the error message.
    loader :
        Loader to read the static model through.

    Returns
    -------
    :
        The static node, when it is a declaration that carries no value of its
        own.

    Raises
    ------
    AttributeError
        When the static model does carry a value, so the missing runtime
        attribute is a genuine absence rather than a declaration.
    """
    obj = get_object(static_path, loader=loader)
    if _has_no_value(obj):
        return _DeclarationOnly(obj)
    raise AttributeError(f"No attribute named `{name}` in the path `{path}`.")


def _load_documenting_object(
    located: _LocatedAttr,
    loader: gf.GriffeLoader | None,
) -> _Documented:
    """
    Load the Griffe object that documents `located`

    A class or a function is documented by the value's own node, wherever it is
    defined, so `Widget = _W` keeps the class's members. A docstring written under the
    assignment gives that name a node of its own: a class that shares the original's
    members, or a function rebuilt from the runtime signature. Each name's page then shows
    only what the author wrote about that name. Every other value, an instance or a module
    or a typing construct, is documented as the attribute it was found at.

    Parameters
    ----------
    located :
        The attribute whose documentation is wanted.
    loader :
        Loader to read the static model through.

    Returns
    -------
    :
        The node that documents the attribute, the path it was read from, and
        the docstring to override its own with. Callers compare that path
        against the access path to decide whether the attribute still needs
        re-exposing.
    """
    authored = _authored_docstring(located.access_path, loader)

    # A documented function is left to the access path, where `replace_docstring`
    # rebuilds it from the runtime signature. A class is copied here instead,
    # since its members cannot be rebuilt from the runtime object.
    if isinstance(located.value, type) or (_is_function(located.value) and authored is None):
        home = _canonical_home(located, loader)
        if home is not None:
            if authored is None:
                return home
            own = _reexpose_class(home.obj, located, loader)
            return _Documented(own, located.access_path, authored)

    try:
        obj = get_object(located.access_path, loader=loader)
    except KeyError:
        # A class re-exported by a bare assignment, such as `ddict = defaultdict`, is only
        # an attribute in the static model, so its members exist only where the class is
        # defined. An authored docstring implies the access path was readable, so the
        # home needs no override.
        home = _canonical_home(located, loader)
        if home is None:
            raise
        return home
    override = authored if _is_function(located.value) else None
    return _Documented(obj, located.access_path, override)


def _reexpose_class(
    obj: gf.Object | gf.Alias,
    located: _LocatedAttr,
    loader: gf.GriffeLoader | None,
) -> gf.Object:
    """
    Register a class node under the name it was accessed by, or reuse a prepared one

    Reuse the node already held under the name when it has been prepared. Otherwise
    register a second node for the class that shares its members but carries the name's
    own docstring, so what an author wrote about one name never shows up on the other's
    page.

    Parameters
    ----------
    obj :
        The class as its defining module models it.
    located :
        The attribute the class was reached as. Its name becomes the new node's.
    loader :
        Loader to read the accessing module or class through.

    Returns
    -------
    :
        The node under the accessed name in the module or class it was reached through:
        the prepared existing node, or the new one.
    """
    parent = _access_parent(located, loader)
    if isinstance(parent, (gf.Module, gf.Class)):
        existing = parent.members.get(located.name)
        if existing is not None and _is_prepared(existing, loader):
            return resolve_alias(existing)
    own = copy(resolve_alias(obj))
    own.name = located.name
    # Only the definition's own re-exports point at the definition.
    own.aliases = {}

    if isinstance(parent, (gf.Module, gf.Class)):
        parent.set_member(located.name, own)
    return own


def _canonical_home(
    located: _LocatedAttr,
    loader: gf.GriffeLoader | None,
) -> _Documented | None:
    """
    Load the Griffe object at the path `located` reports it was defined at

    `None` when that path is unreadable, which covers both a value that cannot
    report a home and one whose `__module__` names a module that cannot be
    imported, typical of PyO3 classes whose Rust `#[pyclass]` lacks
    `module = "..."` so `__module__` defaults to `"builtins"`.

    Parameters
    ----------
    located :
        The attribute whose reported home is wanted.
    loader :
        Loader to read the static model through.

    Returns
    -------
    :
        The node at the canonical path and that path, or `None` when nothing
        can be read there.
    """
    if located.canonical_path is None:
        return None

    try:
        obj = get_object(located.canonical_path, loader=loader)
    except (KeyError, ModuleNotFoundError, ImportError):
        return None

    return _Documented(obj, located.canonical_path)


def _authored_docstring(
    access_path: str,
    loader: gf.GriffeLoader | None,
) -> gf.Docstring | None:
    """
    Read the docstring the author wrote under the assignment at `access_path`

    The first read is remembered per loader, so the docstring outlives the
    attribute it was read from: documenting the name replaces that attribute
    with a function or class node, which no longer carries it.

    Parameters
    ----------
    access_path :
        Path the attribute was reached by.
    loader :
        Loader to read the static model through.

    Returns
    -------
    :
        The docstring, or `None` when the path names something other than an
        attribute, carries a bare assignment, or is absent from the static
        model.
    """
    if loader is not None:
        authored = _AUTHORED_DOCSTRINGS.get(loader, {}).get(access_path)
        if authored is not None:
            return authored

    try:
        obj = get_object(access_path, loader=loader)
    except (KeyError, ModuleNotFoundError, ImportError):
        return None

    if not isinstance(obj, (gf.Attribute, gf.TypeAlias)):
        return None

    authored = obj.docstring
    if authored is not None and loader is not None:
        _AUTHORED_DOCSTRINGS.setdefault(loader, {})[access_path] = authored
    return authored


def _alias_into_parent(
    located: _LocatedAttr,
    obj: gf.Object | gf.Alias,
    loader: gf.GriffeLoader | None,
) -> gf.Alias:
    """
    Re-expose `obj` as an alias member of the object it was accessed through

    Only called when the object lives somewhere other than where it was
    accessed, so the alias can never target its own path.

    Parameters
    ----------
    located :
        The attribute as it was reached. Its access path names the parent, and
        its name becomes the alias's name.
    obj :
        The node to re-expose.
    loader :
        Loader to read the parent through.

    Returns
    -------
    :
        An alias named after the accessed attribute, parented to the module or
        class it was reached through. It is left unparented when the access path
        names something that cannot hold members.
    """
    parent = _access_parent(located, loader)
    if isinstance(parent, (gf.Module, gf.Class, gf.Alias)):
        return gf.Alias(located.name, obj, parent=parent)
    return gf.Alias(located.name, obj)


def _access_parent(
    located: _LocatedAttr,
    loader: gf.GriffeLoader | None,
) -> gf.Object | gf.Alias:
    """
    Load the module or class that `located` was reached through

    Parameters
    ----------
    located :
        The attribute as it was reached, whose access path names the parent.
    loader :
        Loader to read the parent through.

    Returns
    -------
    :
        The node one level up the access path, which is not necessarily
        something that can hold members.
    """
    module_path, object_path = _split_path(located.access_path)

    if object_path is None:
        parent_path = module_path.rsplit(".", 1)[0]
    elif "." in object_path:
        parent_path = f"{module_path}:{object_path.rsplit('.', 1)[0]}"
    else:
        parent_path = module_path

    return get_object(parent_path, loader=loader, dynamic=True)


def _canonical_path(current_part: object, qualname: str) -> str | None:
    """
    Find the path at which a runtime object reports it lives, extended by `qualname`

    `None` when the object reports no home. A module knows its own `__name__`
    but not where its members were defined, so it reports a home only for
    itself. Plain instances carry no `__qualname__` of their own.

    Parameters
    ----------
    current_part :
        The runtime object to ask.
    qualname :
        Dotted names to append to the reported home, empty for the object
        itself.

    Returns
    -------
    :
        The reported path in `module:qualname` form, or `None` when the object
        reports no home.
    """
    if isinstance(current_part, ModuleType):
        return None if qualname else current_part.__name__

    module = getattr(current_part, "__module__", None)
    qualified = getattr(current_part, "__qualname__", None)

    # `callable` rather than `inspect.isfunction` so that PyO3 / C-extension
    # callables (`builtin_function_or_method`, `method-wrapper`) report their
    # canonical home too.
    if not (module and qualified and callable(current_part)):
        return None

    qual_parts = qualname.split(".") if qualname else []
    return module + ":" + ".".join([qualified, *qual_parts])


def _has_no_value(obj: gf.Object | gf.Alias) -> bool:
    """
    Check whether an attribute, or the attribute an alias points to, has no runtime value

    True for class/module attributes with no assigned value, and for
    all instance attributes (which are declaration-only in Griffe's static
    model).

    Parameters
    ----------
    obj :
        The node to test. Anything that is not an attribute is False.

    Returns
    -------
    :
        True when the attribute carries no value of its own.
    """
    obj = resolve_alias(obj)
    if isinstance(obj, gf.Attribute):
        if obj.labels & {"class-attribute", "module-attribute"} and obj.value is None:
            return True
        elif "instance-attribute" in obj.labels:
            return True

    return False


def validate_dynamic(value: object, *, allow_none: bool = False) -> None:
    """
    Check that a `dynamic` value chooses between static and dynamic loading

    Accept `True` or `False`, and accept `None` only when `allow_none` is set, for settings
    that leave the choice to the default. Reject any other value, including an import path:
    `dynamic` selects how an object is inspected, not which object.

    Parameters
    ----------
    value :
        The `dynamic` value to check.
    allow_none :
        Whether `None` is accepted.

    Raises
    ------
    ValueError
        If the value is not accepted.
    """
    if isinstance(value, bool) or (allow_none and value is None):
        return
    raise ValueError(
        f"`dynamic` accepts true or false, got {value!r}. "
        "It selects how an object is inspected, not what it points to."
    )
