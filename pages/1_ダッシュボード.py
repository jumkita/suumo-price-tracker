from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.buyer_prefs import (
    BUILT_AGE_CHOICES,
    BUYER_PREFS_NAME,
    LAYOUT_CHOICES,
    MAX_WALK_CHOICES,
    MIN_AREA_CHOICES,
    MIN_BUILT_YEAR_CHOICES,
    BuyerPrefs,
    area_pref_choices,
    filter_drops_by_prefs,
    format_buyer_prefs,
    load_buyer_prefs,
    save_buyer_prefs,
    select_pref_highlights,
)
from src.citywide import CitywideComparison, WardListing, compare_citywide
from src.compact_publish import dated_index_name, write_compact_artifacts
from src.daily_insight import (
    build_daily_insight,
    insight_to_dict,
    previous_payload,
)
from src.db import (
    get_latest_two_snapshots,
    get_listings_for_snapshot,
    init_db,
    listing_price_histories,
    list_snapshots,
    list_watch_configs,
)
from src.dedupe import collapse_to_cheapest
from src.diff import (
    SUSPECT_CHANGE_PCT,
    PriceChange,
    compare_listings,
    drop_rate_pct,
    format_highlight_change,
    price_change_pct,
)
from src.drop_context import DropContext, cut_band_label, tenure_band_label
from src.history import dated_payload_signature, load_daily_payload
from src.listing_display import (
    WALK_FILTERS,
    area_unit_band,
    format_built_age,
    price_band,
    seismic_code,
    walk_matches,
    ward_label,
)
from src.listing_fields import parse_station_name, parse_walk_minutes
from src.local_watch import (
    load_local_watch,
    relink_watch_items,
    save_local_watch,
    toggle_watch_item,
    update_watch_trails,
)
from src.market_comps import (
    COMPARABLE_BANDS,
    MIN_COMPARABLE_COUNT,
    OLD_SEISMIC_BAND,
    AreaMarketRow,
    MarketComps,
    build_market_comps,
    format_band_stat,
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
from src.note_dashboard import (
    EMPTY_NOTE_DRAFT_MESSAGE,
    NOTE_COPY_FALLBACK_SUMMARY,
    NOTE_DRAFT_SECTION_TITLE,
    load_dashboard_note_draft,
)
from src.new_condo import NEW_CONDO_PRICES_NAME, new_condo_ward_map
from src.property_history import (
    PricePoint,
    PropertyHistories,
    build_property_histories,
    format_cut_summary,
    format_first_seen,
    format_price_history,
    format_tenure,
)
from src.remote_sync import resolve_remote_json_url, sync_from_remote
from src.transaction_prices import (
    TRANSACTION_PRICES_NAME,
    TRANSACTION_SOURCE_NOTE,
    transaction_ward_map,
)
from src.tokyo_map import (
    MAP_BASIS_NOTE,
    MAP_SOURCE_NOTE,
    TOWN_MAP_SOURCE_NOTE,
    render_tokyo_map_svg,
    render_town_map_svg,
)
from src.town_address import (
    align_town_to_geo,
    geo_town_stems,
    load_town_geojson,
    load_town_label_points,
    town_key,
    town_names,
    unmapped_town_rows,
)
from src.unit_price import format_unit_price, tsubo_unit_price_man
from src.ward_stats import (
    LISTINGS_INDEX_NAME,
    IndexListing,
    aggregate_town_unit_prices,
    aggregate_ward_unit_prices,
    build_listings_index,
    build_ward_unit_prices,
    citywide_unit_price_summary,
    filter_listings_by_prefs,
    listings_from_index,
    resolve_town_display_stats,
    ward_stats_map,
)
from src.wards import area_code_for, classify_tokyo_area
from src.watch_events import drops_since_last_visit

PUBLISH_DIR = ROOT / "data" / "published"
ALL_LABEL = "（すべて）"
NONE_LABEL = "指定なし"
HIGHLIGHT_LIMIT = 7
HIGHLIGHT_COLUMNS = 3
TREND_CHART_COLUMNS = 2
WATCH_BUTTON_LIMIT = 9
FILTER_COLUMNS = 4
# Links come from scraped data and the local watch file, so only SUUMO pages are linked.
SUUMO_URL_PREFIX = "https://suumo.jp/"
SEISMIC_FLAGS = ("旧耐震", "要確認")
DROP_TEXT_COLUMNS = ("物件名", "住所", "価格履歴", "最寄り駅")
DROP_UNFILTERED_COLUMNS = ("URL", "初回確認", "初回比", "比較対象")

st.set_page_config(page_title="ダッシュボード", page_icon="📊", layout="wide")
init_db()

st.title("ダッシュボード")
st.caption(
    "データは GitHub Actions が日次更新します。"
    "監視は東京23区と市部です。値下げは前日比がある物件のみで、"
    "新規エリアの値下げ行は翌日以降になります。"
    "価格はすべてSUUMOの売出価格で、成約価格ではありません。"
)


def _secret_url() -> str:
    try:
        return str(st.secrets.get("DAILY_PRICES_JSON_URL", "") or "").strip()
    except Exception:
        return ""


remote_url = resolve_remote_json_url(_secret_url() or None)

sync_cols = st.columns([2, 1])
sync_cols[0].caption(f"JSON: `{remote_url}`")
if sync_cols[1].button("最新データを読み込み", type="primary"):
    with st.spinner("GitHub raw JSON を取得中..."):
        try:
            result = sync_from_remote(remote_url)
            st.success(
                f"取込完了: {result.snapshot_date} / "
                f"{result.config_count}エリア / {result.listing_count}件"
            )
            st.rerun()
        except Exception as exc:  # noqa: BLE001
            st.error(f"取込失敗: {exc}")


def _published_pref_top_id(prefs: BuyerPrefs | None) -> str:
    payload = load_published_payload()
    if payload is None:
        return ""
    snapshot_date = str(payload.get("snapshot_date") or "")
    previous = previous_payload(PUBLISH_DIR, snapshot_date)
    comparison = compare_citywide(payload, previous)
    if comparison is None:
        return ""
    resolved = prefs.normalized() if prefs is not None else load_buyer_prefs(
        PUBLISH_DIR / BUYER_PREFS_NAME
    )
    highlights = select_pref_highlights(
        comparison.drops,
        HIGHLIGHT_LIMIT,
        resolved,
        snapshot_date,
    )
    return highlights[0].property_id if highlights else ""


def render_note_draft(prefs: BuyerPrefs | None = None) -> None:
    st.subheader(NOTE_DRAFT_SECTION_TITLE)
    draft = load_dashboard_note_draft(PUBLISH_DIR)
    if draft is None:
        st.info(EMPTY_NOTE_DRAFT_MESSAGE)
        return
    date_label = f"対象日 {draft.snapshot_date}。" if draft.snapshot_date else ""
    prefs_label = draft.prefs_summary or (
        format_buyer_prefs(prefs) if prefs is not None else ""
    )
    source_label = (
        f"あなたの注目（{prefs_label}）の値下げ率1位です。"
        if prefs_label
        else "あなたの注目の値下げ率1位です。"
    )
    st.caption(
        f"{date_label}{source_label}毎日の更新後に、この欄の記事が入れ替わります。"
        "Note への自動保存は任意です。ここからコピーして貼り付けできます。"
        "著者コメント枠は公開前に手で追記します。"
    )
    published_top_id = _published_pref_top_id(prefs)
    if (
        published_top_id
        and draft.selected_property_id
        and published_top_id != draft.selected_property_id
    ):
        st.caption(
            "いまの希望条件でのあなたの注目1位と、表示中の記事の物件が違います。"
            "記事は次の日次更新で切り替わります。"
        )
    st.markdown(f"**{draft.title}**")
    st.markdown(draft.body_markdown)
    with st.expander(NOTE_COPY_FALLBACK_SUMMARY):
        st.code(draft.copy_text, language="markdown")


configs = list_watch_configs()
if not configs:
    st.info("データがありません。「最新データを読み込み」を押してください。")
    render_note_draft()
    st.stop()


@dataclass(frozen=True)
class CitywideDiff:
    drops: list[PriceChange]
    suspects: list[PriceChange]
    unit_counts: dict[str, int]


def load_citywide_diff() -> CitywideDiff:
    drops: list[PriceChange] = []
    suspects: list[PriceChange] = []
    unit_counts: dict[str, int] = {}
    for config in configs:
        current_meta, previous_meta = get_latest_two_snapshots(config.id)
        if current_meta is None:
            continue
        # Snapshots in the local DB may predate the current dedupe rule, so stored
        # listing counts are not reused.
        current = collapse_to_cheapest(get_listings_for_snapshot(current_meta.id))
        unit_counts[config.name] = len(current)
        if previous_meta is None:
            continue
        diff = compare_listings(
            collapse_to_cheapest(get_listings_for_snapshot(previous_meta.id)),
            current,
            ward_name=config.name,
        )
        drops.extend(diff.price_drops)
        suspects.extend(diff.suspect_changes)
    drops.sort(
        key=lambda item: (
            item.delta_man if item.delta_man is not None else 0,
            item.name,
        )
    )
    return CitywideDiff(drops=drops, suspects=suspects, unit_counts=unit_counts)


def load_daily_insight() -> dict | None:
    stored = PUBLISH_DIR / "daily_insight.json"
    if stored.exists():
        return json.loads(stored.read_text(encoding="utf-8"))
    current = load_published_payload()
    if current is None:
        return None
    previous = previous_payload(PUBLISH_DIR, str(current.get("snapshot_date") or ""))
    return insight_to_dict(build_daily_insight(current, previous))


def load_published_payload() -> dict | None:
    return load_daily_payload(PUBLISH_DIR / "daily_prices.json")


def ensure_compact_files() -> Path:
    latest = PUBLISH_DIR / "daily_prices.json"
    if latest.exists() and not (PUBLISH_DIR / LISTINGS_INDEX_NAME).exists():
        write_compact_artifacts(PUBLISH_DIR)
    return PUBLISH_DIR


def load_citywide_changes() -> tuple[CitywideComparison | None, str]:
    payload = load_published_payload()
    if payload is None:
        return None, ""
    snapshot_date = str(payload.get("snapshot_date") or "")
    previous = previous_payload(PUBLISH_DIR, snapshot_date)
    previous_date = str((previous or {}).get("snapshot_date") or snapshot_date)
    return compare_citywide(payload, previous), previous_date


@st.cache_resource(max_entries=1, show_spinner="過去の価格履歴を読み込み中です（初回のみ時間がかかります）")
def load_dated_histories(
    publish_dir: Path, signature: tuple[tuple[str, int, int], ...]
) -> PropertyHistories:
    """`signature` is only the cache key: reading every dated snapshot takes over a minute,
    so the result is reused until a day is added or rewritten."""
    return build_property_histories(publish_dir)


def load_histories() -> PropertyHistories:
    signature = dated_payload_signature(PUBLISH_DIR)
    if signature:
        return load_dated_histories(PUBLISH_DIR, signature)
    converted = {
        key: [PricePoint(day, price, name, url, "") for day, price, name, url in points]
        for key, points in listing_price_histories().items()
    }
    return PropertyHistories.from_listing_keys(converted)


def load_published_json(name: str) -> dict | None:
    path = PUBLISH_DIR / name
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def load_listings_index(payload: dict | None) -> dict | None:
    index_path = ensure_compact_files() / LISTINGS_INDEX_NAME
    if index_path.exists():
        return json.loads(index_path.read_text(encoding="utf-8"))
    if payload is not None:
        return build_listings_index(payload)
    return None


def latest_snapshot_date() -> str:
    for config in configs:
        snaps = list_snapshots(config.id)
        if snaps:
            return snaps[0].snapshot_date
    return ""


def suumo_link(url: str, label: str = "SUUMOで見る") -> None:
    if url.startswith(SUUMO_URL_PREFIX):
        st.markdown(f"[{label}]({url})")


def _hydrate_pref_widgets() -> None:
    prefs = load_buyer_prefs(PUBLISH_DIR / BUYER_PREFS_NAME)
    needs_hydrate = (not st.session_state.get("prefs_hydrated")) or (
        "pref_min_built_year" not in st.session_state
    )
    if not needs_hydrate:
        return
    st.session_state["prefs_hydrated"] = True
    st.session_state["pref_wards"] = list(prefs.wards)
    st.session_state["pref_price_min"] = prefs.price_min_man or 0
    st.session_state["pref_price_max"] = prefs.price_max_man or 0
    st.session_state["pref_min_built_year"] = (
        f"{prefs.min_built_year}年以降" if prefs.min_built_year is not None else NONE_LABEL
    )
    st.session_state["pref_max_age"] = (
        f"{prefs.max_built_age}年以内" if prefs.max_built_age is not None else NONE_LABEL
    )
    area_label = NONE_LABEL
    if prefs.min_area_sqm is not None:
        area_value = (
            int(prefs.min_area_sqm)
            if float(prefs.min_area_sqm).is_integer()
            else prefs.min_area_sqm
        )
        area_label = f"{area_value}m2以上"
    st.session_state["pref_min_area"] = area_label
    st.session_state["pref_max_walk"] = (
        f"{prefs.max_walk_minutes}分以内"
        if prefs.max_walk_minutes is not None
        else NONE_LABEL
    )
    st.session_state["pref_layouts"] = list(prefs.layouts)


def read_buyer_prefs() -> BuyerPrefs:
    _hydrate_pref_widgets()
    st.subheader("希望条件")
    st.caption(
        "エリア・価格・築年を入れると、高額の圏外物件や築古の安値を外して注目を出せます。"
        "ここで入れた条件は毎日のブログ下書きにも使います。"
    )
    area_labels = [name for name, _kind in area_pref_choices()]
    preset_cols = st.columns(3)
    if preset_cols[0].button("ファミリー目安"):
        st.session_state["pref_price_min"] = 4000
        st.session_state["pref_price_max"] = 9000
        st.session_state["pref_min_built_year"] = NONE_LABEL
        st.session_state["pref_max_age"] = "25年以内"
        st.session_state["pref_min_area"] = "55m2以上"
        st.session_state["pref_max_walk"] = "15分以内"
        st.session_state["pref_layouts"] = ["2LDK", "3LDK", "4LDK+"]
        st.rerun()
    if preset_cols[1].button("コンパクト"):
        st.session_state["pref_price_min"] = 2500
        st.session_state["pref_price_max"] = 6000
        st.session_state["pref_min_built_year"] = NONE_LABEL
        st.session_state["pref_max_age"] = "20年以内"
        st.session_state["pref_min_area"] = "40m2以上"
        st.session_state["pref_max_walk"] = "10分以内"
        st.session_state["pref_layouts"] = ["1LDK", "2LDK"]
        st.rerun()
    if preset_cols[2].button("条件を消す"):
        for key in (
            "pref_wards",
            "pref_price_min",
            "pref_price_max",
            "pref_min_built_year",
            "pref_max_age",
            "pref_min_area",
            "pref_max_walk",
            "pref_layouts",
        ):
            st.session_state.pop(key, None)
        st.rerun()

    selected_wards = st.multiselect("エリア", area_labels, key="pref_wards")
    price_cols = st.columns(2)
    st.session_state.setdefault("pref_price_min", 0)
    st.session_state.setdefault("pref_price_max", 0)
    price_min = price_cols[0].number_input(
        "下限（万円）", min_value=0, step=100, key="pref_price_min"
    )
    price_max = price_cols[1].number_input(
        "上限（万円）", min_value=0, step=100, key="pref_price_max"
    )
    age_cols = st.columns(4)
    year_choice = age_cols[0].selectbox(
        "竣工年",
        [NONE_LABEL] + [f"{value}年以降" for value in MIN_BUILT_YEAR_CHOICES],
        key="pref_min_built_year",
    )
    age_choice = age_cols[1].selectbox(
        "築年",
        [NONE_LABEL] + [f"{value}年以内" for value in BUILT_AGE_CHOICES],
        key="pref_max_age",
    )
    area_choice = age_cols[2].selectbox(
        "面積",
        [NONE_LABEL] + [f"{value}m2以上" for value in MIN_AREA_CHOICES],
        key="pref_min_area",
    )
    walk_choice = age_cols[3].selectbox(
        "駅徒歩",
        [NONE_LABEL] + [f"{value}分以内" for value in MAX_WALK_CHOICES],
        key="pref_max_walk",
    )
    selected_layouts = st.multiselect("間取り", list(LAYOUT_CHOICES), key="pref_layouts")
    prefs = BuyerPrefs(
        wards=tuple(selected_wards),
        price_min_man=int(price_min) or None,
        price_max_man=int(price_max) or None,
        min_built_year=None
        if year_choice == NONE_LABEL
        else int(year_choice.replace("年以降", "")),
        max_built_age=None if age_choice == NONE_LABEL else int(age_choice.replace("年以内", "")),
        min_area_sqm=None
        if area_choice == NONE_LABEL
        else float(area_choice.replace("m2以上", "")),
        max_walk_minutes=None
        if walk_choice == NONE_LABEL
        else int(walk_choice.replace("分以内", "")),
        layouts=tuple(selected_layouts),
    ).normalized()
    save_buyer_prefs(PUBLISH_DIR / BUYER_PREFS_NAME, prefs)
    return prefs


def render_visit_banner(
    listings_index: dict | None,
    watch_state: dict[str, Any],
    snapshot_date: str,
    prefs: BuyerPrefs,
) -> None:
    last_seen = str(watch_state.get("last_seen_date") or "")
    if listings_index and last_seen and snapshot_date and last_seen < snapshot_date:
        previous_index_path = PUBLISH_DIR / dated_index_name(last_seen)
        previous_index = (
            json.loads(previous_index_path.read_text(encoding="utf-8"))
            if previous_index_path.exists()
            else None
        )
        visit_drops = drops_since_last_visit(
            listings_index,
            previous_index,
            last_seen_date=last_seen,
            prefs=prefs,
        )
        if visit_drops:
            st.warning(
                f"前回見た {last_seen} 以降、希望条件に合う値下げが {len(visit_drops)}件あります。"
            )
    if snapshot_date and watch_state.get("last_seen_date") != snapshot_date:
        watch_state["last_seen_date"] = snapshot_date
        save_local_watch(watch_state)


def drop_matches_map_town(item: PriceChange, map_town: str) -> bool:
    names = set(town_names(area_code_for(item.ward_name)))
    stems = geo_town_stems(names)
    listing_town = town_key(item.address, names)
    return align_town_to_geo(listing_town, stems) == align_town_to_geo(map_town, stems)


def render_price_map(
    payload: dict | None,
    index_listings: list[IndexListing],
    prefs: BuyerPrefs,
    snapshot_date: str,
) -> str:
    """Draw the map and return the area chosen for narrowing the drop list."""
    st.subheader("坪単価マップ")
    st.caption(
        "掲載中の中古マンションの坪単価です。希望条件を入れると、条件に合う物件だけで再計算します。"
    )
    map_cols = st.columns(3)
    map_kind = map_cols[0].radio(
        "地図の範囲", ("23区", "市部"), horizontal=True, key="map_kind"
    )
    map_metric = map_cols[1].radio(
        "塗り分け", ("平均", "中央値"), horizontal=True, key="map_metric"
    )
    ward_options = [ALL_LABEL] + sorted({item.ward for item in index_listings if item.ward})
    map_ward = map_cols[2].selectbox("値下げ一覧のエリア", ward_options, key="map_ward")
    if payload is not None:
        ward_summary = build_ward_unit_prices(payload, prefs)
    else:
        filtered_listings = filter_listings_by_prefs(index_listings, prefs, snapshot_date)
        ward_summary = {
            **citywide_unit_price_summary(filtered_listings),
            "wards": [row.to_dict() for row in aggregate_ward_unit_prices(filtered_listings)],
        }
    st.markdown(
        f"**{map_kind}・{map_metric}坪単価（万円/坪）／ "
        f"{'希望条件なし' if prefs.normalized().is_empty() else '希望条件に合う物件だけで計算'}**"
    )
    svg = render_tokyo_map_svg(
        ward_stats_map(ward_summary),
        kind="ward" if map_kind == "23区" else "city",
        metric="median" if map_metric == "中央値" else "mean",
    )
    st.markdown(svg, unsafe_allow_html=True)
    st.caption(MAP_BASIS_NOTE)
    st.caption(MAP_SOURCE_NOTE)
    if map_ward == ALL_LABEL:
        return ""
    selected = next(
        (row for row in ward_summary.get("wards") or [] if row.get("ward") == map_ward),
        None,
    )
    if selected:
        st.info(
            f"{map_ward} 平均 {format_unit_price(selected.get('mean_man'))} ／ "
            f"中央値 {format_unit_price(selected.get('median_man'))} ／ "
            f"{selected.get('priced_count') or 0}件"
        )
    filtered_listings = filter_listings_by_prefs(index_listings, prefs, snapshot_date)
    town_rows = aggregate_town_unit_prices(filtered_listings, map_ward)
    code = area_code_for(map_ward)
    geo_names: list[str] = []
    town_geo = None
    if code:
        try:
            town_geo = load_town_geojson(code)
            geo_names = [
                str((feature.get("properties") or {}).get("name") or "")
                for feature in town_geo.get("features") or []
            ]
        except (OSError, RuntimeError, json.JSONDecodeError):
            st.caption("町の境界を読み込めませんでした。")
    display_stats = resolve_town_display_stats(town_rows, geo_names)
    if town_geo is not None:
        try:
            stored_town = st.session_state.get(f"map_town_{map_ward}", ALL_LABEL)
            selected_town = "" if stored_town == ALL_LABEL else str(stored_town)
            town_svg = render_town_map_svg(
                display_stats,
                town_geo,
                metric="median" if map_metric == "中央値" else "mean",
                extra_towns=unmapped_town_rows(town_rows, geo_names),
                label_points=load_town_label_points(code),
                selected_town=selected_town,
            )
            st.markdown(town_svg, unsafe_allow_html=True)
            st.caption(TOWN_MAP_SOURCE_NOTE)
            st.caption(
                "地図の数字は町ごとの万円/坪です。同じ町の丁目はまとめています。"
                "2020年境界にない町は代表点に数字を出します。"
                "町にカーソルを合わせると町名が出ます。"
                "値下げ一覧の町を選ぶと、その町名を地図に出します。"
            )
        except (OSError, RuntimeError, json.JSONDecodeError):
            st.caption("町の境界を読み込めませんでした。")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "町": row["town"],
                        "中央値": row["median_man"],
                        "平均": row["mean_man"],
                        "件数": row["priced_count"],
                    }
                    for row in town_rows
                ]
            ),
            hide_index=True,
        )
        transactions = load_published_json(TRANSACTION_PRICES_NAME)
        district_rows = [
            row
            for row in (transactions or {}).get("districts") or []
            if row.get("ward") == map_ward
        ]
        if district_rows:
            st.caption(
                f"{TRANSACTION_SOURCE_NOTE}。{map_ward}の地区別取引価格です。"
                "地区名は町単位です。"
            )
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "地区": row.get("district"),
                            "取引中央値": row.get("median_man"),
                            "件数": row.get("count"),
                        }
                        for row in district_rows
                    ]
                ),
                hide_index=True,
            )
    town_options = [ALL_LABEL] + [str(row["town"]) for row in town_rows]
    map_town = st.selectbox("値下げ一覧の町", town_options, key=f"map_town_{map_ward}")
    if map_town == ALL_LABEL:
        return map_ward
    return f"{map_ward}\t{map_town}"


