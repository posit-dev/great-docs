"""
Probes of a package that choose `great-docs.yml` settings and check what the renderer can document

`detect_docstring_style` reads docstrings statically. The other probes import the package, so
they run its code: an error that importing user code can raise is caught at this boundary and
counts as a failed probe.
"""

from __future__ import annotations

import inspect
import re
from typing import TYPE_CHECKING, Literal

import griffe as gf

from .._apiref.introspect import ModuleImportError, get_object, import_project_module, make_loader
from .._build.steps import USER_CODE_ERRORS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

DocstringStyle = Literal["numpy", "google", "sphinx"]


# The deepest level of members whose docstrings vote on the style; the package is level 0.
_STYLE_DEPTH = 2

_NUMPY_SECTION = re.compile(
    r"^\s*(Parameters|Returns|Yields|Raises|Examples|Attributes|Methods|See Also|Notes|References|Warnings)\s*\n\s*-{3,}",
    re.MULTILINE,
)
_GOOGLE_SECTION = re.compile(
    r"^\s*(Args|Arguments|Returns|Yields|Raises|Examples|Attributes|Note|Notes|Todo|Warning|Warnings):\s*$",
    re.MULTILINE,
)
_SPHINX_FIELD = re.compile(r"^\s*:(param|type|returns|rtype|raises|var|ivar|cvar)\s", re.MULTILINE)

# How many of the package's exports to import.
_DYNAMIC_SAMPLES = 5
# How many members of each sampled object to resolve.
_DYNAMIC_MEMBER_SAMPLES = 3


def detect_docstring_style(package: gf.Module, *, report: Callable[[str], None]) -> DocstringStyle:
    """
    Choose the docstring style that most of a package's docstrings use

    The docstrings of the package and of its members two levels down vote, skipping aliases. A
    docstring votes NumPy when a section heading is underlined with dashes, Google when a
    heading ends in a colon and none is underlined, and Sphinx when it has a field such as
    `:param x:`. Sphinx wins only with more votes than each other style, and Google only with
    more than NumPy.

    Parameters
    ----------
    package
        The loaded package.
    report
        A callback that receives the vote and the chosen style.

    Returns
    -------
    :
        The chosen style, `"numpy"` when no docstring votes.
    """
    docstrings = _docstrings(package, depth=0)
    if not docstrings:
        report("No docstrings found, defaulting to numpy style")
        return "numpy"

    numpy = google = sphinx = 0
    for docstring in filter(None, docstrings):
        has_numpy = _NUMPY_SECTION.search(docstring) is not None
        numpy += has_numpy
        google += not has_numpy and _GOOGLE_SECTION.search(docstring) is not None
        sphinx += _SPHINX_FIELD.search(docstring) is not None

    if numpy + google + sphinx == 0:
        report("No clear docstring style detected, defaulting to numpy")
        return "numpy"

    report(f"Docstring style detection: numpy={numpy}, google={google}, sphinx={sphinx}")
    style: DocstringStyle
    if sphinx > numpy and sphinx > google:
        style = "sphinx"
    elif google > numpy:
        style = "google"
    else:
        style = "numpy"
    report(f"Detected {style} docstring style")
    return style


def _docstrings(obj: gf.Object, depth: int) -> list[str]:
    """
    Collect the docstrings of an object and its members

    Parameters
    ----------
    obj
        The object.
    depth
        The object's level below the package.

    Returns
    -------
    :
        The docstrings, the object's first, down to `_STYLE_DEPTH` levels below the package.
    """
    found = [obj.docstring.value] if obj.docstring else []
    if depth < _STYLE_DEPTH:
        for member in obj.members.values():
            if not isinstance(member, gf.Alias):
                found.extend(_docstrings(member, depth + 1))
    return found


def _import_warning(path: str, error: ImportError) -> str:
    if isinstance(error, ModuleImportError):
        return str(error)
    return f"Could not import '{path}' ({type(error).__name__}: {error})"


