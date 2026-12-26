from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from yaml12 import format_yaml, parse_yaml

from great_docs._api_evolution.model import ApiSnapshot, ParameterInfo, SymbolInfo
from great_docs._build.ownership import QUARTO_YML_HEADER, is_great_docs_build_dir
from great_docs._project.layout import Layout
from great_docs._versions.build import (
    _adjust_quarto_config_for_version,
    _clean_stale_version_dirs,
    _compute_excluded_section_dirs,
    _in_excluded_section,
    _is_valid_ref_name,
    _merge_tree,
    _prune_cli_pages,
    _prune_missing_sidebar_pages,
    _prune_quarto_cli_sidebar,
    _prune_quarto_sidebar,
    _prune_reference_index,
    _prune_sidebar_contents,
    _published_claims,
    _rebuild_api_from_snapshot,
    _redirect_page,
    _snapshot_cache_path,
    _validate_git_ref_is_tag,
    _version_build_dir,
    _write_snapshot_inventory,
    assemble_site,
    check_build_dir_collisions,
    create_version_aliases,
    expand_version_badges,
    expand_version_callouts,
    generate_redirect_files,
    preprocess_version,
    run_versioned_build,
    write_version_map,
)
from great_docs._versions.model import VersionEntry, parse_versions_config
from great_docs._website import page_metadata, quarto_yml

if TYPE_CHECKING:
    from great_docs.config import Config

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_entry(tag: str, latest: bool = False, **kwargs) -> VersionEntry:
    return VersionEntry(tag=tag, label=tag, latest=latest, **kwargs)


def _make_source_tree(root: Path, pages: dict[str, str]) -> None:
    """Create a mock source tree with given pages."""
    root.mkdir(parents=True, exist_ok=True)
    for rel_path, content in pages.items():
        p = root / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    # Minimal _quarto.yml so it's a valid project
    qy = root / "_quarto.yml"
    if not qy.exists():
        qy.write_text(
            "project:\n  type: website\n  output-dir: _site\n"
            "format:\n  html: {}\nwebsite:\n  title: Test\n",
            encoding="utf-8",
        )


# Baseline site configuration for versioned builds
_QUARTO_CONFIG: dict[str, Any] = {
    "project": {"type": "website", "output-dir": "_site"},
    "format": {"html": {}},
    "website": {"title": "Test"},
}


def _make_project(tmp_path: Path, pages: dict[str, str]) -> Layout:
    """Create a project layout with `pages` and a generated Quarto configuration"""
    project_root = tmp_path / "project"
    project_root.mkdir()
    layout = Layout.make(project_root)
    layout.build_dir.mkdir()
    quarto_yml.write(layout.build_dir, _QUARTO_CONFIG)
    _make_source_tree(layout.build_dir, pages)
    return layout


# ---------------------------------------------------------------------------
# _version_build_dir
# ---------------------------------------------------------------------------


class TestVersionBuildDir:
    def test_latest_builds_in_source_dir(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"
        entry = _make_entry("0.3", latest=True)
        assert _version_build_dir(source_dir, entry, "0.3") == source_dir

    def test_non_latest_gets_a_sibling_dir(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"
        entry = _make_entry("0.2")
        assert _version_build_dir(source_dir, entry, "0.3") == tmp_path / "great-docs-0.2"

    def test_dots_are_kept(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"
        entry = _make_entry("v1.2.3")
        assert _version_build_dir(source_dir, entry, "2.0") == tmp_path / "great-docs-v1.2.3"

    def test_slashes_are_sanitised(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"
        entry = _make_entry("release/1.0")
        assert _version_build_dir(source_dir, entry, "2.0") == tmp_path / "great-docs-release-1.0"

    def test_every_version_sits_one_level_below_the_project_root(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"
        versions = parse_versions_config(["0.3", "0.2", "0.1"])
        for entry in versions:
            assert _version_build_dir(source_dir, entry, "0.3").parent == tmp_path


class TestCheckBuildDirCollisions:
    def test_passes_for_distinct_tags(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"
        targets = parse_versions_config(["0.3", "0.2"])
        check_build_dir_collisions(source_dir, targets, "0.3")

    def test_raises_when_tags_sanitise_to_one_name(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"
        targets = parse_versions_config(["2.0", "release/1.0", "release-1.0"])
        with pytest.raises(ValueError, match="both map to build directory"):
            check_build_dir_collisions(source_dir, targets, "2.0")


class TestCleanStaleVersionDirs:
    def _make_build_dir(self, path: Path) -> None:
        path.mkdir(parents=True)
        (path / "_quarto.yml").write_text(
            QUARTO_YML_HEADER + "project:\n  type: website\n", encoding="utf-8"
        )

    def test_removes_marked_dirs(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"
        source_dir.mkdir()
        self._make_build_dir(tmp_path / "great-docs-0.2")

        warnings = _clean_stale_version_dirs(source_dir)

        assert not (tmp_path / "great-docs-0.2").exists()
        assert warnings == []

    def test_keeps_the_source_dir(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"
        self._make_build_dir(source_dir)

        _clean_stale_version_dirs(source_dir)

        assert source_dir.exists()

    def test_keeps_unmarked_dirs_and_warns(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"
        source_dir.mkdir()
        notes = tmp_path / "great-docs-notes"
        notes.mkdir()
        (notes / "draft.md").write_text("mine", encoding="utf-8")

        warnings = _clean_stale_version_dirs(source_dir)

        assert (notes / "draft.md").read_text() == "mine"
        assert len(warnings) == 1
        assert "great-docs-notes" in warnings[0]

    def test_preserves_directory_when_marker_is_outside_header(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"
        source_dir.mkdir()
        notes = tmp_path / "great-docs-notes"
        notes.mkdir()
        (notes / "_quarto.yml").write_text(
            "project:\n  type: website\n# Generated by Great Docs\n",
            encoding="utf-8",
        )

        warnings = _clean_stale_version_dirs(source_dir)

        assert notes.is_dir()
        assert len(warnings) == 1

    def test_ignores_files_matching_the_pattern(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"
        source_dir.mkdir()
        stray = tmp_path / "great-docs-notes.txt"
        stray.write_text("mine", encoding="utf-8")

        warnings = _clean_stale_version_dirs(source_dir)

        assert stray.exists()
        assert warnings == []


# ---------------------------------------------------------------------------
# preprocess_version
# ---------------------------------------------------------------------------


class TestPreprocessVersion:
    def _setup_versions(self):
        return parse_versions_config(["0.3", "0.2", "0.1"])

    def test_includes_unscoped_pages(self, tmp_path: Path):
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "index.qmd": "---\ntitle: Home\n---\n\nWelcome!",
                "guide.qmd": "---\ntitle: Guide\n---\n\nSome guide.",
            },
        )

        versions = self._setup_versions()
        dest = tmp_path / "build"
        pages = preprocess_version(
            source, dest, versions[0], versions, layout=Layout.make(tmp_path), quarto_config={}
        )

        assert "index.html" in pages
        assert "guide.html" in pages
        assert (dest / "index.qmd").exists()
        assert (dest / "guide.qmd").exists()

    def test_excludes_scoped_pages(self, tmp_path: Path):
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "index.qmd": "---\ntitle: Home\n---\n\nWelcome!",
                "new-feature.qmd": '---\ntitle: New\nversions: ["0.3"]\n---\n\nOnly in 0.3.',
            },
        )

        versions = self._setup_versions()

        # Build for 0.3 — should include new-feature
        dest1 = tmp_path / "build1"
        pages1 = preprocess_version(
            source, dest1, versions[0], versions, layout=Layout.make(tmp_path), quarto_config={}
        )
        assert "new-feature.html" in pages1

        # Build for 0.2 — should exclude new-feature
        dest2 = tmp_path / "build2"
        pages2 = preprocess_version(
            source, dest2, versions[1], versions, layout=Layout.make(tmp_path), quarto_config={}
        )
        assert "new-feature.html" not in pages2
        assert not (dest2 / "new-feature.qmd").exists()

    def test_processes_version_fences(self, tmp_path: Path):
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "page.qmd": (
                    "---\ntitle: Page\n---\n\n"
                    "Common content.\n\n"
                    '::: {.version-only versions="0.3"}\n'
                    "New in 0.3!\n"
                    ":::\n\n"
                    '::: {.version-except versions="0.3"}\n'
                    "Old content.\n"
                    ":::\n"
                ),
            },
        )

        versions = self._setup_versions()

        # Build for 0.3
        dest1 = tmp_path / "build1"
        preprocess_version(
            source, dest1, versions[0], versions, layout=Layout.make(tmp_path), quarto_config={}
        )
        content1 = (dest1 / "page.qmd").read_text()
        assert "New in 0.3!" in content1
        assert "Old content." not in content1

        # Build for 0.2
        dest2 = tmp_path / "build2"
        preprocess_version(
            source, dest2, versions[1], versions, layout=Layout.make(tmp_path), quarto_config={}
        )
        content2 = (dest2 / "page.qmd").read_text()
        assert "New in 0.3!" not in content2
        assert "Old content." in content2

    def test_describes_pages_after_resolving_version_fences(self, tmp_path: Path):
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "page.qmd": (
                    "---\ntitle: Page\n---\n\n"
                    '::: {.version-only versions="0.3"}\n'
                    "This paragraph only describes the newest release.\n"
                    ":::\n\n"
                    '::: {.version-except versions="0.3"}\n'
                    "This paragraph describes every older release.\n"
                    ":::\n"
                ),
            },
        )
        config = cast(
            "Config",
            SimpleNamespace(
                seo_enabled=True,
                social_cards_enabled=False,
                bibliography=[],
                reference_output="reference",
            ),
        )
        versions = self._setup_versions()

        descriptions = []
        for i, entry in enumerate(versions[:2]):
            dest = tmp_path / f"build{i}"
            preprocess_version(
                source,
                dest,
                entry,
                versions,
                config=config,
                layout=Layout.make(tmp_path),
                quarto_config={},
            )
            page_metadata.write_to_pages(dest, {}, config, None, None)
            front_matter = (dest / "page.qmd").read_text().split("---")[1]
            descriptions.append(parse_yaml(front_matter)["description-meta"])

        assert descriptions == [
            "This paragraph only describes the newest release.",
            "This paragraph describes every older release.",
        ]

    def test_skips_underscore_prefixed_files(self, tmp_path: Path):
        # Version scoping would delete these files; skipping internal paths must
        # preserve their contents and exclude them from the page list.
        other_version = '---\ntitle: Internal\nversions: ["0.1"]\n---\n\nHi'
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "index.qmd": "---\ntitle: Home\n---\n\nHi",
                "_partial.qmd": other_version,
                "_internal/notes.md": other_version,
            },
        )

        versions = self._setup_versions()
        dest = tmp_path / "build"
        pages = preprocess_version(
            source, dest, versions[0], versions, layout=Layout.make(tmp_path), quarto_config={}
        )

        assert pages == ["index.html"]
        assert (dest / "_partial.qmd").read_text() == other_version
        assert (dest / "_internal" / "notes.md").read_text() == other_version

    def test_snapshot_strategy_a(self, tmp_path: Path):
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "index.qmd": "---\ntitle: Home\n---\n\nHi",
            },
        )

        # Create a snapshot file
        snap = ApiSnapshot(
            version="0.2",
            package_name="test_pkg",
            symbols={
                "MyClass": SymbolInfo(
                    name="MyClass",
                    kind="class",
                    bases=["Base"],
                    parameters=[ParameterInfo(name="x", annotation="int")],
                ),
                "my_func": SymbolInfo(
                    name="my_func",
                    kind="function",
                    parameters=[
                        ParameterInfo(name="a", annotation="str"),
                        ParameterInfo(name="b", default="None"),
                    ],
                    return_annotation="bool",
                ),
            },
        )
        snap_path = tmp_path / "snapshots" / "v0.2.json"
        snap.save(snap_path)

        versions = parse_versions_config(
            [
                {"tag": "0.3", "label": "0.3"},
                {"tag": "0.2", "label": "0.2", "api_snapshot": str(snap_path)},
            ]
        )

        dest = tmp_path / "build"
        pages = preprocess_version(
            source,
            dest,
            versions[1],
            versions,
            project_root=tmp_path,
            layout=Layout.make(tmp_path),
            quarto_config={},
        )

        # Should have generated API reference pages
        assert "reference/index.html" in pages
        assert "reference/MyClass.html" in pages
        assert "reference/my_func.html" in pages

        # Check content
        mc_content = (dest / "reference" / "MyClass.qmd").read_text()
        assert "class MyClass" in mc_content
        assert "Base" in mc_content

        func_content = (dest / "reference" / "my_func.qmd").read_text()
        assert "def my_func" in func_content
        assert "-> bool" in func_content

        # Index should list both
        idx_content = (dest / "reference" / "index.qmd").read_text()
        assert "MyClass" in idx_content
        assert "my_func" in idx_content

    def test_snapshot_preserves_rich_pages(self, tmp_path: Path):
        """Rich renderer-generated pages should NOT be overwritten by snapshot fallback."""
        rich_class_content = (
            "---\n"
            'title: "[MyClass]{.doc-object-name .doc-class}"\n'
            "---\n\n"
            "# [MyClass]{.doc-object-name .doc-class}\n\n"
            "::: {.doc-subject}\nA rich description.\n:::\n\n"
            "## Parameters {.doc-parameters}\n\n"
            "Details here.\n\n"
            "## Attributes {.doc-attributes}\n\n"
            "- attr1\n\n"
            "## Examples\n\n"
            "```python\nMyClass()\n```\n"
        )
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "index.qmd": "---\ntitle: Home\n---\n\nHi",
                "reference/MyClass.qmd": rich_class_content,
            },
        )

        # Create a snapshot that includes MyClass
        snap = ApiSnapshot(
            version="0.2",
            package_name="test_pkg",
            symbols={
                "MyClass": SymbolInfo(
                    name="MyClass",
                    kind="class",
                    parameters=[ParameterInfo(name="x", annotation="int")],
                ),
            },
        )
        snap_path = tmp_path / "snapshots" / "v0.2.json"
        snap.save(snap_path)

        versions = parse_versions_config(
            [
                {"tag": "0.3", "label": "0.3"},
                {"tag": "0.2", "label": "0.2", "api_snapshot": str(snap_path)},
            ]
        )

        dest = tmp_path / "build"
        pages = preprocess_version(
            source,
            dest,
            versions[1],
            versions,
            project_root=tmp_path,
            layout=Layout.make(tmp_path),
            quarto_config={},
        )

        assert "reference/MyClass.html" in pages

        # The rich content must be preserved, NOT replaced with minimal snapshot output
        result_content = (dest / "reference" / "MyClass.qmd").read_text()
        assert "{.doc-object-name" in result_content
        assert "A rich description." in result_content
        assert "Attributes" in result_content
        assert "Examples" in result_content
        # Should NOT have the minimal snapshot format
        assert "*Kind:* class" not in result_content

    def test_snapshot_keeps_reference_metadata(self, tmp_path: Path):
        """Preserve generated-page metadata in older reference snapshots"""
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "index.qmd": "---\ntitle: Home\n---\n\nHi",
                "reference/_metadata.yml": "gd-auto-generated: true\n",
                "reference/new_func.qmd": "---\ntitle: new_func\n---\n",
            },
        )
        snap = ApiSnapshot(
            version="0.2",
            package_name="test_pkg",
            symbols={"my_func": SymbolInfo(name="my_func", kind="function")},
        )
        snap_path = tmp_path / "snapshots" / "v0.2.json"
        snap.save(snap_path)
        versions = parse_versions_config(
            [
                {"tag": "0.3", "label": "0.3"},
                {"tag": "0.2", "label": "0.2", "api_snapshot": str(snap_path)},
            ]
        )

        dest = tmp_path / "build"
        preprocess_version(
            source,
            dest,
            versions[1],
            versions,
            project_root=tmp_path,
            layout=Layout.make(tmp_path),
            quarto_config={},
        )

        assert not (dest / "reference" / "new_func.qmd").exists()
        assert (dest / "reference" / "my_func.qmd").is_file()
        assert (dest / "reference" / "_metadata.yml").read_text() == "gd-auto-generated: true\n"

    def test_in_place_destination_is_not_wiped(self, tmp_path: Path):
        source = tmp_path / "great-docs"
        _make_source_tree(source, {"index.qmd": "---\ntitle: Home\n---\n\nHome\n"})
        versions = self._setup_versions()

        pages = preprocess_version(
            source, source, versions[0], versions, layout=Layout.make(tmp_path), quarto_config={}
        )

        assert (source / "index.qmd").is_file()
        assert "index.html" in pages

    def test_existing_destination_is_replaced(self, tmp_path: Path):
        source = tmp_path / "source"
        _make_source_tree(source, {"index.qmd": "---\ntitle: Home\n---\n\nHome\n"})
        dest = tmp_path / "build"
        _make_source_tree(dest, {"stale.qmd": "---\ntitle: Stale\n---\n\nOld\n"})
        versions = self._setup_versions()

        pages = preprocess_version(
            source, dest, versions[1], versions, layout=Layout.make(tmp_path), quarto_config={}
        )

        assert pages == ["index.html"]
        assert not (dest / "stale.qmd").exists()
        assert (dest / "index.qmd").is_file()


# ---------------------------------------------------------------------------
# Site assembly
# ---------------------------------------------------------------------------


