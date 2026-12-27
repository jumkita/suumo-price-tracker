"""Safe rebase-and-push for the daily scrape workflow."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from src.git_sync import GitSyncError, push_with_rebase, run_git

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "daily_scrape.yml"


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "test")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "commit.gpgsign", "false")


def _commit_file(repo: Path, name: str, content: str, message: str) -> None:
    (repo / name).write_text(content, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-m", message)


def _clone(origin: Path, dest: Path) -> None:
    subprocess.run(
        ["git", "clone", str(origin), str(dest)],
        check=True,
        capture_output=True,
        text=True,
    )
    _git(dest, "config", "user.name", "test")
    _git(dest, "config", "user.email", "test@example.com")
    _git(dest, "config", "commit.gpgsign", "false")


def _setup_origin(tmp_path: Path) -> tuple[Path, Path, Path]:
    origin = tmp_path / "origin.git"
    seed = tmp_path / "seed"
    _init_repo(seed)
    _commit_file(seed, "README.md", "seed\n", "seed")
    subprocess.run(
        ["git", "clone", "--bare", str(seed), str(origin)],
        check=True,
        capture_output=True,
        text=True,
    )
    worker = tmp_path / "worker"
    other = tmp_path / "other"
    _clone(origin, worker)
    _clone(origin, other)
    return origin, worker, other


def test_run_git_rejects_force_push(tmp_path: Path) -> None:
    with pytest.raises(GitSyncError, match="force push is not allowed"):
        run_git(["push", "--force", "origin", "HEAD:main"], cwd=tmp_path)


def test_push_with_rebase_succeeds_when_remote_moved(tmp_path: Path) -> None:
    origin, worker, other = _setup_origin(tmp_path)

    _commit_file(other, "remote.txt", "from other\n", "remote change")
    _git(other, "push", "origin", "HEAD:main")

    _commit_file(worker, "local.txt", "from worker\n", "local daily prices")
    rejected = subprocess.run(
        ["git", "push", "origin", "HEAD:main"],
        cwd=worker,
        check=False,
        capture_output=True,
        text=True,
    )
    assert rejected.returncode != 0
    assert "fetch first" in (rejected.stderr + rejected.stdout).lower() or (
        "rejected" in (rejected.stderr + rejected.stdout).lower()
    )

    push_with_rebase(worker, remote="origin", branch="main", retry_sleep_sec=0)

    log = _git(origin, "log", "--oneline")
    assert "remote change" in log
    assert "local daily prices" in log
    names = _git(origin, "ls-tree", "-r", "main", "--name-only")
    assert "remote.txt" in names
    assert "local.txt" in names


def _commit_published(repo: Path, relative: str, content: str, message: str) -> None:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    _git(repo, "add", relative)
    _git(repo, "commit", "-m", message)


def test_push_with_rebase_keeps_generated_publish_files(tmp_path: Path) -> None:
    origin, worker, other = _setup_origin(tmp_path)

    _commit_published(
        other,
        "data/published/note_draft.json",
        '{"title":"remote draft"}\n',
        "remote note draft",
    )
    _commit_published(
        other,
        "data/published/buyer_prefs.json",
        '{"price_max_man":10000}\n',
        "remote prefs",
    )
    _git(other, "push", "origin", "HEAD:main")

    _commit_published(
        worker,
        "data/published/note_draft.json",
        '{"title":"scrape draft"}\n',
        "daily scrape",
    )
    _commit_published(
        worker,
        "data/published/buyer_prefs.json",
        '{"price_max_man":1}\n',
        "stale scrape prefs",
    )
    push_with_rebase(worker, remote="origin", branch="main", retry_sleep_sec=0)

    note = _git(origin, "show", "main:data/published/note_draft.json")
    prefs = _git(origin, "show", "main:data/published/buyer_prefs.json")
    assert "scrape draft" in note
    assert json.loads(prefs)["price_max_man"] == 10000


def test_push_with_rebase_aborts_on_conflict(tmp_path: Path) -> None:
    origin, worker, other = _setup_origin(tmp_path)

    _commit_file(other, "README.md", "other version\n", "other edit")
    _git(other, "push", "origin", "HEAD:main")
    remote_head = _git(origin, "rev-parse", "main")

    _commit_file(worker, "README.md", "worker version\n", "worker edit")
    with pytest.raises(GitSyncError, match="rebase onto origin/main failed"):
        push_with_rebase(worker, remote="origin", branch="main", retry_sleep_sec=0)

    assert _git(origin, "rev-parse", "main") == remote_head
    status = _git(worker, "status", "--porcelain")
    assert "rebase" not in status.lower()
    rebase_dir = worker / ".git" / "rebase-merge"
    rebase_apply = worker / ".git" / "rebase-apply"
    assert not rebase_dir.exists()
    assert not rebase_apply.exists()


def test_daily_workflow_rebases_before_push() -> None:
    text = WORKFLOW_PATH.read_text(encoding="utf-8")
    assert "fetch-depth: 0" in text
    assert "python scripts/push_with_rebase.py" in text
    assert "git push --force" not in text
    assert "git push -f" not in text
    assert "--force-with-lease" not in text
