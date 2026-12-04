"""Named API reference pages and the objects they publish"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from great_docs import GreatDocs
from great_docs._api_evolution.model import ApiSnapshot, SymbolInfo
from great_docs._apiref.spec import SpecPage, SpecSection, unique_page_paths
from great_docs._build import reference
from great_docs._build.log import BuildLog
from great_docs._interlinks.sphinx_inventory import decode
from great_docs._reference import sections
from great_docs._versions.build import _rebuild_api_from_snapshot
from great_docs._versions.model import VersionEntry
from tests.support import StubRemote, make_run, prepare_build_directory, write_config


def test_group_page_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Publish grouped objects and retain working index, sidebar and member links"""
    package = tmp_path / "grouped_api"
    package.mkdir()
    (package / "__init__.py").write_text(
        '''\
class Widget:
    """Example widget."""

    def run(self):
        """Run the widget."""

def reset():
    """Reset the widget."""

def inspect():
    """Inspect the widget."""
''',
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "grouped_api"\nversion = "0.1"\n')
    write_config(
        tmp_path,
        {
            "dynamic": False,
            "reference": {
                "output": "api/python",
                "sections": [
                    {
                        "title": "Widgets",
                        "contents": [
                            {"name": "Widget", "members": ["run"], "members_on_same_page": False},
                            {
                                "kind": "page",
                                "path": "tools/actions",
                                "summary": {"name": "Widget actions", "desc": "Run or reset."},
                                "contents": ["Widget.run", {"name": "reset", "members": False}],
                            },
                            {"kind": "page", "path": "inspection", "contents": ["inspect"]},
                        ],
                    },
                ],
            },
        },
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path))
    docs = GreatDocs(project_path=str(tmp_path))
    docs._remote = StubRemote()
    run = make_run(docs)
    prepare_build_directory(docs, run)
    assert run.api_spec is not None
    sidebar = sections.sidebar(docs._config, run.api_spec)
    assert sidebar.contents[1]["contents"] == [
        {"text": "Widget", "href": "api/python/Widget.qmd"},
        {"text": "Widget actions", "href": "api/python/tools/actions.qmd"},
        {"text": "inspection", "href": "api/python/inspection.qmd"},
    ]

    monkeypatch.chdir(docs.layout.build_dir)
    outcome, ref = reference.api(run, docs._config, docs.layout, BuildLog(stream=io.StringIO()))
    assert outcome == "API reference generated"
    assert ref is not None
    try:
        directory = docs.layout.build_dir / "api/python"
        assert {page.path for page in ref.manifest.pages} == {
            "Widget",
            "tools/actions",
            "inspection",
        }
        actions = (directory / "tools/actions.qmd").read_text(encoding="utf-8")
        assert "title: Widget actions" in actions
        assert "Run the widget." in actions
        assert "Reset the widget." in actions
        assert "#grouped_api.Widget.run" in actions
        assert "#grouped_api.reset" in actions
        inspection = (directory / "inspection.qmd").read_text(encoding="utf-8")
        assert "title: inspection" in inspection
        assert "#grouped_api.inspect" in inspection
        assert "[Widget actions](tools/actions.qmd)" in (directory / "index.qmd").read_text()
        assert "tools/actions.qmd#grouped_api.Widget.run" in (directory / "Widget.qmd").read_text()

        inventory = decode((docs.layout.build_dir / "objects.inv").read_bytes())
        assert {entry.name: entry.uri for entry in inventory.entries} == {
            "grouped_api.Widget": "api/python/Widget.html#grouped_api.Widget",
            "grouped_api.Widget.run": "api/python/tools/actions.html#grouped_api.Widget.run",
            "grouped_api.reset": "api/python/tools/actions.html#grouped_api.reset",
            "grouped_api.inspect": "api/python/inspection.html#grouped_api.inspect",
        }
    finally:
        ref.close()


@pytest.mark.parametrize("path", ["../actions", "/actions", "", "actions.qmd", "tools//actions"])
def test_group_page_validates_path(path: str) -> None:
    """Require a safe path within the reference directory"""
    with pytest.raises(ValueError, match="must be relative to the reference directory"):
        SpecPage.make({"kind": "page", "path": path, "contents": ["run"]})


@pytest.mark.parametrize("contents", [[], "run", [{"kind": "page", "path": "nested"}]])
def test_group_page_requires_named_objects(contents: object) -> None:
    """Reject empty groups and groups with non-object entries"""
    with pytest.raises(ValueError, match="Reference page|Each entry"):
        SpecPage.make({"kind": "page", "path": "actions", "contents": contents})


@pytest.mark.parametrize(
    "other", ["actions", "ACTIONS", {"kind": "page", "path": "actions", "contents": ["reset"]}]
)
def test_group_page_requires_unique_path(other: object) -> None:
    """Report a name collision before writing either reference page"""
    group = SpecPage.make({"kind": "page", "path": "actions", "contents": ["run"]})
    for contents in ([other, group], [group, other]):
        with pytest.raises(ValueError, match="Reference page `actions` conflicts"):
            unique_page_paths([SpecSection(title="API", contents=contents)])


def test_group_page_cannot_replace_index() -> None:
    """Reserve the reference index when validating a grouped page's path"""
    group = SpecPage.make({"kind": "page", "path": "index", "contents": ["run"]})
    with pytest.raises(ValueError, match="Reference page `index` conflicts"):
        unique_page_paths([SpecSection(title="API", contents=[group])])


def test_historical_reference_replaces_live_group_pages(tmp_path: Path) -> None:
    """Rebuild a reference from historical symbols without publishing live groups"""
    destination = tmp_path / "site"
    ref_dir = destination / "reference"
    (ref_dir / "tools").mkdir(parents=True)
    (ref_dir / "tools/actions.qmd").write_text("Live group", encoding="utf-8")
    (ref_dir / "run.qmd").write_text("# Newer symbols {.doc-heading}", encoding="utf-8")
    (ref_dir / "index.qmd").write_text(
        "[Actions](tools/actions.qmd){.doc-label}\n", encoding="utf-8"
    )
    snapshot = tmp_path / "snapshot.json"
    ApiSnapshot(
        version="1.0",
        package_name="widgets",
        symbols={"run": SymbolInfo(name="run", kind="function")},
    ).save(snapshot)
    quarto_config = {
        "api-reference": {
            "sections": [
                {
                    "title": "Widgets",
                    "contents": [
                        {"kind": "page", "path": "tools/actions", "contents": ["run", "reset"]},
                        {"kind": "page", "path": "run", "contents": ["preview"]},
                    ],
                }
            ]
        },
        "website": {
            "sidebar": [
                {
                    "contents": [
                        {"text": "API Index", "href": "reference/index.qmd"},
                        {"text": "Actions", "href": "reference/tools/actions.qmd"},
                    ]
                },
            ]
        },
    }
    pages = _rebuild_api_from_snapshot(
        destination, snapshot, VersionEntry(tag="1.0", label="1.0"), quarto_config=quarto_config
    )
    assert set(pages) == {"reference/index.html", "reference/run.html"}
    assert not (ref_dir / "tools/actions.qmd").exists()
    assert "Newer symbols" not in (ref_dir / "run.qmd").read_text()
    assert "[run](run.qmd)" in (ref_dir / "index.qmd").read_text()
    assert quarto_config["website"]["sidebar"][0]["contents"] == [
        {"text": "API Index", "href": "reference/index.qmd"}
    ]
