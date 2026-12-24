#!/usr/bin/env python
"""Save data/published/note_draft.md as a Note draft. Never publish."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.note_post import (
    RESULT_FAILED,
    RESULT_POSTED_DRAFT,
    load_local_env,
    post_daily_note_draft,
)
from src.publish import DEFAULT_PUBLISH_DIR


def main() -> int:
    parser = argparse.ArgumentParser(description="Post the daily Note draft without publishing")
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Return exit code 1 when draft posting fails",
    )
    args = parser.parse_args()

    load_local_env(ROOT / ".env")
    publish_dir = args.out_dir or DEFAULT_PUBLISH_DIR
    status = post_daily_note_draft(publish_dir)
    print(f"note_post_result={status.result}")
    print(f"note_post_reason={status.reason}")
    if status.edit_url:
        print(f"note_edit_url={status.edit_url}")
    if args.strict and status.result == RESULT_FAILED:
        return 1
    if status.result == RESULT_POSTED_DRAFT:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
