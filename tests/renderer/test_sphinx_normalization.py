import griffe as gf
import pytest

from great_docs._builtin.normalization._sphinx import (
    _CALLABLE_RST_ROLES,
    _SPHINX_ROLE_NAMES,
    _convert_rst_grid_tables,
    _convert_rst_simple_tables,
    _smart_dedent,
    convert_rst_links,
    normalize_rst_inline_markup,
    normalize_sphinx_markup,
)

_SPHINX_ROLE_NAMES = tuple(_SPHINX_ROLE_NAMES.split("|"))


def _function(text: str, parser: str) -> gf.Function:
    """Build a function with a docstring parsed in the selected style"""
    obj = gf.Function("process")
    obj.docstring = gf.Docstring("", parent=obj, parser=parser)
    obj.docstring.value = text
    return obj


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("Use :func:`run`.", "Use `run()`."),
        ("The value is :math:`x^2`.", "The value is $x^2$."),
        (
            "Example::\n\n    value = 1",
            "Example:\n\n```python\nvalue = 1\n```",
        ),
        (
            "=====  =====\nA      B\n=====  =====\n1      2\n=====  =====",
            "| A | B |",
        ),
        (
            "+------+------+\n| A    | B    |\n+======+======+\n| 1    | 2    |\n+------+------+",
            "| A | B |",
        ),
    ],
)
def test_sphinx_markup_is_normalized(source: str, expected: str):
    obj = _function(source, "sphinx")

    result = normalize_sphinx_markup(obj)

    assert result is obj
    assert expected in obj.docstring.value


def test_literal_block_continues_after_blank_lines():
    obj = _function(
        "Example::\n\n    a = 1\n\n    if a:\n        b = 2\n\n\n    c = 3\n\nDone.", "sphinx"
    )

    normalize_sphinx_markup(obj)

    assert obj.docstring.value == (
        "Example:\n\n```python\na = 1\n\nif a:\n    b = 2\n\n\nc = 3\n```\n\nDone."
    )


def test_literal_block_ends_at_less_indented_text():
    obj = _function(
        ":param x: Example::\n\n        a = 1\n\n        b = 2\n\n    More about it.", "sphinx"
    )

    normalize_sphinx_markup(obj)

    assert obj.docstring.value == (
        ":param x: Example:\n\n```python\na = 1\n\nb = 2\n```\n\n    More about it."
    )


@pytest.mark.parametrize("parser", ["numpy", "google"])
def test_sphinx_markup_is_unchanged_for_other_parsers(parser: str):
    source = "Use :func:`run` with :math:`x^2`."
    obj = _function(source, parser)

    normalize_sphinx_markup(obj)

    assert obj.docstring.value == source


def test_sphinx_normalization_repairs_inconsistent_indentation():
    obj = _function("    First line.\n  Second line.\n    Third line.", "sphinx")

    normalize_sphinx_markup(obj)

    assert obj.docstring.value == "First line.\nSecond line.\nThird line."


@pytest.mark.parametrize(
    "source",
    [
        "```{python}\n#| eval: false\nprint('hi')\n```",
        "```python\nvalue = 1\n```",
    ],
)
def test_sphinx_normalization_preserves_existing_code_fences(source: str):
    obj = _function(source, "sphinx")

    normalize_sphinx_markup(obj)

    assert obj.docstring.value == source


@pytest.mark.parametrize("role", _SPHINX_ROLE_NAMES)
@pytest.mark.parametrize("prefix", ["", "py:"])
def test_sphinx_role_converts_to_code_span(role: str, prefix: str):
    obj = _function(f"See :{prefix}{role}:`thing`.", "sphinx")

    normalize_sphinx_markup(obj)

    if role in _CALLABLE_RST_ROLES:
        assert obj.docstring.value == "See `thing()`."
    else:
        assert obj.docstring.value == "See `thing`."


@pytest.mark.parametrize("role", sorted(_CALLABLE_RST_ROLES))
def test_callable_role_does_not_double_parens(role: str):
    obj = _function(f"See :{role}:`thing()`.", "sphinx")

    normalize_sphinx_markup(obj)

    assert obj.docstring.value == "See `thing()`."


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("See :class:`~pkg.mod.Frame`.", "See `~~pkg.mod.Frame`."),
        ("See :py:meth:`~pkg.Frame.write`.", "See `~~pkg.Frame.write()`."),
        ("See :class:`the frame <pkg.Frame>`.", "See [the frame](`pkg.Frame`)."),
        ("See :func:`run <pkg.run>`.", "See [run](`pkg.run`)."),
        ("See :func:`run it\n<~pkg.run()>`.", "See [run it](`pkg.run`)."),
        ("See :meth:`~.Frame.write`.", "See `~~Frame.write()`."),
        ("See :class:`!pkg.Frame`.", "See `pkg.Frame`{.gd-no-link}."),
        ("See :meth:`!~pkg.Frame.write`.", "See `write()`{.gd-no-link}."),
        ("See :class:`the frame <!pkg.Frame>`.", "See the frame."),
    ],
)
@pytest.mark.parametrize("parser", ["sphinx", "numpy", "google"])
def test_sphinx_role_keeps_its_title_or_short_name(parser: str, source: str, expected: str):
    obj = _function(source, parser)

    normalize_rst_inline_markup(obj)
    normalize_sphinx_markup(obj)

    assert obj.docstring.value == expected


