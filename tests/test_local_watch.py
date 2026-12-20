"""Local watchlist persistence tests."""

from __future__ import annotations

import json
from pathlib import Path

from src.local_watch import (
    load_local_watch,
    relink_watch_items,
    save_local_watch,
    toggle_watch_item,
    update_watch_trails,
)
from src.ward_stats import IndexListing

RELISTED_URL = "https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_200/"


def _saved(listing_id: str, url: str) -> dict:
    return {"id": listing_id, "name": "物件1", "ward": "千代田区", "url": url, "trail": []}


def _unit(listing_id: str, url: str) -> IndexListing:
    return IndexListing(
        listing_id=listing_id,
        ward="千代田区",
        name="物件1",
        price_man=4700,
        area_sqm=60.0,
        tsubo_man=259.0,
        built_year="2010年3月",
        walk_minutes=5,
        layout="2LDK",
        url=url,
    )


def test_relink_follows_agency_switch_and_legacy_suumo_keys() -> None:
    gone_url = "https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_999/"
    payload = {
        "last_seen_date": "2026-10-14",
        "items": [
            _saved("nc_200", RELISTED_URL),
            _saved("nc_100", "https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_100/"),
            _saved("nc_999", gone_url),
        ],
    }
    relinked = relink_watch_items(payload, [_unit("nc_100", RELISTED_URL)])
    assert [item["id"] for item in relinked["items"]] == ["nc_100", "nc_999"]
    assert relinked["items"][0]["url"] == RELISTED_URL
    assert relinked["items"][1]["url"] == gone_url
    assert relinked["last_seen_date"] == "2026-10-14"


def test_load_rejects_non_date_last_seen_and_non_object_files(tmp_path: Path) -> None:
    path = tmp_path / "local_watch.json"
    path.write_text(
        json.dumps({"last_seen_date": "../../secrets", "items": [_saved("nc_1", RELISTED_URL)]}),
        encoding="utf-8",
    )
    loaded = load_local_watch(path)
    assert loaded["last_seen_date"] == ""
    assert [item["id"] for item in loaded["items"]] == ["nc_1"]

    path.write_text(json.dumps({"last_seen_date": "2026-10-14"}), encoding="utf-8")
    assert load_local_watch(path) == {"last_seen_date": "2026-10-14", "items": []}

    path.write_text(json.dumps(["not", "an", "object"]), encoding="utf-8")
    assert load_local_watch(path) == {"last_seen_date": "", "items": []}


def test_toggle_and_trail(tmp_path: Path) -> None:
    path = tmp_path / "local_watch.json"
    payload = load_local_watch(path)
    payload = toggle_watch_item(
        payload,
        listing_id="nc_1",
        name="物件1",
        ward="千代田区",
        url="https://suumo.jp/x",
        snapshot_date="2026-10-15",
        price_man=4800,
    )
    save_local_watch(payload, path)
    loaded = load_local_watch(path)
    assert loaded["items"][0]["id"] == "nc_1"
    updated = update_watch_trails(loaded, {"nc_1": 4700}, "2026-10-16")
    assert updated["items"][0]["trail"][-1]["price"] == 4700
    removed = toggle_watch_item(
        updated,
        listing_id="nc_1",
        name="物件1",
        ward="千代田区",
        url="https://suumo.jp/x",
        snapshot_date="2026-10-16",
        price_man=4700,
    )
    assert removed["items"] == []
