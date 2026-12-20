"""Ward unit-price aggregation tests."""

from __future__ import annotations

from src.buyer_prefs import BuyerPrefs
from src.ward_stats import (
    build_listings_index,
    build_ward_unit_prices,
    filter_listings_by_prefs,
    listings_from_index,
)


def _listing(
    property_id: str,
    price: int,
    area: float,
    *,
    layout: str = "2LDK",
    walk: int = 8,
    built_year: str = "2012年",
    url_slug: str | None = None,
) -> dict:
    slug = url_slug or f"nc_{property_id}"
    return {
        "property_id": property_id,
        "name": f"物件{property_id}",
        "address": "東京都",
        "price_man": price,
        "area_sqm": area,
        "layout": layout,
        "built_year": built_year,
        "station": f"徒歩{walk}分",
        "walk_minutes": walk,
        "floor": "3階",
        "url": f"https://suumo.jp/ms/chuko/tokyo/{slug}/",
    }


def _payload() -> dict:
    return {
        "snapshot_date": "2026-10-15",
        "listing_count": 4,
        "configs": [
            {
                "name": "千代田区 中古マンション",
                "listings": [
                    _listing("1", 9000, 60.0),
                    _listing("2", 12000, 60.0),
                ],
            },
            {
                "name": "八王子市 中古マンション",
                "listings": [
                    _listing("3", 3000, 60.0, layout="3LDK", walk=12),
                    _listing("4", 2800, 55.0, layout="1K", walk=4, built_year="1990年"),
                ],
            },
        ],
    }


def test_build_ward_unit_prices_mean_and_median() -> None:
    summary = build_ward_unit_prices(_payload())
    chiyoda = next(row for row in summary["wards"] if row["ward"] == "千代田区")
    assert chiyoda["priced_count"] == 2
    assert chiyoda["mean_man"] is not None
    assert chiyoda["median_man"] is not None
    assert chiyoda["mean_man"] > chiyoda["median_man"] or chiyoda["mean_man"] == chiyoda["median_man"]
    hachioji = next(row for row in summary["wards"] if row["ward"] == "八王子市")
    assert hachioji["listing_count"] == 2
    setagaya = next(row for row in summary["wards"] if row["ward"] == "世田谷区")
    assert setagaya["listing_count"] == 0
    assert setagaya["mean_man"] is None


def test_prefs_filter_changes_ward_unit_prices() -> None:
    payload = _payload()
    listings = listings_from_index(build_listings_index(payload))
    filtered = filter_listings_by_prefs(
        listings,
        BuyerPrefs(wards=("八王子市",), layouts=("3LDK",)),
        "2026-10-15",
    )
    assert [item.listing_id for item in filtered] == ["nc_3"]
    summary = build_ward_unit_prices(
        payload,
        BuyerPrefs(min_area_sqm=60.0, max_walk_minutes=10),
    )
    hachioji = next(row for row in summary["wards"] if row["ward"] == "八王子市")
    chiyoda = next(row for row in summary["wards"] if row["ward"] == "千代田区")
    assert hachioji["priced_count"] == 0
    assert chiyoda["priced_count"] == 2