def test_non_role_text_is_unchanged():
    source = "This is regular text with `code`."
    obj = _function(source, "sphinx")

    normalize_sphinx_markup(obj)

    assert obj.docstring.value == source


def test_sphinx_normalization_registers_on_import():
    from great_docs.hooks import _object_resolved

    assert normalize_sphinx_markup in _object_resolved.REGISTRY
    assert normalize_rst_inline_markup in _object_resolved.REGISTRY


@pytest.mark.parametrize("parser", ["numpy", "google"])
def test_rst_inline_markup_is_converted_in_other_parsers(parser: str):
    obj = _function("Use :func:`run` with :math:`x^2` on `Polars <https://pola.rs>`_.", parser)

    normalize_rst_inline_markup(obj)

    assert obj.docstring.value == "Use `run()` with $x^2$ on [Polars](https://pola.rs)."


def test_rst_inline_markup_is_left_in_doctest_examples_and_code():
    source = ">>> f(':math:`x`')\n':math:`x`'\n\n```python\n:class:`x`\n```\n\nSee :class:`x`."
    obj = _function(source, "numpy")

    normalize_rst_inline_markup(obj)

    assert obj.docstring.value == source.replace("See :class:`x`", "See `x`")


def test_rst_inline_markup_leaves_sphinx_docstrings_to_sphinx_normalization():
    obj = _function("`Polars <https://pola.rs>`_", "sphinx")

    normalize_rst_inline_markup(obj)
    assert obj.docstring.value == "`Polars <https://pola.rs>`_"

    normalize_sphinx_markup(obj)
    assert obj.docstring.value == "[Polars](https://pola.rs)"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("See `Polars <https://pola.rs>`_.", "See [Polars](https://pola.rs)."),
        ("See `here\n<https://pola.rs/a_b>`__.", "See [here](https://pola.rs/a_b)."),
        ("See `<https://pola.rs>`_.", "See <https://pola.rs>."),
        (
            "Uses `Kleene logic`_.\n\n.. _Kleene logic: https://w.org/Three-valued_logic",
            "Uses [Kleene logic](https://w.org/Three-valued_logic).\n",
        ),
        (
            "Uses `kleene  Logic`_.\n\n.. _Kleene logic: https://w.org",
            "Uses [kleene Logic](https://w.org).\n",
        ),
        ("See `Polars <polars_>`_.\n.. _polars: https://pola.rs", "See [Polars](https://pola.rs)."),
        ("A `structured array`_ has no target.", "A structured array has no target."),
        ("Keep ``literal`_`` and `code`.", "Keep ``literal`_`` and `code`."),
        ("Keep `code`_name.", "Keep `code`_name."),
    ],
)
def test_rst_links_convert_to_markdown(source: str, expected: str):
    assert convert_rst_links(source) == expected


# ---------------------------------------------------------------------------
# Coverage: _smart_dedent with blank lines
# ---------------------------------------------------------------------------


def test_smart_dedent_preserves_blank_lines():
    """Blank lines in indented text are passed through unchanged."""
    text = "    First line.\n\n    Third line.\n"
    result = _smart_dedent(text)
    assert result == "First line.\n\nThird line.\n"


# ---------------------------------------------------------------------------
# Coverage: _convert_rst_simple_tables edge cases
# ---------------------------------------------------------------------------


def test_simple_table_two_separators_with_content():
    """Table with 2 separators and one row between them."""
    text = "=====  =====\nA      B\n=====  ====="
    result = _convert_rst_simple_tables(text)
    assert "| A | B |" in result
    assert "| --- | --- |" in result


def test_simple_table_single_separator_returns_unchanged():
    """Only 1 separator found → conversion fails, line preserved."""
    text = "=====  =====\nA      B\nC      D"
    result = _convert_rst_simple_tables(text)
    assert "=====  =====" in result
    assert "A      B" in result


def test_simple_table_adjacent_separators_no_content():
    """Two separators with nothing between → no header → returns None."""
    text = "=====  =====\n=====  ====="
    result = _convert_rst_simple_tables(text)
    assert "=====  =====" in result


# ---------------------------------------------------------------------------
# Coverage: _convert_rst_grid_tables edge cases
# ---------------------------------------------------------------------------


def test_grid_table_no_header_border():
    """No header border → first body row becomes header."""
    text = "+------+------+\n| A    | B    |\n| 1    | 2    |\n+------+------+"
    result = _convert_rst_grid_tables(text)
    assert "| A | B |" in result
    assert "| 1 | 2 |" in result


def test_grid_table_interrupted_by_non_table_line():
    """Non-matching line mid-collection triggers else-break."""
    text = "+------+------+\n| A    | B    |\nsomething else\n+------+------+"
    result = _convert_rst_grid_tables(text)
    assert "| A | B |" in result
    assert "something else" in result


def test_grid_table_header_border_but_no_header_rows():
    """Header border present but no rows before it → returns None."""
    text = "+------+------+\n+======+======+\n| 1    | 2    |\n+------+------+"
    result = _convert_rst_grid_tables(text)
    assert "+------+------+" in result
