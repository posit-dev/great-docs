import io
import json
import warnings
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from yaml12 import read_yaml

from great_docs._checks.config_fix import fix_config_text
from great_docs._checks.lint import LintResult, check_config_keys
from great_docs.cli import cli
from great_docs.config import Config


def _load(directory: Path, text: str) -> tuple[dict[str, Any], list[str]]:
    """
    Load a configuration and collect the warnings it raises

    Parameters
    ----------
    directory
        Where to write the configuration. Both sides of a comparison use the same path.
    text
        The configuration.

    Returns
    -------
    :
        The loaded settings and the warning messages.
    """
    path = directory / "great-docs.yml"
    path.write_text(text, encoding="utf-8")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        settings = Config(directory, config_path=path).to_dict()
    return settings, [str(warning.message) for warning in caught]


def _reported(text: str) -> set[str]:
    """
    List the keys lint reports in a configuration

    Parameters
    ----------
    text
        The configuration.

    Returns
    -------
    :
    """
    result = LintResult()
    config: dict[str, Any] = read_yaml(io.StringIO(text)) or {}
    check_config_keys(config, result)
    return {issue.symbol for issue in result.issues}


REWRITES = {
    "github_style": (
        "github_style: icon  # navbar icon\n",
        "repo_style: icon  # navbar icon\n",
    ),
    "github_style under repo_style": (
        "repo_style: button\n# legacy\ngithub_style: icon\ntitle: T\n",
        "repo_style: button\n# legacy\ntitle: T\n",
    ),
    "inline_methods boolean": (
        "inline_methods: false\n",
        "members_on_same_page: false\n",
    ),
    "inline_methods integer": (
        "inline_methods: 8\n",
        "max_members_on_same_page: 8\n",
    ),
    "inline_methods under its replacement": (
        "inline_methods: 8\nmax_members_on_same_page: 2\n",
        "max_members_on_same_page: 2\n",
    ),
    "site without quarto": (
        """\
title: T

# Site settings
site:
  theme: flatly # Quarto theme
  # Site language
  language: fr
  show_dates: true
  # toc-depth: 2

# quarto:
#   website: {}
""",
        """\
title: T

show_dates: true
# Site settings
quarto:
  format:
    html:
      theme: flatly # Quarto theme
      # Site language
      lang: fr
      # toc-depth: 2

# quarto:
#   website: {}
""",
    ),
    "site merged into quarto.format.html": (
        """\
site:
  # Kept: quarto.format.html has no theme
  theme: flatly
  toc: true
  lang: fr
quarto:
  format:
    html:
      toc: false # mine
""",
        """\
quarto:
  format:
    html:
      toc: false # mine
      # Kept: quarto.format.html has no theme
      theme: flatly
      lang: fr
""",
    ),
    "site merged key by key into a nested mapping": (
        """\
site:
  code-tools:
    # Moves beside the toggle
    source: true
    toggle: true
quarto:
  format:
    html:
      code-tools:
        toggle: false
""",
        """\
quarto:
  format:
    html:
      code-tools:
        toggle: false
        # Moves beside the toggle
        source: true
""",
    ),
    "site under quarto without format": (
        "quarto:\n  website:\n    title: T\nsite:\n  theme: flatly\n",
        "quarto:\n  website:\n    title: T\n  format:\n    html:\n      theme: flatly\n",
    ),
    "site in flow style": (
        "site: {theme: flatly, toc: true}\n",
        "quarto: {format: {html: {theme: flatly, toc: true}}}\n",
    ),
    "site.language under site.lang": (
        "site:\n  lang: fr\n  language: de\n",
        "quarto:\n  format:\n    html:\n      lang: fr\n",
    ),
    "site keys already set at the top level": (
        "show_author: false\nsite:\n  show_author: true\n  show_security: false\n",
        "show_author: false\nshow_security: false\n",
    ),
    "language without quarto": (
        "title: T\n# Language for UI text\nlanguage: fr  # French\nshow_dates: true\n",
        "title: T\n# Language for UI text\nquarto:\n  format:\n    html:\n"
        "      lang: fr  # French\nshow_dates: true\n",
    ),
    "language into quarto.format.html": (
        "language: fr\nquarto:\n  format:\n    html:\n      toc: false\n",
        "quarto:\n  format:\n    html:\n      toc: false\n      lang: fr\n",
    ),
    "language under quarto without format": (
        "language: fr\nquarto:\n  website:\n    title: T\n",
        "quarto:\n  website:\n    title: T\n  format:\n    html:\n      lang: fr\n",
    ),
    "language under quarto.format.html.lang": (
        "language: fr\nquarto:\n  format:\n    html:\n      lang: de\n",
        "quarto:\n  format:\n    html:\n      lang: de\n",
    ),
    "language beside site": (
        "language: fr\nsite:\n  theme: flatly\n",
        "quarto:\n  format:\n    html:\n      theme: flatly\n      lang: fr\n",
    ),
    "language under site.lang": (
        "language: fr\nsite:\n  lang: de\n",
        "quarto:\n  format:\n    html:\n      lang: de\n",
    ),
}


