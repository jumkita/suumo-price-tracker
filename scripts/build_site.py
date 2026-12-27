"""Build a mobile-friendly static site from published JSON."""

from __future__ import annotations

import argparse
import html
import json
import logging
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.buyer_prefs import (
    BUILT_AGE_CHOICES,
    LAYOUT_CHOICES,
    MAX_WALK_CHOICES,
    MIN_AREA_CHOICES,
    MIN_BUILT_YEAR_CHOICES,
    area_pref_choices,
)
from src.citywide import CitywideComparison, WardListing, compare_citywide
from src.compact_publish import dated_index_name, write_compact_artifacts
from src.daily_insight import build_daily_insight, previous_payload, render_insight_html
from src.drop_context import DropContext, cut_band_label, tenure_band_label
from src.history import load_daily_payload
from src.diff import (
    SUSPECT_CHANGE_PCT,
    DiffResult,
    PriceChange,
    drop_rate_pct,
    format_drop_rate,
    format_man,
    price_change_pct,
)
from src.listing_display import (
    WALK_FILTERS,
    area_unit_band,
    built_age_years,
    format_built_age,
    parse_built_year,
    price_band,
    price_band_start,
    seismic_code,
    ward_label,
)
from src.listing_fields import parse_floor_from_detail_html, parse_walk_minutes
from src.market_comps import (
    COMPARABLE_BANDS,
    MIN_COMPARABLE_COUNT,
    OLD_SEISMIC_BAND,
    AreaMarketRow,
    ComparableBasis,
    MarketComps,
    build_market_comps,
    comparable_gap_pct,
    describe_basis,
    format_gap_pct,
    gap_band_label,
)
from src.market_trend import (
    MARKET_TREND_NAME,
    TREND_WINDOWS,
    slice_trend_points,
    trend_window_charts,
    trend_window_summary,
)
from src.property_history import (
    ListingTenure,
    PropertyHistories,
    build_property_histories,
    format_cut_summary,
    format_price_history,
    format_tenure,
)
from src.note_dashboard import (
    DashboardNoteDraft,
    load_dashboard_note_draft,
    note_draft_copy_script,
    render_note_draft_section_html,
)
from src.scraper.suumo import default_fetch
from src.tokyo_map import (
    MAP_BASIS_NOTE,
    MAP_SOURCE_NOTE,
    TOWN_MAP_SOURCE_NOTE,
    render_tokyo_map_svg,
)
from src.new_condo import NEW_CONDO_PRICES_NAME, new_condo_ward_map
from src.town_address import (
    TOWN_GEO_DIR,
    TOWN_LABEL_POINTS_PATH,
    align_town_to_geo,
    geo_town_stems,
    town_key,
    town_names,
)
from src.transaction_prices import (
    TRANSACTION_PRICES_NAME,
    TRANSACTION_SOURCE_NOTE,
    transaction_ward_map,
)
from src.tweet_draft import build_tweet_draft
from src.unit_price import LOW_SAMPLE_COUNT, format_unit_price, tsubo_unit_price_man
from src.ward_stats import (
    LISTINGS_INDEX_NAME,
    WARD_UNIT_PRICES_NAME,
    listings_from_index,
    ward_stats_map,
)
from src.wards import (
    CITYWIDE_AREA_LABEL,
    TOKYO_23_WARDS,
    TOKYO_CITIES,
    AreaCoverage,
    area_code_for,
    coverage_from_payload,
)

PUBLISH_DIR = ROOT / "data" / "published"
SITE_DIR = ROOT / "site"
TABLE_SCRIPT = Path(__file__).with_name("drops_table.js")
MAP_SCRIPT = Path(__file__).with_name("price_map.js")
GEOJSON_PATH = ROOT / "data" / "geo" / "tokyo_municipalities.geojson"
logger = logging.getLogger(__name__)

DROP_COLUMNS: tuple[tuple[str, str, str, str], ...] = (
    ("name", "物件名", "text", "text"),
    ("ward", "行政区", "text", "exact"),
    ("address", "住所", "text", "text"),
    ("band", "価格帯", "number", "exact"),
    ("history", "価格履歴", "text", "text"),
    ("old", "旧価格", "number", "price"),
    ("new", "新価格", "number", "price"),
    ("delta", "差額", "number", "exact"),
    ("rate", "値下げ率", "number", "exact"),
    ("tenure", "掲載日数", "number", "exact"),
    ("cuts", "値下げ回数", "number", "exact"),
    ("station", "最寄り駅", "text", "text"),
    ("walk", "駅徒歩", "number", "walk"),
    ("area", "面積", "number", "area"),
    ("tsubo", "坪単価", "number", "exact"),
    ("gap", "相場比", "number", "exact"),
    ("layout", "間取り", "text", "exact"),
    ("built", "築年数", "number", "exact"),
    ("seismic", "耐震", "text", "exact"),
    ("floor", "階数", "text", "exact"),
    ("url", "リンク", "text", "exact"),
)


def _load(path: Path) -> dict | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _escape(text: object) -> str:
    return html.escape("" if text is None else str(text), quote=True)


def _walk_text(minutes: int | None) -> str:
    return f"徒歩{minutes}分" if minutes is not None else "-"


def _area_text(area: float | None) -> str:
    return f"{area:.2f}m2" if area is not None else "-"


def _tsubo_values(price_man: int | None, area_sqm: float | None) -> tuple[str, str, str]:
    unit = tsubo_unit_price_man(price_man, area_sqm)
    text = format_unit_price(unit)
    sort_value = "" if unit is None else f"{unit:.4f}"
    return text, sort_value, text


def _tenure_values(tenure: ListingTenure | None) -> tuple[str, str, str]:
    if tenure is None:
        return "-", "", "-"
    return format_tenure(tenure), str(tenure.observed_days), tenure_band_label(tenure.observed_days)


def _cuts_values(tenure: ListingTenure | None) -> tuple[str, str, str]:
    if tenure is None:
        return "-", "", "-"
    return format_cut_summary(tenure), str(tenure.cut_count), cut_band_label(tenure.cut_count)


def _gap_values(tsubo_man: float | None, basis: ComparableBasis | None) -> tuple[str, str, str]:
    pct = comparable_gap_pct(tsubo_man, basis)
    sort_value = "" if pct is None else f"{pct:.4f}"
    return format_gap_pct(pct), sort_value, gap_band_label(pct)


def enrich_floors(
    drops: list[PriceChange],
    *,
    max_fetch: int = 40,
    interval_sec: float = 1.5,
) -> list[PriceChange]:
    enriched: list[PriceChange] = []
    fetched = 0
    for item in drops:
        floor = item.floor
        if not floor and fetched < max_fetch and item.url:
            try:
                html_text = default_fetch(item.url)
                floor = parse_floor_from_detail_html(html_text) or floor
                fetched += 1
                time.sleep(interval_sec)
            except Exception as exc:  # noqa: BLE001
                logger.warning("floor enrich failed url=%s err=%s", item.url, exc)
        enriched.append(replace(item, floor=floor))
    return enriched


def _attr(value: object) -> str:
    return _escape(value)


