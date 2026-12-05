import json
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import griffe as gf
import pytest

from great_docs._build.ownership import QUARTO_YML_HEADER
from great_docs._builtin.directives import DIRECTIVES
from great_docs._checks.lint import (
    LintIssue,
    LintResult,
    _check_cross_references,
    _check_directive_consistency,
    _check_docstring_style,
    _check_missing_docstrings,
    _extract_frontmatter_upcoming,
    _lost_sections,
    _section_kinds,
    _version_distance,
    check_config_keys,
    run_lint,
)
from great_docs._interlinks import Source
from great_docs._interlinks.sphinx_inventory import Inventory, InventoryEntry
from great_docs._project import Project
from great_docs._project.layout import Layout
from great_docs.config import Config
from tests.support import mock_config, write_pyproject


@pytest.mark.parametrize("directory", [".", "docs", "website"])
@pytest.mark.parametrize("check", ["ambiguous-xref", "stale-badge"])
@pytest.mark.parametrize("relative", [False, True])
def test_lint_includes_shared_sources(
    tmp_path: Path,
    directory: str,
    check: str,
    relative: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from great_docs._checks.lint import (
        _check_ambiguous_references,
        _check_stale_versions,
        _gather_prose,
    )
    from great_docs._project.layout import Layout

    source = tmp_path / directory
    source.mkdir(exist_ok=True)
    config = source / "great-docs.yml"
    section_dir = "recipes" if directory == "." else "../recipes"
    config.write_text(
        f"sections:\n  - title: Recipes\n    dir: {section_dir}\n"
        'versions: ["0.5", "0.4", "0.3", "0.2", "0.1"]\n'
    )
    layout = Layout.make(tmp_path, config)
    prose = "See [](`flush`).\n\n[version-badge new 0.1]\n"
    recipe = tmp_path / "recipes/guide.qmd"
    recipe.parent.mkdir()
    recipe.write_text(prose)
    (source / "index.qmd").write_text(prose)
    (tmp_path / "README.md").write_text(prose)
    for build in (layout.build_dir, layout.build_dir_for("0.1", "0.5")):
        build.mkdir(parents=True)
        (build / "_quarto.yml").write_text(QUARTO_YML_HEADER)
        (build / "index.qmd").write_text(prose)

    result = LintResult()
    monkeypatch.chdir(tmp_path)
    project_root = Path(".") if relative else tmp_path
    expected = {"recipes/guide.qmd", str((source / "index.qmd").relative_to(tmp_path))}
    if check == "ambiguous-xref":
        _check_ambiguous_references(
            {"flush": ("sample.Memory.flush", "sample.Disk.flush")},
            _gather_prose([], project_root, layout),
            result,
        )
        expected.add("README.md")
    else:
        _check_stale_versions(
            Config(layout.package_root, config_path=layout.config_path),
            project_root,
            result,
            layout,
        )
    assert {
        issue.symbol.split(":")[0] for issue in result.issues if issue.check == check
    } == expected


class TestLintIssue:
    def test_to_dict(self):
        issue = LintIssue(
            check="missing-docstring",
            severity="error",
            symbol="MyClass",
            message="No docstring.",
        )
        d = issue.to_dict()

        assert d == {
            "check": "missing-docstring",
            "severity": "error",
            "symbol": "MyClass",
            "message": "No docstring.",
        }


class TestLintResult:
    def test_empty_result(self):
        r = LintResult()

        assert r.status == "pass"
        assert r.errors == []
        assert r.warnings == []
        assert r.infos == []

    def test_status_fail_on_errors(self):
        r = LintResult(issues=[LintIssue("x", "error", "sym", "msg")])

        assert r.status == "fail"

    def test_status_warn_on_warnings(self):
        r = LintResult(issues=[LintIssue("x", "warning", "sym", "msg")])

        assert r.status == "warn"

    def test_status_pass_on_info_only(self):
        r = LintResult(issues=[LintIssue("x", "info", "sym", "msg")])

        assert r.status == "pass"

    def test_to_dict(self):
        r = LintResult(
            package_name="mypackage",
            exports_count=5,
            issues=[
                LintIssue("missing-docstring", "error", "func_a", "No docstring."),
                LintIssue("style-mismatch", "warning", "func_b", "Wrong style."),
            ],
        )
        d = r.to_dict()

        assert d["status"] == "fail"
        assert d["package"] == "mypackage"
        assert d["exports_checked"] == 5
        assert d["summary"]["errors"] == 1
        assert d["summary"]["warnings"] == 1
        assert d["summary"]["info"] == 0
        assert len(d["issues"]) == 2


NUMPY_DOC = """\
Short description.

Parameters
----------
x : int
    The value.
"""

GOOGLE_DOC = """\
Short description.

Args:
    x: The value.
"""

SPHINX_DOC = """\
Short description.

:param x: The value.
:returns: Something.
"""


class TestSectionKinds:
    @pytest.mark.parametrize(
        ("doc", "style"),
        [(NUMPY_DOC, "numpy"), (GOOGLE_DOC, "google"), (SPHINX_DOC, "sphinx")],
    )
    def test_own_parser_reads_the_parameters(self, doc: str, style: str):
        assert "parameters" in _section_kinds(doc, style)

    @pytest.mark.parametrize(
        ("doc", "style"),
        [(NUMPY_DOC, "google"), (GOOGLE_DOC, "numpy"), (SPHINX_DOC, "numpy")],
    )
    def test_foreign_parser_reads_nothing(self, doc: str, style: str):
        assert _section_kinds(doc, style) == set()

    def test_prose_has_no_structure_under_any_parser(self):
        for style in ("numpy", "google", "sphinx"):
            assert _section_kinds("Just a short description.", style) == set()

    def test_empty_string(self):
        assert _section_kinds("", "numpy") == set()


class TestLostSections:
    @pytest.mark.parametrize(
        ("doc", "style"),
        [(NUMPY_DOC, "numpy"), (GOOGLE_DOC, "google"), (SPHINX_DOC, "sphinx")],
    )
    def test_docstring_in_the_configured_style_loses_nothing(self, doc: str, style: str):
        assert _lost_sections(doc, style) == {}

    def test_prose_loses_nothing(self):
        assert _lost_sections("Just a short description.", "numpy") == {}

    def test_numpy_examples_alone_is_not_reported_as_foreign(self):
        """
        An `Examples` section is plain rST, so it must not look like another style

        griffe's own style inference omits `Examples` from its numpy patterns for
        this reason: the section appears in docstrings of every style.
        """
        doc = "Short description.\n\nExamples\n--------\n>>> f(1)\n"

        assert _lost_sections(doc, "numpy") == {}

    def test_google_sections_under_the_numpy_parser_are_reported(self):
        assert _lost_sections(GOOGLE_DOC, "numpy") == {"google": {"parameters"}}

    def test_singular_example_header_is_reported(self):
        """
        `Example:` reaches the reader as an admonition only under the Google parser

        The header is not one that a section-name pattern would list, which is why
        the check asks the parsers instead of matching headers.
        """
        doc = "Short description.\n\nExample:\n    >>> f(1)\n    1\n"

        assert _lost_sections(doc, "numpy") == {"google": {"admonition"}}

    def test_a_foreign_section_beside_native_ones_is_reported(self):
        """A docstring is not excused by the configured parser reading part of it"""
        doc = NUMPY_DOC + "\nExamples:\n    >>> f(1)\n"

        assert _lost_sections(doc, "numpy") == {"google": {"examples"}}


def _mock_exports() -> MagicMock:
    """
    Create an export discovery mock with page checks disabled

    Unset `MagicMock` attributes are truthy. Set empty defaults so page and
    reference checks do not treat mocks as configured content.
    """
    exports = MagicMock()
    exports.config = mock_config(seo_enabled=False, sections=[])
    # The package documents nothing unless a test lists its documented objects.
    exports.sections.return_value = None
    return exports


def _made_from(exports: MagicMock) -> Callable[[Layout], MagicMock]:
    """
    Create a factory that attaches current project facts to an export discovery mock

    Parameters
    ----------
    exports
        The mock to return, with the configuration used to read the project.

    Returns
    -------
    :
        A replacement for `Exports.make`.
    """

    def make(layout: Layout) -> MagicMock:
        exports.project = Project.make(exports.config, layout)
        return exports

    return make


def _make_griffe_obj(kind="function", docstring=None, members=None):
    """Create a mock griffe object."""
    obj = MagicMock()
    obj.kind.value = kind
    if docstring is not None:
        obj.docstring = MagicMock()
        obj.docstring.value = docstring
    else:
        obj.docstring = None
    if members is not None:
        obj.members = members
    else:
        obj.members = {}
    return obj


def _make_pkg(members_dict):
    """Create a mock griffe package with a dict-like members attribute."""
    pkg = MagicMock()
    # Use a real dict for members so __contains__ and __getitem__ work naturally
    pkg.members = members_dict
    return pkg


def _make_documented_item(name, aliases, docstring):
    """Create a mock manifest item, shaped like the `InventoryItem`s `AliasClaims.make` reads."""
    item = MagicMock()
    item.name = name
    item.aliases = aliases
    item.package_reexport = False
    item.obj = _make_griffe_obj(docstring=docstring)
    item.uri = f"reference/{name}.html"
    item.dispname = name
    return item


def _index(documented, external=()):
    """Build the index used by cross-reference checks"""
    from great_docs._apiref.inventory import create_inventory
    from great_docs._interlinks import AliasClaims, build_index

    return build_index(
        create_inventory("mypkg", "", documented),
        AliasClaims.make(documented),
        list(external),
    )


def _documented(*names):
    """Mock manifest items for objects documented under `mypkg`, each claiming its own name."""
    return [_make_documented_item(f"mypkg.{name}", (name,), "Documented.") for name in names]


_UNRESOLVED_ALIAS_PACKAGE = {
    "__init__.py": '''
from mypkg.missing import Gone
from mypkg.cycle import Loop

class Klass:
    """A class"""
    from mypkg.missing import Gone
    from mypkg.cycle import Loop

    def method(self):
        """
        Do something

        Args:
            x: A value.

        %seealso nowhere
        %bogus
        """

    def bare(self):
        pass
''',
    "cycle.py": "from mypkg.cycle2 import Loop\n",
    "cycle2.py": "from mypkg.cycle import Loop\n",
}
"""
A package whose exports and class members include aliases griffe cannot resolve

`Gone` points at a missing module and `Loop` at an import cycle, both at the top
level and inside `Klass`. Of the other members, `Klass.method` has a docstring
that every docstring check flags and `Klass.bare` has none.
"""

_UNRESOLVED_ALIAS_EXPORTS = ["Gone", "Loop", "Klass"]
"""The exports of the unresolved-alias package"""


@pytest.fixture
def unresolved_alias_package() -> Iterator[gf.Module]:
    """Yield a griffe package with unresolved export and class-member aliases"""
    with gf.temporary_visited_package("mypkg", _UNRESOLVED_ALIAS_PACKAGE) as package:
        yield package


class TestCheckMissingDocstrings:
    def test_unresolved_member_aliases_are_skipped(self, unresolved_alias_package: gf.Module):
        result = LintResult()
        _check_missing_docstrings(
            unresolved_alias_package, "mypkg", _UNRESOLVED_ALIAS_EXPORTS, result
        )

        members = {i.symbol for i in result.issues if i.symbol.startswith("Klass.")}
        assert members == {"Klass.bare"}

    def test_export_with_docstring(self):
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring="Documented function.")})
        result = LintResult()
        _check_missing_docstrings(pkg, "mypkg", ["func_a"], result)

        assert len(result.issues) == 0

    def test_export_without_docstring(self):
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring=None)})
        result = LintResult()
        _check_missing_docstrings(pkg, "mypkg", ["func_a"], result)

        assert len(result.issues) == 1
        assert result.issues[0].check == "missing-docstring"
        assert result.issues[0].severity == "error"
        assert result.issues[0].symbol == "func_a"

    def test_export_with_empty_docstring(self):
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring="   ")})
        result = LintResult()
        _check_missing_docstrings(pkg, "mypkg", ["func_a"], result)

        assert len(result.issues) == 1
        assert result.issues[0].check == "missing-docstring"

    def test_class_method_without_docstring(self):
        method = _make_griffe_obj(kind="function", docstring=None)
        cls = _make_griffe_obj(
            kind="class",
            docstring="Documented class.",
            members={"do_stuff": method},
        )
        pkg = _make_pkg({"MyClass": cls})
        result = LintResult()
        _check_missing_docstrings(pkg, "mypkg", ["MyClass"], result)

        assert len(result.issues) == 1
        assert result.issues[0].check == "missing-docstring"
        assert result.issues[0].severity == "warning"
        assert result.issues[0].symbol == "MyClass.do_stuff"

    def test_private_members_skipped(self):
        private_method = _make_griffe_obj(kind="function", docstring=None)
        cls = _make_griffe_obj(
            kind="class",
            docstring="Documented class.",
            members={"_private": private_method},
        )
        pkg = _make_pkg({"MyClass": cls})
        result = LintResult()
        _check_missing_docstrings(pkg, "mypkg", ["MyClass"], result)

        assert len(result.issues) == 0

    def test_init_skipped(self):
        init_method = _make_griffe_obj(kind="function", docstring=None)
        cls = _make_griffe_obj(
            kind="class",
            docstring="Documented class.",
            members={"__init__": init_method},
        )
        pkg = _make_pkg({"MyClass": cls})
        result = LintResult()
        _check_missing_docstrings(pkg, "mypkg", ["MyClass"], result)

        assert len(result.issues) == 0

    def test_unknown_export_skipped(self):
        pkg = _make_pkg({})
        result = LintResult()
        _check_missing_docstrings(pkg, "mypkg", ["nonexistent"], result)

        assert len(result.issues) == 0


