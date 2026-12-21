#!/usr/bin/env python
"""Build transaction_unit_prices.json from an official MLIT CSV."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.transaction_prices import (
    TRANSACTION_PRICES_NAME,
    build_transaction_unit_prices,
    load_transaction_csv,
)

MLIT_DIR = ROOT / "data" / "mlit"
PUBLISH_DIR = ROOT / "data" / "published"


def default_csv_path() -> Path:
    candidates = sorted(MLIT_DIR.rglob("Tokyo_*.csv"))
    if candidates:
        return candidates[-1]
    return MLIT_DIR / "Tokyo.csv"


def main() -> int:
    parser = argparse.ArgumentParser(description="Aggregate MLIT condominium transaction prices")
    parser.add_argument("--csv", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=PUBLISH_DIR)
    parser.add_argument("--period-from", default="2025年第3四半期")
    parser.add_argument("--period-to", default="2026年第2四半期")
    args = parser.parse_args()
    csv_path = args.csv or default_csv_path()
    if not csv_path.exists():
        print(
            "取引価格CSVがありません。"
            "不動産情報ライブラリで東京都・不動産取引価格情報・中古マンション等をダウンロードし、"
            f"{csv_path} に置いてから再実行してください。"
        )
        return 1
    payload = build_transaction_unit_prices(
        load_transaction_csv(csv_path),
        period_from=args.period_from,
        period_to=args.period_to,
    )
    args.out_dir.mkdir(parents=True, exist_ok=True)
    path = args.out_dir / TRANSACTION_PRICES_NAME
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(
        f"wrote {path} transactions={payload['transaction_count']} "
        f"period={payload['period_from']}..{payload['period_to']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
