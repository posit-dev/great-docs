"""Tests for annotation formatting."""

import html
import re
import shutil
import subprocess

import pytest

from great_docs._apiref._format import format_value, render_formatted_expr


class TestRenderFormattedExpr:
    """Verify render_formatted_expr produces plain text (no links)."""

    def _make_expr(self, code: str) -> "gf.Expr":
        """Create a griffe Expr from a type annotation string."""
        import griffe as gf

        with gf.temporary_visited_package(
            "pkg", {"__init__.py": f"x: {code}"}, docstring_parser="numpy"
        ) as m:
            return m["x"].annotation

    def test_no_links_in_long_annotation(self):
        """Long annotations must not contain InterLink markdown."""
        # Build a union type long enough to trigger ruff formatting (>79 chars)
        expr = self._make_expr("SomeVeryLongClassName | another_module.AnotherLongClass | None")
        result = render_formatted_expr(expr)

        # No markdown link syntax should appear
        assert "](" not in result
        assert "][" not in result

    def test_preserves_annotation_text(self):
        """The formatted output should contain the original type names."""
        expr = self._make_expr("dict[str, int] | None")
        result = render_formatted_expr(expr)

        assert "dict" in result
        assert "str" in result
        assert "int" in result
        assert "None" in result

    def test_no_trailing_break_in_short_annotation(self):
        """A short annotation must not pick up a trailing <br>."""
        expr = self._make_expr("dict[str, int]")
        result = render_formatted_expr(expr)

        assert not result.endswith("<br>")

    def test_no_trailing_break_in_wrapped_annotation(self):
        """A wrapped annotation keeps its internal <br>s but gains no trailing one."""
        from great_docs._apiref._format import HAS_RUFF

        if not HAS_RUFF:
            pytest.skip("ruff is required to wrap the annotation")

        # Long enough to exceed any plausible ruff line-length, so that ruff
        # puts one member per line
        members = ", ".join(f'"{c * 10}"' for c in "abcdefghijklmnop")
        expr = self._make_expr(f"Literal[{members}]")
        result = render_formatted_expr(expr)

        assert "<br>" in result
        assert not result.endswith("<br>")

    def test_whitespace_encoded(self):
        """Spaces and newlines should be encoded for HTML inline display."""
        from great_docs._apiref._format import pretty_code

        # pretty_code converts 4-space indents to &nbsp; and newlines to <br>
        result = pretty_code("(\n    Foo\n    | Bar\n)")

        assert "&nbsp;" in result
        assert "<br>" in result

    def test_tag_in_fstring_with_mixed_quotes(self, monkeypatch):
        """A tag must show as text even if the quotes around it don't pair up."""
        monkeypatch.delenv("GREAT_DOCS_QUARTO", raising=False)
        expr = self._make_expr("""f'''{name.replace("'", "")}<br>'''""")

        assert r"\<br\>" in render_formatted_expr(expr)


@pytest.mark.skipif(not shutil.which("quarto"), reason="needs quarto")
def test_values_show_as_written(monkeypatch: pytest.MonkeyPatch):
    """Pandoc must not read the text of a value as Markdown, HTML or smart punctuation."""
    import griffe as gf

    monkeypatch.delenv("GREAT_DOCS_QUARTO", raising=False)
    values = [
        r'"\n"',
        r'r"\d+\*"',
        '"*a* **b**"',
        '"_x_"',
        '"$x$"',
        '"~x~ ^2^"',
        '"<br>"',
        '"&amp;"',
        '"`x`"',
        '"[x]{.y}"',
        '"[a](b)"',
        '"@ref"',
        '"--flag"',
        '"..."',
        r"""'"\t"'""",
        r'("\n", "\t")',
    ]
    expressions = [
        "lambda x: x * 2 * 3",
        "[*a, *b]",
        "a[1](b)",
        "_x_",
    ]
    source = "\n".join(f"x{i} = {code}" for i, code in enumerate(expressions))
    with gf.temporary_visited_package("pkg", {"__init__.py": source}) as m:
        rendered = [render_formatted_expr(m[f"x{i}"].value) for i in range(len(expressions))]
    result = subprocess.run(
        ["quarto", "pandoc", "-f", "markdown", "-t", "html", "--wrap=none"],
        input="\n\n".join([format_value(value) for value in values] + rendered),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )

    paragraphs = re.findall(r"<p>(.*?)</p>", result.stdout, flags=re.DOTALL)
    assert [html.unescape(re.sub(r"<[^>]+>", "", p)) for p in paragraphs] == values + expressions


class TestCSSAnnotationHeight:
    """Verify the CSS source uses min-height for dt elements."""

    @pytest.fixture()
    def css_source(self):
        from pathlib import Path

        css_path = Path(__file__).resolve().parents[2] / "great_docs" / "assets" / "great-docs.scss"
        return css_path.read_text()

    def test_dt_uses_min_height(self, css_source):
        assert "min-height: 32px" in css_source

    def test_dt_no_fixed_height(self, css_source):
        # Ensure we didn't accidentally leave a fixed height on a dt rule. Other
        # rules, like the navbar logo's, may set a fixed 32px height.
        selector = ""
        for line in css_source.splitlines():
            stripped = line.strip()
            if stripped.endswith("{"):
                selector = stripped
            elif stripped == "height: 32px;" and re.search(r"(?<![\w-])dt\b", selector):
                pytest.fail(f"Found fixed 'height: 32px' in {selector!r} — should be 'min-height'")

    def test_only_a_code_chip_is_pulled_left(self, css_source):
        # A negative margin on every `dt` moved See Also links and plain terms left of
        # their heading. Only the padded code chip of a docstring term should move.
        rule = re.search(r"(?m)^dt \{(.*?)\}", css_source, re.DOTALL)

        assert rule is not None
        assert "margin-left" not in rule.group(1)
        assert re.search(r"\} dt > code \{\s*margin-left: -0\.25rem;", css_source)
