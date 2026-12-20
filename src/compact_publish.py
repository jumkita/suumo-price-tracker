"""Write compact published JSON used by the map, trends, and visit alerts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.history import load_daily_payload, load_dated_payloads
from src.market_trend import MARKET_TREND_NAME, build_market_trend
from src.property_history import iter_linked_snapshots
from src.ward_stats import (
    LISTINGS_INDEX_NAME,
    LISTINGS_INDEX_SCHEMA_VERSION,
    WARD_UNIT_PRICES_NAME,
    build_listings_index,
    build_ward_unit_prices,
)

DATED_INDEX_PREFIX = "listings_index_"


def dated_index_name(snapshot_date: str) -> str:
    return f"{DATED_INDEX_PREFIX}{snapshot_date}.json"


def build_price_index(
    payload: dict[str, Any],
    unit_ids: dict[str, str] | None = None,
) -> dict[str, Any]:
    listings_index = build_listings_index(payload, unit_ids)
    prices = {
        str(item["listing_id"]): item["price_man"]
        for item in listings_index["listings"]
        if item.get("listing_id") and item.get("price_man") is not None
    }
    return {
        "schema_version": LISTINGS_INDEX_SCHEMA_VERSION,
        "snapshot_date": str(payload.get("snapshot_date") or ""),
        "prices": prices,
    }


def _write_json(path: Path, payload: dict[str, Any]) -> Path:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return path


def _needs_rewrite(path: Path) -> bool:
    """Missing or older-schema dated indexes are rebuilt so ids match the current index."""
    if not path.exists():
        return True
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return True
    return existing.get("schema_version") != LISTINGS_INDEX_SCHEMA_VERSION


def write_compact_artifacts(publish_dir: Path) -> dict[str, Path]:
    latest = load_daily_payload(publish_dir / "daily_prices.json")
    if latest is None:
        raise RuntimeError("daily_prices.json not found; export first")
    snapshot_date = str(latest.get("snapshot_date") or "")
    payloads = load_dated_payloads(publish_dir)

    latest_units: dict[str, str] = {}
    for payload, units in iter_linked_snapshots(payloads):
        day = str(payload.get("snapshot_date") or "")
        if not day:
            continue
        if day == snapshot_date:
            latest_units = units
        dated_path = publish_dir / dated_index_name(day)
        if day == snapshot_date or _needs_rewrite(dated_path):
            _write_json(dated_path, build_price_index(payload, units))

    written = {
        "listings_index": _write_json(
            publish_dir / LISTINGS_INDEX_NAME,
            build_listings_index(latest, latest_units),
        ),
        "ward_unit_prices": _write_json(
            publish_dir / WARD_UNIT_PRICES_NAME,
            build_ward_unit_prices(latest),
        ),
    }
    if snapshot_date:
        latest_dated = publish_dir / dated_index_name(snapshot_date)
        if not latest_units:
            _write_json(latest_dated, build_price_index(latest))
        written["listings_index_dated"] = latest_dated

    trend = build_market_trend(publish_dir, payloads=payloads)
    written["market_trend"] = _write_json(publish_dir / MARKET_TREND_NAME, trend)
    return written
