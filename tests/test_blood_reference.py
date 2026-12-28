# pyright: reportPrivateUsage=false
"""
Tests for the API reference of a Blood workspace

`tests/fixtures/blood_workspace` holds two libraries, `demo.shapes` and `demo.units`, and a
program, `demo.app`. `blood_workspace.recorded.json` holds what `blood map` and `blood show`
printed for it, so these tests run without `blood`. The test that compares the recording with a
fresh run is skipped when `blood` is not installed.
"""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from great_docs import GreatDocs
from great_docs._apiref._settings import SourceLinks
from great_docs._build import reference
from great_docs._build.steps import Skipped
from great_docs._langref import blood, blood_signature, render
from great_docs._langref.model import Item, Member, Package, Prose, Reference
from great_docs._project.layout import Layout
from great_docs._project.repository import Repository
from great_docs._website.ai_agents import skill_md
from great_docs._website.identity import Identity
from great_docs._website.seo.structured_data import StructuredData
from tests.support import make_run, write_config

FIXTURE = Path(__file__).parent / "fixtures" / "blood_workspace"
RECORDED: dict[str, dict[str, Any]] = json.loads(
    (FIXTURE.parent / "blood_workspace.recorded.json").read_text(encoding="utf-8")
)
SHOWN = {item["name"]: item for output in RECORDED.values() for item in output.get("items", [])}

BLOOD = blood.find_executable()
requires_blood = pytest.mark.skipif(BLOOD is None, reason="blood not available")

PROGRAM_REPORT = "Leaving out `demo.app`, a program (entry `demo.app.main`)"


def recorded_runner(args: Sequence[str], cwd: Path) -> str:
    """
    Answer a `blood` command from the recording

    A `blood map` must have been recorded as it is. A `blood show` may name any recorded items,
    so that a test can leave some out.
    """
    if args[0] == "show":
        names = dict.fromkeys(args[3:])
        return json.dumps({"ok": True, "items": [SHOWN[name] for name in names]})
    return json.dumps(RECORDED[" ".join(args)])


def read_fixture(
    root: Path = FIXTURE, *, packages: Sequence[str] = (), exclude: Sequence[str] = ()
) -> tuple[Reference, list[str]]:
    """Read the fixture through the recording, with the lines it reports"""
    reports: list[str] = []
    api = blood.read(
        root,
        executable="blood",
        packages=packages,
        exclude=exclude,
        report=reports.append,
        runner=recorded_runner,
    )
    return api, reports


def package(api: Reference, name: str) -> Package:
    return next(package for package in api.packages if package.name == name)


def item(api: Reference, name: str) -> Item:
    return next(item for package in api.packages for item in package.items if item.name == name)


def copy_fixture(tmp_path: Path, name: str = "blood_workspace") -> Path:
    root = tmp_path / name
    shutil.copytree(FIXTURE, root)
    return root


# ---------------------------------------------------------------------------
# Signatures
# ---------------------------------------------------------------------------


