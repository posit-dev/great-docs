from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from great_docs import config as config_module
from great_docs._website import prerender
from great_docs.config import (
    DEFAULT_CONFIG,
    Config,
    ConfigError,
    create_default_config,
    load_config,
)
from tests.support import make_run, update_quarto_config, write_config


@pytest.fixture
def tmp_project(tmp_path: Path) -> Path:
    """Return a temp directory usable as a project root."""
    return tmp_path


def test_html_math_method_defaults_to_katex(tmp_project: Path):
    assert Config(tmp_project).quarto_html["html-math-method"] == "katex"


def test_html_math_method_accepts_override(tmp_project: Path):
    cfg = write_config(
        tmp_project, "quarto:\n  format:\n    html:\n      html-math-method: mathjax\n"
    )
    assert cfg.quarto_html["html-math-method"] == "mathjax"


class TestConfigInit:
    def test_no_config_file_uses_defaults(self, tmp_project: Path):
        cfg = Config(tmp_project)
        assert cfg._config == DEFAULT_CONFIG.copy()


class TestConfigIsolation:
    def test_mutation_does_not_leak_into_defaults(self, tmp_project: Path):
        from great_docs.config import DEFAULT_CONFIG

        cfg = Config(tmp_project)
        cfg._config["changelog"]["max_releases"] = 999
        assert DEFAULT_CONFIG["changelog"]["max_releases"] == 50

    def test_loads_user_config(self, tmp_project: Path):
        cfg = write_config(tmp_project, "parser: google\n")
        assert cfg.parser == "google"

    def test_loads_user_config_after_a_utf8_bom(self, tmp_project: Path):
        (tmp_project / "great-docs.yml").write_bytes(b"\xef\xbb\xbfparser: google\n")
        cfg = Config(tmp_project)
        assert cfg.parser == "google"

    def test_yaml_error_prints_warning(self, tmp_project: Path, capsys):
        """Covers lines 167-168 (YAMLError handler)."""
        cfg = write_config(tmp_project, "invalid: [\nunmatched bracket")
        captured = capsys.readouterr()
        assert "Warning: Error parsing great-docs.yml" in captured.out
        # Falls back to defaults
        assert cfg.parser == "numpy"

    def test_generic_read_error_prints_warning(self, tmp_project: Path, capsys):
        """Covers lines 169-170 (generic Exception handler)."""
        (tmp_project / "great-docs.yml").write_text("parser: google\n")
        with patch("builtins.open", side_effect=PermissionError("denied")):
            cfg = Config(tmp_project)
        captured = capsys.readouterr()
        assert "Warning: Could not read great-docs.yml" in captured.out
        assert cfg.parser == "numpy"


class TestMergeConfig:
    def test_deep_merge_nested_dicts(self, tmp_project: Path):
        cfg = write_config(tmp_project, "source:\n  branch: develop\n")
        # branch overridden, other defaults preserved
        assert cfg.source_branch == "develop"
        assert cfg.source_enabled is True

    def test_scalar_replaces_default(self, tmp_project: Path):
        cfg = write_config(tmp_project, "parser: sphinx\n")
        assert cfg.parser == "sphinx"

    def test_new_key_in_user_config(self, tmp_project: Path):
        cfg = write_config(tmp_project, "custom_key: custom_value\n")
        assert cfg["custom_key"] == "custom_value"


class TestGetRemoved:
    def test_get_method_is_gone(self, tmp_project: Path):
        assert not hasattr(Config, "get")

    def test_lint_parser_read(self, tmp_project: Path):
        # Use the same parser lookup as linting.
        assert Config(tmp_project)["parser"] == "numpy"


class TestGetItem:
    def test_top_level_hit(self, tmp_project: Path):
        assert Config(tmp_project)["repo_style"] == "widget"

    def test_nested_hit(self, tmp_project: Path):
        assert Config(tmp_project)["source.enabled"] is True

    def test_missing_top_level_raises(self, tmp_project: Path):
        with pytest.raises(KeyError):
            Config(tmp_project)["does_not_exist"]

    def test_traversal_into_scalar_raises(self, tmp_project: Path):
        # github_style is a string; indexing into it must fail loud
        with pytest.raises(KeyError):
            Config(tmp_project)["repo_style.nope"]

    def test_new_is_old_default_is_none(self, tmp_project: Path):
        # new_is_old is a live default now, resolved via strict subscript
        assert Config(tmp_project)["new_is_old"] is None


class TestScalarProperties:
    def test_exclude_default(self, tmp_project: Path):
        assert Config(tmp_project).exclude == []

    def test_exclude_custom(self, tmp_project: Path):
        cfg = write_config(tmp_project, "exclude:\n  - Foo\n  - Bar\n")
        assert cfg.exclude == ["Foo", "Bar"]

    def test_repo_default(self, tmp_project: Path):
        assert Config(tmp_project).repo is None

    def test_repo_custom(self, tmp_project: Path):
        cfg = write_config(tmp_project, "repo: https://github.com/owner/repo\n")
        assert cfg.repo == "https://github.com/owner/repo"

    def test_github_style_default(self, tmp_project: Path):
        assert Config(tmp_project).repo_style == "widget"

    def test_github_style_icon(self, tmp_project: Path):
        cfg = write_config(tmp_project, "github_style: icon\n")
        assert cfg.repo_style == "icon"

    @pytest.mark.parametrize(
        ("settings", "expected"),
        [
            ("", "widget"),
            ("repo_style: icon\n", "icon"),
            ("github_style: icon\n", "icon"),
            ("github_style: icon\nrepo_style: widget\n", "widget"),
            ("github_style: widget\nrepo_style: icon\n", "icon"),
        ],
    )
    def test_repository_style_normalises_explicit_input_before_defaults(
        self, tmp_project: Path, settings: str, expected: str
    ) -> None:
        config = write_config(tmp_project, settings)
        assert config.repo_style == expected
        assert "github_style" not in config._config

    def test_source_enabled_default(self, tmp_project: Path):
        assert Config(tmp_project).source_enabled is True

    def test_source_branch_default(self, tmp_project: Path):
        assert Config(tmp_project).source_branch is None

    def test_source_path_default(self, tmp_project: Path):
        assert Config(tmp_project).source_path is None

    @pytest.mark.parametrize(
        ("settings", "enabled"),
        [
            ("", True),
            ("reference: [{title: API, contents: [object]}]", True),
            ("reference: {sidebar: true}", True),
            ("reference: {sidebar: false}", False),
            ("reference: false", False),
        ],
    )
    def test_reference_sidebar_switch(
        self, tmp_project: Path, settings: str, enabled: bool
    ) -> None:
        assert write_config(tmp_project, settings).reference_sidebar_enabled is enabled

    def test_reference_sidebar_must_be_boolean(self, tmp_project: Path) -> None:
        with pytest.raises(ConfigError, match=r"reference\.sidebar must be true or false"):
            write_config(tmp_project, 'reference: {sidebar: "false"}')

    def test_sidebar_filter_enabled_default(self, tmp_project: Path):
        assert Config(tmp_project).sidebar_filter_enabled is True

    def test_sidebar_filter_min_items_default(self, tmp_project: Path):
        assert Config(tmp_project).sidebar_filter_min_items == 20

    def test_cli_enabled_default(self, tmp_project: Path):
        assert Config(tmp_project).cli_enabled is False

    def test_cli_module_default(self, tmp_project: Path):
        assert Config(tmp_project).cli_module is None

    def test_cli_name_default(self, tmp_project: Path):
        assert Config(tmp_project).cli_name is None

    def test_changelog_enabled_default(self, tmp_project: Path):
        assert Config(tmp_project).changelog_enabled is True

    def test_changelog_max_releases_default(self, tmp_project: Path):
        assert Config(tmp_project).changelog_max_releases == 50

    def test_sections_default(self, tmp_project: Path):
        assert Config(tmp_project).sections == []

    def test_custom_pages_default(self, tmp_project: Path):
        assert Config(tmp_project).custom_pages == [{"dir": "custom", "output": "custom"}]

    def test_custom_pages_false_disables_processing(self, tmp_project: Path):
        cfg = write_config(tmp_project, "custom_pages: false\n")
        assert cfg.custom_pages == []

    def test_custom_pages_string_uses_basename_for_output(self, tmp_project: Path):
        cfg = write_config(tmp_project, "custom_pages: marketing/pages\n")
        assert cfg.custom_pages == [{"dir": "marketing/pages", "output": "pages"}]

    def test_custom_pages_dict_supports_output_override(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "custom_pages:\n  dir: marketing\n  output: py\n",
        )
        assert cfg.custom_pages == [{"dir": "marketing", "output": "py"}]

    def test_custom_pages_list_normalizes_multiple_entries(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "custom_pages:\n  - marketing\n  - dir: playgrounds/raw\n    output: demos\n",
        )
        assert cfg.custom_pages == [
            {"dir": "marketing", "output": "marketing"},
            {"dir": "playgrounds/raw", "output": "demos"},
        ]

    def test_dark_mode_toggle_default(self, tmp_project: Path):
        assert Config(tmp_project).dark_mode_toggle is True

    def test_back_to_top_default(self, tmp_project: Path):
        assert Config(tmp_project).back_to_top is True

    def test_back_to_top_false(self, tmp_project: Path):
        cfg = write_config(tmp_project, "back_to_top: false\n")
        assert cfg.back_to_top is False

    def test_wide_layout_defaults(self, tmp_project: Path):
        cfg = Config(tmp_project)
        assert cfg.wide_layout_enabled is True
        assert cfg.wide_layout == {
            "default": "normal",
            "content_scale": 1.5,
            "sidebar_scale": 1.2,
            "min_viewport": 1600,
            "prose_max_width": None,
        }

    def test_wide_layout_bool_shorthand(self, tmp_project: Path):
        cfg = write_config(tmp_project, "wide_layout: false\n")
        assert cfg.wide_layout_enabled is False
        assert cfg.wide_layout is None

        cfg = write_config(tmp_project, "wide_layout: true\n")
        assert cfg.wide_layout is not None
        assert cfg.wide_layout["content_scale"] == 1.5

    def test_wide_layout_custom_values(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "wide_layout:\n  default: wide\n  content_scale: 1.75\n"
            "  sidebar_scale: 1\n  min_viewport: 1800\n",
        )
        assert cfg.wide_layout == {
            "default": "wide",
            "content_scale": 1.75,
            "sidebar_scale": 1.0,
            "min_viewport": 1800,
            "prose_max_width": None,
        }

    def test_wide_layout_invalid_values_fall_back(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "wide_layout:\n  default: huge\n  content_scale: 0.5\n"
            "  sidebar_scale: lots\n  min_viewport: -5\n",
        )
        settings = cfg.wide_layout
        assert settings is not None
        assert settings["default"] == "normal"
        assert settings["content_scale"] == 1.5
        assert settings["sidebar_scale"] == 1.2
        assert settings["min_viewport"] == 1600

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("110ch", "110ch"),
            ("72rem", "72rem"),
            ("110", "110ch"),
            (110, "110ch"),
            (0, None),
            ("wide; color: red", None),
            ("null", None),
        ],
    )
    def test_wide_layout_prose_max_width(self, tmp_project: Path, raw, expected):
        value = raw if not isinstance(raw, str) or raw == "null" else f'"{raw}"'
        cfg = write_config(tmp_project, f"wide_layout:\n  prose_max_width: {value}\n")
        assert cfg.wide_layout is not None
        assert cfg.wide_layout["prose_max_width"] == expected

    def test_keyboard_nav_default(self, tmp_project: Path):
        assert Config(tmp_project).keyboard_nav is True

    def test_keyboard_nav_false(self, tmp_project: Path):
        cfg = write_config(tmp_project, "keyboard_nav: false\n")
        assert cfg.keyboard_nav is False

    def test_parser_default(self, tmp_project: Path):
        assert Config(tmp_project).parser == "numpy"

    def test_dynamic_default(self, tmp_project: Path):
        assert Config(tmp_project).dynamic is True

    def test_module_default(self, tmp_project: Path):
        assert Config(tmp_project).module is None

    def test_display_name_default(self, tmp_project: Path):
        assert Config(tmp_project).display_name is None

    def test_authors_default(self, tmp_project: Path):
        assert Config(tmp_project).authors == []

    def test_funding_default(self, tmp_project: Path):
        assert Config(tmp_project).funding is None

    def test_quarto_html_default(self, tmp_project: Path):
        assert Config(tmp_project).quarto_html == {
            "theme": "flatly",
            "toc": True,
            "toc-depth": 2,
            "html-math-method": "katex",
            "lang": "en",
        }

    def test_jupyter_default(self, tmp_project: Path):
        assert Config(tmp_project).jupyter == "python3"

    def test_lang_default(self, tmp_project: Path):
        assert Config(tmp_project).lang == "en"

    def test_lang_custom(self, tmp_project: Path):
        cfg = write_config(tmp_project, "quarto:\n  format:\n    html:\n      lang: fr\n")
        assert cfg.lang == "fr"

    def test_top_level_language_sets_the_language(self, tmp_project: Path):
        # Version 0.17 generated this spelling, so sites that set it must keep their language.
        with pytest.warns(FutureWarning, match="`language` is deprecated"):
            cfg = write_config(tmp_project, "language: fr\n")
        assert cfg.lang == "fr"

    @pytest.mark.filterwarnings("ignore:.*`site` is deprecated:FutureWarning")
    @pytest.mark.filterwarnings("ignore:.*`language` is deprecated:FutureWarning")
    @pytest.mark.parametrize(
        "settings",
        [
            "language: fr\nquarto:\n  format:\n    html:\n      lang: de\n",
            "language: fr\nsite:\n  lang: de\n",
            "language: fr\nsite:\n  language: de\n",
        ],
        ids=["quarto.format.html.lang", "site.lang", "site.language"],
    )
    def test_other_language_spellings_win_over_top_level_language(
        self, tmp_project: Path, settings: str
    ):
        assert write_config(tmp_project, settings).lang == "de"

    def test_top_level_language_mapping_is_not_the_language(self, tmp_project: Path):
        # A mapping is Quarto's `language` (string overrides), not a language tag.
        cfg = write_config(tmp_project, "language:\n  toc-title-document: Sommaire\n")
        assert cfg.lang == "en"

    def test_attribution_default(self, tmp_project: Path):
        assert Config(tmp_project).attribution is True

    def test_attribution_false(self, tmp_project: Path):
        cfg = write_config(tmp_project, "attribution: false\n")
        assert cfg.attribution is False


