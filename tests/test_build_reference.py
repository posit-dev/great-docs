"""
Tests for reference page generation and source links
"""

from __future__ import annotations

import io
import json
import shutil
import sys
from contextlib import AbstractContextManager
from pathlib import Path
from textwrap import dedent
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml

from great_docs import GreatDocs
from great_docs._apiref.api_reference import APIReference
from great_docs._apiref.spec import ReferenceSpec
from great_docs._build import reference
from great_docs._build.log import BuildLog
from great_docs._build.ownership import QUARTO_YML_HEADER
from great_docs._build.pipeline import Run
from great_docs._build.steps import Outcome, Skipped
from great_docs._interlinks.sphinx_inventory import decode
from great_docs._reference import discovery_cache
from great_docs._reference import sections as reference_sections
from great_docs._reference.exports import Exports
from great_docs._website import quarto_yml
from great_docs._website.ai_agents import llms_txt
from tests.support import (
    StubRemote,
    WriteExtension,
    make_run,
    prepare_build_directory,
    reference_spec,
    update_quarto_config,
    write_config,
    write_pyproject,
)


def test_reference_sidebar_opt_out_keeps_the_navbar_link(tmp_path: Path) -> None:
    config = write_config(tmp_path, "reference: {sidebar: false, output: api, title: API Docs}")
    spec = ReferenceSpec("demo", [])

    contribution = reference_sections.contribution(config, spec)

    assert contribution.sidebars == ()
    assert [link.href for link in contribution.navbar] == ["api/index.qmd"]
    assert [link.text for link in contribution.navbar] == ["API Docs"]


@pytest.mark.parametrize(
    ("sidebar", "labels"),
    [
        (False, ["Widget", "Widget.resize", "load_data"]),
        (True, ["Widget", "Widget.resize()", "load_data()"]),
    ],
)
def test_reference_sidebar_adds_parentheses_to_functions_when_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sidebar: bool, labels: list[str]
):
    package = tmp_path / "sidebar_parentheses"
    package.mkdir()
    (package / "__init__.py").write_text(
        dedent('''
            class Widget:
                """A widget."""

                def resize(self):
                    """Resize it."""

            def load_data():
                """Load data."""
        '''),
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    config = write_config(
        tmp_path, {"dynamic": False, "add_function_parentheses": {"sidebar": sidebar}}
    )
    spec = ReferenceSpec(
        "sidebar_parentheses",
        [{"title": "API", "contents": ["Widget", "Widget.resize", "load_data"]}],
    )

    contents = reference_sections.sidebar(config, spec).contents

    assert [link["text"] for link in contents[1]["contents"]] == labels


@pytest.mark.parametrize("dynamic", [False, True])
def test_case_collision_links_match_pages_from_an_uninstalled_source_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dynamic: bool
) -> None:
    """Keep early navigation links consistent with the pages generated later"""
    name = "case_paths_source"
    source = tmp_path / "src"
    package = source / name
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        'class Foo:\n    """The Foo class"""\n\ndef foo():\n    """The foo function"""\n',
        encoding="utf-8",
    )
    write_pyproject(tmp_path, name)
    write_config(
        tmp_path,
        {"dynamic": dynamic, "reference": [{"title": "API", "contents": ["Foo", "foo"]}]},
    )
    docs = GreatDocs(project_path=str(tmp_path))
    docs._remote = StubRemote()
    original_paths = list(sys.path)
    assert str(source) not in original_paths

    try:
        for _ in range(2):
            monkeypatch.chdir(tmp_path)
            monkeypatch.setattr(sys, "path", original_paths.copy())
            sys.modules.pop(name, None)
            run = make_run(docs)
            prepare_build_directory(docs, run)
            sidebar = run.contributions[0].sidebars[0]
            monkeypatch.chdir(docs.layout.build_dir)
            outcome, ref = reference.api(
                run, docs._config, docs.layout, BuildLog(stream=io.StringIO())
            )

            assert outcome == "API reference generated"
            assert ref is not None
            index_path = llms_txt.write_index(
                docs.layout, ref, {}, site_url=None, report=lambda _: None
            )
            llms_index = index_path.read_text(encoding="utf-8")
            assert [page.path for page in ref.manifest.pages] == ["Foo", "foo-function"]
            assert [link["href"] for link in sidebar.contents[1]["contents"]] == [
                "reference/Foo.qmd",
                "reference/foo-function.qmd",
            ]
            assert "[Foo](reference/Foo.html)" in llms_index
            assert "[foo](reference/foo-function.html)" in llms_index
            reference_dir = docs.layout.build_dir / "reference"
            assert {p.name for p in reference_dir.glob("*.qmd")} == {
                "index.qmd",
                "Foo.qmd",
                "foo-function.qmd",
            }
            index = (reference_dir / "index.qmd").read_text(encoding="utf-8")
            assert "Foo.qmd#" in index
            assert "foo-function.qmd#" in index
            inventory = decode((docs.layout.build_dir / "objects.inv").read_bytes())
            assert {entry.uri.split("#")[0] for entry in inventory.entries} == {
                "reference/Foo.html",
                "reference/foo-function.html",
            }
    finally:
        sys.modules.pop(name, None)


