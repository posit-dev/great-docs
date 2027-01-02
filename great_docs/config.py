"""
great-docs configuration.

`great-docs.default.yml` is the single source of truth for every default; this
module reads a user's merged config and exposes it as typed properties.

Contract for adding an option — keep the single source intact:

- Declare the option and its default in `great-docs.default.yml`, never here.
  This module holds no default values.
- Read through `config["dot.path"]`. The lookup is strict: a key absent from
  the merged config raises `KeyError`. A user's bare `key:` (null) over a
  dict-valued option therefore means "not specified" and keeps the defaults,
  so such a read still resolves; see `Config._NULL_DISABLES` for the few
  options a null switches off instead.
- Default to a typed empty container (`[]`, `{}`) rather than `null`, unless the
  option is an optional scalar, a genuine tri-state, or a single optional record.
- For an option whose value is a dict of sub-fields, declare those sub-fields
  live in the YAML and expand any scalar/bool shorthand to that dict at load.
  Accessors must not supply sub-field defaults.
- A property is the typed view of an option: a thin one returns `self["key"]`;
  a richer one may coerce shape or derive from other options, but adds no
  default value.
"""

from __future__ import annotations

import copy
import io
import re
import warnings
from importlib import resources
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, cast
from urllib.parse import urlsplit

from yaml12 import read_yaml

from ._config_compat import normalise_member_placement
from ._content.naming import DEFAULT_USER_GUIDE_OUTPUT
from ._yaml import YamlMapping

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any, TypeAlias

    ConfigDict: TypeAlias = dict[str, Any]
    """A mapping of configuration keys to values of unchecked type"""


def _load_default_config() -> ConfigDict:
    """
    Load the packaged default configuration

    Returns
    -------
    :
        The parsed contents of `great-docs.default.yml`, i.e. every config
        field at its default value.
    """
    text = (
        resources.files("great_docs")
        .joinpath("assets", "great-docs.default.yml")
        .read_text(encoding="utf-8")
    )
    return cast("ConfigDict", read_yaml(io.StringIO(text)))


DEFAULT_CONFIG: ConfigDict = _load_default_config()

# great-docs-owned keys that older configs placed under `site`. They are
# top-level keys now; any found under `site` at load are lifted out so that
# only Quarto settings reach `quarto.format.html`.
LEGACY_SITE_KEYS: tuple[str, ...] = (
    "show_dates",
    "show_author",
    "show_security",
)

# Docstring formats the API reference renderer can parse.
_PARSERS: tuple[str, ...] = ("numpy", "google", "sphinx")

# The list form of `reference` has nowhere to declare `output`, so its default lives here.
_DEFAULT_REFERENCE_OUTPUT = "reference"

# A directory name visible to Quarto and safe to use in a URL.
_REFERENCE_OUTPUT_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]*")
_CONTENT_OUTPUT_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_ -]*")


class ConfigError(ValueError):
    """A configuration value that great-docs cannot build with"""


def read_user_settings(path: Path, *, report: Callable[[str], None]) -> ConfigDict:
    """Read authored settings and report unreadable or non-mapping configuration"""
    try:
        with open(path, encoding="utf-8-sig") as file:
            value = read_yaml(file)
    except FileNotFoundError:
        return {}
    except ValueError as error:
        report(f"Warning: Error parsing great-docs.yml: {error}")
        return {}
    except OSError as error:
        report(f"Warning: Could not read great-docs.yml: {error}")
        return {}

    if isinstance(value, dict):
        return cast("ConfigDict", value)
    if value is not None:
        report(
            "Warning: great-docs.yml must be a mapping of options; "
            f"got {type(value).__name__}. Using defaults."
        )
    return {}


