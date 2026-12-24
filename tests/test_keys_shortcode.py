from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from yaml12 import read_yaml


def _ext_dir() -> Path:
    return Path(__file__).parent.parent / "great_docs" / "assets" / "_extensions" / "keys"


def _pandoc() -> list[str]:
    """The command that runs Pandoc: Pandoc itself, or the one Quarto ships"""
    if shutil.which("pandoc"):
        return ["pandoc"]
    if shutil.which("quarto"):
        return ["quarto", "pandoc"]
    pytest.skip("pandoc not available")


def _lua_table(values: dict[str, str]) -> str:
    """A Lua table of strings"""
    entries = (
        f"[{json.dumps(k)}] = {json.dumps(v, ensure_ascii=False)}" for k, v in values.items()
    )
    return "{" + ", ".join(entries) + "}"


def _shortcode(
    tmp_path: Path, *args: str, meta: dict[str, str] | None = None, **kwargs: str
) -> str:
    """Call the keys shortcode as Quarto would, and return its HTML"""
    script = tmp_path / "call.lua"
    _ = script.write_text(
        f"""
local shortcodes = dofile({json.dumps(str(_ext_dir() / "keys.lua"))})
local args = {{{", ".join(json.dumps(a, ensure_ascii=False) for a in args)}}}
io.write(shortcodes.keys(args, {_lua_table(kwargs)}, {_lua_table(meta or {})}).text)
""",
        encoding="utf-8",
    )
    return subprocess.run(
        [*_pandoc(), "lua", str(script)], capture_output=True, text=True, check=True
    ).stdout


