"""
Remove copies of execution inputs from Quarto's generated site
"""

from __future__ import annotations

import filecmp
import json
from pathlib import Path
from typing import cast


def main() -> None:
    """
    Remove execution inputs that Quarto copied unchanged into the site

    If another render output occupies the same path, stop with the output intact.
    """
    script = Path(__file__).resolve()
    project = script.parent.parent
    site = project / "_site"
    paths = cast("list[str]", json.loads(script.with_suffix(".json").read_text(encoding="utf-8")))
    for name in paths:
        target = site / name
        if not target.exists() and not target.is_symlink():
            continue
        if target.resolve() != target or not filecmp.cmp(project / name, target, shallow=False):
            raise ValueError(f"Cannot omit {name}: a different output occupies its site path")
        target.unlink()


if __name__ == "__main__":
    main()
