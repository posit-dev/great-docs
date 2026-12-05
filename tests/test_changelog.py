from pathlib import Path
from typing import Any

import pytest

from great_docs._contribution import Contribution, NavbarLink
from great_docs._project.repository import Repository
from great_docs._project.layout import Layout
from great_docs._website import changelog
from great_docs._yaml import split_front_matter
from tests.support import StubRemote, write_config

REPO = Repository("github", "https://github.com", "owner", "repo")


@pytest.fixture
def layout(tmp_path: Path) -> Layout:
    """Create a project layout with an existing build directory"""
    (tmp_path / "great-docs.yml").write_text("", encoding="utf-8")
    layout = Layout.make(tmp_path)
    layout.build_dir.mkdir(parents=True)
    return layout


def _release(
    tag: str, body: str = "", *, prerelease: bool = False, name: str = ""
) -> dict[str, Any]:
    """
    Create a release in the format returned by `Remote.repository_releases`

    Parameters
    ----------
    tag
        The release's tag.
    body
        The release notes.
    prerelease
        Whether the release is a pre-release.
    name
        The release title; GitHub returns an empty title when none is set.

    Returns
    -------
    :
        The release, published on 2026-01-01.
    """
    return {
        "tag_name": tag,
        "name": name,
        "body": body,
        "published_at": "2026-01-01T00:00:00Z",
        "html_url": f"https://github.com/owner/repo/releases/tag/{tag}",
        "prerelease": prerelease,
    }


def _page(layout: Layout) -> str:
    """Read the changelog page from the layout's build directory"""
    return (layout.build_dir / "changelog.qmd").read_text(encoding="utf-8")


def test_write_page_lists_each_release(tmp_path: Path, layout: Layout):
    config = write_config(tmp_path)
    remote = StubRemote(
        releases=[
            _release("v2.0.0rc1", "Notes for #3.", prerelease=True, name="Version 2"),
            _release("v1.0.0"),
        ]
    )
    reported: list[str] = []

    contribution = changelog.write_page(config, layout, REPO, remote, report=reported.append)

    assert contribution == Contribution(navbar=(NavbarLink("Changelog", "changelog.qmd"),))
    assert reported == [f"Created {layout.build_dir / 'changelog.qmd'}"]
    assert _page(layout) == (
        "---\n"
        "title: Changelog\n"
        "gd-auto-generated: true\n"
        "body-classes: gd-changelog-page\n"
        "gd-autolink: false\n"
        "toc: true\n"
        "toc-depth: 1\n"
        "toc-title: Releases\n"
        "shift-heading-level-by: -1\n"
        "---\n"
        "\n"
        "This changelog is generated automatically from \n"
        "[GitHub Releases](https://github.com/owner/repo/releases).\n"
        "\n"
        "## Version 2  {.changelog-version}\n"
        "\n"
        "*2026-01-01* · *(pre-release)* · "
        "[GitHub](https://github.com/owner/repo/releases/tag/v2.0.0rc1)\n"
        "\n"
        "Notes for [#3](https://github.com/owner/repo/issues/3).\n"
        "\n"
        "## v1.0.0  {.changelog-version}\n"
        "\n"
        "*2026-01-01* · [GitHub](https://github.com/owner/repo/releases/tag/v1.0.0)\n"
    )


def test_write_page_without_releases_writes_nothing(tmp_path: Path, layout: Layout):
    config = write_config(tmp_path)
    reported: list[str] = []

    contribution = changelog.write_page(config, layout, REPO, StubRemote(), report=reported.append)

    assert contribution is None
    assert reported == []
    assert not (layout.build_dir / "changelog.qmd").exists()


@pytest.mark.parametrize(("lang", "expected"), [("fr", "Versions"), ("ja", "リリース")])
def test_write_page_translates_the_toc_title(
    tmp_path: Path, layout: Layout, lang: str, expected: str
):
    config = write_config(tmp_path, {"quarto": {"format": {"html": {"lang": lang}}}})
    remote = StubRemote(releases=[_release("v1.0.0")])

    _ = changelog.write_page(config, layout, REPO, remote, report=print)

    assert f"toc-title: {expected}\n" in _page(layout)