@pytest.mark.parametrize("object_names", [[], ["greet"]])
def test_reference_index_keeps_description_only_sections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, object_names: list[str]
) -> None:
    name = "api_section_text"
    write_pyproject(tmp_path, name)
    package = tmp_path / name
    package.mkdir()
    (package / "__init__.py").write_text('def greet():\n    """Say hello."""\n', encoding="utf-8")
    write_config(
        tmp_path,
        {
            "dynamic": False,
            "reference": {
                "sections": [
                    {"title": "Input file", "desc": "[Options](/guide/options.qmd)"},
                    {
                        "subtitle": "Command line",
                        "desc": "[Arguments](../guide/command.qmd)",
                        "contents": None,
                    },
                    {"title": "Blank", "desc": "  ", "contents": []},
                    {"title": "Python API", "contents": object_names},
                ]
            },
        },
    )
    docs = GreatDocs(project_path=str(tmp_path))
    docs._remote = StubRemote()
    monkeypatch.chdir(tmp_path)
    run = make_run(docs)
    prepare_build_directory(docs, run)
    sidebar = run.contributions[0].sidebars[0]

    monkeypatch.chdir(docs.layout.build_dir)
    outcome, ref = reference.api(run, docs._config, docs.layout, BuildLog(stream=io.StringIO()))

    assert outcome == "API reference generated"
    assert ref is not None
    assert [page.path for page in ref.manifest.pages] == object_names
    index = (docs.layout.build_dir / "reference/index.qmd").read_text(encoding="utf-8")
    assert "## Input file" in index
    assert "[Options](/guide/options.qmd)" in index
    assert "### Command line" in index
    assert "[Arguments](../guide/command.qmd)" in index
    assert "## Blank" not in index
    assert [item.get("section") for item in sidebar.contents[1:]] == (
        ["Python API"] if object_names else []
    )


@pytest.mark.parametrize("site_include_empty", [None, True])
def test_authored_entries_control_member_selection_and_signatures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, site_include_empty: bool | None
) -> None:
    """
    Apply entry options when building the reference pages and inventory
    """
    name = "reference_entry_options"
    monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.delitem(sys.modules, f"{name}.tools", raising=False)
    write_pyproject(tmp_path, name)
    package = tmp_path / name
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "tools.py").write_text(
        dedent("""
        class Inherit:
            "A class that uses the site's member selection"

            def silent(self):
                pass

        class Include(Inherit):
            "A class that opts in"

            def silent(self):
                pass

        class Exclude(Inherit):
            "A class that opts out"

            def silent(self):
                pass

        def static_example(source):
            "The source signature"

        def dynamic_example(live):
            "The runtime signature"

        globals()["static_example"] = dynamic_example
        """),
        encoding="utf-8",
    )
    reference_config: dict[str, Any] = {
        "sections": [
            {
                "title": "API",
                "contents": [
                    "tools.Inherit",
                    {"name": "tools.Include", "include_empty": True},
                    {"name": "tools.Exclude", "include_empty": False},
                    {"name": "tools.static_example", "signature_name": "short", "dynamic": False},
                    "tools.dynamic_example",
                ],
            }
        ]
    }
    if site_include_empty is not None:
        reference_config["include_empty"] = site_include_empty
    write_config(tmp_path, {"reference": reference_config})
    docs = GreatDocs(project_path=str(tmp_path))
    docs._remote = StubRemote()
    monkeypatch.chdir(tmp_path)
    run = make_run(docs)
    prepare_build_directory(docs, run)
    monkeypatch.chdir(docs.layout.build_dir)

    outcome, ref = reference.api(run, docs._config, docs.layout, BuildLog(stream=io.StringIO()))
    assert outcome == "API reference generated"
    assert ref is not None
    reference_dir = docs.layout.build_dir / "reference"
    static_page = (reference_dir / "tools.static_example.qmd").read_text(encoding="utf-8")
    dynamic_page = (reference_dir / "tools.dynamic_example.qmd").read_text(encoding="utf-8")
    assert "static_example(source)" in static_page
    assert "tools.static_example(source)" not in static_page
    assert "tools.dynamic_example(live)" in dynamic_page

    entries = decode((docs.layout.build_dir / "objects.inv").read_bytes()).entries
    names = {entry.name for entry in entries}
    assert f"{name}.tools.Include.silent" in names
    assert f"{name}.tools.Exclude.silent" not in names
    assert (f"{name}.tools.Inherit.silent" in names) is bool(site_include_empty)


