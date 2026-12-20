"""Market trend aggregation tests."""

from __future__ import annotations

import json
from pathlib import Path

from src.market_trend import (
    build_market_trend,
    slice_trend_points,
    svg_series_chart,
    trend_series,
    trend_window_charts,
    trend_window_summary,
)
from src.tokyo_map import LABEL_HALO_ATTRS


def _listing(nc_id: str, price: int) -> dict:
    return {
        "property_id": f"fp_{nc_id}",
        "name": f"物件{nc_id}",
        "address": "東京都千代田区",
        "price_man": price,
        "area_sqm": 60.0,
        "layout": "2LDK",
        "built_year": "2012年",
        "station": "徒歩5分",
        "walk_minutes": 5,
        "floor": "3階",
        "url": f"https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_{nc_id}/",
    }


def _payload(day: str, ward_prices: list[int], city_prices: list[int] | None = None) -> dict:
    configs = [
        {
            "name": "千代田区 中古マンション",
            "listings": [_listing(str(index), price) for index, price in enumerate(ward_prices)],
        }
    ]
    if city_prices is not None:
        configs.append(
            {
                "name": "八王子市 中古マンション",
                "listings": [
                    _listing(f"9{index}", price) for index, price in enumerate(city_prices)
                ],
            }
        )
    return {
        "snapshot_date": day,
        "listing_count": len(ward_prices) + len(city_prices or []),
        "configs": configs,
    }


def _write(tmp_path: Path, payload: dict) -> None:
    (tmp_path / f"daily_prices_{payload['snapshot_date']}.json").write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )


def test_build_market_trend_counts_drops(tmp_path: Path) -> None:
    _write(tmp_path, _payload("2026-10-14", [5000]))
    _write(tmp_path, _payload("2026-10-15", [4800]))
    trend = build_market_trend(tmp_path)
    assert trend["point_count"] == 2
    assert trend["points"][0]["drop_count"] is None
    assert trend["points"][1]["drop_count"] == 1
    assert trend["points"][1]["drop_rate_pct"] == 100.0
    assert trend["points"][1]["mean_man"] is not None
    assert len(slice_trend_points(trend["points"], 7)) == 2


def test_price_index_ignores_new_coverage_and_typos(tmp_path: Path) -> None:
    _write(tmp_path, _payload("2026-10-13", [5000, 6000, 100000]))
    # Adding 市部 drops the citywide median, but continuing listings did not move.
    _write(tmp_path, _payload("2026-10-14", [5000, 6000, 100000], city_prices=[2000, 2100]))
    # One real 2% cut and one typo (100000 -> 10000) in the same day.
    _write(tmp_path, _payload("2026-10-15", [4900, 6000, 10000], city_prices=[2000, 2100]))
    points = build_market_trend(tmp_path)["points"]
    assert points[1]["price_index"] == 100.0
    assert points[1]["ward_median_man"] == points[0]["ward_median_man"]
    assert points[0]["city_median_man"] is None
    assert points[1]["city_median_man"] is not None
    assert points[2]["suspect_count"] == 1
    assert points[2]["drop_count"] == 1
    # Geometric mean over 4 continuing listings: (0.98)^(1/4) ≈ 0.99496
    assert round(points[2]["price_index"], 2) == 99.5
    rebased = trend_series(points[1:], "price_index")
    assert rebased[0][1] == 100.0
    summary = trend_window_summary(points)
    assert "値下げ 計1件" in summary
    assert "入力ミスの疑い1件は除外" in summary
    titles = [spec.title for spec, _svg in trend_window_charts(points)]
    assert "23区の坪単価中央値" in titles
    assert "市部の坪単価中央値" in titles


def test_svg_series_chart_labels_range_and_latest_value() -> None:
    svg = svg_series_chart(
        [("2026-10-14", 100.0), ("2026-10-15", 99.5)],
        label="指数<テスト>",
        unit="",
        decimals=2,
        reference=100.0,
    )
    assert "99.50" in svg
    assert "100.00" in svg
    assert f'{LABEL_HALO_ATTRS}>99.50</text>' in svg
    assert "stroke-dasharray" in svg
    assert "指数&lt;テスト&gt;" in svg
    assert svg_series_chart([], label="x", unit="") == ""
