#!/usr/bin/env python
"""Scrape SUUMO new-condo asking prices into data/published/new_condo_prices.json."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.new_condo import NEW_CONDO_PRICES_NAME, build_new_condo_prices
from src.scraper.suumo import DEFAULT_REQUEST_INTERVAL_SEC
from src.scraper.suumo_new import all_new_condo_searches, scrape_new_search_results

PUBLISH_DIR = ROOT / "data" / "published"
TOKYO = ZoneInfo("Asia/Tokyo")


def main() -> int:
    parser = argparse.ArgumentParser(description="Scrape SUUMO new condominium asking prices")
    parser.add_argument("--interval", type=float, default=DEFAULT_REQUEST_INTERVAL_SEC)
    parser.add_argument("--max-pages", type=int, default=20)
    parser.add_argument("--out-dir", type=Path, default=PUBLISH_DIR)
    parser.add_argument("--limit-areas", type=int, default=0)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    searches = all_new_condo_searches()
    if args.limit_areas > 0:
        searches = searches[: args.limit_areas]
    listings_by_ward = {}
    for ward, _code, url in searches:
        listings_by_ward[ward] = scrape_new_search_results(
            url,
            ward_name=ward,
            max_pages=args.max_pages,
            request_interval_sec=args.interval,
        )
        logging.info("new condos ward=%s priced=%s", ward, len(listings_by_ward[ward]))
    snapshot_date = datetime.now(TOKYO).date().isoformat()
    payload = build_new_condo_prices(listings_by_ward, snapshot_date)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    path = args.out_dir / NEW_CONDO_PRICES_NAME
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {path} listings={payload['listing_count']} priced={payload['priced_count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
