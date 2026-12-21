"""New-condo aggregation stays separate from used listings."""

from __future__ import annotations

from src.new_condo import build_new_condo_prices
from src.scraper.suumo_new import NewCondoListing


def _listing(listing_id: str, price: int, area: float, address: str) -> NewCondoListing:
    return NewCondoListing(
        listing_id=listing_id,
        property_id=listing_id,
        name="新築テスト",
        address=address,
        price_man=price,
        area_sqm=area,
        layout="2LDK",
        station="徒歩5分",
        url="https://suumo.jp/ms/shinchiku/tokyo/sc_chiyoda/nc_1/",
        walk_minutes=5,
        unit_type="",
    )


def test_build_new_condo_prices_aggregates_by_ward() -> None:
    payload = build_new_condo_prices(
        {
            "千代田区": [
                _listing("nc_1", 9000, 60.0, "千代田区岩本町２"),
                _listing("nc_2", 12000, 60.0, "千代田区一番町"),
            ]
        },
        "2026-12-21",
    )
    chiyoda = next(row for row in payload["wards"] if row["ward"] == "千代田区")
    hachioji = next(row for row in payload["wards"] if row["ward"] == "八王子市")
    assert payload["listing_count"] == 2
    assert chiyoda["priced_count"] == 2
    assert chiyoda["median_man"] is not None
    assert hachioji["priced_count"] == 0
    towns = {row["listing_id"]: row["town"] for row in payload["listings"]}
    assert towns["nc_1"] == "岩本町二丁目"