def _header_row() -> str:
    cells = []
    for key, label, col_type, _mode in DROP_COLUMNS:
        cells.append(
            f'<th data-key="{key}" data-type="{col_type}">'
            f'<button type="button" class="sort-label" data-sort-key="{key}" data-sort-dir="toggle">'
            f"{_escape(label)}</button>"
            '<span class="sort-btns">'
            f'<button type="button" data-sort-key="{key}" data-sort-dir="asc" aria-label="{_escape(label)} 昇順">▲</button>'
            f'<button type="button" data-sort-key="{key}" data-sort-dir="desc" aria-label="{_escape(label)} 降順">▼</button>'
            "</span></th>"
        )
    return "<tr>" + "".join(cells) + "</tr>"


def _coverage_group(title: str, rows: list[AreaCoverage]) -> str:
    if not rows:
        return ""
    items = "".join(
        f"<li>{_escape(item.label)} {_escape(item.listing_count)}件</li>" for item in rows
    )
    total = sum(item.listing_count for item in rows)
    return (
        "<div>"
        f"<h3>{_escape(title)}</h3>"
        f'<p class="sub">{len(rows)}エリア / {total}件</p>'
        f"<ul>{items}</ul>"
        "</div>"
    )


ExtraColumn = tuple[str, Callable[[WardListing], str]]


def _listing_table(
    rows: list[WardListing],
    empty_text: str,
    extra: ExtraColumn | None = None,
) -> str:
    if not rows:
        return f'<p class="empty-note">{_escape(empty_text)}</p>'
    extra_head = f"<th>{_escape(extra[0])}</th>" if extra else ""
    body = []
    for item in rows:
        listing = item.listing
        walk = listing.walk_minutes
        if walk is None:
            walk = parse_walk_minutes(listing.station)
        tsubo = format_unit_price(
            tsubo_unit_price_man(listing.price_man, listing.area_sqm)
        )
        extra_cell = f"<td>{_escape(extra[1](item))}</td>" if extra else ""
        body.append(
            "<tr>"
            f"<td>{_escape(listing.name)}</td>"
            f"<td>{_escape(ward_label(item.ward_name))}</td>"
            f"<td>{_escape(format_man(listing.price_man))}</td>"
            f"<td>{_escape(_area_text(listing.area_sqm))}</td>"
            f"<td>{_escape(tsubo)}</td>"
            f"{extra_cell}"
            f"<td>{_escape(listing.layout or '-')}</td>"
            f"<td>{_escape(_walk_text(walk))}</td>"
            f"<td><a href='{_escape(listing.url)}' target='_blank' rel='noopener'>SUUMO</a></td>"
            "</tr>"
        )
    return (
        '<div class="table-wrap"><table class="simple-table">'
        "<thead><tr><th>物件名</th><th>行政区</th><th>価格</th><th>面積</th>"
        f"<th>坪単価</th>{extra_head}<th>間取り</th><th>駅徒歩</th><th>リンク</th></tr></thead>"
        f"<tbody>{''.join(body)}</tbody></table></div>"
    )


def _new_listing_gap(context: DropContext) -> ExtraColumn:
    def gap_text(item: WardListing) -> str:
        listing = item.listing
        return format_gap_pct(
            context.gap_pct(item.ward_name, listing.built_year, listing.price_man, listing.area_sqm)
        )

    return ("相場比", gap_text)


def _removed_listing_tenure(histories: PropertyHistories, previous_date: str) -> ExtraColumn:
    def tenure_text(item: WardListing) -> str:
        listing = item.listing
        return format_tenure(
            histories.tenure_for_listing(
                listing.url,
                listing.property_id,
                ward_name=item.ward_name,
                snapshot_date=previous_date,
            )
        )

    return ("掲載日数", tenure_text)


def _suspect_table(changes: list[PriceChange]) -> str:
    if not changes:
        return '<p class="empty-note">要確認の価格変動はありません。</p>'
    body = []
    for item in changes:
        pct = price_change_pct(item.old_price_man, item.new_price_man)
        body.append(
            "<tr>"
            f"<td>{_escape(item.name)}</td>"
            f"<td>{_escape(ward_label(item.ward_name))}</td>"
            f"<td>{_escape(format_man(item.old_price_man))}</td>"
            f"<td>{_escape(format_man(item.new_price_man))}</td>"
            f"<td>{_escape('-' if pct is None else f'{pct:+.0f}%')}</td>"
            f"<td><a href='{_escape(item.url)}' target='_blank' rel='noopener'>SUUMO</a></td>"
            "</tr>"
        )
    return (
        '<div class="table-wrap"><table class="simple-table">'
        "<thead><tr><th>物件名</th><th>行政区</th><th>前日</th><th>今日</th>"
        "<th>変動</th><th>リンク</th></tr></thead>"
        f"<tbody>{''.join(body)}</tbody></table></div>"
    )


def _trend_block(trend: dict | None) -> str:
    points = list((trend or {}).get("points") or [])
    if not points:
        return '<p class="empty-note">推移を出せる日次データがまだありません。</p>'
    blocks = []
    for index, days in enumerate(TREND_WINDOWS):
        sliced = slice_trend_points(points, days)
        charts = "".join(
            f'<h4 class="chart-title">{_escape(spec.title)}</h4>{svg}'
            for spec, svg in trend_window_charts(sliced)
        )
        blocks.append(
            f'<details class="trend-window"{" open" if index == 0 else ""}>'
            f"<summary>直近{days}日</summary>"
            f'<p class="trend-summary">{_escape(trend_window_summary(sliced))}</p>'
            f"{charts}</details>"
        )
    return "".join(blocks)


def _band_cell(row: AreaMarketRow, label: str) -> str:
    band = row.band(label)
    if band is None or band.median_man is None:
        return "<td>-</td>"
    marker = "*" if band.count < LOW_SAMPLE_COUNT else ""
    return f"<td>{band.median_man:.0f}{marker}<small>{band.count}件</small></td>"


def _area_table(rows: list[AreaMarketRow]) -> str:
    if not rows:
        return '<p class="empty-note">集計できる掲載がありません。</p>'
    band_heads = "".join(f"<th>{_escape(label)}</th>" for label in COMPARABLE_BANDS)
    body = []
    for row in rows:
        note = '<small class="low-sample">参考値</small>' if row.low_sample else ""
        spread = (
            "-"
            if row.p25_man is None or row.p75_man is None
            else f"{row.p25_man:.0f}〜{row.p75_man:.0f}"
        )
        body.append(
            "<tr>"
            f"<td>{_escape(row.ward)}{note}</td>"
            f"<td>{row.count}</td>"
            f"<td><strong>{_escape(format_unit_price(row.median_man))}</strong></td>"
            f"<td>{_escape(spread)}</td>"
            f"<td>{_escape(format_man(row.standard_unit_man))}</td>"
            + "".join(_band_cell(row, label) for label in COMPARABLE_BANDS)
            + "</tr>"
        )
    return (
        '<div class="table-wrap"><table class="simple-table area-table">'
        "<thead><tr><th>エリア</th><th>件数</th><th>坪単価 中央値</th>"
        "<th>中央50%（万円/坪）</th><th>70m2換算</th>"
        f"{band_heads}</tr></thead>"
        f"<tbody>{''.join(body)}</tbody></table></div>"
    )


