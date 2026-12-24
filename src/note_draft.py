"""Generate copy-paste Note article drafts from citywide daily price changes."""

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
    format_insight_markdown,
    previous_payload,
)
from src.diff import (
    SUSPECT_CHANGE_PCT,
    PriceChange,
    drop_rate_pct,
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
from src.property_history import (
    PropertyHistories,
    build_property_histories,
    format_cut_summary,
    format_first_seen,
    format_price_history,
    format_tenure,
)
from src.unit_price import format_unit_price, tsubo_unit_price_man
from src.ward_stats import LISTINGS_INDEX_NAME, build_listings_index, listings_from_index

NOTE_JSON_NAME = "note_draft.json"
NOTE_MD_NAME = "note_draft.md"
NOTE_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class NoteDraft:
    snapshot_date: str
    previous_date: str | None
    title: str
    markdown: str
    highlight_count: int
    headline_kind: str


def suggest_note_title(insight: DailyInsight) -> str:
    date_label = insight.snapshot_date
    if insight.headline_kind == "first_day":
        return f"【{date_label}】東京中古マンション監視メモ（初日・比較は翌日から）"
    if insight.drop_count == 0:
        return f"【{date_label}】東京中古マンション：値下げなしの日の市況メモ"
    return (
        f"【{date_label}】東京中古マンション："
        f"値下げ{insight.drop_count}件・注目{TOP_DROP_COUNT}選のDDメモ"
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


def build_note_draft(
    current: dict[str, Any],
    previous: dict[str, Any] | None,
    *,
    publish_dir: Path | None = None,
    context: DropContext | None = None,
    comparison: CitywideComparison | None = None,
    insight: DailyInsight | None = None,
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

    highlights: list[PriceChange] = []
    if comparison is not None:
        highlights = select_highlight_drops(comparison.drops, TOP_DROP_COUNT)

    markdown = format_note_markdown(insight, highlights, context)
    return NoteDraft(
        snapshot_date=insight.snapshot_date,
        previous_date=insight.previous_date,
        title=suggest_note_title(insight),
        markdown=markdown,
        highlight_count=len(highlights),
        headline_kind=insight.headline_kind,
    )


def note_draft_to_dict(draft: NoteDraft) -> dict[str, Any]:
    return {
        "schema_version": NOTE_SCHEMA_VERSION,
        "snapshot_date": draft.snapshot_date,
        "previous_date": draft.previous_date,
        "title": draft.title,
        "markdown": draft.markdown,
        "highlight_count": draft.highlight_count,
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


def load_note_draft(publish_dir: Path) -> NoteDraft | None:
    path = publish_dir / NOTE_JSON_NAME
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    return NoteDraft(
        snapshot_date=str(raw.get("snapshot_date") or ""),
        previous_date=raw.get("previous_date"),
        title=str(raw.get("title") or ""),
        markdown=str(raw.get("markdown") or ""),
        highlight_count=int(raw.get("highlight_count") or 0),
        headline_kind=str(raw.get("headline_kind") or ""),
    )


def format_note_markdown(
    insight: DailyInsight,
    highlights: list[PriceChange],
    context: DropContext,
) -> str:
    lines = [
        f"# {suggest_note_title(insight)}",
        "",
        insight.lead,
        "",
        f"> {insight.caveat}",
        "",
        _market_digest(insight),
        "",
    ]
    quality = data_quality_note(insight)
    if quality:
        lines.extend([f"※ {quality}", ""])

    if highlights:
        lines.extend(
            [
                f"## 市況の注目（全市況・値下げ率順・最大{TOP_DROP_COUNT}件）",
                "",
                "希望条件なしの並びは、公開ページの「市況の注目」と同じです。",
                "各物件は売出手数料・修繕積立・ローン条件は未確認です。",
                "",
            ]
        )
        for index, item in enumerate(highlights, start=1):
            lines.append(_highlight_section(index, item, context))
            lines.append("")
    elif insight.headline_kind != "first_day":
        lines.extend(["## 市況の注目", "", "本日、率で並べる注目値下げはありませんでした。", ""])

    lines.extend(
        [
            "## いま言えること / まだ言えないこと",
            "",
            insight.can_say,
            "",
            insight.cannot_say,
            "",
            "## 前提・免責",
            "",
            _disclaimer_block(insight),
            "",
            "---",
            "",
            "（以下はダッシュボード用の読み取り全文。Note 冒頭と重なるため、必要なら削除してください）",
            "",
            format_insight_markdown(insight),
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def _market_digest(insight: DailyInsight) -> str:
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
    parts.append(
        f"- 掲載件数: {insight.inventory_prev} → {insight.inventory_cur}"
        f"（離脱 {insight.removed_count} / 新規 {insight.new_count}）"
    )
    return "## 市況サマリ\n\n" + "\n".join(parts)


def _highlight_section(index: int, item: PriceChange, context: DropContext) -> str:
    tenure = context.tenure(item)
    basis = context.basis(item.ward_name, item.built_year)
    gap = context.gap_pct(
        item.ward_name, item.built_year, item.new_price_man, item.area_sqm
    )
    station = item.station_name or parse_station_name(item.station) or "-"
    walk = (
        item.walk_minutes
        if item.walk_minutes is not None
        else parse_walk_minutes(item.station)
    )
    walk_text = f"徒歩{walk}分" if walk is not None else "-"
    area = f"{item.area_sqm:.2f} m²" if item.area_sqm is not None else "-"
    tsubo = format_unit_price(tsubo_unit_price_man(item.new_price_man, item.area_sqm))
    seismic = seismic_code(item.built_year) or "-"
    bullets = [
        f"### {index}. {item.name}（{ward_label(item.ward_name)}）",
        "",
        f"- **前日比**: {format_highlight_change(item)}",
        f"- **所在地**: {item.address or '-'}",
        f"- **間取り・面積**: {(item.layout or '-')} / {area}（坪単価 {tsubo}）",
        f"- **築年・耐震**: {format_built_age(item.built_year, context.snapshot_date)} / {seismic}",
        f"- **駅**: {station} {walk_text}",
        f"- **掲載日数**: {format_tenure(tenure)}（初回確認: {format_first_seen(tenure)}）",
        f"- **値下げ回数**: {format_cut_summary(tenure)}",
        f"- **価格履歴**: {format_price_history(context.histories.for_listing(item.url, item.property_id))}",
        f"- **相場比**: {format_gap_pct(gap)}（{describe_basis(basis)}）",
    ]
    if item.floor:
        bullets.append(f"- **階数**: {item.floor}")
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
    if tenure and tenure.observed_days is not None:
        bullets.append(
            f"- **掲載日数（帯）**: {tenure_band_label(tenure.observed_days)}"
        )
    if tenure and tenure.cut_count is not None:
        bullets.append(f"- **値下げ回数（帯）**: {cut_band_label(tenure.cut_count)}")
    bullets.append(f"- **SUUMO**: {item.url or '-'}")
    return "\n".join(bullets)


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


def rebuild_note_from_publish_dir(publish_dir: Path) -> NoteDraft | None:
    current = load_daily_payload(publish_dir / "daily_prices.json")
    if current is None:
        return None
    previous = previous_payload(publish_dir, str(current.get("snapshot_date") or ""))
    return build_note_draft(current, previous, publish_dir=publish_dir)