"""
Tests for the skill files and Skills page that `skill.skills` publishes
"""

import contextlib
import io
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from great_docs._build import generated
from great_docs._project.layout import Layout
from great_docs._website.ai_agents import skill_md
from great_docs._website.ai_agents.skills import SkillsWriter
from great_docs.core import GreatDocs
from tests.support import make_project, reference_spec, write_config


@pytest.mark.parametrize("site_url", [None, "https://docs.example.org/pkg/"])
def test_selected_gitlab_repository_reaches_skill_metadata(
    tmp_path: Path, site_url: str | None
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "pkg"\n[project.urls]\nRepository = "https://github.com/stale/pkg"\n',
        encoding="utf-8",
    )
    repository_url = "https://code.example.org/gitlab/team/subteam/pkg"

    settings = {
        "repo": repository_url,
        "repo_provider": "gitlab",
        "repo_base_url": "https://code.example.org/gitlab",
    }
    if site_url:
        settings["site_url"] = site_url
    write_config(tmp_path, settings)
    docs = GreatDocs(project_path=tmp_path)
    docs.layout.build_dir.mkdir()
    project = make_project(docs)
    run = SimpleNamespace(project=project, api_spec=None, has_skills=False)

    generated.skills(run, docs._config, docs.layout)  # type: ignore[arg-type]

    skill = (docs.layout.build_dir / "skill.md").read_text(encoding="utf-8")
    page = (docs.layout.build_dir / "skills.qmd").read_text(encoding="utf-8")
    assert f"[Source code]({repository_url})" in skill
    assert f"npx skills add {site_url or repository_url}" in page
    assert "github.com/stale/pkg" not in skill + page
    if site_url:
        assert f"{site_url}skill.md" in page


def test_skill_md_comes_from_first_published_skill_when_first_entry_is_skipped(tmp_path: Path):
    _ = (tmp_path / "pyproject.toml").write_text('[project]\nname = "pkg"\n')
    reviewing = tmp_path / "skills" / "reviewing" / "SKILL.md"
    reviewing.parent.mkdir(parents=True)
    _ = reviewing.write_text("---\nname: reviewing\n---\n\n# Reviewing\n")
    _ = (tmp_path / "great-docs.yml").write_text(
        "skill:\n"
        "  skills:\n"
        "    - name: authoring\n"
        "      file: skills/authoring/SKILL.md\n"
        "    - name: reviewing\n"
        "      file: skills/reviewing/SKILL.md\n"
    )
    docs = GreatDocs(project_path=str(tmp_path))
    docs.layout.build_dir.mkdir()

    SkillsWriter(
        docs._config,
        docs.layout,
        make_project(docs).name,
        make_project(docs).manifest,
        make_project(docs).repository,
    ).write(None)

    page = (docs.layout.build_dir / "skills.qmd").read_text(encoding="utf-8")
    assert 'href="skill.md"' in page
    assert (docs.layout.build_dir / "skill.md").read_text(encoding="utf-8") == reviewing.read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize(("well_known", "published"), [(True, True), (False, False)])
def test_the_skills_step_records_whether_it_published_the_index(
    tmp_path: Path, well_known: bool, published: bool
):
    _ = (tmp_path / "pyproject.toml").write_text('[project]\nname = "pkg"\n')
    _ = (tmp_path / "great-docs.yml").write_text(
        f"skill:\n  well_known: {str(well_known).lower()}\n"
    )
    docs = GreatDocs(project_path=str(tmp_path))
    docs.layout.build_dir.mkdir()
    project = make_project(docs)
    run = SimpleNamespace(project=project, api_spec=None, has_skills=False)

    with contextlib.redirect_stdout(io.StringIO()):
        _ = generated.skills(run, docs._config, docs.layout)  # type: ignore[arg-type]

    assert run.has_skills is published


@pytest.mark.parametrize(
    ("settings", "has_reference", "links"),
    [
        ({}, True, ["llms.txt", "llms-full.txt"]),
        ({"enabled": False}, True, []),
        ({"full": "own.txt"}, False, ["llms-full.txt"]),
    ],
    ids=["generated", "disabled", "supplied"],
)
def test_generated_skill_links_the_published_llms_files(
    settings: dict[str, object], has_reference: bool, links: list[str], tmp_path: Path
):
    _ = (tmp_path / "pyproject.toml").write_text('[project]\nname = "json"\n')
    config = write_config(tmp_path, {"llms_txt": settings})
    api_block = {"package": "json", "sections": [{"title": "Core", "contents": ["dumps"]}]}
    spec = reference_spec(api_block if has_reference else None)

    skill = skill_md.compose(config, Layout.make(tmp_path), "json", {}, spec, repo_url=None)

    assert re.findall(r"^- \[(llms[-\w]*\.txt)\]", skill, flags=re.MULTILINE) == links