def test_write_page_quotes_a_translated_toc_title(
    tmp_path: Path, layout: Layout, monkeypatch: pytest.MonkeyPatch
):
    """Preserve quotes and colons in the translated TOC title after a YAML round trip"""
    title = 'Releases: "all"'
    monkeypatch.setattr(changelog, "translate", lambda key, lang: title)
    remote = StubRemote(releases=[_release("v1.0.0")])

    _ = changelog.write_page(write_config(tmp_path), layout, REPO, remote, report=print)

    front_matter, _ = split_front_matter(_page(layout))
    assert front_matter.get("toc-title") == title
    assert front_matter.get("gd-auto-generated") is True


def test_write_page_labels_the_link_in_the_site_language(tmp_path: Path, layout: Layout):
    config = write_config(tmp_path, {"quarto": {"format": {"html": {"lang": "fr"}}}})
    remote = StubRemote(releases=[_release("v1.0.0")])

    contribution = changelog.write_page(config, layout, REPO, remote, report=print)

    link = NavbarLink("Journal des modifications", "changelog.qmd")
    assert contribution == Contribution(navbar=(link,))


@pytest.mark.parametrize(("max_releases", "expected"), [(None, 2), (1, 1)])
def test_write_page_limits_the_releases(
    tmp_path: Path, layout: Layout, max_releases: int | None, expected: int
):
    config = write_config(tmp_path, {"changelog": {"max_releases": 2}})
    remote = StubRemote(releases=[_release(f"v1.{i}") for i in range(3)])

    _ = changelog.write_page(config, layout, REPO, remote, max_releases=max_releases, report=print)

    assert _page(layout).count("{.changelog-version}") == expected


def test_write_page_nests_note_headings_under_the_release(tmp_path: Path, layout: Layout):
    config = write_config(tmp_path)
    body = "# Title\n\n## Features\n\n### Detail"
    remote = StubRemote(releases=[_release("v1.0.0", body)])

    _ = changelog.write_page(config, layout, REPO, remote, report=print)

    assert "# Title\n\n### Features\n\n#### Detail\n" in _page(layout)


def test_write_page_shows_note_shortcodes_as_written(tmp_path: Path, layout: Layout):
    """Escape shortcodes in notes, in code too, and leave escaped ones as they are"""
    config = write_config(tmp_path)
    body = (
        "New `{{< keys >}}` and {{< icon name >}} shortcodes.\n\n"
        '```markdown\n{{< hr color="red" >}}\n```\n\n'
        "Already escaped: `{{{< var x >}}}` and `{{</* meta y */>}}`."
    )
    remote = StubRemote(releases=[_release("v1.0.0", body)])

    _ = changelog.write_page(config, layout, REPO, remote, report=print)

    assert (
        "New `{{{< keys >}}}` and {{{< icon name >}}} shortcodes.\n\n"
        '```markdown\n{{{< hr color="red" >}}}\n```\n\n'
        "Already escaped: `{{{< var x >}}}` and `{{</* meta y */>}}`.\n"
    ) in _page(layout)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "Fixed (#42) and #100.",
            "Fixed ([#42](https://github.com/owner/repo/issues/42)) and "
            "[#100](https://github.com/owner/repo/issues/100).",
            id="bare-issue",
        ),
        pytest.param(
            "See gh issue #7 and GH PR #9.",
            "See [#7](https://github.com/owner/repo/issues/7) and "
            "[#9](https://github.com/owner/repo/issues/9).",
            id="gh-prefix",
        ),
        pytest.param(
            "Thanks @some-user.",
            "Thanks [@some-user](https://github.com/some-user).",
            id="mention",
        ),
        pytest.param(
            r"\#12 by \@bob doesn\'t \"break\"",
            "[#12](https://github.com/owner/repo/issues/12) by [@bob](https://github.com/bob) "
            'doesn\'t "break"',
            id="backslash-escapes",
        ),
        pytest.param(
            "Full Changelog: https://github.com/owner/repo/compare/v1...v2",
            "Full Changelog: [https://github.com/owner/repo/compare/v1...v2]"
            "(https://github.com/owner/repo/compare/v1...v2)",
            id="compare-url",
        ),
        pytest.param("Write to user@example.com", "Write to user@example.com", id="email"),
        pytest.param(
            "[#42](https://github.com/owner/repo/issues/42)",
            "[#42](https://github.com/owner/repo/issues/42)",
            id="linked-issue",
        ),
        pytest.param(
            "[https://github.com/owner/repo/compare/v1...v2]"
            "(https://github.com/owner/repo/compare/v1...v2)",
            "[https://github.com/owner/repo/compare/v1...v2]"
            "(https://github.com/owner/repo/compare/v1...v2)",
            id="linked-compare-url",
        ),
    ],
)
def test_linkify_references(text: str, expected: str):
    assert changelog.linkify_references(text, REPO) == expected