class TestSignature:
    @pytest.mark.parametrize(
        ("signature", "stripped"),
        [
            ("pub fn f() -> u8", "fn f() -> u8"),
            ("priv struct Hidden", "struct Hidden"),
            ("struct demo.shapes.Hidden", "struct demo.shapes.Hidden"),
            ("fn public_key() -> str", "fn public_key() -> str"),
        ],
    )
    def test_strip_visibility_removes_a_leading_pub_or_priv(self, signature: str, stripped: str):
        assert blood_signature.strip_visibility(signature) == stripped

    def test_parse_function_keeps_commas_inside_brackets(self):
        function = blood_signature.parse_function(
            "fn Layer.join(move a: (str, str), b: Map<str, [u8]>, f: fn(u8, u8) -> u8)"
            " -> (u8, u8) fails { Error }"
        )

        assert function is not None
        assert function.head == "fn Layer.join"
        assert function.params == ("move a: (str, str)", "b: Map<str, [u8]>", "f: fn(u8, u8) -> u8")
        assert function.tail == "-> (u8, u8) fails { Error }"

    @pytest.mark.parametrize("signature", ["const PI: f64", "fn broken(a: u8"])
    def test_parse_function_needs_a_balanced_parameter_list(self, signature: str):
        assert blood_signature.parse_function(signature) is None

    def test_per_parameter_breaks_two_or_more_parameters(self):
        assert blood_signature.layout("fn f(a: u8, b: u8) -> u8") == (
            "fn f(\n    a: u8,\n    b: u8\n) -> u8"
        )
        assert blood_signature.layout("fn g(a: u8) -> u8") == "fn g(a: u8) -> u8"

    def test_width_breaks_only_a_long_declaration(self):
        short = "fn f(a: u8, b: u8) -> u8"
        long = f"fn f({', '.join(f'parameter_{n}: u64' for n in range(4))}) -> u64"

        assert blood_signature.layout(short, "width") == short
        assert blood_signature.layout(long, "width") == (
            "fn f(\n"
            "    parameter_0: u64,\n"
            "    parameter_1: u64,\n"
            "    parameter_2: u64,\n"
            "    parameter_3: u64\n"
            ") -> u64"
        )

    def test_a_long_closing_line_puts_each_clause_on_its_own_line(self):
        signature = (
            "fn read(src: [u8]) -> Read needs { FileSystem, Clock } fails { ReadError }"
            " requires len(src) > 0"
        )

        assert blood_signature.layout(signature) == (
            "fn read(src: [u8]) -> Read\n"
            "    needs { FileSystem, Clock }\n"
            "    fails { ReadError }\n"
            "    requires len(src) > 0"
        )

    def test_a_struct_lists_its_fields(self):
        point = Item(
            "demo.Point",
            "struct",
            "struct Point",
            members=[Member("x", "f64", ""), Member("y", "f64", "")],
        )

        assert blood_signature.declaration(point) == "struct Point {\n    x: f64\n    y: f64\n}"

    def test_an_enum_lists_tuple_record_and_bare_variants(self):
        shape = Item(
            "demo.Shape",
            "enum",
            "enum Shape",
            members=[
                Member("Circle", "(Point, f64)", ""),
                Member("Square", "{ corner: Point, side: f64 }", ""),
                Member("Empty", None, ""),
            ],
        )

        assert blood_signature.declaration(shape) == (
            "enum Shape {\n"
            "    Circle(Point, f64)\n"
            "    Square { corner: Point, side: f64 }\n"
            "    Empty\n"
            "}"
        )

    @pytest.mark.parametrize(
        "declared",
        [
            Item("demo.Measured", "trait", "trait Measured"),
            Item("demo.Empty", "struct", "struct Empty"),
            Item("demo.PI", "constant", "const PI: f64"),
        ],
    )
    def test_other_declarations_show_their_signature(self, declared: Item):
        assert blood_signature.declaration(declared) == declared.signature

    def test_a_function_follows_the_wrap_setting(self):
        circle = Item("demo.circle", "function", "fn circle(move centre: Point, r: f64) -> Shape")

        assert blood_signature.declaration(circle, "width") == circle.signature
        assert blood_signature.declaration(circle) == (
            "fn circle(\n    move centre: Point,\n    r: f64\n) -> Shape"
        )


# ---------------------------------------------------------------------------
# Workspaces and manifests
# ---------------------------------------------------------------------------


class TestProject:
    def test_a_workspace_lists_its_members_in_pattern_order(self):
        assert blood.member_directories(FIXTURE) == [
            FIXTURE / "pkg" / "shapes",
            FIXTURE / "pkg" / "units",
            FIXTURE / "app",
        ]

    def test_members_skip_comments_and_directories_without_a_manifest(self, tmp_path: Path):
        for name in ("a", "b", "c"):
            (tmp_path / name).mkdir()
            (tmp_path / name / "package.blood").write_text(f'Package {{ name: "{name}" }}\n')
        (tmp_path / "d").mkdir()
        (tmp_path / "workspace.blood").write_text(
            'Workspace {\n    members: [\n        "a"\n        // "b"\n        "c" "d"\n    ]\n}\n'
        )

        assert blood.member_directories(tmp_path) == [tmp_path / "a", tmp_path / "c"]

    def test_a_lone_package_is_its_own_member(self, tmp_path: Path):
        (tmp_path / "package.blood").write_text('Package { name: "demo.solo" }\n')

        assert blood.is_blood_project(tmp_path)
        assert blood.member_directories(tmp_path) == [tmp_path]

    def test_another_directory_has_no_members(self, tmp_path: Path):
        assert not blood.is_blood_project(tmp_path)
        assert blood.member_directories(tmp_path) == []

    def test_a_manifest_names_its_package_rather_than_a_dependency(self):
        assert blood.read_manifest(FIXTURE / "pkg" / "shapes") == blood.Manifest(
            name="demo.shapes",
            version="0.2.0",
            entry=None,
            doc="`demo.shapes`: plane shapes and their measures.",
        )

    def test_a_program_manifest_has_an_entry(self):
        manifest = blood.read_manifest(FIXTURE / "app")

        assert manifest is not None
        assert manifest.entry == "demo.app.main"

    @pytest.mark.parametrize("text", [None, "// Not a manifest\n", 'Package { version: "1" }\n'])
    def test_a_manifest_must_name_its_package(self, tmp_path: Path, text: str | None):
        if text is not None:
            (tmp_path / "package.blood").write_text(text)

        assert blood.read_manifest(tmp_path) is None

    def test_a_workspace_is_named_for_its_directory(self, tmp_path: Path):
        assert blood.project_name(copy_fixture(tmp_path, "groundwork")) == "groundwork"

    def test_a_lone_package_is_named_for_its_package(self, tmp_path: Path):
        (tmp_path / "package.blood").write_text('Package { name: "demo.solo" }\n')

        assert blood.project_name(tmp_path) == "demo.solo"
        assert blood.project_name(tmp_path / "missing") is None

    def test_a_configured_executable_is_used_as_given(self):
        assert blood.find_executable("/opt/blood/bin/blood") == "/opt/blood/bin/blood"