class TestCheckCrossReferences:
    def test_unresolved_aliases_are_skipped(self, unresolved_alias_package: gf.Module):
        documented = _documented(
            *_UNRESOLVED_ALIAS_EXPORTS, "Klass.Gone", "Klass.Loop", "Klass.method"
        )
        result = LintResult()
        _check_cross_references(
            unresolved_alias_package,
            "mypkg",
            _UNRESOLVED_ALIAS_EXPORTS,
            documented,
            _index(documented),
            (),
            result,
        )

        assert [(i.check, i.symbol) for i in result.issues] == [("broken-xref", "Klass.method")]

    def test_valid_seealso(self):
        pkg = _make_pkg(
            {
                "func_a": _make_griffe_obj(docstring="Docs.\n\n%seealso func_b"),
                "func_b": _make_griffe_obj(docstring="Docs."),
            }
        )
        result = LintResult()
        _check_cross_references(
            pkg,
            "mypkg",
            ["func_a", "func_b"],
            _documented("func_a", "func_b"),
            _index(_documented("func_a", "func_b")),
            (),
            result,
        )

        assert len(result.issues) == 0

    def test_broken_seealso(self):
        pkg = _make_pkg(
            {
                "func_a": _make_griffe_obj(docstring="Docs.\n\n%seealso nonexistent_func"),
            }
        )
        result = LintResult()
        _check_cross_references(
            pkg,
            "mypkg",
            ["func_a"],
            _documented("func_a"),
            _index(_documented("func_a")),
            (),
            result,
        )

        assert len(result.issues) == 1
        assert result.issues[0].check == "broken-xref"
        assert result.issues[0].severity == "error"
        assert "nonexistent_func" in result.issues[0].message

    def test_broken_reference_in_second_seealso(self):
        pkg = _make_pkg(
            {
                "func_a": _make_griffe_obj(
                    docstring="Docs.\n\n%seealso func_b\n%seealso nonexistent_func"
                ),
                "func_b": _make_griffe_obj(docstring="Docs."),
            }
        )
        result = LintResult()
        _check_cross_references(
            pkg,
            "mypkg",
            ["func_a", "func_b"],
            _documented("func_a", "func_b"),
            _index(_documented("func_a", "func_b")),
            (),
            result,
        )

        assert len(result.issues) == 1
        assert result.issues[0].check == "broken-xref"
        assert "nonexistent_func" in result.issues[0].message

    def test_bare_seealso_does_not_lint_following_content(self):
        pkg = _make_pkg(
            {
                "func_a": _make_griffe_obj(docstring="Docs.\n\n%seealso\nnonexistent prose"),
            }
        )
        result = LintResult()
        _check_cross_references(
            pkg,
            "mypkg",
            ["func_a"],
            _documented("func_a"),
            _index(_documented("func_a")),
            (),
            result,
        )

        assert len(result.issues) == 0

    def test_seealso_to_class_method(self):
        method = _make_griffe_obj(kind="function", docstring="Method.")
        cls = _make_griffe_obj(
            kind="class",
            docstring="Class.\n\n%seealso MyClass.do_stuff",
            members={"do_stuff": method},
        )
        pkg = _make_pkg({"MyClass": cls})
        result = LintResult()
        _check_cross_references(
            pkg,
            "mypkg",
            ["MyClass"],
            _documented("MyClass", "MyClass.do_stuff"),
            _index(_documented("MyClass", "MyClass.do_stuff")),
            (),
            result,
        )

        assert len(result.issues) == 0

    def test_no_docstring_skipped(self):
        pkg = _make_pkg(
            {
                "func_a": _make_griffe_obj(docstring=None),
            }
        )
        result = LintResult()
        _check_cross_references(
            pkg,
            "mypkg",
            ["func_a"],
            _documented("func_a"),
            _index(_documented("func_a")),
            (),
            result,
        )

        assert len(result.issues) == 0

    def test_seealso_to_a_submodule_qualified_class(self):
        """
        A reference the build resolves is not reported

        `store.Cache` is documented and claims that spelling, but it is not a
        top-level export, so a check deriving its own names from the package
        called it broken.
        """
        pkg = _make_pkg(
            {
                "func_a": _make_griffe_obj(docstring="Docs.\n\n%seealso store.Cache"),
            }
        )
        documented = [
            _make_documented_item("mypkg.func_a", ("func_a",), "Docs."),
            _make_documented_item("mypkg.store.Cache", ("store.Cache", "Cache"), "A cache."),
        ]
        result = LintResult()
        _check_cross_references(
            pkg, "mypkg", ["func_a"], documented, _index(documented), (), result
        )

        assert len(result.issues) == 0

    def test_seealso_to_an_undocumented_name_is_reported(self):
        """A reference naming nothing the build indexes still fails the check."""
        pkg = _make_pkg(
            {
                "func_a": _make_griffe_obj(docstring="Docs.\n\n%seealso store.Ghost"),
            }
        )
        documented = [
            _make_documented_item("mypkg.func_a", ("func_a",), "Docs."),
            _make_documented_item("mypkg.store.Cache", ("store.Cache", "Cache"), "A cache."),
        ]
        result = LintResult()
        _check_cross_references(
            pkg, "mypkg", ["func_a"], documented, _index(documented), (), result
        )

        assert len(result.issues) == 1
        assert result.issues[0].check == "broken-xref"
        assert "store.Ghost" in result.issues[0].message

    def test_no_documented_objects_reports_nothing(self):
        """An unresolvable reference means the check cannot see the API, so it stays silent."""
        pkg = _make_pkg(
            {
                "func_a": _make_griffe_obj(docstring="Docs.\n\n%seealso anything"),
            }
        )
        result = LintResult()
        _check_cross_references(pkg, "mypkg", ["func_a"], [], _index([]), (), result)

        assert len(result.issues) == 0


