"""Shared per-listing lookup tests."""

from __future__ import annotations

from src.drop_context import DropContext, cut_band_label, tenure_band_label
from src.market_comps import MIN_COMPARABLE_COUNT, build_market_comps
from src.property_history import PropertyHistories
from src.ward_stats import IndexListing

SNAPSHOT = "2026-10-15"


def _peer(index: int) -> IndexListing:
    return IndexListing(
        listing_id=f"nc_{index}",
        ward="港区",
        name=f"物件{index}",
        price_man=6000,
        area_sqm=66.11,
        tsubo_man=300.0,
        built_year="2010年4月",
        walk_minutes=5,
        layout="2LDK",
        url=f"https://suumo.jp/ms/chuko/tokyo/sc_minato/nc_{index}/",
    )


def test_band_labels_group_days_and_cut_counts() -> None:
    assert tenure_band_label(7) == "1週間以内"
    assert tenure_band_label(8) == "8〜30日"
    assert tenure_band_label(30) == "8〜30日"
    assert tenure_band_label(31) == "31日以上"
    assert cut_band_label(1) == "1回"
    assert cut_band_label(2) == "2回"
    assert cut_band_label(3) == "3回以上"
    assert cut_band_label(5) == "3回以上"


def test_gap_pct_uses_ward_label_and_skips_missing_inputs() -> None:
    comps = build_market_comps([_peer(index) for index in range(MIN_COMPARABLE_COUNT)], SNAPSHOT)
    context = DropContext(histories=PropertyHistories(), comps=comps, snapshot_date=SNAPSHOT)
    # 5400万円 / 66.11m2 = 270万円/坪, 10% under the 300万円/坪 median.
    gap = context.gap_pct("港区 中古マンション", "2012年4月", 5400, 66.11)
    assert gap is not None and round(gap) == -10
    assert context.gap_pct("港区", "2012年4月", 5400, None) is None
    assert context.gap_pct("港区", "2012年4月", 5400, 5.0) is None
    no_comps = DropContext(histories=PropertyHistories(), comps=None, snapshot_date=SNAPSHOT)
    assert no_comps.gap_pct("港区", "2012年4月", 5400, 66.11) is None
