"""
Reference lookup through submodules that the package root does not import
"""

from __future__ import annotations

import importlib
import io
import sys
from collections.abc import Iterator
from pathlib import Path

import griffe
import pytest

from great_docs import GreatDocs
from great_docs._apiref.introspect import get_object
from great_docs._apiref.resolve import _join_path
from great_docs._build import reference
from great_docs._build.log import BuildLog
from great_docs._build.steps import BuildError, Skipped
from great_docs._interlinks.sphinx_inventory import decode
from great_docs._reference.discovery import categorise_references
from great_docs._reference.exports import Exports
from tests.support import StubRemote, make_run, prepare_build_directory, write_config


@pytest.fixture
def package_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """
    Create an importable package whose submodules provide runtime documentation
    """
    package = tmp_path / "lookup_pkg"
    package.mkdir()
    (package / "__init__.py").write_text("declaration: int\nremoved = 1\ndel removed\n")
    function = (
        'def censor(value):\n    """Static censor documentation"""\n    return value\n'
        'censor.__doc__ = "Runtime " + "censor documentation"\n'
    )
    (package / "bounds.py").write_text(function)
    nested = package / "nested"
    nested.mkdir()
    (nested / "__init__.py").write_text("")
    (nested / "tools.py").write_text(function)
    (package / "broken.py").write_text("import lookup_dependency_missing\n" + function)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "lookup-pkg"\nversion = "1.0.0"\n')
    monkeypatch.syspath_prepend(str(tmp_path))
    yield tmp_path
    for name in list(sys.modules):
        if name == "lookup_pkg" or name.startswith("lookup_pkg."):
            sys.modules.pop(name, None)


@pytest.fixture
def shadowed_package(package_root: Path) -> Path:
    package = package_root / "lookup_pkg"
    (package / "__init__.py").write_text(
        "from .exported import exported\nfrom .support import example\n"
    )
    (package / "exported").mkdir()
    (package / "exported" / "__init__.py").write_text(
        "from .implementation import exported\n"
        "from ..support import example\n"
        "from ..support import example as module_only\n"
    )
    (package / "exported" / "implementation.py").write_text(
        'def exported(value):\n    """Static export documentation"""\n    return value\n'
        'exported.__doc__ = "Runtime " + "export documentation"\n'
        'def attached():\n    """Callable attribute documentation"""\n'
        "exported.example = attached\n"
    )
    (package / "support.py").write_text('__all__ = ["example"]\ndef example(): pass\n')
    return package_root


def test_discovery_keeps_a_function_that_shadows_its_submodule(shadowed_package: Path) -> None:
    write_config(shadowed_package, {"module": "lookup_pkg"})
    exports = Exports.make(GreatDocs(project_path=str(shadowed_package)).layout)

    names = exports.names("lookup_pkg")
    assert names is not None
    assert "exported" in names
    categories = exports.categorise("lookup_pkg", names)
    assert "exported" in categories["functions"]
    assert "exported.exported" not in categories["functions"]
    bare = [{"title": "API", "contents": ["exported"]}]
    assert categorise_references(exports.package("lookup_pkg"), bare)["functions"] == ["exported"]


@pytest.mark.parametrize("dynamic", [False, True])
def test_lookup_preserves_both_paths_to_a_shadowing_function(
    shadowed_package: Path, dynamic: bool
) -> None:
    for path in ["lookup_pkg:exported", "lookup_pkg:exported.exported"]:
        export = get_object(path, dynamic=dynamic)
        assert export.kind is griffe.Kind.FUNCTION
        assert export.docstring is not None
        expected = "Runtime export documentation" if dynamic else "Static export documentation"
        assert export.docstring.value == expected

    module = get_object("lookup_pkg.exported", dynamic=dynamic)
    assert module.kind is griffe.Kind.MODULE


def test_dynamic_lookup_keeps_the_module_parent_for_a_nested_alias(shadowed_package: Path) -> None:
    obj = get_object("lookup_pkg:exported.module_only", dynamic=True)
    assert obj.path == "lookup_pkg.exported.module_only"


def test_dynamic_lookup_prefers_an_existing_callable_attribute(shadowed_package: Path) -> None:
    obj = get_object("lookup_pkg:exported.example", dynamic=True)
    assert obj.kind is griffe.Kind.FUNCTION
    assert obj.docstring is not None
    assert obj.docstring.value == "Callable attribute documentation"