class Config:
    """
    Configuration manager for Great Docs.

    Loads configuration from great-docs.yml and provides access to settings
    with sensible defaults.
    """

    def __init__(
        self,
        project_root: Path,
        *,
        config_path: Path | None = None,
        cache_dir: Path | None = None,
    ):
        """
        Initialise configuration from `great-docs.yml`

        Parameters
        ----------
        project_root
            Package root used for repository-scoped caches.
        config_path
            Configuration file to load. Defaults to `great-docs.yml` at the
            package root.
        cache_dir
            Persistent cache location. Defaults to `.great-docs-cache` under
            `project_root` when no resolved `Layout` supplies one.
        """
        self.project_root = project_root
        self.config_path = (
            config_path if config_path is not None else project_root / "great-docs.yml"
        )
        self.cache_dir = cache_dir if cache_dir is not None else project_root / ".great-docs-cache"
        self._config = self._load_config()

    def _load_config(self) -> ConfigDict:
        """
        Load configuration from great-docs.yml

        Returns
        -------
        :
            The loaded configuration merged with defaults.
        """
        config = copy.deepcopy(DEFAULT_CONFIG)
        self._user_config = read_user_settings(self.config_path, report=print)

        normalised = normalise_member_placement(
            self._user_config,
            default_limit=cast("int", DEFAULT_CONFIG["max_members_on_same_page"]),
        )
        config = self._merge(config, self._normalize_legacy_keys(normalised, self.config_path))
        same_page = config["members_on_same_page"]
        if same_page is not None and not isinstance(same_page, bool):
            raise ConfigError(
                f"{self.config_path}: members_on_same_page: {same_page!r} "
                "must be true, false or null."
            )
        maximum = config["max_members_on_same_page"]
        if isinstance(maximum, bool) or not isinstance(maximum, int) or maximum < 0:
            raise ConfigError(
                f"{self.config_path}: max_members_on_same_page: {maximum!r} "
                "must be a non-negative integer."
            )
        reference: object = config["reference"]
        self._validate_reference_packages(reference)
        if isinstance(reference, dict):
            options = cast("ConfigDict", reference)
            for key in ("show_bases", "type_links", "sidebar", "include_empty"):
                if key in options and not isinstance(options[key], bool):
                    raise ConfigError(f"{self.config_path}: reference.{key} must be true or false.")
            self._validate_reference_output(options.get("output"), self.config_path)

        self._validate_content_paths(config)
        config = self._normalize_shorthands(config)
        self._validate_repository(config)
        extension = config["api_reference_extension"]
        if extension is not None and (
            not isinstance(extension, str)
            or not extension.strip()
            or Path(extension).suffix != ".py"
        ):
            raise ConfigError(
                f"{self.config_path}: api_reference_extension must be a non-empty .py path or null."
            )
        config["parser"] = self._validate_parser(config["parser"], self.config_path)
        config["webmcp"] = self._validate_webmcp(config["webmcp"], self.config_path)
        config["site_root"] = self._validate_site_root(config["site_root"], self.config_path)
        self._validate_llms_txt(config["llms_txt"], self.config_path)
        self._validate_quarto(config["quarto"], self.config_path)
        if config["breadcrumbs"] is not None and not isinstance(config["breadcrumbs"], bool):
            raise ConfigError(
                f"{self.config_path}: breadcrumbs: {config['breadcrumbs']!r} "
                "must be true, false or null."
            )
        return config

    def _validate_reference_packages(self, reference: object) -> None:
        """Require dotted Python names or null for reference package scopes"""

        def validate(options: ConfigDict, key: str) -> None:
            if (package := options.get("package")) is None:
                return
            if not isinstance(package, str) or not all(
                part.isidentifier() for part in package.split(".")
            ):
                raise ConfigError(
                    f"{self.config_path}: {key}.package must be a dotted Python name or null."
                )

        sections = reference
        if isinstance(reference, dict):
            options = cast("ConfigDict", reference)
            validate(options, "reference")
            sections = options.get("sections")
        if not isinstance(sections, list):
            return

        for index, section in enumerate(cast("list[object]", sections), 1):
            if not isinstance(section, dict):
                continue
            section_options = cast("ConfigDict", section)
            label = f"reference section {index}"
            validate(section_options, label)
            contents = section_options.get("contents")
            if not isinstance(contents, list):
                continue
            for entry in cast("list[object]", contents):
                if isinstance(entry, dict):
                    entry_options = cast("ConfigDict", entry)
                    validate(entry_options, f"{label}, entry {entry_options.get('name')!r}")

    def _validate_repository(self, config: ConfigDict) -> None:
        """
        Validate repository settings while allowing URLs on unknown hosts

        Parameters
        ----------
        config
            The merged repository URL, provider and instance settings.

        Raises
        ------
        ConfigError
            If a setting has the wrong type or the settings contradict one another.
        """
        from ._project.repository import Repository

        for key in ("repo", "repo_provider", "repo_base_url"):
            value = config[key]
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ConfigError(f"{self.config_path}: {key} must be a non-empty string or null.")
        try:
            repository = Repository.parse(
                config["repo"], provider=config["repo_provider"], base_url=config["repo_base_url"]
            )
            if config["repo"] and repository is None:
                value = cast("str", config["repo"])
                if "://" not in value:
                    if ":" not in value:
                        raise ValueError("repo must be a web or SSH repository URL.")
                    value = "ssh://" + value.replace(":", "/", 1)
                address = urlsplit(value)
                address.port
                if (
                    config["repo_provider"] is not None
                    or config["repo_base_url"] is not None
                    or address.hostname in ("github.com", "gitlab.com")
                    or address.scheme not in ("http", "https", "ssh")
                    or not address.hostname
                ):
                    raise ValueError("repo must identify a repository with a namespace and name.")
        except ValueError as error:
            raise ConfigError(f"{self.config_path}: {error}") from error

    @staticmethod
    def _validate_parser(value: object, config_path: Path) -> str:
        """
        Check that `parser` names a supported docstring format

        Parameters
        ----------
        value
            The merged `parser` value. An empty `parser:` (null) names no format
            and is rejected like any other unknown value.
        config_path
            The configuration file, named in the error.

        Returns
        -------
        :
            The parser name.

        Raises
        ------
        ConfigError
            If `value` is not one of `numpy`, `google` or `sphinx`.
        """
        if value not in _PARSERS:
            raise ConfigError(
                f"{config_path}: parser: {value!r} is not one of {', '.join(_PARSERS)}."
            )
        return cast("str", value)

    @staticmethod
    def _validate_quarto(value: object, config_path: Path) -> None:
        """
        Check that `quarto` holds only the `_quarto.yml` paths Great Docs can merge

        Parameters
        ----------
        value
            The merged `quarto` value.
        config_path
            The configuration file, named in the error.

        Returns
        -------
        :

        Raises
        ------
        ConfigError
            If a path is unsupported, a value has the wrong shape, or a sidebar id
            starts with the prefix reserved for shared sidebars.
        """
        from ._website.navigation.shared_sidebar import FULL_PREFIX

        if not isinstance(value, dict):
            raise ConfigError(f"{config_path}: quarto: {value!r} must be a mapping.")
        supported = (
            "Only `quarto.format.html`, `quarto.website`, "
            "`quarto.project.render` (exclusions only), `quarto.project.post-render` and "
            "`quarto.project.execute-dir` are supported."
        )
        for key in cast("ConfigDict", value):
            if key not in ("format", "website", "project"):
                raise ConfigError(f"{config_path}: quarto.{key} is not supported. {supported}")
        project = cast("ConfigDict", value)["project"]
        if not isinstance(project, dict):
            raise ConfigError(f"{config_path}: quarto.project: {project!r} must be a mapping.")
        for key in cast("ConfigDict", project):
            if key not in ("render", "post-render", "execute-dir"):
                raise ConfigError(
                    f"{config_path}: quarto.project.{key} is not supported. {supported}"
                )
        render = cast("ConfigDict", project)["render"]
        if not isinstance(render, list) or not all(
            isinstance(pattern, str)
            and pattern.startswith("!")
            and pattern[1:].strip()
            and not pattern.startswith("!!")
            for pattern in cast("list[object]", render)
        ):
            raise ConfigError(
                f"{config_path}: quarto.project.render must be a list of quoted "
                'exclusion patterns such as "!guide/downloads/".'
            )
        scripts = cast("ConfigDict", project)["post-render"]
        paths = cast("list[object]", scripts) if isinstance(scripts, list) else [scripts]
        if not all(isinstance(path, str) and path.strip() for path in paths):
            raise ConfigError(
                f"{config_path}: quarto.project.post-render must be a non-empty script path "
                "or a list of non-empty script paths."
            )
        execute_dir = cast("ConfigDict", project)["execute-dir"]
        if execute_dir not in (None, "file", "project"):
            raise ConfigError(
                f"{config_path}: quarto.project.execute-dir must be `file`, "
                f"`project` or null. Got {execute_dir!r}."
            )
        formats = cast("ConfigDict", value)["format"]
        if not isinstance(formats, dict):
            raise ConfigError(f"{config_path}: quarto.format: {formats!r} must be a mapping.")
        for key in cast("ConfigDict", formats):
            if key != "html":
                raise ConfigError(
                    f"{config_path}: quarto.format.{key} is not supported. {supported}"
                )
        html = cast("ConfigDict", formats)["html"]
        if not isinstance(html, dict):
            raise ConfigError(f"{config_path}: quarto.format.html: {html!r} must be a mapping.")
        website = cast("ConfigDict", value)["website"]
        if not isinstance(website, dict):
            raise ConfigError(f"{config_path}: quarto.website: {website!r} must be a mapping.")
        website = cast("ConfigDict", website)
        if "bread-crumbs" in website:
            raise ConfigError(
                f"{config_path}: quarto.website.bread-crumbs is not supported. "
                "Use the top-level `breadcrumbs` setting."
            )

        navbar = website.get("navbar")
        if navbar is not None and not isinstance(navbar, dict):
            raise ConfigError(
                f"{config_path}: quarto.website.navbar: {navbar!r} must be a mapping or null."
            )
        footer = website.get("page-footer")
        if footer is not None and not isinstance(footer, (str, dict)):
            raise ConfigError(
                f"{config_path}: quarto.website.page-footer: {footer!r} must be text, "
                "a mapping or null."
            )
        sidebars = website.get("sidebar")
        if sidebars is None:
            return
        entries = cast("list[object]", sidebars if isinstance(sidebars, list) else [sidebars])
        for sidebar in entries:
            if not isinstance(sidebar, dict):
                raise ConfigError(
                    f"{config_path}: quarto.website.sidebar: {sidebar!r} must be a mapping."
                )
            sidebar_id = cast("ConfigDict", sidebar).get("id")
            if isinstance(sidebar_id, str) and sidebar_id.startswith(FULL_PREFIX):
                raise ConfigError(
                    f"{config_path}: quarto.website.sidebar: the id {sidebar_id!r} starts with "
                    f"{FULL_PREFIX!r}, which Great Docs reserves for its own sidebars."
                )

    def _validate_content_paths(self, config: ConfigDict) -> None:
        """Validate the configured paths of guides and sections"""
        guide = config["user_guide"]
        if isinstance(guide, dict):
            options = cast("ConfigDict", guide)
            self._validate_content_output(options.get("output"), "user_guide.output")
            if options.get("dir") is not None and not isinstance(options["dir"], str):
                raise ConfigError(f"{self.config_path}: user_guide.dir must be a directory path.")
            if options.get("sections") is not None and not isinstance(options["sections"], list):
                raise ConfigError(f"{self.config_path}: user_guide.sections must be a list.")
        entries = config["sections"]
        if isinstance(entries, list):
            for index, entry in enumerate(cast("list[object]", entries), start=1):
                if not isinstance(entry, dict):
                    continue
                section = cast("ConfigDict", entry)
                key = f"sections[{index}]"
                self._validate_content_output(section.get("output"), f"{key}.output")
                if "keep_numeric_prefixes" in section and not isinstance(
                    section["keep_numeric_prefixes"], bool
                ):
                    raise ConfigError(
                        f"{self.config_path}: {key}.keep_numeric_prefixes must be true or false."
                    )

    def _validate_content_output(self, value: object, key: str) -> None:
        """Require a relative path Quarto can discover through its render globs"""
        if value is None:
            return
        if not isinstance(value, str) or not all(
            _CONTENT_OUTPUT_SEGMENT.fullmatch(part) and part == part.rstrip()
            for part in value.split("/")
        ):
            raise ConfigError(
                f"{self.config_path}: {key}: {value!r} must be a relative directory path. "
                "Each directory name must start with a letter or digit and may contain "
                "letters, digits, hyphens, underscores and internal spaces."
            )

    @staticmethod
    def _validate_reference_output(value: object, config_path: Path) -> None:
        """
        Validate the relative path for the published reference

        Parameters
        ----------
        value
            The `output` value of the mapping form of `reference`. An absent or empty
            `output:` (null) selects the default directory.
        config_path
            The configuration file, named in the error.

        Returns
        -------
        :

        Raises
        ------
        ConfigError
            If `value` is neither null nor a relative path whose directory names
            each start with a letter, digit or underscore and contain only letters,
            digits, hyphens and underscores.
        """
        if value is None:
            return
        if not isinstance(value, str) or not all(
            _REFERENCE_OUTPUT_SEGMENT.fullmatch(part) for part in value.split("/")
        ):
            raise ConfigError(
                f"{config_path}: reference.output: {value!r} must be a relative directory path. "
                "Each directory name must start with a letter, digit or underscore and "
                "contain only letters, digits, hyphens and underscores."
            )

    @staticmethod
    def _validate_webmcp(value: object, config_path: Path) -> ConfigDict:
        """
        Check the `webmcp` lists, and warn about tool names it doesn't know

        An empty list key (`exclude_tools:` with nothing under it) reads as an empty list.
        An unknown name in `exclude_tools` is only a warning, so a tool renamed in a later
        release doesn't break the build.

        Parameters
        ----------
        value
            The merged `webmcp` value, after shorthand expansion.
        config_path
            The configuration file, named in the errors.

        Returns
        -------
        :
            The `webmcp` mapping, with empty list keys read as empty lists.

        Raises
        ------
        ConfigError
            If `webmcp` is not a mapping, `exclude_tools` is not a list of strings, or
            `origin_trials` is not a list of non-empty strings.
        """
        from ._website.ai_agents.webmcp_tools import TOOL_NAMES

        if not isinstance(value, dict):
            raise ConfigError(f"{config_path}: webmcp: {value!r} must be a mapping, true or false.")
        webmcp = cast("ConfigDict", value)
        for key in ("exclude_tools", "origin_trials"):
            if webmcp[key] is None:
                webmcp[key] = []

        exclude = webmcp["exclude_tools"]
        if not isinstance(exclude, list) or not all(
            isinstance(name, str) for name in cast("list[object]", exclude)
        ):
            raise ConfigError(
                f"{config_path}: webmcp.exclude_tools: {exclude!r} must be a list of tool "
                "names, such as [set_theme]."
            )
        unknown = [name for name in cast("list[str]", exclude) if name not in TOOL_NAMES]
        if unknown:
            print(
                f"Warning: webmcp.exclude_tools names unknown tools: {', '.join(unknown)}. "
                f"Known tools: {', '.join(sorted(TOOL_NAMES))}."
            )

        tokens = webmcp["origin_trials"]
        if not isinstance(tokens, list) or not all(
            isinstance(token, str) and token.strip() for token in cast("list[object]", tokens)
        ):
            raise ConfigError(
                f"{config_path}: webmcp.origin_trials: {tokens!r} must be a list of "
                "origin-trial tokens (non-empty strings)."
            )
        return webmcp

    @staticmethod
    def _validate_site_root(value: object, config_path: Path) -> ConfigDict:
        """
        Check that `site_root` names pages and files beside the configuration

        Empty `files:` and `build_files:` read as empty lists.

        Parameters
        ----------
        value
            The merged `site_root` value.
        config_path
            The configuration file, named in the errors.

        Returns
        -------
        :
            The `site_root` mapping.

        Raises
        ------
        ConfigError
            If `site_root` is not a mapping, `pages` is not null, false or a list of file
            names, or a file setting contains paths outside the configuration directory.
        """
        if not isinstance(value, dict):
            raise ConfigError(f"{config_path}: site_root: {value!r} must be a mapping.")
        site_root = cast("ConfigDict", value)

        pages = site_root.get("pages")
        if pages is not None and pages is not False:
            if not isinstance(pages, list) or not all(
                isinstance(name, str) and name and "/" not in name and "\\" not in name
                for name in cast("list[object]", pages)
            ):
                raise ConfigError(
                    f"{config_path}: site_root.pages: {pages!r} must be null, false or a list "
                    "of page names or globs beside the configuration, such as [overview.qmd]."
                )

        for key in ("files", "build_files"):
            files = site_root.get(key)
            if files is None:
                files = site_root[key] = []
            if not isinstance(files, list) or not all(
                isinstance(name, str) and name for name in cast("list[object]", files)
            ):
                raise ConfigError(
                    f"{config_path}: site_root.{key}: {files!r} must be a list of file names or "
                    "globs, such as [CNAME, api.json]."
                )
            for name in cast("list[str]", files):
                path = PurePosixPath(name.replace("\\", "/"))
                if path.is_absolute() or ".." in path.parts or PureWindowsPath(name).drive:
                    raise ConfigError(
                        f"{config_path}: site_root.{key}: {name!r} must be a path relative to "
                        "the configuration, without `..`."
                    )
        return site_root

    @staticmethod
    def _validate_llms_txt(value: object, config_path: Path) -> None:
        """
        Check that `llms_txt` is a switch and two optional file paths

        Parameters
        ----------
        value
            The merged `llms_txt` value.
        config_path
            The configuration file, named in the errors.

        Raises
        ------
        ConfigError
            If `llms_txt` is not a mapping, `enabled` is not a boolean, or `index` or
            `full` is neither null nor a non-empty path.
        """
        if not isinstance(value, dict):
            raise ConfigError(
                f"{config_path}: llms_txt: {value!r} must be a mapping, such as "
                "{enabled: false} or {index: llms.txt}."
            )
        llms_txt = cast("ConfigDict", value)
        if not isinstance(llms_txt["enabled"], bool):
            raise ConfigError(
                f"{config_path}: llms_txt.enabled: {llms_txt['enabled']!r} must be true or false."
            )
        for key in ("index", "full"):
            path = llms_txt[key]
            if path is not None and (not isinstance(path, str) or not path.strip()):
                raise ConfigError(
                    f"{config_path}: llms_txt.{key}: {path!r} must be null or a path relative "
                    "to the configuration."
                )

    @staticmethod
    def _normalize_legacy_keys(user_config: ConfigDict, config_path: Path) -> ConfigDict:
        """
        Rewrite legacy spellings in a user configuration to their current keys

        `github_style` becomes `repo_style`. `site`, the deprecated spelling of
        `quarto.format.html`, moves there with a `FutureWarning`: its `language`
        becomes `lang`, Quarto's key for the language tag; the great-docs keys
        that older configs placed under it (`LEGACY_SITE_KEYS`) move to the top
        level; the rest merges key by key into `quarto.format.html`. A top-level
        `language` string, the spelling that version 0.17 generated, becomes
        `quarto.format.html.lang` with a `FutureWarning`. A `language` mapping is
        left alone, since Quarto reads that key as string overrides. On conflict,
        the current spelling wins.

        Parameters
        ----------
        user_config
            The configuration as read from `great-docs.yml`. It is not mutated.
        config_path
            The configuration file, named in the warning and the error.

        Returns
        -------
        :
            The configuration with legacy keys rewritten.

        Raises
        ------
        ConfigError
            If `site` is neither a mapping nor null.
        """
        config = dict(user_config)
        if "github_style" in config:
            config.setdefault("repo_style", config.pop("github_style"))
        site = config.pop("site", None)
        if site is not None and not isinstance(site, dict):
            raise ConfigError(f"{config_path}: site: {site!r} must be a mapping.")
        site = dict(cast("ConfigDict", site or {}))
        if site:
            # The level names the code that constructed `Config`.
            warnings.warn(
                f"{config_path}: `site` is deprecated; move it under `quarto.format.html`.",
                FutureWarning,
                stacklevel=4,
            )
            if "language" in site:
                site.setdefault("lang", site.pop("language"))
            for key in LEGACY_SITE_KEYS:
                if key in site:
                    config.setdefault(key, site.pop(key))
            Config._lift_into_quarto_html(config, site)

        language = config.get("language")
        if isinstance(language, str):
            warnings.warn(
                f"{config_path}: `language` is deprecated; move it to `quarto.format.html.lang`.",
                FutureWarning,
                stacklevel=4,
            )
            del config["language"]
            # Lifted after `site`, so a `site.lang` beats it, as the current key does.
            Config._lift_into_quarto_html(config, {"lang": language})
        return config

    @staticmethod
    def _lift_into_quarto_html(config: ConfigDict, settings: ConfigDict) -> None:
        """
        Merge settings into `quarto.format.html`, keeping the values already there

        Parameters
        ----------
        config
            The user configuration, edited in place.
        settings
            The settings to add.
        """
        # Validation rejects a `quarto` that is not a mapping, so the settings have nowhere to go.
        quarto = config.get("quarto")
        if quarto is None or isinstance(quarto, dict):
            lifted: ConfigDict = {"format": {"html": settings}}
            config["quarto"] = Config._merge(lifted, cast("ConfigDict", quarto or {}))

    # Options accepting a bool shorthand that collapses their dict subtree.
    # The bool sets `enabled`; other sub-fields fall back to the packaged
    # defaults. Kept for backward compatibility; no longer documented.
    _BOOL_SHORTHAND_KEYS: tuple[str, ...] = (
        "page_status",
        "tags",
        "social_cards",
        "markdown_pages",
        "mcp",
        "marimo",
        "wide_layout",
        "webmcp",
    )

    def _normalize_shorthands(self, config: ConfigDict) -> ConfigDict:
        """
        Expand shorthand config values into their canonical dict form

        A user may write a scalar where the canonical form is a dict (e.g.
        `page_status: true`, or an explicit `social_cards: null`). Each such
        value is rebuilt into the full dict, with `enabled` set from the
        scalar, so downstream access is always a plain nested lookup.

        Parameters
        ----------
        config
            The merged configuration.

        Returns
        -------
        :
            The configuration with shorthand values expanded.
        """
        for key in self._BOOL_SHORTHAND_KEYS:
            raw = config.get(key)
            if isinstance(raw, bool) or raw is None:
                merged = copy.deepcopy(DEFAULT_CONFIG[key])
                merged["enabled"] = bool(raw)
                config[key] = merged

        # Handle `changelog` separately: null keeps the defaults during merging,
        # and only booleans are valid scalar shorthands for `enabled`.
        raw = config.get("changelog")
        if isinstance(raw, bool):
            merged = copy.deepcopy(DEFAULT_CONFIG["changelog"])
            merged["enabled"] = raw
            config["changelog"] = merged
        elif not isinstance(raw, dict):
            raise ConfigError(
                f"{self.config_path}: changelog: {raw!r} must be a mapping, true or false. "
                "Use `changelog: {enabled: true}`, `changelog: true` or `changelog: false`."
            )

        # Each place a function name appears has its own switch, so a single
        # boolean could not say which one it means.
        raw = config.get("add_function_parentheses")
        if not isinstance(raw, dict):
            raise ConfigError(
                f"{self.config_path}: add_function_parentheses: {raw!r} must be a mapping. "
                "Use, for example, `add_function_parentheses: {headings: false}`."
            )

        # A boolean `package_info_page` sets `enabled`, as for `changelog`. A
        # null reaches here only through `_NULL_DISABLES` and disables the page.
        raw = config.get("package_info_page")
        if isinstance(raw, bool) or raw is None:
            merged = copy.deepcopy(DEFAULT_CONFIG["package_info_page"])
            merged["enabled"] = bool(raw)
            config["package_info_page"] = merged
        elif not isinstance(raw, dict):
            raise ConfigError(
                f"{self.config_path}: package_info_page: {raw!r} must be a mapping, true or "
                "false. Use `package_info_page: {release_dates: false}`, "
                "`package_info_page: true` or `package_info_page: false`."
            )

        # `hero` is excluded from the loop above: its `enabled` sub-field
        # defaults to `None` (auto — enable when a logo exists), which the
        # bool-shorthand loop would collapse to `False`.
        raw = config.get("hero")
        if not isinstance(raw, dict):
            merged = copy.deepcopy(DEFAULT_CONFIG["hero"])
            if isinstance(raw, bool):
                merged["enabled"] = raw
            # raw is None -> keep enabled: null (auto)
            config["hero"] = merged
        else:
            user_hero = self._user_config.get("hero")
            if isinstance(user_hero, dict) and "enabled" not in user_hero:
                # Backward compatibility: a user-supplied hero mapping (of any
                # shape, even {}) used to enable the hero unconditionally, even
                # without a logo. No longer documented (see
                # user_guide/11-theming.qmd), but preserved silently for
                # existing configs.
                raw["enabled"] = True

        hero_logo = config["hero"].get("logo")
        if isinstance(hero_logo, dict):
            hero_logo = cast("ConfigDict", hero_logo)
            if not hero_logo.get("light") and hero_logo.get("dark"):
                # A dark-only `hero.logo` falls back as the top-level `logo` does:
                # without a `light` asset the hero silently drops the image.
                hero_logo["light"] = hero_logo["dark"]

        # A bare `seo: true`/`seo: false` collapses the whole subtree to a bool;
        # rebuild it into the full default dict with `enabled` set from the
        # scalar, same as the `_BOOL_SHORTHAND_KEYS` loop above.
        #
        # `seo.*` nested bool shorthands (e.g. `seo:\n  sitemap: true`) collapse
        # a dict subtree; expand each back to its full default dict so strict
        # `seo.<sub>.*` reads resolve.
        seo = config.get("seo")
        if isinstance(seo, bool):
            merged = copy.deepcopy(DEFAULT_CONFIG["seo"])
            merged["enabled"] = seo
            config["seo"] = merged
            seo = merged
        if isinstance(seo, dict):
            seo = cast("ConfigDict", seo)
            for sub in ("sitemap", "robots", "canonical", "structured_data"):
                raw = seo.get(sub)
                if isinstance(raw, bool):
                    merged = copy.deepcopy(DEFAULT_CONFIG["seo"][sub])
                    merged["enabled"] = raw
                    seo[sub] = merged

        # `announcement` is also excluded from the loop above: a string shorthand
        # sets `content`, not `enabled`.
        raw = config.get("announcement")
        if not isinstance(raw, dict):
            merged = copy.deepcopy(DEFAULT_CONFIG["announcement"])
            if isinstance(raw, str):
                merged["content"] = raw
            config["announcement"] = merged

        # `content_style` is also excluded from the loop above: a string
        # shorthand sets `preset`, not `enabled`.
        raw = config.get("content_style")
        if not isinstance(raw, dict):
            merged = copy.deepcopy(DEFAULT_CONFIG["content_style"])
            if isinstance(raw, str):
                merged["preset"] = raw
            config["content_style"] = merged

        # `logo` is also excluded from the loop above: a string shorthand
        # sets both `light` and `dark`, not `enabled`.
        raw = config.get("logo")
        if not isinstance(raw, dict):
            merged = copy.deepcopy(DEFAULT_CONFIG["logo"])
            if isinstance(raw, str):
                merged["light"] = raw
                merged["dark"] = raw
            config["logo"] = merged
            raw = config["logo"]
        if isinstance(raw, dict):
            raw = cast("ConfigDict", raw)
            if not raw.get("light") and raw.get("dark"):
                # A dark-only logo still needs a `light` asset for the primary
                # navbar <img>; fall back to the same file (core.py:11900 assumes
                # `light` is always present once Config.logo is not None).
                raw["light"] = raw["dark"]

        # `freeze` is also excluded from the loop above: a scalar shorthand
        # sets `mode`, not `enabled`.
        raw = config.get("freeze")
        if not isinstance(raw, dict):
            merged = copy.deepcopy(DEFAULT_CONFIG["freeze"])
            merged["mode"] = raw  # None | True | False | "auto" | "true"
            config["freeze"] = merged

        return config

    # Preserve the legacy behaviour of a bare `key:` (null): these five options
    # default to enabled, but null disables them. For other mapping-valued options,
    # null keeps the packaged defaults, just as an absent or commented-out block does.
    _NULL_DISABLES: tuple[str, ...] = (
        "social_cards",
        "markdown_pages",
        "mcp",
        "freeze",
        "package_info_page",
    )

    @staticmethod
    def _merge(defaults: ConfigDict, user: ConfigDict) -> ConfigDict:
        """
        Deep merge two config-shaped mappings

        Values in `user` win; dicts present in both are merged recursively.
        A `None` where the default is a dict counts as "not specified" and
        leaves the default subtree standing, so an empty or commented-out
        block (`seo:` with nothing under it) reads the same as an absent one;
        `_NULL_DISABLES` names the few keys that opt out of this. `defaults`
        is not mutated — a new mapping is returned. Also used to overlay
        `quarto.format.html` onto `_quarto.yml` `format.html`.

        Parameters
        ----------
        defaults
            Base configuration values.
        user
            Overriding configuration values (take precedence).

        Returns
        -------
        :
            Merged configuration.
        """
        result = defaults.copy()

        for key, value in user.items():
            if key not in result or not isinstance(result[key], dict):
                result[key] = value
            elif isinstance(value, dict):
                result[key] = Config._merge(result[key], cast("ConfigDict", value))
            elif value is None and key not in Config._NULL_DISABLES:
                pass  # keep the default subtree
            else:
                result[key] = value

        return result

    def __getitem__(self, key: str) -> Any:
        """
        Return the configuration value at a dot-separated key

        Parameters
        ----------
        key
            A dot-path such as `"seo.sitemap.enabled"`.

        Returns
        -------
        :
            The value in the merged configuration at that path.

        Raises
        ------
        KeyError
            If any segment is absent or traversal reaches a non-mapping.
        """
        value: Any = self._config
        for part in key.split("."):
            if isinstance(value, dict) and part in value:
                value = cast("ConfigDict", value)[part]
            else:
                raise KeyError(key)
        return value

    @property
    def exclude(self) -> list[str]:
        """Get the list of items to exclude."""
        return self["exclude"]

    @property
    def auto_include(self) -> list[str]:
        """Get names to force-include even if they match AUTO_EXCLUDE."""
        return self["auto_include"]

    @property
    def no_auto_exclude(self) -> bool:
        """Check if the built-in AUTO_EXCLUDE list should be bypassed."""
        return self["no_auto_exclude"]

    @property
    def project_type(self) -> list[str]:
        """
        Get the project type(s)

        Describes the primary ecosystem(s) the project belongs to.

        Returns
        -------
        :
            Always a list, e.g. `["python"]`, `["go"]`, or `["python", "go"]` for mixed projects.
        """
        val = self["project_type"]
        if isinstance(val, list):
            return [str(t).lower() for t in cast("list[object]", val)]
        return [str(val).lower()]

    @property
    def is_python_project(self) -> bool:
        """Return `True` when the project includes a Python component."""
        return "python" in self.project_type

    @property
    def is_blood_project(self) -> bool:
        """Return `True` when the project includes a Blood workspace or package."""
        return "blood" in self.project_type

    @property
    def pypi(self) -> bool | str:
        """
        Get the PyPI link configuration

        Returns
        -------
        :
            - True: auto-detect package name and link to pypi.org
            - False: disable the PyPI link entirely
            - str: custom package index URL
        """
        value = self["pypi"]
        if value is None:
            # Auto: a PyPI link makes sense only for a Python project.
            return self.is_python_project
        return value

    @property
    def repo(self) -> str | None:
        """Get the repository URL override"""
        return self["repo"]

    @property
    def repo_provider(self) -> str | None:
        """Get the explicitly configured repository provider"""
        return self["repo_provider"]

    @property
    def repo_base_url(self) -> str | None:
        """Get the repository web instance and installation prefix"""
        return self["repo_base_url"]

    @property
    def site_url(self) -> str | None:
        """Get the site URL for subdirectory deployments."""
        return self["site_url"]

    def with_site_url_default(self, url: str) -> Config:
        """
        Use a default serving address when no site URL is configured

        Parameters
        ----------
        url
            Serving address for the current build.

        Returns
        -------
        :
            A configuration copy with the default address, or this configuration
            when a site URL is already present. Preserve the written settings
            and the independent canonical base in both cases.
        """
        if self.site_url:
            return self
        configured = copy.copy(self)
        configured._config = {**self._config, "site_url": url}
        return configured

    @property
    def repo_style(self) -> str:
        """Get the repository link style"""
        return self["repo_style"]

    @property
    def api_reference_extension(self) -> Path | None:
        """
        The API reference extension file, resolved against the configuration file's directory

        Loading the configuration checks only that the value is a `.py` path, without
        importing or running the file. The file and its `setup` are checked when the
        API reference first loads the extension. `None` when the value is null, which
        means no extension.
        """
        value = cast("str | None", self["api_reference_extension"])
        if value is None:
            return None
        return (self.config_path.parent / value).resolve()

    @property
    def source_enabled(self) -> bool:
        """Check if source links are enabled."""
        return self["source.enabled"]

    @property
    def source_branch(self) -> str | None:
        """Get the source link branch."""
        return self["source.branch"]

    @property
    def source_path(self) -> str | None:
        """Get the custom source path."""
        return self["source.path"]

    @property
    def sidebar_filter_enabled(self) -> bool:
        """Check if sidebar filter is enabled."""
        return self["sidebar_filter.enabled"]

    @property
    def sidebar_filter_min_items(self) -> int:
        """Get the minimum items for sidebar filter."""
        return self["sidebar_filter.min_items"]

    @property
    def cli_enabled(self) -> bool:
        """Check if CLI documentation is enabled."""
        return self["cli.enabled"]

    @property
    def cli_module(self) -> str | None:
        """Get the CLI module path."""
        return self["cli.module"]

    @property
    def cli_name(self) -> str | None:
        """Get the CLI command name."""
        return self["cli.name"]

    @property
    def cli_title(self) -> str | None:
        """Get the custom CLI reference index title, if set.

        Supports `cli: {title: "Custom Title"}` in great-docs.yml. Returns `None` when no custom
        title is configured (the caller falls back to a translated default).
        """
        return self["cli.title"]

    @property
    def cli_desc(self) -> str | None:
        """Get the CLI reference index intro paragraph, if set.

        Supports `cli: {desc: "Intro text..."}` in great-docs.yml. Returns `None` when no
        description is configured.
        """
        return self["cli.desc"]

    @property
    def cli_sections(self) -> list[ConfigDict]:
        """Get the explicit CLI reference index sections.

        Mirrors the `reference:` config. Supports a list of section dicts under `cli.sections`::

            cli:
              sections:
                - title: Project setup
                  desc: "..."
                  contents: [init, config, uninstall]

        Each `contents` entry is a top-level command name (string). Returns an empty list when no
        explicit sections are configured (triggering auto-grouping by command group).
        """
        val = self["cli.sections"]
        if isinstance(val, list):
            return cast("list[ConfigDict]", val)
        return []

    @property
    def go_cli_enabled(self) -> bool:
        """Check if Go CLI documentation is enabled.

        When `True`, great-docs will detect the Go CLI project at the package root, compile it, and
        extract the command tree via `--help` to generate a CLI reference section.
        """
        return self["go_cli.enabled"]

    @property
    def rust_cli_enabled(self) -> bool:
        """Check if Rust CLI documentation is enabled.

        When `True`, great-docs will detect the Rust CLI project at the package root, compile it
        via ``cargo build``, and extract the command tree via ``--help`` to generate a CLI reference
        section.
        """
        return self["rust_cli.enabled"]

    @property
    def blood_executable(self) -> str | None:
        """The `blood` program that reads a Blood project, or `None` to look for it"""
        return self["blood.executable"]

    @property
    def blood_packages(self) -> list[str]:
        """
        The Blood packages the API reference documents, in order

        An empty list documents every library package of the workspace, in name order.
        """
        return self["blood.packages"]

    @property
    def blood_exclude(self) -> list[str]:
        """Blood package and item names to leave out of the API reference, with wildcards"""
        return self["blood.exclude"]

    @property
    def blood_cli_enabled(self) -> bool:
        """
        Whether to document the command line of the project's Blood program

        When `True`, great-docs builds the program with `blood build` and reads its command
        tree from its `--help` output to write a CLI reference.
        """
        return self["blood_cli.enabled"]

    @property
    def blood_cli_program(self) -> str | None:
        """
        The package of the Blood program whose command line is documented

        `None` documents the project's only program, the one package with an `entry`.
        """
        return self["blood_cli.program"]

    @property
    def mcp_enabled(self) -> bool:
        """Check if MCP server documentation is enabled."""
        return self["mcp.enabled"]

    @property
    def mcp_module(self) -> str | None:
        """Get the MCP server module path."""
        return self["mcp.module"]

    @property
    def mcp_server_var(self) -> str | None:
        """Get the MCP server variable name."""
        return self["mcp.server_var"]

    @property
    def mcp_name(self) -> str | None:
        """Get the MCP server display name override."""
        return self["mcp.name"]

    @property
    def mcp_categories(self) -> dict[str, list[str]]:
        """Get manual MCP tool categories."""
        return self["mcp.categories"]

    @property
    def marimo_enabled(self) -> bool:
        """Check if marimo islands integration is enabled."""
        return self["marimo.enabled"]

    @property
    def marimo_version(self) -> str:
        """Get the @marimo-team/islands CDN runtime version.

        Defaults to the installed marimo version so the browser runtime matches
        the version that generated the island markup. An explicit ``version`` in
        the config overrides this.
        """
        version = self["marimo.version"]
        if version:
            return str(version)

        from great_docs._content.marimo import islands_runtime_version

        return islands_runtime_version()

    @property
    def skill_enabled(self) -> bool:
        """Check if skill.md generation is enabled."""
        return self["skill.enabled"]

    @property
    def skill_file(self) -> str | None:
        """Get the path to a hand-written SKILL.md override."""
        return self["skill.file"]

    @property
    def skill_well_known(self) -> bool:
        """Check if .well-known/agent-skills/ discovery files should be generated."""
        return self["skill.well_known"]

    @property
    def skill_gotchas(self) -> list[str]:
        """Get the list of gotcha strings for the SKILL.md Gotchas section."""
        return self["skill.gotchas"]

    @property
    def skill_best_practices(self) -> list[str]:
        """Get the list of best-practice strings for the SKILL.md."""
        return self["skill.best_practices"]

    @property
    def skill_decision_table(self) -> list[ConfigDict]:
        """Get manual decision table rows for the SKILL.md."""
        return self["skill.decision_table"]

    @property
    def skill_extra_body(self) -> str | None:
        """Get the path to extra Markdown to append to the generated SKILL.md body."""
        return self["skill.extra_body"]

    @property
    def skill_skills(self) -> list[ConfigDict]:
        """Get the list of named skills for multi-skill distribution.

        Each entry should have `name` and `file` keys. When non-empty, this overrides the single
        `skill.file` setting.
        """
        return self["skill.skills"]

    @property
    def changelog_enabled(self) -> bool:
        """Check if changelog generation from GitHub Releases is enabled."""
        return self["changelog.enabled"]

    @property
    def changelog_max_releases(self) -> int:
        """Get the maximum number of GitHub Releases to include."""
        return self["changelog.max_releases"]

    @property
    def sections(self) -> list[ConfigDict]:
        """Get the custom sections configuration."""
        return self["sections"]

    @property
    def custom_pages(self) -> list[dict[str, str]]:
        """Get normalized custom static page source directories.

        Returns a list of dicts with `dir` and `output` keys.

        - When `custom_pages` is omitted, falls back to `custom/`.
        - When `custom_pages` is `false`, returns an empty list.
        - When `custom_pages` is a string, that path is used and the output prefix defaults to the
          basename of the path.
        - When `custom_pages` is a dict, it may specify `dir` and optional `output`.
        - When `custom_pages` is a list, each entry may be a string or dict.
        """
        raw = self["custom_pages"]

        if raw is None:
            return [{"dir": "custom", "output": "custom"}]

        if raw is False:
            return []

        entries: list[Any]
        if isinstance(raw, list):
            entries = cast("list[object]", raw)
        else:
            entries = [raw]

        normalized: list[dict[str, str]] = []

        for entry in entries:
            if isinstance(entry, str):
                output = Path(entry).name or entry
                normalized.append({"dir": entry, "output": output})
                continue

            if isinstance(entry, dict):
                entry = cast("ConfigDict", entry)
                source_dir = entry.get("dir")
                if not isinstance(source_dir, str) or not source_dir:
                    continue

                output = entry.get("output")
                if not isinstance(output, str) or not output:
                    output = Path(source_dir).name or source_dir

                normalized.append({"dir": source_dir, "output": output})

        return normalized

    @property
    def site_root_pages(self) -> list[str] | bool | None:
        """
        The pages beside the configuration to publish at the site root

        `None` publishes the pages found automatically, `False` publishes none, and a list
        publishes the pages matching its names or globs.
        """
        return self["site_root.pages"]

    @property
    def site_root_files(self) -> list[str]:
        """The files and globs beside the configuration to publish unchanged"""
        return self["site_root.files"]

    @property
    def site_root_build_files(self) -> list[str]:
        """
        Files and globs beside the configuration that pages can read during execution
        """
        return self["site_root.build_files"]

    @property
    def dark_mode_toggle(self) -> bool:
        """Check if dark mode toggle is enabled."""
        return self["dark_mode_toggle"]

    @property
    def keyboard_nav(self) -> bool:
        """Check if keyboard navigation shortcuts are enabled."""
        return self["keyboard_nav"]

    @property
    def package_info_page(self) -> bool:
        """Return whether package-info page generation is enabled"""
        return self["package_info_page.enabled"]

    @property
    def package_info_page_release_dates(self) -> bool:
        """Return whether the package-info page includes the latest PyPI release dates"""
        return self["package_info_page.release_dates"]

    @property
    def back_to_top(self) -> bool:
        """Check if back-to-top button is enabled."""
        return self["back_to_top"]

    @property
    def wide_layout_enabled(self) -> bool:
        """Check if the wide layout toggle is enabled."""
        return bool(self["wide_layout.enabled"])

    @property
    def wide_layout(self) -> ConfigDict | None:
        """The validated wide layout settings, or None when the toggle is disabled

        Invalid values fall back to the packaged defaults: scales below 1 or
        non-numeric, a non-positive viewport, or an unknown `default`. The
        `prose_max_width` value is passed through as a CSS length; a bare
        number is taken as a `ch` count.
        """
        if not self.wide_layout_enabled:
            return None
        defaults = DEFAULT_CONFIG["wide_layout"]

        def _number(key: str, minimum: float) -> float:
            raw = self[f"wide_layout.{key}"]
            if isinstance(raw, bool):
                return float(defaults[key])
            try:
                val = float(raw)
            except (TypeError, ValueError):
                return float(defaults[key])
            return val if val >= minimum else float(defaults[key])

        default = self["wide_layout.default"]
        if default not in ("normal", "wide"):
            default = "normal"

        prose = self["wide_layout.prose_max_width"]
        prose_css: str | None = None
        if isinstance(prose, (int, float)) and not isinstance(prose, bool) and prose > 0:
            prose_css = f"{prose:g}ch"
        elif isinstance(prose, str) and re.fullmatch(r"\s*\d+(\.\d+)?[a-z%]*\s*", prose):
            prose_css = prose.strip()
            if re.fullmatch(r"\d+(\.\d+)?", prose_css):
                prose_css += "ch"

        return {
            "default": default,
            "content_scale": _number("content_scale", 1.0),
            "sidebar_scale": _number("sidebar_scale", 1.0),
            "min_viewport": int(_number("min_viewport", 1.0)),
            "prose_max_width": prose_css,
        }

    @property
    def markdown_pages(self) -> bool:
        """Whether Markdown companion pages are generated"""
        return bool(self["markdown_pages.enabled"])

    @property
    def markdown_pages_widget(self) -> bool:
        """Whether the copy-page widget is shown (requires markdown_pages)"""
        return bool(self["markdown_pages.widget"]) and self.markdown_pages

    @property
    def llms_txt_enabled(self) -> bool:
        """Whether the site publishes `llms.txt` and `llms-full.txt`"""
        return self["llms_txt.enabled"]

    @property
    def llms_txt_index(self) -> str | None:
        """The project's own `llms.txt`, relative to the configuration, or `None` to generate it"""
        return self["llms_txt.index"]

    @property
    def llms_txt_full(self) -> str | None:
        """
        The project's own `llms-full.txt`, relative to the configuration, or `None` to
        generate it
        """
        return self["llms_txt.full"]

    @property
    def webmcp_enabled(self) -> bool:
        """Whether pages register tools for in-browser AI agents (WebMCP)"""
        return bool(self["webmcp.enabled"])

    @property
    def webmcp_actions(self) -> bool:
        """Whether the WebMCP action tools are registered (requires webmcp)"""
        return bool(self["webmcp.actions"]) and self.webmcp_enabled

    @property
    def webmcp_js_api(self) -> bool:
        """Whether `window.greatDocs.tools` is exposed in every browser (requires webmcp)"""
        return bool(self["webmcp.js_api"]) and self.webmcp_enabled

    @property
    def webmcp_exclude_tools(self) -> list[str]:
        """Names of the WebMCP tools to leave out"""
        return self["webmcp.exclude_tools"]

    @property
    def webmcp_origin_trials(self) -> list[str]:
        """WebMCP origin-trial tokens, each stripped of surrounding whitespace"""
        return [token.strip() for token in self["webmcp.origin_trials"]]

    @property
    def parser(self) -> str:
        """Get the docstring parser format (numpy, google, or sphinx)."""
        return self["parser"]

    @property
    def callable_signatures_style(self) -> str:
        """Markup used for a callable's signature (highlighted or plain)"""
        return self["callable_signatures.style"]

    @property
    def callable_signatures_wrap(self) -> str:
        """Where a callable's signature breaks across lines (per_parameter or width)"""
        return self["callable_signatures.wrap"]

    @property
    def add_function_parentheses_headings(self) -> bool:
        """Whether page titles and member headings show `()` after a function's name"""
        return bool(self["add_function_parentheses.headings"])

    @property
    def add_function_parentheses_summary_rows(self) -> bool:
        """Whether summary table and API index rows show `()` after a function's name"""
        return bool(self["add_function_parentheses.summary_rows"])

    @property
    def add_function_parentheses_sidebar(self) -> bool:
        """Whether sidebar entries show `()` after a function's name"""
        return bool(self["add_function_parentheses.sidebar"])

    @property
    def add_function_parentheses_links(self) -> bool:
        """Whether links to functions and methods show a trailing `()`"""
        return bool(self["add_function_parentheses.links"])

    @property
    def dynamic(self) -> bool:
        """Get the dynamic introspection mode for API reference generation."""
        return self["dynamic"]

    @property
    def module(self) -> str | None:
        """
        Get the explicit module name (importable name).

        Use this when the importable module name differs from the project name,
        e.g., project 'py-yaml12' with module 'yaml12'.
        """
        return self["module"]

    @property
    def display_name(self) -> str | None:
        """
        Get the display name for the site.

        Use this to customize how the package name appears in the navbar/title,
        e.g., 'Great Docs' instead of 'great_docs' or 'great-docs'.
        """
        return self["display_name"]

    @property
    def show_homepage_metadata(self) -> bool:
        """Whether to show the generated metadata margin on the homepage"""
        return bool(self["show_homepage_metadata"])

    @property
    def homepage(self) -> str:
        """
        Get the homepage mode ('index' or 'user_guide')

        Returns
        -------
        :
            The validated homepage mode. Falls back to 'index' if an
            invalid value is configured.
        """
        value = self["homepage"]
        if value not in ("index", "user_guide"):
            print(f"Warning: Invalid homepage value '{value}', defaulting to 'index'")
            return "index"
        return value

    @property
    def user_guide(self) -> str | list[Any] | ConfigDict | None:
        """
        Get the user guide configuration

        A string selects the source directory. A list orders the sections and pages.
        A mapping can set both and name the published directory. A null value finds
        pages in the conventional source directory.
        """
        return self["user_guide"]

    @property
    def user_guide_is_explicit(self) -> bool:
        """Check whether the user guide lists its pages"""
        return self.user_guide_sections is not None

    @property
    def user_guide_dir(self) -> str | None:
        """Get the configured source directory of the user guide"""
        guide = self.user_guide
        if isinstance(guide, dict):
            return guide.get("dir")
        return guide if isinstance(guide, str) else None

    @property
    def user_guide_sections(self) -> list[Any] | None:
        """Get the configured user guide sections in reading order"""
        guide = self.user_guide
        if isinstance(guide, dict):
            return guide.get("sections")
        return guide if isinstance(guide, list) else None

    @property
    def user_guide_output(self) -> str:
        """Get the published directory of the user guide"""
        guide = self.user_guide
        output = guide.get("output") if isinstance(guide, dict) else None
        return output if isinstance(output, str) else DEFAULT_USER_GUIDE_OUTPUT

    @property
    def reference_enabled(self) -> bool:
        """Whether API reference generation is enabled.

        Returns `False` when the config contains `reference: false`. Defaults to `True`.
        """
        val = self["reference"]
        if val is False:
            return False
        return True

    @property
    def reference(self) -> list[ConfigDict]:
        """Get the API reference configuration (explicit section ordering).

        Supports two forms in great-docs.yml:

        1. List form (sections directly)::

            reference:
              - title: Core
                contents: [...]

        2. Dict form with embedded sections::

            reference:
              title: "API Docs"
              desc: "..."
              sections:
                - title: Core
                  contents: [...]

        Returns the list of section dicts, or an empty list when no
        explicit sections are configured (triggering auto-discovery).
        """
        val = self["reference"]
        if isinstance(val, list):
            return cast("list[ConfigDict]", val)
        if isinstance(val, dict):
            sections = cast("ConfigDict", val).get("sections")
            if isinstance(sections, list):
                return cast("list[ConfigDict]", sections)
        return []

    def reference_package(self, default: str) -> str | None:
        """
        Look up the package scope for authored reference entries

        Use `default` when the setting is absent. An explicit `None` means that
        entry names are fully qualified.
        """
        reference = self["reference"]
        if isinstance(reference, dict):
            return cast("ConfigDict", reference).get("package", default)
        return default

    @property
    def reference_output(self) -> str:
        """
        The path of the published API, CLI and MCP references relative to the site root

        The mapping form of `reference` sets it with `output`. Otherwise, including when
        `reference` is `false`, it is `reference`.
        """
        val = self["reference"]
        if isinstance(val, dict):
            output = cast("ConfigDict", val).get("output")
            if isinstance(output, str):
                return output
        return _DEFAULT_REFERENCE_OUTPUT

    @property
    def reference_title(self) -> str | None:
        """Get the custom API reference title, if set.

        Supports `reference: {title: "Custom Title"}` in great-docs.yml. Returns `None` when no
        custom title is configured.
        """
        val = self["reference"]
        if isinstance(val, dict):
            return cast("ConfigDict", val).get("title")
        return None

    @property
    def reference_index_title(self) -> str:
        """
        The title of the API reference index, including the language-specific default
        """
        from ._translations import translate

        return self.reference_title or translate("api_reference", self.lang)

    @property
    def reference_desc(self) -> str | None:
        """Get the custom API reference description, if set.

        Supports `reference: {desc: "Description text..."}` in great-docs.yml. Returns `None` when
        no description is configured.
        """
        val = self["reference"]
        if isinstance(val, dict):
            return cast("ConfigDict", val).get("desc")
        return None

    @property
    def reference_sidebar_enabled(self) -> bool:
        """Whether the site generates a sidebar for the API reference"""
        reference = self["reference"]
        return self.reference_enabled and not (
            isinstance(reference, dict) and cast("ConfigDict", reference).get("sidebar") is False
        )

    @property
    def reference_show_bases(self) -> bool:
        """Whether class documentation shows direct base classes"""
        reference = self["reference"]
        return (
            isinstance(reference, dict) and cast("ConfigDict", reference).get("show_bases") is True
        )

    @property
    def reference_type_links(self) -> bool:
        """Whether the names in parameter, return and attribute types link to their pages"""
        reference = self["reference"]
        return not (
            isinstance(reference, dict) and cast("ConfigDict", reference).get("type_links") is False
        )

    @property
    def reference_include_empty(self) -> bool:
        """Whether the reference includes members without docstrings by default"""
        reference = self["reference"]
        return (
            isinstance(reference, dict)
            and cast("ConfigDict", reference).get("include_empty") is True
        )

    @property
    def members_on_same_page(self) -> bool | None:
        """
        Global same-page override, or `None` to use the member limit
        """
        return self["members_on_same_page"]

    @property
    def max_members_on_same_page(self) -> int:
        """
        Automatic limit on documented direct members sharing their parent page
        """
        return self["max_members_on_same_page"]

    @property
    def authors(self) -> list[ConfigDict]:
        """Get the rich author metadata."""
        return self["authors"]

    @property
    def funding(self) -> ConfigDict | None:
        """
        Get the funding organization metadata.

        Returns a dict with keys: name, roles (list), ror (ROR URL).
        Example: {"name": "Posit Software, PBC", "roles": ["Copyright holder", "funder"], "ror": "https://ror.org/03wc8by49"}
        """
        return self["funding"]

    @property
    def quarto_html(self) -> ConfigDict:
        """
        Settings merged over the `format.html` block Great Docs generates in `_quarto.yml`

        `css` is left out: Great Docs copies those files into the build and references
        them by basename.

        Returns
        -------
        :
            The `quarto.format.html` mapping without `css`.
        """
        html = dict(self["quarto.format.html"])
        html.pop("css", None)
        return html

    @property
    def quarto_website(self) -> ConfigDict:
        """
        Settings merged over the `website` block Great Docs generates in `_quarto.yml`

        Returns
        -------
        :
            The `quarto.website` mapping, empty when the user sets nothing.
        """
        return self["quarto.website"]

    @property
    def breadcrumbs(self) -> bool | None:
        """
        The site's breadcrumbs setting: shown, hidden, or `None` for Great Docs' default

        The default hides breadcrumbs on guide, section, custom and reference pages so that narrow
        screens show the page title.

        Returns
        -------
        :
            `True` to show breadcrumbs on every page, `False` to hide them on every page,
            or `None` for the default.
        """
        return self["breadcrumbs"]

    @property
    def show_breadcrumbs(self) -> bool:
        """
        Whether generated pages show their breadcrumbs

        Returns
        -------
        :
            `True` only when `breadcrumbs` is `True`.
        """
        return self.breadcrumbs is True

    @property
    def show_dates(self) -> bool:
        """Whether to show page metadata timestamps in the footer."""
        return bool(self["show_dates"])

    @property
    def show_author(self) -> bool:
        """Whether to show author attribution when dates are enabled."""
        return bool(self["show_author"])

    @property
    def show_security(self) -> bool:
        """Whether to show the security policy page when SECURITY.md exists."""
        return bool(self["show_security"])

    @property
    def show_licence(self) -> bool:
        """Whether to generate a page for the project's licence file"""
        return bool(self["show_licence"])

    @property
    def show_citation(self) -> bool:
        """Whether to generate a page for the project's citation file"""
        return bool(self["show_citation"])

    @property
    def lang(self) -> str:
        """The site language as a BCP 47 tag, from `quarto.format.html.lang`"""
        return self["quarto.format.html.lang"]

    @property
    def jupyter(self) -> str:
        """Get the Jupyter kernel for executing code cells."""
        return self["jupyter"]

    @property
    def interlinks_aliases(self) -> list[str] | dict[str, str]:
        """
        Import aliases for the project's package or its modules

        A single string or a list names the package. A mapping gives the
        full module path for each alias.
        """
        interlinks = YamlMapping(self["interlinks"])
        aliases = interlinks.get("aliases")
        if isinstance(aliases, dict):
            return {
                alias: module
                for alias, module in aliases.items()
                if isinstance(alias, str) and isinstance(module, str)
            }
        return interlinks.strings("aliases")

    @property
    def interlinks_sources(self) -> ConfigDict:
        """Get the external documentation projects to link to."""
        return cast("ConfigDict", self["interlinks.sources"])

    @property
    def logo(self) -> ConfigDict | None:
        """The logo config, or None when no logo is set"""
        if not (self["logo.light"] or self["logo.dark"]):
            return None
        return self["logo"]

    @property
    def logo_show_title(self) -> bool:
        """Whether the text title is shown alongside the logo"""
        return bool(self["logo.show_title"]) if self.logo else False

    @property
    def show_release_badge(self) -> bool:
        """Whether to show the latest release in the navbar badge or logo tooltip"""
        return bool(self["show_release_badge"])

    @property
    def hero(self) -> ConfigDict:
        """Resolved hero configuration"""
        return self["hero"]

    @property
    def hero_enabled(self) -> bool:
        """Whether the hero section is shown"""
        enabled = self["hero.enabled"]
        if enabled is None:
            return self.logo is not None or self["hero.logo"] not in (None, False)
        return bool(enabled)

    @property
    def hero_explicitly_disabled(self) -> bool:
        """Whether the hero was turned off explicitly"""
        return self["hero.enabled"] is False

    @property
    def hero_logo(self) -> str | ConfigDict | bool | None:
        """The hero-specific logo, or `False` when suppressed"""
        return self["hero.logo"]

    @property
    def hero_logo_height(self) -> str:
        """The hero logo max-height CSS value"""
        return self["hero.logo_height"]

    @property
    def hero_name(self) -> str | bool | None:
        """The hero name, falling back to the display name"""
        val = self["hero.name"]
        if val is False:
            return False
        if val is not None:
            return val
        return self.display_name

    @property
    def hero_tagline(self) -> str | None:
        """The hero tagline, `""` when suppressed, or `None` when unset"""
        val = self["hero.tagline"]
        return "" if val is False else val

    @property
    def hero_starfield(self) -> bool:
        """Whether the starfield animation is enabled"""
        return bool(self["hero.starfield"])

    @property
    def hero_badges(self) -> str | list[Any] | None:
        """The hero badges config (`'auto'`, an explicit list, or `None`)"""
        val = self["hero.badges"]
        return None if val is False else val

    @property
    def favicon(self) -> ConfigDict | None:
        """
        Get the normalized favicon configuration

        Returns
        -------
        :
            Normalized favicon dict with at least `icon` key, or `None` if no favicon is explicitly
            configured (auto-generation may still produce one from the logo).
        """
        raw = self["favicon"]
        if raw is None:
            return None
        if isinstance(raw, str):
            return {"icon": raw}
        if isinstance(raw, dict):
            return cast("ConfigDict", raw)
        return None

    @property
    def announcement(self) -> ConfigDict | None:
        """The announcement banner config, or None when there is no content"""
        content = self["announcement.content"]
        if not content:
            return None
        position = self["announcement.position"]
        if position not in ("above-navbar", "below-navbar"):
            position = "above-navbar"
        return {
            "content": content,
            "type": self["announcement.type"],
            "dismissable": self["announcement.dismissable"],
            "url": self["announcement.url"],
            "style": self["announcement.style"],
            "position": position,
        }

    @property
    def versions(self) -> list[Any]:
        """Get the raw versions list from config."""
        return self["versions"]

    @property
    def has_versions(self) -> bool:
        """Whether multi-version documentation is enabled."""
        return bool(self.versions)

    @property
    def version_selector_enabled(self) -> bool:
        """Whether the version selector widget is enabled."""
        if not self.has_versions:
            return False
        return self["version_selector.enabled"]

    @property
    def version_selector_placement(self) -> str:
        """Get the version selector placement."""
        return self["version_selector.placement"]

    @property
    def version_warning_banner(self) -> bool:
        """Whether to show warning banners on non-latest versions."""
        return self["version_selector.warning_banner"]

    @property
    def version_aliases(self) -> ConfigDict:
        """Get the version aliases configuration."""
        return self["version_aliases"]

    @property
    def include_in_header(self) -> list[dict[str, str]]:
        """Get the normalized include-in-header entries.

        Returns a list of Quarto-compatible include-in-header items (each a dict with either a
        "text" or "file" key).
        """
        raw = self["include_in_header"]
        if raw is None:
            return []
        if isinstance(raw, str):
            return [{"text": raw}]
        if isinstance(raw, list):
            result: list[dict[str, str]] = []
            for item in cast("list[object]", raw):
                if isinstance(item, str):
                    result.append({"text": item})
                elif isinstance(item, dict):
                    result.append(cast("dict[str, str]", item))
            return result
        return []

    @property
    def freeze(self) -> str | bool | None:
        """The Quarto freeze mode (None disabled, 'auto', or True)"""
        mode = self["freeze.mode"]
        if mode is None or mode is False:
            return None
        if mode is True or mode == "auto":
            return mode
        if isinstance(mode, str) and mode.lower() == "true":
            return True
        return None

    @property
    def pre_render(self) -> list[str]:
        """Normalized pre-render script paths from freeze.pre_render and pre_render"""
        scripts: list[str] = []
        fr = self["freeze.pre_render"]
        if isinstance(fr, str):
            scripts.append(fr)
        elif isinstance(fr, list):
            scripts.extend(s for s in cast("list[object]", fr) if isinstance(s, str))
        pr = self["pre_render"]
        if isinstance(pr, str):
            if pr not in scripts:
                scripts.append(pr)
        elif isinstance(pr, list):
            for s in cast("list[object]", pr):
                if isinstance(s, str) and s not in scripts:
                    scripts.append(s)
        return scripts

    @property
    def execute_dir(self) -> str | None:
        """
        Get the configured working directory mode for code execution
        """
        return cast("str | None", self["quarto.project.execute-dir"])

    @property
    def render_excludes(self) -> list[str]:
        """Get the paths and globs to exclude from rendering, relative to the built site"""
        patterns = cast("list[str]", self["quarto.project.render"])
        return [pattern[1:] for pattern in patterns]

    @property
    def post_render(self) -> list[str]:
        """
        Get the scripts to run after Quarto renders the site

        Accept a single path or a list of paths relative to the configuration directory.
        Run each path once, in the order given.

        Returns
        -------
        :
            The configured script paths.
        """
        paths = cast("str | list[str]", self["quarto.project.post-render"])
        return [paths] if isinstance(paths, str) else list(dict.fromkeys(paths))

    @property
    def bibliography(self) -> list[str]:
        """
        Get the normalized list of bibliography file paths

        Accepts a single path string or a list of paths in `great-docs.yml`. Paths are relative to
        the project root.

        Returns
        -------
        :
            List of bibliography (`.bib`) file paths, or an empty list if none.
        """
        raw = self["bibliography"]
        if isinstance(raw, str):
            return [raw]
        if isinstance(raw, list):
            return [s for s in cast("list[object]", raw) if isinstance(s, str)]
        return []

    @property
    def csl(self) -> str | None:
        """
        Get the citation style language (CSL) file path

        Returns
        -------
        :
            Path to the `.csl` file relative to the project root, or `None`.
        """
        raw = self["csl"]
        if isinstance(raw, str):
            return raw
        return None

    @property
    def css(self) -> list[str]:
        """
        Get the normalized list of custom CSS file paths

        Accepts a single path string or a list of paths under
        `quarto.format.html.css` in `great-docs.yml`. Paths are relative to the
        configuration.

        Returns
        -------
        :
            List of `.css` file paths, or an empty list if none.
        """
        raw = self["quarto.format.html"].get("css")
        if isinstance(raw, str):
            return [raw]
        if isinstance(raw, list):
            return [s for s in cast("list[object]", raw) if isinstance(s, str)]
        return []

    @property
    def nav_icons(self) -> dict[str, dict[str, str]] | None:
        """
        Get the normalized navigation icons configuration

        Returns
        -------
        :
            A dict with optional `navbar` and `sidebar` keys, each mapping navigation label text to
            a Lucide icon name. Returns `None` when not configured.
        """
        raw = self["nav_icons"]
        if raw is None or raw is False:
            return None
        if isinstance(raw, dict):
            raw = cast("ConfigDict", raw)
            result: dict[str, dict[str, str]] = {}
            for scope in ("navbar", "sidebar"):
                mapping = raw.get(scope)
                if isinstance(mapping, dict):
                    pairs = cast("dict[object, object]", mapping).items()
                    result[scope] = {str(k): str(v) for k, v in pairs}
            return result if result else None
        return None

    @property
    def nav_icons_navbar(self) -> dict[str, str]:
        """Get the navbar icon mapping (label -> icon name)."""
        icons = self.nav_icons
        if icons is None:
            return {}
        return icons.get("navbar", {})

    @property
    def nav_icons_sidebar(self) -> dict[str, str]:
        """Get the sidebar icon mapping (label -> icon name)."""
        icons = self.nav_icons
        if icons is None:
            return {}
        return icons.get("sidebar", {})

    @property
    def attribution(self) -> bool:
        """Whether to show Great Docs attribution in the footer."""
        return bool(self["attribution"])

    @property
    def accent_color(self) -> dict[str, str] | None:
        """
        Get the normalized accent color configuration

        Returns
        -------
        :
            A dict with `"light"` and/or `"dark"` keys mapping to CSS color strings. Returns `None`
            when not configured.
        """
        raw = self["accent_color"]
        if raw is None or raw is False:
            return None
        if isinstance(raw, str):
            return {"light": raw, "dark": raw}
        if isinstance(raw, dict):
            raw = cast("ConfigDict", raw)
            result: dict[str, str] = {}
            for key in ("light", "dark"):
                val = raw.get(key)
                if val and isinstance(val, str):
                    result[key] = val
            return result if result else None
        return None

    @property
    def navbar_style(self) -> str | None:
        """Get the navbar gradient preset name."""
        raw = self["navbar_style"]
        if raw and isinstance(raw, str):
            return raw
        return None

    @property
    def navbar_color(self) -> dict[str, str] | None:
        """
        Get the normalized navbar color configuration

        Returns
        -------
        :
            A dict with `"light"` and/or `"dark"` keys mapping to CSS color strings. Returns `None`
            when not configured or when `navbar_style` (gradient) takes precedence.
        """
        if self.navbar_style:
            return None
        raw = self["navbar_color"]
        if raw is None or raw is False:
            return None
        if isinstance(raw, str):
            return {"light": raw, "dark": raw}
        if isinstance(raw, dict):
            raw = cast("ConfigDict", raw)
            result: dict[str, str] = {}
            for key in ("light", "dark"):
                val = raw.get(key)
                if val and isinstance(val, str):
                    result[key] = val
            return result if result else None
        return None

    @property
    def navbar_order(self) -> list[str] | None:
        """Explicit ordering of navbar items by their display text."""
        try:
            raw = self["navbar_order"]
        except KeyError:
            return None
        if isinstance(raw, list):
            items = cast("list[object]", raw)
            strings = [item for item in items if isinstance(item, str)]
            if len(strings) == len(items):
                return strings
        return None

    @property
    def ref_section_order(self) -> list[str] | None:
        """
        Custom display order for reference subsection tabs

        Users name sections `python`, `cli` and `mcp`; `api` is still accepted
        as an alias of `python`. The result holds the internal section ids
        (`api`, `cli`, `mcp`), with unknown names and duplicates dropped.
        """
        try:
            raw = self["ref_section_order"]
        except KeyError:
            return None
        if isinstance(raw, list):
            items = cast("list[object]", raw)
            strings = [item for item in items if isinstance(item, str)]
            if len(strings) == len(items):
                section_ids = {"python": "api", "api": "api", "cli": "cli", "mcp": "mcp"}
                valid: list[str] = []
                for name in strings:
                    section_id = section_ids.get(name)
                    if section_id and section_id not in valid:
                        valid.append(section_id)
                return valid if valid else None
        return None

    @property
    def content_style(self) -> dict[str, str] | None:
        """The content-area gradient config, or None when no preset is set"""
        preset = self["content_style.preset"]
        if not preset or not isinstance(preset, str):
            return None
        pages = self["content_style.pages"]
        if pages not in ("all", "homepage"):
            pages = "all"
        return {"preset": preset, "pages": pages}

    @property
    def scale_to_fit(self) -> list[str] | None:
        """Get the list of CSS selectors for auto-scale-to-fit."""
        raw = self["scale_to_fit"]
        if raw is None or raw is False:
            return None
        if isinstance(raw, list):
            return [s for s in cast("list[object]", raw) if isinstance(s, str) and s.strip()]
        if isinstance(raw, str):
            return [raw]
        return None

    # ── Social Cards Properties ────────────────────────────────────────────

    _SCALE_KEYWORDS = frozenset({"mobile", "tablet", "desktop"})

    @property
    def scale_to_fit_min_scale(self) -> float | str | None:
        """Get the minimum scale threshold for scale-to-fit.

        Returns a float (0-1), a keyword (`"mobile"`, `"tablet"`, `"desktop"`), or `None`.
        """
        raw = self["scale_to_fit_min_scale"]
        if raw is None or raw is False:
            return None
        if isinstance(raw, str):
            key = raw.strip().lower()
            if key in self._SCALE_KEYWORDS:
                return key
            return None
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return None
        if 0 < val < 1:
            return val
        return None

    @property
    def social_cards_enabled(self) -> bool:
        """Whether social card meta tags are enabled"""
        return bool(self["social_cards.enabled"])

    @property
    def social_cards_image(self) -> str | None:
        """Default social card image path"""
        return self["social_cards.image"]

    @property
    def social_cards_twitter_card(self) -> str | None:
        """Twitter card type override"""
        return self["social_cards.twitter_card"]

    @property
    def social_cards_twitter_site(self) -> str | None:
        """Twitter site `@handle`"""
        return self["social_cards.twitter_site"]

    # ── Page Status Properties ────────────────────────────────────────────

    @property
    def page_status_enabled(self) -> bool:
        """Whether page status badges are enabled"""
        return bool(self["page_status.enabled"])

    @property
    def page_status_show_in_sidebar(self) -> bool:
        """Whether status badges appear in the sidebar"""
        return self.page_status_enabled and self["page_status.show_in_sidebar"]

    @property
    def page_status_show_on_pages(self) -> bool:
        """Whether status indicators appear below page titles"""
        return self.page_status_enabled and self["page_status.show_on_pages"]

    @property
    def page_status_definitions(self) -> dict[str, dict[str, str]]:
        """Status definitions (built-in plus any user overrides)"""
        return self["page_status.statuses"]

    # ── Page Tags Properties ─────────────────────────────────────────────

    @property
    def tags_enabled(self) -> bool:
        """Whether page tags are enabled"""
        return bool(self["tags.enabled"])

    @property
    def tags_index_page(self) -> bool:
        """Whether a tags index page is generated"""
        return self.tags_enabled and self["tags.index_page"]

    @property
    def tags_show_on_pages(self) -> bool:
        """Whether tags are rendered above page titles"""
        return self.tags_enabled and self["tags.show_on_pages"]

    @property
    def tags_location(self) -> str:
        """Default tag pill placement, `"top"` or `"bottom"`"""
        val = self["tags.location"]
        if val in ("top", "bottom"):
            return val
        return "top"

    @property
    def tags_hierarchical(self) -> bool:
        """Whether hierarchical tags (using '/') are supported"""
        return self["tags.hierarchical"]

    @property
    def tags_icons(self) -> dict[str, str]:
        """Tag-to-icon mapping"""
        return self["tags.icons"]

    @property
    def tags_shadow(self) -> list[str]:
        """Shadow tags, hidden from public view"""
        return self["tags.shadow"]

    @property
    def tags_scoped(self) -> bool:
        """Whether scoped tag listings per section are enabled"""
        return self["tags.scoped"]

    # ── SEO Configuration Properties ─────────────────────────────────────────

    @property
    def seo_enabled(self) -> bool:
        """Check if SEO features are enabled."""
        return self["seo.enabled"]

    @property
    def sitemap_enabled(self) -> bool:
        """Check if sitemap.xml generation is enabled."""
        return self.seo_enabled and self["seo.sitemap.enabled"]

    @property
    def sitemap_changefreq(self) -> dict[str, str]:
        """Sitemap change frequency by page type"""
        return self["seo.sitemap.changefreq"]

    @property
    def sitemap_priority(self) -> dict[str, float]:
        """Sitemap priority by page type"""
        return self["seo.sitemap.priority"]

    @property
    def robots_enabled(self) -> bool:
        """Check if robots.txt generation is enabled."""
        return self.seo_enabled and self["seo.robots.enabled"]

    @property
    def robots_allow_all(self) -> bool:
        """Check if robots.txt should allow all crawlers."""
        return self["seo.robots.allow_all"]

    @property
    def robots_disallow(self) -> list[str]:
        """Get the list of paths to disallow in robots.txt."""
        return self["seo.robots.disallow"]

    @property
    def robots_crawl_delay(self) -> int | None:
        """Get the optional crawl delay in seconds."""
        return self["seo.robots.crawl_delay"]

    @property
    def robots_extra_rules(self) -> list[str]:
        """Get additional robots.txt rules."""
        return self["seo.robots.extra_rules"]

    @property
    def canonical_enabled(self) -> bool:
        """Check if canonical URLs are enabled."""
        return self.seo_enabled and self["seo.canonical.enabled"]

    @property
    def canonical_base_url(self) -> str | None:
        """Get the canonical base URL."""
        return self["seo.canonical.base_url"]

    @property
    def seo_title_template(self) -> str:
        """Get the page title template."""
        return self["seo.title_template"]

    @property
    def structured_data_enabled(self) -> bool:
        """Check if JSON-LD structured data is enabled."""
        return self.seo_enabled and self["seo.structured_data.enabled"]

    @property
    def structured_data_type(self) -> str:
        """Get the Schema.org type for structured data."""
        return self["seo.structured_data.type"]

    @property
    def seo_default_description(self) -> str | None:
        """Get the default meta description."""
        return self["seo.default_description"]

    def exists(self) -> bool:
        """Check if the configuration file exists."""
        return self.config_path.exists()

    def to_dict(self) -> ConfigDict:
        """
        Get the full configuration as a dictionary

        The configuration includes merged defaults, rewritten legacy keys and
        expanded shorthands. Use `user_settings` for the settings as written
        in the file.

        Returns
        -------
        :
            The complete configuration.
        """
        return self._config.copy()

    @property
    def user_settings(self) -> ConfigDict:
        """
        Settings as written in `great-docs.yml`

        Nothing is merged, rewritten or expanded. An absent key stays absent,
        and a legacy key keeps its written spelling. Use `to_dict()` for the
        configuration with merged defaults, rewritten legacy keys and expanded
        shorthands.

        The result is empty when the file is missing, is not a mapping or fails
        to parse.

        Returns
        -------
        :
            A deep copy of the settings, so changing it leaves the loaded
            configuration unchanged.
        """
        return copy.deepcopy(self._user_config)


