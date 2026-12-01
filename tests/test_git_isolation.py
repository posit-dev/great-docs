"""Isolation of the test session's git commands from the invoking repository"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _git(repo: Path, *args: str) -> str:
    """
    Run git in a directory

    Parameters
    ----------
    repo
        The working directory for git.
    *args
        The git arguments.

    Returns
    -------
    :
        The standard output without surrounding whitespace.
    """
    result = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def _state(repo: Path) -> tuple[str, str]:
    """
    Record the refs and local configuration of a repository

    Parameters
    ----------
    repo
        The repository to inspect.

    Returns
    -------
    :
        The refs with their objects, and the local configuration.
    """
    refs = _git(repo, "for-each-ref", "--format=%(refname) %(objectname)")
    return refs, _git(repo, "config", "--local", "--list")


def test_git_in_a_temporary_directory_uses_its_own_repository(tmp_path: Path):
    # These writes would land in the invoking repository if `GIT_DIR` leaked in.
    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "config", "user.email", "t@t.co")
    _git(tmp_path, "commit", "--allow-empty", "-m", "first")
    _git(tmp_path, "tag", "v0.1.0")

    git_dir = Path(_git(tmp_path, "rev-parse", "--absolute-git-dir"))
    assert git_dir.resolve() == (tmp_path / ".git").resolve()


def test_an_inherited_git_dir_leaves_its_repository_untouched(tmp_path: Path):
    # `git rebase --exec` runs the suite with `GIT_DIR` set to the repository
    # being rebased.
    victim = tmp_path / "victim"
    victim.mkdir()
    _git(victim, "init")
    _git(
        victim, "-c", "user.name=v", "-c", "user.email=v@v.co", "commit", "--allow-empty", "-m", "v"
    )
    before = _state(victim)

    test = f"{Path(__file__).name}::test_git_in_a_temporary_directory_uses_its_own_repository"
    result = subprocess.run(
        [sys.executable, "-m", "pytest", f"tests/{test}", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        env={**os.environ, "GIT_DIR": str(victim / ".git")},
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert _state(victim) == before
