"""Tests for the mode `dark-mode-toggle.js` gives a page, run with Node in a stub page."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "great_docs" / "assets" / "dark-mode-toggle.js"
HARNESS = ROOT / "tests" / "js" / "dark_mode_toggle_harness.js"


def _page(**options: Any) -> dict[str, Any]:
    completed = subprocess.run(
        ["node", str(HARNESS), str(SCRIPT), json.dumps(options)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


@pytest.mark.parametrize("clicks, mode", [(1, "dark"), (2, "light")])
def test_toggle_switches_quarto_to_the_theme_for_the_new_mode(clicks: int, mode: str):
    page = _page(quarto=["light", "dark"], clicks=clicks)
    assert page["body"] == mode
    assert page["quarto"] == mode


def test_stored_dark_preference_switches_quarto_on_load():
    page = _page(quarto=["light", "dark"], stored="dark")
    assert page == {"body": "dark", "quarto": "dark", "quartoSwitches": 1}


def test_quarto_already_in_the_visitors_mode_is_left_alone():
    page = _page(quarto=["dark", "light"], systemDark=True)
    assert page == {"body": "dark", "quarto": "dark", "quartoSwitches": 0}


def test_dark_first_theme_switches_quarto_to_light():
    page = _page(quarto=["dark", "light"], clicks=1, systemDark=True)
    assert page == {"body": "light", "quarto": "light", "quartoSwitches": 1}


def test_single_mode_theme_switches_only_the_page():
    page = _page(clicks=1)
    assert page == {"body": "dark", "quarto": None, "quartoSwitches": 0}
