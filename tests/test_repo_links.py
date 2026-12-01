"""Repository edit and source links that name each page's authored source"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from great_docs._content import user_guide
from great_docs._content.pages import PageMap
from great_docs._project.layout import Layout
from great_docs._website import repo_links
from tests.support import write_config

_SCRIPT = Path(__file__).parent.parent / "great_docs" / "assets" / repo_links.SCRIPT
_REPO = "https://github.com/owner/pkg"


@pytest.fixture
def layout(tmp_path: Path) -> Layout:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "great-docs.yml").write_text("", encoding="utf-8")
    return Layout.make(tmp_path)


def _write(path: Path, text: str = "# Page\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _pages(layout: Layout) -> PageMap:
    """Map a guide page with a numeric prefix, as the build copies it, beside a generated page"""
    _write(layout.source_dir / "user_guide" / "01-overview.qmd")
    _write(layout.build_dir / "user-guide" / "overview.qmd")
    _write(layout.build_dir / "reference" / "index.qmd")
    config = write_config(layout.source_dir)
    guide = user_guide.discover(config, layout, report=print)
    return PageMap.make(config, layout, guide, [])


def _quarto_config(actions: object) -> dict[str, Any]:
    return {"project": {"type": "website"}, "website": {"repo-url": _REPO, "repo-actions": actions}}


def test_prepare_lists_the_authored_source_of_each_page(layout: Layout):
    quarto_config = _quarto_config(["edit", "source", "issue"])

    count = repo_links.prepare(layout.build_dir, quarto_config, _pages(layout), layout.package_root)

    manifest = json.loads((layout.build_dir / repo_links.MANIFEST).read_text(encoding="utf-8"))
    assert manifest == {"user-guide/overview.qmd": "docs/user_guide/01-overview.qmd"}
    assert count == 1
    assert quarto_config["project"]["post-render"] == "scripts/repo-links.py"
    assert (layout.build_dir / "scripts" / repo_links.SCRIPT).read_text() == _SCRIPT.read_text()


def test_prepare_follows_existing_post_render_scripts(layout: Layout):
    quarto_config = _quarto_config("edit")
    quarto_config["project"]["post-render"] = "scripts/user.py"

    repo_links.prepare(layout.build_dir, quarto_config, _pages(layout), layout.package_root)

    assert quarto_config["project"]["post-render"] == ["scripts/user.py", "scripts/repo-links.py"]


@pytest.mark.parametrize("actions", [["issue"], "none", None])
def test_prepare_leaves_a_site_without_edit_or_source_links_alone(layout: Layout, actions: object):
    quarto_config = _quarto_config(actions)

    count = repo_links.prepare(layout.build_dir, quarto_config, _pages(layout), layout.package_root)

    assert count == 0
    assert "post-render" not in quarto_config["project"]
    assert not (layout.build_dir / repo_links.MANIFEST).exists()


def _load_script(build_dir: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.chdir(build_dir)
    spec = importlib.util.spec_from_file_location("repo_links_script", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _actions(page_input: str, *, footer: bool = False) -> str:
    """Write the repository actions as Quarto renders them for `page_input`"""
    extra = " d-sm-block d-md-none" if footer else ""
    return (
        f'<div class="toc-actions{extra}"><ul>'
        f'<li><a href="{_REPO}/edit/main/{page_input}" class="toc-action">'
        '<i class="bi bi-github"></i>Edit this page</a></li>'
        f'<li><a href="{_REPO}/blob/main/{page_input}" class="toc-action">'
        '<i class="bi empty"></i>View source</a></li>'
        f'<li><a href="{_REPO}/issues/new" class="toc-action">'
        '<i class="bi empty"></i>Report an issue</a></li>'
        "</ul></div>"
    )


def _render(build_dir: Path, inputs: list[str]) -> Path:
    """Write each input and the page Quarto renders from it, with its repository actions"""
    output_dir = build_dir / "_site"
    for page_input in inputs:
        _write(build_dir / page_input)
        html = (
            f"<nav>{_actions(page_input)}</nav><footer>{_actions(page_input, footer=True)}</footer>"
        )
        _write((output_dir / page_input).with_suffix(".html"), html)
    return output_dir


def test_script_points_edit_and_source_links_at_the_authored_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    output_dir = _render(tmp_path, ["user-guide/overview.qmd"])
    sources = {"user-guide/overview.qmd": "docs/user_guide/01-overview.qmd"}
    _write(tmp_path / repo_links.MANIFEST, json.dumps(sources))
    monkeypatch.setenv("QUARTO_PROJECT_RENDER_ALL", "1")
    monkeypatch.setenv("QUARTO_PROJECT_OUTPUT_DIR", str(output_dir))

    _load_script(tmp_path, monkeypatch).main()

    html = (output_dir / "user-guide/overview.html").read_text(encoding="utf-8")
    assert html.count(f"{_REPO}/edit/main/docs/user_guide/01-overview.qmd") == 2
    assert html.count(f"{_REPO}/blob/main/docs/user_guide/01-overview.qmd") == 2
    assert html.count(f"{_REPO}/issues/new") == 2
    assert "user-guide/overview.qmd" not in html


def test_script_removes_edit_and_source_links_from_generated_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    script = _load_script(tmp_path, monkeypatch)

    html = script._relink(_actions("reference/index.qmd"), "reference/index.qmd", None)

    assert html == (
        '<div class="toc-actions"><ul>'
        f'<li><a href="{_REPO}/issues/new" class="toc-action">'
        '<i class="bi bi-github"></i>Report an issue</a></li>'
        "</ul></div>"
    )


def test_script_removes_an_action_list_left_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    script = _load_script(tmp_path, monkeypatch)
    edit_only = (
        '<nav><div class="toc-actions"><ul class="collapse">'
        f'<li><a href="{_REPO}/edit/main/reference/index.qmd" class="toc-action">'
        '<i class="bi bi-github"></i>Edit this page</a></li>'
        "</ul></div></nav>"
    )

    assert script._relink(edit_only, "reference/index.qmd", None) == "<nav></nav>"


def test_script_rewrites_only_the_pages_quarto_rendered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    output_dir = _render(tmp_path, ["a.qmd", "b.qmd"])
    _write(tmp_path / repo_links.MANIFEST, json.dumps({"a.qmd": "docs/01-a.qmd"}))
    before = (output_dir / "b.html").read_text(encoding="utf-8")
    monkeypatch.setenv("QUARTO_PROJECT_OUTPUT_FILES", "_site/a.html\n")
    monkeypatch.setenv("QUARTO_PROJECT_OUTPUT_DIR", str(output_dir))
    monkeypatch.delenv("QUARTO_PROJECT_RENDER_ALL", raising=False)
    monkeypatch.delenv("QUARTO_USE_FILE_FOR_PROJECT_OUTPUT_FILES", raising=False)

    _load_script(tmp_path, monkeypatch).main()

    assert "docs/01-a.qmd" in (output_dir / "a.html").read_text(encoding="utf-8")
    assert (output_dir / "b.html").read_text(encoding="utf-8") == before
