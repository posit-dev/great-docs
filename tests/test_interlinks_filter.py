"""
Exercise the interlinks Lua filter directly with Pandoc
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from great_docs._interlinks import AliasClaims, Index, IndexEntry, Source, build_index, write_index
from great_docs._interlinks.sphinx_inventory import Inventory, InventoryEntry

_FILTER = (
    Path(__file__).parent.parent
    / "great_docs"
    / "assets"
    / "_extensions"
    / "interlinks"
    / "interlinks.lua"
)


def _run_filter(markdown: str, index_lua: str, tmp_path: Path) -> str:
    """Render Markdown through the real filter over a hand-written index"""
    project = tmp_path / "proj"
    (project / "_inv").mkdir(parents=True)
    (project / "_inv" / "index.lua").write_text(index_lua, encoding="utf-8")
    return _render(markdown, project, tmp_path)


def _run_filter_over_written_index(markdown: str, index: Index, tmp_path: Path) -> str:
    """Render Markdown through the real filter over an index `write_index` wrote"""
    project = tmp_path / "proj"
    write_index(index, project / "_inv" / "index.lua")
    return _render(markdown, project, tmp_path)


def _render(markdown: str, project: Path, tmp_path: Path) -> str:
    """Run Pandoc with the filter over `markdown` and return its native AST"""
    return _pandoc(markdown, project, tmp_path).stdout


def _pandoc(markdown: str, project: Path, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """Run Pandoc with the filter over `markdown`, which writes each warning to stderr"""
    if not shutil.which("pandoc"):
        pytest.skip("pandoc not available")

    # Quarto supplies these values in its Lua runtime; bare Pandoc needs stubs.
    wrapper = tmp_path / "wrapper.lua"
    wrapper.write_text(
        f"""
