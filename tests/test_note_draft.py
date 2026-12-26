"""Note article draft generation."""

from __future__ import annotations

import json
from pathlib import Path

from src.buyer_prefs import BuyerPrefs, save_buyer_prefs, select_pref_highlights
from src.citywide import compare_citywide
from src.daily_insight import TOP_DROP_COUNT
from src.diff import select_highlight_drops
from src.drop_context import DropContext
from src.note_article import (
    ARTICLE_CHAR_MAX,
    ARTICLE_CHAR_MIN,
    AUTHOR_PLACEHOLDER,
    AUTHOR_PLACEHOLDER_NOTE,
    BANNED_PHRASES,
    article_constraint_errors,
    count_article_chars,
    seismic_article_label,
)
from src.note_competitors import pick_direct_competitor, competitor_from_raw
from src.note_detail import parse_listing_detail_html
from src.note_draft import (
    NOTE_MD_NAME,
    NOTE_SCHEMA_VERSION,
    build_note_draft,
    dated_note_json_name,
    dated_note_md_name,
    write_note_files,
)
from src.property_history import PropertyHistories

ROOT = Path(__file__).resolve().parent.parent
FUNABORI_ARTICLE = ROOT / "data" / "published" / "note_trial_excellent_funabori.md"
TEMPLATE_PATH = ROOT / "data" / "published" / "note_dd_template.md"

DETAIL_HTML = """
<html><body>
<table>
<tr><th>向き</th><td>南西</td></tr>
<tr><th>所在階</th><td>3階</td></tr>
<tr><th>所在階/構造・階建</th><td>3階/SRC12階建</td></tr>
<tr><th>総戸数</th><td>23戸</td></tr>
<tr><th>その他面積</th><td>バルコニー面積：9.02m²</td></tr>
<tr><th>管理費</th><td>1万4910円／月（委託(通勤)）</td></tr>
<tr><th>修繕積立金</th><td>2万5200円／月</td></tr>
<tr><th>敷地の権利形態</th><td>所有権</td></tr>
<tr><th>取引態様</th><td>仲介</td></tr>
<tr><th>引渡可能時期</th><td>相談</td></tr>
<tr><th>リフォーム</th><td>-</td></tr>
</table>
<p>バルコニー東向き、9.02m2。リフォーム履歴有。角住戸。取引態様：＜仲介＞</p>
</body></html>
"""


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


def test_count_article_chars_ignores_whitespace() -> None:
    assert count_article_chars("あい う\nえ") == 4


def test_template_keeps_user_rules() -> None:
    text = TEMPLATE_PATH.read_text(encoding="utf-8")
    assert "マンションDD記事テンプレート（Cursor自動生成用・note最適化V2）" in text
    assert "2,000〜2,500文字" in text
    assert "重複の禁止" in text
    assert "入力データ内に同条件の直接競合なし" in text
    assert AUTHOR_PLACEHOLDER in text
    assert AUTHOR_PLACEHOLDER_NOTE in text
    assert "確認できたこと" in text
    assert "追う／条件付きで追う／追わない" in text
    assert "Markdownの表" in text
    assert "| --- |" not in text
    assert "新耐震基準" in text
    assert "深さは記事側で作らない" in text


def test_funabori_article_meets_template_constraints() -> None:
    text = FUNABORI_ARTICLE.read_text(encoding="utf-8")
    count = count_article_chars(text)
    assert ARTICLE_CHAR_MIN <= count <= ARTICLE_CHAR_MAX
    assert article_constraint_errors(text) == []
    assert AUTHOR_PLACEHOLDER in text
    assert AUTHOR_PLACEHOLDER_NOTE in text
    assert "クレストフォルム船堀" in text
    assert "条件付きで追う" in text
    assert "内見してから" not in text
    assert "## 結論：この値段で追う価値はあるか" in text
    assert "## 1. なぜこの値段か（Price + Deal）" in text
    assert "## 短い前提" not in text
    assert "| --- |" not in text
    assert "新耐震基準" in text
    assert "自治体のハザードマップ（洪水・高潮等の浸水想定確認）" in text
    for phrase in BANNED_PHRASES:
        assert phrase not in text
    assert "値下げ176" not in text
    assert "継続掲載" not in text


def test_parse_listing_detail_html_reads_orientation_conflict() -> None:
    detail = parse_listing_detail_html(DETAIL_HTML, url="https://example.test")
    assert detail.orientation == "南西"
    assert detail.feature_orientation == "東"
    assert detail.orientation_conflict is True
    assert detail.management_fee_yen == 14910
    assert detail.repair_reserve_yen == 25200
    assert detail.monthly_cost_yen == 40110
    assert detail.rights == "所有権"
    assert detail.deal_type == "仲介"
    assert "SRC12階建" in detail.structure


