# pyright: reportPrivateUsage=false
"""
Tests for reading clap-style `--help` output and rendering its pages

Most help pages here are those of `tests/fixtures/blood_cli`, a program that reads its
arguments with `cli` from Blood's standard library, as `blood_cli.recorded.json` holds them.
`tests/test_rust_cli.py` covers the same reader through the Rust extractor.
"""

from __future__ import annotations

import json
import textwrap
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from great_docs._cliref import clap, render
from great_docs._cliref.model import CliCommand, CliOption
from tests.support import mock_config

RECORDED: dict[str, str] = json.loads(
    (Path(__file__).parent / "fixtures" / "blood_cli.recorded.json").read_text(encoding="utf-8")
)

# clap 4's long help, which puts each description below its term
LONG_HELP = textwrap.dedent(
    """\
    Does things

    Usage: app [OPTIONS] <INPUT>

    Arguments:
      <INPUT>
              The input file

    Options:
      -c, --config <PATH>
              The config file.

              Read before any other settings.

          --color <WHEN>
              When to use colour

              Possible values:
              - auto:   Detect the terminal
              - always: Always colour
              - never:  Never colour

              [default: auto]

      -h, --help
              Print help (see a summary with '-h')
    """
)

# clap 3's help, with headings in capitals and the usage below its heading
CLAP_3_HELP = textwrap.dedent(
    """\
    Does things

    USAGE:
        app [OPTIONS] <SUBCOMMAND>

    OPTIONS:
        -c, --config <FILE>    Sets a config file
        -h, --help             Print help information

    SUBCOMMANDS:
        help    Print this message or the help of the given subcommand(s)
        run     Runs the thing
    """
)

# A section of words that are no subcommands, which the program ignores after the command
EXPRESSIONS_HELP = textwrap.dedent(
    """\
    Keeps the features for which a condition holds.

    Usage: app filter --where EXPR

    Options:
      --where EXPR  The condition.

    Expressions:
      values        Numbers, text in single quotes, `true`, `false` and `null`.
      logic         `and`, `or` and `not`, with SQL's rules
                    for null.
    """
)


def runner(pages: Mapping[str, str | None]) -> clap.HelpRunner:
    """Answer a `--help` command from help pages keyed by its arguments"""

    def run(args: Sequence[str]) -> str | None:
        return pages.get(" ".join(args))

    return run


def ship() -> CliCommand:
    """The fixture program's command tree"""
    return clap.parse(RECORDED["--help"], "ship", runner(RECORDED))


def clip() -> CliCommand:
    return ship()["commands"][0]


def option(command: CliCommand, name: str) -> CliOption:
    return next(option for option in command["options"] if name in option["names"])


def page(command: CliCommand) -> str:
    return render.command_page(mock_config(lang="en"), command)


# ---------------------------------------------------------------------------
# Reading help
# ---------------------------------------------------------------------------


