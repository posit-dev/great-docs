from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from great_docs._content import metadata
from great_docs._content.metadata import (
    FirstParagraph,
    as_metadata,
    default_description,
    first_paragraph,
    metadata_value,
    page_description,
    plain_text,
)
from great_docs._content.shortcodes import Shortcodes
from great_docs._website.seo.description import add_to_raw_page
from great_docs._yaml import YamlMapping, split_front_matter

LONG = "This sentence is comfortably longer than thirty characters."


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("Return the `sum` of values", "Return the sum of values"),
        ("See [the guide](guide.qmd) now", "See the guide now"),
        ("See [the **guide**](https://example.com/a(b)) now", "See the guide now"),
        ("Calls [](`~pkg.mod.func`) first", "Calls func first"),
        ("Calls [](`pkg.mod.func`) first", "Calls pkg.mod.func first"),
        ("A [styled]{.lead} word", "A styled word"),
        ("[Use [](`~pkg.Func`) and `x`{.python}]{.lead}", "Use Func and x"),
        ("Very **bold** and *soft* and __also__ _this_", "Very bold and soft and also this"),
        ("Keep read_csv and 2 * 3", "Keep read_csv and 2 * 3"),
        ("Use <em>this</em> function.", "Use this function."),
        ("See ![logo](logo.png) the guide.", "See the guide."),
        ("See [![logo](logo.png)](guide.qmd) the guide.", "See the guide."),
        ("Tom \\& Jerry \\*literal\\*", "Tom & Jerry *literal*"),
        ("  spread\n   over   lines ", "spread over lines"),
        ("![only an image](a.png)", None),
        ("Introduced by Knuth [@knuth1984], who argued", "Introduced by Knuth, who argued"),
        ("As shown [see @parnas1972, p. 3; @knuth1984].", "As shown."),
        ("Keep `[@key]` and [mail](mailto:a@b.org)", "Keep [@key] and mail"),
        ("Keep `` `[@key]` `` as code", "Keep `[@key]` as code"),
        ("Escaped \\[\\@key\\] stays", "Escaped [@key] stays"),
    ],
)
def test_plain_text(markdown: str, expected: str | None):
    assert plain_text(markdown) == expected


def test_plain_text_truncates_at_a_word_boundary():
    text = plain_text("word " * 60)
    assert text is not None
    assert len(text) <= metadata.MAX_LENGTH
    assert text.endswith("word...")


def test_as_metadata_escapes_markdown_syntax():
    # Quarto parses `description-meta` as Markdown, so each of these would
    # otherwise become emphasis, math, a citation or a subscript in the tag
    assert as_metadata("a*b* $x$ @c H~2~O x^2^ [l] `c` d_e \\") == (
        "a\\*b\\* \\$x\\$ \\@c H\\~2\\~O x\\^2\\^ \\[l\\] \\`c\\` d\\_e \\\\"
    )


def test_metadata_value():
    assert metadata_value("Return the `sum`") == "Return the sum"
    assert metadata_value("") is None
    assert metadata_value(None) is None


@pytest.mark.parametrize(
    "body",
    [
        f"{LONG}\n",
        f"# Title\n\n## Subtitle\n\n{LONG}\n",
        f"Title\n=====\n\n{LONG}\n",
        f"<!-- A comment\nover two lines -->\n\n{LONG}\n",
        f"[quarto]: https://quarto.org\n[shiny]: https://shiny.posit.co\n\n{LONG}\n",
        f'[quarto]:\n  https://quarto.org\n  "A title spanning\n  two lines"\n{LONG}\n',
        f"[quarto]: https://quarto.org\n## Heading\n{LONG}\n",
    ],
)
def test_first_paragraph_after_headings_and_comments(body: str):
    assert first_paragraph(body) == FirstParagraph(text=LONG)


def test_first_paragraph_joins_lines():
    body = "This paragraph is written\nacross two separate lines.\n\nSecond paragraph."
    assert first_paragraph(body).text == "This paragraph is written across two separate lines."


@pytest.mark.parametrize("gap", ["\n", "\n\n"])
def test_first_paragraph_resolves_links_defined_before_it(gap: str):
    body = f"[quarto]: https://quarto.org{gap}Read the [Quarto documentation][quarto]. {LONG}"

    assert first_paragraph(body).text == f"Read the Quarto documentation. {LONG}"


def test_first_paragraph_ignores_citation_syntax_inside_a_link_definition():
    body = f'[quarto]: https://quarto.org "@reference"\nAn escaped \\@handle. {LONG}'

    assert first_paragraph(body, citations=True).text == f"An escaped @handle. {LONG}"


