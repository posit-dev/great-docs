"""
Member selection and placement through authored reference configuration
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

from great_docs import GreatDocs
from great_docs._apiref.api_reference import APIReference
from great_docs._apiref.spec import ReferenceSpec, SpecObject, SpecOptions
from great_docs._build import reference
from great_docs._build.log import BuildLog
from great_docs._interlinks.sphinx_inventory import decode
from great_docs._reference import sections
from great_docs._yaml import split_front_matter
from tests.support import (
    StubRemote,
    make_run,
    prepare_build_directory,
    write_config,
)


@pytest.mark.parametrize("value", ["embedded", "separate", "linked", "flat"])
def test_legacy_children_has_migration_error(tmp_path: Path, value: str) -> None:
    """
    Reject `children` with guidance on selecting and placing members
    """
    sections = [{"title": "API", "contents": [{"name": "Widget", "children": value}]}]
    with pytest.raises(ValueError, match="children.*members_on_same_page.*members"):
        APIReference(write_config(tmp_path), ReferenceSpec("unused", sections))


@pytest.mark.parametrize("value", [None, "false", 0, 1, 5])
def test_entry_members_on_same_page_requires_boolean(value: object) -> None:
    """
    Require a boolean for an entry's member placement
    """
    with pytest.raises(ValueError, match="members_on_same_page.*true or false"):
        SpecObject(name="Widget", members_on_same_page=value)
    with pytest.raises(ValueError, match="members_on_same_page.*true or false"):
        SpecOptions().replace(members_on_same_page=value)


def test_entry_members_on_same_page_overrides_inherited_options() -> None:
    """
    Inherit member placement unless the entry sets its own value
    """
    base = SpecOptions(members_on_same_page=False)
    assert SpecObject(name="Widget").members_on_same_page is True
    assert SpecObject(name="Widget").with_defaults(base).members_on_same_page is False
    assert (
        SpecObject(name="Widget", members_on_same_page=True)
        .with_defaults(base)
        .members_on_same_page
        is True
    )


def test_entry_rejects_global_compatibility_key() -> None:
    """
    Reject `inline_methods` on an individual reference entry
    """
    with pytest.raises(ValueError, match="members_on_same_page"):
        SpecObject(name="Widget", inline_methods=False)


@pytest.mark.parametrize("discovery", [False, True])
@pytest.mark.parametrize("members", [True, False, ["load"]])
def test_reference_translators_keep_members_on_same_page(
    discovery: bool, members: bool | list[str]
) -> None:
    """
    Preserve explicit page placement alongside member selection
    """
    entry = {"name": "DataProcessor", "members": members, "members_on_same_page": False}
    authored = [{"title": "API", "contents": [entry]}]
    result = (
        sections.from_explicit_config(authored, {})
        if discovery
        else sections.from_reference_config(authored)
    )
    expected = {"name": "DataProcessor", "members_on_same_page": False}
    if members is not True:
        expected["members"] = [] if members is False else members
    assert result[0]["contents"] == [expected]


@pytest.mark.parametrize("discovery", [False, True])
def test_reference_translators_reject_children(discovery: bool) -> None:
    """
    Reject `children` in the authored reference configuration
    """
    authored = [{"title": "API", "contents": [{"name": "Widget", "children": "linked"}]}]
    with pytest.raises(ValueError, match="children.*members_on_same_page.*members"):
        if discovery:
            sections.from_explicit_config(authored, {})
        else:
            sections.from_reference_config(authored)


@pytest.mark.parametrize("discovery", [False, True])
def test_reference_translators_reject_global_compatibility_key(discovery: bool) -> None:
    """
    Reject `inline_methods` in individual reference entries
    """
    authored = [{"title": "API", "contents": [{"name": "Widget", "inline_methods": False}]}]
    with pytest.raises(ValueError, match="members_on_same_page"):
        if discovery:
            sections.from_explicit_config(authored, {})
        else:
            sections.from_reference_config(authored)


@pytest.mark.parametrize("members_on_same_page", [True, False, None])
@pytest.mark.parametrize(
    "global_placement,limit,automatic_same_page",
    [(None, 1, False), (None, 2, True), (True, 0, True), (False, 100, False)],
)
@pytest.mark.parametrize("members", [False, ["load", "summary"]])
@pytest.mark.parametrize("dynamic", [False, True])
def test_authored_yaml_places_synthetic_methods_on_requested_pages(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    members_on_same_page: bool | None,
    global_placement: bool | None,
    limit: int,
    automatic_same_page: bool,
    members: bool | list[str],
    dynamic: bool,
) -> None:
    """
    Preserve selected members and page placement through the build
    """
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "test-packages"))
    from synthetic.catalog import get_spec
    from synthetic.generator import generate_package

    package_root = generate_package(get_spec("gdtest_big_class"), tmp_path)
    monkeypatch.syspath_prepend(str(package_root))
    monkeypatch.delitem(sys.modules, "gdtest_big_class", raising=False)
    entry: dict[str, object] = {"name": "DataProcessor", "members": members}
    if members_on_same_page is not None:
        entry["members_on_same_page"] = members_on_same_page
    write_config(
        package_root,
        {
            "dynamic": dynamic,
            "members_on_same_page": global_placement,
            "max_members_on_same_page": limit,
            "reference": [{"title": "API", "contents": [entry]}],
        },
    )
    docs = GreatDocs(project_path=str(package_root))
    docs._remote = StubRemote()
    monkeypatch.chdir(package_root)
    run = make_run(docs)
    prepare_build_directory(docs, run)
    configured_entry = run.api_spec.sections[0]["contents"][0]
    if members_on_same_page is None:
        assert "members_on_same_page" not in configured_entry
    monkeypatch.chdir(docs.layout.build_dir)
    outcome, ref = reference.api(run, docs._config, docs.layout, BuildLog(stream=io.StringIO()))

    assert outcome == "API reference generated"
    assert ref is not None
    reference_dir = docs.layout.build_dir / "reference"
    class_page = (reference_dir / "DataProcessor.qmd").read_text(encoding="utf-8")
    method_pages = {page.path for page in ref.manifest.pages if page.path != "DataProcessor"}
    entries = decode((docs.layout.build_dir / "objects.inv").read_bytes()).entries
    if members is False:
        assert method_pages == set()
        assert {entry.name for entry in entries} == {"gdtest_big_class.DataProcessor"}
        return
    load_entry = next(
        entry for entry in entries if entry.name == "gdtest_big_class.DataProcessor.load"
    )
    expected_same_page = (
        members_on_same_page if members_on_same_page is not None else automatic_same_page
    )
    if expected_same_page:
        assert method_pages == set()
        assert "Load data from a file path" in class_page
        assert load_entry.uri.startswith("reference/DataProcessor.html#")
    else:
        assert len(method_pages) == 2
        load_page = next(path for path in method_pages if path.endswith("DataProcessor.load"))
        assert f"{load_page}.qmd)" in class_page
        assert f"{load_page}.qmd#" not in class_page
        assert "Path to the data file" not in class_page
        assert "Path to the data file" in (reference_dir / f"{load_page}.qmd").read_text(
            encoding="utf-8"
        )
        assert load_entry.uri == f"reference/{load_page}.html"
    assert "DataProcessor Methods" not in (reference_dir / "index.qmd").read_text(encoding="utf-8")


def test_member_pages_name_the_sidebar_page_they_belong_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Point each member page at the page the sidebar lists for its class
    """
    _ = (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "nested_api"\n', encoding="utf-8"
    )
    _ = (tmp_path / "nested_api.py").write_text(
        '''"""A package."""

class Outer:
    """An outer class."""

    def run(self):
        """Run."""

    class Inner:
        """An inner class."""
''',
        encoding="utf-8",
    )
    _ = write_config(
        tmp_path,
        {
            "module": "nested_api",
            "dynamic": False,
            "members_on_same_page": False,
            "reference": [{"title": "API", "contents": ["Outer"]}],
        },
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    docs = GreatDocs(project_path=str(tmp_path))
    docs._remote = StubRemote()
    run = make_run(docs)
    prepare_build_directory(docs, run)
    monkeypatch.chdir(docs.layout.build_dir)
    _ = reference.api(run, docs._config, docs.layout, BuildLog(stream=io.StringIO()))

    named = {}
    for path in Path("reference").glob("*.qmd"):
        meta = split_front_matter(path.read_text(encoding="utf-8"))[0]
        named[path.stem] = (meta.get("sidebar"), meta.get("gd-sidebar-page"))
    member = ("reference", "reference/Outer.qmd")
    assert named == {
        "index": (None, None),
        "Outer": (None, None),
        "nested_api.Outer.run": member,
        "nested_api.Outer.Inner": member,
    }