class TestCommands:
    def test_subcommands_are_read_from_their_own_help(self):
        tree = ship()

        assert [command["full_path"] for command in tree["commands"]] == [
            "ship clip",
            "ship render",
        ]
        render_command = tree["commands"][1]
        assert render_command["is_group"]
        assert [command["full_path"] for command in render_command["commands"]] == [
            "ship render svg",
            "ship render png",
        ]
        assert render_command["commands"][0]["usage"] == "ship render svg"

    def test_the_description_is_the_text_before_the_usage_line(self):
        tree = ship()

        assert tree["description"] == (
            "Ships things.\n\nA longer description of the tool, which goes on for long enough "
            "that it has to wrap onto a second line in the terminal."
        )
        assert tree["short_help"] == "Ships things"
        assert tree["usage"] == "ship <COMMAND>"

    def test_text_after_the_sections_becomes_examples(self):
        assert ship()["examples"] == ["ship clip a.geojson --bbox 0,0,1,1"]

    def test_the_footer_pointing_at_other_help_is_left_out(self):
        command = clip()

        assert "Run '" not in command["description"]
        assert command["description"].endswith("so no polygon vanishes.")

    def test_a_note_after_the_sections_joins_the_description(self):
        help_text = (
            "Does things.\n\nUsage: app\n\nOptions:\n  -h, --help  Print help\n\nSee the manual.\n"
        )

        command = clap.parse(help_text, "app", runner({}))

        assert command["description"] == "Does things.\n\nSee the manual."

    def test_the_help_command_gets_no_page(self):
        command = clap.parse(CLAP_3_HELP, "app", runner({"run --help": "Runs the thing\n"}))

        assert [sub["name"] for sub in command["commands"]] == ["run"]

    @pytest.mark.parametrize("answer", [None, "same"])
    def test_a_subcommand_whose_help_cannot_be_read_keeps_its_row(self, answer: str | None):
        # A program that ignores the subcommand prints its own help again.
        pages = {"--help": RECORDED["--help"], "render --help": None, "clip --help": None}
        if answer == "same":
            pages = dict.fromkeys(pages, RECORDED["--help"])

        tree = clap.parse(RECORDED["--help"], "ship", runner(pages))

        clip_command = tree["commands"][0]
        assert clip_command["options"] == []
        assert clip_command["description"] == (
            "Keeps the parts of features inside a bounding box; features with nothing inside "
            "are dropped.\n\nEach ring keeps at least four positions, so no polygon vanishes."
        )
        assert clip_command["short_help"] == (
            "Keeps the parts of features inside a bounding box; features with nothing inside "
            "are dropped"
        )

    def test_words_under_another_heading_without_help_of_their_own_are_terms(self):
        pages = {"filter values --help": EXPRESSIONS_HELP, "filter logic --help": None}

        command = clap.parse(EXPRESSIONS_HELP, "filter", runner(pages), ["filter"])

        assert command["commands"] == []
        assert not command["is_group"]
        assert command["terms"] == [
            {
                "term": "values",
                "help": "Numbers, text in single quotes, `true`, `false` and `null`.",
                "section": "Expressions",
            },
            {
                "term": "logic",
                "help": "`and`, `or` and `not`, with SQL's rules for null.",
                "section": "Expressions",
            },
        ]
        assert command["param_sections"] == ["Options", "Expressions"]

    def test_commands_under_another_heading_are_read_from_their_own_help(self):
        help_text = "Usage: app COMMAND\n\nMaps:\n  render  Draws a map\n"
        pages = {"render --help": "Draws a map.\n\nUsage: app render\n"}

        command = clap.parse(help_text, "app", runner(pages))

        assert [sub["full_path"] for sub in command["commands"]] == ["app render"]
        assert command["is_group"]
        assert "terms" not in command

    def test_colour_codes_are_removed(self):
        coloured = "\x1b[1m\x1b[4mUsage:\x1b[0m \x1b[1mapp\x1b[0m\n\n\x1b[1mOptions:\x1b[0m\n"
        coloured += "  \x1b[1m-h\x1b[0m, \x1b[1m--help\x1b[0m  Print help\n"

        command = clap.parse(coloured, "app", runner({}))

        assert command["usage"] == "app"
        assert option(command, "--help")["help"] == "Print help"
        assert clap.program_name(coloured) == "app"

    def test_the_program_is_named_by_the_usage_line(self):
        assert clap.program_name(RECORDED["clip --help"]) == "ship"
        assert clap.program_name(CLAP_3_HELP) == "app"
        assert clap.program_name("Does things\n\nOptions:\n  -h  Help\n") is None

    def test_clap_3_headings_name_the_usual_sections(self):
        command = clap.parse(CLAP_3_HELP, "app", runner({}))

        assert command["usage"] == "app [OPTIONS] <SUBCOMMAND>"
        assert command["param_sections"] == ["Options"]
        assert option(command, "--config")["type"] == "file"
        assert [sub["name"] for sub in command["commands"]] == ["run"]