class TestHomepage:
    def test_default(self, tmp_project: Path):
        assert Config(tmp_project).homepage == "index"

    def test_user_guide(self, tmp_project: Path):
        cfg = write_config(tmp_project, "homepage: user_guide\n")
        assert cfg.homepage == "user_guide"

    def test_invalid_value_falls_back(self, tmp_project: Path, capsys):
        """Covers lines 365-366 (invalid homepage value)."""
        cfg = write_config(tmp_project, "homepage: bogus\n")
        assert cfg.homepage == "index"
        captured = capsys.readouterr()
        assert "Warning: Invalid homepage value" in captured.out


class TestUserGuide:
    def test_default_none(self, tmp_project: Path):
        assert Config(tmp_project).user_guide is None

    def test_string(self, tmp_project: Path):
        cfg = write_config(tmp_project, "user_guide: docs/guides\n")
        assert cfg.user_guide == "docs/guides"
        assert cfg.user_guide_dir == "docs/guides"
        assert cfg.user_guide_is_explicit is False

    def test_list_explicit(self, tmp_project: Path):
        """Covers line 385 (user_guide_is_explicit True branch)."""
        cfg = write_config(
            tmp_project,
            "user_guide:\n  - section: Get Started\n    contents:\n      - intro.qmd\n",
        )
        assert isinstance(cfg.user_guide, list)
        assert cfg.user_guide_is_explicit is True
        assert cfg.user_guide_dir is None


class TestReference:
    def test_default_empty_list(self, tmp_project: Path):
        cfg = Config(tmp_project)
        assert cfg.reference == []
        assert cfg.reference_enabled is True
        assert cfg.reference_title is None
        assert cfg.reference_desc is None

    def test_list_form(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "reference:\n  - title: Core\n    contents:\n      - MyClass\n",
        )
        assert len(cfg.reference) == 1
        assert cfg.reference[0]["title"] == "Core"

    def test_dict_form_with_sections(self, tmp_project: Path):
        """Covers lines 432-436 (dict form with embedded sections)."""
        cfg = write_config(
            tmp_project,
            (
                "reference:\n"
                "  title: API Docs\n"
                "  desc: Full reference\n"
                "  sections:\n"
                "    - title: Core\n"
                "      contents:\n"
                "        - MyClass\n"
            ),
        )
        assert cfg.reference == [{"title": "Core", "contents": ["MyClass"]}]
        assert cfg.reference_title == "API Docs"  # line 447
        assert cfg.reference_desc == "Full reference"  # line 460

    def test_dict_form_without_sections_key(self, tmp_project: Path):
        """Dict form but no 'sections' key → empty list."""
        cfg = write_config(
            tmp_project,
            "reference:\n  title: API Docs\n",
        )
        assert cfg.reference == []

    def test_reference_disabled(self, tmp_project: Path):
        cfg = write_config(tmp_project, "reference: false\n")
        assert cfg.reference_enabled is False
        assert cfg.reference == []

    @pytest.mark.parametrize(
        ("setting", "expected"),
        [
            ("reference: []\n", "reference"),
            ("reference: false\n", "reference"),
            ("reference:\n  output:\n", "reference"),
            ("reference:\n  output: api\n", "api"),
            ("reference:\n  output: api_v2-docs\n", "api_v2-docs"),
            ("reference:\n  output: pkg/python/api_v2\n", "pkg/python/api_v2"),
            ("reference:\n  output: _reference\n", "_reference"),
            ("reference:\n  output: pkg/_reference\n", "pkg/_reference"),
        ],
    )
    def test_output(self, tmp_project: Path, setting: str, expected: str) -> None:
        assert write_config(tmp_project, setting).reference_output == expected

    @pytest.mark.parametrize(
        "value",
        [
            "''",
            "-api",
            ".api",
            "api/-nested",
            "../api",
            "api/../nested",
            "/api",
            "api//nested",
            "api/",
            "api/./nested",
            r"api\nested",
            "3",
            "[api]",
        ],
    )
    def test_output_rejects_unusable_directories(self, tmp_project: Path, value: str) -> None:
        with pytest.raises(ConfigError, match=r"reference\.output: .*relative directory path"):
            write_config(tmp_project, f"reference:\n  output: {value}\n")


class TestMarkdownPages:
    def test_default_true(self, tmp_project: Path):
        cfg = Config(tmp_project)
        assert cfg.markdown_pages is True
        assert cfg.markdown_pages_widget is True

    def test_false(self, tmp_project: Path):
        cfg = write_config(tmp_project, "markdown_pages: false\n")
        assert cfg.markdown_pages is False
        assert cfg.markdown_pages_widget is False

    def test_dict_widget_false(self, tmp_project: Path):
        cfg = write_config(tmp_project, "markdown_pages:\n  widget: false\n")
        assert cfg.markdown_pages is True
        assert cfg.markdown_pages_widget is False

    def test_dict_enabled_false(self, tmp_project: Path):
        cfg = write_config(tmp_project, "markdown_pages:\n  enabled: false\n")
        assert cfg.markdown_pages is False
        assert cfg.markdown_pages_widget is False


class TestMarkdownPagesCanonical:
    def test_default(self, tmp_project: Path):
        cfg = Config(tmp_project)
        assert cfg["markdown_pages"] == {"enabled": True, "widget": True}
        assert cfg.markdown_pages is True
        assert cfg.markdown_pages_widget is True

    def test_bool_false(self, tmp_path: Path):
        cfg = write_config(tmp_path, "markdown_pages: false\n")
        assert cfg.markdown_pages is False
        assert cfg.markdown_pages_widget is False

    def test_widget_only(self, tmp_path: Path):
        cfg = write_config(tmp_path, "markdown_pages:\n  widget: false\n")
        assert cfg.markdown_pages is True
        assert cfg.markdown_pages_widget is False