def _filter(tmp_path: Path, markdown: str, to: str = "html") -> str:
    """Render Markdown through the keys filter"""
    doc = tmp_path / "doc.md"
    _ = doc.write_text(markdown, encoding="utf-8")
    return subprocess.run(
        [*_pandoc(), str(doc), f"--lua-filter={_ext_dir() / 'keys-filter.lua'}", "-t", to],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def _caps(*keys: str) -> str:
    """The key caps of a combination, as the shortcode and filter write them"""
    return '<span class="gd-keys-sep">+</span>'.join(
        f'<kbd class="gd-keys">{key}</kbd>' for key in keys
    )


class TestKeysExtensionFiles:
    """Verify that the keys extension ships the required files."""

    def test_extension_yml_exists(self):
        assert (_ext_dir() / "_extension.yml").exists()

    def test_lua_filter_exists(self):
        assert (_ext_dir() / "keys.lua").exists()

    def test_extension_yml_declares_shortcode(self):
        ext_yml = _ext_dir() / "_extension.yml"
        data = read_yaml(ext_yml)
        assert "contributes" in data
        assert "shortcodes" in data["contributes"]
        assert "keys.lua" in data["contributes"]["shortcodes"]

    def test_extension_yml_declares_filter(self):
        data = read_yaml(_ext_dir() / "_extension.yml")
        assert data["contributes"]["filters"] == ["keys-filter.lua"]

    def test_extension_yml_metadata(self):
        ext_yml = _ext_dir() / "_extension.yml"
        data = read_yaml(ext_yml)
        assert data["title"] == "Keyboard Keys"
        assert data["author"] == "Great Docs"
        assert "version" in data
        assert "quarto-required" in data

    def test_lua_defines_keys_function(self):
        lua_src = (_ext_dir() / "keys.lua").read_text()
        assert '["keys"]' in lua_src
        assert "function(args, kwargs, meta)" in lua_src


class TestKeysLuaContent:
    """Verify key logic markers in the Lua source."""

    @pytest.fixture()
    def lua_src(self) -> str:
        return (_ext_dir() / "keys.lua").read_text()

    def test_has_mac_key_table(self, lua_src):
        assert "MAC_KEYS" in lua_src

    def test_has_win_key_table(self, lua_src):
        assert "WIN_KEYS" in lua_src

    def test_mac_command_symbol(self, lua_src):
        assert "⌘" in lua_src

    def test_mac_option_symbol(self, lua_src):
        assert "⌥" in lua_src

    def test_mac_shift_symbol(self, lua_src):
        assert "⇧" in lua_src

    def test_mac_control_symbol(self, lua_src):
        assert "⌃" in lua_src

    def test_renders_gd_keys_class(self, lua_src):
        assert '"gd-keys"' in lua_src

    def test_renders_gd_keys_sep_class(self, lua_src):
        assert 'class="gd-keys-sep"' in lua_src

    def test_escape_html_function(self, lua_src):
        assert "escape_html" in lua_src

    def test_handles_shortcut_kwarg(self, lua_src):
        assert 'kwarg_str(kwargs, "shortcut")' in lua_src

    def test_handles_platform_kwarg(self, lua_src):
        assert 'kwarg_str(kwargs, "platform")' in lua_src

    def test_split_shortcut_function(self, lua_src):
        assert "split_shortcut" in lua_src

    def test_translate_key_function(self, lua_src):
        assert "translate_key" in lua_src

    def test_outputs_raw_inline_html(self, lua_src):
        assert 'pandoc.RawInline("html"' in lua_src

    def test_error_comment_on_missing_key(self, lua_src):
        assert "keys shortcode error" in lua_src

    def test_has_tooltips_table(self, lua_src):
        assert "TOOLTIPS" in lua_src

    def test_title_attribute_for_symbols(self, lua_src):
        assert 'title="' in lua_src

    def test_fn_key_detection(self, lua_src):
        assert "is_fn_key" in lua_src

    def test_fn_key_class(self, lua_src):
        assert "gd-keys-fn" in lua_src


class TestKeysScssStyles:
    """Verify keys styles are present in great-docs.scss."""

    @pytest.fixture()
    def scss_src(self) -> str:
        scss_path = Path(__file__).parent.parent / "great_docs" / "assets" / "great-docs.scss"
        return scss_path.read_text()

    def test_gd_keys_class(self, scss_src):
        assert ".gd-keys" in scss_src

    def test_gd_keys_sep_class(self, scss_src):
        assert ".gd-keys-sep" in scss_src

    def test_dark_mode_keys(self, scss_src):
        assert "quarto-dark .gd-keys" in scss_src

    def test_dark_mode_sep(self, scss_src):
        assert "quarto-dark .gd-keys-sep" in scss_src

    def test_3d_border_effect(self, scss_src):
        """The keys should have a subtle 3D border-bottom effect."""
        assert "border-bottom-width: 2px" in scss_src

    def test_monospace_font(self, scss_src):
        """Keyboard keys should use a monospace font."""
        idx = scss_src.index(".gd-keys,\nmain kbd:not([class]) {")
        block = scss_src[idx : idx + 500]
        assert "monospace" in block

    def test_bare_kbd_in_pages_looks_like_keys(self, scss_src):
        """A `<kbd>` in a page shares the key caps' rules, in light and dark mode."""
        assert ".gd-keys,\nmain kbd:not([class]) {" in scss_src
        assert ':root[data-bs-theme="dark"] main kbd:not([class]) {' in scss_src

    def test_key_markup_code_has_no_code_look(self, scss_src):
        idx = scss_src.index("body code.gd-keys-combo:not(.sourceCode) {")
        block = scss_src[idx : scss_src.index("}", idx)]
        assert "background: none" in block
        assert "padding: 0" in block

    def test_fn_key_styles(self, scss_src):
        """Function keys should have smallcaps-height styling."""
        assert ".gd-keys-fn" in scss_src


class TestKeysShortcodeOutput:
    """Run the shortcode and check the key caps it writes."""

    def test_single_letter_upper_case(self, tmp_path):
        assert _shortcode(tmp_path, "s") == _caps("S")

    def test_keep_case(self, tmp_path):
        assert _shortcode(tmp_path, "s", case="keep") == _caps("s")
        assert _shortcode(tmp_path, shortcut="Ctrl+s", case="keep") == _caps("Ctrl", "s")

    def test_keys_case_setting(self, tmp_path):
        meta = {"keys-case": "keep"}
        assert _shortcode(tmp_path, "s", meta=meta) == _caps("s")
        assert _shortcode(tmp_path, shortcut="Ctrl+s", meta=meta) == _caps("Ctrl", "s")

    def test_case_upper_overrides_setting(self, tmp_path):
        assert _shortcode(tmp_path, "s", case="upper", meta={"keys-case": "keep"}) == _caps("S")

    def test_platform_with_kept_case(self, tmp_path):
        html = _shortcode(tmp_path, shortcut="Cmd+k", platform="mac", case="keep")
        assert html == (
            '<kbd class="gd-keys" title="Command">⌘</kbd>'
            '<span class="gd-keys-sep">+</span><kbd class="gd-keys">k</kbd>'
        )


class TestKeysFilter:
    """Render `Ctrl+P`{.key} through the filter."""

    def test_combination(self, tmp_path):
        assert _filter(tmp_path, "`Ctrl+Shift+P`{.key}") == (
            f'<p><code class="gd-keys-combo">{_caps("Ctrl", "Shift", "P")}</code></p>'
        )

    def test_keeps_case(self, tmp_path):
        assert _filter(tmp_path, "`s`{.key}") == (
            f'<p><code class="gd-keys-combo">{_caps("s")}</code></p>'
        )

    def test_plus_key(self, tmp_path):
        assert _filter(tmp_path, "`+`{.key}") == (
            f'<p><code class="gd-keys-combo">{_caps("+")}</code></p>'
        )
        assert _filter(tmp_path, "`Ctrl++`{.key}") == (
            f'<p><code class="gd-keys-combo">{_caps("Ctrl", "+")}</code></p>'
        )

    def test_function_key_and_symbols(self, tmp_path):
        html = _filter(tmp_path, "`F5`{.key} `↓`{.key} `<`{.key}")
        assert '<kbd class="gd-keys gd-keys-fn">F5</kbd>' in html
        assert '<kbd class="gd-keys" title="Down">↓</kbd>' in html
        assert '<kbd class="gd-keys">&lt;</kbd>' in html

    def test_other_code_unchanged(self, tmp_path):
        assert _filter(tmp_path, "`Ctrl+P` and `x`{.note}") == (
            '<p><code>Ctrl+P</code> and <code class="note">x</code></p>'
        )

    def test_other_formats_keep_the_code(self, tmp_path):
        assert _filter(tmp_path, "`Ctrl+P`{.key}", to="markdown") == "`Ctrl+P`{.key}"


class TestKeysOutputDir:
    """Verify that the extension was also copied to the output great-docs/ dir."""

    def _output_ext_dir(self) -> Path:
        return Path(__file__).parent.parent / "great-docs" / "_extensions" / "keys"

    def test_output_extension_yml_exists(self):
        d = self._output_ext_dir()
        if not d.exists():
            pytest.skip("output dir not present (gitignored, needs local build)")
        assert (d / "_extension.yml").exists()

    def test_output_lua_exists(self):
        d = self._output_ext_dir()
        if not d.exists():
            pytest.skip("output dir not present (gitignored, needs local build)")
        assert (d / "keys.lua").exists()