def area_market_frame(rows: list[AreaMarketRow]) -> pd.DataFrame:
    records = []
    for row in rows:
        record: dict[str, Any] = {
            "エリア": f"{row.ward}（参考値）" if row.low_sample else row.ward,
            "件数": row.count,
            "坪単価 中央値": row.median_man,
            "中央50%（万円/坪）": "-"
            if row.p25_man is None or row.p75_man is None
            else f"{row.p25_man:.0f}〜{row.p75_man:.0f}",
            "70m2換算": row.standard_unit_man,
        }
        for label in COMPARABLE_BANDS:
            record[label] = format_band_stat(row.band(label))
        records.append(record)
    return pd.DataFrame(records)


def render_price_compare(ward_summary: dict | None) -> None:
    st.subheader("売出と取引の坪単価")
    st.caption(
        "中古と新築の売出中央値、国交省の取引価格中央値です。単位は万円/坪です。"
        "新築と中古は混ぜていません。取引価格はアンケートに基づく成約に近い数字です。"
    )
    new_condo = load_published_json(NEW_CONDO_PRICES_NAME)
    transactions = load_published_json(TRANSACTION_PRICES_NAME)
    if new_condo:
        st.caption(
            f"新築は価格が1つに決まる住戸・タイプだけです。取得日 {new_condo.get('snapshot_date') or '-'}、"
            f"{new_condo.get('priced_count') or 0}件。価格未定と価格帯は除いています。"
        )
    else:
        st.caption("新築マンションの売出はまだ取得していません。")
    if transactions:
        st.caption(
            f"{TRANSACTION_SOURCE_NOTE}。"
            f"{transactions.get('period_from') or ''}〜{transactions.get('period_to') or ''}の"
            "中古マンション等・不動産取引価格情報です。"
            "成約価格情報とは重複しうるため、取引価格情報だけを使っています。公表価格は有効数字2桁です。"
        )
    else:
        st.caption("取引価格データはまだありません。")
    used = ward_stats_map(ward_summary or {})
    new_wards = new_condo_ward_map(new_condo)
    trade = transaction_ward_map(transactions)
    rows = []
    for ward in sorted(set(used) | set(new_wards) | set(trade)):
        if not ward:
            continue
        rows.append(
            {
                "エリア": ward,
                "中古売出": (used.get(ward) or {}).get("median_man"),
                "新築売出": (new_wards.get(ward) or {}).get("median_man"),
                "取引価格": (trade.get(ward) or {}).get("median_man"),
                "取引件数": (trade.get(ward) or {}).get("count") or 0,
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True)


def render_market_table(comps: MarketComps) -> None:
    st.subheader("エリア別の相場表")
    st.caption(
        "掲載中の売出価格から出した坪単価の中央値です（成約価格ではありません）。"
        "中央50%は安い方から25%〜75%の幅、70m2換算は中央値×70m2です。"
        f"築年帯の＊は掲載が少ない参考値です。{OLD_SEISMIC_BAND}（1981年5月以前の竣工）は別枠で、"
        "築31年以上には含めていません。値下げ一覧の「相場比」は、同じ区・同じ築年帯の中央値"
        f"（{MIN_COMPARABLE_COUNT}件未満なら区全体）との差です。駅距離・階数・向きは考慮していません。"
    )
    rows = list(comps.rows.values())
    column_config = {
        "坪単価 中央値": st.column_config.NumberColumn(format="%.0f万円/坪"),
        "70m2換算": st.column_config.NumberColumn(format="%d万円"),
    }
    for label, kind, expanded in (("23区", "ward", True), ("市部", "city", False)):
        group = [row for row in rows if (row.kind == "ward") == (kind == "ward")]
        with st.expander(f"{label}（{len(group)}エリア）", expanded=expanded):
            if group:
                st.dataframe(area_market_frame(group), hide_index=True, column_config=column_config)
            else:
                st.write("集計できる掲載がありません。")


def highlight_facts(item: PriceChange, context: DropContext) -> str:
    tenure = context.tenure(item)
    gap = context.gap_pct(item.ward_name, item.built_year, item.new_price_man, item.area_sqm)
    seismic = seismic_code(item.built_year)
    parts = (
        f"掲載 {format_tenure(tenure)}" if tenure else "",
        f"値下げ {format_cut_summary(tenure)}" if tenure else "",
        f"相場比 {format_gap_pct(gap)}" if gap is not None else "",
        seismic if seismic in SEISMIC_FLAGS else "",
        "掲載替え" if item.relisted else "",
    )
    return " · ".join(part for part in parts if part)


def render_highlights(
    highlights: list[PriceChange],
    has_drops: bool,
    context: DropContext,
) -> None:
    st.subheader("あなたの注目")
    st.caption("希望条件に合う値下げを、値下げ率の大きい順に出します。")
    if not highlights:
        if has_drops:
            st.info("条件に合う値下げはありません。エリアや築年を緩めてみてください。")
        else:
            st.write("値下げはありません。")
        return
    for row_start in range(0, len(highlights), HIGHLIGHT_COLUMNS):
        cols = st.columns(HIGHLIGHT_COLUMNS)
        for offset, item in enumerate(highlights[row_start : row_start + HIGHLIGHT_COLUMNS]):
            with cols[offset]:
                st.markdown(f"**{ward_label(item.ward_name)}　{item.name}**")
                st.write(format_highlight_change(item))
                st.caption(
                    " · ".join(
                        part
                        for part in (
                            item.layout or "",
                            format_built_age(item.built_year, context.snapshot_date),
                            f"{item.area_sqm:.0f}m2" if item.area_sqm is not None else "",
                            f"徒歩{item.walk_minutes}分"
                            if item.walk_minutes is not None
                            else "",
                        )
                        if part
                    )
                )
                facts = highlight_facts(item, context)
                if facts:
                    st.caption(facts)
                suumo_link(item.url)


def render_coverage(unit_counts: dict[str, int]) -> None:
    kind_label = {"ward": "23区", "city": "市部", "other": "その他"}
    coverage_rows = [
        {
            "行政区": ward_label(config.name),
            "区分": kind_label[classify_tokyo_area(config.name)],
            "件数": unit_counts.get(config.name, 0),
        }
        for config in configs
    ]
    city_count = sum(1 for row in coverage_rows if row["区分"] == "市部")
    city_listings = sum(row["件数"] for row in coverage_rows if row["区分"] == "市部")
    st.subheader("監視エリア")
    st.caption(
        f"市部 {city_count}市 / {city_listings}件を含みます。"
        "件数が出ない場合は「最新データを読み込み」を押してください。"
        "値下げ表は前日比がある物件のみです。"
    )
    st.dataframe(pd.DataFrame(coverage_rows), hide_index=True)


def render_insight() -> None:
    insight = load_daily_insight()
    if not insight:
        return
    st.subheader("今日の読み取り")
    st.caption(f"{insight.get('previous_date') or '-'} → {insight.get('snapshot_date') or '-'}")
    st.markdown(insight.get("markdown") or "")


def render_trends() -> None:
    st.subheader("値下げと坪単価の推移")
    trend_path = PUBLISH_DIR / MARKET_TREND_NAME
    trend = json.loads(trend_path.read_text(encoding="utf-8")) if trend_path.exists() else {}
    points = list(trend.get("points") or [])
    if not points:
        st.caption("推移を出せる日次データがまだありません。")
        return
    st.caption(
        "売出価格指数は、前日と同じ物件どうしの価格変化だけをつないだ指数です。"
        "掲載の入れ替わりや監視エリアの追加では動きません。"
        "坪単価中央値は掲載中の物件全体なので、入れ替わりでも動きます。"
    )
    for index, days in enumerate(TREND_WINDOWS):
        sliced = slice_trend_points(points, days)
        with st.expander(f"直近{days}日", expanded=index == 0):
            st.write(trend_window_summary(sliced))
            charts = trend_window_charts(sliced)
            for row_start in range(0, len(charts), TREND_CHART_COLUMNS):
                row = charts[row_start : row_start + TREND_CHART_COLUMNS]
                for column, (spec, svg) in zip(st.columns(TREND_CHART_COLUMNS), row):
                    with column:
                        st.markdown(f"**{spec.title}**")
                        st.markdown(svg, unsafe_allow_html=True)


def render_watchlist(
    watch_state: dict[str, Any],
    matched_drops: list[PriceChange],
    context: DropContext,
    price_by_id: dict[str, int],
) -> None:
    st.subheader("お気に入り")
    st.caption("仲介替えでURLが変わっても同じ物件として追います。")
    watched_ids = {str(item.get("id") or "") for item in watch_state.get("items") or []}
    if matched_drops:
        watch_cols = st.columns(3)
        for index, item in enumerate(matched_drops[:WATCH_BUTTON_LIMIT]):
            listing_id = context.histories.unit_id(item.url, item.property_id)
            label = "保存済" if listing_id in watched_ids else "保存"
            if watch_cols[index % 3].button(f"{label}: {item.name}", key=f"watch_{listing_id}"):
                watch_state = toggle_watch_item(
                    watch_state,
                    listing_id=listing_id,
                    name=item.name,
                    ward=ward_label(item.ward_name),
                    url=item.url,
                    snapshot_date=context.snapshot_date,
                    price_man=item.new_price_man,
                )
                save_local_watch(watch_state)
                st.rerun()
    if not watch_state.get("items"):
        st.caption("保存した物件はまだありません。")
        return
    for item in watch_state["items"]:
        trail = " → ".join(
            f"{point.get('day')} {point.get('price')}万円" for point in item.get("trail") or []
        )
        current_price = price_by_id.get(str(item.get("id") or ""))
        price_text = f"{current_price}万円" if current_price is not None else "掲載なし"
        st.write(
            f"**{item.get('ward') or ''} {item.get('name') or item.get('id')}** ／ "
            f"最新 {price_text}"
        )
        st.caption(trail or "価格推移は保存後の閲覧から記録します")
        suumo_link(str(item.get("url") or ""))


def drop_record(item: PriceChange, context: DropContext) -> dict[str, Any]:
    tenure = context.tenure(item)
    basis = context.basis(item.ward_name, item.built_year)
    return {
        "物件名": item.name,
        "掲載替え": "あり" if item.relisted else "-",
        "行政区": ward_label(item.ward_name),
        "住所": item.address or "-",
        "価格帯": price_band(item.new_price_man),
        "価格履歴": format_price_history(context.histories.for_listing(item.url, item.property_id)),
        "旧価格": item.old_price_man,
        "新価格": item.new_price_man,
        "差額": item.delta_man,
        "値下げ率": drop_rate_pct(item),
        "掲載日数": tenure.observed_days if tenure else None,
        "初回確認": format_first_seen(tenure),
        "値下げ回数": tenure.cut_count if tenure else None,
        "初回比": tenure.total_change_pct if tenure else None,
        "最寄り駅": item.station_name or parse_station_name(item.station) or "-",
        "駅徒歩": item.walk_minutes
        if item.walk_minutes is not None
        else parse_walk_minutes(item.station),
        "面積": item.area_sqm,
        "坪単価": tsubo_unit_price_man(item.new_price_man, item.area_sqm),
        "相場比": context.gap_pct(
            item.ward_name, item.built_year, item.new_price_man, item.area_sqm
        ),
        "比較対象": basis.label if basis else "-",
        "間取り": item.layout or "-",
        "築年数": format_built_age(item.built_year, context.snapshot_date),
        "耐震": seismic_code(item.built_year) or "-",
        "階数": item.floor or "-",
        "URL": item.url,
    }


DROP_BAND_LABELERS: dict[str, Callable[[float], str]] = {
    "旧価格": lambda value: price_band(int(value)),
    "新価格": lambda value: price_band(int(value)),
    "面積": area_unit_band,
    "掲載日数": lambda value: tenure_band_label(int(value)),
    "値下げ回数": lambda value: cut_band_label(int(value)),
    "相場比": gap_band_label,
}


def _ordered_labels(values: pd.Series, labeler: Callable[[float], str]) -> list[str]:
    labels: list[str] = []
    for value in sorted(values.dropna().tolist()):
        label = labeler(value)
        if label not in labels:
            labels.append(label)
    return labels


def filter_drop_frame(drop_df: pd.DataFrame) -> pd.DataFrame:
    filtered = drop_df
    filter_cols = st.columns(FILTER_COLUMNS)
    columns = [column for column in drop_df.columns if column not in DROP_UNFILTERED_COLUMNS]
    for index, column in enumerate(columns):
        widget_key = f"drop_filter_{column}"
        slot = filter_cols[index % FILTER_COLUMNS]
        if column in DROP_TEXT_COLUMNS:
            query = slot.text_input(column, key=widget_key).strip()
            if query:
                filtered = filtered[
                    filtered[column].astype(str).str.contains(query, case=False, na=False)
                ]
            continue
        if column == "駅徒歩":
            walk_labels = [ALL_LABEL] + [label for _token, label in WALK_FILTERS]
            query = slot.selectbox(column, walk_labels, key=widget_key)
            if query != ALL_LABEL:
                token = next(token for token, label in WALK_FILTERS if label == query)
                filtered = filtered[
                    filtered[column].map(lambda minutes: walk_matches(minutes, token))
                ]
            continue
        labeler = DROP_BAND_LABELERS.get(column)
        if labeler is not None:
            labels = _ordered_labels(drop_df[column], labeler)
            query = slot.selectbox(column, [ALL_LABEL] + labels, key=widget_key)
            if query != ALL_LABEL:
                filtered = filtered[
                    filtered[column].map(lambda value: "" if pd.isna(value) else labeler(value))
                    == query
                ]
            continue
        choices = [ALL_LABEL] + sorted(drop_df[column].dropna().astype(str).unique().tolist())
        query = slot.selectbox(column, choices, key=widget_key)
        if query != ALL_LABEL:
            filtered = filtered[filtered[column].astype(str) == query]
    return filtered


DROP_COLUMN_CONFIG = {
    "掲載替え": st.column_config.TextColumn(
        help="仲介替えなどでSUUMOのURLが変わった同一物件です。"
    ),
    "旧価格": st.column_config.NumberColumn(format="%d万円"),
    "新価格": st.column_config.NumberColumn(format="%d万円"),
    "差額": st.column_config.NumberColumn(format="%d万円"),
    "値下げ率": st.column_config.NumberColumn(format="%.1f%%"),
    "掲載日数": st.column_config.NumberColumn(
        format="%d日",
        help="このツールが掲載を確認した日数です。初回確認が「監視開始前から」の物件は、実際にはもっと長く掲載されています。",
    ),
    "値下げ回数": st.column_config.NumberColumn(format="%d回"),
    "初回比": st.column_config.NumberColumn(
        format="%.1f%%", help="初めて確認した価格からの累計の変化です。"
    ),
    "駅徒歩": st.column_config.NumberColumn(format="%d分"),
    "面積": st.column_config.NumberColumn(format="%.2f m2"),
    "坪単価": st.column_config.NumberColumn(format="%.1f万円/坪"),
    "相場比": st.column_config.NumberColumn(
        format="%+.0f%%",
        help="比較対象（同じ区・同じ築年帯）の坪単価中央値との差です。",
    ),
    "耐震": st.column_config.TextColumn(
        help="竣工年月からの目安です。1981年5月以前は旧耐震、1981年6月〜1983年3月は建築確認日を見ないと判断できないため要確認です。"
    ),
    "URL": st.column_config.LinkColumn("リンク"),
}


def render_drop_table(
    matched_drops: list[PriceChange],
    has_drops: bool,
    context: DropContext,
) -> None:
    st.subheader("値下げ一覧")
    st.caption(
        "希望条件をかけた前日比の値下げです。市部を含む全エリアの件数は上の監視エリアを見てください。"
        f"1日で±{SUSPECT_CHANGE_PCT:.0f}%以上の変動は入力ミスの可能性が高いため、下の「要確認」に分けています。"
    )
    if not matched_drops:
        if has_drops:
            st.info("条件に合う値下げはありません。エリアや築年を緩めてみてください。")
        else:
            st.write("値下げはありません。")
        return
    drop_df = pd.DataFrame([drop_record(item, context) for item in matched_drops])
    with st.expander("列で絞り込み", expanded=True):
        filtered = filter_drop_frame(drop_df)
    sort_cols = st.columns([2, 1])
    sort_column = sort_cols[0].selectbox(
        "並び替え",
        list(drop_df.columns),
        index=list(drop_df.columns).index("値下げ率"),
        key="drop_sort_column",
    )
    sort_order = sort_cols[1].radio(
        "順序",
        ("昇順", "降順"),
        index=1,
        horizontal=True,
        key="drop_sort_order",
    )
    filtered = filtered.sort_values(
        by=sort_column,
        ascending=sort_order == "昇順",
        na_position="last",
    )
    st.caption(f"表示 {len(filtered)} / {len(drop_df)}件。並び替えは上の昇順・降順でも切り替えできます。")
    st.dataframe(filtered, hide_index=True, column_config=DROP_COLUMN_CONFIG)


def render_suspects(suspects: list[PriceChange]) -> None:
    st.subheader(f"要確認の価格変動（{len(suspects)}件）")
    st.caption(
        f"1日で±{SUSPECT_CHANGE_PCT:.0f}%以上動いた価格です。桁の入力ミスなどの可能性が高いため、"
        "値下げ一覧と集計から外しています。実際の値下げかはSUUMOで確認してください。"
    )
    if not suspects:
        st.write("要確認の価格変動はありません。")
        return
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "物件名": item.name,
                    "行政区": ward_label(item.ward_name),
                    "前日": item.old_price_man,
                    "今日": item.new_price_man,
                    "変動": price_change_pct(item.old_price_man, item.new_price_man),
                    "URL": item.url,
                }
                for item in suspects
            ]
        ),
        hide_index=True,
        column_config={
            "前日": st.column_config.NumberColumn(format="%d万円"),
            "今日": st.column_config.NumberColumn(format="%d万円"),
            "変動": st.column_config.NumberColumn(format="%+.0f%%"),
            "URL": st.column_config.LinkColumn("リンク"),
        },
    )