quarto = {{
  project = {{ offset = {json.dumps(str(project))} }},
  log = {{ warning = function(msg) io.stderr:write("WARNING " .. msg .. "\\n") end }},
}}
return dofile({json.dumps(str(_FILTER))})
""",
        encoding="utf-8",
    )

    doc = tmp_path / "doc.md"
    doc.write_text(markdown, encoding="utf-8")

    return subprocess.run(
        ["pandoc", str(doc), f"--lua-filter={wrapper}", "-t", "native"],
        capture_output=True,
        text=True,
        check=True,
    )


_INDEX = """
return {
  add_function_parentheses = true,
  callable_roles = { ["function"] = true, ["method"] = true },
  prefixes = {},
  names = {
    ["Thing"] = {{ uri = "/reference/Thing.html", domain = "py", role = "class", ["local"] = true }},
  },
}
"""


def test_ordinary_link_label_is_not_autolinked(tmp_path):
    """Leave a code span in an ordinary link label unlinked."""
    output = _run_filter("See [`Thing`](guide.qmd) for details.\n", _INDEX, tmp_path)

    # Keep the code span inside only the authored link.
    assert output.count("Link") == 1
    assert "/reference/Thing.html" not in output
    assert 'Code ( "" , [] , [] ) "Thing"' in output


def test_explicit_interlink_still_resolves(tmp_path):
    """Continue resolving an explicit interlink target."""
    output = _run_filter("See [](`Thing`) for details.\n", _INDEX, tmp_path)

    assert "/reference/Thing.html" in output


def test_ordinary_url_with_encoded_backticks_is_left_alone(tmp_path):
    """A URL that merely contains an encoded backtick pair is not a reference target."""
    url = "https://example.org/search?q=%60Thing%60"
    output = _run_filter(f"See [search here]({url}) for details.\n", _INDEX, tmp_path)

    assert url in output
    assert "/reference/Thing.html" not in output


_METHOD_INDEX = """
return {
  add_function_parentheses = true,
  callable_roles = { ["function"] = true, ["method"] = true },
  prefixes = {},
  role_synonyms = { ["meth"] = "method" },
  names = {
    ["Foo.bar"] = {{
      uri = "https://ext.example/Foo.html#bar",
      domain = "py",
      role = "method",
      source = "extdemo",
    }},
  },
}
"""


def test_meth_role_resolves_a_py_method_inventory_entry(tmp_path):
    """Resolve `:py:meth:` against a `method` inventory entry."""
    output = _run_filter("See [](:py:meth:`Foo.bar`) for details.\n", _METHOD_INDEX, tmp_path)

    assert "https://ext.example/Foo.html#bar" in output


# Two local objects claim `Cache`; an external source also publishes `Cache`.
_AMBIGUOUS_INDEX = """
return {
  add_function_parentheses = true,
  callable_roles = { ["function"] = true, ["method"] = true },
  prefixes = {},
  role_synonyms = {},
  ambiguous = { ["Cache"] = true },
  names = {
    ["Cache"] = {{ uri = "https://other.example/cache.html", domain = "py",
                   role = "class", source = "other" }},
    ["mypkg.store.Cache"] = {{ uri = "/reference/store.Cache.html", domain = "py",
                               role = "class", ["local"] = true }},
  },
}
"""


def test_an_ambiguous_name_does_not_reach_another_project(tmp_path):
    """Leave a locally ambiguous short name unlinked"""
    output = _run_filter("See [](`Cache`) for details.\n", _AMBIGUOUS_INDEX, tmp_path)

    assert "other.example/cache.html" not in output
    assert 'Code ( "" , [] , [] ) "Cache"' in output


def test_a_source_qualified_reference_reaches_an_ambiguous_name(tmp_path):
    """Resolve an ambiguous name when its source is explicit"""
    output = _run_filter(
        "See [](:external+other:py:class:`Cache`) for details.\n", _AMBIGUOUS_INDEX, tmp_path
    )

    assert "https://other.example/cache.html" in output


def test_a_qualified_local_name_still_resolves_beside_an_ambiguous_short_one(tmp_path):
    """Resolve a fully qualified local name beside an ambiguous short name"""
    output = _run_filter("See [](`mypkg.store.Cache`).\n", _AMBIGUOUS_INDEX, tmp_path)

    assert "/reference/store.Cache.html" in output


# Shared by both contract tests below. `role_synonyms` maps the Sphinx role
# abbreviations to the role names the index stores; an empty string is the
# generic role, which constrains nothing. The guide names none of these
# abbreviations: they are undocumented back-compatibility.
_CONTRACT_INDEX = """
return {
  add_function_parentheses = true,
  callable_roles = { ["function"] = true, ["method"] = true },
  prefixes = { ["np"] = {"numpy"} },
  role_synonyms = { ["func"] = "function", ["meth"] = "method",
                    ["exc"] = "exception", ["obj"] = "" },
  names = {
    ["mypkg.Thing"] = {{ uri = "/reference/Thing.html", domain = "py",
                         role = "class", ["local"] = true }},
    ["mypkg.run"] = {{ uri = "/reference/run.html", domain = "py",
                       role = "function", ["local"] = true }},
    ["mypkg.Thing.flush"] = {{ uri = "/reference/Thing.html#flush", domain = "py",
                               role = "method", ["local"] = true }},
    ["mypkg.Boom"] = {{ uri = "/reference/Boom.html", domain = "py",
                        role = "exception", ["local"] = true }},
    ["numpy.ndarray"] = {{ uri = "https://numpy.org/doc/stable/ndarray.html",
                           domain = "py", role = "class", source = "numpy" }},
  },
}
"""


@pytest.mark.parametrize(
    "markdown,expected",
    [
        # Display forms
        ("[](`mypkg.Thing`)", ["/reference/Thing.html", "mypkg.Thing"]),
        ("[](`~mypkg.Thing`)", ["/reference/Thing.html", "Thing"]),
        ("[named](`mypkg.Thing`)", ["/reference/Thing.html", "named"]),
        # Authored text wins over the `~` shortening marker, not just over the
        # full path: the marker is ignored whenever link text is supplied.
        # (One word, like the "named" row above: Pandoc's native writer
        # tokenizes multi-word text into separate Str/Space nodes, so a
        # multi-word phrase would not appear as one contiguous substring.)
        ("[labelled](`~mypkg.Thing`)", ["/reference/Thing.html", "labelled"]),
        # Callable parentheses
        ("[](`mypkg.run`)", ["/reference/run.html", "mypkg.run()"]),
        # Role forms. Only the name is backtick-quoted; the `:role:` prefix
        # is not, so Pandoc percent-encodes just the backticks around it.
        # (Undocumented but supported quartodoc-era syntax; regression
        # coverage only, not a form the user guide names.)
        ("[](:func:`mypkg.run`)", ["/reference/run.html"]),
        ("[](:py:class:`mypkg.Thing`)", ["/reference/Thing.html"]),
        ("[](:meth:`mypkg.Thing.flush`)", ["/reference/Thing.html#flush"]),
        ("[](:exc:`mypkg.Boom`)", ["/reference/Boom.html"]),
        ("[](:obj:`mypkg.Thing`)", ["/reference/Thing.html"]),
        ("[](:external+numpy:py:class:`numpy.ndarray`)", ["numpy.org/doc/stable/ndarray.html"]),
        # External reference: the canonical unaliased form, and the alias
        # that rewrites a prefix onto the same source.
        ("[](`numpy.ndarray`)", ["numpy.org/doc/stable/ndarray.html"]),
        ("[](`np.ndarray`)", ["numpy.org/doc/stable/ndarray.html"]),
        # Code autolinks
        ("`mypkg.Thing`", ["/reference/Thing.html", "mypkg.Thing"]),
        ("`~~mypkg.Thing`", ["/reference/Thing.html", "Thing"]),
        ("`~~.mypkg.Thing`", ["/reference/Thing.html", ".Thing"]),
        # Author-supplied parentheses are cosmetic: stripped for lookup,
        # preserved in the display text.
        ("`mypkg.run()`", ["/reference/run.html", "mypkg.run()"]),
        ("`~~mypkg.run()`", ["/reference/run.html", "run()"]),
    ],
)
def test_the_filter_resolves_every_documented_form(markdown, expected, tmp_path):
    """Resolve every reference form the user guide promises."""
    out = _run_filter(markdown, _CONTRACT_INDEX, tmp_path)

    for fragment in expected:
        assert fragment in out


@pytest.mark.parametrize(
    "markdown,present,absent",
    [
        # Autolinking never leaves the project
        ("`numpy.ndarray`", ["numpy.ndarray"], ["numpy.org/doc/stable"]),
        # Opt-out
        ("`mypkg.Thing`{.gd-no-link}", ["mypkg.Thing"], ["/reference/Thing.html"]),
        # Unresolved degradations
        ("[](`mypkg.Missing`)", ["mypkg.Missing"], ["Link"]),
        ("[shown](`mypkg.Missing`)", ["shown"], ["Link"]),
        ("`~~mypkg.Missing`", ["Missing"], ["~~"]),
        ("`plain_word`", ["plain_word"], ["Link"]),
    ],
)
def test_the_filter_degrades_without_breaking(markdown, present, absent, tmp_path):
    """Leave an unresolved or opted-out reference readable, never broken."""
    out = _run_filter(markdown, _CONTRACT_INDEX, tmp_path)

    for fragment in present:
        assert fragment in out
    for fragment in absent:
        assert fragment not in out


def _filter_warnings(markdown: str, tmp_path: Path) -> tuple[str, str]:
    """Return the native AST and the warnings for `markdown` over the contract index"""
    project = tmp_path / "proj"
    (project / "_inv").mkdir(parents=True)
    (project / "_inv" / "index.lua").write_text(_CONTRACT_INDEX, encoding="utf-8")
    result = _pandoc(markdown, project, tmp_path)
    return result.stdout, result.stderr


def test_a_type_link_keeps_its_class_and_takes_no_code_font(tmp_path):
    """Link a name in a type with the link class and its own, inside the annotation's code"""
    out, warnings = _filter_warnings(
        "<code>[[Thing](`mypkg.Thing`){.gd-type-link}]{.doc-parameter-annotation}</code>\n",
        tmp_path,
    )

    assert '[ "gdls-link" , "gd-type-link" ]' in out
    assert "/reference/Thing.html" in out
    assert "gdls-code" not in out
    assert not warnings


