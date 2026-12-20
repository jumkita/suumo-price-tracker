"""Local Streamlit persistence for watchlist and last visit date."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from src.ward_stats import IndexListing

DEFAULT_WATCH_PATH = Path(__file__).resolve().parent.parent / "data" / "local_watch.json"
SUUMO_KEY_PATTERN = re.compile(r"nc_(\d+)")
# last_seen_date is joined into the dated index file name, so only plain dates pass.
ISO_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")


def _suumo_key(text: str) -> str:
    match = SUUMO_KEY_PATTERN.search(text or "")
    return f"nc_{match.group(1)}" if match else ""


def _iso_date_or_empty(value: object) -> str:
    text = str(value or "")
    return text if ISO_DATE_PATTERN.fullmatch(text) else ""


def load_local_watch(path: Path | None = None) -> dict[str, Any]:
    watch_path = path or DEFAULT_WATCH_PATH
    empty: dict[str, Any] = {"last_seen_date": "", "items": []}
    if not watch_path.exists():
        return empty
    try:
        payload = json.loads(watch_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return empty
    if not isinstance(payload, dict):
        return empty
    items = payload.get("items")
    return {
        "last_seen_date": _iso_date_or_empty(payload.get("last_seen_date")),
        "items": items if isinstance(items, list) else [],
    }


def save_local_watch(payload: dict[str, Any], path: Path | None = None) -> Path:
    watch_path = path or DEFAULT_WATCH_PATH
    watch_path.parent.mkdir(parents=True, exist_ok=True)
    watch_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return watch_path


def toggle_watch_item(
    payload: dict[str, Any],
    *,
    listing_id: str,
    name: str,
    ward: str,
    url: str,
    snapshot_date: str,
    price_man: int | None,
) -> dict[str, Any]:
    items = list(payload.get("items") or [])
    existing = next((item for item in items if item.get("id") == listing_id), None)
    if existing is not None:
        items = [item for item in items if item.get("id") != listing_id]
    else:
        trail = []
        if snapshot_date and price_man is not None:
            trail.append({"day": snapshot_date, "price": price_man})
        items.append(
            {
                "id": listing_id,
                "name": name,
                "ward": ward,
                "url": url,
                "trail": trail,
            }
        )
    payload = {**payload, "items": items}
    return payload


def relink_watch_items(payload: dict[str, Any], listings: list[IndexListing]) -> dict[str, Any]:
    """Point saved items at today's unit id and URL so agency switches keep the trail.

    Items saved before unit ids existed carry a SUUMO nc_ key, so the saved id and URL
    are also matched against each listing's current URL.
    """
    by_id = {item.listing_id: item for item in listings}
    by_suumo_key = {_suumo_key(item.url): item for item in listings if _suumo_key(item.url)}
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for saved in payload.get("items") or []:
        saved_id = str(saved.get("id") or "")
        current = (
            by_id.get(saved_id)
            or by_suumo_key.get(_suumo_key(saved_id))
            or by_suumo_key.get(_suumo_key(str(saved.get("url") or "")))
        )
        if current is not None:
            saved = {**saved, "id": current.listing_id, "url": current.url or saved.get("url")}
        item_id = str(saved.get("id") or "")
        if item_id in seen:
            continue
        seen.add(item_id)
        items.append(saved)
    return {**payload, "items": items}


def update_watch_trails(
    payload: dict[str, Any],
    prices: dict[str, int],
    snapshot_date: str,
) -> dict[str, Any]:
    items = []
    for item in payload.get("items") or []:
        listing_id = str(item.get("id") or "")
        trail = list(item.get("trail") or [])
        price = prices.get(listing_id)
        if snapshot_date and price is not None:
            if not trail or trail[-1].get("day") != snapshot_date:
                trail.append({"day": snapshot_date, "price": price})
            else:
                trail[-1] = {"day": snapshot_date, "price": price}
        items.append({**item, "trail": trail})
    return {**payload, "items": items}