def test_reference_entry_reports_unknown_keys() -> None:
    """Identify unsupported options and the entry that supplies them"""
    configured = [{"title": "API", "contents": [{"name": "Widget", "signature_names": "short"}]}]
    with pytest.raises(ValueError, match="Widget.*signature_names"):
        reference_sections.from_reference_config(configured)


def _source_linked_project(root: Path, name: str, branch: str) -> GreatDocs:
    """
    Create a project whose API reference links to a branch of its GitHub repository

    Parameters
    ----------
    root
        The directory in which to create the project.
    name
        The package name, unique within the test session.
    branch
        The configured source-link branch.

    Returns
    -------
    :
        The project with its build directory's Quarto configuration written.
    """
    root.mkdir()
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "{name}"\n\n'
        f'[project.urls]\nRepository = "https://github.com/owner/{name}"\n',
        encoding="utf-8",
    )
    (root / "great-docs.yml").write_text(f"source:\n  branch: {branch}\n", encoding="utf-8")
    (root / name).mkdir()
    (root / name / "__init__.py").write_text(
        'def greet():\n    """Say hello."""\n    return "hi"\n', encoding="utf-8"
    )
    docs = GreatDocs(project_path=str(root))
    docs.layout.build_dir.mkdir(parents=True)
    block = {
        "package": name,
        "dynamic": False,
        "dir": "reference",
        "sections": [{"title": "Functions", "contents": [{"name": "greet"}]}],
    }
    (docs.layout.build_dir / "_quarto.yml").write_text(
        yaml.safe_dump({"api-reference": block}), encoding="utf-8"
    )
    return docs


def _write_api_reference(docs: GreatDocs) -> Outcome:
    """
    Run the API reference step in the build directory, as a build does

    Parameters
    ----------
    docs
        The project.

    Returns
    -------
    :
        The step's outcome.
    """
    quarto_config = quarto_yml.read(docs.layout.build_dir)
    run = make_run(
        docs, quarto_config=quarto_config, api_spec=reference_spec(quarto_config["api-reference"])
    )
    outcome, _ = reference.api(run, docs._config, docs.layout, BuildLog(stream=io.StringIO()))
    return outcome


def _discoverable_project(root: Path, name: str) -> GreatDocs:
    """
    Create a project whose package exports one documented function

    Parameters
    ----------
    root
        The project directory.
    name
        The package name, unique within the test session.

    Returns
    -------
    :
        The project.
    """
    _ = write_pyproject(root, name)
    (root / name).mkdir()
    (root / name / "__init__.py").write_text(
        '__all__ = ["greet"]\n\n\ndef greet():\n    """Say hello."""\n',
        encoding="utf-8",
    )
    _ = write_config(root)
    return GreatDocs(project_path=str(root))


def _configure(docs: GreatDocs, *, refresh: bool) -> Run:
    """
    Configure the API reference as build preparation does

    Parameters
    ----------
    docs
        The project.
    refresh
        Whether to rediscover the package's exports.

    Returns
    -------
    :
        The build state holding the API reference block.
    """
    run = make_run(docs)
    reference.add_api_block(run, docs._config, refresh=refresh)
    return run


def _cache_file(docs: GreatDocs) -> Path:
    """
    Locate the project's cached API discovery

    Parameters
    ----------
    docs
        The project.

    Returns
    -------
    :
        The cache file's path.
    """
    return docs._config.cache_dir / discovery_cache.PATH


def _spy_on_discovery() -> AbstractContextManager[MagicMock]:
    """
    Record calls to export discovery while letting it run

    Returns
    -------
    :
        A context manager yielding the recording mock.
    """
    return patch.object(Exports, "sections", autospec=True, side_effect=Exports.sections)


