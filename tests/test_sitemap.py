from pathlib import Path

import pytest

from great_docs._website.seo import sitemap
from tests.support import write_config


@pytest.mark.parametrize("output", ["_reference", "_pkg/_reference", "pkg/_reference"])
def test_sitemap_includes_reference_at_its_configured_address(tmp_path: Path, output: str) -> None:
    config = write_config(tmp_path, f"reference: {{output: {output}}}\n")
    site = tmp_path / "_site"
    for relative in (f"{output}/index.html", f"{output}/example.html", "_private/hidden.html"):
        path = site / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("<html><head></head></html>")

    sitemap.write(site, config, "https://example.com/", report=print)

    xml = (site / "sitemap.xml").read_text()
    assert f"<loc>https://example.com/{output}/</loc>" in xml
    assert f"<loc>https://example.com/{output}/example.html</loc>" in xml
    assert "_private" not in xml