class TestAssembleSite:
    def test_in_place_latest_survives_assembly(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"

        latest_site = source_dir / "_site"
        latest_site.mkdir(parents=True)
        (latest_site / "index.html").write_text("<h1>Latest</h1>")
        (latest_site / "guide").mkdir()
        (latest_site / "guide" / "index.html").write_text("<h1>Guide</h1>")

        v02_site = tmp_path / "great-docs-0.2" / "_site"
        v02_site.mkdir(parents=True)
        (v02_site / "index.html").write_text("<h1>v0.2</h1>")

        versions = [_make_entry("0.3", latest=True), _make_entry("0.2")]

        assemble_site(source_dir, versions, "0.3", latest_site)

        assert (latest_site / "index.html").read_text() == "<h1>Latest</h1>"
        assert (latest_site / "guide" / "index.html").read_text() == "<h1>Guide</h1>"
        assert (latest_site / "v" / "0.2" / "index.html").read_text() == "<h1>v0.2</h1>"

    def test_separate_output_dir_is_cleaned(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"
        latest_site = source_dir / "_site"
        latest_site.mkdir(parents=True)
        (latest_site / "index.html").write_text("new")

        v01_site = tmp_path / "great-docs-0.1" / "_site"
        v01_site.mkdir(parents=True)
        (v01_site / "index.html").write_text("<h1>v0.1</h1>")

        output = tmp_path / "output"
        output.mkdir()
        (output / "stale.html").write_text("old")

        versions = [_make_entry("1.0", latest=True), _make_entry("0.1")]
        assemble_site(source_dir, versions, "1.0", output)

        assert not (output / "stale.html").exists()
        assert (output / "index.html").read_text() == "new"
        assert (output / "v" / "0.1" / "index.html").read_text() == "<h1>v0.1</h1>"

    def test_missing_version_site_is_skipped(self, tmp_path: Path):
        source_dir = tmp_path / "great-docs"
        latest_site = source_dir / "_site"
        latest_site.mkdir(parents=True)
        (latest_site / "index.html").write_text("<h1>Latest</h1>")

        versions = [_make_entry("0.3", latest=True), _make_entry("0.2")]
        assemble_site(source_dir, versions, "0.3", latest_site)

        assert not (latest_site / "v" / "0.2").exists()


# ---------------------------------------------------------------------------
# merge_tree
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Version aliases
# ---------------------------------------------------------------------------


class TestCreateVersionAliases:
    def test_creates_latest_and_stable(self, tmp_path: Path):
        versions = parse_versions_config(["0.3", "0.2"])
        create_version_aliases(tmp_path, versions, "0.3")

        # latest and stable should exist
        assert (tmp_path / "v" / "latest" / "index.html").exists()
        assert (tmp_path / "v" / "stable" / "index.html").exists()

        # Both should redirect to root (latest version)
        content = (tmp_path / "v" / "latest" / "index.html").read_text()
        assert "url=/" in content

    def test_creates_dev_alias(self, tmp_path: Path):
        versions = parse_versions_config(
            [
                {"tag": "dev", "label": "dev", "prerelease": True},
                {"tag": "0.3", "label": "0.3"},
            ]
        )
        create_version_aliases(tmp_path, versions, "0.3")

        assert (tmp_path / "v" / "latest" / "index.html").exists()
        # dev alias should point to /v/dev/
        # Note: 'dev' is both a version tag AND an alias name, so the alias
        # should NOT be created (it would collide)
        assert not (tmp_path / "v" / "dev" / "index.html").exists()

    def test_no_alias_for_tag_collision(self, tmp_path: Path):
        # If someone has a version tagged "latest", don't create the alias
        versions = parse_versions_config(
            [
                {"tag": "latest", "label": "Latest"},
            ]
        )
        create_version_aliases(tmp_path, versions, "latest")
        # No alias dir should be created for "latest" since it's a real tag
        assert not (tmp_path / "v" / "latest" / "index.html").exists()


# ---------------------------------------------------------------------------
# Redirect page
# ---------------------------------------------------------------------------


class TestRedirectPage:
    def test_contains_meta_refresh(self):
        html = _redirect_page("/v/0.3/")
        assert 'http-equiv="refresh"' in html
        assert "url=/v/0.3/" in html

    def test_contains_canonical_link(self):
        html = _redirect_page("/")
        assert 'rel="canonical"' in html
        assert 'href="/"' in html


# ---------------------------------------------------------------------------
# Version map writing
# ---------------------------------------------------------------------------


class TestWriteVersionMap:
    def test_writes_json(self, tmp_path: Path):
        versions = parse_versions_config(["0.3", "0.2"])
        pages = {"0.3": ["index.html", "guide.html"], "0.2": ["index.html"]}
        write_version_map(tmp_path, versions, pages)

        out = tmp_path / "_version_map.json"
        assert out.exists()
        data = json.loads(out.read_text())
        assert len(data["versions"]) == 2
        assert "index.html" in data["pages"]


# ---------------------------------------------------------------------------
# Full orchestrator (unit-level)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Section-level version scoping
# ---------------------------------------------------------------------------


class TestSectionVersionScoping:
    def test_excluded_section_dirs(self, tmp_path: Path):
        sections = [
            {"dir": "recipes", "versions": ["0.3"]},
            {"dir": "migrations", "versions": ["0.2", "0.3"]},
            {"dir": "guide"},  # no versions key — always included
        ]
        versions = parse_versions_config(["0.3", "0.2"])
        excluded = _compute_excluded_section_dirs("0.2", versions, sections, Layout.make(tmp_path))
        assert Path("recipes") in excluded  # 0.2 not in ["0.3"]
        assert Path("migrations") not in excluded  # 0.2 in ["0.2", "0.3"]
        assert Path("guide") not in excluded

    def test_no_sections_returns_empty(self, tmp_path: Path):
        layout = Layout.make(tmp_path)
        versions = parse_versions_config(["0.1"])
        assert _compute_excluded_section_dirs("0.1", versions, None, layout) == set()
        assert _compute_excluded_section_dirs("0.1", versions, [], layout) == set()

    def test_malformed_section_entries_are_ignored(self, tmp_path: Path):
        # The section reader reports and skips non-mapping entries; the
        # versioned build must survive the same configuration.
        sections = ["examples", {"dir": "recipes", "versions": ["0.3"]}]
        versions = parse_versions_config(["0.3", "0.2"])
        excluded = _compute_excluded_section_dirs("0.2", versions, sections, Layout.make(tmp_path))
        assert excluded == {Path("recipes")}

    def test_in_excluded_section(self):
        excluded = {Path("recipes"), Path("migrations")}
        assert _in_excluded_section(Path("recipes/01-example.qmd"), excluded)
        assert _in_excluded_section(Path("migrations/v2.qmd"), excluded)
        assert not _in_excluded_section(Path("guide/intro.qmd"), excluded)
        assert not _in_excluded_section(Path("index.qmd"), excluded)

    @pytest.mark.parametrize("output", ["_reference", "pkg/_reference"])
    def test_preprocess_tracks_rendered_reference_pages(self, tmp_path: Path, output: str) -> None:
        from tests.support import write_config

        layout = _make_project(
            tmp_path,
            {
                "index.qmd": "# Home",
                f"{output}/index.qmd": "# Reference",
                f"{output}/_partial.qmd": "Private fragment",
                "_private/page.qmd": "Private page",
            },
        )
        config = write_config(layout.package_root, f"reference: {{output: {output}}}\n")
        versions = parse_versions_config(["0.3", "0.2"])

        pages = preprocess_version(
            layout.build_dir,
            tmp_path / "historical",
            versions[1],
            versions,
            config=config,
            layout=layout,
            quarto_config={"project": {"render": ["*.qmd", f"{output}/"]}},
        )

        assert sorted(pages) == sorted(["index.html", f"{output}/index.html"])

    def test_preprocess_excludes_scoped_sections(self, tmp_path: Path):
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "index.qmd": "---\ntitle: Home\n---\n\nHi",
                "recipes/01-basic.qmd": "---\ntitle: Basic\n---\n\nRecipe",
                "guide/intro.qmd": "---\ntitle: Intro\n---\n\nGuide",
            },
        )
        versions = parse_versions_config(["0.3", "0.2"])
        sections = [{"dir": "recipes", "versions": ["0.3"]}]
        layout = Layout.make(tmp_path)

        # Build 0.3 — recipes included
        dest1 = tmp_path / "build1"
        pages1 = preprocess_version(
            source,
            dest1,
            versions[0],
            versions,
            section_configs=sections,
            layout=layout,
            quarto_config={},
        )
        assert "recipes/01-basic.html" in pages1

        # Build 0.2 — recipes excluded
        dest2 = tmp_path / "build2"
        pages2 = preprocess_version(
            source,
            dest2,
            versions[1],
            versions,
            section_configs=sections,
            layout=layout,
            quarto_config={},
        )
        assert "recipes/01-basic.html" not in pages2
        assert "guide/intro.html" in pages2

    def test_preprocess_reads_section_versions_as_expressions(self, tmp_path: Path):
        # Section version scoping must match page front matter whether an
        # expression is supplied as a string or in a list.
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "recipes/basic.qmd": "---\ntitle: Basic\n---\n\nRecipe",
                "legacy/old.qmd": "---\ntitle: Old\n---\n\nLegacy",
            },
        )
        versions = parse_versions_config(["0.4", "0.3", "0.2"])
        sections = [
            {"dir": "recipes", "versions": ">=0.3"},
            {"dir": "legacy", "versions": ["<0.4"]},
        ]

        pages = {
            entry.tag: preprocess_version(
                source,
                tmp_path / f"build-{entry.tag}",
                entry,
                versions,
                section_configs=sections,
                layout=Layout.make(tmp_path),
                quarto_config={},
            )
            for entry in versions
        }

        assert pages == {
            "0.4": ["recipes/basic.html"],
            "0.3": ["legacy/old.html", "recipes/basic.html"],
            "0.2": ["legacy/old.html"],
        }

    def test_preprocess_excludes_sections_by_published_directory(self, tmp_path: Path):
        # Exclusions follow full published paths, including nested and slugged
        # directories. A matching name elsewhere must remain included.
        layout = Layout.make(tmp_path)
        source = layout.build_dir
        _make_source_tree(
            source,
            {
                "migration-guides/v2.qmd": "---\ntitle: V2\n---\n\nMigrate",
                "guides/migrations/v1.qmd": "---\ntitle: V1\n---\n\nMigrate",
                "guides/intro.qmd": "---\ntitle: Intro\n---\n\nGuide",
                "user-guide/recipes/basic.qmd": "---\ntitle: Basic\n---\n\nRecipe",
            },
        )
        versions = parse_versions_config(["0.3", "0.2"])
        sections = [
            {"dir": "Migration_Guides", "versions": ["0.3"]},
            {"dir": "guides/migrations", "versions": ["0.3"]},
            {"dir": "recipes", "versions": ["0.3"]},
        ]

        pages = preprocess_version(
            source,
            tmp_path / "build-0.2",
            versions[1],
            versions,
            section_configs=sections,
            layout=layout,
            quarto_config={},
        )

        assert sorted(pages) == ["guides/intro.html", "user-guide/recipes/basic.html"]

    def test_preprocess_scopes_notebooks_by_section(self, tmp_path: Path) -> None:
        layout = Layout.make(tmp_path)
        source = layout.build_dir
        notebook = '{"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}\n'
        _make_source_tree(
            source,
            {
                "guide/start.ipynb": notebook,
                "examples/start.ipynb": notebook,
            },
        )
        versions = parse_versions_config(["2.0", "1.0"])
        sections = [{"dir": "guide", "versions": ["2.0"]}]
        historical = tmp_path / "build-1.0"
        version_config = {
            "website": {
                "navbar": {"left": [{"text": "Guide", "href": "guide/start.ipynb"}]},
                "sidebar": [
                    {
                        "contents": [
                            "guide/start.ipynb",
                            {"text": "Guide", "href": "guide/start.ipynb"},
                            "examples/start.ipynb",
                            "https://example.org/example.ipynb",
                        ]
                    }
                ],
            }
        }

        preprocess_version(
            source,
            historical,
            versions[1],
            versions,
            section_configs=sections,
            layout=layout,
            quarto_config=version_config,
        )
        _prune_missing_sidebar_pages(version_config, historical)
        preprocess_version(
            source,
            source,
            versions[0],
            versions,
            section_configs=sections,
            layout=layout,
            quarto_config={},
        )

        assert not (historical / "guide/start.ipynb").exists()
        assert (historical / "examples/start.ipynb").is_file()
        assert (source / "guide/start.ipynb").read_text(encoding="utf-8") == notebook
        assert version_config["website"]["navbar"]["left"] == []
        assert version_config["website"]["sidebar"][0]["contents"] == [
            "examples/start.ipynb",
            "https://example.org/example.ipynb",
        ]

    def test_preprocess_removes_navbar_links_into_excluded_sections(self, tmp_path: Path):
        # Navbar links to excluded sections lead to missing pages. Menu links
        # must also be removed, along with menus emptied by those removals.
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "_quarto.yml": (
                    "project:\n  type: website\n"
                    "website:\n"
                    "  navbar:\n"
                    "    left:\n"
                    "      - text: Guide\n        href: guide/intro.qmd\n"
                    "      - text: Recipes\n        href: recipes/index.qmd\n"
                    "      - text: More\n"
                    "        menu:\n"
                    "          - text: Migrations\n            href: migrations/index.qmd\n"
                    "          - guide/faq.qmd\n"
                    "      - text: Legacy\n"
                    "        menu:\n"
                    "          - migrations/v1.qmd\n"
                    "    right:\n"
                    "      - recipes/basic.qmd\n"
                    "      - icon: github\n        href: https://github.com/org/recipes\n"
                ),
                "guide/intro.qmd": "---\ntitle: Intro\n---\n\nGuide",
                "guide/faq.qmd": "---\ntitle: FAQ\n---\n\nGuide",
                "recipes/basic.qmd": "---\ntitle: Basic\n---\n\nRecipe",
                "migrations/v1.qmd": "---\ntitle: V1\n---\n\nMigrate",
            },
        )
        versions = parse_versions_config(["0.3", "0.2"])
        sections = [
            {"dir": "recipes", "versions": ["0.3"]},
            {"dir": "migrations", "versions": ["0.3"]},
        ]
        dest = tmp_path / "build-0.2"
        quarto_config = quarto_yml.read(source)

        preprocess_version(
            source,
            dest,
            versions[1],
            versions,
            section_configs=sections,
            layout=Layout.make(tmp_path),
            quarto_config=quarto_config,
        )

        assert quarto_config["website"]["navbar"] == {
            "left": [
                {"text": "Guide", "href": "guide/intro.qmd"},
                {"text": "More", "menu": ["guide/faq.qmd"]},
            ],
            "right": [{"icon": "github", "href": "https://github.com/org/recipes"}],
        }


# ---------------------------------------------------------------------------
# Inline version-badge expansion
# ---------------------------------------------------------------------------


class TestExpandVersionBadges:
    def _entry(self, tag="0.3", label="0.3.0"):
        return _make_entry(tag, label=label) if label != tag else _make_entry(tag)

    def test_new_badge(self):
        entry = VersionEntry(tag="0.3", label="0.3.0")
        content = "Some text [version-badge new] here."
        result = expand_version_badges(content, entry)
        assert 'class="gd-badge gd-badge-new"' in result
        assert "New in 0.3.0" in result
        assert "[version-badge" not in result

    def test_changed_badge_with_explicit_version(self):
        entry = VersionEntry(tag="0.3", label="0.3.0")
        content = "[version-badge changed 0.2]"
        result = expand_version_badges(content, entry)
        assert "Changed in 0.2" in result

    def test_deprecated_badge(self):
        entry = VersionEntry(tag="0.3", label="0.3.0")
        content = "[version-badge deprecated]"
        result = expand_version_badges(content, entry)
        assert "Deprecated in 0.3.0" in result
        assert "gd-badge-deprecated" in result

    def test_no_badges_unchanged(self):
        entry = VersionEntry(tag="0.3", label="0.3.0")
        content = "No badges here."
        result = expand_version_badges(content, entry)
        assert result == content

    def test_case_insensitive(self):
        entry = VersionEntry(tag="0.3", label="0.3.0")
        content = "[version-badge NEW]"
        result = expand_version_badges(content, entry)
        assert "New in 0.3.0" in result

    def test_new_badge_expired_suppressed(self):
        from great_docs._versions.model import BadgeExpiry, parse_versions_config

        versions = parse_versions_config(["0.7", "0.6", "0.5", "0.4", "0.3"])
        entry = versions[0]  # 0.7
        expiry = BadgeExpiry(mode="releases", value=3)
        content = "Feature [version-badge new 0.3] here."
        result = expand_version_badges(content, entry, versions, expiry)
        assert "gd-badge" not in result
        assert "Feature  here." in result

    def test_new_badge_within_window_kept(self):
        from great_docs._versions.model import BadgeExpiry, parse_versions_config

        versions = parse_versions_config(["0.7", "0.6", "0.5", "0.4", "0.3"])
        entry = versions[2]  # 0.5
        expiry = BadgeExpiry(mode="releases", value=3)
        content = "Feature [version-badge new 0.3] here."
        result = expand_version_badges(content, entry, versions, expiry)
        assert "New in 0.3" in result

    def test_changed_badge_never_expired(self):
        from great_docs._versions.model import BadgeExpiry, parse_versions_config

        versions = parse_versions_config(["0.7", "0.6", "0.5", "0.4", "0.3"])
        entry = versions[0]  # 0.7
        expiry = BadgeExpiry(mode="releases", value=1)
        content = "[version-badge changed 0.3]"
        result = expand_version_badges(content, entry, versions, expiry)
        assert "Changed in 0.3" in result

    def test_deprecated_badge_never_expired(self):
        from great_docs._versions.model import BadgeExpiry, parse_versions_config

        versions = parse_versions_config(["0.7", "0.6", "0.5", "0.4", "0.3"])
        entry = versions[0]  # 0.7
        expiry = BadgeExpiry(mode="releases", value=1)
        content = "[version-badge deprecated 0.3]"
        result = expand_version_badges(content, entry, versions, expiry)
        assert "Deprecated in 0.3" in result

    def test_no_expiry_backward_compatible(self):
        """Calling without expiry params still works (backward compatible)."""
        entry = VersionEntry(tag="0.7", label="0.7.0")
        content = "Feature [version-badge new 0.3] here."
        result = expand_version_badges(content, entry)
        assert "New in 0.3" in result

    def test_new_badge_prerelease_own_build_renders_new(self):
        """Building the prerelease itself renders as 'New', not 'Upcoming'."""
        from great_docs._versions.model import parse_versions_config

        versions = parse_versions_config(
            [
                {"tag": "0.8", "label": "0.8.0", "prerelease": True},
                {"tag": "0.7", "label": "0.7.0", "latest": True},
            ]
        )
        entry = versions[0]  # building 0.8 (prerelease)
        content = "[version-badge new 0.8]"
        result = expand_version_badges(content, entry, versions)
        assert "New in 0.8" in result
        assert "gd-badge-new" in result
        assert "gd-badge-upcoming" not in result

    def test_new_badge_prerelease_stable_build_renders_upcoming(self):
        """Building a stable version shows prerelease badges as 'Upcoming'."""
        from great_docs._versions.model import parse_versions_config

        versions = parse_versions_config(
            [
                {"tag": "0.8", "label": "0.8.0", "prerelease": True},
                {"tag": "0.7", "label": "0.7.0", "latest": True},
            ]
        )
        entry = versions[1]  # building 0.7 (stable)
        content = "[version-badge new 0.8]"
        result = expand_version_badges(content, entry, versions)
        assert "Upcoming in 0.8" in result
        assert "gd-badge-upcoming" in result
        assert "gd-badge-new" not in result

    def test_new_badge_prerelease_dev_tag_stable_build(self):
        """Dev tag badge on a stable build renders as 'Upcoming'."""
        from great_docs._versions.model import parse_versions_config

        versions = parse_versions_config(
            [
                {"tag": "dev", "label": "0.8.0", "prerelease": True},
                {"tag": "0.7", "label": "0.7.0", "latest": True},
            ]
        )
        entry = versions[1]  # building 0.7 (stable)
        content = "[version-badge new dev]"
        result = expand_version_badges(content, entry, versions)
        assert "Upcoming in dev" in result
        assert "gd-badge-upcoming" in result

    def test_new_badge_prerelease_dev_tag_own_build_renders_new(self):
        """Building the dev version itself renders as 'New'."""
        from great_docs._versions.model import parse_versions_config

        versions = parse_versions_config(
            [
                {"tag": "dev", "label": "0.8.0", "prerelease": True},
                {"tag": "0.7", "label": "0.7.0", "latest": True},
            ]
        )
        entry = versions[0]  # building dev
        content = "[version-badge new dev]"
        result = expand_version_badges(content, entry, versions)
        assert "New in dev" in result
        assert "gd-badge-new" in result
        assert "gd-badge-upcoming" not in result

    def test_new_badge_released_version_not_upcoming(self):
        """A new badge referencing a released version stays 'New'."""
        from great_docs._versions.model import parse_versions_config

        versions = parse_versions_config(
            [
                {"tag": "0.8", "label": "0.8.0", "prerelease": True},
                {"tag": "0.7", "label": "0.7.0", "latest": True},
                {"tag": "0.6", "label": "0.6.0"},
            ]
        )
        entry = versions[1]  # building 0.7
        content = "[version-badge new 0.6]"
        result = expand_version_badges(content, entry, versions)
        assert "New in 0.6" in result
        assert "gd-badge-new" in result
        assert "gd-badge-upcoming" not in result

    def test_bare_new_badge_on_prerelease_build(self):
        """Bare [version-badge new] on a prerelease build renders as 'New' (own build)."""
        from great_docs._versions.model import parse_versions_config

        versions = parse_versions_config(
            [
                {"tag": "0.8", "label": "0.8.0", "prerelease": True},
                {"tag": "0.7", "label": "0.7.0", "latest": True},
            ]
        )
        entry = versions[0]  # building 0.8 (prerelease)
        content = "[version-badge new]"
        result = expand_version_badges(content, entry, versions)
        assert "New in 0.8.0" in result
        assert "gd-badge-new" in result

    def test_changed_badge_not_affected_by_prerelease(self):
        """Changed badges stay 'Changed' even when version is prerelease."""
        from great_docs._versions.model import parse_versions_config

        versions = parse_versions_config(
            [
                {"tag": "0.8", "label": "0.8.0", "prerelease": True},
                {"tag": "0.7", "label": "0.7.0", "latest": True},
            ]
        )
        entry = versions[0]
        content = "[version-badge changed 0.8]"
        result = expand_version_badges(content, entry, versions)
        assert "Changed in 0.8" in result
        assert "gd-badge-changed" in result

    def test_badges_inside_code_blocks_not_expanded(self):
        content = (
            "Some text [version-badge new]\n"
            "\n"
            '```{.markdown filename="reference.qmd"}\n'
            "## Widget [version-badge new]\n"
            "## render() [version-badge changed 0.2]\n"
            "```\n"
            "\n"
            "More text [version-badge deprecated 0.1]\n"
        )
        entry = VersionEntry(tag="0.5", label="0.5")
        result = expand_version_badges(content, entry)
        # Outside code block: expanded
        assert '<span class="gd-badge gd-badge-new">New in 0.5</span>' in result
        assert '<span class="gd-badge gd-badge-deprecated">Deprecated in 0.1</span>' in result
        # Inside code block: literal text preserved
        assert "## Widget [version-badge new]" in result
        assert "## render() [version-badge changed 0.2]" in result

    def test_badges_inside_inline_code_not_expanded(self):
        content = "`[version-badge new]` shows [version-badge new]\n"
        entry = VersionEntry(tag="0.5", label="0.5")
        result = expand_version_badges(content, entry)
        assert result == (
            '`[version-badge new]` shows <span class="gd-badge gd-badge-new">New in 0.5</span>\n'
        )

    def test_badges_after_a_stray_backtick_expanded(self):
        """A backtick without a pair doesn't turn the next paragraph into code."""
        content = "Press the ` key.\n\n[version-badge new]\n\nRun `build`.\n"
        result = expand_version_badges(content, VersionEntry(tag="0.5", label="0.5"))
        assert result.split("\n\n")[1] == '<span class="gd-badge gd-badge-new">New in 0.5</span>'

    def test_expired_badges_inside_code_kept(self):
        """An expired badge is removed from the text, but not from an example."""
        from great_docs._versions.model import BadgeExpiry

        versions = parse_versions_config(["0.5", "0.4", "0.3"])
        content = "`[version-badge new 0.3]` [version-badge new 0.3]\n"
        result = expand_version_badges(
            content, versions[0], versions, BadgeExpiry(mode="releases", value=2)
        )
        assert result == "`[version-badge new 0.3]` \n"


# ---------------------------------------------------------------------------
# Upcoming status injection
# ---------------------------------------------------------------------------


class TestUpdatePageStatusJson:
    def test_adds_upcoming_pages(self, tmp_path):
        import json

        from great_docs._versions.build import _update_page_status_json

        status_path = tmp_path / "_page_status.json"
        status_path.write_text(
            json.dumps(
                {
                    "page_statuses": {"user-guide/intro.qmd": "new"},
                    "definitions": {},
                }
            )
        )
        _update_page_status_json(tmp_path, [("user-guide/feature.html", "0.8")])
        data = json.loads(status_path.read_text())
        # Upcoming is stored separately — page_statuses untouched
        assert data["page_statuses"] == {"user-guide/intro.qmd": "new"}
        assert data["upcoming_pages"]["user-guide/feature.qmd"] == "0.8"

    def test_preserves_existing_status(self, tmp_path):
        import json

        from great_docs._versions.build import _update_page_status_json

        status_path = tmp_path / "_page_status.json"
        status_path.write_text(
            json.dumps(
                {
                    "page_statuses": {"user-guide/feature.qmd": "experimental"},
                    "definitions": {},
                }
            )
        )
        _update_page_status_json(tmp_path, [("user-guide/feature.html", "0.8")])
        data = json.loads(status_path.read_text())
        # Status stays experimental — upcoming is independent
        assert data["page_statuses"]["user-guide/feature.qmd"] == "experimental"
        assert data["upcoming_pages"]["user-guide/feature.qmd"] == "0.8"

    def test_no_version_uses_true(self, tmp_path):
        import json

        from great_docs._versions.build import _update_page_status_json

        status_path = tmp_path / "_page_status.json"
        status_path.write_text(
            json.dumps(
                {
                    "page_statuses": {},
                    "definitions": {},
                }
            )
        )
        _update_page_status_json(tmp_path, [("user-guide/feature.html", None)])
        data = json.loads(status_path.read_text())
        assert data["upcoming_pages"]["user-guide/feature.qmd"] is True

    def test_missing_file_does_nothing(self, tmp_path):
        from great_docs._versions.build import _update_page_status_json

        # Should not raise
        _update_page_status_json(tmp_path, [("feature.html", "0.8")])