def load_config(project_root: Path | str) -> Config:
    """
    Load Great Docs configuration from a project

    Parameters
    ----------
    project_root
        Path to the project root directory.

    Returns
    -------
    :
        The loaded configuration.
    """
    return Config(Path(project_root))


_TOP_LEVEL_KEY = re.compile(r"^([A-Za-z_][\w-]*):")


def create_default_config(overrides: dict[str, str] | None = None) -> str:
    """
    Generate great-docs.yml content from the shipped default template

    The `great-docs.default.yml` template is emitted with every live value line
    commented out, so a fresh file documents every option without overriding
    the packaged defaults. A whole live block is commented as one unit: the
    top-level key and every line beneath it — nested keys *and* any interleaved
    prose comments — are prefixed with `# ` at column 0. Interleaved prose thus
    carries a second `#`, so a user can uncomment a whole block (strip one
    `# `) and get valid YAML with the prose still commented. Section headers and
    pure example blocks (comment-only, no live key) are left untouched. Any
    top-level key named in `overrides` is emitted live, with its default (and
    any indented block body) replaced by the supplied text.

    Parameters
    ----------
    overrides
        Maps a top-level key to pre-rendered YAML text that replaces the
        commented default for that key. Used by `great-docs init` to splice in
        detected values (`parser`, `dynamic`, `module`, `authors`, `reference`).

    Returns
    -------
    :
        The rendered great-docs.yml content.
    """
    text = (
        resources.files("great_docs")
        .joinpath("assets", "great-docs.default.yml")
        .read_text(encoding="utf-8")
    )
    overrides = overrides or {}
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    in_block = False
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1

        if not line.strip():
            out.append(line)  # blank line — preserve, stay in the current block
            continue

        body = line.lstrip(" ")
        indented = body != line

        if indented:
            # Inside a live block, comment every line (nested keys and
            # interleaved prose alike) at column 0; outside one, leave example
            # bodies untouched.
            out.append(f"# {line}" if in_block else line)
            continue

        if body.startswith("#"):
            out.append(line)  # section header / doc / pure example key
            in_block = False
            continue

        # Column-0 live key: opens a block whose indented body follows.
        match = _TOP_LEVEL_KEY.match(line)
        key = match.group(1) if match else None
        if key is not None and key in overrides:
            out.append(overrides[key] + "\n")
            # Drop the replaced key's old block body (indented lines).
            while i < len(lines) and lines[i].strip() and lines[i][:1] in (" ", "\t"):
                i += 1
            in_block = False
        else:
            out.append(f"# {line}")
            in_block = True
    return "".join(out)