def test_init_keeps_a_function_reexported_via_a_wildcard(shadowed_package: Path) -> None:
    package = shadowed_package / "lookup_pkg"
    (package / "__init__.py").write_text(
        "from .charts import chart\nfrom .support import example\n"
    )
    (package / "charts").mkdir()
    (package / "charts" / "__init__.py").write_text("from .chart import *\n")
    (package / "charts" / "chart.py").write_text("def chart(): pass\n")
    config = {
        "module": "lookup_pkg",
        "reference": [{"title": "API", "contents": ["chart"]}],
    }
    write_config(shadowed_package, config)
    exports = Exports.make(GreatDocs(project_path=str(shadowed_package)).layout)

    names = exports.names("lookup_pkg")
    assert names is not None
    assert "chart" in names
    assert "chart" in exports.categorise("lookup_pkg", names)["functions"]
    sections = exports.sections("lookup_pkg")
    assert sections is not None
    assert sections[0]["contents"] == ["chart"]


@pytest.mark.parametrize("name", ["bounds.censor", "nested.tools.censor"])
def test_dynamic_lookup_imports_only_the_requested_submodules(
    package_root: Path, name: str
) -> None:
    """
    Use runtime documentation without requiring root-package imports
    """
    package = importlib.import_module("lookup_pkg")
    assert not hasattr(package, name.split(".", 1)[0])
    obj = get_object(f"lookup_pkg:{name}", dynamic=True)
    assert obj.path == f"lookup_pkg.{name}"
    assert obj.docstring is not None
    assert obj.docstring.value == "Runtime censor documentation"
    assert "lookup_pkg.broken" not in sys.modules


def test_dynamic_lookup_recovers_a_module_below_a_rebound_package(package_root: Path) -> None:
    package = package_root / "lookup_pkg"
    (package / "nested" / "implementation.py").write_text("sentinel = True\n")
    (package / "__init__.py").write_text("from .nested import implementation as nested\n")

    obj = get_object("lookup_pkg:nested.tools.censor", dynamic=True)

    assert obj.path == "lookup_pkg.nested.tools.censor"
    assert obj.docstring is not None
    assert obj.docstring.value == "Runtime censor documentation"


def test_submodule_import_preserves_missing_dependency_errors(package_root: Path) -> None:
    """
    Report an import failure inside the requested submodule
    """
    with pytest.raises(ModuleNotFoundError) as error:
        get_object("lookup_pkg:broken.censor", dynamic=True)
    assert error.value.name == "lookup_dependency_missing"


@pytest.mark.parametrize("error_type", [KeyboardInterrupt, SystemExit])
def test_submodule_import_propagates_process_control(
    package_root: Path, error_type: type[BaseException]
) -> None:
    (package_root / "lookup_pkg" / "broken.py").write_text(f"raise {error_type.__name__}\n")

    with pytest.raises(error_type):
        get_object("lookup_pkg:broken.censor", dynamic=True)


@pytest.mark.parametrize("name", ["absent.censor", "bounds.absent"])
def test_absent_names_still_fail_lookup(package_root: Path, name: str) -> None:
    """
    Keep missing-module and missing-member failures visible
    """
    with pytest.raises(KeyError, match="absent"):
        get_object(f"lookup_pkg:{name}", dynamic=True)


def test_missing_runtime_values_keep_declaration_rules(package_root: Path) -> None:
    """
    Retain declarations while rejecting deleted runtime values
    """
    declaration = get_object("lookup_pkg:declaration", dynamic=True)
    assert declaration.name == "declaration"
    with pytest.raises(AttributeError, match="No attribute named `removed`"):
        get_object("lookup_pkg:removed", dynamic=True)


@pytest.mark.parametrize(
    ("package", "name", "expected"),
    [
        ("lookup_pkg", "lookup_pkg.bounds.censor", "lookup_pkg:bounds.censor"),
        ("lookup_pkg", "lookup_pkg_extra.censor", "lookup_pkg:lookup_pkg_extra.censor"),
        (None, "lookup_pkg.bounds:censor", "lookup_pkg.bounds:censor"),
        ("lookup_pkg", "lookup_pkg.bounds:censor", "lookup_pkg.bounds:censor"),
        ("lookup_pkg", "bounds:censor", "lookup_pkg.bounds:censor"),
        ("lookup_pkg:Widget", "method", "lookup_pkg:Widget.method"),
    ],
)
def test_reference_paths_preserve_package_boundaries(
    package: str | None, name: str, expected: str
) -> None:
    """
    Remove only a reference's own package prefix
    """
    assert _join_path(package, name) == expected