class TestSeealsoScannedObjects:
    """Cross-reference checks scan rendered docstrings only"""

    def test_an_undocumented_member_docstring_is_not_scanned(self):
        """Skip a hidden member docstring"""
        method = _make_griffe_obj(kind="function", docstring="Flush it.\n\n%seealso helper")
        pkg = _make_pkg(
            {
                "Cache": _make_griffe_obj(
                    kind="class", docstring="A cache.", members={"flush": method}
                )
            }
        )
        documented = [_make_documented_item("mypkg.Cache", ("Cache",), "A cache.")]
        result = LintResult()

        _check_cross_references(pkg, "mypkg", ["Cache"], documented, _index(documented), (), result)

        assert result.issues == []

    def test_a_documented_member_docstring_is_scanned(self):
        """Check a documented member docstring"""
        method = _make_griffe_obj(kind="function", docstring="Flush it.\n\n%seealso helper")
        pkg = _make_pkg(
            {
                "Cache": _make_griffe_obj(
                    kind="class", docstring="A cache.", members={"flush": method}
                )
            }
        )
        documented = [
            _make_documented_item("mypkg.Cache", ("Cache",), "A cache."),
            _make_documented_item("mypkg.Cache.flush", ("flush", "Cache.flush"), "Flush it."),
        ]
        result = LintResult()

        _check_cross_references(pkg, "mypkg", ["Cache"], documented, _index(documented), (), result)

        assert len(result.issues) == 1
        assert result.issues[0].check == "broken-xref"
        assert result.issues[0].symbol == "Cache.flush"

    def test_a_sibling_resolves_in_the_members_scope(self):
        """Accept an ambiguous name that a method of the same class claims"""
        write = _make_griffe_obj(kind="function", docstring="Write it.\n\n%seealso flush")
        pkg = _make_pkg(
            {
                "Frame": _make_griffe_obj(
                    kind="class",
                    docstring="A frame.",
                    members={"write": write, "flush": _make_griffe_obj(docstring="Flush.")},
                ),
                "Cache": _make_griffe_obj(
                    kind="class",
                    docstring="A cache.\n\n%seealso flush",
                    members={"flush": _make_griffe_obj(docstring="Flush.")},
                ),
                "run": _make_griffe_obj(docstring="Run it.\n\n%seealso flush"),
            }
        )
        documented = [
            _make_documented_item("mypkg.Frame", ("Frame",), "A frame."),
            _make_documented_item("mypkg.Frame.write", ("write", "Frame.write"), "Write it."),
            _make_documented_item("mypkg.Frame.flush", ("flush", "Frame.flush"), "Flush."),
            _make_documented_item("mypkg.Cache", ("Cache",), "A cache."),
            _make_documented_item("mypkg.Cache.flush", ("flush", "Cache.flush"), "Flush."),
            _make_documented_item("mypkg.run", ("run",), "Run it."),
        ]
        result = LintResult()

        _check_cross_references(
            pkg, "mypkg", ["Frame", "Cache", "run"], documented, _index(documented), (), result
        )

        # The class's own member and the method's sibling resolve; a function has neither
        assert [(i.check, i.symbol) for i in result.issues] == [("ambiguous-xref", "run")]

    def test_an_undocumented_export_docstring_is_not_scanned(self):
        """Skip an export omitted from the reference"""
        pkg = _make_pkg(
            {
                "Cache": _make_griffe_obj(kind="class", docstring="A cache."),
                "Hidden": _make_griffe_obj(kind="class", docstring="Hidden.\n\n%seealso helper"),
            }
        )
        documented = [_make_documented_item("mypkg.Cache", ("Cache",), "A cache.")]
        result = LintResult()

        _check_cross_references(
            pkg, "mypkg", ["Cache", "Hidden"], documented, _index(documented), (), result
        )

        assert result.issues == []


class TestSeealsoAgainstArbitration:
    """Cross-reference checks apply the build's resolution rules"""

    def test_a_seealso_to_an_ambiguous_short_name_is_reported(self):
        """Two objects claiming `flush` means `%seealso flush` links nowhere outside them."""
        documented = [
            _make_documented_item("mypkg.helper", ("helper",), "Help."),
            _make_documented_item("mypkg.StoreCache", ("StoreCache",), "A store."),
            _make_documented_item(
                "mypkg.StoreCache.flush", ("flush", "StoreCache.flush"), "Flush writes."
            ),
            _make_documented_item("mypkg.NetCache", ("NetCache",), "A connection."),
            _make_documented_item(
                "mypkg.NetCache.flush", ("flush", "NetCache.flush"), "Flush the socket."
            ),
        ]
        pkg = _make_pkg({"helper": _make_griffe_obj(docstring="Help.\n\n%seealso flush")})
        result = LintResult()

        _check_cross_references(
            pkg, "mypkg", ["helper"], documented, _index(documented), (), result
        )

        assert len(result.issues) == 1
        assert result.issues[0].check == "ambiguous-xref"
        assert "mypkg.NetCache.flush" in result.issues[0].message
        assert "mypkg.StoreCache.flush" in result.issues[0].message

    def test_a_seealso_to_a_name_reexported_from_a_submodule_passes(self):
        """The package's `findinds` outranks the method's claim, as in the build."""
        reexport = _make_documented_item("mypkg.findinds", (), "Find indices.")
        reexport.package_reexport = True
        documented = [
            _make_documented_item("mypkg.maths.findinds", ("findinds",), "Find indices."),
            reexport,
            _make_documented_item("mypkg.Frame", ("Frame",), "A frame."),
            _make_documented_item(
                "mypkg.Frame.findinds", ("findinds", "Frame.findinds"), "Find in a frame."
            ),
        ]
        pkg = _make_pkg(
            {"Frame": _make_griffe_obj(kind="class", docstring="A frame.\n\n%seealso findinds")}
        )
        result = LintResult()

        _check_cross_references(pkg, "mypkg", ["Frame"], documented, _index(documented), (), result)

        assert result.issues == []

    def test_a_seealso_to_an_unambiguous_short_name_passes(self):
        documented = _documented("Thing", "run")
        pkg = _make_pkg(
            {"Thing": _make_griffe_obj(kind="class", docstring="A thing.\n\n%seealso run")}
        )
        result = LintResult()

        _check_cross_references(pkg, "mypkg", ["Thing"], documented, _index(documented), (), result)

        assert result.issues == []

    def test_a_seealso_to_nothing_documented_is_still_broken(self):
        """An unknown name keeps its own diagnosis rather than becoming ambiguous."""
        documented = _documented("Thing")
        pkg = _make_pkg(
            {"Thing": _make_griffe_obj(kind="class", docstring="A thing.\n\n%seealso nope")}
        )
        result = LintResult()

        _check_cross_references(pkg, "mypkg", ["Thing"], documented, _index(documented), (), result)

        assert len(result.issues) == 1
        assert result.issues[0].check == "broken-xref"


_NUMPY = (
    Source(name="numpy", url="https://numpy.org/doc/stable", aliases=("np",)),
    Inventory(
        "numpy",
        "2.1",
        (InventoryEntry("numpy.ndarray", "py", "class", 1, "reference/ndarray.html", "-"),),
    ),
)
"""A linked NumPy source in the form returned by `load_sources`"""


class TestSeealsoAgainstLinkedSources:
    """Validate linked-source `%seealso` references as the build does"""

    def test_a_seealso_into_a_linked_source_resolves(self):
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring="Docs.\n\n%seealso numpy.ndarray")})
        documented = _documented("func_a")
        result = LintResult()

        _check_cross_references(
            pkg, "mypkg", ["func_a"], documented, _index(documented, [_NUMPY]), (), result
        )

        assert result.issues == []

    def test_a_seealso_through_a_source_alias_resolves(self):
        """Resolve `%seealso` through a source alias as the filter does"""
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring="Docs.\n\n%seealso np.ndarray")})
        documented = _documented("func_a")
        result = LintResult()

        _check_cross_references(
            pkg, "mypkg", ["func_a"], documented, _index(documented, [_NUMPY]), (), result
        )

        assert result.issues == []

    def test_a_seealso_naming_nothing_in_a_linked_source_is_broken(self):
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring="Docs.\n\n%seealso numpy.ghost")})
        documented = _documented("func_a")
        result = LintResult()

        _check_cross_references(
            pkg, "mypkg", ["func_a"], documented, _index(documented, [_NUMPY]), (), result
        )

        assert len(result.issues) == 1
        assert result.issues[0].check == "broken-xref"
        assert "%seealso" in result.issues[0].message
        assert "%%" not in result.issues[0].message

    def test_an_unread_source_reports_itself_instead_of_the_references(self):
        """Report an unread source rather than guess at an unresolved reference"""
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring="Docs.\n\n%seealso numpy.ndarray")})
        documented = _documented("func_a")
        result = LintResult()

        _check_cross_references(
            pkg, "mypkg", ["func_a"], documented, _index(documented), ("numpy",), result
        )

        assert len(result.issues) == 1
        assert result.issues[0].check == "unread-source"
        assert result.issues[0].severity == "info"
        assert "numpy" in result.issues[0].message

    def test_an_unread_source_does_not_silence_local_ambiguity(self):
        """Report local ambiguity despite an unread source"""
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring="Docs.\n\n%seealso Cache")})
        documented = [
            _make_documented_item("mypkg.func_a", ("func_a",), "Docs."),
            _make_documented_item("mypkg.a.Cache", ("Cache",), "Documented."),
            _make_documented_item("mypkg.b.Cache", ("Cache",), "Documented."),
        ]
        result = LintResult()

        _check_cross_references(
            pkg, "mypkg", ["func_a"], documented, _index(documented), ("numpy",), result
        )

        checks = {issue.check for issue in result.issues}
        assert checks == {"ambiguous-xref", "unread-source"}


class TestCheckDocstringStyle:
    def test_unresolved_aliases_are_skipped(self, unresolved_alias_package: gf.Module):
        result = LintResult()
        _check_docstring_style(
            unresolved_alias_package, "mypkg", _UNRESOLVED_ALIAS_EXPORTS, "numpy", result
        )

        assert [(i.check, i.symbol) for i in result.issues] == [("style-mismatch", "Klass.method")]

    def test_matching_style(self):
        doc = "Short.\n\nParameters\n----------\nx : int\n"
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring=doc)})
        result = LintResult()
        _check_docstring_style(pkg, "mypkg", ["func_a"], "numpy", result)

        assert len(result.issues) == 0

    def test_mismatching_style(self):
        doc = "Short.\n\nArgs:\n    x: The value.\n"
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring=doc)})
        result = LintResult()
        _check_docstring_style(pkg, "mypkg", ["func_a"], "numpy", result)

        assert len(result.issues) == 1
        assert result.issues[0].check == "style-mismatch"
        assert result.issues[0].severity == "warning"

    def test_no_sections_no_issue(self):
        doc = "Just a short description."
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring=doc)})
        result = LintResult()
        _check_docstring_style(pkg, "mypkg", ["func_a"], "numpy", result)

        assert len(result.issues) == 0

    def test_class_methods_checked(self):
        method_doc = "method.\n\nArgs:\n    x: value.\n"
        method = _make_griffe_obj(kind="function", docstring=method_doc)
        cls = _make_griffe_obj(
            kind="class",
            docstring="class.\n\nParameters\n----------\n",
            members={"do_stuff": method},
        )
        pkg = _make_pkg({"MyClass": cls})
        result = LintResult()
        _check_docstring_style(pkg, "mypkg", ["MyClass"], "numpy", result)

        # Method has google style but config says numpy -> warning
        assert len(result.issues) == 1
        assert result.issues[0].symbol == "MyClass.do_stuff"


