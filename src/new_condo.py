"""Aggregate SUUMO new-condo asking prices separately from used listings."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from src.scraper.suumo_new import NewCondoListing
from src.town_address import town_key, town_names
from src.unit_price import mean_or_none, median_or_none, round_unit_price, tsubo_unit_price_man
from src.wards import TOKYO_23_WARDS, TOKYO_CITIES, area_code_for, classify_tokyo_area

NEW_CONDO_PRICES_NAME = "new_condo_prices.json"


@dataclass(frozen=True)
class NewCondoRow:
    listing_id: str
    ward: str
    town: str
    name: str
    price_man: int
    area_sqm: float
    tsubo_man: float | None
    layout: str
    url: str
    unit_type: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def new_condo_row(listing: NewCondoListing, ward: str) -> NewCondoRow:
    names = set(town_names(area_code_for(ward)))
    return NewCondoRow(
        listing_id=listing.listing_id,
        ward=ward,
        town=town_key(listing.address, names),
        name=listing.name,
        price_man=listing.price_man,
        area_sqm=listing.area_sqm,
        tsubo_man=round_unit_price(tsubo_unit_price_man(listing.price_man, listing.area_sqm)),
        layout=listing.layout,
        url=listing.url,
        unit_type=listing.unit_type,
    )


def _ward_row(ward: str, items: list[NewCondoRow]) -> dict[str, Any]:
    units = [item.tsubo_man for item in items if item.tsubo_man is not None]
    return {
        "ward": ward,
        "kind": classify_tokyo_area(ward),
        "listing_count": len(items),
        "priced_count": len(units),
        "mean_man": round_unit_price(mean_or_none(units)),
        "median_man": round_unit_price(median_or_none(units)),
    }


def build_new_condo_prices(
    listings_by_ward: dict[str, list[NewCondoListing]],
    snapshot_date: str,
) -> dict[str, Any]:
    rows: list[NewCondoRow] = []
    for ward, listings in listings_by_ward.items():
        rows.extend(new_condo_row(item, ward) for item in listings)
    grouped: dict[str, list[NewCondoRow]] = {}
    for item in rows:
        grouped.setdefault(item.ward, []).append(item)
    ward_names = [name for name, _code in (*TOKYO_23_WARDS, *TOKYO_CITIES)]
    wards = [_ward_row(ward, grouped.get(ward, [])) for ward in ward_names]
    units = [item.tsubo_man for item in rows if item.tsubo_man is not None]
    return {
        "schema_version": 1,
        "snapshot_date": snapshot_date,
        "listing_count": len(rows),
        "priced_count": len(units),
        "mean_man": round_unit_price(mean_or_none(units)),
        "median_man": round_unit_price(median_or_none(units)),
        "wards": wards,
        "listings": [item.to_dict() for item in rows],
    }


def new_condo_ward_map(payload: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not payload:
        return {}
    return {
        str(row.get("ward") or ""): row
        for row in payload.get("wards") or []
        if row.get("ward")
    }
