"""
Discover skills bundled in packages and published at URLs
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import tarfile
import zipfile
from pathlib import Path
from typing import Any

from .._yaml import split_front_matter

WELL_KNOWN_ROOT = ".well-known/agent-skills"
INDEX_FILE = "index.json"
SKILL_FILE = "SKILL.md"

# The `$schema` of a discovery index in the v0.2.0 format of the Agent Skills Discovery RFC
INDEX_SCHEMA = "https://schemas.agentskills.io/discovery/0.2.0/schema.json"

# A skill's name, as the Agent Skills specification allows it
_SKILL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

# The largest SKILL.md read from an archive
_MAX_SKILL_BYTES = 10 * 1024 * 1024

# What a bad artifact raises: a broken archive, one without a SKILL.md, or text that isn't UTF-8
_ARTIFACT_ERRORS = (KeyError, ValueError, tarfile.TarError, zipfile.BadZipFile)


def find_in_package(package: str) -> list[Path]:
    """Find bundled SKILL.md files shipped inside a Python package.

    Looks for `skills/<name>/SKILL.md` inside the installed package directory. Returns a list of
    SKILL.md paths found.
    """
    # Strategy: locate the package's top-level directory and look for skills/
    import importlib

    try:
        # Normalize package name for import (hyphens -> underscores)
        import_name = package.replace("-", "_")
        mod = importlib.import_module(import_name)
    except ImportError:
        return []

    if not hasattr(mod, "__file__") or mod.__file__ is None:
        return []

    pkg_dir = Path(mod.__file__).parent

    # Check for skills/ directory inside the package
    skills_dir = pkg_dir / "skills"
    if not skills_dir.is_dir():
        # Also check at the project root (one level up from package dir)
        project_root = pkg_dir.parent
        skills_dir = project_root / "skills"
        if not skills_dir.is_dir():
            return []

    skill_files = sorted(skills_dir.glob("*/SKILL.md"))
    return skill_files


def _fetch(url: str) -> bytes:
    import urllib.request

    with urllib.request.urlopen(url, timeout=10) as resp:  # noqa: S310
        return resp.read()


def _skill_in_archive(data: bytes) -> bytes:
    """Read the `SKILL.md` at the root of a `.zip` or `.tar.gz` archive, without unpacking it."""
    if data.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(data)) as packed:
            info = packed.getinfo(SKILL_FILE)
            if info.file_size > _MAX_SKILL_BYTES:
                raise ValueError("The archive's SKILL.md is too large.")
            return packed.read(info)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tar:
        for member in tar.getmembers():
            if member.name.removeprefix("./") == SKILL_FILE and member.isfile():
                if member.size > _MAX_SKILL_BYTES:
                    raise ValueError("The archive's SKILL.md is too large.")
                found = tar.extractfile(member)
                if found is not None:
                    return found.read()
    raise KeyError(SKILL_FILE)


def _skill_from_entry(entry: dict[str, Any], index_url: str) -> str | None:
    """Fetch the `SKILL.md` of a skill in a v0.2.0 index, from its artifact.

    The artifact's URL is relative to the index. Returns `None` for a type of artifact other
    than `skill-md` and `archive`, and for an artifact that doesn't match its digest.
    """
    from urllib.parse import urljoin

    kind, url = entry.get("type"), entry.get("url")
    if kind not in ("skill-md", "archive") or not isinstance(url, str):
        return None
    data = _fetch(urljoin(index_url, url))
    if entry.get("digest") != f"sha256:{hashlib.sha256(data).hexdigest()}":
        return None
    if kind == "archive":
        data = _skill_in_archive(data)
    return data.decode("utf-8")


def find_at_url(url: str) -> list[tuple[str, str]] | None:
    """Fetch skills from a well-known URL.

    Tries the agent-skills discovery protocol:

    1. `{url}/.well-known/agent-skills/index.json` — fetches *all* listed skills
    2. falls back to `{url}/skill.md` (single skill)

    An index in the v0.2.0 format (with its `$schema`) gives each skill's artifact by URL: a
    `SKILL.md`, or an archive with `SKILL.md` at its root. An artifact that doesn't match its
    digest is skipped. An index without a `$schema` is read as v0.1.0, with each skill at
    `{name}/SKILL.md`, and one with another `$schema` isn't read. Skills whose names the
    Agent Skills specification doesn't allow (as one with a `/`) are skipped.

    Returns a list of `(skill_name, content)` tuples, or `None` on failure.
    """
    import urllib.error
    import urllib.request

    base = url.rstrip("/")

    # Try the agent-skills discovery protocol
    index_url = f"{base}/{WELL_KNOWN_ROOT}/{INDEX_FILE}"
    try:
        with urllib.request.urlopen(index_url, timeout=10) as resp:  # noqa: S310
            index_data = json.loads(resp.read().decode("utf-8"))

        schema = index_data.get("$schema")
        skills: list[Any] = index_data.get("skills", []) if schema in (None, INDEX_SCHEMA) else []
        if skills:
            results: list[tuple[str, str]] = []
            for skill_entry in skills:
                name = skill_entry.get("name", "default")
                if not isinstance(name, str) or not _SKILL_NAME.fullmatch(name) or len(name) > 64:
                    continue
                try:
                    if schema is None:
                        skill_url = f"{base}/{WELL_KNOWN_ROOT}/{name}/{SKILL_FILE}"
                        content = _fetch(skill_url).decode("utf-8")
                    else:
                        content = _skill_from_entry(skill_entry, index_url)
                except (urllib.error.URLError, OSError, *_ARTIFACT_ERRORS):
                    continue  # Skip skills that fail to download
                if content is not None:
                    results.append((name, content))
            if results:
                return results
    except (urllib.error.URLError, json.JSONDecodeError, KeyError, OSError):
        pass

    # Fallback: try direct skill.md
    try:
        skill_url = f"{base}/skill.md"
        with urllib.request.urlopen(skill_url, timeout=10) as resp:  # noqa: S310
            content = resp.read().decode("utf-8")
        fm, _ = split_front_matter(content)
        name = fm.string("name") or "default"
        return [(name, content)]
    except (urllib.error.URLError, OSError):
        pass

    return None
