import hashlib
import json
import shutil
from functools import partial
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch
from urllib.parse import quote, unquote, urlsplit

import pytest
from yaml12 import write_yaml

from great_docs import GreatDocs
from great_docs._build import content as content_steps
from great_docs._build import freeze, parallel_render, prepare
from great_docs._build.ownership import QUARTO_YML_HEADER
from great_docs._build.pipeline import Run
from great_docs._build.steps import Outcome
from great_docs._content import homepage as homepage_source
from great_docs._content import publish
from great_docs._content.pages import output_destination, section_destination
from great_docs._project.layout import Layout
from great_docs._versions.build import assemble_site, run_versioned_build
from great_docs._versions.model import VersionEntry, build_version_map, parse_versions_config
from tests.support import (
    custom_pages_step,
    discover_user_guide,
    make_run,
    prepare_build_directory,
    sections_step,
    user_guide_step,
)


@pytest.fixture(params=[".", "docs", "website"])
def source_project(tmp_path: Path, request: pytest.FixtureRequest) -> tuple[Path, Path]:
    root = tmp_path
    source = root / request.param
    source.mkdir(exist_ok=True)
    (root / "pyproject.toml").write_text('[project]\nname = "sample"\nversion = "1.0"\n')
    (source / "great-docs.yml").write_text("module: sample\n")
    return root, source


def make_docs(root: Path, source: Path) -> GreatDocs:
    return GreatDocs(str(root), config_path=str(source / "great-docs.yml"))


def rebase(gd: GreatDocs, content: str, source: Path, destination: Path) -> str:
    return publish.rebase_references(
        content,
        source,
        destination,
        layout=gd.layout,
        pages=content_steps.page_map(gd._config, gd.layout, discover_user_guide(gd)),
    )


def test_git_ref_does_not_rename_build(tmp_path: Path) -> None:
    config = tmp_path / "docs" / "great-docs.yml"
    config.parent.mkdir()
    config.write_text("display_name: Demo\n")
    layout = Layout.make(tmp_path, config)
    entry = VersionEntry(tag="1.5.0", label="1.5", git_ref="v1.5.0")
    assert layout.build_dir_for(entry.tag, "2.0.0") == tmp_path / "docs/_quarto/1.5.0"
    assert layout.build_dir_for("2.0.0", "2.0.0") == layout.build_dir


@pytest.mark.parametrize(
    "tag,segment",
    [
        ("v1.5.0", "1.5.0"),
        ("1.5.0", "1.5.0"),
        ("v1.5rc1", "1.5rc1"),
        ("version-next", "version-next"),
    ],
)
def test_layout_version_assembly(source_project: tuple[Path, Path], tag: str, segment: str) -> None:
    root, source = source_project
    layout = make_docs(root, source).layout
    versions = parse_versions_config(["2.0", tag])
    for entry in versions:
        build = layout.build_dir_for(entry.tag, "2.0")
        assert build.parent == layout.build_dir.parent
        (build / "_site").mkdir(parents=True)
        (build / "_quarto.yml").write_text(QUARTO_YML_HEADER)
        (build / "_site/index.html").write_text(entry.tag)
    assemble_site(layout.build_dir, versions, "2.0", layout.site_dir, layout=layout)
    assert (layout.site_dir / "index.html").read_text() == "2.0"
    assert (layout.site_dir / "v" / segment / "index.html").read_text() == tag
    assert (layout.build_dir_for(tag, "2.0") / "_site/index.html").read_text() == tag
    manifest = build_version_map(versions, {tag: ["index.html"]})
    assert manifest["versions"][1]["tag"] == tag
    assert manifest["versions"][1]["path_prefix"] == f"v/{segment}"
    if source != root:
        assemble_site(layout.build_dir, versions[:1], "2.0", layout.site_dir, layout=layout)
        assert not (layout.site_dir / "v").exists()


@pytest.mark.parametrize(
    "tags", [["v1.5.0", "1.5.0"], ["2.0", "v1.5.0", "1.5.0"], ["2.0", "release/1", "release-1"]]
)
@pytest.mark.parametrize("latest_only", [True, False])
def test_version_collisions_precede_output(
    source_project: tuple[Path, Path], tags: list[str], latest_only: bool
) -> None:
    root, source = source_project
    gd = make_docs(root, source)
    with pytest.raises(ValueError):
        run_versioned_build(
            gd.layout.build_dir,
            root,
            tags,
            latest_only=latest_only,
            layout=gd.layout,
            quarto_config={},
        )
    assert not gd.layout.build_dir.exists()
    assert not gd.layout.site_dir.exists()


