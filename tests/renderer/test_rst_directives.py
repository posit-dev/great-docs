import griffe as gf
import pytest

from great_docs._apiref import FunctionRenderer, content
from great_docs._builtin.directives._rst_directives import (
    add_rst_directives,
    convert_rst_directives,
)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("note", "::: {.callout-note}\nBody.\n:::"),
        ("warning", "::: {.callout-warning}\nBody.\n:::"),
        ("caution", "::: {.callout-caution}\nBody.\n:::"),
        ("danger", "::: {.callout-important}\nBody.\n:::"),
        ("important", "::: {.callout-important}\nBody.\n:::"),
        ("tip", "::: {.callout-tip}\nBody.\n:::"),
        ("hint", "::: {.callout-tip}\nBody.\n:::"),
        (
            "versionadded",
            '::: {.callout-note title="Added in version 2.0"}\nBody.\n:::',
        ),
        (
            "versionchanged",
            '::: {.callout-note title="Changed in version 2.0"}\nBody.\n:::',
        ),
        (
            "deprecated",
            '::: {.callout-warning title="Deprecated since version 2.0"}\nBody.\n:::',
        ),
    ],
)
def test_callout_directives_render_inline_bodies(name: str, expected: str):
    inline = "2.0 Body." if name.startswith("version") or name == "deprecated" else "Body."

    assert convert_rst_directives(f".. {name}:: {inline}") == expected


def test_math_directive_renders_display_math():
    assert convert_rst_directives(".. math::\n\n    x^2") == "$$\nx^2\n$$"


def test_seealso_directive_renders_a_numpy_section():
    assert convert_rst_directives(".. seealso:: other : Related") == (
        "See Also\n--------\nother : Related"
    )


def test_todo_directive_renders_a_titled_note():
    assert convert_rst_directives(".. todo:: Follow up") == (
        '::: {.callout-note title="Todo"}\nFollow up\n:::'
    )


def test_directive_bodies_preserve_indented_markdown_and_paragraphs():
    text = ".. note:: Intro.\n\n    **First paragraph.**\n\n    Second paragraph."

    assert convert_rst_directives(text) == (
        "::: {.callout-note}\nIntro.\n**First paragraph.**\n\nSecond paragraph.\n:::"
    )


def test_inline_directive_body_accepts_an_indented_continuation():
    text = ".. warning:: Important.\n\n    More detail."

    assert convert_rst_directives(text) == ("::: {.callout-warning}\nImportant.\nMore detail.\n:::")


def test_bare_directive_at_end_renders_an_empty_callout():
    assert convert_rst_directives(".. note::") == "::: {.callout-note}\n\n:::"


def test_directive_followed_by_dedented_prose_is_unchanged():
    text = ".. note::\nNot an indented body."

    assert convert_rst_directives(text) == text


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_rst_directives_inside_fences_remain_literal(fence: str):
    text = f"{fence}\n.. note:: keep me\n{fence}"

    assert convert_rst_directives(text) == text


def test_rst_directive_after_a_fence_is_converted():
    text = "```\n.. note:: keep me\n```\n.. warning:: Real warning."

    assert convert_rst_directives(text) == (
        "```\n.. note:: keep me\n```\n::: {.callout-warning}\nReal warning.\n:::"
    )


def test_rst_directive_in_a_doctest_example_remains_literal():
    text = '>>> print(".. note:: hi")\n.. note:: hi'

    assert convert_rst_directives(text) == text


def test_rst_directive_after_prose_opening_with_an_ellipsis_is_converted():
    text = "Wait for it\n... and more.\n.. note:: Real note."

    assert convert_rst_directives(text) == (
        "Wait for it\n... and more.\n::: {.callout-note}\nReal note.\n:::"
    )


def test_rst_directive_in_a_literal_block_remains_literal():
    text = "Example::\n\n    .. note:: keep me\n\nAfter."

    assert convert_rst_directives(text) == text


def test_version_directive_splits_its_version_from_description():
    text = ".. versionadded:: 2.0\n\n    Use the new API."

    assert convert_rst_directives(text) == (
        '::: {.callout-note title="Added in version 2.0"}\nUse the new API.\n:::'
    )


def test_adjacent_and_mixed_directives_keep_their_positions():
    text = ".. note:: First.\n%tip Canonical.\n.. seealso:: second : Related"

    assert convert_rst_directives(text) == (
        "::: {.callout-note}\nFirst.\n:::\n%tip Canonical.\nSee Also\n--------\nsecond : Related"
    )


@pytest.mark.parametrize(
    "text",
    [
        ".. unknown:: Keep this.",
        ".. note: Missing a colon.",
    ],
)
def test_unsupported_or_malformed_directives_are_unchanged(text: str):
    assert convert_rst_directives(text) == text


def test_handler_replaces_value_without_touching_cached_parsed_docstring(
    monkeypatch: pytest.MonkeyPatch,
):
    function = gf.Function("process")
    function.docstring = gf.Docstring(
        "Summary.\n\n.. note:: Be careful.",
        parent=function,
        parser="sphinx",
    )
    sentinel = object()
    function.docstring.__dict__["parsed"] = sentinel

    def fail_if_read(_docstring: gf.Docstring) -> list[gf.DocstringSection]:
        raise AssertionError("handler read docstring.parsed")

    monkeypatch.setattr(gf.Docstring, "parsed", property(fail_if_read))

    result = add_rst_directives(function)

    assert result is function
    assert function.docstring is not None
    assert function.docstring.value == "Summary.\n\n::: {.callout-note}\nBe careful.\n:::"
    assert function.docstring.__dict__["parsed"] is sentinel


def test_add_rst_directives_passes_through_an_object_without_a_docstring():
    function = gf.Function("process")

    assert add_rst_directives(function) is function
    assert function.docstring is None


