"""Keys: the keycast below the screen, and keys and code written in text.

The keycast shows the keys a recording presses as keycaps, for a moment after each press. A key
pressed again straight away adds to its chip (`↓ ×3`) instead of adding a chip. The player,
screenshots, and videos draw it the same way, from the manifest's `keys`.

Chapter labels and annotations can mark up code as `` `ls -l` `` and keys as `` `Ctrl+P`{.key} ``,
as Quarto pages do. The player draws the keys as keycaps; screenshots and captions show the
text without the backticks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .script import KeyPress

# How long a chip shows after its last press, and how many show at once
KEY_LINGER = 1.5
KEY_MOST = 4
# Chips fade in quickly, and out more slowly
KEY_FADE_IN = 0.1
KEY_FADE_OUT = 0.3

_KEY_CLASS = "{.key}"


@dataclass
class Chip:
    """One chip of the keycast: a key, how many times it was pressed, and its opacity."""

    label: str
    count: int
    opacity: float


def key_caps(label: str) -> list[str]:
    """
    The keys of a key's label, one per keycap

    `Ctrl+Shift+P` is Ctrl, Shift, and P, and a `+` with nothing before it is the plus key itself
    (`Ctrl++` is Ctrl and +). A label with a space in it, like a note about the keys, is one
    keycap.
    """
    if re.search(r"\s", label.strip()):
        return [label]
    keys, rest = [], label
    while rest:
        key, plus, after = rest.partition("+")
        if not plus:
            key, after = rest, ""
        elif not key:
            key = "+"
        keys.append(key)
        rest = after
    return keys


def visible_keys(
    keys: list[KeyPress],
    time: float,
    *,
    linger: float = KEY_LINGER,
    most: int = KEY_MOST,
    fade: bool = True,
) -> list[Chip]:
    """
    The keycast's chips at a playback time, oldest first

    Parameters
    ----------
    keys
        The keys, in time order.
    time
        The playback time.
    linger
        How long a chip shows after its last press.
    most
        The most chips to show; the oldest go first.
    fade
        Fade the chips in and out. Without it, a chip showing is fully opaque.
    """
    groups: list[list] = []  # [label, count, first press, last press]
    for key in keys:
        if key.time > time + 1e-9:
            break
        last = groups[-1] if groups else None
        if last and last[0] == key.label and key.time - last[3] <= linger:
            last[1] += 1
            last[3] = key.time
        else:
            groups.append([key.label, 1, key.time, key.time])
    chips = []
    for label, count, first, last in groups:
        if time - last >= linger - 1e-9:
            continue
        opacity = 1.0
        if fade:
            elapsed, length = time - first, last + linger - first
            opacity = max(0.0, min(1.0, elapsed / KEY_FADE_IN, (length - elapsed) / KEY_FADE_OUT))
        chips.append(Chip(label, count, opacity))
    return chips[-most:]


def key_times(keys: list[KeyPress], *, linger: float = KEY_LINGER) -> list[float]:
    """The times the keycast changes: as each key is pressed, and as each chip goes."""
    return sorted({t for key in keys for t in (key.time, key.time + linger)})


def inline_parts(text: str) -> list[tuple[str, str]]:
    """
    Split text into its plain text, code, and keys

    Returns
    -------
    :
        `("text", ...)`, `("code", ...)`, and `("key", ...)` parts, in order. `` `ls` `` is code
        and `` `Ctrl+P`{.key} `` a key; `` \\` `` is a backtick that doesn't start code, and a
        backtick with no partner is itself.
    """
    # The player's `inlineParts()` reads text the same way
    parts: list[tuple[str, str]] = []
    plain = ""
    i, n = 0, len(text)
    while i < n:
        if text.startswith("\\`", i):
            plain += "`"
            i += 2
            continue
        if text[i] != "`":
            plain += text[i]
            i += 1
            continue
        # A run of backticks opens code, and the next run as long closes it (on the same line)
        start = i
        while i < n and text[i] == "`":
            i += 1
        fence = i - start
        close = None
        k = i
        while k < n and text[k] != "\n":
            if text[k] != "`":
                k += 1
                continue
            end = k
            while end < n and text[end] == "`":
                end += 1
            if end - k == fence:
                close = k
                break
            k = end
        if close is None or close == i:
            plain += text[start:i]
            continue
        code = text[i:close]
        # As in Markdown, a space each side lets code start or end with a backtick
        if len(code) > 2 and code[0] == code[-1] == " " and code.strip():
            code = code[1:-1]
        i = close + fence
        key = text.startswith(_KEY_CLASS, i)
        if key:
            i += len(_KEY_CLASS)
        if plain:
            parts.append(("text", plain))
            plain = ""
        parts.append(("key" if key else "code", code))
    if plain:
        parts.append(("text", plain))
    return parts


def plain_text(text: str) -> str:
    """Text without its markup: `` `Ctrl+P`{.key} `` becomes `Ctrl+P`."""
    return "".join(value for _, value in inline_parts(text))


def code_span(text: str) -> str:
    """Text as Markdown code, fenced with enough backticks to hold the ones in it."""
    runs = [len(run) for run in re.findall(r"`+", text)]
    fence = "`" * (max(runs, default=0) + 1)
    edges = text.startswith("`") or text.endswith("`")
    pad = " " if edges or (text.startswith(" ") and text.endswith(" ") and text.strip()) else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def keys_sentence(labels: list[str]) -> str:
    """The keys pressed, as a sentence: Presses `Ctrl+P`, `↓` (3 times), `Enter`."""
    groups: list[list] = []
    for label in labels:
        if groups and groups[-1][0] == label:
            groups[-1][1] += 1
        else:
            groups.append([label, 1])
    words = [code_span(label) + (f" ({n} times)" if n > 1 else "") for label, n in groups]
    return "Presses " + ", ".join(words) + "."