@pytest.mark.parametrize("tag", [".", "..", "default"])
def test_unsafe_historical_build_names(source_project: tuple[Path, Path], tag: str) -> None:
    root, source = source_project
    if root == source:
        pytest.skip("Legacy sibling prefixes keep these names within the package")
    gd = make_docs(root, source)
    with pytest.raises(ValueError):
        run_versioned_build(
            gd.layout.build_dir,
            root,
            ["2.0", tag],
            latest_only=True,
            layout=gd.layout,
            quarto_config={},
        )
    assert not gd.layout.build_dir.parent.exists()


def cache_versions(gd: GreatDocs, caches: dict[str, dict[str, str]]) -> None:
    """
    Create versioned Quarto projects and their freeze caches

    Treat `2.0` as the latest version. Each version's mapping gives cache-relative
    paths and their file contents.
    """
    for tag, files in caches.items():
        build = gd.layout.build_dir_for(tag, "2.0")
        build.mkdir(parents=True)
        (build / "_quarto.yml").write_text(QUARTO_YML_HEADER)
        for name, content in files.items():
            cache = build / "_freeze" / name
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(content)


def restore_freeze(gd: GreatDocs, tag: str, monkeypatch: pytest.MonkeyPatch) -> Path:
    """
    Restore a version's freeze cache and return its directory

    Treat `2.0` as the latest version. Run the script from the version's Quarto
    project, matching Quarto's working directory for pre-render scripts.
    """
    import runpy

    build = gd.layout.build_dir_for(tag, "2.0")
    build.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(build)
    runpy.run_path(str(gd.assets_path / "restore-freeze.py"))
    return build / "_freeze"


def test_freeze_round_trip(source_project: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch):
    root, source = source_project
    gd = make_docs(root, source)
    cache_versions(
        gd,
        {
            "1.0": {"guide/old.json": "old", "guide/shared.json": "1.0"},
            "1.5": {"guide/shared.json": "1.5"},
            "2.0": {"guide/shared.json": "2.0"},
        },
    )
    assert freeze.save(gd.layout) == 4
    assert freeze.save(gd.layout) == 4
    assert (gd.layout.freeze_dir / "guide/shared.json").read_text() == "2.0"
    assert not (gd.layout.freeze_dir / "guide/old.json").exists()
    for tag in ("1.0", "1.5", "2.0"):
        restored = restore_freeze(gd, tag, monkeypatch)
        assert (restored / "guide/shared.json").read_text() == tag
        assert (restored / "guide/old.json").exists() == (tag == "1.0")
        assert not (restored / "_versions").exists()
    if root != source:
        assert not (root / "_freeze").exists()


@pytest.mark.skipif(shutil.which("quarto") is None, reason="Quarto is not installed")
def test_build_reuses_quarto_freeze_after_adding_and_changing_metadata(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    section = docs / "examples"
    section.mkdir(parents=True)
    (tmp_path / "README.md").write_text("# Freeze demo\n", encoding="utf-8")
    page = section / "example.qmd"
    front_matter = "---\ntitle: Example\n---\n"
    body = "Open the toolbox to see this executable example.\n"
    source = front_matter + "\n" + body + '\n```{python}\nraise RuntimeError("executed")\n```\n'
    page.write_text(source, encoding="utf-8")
    cache = docs / "_freeze/examples/example/execute-results/html.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(
        json.dumps(
            {
                "hash": hashlib.md5(source.encode(), usedforsecurity=False).hexdigest(),
                "result": {
                    "engine": "jupyter",
                    "markdown": front_matter + "\nCached example output.\n",
                    "supporting": [],
                    "filters": [],
                    "includes": {},
                },
            }
        ),
        encoding="utf-8",
    )

    settings = "freeze: auto\nsections:\n  - title: Examples\n    dir: examples\n"
    config = docs / "great-docs.yml"
    persisted = None
    for title in ("First site title", "Second site title"):
        config.write_text(settings + f"display_name: {title}\n", encoding="utf-8")
        gd = make_docs(tmp_path, docs)
        gd.build()
        rendered = (gd.layout.build_dir / "_site/examples/example.html").read_text(encoding="utf-8")
        assert "Cached example output." in rendered
        assert f'content="Example | {title}"' in rendered
        if persisted is None:
            persisted = cache.read_bytes()
        else:
            assert cache.read_bytes() == persisted


