"""Pick one same-station competitor from published listings. Never invent names."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.listing_display import parse_built_year
from src.listing_fields import parse_station_name, parse_walk_minutes
from src.scraper.suumo import listing_key

BUILT_YEAR_SLACK = 5
AREA_RATIO_SLACK = 0.20
AREA_ABS_SLACK_SQM = 15.0
WALK_SLACK_MINUTES = 5
NO_COMPETITOR_LABEL = "入力データ内に同条件の直接競合なし"


@dataclass(frozen=True)
class CompetitorListing:
    property_id: str
    name: str
    address: str
    price_man: int | None
    area_sqm: float | None
    layout: str
    built_year: str
    station: str
    walk_minutes: int | None
    url: str
    floor: str = ""


def listings_from_payload(payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not payload:
        return rows
    for block in payload.get("configs") or []:
        for item in block.get("listings") or []:
            if isinstance(item, dict):
                rows.append(item)
    return rows


def competitor_from_raw(raw: dict[str, Any]) -> CompetitorListing:
    walk = raw.get("walk_minutes")
    walk_minutes = int(walk) if isinstance(walk, int) else parse_walk_minutes(
        str(raw.get("station") or "")
    )
    area = raw.get("area_sqm")
    price = raw.get("price_man")
    return CompetitorListing(
        property_id=str(raw.get("property_id") or ""),
        name=str(raw.get("name") or ""),
        address=str(raw.get("address") or ""),
        price_man=int(price) if price is not None else None,
        area_sqm=float(area) if area is not None else None,
        layout=str(raw.get("layout") or ""),
        built_year=str(raw.get("built_year") or ""),
        station=str(raw.get("station") or ""),
        walk_minutes=walk_minutes,
        url=str(raw.get("url") or ""),
        floor=str(raw.get("floor") or ""),
    )


def _same_listing(target: CompetitorListing, other: CompetitorListing) -> bool:
    if target.property_id and other.property_id and target.property_id == other.property_id:
        return True
    if target.url and other.url and listing_key(target.url) == listing_key(other.url):
        return True
    return False


def _layout_core(layout: str) -> str:
    text = (layout or "").replace("（納戸）", "").replace("+S", "")
    return text.strip()


def _area_close(target_area: float | None, other_area: float | None) -> bool:
    if target_area is None or other_area is None or target_area <= 0:
        return False
    delta = abs(target_area - other_area)
    return delta <= AREA_ABS_SLACK_SQM or (delta / target_area) <= AREA_RATIO_SLACK


def _year_close(target_year: str, other_year: str) -> bool:
    left = parse_built_year(target_year)
    right = parse_built_year(other_year)
    if left is None or right is None:
        return False
    return abs(left - right) <= BUILT_YEAR_SLACK


def _walk_close(target_walk: int | None, other_walk: int | None) -> bool:
    if target_walk is None or other_walk is None:
        return True
    return abs(target_walk - other_walk) <= WALK_SLACK_MINUTES


def is_direct_competitor(target: CompetitorListing, other: CompetitorListing) -> bool:
    if _same_listing(target, other):
        return False
    if not other.name:
        return False
    target_station = parse_station_name(target.station)
    other_station = parse_station_name(other.station)
    if not target_station or target_station != other_station:
        return False
    if not _year_close(target.built_year, other.built_year):
        return False
    if not _area_close(target.area_sqm, other.area_sqm):
        return False
    if not _walk_close(target.walk_minutes, other.walk_minutes):
        return False
    return True


def _rank_key(target: CompetitorListing, other: CompetitorListing) -> tuple:
    same_layout = 0 if _layout_core(target.layout) == _layout_core(other.layout) else 1
    walk_delta = (
        abs((target.walk_minutes or 0) - (other.walk_minutes or 0))
        if target.walk_minutes is not None and other.walk_minutes is not None
        else 99
    )
    area_delta = (
        abs((target.area_sqm or 0) - (other.area_sqm or 0))
        if target.area_sqm is not None and other.area_sqm is not None
        else 999
    )
    year_delta = abs(
        (parse_built_year(target.built_year) or 0)
        - (parse_built_year(other.built_year) or 0)
    )
    price_delta = (
        abs((target.price_man or 0) - (other.price_man or 0))
        if target.price_man is not None and other.price_man is not None
        else 99999
    )
    return (same_layout, walk_delta, area_delta, year_delta, price_delta, other.name)


def pick_direct_competitor(
    target: CompetitorListing,
    listings: list[dict[str, Any]],
) -> CompetitorListing | None:
    candidates = [
        competitor_from_raw(item)
        for item in listings
        if is_direct_competitor(target, competitor_from_raw(item))
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda item: _rank_key(target, item))
    return candidates[0]


def find_listing_raw(
    listings: list[dict[str, Any]],
    *,
    property_id: str = "",
    url: str = "",
) -> dict[str, Any] | None:
    target_key = listing_key(url, property_id)
    for item in listings:
        item_id = str(item.get("property_id") or "")
        item_url = str(item.get("url") or "")
        if property_id and item_id == property_id:
            return item
        if target_key and listing_key(item_url, item_id) == target_key:
            return item
    return None