def test_add_rst_directives_passes_through_an_irrelevant_docstring():
    function = gf.Function("process")
    docstring = gf.Docstring("Summary.", parent=function)
    function.docstring = docstring

    assert add_rst_directives(function) is function
    assert function.docstring is docstring
    assert function.docstring.value == "Summary."


def test_add_rst_directives_converts_callouts_in_numpy_docstrings():
    function = gf.Function("process")
    function.docstring = gf.Docstring(
        "Summary.\n\n.. note:: Be careful.",
        parent=function,
        parser="numpy",
    )

    add_rst_directives(function)

    assert function.docstring.value == "Summary.\n\n::: {.callout-note}\nBe careful.\n:::"


@pytest.mark.parametrize("parser", ["numpy", "google"])
@pytest.mark.parametrize("directive", ["seealso", "todo"])
def test_add_rst_directives_leaves_sphinx_only_directives_in_compatible_docstrings(
    parser: str,
    directive: str,
):
    source = f"Summary.\n\n.. {directive}:: content"
    function = gf.Function("process")
    function.docstring = gf.Docstring(source, parent=function, parser=parser)

    add_rst_directives(function)

    assert function.docstring.value == source


@pytest.mark.parametrize("parser", ["numpy", "google"])
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (".. math:: O(n)", "$$\nO(n)\n$$"),
        (".. code-block:: python\n\n    x = 1", "```python\nx = 1\n```"),
    ],
)
def test_add_rst_directives_converts_math_and_code_in_compatible_docstrings(
    parser: str, source: str, expected: str
):
    function = gf.Function("process")
    function.docstring = gf.Docstring(f"Summary.\n\n{source}", parent=function, parser=parser)

    add_rst_directives(function)

    assert function.docstring.value == f"Summary.\n\n{expected}"


def test_code_block_directive_renders_a_fenced_block():
    text = ".. code-block:: python\n\n    import holidays\n\n    h = 1\n\nAfter."

    assert convert_rst_directives(text) == ("```python\nimport holidays\n\nh = 1\n```\n\nAfter.")


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            ".. code-block:: python\n    :linenos:\n    :caption: Example\n\n    x = 1\n\n    y = 2",
            "```python\nx = 1\n\ny = 2\n```",
        ),
        (
            ".. code-block:: python\n    :emphasize-lines: 1,\n        3\n\n    x = 1\n\n    y = 2",
            "```python\nx = 1\n\ny = 2\n```",
        ),
        (".. math::\n   :label: euler\n\n   e^x", "$$\ne^x\n$$"),
        (".. math:: e^x\n   :label: euler", "$$\ne^x\n$$"),
        (".. note::\n    :class: dropdown\n\n    Body.", "::: {.callout-note}\nBody.\n:::"),
    ],
)
def test_directive_options_are_not_part_of_the_content(source: str, expected: str):
    assert convert_rst_directives(source) == expected


@pytest.mark.parametrize(
    "line", [":func:`run` is slow.", ":param x: A field.", "Text.\n    :linenos: is an option."]
)
def test_directive_body_keeps_lines_that_are_not_options(line: str):
    expected = line.replace("\n    ", "\n")

    assert convert_rst_directives(f".. note::\n    {line}") == (
        f"::: {{.callout-note}}\n{expected}\n:::"
    )


def test_nested_directive_stays_inside_its_parameter_description():
    text = "x\n    Desc.\n\n    .. warning::\n        Careful.\n\n    .. math:: O(n)\ny\n    Other."

    assert convert_rst_directives(text) == (
        "x\n    Desc.\n\n    ::: {.callout-warning}\n    Careful.\n    :::\n\n"
        "    $$\n    O(n)\n    $$\ny\n    Other."
    )


def test_nested_directive_keeps_numpy_parameters_intact():
    function = gf.Function(
        "process", parameters=gf.Parameters(gf.Parameter("x"), gf.Parameter("y"))
    )
    function.docstring = gf.Docstring(
        "Summary.\n\nParameters\n----------\nx\n    Desc.\n\n    .. warning::\n"
        "        This is not a parameter.\ny\n    Other.",
        parent=function,
        parser="numpy",
    )

    add_rst_directives(function)

    params = function.docstring.parsed[1].value
    assert [param.name for param in params] == ["x", "y"]
    assert "::: {.callout-warning}" in params[0].description


def test_add_rst_directives_converts_callouts_in_google_docstrings():
    function = gf.Function("process")
    function.docstring = gf.Docstring(
        "Summary.\n\n.. note:: Be careful.",
        parent=function,
        parser="google",
    )

    add_rst_directives(function)

    assert function.docstring.value == "Summary.\n\n::: {.callout-note}\nBe careful.\n:::"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            ".. warning:: Be careful.",
            "::: {.callout-warning}\nBe careful.\n:::",
        ),
        (
            ".. todo:: Follow up.",
            '::: {.callout-note title="Todo"}\nFollow up.\n:::',
        ),
        (
            ".. math:: x^2",
            "$$\nx^2\n$$",
        ),
        (
            ".. seealso:: first : First reference, second : Second reference",
            "first",
        ),
    ],
)
def test_first_line_rst_directive_is_rendered_in_the_docstring_body(
    source: str,
    expected: str,
):
    function = gf.Function("process")
    function.docstring = gf.Docstring(
        source,
        parent=function,
        parser="sphinx",
    )
    add_rst_directives(function)

    renderer = FunctionRenderer(content.Doc.from_griffe(function.name, function))

    assert renderer.docstring_subject is None
    body = str(renderer.render_body())
    assert expected in body
    if source.startswith(".. seealso::"):
        assert "second" in body
