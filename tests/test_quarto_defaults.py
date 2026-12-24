"""
Quarto project defaults, site settings and extension filters
"""

from pathlib import Path
from typing import Any

import pytest

from great_docs._project.layout import Layout
from great_docs._website import quarto_defaults, quarto_yml
from tests.support import write_config


def _initial() -> dict[str, Any]:
    return {"project": {"type": "website"}, "format": {"html": {"theme": "flatly"}}}


def _register_site(
    root: Path, settings: str = "", quarto_config: dict[str, Any] | None = None
) -> tuple[dict[str, Any], list[str]]:
    config = write_config(root, settings)
    quarto_config = quarto_config if quarto_config is not None else _initial()
    reports: list[str] = []
    quarto_defaults.register_site(quarto_config, config, Layout.make(root), report=reports.append)
    return quarto_config, reports


class TestRegister:
    @pytest.mark.parametrize("mode", ["file", "project"])
    def test_preserves_the_execution_directory(self, tmp_path: Path, mode: str) -> None:
        quarto_config = _initial()
        config = write_config(tmp_path, f"quarto: {{project: {{execute-dir: {mode}}}}}")
        quarto_defaults.register(quarto_config, config, Layout.make(tmp_path))
        assert quarto_config["project"]["execute-dir"] == mode

    def test_omits_an_empty_execution_directory(self, tmp_path: Path) -> None:
        quarto_config = _initial()
        config = write_config(tmp_path, "quarto: {project: {execute-dir: null}}")
        quarto_defaults.register(quarto_config, config, Layout.make(tmp_path))
        assert "execute-dir" not in quarto_config["project"]

    def test_freeze_mode_restores_the_cache_before_rendering(self, tmp_path: Path):
        quarto_config = _initial()
        config = write_config(tmp_path)
        quarto_defaults.register(quarto_config, config, Layout.make(tmp_path))
        assert quarto_config["project"]["output-dir"] == "_site"
        assert quarto_config["project"]["pre-render"] == "_gd_scripts/restore-freeze.py"
        assert quarto_config["execute"] == {"freeze": "auto"}

    def test_freeze_cache_alone_restores_without_freezing(self, tmp_path: Path):
        (tmp_path / "_freeze").mkdir()
        quarto_config = _initial()
        config = write_config(
            tmp_path, "freeze:\n  mode: false\npre_render: [tools/a.py, other/a.py, b.py]\n"
        )
        quarto_defaults.register(quarto_config, config, Layout.make(tmp_path))
        assert quarto_config["project"]["pre-render"] == [
            "_gd_scripts/restore-freeze.py",
            "_gd_scripts/a.py",
            "_gd_scripts/b.py",
        ]
        assert "execute" not in quarto_config

    def test_no_freeze_and_no_scripts(self, tmp_path: Path):
        quarto_config = _initial()
        config = write_config(tmp_path, "freeze:\n  mode: false\n")
        quarto_defaults.register(quarto_config, config, Layout.make(tmp_path))
        assert quarto_config == {
            "project": {"type": "website", "output-dir": "_site"},
            "format": {"html": {"theme": "flatly"}},
        }

    @pytest.mark.parametrize("output", ["_reference", "pkg/_reference"])
    def test_underscore_reference_gets_an_explicit_render_directory(
        self, tmp_path: Path, output: str
    ) -> None:
        quarto_config = _initial()
        config = write_config(tmp_path, f"reference: {{output: {output}}}\n")
        layout = Layout.make(tmp_path)

        quarto_defaults.register(quarto_config, config, layout)
        quarto_yml.add_render_excludes(quarto_config, ["skill.md"])
        quarto_defaults.register(quarto_config, config, layout)

        assert quarto_config["project"]["render"] == [
            *quarto_yml.RENDER_GLOBS,
            f"{output}/",
            "!skill.md",
        ]

    def test_user_exclusions_keep_render_inputs_and_generated_exclusions(
        self, tmp_path: Path
    ) -> None:
        quarto_config = _initial()
        config = write_config(
            tmp_path,
            "reference: {output: _reference}\n"
            'quarto: {project: {render: ["!guide/examples/", "!downloads/*.md", "!guide/examples/"]}}\n',
        )
        layout = Layout.make(tmp_path)

        quarto_defaults.register(quarto_config, config, layout)
        quarto_yml.add_render_excludes(quarto_config, ["skill.md"])
        quarto_defaults.register(quarto_config, config, layout)

        assert quarto_config["project"]["render"] == [
            *quarto_yml.RENDER_GLOBS,
            "_reference/",
            "!guide/examples/",
            "!downloads/*.md",
            "!skill.md",
        ]


