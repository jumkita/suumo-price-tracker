"""Generate a copy-paste Note due-diligence draft for one highlighted listing."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.buyer_prefs import (
    BUYER_PREFS_NAME,
    BuyerPrefs,
    format_buyer_prefs,
    load_buyer_prefs,
    select_pref_highlights,
)
from src.citywide import CitywideComparison, compare_citywide
from src.daily_insight import (
    TOP_DROP_COUNT,
    DailyInsight,
    build_daily_insight,
    previous_payload,
)
from src.diff import (
    PriceChange,
    drop_rate_pct,
)
from src.drop_context import DropContext
from src.history import load_daily_payload
from src.listing_display import ward_label
from src.market_comps import build_market_comps
from src.note_article import (
    AUTHOR_PLACEHOLDER,
    count_article_chars,
    fallback_markdown,
    format_dd_article,
)
from src.note_competitors import (
    competitor_from_raw,
    find_listing_raw,
    listings_from_payload,
    pick_direct_competitor,
)
from src.note_detail import ListingDetail, fetch_listing_detail
from src.property_history import PropertyHistories, build_property_histories
from src.scraper.suumo import FetchFunc
from src.ward_stats import LISTINGS_INDEX_NAME, build_listings_index, listings_from_index

NOTE_JSON_NAME = "note_draft.json"
NOTE_MD_NAME = "note_draft.md"
NOTE_SCHEMA_VERSION = 4
DETAIL_FETCH_INTERVAL_SEC = 2.0
COPY_MD_PATH = "data/published/note_draft.md"
COPY_JSON_PATH = "data/published/note_draft.json"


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
    selected_property_name: str = ""
    char_count: int = 0
    prefs_summary: str = ""

    @property
    def highlight_count(self) -> int:
        return len(self.candidates)


def dated_note_md_name(snapshot_date: str) -> str:
    return f"note_draft_{snapshot_date}.md"


def dated_note_json_name(snapshot_date: str) -> str:
    return f"note_draft_{snapshot_date}.json"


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


def resolve_note_prefs(
    prefs: BuyerPrefs | None,
    publish_dir: Path | None,
) -> BuyerPrefs:
    if prefs is not None:
        return prefs.normalized()
    if publish_dir is not None:
        return load_buyer_prefs(publish_dir / BUYER_PREFS_NAME)
    return BuyerPrefs()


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


def _empty_detail() -> ListingDetail:
    return ListingDetail()


def _fetch_detail_if_needed(
    url: str,
    *,
    fetch_details: bool,
    fetch: FetchFunc | None,
    pause: bool,
) -> ListingDetail:
    if not fetch_details or not url:
        return _empty_detail()
    detail = fetch_listing_detail(url, fetch=fetch)
    if pause and fetch is None:
        time.sleep(DETAIL_FETCH_INTERVAL_SEC)
    return detail


def build_note_draft(
    current: dict[str, Any],
    previous: dict[str, Any] | None,
    *,
    publish_dir: Path | None = None,
    context: DropContext | None = None,
    comparison: CitywideComparison | None = None,
    insight: DailyInsight | None = None,
    property_id: str | None = None,
    fetch_details: bool = False,
    fetch: FetchFunc | None = None,
    prefs: BuyerPrefs | None = None,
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

    resolved_prefs = resolve_note_prefs(prefs, publish_dir)
    prefs_summary = format_buyer_prefs(resolved_prefs)
    highlights: list[PriceChange] = []
    snapshot_date = insight.snapshot_date
    if comparison is not None:
        highlights = select_pref_highlights(
            comparison.drops,
            TOP_DROP_COUNT,
            resolved_prefs,
            snapshot_date,
        )
    selected = pick_note_listing(highlights, property_id)
    candidates = highlight_candidates(highlights)

    if insight.headline_kind == "first_day" or selected is None:
        kind = "first_day" if insight.headline_kind == "first_day" else "no_drop"
        title, markdown = fallback_markdown(snapshot_date, kind)
        return NoteDraft(
            snapshot_date=snapshot_date,
            previous_date=insight.previous_date,
            title=title,
            markdown=markdown,
            selected_property_id="",
            candidates=candidates,
            headline_kind=insight.headline_kind,
            selected_property_name="",
            char_count=count_article_chars(markdown),
            prefs_summary=prefs_summary,
        )

    listings = listings_from_payload(current)
    selected_raw = find_listing_raw(
        listings, property_id=selected.property_id, url=selected.url
    )
    target = competitor_from_raw(
        selected_raw
        or {
            "property_id": selected.property_id,
            "name": selected.name,
            "address": selected.address,
            "price_man": selected.new_price_man,
            "area_sqm": selected.area_sqm,
            "layout": selected.layout,
            "built_year": selected.built_year,
            "station": selected.station,
            "walk_minutes": selected.walk_minutes,
            "url": selected.url,
            "floor": selected.floor,
        }
    )
    competitor = pick_direct_competitor(target, listings)
    detail = _fetch_detail_if_needed(
        selected.url,
        fetch_details=fetch_details,
        fetch=fetch,
        pause=True,
    )
    competitor_detail = _empty_detail()
    if competitor is not None:
        competitor_detail = _fetch_detail_if_needed(
            competitor.url,
            fetch_details=fetch_details,
            fetch=fetch,
            pause=False,
        )
    title, markdown, _scores = format_dd_article(
        selected,
        snapshot_date=snapshot_date,
        context=context,
        detail=detail,
        competitor=competitor,
        competitor_detail=competitor_detail,
    )
    return NoteDraft(
        snapshot_date=snapshot_date,
        previous_date=insight.previous_date,
        title=title,
        markdown=markdown,
        selected_property_id=selected.property_id,
        candidates=candidates,
        headline_kind=insight.headline_kind,
        selected_property_name=selected.name,
        char_count=count_article_chars(markdown),
        prefs_summary=prefs_summary,
    )


def note_draft_to_dict(draft: NoteDraft) -> dict[str, Any]:
    dated_md = dated_note_md_name(draft.snapshot_date) if draft.snapshot_date else ""
    dated_json = dated_note_json_name(draft.snapshot_date) if draft.snapshot_date else ""
    return {
        "schema_version": NOTE_SCHEMA_VERSION,
        "snapshot_date": draft.snapshot_date,
        "previous_date": draft.previous_date,
        "title": draft.title,
        "markdown": draft.markdown,
        "selected_property_id": draft.selected_property_id,
        "selected_property_name": draft.selected_property_name,
        "char_count": draft.char_count or count_article_chars(draft.markdown),
        "copy_md_path": COPY_MD_PATH,
        "copy_json_path": COPY_JSON_PATH,
        "dated_md_path": f"data/published/{dated_md}" if dated_md else "",
        "dated_json_path": f"data/published/{dated_json}" if dated_json else "",
        "author_placeholder": AUTHOR_PLACEHOLDER,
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
        "highlight_source": "your_highlights",
        "prefs_summary": draft.prefs_summary,
    }


def write_note_files(
    publish_dir: Path,
    current: dict[str, Any],
    previous: dict[str, Any] | None,
    *,
    fetch_details: bool = True,
    fetch: FetchFunc | None = None,
) -> tuple[Path, Path]:
    draft = build_note_draft(
        current,
        previous,
        publish_dir=publish_dir,
        fetch_details=fetch_details,
        fetch=fetch,
    )
    payload = note_draft_to_dict(draft)
    json_path = publish_dir / NOTE_JSON_NAME
    md_path = publish_dir / NOTE_MD_NAME
    json_text = json.dumps(payload, ensure_ascii=False, indent=2)
    json_path.write_text(json_text, encoding="utf-8")
    md_path.write_text(draft.markdown, encoding="utf-8")
    snapshot_date = draft.snapshot_date
    if snapshot_date:
        (publish_dir / dated_note_json_name(snapshot_date)).write_text(
            json_text, encoding="utf-8"
        )
        (publish_dir / dated_note_md_name(snapshot_date)).write_text(
            draft.markdown, encoding="utf-8"
        )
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
    markdown = str(raw.get("markdown") or "")
    return NoteDraft(
        snapshot_date=str(raw.get("snapshot_date") or ""),
        previous_date=raw.get("previous_date"),
        title=str(raw.get("title") or ""),
        markdown=markdown,
        selected_property_id=str(raw.get("selected_property_id") or ""),
        candidates=candidates,
        headline_kind=str(raw.get("headline_kind") or ""),
        selected_property_name=str(raw.get("selected_property_name") or ""),
        char_count=int(raw.get("char_count") or count_article_chars(markdown)),
        prefs_summary=str(raw.get("prefs_summary") or ""),
    )


def rebuild_note_from_publish_dir(
    publish_dir: Path,
    *,
    property_id: str | None = None,
    context: DropContext | None = None,
    fetch_details: bool = False,
    fetch: FetchFunc | None = None,
    prefs: BuyerPrefs | None = None,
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
        fetch_details=fetch_details,
        fetch=fetch,
        prefs=prefs,
    )
