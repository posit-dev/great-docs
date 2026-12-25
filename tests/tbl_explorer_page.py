"""
Run `tbl-explorer.js` with Node on a stub table

See `tests/js/tbl_explorer_harness.js` for the options and the report.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from great_docs import tbl_explorer

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "great_docs" / "assets" / "tbl-explorer.js"
HARNESS = ROOT / "tests" / "js" / "tbl_explorer_harness.js"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def explore(table: Any, **options: Any) -> dict[str, Any]:
    """
    Show a table in the explorer, then filter and sort it

    Parameters
    ----------
    table
        The data for `tbl_explorer()`.
    **options
        The harness options `contains` and `sort`.

    Returns
    -------
    :
        What the harness observed.
    """
    html = tbl_explorer(table).as_html()
    match = re.search(r'<script type="application/json"[^>]*>(.*?)</script>', html, re.DOTALL)
    assert match is not None
    completed = subprocess.run(
        ["node", str(HARNESS), str(SCRIPT), json.dumps({"data": match[1], **options})],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)
