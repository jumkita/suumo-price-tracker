#!/usr/bin/env python
"""Export local SQLite snapshots to data/published/*.json."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.compact_publish import write_compact_artifacts
from src.daily_insight import previous_payload, write_insight_files
from src.note_draft import write_note_files
from src.history import write_history
from src.publish import DEFAULT_PUBLISH_DIR, publish_daily


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish daily prices JSON")
    parser.add_argument("--date", type=str, default=None, help="YYYY-MM-DD")
    parser.add_argument("--db", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=None)
    args = parser.parse_args()

    snapshot_date = date.fromisoformat(args.date) if args.date else None
    publish_dir = args.out_dir or DEFAULT_PUBLISH_DIR
    dated, latest, payload = publish_daily(
        snapshot_date=snapshot_date,
        db_path=args.db,
        publish_dir=publish_dir,
    )
    history_path = write_history(publish_dir)
    previous = previous_payload(publish_dir, str(payload["snapshot_date"]))
    insight_json, insight_md = write_insight_files(publish_dir, payload, previous)
    compact_paths = write_compact_artifacts(publish_dir)
    note_json, note_md = write_note_files(publish_dir, payload, previous)
    print(
        f"wrote {dated} and {latest} "
        f"(configs={payload['config_count']} listings={payload['listing_count']})"
    )
    print(f"wrote {history_path}")
    print(f"wrote {insight_json} and {insight_md}")
    print(f"wrote {note_json} and {note_md}")
    for label, path in compact_paths.items():
        print(f"wrote {label}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