def _market_section(comps: MarketComps | None) -> str:
    rows = list(comps.rows.values()) if comps is not None else []
    wards = [row for row in rows if row.kind == "ward"]
    cities = [row for row in rows if row.kind != "ward"]
    return f"""
    <section class="card" id="market-section">
      <h2>エリア別の相場表</h2>
      <p class="sub">掲載中の売出価格から出した坪単価の中央値です（成約価格ではありません）。中央50%は安い方から25%〜75%の幅で、70m2換算は中央値×70m2です。築年帯の＊は{LOW_SAMPLE_COUNT}件未満の参考値です。{OLD_SEISMIC_BAND}（1981年5月以前の竣工）は相場が大きく違うため別枠にし、築31年以上には含めていません。値下げ一覧の「相場比」は、同じ区・同じ築年帯の中央値（{MIN_COMPARABLE_COUNT}件未満なら区全体）と比べています。駅距離・階数・向きは考慮していません。</p>
      <details class="fold-inner" open>
        <summary>23区（{len(wards)}区）</summary>
        {_area_table(wards)}
      </details>
      <details class="fold-inner">
        <summary>市部（{len(cities)}市）</summary>
        {_area_table(cities)}
      </details>
    </section>
    """


def _area_codes_json() -> str:
    codes = {name: code for name, code in (*TOKYO_23_WARDS, *TOKYO_CITIES)}
    return json.dumps(codes, ensure_ascii=False)


def _price_cell(value: object) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value):.0f}"
    except (TypeError, ValueError):
        return "-"


def _compare_section(
    ward_prices: dict | None,
    new_condo: dict | None,
    transactions: dict | None,
) -> str:
    used = ward_stats_map(ward_prices or {})
    new_wards = new_condo_ward_map(new_condo)
    trade = transaction_ward_map(transactions)
    rows = []
    for name, _code in (*TOKYO_23_WARDS, *TOKYO_CITIES):
        used_row = used.get(name) or {}
        new_row = new_wards.get(name) or {}
        trade_row = trade.get(name) or {}
        rows.append(
            "<tr>"
            f"<td>{_escape(name)}</td>"
            f"<td>{_price_cell(used_row.get('median_man'))}</td>"
            f"<td>{_price_cell(new_row.get('median_man'))}</td>"
            f"<td>{_price_cell(trade_row.get('median_man'))}</td>"
            f"<td>{int(trade_row.get('count') or 0)}</td>"
            "</tr>"
        )
    new_note = (
        f"新築は価格が1つに決まる住戸・タイプだけを集計し、価格未定と価格帯は除いています。"
        f"取得日 {_escape((new_condo or {}).get('snapshot_date') or '未取得')}、"
        f"{int((new_condo or {}).get('priced_count') or 0)}件。"
        if new_condo
        else "新築マンションの売出はまだ取得していません。"
    )
    trade_note = (
        f"{_escape(TRANSACTION_SOURCE_NOTE)}。"
        f"{_escape((transactions or {}).get('period_from') or '')}〜"
        f"{_escape((transactions or {}).get('period_to') or '')}の"
        f"中古マンション等・不動産取引価格情報です。"
        "取引価格はアンケートに基づく成約に近い数字で、売出価格とは別です。"
        "取引価格情報と成約価格情報は重複しうるため、ここでは取引価格情報だけを使っています。"
        "公表価格は有効数字2桁です。"
        if transactions
        else "取引価格データはまだありません。"
    )
    return f"""
    <section class="card" id="price-compare">
      <h2>売出と取引の坪単価</h2>
      <p class="sub">中古と新築の売出中央値、国交省の取引価格中央値を並べています。単位は万円/坪です。新築と中古は混ぜていません。</p>
      <p class="sub">{new_note}</p>
      <p class="sub">{trade_note}</p>
      <div class="table-wrap"><table class="simple-table">
        <thead><tr><th>エリア</th><th>中古売出</th><th>新築売出</th><th>取引価格</th><th>取引件数</th></tr></thead>
        <tbody>{''.join(rows)}</tbody>
      </table></div>
    </section>
    """


def _map_section(ward_prices: dict | None, snapshot_date: str) -> str:
    stats = ward_stats_map(ward_prices or {})
    ward_svg = render_tokyo_map_svg(stats, kind="ward", metric="mean")
    return f"""
    <section class="card" id="price-map" data-snapshot-date="{_attr(snapshot_date)}"
      data-low-sample="{LOW_SAMPLE_COUNT}" data-suspect-pct="{SUSPECT_CHANGE_PCT:.0f}">
      <h2>坪単価マップ</h2>
      <p class="sub">掲載中の中古マンションの売出坪単価です。希望条件を入れると、条件に合う物件だけで再計算します。区をタップすると町ごとの地図と表が出ます。地図の数字は万円/坪です。町にカーソルを合わせるかタップすると町名が出ます。同じ町の丁目はまとめています。2020年境界にない町は代表点に数字を出します。町をタップすると値下げ一覧をその町に絞ります。</p>
      <div class="map-toolbar" role="group" aria-label="地図の表示切り替え">
        <button type="button" data-map-kind="ward" class="is-active" aria-pressed="true">23区</button>
        <button type="button" data-map-kind="city" aria-pressed="false">市部</button>
        <button type="button" data-map-metric="mean" class="is-active" aria-pressed="true">平均</button>
        <button type="button" data-map-metric="median" aria-pressed="false">中央値</button>
        <button type="button" id="map-clear-ward">エリア絞り込み解除</button>
      </div>
      <p class="map-caption" id="price-map-caption">23区・平均坪単価（万円/坪）／ 希望条件なし</p>
      <div id="price-map-svg">{ward_svg}</div>
      <div id="price-map-tooltip" class="price-map-tooltip" hidden></div>
      <p class="sub" id="price-map-detail">地図の数字は万円/坪です。町にカーソルを合わせると町名が出ます。タップすると中央値と件数も出ます。</p>
      <div id="town-price-table"></div>
      <p class="sub">{_escape(MAP_BASIS_NOTE)}</p>
      <p class="sub">{_escape(MAP_SOURCE_NOTE)}</p>
      <p class="sub" id="town-map-source" hidden>{_escape(TOWN_MAP_SOURCE_NOTE)}</p>
      <script type="application/json" id="area-codes">{_area_codes_json()}</script>
    </section>
    """


def _coverage_section(current: dict) -> str:
    rows = coverage_from_payload(current)
    wards = [item for item in rows if item.kind == "ward"]
    cities = [item for item in rows if item.kind == "city"]
    others = [item for item in rows if item.kind == "other"]
    return (
        '<details class="card fold">'
        "<summary>監視エリア</summary>"
        '<p class="sub">値下げ一覧は前日比で下がった物件のみです。'
        "市部を含む全エリアの件数はここに出ます。</p>"
        '<div class="area-lists">'
        f"{_coverage_group('23区', wards)}"
        f"{_coverage_group('市部', cities)}"
        f"{_coverage_group('その他', others)}"
        "</div></details>"
    )


