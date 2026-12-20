"""Since-last-visit drop detection tests."""

from __future__ import annotations

from src.buyer_prefs import BuyerPrefs
from src.ward_stats import build_listings_index
from src.watch_events import drops_since_last_visit


def _index(day: str, prices: dict[str, int], ward: str = "千代田区 中古マンション") -> dict:
    listings = []
    for property_id, price in prices.items():
        listings.append(
            {
                "property_id": property_id,
                "name": f"物件{property_id}",
                "address": "東京都千代田区",
                "price_man": price,
                "area_sqm": 60.0,
                "layout": "2LDK",
                "built_year": "2012年",
                "station": "徒歩5分",
                "walk_minutes": 5,
                "floor": "3階",
                "url": f"https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_{property_id}/",
            }
        )
    return build_listings_index(
        {
            "snapshot_date": day,
            "configs": [{"name": ward, "listings": listings}],
        }
    )


def test_first_visit_returns_no_drops() -> None:
    current = _index("2026-10-15", {"1": 4800})
    previous = _index("2026-10-14", {"1": 5000})
    assert drops_since_last_visit(current, previous, last_seen_date=None) == []


def test_same_day_revisit_returns_no_drops() -> None:
    current = _index("2026-10-15", {"1": 4800})
    previous = _index("2026-10-15", {"1": 4800})
    assert (
        drops_since_last_visit(current, previous, last_seen_date="2026-10-15") == []
    )


def test_drops_after_last_visit_respect_prefs() -> None:
    previous = _index("2026-10-13", {"1": 5000, "2": 8000})
    current = _index("2026-10-15", {"1": 4700, "2": 7600})
    drops = drops_since_last_visit(
        current,
        previous,
        last_seen_date="2026-10-13",
    )
    assert {item.listing_id for item in drops} == {"nc_1", "nc_2"}
    filtered = drops_since_last_visit(
        current,
        previous,
        last_seen_date="2026-10-13",
        prefs=BuyerPrefs(price_max_man=5000),
    )
    assert [item.listing_id for item in filtered] == ["nc_1"]
    assert filtered[0].old_price_man == 5000
    assert filtered[0].new_price_man == 4700


def test_visit_drops_skip_suspected_typos() -> None:
    previous = _index("2026-10-13", {"1": 275000, "2": 5000})
    current = _index("2026-10-15", {"1": 27500, "2": 4800})
    drops = drops_since_last_visit(current, previous, last_seen_date="2026-10-13")
    assert [item.listing_id for item in drops] == ["nc_2"]


def test_visit_drops_follow_linked_unit_ids() -> None:
    previous = build_listings_index(
        {
            "snapshot_date": "2026-10-13",
            "configs": [
                {
                    "name": "千代田区 中古マンション",
                    "listings": [
                        {
                            "property_id": "fp_unit",
                            "name": "仲介替え",
                            "price_man": 5000,
                            "area_sqm": 60.0,
                            "url": "https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_100/",
                        }
                    ],
                }
            ],
        }
    )
    current = build_listings_index(
        {
            "snapshot_date": "2026-10-15",
            "configs": [
                {
                    "name": "千代田区 中古マンション",
                    "listings": [
                        {
                            "property_id": "fp_unit",
                            "name": "仲介替え",
                            "price_man": 4800,
                            "area_sqm": 60.0,
                            "url": "https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_200/",
                        }
                    ],
                }
            ],
        },
        {"nc_200": "nc_100"},
    )
    drops = drops_since_last_visit(current, previous, last_seen_date="2026-10-13")
    assert [item.listing_id for item in drops] == ["nc_100"]