def test_competitor_must_exist_in_input_listings() -> None:
    target = competitor_from_raw(
        _listing(
            1,
            6490,
            name="エクセレント船堀",
            area_sqm=83.91,
            layout="3LDK",
            built_year="2002年9月",
            station="都営新宿線「船堀」徒歩6分",
            walk_minutes=6,
        )
    )
    listings = [
        _listing(
            1,
            6490,
            name="エクセレント船堀",
            area_sqm=83.91,
            layout="3LDK",
            built_year="2002年9月",
            station="都営新宿線「船堀」徒歩6分",
            walk_minutes=6,
        ),
        _listing(
            2,
            6490,
            name="クレストフォルム船堀",
            area_sqm=80.86,
            layout="3LDK",
            built_year="2001年6月",
            station="都営新宿線「船堀」徒歩6分",
            walk_minutes=6,
        ),
        _listing(
            3,
            4000,
            name="別駅の物件",
            station="西葛西 徒歩6分",
            walk_minutes=6,
            area_sqm=80.0,
            built_year="2001年",
            layout="3LDK",
        ),
        _listing(
            4,
            8698,
            name="ル モンド船堀",
            area_sqm=81.78,
            layout="3LDK",
            built_year="2002年6月",
            station="都営新宿線「船堀」徒歩2分",
            walk_minutes=2,
        ),
    ]
    picked = pick_direct_competitor(target, listings)
    assert picked is not None
    assert picked.name == "クレストフォルム船堀"


def test_first_day_note_explains_wait() -> None:
    current = _payload("2026-09-08", [5000])
    draft = build_note_draft(current, None, context=_empty_context("2026-09-08"))
    assert draft.headline_kind == "first_day"
    assert "翌日" in draft.markdown
    assert draft.highlight_count == 0
    assert draft.selected_property_id == ""
    assert "テストマンション1" not in draft.markdown
    assert "値下げ:" not in draft.markdown
    assert "継続掲載" not in draft.markdown


def test_no_drop_note_is_not_a_property_article() -> None:
    previous = _payload("2026-09-07", [5000, 6000])
    current = _payload("2026-09-08", [5000, 6000])
    draft = build_note_draft(current, previous, context=_empty_context("2026-09-08"))
    assert draft.selected_property_id == ""
    assert draft.candidates == ()
    assert "値下げなし" in draft.title or "注目できる値下げなし" in draft.title
    assert "特定物件のDD記事にはしていません" in draft.markdown
    assert "テストマンション1" not in draft.markdown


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
    assert top.name in draft.title
    assert "半蔵門徒歩5分" in draft.title
    assert top.name in draft.markdown
    for item in highlights[1:]:
        assert item.name not in draft.title
    listing_names = {row["name"] for row in current["configs"][0]["listings"]}
    for item in highlights[1:]:
        if item.name in draft.markdown:
            assert item.name in listing_names
    assert [item.rank for item in draft.candidates] == list(range(1, len(highlights) + 1))
    assert draft.candidates[0].property_id == top.property_id
    assert "市況の注目（全市況" not in draft.markdown
    assert "値下げ:" not in draft.markdown
    assert "継続掲載" not in draft.markdown
    assert AUTHOR_PLACEHOLDER in draft.markdown
    assert AUTHOR_PLACEHOLDER_NOTE in draft.markdown
    for phrase in BANNED_PHRASES:
        assert phrase not in draft.markdown
    assert "スコアカード" in draft.markdown
    assert "## 結論：この値段で追う価値はあるか" in draft.markdown
    assert "| --- |" not in draft.markdown
    assert "* **総合：" in draft.markdown
    assert "新耐震基準" in draft.markdown
    assert "クレストフォルム" not in draft.markdown
    assert article_constraint_errors(draft.markdown) == []