@pytest.mark.skipif(shutil.which("quarto") is None, reason="Quarto is not installed")
def test_build_preserves_files_declared_by_a_frozen_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docs = tmp_path / "docs"
    section = docs / "examples"
    section.mkdir(parents=True)
    (tmp_path / "README.md").write_text("# Freeze demo\n", encoding="utf-8")
    (docs / "great-docs.yml").write_text(
        "freeze: auto\nsections:\n  - title: Examples\n    dir: examples\n", encoding="utf-8"
    )
    (section / "index.qmd").write_text(
        "---\ntitle: Gallery\nlisting:\n  contents: example.qmd\n  type: grid\n---\n",
        encoding="utf-8",
    )
    page = section / "example.qmd"
    front_matter = "---\ntitle: Example\nimage: plot.svg\nresources: [generated.csv]\n---\n"
    page.write_text(
        front_matter
        + """
[Download the generated values](generated.csv).

```{python}
import os
from pathlib import Path

assert os.environ.get("FAIL_IF_EXECUTED") is None
Path("plot.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>')
Path("generated.csv").write_text("value\\n42\\n")
print("Cached example output.")
```
""",
        encoding="utf-8",
    )
    gd = make_docs(tmp_path, docs)
    output = gd.layout.build_dir / "_site/examples"
    gd.build()
    image = (output / "plot.svg").read_bytes()
    assert (output / "generated.csv").read_text(encoding="utf-8") == "value\n42\n"

    monkeypatch.setenv("FAIL_IF_EXECUTED", "1")
    gd.build()
    assert (output / "plot.svg").read_bytes() == image
    assert (output / "generated.csv").read_text(encoding="utf-8") == "value\n42\n"
    assert "Cached example output." in (output / "example.html").read_text(encoding="utf-8")

    (section / "generated.csv").write_text("value\n10\n", encoding="utf-8")
    gd.build()
    assert (output / "generated.csv").read_text(encoding="utf-8") == "value\n10\n"
    assert not list((docs / "_freeze").glob("_gd_resources/**/generated.csv"))

    monkeypatch.delenv("FAIL_IF_EXECUTED")
    page.write_text(front_matter + '\n```{python}\nprint("New output.")\n```\n', encoding="utf-8")
    gd.build()
    assert not (output / "plot.svg").exists()
    assert "New output." in (output / "example.html").read_text(encoding="utf-8")


