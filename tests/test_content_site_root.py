"""
Tests for the pages and files that publish at the site root from beside the configuration
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from great_docs import GreatDocs
from great_docs._build import content, finish
from great_docs._content import authored, site_root
from great_docs._content.site_root import find_pages, select_files, validate
from great_docs._website.quarto_yml import read as read_quarto_yml
from great_docs.config import ConfigError
from tests.support import apply_contributions, make_run


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _docs_project(root: Path, config: str, files: dict[str, str]) -> GreatDocs:
    """
    Create a project whose configuration is in `docs/`, with files beside it
    """
    _write(root, {"pyproject.toml": "[project]\nname = 'pkg'\n"})
    _write(root / "docs", {"great-docs.yml": config, **files})
    docs = GreatDocs(project_path=str(root))
    docs.layout.build_dir.mkdir(parents=True, exist_ok=True)
    return docs


def _names(paths: list[Path]) -> list[str]:
    return [path.name for path in paths]


# ---------------------------------------------------------------------------
# Page discovery
# ---------------------------------------------------------------------------


def test_pages_beside_a_docs_configuration_publish_by_default(tmp_path: Path):
    docs = _docs_project(
        tmp_path,
        "skill:\n  extra_body: skill-extra.md\nsite_root:\n  files: [raw.md]\n",
        {
            "overview.qmd": "",
            "whatsnew.md": "",
            "404.qmd": "",
            "_draft.qmd": "",
            ".hidden.qmd": "",
            "index.qmd": "",
            "README.md": "",
            "skill-extra.md": "",
            "raw.md": "",
            "make_api.py": "",
            "tutorials/intro.qmd": "",
        },
    )

    # Homepage sources, `_` and `.` names, files another setting reads and listed files
    # are never pages; pages in directories are not root pages
    assert _names(find_pages(docs._config, docs.layout)) == [
        "404.qmd",
        "overview.qmd",
        "whatsnew.md",
    ]


def test_only_qmd_pages_publish_beside_a_package_root_configuration(tmp_path: Path):
    _write(
        tmp_path,
        {
            "pyproject.toml": "[project]\nname = 'pkg'\n",
            "great-docs.yml": "",
            "overview.qmd": "",
            "CHANGELOG.md": "",
            "CONTRIBUTING.md": "",
        },
    )
    docs = GreatDocs(project_path=str(tmp_path))

    assert _names(find_pages(docs._config, docs.layout)) == ["overview.qmd"]


def test_a_pages_list_selects_names_and_globs(tmp_path: Path):
    docs = _docs_project(
        tmp_path,
        "site_root:\n  pages: [overview.qmd, 'guide-*.md', missing.qmd]\n",
        {"overview.qmd": "", "guide-a.md": "", "guide-b.md": "", "notes.qmd": ""},
    )

    assert _names(find_pages(docs._config, docs.layout)) == [
        "guide-a.md",
        "guide-b.md",
        "overview.qmd",
    ]
    assert site_root.unmatched_page_patterns(docs._config, docs.layout) == ["missing.qmd"]


def test_pages_false_publishes_no_pages(tmp_path: Path):
    docs = _docs_project(tmp_path, "site_root:\n  pages: false\n", {"overview.qmd": ""})

    assert find_pages(docs._config, docs.layout) == []


def test_root_pages_are_authored_pages_for_checks(tmp_path: Path):
    docs = _docs_project(tmp_path, "", {"index.qmd": "", "overview.qmd": ""})

    pages = authored.find_pages(docs._config, docs.layout, report=print)

    assert _names(pages) == ["index.qmd", "overview.qmd"]


@pytest.mark.parametrize(
    "setting",
    ["site_root: false", "site_root:\n  pages: true", "site_root:\n  pages: [sub/page.qmd]"],
)
def test_invalid_pages_settings_are_rejected(tmp_path: Path, setting: str):
    with pytest.raises(ConfigError, match="site_root"):
        _docs_project(tmp_path, setting, {})


@pytest.mark.parametrize("name", ["/etc/CNAME", "../CNAME", "data/../../x"])
def test_files_outside_the_configuration_directory_are_rejected(tmp_path: Path, name: str):
    with pytest.raises(ConfigError, match=r"site_root\.files"):
        _docs_project(tmp_path, f"site_root:\n  files: ['{name}']\n", {})


# ---------------------------------------------------------------------------
# Collisions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("config", "files", "message"),
    [
        ("", {"skills.qmd": ""}, r"skill\.enabled"),
        ("", {"notes.qmd": "", "notes.md": ""}, "both publish as notes.html"),
        ("site_root:\n  files: [sitemap.xml]\n", {}, r"seo\.sitemap\.enabled"),
        ("site_root:\n  files: [llms.txt]\n", {}, "generates `llms.txt`; set `llms_txt.index`"),
        (
            "llms_txt:\n  index: own.txt\nsite_root:\n  files: [llms.txt]\n",
            {"own.txt": ""},
            "publishes `llms.txt` from `llms_txt.index`",
        ),
        (
            "llms_txt:\n  enabled: false\nsite_root:\n  files: [llms-full.txt]\n",
            {},
            "reserves `llms-full.txt` for `llms_txt.full`",
        ),
        ("site_root:\n  files: [reference/extra.json]\n", {}, "API reference"),
        (
            'site_root:\n  files: ["_gd_scripts/*.py"]\n',
            {"_gd_scripts/restore-freeze.py": ""},
            "stages render scripts",
        ),
        (
            "reference:\n  output: api\nsite_root:\n  files: [api/extra.json]\n",
            {},
            "API reference under `api/`",
        ),
        (
            "sections:\n  - title: Tutorials\n    dir: tutorials\nsite_root:\n  files: [tutorials/a.csv]\n",
            {},
            "section `tutorials`",
        ),
        ("site_root:\n  files: [license.html]\n", {}, "put `license.qmd` beside"),
        ("site_root:\n  files: [overview.html]\n", {"overview.qmd": ""}, "overview.qmd beside"),
    ],
)
def test_names_that_great_docs_writes_are_rejected(
    tmp_path: Path, config: str, files: dict[str, str], message: str
):
    docs = _docs_project(tmp_path, config, files)

    with pytest.raises(ValueError, match=message):
        validate(docs._config, docs.layout)


def test_names_great_docs_does_not_write_in_this_build_are_accepted(tmp_path: Path):
    # A project page and a robots.txt with generation disabled replace nothing generated
    docs = _docs_project(
        tmp_path,
        "seo:\n  robots:\n    enabled: false\nsite_root:\n  files: [robots.txt, CNAME]\n",
        {"contributing.qmd": "", "404.qmd": "", "robots.txt": "", "CNAME": ""},
    )

    validate(docs._config, docs.layout)


def test_generated_names_cover_configured_directories(tmp_path: Path):
    docs = _docs_project(
        tmp_path,
        "sections:\n  - title: Tutorials\n    dir: Getting_Started\n"
        "custom_pages:\n  - dir: marketing\n    output: py\n",
        {},
    )
    names = site_root.generated_names(docs._config, docs.layout)

    for path in (
        "getting-started/index.html",
        "py/page.html",
        "user-guide/x.html",
        "site_libs/x.js",
    ):
        assert site_root.find_generated(path, names) is not None, path
    assert site_root.find_generated("api.json", names) is None
    assert site_root.find_generated("referenced.html", names) is None


# ---------------------------------------------------------------------------
# Publishing pages
# ---------------------------------------------------------------------------


def test_root_pages_publish_with_navbar_links_from_front_matter(tmp_path: Path):
    docs = _docs_project(
        tmp_path,
        "",
        {
            "overview.qmd": "---\ntitle: Overview\nnavbar: true\n---\n\nSee [news](whatsnew.qmd).\n",
            "whatsnew.qmd": (
                "---\ntitle: News\nnavbar:\n  text: What's new\n  after: Overview\n---\n\nNews\n"
            ),
            "notes.qmd": "---\ntitle: Notes\n---\n\nUnlinked\n",
        },
    )
    run = make_run(docs)

    outcome = content.site_root_pages(run, docs._config, docs.layout, page_authors=[])
    apply_contributions(docs, run)

    build = docs.layout.build_dir
    assert outcome == "3 page(s) beside the configuration"
    assert read_quarto_yml(build)["website"]["navbar"]["left"] == [
        {"text": "Overview", "href": "overview.qmd"},
        {"text": "What's new", "href": "whatsnew.qmd"},
    ]
    overview = (build / "overview.qmd").read_text(encoding="utf-8")
    assert "navbar" not in overview
    assert "[news](whatsnew.qmd)" in overview
    assert (build / "notes.qmd").is_file()


def test_guide_links_to_root_pages_point_at_their_published_copies(tmp_path: Path):
    docs = _docs_project(
        tmp_path,
        "",
        {
            "overview.qmd": "---\ntitle: Overview\n---\n",
            "user_guide/intro.qmd": "---\ntitle: Intro\n---\n\n[Overview](../overview.qmd)\n",
        },
    )
    page_map = content.page_map(docs._config, docs.layout, None)

    assert page_map.destination((tmp_path / "docs" / "overview.qmd").resolve()) == (
        docs.layout.build_dir / "overview.qmd"
    )


def test_a_root_page_includes_a_file_relative_to_its_source(tmp_path: Path):
    docs = _docs_project(
        tmp_path,
        "",
        {"overview.qmd": "---\ntitle: Overview\n---\n\n{{< include ../CHANGELOG.md >}}\n"},
    )
    (tmp_path / "CHANGELOG.md").write_text("Changes\n", encoding="utf-8")

    content.site_root_pages(make_run(docs), docs._config, docs.layout, page_authors=[])

    published = docs.layout.build_dir / "overview.qmd"
    include = published.read_text(encoding="utf-8").split("{{< include ")[1].split(" >}}")[0]
    assert (published.parent / include).resolve() == (tmp_path / "CHANGELOG.md").resolve()


def test_the_404_page_never_gets_a_navbar_link_and_warns_without_a_site_url(tmp_path: Path, capsys):
    docs = _docs_project(tmp_path, "", {"404.qmd": "---\ntitle: Gone\nnavbar: true\n---\n"})
    run = make_run(docs)

    content.site_root_pages(run, docs._config, docs.layout, page_authors=[])

    assert all(not contribution.navbar for contribution in run.contributions)
    assert "404.qmd publishes without site_url" in capsys.readouterr().out
    assert "navbar" not in (docs.layout.build_dir / "404.qmd").read_text(encoding="utf-8")


def test_the_404_page_does_not_warn_with_a_site_url(tmp_path: Path, capsys):
    docs = _docs_project(tmp_path, "site_url: https://docs.example.com/", {"404.qmd": ""})

    content.site_root_pages(make_run(docs), docs._config, docs.layout, page_authors=[])

    assert "site_url" not in capsys.readouterr().out


def test_a_root_page_replaces_the_generated_project_page(tmp_path: Path, capsys):
    docs = _docs_project(
        tmp_path, "", {"contributing.md": "---\ntitle: Contributing\n---\n\nOurs\n"}
    )
    generated = docs.layout.build_dir / "contributing.qmd"
    generated.write_text("---\ntitle: Contributing\n---\n\nFrom CONTRIBUTING.md\n")

    content.site_root_pages(make_run(docs), docs._config, docs.layout, page_authors=[])

    assert not generated.exists()
    assert "Ours" in (docs.layout.build_dir / "contributing.md").read_text(encoding="utf-8")
    out = capsys.readouterr().out
    assert "in place of the generated contributing.qmd" in out
    assert "set `show_contributing: false`" in out


def test_replacing_a_switchable_project_page_warns_with_its_switch(tmp_path: Path, capsys):
    docs = _docs_project(tmp_path, "", {"changelog.qmd": "---\ntitle: Changelog\n---\n"})
    (docs.layout.build_dir / "changelog.qmd").write_text("---\ntitle: Changelog\n---\n")

    content.site_root_pages(make_run(docs), docs._config, docs.layout, page_authors=[])

    out = capsys.readouterr().out
    assert "⚠️  Using changelog.qmd" in out
    assert "set `changelog.enabled: false`" in out


# ---------------------------------------------------------------------------
# Publishing files
# ---------------------------------------------------------------------------


def test_listed_files_are_copied_and_published_as_resources(tmp_path: Path):
    docs = _docs_project(
        tmp_path,
        "site_root:\n  files: [CNAME, api.json, 'data/*.csv', 'generated/**', raw.md]\n",
        {
            "CNAME": "docs.example.com\n",
            "data/a.csv": "1\n",
            "data/b.csv": "2\n",
            "raw.md": "# Raw\n",
        },
    )
    run = make_run(docs, quarto_config={"project": {"type": "website"}})

    content.site_root_files(run, docs._config, docs.layout)

    build = docs.layout.build_dir
    assert (build / "CNAME").read_text() == "docs.example.com\n"
    assert (build / "data" / "b.csv").is_file()
    project = run.quarto_config["project"]
    assert project["resources"] == [
        "/CNAME",
        "/api.json",
        "/data/a.csv",
        "/data/b.csv",
        "/generated/**",
        "/raw.md",
        "!/_gd_scripts/**",
    ]
    assert "!raw.md" in project["render"]


def test_execution_inputs_keep_their_paths_and_are_omitted_from_output(tmp_path: Path) -> None:
    docs = _docs_project(
        tmp_path,
        'site_root:\n  files: [CNAME]\n  build_files: ["data/*.csv", private.md]\n',
        {
            "CNAME": "docs.example.com\n",
            "data/private.csv": "series,value\nA,1\n",
            "private.md": "# Scratch notes\n",
            "about.qmd": "# About\n",
        },
    )
    validate(docs._config, docs.layout)
    assert _names(find_pages(docs._config, docs.layout)) == ["about.qmd"]
    project: dict[str, object] = {"type": "website", "post-render": "custom.py"}
    run = make_run(docs, quarto_config={"project": project})

    content.site_root_files(run, docs._config, docs.layout)

    build = docs.layout.build_dir
    assert (build / "data/private.csv").read_bytes() == b"series,value\nA,1\n"
    assert (build / "private.md").read_text() == "# Scratch notes\n"
    assert project["resources"] == ["/CNAME"]
    assert "!private.md" in run.quarto_config["project"]["render"]
    assert project["post-render"] == ["custom.py", "_gd_scripts/omit-build-files.py"]

    site = build / "_site"
    _write(site, {"data/private.csv": "series,value\nA,1\n", "CNAME": "docs.example.com\n"})
    hook = [sys.executable, str(build / "_gd_scripts/omit-build-files.py")]
    subprocess.run(hook, check=True)
    assert not (site / "data/private.csv").exists()
    assert (site / "CNAME").read_text() == "docs.example.com\n"
    assert (build / "data/private.csv").is_file()

    _write(site, {"data/private.csv": "An unrelated output\n"})
    result = subprocess.run(hook, capture_output=True)
    assert result.returncode != 0
    assert b"a different output occupies its site path" in result.stderr
    assert (site / "data/private.csv").read_text() == "An unrelated output\n"


def test_execution_input_is_not_copied_at_a_second_section_path(tmp_path: Path) -> None:
    docs = _docs_project(
        tmp_path,
        "sections:\n  - title: Examples\n    dir: Worked_Examples\n"
        "site_root:\n  build_files: ['Worked_Examples/**/private.csv']\n",
        {
            "Worked_Examples/01-setup/intro.qmd": "[Data](data/private.csv)\n",
            "Worked_Examples/01-setup/data/private.csv": "private\n",
            "Worked_Examples/01-setup/data/public.csv": "public\n",
        },
    )
    validate(docs._config, docs.layout)
    run = make_run(docs, quarto_config={"project": {"type": "website"}})
    content.sections(run, docs._config, docs.layout, page_authors=[])
    content.site_root_files(run, docs._config, docs.layout)

    build = docs.layout.build_dir
    assert (build / "Worked_Examples/01-setup/data/private.csv").read_text() == "private\n"
    assert (build / "worked-examples/setup/data/public.csv").read_text() == "public\n"
    assert not (build / "worked-examples/setup/data/private.csv").exists()
    page = (build / "worked-examples/setup/intro.qmd").read_text()
    assert "[Data](../../Worked_Examples/01-setup/data/private.csv)" in page


@pytest.mark.parametrize(
    ("config", "files", "message"),
    [
        (
            "site_root: {build_files: [data.csv], files: ['*.csv']}\n",
            {"data.csv": ""},
            "site_root.files publishes it",
        ),
        (
            "site_root: {build_files: [search.json]}\n",
            {"search.json": ""},
            "Quarto write the search index",
        ),
        (
            "site_root: {build_files: [user_guide/private.md]}\n",
            {"user_guide/private.md": "# An existing guide page\n"},
            "a page publishes there",
        ),
    ],
)
def test_execution_inputs_cannot_replace_published_files(
    tmp_path: Path, config: str, files: dict[str, str], message: str
) -> None:
    docs = _docs_project(tmp_path, config, files)

    with pytest.raises(ValueError, match=message):
        validate(docs._config, docs.layout)


def test_listed_support_files_follow_their_section_pages(tmp_path: Path, capsys):
    docs = _docs_project(
        tmp_path,
        "sections:\n  - title: Examples\n    dir: Worked_Examples\n"
        "site_root:\n  files: ['Worked_Examples/**/settings.yml']\n",
        {
            "Worked_Examples/01-setup/intro.qmd": "# Setup\n",
            "Worked_Examples/01-setup/settings.yml": "colour: red\n",
            "Worked_Examples/01-setup/03-data/settings.yml": "colour: blue\n",
        },
    )
    validate(docs._config, docs.layout)
    run = make_run(docs, quarto_config={"project": {"type": "website"}})

    content.site_root_files(run, docs._config, docs.layout)

    build = docs.layout.build_dir
    setup = "worked-examples/setup"
    original_setup = "Worked_Examples/01-setup"
    assert (build / setup / "settings.yml").read_bytes() == b"colour: red\n"
    assert (build / setup / "03-data/settings.yml").read_bytes() == b"colour: blue\n"
    assert (build / original_setup / "settings.yml").read_bytes() == b"colour: red\n"
    assert run.quarto_config["project"]["resources"] == [
        f"/{original_setup}/03-data/settings.yml",
        f"/{setup}/03-data/settings.yml",
        f"/{original_setup}/settings.yml",
        f"/{setup}/settings.yml",
    ]
    _write(docs.layout.site_dir, {f"{setup}/settings.yml": "colour: red\n"})
    finish.site_root_files(docs._config, docs.layout)
    assert "is not in the rendered site" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("intro.qmd", r"intro.qmd in section `examples`"),
        ("intro.html", r"intro.qmd in section `examples`"),
        ("index.html", r"the index of section `examples`"),
    ],
)
def test_listed_resources_cannot_replace_section_pages(tmp_path: Path, path: str, message: str):
    docs = _docs_project(
        tmp_path,
        "sections:\n  - title: Examples\n    dir: examples\n    index: true\n"
        f"site_root:\n  files: [examples/{path}]\n",
        {"examples/intro.qmd": "# Introduction\n", f"examples/{path}": ""},
    )

    with pytest.raises(ValueError, match=message):
        validate(docs._config, docs.layout)


def test_listed_resources_cannot_share_a_normalised_path(tmp_path: Path):
    docs = _docs_project(
        tmp_path,
        "sections:\n  - title: Examples\n    dir: examples\n"
        "site_root:\n  files: ['examples/*/settings.yml']\n",
        {
            "examples/01-setup/intro.qmd": "# Introduction\n",
            "examples/01-setup/settings.yml": "colour: red\n",
            "examples/02-setup/run.qmd": "# Run\n",
            "examples/02-setup/settings.yml": "colour: blue\n",
        },
    )

    with pytest.raises(ValueError, match=r"Cannot publish .* as examples/setup/settings.yml"):
        validate(docs._config, docs.layout)


def test_listed_resource_cannot_replace_a_section_page_directory(tmp_path: Path):
    docs = _docs_project(
        tmp_path,
        "sections:\n  - title: Examples\n    dir: examples\n"
        "site_root:\n  files: [examples/01-setup/data]\n",
        {
            "examples/01-setup/intro.qmd": "# Introduction\n",
            "examples/01-setup/data": "This file is not a directory\n",
            "examples/02-setup/data/run.qmd": "# Run\n",
        },
    )
    with pytest.raises(
        ValueError, match=r"Cannot publish examples/setup/data from site_root.files"
    ):
        validate(docs._config, docs.layout)


def test_listed_file_with_its_own_published_address_keeps_it(tmp_path: Path):
    docs = _docs_project(
        tmp_path,
        "sections:\n  - title: Examples\n    dir: Worked_Examples\n"
        "site_root:\n  files: [Worked_Examples/intro.html]\n",
        {"Worked_Examples/intro.qmd": "# Introduction\n", "Worked_Examples/intro.html": "Raw"},
    )
    validate(docs._config, docs.layout)
    run = make_run(docs, quarto_config={"project": {"type": "website"}})

    content.site_root_files(run, docs._config, docs.layout)

    assert run.quarto_config["project"]["resources"] == ["/Worked_Examples/intro.html"]


def test_a_listed_directory_is_rejected(tmp_path: Path):
    docs = _docs_project(tmp_path, "site_root:\n  files: [data]\n", {"data/a.csv": ""})

    with pytest.raises(ValueError, match="data/\\*\\*"):
        select_files(docs._config, docs.layout)


def test_listed_files_missing_from_the_site_warn_after_render(tmp_path: Path, capsys):
    docs = _docs_project(tmp_path, "site_root:\n  files: [CNAME, api.json, '*.csv']\n", {})
    docs.layout.site_dir.mkdir(parents=True)
    (docs.layout.site_dir / "CNAME").write_text("x")

    finish.site_root_files(docs._config, docs.layout)

    out = capsys.readouterr().out
    assert "CNAME" not in out
    assert "site_root.files: api.json is not in the rendered site" in out
    assert "site_root.files: *.csv is not in the rendered site" in out