def test_no_refresh_reuses_the_discovery_of_the_last_build(tmp_path: Path):
    """
    Reuse the last build's discovery while the package and configuration are unchanged
    """
    docs = _discoverable_project(tmp_path, "cache_reuse")
    discovered = _configure(docs, refresh=True)

    with _spy_on_discovery() as sections:
        reused = _configure(docs, refresh=False)

    sections.assert_not_called()
    assert reused.api_spec is not None
    assert reused.api_spec == discovered.api_spec
    assert reference.api_config(reused) == "Reused cached API discovery"


def test_no_refresh_discovers_when_a_package_file_changes(tmp_path: Path):
    """
    Rediscover the exports after a package file changes
    """
    docs = _discoverable_project(tmp_path, "cache_edit")
    _ = _configure(docs, refresh=True)
    (tmp_path / "cache_edit" / "__init__.py").write_text(
        '__all__ = ["greet", "part"]\n\n\n'
        'def greet():\n    """Say hello."""\n\n\n'
        'def part():\n    """Say goodbye."""\n',
        encoding="utf-8",
    )

    with _spy_on_discovery() as sections:
        run = _configure(docs, refresh=False)

    sections.assert_called_once()
    assert run.api_spec is not None
    assert "part" in str(run.api_spec.sections)
    assert reference.api_config(run) == "API reference discovered"


def test_no_refresh_reuses_the_discovery_of_a_moved_project(tmp_path: Path):
    """
    Reuse the discovery saved before the project moved to another directory
    """
    (tmp_path / "before").mkdir()
    docs = _discoverable_project(tmp_path / "before", "cache_move")
    discovered = _configure(docs, refresh=True)
    moved = shutil.copytree(tmp_path / "before", tmp_path / "after")

    with _spy_on_discovery() as sections:
        reused = _configure(GreatDocs(project_path=str(moved)), refresh=False)

    sections.assert_not_called()
    assert reused.api_spec == discovered.api_spec


def test_no_refresh_discovers_when_a_package_file_is_renamed(tmp_path: Path):
    """
    Rediscover the exports after a package file is renamed with its content unchanged
    """
    docs = _discoverable_project(tmp_path, "cache_rename")
    package = tmp_path / "cache_rename"
    _ = (package / "helpers.py").write_text("VALUE = 1\n", encoding="utf-8")
    _ = _configure(docs, refresh=True)
    _ = (package / "helpers.py").rename(package / "utilities.py")

    with _spy_on_discovery() as sections:
        _ = _configure(docs, refresh=False)

    sections.assert_called_once()


def test_no_refresh_discovers_when_the_configuration_changes(tmp_path: Path):
    """
    Rediscover the exports after `great-docs.yml` changes
    """
    docs = _discoverable_project(tmp_path, "cache_config")
    _ = _configure(docs, refresh=True)
    docs._config = write_config(tmp_path, "exclude:\n  - greet\n")

    with _spy_on_discovery() as sections:
        _ = _configure(docs, refresh=False)

    sections.assert_called_once()


def test_refresh_rediscovers_and_rewrites_the_cache(tmp_path: Path):
    """
    Rediscover the exports with `refresh` even when the cache matches, and save the result
    """
    docs = _discoverable_project(tmp_path, "cache_refresh")
    discovered = _configure(docs, refresh=True)
    # A cache entry under the current key, with sections no discovery would produce
    cache_file = _cache_file(docs)
    saved = json.loads(cache_file.read_text(encoding="utf-8"))
    saved["sections"] = [{"title": "Stale", "contents": ["greet"]}]
    _ = cache_file.write_text(json.dumps(saved), encoding="utf-8")

    with _spy_on_discovery() as sections:
        refreshed = _configure(docs, refresh=True)

    sections.assert_called_once()
    assert refreshed.api_spec == discovered.api_spec
    assert _configure(docs, refresh=False).api_spec == discovered.api_spec


@pytest.mark.parametrize(
    "content",
    ["{not json", '["a", "list"]', '{"key": 1}', '{"key": "abc", "sections": "text"}'],
)
def test_no_refresh_discovers_when_the_cache_is_unusable(tmp_path: Path, content: str):
    """
    Treat an unreadable or malformed cache as absent and replace it
    """
    docs = _discoverable_project(tmp_path, "cache_corrupt")
    discovered = _configure(docs, refresh=True)
    _ = _cache_file(docs).write_text(content, encoding="utf-8")

    with _spy_on_discovery() as sections:
        run = _configure(docs, refresh=False)

    sections.assert_called_once()
    assert run.api_spec == discovered.api_spec
    assert reference.api_config(_configure(docs, refresh=False)) == "Reused cached API discovery"