@pytest.mark.parametrize("provider", ["github", "gitlab"])
@pytest.mark.parametrize(
    "text",
    [
        "[#12 by @ada](https://example.org/path(#34))",
        "[text `@ada` #12](https://example.org/#23)",
        "![#12 @ada](image.png)",
        "[#12 @ada][reference]",
        "[reference]: https://example.org/#12",
        "<https://example.org/#12>",
    ],
)
def test_existing_markdown_links_are_preserved(provider: str, text: str) -> None:
    repo = Repository.parse(f"https://{provider}.com/owner/repo")
    assert repo is not None
    assert changelog.linkify_references(text, repo) == text


def test_gitlab_references_use_project_routes_and_same_instance_profiles() -> None:
    repo = Repository("gitlab", "https://code.example.org/gitlab", "team/subgroup", "pkg")
    text = "Fix #12 and !34 with @ada.user and `#55 !66 @code`. [#77](https://example.org)"
    assert changelog.linkify_references(text, repo) == (
        f"Fix [#12]({repo.issues_url}/12) and [!34]({repo.requests_url}/34) "
        "with [@ada.user](https://code.example.org/gitlab/ada.user) and `#55 !66 @code`. "
        "[#77](https://example.org)"
    )
    assert changelog.linkify_references("Ask @team/docs and user@example.org", repo) == (
        "Ask [@team/docs](https://code.example.org/gitlab/team/docs) and user@example.org"
    )


def test_gitlab_changelog_uses_provider_labels_and_release_destinations(
    tmp_path: Path, layout: Layout
) -> None:
    repo = Repository("gitlab", "https://gitlab.com", "team/subgroup", "pkg")
    release = _release("v2.0", "Fix #12 and !34")
    release["html_url"] = repo.release_url("v2.0")
    assert (
        changelog.write_page(
            write_config(tmp_path), layout, repo, StubRemote(releases=[release]), report=print
        )
        is not None
    )
    page = _page(layout)
    assert f"[GitLab Releases]({repo.releases_url})" in page
    assert f"[GitLab]({repo.release_url('v2.0')})" in page
    assert f"[!34]({repo.requests_url}/34)" in page


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "Use `@dataclass` for #3.",
            "Use `@dataclass` for [#3](https://github.com/owner/repo/issues/3).",
            id="code-span",
        ),
        pytest.param("Run ``a ` #3`` here", "Run ``a ` #3`` here", id="double-backtick-span"),
        pytest.param(r"Type `\@x` or `\#3`", r"Type `\@x` or `\#3`", id="escapes-in-code-span"),
        pytest.param(
            "```py\n# see #12\n@dataclass\n```\nThanks @bob",
            "```py\n# see #12\n@dataclass\n```\nThanks [@bob](https://github.com/bob)",
            id="backtick-fence",
        ),
        pytest.param(
            "~~~\n#12 ```\n~~~~\n#3",
            "~~~\n#12 ```\n~~~~\n[#3](https://github.com/owner/repo/issues/3)",
            id="tilde-fence",
        ),
        pytest.param("Notes\n\n```\n@x #12", "Notes\n\n```\n@x #12", id="unclosed-fence"),
        pytest.param(
            "A lone ` here.\n\nThanks @bob for `x`.",
            "A lone ` here.\n\nThanks [@bob](https://github.com/bob) for `x`.",
            id="span-within-a-paragraph",
        ),
    ],
)
def test_linkify_references_leaves_code_unchanged(text: str, expected: str):
    assert changelog.linkify_references(text, REPO) == expected
