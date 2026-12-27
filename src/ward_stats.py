"""Ward-level tsubo unit-price aggregation and compact listing index."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

from src.buyer_prefs import BuyerPrefs, layout_matches
from src.listing_display import built_age_years, parse_built_year, ward_label
from src.listing_fields import parse_walk_minutes
from src.scraper.suumo import listing_key
from src.town_address import align_town_to_geo, geo_town_stems, town_key, town_names
from src.unit_price import (
    mean_or_none,
    median_or_none,
    round_unit_price,
    tsubo_unit_price_man,
)
from src.wards import TOKYO_23_WARDS, TOKYO_CITIES, area_code_for, classify_tokyo_area

LISTINGS_INDEX_NAME = "listings_index.json"
WARD_UNIT_PRICES_NAME = "ward_unit_prices.json"
# Version 2: listing_id is the linked physical-unit id instead of the raw SUUMO key.
# Version 3: units follow the town-level address / core-layout duplicate rule.
# Version 4: a SUUMO ID whose fingerprint changed is re-linked by fingerprint first.
# Dated indexes from older versions are rebuilt, or visit alerts compare differently
# linked units.
LISTINGS_INDEX_SCHEMA_VERSION = 4


@dataclass(frozen=True)
class IndexListing:
    """One listing in the compact index.

    listing_id is the physical-unit id from PropertyHistories when the publisher
    linked histories, so it survives agency switches; otherwise the SUUMO nc_ key.
    """

    listing_id: str
    ward: str
    name: str
    price_man: int | None
    area_sqm: float | None
    tsubo_man: float | None
    built_year: str
    walk_minutes: int | None
    layout: str
    url: str
    town: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class WardUnitPrice:
    ward: str
    kind: str
    listing_count: int
    priced_count: int
    mean_man: float | None
    median_man: float | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _as_int(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def index_listing_from_dict(
    item: dict[str, Any],
    ward_name: str,
    *,
    listing_id: str = "",
) -> IndexListing:
    url = str(item.get("url") or "")
    property_id = str(item.get("property_id") or item.get("listing_id") or "")
    price_man = _as_int(item.get("price_man"))
    area_sqm = _as_float(item.get("area_sqm"))
    walk = item.get("walk_minutes")
    walk_minutes = _as_int(walk)
    if walk_minutes is None:
        walk_minutes = parse_walk_minutes(str(item.get("station") or ""))
    tsubo_man = _as_float(item.get("tsubo_man"))
    if tsubo_man is None:
        tsubo_man = round_unit_price(tsubo_unit_price_man(price_man, area_sqm))
    ward = ward_label(ward_name or str(item.get("ward") or ""))
    town = str(item.get("town") or "")
    if not town:
        names = set(town_names(area_code_for(ward)))
        town = town_key(str(item.get("address") or ""), names)
    return IndexListing(
        listing_id=listing_id or listing_key(url, property_id),
        ward=ward,
        name=str(item.get("name") or ""),
        price_man=price_man,
        area_sqm=area_sqm,
        tsubo_man=tsubo_man,
        built_year=str(item.get("built_year") or ""),
        walk_minutes=walk_minutes,
        layout=str(item.get("layout") or ""),
        url=url,
        town=town,
    )


def build_listings_index(
    payload: dict[str, Any],
    unit_ids: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Compact listing rows; unit_ids maps SUUMO listing keys to linked unit ids."""
    units = unit_ids or {}
    listings: list[dict[str, Any]] = []
    for block in payload.get("configs") or []:
        ward_name = str(block.get("name") or "")
        for item in block.get("listings") or []:
            key = listing_key(str(item.get("url") or ""), str(item.get("property_id") or ""))
            listings.append(
                index_listing_from_dict(item, ward_name, listing_id=units.get(key, "")).to_dict()
            )
    listings.sort(key=lambda row: (str(row.get("ward") or ""), str(row.get("listing_id") or "")))
    return {
        "schema_version": LISTINGS_INDEX_SCHEMA_VERSION,
        "snapshot_date": str(payload.get("snapshot_date") or ""),
        "listing_count": len(listings),
        "listings": listings,
    }


def listings_from_index(index_payload: dict[str, Any]) -> list[IndexListing]:
    return [
        index_listing_from_dict(
            item,
            str(item.get("ward") or ""),
            listing_id=str(item.get("listing_id") or ""),
        )
        for item in index_payload.get("listings") or []
    ]


def listing_matches_prefs(
    listing: IndexListing,
    prefs: BuyerPrefs,
    snapshot_date: str,
) -> bool:
    prefs = prefs.normalized()
    if prefs.is_empty():
        return True
    if prefs.wards and listing.ward not in prefs.wards:
        return False
    price = listing.price_man
    if prefs.price_min_man is not None and (price is None or price < prefs.price_min_man):
        return False
    if prefs.price_max_man is not None and (price is None or price > prefs.price_max_man):
        return False
    if prefs.max_built_age is not None:
        age = built_age_years(listing.built_year, snapshot_date)
        if age is None or age > prefs.max_built_age:
            return False
    if prefs.min_built_year is not None:
        year = parse_built_year(listing.built_year)
        if year is None or year < prefs.min_built_year:
            return False
    if prefs.min_area_sqm is not None:
        if listing.area_sqm is None or listing.area_sqm < prefs.min_area_sqm:
            return False
    if prefs.max_walk_minutes is not None:
        if listing.walk_minutes is None or listing.walk_minutes > prefs.max_walk_minutes:
            return False
    if prefs.layouts and not layout_matches(listing.layout, prefs.layouts):
        return False
    return True