def test_qualified_references_have_the_same_categories(
    package_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Accept fully qualified entries when validating an installed package
    """
    monkeypatch.setattr("great_docs._reference.discovery._installed_version", lambda name: "1.0.0")
    package = griffe.load("lookup_pkg", search_paths=[package_root])
    relative = [{"title": "API", "contents": ["bounds.censor"]}]
    qualified = [{"title": "API", "contents": ["lookup_pkg.bounds.censor"]}]
    assert categorise_references(package, qualified) == categorise_references(package, relative)


@pytest.mark.parametrize("qualified", [False, True])
def test_dynamic_reference_build_uses_runtime_submodule_docs(
    package_root: Path, monkeypatch: pytest.MonkeyPatch, qualified: bool
) -> None:
    """
    Generate dynamic reference pages without a static-analysis retry
    """
    name = "lookup_pkg.bounds.censor" if qualified else "bounds.censor"
    write_config(
        package_root,
        {
            "module": "lookup_pkg",
            "dynamic": True,
            "reference": [{"title": "API", "contents": [name]}],
        },
    )
    docs = GreatDocs(project_path=str(package_root))
    docs._remote = StubRemote()
    monkeypatch.chdir(package_root)
    run = make_run(docs)
    prepare_build_directory(docs, run)
    monkeypatch.chdir(docs.layout.build_dir)
    stream = io.StringIO()
    outcome, ref = reference.api(run, docs._config, docs.layout, BuildLog(stream=stream))
    assert outcome == "API reference generated"
    assert ref is not None
    assert "whole API reference" not in stream.getvalue()
    page = docs.layout.build_dir / "reference" / f"{name}.qmd"
    assert "Runtime censor documentation" in page.read_text(encoding="utf-8")


@pytest.fixture
def runtime_exports(package_root: Path) -> Path:
    package = package_root / "lookup_pkg"
    (package / "__init__.py").write_text('from . import api\nglobals().update({"alias": api})\n')
    (package / "api.py").write_text(
        "from .bounds import censor\n"
        "exports = dict(public_censor=censor)\n"
        "globals().update(exports)\n"
    )
    metadata = package_root / "lookup_pkg-1.0.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text("Name: lookup-pkg\nVersion: 1.0.0\n")
    return package_root


@pytest.mark.parametrize(
    ("scope", "name", "enabled_at", "public_name"),
    [
        ("lookup_pkg.api", "public_censor", "site", "lookup_pkg.api.public_censor"),
        ("lookup_pkg.api", "public_censor", "section", "lookup_pkg.api.public_censor"),
        ("lookup_pkg.api", "public_censor", "entry", "lookup_pkg.api.public_censor"),
        ("lookup_pkg.api", "public_censor", "grouped entry", "lookup_pkg.api.public_censor"),
        ("lookup_pkg.api", "lookup_pkg.api.public_censor", "entry", "lookup_pkg.api.public_censor"),
        ("lookup_pkg", "alias.public_censor", "site", "lookup_pkg.alias.public_censor"),
        ("lookup_pkg.alias", "public_censor", "section", "lookup_pkg.alias.public_censor"),
        (None, "lookup_pkg.alias.public_censor", "site", "lookup_pkg.alias.public_censor"),
    ],
)
def test_runtime_only_reference_keeps_its_public_name(
    runtime_exports: Path,
    monkeypatch: pytest.MonkeyPatch,
    scope: str | None,
    name: str,
    enabled_at: str,
    public_name: str,
) -> None:
    section: dict[str, object] = {"title": "API", "package": scope, "contents": [name]}
    if enabled_at == "section":
        section["dynamic"] = True
    elif enabled_at in ("entry", "grouped entry"):
        entry: dict[str, object] = {"name": name, "dynamic": True}
        if name.startswith("lookup_pkg."):
            entry["package"] = None
        if enabled_at == "grouped entry":
            section["contents"] = [{"kind": "page", "path": "group", "contents": [entry]}]
        else:
            section["contents"] = [entry]
    write_config(
        runtime_exports,
        {"module": "lookup_pkg", "dynamic": enabled_at == "site", "reference": [section]},
    )
    docs = GreatDocs(project_path=str(runtime_exports))
    docs._remote = StubRemote()
    monkeypatch.chdir(runtime_exports)

    run = make_run(docs)
    try:
        prepare_build_directory(docs, run)
        monkeypatch.chdir(docs.layout.build_dir)
        outcome, ref = reference.api(run, docs._config, docs.layout, BuildLog(stream=io.StringIO()))
        assert outcome == "API reference generated"
        assert ref is not None
        page = "group" if enabled_at == "grouped entry" else name
        assert (
            "Runtime censor documentation"
            in (docs.layout.build_dir / "reference" / f"{page}.qmd").read_text()
        )
        inventory = decode((docs.layout.build_dir / "objects.inv").read_bytes())
        [obj] = [entry for entry in inventory.entries if entry.name == public_name]
        assert obj.uri.split("#")[0] == f"reference/{page}.html"
    finally:
        run.close()


@pytest.mark.parametrize(
    ("site_dynamic", "section_dynamic", "entry_dynamic", "name"),
    [
        (False, False, False, "public_censor"),
        (True, False, None, "public_censor"),
        (True, True, False, "public_censor"),
        (True, True, True, "missing_censor"),
    ],
)
def test_reference_validation_reports_missing_names_in_the_configured_mode(
    runtime_exports: Path,
    site_dynamic: bool,
    section_dynamic: bool,
    entry_dynamic: bool | None,
    name: str,
) -> None:
    entry = {"name": name, "dynamic": entry_dynamic} if entry_dynamic is not None else name
    write_config(
        runtime_exports,
        {
            "module": "lookup_pkg",
            "dynamic": site_dynamic,
            "reference": [
                {"package": "lookup_pkg.api", "dynamic": section_dynamic, "contents": [entry]}
            ],
        },
    )
    exports = Exports.make(GreatDocs(project_path=str(runtime_exports)).layout)
    with pytest.raises(BuildError, match=f"Configured reference item.*`{name}`"):
        exports.sections("lookup_pkg")


def test_reference_with_an_unimportable_submodule_keeps_other_entries_dynamic(
    package_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_config(
        package_root,
        {
            "module": "lookup_pkg",
            "dynamic": True,
            "reference": [{"title": "API", "contents": ["broken.censor", "bounds.censor"]}],
        },
    )
    docs = GreatDocs(project_path=str(package_root))
    docs._remote = StubRemote()
    monkeypatch.chdir(package_root)
    run = make_run(docs)
    try:
        prepare_build_directory(docs, run)
        monkeypatch.chdir(docs.layout.build_dir)
        stream = io.StringIO()
        outcome, ref = reference.api(run, docs._config, docs.layout, BuildLog(stream=stream))
        assert outcome == "API reference generated"
        assert ref is not None
        [fallback] = ref.static_fallbacks
        assert fallback.path == "lookup_pkg:broken.censor"
        assert "lookup_dependency_missing" in fallback.reason
        assert "lookup_pkg:broken.censor" in stream.getvalue()
        pages = docs.layout.build_dir / "reference"
        assert "Static censor documentation" in (pages / "broken.censor.qmd").read_text()
        assert "Runtime censor documentation" in (pages / "bounds.censor.qmd").read_text()
    finally:
        run.close()


def test_build_prepares_reference_when_importing_the_root_raises(
    package_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (package_root / "lookup_pkg" / "__init__.py").write_text(
        'raise Exception("unsupported platform")\n'
    )
    write_config(
        package_root,
        {
            "module": "lookup_pkg",
            "dynamic": True,
            "reference": [{"title": "API", "contents": ["bounds.censor"]}],
        },
    )
    docs = GreatDocs(project_path=str(package_root))
    docs._remote = StubRemote()
    monkeypatch.chdir(package_root)
    run = make_run(docs)
    try:
        prepare_build_directory(docs, run)
        monkeypatch.chdir(docs.layout.build_dir)
        stream = io.StringIO()
        outcome, ref = reference.api(run, docs._config, docs.layout, BuildLog(stream=stream))
        assert outcome == "API reference generated"
        assert ref is not None
        assert (
            "Could not import 'lookup_pkg' (Exception: unsupported platform)" in stream.getvalue()
        )
        page = docs.layout.build_dir / "reference" / "bounds.censor.qmd"
        assert "Static censor documentation" in page.read_text()
    finally:
        run.close()