def _sort_bar() -> str:
    options = [
        f'<option value="{key}" data-type="{col_type}">{_escape(label)}</option>'
        for key, label, col_type, _mode in DROP_COLUMNS
    ]
    return (
        '<div class="sort-bar">'
        "<label for='sort-key'>並び替え</label>"
        f'<select id="sort-key">{"".join(options)}</select>'
        '<button type="button" id="sort-asc">昇順</button>'
        '<button type="button" id="sort-desc">降順</button>'
        "</div>"
    )


def _row_values(
    item: PriceChange,
    context: DropContext,
) -> dict[str, tuple[str, str, str]]:
    snapshot_date = context.snapshot_date
    points = context.histories.for_listing(item.url, item.property_id)
    history_text = format_price_history(points)
    tenure = context.tenure(item)
    tsubo = tsubo_unit_price_man(item.new_price_man, item.area_sqm)
    seismic = seismic_code(item.built_year) or "-"
    age = built_age_years(item.built_year, snapshot_date)
    built_text = format_built_age(item.built_year, snapshot_date)
    ward = ward_label(item.ward_name)
    band = price_band(item.new_price_man)
    band_start = price_band_start(item.new_price_man)
    old_text = format_man(item.old_price_man)
    new_text = format_man(item.new_price_man)
    area_text = _area_text(item.area_sqm)
    rate = drop_rate_pct(item)
    rate_text = format_drop_rate(rate)
    return {
        "name": (item.name, item.name, item.name),
        "ward": (ward, ward, ward),
        "address": (item.address or "-", item.address or "-", item.address or "-"),
        "band": (band, "" if band_start is None else str(band_start), band),
        "history": (history_text, history_text, history_text),
        "old": (
            old_text,
            str(item.old_price_man or ""),
            price_band(item.old_price_man),
        ),
        "new": (
            new_text,
            str(item.new_price_man or ""),
            price_band(item.new_price_man),
        ),
        "delta": (
            format_man(item.delta_man),
            str(item.delta_man or ""),
            format_man(item.delta_man),
        ),
        "rate": (
            rate_text,
            "" if rate is None else f"{rate:.4f}",
            rate_text,
        ),
        "tenure": _tenure_values(tenure),
        "cuts": _cuts_values(tenure),
        "station": (
            item.station_name or "-",
            item.station_name or "-",
            item.station_name or "-",
        ),
        "walk": (
            _walk_text(item.walk_minutes),
            str(item.walk_minutes if item.walk_minutes is not None else ""),
            str(item.walk_minutes if item.walk_minutes is not None else ""),
        ),
        "area": (
            area_text,
            str(item.area_sqm if item.area_sqm is not None else ""),
            area_unit_band(item.area_sqm),
        ),
        "tsubo": _tsubo_values(item.new_price_man, item.area_sqm),
        "gap": _gap_values(tsubo, context.basis(item.ward_name, item.built_year)),
        "seismic": (seismic, seismic, seismic),
        "layout": (item.layout or "-", item.layout or "-", item.layout or "-"),
        "built": (built_text, str(age if age is not None else ""), built_text),
        "floor": (item.floor or "-", item.floor or "-", item.floor or "-"),
        "url": ("SUUMO", item.url, "SUUMO"),
    }


def _as_float(raw: str) -> float | None:
    try:
        return float(raw)
    except ValueError:
        return None


def _filter_options(
    drops: list[PriceChange],
    context: DropContext,
) -> dict[str, list[str]]:
    collected: dict[str, dict[str, float | None]] = {
        key: {} for key, _label, _typ, _mode in DROP_COLUMNS
    }
    for item in drops:
        values = _row_values(item, context)
        for key, (_text, sort_value, filter_value) in values.items():
            if not filter_value:
                continue
            numeric = _as_float(sort_value)
            if filter_value not in collected[key]:
                collected[key][filter_value] = numeric
                continue
            previous = collected[key][filter_value]
            if numeric is not None and (previous is None or numeric < previous):
                collected[key][filter_value] = numeric

    options: dict[str, list[str]] = {}
    type_by_key = {key: col_type for key, _label, col_type, _mode in DROP_COLUMNS}
    mode_by_key = {key: mode for key, _label, _typ, mode in DROP_COLUMNS}
    for key, pairs in collected.items():
        use_numeric = mode_by_key[key] in {"price", "area", "walk"} or type_by_key[key] == "number"

        def sort_key(
            text: str,
            current_pairs: dict[str, float | None] = pairs,
            numeric: bool = use_numeric,
        ) -> tuple:
            if numeric:
                raw = current_pairs[text]
                if raw is None:
                    return (1, 0.0, text)
                return (0, raw, text)
            return (0, 0.0, text)

        options[key] = sorted(pairs, key=sort_key)
    return options


def _filter_control(key: str, label: str, mode: str, options: list[str]) -> str:
    if mode == "text":
        return (
            f'<input type="search" data-filter="{key}" data-filter-mode="text" '
            f'placeholder="{_escape(label)}" aria-label="{_escape(label)}で検索" />'
        )
    if mode == "walk":
        choices = ['<option value="">すべて</option>']
        for token, walk_label in WALK_FILTERS:
            choices.append(f'<option value="{token}">{_escape(walk_label)}</option>')
        return (
            f'<select data-filter="{key}" data-filter-mode="walk" '
            f'aria-label="{_escape(label)}で絞り込み">{"".join(choices)}</select>'
        )
    choices = ['<option value="">すべて</option>']
    for value in options:
        choices.append(f'<option value="{_attr(value)}">{_escape(value)}</option>')
    return (
        f'<select data-filter="{key}" data-filter-mode="{mode}" '
        f'aria-label="{_escape(label)}で絞り込み">{"".join(choices)}</select>'
    )


def _filter_row(options: dict[str, list[str]]) -> str:
    cells = []
    for key, label, _col_type, mode in DROP_COLUMNS:
        cells.append(f"<th>{_filter_control(key, label, mode, options.get(key, []))}</th>")
    return '<tr class="filters">' + "".join(cells) + "</tr>"


def _name_cell(item: PriceChange, listing_id: str) -> str:
    badge = (
        '<span class="badge" title="仲介替えなどでSUUMOのURLが変わった同一物件です">掲載替え</span> '
        if item.relisted
        else ""
    )
    return (
        f"<td>{_escape(item.name)} {badge}"
        f"<button type='button' data-watch-id='{_attr(listing_id)}'>保存</button></td>"
    )


def _drop_rows(drops: list[PriceChange], context: DropContext) -> str:
    if not drops:
        return f"<tr><td colspan='{len(DROP_COLUMNS)}'>値下げはありません</td></tr>"
    rows = []
    for item in drops:
        values = _row_values(item, context)
        listing_id = context.histories.unit_id(item.url, item.property_id)
        names = set(town_names(area_code_for(item.ward_name)))
        town = town_key(item.address, names)
        town_stem_name = align_town_to_geo(town, geo_town_stems(names))
        attrs = [
            f'data-id="{_attr(listing_id)}"',
            f'data-town="{_attr(town)}"',
            f'data-town-stem="{_attr(town_stem_name)}"',
        ]
        if item.relisted:
            attrs.append('data-relisted="1"')
        built_year = parse_built_year(item.built_year)
        attrs.append(f'data-built-year="{built_year if built_year is not None else ""}"')
        cells = []
        for key, _label, _col_type, _mode in DROP_COLUMNS:
            text, sort_value, filter_value = values[key]
            attrs.append(f'data-{key}="{_attr(text)}"')
            if sort_value != text:
                attrs.append(f'data-{key}-sort="{_attr(sort_value)}"')
            if filter_value != text:
                attrs.append(f'data-{key}-filter="{_attr(filter_value)}"')
            if key == "name":
                cells.append(_name_cell(item, listing_id))
            elif key == "url":
                cells.append(
                    f"<td><a href='{_escape(item.url)}' target='_blank' rel='noopener'>"
                    f"{_escape(text)}</a></td>"
                )
            elif key == "gap":
                basis_text = describe_basis(context.basis(item.ward_name, item.built_year))
                attrs.append(f'data-gap-basis="{_attr(basis_text)}"')
                cells.append(f"<td title='{_attr(basis_text)}'>{_escape(text)}</td>")
            else:
                cells.append(f"<td>{_escape(text)}</td>")
        rows.append("<tr " + " ".join(attrs) + ">" + "".join(cells) + "</tr>")
    return "".join(rows)


