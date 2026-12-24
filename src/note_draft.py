"""Generate a copy-paste Note due-diligence draft for one highlighted listing."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.citywide import CitywideComparison, compare_citywide
from src.daily_insight import (
    TOP_DROP_COUNT,
    DailyInsight,
    build_daily_insight,
    data_quality_note,
    previous_payload,
)
from src.diff import (
    SUSPECT_CHANGE_PCT,
    PriceChange,
    drop_rate_pct,
    format_drop_rate,
    format_highlight_change,
    format_man,
    select_highlight_drops,
)
from src.drop_context import DropContext, cut_band_label, tenure_band_label
from src.history import load_daily_payload
from src.listing_display import format_built_age, seismic_code, ward_label
from src.listing_fields import parse_station_name, parse_walk_minutes
from src.market_comps import (
    MIN_COMPARABLE_COUNT,
    build_market_comps,
    describe_basis,
    format_gap_pct,
)
from src.new_condo import NEW_CONDO_PRICES_NAME, new_condo_ward_map
from src.property_history import (
    PropertyHistories,
    build_property_histories,
    format_cut_summary,
    format_first_seen,
    format_price_history,
    format_tenure,
)
from src.transaction_prices import (
    TRANSACTION_PRICES_NAME,
    TRANSACTION_SOURCE_NOTE,
    transaction_ward_map,
)
from src.unit_price import format_unit_price, tsubo_unit_price_man
from src.ward_stats import LISTINGS_INDEX_NAME, build_listings_index, listings_from_index

NOTE_JSON_NAME = "note_draft.json"
NOTE_MD_NAME = "note_draft.md"
NOTE_SCHEMA_VERSION = 2


@dataclass(frozen=True)
class NoteCandidate:
    rank: int
    property_id: str
    name: str
    ward: str
    drop_pct: float | None
    delta_man: int | None


@dataclass(frozen=True)
class NoteDraft:
    snapshot_date: str
    previous_date: str | None
    title: str
    markdown: str
    selected_property_id: str
    candidates: tuple[NoteCandidate, ...]
    headline_kind: str

    @property
    def highlight_count(self) -> int:
        return len(self.candidates)


def candidate_from_drop(rank: int, item: PriceChange) -> NoteCandidate:
    return NoteCandidate(
        rank=rank,
        property_id=item.property_id,
        name=item.name,
        ward=ward_label(item.ward_name),
        drop_pct=drop_rate_pct(item),
        delta_man=item.delta_man,
    )


def highlight_candidates(highlights: list[PriceChange]) -> tuple[NoteCandidate, ...]:
    return tuple(
        candidate_from_drop(rank, item) for rank, item in enumerate(highlights, start=1)
    )


def pick_note_listing(
    highlights: list[PriceChange],
    property_id: str | None = None,
) -> PriceChange | None:
    if not highlights:
        return None
    if property_id:
        for item in highlights:
            if item.property_id == property_id:
                return item
    return highlights[0]


def suggest_note_title(
    insight: DailyInsight,
    selected: PriceChange | None = None,
) -> str:
    date_label = insight.snapshot_date
    if insight.headline_kind == "first_day":
        return f"【{date_label}】東京中古マンション監視メモ（初日・比較は翌日から）"
    if selected is None:
        return f"【{date_label}】東京中古マンション：値下げなしの日の市況メモ"
    ward = ward_label(selected.ward_name)
    return (
        f"【{date_label}】{ward} {selected.name}："
        f"{format_drop_rate(drop_rate_pct(selected))}のDDメモ"
    )


def build_drop_context(
    publish_dir: Path,
    current: dict[str, Any],
    *,
    histories: PropertyHistories | None = None,
) -> DropContext:
    snapshot_date = str(current.get("snapshot_date") or "")
    if histories is None:
        histories = build_property_histories(publish_dir)
    index_path = publish_dir / LISTINGS_INDEX_NAME
    if index_path.exists():
        index_payload = json.loads(index_path.read_text(encoding="utf-8"))
    else:
        index_payload = build_listings_index(current)
    comps = build_market_comps(listings_from_index(index_payload), snapshot_date)
    return DropContext(histories=histories, comps=comps, snapshot_date=snapshot_date)


def _load_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        return raw
    return None


def load_area_ward_maps(
    publish_dir: Path,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    new_condo = new_condo_ward_map(_load_json_if_exists(publish_dir / NEW_CONDO_PRICES_NAME))
    transactions = transaction_ward_map(
        _load_json_if_exists(publish_dir / TRANSACTION_PRICES_NAME)
    )
    return new_condo, transactions


def build_note_draft(
    current: dict[str, Any],
    previous: dict[str, Any] | None,
    *,
    publish_dir: Path | None = None,
    context: DropContext | None = None,
    comparison: CitywideComparison | None = None,
    insight: DailyInsight | None = None,
    property_id: str | None = None,
    new_condo_wards: dict[str, dict[str, Any]] | None = None,
    transaction_wards: dict[str, dict[str, Any]] | None = None,
) -> NoteDraft:
    if comparison is None:
        comparison = compare_citywide(current, previous)
    if insight is None:
        insight = build_daily_insight(current, previous, comparison)
    if context is None:
        if publish_dir is None:
            context = DropContext(
                histories=PropertyHistories(),
                comps=None,
                snapshot_date=str(current.get("snapshot_date") or ""),
            )
        else:
            context = build_drop_context(publish_dir, current)
    if publish_dir is not None and (new_condo_wards is None or transaction_wards is None):
        loaded_new, loaded_trade = load_area_ward_maps(publish_dir)
        if new_condo_wards is None:
            new_condo_wards = loaded_new
        if transaction_wards is None:
            transaction_wards = loaded_trade

    highlights: list[PriceChange] = []
    if comparison is not None:
        highlights = select_highlight_drops(comparison.drops, TOP_DROP_COUNT)
    selected = pick_note_listing(highlights, property_id)
    candidates = highlight_candidates(highlights)
    markdown = format_note_markdown(
        insight,
        selected,
        context,
        new_condo_wards=new_condo_wards or {},
        transaction_wards=transaction_wards or {},
    )
    return NoteDraft(
        snapshot_date=insight.snapshot_date,
        previous_date=insight.previous_date,
        title=suggest_note_title(insight, selected),
        markdown=markdown,
        selected_property_id=selected.property_id if selected is not None else "",
        candidates=candidates,
        headline_kind=insight.headline_kind,
    )


def note_draft_to_dict(draft: NoteDraft) -> dict[str, Any]:
    return {
        "schema_version": NOTE_SCHEMA_VERSION,
        "snapshot_date": draft.snapshot_date,
        "previous_date": draft.previous_date,
        "title": draft.title,
        "markdown": draft.markdown,
        "selected_property_id": draft.selected_property_id,
        "candidates": [
            {
                "rank": item.rank,
                "property_id": item.property_id,
                "name": item.name,
                "ward": item.ward,
                "drop_pct": item.drop_pct,
                "delta_man": item.delta_man,
            }
            for item in draft.candidates
        ],
        "headline_kind": draft.headline_kind,
    }


def write_note_files(
    publish_dir: Path,
    current: dict[str, Any],
    previous: dict[str, Any] | None,
) -> tuple[Path, Path]:
    draft = build_note_draft(current, previous, publish_dir=publish_dir)
    payload = note_draft_to_dict(draft)
    json_path = publish_dir / NOTE_JSON_NAME
    md_path = publish_dir / NOTE_MD_NAME
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(draft.markdown, encoding="utf-8")
    return json_path, md_path


def _candidate_from_raw(raw: dict[str, Any]) -> NoteCandidate:
    drop_pct = raw.get("drop_pct")
    delta_man = raw.get("delta_man")
    return NoteCandidate(
        rank=int(raw.get("rank") or 0),
        property_id=str(raw.get("property_id") or ""),
        name=str(raw.get("name") or ""),
        ward=str(raw.get("ward") or ""),
        drop_pct=float(drop_pct) if drop_pct is not None else None,
        delta_man=int(delta_man) if delta_man is not None else None,
    )


def load_note_draft(publish_dir: Path) -> NoteDraft | None:
    path = publish_dir / NOTE_JSON_NAME
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    if int(raw.get("schema_version") or 0) < NOTE_SCHEMA_VERSION:
        return None
    candidates = tuple(
        _candidate_from_raw(item)
        for item in raw.get("candidates") or []
        if isinstance(item, dict)
    )
    return NoteDraft(
        snapshot_date=str(raw.get("snapshot_date") or ""),
        previous_date=raw.get("previous_date"),
        title=str(raw.get("title") or ""),
        markdown=str(raw.get("markdown") or ""),
        selected_property_id=str(raw.get("selected_property_id") or ""),
        candidates=candidates,
        headline_kind=str(raw.get("headline_kind") or ""),
    )


def format_note_markdown(
    insight: DailyInsight,
    selected: PriceChange | None,
    context: DropContext,
    *,
    new_condo_wards: dict[str, dict[str, Any]] | None = None,
    transaction_wards: dict[str, dict[str, Any]] | None = None,
) -> str:
    title = suggest_note_title(insight, selected)
    lines = [
        f"# {title}",
        "",
        insight.lead,
        "",
        f"> {insight.caveat}",
        "",
        _market_lead(insight),
        "",
    ]
    quality = data_quality_note(insight)
    if quality:
        lines.extend([f"※ {quality}", ""])

    if insight.headline_kind == "first_day":
        lines.extend(
            [
                "## このメモについて",
                "",
                "前日比較ができないため、特定物件のDD記事にはしていません。",
                "翌日以降、市況の注目1位を既定にした1物件メモを出します。",
                "",
            ]
        )
    elif selected is None:
        lines.extend(
            [
                "## このメモについて",
                "",
                "本日、率で並べる注目値下げはありませんでした。",
                "特定物件のDD記事にはしていません。",
                "",
            ]
        )
    else:
        lines.extend(
            [
                "## この物件のDD",
                "",
                _property_dd_section(selected, context),
                "",
            ]
        )
        area = _area_reference_section(
            selected,
            context,
            new_condo_wards or {},
            transaction_wards or {},
        )
        if area:
            lines.extend([area, ""])

    lines.extend(
        [
            "## 前提・免責",
            "",
            _disclaimer_block(insight),
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def _market_lead(insight: DailyInsight) -> str:
    parts = [
        f"- 対象日: {insight.snapshot_date}"
        + (f"（前日 {insight.previous_date} 比）" if insight.previous_date else ""),
        f"- 値下げ: {insight.drop_count}件 / 値上げ: {insight.rise_count}件"
        f" / 継続掲載: {insight.matched_count}件",
    ]
    if insight.drop_rate_pct is not None:
        parts.append(f"- 継続掲載のうち値下げ: {insight.drop_rate_pct:.2f}%")
    if insight.median_drop_man is not None:
        pct = (
            f"（旧価格比{insight.median_drop_pct:.2f}%）"
            if insight.median_drop_pct is not None
            else ""
        )
        parts.append(f"- 下げ幅中央値: {format_man(insight.median_drop_man)}{pct}")
    return "## 市況の短いリード\n\n" + "\n".join(parts)


def _append_bullet(bullets: list[str], label: str, value: str | None) -> None:
    text = (value or "").strip()
    if not text or text == "-":
        return
    bullets.append(f"- **{label}**: {text}")


def _layout_area_text(item: PriceChange) -> str:
    parts: list[str] = []
    if item.layout:
        parts.append(item.layout)
    if item.area_sqm is not None:
        parts.append(f"{item.area_sqm:.2f} m²")
        tsubo = tsubo_unit_price_man(item.new_price_man, item.area_sqm)
        if tsubo is not None:
            parts.append(f"坪単価 {format_unit_price(tsubo)}")
    return " / ".join(parts)


def _built_seismic_text(item: PriceChange, snapshot_date: str) -> str:
    parts: list[str] = []
    if item.built_year:
        age = format_built_age(item.built_year, snapshot_date)
        if age and age != "-":
            parts.append(age)
    seismic = seismic_code(item.built_year)
    if seismic:
        parts.append(seismic)
    return " / ".join(parts)


def _station_walk_text(item: PriceChange) -> str:
    station = item.station_name or parse_station_name(item.station)
    walk = (
        item.walk_minutes
        if item.walk_minutes is not None
        else parse_walk_minutes(item.station)
    )
    parts: list[str] = []
    if station:
        parts.append(station)
    if walk is not None:
        parts.append(f"徒歩{walk}分")
    return " ".join(parts)


def _property_dd_section(item: PriceChange, context: DropContext) -> str:
    tenure = context.tenure(item)
    basis = context.basis(item.ward_name, item.built_year)
    gap = context.gap_pct(
        item.ward_name, item.built_year, item.new_price_man, item.area_sqm
    )
    history = format_price_history(context.histories.for_listing(item.url, item.property_id))
    bullets = [
        f"### {item.name}（{ward_label(item.ward_name)}）",
        "",
    ]
    _append_bullet(bullets, "前日比", format_highlight_change(item))
    _append_bullet(bullets, "所在地", item.address)
    _append_bullet(bullets, "間取り・面積", _layout_area_text(item))
    _append_bullet(bullets, "築年・耐震", _built_seismic_text(item, context.snapshot_date))
    _append_bullet(bullets, "駅", _station_walk_text(item))
    if item.floor:
        _append_bullet(bullets, "階数", item.floor)
    if tenure is not None:
        _append_bullet(
            bullets,
            "掲載日数",
            f"{format_tenure(tenure)}（初回確認: {format_first_seen(tenure)}）",
        )
        _append_bullet(bullets, "値下げ回数", format_cut_summary(tenure))
        if tenure.observed_days is not None:
            _append_bullet(bullets, "掲載日数（帯）", tenure_band_label(tenure.observed_days))
        if tenure.cut_count is not None:
            _append_bullet(bullets, "値下げ回数（帯）", cut_band_label(tenure.cut_count))
    _append_bullet(bullets, "価格履歴", history)
    if gap is not None:
        _append_bullet(bullets, "相場比", f"{format_gap_pct(gap)}（{describe_basis(basis)}）")
    if item.relisted:
        bullets.append(
            "- **掲載替え**: 仲介替えなどでSUUMOのURLが変わった同一物件の可能性があります"
        )
    rate = drop_rate_pct(item)
    if rate is not None and rate >= SUSPECT_CHANGE_PCT:
        bullets.append(
            f"- **注意**: 1日で{SUSPECT_CHANGE_PCT:.0f}%以上の変動は入力ミスの疑いがあり、"
            "公開ページでは「要確認」扱いです"
        )
    _append_bullet(bullets, "SUUMO", item.url)
    return "\n".join(bullets)


def _area_reference_section(
    item: PriceChange,
    context: DropContext,
    new_condo_wards: dict[str, dict[str, Any]],
    transaction_wards: dict[str, dict[str, Any]],
) -> str:
    ward = ward_label(item.ward_name)
    new_row = new_condo_wards.get(ward) or {}
    trade_row = transaction_wards.get(ward) or {}
    new_median = new_row.get("median_man")
    trade_median = trade_row.get("median_man")
    if new_median is None and trade_median is None:
        return ""

    lines = [f"## エリア参考（{ward}）", ""]
    if context.comps is not None:
        used = context.comps.rows.get(ward)
        if used is not None and used.median_man is not None:
            lines.append(
                f"- **中古売出**: 坪単価中央値 {format_unit_price(used.median_man)}"
                f"（{used.count}件）"
            )
    if new_median is not None:
        count = new_row.get("priced_count")
        count_text = f"（{count}件）" if count else ""
        lines.append(
            f"- **新築売出**: 坪単価中央値 {format_unit_price(float(new_median))}{count_text}"
        )
    if trade_median is not None:
        count = trade_row.get("count")
        count_text = f"（{count}件）" if count else ""
        lines.append(
            f"- **取引価格**: 坪単価中央値 {format_unit_price(float(trade_median))}{count_text}"
        )
        lines.append(f"- {TRANSACTION_SOURCE_NOTE}")
    lines.append("")
    lines.append(
        "新築売出と中古売出は混ぜていません。取引価格は成約に近い参考値で、"
        "この物件の成約価格ではありません。"
    )
    return "\n".join(lines)


def _disclaimer_block(insight: DailyInsight) -> str:
    lines = [
        "本記事はSUUMOの売出価格を日次で機械集計したメモです。成約価格・市場全体の方向・"
        f"離脱{insight.removed_count}件がすべて成約であることは断定できません。",
        "同一住戸の判定（名称・住所町名・間取り・面積）はツール独自のルールであり、"
        "階違いの住戸が1件にまとまる場合があります。",
        "相場比は同区（市）・築年帯の坪単価中央値との差で、駅距離・階数・向きは未考慮です。"
        f"築年帯が{MIN_COMPARABLE_COUNT}件未満のときは区全体と比較し、"
        f"全体でも{MIN_COMPARABLE_COUNT}件未満なら表示しません。",
        "耐震区分は竣工年月からの目安です。1981年6月〜1983年3月竣工は建築確認日の確認が必要です。",
        "掲載日数・値下げ回数はこのツールが確認した期間のみです。監視開始前からの掲載は"
        "実際より短く見えることがあります。",
        f"1日で±{SUSPECT_CHANGE_PCT:.0f}%以上の変動は桁ミスの可能性があるため、"
        "値下げ集計・注目から外しています。",
        "購入・売却の判断は、現地・資料・成約事例を併用してご自身で確認してください。",
        "SUUMOの利用規約を踏まえ、個人の情報整理目的でご利用ください。",
    ]
    return "\n\n".join(lines)


def rebuild_note_from_publish_dir(
    publish_dir: Path,
    *,
    property_id: str | None = None,
    context: DropContext | None = None,
) -> NoteDraft | None:
    current = load_daily_payload(publish_dir / "daily_prices.json")
    if current is None:
        return None
    previous = previous_payload(publish_dir, str(current.get("snapshot_date") or ""))
    return build_note_draft(
        current,
        previous,
        publish_dir=publish_dir,
        context=context,
        property_id=property_id,
    )