def test_api_config_skips_a_site_without_an_api_reference(tmp_path: Path):
    """
    Skip the step when build preparation found no API reference
    """
    write_config(tmp_path, "module: mypkg\n")
    docs = GreatDocs(project_path=str(tmp_path))

    assert reference.api_config(make_run(docs)) == Skipped("no API reference")


def test_api_links_each_project_in_a_process_to_its_own_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """
    Link each project's reference pages to its own repository and branch
    """
    pages: list[str] = []
    for name, branch in [("srclinks_a", "branch-a"), ("srclinks_b", "branch-b")]:
        docs = _source_linked_project(tmp_path / name, name, branch)
        monkeypatch.syspath_prepend(str(docs.layout.package_root))
        monkeypatch.chdir(docs.layout.build_dir)
        _ = _write_api_reference(docs)
        pages.append(
            (docs.layout.build_dir / "reference" / "greet.qmd").read_text(encoding="utf-8")
        )

    assert "github.com/owner/srclinks_a/blob/branch-a/srclinks_a/__init__.py" in pages[0]
    assert "github.com/owner/srclinks_b/blob/branch-b/srclinks_b/__init__.py" in pages[1]


def test_api_imports_the_package_from_the_project_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """
    Import the documented package from the project root, as Quarto does
    """
    docs = _source_linked_project(tmp_path / "srclinks_path", "srclinks_path", "main")
    root = str(docs.layout.package_root)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.chdir(docs.layout.build_dir)

    assert _write_api_reference(docs) == "API reference generated"

    assert root in sys.path


def test_api_keeps_dynamic_source_links_with_builtin_aliases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = "source_link_builtin_aliases"
    docs = _source_linked_project(tmp_path / name, name, "main")
    source = docs.layout.package_root / name / "__init__.py"
    source.write_text(
        "from collections import defaultdict\n"
        "flag = bool\n"
        "buckets = defaultdict\n\n"
        "def greet():\n"
        '    """Greeting from the source"""\n'
        '    return "hi"\n\n'
        'greet.__doc__ = "Greeting from the runtime"\n',
        encoding="utf-8",
    )
    quarto_config = quarto_yml.read(docs.layout.build_dir)
    block = quarto_config["api-reference"]
    block["dynamic"] = True
    block["sections"][0]["contents"] += [{"name": "flag"}, {"name": "buckets"}]
    run = make_run(docs, quarto_config=quarto_config, api_spec=reference_spec(block))
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.chdir(docs.layout.build_dir)

    try:
        outcome, _ = reference.api(run, docs._config, docs.layout, BuildLog(stream=io.StringIO()))
    finally:
        sys.modules.pop(name, None)

    assert outcome == "API reference generated"
    pages = docs.layout.build_dir / "reference"
    repository = f"https://github.com/owner/{name}/blob/main/"
    greet = (pages / "greet.qmd").read_text(encoding="utf-8")
    assert "Greeting from the runtime" in greet
    assert f"{repository}{name}/__init__.py#L5-L7" in greet
    for alias in ("flag", "buckets"):
        assert repository not in (pages / f"{alias}.qmd").read_text(encoding="utf-8")


def test_api_retry_with_static_analysis_uses_the_documentation_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """
    Retry a dynamic build in static mode without changing the documentation config
    """
    docs = _source_linked_project(tmp_path / "static_retry", "static_retry", "main")
    monkeypatch.chdir(docs.layout.build_dir)
    quarto_config = quarto_yml.read(docs.layout.build_dir)
    block = quarto_config["api-reference"]
    assert block["dynamic"] is False
    assert docs._config.dynamic is True
    run = make_run(docs, quarto_config=quarto_config, api_spec=reference_spec(block))
    dynamic: list[bool] = []

    def build(ref: APIReference) -> None:
        dynamic.append(ref.settings.dynamic)
        if len(dynamic) == 1:
            raise ImportError("dynamic")

    with patch.object(APIReference, "build", autospec=True, side_effect=build):
        outcome, _ = reference.api(run, docs._config, docs.layout, BuildLog(stream=io.StringIO()))

    assert outcome == "API reference generated (static analysis)"
    assert dynamic == [True, False]
    assert docs._config.dynamic is True
    assert run.quarto_config["api-reference"]["dynamic"] is False


