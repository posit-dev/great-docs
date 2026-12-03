"""
Tests for the user's Quarto extensions beside the configuration
"""

from __future__ import annotations

from pathlib import Path

import pytest

from great_docs import GreatDocs
from great_docs._build import outputs
from great_docs._website import quarto_extensions

_SHORTCODE = "return {\n  mything = function() return pandoc.Str('expanded') end\n}\n"


def _docs_project(root: Path, extensions: dict[str, str]) -> GreatDocs:
    """
    Create a project whose configuration is in `docs/`, with files under `docs/_extensions/`
    """
    (root / "pyproject.toml").write_text("[project]\nname = 'pkg'\n", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "great-docs.yml").write_text("", encoding="utf-8")
    for name, text in extensions.items():
        path = root / "docs" / "_extensions" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return GreatDocs(project_path=str(root))


def test_user_extensions_merge_beside_the_bundled_ones(tmp_path: Path):
    docs = _docs_project(
        tmp_path,
        {
            "myorg/mything/_extension.yml": "contributes:\n  shortcodes:\n    - mything.lua\n",
            "myorg/mything/mything.lua": _SHORTCODE,
            "solo/_extension.yaml": "contributes:\n  filters:\n    - solo.lua\n",
            "solo/solo.lua": "",
        },
    )
    docs.layout.build_dir.mkdir(parents=True)

    quarto_extensions.copy(docs.layout)

    extensions = docs.layout.build_dir / "_extensions"
    assert (extensions / "myorg" / "mything" / "mything.lua").read_text() == _SHORTCODE
    assert (extensions / "solo" / "solo.lua").is_file()
    assert (extensions / "interlinks" / "_extension.yml").is_file()


@pytest.mark.parametrize(
    ("extension", "clash"),
    [
        ("interlinks/_extension.yml", "_extensions/interlinks/"),
        ("myorg/interlinks/_extension.yml", "_extensions/myorg/interlinks/"),
        # Merged into the bundled extension's directory, the organisation's extensions
        # would sit inside an extension, where Quarto never looks.
        ("icon/mything/_extension.yml", "_extensions/icon/"),
    ],
)
def test_an_extension_named_like_a_bundled_one_is_rejected(
    tmp_path: Path, extension: str, clash: str
):
    docs = _docs_project(tmp_path, {extension: ""})
    bundled = clash.rstrip("/").rsplit("/", 1)[-1]

    with pytest.raises(ValueError) as error:
        outputs.validate(docs._config, docs.layout)

    message = str(error.value)
    assert f"`{clash}` beside great-docs.yml" in message
    assert f"`_extensions/{bundled}/`" in message