class TestWebMCP:
    def test_default_off(self, tmp_project: Path):
        cfg = Config(tmp_project)
        assert cfg.webmcp_enabled is False
        assert cfg.webmcp_actions is False
        assert cfg.webmcp_js_api is False
        assert cfg.webmcp_exclude_tools == []
        assert cfg.webmcp_origin_trials == []

    def test_true_enables_with_defaults(self, tmp_path: Path):
        cfg = write_config(tmp_path, "webmcp: true\n")
        assert cfg["webmcp"] == {**DEFAULT_CONFIG["webmcp"], "enabled": True}
        assert cfg.webmcp_enabled is True
        assert cfg.webmcp_actions is True
        assert cfg.webmcp_js_api is True

    def test_false(self, tmp_path: Path):
        cfg = write_config(tmp_path, "webmcp: false\n")
        assert cfg.webmcp_enabled is False
        assert cfg["webmcp.actions"] is True  # sub-defaults survive

    def test_null_keeps_defaults(self, tmp_path: Path):
        cfg = write_config(tmp_path, "webmcp:\n")
        assert cfg["webmcp"] == DEFAULT_CONFIG["webmcp"]

    def test_partial_map(self, tmp_path: Path):
        cfg = write_config(tmp_path, "webmcp:\n  enabled: true\n  actions: false\n")
        assert cfg.webmcp_enabled is True
        assert cfg.webmcp_actions is False
        assert cfg.webmcp_js_api is True

    def test_settings_need_enabled(self, tmp_path: Path):
        cfg = write_config(tmp_path, "webmcp:\n  actions: true\n  js_api: true\n")
        assert cfg.webmcp_actions is False
        assert cfg.webmcp_js_api is False

    def test_exclude_known_tools(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
        cfg = write_config(tmp_path, "webmcp:\n  exclude_tools: [set_theme, list_api]\n")
        assert cfg.webmcp_exclude_tools == ["set_theme", "list_api"]
        assert "Warning" not in capsys.readouterr().out

    def test_exclude_unknown_tool_warns(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
        cfg = write_config(tmp_path, "webmcp:\n  exclude_tools: [set_theme, get_pages]\n")
        assert cfg.webmcp_exclude_tools == ["set_theme", "get_pages"]
        out = capsys.readouterr().out
        assert "webmcp.exclude_tools names unknown tools: get_pages." in out
        assert "Known tools:" in out
        assert "get_page," in out

    def test_empty_lists_read_as_empty(self, tmp_path: Path):
        cfg = write_config(tmp_path, "webmcp:\n  exclude_tools:\n  origin_trials:\n")
        assert cfg.webmcp_exclude_tools == []
        assert cfg.webmcp_origin_trials == []

    def test_exclude_tools_string_is_rejected(self, tmp_path: Path):
        with pytest.raises(ConfigError, match="webmcp.exclude_tools: 'set_theme' must be a list"):
            write_config(tmp_path, "webmcp:\n  exclude_tools: set_theme\n")

    def test_exclude_tools_non_string_entry_is_rejected(self, tmp_path: Path):
        with pytest.raises(ConfigError, match="webmcp.exclude_tools"):
            write_config(tmp_path, "webmcp:\n  exclude_tools: [set_theme, 3]\n")

    def test_origin_trials_are_stripped(self, tmp_path: Path):
        cfg = write_config(tmp_path, "webmcp:\n  origin_trials: ['  AbC123  ', XyZ]\n")
        assert cfg.webmcp_origin_trials == ["AbC123", "XyZ"]

    @pytest.mark.parametrize("tokens", ["['']", "['   ']", "[1]", "token"])
    def test_bad_origin_trials_are_rejected(self, tmp_path: Path, tokens: str):
        with pytest.raises(ConfigError, match="webmcp.origin_trials.*non-empty strings"):
            write_config(tmp_path, f"webmcp:\n  origin_trials: {tokens}\n")

    def test_non_mapping_is_rejected(self, tmp_path: Path):
        with pytest.raises(ConfigError, match="webmcp: 'yes please' must be a mapping"):
            write_config(tmp_path, "webmcp: yes please\n")


class TestAddFunctionParentheses:
    def test_partial_mapping_keeps_the_other_defaults(self, tmp_path: Path):
        cfg = write_config(tmp_path, "add_function_parentheses:\n  headings: false\n")
        assert cfg.add_function_parentheses_headings is False
        assert cfg.add_function_parentheses_summary_rows is True
        assert cfg.add_function_parentheses_sidebar is False
        assert cfg.add_function_parentheses_links is True

    def test_boolean_is_rejected(self, tmp_path: Path):
        with pytest.raises(ConfigError, match="add_function_parentheses: False must be a mapping"):
            write_config(tmp_path, "add_function_parentheses: false\n")


class TestLogo:
    def test_default_none(self, tmp_project: Path):
        cfg = Config(tmp_project)
        assert cfg.logo is None
        assert cfg.logo_show_title is False

    def test_string(self, tmp_project: Path):
        """Covers line 503 (logo string → dict expansion)."""
        cfg = write_config(tmp_project, "logo: assets/logo.svg\n")
        assert cfg.logo == {
            "light": "assets/logo.svg",
            "dark": "assets/logo.svg",
            "show_title": False,
        }

    def test_dark_only(self, tmp_project: Path):
        """A dark-only variant still counts as a logo being set, and `light`
        falls back to the same asset so navbar-logo injection (core.py) never
        sees a `None` `light` path (roborev #801 finding 2).
        """
        cfg = write_config(tmp_project, "logo:\n  dark: d.svg\n")
        assert cfg.logo is not None
        assert cfg.logo["dark"] == "d.svg"
        assert cfg.logo["light"] == "d.svg"

    def test_dict(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "logo:\n  light: light.svg\n  dark: dark.svg\n  show_title: true\n",
        )
        assert cfg.logo == {"light": "light.svg", "dark": "dark.svg", "show_title": True}
        assert cfg.logo_show_title is True

    def test_unsupported_type_returns_none(self, tmp_project: Path):
        """Covers line 506 (logo fallback None for non-str/dict)."""
        cfg = write_config(tmp_project, "logo: 123\n")
        assert cfg.logo is None


class TestHero:
    def test_default_no_logo(self, tmp_project: Path):
        """hero=None and no logo → hero disabled."""
        cfg = Config(tmp_project)
        assert cfg.hero_enabled is False
        assert cfg.hero_explicitly_disabled is False
        assert cfg.hero == {
            "enabled": None,
            "logo": None,
            "logo_height": "200px",
            "name": None,
            "tagline": None,
            "badges": "auto",
            "starfield": False,
        }

    def test_auto_enable_with_logo(self, tmp_project: Path):
        """hero=None + logo configured → hero auto-enabled."""
        cfg = write_config(tmp_project, "logo: logo.svg\n")
        assert cfg.hero_enabled is True

    def test_hero_false(self, tmp_project: Path):
        """Covers line 525 (hero=False)."""
        cfg = write_config(tmp_project, "hero: false\n")
        assert cfg.hero_enabled is False
        assert cfg.hero_explicitly_disabled is True

    def test_hero_true(self, tmp_project: Path):
        """Covers line 528 (hero=True → enabled)."""
        cfg = write_config(tmp_project, "hero: true\n")
        assert cfg.hero_enabled is True

    def test_hero_dict_enabled(self, tmp_project: Path):
        """A dict form with an explicit `enabled: true` and a customization field."""
        cfg = write_config(tmp_project, "hero:\n  enabled: true\n  name: My Package\n")
        assert cfg.hero_enabled is True

    def test_hero_dict_any_field_enables_for_backward_compat(self, tmp_project: Path):
        """A hero dict without `enabled` still enables the hero (backward compat).

        Not the documented go-forward contract (see user_guide/11-theming.qmd,
        which now describes the logo-driven auto-enable model), but existing
        configs that set hero sub-fields without `enabled` or a logo must keep
        rendering a hero — silently preserved for compatibility.
        """
        cfg = write_config(tmp_project, "hero:\n  name: My Package\n")
        assert cfg.hero_enabled is True

    def test_hero_logo_only_auto_enables(self, tmp_project: Path):
        """
        Verify that an explicit `hero.logo` enables the hero without a top-level `logo`

        The hero's logo fallback order is explicit `hero.logo`, detected hero logo,
        navbar logo, then detected navbar logo. Automatic enabling must consider
        both hero and navbar logos.
        """
        cfg = write_config(tmp_project, "hero:\n  logo: x.svg\n")
        assert cfg.hero_enabled is True

    def test_empty_hero_dict_enables_for_backward_compat(self, tmp_project: Path):
        """An empty hero dict (`hero: {}`) enables the hero.

        Matches the documented `hero` summary table in user_guide/11-theming.qmd:
        "`false` to disable; `true` to force-enable; dict to customize".
        """
        cfg = write_config(tmp_project, "hero: {}\n")
        assert cfg.hero_enabled is True

    def test_hero_null_with_no_logo_stays_disabled(self, tmp_project: Path):
        """`hero: null` is not a dict, so it falls back to logo-based auto-detection."""
        cfg = write_config(tmp_project, "hero: null\n")
        assert cfg.hero_enabled is False

    def test_hero_dict_with_badges_false_and_no_logo_enables(self, tmp_project: Path):
        """Regression: `hero: {name: ..., badges: false}` without a logo still
        enables the hero (roborev #801 finding 1).
        """
        cfg = write_config(tmp_project, "hero:\n  name: My Package\n  badges: false\n")
        assert cfg.hero_enabled is True
        assert cfg.hero_badges is None

    def test_hero_dict_explicitly_disabled(self, tmp_project: Path):
        """Covers line 540 (hero dict with enabled: false)."""
        cfg = write_config(tmp_project, "hero:\n  enabled: false\n")
        assert cfg.hero_enabled is False
        assert cfg.hero_explicitly_disabled is True

    def test_hero_logo_dark_only_falls_back_to_light(self, tmp_project: Path):
        """
        Verify that a dark-only `hero.logo` also resolves to a `light` asset

        The top-level `logo` uses the same fallback. Without it, the homepage hero
        silently drops the image entirely.
        """
        cfg = write_config(tmp_project, "hero:\n  logo:\n    dark: hero-d.svg\n")
        assert cfg.hero_logo["dark"] == "hero-d.svg"
        assert cfg.hero_logo["light"] == "hero-d.svg"


class TestHeroLogo:
    def test_default_none(self, tmp_project: Path):
        cfg = Config(tmp_project)
        assert cfg.hero_logo is None

    def test_explicit_logo(self, tmp_project: Path):
        cfg = write_config(tmp_project, "hero:\n  logo: hero.svg\n")
        assert cfg.hero_logo == "hero.svg"

    def test_suppressed(self, tmp_project: Path):
        """Covers line 567 (hero logo = false)."""
        cfg = write_config(tmp_project, "hero:\n  logo: false\n")
        assert cfg.hero_logo is False

    def test_hero_logo_height_default(self, tmp_project: Path):
        cfg = Config(tmp_project)
        assert cfg.hero_logo_height == "200px"

    def test_hero_logo_height_custom(self, tmp_project: Path):
        cfg = write_config(tmp_project, "hero:\n  logo_height: 300px\n")
        assert cfg.hero_logo_height == "300px"


class TestHeroName:
    def test_default_fallback_to_display_name(self, tmp_project: Path):
        cfg = write_config(tmp_project, "display_name: My Pkg\n")
        assert cfg.hero_name == "My Pkg"

    def test_custom(self, tmp_project: Path):
        cfg = write_config(tmp_project, "hero:\n  name: Custom Name\n")
        assert cfg.hero_name == "Custom Name"

    def test_suppressed(self, tmp_project: Path):
        """Covers line 587 (hero name = false → False)."""
        cfg = write_config(tmp_project, "hero:\n  name: false\n")
        assert cfg.hero_name is False


class TestHeroTagline:
    def test_default_none(self, tmp_project: Path):
        cfg = Config(tmp_project)
        assert cfg.hero_tagline is None

    def test_custom(self, tmp_project: Path):
        cfg = write_config(tmp_project, "hero:\n  tagline: A great package\n")
        assert cfg.hero_tagline == "A great package"

    def test_suppressed(self, tmp_project: Path):
        """Covers line 602 (hero tagline = false → "")."""
        cfg = write_config(tmp_project, "hero:\n  tagline: false\n")
        assert cfg.hero_tagline == ""


class TestHeroBadges:
    def test_default_auto(self, tmp_project: Path):
        cfg = Config(tmp_project)
        assert cfg.hero_badges == "auto"

    def test_explicit_list(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "hero:\n  badges:\n    - url: https://badge.svg\n",
        )
        assert cfg.hero_badges == [{"url": "https://badge.svg"}]

    def test_suppressed(self, tmp_project: Path):
        """Covers line 615 (hero badges = false → None)."""
        cfg = write_config(tmp_project, "hero:\n  badges: false\n")
        assert cfg.hero_badges is None


class TestHeroCanonical:
    def test_default_auto(self, tmp_project: Path):
        cfg = Config(tmp_project)
        assert cfg["hero.logo_height"] == "200px"
        assert cfg["hero.badges"] == "auto"
        assert cfg.hero_enabled is False  # no logo -> auto resolves off
        assert cfg.hero_logo_height == "200px"
        assert cfg.hero_badges == "auto"

    def test_false_disables(self, tmp_path: Path):
        cfg = write_config(tmp_path, "hero: false\n")
        assert cfg.hero_enabled is False
        assert cfg.hero_explicitly_disabled is True

    def test_true_enables(self, tmp_path: Path):
        cfg = write_config(tmp_path, "hero: true\n")
        assert cfg.hero_enabled is True

    def test_dict_overrides(self, tmp_path: Path):
        cfg = write_config(tmp_path, "hero:\n  logo_height: 300px\n")
        assert cfg.hero_logo_height == "300px"
        assert cfg.hero_badges == "auto"  # untouched sub-default survives


class TestFavicon:
    def test_default_none(self, tmp_project: Path):
        assert Config(tmp_project).favicon is None

    def test_string(self, tmp_project: Path):
        cfg = write_config(tmp_project, "favicon: favicon.ico\n")
        assert cfg.favicon == {"icon": "favicon.ico"}

    def test_dict(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "favicon:\n  icon: favicon.ico\n  apple_touch: apple.png\n",
        )
        assert cfg.favicon == {"icon": "favicon.ico", "apple_touch": "apple.png"}

    def test_unsupported_type_returns_none(self, tmp_project: Path):
        cfg = write_config(tmp_project, "favicon: 42\n")
        assert cfg.favicon is None


class TestAnnouncement:
    def test_default_none(self, tmp_project: Path):
        assert Config(tmp_project).announcement is None

    def test_false(self, tmp_project: Path):
        cfg = write_config(tmp_project, "announcement: false\n")
        assert cfg.announcement is None

    def test_string(self, tmp_project: Path):
        """Covers line 655 (announcement string → normalized dict)."""
        cfg = write_config(tmp_project, "announcement: New release!\n")
        assert cfg.announcement == {
            "content": "New release!",
            "type": "info",
            "dismissable": True,
            "url": None,
            "style": None,
            "position": "above-navbar",
        }

    def test_dict_full(self, tmp_project: Path):
        """Covers line 659 (announcement dict)."""
        cfg = write_config(
            tmp_project,
            (
                "announcement:\n"
                "  content: Big news\n"
                "  type: warning\n"
                "  dismissable: false\n"
                "  url: https://example.com\n"
                "  style: custom\n"
                "  position: below-navbar\n"
            ),
        )
        assert cfg.announcement == {
            "content": "Big news",
            "type": "warning",
            "dismissable": False,
            "url": "https://example.com",
            "style": "custom",
            "position": "below-navbar",
        }

    def test_position_defaults_above_navbar_for_string(self, tmp_project: Path):
        cfg = write_config(tmp_project, "announcement: Hi\n")
        assert cfg.announcement["position"] == "above-navbar"

    def test_position_defaults_above_navbar_for_dict(self, tmp_project: Path):
        cfg = write_config(tmp_project, "announcement:\n  content: Hi\n")
        assert cfg.announcement["position"] == "above-navbar"

    def test_position_below_navbar(self, tmp_project: Path):
        cfg = write_config(tmp_project, "announcement:\n  content: Hi\n  position: below-navbar\n")
        assert cfg.announcement["position"] == "below-navbar"

    def test_position_invalid_falls_back_to_above(self, tmp_project: Path):
        cfg = write_config(tmp_project, "announcement:\n  content: Hi\n  position: sideways\n")
        assert cfg.announcement["position"] == "above-navbar"

    def test_dict_empty_content_returns_none(self, tmp_project: Path):
        cfg = write_config(tmp_project, "announcement:\n  type: info\n")
        assert cfg.announcement is None

    def test_unsupported_type_returns_none(self, tmp_project: Path):
        cfg = write_config(tmp_project, "announcement: 123\n")
        assert cfg.announcement is None


class TestAnnouncementCanonical:
    def test_default_none(self, tmp_project: Path):
        assert Config(tmp_project)["announcement.type"] == "info"
        assert Config(tmp_project).announcement is None  # content null

    def test_string_shorthand(self, tmp_path: Path):
        cfg = write_config(tmp_path, 'announcement: "Heads up"\n')
        a = cfg.announcement
        assert a["content"] == "Heads up"
        assert a["type"] == "info"
        assert a["dismissable"] is True

    def test_dict_partial(self, tmp_path: Path):
        cfg = write_config(tmp_path, "announcement:\n  content: Hi\n  type: warning\n")
        a = cfg.announcement
        assert a["type"] == "warning"
        assert a["dismissable"] is True


class TestIncludeInHeader:
    def test_default_empty(self, tmp_project: Path):
        assert Config(tmp_project).include_in_header == []

    def test_none_value(self, tmp_project: Path):
        """Covers line 678 (include_in_header: null → [])."""
        cfg = write_config(tmp_project, "include_in_header: null\n")
        assert cfg.include_in_header == []

    def test_string(self, tmp_project: Path):
        """Covers line 680 (string → [{"text": ...}])."""
        cfg = write_config(
            tmp_project,
            "include_in_header: '<script src=\"x.js\"></script>'\n",
        )
        assert cfg.include_in_header == [{"text": '<script src="x.js"></script>'}]

    def test_list_of_strings(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "include_in_header:\n  - '<script>1</script>'\n  - '<script>2</script>'\n",
        )
        assert cfg.include_in_header == [
            {"text": "<script>1</script>"},
            {"text": "<script>2</script>"},
        ]

    def test_list_of_dicts(self, tmp_project: Path):
        """Covers lines 686-687 (dict items in list)."""
        cfg = write_config(
            tmp_project,
            "include_in_header:\n  - file: extra.html\n",
        )
        assert cfg.include_in_header == [{"file": "extra.html"}]

    def test_list_mixed(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "include_in_header:\n  - '<script>x</script>'\n  - file: extra.html\n",
        )
        assert cfg.include_in_header == [
            {"text": "<script>x</script>"},
            {"file": "extra.html"},
        ]

    def test_list_with_unsupported_item_type(self, tmp_project: Path):
        """Covers branch 686→683 (list item neither str nor dict is skipped)."""
        cfg = Config(tmp_project)
        cfg._config["include_in_header"] = ["<script>x</script>", 42, {"file": "a.html"}]
        assert cfg.include_in_header == [
            {"text": "<script>x</script>"},
            {"file": "a.html"},
        ]

    def test_unsupported_type_returns_empty(self, tmp_project: Path):
        """Covers line 689 (non-str/list/None → [])."""
        cfg = write_config(tmp_project, "include_in_header: 42\n")
        assert cfg.include_in_header == []


class TestFreeze:
    def test_default_auto(self, tmp_project: Path):
        assert Config(tmp_project).freeze == "auto"

    def test_auto_string(self, tmp_project: Path):
        cfg = write_config(tmp_project, "freeze: auto\n")
        assert cfg.freeze == "auto"

    def test_true_bool(self, tmp_project: Path):
        cfg = write_config(tmp_project, "freeze: true\n")
        assert cfg.freeze is True

    def test_false_disabled(self, tmp_project: Path):
        cfg = write_config(tmp_project, "freeze: false\n")
        assert cfg.freeze is None

    def test_dict_form_mode(self, tmp_project: Path):
        cfg = write_config(tmp_project, "freeze:\n  mode: auto\n  pre_render: restore.py\n")
        assert cfg.freeze == "auto"

    def test_dict_form_mode_true(self, tmp_project: Path):
        cfg = write_config(tmp_project, "freeze:\n  mode: true\n")
        # YAML parses `mode: true` as boolean True
        assert cfg.freeze is True

    def test_string_true(self, tmp_project: Path):
        """String 'true' is normalized to boolean True."""
        cfg = write_config(tmp_project, 'freeze: "true"\n')
        assert cfg.freeze is True


class TestFreezeCanonical:
    def test_default_auto(self, tmp_project: Path):
        assert Config(tmp_project)["freeze.mode"] == "auto"
        assert Config(tmp_project).freeze == "auto"

    def test_null_disables(self, tmp_path: Path):
        cfg = write_config(tmp_path, "freeze: null\n")
        assert cfg.freeze is None

    def test_true(self, tmp_path: Path):
        cfg = write_config(tmp_path, "freeze: true\n")
        assert cfg.freeze is True

    def test_pre_render_from_dict(self, tmp_path: Path):
        cfg = write_config(tmp_path, "freeze:\n  mode: auto\n  pre_render: cp.sh\n")
        assert cfg.pre_render == ["cp.sh"]


class TestPreRender:
    def test_default_empty(self, tmp_project: Path):
        assert Config(tmp_project).pre_render == []

    def test_single_string(self, tmp_project: Path):
        cfg = write_config(tmp_project, "pre_render: scripts/restore.py\n")
        assert cfg.pre_render == ["scripts/restore.py"]

    def test_list(self, tmp_project: Path):
        cfg = write_config(tmp_project, "pre_render:\n  - scripts/a.py\n  - scripts/b.py\n")
        assert cfg.pre_render == ["scripts/a.py", "scripts/b.py"]

    def test_from_freeze_dict(self, tmp_project: Path):
        cfg = write_config(tmp_project, "freeze:\n  mode: auto\n  pre_render: scripts/restore.py\n")
        assert cfg.pre_render == ["scripts/restore.py"]

    def test_freeze_dict_list(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "freeze:\n  mode: auto\n  pre_render:\n    - a.py\n    - b.py\n",
        )
        assert cfg.pre_render == ["a.py", "b.py"]

    def test_combined_no_duplicates(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "freeze:\n  mode: auto\n  pre_render: scripts/restore.py\npre_render: scripts/restore.py\n",
        )
        assert cfg.pre_render == ["scripts/restore.py"]

    def test_combined_different_scripts(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "freeze:\n  mode: auto\n  pre_render: a.py\npre_render: b.py\n",
        )
        assert cfg.pre_render == ["a.py", "b.py"]


class TestExpandFreezeShorthand:
    """Expansion of page-level `freeze:` settings into `execute:` blocks"""

    def test_shorthand_auto(self, tmp_path: Path):
        qmd = tmp_path / "page.qmd"
        qmd.write_text("---\ntitle: Test\nfreeze: auto\n---\n\n# Hello\n")

        modified = prerender.expand_freeze_shorthand(tmp_path)

        assert modified == ["page.qmd"]
        assert "execute:\n  freeze: auto" in qmd.read_text()

    def test_shorthand_true(self, tmp_path: Path):
        qmd = tmp_path / "page.qmd"
        qmd.write_text("---\ntitle: Test\nfreeze: true\n---\n\n# Hello\n")

        modified = prerender.expand_freeze_shorthand(tmp_path)

        assert len(modified) == 1
        assert "execute:\n  freeze: true" in qmd.read_text()

    def test_already_nested_unchanged(self, tmp_path: Path):
        qmd = tmp_path / "page.qmd"
        original = "---\ntitle: Test\nexecute:\n  freeze: auto\n---\n\n# Hello\n"
        qmd.write_text(original)

        modified = prerender.expand_freeze_shorthand(tmp_path)

        assert modified == []
        assert qmd.read_text() == original

    @pytest.mark.parametrize(
        "original",
        [
            pytest.param("# No frontmatter\n", id="no-front-matter"),
            pytest.param("---\nfreeze: auto\n", id="unclosed-front-matter"),
            pytest.param("---\ntitle: Normal Page\n---\n\n# Hello\n", id="no-freeze-key"),
        ],
    )
    def test_pages_without_the_shorthand_unchanged(self, tmp_path: Path, original: str):
        qmd = tmp_path / "page.qmd"
        qmd.write_text(original)

        modified = prerender.expand_freeze_shorthand(tmp_path)

        assert modified == []
        assert qmd.read_text() == original

    @pytest.mark.parametrize(
        ("execute", "expected"),
        [
            pytest.param(
                "execute:\n  echo: false\n",
                "execute:\n  freeze: auto\n  echo: false\n",
                id="block",
            ),
            pytest.param(
                "execute:\n    echo: false\n",
                "execute:\n    freeze: auto\n    echo: false\n",
                id="block-four-spaces",
            ),
            pytest.param(
                "execute: {echo: false}\n",
                "execute: {freeze: auto, echo: false}\n",
                id="flow",
            ),
            pytest.param("execute: {}\n", "execute: {freeze: auto}\n", id="empty-flow"),
        ],
    )
    def test_existing_execute_gains_freeze(self, tmp_path: Path, execute: str, expected: str):
        qmd = tmp_path / "page.qmd"
        qmd.write_text(f"---\ntitle: Test\n{execute}freeze: auto\n---\n\n# Hi\n")

        modified = prerender.expand_freeze_shorthand(tmp_path)

        assert modified == ["page.qmd"]
        assert qmd.read_text() == f"---\ntitle: Test\n{expected}---\n\n# Hi\n"

    def test_existing_execute_freeze_wins(self, tmp_path: Path):
        qmd = tmp_path / "page.qmd"
        qmd.write_text("---\nfreeze: auto\nexecute: {freeze: false}\n---\n\n# Hi\n")

        modified = prerender.expand_freeze_shorthand(tmp_path)

        assert modified == ["page.qmd"]
        assert qmd.read_text() == "---\nexecute: {freeze: false}\n---\n\n# Hi\n"

    def test_multiple_files(self, tmp_path: Path):
        subdir = tmp_path / "user-guide"
        subdir.mkdir()
        (tmp_path / "a.qmd").write_text("---\nfreeze: auto\n---\n\n# A\n")
        (subdir / "b.qmd").write_text("---\nfreeze: true\n---\n\n# B\n")
        (tmp_path / "c.qmd").write_text("---\ntitle: No freeze\n---\n\n# C\n")

        modified = prerender.expand_freeze_shorthand(tmp_path)

        assert sorted(modified) == ["a.qmd", str(Path("user-guide", "b.qmd"))]


class TestNavbarStyle:
    def test_default_none(self, tmp_project: Path):
        assert Config(tmp_project).navbar_style is None

    def test_custom(self, tmp_project: Path):
        cfg = write_config(tmp_project, "navbar_style: sky\n")
        assert cfg.navbar_style == "sky"


class TestNavbarColor:
    def test_default_none(self, tmp_project: Path):
        assert Config(tmp_project).navbar_color is None

    def test_string(self, tmp_project: Path):
        """Covers line 720 (string → light+dark dict)."""
        cfg = write_config(tmp_project, "navbar_color: '#336699'\n")
        assert cfg.navbar_color == {"light": "#336699", "dark": "#336699"}

    def test_dict(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "navbar_color:\n  light: '#fff'\n  dark: '#333'\n",
        )
        assert cfg.navbar_color == {"light": "#fff", "dark": "#333"}

    def test_dict_empty_returns_none(self, tmp_project: Path):
        """Covers line 728 (empty dict → None)."""
        cfg = write_config(tmp_project, "navbar_color:\n  invalid_key: foo\n")
        assert cfg.navbar_color is None

    def test_overridden_by_navbar_style(self, tmp_project: Path):
        """navbar_style takes precedence → navbar_color returns None."""
        cfg = write_config(
            tmp_project,
            "navbar_style: sky\nnavbar_color: '#336699'\n",
        )
        assert cfg.navbar_color is None

    def test_false_returns_none(self, tmp_project: Path):
        cfg = write_config(tmp_project, "navbar_color: false\n")
        assert cfg.navbar_color is None

    def test_unsupported_type_returns_none(self, tmp_project: Path):
        """Covers line 728 (non-str/dict → None)."""
        cfg = Config(tmp_project)
        cfg._config["navbar_color"] = 42
        assert cfg.navbar_color is None


class TestContentStyle:
    def test_default_none(self, tmp_project: Path):
        assert Config(tmp_project).content_style is None

    def test_string(self, tmp_project: Path):
        """Covers line 741 (string → preset+pages dict)."""
        cfg = write_config(tmp_project, "content_style: peach\n")
        assert cfg.content_style == {"preset": "peach", "pages": "all"}

    def test_dict_with_homepage(self, tmp_project: Path):
        cfg = write_config(
            tmp_project,
            "content_style:\n  preset: lilac\n  pages: homepage\n",
        )
        assert cfg.content_style == {"preset": "lilac", "pages": "homepage"}

    def test_dict_invalid_pages_falls_back(self, tmp_project: Path):
        """Covers line 744 (invalid pages value → 'all')."""
        cfg = write_config(
            tmp_project,
            "content_style:\n  preset: sky\n  pages: invalid\n",
        )
        assert cfg.content_style == {"preset": "sky", "pages": "all"}

    def test_dict_missing_preset_returns_none(self, tmp_project: Path):
        cfg = write_config(tmp_project, "content_style:\n  pages: all\n")
        assert cfg.content_style is None

    def test_false_returns_none(self, tmp_project: Path):
        cfg = write_config(tmp_project, "content_style: false\n")
        assert cfg.content_style is None

    def test_unsupported_type_returns_none(self, tmp_project: Path):
        """Covers line 746 (non-str/dict → None)."""
        cfg = write_config(tmp_project, "content_style: 42\n")
        assert cfg.content_style is None


class TestContentStyleCanonical:
    def test_default_none(self, tmp_project: Path):
        assert Config(tmp_project)["content_style.pages"] == "all"
        assert Config(tmp_project).content_style is None

    def test_string_shorthand(self, tmp_path: Path):
        cfg = write_config(tmp_path, "content_style: sky\n")
        assert cfg.content_style == {"preset": "sky", "pages": "all"}

    def test_dict(self, tmp_path: Path):
        cfg = write_config(tmp_path, "content_style:\n  preset: peach\n  pages: homepage\n")
        assert cfg.content_style == {"preset": "peach", "pages": "homepage"}


class TestLogoCanonical:
    def test_default_none(self, tmp_project: Path):
        assert Config(tmp_project)["logo.show_title"] is False
        assert Config(tmp_project).logo is None

    def test_string_shorthand(self, tmp_path: Path):
        cfg = write_config(tmp_path, "logo: assets/logo.svg\n")
        assert cfg.logo == {
            "light": "assets/logo.svg",
            "dark": "assets/logo.svg",
            "show_title": False,
        }

    def test_dict_show_title(self, tmp_path: Path):
        cfg = write_config(tmp_path, "logo:\n  light: a.svg\n  show_title: true\n")
        assert cfg.logo_show_title is True


class TestExistsAndToDict:
    def test_exists_true(self, tmp_project: Path):
        cfg = write_config(tmp_project, "parser: google\n")
        assert cfg.exists() is True

    def test_exists_false(self, tmp_project: Path):
        cfg = Config(tmp_project)
        assert cfg.exists() is False

    def test_to_dict_returns_copy(self, tmp_project: Path):
        cfg = Config(tmp_project)
        d = cfg.to_dict()
        assert d == cfg._config
        assert d is not cfg._config  # must be a copy


class TestModuleFunctions:
    def test_load_config_str_path(self, tmp_project: Path):
        (tmp_project / "great-docs.yml").write_text("parser: sphinx\n")
        cfg = load_config(str(tmp_project))
        assert isinstance(cfg, Config)
        assert cfg.parser == "sphinx"

    def test_load_config_path_object(self, tmp_project: Path):
        cfg = load_config(tmp_project)
        assert isinstance(cfg, Config)

    def test_create_default_config_is_string(self):
        result = create_default_config()
        assert isinstance(result, str)
        assert "Great Docs Configuration" in result
        assert "parser:" in result


# ── custom_pages edge cases ────────────────────────────────────────────


def test_custom_pages_dict_no_output(tmp_path):
    """Dict entry with missing output falls back to dir name."""
    cfg = write_config(tmp_path, "custom_pages:\n  - dir: my_pages\n")
    result = cfg.custom_pages
    assert result == [{"dir": "my_pages", "output": "my_pages"}]


def test_custom_pages_dict_empty_output(tmp_path):
    """Dict entry with empty-string output falls back to dir name."""
    cfg = write_config(tmp_path, 'custom_pages:\n  - dir: my_pages\n    output: ""\n')
    result = cfg.custom_pages
    assert result[0]["output"] == "my_pages"


# ── dark_mode_toggle ───────────────────────────────────────────────────


def test_dark_mode_toggle_false(tmp_path):
    """dark_mode_toggle returns False when explicitly disabled."""
    cfg = write_config(tmp_path, "dark_mode_toggle: false\n")
    assert cfg.dark_mode_toggle is False


# ── jupyter ────────────────────────────────────────────────────────────


def test_jupyter_custom_kernel(tmp_path):
    """jupyter returns custom kernel name when configured."""
    cfg = write_config(tmp_path, "jupyter: ir\n")
    assert cfg.jupyter == "ir"


# ── social_cards properties ────────────────────────────────────────────


def test_social_cards_image(tmp_path):
    """social_cards_image returns image path from dict config."""
    cfg = write_config(tmp_path, "social_cards:\n  image: card.png\n")
    assert cfg.social_cards_image == "card.png"


def test_social_cards_image_none(tmp_path):
    """social_cards_image returns None when not dict."""
    cfg = write_config(tmp_path, "social_cards: true\n")
    assert cfg.social_cards_image is None


def test_social_cards_twitter_card(tmp_path):
    """social_cards_twitter_card returns card type."""
    cfg = write_config(tmp_path, "social_cards:\n  twitter_card: summary_large_image\n")
    assert cfg.social_cards_twitter_card == "summary_large_image"


def test_social_cards_twitter_site(tmp_path):
    """social_cards_twitter_site returns handle."""
    cfg = write_config(tmp_path, "social_cards:\n  twitter_site: '@myhandle'\n")
    assert cfg.social_cards_twitter_site == "@myhandle"


# ── tags_index_page ───────────────────────────────────────────────────


def test_tags_index_page_true(tmp_path):
    """tags_index_page returns True when tags are enabled."""
    cfg = write_config(tmp_path, "tags: true\n")
    assert cfg.tags_index_page is True


def test_tags_index_page_false_when_disabled(tmp_path):
    """tags_index_page returns False when tags disabled."""
    cfg = Config(tmp_path)
    assert cfg.tags_index_page is False


class TestMemberPageConfiguration:
    def test_defaults_use_automatic_limit(self, tmp_project: Path) -> None:
        cfg = Config(tmp_project)
        assert cfg.members_on_same_page is None
        assert cfg.max_members_on_same_page == 5

    @pytest.mark.parametrize("value", [True, False, None])
    def test_global_override(self, tmp_project: Path, value: bool | None) -> None:
        cfg = write_config(tmp_project, {"members_on_same_page": value})
        assert cfg.members_on_same_page is value

    @pytest.mark.parametrize("value", [0, 1, 5, 1000])
    def test_accepts_nonnegative_member_limit(self, tmp_project: Path, value: int) -> None:
        cfg = write_config(tmp_project, {"max_members_on_same_page": value})
        assert cfg.max_members_on_same_page == value

    @pytest.mark.parametrize("value", [0, 1, 5, "true", [], {}])
    def test_global_override_rejects_non_booleans(self, tmp_project: Path, value: object) -> None:
        with pytest.raises(ConfigError, match="members_on_same_page.*true, false or null"):
            write_config(tmp_project, {"members_on_same_page": value})

    @pytest.mark.parametrize("value", [True, False, None, -1, 3.9, "5", [], {}])
    def test_member_limit_rejects_invalid_values(self, tmp_project: Path, value: object) -> None:
        with pytest.raises(ConfigError, match="max_members_on_same_page.*non-negative integer"):
            write_config(tmp_project, {"max_members_on_same_page": value})


def _quarto_config_for(tmp_path: Path, gd_yaml: str) -> dict:
    """
    Return the Quarto configuration assembled from the supplied project settings
    """
    from great_docs import GreatDocs
    from great_docs._website import quarto_yml

    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "test"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    (tmp_path / "great-docs.yml").write_text(gd_yaml, encoding="utf-8")
    docs = GreatDocs(project_path=str(tmp_path))
    docs.layout.build_dir.mkdir(parents=True, exist_ok=True)
    quarto_yml.write_initial(docs.layout.build_dir)
    update_quarto_config(docs, make_run(docs))
    return quarto_yml.read(docs.layout.build_dir)


def test_quarto_html_excludes_css(tmp_path: Path):
    cfg = write_config(
        tmp_path,
        "quarto:\n  format:\n    html:\n      grid: {sidebar-width: 250px}\n"
        "      css: custom.css\n",
    )
    assert cfg.quarto_html["grid"] == {"sidebar-width": "250px"}
    assert "css" not in cfg.quarto_html
    assert cfg.css == ["custom.css"]


class TestYamlCompleteness:
    def test_new_keys_present(self, tmp_project: Path):
        cfg = Config(tmp_project)
        assert cfg["bibliography"] == []
        assert cfg["csl"] is None
        assert cfg["cli.title"] is None
        assert cfg["cli.desc"] is None
        assert cfg["cli.sections"] == []
        assert cfg["tags.location"] == "top"


class TestTypedEmptyDefaults:
    def test_pre_render_default_is_empty_list(self, tmp_project: Path):
        assert Config(tmp_project)["pre_render"] == []
        assert Config(tmp_project).pre_render == []

    @pytest.mark.parametrize(
        ("value", "expected"),
        [("[]", []), ("a.py", ["a.py"]), ("[a.py, b.py, a.py]", ["a.py", "b.py"])],
    )
    def test_post_render_scripts(self, tmp_project: Path, value: str, expected: list[str]) -> None:
        config = write_config(tmp_project, f"quarto:\n  project:\n    post-render: {value}\n")
        assert config.post_render == expected

    def test_render_excludes_are_quarto_patterns(self, tmp_project: Path) -> None:
        config = write_config(
            tmp_project,
            'quarto: {project: {render: ["!guide/examples/", "!/guide/*.ipynb"]}}',
        )

        assert config.render_excludes == ["guide/examples/", "/guide/*.ipynb"]

    @pytest.mark.parametrize("value", ['"*.qmd"', '["*.qmd"]', '["!"]', '["!!guide/"]', "[true]"])
    def test_render_requires_a_list_of_exclusions(self, tmp_project: Path, value: str) -> None:
        with pytest.raises(ConfigError, match=r"quarto\.project\.render must be a list"):
            write_config(tmp_project, f"quarto: {{project: {{render: {value}}}}}")

    @pytest.mark.parametrize("mode", ['"docs"', '""', "true", "[file]", "{}"])
    def test_execution_directory_requires_a_quarto_mode(self, tmp_path: Path, mode: str) -> None:
        with pytest.raises(ConfigError, match=r"quarto\.project\.execute-dir must be"):
            write_config(tmp_path, f"quarto: {{project: {{execute-dir: {mode}}}}}")

    def test_nav_icons_default_is_empty_dict(self, tmp_project: Path):
        assert Config(tmp_project)["nav_icons"] == {}
        # Property still resolves empty -> None for consumers
        assert Config(tmp_project).nav_icons is None


class TestShorthandNormalization:
    def test_page_status_true(self, tmp_path: Path):
        cfg = write_config(tmp_path, "page_status: true\n")
        assert cfg["page_status.enabled"] is True
        assert cfg.page_status_show_in_sidebar is True  # sub-defaults survive

    def test_tags_false(self, tmp_path: Path):
        cfg = write_config(tmp_path, "tags: false\n")
        assert cfg["tags.enabled"] is False
        assert cfg["tags.hierarchical"] is True

    def test_social_cards_false(self, tmp_path: Path):
        cfg = write_config(tmp_path, "social_cards: false\n")
        assert cfg["social_cards.enabled"] is False
        assert cfg.social_cards_enabled is False

    def test_mcp_false(self, tmp_path: Path):
        cfg = write_config(tmp_path, "mcp: false\n")
        assert cfg.mcp_enabled is False
        assert cfg.mcp_categories == {}  # sub-defaults survive

    def test_mcp_null(self, tmp_path: Path):
        cfg = write_config(tmp_path, "mcp:\n")
        assert cfg.mcp_enabled is False
        assert cfg.mcp_module is None


class TestNonMappingConfig:
    """A syntactically valid great-docs.yml that isn't a mapping falls back to defaults."""

    def test_list_document(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
        cfg = write_config(tmp_path, "- one\n- two\n")
        assert cfg.parser == DEFAULT_CONFIG["parser"]
        assert cfg.hero_enabled is False
        assert "must be a mapping" in capsys.readouterr().out

    def test_scalar_document(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
        cfg = write_config(tmp_path, "just a string\n")
        assert cfg.parser == DEFAULT_CONFIG["parser"]
        assert "must be a mapping" in capsys.readouterr().out


class TestParser:
    @pytest.mark.parametrize("parser", ["numpy", "google", "sphinx"])
    def test_supported_parser_loads(self, tmp_path: Path, parser: str):
        assert write_config(tmp_path, f"parser: {parser}\n").parser == parser

    def test_empty_parser_is_rejected(self, tmp_path: Path):
        with pytest.raises(ConfigError, match="None.*numpy, google, sphinx"):
            write_config(tmp_path, "parser:\n")

    def test_unknown_parser_is_rejected(self, tmp_path: Path):
        with pytest.raises(ConfigError, match="'auto'.*numpy, google, sphinx"):
            write_config(tmp_path, "parser: auto\n")


class TestChangelogShorthand:
    def test_false_disables(self, tmp_path: Path):
        cfg = write_config(tmp_path, "changelog: false\n")
        assert cfg.changelog_enabled is False
        assert cfg.changelog_max_releases == DEFAULT_CONFIG["changelog"]["max_releases"]

    def test_true_enables_with_default_max_releases(self, tmp_path: Path):
        cfg = write_config(tmp_path, "changelog: true\n")
        assert cfg.changelog_enabled is True
        assert cfg.changelog_max_releases == DEFAULT_CONFIG["changelog"]["max_releases"]

    def test_null_keeps_defaults(self, tmp_path: Path):
        cfg = write_config(tmp_path, "changelog:\n")
        assert cfg.changelog_enabled is DEFAULT_CONFIG["changelog"]["enabled"]
        assert cfg.changelog_max_releases == DEFAULT_CONFIG["changelog"]["max_releases"]

    @pytest.mark.parametrize("value", ["CHANGELOG.md", "5"])
    def test_other_scalar_is_rejected(self, tmp_path: Path, value: str):
        with pytest.raises(ConfigError, match="great-docs.yml.*changelog.*true or false"):
            write_config(tmp_path, f"changelog: {value}\n")


class TestPackageInfoPage:
    def test_default_shows_release_dates(self, tmp_path: Path):
        cfg = Config(tmp_path)
        assert cfg.package_info_page is True
        assert cfg.package_info_page_release_dates is True

    @pytest.mark.parametrize("value", [True, False])
    def test_bool_switches_the_page_and_keeps_release_dates(self, tmp_path: Path, value: bool):
        cfg = write_config(tmp_path, f"package_info_page: {str(value).lower()}\n")
        assert cfg.package_info_page is value
        assert cfg.package_info_page_release_dates is True

    def test_mapping_without_enabled_keeps_the_page(self, tmp_path: Path):
        cfg = write_config(tmp_path, "package_info_page:\n  release_dates: false\n")
        assert cfg.package_info_page is True
        assert cfg.package_info_page_release_dates is False

    def test_mapping_can_disable_the_page(self, tmp_path: Path):
        cfg = write_config(tmp_path, "package_info_page:\n  enabled: false\n")
        assert cfg.package_info_page is False

    def test_null_disables_the_page(self, tmp_path: Path):
        assert write_config(tmp_path, "package_info_page:\n").package_info_page is False

    @pytest.mark.parametrize("value", ["yes please", "5", "[]"])
    def test_other_value_is_rejected(self, tmp_path: Path, value: str):
        with pytest.raises(ConfigError, match="great-docs.yml.*package_info_page.*true or false"):
            write_config(tmp_path, f"package_info_page: {value}\n")


class TestSeoShorthandNormalization:
    def test_sitemap_true_expands(self, tmp_path: Path):
        cfg = write_config(tmp_path, "seo:\n  sitemap: true\n")
        assert cfg["seo.sitemap.enabled"] is True
        assert cfg.sitemap_enabled is True
        assert cfg.sitemap_changefreq["homepage"] == "weekly"  # full default dict, no KeyError
        assert cfg.sitemap_priority["homepage"] == 1.0

    def test_sitemap_false_expands(self, tmp_path: Path):
        cfg = write_config(tmp_path, "seo:\n  sitemap: false\n")
        assert cfg["seo.sitemap.enabled"] is False
        assert cfg.sitemap_enabled is False

    def test_robots_true_expands(self, tmp_path: Path):
        cfg = write_config(tmp_path, "seo:\n  robots: true\n")
        assert cfg["seo.robots.enabled"] is True
        assert cfg.robots_disallow == []  # sub-defaults survive

    def test_top_level_seo_false_expands(self, tmp_path: Path):
        cfg = write_config(tmp_path, "seo: false\n")
        assert cfg.seo_enabled is False

    def test_top_level_seo_true_expands(self, tmp_path: Path):
        cfg = write_config(tmp_path, "seo: true\n")
        assert cfg.seo_enabled is True
        assert cfg.sitemap_enabled is True  # sub-defaults survive

    def test_top_level_seo_null_keeps_defaults(self, tmp_path: Path):
        # `seo:` with nothing under it (an empty or commented-out block) parses
        # as None; SEO stays on, as it did before strict subscript reads.
        cfg = write_config(tmp_path, "seo:\n")
        assert cfg.seo_enabled is True
        assert cfg.sitemap_enabled is True
        assert cfg.sitemap_changefreq["homepage"] == "weekly"

    def test_nested_seo_null_keeps_defaults(self, tmp_path: Path):
        cfg = write_config(tmp_path, "seo:\n  sitemap:\n")
        assert cfg.seo_enabled is True
        assert cfg.sitemap_enabled is True
        assert cfg.sitemap_changefreq["homepage"] == "weekly"
        assert cfg.sitemap_priority["homepage"] == 1.0


class TestNullMeansUnspecified:
    """A bare `key:` leaves a dict-valued option at its defaults.

    An empty or fully commented-out block parses as None, which must not
    clobber the default subtree and strand the strict `key.sub` reads. The
    `_NULL_DISABLES` options are the deliberate exception.
    """

    _KEYS = sorted(
        k
        for k, v in DEFAULT_CONFIG.items()
        if isinstance(v, dict) and k not in Config._NULL_DISABLES
    )
    _SUB_KEYS = sorted(
        (k, sub) for k in _KEYS for sub, v in DEFAULT_CONFIG[k].items() if isinstance(v, dict)
    )

    @pytest.mark.parametrize("key", _KEYS)
    def test_null_reads_as_absent(self, tmp_path: Path, key: str):
        cfg = write_config(tmp_path, f"{key}:\n")
        assert cfg[key] == DEFAULT_CONFIG[key]

    @pytest.mark.parametrize(("key", "sub"), _SUB_KEYS)
    def test_null_sub_key_reads_as_absent(self, tmp_path: Path, key: str, sub: str):
        cfg = write_config(tmp_path, f"{key}:\n  {sub}:\n")
        assert cfg[f"{key}.{sub}"] == DEFAULT_CONFIG[key][sub]

    def test_null_disables_are_still_off(self, tmp_path: Path):
        # The backward-compatible exceptions: on by default, off when nulled.
        cfg = write_config(tmp_path, "social_cards:\nmarkdown_pages:\nmcp:\nfreeze:\n")
        assert cfg.social_cards_enabled is False
        assert cfg.markdown_pages is False
        assert cfg.mcp_enabled is False
        assert cfg.freeze is None


class TestPypiResolution:
    """`pypi` is a tri-state: `null` picks a link by project type, any other value is obeyed.

    The default carries no project-type knowledge of its own — an explicit value
    means the same thing whether or not it happens to equal the default.
    """

    def test_default_is_the_auto_sentinel(self):
        assert DEFAULT_CONFIG["pypi"] is None

    def test_auto_links_for_python_project(self, tmp_project: Path):
        assert Config(tmp_project).pypi is True

    def test_auto_is_off_for_non_python_project(self, tmp_path: Path):
        cfg = write_config(tmp_path, "project_type: go\n")
        assert cfg.pypi is False

    def test_auto_links_for_mixed_project(self, tmp_path: Path):
        cfg = write_config(tmp_path, "project_type: [python, go]\n")
        assert cfg.pypi is True

    @pytest.mark.parametrize("project_type", ["python", "go"])
    def test_explicit_true_is_obeyed(self, tmp_path: Path, project_type: str):
        cfg = write_config(tmp_path, f"project_type: {project_type}\npypi: true\n")
        assert cfg.pypi is True

    @pytest.mark.parametrize("project_type", ["python", "go"])
    def test_explicit_false_is_obeyed(self, tmp_path: Path, project_type: str):
        cfg = write_config(tmp_path, f"project_type: {project_type}\npypi: false\n")
        assert cfg.pypi is False

    @pytest.mark.parametrize("project_type", ["python", "go"])
    def test_explicit_url_is_obeyed(self, tmp_path: Path, project_type: str):
        cfg = write_config(
            tmp_path,
            f'project_type: {project_type}\npypi: "https://packages.example.com/simple/pkg"\n',
        )
        assert cfg.pypi == "https://packages.example.com/simple/pkg"

    def test_explicit_null_is_auto(self, tmp_path: Path):
        """An explicit `null` means auto, never a `None` leaking to the caller."""
        cfg = write_config(tmp_path, "project_type: go\npypi:\n")
        assert cfg.pypi is False


class TestSingleSourceInvariant:
    """Guards the single-source-of-truth contract in `great_docs/config.py`.

    With no user `great-docs.yml`, `DEFAULT_CONFIG` is the entire merged
    config. Every direct passthrough property must return exactly that value,
    and every property (direct or derived) must resolve without `KeyError` —
    a `KeyError` here means a property reads a key `great-docs.default.yml`
    doesn't declare, i.e. a Python-side default snuck back in.
    """

    def test_every_scalar_property_matches_yaml_default(self, tmp_project: Path):
        cfg = Config(tmp_project)
        # Properties that are a direct top-level passthrough must equal the YAML value.
        direct = [
            "parser",
            "dynamic",
            "jupyter",
            "repo_style",
            "homepage",
            "attribution",
            "back_to_top",
            "keyboard_nav",
            "dark_mode_toggle",
            "show_dates",
            "show_author",
            "show_security",
        ]
        for name in direct:
            assert getattr(cfg, name) == DEFAULT_CONFIG[name], name

    def test_no_property_reads_an_undeclared_key(self, tmp_project: Path):
        """Every property resolves without KeyError against the packaged defaults."""
        cfg = Config(tmp_project)
        for name in dir(Config):
            attr = getattr(Config, name, None)
            if isinstance(attr, property):
                getattr(cfg, name)  # must not raise KeyError

    def test_every_literal_lookup_path_is_declared(self):
        """Every `self["dot.path"]` in config.py resolves in `DEFAULT_CONFIG`.

        Complements the property sweep above, which only exercises paths that
        the default config actually reaches: a lookup behind a disabled branch
        (or in a method rather than a property) is invisible to it but is still
        a strict read that must be declared in the packaged YAML.
        """
        import ast

        source = Path(config_module.__file__).read_text(encoding="utf-8")
        paths: set[str] = set()
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Subscript):
                continue
            target, key = node.value, node.slice
            is_self = isinstance(target, ast.Name) and target.id == "self"
            if is_self and isinstance(key, ast.Constant) and isinstance(key.value, str):
                paths.add(key.value)

        assert paths, "found no literal lookups — the AST scan is broken"

        undeclared = []
        for path in sorted(paths):
            value = DEFAULT_CONFIG
            for part in path.split("."):
                if isinstance(value, dict) and part in value:
                    value = value[part]
                else:
                    undeclared.append(path)
                    break
        assert not undeclared, (
            f"config.py reads keys that great-docs.default.yml does not declare: {undeclared}"
        )


@pytest.mark.filterwarnings("ignore:.*`site` is deprecated:FutureWarning")
class TestDeprecatedSite:
    """`site`, the deprecated spelling of `quarto.format.html`"""

    def test_site_lang_wins_over_site_language(self, tmp_path: Path):
        cfg = write_config(tmp_path, "site:\n  lang: de\n  language: fr\n")
        assert cfg.lang == "de"

    def test_quarto_lang_wins_over_site_language(self, tmp_path: Path):
        cfg = write_config(
            tmp_path, "site:\n  language: fr\nquarto:\n  format:\n    html:\n      lang: de\n"
        )
        assert cfg.lang == "de"

    def test_user_config_keeps_what_the_user_wrote(self, tmp_path: Path):
        # Lint reports the deprecated spelling, so it must survive the load.
        cfg = write_config(tmp_path, "site:\n  language: fr\n")
        assert cfg._user_config == {"site": {"language": "fr"}}

    def test_legacy_site_keys_lift_to_top_level(self, tmp_path: Path):
        cfg = write_config(tmp_path, "site:\n  show_dates: true\n")
        assert cfg.show_dates is True
        assert "show_dates" not in cfg.quarto_html

    def test_explicit_top_level_wins_over_legacy_site(self, tmp_path: Path):
        cfg = write_config(tmp_path, "site:\n  show_dates: false\nshow_dates: true\n")
        assert cfg.show_dates is True

    def test_site_css_is_read(self, tmp_path: Path):
        cfg = write_config(tmp_path, "site:\n  css: custom.css\n")
        assert cfg.css == ["custom.css"]

    def test_site_language_reaches_format_html_as_lang(self, tmp_path: Path):
        cfg = _quarto_config_for(tmp_path, "site:\n  language: fr\n")
        assert cfg["format"]["html"]["lang"] == "fr"
        assert "language" not in cfg["format"]["html"]

    def test_legacy_site_key_does_not_leak_into_format_html(self, tmp_path: Path):
        cfg = _quarto_config_for(tmp_path, "site:\n  show_dates: true\n")
        assert "show_dates" not in cfg["format"]["html"]

    @pytest.mark.parametrize("yaml", ["site: plain_string\n", "site:\n  - item1\n"])
    def test_site_must_be_a_mapping(self, tmp_path: Path, yaml: str):
        with pytest.raises(ConfigError, match="site: .* must be a mapping"):
            write_config(tmp_path, yaml)


# cli_sections returns [] when value is not a list


class TestCliSections:
    def test_cli_sections_not_list_returns_empty(self, tmp_path):
        """When cli.sections is a non-list value, returns empty list."""
        cfg = write_config(tmp_path, "cli:\n  sections: false\n")
        assert cfg.cli_sections == []

    def test_cli_sections_string_returns_empty(self, tmp_path):
        """When cli.sections is a string, returns empty list."""
        cfg = write_config(tmp_path, "cli:\n  sections: auto\n")
        assert cfg.cli_sections == []


# marimo_version returns explicit string version from config


class TestMarimoVersion:
    def test_explicit_version_from_config(self, tmp_path):
        """When marimo.version is set, returns that string."""
        cfg = write_config(tmp_path, "marimo:\n  version: 0.9.1\n")
        assert cfg.marimo_version == "0.9.1"


# custom_pages skips dict entry with invalid dir


class TestCustomPages:
    def test_dict_entry_with_empty_dir_skipped(self, tmp_path):
        """Dict entry whose dir is empty string is skipped."""
        cfg = write_config(tmp_path, 'custom_pages:\n  - dir: ""\n    output: out\n')
        assert cfg.custom_pages == []

    def test_dict_entry_with_non_string_dir_skipped(self, tmp_path):
        """Dict entry with numeric dir is skipped."""
        cfg = write_config(tmp_path, "custom_pages:\n  - dir: 42\n    output: out\n")
        assert cfg.custom_pages == []

    def test_dict_entry_missing_dir_skipped(self, tmp_path):
        """Dict entry without a dir key is skipped."""
        cfg = write_config(tmp_path, "custom_pages:\n  - output: out\n")
        assert cfg.custom_pages == []


# version_selector_enabled when versions exist


class TestVersionSelectorEnabled:
    def test_enabled_when_versions_configured(self, tmp_path):
        """Returns the config value when versions are defined."""
        cfg = write_config(
            tmp_path,
            "versions:\n  - tag: v1.0\n    label: '1.0'\nversion_selector:\n  enabled: true\n",
        )
        assert cfg.version_selector_enabled is True


# freeze_mode returns None for unknown string


class TestFreezeMode:
    def test_unknown_string_returns_none(self, tmp_path):
        """An unrecognized string freeze mode returns None."""
        cfg = write_config(tmp_path, "freeze:\n  mode: invalid_mode\n")
        assert cfg.freeze is None

    def test_string_true_returns_bool_true(self, tmp_path):
        """String 'true' (case-insensitive) returns boolean True."""
        cfg = write_config(tmp_path, "freeze:\n  mode: 'True'\n")
        assert cfg.freeze is True


# bibliography returns [] for non-str non-list value


class TestBibliography:
    def test_non_str_non_list_returns_empty(self, tmp_path):
        """When bibliography is not a string or list, returns []."""
        cfg = write_config(tmp_path, "bibliography: false\n")
        assert cfg.bibliography == []

    def test_string_returns_single_item_list(self, tmp_path):
        """When bibliography is a string, wraps it in a list."""
        cfg = write_config(tmp_path, "bibliography: refs.bib\n")
        assert cfg.bibliography == ["refs.bib"]


# css_files string and list branches


class TestCssFiles:
    def test_single_string_returns_list(self, tmp_path):
        """A single CSS string is wrapped in a list."""
        cfg = write_config(tmp_path, "quarto:\n  format:\n    html:\n      css: styles.css\n")
        assert cfg.css == ["styles.css"]

    def test_list_filters_non_strings(self, tmp_path):
        """A list of CSS files filters out non-string entries."""
        cfg = write_config(
            tmp_path,
            "quarto:\n  format:\n    html:\n      css:\n        - custom.css\n        - 42\n        - theme.css\n",
        )
        assert cfg.css == ["custom.css", "theme.css"]


# nav_icons returns None for non-dict truthy value


class TestNavIcons:
    def test_non_dict_truthy_returns_none(self, tmp_path):
        """When nav_icons is a truthy non-dict (e.g., string), returns None."""
        cfg = write_config(tmp_path, "nav_icons: enabled\n")
        assert cfg.nav_icons is None

    def test_dict_with_valid_scopes(self, tmp_path):
        """Dict with navbar/sidebar scopes returns properly normalized."""
        cfg = write_config(
            tmp_path,
            "nav_icons:\n  navbar:\n    Reference: book-open\n  sidebar:\n    Guide: map\n",
        )
        result = cfg.nav_icons
        assert result == {
            "navbar": {"Reference": "book-open"},
            "sidebar": {"Guide": "map"},
        }

    def test_dict_empty_scopes_returns_none(self, tmp_path):
        """Dict with no valid scopes returns None."""
        cfg = write_config(tmp_path, "nav_icons:\n  footer:\n    About: info\n")
        assert cfg.nav_icons is None


# accent_color branches


class TestAccentColor:
    def test_string_returns_both_light_dark(self, tmp_path):
        """A single color string is used for both light and dark."""
        cfg = write_config(tmp_path, "accent_color: '#ff6600'\n")
        assert cfg.accent_color == {"light": "#ff6600", "dark": "#ff6600"}

    def test_dict_with_light_and_dark(self, tmp_path):
        """Dict with light and dark keys."""
        cfg = write_config(tmp_path, "accent_color:\n  light: '#333'\n  dark: '#eee'\n")
        assert cfg.accent_color == {"light": "#333", "dark": "#eee"}

    def test_dict_empty_values_returns_none(self, tmp_path):
        """Dict where all values are falsy returns None."""
        cfg = write_config(tmp_path, "accent_color:\n  light: ''\n  dark: ''\n")
        assert cfg.accent_color is None

    def test_non_str_non_dict_returns_none(self, tmp_path):
        """A non-str, non-dict truthy value returns None."""
        cfg = write_config(tmp_path, "accent_color:\n  - red\n  - blue\n")
        assert cfg.accent_color is None


# navbar_order KeyError case


class TestNavbarOrder:
    def test_key_missing_raises_keyerror_returns_none(self, tmp_path):
        """When navbar_order key is absent from config entirely, returns None."""
        cfg = Config(tmp_path)
        # Remove the key from the internal config to trigger KeyError in __getitem__
        del cfg._config["navbar_order"]
        assert cfg.navbar_order is None

    def test_valid_list_returns_list(self, tmp_path):
        """When navbar_order is a list of strings, returns it."""
        cfg = write_config(tmp_path, "navbar_order:\n  - Reference\n  - Guide\n  - Changelog\n")
        assert cfg.navbar_order == ["Reference", "Guide", "Changelog"]


# ref_section_order


class TestRefSectionOrder:
    def test_default_none(self, tmp_path):
        assert Config(tmp_path).ref_section_order is None

    def test_valid_list(self, tmp_path):
        cfg = write_config(tmp_path, "ref_section_order:\n  - cli\n  - python\n  - mcp\n")
        assert cfg.ref_section_order == ["cli", "api", "mcp"]

    def test_api_alias_of_python(self, tmp_path):
        cfg = write_config(tmp_path, "ref_section_order:\n  - cli\n  - api\n  - mcp\n")
        assert cfg.ref_section_order == ["cli", "api", "mcp"]

    def test_duplicates_dropped(self, tmp_path):
        cfg = write_config(tmp_path, "ref_section_order:\n  - python\n  - cli\n  - api\n")
        assert cfg.ref_section_order == ["api", "cli"]

    def test_filters_invalid_values(self, tmp_path):
        cfg = write_config(tmp_path, "ref_section_order:\n  - cli\n  - bogus\n  - python\n")
        assert cfg.ref_section_order == ["cli", "api"]

    def test_all_invalid_returns_none(self, tmp_path):
        cfg = write_config(tmp_path, "ref_section_order:\n  - bogus\n  - nope\n")
        assert cfg.ref_section_order is None

    def test_non_list_returns_none(self, tmp_path):
        cfg = write_config(tmp_path, "ref_section_order: cli\n")
        assert cfg.ref_section_order is None

    def test_key_missing_returns_none(self, tmp_path):
        cfg = Config(tmp_path)
        del cfg._config["ref_section_order"]
        assert cfg.ref_section_order is None


# scale_to_fit branches


class TestScaleToFit:
    def test_list_filters_empty_strings(self, tmp_path):
        """List of selectors filters out empty/whitespace-only strings."""
        cfg = write_config(
            tmp_path, "scale_to_fit:\n  - '.wide-table'\n  - ''\n  - '.code-block'\n"
        )
        assert cfg.scale_to_fit == [".wide-table", ".code-block"]

    def test_single_string_returns_list(self, tmp_path):
        """A single string selector is wrapped in a list."""
        cfg = write_config(tmp_path, "scale_to_fit: '.data-frame'\n")
        assert cfg.scale_to_fit == [".data-frame"]

    def test_non_list_non_str_returns_none(self, tmp_path):
        """A numeric value (not list/str/None/False) returns None."""
        cfg = write_config(tmp_path, "scale_to_fit: 42\n")
        assert cfg.scale_to_fit is None


# scale_to_fit_min_scale branches


class TestScaleToFitMinScale:
    def test_keyword_mobile(self, tmp_path):
        """Recognized keyword 'mobile' is returned lowercased."""
        cfg = write_config(tmp_path, "scale_to_fit_min_scale: Mobile\n")
        assert cfg.scale_to_fit_min_scale == "mobile"

    def test_keyword_tablet(self, tmp_path):
        """Recognized keyword 'tablet'."""
        cfg = write_config(tmp_path, "scale_to_fit_min_scale: tablet\n")
        assert cfg.scale_to_fit_min_scale == "tablet"

    def test_unknown_string_returns_none(self, tmp_path):
        """Unrecognized string keyword returns None."""
        cfg = write_config(tmp_path, "scale_to_fit_min_scale: xlarge\n")
        assert cfg.scale_to_fit_min_scale is None

    def test_valid_float(self, tmp_path):
        """Float between 0 and 1 is returned as float."""
        cfg = write_config(tmp_path, "scale_to_fit_min_scale: 0.5\n")
        assert cfg.scale_to_fit_min_scale == 0.5

    def test_float_out_of_range_returns_none(self, tmp_path):
        """Float >= 1 returns None."""
        cfg = write_config(tmp_path, "scale_to_fit_min_scale: 1.5\n")
        assert cfg.scale_to_fit_min_scale is None

    def test_float_zero_returns_none(self, tmp_path):
        """Float == 0 returns None (not in (0,1) range)."""
        cfg = write_config(tmp_path, "scale_to_fit_min_scale: 0\n")
        assert cfg.scale_to_fit_min_scale is None

    def test_invalid_type_returns_none(self, tmp_path):
        """A list value returns None (cannot convert to float)."""
        cfg = write_config(tmp_path, "scale_to_fit_min_scale:\n  - 0.5\n")
        assert cfg.scale_to_fit_min_scale is None


def test_user_settings_are_the_file_unmerged(tmp_path: Path):
    """Check that file settings retain legacy keys and omit defaults"""
    cfg = write_config(tmp_path, "github_style: badge\n")
    assert cfg.user_settings == {"github_style": "badge"}
    assert cfg["repo_style"] == "badge"


def test_user_settings_empty_without_file(tmp_path: Path):
    """Check that a missing file yields empty user settings"""
    assert Config(tmp_path).user_settings == {}


def test_user_settings_copy_is_independent(tmp_path: Path):
    """Check that changing nested or top-level settings leaves the loaded settings unchanged"""
    cfg = write_config(tmp_path, "quarto:\n  format:\n    html:\n      lang: fr\n")
    cfg.user_settings["quarto"]["format"]["html"]["lang"] = "de"
    cfg.user_settings["extra"] = True
    assert cfg.user_settings == {"quarto": {"format": {"html": {"lang": "fr"}}}}


@pytest.mark.parametrize(
    "settings",
    [
        "repo: 42\n",
        "repo_provider: other\n",
        "repo_provider: false\n",
        "repo_base_url: 42\n",
        "repo: https://github.com/owner\n",
        "repo: not-a-url\n",
        "repo: https://github.com/o/r\nrepo_provider: gitlab\n",
        "repo_provider: gitlab\nrepo_base_url: https://github.com\n",
        "repo_base_url: https://code.example.org/gitlab\n",
        "repo: https://code.example.org/a/b\nrepo_provider: gitlab\nrepo_base_url: https://other.example.org\n",
    ],
)
def test_repository_configuration_rejects_invalid_settings(
    tmp_project: Path, settings: str
) -> None:
    with pytest.raises(ConfigError):
        write_config(tmp_project, settings)


def test_unknown_repository_hosts_remain_usable(tmp_project: Path) -> None:
    config = write_config(tmp_project, "repo: https://forge.example.org/group/project\n")
    assert config.repo == "https://forge.example.org/group/project"
    assert config.repo_provider is None
    assert config.repo_base_url is None


@pytest.mark.parametrize("url", ["https://forge.example.org/project", "https://forge.example.org"])
def test_unknown_repository_layout_is_not_interpreted_as_gitlab(
    tmp_project: Path, url: str
) -> None:
    config = write_config(tmp_project, f"repo: {url}\n")
    assert config.repo == url


@pytest.mark.filterwarnings("ignore:.*`site` is deprecated:FutureWarning")
class TestQuartoFormatHtml:
    def test_reaches_format_html(self, tmp_path: Path):
        cfg = _quarto_config_for(
            tmp_path, "quarto:\n  format:\n    html:\n      grid: {sidebar-width: 250px}\n"
        )
        html = cfg["format"]["html"]
        assert html["grid"] == {"sidebar-width": "250px"}
        assert html["theme"][0] == "flatly"

    def test_site_and_quarto_spellings_build_the_same_project(self, tmp_path: Path):
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        site = _quarto_config_for(tmp_path / "a", "site:\n  theme: cosmo\n  toc-depth: 3\n")
        quarto = _quarto_config_for(
            tmp_path / "b",
            "quarto:\n  format:\n    html:\n      theme: cosmo\n      toc-depth: 3\n",
        )
        assert site == quarto

    def test_site_and_quarto_merge_with_quarto_winning(self, tmp_path: Path):
        cfg = write_config(
            tmp_path,
            "site:\n  toc-depth: 4\n  grid: {sidebar-width: 1px, body-width: 2px}\n"
            "quarto:\n  format:\n    html:\n      toc-depth: 3\n      grid: {sidebar-width: 9px}\n",
        )
        html = cfg.quarto_html
        assert html["toc-depth"] == 3
        assert html["grid"] == {"sidebar-width": "9px", "body-width": "2px"}

    def test_site_language_becomes_quarto_lang(self, tmp_path: Path):
        cfg = write_config(tmp_path, "site:\n  language: fr\n")
        assert cfg.lang == "fr"
        assert cfg.quarto_html["lang"] == "fr"

    def test_defaults_survive_when_only_website_is_set(self, tmp_path: Path):
        cfg = write_config(tmp_path, "quarto:\n  website: {}\n")
        assert cfg.quarto_html["theme"] == "flatly"
        assert cfg.lang == "en"

    @pytest.mark.parametrize(
        "yaml",
        [
            "quarto:\n  format:\n    pdf: {}\n",
            "quarto:\n  project: {output-dir: elsewhere}\n",
            "quarto:\n  format:\n    html: text\n",
        ],
    )
    def test_unsupported_paths_are_rejected(self, tmp_path: Path, yaml: str):
        with pytest.raises(ConfigError, match="quarto"):
            write_config(tmp_path, yaml)

    def test_site_emits_one_future_warning(self, tmp_path: Path):
        with pytest.warns(FutureWarning, match="quarto.format.html") as record:
            write_config(tmp_path, "site:\n  toc-depth: 3\n")
        assert len(record) == 1

    @pytest.mark.parametrize(
        "yaml", ["quarto:\n  format:\n    html:\n      toc-depth: 3\n", "site: {}\n", ""]
    )
    def test_no_warning_without_a_site_setting(self, tmp_path: Path, yaml: str):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("error")
            write_config(tmp_path, yaml)