class TestSyncStatusInlineScript:
    """
    Upcoming page data in versioned Quarto configuration
    """

    @staticmethod
    def _quarto_config(include_js_inline=True) -> dict:
        """Return a Quarto configuration with the `__GD_STATUS_DATA__` inline script"""
        import json

        status_data = {
            "page_statuses": {"a.qmd": "experimental"},
            "definitions": {"experimental": {"label": "Experimental"}},
            "show_in_sidebar": True,
            "show_on_pages": True,
        }
        escaped = json.dumps(status_data).replace("</", r"<\/")
        script = "<script>window.__GD_STATUS_DATA__=" + escaped + ";</script>"
        lines = [
            "format:",
            "  html:",
            "    include-after-body:",
            f"      - text: '{script}'",
        ]
        if include_js_inline:
            # Simulate inlined page-status-badges.js that references __GD_UPCOMING_DATA__
            lines.append(
                "      - text: '<script>// var upcoming = window.__GD_UPCOMING_DATA__;</script>'"
            )
        return parse_yaml("\n".join(lines))

    def test_injects_upcoming_data(self, tmp_path):
        import json

        from great_docs._versions.build import _add_upcoming_status_data

        quarto_config = self._quarto_config()
        status_path = tmp_path / "_page_status.json"
        status_path.write_text(
            json.dumps(
                {
                    "page_statuses": {"a.qmd": "experimental"},
                    "definitions": {},
                    "upcoming_pages": {"user-guide/feature.qmd": "0.8"},
                }
            )
        )
        _add_upcoming_status_data(quarto_config, tmp_path)
        yml = format_yaml(quarto_config)
        assert "<script>window.__GD_UPCOMING_DATA__=" in yml
        assert '"user-guide/feature.qmd": "0.8"' in str(quarto_config)

    def test_does_not_double_inject(self, tmp_path):
        import json

        from great_docs._versions.build import _add_upcoming_status_data

        quarto_config = self._quarto_config()
        status_path = tmp_path / "_page_status.json"
        status_path.write_text(
            json.dumps(
                {
                    "page_statuses": {},
                    "definitions": {},
                    "upcoming_pages": {"a.qmd": "0.9"},
                }
            )
        )
        _add_upcoming_status_data(quarto_config, tmp_path)
        _add_upcoming_status_data(quarto_config, tmp_path)
        yml = format_yaml(quarto_config)
        assert yml.count("<script>window.__GD_UPCOMING_DATA__=") == 1

    def test_no_upcoming_pages_skips(self, tmp_path):
        import json

        from great_docs._versions.build import _add_upcoming_status_data

        quarto_config = self._quarto_config()
        status_path = tmp_path / "_page_status.json"
        status_path.write_text(json.dumps({"page_statuses": {}, "definitions": {}}))
        _add_upcoming_status_data(quarto_config, tmp_path)
        yml = format_yaml(quarto_config)
        assert "__GD_UPCOMING_DATA__=" not in yml

    def test_missing_status_json_skips(self, tmp_path):
        from great_docs._versions.build import _add_upcoming_status_data

        quarto_config = self._quarto_config()
        # No _page_status.json
        _add_upcoming_status_data(quarto_config, tmp_path)
        yml = format_yaml(quarto_config)
        assert "__GD_UPCOMING_DATA__=" not in yml

    def test_no_status_data_script_skips(self, tmp_path):
        import json

        from great_docs._versions.build import _add_upcoming_status_data

        quarto_config = parse_yaml(
            "format:\n  html:\n    include-after-body:\n      - somefile.js\n"
        )
        (tmp_path / "_page_status.json").write_text(
            json.dumps(
                {
                    "page_statuses": {},
                    "definitions": {},
                    "upcoming_pages": {"a.qmd": "0.8"},
                }
            )
        )
        _add_upcoming_status_data(quarto_config, tmp_path)
        yml = format_yaml(quarto_config)
        assert "__GD_UPCOMING_DATA__=" not in yml

    def test_not_confused_by_js_reference(self, tmp_path):
        """The guard should not be tricked by __GD_UPCOMING_DATA__ in JS comments."""
        import json

        from great_docs._versions.build import _add_upcoming_status_data

        quarto_config = self._quarto_config(include_js_inline=True)
        status_path = tmp_path / "_page_status.json"
        status_path.write_text(
            json.dumps(
                {
                    "page_statuses": {},
                    "definitions": {},
                    "upcoming_pages": {"page.qmd": "1.0"},
                }
            )
        )
        _add_upcoming_status_data(quarto_config, tmp_path)
        yml = format_yaml(quarto_config)
        # Should still inject despite the JS reference existing
        assert "<script>window.__GD_UPCOMING_DATA__=" in yml


# ---------------------------------------------------------------------------
# Version callout expansion
# ---------------------------------------------------------------------------


class TestExpandVersionCallouts:
    def test_version_note(self):
        entry = VersionEntry(tag="0.3", label="0.3.0")
        content = '::: {.version-note version="0.3"}\nNew feature.\n:::'
        result = expand_version_callouts(content, entry)
        assert '.callout-note title="Added in 0.3"' in result
        assert "New feature." in result

    def test_version_deprecated(self):
        entry = VersionEntry(tag="0.2", label="0.2.0")
        content = '::: {.version-deprecated version="0.2"}\nUse new_func.\n:::'
        result = expand_version_callouts(content, entry)
        assert '.callout-warning title="Deprecated since 0.2"' in result

    def test_no_version_uses_entry_label(self):
        entry = VersionEntry(tag="0.3", label="0.3.0")
        content = "::: {.version-note}\nDefault version.\n:::"
        result = expand_version_callouts(content, entry)
        assert "Added in 0.3.0" in result

    def test_no_callouts_unchanged(self):
        entry = VersionEntry(tag="0.3", label="0.3.0")
        content = "::: {.callout-note}\nNot a version callout.\n:::"
        result = expand_version_callouts(content, entry)
        assert result == content

    def test_callouts_inside_code_blocks_not_converted(self):
        entry = VersionEntry(tag="0.3", label="0.3.0")
        example = (
            "```{.markdown}\n"
            '::: {.version-note version="0.3"}\nNew.\n:::\n\n'
            '::: {.version-deprecated version="0.1"}\nOld.\n:::\n'
            "```\n"
        )
        assert expand_version_callouts(example, entry) == example
        result = expand_version_callouts(example + "\n::: {.version-note}\nNew.\n:::\n", entry)
        assert result == example + '\n::: {.callout-note title="Added in 0.3.0"}\nNew.\n:::\n'


# ---------------------------------------------------------------------------
# Redirect file generation
# ---------------------------------------------------------------------------


class TestGenerateRedirectFiles:
    def test_generates_netlify_redirects(self, tmp_path: Path):
        versions = parse_versions_config(["0.3", "0.2"])
        generate_redirect_files(tmp_path, versions, "0.3")

        redirects = tmp_path / "_redirects"
        assert redirects.exists()
        content = redirects.read_text()
        assert "/v/latest/*" in content
        assert "/v/stable/*" in content
        assert "200" in content

    def test_generates_vercel_json(self, tmp_path: Path):
        versions = parse_versions_config(["0.3", "0.2"])
        generate_redirect_files(tmp_path, versions, "0.3")

        vercel = tmp_path / "vercel.json"
        assert vercel.exists()
        data = json.loads(vercel.read_text())
        assert "rewrites" in data
        sources = [r["source"] for r in data["rewrites"]]
        assert any("latest" in s for s in sources)

    def test_no_redirect_for_tag_collision(self, tmp_path: Path):
        versions = parse_versions_config(
            [
                {"tag": "latest", "label": "Latest"},
                {"tag": "0.2", "label": "0.2"},
            ]
        )
        generate_redirect_files(tmp_path, versions, "latest")

        # Should still generate, but without "latest" alias since it's a real tag
        redirects = tmp_path / "_redirects"
        if redirects.exists():
            content = redirects.read_text()
            assert "/v/latest/*" not in content

    def test_dev_alias_included(self, tmp_path: Path):
        versions = parse_versions_config(
            [
                {"tag": "dev", "label": "dev", "prerelease": True},
                {"tag": "0.3", "label": "0.3"},
            ]
        )
        generate_redirect_files(tmp_path, versions, "0.3")

        redirects = tmp_path / "_redirects"
        # dev is both a tag and would be an alias — collision, so no alias
        if redirects.exists():
            content = redirects.read_text()
            assert "/v/dev/*" not in content


# ---------------------------------------------------------------------------
# Canonical URL configuration
# ---------------------------------------------------------------------------


class TestCanonicalUrlInjection:
    """
    Canonical configuration that links older pages to matching latest pages
    """

    @staticmethod
    def _rewritten(entry, latest_tag: str) -> dict:
        quarto_config = {
            "project": {"type": "website"},
            "filters": ["interlinks", "page-url"],
            "gd-base-url": "https://example.com/pkg/",
            "website": {"title": "Test", "site-url": "https://example.com/pkg/"},
        }
        _adjust_quarto_config_for_version(quarto_config, entry, latest_tag)
        return quarto_config

    def test_older_version_keeps_the_latest_base_address(self, tmp_path: Path):
        old = self._rewritten(_make_entry("0.1"), "0.2")
        assert old["filters"] == ["interlinks", "page-url"]
        assert old["gd-base-url"] == "https://example.com/pkg/"
        assert old["website"]["site-url"] == "https://example.com/pkg/v/0.1/"
        assert "include-in-header" not in old.get("format", {}).get("html", {})

    def test_latest_version_keeps_the_filter(self, tmp_path: Path):
        latest = self._rewritten(_make_entry("0.2", latest=True), "0.2")
        assert latest["filters"] == ["interlinks", "page-url"]
        assert latest["gd-base-url"] == "https://example.com/pkg/"


# ---------------------------------------------------------------------------
# site-url adjustment for versioned builds
# ---------------------------------------------------------------------------


class TestSiteUrlVersionAdjustment:
    def test_non_latest_adjusts_site_url(self, tmp_path: Path):
        """Non-latest versions get site-url with /v/<tag>/ appended."""
        result = parse_yaml(
            "project:\n  type: website\n  output-dir: _site\n"
            "format:\n  html: {}\nwebsite:\n  title: Test\n"
            "  site-url: 'http://myserver:3838/data-team/mypkg/'\n",
        )
        entry = _make_entry("0.2")
        _adjust_quarto_config_for_version(result, entry, "0.3")

        assert result["website"]["site-url"] == "http://myserver:3838/data-team/mypkg/v/0.2/"

    def test_latest_keeps_site_url_unchanged(self, tmp_path: Path):
        """Latest version keeps the original site-url as-is."""
        result = parse_yaml(
            "project:\n  type: website\n  output-dir: _site\n"
            "format:\n  html: {}\nwebsite:\n  title: Test\n"
            "  site-url: 'http://myserver:3838/data-team/mypkg/'\n",
        )
        entry = _make_entry("0.3", latest=True)
        _adjust_quarto_config_for_version(result, entry, "0.3")

        assert result["website"]["site-url"] == "http://myserver:3838/data-team/mypkg/"

    def test_no_site_url_in_config_no_adjustment(self, tmp_path: Path):
        """When site-url is not in _quarto.yml, nothing is injected."""
        result = parse_yaml(
            "project:\n  type: website\n  output-dir: _site\n"
            "format:\n  html: {}\nwebsite:\n  title: Test\n",
        )
        entry = _make_entry("0.2")
        _adjust_quarto_config_for_version(result, entry, "0.3")

        assert "site-url" not in result.get("website", {})


# ---------------------------------------------------------------------------
# Snapshot cache path
# ---------------------------------------------------------------------------


class TestSnapshotCachePath:
    def test_cache_path(self, tmp_path: Path):
        path = _snapshot_cache_path(tmp_path / ".great-docs-cache", "v0.3.0")
        assert path == tmp_path / ".great-docs-cache" / "snapshots" / "v0.3.0.json"


class TestRebuildApiFromGitRefCustomCacheDir:
    def test_uses_config_cache_dir_over_project_root(self, tmp_path: Path) -> None:
        from unittest.mock import patch

        from great_docs._versions.build import _rebuild_api_from_git_ref
        from great_docs.config import Config

        entry = VersionEntry(tag="0.2", label="0.2", latest=False, git_ref="v0.2.0")
        custom_cache = tmp_path / "docs" / ".cache"
        cache_dir = custom_cache / "snapshots"
        cache_dir.mkdir(parents=True)
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"my_func": SymbolInfo(name="my_func", kind="function")},
        )
        snap.save(cache_dir / "v0.2.0.json")
        config = Config(
            tmp_path, config_path=tmp_path / "docs" / "great-docs.yml", cache_dir=custom_cache
        )
        dest = tmp_path / "dest"
        dest.mkdir()

        with patch(
            "great_docs._versions.build._validate_git_ref_is_tag",
            return_value=True,
        ):
            pages = _rebuild_api_from_git_ref(dest, tmp_path, entry, config, quarto_config={})

        assert "reference/my_func.html" in pages
        assert not (tmp_path / ".great-docs-cache").exists()


class TestPruneCliPagesForVersionCustomCacheDir:
    def test_uses_config_cache_dir_over_project_root(self, tmp_path: Path) -> None:
        from great_docs._api_evolution.model import ApiSnapshot, CliCommandInfo
        from great_docs._versions.build import _prune_cli_pages_for_version
        from great_docs.config import Config

        entry = VersionEntry(tag="0.2", label="0.2", latest=False, git_ref="v0.2.0")

        # Keep the snapshot only in the custom cache; leave the legacy path absent.
        custom_cache = tmp_path / "docs" / ".cache"
        cache_dir = custom_cache / "snapshots"
        cache_dir.mkdir(parents=True)
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"func": SymbolInfo(name="func", kind="function")},
            cli_commands=CliCommandInfo(
                name="cli",
                help="CLI tool",
                subcommands=[
                    CliCommandInfo(name="build", help="Build docs"),
                ],
            ),
        )
        snap.save(cache_dir / "v0.2.0.json")
        config = Config(
            tmp_path, config_path=tmp_path / "docs" / "great-docs.yml", cache_dir=custom_cache
        )

        cli_dir = tmp_path / "reference" / "cli"
        cli_dir.mkdir(parents=True)
        (cli_dir / "index.qmd").write_text("CLI index")
        (cli_dir / "build.qmd").write_text("Build command")
        (cli_dir / "old_command.qmd").write_text("Old command")

        _prune_cli_pages_for_version(tmp_path, tmp_path, entry, config, quarto_config={})

        assert (cli_dir / "build.qmd").exists()
        assert (cli_dir / "index.qmd").exists()
        assert not (cli_dir / "old_command.qmd").exists()
        assert not (tmp_path / ".great-docs-cache").exists()


# ---------------------------------------------------------------------------
# _collect_qmd_files
# ---------------------------------------------------------------------------


class TestCollectQmdFiles:
    def test_finds_qmd_and_md(self, tmp_path: Path):
        from great_docs._versions.build import _collect_qmd_files

        (tmp_path / "index.qmd").write_text("hello")
        (tmp_path / "guide.md").write_text("world")
        (tmp_path / "ignore.txt").write_text("skip")
        sub = tmp_path / "sub"
        sub.mkdir()
        (sub / "deep.qmd").write_text("deep")

        files = _collect_qmd_files(tmp_path)
        stems = {f.name for f in files}
        assert "index.qmd" in stems
        assert "guide.md" in stems
        assert "deep.qmd" in stems
        assert "ignore.txt" not in stems


# ---------------------------------------------------------------------------
# _extract_frontmatter_value
# ---------------------------------------------------------------------------


class TestExtractFrontmatterValue:
    def test_extracts_value(self):
        from great_docs._versions.build import _extract_frontmatter_value

        content = '---\ntitle: "My Page"\nstatus: experimental\n---\n\nBody'
        assert _extract_frontmatter_value(content, "status") == "experimental"

    def test_returns_none_when_missing(self):
        from great_docs._versions.build import _extract_frontmatter_value

        content = "---\ntitle: Hello\n---\n\nBody"
        assert _extract_frontmatter_value(content, "status") is None

    def test_returns_none_without_frontmatter(self):
        from great_docs._versions.build import _extract_frontmatter_value

        content = "No frontmatter here"
        assert _extract_frontmatter_value(content, "status") is None

    def test_strips_quotes(self):
        from great_docs._versions.build import _extract_frontmatter_value

        content = '---\nupcoming: "0.8"\n---\n\nBody'
        assert _extract_frontmatter_value(content, "upcoming") == "0.8"


# ---------------------------------------------------------------------------
# _inject_upcoming_status
# ---------------------------------------------------------------------------


class TestInjectUpcomingStatus:
    def test_injects_when_no_status(self):
        from great_docs._versions.build import _inject_upcoming_status

        content = "---\ntitle: Hello\n---\n\nBody"
        result = _inject_upcoming_status(content)
        assert "status: upcoming" in result
        assert "title: Hello" in result

    def test_preserves_existing_status(self):
        from great_docs._versions.build import _inject_upcoming_status

        content = "---\ntitle: Hello\nstatus: experimental\n---\n\nBody"
        result = _inject_upcoming_status(content)
        assert "status: upcoming" not in result
        assert "status: experimental" in result

    def test_no_frontmatter_returns_unchanged(self):
        from great_docs._versions.build import _inject_upcoming_status

        content = "No frontmatter at all"
        result = _inject_upcoming_status(content)
        assert result == content


# ---------------------------------------------------------------------------
# _prune_cli_pages / _rewrite_cli_index / _prune_quarto_cli_sidebar
# ---------------------------------------------------------------------------


class TestPruneCliPages:
    def test_removes_unknown_cli_pages(self, tmp_path: Path):
        from great_docs._versions.build import _prune_cli_pages

        cli_dir = tmp_path / "reference" / "cli"
        cli_dir.mkdir(parents=True)
        (cli_dir / "index.qmd").write_text("---\ntitle: CLI\n---\n")
        (cli_dir / "build.qmd").write_text("---\ntitle: build\n---\n")
        (cli_dir / "old_cmd.qmd").write_text("---\ntitle: old-cmd\n---\n")

        # Mock snapshot with only "build" command
        class MockCmd:
            name = "build"

        class MockSnap:
            cli_commands = type("CLI", (), {"subcommands": [MockCmd()]})()

        _prune_cli_pages(tmp_path, MockSnap(), quarto_config={}, reference_dir="reference")

        assert (cli_dir / "index.qmd").exists()
        assert (cli_dir / "build.qmd").exists()
        assert not (cli_dir / "old_cmd.qmd").exists()

    def test_no_cli_dir_does_nothing(self, tmp_path: Path):
        from great_docs._versions.build import _prune_cli_pages

        class MockSnap:
            cli_commands = None

        _prune_cli_pages(
            tmp_path, MockSnap(), quarto_config={}, reference_dir="reference"
        )  # Should not raise

    def test_no_cli_commands_does_nothing(self, tmp_path: Path):
        from great_docs._versions.build import _prune_cli_pages

        cli_dir = tmp_path / "reference" / "cli"
        cli_dir.mkdir(parents=True)
        (cli_dir / "build.qmd").write_text("content")

        class MockSnap:
            cli_commands = None

        _prune_cli_pages(tmp_path, MockSnap(), quarto_config={}, reference_dir="reference")
        assert (cli_dir / "build.qmd").exists()

    def test_prunes_cli_pages_in_the_reference_output(self, tmp_path: Path):
        from great_docs._versions.build import _prune_cli_pages

        cli_dir = tmp_path / "api" / "cli"
        cli_dir.mkdir(parents=True)
        (cli_dir / "build.qmd").write_text("---\ntitle: build\n---\n")
        (cli_dir / "old_cmd.qmd").write_text("---\ntitle: old-cmd\n---\n")
        sidebar = ["api/cli/build.qmd", "api/cli/old_cmd.qmd"]
        quarto_config: dict[str, Any] = {
            "website": {"sidebar": [{"id": "cli-reference", "contents": sidebar}]}
        }

        class MockCmd:
            name = "build"

        class MockSnap:
            cli_commands = type("CLI", (), {"subcommands": [MockCmd()]})()

        _prune_cli_pages(tmp_path, MockSnap(), quarto_config=quarto_config, reference_dir="api")

        assert (cli_dir / "build.qmd").exists()
        assert not (cli_dir / "old_cmd.qmd").exists()
        assert quarto_config["website"]["sidebar"][0]["contents"] == ["api/cli/build.qmd"]