ExtraColumn = tuple[str, Callable[[WardListing], Any], Any]


def listing_frame(rows: list[WardListing], extra: ExtraColumn) -> pd.DataFrame:
    label, value_of, _config = extra
    return pd.DataFrame(
        [
            {
                "物件名": item.listing.name,
                "行政区": ward_label(item.ward_name),
                "価格": item.listing.price_man,
                "面積": item.listing.area_sqm,
                "坪単価": tsubo_unit_price_man(item.listing.price_man, item.listing.area_sqm),
                label: value_of(item),
                "間取り": item.listing.layout or "-",
                "耐震": seismic_code(item.listing.built_year) or "-",
                "URL": item.listing.url,
            }
            for item in rows
        ]
    )


def render_listing_changes(
    title: str,
    note: str,
    rows: list[WardListing],
    extra: ExtraColumn,
) -> None:
    st.subheader(f"{title}（{len(rows)}件）")
    st.caption(note)
    if not rows:
        st.write(f"{title}はありません。")
        return
    label, _value_of, config = extra
    st.dataframe(
        listing_frame(rows, extra),
        hide_index=True,
        column_config={
            "価格": st.column_config.NumberColumn(format="%d万円"),
            "面積": st.column_config.NumberColumn(format="%.2f m2"),
            "坪単価": st.column_config.NumberColumn(format="%.1f万円/坪"),
            label: config,
            "URL": st.column_config.LinkColumn("リンク"),
        },
    )