@pytest.mark.parametrize(
    ("body", "fallback"),
    [
        (f"```{{python}}\nx = 1\n```\n\n{LONG}", "starts with a code block"),
        (f"~~~\nx = 1\n~~~\n\n{LONG}", "starts with a code block"),
        (f"    x = 1\n\n{LONG}", "starts with a code block"),
        (f"::: {{.callout-note}}\n{LONG}\n:::", "starts with a callout or other fenced div"),
        (
            f"[quarto]: https://quarto.org\n::: {{.callout-note}}\n{LONG}\n:::",
            "starts with a callout or other fenced div",
        ),
        (f"![Logo](logo.png)\n\n{LONG}", "starts with an image"),
        (f"- one\n- two\n\n{LONG}", "starts with a list"),
        (f"1. one\n\n{LONG}", "starts with a list"),
        (f"| a | b |\n|---|---|\n\n{LONG}", "starts with a table"),
        (f"<div>\n</div>\n\n{LONG}", "starts with an HTML block"),
        (f"{{{{< include _intro.qmd >}}}}\n\n{LONG}", "starts with a shortcode"),
        (f"> quoted\n\n{LONG}", "starts with a block quote"),
        (f"$$\nx\n$$\n\n{LONG}", "starts with display math"),
        (f"Too short.\n\n{LONG}", "opens with a paragraph of 30 characters or fewer"),
        ("# Only a title\n", "has no content"),
        ("[quarto]: https://quarto.org\n", "has no content"),
        ("", "has no content"),
    ],
)
def test_first_paragraph_falls_back(body: str, fallback: str):
    assert first_paragraph(body) == FirstParagraph(fallback=fallback)


def test_first_paragraph_drops_bracketed_citations():
    assert first_paragraph(f"{LONG} [@knuth1984]\n") == FirstParagraph(text=LONG)


def test_first_paragraph_falls_back_on_an_in_text_citation():
    body = f"As @parnas1972 showed, {LONG}\n"
    assert first_paragraph(body, citations=True) == FirstParagraph(
        fallback="opens with a paragraph that cites a reference in its text"
    )
    # Without a bibliography, Quarto shows `@parnas1972` as written
    assert first_paragraph(body).text == f"As @parnas1972 showed, {LONG}"


@pytest.mark.parametrize(
    "paragraph",
    [
        "Write to team@example.org for help with the package.",
        "Follow https://example.org/@team for news about the package.",
        "Mention `@decorator` and \\@handle in the opening paragraph.",
        "See the [maintainer](https://example.org/@team) for the package.",
    ],
)
def test_first_paragraph_keeps_at_signs_that_are_not_citations(paragraph: str):
    assert first_paragraph(f"{paragraph}\n", citations=True).text is not None


@pytest.mark.parametrize(
    ("bibliography", "front_matter", "expected"),
    [
        ([], "", False),
        (["references.bib"], "", True),
        ([], "bibliography: page.bib\n", True),
        ([], "references:\n  - id: knuth1984\n", True),
    ],
)
def test_resolves_citations(bibliography: list[str], front_matter: str, expected: bool):
    config: Any = SimpleNamespace(bibliography=bibliography)
    parsed, _ = split_front_matter(f"---\n{front_matter}---\n\nText\n")
    assert metadata.resolves_citations(parsed, config) is expected


def _config(default: str | None = None, website: object = None) -> Any:
    return SimpleNamespace(seo_default_description=default, quarto_website={"description": website})


def test_default_description_prefers_the_configured_value():
    assert (
        default_description(_config("Configured `docs`", "Website"), "Package") == "Configured docs"
    )
    assert default_description(_config(website="Website `docs`"), "Package") == "Website docs"
    assert default_description(_config(website=["Invalid description"]), "Package") == "Package"
    assert default_description(_config(), "Package") == "Package"
    assert default_description(_config(), None) is None


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (f"---\ntitle: A\n---\n\n{LONG}\n", LONG),
        (f"---\ntitle: A\n---\n\n```\ncode\n```\n\n{LONG}\n", "Site default"),
        (f"{LONG}\n", LONG),
        (f"---\ndescription: Own\n---\n\n{LONG}\n", None),
        (f"---\ndescription-meta: Own\n---\n\n{LONG}\n", None),
    ],
)
def test_page_description(content: str, expected: str | None) -> None:
    front_matter, body = split_front_matter(content)
    assert page_description(front_matter, body, "Site default") == expected


def test_page_description_without_a_default() -> None:
    assert page_description(YamlMapping(), "```\ncode\n```\n", None) is None


def test_page_description_with_an_in_text_citation():
    body = f"As @parnas1972 showed, {LONG}\n"
    assert page_description(YamlMapping(), body, "Site default", citations=True) == "Site default"


