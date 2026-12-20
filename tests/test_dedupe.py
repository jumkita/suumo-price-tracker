"""Deduplication tests for multi-agency listings."""

from __future__ import annotations

from src.dedupe import (
    collapse_payload_duplicates,
    collapse_to_cheapest,
    layout_core,
    normalize_text,
    property_fingerprint,
    town_level_address,
)
from src.scraper.suumo import Listing


def _listing(
    property_id: str,
    name: str,
    price: int | None,
    *,
    address: str = "東京都千代田区一番町１−１",
    area: float = 65.2,
    layout: str = "２ＬＤＫ",
) -> Listing:
    return Listing(
        property_id=property_id,
        name=name,
        address=address,
        price_man=price,
        area_sqm=area,
        layout=layout,
        built_year="2005年3月",
        station="半蔵門",
        url=f"https://suumo.jp/ms/chuko/nc_{property_id}/",
    )


def test_normalize_text_strips_noise_and_width() -> None:
    assert normalize_text("サンプルコート　千代田【仲介手数料無料】") == (
        normalize_text("サンプルコート千代田")
    )


def test_same_property_different_agency_same_fingerprint() -> None:
    a = _listing("111", "サンプルコート千代田", 5980)
    b = _listing("222", "サンプルコート　千代田【仲介】", 5800)
    assert property_fingerprint(a) == property_fingerprint(b)


def test_collapse_keeps_cheapest() -> None:
    listings = [
        _listing("111", "サンプルコート千代田", 5980),
        _listing("222", "サンプルコート　千代田【仲介手数料無料】", 5800),
        _listing("333", "別物件タワー", 9000, address="東京都千代田区麹町"),
    ]
    collapsed = collapse_to_cheapest(listings)
    assert len(collapsed) == 2
    sample = next(item for item in collapsed if "サンプル" in item.name)
    assert sample.price_man == 5800
    assert sample.property_id.startswith("fp_")
    assert sample.url.endswith("nc_222/")


def test_collapse_keeps_same_agency_on_price_tie_regardless_of_order() -> None:
    first = _listing("111", "サンプルコート千代田", 5800)
    second = _listing("222", "サンプルコート千代田", 5800)
    forward = collapse_to_cheapest([first, second])
    backward = collapse_to_cheapest([second, first])
    assert forward[0].url == backward[0].url == first.url


def test_address_detail_level_does_not_split_the_same_unit() -> None:
    lot = _listing("111", "ライオンズマンション不動前", 4280, address="東京都品川区西五反田４-9-4")
    chome = _listing("222", "ライオンズマンション不動前", 4280, address="東京都品川区西五反田４")
    other_lot = _listing("333", "ライオンズマンション不動前", 4780, address="東京都品川区西五反田4-9-5")
    assert property_fingerprint(lot) == property_fingerprint(chome) == property_fingerprint(other_lot)
    assert town_level_address("東京都港区六本木七丁目") == town_level_address("東京都港区六本木７-1")
    assert town_level_address("東京都千代田区一番町１−１") == normalize_text("東京都千代田区一番町")
    other_town = _listing("444", "ライオンズマンション不動前", 4280, address="東京都品川区東五反田４")
    assert property_fingerprint(other_town) != property_fingerprint(lot)


def test_storage_room_notation_does_not_split_the_same_unit() -> None:
    plain = _listing("111", "ガーデンズ国立西館", 7490, layout="2LDK")
    with_storage = _listing("222", "ガーデンズ国立西館", 7490, layout="2LDK+S（納戸）")
    service_room = _listing("333", "ガーデンズ国立西館", 7490, layout="２ＳＬＤＫ")
    assert property_fingerprint(plain) == property_fingerprint(with_storage)
    assert property_fingerprint(plain) == property_fingerprint(service_room)
    assert layout_core("ワンルーム") == normalize_text("ワンルーム")
    bigger = _listing("444", "ガーデンズ国立西館", 7490, layout="3LDK")
    assert property_fingerprint(bigger) != property_fingerprint(plain)


def _payload_item(nc: str, price: int | None, address: str) -> dict:
    return {
        "property_id": f"fp_old{nc}",
        "name": "ライオンズマンション不動前",
        "address": address,
        "price_man": price,
        "area_sqm": 36.99,
        "layout": "1LDK",
        "built_year": "1979年7月",
        "url": f"https://suumo.jp/ms/chuko/tokyo/sc_shinagawa/nc_{nc}/",
    }


def test_collapse_payload_rebuilds_archived_snapshots_with_current_rule() -> None:
    payload = {
        "snapshot_date": "2026-10-15",
        "listing_count": 4,
        "configs": [
            {
                "name": "品川区 中古マンション",
                "listing_count": 4,
                "listings": [
                    _payload_item("1", 4780, "東京都品川区西五反田4-9-5"),
                    _payload_item("2", 4280, "東京都品川区西五反田４"),
                    _payload_item("3", None, "東京都品川区西五反田４-9-4"),
                    {"name": "住所なし物件", "price_man": 3000, "url": "https://suumo.jp/ms/chuko/nc_9/"},
                ],
            }
        ],
    }
    collapsed = collapse_payload_duplicates(payload)
    block = collapsed["configs"][0]
    assert collapsed["listing_count"] == 2
    assert block["listing_count"] == 2
    kept = next(item for item in block["listings"] if item["name"] == "ライオンズマンション不動前")
    assert kept["price_man"] == 4280
    assert kept["url"].endswith("/nc_2/")
    assert kept["property_id"].startswith("fp_") and kept["property_id"] != "fp_old2"
    assert collapse_payload_duplicates(collapsed) == collapsed
    assert payload["listing_count"] == 4


def test_collapse_prefers_priced_over_missing() -> None:
    listings = [
        _listing("1", "同一物件", None),
        _listing("2", "同一物件", 5000),
    ]
    collapsed = collapse_to_cheapest(listings)
    assert len(collapsed) == 1
    assert collapsed[0].price_man == 5000
