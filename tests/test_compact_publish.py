"""Compact published JSON tests."""

from __future__ import annotations

import json
from pathlib import Path

from src.compact_publish import dated_index_name, write_compact_artifacts
from src.watch_events import drops_since_last_visit
from src.ward_stats import LISTINGS_INDEX_SCHEMA_VERSION, build_listings_index


def _payload(day: str, price: int) -> dict:
    return {
        "snapshot_date": day,
        "listing_count": 1,
        "configs": [
            {
                "name": "千代田区 中古マンション",
                "listings": [
                    {
                        "property_id": "1",
                        "name": "物件1",
                        "address": "東京都千代田区",
                        "price_man": price,
                        "area_sqm": 60.0,
                        "layout": "2LDK",
                        "built_year": "2012年",
                        "station": "徒歩5分",
                        "walk_minutes": 5,
                        "floor": "3階",
                        "url": "https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_1/",
                    }
                ],
            }
        ],
    }


def test_write_compact_artifacts(tmp_path: Path) -> None:
    previous = _payload("2026-10-14", 5000)
    current = _payload("2026-10-15", 4800)
    (tmp_path / "daily_prices.json").write_text(
        json.dumps(current, ensure_ascii=False),
        encoding="utf-8",
    )
    (tmp_path / "daily_prices_2026-10-14.json").write_text(
        json.dumps(previous, ensure_ascii=False),
        encoding="utf-8",
    )
    (tmp_path / "daily_prices_2026-10-15.json").write_text(
        json.dumps(current, ensure_ascii=False),
        encoding="utf-8",
    )
    written = write_compact_artifacts(tmp_path)
    assert written["listings_index"].exists()
    assert written["ward_unit_prices"].exists()
    assert written["market_trend"].exists()
    dated = json.loads((tmp_path / dated_index_name("2026-10-14")).read_text(encoding="utf-8"))
    assert dated["prices"]["nc_1"] == 5000
    current_index = build_listings_index(current)
    drops = drops_since_last_visit(
        current_index,
        dated,
        last_seen_date="2026-10-14",
    )
    assert len(drops) == 1
    assert drops[0].new_price_man == 4800


def _agency_payload(day: str, nc_id: str, price: int) -> dict:
    payload = _payload(day, price)
    listing = payload["configs"][0]["listings"][0]
    listing["property_id"] = "fp_unit"
    listing["url"] = f"https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_{nc_id}/"
    return payload


def test_dated_indexes_use_linked_unit_ids_and_replace_old_schema(tmp_path: Path) -> None:
    previous = _agency_payload("2026-10-14", "100", 5000)
    current = _agency_payload("2026-10-15", "200", 4800)
    for name, payload in (
        ("daily_prices.json", current),
        ("daily_prices_2026-10-14.json", previous),
        ("daily_prices_2026-10-15.json", current),
    ):
        (tmp_path / name).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    stale = {"schema_version": 1, "snapshot_date": "2026-10-14", "prices": {"nc_100": 1}}
    (tmp_path / dated_index_name("2026-10-14")).write_text(json.dumps(stale), encoding="utf-8")

    written = write_compact_artifacts(tmp_path)
    old_day = json.loads((tmp_path / dated_index_name("2026-10-14")).read_text(encoding="utf-8"))
    assert old_day["schema_version"] == LISTINGS_INDEX_SCHEMA_VERSION
    assert old_day["prices"] == {"nc_100": 5000}
    latest_index = json.loads(written["listings_index"].read_text(encoding="utf-8"))
    assert [item["listing_id"] for item in latest_index["listings"]] == ["nc_100"]
    drops = drops_since_last_visit(latest_index, old_day, last_seen_date="2026-10-14")
    assert [item.new_price_man for item in drops] == [4800]


def _agency_copy(nc_id: str, price: int, address: str, layout: str) -> dict:
    listing = _payload("", price)["configs"][0]["listings"][0]
    return {
        **listing,
        "property_id": f"fp_old_rule_{nc_id}",
        "address": address,
        "layout": layout,
        "url": f"https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_{nc_id}/",
    }


def test_dated_indexes_rebuilt_under_current_duplicate_rule(tmp_path: Path) -> None:
    # A cheaper copy that was already listed on the last visit is not a new drop.
    pricier = _agency_copy("300", 5200, "東京都千代田区丸の内１", "2LDK+S（納戸）")
    cheaper = _agency_copy("100", 5000, "東京都千代田区丸の内", "2LDK")
    days = {
        "2026-10-13": [pricier],
        "2026-10-14": [pricier, cheaper],
        "2026-10-15": [pricier, cheaper],
    }
    for day, listings in days.items():
        payload = {**_payload(day, 0), "listing_count": len(listings)}
        payload["configs"] = [{**payload["configs"][0], "listings": listings}]
        text = json.dumps(payload, ensure_ascii=False)
        (tmp_path / f"daily_prices_{day}.json").write_text(text, encoding="utf-8")
        if day == "2026-10-15":
            (tmp_path / "daily_prices.json").write_text(text, encoding="utf-8")
    built_under_old_rule = {
        "schema_version": 2,
        "snapshot_date": "2026-10-14",
        "prices": {"nc_300": 5200, "nc_100": 5000},
    }
    (tmp_path / dated_index_name("2026-10-14")).write_text(
        json.dumps(built_under_old_rule), encoding="utf-8"
    )

    written = write_compact_artifacts(tmp_path)
    last_visit = json.loads((tmp_path / dated_index_name("2026-10-14")).read_text(encoding="utf-8"))
    assert last_visit["prices"] == {"nc_300": 5000}
    latest_index = json.loads(written["listings_index"].read_text(encoding="utf-8"))
    assert drops_since_last_visit(latest_index, last_visit, last_seen_date="2026-10-14") == []
