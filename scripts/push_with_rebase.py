#!/usr/bin/env python
"""Fetch, rebase onto the remote branch, then push. Never force-push."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.git_sync import (
    DEFAULT_BRANCH,
    DEFAULT_REMOTE,
    MAX_PUSH_ATTEMPTS,
    GitSyncError,
    push_with_rebase,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rebase onto the remote branch and push without force",
    )
    parser.add_argument("--remote", default=DEFAULT_REMOTE)
    parser.add_argument("--branch", default=DEFAULT_BRANCH)
    parser.add_argument("--repo", type=Path, default=ROOT)
    parser.add_argument("--max-attempts", type=int, default=MAX_PUSH_ATTEMPTS)
    args = parser.parse_args()

    try:
        push_with_rebase(
            args.repo,
            remote=args.remote,
            branch=args.branch,
            max_attempts=args.max_attempts,
        )
    except GitSyncError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"pushed {args.remote}/{args.branch} after rebase")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
