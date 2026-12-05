"""Tests for `quarto.website` settings merged over the generated `website` block"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest

from great_docs._apiref._settings import Settings
from great_docs._build.content import page_map
from great_docs._build.facts import Facts
from great_docs._content.user_guide import discover
from great_docs._contribution import Contribution, NavbarLink, Sidebar
from great_docs._project.layout import Layout
from great_docs._project.repository import Repository
from great_docs._reference import sections as reference_sections
from great_docs._website import assembly, website_overlay
from great_docs._website.identity import Identity
from great_docs.config import ConfigError
from tests.support import write_config

if TYPE_CHECKING:
    from great_docs._apiref.api_reference import APIReference

CONTENTS = website_overlay.CONTENTS
REPO = Repository("github", "https://github.com", namespace="owner", name="repo")
REPO_ICON = {"icon": "github", "href": "https://github.com/owner/repo", "aria-label": "GitHub"}

GENERATED: dict[str, Any] = {
    "title": "Pkg",
    "navbar": {
        "left": [
            {"text": "User Guide", "href": "user-guide/index.qmd"},
            {"text": "Reference", "href": "reference/index.qmd"},
        ],
        "right": [REPO_ICON],
        "logo": "logo.png",
    },
    "sidebar": [
        {"id": "user-guide", "title": "User Guide", "contents": ["user-guide/index.qmd"]},
        {
            "id": "reference",
            "contents": [
                {"text": "API Index", "href": "reference/index.qmd"},
                {"section": "Tools", "contents": [{"href": "reference/f.qmd"}]},
            ],
        },
    ],
    "page-footer": {"center": "Developed by Ann.<br>Site created with Great Docs."},
}


def _merge(overlay: dict[str, Any]) -> dict[str, Any]:
    return website_overlay.merge(
        GENERATED, overlay, attribute=lambda center: f"{center or ''}<br>Credit"
    )


class TestMerge:
    def test_mappings_merge_and_the_user_value_wins(self):
        website = _merge({"title": "Mine", "navbar": {"collapse-below": "lg"}})

        assert website["title"] == "Mine"
        assert website["navbar"]["collapse-below"] == "lg"
        assert website["navbar"]["logo"] == "logo.png"
        assert website["navbar"]["left"] == GENERATED["navbar"]["left"]

    def test_lists_replace_the_generated_list(self):
        website = _merge({"navbar": {"right": []}, "repo-actions": ["issue"]})

        assert website["navbar"]["right"] == []
        assert website["repo-actions"] == ["issue"]

    def test_contents_splices_the_generated_items(self):
        home = {"text": "Home", "href": "index.qmd"}
        blog = {"text": "Blog", "href": "https://blog.example.org"}

        website = _merge({"navbar": {"left": [home, CONTENTS, blog]}})

        assert website["navbar"]["left"] == [home, *GENERATED["navbar"]["left"], blog]

    def test_null_removes_the_generated_value(self):
        website = _merge({"page-footer": None, "navbar": {"logo": None}})

        assert "page-footer" not in website
        assert "logo" not in website["navbar"]

    def test_generated_block_is_left_unchanged(self):
        _ = _merge({"navbar": {"left": [CONTENTS]}, "sidebar": [{"id": "reference"}]})

        assert GENERATED["navbar"]["left"][0] == {
            "text": "User Guide",
            "href": "user-guide/index.qmd",
        }
        assert GENERATED["sidebar"][1]["contents"][0]["text"] == "API Index"


class TestSidebars:
    def test_user_sidebars_come_before_the_generated_ones(self):
        main = {"id": "main", "contents": ["index.qmd", "user-guide/index.qmd"]}

        sidebars = _merge({"sidebar": [main]})["sidebar"]

        assert [s["id"] for s in sidebars] == ["main", "user-guide", "reference"]
        assert sidebars[0] == main

    def test_same_id_merges_with_the_generated_sidebar(self):
        sidebars = _merge({"sidebar": {"id": "reference", "collapse-level": 2}})["sidebar"]

        assert [s["id"] for s in sidebars] == ["reference", "user-guide"]
        assert sidebars[0] == {**GENERATED["sidebar"][1], "collapse-level": 2}

    def test_contents_splices_the_generated_contents_of_the_same_id(self):
        home = {"text": "**Home**", "href": "index.qmd"}

        sidebar = _merge({"sidebar": [{"id": "reference", "contents": [home, CONTENTS]}]})[
            "sidebar"
        ][0]

        assert sidebar["contents"] == [home, *GENERATED["sidebar"][1]["contents"]]

    def test_contents_splices_inside_a_section(self):
        section = {"section": "API", "contents": [CONTENTS]}

        sidebar = _merge({"sidebar": [{"id": "reference", "contents": [section]}]})["sidebar"][0]

        assert sidebar["contents"] == [
            {"section": "API", "contents": GENERATED["sidebar"][1]["contents"]}
        ]


class TestFooter:
    def test_center_replaces_the_credits_and_keeps_the_attribution(self):
        right = [{"icon": "github", "href": "https://github.com/owner/repo"}]

        page_footer = _merge({"page-footer": {"center": "Mine", "right": right}})["page-footer"]

        assert page_footer == {"center": "Mine<br>Credit", "right": right}

    def test_text_sets_the_center(self):
        assert _merge({"page-footer": "Mine"})["page-footer"] == {"center": "Mine<br>Credit"}

    def test_other_slots_keep_the_generated_center(self):
        page_footer = _merge({"page-footer": {"left": "Left"}})["page-footer"]

        assert page_footer == {**GENERATED["page-footer"], "left": "Left"}

    def test_null_center_leaves_the_attribution(self):
        assert _merge({"page-footer": {"center": None}})["page-footer"] == {"center": "<br>Credit"}


def _assemble(
    root: Path, settings: str, *, contributions: tuple[Contribution, ...] = ()
) -> tuple[dict[str, Any], list[str]]:
    root.mkdir(exist_ok=True)
    (root / "pyproject.toml").write_text('[project]\nname = "pkg"\n', encoding="utf-8")
    config = write_config(root, settings)
    layout = Layout.make(root)
    layout.build_dir.mkdir(parents=True, exist_ok=True)
    quarto_config: dict[str, Any] = {
        "project": {"type": "website"},
        "format": {"html": {"theme": "flatly"}},
    }
    messages: list[str] = []
    assembly.assemble(
        quarto_config,
        config,
        layout,
        repo=REPO,
        facts=Facts(),
        identity=Identity(name="Pkg", url=None, base_url=None),
        package_name="pkg",
        metadata={"authors": ["Ann"]},
        has_api_reference=False,
        has_cli_reference=False,
        has_changelog=False,
        has_skills=False,
        contributions=contributions,
        pages=page_map(config, layout, discover(config, layout, report=lambda _: None)),
        report=messages.append,
        warn=messages.append,
    )
    return quarto_config, messages


def _repository_meta(quarto_config: dict[str, Any]) -> list[str]:
    header = quarto_config["format"]["html"].get("include-in-header", [])
    return [entry["text"] for entry in header if "gd-repository-icon" in str(entry)]


class TestAssembly:
    def test_without_settings_the_website_block_is_unchanged(self, tmp_path: Path):
        plain, _ = _assemble(tmp_path / "a", "repo_style: icon\n")
        empty, _ = _assemble(tmp_path / "b", "repo_style: icon\nquarto:\n  website: {}\n")

        assert plain == empty
        assert _repository_meta(plain) == []

    def test_footer_center_keeps_the_great_docs_credit(self, tmp_path: Path):
        quarto_config, _ = _assemble(
            tmp_path, "quarto:\n  website:\n    page-footer:\n      center: Built by us.\n"
        )

        center = quarto_config["website"]["page-footer"]["center"]
        assert center.startswith(
            "Built by us. `<br>`{=html}Site created with `<strong>Great&nbsp;Docs</strong>`{=html}"
        )
        assert "Ann" not in center

    @pytest.mark.parametrize(
        ("right", "meta"),
        [
            ("[]", ""),
            (f'["{CONTENTS}", {{icon: envelope, href: "mailto:a@b.org"}}]', REPO_ICON["href"]),
        ],
    )
    def test_names_the_repository_icon_for_a_user_navbar(
        self, tmp_path: Path, right: str, meta: str
    ):
        quarto_config, _ = _assemble(
            tmp_path, f"repo_style: icon\nquarto:\n  website:\n    navbar:\n      right: {right}\n"
        )

        assert _repository_meta(quarto_config) == [
            f'<meta name="gd-repository-icon" content="{meta}">'
        ]

    def test_warns_about_navbar_order_and_dropped_links(self, tmp_path: Path):
        guide = Contribution(
            navbar=(NavbarLink("User Guide", "user-guide/index.qmd", kind="user_guide"),),
            sidebars=(Sidebar("user-guide", None, ("user-guide/index.qmd",)),),
        )
        changelog = Contribution(navbar=(NavbarLink("Changelog", "changelog.qmd"),))
        settings = (
            "navbar_order: [Changelog]\n"
            "quarto:\n"
            "  website:\n"
            "    navbar:\n"
            "      left: [{text: Home, href: index.qmd}]\n"
        )

        quarto_config, messages = _assemble(tmp_path, settings, contributions=(guide, changelog))

        assert quarto_config["website"]["navbar"]["left"] == [{"text": "Home", "href": "index.qmd"}]
        warnings = [message for message in messages if message.startswith("Warning")]
        # The user guide stays reachable from its sidebar.
        assert len(warnings) == 2
        assert "navbar_order has no effect" in warnings[0]
        assert "Changelog (changelog.qmd) is not linked" in warnings[1]

    @pytest.mark.parametrize(
        ("navbar", "sidebar"),
        [
            ('["tutorials/02-example.qmd?view=brief#setup"]', "null"),
            ('["/tutorials/example.html?view=brief#setup"]', "null"),
            ("[]", '{id: manual, contents: ["tutorials/02-example.qmd#setup"]}'),
        ],
    )
    def test_other_links_keep_a_section_reachable(
        self, tmp_path: Path, navbar: str, sidebar: str
    ) -> None:
        """Resolve links to any page in a section while retaining unrelated warnings"""
        tutorials = tmp_path / "tutorials"
        tutorials.mkdir()
        for name in ("01-start.qmd", "02-example.qmd"):
            (tutorials / name).write_text("# Tutorials\n", encoding="utf-8")
        recipes = tmp_path / "recipes"
        recipes.mkdir()
        (recipes / "index.qmd").write_text("# Recipes\n", encoding="utf-8")
        contributions = (
            Contribution(
                navbar=(
                    NavbarLink("Tutorials", "tutorials/start.qmd"),
                    NavbarLink("Recipes", "recipes/index.qmd"),
                    NavbarLink("Changelog", "changelog.qmd"),
                ),
                sidebars=(
                    Sidebar("tutorials", None, ("tutorials/start.qmd", "tutorials/example.qmd")),
                ),
            ),
        )
        settings = (
            "sections:\n"
            "  - {title: Tutorials, dir: tutorials}\n"
            "  - {title: Recipes, dir: recipes}\n"
            "quarto:\n"
            "  website:\n"
            f"    navbar: {{left: {navbar}}}\n"
            f"    sidebar: {sidebar}\n"
        )

        _, messages = _assemble(tmp_path, settings, contributions=contributions)

        assert [
            message.split(" is not linked", 1)[0]
            for message in messages
            if " is not linked" in message
        ] == ["Warning: Recipes (recipes/index.qmd)", "Warning: Changelog (changelog.qmd)"]

    def test_nested_sections_use_their_full_published_directory(self, tmp_path: Path) -> None:
        """Keep a parent section warning when navigation reaches only a nested section"""
        nested = tmp_path / "topics" / "models"
        nested.mkdir(parents=True)
        (nested / "02-examples.qmd").write_text("# Examples\n", encoding="utf-8")
        settings = (
            "sections:\n"
            "  - {title: Topics, dir: topics}\n"
            "  - {title: Models, dir: topics/models}\n"
            "quarto:\n"
            "  website:\n"
            "    navbar: {left: ['topics/models/examples.html']}\n"
            "    sidebar: null\n"
        )
        contributions = (
            Contribution(
                navbar=(
                    NavbarLink("Topics", "topics/index.qmd"),
                    NavbarLink("Models", "topics/models/index.qmd"),
                ),
            ),
        )

        _, messages = _assemble(tmp_path, settings, contributions=contributions)

        assert [
            message.split(" is not linked", 1)[0]
            for message in messages
            if " is not linked" in message
        ] == ["Warning: Topics (topics/index.qmd)"]


class TestSourceLinks:
    def test_links_to_sources_become_published_paths(self, tmp_path: Path):
        guide = tmp_path / "user_guide"
        guide.mkdir(parents=True)
        for name in ("01-intro.qmd", "02-overview.qmd"):
            (guide / name).write_text(f"---\ntitle: {name}\n---\n", encoding="utf-8")
        settings = (
            "quarto:\n"
            "  website:\n"
            "    navbar:\n"
            "      left:\n"
            "        - {text: Overview, href: user_guide/02-overview.qmd#install}\n"
            "        - /user_guide/01-intro.qmd\n"
            "        - {text: Published, href: user-guide/overview.qmd}\n"
            "        - {text: Elsewhere, href: 'https://example.org/user_guide/01-intro.qmd'}\n"
            "    sidebar:\n"
            "      - id: main\n"
            "        contents:\n"
            "          - section: Guide\n"
            "            contents: [user_guide/01-intro.qmd]\n"
        )

        quarto_config, _ = _assemble(tmp_path, settings)

        website = quarto_config["website"]
        assert website["navbar"]["left"] == [
            {"text": "Overview", "href": "user-guide/overview.qmd#install"},
            "/user-guide/intro.qmd",
            {"text": "Published", "href": "user-guide/overview.qmd"},
            {"text": "Elsewhere", "href": "https://example.org/user_guide/01-intro.qmd"},
        ]
        assert website["sidebar"][0]["contents"][0]["contents"] == ["user-guide/intro.qmd"]


class TestValidation:
    @pytest.mark.parametrize(
        ("settings", "message"),
        [
            ("quarto: [website]", "must be a mapping"),
            ("quarto:\n  format:\n    pdf: {}", "quarto.format.pdf is not supported"),
            ("quarto:\n  format: [html]", "quarto.format: .* must be a mapping"),
            ("quarto:\n  project: [post-render]", "quarto.project: .* must be a mapping"),
            (
                "quarto:\n  project: {render: [index.qmd]}",
                "quarto.project.render must be a list of quoted exclusion patterns",
            ),
            (
                "quarto:\n  project: {post-render: [site.py, 42]}",
                "quarto.project.post-render must be a non-empty script path",
            ),
            (
                "quarto:\n  project: {post-render: ' '}",
                "quarto.project.post-render must be a non-empty script path",
            ),
            ("quarto:\n  website:\n    navbar: [a]", "navbar"),
            ("quarto:\n  website:\n    sidebar: [main]", "must be a mapping"),
            ("quarto:\n  website:\n    sidebar:\n      - id: gd-full-reference", "reserves"),
        ],
    )
    def test_rejects_settings_it_cannot_merge(self, tmp_path: Path, settings: str, message: str):
        with pytest.raises(ConfigError, match=message):
            _ = write_config(tmp_path, settings)


def test_reference_pruning_keeps_the_links_a_user_adds() -> None:
    # The reference sidebar is pruned after the merge, so it holds the user's links too.
    section = {
        "section": "Mine",
        "contents": ["tutorials/intro.qmd", {"href": "index.qmd"}, {"href": "reference/gone.qmd"}],
    }
    quarto_config = {"website": {"sidebar": [{"id": "reference", "contents": [section]}]}}
    api_reference = SimpleNamespace(
        manifest=SimpleNamespace(pages=[SimpleNamespace(path="f")]),
        settings=Settings(),
    )

    reference_sections.prune_sidebar(quarto_config, cast("APIReference", api_reference))

    assert quarto_config["website"]["sidebar"][0]["contents"][0]["contents"] == [
        "tutorials/intro.qmd",
        {"href": "index.qmd"},
    ]


@pytest.mark.parametrize(
    "href", ["api/index.qmd", "api/index.html", "/api/index.html", "./api/index.qmd"]
)
def test_reference_pruning_keeps_a_nested_index_link_and_its_children(href: str) -> None:
    nested = {
        "section": "API Reference",
        "href": href,
        "contents": [{"section": "Package", "contents": ["api/f.qmd"]}],
    }
    reference = {"section": "Reference", "contents": ["reference/schema.qmd", nested]}
    sidebar = {"id": "reference", "contents": [reference]}
    quarto_config = {"website": {"sidebar": [sidebar]}}
    api_reference = SimpleNamespace(
        manifest=SimpleNamespace(pages=[SimpleNamespace(path="f")]),
        settings=Settings(dir="api"),
    )

    reference_sections.prune_sidebar(quarto_config, cast("APIReference", api_reference))

    assert sidebar["contents"] == [reference]


def test_reference_pruning_keeps_groups_with_surviving_links() -> None:
    disabled = {"href": "api/disabled.qmd"}
    contents = [
        {"section": "All links disabled", "contents": [disabled]},
        {"section": "Index", "href": "api/index.qmd#methods", "contents": [disabled]},
        {"href": "https://example.org/api/disabled.qmd"},
        {"href": "api/static.html"},
        {
            "section": "Tutorials",
            "href": "api/disabled.qmd",
            "contents": [
                {"section": "Usage", "contents": ["tutorials/example.qmd", disabled]},
            ],
        },
    ]
    sidebar = {"id": "reference", "contents": contents}
    quarto_config = {"website": {"sidebar": [sidebar]}}
    api_reference = SimpleNamespace(
        manifest=SimpleNamespace(pages=[]), settings=Settings(dir="api")
    )

    reference_sections.prune_sidebar(quarto_config, cast("APIReference", api_reference))

    assert sidebar["contents"] == [
        {"section": "Index", "href": "api/index.qmd#methods", "contents": []},
        {"href": "https://example.org/api/disabled.qmd"},
        {"href": "api/static.html"},
        {
            "section": "Tutorials",
            "contents": [{"section": "Usage", "contents": ["tutorials/example.qmd"]}],
        },
    ]