def filter_listings_by_prefs(
    listings: list[IndexListing],
    prefs: BuyerPrefs,
    snapshot_date: str,
) -> list[IndexListing]:
    prefs = prefs.normalized()
    if prefs.is_empty():
        return list(listings)
    return [
        item
        for item in listings
        if listing_matches_prefs(item, prefs, snapshot_date)
    ]


def _empty_ward_row(ward: str) -> WardUnitPrice:
    return WardUnitPrice(
        ward=ward,
        kind=classify_tokyo_area(ward),
        listing_count=0,
        priced_count=0,
        mean_man=None,
        median_man=None,
    )


def aggregate_ward_unit_prices(
    listings: list[IndexListing],
    *,
    include_empty_wards: bool = True,
) -> list[WardUnitPrice]:
    grouped: dict[str, list[IndexListing]] = {}
    for item in listings:
        grouped.setdefault(item.ward, []).append(item)

    ward_names: list[str] = []
    if include_empty_wards:
        ward_names.extend(name for name, _code in TOKYO_23_WARDS)
        ward_names.extend(name for name, _code in TOKYO_CITIES)
    for ward in grouped:
        if ward not in ward_names:
            ward_names.append(ward)

    rows: list[WardUnitPrice] = []
    for ward in ward_names:
        items = grouped.get(ward, [])
        if not items and not include_empty_wards:
            continue
        units = [item.tsubo_man for item in items if item.tsubo_man is not None]
        rows.append(
            WardUnitPrice(
                ward=ward,
                kind=classify_tokyo_area(ward),
                listing_count=len(items),
                priced_count=len(units),
                mean_man=round_unit_price(mean_or_none(units)),
                median_man=round_unit_price(median_or_none(units)),
            )
        )
    return rows


def citywide_unit_price_summary(listings: list[IndexListing]) -> dict[str, float | int | None]:
    units = [item.tsubo_man for item in listings if item.tsubo_man is not None]
    return {
        "listing_count": len(listings),
        "priced_count": len(units),
        "mean_man": round_unit_price(mean_or_none(units)),
        "median_man": round_unit_price(median_or_none(units)),
    }


def build_ward_unit_prices(
    payload: dict[str, Any],
    prefs: BuyerPrefs | None = None,
) -> dict[str, Any]:
    snapshot_date = str(payload.get("snapshot_date") or "")
    listings = listings_from_index(build_listings_index(payload))
    filtered = filter_listings_by_prefs(
        listings,
        prefs or BuyerPrefs(),
        snapshot_date,
    )
    wards = aggregate_ward_unit_prices(filtered)
    citywide = citywide_unit_price_summary(filtered)
    return {
        "schema_version": 1,
        "snapshot_date": snapshot_date,
        "listing_count": citywide["listing_count"],
        "priced_count": citywide["priced_count"],
        "mean_man": citywide["mean_man"],
        "median_man": citywide["median_man"],
        "wards": [row.to_dict() for row in wards],
    }


def _aggregate_unit_prices_by_key(
    listings: list[IndexListing],
    ward: str,
    key_fn: Callable[[IndexListing], str],
) -> list[dict[str, Any]]:
    grouped: dict[str, list[float]] = {}
    counts: dict[str, int] = {}
    for item in listings:
        if item.ward != ward or not item.town:
            continue
        key = str(key_fn(item) or "")
        if not key:
            continue
        counts[key] = counts.get(key, 0) + 1
        if item.tsubo_man is not None:
            grouped.setdefault(key, []).append(item.tsubo_man)
    rows: list[dict[str, Any]] = []
    for town, listing_count in counts.items():
        units = grouped.get(town, [])
        rows.append(
            {
                "town": town,
                "listing_count": listing_count,
                "priced_count": len(units),
                "mean_man": round_unit_price(mean_or_none(units)),
                "median_man": round_unit_price(median_or_none(units)),
            }
        )
    rows.sort(
        key=lambda row: (
            row["median_man"] is None,
            -(row["median_man"] or 0),
            row["town"],
        )
    )
    return rows


def aggregate_town_unit_prices(
    listings: list[IndexListing],
    ward: str,
) -> list[dict[str, Any]]:
    """Mean and median asking tsubo price for each town in one municipality.

    Chome suffixes are dropped so 岩本町一丁目 and 岩本町二丁目 share one price.
    Listing names are aligned to census stems, including 大字 variants.
    """
    stems = geo_town_stems(town_names(area_code_for(ward)))
    return _aggregate_unit_prices_by_key(
        listings,
        ward,
        lambda item: align_town_to_geo(item.town, stems),
    )


def resolve_town_display_stats(
    town_rows: list[dict[str, Any]],
    geo_names: list[str] | set[str],
) -> dict[str, dict[str, Any]]:
    """Paint every chome polygon with its parent town price."""
    town_stats = town_stats_map(town_rows)
    stems = geo_town_stems({name for name in geo_names if name})
    display: dict[str, dict[str, Any]] = {}
    for name in geo_names:
        if not name:
            continue
        stem = align_town_to_geo(name, stems)
        stat = town_stats.get(stem) or {}
        priced_count = int(stat.get("priced_count") or 0)
        display[name] = {
            "town": name,
            "label": stem,
            "filter_town": stem,
            "listing_count": int(stat.get("listing_count") or 0),
            "priced_count": priced_count,
            "mean_man": stat.get("mean_man"),
            "median_man": stat.get("median_man"),
        }
    return display


def town_stats_map(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(row.get("town") or ""): row for row in rows if row.get("town")}


def ward_stats_map(summary: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(row.get("ward") or ""): row
        for row in summary.get("wards") or []
        if row.get("ward")
    }