def _select_options(values: tuple[int, ...], suffix: str) -> str:
    options = ['<option value="">指定なし</option>']
    for value in values:
        options.append(f'<option value="{value}">{value}{html.escape(suffix)}</option>')
    return "".join(options)


def _prefs_panel() -> str:
    ward_boxes = []
    city_boxes = []
    for name, kind in area_pref_choices():
        box = (
            f'<label class="chip"><input type="checkbox" name="pref-ward" '
            f'value="{_attr(name)}" data-area-kind="{kind}" />{_escape(name)}</label>'
        )
        if kind == "ward":
            ward_boxes.append(box)
        else:
            city_boxes.append(box)
    layout_boxes = "".join(
        f'<label class="chip"><input type="checkbox" name="pref-layout" '
        f'value="{_attr(layout)}" />{_escape(layout)}</label>'
        for layout in LAYOUT_CHOICES
    )
    return f"""
    <section class="card prefs" id="prefs">
      <div class="prefs-head">
        <div>
          <h2>希望条件</h2>
          <p class="sub">エリア・価格・築年を入れると、高額の圏外物件や築古の安値を外して注目を出せます。この端末に保存します。毎日のブログ下書きは、保存済みの希望条件のあなたの注目から選びます。</p>
        </div>
        <div class="pref-actions">
          <button type="button" data-pref-preset="family">ファミリー目安</button>
          <button type="button" data-pref-preset="compact">コンパクト</button>
          <button type="button" id="prefs-clear">条件を消す</button>
        </div>
      </div>
      <div class="pref-grid">
        <div class="pref-span">
          <div class="pref-label-row">
            <span>エリア</span>
            <span class="pref-shortcuts">
              <button type="button" data-area-preset="ward">23区</button>
              <button type="button" data-area-preset="city">市部</button>
              <button type="button" data-area-preset="none">エリア解除</button>
            </span>
          </div>
          <details class="area-picker" open>
            <summary>23区</summary>
            <div class="chip-grid">{"".join(ward_boxes)}</div>
          </details>
          <details class="area-picker">
            <summary>市部</summary>
            <div class="chip-grid">{"".join(city_boxes)}</div>
          </details>
        </div>
        <label class="pref-field">下限（万円）
          <input id="prefs-price-min" type="number" min="0" step="100" inputmode="numeric" placeholder="例 4000" />
        </label>
        <label class="pref-field">上限（万円）
          <input id="prefs-price-max" type="number" min="0" step="100" inputmode="numeric" placeholder="例 8000" />
        </label>
        <label class="pref-field">竣工年
          <select id="prefs-min-year">{_select_options(MIN_BUILT_YEAR_CHOICES, "年以降")}</select>
        </label>
        <label class="pref-field">築年
          <select id="prefs-max-age">{_select_options(BUILT_AGE_CHOICES, "年以内")}</select>
        </label>
        <label class="pref-field">面積
          <select id="prefs-min-area">{_select_options(MIN_AREA_CHOICES, "m2以上")}</select>
        </label>
        <label class="pref-field">駅徒歩
          <select id="prefs-max-walk">{_select_options(MAX_WALK_CHOICES, "分以内")}</select>
        </label>
        <div class="pref-span">
          <span class="pref-label-row"><span>間取り</span></span>
          <div class="chip-grid">{layout_boxes}</div>
        </div>
      </div>
      <p class="pref-summary" id="prefs-summary">条件なし（全市況）</p>
    </section>
    """


