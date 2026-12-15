"""Tests for the links on the names in parameter, return and attribute types."""

from __future__ import annotations

import textwrap
from pathlib import Path

import griffe as gf
import pytest

from great_docs._apiref._format import type_link
from great_docs._apiref._settings import Settings
from great_docs._apiref._tools import _render
from great_docs._apiref.api_reference import APIReference
from great_docs._apiref.spec import ReferenceSpec
from great_docs._reference.block import configure
from great_docs.config import ConfigError
from tests.support import reference_from_options, write_config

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


def test_the_setting_off_writes_types_as_text():
    files = {"__init__.py": MODELS + "\n\n" + OPS.replace("from .models import Model\n", "")}
    with gf.temporary_visited_package("tlpkg", files) as package:
        qmd = _render(package["fit"], Settings(type_links=False))
    assert "gd-type-link" not in qmd
    assert _annotation(qmd, "model") == "[Model]{.doc-parameter-annotation}"


@pytest.mark.parametrize("value", [None, "true", 0, []])
def test_type_links_requires_a_boolean(tmp_path: Path, value: object) -> None:
    with pytest.raises(ConfigError, match=r"reference\.type_links must be true or false"):
        write_config(tmp_path, {"reference": {"type_links": value}})
    with pytest.raises(ValueError, match="type_links.*must be true or false"):
        reference_from_options({"package": "tlpkg", "type_links": value})


@pytest.mark.parametrize("enabled", [True, False, None])
def test_type_links_setting_reaches_the_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: bool | None
) -> None:
    package = tmp_path / "tlsite"
    package.mkdir()
    (package / "__init__.py").write_text(
        "from .models import Model\nfrom .ops import fit\n\n__all__ = ['Model', 'fit']\n",
        encoding="utf-8",
    )
    (package / "models.py").write_text(MODELS, encoding="utf-8")
    (package / "ops.py").write_text(OPS, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.chdir(tmp_path)

    reference = {} if enabled is None else {"type_links": enabled}
    config = write_config(tmp_path, {"reference": reference})
    specification = ReferenceSpec("tlsite", config.reference)
    quarto = {}
    configure(config, quarto, specification)
    linked = enabled is not False
    assert ("type_links" in quarto["api-reference"]) is not linked
    APIReference(config, specification).build()

    page = (tmp_path / "reference/fit.qmd").read_text(encoding="utf-8")
    assert ("[Model](`tlsite.models.Model`){.gd-type-link}" in page) is linked
