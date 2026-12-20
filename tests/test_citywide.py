"""Citywide comparison tests."""

from __future__ import annotations

from src.citywide import compare_citywide


def _listing(property_id: str, name: str, price: int, url_slug: str) -> dict:
    return {
        "property_id": property_id,
        "name": name,
        "address": "東京都",
        "price_man": price,
        "area_sqm": 60.0,
        "layout": "2LDK",
        "built_year": "2010年",
        "station": "徒歩5分",
        "walk_minutes": 5,
        "floor": "3階",
        "url": f"https://suumo.jp/ms/chuko/tokyo/{url_slug}/",
    }


def test_compare_citywide_includes_new_city_as_new_listings() -> None:
    previous = {
        "listing_count": 1,
        "configs": [
            {
                "name": "千代田区 中古マンション",
                "listings": [_listing("w1", "区の物件", 5000, "sc_chiyoda/nc_1")],
            }
        ],
    }
    current = {
        "listing_count": 3,
        "configs": [
            {
                "name": "千代田区 中古マンション",
                "listings": [_listing("w1", "区の物件", 4800, "sc_chiyoda/nc_1")],
            },
            {
                "name": "八王子市 中古マンション",
                "listings": [
                    _listing("c1", "市の物件A", 3000, "sc_hachioji/nc_2"),
                    _listing("c2", "市の物件B", 2800, "sc_hachioji/nc_3"),
                ],
            },
        ],
    }
    comparison = compare_citywide(current, previous)
    assert comparison is not None
    assert len(comparison.drops) == 1
    assert comparison.drops[0].property_id == "w1"
    assert {item.ward: item.cur_count for item in comparison.wards} == {
        "千代田区": 1,
        "八王子市": 2,
    }
    hachioji = next(item for item in comparison.wards if item.ward == "八王子市")
    assert hachioji.prev_count == 0
    assert hachioji.new_count == 2
    assert hachioji.drop_count == 0
    assert hachioji.matched == 0
    assert comparison.new_count == 2
    assert len(comparison.new_listings) == 2
    assert {item.listing.property_id for item in comparison.new_listings} == {"c1", "c2"}
    assert comparison.removed_listings == []


def test_compare_citywide_counts_relisting_and_keeps_typos_out_of_averages() -> None:
    previous = {
        "listing_count": 2,
        "configs": [
            {
                "name": "港区 中古マンション",
                "listings": [
                    _listing("fp_a", "仲介替え", 6000, "sc_minato/nc_10"),
                    _listing("fp_b", "桁違い", 275000, "sc_minato/nc_11"),
                ],
            }
        ],
    }
    current = {
        "listing_count": 2,
        "configs": [
            {
                "name": "港区 中古マンション",
                "listings": [
                    _listing("fp_a", "仲介替え", 5800, "sc_minato/nc_20"),
                    _listing("fp_b", "桁違い", 27500, "sc_minato/nc_11"),
                ],
            }
        ],
    }
    comparison = compare_citywide(current, previous)
    assert comparison is not None
    assert comparison.relisted_count == 1
    assert comparison.new_count == 0
    assert comparison.removed_count == 0
    assert [item.name for item in comparison.drops] == ["仲介替え"]
    assert [item.name for item in comparison.suspect_changes] == ["桁違い"]
    assert comparison.matched_count == 2
    assert comparison.matched_avg_old == 6000
    assert comparison.matched_avg_new == 5800
