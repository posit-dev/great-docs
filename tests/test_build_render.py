"""
Tests for the build steps that render the site with Quarto
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

from great_docs._build import quarto, render
from great_docs._build.log import BuildLog
from great_docs._build.steps import StepError
from great_docs._project.layout import Layout
from tests.support import mock_config, write_config

TRANSIENT = quarto.RenderResult(
    1,
    "ERROR: NotFound: No such file or directory (os error 2): rename 'copy.tmp' -> 'index.html'",
    [],
)
FAILED = quarto.RenderResult(1, "Error: bad YAML", [])
RENDERED = quarto.RenderResult(0, "", [{"page": "index.qmd", "seconds": 1.0}])
EMPTY = quarto.RenderResult(0, "", [])


@pytest.fixture
def quarto_render() -> Generator[MagicMock]:
    """
    Replace the Quarto render with a stub and Quarto's environment with an empty one

    Yields
    ------
    :
        The render stub; set its `side_effect` to the results of successive renders.
    """
    with (
        patch("great_docs._build.quarto.environment", return_value={}),
        patch("great_docs._build.quarto.render") as stub,
    ):
        yield stub


@pytest.mark.parametrize(
    ("no_execute", "no_freeze"), [(False, False), (True, False), (False, True)]
)
def test_site_retries_a_transient_failure(
    tmp_path: Path, quarto_render: MagicMock, no_execute: bool, no_freeze: bool
) -> None:
    _ = write_config(tmp_path)
    quarto_render.side_effect = [TRANSIENT, RENDERED]
    log = MagicMock(spec=BuildLog)

    result = render.site(
        mock_config(),
        Layout.make(tmp_path),
        {},
        log,
        1,
        {},
        None,
        no_execute=no_execute,
        no_freeze=no_freeze,
    )

    assert result == (RENDERED, None)
    assert quarto_render.call_count == 2
    assert [call.kwargs["no_execute"] for call in quarto_render.call_args_list] == [
        no_execute,
        no_execute,
    ]
    assert [call.kwargs["no_freeze"] for call in quarto_render.call_args_list] == [
        no_freeze,
        no_freeze,
    ]
    log.warn.assert_called_once()


@pytest.mark.parametrize(("results", "renders"), [([FAILED], 1), ([TRANSIENT, TRANSIENT], 2)])
def test_site_stops_after_a_lasting_failure(
    tmp_path: Path, quarto_render: MagicMock, results: list[quarto.RenderResult], renders: int
):
    """
    Any other failure, or a second transient one, stops the build
    """
    _ = write_config(tmp_path)
    quarto_render.side_effect = results
    log = MagicMock(spec=BuildLog)

    with pytest.raises(StepError, match="Quarto render failed"):
        _ = render.site(mock_config(), Layout.make(tmp_path), {}, log, 1, {}, None)

    assert quarto_render.call_count == renders


def test_site_names_the_signal_that_stopped_quarto(tmp_path: Path, quarto_render: MagicMock):
    _ = write_config(tmp_path)
    quarto_render.return_value = quarto.RenderResult(-9, "", [])
    log = MagicMock(spec=BuildLog)

    with pytest.raises(StepError) as error:
        _ = render.site(mock_config(), Layout.make(tmp_path), {}, log, 1, {}, None)

    assert error.value.message == (
        "Quarto render failed: Quarto was stopped by SIGKILL"
        " (the system may have run out of memory)"
    )


@pytest.mark.parametrize(
    ("returncode", "expected"),
    [
        (1, "Quarto render failed"),
        (137, "Quarto render failed: Quarto was stopped by SIGKILL"),
        (-15, "Quarto render failed: Quarto was stopped by SIGTERM"),
        (-200, "Quarto render failed: Quarto was stopped by signal 200"),
    ],
)
def test_failure_message_names_a_signal(returncode: int, expected: str):
    assert quarto.failure_message(returncode).startswith(expected)


@pytest.mark.parametrize(
    "stderr",
    [
        "[1/2] index.qmd\n\x1b[31mERROR (/quarto/main.lua:3828) cannot open filters/local file.lua: "
        "No such file or directory\n\x1b[39m",
        "ERROR (/quarto/main.lua:3828) cannot open {build}/filters/local file.lua: "
        "No such file or directory",
        "ERROR: NotFound: No such file or directory (os error 2): "
        "lstat '{build}/filters/local file.lua'",
        "ERROR: Include directive failed.\n  in file {build}/index.qmd, \n"
        "  could not find file {build}/filters/local file.lua.",
    ],
)
def test_site_explains_where_to_configure_a_missing_build_input(
    tmp_path: Path, quarto_render: MagicMock, stderr: str
) -> None:
    _ = write_config(tmp_path)
    layout = Layout.make(tmp_path)
    source = layout.source_dir / "filters" / "local file.lua"
    source.parent.mkdir()
    source.touch()
    log = MagicMock(spec=BuildLog)
    stderr = stderr.format(build=layout.build_dir)
    quarto_render.side_effect = [quarto.RenderResult(1, stderr, []), RENDERED]

    with pytest.raises(StepError, match="Quarto render failed") as failure:
        _ = render.site(mock_config(), layout, {}, log, 1, {}, None)

    assert failure.value.detail.startswith(stderr)
    assert "Add `filters/local file.lua` to `site_root.files`" in failure.value.detail
    quarto_render.assert_called_once()
    log.warn.assert_not_called()


@pytest.mark.parametrize("has_nested_source", [False, True])
def test_site_checks_the_correct_source_for_a_single_nested_page(
    tmp_path: Path, quarto_render: MagicMock, has_nested_source: bool
) -> None:
    _ = write_config(tmp_path)
    layout = Layout.make(tmp_path)
    relative = Path("filters/local.lua")
    for directory in (Path(), Path("examples")) if has_nested_source else (Path(),):
        source = layout.source_dir / directory / relative
        source.parent.mkdir(parents=True)
        source.touch()
    stderr = (
        "ERROR (/quarto/main.lua:3828) cannot open filters/local.lua: No such file or directory"
    )
    quarto_render.return_value = quarto.RenderResult(1, stderr, [])
    log = MagicMock(spec=BuildLog)
    inputs = {"files": {"input": [str(layout.build_dir / "examples" / "index.qmd")]}}
    inspect = MagicMock(return_value=inputs)

    with (
        patch.object(quarto, "inspect_project", inspect, create=True),
        pytest.raises(StepError, match="Quarto render failed") as failure,
    ):
        _ = render.site(mock_config(), layout, {}, log, 1, {}, None)

    if has_nested_source:
        assert "Add `examples/filters/local.lua` to `site_root.files`" in failure.value.detail
    else:
        assert failure.value.detail == stderr
    inspect.assert_called_once()


@pytest.mark.parametrize("where", ["outside", "staged", "absent"])
def test_site_reports_a_missing_file_without_an_unverified_staging_hint(
    tmp_path: Path, quarto_render: MagicMock, where: str
) -> None:
    _ = write_config(tmp_path)
    layout = Layout.make(tmp_path)
    path = layout.build_dir / "renameSync.lua"
    if where == "outside":
        (layout.source_dir / path.name).touch()
        path = layout.build_dir.parent / "outside" / path.name
    elif where == "staged":
        (layout.source_dir / path.name).touch()
        path.parent.mkdir()
        path.touch()
    stderr = f"ERROR (/quarto/main.lua:3828) cannot open {path}: No such file or directory"
    quarto_render.side_effect = [quarto.RenderResult(1, stderr, []), RENDERED]
    log = MagicMock(spec=BuildLog)

    with pytest.raises(StepError, match="Quarto render failed") as failure:
        _ = render.site(mock_config(), layout, {}, log, 1, {}, None)

    assert failure.value.detail == stderr
    quarto_render.assert_called_once()
    log.warn.assert_not_called()


def test_site_warns_when_quarto_renders_no_pages(tmp_path: Path, quarto_render: MagicMock):
    _ = write_config(tmp_path)
    quarto_render.return_value = EMPTY
    log = MagicMock(spec=BuildLog)

    _ = render.site(mock_config(), Layout.make(tmp_path), {}, log, 1, {}, None)

    log.warn.assert_called_once_with("Quarto rendered no pages. Check the project's render inputs.")


def test_site_accepts_a_render_with_muted_logs(tmp_path: Path, quarto_render: MagicMock):
    _ = write_config(tmp_path)
    quarto_render.return_value = EMPTY
    log = MagicMock(spec=BuildLog)
    layout = Layout.make(tmp_path)
    page = layout.build_dir / "_site" / "index.html"
    page.parent.mkdir(parents=True)
    page.touch()

    _ = render.site(mock_config(), layout, {}, log, 1, {}, None)

    log.warn.assert_not_called()


def test_site_accepts_the_output_summary_without_progress(tmp_path: Path):
    _ = write_config(tmp_path)
    log = MagicMock(spec=BuildLog)
    with patch("great_docs._build.quarto.subprocess.Popen", autospec=True) as popen:
        process = popen.return_value
        process.returncode = 0
        process.stderr = iter(["Output created: _site/index.html\n"])
        process.stdout = iter(())

        _ = render.site(mock_config(), Layout.make(tmp_path), {}, log, 1, {}, None)

    log.warn.assert_not_called()


def test_site_logs_a_multiline_warning_from_the_last_page(tmp_path: Path) -> None:
    _ = write_config(tmp_path)
    log = MagicMock(spec=BuildLog)
    lines = [
        "[1/2] index.qmd\n",
        "[2/2] example.qmd\n",
        "\x1b[33mWARNING (/quarto/main.lua:10090) \n",
        "The following string was found in the document: ::::\n",
        "\n",
        "Check the fenced div.\n",
        "\x1b[39m\n",
        "Output created: _site/index.html\n",
    ]
    with patch("great_docs._build.quarto.subprocess.Popen", autospec=True) as popen:
        process = popen.return_value
        process.returncode = 0
        process.stderr = iter(lines)
        process.stdout = iter(())

        result, _ = render.site(mock_config(), Layout.make(tmp_path), {}, log, 1, {}, None)

    assert result.stderr == "".join(lines)
    assert [entry["page"] for entry in result.page_timings] == ["index.qmd", "example.qmd"]
    log.warn.assert_called_once_with(
        "example.qmd: WARNING (/quarto/main.lua:10090)\n"
        "The following string was found in the document: ::::\n\n"
        "Check the fenced div."
    )


def test_site_logs_the_warnings_of_lua_filters(tmp_path: Path) -> None:
    _ = write_config(tmp_path)
    log = MagicMock(spec=BuildLog)
    lines = [
        "[1/2] index.qmd\n",
        "(W) interlinks: no match for pkg.missing\n",
        "[2/2] example.qmd\n",
        "(W) [termshow] 'file' attribute is required\n",
        "Output created: _site/index.html\n",
    ]
    with patch("great_docs._build.quarto.subprocess.Popen", autospec=True) as popen:
        process = popen.return_value
        process.returncode = 0
        process.stderr = iter(lines)
        process.stdout = iter(())

        _ = render.site(mock_config(), Layout.make(tmp_path), {}, log, 1, {}, None)

    assert log.warn.call_args_list == [
        call("index.qmd: WARN interlinks: no match for pkg.missing"),
        call("example.qmd: WARN [termshow] 'file' attribute is required"),
    ]


def test_an_ordinary_warning_keeps_its_stream_and_stops_at_the_next_message() -> None:
    warnings: list[str] = []
    output = quarto.RenderOutput(lambda _: None, warnings.append)
    output.feed("WARN: first", stream="stderr")
    output.feed("  stdout detail", stream="stdout")
    output.feed("  first detail", stream="stderr")
    output.feed("unrelated stderr output", stream="stderr")
    output.feed("WARN: second", stream="stderr")
    output.feed("  second detail", stream="stderr")
    output.feed("Output created: _site/one.html", stream="stderr")
    output.finish()

    assert warnings == [
        "_site/one.html: WARN: first\n  first detail",
        "_site/one.html: WARN: second\n  second detail",
    ]