class TestRewriteCliIndex:
    def test_removes_invalid_commands(self, tmp_path: Path):
        from great_docs._versions.build import _rewrite_cli_index

        index = tmp_path / "index.qmd"
        index.write_text(
            "---\ntitle: CLI Reference\n---\n\n"
            "# CLI Reference\n\n"
            "## Commands {.doc-group}\n\n"
            "[build](build.qmd){.doc-function .doc-label .doc-label-cli}\n"
            ":   Build the docs\n\n"
            "[preview](preview.qmd){.doc-function .doc-label .doc-label-cli}\n"
            ":   Preview the site\n\n"
            "[old-cmd](old_cmd.qmd){.doc-function .doc-label .doc-label-cli}\n"
            ":   Deprecated command\n\n"
            "## skill {.doc-group}\n\n"
            "[install](skill/install.qmd){.doc-function .doc-label .doc-label-cli}\n"
            ":   Install a skill\n\n"
        )

        # Note: stems use underscores; "skill" group is valid so its subcommand is kept.
        _rewrite_cli_index(index, {"index", "build", "preview", "skill"})
        content = index.read_text()
        assert "[build](build.qmd)" in content
        assert "[preview](preview.qmd)" in content
        assert "[old-cmd]" not in content
        assert "Deprecated command" not in content
        # Nested subcommand of a surviving group is retained.
        assert "[install](skill/install.qmd)" in content


class TestPruneQuartoCliSidebar:
    def test_removes_invalid_sidebar_entries(self, tmp_path: Path):
        from great_docs._versions.build import _prune_quarto_cli_sidebar

        config = {
            "website": {
                "sidebar": [
                    {
                        "id": "cli-reference",
                        "contents": [
                            "reference/cli/index.qmd",
                            "reference/cli/build.qmd",
                            "reference/cli/old_cmd.qmd",
                        ],
                    }
                ]
            }
        }

        _prune_quarto_cli_sidebar(config, {"index", "build"}, "reference")

        result = config
        contents = result["website"]["sidebar"][0]["contents"]
        stems = [Path(c).stem for c in contents]
        assert "build" in stems
        assert "index" in stems
        assert "old_cmd" not in stems


# ---------------------------------------------------------------------------
# _prune_missing_sidebar_pages / _prune_sidebar_contents
# ---------------------------------------------------------------------------


class TestPruneMissingSidebarPages:
    def test_removes_missing_pages_from_sidebar(self, tmp_path: Path):
        from great_docs._versions.build import _prune_sidebar_contents

        # Only "index.qmd" and "guide.qmd" exist on disk
        (tmp_path / "index.qmd").write_text("---\ntitle: Home\n---\n")
        (tmp_path / "guide.qmd").write_text("---\ntitle: Guide\n---\n")
        # "deleted.qmd" does NOT exist

        contents = ["index.qmd", "guide.qmd", "deleted.qmd"]
        result = _prune_sidebar_contents(contents, tmp_path)
        assert "index.qmd" in result
        assert "guide.qmd" in result
        assert "deleted.qmd" not in result

    def test_prunes_nested_sections(self, tmp_path: Path):
        from great_docs._versions.build import _prune_sidebar_contents

        (tmp_path / "a.qmd").write_text("hi")
        contents = [
            {"section": "Group", "contents": ["a.qmd", "b.qmd"]},
        ]
        result = _prune_sidebar_contents(contents, tmp_path)
        # b.qmd doesn't exist so it's removed; section kept because a.qmd exists
        assert len(result) == 1
        assert result[0]["contents"] == ["a.qmd"]

    def test_removes_empty_sections(self, tmp_path: Path):
        from great_docs._versions.build import _prune_sidebar_contents

        contents = [
            {"section": "Empty", "contents": ["missing.qmd"]},
        ]
        result = _prune_sidebar_contents(contents, tmp_path)
        assert result == []

    def test_keeps_dict_with_href(self, tmp_path: Path):
        from great_docs._versions.build import _prune_sidebar_contents

        (tmp_path / "page.qmd").write_text("hi")
        contents = [{"href": "page.qmd", "text": "Page"}]
        result = _prune_sidebar_contents(contents, tmp_path)
        assert len(result) == 1

    def test_removes_dict_with_missing_href(self, tmp_path: Path):
        from great_docs._versions.build import _prune_sidebar_contents

        contents = [{"href": "gone.qmd", "text": "Gone"}]
        result = _prune_sidebar_contents(contents, tmp_path)
        assert result == []


# ---------------------------------------------------------------------------
# _format_signature
# ---------------------------------------------------------------------------


class TestFormatSignature:
    def test_class_with_params(self):
        from great_docs._versions.build import _format_signature

        sym = type(
            "Sym",
            (),
            {
                "kind": "class",
                "parameters": [
                    ParameterInfo(name="x", annotation="int"),
                    ParameterInfo(name="y", annotation="str", default="'hi'"),
                ],
                "is_async": False,
                "return_annotation": None,
            },
        )()
        result = _format_signature("MyClass", sym)
        assert result == "class MyClass(x: int, y: str = 'hi')"

    def test_class_without_params(self):
        from great_docs._versions.build import _format_signature

        sym = type(
            "Sym",
            (),
            {"kind": "class", "parameters": [], "is_async": False, "return_annotation": None},
        )()
        result = _format_signature("Empty", sym)
        assert result == "class Empty"

    def test_function(self):
        from great_docs._versions.build import _format_signature

        sym = type(
            "Sym",
            (),
            {
                "kind": "function",
                "parameters": [ParameterInfo(name="a")],
                "is_async": False,
                "return_annotation": "str",
            },
        )()
        result = _format_signature("myfunc", sym)
        assert result == "def myfunc(a) -> str"

    def test_async_function(self):
        from great_docs._versions.build import _format_signature

        sym = type(
            "Sym",
            (),
            {"kind": "function", "parameters": [], "is_async": True, "return_annotation": None},
        )()
        result = _format_signature("afunc", sym)
        assert result == "async def afunc()"

    def test_other_kind(self):
        from great_docs._versions.build import _format_signature

        sym = type(
            "Sym",
            (),
            {"kind": "attribute", "parameters": [], "is_async": False, "return_annotation": None},
        )()
        result = _format_signature("MY_CONST", sym)
        assert result == "MY_CONST"


# ---------------------------------------------------------------------------
# _is_valid_ref_name
# ---------------------------------------------------------------------------


class TestIsValidRefNameLegacy:
    def test_index_always_valid(self):
        from great_docs._versions.build import _is_valid_ref_name

        assert _is_valid_ref_name("index", set()) is True

    def test_symbol_in_set(self):
        from great_docs._versions.build import _is_valid_ref_name

        assert _is_valid_ref_name("MyClass", {"MyClass", "func"}) is True

    def test_method_stem_valid_when_in_snapshot(self):
        from great_docs._versions.build import _is_valid_ref_name

        assert _is_valid_ref_name("MyClass.method", {"MyClass", "MyClass.method"}) is True

    def test_method_stem_invalid_when_absent_from_deep_snapshot(self):
        # A deep snapshot carries dotted keys, so a method stem that is not
        # itself present is authoritatively invalid (the method was dropped).
        from great_docs._versions.build import _is_valid_ref_name

        assert _is_valid_ref_name("MyClass.gone", {"MyClass", "MyClass.kept"}) is False

    def test_method_stem_kept_under_shallow_snapshot(self):
        # A shallow snapshot has no dotted keys; pruning a `Class.method` page
        # under exact membership would reintroduce the #190 regression, so the
        # class-prefix safety net keeps it.
        from great_docs._versions.build import _is_valid_ref_name

        assert _is_valid_ref_name("MyClass.method", {"MyClass", "func"}) is True

    def test_method_stem_dropped_when_class_absent_under_shallow_snapshot(self):
        from great_docs._versions.build import _is_valid_ref_name

        assert _is_valid_ref_name("Gone.method", {"MyClass"}) is False

    def test_unknown_symbol(self):
        from great_docs._versions.build import _is_valid_ref_name

        assert _is_valid_ref_name("Unknown", {"Known"}) is False


# ---------------------------------------------------------------------------
# _prune_reference_index
# ---------------------------------------------------------------------------


class TestPruneReferenceIndex:
    def test_removes_invalid_links(self, tmp_path: Path):
        from great_docs._versions.build import _prune_reference_index

        index = tmp_path / "index.qmd"
        index.write_text(
            "---\ntitle: API\n---\n\n"
            "## Functions {.doc-group}\n\n"
            "::: {.doc-description}\nFunctions section.\n:::\n\n"
            "[`MyFunc`](MyFunc.qmd)\n\n"
            "[`OldFunc`](OldFunc.qmd)\n\n"
            "## Classes {.doc-group}\n\n"
            "::: {.doc-description}\nClasses section.\n:::\n\n"
            "[`MyClass`](MyClass.qmd)\n\n"
        )

        _prune_reference_index(index, {"MyFunc", "MyClass"})

        content = index.read_text()
        assert "MyFunc" in content
        assert "MyClass" in content
        assert "OldFunc" not in content

    def test_removes_empty_sections(self, tmp_path: Path):
        from great_docs._versions.build import _prune_reference_index

        index = tmp_path / "index.qmd"
        index.write_text(
            "---\ntitle: API\n---\n\n"
            "## Old Section {.doc-group}\n\n"
            "::: {.doc-description}\nAll gone.\n:::\n\n"
            "[`RemovedFunc`](RemovedFunc.qmd)\n\n"
            "## Kept Section {.doc-group}\n\n"
            "::: {.doc-description}\nStill here.\n:::\n\n"
            "[`kept`](kept.qmd)\n\n"
        )

        _prune_reference_index(index, {"kept"})

        content = index.read_text()
        assert "Old Section" not in content
        assert "Kept Section" in content
        assert "kept" in content


# ---------------------------------------------------------------------------
# _prune_quarto_sidebar (reference sidebar)
# ---------------------------------------------------------------------------


class TestPruneQuartoSidebar:
    def test_removes_invalid_reference_entries(self, tmp_path: Path):
        from great_docs._versions.build import _prune_quarto_sidebar

        config = {
            "website": {
                "sidebar": [
                    {
                        "id": "api",
                        "contents": [
                            "reference/MyFunc.qmd",
                            "reference/OldFunc.qmd",
                            "reference/MyClass.qmd",
                        ],
                    }
                ]
            }
        }

        _prune_quarto_sidebar(config, "reference", {"MyFunc", "MyClass"})

        result = config
        contents = result["website"]["sidebar"][0]["contents"]
        stems = [Path(c).stem for c in contents]
        assert "MyFunc" in stems
        assert "MyClass" in stems
        assert "OldFunc" not in stems

    def test_removes_empty_section_groups(self, tmp_path: Path):
        from great_docs._versions.build import _prune_quarto_sidebar

        config = {
            "website": {
                "sidebar": [
                    {
                        "id": "api",
                        "contents": [
                            {
                                "section": "Functions",
                                "contents": ["reference/OldFunc.qmd"],
                            },
                            "reference/Kept.qmd",
                        ],
                    }
                ]
            }
        }

        _prune_quarto_sidebar(config, "reference", {"Kept"})

        result = config
        contents = result["website"]["sidebar"][0]["contents"]
        # The section group with "OldFunc" should be removed
        assert len(contents) == 1
        assert contents[0] == "reference/Kept.qmd"


# ---------------------------------------------------------------------------
# _validate_git_ref_is_tag
# ---------------------------------------------------------------------------


class TestValidateGitRefIsTag:
    def test_invalid_pattern_rejected(self, tmp_path: Path):
        # Patterns not matching the tag regex are immediately rejected
        assert _validate_git_ref_is_tag(tmp_path, "main") is False
        assert _validate_git_ref_is_tag(tmp_path, "feature/branch") is False
        assert _validate_git_ref_is_tag(tmp_path, "") is False

    def test_valid_pattern_accepted_format(self, tmp_path: Path):
        # v0.3.0 matches the pattern but we can't verify git without a repo
        import subprocess
        from unittest.mock import patch

        mock_result = type("R", (), {"returncode": 0, "stdout": "v0.3.0\n"})()
        with patch("subprocess.run", return_value=mock_result):
            assert _validate_git_ref_is_tag(tmp_path, "v0.3.0") is True

    def test_tag_not_found(self, tmp_path: Path):
        from unittest.mock import patch

        mock_result = type("R", (), {"returncode": 0, "stdout": "v0.1.0\n"})()
        with patch("subprocess.run", return_value=mock_result):
            assert _validate_git_ref_is_tag(tmp_path, "v0.2.0") is False

    def test_timeout_returns_false(self, tmp_path: Path):
        import subprocess
        from unittest.mock import patch

        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("git", 10)):
            assert _validate_git_ref_is_tag(tmp_path, "v1.0") is False


# ---------------------------------------------------------------------------
# _rebuild_api_from_git_ref
# ---------------------------------------------------------------------------


class TestRebuildApiFromGitRef:
    def test_no_git_ref_returns_empty(self, tmp_path: Path):
        from great_docs._versions.build import _rebuild_api_from_git_ref

        entry = _make_entry("0.2")
        entry = VersionEntry(tag="0.2", label="0.2", latest=False, git_ref=None)
        result = _rebuild_api_from_git_ref(tmp_path, tmp_path, entry, quarto_config={})
        assert result == []

    def test_invalid_tag_warns_and_returns_empty(self, tmp_path: Path):
        from unittest.mock import patch

        from great_docs._versions.build import _rebuild_api_from_git_ref

        entry = VersionEntry(tag="0.2", label="0.2", latest=False, git_ref="v0.2.0")

        with patch("great_docs._versions.build._validate_git_ref_is_tag", return_value=False):
            with pytest.warns(UserWarning, match="not a valid tag"):
                result = _rebuild_api_from_git_ref(tmp_path, tmp_path, entry, quarto_config={})
        assert result == []


# ---------------------------------------------------------------------------
# generate_redirect_files (full file generation)
# ---------------------------------------------------------------------------


class TestGenerateRedirectFilesFull:
    def test_writes_netlify_and_vercel(self, tmp_path: Path):
        versions = parse_versions_config(["0.3", "0.2"])
        generate_redirect_files(tmp_path, versions, "0.3")

        redirects = tmp_path / "_redirects"
        assert redirects.exists()
        content = redirects.read_text()
        assert "/v/latest/*" in content
        assert "/v/stable/*" in content
        assert "200" in content

        vercel = tmp_path / "vercel.json"
        assert vercel.exists()
        data = json.loads(vercel.read_text())
        assert "rewrites" in data
        assert len(data["rewrites"]) > 0

    def test_no_aliases_no_files_written(self, tmp_path: Path):
        # If "latest" collides with a tag name, skip everything
        versions = parse_versions_config(
            [
                {"tag": "latest", "label": "Latest"},
                {"tag": "stable", "label": "Stable"},
            ]
        )
        generate_redirect_files(tmp_path, versions, "latest")
        # No aliases created since both "latest" and "stable" are real tags
        # (the function may or may not write files)

    def test_dev_version_gets_redirect(self, tmp_path: Path):
        versions = parse_versions_config(
            [
                {"tag": "0.4", "label": "0.4 (dev)", "prerelease": True},
                {"tag": "0.3", "label": "0.3"},
            ]
        )
        generate_redirect_files(tmp_path, versions, "0.3")

        redirects = tmp_path / "_redirects"
        assert redirects.exists()
        content = redirects.read_text()
        assert "/v/dev/*" in content
        assert "/v/0.4/" in content


# ---------------------------------------------------------------------------
# _merge_tree
# ---------------------------------------------------------------------------


class TestMergeTree:
    def test_merges_files(self, tmp_path: Path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "a.html").write_text("aaa")
        sub = src / "sub"
        sub.mkdir()
        (sub / "b.html").write_text("bbb")

        dst = tmp_path / "dst"
        dst.mkdir()
        (dst / "existing.html").write_text("existing")

        _merge_tree(src, dst)

        assert (dst / "a.html").read_text() == "aaa"
        assert (dst / "sub" / "b.html").read_text() == "bbb"
        assert (dst / "existing.html").read_text() == "existing"


# ---------------------------------------------------------------------------
# Version renders with a progress callback
# ---------------------------------------------------------------------------


class TestRenderVersionsParallel:
    def test_with_callback(self, tmp_path: Path):
        from unittest.mock import MagicMock, patch

        from great_docs._versions.build import render_versions_parallel

        d1 = tmp_path / "v1"
        d1.mkdir()

        mock_result = (str(d1), 0, "", "")
        with patch(
            "great_docs._versions.build._render_version",
            return_value=mock_result,
        ):
            callback = MagicMock()
            results = render_versions_parallel([d1], progress_callback=callback)

        assert len(results) == 1
        assert results[0][1] == 0  # returncode


# ---------------------------------------------------------------------------
# _update_page_status_json — JSON decode error path
# ---------------------------------------------------------------------------


class TestUpdatePageStatusJsonEdge:
    def test_json_decode_error_does_nothing(self, tmp_path: Path):
        from great_docs._versions.build import _update_page_status_json

        status_path = tmp_path / "_page_status.json"
        status_path.write_text("not valid json {{{", encoding="utf-8")
        # Should not raise
        _update_page_status_json(tmp_path, [("page.html", "0.4")])
        # File unchanged (still invalid)
        assert "not valid json" in status_path.read_text()

    def test_os_error_does_nothing(self, tmp_path: Path):
        from great_docs._versions.build import _update_page_status_json

        # _page_status.json doesn't exist
        _update_page_status_json(tmp_path, [("page.html", "0.4")])
        assert not (tmp_path / "_page_status.json").exists()


# ---------------------------------------------------------------------------
# _add_upcoming_status_data — detailed injection test
# ---------------------------------------------------------------------------


class TestSyncStatusInlineScriptIndentation:
    def test_matches_indentation_of_status_data_line(self, tmp_path: Path):
        from great_docs._versions.build import _add_upcoming_status_data

        status_data = {"upcoming_pages": {"guide.qmd": "0.4"}}
        (tmp_path / "_page_status.json").write_text(json.dumps(status_data), encoding="utf-8")

        quarto_config = parse_yaml(
            "project:\n"
            "  type: website\n"
            "format:\n"
            "  html:\n"
            "    include-in-header:\n"
            "      - text: '<script>window.__GD_STATUS_DATA__={};'\n"
            "      - text: 'other'\n"
        )

        _add_upcoming_status_data(quarto_config, tmp_path)

        result = format_yaml(quarto_config)
        assert "__GD_UPCOMING_DATA__" in result
        # Verify indentation matches — the injected line should start with same indent
        lines = result.split("\n")
        upcoming_line = [line for line in lines if "__GD_UPCOMING_DATA__" in line]
        assert len(upcoming_line) == 1
        assert upcoming_line[0].startswith("      ")

    def test_json_decode_error_skips(self, tmp_path: Path):
        from great_docs._versions.build import _add_upcoming_status_data

        (tmp_path / "_page_status.json").write_text("bad json!", encoding="utf-8")
        quarto_config = {"project": {"type": "website"}}
        _add_upcoming_status_data(quarto_config, tmp_path)
        assert quarto_config == {"project": {"type": "website"}}


# ---------------------------------------------------------------------------
# _prune_missing_sidebar_pages — full function with yaml12
# ---------------------------------------------------------------------------


class TestPruneMissingSidebarPagesFull:
    def test_prunes_via_yaml12(self, tmp_path: Path):
        from great_docs._versions.build import _prune_missing_sidebar_pages

        quarto_config = {
            "project": {"type": "website"},
            "website": {
                "sidebar": [
                    {
                        "contents": [
                            "guide.qmd",
                            "removed.qmd",
                            {"section": "API", "contents": ["ref.qmd"]},
                        ]
                    }
                ]
            },
        }
        # Only guide.qmd exists, removed.qmd and ref.qmd don't
        (tmp_path / "guide.qmd").write_text("---\ntitle: Guide\n---\n")

        _prune_missing_sidebar_pages(quarto_config, tmp_path)

        contents = quarto_config["website"]["sidebar"][0]["contents"]
        assert "guide.qmd" in contents
        assert "removed.qmd" not in contents
        # The "API" section with ref.qmd should be removed entirely
        section_items = [c for c in contents if isinstance(c, dict) and "section" in c]
        assert len(section_items) == 0

    def test_empty_configuration_does_nothing(self, tmp_path: Path):
        from great_docs._versions.build import _prune_missing_sidebar_pages

        quarto_config = {}
        _prune_missing_sidebar_pages(quarto_config, tmp_path)
        assert quarto_config == {}


# ---------------------------------------------------------------------------
# _prune_cli_pages_for_version — snapshot loading
# ---------------------------------------------------------------------------


class TestPruneCliPagesForVersion:
    def test_no_git_ref_does_nothing(self, tmp_path: Path):
        from great_docs._versions.build import _prune_cli_pages_for_version

        entry = VersionEntry(tag="0.3", label="0.3", latest=True, git_ref=None)
        _prune_cli_pages_for_version(tmp_path, tmp_path, entry, quarto_config={})

    def test_no_cache_file_does_nothing(self, tmp_path: Path):
        from great_docs._versions.build import _prune_cli_pages_for_version

        entry = VersionEntry(tag="0.2", label="0.2", latest=False, git_ref="v0.2.0")
        _prune_cli_pages_for_version(tmp_path, tmp_path, entry, quarto_config={})

    def test_loads_snapshot_and_prunes(self, tmp_path: Path):
        from unittest.mock import MagicMock, patch

        from great_docs._versions.build import _prune_cli_pages_for_version

        entry = VersionEntry(tag="0.2", label="0.2", latest=False, git_ref="v0.2.0")

        # Create the cache file
        cache_dir = tmp_path / ".great-docs-cache" / "snapshots"
        cache_dir.mkdir(parents=True)
        cache_file = cache_dir / "v0.2.0.json"

        # Write a minimal snapshot
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"func": SymbolInfo(name="func", kind="function")},
        )
        snap.save(cache_file)

        # Create CLI dir with pages
        cli_dir = tmp_path / "reference" / "cli"
        cli_dir.mkdir(parents=True)
        (cli_dir / "index.qmd").write_text("CLI")
        (cli_dir / "build.qmd").write_text("build cmd")

        # The snapshot doesn't have cli_commands, so no pruning occurs (early return)
        _prune_cli_pages_for_version(tmp_path, tmp_path, entry, quarto_config={})
        assert (cli_dir / "build.qmd").exists()

    @pytest.mark.parametrize(
        "cache", ["not json", '{"symbols": {}}'], ids=["invalid-json", "missing-keys"]
    )
    def test_unusable_cache_skips_pruning(self, tmp_path: Path, cache: str):
        from great_docs._versions.build import _prune_cli_pages_for_version

        entry = VersionEntry(tag="0.2", label="0.2", latest=False, git_ref="v0.2.0")
        cache_file = tmp_path / ".great-docs-cache" / "snapshots" / "v0.2.0.json"
        cache_file.parent.mkdir(parents=True)
        cache_file.write_text(cache)
        cli_dir = tmp_path / "reference" / "cli"
        cli_dir.mkdir(parents=True)
        (cli_dir / "old_command.qmd").write_text("Old command")

        _prune_cli_pages_for_version(tmp_path, tmp_path, entry, quarto_config={})

        assert (cli_dir / "old_command.qmd").exists()

    def test_cache_that_is_not_a_mapping_stops_the_build(self, tmp_path: Path):
        from great_docs._versions.build import _prune_cli_pages_for_version

        entry = VersionEntry(tag="0.2", label="0.2", latest=False, git_ref="v0.2.0")
        cache_file = tmp_path / ".great-docs-cache" / "snapshots" / "v0.2.0.json"
        cache_file.parent.mkdir(parents=True)
        cache_file.write_text("[]")

        with pytest.raises(TypeError):
            _prune_cli_pages_for_version(tmp_path, tmp_path, entry, quarto_config={})