class TestSections:
    def test_parameters_keep_their_headings_in_order(self):
        command = clip()

        assert command["param_sections"] == ["Input", "Output", "Parameters", "Options"]
        assert [(a["name"], a.get("section")) for a in command["arguments"]] == [
            ("INPUT", "Input"),
            ("OUTPUT", "Output"),
        ]
        assert [o.get("section") for o in command["options"]] == [
            "Output",
            "Parameters",
            "Options",
            "Options",
            "Options",
            "Options",
        ]

    def test_a_description_continues_on_lines_at_its_column(self):
        (input_argument, output_argument) = clip()["arguments"]

        assert input_argument == {
            "name": "INPUT",
            "help": "The layer: a .geojson, .geojsonl, .csv or .tsv file, or `-` for GeoJSON on "
            "standard input.",
            "required": True,
            "default": None,
            "nargs": 1,
            "section": "Input",
        }
        assert not output_argument["required"]

    def test_long_help_puts_descriptions_below_their_terms(self):
        command = clap.parse(LONG_HELP, "app", runner({}))

        assert command["arguments"][0]["help"] == "The input file"
        assert option(command, "--config")["help"] == (
            "The config file.\n\nRead before any other settings."
        )
        assert option(command, "--help")["help"] == "Print help (see a summary with '-h')"

    def test_a_list_of_possible_values_gives_the_choices(self):
        color = option(clap.parse(LONG_HELP, "app", runner({})), "--color")

        assert color["choices"] == ["auto", "always", "never"]
        assert color["default"] == "auto"
        assert color["help"] == (
            "When to use colour\n\nPossible values:\n\n- auto:   Detect the terminal\n"
            "- always: Always colour\n- never:  Never colour"
        )


class TestOptions:
    def test_annotations_give_the_default_choices_and_environment_variable(self):
        command = clip()
        output_format = option(command, "--format")
        verbose = option(command, "--verbose")

        assert output_format["help"] == (
            "The output format, when OUTPUT's name does not say which of these it is meant to be."
        )
        assert output_format["default"] == "geojson"
        assert output_format["choices"] == ["geojson", "csv"]
        assert output_format["type"] == "format"
        assert verbose["help"] == "More output."
        assert verbose["envvar"] == "SHIP_VERBOSE"
        assert verbose["is_flag"]

    def test_a_negatable_flag_has_both_names(self):
        quiet = option(clip(), "--quiet")

        assert quiet["names"] == ["-q", "--quiet", "--no-quiet"]
        assert quiet["name_display"] == "-q, --[no-]quiet"
        assert quiet["is_flag"]

    def test_options_the_usage_line_names_outside_brackets_are_required(self):
        command = clip()

        assert option(command, "--bbox")["required"]
        assert not option(command, "--format")["required"]
        assert not option(command, "--field")["required"]

    def test_paragraphs_of_a_description_are_kept(self):
        assert option(clip(), "--bbox")["help"] == (
            "The box to keep.\n\nGiven in the layer's CRS unless --crs says otherwise."
        )

    @pytest.mark.parametrize(
        ("row", "names", "value_type", "multiple"),
        [
            ("-c, --config <PATH>  Config file", ["-c", "--config"], "path", False),
            ("--color=<WHEN>  When to colour", ["--color"], "when", False),
            ("--color [<WHEN>]  When to colour", ["--color"], "when", False),
            ("-v, --verbose...  More output", ["-v", "--verbose"], None, True),
            ("--path <PATH>...  Paths", ["--path"], "path", True),
            ("-o PATH  Output", ["-o"], "path", False),
        ],
    )
    def test_a_row_gives_the_flags_and_value(
        self, row: str, names: list[str], value_type: str | None, multiple: bool
    ):
        parsed = clap.parse_option(f"  {row}")

        assert parsed is not None
        assert (parsed["names"], parsed["type"], parsed["multiple"]) == (
            names,
            value_type,
            multiple,
        )
        assert parsed["is_flag"] == (value_type is None)

    def test_a_row_without_a_flag_is_no_option(self):
        assert clap.parse_option("  <INPUT>  The input") is None


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