def test_a_type_link_through_an_alias_reaches_another_project(tmp_path):
    """Link a name in a type, written through a module alias, to another project's page"""
    out, _ = _filter_warnings("[np.ndarray](`numpy.ndarray`){.gd-type-link}\n", tmp_path)

    assert "numpy.org/doc/stable/ndarray.html" in out


@pytest.mark.parametrize(
    "markdown", ["[str](`str`){.gd-type-link}", "## [str](`str`){.gd-type-link}"]
)
def test_an_unresolved_type_link_is_text_without_a_warning(markdown, tmp_path):
    """Show a name in a type that resolves nowhere as its text, and do not warn about it"""
    out, warnings = _filter_warnings(markdown + "\n", tmp_path)

    assert 'Str "str"' in out
    assert "Link" not in out
    assert not warnings


def test_an_unresolved_reference_in_prose_still_warns(tmp_path):
    """Warn about an authored reference that resolves nowhere"""
    _, warnings = _filter_warnings("See [](`mypkg.Missing`).\n", tmp_path)

    assert "interlinks: no match for mypkg.Missing" in warnings


@pytest.mark.parametrize(
    "markdown,present,absent",
    [
        # Code keeps its font and loses only the display prefix
        ("## Using `mypkg.Thing`", ['Code ( "" , [] , [] ) "mypkg.Thing"'], ["Link"]),
        ("## `~~mypkg.run()`", ['Code ( "" , [] , [] ) "run()"'], ["Link", "~~"]),
        # An explicit reference shows its resolved text as code, or its authored text
        ("## [](`~mypkg.run`)", ['Code ( "" , [] , [] ) "run()"'], ["Link"]),
        ("## The [runner](`mypkg.run`)", ['Str "runner"'], ["Link", "/reference/run.html"]),
        # An ordinary link is the author's own and stays
        ("## See [`mypkg.Thing`](guide.qmd)", ["guide.qmd"], ["/reference/Thing.html"]),
    ],
)
def test_a_heading_shows_references_as_code(markdown, present, absent, tmp_path):
    """Leave references in a heading unlinked, as code."""
    out = _run_filter(markdown + "\n", _CONTRACT_INDEX, tmp_path)

    for fragment in present:
        assert fragment in out
    for fragment in absent:
        assert fragment not in out


