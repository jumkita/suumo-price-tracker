"""Static site builder tests."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.build_site import _drop_rows, _filter_options, build_site
from src.diff import PriceChange
from src.drop_context import DropContext
from src.market_comps import MIN_COMPARABLE_COUNT, build_market_comps
from src.property_history import PropertyHistories
from src.ward_stats import IndexListing

SNAPSHOT_DATE = "2026-09-08"


def _empty_context() -> DropContext:
    return DropContext(histories=PropertyHistories(), comps=None, snapshot_date=SNAPSHOT_DATE)


def _peer(index: int, tsubo_man: float) -> IndexListing:
    return IndexListing(
        listing_id=f"nc_{900 + index}",
        ward="千代田区",
        name=f"比較物件{index}",
        price_man=5000,
        area_sqm=60.0,
        tsubo_man=tsubo_man,
        built_year="2010年",
        walk_minutes=5,
        layout="2LDK",
        url=f"https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_{900 + index}/",
    )


def test_build_site_writes_index(tmp_path: Path) -> None:
    publish = tmp_path / "published"
    site = tmp_path / "site"
    publish.mkdir()
    payload = {
        "snapshot_date": "2026-09-08",
        "generated_at": "2026-09-08T08:00:00+09:00",
        "config_count": 1,
        "listing_count": 1,
        "configs": [
            {
                "name": "千代田区 中古マンション",
                "search_url": "https://suumo.jp/x",
                "max_pages": 1,
                "enabled": True,
                "listing_count": 1,
                "fetched_at": "2026-09-08T08:00:00",
                "listings": [
                    {
                        "property_id": "fp1",
                        "name": "テストマンション",
                        "address": "東京都千代田区",
                        "price_man": 4800,
                        "area_sqm": 60.0,
                        "layout": "2LDK",
                        "built_year": "2010年",
                        "station": "東京メトロ半蔵門線「半蔵門」徒歩5分",
                        "walk_minutes": 5,
                        "floor": "3階",
                        "url": "https://suumo.jp/x",
                    }
                ],
            }
        ],
    }
    prev = {
        **payload,
        "snapshot_date": "2026-09-07",
        "configs": [
            {
                **payload["configs"][0],
                "listings": [
                    {
                        **payload["configs"][0]["listings"][0],
                        "price_man": 5000,
                    }
                ],
            }
        ],
    }
    (publish / "daily_prices.json").write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )
    (publish / "daily_prices_2026-09-07.json").write_text(
        json.dumps(prev, ensure_ascii=False),
        encoding="utf-8",
    )
    (publish / "daily_prices_2026-09-08.json").write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )
    index = build_site(publish, site, enrich_floor=False)
    html = index.read_text(encoding="utf-8")
    assert "SUUMO価格トラッキング" in html
    assert "値下げ一覧" in html
    assert "X投稿下書き（23区+市部まとめて）" in html
    assert "東京23区+市部 中古マンション" in html
    assert "監視エリア数" in html
    assert "監視エリア" in html
    assert "テストマンション" in html
    assert "半蔵門" in html
    assert "徒歩5分" in html
    assert "60.00m2" in html
    assert "2LDK" in html
    assert "3階" in html
    assert "viewport" in html
    assert "価格履歴" in html
    assert "2026-09-07 5000万円" in html
    assert "2026-09-08 4800万円" in html
    assert "平均価格の推移" not in html
    assert "東京都千代田区" in html
    assert "千代田区" in html
    assert "4000万円〜5000万円" in html
    assert "5000万円〜6000万円" in html
    assert "60〜70m2" in html
    assert 'data-old-filter="5000万円〜6000万円"' in html
    assert 'data-new-filter="4000万円〜5000万円"' in html
    assert 'data-area-filter="60〜70m2"' in html
    assert "5分以内" in html
    assert "data-filter=" in html
    assert 'data-filter-mode="text"' in html
    assert 'data-filter-mode="walk"' in html
    assert "data-key=" in html
    assert "drops-table" in html
    assert "築16年" in html
    assert "<select" in html
    assert 'input type="search"' in html
    assert "並び替え" in html
    assert "昇順" in html
    assert "降順" in html
    assert "すべて" in html
    assert "今日の読み取り" in html
    assert "値下げが広め" in html
    assert "市況の注目（条件なし）" in html
    assert "値下げ額が大きい物件" not in html
    assert "希望条件" in html
    assert "prefs-min-year" in html
    assert "2000年以降" in html
    assert "あなたの注目" in html
    assert "坪単価マップ" in html
    assert "坪単価" in html
    assert "新規掲載" in html
    assert "掲載終了" in html
    assert "お気に入り" in html
    assert "data-watch-id=" in html
    assert "新着の値下げ" in html
    assert "値下げと坪単価の推移" in html
    assert "price-map-svg" in html
    assert "ファミリー目安" in html
    assert "世田谷区" in html
    assert "値下げ率" in html
    assert "data-rate-sort" in html
    assert "△4.0%" in html
    assert "注目: テストマンション" in html
    assert "掲載日数" in html
    assert 'data-tenure="2日以上"' in html
    assert 'data-cuts="1回（初回比-4.0%）"' in html
    assert "相場比" in html
    assert 'data-gap-basis="比較できる掲載が少ないため相場比は出していません"' in html
    assert "エリア別の相場表" in html
    assert "70m2換算" in html
    assert "要確認の価格変動（0件）" in html
    assert "成約価格ではありません" in html
    assert 'aria-pressed="true"' in html
    assert 'id="price-map-caption"' in html
    assert 'id="price-map-tooltip"' in html
    assert "町名が出ます" in html
    assert "scrollIntoView" not in html
    assert 'id="town-price-table"' in html
    assert "売出と取引の坪単価" in html
    assert "取引価格データはまだありません。" in html
    assert "継続掲載の売出価格指数" in html
    assert 'class="trend-window" open' in html
    assert 'data-seismic="新耐震"' in html
    assert "<th>旧耐震</th>" in html
    assert "今日のブログ下書き" in html
    assert "今日のブログ下書きはまだありません" in html


def test_filter_options_sort_price_and_area_numerically() -> None:
    cheap = PriceChange(
        property_id="cheap",
        name="安い物件",
        old_price_man=2500,
        new_price_man=2000,
        delta_man=-500,
        url="https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_1/",
        address="東京都千代田区",
        station="",
        station_name="東京",
        walk_minutes=3,
        area_sqm=25.0,
        layout="1K",
        floor="2階",
        ward_name="千代田区",
        built_year="2010年",
    )
    expensive = PriceChange(
        property_id="expensive",
        name="高い物件",
        old_price_man=200000,
        new_price_man=190000,
        delta_man=-10000,
        url="https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_2/",
        address="東京都港区",
        station="",
        station_name="半蔵門",
        walk_minutes=25,
        area_sqm=125.0,
        layout="3LDK",
        floor="10階",
        ward_name="港区",
        built_year="2015年",
    )
    options = _filter_options([expensive, cheap], _empty_context())
    assert options["band"] == ["2000万円〜3000万円", "19億円〜19億1000万円"]
    assert options["old"] == ["2000万円〜3000万円", "20億円〜20億1000万円"]
    assert options["new"] == ["2000万円〜3000万円", "19億円〜19億1000万円"]
    assert options["area"] == ["20〜30m2", "120〜130m2"]


def _chiyoda_drop(*, relisted: bool) -> PriceChange:
    return PriceChange(
        property_id="fp_0123456789abcdef",
        name="相場比マンション",
        old_price_man=5000,
        new_price_man=4800,
        delta_man=-200,
        url="https://suumo.jp/ms/chuko/tokyo/sc_chiyoda/nc_200/",
        address="東京都千代田区",
        station="",
        station_name="半蔵門",
        walk_minutes=5,
        area_sqm=60.0,
        layout="2LDK",
        floor="3階",
        ward_name="千代田区",
        built_year="2010年",
        relisted=relisted,
    )


def test_drop_rows_compare_with_same_age_band_and_mark_relisting() -> None:
    peers = [_peer(index, 300.0) for index in range(MIN_COMPARABLE_COUNT)]
    context = DropContext(
        histories=PropertyHistories(),
        comps=build_market_comps(peers, SNAPSHOT_DATE),
        snapshot_date=SNAPSHOT_DATE,
    )
    html = _drop_rows([_chiyoda_drop(relisted=True)], context)
    # 4800万円 / 60m2 is about 264万円/坪, 12% under the 300万円/坪 median.
    assert 'data-gap="-12%"' in html
    assert 'data-gap-filter="相場より10%以上安い"' in html
    assert "千代田区・築11〜20年の坪単価中央値 300万円/坪（10件）と比較" in html
    assert 'data-relisted="1"' in html
    assert 'data-built-year="2010"' in html
    assert "掲載替え" in html


def test_drop_rows_skip_market_gap_when_comparables_are_thin() -> None:
    peers = [_peer(index, 300.0) for index in range(MIN_COMPARABLE_COUNT - 1)]
    context = DropContext(
        histories=PropertyHistories(),
        comps=build_market_comps(peers, SNAPSHOT_DATE),
        snapshot_date=SNAPSHOT_DATE,
    )
    html = _drop_rows([_chiyoda_drop(relisted=False)], context)
    assert 'data-gap="-"' in html
    assert "比較できる掲載が少ないため相場比は出していません" in html
    assert "data-relisted" not in html
    assert "掲載替え" not in html


def test_build_site_lists_new_city_without_price_drop(tmp_path: Path) -> None:
    publish = tmp_path / "published"
    site = tmp_path / "site"
    publish.mkdir()
    city_listing = {
        "property_id": "fp_city",
        "name": "市部マンション",
        "address": "東京都八王子市",
        "price_man": 3200,
        "area_sqm": 55.0,
        "layout": "2LDK",
        "built_year": "2005年",
        "station": "京王線「京王八王子」徒歩8分",
        "walk_minutes": 8,
        "floor": "5階",
        "url": "https://suumo.jp/ms/chuko/tokyo/sc_hachioji/nc_1/",
    }
    ward_listing = {
        "property_id": "fp1",
        "name": "テストマンション",
        "address": "東京都千代田区",
        "price_man": 4800,
        "area_sqm": 60.0,
        "layout": "2LDK",
        "built_year": "2010年",
        "station": "東京メトロ半蔵門線「半蔵門」徒歩5分",
        "walk_minutes": 5,
        "floor": "3階",
        "url": "https://suumo.jp/x",
    }
    current = {
        "snapshot_date": "2026-09-11",
        "generated_at": "2026-09-11T08:00:00+09:00",
        "config_count": 2,
        "listing_count": 2,
        "configs": [
            {
                "name": "千代田区 中古マンション",
                "search_url": "https://suumo.jp/x",
                "max_pages": 1,
                "enabled": True,
                "listing_count": 1,
                "fetched_at": "2026-09-11T08:00:00",
                "listings": [ward_listing],
            },
            {
                "name": "八王子市 中古マンション",
                "search_url": "https://suumo.jp/y",
                "max_pages": 1,
                "enabled": True,
                "listing_count": 1,
                "fetched_at": "2026-09-11T08:00:00",
                "listings": [city_listing],
            },
        ],
    }
    previous = {
        "snapshot_date": "2026-09-10",
        "generated_at": "2026-09-10T08:00:00+09:00",
        "config_count": 1,
        "listing_count": 1,
        "configs": [
            {
                **current["configs"][0],
                "listings": [{**ward_listing, "price_man": 5000}],
            }
        ],
    }
    (publish / "daily_prices.json").write_text(
        json.dumps(current, ensure_ascii=False),
        encoding="utf-8",
    )
    (publish / "daily_prices_2026-09-10.json").write_text(
        json.dumps(previous, ensure_ascii=False),
        encoding="utf-8",
    )
    (publish / "daily_prices_2026-09-11.json").write_text(
        json.dumps(current, ensure_ascii=False),
        encoding="utf-8",
    )
    html = build_site(publish, site, enrich_floor=False).read_text(encoding="utf-8")
    assert "八王子市 1件" in html
    assert "市部" in html
    assert "新規監視" in html
    assert "市部マンション" in html
    assert "テストマンション" in html
    assert "値下げ一覧は前日比で下がった物件のみ" in html
    assert "希望条件" in html

