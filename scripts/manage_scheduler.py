"""Install / show / remove the Windows daily scrape scheduled task."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASK_NAME = "SUUMOPriceTrackerDaily"
NOTE_TASK_NAME = "SUUMONoteDraftPost"
BAT_PATH = ROOT / "scripts" / "run_daily.bat"
NOTE_BAT_PATH = ROOT / "scripts" / "post_note_draft.bat"
DEFAULT_TIME = "06:30"
DEFAULT_NOTE_TIME = "07:30"


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def install(time: str = DEFAULT_TIME, *, note_draft: bool = False) -> int:
    bat_path = NOTE_BAT_PATH if note_draft else BAT_PATH
    task_name = NOTE_TASK_NAME if note_draft else TASK_NAME
    if not bat_path.exists():
        print(f"missing bat: {bat_path}", file=sys.stderr)
        return 1
    # /RL HIGHEST helps when network access is restricted under some policies;
    # /F overwrites existing task.
    cmd = [
        "schtasks",
        "/Create",
        "/TN",
        task_name,
        "/TR",
        str(bat_path),
        "/SC",
        "DAILY",
        "/ST",
        time,
        "/RL",
        "LIMITED",
        "/F",
    ]
    result = _run(cmd)
    print(result.stdout.strip() or result.stderr.strip())
    return result.returncode


def status(*, note_draft: bool = False) -> int:
    task_name = NOTE_TASK_NAME if note_draft else TASK_NAME
    result = _run(["schtasks", "/Query", "/TN", task_name, "/V", "/FO", "LIST"])
    text = result.stdout.strip() or result.stderr.strip()
    print(text)
    return result.returncode


def remove(*, note_draft: bool = False) -> int:
    task_name = NOTE_TASK_NAME if note_draft else TASK_NAME
    result = _run(["schtasks", "/Delete", "/TN", task_name, "/F"])
    print(result.stdout.strip() or result.stderr.strip())
    return result.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage daily SUUMO scrape task")
    parser.add_argument("action", choices=("install", "status", "remove"))
    parser.add_argument("--time", default=None, help="Daily start time HH:MM")
    parser.add_argument(
        "--note",
        action="store_true",
        help="Manage the local Note draft fallback task instead of the scrape task",
    )
    args = parser.parse_args()
    default_time = DEFAULT_NOTE_TIME if args.note else DEFAULT_TIME
    run_time = args.time or default_time
    if args.action == "install":
        return install(run_time, note_draft=args.note)
    if args.action == "status":
        return status(note_draft=args.note)
    if args.action == "remove":
        return remove(note_draft=args.note)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