class TestPage:
    def test_the_usage_line_is_shown_as_the_help_gives_it(self):
        assert (
            "```bash\nship clip [OPTIONS] --bbox <MINX,MINY,MAXX,MAXY> <INPUT> [OUTPUT]\n```"
            in page(clip())
        )

    def test_a_command_without_a_usage_line_gets_one(self):
        command = clip()
        del command["usage"]

        assert "```bash\nship clip [OPTIONS] INPUT [OUTPUT]\n```" in page(command)

    def test_each_section_has_its_heading_in_order(self):
        headings = [line for line in page(clip()).splitlines() if line.startswith("## ")]

        assert headings == [
            "## Input {.doc-parameters}",
            "## Output {.doc-parameters}",
            "## Parameters {.doc-parameters}",
            "## Options {.doc-parameters}",
        ]

    def test_without_sections_parameters_go_under_arguments_and_options(self):
        command = clip()
        del command["param_sections"]

        headings = [line for line in page(command).splitlines() if line.startswith("## ")]

        assert headings == ["## Arguments {.doc-parameters}", "## Options {.doc-parameters}"]

    def test_a_section_the_command_does_not_list_falls_back(self):
        command = clip()
        command["param_sections"] = ["Output"]

        headings = [line for line in page(command).splitlines() if line.startswith("## ")]

        assert headings == [
            "## Output {.doc-parameters}",
            "## Arguments {.doc-parameters}",
            "## Options {.doc-parameters}",
        ]

    def test_terms_are_listed_under_their_heading(self):
        text = page(clap.parse(EXPRESSIONS_HELP, "app filter", runner({})))

        headings = [line for line in text.splitlines() if line.startswith("## ")]
        assert headings == ["## Options {.doc-parameters}", "## Expressions {.doc-parameters}"]
        assert '<span class="doc-parameter-name">values</span></code>' in text
        assert ":   `and`, `or` and `not`, with SQL's rules for null.\n" in text

    def test_hidden_options_are_left_out(self):
        command = clip()
        option(command, "--field")["hidden"] = True

        assert "&#45;&#45;field" not in page(command)
        assert "&#45;&#45;format" in page(command)

    def test_the_type_is_left_out_when_the_flags_show_it(self):
        text = page(clip())

        field_term = next(line for line in text.splitlines() if "&#45;&#45;field" in line)
        format_term = next(line for line in text.splitlines() if "&#45;&#45;format" in line)
        assert "doc-parameter-annotation" not in field_term
        assert '<span class="doc-parameter-annotation">&#91;geojson|csv&#93;</span>' in format_term
        assert '<span class="doc-parameter-default">geojson</span>' in format_term

    def test_help_of_several_paragraphs_stays_in_its_definition(self):
        assert (
            ":   **Required.** The box to keep.\n\n"
            "    Given in the layer's CRS unless --crs says otherwise.\n"
        ) in page(clip())

    def test_the_environment_variable_follows_the_help(self):
        assert ":   More output. Environment variable: `SHIP_VERBOSE`.\n" in page(clip())

    def test_after_several_paragraphs_the_environment_variable_is_its_own(self):
        command = clip()
        option(command, "--bbox")["envvar"] = "SHIP_BBOX"

        assert (
            "    Given in the layer's CRS unless --crs says otherwise.\n\n"
            "    Environment variable: `SHIP_BBOX`.\n"
        ) in page(command)

    def test_arguments_say_whether_they_are_required(self):
        text = page(clip())

        assert ":   Required. The layer: a .geojson" in text
        assert ":   Optional. Where to write.\n" in text