def render_new_and_removed(context: DropContext) -> None:
    comparison, previous_date = load_citywide_changes()
    if comparison is None:
        return
    relisted_note = (
        f"仲介替えなどでURLだけ変わった同一物件（{comparison.relisted_count}件）は含めていません。"
        if comparison.relisted_count
        else ""
    )

    def gap_of(item: WardListing) -> float | None:
        listing = item.listing
        return context.gap_pct(
            item.ward_name, listing.built_year, listing.price_man, listing.area_sqm
        )

    def tenure_days(item: WardListing) -> int | None:
        tenure = context.histories.tenure_for_listing(
            item.listing.url,
            item.listing.property_id,
            ward_name=item.ward_name,
            snapshot_date=previous_date,
        )
        return tenure.observed_days if tenure else None

    render_listing_changes(
        "新規掲載",
        f"前日には無く、今日新しく出た掲載です。{relisted_note}",
        comparison.new_listings,
        ("相場比", gap_of, st.column_config.NumberColumn(format="%+.0f%%")),
    )
    render_listing_changes(
        "掲載終了",
        f"前日にはあり、今日は見当たらない掲載です。成約とは限りません。{relisted_note}",
        comparison.removed_listings,
        ("掲載日数", tenure_days, st.column_config.NumberColumn(format="%d日")),
    )