_WIDGET_PACKAGE = "member_fallback"


def _write_widget_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, contents: list[str]
) -> tuple[Outcome, Path, list[str]]:
    """
    Write a dynamic API reference for a package with a member only type checkers see

    Parameters
    ----------
    tmp_path
        The directory in which to create the project.
    monkeypatch
        Makes the package importable and runs the step in the build directory.
    contents
        The reference section's entries.

    Returns
    -------
    :
        The step's outcome, the directory of the reference pages, and the build log's
        warning lines.
    """
    name = _WIDGET_PACKAGE
    (tmp_path / name).mkdir()
    source = '''
        from typing import TYPE_CHECKING

        class Widget:
            """A widget"""

            if TYPE_CHECKING:
                def checked(self) -> int:
                    """Exists only for type checkers"""

            def size(self) -> int:
                """Size from the source"""

            size.__doc__ = "Size from the runtime"

        def greet() -> str:
            """Greeting from the source"""

        greet.__doc__ = "Greeting from the runtime"
    '''
    (tmp_path / name / "__init__.py").write_text(dedent(source), encoding="utf-8")
    write_pyproject(tmp_path, name)
    write_config(
        tmp_path,
        {
            "dynamic": True,
            "members_on_same_page": True,
            "reference": [{"title": "API", "contents": contents}],
        },
    )
    docs = GreatDocs(project_path=str(tmp_path))
    docs._remote = StubRemote()
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.chdir(tmp_path)
    run = make_run(docs)
    prepare_build_directory(docs, run)
    monkeypatch.chdir(docs.layout.build_dir)
    stream = io.StringIO()

    try:
        outcome, _ = reference.api(
            run, docs._config, docs.layout, BuildLog(stream=stream, force_color=False)
        )
    finally:
        run.close()
        sys.modules.pop(name, None)

    warnings = [line for line in stream.getvalue().splitlines() if "[!!]" in line]
    return outcome, docs.layout.build_dir / "reference", warnings


def test_api_documents_only_an_unimportable_member_from_static_analysis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """
    Document a member that cannot be imported from its source and keep the rest dynamic
    """
    outcome, pages, warnings = _write_widget_reference(tmp_path, monkeypatch, ["Widget", "greet"])

    widget = (pages / "Widget.qmd").read_text(encoding="utf-8")
    greet = (pages / "greet.qmd").read_text(encoding="utf-8")
    assert outcome == "API reference generated"
    assert "Exists only for type checkers" in widget
    assert "Size from the runtime" in widget
    assert "Greeting from the runtime" in greet
    [warning] = warnings
    assert f"{_WIDGET_PACKAGE}:Widget.checked" in warning


def test_api_documents_only_an_unimportable_entry_from_static_analysis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcome, pages, warnings = _write_widget_reference(
        tmp_path, monkeypatch, ["greet", "Widget.checked"]
    )

    greet = (pages / "greet.qmd").read_text(encoding="utf-8")
    checked = (pages / "Widget.checked.qmd").read_text(encoding="utf-8")
    assert outcome == "API reference generated"
    assert "Greeting from the runtime" in greet
    assert "Exists only for type checkers" in checked
    assert warnings and len(warnings) == 1
    assert f"{_WIDGET_PACKAGE}:Widget.checked" in warnings[0]
    assert "documented it from static analysis" in warnings[0]


def test_cli_reports_a_command_tree_without_pages(tmp_path: Path):
    """
    Report an empty CLI result without changing the Quarto configuration
    """
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "mypkg"\n', encoding="utf-8")
    write_config(tmp_path, "cli:\n  enabled: true\n")
    docs = GreatDocs(project_path=str(tmp_path))
    docs.layout.build_dir.mkdir()
    (docs.layout.build_dir / "_quarto.yml").write_text(QUARTO_YML_HEADER, encoding="utf-8")

    with (
        patch("great_docs._cliref.click.discover", return_value={"name": "mycli"}),
        patch("great_docs._cliref.render.write_pages", return_value=[]),
    ):
        outcome = reference.cli(make_run(docs), docs._config, docs.layout)

    assert outcome == "No CLI pages generated"
    assert (docs.layout.build_dir / "_quarto.yml").read_text(encoding="utf-8") == QUARTO_YML_HEADER