def test_prose_after_a_heading_still_links(tmp_path):
    """Link the body's code spans after a heading that holds the same name."""
    out = _run_filter("## `mypkg.Thing`\n\nUse `mypkg.Thing`.\n", _CONTRACT_INDEX, tmp_path)

    assert out.count("/reference/Thing.html") == 1


def test_a_page_can_turn_off_code_autolinks(tmp_path):
    """Keep code spans unlinked on a `gd-autolink: false` page, leaving other links."""
    markdown = (
        "---\ngd-autolink: false\n---\n\n"
        "Fixed `mypkg.Thing` and `~~mypkg.run()` in [#3](https://example.org/issues/3). "
        "See [](`mypkg.Boom`).\n"
    )
    out = _run_filter(markdown, _CONTRACT_INDEX, tmp_path)

    assert "/reference/Thing.html" not in out
    assert "/reference/run.html" not in out
    assert 'Code ( "" , [] , [] ) "run()"' in out
    assert "https://example.org/issues/3" in out
    assert "/reference/Boom.html" in out


def test_parentheses_are_omitted_when_configured_off(tmp_path):
    """Respect `add_function_parentheses: false` for an interlink target."""
    index = _CONTRACT_INDEX.replace(
        "add_function_parentheses = true", "add_function_parentheses = false"
    )
    out = _run_filter("[](`mypkg.run`)", index, tmp_path)

    assert "/reference/run.html" in out
    assert "mypkg.run()" not in out