class TestCheckDirectiveConsistency:
    def test_unresolved_aliases_are_skipped(self, unresolved_alias_package: gf.Module):
        result = LintResult()
        _check_directive_consistency(
            unresolved_alias_package, "mypkg", _UNRESOLVED_ALIAS_EXPORTS, result
        )

        assert [(i.check, i.symbol) for i in result.issues] == [
            ("unknown-directive", "Klass.method")
        ]

    @pytest.mark.parametrize("directive", sorted(DIRECTIVES))
    def test_registered_directive_is_known(self, directive: str):
        doc = f"Short.\n\n%{directive}"
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring=doc)})
        result = LintResult()
        _check_directive_consistency(pkg, "mypkg", ["func_a"], result)

        assert result.issues == []

    def test_unknown_directive(self):
        doc = "Short.\n\n%internal\n"
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring=doc)})
        result = LintResult()
        _check_directive_consistency(pkg, "mypkg", ["func_a"], result)

        assert len(result.issues) == 1
        assert result.issues[0].check == "unknown-directive"
        assert "%internal" in result.issues[0].message

    @pytest.mark.parametrize("directive", ["WARNING", "SeeAlso", "NODOC"])
    def test_mixed_case_directive_is_unknown(self, directive: str):
        doc = f"Short.\n\n%{directive}"
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring=doc)})
        result = LintResult()

        _check_directive_consistency(pkg, "mypkg", ["func_a"], result)

        assert len(result.issues) == 1
        assert result.issues[0].check == "unknown-directive"
        assert f"%{directive}" in result.issues[0].message

    def test_no_docstring_skipped(self):
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring=None)})
        result = LintResult()
        _check_directive_consistency(pkg, "mypkg", ["func_a"], result)

        assert len(result.issues) == 0


class TestCheckConfigKeys:
    def _issues(self, user_config: dict) -> list[LintIssue]:
        result = LintResult()
        check_config_keys(user_config, result)
        return result.issues

    @pytest.mark.parametrize(
        "value,replacement",
        [
            (True, "`members_on_same_page`"),
            (False, "`members_on_same_page`"),
            (0, "`max_members_on_same_page`"),
            (7, "`max_members_on_same_page`"),
            (None, "`members_on_same_page` or `max_members_on_same_page`"),
        ],
    )
    @pytest.mark.parametrize(
        "new_settings",
        [
            {},
            {"members_on_same_page": True},
            {"max_members_on_same_page": 2},
            {"members_on_same_page": False, "max_members_on_same_page": 0},
        ],
    )
    def test_inline_methods_is_reported_even_when_overridden(
        self, value: object, replacement: str, new_settings: dict[str, object]
    ) -> None:
        """
        Report the legacy key whenever it appears in the authored global configuration
        """
        [issue] = self._issues({"inline_methods": value, **new_settings})
        assert (issue.check, issue.severity, issue.symbol) == (
            "config-key",
            "warning",
            "inline_methods",
        )
        assert issue.message == f"Replace `inline_methods` with {replacement}."

    def test_member_placement_keys_are_not_reported(self) -> None:
        """
        Accept the current placement keys without a legacy-key diagnostic
        """
        assert self._issues({"members_on_same_page": True, "max_members_on_same_page": 2}) == []

    def test_site_is_reported_as_deprecated(self):
        [issue] = self._issues({"site": {"toc-depth": 3}})
        assert (issue.check, issue.severity, issue.symbol) == ("config-key", "warning", "site")
        assert issue.message == "`site` is deprecated; move it under `quarto.format.html`."

    def test_empty_site_is_not_reported(self):
        assert self._issues({"site": {}}) == []

    def test_site_language_names_quarto_lang(self):
        issues = self._issues({"site": {"language": "fr"}})
        assert [(i.check, i.severity, i.symbol) for i in issues] == [
            ("config-key", "warning", "site"),
            ("config-key", "warning", "site.language"),
        ]
        assert "quarto.format.html.lang" in issues[1].message

    def test_site_top_level_keys_are_reported(self):
        issues = self._issues({"site": {"show_dates": True, "theme": "flatly"}})
        assert [(i.symbol, i.message) for i in issues] == [
            ("site", "`site` is deprecated; move it under `quarto.format.html`."),
            ("site.show_dates", "Move `site.show_dates` to the top-level `show_dates`."),
        ]

    def test_github_style_is_reported(self):
        [issue] = self._issues({"github_style": "icon"})
        assert (issue.check, issue.severity, issue.symbol) == (
            "config-key",
            "warning",
            "github_style",
        )
        assert issue.message == "Rename `github_style` to `repo_style`."

    def test_top_level_language_is_reported_as_deprecated(self):
        [issue] = self._issues({"language": "fr"})
        assert (issue.check, issue.severity, issue.symbol) == ("config-key", "warning", "language")
        assert issue.message == "`language` is deprecated; move it to `quarto.format.html.lang`."

    def test_top_level_language_mapping_is_not_reported(self):
        # A mapping is Quarto's `language` (string overrides), not a language tag.
        assert self._issues({"language": {"fr": {"toc-title-document": "Sommaire"}}}) == []

    def test_quarto_lang_is_not_reported(self):
        assert self._issues({"quarto": {"format": {"html": {"lang": "fr"}}}}) == []


class TestRunLint:
    def test_unknown_check_name(self, tmp_path):
        result = run_lint(tmp_path, checks={"bogus-check"})

        assert result.status == "fail"
        assert "Unknown check" in result.issues[0].message

    @patch("great_docs._checks.lint.Exports")
    def test_constructor_exception_propagates_when_not_quiet(self, mock_exports_cls, tmp_path):
        """Verify that project read errors propagate when quiet mode is disabled"""
        mock_exports_cls.make.side_effect = RuntimeError("constructor boom")
        with pytest.raises(RuntimeError, match="constructor boom"):
            run_lint(tmp_path)

    @patch("great_docs._checks.lint.Exports")
    def test_no_package_detected(self, mock_exports_cls, tmp_path):
        mock_exports = _mock_exports()
        write_pyproject(tmp_path, None)
        mock_exports_cls.make.side_effect = _made_from(mock_exports)

        result = run_lint(tmp_path)

        assert result.status == "fail"
        assert "Could not detect package name" in result.issues[0].message

    @patch("great_docs._checks.lint.Exports")
    def test_successful_lint_run(self, mock_exports_cls, tmp_path):
        mock_exports = _mock_exports()
        write_pyproject(tmp_path, "mypkg")
        mock_exports.names.return_value = ["func_a", "func_b"]
        mock_exports.config.__getitem__.return_value = "numpy"
        mock_exports_cls.make.side_effect = _made_from(mock_exports)

        func_a = _make_griffe_obj(docstring="Documented.\n\nParameters\n----------\nx : int\n")
        func_b = _make_griffe_obj(docstring=None)
        members = {"func_a": func_a, "func_b": func_b}

        mock_pkg = MagicMock()
        mock_pkg.members = members
        mock_exports.package.return_value = mock_pkg

        result = run_lint(tmp_path)

        assert result.package_name == "mypkg"
        assert result.exports_count == 2

        # func_b has no docstring -> error
        assert any(i.check == "missing-docstring" and i.symbol == "func_b" for i in result.issues)

    @patch("great_docs._reference.documented.objects")
    @patch("great_docs._checks.lint.Exports")
    def test_ambiguity_check_respects_the_renderer_member_selection(
        self, mock_exports_cls, mock_documented_objects, tmp_path
    ):
        """Verify that configured member selection does not make `flush` ambiguous"""
        mock_exports = _mock_exports()
        write_pyproject(tmp_path, "mypkg")
        mock_exports.names.return_value = ["StoreCache", "NetCache"]
        mock_exports.config.__getitem__.return_value = "numpy"
        # The renderer documents NetCache itself but, per its `members: false`
        # config, none of its members — only StoreCache.flush gets a page.
        mock_documented_objects.return_value = [
            _make_documented_item(
                "mypkg.StoreCache", ("StoreCache",), "A store.\n\nSee [](`flush`)."
            ),
            _make_documented_item(
                "mypkg.StoreCache.flush", ("flush", "StoreCache.flush"), "Flush buffered writes."
            ),
            _make_documented_item("mypkg.NetCache", ("NetCache",), "A connection."),
        ]
        mock_exports_cls.make.side_effect = _made_from(mock_exports)

        store_flush = _make_griffe_obj(kind="function", docstring="Flush buffered writes.")
        net_flush = _make_griffe_obj(kind="function", docstring="Flush the socket.")
        store_cls = _make_griffe_obj(
            kind="class", docstring="A store.\n\nSee [](`flush`).", members={"flush": store_flush}
        )
        net_cls = _make_griffe_obj(
            kind="class", docstring="A connection.", members={"flush": net_flush}
        )
        mock_pkg = MagicMock()
        mock_pkg.members = {"StoreCache": store_cls, "NetCache": net_cls}
        mock_exports.package.return_value = mock_pkg

        result = run_lint(tmp_path)

        assert not any(i.check == "ambiguous-xref" for i in result.issues)

    @patch("great_docs._checks.lint.load_sources")
    @patch("great_docs._checks.lint.Exports")
    def test_an_unresolvable_reference_reads_no_sources(
        self, mock_exports_cls, mock_load_sources, tmp_path
    ):
        """
        Verify that an unresolved reference triggers no source loading

        Source loading is the only operation that could access the network during linting.
        A reference that resolves no objects must therefore load no sources.
        """
        mock_exports = _mock_exports()
        write_pyproject(tmp_path, "mypkg")
        mock_exports.names.return_value = ["func_a"]
        mock_exports.config.__getitem__.return_value = "numpy"
        mock_exports_cls.make.side_effect = _made_from(mock_exports)

        func_a = _make_griffe_obj(docstring="Docs.\n\n%seealso nope")
        mock_pkg = MagicMock()
        mock_pkg.members = {"func_a": func_a}
        mock_exports.package.return_value = mock_pkg

        run_lint(tmp_path)

        mock_load_sources.assert_not_called()

    @patch("great_docs._checks.lint.Exports")
    def test_resolves_module_name_when_project_name_differs(self, mock_exports_cls, tmp_path):
        """Verify that lint loads the importable module when its name differs from the project"""
        mock_exports = _mock_exports()
        write_pyproject(tmp_path, "my-dist")
        mock_exports.config = mock_config(seo_enabled=False, sections=[], module="actual_module")
        mock_exports.names.return_value = ["func_a"]
        mock_exports.config.__getitem__.return_value = "numpy"
        mock_exports_cls.make.side_effect = _made_from(mock_exports)

        func_a = _make_griffe_obj(docstring="Documented.\n\nParameters\n----------\nx : int\n")
        mock_pkg = MagicMock()
        mock_pkg.members = {"func_a": func_a}
        mock_exports.package.return_value = mock_pkg

        result = run_lint(tmp_path)

        mock_exports.package.assert_called_once_with("actual_module")
        assert result.package_name == "actual_module"

    @patch("great_docs._checks.lint.Exports")
    def test_selective_checks(self, mock_exports_cls, tmp_path):
        mock_exports = _mock_exports()
        write_pyproject(tmp_path, "mypkg")
        mock_exports.names.return_value = ["func_a"]
        mock_exports.config.__getitem__.return_value = "numpy"
        mock_exports_cls.make.side_effect = _made_from(mock_exports)

        # func_a has Google-style docstring (triggers style-mismatch) and no xref issues
        func_a = _make_griffe_obj(docstring="Docs.\n\nArgs:\n    x: val.\n")
        members = {"func_a": func_a}

        mock_pkg = MagicMock()
        mock_pkg.members = members
        mock_exports.package.return_value = mock_pkg

        # A documented function passes the presence check even when its style differs.
        result = run_lint(tmp_path, checks={"docstrings"})

        assert all(i.check != "style-mismatch" for i in result.issues)

        # The style check detects the mismatch independently of docstring presence.
        result = run_lint(tmp_path, checks={"style"})

        assert any(i.check == "style-mismatch" for i in result.issues)

    @patch("great_docs._checks.lint.Exports")
    def test_config_check_runs_alone(self, mock_exports_cls, tmp_path):
        mock_exports = _mock_exports()
        write_pyproject(tmp_path, "mypkg")
        mock_exports.names.return_value = ["func_a"]
        mock_exports.config.__getitem__.return_value = "numpy"
        mock_exports.config.user_settings = {"language": "fr"}
        mock_exports_cls.make.side_effect = _made_from(mock_exports)

        # func_a has no docstring, so the docstrings check would report it.
        mock_pkg = MagicMock()
        mock_pkg.members = {"func_a": _make_griffe_obj(docstring=None)}
        mock_exports.package.return_value = mock_pkg

        result = run_lint(tmp_path, checks={"config"})

        assert [i.check for i in result.issues] == ["config-key"]

    def test_config_check_needs_no_python_package(self, tmp_path):
        (tmp_path / "go.mod").write_text("module example.com/foo\n\ngo 1.22\n")
        (tmp_path / "great-docs.yml").write_text("quarto:\n  format:\n    html:\n      lang: fr\n")

        result = run_lint(tmp_path, checks={"config"})

        assert result.issues == []

    @patch("great_docs._checks.lint.Exports")
    def test_no_exports(self, mock_exports_cls, tmp_path):
        mock_exports = _mock_exports()
        write_pyproject(tmp_path, "mypkg")
        mock_exports.names.return_value = None
        mock_exports.config.__getitem__.return_value = "numpy"
        mock_exports_cls.make.side_effect = _made_from(mock_exports)

        mock_pkg = MagicMock()
        mock_pkg.members = {}
        mock_exports.package.return_value = mock_pkg

        result = run_lint(tmp_path)

        assert result.status == "pass"
        assert result.exports_count == 0

    @patch("great_docs._checks.lint.Exports")
    def test_griffe_load_failure(self, mock_exports_cls, tmp_path):
        mock_exports = _mock_exports()
        write_pyproject(tmp_path, "mypkg")
        mock_exports_cls.make.side_effect = _made_from(mock_exports)

        mock_exports.package.side_effect = ImportError("Module not found")

        result = run_lint(tmp_path)

        assert result.status == "fail"
        assert any("Could not load package" in i.message for i in result.issues)


