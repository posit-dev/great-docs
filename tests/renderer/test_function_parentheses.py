"""
Tests for the `add_function_parentheses` switches that rendered pages read

Headings and summary rows each have their own switch, so turning one off leaves the
other, and the Usage line, unchanged.
"""

from __future__ import annotations

import textwrap

import griffe as gf
import pytest

from great_docs._apiref._settings import FunctionParentheses, Settings
from great_docs._apiref._tools import _render

SOURCE = '''
class Widget:
    """A widget."""

    def resize(self, n):
        """Resize it."""

def load_data():
    """Load data."""
'''


def _rendered(name: str, parentheses: FunctionParentheses) -> str:
    """Render a named object of the test package with the given parentheses switches"""
    settings = Settings(add_function_parentheses=parentheses)
    with gf.temporary_visited_package(
        "package", {"__init__.py": textwrap.dedent(SOURCE)}
    ) as package:
        return _render(package[name], settings)


@pytest.mark.parametrize(
    ("headings", "title"),
    [(True, "# [load_data()]{"), (False, "# [load_data]{")],
)
def test_headings_switch_sets_a_function_page_title(headings: bool, title: str):
    qmd = _rendered("load_data", FunctionParentheses(headings=headings))

    assert qmd.startswith(title)
    assert "load_data()\n```" in qmd


def test_headings_switch_leaves_summary_rows_alone():
    qmd = _rendered("Widget", FunctionParentheses(headings=False))

    assert "### [resize]{" in qmd
    assert "| [resize()](#resize){" in qmd
    assert "# [Widget]{" in qmd


def test_summary_rows_switch_leaves_headings_alone():
    qmd = _rendered("Widget", FunctionParentheses(summary_rows=False))

    assert "| [resize](#resize){" in qmd
    assert "### [resize()]{" in qmd
