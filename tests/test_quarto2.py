"""
Build directory changes for Quarto 2 (experimental)
"""

import importlib.util
import json
import shutil
import subprocess
import textwrap
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from great_docs._apiref._format import (
    code_html,
    docstring_markdown,
    escape_code_text,
    escape_placeholders,
    escape_prose,
    fence_indented_code,
    format_value,
    markdown_escape,
    pretty_code,
)
from great_docs._cliref import render as cli_render
from great_docs._website import metadata_partial, quarto2, quarto_yml
from tests.support import mock_config

ASSETS = Path(__file__).parents[1] / "great_docs" / "assets"


def _site_config() -> dict[str, Any]:
    return {
        "project": {"type": "website", "post-render": "scripts/share-sidebars.py"},
        "website": {
            "title": "Demo",
            "open-graph": {"image": "card.png"},
            "twitter-card": {"image": "card.png", "card-style": "summary", "site": "@demo"},
        },
        "format": {"html": {"theme": "flatly", "shift-heading-level-by": -1}},
        "filters": ["output-title", "interlinks"],
    }


class TestAdaptConfig:
    def test_moves_unsupported_settings_to_the_filter(self):
        adapted = quarto2.adapt_config(_site_config())

        assert adapted["quarto-required"] == "^2"
        assert adapted["filters"] == ["gd-quarto2", "output-title", "interlinks"]
        assert adapted["gd-quarto2"] == {
            "site-title": "Demo",
            "social-cards": True,
            "shift-heading-level-by": -1,
        }
        assert adapted["website"] == {**_site_config()["website"], "search": {"search-json": True}}
        assert adapted["format"]["html"] == {
            "theme": ["flatly", "quarto2.scss"],
            "syntax-highlighting": "arrow",
            "fig-format": "retina",
        }
        assert adapted["project"]["post-render"] == [
            "scripts/share-sidebars.py",
            "scripts/quarto2-post-render.py",
        ]

    def test_asks_for_og_type_only_with_cards(self):
        no_cards = quarto2.adapt_config({"website": {"title": "Demo", "open-graph": False}})
        assert "social-cards" not in no_cards["gd-quarto2"]
        twitter = quarto2.adapt_config({"website": {"twitter-card": True}})
        assert twitter["gd-quarto2"]["social-cards"] is True

    def test_leaves_the_configuration_unchanged(self):
        quarto_config = _site_config()
        _ = quarto2.adapt_config(quarto_config)
        assert quarto_config == _site_config()

    def test_applying_it_again_changes_nothing(self):
        adapted = quarto2.adapt_config(_site_config())
        assert quarto2.adapt_config(adapted) == adapted

    def test_keeps_disabled_search_and_search_options(self):
        disabled = quarto2.adapt_config({"website": {"search": False}})
        assert disabled["website"]["search"] is False
        options = quarto2.adapt_config({"website": {"search": {"location": "navbar"}}})
        assert options["website"]["search"] == {"location": "navbar", "search-json": True}

    def test_pairs_the_light_and_dark_navbar_logos(self):
        navbar = {"logo": "logo.svg", "logo-dark": "logo-dark.svg", "logo-alt": "Demo"}
        adapted = quarto2.adapt_config({"website": {"navbar": navbar}})
        assert adapted["website"]["navbar"] == {
            "logo": {"light": "logo.svg", "dark": "logo-dark.svg"},
            "logo-alt": "Demo",
        }
        assert quarto2.adapt_config(adapted) == adapted
        single = quarto2.adapt_config({"website": {"navbar": {"logo": "logo.svg"}}})
        assert single["website"]["navbar"] == {"logo": "logo.svg"}

    def test_adds_the_stylesheet_before_great_docs_styles_in_each_theme(self):
        themes = ["flatly", "great-docs.scss", "custom.scss"]
        adapted = quarto2.adapt_config({"format": {"html": {"theme": themes}}})
        assert adapted["format"]["html"]["theme"] == [
            "flatly",
            "quarto2.scss",
            "great-docs.scss",
            "custom.scss",
        ]
        assert quarto2.adapt_config(adapted) == adapted
        modes = {"light": ["flatly", "great-docs.scss"], "dark": "darkly"}
        adapted = quarto2.adapt_config({"format": {"html": {"theme": modes}}})
        assert adapted["format"]["html"]["theme"] == {
            "light": ["flatly", "quarto2.scss", "great-docs.scss"],
            "dark": ["darkly", "quarto2.scss"],
        }
        assert "theme" not in quarto2.adapt_config({"format": {"html": {}}})["format"]["html"]

    @pytest.mark.parametrize("key", ["syntax-highlighting", "highlight-style"])
    def test_keeps_a_highlight_style_the_site_names(self, key: str):
        adapted = quarto2.adapt_config({"format": {"html": {key: "github"}}})
        assert adapted["format"]["html"] == {key: "github", "fig-format": "retina"}

    def test_keeps_a_figure_format_the_site_names(self):
        html = quarto2.adapt_config({"format": {"html": {"fig-format": "svg"}}})
        assert html["format"]["html"]["fig-format"] == "svg"
        execute = quarto2.adapt_config({"execute": {"fig-format": "svg"}, "format": {"html": {}}})
        assert "fig-format" not in execute["format"]["html"]

    def test_runs_the_format_filters_after_the_top_level_ones(self):
        quarto_config = {"filters": ["a"], "format": {"html": {"filters": "gd-site-title"}}}
        adapted = quarto2.adapt_config(quarto_config)
        assert adapted["filters"] == ["gd-quarto2", "a", "gd-site-title"]
        assert "filters" not in adapted["format"]["html"]
        assert quarto2.adapt_config(adapted) == adapted

    def test_post_render_script_runs_last(self):
        quarto_config = {"project": {"post-render": ["scripts/quarto2-post-render.py", "b.py"]}}
        adapted = quarto2.adapt_config(quarto_config)
        assert adapted["project"]["post-render"] == ["b.py", "scripts/quarto2-post-render.py"]

    def test_written_only_for_quarto_2(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        quarto_yml.write(tmp_path, _site_config())
        assert "gd-quarto2" not in quarto_yml.read(tmp_path)

        monkeypatch.setenv("GREAT_DOCS_QUARTO", "q2")
        quarto_yml.write(tmp_path, _site_config())
        assert quarto_yml.read(tmp_path)["filters"][0] == "gd-quarto2"


class TestPreparePages:
    def test_copies_the_script_and_leaves_front_matter_alone(self, tmp_path: Path):
        page = tmp_path / "a.qmd"
        page.write_text(
            "---\ntitle: A\nsidebar: api\nnavbar: true\n---\n\nText\n", encoding="utf-8"
        )

        quarto2.prepare_pages(tmp_path)

        assert page.read_text(encoding="utf-8") == (
            "---\ntitle: A\nsidebar: api\nnavbar: true\n---\n\nText\n"
        )
        assert (tmp_path / "scripts" / "quarto2-post-render.py").read_bytes() == (
            ASSETS / "quarto2-post-render.py"
        ).read_bytes()
        assert (tmp_path / "quarto2.scss").read_bytes() == (ASSETS / "quarto2.scss").read_bytes()

    def test_rewrites_definition_lists_in_the_body(self, tmp_path: Path):
        page = tmp_path / "a.qmd"
        page.write_text("---\ntitle: A\n---\n\nterm\n:   definition\n", encoding="utf-8")
        quarto2.prepare_pages(tmp_path)
        assert page.read_text(encoding="utf-8") == (
            "---\ntitle: A\n---\n\n::: {.definition-list}\n* term\n  - definition\n:::\n"
        )


def _dedent(s: str) -> str:
    return textwrap.dedent(s).lstrip("\n")


class TestDefinitionLists:
    def test_tight_items_share_one_list(self):
        markdown = _dedent(
            """
            ::: {.doc-definition-items}
            <code>a</code>
            :   Required.

            <code>b</code>
            :   &nbsp;

            :::
            """
        )
        assert quarto2.definition_lists(markdown) == _dedent(
            """
            ::: {.doc-definition-items}
            ::: {.definition-list}
            * <code>a</code>
              - Required.
            * <code>b</code>
              - &nbsp;
            :::

            :::
            """
        )

    def test_loose_items_empty_and_several_definitions(self):
        markdown = "a\n\n:   first\n\n:   second\n\nb\n\n:   \n\nAfter\n"
        assert quarto2.definition_lists(markdown) == (
            "::: {.definition-list}\n* a\n  - first\n  - second\n* b\n  -\n:::\n\nAfter\n"
        )

    def test_definition_with_several_blocks(self):
        markdown = _dedent(
            """
            term
            :   Text
                continued

                ```python
                code
                ```

            Paragraph
            """
        )
        assert quarto2.definition_lists(markdown) == _dedent(
            """
            ::: {.definition-list}
            * term
              - Text
                continued

                ```python
                code
                ```
            :::

            Paragraph
            """
        )

    def test_lazy_continuation_line(self):
        markdown = "term\n:   Text\nmore text\n"
        assert quarto2.definition_lists(markdown) == (
            "::: {.definition-list}\n* term\n  - Text\n    more text\n:::\n"
        )

    @pytest.mark.parametrize(
        "markdown",
        [
            "```\nterm\n:   in code\n```\n",
            "A paragraph\nterm\n:   needs a blank line before the term\n",
            ":::\n",
            "Plain text\n\nMore text\n",
        ],
    )
    def test_leaves_other_markdown_alone(self, markdown: str):
        assert quarto2.definition_lists(markdown) == markdown


def _post_render() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "quarto2_post_render", ASSETS / "quarto2-post-render.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestPostRender:
    def test_rewrites_root_relative_addresses_in_tags(self):
        html = (
            '<link href="/a.css"><script src="/b.js">if (x < "/y") {}</script>'
            '<a href="//cdn.example/c">c</a><img src="/d.png">'
            '<!-- <a href="/e"> --><style>a { background: url("/f.png"); }</style>'
        )
        assert _post_render().rewrite(html, "../") == (
            '<link href="../a.css"><script src="../b.js">if (x < "/y") {}</script>'
            '<a href="//cdn.example/c">c</a><img src="../d.png">'
            '<!-- <a href="/e"> --><style>a { background: url("/f.png"); }</style>'
        )

    def test_puts_the_homepage_sidebar_in_the_margin(self):
        html = (
            '<body class="gd-homepage fullcontent nav-fixed">'
            '<main class="content" id="quarto-document-content">'
            '<div class="column-margin gd-homepage-sidebar"><section><div>Links</div></section>'
            '<!-- </div> --><script>s = "</div>"</script><section>More</section></div>'
            '<div class="column-margin">Note</div></main></body>'
        )
        assert _post_render().place_homepage_sidebar(html) == (
            '<body class="gd-homepage nav-fixed">'
            '<main class="content page-columns page-full" id="quarto-document-content">'
            '<div class="no-row-height column-margin column-container">'
            '<div class="gd-homepage-sidebar"><section><div>Links</div></section>'
            '<!-- </div> --><script>s = "</div>"</script><section>More</section></div></div>'
            '<div class="column-margin">Note</div></main></body>'
        )

    def test_leaves_pages_without_the_homepage_sidebar_alone(self):
        html = (
            '<body class="fullcontent"><main class="content">'
            '<script>s = `<div class="column-margin gd-homepage-sidebar">`</script>'
            '<div class="column-margin">Note</div></main></body>'
        )
        assert _post_render().place_homepage_sidebar(html) == html

    def test_styles_a_pandas_table_as_quarto_1_does(self):
        html = (
            "<div>\n<style scoped>\n    .dataframe thead th { text-align: right; }\n</style>\n"
            '<table border="1" class="dataframe">\n'
            '<thead><tr style="text-align: right;"><th></th><th>x</th></tr></thead>\n'
            "<tbody><tr><th>0</th><td>1</td></tr></tbody>\n</table>\n</div>\n"
            '<table class="other"><tr style="color: red"><td>1</td></tr></table>'
        )
        assert _post_render().style_data_frames(html) == (
            "<div>\n\n"
            '<table class="dataframe table table-sm table-striped small">\n'
            "<thead><tr><th></th><th>x</th></tr></thead>\n"
            "<tbody><tr><th>0</th><td>1</td></tr></tbody>\n</table>\n</div>\n"
            '<table class="other"><tr style="color: red"><td>1</td></tr></table>'
        )

    def test_keeps_a_style_that_is_not_the_tables_sibling(self):
        html = '<style>p {}</style><p>Text</p><table border="1" class="dataframe"></table>'
        assert _post_render().style_data_frames(html) == (
            "<style>p {}</style><p>Text</p>"
            '<table class="dataframe table table-sm table-striped small"></table>'
        )

    def test_styles_an_r_table_and_leaves_scripts_alone(self):
        html = (
            '<script>s = `<table border="1" class="dataframe">`</script>'
            '<table class="data-frame" border="1"></table>'
        )
        assert _post_render().style_data_frames(html) == (
            '<script>s = `<table border="1" class="dataframe">`</script>'
            '<table class="data-frame table table-sm table-striped small" border="1"></table>'
        )

    def test_root_page_gets_a_dot_prefix(self):
        assert _post_render().rewrite("<a href='/x.html'>x</a>", "") == ("<a href='./x.html'>x</a>")

    def test_rewrites_the_pages_quarto_listed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        site = tmp_path / "_site"
        (site / "guide").mkdir(parents=True)
        (site / "index.html").write_text('<a href="/guide/a.html">', encoding="utf-8")
        (site / "guide" / "a.html").write_text('<script src="/x.js"></script>', encoding="utf-8")
        (site / "other.html").write_text('<a href="/x">', encoding="utf-8")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("QUARTO_PROJECT_OUTPUT_DIR", "_site")
        monkeypatch.setenv("QUARTO_PROJECT_OUTPUT_FILES", "_site/index.html\n_site/guide/a.html")
        monkeypatch.delenv("QUARTO_PROJECT_RENDER_ALL", raising=False)
        monkeypatch.delenv("QUARTO_USE_FILE_FOR_PROJECT_OUTPUT_FILES", raising=False)

        module = _post_render()
        module.build_dir = tmp_path
        module.main()

        assert (site / "index.html").read_text(encoding="utf-8") == '<a href="./guide/a.html">'
        assert (site / "guide" / "a.html").read_text(encoding="utf-8") == (
            '<script src="../x.js"></script>'
        )
        assert (site / "other.html").read_text(encoding="utf-8") == '<a href="/x">'


class TestMetadataPartial:
    def test_constant_lines(self):
        partial = (
            '<meta charset="utf-8" />\n'
            "<style>a{}</style>\n"
            "$if(robots)$\n"
            '<meta name="robots" content="$robots$" />\n'
            "$endif$\n"
            '<meta name="viewport" content="x" />\n'
            '<meta name="gd-i18n" content="a$$b">\n'
            "<title>$pagetitle$</title>\n"
        )
        assert metadata_partial.constant_lines(partial) == [
            "<style>a{}</style>",
            '<meta name="gd-i18n" content="a$b">',
        ]


def _lua(value: str) -> str:
    """Write a string as a Lua string literal"""
    return "[==[" + value + "]==]"


def _page_title(tmp_path: Path, front_matter: str, settings: dict[str, str]) -> str | None:
    """
    Run the gd-quarto2 filter over a page with Pandoc and return the `pagetitle` it sets

    Quarto 2 gives the filter its settings as Lua strings, so a wrapper sets them.
    """
    if not shutil.which("pandoc"):
        pytest.skip("pandoc not available")
    filter_path = ASSETS / "_extensions" / "gd-quarto2" / "gd-quarto2.lua"
    values = ", ".join(f"[ {_lua(key)} ] = {_lua(value)}" for key, value in settings.items())
    wrapper = tmp_path / "wrapper.lua"
    wrapper.write_text(
        f"dofile({json.dumps(str(filter_path))})\n"
        "local run = Pandoc\n"
        "function Pandoc(doc)\n"
        f"  doc.meta['gd-quarto2'] = {{ {values} }}\n"
        "  return run(doc)\n"
        "end\n",
        encoding="utf-8",
    )
    page = tmp_path / "page.md"
    page.write_text(f"---\n{front_matter}---\n\nText.\n", encoding="utf-8")
    result = subprocess.run(
        ["pandoc", str(page), f"--lua-filter={wrapper}", "-t", "json"],
        capture_output=True,
        text=True,
        check=True,
    )
    pagetitle = json.loads(result.stdout)["meta"].get("pagetitle")
    return None if pagetitle is None else pagetitle["c"]


class TestTitleTemplate:
    SETTINGS = {"site-title": "Demo", "title-template": "{page_title} · {site_name}"}

    def test_titles_a_page_with_the_template(self, tmp_path: Path):
        assert _page_title(tmp_path, "title: The `GT` class\n", self.SETTINGS) == (
            "The GT class · Demo"
        )

    def test_uses_a_pagetitle_the_page_sets(self, tmp_path: Path):
        front_matter = "title: A long title\npagetitle: Short\n"
        assert _page_title(tmp_path, front_matter, self.SETTINGS) == "Short · Demo"

    def test_keeps_keys_in_the_page_title(self, tmp_path: Path):
        front_matter = "title: 'Use {site_name} %1'\n"
        assert _page_title(tmp_path, front_matter, self.SETTINGS) == "Use {site_name} %1 · Demo"

    @pytest.mark.parametrize(
        ("front_matter", "expected"),
        [("title: Demo\n", None), ('title: ""\n', "Demo"), ("author: A\n", None)],
    )
    def test_leaves_the_site_and_untitled_pages_alone(
        self, tmp_path: Path, front_matter: str, expected: str | None
    ):
        assert _page_title(tmp_path, front_matter, self.SETTINGS) == expected

    def test_without_a_template_quarto_2_titles_the_page(self, tmp_path: Path):
        assert _page_title(tmp_path, "title: Themes\n", {"site-title": "Demo"}) is None

    def test_writes_a_site_title_with_markup_as_text(self, tmp_path: Path):
        settings = {**self.SETTINGS, "site-title": "**Posit** <b>SDK</b> &amp;  x"}
        front_matter = "title: Themes\ngd-seo-site-name: x\n"
        assert _page_title(tmp_path, front_matter, settings) == "Themes · Posit SDK & x"
        assert _page_title(tmp_path, 'title: ""\ngd-seo-site-name: x\n', settings) == (
            "Posit SDK & x"
        )


class TestEscapes:
    def test_quarto_1_escapes_a_leading_underscore_and_strings(self):
        assert markdown_escape("__init__") == r"\__init__"
        assert markdown_escape("Alias[*Ts]") == "Alias[*Ts]"
        assert code_html("[k]{.a}") == "<code>[k]{.a}</code>"
        assert escape_code_text("_DEFAULT * 2") == "_DEFAULT * 2"
        assert format_value("'$HOME'") == r"[&quot;\$HOME&quot;]{.st}"
        assert pretty_code('"{{"') == "[&quot;{{&quot;]{.st}"

    def test_quarto_2_escapes_every_underscore_and_doubled_braces(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("GREAT_DOCS_QUARTO", "q2")
        assert markdown_escape("__init__") == r"\_\_init\_\_"
        assert markdown_escape("a*b") == r"a\*b"
        assert markdown_escape("Alias[*Ts]") == r"Alias\[\*Ts\]"
        assert code_html("[k]{.a}") == "`<code>`{=html}[k]{.a}`</code>`{=html}"
        assert escape_code_text("_DEFAULT * 2") == r"\_DEFAULT \* 2"
        assert format_value("'$HOME'") == r"[&quot;\$HOME&quot;]{.st}"
        assert pretty_code('"{{"') == "[&quot;&#123;&#123;&quot;]{.st}"
        assert pretty_code("{'a': 'b'}") == "{[&apos;a&apos;]{.st}: [&apos;b&apos;]{.st}}"
        assert escape_code_text("list[str] | dict") == r"list\[str\] | dict"
        assert format_value("{'a': [1]}") == r"\{[&apos;a&apos;]{.st}: \[1\]\}"


class TestCliHelp:
    def _page(self) -> str:
        cli_info = {
            "name": "mycli",
            "short_help": "Build docs/_site.",
            "description": "Build docs/_site.",
            "options": [
                {
                    "name": "--shell",
                    "name_display": "--shell",
                    "required": True,
                    "envvar": "MY_SHELL",
                    "help": "Shell to spawn (default: $SHELL), as with 'my_shell'",
                }
            ],
            "arguments": [],
            "commands": [],
        }
        return cli_render.command_page(mock_config(lang="en"), cli_info, is_main=True)

    def test_quarto_1_writes_the_help_unchanged(self):
        page = self._page()
        assert "Build docs/_site." in page
        assert (
            ":   **Required.** Shell to spawn (default: $SHELL), as with `my_shell` "
            "Environment variable: `MY_SHELL`."
        ) in page

    def test_quarto_2_escapes_the_help_outside_code(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("GREAT_DOCS_QUARTO", "q2")
        page = self._page()
        assert r"Build docs/\_site." in page
        assert (
            r":   **Required.** Shell to spawn (default: \$SHELL), as with `my_shell` "
            "Environment variable: `MY_SHELL`."
        ) in page
        assert cli_render.escape_markup("``a ` b_c`` d_e") == r"``a ` b_c`` d\_e"
        assert cli_render.escape_markup("Scale [default: 2]") == r"Scale \[default: 2\]"


class TestFenceIndentedCode:
    @pytest.fixture(autouse=True)
    def _quarto_2(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("GREAT_DOCS_QUARTO", "q2")

    def test_fences_an_indented_block(self):
        markdown = ".. math::\n\n    \\sqrt{x_1 * x_2}\n\n      y\n\nAfter\n"
        assert fence_indented_code(markdown) == (
            ".. math::\n\n```\n\\sqrt{x_1 * x_2}\n\n  y\n```\n\nAfter\n"
        )

    def test_fences_a_block_at_the_start_and_end(self):
        assert fence_indented_code("\tcode\n    more\n") == "```\ncode\nmore\n```\n"

    def test_fence_is_longer_than_backticks_in_the_code(self):
        assert fence_indented_code("Text\n\n    a = ```b```") == "Text\n\n````\na = ```b```\n````"

    @pytest.mark.parametrize(
        "markdown",
        [
            "Text\n    continued, without a blank line\n",
            "- item\n\n    continued item\n\nText\n",
            "1. item\n\n    continued item\n",
            "term\n:   definition\n\n    continued definition\n",
            "```python\n\n    indented in a fence\n```\n",
            "~~~~\n```\n\n    in a fence\n~~~~\n",
        ],
    )
    def test_leaves_other_markdown_alone(self, markdown: str):
        assert fence_indented_code(markdown) == markdown

    def test_fences_after_a_list_ends(self):
        markdown = "- item\n\nText\n\n    code\n"
        assert fence_indented_code(markdown) == "- item\n\nText\n\n```\ncode\n```\n"

    def test_quarto_1_leaves_the_text_unchanged(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("GREAT_DOCS_QUARTO")
        assert fence_indented_code("Text\n\n    code\n") == "Text\n\n    code\n"


class TestEscapeProse:
    @pytest.fixture(autouse=True)
    def _quarto_2(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("GREAT_DOCS_QUARTO", "q2")

    @pytest.mark.parametrize(
        ("markdown", "expected"),
        [
            ("e.g. [1, 2] and [x].", r"e.g. \[1, 2\] and \[x\]."),
            ("The interval [a, b) here.", r"The interval \[a, b) here."),
            ("A dict of {name:type} pairs.", r"A dict of \{name:type\} pairs."),
            ("Use *args and **kwargs.", r"Use \*args and \*\*kwargs."),
            ("A _private name.", r"A \_private name."),
            ('Set "*" to select.', r'Set "\*" to select.'),
            ("The (*) mark.", r"The (\*) mark."),
            ('Pass "a", "b, "c".', r"Pass \"a\", \"b, \"c\"."),
            ('Ends with a quote".', r"Ends with a quote\"."),
            ("Costs $5.", r"Costs \$5."),
            ("They aren`t needed.", r"They aren\`t needed."),
            ("- They aren`t\n- `False` is", "- They aren\\`t\n- `False` is"),
            ("[`StructArray`]'s size.", r"\[`StructArray`\]\'s size."),
            ("A (b)' c.", r"A (b)\' c."),
            ("A (b)'s and 'c' d.", r"A (b)\'s and \'c' d."),
        ],
    )
    def test_escapes_what_quarto_2_rejects(self, markdown: str, expected: str):
        assert escape_prose(markdown) == expected

    @pytest.mark.parametrize(
        "markdown",
        [
            "Use `{x: [1]}` and ``a`b``.",
            "Math $x_{1} * y$ and\n$$\n\\{a\\} [b)\n$$",
            "See [](`~pkg.Name`), [link](https://x.org/a_(b)) and ![alt](a.png){width=10}.",
            "A [span]{.cls}, a note[^1], a citation [@key] and `code`{.python}.",
            '::: {.callout-note title="Changed in version 1.0"}\nBody.\n:::',
            "## Heading {#anchor}",
            '{{< var "x" >}} and <span class="a">b</span> and <https://x.org/a_b>.',
            "Snake a_b_c, a * b, *any*, **bold**, __dunder__ and don't.",
            'Quoted "a" and "b".',
            "It's 'min', 'max' or the `x`'s value; x' and b.'s.",
            "Escaped \\[x\\] and \\*y.",
            "Text\n\n```python\nd = {'a': [1], \"b\": *x}\n```",
        ],
    )
    def test_leaves_valid_markdown_alone(self, markdown: str):
        assert escape_prose(markdown) == markdown

    def test_quarto_1_leaves_the_text_unchanged(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("GREAT_DOCS_QUARTO")
        assert escape_prose("e.g. [1, 2] and {a} *args") == "e.g. [1, 2] and {a} *args"

    def test_docstring_markdown_fences_code_before_escaping(self):
        markdown = "A {set}.\n\n    {'a': [1]}\n"
        assert docstring_markdown(markdown) == "A \\{set\\}.\n\n```\n{'a': [1]}\n```\n"


class TestEscapePlaceholders:
    @pytest.mark.parametrize(
        ("markdown", "expected"),
        [
            ("* az://<container>/<path>", r"* az://\<container>/\<path>"),
            ("- `pl.lit([])` -> empty List<Null>", r"- `pl.lit([])` -> empty List\<Null>"),
            (
                "as 'List<group_dtype>' or\n'<group_dtype>'",
                "as 'List\\<group_dtype>' or\n'\\<group_dtype>'",
            ),
            ("A <T> and its </T>.", r"A \<T> and its \</T>."),
        ],
    )
    def test_escapes_tags_that_name_no_element(self, markdown: str, expected: str):
        assert escape_placeholders(markdown) == expected

    @pytest.mark.parametrize(
        "markdown",
        [
            "A <b>bold</b> word, a <br> and an <img src='a.png'>.",
            "<details>\n<summary>More</summary>\n\nText\n</details>",
            "A <my-widget>custom element</my-widget>.",
            '<container name="x"> has attributes.',
            "Code `List<i64>` and ``a <T> b``, math $a<b>c$ and <!-- <x> -->.",
            "<https://example.com/a> and \\<escaped>.",
            '{{< var "x" >}} and {{<x>}}.',
            "Text\n\n```\nList<i64>\n```\n\n    <container>\n",
            "No tags here.",
        ],
    )
    def test_leaves_html_and_code_alone(self, markdown: str):
        assert escape_placeholders(markdown) == markdown

    def test_escapes_around_code_blocks(self):
        markdown = "```\n<a1>\n```\n<b1>\n\n    <c1>\n\n<d1>"
        assert escape_placeholders(markdown) == "```\n<a1>\n```\n\\<b1>\n\n    <c1>\n\n\\<d1>"

    def test_escapes_in_list_continuations(self):
        markdown = "- join\n\n    as 'List<group_dtype>'\n"
        assert escape_placeholders(markdown) == "- join\n\n    as 'List\\<group_dtype>'\n"

    @pytest.mark.parametrize("quarto", [None, "q2"])
    def test_docstring_markdown_escapes_placeholders_for_both_quartos(
        self, monkeypatch: pytest.MonkeyPatch, quarto: str | None
    ):
        if quarto:
            monkeypatch.setenv("GREAT_DOCS_QUARTO", quarto)
        else:
            monkeypatch.delenv("GREAT_DOCS_QUARTO", raising=False)
        assert docstring_markdown("Paths like <container>.") == r"Paths like \<container>."

    @pytest.mark.skipif(not shutil.which("pandoc"), reason="needs pandoc")
    def test_pandoc_shows_an_escaped_placeholder(self):
        result = subprocess.run(
            ["pandoc", "-f", "markdown", "-t", "html"],
            input=escape_placeholders("az://<container>/<path> and <b>b</b>"),
            capture_output=True,
            text=True,
            check=True,
        )
        assert result.stdout == "<p>az://&lt;container&gt;/&lt;path&gt; and <b>b</b></p>\n"