class TestJsonOutput:
    def test_json_is_valid(self):
        r = LintResult(
            package_name="mypkg",
            exports_count=3,
            issues=[
                LintIssue("missing-docstring", "error", "func_a", "No docstring."),
                LintIssue("style-mismatch", "warning", "func_b", "Wrong style."),
                LintIssue("broken-xref", "error", "func_c", "Unknown ref."),
            ],
        )
        output = json.dumps(r.to_dict(), indent=2)
        parsed = json.loads(output)

        assert parsed["status"] == "fail"
        assert parsed["summary"]["errors"] == 2
        assert parsed["summary"]["warnings"] == 1
        assert len(parsed["issues"]) == 3


class TestRunLintQuiet:
    """Tests that exercise the quiet=True branches for stdout suppression."""

    @patch("great_docs._checks.lint.Exports")
    def test_quiet_suppresses_output(self, mock_exports_cls, tmp_path, capsys):
        mock_exports = _mock_exports()
        write_pyproject(tmp_path, "mypkg")
        mock_exports.names.return_value = ["func_a"]
        mock_exports.config.__getitem__.return_value = "numpy"
        mock_exports_cls.make.side_effect = _made_from(mock_exports)

        func_a = _make_griffe_obj(docstring="Documented.")
        mock_pkg = MagicMock()
        mock_pkg.members = {"func_a": func_a}
        mock_exports.package.return_value = mock_pkg

        result = run_lint(tmp_path, quiet=True)

        assert result.status == "pass"

    @patch("great_docs._checks.lint.Exports")
    def test_quiet_no_package_restores_stdout(self, mock_exports_cls, tmp_path):
        mock_exports = _mock_exports()
        write_pyproject(tmp_path, None)
        mock_exports_cls.make.side_effect = _made_from(mock_exports)

        import sys

        original_stdout = sys.stdout
        result = run_lint(tmp_path, quiet=True)

        # stdout must be restored after early return
        assert sys.stdout is original_stdout
        assert result.status == "fail"

    @patch("great_docs._checks.lint.Exports")
    def test_quiet_griffe_load_failure_restores_stdout(self, mock_exports_cls, tmp_path):
        mock_exports = _mock_exports()
        write_pyproject(tmp_path, "mypkg")
        mock_exports_cls.make.side_effect = _made_from(mock_exports)

        mock_exports.package.side_effect = RuntimeError("Cannot load")

        import sys

        original_stdout = sys.stdout
        result = run_lint(tmp_path, quiet=True)

        assert sys.stdout is original_stdout
        assert result.status == "fail"

    @patch("great_docs._checks.lint.Exports")
    def test_quiet_constructor_exception_restores_stdout(self, mock_exports_cls, tmp_path):
        """Verify that quiet mode restores standard output before propagating project read errors"""
        mock_exports_cls.make.side_effect = RuntimeError("constructor boom")

        import sys

        original_stdout = sys.stdout
        with pytest.raises(RuntimeError, match="constructor boom"):
            run_lint(tmp_path, quiet=True)

        assert sys.stdout is original_stdout


class TestHelperEdgeCases:
    def test_iter_public_members_yields_dunders(self):
        """Test that public dunders (not __init__) are yielded."""
        from great_docs._checks.lint import _iter_public_members

        method_repr = MagicMock()
        method_init = MagicMock()
        method_public = MagicMock()
        members_dict = {
            "__repr__": method_repr,
            "__init__": method_init,
            "public_method": method_public,
        }
        obj = MagicMock()
        obj.members.items.return_value = members_dict.items()

        result = list(_iter_public_members(obj))
        names = [name for name, _ in result]

        assert "__repr__" in names
        assert "__init__" not in names
        assert "public_method" in names


class TestCheckMissingDocstringsEdgeCases:
    def test_class_member_non_function_skipped(self):
        """Attributes (non-function members) should not generate missing-docstring warnings."""
        attr = _make_griffe_obj(kind="attribute", docstring=None)
        cls = _make_griffe_obj(
            kind="class",
            docstring="Documented class.",
            members={"my_attr": attr},
        )
        pkg = _make_pkg({"MyClass": cls})
        result = LintResult()
        _check_missing_docstrings(pkg, "mypkg", ["MyClass"], result)

        assert len(result.issues) == 0

    def test_class_method_with_docstring_loop_continues(self):
        """Class method WITH a docstring: no issue added, loop continues."""
        method = _make_griffe_obj(kind="function", docstring="Fully documented.")
        cls = _make_griffe_obj(
            kind="class",
            docstring="Class.",
            members={"do_stuff": method},
        )
        pkg = _make_pkg({"MyClass": cls})
        result = LintResult()
        _check_missing_docstrings(pkg, "mypkg", ["MyClass"], result)

        assert len(result.issues) == 0


class TestCheckCrossReferencesEdgeCases:
    def test_export_not_in_pkg_members(self):
        """Exports not found in pkg.members should be skipped."""
        pkg = _make_pkg({})
        result = LintResult()
        _check_cross_references(
            pkg,
            "mypkg",
            ["missing_export"],
            _documented("other"),
            _index(_documented("other")),
            (),
            result,
        )

        assert len(result.issues) == 0

    def test_class_member_broken_xref(self):
        """Broken xref in a class method docstring."""
        method = _make_griffe_obj(
            kind="function",
            docstring="Method.\n\n%seealso nonexistent_thing",
        )
        cls = _make_griffe_obj(
            kind="class",
            docstring="Class.",
            members={"my_method": method},
        )
        pkg = _make_pkg({"MyClass": cls})
        result = LintResult()
        _check_cross_references(
            pkg,
            "mypkg",
            ["MyClass"],
            _documented("MyClass", "MyClass.my_method"),
            _index(_documented("MyClass", "MyClass.my_method")),
            (),
            result,
        )

        assert len(result.issues) == 1
        assert result.issues[0].symbol == "MyClass.my_method"
        assert result.issues[0].check == "broken-xref"

    def test_class_member_valid_xref(self):
        """Valid xref in a class method docstring (refers to another export)."""
        method = _make_griffe_obj(
            kind="function",
            docstring="Method.\n\n%seealso helper_func",
        )
        cls = _make_griffe_obj(
            kind="class",
            docstring="Class.",
            members={"my_method": method},
        )
        helper = _make_griffe_obj(docstring="Helper.")
        pkg = _make_pkg({"MyClass": cls, "helper_func": helper})
        result = LintResult()
        _check_cross_references(
            pkg,
            "mypkg",
            ["MyClass", "helper_func"],
            _documented("MyClass", "MyClass.my_method", "helper_func"),
            _index(_documented("MyClass", "MyClass.my_method", "helper_func")),
            (),
            result,
        )

        assert len(result.issues) == 0

    def test_class_method_broken_xref_no_class_xref(self):
        """Class has no xrefs but its method has a broken one."""
        method = _make_griffe_obj(
            kind="function",
            docstring="Method.\n\n%seealso ghost_func",
        )
        cls = _make_griffe_obj(
            kind="class",
            docstring="Class with no seealso.",
            members={"my_method": method},
        )
        pkg = _make_pkg({"MyClass": cls})
        result = LintResult()
        _check_cross_references(
            pkg,
            "mypkg",
            ["MyClass"],
            _documented("MyClass", "MyClass.my_method"),
            _index(_documented("MyClass", "MyClass.my_method")),
            (),
            result,
        )

        assert len(result.issues) == 1
        assert result.issues[0].check == "broken-xref"
        assert result.issues[0].symbol == "MyClass.my_method"
        assert "ghost_func" in result.issues[0].message


