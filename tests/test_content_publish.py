from pathlib import Path

import pytest

from great_docs._build import watch
from great_docs._content import publish, user_guide
from great_docs._content.pages import PageMap
from great_docs._project.layout import Layout
from tests.support import write_config


@pytest.fixture
def layout(tmp_path: Path) -> Layout:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (tmp_path / "great-docs.yml").write_text("", encoding="utf-8")
    return Layout.make(tmp_path)


def page_map(root: Path, layout: Layout) -> PageMap:
    config = write_config(root)
    guide = user_guide.discover(config, layout, report=print)
    return PageMap.make(config, layout, guide, [])


def test_copy_asset_keeps_an_identical_copy(tmp_path: Path, layout: Layout):
    source = tmp_path / "logo.svg"
    source.write_text("logo")

    first = publish.copy_asset(layout, source, layout.build_dir / "logo.svg")
    second = publish.copy_asset(layout, source, layout.build_dir / "logo.svg")

    assert first == second
    assert second.read_text() == "logo"


def test_copy_asset_refuses_a_destination_outside_the_build_directory(
    tmp_path: Path, layout: Layout
):
    source = tmp_path / "logo.svg"
    source.write_text("logo")

    with pytest.raises(ValueError, match="escapes the build directory"):
        publish.copy_asset(layout, source, tmp_path / "logo-copy.svg")


@pytest.mark.parametrize(
    "markup",
    ["![Logo](images/logo.png)", '<img src="images/logo.png">', "[Download](images/logo.png)"],
)
def test_a_referenced_file_is_copied_beside_the_page(tmp_path: Path, layout: Layout, markup: str):
    (tmp_path / "images").mkdir()
    (tmp_path / "images/logo.png").write_bytes(b"image")

    result = publish.rebase_references(
        markup,
        tmp_path / "README.md",
        layout.build_dir / "index.qmd",
        layout=layout,
        pages=page_map(tmp_path, layout),
    )

    assert result == markup
    assert (layout.build_dir / "images/logo.png").read_bytes() == b"image"


@pytest.mark.parametrize(
    "reference",
    [
        "https://example.com/logo.png",
        "//example.com/logo.png",
        "data:image/png;base64,abc",
        "#anchor",
        "images/missing.png",
    ],
)
def test_urls_anchors_and_missing_files_are_left_alone(
    tmp_path: Path, layout: Layout, reference: str
):
    markup = f"![Logo]({reference})"

    result = publish.rebase_references(
        markup,
        tmp_path / "README.md",
        layout.build_dir / "index.qmd",
        layout=layout,
        pages=page_map(tmp_path, layout),
    )

    assert result == markup


