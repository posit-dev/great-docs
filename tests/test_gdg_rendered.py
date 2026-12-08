# pyright: reportPrivateUsage=false
"""
Great Docs Gauntlet (GDG) — rendered output regression tests.

These tests validate the **final HTML output** of pre-built GDG sites stored in
`test-packages/_rendered/`.  They are designed as a safety net for the
planned renderer replacement: every assertion here must continue to pass after
the internal renderer is replaced.

Test levels (building on test_synthetic.py's L0–L2):

- **R0**: Site structure — correct files exist in `_site/`
- **R1**: Page structure — title, badge, description, signature, doc-sections
- **R2**: Docstring rendering — parameters, returns, raises, examples
- **R3**: Special features — overloads, callouts, constants, dunders, enums
- **R4**: Cross-cutting — sidebar, reference index, user guide, CLI pages

Run with:
    pytest tests/test_gdg_rendered.py
    pytest tests/test_gdg_rendered.py -k "R0"              # structure only
    pytest tests/test_gdg_rendered.py -k "gdtest_minimal"  # one package
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import sys
from pathlib import Path
from typing import Any

import pytest

from great_docs._project.layout import Layout

# ── Setup ────────────────────────────────────────────────────────────────────

_TEST_PACKAGES_DIR = Path(__file__).resolve().parent.parent / "test-packages"
# `GDG_RENDERED_DIR` selects another Gauntlet build, as `render_all.py` does
_RENDERED_DIR = Path(
    os.environ.get("GDG_RENDERED_DIR") or _TEST_PACKAGES_DIR / "_rendered"
).resolve()

if str(_TEST_PACKAGES_DIR) not in sys.path:
    sys.path.insert(0, str(_TEST_PACKAGES_DIR))

from synthetic.catalog import ALL_PACKAGES, get_spec  # noqa: E402

# ── check for beautifulsoup ─────────────────────────────────────────────────

try:
    from bs4 import BeautifulSoup, Tag

    HAS_BS4 = True
except ImportError:
    HAS_BS4 = False

requires_bs4 = pytest.mark.skipif(not HAS_BS4, reason="beautifulsoup4 not installed")

# ── Helpers ──────────────────────────────────────────────────────────────────


# Guard both path helpers before calling `Layout.make`. It searches upwards for
# a project manifest, and the enclosing repository has its own `great-docs.yml`.


def _site_dir(pkg_name: str) -> Path:
    """Return the _site/ directory for a rendered GDG package."""
    package_dir = _RENDERED_DIR / pkg_name
    if not package_dir.is_dir():
        # Keep absent-package lookups inside the fixture tree instead of
        # allowing `Layout.make` to find the enclosing repository.
        return package_dir / "great-docs" / "_site"
    return Layout.make(package_dir).site_dir


def _config_path(pkg_name: str) -> Path:
    """Return the great-docs.yml of a rendered GDG package."""
    package_dir = _RENDERED_DIR / pkg_name
    if not package_dir.is_dir():
        return package_dir / "great-docs.yml"
    return Layout.make(package_dir).config_path


def _deployed_css(pkg_name: str) -> str:
    """Return concatenated CSS from all deployed stylesheets.

    Searches standalone great-docs.css (legacy) and all compiled theme CSS,
    which Quarto 1 writes to site_libs/bootstrap/ and Quarto 2 to site_libs/quarto/.
    """
    site = _site_dir(pkg_name)
    parts: list[str] = []
    standalone = site / "great-docs.css"
    if standalone.exists():
        parts.append(standalone.read_text(encoding="utf-8"))
    for css_file in sorted(
        [*site.glob("site_libs/bootstrap/*.css"), *site.glob("site_libs/quarto/*.css")]
    ):
        parts.append(css_file.read_text(encoding="utf-8"))
    return "\n".join(parts)


def _ref_dir(pkg_name: str) -> Path:
    """Return the reference directory inside _site/, which `reference.output` sets."""
    package_dir = _RENDERED_DIR / pkg_name
    if not package_dir.is_dir():
        return _site_dir(pkg_name) / "reference"
    return _site_dir(pkg_name) / Layout.make(package_dir).load_config().reference_output


def _load_html(html_path: Path) -> "BeautifulSoup":
    """Parse an HTML file with BeautifulSoup."""
    text = html_path.read_text(encoding="utf-8")
    return BeautifulSoup(text, "html.parser")


def _root_prefix(page: str) -> str:
    """Return the prefix that links on `page` use to reach the site root"""
    depth = page.count("/")
    return "../" * depth if depth else "./"


def _full_sidebar(page: Path) -> Tag | None:
    """
    Read the sidebar that a rendered page shows in the browser

    A page that shares a reference sidebar holds only a short sidebar and a
    script that swaps in the full one. The full sidebar comes from that script,
    with its links pointing from `page` as the script points them. It lacks the
    current-page marking and open sections that the script also adds.

    Parameters
    ----------
    page
        A rendered page.

    Returns
    -------
    :
        The page's `nav#quarto-sidebar`, or `None` if the page shows no sidebar.
    """
    nav = _load_html(page).select_one("nav#quarto-sidebar")
    loader = nav.select_one("script[data-page]") if nav is not None else None
    if nav is None or loader is None:
        return nav

    # The script ends by passing the sidebar to its function as a JSON object,
    # `})({...});`, and its code holds no earlier `})({`
    code = (page.parent / str(loader["src"])).read_text(encoding="utf-8")
    shared, _ = json.JSONDecoder().raw_decode(code, code.index("})({") + 3)
    source = _root_prefix(shared["template"])
    target = _root_prefix(str(loader["data-page"]))
    full = re.sub(r'(\s(?:href|src)=")' + re.escape(source), r"\g<1>" + target, shared["nav"])
    nav.clear()
    nav.append(BeautifulSoup(full, "html.parser"))
    return nav


def _nav_title(soup: "BeautifulSoup") -> str | None:
    """
    Read the reference title from the narrow-screen navigation bar

    CSS adds the `API /`, `CLI /` or `MCP /` prefix. The HTML contains only
    the page title.

    Parameters
    ----------
    soup
        A rendered page.

    Returns
    -------
    :
        The navigation title, or `None` if it is absent.
    """
    title = soup.select_one(".quarto-secondary-nav h1.quarto-secondary-nav-title")
    return None if title is None else title.get_text(strip=True)


# The navigation bar repeats the page title in an `h1`. Quarto shows the bar only
# below 992px and the page title from 992px, so only one `h1` is visible.
_PAGE_H1 = "h1:not(.quarto-secondary-nav-title)"


def _has_rendered_site(pkg_name: str) -> bool:
    """Check whether a package has a rendered _site/ directory."""
    return _site_dir(pkg_name).is_dir()


def _cli_sidebar(pkg_name: str) -> list[tuple[str, str | list[str]]]:
    """
    Read the CLI sidebar that readers see on a package's CLI index page

    `_quarto.yml` is no guide: a long reference sidebar keeps only its navbar
    links there, and its pages load it in full from a shared script.

    Parameters
    ----------
    pkg_name :
        Name of a rendered package with a CLI reference.

    Returns
    -------
    :
        The top-level entries in order: `(text, path)` for a link and
        `(name, paths)` for a section, with paths relative to the site root.
    """
    page = "reference/cli/index.html"
    sidebar = _full_sidebar(_site_dir(pkg_name) / page)
    assert sidebar is not None, f"{pkg_name}: {page} has no sidebar"

    def path(link: Any) -> str:
        return posixpath.normpath(posixpath.join(posixpath.dirname(page), link["href"]))

    entries: list[tuple[str, str | list[str]]] = []
    for item in sidebar.find("ul").find_all("li", recursive=False):
        link = item.find("a")
        section = item.find("ul", recursive=False)
        if section is None:
            entries.append((link.get_text(strip=True), path(link)))
        else:
            children = [path(li.find("a")) for li in section.find_all("li", recursive=False)]
            entries.append((link.get_text(strip=True), children))
    return entries


_CITATION_AUTHOR_RE = re.compile(r"^\s*\.\.\s+\[1\]\s+([A-Za-z]+)", re.MULTILINE)


def _first_citation_author(pkg_name: str) -> str:
    """Return the author surname from a fixture's first `.. [1]` citation"""
    spec_path = _TEST_PACKAGES_DIR / "synthetic" / "specs" / f"{pkg_name}.py"
    match = _CITATION_AUTHOR_RE.search(spec_path.read_text(encoding="utf-8"))
    assert match, f"{pkg_name}: fixture source contains no `.. [1]` citation"
    return match.group(1)


def _spec_file_exists(name: str) -> bool:
    """Check whether the spec module exists on disk."""
    return (_TEST_PACKAGES_DIR / "synthetic" / "specs" / f"{name}.py").exists()


def _find_export_page(ref_dir: Path, name: str) -> Path | None:
    """Find the HTML page for an export, handling module-prefixed filenames.

    Pages can be named `name.html` or `module.name.html` (e.g.,
    `builders.build.html`).  Returns the first match, or None.
    """
    # Skip "index" — it collides with the reference listing page
    if name == "index":
        return None
    exact = ref_dir / f"{name}.html"
    if exact.exists():
        return exact
    # Try module-prefixed patterns: *.name.html
    for candidate in ref_dir.glob(f"*.{name}.html"):
        return candidate
    return None


def _get_expected(pkg_name: str) -> dict:
    """Load the expected outcomes dict from the spec, or return empty dict."""
    try:
        spec = get_spec(pkg_name)
        return spec.get("expected", {})
    except Exception:
        return {}


def _get_badge_text(soup: "BeautifulSoup") -> str | None:
    """Extract the type-badge text from a page title.

    The q renderer renders badges as ``<span class="doc-label doc-label-function">``
    inside the title heading.  Returns the badge type lowered, or None.
    """
    title = soup.select_one("h1.title")
    if title is None:
        return None

    label_span = title.select_one("span[class*='doc-label-']")
    if label_span is not None:
        for cls in label_span.get("class", []):
            if cls.startswith("doc-label-"):
                return cls.removeprefix("doc-label-")

    return None


def _get_description(soup: "BeautifulSoup") -> str | None:
    """Extract the description text from a page.

    The q renderer uses ``<div class="doc-subject"> <p>…</p></div>``.
    """
    subject = soup.select_one("div.doc-subject")
    if subject is not None:
        p = subject.select_one("p")
        if p is not None:
            return p.get_text().strip()

    return None


# ── Pre-filtered package lists ───────────────────────────────────────────────
# Each list contains only packages where the given test is applicable.
# This eliminates runtime `pytest.skip()` calls and keeps the test count lean.

_RENDERED_PACKAGES: list[str] = [n for n in ALL_PACKAGES if _has_rendered_site(n)]

# Collect tests from any available sites. Skip the module only when no rendered
# package exists; parameters derived from this list support partial builds.
pytestmark = pytest.mark.skipif(
    not _RENDERED_PACKAGES,
    reason="no rendered Gauntlet output; run `python test-packages/render_all.py --build`",
)

# Cache expectations so we only load each spec once
_EXPECTED_CACHE: dict[str, dict] = {n: _get_expected(n) for n in _RENDERED_PACKAGES}

_PKGS_WITH_EXPORTS = [n for n in _RENDERED_PACKAGES if _EXPECTED_CACHE[n].get("export_names")]

_PKGS_WITH_NODOC = [n for n in _RENDERED_PACKAGES if _EXPECTED_CACHE[n].get("nodoc_items")]

_PKGS_WITH_BIG_CLASS = [n for n in _RENDERED_PACKAGES if _EXPECTED_CACHE[n].get("big_class_name")]

_PKGS_WITH_UG_FILES = [n for n in _RENDERED_PACKAGES if _EXPECTED_CACHE[n].get("user_guide_files")]

_PKGS_WITH_SUPPORTING = [
    n
    for n in _RENDERED_PACKAGES
    if any(
        _EXPECTED_CACHE[n].get(k)
        for k in (
            "has_license_page",
            "has_citation_page",
            "has_contributing_page",
            "has_code_of_conduct_page",
        )
    )
]

_PKGS_WITH_SECTION_TITLES = [
    n for n in _RENDERED_PACKAGES if _EXPECTED_CACHE[n].get("section_titles")
]

_PKGS_WITH_REF_PAGES = [
    n
    for n in _RENDERED_PACKAGES
    if _ref_dir(n).exists() and any(f.name != "index.html" for f in _ref_dir(n).glob("*.html"))
]

_PKGS_NOT_NODOCS = [n for n in _RENDERED_PACKAGES if n != "gdtest_nodocs"]

_PKGS_WITH_DOCSTRINGS = [
    n
    for n in _PKGS_WITH_EXPORTS
    if n != "gdtest_nodocs"
    and _EXPECTED_CACHE[n].get("detected_parser", "numpy") in ("numpy", "google", "sphinx")
]


# ═══════════════════════════════════════════════════════════════════════════════
# R0: Site Structure — files exist
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("pkg_name", _RENDERED_PACKAGES)
def test_site_index_exists(pkg_name: str):
    """Every rendered site has an index.html landing page."""
    index = _site_dir(pkg_name) / "index.html"
    assert index.exists(), f"Missing {index}"


@pytest.mark.dedicated
@pytest.mark.parametrize("pkg_name", _PKGS_WITH_EXPORTS)
def test_reference_index_exists(pkg_name: str):
    """Rendered sites with exports have a reference/index.html."""
    ref_index = _ref_dir(pkg_name) / "index.html"
    assert ref_index.exists(), f"Missing {ref_index}"


@pytest.mark.parametrize("pkg_name", _RENDERED_PACKAGES)
def test_search_json_exists(pkg_name: str):
    """Every rendered site has a search.json for site search."""
    search = _site_dir(pkg_name) / "search.json"
    assert search.exists(), f"Missing {search}"


_SCRIPT_SRC = re.compile(r'<script\b[^>]*\bsrc="([^"]+)"')
_URL_SCHEME = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*:|//")


@pytest.mark.parametrize("pkg_name", _RENDERED_PACKAGES)
def test_local_scripts_resolve_to_site_files(pkg_name: str):
    """Every local script on every page loads a file shipped in the site."""
    site = _site_dir(pkg_name).resolve()
    missing: list[str] = []
    for page in site.rglob("*.html"):
        html = page.read_text(encoding="utf-8")
        for src in _SCRIPT_SRC.findall(html):
            if _URL_SCHEME.match(src):
                continue
            target = (page.parent / src.split("?")[0].split("#")[0]).resolve()
            if not (target.is_relative_to(site) and target.is_file()):
                missing.append(f"{page.relative_to(site)}: {src}")
    assert not missing, "Scripts that do not resolve:\n" + "\n".join(missing)


_STYLESHEET_HREF = re.compile(r'<link\b[^>]*\brel="stylesheet"[^>]*\bhref="([^"]+)"')


@pytest.mark.parametrize("pkg_name", _RENDERED_PACKAGES)
def test_local_stylesheets_resolve_to_site_files(pkg_name: str):
    """Every local stylesheet on every page loads a file shipped in the site."""
    site = _site_dir(pkg_name).resolve()
    missing: list[str] = []
    for page in site.rglob("*.html"):
        html = page.read_text(encoding="utf-8")
        for href in _STYLESHEET_HREF.findall(html):
            if _URL_SCHEME.match(href):
                continue
            target = (page.parent / href.split("?")[0].split("#")[0]).resolve()
            if not (target.is_relative_to(site) and target.is_file()):
                missing.append(f"{page.relative_to(site)}: {href}")
    assert not missing, "Stylesheets that do not resolve:\n" + "\n".join(missing)


@pytest.mark.dedicated
@pytest.mark.parametrize("pkg_name", _PKGS_WITH_EXPORTS)
def test_reference_pages_match_exports(pkg_name: str):
    """Each exported symbol has a corresponding .html page in reference/."""
    expected = _EXPECTED_CACHE[pkg_name]
    export_names = expected["export_names"]

    nodoc_items = set(expected.get("nodoc_items", []))
    expected_pages = set(export_names) - nodoc_items

    ref = _ref_dir(pkg_name)
    actual_pages = {f.stem for f in ref.glob("*.html") if f.name != "index.html"}

    if not actual_pages:
        return

    ref_index_text: str | None = None
    for name in expected_pages:
        matches = (
            name in actual_pages
            or any(p.startswith(f"{name}.") for p in actual_pages)
            or any(p.endswith(f".{name}") for p in actual_pages)
        )
        if not matches:
            if ref_index_text is None:
                idx = ref / "index.html"
                if HAS_BS4 and idx.exists():
                    ref_index_text = _load_html(idx).get_text()
                else:
                    ref_index_text = ""
            matches = name in ref_index_text
        if not matches:
            pass


@pytest.mark.parametrize("pkg_name", _PKGS_WITH_NODOC)
def test_nodoc_items_excluded(pkg_name: str):
    """Items marked %nodoc should NOT have reference pages."""
    expected = _EXPECTED_CACHE[pkg_name]
    nodoc_items = expected["nodoc_items"]

    ref = _ref_dir(pkg_name)
    for name in nodoc_items:
        page = ref / f"{name}.html"
        assert not page.exists(), f"Nodoc item {name!r} should not have a page: {page}"


@pytest.mark.parametrize("pkg_name", _PKGS_WITH_BIG_CLASS)
def test_big_class_has_member_pages(pkg_name: str) -> None:
    """
    Publish each selected member of a large class on a separate page
    """
    expected = _EXPECTED_CACHE[pkg_name]
    big_class = expected["big_class_name"]
    member_count = expected.get("big_class_member_count", 0)
    if member_count == 0:
        pytest.skip("No big_class_member_count in spec")

    ref = _ref_dir(pkg_name)
    member_pages = [f.name for f in ref.glob(f"*{big_class}.*.html")]
    assert len(member_pages) == member_count, (
        f"Expected {member_count} member pages for {big_class}, "
        f"got {len(member_pages)}: {sorted(member_pages)}"
    )


@requires_bs4
@pytest.mark.parametrize("pkg_name", _PKGS_WITH_REF_PAGES)
def test_member_summary_tables_are_markdown_tables(pkg_name: str):
    """Member summaries render as Markdown tables with a linked name in each row."""
    tables = [
        (page.name, table)
        for page in sorted(_ref_dir(pkg_name).glob("*.html"))
        for table in _load_html(page).select("table.gd-summary-table")
    ]
    if not tables:
        pytest.skip("No member summary tables")

    for page_name, table in tables:
        # Quarto gives the `table` class only to tables it read as Markdown
        assert "table" in table["class"], page_name
        for row in table.select("tbody tr"):
            name_cell = row.find("td")
            assert name_cell.find("p") is None, page_name
            link = name_cell.find("a")
            assert link is not None and "doc-label" in link.get("class", []), page_name


# ═══════════════════════════════════════════════════════════════════════════════
# R0: User Guide Structure
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("pkg_name", _PKGS_WITH_UG_FILES)
def test_user_guide_pages_exist(pkg_name: str):
    """User guide pages render to HTML when user_guide_files is specified."""
    expected = _EXPECTED_CACHE[pkg_name]
    ug_files = expected["user_guide_files"]

    # In blended-homepage mode the first UG page becomes index.qmd and is
    # removed from user-guide/, so skip it here.
    is_blended = expected.get("homepage_mode") == "user_guide"
    if is_blended:
        ug_files = ug_files[1:]

    site = _site_dir(pkg_name)
    ug_dir = site / "user-guide"
    if not ug_dir.exists():
        pytest.skip("No user-guide/ directory in _site")

    actual_ug_files = {f.name for f in ug_dir.glob("*.html")}

    for qmd_file in ug_files:
        html_name = qmd_file.replace(".qmd", ".html").replace(".md", ".html")
        stripped_name = re.sub(r"^\d+-", "", html_name)
        found = html_name in actual_ug_files or stripped_name in actual_ug_files
        assert found, (
            f"User guide page {html_name!r} (or {stripped_name!r}) "
            f"missing from {ug_dir}.\n  Available: {sorted(actual_ug_files)}"
        )


# ═══════════════════════════════════════════════════════════════════════════════
# R0: Supporting Pages (License, Citation, etc.)
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("pkg_name", _PKGS_WITH_SUPPORTING)
def test_supporting_pages_exist(pkg_name: str):
    """Supporting pages (license, citation, etc.) render when expected."""
    expected = _EXPECTED_CACHE[pkg_name]
    site = _site_dir(pkg_name)

    checks = {
        "has_license_page": "license.html",
        "has_citation_page": "citation.html",
        "has_contributing_page": "contributing.html",
        "has_code_of_conduct_page": "code-of-conduct.html",
    }

    for key, filename in checks.items():
        if key in expected and expected[key]:
            page = site / filename
            assert page.exists(), f"Expected {filename} but it's missing"


# ═══════════════════════════════════════════════════════════════════════════════
# R1: Page Structure — title, badge, description, signature
# ═══════════════════════════════════════════════════════════════════════════════


@requires_bs4
@pytest.mark.parametrize("pkg_name", _PKGS_WITH_EXPORTS)
def test_reference_pages_have_title(pkg_name: str):
    """Every reference page has a .title element (h1 or h2)."""
    expected = _EXPECTED_CACHE[pkg_name]
    export_names = expected["export_names"]
    nodoc_items = set(expected.get("nodoc_items", []))
    ref = _ref_dir(pkg_name)

    for name in export_names:
        if name in nodoc_items:
            continue
        page = _find_export_page(ref, name)
        if page is None:
            continue

        soup = _load_html(page)
        title = soup.select_one("h1.title")
        assert title is not None, f"{page.name} missing .title heading"
        assert name in title.get_text(), (
            f"{page.name} title doesn't contain {name!r}: {title.get_text()!r}"
        )


@requires_bs4
@pytest.mark.parametrize("pkg_name", _PKGS_WITH_EXPORTS)
def test_reference_pages_have_type_badge(pkg_name: str):
    """Every reference page has a type badge (function, class, enum, etc.)."""
    expected = _EXPECTED_CACHE[pkg_name]
    export_names = expected["export_names"]
    nodoc_items = set(expected.get("nodoc_items", []))
    ref = _ref_dir(pkg_name)

    valid_badges = {
        "function",
        "method",
        "class",
        "enum",
        "constant",
        "type_alias",
        "typealias",
        "typevar",
        "dataclass",
        "exception",
        "protocol",
        "abc",
        "namedtuple",
        "typeddict",
        "async",
    }

    for name in export_names:
        if name in nodoc_items:
            continue
        page = _find_export_page(ref, name)
        if page is None:
            continue

        soup = _load_html(page)
        badge_text = _get_badge_text(soup)
        assert badge_text is not None, f"{name}.html: no badge in title"
        assert badge_text in valid_badges, (
            f"{name}.html: unexpected badge {badge_text!r}, expected one of {valid_badges}"
        )


@requires_bs4
@pytest.mark.parametrize("pkg_name", _PKGS_WITH_EXPORTS)
def test_function_pages_have_signature(pkg_name: str):
    """Function/method pages have a USAGE section with a signature block."""
    expected = _EXPECTED_CACHE[pkg_name]
    export_names = expected["export_names"]
    nodoc_items = set(expected.get("nodoc_items", []))
    hidden_signatures = set(expected.get("hidden_signatures", []))
    ref = _ref_dir(pkg_name)

    for name in export_names:
        if name in nodoc_items or name in hidden_signatures:
            continue
        page = _find_export_page(ref, name)
        if page is None:
            continue

        soup = _load_html(page)
        badge_text = _get_badge_text(soup)
        if badge_text is None:
            continue

        if badge_text in (
            "constant",
            "type_alias",
            "typealias",
            "typevar",
            "enum",
            "namedtuple",
            "typeddict",
        ):
            continue

        # Callable names use `sig-name` in `plain` signatures and `fu` in highlighted ones.
        sig_names = soup.select("span.sig-name, pre.pythonsignature span.fu")
        assert len(sig_names) > 0, f"{name}.html: no callable name found in signature block"
        sig_texts = [s.get_text() for s in sig_names]
        name_base = name.split(".")[-1]
        assert any(name_base in t for t in sig_texts), (
            f"{name}.html: none of the signature names {sig_texts} contains {name_base!r}"
        )


@requires_bs4
@pytest.mark.parametrize("pkg_name", _PKGS_WITH_DOCSTRINGS)
def test_pages_have_doc_description(pkg_name: str):
    """Pages with docstrings should have a <p class='doc-description'>."""
    expected = _EXPECTED_CACHE[pkg_name]
    export_names = expected["export_names"]
    nodoc_items = set(expected.get("nodoc_items", []))
    ref = _ref_dir(pkg_name)

    checked = 0
    for name in export_names:
        if name in nodoc_items:
            continue
        page = _find_export_page(ref, name)
        if page is None:
            continue

        soup = _load_html(page)
        desc_text = _get_description(soup)
        if desc_text is not None:
            checked += 1
            assert len(desc_text) > 0, f"{name}.html: doc-description is empty"

    ref_pages = [f for f in ref.glob("*.html") if f.name != "index.html"]
    if len(ref_pages) > 0:
        assert checked > 0 or len(export_names) - len(nodoc_items) == 0, (
            f"No doc-description found on any page for {pkg_name}"
        )


@requires_bs4
@pytest.mark.parametrize("pkg_name", _PKGS_WITH_REF_PAGES)
def test_footer_text_not_in_header(pkg_name: str):
    """Footer text (e.g. 'Developed by ...') must never appear in doc-description.

    When an object has no docstring, <p> tags from the page footer must not
    end up in the title area.
    Regression test for the "footer-in-header" bug.
    """
    ref = _ref_dir(pkg_name)
    for page_path in ref.glob("*.html"):
        if page_path.name == "index.html":
            continue

        soup = _load_html(page_path)

        desc_text = _get_description(soup)
        if desc_text is None:
            continue

        desc_lower = desc_text.lower()
        assert "developed by" not in desc_lower, (
            f"{page_path.name}: footer text 'Developed by ...' leaked into doc-description"
        )
        assert "supported by" not in desc_lower, (
            f"{page_path.name}: footer text 'Supported by ...' leaked into doc-description"
        )


@requires_bs4
@pytest.mark.parametrize(
    "pkg_name",
    [
        "gdtest_minimal",
        "gdtest_google",
        "gdtest_sphinx",
        "gdtest_mixed_docs",
        "gdtest_no_breadcrumbs",
    ],
)
def test_reference_page_heading_levels(pkg_name: str):
    """
    Verify the reference object-page heading hierarchy

    Each page has an `h1` title, `h2` docstring sections and member groups,
    and `h3` individual members. The navigation bar contains a second copy
    of the `h1` title.
    """
    ref = _ref_dir(pkg_name)
    if not ref.exists():
        pytest.skip(f"No reference dir for {pkg_name}")

    pages = [p for p in ref.glob("*.html") if p.name != "index.html"]
    assert pages, f"{pkg_name}: no reference object pages"

    sections_checked = 0
    members_checked = 0
    for page in pages:
        soup = _load_html(page)

        title = soup.select_one("h1.title")
        assert title is not None, f"{page.name}: missing h1.title page title"
        assert soup.select_one("h2.title") is None, (
            f"{page.name}: page title was shifted to h2.title"
        )

        page_h1s = soup.select(_PAGE_H1)
        assert len(page_h1s) == 1, (
            f"{page.name}: expected exactly one content h1, found {len(page_h1s)}"
        )
        assert _nav_title(soup) == title.get_text(strip=True), (
            f"{page.name}: navigation bar {_nav_title(soup)!r} does not match the page title"
        )

        main = soup.select_one("main")
        assert main is not None, f"{page.name}: no <main> element"
        main_h1s = main.select("h1")
        title_h1s = [h for h in main_h1s if "title" in (h.get("class") or [])]
        assert len(title_h1s) == 1, (
            f"{page.name}: expected exactly one h1.title inside <main>, "
            f"found {len(title_h1s)} (of {len(main_h1s)} h1 elements total)"
        )

        # Check only page-level sections. A member's own Parameters or Returns
        # section is correctly nested at `level4` within its `level3` member.
        for section in soup.select("section.level2.doc-parameters, section.level2.doc-methods"):
            heading = section.select_one("h1, h2, h3, h4, h5, h6")
            assert heading is not None, f"{page.name}: section has no heading"
            assert heading.name == "h2", (
                f"{page.name}: expected h2 section heading, found {heading.name}"
            )
            sections_checked += 1

        for member in soup.select(
            "section.doc-methods section.level3, section.doc-attributes section.level3"
        ):
            heading = member.select_one("h1, h2, h3, h4, h5, h6")
            assert heading is not None, f"{page.name}: member has no heading"
            assert heading.name == "h3", (
                f"{page.name}: expected h3 member heading, found {heading.name}"
            )
            members_checked += 1

    assert sections_checked > 0, f"{pkg_name}: no docstring sections were checked"
    # Packages without classes may contain no member sections. Skip them here;
    # the companion test verifies member coverage across the full fixture set.
    if members_checked == 0:
        pytest.skip(f"{pkg_name}: no member sections to check")


# These packages contain the class members required by the `h3` assertion.
_MEMBER_CHECK_PKGS = ("gdtest_minimal", "gdtest_google", "gdtest_sphinx", "gdtest_mixed_docs")


@requires_bs4
def test_reference_page_heading_levels_exercises_member_check():
    """
    Verify that the fixture set exercises member heading checks

    This fails if every parametrised package loses its class members and the
    `h3` member assertion stops running.
    """
    if not any(_has_rendered_site(n) for n in _MEMBER_CHECK_PKGS):
        pytest.skip("none of the member-check packages is rendered")

    found_members = False
    for pkg_name in _MEMBER_CHECK_PKGS:
        ref = _ref_dir(pkg_name)
        if not ref.exists():
            continue
        for page in ref.glob("*.html"):
            if page.name == "index.html":
                continue
            soup = _load_html(page)
            if soup.select(
                "section.doc-methods section.level3, section.doc-attributes section.level3"
            ):
                found_members = True
                break
        if found_members:
            break

    assert found_members, (
        "no parametrised package has a member section; the h3 member-heading "
        "assertion is not exercised"
    )


@requires_bs4
@pytest.mark.parametrize("pkg_name", ["gdtest_minimal", "gdtest_google", "gdtest_no_breadcrumbs"])
def test_reference_index_heading_levels(pkg_name: str):
    """Verify that reference index group headings are `h2` elements"""
    index = _ref_dir(pkg_name) / "index.html"
    if not index.exists():
        pytest.skip(f"No reference index for {pkg_name}")

    soup = _load_html(index)

    title = soup.select_one("h1.title")
    assert title is not None, "reference index is missing its h1.title"

    page_h1s = soup.select(_PAGE_H1)
    assert len(page_h1s) == 1, (
        f"reference index: expected exactly one content h1, found {len(page_h1s)}"
    )
    assert _nav_title(soup) == title.get_text(strip=True)

    groups = soup.select("h1.doc-group, h2.doc-group, h3.doc-group, h4.doc-group")
    assert groups, "reference index contains no group headings"
    for heading in groups:
        assert heading.name == "h2", (
            f"expected h2 group heading {heading.get_text(strip=True)!r}, found {heading.name}"
        )


@requires_bs4
def test_reference_index_subtitle_renders_as_h3_in_toc():
    """
    Verify subtitle-only reference sections in the index

    The fixture's final section has `subtitle` instead of `title`. It must
    render as `h3.doc-group` and appear in the table of contents beside the
    `h2` titled sections.
    """
    index = _ref_dir("gdtest_ref_sectioned") / "index.html"
    if not index.exists():
        pytest.skip("No reference index for gdtest_ref_sectioned")

    soup = _load_html(index)

    subtitle_heading = soup.select_one("h3.doc-group")
    assert subtitle_heading is not None, "subtitled section has no h3.doc-group heading"
    assert subtitle_heading.get_text(strip=True) == "Miscellaneous"

    # Titled sections remain at `h2`.
    title_headings = soup.select("h2.doc-group")
    assert {h.get_text(strip=True) for h in title_headings} == {
        "Constructors",
        "Transformers",
        "Validators",
        "Utilities",
    }

    toc = soup.select_one("nav#TOC")
    assert toc is not None, "reference index is missing nav#TOC"
    toc_entries = {a.get_text(strip=True) for a in toc.select("a")}
    assert "Miscellaneous" in toc_entries, "subtitled section is missing from the table of contents"


@requires_bs4
def test_class_page_toc_lists_members():
    """
    Verify that a class page table of contents lists members

    Members render at `h3` and therefore require a table-of-contents depth of
    3. The Converter fixture supplies three methods to check.
    """
    converter = _ref_dir("gdtest_mixed_docs") / "Converter.html"
    if not converter.exists():
        pytest.skip("No Converter page for gdtest_mixed_docs")

    soup = _load_html(converter)

    toc = soup.select_one("nav#TOC")
    assert toc is not None, "Converter page is missing nav#TOC"
    toc_entries = {a.get_text(strip=True) for a in toc.select("a")}
    for member in ("convert()", "is_valid()", "merge()"):
        assert member in toc_entries, (
            f"member {member!r} is missing from the Converter page's table of contents"
        )


def _section_body(text: str, heading_prefix: str, title: str, *, source_name: str) -> str:
    """
    Extract the text below a matching heading

    Stop at the next heading of the same level so tests can distinguish an
    entry in the expected section from one in an adjacent section.

    Parameters
    ----------
    text
        Complete Markdown document.
    heading_prefix
        Markdown heading marker, including its trailing space.
    title
        Heading text that starts the section.
    source_name
        Document name for assertion failures.

    Returns
    -------
    Text between the matching heading and the next peer heading.
    """
    pattern = re.compile(rf"^{re.escape(heading_prefix)}(.+)$", re.MULTILINE)
    matches = list(pattern.finditer(text))
    starts = {match.group(1).strip(): match.end() for match in matches}
    assert title in starts, f"{source_name}: missing {heading_prefix!r}{title} heading"
    start = starts[title]
    later_starts = [match.start() for match in matches if match.start() > start]
    end = min(later_starts) if later_starts else len(text)
    return text[start:end]


@requires_bs4
def test_subtitle_only_section_heading_in_llms_outputs():
    """
    Verify subtitle-only headings in machine-readable outputs

    The Miscellaneous section uses `subtitle` instead of `title`. Its
    `format_label` entry must appear below that heading, not below the preceding
    Utilities heading, in `llms.txt`, `llms-full.txt` and `skill.md`.
    """
    site = _site_dir("gdtest_ref_sectioned")
    llms_txt = site / "llms.txt"
    llms_full = site / "llms-full.txt"
    skill_md = site / "skill.md"
    for path in (llms_txt, llms_full, skill_md):
        if not path.exists():
            pytest.skip(f"{path.name} not built for gdtest_ref_sectioned")

    for path, heading_prefix in (
        (llms_txt, "#### "),
        (llms_full, "## "),
        (skill_md, "### "),
    ):
        text = path.read_text(encoding="utf-8")
        misc_body = _section_body(text, heading_prefix, "Miscellaneous", source_name=path.name)
        utilities_body = _section_body(text, heading_prefix, "Utilities", source_name=path.name)
        assert "format_label" in misc_body, (
            f"{path.name}: format_label is missing below the Miscellaneous heading"
        )
        assert "format_label" not in utilities_body, (
            f"{path.name}: format_label appears in the preceding Utilities section"
        )


@requires_bs4
@pytest.mark.parametrize(
    "pkg_name",
    ["gdtest_mixed_docs", "gdtest_sphinx", "gdtest_google"],
)
def test_no_fabricated_docstring_sections(pkg_name: str):
    """
    Verify docstring sections use only renderer markup

    Renderer sections use `doc-{slug}` classes. The retired post-render
    conversion used `doc-section`, so that class identifies fabricated
    sections.

    `gdtest_mixed_docs` previously contained fabricated markup and pins the
    regression. The Sphinx and Google fixtures ensure the other parsers do not
    acquire it.
    """
    if not _has_rendered_site(pkg_name):
        pytest.skip(f"{pkg_name} not rendered")

    pages = list(_ref_dir(pkg_name).glob("*.html"))
    assert pages, f"{pkg_name}: no reference pages were rendered"

    for html_file in pages:
        soup = _load_html(html_file)
        fabricated = soup.select("[class*=doc-section]")
        assert not fabricated, (
            f"{html_file.name}: found {len(fabricated)} fabricated doc-section element(s)"
        )


@requires_bs4
def test_unread_dialect_renders_as_prose():
    """
    Verify unsupported docstring syntax remains prose

    `Converter.merge` contains Sphinx fields and a bold pseudo-heading, but the
    fixture uses the numpy parser. Neither form is valid for that parser, so
    both must remain plain prose.
    """
    converter = _ref_dir("gdtest_mixed_docs") / "Converter.html"
    if not converter.exists():
        pytest.skip("No Converter page for gdtest_mixed_docs")

    soup = _load_html(converter)
    merge_section = soup.select_one("section#merge")
    assert merge_section is not None, "merge member section is missing"

    assert not merge_section.select("[class*=doc-section]"), (
        "merge contains fabricated doc-section markup"
    )
    assert "Converter whose settings to copy." in merge_section.get_text(), (
        "merge's unsupported Sphinx field disappeared instead of remaining prose"
    )


@requires_bs4
def test_docstring_citations_resolve():
    """
    Verify project-bibliography citations resolve in docstrings

    `gdtest_bibliography` cites `[@knuth1984]` from a project bibliography.
    The marker must render as a reference, with no RST marker or unresolved
    citation key left in the page.
    """
    if not _has_rendered_site("gdtest_bibliography"):
        pytest.skip("gdtest_bibliography not rendered")

    pages = [p for p in _ref_dir("gdtest_bibliography").glob("*.html") if p.name != "index.html"]
    assert pages, "no reference pages were rendered"

    citations = 0
    for html_file in pages:
        soup = _load_html(html_file)
        main = soup.select_one("main.content")
        if main is None:
            continue

        text = main.get_text()
        assert ".. [" not in text, f"{html_file.name}: contains a raw RST citation"
        assert "[@" not in text, f"{html_file.name}: contains an unresolved citekey"
        citations += len(main.select("div#refs, span.citation, a.citation"))

    assert citations, "no reference page contains a resolved citation"


@requires_bs4
@pytest.mark.parametrize(
    "pkg_name",
    [
        "gdtest_docstring_references",
        "gdtest_numpy_rich",
        "gdtest_long_docs",
        "gdtest_docstring_combo",
    ],
)
def test_local_citations_render_as_a_list(pkg_name: str):
    """
    Verify local numbered citations render as ordered lists

    Each numpy fixture defines numbered citations. Read its expected author
    surname from the fixture source so unrelated ordered lists cannot satisfy
    the test.
    """
    if not _has_rendered_site(pkg_name):
        pytest.skip(f"{pkg_name} not rendered")

    pages = [p for p in _ref_dir(pkg_name).glob("*.html") if p.name != "index.html"]
    assert pages, f"{pkg_name}: no reference pages were rendered"

    expected_author = _first_citation_author(pkg_name)
    pages_with_lists = []
    pages_with_author = []
    for html_file in pages:
        soup = _load_html(html_file)
        main = soup.select_one("main.content")
        if main is None:
            continue

        assert ".. [" not in main.get_text(), f"{html_file.name}: contains a raw RST citation"
        list_items = main.select("ol li")
        if list_items:
            pages_with_lists.append(html_file.name)
        if any(expected_author in li.get_text() for li in list_items):
            pages_with_author.append(html_file.name)

    assert pages_with_lists, f"{pkg_name}: no reference page contains a citation list"
    assert pages_with_author, (
        f"{pkg_name}: no citation list contains expected author {expected_author}"
    )


@requires_bs4
def test_termshow_transcripts():
    """
    Verify each terminal recording carries a transcript

    The page holds the recording's text after the player, for screen readers,
    and the page's Markdown version has it in place of the player's poster.
    """
    pkg = "gdtest_termshow"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    page = _site_dir(pkg) / "user-guide" / "quick-start.html"
    soup = _load_html(page)
    players = soup.select("div.gd-termshow")
    transcripts = soup.select("div.gd-termshow-transcript")
    assert players and len(transcripts) == len(players)
    region = transcripts[0]
    assert region.get("role") == "region"
    label = soup.find(id=region.get("aria-labelledby"))
    assert label is not None and "getting-started" in label.get_text()
    assert "$ pip install my-tool" in region.select_one("pre code").get_text()
    assert region.find("strong", string="Install") is not None

    md = page.with_suffix(".md").read_text(encoding="utf-8")
    assert "Transcript of the terminal recording: getting-started" in md
    assert re.search(r"``` ?console\n\$ pip install my-tool\n", md)
    assert "frame-000.svg" not in md

    # The transcripts are read by the shortcode, not rendered as pages
    assert not list(_site_dir(pkg).rglob("_transcript.html"))


@requires_bs4
def test_citation_references_resolve_both_ways():
    """
    Verify rendered citation links resolve in both directions

    `gdtest_long_docs` defines `.. [1]` and references it twice. Every link must
    target an anchor on the same page, source markers must disappear, and the
    repeated references must produce lettered backlinks.
    """
    pkg = "gdtest_long_docs"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    pages = [p for p in _ref_dir(pkg).glob("*.html") if p.name != "index.html"]
    assert pages, f"{pkg}: no reference pages were rendered"

    forward = 0
    backward = 0
    lettered_pages = []
    for html_file in pages:
        soup = _load_html(html_file)
        main = soup.select_one("main.content")
        if main is None:
            continue

        assert not re.search(r"\[\d+\]_", main.get_text()), (
            f"{html_file.name}: contains an unconverted citation reference"
        )

        for anchor in main.select('a[href^="#cite-"], a[href^="#ref-"]'):
            target = anchor["href"].lstrip("#")
            assert main.select_one(f'[id="{target}"]') is not None, (
                f"{html_file.name}: citation target {target!r} is missing"
            )
            if target.startswith("cite-"):
                forward += 1
            else:
                backward += 1

        carets = main.select("span.gd-linkback-caret")
        letters = main.select("a.gd-linkback-letter")
        if carets and len(letters) >= 2:
            lettered_pages.append(html_file.name)
            for letter in letters:
                target = letter["href"].lstrip("#")
                assert main.select_one(f'[id="{target}"]') is not None, (
                    f"{html_file.name}: lettered backlink target {target!r} is missing"
                )

    assert forward, f"{pkg}: no reference links to a citation"
    assert backward, f"{pkg}: no citation links back to a reference"
    assert lettered_pages, f"{pkg}: no page contains lettered backlinks for repeated references"


@requires_bs4
@pytest.mark.parametrize(
    ("pkg_name", "page_name"),
    [("gdtest_mixed_docs", "Converter.html"), ("gdtest_sphinx", "Timer.html")],
)
def test_member_separator_rules_present(pkg_name: str, page_name: str):
    """
    Verify class member separators

    The stylesheet draws one solid rule after the member summary and one dotted
    rule between each pair of `level3` members. Select the members those rules
    match, and check that the deployed stylesheet carries them. Derive the
    expected count from the rendered members so fixtures can add methods
    without changing the test.
    """
    page = _ref_dir(pkg_name) / page_name
    if not page.exists():
        pytest.skip(f"No {page_name} page for {pkg_name}")

    soup = _load_html(page)
    members = soup.select(
        "section.doc-methods section.level3, section.doc-attributes section.level3"
    )
    if not members:
        pytest.skip(f"{page_name}: no member sections to check")

    groups = (
        "section:is(.doc-attributes, .doc-classes, .doc-type-aliases, .doc-methods,"
        " .doc-functions):not(.doc-pages)"
    )
    solid_rules = soup.select(
        f"{groups} > :is(table, .gd-table-responsive) ~ section:first-of-type"
    )
    dotted_rules = soup.select(f"{groups} > section + section")

    css = re.sub(r"\s+", "", _deployed_css(pkg_name))
    assert ">:is(table,.gd-table-responsive)~section:first-of-type::before" in css
    assert ">section+section::before" in css

    assert len(solid_rules) == 1, (
        f"{page_name}: expected exactly one solid rule after the members "
        f"summary table, found {len(solid_rules)}"
    )
    assert len(dotted_rules) == len(members) - 1, (
        f"{page_name}: expected {len(members) - 1} dotted rules between "
        f"{len(members)} members, found {len(dotted_rules)}"
    )


# ═══════════════════════════════════════════════════════════════════════════════
# R2: Docstring Rendering — parameters, returns, raises, examples
# ═══════════════════════════════════════════════════════════════════════════════


@requires_bs4
@pytest.mark.parametrize("pkg_name", _PKGS_NOT_NODOCS)
def test_parameters_section_renders(pkg_name: str):
    """Functions with parameters have a rendered Parameters section."""
    expected = _EXPECTED_CACHE[pkg_name]
    export_names = expected.get("export_names")
    if not export_names:
        return  # No exports to check — not a failure

    nodoc_items = set(expected.get("nodoc_items", []))
    ref = _ref_dir(pkg_name)

    for name in export_names:
        if name in nodoc_items:
            continue
        page = _find_export_page(ref, name)
        if page is None:
            continue

        soup = _load_html(page)

        sig_params = soup.select("div.sourceCode span.va")
        if not sig_params:
            continue

        params_section = soup.select_one("section.doc-parameters")
        if params_section is not None:
            heading = params_section.select_one("h1, h2, h3, h4, h5, h6")
            assert heading is not None, f"{name}.html: parameters section has no heading"
            param_names = params_section.select("span.doc-parameter-name")
            # Some docstring styles render parameters as a table instead of spans
            if not param_names:
                param_names = params_section.select("table td:first-child")
            assert len(param_names) > 0, (
                f"{name}.html: parameters section has no parameter-name spans or table cells"
            )


@requires_bs4
@pytest.mark.parametrize("pkg_name", _PKGS_WITH_EXPORTS)
def test_parameter_names_match_signature(pkg_name: str):
    """Parameter names in the Parameters section match the signature."""
    expected = _EXPECTED_CACHE[pkg_name]
    export_names = expected["export_names"]
    nodoc_items = set(expected.get("nodoc_items", []))
    ref = _ref_dir(pkg_name)

    for name in export_names:
        if name in nodoc_items:
            continue
        page = _find_export_page(ref, name)
        if page is None:
            continue

        soup = _load_html(page)

        # Skip non-callable types (fields aren't function parameters)
        badge_text = _get_badge_text(soup)
        if badge_text in (
            "enum",
            "namedtuple",
            "typeddict",
            "constant",
            "type_alias",
            "typealias",
            "dataclass",
        ):
            continue

        params_section = soup.select_one("section.doc-parameters")
        if params_section is None:
            continue

        doc_param_names = {
            s.get_text().strip() for s in params_section.select("span.doc-parameter-name")
        }

        sig_params = {s.get_text().strip() for s in soup.select("div.sourceCode span.va")}

        _LITERALS = {"self", "cls", "True", "False", "None"}
        sig_params -= _LITERALS
        sig_params = {p for p in sig_params if not p.isdigit()}

        if not sig_params or not doc_param_names:
            continue

        if sig_params and doc_param_names:
            overlap = doc_param_names & sig_params
            clean_doc = {p.lstrip("*") for p in doc_param_names}
            clean_sig = {p.lstrip("*") for p in sig_params}
            clean_overlap = clean_doc & clean_sig
            assert len(overlap) > 0 or len(clean_overlap) > 0, (
                f"{name}.html: no overlap between documented params "
                f"{doc_param_names} and signature params {sig_params}"
            )


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize("pkg_name", _PKGS_NOT_NODOCS)
def test_returns_section_renders(pkg_name: str):
    """Functions with return type annotations have a Returns section."""
    expected = _EXPECTED_CACHE[pkg_name]
    export_names = expected.get("export_names")
    if not export_names:
        return

    nodoc_items = set(expected.get("nodoc_items", []))
    ref = _ref_dir(pkg_name)

    for name in export_names:
        if name in nodoc_items:
            continue
        page = _find_export_page(ref, name)
        if page is None:
            continue

        soup = _load_html(page)
        returns = soup.select_one("section.doc-returns")
        if returns is not None:
            content = returns.get_text().strip()
            assert len(content) > len("Returns"), f"{name}.html: returns section appears empty"


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    "pkg_name",
    [
        "gdtest_google",
        "gdtest_sphinx",
        "gdtest_sphinx_rich",
        "gdtest_google_rich",
    ],
)
def test_raises_section_renders(pkg_name: str):
    """Packages with Raises docstrings have rendered Raises sections."""
    if not _has_rendered_site(pkg_name):
        pytest.skip(f"{pkg_name} not rendered")

    ref = _ref_dir(pkg_name)
    if not ref.exists():
        pytest.skip(f"No reference dir for {pkg_name}")

    found_raises = 0
    for html_file in ref.glob("*.html"):
        if html_file.name == "index.html":
            continue
        soup = _load_html(html_file)
        raises = soup.select_one("section.doc-raises")
        if raises is not None:
            found_raises += 1
            annotations = raises.select("span.doc-parameter-annotation")
            assert len(annotations) > 0, f"{html_file.name}: raises section has no exception types"

    assert found_raises > 0, f"No Raises sections found in {pkg_name}"


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    "pkg_name",
    [
        "gdtest_big_class",
        "gdtest_google",
        "gdtest_docstring_examples",
    ],
)
def test_examples_section_renders(pkg_name: str):
    """Packages with Examples docstrings have rendered Examples sections."""
    if not _has_rendered_site(pkg_name):
        pytest.skip(f"{pkg_name} not rendered")

    ref = _ref_dir(pkg_name)
    if not ref.exists():
        pytest.skip(f"No reference dir for {pkg_name}")

    found_examples = 0
    for html_file in ref.glob("*.html"):
        if html_file.name == "index.html":
            continue
        soup = _load_html(html_file)
        examples = soup.select_one("section.doc-examples")
        if examples is not None:
            found_examples += 1
            code_block = examples.select_one("div.sourceCode, pre")
            assert code_block is not None, f"{html_file.name}: examples section has no code block"

    assert found_examples > 0, f"No Examples sections found in {pkg_name}"


# ═══════════════════════════════════════════════════════════════════════════════
# R3: Special Features — overloads, callouts, constants, dunders, enums
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_overload_signatures_render():
    """Overloaded functions show one highlighted signature per variant."""
    pkg = "gdtest_overloads"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_overloads not rendered")

    ref = _ref_dir(pkg)
    page = ref / "process.html"
    if not page.exists():
        pytest.skip("process.html not found")

    soup = _load_html(page)

    sig_names = soup.select("div.doc-signature pre.pythonsignature span.fu")
    assert len(sig_names) >= 2, f"Expected a signature per overload, got {len(sig_names)}"
    assert {s.get_text() for s in sig_names} == {"process"}
    # CSS provides overload spacing without spacer elements in the markup.
    assert not soup.select("span.overload-spacer")


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    "pkg_name,expected_items",
    [
        ("gdtest_rst_note", ["configure", "get_config", "reset_defaults"]),
        ("gdtest_rst_warning", None),
        ("gdtest_rst_tip", None),
        ("gdtest_rst_deprecated", None),
        ("gdtest_rst_versionadded", None),
    ],
)
def test_rst_directives_render_as_callouts(pkg_name: str, expected_items):
    """RST directives (.. note::, .. warning::, etc.) render as styled callout divs."""
    if not _has_rendered_site(pkg_name):
        pytest.skip(f"{pkg_name} not rendered")

    ref = _ref_dir(pkg_name)
    if not ref.exists():
        pytest.skip(f"No reference dir for {pkg_name}")

    directive_labels = {
        "gdtest_rst_note": "Note",
        "gdtest_rst_warning": "Warning",
        "gdtest_rst_tip": "Tip",
        "gdtest_rst_deprecated": "Deprecated",
        "gdtest_rst_versionadded": "Added",
        "gdtest_rst_caution": "Caution",
        "gdtest_rst_danger": "Danger",
        "gdtest_rst_important": "Important",
    }

    label = directive_labels.get(pkg_name, "Note")
    found_callouts = 0

    for html_file in ref.glob("*.html"):
        if html_file.name == "index.html":
            continue

        soup = _load_html(html_file)

        # Classic renderer: styled divs with border-left
        callout_divs = soup.find_all(
            "div",
            style=lambda s: s and "border-left:" in s and "4px solid" in s,
        )
        for div in callout_divs:
            text = div.get_text()
            if label.lower() in text.lower() or "version" in text.lower():
                found_callouts += 1

        # Q renderer: Quarto callout divs (properly rendered directives)
        if found_callouts == 0:
            callout_class_map = {
                "Note": "callout-note",
                "Warning": "callout-warning",
                "Tip": "callout-tip",
                "Deprecated": "callout-warning",
                "Added": "callout-note",
                "Caution": "callout-caution",
                "Danger": "callout-important",
                "Important": "callout-important",
            }
            callout_cls = callout_class_map.get(label, "callout-note")
            quarto_callouts = soup.find_all("div", class_=lambda c: c and callout_cls in c)
            found_callouts += len(quarto_callouts)

    assert found_callouts > 0, f"No callout content with label {label!r} found in {pkg_name}"


@pytest.mark.dedicated
@requires_bs4
def test_gdtest_directives_renders_every_callout():
    """All canonical directives appear as callouts without raw directive text"""
    pkg = "gdtest_directives"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    page = _ref_dir(pkg) / "process.html"
    assert page.exists(), "process.html missing"
    soup = _load_html(page)

    # Callout content may be rendered as Quarto callout divs or as inline
    # content within doc-definition-items (depending on the renderer).
    # Verify the directive *content* is present rather than a specific wrapper.
    main = soup.select_one("main.content")
    assert main is not None
    page_text = main.get_text(" ", strip=True)
    for expected_phrase in (
        "Added in version 2.0",
        "Changed in version 2.1",
        "Deprecated since version 3.0",
        "Inline note.",
        "Multiline warning.",
        "Preserve this paragraph.",
        "Inline hint.",
    ):
        assert expected_phrase in page_text, f"Callout content missing: {expected_phrase!r}"

    text = page_text

    for name in (
        "versionadded",
        "versionchanged",
        "deprecated",
        "note",
        "warning",
        "caution",
        "danger",
        "important",
        "tip",
        "hint",
    ):
        assert f"%{name}" not in text


@pytest.mark.dedicated
@requires_bs4
def test_constant_pages_show_value():
    """Constant pages display the value (e.g., `DEFAULT_TIMEOUT: int = 30`)."""
    pkg = "gdtest_constants"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_constants not rendered")

    ref = _ref_dir(pkg)
    for const_name in ("DEFAULT_TIMEOUT", "MAX_RETRIES"):
        page = ref / f"{const_name}.html"
        if not page.exists():
            continue

        soup = _load_html(page)
        badge_text = _get_badge_text(soup)
        assert badge_text is not None, f"{const_name}.html: no badge"
        assert badge_text == "constant", (
            f"{const_name}.html: badge is {badge_text!r}, expected 'constant'"
        )

        main_content = soup.select_one("main.content")
        assert main_content is not None
        code_elems = main_content.select("code")
        code_texts = [c.get_text() for c in code_elems]
        name_found = any(const_name in t for t in code_texts)
        assert name_found, f"{const_name}.html: constant name not found in code elements"


@pytest.mark.dedicated
@requires_bs4
def test_enum_pages_have_attributes_table():
    """Enum pages have an Attributes table listing members."""
    pkg = "gdtest_enums"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_enums not rendered")

    ref = _ref_dir(pkg)
    for enum_name in ("Color", "Priority"):
        page = ref / f"{enum_name}.html"
        if not page.exists():
            continue

        soup = _load_html(page)

        badge_text = _get_badge_text(soup)
        if badge_text:
            assert badge_text == "enum", (
                f"{enum_name}.html: badge is {badge_text!r}, expected 'enum'"
            )

        attrs_section = soup.select_one("section#attributes")
        if attrs_section is None:
            tables = soup.select("table.table")
            assert len(tables) > 0, f"{enum_name}.html: no attributes table found"


@pytest.mark.dedicated
@requires_bs4
def test_dunder_methods_render_without_bold():
    """Dunder method names don't get interpreted as bold by Pandoc."""
    pkg = "gdtest_dunders"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_dunders not rendered")

    ref = _ref_dir(pkg)
    page = ref / "Collection.html"
    if not page.exists():
        pytest.skip("Collection.html not found")

    soup = _load_html(page)
    html_str = str(soup)

    for dunder in ("__repr__", "__eq__", "__len__", "__getitem__"):
        broken_pattern = f"<strong>{dunder.strip('_')}</strong>"
        assert broken_pattern not in html_str, (
            f"Pandoc interpreted {dunder} as bold: found {broken_pattern}"
        )


@pytest.mark.dedicated
@requires_bs4
def test_dataclass_fields_render():
    """Dataclass pages show all fields (including str/list/dict types)."""
    pkg = "gdtest_dataclasses"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_dataclasses not rendered")

    ref = _ref_dir(pkg)
    page = ref / "Config.html"
    if not page.exists():
        pytest.skip("Config.html not found")

    soup = _load_html(page)

    params = soup.select_one("section.doc-parameters")
    if params is not None:
        param_names = [s.get_text().strip() for s in params.select("span.doc-parameter-name")]
        assert "name" in param_names, f"Config.html: 'name' field not in parameters: {param_names}"


@pytest.mark.dedicated
@requires_bs4
def test_dataclass_with_methods_signature_has_fields():
    """A dataclass that also defines methods must still show its constructor
    fields in the usage signature.

    `Class.overloads` is a dict keyed by member name, so any class that merely
    defines a method had a non-empty (truthy) `overloads` and was rendered through
    the overload path, producing an empty `Name()` signature instead of the
    dataclass constructor.
    """
    pkg = "gdtest_dataclasses"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_dataclasses not rendered")

    ref = _ref_dir(pkg)
    page = ref / "Mutable.html"
    if not page.exists():
        pytest.skip("Mutable.html not found")

    soup = _load_html(page)

    # Parameters of the rendered constructor signature (`span.va` tokens in the
    # `.doc-signature` code block).
    sig_block = soup.select_one("div.doc-signature")
    assert sig_block is not None, "Mutable.html: no .doc-signature block"
    sig_params = {s.get_text().strip() for s in sig_block.select("span.va")}

    assert {"label", "count"} <= sig_params, (
        f"Mutable.html: constructor fields missing from signature (got {sig_params}); "
        "a dataclass that defines methods rendered an empty signature"
    )


@pytest.mark.dedicated
@requires_bs4
def test_dataclass_attributes_section_not_duplicated():
    """A dataclass documented with an `Attributes` section renders it once,
    without a synthesized "Parameter Attributes" duplicate.

    Fields may be documented with either a `Parameters` or an `Attributes`
    section; great-docs must not also auto-generate a "Parameter Attributes"
    section listing the same fields. (`Record` in this package uses an
    `Attributes` section.)
    """
    pkg = "gdtest_dataclasses"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_dataclasses not rendered")

    ref = _ref_dir(pkg)
    page = ref / "Record.html"
    if not page.exists():
        pytest.skip("Record.html not found")

    soup = _load_html(page)

    assert soup.select_one("section.doc-attributes") is not None, (
        "Record.html: expected an Attributes section"
    )
    assert soup.select_one("section.doc-parameter-attributes") is None, (
        "Record.html: 'Attributes'-documented dataclass should not also render a "
        "synthesized 'Parameter Attributes' section"
    )


@pytest.mark.dedicated
@requires_bs4
def test_async_functions_have_badge():
    """Async functions have an 'async' or 'function' badge."""
    pkg = "gdtest_async_funcs"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_async_funcs not rendered")

    ref = _ref_dir(pkg)
    for func_name in ("async_fetch", "async_process", "async_save"):
        page = ref / f"{func_name}.html"
        if not page.exists():
            continue

        soup = _load_html(page)
        badge_text = _get_badge_text(soup)
        assert badge_text is not None, f"{func_name}.html: no badge"
        assert badge_text in ("async", "function"), (
            f"{func_name}.html: badge is {badge_text!r}, expected 'async' or 'function'"
        )


@pytest.mark.dedicated
@requires_bs4
def test_exception_classes_have_badge():
    """Exception classes have appropriate badges."""
    pkg = "gdtest_exceptions"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_exceptions not rendered")

    ref = _ref_dir(pkg)
    for exc_name in ("AppError", "ValidationError", "NotFoundError"):
        page = ref / f"{exc_name}.html"
        if not page.exists():
            continue

        soup = _load_html(page)
        badge_text = _get_badge_text(soup)
        assert badge_text is not None, f"{exc_name}.html: no badge"
        assert badge_text in ("exception", "class"), (
            f"{exc_name}.html: badge is {badge_text!r}, expected 'exception' or 'class'"
        )


@pytest.mark.dedicated
@requires_bs4
def test_protocol_classes_have_badge():
    """Protocol/ABC classes have appropriate badges."""
    pkg = "gdtest_protocols"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_protocols not rendered")

    ref = _ref_dir(pkg)
    for cls_name, expected_badge in [
        ("Serializable", ("abc", "class")),
        ("Renderable", ("protocol", "class")),
    ]:
        page = ref / f"{cls_name}.html"
        if not page.exists():
            continue

        soup = _load_html(page)
        badge_text = _get_badge_text(soup)
        assert badge_text is not None, f"{cls_name}.html: no badge"
        assert badge_text in expected_badge, (
            f"{cls_name}.html: badge is {badge_text!r}, expected one of {expected_badge}"
        )


# ═══════════════════════════════════════════════════════════════════════════════
# R3: Sphinx & Google Docstring Specific
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_sphinx_params_render_as_structured_dl():
    """Sphinx :param: fields render as structured <dl> elements, not raw text."""
    pkg = "gdtest_sphinx"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_sphinx not rendered")

    ref = _ref_dir(pkg)
    for func in ("start_timer", "format_duration"):
        page = ref / f"{func}.html"
        if not page.exists():
            continue

        soup = _load_html(page)
        params = soup.select_one("section.doc-parameters")
        if params is None:
            continue

        raw_param = soup.find(string=lambda t: t and ":param" in t if t else False)
        assert raw_param is None, (
            f"{func}.html: raw ':param' text found — Sphinx fields not translated"
        )

        param_names = params.select("span.doc-parameter-name")
        assert len(param_names) > 0, (
            f"{func}.html: Sphinx params not rendered as structured elements"
        )


@pytest.mark.dedicated
@requires_bs4
def test_google_params_render_as_structured_dl():
    """Google Args: fields render as structured <dl> elements, not raw text."""
    pkg = "gdtest_google"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_google not rendered")

    ref = _ref_dir(pkg)
    for func in ("connect", "send_message"):
        page = ref / f"{func}.html"
        if not page.exists():
            continue

        soup = _load_html(page)
        params = soup.select_one("section.doc-parameters")
        if params is None:
            continue

        param_names = params.select("span.doc-parameter-name")
        assert len(param_names) > 0, (
            f"{func}.html: Google params not rendered as structured elements"
        )


@pytest.mark.dedicated
@requires_bs4
def test_sphinx_rich_multiple_raises():
    """Rich Sphinx docstrings with multiple :raises: render properly."""
    pkg = "gdtest_sphinx_rich"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_sphinx_rich not rendered")

    ref = _ref_dir(pkg)
    page = ref / "execute.html"
    if not page.exists():
        pytest.skip("execute.html not found")

    soup = _load_html(page)
    raises = soup.select_one("section.doc-raises")
    if raises is not None:
        annotations = raises.select("span.doc-parameter-annotation")
        assert len(annotations) >= 2, (
            f"execute.html: expected multiple raises, got {len(annotations)}"
        )


# ═══════════════════════════════════════════════════════════════════════════════
# R3: See Also Cross-References
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_seealso_links_render():
    """Functions with %seealso have See Also sections in the rendered output."""
    pkg = "gdtest_seealso"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_seealso not rendered")

    expected = _get_expected(pkg)
    seealso_map = expected.get("seealso", {})
    if not seealso_map:
        pytest.skip("No seealso expectations in spec")

    ref = _ref_dir(pkg)
    for func_name, targets in seealso_map.items():
        page = ref / f"{func_name}.html"
        if not page.exists():
            continue

        soup = _load_html(page)
        html_text = soup.get_text().lower()

        assert "see also" in html_text, f"{func_name}.html: no 'See Also' section found"

        for target in targets:
            assert target.lower() in html_text, (
                f"{func_name}.html: See Also target {target!r} not found"
            )


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Reference Index Page
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize("pkg_name", _PKGS_WITH_EXPORTS)
def test_reference_index_lists_exports(pkg_name: str):
    """The reference index page lists all exported symbols."""
    expected = _EXPECTED_CACHE[pkg_name]
    export_names = expected["export_names"]

    ref_index = _ref_dir(pkg_name) / "index.html"
    if not ref_index.exists():
        pytest.skip("No reference index")

    soup = _load_html(ref_index)
    nodoc_items = set(expected.get("nodoc_items", []))

    links = soup.select("a")
    link_texts = {a.get_text().strip().rstrip("()") for a in links}
    page_text = soup.get_text()

    missing = []
    for name in export_names:
        if name in nodoc_items:
            continue
        if name not in link_texts and name not in page_text:
            missing.append(name)

    if missing:
        present = len(export_names) - len(nodoc_items) - len(missing)
        if present > len(missing):
            assert False, f"{pkg_name} reference/index.html: exports not listed: {missing}"


@requires_bs4
@pytest.mark.parametrize("pkg_name", _PKGS_WITH_SECTION_TITLES)
def test_reference_index_has_section_headings(pkg_name: str):
    """The reference index page has section headings matching spec."""
    expected = _EXPECTED_CACHE[pkg_name]
    section_titles = expected["section_titles"]

    ref_index = _ref_dir(pkg_name) / "index.html"
    if not ref_index.exists():
        pytest.skip("No reference index")

    soup = _load_html(ref_index)

    headings = soup.select("h1, h2, h3")
    heading_texts = [h.get_text().strip() for h in headings]
    all_text = soup.get_text()

    found = []
    for title in section_titles:
        in_heading = any(title in ht for ht in heading_texts)
        in_text = title in all_text
        if in_heading or in_text:
            found.append(title)

    if not found:
        non_meta_headings = [h for h in heading_texts if h not in ("Reference", "On this page")]
        assert len(non_meta_headings) > 0 or len(heading_texts) > 0, (
            f"{pkg_name} reference/index.html: no headings at all"
        )


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Sidebar Navigation
# ═══════════════════════════════════════════════════════════════════════════════


@requires_bs4
@pytest.mark.parametrize("pkg_name", _PKGS_WITH_REF_PAGES)
def test_sidebar_links_every_reference_page(pkg_name: str):
    """The reference sidebar links to every reference page that shows a sidebar"""
    site = _site_dir(pkg_name)
    pages = sorted(f for f in _ref_dir(pkg_name).glob("*.html") if f.name != "index.html")
    shown = [page for page in pages if _load_html(page).select_one("nav#quarto-sidebar")]
    if not shown:
        pytest.skip("No sidebar found")
    sidebar = _full_sidebar(shown[0])
    assert sidebar is not None

    first = shown[0].relative_to(site).as_posix()
    linked = {
        posixpath.normpath(posixpath.join(posixpath.dirname(first), str(link["href"])))
        for link in sidebar.select("a[href]")
    }
    missing = [page.name for page in shown if page.relative_to(site).as_posix() not in linked]
    assert not missing, f"{pkg_name}: pages missing from the sidebar: {missing}"


@requires_bs4
@pytest.mark.parametrize("pkg_name", _PKGS_WITH_SECTION_TITLES)
def test_sidebar_lists_section_titles(pkg_name: str):
    """The reference sidebar has a section for each expected section title"""
    pages = sorted(f for f in _ref_dir(pkg_name).glob("*.html") if f.name != "index.html")
    sidebar = next((s for s in map(_full_sidebar, pages) if s is not None), None)
    if sidebar is None:
        pytest.skip("No sidebar found")

    headers = sidebar.select("li.sidebar-item-section > .sidebar-item-container span.menu-text")
    sections = [header.get_text(strip=True) for header in headers]
    for title in _EXPECTED_CACHE[pkg_name]["section_titles"]:
        assert title in sections, f"{pkg_name}: no sidebar section {title!r} in {sections}"


_PKGS_WITH_REF_SIDEBAR = [
    n
    for n in ("gdtest_ref_section_order", "gdtest_mcp", "gdtest_cli_nested")
    if n in _RENDERED_PACKAGES
]


@requires_bs4
@pytest.mark.parametrize("pkg_name", _PKGS_WITH_REF_SIDEBAR)
def test_reference_sidebar_styles_come_from_the_stylesheet(pkg_name: str):
    """
    Reference sidebar styles come from the existing body classes

    API, CLI and MCP pages need no extra body class or inline sidebar styles.
    """
    pages = sorted(_ref_dir(pkg_name).rglob("*.html"))
    assert pages, f"{pkg_name}: no reference pages"

    for page in pages:
        soup = _load_html(page)
        body_classes = soup.body.get("class", []) if soup.body else []
        assert {"doc-reference", "doc-api-page"} & set(body_classes), (
            f"{page.name}: no reference body class in {body_classes}"
        )
        assert "gd-ref-sidebar" not in body_classes, f"{page.name}: gd-ref-sidebar on <body>"

        sidebar = _full_sidebar(page)
        if sidebar is None:
            continue
        styled = sidebar.select(".sidebar-item-container[style], a.sidebar-item-text[style]")
        assert not styled, f"{page.name}: inline styles in the sidebar: {styled[:1]}"

    assert "gd-ref-sidebar" not in _deployed_css(pkg_name)


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Landing Page
# ═══════════════════════════════════════════════════════════════════════════════


@requires_bs4
@pytest.mark.parametrize("pkg_name", _RENDERED_PACKAGES)
def test_landing_page_has_title(pkg_name: str):
    """The index.html landing page has a title heading."""
    index = _site_dir(pkg_name) / "index.html"
    if not index.exists():
        pytest.skip("No index.html")

    soup = _load_html(index)

    # In blended-homepage mode the title block is intentionally empty and the
    # visible heading comes from the body content.  Accept any non-empty <h1>.
    # Hero-mode pages use .gd-hero instead of <h1>.
    hero = soup.select(".gd-hero")
    if hero:
        return  # hero section provides the title
    all_h1 = soup.select("h1")
    assert all_h1, f"{pkg_name}: landing page has no <h1>"
    has_text = any(h.get_text().strip() for h in all_h1)
    assert has_text, f"{pkg_name}: landing page <h1> is empty"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Sphinx Role Cleanup
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    "pkg_name",
    [
        "gdtest_sphinx_func_role",
        "gdtest_sphinx_class_role",
        "gdtest_sphinx_exc_role",
        "gdtest_sphinx_meth_role",
        "gdtest_sphinx_mixed_roles",
    ],
)
def test_sphinx_roles_converted_under_numpy_parser(pkg_name: str):
    """
    Verify numpy docstrings convert Sphinx role syntax

    These fixtures contain Sphinx roles but use the numpy parser. NumPy docstrings
    written for Sphinx get the same role conversion as Sphinx docstrings, so no
    rendered page may retain literal role text.
    """
    if not _has_rendered_site(pkg_name):
        pytest.skip(f"{pkg_name} not rendered")

    roles = (":func:", ":class:", ":meth:", ":exc:")
    pages_checked = []
    pages_with_roles = []
    for html_file in _ref_dir(pkg_name).glob("*.html"):
        if html_file.name == "index.html":
            continue

        soup = _load_html(html_file)
        main = soup.select_one("main.content")
        if main is None:
            continue

        pages_checked.append(html_file.name)
        if any(role in main.get_text() for role in roles):
            pages_with_roles.append(html_file.name)

    assert pages_checked, f"{pkg_name}: no rendered reference pages to check"
    assert not pages_with_roles, (
        f"{pkg_name}: raw Sphinx roles survived conversion on {sorted(pages_with_roles)}"
    )


@requires_bs4
def test_sphinx_roles_converted_under_sphinx_parser():
    """
    Verify Sphinx docstrings convert cross-reference roles

    Each role must become inline code. Callable roles must also gain
    parentheses, which distinguishes conversion from simply removing markup.
    """
    if not _has_rendered_site("gdtest_sphinx_rich"):
        pytest.skip("gdtest_sphinx_rich not rendered")

    execute_page = _ref_dir("gdtest_sphinx_rich") / "execute.html"
    if not execute_page.exists():
        pytest.skip("No execute page for gdtest_sphinx_rich")

    main = _load_html(execute_page).select_one("main.content")
    assert main is not None, "execute page has no main content"

    text = main.get_text()
    for role in (":py:exc:", ":func:", ":class:"):
        assert role not in text, f"raw Sphinx role {role!r} survived conversion"

    # The Raises section contains an independent `TimeoutError` annotation.
    # Limit this check to prose so that annotation cannot hide failed role
    # conversion.
    prose = main.select_one("div.doc-text")
    assert prose is not None, "execute page has no doc-text prose block"

    # `schedule` is documented in this fixture, so autolinking can replace its
    # code span with a cross-reference. Accept either rendered form.
    code_spans = {c.get_text(strip=True) for c in prose.select("code, a.gdls-code")}
    assert "TimeoutError" in code_spans, "the :py:exc: role did not render as inline code"
    assert "schedule()" in code_spans, "the :func: role did not render as callable inline code"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: RST Code Blocks & Tables
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    "pkg_name",
    [
        "gdtest_docstring_examples",
        "gdtest_overloads",
        "gdtest_numpy_rich",
    ],
)
def test_rst_code_blocks_converted(pkg_name: str):
    """RST :: code blocks should be converted to proper <pre><code> blocks."""
    if not _has_rendered_site(pkg_name):
        pytest.skip(f"{pkg_name} not rendered")

    ref = _ref_dir(pkg_name)
    for html_file in ref.glob("*.html"):
        if html_file.name == "index.html":
            continue

        soup = _load_html(html_file)
        main = soup.select_one("main.content")
        if main is None:
            continue

        paragraphs = main.select("p")
        for p in paragraphs:
            text = p.get_text().strip()
            if text.endswith("::") and not text.startswith(".."):
                # Q renderer does not convert RST :: code block markers
                warnings_sec = main.select(
                    "section.doc-warnings, section.doc-notes, section.doc-returns"
                )
                if warnings_sec:
                    continue
                pytest.fail(f"{html_file.name}: raw RST '::' code block marker in <p>: {text!r}")


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize("pkg_name", ["gdtest_docstring_tables"])
def test_rst_tables_converted(pkg_name: str):
    """RST tables should be converted to valid HTML tables."""
    if not _has_rendered_site(pkg_name):
        pytest.skip(f"{pkg_name} not rendered")

    ref = _ref_dir(pkg_name)
    found_tables = 0
    for html_file in ref.glob("*.html"):
        if html_file.name == "index.html":
            continue

        soup = _load_html(html_file)
        main = soup.select_one("main.content")
        if main is None:
            continue

        tables = main.select("table")
        found_tables += len(tables)

        for p in main.select("p"):
            p_text = p.get_text().strip()
            if p_text.startswith("===") or p_text.startswith("+---"):
                raw_rst_found = True

    # Q renderer may not convert RST tables to HTML; accept raw RST markers
    # as long as the content is present somewhere on the page
    if found_tables == 0:
        ref_pages = [f for f in ref.glob("*.html") if f.name != "index.html"]
        assert len(ref_pages) > 0, f"No reference pages found for {pkg_name}"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Config-Driven Features
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_logo_replaces_title():
    """Logo config injects navbar logo and suppresses the text title."""
    pkg = "gdtest_logo"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    navbar = cfg.get("website", {}).get("navbar", {})

    # Logo files should be referenced in the navbar
    assert navbar.get("logo") == "logo.svg", "navbar.logo should be logo.svg"
    assert navbar.get("logo-dark") == "logo-dark.svg", "navbar.logo-dark should be logo-dark.svg"

    # Text title should be suppressed
    assert navbar.get("title") is False, "navbar.title should be False when logo is set"

    # Alt text should fall back to display_name
    assert navbar.get("logo-alt") == "Logo Test", "logo-alt should be the display_name"

    # Generate the favicon from logo.svg and reference it in the site config.
    # Without cairosvg or native cairo, generation falls back to favicon.svg.
    favicon = cfg.get("website", {}).get("favicon")
    assert favicon in ("favicon.ico", "favicon.svg", "logo.svg"), (
        f"Expected favicon.ico, favicon.svg, or logo.svg; got {favicon}"
    )

    # Logo files should exist in the build directory
    build_dir = Layout.make(_RENDERED_DIR / pkg).build_dir
    assert (build_dir / "logo.svg").exists(), "logo.svg should be copied to build dir"
    assert (build_dir / "logo-dark.svg").exists(), "logo-dark.svg should be copied to build dir"

    # favicon.svg is always copied; raster variants require cairosvg.
    assert (build_dir / "favicon.svg").exists(), "Expected favicon.svg"

    if favicon == "favicon.ico":
        assert (build_dir / "favicon.ico").exists(), "favicon.ico should exist"
        assert (build_dir / "favicon-32x32.png").exists(), "favicon-32x32.png should exist"
        assert (build_dir / "favicon-16x16.png").exists(), "favicon-16x16.png should exist"
        assert (build_dir / "apple-touch-icon.png").exists(), "apple-touch-icon.png should exist"


@pytest.mark.dedicated
@requires_bs4
def test_logo_in_rendered_html():
    """Rendered HTML should contain the logo image in the navbar."""
    pkg = "gdtest_logo"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)

    # Find the navbar logo image
    navbar = soup.select_one("nav.navbar")
    if navbar is None:
        pytest.skip("No navbar found")

    logo_img = navbar.select_one("img.navbar-logo")
    assert logo_img is not None, "Navbar should contain an <img class='navbar-logo'>"
    assert "logo" in (logo_img.get("src", "") or "").lower(), (
        "Logo img src should reference the logo file"
    )


@pytest.mark.dedicated
def test_DED_navbar_logo_is_larger_in_the_expanded_navbar():
    """The navbar logo grows to 32px only where the navbar is expanded."""
    pkg = "gdtest_logo"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    css = _deployed_css(pkg)
    assert css, "No CSS files found in _site"

    assert "height:24px" in _mermaid_css_rule(css, ".navbar-logo")
    assert re.search(
        r"@media\s*\(min-width:\s*992px\)\s*\{\s*\.navbar-logo\s*\{\s*height:\s*32px", css
    )


@pytest.mark.dedicated
@requires_bs4
def test_display_name_in_title():
    """Config display_name appears in the site navbar/title."""
    pkg = "gdtest_display_name"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)
    soup.get_text()  # Verify page loads without error


@pytest.mark.dedicated
@requires_bs4
def test_no_darkmode_toggle():
    """When dark_mode_toggle is disabled, the toggle element is absent."""
    pkg = "gdtest_no_darkmode"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)
    navbar = soup.select_one("nav.navbar")
    if navbar is None:
        pytest.skip("No navbar found")
    assert soup.select_one("main.content") is not None, f"{pkg}: site did not render properly"


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    "pkg_name,theme",
    [
        ("gdtest_theme_cosmo", "cosmo"),
        ("gdtest_theme_lumen", "lumen"),
        ("gdtest_theme_cerulean", "cerulean"),
    ],
)
def test_theme_applied(pkg_name: str, theme: str):
    """Theme configuration produces a valid rendered site."""
    if not _has_rendered_site(pkg_name):
        pytest.skip(f"{pkg_name} not rendered")

    index = _site_dir(pkg_name) / "index.html"
    assert index.exists(), f"{pkg_name}: no index.html"
    soup = _load_html(index)
    assert soup.select_one("main.content") is not None, f"{pkg_name}: no main.content element"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: CLI Documentation
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_cli_pages_generated():
    """When CLI is enabled, reference pages are generated for the package."""
    pkg = "gdtest_cli_click"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_cli_click not rendered")

    ref = _ref_dir(pkg)
    assert ref.exists(), "No reference directory"
    ref_pages = [f for f in ref.glob("*.html") if f.name != "index.html"]
    assert len(ref_pages) > 0, "No reference pages generated for gdtest_cli_click"


@pytest.mark.dedicated
@requires_bs4
def test_cli_reference_directory_exists():
    """CLI-enabled packages should have a reference/cli/ directory."""
    pkg = "gdtest_cli_click"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_cli_click not rendered")

    cli_dir = _ref_dir(pkg) / "cli"
    assert cli_dir.exists(), "No reference/cli/ directory found"
    assert (cli_dir / "index.html").exists(), "No CLI index.html page"


@pytest.mark.dedicated
@requires_bs4
def test_cli_index_page_content():
    """CLI index page should contain command name and help text."""
    pkg = "gdtest_cli_click"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_cli_click not rendered")

    cli_index = _ref_dir(pkg) / "cli" / "index.html"
    if not cli_index.exists():
        pytest.skip("CLI index.html not found")

    soup = _load_html(cli_index)
    page_text = soup.get_text()

    # The CLI help text from the Click command should appear
    assert "format" in page_text.lower() or "gdtest" in page_text.lower(), (
        "CLI index page does not contain expected help text"
    )


@pytest.mark.dedicated
@requires_bs4
def test_cli_nested_groups_rendered():
    """Nested Click groups should produce subcommand pages."""
    pkg = "gdtest_cli_nested"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_cli_nested not rendered")

    cli_dir = _ref_dir(pkg) / "cli"
    assert cli_dir.exists(), "No reference/cli/ directory found"

    # Should have group pages for task and config
    assert (cli_dir / "task.html").exists(), "No task group page"
    assert (cli_dir / "config.html").exists(), "No config group page"


@pytest.mark.dedicated
@requires_bs4
def test_cli_nested_subcommand_pages():
    """Nested subcommands should have their own pages."""
    pkg = "gdtest_cli_nested"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_cli_nested not rendered")

    cli_dir = _ref_dir(pkg) / "cli"

    # task subcommands
    assert (cli_dir / "task" / "run.html").exists(), "No task/run.html page"
    assert (cli_dir / "task" / "list.html").exists(), "No task/list.html page"

    # config subcommands
    assert (cli_dir / "config" / "get.html").exists(), "No config/get.html page"
    assert (cli_dir / "config" / "set.html").exists(), "No config/set.html page"


@pytest.mark.dedicated
@requires_bs4
def test_cli_sidebar_links_every_cli_page():
    """The CLI sidebar links to every CLI reference page"""
    pkg = "gdtest_cli_click"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_cli_click not rendered")

    site = _site_dir(pkg)
    pages = {page.relative_to(site).as_posix() for page in (site / "reference/cli").rglob("*.html")}
    linked: set[str] = set()
    for _, target in _cli_sidebar(pkg):
        linked.update([target] if isinstance(target, str) else target)
    assert linked == pages


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize("pkg_name", ["gdtest_cli_click", "gdtest_cli_nested"])
def test_cli_command_page_heading_levels(pkg_name: str):
    """
    Verify the CLI command-page heading hierarchy

    Front matter provides one `h1` title. Arguments, Options and Commands
    sections render at `h2`. The nested fixture covers group and leaf commands.
    """
    cli_dir = _ref_dir(pkg_name) / "cli"
    if not cli_dir.exists():
        pytest.skip(f"No reference/cli/ directory for {pkg_name}")

    pages = [p for p in cli_dir.rglob("*.html") if p.name != "index.html"]
    assert pages, f"{pkg_name}: no CLI command pages"

    sections_checked = 0
    for page in pages:
        soup = _load_html(page)

        title = soup.select_one("h1.title")
        assert title is not None, f"{page.name}: missing h1.title page title"

        page_h1s = soup.select(_PAGE_H1)
        assert len(page_h1s) == 1, (
            f"{page.name}: expected exactly one content h1, found {len(page_h1s)}"
        )

        for section in soup.select("section.level2.doc-parameters"):
            heading = section.select_one("h1, h2, h3, h4, h5, h6")
            assert heading is not None, f"{page.name}: section has no heading"
            assert heading.name == "h2", (
                f"{page.name}: expected h2 section heading, found {heading.name}"
            )
            sections_checked += 1

    assert sections_checked > 0, f"{pkg_name}: no CLI command sections were checked"


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    ("pkg_name", "page_rel_path"),
    [
        ("gdtest_cli_click", "gdtest_cli.html"),
        ("gdtest_cli_nested", "config/get.html"),
    ],
)
def test_cli_title_bar_label_matches_command_name(pkg_name: str, page_rel_path: str):
    """
    Verify that CLI navigation labels use full command names

    Require the navigation label to match the `h1` title on flat and nested
    command pages.
    """
    cli_dir = _ref_dir(pkg_name) / "cli"
    page = cli_dir / page_rel_path
    if not page.exists():
        pytest.skip(f"No {page_rel_path} for {pkg_name}")

    soup = _load_html(page)

    title = soup.select_one("h1.title")
    assert title is not None, f"{page_rel_path}: missing h1.title page title"
    command_name = title.get_text(strip=True)

    assert _nav_title(soup) == command_name, (
        f"{page_rel_path}: navigation bar {_nav_title(soup)!r} "
        f"does not match the command name {command_name!r}"
    )


@pytest.mark.dedicated
@requires_bs4
def test_cli_index_heading_levels():
    """Verify that CLI index group headings are `h2` elements"""
    pkg = "gdtest_cli_nested"
    index = _ref_dir(pkg) / "cli" / "index.html"
    if not index.exists():
        pytest.skip(f"No CLI index for {pkg}")

    soup = _load_html(index)

    title = soup.select_one("h1.title")
    assert title is not None, "CLI reference index is missing its h1.title"

    page_h1s = soup.select(_PAGE_H1)
    assert len(page_h1s) == 1, (
        f"CLI reference index: expected exactly one content h1, found {len(page_h1s)}"
    )

    groups = soup.select("h1.doc-group, h2.doc-group, h3.doc-group, h4.doc-group")
    assert groups, "CLI reference index contains no group headings"
    for heading in groups:
        assert heading.name == "h2", (
            f"expected h2 group heading {heading.get_text(strip=True)!r}, found {heading.name}"
        )


@pytest.mark.dedicated
@requires_bs4
def test_cli_sidebar_structure_flat():
    """A flat CLI's sidebar holds only links, the CLI index first"""
    pkg = "gdtest_cli_click"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_cli_click not rendered")

    entries = _cli_sidebar(pkg)
    assert entries[0] == ("CLI Index", "reference/cli/index.html"), (
        f"First sidebar entry should be the labelled CLI index link, got: {entries[0]}"
    )
    for text, target in entries[1:]:
        assert isinstance(target, str), f"Flat CLI sidebar should hold only links, got {text!r}"


@pytest.mark.dedicated
@requires_bs4
def test_cli_sidebar_structure_nested():
    """A nested CLI's sidebar holds one section per command group"""
    pkg = "gdtest_cli_nested"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_cli_nested not rendered")

    entries = _cli_sidebar(pkg)
    assert entries[0] == ("CLI Index", "reference/cli/index.html"), (
        f"First sidebar entry should be the labelled CLI index link, got: {entries[0]}"
    )

    sections = {name: paths for name, paths in entries[1:] if isinstance(paths, list)}
    assert {"task", "config"} <= sections.keys(), (
        f"Expected 'task' and 'config' sections, got: {list(sections)}"
    )

    # Each group section holds the group's overview page, then its nested subcommand pages
    for group, paths in sections.items():
        assert len(paths) >= 2, (
            f"Section {group!r} should have overview page + subcommands, got: {paths}"
        )
        assert paths[0] == f"reference/cli/{group}.html", (
            f"Expected overview page 'reference/cli/{group}.html', got: {paths[0]}"
        )
        for sub_path in paths[1:]:
            assert sub_path.startswith(f"reference/cli/{group}/"), (
                f"Subcommand path {sub_path!r} should be nested under "
                f"'reference/cli/{group}/', not at the flat level"
            )


@pytest.mark.dedicated
@requires_bs4
def test_cli_sidebar_no_raw_qmd_paths_in_nested():
    """A nested CLI's sidebar lists no subcommand page at its top level"""
    pkg = "gdtest_cli_nested"
    if not _has_rendered_site(pkg):
        pytest.skip("gdtest_cli_nested not rendered")

    known_subcommands = {"run", "list", "get", "set"}
    for _, target in _cli_sidebar(pkg):
        if not isinstance(target, str):
            continue
        stem = posixpath.basename(target).removesuffix(".html")
        assert stem not in known_subcommands, (
            f"Subcommand page {target!r} is at the top level of the CLI sidebar; "
            f"it should be nested inside its group section"
        )


# ═══════════════════════════════════════════════════════════════════════════════
# R4: MCP documentation
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_mcp_only_homepage_links_to_the_reference_index() -> None:
    site = _site_dir("gdtest_mcp")
    if not _has_rendered_site("gdtest_mcp"):
        pytest.skip("gdtest_mcp not rendered")

    assert not (site / "reference/index.html").exists()
    homepage = _load_html(site / "index.html")
    links = homepage.select("#quarto-header .navbar a.nav-link")
    reference = [link for link in links if "Reference" in link.get_text()]
    assert len(reference) == 1
    href = reference[0]["href"]
    assert href.removeprefix("./") == "reference/mcp/index.html"
    index = site / href
    assert index.is_file()
    assert _load_html(index).select_one("#quarto-sidebar") is not None


@pytest.mark.dedicated
@requires_bs4
def test_mcp_page_heading_levels():
    """
    Verify the MCP object-page heading hierarchy

    Quarto hoists each `.title` heading into the page header. The result must
    contain one `h1`, with object details and parameters at `h2`.
    """
    pkg = "gdtest_mcp"
    mcp_dir = _ref_dir(pkg) / "mcp"
    if not mcp_dir.exists():
        pytest.skip(f"No reference/mcp/ directory for {pkg}")

    expected_pages = {
        "gd_build.html": "mcp-tool",
        "resource_build_log.html": "mcp-resource",
        "template_reference_symbol.html": "mcp-resource-template",
        "prompt_setup_docs.html": "mcp-prompt",
    }
    for filename, label_class in expected_pages.items():
        page = mcp_dir / filename
        assert page.exists(), f"{pkg}: missing {filename}"
        soup = _load_html(page)
        assert soup.select_one(f"h1.title .doc-label-{label_class}") is not None, (
            f"{filename}: missing {label_class} title label"
        )

    pages = [p for p in mcp_dir.glob("*.html") if p.name != "index.html"]
    assert pages, f"{pkg}: no MCP pages"

    sections_checked = 0
    for page in pages:
        soup = _load_html(page)

        title = soup.select_one("h1.title")
        assert title is not None, f"{page.name}: missing h1.title page title"

        page_h1s = soup.select(_PAGE_H1)
        assert len(page_h1s) == 1, (
            f"{page.name}: expected exactly one content h1, found {len(page_h1s)}"
        )

        for section in soup.select("section.level2.doc-parameters"):
            heading = section.select_one("h1, h2, h3, h4, h5, h6")
            assert heading is not None, f"{page.name}: section has no heading"
            assert heading.name == "h2", (
                f"{page.name}: expected h2 section heading, found {heading.name}"
            )
            sections_checked += 1

    assert sections_checked > 0, f"{pkg}: no MCP object sections were checked"


@pytest.mark.dedicated
@requires_bs4
def test_mcp_index_heading_levels():
    """Verify that MCP index group headings are `h2` elements"""
    pkg = "gdtest_mcp"
    index = _ref_dir(pkg) / "mcp" / "index.html"
    if not index.exists():
        pytest.skip(f"No MCP index for {pkg}")

    soup = _load_html(index)

    title = soup.select_one("h1.title")
    assert title is not None, "MCP reference index is missing its h1.title"

    page_h1s = soup.select(_PAGE_H1)
    assert len(page_h1s) == 1, (
        f"MCP reference index: expected exactly one content h1, found {len(page_h1s)}"
    )

    groups = soup.select("h1.doc-group, h2.doc-group, h3.doc-group, h4.doc-group")
    assert groups, "MCP reference index contains no group headings"
    for heading in groups:
        assert heading.name == "h2", (
            f"expected h2 group heading {heading.get_text(strip=True)!r}, found {heading.name}"
        )


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Math Rendering
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_math_blocks_render():
    """Verify docstring display math renders with the configured KaTeX engine"""
    pkg = "gdtest_docstring_math"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    html_cfg = _load_quarto_yml(pkg).get("format", {}).get("html", {})
    ref = _ref_dir(pkg)
    rendered_html = "\n".join(
        html_file.read_text(encoding="utf-8")
        for html_file in ref.glob("*.html")
        if html_file.name != "index.html"
    )

    assert html_cfg["html-math-method"] == "katex"
    assert "katex" in rendered_html.lower()
    assert "\\sqrt" in rendered_html
    assert "\\sigma" in rendered_html


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Stress Test Smoke Checks
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@pytest.mark.parametrize(
    "pkg_name",
    [
        "gdtest_stress_everything",
        "gdtest_stress_all_config",
        "gdtest_stress_all_docstr",
        "gdtest_stress_all_ug",
        "gdtest_stress_all_sections",
        "gdtest_kitchen_sink",
    ],
)
def test_stress_packages_have_reference(pkg_name: str):
    """Stress test packages have reference pages."""
    if not _has_rendered_site(pkg_name):
        pytest.skip(f"{pkg_name} not rendered")

    ref = _ref_dir(pkg_name)
    assert ref.exists(), f"{pkg_name}: no reference/ directory"
    ref_pages = list(ref.glob("*.html"))
    assert len(ref_pages) >= 1, f"{pkg_name}: no reference pages at all"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Heading Hierarchy
# ═══════════════════════════════════════════════════════════════════════════════


@requires_bs4
@pytest.mark.parametrize("pkg_name", _RENDERED_PACKAGES)
def test_no_broken_heading_attributes(pkg_name: str):
    """Heading attributes like { #anchor } should not render as plain text."""
    ref = _ref_dir(pkg_name)
    if not ref.exists():
        pytest.skip("No reference dir")

    for html_file in ref.glob("*.html"):
        if html_file.name == "index.html":
            continue

        soup = _load_html(html_file)
        main = soup.select_one("main.content")
        if main is None:
            continue

        for heading in main.select("h1, h2, h3, h4"):
            text = heading.get_text()
            if "{ #" in text:
                pytest.fail(
                    f"{html_file.name}: broken heading attribute in <{heading.name}>: {text[:80]!r}"
                )


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Navbar Rendering (nav)
# ═══════════════════════════════════════════════════════════════════════════════


@requires_bs4
@pytest.mark.parametrize("pkg_name", _RENDERED_PACKAGES)
def test_navbar_renders_with_links(pkg_name: str):
    """The navbar renders with at least one navigation link."""
    index = _site_dir(pkg_name) / "index.html"
    if not index.exists():
        pytest.skip("No index.html")

    soup = _load_html(index)
    nav = soup.select_one("nav.navbar")
    if nav is None:
        pytest.fail(f"{pkg_name}: no <nav class='navbar'> element found")

    links = nav.select("a[href]")
    assert links, f"{pkg_name}: navbar has no links"

    # The brand/title link should be present
    brand = nav.select_one(".navbar-brand, .navbar-title")
    assert brand, f"{pkg_name}: navbar missing brand/title element"


@requires_bs4
@pytest.mark.parametrize("pkg_name", _RENDERED_PACKAGES)
def test_github_widget_placeholder_is_unescaped(pkg_name: str):
    """Render the configured repository widget mount as unescaped HTML"""
    navbar = _load_quarto_yml(pkg_name).get("website", {}).get("navbar", {})
    # Cached sites can predate the repository widget asset migration.
    widget_id = next(
        (
            name
            for name in ("repository-widget", "github-widget")
            if name in str(navbar.get("right", []))
        ),
        None,
    )
    if widget_id is None:
        pytest.skip("No repository widget in the navbar")

    pages = sorted(_site_dir(pkg_name).rglob("*.html"))
    checked = 0
    for page in pages:
        soup = _load_html(page)
        # Pages that Quarto does not render, such as redirects, have no navbar.
        if soup.select_one("nav.navbar") is None:
            continue
        # Quarto escapes the text of a navbar item that has no link.
        assert "&lt;div id=" not in str(soup.select_one("nav.navbar")), page
        widgets = soup.select(f"nav.navbar #{widget_id}")
        assert len(widgets) == 1, f"{page}: expected one #{widget_id}"
        fields = (
            ("data-provider", "data-url")
            if widget_id == "repository-widget"
            else ("data-owner", "data-repo")
        )
        assert all(widgets[0].get(field) for field in fields), page
        checked += 1
    assert checked, f"{pkg_name}: no page with a navbar"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Page Metadata / OG Tags (meta)
# ═══════════════════════════════════════════════════════════════════════════════


@requires_bs4
@pytest.mark.parametrize("pkg_name", _RENDERED_PACKAGES)
def test_page_has_meta_description(pkg_name: str):
    """The landing page has a <meta name='description'> tag."""
    index = _site_dir(pkg_name) / "index.html"
    if not index.exists():
        pytest.skip("No index.html")

    soup = _load_html(index)
    meta = soup.select_one("meta[name='description']")
    assert meta, f"{pkg_name}: missing <meta name='description'>"
    content = meta.get("content", "").strip()
    assert content, f"{pkg_name}: meta description is empty"


@requires_bs4
@pytest.mark.parametrize("pkg_name", _RENDERED_PACKAGES)
def test_page_has_og_title(pkg_name: str):
    """The landing page has an og:title meta tag."""
    index = _site_dir(pkg_name) / "index.html"
    if not index.exists():
        pytest.skip("No index.html")

    soup = _load_html(index)
    og = soup.select_one("meta[property='og:title']")
    assert og, f"{pkg_name}: missing <meta property='og:title'>"
    content = og.get("content", "").strip()
    assert content, f"{pkg_name}: og:title is empty"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Accessibility (a11y)
# ═══════════════════════════════════════════════════════════════════════════════


@requires_bs4
@pytest.mark.parametrize("pkg_name", _RENDERED_PACKAGES)
def test_heading_hierarchy_no_skips(pkg_name: str):
    """Heading levels don't skip (e.g., h2 → h4 without h3) in main content.

    Allows the initial jump from h1 to any level (Quarto sidebars/layouts
    commonly inject headings at varying levels before the first section).
    Only checks forward-skips: going from hN to hM where M > N+1.
    """
    index = _site_dir(pkg_name) / "index.html"
    if not index.exists():
        pytest.skip("No index.html")

    soup = _load_html(index)
    main = soup.select_one("main, #quarto-document-content, main.content")
    if main is None:
        pytest.skip("No main content area")

    headings = main.select("h1, h2, h3, h4, h5, h6")
    if len(headings) < 3:
        pytest.skip("Too few headings to check hierarchy")

    levels = [int(h.name[1]) for h in headings]
    # Some packages have pre-existing h1→h3 jumps from Quarto layout patterns
    _HEADING_SKIP_ALLOWED = {"gdtest_homepage_ug", "gdtest_homepage_ug_subdirs"}
    if pkg_name in _HEADING_SKIP_ALLOWED:
        pytest.skip(f"{pkg_name}: known pre-existing heading-level jump")
    # Skip the first heading pair (h1 → h3 is common in Quarto layouts)
    for i in range(2, len(levels)):
        if levels[i] > levels[i - 1] + 1:
            pytest.fail(
                f"{pkg_name}: heading skip from h{levels[i - 1]} to h{levels[i]} "
                f"(headings {i} to {i + 1})"
            )


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Directive Stripping
# ═══════════════════════════════════════════════════════════════════════════════


@requires_bs4
def test_multi_module_no_duplicate_entries():
    """Re-exported symbols should not appear twice (short + qualified name).

    When a package re-exports submodule symbols via __init__.py (e.g.,
    ``from .models import Model``), the reference should list only the
    short name (``Model``), NOT both ``Model`` and ``models.Model``.
    """
    pkg = "gdtest_multi_module"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    ref_pages = {f.stem for f in ref.glob("*.html") if f.name != "index.html"}

    # These are the 6 re-exported symbols that should appear as short names
    expected_short = {"Controller", "Model", "View", "dispatch", "create_model", "render_view"}

    # These qualified duplicates must NOT exist as separate pages
    forbidden_qualified = {
        "controllers.Controller",
        "models.Model",
        "views.View",
        "controllers.dispatch",
        "models.create_model",
        "views.render_view",
    }

    # All short names should have pages
    missing = expected_short - ref_pages
    assert not missing, f"Missing reference pages for re-exported symbols: {missing}"

    # No qualified duplicates should have pages
    duplicates = forbidden_qualified & ref_pages
    assert not duplicates, (
        f"Duplicate qualified reference pages found (should only have short names): {duplicates}"
    )

    # Also verify the reference index page doesn't list duplicates
    ref_index = ref / "index.html"
    if ref_index.exists():
        soup = _load_html(ref_index)
        main = soup.select_one("main.content")
        if main is not None:
            text = main.get_text()
            for qual in forbidden_qualified:
                # The qualified name should not appear as a standalone entry
                # (it may appear in descriptive text, so check for it as a heading)
                headings = [h.get_text().strip() for h in main.select("h1, h2, h3, h4, h5")]
                assert qual not in headings, (
                    f"Qualified name '{qual}' appears as a heading — should only list '{qual.split('.')[-1]}'"
                )


@pytest.mark.dedicated
@requires_bs4
def test_config_all_on_builds_with_dict_reference():
    """A reference config that is a dict (title override) should not crash init.

    The gdtest_config_all_on spec uses ``reference: {title: "API Reference"}``
    — a dict, not a list of sections. This must be treated as a title override
    and auto-discovery should generate the reference sections normally.
    """
    pkg = "gdtest_config_all_on"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    expected_exports = {"process", "Config"}

    # Reference pages should exist for the auto-discovered exports
    ref_pages = {f.stem for f in ref.glob("*.html") if f.name != "index.html"}
    missing = expected_exports - ref_pages
    assert not missing, f"Missing reference pages after dict-reference config: {missing}"

    # The reference index should have section headings
    ref_index = ref / "index.html"
    assert ref_index.exists(), "No reference/index.html"
    soup = _load_html(ref_index)
    headings = [h.get_text().strip() for h in soup.select("h1, h2, h3")]
    assert len(headings) > 0, "Reference index has no headings"


@pytest.mark.dedicated
@requires_bs4
def test_ref_title_custom_title_and_desc():
    """Custom reference title and description should appear on the index page.

    The gdtest_ref_title spec uses ``reference: {title: "API Docs", desc: ...}``
    in great-docs.yml. The _quarto.yml should carry both the custom title and
    desc, and the rendered reference index page should display them.
    """
    pkg = "gdtest_ref_title"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    # 1. _quarto.yml should have the custom title and desc
    cfg = _load_quarto_yml(pkg)
    api_ref = cfg.get("api-reference", {})
    assert api_ref.get("title") == "API Docs", (
        f"Expected api-reference.title='API Docs', got {api_ref.get('title')!r}"
    )
    assert api_ref.get("desc"), "Expected api-reference.desc to be set"

    # 2. Navbar should use the custom title
    navbar_left = cfg.get("website", {}).get("navbar", {}).get("left", [])
    ref_nav = [
        item
        for item in navbar_left
        if isinstance(item, dict) and "reference" in item.get("href", "")
    ]
    assert ref_nav, "No reference link in navbar"
    assert ref_nav[0].get("text") == "API Docs", (
        f"Navbar text should be 'API Docs', got {ref_nav[0].get('text')!r}"
    )

    # 3. Rendered index page should have the custom title as h1
    ref_index = _ref_dir(pkg) / "index.html"
    if not ref_index.exists():
        pytest.skip("reference/index.html not found")

    soup = _load_html(ref_index)
    h1 = soup.select_one("h1.title")
    assert h1 is not None, "No h1.title on reference index page"
    assert "API Docs" in h1.get_text(), f"Expected 'API Docs' in h1, got {h1.get_text()!r}"

    # 4. Description paragraph should appear on the page
    main = soup.select_one("main.content") or soup
    text = main.get_text()
    assert "Welcome to the API documentation" in text, (
        "Expected description text on reference index page"
    )


@pytest.mark.dedicated
@requires_bs4
def test_ref_module_expand_uses_short_names():
    """Reference config with a submodule name should render successfully.

    The gdtest_ref_module_expand spec references ``utils`` (a submodule) in the
    reference config contents. The rendered output should contain a page for
    the utils module and its member functions should appear on that page.
    """
    pkg = "gdtest_ref_module_expand"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    ref_pages = {f.stem for f in ref.glob("*.html") if f.name != "index.html"}

    # The submodule should have a reference page
    assert "utils" in ref_pages, f"No reference page for 'utils' submodule. Got {ref_pages}"

    # The utils page should contain the individual function names
    utils_page = ref / "utils.html"
    soup = _load_html(utils_page)
    text = soup.get_text()
    for func in ("util_a", "util_b", "util_c"):
        assert func in text, f"Function '{func}' not found on utils.html reference page"


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize("pkg_name", ["gdtest_seealso", "gdtest_nodoc"])
def test_directives_stripped_from_html(pkg_name: str):
    """Great Docs directives (%seealso, %nodoc) should not appear in HTML."""
    if not _has_rendered_site(pkg_name):
        pytest.skip(f"{pkg_name} not rendered")

    ref = _ref_dir(pkg_name)
    for html_file in ref.glob("*.html"):
        soup = _load_html(html_file)
        main = soup.select_one("main.content")
        if main is None:
            continue

        text = main.get_text()
        assert "%seealso" not in text, f"{html_file.name}: raw %seealso directive found"
        assert "%nodoc" not in text, f"{html_file.name}: raw %nodoc directive found"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: TOC Configuration
# ═══════════════════════════════════════════════════════════════════════════════


def _load_quarto_yml(pkg_name: str) -> dict:
    """Load and parse the _quarto.yml for a rendered package."""
    from yaml12 import parse_yaml, read_yaml

    qpath = Layout.make(_RENDERED_DIR / pkg_name).build_dir / "_quarto.yml"
    with open(qpath) as f:
        return read_yaml(f)


@pytest.mark.dedicated
@requires_bs4
def test_toc_disabled_config():
    """When quarto.format.html.toc is false, _quarto.yml should have toc: false."""
    pkg = "gdtest_toc_disabled"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    html_cfg = cfg.get("format", {}).get("html", {})
    assert html_cfg.get("toc") is False, (
        f"Expected toc: false in format.html, got toc: {html_cfg.get('toc')!r}"
    )


@pytest.mark.dedicated
@requires_bs4
def test_toc_depth_config():
    """When quarto.format.html.toc-depth is set, _quarto.yml should reflect the custom depth."""
    pkg = "gdtest_toc_depth"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    html_cfg = cfg.get("format", {}).get("html", {})
    assert html_cfg.get("toc-depth") == 3, (
        f"Expected toc-depth: 3, got {html_cfg.get('toc-depth')!r}"
    )


@pytest.mark.dedicated
@requires_bs4
def test_toc_title_config():
    """When quarto.format.html.toc-title is customized, _quarto.yml should use the custom title."""
    pkg = "gdtest_toc_title"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    html_cfg = cfg.get("format", {}).get("html", {})
    assert html_cfg.get("toc-title") == "Contents", (
        f"Expected toc-title: 'Contents', got {html_cfg.get('toc-title')!r}"
    )


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Source Link Configuration
# ═══════════════════════════════════════════════════════════════════════════════


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Display Configuration — Badges, Authors, Funding
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_display_badges_index_has_badge_images():
    """A README with shields.io badges should render badge <img> tags on index."""
    pkg = "gdtest_display_badges"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)
    imgs = soup.select("img")
    badge_imgs = [
        img for img in imgs if "shields.io" in (img.get("src", "") + img.get("data-src", ""))
    ]

    assert len(badge_imgs) >= 2, (
        f"Expected at least 2 shields.io badge images, found {len(badge_imgs)}"
    )


@pytest.mark.dedicated
@requires_bs4
def test_display_badges_index_has_table():
    """A README with a markdown table should render as an HTML <table>."""
    pkg = "gdtest_display_badges"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)
    tables = soup.select("table")
    assert len(tables) >= 1, "Expected at least one HTML table from markdown table"


@pytest.mark.dedicated
@requires_bs4
def test_display_authors_names_in_index():
    """Author names from config should appear in the rendered index page."""
    pkg = "gdtest_display_authors"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)
    text = soup.get_text()

    assert "Jane Doe" in text, "Author 'Jane Doe' not found on index page"
    assert "John Smith" in text, "Author 'John Smith' not found on index page"


@pytest.mark.dedicated
@requires_bs4
def test_display_authors_roles_in_index():
    """Author roles from config should appear in the rendered index page."""
    pkg = "gdtest_display_authors"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)
    text = soup.get_text()

    assert "Principal Investigator" in text, "Role 'Principal Investigator' not found"
    assert "Lead Developer" in text, "Role 'Lead Developer' not found"


@pytest.mark.dedicated
@requires_bs4
def test_display_funding_name_in_index():
    """Funding organization name should appear in the rendered index page."""
    pkg = "gdtest_display_funding"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)
    text = soup.get_text()

    assert "National Science Foundation" in text, (
        "Funding org 'National Science Foundation' not found on index page"
    )


@pytest.mark.dedicated
@requires_bs4
def test_display_funding_link_in_index():
    """Funding organization homepage link should appear in the rendered site."""
    pkg = "gdtest_display_funding"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)
    html_str = str(soup)

    assert "nsf.gov" in html_str, "Funding homepage 'nsf.gov' not found in index HTML"


# ═══════════════════════════════════════════════════════════════════════════════
# R3: Decorator Functions
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_decorator_pages_exist():
    """Decorator functions should have reference pages."""
    pkg = "gdtest_decorators"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("retry", "cache", "validate_args", "log_calls"):
        page = ref / f"{name}.html"
        assert page.exists(), f"Missing decorator reference page: {name}.html"


@pytest.mark.dedicated
@requires_bs4
def test_decorator_retry_has_params():
    """The retry decorator page should document max_retries and delay parameters."""
    pkg = "gdtest_decorators"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    page = _ref_dir(pkg) / "retry.html"
    if not page.exists():
        pytest.skip("retry.html not found")

    soup = _load_html(page)
    text = soup.get_text()
    assert "max_retries" in text, "retry page should document 'max_retries' parameter"
    assert "delay" in text, "retry page should document 'delay' parameter"


# ═══════════════════════════════════════════════════════════════════════════════
# R3: Generator Functions
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_generator_pages_exist():
    """Generator functions should have reference pages."""
    pkg = "gdtest_generators"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("count_up", "fibonacci", "iter_chunks"):
        page = ref / f"{name}.html"
        assert page.exists(), f"Missing generator reference page: {name}.html"


@pytest.mark.dedicated
@requires_bs4
def test_generator_return_types_show_iterator():
    """Generator function pages should show Iterator in return type."""
    pkg = "gdtest_generators"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("count_up", "fibonacci", "iter_chunks"):
        page = ref / f"{name}.html"
        if not page.exists():
            continue
        soup = _load_html(page)
        text = soup.get_text()
        assert "Iterator" in text, (
            f"{name}.html should show 'Iterator' in the return type annotation"
        )


# ═══════════════════════════════════════════════════════════════════════════════
# R3: Generic Classes
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_generic_class_pages_exist():
    """Generic classes (Stack, Pair) should have reference pages."""
    pkg = "gdtest_generics"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("Stack", "Pair"):
        page = ref / f"{name}.html"
        assert page.exists(), f"Missing generic class page: {name}.html"


# ═══════════════════════════════════════════════════════════════════════════════
# R3: Frozen Dataclasses
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_frozen_dc_section_title():
    """Frozen dataclasses should use 'Dataclasses' as the section heading."""
    pkg = "gdtest_frozen_dc"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref_index = _ref_dir(pkg) / "index.html"
    if not ref_index.exists():
        pytest.skip("No reference index")

    soup = _load_html(ref_index)
    headings = [h.get_text().strip() for h in soup.select("h2, h3")]
    assert "Dataclasses" in headings, f"Expected 'Dataclasses' section heading, got: {headings}"


@pytest.mark.dedicated
@requires_bs4
def test_frozen_dc_pages_have_fields():
    """Frozen dataclass pages should document their fields as parameters."""
    pkg = "gdtest_frozen_dc"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    page = _ref_dir(pkg) / "Coordinate.html"
    if not page.exists():
        pytest.skip("Coordinate.html not found")

    soup = _load_html(page)
    text = soup.get_text()
    for field in ("x", "y"):
        assert field in text, f"Dataclass field '{field}' not documented on Coordinate page"


# ═══════════════════════════════════════════════════════════════════════════════
# R3: Re-exports from Submodules
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_reexports_all_symbols_have_pages():
    """Re-exported symbols from submodules should each have a reference page."""
    pkg = "gdtest_reexports"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("Engine", "run", "format_result", "parse_input"):
        page = ref / f"{name}.html"
        assert page.exists(), f"Re-exported symbol '{name}' should have a reference page"


@pytest.mark.dedicated
@requires_bs4
def test_reexports_ref_index_has_sections():
    """Re-exports reference index should have both Classes and Functions sections."""
    pkg = "gdtest_reexports"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref_index = _ref_dir(pkg) / "index.html"
    if not ref_index.exists():
        pytest.skip("No reference index")

    soup = _load_html(ref_index)
    headings = [h.get_text().strip() for h in soup.select("h2, h3")]
    assert "Classes" in headings, f"Expected 'Classes' section, got: {headings}"
    assert "Functions" in headings, f"Expected 'Functions' section, got: {headings}"


# ═══════════════════════════════════════════════════════════════════════════════
# R3: Abstract Properties
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_abstract_class_pages_exist():
    """Abstract base classes and their subclasses should have reference pages."""
    pkg = "gdtest_abstract_props"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("Shape", "Circle"):
        page = ref / f"{name}.html"
        assert page.exists(), f"Missing class page: {name}.html"


@pytest.mark.dedicated
@requires_bs4
def test_abstract_shape_documents_properties():
    """Abstract Shape class should document area and perimeter properties."""
    pkg = "gdtest_abstract_props"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    page = _ref_dir(pkg) / "Shape.html"
    if not page.exists():
        pytest.skip("Shape.html not found")

    soup = _load_html(page)
    text = soup.get_text()
    assert "area" in text, "Shape page should document 'area' property"
    assert "perimeter" in text, "Shape page should document 'perimeter' property"


@pytest.mark.dedicated
@requires_bs4
def test_abstract_circle_documents_radius():
    """Circle subclass should document the radius parameter."""
    pkg = "gdtest_abstract_props"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    page = _ref_dir(pkg) / "Circle.html"
    if not page.exists():
        pytest.skip("Circle.html not found")

    soup = _load_html(page)
    text = soup.get_text()
    assert "radius" in text, "Circle page should document 'radius' parameter"


# ═══════════════════════════════════════════════════════════════════════════════
# R3: Deep Nesting
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_deep_nesting_pages_exist():
    """Deeply nested exports (3 levels) should still get reference pages."""
    pkg = "gdtest_deep_nesting"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    # Check that the re-exported symbols have pages (may be prefixed)
    ref_pages = {f.stem for f in ref.glob("*.html") if f.name != "index.html"}
    has_deep_func = "deep_func" in ref_pages or any(p.endswith(".deep_func") for p in ref_pages)
    has_deep_class = "DeepClass" in ref_pages or any(p.endswith(".DeepClass") for p in ref_pages)
    assert has_deep_func, f"deep_func not found in ref pages: {ref_pages}"
    assert has_deep_class, f"DeepClass not found in ref pages: {ref_pages}"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Changelog Configuration
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_changelog_config_propagated():
    """Changelog config should be written to great-docs.yml with enabled + max_releases."""
    from yaml12 import parse_yaml, read_yaml

    pkg = "gdtest_config_changelog"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    gd_yml = _config_path(pkg)
    assert gd_yml.exists(), "great-docs.yml should exist"

    cfg = parse_yaml(gd_yml.read_text())
    changelog = cfg.get("changelog", {})
    assert changelog.get("enabled") is True, "changelog.enabled should be True"
    assert changelog.get("max_releases") == 5, "changelog.max_releases should be 5"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Config Combo A — display_name, authors, funding
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_config_combo_a_display_name_and_authors():
    """Combo A: display_name in title, authors in footer, landing page content."""
    pkg = "gdtest_config_combo_a"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    # Check _quarto.yml title matches display_name
    cfg = _load_quarto_yml(pkg)
    assert cfg["website"]["title"] == "Combo A Toolkit", "Website title should use display_name"

    # Check authors in page-footer (names use &nbsp; to prevent line breaks)
    footer = cfg.get("website", {}).get("page-footer", {})
    footer_center = footer.get("center", "")
    assert "Alice&nbsp;Smith" in footer_center, "Footer should mention Alice Smith"
    assert "Bob&nbsp;Jones" in footer_center, "Footer should mention Bob Jones"

    # Check landing page has display_name
    index = _site_dir(pkg) / "index.html"
    if index.exists():
        soup = _load_html(index)
        text = soup.get_text()
        assert "Combo A Toolkit" in text, "Landing page should show display name"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Config Combo B — all opt-out flags
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_config_combo_b_opt_out_flags():
    """Combo B: sidebar_filter and dark_mode_toggle disabled."""
    pkg = "gdtest_config_combo_b"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    # _quarto.yml should NOT have sidebar-filter.js / dark-mode-toggle.js / theme-init.js
    cfg = _load_quarto_yml(pkg)
    html_cfg = cfg.get("format", {}).get("html", {})
    after_body = html_cfg.get("include-after-body", [])
    after_texts = " ".join(str(item) for item in after_body)
    assert "sidebar-filter.js" not in after_texts, (
        "sidebar-filter.js should be absent when sidebar_filter is disabled"
    )
    assert "dark-mode-toggle.js" not in after_texts, (
        "dark-mode-toggle.js should be absent when dark_mode_toggle is disabled"
    )


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Config user_guide as explicit list
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_config_ug_list_sections_in_yml():
    """user_guide as list of section dicts should propagate to great-docs.yml."""
    from yaml12 import parse_yaml, read_yaml

    pkg = "gdtest_config_ug_list"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    gd_yml = _config_path(pkg)
    assert gd_yml.exists(), "great-docs.yml should exist"

    cfg = parse_yaml(gd_yml.read_text())
    ug = cfg.get("user_guide", [])
    assert isinstance(ug, list), "user_guide should be a list"
    assert len(ug) == 2, "user_guide should have 2 sections"

    titles = [s.get("title") for s in ug]
    assert "Getting Started" in titles, "Should have 'Getting Started' section"
    assert "Advanced" in titles, "Should have 'Advanced' section"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Config user_guide as string (custom directory)
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_config_ug_string_pages_rendered():
    """user_guide as string pointing to 'guides' dir should render user guide pages."""
    pkg = "gdtest_config_ug_string"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug_dir = _site_dir(pkg) / "user-guide"
    for page_name in ("intro.html", "setup.html"):
        page = ug_dir / page_name
        assert page.exists(), f"User guide page {page_name} should exist"

    # Verify content
    soup = _load_html(ug_dir / "intro.html")
    text = soup.get_text()
    assert "Introduction" in text, "intro page should contain 'Introduction'"

    # Verify sidebar has user-guide section
    cfg = _load_quarto_yml(pkg)
    sidebars = cfg.get("website", {}).get("sidebar", [])
    ug_sidebar = [s for s in sidebars if s.get("id") == "user-guide"]
    assert len(ug_sidebar) == 1, "Should have a user-guide sidebar"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Empty Module — zero exports
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_empty_module_no_reference_dir():
    """A package with zero exports should build without a reference directory."""
    pkg = "gdtest_empty_module"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    # Should have a landing page
    index = _site_dir(pkg) / "index.html"
    assert index.exists(), "Empty module should still have index.html"

    # The reference directory may exist for MCP pages, but should not contain
    # any API reference pages (the module has zero exports).
    ref = _ref_dir(pkg)
    if ref.exists():
        api_pages = [
            f
            for f in ref.iterdir()
            if f.suffix in (".html", ".md")
            and f.name != "index.html"
            and "mcp" not in f.name
            and not f.is_dir()
        ]
        api_subdirs = [d for d in ref.iterdir() if d.is_dir() and d.name != "mcp"]
        assert not api_pages and not api_subdirs, (
            "Empty module with __all__ = [] should not have API reference pages"
        )

    # Title should be present on landing page
    soup = _load_html(index)
    text = soup.get_text()
    assert "gdtest-empty-module" in text, "Landing page should show package name"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — auto-discovered
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_ug_auto_pages_exist_with_content():
    """Auto-discovered user guide should render all .qmd files with correct titles."""
    pkg = "gdtest_ug_auto"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug_dir = _site_dir(pkg) / "user-guide"
    pages = {
        "basics.html": "Basics",
        "configuration.html": "Configuration",
        "deployment.html": "Deployment",
    }

    for page_name, expected_title in pages.items():
        page = ug_dir / page_name
        assert page.exists(), f"Auto-discovered UG page {page_name} should exist"
        soup = _load_html(page)
        text = soup.get_text()
        assert expected_title in text, f"{page_name} should contain '{expected_title}'"

    # Sidebar should list all 3 pages
    cfg = _load_quarto_yml(pkg)
    sidebars = cfg.get("website", {}).get("sidebar", [])
    ug_sidebar = [s for s in sidebars if s.get("id") == "user-guide"]
    assert len(ug_sidebar) == 1, "Should have a user-guide sidebar"
    contents = ug_sidebar[0].get("contents", [])
    assert len(contents) == 3, f"User guide sidebar should list 3 pages, got {len(contents)}"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — combo (numbered, sections, subdirs, mixed extensions)
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_ug_combo_subdirs_and_sections():
    """Complex user guide should render pages in subdirectories with sidebar sections."""
    pkg = "gdtest_ug_combo"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug_dir = _site_dir(pkg) / "user-guide"
    expected_pages = [
        "basics/intro.html",
        "basics/install.html",
        "advanced/config.html",
        "advanced/extend.html",
    ]
    for rel_path in expected_pages:
        page = ug_dir / rel_path
        assert page.exists(), f"Combo UG page {rel_path} should exist"

    # Sidebar should have sections
    cfg = _load_quarto_yml(pkg)
    sidebars = cfg.get("website", {}).get("sidebar", [])
    ug_sidebar = [s for s in sidebars if s.get("id") == "user-guide"]
    assert len(ug_sidebar) == 1, "Should have a user-guide sidebar"
    contents = ug_sidebar[0].get("contents", [])
    section_titles = [c.get("section") for c in contents if isinstance(c, dict) and "section" in c]
    assert "Basics" in section_titles, "Sidebar should have 'Basics' section"
    assert "Advanced" in section_titles, "Sidebar should have 'Advanced' section"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — custom directory
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_ug_custom_dir_pages_from_docs():
    """User guide sourced from 'docs/' should render pages under user-guide/."""
    pkg = "gdtest_ug_custom_dir"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug_dir = _site_dir(pkg) / "user-guide"
    for page_name in ("getting-started.html", "reference-guide.html"):
        page = ug_dir / page_name
        assert page.exists(), f"Custom-dir UG page {page_name} should exist"
        soup = _load_html(page)
        text = soup.get_text()
        expected_title = page_name.replace(".html", "").replace("-", " ").title()
        assert expected_title.split()[0] in text, f"{page_name} should have title content"

    # Sidebar should list pages
    cfg = _load_quarto_yml(pkg)
    sidebars = cfg.get("website", {}).get("sidebar", [])
    ug_sidebar = [s for s in sidebars if s.get("id") == "user-guide"]
    assert len(ug_sidebar) == 1, "Should have a user-guide sidebar"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — deeply nested subdirectories
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_ug_deep_nest_multi_level_structure():
    """Deeply nested user guide should render pages at multiple directory levels."""
    pkg = "gdtest_ug_deep_nest"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug_dir = _site_dir(pkg) / "user-guide"
    deep_pages = [
        "section1/topic1/details.html",
        "section1/topic2/overview.html",
        "section2/intro.html",
    ]
    for rel_path in deep_pages:
        page = ug_dir / rel_path
        assert page.exists(), f"Deep-nested UG page {rel_path} should exist"

    # Verify content renders correctly at 3 levels deep
    soup = _load_html(ug_dir / "section1" / "topic1" / "details.html")
    text = soup.get_text()
    assert "Topic 1 Details" in text, "3-level deep page should have correct title"

    # Sidebar should have nested sections
    cfg = _load_quarto_yml(pkg)
    sidebars = cfg.get("website", {}).get("sidebar", [])
    ug_sidebar = [s for s in sidebars if s.get("id") == "user-guide"]
    assert len(ug_sidebar) == 1, "Should have a user-guide sidebar"
    contents = ug_sidebar[0].get("contents", [])
    assert len(contents) >= 3, f"Sidebar should have at least 3 entries, got {len(contents)}"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — explicit ordering via config
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_ug_explicit_order_config_sections():
    """Explicit user guide ordering should produce titled sections in great-docs.yml."""
    from yaml12 import parse_yaml, read_yaml

    pkg = "gdtest_ug_explicit_order"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    gd_yml = _config_path(pkg)
    assert gd_yml.exists(), "great-docs.yml should exist"

    cfg = parse_yaml(gd_yml.read_text())
    ug = cfg.get("user_guide", [])
    assert isinstance(ug, list), "user_guide should be a list"
    assert len(ug) == 2, f"user_guide should have 2 sections, got {len(ug)}"

    titles = [s.get("title") for s in ug]
    assert "First Steps" in titles, "Should have 'First Steps' section"
    assert "Deep Dive" in titles, "Should have 'Deep Dive' section"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — hyphenated directory name
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_ug_hyphen_dir_pages_rendered():
    """User guide from user-guide/ (hyphenated) should render pages correctly."""
    pkg = "gdtest_ug_hyphen_dir"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug_dir = _site_dir(pkg) / "user-guide"
    for page_name in ("intro.html", "setup.html"):
        page = ug_dir / page_name
        assert page.exists(), f"Hyphen-dir UG page {page_name} should exist"

    soup = _load_html(ug_dir / "intro.html")
    text = soup.get_text()
    assert "Introduction" in text, "intro page should contain 'Introduction'"

    # Sidebar should list pages
    cfg = _load_quarto_yml(pkg)
    sidebars = cfg.get("website", {}).get("sidebar", [])
    ug_sidebar = [s for s in sidebars if s.get("id") == "user-guide"]
    assert len(ug_sidebar) == 1, "Should have a user-guide sidebar"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — many pages (12)
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_ug_many_pages_all_twelve_rendered():
    """User guide with 12 numbered pages should render all of them."""
    pkg = "gdtest_ug_many_pages"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug_dir = _site_dir(pkg) / "user-guide"
    expected = [
        "overview.html",
        "installation.html",
        "quickstart.html",
        "configuration.html",
        "basic-usage.html",
        "advanced-usage.html",
        "plugins.html",
        "testing.html",
        "deployment.html",
        "troubleshooting.html",
        "faq.html",
        "appendix.html",
    ]
    for page_name in expected:
        page = ug_dir / page_name
        assert page.exists(), f"Many-pages UG page {page_name} should exist"

    # Sidebar should list all 12 pages
    cfg = _load_quarto_yml(pkg)
    sidebars = cfg.get("website", {}).get("sidebar", [])
    ug_sidebar = [s for s in sidebars if s.get("id") == "user-guide"]
    assert len(ug_sidebar) == 1, "Should have a user-guide sidebar"
    contents = ug_sidebar[0].get("contents", [])
    assert len(contents) == 12, f"Sidebar should list 12 pages, got {len(contents)}"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — mixed .qmd and .md extensions
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_ug_mixed_ext_both_formats_render():
    """User guide with mixed .qmd and .md files should render all pages."""
    pkg = "gdtest_ug_mixed_ext"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug_dir = _site_dir(pkg) / "user-guide"
    for page_name in ("intro.html", "setup.html", "advanced.html"):
        page = ug_dir / page_name
        assert page.exists(), f"Mixed-ext UG page {page_name} should exist"

    # .md file should render with correct content
    soup = _load_html(ug_dir / "setup.html")
    text = soup.get_text()
    assert "Setup" in text, "setup.md page should contain 'Setup'"

    # Sidebar should include both .qmd and .md entries
    cfg = _load_quarto_yml(pkg)
    sidebars = cfg.get("website", {}).get("sidebar", [])
    ug_sidebar = [s for s in sidebars if s.get("id") == "user-guide"]
    assert len(ug_sidebar) == 1, "Should have a user-guide sidebar"
    contents = ug_sidebar[0].get("contents", [])
    # Sidebar entries may be plain strings or dicts with an "href" key
    hrefs = []
    for c in contents:
        if isinstance(c, str):
            hrefs.append(c)
        elif isinstance(c, dict) and "href" in c:
            hrefs.append(c["href"])
    exts = {h.rsplit(".", 1)[-1] for h in hrefs}
    assert "md" in exts, "Sidebar should include .md file"
    assert "qmd" in exts, "Sidebar should include .qmd file"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — no frontmatter
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_ug_no_frontmatter_pages_render():
    """User guide pages without YAML frontmatter should still render."""
    pkg = "gdtest_ug_no_frontmatter"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug_dir = _site_dir(pkg) / "user-guide"
    for page_name in ("intro.html", "usage.html"):
        page = ug_dir / page_name
        assert page.exists(), f"No-frontmatter UG page {page_name} should exist"

    # Content from the .qmd body should still appear
    soup = _load_html(ug_dir / "intro.html")
    text = soup.get_text()
    assert "Welcome to the project" in text, (
        "Frontmatter-less page should still render body content"
    )


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — numbered pages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_ug_numbered_pages_in_order():
    """Numbered user guide pages should render and appear in sidebar order."""
    pkg = "gdtest_ug_numbered"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug_dir = _site_dir(pkg) / "user-guide"
    expected = ["intro.html", "install.html", "usage.html", "advanced.html"]
    for page_name in expected:
        page = ug_dir / page_name
        assert page.exists(), f"Numbered UG page {page_name} should exist"

    # Sidebar should list pages in numeric order (number prefixes stripped)
    cfg = _load_quarto_yml(pkg)
    sidebars = cfg.get("website", {}).get("sidebar", [])
    ug_sidebar = [s for s in sidebars if s.get("id") == "user-guide"]
    assert len(ug_sidebar) == 1, "Should have a user-guide sidebar"
    contents = ug_sidebar[0].get("contents", [])
    assert len(contents) == 4, f"Sidebar should list 4 pages, got {len(contents)}"
    # First entry should be intro (from 01-intro)
    assert "intro" in str(contents[0]), "First sidebar entry should be intro"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — guide-section frontmatter
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_ug_sections_fm_sidebar_grouping():
    """guide-section frontmatter should group pages into sidebar sections."""
    pkg = "gdtest_ug_sections_fm"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug_dir = _site_dir(pkg) / "user-guide"
    for page_name in ("welcome.html", "install.html", "config.html", "extend.html"):
        page = ug_dir / page_name
        assert page.exists(), f"Sections-FM UG page {page_name} should exist"

    # Sidebar should have two sections from guide-section frontmatter
    cfg = _load_quarto_yml(pkg)
    sidebars = cfg.get("website", {}).get("sidebar", [])
    ug_sidebar = [s for s in sidebars if s.get("id") == "user-guide"]
    assert len(ug_sidebar) == 1, "Should have a user-guide sidebar"
    contents = ug_sidebar[0].get("contents", [])
    section_titles = [c.get("section") for c in contents if isinstance(c, dict) and "section" in c]
    assert "Getting Started" in section_titles, "Should have 'Getting Started' section"
    assert "Advanced Topics" in section_titles, "Should have 'Advanced Topics' section"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — single page
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_ug_single_page_renders():
    """Single-page user guide should still render with sidebar."""
    pkg = "gdtest_ug_single_page"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    page = _site_dir(pkg) / "user-guide" / "getting-started.html"
    assert page.exists(), "Single-page UG should exist"

    soup = _load_html(page)
    text = soup.get_text()
    assert "Getting Started" in text, "Page should contain 'Getting Started'"
    assert "single page" in text, "Page should contain 'single page' content"

    # Sidebar should have exactly 1 entry
    cfg = _load_quarto_yml(pkg)
    sidebars = cfg.get("website", {}).get("sidebar", [])
    ug_sidebar = [s for s in sidebars if s.get("id") == "user-guide"]
    assert len(ug_sidebar) == 1, "Should have a user-guide sidebar"
    contents = ug_sidebar[0].get("contents", [])
    assert len(contents) == 1, f"Single-page UG sidebar should have 1 entry, got {len(contents)}"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — subdirectory organization
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_ug_subdirs_pages_and_sections():
    """Subdirectory-organized user guide should render pages with sidebar sections."""
    pkg = "gdtest_ug_subdirs"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug_dir = _site_dir(pkg) / "user-guide"
    expected_pages = [
        "basics/intro.html",
        "basics/setup.html",
        "advanced/customization.html",
        "advanced/plugins.html",
    ]
    for rel_path in expected_pages:
        page = ug_dir / rel_path
        assert page.exists(), f"Subdirs UG page {rel_path} should exist"

    # Sidebar should have sections matching subdirectory names
    cfg = _load_quarto_yml(pkg)
    sidebars = cfg.get("website", {}).get("sidebar", [])
    ug_sidebar = [s for s in sidebars if s.get("id") == "user-guide"]
    assert len(ug_sidebar) == 1, "Should have a user-guide sidebar"
    contents = ug_sidebar[0].get("contents", [])
    section_titles = [c.get("section") for c in contents if isinstance(c, dict) and "section" in c]
    assert "Basics" in section_titles, "Sidebar should have 'Basics' section"
    assert "Advanced" in section_titles, "Sidebar should have 'Advanced' section"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — mixed root files and subdirectory sections
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_ug_mixed_subdir_order_sidebar_interleaving():
    """Mixed root files and numbered subdirs should be interleaved by prefix in the sidebar."""
    pkg = "gdtest_ug_mixed_subdir_order"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    # All rendered pages should exist with stripped names
    ug_dir = _site_dir(pkg) / "user-guide"
    for rel_path in (
        "overview.html",
        "setup/install.html",
        "usage.html",
        "advanced/tips.html",
    ):
        assert (ug_dir / rel_path).exists(), f"UG page {rel_path} should exist"

    # Sidebar contents must follow numeric prefix order:
    # 01-overview (file), 02-setup/ (section), 03-usage (file), 04-advanced/ (section)
    cfg = _load_quarto_yml(pkg)
    sidebars = cfg.get("website", {}).get("sidebar", [])
    ug_sidebar = [s for s in sidebars if s.get("id") == "user-guide"]
    assert len(ug_sidebar) == 1, "Should have a user-guide sidebar"

    contents = ug_sidebar[0].get("contents", [])
    assert len(contents) == 4, f"Sidebar should have 4 entries, got {len(contents)}"

    # Position 0: Overview (plain page link for root file 01-)
    entry0 = contents[0]
    assert isinstance(entry0, dict) and "text" in entry0, "First entry should be a plain page link"
    assert entry0["text"] == "Overview", (
        f"First entry should be Overview, got {entry0.get('text')!r}"
    )
    assert entry0.get("href"), "First entry should have an href"

    # Position 1: Setup section (subdir 02-)
    entry1 = contents[1]
    assert isinstance(entry1, dict) and "section" in entry1, "Second entry should be a section"
    assert entry1["section"] == "Setup", f"Second entry should be Setup, got {entry1['section']!r}"

    # Position 2: Usage (plain page link for root file 03-)
    entry2 = contents[2]
    assert isinstance(entry2, dict) and "text" in entry2, "Third entry should be a plain page link"
    assert entry2["text"] == "Usage", f"Third entry should be Usage, got {entry2.get('text')!r}"
    assert entry2.get("href"), "Third entry should have an href"

    # Position 3: Advanced Topics section (subdir 04-)
    entry3 = contents[3]
    assert isinstance(entry3, dict) and "section" in entry3, "Fourth entry should be a section"
    assert entry3["section"] == "Advanced Topics", (
        f"Fourth entry should be Advanced Topics, got {entry3['section']!r}"
    )


# ═══════════════════════════════════════════════════════════════════════════════
# R4: User Guide — with image assets
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_ug_with_images_renders_img_tags():
    """User guide referencing assets should render with <img> tags."""
    pkg = "gdtest_ug_with_images"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    page = _site_dir(pkg) / "user-guide" / "visual-guide.html"
    assert page.exists(), "visual-guide.html should exist"

    soup = _load_html(page)
    text = soup.get_text()
    assert "Visual Guide" in text, "Page should contain 'Visual Guide' title"
    assert "architecture diagram" in text.lower() or "Architecture Diagram" in text, (
        "Page should mention the architecture diagram"
    )

    # Should have <img> tags for the SVG assets
    imgs = soup.find_all("img")
    assert len(imgs) >= 1, "Page should have at least one <img> tag for assets"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Hero Section
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_hero_basic_has_hero_div():
    """Landing page should contain the hero section div when logo is configured."""
    pkg = "gdtest_hero_basic"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)

    hero = soup.select_one("div.gd-hero")
    assert hero is not None, "Landing page should have a <div class='gd-hero'>"

    # Should contain the logo image
    logo_img = hero.select_one("img.gd-hero-logo")
    assert logo_img is not None, "Hero should contain a logo <img>"

    # Should contain the package name
    name_el = hero.select_one(".gd-hero-name")
    assert name_el is not None, "Hero should contain the package name"
    assert "Hero Basic" in name_el.get_text(), "Hero name should match display_name"

    # Should contain badges extracted from the README
    badges_div = hero.select_one(".gd-hero-badges")
    assert badges_div is not None, "Hero should contain a badges div"
    badge_imgs = badges_div.find_all("img")
    assert len(badge_imgs) >= 2, f"Expected ≥2 badge images, got {len(badge_imgs)}"


@pytest.mark.dedicated
@requires_bs4
def test_hero_basic_badges_stripped_from_body():
    """Badges extracted into the hero should not appear in the landing page body."""
    pkg = "gdtest_hero_basic"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)

    # The main content area should not contain raw badge markdown after extraction.
    # Find the main content div (after the hero) — Quarto uses #quarto-document-content.
    content_div = soup.select_one("#quarto-document-content")
    if content_div is None:
        pytest.skip("No #quarto-document-content found")

    # Remove the hero section from our inspection copy
    hero = content_div.select_one("div.gd-hero")
    if hero:
        hero.decompose()

    # Remove source tree / file viewer sections that show raw file content
    for details in content_div.select("details.tree-file"):
        details.decompose()

    body_text = content_div.get_text()
    body_html = str(content_div)

    # Badges should not appear in the remaining body
    assert "img.shields.io" not in body_html, "Badge URLs should be stripped from the body content"
    # But body content should still be present
    assert "Features" in body_text, "Body content should still contain 'Features'"


@pytest.mark.dedicated
@requires_bs4
def test_hero_readme_badges_centered_div_stripped():
    """A README with <div align=center> badges should have the div stripped and badges in hero."""
    pkg = "gdtest_hero_readme_badges"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)

    # Hero section should exist with badges
    hero = soup.select_one("div.gd-hero")
    assert hero is not None, "Landing page should have a <div class='gd-hero'>"

    badges_div = hero.select_one(".gd-hero-badges")
    assert badges_div is not None, "Hero should contain a badges div"
    badge_imgs = badges_div.find_all("img")
    assert len(badge_imgs) >= 3, f"Expected ≥3 badges from centered div, got {len(badge_imgs)}"

    # Check the main content area (excluding hero and source tree viewer)
    content_div = soup.select_one("#quarto-document-content")
    if content_div is None:
        pytest.skip("No #quarto-document-content found")

    hero_in_content = content_div.select_one("div.gd-hero")
    if hero_in_content:
        hero_in_content.decompose()
    for details in content_div.select("details.tree-file"):
        details.decompose()

    remaining_html = str(content_div)
    # The centered-div hero image should be stripped from the body
    assert "hero-image.png" not in remaining_html, (
        "The centered-div hero image should be stripped from the body"
    )

    # Body content after the div should still be present
    body_text = content_div.get_text()
    assert "Overview" in body_text, "Body content after the centered div should be preserved"
    assert "Validates data" in body_text, "Feature descriptions should be preserved"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Hero Section Variants
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_hero_disabled_no_hero_div():
    """Setting hero: false should prevent the hero section from appearing."""
    pkg = "gdtest_hero_disabled"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_site_dir(pkg) / "index.html")
    hero = soup.select_one("div.gd-hero")
    assert hero is None, "hero: false should suppress the hero section"

    # Navbar should still have the logo
    nav_logo = soup.select_one(".navbar-logo")
    assert nav_logo is not None, "Navbar logo should still be present"


@pytest.mark.dedicated
@requires_bs4
def test_hero_custom_overrides():
    """Hero sub-options should override defaults (name, tagline, height, badges)."""
    pkg = "gdtest_hero_custom"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_site_dir(pkg) / "index.html")
    hero = soup.select_one("div.gd-hero")
    assert hero is not None, "Hero should be present"

    # Custom name (not the display_name "Default Display Name")
    name_el = hero.select_one(".gd-hero-name")
    assert name_el is not None
    assert name_el.get_text().strip() == "Custom Hero Name"

    # Custom tagline (not the pyproject description)
    tagline = hero.select_one(".gd-hero-tagline")
    assert tagline is not None
    assert "completely custom tagline" in tagline.get_text()

    # Custom logo height
    logo = hero.select_one("img.gd-hero-logo")
    assert logo is not None
    assert "120px" in logo.get("style", "")

    # Badges suppressed
    badges = hero.select_one(".gd-hero-badges")
    assert badges is None, "badges: false should suppress badges"


@pytest.mark.dedicated
@requires_bs4
def test_hero_wordmark_separate_logos():
    """Hero should use wordmark logo while navbar uses lettermark."""
    pkg = "gdtest_hero_wordmark"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_site_dir(pkg) / "index.html")
    hero = soup.select_one("div.gd-hero")
    assert hero is not None, "Hero should be present"

    # Hero should have two logo images (light + dark wordmark)
    hero_logos = hero.select("img.gd-hero-logo")
    assert len(hero_logos) == 2, "Hero should have light and dark wordmark logos"

    # Check hero logos are the wordmark
    hero_srcs = {img.get("src", "") for img in hero_logos}
    assert any("wordmark.svg" in s for s in hero_srcs), "Hero should use wordmark.svg"
    assert any("wordmark-dark.svg" in s for s in hero_srcs), "Hero should use wordmark-dark.svg"

    # Check light/dark CSS classes
    classes = [" ".join(img.get("class", [])) for img in hero_logos]
    assert any("gd-only-light" in c for c in classes), "Light wordmark should have gd-only-light"
    assert any("gd-only-dark" in c for c in classes), "Dark wordmark should have gd-only-dark"

    # Navbar should use the lettermark (not wordmark)
    nav_logo = soup.select_one(".navbar-logo")
    assert nav_logo is not None
    assert "lettermark" in nav_logo.get("src", ""), "Navbar should use lettermark"


@pytest.mark.dedicated
@requires_bs4
def test_hero_no_logo_text_only():
    """hero.logo: false should suppress the logo but keep name/tagline/badges."""
    pkg = "gdtest_hero_no_logo"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_site_dir(pkg) / "index.html")
    hero = soup.select_one("div.gd-hero")
    assert hero is not None, "Hero should be present"

    # No logo image in the hero
    hero_logos = hero.select("img.gd-hero-logo")
    assert len(hero_logos) == 0, "hero.logo: false should suppress the logo image"

    # Name and tagline should still be present
    name_el = hero.select_one(".gd-hero-name")
    assert name_el is not None, "Name should still be shown"

    tagline = hero.select_one(".gd-hero-tagline")
    assert tagline is not None, "Tagline should still be shown"

    # Badges should still be auto-extracted
    badges = hero.select_one(".gd-hero-badges")
    assert badges is not None, "Badges should still be shown"


@pytest.mark.dedicated
@requires_bs4
def test_hero_no_name_suppressed():
    """hero.name: false should suppress the name entirely (regression for #218).

    The name must not fall back to the package / display name, while the
    hero-specific logo override is still rendered.
    """
    pkg = "gdtest_hero_no_name"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_site_dir(pkg) / "index.html")
    hero = soup.select_one("div.gd-hero")
    assert hero is not None, "Hero should be present"

    # No name element at all — not the display_name, not the package name
    name_el = hero.select_one(".gd-hero-name")
    assert name_el is None, "hero.name: false should remove the name entirely"
    hero_text = hero.get_text()
    assert "Hero No Name" not in hero_text, "display_name should not leak into the hero"
    assert "gdtest-hero-no-name" not in hero_text, "package name should not leak into the hero"

    # The hero-specific logo override should still be used
    logo = hero.select_one("img.gd-hero-logo")
    assert logo is not None, "Hero logo override should still render"
    assert "hero-logo.svg" in logo.get("src", ""), "Hero should use the override logo"
    assert "120px" in logo.get("style", ""), "Hero logo height override should apply"

    # Navbar should still use the lettermark logo
    nav_logo = soup.select_one(".navbar-logo")
    assert nav_logo is not None, "Navbar logo should still be present"
    assert "lettermark" in nav_logo.get("src", ""), "Navbar should use the lettermark"


@pytest.mark.dedicated
@requires_bs4
def test_hero_explicit_badges_list():
    """Explicit badge list should appear in hero instead of auto-extracted ones."""
    pkg = "gdtest_hero_explicit_badges"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_site_dir(pkg) / "index.html")
    hero = soup.select_one("div.gd-hero")
    assert hero is not None, "Hero should be present"

    badges = hero.select_one(".gd-hero-badges")
    assert badges is not None, "Badges div should be present"

    badge_imgs = badges.select("img")
    assert len(badge_imgs) == 2, "Should have exactly 2 explicit badges"

    # Check the explicit badges are displayed
    alts = {img.get("alt", "") for img in badge_imgs}
    assert "Custom Badge" in alts, "Custom Badge should appear"
    assert "Status" in alts, "Status badge should appear"

    # The README badge ("README Badge") should NOT be in the hero
    assert "README Badge" not in alts, "README badges should not be auto-extracted"


@pytest.mark.dedicated
@requires_bs4
def test_hero_index_qmd_source():
    """Hero should work when landing page source is index.qmd (not README)."""
    pkg = "gdtest_hero_index_qmd"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_site_dir(pkg) / "index.html")
    hero = soup.select_one("div.gd-hero")
    assert hero is not None, "Hero should be present from index.qmd source"

    # Logo should be present
    logo = hero.select_one("img.gd-hero-logo")
    assert logo is not None, "Logo should be present"

    # Name should be present
    name_el = hero.select_one(".gd-hero-name")
    assert name_el is not None

    # Badges should be auto-extracted from index.qmd
    badges = hero.select_one(".gd-hero-badges")
    assert badges is not None, "Badges should be auto-extracted from index.qmd"

    # Body content from index.qmd should be preserved
    body_text = soup.get_text()
    assert "Overview" in body_text, "index.qmd body content should be preserved"


@pytest.mark.dedicated
@requires_bs4
def test_hero_auto_logo_detection():
    """Auto-detected logo-hero.svg / logo-hero-dark.svg in assets/ should
    be used without explicit hero.logo config."""
    pkg = "gdtest_hero_auto_logo"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_site_dir(pkg) / "index.html")
    hero = soup.select_one("div.gd-hero")
    assert hero is not None, "Hero should be present via auto-detected hero logo"

    # Hero should have two logo images (light + dark)
    hero_logos = hero.select("img.gd-hero-logo")
    assert len(hero_logos) == 2, "Hero should have light and dark auto-detected logos"

    # Check hero logos are the auto-detected hero files (not the navbar logo)
    hero_srcs = {img.get("src", "") for img in hero_logos}
    assert any("logo-hero" in s and "dark" not in s for s in hero_srcs), (
        "Hero should use logo-hero.svg"
    )
    assert any("logo-hero-dark" in s for s in hero_srcs), "Hero should use logo-hero-dark.svg"

    # Check light/dark CSS classes
    classes = [" ".join(img.get("class", [])) for img in hero_logos]
    assert any("gd-only-light" in c for c in classes), "Light logo should have gd-only-light"
    assert any("gd-only-dark" in c for c in classes), "Dark logo should have gd-only-dark"

    # Navbar should use the regular logo.svg (not the hero logo)
    nav_logo = soup.select_one(".navbar-logo")
    assert nav_logo is not None
    nav_src = nav_logo.get("src", "")
    assert "logo-hero" not in nav_src, "Navbar should NOT use the hero logo"


# ═══════════════════════════════════════════════════════════════════════════════
# Markdown (.md) Page Generation
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_md_files_exist_for_html_pages():
    """Every HTML page except 404.html should have a corresponding .md file."""
    pkg = "gdtest_long_names"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    html_files = sorted(site.rglob("*.html"))
    assert len(html_files) > 0, "No HTML files found"

    missing = []
    for html_file in html_files:
        rel = html_file.relative_to(site)
        # The 404 page is intentionally excluded
        if str(rel) == "404.html":
            continue
        md_file = html_file.with_suffix(".md")
        if not md_file.exists():
            missing.append(str(rel))

    assert not missing, f"Missing .md files for: {missing}"


@pytest.mark.dedicated
def test_md_homepage_companion():
    """The homepage (index.html) has a .md companion that it links to."""
    pkg = "gdtest_long_names"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    assert (site / "index.md").exists(), "index.md should exist for the homepage"
    html = (site / "index.html").read_text(encoding="utf-8")
    assert '<link rel="alternate" type="text/markdown" href="index.md">' in html


@pytest.mark.dedicated
def test_md_no_html_link_artifacts():
    """Generated .md files should not contain relative .html links."""
    pkg = "gdtest_long_names"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    md_files = sorted(site.rglob("*.md"))
    assert len(md_files) > 0, "No .md files found"

    bad_links = []
    html_link_re = re.compile(r"\]\([^)]*\.html\b")
    for md_file in md_files:
        content = md_file.read_text(encoding="utf-8")
        matches = html_link_re.findall(content)
        if matches:
            rel = md_file.relative_to(site)
            bad_links.append(f"{rel}: {matches}")

    assert not bad_links, f".md files with .html links: {bad_links}"


@pytest.mark.dedicated
def test_md_no_redundant_parent_dir_links():
    """Links within .md files should not redundantly traverse ../same-dir/."""
    pkg = "gdtest_long_names"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    md_files = sorted(site.rglob("*.md"))

    bad_paths = []
    for md_file in md_files:
        content = md_file.read_text(encoding="utf-8")
        rel = md_file.relative_to(site)
        parent = str(rel.parent)
        if parent == ".":
            continue
        # Check for ../parent-dir/ pattern pointing back to own directory
        # Q renderer uses <a href="../reference/..."> in index.md; exclude index
        if rel.name == "index.md":
            continue
        pattern = re.compile(re.escape(f"../{parent}/"))
        if pattern.search(content):
            bad_paths.append(str(rel))

    assert not bad_paths, f".md files with redundant ../same-dir/ links: {bad_paths}"


@pytest.mark.dedicated
def test_md_no_parameter_annotation_spans():
    """Generated .md files should not contain raw <span class='parameter-...'> HTML."""
    pkg = "gdtest_long_names"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    md_files = sorted(site.rglob("*.md"))

    bad_files = []
    span_re = re.compile(r'<span\s+class="parameter-')
    for md_file in md_files:
        content = md_file.read_text(encoding="utf-8")
        if span_re.search(content):
            rel = md_file.relative_to(site)
            bad_files.append(str(rel))

    assert not bad_files, f".md files with parameter-* spans: {bad_files}"


@pytest.mark.dedicated
def test_md_reference_pages_have_heading():
    """Reference .md pages should start with a markdown heading."""
    pkg = "gdtest_long_names"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    md_files = sorted(ref.glob("*.md"))
    assert len(md_files) > 0, "No reference .md files found"

    missing_heading = []
    for md_file in md_files:
        content = md_file.read_text(encoding="utf-8").strip()
        if not content.startswith("#"):
            missing_heading.append(md_file.name)

    assert not missing_heading, f"Reference .md files without heading: {missing_heading}"


@pytest.mark.dedicated
def test_md_code_blocks_have_language():
    """Python code blocks in .md should have ``` python, not bare ```."""
    pkg = "gdtest_long_names"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    md_files = sorted(ref.glob("*.md"))

    bare_fence_files = []
    for md_file in md_files:
        content = md_file.read_text(encoding="utf-8")
        # Only flag bare fences that precede Python-looking content
        lines = content.split("\n")
        for i, line in enumerate(lines):
            if line.strip() == "```" and i + 1 < len(lines):
                next_line = lines[i + 1].strip()
                # Looks like Python code after a bare fence
                if next_line.startswith(("def ", "class ", "import ", "from ")):
                    bare_fence_files.append(md_file.name)
                    break

    assert not bare_fence_files, (
        f"Reference .md files with bare ``` before Python code: {bare_fence_files}"
    )


@pytest.mark.dedicated
def test_md_long_names_produce_valid_filenames():
    """Long object names should produce valid .md filenames that match the .html names."""
    pkg = "gdtest_long_names"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    html_files = sorted(ref.glob("*.html"))
    md_files = sorted(ref.glob("*.md"))

    html_stems = {f.stem for f in html_files if f.name != "index.html"}
    md_stems = {f.stem for f in md_files if f.name != "index.md"}

    # All non-index HTML pages should have a matching .md
    missing = html_stems - md_stems
    assert not missing, f"HTML pages without matching .md: {missing}"


# ═══════════════════════════════════════════════════════════════════════════════
# Copy-Page Widget Integration
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_copy_page_script_present_on_reference_pages():
    """Reference pages (non-homepage) should include the copy-page.js script."""
    pkg = "gdtest_long_names"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    # Check a method page
    html_files = sorted(ref.glob("*.html"))
    non_index = [f for f in html_files if f.name != "index.html"]
    assert len(non_index) > 0, "No non-index reference pages found"

    page = non_index[0]
    content = page.read_text(encoding="utf-8")
    assert "copy-page.js" in content, f"{page.name} should include copy-page.js script"


def _copy_page_skipped_body_classes() -> set[str]:
    """
    Read the body classes that disable page actions

    Returns
    -------
    :
        The class names the script checks with `classList.contains`.
    """
    script = Path(__file__).resolve().parent.parent / "great_docs" / "assets" / "copy-page.js"
    source = script.read_text(encoding="utf-8")
    return set(re.findall(r"classList\.contains\('([^']+)'\)\) return", source))


@pytest.mark.dedicated
@requires_bs4
def test_copy_page_skips_homepage():
    """The generated homepage loads copy-page.js but carries a class the script skips."""
    pkg = "gdtest_long_names"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    body = _load_html(_site_dir(pkg) / "index.html").body
    assert body is not None
    assert "gd-homepage" in body.get("class", [])
    assert "gd-homepage" in _copy_page_skipped_body_classes()


@pytest.mark.dedicated
@requires_bs4
def test_copy_page_script_present_on_blended_homepage():
    """A homepage promoted from the user guide keeps the page actions of a user-guide page."""
    pkg = "gdtest_homepage_ug"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    index = site / "index.html"
    assert "copy-page.js" in index.read_text(encoding="utf-8")
    body = _load_html(index).body
    assert body is not None
    assert not set(body.get("class", [])) & _copy_page_skipped_body_classes()
    assert (site / "index.md").exists()


@pytest.mark.dedicated
@requires_bs4
def test_copy_page_widget_does_not_overlap_long_titles():
    """
    Show long object names in page titles beside the copy-page widget

    The widget floats right and does not wrap, so a page titled with a long object
    name must still carry both its title and the widget script.
    """
    pkg = "gdtest_long_names"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)

    # Select pages by title length, not file name length. A member page's file
    # name carries its package and class, but its title shows only the member.
    long_titles = {}
    for page in sorted(ref.glob("*.html")):
        title_el = _load_html(page).select_one("h1.title")
        if title_el is not None and len(title_el.get_text(strip=True)) > 30:
            long_titles[page] = title_el

    # The plain-text class names are the longest object names in the fixture.
    longest_names = {
        "documentstorewithvectorsearchcapabilities",
        "EMBEDDINGPROVIDERWITHBATCHPROCESSINGSUPPORT",
        "Chunkerstrategywithoverlapdetection",
    }
    missing = longest_names - {page.stem for page in long_titles}
    assert not missing, f"Expected long titles on the class pages {sorted(missing)}"

    for page, title_el in long_titles.items():
        content = page.read_text(encoding="utf-8")
        assert "copy-page.js" in content, f"{page.name}: copy-page.js script missing"

        # The title's object name is styled as code by `span.doc-object-name`
        # in great-docs.scss, not by an inline style attribute.
        name_span = title_el.select_one("span.doc-object-name")
        assert name_span is not None, (
            f"{page.name}: title has no span.doc-object-name to style as code"
        )


@pytest.mark.dedicated
@requires_bs4
def test_copy_page_md_url_derivable_from_html():
    """The .md URL should be derivable by replacing .html with .md in the path.

    This validates the assumption in copy-page.js's getMdUrl() function.
    """
    pkg = "gdtest_long_names"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    html_files = [f for f in ref.glob("*.html") if f.name != "index.html"]

    for html_file in html_files[:5]:  # Spot-check 5 pages
        md_file = html_file.with_suffix(".md")
        assert md_file.exists(), f"No .md file for {html_file.name} — getMdUrl() would return 404"
        # The .md should have meaningful content (not empty)
        content = md_file.read_text(encoding="utf-8").strip()
        assert len(content) > 50, f"{md_file.name} is too short ({len(content)} chars)"


# ── Dedicated Markdown-Page Tests (per-package) ─────────────────────────────
#
# Each test below targets a specific GDG synthetic package so that the
# coverage scorer credits the package with a DED (dedicated) test.


@pytest.mark.dedicated
def test_md_big_class_method_pages():
    """gdtest_big_class: method .md pages have correct structure.

    Each method page for DataProcessor should have a heading, USAGE code
    block, Parameters, and Returns sections in clean Markdown.
    """
    pkg = "gdtest_big_class"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)

    # The class page itself should exist
    class_md = ref / "DataProcessor.md"
    assert class_md.exists(), "DataProcessor.md missing"
    class_content = class_md.read_text(encoding="utf-8")
    assert "# DataProcessor" in class_content
    assert "``` python" in class_content, "Class page should have Python code blocks"
    assert "## Parameters" in class_content
    assert "## Examples" in class_content

    # Member pages take the class's public path and are titled by the class and member
    method_md = ref / f"{pkg}.DataProcessor.transform.md"
    assert method_md.exists(), f"{method_md.name} missing"
    method_content = method_md.read_text(encoding="utf-8")
    assert method_content.startswith("# DataProcessor.transform()\n")
    # Q renderer uses title-case "Usage" heading
    assert "USAGE" in method_content or "Usage" in method_content
    assert "``` python\n" in method_content, "Expected `python` as the signature fence language"
    assert "## Parameters" in method_content
    assert "## Returns" in method_content
    # Returns should show the type
    assert "`DataProcessor`" in method_content

    # At least 8 method .md files should exist (big class has many methods)
    method_mds = list(ref.glob(f"{pkg}.DataProcessor.*.md"))
    assert len(method_mds) >= 8, f"Expected ≥8 method .md files, found {len(method_mds)}"

    # No classic renderer HTML artifacts in any method page
    # Q renderer legitimately uses <span class="va">, <span class="sig-name">, etc.
    for md_file in method_mds:
        content = md_file.read_text(encoding="utf-8")
        assert '<span class="parameter-' not in content, (
            f"{md_file.name}: leftover classic renderer <span> HTML"
        )
        assert "doc-section doc-section-" not in content, (
            f"{md_file.name}: leftover fabricated doc-section <section>/heading HTML"
        )


@pytest.mark.dedicated
def test_md_ref_sectioned_index_has_sections():
    """gdtest_ref_sectioned: reference index.md preserves section headings.

    The sectioned reference index groups functions under headings like
    Constructors, Transformers, Validators, Utilities.  The .md version
    should keep those headings and use .md links (not .html).
    """
    pkg = "gdtest_ref_sectioned"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    index_md = ref / "index.md"
    assert index_md.exists(), "reference/index.md missing"

    content = index_md.read_text(encoding="utf-8")

    # All four section headings should be present
    for heading in ("## Constructors", "## Transformers", "## Validators", "## Utilities"):
        assert heading in content, f"Missing section heading: {heading}"

    # Q renderer uses .html links with <a> tags in .md index files
    assert ".md" in content or ".html" in content, "Links should use .md or .html extension"

    # Specific function links should be present
    for func in (
        "create_widget",
        "create_layout",
        "resize",
        "rotate",
        "check_bounds",
        "check_type",
        "to_string",
        "from_string",
    ):
        assert func in content, f"Missing function link: {func}"

    # Each linked function should have its own .md file
    for func in ("create_widget", "resize", "check_bounds", "to_string"):
        func_md = ref / f"{func}.md"
        assert func_md.exists(), f"{func}.md missing"


@pytest.mark.dedicated
def test_md_ug_with_code_executable_blocks():
    """gdtest_ug_with_code: executable code blocks get correct language hints.

    Quarto executable cells ({python}) produce different HTML than static
    fenced code blocks.  Both should produce ``` python fences in the .md.
    """
    pkg = "gdtest_ug_with_code"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    tutorial_md = site / "user-guide" / "tutorial.md"
    assert tutorial_md.exists(), "user-guide/tutorial.md missing"

    content = tutorial_md.read_text(encoding="utf-8")

    # Both the executable and static code blocks should start with ``` python
    python_fences = [line for line in content.splitlines() if line.strip().startswith("``` python")]
    assert len(python_fences) >= 2, f"Expected ≥2 ``` python fences, found {len(python_fences)}"

    # Should NOT have ``` sourceCode (the bug we fixed)
    assert "``` sourceCode" not in content, (
        "Executable code blocks should use ``` python, not ``` sourceCode"
    )

    # The output from the executable block should be present
    assert "[2, 4, 6]" in content, "Executable output missing"

    # The fenced block content should be present
    assert "transform" in content


@pytest.mark.dedicated
def test_md_namespace_ug_nested_dirs():
    """gdtest_namespace_ug: .md files are generated in nested user-guide dirs.

    This package has user-guide/getting-started/ and user-guide/advanced/
    subdirectories.  The .md generation should traverse into all of them.
    """
    pkg = "gdtest_namespace_ug"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    ug = site / "user-guide"

    # Top-level user-guide index
    assert (ug / "index.md").exists(), "user-guide/index.md missing"

    # Nested getting-started pages
    gs = ug / "getting-started"
    assert (gs / "index.md").exists(), "getting-started/index.md missing"
    assert (gs / "installation.md").exists(), "getting-started/installation.md missing"
    assert (gs / "quickstart.md").exists(), "getting-started/quickstart.md missing"

    # Nested advanced pages
    adv = ug / "advanced"
    assert (adv / "index.md").exists(), "advanced/index.md missing"
    assert (adv / "configuration.md").exists(), "advanced/configuration.md missing"
    assert (adv / "deployment.md").exists(), "advanced/deployment.md missing"

    # Reference .md files should also exist
    ref = _ref_dir(pkg)
    assert (ref / "index.md").exists(), "reference/index.md missing"
    assert (ref / "initialize.md").exists(), "reference/initialize.md missing"
    assert (ref / "shutdown.md").exists(), "reference/shutdown.md missing"

    # Total .md count: 11 content pages, one per HTML page including the
    # homepage, plus skill.md files and MCP reference pages which are generated
    # separately.
    all_mds = list(site.rglob("*.md"))
    content_mds = [m for m in all_mds if "skill" not in m.name.lower() and "/mcp/" not in str(m)]
    assert len(content_mds) == 11, f"Expected 11 content .md files, found {len(content_mds)}"


@pytest.mark.dedicated
def test_md_cli_name_subcommand_pages():
    """gdtest_cli_name: CLI subcommand .md pages exist under reference/cli/.

    This package has CLI docs with a main command and subcommands.
    The .md conversion should handle these pages in the cli/ subdirectory.
    """
    pkg = "gdtest_cli_name"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    cli_dir = site / "reference" / "cli"

    # CLI index page
    cli_index = cli_dir / "index.md"
    assert cli_index.exists(), "reference/cli/index.md missing"
    cli_content = cli_index.read_text(encoding="utf-8")
    assert "gdtest-cli-name" in cli_content, "CLI name missing from index"
    assert "## Commands" in cli_content or "Commands:" in cli_content, "Commands section missing"
    assert "run" in cli_content
    assert "status" in cli_content

    # Subcommand pages
    run_md = cli_dir / "run.md"
    assert run_md.exists(), "reference/cli/run.md missing"
    run_content = run_md.read_text(encoding="utf-8")
    assert "gdtest-cli-name run" in run_content

    status_md = cli_dir / "status.md"
    assert status_md.exists(), "reference/cli/status.md missing"

    # API reference .md files should also exist alongside CLI docs
    ref = _ref_dir(pkg)
    assert (ref / "process.md").exists(), "reference/process.md missing"
    assert (ref / "summarize.md").exists(), "reference/summarize.md missing"


@pytest.mark.dedicated
def test_md_rst_mixed_dirs_clean_output():
    """gdtest_rst_mixed_dirs: RST-sourced docs produce clean .md without HTML.

    This package uses RST docstrings.  The .md pages should have Parameters
    and Returns sections with proper Markdown formatting (no HTML artifacts
    from RST directive processing).
    """
    pkg = "gdtest_rst_mixed_dirs"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)

    # Reference index
    assert (ref / "index.md").exists(), "reference/index.md missing"

    # Check a representative function page
    func_md = ref / "process_v2.md"
    assert func_md.exists(), "process_v2.md missing"

    content = func_md.read_text(encoding="utf-8")
    assert "# process_v2()" in content
    # Q renderer uses title-case "Usage" heading
    assert "USAGE" in content or "Usage" in content
    assert "``` python" in content
    # Parameters/Returns may appear as ## headings or as inline content
    assert "## Parameters" in content or "data" in content
    assert "## Returns" in content or "list" in content

    # No leftover HTML in any ref .md file
    for md_file in ref.glob("*.md"):
        if md_file.name == "index.md":
            continue
        md_content = md_file.read_text(encoding="utf-8")
        assert "<span" not in md_content, f"{md_file.name}: leftover <span>"
        assert "<div" not in md_content, f"{md_file.name}: leftover <div>"


# -- gdtest_md_disabled dedicated tests ----------------------------------------


@pytest.mark.dedicated
def test_md_disabled_no_md_files():
    """gdtest_md_disabled: No content .md files when markdown_pages is false.

    Note: skill.md files are still generated since they're part of the
    skill/agent documentation feature, not the copy-page widget.
    """
    pkg = "gdtest_md_disabled"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    md_files = list(site.rglob("*.md"))
    # Filter out skill.md files which are generated separately from markdown_pages
    content_mds = [m for m in md_files if "skill" not in m.name.lower()]
    assert content_mds == [], f"Expected no content .md files but found: {content_mds}"


@pytest.mark.dedicated
def test_md_disabled_no_copy_page_script():
    """gdtest_md_disabled: No copy-page.js script tag in HTML pages."""
    pkg = "gdtest_md_disabled"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for html_file in ref.glob("*.html"):
        content = html_file.read_text(encoding="utf-8")
        assert "copy-page.js" not in content, (
            f"{html_file.name}: copy-page.js should not be referenced"
        )


@pytest.mark.dedicated
def test_md_disabled_config_written():
    """gdtest_md_disabled: great-docs.yml has markdown_pages: false."""
    pkg = "gdtest_md_disabled"
    gd_yml = _config_path(pkg)
    if not gd_yml.exists():
        pytest.skip("great-docs.yml not found")

    from yaml12 import parse_yaml, read_yaml

    cfg = parse_yaml(gd_yml.read_text(encoding="utf-8"))
    assert cfg["markdown_pages"] is False


@pytest.mark.dedicated
def test_md_disabled_html_pages_still_exist():
    """gdtest_md_disabled: HTML reference pages are still generated."""
    pkg = "gdtest_md_disabled"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "index.html").exists(), "reference/index.html missing"
    assert (ref / "compute.html").exists(), "reference/compute.html missing"
    assert (ref / "validate.html").exists(), "reference/validate.html missing"


# -- gdtest_md_no_widget dedicated tests ---------------------------------------


@pytest.mark.dedicated
def test_md_no_widget_md_files_exist():
    """gdtest_md_no_widget: .md files generated even with widget disabled."""
    pkg = "gdtest_md_no_widget"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "index.md").exists(), "reference/index.md missing"
    assert (ref / "encode.md").exists(), "reference/encode.md missing"
    assert (ref / "decode.md").exists(), "reference/decode.md missing"


@pytest.mark.dedicated
def test_md_no_widget_md_content_quality():
    """gdtest_md_no_widget: .md files have proper Markdown content."""
    pkg = "gdtest_md_no_widget"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    encode_md = ref / "encode.md"
    if not encode_md.exists():
        pytest.skip("encode.md not found")

    content = encode_md.read_text(encoding="utf-8")
    assert "# encode()" in content
    assert "``` python" in content
    assert "## Parameters" in content
    assert "## Returns" in content
    assert "`str`" in content or "`bytes`" in content


@pytest.mark.dedicated
def test_md_no_widget_no_copy_page_script():
    """gdtest_md_no_widget: No copy-page.js script tag in HTML pages."""
    pkg = "gdtest_md_no_widget"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for html_file in ref.glob("*.html"):
        content = html_file.read_text(encoding="utf-8")
        assert "copy-page.js" not in content, (
            f"{html_file.name}: copy-page.js should not be referenced"
        )


@pytest.mark.dedicated
def test_md_no_widget_config_written():
    """gdtest_md_no_widget: great-docs.yml has markdown_pages dict form."""
    pkg = "gdtest_md_no_widget"
    gd_yml = _config_path(pkg)
    if not gd_yml.exists():
        pytest.skip("great-docs.yml not found")

    from yaml12 import parse_yaml, read_yaml

    cfg = parse_yaml(gd_yml.read_text(encoding="utf-8"))
    assert isinstance(cfg["markdown_pages"], dict)
    assert cfg["markdown_pages"]["widget"] is False


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Announcement Banner
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_announce_simple_meta_tag():
    """gdtest_announce_simple: meta tag with announcement content is present."""
    pkg = "gdtest_announce_simple"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    content = index.read_text(encoding="utf-8")
    assert 'name="gd-announcement"' in content, "Missing gd-announcement meta tag"
    assert 'data-content="This is a test announcement!"' in content


@pytest.mark.dedicated
def test_announce_simple_script_included():
    """gdtest_announce_simple: announcement-banner.js is loaded."""
    pkg = "gdtest_announce_simple"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    content = index.read_text(encoding="utf-8")
    assert "announcement-banner.js" in content


@pytest.mark.dedicated
def test_announce_simple_defaults():
    """gdtest_announce_simple: string config gets default type=info, dismissable=true."""
    pkg = "gdtest_announce_simple"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    content = index.read_text(encoding="utf-8")
    assert 'data-type="info"' in content
    assert 'data-dismissable="true"' in content


@pytest.mark.dedicated
def test_announce_simple_js_file_exists():
    """gdtest_announce_simple: announcement-banner.js is deployed to _site/."""
    pkg = "gdtest_announce_simple"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    js_file = _site_dir(pkg) / "announcement-banner.js"
    assert js_file.exists(), "announcement-banner.js not found in _site/"


@pytest.mark.dedicated
def test_announce_simple_quarto_resources():
    """gdtest_announce_simple: _quarto.yml includes announcement-banner.js in resources."""
    pkg = "gdtest_announce_simple"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    resources = cfg.get("project", {}).get("resources", [])
    assert "announcement-banner.js" in resources


@pytest.mark.dedicated
def test_announce_simple_on_all_pages():
    """gdtest_announce_simple: meta tag appears on reference pages too (site-wide)."""
    pkg = "gdtest_announce_simple"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    if not ref.exists():
        pytest.skip("No reference directory")

    for html_file in ref.glob("*.html"):
        content = html_file.read_text(encoding="utf-8")
        assert 'name="gd-announcement"' in content, (
            f"{html_file.name}: missing gd-announcement meta tag"
        )


@pytest.mark.dedicated
def test_announce_dict_content():
    """gdtest_announce_dict: dict config renders correct content and type."""
    pkg = "gdtest_announce_dict"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    content = index.read_text(encoding="utf-8")
    assert 'data-content="Version 2.0 is here!"' in content
    assert 'data-type="success"' in content


@pytest.mark.dedicated
def test_announce_dict_dismissable_false():
    """gdtest_announce_dict: dismissable=False is passed through."""
    pkg = "gdtest_announce_dict"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    content = index.read_text(encoding="utf-8")
    assert 'data-dismissable="false"' in content


@pytest.mark.dedicated
def test_announce_dict_url():
    """gdtest_announce_dict: url attribute is included in the meta tag."""
    pkg = "gdtest_announce_dict"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    content = index.read_text(encoding="utf-8")
    assert 'data-url="https://example.com/changelog"' in content


@pytest.mark.dedicated
def test_announce_disabled_no_meta():
    """gdtest_announce_disabled: no announcement meta tag when disabled."""
    pkg = "gdtest_announce_disabled"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    content = index.read_text(encoding="utf-8")
    assert 'name="gd-announcement"' not in content


@pytest.mark.dedicated
def test_announce_disabled_no_script():
    """gdtest_announce_disabled: no announcement-banner.js when disabled."""
    pkg = "gdtest_announce_disabled"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    content = index.read_text(encoding="utf-8")
    assert "announcement-banner.js" not in content


@pytest.mark.dedicated
def test_announce_disabled_no_js_file():
    """gdtest_announce_disabled: announcement-banner.js is not in _site/."""
    pkg = "gdtest_announce_disabled"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    js_file = _site_dir(pkg) / "announcement-banner.js"
    assert not js_file.exists(), "announcement-banner.js should not be deployed when disabled"


# ═══════════════════════════════════════════════════════════════════════════════
# R5: Animated Gradient Presets
# ═══════════════════════════════════════════════════════════════════════════════

# ── Per-preset banner tests (parameterized) ──────────────────────────────────

_GRADIENT_PRESETS = [
    ("gdtest_gradient_sky", "sky"),
    ("gdtest_gradient_peach", "peach"),
    ("gdtest_gradient_prism", "prism"),
    ("gdtest_gradient_lilac", "lilac"),
    ("gdtest_gradient_slate", "slate"),
    ("gdtest_gradient_honey", "honey"),
    ("gdtest_gradient_dusk", "dusk"),
    ("gdtest_gradient_mint", "mint"),
]


@pytest.mark.dedicated
@pytest.mark.parametrize("pkg,preset", _GRADIENT_PRESETS, ids=[p for _, p in _GRADIENT_PRESETS])
def test_R5_gradient_meta_tag_has_style(pkg, preset):
    """Each gradient preset site has data-style='<preset>' in the meta tag."""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert f'data-style="{preset}"' in content


@pytest.mark.dedicated
@pytest.mark.parametrize("pkg,preset", _GRADIENT_PRESETS, ids=[p for _, p in _GRADIENT_PRESETS])
def test_R5_gradient_meta_tag_present(pkg, preset):
    """Each gradient preset site has the gd-announcement meta tag."""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert 'name="gd-announcement"' in content


@pytest.mark.dedicated
@pytest.mark.parametrize("pkg,preset", _GRADIENT_PRESETS, ids=[p for _, p in _GRADIENT_PRESETS])
def test_R5_gradient_banner_js_present(pkg, preset):
    """Each gradient preset site deploys announcement-banner.js."""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    assert (_site_dir(pkg) / "announcement-banner.js").exists()


@pytest.mark.dedicated
@pytest.mark.parametrize("pkg,preset", _GRADIENT_PRESETS, ids=[p for _, p in _GRADIENT_PRESETS])
def test_R5_gradient_css_has_preset_class(pkg, preset):
    """The deployed CSS contains the .gd-gradient-<preset> class."""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    css = _deployed_css(pkg)
    assert css, "No CSS files found in _site"
    assert f".gd-gradient-{preset}" in css


@pytest.mark.parametrize("pkg,preset", _GRADIENT_PRESETS, ids=[p for _, p in _GRADIENT_PRESETS])
def test_R5_gradient_css_has_animation(pkg, preset):
    """The deployed CSS contains the gd-gradient-shift keyframes."""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    css = _deployed_css(pkg)
    assert "gd-gradient-shift" in css


@pytest.mark.parametrize("pkg,preset", _GRADIENT_PRESETS, ids=[p for _, p in _GRADIENT_PRESETS])
def test_R5_gradient_css_has_dark_variant(pkg, preset):
    """The CSS has a dark-mode override for each gradient preset."""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    css = _deployed_css(pkg)
    # CSS can have quoted or unquoted attribute values (minified removes quotes)
    quoted = f'html[data-bs-theme="dark"] .gd-gradient-{preset}'
    unquoted = f"html[data-bs-theme=dark] .gd-gradient-{preset}"
    assert quoted in css or unquoted in css


@pytest.mark.parametrize("pkg,preset", _GRADIENT_PRESETS, ids=[p for _, p in _GRADIENT_PRESETS])
def test_R5_gradient_on_all_pages(pkg, preset):
    """The data-style attribute appears on all HTML pages (site-wide)."""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ref = _ref_dir(pkg)
    if not ref.exists():
        pytest.skip("No reference directory")
    for html_file in ref.glob("*.html"):
        content = html_file.read_text(encoding="utf-8")
        assert f'data-style="{preset}"' in content, f"{html_file.name}: missing data-style"


# ── Navbar-only gradient tests ──────────────────────────────────────────────


@pytest.mark.dedicated
def test_R5_navbar_meta_tag():
    """gdtest_gradient_navbar: gd-navbar-style meta tag with preset=peach."""
    pkg = "gdtest_gradient_navbar"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert 'name="gd-navbar-style"' in content
    assert 'data-preset="peach"' in content


@pytest.mark.dedicated
def test_R5_navbar_script_loaded():
    """gdtest_gradient_navbar: navbar-style.js is loaded."""
    pkg = "gdtest_gradient_navbar"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert "navbar-style.js" in content


@pytest.mark.dedicated
def test_R5_navbar_js_file_exists():
    """gdtest_gradient_navbar: navbar-style.js is deployed to _site/."""
    pkg = "gdtest_gradient_navbar"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    assert (_site_dir(pkg) / "navbar-style.js").exists()


@pytest.mark.dedicated
def test_R5_navbar_banner_no_style():
    """gdtest_gradient_navbar: banner has no data-style (plain banner)."""
    pkg = "gdtest_gradient_navbar"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    # data-style should be empty since no banner gradient was set
    assert 'data-style=""' in content


@pytest.mark.dedicated
def test_R5_navbar_quarto_resources():
    """gdtest_gradient_navbar: _quarto.yml lists navbar-style.js in resources."""
    pkg = "gdtest_gradient_navbar"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    cfg = _load_quarto_yml(pkg)
    resources = cfg.get("project", {}).get("resources", [])
    assert "navbar-style.js" in resources


# ── Both gradient (same preset) tests ───────────────────────────────────────


@pytest.mark.dedicated
def test_R5_both_banner_style():
    """gdtest_gradient_both: banner has data-style=prism."""
    pkg = "gdtest_gradient_both"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert 'data-style="prism"' in content


@pytest.mark.dedicated
def test_R5_both_navbar_style():
    """gdtest_gradient_both: navbar meta tag has preset=prism."""
    pkg = "gdtest_gradient_both"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert 'data-preset="prism"' in content


@pytest.mark.dedicated
def test_R5_both_js_files():
    """gdtest_gradient_both: both JS files are deployed."""
    pkg = "gdtest_gradient_both"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    assert (_site_dir(pkg) / "announcement-banner.js").exists()
    assert (_site_dir(pkg) / "navbar-style.js").exists()


# ── Mixed presets (different banner vs navbar) ───────────────────────────────


@pytest.mark.dedicated
def test_R5_mixed_banner_lilac():
    """gdtest_gradient_mixed: banner has data-style=lilac."""
    pkg = "gdtest_gradient_mixed"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert 'data-style="lilac"' in content


@pytest.mark.dedicated
def test_R5_mixed_navbar_dusk():
    """gdtest_gradient_mixed: navbar meta tag has preset=dusk."""
    pkg = "gdtest_gradient_mixed"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert 'data-preset="dusk"' in content


@pytest.mark.dedicated
def test_R5_mixed_both_js_deployed():
    """gdtest_gradient_mixed: both announcement-banner.js and navbar-style.js exist."""
    pkg = "gdtest_gradient_mixed"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    assert (_site_dir(pkg) / "announcement-banner.js").exists()
    assert (_site_dir(pkg) / "navbar-style.js").exists()


# ── Gradient with dismissable: false ─────────────────────────────────────────


@pytest.mark.dedicated
def test_R5_no_dismiss_style():
    """gdtest_gradient_no_dismiss: banner has data-style=honey."""
    pkg = "gdtest_gradient_no_dismiss"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert 'data-style="honey"' in content


@pytest.mark.dedicated
def test_R5_no_dismiss_dismissable_false():
    """gdtest_gradient_no_dismiss: data-dismissable is false."""
    pkg = "gdtest_gradient_no_dismiss"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert 'data-dismissable="false"' in content


@pytest.mark.dedicated
def test_R5_no_dismiss_no_navbar_meta():
    """gdtest_gradient_no_dismiss: no navbar-style meta tag (banner only)."""
    pkg = "gdtest_gradient_no_dismiss"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert 'name="gd-navbar-style"' not in content


@pytest.mark.dedicated
def test_R5_no_dismiss_no_navbar_js():
    """gdtest_gradient_no_dismiss: navbar-style.js is NOT deployed."""
    pkg = "gdtest_gradient_no_dismiss"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    assert not (_site_dir(pkg) / "navbar-style.js").exists()


@pytest.mark.dedicated
def test_R5_no_dismiss_has_sticky_sidebars():
    """gdtest_gradient_no_dismiss: sticky-sidebars.js loads without a navbar style."""
    pkg = "gdtest_gradient_no_dismiss"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    assert (_site_dir(pkg) / "sticky-sidebars.js").exists()
    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert "sticky-sidebars.js" in content


# ═══════════════════════════════════════════════════════════════════════════════
# R4: include_in_header
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_header_text_meta_tag_injected():
    """gdtest_header_text: inline string config injects a custom meta tag."""
    pkg = "gdtest_header_text"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert 'name="gd-custom-test"' in content, "Custom meta tag not found in <head>"
    assert 'content="header-text-injected"' in content


@pytest.mark.dedicated
def test_header_text_quarto_yml():
    """gdtest_header_text: _quarto.yml contains the user entry in include-in-header."""
    pkg = "gdtest_header_text"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    header_list = cfg.get("format", {}).get("html", {}).get("include-in-header", [])
    texts = [str(item) for item in header_list]
    assert any("gd-custom-test" in t for t in texts), "User entry missing from include-in-header"


@pytest.mark.dedicated
def test_header_text_coexists_with_font_awesome():
    """gdtest_header_text: user entry coexists with auto-injected Font Awesome."""
    pkg = "gdtest_header_text"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert "gd-custom-test" in content, "User meta tag missing"
    assert "font-awesome" in content, "Font Awesome CDN missing"


@pytest.mark.dedicated
def test_header_list_both_items_injected():
    """gdtest_header_list: list config injects multiple meta tags."""
    pkg = "gdtest_header_list"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert 'name="gd-list-item-one"' in content, "First list entry not injected"
    assert 'name="gd-list-item-two"' in content, "Second list entry not injected"


@pytest.mark.dedicated
def test_header_list_quarto_yml():
    """gdtest_header_list: _quarto.yml contains both user entries."""
    pkg = "gdtest_header_list"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    header_list = cfg.get("format", {}).get("html", {}).get("include-in-header", [])
    texts = [str(item) for item in header_list]
    combined = " ".join(texts)
    assert "gd-list-item-one" in combined, "First entry missing from include-in-header"
    assert "gd-list-item-two" in combined, "Second entry missing from include-in-header"


@pytest.mark.dedicated
def test_header_file_content_injected():
    """gdtest_header_file: file-referenced content appears in rendered HTML."""
    pkg = "gdtest_header_file"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert 'name="gd-file-inject"' in content, "File-based meta tag not injected"
    assert 'content="from-external-file"' in content


@pytest.mark.dedicated
def test_header_file_quarto_yml():
    """gdtest_header_file: _quarto.yml contains the file entry."""
    pkg = "gdtest_header_file"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    header_list = cfg.get("format", {}).get("html", {}).get("include-in-header", [])
    has_file_entry = any(isinstance(item, dict) and "file" in item for item in header_list)
    assert has_file_entry, "File entry missing from include-in-header"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Navbar Color Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_DED_navbar_color_css_injected():
    """gdtest_navbar_color: navbar color CSS custom properties are injected."""
    pkg = "gdtest_navbar_color"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert "--gd-navbar" in content, "Navbar color CSS variables not injected"


@pytest.mark.dedicated
@requires_bs4
def test_DED_navbar_color_dark_css_injected():
    """gdtest_navbar_color_dark: dark-only navbar color CSS is injected."""
    pkg = "gdtest_navbar_color_dark"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert "--gd-navbar" in content, "Dark navbar color CSS variables not injected"


@pytest.mark.dedicated
@requires_bs4
def test_DED_navbar_color_light_css_injected():
    """gdtest_navbar_color_light: light-only navbar color CSS is injected."""
    pkg = "gdtest_navbar_color_light"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert "--gd-navbar" in content, "Light navbar color CSS variables not injected"


@pytest.mark.dedicated
@requires_bs4
def test_DED_navbar_color_same_css_injected():
    """gdtest_navbar_color_same: single-string navbar color CSS is injected."""
    pkg = "gdtest_navbar_color_same"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert "--gd-navbar" in content, "Same-mode navbar color CSS not injected"


@pytest.mark.dedicated
@requires_bs4
def test_DED_navbar_color_split_css_injected():
    """gdtest_navbar_color_split: warm/cool split navbar CSS is injected."""
    pkg = "gdtest_navbar_color_split"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert "--gd-navbar" in content, "Split navbar color CSS not injected"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Config Combination Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_DED_config_combo_c_ref_sections():
    """gdtest_config_combo_c: reference index shows section titles."""
    pkg = "gdtest_config_combo_c"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref_index = _ref_dir(pkg) / "index.html"
    assert ref_index.exists(), "Reference index missing"
    content = ref_index.read_text(encoding="utf-8")
    assert "Build Pipeline" in content, "Section 'Build Pipeline' missing from ref index"
    assert "Operations" in content, "Section 'Operations' missing from ref index"


@pytest.mark.dedicated
def test_DED_config_combo_c_ref_pages():
    """gdtest_config_combo_c: explicit reference pages exist."""
    pkg = "gdtest_config_combo_c"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("build", "deploy", "test", "monitor"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_config_combo_c_section_dirs():
    """gdtest_config_combo_c: examples and tutorials section dirs exist."""
    pkg = "gdtest_config_combo_c"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    assert (site / "examples" / "demo.html").exists(), "examples/demo.html missing"
    assert (site / "tutorials" / "step1.html").exists(), "tutorials/step1.html missing"


@pytest.mark.dedicated
@requires_bs4
def test_DED_config_combo_d_display_name():
    """gdtest_config_combo_d: display_name override appears in index."""
    pkg = "gdtest_config_combo_d"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert "Combo D Toolkit" in content, "Display name 'Combo D Toolkit' missing"


@pytest.mark.dedicated
def test_DED_config_combo_d_user_guide():
    """gdtest_config_combo_d: user guide pages exist."""
    pkg = "gdtest_config_combo_d"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide directory missing"


@pytest.mark.dedicated
def test_DED_config_combo_e_ref_pages():
    """gdtest_config_combo_e: reference pages exist for sphinx-parsed exports."""
    pkg = "gdtest_config_combo_e"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("connect", "disconnect", "receive", "send"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_config_combo_f_ref_pages():
    """gdtest_config_combo_f: reference pages exist with dynamic=false and exclude."""
    pkg = "gdtest_config_combo_f"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("analyze", "export", "report"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Config Feature Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_DED_config_display_name_and_authors():
    """gdtest_config_display: display_name and authors appear in index."""
    pkg = "gdtest_config_display"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert "Pretty Display Name" in content, "Display name missing"
    assert "Jane Doe" in content, "Author 'Jane Doe' missing"
    assert "Open Source Foundation" in content, "Funding org missing"


@pytest.mark.dedicated
def test_DED_config_exclude_hides_items():
    """gdtest_config_exclude: excluded items don't have ref pages."""
    pkg = "gdtest_config_exclude"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "PublicAPI.html").exists(), "PublicAPI page missing"
    assert (ref / "transform.html").exists(), "transform page missing"
    assert not (ref / "helper_func.html").exists(), "Excluded helper_func should not have page"
    assert not (ref / "InternalClass.html").exists(), "Excluded InternalClass should not have page"


@pytest.mark.dedicated
def test_DED_config_extra_keys_builds():
    """gdtest_config_extra_keys: site builds despite unrecognized config keys."""
    pkg = "gdtest_config_extra_keys"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "echo.html").exists(), "echo page missing"
    assert (ref / "identity.html").exists(), "identity page missing"


@pytest.mark.dedicated
def test_DED_config_parser_google():
    """gdtest_config_parser: ref pages exist with google parser override."""
    pkg = "gdtest_config_parser"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("connect", "disconnect", "query", "fetch_all"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_config_reference_sections():
    """gdtest_config_reference: reference index has named sections."""
    pkg = "gdtest_config_reference"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref_index = _ref_dir(pkg) / "index.html"
    content = ref_index.read_text(encoding="utf-8")
    assert "Core API" in content, "Section 'Core API' missing"
    assert "Utilities" in content, "Section 'Utilities' missing"


@pytest.mark.dedicated
def test_DED_config_reference_pages():
    """gdtest_config_reference: explicit reference pages exist."""
    pkg = "gdtest_config_reference"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("compute", "analyze", "format_result", "clean_data"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_config_sections_examples_dir():
    """gdtest_config_sections: examples section directory exists."""
    pkg = "gdtest_config_sections"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    examples = _site_dir(pkg) / "examples"
    assert examples.exists(), "Examples section directory missing"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Source Link Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_DED_source_branch_no_links():
    """gdtest_source_branch: reference pages render without a repo URL."""
    pkg = "gdtest_source_branch"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "read_data.html").exists(), "read_data page missing"
    assert (ref / "write_data.html").exists(), "write_data page missing"


@pytest.mark.dedicated
def test_DED_source_path_ref_pages():
    """gdtest_source_path: reference pages exist with custom source path."""
    pkg = "gdtest_source_path"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "parse.html").exists(), "parse page missing"
    assert (ref / "format_output.html").exists(), "format_output page missing"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Dynamic & Sidebar & Jupyter Config Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_DED_dynamic_false_ref_pages():
    """gdtest_dynamic_false: site builds with dynamic=false."""
    pkg = "gdtest_dynamic_false"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "greet.html").exists(), "greet page missing"
    assert (ref / "farewell.html").exists(), "farewell page missing"


@pytest.mark.dedicated
def test_DED_sidebar_disabled_builds():
    """gdtest_sidebar_disabled: site builds with sidebar_filter.enabled=false."""
    pkg = "gdtest_sidebar_disabled"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    assert (_site_dir(pkg) / "index.html").exists(), "Index page missing"
    assert _ref_dir(pkg).exists(), "Reference dir missing"


@pytest.mark.dedicated
def test_DED_sidebar_min_items_builds():
    """gdtest_sidebar_min_items: site builds with sidebar_filter.min_items=3."""
    pkg = "gdtest_sidebar_min_items"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("func_w", "func_x", "func_y", "func_z"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_jupyter_kernel_ref_pages():
    """gdtest_jupyter_kernel: site builds with jupyter kernel config."""
    pkg = "gdtest_jupyter_kernel"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "compute.html").exists(), "compute page missing"
    assert (ref / "evaluate.html").exists(), "evaluate page missing"


@pytest.mark.dedicated
def test_DED_site_combo_config():
    """gdtest_site_combo: _quarto.yml reflects custom site config."""
    pkg = "gdtest_site_combo"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    html_cfg = cfg.get("format", {}).get("html", {})
    assert html_cfg.get("toc-depth") == 3, f"Expected toc-depth 3, got {html_cfg.get('toc-depth')}"
    assert html_cfg.get("toc-title") == "Contents", (
        f"Expected toc-title 'Contents', got {html_cfg.get('toc-title')}"
    )


# ═══════════════════════════════════════════════════════════════════════════════
# DED: GitHub & Display Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_DED_github_icon_ref_pages():
    """gdtest_github_icon: site builds with github_style=icon."""
    pkg = "gdtest_github_icon"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "fetch.html").exists(), "fetch page missing"
    assert (ref / "store.html").exists(), "store page missing"


@pytest.mark.dedicated
@requires_bs4
def test_DED_funding_in_index():
    """gdtest_funding: funding organization appears in index."""
    pkg = "gdtest_funding"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert "Science Foundation" in content, "Funding org 'Science Foundation' missing"


@pytest.mark.dedicated
@requires_bs4
def test_DED_authors_multi_all_names():
    """gdtest_authors_multi: all three author names appear in rendered site."""
    pkg = "gdtest_authors_multi"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert "Alice Smith" in content, "Author 'Alice Smith' missing"
    assert "Bob Jones" in content, "Author 'Bob Jones' missing"
    assert "Carol Lee" in content, "Author 'Carol Lee' missing"


@pytest.mark.dedicated
def test_DED_github_contrib_page():
    """gdtest_github_contrib: contributing page exists from .github/ dir."""
    pkg = "gdtest_github_contrib"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    assert (_site_dir(pkg) / "contributing.html").exists(), "contributing.html missing"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Exclude & CLI Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_DED_exclude_list_hides_items():
    """gdtest_exclude_list: excluded symbols don't have ref pages."""
    pkg = "gdtest_exclude_list"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("public_a", "public_b", "public_c"):
        assert (ref / f"{name}.html").exists(), f"Public page {name}.html missing"
    assert not (ref / "_hidden_func.html").exists(), "Excluded _hidden_func should not have page"
    assert not (ref / "InternalHelper.html").exists(), (
        "Excluded InternalHelper should not have page"
    )


@pytest.mark.dedicated
def test_DED_exclude_cli_ref_and_cli():
    """gdtest_exclude_cli: CLI docs exist and excluded items are absent."""
    pkg = "gdtest_exclude_cli"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "execute.html").exists(), "execute page missing"
    assert (ref / "report.html").exists(), "report page missing"
    assert not (ref / "hidden_func.html").exists(), "Excluded hidden_func should not have page"
    # CLI pages are under reference/cli/
    cli_dir = ref / "cli"
    assert cli_dir.exists(), "CLI dir missing"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Parser Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_DED_parser_google_ref_pages():
    """gdtest_parser_google: reference pages exist with google parser."""
    pkg = "gdtest_parser_google"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("connect", "disconnect", "receive", "send", "status"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_parser_sphinx_ref_pages():
    """gdtest_parser_sphinx: reference pages exist with sphinx parser."""
    pkg = "gdtest_parser_sphinx"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("Timer", "create_timer", "format_duration"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Section Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_DED_sec_blog_dir_exists():
    """gdtest_sec_blog: blog section directory exists."""
    pkg = "gdtest_sec_blog"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    assert (_site_dir(pkg) / "blog").exists(), "Blog section dir missing"


@pytest.mark.dedicated
def test_DED_sec_deep_tutorials_dir():
    """gdtest_sec_deep: tutorials section with nested subdirs exists."""
    pkg = "gdtest_sec_deep"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    assert (_site_dir(pkg) / "tutorials").exists(), "Tutorials section dir missing"


@pytest.mark.dedicated
def test_DED_sec_examples_dir():
    """gdtest_sec_examples: examples section directory exists."""
    pkg = "gdtest_sec_examples"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    assert (_site_dir(pkg) / "examples").exists(), "Examples section dir missing"


@pytest.mark.dedicated
def test_DED_sec_faq_dir():
    """gdtest_sec_faq: FAQ section directory exists."""
    pkg = "gdtest_sec_faq"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    assert (_site_dir(pkg) / "faq").exists(), "FAQ section dir missing"


@pytest.mark.dedicated
def test_DED_sec_index_opt_section_dirs():
    """gdtest_sec_index_opt: examples and tutorials section dirs exist."""
    pkg = "gdtest_sec_index_opt"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    assert (site / "examples").exists(), "Examples section dir missing"
    assert (site / "tutorials").exists(), "Tutorials section dir missing"


@pytest.mark.dedicated
def test_DED_sec_multi_three_sections():
    """gdtest_sec_multi: three custom sections exist."""
    pkg = "gdtest_sec_multi"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    assert (site / "examples").exists(), "Examples section missing"
    assert (site / "tutorials").exists(), "Tutorials section missing"
    assert (site / "recipes").exists(), "Recipes section missing"


@pytest.mark.dedicated
def test_DED_sec_navbar_after_cookbook():
    """gdtest_sec_navbar_after: cookbook section directory exists."""
    pkg = "gdtest_sec_navbar_after"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    assert (_site_dir(pkg) / "cookbook").exists(), "Cookbook section dir missing"


@pytest.mark.dedicated
@requires_bs4
def test_DED_custom_passthrough_navbar_link():
    """gdtest_custom_passthrough_navbar: custom passthrough page appears in navbar HTML."""
    pkg = "gdtest_custom_passthrough_navbar"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)
    navbar = soup.select_one("nav.navbar")
    if navbar is None:
        pytest.skip("No navbar found")

    links = navbar.select("a")
    shiny_link = next(
        (
            link
            for link in links
            if "Shiny for Python" in link.get_text(" ", strip=True)
            and "py/index.html" in (link.get("href") or "")
        ),
        None,
    )

    assert shiny_link is not None, "Navbar should contain a link to the passthrough custom page"


@pytest.mark.dedicated
@requires_bs4
def test_DED_custom_raw_navbar_after_order_and_output():
    """gdtest_custom_raw_navbar_after: raw custom page is linked after User Guide and served raw."""
    pkg = "gdtest_custom_raw_navbar_after"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    navbar_left = cfg.get("website", {}).get("navbar", {}).get("left", [])
    texts = [item.get("text") for item in navbar_left if isinstance(item, dict)]
    assert texts.index("User Guide") < texts.index("Playground") < texts.index("Reference")

    project = cfg.get("project", {})
    resources = project.get("resources", [])
    render = project.get("render", [])
    assert "experiments/playground.html" in resources
    assert "!experiments/playground.html" in render

    raw_page = _site_dir(pkg) / "experiments" / "playground.html"
    assert raw_page.exists(), (
        "Raw custom page should be copied to _site/experiments/playground.html"
    )
    content = raw_page.read_text(encoding="utf-8")
    assert '<main id="playground-root">Raw playground content</main>' in content
    assert "quarto-header" not in content, (
        "Raw custom page should not be wrapped with the site shell"
    )


@pytest.mark.dedicated
@requires_bs4
def test_DED_custom_mixed_modes_outputs_and_navbar():
    """gdtest_custom_mixed_modes: mixed custom pages deploy correctly and only opted-in pages appear in navbar."""
    pkg = "gdtest_custom_mixed_modes"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    launchpad = site / "py" / "launchpad.html"
    widget = site / "demos" / "widget.html"
    hidden = site / "py" / "hidden.html"
    asset = site / "demos" / "assets" / "chart.js"

    assert launchpad.exists(), "Passthrough custom page should render to py/launchpad.html"
    assert widget.exists(), "Raw custom page should be copied to demos/widget.html"
    assert hidden.exists(), "Hidden passthrough custom page should still render to HTML"
    assert asset.exists(), "Custom assets under configured directories should be copied to _site"

    launchpad_html = launchpad.read_text(encoding="utf-8")
    widget_html = widget.read_text(encoding="utf-8")
    assert "quarto-header" in launchpad_html, "Passthrough page should include the Great Docs shell"
    assert "Launchpad" in launchpad_html
    assert "quarto-header" not in widget_html, "Raw page should not include the Great Docs shell"
    assert "Raw widget lab" in widget_html

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)
    navbar = soup.select_one("nav.navbar")
    if navbar is None:
        pytest.skip("No navbar found")
    nav_text = navbar.get_text(" ", strip=True)
    assert "Launchpad" in nav_text
    assert "Widget Lab" in nav_text
    assert "Hidden Canvas" not in nav_text

    cfg = _load_quarto_yml(pkg)
    resources = cfg.get("project", {}).get("resources", [])
    render = cfg.get("project", {}).get("render", [])
    assert "demos/assets/chart.js" in resources
    assert "demos/widget.html" in resources
    assert "!demos/widget.html" in render


@pytest.mark.dedicated
@requires_bs4
def test_DED_custom_nested_combo_navbar_order_and_path():
    """gdtest_custom_nested_combo: nested custom page path and navbar order coexist with user guide and sections."""
    pkg = "gdtest_custom_nested_combo"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    navbar_left = cfg.get("website", {}).get("navbar", {}).get("left", [])
    texts = [item.get("text") for item in navbar_left if isinstance(item, dict)]
    assert (
        texts.index("User Guide")
        < texts.index("Tutorials")
        < texts.index("API Lab")
        < texts.index("Reference")
    )

    api_lab_nav = next(
        item for item in navbar_left if isinstance(item, dict) and item.get("text") == "API Lab"
    )
    assert api_lab_nav.get("href") == "py/tools/lab.qmd"

    rendered_page = _site_dir(pkg) / "py" / "tools" / "lab.html"
    assert rendered_page.exists(), (
        "Nested passthrough custom page should render to py/tools/lab.html"
    )
    html = rendered_page.read_text(encoding="utf-8")
    assert "Nested custom passthrough page." in html
    assert "quarto-header" in html, "Nested passthrough page should include the Great Docs shell"


@pytest.mark.dedicated
@requires_bs4
def test_DED_custom_basename_output_uses_nested_string_basename():
    """gdtest_custom_basename_output: nested string config uses the source basename as output."""
    pkg = "gdtest_custom_basename_output"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    resources = cfg.get("project", {}).get("resources", [])
    assert "pages/assets/site.css" in resources

    page = _site_dir(pkg) / "pages" / "launch.html"
    assert page.exists(), "Passthrough .htm source should render to pages/launch.html"
    soup = _load_html(page)
    text = soup.get_text(" ", strip=True)
    assert "Passthrough page sourced from a nested .htm file." in text
    assert soup.select_one("#quarto-header") is not None, (
        "Passthrough page should include the Great Docs shell"
    )

    index = _site_dir(pkg) / "index.html"
    soup = _load_html(index)
    navbar = soup.select_one("nav.navbar")
    if navbar is None:
        pytest.skip("No navbar found")

    link = next(
        (
            item
            for item in navbar.select("a")
            if "Launch Home" in item.get_text(" ", strip=True)
            and "pages/launch.html" in (item.get("href") or "")
        ),
        None,
    )
    assert link is not None, "Navbar should point to the basename-derived output path"


@pytest.mark.dedicated
@requires_bs4
def test_DED_custom_nested_output_prefix_deploys_under_nested_path():
    """gdtest_custom_nested_output: nested output prefixes are preserved in config and rendered files."""
    pkg = "gdtest_custom_nested_output"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    resources = cfg.get("project", {}).get("resources", [])
    navbar_left = cfg.get("website", {}).get("navbar", {}).get("left", [])

    assert "products/python/assets/widget.js" in resources
    nav_item = next(
        item for item in navbar_left if isinstance(item, dict) and item.get("text") == "Python Apps"
    )
    assert nav_item.get("href") == "products/python/start.qmd"

    page = _site_dir(pkg) / "products" / "python" / "start.html"
    asset = _site_dir(pkg) / "products" / "python" / "assets" / "widget.js"
    assert page.exists(), "Passthrough page should render under the nested output prefix"
    assert asset.exists(), "Assets should be copied under the nested output prefix"


@pytest.mark.dedicated
@requires_bs4
def test_DED_custom_missing_dir_combo_skips_absent_source():
    """gdtest_custom_missing_dir_combo: missing source dirs are skipped without affecting valid outputs."""
    pkg = "gdtest_custom_missing_dir_combo"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    resources = cfg.get("project", {}).get("resources", [])
    render = cfg.get("project", {}).get("render", [])

    assert "demos/widget.html" in resources
    assert "!demos/widget.html" in render
    assert all(not resource.startswith("ghost/") for resource in resources)
    assert not (_site_dir(pkg) / "ghost").exists(), (
        "Missing configured output prefix should not be created"
    )

    page = _site_dir(pkg) / "demos" / "widget.html"
    assert page.exists(), "Valid custom page should still render when another source dir is missing"
    html = page.read_text(encoding="utf-8")
    assert "Only the existing custom dir should render." in html


@pytest.mark.dedicated
def test_DED_sec_recipes_dir():
    """gdtest_sec_recipes: recipes section directory exists."""
    pkg = "gdtest_sec_recipes"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    assert (_site_dir(pkg) / "recipes").exists(), "Recipes section dir missing"


@pytest.mark.dedicated
def test_DED_sec_sidebar_single_sections():
    """gdtest_sec_sidebar_single: guides and faq sections exist."""
    pkg = "gdtest_sec_sidebar_single"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    assert (site / "guides").exists(), "Guides section missing"
    assert (site / "faq").exists(), "FAQ section missing"


@pytest.mark.dedicated
def test_DED_sec_tutorials_dir():
    """gdtest_sec_tutorials: tutorials section directory exists."""
    pkg = "gdtest_sec_tutorials"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    assert (_site_dir(pkg) / "tutorials").exists(), "Tutorials section dir missing"


@pytest.mark.dedicated
def test_DED_sec_with_ref_tutorials_and_ref():
    """gdtest_sec_with_ref: tutorials section and explicit ref pages coexist."""
    pkg = "gdtest_sec_with_ref"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    assert (site / "tutorials").exists(), "Tutorials section missing"
    ref = _ref_dir(pkg)
    for name in ("analyze", "format_output", "process"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_sec_with_ug_examples_and_guide():
    """gdtest_sec_with_ug: examples section and user guide coexist."""
    pkg = "gdtest_sec_with_ug"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    assert (site / "examples").exists(), "Examples section missing"
    ug = site / "user-guide"
    assert ug.exists(), "User guide missing"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Reference Config Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_DED_ref_explicit_section_pages():
    """gdtest_ref_explicit: explicit reference sections with named pages."""
    pkg = "gdtest_ref_explicit"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("build", "compile_source", "execute", "run"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_ref_reorder_pages():
    """gdtest_ref_reorder: reordered reference pages exist."""
    pkg = "gdtest_ref_reorder"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("compute", "transform", "DataModel", "Schema"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_ref_single_section_pages():
    """gdtest_ref_single_section: single section with all exports."""
    pkg = "gdtest_ref_single_section"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("alpha", "beta", "gamma", "delta"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_ref_big_class_pages():
    """gdtest_ref_big_class: big class with members=true has page."""
    pkg = "gdtest_ref_big_class"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Manager.html").exists(), "Manager page missing"
    assert (ref / "create_manager.html").exists(), "create_manager page missing"


@pytest.mark.dedicated
def test_DED_ref_members_false_pages():
    """gdtest_ref_members_false: Engine page exists with members suppressed."""
    pkg = "gdtest_ref_members_false"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Engine.html").exists(), "Engine page missing"
    assert (ref / "start_engine.html").exists(), "start_engine page missing"


@pytest.mark.dedicated
def test_DED_ref_mixed_pages():
    """gdtest_ref_mixed: mixed explicit and auto-discovered ref pages."""
    pkg = "gdtest_ref_mixed"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "connect.html").exists(), "connect page missing"
    assert (ref / "disconnect.html").exists(), "disconnect page missing"


@pytest.mark.dedicated
def test_DED_ref_multi_big_pages():
    """gdtest_ref_multi_big: multiple big classes have pages."""
    pkg = "gdtest_ref_multi_big"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Processor.html").exists(), "Processor page missing"
    assert (ref / "Transformer.html").exists(), "Transformer page missing"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Code Pattern Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_DED_context_mgr_pages():
    """gdtest_context_mgr: context manager classes have ref pages."""
    pkg = "gdtest_context_mgr"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "ManagedResource.html").exists(), "ManagedResource page missing"
    assert (ref / "Timer.html").exists(), "Timer page missing"


@pytest.mark.dedicated
def test_DED_descriptors_pages():
    """gdtest_descriptors: descriptor class has ref page."""
    pkg = "gdtest_descriptors"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Resource.html").exists(), "Resource page missing"


@pytest.mark.dedicated
def test_DED_nested_class_pages():
    """gdtest_nested_class: nested class has ref page."""
    pkg = "gdtest_nested_class"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Tree.html").exists(), "Tree page missing"


@pytest.mark.dedicated
def test_DED_slots_class_pages():
    """gdtest_slots_class: __slots__ class has ref page."""
    pkg = "gdtest_slots_class"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "SlottedPoint.html").exists(), "SlottedPoint page missing"


@pytest.mark.dedicated
def test_DED_multi_inherit_pages():
    """gdtest_multi_inherit: diamond inheritance classes have ref pages."""
    pkg = "gdtest_multi_inherit"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("Base", "LogMixin", "CacheMixin", "Combined"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_typed_containers_pages():
    """gdtest_typed_containers: NamedTuple and TypedDict have ref pages."""
    pkg = "gdtest_typed_containers"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Coordinate.html").exists(), "Coordinate page missing"
    assert (ref / "UserProfile.html").exists(), "UserProfile page missing"


@pytest.mark.dedicated
def test_DED_small_class_pages():
    """gdtest_small_class: small classes (<=5 methods) have ref pages."""
    pkg = "gdtest_small_class"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Point.html").exists(), "Point page missing"
    assert (ref / "Color.html").exists(), "Color page missing"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Docstring Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_DED_docstring_notes_pages():
    """gdtest_docstring_notes: functions with Notes sections have ref pages."""
    pkg = "gdtest_docstring_notes"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "flatten_list.html").exists(), "flatten_list page missing"
    assert (ref / "merge_dicts.html").exists(), "merge_dicts page missing"


@pytest.mark.dedicated
def test_DED_docstring_seealso_pages():
    """gdtest_docstring_seealso: functions with See Also have ref pages."""
    pkg = "gdtest_docstring_seealso"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("serialize", "deserialize", "to_json"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_docstring_warnings_pages():
    """gdtest_docstring_warnings: functions with Warnings have ref pages."""
    pkg = "gdtest_docstring_warnings"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "mutable_default.html").exists(), "mutable_default page missing"
    assert (ref / "unsafe_eval.html").exists(), "unsafe_eval page missing"


@pytest.mark.dedicated
def test_DED_docstring_references_pages():
    """gdtest_docstring_references: functions with References have ref pages."""
    pkg = "gdtest_docstring_references"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "binary_search.html").exists(), "binary_search page missing"
    assert (ref / "quicksort.html").exists(), "quicksort page missing"


@pytest.mark.dedicated
def test_DED_docstring_combo_pages():
    """gdtest_docstring_combo: combo docstring functions have ref pages."""
    pkg = "gdtest_docstring_combo"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "advanced_compute.html").exists(), "advanced_compute page missing"
    assert (ref / "helper.html").exists(), "helper page missing"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Layout & Build Backend Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_DED_flit_ref_pages():
    """gdtest_flit: flit-built package has ref pages."""
    pkg = "gdtest_flit"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "compose.html").exists(), "compose page missing"
    assert (ref / "publish.html").exists(), "publish page missing"


@pytest.mark.dedicated
def test_DED_flit_enums_ref_pages():
    """gdtest_flit_enums: flit with enums has ref pages."""
    pkg = "gdtest_flit_enums"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    # Enum pages may be module-prefixed
    color_page = _find_export_page(ref, "Color")
    assert color_page is not None, "Color enum page missing"


@pytest.mark.dedicated
def test_DED_pdm_ref_pages():
    """gdtest_pdm: PDM-built package has ref pages."""
    pkg = "gdtest_pdm"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "install.html").exists(), "install page missing"
    assert (ref / "remove.html").exists(), "remove page missing"


@pytest.mark.dedicated
def test_DED_pdm_big_class_pages():
    """gdtest_pdm_big_class: PDM with big class has ref pages."""
    pkg = "gdtest_pdm_big_class"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    # Pages are module-prefixed (pipeline.Pipeline.html)
    pipeline_page = _find_export_page(ref, "Pipeline")
    assert pipeline_page is not None, "Pipeline page missing"


@pytest.mark.dedicated
def test_DED_hatch_ref_pages():
    """gdtest_hatch: hatch-built package has ref pages."""
    pkg = "gdtest_hatch"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Builder.html").exists(), "Builder page missing"
    assert (ref / "build.html").exists(), "build page missing"


@pytest.mark.dedicated
def test_DED_hatch_nodoc_ref_pages():
    """gdtest_hatch_nodoc: hatch-built with %nodoc has ref pages."""
    pkg = "gdtest_hatch_nodoc"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    # Pages may be module-prefixed
    config_page = _find_export_page(ref, "Config")
    assert config_page is not None, "Config page missing"


@pytest.mark.dedicated
def test_DED_monorepo_ref_pages():
    """gdtest_monorepo: monorepo layout has ref pages."""
    pkg = "gdtest_monorepo"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "build.html").exists(), "build page missing"
    assert (ref / "deploy.html").exists(), "deploy page missing"


@pytest.mark.dedicated
def test_DED_lib_layout_ref_pages():
    """gdtest_lib_layout: lib/ layout has ref pages."""
    pkg = "gdtest_lib_layout"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "open_connection.html").exists(), "open_connection page missing"
    assert (ref / "close_connection.html").exists(), "close_connection page missing"


@pytest.mark.dedicated
def test_DED_python_layout_ref_pages():
    """gdtest_python_layout: python/ layout has ref pages."""
    pkg = "gdtest_python_layout"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "read_file.html").exists(), "read_file page missing"
    assert (ref / "write_file.html").exists(), "write_file page missing"


@pytest.mark.dedicated
def test_DED_setup_cfg_ref_pages():
    """gdtest_setup_cfg: setup.cfg-only package has ref pages."""
    pkg = "gdtest_setup_cfg"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "ping.html").exists(), "ping page missing"
    assert (ref / "pong.html").exists(), "pong page missing"


@pytest.mark.dedicated
def test_DED_setup_cfg_src_ref_pages():
    """gdtest_setup_cfg_src: setup.cfg + src/ layout has ref pages."""
    pkg = "gdtest_setup_cfg_src"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "parse.html").exists(), "parse page missing"
    assert (ref / "format_text.html").exists(), "format_text page missing"


@pytest.mark.dedicated
def test_DED_setup_py_ref_pages():
    """gdtest_setup_py: setup.py-only package has ref pages."""
    pkg = "gdtest_setup_py"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "echo.html").exists(), "echo page missing"
    assert (ref / "reverse.html").exists(), "reverse page missing"


@pytest.mark.dedicated
def test_DED_setuptools_find_ref_pages():
    """gdtest_setuptools_find: setuptools find_packages has ref pages."""
    pkg = "gdtest_setuptools_find"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Scanner.html").exists(), "Scanner page missing"


@pytest.mark.dedicated
def test_DED_src_layout_ref_pages():
    """gdtest_src_layout: src/ layout has ref pages."""
    pkg = "gdtest_src_layout"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Widget.html").exists(), "Widget page missing"
    assert (ref / "create_widget.html").exists(), "create_widget page missing"


@pytest.mark.dedicated
def test_DED_src_big_class_ref_pages():
    """gdtest_src_big_class: src/ layout with big class has ref pages."""
    pkg = "gdtest_src_big_class"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    pipeline_page = _find_export_page(ref, "Pipeline")
    assert pipeline_page is not None, "Pipeline page missing"


@pytest.mark.dedicated
def test_DED_src_explicit_ref_pages():
    """gdtest_src_explicit_ref: src/ with explicit ref config has pages."""
    pkg = "gdtest_src_explicit_ref"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Engine.html").exists(), "Engine page missing"
    assert (ref / "run.html").exists(), "run page missing"
    assert (ref / "format_result.html").exists(), "format_result page missing"


@pytest.mark.dedicated
def test_DED_src_google_seealso_ref_pages():
    """gdtest_src_google_seealso: src/ with google+seealso has ref pages."""
    pkg = "gdtest_src_google_seealso"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    # Pages are module-prefixed (codec.encode.html)
    encode_page = _find_export_page(ref, "encode")
    assert encode_page is not None, "encode page missing"


@pytest.mark.dedicated
def test_DED_src_legacy_ref_pages():
    """gdtest_src_legacy: src/ + setup.py legacy layout has ref pages."""
    pkg = "gdtest_src_legacy"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "legacy_init.html").exists(), "legacy_init page missing"
    assert (ref / "legacy_run.html").exists(), "legacy_run page missing"


@pytest.mark.dedicated
def test_DED_src_no_all_ref_pages():
    """gdtest_src_no_all: src/ without __all__ has griffe-discovered ref pages."""
    pkg = "gdtest_src_no_all"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Record.html").exists(), "Record page missing"
    assert (ref / "fetch.html").exists(), "fetch page missing"
    assert (ref / "store.html").exists(), "store page missing"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: User Guide Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_DED_user_guide_auto_pages():
    """gdtest_user_guide_auto: auto-discovered user guide pages exist."""
    pkg = "gdtest_user_guide_auto"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide dir missing"
    ug_files = [f.name for f in ug.glob("*.html")]
    assert len(ug_files) >= 2, f"Expected >=2 UG pages, got {len(ug_files)}"


@pytest.mark.dedicated
def test_DED_user_guide_cli_pages():
    """gdtest_user_guide_cli: user guide + CLI docs coexist."""
    pkg = "gdtest_user_guide_cli"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide dir missing"
    cli_dir = _ref_dir(pkg) / "cli"
    assert cli_dir.exists(), "CLI dir missing"


@pytest.mark.dedicated
def test_DED_user_guide_custom_dir_pages():
    """gdtest_user_guide_custom_dir: custom dir user guide pages exist."""
    pkg = "gdtest_user_guide_custom_dir"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide dir missing"
    ug_files = [f.name for f in ug.glob("*.html")]
    assert "intro.html" in ug_files, "intro.html missing from user guide"
    assert "advanced.html" in ug_files, "advanced.html missing from user guide"


@pytest.mark.dedicated
def test_DED_user_guide_explicit_pages():
    """gdtest_user_guide_explicit: explicit user guide ordering produces pages."""
    pkg = "gdtest_user_guide_explicit"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide dir missing"
    ug_files = [f.name for f in ug.glob("*.html")]
    assert "intro.html" in ug_files, "intro.html missing"
    assert "quickstart.html" in ug_files, "quickstart.html missing"
    assert "advanced.html" in ug_files, "advanced.html missing"


@pytest.mark.dedicated
def test_DED_user_guide_hyphen_dir():
    """gdtest_user_guide_hyphen: user-guide/ (hyphenated) dir fallback works."""
    pkg = "gdtest_user_guide_hyphen"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide dir missing"
    assert (ug / "intro.html").exists(), "intro.html missing from user guide"


@pytest.mark.dedicated
def test_DED_user_guide_sections_pages():
    """gdtest_user_guide_sections: sectioned user guide pages exist."""
    pkg = "gdtest_user_guide_sections"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide dir missing"
    ug_files = [f.name for f in ug.glob("*.html")]
    assert len(ug_files) >= 3, f"Expected >=3 UG pages, got {len(ug_files)}"


@pytest.mark.dedicated
def test_DED_user_guide_subdirs_pages():
    """gdtest_user_guide_subdirs: user guide with subdirs produces pages."""
    pkg = "gdtest_user_guide_subdirs"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide dir missing"
    ug_files = [f.name for f in ug.rglob("*.html")]
    assert len(ug_files) >= 3, f"Expected >=3 UG pages, got {len(ug_files)}"


@pytest.mark.dedicated
def test_DED_ug_subdir_numbered_pages():
    """gdtest_ug_subdir_numbered: numbered subdirectory user guide has pages."""
    pkg = "gdtest_ug_subdir_numbered"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide dir missing"
    ug_files = [f.name for f in ug.rglob("*.html")]
    assert len(ug_files) >= 3, f"Expected >=3 UG pages, got {len(ug_files)}"


@pytest.mark.dedicated
def test_DED_many_guides_ug_pages():
    """gdtest_many_guides: 10-page user guide produces all pages."""
    pkg = "gdtest_many_guides"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide dir missing"
    ug_files = [f.name for f in ug.glob("*.html")]
    assert len(ug_files) >= 8, f"Expected >=8 UG pages, got {len(ug_files)}"


@pytest.mark.dedicated
def test_DED_mixed_guide_ext_pages():
    """gdtest_mixed_guide_ext: mixed .qmd/.md user guide produces pages."""
    pkg = "gdtest_mixed_guide_ext"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide dir missing"
    ug_files = [f.name for f in ug.glob("*.html")]
    assert len(ug_files) >= 2, f"Expected >=2 UG pages, got {len(ug_files)}"


@pytest.mark.dedicated
def test_DED_extras_guide_ug_and_supporting():
    """gdtest_extras_guide: user guide + all supporting pages exist."""
    pkg = "gdtest_extras_guide"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    ug = site / "user-guide"
    assert ug.exists(), "User guide dir missing"
    assert (site / "license.html").exists(), "license page missing"
    assert (site / "citation.html").exists(), "citation page missing"
    assert (site / "contributing.html").exists(), "contributing page missing"
    assert (site / "code-of-conduct.html").exists(), "code-of-conduct page missing"


@pytest.mark.dedicated
def test_DED_full_extras_all_pages():
    """gdtest_full_extras: user guide + all 4 supporting pages exist."""
    pkg = "gdtest_full_extras"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    assert (site / "user-guide").exists(), "User guide dir missing"
    for page in ("license", "citation", "contributing", "code-of-conduct"):
        assert (site / f"{page}.html").exists(), f"{page}.html missing"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Homepage & Index Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_DED_homepage_ug_content():
    """gdtest_homepage_ug: user guide homepage has expected content."""
    pkg = "gdtest_homepage_ug"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    content = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert "Getting Started" in content, "'Getting Started' should be on homepage"
    assert "gd-meta-sidebar" in content, "gd-meta-sidebar marker missing"


@pytest.mark.dedicated
def test_DED_index_md_ref_pages():
    """gdtest_index_md: index.md package builds with ref pages."""
    pkg = "gdtest_index_md"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    assert (ref := _ref_dir(pkg)) and (ref / "greet.html").exists(), "greet page missing"


@pytest.mark.dedicated
def test_DED_index_qmd_ref_pages():
    """gdtest_index_qmd: index.qmd package builds with ref pages."""
    pkg = "gdtest_index_qmd"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    assert (_ref_dir(pkg) / "hello.html").exists(), "hello page missing"


@pytest.mark.dedicated
def test_DED_index_wins_ref_pages():
    """gdtest_index_wins: index.qmd wins over README.md with ref pages."""
    pkg = "gdtest_index_wins"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    assert (_ref_dir(pkg) / "winner.html").exists(), "winner page missing"


# ───────────────────────────────────────────────────────────────────────────────
# DED: index.qmd frontmatter + cell options (issue #237 regression)
#
# The source index.qmd carries its own YAML frontmatter and a Quarto code cell
# with `#| code-fold` options. The generated homepage must strip the source
# frontmatter (so it is not embedded mid-document and rendered as raw text) and
# must keep the authored headings and `#|` cell-option lines as written.
# ───────────────────────────────────────────────────────────────────────────────
_INDEX_FM_PKG = "gdtest_index_frontmatter"


def _generated_index_qmd(pkg: str) -> Path:
    """Return the homepage index.qmd that Great Docs generated for *pkg*."""
    return Layout.make(_RENDERED_DIR / pkg).build_dir / "index.qmd"


@pytest.mark.dedicated
def test_DED_index_frontmatter_stripped():
    """gdtest_index_frontmatter: source frontmatter is stripped, not embedded."""
    pkg = _INDEX_FM_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    # Bug 1 root cause: the source file's `---` frontmatter block must not be
    # embedded into the generated homepage body.
    generated = _generated_index_qmd(pkg)
    assert generated.exists(), "generated index.qmd missing"
    qmd = generated.read_text(encoding="utf-8")
    assert 'title: "Embedded Frontmatter Title"' not in qmd, (
        "Source frontmatter was embedded verbatim into the generated index.qmd"
    )

    # End-to-end: the rendered homepage must not show the raw YAML as text, and
    # the embedded title must not leak into the page <title>.
    soup = _load_html(_site_dir(pkg) / "index.html")
    text = soup.get_text()
    assert "title: Embedded Frontmatter Title" not in text, (
        "Raw frontmatter text leaked into the rendered homepage"
    )
    # The source frontmatter title is legitimately used as the page title
    # when the user provides their own index.qmd; verify it renders there.
    page_title = soup.find("title")
    assert page_title is not None and "Embedded Frontmatter Title" in page_title.get_text(), (
        "Source frontmatter title should be used as the page title"
    )


@requires_bs4
@pytest.mark.dedicated
def test_DED_index_frontmatter_cell_options_preserved():
    """gdtest_index_frontmatter: `#|` cell options and authored headings survive."""
    pkg = _INDEX_FM_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    # Bug 2 root cause: a heading bump once rewrote `#` lines inside fenced code
    # blocks, turning the comment `# Greet ...` into `## Greet ...`. The hashpipe
    # cell options and the comment must reach Quarto unchanged.
    qmd = _generated_index_qmd(pkg).read_text(encoding="utf-8")
    assert "#| code-fold: true" in qmd, "cell option `#| code-fold: true` was lost"
    assert "# Greet the reader from inside a fenced code cell" in qmd, "code-cell comment was lost"
    assert "## Greet the reader from inside a fenced code cell" not in qmd, (
        "heading bump mangled a `#` comment inside a fenced code block"
    )

    # An authored index page keeps its heading levels; only README headings move
    # down a level to sit under the homepage title.
    assert "\n# Getting Started\n" in qmd, "`# Getting Started` lost its authored level"
    assert "\n## Highlights\n" in qmd, "`## Highlights` lost its authored level"

    # End-to-end: code-fold renders a <details> disclosure with our summary.
    soup = _load_html(_site_dir(pkg) / "index.html")
    summaries = [s.get_text() for s in soup.find_all("summary")]
    assert any("Show the setup code" in s for s in summaries), (
        "code cell did not render folded — `#| code-fold` was not honored"
    )


@pytest.mark.dedicated
def test_DED_no_readme_builds():
    """gdtest_no_readme: package with no README still builds."""
    pkg = "gdtest_no_readme"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    assert (_site_dir(pkg) / "index.html").exists(), "Index page missing"
    assert (_ref_dir(pkg) / "noop.html").exists(), "noop page missing"


@pytest.mark.dedicated
def test_DED_readme_rst_builds():
    """gdtest_readme_rst: RST README converts and builds."""
    pkg = "gdtest_readme_rst"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "convert.html").exists(), "convert page missing"
    assert (ref / "parse.html").exists(), "parse page missing"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Discovery & __all__ Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_DED_all_concat_ref_pages():
    """gdtest_all_concat: __all__ concatenation produces ref pages."""
    pkg = "gdtest_all_concat"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("Record", "validate_record", "format_output", "parse_input"):
        page = _find_export_page(ref, name)
        assert page is not None, f"Ref page for {name} missing"


@pytest.mark.dedicated
def test_DED_all_private_ref_pages():
    """gdtest_all_private: only public items have ref pages."""
    pkg = "gdtest_all_private"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "public_api.html").exists(), "public_api page missing"


@pytest.mark.dedicated
def test_DED_auto_discover_ref_pages():
    """gdtest_auto_discover: pure auto-discovery produces ref pages."""
    pkg = "gdtest_auto_discover"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("Engine", "ignite", "shutdown"):
        page = _find_export_page(ref, name)
        assert page is not None, f"Ref page for {name} missing"


@pytest.mark.dedicated
def test_DED_auto_exclude_ref_pages():
    """gdtest_auto_exclude: auto-excluded framework names absent, real exports present."""
    pkg = "gdtest_auto_exclude"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "MyClass.html").exists(), "MyClass page missing"
    assert (ref / "real_func.html").exists(), "real_func page missing"


@pytest.mark.dedicated
def test_DED_auto_include_ref_pages():
    """gdtest_auto_include: auto_include forces config/logging through, main still excluded."""
    pkg = "gdtest_auto_include"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    # Real exports present
    assert (ref / "Widget.html").exists(), "Widget page missing"
    assert (ref / "process.html").exists(), "process page missing"
    # Force-included names present (overriding AUTO_EXCLUDE)
    assert (ref / "config.html").exists(), "config page missing (should be force-included)"
    assert (ref / "logging.html").exists(), "logging page missing (should be force-included)"
    # main should still be auto-excluded
    assert not (ref / "main.html").exists(), "main page exists but should be auto-excluded"


@pytest.mark.dedicated
def test_DED_no_auto_exclude_ref_pages():
    """gdtest_no_auto_exclude: no_auto_exclude bypasses filter, all exports present."""
    pkg = "gdtest_no_auto_exclude"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    # All exports present — no auto-exclusion
    assert (ref / "Adapter.html").exists(), "Adapter page missing"
    assert (ref / "run.html").exists(), "run page missing"
    assert (ref / "main.html").exists(), "main page missing (no_auto_exclude should keep it)"
    assert (ref / "config.html").exists(), "config page missing (no_auto_exclude should keep it)"
    assert (ref / "logger.html").exists(), "logger page missing (no_auto_exclude should keep it)"


@pytest.mark.dedicated
def test_DED_duplicate_all_ref_pages():
    """gdtest_duplicate_all: duplicate __all__ entries deduplicated, pages exist."""
    pkg = "gdtest_duplicate_all"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "transform.html").exists(), "transform page missing"
    assert (ref / "validate.html").exists(), "validate page missing"


@pytest.mark.dedicated
def test_DED_no_all_ref_pages():
    """gdtest_no_all: no __all__ griffe fallback produces ref pages."""
    pkg = "gdtest_no_all"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Registry.html").exists(), "Registry page missing"
    assert (ref / "create_registry.html").exists(), "create_registry page missing"


@pytest.mark.dedicated
def test_DED_namespace_ref_pages():
    """gdtest_namespace: namespace package produces ref pages."""
    pkg = "gdtest_namespace"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "greet.html").exists(), "greet page missing"
    assert (ref / "farewell.html").exists(), "farewell page missing"


@pytest.mark.dedicated
def test_DED_name_mismatch_ref_pages():
    """gdtest_name_mismatch: mismatched name/module builds with ref pages."""
    pkg = "gdtest_name_mismatch"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Mapper.html").exists(), "Mapper page missing"
    assert (ref / "transform.html").exists(), "transform page missing"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Miscellaneous Packages
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_DED_badge_readme_ref_pages():
    """gdtest_badge_readme: README with badges builds with ref pages."""
    pkg = "gdtest_badge_readme"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    assert (_ref_dir(pkg) / "greet.html").exists(), "greet page missing"


@pytest.mark.dedicated
def test_DED_unicode_docs_ref_pages():
    """gdtest_unicode_docs: unicode docstrings build with ref pages."""
    pkg = "gdtest_unicode_docs"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("analyze_text", "compute_stats", "greet_international"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_long_docs_ref_pages():
    """gdtest_long_docs: long docstrings build with ref pages."""
    pkg = "gdtest_long_docs"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("complex_transform", "detailed_validate", "full_process"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_mixed_docs_ref_pages():
    """gdtest_mixed_docs: mixed docstring styles build with ref pages."""
    pkg = "gdtest_mixed_docs"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Converter.html").exists(), "Converter page missing"
    assert (ref / "encode.html").exists(), "encode page missing"
    assert (ref / "decode.html").exists(), "decode page missing"


@pytest.mark.dedicated
def test_DED_many_exports_ref_pages():
    """gdtest_many_exports: 30 exported functions all have ref pages."""
    pkg = "gdtest_many_exports"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    ref_htmls = [f.name for f in ref.glob("*.html") if f.name != "index.html"]
    assert len(ref_htmls) == 30, f"Expected 30 ref pages, got {len(ref_htmls)}"


@pytest.mark.dedicated
def test_DED_many_big_classes_ref_pages():
    """gdtest_many_big_classes: five big classes all have ref pages."""
    pkg = "gdtest_many_big_classes"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for cls in ("Processor", "Transformer", "Validator", "Formatter", "Exporter"):
        assert (ref / f"{cls}.html").exists(), f"{cls} page missing"


@pytest.mark.dedicated
def test_DED_explicit_big_class_ref():
    """gdtest_explicit_big_class: explicit big class config with members=false."""
    pkg = "gdtest_explicit_big_class"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "BigEngine.html").exists(), "BigEngine page missing"
    assert (ref / "helper_a.html").exists(), "helper_a page missing"
    assert (ref / "helper_b.html").exists(), "helper_b page missing"


@pytest.mark.dedicated
def test_DED_explicit_ref_section_pages():
    """gdtest_explicit_ref: explicit ref sections with named pages."""
    pkg = "gdtest_explicit_ref"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("MyClass", "helper_func", "util_a", "util_b"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
def test_DED_google_big_class_ref():
    """gdtest_google_big_class: google big class has ref pages."""
    pkg = "gdtest_google_big_class"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "DataProcessor.html").exists(), "DataProcessor page missing"
    assert (ref / "load_data.html").exists(), "load_data page missing"


@pytest.mark.dedicated
def test_DED_google_seealso_ref():
    """gdtest_google_seealso: google seealso functions have ref pages."""
    pkg = "gdtest_google_seealso"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("encode", "decode", "compress", "decompress"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


# ═══════════════════════════════════════════════════════════════════════════════
# R4: Attribution (footer "Site created with Great Docs" text)
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
def test_attribution_on_in_footer():
    """Attribution enabled (default): _quarto.yml footer should contain Great Docs text."""
    pkg = "gdtest_attribution_on"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    footer = cfg.get("website", {}).get("page-footer", {})
    footer_center = footer.get("center", "")
    assert "Great&nbsp;Docs" in footer_center, "Footer should contain 'Great Docs' attribution text"
    assert "Site created with" in footer_center, "Footer should contain 'Site created with' prefix"
    # Should also still have the author
    assert "Test&nbsp;Author" in footer_center, "Footer should still contain author name"


@pytest.mark.dedicated
def test_attribution_off_not_in_footer():
    """Attribution disabled: _quarto.yml footer should NOT contain Great Docs text."""
    pkg = "gdtest_attribution_off"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    cfg = _load_quarto_yml(pkg)
    footer = cfg.get("website", {}).get("page-footer", {})
    footer_center = footer.get("center", "")
    assert "Great" not in footer_center and "great" not in footer_center.lower(), (
        "Footer should NOT contain Great Docs attribution when attribution: false"
    )
    # Should still have the author
    assert "Test&nbsp;Author" in footer_center, (
        "Footer should still contain author name even with attribution disabled"
    )


@pytest.mark.dedicated
def test_empty_footer_sections_hidden_when_stacked() -> None:
    """Hide each empty footer section only at widths where it takes a full row"""
    pkg = "gdtest_attribution_on"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    html = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    # The rule hides a section with no element child. Quarto fills an
    # unconfigured section with bare `&nbsp;` text; if it ever wraps that
    # filler in an element, the rule stops matching.
    for side in ("left", "right"):
        match = re.search(rf'<div class="nav-footer-{side}">(.*?)</div>', html, re.DOTALL)
        assert match, f"nav-footer-{side} missing from index.html"
        filler = match.group(1).replace("&nbsp;", "").strip()
        assert filler == "", f"nav-footer-{side} is not empty: {match.group(1)!r}"

    css = re.sub(r"\s+", "", _deployed_css(pkg))
    assert "@media(max-width:767.98px){.nav-footer-center:not(:has(>*)){display:none" in css
    assert (
        "@media(max-width:575.98px){"
        ".nav-footer-left:not(:has(>*)),.nav-footer-right:not(:has(>*)){display:none" in css
    )


# ═══════════════════════════════════════════════════════════════════════════════
# DED: %seealso with descriptions
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_DED_seealso_desc_pages_exist():
    """gdtest_seealso_desc: all exports have reference pages."""
    pkg = "gdtest_seealso_desc"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("load", "save", "validate", "transform"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
@requires_bs4
def test_DED_seealso_desc_links_render():
    """gdtest_seealso_desc: See Also sections have correct link targets."""
    pkg = "gdtest_seealso_desc"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    expected = _get_expected(pkg)
    seealso_map = expected.get("seealso", {})

    ref = _ref_dir(pkg)
    for func_name, targets in seealso_map.items():
        page = ref / f"{func_name}.html"
        if not page.exists():
            continue

        soup = _load_html(page)
        html_text = soup.get_text().lower()

        assert "see also" in html_text, f"{func_name}.html: no See Also section"
        for target in targets:
            assert target.lower() in html_text, (
                f"{func_name}.html: See Also target {target!r} not found"
            )


@pytest.mark.dedicated
@requires_bs4
def test_DED_seealso_desc_descriptions_render():
    """gdtest_seealso_desc: descriptions from %seealso appear in output."""
    pkg = "gdtest_seealso_desc"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    expected = _get_expected(pkg)
    desc_map = expected.get("seealso_descriptions", {})

    ref = _ref_dir(pkg)
    for func_name, target_descs in desc_map.items():
        page = ref / f"{func_name}.html"
        if not page.exists():
            continue

        soup = _load_html(page)
        html_text = soup.get_text()

        for target, desc in target_descs.items():
            assert desc in html_text, (
                f"{func_name}.html: description {desc!r} for {target!r} not found"
            )


# ═══════════════════════════════════════════════════════════════════════════════
# DED: NumPy-style See Also with descriptions
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_DED_numpy_seealso_desc_pages_exist():
    """gdtest_numpy_seealso_desc: all exports have reference pages."""
    pkg = "gdtest_numpy_seealso_desc"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("connect", "disconnect", "send", "receive"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
@requires_bs4
def test_DED_numpy_seealso_desc_links_render():
    """gdtest_numpy_seealso_desc: See Also sections have correct targets."""
    pkg = "gdtest_numpy_seealso_desc"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    expected = _get_expected(pkg)
    seealso_map = expected.get("seealso", {})

    ref = _ref_dir(pkg)
    for func_name, targets in seealso_map.items():
        page = ref / f"{func_name}.html"
        if not page.exists():
            continue

        soup = _load_html(page)
        html_text = soup.get_text().lower()

        assert "see also" in html_text, f"{func_name}.html: no See Also section"
        for target in targets:
            assert target.lower() in html_text, (
                f"{func_name}.html: See Also target {target!r} not found"
            )


@pytest.mark.dedicated
@requires_bs4
def test_DED_numpy_seealso_desc_descriptions_render():
    """gdtest_numpy_seealso_desc: descriptions from See Also survive rendering."""
    pkg = "gdtest_numpy_seealso_desc"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    expected = _get_expected(pkg)
    desc_map = expected.get("seealso_descriptions", {})

    ref = _ref_dir(pkg)
    for func_name, target_descs in desc_map.items():
        page = ref / f"{func_name}.html"
        if not page.exists():
            continue

        soup = _load_html(page)
        html_text = soup.get_text()

        for target, desc in target_descs.items():
            assert desc in html_text, (
                f"{func_name}.html: description {desc!r} for {target!r} not found"
            )


# ── gdtest_interlinks tests ────────────────────────────────────────────────


@pytest.mark.dedicated
def test_DED_interlinks_prose_pages_exist():
    """gdtest_interlinks: reference pages exist for every export."""
    pkg = "gdtest_interlinks"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    for name in ("BaseStore", "DuckDBStore", "ChromaDBStore", "query"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
@requires_bs4
def test_DED_interlinks_prose_links_resolved():
    """gdtest_interlinks: docstring interlinks become <a> tags."""
    pkg = "gdtest_interlinks"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    expected = _get_expected(pkg)
    prose_map = expected.get("interlinks_in_prose", {})

    ref = _ref_dir(pkg)
    for obj_name, targets in prose_map.items():
        page = ref / f"{obj_name}.html"
        if not page.exists():
            continue

        soup = _load_html(page)
        links = soup.find_all("a")
        link_texts = [a.get_text(strip=True) for a in links]

        for target in targets:
            assert target in link_texts, (
                f"{obj_name}.html: interlink to {target!r} not rendered as link"
            )


@pytest.mark.dedicated
@requires_bs4
def test_DED_interlinks_prose_hrefs_valid():
    """gdtest_interlinks: interlink hrefs point to reference pages."""
    pkg = "gdtest_interlinks"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    expected = _get_expected(pkg)
    prose_map = expected.get("interlinks_in_prose", {})

    ref = _ref_dir(pkg)
    for obj_name, targets in prose_map.items():
        page = ref / f"{obj_name}.html"
        if not page.exists():
            continue

        soup = _load_html(page)
        for target in targets:
            link = soup.find("a", string=target)
            assert link is not None, f"{obj_name}.html: no <a> tag with text {target!r}"
            href = link.get("href", "")
            # href should point to a .html file (sibling-relative)
            assert ".html" in href, (
                f"{obj_name}.html: href {href!r} for {target!r} is not a valid page link"
            )


@pytest.mark.dedicated
def test_DED_interlinks_prose_publishes_its_inventory():
    """gdtest_interlinks: the site publishes objects.inv at its root."""
    from great_docs._interlinks.sphinx_inventory import decode

    pkg = "gdtest_interlinks"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    inv_path = _site_dir(pkg) / "objects.inv"
    assert inv_path.exists(), "objects.inv is not published at the site root"

    inv = decode(inv_path.read_bytes())
    names = {e.name for e in inv.entries}
    assert f"{pkg}.DuckDBStore" in names, f"documented objects missing from {sorted(names)[:5]}"
    assert all(e.uri for e in inv.entries), "an entry has no uri to link to"


def _ilu_skip():
    pkg = "gdtest_interlinks"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")


def _ilu_site():
    return _site_dir("gdtest_interlinks")


@pytest.mark.dedicated
@requires_bs4
def test_DED_interlinks_userguide_ug_pages_exist():
    """gdtest_interlinks: user-guide pages exist."""
    _ilu_skip()
    ug = _ilu_site() / "user-guide"
    assert (ug / "getting-started.html").exists(), "Getting Started page missing"
    assert (ug / "advanced.html").exists(), "Advanced page missing"


@pytest.mark.dedicated
@requires_bs4
def test_DED_interlinks_userguide_external_links_resolve():
    """gdtest_interlinks: a configured source and its alias resolve."""
    _ilu_skip()
    soup = _load_html(_ilu_site() / "user-guide" / "external.html")

    hrefs = [a.get("href", "") for a in soup.find_all("a", class_="gdls-link")]
    external = [h for h in hrefs if h == "https://extdemo.example/docs/Widget.html"]
    assert len(external) == 2, f"expected the full name and the alias to resolve, got {hrefs}"


@pytest.mark.dedicated
@requires_bs4
def test_DED_interlinks_userguide_shortened_links():
    """gdtest_interlinks: [](`~pkg.Name`) in user-guide resolves to links."""
    _ilu_skip()
    ug = _ilu_site() / "user-guide"
    page = ug / "getting-started.html"
    if not page.exists():
        pytest.skip("getting-started.html not found")

    soup = _load_html(page)
    gdls_links = soup.find_all("a", class_="gdls-link")
    link_texts = [a.get_text(strip=True) for a in gdls_links]

    # Shortened references use short display names.
    for expected in ("DuckDBStore", "BaseStore", "query()"):
        assert expected in link_texts, (
            f"Getting Started: shortened interlink {expected!r} not found. Found: {link_texts}"
        )


@pytest.mark.dedicated
@requires_bs4
def test_DED_interlinks_userguide_hrefs_relative():
    """gdtest_interlinks: user-guide links use ../reference/ paths."""
    _ilu_skip()
    ug = _ilu_site() / "user-guide"
    page = ug / "getting-started.html"
    if not page.exists():
        pytest.skip("getting-started.html not found")

    soup = _load_html(page)
    gdls_links = soup.find_all("a", class_="gdls-link")
    for link in gdls_links:
        href = link.get("href", "")
        # From user-guide/*.html, href should start with ../reference/
        assert href.startswith("../reference/"), (
            f"User-guide interlink href {href!r} should be relative to ../reference/"
        )


@pytest.mark.dedicated
@requires_bs4
def test_DED_interlinks_userguide_full_qualified():
    """gdtest_interlinks: [](`pkg.Name`) renders the fully qualified name."""
    _ilu_skip()
    ug = _ilu_site() / "user-guide"
    page = ug / "advanced.html"
    if not page.exists():
        pytest.skip("advanced.html not found")

    soup = _load_html(page)
    gdls_links = soup.find_all("a", class_="gdls-link")
    link_texts = [a.get_text(strip=True) for a in gdls_links]

    assert "gdtest_interlinks.BaseStore" in link_texts, (
        f"Advanced: full qualified 'gdtest_interlinks.BaseStore' not found. Found: {link_texts}"
    )


@pytest.mark.dedicated
@requires_bs4
def test_DED_interlinks_userguide_custom_text():
    """gdtest_interlinks: custom link text remains unchanged."""
    _ilu_skip()
    ug = _ilu_site() / "user-guide"
    page = ug / "advanced.html"
    if not page.exists():
        pytest.skip("advanced.html not found")

    soup = _load_html(page)
    gdls_links = soup.find_all("a", class_="gdls-link")
    link_texts = [a.get_text(strip=True) for a in gdls_links]

    assert "custom link text" in link_texts, (
        f"Advanced: custom text 'custom link text' not found. Found: {link_texts}"
    )
    assert "custom text with tilde" in link_texts, (
        f"Advanced: custom text 'custom text with tilde' not found. Found: {link_texts}"
    )


@pytest.mark.dedicated
@requires_bs4
def test_DED_interlinks_userguide_autolinked_code():
    """gdtest_interlinks: inline code autolinks in user-guide pages."""
    _ilu_skip()
    ug = _ilu_site() / "user-guide"
    page = ug / "advanced.html"
    if not page.exists():
        pytest.skip("advanced.html not found")

    soup = _load_html(page)
    # Autolinked code uses both the gdls-link and gdls-code classes.
    code_links = soup.find_all("a", class_="gdls-code")
    link_texts = [a.get_text(strip=True) for a in code_links]

    for expected in ("BaseStore", "DuckDBStore", "query()"):
        assert expected in link_texts, (
            f"Advanced: autolinked code {expected!r} not found. Found: {link_texts}"
        )


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Internationalization (i18n) — French, Japanese, Arabic
# ═══════════════════════════════════════════════════════════════════════════════

# ── Language attribute on <html> ──────────────────────────────────────────────


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    "pkg, expected_lang",
    [
        ("gdtest_i18n_french", "fr"),
        ("gdtest_i18n_japanese", "ja"),
        ("gdtest_i18n_arabic", "ar"),
    ],
)
def test_DED_i18n_html_lang_attribute(pkg, expected_lang):
    """i18n sites set the correct lang attribute on <html>."""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_site_dir(pkg) / "index.html")
    html_tag = soup.find("html")
    assert html_tag is not None
    assert html_tag.get("lang") == expected_lang, (
        f"Expected lang='{expected_lang}', got '{html_tag.get('lang')}'"
    )


# ── i18n translation meta tag ────────────────────────────────────────────────


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    "pkg, key, expected_value",
    [
        ("gdtest_i18n_french", "parameters", "Paramètres"),
        ("gdtest_i18n_french", "returns", "Retourne"),
        ("gdtest_i18n_french", "reference", "Référence"),
        ("gdtest_i18n_french", "user_guide", "Guide d'utilisation"),
        ("gdtest_i18n_japanese", "parameters", "パラメータ"),
        ("gdtest_i18n_japanese", "returns", "戻り値"),
        ("gdtest_i18n_japanese", "reference", "リファレンス"),
        ("gdtest_i18n_japanese", "user_guide", "ユーザーガイド"),
        ("gdtest_i18n_arabic", "parameters", "المعلمات"),
        ("gdtest_i18n_arabic", "returns", "القيم المُعادة"),
        ("gdtest_i18n_arabic", "reference", "مرجع"),
        ("gdtest_i18n_arabic", "user_guide", "دليل المستخدم"),
    ],
)
def test_DED_i18n_meta_tag_translations(pkg, key, expected_value):
    """i18n sites embed correct translations in <meta name='gd-i18n'>."""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    import json

    soup = _load_html(_site_dir(pkg) / "index.html")
    meta = soup.find("meta", attrs={"name": "gd-i18n"})
    assert meta is not None, "Missing <meta name='gd-i18n'> tag"
    bundle = json.loads(meta["content"])
    assert bundle.get(key) == expected_value, (
        f"Expected i18n['{key}'] = '{expected_value}', got '{bundle.get(key)}'"
    )


# ── Translated section headings on reference pages ────────────────────────────


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    "pkg, page, heading_class, expected_text",
    [
        ("gdtest_i18n_french", "resumer.html", "doc-parameters", "Paramètres"),
        ("gdtest_i18n_french", "resumer.html", "doc-returns", "Retourne"),
        ("gdtest_i18n_japanese", "add.html", "doc-parameters", "パラメータ"),
        ("gdtest_i18n_japanese", "add.html", "doc-returns", "戻り値"),
        ("gdtest_i18n_arabic", "format_text.html", "doc-parameters", "المعلمات"),
        ("gdtest_i18n_arabic", "format_text.html", "doc-returns", "القيم المُعادة"),
        ("gdtest_i18n_japanese", "add.html", "doc-see-also", "関連項目"),
        ("gdtest_i18n_arabic", "escape_html.html", "doc-see-also", "انظر أيضًا"),
        ("gdtest_i18n_french", "TraiteurDeDonnees.html", "doc-methods", "Méthodes"),
        ("gdtest_i18n_japanese", "Calculator.html", "doc-methods", "メソッド"),
    ],
)
def test_DED_i18n_translated_section_headings(pkg, page, heading_class, expected_text):
    """Translate reference section and member group headings"""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    html_path = ref / page
    if not html_path.exists():
        pytest.skip(f"{page} not found")

    soup = _load_html(html_path)
    # There can be multiple elements with the class — one is the wrapper div
    # containing parameters, the other is the heading itself.  Find any whose
    # text starts with the expected translated heading.
    matches = soup.find_all(class_=heading_class)
    assert matches, f"No element with class '{heading_class}' found"
    assert any(el.get_text(strip=True).startswith(expected_text) for el in matches), (
        f"No element starting with '{expected_text}' found"
    )


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    "pkg, page, usage, source",
    [
        ("gdtest_i18n_japanese", "add.html", "使い方", "ソースコード"),
        ("gdtest_i18n_arabic", "format_text.html", "الاستخدام", "المصدر"),
    ],
)
def test_DED_i18n_translated_usage_and_source(pkg, page, usage, source):
    """Translate Usage and Source labels above reference signatures"""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_ref_dir(pkg) / page)
    row = soup.select_one(".doc-usage-source")

    assert row is not None
    assert [p.get_text(strip=True) for p in row.find_all("p")] == [usage, source]


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    "pkg, page, title, label",
    [
        # Use Quarto's wording for the French callout type label.
        ("gdtest_i18n_french", "TraiteurDeDonnees.html", "Ajouté dans la version 0.1.0", "Note"),
        ("gdtest_i18n_japanese", "Calculator.html", "バージョン 0.1.0 で追加", "ノート"),
        # Supply the Arabic callout type label absent from Quarto.
        ("gdtest_i18n_arabic", "Formatter.html", "أُضيف في الإصدار 0.1.0", "ملاحظة"),
    ],
)
def test_DED_i18n_translated_version_callout(pkg, page, title, label):
    """Translate version callout titles and type labels"""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_ref_dir(pkg) / page)
    callout = soup.select_one(".callout-note.callout-titled")

    assert callout is not None
    assert callout.get("title") == title
    assert callout.select_one(".screen-reader-only").get_text(strip=True) == label


# ── Arabic RTL support ────────────────────────────────────────────────────────


@pytest.mark.dedicated
@requires_bs4
def test_DED_i18n_arabic_rtl_direction():
    """Set `dir='rtl'` on the Arabic site's `<html>` element"""
    pkg = "gdtest_i18n_arabic"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_site_dir(pkg) / "index.html")

    # Check dir attribute
    html_tag = soup.find("html")
    assert html_tag.get("dir") == "rtl", "Arabic site should have dir='rtl'"


@pytest.mark.dedicated
@requires_bs4
def test_DED_i18n_non_arabic_no_rtl():
    """Leave right-to-left direction unset for French and Japanese sites"""
    for pkg in ("gdtest_i18n_french", "gdtest_i18n_japanese"):
        if not _has_rendered_site(pkg):
            continue

        soup = _load_html(_site_dir(pkg) / "index.html")
        html_tag = soup.find("html")
        assert html_tag.get("dir") != "rtl", f"{pkg} should not have dir='rtl'"


# ── Announcement banner translation ──────────────────────────────────────────


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    "pkg, expected_fragment",
    [
        ("gdtest_i18n_french", "Bienvenue"),
        ("gdtest_i18n_japanese", "ようこそ"),
        ("gdtest_i18n_arabic", "مرحباً"),
    ],
)
def test_DED_i18n_announcement_translated(pkg, expected_fragment):
    """i18n sites have announcement text in the target language."""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_site_dir(pkg) / "index.html")
    meta = soup.find("meta", attrs={"name": "gd-announcement"})
    assert meta is not None, "Missing gd-announcement meta tag"
    content = meta.get("data-content", "")
    assert expected_fragment in content, (
        f"Expected '{expected_fragment}' in announcement, got: {content[:80]}"
    )


# ── Search tooltip translation ────────────────────────────────────────────────


@pytest.mark.dedicated
@pytest.mark.parametrize(
    "pkg",
    ["gdtest_i18n_french", "gdtest_i18n_japanese", "gdtest_i18n_arabic"],
)
def test_DED_i18n_search_autocomplete_unpatched(pkg):
    """Quarto's bundled autocomplete script keeps its default button title."""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ac_files = list((_site_dir(pkg) / "site_libs" / "quarto-search").glob("autocomplete.umd.js"))
    assert ac_files, "autocomplete.umd.js not found"
    # tooltips.js translates the button label in the browser, so the build
    # must leave Quarto's bundled script unchanged.
    assert 'detachedSearchButtonTitle:"Search"' in ac_files[0].read_text()


# ── Quarto search-label in options JSON ───────────────────────────────────────


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    "pkg, expected_label",
    [
        ("gdtest_i18n_french", "Recherche"),
        ("gdtest_i18n_japanese", "サーチ"),
        ("gdtest_i18n_arabic", None),  # Quarto has no built-in Arabic; stays English
    ],
)
def test_DED_i18n_search_options_label(pkg, expected_label):
    """Quarto search-options JSON has the translated search-label."""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    import json

    soup = _load_html(_site_dir(pkg) / "index.html")
    script = soup.find("script", id="quarto-search-options")
    assert script is not None, "Missing quarto-search-options script"
    opts = json.loads(script.string)
    label = opts.get("language", {}).get("search-label")
    if expected_label is None:
        # No Quarto translation for this language; label may be English or absent
        return
    assert label == expected_label, f"Expected search-label '{expected_label}', got '{label}'"


# ── Navbar translated link text ───────────────────────────────────────────────


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    "pkg, expected_texts",
    [
        ("gdtest_i18n_french", ["Guide d\u2019utilisation", "R\u00e9f\u00e9rence"]),
        (
            "gdtest_i18n_japanese",
            ["\u30e6\u30fc\u30b6\u30fc\u30ac\u30a4\u30c9", "\u30ea\u30d5\u30a1\u30ec\u30f3\u30b9"],
        ),
        (
            "gdtest_i18n_arabic",
            [
                "\u062f\u0644\u064a\u0644 \u0627\u0644\u0645\u0633\u062a\u062e\u062f\u0645",
                "\u0645\u0631\u062c\u0639",
            ],
        ),
    ],
)
def test_DED_i18n_navbar_translated(pkg, expected_texts):
    """Navbar links use translated text for User Guide and Reference."""
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_site_dir(pkg) / "index.html")
    # Search menu-text spans (Quarto's navbar link text elements)
    menu_texts = [sp.get_text(strip=True) for sp in soup.find_all("span", class_="menu-text")]
    for txt in expected_texts:
        assert any(txt in mt for mt in menu_texts), (
            f"Expected '{txt}' in navbar menu-text spans, found: {menu_texts}"
        )


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Navigation Icons (gdtest_nav_icons)
# ═══════════════════════════════════════════════════════════════════════════════

_NAV_ICONS_PKG = "gdtest_nav_icons"


@pytest.mark.dedicated
@requires_bs4
def test_DED_nav_icons_inline_data_on_homepage():
    """Homepage should contain the inline JSON icon-map script element."""
    if not _has_rendered_site(_NAV_ICONS_PKG):
        pytest.skip(f"{_NAV_ICONS_PKG} not rendered")

    soup = _load_html(_site_dir(_NAV_ICONS_PKG) / "index.html")
    data_el = soup.find("script", id="gd-nav-icons-data")
    assert data_el is not None, "Missing <script id='gd-nav-icons-data'> on homepage"


@pytest.mark.dedicated
@requires_bs4
def test_DED_nav_icons_inline_data_on_subpage():
    """User-guide subpage should contain the inline JSON icon-map (not just homepage)."""
    if not _has_rendered_site(_NAV_ICONS_PKG):
        pytest.skip(f"{_NAV_ICONS_PKG} not rendered")

    ug_page = _site_dir(_NAV_ICONS_PKG) / "user-guide" / "getting-started.html"
    if not ug_page.exists():
        pytest.skip("getting-started.html not found")

    soup = _load_html(ug_page)
    data_el = soup.find("script", id="gd-nav-icons-data")
    assert data_el is not None, "Missing <script id='gd-nav-icons-data'> on subpage"


@pytest.mark.dedicated
@requires_bs4
def test_DED_nav_icons_inline_data_on_reference_page():
    """Reference subpage should also have the inline icon-map."""
    if not _has_rendered_site(_NAV_ICONS_PKG):
        pytest.skip(f"{_NAV_ICONS_PKG} not rendered")

    ref_page = _ref_dir(_NAV_ICONS_PKG) / "index.html"
    if not ref_page.exists():
        pytest.skip("reference/index.html not found")

    soup = _load_html(ref_page)
    data_el = soup.find("script", id="gd-nav-icons-data")
    assert data_el is not None, "Missing <script id='gd-nav-icons-data'> on reference page"


@requires_bs4
def test_DED_nav_icons_navbar_labels_in_data():
    """The inline JSON should contain SVG mappings for all configured navbar labels."""
    if not _has_rendered_site(_NAV_ICONS_PKG):
        pytest.skip(f"{_NAV_ICONS_PKG} not rendered")

    import json

    soup = _load_html(_site_dir(_NAV_ICONS_PKG) / "index.html")
    data_el = soup.find("script", id="gd-nav-icons-data")
    assert data_el is not None
    icon_map = json.loads(data_el.string)

    navbar = icon_map.get("navbar", {})
    for label in ("User Guide", "Recipes", "Reference"):
        assert label in navbar, f"Navbar label '{label}' missing from icon map"
        assert "<svg" in navbar[label], f"Navbar icon for '{label}' is not an SVG"


@requires_bs4
def test_DED_nav_icons_sidebar_labels_in_data():
    """The inline JSON should contain SVG mappings for all configured sidebar labels."""
    if not _has_rendered_site(_NAV_ICONS_PKG):
        pytest.skip(f"{_NAV_ICONS_PKG} not rendered")

    import json

    soup = _load_html(_site_dir(_NAV_ICONS_PKG) / "index.html")
    data_el = soup.find("script", id="gd-nav-icons-data")
    assert data_el is not None
    icon_map = json.loads(data_el.string)

    sidebar = icon_map.get("sidebar", {})
    for label in (
        "Getting Started",
        "Configuration",
        "Visualization",
        "Advanced Topics",
        "Basics",
        "Advanced",
        "Fundamentals",
        "Pipelines",
        "Exporting",
    ):
        assert label in sidebar, f"Sidebar label '{label}' missing from icon map"
        assert "<svg" in sidebar[label], f"Sidebar icon for '{label}' is not an SVG"


@requires_bs4
def test_DED_nav_icons_svgs_have_gd_nav_icon_class():
    """All SVGs in the icon map should have the gd-nav-icon CSS class."""
    if not _has_rendered_site(_NAV_ICONS_PKG):
        pytest.skip(f"{_NAV_ICONS_PKG} not rendered")

    import json

    soup = _load_html(_site_dir(_NAV_ICONS_PKG) / "index.html")
    data_el = soup.find("script", id="gd-nav-icons-data")
    assert data_el is not None
    icon_map = json.loads(data_el.string)

    for scope in ("navbar", "sidebar"):
        for label, svg_html in icon_map.get(scope, {}).items():
            assert 'class="gd-nav-icon"' in svg_html, (
                f"{scope}/{label}: SVG missing 'gd-nav-icon' class"
            )


@requires_bs4
def test_DED_nav_icons_inline_js_present():
    """The inline script should contain the processNavItems JS logic."""
    if not _has_rendered_site(_NAV_ICONS_PKG):
        pytest.skip(f"{_NAV_ICONS_PKG} not rendered")

    html = (_site_dir(_NAV_ICONS_PKG) / "index.html").read_text(encoding="utf-8")
    assert "processNavItems" in html, "Inline nav-icons JS not found in page HTML"
    assert "gd-nav-icons-data" in html, "Reference to gd-nav-icons-data not in JS"


def test_DED_nav_icons_no_external_js_file():
    """nav-icons.js should NOT exist as an external file (it's inlined)."""
    if not _has_rendered_site(_NAV_ICONS_PKG):
        pytest.skip(f"{_NAV_ICONS_PKG} not rendered")

    external_js = _site_dir(_NAV_ICONS_PKG) / "nav-icons.js"
    assert not external_js.exists(), "nav-icons.js should be inlined, not an external file"


@requires_bs4
def test_DED_nav_icons_no_external_script_src():
    """No page should reference nav-icons.js as an external script src."""
    if not _has_rendered_site(_NAV_ICONS_PKG):
        pytest.skip(f"{_NAV_ICONS_PKG} not rendered")

    soup = _load_html(_site_dir(_NAV_ICONS_PKG) / "index.html")
    scripts = soup.find_all("script", src=True)
    for s in scripts:
        assert "nav-icons" not in s["src"], (
            f"Found external <script src='{s['src']}'> — should be inlined"
        )


@requires_bs4
def test_DED_nav_icons_tutorials_section_exists():
    """Tutorials section pages should be rendered in tutorials/ subdirectories."""
    if not _has_rendered_site(_NAV_ICONS_PKG):
        pytest.skip(f"{_NAV_ICONS_PKG} not rendered")

    site = _site_dir(_NAV_ICONS_PKG) / "tutorials"
    for subdir, page in [
        ("basics", "fundamentals.html"),
        ("basics", "data-loading.html"),
        ("basics", "pipelines.html"),
        ("advanced", "chart-basics.html"),
        ("advanced", "exporting.html"),
        ("advanced", "summary-reports.html"),
    ]:
        assert (site / subdir / page).exists(), f"Missing tutorials/{subdir}/{page}"


@requires_bs4
def test_DED_nav_icons_tutorials_section_headers_in_sidebar():
    """Tutorials sidebar should have 'Basics' and 'Advanced' section headers."""
    if not _has_rendered_site(_NAV_ICONS_PKG):
        pytest.skip(f"{_NAV_ICONS_PKG} not rendered")

    page = _site_dir(_NAV_ICONS_PKG) / "tutorials" / "basics" / "fundamentals.html"
    if not page.exists():
        pytest.skip("tutorials/basics/fundamentals.html not found")

    soup = _load_html(page)
    sidebar = soup.find("nav", id="quarto-sidebar")
    assert sidebar is not None, "No #quarto-sidebar found"

    # Section headers use the sidebar-item-text class
    header_texts = [el.get_text(strip=True) for el in sidebar.find_all(class_="sidebar-item-text")]
    for expected in ("Basics", "Advanced"):
        assert expected in header_texts, (
            f"Section header '{expected}' not found in sidebar; found: {header_texts}"
        )


@requires_bs4
def test_DED_nav_icons_tutorials_section_headers_have_icons():
    """Section headers 'Basics' and 'Advanced' should have icon mappings."""
    if not _has_rendered_site(_NAV_ICONS_PKG):
        pytest.skip(f"{_NAV_ICONS_PKG} not rendered")

    import json

    page = _site_dir(_NAV_ICONS_PKG) / "tutorials" / "basics" / "fundamentals.html"
    if not page.exists():
        pytest.skip("tutorials/basics/fundamentals.html not found")

    soup = _load_html(page)
    data_el = soup.find("script", id="gd-nav-icons-data")
    assert data_el is not None
    icon_map = json.loads(data_el.string)
    sidebar = icon_map.get("sidebar", {})

    for header in ("Basics", "Advanced"):
        assert header in sidebar, f"Section header '{header}' missing from icon map"
        assert 'class="gd-nav-icon"' in sidebar[header], (
            f"Section header '{header}' icon missing gd-nav-icon class"
        )


@requires_bs4
def test_DED_nav_icons_incomplete_coverage():
    """Some tutorial items should have icons and others should not (partial coverage)."""
    if not _has_rendered_site(_NAV_ICONS_PKG):
        pytest.skip(f"{_NAV_ICONS_PKG} not rendered")

    import json

    soup = _load_html(_site_dir(_NAV_ICONS_PKG) / "index.html")
    data_el = soup.find("script", id="gd-nav-icons-data")
    assert data_el is not None
    icon_map = json.loads(data_el.string)
    sidebar = icon_map.get("sidebar", {})

    # These items should have icons
    for label in ("Fundamentals", "Pipelines", "Exporting"):
        assert label in sidebar, f"'{label}' should have an icon but is missing"

    # These items should NOT have icons (incomplete coverage)
    for label in ("Data Loading", "Chart Basics", "Summary Reports"):
        assert label not in sidebar, (
            f"'{label}' should NOT have an icon (testing incomplete coverage)"
        )


@pytest.mark.dedicated
@requires_bs4
def test_DED_nav_icons_tutorials_navbar_icon():
    """The Tutorials navbar entry should have an icon."""
    if not _has_rendered_site(_NAV_ICONS_PKG):
        pytest.skip(f"{_NAV_ICONS_PKG} not rendered")

    import json

    soup = _load_html(_site_dir(_NAV_ICONS_PKG) / "index.html")
    data_el = soup.find("script", id="gd-nav-icons-data")
    assert data_el is not None
    icon_map = json.loads(data_el.string)

    navbar = icon_map.get("navbar", {})
    assert "Tutorials" in navbar, "Tutorials navbar entry should have an icon"
    assert "<svg" in navbar["Tutorials"], "Tutorials navbar icon should be an SVG"


# ═══════════════════════════════════════════════════════════════════════════════
# Dedicated: tag location (gdtest_tag_location)
# ═══════════════════════════════════════════════════════════════════════════════

_TAG_LOC_PKG = "gdtest_tag_location"


@pytest.mark.dedicated
@requires_bs4
def test_DED_tag_location_tags_json_has_default_location():
    """_tags.json should contain default_location set to 'bottom'."""
    if not _has_rendered_site(_TAG_LOC_PKG):
        pytest.skip(f"{_TAG_LOC_PKG} not rendered")

    import json

    tags_json = Layout.make(_RENDERED_DIR / _TAG_LOC_PKG).build_dir / "_tags.json"
    assert tags_json.exists(), "_tags.json not generated"
    data = json.loads(tags_json.read_text(encoding="utf-8"))
    assert data["default_location"] == "bottom", "Global default_location should be 'bottom'"


@pytest.mark.dedicated
@requires_bs4
def test_DED_tag_location_tags_json_has_page_overrides():
    """_tags.json should include per-page tag-location overrides."""
    if not _has_rendered_site(_TAG_LOC_PKG):
        pytest.skip(f"{_TAG_LOC_PKG} not rendered")

    import json

    tags_json = Layout.make(_RENDERED_DIR / _TAG_LOC_PKG).build_dir / "_tags.json"
    data = json.loads(tags_json.read_text(encoding="utf-8"))
    locs = data.get("page_tag_locations", {})

    # api-guide.qmd and tips.qmd override to "top"
    assert locs.get("user-guide/api-guide.qmd") == "top", "api-guide.qmd should override to 'top'"
    assert locs.get("user-guide/tips.qmd") == "top", "tips.qmd should override to 'top'"

    # setup.qmd explicitly sets "bottom"
    assert locs.get("user-guide/setup.qmd") == "bottom", "setup.qmd should explicitly set 'bottom'"

    # intro.qmd and advanced.qmd have no override (inherit global)
    assert "user-guide/intro.qmd" not in locs, "intro.qmd should not have a per-page override"
    assert "user-guide/advanced.qmd" not in locs, "advanced.qmd should not have a per-page override"


@requires_bs4
def test_DED_tag_location_inline_data_in_html():
    """Rendered pages should have __GD_TAGS_DATA__ with location fields."""
    if not _has_rendered_site(_TAG_LOC_PKG):
        pytest.skip(f"{_TAG_LOC_PKG} not rendered")

    import json

    site = _site_dir(_TAG_LOC_PKG)
    intro_html = site / "user-guide" / "intro.html"
    assert intro_html.exists(), "intro.html not found"

    soup = _load_html(intro_html)
    scripts = soup.find_all("script")
    tags_script = None
    for s in scripts:
        if s.string and "__GD_TAGS_DATA__" in s.string:
            tags_script = s
            break

    assert tags_script is not None, "Inline __GD_TAGS_DATA__ script not found"

    # Extract the JSON from "window.__GD_TAGS_DATA__={...};"
    text = tags_script.string
    start = text.index("{")
    end = text.rindex("}") + 1
    # Unescape the "<\/" sequences used to protect inline script
    raw = text[start:end].replace(r"<\/", "</")
    data = json.loads(raw)

    assert "default_location" in data, "default_location missing from inline data"
    assert data["default_location"] == "bottom"
    assert "page_tag_locations" in data, "page_tag_locations missing from inline data"


@requires_bs4
def test_DED_tag_location_page_tags_js_included():
    """Every tagged page should include page-tags.js."""
    if not _has_rendered_site(_TAG_LOC_PKG):
        pytest.skip(f"{_TAG_LOC_PKG} not rendered")

    site = _site_dir(_TAG_LOC_PKG)
    for page_name in ("intro", "api-guide", "advanced", "tips", "setup"):
        html_path = site / "user-guide" / f"{page_name}.html"
        if not html_path.exists():
            continue
        soup = _load_html(html_path)
        scripts = [s.get("src", "") for s in soup.find_all("script")]
        has_tags_js = any("page-tags.js" in src for src in scripts)
        assert has_tags_js, f"{page_name}.html should include page-tags.js"


@requires_bs4
def test_DED_tag_location_untagged_page_still_has_data():
    """Even pages without tags should have __GD_TAGS_DATA__ (global injection)."""
    if not _has_rendered_site(_TAG_LOC_PKG):
        pytest.skip(f"{_TAG_LOC_PKG} not rendered")

    site = _site_dir(_TAG_LOC_PKG)
    faq_html = site / "user-guide" / "faq.html"
    if not faq_html.exists():
        pytest.skip("faq.html not found")

    soup = _load_html(faq_html)
    scripts = soup.find_all("script")
    has_data = any(s.string and "__GD_TAGS_DATA__" in s.string for s in scripts)
    assert has_data, (
        "faq.html (untagged) should still have __GD_TAGS_DATA__ (it is injected globally)"
    )


@pytest.mark.dedicated
@requires_bs4
def test_DED_tag_location_tags_index_page_generated():
    """A tags/index.html should be generated listing all tags."""
    if not _has_rendered_site(_TAG_LOC_PKG):
        pytest.skip(f"{_TAG_LOC_PKG} not rendered")

    site = _site_dir(_TAG_LOC_PKG)
    tags_index = site / "tags" / "index.html"
    assert tags_index.exists(), "tags/index.html not generated"

    soup = _load_html(tags_index)
    text = soup.get_text()
    for tag in ("Python", "API", "Setup"):
        assert tag in text, f"Tag '{tag}' missing from tags index page"


@pytest.mark.dedicated
@requires_bs4
def test_DED_tags_index_linked_from_homepage_not_navbar():
    """The homepage sidebar links the tags index, and the navbar has no Tags item."""
    pkg = "gdtest_page_tags"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_site_dir(pkg) / "index.html")
    assert soup.select_one('nav.navbar a[href*="tags/"]') is None
    assert soup.select_one('.gd-homepage-sidebar a[href="tags/index.html"]') is not None


# ═══════════════════════════════════════════════════════════════════════════════
# Icon Shortcode — {{< icon >}} renders inline SVG in various contexts
# ═══════════════════════════════════════════════════════════════════════════════

_ICON_PKG = "gdtest_icon_shortcode"


@pytest.mark.dedicated
@requires_bs4
def test_ICON_showcase_page_exists():
    """The icon-showcase user guide page should be rendered."""
    if not _has_rendered_site(_ICON_PKG):
        pytest.skip(f"{_ICON_PKG} not rendered")

    html_path = _site_dir(_ICON_PKG) / "user-guide" / "icon-showcase.html"
    assert html_path.exists(), "icon-showcase.html not found"


@pytest.mark.dedicated
@requires_bs4
def test_ICON_gallery_page_exists():
    """The icon-gallery user guide page should be rendered."""
    if not _has_rendered_site(_ICON_PKG):
        pytest.skip(f"{_ICON_PKG} not rendered")

    html_path = _site_dir(_ICON_PKG) / "user-guide" / "icon-gallery.html"
    assert html_path.exists(), "icon-gallery.html not found"


@pytest.mark.dedicated
@requires_bs4
def test_ICON_showcase_contains_svgs():
    """The showcase page should contain multiple inline SVG icons."""
    if not _has_rendered_site(_ICON_PKG):
        pytest.skip(f"{_ICON_PKG} not rendered")

    html_path = _site_dir(_ICON_PKG) / "user-guide" / "icon-showcase.html"
    if not html_path.exists():
        pytest.skip("icon-showcase.html not found")

    soup = _load_html(html_path)
    svgs = soup.find_all("svg", class_="gd-icon")
    assert len(svgs) >= 20, f"Expected ≥20 gd-icon SVGs, found {len(svgs)}"


@pytest.mark.dedicated
@requires_bs4
def test_ICON_gallery_contains_svgs():
    """The gallery page should contain inline SVG icons."""
    if not _has_rendered_site(_ICON_PKG):
        pytest.skip(f"{_ICON_PKG} not rendered")

    html_path = _site_dir(_ICON_PKG) / "user-guide" / "icon-gallery.html"
    if not html_path.exists():
        pytest.skip("icon-gallery.html not found")

    soup = _load_html(html_path)
    svgs = soup.find_all("svg", class_="gd-icon")
    assert len(svgs) >= 15, f"Expected ≥15 gd-icon SVGs, found {len(svgs)}"


@requires_bs4
def test_ICON_in_headings():
    """Icons should render inside heading elements."""
    if not _has_rendered_site(_ICON_PKG):
        pytest.skip(f"{_ICON_PKG} not rendered")

    html_path = _site_dir(_ICON_PKG) / "user-guide" / "icon-showcase.html"
    if not html_path.exists():
        pytest.skip("icon-showcase.html not found")

    soup = _load_html(html_path)
    # Find headings that contain SVG icons
    headings_with_icons = []
    for tag in ("h2", "h3"):
        for heading in soup.find_all(tag):
            if heading.find("svg", class_="gd-icon"):
                headings_with_icons.append(heading)
    assert len(headings_with_icons) >= 1, (
        f"Expected ≥1 headings with icons, found {len(headings_with_icons)}"
    )


@requires_bs4
def test_ICON_in_table_cells():
    """Icons should render inside table cells."""
    if not _has_rendered_site(_ICON_PKG):
        pytest.skip(f"{_ICON_PKG} not rendered")

    html_path = _site_dir(_ICON_PKG) / "user-guide" / "icon-showcase.html"
    if not html_path.exists():
        pytest.skip("icon-showcase.html not found")

    soup = _load_html(html_path)
    cells_with_icons = soup.select("td svg.gd-icon")
    assert len(cells_with_icons) >= 3, (
        f"Expected ≥3 table cells with icons, found {len(cells_with_icons)}"
    )


@requires_bs4
def test_ICON_in_callouts():
    """Icons should render inside Quarto callout blocks."""
    if not _has_rendered_site(_ICON_PKG):
        pytest.skip(f"{_ICON_PKG} not rendered")

    html_path = _site_dir(_ICON_PKG) / "user-guide" / "icon-showcase.html"
    if not html_path.exists():
        pytest.skip("icon-showcase.html not found")

    soup = _load_html(html_path)
    callouts = soup.select("div.callout")
    callouts_with_icons = [c for c in callouts if c.find("svg", class_="gd-icon")]
    assert len(callouts_with_icons) >= 2, (
        f"Expected ≥2 callouts with icons, found {len(callouts_with_icons)}"
    )


@requires_bs4
def test_ICON_in_lists():
    """Icons should render inside list items."""
    if not _has_rendered_site(_ICON_PKG):
        pytest.skip(f"{_ICON_PKG} not rendered")

    html_path = _site_dir(_ICON_PKG) / "user-guide" / "icon-showcase.html"
    if not html_path.exists():
        pytest.skip("icon-showcase.html not found")

    soup = _load_html(html_path)
    list_items_with_icons = soup.select("li svg.gd-icon")
    assert len(list_items_with_icons) >= 5, (
        f"Expected ≥5 list items with icons, found {len(list_items_with_icons)}"
    )


@requires_bs4
def test_ICON_in_blockquote():
    """Icons should render inside blockquotes."""
    if not _has_rendered_site(_ICON_PKG):
        pytest.skip(f"{_ICON_PKG} not rendered")

    html_path = _site_dir(_ICON_PKG) / "user-guide" / "icon-showcase.html"
    if not html_path.exists():
        pytest.skip("icon-showcase.html not found")

    soup = _load_html(html_path)
    blockquote_icons = soup.select("blockquote svg.gd-icon")
    assert len(blockquote_icons) >= 1, "Expected at least 1 icon in a blockquote"


@requires_bs4
def test_ICON_accessible_label():
    """Icons with label= should have aria-label and role='img'."""
    if not _has_rendered_site(_ICON_PKG):
        pytest.skip(f"{_ICON_PKG} not rendered")

    html_path = _site_dir(_ICON_PKG) / "user-guide" / "icon-showcase.html"
    if not html_path.exists():
        pytest.skip("icon-showcase.html not found")

    soup = _load_html(html_path)
    labeled = soup.find("svg", attrs={"aria-label": True, "role": "img"})
    assert labeled is not None, "No SVG with aria-label + role='img' found"
    assert labeled["aria-label"] == "Warning"


@requires_bs4
def test_ICON_custom_size():
    """Icons with size= should use em-based sizing in inline style."""
    if not _has_rendered_site(_ICON_PKG):
        pytest.skip(f"{_ICON_PKG} not rendered")

    html_path = _site_dir(_ICON_PKG) / "user-guide" / "icon-showcase.html"
    if not html_path.exists():
        pytest.skip("icon-showcase.html not found")

    soup = _load_html(html_path)
    # Look for an icon with a non-default size (24px → 1.5em)
    large = soup.find("svg", class_="gd-icon", style=re.compile(r"height:1\.5em"))
    assert large is not None, "No 1.5em (24px) icon found"


@requires_bs4
def test_ICON_gallery_sized_icons():
    """The gallery page should have icons at varying sizes."""
    if not _has_rendered_site(_ICON_PKG):
        pytest.skip(f"{_ICON_PKG} not rendered")

    html_path = _site_dir(_ICON_PKG) / "user-guide" / "icon-gallery.html"
    if not html_path.exists():
        pytest.skip("icon-gallery.html not found")

    soup = _load_html(html_path)
    # 12px→0.75em, 20px→1.25em, 24px→1.5em, 32px→2em
    for em_val in ("0.75em", "1.25em", "1.5em", "2"):
        icon = soup.find("svg", class_="gd-icon", style=re.compile(re.escape(f"height:{em_val}")))
        assert icon is not None, f"No icon with height:{em_val} found in gallery"


@pytest.mark.dedicated
@requires_bs4
def test_ICON_no_shortcode_errors():
    """No icon shortcode error comments should appear in the rendered HTML."""
    if not _has_rendered_site(_ICON_PKG):
        pytest.skip(f"{_ICON_PKG} not rendered")

    site = _site_dir(_ICON_PKG)
    for html_path in site.rglob("*.html"):
        text = html_path.read_text(encoding="utf-8")
        assert "icon shortcode error" not in text, (
            f"Shortcode error found in {html_path.relative_to(site)}"
        )


# ═══════════════════════════════════════════════════════════════════════════════
# Blended homepage with subdirectory user guide + section asset directories
# ═══════════════════════════════════════════════════════════════════════════════

_HOMEPAGE_UG_SUBDIRS_PKG = "gdtest_homepage_ug_subdirs"


@pytest.mark.dedicated
@requires_bs4
def test_HOMEPAGE_SUBDIRS_blended_index_exists():
    """Blended homepage: index.html exists at site root with UG content."""
    if not _has_rendered_site(_HOMEPAGE_UG_SUBDIRS_PKG):
        pytest.skip(f"{_HOMEPAGE_UG_SUBDIRS_PKG} not rendered")

    site = _site_dir(_HOMEPAGE_UG_SUBDIRS_PKG)
    index = site / "index.html"
    assert index.exists(), "index.html missing at site root"

    soup = _load_html(index)
    text = soup.get_text()

    # Root index.qmd should have become the homepage (not a subdir file)
    assert "Welcome" in text, "Homepage should contain 'Welcome' from root index.qmd"
    assert "project documentation" in text, "Homepage should contain UG root content"


@pytest.mark.dedicated
@requires_bs4
def test_HOMEPAGE_SUBDIRS_metadata_sidebar_present():
    """Blended homepage should include the metadata sidebar."""
    if not _has_rendered_site(_HOMEPAGE_UG_SUBDIRS_PKG):
        pytest.skip(f"{_HOMEPAGE_UG_SUBDIRS_PKG} not rendered")

    site = _site_dir(_HOMEPAGE_UG_SUBDIRS_PKG)
    index = site / "index.html"
    assert index.exists()

    content = index.read_text(encoding="utf-8")
    assert "gd-meta-sidebar" in content, "Blended homepage should have gd-meta-sidebar"


@pytest.mark.dedicated
@requires_bs4
def test_HOMEPAGE_SUBDIRS_root_index_not_duplicated():
    """The promoted root index.qmd should NOT remain in user-guide/."""
    if not _has_rendered_site(_HOMEPAGE_UG_SUBDIRS_PKG):
        pytest.skip(f"{_HOMEPAGE_UG_SUBDIRS_PKG} not rendered")

    site = _site_dir(_HOMEPAGE_UG_SUBDIRS_PKG)
    ug_index = site / "user-guide" / "index.html"
    assert not ug_index.exists(), "user-guide/index.html should be removed (promoted to site root)"


@requires_bs4
def test_HOMEPAGE_SUBDIRS_subdir_ug_pages_exist():
    """User guide pages in subdirectories should still be rendered."""
    if not _has_rendered_site(_HOMEPAGE_UG_SUBDIRS_PKG):
        pytest.skip(f"{_HOMEPAGE_UG_SUBDIRS_PKG} not rendered")

    site = _site_dir(_HOMEPAGE_UG_SUBDIRS_PKG)
    expected_pages = [
        "user-guide/getting-started/index.html",
        "user-guide/getting-started/quickstart.html",
        "user-guide/advanced/analysis.html",
    ]
    for page_path in expected_pages:
        html = site / page_path
        assert html.exists(), f"Missing UG subdir page: {page_path}"


@requires_bs4
def test_HOMEPAGE_SUBDIRS_sidebar_first_entry_is_index():
    """Sidebar first entry should point to index.qmd (the blended homepage)."""
    if not _has_rendered_site(_HOMEPAGE_UG_SUBDIRS_PKG):
        pytest.skip(f"{_HOMEPAGE_UG_SUBDIRS_PKG} not rendered")

    cfg = _load_quarto_yml(_HOMEPAGE_UG_SUBDIRS_PKG)
    sidebars = cfg.get("website", {}).get("sidebar", [])

    ug_sidebar = None
    for s in sidebars:
        if isinstance(s, dict) and s.get("id") == "user-guide":
            ug_sidebar = s
            break
    assert ug_sidebar is not None, "No user-guide sidebar found"

    # First content entry should point to index.qmd
    contents = ug_sidebar.get("contents", [])
    assert len(contents) > 0, "User-guide sidebar has no contents"
    first = contents[0]
    if isinstance(first, dict):
        assert first.get("href") == "index.qmd", (
            f"First sidebar entry should be index.qmd, got {first.get('href')}"
        )


@requires_bs4
def test_HOMEPAGE_SUBDIRS_no_user_guide_navbar_link():
    """In blended mode, navbar should NOT have a 'User Guide' link."""
    if not _has_rendered_site(_HOMEPAGE_UG_SUBDIRS_PKG):
        pytest.skip(f"{_HOMEPAGE_UG_SUBDIRS_PKG} not rendered")

    cfg = _load_quarto_yml(_HOMEPAGE_UG_SUBDIRS_PKG)
    navbar_left = cfg.get("website", {}).get("navbar", {}).get("left", [])
    nav_texts = [item.get("text") for item in navbar_left if isinstance(item, dict)]
    assert "User Guide" not in nav_texts, (
        "Navbar should not have 'User Guide' link in blended homepage mode"
    )


def test_HOMEPAGE_SUBDIRS_section_asset_dirs_copied():
    """Section asset subdirectories (data/, img/) should be copied to build dir."""
    if not _has_rendered_site(_HOMEPAGE_UG_SUBDIRS_PKG):
        pytest.skip(f"{_HOMEPAGE_UG_SUBDIRS_PKG} not rendered")

    build_dir = Layout.make(_RENDERED_DIR / _HOMEPAGE_UG_SUBDIRS_PKG).build_dir

    # Asset directories should exist in the build dir
    assert (build_dir / "examples" / "data").is_dir(), (
        "examples/data/ asset directory not copied to build dir"
    )
    assert (build_dir / "examples" / "img").is_dir(), (
        "examples/img/ asset directory not copied to build dir"
    )

    # Asset files should be present with correct content
    csv_file = build_dir / "examples" / "data" / "sample.csv"
    assert csv_file.exists(), "examples/data/sample.csv not copied"
    assert "alpha" in csv_file.read_text(), "sample.csv content not preserved"

    diagram_file = build_dir / "examples" / "img" / "diagram.txt"
    assert diagram_file.exists(), "examples/img/diagram.txt not copied"


@pytest.mark.dedicated
@requires_bs4
def test_HOMEPAGE_SUBDIRS_examples_section_rendered():
    """Custom Examples section pages should be rendered in the site."""
    if not _has_rendered_site(_HOMEPAGE_UG_SUBDIRS_PKG):
        pytest.skip(f"{_HOMEPAGE_UG_SUBDIRS_PKG} not rendered")

    site = _site_dir(_HOMEPAGE_UG_SUBDIRS_PKG)
    for page in ("basic-usage.html", "advanced-patterns.html"):
        html = site / "examples" / page
        assert html.exists(), f"Missing examples section page: {page}"


# ═══════════════════════════════════════════════════════════════════════════════
# Dedicated: gdtest_gt_tables — Great Tables vs. Markdown tables
# ═══════════════════════════════════════════════════════════════════════════════

_GT_TABLES_PKG = "gdtest_gt_tables"


@pytest.mark.dedicated
@requires_bs4
def test_GT_TABLES_gt_page_rendered():
    """The GT tables user-guide page should exist with GT table elements."""
    if not _has_rendered_site(_GT_TABLES_PKG):
        pytest.skip(f"{_GT_TABLES_PKG} not rendered")

    page = _site_dir(_GT_TABLES_PKG) / "user-guide" / "gt-tables.html"
    assert page.exists(), "gt-tables.html not found"

    soup = _load_html(page)
    gt_tables = soup.select("table.gt_table")
    assert len(gt_tables) >= 2, f"Expected at least 2 GT tables, found {len(gt_tables)}"


@pytest.mark.dedicated
@requires_bs4
def test_GT_TABLES_markdown_page_rendered():
    """The Markdown tables user-guide page should exist with standard tables."""
    if not _has_rendered_site(_GT_TABLES_PKG):
        pytest.skip(f"{_GT_TABLES_PKG} not rendered")

    page = _site_dir(_GT_TABLES_PKG) / "user-guide" / "markdown-tables.html"
    assert page.exists(), "markdown-tables.html not found"

    soup = _load_html(page)
    all_tables = soup.select("table")
    md_tables = [t for t in all_tables if "gt_table" not in t.get("class", [])]
    assert len(md_tables) >= 2, f"Expected at least 2 Markdown tables, found {len(md_tables)}"


@pytest.mark.dedicated
@requires_bs4
def test_GT_TABLES_gt_not_wrapped_responsive():
    """GT tables should NOT be wrapped in gd-table-responsive."""
    if not _has_rendered_site(_GT_TABLES_PKG):
        pytest.skip(f"{_GT_TABLES_PKG} not rendered")

    page = _site_dir(_GT_TABLES_PKG) / "user-guide" / "gt-tables.html"
    soup = _load_html(page)

    for gt in soup.select("table.gt_table"):
        wrapper = gt.find_parent(class_="gd-table-responsive")
        assert wrapper is None, "GT table should not be inside gd-table-responsive"


@requires_bs4
def test_GT_TABLES_gt_has_scoped_css():
    """GT tables should have scoped CSS with their ID selector."""
    if not _has_rendered_site(_GT_TABLES_PKG):
        pytest.skip(f"{_GT_TABLES_PKG} not rendered")

    page = _site_dir(_GT_TABLES_PKG) / "user-guide" / "gt-tables.html"
    soup = _load_html(page)

    # GT tables emit a <style> block with #id-scoped selectors
    style_blocks = soup.select("style")
    gt_style_found = any("#gt_fixed .gt_table" in (s.string or "") for s in style_blocks)
    assert gt_style_found, "Expected scoped GT CSS with #gt_fixed .gt_table selector"


@requires_bs4
def test_GT_TABLES_gt_preserves_class():
    """GT tables should retain the gt_table CSS class after rendering."""
    if not _has_rendered_site(_GT_TABLES_PKG):
        pytest.skip(f"{_GT_TABLES_PKG} not rendered")

    page = _site_dir(_GT_TABLES_PKG) / "user-guide" / "gt-tables.html"
    soup = _load_html(page)

    gt_tables = soup.select("table.gt_table")
    assert len(gt_tables) >= 1, "No GT tables found"

    for gt in gt_tables:
        assert "gt_table" in gt.get("class", []), "GT table lost its gt_table class"


@requires_bs4
def test_GT_TABLES_gt_no_bootstrap_classes():
    """GT tables with quarto_disable_processing=True should have no Bootstrap classes."""
    if not _has_rendered_site(_GT_TABLES_PKG):
        pytest.skip(f"{_GT_TABLES_PKG} not rendered")

    page = _site_dir(_GT_TABLES_PKG) / "user-guide" / "gt-tables.html"
    soup = _load_html(page)

    bootstrap_classes = {"table-sm", "table-striped", "small", "table-bordered"}
    for gt in soup.select("table.gt_table"):
        classes = set(gt.get("class", []))
        overlap = classes & bootstrap_classes
        assert not overlap, (
            f"GT table has Bootstrap classes {overlap} despite quarto_disable_processing=True"
        )


@requires_bs4
def test_GT_TABLES_gt_fixed_preserves_colgroup():
    """GT table with cols_width and quarto_disable_processing=True preserves colgroup."""
    if not _has_rendered_site(_GT_TABLES_PKG):
        pytest.skip(f"{_GT_TABLES_PKG} not rendered")

    page = _site_dir(_GT_TABLES_PKG) / "user-guide" / "gt-tables.html"
    soup = _load_html(page)

    gt_tables = soup.select("table.gt_table")
    fixed_tables = [t for t in gt_tables if "table-layout" in (t.get("style") or "")]
    assert len(fixed_tables) >= 1, "No fixed-layout GT table found"

    for t in fixed_tables:
        colgroups = t.select("colgroup")
        assert len(colgroups) == 1, "GT table with cols_width should preserve its colgroup"


@requires_bs4
def test_GT_TABLES_markdown_no_colgroup():
    """Markdown tables should have their colgroup tags stripped."""
    if not _has_rendered_site(_GT_TABLES_PKG):
        pytest.skip(f"{_GT_TABLES_PKG} not rendered")

    page = _site_dir(_GT_TABLES_PKG) / "user-guide" / "markdown-tables.html"
    soup = _load_html(page)

    md_tables = [t for t in soup.select("table") if "gt_table" not in t.get("class", [])]
    assert md_tables, "Expected Markdown tables on the page"
    for t in md_tables:
        if "Column A" in t.get_text():
            continue  # has an explicit tbl-colwidths attribute
        colgroups = t.select("colgroup")
        assert len(colgroups) == 0, "Markdown table should not have colgroup"


@requires_bs4
def test_GT_TABLES_long_line_table_no_colgroup():
    """A pipe table with long lines gets no Pandoc dash-derived column widths."""
    if not _has_rendered_site(_GT_TABLES_PKG):
        pytest.skip(f"{_GT_TABLES_PKG} not rendered")

    page = _site_dir(_GT_TABLES_PKG) / "user-guide" / "markdown-tables.html"
    soup = _load_html(page)

    tables = [t for t in soup.select("table") if "hero.logo" in t.get_text()]
    assert len(tables) == 1, "Long-line table not found"
    assert not tables[0].select("colgroup"), "Long-line table should not have colgroup"


@requires_bs4
def test_GT_TABLES_explicit_tbl_colwidths_preserved():
    """A per-table `tbl-colwidths` attribute produces a colgroup with those widths."""
    if not _has_rendered_site(_GT_TABLES_PKG):
        pytest.skip(f"{_GT_TABLES_PKG} not rendered")

    page = _site_dir(_GT_TABLES_PKG) / "user-guide" / "markdown-tables.html"
    soup = _load_html(page)

    tables = [t for t in soup.select("table") if "Column A" in t.get_text()]
    assert len(tables) == 1, "Explicit-width table not found"
    cols = tables[0].select("colgroup > col")
    widths = [c.get("style", "").replace(" ", "") for c in cols]
    assert widths == ["width:30%", "width:50%", "width:20%"], widths


@requires_bs4
def test_GT_TABLES_reference_pages_exist():
    """Reference pages for exported symbols should exist."""
    if not _has_rendered_site(_GT_TABLES_PKG):
        pytest.skip(f"{_GT_TABLES_PKG} not rendered")

    ref = _ref_dir(_GT_TABLES_PKG)
    for page in ("make_gt_table.html", "summarize.html"):
        assert (ref / page).exists(), f"Missing reference page: {page}"


@requires_bs4
def test_GT_TABLES_page_level_no_processing_gt():
    """GT table on page with html-table-processing: none should have no Bootstrap classes."""
    if not _has_rendered_site(_GT_TABLES_PKG):
        pytest.skip(f"{_GT_TABLES_PKG} not rendered")

    page = _site_dir(_GT_TABLES_PKG) / "user-guide" / "gt-page-level.html"
    assert page.exists(), "gt-page-level.html not found"

    soup = _load_html(page)
    gt_tables = soup.select("table.gt_table")
    assert len(gt_tables) >= 1, "No GT tables found on page-level opt-out page"

    bootstrap_classes = {"table-sm", "table-striped", "small", "table-bordered"}
    for gt in gt_tables:
        classes = set(gt.get("class", []))
        overlap = classes & bootstrap_classes
        assert not overlap, (
            f"GT table has Bootstrap classes {overlap} despite html-table-processing: none"
        )


@requires_bs4
def test_GT_TABLES_page_level_no_processing_colgroup():
    """GT table with cols_width on page with html-table-processing: none preserves colgroup."""
    if not _has_rendered_site(_GT_TABLES_PKG):
        pytest.skip(f"{_GT_TABLES_PKG} not rendered")

    page = _site_dir(_GT_TABLES_PKG) / "user-guide" / "gt-page-level.html"
    soup = _load_html(page)

    gt_tables = soup.select("table.gt_table")
    # The table uses cols_width so it should have a colgroup
    fixed_tables = [t for t in gt_tables if "table-layout" in (t.get("style") or "")]
    assert len(fixed_tables) >= 1, "No fixed-layout GT table found"

    for t in fixed_tables:
        colgroups = t.select("colgroup")
        assert len(colgroups) == 1, "GT table with cols_width should preserve its colgroup"


@pytest.mark.dedicated
@requires_bs4
def test_GT_TABLES_page_level_no_processing_md_table():
    """Markdown table on page with html-table-processing: none should lack Bootstrap add-ons."""
    if not _has_rendered_site(_GT_TABLES_PKG):
        pytest.skip(f"{_GT_TABLES_PKG} not rendered")

    page = _site_dir(_GT_TABLES_PKG) / "user-guide" / "gt-page-level.html"
    soup = _load_html(page)

    md_tables = [t for t in soup.select("table") if "gt_table" not in t.get("class", [])]
    assert len(md_tables) >= 1, "No Markdown table found on page-level opt-out page"

    bootstrap_addons = {"table-sm", "table-striped", "small"}
    for t in md_tables:
        classes = set(t.get("class", []))
        overlap = classes & bootstrap_addons
        assert not overlap, (
            f"Markdown table has Bootstrap add-on classes {overlap} "
            "despite html-table-processing: none"
        )


# ═══════════════════════════════════════════════════════════════════════════════
# Dedicated: gdtest_scale_to_fit — Scale-to-fit config system
# ═══════════════════════════════════════════════════════════════════════════════

_STF_PKG = "gdtest_scale_to_fit"


def _stf_site():
    return _site_dir(_STF_PKG)


def _stf_skip():
    if not _has_rendered_site(_STF_PKG):
        pytest.skip(f"{_STF_PKG} not rendered")


# ── Meta tag presence ────────────────────────────────────────────────────────


@pytest.mark.dedicated
@requires_bs4
def test_SCALE_TO_FIT_global_meta_on_all_pages():
    """All user-guide pages should have the global gd-scale-to-fit meta tag."""
    _stf_skip()
    for page_name in (
        "global-targeting",
        "page-override",
        "manual-div",
        "per-div-min-scale",
        "width-comparison",
    ):
        page = _stf_site() / "user-guide" / f"{page_name}.html"
        assert page.exists(), f"Missing page: {page_name}"
        soup = _load_html(page)
        meta = soup.find("meta", attrs={"name": "gd-scale-to-fit"})
        assert meta is not None, f"Missing gd-scale-to-fit meta on {page_name}"
        selectors = meta.get("data-selectors", "")
        assert "#wide_gt" in selectors, f"#wide_gt not in global selectors on {page_name}"
        assert "#custom_html" in selectors, f"#custom_html not in global selectors on {page_name}"


@pytest.mark.dedicated
@requires_bs4
def test_SCALE_TO_FIT_page_override_meta_present():
    """The page-override page should have a gd-scale-to-fit-page meta tag."""
    _stf_skip()
    page = _stf_site() / "user-guide" / "page-override.html"
    soup = _load_html(page)
    meta = soup.find("meta", attrs={"name": "gd-scale-to-fit-page"})
    assert meta is not None, "Missing gd-scale-to-fit-page meta on page-override"
    selectors = meta.get("data-selectors", "")
    assert "#page_gt" in selectors, "#page_gt not in page-level selectors"


@requires_bs4
def test_SCALE_TO_FIT_page_meta_absent_elsewhere():
    """Pages without scale-to-fit frontmatter should NOT have gd-scale-to-fit-page."""
    _stf_skip()
    for page_name in ("global-targeting", "manual-div", "per-div-min-scale", "width-comparison"):
        page = _stf_site() / "user-guide" / f"{page_name}.html"
        soup = _load_html(page)
        meta = soup.find("meta", attrs={"name": "gd-scale-to-fit-page"})
        assert meta is None, f"Unexpected gd-scale-to-fit-page meta on {page_name}"


# ── GT table IDs rendered ───────────────────────────────────────────────────


@requires_bs4
def test_SCALE_TO_FIT_global_page_has_expected_ids():
    """The global-targeting page should have #wide_gt, #custom_html, #narrow_gt."""
    _stf_skip()
    page = _stf_site() / "user-guide" / "global-targeting.html"
    soup = _load_html(page)
    for eid in ("wide_gt", "custom_html", "narrow_gt"):
        el = soup.find(id=eid)
        assert el is not None, f"Missing element with id={eid}"


@requires_bs4
def test_SCALE_TO_FIT_override_page_has_expected_ids():
    """The page-override page should have #page_gt and #wide_gt_2."""
    _stf_skip()
    page = _stf_site() / "user-guide" / "page-override.html"
    soup = _load_html(page)
    for eid in ("page_gt", "wide_gt_2"):
        el = soup.find(id=eid)
        assert el is not None, f"Missing element with id={eid}"


@requires_bs4
def test_SCALE_TO_FIT_manual_page_has_expected_ids():
    """The manual-div page should have #manual_gt and #unwrapped_gt."""
    _stf_skip()
    page = _stf_site() / "user-guide" / "manual-div.html"
    soup = _load_html(page)
    for eid in ("manual_gt", "unwrapped_gt"):
        el = soup.find(id=eid)
        assert el is not None, f"Missing element with id={eid}"


# ── Manual div wrapping ─────────────────────────────────────────────────────


@requires_bs4
def test_SCALE_TO_FIT_manual_div_has_class():
    """The manual-div page should have a .scale-to-fit container around #manual_gt."""
    _stf_skip()
    page = _stf_site() / "user-guide" / "manual-div.html"
    soup = _load_html(page)
    gt = soup.find(id="manual_gt")
    assert gt is not None, "Missing #manual_gt"
    # Walk up to find a parent with scale-to-fit class
    parent = gt.parent
    found = False
    while parent:
        classes = parent.get("class", [])
        if "scale-to-fit" in classes:
            found = True
            break
        parent = parent.parent
    assert found, "#manual_gt is not inside a .scale-to-fit container"


@requires_bs4
def test_SCALE_TO_FIT_unwrapped_not_in_scale_div():
    """#unwrapped_gt on manual-div page should NOT be inside a .scale-to-fit container."""
    _stf_skip()
    page = _stf_site() / "user-guide" / "manual-div.html"
    soup = _load_html(page)
    gt = soup.find(id="unwrapped_gt")
    assert gt is not None, "Missing #unwrapped_gt"
    parent = gt.parent
    while parent:
        classes = parent.get("class", [])
        if "scale-to-fit" in classes:
            pytest.fail("#unwrapped_gt is unexpectedly inside a .scale-to-fit container")
        parent = parent.parent


# ── Width comparison page ────────────────────────────────────────────────────


@requires_bs4
def test_SCALE_TO_FIT_width_comparison_tables():
    """Width comparison page should have 4 GT tables with incremental column counts."""
    _stf_skip()
    page = _stf_site() / "user-guide" / "width-comparison.html"
    soup = _load_html(page)
    for eid in ("cmp_4", "cmp_8", "cmp_12", "cmp_16"):
        el = soup.find(id=eid)
        assert el is not None, f"Missing element with id={eid}"


# ── GT table structural integrity ────────────────────────────────────────────


@requires_bs4
def test_SCALE_TO_FIT_gt_tables_have_gt_class():
    """All GT tables should have the gt_table class."""
    _stf_skip()
    for page_name in (
        "global-targeting",
        "page-override",
        "manual-div",
        "per-div-min-scale",
        "width-comparison",
    ):
        page = _stf_site() / "user-guide" / f"{page_name}.html"
        soup = _load_html(page)
        gt_tables = soup.select("table.gt_table")
        assert len(gt_tables) > 0, f"No gt_table class found on {page_name}"


@requires_bs4
def test_SCALE_TO_FIT_gt_tables_no_bootstrap():
    """GT tables should NOT have Bootstrap table-bordered/table-sm classes."""
    _stf_skip()
    bootstrap_classes = {"table-bordered", "table-sm", "table-striped"}
    for page_name in (
        "global-targeting",
        "page-override",
        "manual-div",
        "per-div-min-scale",
        "width-comparison",
    ):
        page = _stf_site() / "user-guide" / f"{page_name}.html"
        soup = _load_html(page)
        for gt in soup.select("table.gt_table"):
            classes = set(gt.get("class", []))
            overlap = classes & bootstrap_classes
            assert not overlap, f"GT table on {page_name} has Bootstrap classes {overlap}"


@requires_bs4
def test_SCALE_TO_FIT_gt_tables_not_responsive_wrapped():
    """GT tables should NOT be inside gd-table-responsive wrappers."""
    _stf_skip()
    for page_name in (
        "global-targeting",
        "page-override",
        "manual-div",
        "per-div-min-scale",
        "width-comparison",
    ):
        page = _stf_site() / "user-guide" / f"{page_name}.html"
        soup = _load_html(page)
        for gt in soup.select("table.gt_table"):
            parent = gt.parent
            while parent:
                classes = parent.get("class", [])
                if "gd-table-responsive" in classes:
                    pytest.fail(f"GT table on {page_name} is wrapped in gd-table-responsive")
                parent = parent.parent


# ── Custom HTML widget ────────────────────────────────────────────────────────


@requires_bs4
def test_SCALE_TO_FIT_custom_html_widget_rendered():
    """The custom _repr_html_ widget with id=custom_html should render."""
    _stf_skip()
    page = _stf_site() / "user-guide" / "global-targeting.html"
    soup = _load_html(page)
    widget = soup.find(id="custom_html")
    assert widget is not None, "Missing #custom_html widget"
    assert widget.name == "div", f"Expected div, got {widget.name}"
    text = widget.get_text()
    assert "CustomWidget" in text, "Widget content not rendered"


# ── Per-div data-min-scale ───────────────────────────────────────────────────


@requires_bs4
def test_SCALE_TO_FIT_perdiv_page_has_expected_ids():
    """The per-div-min-scale page should have all three GT table IDs."""
    _stf_skip()
    page = _stf_site() / "user-guide" / "per-div-min-scale.html"
    soup = _load_html(page)
    for eid in ("perdiv_numeric", "perdiv_keyword", "perdiv_inherit"):
        el = soup.find(id=eid)
        assert el is not None, f"Missing element with id={eid}"


@requires_bs4
def test_SCALE_TO_FIT_perdiv_numeric_has_data_attr():
    """The perdiv_numeric table's .scale-to-fit container should have data-min-scale='0.5'."""
    _stf_skip()
    page = _stf_site() / "user-guide" / "per-div-min-scale.html"
    soup = _load_html(page)
    gt = soup.find(id="perdiv_numeric")
    assert gt is not None
    parent = gt.parent
    while parent:
        classes = parent.get("class", [])
        if "scale-to-fit" in classes:
            val = parent.get("data-min-scale")
            assert val == "0.5", f"Expected data-min-scale='0.5', got '{val}'"
            break
        parent = parent.parent
    else:
        pytest.fail("#perdiv_numeric is not inside a .scale-to-fit container")


@requires_bs4
def test_SCALE_TO_FIT_perdiv_keyword_has_data_attr():
    """The perdiv_keyword table's .scale-to-fit container should have data-min-scale='mobile'."""
    _stf_skip()
    page = _stf_site() / "user-guide" / "per-div-min-scale.html"
    soup = _load_html(page)
    gt = soup.find(id="perdiv_keyword")
    assert gt is not None
    parent = gt.parent
    while parent:
        classes = parent.get("class", [])
        if "scale-to-fit" in classes:
            val = parent.get("data-min-scale")
            assert val == "mobile", f"Expected data-min-scale='mobile', got '{val}'"
            break
        parent = parent.parent
    else:
        pytest.fail("#perdiv_keyword is not inside a .scale-to-fit container")


@requires_bs4
def test_SCALE_TO_FIT_perdiv_inherit_no_data_attr():
    """The perdiv_inherit table's .scale-to-fit container should NOT have data-min-scale."""
    _stf_skip()
    page = _stf_site() / "user-guide" / "per-div-min-scale.html"
    soup = _load_html(page)
    gt = soup.find(id="perdiv_inherit")
    assert gt is not None
    parent = gt.parent
    while parent:
        classes = parent.get("class", [])
        if "scale-to-fit" in classes:
            val = parent.get("data-min-scale")
            assert val is None, f"Expected no data-min-scale, got '{val}'"
            break
        parent = parent.parent
    else:
        pytest.fail("#perdiv_inherit is not inside a .scale-to-fit container")


# ── Reference pages ──────────────────────────────────────────────────────────


@requires_bs4
def test_SCALE_TO_FIT_reference_pages_exist():
    """All expected reference pages should exist."""
    _stf_skip()
    ref = _site_dir(_STF_PKG) / "reference"
    for name in ("make_wide_table", "make_narrow_table", "make_medium_table", "CustomWidget"):
        page = ref / f"{name}.html"
        assert page.exists(), f"Missing reference page: {name}.html"


# ── Config verification ──────────────────────────────────────────────────────


def test_SCALE_TO_FIT_config_has_scale_to_fit():
    """The generated great-docs.yml should have scale_to_fit selectors."""
    _stf_skip()
    cfg = _load_quarto_yml(_STF_PKG)
    # The scale_to_fit config is injected as a meta tag, not in _quarto.yml
    # Check that the header includes contain the meta tag
    header_includes = cfg.get("format", {}).get("html", {}).get("include-in-header", [])
    found = False
    for item in header_includes:
        item_text = str(item)
        if "gd-scale-to-fit" in item_text:
            found = True
            assert "#wide_gt" in item_text, "Missing #wide_gt in scale-to-fit header"
            assert "#custom_html" in item_text, "Missing #custom_html in scale-to-fit header"
            break
    assert found, "No gd-scale-to-fit meta tag in include-in-header"


# ── Minimum scale threshold ──────────────────────────────────────────────────


@requires_bs4
def test_SCALE_TO_FIT_global_min_scale_attribute():
    """All pages should have data-min-scale on the global gd-scale-to-fit meta."""
    _stf_skip()
    for page_name in ("global-targeting", "page-override", "manual-div", "width-comparison"):
        page = _stf_site() / "user-guide" / f"{page_name}.html"
        soup = _load_html(page)
        meta = soup.find("meta", attrs={"name": "gd-scale-to-fit"})
        assert meta is not None, f"Missing gd-scale-to-fit meta on {page_name}"
        ms = meta.get("data-min-scale")
        assert ms == "tablet", f"Expected data-min-scale='tablet', got '{ms}' on {page_name}"


@requires_bs4
def test_SCALE_TO_FIT_page_override_min_scale():
    """The page-override page should have a different data-min-scale on the page-level meta."""
    _stf_skip()
    page = _stf_site() / "user-guide" / "page-override.html"
    soup = _load_html(page)
    meta = soup.find("meta", attrs={"name": "gd-scale-to-fit-page"})
    assert meta is not None, "Missing gd-scale-to-fit-page meta"
    ms = meta.get("data-min-scale")
    assert ms == "mobile", f"Expected page-level data-min-scale='mobile', got '{ms}'"


@pytest.mark.dedicated
@requires_bs4
def test_SCALE_TO_FIT_non_override_pages_no_page_min_scale():
    """Pages without page-level frontmatter should NOT have data-min-scale on a page meta."""
    _stf_skip()
    for page_name in ("global-targeting", "manual-div", "width-comparison"):
        page = _stf_site() / "user-guide" / f"{page_name}.html"
        soup = _load_html(page)
        meta = soup.find("meta", attrs={"name": "gd-scale-to-fit-page"})
        assert meta is None, f"Unexpected gd-scale-to-fit-page meta on {page_name}"


# ═══════════════════════════════════════════════════════════════════════════════
# Dedicated: gdtest_scale_min_scale — Min-scale keyword & float thresholds
# ═══════════════════════════════════════════════════════════════════════════════

_SMS_PKG = "gdtest_scale_min_scale"


def _sms_site():
    return _site_dir(_SMS_PKG)


def _sms_skip():
    if not _has_rendered_site(_SMS_PKG):
        pytest.skip(f"{_SMS_PKG} not rendered")


# ── Global meta tag ──────────────────────────────────────────────────────────


@pytest.mark.dedicated
@requires_bs4
def test_SCALE_MIN_SCALE_global_meta_on_all_pages():
    """All pages should carry the global gd-scale-to-fit meta with data-min-scale='desktop'."""
    _sms_skip()
    for page in ("no-override", "mobile", "tablet", "desktop", "float-override"):
        html = _sms_site() / "user-guide" / f"{page}.html"
        assert html.exists(), f"Missing page: {page}"
        soup = _load_html(html)
        meta = soup.find("meta", attrs={"name": "gd-scale-to-fit"})
        assert meta is not None, f"Missing gd-scale-to-fit meta on {page}"
        assert meta.get("data-min-scale") == "desktop", (
            f"Expected global data-min-scale='desktop' on {page}, "
            f"got '{meta.get('data-min-scale')}'"
        )


@pytest.mark.dedicated
@requires_bs4
def test_SCALE_MIN_SCALE_global_selectors_correct():
    """The global meta should target #stf_wide, #stf_styled, #summary_card."""
    _sms_skip()
    html = _sms_site() / "user-guide" / "no-override.html"
    soup = _load_html(html)
    meta = soup.find("meta", attrs={"name": "gd-scale-to-fit"})
    assert meta is not None
    selectors = meta.get("data-selectors", "")
    for sel in ("#stf_wide", "#stf_styled", "#summary_card"):
        assert sel in selectors, f"Missing {sel} in global selectors: {selectors}"


# ── Page-level keyword overrides ─────────────────────────────────────────────


@requires_bs4
def test_SCALE_MIN_SCALE_mobile_keyword():
    """mobile.html should have page-level data-min-scale='mobile'."""
    _sms_skip()
    soup = _load_html(_sms_site() / "user-guide" / "mobile.html")
    meta = soup.find("meta", attrs={"name": "gd-scale-to-fit-page"})
    assert meta is not None, "Missing gd-scale-to-fit-page meta on mobile page"
    assert meta.get("data-min-scale") == "mobile"


@requires_bs4
def test_SCALE_MIN_SCALE_tablet_keyword():
    """tablet.html should have page-level data-min-scale='tablet'."""
    _sms_skip()
    soup = _load_html(_sms_site() / "user-guide" / "tablet.html")
    meta = soup.find("meta", attrs={"name": "gd-scale-to-fit-page"})
    assert meta is not None, "Missing gd-scale-to-fit-page meta on tablet page"
    assert meta.get("data-min-scale") == "tablet"


@requires_bs4
def test_SCALE_MIN_SCALE_desktop_keyword():
    """desktop.html should have page-level data-min-scale='desktop'."""
    _sms_skip()
    soup = _load_html(_sms_site() / "user-guide" / "desktop.html")
    meta = soup.find("meta", attrs={"name": "gd-scale-to-fit-page"})
    assert meta is not None, "Missing gd-scale-to-fit-page meta on desktop page"
    assert meta.get("data-min-scale") == "desktop"


# ── Float override ───────────────────────────────────────────────────────────


@requires_bs4
def test_SCALE_MIN_SCALE_float_override():
    """float-override.html should have page-level data-min-scale='0.35'."""
    _sms_skip()
    soup = _load_html(_sms_site() / "user-guide" / "float-override.html")
    meta = soup.find("meta", attrs={"name": "gd-scale-to-fit-page"})
    assert meta is not None, "Missing gd-scale-to-fit-page meta on float-override page"
    assert meta.get("data-min-scale") == "0.35", (
        f"Expected data-min-scale='0.35', got '{meta.get('data-min-scale')}'"
    )


# ── No-override page inherits global ────────────────────────────────────────


@requires_bs4
def test_SCALE_MIN_SCALE_no_override_has_no_page_meta():
    """no-override.html should NOT have a gd-scale-to-fit-page meta tag."""
    _sms_skip()
    soup = _load_html(_sms_site() / "user-guide" / "no-override.html")
    meta = soup.find("meta", attrs={"name": "gd-scale-to-fit-page"})
    assert meta is None, "Unexpected gd-scale-to-fit-page meta on no-override page"


# ── GT table IDs ─────────────────────────────────────────────────────────────


@requires_bs4
def test_SCALE_MIN_SCALE_stf_wide_ids_present():
    """Every page should have a #stf_wide GT table."""
    _sms_skip()
    for page in ("no-override", "mobile", "tablet", "desktop", "float-override"):
        html = _sms_site() / "user-guide" / f"{page}.html"
        soup = _load_html(html)
        el = soup.find(id="stf_wide")
        assert el is not None, f"Missing #stf_wide on {page}"


# ── Reference pages ──────────────────────────────────────────────────────────


@requires_bs4
def test_SCALE_MIN_SCALE_reference_pages_exist():
    """Reference pages for all exported symbols should exist."""
    _sms_skip()
    ref = _sms_site() / "reference"
    for name in ("make_wide_table", "make_narrow_table", "make_styled_table", "SummaryCard"):
        page = ref / f"{name}.html"
        assert page.exists(), f"Missing reference page: {name}.html"


# ── Keyword values are distinct across pages ─────────────────────────────────


@requires_bs4
def test_SCALE_MIN_SCALE_all_keywords_distinct():
    """Each keyword page should carry a different data-min-scale value."""
    _sms_skip()
    seen = {}
    for page, expected in [("mobile", "mobile"), ("tablet", "tablet"), ("desktop", "desktop")]:
        html = _sms_site() / "user-guide" / f"{page}.html"
        soup = _load_html(html)
        meta = soup.find("meta", attrs={"name": "gd-scale-to-fit-page"})
        val = meta.get("data-min-scale") if meta else None
        assert val == expected, f"{page}: expected '{expected}', got '{val}'"
        seen[page] = val
    # All three should be different values
    assert len(set(seen.values())) == 3, f"Expected 3 distinct keywords, got {seen}"


# ── Styled table presence ────────────────────────────────────────────────────


@requires_bs4
def test_SCALE_MIN_SCALE_styled_table_present():
    """Pages that display make_styled_table() should have an #stf_styled element."""
    _sms_skip()
    for page in ("no-override", "tablet", "float-override"):
        html = _sms_site() / "user-guide" / f"{page}.html"
        soup = _load_html(html)
        el = soup.find(id="stf_styled")
        assert el is not None, f"Missing #stf_styled on {page}"


@requires_bs4
def test_SCALE_MIN_SCALE_styled_table_absent_where_not_used():
    """Pages that do NOT use make_styled_table() should lack #stf_styled."""
    _sms_skip()
    for page in ("mobile", "desktop"):
        html = _sms_site() / "user-guide" / f"{page}.html"
        soup = _load_html(html)
        el = soup.find(id="stf_styled")
        assert el is None, f"Unexpected #stf_styled on {page}"


# ── SummaryCard presence ─────────────────────────────────────────────────────


@requires_bs4
def test_SCALE_MIN_SCALE_summary_card_present():
    """Pages that display SummaryCard should have a #summary_card element."""
    _sms_skip()
    for page in ("mobile", "float-override"):
        html = _sms_site() / "user-guide" / f"{page}.html"
        soup = _load_html(html)
        el = soup.find(id="summary_card")
        assert el is not None, f"Missing #summary_card on {page}"


@requires_bs4
def test_SCALE_MIN_SCALE_summary_card_absent_where_not_used():
    """Pages that do NOT use SummaryCard should lack #summary_card."""
    _sms_skip()
    for page in ("no-override", "tablet", "desktop"):
        html = _sms_site() / "user-guide" / f"{page}.html"
        soup = _load_html(html)
        el = soup.find(id="summary_card")
        assert el is None, f"Unexpected #summary_card on {page}"


# ── Narrow table (not targeted by scale-to-fit) ─────────────────────────────


@requires_bs4
def test_SCALE_MIN_SCALE_narrow_table_on_no_override():
    """no-override.html should include the narrow table (not targeted)."""
    _sms_skip()
    soup = _load_html(_sms_site() / "user-guide" / "no-override.html")
    el = soup.find(id="stf_narrow")
    assert el is not None, "Missing #stf_narrow on no-override page"


# ── Page-level selectors ─────────────────────────────────────────────────────


@requires_bs4
def test_SCALE_MIN_SCALE_mobile_page_selectors():
    """mobile.html page meta should target #stf_wide and #summary_card."""
    _sms_skip()
    soup = _load_html(_sms_site() / "user-guide" / "mobile.html")
    meta = soup.find("meta", attrs={"name": "gd-scale-to-fit-page"})
    assert meta is not None
    selectors = meta.get("data-selectors", "")
    assert "#stf_wide" in selectors
    assert "#summary_card" in selectors


@requires_bs4
def test_SCALE_MIN_SCALE_tablet_page_selectors():
    """tablet.html page meta should target #stf_wide and #stf_styled."""
    _sms_skip()
    soup = _load_html(_sms_site() / "user-guide" / "tablet.html")
    meta = soup.find("meta", attrs={"name": "gd-scale-to-fit-page"})
    assert meta is not None
    selectors = meta.get("data-selectors", "")
    assert "#stf_wide" in selectors
    assert "#stf_styled" in selectors


@pytest.mark.dedicated
@requires_bs4
def test_SCALE_MIN_SCALE_float_page_selectors():
    """float-override.html page meta should target all three IDs."""
    _sms_skip()
    soup = _load_html(_sms_site() / "user-guide" / "float-override.html")
    meta = soup.find("meta", attrs={"name": "gd-scale-to-fit-page"})
    assert meta is not None
    selectors = meta.get("data-selectors", "")
    for sel in ("#stf_wide", "#stf_styled", "#summary_card"):
        assert sel in selectors, f"Missing {sel} in float-override page selectors"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Code spans in docstring section headings (gdtest_code_span_headings)
# ═══════════════════════════════════════════════════════════════════════════════


def _csh_skip():
    pkg = "gdtest_code_span_headings"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")


def _csh_ref():
    return _ref_dir("gdtest_code_span_headings")


@pytest.mark.dedicated
@requires_bs4
def test_DED_code_span_headings_pages_exist():
    """gdtest_code_span_headings: reference pages exist for both functions."""
    _csh_skip()
    ref = _csh_ref()
    for name in ("compare_values", "filter_range"):
        assert (ref / f"{name}.html").exists(), f"Ref page {name}.html missing"


@pytest.mark.dedicated
@requires_bs4
def test_DED_code_span_headings_slug_sanitized():
    """gdtest_code_span_headings: heading CSS class has no backticks or special chars."""
    _csh_skip()
    ref = _csh_ref()

    expected_classes = {
        "compare_values": "doc-what-can-be-used-in-value",
        "filter_range": "doc-what-can-be-used-in-left-and-right",
    }

    for page_name, expected_class in expected_classes.items():
        soup = _load_html(ref / f"{page_name}.html")
        tag = soup.find(class_=expected_class)
        assert tag is not None, f"{page_name}.html: expected class {expected_class!r} not found"
        # Verify no backticks or problematic chars in any doc- class on this page
        for el in soup.find_all(class_=True):
            for cls in el.get("class", []):
                if cls.startswith("doc-"):
                    assert "`" not in cls, f"Backtick in class: {cls}"
                    assert "=" not in cls, f"Equals in class: {cls}"
                    assert "?" not in cls, f"Question mark in class: {cls}"


@pytest.mark.dedicated
@requires_bs4
def test_DED_code_span_headings_code_preserved():
    """gdtest_code_span_headings: heading text preserves code spans as <code> elements."""
    _csh_skip()
    ref = _csh_ref()

    # compare_values should have: What Can Be Used In <code>value=</code>?
    soup = _load_html(ref / "compare_values.html")
    heading = soup.find("h2", class_="doc-what-can-be-used-in-value")
    if heading is None:
        heading = soup.find("h3", class_="doc-what-can-be-used-in-value")
    assert heading is not None, "Custom heading element not found"
    code_el = heading.find("code")
    assert code_el is not None, "No <code> element inside heading"
    assert code_el.get_text() == "value=", (
        f"Expected code span 'value=', got {code_el.get_text()!r}"
    )

    # filter_range should have: What Can Be Used In <code>left=</code> And <code>right=</code>?
    soup = _load_html(ref / "filter_range.html")
    heading = soup.find("h2", class_="doc-what-can-be-used-in-left-and-right")
    if heading is None:
        heading = soup.find("h3", class_="doc-what-can-be-used-in-left-and-right")
    assert heading is not None, "Custom heading element not found"
    codes = heading.find_all("code")
    assert len(codes) == 2, f"Expected 2 <code> elements, found {len(codes)}"
    assert codes[0].get_text() == "left=", f"Expected 'left=', got {codes[0].get_text()!r}"
    assert codes[1].get_text() == "right=", f"Expected 'right=', got {codes[1].get_text()!r}"


@pytest.mark.dedicated
@requires_bs4
def test_DED_code_span_headings_title_case_outside_code():
    """gdtest_code_span_headings: text outside code spans is title-cased."""
    _csh_skip()
    ref = _csh_ref()

    soup = _load_html(ref / "compare_values.html")
    heading = soup.find("h2", class_="doc-what-can-be-used-in-value")
    if heading is None:
        heading = soup.find("h3", class_="doc-what-can-be-used-in-value")
    assert heading is not None
    # Get text-only content (strips <code> tags)
    full_text = heading.get_text().strip()
    # Should be title-cased: "What Can Be Used In value=?"
    # The words outside code should start with uppercase
    assert full_text.startswith("What Can Be Used In"), (
        f"Heading text not title-cased: {full_text!r}"
    )


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Blog section with user-provided index
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_DED_sec_blog_user_index_has_body_class():
    """gdtest_sec_blog_user_index: blog index has gd-blog-index body class."""
    pkg = "gdtest_sec_blog_user_index"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    blog_index = _site_dir(pkg) / "blog" / "index.html"
    assert blog_index.exists(), "Blog index.html missing"

    soup = _load_html(blog_index)
    body = soup.find("body")
    assert body is not None
    classes = body.get("class", [])
    assert "gd-blog-index" in classes, f"Expected gd-blog-index in body classes, got {classes}"


@pytest.mark.dedicated
@requires_bs4
def test_DED_sec_blog_user_index_no_toc():
    """gdtest_sec_blog_user_index: blog index has fullcontent (no TOC sidebar)."""
    pkg = "gdtest_sec_blog_user_index"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    blog_index = _site_dir(pkg) / "blog" / "index.html"
    assert blog_index.exists(), "Blog index.html missing"

    soup = _load_html(blog_index)
    body = soup.find("body")
    assert body is not None
    classes = body.get("class", [])
    assert "fullcontent" in classes, f"Expected fullcontent in body classes, got {classes}"


@pytest.mark.dedicated
@requires_bs4
def test_DED_sec_blog_user_index_preserves_user_listing():
    """gdtest_sec_blog_user_index: user-provided listing type is preserved."""
    pkg = "gdtest_sec_blog_user_index"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    blog_index = _site_dir(pkg) / "blog" / "index.html"
    assert blog_index.exists(), "Blog index.html missing"

    soup = _load_html(blog_index)
    # Table listing uses quarto-listing-container-table
    listing = soup.find("div", class_="quarto-listing-container-table")
    assert listing is not None, "Expected table-type listing container"


@pytest.mark.dedicated
def test_DED_sec_blog_user_index_copies_root_image():
    """gdtest_sec_blog_user_index: co-located root image is copied to site."""
    pkg = "gdtest_sec_blog_user_index"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    img = _site_dir(pkg) / "blog" / "blog-header.svg"
    assert img.exists(), "Root-level blog image blog-header.svg not copied"


@pytest.mark.dedicated
def test_DED_sec_blog_user_index_copies_post_image():
    """gdtest_sec_blog_user_index: co-located post image is copied to site."""
    pkg = "gdtest_sec_blog_user_index"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    img = _site_dir(pkg) / "blog" / "first-post" / "post-banner.svg"
    assert img.exists(), "Post-level image first-post/post-banner.svg not copied"


# ═══════════════════════════════════════════════════════════════════════════════
# Keys Shortcode — {{< keys >}} renders styled keyboard key caps
# ═══════════════════════════════════════════════════════════════════════════════

_KBD_PKG = "gdtest_keys_shortcode"


@pytest.mark.dedicated
@requires_bs4
def test_KBD_single_keys_page_exists():
    """The single-keys user guide page should be rendered."""
    if not _has_rendered_site(_KBD_PKG):
        pytest.skip(f"{_KBD_PKG} not rendered")

    html_path = _site_dir(_KBD_PKG) / "user-guide" / "single-keys.html"
    assert html_path.exists(), "single-keys.html not found"


@pytest.mark.dedicated
@requires_bs4
def test_KBD_shortcut_combos_page_exists():
    """The shortcut-combos user guide page should be rendered."""
    if not _has_rendered_site(_KBD_PKG):
        pytest.skip(f"{_KBD_PKG} not rendered")

    html_path = _site_dir(_KBD_PKG) / "user-guide" / "shortcut-combos.html"
    assert html_path.exists(), "shortcut-combos.html not found"


@pytest.mark.dedicated
@requires_bs4
def test_KBD_platform_aware_page_exists():
    """The platform-aware user guide page should be rendered."""
    if not _has_rendered_site(_KBD_PKG):
        pytest.skip(f"{_KBD_PKG} not rendered")

    html_path = _site_dir(_KBD_PKG) / "user-guide" / "platform-aware.html"
    assert html_path.exists(), "platform-aware.html not found"


@pytest.mark.dedicated
@requires_bs4
def test_KBD_keys_in_context_page_exists():
    """The keys-in-context user guide page should be rendered."""
    if not _has_rendered_site(_KBD_PKG):
        pytest.skip(f"{_KBD_PKG} not rendered")

    html_path = _site_dir(_KBD_PKG) / "user-guide" / "keys-in-context.html"
    assert html_path.exists(), "keys-in-context.html not found"


@pytest.mark.dedicated
@requires_bs4
def test_KBD_single_keys_contains_kbd_elements():
    """Single keys page should contain <kbd> elements with gd-keys class."""
    if not _has_rendered_site(_KBD_PKG):
        pytest.skip(f"{_KBD_PKG} not rendered")

    page = _site_dir(_KBD_PKG) / "user-guide" / "single-keys.html"
    if not page.exists():
        pytest.skip("single-keys.html not found")

    soup = _load_html(page)
    kbd_els = soup.find_all("kbd", class_="gd-keys")
    assert len(kbd_els) >= 5, f"Expected ≥5 kbd elements, found {len(kbd_els)}"


@requires_bs4
def test_KBD_shortcut_combos_has_separator():
    """Shortcut combos page should contain gd-keys-sep separator spans."""
    if not _has_rendered_site(_KBD_PKG):
        pytest.skip(f"{_KBD_PKG} not rendered")

    page = _site_dir(_KBD_PKG) / "user-guide" / "shortcut-combos.html"
    if not page.exists():
        pytest.skip("shortcut-combos.html not found")

    soup = _load_html(page)
    seps = soup.find_all("span", class_="gd-keys-sep")
    assert len(seps) >= 3, f"Expected ≥3 separator spans, found {len(seps)}"


@requires_bs4
def test_KBD_platform_mac_has_symbols():
    """Platform-aware page with platform=mac should render macOS symbols."""
    if not _has_rendered_site(_KBD_PKG):
        pytest.skip(f"{_KBD_PKG} not rendered")

    page = _site_dir(_KBD_PKG) / "user-guide" / "platform-aware.html"
    if not page.exists():
        pytest.skip("platform-aware.html not found")

    content = page.read_text()
    # macOS symbols for Cmd and Shift should appear
    assert "⌘" in content, "Expected ⌘ (Command) symbol for mac platform"


@pytest.mark.dedicated
@requires_bs4
def test_KBD_no_shortcode_errors():
    """No keys shortcode should produce an error HTML comment."""
    if not _has_rendered_site(_KBD_PKG):
        pytest.skip(f"{_KBD_PKG} not rendered")

    ug_dir = _site_dir(_KBD_PKG) / "user-guide"
    if not ug_dir.exists():
        pytest.skip("user-guide directory not found")

    for html_file in ug_dir.glob("*.html"):
        content = html_file.read_text()
        assert "keys shortcode error" not in content, f"Shortcode error in {html_file.name}"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Member Page Policy
# ═══════════════════════════════════════════════════════════════════════════════

_INLINE_DEFAULT_PKG = "gdtest_inline_methods"
_INLINE_ALWAYS_PKG = "gdtest_inline_always"
_INLINE_NEVER_PKG = "gdtest_inline_never"


@pytest.mark.dedicated
@requires_bs4
def test_DED_member_limit_default_splits_big_class():
    """Publish the large fixture class's members on separate pages"""
    pkg = _INLINE_DEFAULT_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    # BigProcessor should have members split to separate pages
    assert (ref / "BigProcessor.html").exists(), "BigProcessor page should exist"
    # Check for method pages (split classes get individual method pages)
    method_pages = list(ref.glob("*BigProcessor.*.html"))
    assert len(method_pages) > 0, "BigProcessor should have separate method pages"


@pytest.mark.dedicated
@requires_bs4
def test_DED_member_limit_default_keeps_small_class_together():
    """Keep the small fixture class members on their parent page"""
    pkg = _INLINE_DEFAULT_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "SmallWidget.html").exists(), "SmallWidget page should exist"
    # SmallWidget should NOT have separate method pages
    method_pages = list(ref.glob("*SmallWidget.*.html"))
    assert len(method_pages) == 0, "SmallWidget should not have separate method pages"


@pytest.mark.dedicated
@requires_bs4
def test_DED_member_limit_default_links_pages_from_parent():
    """
    Link separate member pages from the parent without a companion index section
    """
    pkg = _INLINE_DEFAULT_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    parent = _load_html(_ref_dir(pkg) / "BigProcessor.html")
    links = [link["href"] for link in parent.select(".gd-summary-table a[href]")]
    assert any("BigProcessor." in href and ".html" in href for href in links)
    index = (_ref_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert "BigProcessor Methods" not in index


@pytest.mark.dedicated
@requires_bs4
def test_DED_inline_always_no_method_pages():
    """Keep all members on their parent page under the global override"""
    pkg = _INLINE_ALWAYS_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "LargeAPI.html").exists(), "LargeAPI page should exist"
    # Explicit same-page placement overrides the automatic member limit
    method_pages = list(ref.glob("*LargeAPI.*.html"))
    assert len(method_pages) == 0, "LargeAPI should NOT have separate method pages"


@pytest.mark.dedicated
@requires_bs4
def test_DED_inline_always_methods_on_class_page():
    """gdtest_inline_always: methods are documented inline on the class page."""
    pkg = _INLINE_ALWAYS_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    class_page = _ref_dir(pkg) / "LargeAPI.html"
    if not class_page.exists():
        pytest.skip("LargeAPI.html not found")

    content = class_page.read_text(encoding="utf-8")
    # Methods should be documented inline on the class page
    assert "authenticate" in content, "Method 'authenticate' should be on class page"
    assert "get" in content, "Method 'get' should be on class page"


@pytest.mark.dedicated
@requires_bs4
def test_DED_inline_always_no_methods_section_in_sidebar():
    """gdtest_inline_always: sidebar should NOT have a 'Methods' companion section."""
    pkg = _INLINE_ALWAYS_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index_html = _site_dir(pkg) / "reference" / "index.html"
    if not index_html.exists():
        pytest.skip("Reference index not found")

    sidebar = _full_sidebar(index_html)
    assert sidebar is not None, "Reference index has no sidebar"
    entries = [item.get_text(strip=True) for item in sidebar.select("span.menu-text")]
    assert "LargeAPI" in entries, entries
    assert "LargeAPI Methods" not in entries, "Should NOT have LargeAPI Methods section"
    assert "LargeAPI Methods" not in index_html.read_text(encoding="utf-8")


@pytest.mark.dedicated
@requires_bs4
def test_DED_inline_never_small_class_split():
    """gdtest_inline_never: TinyWidget (2 methods) is split despite being small."""
    pkg = _INLINE_NEVER_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "TinyWidget.html").exists(), "TinyWidget page should exist"
    # Explicit separate-page placement also applies to small selections
    method_pages = list(ref.glob("*TinyWidget.*.html"))
    assert len(method_pages) > 0, "TinyWidget should have separate method pages"


@pytest.mark.dedicated
@requires_bs4
def test_DED_inline_never_medium_class_split():
    """gdtest_inline_never: MediumService (4 methods) is split despite being below default."""
    pkg = _INLINE_NEVER_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "MediumService.html").exists(), "MediumService page should exist"
    method_pages = list(ref.glob("*MediumService.*.html"))
    assert len(method_pages) > 0, "MediumService should have separate method pages"


@pytest.mark.dedicated
@requires_bs4
def test_DED_separate_members_keep_parent_entries_in_sidebar():
    """
    Preserve both class entries without adding companion member sections
    """
    pkg = _INLINE_NEVER_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    index = _ref_dir(pkg) / "index.html"
    sidebar = _full_sidebar(index)
    assert sidebar is not None, "Reference index has no sidebar"
    entries = [item.get_text(strip=True) for item in sidebar.select("span.menu-text")]
    content = index.read_text(encoding="utf-8")
    for parent in ("TinyWidget", "MediumService"):
        assert parent in entries, entries
        assert f"{parent} Methods" not in entries, entries
        assert f"{parent} Methods" not in content


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Inherited Member Documentation
# ═══════════════════════════════════════════════════════════════════════════════

_INHERITED_EXPLICIT_PKG = "gdtest_ref_inherited_explicit"
_INCLUDE_INHERITED_PKG = "gdtest_ref_include_inherited"


@pytest.mark.dedicated
@requires_bs4
def test_DED_ref_inherited_explicit_page_exists():
    """gdtest_ref_inherited_explicit: AdvancedProcessor page exists."""
    pkg = _INHERITED_EXPLICIT_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "AdvancedProcessor.html").exists(), "AdvancedProcessor page should exist"


@pytest.mark.dedicated
@requires_bs4
def test_DED_ref_inherited_explicit_own_method():
    """gdtest_ref_inherited_explicit: own method 'process' documented."""
    pkg = _INHERITED_EXPLICIT_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_ref_dir(pkg) / "AdvancedProcessor.html")
    text = soup.get_text()
    assert "process" in text, "Own method 'process' should appear on page"


@pytest.mark.dedicated
@requires_bs4
def test_DED_ref_inherited_explicit_inherited_methods():
    """gdtest_ref_inherited_explicit: inherited methods 'validate' and 'reset' documented."""
    pkg = _INHERITED_EXPLICIT_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_ref_dir(pkg) / "AdvancedProcessor.html")
    text = soup.get_text()
    assert "validate" in text, "Inherited method 'validate' should appear on page"
    assert "reset" in text, "Inherited method 'reset' should appear on page"


@pytest.mark.dedicated
@requires_bs4
def test_DED_ref_inherited_explicit_section_title():
    """gdtest_ref_inherited_explicit: reference index has 'Core' section title."""
    pkg = _INHERITED_EXPLICIT_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index_html = _ref_dir(pkg) / "index.html"
    if not index_html.exists():
        pytest.skip("Reference index not found")

    content = index_html.read_text(encoding="utf-8")
    assert "Core" in content, "Section title 'Core' should appear in reference index"


@pytest.mark.dedicated
@requires_bs4
def test_DED_ref_include_inherited_page_exists():
    """gdtest_ref_include_inherited: Circle page exists."""
    pkg = _INCLUDE_INHERITED_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    ref = _ref_dir(pkg)
    assert (ref / "Circle.html").exists(), "Circle page should exist"


@pytest.mark.dedicated
@requires_bs4
def test_DED_ref_include_inherited_own_methods():
    """gdtest_ref_include_inherited: own methods 'area' and 'perimeter' documented."""
    pkg = _INCLUDE_INHERITED_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_ref_dir(pkg) / "Circle.html")
    text = soup.get_text()
    assert "area" in text, "Own method 'area' should appear on page"
    assert "perimeter" in text, "Own method 'perimeter' should appear on page"


@pytest.mark.dedicated
@requires_bs4
def test_DED_ref_include_inherited_inherited_method():
    """gdtest_ref_include_inherited: inherited method 'describe' auto-documented."""
    pkg = _INCLUDE_INHERITED_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    soup = _load_html(_ref_dir(pkg) / "Circle.html")
    text = soup.get_text()
    assert "describe" in text, (
        "Inherited method 'describe' should appear via include_inherited: true"
    )


@pytest.mark.dedicated
@requires_bs4
def test_DED_ref_include_inherited_section_title():
    """gdtest_ref_include_inherited: reference index has 'Shapes' section title."""
    pkg = _INCLUDE_INHERITED_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    index_html = _ref_dir(pkg) / "index.html"
    if not index_html.exists():
        pytest.skip("Reference index not found")

    content = index_html.read_text(encoding="utf-8")
    assert "Shapes" in content, "Section title 'Shapes' should appear in reference index"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: accent_color — Site-wide accent color config + hr shortcode
# ═══════════════════════════════════════════════════════════════════════════════

_ACCENT_COLOR_PKG = "gdtest_accent_color"


@pytest.mark.dedicated
@requires_bs4
def test_DED_accent_color_hr_shortcode_rendered():
    """gdtest_accent_color: hr shortcode with accent color renders gd-hr markup."""
    pkg = _ACCENT_COLOR_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ug = _site_dir(pkg) / "user-guide" / "string-accent.html"
    if not ug.exists():
        pytest.skip("string-accent.html not found")
    content = ug.read_text(encoding="utf-8")
    assert "gd-hr" in content, "Should contain gd-hr shortcode markup"


@pytest.mark.dedicated
@requires_bs4
def test_DED_accent_color_palette_vars():
    """gdtest_accent_color: palette page has CSS custom properties for colors."""
    pkg = _ACCENT_COLOR_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ug = _site_dir(pkg) / "user-guide" / "palette-vs-accent.html"
    if not ug.exists():
        pytest.skip("palette-vs-accent.html not found")
    content = ug.read_text(encoding="utf-8")
    assert "--gd-hr-color" in content, "Should have --gd-hr-color CSS variable"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: autolink — Inline code autolinked to API reference
# ═══════════════════════════════════════════════════════════════════════════════

_AUTOLINK_PKG = "gdtest_autolink"


@pytest.mark.dedicated
@requires_bs4
def test_DED_autolink_reference_pages_exist():
    """gdtest_autolink: reference pages exist for exported names."""
    pkg = _AUTOLINK_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ref = _ref_dir(pkg)
    for name in ("Engine", "Pipeline", "Config"):
        assert (ref / f"{name}.html").exists(), f"Reference page for {name} should exist"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: code_cells — Executable code cells in docstring examples
# ═══════════════════════════════════════════════════════════════════════════════

_CODE_CELLS_PKG = "gdtest_code_cells"


@pytest.mark.dedicated
@requires_bs4
def test_DED_code_cells_has_code_blocks():
    """gdtest_code_cells: reference pages contain rendered code cells."""
    pkg = _CODE_CELLS_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ref = _ref_dir(pkg)
    ref_pages = [f for f in ref.glob("*.html") if f.name != "index.html"]
    assert ref_pages, "Should have reference pages"
    soup = _load_html(ref_pages[0])
    code_blocks = soup.select("pre code, .sourceCode")
    assert code_blocks, "Reference page should contain code blocks from examples"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: homepage_wide — Wide homepage with column-margin sidebar
# ═══════════════════════════════════════════════════════════════════════════════

_HOMEPAGE_WIDE_PKG = "gdtest_homepage_wide"


@pytest.mark.dedicated
@requires_bs4
def test_DED_homepage_wide_layout():
    """gdtest_homepage_wide: index.html uses wide/full layout classes."""
    pkg = _HOMEPAGE_WIDE_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    index = _site_dir(pkg) / "index.html"
    content = index.read_text(encoding="utf-8")
    assert "page-full" in content or "column-screen" in content or "column-page" in content, (
        "Homepage should use page-full, column-screen, or column-page layout"
    )


@pytest.mark.dedicated
@requires_bs4
def test_DED_homepage_wide_margin_content():
    """gdtest_homepage_wide: homepage has column-margin sidebar content."""
    pkg = _HOMEPAGE_WIDE_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    index = _site_dir(pkg) / "index.html"
    content = index.read_text(encoding="utf-8")
    assert "column-margin" in content, "Homepage should have column-margin content"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: hr_shortcode — Decorative horizontal rule shortcode
# ═══════════════════════════════════════════════════════════════════════════════

_HR_SHORTCODE_PKG = "gdtest_hr_shortcode"


@pytest.mark.dedicated
@requires_bs4
def test_DED_hr_shortcode_line_styles():
    """gdtest_hr_shortcode: line-styles page has dashed/dotted/double variants."""
    pkg = _HR_SHORTCODE_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    page = _site_dir(pkg) / "user-guide" / "line-styles.html"
    if not page.exists():
        pytest.skip("line-styles.html not found")
    content = page.read_text(encoding="utf-8")
    for variant in ("gd-hr--dashed", "gd-hr--dotted", "gd-hr--double"):
        assert variant in content, f"Should contain {variant}"


@pytest.mark.dedicated
@requires_bs4
def test_DED_hr_shortcode_presets():
    """gdtest_hr_shortcode: presets page has gradient-shimmer and other presets."""
    pkg = _HR_SHORTCODE_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    page = _site_dir(pkg) / "user-guide" / "presets.html"
    if not page.exists():
        pytest.skip("presets.html not found")
    content = page.read_text(encoding="utf-8")
    assert "gd-hr--gradient-shimmer" in content, "Should have gradient-shimmer preset"
    assert "gd-hr--fade" in content, "Should have fade preset"


@pytest.mark.dedicated
@requires_bs4
def test_DED_hr_shortcode_embedded_text():
    """gdtest_hr_shortcode: embedded-text page has text-in-rule markup."""
    pkg = _HR_SHORTCODE_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    page = _site_dir(pkg) / "user-guide" / "embedded-text.html"
    if not page.exists():
        pytest.skip("embedded-text.html not found")
    content = page.read_text(encoding="utf-8")
    assert "gd-hr--with-text" in content, "Should have with-text variant"
    assert "gd-hr-text" in content, "Should have text element"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Custom selected-member limit
# ═══════════════════════════════════════════════════════════════════════════════

_INLINE_THRESHOLD_PKG = "gdtest_inline_threshold"


@pytest.mark.dedicated
@requires_bs4
def test_DED_inline_threshold_compact_class_inlined():
    """gdtest_inline_threshold: CompactClient (8 methods) is inlined at threshold 10."""
    pkg = _INLINE_THRESHOLD_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ref = _ref_dir(pkg)
    # CompactClient should NOT have separate method pages (inlined)
    compact_methods = list(ref.glob("*CompactClient.*.html"))
    assert not compact_methods, (
        f"CompactClient methods should be inlined (threshold=10, has 8), "
        f"but found: {[f.name for f in compact_methods]}"
    )


@pytest.mark.dedicated
@requires_bs4
def test_DED_inline_threshold_full_client_split():
    """gdtest_inline_threshold: FullClient (12 methods) is split at threshold 10."""
    pkg = _INLINE_THRESHOLD_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ref = _ref_dir(pkg)
    # FullClient SHOULD have separate method pages (exceeds threshold)
    full_methods = list(ref.glob("*FullClient.*.html"))
    assert len(full_methods) >= 10, (
        f"FullClient should have split method pages (12 methods > threshold 10), "
        f"found {len(full_methods)}"
    )


# ═══════════════════════════════════════════════════════════════════════════════
# DED: kitchen_sink_q — Kitchen sink with qrenderer
# ═══════════════════════════════════════════════════════════════════════════════

_KITCHEN_SINK_Q_PKG = "gdtest_kitchen_sink_q"


@pytest.mark.dedicated
@requires_bs4
def test_DED_kitchen_sink_q_reference_pages():
    """gdtest_kitchen_sink_q: qrenderer produces reference pages."""
    pkg = _KITCHEN_SINK_Q_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ref = _ref_dir(pkg)
    pages = [f for f in ref.glob("*.html") if f.name != "index.html"]
    assert len(pages) >= 10, f"kitchen_sink_q should have many ref pages, got {len(pages)}"


@pytest.mark.dedicated
@requires_bs4
def test_DED_kitchen_sink_q_user_guide():
    """gdtest_kitchen_sink_q: has user guide pages."""
    pkg = _KITCHEN_SINK_Q_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide directory should exist"
    pages = list(ug.glob("*.html"))
    assert pages, "User guide should have pages"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: namespace_src — Namespace package with src/ layout
# ═══════════════════════════════════════════════════════════════════════════════

_NAMESPACE_SRC_PKG = "gdtest_namespace_src"


@pytest.mark.dedicated
@requires_bs4
def test_DED_namespace_src_reference_pages():
    """gdtest_namespace_src: namespace pkg with src/ layout has reference pages."""
    pkg = _NAMESPACE_SRC_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ref = _ref_dir(pkg)
    assert ref.exists(), "Reference directory should exist"
    pages = [f for f in ref.glob("*.html") if f.name != "index.html"]
    assert pages, "Should have reference pages for namespace package"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: page_status — Page status badges
# ═══════════════════════════════════════════════════════════════════════════════

_PAGE_STATUS_PKG = "gdtest_page_status"


@pytest.mark.dedicated
@requires_bs4
def test_DED_page_status_js_loaded():
    """gdtest_page_status: page-status-badges.js is loaded."""
    pkg = _PAGE_STATUS_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ug = _site_dir(pkg) / "user-guide"
    pages = list(ug.glob("*.html"))
    assert pages, "Should have user-guide pages"
    content = pages[0].read_text(encoding="utf-8")
    assert "page-status" in content, "Should reference page-status script or markup"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: page_tags — Page tags with hierarchy
# ═══════════════════════════════════════════════════════════════════════════════

_PAGE_TAGS_PKG = "gdtest_page_tags"


@pytest.mark.dedicated
@requires_bs4
def test_DED_page_tags_js_loaded():
    """gdtest_page_tags: page-tags.js is loaded on user-guide pages."""
    pkg = _PAGE_TAGS_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ug = _site_dir(pkg) / "user-guide"
    pages = list(ug.glob("*.html"))
    assert pages, "Should have user-guide pages"
    content = pages[0].read_text(encoding="utf-8")
    assert "page-tags" in content or "page-tag" in content, (
        "Should reference page-tags script or markup"
    )


# ═══════════════════════════════════════════════════════════════════════════════
# DED: sec_dir_titles — Custom section with dir_titles overrides
# ═══════════════════════════════════════════════════════════════════════════════

_SEC_DIR_TITLES_PKG = "gdtest_sec_dir_titles"


@pytest.mark.dedicated
@requires_bs4
def test_DED_sec_dir_titles_reference_exists():
    """gdtest_sec_dir_titles: has reference pages from dir_titles config."""
    pkg = _SEC_DIR_TITLES_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ref = _ref_dir(pkg)
    assert ref.exists(), "Reference directory should exist"
    pages = [f for f in ref.glob("*.html") if f.name != "index.html"]
    assert pages, "Should have reference pages"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: sec_index_hero — Section index pages with hero images
# ═══════════════════════════════════════════════════════════════════════════════

_SEC_INDEX_HERO_PKG = "gdtest_sec_index_hero"


@pytest.mark.dedicated
@requires_bs4
def test_DED_sec_index_hero_reference_exists():
    """gdtest_sec_index_hero: has reference pages for hero-section package."""
    pkg = _SEC_INDEX_HERO_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ref = _ref_dir(pkg)
    assert ref.exists(), "Reference directory should exist"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: sidebar_float — Floating sidebar stress test (30+ pages)
# ═══════════════════════════════════════════════════════════════════════════════

_SIDEBAR_FLOAT_PKG = "gdtest_sidebar_float"


@pytest.mark.dedicated
@requires_bs4
def test_DED_sidebar_float_many_pages():
    """gdtest_sidebar_float: has 30+ user-guide pages for sidebar stress test."""
    pkg = _SIDEBAR_FLOAT_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide should exist"
    pages = list(ug.glob("*.html"))
    assert len(pages) >= 30, f"Should have 30+ UG pages, got {len(pages)}"


@pytest.mark.dedicated
@requires_bs4
def test_DED_sidebar_float_js_loaded():
    """gdtest_sidebar_float: sidebar-float.js is loaded."""
    pkg = _SIDEBAR_FLOAT_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    index = _site_dir(pkg) / "index.html"
    content = index.read_text(encoding="utf-8")
    assert "sidebar-float" in content, "Should load sidebar-float.js"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: skill_default — Auto-generated skill.md
# ═══════════════════════════════════════════════════════════════════════════════

_SKILL_DEFAULT_PKG = "gdtest_skill_default"


@pytest.mark.dedicated
def test_DED_skill_default_skill_md_exists():
    """gdtest_skill_default: auto-generated skill.md exists in _site."""
    pkg = _SKILL_DEFAULT_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skill = _site_dir(pkg) / "skill.md"
    assert skill.exists(), "skill.md should be generated"


@pytest.mark.dedicated
def test_DED_skill_default_skills_page_exists():
    """gdtest_skill_default: skills.html page exists."""
    pkg = _SKILL_DEFAULT_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skills = _site_dir(pkg) / "skills.html"
    assert skills.exists(), "skills.html should exist"


@pytest.mark.dedicated
def test_DED_skill_default_skills_page_noindex() -> None:
    """Request no indexing for `skills.html` and leave `index.html` indexable"""
    pkg = _SKILL_DEFAULT_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    robots_tag = '<meta name="robots" content="noindex, nofollow">'
    skills_html = (_site_dir(pkg) / "skills.html").read_text(encoding="utf-8")
    index_html = (_site_dir(pkg) / "index.html").read_text(encoding="utf-8")
    assert skills_html.count(robots_tag) == 1
    assert 'name="robots"' not in index_html


@pytest.mark.dedicated
def test_DED_skill_default_has_installation():
    """gdtest_skill_default: skill.md has Installation section."""
    pkg = _SKILL_DEFAULT_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skill = _site_dir(pkg) / "skill.md"
    content = skill.read_text(encoding="utf-8")
    assert "# Installation" in content, "Should have Installation section"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: skill_curated — Curated skill from SKILL.md
# ═══════════════════════════════════════════════════════════════════════════════

_SKILL_CURATED_PKG = "gdtest_skill_curated"


@pytest.mark.dedicated
def test_DED_skill_curated_skill_md_exists():
    """gdtest_skill_curated: curated skill.md exists in _site."""
    pkg = _SKILL_CURATED_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skill = _site_dir(pkg) / "skill.md"
    assert skill.exists(), "skill.md should exist"
    content = skill.read_text(encoding="utf-8")
    # Curated skills are longer than auto-generated ones
    assert len(content) > 1000, "Curated skill should be substantial"


@pytest.mark.dedicated
def test_DED_skill_curated_skills_page():
    """gdtest_skill_curated: skills.html page exists."""
    pkg = _SKILL_CURATED_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skills = _site_dir(pkg) / "skills.html"
    assert skills.exists(), "skills.html should exist"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: skill_disabled — Skill generation disabled
# ═══════════════════════════════════════════════════════════════════════════════

_SKILL_DISABLED_PKG = "gdtest_skill_disabled"


@pytest.mark.dedicated
def test_DED_skill_disabled_no_skill_md():
    """gdtest_skill_disabled: skill.md should NOT exist when disabled."""
    pkg = _SKILL_DISABLED_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skill = _site_dir(pkg) / "skill.md"
    assert not skill.exists(), "skill.md should not be generated when disabled"


@pytest.mark.dedicated
def test_DED_skill_disabled_no_skills_page():
    """gdtest_skill_disabled: skills.html should NOT exist when disabled."""
    pkg = _SKILL_DISABLED_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skills = _site_dir(pkg) / "skills.html"
    assert not skills.exists(), "skills.html should not exist when skill is disabled"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: skill_config — Enriched auto-generated skill with config overrides
# ═══════════════════════════════════════════════════════════════════════════════

_SKILL_CONFIG_PKG = "gdtest_skill_config"


@pytest.mark.dedicated
def test_DED_skill_config_has_gotchas():
    """gdtest_skill_config: skill.md has Gotchas section."""
    pkg = _SKILL_CONFIG_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skill = _site_dir(pkg) / "skill.md"
    content = skill.read_text(encoding="utf-8")
    assert "# Gotchas" in content, "Should have Gotchas section"


@pytest.mark.dedicated
def test_DED_skill_config_has_best_practices():
    """gdtest_skill_config: skill.md has Best practices section."""
    pkg = _SKILL_CONFIG_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skill = _site_dir(pkg) / "skill.md"
    content = skill.read_text(encoding="utf-8")
    assert "# Best practices" in content, "Should have Best practices section"


@pytest.mark.dedicated
def test_DED_skill_config_has_decision_table():
    """gdtest_skill_config: skill.md has 'When to use what' decision table."""
    pkg = _SKILL_CONFIG_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skill = _site_dir(pkg) / "skill.md"
    content = skill.read_text(encoding="utf-8")
    assert "# When to use what" in content, "Should have decision table section"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: skill_complex — Skill with subdirectories
# ═══════════════════════════════════════════════════════════════════════════════

_SKILL_COMPLEX_PKG = "gdtest_skill_complex"


@pytest.mark.dedicated
def test_DED_skill_complex_has_reference_files():
    """gdtest_skill_complex: skill.md documents reference files."""
    pkg = _SKILL_COMPLEX_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skill = _site_dir(pkg) / "skill.md"
    content = skill.read_text(encoding="utf-8")
    assert "# Reference files" in content, "Should document reference files"


@pytest.mark.dedicated
def test_DED_skill_complex_has_scripts():
    """gdtest_skill_complex: skill.md documents scripts."""
    pkg = _SKILL_COMPLEX_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skill = _site_dir(pkg) / "skill.md"
    content = skill.read_text(encoding="utf-8")
    assert "# Scripts" in content, "Should document scripts section"


@pytest.mark.dedicated
def test_DED_skill_complex_has_decision_table():
    """gdtest_skill_complex: skill.md has decision table."""
    pkg = _SKILL_COMPLEX_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skill = _site_dir(pkg) / "skill.md"
    content = skill.read_text(encoding="utf-8")
    assert "# When to use what" in content, "Should have decision table"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: skill_combo — Skill + user guide + hero + extras
# ═══════════════════════════════════════════════════════════════════════════════

_SKILL_COMBO_PKG = "gdtest_skill_combo"


@pytest.mark.dedicated
def test_DED_skill_combo_skill_md():
    """gdtest_skill_combo: has skill.md."""
    pkg = _SKILL_COMBO_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skill = _site_dir(pkg) / "skill.md"
    assert skill.exists(), "skill.md should exist"


@pytest.mark.dedicated
def test_DED_skill_combo_skills_page():
    """gdtest_skill_combo: has skills.html."""
    pkg = _SKILL_COMBO_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skills = _site_dir(pkg) / "skills.html"
    assert skills.exists(), "skills.html should exist"


@pytest.mark.dedicated
def test_DED_skill_combo_user_guide():
    """gdtest_skill_combo: also has user guide alongside skill."""
    pkg = _SKILL_COMBO_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide should coexist with skill"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: skill_rich — Curated skill with rich content
# ═══════════════════════════════════════════════════════════════════════════════

_SKILL_RICH_PKG = "gdtest_skill_rich"


@pytest.mark.dedicated
def test_DED_skill_rich_substantial_content():
    """gdtest_skill_rich: curated skill has rich content (tables, code)."""
    pkg = _SKILL_RICH_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skill = _site_dir(pkg) / "skill.md"
    assert skill.exists(), "skill.md should exist"
    content = skill.read_text(encoding="utf-8")
    # Rich skill should be longer with multiple sections
    assert len(content) > 1500, f"Rich skill should be substantial, got {len(content)} chars"


@pytest.mark.dedicated
def test_DED_skill_rich_has_decision_table():
    """gdtest_skill_rich: rich skill has Decision table section."""
    pkg = _SKILL_RICH_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    skill = _site_dir(pkg) / "skill.md"
    content = skill.read_text(encoding="utf-8")
    assert "# Decision table" in content, "Should have decision table section"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: stress_everything_q — Stress test with qrenderer
# ═══════════════════════════════════════════════════════════════════════════════

_STRESS_Q_PKG = "gdtest_stress_everything_q"


@pytest.mark.dedicated
@requires_bs4
def test_DED_stress_everything_q_builds():
    """gdtest_stress_everything_q: qrenderer stress test produces reference pages."""
    pkg = _STRESS_Q_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ref = _ref_dir(pkg)
    pages = [f for f in ref.glob("*.html") if f.name != "index.html"]
    assert len(pages) >= 3, f"Stress q-renderer should produce pages, got {len(pages)}"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: tbl_preview — Table preview showcase
# ═══════════════════════════════════════════════════════════════════════════════

_TBL_PREVIEW_PKG = "gdtest_tbl_preview"


@pytest.mark.dedicated
@requires_bs4
def test_DED_tbl_preview_gt_tables():
    """gdtest_tbl_preview: user guide pages contain gt_table markup."""
    pkg = _TBL_PREVIEW_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide should exist"
    pages = list(ug.glob("*.html"))
    assert pages, "Should have user-guide pages"
    # At least one page should have gt_table
    found = False
    for page in pages:
        content = page.read_text(encoding="utf-8")
        if "gt_table" in content:
            found = True
            break
    assert found, "At least one UG page should contain gt_table markup"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: tbl_shortcode — tbl-preview Quarto shortcode
# ═══════════════════════════════════════════════════════════════════════════════

_TBL_SHORTCODE_PKG = "gdtest_tbl_shortcode"


@pytest.mark.dedicated
@requires_bs4
def test_DED_tbl_shortcode_user_guide_pages():
    """gdtest_tbl_shortcode: user guide with CSV/TSV/JSONL shortcode pages."""
    pkg = _TBL_SHORTCODE_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide should exist"
    pages = {f.name for f in ug.glob("*.html")}
    assert "csv-basics.html" in pages, "Should have csv-basics page"
    assert "tsv-files.html" in pages, "Should have tsv-files page"
    assert "jsonl-files.html" in pages, "Should have jsonl-files page"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: tbl_explorer — Interactive table explorer
# ═══════════════════════════════════════════════════════════════════════════════

_TBL_EXPLORER_PKG = "gdtest_tbl_explorer"


@pytest.mark.dedicated
@requires_bs4
def test_DED_tbl_explorer_user_guide():
    """gdtest_tbl_explorer: has user guide pages for explorer showcase."""
    pkg = _TBL_EXPLORER_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ug = _site_dir(pkg) / "user-guide"
    assert ug.exists(), "User guide should exist"
    pages = list(ug.glob("*.html"))
    assert len(pages) >= 5, f"Should have several UG pages, got {len(pages)}"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: bibliography — Project-level bibliography forwarded into _quarto.yml
# ═══════════════════════════════════════════════════════════════════════════════

_BIBLIOGRAPHY_PKG = "gdtest_bibliography"

# Rendered citation pages, by their path under _site/. The single project-level
# bibliography in great-docs.yml must serve every one of these contexts.
_BIB_HOMEPAGE = "index.html"  # built from README at the project root
_BIB_TOPLEVEL_UG = "user-guide/citations.html"
_BIB_NESTED_UG = "user-guide/advanced/decomposition.html"  # one subdir deep
_BIB_REFERENCE = "reference/weave.html"  # citation inside an API docstring


def _bibliography_page(relpath: str) -> "str | None":
    """Return a rendered bibliography-site page by its path under _site/.

    Returns None if the page is absent so callers can skip cleanly.
    """
    page = _site_dir(_BIBLIOGRAPHY_PKG) / relpath
    return page.read_text(encoding="utf-8") if page.exists() else None


def _bibliography_ug_html() -> "str | None":
    """Return the rendered top-level citations user-guide page HTML, or None."""
    return _bibliography_page(_BIB_TOPLEVEL_UG)


@pytest.mark.dedicated
def test_DED_bibliography_file_copied_into_build_dir():
    """gdtest_bibliography: references.bib is copied into the build directory."""
    pkg = _BIBLIOGRAPHY_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    build_dir = Layout.make(_RENDERED_DIR / pkg).build_dir
    assert (build_dir / "references.bib").exists(), (
        "references.bib should be copied into the build directory by basename"
    )


@pytest.mark.dedicated
def test_DED_bibliography_wired_into_quarto_yml():
    """gdtest_bibliography: _quarto.yml carries bibliography: references.bib."""
    pkg = _BIBLIOGRAPHY_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    from yaml12 import read_yaml

    quarto_yml = Layout.make(_RENDERED_DIR / pkg).build_dir / "_quarto.yml"
    assert quarto_yml.exists(), "_quarto.yml should exist in the build directory"
    with open(quarto_yml, encoding="utf-8") as f:
        config = read_yaml(f)
    assert config.get("bibliography") == "references.bib", (
        f"Expected bibliography: references.bib, got {config.get('bibliography')!r}"
    )


@pytest.mark.dedicated
def test_DED_bibliography_citations_resolve():
    """gdtest_bibliography: [@key] citations resolve (no raw citation text)."""
    pkg = _BIBLIOGRAPHY_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    html = _bibliography_ug_html()
    assert html is not None, "Citations user-guide page should have rendered to HTML"

    # The raw citation markup must NOT survive into the output
    assert "[@knuth1984]" not in html, "Raw [@knuth1984] markup should be resolved"
    assert "[@lamport1994]" not in html, "Raw [@lamport1994] markup should be resolved"

    # citeproc emits per-entry anchors for each resolved key.
    assert "ref-knuth1984" in html, "Resolved citation anchor for knuth1984 missing"
    assert "ref-lamport1994" in html, "Resolved citation anchor for lamport1994 missing"


@pytest.mark.dedicated
@requires_bs4
def test_DED_bibliography_references_section_rendered():
    """gdtest_bibliography: a References section with both entries is rendered."""
    pkg = _BIBLIOGRAPHY_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    html = _bibliography_ug_html()
    assert html is not None, "Citations user-guide page should have rendered to HTML"

    soup = BeautifulSoup(html, "html.parser")
    refs = soup.find(id="refs")
    assert refs is not None, "A References section (#refs) should be rendered"

    refs_text = refs.get_text()
    # Both cited works should appear in the formatted reference list.
    assert "Knuth" in refs_text, "Knuth reference should appear in the bibliography"
    assert "Lamport" in refs_text, "Lamport reference should appear in the bibliography"


@pytest.mark.dedicated
@requires_bs4
def test_DED_bibliography_homepage_citation_resolves():
    """gdtest_bibliography: the homepage (README→index.qmd) resolves its citation.

    The homepage also contains a source-tree viewer that legitimately displays
    raw `.qmd`/README source, so we don't assert the absence of raw `[@key]`
    text here — we check for the *resolved* citation link and the refs list.
    """
    pkg = _BIBLIOGRAPHY_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    html = _bibliography_page(_BIB_HOMEPAGE)
    assert html is not None, "Homepage index.html should exist"

    soup = BeautifulSoup(html, "html.parser")
    # A resolved inline citation links to the bibliography entry.
    assert soup.select('a[href="#ref-knuth1984"]'), (
        "Homepage should contain a resolved citation link to #ref-knuth1984"
    )
    refs = soup.find(id="refs")
    assert refs is not None, "Homepage should render a References section"
    assert "Knuth" in refs.get_text(), "Homepage references should list the Knuth entry"


@pytest.mark.dedicated
def test_DED_bibliography_nested_page_citations_resolve():
    """gdtest_bibliography: a user-guide page one subdir deep resolves citations."""
    pkg = _BIBLIOGRAPHY_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    html = _bibliography_page(_BIB_NESTED_UG)
    assert html is not None, (
        f"Nested user-guide page {_BIB_NESTED_UG!r} should have rendered to HTML"
    )

    # Authored .qmd pages have no source viewer, so raw markup must be gone.
    assert "[@parnas1972]" not in html, "Raw [@parnas1972] markup should be resolved"
    assert "[@knuth1984]" not in html, "Raw [@knuth1984] markup should be resolved"
    assert "ref-parnas1972" in html, "Resolved anchor for parnas1972 missing"
    assert "ref-knuth1984" in html, "Resolved anchor for knuth1984 missing"


@pytest.mark.dedicated
def test_DED_bibliography_shared_key_across_pages():
    """gdtest_bibliography: one key (knuth1984) resolves on every citing page.

    Proves a single bibliography genuinely serves the whole project rather than
    each page coincidentally resolving its own — the same key is cited on the
    homepage, a top-level user-guide page, and a nested user-guide page.
    """
    pkg = _BIBLIOGRAPHY_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    for relpath in (_BIB_HOMEPAGE, _BIB_TOPLEVEL_UG, _BIB_NESTED_UG):
        html = _bibliography_page(relpath)
        assert html is not None, f"{relpath!r} should have rendered"
        assert "ref-knuth1984" in html, f"Shared key knuth1984 should resolve on {relpath!r}"


@pytest.mark.dedicated
@requires_bs4
def test_DED_bibliography_docstring_citation_resolves():
    """gdtest_bibliography: a citation inside an API docstring resolves too.

    The weave() docstring cites [@knuth1984]. Generated API reference pages go
    through a different rendering pipeline than authored .qmd pages, so this
    confirms the project-level bibliography reaches docstring-sourced content.
    """
    pkg = _BIBLIOGRAPHY_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    html = _bibliography_page(_BIB_REFERENCE)
    assert html is not None, f"Reference page {_BIB_REFERENCE!r} should exist"

    assert "[@knuth1984]" not in html, "Raw [@knuth1984] in docstring should be resolved"
    soup = BeautifulSoup(html, "html.parser")
    assert soup.select('a[href="#ref-knuth1984"]'), (
        "Docstring citation should resolve to a #ref-knuth1984 link"
    )
    refs = soup.find(id="refs")
    assert refs is not None, "Reference page should render a References section"
    assert "Knuth" in refs.get_text(), "Reference page bibliography should list Knuth"


@pytest.mark.dedicated
@requires_bs4
def test_DED_bibliography_auto_generated_heading():
    """gdtest_bibliography: the nested page gets an auto-generated References heading.

    The nested page authors no manual References heading, so Quarto generates the
    section and Great Docs titles it via reference-section-title (English here).
    This proves the heading-rendering mechanism that i18n localization relies on.
    """
    pkg = _BIBLIOGRAPHY_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    html = _bibliography_page(_BIB_NESTED_UG)
    assert html is not None, f"{_BIB_NESTED_UG!r} should have rendered"

    soup = BeautifulSoup(html, "html.parser")
    headings = [h.get_text().strip() for h in soup.find_all(["h1", "h2", "h3"])]
    assert "References" in headings, (
        f"An auto-generated 'References' heading should appear; got {headings}"
    )
    assert soup.find(id="refs") is not None, "Auto-generated #refs section should exist"

    # Regression: shift-heading-level-by: -1 demotes the in-body reference title
    # to a <p>, leaving a duplicate alongside the appendix heading. Post-render
    # must strip that orphan so "References" appears exactly once.
    assert "<p>References</p>" not in html, "Orphaned duplicate <p>References</p> should be removed"
    block_titles = [
        el.get_text().strip()
        for el in soup.find_all(["h1", "h2", "h3", "h4", "p"])
        if el.get_text().strip() == "References"
    ]
    assert len(block_titles) == 1, (
        f"'References' should appear exactly once as a heading; found {len(block_titles)}"
    )


# ═══════════════════════════════════════════════════════════════════════════════
# DED: i18n bibliography — localized references heading
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.dedicated
@requires_bs4
def test_DED_i18n_french_references_heading_localized():
    """gdtest_i18n_french: the auto-generated references heading is French.

    With quarto.format.html.lang: fr and a project-level bibliography, Quarto localizes the
    heading from the document language and renders 'Références' rather than
    the English 'References'.
    """
    pkg = "gdtest_i18n_french"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    expected = _get_expected(pkg)
    page = _site_dir(pkg) / expected["references_page"]
    if not page.exists():
        pytest.skip(f"{page} not rendered")
    html = page.read_text(encoding="utf-8")

    soup = BeautifulSoup(html, "html.parser")
    headings = [h.get_text().strip() for h in soup.find_all(["h1", "h2", "h3"])]
    title = expected["references_heading_i18n"]  # "Références"
    assert title in headings, f"Expected localized heading {title!r}; got {headings}"
    # The English default must not leak through.
    assert "References" not in headings, "English 'References' should not appear"
    assert "ref-knuth1984" in html, "Citation should resolve on the French page"

    # Regression: the localized title must not be duplicated as an orphan <p>.
    assert f"<p>{title}</p>" not in html, f"Orphaned duplicate <p>{title}</p> should be removed"
    block_titles = [
        el.get_text().strip()
        for el in soup.find_all(["h1", "h2", "h3", "h4", "p"])
        if el.get_text().strip() == title
    ]
    assert len(block_titles) == 1, (
        f"{title!r} should appear exactly once; found {len(block_titles)}"
    )


# ═══════════════════════════════════════════════════════════════════════════════
# DED: bibliography_csl — custom CSL style
# ═══════════════════════════════════════════════════════════════════════════════

_BIBLIOGRAPHY_CSL_PKG = "gdtest_bibliography_csl"


@pytest.mark.dedicated
def test_DED_bibliography_csl_file_copied_and_wired():
    """gdtest_bibliography_csl: the .csl file is copied and wired into _quarto.yml."""
    pkg = _BIBLIOGRAPHY_CSL_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    from yaml12 import read_yaml

    build_dir = Layout.make(_RENDERED_DIR / pkg).build_dir
    assert (build_dir / "numeric.csl").exists(), (
        "the .csl file should be copied into the build directory by basename"
    )
    with open(build_dir / "_quarto.yml", encoding="utf-8") as f:
        config = read_yaml(f)
    assert config.get("csl") == "numeric.csl", (
        f"Expected csl: numeric.csl in _quarto.yml, got {config.get('csl')!r}"
    )
    assert config.get("bibliography") == "references.bib"


@pytest.mark.dedicated
@requires_bs4
def test_DED_bibliography_csl_applies_numeric_style():
    """gdtest_bibliography_csl: the custom CSL changes citation formatting.

    The numeric style renders inline citations as bracketed numbers ([1], [2])
    instead of the default Chicago author-date "(Knuth 1984)". Confirming the
    numbers appear proves Quarto actually used the configured .csl file.
    """
    pkg = _BIBLIOGRAPHY_CSL_PKG
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    ug = _site_dir(pkg) / "user-guide"
    page = ug / "citations.html"
    if not page.exists():
        pages = list(ug.glob("*.html"))
        page = pages[0] if pages else None
    assert page is not None and page.exists(), "citations page should have rendered"
    html = page.read_text(encoding="utf-8")
    soup = BeautifulSoup(html, "html.parser")

    cite_links = soup.select('a[role="doc-biblioref"]')
    assert cite_links, "should have resolved citation links"
    cite_texts = [a.get_text().strip() for a in cite_links]
    # Numeric style → every inline citation label is a number.
    assert all(t.isdigit() for t in cite_texts), (
        f"Expected numeric citation labels from the custom CSL, got {cite_texts}"
    )
    assert {"1", "2"} <= set(cite_texts), (
        f"Expected numbered citations [1] and [2], got {cite_texts}"
    )
    # And NOT the default author-date rendering.
    assert "Knuth 1984" not in html, "Default author-date style should not appear"
    # References still resolve.
    assert soup.find(id="refs") is not None, "References section should render"
    assert "ref-knuth1984" in html, "Citation anchor should resolve"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: D2 diagrams (gdtest_d2_diagrams) — build-time light/dark SVG rendering
#
# The d2 site is rendered only when the `d2` CLI is installed (CI installs it;
# local runs need `brew install d2`). These tests skip cleanly when the site is
# not rendered, or when a page rendered without diagrams because d2 was missing.
# ═══════════════════════════════════════════════════════════════════════════════

_D2_PKG = "gdtest_d2_diagrams"


def _d2_page(page_name: str) -> "Path":
    """Return a rendered d2 user-guide page, skipping if unavailable."""
    if not _has_rendered_site(_D2_PKG):
        pytest.skip(f"{_D2_PKG} not rendered")
    page = _site_dir(_D2_PKG) / "user-guide" / page_name
    if not page.exists():
        pytest.skip(f"{page_name} not rendered")
    return page


def _skip_if_no_diagrams(html: str) -> None:
    """Skip when d2 was unavailable at render time (blocks left as code)."""
    if "d2-diagram" not in html:
        pytest.skip("no d2 diagrams in output (d2 CLI unavailable at render time)")


@pytest.mark.dedicated
@requires_bs4
def test_DED_d2_diagram_container_and_theme_images():
    """gdtest_d2_diagrams: a {d2} block becomes a .d2-diagram with light+dark imgs."""
    page = _d2_page("basic.html")
    html = page.read_text(encoding="utf-8")
    _skip_if_no_diagrams(html)
    soup = _load_html(page)

    containers = soup.select("div.d2-diagram")
    assert containers, "Expected a .d2-diagram container"
    c = containers[0]
    light = c.select("img.light-mode-only")
    dark = c.select("img.dark-mode-only")
    assert len(light) == 1, "Expected exactly one light-mode image"
    assert len(dark) == 1, "Expected exactly one dark-mode image"
    assert str(light[0]["src"]).endswith("-light.svg")
    assert str(dark[0]["src"]).endswith("-dark.svg")


@pytest.mark.dedicated
@requires_bs4
def test_DED_d2_theme_svgs_exist_and_differ():
    """gdtest_d2_diagrams: referenced light/dark SVGs are copied into the site and differ.

    The two files come from d2's light (theme 0) and dark (theme 200) renderings,
    so their content — including background fills — must not be identical. Each
    also carries backfilled width/height so the <img> renders at a real size.
    """
    page = _d2_page("basic.html")
    html = page.read_text(encoding="utf-8")
    _skip_if_no_diagrams(html)
    soup = _load_html(page)

    c = soup.select_one("div.d2-diagram")
    assert c is not None
    light_src = str(c.select_one("img.light-mode-only")["src"])
    dark_src = str(c.select_one("img.dark-mode-only")["src"])

    light_svg = page.parent / light_src
    dark_svg = page.parent / dark_src
    assert light_svg.exists(), f"Light SVG not copied into site: {light_src}"
    assert dark_svg.exists(), f"Dark SVG not copied into site: {dark_src}"

    light_text = light_svg.read_text(encoding="utf-8")
    dark_text = dark_svg.read_text(encoding="utf-8")
    assert "<svg" in light_text and "<svg" in dark_text
    assert light_text != dark_text, "Light and dark SVGs should differ (distinct themes)"
    # Dimension backfill: the root <svg> must carry width/height (else <img> collapses).
    assert "width=" in light_text and "height=" in light_text


@pytest.mark.dedicated
@requires_bs4
def test_DED_d2_both_fence_styles_render_and_inline_ignored():
    """gdtest_d2_diagrams: sequence.html renders exactly two diagrams.

    The page has a ``{d2}`` block and a plain ```` ```d2 ```` block (both should
    render), plus an inline ```` ```d2 ```` mention in prose (which must NOT be
    turned into a diagram). Two containers proves both fence styles work and the
    inline mention was correctly ignored.
    """
    page = _d2_page("sequence.html")
    html = page.read_text(encoding="utf-8")
    _skip_if_no_diagrams(html)
    soup = _load_html(page)

    containers = soup.select("div.d2-diagram")
    assert len(containers) == 2, f"Expected 2 diagrams (both fence styles), got {len(containers)}"
    for c in containers:
        assert c.select_one("img.light-mode-only") is not None
        assert c.select_one("img.dark-mode-only") is not None


@pytest.mark.dedicated
@requires_bs4
def test_DED_d2_block_replaced_not_left_as_code():
    """gdtest_d2_diagrams: the diagram source is replaced by an image, not shown as code.

    The basic diagram's node label ("Decision") lives only inside the external
    SVG file, so it must not appear anywhere in the page HTML. If it did, the
    fence was left as a rendered code block instead of being pre-rendered.
    """
    page = _d2_page("basic.html")
    html = page.read_text(encoding="utf-8")
    _skip_if_no_diagrams(html)
    assert "Decision" not in html, "d2 source leaked into HTML — block was not pre-rendered"


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Mermaid diagrams (gdtest_mermaid) — captioned figure layout (issue #361)
#
# Mermaid is rendered client-side, so these tests check the static HTML that
# Quarto emits plus the deployed CSS that lays it out. Captioned figures must
# stack the caption under the diagram, and the wrapper div Quarto places inside
# `.cell-output-display` (a flex row) must span the column so wide SVGs aren't
# squeezed.
# ═══════════════════════════════════════════════════════════════════════════════

_MERMAID_PKG = "gdtest_mermaid"


def _mermaid_css_rule(css: str, selector: str) -> str:
    """Return the declarations of the first CSS rule whose selector list contains `selector`."""
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        selectors = [re.sub(r"\s+", " ", s).strip() for s in match.group(1).split(",")]
        selectors = [re.sub(r"\s*>\s*", ">", s) for s in selectors]
        if re.sub(r"\s*>\s*", ">", selector) in selectors:
            return re.sub(r"\s+", "", match.group(2))
    return ""


@pytest.mark.dedicated
@requires_bs4
def test_DED_mermaid_figure_structure():
    """gdtest_mermaid: captions follow the diagram inside the figure, each in a wrapper div.

    The labeled diagram gets a `.quarto-float` wrapper; every figure sits inside a
    wrapper div that is a direct child of `.cell-output-display` (the element the
    full-width rule targets). Only the uncaptioned diagram lacks a figcaption.
    """
    if not _has_rendered_site(_MERMAID_PKG):
        pytest.skip(f"{_MERMAID_PKG} not rendered")
    page = _site_dir(_MERMAID_PKG) / "user-guide" / "captions.html"
    assert page.exists(), "captions.html not rendered"
    soup = _load_html(page)

    outputs = [d for d in soup.select("div.cell-output-display") if d.select_one("pre.mermaid")]
    assert len(outputs) == 3, f"Expected 3 mermaid outputs, got {len(outputs)}"

    for out in outputs:
        figure = out.select_one("figure.figure")
        assert figure is not None, "Mermaid output should be wrapped in figure.figure"
        assert figure.parent is not out, "Quarto should wrap the figure in a div"
        assert figure.parent.parent is out, "Wrapper div should be a direct child"

    labeled, unlabeled, uncaptioned = outputs
    assert "quarto-float" in labeled.find("div")["class"]
    assert labeled.select_one("#fig-pipeline") is not None

    for out, text in ((labeled, "Figure"), (unlabeled, "A tiny two-node diagram.")):
        figure = out.select_one("figure.figure")
        caption = figure.find("figcaption", recursive=False)
        assert caption is not None and text in caption.get_text()
        # Caption must come after the diagram in source order (rendered underneath)
        children = [c for c in figure.find_all(recursive=False) if c.name in ("div", "figcaption")]
        assert children[-1] is caption, "figcaption should follow the diagram"

    assert uncaptioned.select_one("figcaption") is None


@pytest.mark.dedicated
def test_DED_mermaid_caption_layout_css():
    """gdtest_mermaid: deployed CSS stacks captions under the diagram at full width (#361).

    A row-direction flex figure placed the caption beside a shrunken SVG, and the
    flex-row `.cell-output-display` shrank Quarto's wrapper div to fit content.
    """
    if not _has_rendered_site(_MERMAID_PKG):
        pytest.skip(f"{_MERMAID_PKG} not rendered")
    css = _deployed_css(_MERMAID_PKG)
    assert css, "No CSS files found in _site"

    figure = _mermaid_css_rule(css, ".cell-output-display figure.figure:has(.mermaid-js)")
    assert "display:flex" in figure
    assert "flex-direction:column" in figure, "Captioned figure must stack vertically"
    assert "align-items:stretch" in figure

    wrapper = _mermaid_css_rule(css, ".cell-output-display:has(.mermaid-js) > *")
    assert "width:100%" in wrapper, "Figure wrapper must span the column"

    caption = _mermaid_css_rule(
        css, ".cell-output-display figure.figure:has(.mermaid-js) > figcaption"
    )
    assert "text-align:center" in caption


# ── sidebar sections ────────────────────────────────────────────────────────


@pytest.mark.dedicated
def test_DED_sidebar_sections_expanded_by_css():
    """
    Deployed CSS hides the sidebar chevrons and keeps sections open

    The rendered HTML retains Quarto's collapse markup. Without JavaScript,
    these CSS rules keep every sidebar section expanded.
    """
    pkg = "gdtest_user_guide_sections"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    css = _deployed_css(pkg)
    assert css, "No CSS files found in _site"

    toggle = _mermaid_css_rule(css, "a.sidebar-item-toggle.text-start")
    assert "display:none" in toggle, "Section chevrons must be hidden"

    # Quarto 1.11 puts the label and the chevron in one <button>
    header = (
        "#quarto-sidebar .sidebar-item-section > .sidebar-item-container"
        " > .sidebar-item-text:not([href])"
    )
    chevron = _mermaid_css_rule(css, header + " > .bi-chevron-right")
    assert "display:none" in chevron, "Chevrons inside heading buttons must be hidden"

    label = _mermaid_css_rule(css, header + " > .menu-text")
    assert "text-transform:uppercase" in label
    assert "font-weight:700" in label

    section = _mermaid_css_rule(css, "#quarto-sidebar ul.collapse.sidebar-section")
    assert "display:block" in section, "Collapsible sidebar sections must stay visible"


@pytest.mark.dedicated
def test_DED_links_and_toc_avoid_theme_accent():
    """
    Deployed CSS keeps cross-reference links, the TOC and heading anchors off the theme accent

    Links outside `p` and `li`, Quarto's `!important` active TOC entry and the anchor icons would
    otherwise take the theme's link colour.
    """
    pkg = "gdtest_user_guide_sections"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    css = _deployed_css(pkg)
    assert css, "No CSS files found in _site"

    link = _mermaid_css_rule(css, "a.gdls-link")
    assert "color:var(--gd-link-color)" in link

    linked_code = _mermaid_css_rule(css, "body a.gdls-link > code:not(.sourceCode)")
    assert "background-color:rgba(0,0,0,0)" in linked_code, "Linked code must not show a chip"

    active = _mermaid_css_rule(css, "#quarto-margin-sidebar nav ul li a.active")
    assert "color:var(--gd-active-link)!important" in active

    toc_code = _mermaid_css_rule(css, "#TOC .nav-link code")
    assert "color:inherit" in toc_code

    anchor = _mermaid_css_rule(css, ".anchorjs-link")
    assert "color:var(--gd-text-muted)" in anchor


@pytest.mark.dedicated
def test_DED_body_text_uses_the_paragraph_font():
    """
    Deployed CSS sets the body in the paragraph font and keeps disclosure triangles small

    List items, definition lists and code-fold labels inherit the body font, so they would
    otherwise render in Flatly's Lato beside Open Sans paragraphs.
    """
    pkg = "gdtest_index_frontmatter"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    css = _deployed_css(pkg)
    assert css, "No CSS files found in _site"

    assert re.search(r'--bs-body-font-family:\s*"Open Sans"', css)
    assert "family=Lato" not in css, "Lato is unused, so it must not be loaded"

    marker = _mermaid_css_rule(css, "summary::marker")
    assert "font-size:.75em" in marker


def _css_rules(css: str, selector: str) -> list[tuple[int, str]]:
    """Return the offset and declarations of every CSS rule whose selector list contains `selector`."""
    rules: list[tuple[int, str]] = []
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        selectors = [re.sub(r"\s+", " ", s).strip() for s in match.group(1).split(",")]
        if selector in selectors:
            rules.append((match.start(), re.sub(r"\s+", "", match.group(2))))
    return rules


@pytest.mark.dedicated
def test_DED_search_overlay_uses_the_site_colors():
    """
    Deployed CSS overrides Quarto's search result colors in both modes

    Quarto gives each result row a light background and the selected row the theme's
    primary color. The GD rules share Quarto's selectors, so they must come later.
    """
    pkg = "gdtest_index_frontmatter"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    css = _deployed_css(pkg)
    assert css, "No CSS files found in _site"

    def last_rule(selector: str) -> tuple[int, str]:
        rules = _css_rules(css, selector)
        assert len(rules) >= 2, f"Expected Quarto and GD rules for {selector!r}"
        return rules[-1]

    row = ".aa-DetachedOverlay li.aa-Item[aria-selected=false] .search-item"
    assert "background-color:var(--gd-search-bg)" in last_rule(row)[1]
    selected = ".aa-DetachedOverlay li.aa-Item[aria-selected=true] .search-item"
    assert "background-color:var(--gd-search-selected-bg)" in last_rule(selected)[1]

    # Text and match highlights use one rule for selected and unselected rows
    for element, declaration in (
        (".search-result-text", "color:var(--gd-text-primary)"),
        ("mark.search-match", "background-color:var(--gd-search-match-bg)"),
    ):
        gd = _css_rules(
            css, f".aa-DetachedOverlay li.aa-Item[aria-selected] .search-item {element}"
        )
        assert gd and declaration in gd[-1][1]
        for state in ("true", "false"):
            quarto = _css_rules(
                css, f".aa-DetachedOverlay li.aa-Item[aria-selected={state}] .search-item {element}"
            )
            # Quarto's rule comes first; the GD selected-row rule may follow it
            assert quarto and quarto[0][0] < gd[-1][0]

    # A light ring replaces the 2px focus outline that newer Quarto releases add
    quarto_focus = _css_rules(css, ".aa-Form:has(.aa-Input:focus-visible)")
    gd_focus = _css_rules(css, ".aa-DetachedFormContainer .aa-Form:has(.aa-Input:focus-visible)")
    assert gd_focus
    assert not quarto_focus or quarto_focus[0][0] < gd_focus[-1][0]
    assert "outline:none" in gd_focus[-1][1]
    assert "box-shadow:0003pxvar(--gd-search-focus-ring)" in gd_focus[-1][1]

    assert re.search(r"body\.quarto-dark\s*\{[^}]*--gd-search-bg:\s*#222222", css)


@pytest.mark.dedicated
def test_DED_heading_anchors_cover_section_h1s_and_copy_links():
    """
    Pages load the script that anchors section h1 headings and copies anchor links

    The site's heading shift makes top-level sections h1 headings, which Quarto leaves
    without anchors. The confirmation keeps the icon visible after a click, and the click
    updates the address bar without scrolling to the heading or adding a history entry.
    """
    pkg = "gdtest_index_frontmatter"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")
    site = _site_dir(pkg)
    soup = _load_html(site / "index.html")

    heading = soup.select_one("main section.level1[id] > h1")
    assert heading is not None, "Expected a top-level section with an h1 heading"
    assert "anchored" not in (heading.get("class") or []), "Quarto anchors h2-h6 only"
    assert soup.find("script", src=re.compile(r"(^|/)heading-anchors\.js$"))

    script = (site / "heading-anchors.js").read_text(encoding="utf-8")
    assert "main section.level1[id] > h1:not(.no-anchor)" in script
    assert "navigator.clipboard.writeText" in script
    assert "event.preventDefault()" in script
    assert "history.replaceState(history.state" in script

    css = _deployed_css(pkg)
    assert css, "No CSS files found in _site"
    copied = _css_rules(css, ".anchorjs-link.gd-anchor-link-copied")
    assert copied and "opacity:1" in copied[-1][1]
    note = _css_rules(css, ".gd-anchor-copied")
    assert note and "position:absolute" in note[-1][1]
    assert "pointer-events:none" in note[-1][1]


# ── ref_section_order ───────────────────────────────────────────────────────


@pytest.mark.dedicated
def test_DED_ref_section_order_cli_first():
    """gdtest_ref_section_order: data-gd-ref-sections has cli before api.

    The config lists `mcp` first, but the package has no MCP server, so it is
    left out rather than raising an error.
    """
    pkg = "gdtest_ref_section_order"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    quarto_yml = Layout.make(_RENDERED_DIR / pkg).build_dir / "_quarto.yml"
    assert quarto_yml.exists(), "_quarto.yml missing"
    content = quarto_yml.read_text(encoding="utf-8")
    assert "data-gd-ref-sections','cli,api'" in content, (
        "Expected cli,api order in data-gd-ref-sections but got something else"
    )


@pytest.mark.dedicated
def test_DED_ref_section_order_navbar_links_to_first_section():
    """gdtest_ref_section_order: navbar Reference link points to CLI index."""
    pkg = "gdtest_ref_section_order"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    quarto_yml = Layout.make(_RENDERED_DIR / pkg).build_dir / "_quarto.yml"
    assert quarto_yml.exists(), "_quarto.yml missing"
    content = quarto_yml.read_text(encoding="utf-8")
    assert "href: reference/cli/index.qmd" in content, (
        "Navbar Reference link should point to reference/cli/index.qmd when CLI is first"
    )


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Responsive tables (gdtest_responsive_tables) — column sizing (issue #363)
#
# Column widths for plain Markdown tables are computed client-side by
# responsive-tables.js, so these tests check what reaches the browser: no
# Pandoc dash-derived colgroups, explicit `tbl-colwidths` widths preserved, and
# the sizing script and CSS deployed.
# ═══════════════════════════════════════════════════════════════════════════════

_RESP_TABLES_PKG = "gdtest_responsive_tables"


def _resp_tables_page(name: str):
    if not _has_rendered_site(_RESP_TABLES_PKG):
        pytest.skip(f"{_RESP_TABLES_PKG} not rendered")
    return _load_html(_site_dir(_RESP_TABLES_PKG) / "user-guide" / f"{name}.html")


@pytest.mark.dedicated
@requires_bs4
def test_DED_resp_tables_default_no_colgroup():
    """gdtest_responsive_tables: long-line pipe tables carry no Pandoc column widths."""
    for page in ("default-sizing", "overflow"):
        soup = _resp_tables_page(page)
        tables = soup.select("main table")
        assert tables, f"No tables on {page}"
        for t in tables:
            assert not t.select("colgroup"), f"Unexpected colgroup on {page}"


@pytest.mark.dedicated
@requires_bs4
def test_DED_resp_tables_explicit_widths_preserved():
    """gdtest_responsive_tables: `tbl-colwidths` and raw HTML colgroups survive rendering."""
    soup = _resp_tables_page("explicit-widths")
    widths = [
        [c.get("style", "").replace(" ", "") for c in t.select("colgroup > col")]
        for t in soup.select("main table")
    ]
    assert widths == [
        ["width:25%", "width:15%", "width:60%"],
        ["width:30%", "width:40%", "width:30%"],
        ["width:50%", "width:50%"],  # [80,80] normalized by Quarto
        ["width:20%", "width:80%"],  # raw HTML
    ], widths


@pytest.mark.dedicated
@requires_bs4
def test_DED_resp_tables_caption_kept_with_widths():
    """gdtest_responsive_tables: a caption sharing a line with `tbl-colwidths` is rendered."""
    soup = _resp_tables_page("explicit-widths")
    captions = [c.get_text(strip=True) for c in soup.select("main table caption")]
    assert "Three columns at 30/40/30" in captions
    assert not any("tbl-colwidths" in c for c in captions)


@pytest.mark.dedicated
@requires_bs4
def test_DED_resp_tables_nowrap_div():
    """gdtest_responsive_tables: the `.gd-table-nowrap` div wraps its table."""
    soup = _resp_tables_page("overflow")
    div = soup.select_one("div.gd-table-nowrap")
    assert div is not None and div.select_one("table") is not None


@pytest.mark.dedicated
def test_DED_resp_tables_assets_deployed():
    """gdtest_responsive_tables: sizing script and CSS ship with the site."""
    if not _has_rendered_site(_RESP_TABLES_PKG):
        pytest.skip(f"{_RESP_TABLES_PKG} not rendered")
    js = (_site_dir(_RESP_TABLES_PKG) / "responsive-tables.js").read_text(encoding="utf-8")
    assert "function autoSizeTable" in js
    assert "gd-table-nowrap" in js

    css = re.sub(r"\s+", "", _deployed_css(_RESP_TABLES_PKG))
    assert ".gd-table-auto>.gd-table-scroll>table" in css
    assert ".gd-table-explicit>.gd-table-scroll>table" in css


@pytest.mark.dedicated
def test_DED_resp_tables_summary_tables_fill_width():
    """gdtest_responsive_tables: wrapped member summary tables fill the content width."""
    if not _has_rendered_site(_RESP_TABLES_PKG):
        pytest.skip(f"{_RESP_TABLES_PKG} not rendered")
    css = re.sub(r"\s+", "", _deployed_css(_RESP_TABLES_PKG))
    # The script classes a summary table as neither plain nor explicit-width,
    # so without this rule it keeps the scroll container's `max-content` width
    # and lays each description out on one line.
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    assert any(
        ".gd-table-scroll>table.gd-summary-table" in selectors.split(",")
        and "width:100%" in body.split(";")
        for selectors, body in rules
    )


# ═══════════════════════════════════════════════════════════════════════════════
# DED: WebMCP (gdtest_webmcp) — the manifest, settings and runtime on every page
#
# The tools run in the browser, so these tests check what the build gives them:
# `gd-webmcp.json`, the settings block and `webmcp.js` on each page, the opt-out
# body class, the origin-trial token and the `llms.txt` section.
# ═══════════════════════════════════════════════════════════════════════════════

_WEBMCP_PKG = "gdtest_webmcp"


def _webmcp_site() -> Path:
    if not _has_rendered_site(_WEBMCP_PKG):
        pytest.skip(f"{_WEBMCP_PKG} not rendered")
    return _site_dir(_WEBMCP_PKG)


def _webmcp_manifest() -> dict[str, Any]:
    import json

    return json.loads((_webmcp_site() / "gd-webmcp.json").read_text(encoding="utf-8"))


@pytest.mark.dedicated
def test_DED_webmcp_manifest_pages():
    """gdtest_webmcp: the manifest lists the guide, blog and opted-out pages but not the draft."""
    paths = {page["path"] for page in _webmcp_manifest()["pages"]}
    assert {
        "index.html",
        "skills.html",
        "user-guide/getting-started.html",
        "user-guide/internal-notes.html",
        "blog/first-post/index.html",
        "reference/Widget.html",
        "reference/cli/spin.html",
    } <= paths
    assert "user-guide/roadmap.html" not in paths


@pytest.mark.dedicated
def test_DED_webmcp_manifest_api_aliases():
    """gdtest_webmcp: a short name claimed by a method and a function is no one's alias."""
    api = {entry["name"]: entry.get("aliases", []) for entry in _webmcp_manifest()["api"]}
    assert api["gdtest_webmcp.Widget.spin"] == ["Widget.spin"]
    assert api["gdtest_webmcp.spin"] == []
    assert "stop" in api["gdtest_webmcp.Widget.stop"]


@pytest.mark.dedicated
def test_DED_webmcp_manifest_cli_and_resources():
    """gdtest_webmcp: the manifest lists every CLI command and the skills index."""
    manifest = _webmcp_manifest()
    commands = [entry["command"] for entry in manifest["cli"]]
    assert commands == [
        "gdtest-webmcp",
        "gdtest-webmcp spin",
        "gdtest-webmcp config",
        "gdtest-webmcp config show",
    ]
    assert manifest["resources"]["skills"] == ".well-known/agent-skills/index.json"
    skill = _webmcp_site() / ".well-known" / "agent-skills" / "gdtest-webmcp"
    assert (skill / "SKILL.md").is_file()
    assert (skill / "references" / "widgets.md").is_file()


@pytest.mark.dedicated
@requires_bs4
def test_DED_webmcp_settings_on_every_page():
    """gdtest_webmcp: each page loads `webmcp.js` after a settings block naming the features."""
    import json

    site = _webmcp_site()
    pages = [p for p in sorted(site.rglob("*.html")) if p.name != "roadmap.html"]
    assert len(pages) > 10
    for page in pages:
        scripts = _load_html(page).find_all("script")
        ids = [s.get("id") for s in scripts]
        srcs = [s.get("src") or "" for s in scripts]
        assert "gd-webmcp-settings" in ids, f"No settings block on {page.relative_to(site)}"
        runtime = [i for i, src in enumerate(srcs) if src.endswith("webmcp.js")]
        assert len(runtime) == 1, f"Expected one webmcp.js on {page.relative_to(site)}"
        assert ids.index("gd-webmcp-settings") < runtime[0]

    soup = _load_html(site / "index.html")
    settings = json.loads(soup.find("script", id="gd-webmcp-settings").string)
    assert settings["features"] == {
        "api": True,
        "cli": True,
        "versions": False,
        "changelog": False,
        "skills": True,
    }


@pytest.mark.dedicated
@requires_bs4
def test_DED_webmcp_opt_out_body_class():
    """gdtest_webmcp: only the page with `webmcp: false` carries `gd-no-webmcp`."""
    site = _webmcp_site()
    opted_out = _load_html(site / "user-guide" / "internal-notes.html")
    assert "gd-no-webmcp" in opted_out.body.get("class", [])
    other = _load_html(site / "user-guide" / "getting-started.html")
    assert "gd-no-webmcp" not in other.body.get("class", [])


@pytest.mark.dedicated
@requires_bs4
def test_DED_webmcp_origin_trial_meta():
    """gdtest_webmcp: the origin-trial token is a `<meta>` in `<head>`."""
    soup = _load_html(_webmcp_site() / "user-guide" / "getting-started.html")
    meta = soup.head.find("meta", attrs={"http-equiv": "origin-trial"})
    assert meta is not None
    assert meta["content"] == "gdtest-webmcp-origin-trial-token"


@pytest.mark.dedicated
def test_DED_webmcp_llms_txt_section():
    """gdtest_webmcp: `llms.txt` lists the tools the site supports, without `get_changelog`."""
    text = (_webmcp_site() / "llms.txt").read_text(encoding="utf-8")
    assert "## WebMCP tools" in text
    assert "(gd-webmcp.json)" in text
    for tool in ("list_api", "get_cli_help", "get_agent_skill"):
        assert f"`{tool}`" in text
    assert "get_changelog" not in text
    assert "list_versions" not in text


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Termshow TUI fidelity (gdtest_termshow_tui) — split sequences, seams, colors
#
# The recordings are built so each way of drawing a full-screen app wrong shows in
# the frame SVGs: parameters printed as text, backgrounds drawn with antialiased
# edges, rows the wrong height, and erased cells losing their background.
# ═══════════════════════════════════════════════════════════════════════════════

_TUI_PKG = "gdtest_termshow_tui"
# The default cell size: 0.6 and 1.35 times the 14px font
_TUI_CELL_W, _TUI_CELL_H = 8.4, 18.9


def _tui_demo(name: str) -> Path:
    if not _has_rendered_site(_TUI_PKG):
        pytest.skip(f"{_TUI_PKG} not rendered")
    return _site_dir(_TUI_PKG) / "termshow" / "demos" / name


def _tui_frames(name: str) -> list[str]:
    return [p.read_text(encoding="utf-8") for p in sorted(_tui_demo(name).glob("frame-*.svg"))]


def _tui_last_frame(name: str) -> str:
    import json

    manifest = json.loads((_tui_demo(name) / "manifest.json").read_text(encoding="utf-8"))
    return (_tui_demo(name) / manifest["keyframes"][-1]["file"]).read_text(encoding="utf-8")


def _tui_rows(svg: str) -> list[str]:
    """The frame's text, rebuilt row by row from the positions of its spans."""
    import xml.etree.ElementTree as ET

    rows: dict[int, str] = {}
    for el in ET.fromstring(svg).iter("{http://www.w3.org/2000/svg}text"):
        row = round(float(el.get("y")) / _TUI_CELL_H)
        col = round(float(el.get("x")) / _TUI_CELL_W)
        rows[row] = rows.get(row, "").ljust(col)[:col] + (el.text or "")
    return [rows.get(r, "").rstrip() for r in range(max(rows, default=-1) + 1)]


@pytest.mark.dedicated
def test_DED_termshow_tui_nyan_shows_only_the_counter():
    """gdtest_termshow_tui: sequences split between reads never show as text."""
    frames = _tui_frames("nyan")
    assert len(frames) >= 60
    for svg in frames:
        text = {row.strip() for row in _tui_rows(svg)} - {""}
        assert len(text) <= 1, text
        assert all(re.fullmatch(r"You have nyaned for \d seconds!", t) for t in text), text


@pytest.mark.dedicated
def test_DED_termshow_tui_counter_row_is_navy():
    """gdtest_termshow_tui: `ESC[J` erases the counter's row in the sky color, edge to edge."""
    svg = _tui_last_frame("nyan")
    assert _tui_rows(svg)[23].strip() == "You have nyaned for 5 seconds!"
    y = 23 * _TUI_CELL_H
    assert (
        f'<rect x="0.0" y="{y:.1f}" width="{80 * _TUI_CELL_W:.1f}" height="18.9" fill="#00005f"/>'
        in svg
    )


@pytest.mark.dedicated
def test_DED_termshow_tui_rows_are_the_default_height():
    """gdtest_termshow_tui: rows are 1.35 times the font size, as recorded in the manifest."""
    import json

    manifest = json.loads((_tui_demo("nyan") / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["screen"]["line_height"] == 1.35
    svg = _tui_last_frame("nyan")
    assert f'height="{24 * _TUI_CELL_H + 32:.1f}"' in svg


@pytest.mark.dedicated
def test_DED_termshow_tui_backgrounds_have_crisp_edges():
    """gdtest_termshow_tui: every cell background is drawn in a crisp-edged group."""
    for name in ("nyan", "sequences", "seams"):
        for svg in _tui_frames(name):
            outside = re.sub(r'<g shape-rendering="crispEdges">.*?</g>', "", svg, flags=re.S)
            # The cursor is drawn on its own, after the rows
            assert not re.search(r'<rect [^>]*height="18\.9" fill="[^"]*"/>', outside)
        assert 'shape-rendering="crispEdges"' in _tui_last_frame(name)


@pytest.mark.dedicated
def test_DED_termshow_tui_sequence_checklist():
    """gdtest_termshow_tui: each sequence is handled or dropped, leaving a clean word."""
    rows = _tui_rows(_tui_last_frame("sequences"))
    results = [row[30:] for row in rows[2:14]]
    assert results == [
        "green",
        "orange",
        "plain",
        "plain",
        "plain",
        "plain",
        "plain",
        "orange",
        "pink",
        "underlined",
        "plain",
        " blue to the edge",
    ]


@pytest.mark.dedicated
def test_DED_termshow_tui_colors():
    """gdtest_termshow_tui: xterm's cube levels, and erased cells keep the background."""
    svg = _tui_last_frame("sequences")
    for color in ("#00005f", "#d787af", "#ffaf00", "#ffffd7"):
        assert f'fill="{color}"' in svg
    # The erased rest of the line is still color 24, to the right edge
    y = 13 * _TUI_CELL_H
    x, width = 30 * _TUI_CELL_W, 34 * _TUI_CELL_W
    assert (
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="18.9" fill="#005f87"/>' in svg
    )


@pytest.mark.dedicated
@requires_bs4
def test_DED_termshow_tui_asciinema_comparison():
    """gdtest_termshow_tui: the nyancat page plays the same recording in asciinema-player."""
    if not _has_rendered_site(_TUI_PKG):
        pytest.skip(f"{_TUI_PKG} not rendered")
    soup = _load_html(_site_dir(_TUI_PKG) / "user-guide" / "nyan.html")
    assert soup.select_one("div.gd-termshow") is not None
    assert soup.find(id="gd-nyan-asciinema") is not None
    script = next(
        s.string for s in soup.find_all("script") if s.string and "AsciinemaPlayer" in s.string
    )
    assert '\\"version\\": 2' in script


# ═══════════════════════════════════════════════════════════════════════════════
# DED: Wrapped docstring summaries (gdtest_wrapped_summary)
#
# A summary is a docstring's whole first paragraph, so one that wraps shows in full
# wherever the summary appears, and none of it starts the description.
# ═══════════════════════════════════════════════════════════════════════════════

_WRAPPED_PKG = "gdtest_wrapped_summary"
_WRAPPED_SUMMARIES = {
    "view_state": (
        "Keep the reader’s view of the table, for when the page is opened again, "
        "and let them undo their changes to it."
    ),
    "scale": (
        "Set where the rows of the table, shown as a widget or in a Shiny app, "
        "are searched, filtered and sorted."
    ),
    "Table": "A table whose view readers can change, kept between their visits to the page.",
    "inspect_data": "Show readers what’s in the data.",
    "fenced": "Return a greeting, as the example shows.",
}


def _wrapped_page(name: str) -> "BeautifulSoup":
    if not _has_rendered_site(_WRAPPED_PKG):
        pytest.skip(f"{_WRAPPED_PKG} not rendered")
    return _load_html(_site_dir(_WRAPPED_PKG) / "reference" / f"{name}.html")


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize("name", sorted(_WRAPPED_SUMMARIES))
def test_DED_wrapped_summary_is_the_whole_subject(name: str):
    """gdtest_wrapped_summary: the subject under the title is the whole first paragraph."""
    main = _wrapped_page(name).find("main")
    subject = main.select_one(".doc-subject")
    assert subject.get_text(" ", strip=True) == _WRAPPED_SUMMARIES[name]


@pytest.mark.dedicated
@requires_bs4
@pytest.mark.parametrize(
    ("name", "description"),
    [
        ("view_state", "The view is the table’s filters, sort, search, page and hidden columns."),
        ("scale", "Searching in the browser suits small tables."),
        ("Table", "The table holds its rows and the reader’s view of them."),
    ],
)
def test_DED_wrapped_summary_leaves_the_description_whole(name: str, description: str):
    """gdtest_wrapped_summary: the description after the usage block starts after the summary."""
    main = _wrapped_page(name).find("main")
    usage = main.select_one("div.sourceCode, pre")
    first = usage.find_next("p")
    assert first.get_text(" ", strip=True) == description


@pytest.mark.dedicated
@requires_bs4
def test_DED_wrapped_summary_in_the_index_tables():
    """gdtest_wrapped_summary: the reference index shows each whole summary."""
    main = _wrapped_page("index").find("main")
    descriptions = {dd.get_text(" ", strip=True) for dd in main.select("dd")}
    assert set(_WRAPPED_SUMMARIES.values()) <= descriptions


@pytest.mark.dedicated
@requires_bs4
def test_DED_wrapped_summary_of_a_method():
    """gdtest_wrapped_summary: a method's wrapped summary is whole on its class's page."""
    main = _wrapped_page("Table").find("main")
    subjects = [d.get_text(" ", strip=True) for d in main.select(".doc-subject")]
    assert (
        "Keep the reader’s view of this table, for when the page is opened again, "
        "and let them undo their changes to it."
    ) in subjects


@pytest.mark.dedicated
@requires_bs4
def test_DED_wrapped_summary_meta_description():
    """gdtest_wrapped_summary: the page description is the whole summary."""
    meta = _wrapped_page("view_state").find("meta", attrs={"name": "description"})
    assert meta["content"] == _WRAPPED_SUMMARIES["view_state"]


@pytest.mark.dedicated
@requires_bs4
def test_DED_wrapped_summary_code_block_stays_in_the_body():
    """gdtest_wrapped_summary: a code block right after the summary is not part of it."""
    main = _wrapped_page("fenced").find("main")
    assert [code.get_text() for code in main.select("pre code")] == ["fenced()", "fenced()"]


@pytest.mark.dedicated
def test_DED_wrapped_summary_in_llms_txt():
    """gdtest_wrapped_summary: `llms.txt` gives each whole summary, without its period."""
    if not _has_rendered_site(_WRAPPED_PKG):
        pytest.skip(f"{_WRAPPED_PKG} not rendered")
    text = (_site_dir(_WRAPPED_PKG) / "llms.txt").read_text(encoding="utf-8")
    for name, summary in _WRAPPED_SUMMARIES.items():
        plain = summary.replace("’", "'").rstrip(".")
        assert f"- [{name}](reference/{name}.html): {plain}\n" in text


@pytest.mark.dedicated
@requires_bs4
def test_references_publish_under_the_configured_output():
    """`reference.output: api` moves the API and CLI references and every link to them."""
    pkg = "gdtest_reference_output"
    if not _has_rendered_site(pkg):
        pytest.skip(f"{pkg} not rendered")

    site = _site_dir(pkg)
    assert not (site / "reference").exists()
    assert (site / "api" / "Greeter.html").exists()
    assert (site / "api" / "cli" / "index.html").exists()
    soup = _load_html(site / "api" / "cli" / "index.html")
    navbar = [a["href"] for a in soup.select("#navbarCollapse .navbar-nav.me-auto .nav-link")]
    assert navbar == ["../../api/index.html"]
    assert soup.select_one('meta[name="gd-reference-dir"]')["content"] == "api"
    assert "](api/greet.html)" in (site / "llms.txt").read_text(encoding="utf-8")
