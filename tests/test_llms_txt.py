import contextlib
import io
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from great_docs._build import generated, outputs
from great_docs._build.steps import Skipped
from great_docs._content import user_guide
from great_docs._project.layout import Layout
from great_docs._website.ai_agents import llms_txt
from great_docs._website.ai_agents.webmcp_tools import TOOLS
from great_docs._contribution import Contribution, Sidebar
from great_docs._interlinks.index import Index, IndexEntry
from great_docs.config import Config, ConfigError
from tests.support import prepared_reference, reference_spec, write_config, write_pyproject

# The standard library's `json` always imports; its `dumps` and `JSONDecoder.decode`
# docstrings provide stable expectations for the documented package.
DUMPS_SUMMARY = "Serialize ``obj`` to a JSON formatted ``str``"


@pytest.fixture
def layout(tmp_path: Path) -> Layout:
    """Create a project layout with an existing build directory"""
    (tmp_path / "great-docs.yml").write_text("", encoding="utf-8")
    layout = Layout.make(tmp_path)
    layout.build_dir.mkdir(parents=True)
    return layout


def _api_reference(package: str, *sections: dict[str, Any]) -> dict[str, Any]:
    """
    Create an API reference configuration

    Parameters
    ----------
    package
        The documented package.
    *sections
        The reference sections.

    Returns
    -------
    :
        The configuration.
    """
    return {"package": package, "sections": list(sections)}


def _write_index(
    layout: Layout,
    api_block: dict[str, Any],
    metadata: dict[str, Any] | None = None,
    site_url: str | None = None,
) -> str:
    """Write `llms.txt` in the layout's build directory and return its text"""
    with prepared_reference(api_block) as reference:
        path = llms_txt.write_index(
            layout, reference, metadata or {}, site_url=site_url, report=lambda _: None
        )
    return path.read_text(encoding="utf-8")


def _write_full(
    layout: Layout,
    api_block: dict[str, Any],
    cli: dict[str, Any] | None = None,
    user_guide: dict[str, Any] | None = None,
) -> str:
    """Write `llms-full.txt` in the layout's build directory and return its text"""
    with prepared_reference(api_block) as reference:
        path = llms_txt.write_full(
            layout, reference, cli=cli, user_guide=user_guide, report=lambda _: None
        )
    return path.read_text(encoding="utf-8")


SECTION = {"title": "Core", "contents": ["dumps"]}

# API reference configurations (`None` for a site without one) and whether the
# homepage advertises both generated files.
PLANNING_CASES: dict[str, tuple[dict[str, Any] | None, bool]] = {
    "no API reference": (None, False),
    "no sections": ({"package": "json", "sections": []}, False),
    "no package": ({"sections": [SECTION]}, False),
    "unimportable package": (_api_reference("no_such_package_xyz", SECTION), False),
    "importable package with sections": (_api_reference("json", SECTION), True),
}


@pytest.mark.parametrize("label", PLANNING_CASES)
def test_files_are_generated_for_an_importable_package_with_sections(label: str, tmp_path: Path):
    api_block, planned = PLANNING_CASES[label]

    published = llms_txt.published(write_config(tmp_path), reference_spec(api_block))

    assert published == (["llms.txt", "llms-full.txt"] if planned else [])


# `llms_txt` settings, whether the site has an API reference, and the files published
PUBLISHING_CASES: dict[str, tuple[dict[str, Any], bool, list[str]]] = {
    "off": ({"enabled": False}, True, []),
    "off with files": ({"enabled": False, "index": "a.txt", "full": "b.txt"}, True, []),
    "own index without a reference": ({"index": "a.txt"}, False, ["llms.txt"]),
    "own full without a reference": ({"full": "b.txt"}, False, ["llms-full.txt"]),
    "own index with a reference": ({"index": "a.txt"}, True, ["llms.txt", "llms-full.txt"]),
}


@pytest.mark.parametrize("label", PUBLISHING_CASES)
def test_published_files_follow_the_settings(label: str, tmp_path: Path):
    settings, has_reference, expected = PUBLISHING_CASES[label]
    api_block = _api_reference("json", SECTION) if has_reference else None

    config = write_config(tmp_path, {"llms_txt": settings})

    assert llms_txt.published(config, reference_spec(api_block)) == expected


def test_reports_the_written_files(layout: Layout):
    lines: list[str] = []

    with prepared_reference(_api_reference("json", SECTION)) as reference:
        llms_txt.write_index(layout, reference, {}, site_url=None, report=lines.append)
        llms_txt.write_full(layout, reference, cli=None, user_guide=None, report=lines.append)

    assert lines == [
        f"Created {layout.build_dir / 'llms.txt'}",
        f"Created {layout.build_dir / 'llms-full.txt'}",
    ]