def test_the_written_index_resolves_a_reference_through_the_filter(tmp_path):
    """
    Read an index the build itself wrote

    Every other test here hands the filter a hand-written table, so renaming a
    key in `write_index` would break every real build while they stayed green.
    One reference of each kind pins the keys the filter reads: a local name, an
    alias prefix, a role abbreviation and the roles shown with parentheses.
    """
    index = Index(
        names={
            "mypkg.run": (
                IndexEntry(uri="/reference/run.html", domain="py", role="function", is_local=True),
            ),
            "mypkg.Thing.flush": (
                IndexEntry(
                    uri="/reference/Thing.html#flush",
                    domain="py",
                    role="method",
                    is_local=True,
                ),
            ),
            "numpy.ndarray": (
                IndexEntry(
                    uri="https://numpy.org/doc/stable/ndarray.html",
                    domain="py",
                    role="class",
                    source="numpy",
                ),
            ),
        },
        prefixes={"np": ("numpy",)},
    )

    out = _run_filter_over_written_index(
        "[](`mypkg.run`), [](:meth:`mypkg.Thing.flush`) and [](`np.ndarray`)\n",
        index,
        tmp_path,
    )

    assert "/reference/run.html" in out
    assert "mypkg.run()" in out
    assert "/reference/Thing.html#flush" in out
    assert "numpy.org/doc/stable/ndarray.html" in out


def test_the_written_index_keeps_an_ambiguous_name_unlinked(tmp_path):
    """Propagate an ambiguous name from the written index to the filter"""
    index = Index(
        names={
            "Cache": (
                IndexEntry(
                    uri="https://other.example/cache.html",
                    domain="py",
                    role="class",
                    source="other",
                ),
            )
        },
        dropped={"Cache": ("mypkg.net.Cache", "mypkg.store.Cache")},
    )

    out = _run_filter_over_written_index("[](`Cache`)\n", index, tmp_path)

    assert "other.example/cache.html" not in out


def test_resolves_agrees_with_the_filter_over_an_explicit_link(tmp_path):
    """
    Match `Index.resolves` to explicit-link filter lookup

    Both paths determine whether an explicit `[](`name`)` reference resolves.
    A bare code span also requires a local entry, which `resolves` does not
    check.
    """
    index = Index(
        names={
            "mypkg.run": (
                IndexEntry(uri="/reference/run.html", domain="py", role="function", is_local=True),
            ),
            "ext.Widget": (
                IndexEntry(
                    uri="https://ext.example/widget.html",
                    domain="py",
                    role="class",
                    source="ext",
                ),
            ),
            "vendor.close": (
                IndexEntry(
                    uri="https://vendor.example/close.html",
                    domain="py",
                    role="function",
                    source="vendor",
                ),
            ),
        },
        # Two local `Client` classes claim `close`; `Client` also aliases the
        # external source.
        prefixes={"ex": ("ext",), "Client": ("vendor",)},
        dropped={
            "ext.Widget": ("mypkg.a.Widget", "mypkg.b.Widget"),
            "Client.close": ("mypkg.a.Client.close", "mypkg.b.Client.close"),
        },
    )

    for name in ("mypkg.run", "ex.Widget", "ext.Widget", "Client.close", "nope"):
        out = _run_filter_over_written_index(f"[](`{name}`)\n", index, tmp_path)
        assert ("gdls-link" in out) == index.resolves(name), name


