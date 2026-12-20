"""Area market table and comparable baseline tests."""

from __future__ import annotations

from src.market_comps import (
    MIN_COMPARABLE_COUNT,
    OLD_SEISMIC_BAND,
    age_band_label,
    build_area_market_rows,
    build_market_comps,
    comparable_gap_pct,
    format_band_stat,
    format_gap_pct,
    gap_band_label,
    standard_unit_price_man,
)
from src.ward_stats import IndexListing

SNAPSHOT = "2026-10-15"


def _listing(index: int, ward: str, tsubo: float, built_year: str) -> IndexListing:
    return IndexListing(
        listing_id=f"nc_{index}",
        ward=ward,
        name=f"物件{index}",
        price_man=5000,
        area_sqm=60.0,
        tsubo_man=tsubo,
        built_year=built_year,
        walk_minutes=5,
        layout="2LDK",
        url=f"https://suumo.jp/ms/chuko/tokyo/sc_minato/nc_{index}/",
    )


def _minato() -> list[IndexListing]:
    newer = [_listing(i, "港区", 1100.0 + i, "2020年") for i in range(MIN_COMPARABLE_COUNT)]
    older = [_listing(100 + i, "港区", 500.0 + i, "1985年") for i in range(MIN_COMPARABLE_COUNT)]
    return newer + older


def test_age_band_label_edges() -> None:
    assert age_band_label(0) == "築10年以内"
    assert age_band_label(10) == "築10年以内"
    assert age_band_label(11) == "築11〜20年"
    assert age_band_label(31) == "築31年以上"
    assert age_band_label(None) is None


def test_area_rows_have_quartiles_bands_and_standard_price() -> None:
    rows = build_area_market_rows(_minato(), SNAPSHOT)
    assert [row.ward for row in rows] == ["港区"]
    row = rows[0]
    assert row.count == 2 * MIN_COMPARABLE_COUNT
    assert row.low_sample is False
    assert row.p25_man is not None and row.p75_man is not None
    assert row.p25_man < row.median_man < row.p75_man
    newer_band = row.band("築10年以内")
    older_band = row.band("築31年以上")
    assert newer_band is not None and newer_band.count == MIN_COMPARABLE_COUNT
    assert older_band is not None and older_band.median_man is not None
    assert newer_band.median_man is not None and newer_band.median_man > 2 * older_band.median_man
    assert format_band_stat(newer_band) == f"{newer_band.median_man:.0f}*（{MIN_COMPARABLE_COUNT}件）"
    assert format_band_stat(row.band("築21〜30年")) == "-"
    assert format_band_stat(None) == "-"
    assert row.standard_unit_man == standard_unit_price_man(row.median_man)
    # 300万円/坪 × 70m2 ÷ 3.305785 ≒ 6352万円 → 10万円単位
    assert standard_unit_price_man(300.0) == 6350


def test_comparable_basis_uses_age_band_then_falls_back_to_area() -> None:
    comps = build_market_comps(_minato(), SNAPSHOT)
    newer = comps.basis_for("港区", "2019年")
    assert newer is not None
    assert newer.label == "港区・築10年以内"
    gap = comparable_gap_pct(newer.median_man * 0.9, newer)
    assert gap is not None and round(gap) == -10
    assert format_gap_pct(gap) == "-10%"
    assert gap_band_label(gap) == "相場より10%以上安い"
    middle = comps.basis_for("港区", "2010年")
    assert middle is not None
    assert middle.label == "港区全体"
    assert comps.basis_for("千代田区", "2010年") is None
    assert comparable_gap_pct(500.0, None) is None
    assert format_gap_pct(None) == "-"


def test_old_seismic_units_are_compared_with_old_seismic_peers() -> None:
    old_code = [
        _listing(200 + i, "港区", 300.0 + i, "1975年3月") for i in range(MIN_COMPARABLE_COUNT)
    ]
    comps = build_market_comps(_minato() + old_code, SNAPSHOT)
    row = comps.rows["港区"]
    old_band = row.band(OLD_SEISMIC_BAND)
    newer_old_band = row.band("築31年以上")
    assert old_band is not None and old_band.count == MIN_COMPARABLE_COUNT
    assert newer_old_band is not None and newer_old_band.count == MIN_COMPARABLE_COUNT
    old_basis = comps.basis_for("港区", "1976年5月")
    assert old_basis is not None
    assert old_basis.label == "港区・旧耐震"
    assert old_basis.median_man < 310
    newer_basis = comps.basis_for("港区", "1985年")
    assert newer_basis is not None
    assert newer_basis.label == "港区・築31年以上"
    assert newer_basis.median_man > 500


def test_thin_area_is_flagged_and_gets_no_basis() -> None:
    rows = build_area_market_rows([_listing(1, "武蔵村山市", 90.0, "1990年")], SNAPSHOT)
    assert rows[0].low_sample is True
    comps = build_market_comps([_listing(1, "武蔵村山市", 90.0, "1990年")], SNAPSHOT)
    assert comps.basis_for("武蔵村山市", "1990年") is None
