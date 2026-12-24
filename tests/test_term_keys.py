"""Tests for the keycast, and for code and keys written in text (`_term_player.keys`)."""

from __future__ import annotations

import pytest

from great_docs._term_player.keys import (
    KEY_LINGER,
    code_span,
    inline_parts,
    key_caps,
    key_times,
    keys_sentence,
    plain_text,
    visible_keys,
)
from great_docs._term_player.script import KeyPress


def _keys(*pairs) -> list[KeyPress]:
    return [KeyPress(time=t, label=label) for t, label in pairs]


def _shown(keys: list[KeyPress], time: float, **kwargs) -> list[tuple[str, int]]:
    return [(c.label, c.count) for c in visible_keys(keys, time, **kwargs)]


class TestKeyCaps:
    @pytest.mark.parametrize(
        ("label", "caps"),
        [
            ("q", ["q"]),
            ("Ctrl+P", ["Ctrl", "P"]),
            ("Ctrl+Shift+P", ["Ctrl", "Shift", "P"]),
            ("+", ["+"]),
            ("Ctrl++", ["Ctrl", "+"]),
            ("Ctrl+", ["Ctrl"]),
            ("Alt+↓", ["Alt", "↓"]),
            # A note about the keys is one keycap
            ("Then Enter", ["Then Enter"]),
        ],
    )
    def test_caps(self, label: str, caps: list[str]):
        assert key_caps(label) == caps


class TestVisibleKeys:
    def test_shows_for_a_while(self):
        keys = _keys((1.0, "q"))
        assert _shown(keys, 0.99) == []
        assert _shown(keys, 1.0) == [("q", 1)]
        assert _shown(keys, 1.0 + KEY_LINGER - 0.01) == [("q", 1)]
        assert _shown(keys, 1.0 + KEY_LINGER) == []

    def test_repeats_add_to_the_chip(self):
        keys = _keys((1.0, "↓"), (1.2, "↓"), (1.4, "↓"), (1.5, "Enter"), (1.6, "↓"))
        assert _shown(keys, 1.3) == [("↓", 2)]
        assert _shown(keys, 1.65) == [("↓", 3), ("Enter", 1), ("↓", 1)]
        # The chip stays for a while after its last press
        assert _shown(keys, 2.6) == [("↓", 3), ("Enter", 1), ("↓", 1)]
        assert _shown(keys, 2.95) == [("Enter", 1), ("↓", 1)]

    def test_a_repeat_after_the_chip_has_gone_is_a_new_chip(self):
        keys = _keys((1.0, "↓"), (3.0, "↓"))
        assert _shown(keys, 3.1) == [("↓", 1)]

    def test_the_oldest_go_first(self):
        keys = _keys(*((1 + i / 10, label) for i, label in enumerate("abcdef")))
        assert _shown(keys, 1.55) == [("c", 1), ("d", 1), ("e", 1), ("f", 1)]
        assert _shown(keys, 1.55, most=2) == [("e", 1), ("f", 1)]

    def test_linger(self):
        keys = _keys((1.0, "q"))
        assert _shown(keys, 1.4, linger=0.5) == [("q", 1)]
        assert _shown(keys, 1.5, linger=0.5) == []

    def test_fades(self):
        keys = _keys((1.0, "q"))
        opacity = [c.opacity for t in (1.05, 1.5, 2.35) for c in visible_keys(keys, t)]
        assert opacity == [pytest.approx(0.5), 1.0, pytest.approx(0.5)]

    def test_no_fade(self):
        # As screenshots draw them
        keys = _keys((1.0, "q"))
        assert [c.opacity for c in visible_keys(keys, 1.01, fade=False)] == [1.0]

    def test_times(self):
        keys = _keys((1.0, "a"), (1.2, "b"), (2.5, "c"))
        assert key_times(keys) == pytest.approx([1.0, 1.2, 2.5, 2.7, 4.0])
        assert key_times([]) == []


class TestInlineParts:
    @pytest.mark.parametrize(
        ("text", "parts"),
        [
            ("plain", [("text", "plain")]),
            ("Run `ls -l` now", [("text", "Run "), ("code", "ls -l"), ("text", " now")]),
            (
                "Press `Ctrl+P`{.key}, then `q`{.key}",
                [("text", "Press "), ("key", "Ctrl+P"), ("text", ", then "), ("key", "q")],
            ),
            ("`` a`b ``", [("code", "a`b")]),
            ("`  `", [("code", "  ")]),
            ("a \\`b\\` c", [("text", "a `b` c")]),
            ("one ` backtick", [("text", "one ` backtick")]),
            ("``open`", [("text", "``open`")]),
            ("line `one\ntwo`", [("text", "line `one\ntwo`")]),
            ("`x`{.note}", [("code", "x"), ("text", "{.note}")]),
            ("", []),
        ],
    )
    def test_parts(self, text: str, parts: list[tuple[str, str]]):
        assert inline_parts(text) == parts

    def test_plain_text(self):
        assert plain_text("Press `Ctrl+P`{.key} to run `ls`") == "Press Ctrl+P to run ls"


class TestMarkdown:
    @pytest.mark.parametrize(
        ("text", "span"),
        [
            ("ls", "`ls`"),
            ("a`b", "``a`b``"),
            ("`x", "`` `x ``"),
            ("a``b", "```a``b```"),
            (" a ", "`  a  `"),
        ],
    )
    def test_code_span(self, text: str, span: str):
        assert code_span(text) == span

    def test_keys_sentence(self):
        labels = ["Ctrl+P", "↓", "↓", "↓", "Enter", "↓"]
        assert keys_sentence(labels) == "Presses `Ctrl+P`, `↓` (3 times), `Enter`, `↓`."
