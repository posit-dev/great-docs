"""The discovery index of published skills (v0.2.0 of the Agent Skills Discovery RFC)."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch

from great_docs._skills.sources import INDEX_SCHEMA, find_at_url
from great_docs._website.ai_agents.well_known import publish

SITE = "https://example.com/docs/"


def _digest(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def _skill(folder: Path, name: str, **files: str) -> Path:
    folder.mkdir(parents=True)
    path = folder / "SKILL.md"
    path.write_text(f"---\nname: {name}\ndescription: The {name} skill.\n---\n# {name}\n")
    for rel, text in files.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_text(text)
    return path


def _site(tmp_path: Path) -> Path:
    """A site with a skill that is only a SKILL.md and one with a reference."""
    site = tmp_path / "site"
    alpha = _skill(tmp_path / "skills" / "alpha", "alpha")
    beta = _skill(tmp_path / "skills" / "beta", "beta", **{"references/api.md": "# API\n"})
    publish(site, [(alpha, None), (beta, beta.parent)], enabled=True)
    return site


def _index(site: Path) -> dict:
    return json.loads((site / ".well-known" / "agent-skills" / "index.json").read_text())


def _serve(site: Path):
    """Serve `site` at `SITE`, as `urllib.request.urlopen()` would."""

    def urlopen(url: str, timeout: float = 10) -> io.BytesIO:
        path = site / url.removeprefix(SITE)
        if not url.startswith(SITE) or not path.is_file():
            raise urllib.error.URLError(f"404: {url}")
        return io.BytesIO(path.read_bytes())

    return patch.object(urllib.request, "urlopen", side_effect=urlopen)


def test_a_skill_md_skill_is_listed_with_its_file(tmp_path: Path):
    site = _site(tmp_path)
    index = _index(site)
    assert index["$schema"] == INDEX_SCHEMA
    alpha = index["skills"][0]
    skill = (site / ".well-known" / "agent-skills" / "alpha" / "SKILL.md").read_bytes()
    assert alpha == {
        "name": "alpha",
        "type": "skill-md",
        "description": "The alpha skill.",
        "url": "alpha/SKILL.md",
        "digest": _digest(skill),
        "files": ["SKILL.md"],
    }


def test_a_skill_with_companion_files_is_listed_with_an_archive(tmp_path: Path):
    site = _site(tmp_path)
    beta = _index(site)["skills"][1]
    root = site / ".well-known" / "agent-skills"
    data = (root / "beta.tar.gz").read_bytes()
    assert beta["type"] == "archive"
    assert beta["url"] == "beta.tar.gz"
    assert beta["digest"] == _digest(data)
    # (the files are also published one by one, as the Skills page and WebMCP tools use them)
    assert beta["files"] == ["SKILL.md", "references/api.md"]
    assert (root / "beta" / "references" / "api.md").is_file()

    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        members = tar.getmembers()
        assert [m.name for m in members] == ["SKILL.md", "references/api.md"]
        assert all(m.isfile() and m.mtime == 0 and m.uid == 0 for m in members)
        found = tar.extractfile("references/api.md")
        assert found is not None and found.read() == b"# API\n"


def test_an_archive_is_the_same_in_every_build(tmp_path: Path):
    first = (_site(tmp_path / "a") / ".well-known" / "agent-skills" / "beta.tar.gz").read_bytes()
    second = (_site(tmp_path / "b") / ".well-known" / "agent-skills" / "beta.tar.gz").read_bytes()
    assert first == second


def test_the_skills_of_a_v0_2_0_index_are_fetched(tmp_path: Path):
    site = _site(tmp_path)
    with _serve(site):
        found = find_at_url(SITE)
    assert found is not None
    assert [(name, content.splitlines()[-1]) for name, content in found] == [
        ("alpha", "# alpha"),
        ("beta", "# beta"),
    ]


def test_an_artifact_that_doesnt_match_its_digest_is_skipped(tmp_path: Path):
    site = _site(tmp_path)
    (site / ".well-known" / "agent-skills" / "alpha" / "SKILL.md").write_text("changed")
    with _serve(site):
        found = find_at_url(SITE)
    assert found is not None and [name for name, _ in found] == ["beta"]


def test_a_skill_is_read_from_a_zip_archive(tmp_path: Path):
    site = tmp_path / "site"
    root = site / ".well-known" / "agent-skills"
    root.mkdir(parents=True)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as packed:
        packed.writestr("SKILL.md", "---\nname: gamma\n---\n# gamma\n")
    (root / "gamma.zip").write_bytes(buffer.getvalue())
    entry = {"name": "gamma", "type": "archive", "description": "", "url": "gamma.zip"}
    entry["digest"] = _digest(buffer.getvalue())
    (root / "index.json").write_text(json.dumps({"$schema": INDEX_SCHEMA, "skills": [entry]}))
    with _serve(site):
        assert find_at_url(SITE) == [("gamma", "---\nname: gamma\n---\n# gamma\n")]


def test_an_index_with_an_unknown_schema_isnt_read(tmp_path: Path):
    site = _site(tmp_path)
    index = _index(site)
    index["$schema"] = "https://schemas.agentskills.io/discovery/9.0.0/schema.json"
    (site / ".well-known" / "agent-skills" / "index.json").write_text(json.dumps(index))
    (site / "skill.md").write_text("---\nname: fallback\n---\n# fallback\n")
    with _serve(site):
        found = find_at_url(SITE)
    assert found is not None and [name for name, _ in found] == ["fallback"]


def test_a_skill_whose_name_isnt_allowed_is_skipped(tmp_path: Path):
    site = tmp_path / "site"
    root = site / ".well-known" / "agent-skills"
    (root / "ok").mkdir(parents=True)
    (root / "ok" / "SKILL.md").write_text("# ok\n")
    skills = [{"name": "../escape"}, {"name": "Upper"}, {"name": "ok"}]
    (root / "index.json").write_text(json.dumps({"skills": skills}))
    with _serve(site):
        assert find_at_url(SITE) == [("ok", "# ok\n")]