# ---------------------------------------------------------------------------
# Reading a workspace
# ---------------------------------------------------------------------------


class TestRead:
    def test_libraries_are_read_in_name_order_and_programs_left_out(self):
        api, reports = read_fixture()

        assert api.language == "Blood"
        assert api.highlight == "blood"
        assert [package.name for package in api.packages] == ["demo.shapes", "demo.units"]
        assert reports == [PROGRAM_REPORT]

    def test_a_package_has_its_manifest_doc_and_file_docs(self):
        shapes = package(read_fixture()[0], "demo.shapes")

        assert shapes.directory == "pkg/shapes"
        assert shapes.version == "0.2.0"
        assert shapes.doc == "Plane shapes and their measures."
        assert shapes.overview == [
            Prose(
                namespace="demo.shapes",
                text=(
                    "Plane shapes and their measures. Lengths are in [[demo.units.Unit]] values;"
                    " see [[Shape]]\nand [[Nowhere]]."
                ),
            )
        ]

    def test_items_are_types_then_functions_then_constants(self):
        shapes = package(read_fixture()[0], "demo.shapes")

        assert [item.local_name for item in shapes.items] == [
            "Build",
            "Measured",
            "Point",
            "Shape",
            "build",
            "circle",
            "PI",
        ]
        assert [item.kind for item in shapes.items] == [
            "struct",
            "trait",
            "struct",
            "enum",
            "function",
            "function",
            "constant",
        ]

    def test_a_private_type_and_its_methods_are_left_out(self):
        api, _ = read_fixture()
        names = [
            target.name
            for package in api.packages
            for item in package.items
            for target in (item, *item.methods)
        ]

        assert not [name for name in names if "Hidden" in name]

    def test_a_type_has_its_methods_traits_and_variants(self):
        shape = item(read_fixture()[0], "demo.shapes.Shape")

        assert [method.name for method in shape.methods] == [
            "demo.shapes.Shape.area",
            "demo.shapes.Shape.is_empty",
        ]
        assert {method.kind for method in shape.methods} == {"method"}
        assert shape.implements == ["Eq", "Measured", "Show"]
        assert shape.members == [
            Member("Circle", "(Point, f64)", "A circle by its centre and radius."),
            Member("Square", "{ corner: Point, side: f64 }", "A square by its corner and side."),
        ]

    def test_an_item_has_its_full_doc_file_and_line(self):
        api, _ = read_fixture()
        shape = item(api, "demo.shapes.Shape")

        assert shape.signature == "enum Shape"
        assert shape.summary == "A shape."
        assert "```blood\nlet s = circle(p, 1.0) // [[Shape]]\n```" in shape.doc
        assert shape.file == "pkg/shapes/shapes.blood"
        lines = {
            target.local_name: target.line
            for package in api.packages
            for item in package.items
            for target in (item, *item.methods)
        }
        assert lines == {
            "Build": 56,
            "Measured": 41,
            "Point": 7,
            "Shape": 22,
            "area": 30,
            "is_empty": 38,
            "build": 61,
            "circle": 53,
            "PI": 50,
            "Unit": 6,
            "metres": 12,
        }

    def test_a_variant_without_a_payload_has_no_type(self):
        unit = item(read_fixture()[0], "demo.units.Unit")

        assert unit.members == [Member("Metre", None, ""), Member("Foot", None, "")]

    def test_named_packages_are_read_in_order_and_unknown_ones_reported(self):
        api, reports = read_fixture(packages=["demo.units", "demo.nowhere", "demo.shapes"])

        assert [package.name for package in api.packages] == ["demo.units", "demo.shapes"]
        assert reports == ["No package `demo.nowhere` in the project; `blood.packages` names it"]

    def test_exclude_patterns_leave_out_packages_and_items(self):
        api, _ = read_fixture(exclude=["demo.u*", "demo.shapes.Shape*"])

        assert [package.name for package in api.packages] == ["demo.shapes"]
        names = [item.local_name for item in api.packages[0].items]
        assert names == ["Build", "Measured", "Point", "build", "circle", "PI"]

    @requires_blood
    def test_the_recording_matches_blood(self, tmp_path: Path):
        assert BLOOD is not None
        root = copy_fixture(tmp_path)

        api = blood.read(root, executable=BLOOD, report=lambda _: None)

        assert api == read_fixture(root)[0]


