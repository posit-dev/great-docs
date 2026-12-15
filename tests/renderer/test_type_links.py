"""Tests for the links on the names in parameter, return and attribute types."""

from __future__ import annotations

import textwrap

import griffe as gf
import pytest

from great_docs._apiref._format import type_link
from great_docs._apiref._settings import Settings
from great_docs._apiref._tools import _render

MODELS = '''\
class Model:
    """A model."""
'''

OPS = '''\
import pathlib
from typing import Optional

import pandas as pd

from .models import Model


def fit(model: Model, data: pd.DataFrame | None, paths: list[pathlib.Path], n: Optional[int]) -> dict[str, Model]:
    """
    Fit a model.

    Parameters
    ----------
    model
        The model.
    data
        The data.
    paths
        The paths.
    n
        The count.

    Returns
    -------
    :
        The fitted models.
    """
'''


def _render_fit() -> str:
    """Render `fit`, which takes the re-exported `Model` and types from other packages"""
    files = {
        "__init__.py": "from .models import Model\nfrom .ops import fit\n",
        "models.py": MODELS,
        "ops.py": OPS,
    }
    with gf.temporary_visited_package("tlpkg", files) as package:
        return _render(package["ops.fit"], Settings())


def _annotation(qmd: str, parameter: str) -> str:
    """Return the annotation span of a parameter's term"""
    line = next(
        line for line in qmd.splitlines() if f"[{parameter}]{{.doc-parameter-name}}" in line
    )
    return line.split("{.doc-parameter-annotation-sep} ", 1)[1].split("</code>", 1)[0]


def test_a_class_links_to_its_canonical_path():
    annotation = _annotation(_render_fit(), "model")
    assert annotation == "[[Model](`tlpkg.models.Model`){.gd-type-link}]{.doc-parameter-annotation}"


def test_a_dotted_name_through_a_module_alias_is_one_link():
    annotation = _annotation(_render_fit(), "data")
    assert "[pd.DataFrame](`pandas.DataFrame`){.gd-type-link} | None" in annotation


def test_each_name_in_a_subscript_links():
    qmd = _render_fit()
    assert (
        "[list](`list`){.gd-type-link}[[pathlib.Path](`pathlib.Path`){.gd-type-link}]"
        in _annotation(qmd, "paths")
    )
    assert (
        "[Optional](`typing.Optional`){.gd-type-link}[[int](`int`){.gd-type-link}]"
        in _annotation(qmd, "n")
    )


def test_the_return_type_links():
    qmd = _render_fit()
    assert (
        "[dict](`dict`){.gd-type-link}[[str](`str`){.gd-type-link},"
        " [Model](`tlpkg.models.Model`){.gd-type-link}]"
    ) in qmd


def test_the_signature_stays_unlinked():
    qmd = _render_fit()
    signature = qmd.split("```pythonsignature", 1)[1].split("```", 1)[0]
    assert "gd-type-link" not in signature


def test_a_type_parameter_stays_text():
    assert type_link("T", "package.Alias[T]") == "T"


def test_type_links_escape_names_for_quarto_2(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GREAT_DOCS_QUARTO", "q2")
    from great_docs._apiref._tools import render_code_variable

    source = '''
        class _Base:
            """A base."""

        def f(x: list[_Base]):
            """
            Do a thing.

            Parameters
            ----------
            x
                The things.
            """
    '''
    qmd = render_code_variable(textwrap.dedent(source), "f")
    assert "[list](`list`){.gd-type-link}\\[[\\_Base](`package._Base`){.gd-type-link}\\]" in qmd
