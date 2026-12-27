"""Ward unit-price aggregation tests."""

from __future__ import annotations

from src.buyer_prefs import BuyerPrefs
from src.ward_stats import (
    aggregate_town_unit_prices,
    build_listings_index,
    build_ward_unit_prices,
    filter_listings_by_prefs,
    listings_from_index,
    resolve_town_display_stats,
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
        "address": "東京都千代田区岩本町２",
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
    newer_only = filter_listings_by_prefs(
        listings,
        BuyerPrefs(min_built_year=2000),
        "2026-10-15",
    )
    assert {item.listing_id for item in newer_only} == {"nc_1", "nc_2", "nc_3"}


def test_listings_index_keeps_town_and_aggregates_within_ward() -> None:
    payload = _payload()
    payload["configs"][0]["listings"][1]["address"] = "東京都千代田区一番町"
    index = build_listings_index(payload)
    towns = {row["listing_id"]: row["town"] for row in index["listings"]}
    assert towns["nc_1"] == "岩本町二丁目"
    assert towns["nc_2"] == "一番町"
    rows = aggregate_town_unit_prices(listings_from_index(index), "千代田区")
    by_town = {row["town"]: row for row in rows}
    assert by_town["岩本町"]["priced_count"] == 1
    assert "岩本町二丁目" not in by_town
    assert by_town["一番町"]["median_man"] is not None
    assert by_town["岩本町"]["median_man"] < by_town["一番町"]["median_man"]


def test_town_prices_combine_chomes_of_the_same_town() -> None:
    payload = _payload()
    payload["configs"][0]["listings"][1]["address"] = "東京都千代田区岩本町１"
    index = build_listings_index(payload)
    towns = {row["listing_id"]: row["town"] for row in index["listings"]}
    assert towns["nc_1"] == "岩本町二丁目"
    assert towns["nc_2"] == "岩本町一丁目"
    rows = aggregate_town_unit_prices(listings_from_index(index), "千代田区")
    by_town = {row["town"]: row for row in rows}
    assert list(by_town) == ["岩本町"]
    assert by_town["岩本町"]["priced_count"] == 2
    display = resolve_town_display_stats(rows, ["岩本町一丁目", "岩本町二丁目", "一番町"])
    assert display["岩本町一丁目"]["median_man"] == by_town["岩本町"]["median_man"]
    assert display["岩本町二丁目"]["filter_town"] == "岩本町"
    assert display["一番町"]["priced_count"] == 0


def test_town_prices_align_ooaza_listing_names_to_census_stems() -> None:
    payload = {
        "snapshot_date": "2026-10-15",
        "listing_count": 1,
        "configs": [
            {
                "name": "日野市 中古マンション",
                "listings": [
                    {
                        **_listing("9", 3600, 60.0),
                        "address": "東京都日野市新井３",
                    }
                ],
            }
        ],
    }
    rows = aggregate_town_unit_prices(listings_from_index(build_listings_index(payload)), "日野市")
    by_town = {row["town"]: row for row in rows}
    assert "大字新井" in by_town
    assert "新井" not in by_town
    display = resolve_town_display_stats(rows, ["大字新井"])
    assert display["大字新井"]["priced_count"] == 1
    assert display["大字新井"]["filter_town"] == "大字新井"