class TestOutput:
    @pytest.mark.parametrize(
        ("output", "message"),
        [
            ("Error: no workspace", "not JSON"),
            ("[1, 2]", "not an object"),
            (
                '{"ok": false, "error": "not_found", "message": "no item `x`"}',
                "failed: no item `x`",
            ),
            ('{"ok": false, "error": "not_found"}', "failed: not_found"),
        ],
    )
    def test_unreadable_output_and_errors_raise(self, output: str, message: str):
        with pytest.raises(blood.BloodError, match=message):
            _ = blood._json(output, "blood show")

    def test_an_error_with_results_keeps_them(self):
        output = '{"ok": false, "error": "not_found", "items": [{"name": "a"}]}'

        assert blood._json(output, "blood show")["items"] == [{"name": "a"}]

    def test_a_failure_without_output_raises_with_its_error_output(self, tmp_path: Path):
        run = blood._subprocess_runner(sys.executable)

        with pytest.raises(blood.BloodError, match="failed: broken"):
            _ = run(["-c", "import sys; sys.stderr.write('broken'); sys.exit(2)"], tmp_path)
        with pytest.raises(blood.BloodError, match="failed: exit status 3"):
            _ = run(["-c", "import sys; sys.exit(3)"], tmp_path)

    def test_a_failure_with_output_returns_it(self, tmp_path: Path):
        run = blood._subprocess_runner(sys.executable)

        output = run(["-c", "import sys; print('{\"ok\": false}'); sys.exit(1)"], tmp_path)

        assert json.loads(output) == {"ok": False}

    def test_a_missing_program_raises(self, tmp_path: Path):
        run = blood._subprocess_runner(str(tmp_path / "blood"))

        with pytest.raises(blood.BloodError, match="Could not run `blood map`"):
            _ = run(["map", "."], tmp_path)


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


@pytest.fixture
def written(tmp_path: Path) -> tuple[render.Written, Path]:
    """The fixture's pages, with source links to a GitHub repository"""
    config = write_config(tmp_path, "project_type: blood\n")
    build_dir = tmp_path / "_quarto"
    source = SourceLinks(
        repository=Repository.parse("https://github.com/o/shapes"),
        package_root=FIXTURE,
        repository_root=FIXTURE,
    )
    result = render.write_pages(
        config,
        build_dir,
        read_fixture()[0],
        declaration=blood_signature.declaration,
        project_root=FIXTURE,
        source=source,
    )
    return result, build_dir / "reference"


def page(directory: Path, name: str) -> str:
    return (directory / f"{name}.qmd").read_text(encoding="utf-8")