def _page_css() -> str:
    return """
    :root {
      --bg: #f4f1ea;
      --ink: #1c1a17;
      --muted: #6a6158;
      --card: #fffdf8;
      --line: #e4dbcf;
      --accent: #0f5c4c;
      --accent-soft: #e7f3ef;
      --rate: #b42318;
    }
    * { box-sizing: border-box; }
    html { scroll-padding-top: 6rem; }
    body {
      margin: 0;
      font-family: "Hiragino Sans", "Noto Sans JP", sans-serif;
      background:
        radial-gradient(1200px 400px at 10% -10%, #efe4d2 0%, transparent 60%),
        var(--bg);
      color: var(--ink);
      line-height: 1.55;
    }
    header {
      padding: 1.1rem 1rem 0.85rem;
      position: sticky;
      top: 0;
      backdrop-filter: blur(10px);
      background: rgba(244, 241, 234, 0.92);
      border-bottom: 1px solid var(--line);
      z-index: 10;
    }
    .header-inner { max-width: 1120px; margin: 0 auto; }
    .kicker {
      margin: 0 0 0.2rem;
      color: var(--accent);
      font-size: 0.72rem;
      letter-spacing: 0.08em;
      font-weight: 700;
    }
    h1 { margin: 0; font-size: 1.28rem; letter-spacing: -0.02em; }
    h2 { margin: 0 0 0.35rem; font-size: 1.05rem; }
    .sub { margin: 0.3rem 0 0; color: var(--muted); font-size: 0.88rem; }
    main { padding: 1rem; max-width: 1120px; margin: 0 auto; }
    .card {
      background: var(--card);
      border: 1px solid var(--line);
      border-radius: 18px;
      padding: 1rem 1.05rem 1.1rem;
      margin: 0 0 0.9rem;
      box-shadow: 0 8px 24px rgba(58, 44, 26, 0.04);
      scroll-margin-top: 6rem;
    }
    details.fold > summary {
      cursor: pointer;
      font-weight: 700;
      font-size: 1.05rem;
      list-style: none;
    }
    details.fold > summary::-webkit-details-marker { display: none; }
    details.fold > summary::after {
      content: "開く";
      float: right;
      font-weight: 500;
      font-size: 0.78rem;
      color: var(--muted);
    }
    details.fold[open] > summary::after { content: "閉じる"; }
    .area-lists {
      display: grid;
      grid-template-columns: 1fr;
      gap: 0.85rem;
      margin-top: 0.7rem;
    }
    .area-lists h3 { margin: 0 0 0.2rem; font-size: 0.95rem; }
    .area-lists ul {
      margin: 0.35rem 0 0;
      padding-left: 1.15rem;
      columns: 2;
      font-size: 0.82rem;
    }
    .metrics {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 0.5rem;
    }
    .metrics div {
      background: #f6f1e8;
      border-radius: 14px;
      padding: 0.6rem 0.7rem;
    }
    .metrics .label { display: block; color: var(--muted); font-size: 0.72rem; }
    .draft {
      white-space: pre-wrap;
      background: #1c1a17;
      color: #f6f3ee;
      border-radius: 12px;
      padding: 0.85rem;
      font-size: 0.86rem;
      margin: 0.7rem 0 0;
    }
    .prefs-head, .pref-label-row {
      display: flex;
      flex-wrap: wrap;
      gap: 0.6rem 0.8rem;
      justify-content: flex-start;
      align-items: flex-start;
    }
    .pref-actions, .pref-shortcuts { display: flex; flex-wrap: wrap; gap: 0.35rem; }
    .pref-actions { width: 100%; }
    .pref-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 0.7rem;
      margin-top: 0.85rem;
    }
    .pref-span { grid-column: 1 / -1; }
    .pref-field {
      display: flex;
      flex-direction: column;
      gap: 0.25rem;
      font-size: 0.8rem;
      color: var(--muted);
    }
    .pref-field input, .pref-field select,
    .sort-bar select, tr.filters select, tr.filters input {
      border: 1px solid var(--line);
      border-radius: 10px;
      padding: 0.4rem 0.5rem;
      font: inherit;
      color: var(--ink);
      background: #fff;
    }
    .chip-grid {
      display: flex;
      flex-wrap: wrap;
      gap: 0.3rem;
      margin-top: 0.35rem;
    }
    .chip {
      display: inline-flex;
      align-items: center;
      gap: 0.28rem;
      border: 1px solid var(--line);
      background: #fff;
      border-radius: 999px;
      padding: 0.18rem 0.55rem;
      font-size: 0.78rem;
    }
    .chip:has(input:checked) {
      border-color: var(--accent);
      background: var(--accent-soft);
    }
    .area-picker { margin-top: 0.45rem; }
    .area-picker summary { cursor: pointer; color: var(--muted); font-size: 0.82rem; }
    .pref-summary {
      margin: 0.85rem 0 0;
      font-size: 0.84rem;
      color: var(--accent);
    }
    .pref-actions button, .pref-shortcuts button, .sort-bar button, .sort-btns button {
      border: 1px solid var(--line);
      background: #fff;
      border-radius: 999px;
      padding: 0.28rem 0.7rem;
      font-size: 0.78rem;
      cursor: pointer;
      color: var(--ink);
    }
    .picks {
      display: grid;
      grid-template-columns: 1fr;
      gap: 0.7rem;
    }
    .pick, .listing-card {
      border: 1px solid var(--line);
      border-radius: 16px;
      padding: 0.8rem 0.9rem;
      background: #fff;
      text-decoration: none;
      color: inherit;
      display: block;
    }
    .pick-meta, .card-meta {
      color: var(--muted);
      font-size: 0.78rem;
      display: flex;
      flex-wrap: wrap;
      gap: 0.35rem 0.6rem;
    }
    .pick h3, .listing-card h3 {
      margin: 0.25rem 0 0.4rem;
      font-size: 1rem;
    }
    .pick-rate {
      color: var(--rate);
      font-weight: 700;
      font-size: 1.05rem;
    }
    .empty-note { color: var(--muted); margin: 0; }
    .table-wrap { overflow-x: auto; -webkit-overflow-scrolling: touch; }
    table {
      width: 100%;
      border-collapse: collapse;
      font-size: 0.8rem;
      min-width: 1280px;
    }
    th, td {
      border-bottom: 1px solid var(--line);
      text-align: left;
      padding: 0.45rem 0.35rem;
      vertical-align: top;
    }
    th[data-key] {
      color: var(--muted);
      font-weight: 600;
      white-space: nowrap;
      user-select: none;
    }
    th[data-key] .sort-label {
      display: block;
      padding: 0;
      border: 0;
      background: none;
      color: inherit;
      font: inherit;
      cursor: pointer;
      text-align: left;
    }
    th[data-key] .sort-label:hover { color: var(--accent); }
    .sort-btns { display: inline-flex; gap: 0.15rem; margin-left: 0.2rem; }
    th[aria-sort="ascending"] .sort-btns button[data-sort-dir="asc"],
    th[aria-sort="descending"] .sort-btns button[data-sort-dir="desc"] {
      color: var(--accent);
      border-color: var(--accent);
    }
    .sort-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 0.4rem;
      align-items: center;
      margin: 0.55rem 0 0.75rem;
    }
    tr.filters th { padding: 0.2rem 0.2rem 0.45rem; font-weight: 400; }
    tr.filters select, tr.filters input {
      width: 100%;
      min-width: 5.5rem;
      max-width: 11rem;
      font-size: 0.72rem;
    }
    a { color: var(--accent); }
    .insight-headline {
      font-size: 1.05rem;
      font-weight: 700;
      margin: 0.35rem 0 0.6rem;
    }
    .insight h3 { font-size: 0.92rem; margin: 1rem 0 0.4rem; }
    .insight ul { margin: 0; padding-left: 1.15rem; }
    .insight-note { color: var(--muted); font-size: 0.86rem; margin: 0.75rem 0 0; }
    .insight-bar { margin: 0.35rem 0 0.55rem; }
    .insight-bar-label {
      display: block;
      font-size: 0.78rem;
      color: var(--muted);
      margin-bottom: 0.15rem;
    }
    .insight-bar-track {
      display: block;
      height: 8px;
      background: #f3eee5;
      border-radius: 999px;
      overflow: hidden;
    }
    .insight-bar-fill { display: block; height: 100%; background: var(--accent); }
    footer {
      text-align: center;
      color: var(--muted);
      font-size: 0.8rem;
      padding: 1rem;
    }
    .drop-cards { display: grid; gap: 0.7rem; margin-bottom: 0.8rem; }
    .map-toolbar { display: flex; flex-wrap: wrap; gap: 0.35rem; margin: 0.7rem 0; }
    .map-toolbar button, .listing-card button, .pick button, #watch-list button, #drops-table button {
      border: 1px solid var(--line);
      background: #fff;
      border-radius: 999px;
      padding: 0.28rem 0.7rem;
      font-size: 0.78rem;
      cursor: pointer;
    }
    #price-map { position: relative; }
    .price-map-svg { width: 100%; height: auto; display: block; }
    .price-map-area { cursor: pointer; }
    .price-map-area:hover path,
    .price-map-area:hover circle { stroke: #1c1a17; stroke-width: 1.6; }
    .price-map-area.is-selected path,
    .price-map-area.is-selected circle { stroke: #b42318; stroke-width: 2; }
    .price-map-label { font-size: 9px; fill: #1c1a17; pointer-events: none; }
    .price-map-value { font-size: 10px; font-weight: 700; }
    .price-map-tooltip {
      position: absolute;
      z-index: 5;
      max-width: 16rem;
      pointer-events: none;
      background: #1c1a17;
      color: #fffdf8;
      border-radius: 8px;
      padding: 0.35rem 0.55rem;
      font-size: 0.82rem;
      line-height: 1.35;
      box-shadow: 0 6px 18px rgba(28, 26, 23, 0.18);
    }
    .map-toolbar button.is-active {
      border-color: var(--accent);
      background: var(--accent-soft);
      color: var(--accent);
      font-weight: 700;
    }
    .map-caption { margin: 0 0 0.35rem; font-size: 0.86rem; font-weight: 700; }
    .badge {
      display: inline-block;
      border: 1px solid #c9b48f;
      background: #f6f1e8;
      color: #6b5532;
      border-radius: 999px;
      padding: 0 0.45rem;
      font-size: 0.7rem;
      font-weight: 600;
      vertical-align: middle;
    }
    .fold-inner { margin-top: 0.7rem; }
    .fold-inner > summary { cursor: pointer; font-weight: 700; font-size: 0.92rem; }
    .area-table { min-width: 860px; }
    .area-table td small { display: block; color: var(--muted); font-size: 0.7rem; }
    .trend-window { margin-top: 0.6rem; }
    .trend-window > summary { cursor: pointer; font-weight: 700; }
    .trend-summary { margin: 0.4rem 0; font-size: 0.86rem; }
    .chart-title { margin: 0.8rem 0 0.2rem; font-size: 0.86rem; }
    .note-title { margin: 0.55rem 0 0.7rem; font-size: 1.12rem; line-height: 1.45; }
    .note-article { font-size: 0.95rem; }
    .note-article h2 { margin: 1.15rem 0 0.4rem; font-size: 1.02rem; }
    .note-article h3 { margin: 0.95rem 0 0.35rem; font-size: 0.95rem; }
    .note-article p { margin: 0.45rem 0; }
    .note-article ul, .note-article ol { margin: 0.35rem 0 0.7rem; padding-left: 1.2rem; }
    .note-article blockquote {
      margin: 0.7rem 0;
      padding: 0.55rem 0.8rem;
      border-left: 3px solid var(--accent);
      background: var(--accent-soft);
    }
    .note-article hr { border: 0; border-top: 1px solid var(--line); margin: 0.9rem 0; }
    .note-copy-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 0.45rem;
      align-items: center;
      margin: 0.85rem 0 0.35rem;
    }
    .note-copy-bar button {
      border: 1px solid var(--line);
      background: #fff;
      border-radius: 999px;
      padding: 0.35rem 0.85rem;
      font-size: 0.82rem;
      cursor: pointer;
      color: var(--ink);
    }
    .note-copy-source {
      width: 100%;
      min-height: 10rem;
      margin-top: 0.55rem;
      border: 1px solid var(--line);
      border-radius: 12px;
      padding: 0.7rem;
      font: inherit;
      font-size: 0.8rem;
      color: var(--ink);
      background: #fff;
      resize: vertical;
    }
    .visit-banner {
      background: #fff4e8;
      border: 1px solid #e4c7a4;
      border-radius: 16px;
      padding: 0.85rem 1rem;
      margin: 0 0 0.9rem;
    }
    .simple-table { min-width: 720px; }
    #watch-list { display: grid; gap: 0.7rem; }
    @media (min-width: 720px) {
      .metrics { grid-template-columns: repeat(4, minmax(0, 1fr)); }
      .area-lists { grid-template-columns: 1fr 1fr; }
      .pref-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
      .picks { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      h1 { font-size: 1.55rem; }
    }
    @media (min-width: 960px) {
      .picks { grid-template-columns: repeat(3, minmax(0, 1fr)); }
      .drop-cards { display: none; }
    }
    @media (max-width: 959px) {
      .desktop-table { display: none; }
      tr.filters { display: none; }
    }
    """


