"""Tests for the messages of the table shortcodes, run with Pandoc's Lua."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXTENSIONS = ROOT / "great_docs" / "assets" / "_extensions"


def _shortcode(tmp_path: Path, name: str, **kwargs: str) -> tuple[str, str]:
    """Call a table shortcode as Quarto would, and return its HTML and the messages"""
    if shutil.which("pandoc"):
        pandoc = ["pandoc"]
    elif shutil.which("quarto"):
        pandoc = ["quarto", "pandoc"]
    else:
        pytest.skip("pandoc not available")
    options = ", ".join(f"{key} = {json.dumps(value)}" for key, value in kwargs.items())
    script = tmp_path / "call.lua"
    _ = script.write_text(
        f"""
quarto = {{ log = {{ warning = function(message) io.stderr:write("(W) " .. message) end }} }}
local shortcodes = dofile({json.dumps(str(EXTENSIONS / name / f"{name}.lua"))})
io.write(shortcodes["{name}"]({{}}, {{ {options} }}).text)
""",
        encoding="utf-8",
    )
    path = os.pathsep.join([str(Path(sys.executable).parent), os.environ["PATH"]])
    result = subprocess.run(
        [*pandoc, "lua", str(script)],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PATH": path, "PYTHONPATH": str(ROOT)},
    )
    return result.stdout, result.stderr


def test_python_warnings_stay_out_of_the_page(tmp_path: Path):
    csv = tmp_path / "large.csv"
    _ = csv.write_text("a\n" + "1\n" * 10_001)
    html, messages = _shortcode(tmp_path, "tbl-explorer", file=str(csv))

    assert html.startswith('<div id="gd-tbl-')
    assert messages.startswith("(W) [tbl-explorer] tbl_explorer() is embedding 10,001 rows")
    assert messages.count("\n") == 1


@pytest.mark.parametrize("name", ["tbl-explorer", "tbl-preview"])
def test_errors_are_reported(tmp_path: Path, name: str):
    csv = tmp_path / "small.csv"
    _ = csv.write_text("a\n1\n")
    html, messages = _shortcode(tmp_path, name, file=str(csv), columns="b")

    error = "ValueError: Column 'b' not found. Available: ['a']"
    assert html == f"<!-- {name} shortcode error: {error} -->"
    assert messages == f"(W) [{name}] {error}"