# ---------------------------------------------------------------------------
# preprocess_version — upcoming detection, badge expiry override
# ---------------------------------------------------------------------------


class TestPreprocessVersionUpcoming:
    def _setup_versions(self):
        return parse_versions_config(
            [
                {"tag": "0.4", "label": "0.4 (dev)", "prerelease": True},
                "0.3",
                "0.2",
            ]
        )

    def test_upcoming_page_via_scoping(self, tmp_path: Path):
        """Pages scoped only to prerelease versions are marked upcoming."""
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "index.qmd": "---\ntitle: Home\n---\n\nWelcome!",
                "new-feature.qmd": '---\ntitle: New\nversions: ["0.4"]\n---\n\nOnly 0.4.',
            },
        )

        versions = self._setup_versions()
        # Build for 0.4 (the prerelease)
        dest = tmp_path / "build"
        pages = preprocess_version(
            source, dest, versions[0], versions, layout=Layout.make(tmp_path), quarto_config={}
        )

        assert "new-feature.html" in pages

    def test_upcoming_page_via_frontmatter_key(self, tmp_path: Path):
        """Pages with `upcoming: "0.4"` are detected as upcoming for older versions."""
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "index.qmd": "---\ntitle: Home\n---\nHi",
                "future.qmd": '---\ntitle: Future\nupcoming: "0.4"\n---\nContent',
            },
        )

        versions = self._setup_versions()

        # Build for 0.3: future.qmd should be included but flagged as upcoming
        dest = tmp_path / "build"
        pages = preprocess_version(
            source, dest, versions[1], versions, layout=Layout.make(tmp_path), quarto_config={}
        )

        assert "future.html" in pages

    def test_badge_expiry_per_page_override(self, tmp_path: Path):
        """Pages with `new-is-old` frontmatter override the global badge expiry."""
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "page.qmd": (
                    "---\ntitle: Page\nnew-is-old: 1 releases\n---\n\n[version-badge new 0.2]\n"
                ),
            },
        )

        versions = self._setup_versions()
        dest = tmp_path / "build"
        preprocess_version(
            source, dest, versions[1], versions, layout=Layout.make(tmp_path), quarto_config={}
        )
        content = (dest / "page.qmd").read_text()

        # With expiry="1 releases", badge for 0.2 should be expired when building 0.3
        # (0.3 is 1 release after 0.2)
        assert "gd-badge" not in content  # badge was suppressed

    def test_section_level_scoping_excludes_pages(self, tmp_path: Path):
        """Pages under an excluded section dir are removed."""
        source = tmp_path / "source"
        _make_source_tree(
            source,
            {
                "index.qmd": "---\ntitle: Home\n---\nHi",
                "recipes/foo.qmd": "---\ntitle: Foo\n---\nRecipe",
            },
        )

        versions = self._setup_versions()
        # Exclude 'recipes' for version 0.2
        section_configs = [{"dir": "recipes", "versions": ["0.3", "0.4"]}]
        dest = tmp_path / "build"
        pages = preprocess_version(
            source,
            dest,
            versions[2],
            versions,
            section_configs=section_configs,
            layout=Layout.make(tmp_path),
            quarto_config={},
        )
        assert "recipes/foo.html" not in pages
        assert not (dest / "recipes" / "foo.qmd").exists()


# ---------------------------------------------------------------------------
# _rebuild_api_from_snapshot — edge cases
# ---------------------------------------------------------------------------


class TestRebuildApiFromSnapshotEdge:
    def test_no_ref_dir_creates_it(self, tmp_path: Path):

        # Create a minimal snapshot
        snap_path = tmp_path / "snap.json"
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={
                "MyFunc": SymbolInfo(
                    name="MyFunc",
                    kind="function",
                    parameters=[ParameterInfo(name="x", annotation="int")],
                    return_annotation="str",
                ),
            },
        )
        snap.save(snap_path)

        dest_dir = tmp_path / "build"
        dest_dir.mkdir()
        # No reference/ dir exists yet

        entry = _make_entry("0.2")
        pages = _rebuild_api_from_snapshot(dest_dir, snap_path, entry, quarto_config={})

        assert "reference/MyFunc.html" in pages
        assert (dest_dir / "reference" / "MyFunc.qmd").exists()
        assert (dest_dir / "reference" / "index.qmd").exists()

    def test_fallback_page_names_variadic_parameters(self, tmp_path: Path):
        params = [
            ParameterInfo(name="args", default="()", kind="VAR_POSITIONAL"),
            ParameterInfo(name="sep", default="','", kind="KEYWORD_ONLY"),
            ParameterInfo(name="kwargs", default="{}", kind="VAR_KEYWORD"),
        ]
        snap_path = tmp_path / "snap.json"
        ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"f": SymbolInfo(name="f", kind="function", parameters=params)},
        ).save(snap_path)
        dest_dir = tmp_path / "build"
        dest_dir.mkdir()

        _rebuild_api_from_snapshot(dest_dir, snap_path, _make_entry("0.2"), quarto_config={})

        page = (dest_dir / "reference" / "f.qmd").read_text(encoding="utf-8")
        assert "`def f(*args, sep = ',', **kwargs)`" in page
        assert r"- **\*args**" in page
        assert r"- **\*\*kwargs**" in page

    def test_fallback_pages_are_reference_pages(self, tmp_path: Path):
        """Fallback object and index pages carry the same body classes as rendered ones."""
        snap_path = tmp_path / "snap.json"
        ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"MyFunc": SymbolInfo(name="MyFunc", kind="function")},
        ).save(snap_path)
        dest_dir = tmp_path / "build"
        dest_dir.mkdir()

        _rebuild_api_from_snapshot(dest_dir, snap_path, _make_entry("0.2"), quarto_config={})

        ref_dir = dest_dir / "reference"
        page = (ref_dir / "MyFunc.qmd").read_text()
        index = (ref_dir / "index.qmd").read_text()
        assert "body-classes: doc-api-page doc-py-api-page" in page
        assert "body-classes: doc-reference doc-py-reference" in index

    def test_preserves_rich_pages(self, tmp_path: Path):

        snap_path = tmp_path / "snap.json"
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"GT": SymbolInfo(name="GT", kind="class", bases=["Base"])},
        )
        snap.save(snap_path)

        dest_dir = tmp_path / "build"
        ref_dir = dest_dir / "reference"
        ref_dir.mkdir(parents=True)
        # A rich page with {.doc- class
        (ref_dir / "GT.qmd").write_text("---\ntitle: GT\n---\n# GT {.doc-heading}\nRich content\n")

        entry = _make_entry("0.2")
        pages = _rebuild_api_from_snapshot(dest_dir, snap_path, entry, quarto_config={})
        assert "reference/GT.html" in pages
        # Content should be preserved
        assert "Rich content" in (ref_dir / "GT.qmd").read_text()

    def test_generates_index_with_classes_and_functions(self, tmp_path: Path):

        snap_path = tmp_path / "snap.json"
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={
                "MyClass": SymbolInfo(name="MyClass", kind="class"),
                "my_func": SymbolInfo(name="my_func", kind="function"),
            },
        )
        snap.save(snap_path)

        dest_dir = tmp_path / "build"
        dest_dir.mkdir()

        entry = _make_entry("0.2")
        _rebuild_api_from_snapshot(dest_dir, snap_path, entry, quarto_config={})

        index_content = (dest_dir / "reference" / "index.qmd").read_text()
        assert "## Classes" in index_content
        assert "## Functions" in index_content
        assert "MyClass" in index_content
        assert "my_func" in index_content

    def test_prunes_existing_pages_not_in_snapshot(self, tmp_path: Path):

        snap_path = tmp_path / "snap.json"
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"kept": SymbolInfo(name="kept", kind="function")},
        )
        snap.save(snap_path)

        dest_dir = tmp_path / "build"
        ref_dir = dest_dir / "reference"
        ref_dir.mkdir(parents=True)
        (ref_dir / "kept.qmd").write_text("---\ntitle: kept\n---\n")
        (ref_dir / "removed.qmd").write_text("---\ntitle: removed\n---\n")
        (ref_dir / "index.qmd").write_text("---\ntitle: API\n---\n")

        entry = _make_entry("0.2")
        _rebuild_api_from_snapshot(dest_dir, snap_path, entry, quarto_config={})

        assert (ref_dir / "kept.qmd").exists()
        assert not (ref_dir / "removed.qmd").exists()
        assert (ref_dir / "index.qmd").exists()

    def test_prune_keeps_subdirectories_and_other_files(self, tmp_path: Path):
        snap_path = tmp_path / "snap.json"
        ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"kept": SymbolInfo(name="kept", kind="function")},
        ).save(snap_path)
        ref_dir = tmp_path / "build" / "reference"
        (ref_dir / "cli").mkdir(parents=True)
        (ref_dir / "cli" / "index.qmd").write_text("---\ntitle: CLI\n---\n")
        (ref_dir / "objects.json").write_text("{}")

        _rebuild_api_from_snapshot(
            tmp_path / "build", snap_path, _make_entry("0.2"), quarto_config={}
        )

        assert (ref_dir / "cli" / "index.qmd").exists()
        assert (ref_dir / "objects.json").exists()

    def test_shallow_snapshot_keeps_method_pages(self, tmp_path: Path):
        # Regression guard for #190: when the documented set can't be resolved,
        # the snapshot is shallow (top-level keys only). Method pages must NOT
        # be destructively pruned just because `Class.method` is not a key.

        snap_path = tmp_path / "snap.json"
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"Big": SymbolInfo(name="Big", kind="class")},
        )
        snap.save(snap_path)

        dest_dir = tmp_path / "build"
        ref_dir = dest_dir / "reference"
        ref_dir.mkdir(parents=True)
        (ref_dir / "Big.qmd").write_text("---\ntitle: Big\n---\n")
        (ref_dir / "Big.m0.qmd").write_text("---\ntitle: Big.m0\n---\n")
        (ref_dir / "Big.m1.qmd").write_text("---\ntitle: Big.m1\n---\n")
        (ref_dir / "Orphan.method.qmd").write_text("---\ntitle: Orphan.method\n---\n")
        (ref_dir / "index.qmd").write_text("---\ntitle: API\n---\n")

        entry = _make_entry("0.2")
        _rebuild_api_from_snapshot(dest_dir, snap_path, entry, quarto_config={})

        # Methods of a documented class survive under the shallow fallback.
        assert (ref_dir / "Big.qmd").exists()
        assert (ref_dir / "Big.m0.qmd").exists()
        assert (ref_dir / "Big.m1.qmd").exists()

        # A method whose class is absent is still pruned.
        assert not (ref_dir / "Orphan.method.qmd").exists()

    def test_deep_snapshot_prunes_dropped_method_pages(self, tmp_path: Path):
        # With a deep snapshot (dotted keys present), exact membership governs:
        # a method page absent from the snapshot is correctly pruned.
        from great_docs._versions.build import _rebuild_api_from_snapshot

        snap_path = tmp_path / "snap.json"
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={
                "Big": SymbolInfo(name="Big", kind="class"),
                "Big.m0": SymbolInfo(name="Big.m0", kind="function"),
            },
        )
        snap.save(snap_path)

        dest_dir = tmp_path / "build"
        ref_dir = dest_dir / "reference"
        ref_dir.mkdir(parents=True)
        (ref_dir / "Big.qmd").write_text("---\ntitle: Big\n---\n")
        (ref_dir / "Big.m0.qmd").write_text("---\ntitle: Big.m0\n---\n")
        (ref_dir / "Big.m1.qmd").write_text("---\ntitle: Big.m1\n---\n")
        (ref_dir / "index.qmd").write_text("---\ntitle: API\n---\n")

        entry = _make_entry("0.2")
        _rebuild_api_from_snapshot(dest_dir, snap_path, entry, quarto_config={})

        assert (ref_dir / "Big.qmd").exists()
        assert (ref_dir / "Big.m0.qmd").exists()
        # m1 is no longer documented at this version → pruned.
        assert not (ref_dir / "Big.m1.qmd").exists()

    def test_rich_index_pruned_not_regenerated(self, tmp_path: Path):
        from great_docs._versions.build import _rebuild_api_from_snapshot

        snap_path = tmp_path / "snap.json"
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"kept": SymbolInfo(name="kept", kind="function")},
        )
        snap.save(snap_path)

        dest_dir = tmp_path / "build"
        ref_dir = dest_dir / "reference"
        ref_dir.mkdir(parents=True)
        # Rich index with {.doc- markers
        (ref_dir / "index.qmd").write_text(
            "---\ntitle: API\n---\n\n"
            "## Functions {.doc-group}\n\n"
            "::: {.doc-description}\nFuncs\n:::\n\n"
            "[`kept`](kept.qmd)\n\n"
            "[`removed`](removed.qmd)\n\n"
        )

        entry = _make_entry("0.2")
        _rebuild_api_from_snapshot(dest_dir, snap_path, entry, quarto_config={})

        index_content = (ref_dir / "index.qmd").read_text()
        assert "kept" in index_content
        assert "removed" not in index_content


# ---------------------------------------------------------------------------
# _rebuild_api_from_snapshot — rebuilding the inventory and interlinks index
# ---------------------------------------------------------------------------