def render_html(
    current: dict,
    previous: dict | None,
    drops: list[PriceChange],
    histories: PropertyHistories,
    comparison: CitywideComparison | None = None,
    ward_prices: dict | None = None,
    trend: dict | None = None,
    comps: MarketComps | None = None,
    new_condo: dict | None = None,
    transactions: dict | None = None,
    note_draft: DashboardNoteDraft | None = None,
) -> str:
    snapshot_date = current.get("snapshot_date", "-")
    generated_at = current.get("generated_at", "-")
    listing_count = current.get("listing_count", 0)
    config_count = current.get("config_count", 0)
    day = str(snapshot_date)
    context = DropContext(histories=histories, comps=comps, snapshot_date=day)
    filter_row = _filter_row(_filter_options(drops, context))
    drop_rows = _drop_rows(drops, context)
    insight = build_daily_insight(current, previous, comparison)
    insight_html = render_insight_html(insight)
    coverage_html = _coverage_section(current)
    map_html = _map_section(ward_prices, day)
    market_html = _market_section(comps)
    compare_html = _compare_section(ward_prices, new_condo, transactions)
    trend_html = _trend_block(trend)
    note_html = render_note_draft_section_html(note_draft)
    note_copy_js = note_draft_copy_script()
    new_rows = comparison.new_listings if comparison is not None else []
    removed_rows = comparison.removed_listings if comparison is not None else []
    suspect_rows = comparison.suspect_changes if comparison is not None else []
    relisted_count = comparison.relisted_count if comparison is not None else 0
    previous_date = str((previous or {}).get("snapshot_date") or day)
    relisted_note = (
        f"仲介替えなどでURLだけ変わった同一物件（{relisted_count}件）は含めていません。"
        if relisted_count
        else ""
    )

    summary_diff = DiffResult(
        price_drops=drops,
        price_rises=list(comparison.rises) if comparison is not None else [],
        new_listings=[],
        removed_listings=[],
        unchanged_count=comparison.unchanged_count if comparison is not None else 0,
    )
    draft = build_tweet_draft(CITYWIDE_AREA_LABEL, summary_diff)
    table_js = TABLE_SCRIPT.read_text(encoding="utf-8")
    map_js = MAP_SCRIPT.read_text(encoding="utf-8")
    css = _page_css()
    prefs = _prefs_panel()

    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>SUUMO価格トラッキング</title>
  <style>
{css}
  </style>
