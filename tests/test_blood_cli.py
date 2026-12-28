# pyright: reportPrivateUsage=false
"""
Tests for the CLI reference of a Blood program

`tests/fixtures/blood_cli` holds `demo.cli`, a program that reads its arguments with `cli` from
Blood's standard library and calls itself `ship`. `blood_cli.recorded.json` holds its `--help`
output for each command, so these tests run without `blood`. The test that compares the
recording with a fresh build is skipped when `blood` is not installed.
"""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import patch

import pytest

from great_docs import GreatDocs
from great_docs._build import reference
from great_docs._build.steps import Skipped
from great_docs._cliref import blood as blood_cli
from great_docs._cliref import clap
from great_docs._langref import blood
from tests.support import make_run, write_config

FIXTURES = Path(__file__).parent / "fixtures"
FIXTURE = FIXTURES / "blood_cli"
WORKSPACE = FIXTURES / "blood_workspace"
RECORDED: dict[str, str] = json.loads(
    (FIXTURES / "blood_cli.recorded.json").read_text(encoding="utf-8")
)

BLOOD = blood.find_executable()
requires_blood = pytest.mark.skipif(BLOOD is None, reason="blood not available")


def recorded_build(program: blood_cli.BloodProgram, directory: Path) -> clap.HelpRunner:
    """Stand in for `blood build`, with a program that answers from the recording"""

    def run(args: Sequence[str]) -> str | None:
        return RECORDED.get(" ".join(args))

    return run


def copy_fixture(tmp_path: Path, fixture: Path = FIXTURE) -> Path:
    root = tmp_path / fixture.name
    _ = shutil.copytree(fixture, root)
    return root


