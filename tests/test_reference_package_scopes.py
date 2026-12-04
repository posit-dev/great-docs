from __future__ import annotations

import io
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from great_docs import GreatDocs
from great_docs._build import reference
from great_docs._build.log import BuildLog
from great_docs._interlinks.sphinx_inventory import decode
from great_docs._reference import documented
from great_docs.config import ConfigError
from tests.support import (
    StubRemote,
    make_exports,
    make_project,
    make_run,
    prepare_build_directory,
    write_config,
    write_pyproject,
)


@pytest.fixture
def scoped_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Provide a package with a nested class and a separately installed distribution"""
    write_pyproject(tmp_path, "scope-demo")
    package = tmp_path / "scope_demo"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "models.py").write_text(
        'def one():\n    "Use the reference scope"\n\n'
        'class Example:\n    "A scope for methods"\n\n'
        '    def method(self):\n        "Static method summary"\n\n'
        '    method.__doc__ = "Runtime " + "method summary"\n',
        encoding="utf-8",
    )
    tools = package / "tools"
    tools.mkdir()
    (tools / "__init__.py").write_text("", encoding="utf-8")
    (tools / "helpers.py").write_text(
        '__all__ = ["fetch"]\n\ndef fetch():\n    "A public tool"\n',
        encoding="utf-8",
    )
    other_site_packages = tmp_path / "installed"
    other_package = other_site_packages / "scope_extra"
    other_package.mkdir(parents=True)
    (other_package / "__init__.py").write_text(
        'def two():\n    "Use the entry scope"\n\ndef plugin():\n    "Use an absolute path"\n',
        encoding="utf-8",
    )
    metadata = other_site_packages / "scope_extra-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text("Name: scope-extra\nVersion: 1.0\n", encoding="utf-8")

    monkeypatch.syspath_prepend(str(other_site_packages))
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.chdir(tmp_path)
    yield tmp_path
    for name in list(sys.modules):
        if name.split(".", 1)[0] in {"scope_demo", "scope_extra"}:
            sys.modules.pop(name, None)


def test_package_scopes_preserve_written_reference_paths(
    scoped_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resolve reference, section and entry names in their configured scopes"""
    write_config(
        scoped_project,
        {
            "module": "scope_demo",
            "reference": {
                "package": "scope_demo.models",
                "sections": [
                    {
                        "title": "API",
                        "contents": [
                            "one",
                            {"name": "two", "package": "scope_extra"},
                            {"name": "scope_extra.plugin", "package": None},
                        ],
                    },
                    {
                        "title": "Methods",
                        "package": "scope_demo.models.Example",
                        "contents": ["method"],
                    },
                    {
                        "title": "Tools",
                        "package": "scope_demo.tools",
                        "contents": ["helpers"],
                    },
                ],
            },
        },
    )
    docs = GreatDocs(project_path=str(scoped_project))
    docs._remote = StubRemote()
    expected = {
        "scope_demo.models.one": "one",
        "scope_extra.two": "two",
        "scope_extra.plugin": "scope_extra.plugin",
        "scope_demo.models.Example.method": "method",
        "scope_demo.tools.helpers.fetch": "helpers.fetch",
    }

    run = make_run(docs)
    try:
        prepare_build_directory(docs, run)
        sidebar_paths = {
            link["href"]
            for group in run.contributions[0].sidebars[0].contents[1:]
            for link in group["contents"]
        }
        monkeypatch.chdir(docs.layout.build_dir)
        outcome, ref = reference.api(run, docs._config, docs.layout, BuildLog(stream=io.StringIO()))
        assert outcome == "API reference generated"
        assert ref is not None
        assert not ref.static_fallbacks
        assert ref.package == "scope_demo"
        assert sidebar_paths == {f"reference/{page}.qmd" for page in expected.values()}
        for page in expected.values():
            assert (docs.layout.build_dir / f"reference/{page}.qmd").is_file()
        method = docs.layout.build_dir / "reference/method.qmd"
        assert "Runtime method summary" in method.read_text(encoding="utf-8")
        inventory = decode((docs.layout.build_dir / "objects.inv").read_bytes())
        assert {entry.name: entry.uri.split("#")[0] for entry in inventory.entries} == {
            name: f"reference/{page}.html" for name, page in expected.items()
        }
    finally:
        run.close()

    monkeypatch.chdir(scoped_project)
    assert documented.symbol_names(
        docs._config,
        importable_name="scope_demo",
        search_paths=make_project(docs).search_paths(),
        create_sections=make_exports(docs).sections,
    ) == list(expected.values())


def test_null_reference_package_accepts_qualified_names(scoped_project: Path) -> None:
    """Resolve fully qualified names when the site has no default scope"""
    write_config(
        scoped_project,
        {
            "reference": {
                "package": None,
                "sections": [{"title": "Plugins", "contents": ["scope_extra.plugin"]}],
            },
        },
    )
    docs = GreatDocs(project_path=str(scoped_project))

    assert documented.symbol_names(
        docs._config,
        importable_name="scope_demo",
        search_paths=make_project(docs).search_paths(),
        create_sections=make_exports(docs).sections,
    ) == ["scope_extra.plugin"]


@pytest.mark.parametrize(
    "settings",
    [
        {"package": False},
        {"sections": [{"title": "API", "package": "two names", "contents": ["one"]}]},
        {"sections": [{"title": "API", "contents": [{"name": "one", "package": []}]}]},
    ],
)
def test_reference_packages_require_dotted_names_or_null(
    scoped_project: Path, settings: dict[str, object]
) -> None:
    """Identify malformed package scopes before reference discovery"""
    with pytest.raises(ConfigError, match=r"package must be a dotted Python name or null"):
        write_config(scoped_project, {"reference": settings})