</head>
<body>
  <header>
    <div class="header-inner">
      <p class="kicker">東京23区・市部 中古マンション</p>
      <h1>SUUMO価格トラッキング</h1>
      <p class="sub">更新 {_escape(snapshot_date)} ／ {config_count}エリア ／ {listing_count}件<br/>生成 {_escape(generated_at)}</p>
    </div>
  </header>
  <main>
    <section class="card">
      <div class="metrics">
        <div><span class="label">値下げ件数</span><strong>{len(drops)}</strong></div>
        <div><span class="label">監視エリア数</span><strong>{config_count}</strong></div>
        <div><span class="label">監視物件数</span><strong>{listing_count}</strong></div>
        <div><span class="label">更新日</span><strong>{_escape(snapshot_date)}</strong></div>
      </div>
    </section>
    <section class="visit-banner" id="visit-banner" hidden>
      <strong>新着の値下げ</strong>
      <p id="visit-banner-text"></p>
    </section>
    {map_html}
    {market_html}
    {compare_html}
    {prefs}
    <section class="card" id="my-picks">
      <h2>あなたの注目</h2>
      <p class="sub">希望条件に合う値下げを、値下げ率の大きい順に出します。条件が空なら全市況の率順です。</p>
      <div class="picks" id="my-picks-list"></div>
      <p class="empty-note" id="my-picks-empty" hidden>条件に合う値下げはありません。エリアや築年を緩めてみてください。</p>
    </section>
    {insight_html}
    {note_html}
    <section class="card" id="trend-section">
      <h2>値下げと坪単価の推移</h2>
      <p class="sub">売出価格指数は、前日と同じ物件どうしの価格変化だけをつないだ指数です。掲載の入れ替わりや監視エリアの追加では動きません。坪単価中央値は掲載中の物件全体なので、入れ替わりでも動きます。</p>
      {trend_html}
    </section>
    <section class="card" id="watch-section">
      <h2>お気に入り</h2>
      <p class="sub">値下げ一覧の「保存」で追加します。この端末に保存します。仲介替えでURLが変わっても同じ物件として追います。</p>
      <div id="watch-list"></div>
      <p class="empty-note" id="watch-empty">保存した物件はまだありません。</p>
    </section>
    {coverage_html}
    <details class="card fold">
      <summary>X投稿下書き（23区+市部まとめて）</summary>
      <pre class="draft">{_escape(draft)}</pre>
    </details>
    <section class="card" id="drops-section">
      <h2>値下げ一覧</h2>
      <p class="sub">希望条件をかけた件数: <span id="drops-visible-count">{len(drops)}</span> / {len(drops)}件。スマホはカード、広い画面は表です。掲載日数はこのツールが掲載を確認した日数で、「以上」は監視開始時点ですでに掲載されていた物件です。値下げ回数は確認できた回数です。耐震は竣工年月からの目安で、1981年5月以前の竣工は旧耐震、1981年6月〜1983年3月の竣工は建築確認日を見ないと判断できないため要確認としています。住宅ローン控除やフラット35の可否に関わるため、購入前に建築確認日を確認してください。</p>
      {_sort_bar()}
      <div class="drop-cards" id="drop-cards"></div>
      <div class="table-wrap desktop-table"><table id="drops-table">
        <thead>
          {_header_row()}
          {filter_row}
        </thead>
        <tbody>
          {drop_rows}
        </tbody>
      </table></div>
    </section>
    <details class="card fold" id="new-section">
      <summary>新規掲載（{len(new_rows)}件）</summary>
      <p class="sub">前日には無く、今日新しく出た掲載です。{_escape(relisted_note)}相場比は同じ区・築年帯の坪単価中央値との差です。</p>
      {_listing_table(new_rows, "新規掲載はありません。", _new_listing_gap(context))}
    </details>
    <details class="card fold" id="removed-section">
      <summary>掲載終了（{len(removed_rows)}件）</summary>
      <p class="sub">前日にはあり、今日は見当たらない掲載です。成約とは限りません。{_escape(relisted_note)}</p>
      {_listing_table(removed_rows, "掲載終了はありません。", _removed_listing_tenure(histories, previous_date))}
    </details>
    <details class="card fold" id="suspect-section">
      <summary>要確認の価格変動（{len(suspect_rows)}件）</summary>
      <p class="sub">1日で±{SUSPECT_CHANGE_PCT:.0f}%以上動いた価格です。桁の入力ミスなどの可能性が高いため、値下げ一覧と集計から外しています。実際の値下げかはSUUMOで確認してください。</p>
      {_suspect_table(suspect_rows)}
    </details>
  </main>
  <footer>
    データは GitHub Actions が日次更新します。<br/>
    <a href="https://github.com/jumkita/suumo-price-tracker">GitHubリポジトリ</a>
  </footer>
  <script>
{table_js}
  </script>
  <script>
{map_js}
  </script>
  <script>
{note_copy_js}
  </script>
</body>
</html>
"""


def build_site(
    publish_dir: Path = PUBLISH_DIR,
    site_dir: Path = SITE_DIR,
    *,
    enrich_floor: bool = True,
) -> Path:
    latest = load_daily_payload(publish_dir / "daily_prices.json")
    if latest is None:
        raise RuntimeError("daily_prices.json not found; export first")

    snapshot_date = latest.get("snapshot_date")
    previous = previous_payload(publish_dir, str(snapshot_date)) if snapshot_date else None

    histories = build_property_histories(publish_dir)
    comparison = compare_citywide(latest, previous)
    drops = comparison.drops if comparison is not None else []
    if enrich_floor:
        drops = enrich_floors(drops)

    write_compact_artifacts(publish_dir)
    ward_prices = _load(publish_dir / WARD_UNIT_PRICES_NAME)
    trend = _load(publish_dir / MARKET_TREND_NAME)
    listings_index = _load(publish_dir / LISTINGS_INDEX_NAME) or {}
    comps = build_market_comps(listings_from_index(listings_index), str(snapshot_date or ""))
    new_condo = _load(publish_dir / NEW_CONDO_PRICES_NAME)
    transactions = _load(publish_dir / TRANSACTION_PRICES_NAME)
    note_draft = load_dashboard_note_draft(publish_dir)

    site_dir.mkdir(parents=True, exist_ok=True)
    index = site_dir / "index.html"
    index.write_text(
        render_html(
            latest,
            previous,
            drops,
            histories,
            comparison,
            ward_prices=ward_prices,
            trend=trend,
            comps=comps,
            new_condo=new_condo,
            transactions=transactions,
            note_draft=note_draft,
        ),
        encoding="utf-8",
    )

    data_dir = site_dir / "data"
    data_dir.mkdir(exist_ok=True)
    (data_dir / "daily_prices.json").write_text(
        json.dumps(latest, ensure_ascii=False),
        encoding="utf-8",
    )
    if previous is not None:
        (data_dir / f"daily_prices_{previous['snapshot_date']}.json").write_text(
            json.dumps(previous, ensure_ascii=False),
            encoding="utf-8",
        )
    for name in (
        LISTINGS_INDEX_NAME,
        WARD_UNIT_PRICES_NAME,
        MARKET_TREND_NAME,
        "buyer_prefs.json",
        dated_index_name(str(latest.get("snapshot_date") or "")),
    ):
        source = publish_dir / name
        if source.exists():
            (data_dir / name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    for dated_index in sorted(publish_dir.glob("listings_index_????-??-??.json")):
        (data_dir / dated_index.name).write_text(
            dated_index.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    if GEOJSON_PATH.exists():
        (data_dir / "tokyo_municipalities.geojson").write_text(
            GEOJSON_PATH.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    town_dir = data_dir / "towns"
    town_dir.mkdir(exist_ok=True)
    if TOWN_GEO_DIR.exists():
        for source in sorted(TOWN_GEO_DIR.glob("?????.json")):
            (town_dir / source.name).write_text(
                source.read_text(encoding="utf-8"),
                encoding="utf-8",
            )
    if TOWN_LABEL_POINTS_PATH.exists():
        (data_dir / "town_label_points.json").write_text(
            TOWN_LABEL_POINTS_PATH.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    return index


def main() -> int:
    parser = argparse.ArgumentParser(description="Build GitHub Pages site")
    parser.add_argument("--publish-dir", type=Path, default=PUBLISH_DIR)
    parser.add_argument("--site-dir", type=Path, default=SITE_DIR)
    parser.add_argument("--no-enrich-floor", action="store_true")
    args = parser.parse_args()
    path = build_site(
        args.publish_dir,
        args.site_dir,
        enrich_floor=not args.no_enrich_floor,
    )
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