def test_index_lists_each_section_with_links_and_summaries(layout: Layout):
    api_block = _api_reference(
        "json",
        {"title": "Encoding", "desc": "Write JSON", "contents": ["dumps"]},
        {"subtitle": "Decoding", "contents": [{"name": "JSONDecoder", "members": []}]},
    )

    text = _write_index(layout, api_block, {"description": "A JSON library"})

    assert text.split("\n") == [
        "# json",
        "",
        "> A JSON library",
        "",
        "## Docs",
        "",
        "### API Reference",
        "",
        "#### Encoding",
        "> Write JSON",
        "",
        f"- [dumps](reference/dumps.html): {DUMPS_SUMMARY}",
        "",
        "#### Decoding",
        "",
        "- [JSONDecoder](reference/JSONDecoder.html): Simple JSON <https://json.org> decoder",
        "",
    ]


def test_index_has_no_section_heading_for_a_single_section(layout: Layout):
    api_block = _api_reference("json", SECTION)

    text = _write_index(layout, api_block)

    assert "####" not in text
    assert "> " not in text


def test_index_links_a_module_qualified_entry_to_its_page(
    layout: Layout, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    devices = tmp_path / "llms_instruments" / "devices"
    devices.mkdir(parents=True)
    (devices.parent / "__init__.py").write_text("")
    (devices / "__init__.py").write_text("")
    (devices / "keithley.py").write_text('class Keithley2400:\n    """A source meter"""\n')
    monkeypatch.syspath_prepend(str(tmp_path))
    api_block = _api_reference(
        "llms_instruments", {"title": "Devices", "contents": ["devices.keithley:Keithley2400"]}
    )

    text = _write_index(layout, api_block)

    assert "- [devices.keithley:Keithley2400](reference/devices.keithley.Keithley2400.html)" in text


@pytest.mark.parametrize(
    ("documentation", "site_url", "base"),
    [
        ("https://a.io/pkg/#readme", "https://ignored.io", "https://a.io/pkg/"),
        ("", "https://example.com/docs", "https://example.com/docs/"),
    ],
)
def test_index_links_are_absolute_with_a_site_url(
    documentation: str, site_url: str, base: str, layout: Layout
):
    text = _write_index(
        layout,
        _api_reference("json", SECTION),
        {"urls": {"Documentation": documentation}},
        site_url=site_url,
    )

    assert f"- [dumps]({base}reference/dumps.html)" in text


def test_index_links_go_to_the_markdown_companions(layout: Layout):
    with prepared_reference(_api_reference("json", SECTION)) as reference:
        path = llms_txt.write_index(
            layout, reference, {}, site_url=None, report=lambda _: None, markdown_pages=True
        )

    assert f"- [dumps](reference/dumps.md): {DUMPS_SUMMARY}" in path.read_text(encoding="utf-8")


def test_index_quotes_each_line_of_a_section_description(layout: Layout):
    desc = "Write JSON\nto a string.\n\nOr to a file.\n"
    api_block = _api_reference(
        "json", {"title": "Encoding", "desc": desc, "contents": ["dumps"]}, SECTION
    )

    text = _write_index(layout, api_block)

    assert "#### Encoding\n> Write JSON\n> to a string.\n>\n> Or to a file.\n\n- [dumps]" in text


def _index_with_links(
    layout: Layout, tmp_path: Path, desc: str, *, markdown_pages: bool = False, settings: str = ""
) -> str:
    """Write `llms.txt` for a section with a description, resolving its references"""
    config = write_config(tmp_path, settings)
    api_block = _api_reference(
        "json",
        {"title": "Encoding", "desc": desc, "contents": ["dumps", "JSONEncoder"]},
        {"title": "Decoding", "contents": ["loads"]},
    )
    with prepared_reference(api_block) as reference:
        path = llms_txt.write_index(
            layout,
            reference,
            {},
            site_url="https://example.com",
            report=lambda _: None,
            markdown_pages=markdown_pages,
            links=llms_txt.reference_index(reference, config),
        )
    lines = path.read_text(encoding="utf-8").split("\n")
    return lines[lines.index("#### Encoding") + 1]


# A reference in a section description, and how `llms.txt` writes it
REFERENCES = {
    "with text": (
        "[the encoder](`json.JSONEncoder`)",
        "[the encoder](https://example.com/reference/JSONEncoder.html#json.JSONEncoder)",
    ),
    "without text": (
        "[](`json.dumps`)",
        "[`json.dumps()`](https://example.com/reference/dumps.html#json.dumps)",
    ),
    "shortened": (
        "[](`~json.JSONEncoder`)",
        "[`JSONEncoder`](https://example.com/reference/JSONEncoder.html#json.JSONEncoder)",
    ),
    "by an alias": (
        "[](`dumps`)",
        "[`dumps()`](https://example.com/reference/dumps.html#json.dumps)",
    ),
    "unresolved with text": ("[a function](`json.missing`)", "a function"),
    "unresolved without text": ("[](`~json.missing`)", "`missing`"),
    "a shortened code span": ("`~~json.dumps()`", "`dumps()`"),
    "a shortened member": ("`~~.json.JSONEncoder.encode`", "`.encode`"),
    "a plain link": ("[JSON](https://json.org)", "[JSON](https://json.org)"),
}


@pytest.mark.parametrize("label", REFERENCES)
def test_index_resolves_the_references_in_a_description(label: str, layout: Layout, tmp_path: Path):
    written, expected = REFERENCES[label]

    assert _index_with_links(layout, tmp_path, f"See {written}.") == f"> See {expected}."


def test_index_references_follow_the_parentheses_setting_and_markdown_pages(
    layout: Layout, tmp_path: Path
):
    line = _index_with_links(
        layout,
        tmp_path,
        "See [](`json.dumps`).",
        markdown_pages=True,
        settings="add_function_parentheses:\n  links: false\n",
    )

    assert line == "> See [`json.dumps`](https://example.com/reference/dumps.md#json.dumps)."


def test_index_keeps_the_address_of_another_projects_object(layout: Layout):
    entry = IndexEntry("https://docs.pola.rs/api/DataFrame.html", "py", "class", "polars")
    links = Index(names={"polars.DataFrame": (entry,)})
    api_block = _api_reference(
        "json",
        {"title": "Encoding", "desc": "Write a [](`polars.DataFrame`)", "contents": ["dumps"]},
        SECTION,
    )

    with prepared_reference(api_block) as reference:
        path = llms_txt.write_index(
            layout, reference, {}, site_url=None, report=lambda _: None, links=links
        )

    text = path.read_text(encoding="utf-8")
    assert "> Write a [`polars.DataFrame`](https://docs.pola.rs/api/DataFrame.html)\n" in text


def test_index_resolves_the_references_in_a_summary(
    layout: Layout, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    package = tmp_path / "llms_codec"
    package.mkdir()
    (package / "__init__.py").write_text(
        "def encode():\n"
        '    """Encode, undone by [](`~llms_codec.decode`) or `~~llms_codec.decode()`"""\n'
        "\n\n"
        "def decode():\n"
        '    """Decode"""\n'
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    config = write_config(tmp_path)
    api_block = _api_reference("llms_codec", {"title": "Codec", "contents": ["encode", "decode"]})

    with prepared_reference(api_block) as reference:
        links = llms_txt.reference_index(reference, config)
        path = llms_txt.write_index(
            layout, reference, {}, site_url=None, report=lambda _: None, links=links
        )

    assert (
        "- [encode](reference/encode.html): Encode, undone by "
        "[`decode()`](reference/decode.html#llms_codec.decode) or `decode()`"
    ) in path.read_text(encoding="utf-8")


def _guide(tmp_path: Path, pages: dict[str, str], settings: str = "") -> Any:
    """Write user guide pages and discover the guide"""
    guide_dir = tmp_path / "user_guide"
    guide_dir.mkdir()
    for name, text in pages.items():
        (guide_dir / name).write_text(text, encoding="utf-8")
    config = write_config(tmp_path, settings)
    return user_guide.discover(config, Layout.make(tmp_path), report=lambda _: None)


def _guide_section(layout: Layout, guide: Any, **options: Any) -> list[str]:
    """Write `llms.txt` with a user guide and return the lines of its User Guide section"""
    with prepared_reference(_api_reference("json", SECTION)) as reference:
        path = llms_txt.write_index(
            layout, reference, {}, site_url=None, report=lambda _: None, user_guide=guide, **options
        )
    text = path.read_text(encoding="utf-8")
    return text.split("### User Guide\n")[1].split("### API Reference")[0].split("\n")


def test_index_lists_the_user_guide_by_sidebar_section(layout: Layout, tmp_path: Path):
    guide = _guide(
        tmp_path,
        {
            "00-intro.qmd": "---\ntitle: Intro\nguide-section: Basics\n"
            "description: >\n  Where to\n  start\n---\n",
            "01-install.qmd": "---\ntitle: Install\nguide-section: Basics\n---\n",
            "02-tips.qmd": "---\ntitle: Tips\n---\n",
            "03-wip.qmd": "---\ntitle: Work in progress\nguide-section: Basics\ndraft: true\n---\n",
            "04-themes.qmd": "---\ntitle: Themes\nguide-section: Looks\n---\n",
            "05-soon.qmd": "---\ntitle: Soon\nguide-section: Later\ndraft: true\n---\n",
        },
    )

    assert _guide_section(layout, guide) == [
        "",
        "- [Tips](user-guide/tips.html)",
        "",
        "#### Basics",
        "",
        "- [Intro](user-guide/intro.html): Where to start",
        "- [Install](user-guide/install.html)",
        "",
        "#### Looks",
        "",
        "- [Themes](user-guide/themes.html)",
        "",
        "",
    ]


def test_index_lists_an_explicit_guide_with_its_labels(layout: Layout, tmp_path: Path):
    settings = (
        "user_guide:\n"
        "  - section: Start\n"
        "    contents:\n"
        "      - 00-intro.qmd\n"
        "      - text: Setting up\n"
        "        href: 01-install.qmd\n"
    )
    guide = _guide(
        tmp_path,
        {"00-intro.qmd": "---\ntitle: Intro\n---\n", "01-install.qmd": "# Install\n"},
        settings,
    )

    lines = _guide_section(layout, guide, user_guide_output="guide", markdown_pages=True)

    assert lines == [
        "",
        "#### Start",
        "",
        "- [Intro](guide/00-intro.md)",
        "- [Setting up](guide/01-install.md)",
        "",
        "",
    ]


def test_index_lists_the_guide_as_the_site_shows_it(layout: Layout, tmp_path: Path):
    guide = _guide(
        tmp_path,
        {
            "00-intro.qmd": "---\ntitle: Intro\ndescription: Start here\n---\n",
            "01-install.qmd": "---\ntitle: Install\n---\n",
        },
    )
    # A blended homepage takes the first page's place in the sidebar.
    sidebar = ({"text": "Intro", "href": "index.qmd"}, "user-guide/install.qmd")

    assert _guide_section(layout, guide, guide_sidebar=sidebar) == [
        "",
        "- [Intro](index.html): Start here",
        "- [Install](user-guide/install.html)",
        "",
        "",
    ]


def test_index_has_no_user_guide_section_when_every_page_is_a_draft(layout: Layout, tmp_path: Path):
    guide = _guide(tmp_path, {"wip.qmd": "---\ntitle: Draft\ndraft: true\n---\n"})

    with prepared_reference(_api_reference("json", SECTION)) as reference:
        path = llms_txt.write_index(
            layout, reference, {}, site_url=None, report=lambda _: None, user_guide=guide
        )

    assert "User Guide" not in path.read_text(encoding="utf-8")


def test_docstring_summary_is_the_first_line_without_its_period():
    assert llms_txt.docstring_summary("json", "dumps") == DUMPS_SUMMARY


def test_docstring_summary_is_the_whole_first_paragraph(monkeypatch: pytest.MonkeyPatch):
    module = ModuleType("gd_wrapped_summary")

    def view_state():
        """Keep the reader's view of the table,
        and let them undo their changes to it.

        The view is the table's filters and sort.
        """

    module.view_state = view_state
    monkeypatch.setitem(sys.modules, module.__name__, module)

    assert llms_txt.docstring_summary(module.__name__, "view_state") == (
        "Keep the reader's view of the table, and let them undo their changes to it"
    )


@pytest.mark.parametrize(
    ("package", "name"),
    [("json", "no_such_name"), ("no_such_package_xyz", "dumps"), ("json", "JSONDecoder.decode")],
)
def test_docstring_summary_is_empty_when_the_object_is_not_found(package: str, name: str):
    assert llms_txt.docstring_summary(package, name) == ""


def test_full_file_holds_signatures_and_docstrings_by_section(layout: Layout):
    api_block = _api_reference(
        "json",
        {"title": "Encoding", "desc": "Write JSON", "contents": ["dumps"]},
        {"subtitle": "Decoding", "contents": [{"name": "JSONDecoder.decode"}]},
        {"contents": ["decoder"]},
    )

    text = _write_full(layout, api_block)

    assert text.startswith(
        "-" * 70 + "\nThis is the API documentation for the json library.\n" + "-" * 70 + "\n"
    )
    assert "\n## Encoding\n\nWrite JSON\n" in text
    assert "\ndumps(obj, *, skipkeys=False," in text
    assert DUMPS_SUMMARY + "." in text
    assert "\n## Decoding\n" in text
    assert "\ndecode(self, s, " in text
    # A module has no signature, so its name replaces the signature.
    assert "\njson.decoder\n\nImplementation of JSONDecoder" in text
    assert "CLI documentation" not in text
    assert "User Guide documentation" not in text


def test_full_file_holds_the_help_of_each_visible_command(layout: Layout):
    api_block = _api_reference("json", SECTION)
    cli = {
        "entry_point_name": "my-cli",
        "help_text": "Usage: my-cli [OPTIONS]",
        "commands": [
            {
                "name": "group",
                "full_path": "my-cli group",
                "help_text": "A group",
                "commands": [
                    {"name": "leaf", "full_path": "my-cli group leaf", "help_text": "A leaf"}
                ],
            },
            {"name": "secret", "full_path": "my-cli secret", "help_text": "Hidden", "hidden": True},
        ],
    }

    text = _write_full(layout, api_block, cli=cli)

    cli_part = text.split("This is the CLI documentation for the package.\n" + "-" * 70 + "\n")[1]
    assert cli_part.split("\n") == [
        "",
        "## CLI: my-cli",
        "",
        "```",
        "Usage: my-cli [OPTIONS]",
        "```",
        "",
        "### my-cli group",
        "",
        "```",
        "A group",
        "```",
        "",
        "### my-cli group leaf",
        "",
        "```",
        "A leaf",
        "```",
        "",
    ]


def test_full_file_holds_the_user_guide_pages_in_order(tmp_path: Path, layout: Layout):
    api_block = _api_reference("json", SECTION)
    guide = tmp_path / "guide"
    guide.mkdir()
    (guide / "intro.qmd").write_text("---\ntitle: Intro\n---\n\n# Welcome\n\nHello.\n")
    (guide / "usage.qmd").write_text("---\ntitle: Usage\n---\n\nJust text.\n")
    (guide / "more.qmd").write_text("No front matter.\n")
    user_guide = {
        "files": [
            {"path": guide / "intro.qmd", "title": "Intro", "section": "Basics"},
            {"path": guide / "usage.qmd", "title": "Usage", "section": "Basics"},
            {"path": guide / "missing.qmd", "title": "Missing", "section": "Gone"},
            {"path": guide / "more.qmd", "title": "More", "section": "Advanced"},
        ]
    }

    text = _write_full(layout, api_block, user_guide=user_guide)

    guide_part = text.split("This is the User Guide documentation for the package.\n")[1]
    assert guide_part.split("\n") == [
        "-" * 70,
        "",
        "",
        "## Basics",
        "",
        "# Welcome",
        "",
        "Hello.",
        "",
        "",
        "### Usage",
        "",
        "Just text.",
        "",
        "",
        "",
        "## Advanced",
        "",
        "### More",
        "",
        "No front matter.",
        "",
        "",
    ]


def test_full_file_leaves_out_draft_pages(tmp_path: Path, layout: Layout):
    """Omit draft pages and notebooks, and the heading of a section with nothing but drafts"""
    draft = "---\ntitle: Unfinished\nguide-section: {}\ndraft: true\n---\n"
    notebook = {
        "cells": [
            {"cell_type": "raw", "metadata": {}, "source": draft.format("Basics")},
            {"cell_type": "markdown", "metadata": {}, "source": "Secret."},
        ],
        "metadata": {},
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    guide = _guide(
        tmp_path,
        {
            "01-intro.qmd": "---\ntitle: Intro\nguide-section: Basics\ndraft: false\n---\nHello.\n",
            "02-wip.qmd": f"{draft.format('Basics')}Secret.\n",
            "03-wip.ipynb": json.dumps(notebook),
            "04-soon.qmd": f"{draft.format('Later')}Secret.\n",
        },
    )

    text = _write_full(layout, _api_reference("json", SECTION), user_guide=guide)

    assert "## Basics\n\n### Intro\n\nHello.\n" in text
    assert "Secret" not in text
    assert "Unfinished" not in text
    assert "## Later" not in text


@pytest.mark.parametrize(
    ("page", "body"),
    [
        ("# Only a body\n", "# Only a body\n"),
        ("---\ntitle: Unclosed\n# Body\n", "---\ntitle: Unclosed\n# Body\n"),
    ],
)
def test_full_file_keeps_a_page_without_closed_front_matter(
    page: str, body: str, tmp_path: Path, layout: Layout
):
    api_block = _api_reference("json", SECTION)
    (tmp_path / "page.qmd").write_text(page)
    user_guide = {"files": [{"path": tmp_path / "page.qmd", "title": "Page"}]}

    text = _write_full(layout, api_block, user_guide=user_guide)

    assert text.endswith(f"\n{body}\n")


def test_full_file_keeps_a_page_whose_front_matter_contains_three_dashes(
    tmp_path: Path, layout: Layout
):
    """Keep the body and omit front matter containing an embedded `---`"""
    api_block = _api_reference("json", SECTION)
    (tmp_path / "page.qmd").write_text('---\ntitle: "Before --- after"\n---\n\n# Body\n')
    user_guide = {"files": [{"path": tmp_path / "page.qmd", "title": "Page"}]}

    text = _write_full(layout, api_block, user_guide=user_guide)

    assert text.endswith("\n# Body\n\n")
    assert "after" not in text


def _webmcp_section(text: str) -> list[str]:
    """Return the lines of the WebMCP section, which ends the file"""
    return text.split("\n## WebMCP tools\n")[1].split("\n")


def _write_index_with_tools(
    layout: Layout, *names: str, site_url: str | None = None, js_api: bool = True
) -> str:
    tools = [tool for tool in TOOLS if tool.name in names]
    with prepared_reference(_api_reference("json", SECTION)) as reference:
        path = llms_txt.write_index(
            layout,
            reference,
            {},
            site_url=site_url,
            report=lambda _: None,
            webmcp_tools=tools,
            webmcp_js_api=js_api,
        )
    return path.read_text(encoding="utf-8")


class TestWebMCPSection:
    def test_no_section_without_tools(self, layout: Layout):
        text = _write_index(layout, _api_reference("json", SECTION))

        assert "WebMCP" not in text
        assert text.endswith(f"{DUMPS_SUMMARY}\n")

    def test_the_section_lists_the_manifest_tools_and_js_api(self, layout: Layout):
        text = _write_index_with_tools(layout, "get_site_overview", "search_docs")

        assert text.startswith("# json\n\n## Docs\n")
        assert _webmcp_section(text) == [
            "",
            "An AI agent in a browser that supports WebMCP can call these tools on this site's "
            "pages. Results are JSON objects with absolute URLs.",
            "",
            "- [WebMCP manifest](gd-webmcp.json): The site's sections, pages and API names, "
            "which the tools read",
            "",
            "- `get_site_overview`: The package, its version and install commands, the site's "
            "sections and these tools",
            "- `search_docs`: Ranked matches for a query, by page section",
            "",
            "Scripts on the site's pages can call the same tools:",
            "",
            "```js",
            "window.greatDocs.tools.list();",
            'await window.greatDocs.tools.call("search_docs", { query: "install" });',
            "```",
            "",
        ]

    def test_the_manifest_link_is_absolute_with_a_site_url(self, layout: Layout):
        text = _write_index_with_tools(layout, "search_docs", site_url="https://example.com/docs")

        assert "- [WebMCP manifest](https://example.com/docs/gd-webmcp.json): " in text

    def test_no_js_api_example_without_the_js_api(self, layout: Layout):
        text = _write_index_with_tools(layout, "search_docs", js_api=False)

        assert "window.greatDocs" not in text
        assert text.endswith("- `search_docs`: Ranked matches for a query, by page section\n")

    @pytest.mark.parametrize(
        ("names", "call"),
        [
            (["get_page", "list_pages"], 'call("list_pages", {})'),
            (["get_page"], None),
        ],
    )
    def test_the_example_calls_a_listed_tool(
        self, names: list[str], call: str | None, layout: Layout
    ):
        lines = _webmcp_section(_write_index_with_tools(layout, *names))

        calls = [line for line in lines if ".call(" in line]
        assert calls == ([f"await window.greatDocs.tools.{call};"] if call else [])
        assert "window.greatDocs.tools.list();" in lines


def _build_llms_txt(tmp_path: Path, settings: dict[str, Any], *, repository: object = None) -> str:
    """Run the build step that writes `llms.txt` and return the file's text"""
    tmp_path.mkdir(parents=True, exist_ok=True)
    write_pyproject(tmp_path, "json")
    config = write_config(tmp_path, settings)
    layout = Layout.make(tmp_path)
    layout.build_dir.mkdir(parents=True)
    with (
        prepared_reference(_api_reference("json", SECTION)) as reference,
        contextlib.redirect_stdout(io.StringIO()),
    ):
        run = SimpleNamespace(
            api_reference=reference,
            project=SimpleNamespace(
                manifest={}, name="json", importable_name=None, repository=repository
            ),
            user_guide=None,
            contributions=[],
        )
        _ = generated.llms_txt(run, config, layout)  # type: ignore[arg-type]
    return (layout.build_dir / "llms.txt").read_text(encoding="utf-8")


class TestBuildStep:
    def test_the_section_is_written_only_with_webmcp_on(self, tmp_path: Path):
        assert "## WebMCP tools" not in _build_llms_txt(tmp_path / "off", {})
        assert "## WebMCP tools" in _build_llms_txt(tmp_path / "on", {"webmcp": True})

    def test_the_configuration_chooses_the_tools_and_example(self, tmp_path: Path):
        webmcp = {"enabled": True, "exclude_tools": ["search_docs"], "js_api": False}
        text = _build_llms_txt(tmp_path, {"webmcp": webmcp})

        tools = [line.split("`")[1] for line in _webmcp_section(text) if line.startswith("- `")]
        assert tools == [
            "get_site_overview",
            "get_current_page",
            "list_pages",
            "get_page",
            "list_api",
            "get_api_reference",
            "get_agent_skill",
        ]
        assert "window.greatDocs" not in text

    def test_a_configured_cli_reference_adds_the_cli_tool(self, tmp_path: Path):
        text = _build_llms_txt(tmp_path, {"webmcp": True, "cli": {"enabled": True}})

        tools = [line.split("`")[1] for line in _webmcp_section(text) if line.startswith("- `")]
        assert "get_cli_help" in tools

    def test_a_versioned_site_adds_the_versions_tool(self, tmp_path: Path):
        text = _build_llms_txt(tmp_path, {"webmcp": True, "versions": ["0.2", "0.1"]})

        tools = [line.split("`")[1] for line in _webmcp_section(text) if line.startswith("- `")]
        assert "list_versions" in tools

    def test_a_github_repository_adds_the_changelog_tool_unless_disabled(self, tmp_path: Path):
        def tools(directory: str, settings: dict[str, Any]) -> list[str]:
            text = _build_llms_txt(
                tmp_path / directory, settings, repository=SimpleNamespace(provider="github")
            )
            lines = _webmcp_section(text)
            return [line.split("`")[1] for line in lines if line.startswith("- `")]

        assert "get_changelog" in tools("on", {"webmcp": True})
        off = tools("off", {"webmcp": True, "changelog": {"enabled": False}})
        assert "get_changelog" not in off

    def test_the_guide_is_listed_as_its_recorded_sidebar_shows_it(self, tmp_path: Path):
        write_pyproject(tmp_path, "json")
        guide = _guide(tmp_path, {"intro.qmd": "---\ntitle: Intro\n---\n"})
        layout = Layout.make(tmp_path)
        layout.build_dir.mkdir(parents=True)
        sidebars = (
            Sidebar(user_guide.SIDEBAR_ID, "User Guide", ("user-guide/intro.qmd",)),
            Sidebar(user_guide.SIDEBAR_ID, "User Guide", ({"text": "Home", "href": "index.qmd"},)),
        )
        with (
            prepared_reference(_api_reference("json", SECTION)) as reference,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            run = SimpleNamespace(
                api_reference=reference,
                project=SimpleNamespace(
                    manifest={}, name="json", importable_name=None, repository=None
                ),
                user_guide=guide,
                contributions=[Contribution(sidebars=(sidebar,)) for sidebar in sidebars],
            )
            _ = generated.llms_txt(run, Config(tmp_path), layout)  # type: ignore[arg-type]

        text = (layout.build_dir / "llms.txt").read_text(encoding="utf-8")
        assert "### User Guide\n\n- [Home](index.md)\n\n### API Reference" in text

    def test_published_skills_add_the_skills_tool(self, tmp_path: Path):
        def tools(directory: str, settings: dict[str, Any]) -> list[str]:
            lines = _webmcp_section(_build_llms_txt(tmp_path / directory, settings))
            return [line.split("`")[1] for line in lines if line.startswith("- `")]

        assert tools("on", {"webmcp": True})[-1] == "get_agent_skill"
        for name, skill in [("unpublished", {"well_known": False}), ("off", {"enabled": False})]:
            assert "get_agent_skill" not in tools(name, {"webmcp": True, "skill": skill})


def test_full_file_honours_parameter_exclusions(
    layout: Layout, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    package = tmp_path / "llms_params"
    package.mkdir()
    (package / "__init__.py").write_text(
        "def f(value: int, old=None):\n"
        '    """\n    Configure values\n\n    %nodoc_param old\n\n'
        "    Parameters\n    ----------\n    value\n        Retained description.\n"
        '    old\n        Hidden description.\n    """\n'
        "class C:\n"
        "    def __init__(self, value: int, old=None):\n"
        '        """\n        Configure values\n\n        %nodoc_param old\n        """\n'
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    text = _write_full(layout, _api_reference("llms_params", {"contents": ["f", "C"]}))
    assert "old" not in text
    assert "Hidden description." not in text
    assert "Retained description." in text
    assert "f(value: int)" in text
    assert "C(value: int)" in text


def _run_step(
    root: Path, settings: dict[str, Any], files: dict[str, str], *, reference: bool = True
) -> tuple[object, Layout]:
    """
    Run the llms build step in a project with files beside its configuration

    Parameters
    ----------
    root
        The project directory.
    settings
        The `llms_txt` settings.
    files
        Files to write beside the configuration, by name.
    reference
        Whether the build has an API reference.

    Returns
    -------
    :
        The step's outcome and the project's layout.
    """
    write_pyproject(root, "json")
    config = write_config(root, {"llms_txt": settings})
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    layout = Layout.make(root)
    layout.build_dir.mkdir(parents=True)
    with contextlib.ExitStack() as stack:
        _ = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        prepared = (
            stack.enter_context(prepared_reference(_api_reference("json", SECTION)))
            if reference
            else None
        )
        run = SimpleNamespace(
            api_reference=prepared,
            project=SimpleNamespace(
                manifest={}, name="json", importable_name=None, repository=None
            ),
            user_guide=None,
            contributions=[],
        )
        outcome = generated.llms_txt(run, config, layout)  # type: ignore[arg-type]
    return outcome, layout


class TestProjectFiles:
    @pytest.mark.parametrize(
        ("setting", "supplied", "created"),
        [("index", "llms.txt", "llms-full.txt"), ("full", "llms-full.txt", "llms.txt")],
    )
    def test_each_file_is_replaced_independently(
        self, setting: str, supplied: str, created: str, tmp_path: Path
    ):
        outcome, layout = _run_step(tmp_path, {setting: "own.txt"}, {"own.txt": "# Mine\n"})

        assert (layout.build_dir / supplied).read_text(encoding="utf-8") == "# Mine\n"
        assert "dumps" in (layout.build_dir / created).read_text(encoding="utf-8")
        assert outcome == f"Copied {supplied}; Created {created}"

    def test_supplied_files_publish_without_an_api_reference(self, tmp_path: Path):
        outcome, layout = _run_step(
            tmp_path,
            {"index": "llms.txt", "full": "llms-full.txt"},
            {"llms.txt": "index\n", "llms-full.txt": "full\n"},
            reference=False,
        )

        assert (layout.build_dir / "llms.txt").read_text(encoding="utf-8") == "index\n"
        assert (layout.build_dir / "llms-full.txt").read_text(encoding="utf-8") == "full\n"
        assert outcome == "Copied llms.txt; Copied llms-full.txt"

    def test_disabled_files_are_neither_generated_nor_copied(self, tmp_path: Path):
        settings = {"enabled": False, "index": "own.txt"}
        outcome, layout = _run_step(tmp_path, settings, {"own.txt": ""})

        assert outcome == Skipped("llms_txt.enabled is false")
        assert not (layout.build_dir / "llms.txt").exists()
        assert not (layout.build_dir / "llms-full.txt").exists()

    def test_a_missing_file_fails_the_step_and_the_build_start(self, tmp_path: Path):
        (tmp_path / "step").mkdir()
        with pytest.raises(ValueError, match=r"llms_txt\.full: .*missing\.txt is not a file"):
            _ = _run_step(tmp_path / "step", {"full": "missing.txt"}, {})
        config = write_config(tmp_path, {"llms_txt": {"full": "missing.txt"}})
        with pytest.raises(ValueError, match=r"llms_txt\.full"):
            outputs.validate(config, Layout.make(tmp_path))

    @pytest.mark.parametrize(
        "settings", ["llms_txt: false", "llms_txt:\n  enabled: 'no'", "llms_txt:\n  index: 3"]
    )
    def test_invalid_settings_are_rejected(self, settings: str, tmp_path: Path):
        with pytest.raises(ConfigError, match="llms_txt"):
            _ = write_config(tmp_path, settings)