@pytest.mark.parametrize("reference_enabled", [False, True])
def test_mcp_only_build_links_to_its_generated_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reference_enabled: bool
) -> None:
    package = tmp_path / "mcp_nav_package"
    package.mkdir()
    (package / "__init__.py").write_text("__all__ = []\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    write_pyproject(tmp_path, "mcp_nav_package")
    settings: dict[str, Any] = {"mcp": {"enabled": True}}
    if not reference_enabled:
        settings["reference"] = False
    write_config(tmp_path, settings)
    docs = GreatDocs(project_path=str(tmp_path))
    docs._remote = StubRemote()
    run = make_run(docs)
    prepare_build_directory(docs, run)
    assert run.api_spec is None
    server = {
        "name": "Example",
        "tools": [{"name": "hello", "description": "Say hello", "input_schema": {}}],
        "resources": [],
        "prompts": [],
    }
    with patch("great_docs._mcpref.build.discover_server", return_value=server):
        reference.mcp(run, docs._config, docs.layout)
    update_quarto_config(docs, run)

    index = "reference/mcp/index.qmd"
    assert (docs.layout.build_dir / index).is_file()
    assert not (docs.layout.build_dir / "reference/index.qmd").exists()
    assert quarto_yml.read(docs.layout.build_dir)["website"]["navbar"]["left"] == [
        {"text": "Reference", "href": index}
    ]


@pytest.mark.parametrize("result", ["disabled", "not_found", "no_pages"])
def test_mcp_without_generated_pages_contributes_no_navigation(tmp_path: Path, result: str) -> None:
    write_pyproject(tmp_path, "mcp_nav_absent")
    write_config(tmp_path, {"mcp": {"enabled": result != "disabled"}})
    docs = GreatDocs(project_path=str(tmp_path))
    run = make_run(docs)
    server = None if result == "not_found" else {"name": "Example", "tools": []}
    with (
        patch("great_docs._mcpref.build.discover_server", return_value=server) as discover,
        patch("great_docs._mcpref.build.build_mcp_reference", return_value=[]) as write_pages,
    ):
        reference.mcp(run, docs._config, docs.layout)

    assert run.contributions == []
    assert discover.call_count == (result != "disabled")
    assert write_pages.call_count == (result == "no_pages")


def test_api_leaves_objects_that_an_extension_excludes_out_of_the_sidebar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, write_extension: WriteExtension
):
    """
    Link the reference sidebar only to the pages the API reference generates
    """
    package = tmp_path / "sidebar_exclusion"
    package.mkdir()
    (package / "__init__.py").write_text(
        dedent('''
            __all__ = ["kept", "excluded"]

            def kept():
                """Kept"""

            def excluded():
                """Excluded"""
        '''),
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    write_pyproject(tmp_path, "sidebar_exclusion")
    write_extension(
        """
        def setup(extension):
            @extension.on_object_resolved
            def exclude(obj):
                return None if obj.name == "excluded" else obj
        """
    )
    write_config(
        tmp_path,
        {
            "api_reference_extension": "extension.py",
            "dynamic": False,
            "reference": [
                {"title": "Kept", "contents": ["kept"]},
                {"title": "Excluded", "contents": ["excluded"]},
            ],
        },
    )
    docs = GreatDocs(project_path=str(tmp_path))
    docs._remote = StubRemote()
    run = make_run(docs)
    prepare_build_directory(docs, run)
    update_quarto_config(docs, run)
    monkeypatch.chdir(docs.layout.build_dir)

    try:
        _ = reference.api(run, docs._config, docs.layout, BuildLog(stream=io.StringIO()))
    finally:
        run.close()

    (sidebar,) = [s for s in run.quarto_config["website"]["sidebar"] if s["id"] == "reference"]
    assert sidebar["contents"][1:] == [
        {"section": "Kept", "contents": [{"text": "kept", "href": "reference/kept.qmd"}]}
    ]
    assert not (docs.layout.build_dir / "reference" / "excluded.qmd").exists()


@pytest.mark.parametrize("directory", ["api", "pkg/python"])
def test_api_publishes_under_the_configured_reference_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, directory: str
) -> None:
    """
    Publish pages, navigation, `llms.txt` and the inventory under `reference.output`
    """
    package = tmp_path / "reference_output_pkg"
    package.mkdir()
    (package / "__init__.py").write_text(
        '__all__ = ["greet"]\n\n\ndef greet():\n    """Say hello."""\n', encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    write_pyproject(tmp_path, "reference_output_pkg")
    write_config(
        tmp_path,
        {
            "dynamic": False,
            "reference": {
                "output": directory,
                "sections": [{"title": "Functions", "contents": ["greet"]}],
            },
        },
    )
    docs = GreatDocs(project_path=str(tmp_path))
    docs._remote = StubRemote()
    run = make_run(docs)
    prepare_build_directory(docs, run)
    update_quarto_config(docs, run)
    monkeypatch.chdir(docs.layout.build_dir)

    try:
        _, ref = reference.api(run, docs._config, docs.layout, BuildLog(stream=io.StringIO()))
        assert ref is not None
        llms_index = llms_txt.write_index(
            docs.layout, ref, {}, site_url="https://example.org/", report=lambda _: None
        ).read_text(encoding="utf-8")
    finally:
        run.close()

    build_dir = docs.layout.build_dir
    website = run.quarto_config["website"]
    (sidebar,) = [s for s in website["sidebar"] if s["id"] == "reference"]
    assert run.quarto_config["api-reference"]["dir"] == directory
    assert [item["href"] for item in website["navbar"]["left"]] == [f"{directory}/index.qmd"]
    assert sidebar["contents"] == [
        {"text": "API Index", "href": f"{directory}/index.qmd"},
        {"section": "Functions", "contents": [{"text": "greet", "href": f"{directory}/greet.qmd"}]},
    ]
    assert {p.name for p in (build_dir / directory).glob("*.qmd")} == {"index.qmd", "greet.qmd"}
    assert not (build_dir / "reference").exists()
    assert f"[greet](https://example.org/{directory}/greet.html)" in llms_index
    inventory = decode((build_dir / "objects.inv").read_bytes())
    assert {entry.uri.split("#")[0] for entry in inventory.entries} == {f"{directory}/greet.html"}


@pytest.mark.parametrize("directory", ["api", "pkg/python"])
def test_cli_and_mcp_references_publish_under_the_reference_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, directory: str
) -> None:
    """
    Nest the CLI and MCP references in `reference.output` behind one Reference link
    """
    package = tmp_path / "reference_output_tools"
    package.mkdir()
    (package / "__init__.py").write_text(
        '__all__ = ["greet"]\n\n\ndef greet():\n    """Say hello."""\n', encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    write_pyproject(tmp_path, "reference_output_tools")
    write_config(
        tmp_path,
        {
            "dynamic": False,
            "reference": {"output": directory},
            "cli": {"enabled": True},
            "mcp": {"enabled": True},
        },
    )
    docs = GreatDocs(project_path=str(tmp_path))
    docs._remote = StubRemote()
    run = make_run(docs)
    prepare_build_directory(docs, run)
    cli_info = {"name": "tool", "full_path": "tool", "help_text": "Usage: tool\n", "commands": []}
    server = {
        "name": "Example",
        "tools": [{"name": "hello", "description": "Say hello", "input_schema": {}}],
        "resources": [],
        "prompts": [],
    }
    with (
        patch("great_docs._cliref.click.discover", return_value=cli_info),
        patch("great_docs._mcpref.build.discover_server", return_value=server),
    ):
        reference.cli(run, docs._config, docs.layout)
        reference.mcp(run, docs._config, docs.layout)
    update_quarto_config(docs, run)

    build_dir = docs.layout.build_dir
    quarto_config = quarto_yml.read(build_dir)
    sidebars = {s["id"]: s["contents"] for s in quarto_config["website"]["sidebar"]}
    assert quarto_config["website"]["navbar"]["left"] == [
        {"text": "Reference", "href": f"{directory}/index.qmd"}
    ]
    assert sidebars["cli-reference"] == [
        {"text": "CLI Index", "href": f"{directory}/cli/index.qmd"},
        f"{directory}/cli/tool.qmd",
    ]
    assert sidebars["mcp-reference"] == [
        {"text": "MCP Index", "href": f"{directory}/mcp/index.qmd"},
        {"section": "General", "contents": [f"{directory}/mcp/hello.qmd"]},
    ]
    assert (build_dir / directory / "cli/tool.qmd").is_file()
    assert (build_dir / directory / "mcp/hello.qmd").is_file()
    assert not (build_dir / "reference").exists()
    headers = quarto_config["format"]["html"]["include-in-header"]
    assert {"text": f'<meta name="gd-reference-dir" content="{directory}">'} in headers