@pytest.mark.parametrize("before,after", REWRITES.values(), ids=REWRITES.keys())
def test_fix_rewrites_deprecated_spellings(tmp_path: Path, before: str, after: str):
    rewritten, fixed = fix_config_text(before)

    assert rewritten == after
    assert {issue.symbol for issue in fixed} == _reported(before) - _reported(after)
    assert _reported(after) == set()
    # The rewrite loads to the same configuration, without the deprecation warnings.
    expected, _ = _load(tmp_path, before)
    actual, messages = _load(tmp_path, after)
    assert actual == expected
    assert messages == []
    assert fix_config_text(rewritten) == (rewritten, [])


UNSAFE = {
    "language beside a site that cannot move": "language: fr\nsite:\n  theme: flatly\nquarto:\n",
    "inline_methods with an unreadable value": "inline_methods: many\n",
    "inline_methods negative": "inline_methods: -1\n",
    "site with a null quarto": "site:\n  theme: flatly\nquarto:\n",
    "site with a quoted key": "'site':\n  theme: flatly\n",
}


@pytest.mark.parametrize("text", UNSAFE.values(), ids=UNSAFE.keys())
def test_fix_leaves_findings_without_a_safe_rewrite(text: str):
    assert fix_config_text(text) == (text, [])
    assert _reported(text)


def test_fix_keeps_safe_rewrites_beside_an_unsafe_one():
    rewritten, fixed = fix_config_text("github_style: icon\ninline_methods: many\n")

    assert rewritten == "repo_style: icon\ninline_methods: many\n"
    assert [issue.symbol for issue in fixed] == ["github_style"]


def test_fix_keeps_windows_line_breaks_and_a_missing_final_one():
    rewritten, _ = fix_config_text("title: T\r\nsite:\r\n  theme: flatly")

    assert rewritten == "title: T\r\nquarto:\r\n  format:\r\n    html:\r\n      theme: flatly"


@pytest.mark.filterwarnings("ignore:Global `inline_methods` is deprecated:UserWarning")
def test_lint_fix_rewrites_the_configuration_and_reports_what_remains(tmp_path: Path):
    config = tmp_path / "great-docs.yml"
    config.write_text("github_style: icon\ninline_methods: many\n", encoding="utf-8")
    command = ["lint", "--project-path", str(tmp_path), "--check", "config", "--fix"]

    first = CliRunner().invoke(cli, command)

    assert first.exit_code == 0, first.output
    assert "Fixed 1 issue(s)" in first.output
    assert "Renamed `github_style` to `repo_style`." in first.output
    assert "Replace `inline_methods`" in first.output
    assert config.read_text(encoding="utf-8") == "repo_style: icon\ninline_methods: many\n"

    second = CliRunner().invoke(cli, [*command, "--json"])

    report = json.loads(second.output)
    assert report["fixed"] == []
    assert [issue["symbol"] for issue in report["issues"]] == ["inline_methods"]
    assert config.read_text(encoding="utf-8") == "repo_style: icon\ninline_methods: many\n"


def test_lint_fix_leaves_the_configuration_alone_when_config_is_not_checked(tmp_path: Path):
    config = tmp_path / "great-docs.yml"
    config.write_text("github_style: icon\n", encoding="utf-8")

    result = CliRunner().invoke(
        cli, ["lint", "--project-path", str(tmp_path), "--check", "front-matter", "--fix", "--json"]
    )

    assert json.loads(result.output)["fixed"] == []
    assert config.read_text(encoding="utf-8") == "github_style: icon\n"
