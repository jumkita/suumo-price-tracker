"""Note article draft generation."""

from __future__ import annotations

import json

from src.citywide import compare_citywide
from src.daily_insight import TOP_DROP_COUNT, build_daily_insight
from src.diff import select_highlight_drops
from src.drop_context import DropContext
from src.note_draft import (
    NOTE_MD_NAME,
    build_note_draft,
    suggest_note_title,
    write_note_files,
)
from src.property_history import PropertyHistories


def _listing(index: int, price: int, *, ward: str = "千代田区 中古マンション") -> dict:
    return {
        "property_id": f"id{index}",
        "name": f"テストマンション{index}",
        "address": "東京都千代田区丸の内1",
        "price_man": price,
        "area_sqm": 60.0,
        "layout": "2LDK",
        "built_year": "2010年",
        "station": "半蔵門 徒歩5分",
        "walk_minutes": 5,
        "floor": "3階",
        "url": f"https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_{index}/",
    }


def _payload(day: str, prices: list[int]) -> dict:
    listings = [_listing(index, price) for index, price in enumerate(prices, start=1)]
    return {
        "snapshot_date": day,
        "listing_count": len(listings),
        "config_count": 1,
        "configs": [
            {
                "name": "千代田区 中古マンション",
                "listings": listings,
            }
        ],
    }


def _empty_context(day: str) -> DropContext:
    return DropContext(histories=PropertyHistories(), comps=None, snapshot_date=day)


def test_first_day_note_explains_wait() -> None:
    current = _payload("2026-09-08", [5000])
    draft = build_note_draft(current, None, context=_empty_context("2026-09-08"))
    assert draft.headline_kind == "first_day"
    assert "翌日" in draft.markdown
    assert draft.highlight_count == 0


def test_highlights_match_citywide_selection() -> None:
    previous = _payload("2026-09-07", [5000, 6000, 7000, 8000, 9000, 10000, 10000, 11000])
    current_prices = [4800, 5700, 6800, 7600, 8100, 9500, 9900, 10000]
    current = _payload("2026-09-08", current_prices)
    context = _empty_context("2026-09-08")
    draft = build_note_draft(current, previous, context=context)
    insight = build_daily_insight(current, previous)
    comparison = compare_citywide(current, previous)
    assert comparison is not None
    comparison_drops = select_highlight_drops(comparison.drops, TOP_DROP_COUNT)
    for item in comparison_drops:
        assert item.name in draft.markdown
    assert draft.highlight_count == len(comparison_drops)
    assert suggest_note_title(insight).startswith("【2026-09-08】")


def test_write_note_files(tmp_path) -> None:
    previous = _payload("2026-09-07", [5000, 6000])
    current = _payload("2026-09-08", [4800, 6000])
    for payload in (previous, current):
        path = tmp_path / f"daily_prices_{payload['snapshot_date']}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "daily_prices.json").write_text(
        json.dumps(current, ensure_ascii=False), encoding="utf-8"
    )
    json_path, md_path = write_note_files(tmp_path, current, previous)
    assert json_path.exists()
    assert md_path.name == NOTE_MD_NAME
    body = md_path.read_text(encoding="utf-8")
    assert "市況の注目" in body
    assert "前提・免責" in body
    assert "テストマンション1" in body