class TestPages:
    def test_each_package_and_item_has_a_page(self, written: tuple[render.Written, Path]):
        result, _ = written

        assert result.paths == [
            f"reference/{name}.qmd"
            for name in (
                "index",
                "demo.shapes",
                "demo.shapes.Build",
                "demo.shapes.Measured",
                "demo.shapes.Point",
                "demo.shapes.Shape",
                # `build` would share `Build`'s page on a case-insensitive filesystem.
                "demo.shapes.build-function",
                "demo.shapes.circle",
                "demo.shapes.PI",
                "demo.units",
                "demo.units.Unit",
                "demo.units.metres",
            )
        ]
        assert result.unresolved == {"Nowhere": 1}
        assert result.undocumented == []

    def test_the_index_groups_items_under_their_packages(
        self, written: tuple[render.Written, Path]
    ):
        index = page(written[1], "index")

        assert "## [demo.shapes](demo.shapes.qmd) {.doc-group}" in index
        assert "::: {.doc-description}\nPlane shapes and their measures.\n:::" in index
        assert "[Build](demo.shapes.Build.qmd){.doc-class .doc-label .doc-label-struct}" in index
        assert (
            "[build()](demo.shapes.build-function.qmd){.doc-function .doc-label"
            " .doc-label-function}\n\n:   Starts a [`Build`](demo.shapes.Build.qmd)."
        ) in index

    def test_a_package_page_links_its_files_docs_and_items(
        self, written: tuple[render.Written, Path]
    ):
        shapes = page(written[1], "demo.shapes")

        assert 'title: "[demo.shapes]{.doc-object-name .doc-module' in shapes
        assert (
            "::: {.doc-usage-source .doc-package-source}\n"
            "[Source](https://github.com/o/shapes/blob/main/pkg/shapes/package.blood#L1)"
        ) in shapes
        assert (
            "Lengths are in [`demo.units.Unit`](demo.units.Unit.qmd) values;"
            " see [`Shape`](demo.shapes.Shape.qmd)\nand `Nowhere`."
        ) in shapes
        assert "## Types {.doc-classes .doc-pages}" in shapes
        assert "## Functions {.doc-functions .doc-pages}" in shapes
        assert "## Constants {.doc-attributes .doc-pages}" in shapes

    def test_a_type_page_has_its_declaration_variants_traits_and_methods(
        self, written: tuple[render.Written, Path]
    ):
        shape = page(written[1], "demo.shapes.Shape")

        assert (
            'title: "[demo.shapes.Shape]{.doc-object-name .doc-class .doc-label .doc-label-enum}"'
        ) in shape
        assert "https://github.com/o/shapes/blob/main/pkg/shapes/shapes.blood#L22" in shape
        assert "```blood\nenum Shape {\n    Circle(Point, f64)\n" in shape
        assert (
            "[Implements:]{.doc-class-bases} `Eq`{.gd-no-link},"
            " [`Measured`](demo.shapes.Measured.qmd), `Show`{.gd-no-link}"
        ) in shape
        assert "## Variants {.doc-attributes}" in shape
        assert "[]{#demo.shapes.Shape.Circle}" in shape
        assert "::: {#demo.shapes.Shape.area}" in shape
        assert (
            "### [is\\_empty()]{.doc-object-name .doc-function .doc-label .doc-label-method}"
        ) in shape

    def test_links_resolve_within_the_item_and_leave_code_alone(
        self, written: tuple[render.Written, Path]
    ):
        shape = page(written[1], "demo.shapes.Shape")

        assert "[`Shape.area`](demo.shapes.Shape.qmd#demo.shapes.Shape.area)" in shape
        assert "[`Point.x`](demo.shapes.Point.qmd#demo.shapes.Point.x)" in shape
        assert "In code, `[[Shape]]`\nstays as written" in shape
        assert "let s = circle(p, 1.0) // [[Shape]]" in shape
        assert "[`build`](demo.shapes.build-function.qmd)" in page(written[1], "demo.shapes.Build")

    def test_undocumented_members_have_anchors_without_a_section(
        self, written: tuple[render.Written, Path]
    ):
        unit = page(written[1], "demo.units.Unit")

        assert "## Variants" not in unit
        assert "::: {#demo.units.Unit.Metre}" in unit
        assert "::: {#demo.units.Unit.Foot}" in unit

    def test_the_sidebar_has_a_section_per_package(self, written: tuple[render.Written, Path]):
        sidebar = written[0].sidebar

        assert sidebar[0] == {"text": "API Index", "href": "reference/index.qmd"}
        assert [(entry.get("section"), entry.get("href")) for entry in sidebar[1:]] == [
            ("demo.shapes", "reference/demo.shapes.qmd"),
            ("demo.units", "reference/demo.units.qmd"),
        ]
        assert sidebar[2].get("contents") == [
            {"text": "Unit", "href": "reference/demo.units.Unit.qmd"},
            {"text": "metres", "href": "reference/demo.units.metres.qmd"},
        ]

    def test_an_empty_reference_writes_nothing(self, tmp_path: Path):
        config = write_config(tmp_path, "project_type: blood\n")

        result = render.write_pages(
            config,
            tmp_path / "_quarto",
            Reference(language="Blood", highlight="blood"),
            declaration=blood_signature.declaration,
            project_root=tmp_path,
            source=SourceLinks(),
        )

        assert result == render.Written()
        assert not (tmp_path / "_quarto").exists()

    def test_paths_that_differ_in_case_are_suffixed_by_kind(self):
        claimed: dict[str, str] = {}

        assert render._claim("demo.Build", "struct", claimed) == "demo.Build"
        assert render._claim("demo.build", "function", claimed) == "demo.build-function"
        assert render._claim("demo.BUILD", "function", claimed) == "demo.BUILD-function-2"