def test_add_to_raw_page():
    page = "<html><head><title>T</title></head><body></body></html>"
    result = add_to_raw_page(page, 'Tom & "Jerry"')
    assert '<meta name="description" content="Tom &amp; &quot;Jerry&quot;">' in result
    assert add_to_raw_page(page, None) == page

    described = page.replace("</head>", '<meta name="description" content="x"></head>')
    assert add_to_raw_page(described, "Default") == described


# ---------------------------------------------------------------------------
# Shortcodes in the opening paragraph
# ---------------------------------------------------------------------------

TAIL = "is what this page documents."


@pytest.fixture
def shortcodes(tmp_path: Path) -> Shortcodes:
    (tmp_path / "_variables.yml").write_text(
        "version: 1.10\nrelease:\n  name: Ruby\nplatforms: [Linux]\nstable: true\n"
    )
    quarto_config = {
        "project": {"type": "website"},
        "website": {"title": "Site"},
        "format": {"html": {"lang": "fr"}},
        "audience": "everyone",
        "title": "Site title",
    }
    front_matter = YamlMapping({"title": "Install", "product": {"name": "Widget"}})
    return Shortcodes.make(tmp_path, quarto_config).for_page(front_matter)


@pytest.mark.parametrize(
    ("paragraph", "expected"),
    [
        ("Version {{< var version >}} " + TAIL, "Version 1.1 " + TAIL),
        ("The {{< var release.name >}} release " + TAIL, "The Ruby release " + TAIL),
        ("{{< var platforms >}}, {{< var stable >}} " + TAIL, "Linux, true " + TAIL),
        ("Code `{{< var version >}}` " + TAIL, "Code 1.1 " + TAIL),
        (
            '{{< meta "title" >}} for {{< meta product.name >}} ' + TAIL,
            "Install for Widget " + TAIL,
        ),
        ("{{< meta lang >}} for {{< meta audience >}} " + TAIL, "fr for everyone " + TAIL),
        ("Press {{< kbd Ctrl-C >}} or {{< var missing >}}, then " + TAIL, "Press or, then " + TAIL),
        ("Not {{< meta website.title >}} or {{< meta project.type >}}. " + TAIL, "Not or. " + TAIL),
        ("Write {{{< var version >}}} " + TAIL, "Write {{< var version >}} " + TAIL),
        ("Write {{</* var version */>}} " + TAIL, "Write {{< var version >}} " + TAIL),
    ],
)
def test_first_paragraph_shows_what_quarto_renders_for_shortcodes(
    shortcodes: Shortcodes, paragraph: str, expected: str
):
    assert first_paragraph(f"{paragraph}\n", shortcodes=shortcodes).text == expected


def test_first_paragraph_drops_shortcodes_without_values():
    assert first_paragraph("Version {{< var version >}}. " + TAIL).text == "Version. " + TAIL


def test_a_line_holding_only_a_variable_opens_a_paragraph(shortcodes: Shortcodes):
    body = "{{< var release.name >}}\n" + TAIL + "\n"
    assert first_paragraph(body, shortcodes=shortcodes).text == "Ruby " + TAIL
    assert first_paragraph("[quarto]: https://quarto.org\n" + body, shortcodes=shortcodes).text == (
        "Ruby " + TAIL
    )
    assert first_paragraph("{{< include _intro.qmd >}}\n" + TAIL, shortcodes=shortcodes) == (
        FirstParagraph(fallback="starts with a shortcode")
    )


def test_page_description_resolves_shortcodes(shortcodes: Shortcodes):
    body = "Version {{< var version >}} " + TAIL + "\n"
    assert page_description(YamlMapping(), body, None, shortcodes=shortcodes) == (
        "Version 1.1 " + TAIL
    )


def test_page_description_keeps_an_escaped_shortcode_literal(shortcodes: Shortcodes):
    # Quarto runs shortcodes in `description-meta`, so a literal one stays escaped
    body = "Write {{{< var my_version >}}} " + TAIL + "\n"
    assert page_description(YamlMapping(), body, None, shortcodes=shortcodes) == (
        "Write {{{< var my_version >}}} " + TAIL
    )


def test_page_description_leaves_an_authored_description(shortcodes: Shortcodes):
    front_matter = YamlMapping({"description": "Version {{< var version >}}"})
    body = "Version {{< var version >}} " + TAIL + "\n"
    assert page_description(front_matter, body, "Site default", shortcodes=shortcodes) is None


def test_shortcodes_ignore_an_invalid_variables_file(tmp_path: Path):
    (tmp_path / "_variables.yml").write_text("version: [\n")
    shortcodes = Shortcodes.make(tmp_path, {})
    assert first_paragraph("Version {{< var version >}} " + TAIL, shortcodes=shortcodes).text == (
        "Version " + TAIL
    )