@st.fragment(run_every=timedelta(minutes=5))
def render_dashboard() -> None:
    st.caption(f"表示更新: {datetime.now():%Y-%m-%d %H:%M:%S}")
    citywide = load_citywide_diff()
    drops = citywide.drops
    histories = load_histories()

    col1, col2, col3 = st.columns(3)
    col1.metric("監視エリア数", len(configs))
    col2.metric(
        "最新件数（合計）",
        sum(citywide.unit_counts.values()),
        help="仲介違いの同じ住戸は1件にまとめた件数です。",
    )
    col3.metric("値下げ（全エリア）", len(drops))

    snapshot_date = latest_snapshot_date() or date.today().isoformat()
    payload = load_published_payload()
    listings_index = load_listings_index(payload)
    index_listings = listings_from_index(listings_index) if listings_index else []
    context = DropContext(
        histories=histories,
        comps=build_market_comps(index_listings, snapshot_date),
        snapshot_date=snapshot_date,
    )

    price_by_id = {
        item.listing_id: item.price_man for item in index_listings if item.price_man is not None
    }
    watch_state = relink_watch_items(load_local_watch(), index_listings)
    watch_state = update_watch_trails(watch_state, price_by_id, snapshot_date)
    save_local_watch(watch_state)

    prefs = read_buyer_prefs()
    matched_drops = filter_drops_by_prefs(drops, prefs, snapshot_date)
    highlights = select_pref_highlights(drops, HIGHLIGHT_LIMIT, prefs, snapshot_date)
    render_visit_banner(listings_index, watch_state, snapshot_date, prefs)

    map_ward = render_price_map(payload, index_listings, prefs, snapshot_date)
    map_town = ""
    if "\t" in map_ward:
        map_ward, map_town = map_ward.split("\t", 1)
    if map_ward:
        matched_drops = [item for item in matched_drops if ward_label(item.ward_name) == map_ward]
    if map_town:
        matched_drops = [
            item for item in matched_drops if drop_matches_map_town(item, map_town)
        ]
    if context.comps is not None:
        render_market_table(context.comps)
    if payload is not None:
        render_price_compare(build_ward_unit_prices(payload, prefs))
    else:
        render_price_compare(
            {
                "wards": [
                    row.to_dict()
                    for row in aggregate_ward_unit_prices(
                        filter_listings_by_prefs(index_listings, prefs, snapshot_date)
                    )
                ]
            }
        )
    render_highlights(highlights, bool(drops), context)
    render_coverage(citywide.unit_counts)
    render_insight()
    render_note_draft(prefs)
    render_trends()
    render_watchlist(watch_state, matched_drops, context, price_by_id)
    render_drop_table(matched_drops, bool(drops), context)
    render_suspects(citywide.suspects)
    render_new_and_removed(context)


render_dashboard()
