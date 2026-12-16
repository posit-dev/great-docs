"""
Publish skills at stable discovery paths for agent installers
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import shutil
import tarfile
from collections.abc import Sequence
from pathlib import Path

from ..._skills.sources import INDEX_FILE, INDEX_SCHEMA, SKILL_FILE, WELL_KNOWN_ROOT
from ..._yaml import split_front_matter

LEGACY_DIR = ".well-known/skills/default"


def companion_files(skill_dir: Path) -> list[Path]:
    """
    List a skill's companion files relative to its directory

    Include files at any depth under `skill_dir`, except files named `SKILL.md`
    and files with a path component starting with `.`. The Skills page and the
    published `.well-known` copy include the same companion files.

    Parameters
    ----------
    skill_dir
        Directory containing the skill and its companion files, separate from shared
        project files.

    Returns
    -------
    :
        Sorted paths relative to `skill_dir`.
    """
    files: list[Path] = []
    for path in skill_dir.rglob("*"):
        rel = path.relative_to(skill_dir)
        hidden = any(part.startswith(".") for part in rel.parts)
        if path.is_file() and path.name != SKILL_FILE and not hidden:
            files.append(rel)
    return sorted(files)


def archive(skill_dir: Path, files: Sequence[str]) -> bytes:
    """
    Pack a skill's files into a `.tar.gz` archive

    The files are at the archive's root, as the discovery index expects. The archive has
    no timestamps, owners or permissions of the files, so the same files give the same
    bytes (and the same digest) in every build.

    Parameters
    ----------
    skill_dir
        Directory containing the skill's files.
    files
        Paths of the files to pack, relative to `skill_dir`.

    Returns
    -------
    :
        The archive's bytes.
    """
    buffer = io.BytesIO()
    with (
        gzip.GzipFile(filename="", mode="wb", fileobj=buffer, mtime=0) as packed,
        tarfile.open(fileobj=packed, mode="w", format=tarfile.PAX_FORMAT) as tar,
    ):
        for rel in files:
            data = (skill_dir / rel).read_bytes()
            info = tarfile.TarInfo(rel)
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _digest(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def publish(
    build_dir: Path, skill_entries: Sequence[tuple[Path, Path | None]], *, enabled: bool
) -> None:
    """
    Publish skills and their discovery index at `.well-known` paths

    Copy each skill and its companion files under `.well-known/agent-skills/{name}/`,
    write a combined `index.json`, and retain the legacy path for the first skill.

    The index follows v0.2.0 of the Agent Skills Discovery RFC: a skill that is only a
    `SKILL.md` is listed with that file as its artifact (`type: "skill-md"`), and a skill
    with companion files with a `{name}.tar.gz` archive of all of its files
    (`type: "archive"`), each with the SHA-256 digest of its artifact. The URLs are
    relative to the index, so they hold for a site served under a path. Each entry also
    lists the skill's files (`files`, as in v0.1.0), which clients of v0.2.0 ignore and
    the site's WebMCP tools read.

    Parameters
    ----------
    skill_entries
        Skills to publish as `(skill_path, source_dir)` tuples. Copy companion files
        from `source_dir` alongside `SKILL.md`. Set `source_dir` to `None` when the
        skill shares its directory with the project or has no companion directory.
    """
    if not enabled:
        return

    index_skills: list[dict[str, str | list[str]]] = []
    root = build_dir / WELL_KNOWN_ROOT

    for skill_path, source_dir in skill_entries:
        content = skill_path.read_text(encoding="utf-8")
        fm, _ = split_front_matter(content)
        skill_name = fm.string("name") or "default"
        skill_description = (fm.string("description") or "").strip()

        agent_skills_dir = root / skill_name
        agent_skills_dir.mkdir(parents=True, exist_ok=True)
        _ = shutil.copy2(skill_path, agent_skills_dir / SKILL_FILE)

        extra_files = [SKILL_FILE]
        if source_dir:
            for rel in companion_files(source_dir):
                dest = agent_skills_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                _ = shutil.copy2(source_dir / rel, dest)
                extra_files.append(rel.as_posix())

        if len(extra_files) > 1:
            kind, url = "archive", f"{skill_name}.tar.gz"
            artifact = archive(agent_skills_dir, extra_files)
            _ = (root / url).write_bytes(artifact)
        else:
            kind, url = "skill-md", f"{skill_name}/{SKILL_FILE}"
            artifact = (agent_skills_dir / SKILL_FILE).read_bytes()

        index_skills.append(
            {
                "name": skill_name,
                "type": kind,
                "description": skill_description,
                "url": url,
                "digest": _digest(artifact),
                "files": extra_files,
            }
        )

    if index_skills:
        index_data = {"$schema": INDEX_SCHEMA, "skills": index_skills}
        index_path = root / INDEX_FILE
        with open(index_path, "w", encoding="utf-8") as f:
            json.dump(index_data, f, indent=2)
            _ = f.write("\n")

    if skill_entries:
        first_skill_path = skill_entries[0][0]
        well_known_dir = build_dir / LEGACY_DIR
        well_known_dir.mkdir(parents=True, exist_ok=True)
        _ = shutil.copy2(first_skill_path, well_known_dir / SKILL_FILE)