class TestMixedStyleDocstrings:
    """
    A docstring mixing two styles reports whichever structure the build loses

    The previous header-matching check reported one winning style per docstring
    and so stayed silent whenever the configured style was among those matched.
    """

    def test_a_stray_field_of_a_kind_already_present_goes_unreported(self):
        """
        Two styles contributing the same section kind cancel out

        The check compares which kinds each parser reads, not what each one puts
        in them, so a `:param:` beside a numpy `Parameters` section is invisible:
        both parsers report `parameters`. Naming the lost parameter would mean
        comparing section contents per kind, which buys little for how rarely a
        docstring mixes styles within one kind.
        """
        doc = """\
Short description.

Parameters
----------
x : int

:param y: Another param.
"""
        assert _lost_sections(doc, "numpy") == {}

    def test_sphinx_field_with_a_google_section(self):
        doc = """\
Short description.

:param x: A param.

Args:
    y: Another param.
"""
        assert _lost_sections(doc, "numpy") == {
            "google": {"parameters"},
            "sphinx": {"parameters"},
        }


class TestCheckDocstringStyleEdgeCases:
    def test_export_not_in_pkg(self):
        """Exports not in pkg.members should be skipped."""
        pkg = _make_pkg({})
        result = LintResult()
        _check_docstring_style(pkg, "mypkg", ["missing"], "numpy", result)

        assert len(result.issues) == 0

    def test_no_docstring_skipped(self):
        """Export with None docstring is skipped without error."""
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring=None)})
        result = LintResult()
        _check_docstring_style(pkg, "mypkg", ["func_a"], "numpy", result)

        assert len(result.issues) == 0

    def test_class_method_no_docstring_not_checked(self):
        """Class method without a docstring: loop continues without calling _check_one."""
        method = _make_griffe_obj(kind="function", docstring=None)
        cls = _make_griffe_obj(kind="class", docstring="Short.", members={"do_stuff": method})
        pkg = _make_pkg({"MyClass": cls})
        result = LintResult()
        _check_docstring_style(pkg, "mypkg", ["MyClass"], "numpy", result)

        assert len(result.issues) == 0


class TestCheckDirectiveConsistencyEdgeCases:
    def test_export_not_in_pkg(self):
        """Exports not in pkg.members should be skipped."""
        pkg = _make_pkg({})
        result = LintResult()
        _check_directive_consistency(pkg, "mypkg", ["missing"], result)

        assert len(result.issues) == 0

    def test_class_method_unknown_directive(self):
        """Unknown directive in a class method docstring."""
        method = _make_griffe_obj(
            kind="function",
            docstring="Method.\n\n%versionremoved 2.0\n",
        )
        cls = _make_griffe_obj(
            kind="class",
            docstring="Class.",
            members={"my_method": method},
        )
        pkg = _make_pkg({"MyClass": cls})
        result = LintResult()
        _check_directive_consistency(pkg, "mypkg", ["MyClass"], result)

        assert len(result.issues) == 1
        assert result.issues[0].symbol == "MyClass.my_method"
        assert result.issues[0].check == "unknown-directive"

    def test_class_method_valid_directive(self):
        """Valid directives in class method docstrings pass without issues."""
        method = _make_griffe_obj(
            kind="function",
            docstring="Method.\n\n%seealso helper_func\n",
        )
        cls = _make_griffe_obj(
            kind="class",
            docstring="Class.",
            members={"my_method": method},
        )
        pkg = _make_pkg({"MyClass": cls})
        result = LintResult()
        _check_directive_consistency(pkg, "mypkg", ["MyClass"], result)

        assert len(result.issues) == 0

    def test_no_docstring_on_export(self):
        """Export with no docstring should be skipped."""
        pkg = _make_pkg({"func_a": _make_griffe_obj(docstring=None)})
        result = LintResult()
        _check_directive_consistency(pkg, "mypkg", ["func_a"], result)

        assert len(result.issues) == 0

    def test_class_method_no_docstring_loop_continues(self):
        """Class method without docstring: member_doc is falsy, loop continues."""
        method = _make_griffe_obj(kind="function", docstring=None)
        cls = _make_griffe_obj(kind="class", docstring="Short.", members={"do_stuff": method})
        pkg = _make_pkg({"MyClass": cls})
        result = LintResult()
        _check_directive_consistency(pkg, "mypkg", ["MyClass"], result)

        assert len(result.issues) == 0


# ---------------------------------------------------------------------------
# Stale version annotation checks
# ---------------------------------------------------------------------------