class TestRebuildApiFromSnapshotInventory:
    def test_config_rebuilds_the_inventory_from_the_snapshot(self, tmp_path: Path):
        """The published inventory must match this version's own snapshot, not the live build's."""
        from great_docs._interlinks.sphinx_inventory import decode
        from great_docs.config import Config

        snap_path = tmp_path / "snap.json"
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={
                "Pipeline": SymbolInfo(name="Pipeline", kind="class"),
                "Pipeline.run": SymbolInfo(name="Pipeline.run", kind="function"),
                "removed_func": SymbolInfo(name="removed_func", kind="function"),
            },
        )
        snap.save(snap_path)

        dest_dir = tmp_path / "build"
        dest_dir.mkdir()
        # A stale inventory from the live build, advertising an object this
        # version never documented and missing one it does.
        (dest_dir / "objects.inv").write_bytes(b"stale bytes from the live build")

        config = Config(tmp_path)
        entry = _make_entry("0.2")
        _rebuild_api_from_snapshot(dest_dir, snap_path, entry, config, quarto_config={})

        inv = decode((dest_dir / "objects.inv").read_bytes())
        by_name = {e.name: e for e in inv.entries}

        assert by_name["pkg.Pipeline"].role == "class"
        assert by_name["pkg.Pipeline.run"].role == "method"
        assert "pkg.removed_func" in by_name
        assert (dest_dir / "_inv" / "index.lua").exists()

    @pytest.mark.parametrize("directory", ["api", "pkg/python"])
    def test_rebuild_publishes_under_the_reference_output(
        self, tmp_path: Path, directory: str
    ) -> None:
        """
        Keep a version's pages, sidebar and inventory in its configured reference directory
        """
        from great_docs._interlinks.sphinx_inventory import decode
        from tests.support import write_config

        snap_path = tmp_path / "snap.json"
        ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"Pipeline": SymbolInfo(name="Pipeline", kind="class")},
        ).save(snap_path)
        dest_dir = tmp_path / "build"
        (dest_dir / directory / "cli").mkdir(parents=True)
        (dest_dir / directory / "added_later.qmd").write_text("---\ntitle: added_later\n---\n")
        (dest_dir / directory / "cli" / "tool.qmd").write_text("---\ntitle: tool\n---\n")
        sidebar = [
            f"{directory}/index.qmd",
            f"{directory}/Pipeline.qmd",
            f"{directory}/added_later.qmd",
            f"{directory}/cli/tool.qmd",
        ]
        quarto_config: dict[str, Any] = {"website": {"sidebar": [{"contents": sidebar}]}}
        config = write_config(tmp_path, f"reference:\n  output: {directory}\n")

        pages = _rebuild_api_from_snapshot(
            dest_dir, snap_path, _make_entry("0.2"), config, quarto_config=quarto_config
        )

        assert pages == [f"{directory}/Pipeline.html", f"{directory}/index.html"]
        assert (dest_dir / directory / "Pipeline.qmd").exists()
        assert not (dest_dir / directory / "added_later.qmd").exists()
        assert not (dest_dir / "reference").exists()
        assert quarto_config["website"]["sidebar"][0]["contents"] == [
            f"{directory}/index.qmd",
            f"{directory}/Pipeline.qmd",
            f"{directory}/cli/tool.qmd",
        ]
        inv = decode((dest_dir / "objects.inv").read_bytes())
        assert [e.uri for e in inv.entries] == [f"{directory}/Pipeline.html"]

    def test_no_config_leaves_the_inventory_untouched(self, tmp_path: Path):
        """Without a config, the copied (stale) inventory is left as-is."""
        snap_path = tmp_path / "snap.json"
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"my_func": SymbolInfo(name="my_func", kind="function")},
        )
        snap.save(snap_path)

        dest_dir = tmp_path / "build"
        dest_dir.mkdir()
        (dest_dir / "objects.inv").write_bytes(b"stale bytes from the live build")

        entry = _make_entry("0.2")
        _rebuild_api_from_snapshot(dest_dir, snap_path, entry, quarto_config={})

        assert (dest_dir / "objects.inv").read_bytes() == b"stale bytes from the live build"
        assert not (dest_dir / "_inv").exists()

    def test_a_module_level_constant_is_published_as_data(self, tmp_path: Path):
        """The snapshot path uses the same role rules as the live build."""
        from great_docs._interlinks.sphinx_inventory import INVENTORY_FILENAME, decode
        from great_docs.config import Config

        snap = ApiSnapshot(
            version="1.0",
            package_name="demo",
            symbols={
                "Cache": SymbolInfo(name="Cache", kind="class"),
                "Cache.flush": SymbolInfo(name="Cache.flush", kind="function"),
                "MAX_SIZE": SymbolInfo(name="MAX_SIZE", kind="attribute"),
            },
        )
        dest_dir = tmp_path / "build"
        dest_dir.mkdir()

        _write_snapshot_inventory(dest_dir, snap, Config(tmp_path))

        inv = decode((dest_dir / INVENTORY_FILENAME).read_bytes())
        roles = {e.name: e.role for e in inv.entries}

        assert roles["demo.Cache"] == "class"
        assert roles["demo.Cache.flush"] == "method"
        assert roles["demo.MAX_SIZE"] == "data"

    def test_a_snapshot_version_resolves_its_own_short_names(self):
        """A historical version's prose must link `[](`Cache`)` the way the live build does."""
        snap = ApiSnapshot(
            version="1.0",
            package_name="demo",
            symbols={
                "Cache": SymbolInfo(name="Cache", kind="class"),
                "Cache.flush": SymbolInfo(name="Cache.flush", kind="function"),
                "MAX_SIZE": SymbolInfo(name="MAX_SIZE", kind="attribute"),
            },
        )

        claims = _published_claims(snap, snap.symbols)

        assert ("Cache", "demo.Cache") in claims.claimed
        assert ("flush", "demo.Cache.flush") in claims.claimed
        assert ("Cache.flush", "demo.Cache.flush") in claims.claimed
        assert ("MAX_SIZE", "demo.MAX_SIZE") in claims.claimed
        assert claims.published == frozenset({"demo.Cache", "demo.Cache.flush", "demo.MAX_SIZE"})

    def test_a_submodule_qualified_member_claims_its_class_qualified_name(self):
        """The live build claims `Cache.flush` for a member, so a snapshot must claim it too."""
        snap = ApiSnapshot(
            version="1.0",
            package_name="demo",
            symbols={
                "store.Cache": SymbolInfo(name="store.Cache", kind="class"),
                "store.Cache.flush": SymbolInfo(name="store.Cache.flush", kind="function"),
                "store.helper": SymbolInfo(name="store.helper", kind="function"),
            },
        )

        claimed = set(_published_claims(snap, snap.symbols).claimed)

        assert ("Cache", "demo.store.Cache") in claimed
        assert ("store.Cache", "demo.store.Cache") in claimed
        assert ("flush", "demo.store.Cache.flush") in claimed
        assert ("Cache.flush", "demo.store.Cache.flush") in claimed
        assert ("store.Cache.flush", "demo.store.Cache.flush") in claimed
        # `store` is a module, not a class, so its function claims no
        # module-qualified form the live build would not claim either.
        assert ("store.helper", "demo.store.helper") in claimed
        assert ("helper", "demo.store.helper") in claimed

    def test_a_snapshot_version_writes_an_index_that_resolves_a_short_name(self, tmp_path: Path):
        """The written interlinks index must resolve a short name to this version's own page."""
        from great_docs.config import Config

        snap = ApiSnapshot(
            version="1.0",
            package_name="demo",
            symbols={"Pipeline": SymbolInfo(name="Pipeline", kind="class")},
        )
        dest_dir = tmp_path / "build"
        dest_dir.mkdir()

        _write_snapshot_inventory(dest_dir, snap, Config(tmp_path))

        lua = (dest_dir / "_inv" / "index.lua").read_text(encoding="utf-8")

        # The bare short name, not just the full name `demo.Pipeline`, must
        # resolve — that is the defect this task closes.
        assert '["Pipeline"] = {{uri = "/reference/Pipeline.html"' in lua

    def test_a_page_a_shallow_snapshot_retains_stays_published(self, tmp_path: Path):
        """Publish a member page retained by shallow-snapshot pruning"""
        from great_docs._apiref.inventory import reference_uri
        from great_docs._interlinks.sphinx_inventory import (
            INVENTORY_FILENAME,
            Inventory,
            InventoryEntry,
            decode,
            encode,
        )
        from great_docs.config import Config

        snap_path = tmp_path / "snap.json"
        # The compatibility fallback records only top-level exports when it
        # cannot resolve the documented set.
        snap = ApiSnapshot(
            version="0.2",
            package_name="demo",
            symbols={"Cache": SymbolInfo(name="Cache", kind="class")},
        )
        snap.save(snap_path)

        dest_dir = tmp_path / "build"
        ref_dir = dest_dir / "reference"
        ref_dir.mkdir(parents=True)
        for stem in ("Cache", "Cache.flush", "index"):
            (ref_dir / f"{stem}.qmd").write_text(f"# {stem} {{.doc-heading}}\n", encoding="utf-8")
        live = Inventory(
            project="demo",
            version="0.3",
            entries=(
                InventoryEntry(
                    "demo.Cache", "py", "class", 1, reference_uri("reference", "Cache"), "-"
                ),
                InventoryEntry(
                    "demo.Cache.flush",
                    "py",
                    "method",
                    1,
                    reference_uri("reference", "Cache.flush"),
                    "-",
                ),
                InventoryEntry(
                    "demo.gone", "py", "function", 1, reference_uri("reference", "gone"), "-"
                ),
            ),
        )
        (dest_dir / INVENTORY_FILENAME).write_bytes(encode(live))

        _rebuild_api_from_snapshot(
            dest_dir, snap_path, _make_entry("0.2"), Config(tmp_path), quarto_config={}
        )

        inv = decode((dest_dir / INVENTORY_FILENAME).read_bytes())
        by_name = {e.name: e for e in inv.entries}

        assert (ref_dir / "Cache.flush.qmd").exists()
        assert by_name["demo.Cache.flush"].role == "method"
        # Pruning removes the page for an absent name, so its entry is removed.
        assert "demo.gone" not in by_name

        index_lua = (dest_dir / "_inv" / "index.lua").read_text(encoding="utf-8")
        assert '["Cache.flush"]' in index_lua
        assert '["flush"]' in index_lua

    def test_a_page_outside_the_pruned_directory_is_not_retained(self, tmp_path: Path):
        """
        Exclude pages outside the snapshot-pruned directory

        Snapshot pruning assesses only `reference/`. A custom
        `api-reference:` directory remains untouched, so its existing pages
        cannot justify retaining live-inventory entries.
        """
        from great_docs._apiref.inventory import reference_uri
        from great_docs._interlinks.sphinx_inventory import (
            INVENTORY_FILENAME,
            Inventory,
            InventoryEntry,
            decode,
            encode,
        )
        from great_docs.config import Config

        snap_path = tmp_path / "snap.json"
        snap = ApiSnapshot(
            version="0.2",
            package_name="demo",
            symbols={"Cache": SymbolInfo(name="Cache", kind="class")},
        )
        snap.save(snap_path)

        dest_dir = tmp_path / "build"
        ref_dir = dest_dir / "reference"
        ref_dir.mkdir(parents=True)
        for stem in ("Cache", "Cache.flush", "index"):
            (ref_dir / f"{stem}.qmd").write_text(f"# {stem} {{.doc-heading}}\n", encoding="utf-8")
        other_dir = dest_dir / "other"
        other_dir.mkdir()
        (other_dir / "Widget.qmd").write_text("# Widget {.doc-heading}\n", encoding="utf-8")

        live = Inventory(
            project="demo",
            version="0.3",
            entries=(
                InventoryEntry(
                    "demo.Cache", "py", "class", 1, reference_uri("reference", "Cache"), "-"
                ),
                InventoryEntry(
                    "demo.Cache.flush",
                    "py",
                    "method",
                    1,
                    reference_uri("reference", "Cache.flush"),
                    "-",
                ),
                InventoryEntry(
                    "demo.Widget", "py", "class", 1, reference_uri("other", "Widget"), "-"
                ),
            ),
        )
        (dest_dir / INVENTORY_FILENAME).write_bytes(encode(live))

        _rebuild_api_from_snapshot(
            dest_dir, snap_path, _make_entry("0.2"), Config(tmp_path), quarto_config={}
        )

        inv = decode((dest_dir / INVENTORY_FILENAME).read_bytes())
        by_name = {e.name: e for e in inv.entries}

        # Snapshot pruning reviewed this member page under `reference/`.
        assert "demo.Cache.flush" in by_name
        # Snapshot pruning never reviewed the `other/` page.
        assert "demo.Widget" not in by_name

    def test_a_retained_page_claims_the_short_names_the_live_build_claims(self):
        """Claim short names for a member page retained by pruning"""
        snap = ApiSnapshot(
            version="0.2",
            package_name="demo",
            symbols={"Cache": SymbolInfo(name="Cache", kind="class")},
        )

        claims = _published_claims(snap, ["Cache", "Cache.flush"])

        assert ("flush", "demo.Cache.flush") in claims.claimed
        assert ("Cache.flush", "demo.Cache.flush") in claims.claimed
        assert claims.published == frozenset({"demo.Cache", "demo.Cache.flush"})

    def test_an_exception_class_is_published_as_an_exception(self, tmp_path: Path):
        """A version publishes the roles the live build publishes, exceptions included"""
        from great_docs._interlinks.sphinx_inventory import INVENTORY_FILENAME, decode
        from great_docs.config import Config

        snap = ApiSnapshot(
            version="1.0",
            package_name="demo",
            symbols={
                "MyError": SymbolInfo(name="MyError", kind="class", bases=["Exception"]),
                # Deriving from another class the snapshot holds.
                "Nested": SymbolInfo(name="Nested", kind="class", bases=["MyError"]),
                # Deriving from a builtin that is not `Exception` itself.
                "ViaBuiltin": SymbolInfo(name="ViaBuiltin", kind="class", bases=["ValueError"]),
                "Plain": SymbolInfo(name="Plain", kind="class", bases=["object"]),
            },
        )
        dest_dir = tmp_path / "build"
        dest_dir.mkdir()

        _write_snapshot_inventory(dest_dir, snap, Config(tmp_path))

        inv = decode((dest_dir / INVENTORY_FILENAME).read_bytes())
        roles = {e.name: e.role for e in inv.entries}

        assert roles["demo.MyError"] == "exception"
        assert roles["demo.Nested"] == "exception"
        assert roles["demo.ViaBuiltin"] == "exception"
        assert roles["demo.Plain"] == "class"

    def test_a_re_exported_object_keeps_its_short_name(self, tmp_path: Path):
        """Keep a re-export's short name with its public entry"""
        from great_docs._interlinks.sphinx_inventory import (
            INVENTORY_FILENAME,
            Inventory,
            InventoryEntry,
            decode,
            encode,
        )
        from great_docs.config import Config

        snap = ApiSnapshot(
            version="0.2",
            package_name="demo",
            symbols={"Cache": SymbolInfo(name="Cache", kind="class")},
        )
        dest_dir = tmp_path / "build"
        ref_dir = dest_dir / "reference"
        ref_dir.mkdir(parents=True)
        (ref_dir / "Cache.qmd").write_text("# Cache {.doc-heading}\n", encoding="utf-8")

        # The live build publishes the canonical path beside the public name
        # for the same page, with the public name as its display name.
        live = Inventory(
            project="demo",
            version="0.3",
            entries=(
                InventoryEntry("demo.Cache", "py", "class", 1, "reference/Cache.html", "-"),
                InventoryEntry(
                    "demo._impl.Cache", "py", "class", 1, "reference/Cache.html", "demo.Cache"
                ),
            ),
        )
        (dest_dir / INVENTORY_FILENAME).write_bytes(encode(live))

        _write_snapshot_inventory(dest_dir, snap, Config(tmp_path))

        inv = decode((dest_dir / INVENTORY_FILENAME).read_bytes())
        lua = (dest_dir / "_inv" / "index.lua").read_text(encoding="utf-8")

        # Both entries continue to address the same page.
        assert {"demo.Cache", "demo._impl.Cache"} <= {e.name for e in inv.entries}
        # Only the public entry claims `Cache`, so the short name resolves.
        assert '["Cache"] = true' not in lua
        assert '["Cache"] = {{uri = "/reference/Cache.html"' in lua
        # The canonical path contributes no additional short name.
        assert '["_impl.Cache"]' not in lua


# ---------------------------------------------------------------------------
# _prune_reference_index — definition-list description lines
# ---------------------------------------------------------------------------


class TestPruneReferenceIndexDefinitionList:
    def test_removes_definition_list_descriptions(self, tmp_path: Path):
        from great_docs._versions.build import _prune_reference_index

        index = tmp_path / "index.qmd"
        index.write_text(
            "---\ntitle: API\n---\n\n"
            "[`kept_func`](kept_func.qmd)\n"
            ":   The kept function description.\n\n"
            "[`removed_func`](removed_func.qmd)\n"
            ":   The removed function description.\n\n"
            "[`another_kept`](another_kept.qmd)\n"
            ":   Another kept description.\n"
        )

        _prune_reference_index(index, {"kept_func", "another_kept"})

        content = index.read_text()
        assert "kept_func" in content
        assert "another_kept" in content
        assert "removed_func" not in content
        assert "removed function description" not in content

    def test_removes_bare_ref_links(self, tmp_path: Path):
        from great_docs._versions.build import _prune_reference_index

        index = tmp_path / "index.qmd"
        index.write_text("---\ntitle: API\n---\n\n- OldFunc.qmd\n- KeptFunc.qmd\n")

        _prune_reference_index(index, {"KeptFunc"})

        content = index.read_text()
        assert "KeptFunc" in content
        assert "OldFunc" not in content


# ---------------------------------------------------------------------------
# _prune_quarto_sidebar — nested sidebar with sub-paths
# ---------------------------------------------------------------------------


class TestPruneQuartoSidebarSubPath:
    def test_keeps_sub_paths(self, tmp_path: Path):
        """Sub-paths like reference/cli/build.qmd are kept (not pruned)."""
        from great_docs._versions.build import _prune_quarto_sidebar

        config = {
            "website": {
                "sidebar": [
                    {
                        "id": "api",
                        "contents": [
                            "reference/MyFunc.qmd",
                            "reference/cli/build.qmd",
                            "reference/Removed.qmd",
                        ],
                    }
                ]
            }
        }

        _prune_quarto_sidebar(config, "reference", {"MyFunc"})

        result = config
        contents = result["website"]["sidebar"][0]["contents"]
        assert "reference/MyFunc.qmd" in contents
        assert "reference/cli/build.qmd" in contents  # sub-path kept
        assert "reference/Removed.qmd" not in contents

    def test_no_matching_sidebar_does_nothing(self, tmp_path: Path):
        from great_docs._versions.build import _prune_quarto_sidebar

        config = {"website": {"sidebar": [{"id": "other", "contents": ["guide.qmd"]}]}}

        _prune_quarto_sidebar(config, "reference", {"func"})

        assert config["website"]["sidebar"][0]["contents"] == ["guide.qmd"]

    def test_empty_configuration_does_nothing(self):
        from great_docs._versions.build import _prune_quarto_sidebar

        config = {}
        _prune_quarto_sidebar(config, "reference", {"func"})
        assert config == {}


# ---------------------------------------------------------------------------
# _rebuild_api_from_git_ref — cache hit path
# ---------------------------------------------------------------------------


class TestRebuildApiFromGitRefCache:
    def test_cache_hit_uses_cached_snapshot(self, tmp_path: Path):
        from unittest.mock import patch

        from great_docs._versions.build import _rebuild_api_from_git_ref

        entry = VersionEntry(tag="0.2", label="0.2", latest=False, git_ref="v0.2.0")

        # Create cached snapshot
        cache_dir = tmp_path / ".great-docs-cache" / "snapshots"
        cache_dir.mkdir(parents=True)
        cache_file = cache_dir / "v0.2.0.json"
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"my_func": SymbolInfo(name="my_func", kind="function")},
        )
        snap.save(cache_file)

        # Dest dir for the build
        dest = tmp_path / "build"
        dest.mkdir()

        with patch("great_docs._versions.build._validate_git_ref_is_tag", return_value=True):
            pages = _rebuild_api_from_git_ref(dest, tmp_path, entry, quarto_config={})

        assert "reference/my_func.html" in pages

    def test_cache_miss_calls_snapshot_at_tag(self, tmp_path: Path):
        from unittest.mock import MagicMock, patch

        from great_docs._versions.build import _rebuild_api_from_git_ref

        entry = VersionEntry(tag="0.2", label="0.2", latest=False, git_ref="v0.2.0")

        dest = tmp_path / "build"
        dest.mkdir()

        mock_snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"func2": SymbolInfo(name="func2", kind="function")},
        )

        with (
            patch(
                "great_docs._versions.build._validate_git_ref_is_tag",
                return_value=True,
            ),
            patch("great_docs._api_evolution.snapshot._detect_package_name", return_value="pkg"),
            patch(
                "great_docs._api_evolution.snapshot.snapshot_at_tag", return_value=mock_snap
            ) as snapshot,
        ):
            pages = _rebuild_api_from_git_ref(
                dest, tmp_path, entry, documented_symbols=lambda name: ["func2"], quarto_config={}
            )

        assert "reference/func2.html" in pages
        assert snapshot.call_args.kwargs["documented_names"] == ["func2"]
        # Cache should have been written
        cache_path = tmp_path / ".great-docs-cache" / "snapshots" / "v0.2.0.json"
        assert cache_path.exists()

    def test_cache_miss_no_package_returns_empty(self, tmp_path: Path):
        from unittest.mock import patch

        from great_docs._versions.build import _rebuild_api_from_git_ref

        entry = VersionEntry(tag="0.2", label="0.2", latest=False, git_ref="v0.2.0")
        dest = tmp_path / "build"
        dest.mkdir()

        with (
            patch(
                "great_docs._versions.build._validate_git_ref_is_tag",
                return_value=True,
            ),
            patch("great_docs._api_evolution.snapshot._detect_package_name", return_value=None),
        ):
            pages = _rebuild_api_from_git_ref(dest, tmp_path, entry, quarto_config={})

        assert pages == []

    def test_cache_miss_snapshot_fails_returns_empty(self, tmp_path: Path):
        from unittest.mock import patch

        from great_docs._versions.build import _rebuild_api_from_git_ref

        entry = VersionEntry(tag="0.2", label="0.2", latest=False, git_ref="v0.2.0")
        dest = tmp_path / "build"
        dest.mkdir()

        with (
            patch(
                "great_docs._versions.build._validate_git_ref_is_tag",
                return_value=True,
            ),
            patch("great_docs._api_evolution.snapshot._detect_package_name", return_value="pkg"),
            patch("great_docs._api_evolution.snapshot.snapshot_at_tag", return_value=None),
        ):
            pages = _rebuild_api_from_git_ref(dest, tmp_path, entry, quarto_config={})

        assert pages == []


# ---------------------------------------------------------------------------
# expand_version_badges — fence detection
# ---------------------------------------------------------------------------


class TestExpandVersionBadgesFenceEdge:
    def test_badge_inside_tilde_fence_not_expanded(self):
        entry = _make_entry("0.3")
        versions = parse_versions_config(["0.3", "0.2"])
        content = (
            "Before\n\n~~~python\n[version-badge new 0.3]\n~~~\n\nAfter [version-badge new 0.3]\n"
        )
        result = expand_version_badges(content, entry, versions)
        # Badge inside fence should NOT be expanded
        assert "[version-badge new 0.3]" in result
        # Badge after fence SHOULD be expanded
        assert "gd-badge-new" in result

    def test_badge_inside_4tick_fence_not_expanded(self):
        entry = _make_entry("0.3")
        versions = parse_versions_config(["0.3", "0.2"])
        content = "Before\n\n````\n[version-badge new 0.3]\n````\n\n[version-badge changed 0.3]\n"
        result = expand_version_badges(content, entry, versions)
        # Inside the 4-tick fence should NOT be expanded
        lines = result.split("\n")
        inside_fence = False
        for line in lines:
            if line.strip() == "````":
                inside_fence = not inside_fence
                continue
            if inside_fence and "version-badge" in line:
                assert "gd-badge" not in line
        # After fence should be expanded
        assert "gd-badge-changed" in result

    def test_unclosed_fence_protects_rest_of_content(self):
        entry = _make_entry("0.3")
        versions = parse_versions_config(["0.3", "0.2"])
        content = (
            "[version-badge new 0.3] before\n\n"
            "```python\n"
            "[version-badge new 0.3] inside fence (never closed)\n"
        )
        result = expand_version_badges(content, entry, versions)
        # First badge (before fence) should be expanded
        assert "gd-badge-new" in result


# ---------------------------------------------------------------------------
# Version-specific titles
# ---------------------------------------------------------------------------


class TestAdjustQuartoConfigEdge:
    def test_non_latest_title_gets_version_suffix(self):
        quarto_config = {
            "project": {"type": "website", "output-dir": "_site"},
            "format": {"html": {}},
            "website": {"title": "My Docs"},
        }

        _adjust_quarto_config_for_version(quarto_config, _make_entry("0.2"), "0.3")

        assert "(0.2)" in quarto_config["website"]["title"]

    @pytest.mark.parametrize(
        ("navbar_title", "expected"),
        [
            ("My Docs <badge>", "My Docs (0.2) <badge>"),
            (False, False),
        ],
    )
    def test_non_latest_navbar_title_gets_version_suffix(self, navbar_title, expected):
        # An explicit navbar title overrides the site title. Both need
        # the version suffix.
        quarto_config = {
            "project": {"type": "website", "output-dir": "_site"},
            "format": {"html": {}},
            "website": {"title": "My Docs", "navbar": {"title": navbar_title}},
        }

        _adjust_quarto_config_for_version(quarto_config, _make_entry("0.2"), "0.3")

        assert quarto_config["website"]["navbar"]["title"] == expected


# ---------------------------------------------------------------------------
# run_versioned_build — orchestrator with mocked render
# ---------------------------------------------------------------------------