def test_note_draft_follows_buyer_prefs_not_citywide_rate() -> None:
    previous = _payload(
        "2026-09-07",
        [2000, 6200],
        listings=[
            _listing(
                1,
                2000,
                name="築古安値",
                ward="足立区 中古マンション",
                address="東京都足立区",
                area_sqm=28.0,
                layout="1K",
                built_year="1978年",
                walk_minutes=18,
            ),
            _listing(
                2,
                6200,
                name="希望どおり",
                ward="世田谷区 中古マンション",
                address="東京都世田谷区",
                area_sqm=68.0,
                layout="3LDK",
                built_year="2015年",
                walk_minutes=7,
            ),
        ],
    )
    current = _payload(
        "2026-09-08",
        [1500, 5800],
        listings=[
            _listing(
                1,
                1500,
                name="築古安値",
                ward="足立区 中古マンション",
                address="東京都足立区",
                area_sqm=28.0,
                layout="1K",
                built_year="1978年",
                walk_minutes=18,
            ),
            _listing(
                2,
                5800,
                name="希望どおり",
                ward="世田谷区 中古マンション",
                address="東京都世田谷区",
                area_sqm=68.0,
                layout="3LDK",
                built_year="2015年",
                walk_minutes=7,
            ),
        ],
    )
    prefs = BuyerPrefs(
        price_min_man=4000,
        price_max_man=9000,
        max_built_age=25,
        min_area_sqm=55,
        max_walk_minutes=15,
        layouts=("2LDK", "3LDK", "4LDK+"),
    )
    comparison = compare_citywide(current, previous)
    assert comparison is not None
    citywide = select_highlight_drops(comparison.drops, TOP_DROP_COUNT)
    personal = select_pref_highlights(comparison.drops, TOP_DROP_COUNT, prefs, "2026-09-08")
    assert citywide[0].name == "築古安値"
    assert personal[0].name == "希望どおり"
    draft = build_note_draft(
        current,
        previous,
        context=_empty_context("2026-09-08"),
        prefs=prefs,
    )
    assert draft.selected_property_name == "希望どおり"
    assert "希望どおり" in draft.title
    assert "築古安値" not in draft.title
    assert draft.candidates[0].name == "希望どおり"
    assert "4000〜9000万円" in draft.prefs_summary


def test_write_note_files_reads_saved_buyer_prefs(tmp_path) -> None:
    previous = _payload(
        "2026-09-07",
        [2000, 6200],
        listings=[
            _listing(1, 2000, name="築古安値", layout="1K", built_year="1978年", area_sqm=28.0),
            _listing(2, 6200, name="希望どおり", layout="3LDK", built_year="2015年", area_sqm=68.0),
        ],
    )
    current = _payload(
        "2026-09-08",
        [1500, 5800],
        listings=[
            _listing(1, 1500, name="築古安値", layout="1K", built_year="1978年", area_sqm=28.0),
            _listing(2, 5800, name="希望どおり", layout="3LDK", built_year="2015年", area_sqm=68.0),
        ],
    )
    save_buyer_prefs(
        tmp_path / "buyer_prefs.json",
        BuyerPrefs(price_min_man=4000, min_area_sqm=55, layouts=("3LDK",)),
    )
    write_note_files(tmp_path, current, previous, fetch_details=False)
    payload = json.loads((tmp_path / "note_draft.json").read_text(encoding="utf-8"))
    assert payload["highlight_source"] == "your_highlights"
    assert payload["selected_property_name"] == "希望どおり"
    assert payload["candidates"][0]["name"] == "希望どおり"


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
    assert AUTHOR_PLACEHOLDER in body
    assert "万円/坪" not in body


def test_write_note_files_keeps_dated_copies(tmp_path) -> None:
    previous = _payload("2026-09-07", [5000, 6000])
    current = _payload("2026-09-08", [4800, 6000])
    for payload in (previous, current):
        path = tmp_path / f"daily_prices_{payload['snapshot_date']}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "daily_prices.json").write_text(
        json.dumps(current, ensure_ascii=False), encoding="utf-8"
    )
    older = tmp_path / dated_note_md_name("2026-09-07")
    older.write_text("previous-day-article", encoding="utf-8")
    json_path, md_path = write_note_files(
        tmp_path, current, previous, fetch_details=False
    )
    assert json_path.exists()
    assert md_path.name == NOTE_MD_NAME
    body = md_path.read_text(encoding="utf-8")
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    dated_md = tmp_path / dated_note_md_name("2026-09-08")
    dated_json = tmp_path / dated_note_json_name("2026-09-08")
    assert dated_md.exists()
    assert dated_json.exists()
    assert dated_md.read_text(encoding="utf-8") == body
    assert older.read_text(encoding="utf-8") == "previous-day-article"
    assert AUTHOR_PLACEHOLDER in body
    assert "テストマンション1" in body
    assert "値下げ:" not in body
    assert "継続掲載" not in body
    assert payload["schema_version"] == NOTE_SCHEMA_VERSION
    assert payload["selected_property_id"] == "id1"
    assert payload["candidates"][0]["rank"] == 1
    assert payload["candidates"][0]["name"] == "テストマンション1"
    assert payload["copy_md_path"] == "data/published/note_draft.md"
    assert payload["dated_md_path"] == "data/published/note_draft_2026-09-08.md"
    assert "| --- |" not in body
    assert "## 結論：この値段で追う価値はあるか" in body


def test_seismic_article_label_follows_v2_wording() -> None:
    assert seismic_article_label("2002年9月") == "新耐震基準"
    assert seismic_article_label("1984年") == "新耐震基準"
    assert seismic_article_label("1982年6月") == "新耐震の目安（確認済証の日付を要確認）"
    assert seismic_article_label("1981年") == "新耐震の目安（確認済証の日付を要確認）"
    assert seismic_article_label("1980年3月") == "旧耐震"
