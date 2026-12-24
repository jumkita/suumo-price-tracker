"""Note article draft generation."""

from __future__ import annotations

import json

from src.citywide import compare_citywide
from src.daily_insight import TOP_DROP_COUNT
from src.diff import select_highlight_drops
from src.drop_context import DropContext
from src.note_draft import (
    NOTE_MD_NAME,
    build_note_draft,
    write_note_files,
)
from src.property_history import PropertyHistories


def _listing(
    index: int,
    price: int,
    *,
    ward: str = "千代田区 中古マンション",
    **overrides: object,
) -> dict:
    listing = {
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
    listing.update(overrides)
    return listing


def _payload(day: str, prices: list[int], listings: list[dict] | None = None) -> dict:
    rows = listings or [_listing(index, price) for index, price in enumerate(prices, start=1)]
    return {
        "snapshot_date": day,
        "listing_count": len(rows),
        "config_count": 1,
        "configs": [
            {
                "name": "千代田区 中古マンション",
                "listings": rows,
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
    assert draft.selected_property_id == ""
    assert "テストマンション1" not in draft.markdown
    assert "この物件のDD" not in draft.markdown
    assert "今日の読み取り" not in draft.markdown


def test_no_drop_note_is_not_a_property_article() -> None:
    previous = _payload("2026-09-07", [5000, 6000])
    current = _payload("2026-09-08", [5000, 6000])
    draft = build_note_draft(current, previous, context=_empty_context("2026-09-08"))
    assert draft.selected_property_id == ""
    assert draft.candidates == ()
    assert "値下げなし" in draft.title
    assert "特定物件のDD記事にはしていません" in draft.markdown
    assert "テストマンション1" not in draft.markdown
    assert "この物件のDD" not in draft.markdown


def test_default_draft_covers_only_rank_one_highlight() -> None:
    previous = _payload("2026-09-07", [5000, 6000, 7000, 8000, 9000, 10000, 10000, 11000])
    current_prices = [4800, 5700, 6800, 7600, 8100, 9500, 9900, 10000]
    current = _payload("2026-09-08", current_prices)
    context = _empty_context("2026-09-08")
    draft = build_note_draft(current, previous, context=context)
    comparison = compare_citywide(current, previous)
    assert comparison is not None
    highlights = select_highlight_drops(comparison.drops, TOP_DROP_COUNT)
    assert highlights
    top = highlights[0]
    assert draft.selected_property_id == top.property_id
    assert draft.title == f"【2026-09-08】千代田区 {top.name}：△10.0%のDDメモ"
    assert top.name in draft.markdown
    for item in highlights[1:]:
        assert item.name not in draft.markdown
        assert item.name not in draft.title
    assert [item.rank for item in draft.candidates] == list(range(1, len(highlights) + 1))
    assert draft.candidates[0].property_id == top.property_id
    assert "市況の注目（全市況" not in draft.markdown
    assert "今日の読み取り" not in draft.markdown
    assert "以下はダッシュボード用" not in draft.markdown


def test_switching_property_id_rebuilds_one_listing_draft() -> None:
    previous = _payload("2026-09-07", [5000, 6000, 9000])
    current = _payload("2026-09-08", [4800, 5700, 8100])
    context = _empty_context("2026-09-08")
    comparison = compare_citywide(current, previous)
    assert comparison is not None
    highlights = select_highlight_drops(comparison.drops, TOP_DROP_COUNT)
    assert len(highlights) >= 2
    other = highlights[1]
    draft = build_note_draft(
        current,
        previous,
        context=context,
        property_id=other.property_id,
    )
    assert draft.selected_property_id == other.property_id
    assert other.name in draft.markdown
    assert other.name in draft.title
    assert highlights[0].name not in draft.markdown
    assert highlights[0].name not in draft.title


def test_missing_optional_fields_are_omitted() -> None:
    previous = _payload(
        "2026-09-07",
        [5000],
        listings=[
            _listing(
                1,
                5000,
                address="",
                area_sqm=None,
                layout="",
                built_year="",
                station="",
                walk_minutes=None,
                floor="",
                url="",
            )
        ],
    )
    current = _payload(
        "2026-09-08",
        [4500],
        listings=[
            _listing(
                1,
                4500,
                address="",
                area_sqm=None,
                layout="",
                built_year="",
                station="",
                walk_minutes=None,
                floor="",
                url="",
            )
        ],
    )
    draft = build_note_draft(current, previous, context=_empty_context("2026-09-08"))
    body = draft.markdown
    assert "テストマンション1" in body
    assert "**前日比**" in body
    assert "**所在地**" not in body
    assert "**間取り・面積**" not in body
    assert "**築年・耐震**" not in body
    assert "**駅**" not in body
    assert "**階数**" not in body
    assert "**掲載日数**" not in body
    assert "**値下げ回数**" not in body
    assert "**価格履歴**" not in body
    assert "**相場比**" not in body
    assert "**SUUMO**" not in body
    assert "万円/坪" not in body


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
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert "この物件のDD" in body
    assert "前提・免責" in body
    assert "テストマンション1" in body
    assert "テストマンション2" not in body
    assert payload["selected_property_id"] == "id1"
    assert payload["candidates"][0]["rank"] == 1
    assert payload["candidates"][0]["name"] == "テストマンション1"
    assert payload["title"].startswith("【2026-09-08】千代田区 テストマンション1")