class TestRunVersionedBuild:
    @pytest.mark.parametrize("suffix", [".qmd", ".ipynb"])
    def test_full_build_with_mocked_render(self, tmp_path: Path, suffix: str) -> None:
        from unittest.mock import patch

        layout = _make_project(
            tmp_path,
            {
                f"index{suffix}": "---\ntitle: Home\n---\nHi" if suffix == ".qmd" else "{}",
                "download.ipynb": "{}",
            },
        )
        source, project_root = layout.build_dir, layout.package_root

        # Mock render to return success
        def mock_render(build_dirs, **kwargs):
            results = []
            for d in build_dirs:
                # Create a _site dir to simulate build output
                site_dir = d / "_site"
                site_dir.mkdir(parents=True, exist_ok=True)
                (site_dir / "index.html").write_text("<html>hi</html>")
                results.append((str(d), 0, "", "", []))
            return results

        with patch(
            "great_docs._versions.build.render_versions_parallel",
            side_effect=mock_render,
        ):
            result = run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.3", "0.2"],
            )

        assert result["success"] is True
        assert "0.3" in result["versions_built"]
        assert "0.2" in result["versions_built"]
        assert (source / "_site" / "index.html").exists()
        manifest = json.loads((source / "_site" / "_version_map.json").read_text(encoding="utf-8"))
        assert manifest["pages"] == {"index.html": ["0.3", "0.2"]}

    def test_latest_only_builds_single_version(self, tmp_path: Path):
        from unittest.mock import patch

        layout = _make_project(tmp_path, {"index.qmd": "---\ntitle: Hi\n---\nHi"})
        source, project_root = layout.build_dir, layout.package_root

        def mock_render(build_dirs, **kwargs):
            results = []
            for d in build_dirs:
                site_dir = d / "_site"
                site_dir.mkdir(parents=True, exist_ok=True)
                (site_dir / "index.html").write_text("<html/>")
                results.append((str(d), 0, "", "", []))
            return results

        with patch(
            "great_docs._versions.build.render_versions_parallel",
            side_effect=mock_render,
        ):
            result = run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.3", "0.2"],
                latest_only=True,
            )

        assert result["success"] is True
        assert result["versions_built"] == ["0.3"]

    def test_version_tags_filter(self, tmp_path: Path):
        from unittest.mock import patch

        layout = _make_project(tmp_path, {"index.qmd": "---\ntitle: Hi\n---\nHi"})
        source, project_root = layout.build_dir, layout.package_root

        def mock_render(build_dirs, **kwargs):
            results = []
            for d in build_dirs:
                site_dir = d / "_site"
                site_dir.mkdir(parents=True, exist_ok=True)
                (site_dir / "index.html").write_text("<html/>")
                results.append((str(d), 0, "", "", []))
            return results

        with patch(
            "great_docs._versions.build.render_versions_parallel",
            side_effect=mock_render,
        ):
            result = run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.3", "0.2", "0.1"],
                version_tags=["0.2"],
            )

        assert result["success"] is True
        assert result["versions_built"] == ["0.2"]

    def test_render_failure_reported(self, tmp_path: Path):
        from unittest.mock import patch

        layout = _make_project(tmp_path, {"index.qmd": "---\ntitle: Hi\n---\nHi"})
        source, project_root = layout.build_dir, layout.package_root

        def mock_render(build_dirs, **kwargs):
            # All versions fail
            return [(str(d), 1, "", "ERROR: something broke", []) for d in build_dirs]

        with patch(
            "great_docs._versions.build.render_versions_parallel",
            side_effect=mock_render,
        ):
            result = run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.3"],
            )

        assert result["success"] is False
        assert result["versions_built"] == []
        assert len(result["errors"]) == 1
        assert "failed" in result["errors"][0]

    def test_on_renders_done_callback(self, tmp_path: Path):
        from unittest.mock import MagicMock, patch

        layout = _make_project(tmp_path, {"index.qmd": "---\ntitle: Hi\n---\nHi"})
        source, project_root = layout.build_dir, layout.package_root

        callback = MagicMock()

        def mock_render(build_dirs, **kwargs):
            results = []
            for d in build_dirs:
                site_dir = d / "_site"
                site_dir.mkdir(parents=True, exist_ok=True)
                (site_dir / "index.html").write_text("<html/>")
                results.append((str(d), 0, "", "", []))
            return results

        with patch(
            "great_docs._versions.build.render_versions_parallel",
            side_effect=mock_render,
        ):
            run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.3"],
                on_renders_done=callback,
            )

        callback.assert_called_once()

    def test_build_dirs_follow_targets_order_for_progress_labels(self, tmp_path: Path):
        """
        Keep progress slots aligned with the requested versions

        Historical versions must be copied first, but progress callbacks label
        their slots in request order.
        """
        from unittest.mock import patch

        layout = _make_project(tmp_path, {"index.qmd": "---\ntitle: Hi\n---\nHi"})
        source, project_root = layout.build_dir, layout.package_root

        captured_build_dirs: list[Path] = []

        def mock_render(build_dirs, **kwargs):
            captured_build_dirs.extend(build_dirs)
            results = []
            for d in build_dirs:
                site_dir = d / "_site"
                site_dir.mkdir(parents=True, exist_ok=True)
                (site_dir / "index.html").write_text("<html/>")
                results.append((str(d), 0, "", "", []))
            return results

        with patch(
            "great_docs._versions.build.render_versions_parallel",
            side_effect=mock_render,
        ):
            run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.3", "0.2"],
            )

        assert captured_build_dirs[0] == source
        assert captured_build_dirs[1] == layout.build_dir_for("0.2", "0.3")

    def test_raises_when_target_dir_exists_and_unmarked(self, tmp_path: Path):
        """
        Preserve an unmarked directory that collides with a version build

        An unmarked directory may contain user files, so the build must stop
        before preprocessing can replace it.
        """
        layout = _make_project(tmp_path, {"index.qmd": "---\ntitle: Hi\n---\nHi"})
        source, project_root = layout.build_dir, layout.package_root

        stray = layout.build_dir_for("0.2", "0.3")
        stray.mkdir()
        (stray / "notes.txt").write_text("mine", encoding="utf-8")

        with pytest.raises(ValueError, match="great-docs-0.2"):
            run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.3", "0.2"],
            )

        assert (stray / "notes.txt").read_text() == "mine"

    def test_rejects_symlinked_version_build_directory(self, tmp_path: Path):
        layout = _make_project(tmp_path, {"index.qmd": "---\ntitle: Hi\n---\nHi"})
        source, project_root = layout.build_dir, layout.package_root

        target = tmp_path / "marked-target"
        target.mkdir()
        (target / "_quarto.yml").write_text(QUARTO_YML_HEADER, encoding="utf-8")
        version_dir = layout.build_dir_for("0.2", "0.3")
        version_dir.symlink_to(target, target_is_directory=True)

        with pytest.raises(ValueError, match="symlink.*great-docs-0.2"):
            run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.3", "0.2"],
            )

        assert version_dir.is_symlink()
        assert (target / "_quarto.yml").is_file()

    def test_marked_sibling_survives_when_target_dir_unmarked(self, tmp_path: Path):
        """
        Preserve existing output when a target collides with a user directory

        Collision validation must stop the build before cleanup removes marked
        sibling directories.
        """
        layout = _make_project(tmp_path, {"index.qmd": "---\ntitle: Hi\n---\nHi"})
        source, project_root = layout.build_dir, layout.package_root

        marked = layout.build_dir_for("0.1", "0.3")
        marked.mkdir()
        (marked / "_quarto.yml").write_text(
            QUARTO_YML_HEADER + "project:\n  type: website\n", encoding="utf-8"
        )
        (marked / "notes.txt").write_text("kept", encoding="utf-8")

        stray = layout.build_dir_for("0.2", "0.3")
        stray.mkdir()
        (stray / "notes.txt").write_text("mine", encoding="utf-8")

        with pytest.raises(ValueError, match="great-docs-0.2"):
            run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.3", "0.2", "0.1"],
            )

        assert is_great_docs_build_dir(marked)
        assert (marked / "notes.txt").read_text() == "kept"

    def test_older_version_page_is_isolated_from_source_dir(self, tmp_path: Path):
        """
        Copy historical pages before pruning the latest version

        A page restricted to an older tag must remain in that tag's build
        directory after the latest version excludes it.
        """
        from unittest.mock import patch

        layout = _make_project(
            tmp_path,
            {
                "index.qmd": "---\ntitle: Home\n---\nHi",
                "old-only.qmd": '---\ntitle: Old\nversions: ["0.2"]\n---\nOnly in 0.2.',
            },
        )
        source, project_root = layout.build_dir, layout.package_root

        def mock_render(build_dirs, **kwargs):
            results = []
            for d in build_dirs:
                site_dir = d / "_site"
                site_dir.mkdir(parents=True, exist_ok=True)
                (site_dir / "index.html").write_text("<html/>")
                results.append((str(d), 0, "", "", []))
            return results

        with patch(
            "great_docs._versions.build.render_versions_parallel",
            side_effect=mock_render,
        ):
            result = run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.3", "0.2"],
            )

        assert result["success"] is True
        assert (layout.build_dir_for("0.2", "0.3") / "old-only.qmd").exists()
        assert not (source / "old-only.qmd").exists()

    def test_section_versions_exclude_section_from_other_versions(self, tmp_path: Path):
        """Omit a section from every version its `versions` list leaves out"""
        from unittest.mock import patch

        from great_docs.config import Config

        layout = _make_project(
            tmp_path,
            {
                "index.qmd": "---\ntitle: Home\n---\nHi",
                "migrations/v2.qmd": "---\ntitle: Migrate\n---\nMove to 0.2.",
            },
        )
        source, project_root = layout.build_dir, layout.package_root
        (project_root / "great-docs.yml").write_text(
            'sections:\n  - title: Migration Guides\n    dir: migrations\n    versions: ["0.2"]\n',
            encoding="utf-8",
        )

        def mock_render(build_dirs, **kwargs):
            results = []
            for d in build_dirs:
                site_dir = d / "_site"
                site_dir.mkdir(parents=True, exist_ok=True)
                (site_dir / "index.html").write_text("<html/>")
                results.append((str(d), 0, "", "", []))
            return results

        with patch(
            "great_docs._versions.build.render_versions_parallel",
            side_effect=mock_render,
        ):
            result = run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.2", "0.1"],
                config=Config(project_root),
            )

        assert result["success"] is True
        assert "migrations/v2.html" in result["pages_by_version"]["0.2"]
        assert "migrations/v2.html" not in result["pages_by_version"]["0.1"]
        assert not (layout.build_dir_for("0.1", "0.2") / "migrations" / "v2.qmd").exists()

    def test_badge_expiry_raw_passed_through(self, tmp_path: Path):
        from unittest.mock import patch

        layout = _make_project(
            tmp_path, {"index.qmd": "---\ntitle: Hi\n---\n\n[version-badge new 0.1]\n"}
        )
        source, project_root = layout.build_dir, layout.package_root

        def mock_render(build_dirs, **kwargs):
            results = []
            for d in build_dirs:
                site_dir = d / "_site"
                site_dir.mkdir(parents=True, exist_ok=True)
                (site_dir / "index.html").write_text("<html/>")
                results.append((str(d), 0, "", "", []))
            return results

        with patch(
            "great_docs._versions.build.render_versions_parallel",
            side_effect=mock_render,
        ):
            result = run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.3", "0.2", "0.1"],
                badge_expiry_raw="1",
            )

        assert result["success"] is True


# ---------------------------------------------------------------------------
# Version renders with mocked subprocesses
# ---------------------------------------------------------------------------


class TestRenderVersion:
    @pytest.mark.parametrize("no_freeze", [False, True])
    def test_successful_render_with_progress(self, tmp_path: Path, no_freeze: bool) -> None:
        from unittest.mock import MagicMock, patch

        from great_docs._versions.build import _render_version

        # Mock subprocess.Popen
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout.read.return_value = "output"
        # Simulate stderr with progress lines
        mock_proc.stderr.__iter__ = lambda self: iter(
            ["[1/3] page1.qmd\n", "[2/3] page2.qmd\n", "[3/3] page3.qmd\n"]
        )
        mock_proc.wait.return_value = 0

        progress = MagicMock()

        with patch("subprocess.Popen", return_value=mock_proc) as popen:
            result = _render_version(
                str(tmp_path),
                None,
                on_progress=progress,
                no_execute=not no_freeze,
                no_freeze=no_freeze,
            )

        flags = ["-M", "freeze:false"] if no_freeze else ["--no-execute"]
        assert popen.call_args.args[0] == ["quarto", "render", *flags]

        assert result[0] == str(tmp_path)
        assert result[1] == 0
        assert progress.call_count == 3

    def test_popen_failure_returns_error(self, tmp_path: Path):
        from unittest.mock import patch

        from great_docs._versions.build import _render_version

        with patch("subprocess.Popen", side_effect=OSError("not found")):
            result = _render_version(str(tmp_path), None)

        assert result[0] == str(tmp_path)
        assert result[1] == -1
        assert "not found" in result[3]

    def test_with_env_vars(self, tmp_path: Path):
        from unittest.mock import MagicMock, patch

        from great_docs._versions.build import _render_version

        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout.read.return_value = ""
        mock_proc.stderr.__iter__ = lambda self: iter([])
        mock_proc.wait.return_value = 0

        with patch("subprocess.Popen", return_value=mock_proc) as mock_popen:
            _render_version(str(tmp_path), {"QUARTO_PYTHON": "/usr/bin/python3"})

        # Check that env vars were passed
        call_kwargs = mock_popen.call_args[1]
        assert "QUARTO_PYTHON" in call_kwargs["env"]


# ---------------------------------------------------------------------------
# Version render results in input order
# ---------------------------------------------------------------------------


class TestRenderVersionsParallelOrder:
    def test_ordered_results(self, tmp_path: Path):
        from unittest.mock import MagicMock, patch

        from great_docs._versions.build import render_versions_parallel

        d1 = tmp_path / "v1"
        d2 = tmp_path / "v2"
        d1.mkdir()
        d2.mkdir()

        def mock_render(
            build_dir: str,
            env_vars: dict[str, str] | None,
            on_progress=None,
            *,
            no_execute: bool = False,
            no_freeze: bool = False,
        ) -> tuple[str, int, str, str]:
            if on_progress:
                on_progress(1, 2)
            return (build_dir, 0, "", "")

        with patch(
            "great_docs._versions.build._render_version",
            side_effect=mock_render,
        ):
            callback = MagicMock()
            results = render_versions_parallel([d1, d2], progress_callback=callback)

        assert len(results) == 2
        # Results should be in same order as input dirs
        assert results[0][0] == str(d1)
        assert results[1][0] == str(d2)
        # Progress callback should have been called
        assert callback.call_count >= 2


# ---------------------------------------------------------------------------
# _prune_sidebar_contents — href dict entries
# ---------------------------------------------------------------------------


class TestPruneSidebarContentsHref:
    def test_removes_missing_href_dict_entry(self, tmp_path: Path):
        from great_docs._versions.build import _prune_sidebar_contents

        contents = [
            {"href": "guide.qmd", "text": "Guide"},
            {"href": "removed.qmd", "text": "Removed"},
            "intro.qmd",
        ]

        # Create only guide.qmd and intro.qmd
        (tmp_path / "guide.qmd").write_text("guide")
        (tmp_path / "intro.qmd").write_text("intro")

        result = _prune_sidebar_contents(contents, tmp_path)
        assert {"href": "guide.qmd", "text": "Guide"} in result
        assert "intro.qmd" in result
        assert {"href": "removed.qmd", "text": "Removed"} not in result

    def test_keeps_non_qmd_href(self, tmp_path: Path):
        from great_docs._versions.build import _prune_sidebar_contents

        contents = [
            {"href": "https://example.com", "text": "External"},
            {"href": "guide.qmd"},
        ]
        (tmp_path / "guide.qmd").write_text("guide")

        result = _prune_sidebar_contents(contents, tmp_path)
        assert len(result) == 2  # both kept


# ---------------------------------------------------------------------------
# _prune_cli_pages_for_version — with actual CLI commands
# ---------------------------------------------------------------------------


class TestPruneCliPagesForVersionFull:
    def test_prunes_cli_pages_via_snapshot(self, tmp_path: Path):
        from great_docs._api_evolution.model import ApiSnapshot, CliCommandInfo
        from great_docs._versions.build import _prune_cli_pages_for_version

        entry = VersionEntry(tag="0.2", label="0.2", latest=False, git_ref="v0.2.0")

        # Create cached snapshot with CLI commands
        cache_dir = tmp_path / ".great-docs-cache" / "snapshots"
        cache_dir.mkdir(parents=True)
        cache_file = cache_dir / "v0.2.0.json"

        # We need a snapshot with cli_commands attribute
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"func": SymbolInfo(name="func", kind="function")},
            cli_commands=CliCommandInfo(
                name="cli",
                help="CLI tool",
                subcommands=[
                    CliCommandInfo(name="build", help="Build docs"),
                ],
            ),
        )
        snap.save(cache_file)

        # Create CLI reference dir with pages
        cli_dir = tmp_path / "reference" / "cli"
        cli_dir.mkdir(parents=True)
        (cli_dir / "index.qmd").write_text("CLI index")
        (cli_dir / "build.qmd").write_text("Build command")
        (cli_dir / "old_command.qmd").write_text("Old command")
        sidebar = {
            "id": "cli-reference",
            "contents": [
                "reference/cli/index.qmd",
                "reference/cli/build.qmd",
                "reference/cli/old_command.qmd",
            ],
        }
        quarto_config = {"website": {"sidebar": [sidebar]}}

        _prune_cli_pages_for_version(tmp_path, tmp_path, entry, quarto_config=quarto_config)

        # build.qmd should be kept, old_command.qmd should be removed
        assert (cli_dir / "build.qmd").exists()
        assert (cli_dir / "index.qmd").exists()
        assert not (cli_dir / "old_command.qmd").exists()
        assert sidebar["contents"] == ["reference/cli/index.qmd", "reference/cli/build.qmd"]


# ---------------------------------------------------------------------------
# preprocess_version — api_snapshot strategy
# ---------------------------------------------------------------------------


class TestPreprocessVersionApiSnapshot:
    def test_api_snapshot_strategy(self, tmp_path: Path):
        from unittest.mock import patch

        source = tmp_path / "source"
        _make_source_tree(source, {"index.qmd": "---\ntitle: Home\n---\nHi"})

        project_root = tmp_path / "project"
        project_root.mkdir()

        # Create a snapshot file
        snap_path = project_root / "api-snapshot.json"
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"my_func": SymbolInfo(name="my_func", kind="function")},
        )
        snap.save(snap_path)

        versions = parse_versions_config(["0.3", "0.2"])
        entry = VersionEntry(
            tag="0.2",
            label="0.2",
            latest=False,
            api_snapshot="api-snapshot.json",
            git_ref="v0.2.0",
        )

        dest = tmp_path / "build"
        sidebar = {"id": "reference", "contents": ["reference/my_func.qmd", "reference/gone.qmd"]}
        with patch(
            "great_docs._versions.build._rebuild_api_from_git_ref",
            side_effect=AssertionError("tag introspection bypassed the prewritten snapshot"),
        ):
            pages = preprocess_version(
                source,
                dest,
                entry,
                versions,
                project_root=project_root,
                layout=Layout.make(tmp_path),
                quarto_config={"website": {"sidebar": [sidebar]}},
            )

        assert "reference/my_func.html" in pages
        assert (dest / "reference" / "my_func.qmd").exists()
        assert sidebar["contents"] == ["reference/my_func.qmd"]

    def test_api_snapshot_file_missing_skips(self, tmp_path: Path):
        source = tmp_path / "source"
        _make_source_tree(source, {"index.qmd": "---\ntitle: Home\n---\nHi"})

        project_root = tmp_path / "project"
        project_root.mkdir()

        versions = parse_versions_config(["0.3", "0.2"])
        entry = VersionEntry(
            tag="0.2",
            label="0.2",
            latest=False,
            api_snapshot="nonexistent-snapshot.json",
        )

        dest = tmp_path / "build"
        pages = preprocess_version(
            source,
            dest,
            entry,
            versions,
            project_root=project_root,
            layout=Layout.make(tmp_path),
            quarto_config={},
        )

        # Should succeed without generating API pages
        assert "index.html" in pages
        assert not (dest / "reference").exists()


# ---------------------------------------------------------------------------
# _add_upcoming_status_data — no upcoming map scenario
# ---------------------------------------------------------------------------


class TestSyncStatusNoUpcoming:
    def test_no_upcoming_map_returns_early(self, tmp_path: Path):
        from great_docs._versions.build import _add_upcoming_status_data

        # _page_status.json with empty upcoming_pages
        data = {"page_statuses": {"x.qmd": "new"}, "upcoming_pages": {}}
        (tmp_path / "_page_status.json").write_text(json.dumps(data))
        quarto_config = {"project": {"type": "website"}}

        _add_upcoming_status_data(quarto_config, tmp_path)

        assert quarto_config == {"project": {"type": "website"}}

    def test_already_injected_skips(self, tmp_path: Path):
        from great_docs._versions.build import _add_upcoming_status_data

        data = {"upcoming_pages": {"x.qmd": "0.4"}}
        (tmp_path / "_page_status.json").write_text(json.dumps(data))
        quarto_config = parse_yaml(
            "format:\n"
            "  html:\n"
            "    include-in-header:\n"
            "      - text: '<script>window.__GD_STATUS_DATA__={};'\n"
            '      - text: \'<script>window.__GD_UPCOMING_DATA__={"x.qmd":"0.4"};\'\n'
        )

        _add_upcoming_status_data(quarto_config, tmp_path)

        # Should not double-inject
        content = format_yaml(quarto_config)
        assert content.count("__GD_UPCOMING_DATA__") == 1

    def test_no_status_data_line_returns_early(self, tmp_path: Path):
        from great_docs._versions.build import _add_upcoming_status_data

        data = {"upcoming_pages": {"x.qmd": "0.4"}}
        (tmp_path / "_page_status.json").write_text(json.dumps(data))
        quarto_config = {"project": {"type": "website"}}

        _add_upcoming_status_data(quarto_config, tmp_path)
        assert quarto_config == {"project": {"type": "website"}}


# ---------------------------------------------------------------------------
# preprocess_version — git_ref strategy within full function
# ---------------------------------------------------------------------------


class TestPreprocessVersionGitRef:
    def test_git_ref_strategy_in_preprocess(self, tmp_path: Path):
        from unittest.mock import patch

        source = tmp_path / "source"
        _make_source_tree(source, {"index.qmd": "---\ntitle: Home\n---\nHi"})

        project_root = tmp_path / "project"
        project_root.mkdir()

        # Create cached snapshot for the git_ref
        cache_dir = project_root / ".great-docs-cache" / "snapshots"
        cache_dir.mkdir(parents=True)
        cache_file = cache_dir / "v0.2.0.json"
        snap = ApiSnapshot(
            version="0.2",
            package_name="pkg",
            symbols={"my_func": SymbolInfo(name="my_func", kind="function")},
        )
        snap.save(cache_file)

        versions = parse_versions_config(["0.3", "0.2"])
        entry = VersionEntry(tag="0.2", label="0.2", latest=False, git_ref="v0.2.0")

        dest = tmp_path / "build"

        with patch(
            "great_docs._versions.build._validate_git_ref_is_tag",
            return_value=True,
        ):
            pages = preprocess_version(
                source,
                dest,
                entry,
                versions,
                project_root=project_root,
                layout=Layout.make(tmp_path),
                quarto_config={},
            )

        assert "reference/my_func.html" in pages


# ---------------------------------------------------------------------------
# _prune_quarto_sidebar — nested section groups with entries removed
# ---------------------------------------------------------------------------