def test_freeze_restore_without_own_cache(
    source_project: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    """
    Restore the latest version's cache when a historical version has no cache

    A historical version may have no separate cache after an upgrade or on its first build.
    """
    root, source = source_project
    gd = make_docs(root, source)
    cache_versions(gd, {"1.0": {"guide/shared.json": "1.0"}, "2.0": {"guide/shared.json": "2.0"}})
    _ = freeze.save(gd.layout)
    restored = restore_freeze(gd, "1.5", monkeypatch)
    assert (restored / "guide/shared.json").read_text() == "2.0"
    assert not (restored / "_versions").exists()


@pytest.mark.parametrize("symlink", [False, True])
def test_latest_collision_preserves_source(
    source_project: tuple[Path, Path], symlink: bool
) -> None:
    root, source = source_project
    gd = make_docs(root, source)
    original = source / "original"
    original.mkdir()
    (original / "keep.txt").write_text("keep")
    gd.layout.build_dir.parent.mkdir(parents=True, exist_ok=True)
    if symlink:
        gd.layout.build_dir.symlink_to(original, target_is_directory=True)
    else:
        gd.layout.build_dir.mkdir()
        (gd.layout.build_dir / "keep.txt").write_text("keep")
    with pytest.raises(ValueError):
        prepare_build_directory(gd, make_run(gd))
    assert (original / "keep.txt").read_text() == "keep"
    assert (gd.layout.build_dir / "keep.txt").read_text() == "keep"


def test_unowned_deployment_is_preserved(source_project: tuple[Path, Path]) -> None:
    root, source = source_project
    if root == source:
        pytest.skip("Legacy output belongs to its Quarto project")
    gd = make_docs(root, source)
    gd.layout.site_dir.mkdir()
    (gd.layout.site_dir / "keep.txt").write_text("keep")
    with pytest.raises(ValueError):
        assemble_site(gd.layout.build_dir, [], "", gd.layout.site_dir, layout=gd.layout)
    assert (gd.layout.site_dir / "keep.txt").read_text() == "keep"


def test_nonversion_assembly_and_uninstall(source_project: tuple[Path, Path]) -> None:
    root, source = source_project
    gd = make_docs(root, source)
    prepare_build_directory(gd, make_run(gd))
    local_site = gd.layout.build_dir / "_site"
    local_site.mkdir()
    (local_site / "index.html").write_text("home")
    assemble_site(gd.layout.build_dir, [], "", gd.layout.site_dir, layout=gd.layout)
    assert (gd.layout.site_dir / "index.html").read_text() == "home"
    assert (local_site / "index.html").read_text() == "home"
    unrelated = gd.layout.build_dir.parent / "great-docs-notes"
    unrelated.mkdir()
    (unrelated / "notes.qmd").write_text("source")
    gd.uninstall()
    assert not gd.layout.build_dir.exists()
    assert not gd.layout.site_dir.exists()
    assert (unrelated / "notes.qmd").read_text() == "source"


@pytest.mark.parametrize("operation", ["build", "uninstall"])
def test_site_inventory_protects_added_content(
    source_project: tuple[Path, Path], operation: str
) -> None:
    root, source = source_project
    if source == root:
        pytest.skip("Legacy deployment remains inside the generated project")
    gd = make_docs(root, source)
    prepare_build_directory(gd, make_run(gd))
    (gd.layout.build_dir / "_site").mkdir()
    (gd.layout.build_dir / "_site/index.html").write_text("home")
    assemble_site(gd.layout.build_dir, [], "", gd.layout.site_dir, layout=gd.layout)
    (gd.layout.site_dir / "added.txt").write_text("keep")
    with pytest.raises(ValueError, match="unrecognised"):
        if operation == "build":
            prepare_build_directory(gd, make_run(gd))
        else:
            gd.uninstall()
    assert (gd.layout.site_dir / "added.txt").read_text() == "keep"
    assert gd.layout.config_path.is_file()
    assert (gd.layout.build_dir / "_site/index.html").read_text() == "home"


@pytest.mark.skipif(shutil.which("quarto") is None, reason="Quarto is not installed")
@pytest.mark.parametrize("jobs", [1, 2])
def test_post_render_scripts_publish_owned_files(
    tmp_path: Path, jobs: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(parallel_render, "render", partial(parallel_render.render, min_pages=1))
    docs = tmp_path / "docs"
    hooks = docs / "hooks"
    scripts = docs / "scripts"
    hooks.mkdir(parents=True)
    scripts.mkdir()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "sample"\nversion = "1.0"\n')
    (docs / "great-docs.yml").write_text(
        "freeze: auto\npre_render: hooks/prepare.py\nsite_root:\n"
        '  files: ["scripts/*.py", "**/restore-freeze.py", "**/prepared*.txt"]\n'
        "quarto:\n  project:\n"
        "    post-render: [hooks/write schema.py, hooks/append.py]\n"
    )
    (docs / "index.qmd").write_text("---\ntitle: Home\n---\n\nHome page.\n")
    (docs / "details.qmd").write_text("---\ntitle: Details\n---\n\nDetails page.\n")
    downloads = {"diff.py": b"# Public download\n", "prepare.py": b"# Public example\n"}
    for name, source in downloads.items():
        (scripts / name).write_bytes(source)
    (hooks / "prepare.py").write_text(
        'from pathlib import Path\nPath("prepared.txt").write_text("prepared")\n'
    )
    (hooks / "write schema.py").write_text(
        "import os\nfrom pathlib import Path\n"
        'site = Path(os.environ["QUARTO_PROJECT_OUTPUT_DIR"])\n'
        'assert Path("prepared.txt").read_text() == "prepared"\n'
        'assert (site / "index.html").is_file()\n'
        'assert (site / "details.html").is_file()\n'
        'target = site / "schema/brand.yml"\n'
        "target.parent.mkdir()\n"
        'target.write_text("schema")\n'
    )
    (hooks / "append.py").write_text(
        "import os\nfrom pathlib import Path\n"
        'target = Path(os.environ["QUARTO_PROJECT_OUTPUT_DIR"]) / "schema/brand.yml"\n'
        'with target.open("a") as stream:\n'
        '    stream.write(" completed")\n'
    )
    gd = make_docs(tmp_path, docs)
    site = gd.layout.site_dir
    for _ in range(2):
        gd.build(jobs=jobs)
        assert (site / "schema/brand.yml").read_text() == "schema completed"
        assert (site / "prepared.txt").read_text() == "prepared"
        assert not (site / "_gd_scripts").exists()
        manifest = json.loads((site / ".great-docs-site.json").read_text())
        assert {"schema", "schema/brand.yml"} <= set(manifest["paths"])
        for name, source in downloads.items():
            assert (site / "scripts" / name).read_bytes() == source
            assert f"scripts/{name}" in manifest["paths"]
        if jobs > 1:
            timings = json.loads((site / "build-timings.json").read_text())
            assert timings["render"]["processes"] == jobs

    external = site / "external.txt"
    external.write_text("keep")
    with pytest.raises(ValueError, match="unrecognised"):
        prepare_build_directory(gd, make_run(gd))
    assert external.read_text() == "keep"


def test_build_collision_precedes_config_refresh(source_project: tuple[Path, Path]) -> None:
    root, source = source_project
    config = source / "great-docs.yml"
    text = "module: sample\nversions: [v1.5.0, 1.5.0]\n"
    config.write_text(text)
    gd = make_docs(root, source)
    with patch("great_docs._build.quarto.ensure_installed", side_effect=AssertionError("too late")):
        with pytest.raises(ValueError, match="URL segment"):
            gd.build(latest_only=True)
    assert config.read_text() == text
    assert not gd.layout.build_dir.exists()


def test_freeze_custom_config_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import runpy

    (tmp_path / "pyproject.toml").write_text('[project]\nname = "sample"\nversion = "1.0"\n')
    source = tmp_path / "website"
    source.mkdir()
    config = source / "custom.yml"
    config.write_text("module: sample\n")
    (source / "_freeze").mkdir()
    (source / "_freeze/result.json").write_text("cached")
    gd = GreatDocs(str(tmp_path), config_path=str(config))
    prepare_build_directory(gd, make_run(gd))
    monkeypatch.chdir(gd.layout.build_dir)
    runpy.run_path(str(gd.layout.build_dir / "_gd_scripts/restore-freeze.py"))
    assert (gd.layout.build_dir / "_freeze/result.json").read_text() == "cached"


@pytest.mark.parametrize("explicit", [False, True])
def test_documentation_sources(source_project: tuple[Path, Path], explicit: bool) -> None:
    root, source = source_project
    guide = "user_guide" if explicit else "manual"
    for directory in (guide, "recipes", "custom", "assets", "hooks", "notebooks"):
        (source / directory).mkdir()
    for name in (f"{guide}/01-start.qmd", "recipes/start.qmd", "custom/about.qmd"):
        (source / name).write_text("---\ntitle: Start\n---\nHello\n")
    for name in ("references.bib", "citation.csl", "style.css", "hooks/prepare.py", "header.html"):
        (source / name).write_text("fixture")
    # Give the SVG a size so favicon rasterization succeeds when cairosvg is installed
    (source / "assets/logo.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16"/>'
    )
    (source / "README.md").write_text("# Local documentation\n![Logo](assets/logo.svg)\n")
    write_yaml(
        {
            "module": "sample",
            "user_guide": [{"section": "Guide", "contents": ["01-start.qmd"]}]
            if explicit
            else guide,
            "sections": [{"title": "Recipes", "dir": "recipes"}],
            "custom_pages": [{"dir": "custom", "output": "custom"}],
            "bibliography": "references.bib",
            "csl": "citation.csl",
            "quarto": {"format": {"html": {"css": "style.css"}}},
            "pre_render": ["hooks/prepare.py"],
            "logo": "assets/logo.svg",
            "hero": False,
            "favicon": "assets/logo.svg",
            "include_in_header": [{"file": "header.html"}],
            "authors": [{"name": "Example", "image": "assets/logo.svg"}],
            "show_dates": True,
        },
        source / "great-docs.yml",
    )
    gd = make_docs(root, source)
    run = make_run(gd)
    prepare_build_directory(gd, run)
    content_steps.assets(run, gd._config, gd.layout, remote=gd._remote)
    user_guide_step(gd, discover_user_guide(gd))
    sections_step(gd, discover_user_guide(gd))
    custom_pages_step(gd, discover_user_guide(gd))
    build = gd.layout.build_dir
    assert build == (root / "great-docs" if root == source else source / "_quarto/default")
    assert not hasattr(gd, "project_path")
    assert not hasattr(gd, "docs_dir")
    for name in (
        "_quarto.yml",
        "mermaid-renderer.js",
        "references.bib",
        "citation.csl",
        "style.css",
        "_gd_scripts/prepare.py",
        "assets/logo.svg",
        "recipes/start.qmd",
        "custom/about.qmd",
        "_includes/header.html",
        "_shared/authors/logo.svg",
        "favicon.svg",
    ):
        assert (build / name).is_file(), name
    guide_name = "01-start.qmd" if explicit else "start.qmd"
    assert (build / "user-guide" / guide_name).is_file()
    config = run.quarto_config
    assert config["project"]["output-dir"] == "_site"
    assert "_gd_scripts/prepare.py" in config["project"]["pre-render"]
    assert config["bibliography"] == "references.bib"
    assert {"file": "_includes/header.html"} in config["format"]["html"]["include-in-header"]
    assert gd.layout.package_root == root
    assert gd.layout.cache_dir == (
        root / ".great-docs-cache" if root == source else source / ".cache"
    )
    if source != root:
        assert not (source / "_quarto/_quarto.yml").exists()


def test_landing_precedence_and_shared_references(source_project: tuple[Path, Path]) -> None:
    root, source = source_project
    (root / "assets").mkdir()
    (root / "assets/logo.svg").write_text("shared logo")
    (root / "README.md").write_text("# Package\n![Logo](assets/logo.svg?raw=1#logo)")
    gd = make_docs(root, source)
    gd.layout.build_dir.mkdir(parents=True)
    assert homepage_source.find(gd.layout)[0] == root / "README.md"
    if source != root:
        (source / "index.md").write_text(
            '![Logo](../assets/logo.svg) <img src="../assets/logo.svg#mark"> [Download](../assets/logo.svg)'
        )
        assert homepage_source.find(gd.layout)[0] == source / "index.md"
    page = homepage_source.find(gd.layout)[0]
    content = rebase(gd, page.read_text(), page, gd.layout.build_dir / "index.qmd")
    assert "../assets" not in content
    assert "logo.svg" in content
    assert list(gd.layout.build_dir.rglob("*.svg"))
    assert not (source / "_quarto/assets").exists()


@pytest.mark.parametrize(
    "hooks",
    [
        {"pre_render": ["a/prepare.py", "b/prepare.py"]},
        {"pre_render": "a/prepare.py", "quarto": {"project": {"post-render": "b/prepare.py"}}},
        {"quarto": {"project": {"post-render": "repo-links.py"}}},
        {"quarto": {"project": {"post-render": "share-sidebars.py"}}},
    ],
)
def test_duplicate_hook_names_fail_before_copy(
    source_project: tuple[Path, Path], hooks: dict[str, Any]
) -> None:
    root, source = source_project
    for directory in ("a", "b"):
        (source / directory).mkdir()
        (source / directory / "prepare.py").write_text(directory)
    write_yaml(
        {"module": "sample", **hooks},
        source / "great-docs.yml",
    )
    gd = make_docs(root, source)
    with pytest.raises(ValueError, match="hook|script"):
        prepare_build_directory(gd, make_run(gd))


def test_nested_sources_and_shared_assets(source_project: tuple[Path, Path]) -> None:
    root, source = source_project
    (root / "shared").mkdir()
    (root / "shared/plot.svg").write_text("plot")
    (source / "user_guide/deep").mkdir(parents=True)
    prefix = "../" if source == root else "../../"
    page = source / "user_guide/deep/example.qmd"
    page.write_text(f"---\ntitle: Example\n---\n![Plot]({prefix}../shared/plot.svg#panel)")
    gd = make_docs(root, source)
    gd.layout.build_dir.mkdir(parents=True)
    user_guide_step(gd, discover_user_guide(gd))
    generated = gd.layout.build_dir / "user-guide/deep/example.qmd"
    content = generated.read_text()
    asset = "shared/plot.svg" if source == root else "_shared/shared/plot.svg"
    assert f"{asset}#panel" in content
    assert (gd.layout.build_dir / asset).read_text() == "plot"


def test_asset_collision_is_rejected(source_project: tuple[Path, Path]) -> None:
    root, source = source_project
    (source / "image.png").write_text("source")
    gd = make_docs(root, source)
    gd.layout.build_dir.mkdir(parents=True)
    (gd.layout.build_dir / "image.png").write_text("generated")
    with pytest.raises(ValueError, match="conflict"):
        rebase(gd, "![Image](image.png)", source / "README.md", gd.layout.build_dir / "index.qmd")
    assert (gd.layout.build_dir / "image.png").read_text() == "generated"


def test_shared_section_keeps_slug_and_custom_output_is_contained(
    source_project: tuple[Path, Path],
) -> None:
    root, source = source_project
    gd = make_docs(root, source)
    configured = "recipes" if root == source else "../recipes"
    assert section_destination(gd.layout, {"dir": configured}) == gd.layout.build_dir / "recipes"
    nested = "guides/recipes" if root == source else "../guides/recipes"
    assert section_destination(gd.layout, {"dir": nested}) == gd.layout.build_dir / "guides/recipes"
    for output in ("../escape", str(root / "escape")):
        with pytest.raises(ValueError, match="inside"):
            output_destination(gd.layout, output)


def test_notebooks_use_documentation_root(source_project: tuple[Path, Path]) -> None:
    root, source = source_project
    (source / "notebooks").mkdir()
    (source / "notebooks/data.json").write_text("{}")
    write_yaml({"module": "sample", "marimo": True}, source / "great-docs.yml")
    gd = make_docs(root, source)
    marimo = MagicMock()
    marimo.get_islands_head_html.return_value = ""
    with (
        patch("importlib.util.find_spec", return_value=object()),
        patch.dict("sys.modules", {"great_docs._content.marimo": marimo}),
    ):
        prepare_build_directory(gd, make_run(gd))
    assert (gd.layout.build_dir / "notebooks/data.json").read_text() == "{}"


def test_api_reference_build_uses_selected_cwd(
    source_project: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from great_docs._apiref.api_reference import APIReference
    from great_docs._apiref.spec import ReferenceSpec

    class ReferenceReached(BaseException):
        pass

    root, source = source_project
    gd = make_docs(root, source)
    original_cwd = Path.cwd()
    build_directory = prepare.build_directory

    def prepare_reference(run: Run, *args: Any, **kwargs: Any) -> Outcome:
        outcome = build_directory(run, *args, **kwargs)
        run.api_spec = ReferenceSpec("sample", [])
        return outcome

    def check_cwd(ref: APIReference) -> None:
        assert Path.cwd() == gd.layout.build_dir
        raise ReferenceReached

    monkeypatch.setattr("great_docs._build.quarto.ensure_installed", lambda: None)
    monkeypatch.setattr(prepare, "build_directory", prepare_reference)
    monkeypatch.setattr(APIReference, "build", check_cwd)
    with pytest.raises(ReferenceReached):
        gd.build(refresh=False)
    assert Path.cwd() == original_cwd


def test_landing_links_follow_generated_page_paths(source_project: tuple[Path, Path]) -> None:
    root, source = source_project
    (source / "user_guide").mkdir()
    (source / "user_guide/01-start.qmd").write_text("# Start")
    gd = make_docs(root, source)
    content = "[Start](user_guide/01-start.qmd#intro)"
    assert (
        rebase(gd, content, source / "index.md", gd.layout.build_dir / "index.qmd")
        == "[Start](user-guide/start.qmd#intro)"
    )


def test_rebasing_preserves_code_examples(source_project: tuple[Path, Path]) -> None:
    root, source = source_project
    (source / "logo.svg").write_text("logo")
    gd = make_docs(root, source)
    content = '```markdown\n![Logo](logo.svg)\n```\n`![Logo](logo.svg)`\n    <img src="logo.svg">\n<pre>![Logo](logo.svg)</pre>\n'
    assert rebase(gd, content, source / "index.md", gd.layout.build_dir / "index.qmd") == content
    assert not gd.layout.build_dir.exists()


@pytest.mark.parametrize(
    "markup",
    [
        '![Plot][plot]\n\n[plot]: assets/plot.svg "A plot"\n',
        '<img\n  alt="Plot"\n  src="assets/plot.svg">\n',
        '<div>\n    <img src="assets/plot.svg">\n</div>\n',
        '```{=html}\n    <img src="assets/plot.svg">\n```\n',
        '```{html}\n<img src="assets/plot.svg">\n```\n',
        '<video poster="assets/plot.svg" src="assets/plot.svg"></video>\n',
        '<img alt=\'src="assets/other.svg"\' src="assets/plot.svg">\n',
    ],
)
def test_static_reference_forms_copy_package_readme_assets(
    source_project: tuple[Path, Path], markup: str
) -> None:
    root, source = source_project
    (root / "assets").mkdir()
    (root / "assets/plot.svg").write_text("plot")
    (root / "assets/other.svg").write_text("other")
    (root / "README.md").write_text(markup)
    gd = make_docs(root, source)
    result = rebase(gd, markup, root / "README.md", gd.layout.build_dir / "index.qmd")
    expected_path = "assets/plot.svg" if source == root else "_shared/assets/plot.svg"
    assert result == markup.replace("assets/plot.svg", expected_path)
    assert (gd.layout.build_dir / expected_path).read_text() == "plot"


@pytest.mark.parametrize(
    "filename", ["plot chart.svg", "plot#chart.svg", "plot?chart.svg", "plot%chart.svg"]
)
def test_asset_references_preserve_url_escaping(
    source_project: tuple[Path, Path], filename: str
) -> None:
    root, source = source_project
    (source / filename).write_text("plot")
    gd = make_docs(root, source)
    reference = quote(filename) + "?raw=1#panel"
    markup = f"![Plot]({reference})"
    result = rebase(gd, markup, source / "README.md", gd.layout.build_dir / "index.qmd")
    assert result == markup
    assert (gd.layout.build_dir / filename).is_file()


def test_page_references_preserve_url_escaping(source_project: tuple[Path, Path]) -> None:
    root, source = source_project
    (source / "user_guide").mkdir()
    (source / "user_guide/01-start #?.qmd").write_text("# Start")
    gd = make_docs(root, source)
    result = rebase(
        gd,
        "[Start](user_guide/01-start%20%23%3F.qmd#intro)",
        source / "index.md",
        gd.layout.build_dir / "index.qmd",
    )
    assert result == "[Start](user-guide/start%20%23%3F.qmd#intro)"


def test_blended_homepage_references_use_final_destination(
    source_project: tuple[Path, Path],
) -> None:
    root, source = source_project
    (root / "assets").mkdir()
    (root / "assets/plot.svg").write_text("plot")
    guide = source / "user_guide"
    guide.mkdir()
    prefix = "../" if root == source else "../../"
    (guide / "01-start.qmd").write_text(
        f"---\ntitle: Start\n---\n![Plot]({prefix}assets/plot.svg)\n[Next](02-next.qmd)"
    )
    (guide / "02-next.qmd").write_text("---\ntitle: Next\n---\n[Start](01-start.qmd#top)")
    write_yaml(
        {"module": "sample", "homepage": "user_guide", "hero": False}, source / "great-docs.yml"
    )
    gd = make_docs(root, source)
    prepare_build_directory(gd, make_run(gd))
    user_guide_step(gd, discover_user_guide(gd))
    result = (gd.layout.build_dir / "index.qmd").read_text()
    path = result.split("![Plot](", 1)[1].split(")", 1)[0]
    assert (
        (gd.layout.build_dir / unquote(urlsplit(path).path))
        .resolve()
        .is_relative_to(gd.layout.build_dir)
    )
    assert (gd.layout.build_dir / unquote(urlsplit(path).path)).read_text() == "plot"
    assert "[Next](user-guide/next.qmd)" in result
    assert "[Start](../index.qmd#top)" in (gd.layout.build_dir / "user-guide/next.qmd").read_text()


def test_custom_html_rebases_local_assets(source_project: tuple[Path, Path]) -> None:
    root, source = source_project
    (root / "assets").mkdir()
    (root / "assets/plot.svg").write_text("plot")
    (source / "custom").mkdir()
    prefix = "../" if root == source else "../../"
    (source / "custom/about.html").write_text(
        f'---\nlayout: raw\n---\n<div>\n    <img\n      src="{prefix}assets/plot.svg">\n</div>'
    )
    gd = make_docs(root, source)
    prepare_build_directory(gd, make_run(gd))
    custom_pages_step(gd, discover_user_guide(gd))
    result = (gd.layout.build_dir / "custom/about.html").read_text()
    path = result.split('src="', 1)[1].split('"', 1)[0]
    assert (gd.layout.build_dir / "custom" / unquote(urlsplit(path).path)).read_text() == "plot"
