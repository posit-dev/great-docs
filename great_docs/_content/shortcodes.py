"""
Quarto shortcodes in page text that Great Docs reads before Quarto renders it

A description taken from a page's source must show what the rendered page
shows. Quarto replaces `{{< var key >}}` with a value from the project's
`_variables.yml` and `{{< meta key >}}` with a value from the page's metadata.
It renders an escaped shortcode, `{{{< var key >}}}` or `{{</* var key */>}}`,
as the literal `{{< var key >}}`.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

from yaml12 import parse_yaml

if TYPE_CHECKING:
    from pathlib import Path

    from .._yaml import YamlMapping
    from ..config import Config

__all__ = ["VARIABLES_FILE", "Shortcodes"]

VARIABLES_FILE = "_variables.yml"
"""The project file of `{{< var >}}` values, which the build copies whenever it exists"""

_SHORTCODE = re.compile(
    r"\{\{\{<(?P<escaped>.*?)>\}\}\}"
    r"|\{\{</\*(?P<commented>.*?)\*/>\}\}"
    r"|(?P<lead>[ \t]*)\{\{<(?!/\*)(?P<arguments>.*?)>\}\}(?P<trail>[ \t]*)",
    re.DOTALL,
)

# A dropped shortcode takes the space before it when punctuation follows, as in `x {{< y >}}.`
_CLOSING_PUNCTUATION = frozenset(".,;:!?)]")

# Keys that `meta` cannot read; it reads the options under `format.html` instead
_PROJECT_KEYS = ("project", "website", "format")


@dataclass(frozen=True)
class Shortcodes:
    """The values that Quarto gives the `var` and `meta` shortcodes on a page"""

    variables: Mapping[Any, Any] = field(default_factory=dict[Any, Any])
    """The contents of the project's `_variables.yml`"""

    metadata: tuple[Mapping[Any, Any], ...] = ()
    """The mappings that `meta` reads, in order of precedence"""

    @classmethod
    def make(cls, project_dir: Path, quarto_config: Mapping[str, Any]) -> Shortcodes:
        """
        Read the values that Quarto gives shortcodes on every page of a project

        Parameters
        ----------
        project_dir
            The directory whose `_variables.yml` Quarto reads.
        quarto_config
            The project's Quarto configuration, whose top-level keys and
            `format.html` options are page metadata.

        Returns
        -------
        :
            The values, without any page's front matter. A missing or invalid
            `_variables.yml` gives no variables.
        """
        variables: object = None
        path = project_dir / VARIABLES_FILE
        if path.is_file():
            try:
                variables = parse_yaml(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, ValueError):
                variables = None
        return cls(
            variables=variables if isinstance(variables, Mapping) else {},
            metadata=_metadata_layers(quarto_config),
        )

    @classmethod
    def from_config(cls, project_dir: Path, config: Config) -> Shortcodes:
        """
        Read the values that Quarto will give shortcodes, before `_quarto.yml` is written

        Parameters
        ----------
        project_dir
            The directory whose `_variables.yml` Quarto reads.
        config
            Project configuration, whose `quarto.format.html` options are page
            metadata.

        Returns
        -------
        :
            The values, without any page's front matter.
        """
        return cls.make(project_dir, {"format": {"html": config.quarto_html}})

    def for_page(self, front_matter: YamlMapping) -> Shortcodes:
        """
        Add a page's front matter, which takes precedence over the project's metadata

        Parameters
        ----------
        front_matter
            The page's parsed front matter.

        Returns
        -------
        :
            The values on that page.
        """
        return Shortcodes(self.variables, (*_metadata_layers(front_matter.data), *self.metadata))

    def expand(self, markdown: str) -> str:
        """
        Replace each shortcode with the text Quarto renders for it

        Replace `var` and `meta` shortcodes whose value is text, a number or a
        boolean. Drop every other shortcode, with the space before it when
        punctuation follows. Write each escaped shortcode in the
        `{{{< ... >}}}` form.

        Parameters
        ----------
        markdown
            Page text.

        Returns
        -------
        :
            The Markdown with no shortcode left to run.
        """

        def replace(match: re.Match[str]) -> str:
            literal = match["escaped"]
            if literal is None:
                literal = match["commented"]
            if literal is not None:
                return f"{{{{{{<{literal}>}}}}}}"
            if value := self._value(match["arguments"]):
                return f"{match['lead']}{value}{match['trail']}"
            following = match.string[match.end() : match.end() + 1]
            if not following or following in _CLOSING_PUNCTUATION:
                return ""
            return " " if match["lead"] or match["trail"] else ""

        return _SHORTCODE.sub(replace, markdown)

    def _value(self, arguments: str) -> str | None:
        """
        Find the text of a `var` or `meta` shortcode

        Parameters
        ----------
        arguments
            The text between `{{<` and `>}}`.

        Returns
        -------
        :
            The text, or `None` for another shortcode or a value Quarto cannot
            show inline.
        """
        try:
            words = shlex.split(arguments)
        except ValueError:
            return None
        if len(words) < 2:
            return None
        name, key = words[0], words[1]
        if name == "var":
            sources: Sequence[Mapping[Any, Any]] = (self.variables,)
        elif name == "meta":
            sources = self.metadata
        else:
            return None
        for source in sources:
            found, value = _lookup(source, key)
            if found:
                return _inline_text(value)
        return None


def _metadata_layers(metadata: Mapping[Any, Any]) -> tuple[Mapping[Any, Any], ...]:
    """
    Split Quarto metadata into the mappings `meta` reads, in order of precedence

    Parameters
    ----------
    metadata
        A `_quarto.yml` configuration or a page's front matter.

    Returns
    -------
    :
        The `format.html` options, then the other keys.
    """
    rest = {key: value for key, value in metadata.items() if key not in _PROJECT_KEYS}
    found, html = _lookup(metadata, "format.html")
    if found and isinstance(html, Mapping):
        return cast("Mapping[Any, Any]", html), rest
    return (rest,)


def _lookup(mapping: Mapping[Any, Any], key: str) -> tuple[bool, object]:
    """
    Follow a dotted shortcode key such as `a.b` or `items.1`

    A number selects a list item counting from one, as Quarto's Lua does.

    Parameters
    ----------
    mapping
        The values to search.
    key
        The shortcode's key.

    Returns
    -------
    :
        Whether the key exists, and its value.
    """
    value: object = mapping
    for part in key.split("."):
        if isinstance(value, Mapping) and part in value:
            value = cast("Mapping[Any, object]", value)[part]
        elif isinstance(value, list) and part.isdigit():
            items = cast("list[object]", value)
            if not 1 <= int(part) <= len(items):
                return False, None
            value = items[int(part) - 1]
        else:
            return False, None
    return True, value


def _inline_text(value: object) -> str | None:
    """
    Convert a shortcode's value to the Markdown that Quarto renders for it

    Parameters
    ----------
    value
        A parsed YAML value.

    Returns
    -------
    :
        The text, empty for an empty list or a mapping, or `None` for a list of
        several items or a tagged value, which Quarto reports as invalid.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (str, int, float)):
        return str(value)
    if isinstance(value, Mapping):
        return ""
    if isinstance(value, list):
        items = cast("list[object]", value)
        if not items:
            return ""
        if len(items) == 1:
            return _inline_text(items[0])
    return None