# ---------------------------------------------------------------------------
# The build
# ---------------------------------------------------------------------------


class TestBuild:
    def test_the_reference_step_writes_pages_and_navigation(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ):
        root = copy_fixture(tmp_path)
        _ = write_config(root, "project_type: blood\nblood:\n  executable: blood\n")
        docs = GreatDocs(project_path=str(root))
        docs.layout.build_dir.mkdir()
        run = make_run(docs)

        with patch(
            "great_docs._langref.blood._subprocess_runner", return_value=recorded_runner
        ) as runner:
            outcome = reference.blood_api(run, docs._config, docs.layout)

        runner.assert_called_once_with("blood")
        assert outcome == "12 Blood reference page(s): 2 package(s), 9 item(s)"
        assert (docs.layout.build_dir / "reference" / "demo.shapes.Shape.qmd").is_file()
        assert run.language_reference == "Blood"
        contribution = run.contributions[-1]
        assert [link.href for link in contribution.navbar] == ["reference/index.qmd"]
        assert [sidebar.id for sidebar in contribution.sidebars] == ["reference"]
        output = capsys.readouterr().out
        assert PROGRAM_REPORT in output
        assert "1 doc link(s) name nothing in the reference: `Nowhere`" in output

    def test_the_step_needs_a_blood_program(self, tmp_path: Path):
        root = copy_fixture(tmp_path)
        _ = write_config(root, "project_type: blood\n")
        docs = GreatDocs(project_path=str(root))

        with (
            patch("great_docs._langref.blood.find_executable", return_value=None),
            pytest.raises(blood.BloodError, match="No `blood` program"),
        ):
            _ = reference.blood_api(make_run(docs), docs._config, docs.layout)

    @pytest.mark.parametrize(
        ("settings", "reason"),
        [
            ("", "not a Blood project"),
            ("project_type: blood\nreference: false\n", "API reference disabled"),
        ],
    )
    def test_the_step_skips_other_projects_and_a_disabled_reference(
        self, tmp_path: Path, settings: str, reason: str
    ):
        root = copy_fixture(tmp_path)
        (root / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
        _ = write_config(root, settings)
        docs = GreatDocs(project_path=str(root))

        outcome = reference.blood_api(make_run(docs), docs._config, docs.layout)

        assert outcome == Skipped(reason)

    def test_settings_name_the_packages_and_exclusions(self, tmp_path: Path):
        config = write_config(
            tmp_path,
            "project_type: blood\nblood:\n  packages: [demo.units]\n  exclude: ['demo.*.PI']\n",
        )

        assert config.is_blood_project
        assert config.blood_executable is None
        assert config.blood_packages == ["demo.units"]
        assert config.blood_exclude == ["demo.*.PI"]


# ---------------------------------------------------------------------------
# Site identity
# ---------------------------------------------------------------------------


class TestIdentity:
    def test_a_workspace_names_the_site(self, tmp_path: Path):
        root = copy_fixture(tmp_path, "groundwork")
        config = write_config(root, "project_type: blood\n")

        assert Identity.make(config, root, None, None).name == "groundwork"

    def test_structured_data_names_the_language(self, tmp_path: Path):
        config = write_config(tmp_path, "project_type: blood\n")

        data = StructuredData.make(config, {}, "Shapes", None, repo_url=None)

        assert data is not None
        assert data.package["programmingLanguage"] == {
            "@type": "ComputerLanguage",
            "name": "Blood",
        }

    def test_the_skill_is_named_for_the_site(self, tmp_path: Path):
        config = write_config(tmp_path, "project_type: blood\ndisplay_name: Ground Truth\n")

        skill = skill_md.compose(config, Layout.make(tmp_path), None, {}, None, repo_url=None)

        assert "\nname: ground-truth\n" in skill