def test_a_source_qualified_reference_reaches_an_ambiguous_name_through_an_alias(tmp_path):
    """Resolve a source-qualified alias with an ambiguous unqualified name"""
    index = Index(
        names={
            "vendor.close": (
                IndexEntry(
                    uri="https://vendor.example/close.html",
                    domain="py",
                    role="function",
                    source="vendor",
                ),
            ),
        },
        prefixes={"Client": ("vendor",)},
        dropped={"Client.close": ("mypkg.a.Client.close", "mypkg.b.Client.close")},
    )

    out = _run_filter_over_written_index(
        "[](:external+vendor:py:func:`Client.close`)\n", index, tmp_path
    )

    assert "https://vendor.example/close.html" in out


def test_an_index_without_the_callable_roles_adds_no_parentheses(tmp_path):
    """An index missing the key still resolves; only the trailing `()` is lost."""
    index = _CONTRACT_INDEX.replace(
        '  callable_roles = { ["function"] = true, ["method"] = true },\n', ""
    )

    out = _run_filter("[](`mypkg.run`)", index, tmp_path)

    assert "/reference/run.html" in out
    assert "mypkg.run()" not in out


def test_an_alias_of_this_project_links_a_package_level_name(tmp_path):
    """
    Link `p.findinds` through the alias and the re-exported package-level entry

    The module-laid-out reference documents `pkg.maths.findinds`, so only the
    package-level entry it also publishes gives the expanded name a target.
    """
    uri = "reference/maths.html#pkg.maths.findinds"
    local = Inventory(
        "pkg",
        "1",
        (
            InventoryEntry("pkg.maths.findinds", "py", "function", 1, uri, "-"),
            InventoryEntry("pkg.findinds", "py", "function", 1, uri, "pkg.maths.findinds"),
        ),
    )
    index = build_index(local, AliasClaims(), [], aliases=["p"])

    out = _run_filter_over_written_index("`p.findinds()` and [](`p.findinds`)\n", index, tmp_path)

    assert out.count(f"/{uri}") == 2
    assert '"p.findinds()"' in out


# Two classes claim `flush`, so only the scope of a documented object resolves it.
_SCOPE_INDEX = """
return {
  add_function_parentheses = true,
  callable_roles = { ["function"] = true, ["method"] = true },
  prefixes = {},
  role_synonyms = {},
  ambiguous = { ["flush"] = true },
  names = {
    ["mypkg.Frame"] = {{ uri = "/reference/Frame.html", domain = "py", role = "class",
                         ["local"] = true }},
    ["mypkg.Frame.write"] = {{ uri = "/reference/Frame.write.html", domain = "py",
                               role = "method", ["local"] = true }},
    ["mypkg.Frame.flush"] = {{ uri = "/reference/Frame.flush.html", domain = "py",
                               role = "method", ["local"] = true }},
    ["mypkg.Cache.flush"] = {{ uri = "/reference/Cache.flush.html", domain = "py",
                               role = "method", ["local"] = true }},
    ["mypkg.run"] = {{ uri = "/reference/run.html", domain = "py", role = "function",
                       ["local"] = true }},
    ["mypkg.other.run"] = {{ uri = "/reference/other.run.html", domain = "py",
                             role = "function", ["local"] = true }},
    ["run"] = {{ uri = "/reference/other.run.html", domain = "py", role = "function",
                 ["local"] = true }},
    ["mypkg.Frame.missing"] = {{ uri = "https://ext.example/missing.html", domain = "py",
                                 role = "method", source = "ext" }},
  },
}
"""


