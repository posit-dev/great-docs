"""
Build log package details and configuration writes during preparation
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any
from unittest.mock import DEFAULT, patch

import pytest

from great_docs import GreatDocs
from great_docs._build import pipeline, site, watch
from great_docs._build.log import BuildLog
from great_docs._build.pipeline import Run
from great_docs._build.steps import BuildError
from great_docs._website import quarto_yml
from tests.support import make_run, stubbed_build, write_config, write_pyproject


def _header_log(root: Path) -> BuildLog:
    """
    Create a header log for an uninstalled package in `root`

    Parameters
    ----------
    root
        The project directory.

    Returns
    -------
    :
        The build log, with its header's package details.
    """
    write_pyproject(root, "header-demo-pkg")
    package = root / "header_demo_pkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    write_config(root)
    docs = GreatDocs(str(root))
    return pipeline._make_log(make_run(docs), docs._config, docs.layout)


def test_header_shows_no_version_for_an_uninstalled_package(tmp_path: Path):
    log = _header_log(tmp_path)

    assert log.package_name == "header-demo-pkg"
    assert log.package_version == ""
    assert log.package_location == str(tmp_path / "header_demo_pkg")


def test_header_shows_the_package_directory_without_git(tmp_path: Path):
    with patch("great_docs._build.pipeline.subprocess.run", side_effect=FileNotFoundError):
        log = _header_log(tmp_path)

    assert log.package_location == str(tmp_path / "header_demo_pkg")


def _versioned_docs(root: Path) -> GreatDocs:
    """
    Create a versioned project with an initial build configuration

    Parameters
    ----------
    root
        The project directory.

    Returns
    -------
    :
        The project, configured with versions `0.2` and `0.1`.
    """
    write_config(root, {"versions": ["0.2", "0.1"]})
    docs = GreatDocs(str(root))
    docs.layout.build_dir.mkdir(parents=True)
    quarto_yml.write_initial(docs.layout.build_dir)
    return docs


def _set_title(run: Run, *args: object, **kwargs: object) -> object:
    """
    Set the prepared site's title without writing configuration

    Parameters
    ----------
    run
        The current build.
    *args
        Further arguments of the step, ignored here.
    **kwargs
        Keyword arguments of the step, ignored here.

    Returns
    -------
    :
        `DEFAULT`, so the stub returns its configured value.
    """
    run.quarto_config["website"] = {"title": "Prepared"}
    return DEFAULT


def test_versioned_build_renders_each_version_from_the_configuration_in_memory(tmp_path: Path):
    docs = _versioned_docs(tmp_path)
    initial = quarto_yml.read(docs.layout.build_dir)
    seen: dict[str, Any] = {}

    def versioned_build(*args: object, **kwargs: Any) -> dict[str, Any]:
        seen["written"] = quarto_yml.read(docs.layout.build_dir)
        seen["passed"] = kwargs["quarto_config"]
        return {"success": False, "errors": [], "versions_built": []}

    with (
        stubbed_build() as stubs,
        patch("great_docs._versions.build.run_versioned_build", side_effect=versioned_build),
        pytest.raises(BuildError),
    ):
        stubs.steps["content.assets"].side_effect = _set_title
        docs.build(refresh=False)

    # Preparation passes the finished configuration in memory and leaves the file unchanged.
    assert seen["written"] == initial
    assert seen["passed"]["website"] == {"title": "Prepared"}


def test_bypass_omits_restore_and_save_and_writes_page_metadata(tmp_path: Path) -> None:
    write_pyproject(tmp_path, "sample")
    write_config(tmp_path, {"freeze": True, "reference": False, "pre_render": ["prepare.py"]})
    (tmp_path / "index.qmd").write_text("---\ntitle: Home\n---\n\nFind the example.\n")
    (tmp_path / "prepare.py").write_text("")
    docs = GreatDocs(str(tmp_path))
    docs.layout.freeze_dir.mkdir()
    saved_page = docs.layout.freeze_dir / "index" / "execute-results"
    saved_page.mkdir(parents=True)
    cache = saved_page / "html.json"
    cache.write_bytes(b"saved")

    with (
        stubbed_build(
            run=("prepare.build_directory", "content.assets", "site.update_quarto_config")
        ),
        patch.object(pipeline.finish, "save_freeze_cache", autospec=True) as save,
        patch.object(pipeline.freeze, "_authored_hash", autospec=True) as authored_hash,
    ):
        docs.build(no_freeze=True)

    config = quarto_yml.read(docs.layout.build_dir)
    assert config["project"]["pre-render"] == "_gd_scripts/prepare.py"
    assert not (docs.layout.build_dir / "_gd_scripts" / "restore-freeze.py").exists()
    page = (docs.layout.build_dir / "index.qmd").read_text()
    assert "Find the example." in page
    assert "open-graph:\n  title: Home | sample" in page
    assert cache.read_bytes() == b"saved"
    save.assert_not_called()
    authored_hash.assert_not_called()


def test_freeze_preparation_of_a_versioned_project_writes_the_configuration(tmp_path: Path):
    docs = _versioned_docs(tmp_path)
    log = BuildLog(stream=io.StringIO())

    with stubbed_build() as stubs:
        stubs.steps["content.assets"].side_effect = _set_title
        pipeline.prepare_for_freeze(docs._config, docs.layout, log, remote=docs._remote)

    assert quarto_yml.read(docs.layout.build_dir)["website"] == {"title": "Prepared"}


@pytest.mark.parametrize("gitlab_ci", [None, "false", "true"])
@pytest.mark.parametrize("explicit", [None, "https://docs.example.org/package/"])
def test_gitlab_pages_url_is_a_build_default_without_changing_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gitlab_ci: str | None, explicit: str | None
) -> None:
    settings = {
        "site_url": explicit,
        "seo": {"canonical": {"base_url": "https://canonical.example.org/package/"}},
    }
    write_config(tmp_path, settings)
    monkeypatch.setenv("CI_PAGES_URL", "https://team.gitlab.io/group/package/")
    if gitlab_ci is None:
        monkeypatch.delenv("GITLAB_CI", raising=False)
    else:
        monkeypatch.setenv("GITLAB_CI", gitlab_ci)
    docs = GreatDocs(str(tmp_path))
    original = docs._config
    configured = site.with_ci_site_url(original)
    expected = explicit or (
        "https://team.gitlab.io/group/package/" if gitlab_ci == "true" else None
    )
    assert configured.site_url == expected
    assert configured.canonical_base_url == "https://canonical.example.org/package/"
    assert configured.user_settings == settings
    assert original.site_url == explicit
    assert docs.layout.load_config().site_url == explicit


@pytest.mark.parametrize("mode", ["build", "freeze", "watch", "watch-no-freeze"])
def test_gitlab_pages_addresses_reach_build_freeze_and_watch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    from great_docs._project.remote import OfflineRemote

    write_config(
        tmp_path,
        {"seo": {"canonical": {"base_url": "https://canonical.example.org/"}}},
    )
    monkeypatch.setenv("GITLAB_CI", "true")
    monkeypatch.setenv("CI_PAGES_URL", "https://team.gitlab.io/package/")
    docs = GreatDocs(str(tmp_path))
    docs._remote = OfflineRemote()
    docs.layout.build_dir.mkdir(parents=True)
    quarto_yml.write_initial(docs.layout.build_dir)

    def rebuild_once(
        layout: Any,
        env: Any,
        rebuild: Any,
        *args: Any,
        inputs: watch.WatchInputs | None = None,
        port: int | None = None,
        no_execute: bool = False,
        no_freeze: bool = False,
    ) -> None:
        rebuild(layout)

    with stubbed_build() as stubs, patch("great_docs._build.watch.serve", side_effect=rebuild_once):
        if mode == "freeze":
            pipeline.prepare_for_freeze(
                docs._config, docs.layout, BuildLog(stream=io.StringIO()), remote=docs._remote
            )
        else:
            docs.build(
                watch=mode.startswith("watch"), refresh=False, no_freeze=mode == "watch-no-freeze"
            )
        calls = stubs.steps["content.assets"].call_args_list

    assert len(calls) == (2 if mode.startswith("watch") else 1)
    for call in calls:
        current, configured = call.args[:2]
        assert current.no_freeze is (mode == "watch-no-freeze")
        assert current.identity.url == "https://team.gitlab.io/package/"
        assert current.identity.base_url == "https://canonical.example.org/"
        assert configured.site_url == current.identity.url
    assert docs._config.site_url is None
    assert "site_url" not in docs._config.user_settings
