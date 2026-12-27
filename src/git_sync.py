"""Push local commits after rebasing onto the remote branch. Never force-push."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_REMOTE = "origin"
DEFAULT_BRANCH = "main"
MAX_PUSH_ATTEMPTS = 5
MAX_REBASE_CONFLICT_ROUNDS = 8
RETRY_SLEEP_SEC = 3.0
FORBIDDEN_PUSH_FLAGS = frozenset(
    {
        "--force",
        "-f",
        "--force-with-lease",
        "--force-if-includes",
    }
)
REJECTED_PUSH_MARKERS = (
    "fetch first",
    "non-fast-forward",
    "[rejected]",
    "failed to push some refs",
)
GENERATED_PUBLISH_PREFIXES = (
    "data/published/daily_prices",
    "data/published/listings_index",
    "data/published/ward_unit_prices.json",
    "data/published/market_trend.json",
    "data/published/new_condo_prices.json",
    "data/published/transaction_unit_prices.json",
    "data/published/price_history.json",
    "data/published/daily_insight.",
    "data/published/note_draft",
    "data/published/note_post_status.json",
)
KEEP_REMOTE_PATHS = frozenset({"data/published/buyer_prefs.json"})


class GitSyncError(RuntimeError):
    """Raised when fetch, rebase, or push cannot complete safely."""


def _combined_output(result: subprocess.CompletedProcess[str]) -> str:
    return f"{result.stdout or ''}{result.stderr or ''}"


def run_git(
    args: list[str],
    *,
    cwd: Path,
    check: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    if any(flag in FORBIDDEN_PUSH_FLAGS for flag in args):
        raise GitSyncError("force push is not allowed")
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    if check and result.returncode != 0:
        detail = _combined_output(result).strip()
        raise GitSyncError(f"git {' '.join(args)} failed: {detail}")
    return result


def _conflicted_files(cwd: Path) -> list[str]:
    result = run_git(
        ["diff", "--name-only", "--diff-filter=U"],
        cwd=cwd,
        check=False,
    )
    return [
        line.strip().replace("\\", "/")
        for line in result.stdout.splitlines()
        if line.strip()
    ]


def _is_generated_publish_path(path: str) -> bool:
    return any(path == prefix or path.startswith(prefix) for prefix in GENERATED_PUBLISH_PREFIXES)


def _resolve_generated_rebase_conflicts(cwd: Path) -> bool:
    conflicted = _conflicted_files(cwd)
    if not conflicted:
        return False
    for path in conflicted:
        if path in KEEP_REMOTE_PATHS:
            run_git(["checkout", "--ours", "--", path], cwd=cwd)
            run_git(["add", "--", path], cwd=cwd)
            continue
        if _is_generated_publish_path(path):
            run_git(["checkout", "--theirs", "--", path], cwd=cwd)
            run_git(["add", "--", path], cwd=cwd)
            continue
        return False
    return True


def _rebase_continue(cwd: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["GIT_EDITOR"] = f'"{sys.executable}" -c "raise SystemExit(0)"'
    return run_git(["rebase", "--continue"], cwd=cwd, check=False, env=env)


def rebase_onto_remote(cwd: Path, *, remote: str, branch: str) -> None:
    run_git(["fetch", remote, branch], cwd=cwd)
    rebase = run_git(["rebase", f"{remote}/{branch}"], cwd=cwd, check=False)
    if rebase.returncode == 0:
        return
    for _ in range(MAX_REBASE_CONFLICT_ROUNDS):
        if not _resolve_generated_rebase_conflicts(cwd):
            break
        rebase = _rebase_continue(cwd)
        if rebase.returncode == 0:
            return
        if not _conflicted_files(cwd):
            break
    run_git(["rebase", "--abort"], cwd=cwd, check=False)
    detail = _combined_output(rebase).strip()
    raise GitSyncError(f"rebase onto {remote}/{branch} failed: {detail}")


def _push_was_rejected(output: str) -> bool:
    lowered = output.lower()
    return any(marker in lowered for marker in REJECTED_PUSH_MARKERS)


def push_with_rebase(
    cwd: Path,
    *,
    remote: str = DEFAULT_REMOTE,
    branch: str = DEFAULT_BRANCH,
    max_attempts: int = MAX_PUSH_ATTEMPTS,
    retry_sleep_sec: float = RETRY_SLEEP_SEC,
) -> None:
    if max_attempts < 1:
        raise GitSyncError("max_attempts must be at least 1")

    last_error = ""
    for attempt in range(1, max_attempts + 1):
        rebase_onto_remote(cwd, remote=remote, branch=branch)
        push = run_git(["push", remote, f"HEAD:{branch}"], cwd=cwd, check=False)
        if push.returncode == 0:
            return
        last_error = _combined_output(push).strip()
        if not _push_was_rejected(last_error) or attempt == max_attempts:
            raise GitSyncError(f"git push failed: {last_error}")
        time.sleep(retry_sleep_sec * attempt)

    raise GitSyncError(f"git push failed after retries: {last_error}")