def test_site_root_asset_is_copied_from_the_configuration_directory(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "sample"\n')
    docs = tmp_path / "docs"
    guide = docs / "user_guide"
    guide.mkdir(parents=True)
    (guide / "app logo.svg").write_bytes(b"guide asset")
    (tmp_path / "app logo.svg").write_bytes(b"package asset")
    (docs / "app logo.svg").write_bytes(b"documentation asset")
    config = docs / "great-docs.yml"
    config.touch()
    layout = Layout.make(tmp_path, config)
    pages = page_map(docs, layout)

    result = publish.rebase_references(
        "![Logo](/app%20logo.svg?palette=warm#icon)",
        guide / "page.qmd",
        layout.build_dir / "user-guide/page.qmd",
        layout=layout,
        pages=pages,
    )

    assert result == "![Logo](../app%20logo.svg?palette=warm#icon)"
    assert (layout.build_dir / "app logo.svg").read_bytes() == b"documentation asset"


def test_missing_site_root_file_warns_without_guessing_site_routes(
    tmp_path: Path, layout: Layout, capsys: pytest.CaptureFixture[str]
) -> None:
    content = "\n".join(
        [
            "![Missing](/missing.svg)",
            "[Route](/guide/start)",
            "[Generated](/search.json)",
            "[Version directory](/v/1.0/)",
            "[External](//example.test/logo.svg)",
        ]
    )
    source = tmp_path / "index.qmd"
    (tmp_path / "search.json").write_text('{"source": "authored"}')

    result = publish.rebase_references(
        content,
        source,
        layout.build_dir / source.name,
        layout=layout,
        pages=page_map(tmp_path, layout),
    )

    assert result == content
    assert not (layout.build_dir / "search.json").exists()
    output = capsys.readouterr().out
    assert source.name in output
    assert "file reference `/missing.svg`" in output
    assert len(output.splitlines()) == 1


def test_a_link_to_a_page_points_at_its_published_path(tmp_path: Path, layout: Layout):
    guide = tmp_path / "user_guide"
    guide.mkdir()
    (guide / "01-start.qmd").write_text("# Start")
    (guide / "02-next.qmd").write_text("# Next")

    result = publish.rebase_references(
        "[Next](02-next.qmd#more)",
        guide / "01-start.qmd",
        layout.build_dir / "user-guide/start.qmd",
        layout=layout,
        pages=page_map(tmp_path, layout),
    )

    assert result == "[Next](next.qmd#more)"


def test_an_include_names_its_file_from_the_published_path(tmp_path: Path, layout: Layout):
    (tmp_path / "CHANGELOG.md").write_text("# Changes")
    source = tmp_path / "user_guide/whatsnew.qmd"
    source.parent.mkdir()
    source.write_text("{{< include ../CHANGELOG.md >}}\n")

    result = publish.rebase_references(
        source.read_text(),
        source,
        layout.build_dir / "user-guide/whatsnew.qmd",
        layout=layout,
        pages=page_map(tmp_path, layout),
    )

    assert result == "{{< include ../../CHANGELOG.md >}}\n"


def test_an_include_of_a_page_names_its_published_copy(tmp_path: Path, layout: Layout):
    guide = tmp_path / "user_guide"
    guide.mkdir()
    (guide / "01-start.qmd").write_text("{{< include 02-next.qmd >}}\n")
    (guide / "02-next.qmd").write_text("# Next")

    result = publish.rebase_references(
        "{{< include 02-next.qmd >}}\n",
        guide / "01-start.qmd",
        layout.build_dir / "user-guide/start.qmd",
        layout=layout,
        pages=page_map(tmp_path, layout),
    )

    assert result == "{{< include next.qmd >}}\n"


def test_page_resolves_project_root_code_includes_inside_and_outside_fences(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "sample"\n')
    example = tmp_path / "snippet.py"
    example.write_text("answer = 42\n")
    docs = tmp_path / "docs"
    docs.mkdir()
    config = docs / "great-docs.yml"
    config.touch()
    layout = Layout.make(tmp_path, config)
    source = docs / "examples.qmd"
    source.write_text(
        "{{< include /../snippet.py >}}\n"
        "\n```python\n{{< include /../snippet.py >}}\n```\n"
        "\n{{< include /missing.py >}}\n"
    )
    destination = layout.build_dir / "examples.qmd"

    _ = publish.page(
        source,
        destination,
        layout=layout,
        pages=page_map(docs, layout),
        add_dates=stamp,
        strip_prefix=False,
        show_breadcrumbs=True,
    )

    published = destination.read_text()
    assert "```python\nanswer = 42\n```" in published
    assert "```python\n{{< include ../../../snippet.py >}}\n```" in published
    assert "<!-- include error: file not found: /missing.py -->" in published
    assert "code include `/missing.py`" in capsys.readouterr().out


@pytest.mark.parametrize("path", ["/notes.md", "missing.md"])
def test_project_relative_and_missing_includes_are_left_alone(
    tmp_path: Path, layout: Layout, path: str
):
    (tmp_path / "notes.md").write_text("Notes")
    markup = f"{{{{< include {path} >}}}}\n"

    result = publish.rebase_references(
        markup,
        tmp_path / "user_guide/page.qmd",
        layout.build_dir / "user-guide/page.qmd",
        layout=layout,
        pages=page_map(tmp_path, layout),
    )

    assert result == markup


def test_a_staged_include_names_its_file_from_the_previewed_page(tmp_path: Path, layout: Layout):
    # The staging build directory sits one level deeper than the previewed one, so a path
    # from the staged page would miss the file once the page is copied into the preview
    (tmp_path / "CHANGELOG.md").write_text("# Changes")
    source = tmp_path / "user_guide/whatsnew.qmd"
    source.parent.mkdir()
    source.write_text("{{< include ../CHANGELOG.md >}}\n")
    staging = watch.stage(layout)

    result = publish.rebase_references(
        source.read_text(),
        source,
        staging.build_dir / "user-guide/whatsnew.qmd",
        layout=staging,
        pages=page_map(tmp_path, staging),
    )

    assert result == "{{< include ../../CHANGELOG.md >}}\n"


def test_a_bibliography_is_shared_and_keeps_the_front_matter_valid(tmp_path: Path, layout: Layout):
    source = tmp_path / "user_guide/page.qmd"
    source.parent.mkdir()
    (tmp_path / "refs.bib").write_text("@book{example, title={Example}}\n")
    content = "---\ntitle: Page\nbibliography: ../refs.bib\n---\n\nText\n"

    result = publish.rebase_references(
        content,
        source,
        layout.build_dir / "user-guide/page.qmd",
        layout=layout,
        pages=page_map(tmp_path, layout),
    )

    assert result == "---\ntitle: Page\nbibliography: ../_shared/refs.bib\n---\n\nText\n"
    assert (layout.build_dir / "_shared/refs.bib").is_file()


def test_front_matter_that_is_not_a_mapping_is_left_alone(tmp_path: Path, layout: Layout):
    content = "---\n- a\n---\n\nText\n"

    result = publish.rebase_references(
        content,
        tmp_path / "page.qmd",
        layout.build_dir / "page.qmd",
        layout=layout,
        pages=page_map(tmp_path, layout),
    )

    assert result == content


def stamp(content: str, source: Path) -> str:
    return f"{content}<!-- dates of {source.name} -->\n"


def test_a_page_is_written_with_its_includes_and_rebased_links(tmp_path: Path, layout: Layout):
    guide = tmp_path / "user_guide"
    guide.mkdir()
    (guide / "snippet.py").write_text("x = 1\n")
    (guide / "02-next.qmd").write_text("# Next")
    source = guide / "01-start.qmd"
    source.write_text(
        "---\ntitle: Start\n---\n\n{{< include snippet.py >}}\n\n[Next](02-next.qmd)\n"
    )
    destination = layout.build_dir / "user-guide/start.qmd"

    front_matter = publish.page(
        source,
        destination,
        layout=layout,
        pages=page_map(tmp_path, layout),
        add_dates=stamp,
        strip_prefix=True,
        show_breadcrumbs=True,
    )

    assert front_matter.string("title") == "Start"
    assert destination.read_text() == (
        "---\ntitle: Start\n---\n\n```python\nx = 1\n```\n\n[Next](next.qmd)\n"
        "<!-- dates of 01-start.qmd -->\n"
    )


def test_a_published_page_drops_a_utf8_bom(tmp_path: Path, layout: Layout):
    source = tmp_path / "user_guide/intro.qmd"
    source.parent.mkdir()
    source.write_bytes(b"\xef\xbb\xbf---\ntitle: Intro\n---\n\nBody\n")
    destination = layout.build_dir / "user-guide/intro.qmd"

    front_matter = publish.page(
        source,
        destination,
        layout=layout,
        pages=page_map(tmp_path, layout),
        add_dates=stamp,
        strip_prefix=True,
        show_breadcrumbs=False,
    )

    assert front_matter.string("title") == "Intro"
    assert destination.read_text(encoding="utf-8") == (
        "---\ntitle: Intro\nbread-crumbs: false\n---\n\nBody\n<!-- dates of intro.qmd -->\n"
    )


def test_a_page_moved_to_the_homepage_has_no_dates(tmp_path: Path, layout: Layout):
    source = tmp_path / "user_guide/intro.qmd"
    source.parent.mkdir()
    source.write_text("# Intro\n")
    pages = page_map(tmp_path, layout)
    destination = layout.build_dir / "user-guide/intro.qmd"

    publish.page(
        source,
        destination,
        layout=layout,
        pages=pages,
        add_dates=stamp,
        strip_prefix=True,
        show_breadcrumbs=True,
        published=pages.homepage,
    )

    assert destination.read_text() == "# Intro\n"


def test_turning_off_breadcrumbs_keeps_the_front_matter_text(tmp_path: Path, layout: Layout):
    source = tmp_path / "examples/demo.qmd"
    source.parent.mkdir()
    source.write_text('---\n# Shown in the card\ntitle: "Demo: one"\n---\n\nText\n')
    destination = layout.build_dir / "examples/demo.qmd"

    publish.page(
        source,
        destination,
        layout=layout,
        pages=page_map(tmp_path, layout),
        add_dates=lambda content, _: content,
        strip_prefix=True,
        show_breadcrumbs=False,
    )

    assert destination.read_text() == (
        '---\n# Shown in the card\ntitle: "Demo: one"\nbread-crumbs: false\n---\n\nText\n'
    )


def test_a_page_that_sets_breadcrumbs_keeps_its_value(tmp_path: Path, layout: Layout):
    source = tmp_path / "user_guide/intro.qmd"
    source.parent.mkdir()
    source.write_text("---\ntitle: Intro\nbread-crumbs: true\n---\n\nText\n")
    destination = layout.build_dir / "user-guide/intro.qmd"

    publish.page(
        source,
        destination,
        layout=layout,
        pages=page_map(tmp_path, layout),
        add_dates=lambda content, _: content,
        strip_prefix=True,
        show_breadcrumbs=False,
    )

    assert destination.read_text() == "---\ntitle: Intro\nbread-crumbs: true\n---\n\nText\n"


def test_a_link_to_a_blog_post_keeps_the_post_name(tmp_path: Path, layout: Layout):
    post = tmp_path / "blog/2024-01-welcome/index.qmd"
    post.parent.mkdir(parents=True)
    post.write_text("# Welcome\n")
    source = tmp_path / "examples/intro.qmd"
    source.parent.mkdir()
    source.write_text("[Welcome](../blog/2024-01-welcome/index.qmd)\n")
    config = write_config(
        tmp_path,
        {
            "sections": [
                {"title": "Blog", "dir": "blog", "type": "blog"},
                {"title": "Examples", "dir": "examples"},
            ]
        },
    )
    destination = layout.build_dir / "examples/intro.qmd"

    publish.page(
        source,
        destination,
        layout=layout,
        pages=PageMap.make(config, layout, None, []),
        add_dates=lambda content, _: content,
        strip_prefix=True,
        show_breadcrumbs=True,
    )

    assert destination.read_text() == "[Welcome](../blog/2024-01-welcome/index.qmd)\n"


def test_a_link_to_a_missing_page_loses_its_numeric_prefixes(tmp_path: Path, layout: Layout):
    source = tmp_path / "examples/intro.qmd"
    source.parent.mkdir()
    source.write_text("[Gone](01-basics/02-missing.qmd#top)\n")
    destination = layout.build_dir / "examples/intro.qmd"

    publish.page(
        source,
        destination,
        layout=layout,
        pages=page_map(tmp_path, layout),
        add_dates=lambda content, _: content,
        strip_prefix=True,
        show_breadcrumbs=True,
    )

    assert destination.read_text() == "[Gone](basics/missing.qmd#top)\n"


def test_directory_metadata_follows_its_pages_and_keeps_the_build_s_files(
    tmp_path: Path, layout: Layout
):
    source = tmp_path / "guide"
    files = {
        "_metadata.yml": "toc: false\n",
        "01-part/_metadata.yaml": "number-sections: true\n",
        "01-part/01-page.qmd": "# Page\n",
        "_drafts/_metadata.yml": "draft: true\n",
        "_drafts/draft.qmd": "# Draft\n",
    }
    for name, text in files.items():
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text(text)
    destination = layout.build_dir / "guide"
    (destination / "part").mkdir(parents=True)
    (destination / "part/_metadata.yaml").write_text("written: by the build\n")
    reports: list[str] = []

    publish.copy_directory_metadata(
        layout,
        [source / "01-part/01-page.qmd", source / "_drafts/draft.qmd"],
        source,
        destination,
        strip_prefix=True,
        report=reports.append,
    )

    assert (destination / "_metadata.yml").read_text() == "toc: false\n"
    assert (destination / "part/_metadata.yaml").read_text() == "written: by the build\n"
    assert not (destination / "_drafts").exists()
    assert reports == [
        f"Skipping {source / '01-part/_metadata.yaml'}: the build already wrote "
        "guide/part/_metadata.yaml"
    ]