def detect_dynamic_mode(
    package: gf.Module, exports: Iterable[str], *, report: Callable[[str], None]
) -> bool:
    """
    Check whether the renderer can read a package by importing it

    Import the package, then its first few public exports with a few of their own members,
    resolving their aliases. Dynamic mode fails when the package cannot be imported, which is
    reported with a hint, or when an alias forms a cycle. A failed export import is reported
    without switching the package to static analysis.

    Parameters
    ----------
    package
        The loaded package.
    exports
        The names the package exports.
    report
        A callback that receives the verdict.

    Returns
    -------
    :
        `False` if the package cannot be imported or a sampled alias forms a cycle, and `True`
        otherwise.
    """
    try:
        _ = import_project_module(package.path)
    except ImportError as error:
        report(f"Warning: {_import_warning(package.path, error)}; using dynamic: false")
        report(
            "Install the package's dependencies and set `dynamic: true` in great-docs.yml "
            "to document docstrings that are set at runtime"
        )
        return False

    samples = [name for name in exports if not name.startswith("_")][:_DYNAMIC_SAMPLES]
    if not samples:
        return True

    cycles = 0
    for name in samples:
        try:
            obj = get_object(f"{package.path}:{name}", dynamic=True)
            _ = obj.kind
            for member in list(obj.members.values())[:_DYNAMIC_MEMBER_SAMPLES]:
                try:
                    _ = member.kind
                except gf.CyclicAliasError:
                    cycles += 1
                    break
        except gf.CyclicAliasError:
            cycles += 1
        except ImportError as error:
            report(f"Warning: {_import_warning(f'{package.path}:{name}', error)}")
        except (KeyError, *USER_CODE_ERRORS):
            pass

    if cycles:
        report(f"Detected {cycles} cyclic alias error(s), using dynamic: false")
        return False
    report("Dynamic introspection mode works for this package")
    return True


class RendererCheck:
    """
    A check whether the renderer can document an object, given its path

    The first check imports the package. If that succeeds, each object is imported and
    its members are resolved. Check an object with static analysis if its import fails or
    the package could not be imported.

    All checks share a griffe loader, so each module is loaded once.

    Parameters
    ----------
    module_name
        The package's importable name.
    report
        A callback that receives the line reporting a failed import.
    """

    def __init__(self, module_name: str, *, report: Callable[[str], None]) -> None:
        self._module_name = module_name
        self._report = report
        self._loader = make_loader("numpy")
        self._imports: bool | None = None

    def __call__(self, path: str) -> bool:
        """
        Check whether the renderer can document an object

        Parameters
        ----------
        path
            The object's path, in the form `package:Class.method`.

        Returns
        -------
        :
            Whether the object and its members can be read.
        """
        if self._imports is None:
            self._imports = self._import_package()
        try:
            try:
                obj = get_object(path, dynamic=self._imports, loader=self._loader)
            except ImportError as error:
                if not self._imports:
                    raise
                self._report(
                    f"Warning: {_import_warning(path, error)}; checking with static analysis instead"
                )
                obj = get_object(path, loader=self._loader)
            _ = obj.members
            _ = obj.kind
        except (KeyError, *USER_CODE_ERRORS):
            return False
        return True

    def runtime_object(self, path: str) -> gf.Object | gf.Alias | None:
        """
        Load a configured path with dynamic introspection if available
        """
        try:
            obj = get_object(path, dynamic=True, loader=self._loader)
            _ = obj.kind
        except (KeyError, *USER_CODE_ERRORS):
            return None
        return obj

    def exported_function(self, name: str) -> gf.Object | gf.Alias | None:
        """
        Read a function the package exposes under a submodule's name

        Only inspect bindings in the package that already exist at runtime.
        A missing binding does not require importing the candidate submodule.
        """
        if self._imports is None:
            self._imports = self._import_package()
        if not self._imports:
            return None
        try:
            package = import_project_module(self._module_name)
            if not inspect.isroutine(getattr(package, name, None)):
                return None
            obj = get_object(f"{self._module_name}:{name}", dynamic=True, loader=self._loader)
            return obj if obj.kind is gf.Kind.FUNCTION else None
        except (KeyError, *USER_CODE_ERRORS):
            return None

    def _import_package(self) -> bool:
        """
        Import the package, reporting a failure

        Returns
        -------
        :
            Whether the import succeeded.
        """
        try:
            _ = import_project_module(self._module_name)
        except ImportError as error:
            self._report(
                f"Warning: {_import_warning(self._module_name, error)}; "
                "checking methods with static analysis instead"
            )
            return False
        return True
