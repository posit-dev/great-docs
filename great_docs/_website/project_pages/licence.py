"""
A page showing the project's `LICENSE` file
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..._translations import translate
from .. import page_dates
from ..spdx import BADGE_TOOLTIP_KEYS, build_license_features_html, get_license_info

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from ..._project.layout import Layout
    from ...config import Config

__all__ = ["FILENAME", "SOURCE_FILENAME", "write_page"]

FILENAME = "license.qmd"
SOURCE_FILENAME = "LICENSE"


def write_page(
    config: Config,
    layout: Layout,
    licence_id: str,
    authors: list[dict[str, Any]],
    *,
    report: Callable[[str], None],
) -> Path | None:
    """
    Write the licence page from the project's `LICENSE` file

    The page shows the file's text verbatim. For a known SPDX licence, a section listing
    its permissions, conditions and limitations precedes the text.

    Parameters
    ----------
    config
        The Great Docs configuration.
    layout
        The package root to read `LICENSE` from and the build directory to write
        `license.qmd` into.
    licence_id
        The project's licence identifier, or `""` if it declares none.
    authors
        The configured authors, with local portrait paths replaced by site URLs.
    report
        A callback that receives the line announcing the written page.

    Returns
    -------
    :
        The written page, or `None` when disabled or missing `LICENSE`.
    """
    source = layout.package_root / SOURCE_FILENAME
    if not config.show_licence or not source.is_file():
        return None

    licence_text = source.read_text(encoding="utf-8")

    features_block = ""
    licence_info = get_license_info(licence_id) if licence_id else None
    if licence_info is not None:
        lang = config.lang
        features_html = build_license_features_html(
            licence_info,
            features_label=translate("license_features", lang),
            permissions_label=translate("license_permissions", lang),
            conditions_label=translate("license_conditions", lang),
            limitations_label=translate("license_limitations", lang),
            tooltips={label: translate(key, lang) for label, key in BADGE_TOOLTIP_KEYS.items()},
        )
        # Raw blocks make Quarto pass the HTML through unchanged
        if features_html:
            features_block = "```{=html}\n" + features_html + "\n```\n\n"

    content = f"""---
title: "License"
toc: false
sidebar: false
page-layout: full
body-classes: "gd-license-page"
anchor-sections: false
---

{features_block}```{{=html}}
<pre class="gd-skills-raw">
```

````markdown
{licence_text}
````

```{{=html}}
</pre>
```
"""
    path = layout.build_dir / FILENAME
    _ = path.write_text(page_dates.add_to_page(content, source, config, authors), encoding="utf-8")
    report(f"Created {path}")
    return path
