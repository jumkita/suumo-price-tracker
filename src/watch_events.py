"""Detect price drops since the visitor last opened the dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.buyer_prefs import BuyerPrefs
from src.diff import is_suspect_change
from src.ward_stats import IndexListing, listing_matches_prefs, listings_from_index


@dataclass(frozen=True)
class WatchDrop:
    listing_id: str
    ward: str
    name: str
    old_price_man: int
    new_price_man: int
    url: str

    @property
    def delta_man(self) -> int:
        return self.new_price_man - self.old_price_man


def _by_id(listings: list[IndexListing]) -> dict[str, IndexListing]:
    return {item.listing_id: item for item in listings if item.listing_id}


def _previous_prices(previous_index: dict[str, Any]) -> dict[str, int]:
    prices = previous_index.get("prices")
    if isinstance(prices, dict):
        out: dict[str, int] = {}
        for listing_id, price in prices.items():
            if price is None:
                continue
            out[str(listing_id)] = int(price)
        return out
    return {
        item.listing_id: item.price_man
        for item in listings_from_index(previous_index)
        if item.listing_id and item.price_man is not None
    }


def drops_since_last_visit(
    current_index: dict[str, Any],
    previous_index: dict[str, Any] | None,
    *,
    last_seen_date: str | None,
    prefs: BuyerPrefs | None = None,
) -> list[WatchDrop]:
    """Return pref-matching drops after last_seen_date.

    First visit (no last_seen_date) and same-day revisits return no rows.
    """
    snapshot_date = str(current_index.get("snapshot_date") or "")
    if not last_seen_date or not snapshot_date or last_seen_date >= snapshot_date:
        return []
    if previous_index is None:
        return []
    previous_date = str(previous_index.get("snapshot_date") or "")
    if previous_date and previous_date != last_seen_date:
        # Caller should pass the index for last_seen_date. A mismatched file is ignored.
        return []

    current_rows = listings_from_index(current_index)
    previous_prices = _previous_prices(previous_index)
    active_prefs = prefs or BuyerPrefs()
    drops: list[WatchDrop] = []
    for item in current_rows:
        previous_price = previous_prices.get(item.listing_id)
        if previous_price is None or item.price_man is None:
            continue
        if item.price_man >= previous_price:
            continue
        if is_suspect_change(previous_price, item.price_man):
            continue
        if not listing_matches_prefs(item, active_prefs, snapshot_date):
            continue
        drops.append(
            WatchDrop(
                listing_id=item.listing_id,
                ward=item.ward,
                name=item.name,
                old_price_man=previous_price,
                new_price_man=item.price_man,
                url=item.url,
            )
        )
    drops.sort(key=lambda row: (row.delta_man, row.name))
    return drops