def write_package(directory: Path, name: str, entry: str | None = None) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    entry_line = f'    entry: "{entry}"\n' if entry else ""
    (directory / "package.blood").write_text(
        f'Package {{\n    name: "{name}"\n    version: "0.1.0"\n{entry_line}}}\n',
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# Finding the program
# ---------------------------------------------------------------------------


class TestFindProgram:
    def test_a_lone_package_with_an_entry_is_the_program(self):
        program = blood_cli.find_program(FIXTURE)

        assert program == blood_cli.BloodProgram(FIXTURE, "demo.cli", "demo.cli.main")
        assert program.binary_name == "cli"

    def test_a_workspace_has_its_one_program_among_its_libraries(self):
        program = blood_cli.find_program(WORKSPACE)

        assert program == blood_cli.BloodProgram(WORKSPACE, "demo.app", "demo.app.main")

    def test_a_named_program_is_found(self):
        program = blood_cli.find_program(WORKSPACE, "demo.app")

        assert program is not None
        assert program.entry == "demo.app.main"

    @pytest.mark.parametrize(
        ("name", "message"),
        [
            ("demo.nowhere", "No package `demo.nowhere` in the project"),
            ("demo.shapes", "`demo.shapes` is a library, not a program"),
        ],
    )
    def test_a_name_must_be_a_program_of_the_project(self, name: str, message: str):
        with pytest.raises(blood.BloodError, match=message):
            _ = blood_cli.find_program(WORKSPACE, name)

    def test_several_programs_need_a_name(self, tmp_path: Path):
        root = copy_fixture(tmp_path, WORKSPACE)
        write_package(root / "pkg" / "tool", "demo.tool", "demo.tool.main")

        with pytest.raises(blood.BloodError, match=r"several programs \(`demo.tool`, `demo.app`\)"):
            _ = blood_cli.find_program(root)
        program = blood_cli.find_program(root, "demo.tool")
        assert program is not None
        assert program.binary_name == "tool"

    @pytest.mark.parametrize("library", [True, False])
    def test_a_project_without_a_program_has_none(self, tmp_path: Path, library: bool):
        if library:
            write_package(tmp_path, "demo.units")

        assert blood_cli.find_program(tmp_path) is None


# ---------------------------------------------------------------------------
# Reading the program's help
# ---------------------------------------------------------------------------


class TestRead:
    def test_the_command_tree_is_named_as_the_usage_line_names_it(self):
        program = blood_cli.find_program(FIXTURE)
        assert program is not None

        cli = blood_cli.read(program, executable="blood", build=recorded_build)

        assert (cli["name"], cli["entry_point_name"]) == ("ship", "ship")
        assert [command["full_path"] for command in cli["commands"]] == [
            "ship clip",
            "ship render",
        ]
        assert cli["commands"][0]["param_sections"] == [
            "Input",
            "Output",
            "Parameters",
            "Options",
        ]

    def test_the_program_is_built_into_a_directory_that_is_removed(self):
        program = blood_cli.find_program(FIXTURE)
        assert program is not None
        directories: list[Path] = []

        def build(program: blood_cli.BloodProgram, directory: Path) -> clap.HelpRunner:
            directories.append(directory)
            assert directory.is_dir()
            return recorded_build(program, directory)

        _ = blood_cli.read(program, executable="blood", build=build)

        assert len(directories) == 1
        assert not directories[0].exists()

    def test_a_program_that_does_not_run_raises(self):
        program = blood_cli.find_program(FIXTURE)
        assert program is not None

        with pytest.raises(blood.BloodError, match=r"`cli --help` did not run"):
            _ = blood_cli.read(program, executable="blood", build=lambda p, d: lambda args: None)

    @requires_blood
    def test_the_recording_matches_blood(self, tmp_path: Path):
        assert BLOOD is not None
        root = copy_fixture(tmp_path)
        program = blood_cli.find_program(root)
        assert program is not None

        cli = blood_cli.read(program, executable=BLOOD)

        assert cli == blood_cli.read(program, executable="blood", build=recorded_build)
        assert sorted(path.name for path in root.iterdir()) == ["main.blood", "package.blood"]


class TestBuilder:
    """`blood build` runs a Python script named `build` in the project, in place of `blood`"""

    def build(self, tmp_path: Path, script: str) -> clap.HelpRunner:
        root = copy_fixture(tmp_path)
        (root / "build").write_text(script, encoding="utf-8")
        program = blood_cli.find_program(root)
        assert program is not None
        return blood_cli._blood_builder(sys.executable)(program, tmp_path)

    def test_the_program_is_built_from_its_entry_into_the_directory(self, tmp_path: Path):
        script = (
            "import sys, pathlib\n"
            "assert sys.argv[1:3] == ['demo.cli.main', '-o'], sys.argv\n"
            "pathlib.Path(sys.argv[3]).write_text('')\n"
        )

        _ = self.build(tmp_path, script)

        assert (tmp_path / "cli").is_file()

    def test_a_failed_build_raises_with_its_error_output(self, tmp_path: Path):
        script = "import sys\nsys.stderr.write('error: no function main')\nsys.exit(1)\n"

        with pytest.raises(blood.BloodError, match="failed: error: no function main"):
            _ = self.build(tmp_path, script)

    def test_a_build_that_writes_no_program_raises(self, tmp_path: Path):
        with pytest.raises(blood.BloodError, match="wrote no program"):
            _ = self.build(tmp_path, "pass\n")

    def test_a_missing_blood_raises(self, tmp_path: Path):
        program = blood_cli.find_program(FIXTURE)
        assert program is not None

        with pytest.raises(blood.BloodError, match=r"Could not run `blood build demo.cli.main`"):
            _ = blood_cli._blood_builder(str(tmp_path / "blood"))(program, tmp_path)


# ---------------------------------------------------------------------------
# The build
# ---------------------------------------------------------------------------


class TestBuild:
    def docs(self, tmp_path: Path, settings: str, *, executable: bool = True) -> GreatDocs:
        root = copy_fixture(tmp_path)
        blood_settings = "blood:\n  executable: blood\n" if executable else ""
        _ = write_config(root, f"project_type: blood\n{blood_settings}{settings}")
        docs = GreatDocs(project_path=str(root))
        docs.layout.build_dir.mkdir()
        return docs

    def test_the_step_writes_a_page_per_command_and_the_sidebar(self, tmp_path: Path):
        docs = self.docs(tmp_path, "blood_cli:\n  enabled: true\n")
        run = make_run(docs)

        with patch(
            "great_docs._cliref.blood._blood_builder", return_value=recorded_build
        ) as builder:
            outcome = reference.blood_cli(run, docs._config, docs.layout)

        builder.assert_called_once_with("blood")
        assert outcome == "6 Blood CLI reference page(s) (ship)"
        assert run.has_cli_reference
        cli_dir = docs.layout.build_dir / "reference" / "cli"
        written = sorted(str(path.relative_to(cli_dir)) for path in cli_dir.rglob("*.qmd"))
        assert written == [
            "clip.qmd",
            "index.qmd",
            "render.qmd",
            "render/png.qmd",
            "render/svg.qmd",
            "ship.qmd",
        ]
        assert "## Parameters {.doc-parameters}" in (cli_dir / "clip.qmd").read_text("utf-8")
        assert [sidebar.id for sidebar in run.contributions[-1].sidebars] == ["cli-reference"]

    def test_the_step_documents_the_named_program(self, tmp_path: Path):
        docs = self.docs(tmp_path, "blood_cli:\n  enabled: true\n  program: demo.nowhere\n")

        with pytest.raises(blood.BloodError, match="No package `demo.nowhere`"):
            _ = reference.blood_cli(make_run(docs), docs._config, docs.layout)

    def test_the_step_needs_a_blood_program(self, tmp_path: Path):
        docs = self.docs(tmp_path, "blood_cli:\n  enabled: true\n", executable=False)

        with (
            patch("great_docs._langref.blood.find_executable", return_value=None),
            pytest.raises(blood.BloodError, match="No `blood` program"),
        ):
            _ = reference.blood_cli(make_run(docs), docs._config, docs.layout)

    def test_the_step_skips_unless_enabled(self, tmp_path: Path):
        docs = self.docs(tmp_path, "")

        outcome = reference.blood_cli(make_run(docs), docs._config, docs.layout)

        assert outcome == Skipped("Blood CLI not enabled")

    def test_the_step_skips_a_project_without_a_program(self, tmp_path: Path):
        docs = self.docs(tmp_path, "blood_cli:\n  enabled: true\n")
        root = docs.layout.package_root
        write_package(root, "demo.cli")

        outcome = reference.blood_cli(make_run(docs), docs._config, docs.layout)

        assert outcome == Skipped(f"no Blood program in {root}")

    def test_settings_enable_the_reference_and_name_the_program(self, tmp_path: Path):
        config = write_config(tmp_path, "blood_cli:\n  enabled: true\n  program: demo.cli\n")

        assert config.blood_cli_enabled
        assert config.blood_cli_program == "demo.cli"
        assert not write_config(tmp_path, "").blood_cli_enabled
