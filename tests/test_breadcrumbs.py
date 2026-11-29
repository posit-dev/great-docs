"""Tests for the `breadcrumbs` setting on the pages Great Docs generates"""

from __future__ import annotations

from pathlib import Path

import griffe as gf
import pytest

from great_docs._apiref._conversion import griffe_to_doc
from great_docs._apiref._settings import Settings
from great_docs._apiref.content import Page
from great_docs._apiref.write import collect_pages
from great_docs._content import sections
from great_docs._mcpref.reference import generate_mcp_reference_pages
from great_docs._website import tags
from great_docs._yaml import split_front_matter
from great_docs.config import ConfigError
from great_docs.extensions import Extension
from tests.support import write_config


def _bread_crumbs(text: str) -> object:
    return split_front_matter(text)[0].get("bread-crumbs")


@pytest.mark.parametrize(("setting", "show"), [("null", False), ("false", False), ("true", True)])
def test_only_true_shows_breadcrumbs_on_generated_pages(tmp_path: Path, setting: str, show: bool):
    config = write_config(tmp_path, f"breadcrumbs: {setting}\ntags: true\n")

    assert config.show_breadcrumbs is show
    expected = None if show else False
    assert _bread_crumbs(tags.render_index({}, config)) == expected
    assert _bread_crumbs(sections.card_index("Recipes", [], show_breadcrumbs=show)) == expected
    assert _bread_crumbs(sections.blog_index("Blog", show_breadcrumbs=show)) == expected


@pytest.mark.parametrize("show", [False, True])
def test_mcp_reference_pages_follow_the_setting(tmp_path: Path, show: bool):
    server = {
        "name": "server",
        "tools": [{"name": "run", "description": "Run.", "input_schema": {}}],
        "resources": [],
        "prompts": [],
    }

    _ = generate_mcp_reference_pages(server, tmp_path, show_breadcrumbs=show)

    for page in tmp_path.rglob("*.qmd"):
        assert _bread_crumbs(page.read_text(encoding="utf-8")) == (None if show else False)


@pytest.mark.parametrize("show", [False, True])
def test_api_pages_follow_the_setting(show: bool):
    extension = Extension(Settings())
    with gf.temporary_visited_package("package", {"__init__.py": "def run(): pass\n"}) as module:
        doc = griffe_to_doc(module["run"], inherited=False, skip_aliases=True)
    assert doc is not None

    (rendered,) = collect_pages(
        [Page(path="run", contents=[doc])],
        extension,
        site_toc_depth=2,
        show_breadcrumbs=show,
    )

    assert _bread_crumbs(rendered.content) is show


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ("breadcrumbs: yes please\n", "breadcrumbs: 'yes please' must be true, false or null"),
        ("quarto:\n  website:\n    bread-crumbs: true\n", "Use the top-level `breadcrumbs`"),
    ],
)
def test_rejects_other_breadcrumbs_settings(tmp_path: Path, settings: str, message: str):
    with pytest.raises(ConfigError, match=message):
        _ = write_config(tmp_path, settings)