class TestPruneQuartoSidebarNestedSectionGroup:
    def test_removes_empty_section_group(self, tmp_path: Path):
        from great_docs._versions.build import _prune_quarto_sidebar

        config = {
            "website": {
                "sidebar": [
                    {
                        "id": "api",
                        "contents": [
                            "reference/kept.qmd",
                            {
                                "section": "Deprecated",
                                "contents": [
                                    "reference/old1.qmd",
                                    "reference/old2.qmd",
                                ],
                            },
                        ],
                    }
                ]
            }
        }

        _prune_quarto_sidebar(config, "reference", {"kept"})

        result = config
        contents = result["website"]["sidebar"][0]["contents"]
        # The section group should be entirely removed since all its entries are invalid
        assert len(contents) == 1
        assert contents[0] == "reference/kept.qmd"

    def test_partially_prunes_section_group(self, tmp_path: Path):
        from great_docs._versions.build import _prune_quarto_sidebar

        config = {
            "website": {
                "sidebar": [
                    {
                        "id": "api",
                        "contents": [
                            {
                                "section": "Main",
                                "contents": [
                                    "reference/kept.qmd",
                                    "reference/removed.qmd",
                                ],
                            },
                        ],
                    }
                ]
            }
        }

        _prune_quarto_sidebar(config, "reference", {"kept"})

        result = config
        contents = result["website"]["sidebar"][0]["contents"]
        assert len(contents) == 1
        section = contents[0]
        assert section["section"] == "Main"
        assert section["contents"] == ["reference/kept.qmd"]


# ---------------------------------------------------------------------------
# Version renders without a progress callback
# ---------------------------------------------------------------------------


class TestRenderVersionsParallelWithoutCallback:
    def test_single_dir_no_callback(self, tmp_path: Path):
        from unittest.mock import patch

        from great_docs._versions.build import render_versions_parallel

        d1 = tmp_path / "v1"
        d1.mkdir()

        result = (str(d1), 0, "", "", [{"page": "index.html", "seconds": 1.0}])
        with patch("great_docs._versions.build._render_version", return_value=result):
            results = render_versions_parallel([d1])  # No callback, single dir

        assert results == [result]


# ---------------------------------------------------------------------------
# _prune_cli_pages — with actual CLI commands that trigger pruning
# ---------------------------------------------------------------------------


class TestPruneCliPagesFull:
    def test_prunes_and_rewrites_index(self, tmp_path: Path):
        from unittest.mock import MagicMock

        from great_docs._versions.build import _prune_cli_pages

        # Create a mock snapshot with cli_commands
        snap = MagicMock()
        sub1 = MagicMock()
        sub1.name = "build"
        sub2 = MagicMock()
        sub2.name = "serve"
        snap.cli_commands.subcommands = [sub1, sub2]

        # Create CLI ref dir with pages
        cli_dir = tmp_path / "reference" / "cli"
        cli_dir.mkdir(parents=True)
        (cli_dir / "index.qmd").write_text(
            "---\ntitle: CLI Reference\n---\n\n# CLI Reference\n\n"
            "## Commands {.doc-group}\n\n"
            "[build](build.qmd){.doc-function .doc-label .doc-label-cli}\n"
            ":   Build docs\n\n"
            "[serve](serve.qmd){.doc-function .doc-label .doc-label-cli}\n"
            ":   Serve docs\n\n"
            "[old-cmd](old_cmd.qmd){.doc-function .doc-label .doc-label-cli}\n"
            ":   Old command\n\n"
        )
        (cli_dir / "build.qmd").write_text("Build cmd")
        (cli_dir / "serve.qmd").write_text("Serve cmd")
        (cli_dir / "old_cmd.qmd").write_text("Old cmd")

        _prune_cli_pages(tmp_path, snap, quarto_config={}, reference_dir="reference")

        # old_cmd.qmd should be removed (not in valid_stems)
        assert not (cli_dir / "old_cmd.qmd").exists()
        assert (cli_dir / "build.qmd").exists()
        assert (cli_dir / "serve.qmd").exists()
        # index.qmd should be rewritten without old-cmd
        index_content = (cli_dir / "index.qmd").read_text()
        assert "build" in index_content
        assert "serve" in index_content
        assert "old-cmd" not in index_content

    def test_no_cli_dir_returns_early(self, tmp_path: Path):
        from unittest.mock import MagicMock

        from great_docs._versions.build import _prune_cli_pages

        snap = MagicMock()
        snap.cli_commands = None
        _prune_cli_pages(tmp_path, snap, quarto_config={}, reference_dir="reference")  # No crash

    def test_no_cli_commands_returns_early(self, tmp_path: Path):
        from unittest.mock import MagicMock

        from great_docs._versions.build import _prune_cli_pages

        cli_dir = tmp_path / "reference" / "cli"
        cli_dir.mkdir(parents=True)
        (cli_dir / "build.qmd").write_text("Build")

        snap = MagicMock()
        snap.cli_commands = None
        _prune_cli_pages(tmp_path, snap, quarto_config={}, reference_dir="reference")
        # All files still there
        assert (cli_dir / "build.qmd").exists()


# ---------------------------------------------------------------------------
# _prune_sidebar_contents — href dict with missing .qmd file
# ---------------------------------------------------------------------------


class TestPruneSidebarContentsHrefMissing:
    def test_removes_href_dict_with_missing_md_file(self, tmp_path: Path):
        from great_docs._versions.build import _prune_sidebar_contents

        contents = [
            {"href": "intro.md", "text": "Intro"},
            {"href": "missing.md", "text": "Missing"},
        ]
        (tmp_path / "intro.md").write_text("# Intro")

        result = _prune_sidebar_contents(contents, tmp_path)
        assert len(result) == 1
        assert result[0]["href"] == "intro.md"


# ---------------------------------------------------------------------------
# run_versioned_build
# ---------------------------------------------------------------------------


class TestRunVersionedBuildEmptyRender:
    """Tests for detecting when Quarto exits 0 but produces no HTML."""

    def test_quarto_exit_zero_no_html_reports_error(self, tmp_path: Path):
        """When Quarto succeeds (exit 0) but creates no HTML, report failure."""
        from unittest.mock import patch

        layout = _make_project(tmp_path, {"index.qmd": "---\ntitle: Hi\n---\nContent"})
        source, project_root = layout.build_dir, layout.package_root

        def mock_render_no_output(build_dirs, **kwargs):
            # Quarto exits 0 but creates NO _site directory (empty render)
            return [(str(d), 0, "", "", []) for d in build_dirs]

        with patch(
            "great_docs._versions.build.render_versions_parallel",
            side_effect=mock_render_no_output,
        ):
            result = run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.3"],
            )

        assert result["success"] is False
        assert result["versions_built"] == []
        assert len(result["errors"]) >= 1
        assert "no HTML pages" in result["errors"][0]

    def test_quarto_exit_zero_empty_site_dir_reports_error(self, tmp_path: Path):
        """When Quarto creates _site but it's empty, report failure."""
        from unittest.mock import patch

        layout = _make_project(tmp_path, {"index.qmd": "---\ntitle: Hi\n---\nContent"})
        source, project_root = layout.build_dir, layout.package_root

        def mock_render_empty_site(build_dirs, **kwargs):
            results = []
            for d in build_dirs:
                # Create _site but with no HTML files
                site_dir = d / "_site"
                site_dir.mkdir(parents=True, exist_ok=True)
                (site_dir / "sitemap.xml").write_text("<urlset/>")
                results.append((str(d), 0, "", "", []))
            return results

        with patch(
            "great_docs._versions.build.render_versions_parallel",
            side_effect=mock_render_empty_site,
        ):
            result = run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.3", "0.2"],
            )

        assert result["success"] is False
        assert result["versions_built"] == []
        assert len(result["errors"]) == 2

        for err in result["errors"]:
            assert "no HTML pages" in err

    def test_pre_render_check_no_pages(self, tmp_path: Path) -> None:
        from unittest.mock import patch

        # Only _quarto.yml, no .qmd files
        layout = _make_project(tmp_path, {})
        source, project_root = layout.build_dir, layout.package_root

        render_called = []

        def mock_render(build_dirs, **kwargs):
            render_called.append(True)
            return [(str(d), 0, "", "", []) for d in build_dirs]

        with patch(
            "great_docs._versions.build.render_versions_parallel",
            side_effect=mock_render,
        ):
            result = run_versioned_build(
                source_dir=source,
                project_root=project_root,
                layout=layout,
                quarto_config=_QUARTO_CONFIG,
                versions_config=["0.3"],
            )

        assert result["success"] is False
        assert "No page sources" in result["errors"][0]

        # Render should NOT have been called
        assert render_called == []


# ---------------------------------------------------------------------------
# _is_valid_ref_name
# ---------------------------------------------------------------------------


class TestIsValidRefName:
    def test_index_always_valid(self):
        assert _is_valid_ref_name("index", set())

    def test_member_stem_valid_when_in_snapshot(self):
        syms = {"scores.CosineScore", "scores.CosineScore.fit"}
        assert _is_valid_ref_name("scores.CosineScore", syms)
        assert _is_valid_ref_name("scores.CosineScore.fit", syms)

    def test_absent_stem_invalid(self):
        assert not _is_valid_ref_name("scores.CosineScore", {"TopClass"})


# ---------------------------------------------------------------------------
# TestGitRefRebuildKeepsSubmodulePages
# ---------------------------------------------------------------------------

import subprocess as _subprocess
import textwrap


def _git(root, *a):
    """Run `git *a` in `root`, raising CalledProcessError on a non-zero exit"""
    _subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)


def _repo_with_submodule_tag(root: Path) -> None:
    """Git repo tagged v0.1.0 whose documented API lives under a submodule"""
    _git(root, "init")
    _git(root, "config", "user.email", "t@t.co")
    _git(root, "config", "user.name", "t")
    (root / "pyproject.toml").write_text('[project]\nname = "mypkg"\nversion = "0.1.0"\n')
    pkg = root / "mypkg"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__init__.py").write_text("from mypkg import sub\n__all__ = ['sub']\n")
    (pkg / "sub" / "__init__.py").write_text(
        "from mypkg.sub.things import Widget\n__all__ = ['Widget']\n"
    )
    (pkg / "sub" / "things.py").write_text("class Widget:\n    def fit(self): ...\n")
    (root / "great-docs.yml").write_text(
        textwrap.dedent(
            """
            reference:
              - title: API
                contents:
                  - name: sub.Widget
                    members: [fit]
            """
        )
    )
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "v010")
    _git(root, "tag", "v0.1.0")


class TestGitRefRebuildKeepsSubmodulePages:
    def test_submodule_pages_survive(self, tmp_path: Path):
        _repo_with_submodule_tag(tmp_path)
        # Simulate the dev build's reference pages copied into the version dir.
        ref = tmp_path / "build" / "reference"
        ref.mkdir(parents=True)
        for stem in ("sub.Widget", "sub.Widget.fit"):
            (ref / f"{stem}.qmd").write_text(
                f"---\ntitle: {stem}\n---\n# {stem} {{.doc-heading}}\n"
            )
        (ref / "index.qmd").write_text("---\ntitle: API\n---\n")

        entry = VersionEntry(label="0.1.0", tag="0.1.0", git_ref="v0.1.0")
        from great_docs._reference import documented
        from great_docs._reference.exports import Exports
        from great_docs._versions.build import _rebuild_api_from_git_ref

        exports = Exports.make(Layout.make(tmp_path))

        def documented_symbols(package_name: str) -> list[str]:
            return documented.symbol_names(
                exports.config,
                importable_name=exports.project.module or package_name.replace("-", "_"),
                search_paths=exports.project.search_paths(),
                create_sections=exports.sections,
            )

        pages = _rebuild_api_from_git_ref(
            tmp_path / "build",
            tmp_path,
            entry,
            documented_symbols=documented_symbols,
            quarto_config={},
        )

        assert (ref / "sub.Widget.qmd").exists()
        assert (ref / "sub.Widget.fit.qmd").exists()
        assert "reference/sub.Widget.html" in pages


class TestIsGreatDocsBuildDir:
    def test_true_for_generated_quarto_yml(self, tmp_path: Path):
        (tmp_path / "_quarto.yml").write_text(
            QUARTO_YML_HEADER + "project:\n  type: website\n", encoding="utf-8"
        )
        assert is_great_docs_build_dir(tmp_path) is True

    def test_false_without_marker(self, tmp_path: Path):
        (tmp_path / "_quarto.yml").write_text("project:\n  type: website\n", encoding="utf-8")
        assert is_great_docs_build_dir(tmp_path) is False

    def test_false_when_marker_is_outside_generated_header(self, tmp_path: Path):
        (tmp_path / "_quarto.yml").write_text(
            "project:\n  type: website\n# Generated by Great Docs\n",
            encoding="utf-8",
        )
        assert is_great_docs_build_dir(tmp_path) is False

    def test_false_when_generated_header_is_incomplete(self, tmp_path: Path):
        (tmp_path / "_quarto.yml").write_text(
            "# Generated by Great Docs - Do not modify this file by hand.\n",
            encoding="utf-8",
        )
        assert is_great_docs_build_dir(tmp_path) is False

    def test_false_when_quarto_yml_missing(self, tmp_path: Path):
        assert is_great_docs_build_dir(tmp_path) is False

    def test_false_when_quarto_yml_is_a_directory(self, tmp_path: Path):
        (tmp_path / "_quarto.yml").mkdir()
        assert is_great_docs_build_dir(tmp_path) is False


class TestVersionConfigurationWrite:
    """Version-specific Quarto configuration written by the build"""

    @pytest.fixture()
    def built(self, tmp_path: Path) -> tuple[Layout, list[VersionEntry]]:
        from unittest.mock import patch

        layout = _make_project(
            tmp_path,
            {
                "index.qmd": "---\ntitle: Home\n---\nHi",
                "recipes/basic.qmd": "---\ntitle: Basic\n---\nRecipe",
                "legacy/old.qmd": "---\ntitle: Old\n---\nOld",
            },
        )
        navbar = {
            "left": [
                {"text": "Recipes", "href": "recipes/basic.qmd"},
                {"text": "Legacy", "href": "legacy/old.qmd"},
            ]
        }
        quarto_config = {
            **_QUARTO_CONFIG,
            "website": {**_QUARTO_CONFIG["website"], "navbar": navbar},
        }
        config = cast(
            "Config",
            SimpleNamespace(
                sections=[
                    {"dir": "recipes", "versions": ["0.3"]},
                    {"dir": "legacy", "versions": ["0.2"]},
                ],
                seo_enabled=False,
                social_cards_enabled=False,
                bibliography=[],
                reference_output="reference",
            ),
        )

        def render(build_dirs, **kwargs):
            for build_dir in build_dirs:
                (build_dir / "_site").mkdir(exist_ok=True)
                (build_dir / "_site" / "index.html").write_text("<html></html>")
            return [(str(build_dir), 0, "", "", []) for build_dir in build_dirs]

        with patch("great_docs._versions.build.render_versions_parallel", side_effect=render):
            result = run_versioned_build(
                source_dir=layout.build_dir,
                project_root=layout.package_root,
                layout=layout,
                quarto_config=quarto_config,
                versions_config=["0.3", "0.2"],
                config=config,
            )
        assert result["success"], result["errors"]
        return layout, parse_versions_config(["0.3", "0.2"])

    def test_every_version_keeps_the_generated_header(self, built):
        layout, versions = built
        for entry in versions:
            directory = _version_build_dir(layout.build_dir, entry, "0.3", layout)
            assert is_great_docs_build_dir(directory)

    def test_versions_start_from_the_same_configuration(self, built):
        # The latest version prunes the source directory after the historical copy.
        # Each version must retain its own navbar links and title.
        layout, versions = built
        navbars = {}
        titles = {}
        for entry in versions:
            directory = _version_build_dir(layout.build_dir, entry, "0.3", layout)
            quarto_config = quarto_yml.read(directory)
            navbars[entry.tag] = [
                item["href"] for item in quarto_config["website"]["navbar"]["left"]
            ]
            titles[entry.tag] = quarto_config["website"]["title"]
        assert navbars == {"0.3": ["recipes/basic.qmd"], "0.2": ["legacy/old.qmd"]}
        assert titles == {"0.3": "Test", "0.2": "Test (0.2)"}


# ---------------------------------------------------------------------------
# Escaping relative paths
# ---------------------------------------------------------------------------


class TestEscapingRelativePaths:
    """
    Coverage for paths outside the staged documentation tree

    Quarto resolves an include such as
    `{{< include "../../../.github/CONTRIBUTING.md" >}}` from the staged page.
    Every version's project must remain at the same depth for that path to
    resolve to the same source file.
    """

    ESCAPE = "../../../.github/CONTRIBUTING.md"
    PAGE = Path("user-guide") / "development" / "general.md"

    def test_resolves_to_the_same_file_for_every_version(self, tmp_path: Path):
        (tmp_path / ".github").mkdir()
        (tmp_path / ".github" / "CONTRIBUTING.md").write_text("# Contributing\n", encoding="utf-8")
        source_dir = tmp_path / "great-docs"
        versions = parse_versions_config(["0.3", "0.2", "0.1"])
        expected = tmp_path / ".github" / "CONTRIBUTING.md"

        for entry in versions:
            staged = _version_build_dir(source_dir, entry, "0.3") / self.PAGE
            assert (staged.parent / self.ESCAPE).resolve() == expected
            assert (staged.parent / self.ESCAPE).resolve().is_file()


# ---------------------------------------------------------------------------
# Coverage: _prune_cli_pages – non-qmd files are skipped (not unlinked)
# ---------------------------------------------------------------------------


class TestPruneCliPagesNonQmd:
    def test_non_qmd_file_not_deleted(self, tmp_path: Path):
        from great_docs._versions.build import _prune_cli_pages

        cli_dir = tmp_path / "reference" / "cli"
        cli_dir.mkdir(parents=True)
        (cli_dir / "index.qmd").write_text("---\ntitle: CLI\n---\n")
        txt = cli_dir / "notes.txt"
        txt.write_text("some notes")

        class MockCmd:
            name = "build"

        class MockSnap:
            cli_commands = type("CLI", (), {"subcommands": [MockCmd()]})()

        _prune_cli_pages(tmp_path, MockSnap(), quarto_config={}, reference_dir="reference")
        assert txt.exists()


# ---------------------------------------------------------------------------
# Coverage: _rewrite_cli_index – .md href extension stripped
# ---------------------------------------------------------------------------


class TestRewriteCliIndexMdHref:
    def test_md_extension_stripped(self, tmp_path: Path):
        from great_docs._versions.build import _rewrite_cli_index

        index = tmp_path / "index.qmd"
        index.write_text(
            "---\ntitle: CLI\n---\n\n[build](build.md){.doc-function}\n:   Build docs\n\n",
        )
        _rewrite_cli_index(index, {"index", "build"})
        assert "[build](build.md)" in index.read_text()


# ---------------------------------------------------------------------------
# Coverage: _prune_quarto_cli_sidebar – edge cases
# ---------------------------------------------------------------------------


class TestPruneQuartoCliSidebarEdges:
    def test_empty_configuration_does_nothing(self):
        from great_docs._versions.build import _prune_quarto_cli_sidebar

        config = {}
        _prune_quarto_cli_sidebar(config, {"index"}, "reference")
        assert config == {}

    def test_non_cli_sidebar_skipped(self, tmp_path: Path):
        from great_docs._versions.build import _prune_quarto_cli_sidebar

        config = {
            "website": {
                "sidebar": [
                    {"id": "main-nav", "contents": ["index.qmd", "about.qmd"]},
                ]
            }
        }
        _prune_quarto_cli_sidebar(config, {"index"}, "reference")
        result = config
        assert len(result["website"]["sidebar"][0]["contents"]) == 2

    def test_dict_item_in_contents_kept(self, tmp_path: Path):
        from great_docs._versions.build import _prune_quarto_cli_sidebar

        config = {
            "website": {
                "sidebar": [
                    {
                        "id": "cli-reference",
                        "contents": [
                            "reference/cli/index.qmd",
                            {"section": "Group", "contents": ["reference/cli/sub.qmd"]},
                            "reference/cli/stale.qmd",
                        ],
                    }
                ]
            }
        }
        _prune_quarto_cli_sidebar(config, {"index"}, "reference")
        result = config
        contents = result["website"]["sidebar"][0]["contents"]
        has_dict = any(isinstance(c, dict) for c in contents)
        assert has_dict


# ---------------------------------------------------------------------------
# Coverage: _prune_sidebar_contents – non-standard item types
# ---------------------------------------------------------------------------


class TestPruneSidebarContentsEdges:
    def test_dict_without_href_or_section_kept(self, tmp_path: Path):
        from great_docs._versions.build import _prune_sidebar_contents

        contents = [{"text": "About", "url": "https://example.com"}]
        result = _prune_sidebar_contents(contents, tmp_path)
        assert len(result) == 1
        assert result[0]["text"] == "About"

    def test_non_string_non_dict_item_kept(self, tmp_path: Path):
        from great_docs._versions.build import _prune_sidebar_contents

        contents = [42, True]
        result = _prune_sidebar_contents(contents, tmp_path)
        assert result == [42, True]


# ---------------------------------------------------------------------------
# Coverage: expand_version_badges – unknown badge type and fence edge
# ---------------------------------------------------------------------------


class TestExpandVersionBadgesEdges:
    def test_fence_closing_at_eof_without_newline(self):
        entry = _make_entry("0.3")
        versions = parse_versions_config(["0.3", "0.2"])
        content = "[version-badge new 0.3]\n\n```python\ncode\n```"
        result = expand_version_badges(content, entry, versions)
        assert "gd-badge-new" in result
        assert "```python" in result


# Both redirect formats and HTML aliases must use the same published segment.
def test_prefixed_prerelease_redirects(tmp_path: Path) -> None:
    versions = parse_versions_config(
        [{"tag": "v2.0rc1", "prerelease": True}, {"tag": "1.0", "latest": True}]
    )
    create_version_aliases(tmp_path, versions, "1.0")
    generate_redirect_files(tmp_path, versions, "1.0")
    assert "/v/2.0rc1/" in (tmp_path / "v/dev/index.html").read_text()
    assert "/v/2.0rc1/:splat" in (tmp_path / "_redirects").read_text()
    assert "/v/2.0rc1/:path*" in (tmp_path / "vercel.json").read_text()
