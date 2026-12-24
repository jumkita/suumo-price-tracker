"""Per-property history tests."""

from __future__ import annotations

import json
from pathlib import Path

from src.property_history import (
    PricePoint,
    build_property_histories,
    changed_histories,
    format_cut_summary,
    format_first_seen,
    format_price_history,
    format_tenure,
    listing_key,
    listing_tenure,
)


def test_listing_key_uses_nc_id() -> None:
    assert (
        listing_key("https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_21351233/")
        == "nc_21351233"
    )


def _write_day(tmp_path: Path, day: str, listings: list[dict]) -> None:
    payload = {
        "snapshot_date": day,
        "configs": [{"name": "千代田区 中古マンション", "listings": listings}],
    }
    (tmp_path / f"daily_prices_{day}.json").write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )


def _item(nc_id: str, fingerprint: str, price: int) -> dict:
    return {
        "property_id": fingerprint,
        "name": "テストマンション",
        "price_man": price,
        "url": f"https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_{nc_id}/",
    }


def test_build_property_histories_keeps_all_days(tmp_path: Path) -> None:
    for day, price in (("2026-09-06", 5000), ("2026-09-07", 5000), ("2026-09-08", 4800)):
        fingerprint = "fp_old" if day != "2026-09-08" else "fp_new"
        _write_day(tmp_path, day, [_item("21351233", fingerprint, price)])

    histories = build_property_histories(tmp_path)
    points = histories.by_unit["nc_21351233"]
    assert [p.snapshot_date for p in points] == [
        "2026-09-06",
        "2026-09-07",
        "2026-09-08",
    ]
    assert [p.price_man for p in points] == [5000, 5000, 4800]
    text = format_price_history(points)
    assert text == "2026-09-06 5000万円 → 2026-09-08 4800万円"
    assert "nc_21351233" in changed_histories(histories.by_unit)


def test_histories_link_units_when_agency_id_changes(tmp_path: Path) -> None:
    _write_day(tmp_path, "2026-10-01", [_item("100", "fp_unit", 5000)])
    _write_day(tmp_path, "2026-10-02", [_item("200", "fp_unit", 5000)])
    _write_day(tmp_path, "2026-10-03", [_item("200", "fp_renamed", 4800)])

    histories = build_property_histories(tmp_path)
    url_now = "https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_200/"
    assert histories.unit_id(url_now, "fp_renamed") == "nc_100"
    assert [p.price_man for p in histories.for_listing(url_now, "fp_renamed")] == [
        5000,
        5000,
        4800,
    ]
    tenure = histories.tenure_for_listing(
        url_now,
        "fp_renamed",
        ward_name="千代田区 中古マンション",
        snapshot_date="2026-10-03",
    )
    assert tenure is not None
    assert tenure.observed_days == 3
    assert tenure.since_tracking_start is True
    assert tenure.cut_count == 1
    assert tenure.total_change_pct is not None
    assert round(tenure.total_change_pct, 1) == -4.0
    assert format_tenure(tenure) == "3日以上"
    assert format_cut_summary(tenure) == "1回（初回比-4.0%）"
    assert format_first_seen(tenure) == "監視開始前から"
    assert format_tenure(None) == "-"
    assert format_first_seen(None) == "-"


def _funabori(nc_id: str, name: str, price: int) -> dict:
    return {
        **_item(nc_id, "fp_scraped", price),
        "name": name,
        "address": "東京都江戸川区船堀１",
        "layout": "3LDK",
        "area_sqm": 72.0,
    }


def test_histories_relink_ids_first_seen_under_catch_copy_names(tmp_path: Path) -> None:
    # The first snapshots stored agency catch copy as the name, so two agencies' copies
    # of one unit looked like different units until the names were fixed.
    _write_day(
        tmp_path,
        "2026-09-06",
        [_funabori("100", "資料請求のみ大歓迎！", 5449), _funabori("200", "＼キャンペーン中／", 5399)],
    )
    _write_day(
        tmp_path,
        "2026-09-08",
        [_funabori("100", "ハイラーク船堀", 5449), _funabori("200", "ハイラーク船堀", 5399)],
    )
    _write_day(tmp_path, "2026-10-06", [_funabori("100", "ハイラーク船堀", 5299)])
    _write_day(tmp_path, "2026-10-07", [_funabori("200", "ハイラーク船堀", 5250)])

    histories = build_property_histories(tmp_path)
    first_agency = "https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_100/"
    second_agency = "https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_200/"
    assert histories.unit_id(first_agency) == "nc_200"
    assert histories.unit_id(second_agency) == "nc_200"
    points = histories.for_listing(first_agency)
    assert [(p.snapshot_date, p.price_man) for p in points] == [
        ("2026-09-06", 5399),
        ("2026-09-08", 5399),
        ("2026-10-06", 5299),
        ("2026-10-07", 5250),
    ]
    assert [p.price_man for p in histories.by_unit["nc_100"]] == [5449]


def test_listing_tenure_ignores_suspect_jumps() -> None:
    points = [
        PricePoint("2026-10-01", 5000, "A", "u", "千代田区"),
        PricePoint("2026-10-02", 50000, "A", "u", "千代田区"),
        PricePoint("2026-10-03", 5000, "A", "u", "千代田区"),
        PricePoint("2026-10-04", 4900, "A", "u", "千代田区"),
    ]
    tenure = listing_tenure(points, "2026-10-04", tracking_start="2026-09-06")
    assert tenure is not None
    assert tenure.cut_count == 1
    assert tenure.has_suspect_jump is True
    assert tenure.since_tracking_start is False
    assert format_first_seen(tenure) == "2026-10-01"
    assert round(tenure.total_change_pct or 0.0, 1) == -2.0
    assert listing_tenure([], "2026-10-04") is None


def test_format_price_history_accepts_reloaded_point_objects() -> None:
    class ReloadedPoint:
        def __init__(self, snapshot_date: str, price_man: int) -> None:
            self.snapshot_date = snapshot_date
            self.price_man = price_man

    text = format_price_history(
        [
            ReloadedPoint("2026-09-06", 5000),
            ReloadedPoint("2026-09-08", 4800),
        ]
    )
    assert text == "2026-09-06 5000万円 → 2026-09-08 4800万円"