class TestCheckStaleVersions:
    """Tests for _check_stale_versions lint check."""

    def _make_project(self, tmp_path, versions_yaml, qmd_files: dict[str, str]):
        """Create a minimal project with great-docs.yml and .qmd files."""
        config = f"versions:\n{versions_yaml}\n"
        (tmp_path / "great-docs.yml").write_text(config)
        for rel_path, content in qmd_files.items():
            p = tmp_path / rel_path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)

    @property
    def _versions_yaml(self):
        return (
            '  - label: "0.8 (dev)"\n'
            "    tag: dev\n"
            '    version: "0.8"\n'
            "    prerelease: true\n"
            '  - label: "0.7"\n'
            '    tag: "0.7"\n'
            "    latest: true\n"
            '  - label: "0.6"\n'
            '    tag: "0.6"\n'
            '  - label: "0.5"\n'
            '    tag: "0.5"\n'
            '  - label: "0.4"\n'
            '    tag: "0.4"\n'
            '  - label: "0.3"\n'
            '    tag: "0.3"\n'
            '  - label: "0.2"\n'
            '    tag: "0.2"\n'
            '  - label: "0.1"\n'
            '    tag: "0.1"\n'
        )

    def test_stale_badge_detected(self, tmp_path):
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {
                "user_guide/page.qmd": (
                    "---\ntitle: Test\n---\n\nSome text [version-badge new 0.3] here.\n"
                ),
            },
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        stale = [i for i in result.issues if i.check == "stale-badge"]
        assert len(stale) == 1
        assert "0.3" in stale[0].message
        assert "4 releases behind" in stale[0].message

    def test_fresh_badge_not_flagged(self, tmp_path):
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {
                "user_guide/page.qmd": (
                    "---\ntitle: Test\n---\n\nSome text [version-badge new 0.6] here.\n"
                ),
            },
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        stale = [i for i in result.issues if i.check == "stale-badge"]
        assert len(stale) == 0

    def test_stale_callout_detected(self, tmp_path):
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {
                "user_guide/page.qmd": (
                    "---\ntitle: Test\n---\n\n"
                    '::: {.version-note version="0.2"}\n'
                    "Added in 0.2.\n"
                    ":::\n"
                ),
            },
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        stale = [i for i in result.issues if i.check == "stale-callout"]
        assert len(stale) == 1
        assert "0.2" in stale[0].message
        assert stale[0].severity == "info"

    def test_fresh_callout_not_flagged(self, tmp_path):
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {
                "user_guide/page.qmd": (
                    "---\ntitle: Test\n---\n\n"
                    '::: {.version-note version="0.5"}\n'
                    "Added in 0.5.\n"
                    ":::\n"
                ),
            },
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        stale = [i for i in result.issues if i.check == "stale-callout"]
        assert len(stale) == 0

    def test_stale_upcoming_detected(self, tmp_path):
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {
                "user_guide/page.qmd": ('---\ntitle: Test\nupcoming: "0.5"\n---\n\nContent.\n'),
            },
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        stale = [i for i in result.issues if i.check == "stale-upcoming"]
        assert len(stale) == 1
        assert "0.5" in stale[0].message
        assert "already-released" in stale[0].message

    def test_valid_upcoming_not_flagged(self, tmp_path):
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {
                "user_guide/page.qmd": ('---\ntitle: Test\nupcoming: "0.8"\n---\n\nContent.\n'),
            },
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        stale = [i for i in result.issues if i.check == "stale-upcoming"]
        assert len(stale) == 0

    def test_deprecated_callout_stale(self, tmp_path):
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {
                "user_guide/page.qmd": (
                    "---\ntitle: Test\n---\n\n"
                    '::: {.version-deprecated version="0.1"}\n'
                    "Use new_func().\n"
                    ":::\n"
                ),
            },
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        stale = [i for i in result.issues if i.check == "stale-callout"]
        assert len(stale) == 1
        assert "version-deprecated" in stale[0].message

    def test_custom_thresholds(self, tmp_path):
        from great_docs._checks.lint import _check_stale_versions

        # Use a very high threshold so nothing is flagged
        config = (
            f"versions:\n{self._versions_yaml}\n"
            "lint:\n"
            "  stale_versions:\n"
            "    badge_threshold: 99\n"
            "    callout_threshold: 99\n"
        )
        (tmp_path / "great-docs.yml").write_text(config)
        qmd = tmp_path / "user_guide" / "page.qmd"
        qmd.parent.mkdir(parents=True)
        qmd.write_text(
            "---\ntitle: Test\n---\n\n"
            "[version-badge new 0.1]\n"
            '::: {.version-note version="0.1"}\nOld.\n:::\n'
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        assert len(result.issues) == 0

    def test_no_versions_config_skips(self, tmp_path):
        from great_docs._checks.lint import _check_stale_versions

        (tmp_path / "great-docs.yml").write_text("theme: default\n")
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        assert len(result.issues) == 0

    def test_skips_underscore_dirs(self, tmp_path):
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {
                "_site/page.qmd": ("---\ntitle: Test\n---\n\n[version-badge new 0.1]\n"),
            },
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        assert len(result.issues) == 0

    def test_skips_versioned_build_dirs(self, tmp_path):
        """
        Skip generated copies when checking stale version markers

        Versioned builds copy source `.qmd` pages into `great-docs/` and
        `great-docs-<tag>/`. Scanning those copies would duplicate each finding,
        while a nested user directory must remain in scope.
        """
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {
                "great-docs/user-guide/page.qmd": (
                    "---\ntitle: Test\n---\n\n[version-badge new 0.1]\n"
                ),
                "great-docs-0.6/user-guide/page.qmd": (
                    "---\ntitle: Test\n---\n\n[version-badge new 0.1]\n"
                ),
                # A nested project directory remains source; only top-level
                # build directories are excluded.
                "docs/great-docs-examples/page.qmd": (
                    "---\ntitle: Test\n---\n\n[version-badge new 0.1]\n"
                ),
            },
        )
        (tmp_path / "great-docs-0.6" / "_quarto.yml").write_text(
            QUARTO_YML_HEADER,
            encoding="utf-8",
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        stale = [i for i in result.issues if i.check == "stale-badge"]
        assert len(stale) == 1
        assert "great-docs-examples" in stale[0].symbol

    def test_checks_unmarked_root_directory_with_build_like_name(self, tmp_path):
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {
                "great-docs-notes/page.qmd": ("---\ntitle: Test\n---\n\n[version-badge new 0.1]\n"),
            },
        )

        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)

        stale = [i for i in result.issues if i.check == "stale-badge"]
        assert len(stale) == 1
        assert "great-docs-notes" in stale[0].symbol

    def test_line_numbers_correct(self, tmp_path):
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {
                "user_guide/page.qmd": (
                    "---\ntitle: Test\n---\n\nLine 5\nLine 6\n[version-badge new 0.1]\n"
                ),
            },
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        stale = [i for i in result.issues if i.check == "stale-badge"]
        assert len(stale) == 1
        assert stale[0].symbol == "user_guide/page.qmd:7"

    def test_yaml_parse_error_skips(self, tmp_path):
        """Invalid YAML in great-docs.yml returns silently."""
        from great_docs._checks.lint import _check_stale_versions

        (tmp_path / "great-docs.yml").write_text("versions: [\n  unclosed bracket")
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        assert result.issues == []

    def test_configuration_that_is_not_a_mapping_skips(self, tmp_path):
        """Report no stale versions when configuration is a YAML list"""
        from great_docs._checks.lint import _check_stale_versions

        (tmp_path / "great-docs.yml").write_text("- 0.2\n- 0.1\n")
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        assert result.issues == []

    def test_empty_versions_after_parse_skips(self, tmp_path):
        """When parse_versions_config returns empty list, returns silently."""
        from great_docs._checks.lint import _check_stale_versions

        (tmp_path / "great-docs.yml").write_text("versions:\n  - tag: v0.1\n    label: '0.1'\n")
        result = LintResult()
        with patch("great_docs._versions.model.parse_versions_config", return_value=[]):
            _check_stale_versions(Config(tmp_path), tmp_path, result)
        assert result.issues == []

    def test_no_latest_marked_falls_back_to_first_nonprerelease(self, tmp_path):
        """No version has latest=True: fallback loop sets latest_entry to first non-prerelease."""
        from great_docs._checks.lint import _check_stale_versions
        from great_docs._versions.model import VersionEntry

        # Return versions with no latest=True so the fallback loop (lines 584-587) is exercised
        versions_no_latest = [
            VersionEntry(tag="0.5", label="0.5", latest=False),
            VersionEntry(tag="0.2", label="0.2", latest=False),
            VersionEntry(tag="0.1", label="0.1", latest=False),
        ]
        (tmp_path / "great-docs.yml").write_text("versions:\n  - tag: '0.5'\n    label: '0.5'\n")
        result = LintResult()
        with patch(
            "great_docs._versions.model.parse_versions_config", return_value=versions_no_latest
        ):
            _check_stale_versions(Config(tmp_path), tmp_path, result)
        # Ran without error; latest_entry was set to 0.5 via fallback loop

    def test_only_prerelease_versions_skips(self, tmp_path):
        """When all versions are prerelease, latest_entry stays None and returns."""
        from great_docs._checks.lint import _check_stale_versions

        versions_yaml = '  - label: "dev"\n    tag: dev\n    prerelease: true\n'
        self._make_project(
            tmp_path,
            versions_yaml,
            {"page.qmd": "---\ntitle: T\n---\n\nContent.\n"},
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        assert result.issues == []

    def test_version_field_added_to_released_set(self, tmp_path):
        """Non-prerelease version with a version field: version string added to released set."""
        from great_docs._checks.lint import _check_stale_versions

        versions_yaml = (
            '  - label: "0.7"\n'
            '    tag: "0.7"\n'
            '    version: "0.7.0"\n'
            "    latest: true\n"
            '  - label: "0.1"\n'
            '    tag: "0.1"\n'
        )
        self._make_project(
            tmp_path,
            versions_yaml,
            # upcoming value matches v.version string (not tag) → stale-upcoming fires
            {"page.qmd": '---\ntitle: T\nupcoming: "0.7.0"\n---\n\nContent.\n'},
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        stale = [i for i in result.issues if i.check == "stale-upcoming"]
        assert len(stale) == 1
        assert "0.7.0" in stale[0].message

    def test_qmd_file_read_error_skipped(self, tmp_path):
        """Files that raise OSError when read are silently skipped."""
        from pathlib import Path

        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {"page.qmd": "---\ntitle: T\n---\n\n[version-badge new 0.1]\n"},
        )
        original_read_text = Path.read_text

        def _raise_for_qmd(self, encoding="utf-8"):
            if self.suffix == ".qmd":
                raise OSError("unreadable")
            return original_read_text(self, encoding=encoding)

        result = LintResult()
        with patch.object(Path, "read_text", _raise_for_qmd):
            _check_stale_versions(Config(tmp_path), tmp_path, result)
        assert result.issues == []

    def test_badge_without_version_number_skipped(self, tmp_path):
        """Badge with no version arg ([version-badge new]) is skipped."""
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {"page.qmd": "---\ntitle: T\n---\n\n[version-badge new]\n"},
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        assert not any(i.check == "stale-badge" for i in result.issues)

    def test_expired_new_badge_advice(self, tmp_path):
        """Expired 'new' badge shows 'consider removing' advice."""
        from great_docs._checks.lint import _check_stale_versions

        config = f"versions:\n{self._versions_yaml}\nnew_is_old: '3 releases'\n"
        (tmp_path / "great-docs.yml").write_text(config)
        qmd = tmp_path / "page.qmd"
        qmd.write_text("---\ntitle: T\n---\n\n[version-badge new 0.1]\n")
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        stale = [i for i in result.issues if i.check == "stale-badge"]
        assert len(stale) == 1
        assert "consider removing" in stale[0].message

    def test_stale_changed_badge(self, tmp_path):
        """Stale 'changed' badge uses 'still displays in all versions' advice."""
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {"page.qmd": "---\ntitle: T\n---\n\n[version-badge changed 0.1]\n"},
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        stale = [i for i in result.issues if i.check == "stale-badge"]
        assert len(stale) == 1
        assert "still displays in all versions" in stale[0].message

    def test_version_note_without_version_attr_skipped(self, tmp_path):
        """::: {.version-note} without a version= attribute is skipped."""
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {"page.qmd": "---\ntitle: T\n---\n\n::: {.version-note}\nSome note.\n:::\n"},
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        assert not any(i.check == "stale-callout" for i in result.issues)

    def test_deprecated_callout_without_version_attr_skipped(self, tmp_path):
        """::: {.version-deprecated} without a version= attribute is skipped."""
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            {"page.qmd": "---\ntitle: T\n---\n\n::: {.version-deprecated}\nUse new().\n:::\n"},
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        assert not any(i.check == "stale-callout" for i in result.issues)

    def test_fresh_deprecated_callout_not_flagged(self, tmp_path):
        """Deprecated callout that is within the threshold is not reported."""
        from great_docs._checks.lint import _check_stale_versions

        self._make_project(
            tmp_path,
            self._versions_yaml,
            # 0.6 is only 1 release behind latest (0.7) → below threshold (4)
            {
                "page.qmd": (
                    "---\ntitle: T\n---\n\n"
                    '::: {.version-deprecated version="0.6"}\n'
                    "Use new_func().\n"
                    ":::\n"
                )
            },
        )
        result = LintResult()
        _check_stale_versions(Config(tmp_path), tmp_path, result)
        assert not any(i.check == "stale-callout" for i in result.issues)


# ---------------------------------------------------------------------------
# _version_distance helper
# ---------------------------------------------------------------------------


class TestVersionDistance:
    """Tests for the _version_distance() helper."""

    def _entry(self, tag: str, prerelease: bool = False):
        from great_docs._versions.model import VersionEntry

        return VersionEntry(tag=tag, label=tag, prerelease=prerelease)

    def test_returns_none_for_unknown_version(self):
        versions = [self._entry("0.3"), self._entry("0.2"), self._entry("0.1")]
        result = _version_distance("unknown", versions[0], versions)
        assert result is None

    def test_returns_none_when_badge_version_is_prerelease(self):
        """Prerelease entry not in non_pre list → badge_idx stays None."""
        dev = self._entry("dev", prerelease=True)
        v03 = self._entry("0.3")
        v01 = self._entry("0.1")
        versions = [dev, v03, v01]
        result = _version_distance("dev", v03, versions)
        assert result is None


# ---------------------------------------------------------------------------
# _extract_frontmatter_upcoming helper
# ---------------------------------------------------------------------------


class TestExtractFrontmatterUpcoming:
    """Tests for the _extract_frontmatter_upcoming() helper."""

    def test_returns_none_when_no_frontmatter(self):
        result = _extract_frontmatter_upcoming("# Just content\nNo frontmatter here.")
        assert result is None

    def test_returns_none_when_no_upcoming_key(self):
        content = "---\ntitle: My Page\n---\n\nContent here."
        result = _extract_frontmatter_upcoming(content)
        assert result is None

    def test_returns_upcoming_value(self):
        content = '---\ntitle: My Page\nupcoming: "0.9"\n---\n\nContent here.'
        result = _extract_frontmatter_upcoming(content)
        assert result == "0.9"


def _read_project(root: Path) -> tuple[Config, Layout]:
    """
    Read a project's configuration and directories from its files

    Parameters
    ----------
    root
        The project directory.

    Returns
    -------
    :
        The configuration and the directories.
    """
    layout = Layout.make(root)
    config = layout.load_config()
    return config, layout


class TestCheckPageDescriptions:
    """Pages an author writes are flagged when they fall back to the default description."""

    LONG = "This page explains how the package adds numbers together."

    def _project(
        self, tmp_path: Path, *, description: str = "Adds numbers", seo: bool = True
    ) -> tuple[Config, Layout]:
        (tmp_path / "pyproject.toml").write_text(
            f'[project]\nname = "pkg"\nversion = "1.0"\ndescription = "{description}"\n'
        )
        (tmp_path / "great-docs.yml").write_text(f"seo:\n  enabled: {str(seo).lower()}\n")
        (tmp_path / "pkg").mkdir()
        (tmp_path / "pkg" / "__init__.py").write_text("")
        guide = tmp_path / "user_guide"
        guide.mkdir()
        (guide / "01-prose.qmd").write_text(f"---\ntitle: Prose\n---\n\n{self.LONG}\n")
        (guide / "02-code.qmd").write_text("---\ntitle: Code\n---\n\n```python\nx = 1\n```\n")
        (guide / "03-own.qmd").write_text("---\ndescription: Own\n---\n\n```python\nx\n```\n")
        (guide / "_partial.qmd").write_text("```python\nx = 1\n```\n")
        (tmp_path / "README.md").write_text("# pkg\n\n- a list\n")
        return _read_project(tmp_path)

    def _issues(self, tmp_path: Path, **kwargs) -> list[LintIssue]:
        from great_docs._checks.lint import _check_page_descriptions

        result = LintResult()
        _check_page_descriptions(*self._project(tmp_path, **kwargs), tmp_path, result)
        return result.issues

    def test_flags_each_fallback_with_its_reason(self, tmp_path: Path):
        issues = self._issues(tmp_path)

        assert {i.symbol: i.severity for i in issues} == {
            "README.md": "info",
            "user_guide/02-code.qmd": "info",
        }
        code = next(i for i in issues if i.symbol == "user_guide/02-code.qmd")
        assert code.check == "default-description"
        assert code.message.startswith(
            "The page starts with a code block, so it uses the default description."
        )

    def test_warns_when_there_is_no_default(self, tmp_path: Path):
        issues = self._issues(tmp_path, description="")

        assert {i.severity for i in issues} == {"warning"}
        assert all("seo.default_description" in i.message for i in issues)

    def test_nothing_is_flagged_when_seo_is_disabled(self, tmp_path: Path):
        assert self._issues(tmp_path, seo=False) == []

    def test_judges_the_paragraph_with_its_shortcode_values(self, tmp_path: Path):
        from great_docs._checks.lint import _check_page_descriptions

        config, layout = self._project(tmp_path)
        (tmp_path / "_variables.yml").write_text(f"intro: {self.LONG}\n")
        (tmp_path / "user_guide" / "04-var.qmd").write_text("{{< var intro >}}\n")
        (tmp_path / "user_guide" / "05-unknown.qmd").write_text("{{< var nope >}} Short.\n")
        result = LintResult()

        _check_page_descriptions(config, layout, tmp_path, result)

        symbols = {issue.symbol for issue in result.issues}
        assert "user_guide/04-var.qmd" not in symbols
        assert "user_guide/05-unknown.qmd" in symbols

    def test_homepage_is_described_without_its_badges(self, tmp_path: Path):
        from great_docs._checks.lint import _check_page_descriptions

        config, layout = self._project(tmp_path)
        (tmp_path / "logo-hero.svg").write_text("<svg/>")
        (tmp_path / "README.md").write_text(
            '<div align="center">\n\n[![CI](https://img.shields.io/ci)](https://ci)\n\n</div>\n\n'
            f"{self.LONG}\n"
        )
        result = LintResult()

        _check_page_descriptions(config, layout, tmp_path, result)

        assert "README.md" not in {issue.symbol for issue in result.issues}
        assert not layout.build_dir.exists()


class TestCheckFrontMatter:
    """Warnings for Great Docs front matter values with unsupported types"""

    def _issues(self, tmp_path: Path, pages: dict[str, str]) -> list[LintIssue]:
        from great_docs._checks.lint import _check_front_matter

        (tmp_path / "pyproject.toml").write_text('[project]\nname = "pkg"\nversion = "1.0"\n')
        (tmp_path / "pkg").mkdir()
        (tmp_path / "pkg" / "__init__.py").write_text("")
        guide = tmp_path / "user_guide"
        guide.mkdir()
        for name, front_matter in pages.items():
            (guide / name).write_text(f"---\n{front_matter}---\n\nText\n")
        result = LintResult()
        _check_front_matter(*_read_project(tmp_path), tmp_path, result)
        return result.issues

    def test_flags_each_key_of_the_wrong_type(self, tmp_path: Path):
        issues = self._issues(
            tmp_path,
            {
                "01-wrong.qmd": (
                    "status: [draft]\n"
                    "tags: python\n"
                    "scale-to-fit: 3\n"
                    "scale-to-fit-min-scale: [1]\n"
                    "last_update:\n  date: 2026\n  author: [a]\n"
                ),
                "02-wrong-mapping.qmd": "last_update: soon\n",
            },
        )

        assert {(i.symbol, i.message.split("`")[1]) for i in issues} == {
            ("user_guide/01-wrong.qmd", "status"),
            ("user_guide/01-wrong.qmd", "tags"),
            ("user_guide/01-wrong.qmd", "scale-to-fit"),
            ("user_guide/01-wrong.qmd", "scale-to-fit-min-scale"),
            ("user_guide/01-wrong.qmd", "last_update.date"),
            ("user_guide/01-wrong.qmd", "last_update.author"),
            ("user_guide/02-wrong-mapping.qmd", "last_update"),
        }
        assert {(i.check, i.severity) for i in issues} == {("front-matter", "warning")}
        status = next(i for i in issues if "`status`" in i.message)
        assert status.message == "`status` should be a string; the value is ignored."

    def test_accepts_values_of_the_expected_types(self, tmp_path: Path):
        issues = self._issues(
            tmp_path,
            {
                "01-right.qmd": (
                    "status: draft\n"
                    "tags: [python, 2024]\n"
                    "scale-to-fit: '#table'\n"
                    "scale-to-fit-min-scale: 0.5\n"
                    "last_update:\n  date: '2026-01-15'\n"
                    "guide-section: Basics\n"
                ),
                "02-empty.qmd": "tags: []\nlast_update: {}\n",
            },
        )

        assert issues == []

    def test_ignores_keys_that_quarto_validates(self, tmp_path: Path):
        assert self._issues(tmp_path, {"01-quarto.qmd": "title: [a]\nformat: 3\n"}) == []


@pytest.mark.parametrize(
    "legacy_value,replacement",
    [
        (True, "members_on_same_page"),
        (False, "members_on_same_page"),
        (7, "max_members_on_same_page"),
    ],
)
@pytest.mark.parametrize(
    "new_settings",
    [{}, {"members_on_same_page": True, "max_members_on_same_page": 0}],
)
def test_config_only_lint_reports_legacy_member_placement_without_building(
    tmp_path: Path, legacy_value: bool | int, replacement: str, new_settings: dict[str, object]
) -> None:
    """
    Warn about the authored legacy key without loading a package or generating reference pages
    """
    (tmp_path / "great-docs.yml").write_text(
        json.dumps({"inline_methods": legacy_value, **new_settings}), encoding="utf-8"
    )
    with (
        patch("great_docs._checks.lint.Exports.package") as load_package,
        patch("great_docs._apiref.api_reference.APIReference.build") as build_reference,
        pytest.warns(UserWarning, match="inline_methods"),
    ):
        result = run_lint(tmp_path, checks={"config"})

    load_package.assert_not_called()
    build_reference.assert_not_called()
    assert result.status == "warn"
    assert [(issue.check, issue.symbol) for issue in result.issues] == [
        ("config-key", "inline_methods")
    ]
    assert result.issues[0].message == f"Replace `inline_methods` with `{replacement}`."


@pytest.mark.parametrize(
    "declaration", ["%nodoc_param missing", "%nodoc_param", "%nodoc_param x,y"]
)
def test_parameter_directives_produce_structured_errors_without_mutation(declaration: str) -> None:
    module = gf.Module("mypkg")
    obj = gf.Function("f", parameters=gf.Parameters(gf.Parameter("x")), parent=module)
    module.set_member("f", obj)
    text = f"Document values\n\n{declaration}"
    obj.docstring = gf.Docstring(text, parent=obj, parser="numpy")
    result = LintResult()
    _check_directive_consistency(module, "mypkg", ["f"], result)
    assert [(issue.check, issue.severity, issue.symbol) for issue in result.issues] == [
        ("invalid-directive", "error", "f")
    ]
    assert "%nodoc_param" in result.issues[0].message
    assert obj.docstring.value == text
    assert not obj.extra
    assert [p.name for p in obj.parameters] == ["x"]


def test_parameter_directive_lint_reads_unlisted_constructor() -> None:
    module = gf.Module("mypkg")
    cls = gf.Class("C", parent=module)
    module.set_member("C", cls)
    constructor = gf.Function(
        "__init__", parent=cls, parameters=gf.Parameters(gf.Parameter("self"))
    )
    cls.set_member("__init__", constructor)
    constructor.docstring = gf.Docstring("%nodoc_param missing", parent=constructor)
    result = LintResult()
    _check_directive_consistency(module, "mypkg", ["C"], result)
    assert [(issue.check, issue.symbol) for issue in result.issues] == [("invalid-directive", "C")]
    assert constructor.docstring.value == "%nodoc_param missing"


@pytest.mark.parametrize("checks", [None, {"directives"}, {"cross-refs"}])
def test_parameter_directive_errors_do_not_abort_lint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checks: set[str] | None
) -> None:
    package = tmp_path / "paramlint"
    package.mkdir()
    (package / "__init__.py").write_text(
        '__all__ = ["f", "g"]\n'
        'def f(x):\n    """\n    Document values\n\n    %nodoc_param missing\n    """\n'
        "def g(): pass\n"
    )
    write_pyproject(tmp_path, "paramlint")
    (tmp_path / "great-docs.yml").write_text("parser: numpy\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path))
    result = run_lint(tmp_path, checks=checks, quiet=True)
    issues = [issue for issue in result.issues if issue.check == "invalid-directive"]
    assert len(issues) == 1
    assert issues[0].symbol == "f"
    assert result.status == "fail"
    if checks is None:
        assert any(
            issue.check == "missing-docstring" and issue.symbol == "g" for issue in result.issues
        )


def test_lint_resolves_a_seealso_reference_to_a_subpackage_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = tmp_path / "aliaslint"
    package.mkdir()
    (package / "__init__.py").write_text(
        'def read():\n    """Read an item.\n\n    %seealso tools.Item\n'
        '    %seealso tools.Absent\n    """\n'
    )
    (package / "tools.py").write_text('class Item:\n    """An item."""\n')
    write_pyproject(tmp_path, "aliaslint")
    (tmp_path / "great-docs.yml").write_text(
        "dynamic: false\n"
        "reference:\n"
        "  sections:\n"
        "    - contents: [read, tools.Item]\n"
        "interlinks:\n"
        "  aliases: {tools: aliaslint.tools}\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    result = run_lint(tmp_path, checks={"cross-refs"}, quiet=True)

    [issue] = result.issues
    assert "tools.Absent" in issue.message