class TestRegisterSite:
    def test_site_settings_and_great_docs_defaults(self, tmp_path: Path):
        quarto_config, reports = _register_site(
            tmp_path, "quarto:\n  format:\n    html:\n      theme: cosmo\n      toc-depth: 3\n"
        )
        html = quarto_config["format"]["html"]
        assert html["theme"] == ["cosmo", "great-docs.scss"]
        assert html["toc-depth"] == 3
        assert html["toc-title"] == "On this page"
        assert html["code-copy"] is False
        assert quarto_config["lightbox"] is False
        assert html["html-table-processing"] == "none"
        assert html["tbl-colwidths"] is False
        assert html["mermaid"] == {"theme": "default"}
        assert html["syntax-definitions"] == ["pythonsignature.xml"]
        assert html["shift-heading-level-by"] == -1
        assert reports == []

    @pytest.mark.parametrize(
        ("themes", "expected"),
        [
            ("[cosmo, custom.scss]", ["cosmo", "great-docs.scss", "custom.scss"]),
            ("[custom.scss]", ["great-docs.scss", "custom.scss"]),
            ("[cosmo, a.scss, b.css]", ["cosmo", "great-docs.scss", "a.scss", "b.css"]),
            ("[cosmo, great-docs.scss, custom.scss]", ["cosmo", "great-docs.scss", "custom.scss"]),
        ],
    )
    def test_users_style_files_follow_great_docs_theme(
        self, tmp_path: Path, themes: str, expected: list[str]
    ):
        config = write_config(tmp_path, f"quarto:\n  format:\n    html:\n      theme: {themes}\n")
        layout = Layout.make(tmp_path)
        quarto_config = _initial()
        quarto_defaults.register_site(quarto_config, config, layout, report=print)
        assert quarto_config["format"]["html"]["theme"] == expected

    def test_light_and_dark_themes_each_get_great_docs_theme(self, tmp_path: Path):
        config = write_config(
            tmp_path,
            "quarto:\n  format:\n    html:\n      theme:\n        light: [flatly, light.scss]\n        dark: darkly\n",
        )
        layout = Layout.make(tmp_path)
        quarto_config = _initial()
        for _ in range(2):
            quarto_defaults.register_site(quarto_config, config, layout, report=print)
            assert quarto_config["format"]["html"]["theme"] == {
                "light": ["flatly", "great-docs.scss", "light.scss"],
                "dark": ["darkly", "great-docs.scss"],
            }

    def test_site_table_widths_win(self, tmp_path: Path):
        quarto_config, _ = _register_site(
            tmp_path, "quarto:\n  format:\n    html:\n      tbl-colwidths: auto\n"
        )
        assert quarto_config["format"]["html"]["tbl-colwidths"] == "auto"

    def test_bibliography_and_style_by_basename(self, tmp_path: Path):
        quarto_config, reports = _register_site(
            tmp_path, "bibliography: refs/a.bib\ncsl: styles/apa.csl\n"
        )
        assert quarto_config["bibliography"] == "a.bib"
        assert quarto_config["csl"] == "apa.csl"
        assert reports == ["Using bibliography: a.bib"]

    @pytest.mark.parametrize(
        "brand_file", ["_brand.yml", "_brand.yaml", "_brand/_brand.yml", "_brand/_brand.yaml"]
    )
    def test_stages_the_quarto_brand_file(self, tmp_path: Path, brand_file: str) -> None:
        source = tmp_path / "docs"
        path = source / brand_file
        path.parent.mkdir(parents=True)
        brand = 'color:\n  primary: "#ff6f20"\n'
        path.write_text(brand, encoding="utf-8")

        quarto_config, _ = _register_site(
            source, "quarto:\n  format:\n    html:\n      theme: [brand]\n"
        )

        layout = Layout.make(source)
        assert (layout.build_dir / brand_file).read_text(encoding="utf-8") == brand
        assert quarto_config["format"]["html"]["theme"] == ["brand", "great-docs.scss"]

    def test_header_include_file_is_staged(self, tmp_path: Path):
        (tmp_path / "head.html").write_text("<meta name='x'>", encoding="utf-8")
        quarto_config, _ = _register_site(tmp_path, "include_in_header:\n  - file: head.html\n")
        assert quarto_config["format"]["html"]["include-in-header"] == [
            {"file": "_includes/head.html"}
        ]
        staged = tmp_path / "great-docs" / "_includes" / "head.html"
        assert staged.read_text(encoding="utf-8") == "<meta name='x'>"

    def test_missing_header_include_file_raises(self, tmp_path: Path):
        with pytest.raises(FileNotFoundError, match="Header include file not found"):
            _register_site(tmp_path, "include_in_header:\n  - file: missing.html\n")


