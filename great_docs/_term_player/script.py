"""Script processor: applies .termshow.yml edits to recordings."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .parser import Event, Recording, Theme
from .themes import resolve_theme_pair


@dataclass
class Chapter:
    """A labeled chapter/cutpoint in the recording timeline."""

    time: float
    label: str


@dataclass
class Cut:
    """A segment to remove from playback."""

    start: float
    end: float
    type: str = "jump"  # "jump", "ellipsis"


@dataclass
class Annotation:
    """A floating annotation overlay."""

    time: float
    duration: float
    text: str
    position: str = "bottom-right"
    style: str = "callout"
    width: str = "medium"


@dataclass
class SpeedSegment:
    """A speed override for a time range."""

    start: float
    end: float
    speed: float = 1.0


@dataclass
class Snippet:
    """A copyable text snippet associated with a time range."""

    time: float
    duration: float
    text: str = ""
    match: str = ""
    label: str = ""


@dataclass
class KeyPress:
    """A key shown in the keycast, below the screen."""

    time: float
    label: str


@dataclass
class HighlightTarget:
    """Targeting information for a highlight."""

    # Region-based targeting
    region: dict[str, int] | None = None  # {row, col, width, height}
    # Pattern-based targeting
    match: str | None = None
    group: int = 0
    # Line-based targeting
    lines: list[int] | None = None
    # Scroll tracking
    track_scroll: bool = False


@dataclass
class Highlight:
    """A highlighted region of the terminal with rich adornment styles.

    Styles: outline, underline, underline-wavy, background, spotlight,
    glow, box, badge-before, badge-after, bracket
    """

    time: float
    duration: float
    target: HighlightTarget
    style: str = "outline"
    color: str = "#f1fa8c"
    # Badge options (only for badge-before / badge-after)
    badge_text: str = ""
    badge_icon: str = ""
    # Animation
    fade_in: float = 0.3
    fade_out: float = 0.3
    pulse: bool = False

    # Legacy compatibility properties for region-based access
    @property
    def row(self) -> int:
        if self.target.region:
            return self.target.region.get("row", 0)
        return 0

    @property
    def col(self) -> int:
        if self.target.region:
            return self.target.region.get("col", 0)
        return 0

    @property
    def width(self) -> int:
        if self.target.region:
            return self.target.region.get("width", 10)
        return 0

    @property
    def height(self) -> int:
        if self.target.region:
            return self.target.region.get("height", 1)
        return 1


@dataclass
class Script:
    """Parsed .termshow.yml script overlay."""

    source: str = ""
    speed: float = 1.0
    theme_name: str | None = None
    # For a light/dark pair, `theme` is the light side and `dark_theme` the dark side
    theme: Theme | None = None
    dark_theme: Theme | None = None
    # Raw `settings.theme` value (name, inline mapping, or pair), kept for round-tripping
    theme_spec: str | dict[str, Any] | None = None
    font_family: str | None = None
    line_height: float | None = None
    show_cursor: bool = True
    window_chrome: str = "none"
    prompt: str | None = None
    prompt_pattern: str | None = None
    keycast: bool = False
    chapters: list[Chapter] = field(default_factory=list)
    cuts: list[Cut] = field(default_factory=list)
    annotations: list[Annotation] = field(default_factory=list)
    speed_map: list[SpeedSegment] = field(default_factory=list)
    highlights: list[Highlight] = field(default_factory=list)
    snippets: list[Snippet] = field(default_factory=list)
    keys: list[KeyPress] = field(default_factory=list)


def load_script(path: str | Path) -> Script:
    """
    Load a .termshow.yml script file

    Parameters
    ----------
    path
        Path to the YAML script file.

    Returns
    -------
    :
        Parsed script object.
    """
    from yaml12 import read_yaml

    p = Path(path)
    data = read_yaml(p)
    if not isinstance(data, dict):
        return Script()

    return _parse_script_data(data)


def _theme_name(spec: Any) -> str:
    """The name recorded in the manifest for a `settings.theme` value."""
    if isinstance(spec, str):
        return spec
    if "light" in spec:
        # A pair is named after its light side, which is the primary theme
        return _theme_name(spec["light"])
    return spec.get("base") or "custom"


def _parse_script_data(data: dict[str, Any]) -> Script:
    """Parse script data from a dictionary."""
    script = Script()

    script.source = data.get("source", "")

    # Settings
    settings = data.get("settings", {})
    if isinstance(settings, dict):
        script.speed = settings.get("speed", 1.0)
        theme_spec = settings.get("theme")
        if theme_spec is not None:
            script.theme_spec = theme_spec
            script.theme, script.dark_theme = resolve_theme_pair(theme_spec)
            script.theme_name = _theme_name(theme_spec)
        script.font_family = settings.get("font_family")
        script.line_height = settings.get("line_height")
        script.show_cursor = settings.get("show_cursor", True)
        script.window_chrome = settings.get("window_chrome", "none")
        if "prompt" in settings:
            script.prompt = str(settings["prompt"]) if settings["prompt"] is not None else None
        if "prompt_pattern" in settings:
            script.prompt_pattern = (
                str(settings["prompt_pattern"]) if settings["prompt_pattern"] is not None else None
            )
        script.keycast = bool(settings.get("keycast", False))

    # Chapters
    for ch in data.get("chapters", []):
        if isinstance(ch, dict) and "at" in ch:
            script.chapters.append(
                Chapter(
                    time=float(ch["at"]),
                    label=ch.get("label", ""),
                )
            )

    # Cuts
    for cut in data.get("cuts", []):
        if isinstance(cut, dict) and "from" in cut and "to" in cut:
            script.cuts.append(
                Cut(
                    start=float(cut["from"]),
                    end=float(cut["to"]),
                    type=cut.get("type", "jump"),
                )
            )

    # Annotations
    for ann in data.get("annotations", []):
        if isinstance(ann, dict) and "at" in ann:
            script.annotations.append(
                Annotation(
                    time=float(ann["at"]),
                    duration=float(ann.get("duration", 3.0)),
                    text=ann.get("text", ""),
                    position=ann.get("position", "bottom-right"),
                    style=ann.get("style", "callout"),
                    width=ann.get("width", "medium"),
                )
            )

    # Speed map
    for seg in data.get("speed_map", []):
        if isinstance(seg, dict) and "from" in seg and "to" in seg:
            script.speed_map.append(
                SpeedSegment(
                    start=float(seg["from"]),
                    end=float(seg["to"]),
                    speed=float(seg.get("speed", 1.0)),
                )
            )

    # Highlights
    for hl in data.get("highlights", []):
        if isinstance(hl, dict) and "at" in hl:
            target_data = hl.get("target", {})
            if not isinstance(target_data, dict):
                target_data = {}

            # Legacy format: region at top level
            if "region" in hl and "target" not in hl:
                target_data = {"region": hl["region"]}

            target = HighlightTarget(
                region=target_data.get("region"),
                match=target_data.get("match"),
                group=int(target_data.get("group", 0)),
                lines=target_data.get("lines"),
                track_scroll=bool(target_data.get("track_scroll", False)),
            )

            script.highlights.append(
                Highlight(
                    time=float(hl["at"]),
                    duration=float(hl.get("duration", 2.0)),
                    target=target,
                    style=hl.get("style", "outline"),
                    color=hl.get("color", "#f1fa8c"),
                    badge_text=hl.get("badge_text", ""),
                    badge_icon=hl.get("badge_icon", ""),
                    fade_in=float(hl.get("fade_in", 0.3)),
                    fade_out=float(hl.get("fade_out", 0.3)),
                    pulse=bool(hl.get("pulse", False)),
                )
            )

    # Snippets (copyable text associated with time ranges)
    for snip in data.get("snippets", []):
        if isinstance(snip, dict) and "at" in snip and ("text" in snip or "match" in snip):
            script.snippets.append(
                Snippet(
                    time=float(snip["at"]),
                    duration=float(snip.get("duration", 5.0)),
                    text=snip.get("text", ""),
                    match=snip.get("match", ""),
                    label=snip.get("label", ""),
                )
            )

    # Keys for the keycast, besides the ones the recording pressed
    for key in data.get("keys", []):
        if isinstance(key, dict) and "at" in key and key.get("label"):
            script.keys.append(KeyPress(time=float(key["at"]), label=str(key["label"])))

    return script


def apply_script(recording: Recording, script: Script) -> Recording:
    """
    Apply a script overlay to a recording, producing a modified recording

    This retimes every event from the recording's own timeline onto the playback timeline (see
    `playback_time()`): cut ranges are skipped, speed-map ranges are scaled, and the global speed
    multiplier is applied last. Events inside a cut are kept and moved to the cut's start, so the
    screen jumps straight to its state at the end of the cut. Keys pressed inside a cut (`k`
    events) are dropped instead, so the keycast doesn't show them all at once.

    Annotations/highlights are not applied to the recording itself —
    they go into the manifest for the player to handle at runtime.

    Parameters
    ----------
    recording
        The original recording.
    script
        The script overlay to apply.

    Returns
    -------
    :
        A new Recording with modified timing.
    """
    events = list(recording.events)

    cuts = [c for c in script.cuts if c.end > c.start]
    if cuts:
        events = [
            e for e in events if e.code != "k" or not any(c.start <= e.time < c.end for c in cuts)
        ]

    if script.cuts or script.speed_map or script.speed != 1.0:
        to_playback = playback_time(script)
        events = [Event(time=to_playback(e.time), code=e.code, data=e.data) for e in events]

    # Build new recording
    new_rec = Recording(
        version=recording.version,
        format=recording.format,
        term=recording.term,
        title=recording.title,
        timestamp=recording.timestamp,
        events=events,
    )

    return new_rec


def playback_time(script: Script) -> Callable[[float], float]:
    """
    Build a function that maps a recording time to a playback time

    `cuts` and `speed_map` both refer to the recording's own timeline. Each stretch of that
    timeline plays at one rate: not at all inside a cut, at `1 / speed` inside a speed segment,
    and in real time elsewhere. A cut wins over a speed segment that overlaps it, and where speed
    segments overlap, the one that starts first applies. The global `speed` setting then divides
    the result.

    Parameters
    ----------
    script
        The script whose cuts, speed map, and speed are applied.

    Returns
    -------
    :
        A non-decreasing function from recording time to playback time. Every time inside a cut
        maps to the playback time of the cut's start.
    """
    cuts = [c for c in script.cuts if c.end > c.start]
    segments = sorted(
        (s for s in script.speed_map if s.end > s.start and s.speed > 0),
        key=lambda s: s.start,
    )
    global_speed = script.speed if script.speed > 0 else 1.0

    bounds = sorted(
        {0.0}
        | {max(0.0, t) for c in cuts for t in (c.start, c.end)}
        | {max(0.0, t) for s in segments for t in (s.start, s.end)}
    )

    def rate_at(t: float) -> float:
        if any(c.start <= t < c.end for c in cuts):
            return 0.0
        for seg in segments:
            if seg.start <= t < seg.end:
                return 1.0 / seg.speed
        return 1.0

    # The rate is constant between neighboring bounds; record it, and the playback time reached
    # at each bound, so a lookup is one bisect.
    rates = [rate_at((a + b) / 2) for a, b in zip(bounds, bounds[1:])] + [1.0]
    starts = [0.0]
    for (a, b), rate in zip(zip(bounds, bounds[1:]), rates):
        starts.append(starts[-1] + (b - a) * rate)

    def to_playback(t: float) -> float:
        if t <= 0:
            return 0.0
        i = bisect_right(bounds, t) - 1
        return (starts[i] + (t - bounds[i]) * rates[i]) / global_speed

    return to_playback