@pytest.mark.parametrize(
    "markdown,present,absent",
    [
        # A sibling method, from the empty anchor of a single-object page
        (
            "::: {#mypkg.Frame.write}\n:::\n\nSee [](`~flush`).",
            ["/reference/Frame.flush.html", '"flush()"'],
            ["Cache.flush"],
        ),
        # The display text is the reference as written
        ("::: {#mypkg.Frame.write}\n:::\n\nSee [](`flush`).", ['"flush()"'], []),
        # A member of the class, from a heading that carries the anchor
        ("## Frame {#mypkg.Frame}\n\nSee [](`flush`).", ["/reference/Frame.flush.html"], []),
        # A name that resolves as written keeps its target
        ("::: {#mypkg.Frame.write}\n:::\n\nSee [](`run`).", ["/reference/other.run.html"], []),
        # Only local objects answer in a scope
        ("::: {#mypkg.Frame.write}\n:::\n\nSee [](`missing`).", ['"missing"'], ["Link"]),
        # Before any anchor, and in code spans, there is no scope
        ("See [](`flush`).\n\n::: {#mypkg.Frame.write}\n:::\n", ['"flush"'], ["Link"]),
        ("::: {#mypkg.Frame.write}\n:::\n\nCall `flush()`.", ['"flush()"'], ["Link"]),
        # An identifier that names no documented object starts no scope
        ("::: {#notes}\n:::\n\nSee [](`flush`).", ['"flush"'], ["Link"]),
    ],
)
def test_a_reference_resolves_in_its_objects_scope(markdown, present, absent, tmp_path):
    """Resolve a reference that fails as written in the scope of the documented object"""
    out = _run_filter(markdown + "\n", _SCOPE_INDEX, tmp_path)

    for fragment in present:
        assert fragment in out
    for fragment in absent:
        assert fragment not in out


def test_resolves_agrees_with_the_filter_in_a_scope(tmp_path):
    """Match `Index.resolves` with a scope to the filter inside an object's documentation"""
    local = {"domain": "py", "role": "method", "is_local": True}
    index = Index(
        names={
            "mypkg.Frame.write": (IndexEntry(uri="/reference/Frame.write.html", **local),),
            "mypkg.Frame.flush": (IndexEntry(uri="/reference/Frame.flush.html", **local),),
            "mypkg.Cache.flush": (IndexEntry(uri="/reference/Cache.flush.html", **local),),
            "mypkg.Frame.close": (
                IndexEntry(
                    uri="https://ext.example/close.html", domain="py", role="method", source="ext"
                ),
            ),
        },
        dropped={"flush": ("mypkg.Cache.flush", "mypkg.Frame.flush")},
    )

    for name in ("flush", "close", "nope"):
        out = _run_filter_over_written_index(
            f"::: {{#mypkg.Frame.write}}\n:::\n\n[](`{name}`)\n", index, tmp_path
        )
        assert ("gdls-link" in out) == index.resolves(name, scope="mypkg.Frame.write"), name


def test_subpackage_alias_links_code_and_explicit_references(tmp_path: Path) -> None:
    local = Inventory(
        "pkg",
        "1",
        (
            InventoryEntry("pkg.SIR", "py", "class", 1, "root.html", "-"),
            InventoryEntry("pkg.library.SIR", "py", "class", 1, "submodule.html", "-"),
            InventoryEntry("pkg.library.Other", "py", "class", 1, "mapped.html", "-"),
            InventoryEntry("ssl.Other", "py", "class", 1, "exact.html", "-"),
        ),
    )
    external = Inventory(
        "external",
        "1",
        (InventoryEntry("ext.SIR", "py", "class", 1, "external.html", "-"),),
    )
    source = Source(name="external", url="https://example.com", aliases=("ssl",))
    index = build_index(local, AliasClaims(), [(source, external)], aliases={"ssl": "pkg.library"})

    out = _run_filter_over_written_index(
        "`ssl.SIR` and [](`ssl.SIR`) and [](`ssl.Other`)\n", index, tmp_path
    )

    assert index.resolves("ssl.SIR")
    assert out.count('"/submodule.html"') == 2
    assert '"/exact.html"' in out
    assert '"/mapped.html"' not in out
    assert '"/root.html"' not in out
    assert "https://example.com/external.html" not in out