class TestConfigRelativePaths:
    """File paths in `quarto.format.html` that name files relative to `great-docs.yml`"""

    SETTINGS = """\
quarto:
  format:
    html:
      theme:
        light: [cosmo, assets/light.scss]
        dark: [darkly, assets/missing.scss]
      include-in-header: assets/head.html
      include-after-body:
        - file: assets/foot.html
        - text: assets/foot.html
      syntax-definitions: assets/lang.xml
      template-partials: [assets/title-block.html]
"""

    @staticmethod
    def _write_assets(source_dir: Path) -> None:
        assets = source_dir / "assets"
        assets.mkdir(parents=True)
        for name in ("light.scss", "head.html", "foot.html", "lang.xml", "title-block.html"):
            _ = (assets / name).write_text("", encoding="utf-8")

    def test_existing_files_are_reached_from_the_build_directory(self, tmp_path: Path):
        self._write_assets(tmp_path)
        quarto_config, _ = _register_site(tmp_path, self.SETTINGS)
        html = quarto_config["format"]["html"]
        assert html["theme"] == {
            "light": ["cosmo", "great-docs.scss", "../assets/light.scss"],
            "dark": ["darkly", "great-docs.scss", "assets/missing.scss"],
        }
        assert html["include-in-header"] == ["../assets/head.html"]
        assert html["include-after-body"] == [
            {"file": "../assets/foot.html"},
            {"text": "assets/foot.html"},
        ]
        assert html["syntax-definitions"] == ["../assets/lang.xml", "pythonsignature.xml"]
        assert html["template-partials"] == ["../assets/title-block.html"]

    def test_paths_follow_the_build_directory_depth(self, tmp_path: Path):
        _ = (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
        docs = tmp_path / "docs"
        docs.mkdir()
        self._write_assets(docs)
        config = write_config(
            docs, "quarto:\n  format:\n    html:\n      theme: assets/light.scss\n"
        )
        quarto_config = _initial()
        quarto_defaults.register_site(quarto_config, config, Layout.make(docs), report=print)
        assert quarto_config["format"]["html"]["theme"] == [
            "great-docs.scss",
            "../../assets/light.scss",
        ]

    def test_filter_paths_keep_order_and_quarto_markers(self, tmp_path: Path) -> None:
        (tmp_path / "_filters").mkdir()
        for name in ("first.lua", "last.lua"):
            _ = (tmp_path / "_filters" / name).write_text("", encoding="utf-8")
        for name in ("quarto", "citeproc"):
            _ = (tmp_path / name).write_text("", encoding="utf-8")

        quarto_config, _ = _register_site(
            tmp_path,
            """
quarto:
  format:
    html:
      filters:
        - _filters/first.lua
        - quarto
        - user/example
        - citeproc
        - path: _filters/last.lua
          at: post-quarto
          type: lua
""",
        )
        assert quarto_config["format"]["html"]["filters"] == [
            "../_filters/first.lua",
            "quarto",
            "user/example",
            "citeproc",
            {"path": "../_filters/last.lua", "at": "post-quarto", "type": "lua"},
        ]

    def test_rebased_includes_keep_their_place_after_the_builds(self, tmp_path: Path):
        self._write_assets(tmp_path)
        config = write_config(tmp_path, self.SETTINGS)
        layout = Layout.make(tmp_path)
        quarto_config = _initial()
        quarto_defaults.register_site(quarto_config, config, layout, report=print)
        quarto_config["format"]["html"]["include-in-header"].append("great-docs-head.html")
        quarto_defaults.register_site_includes(quarto_config, config, layout)
        assert quarto_config["format"]["html"]["include-in-header"] == [
            "great-docs-head.html",
            "../assets/head.html",
        ]


class TestRegisterExtensions:
    def test_filters_run_in_order_and_inventory_is_published(self):
        quarto_config: dict[str, Any] = {"project": {"resources": "data.csv"}}
        quarto_defaults.register_extensions(quarto_config, has_api_reference=True)
        assert quarto_config["filters"] == [
            "output-title",
            "details",
            "gd-lightbox",
            "keys",
            "interlinks",
        ]
        assert quarto_config["project"]["resources"] == ["data.csv", "objects.inv"]

    def test_site_without_api_reference_publishes_no_inventory(self):
        quarto_config: dict[str, Any] = {"project": {"resources": ["data.csv"]}}
        quarto_defaults.register_extensions(quarto_config, has_api_reference=False)
        assert quarto_config["filters"] == [
            "output-title",
            "details",
            "gd-lightbox",
            "keys",
            "interlinks",
        ]
        assert quarto_config["project"]["resources"] == ["data.csv"]


class TestUserIncludes:
    """User include entries that follow and preserve the build's entries"""

    SETTINGS = (
        "quarto:\n  format:\n    html:\n"
        "      include-in-header:\n        - text: <style>mine</style>\n"
        "      include-after-body: <script>mine()</script>\n"
    )

    def test_users_entries_follow_great_docs_entries(self, tmp_path: Path):
        data = {"text": "<script>window.__GD_TAGS_DATA__={};</script>"}
        reader = {"text": '<script src="page-tags.js"></script>'}
        quarto_config = _initial()
        quarto_config["format"]["html"]["include-after-body"] = [data, reader]
        config = write_config(tmp_path, self.SETTINGS)
        layout = Layout.make(tmp_path)

        quarto_defaults.register_site(quarto_config, config, layout, report=print)
        quarto_config["format"]["html"]["include-in-header"].append(
            {"text": "<style>great-docs</style>"}
        )
        quarto_defaults.register_site_includes(quarto_config, config, layout)

        html = quarto_config["format"]["html"]
        assert html["include-after-body"] == [data, reader, "<script>mine()</script>"]
        assert html["include-in-header"] == [
            {"text": "<style>great-docs</style>"},
            {"text": "<style>mine</style>"},
        ]
