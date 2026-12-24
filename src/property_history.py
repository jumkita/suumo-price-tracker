"""Per-property price history across archived daily snapshots."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from src.dedupe import fingerprint_key
from src.diff import format_man, is_suspect_change
from src.history import load_dated_payloads
from src.listing_display import ward_label
from src.scraper.suumo import listing_key

__all__ = [
    "ListingTenure",
    "PricePoint",
    "PropertyHistories",
    "UnitLinker",
    "build_property_histories",
    "changed_histories",
    "format_cut_summary",
    "format_first_seen",
    "format_price_history",
    "format_tenure",
    "history_for_listing",
    "iter_linked_snapshots",
    "listing_key",
    "listing_tenure",
]


@dataclass(frozen=True)
class PricePoint:
    snapshot_date: str
    price_man: int | None
    name: str
    url: str
    ward_name: str


@dataclass(frozen=True)
class ListingTenure:
    """How long this tracker has seen a unit listed and how often it was cut."""

    first_seen: str
    observed_days: int
    since_tracking_start: bool
    cut_count: int
    total_change_pct: float | None
    has_suspect_jump: bool


class UnitLinker:
    """Give each physical unit one id across days.

    A listing keeps its unit while both its SUUMO ID and fingerprint are unchanged;
    otherwise the cross-agency fingerprint links it, so agency switches do not restart
    the history. A changed fingerprint means the unit the SUUMO ID was linked to was
    decided from different facts (the first snapshots carried agency catch copy instead
    of building names), so the fingerprint is tried before that old unit.
    """

    def __init__(self) -> None:
        self.unit_by_listing: dict[str, str] = {}
        self.unit_by_fingerprint: dict[str, str] = {}
        self._fingerprint_by_listing: dict[str, str] = {}
        self._units: set[str] = set()

    def link_day(self, day: str, fingerprints: dict[str, str]) -> dict[str, str]:
        """Map each listing key of one snapshot (key -> fingerprint) to a unit id."""
        assigned: dict[str, str] = {}
        claimed: set[str] = set()
        pending: list[str] = []
        for key, fingerprint in fingerprints.items():
            unit = self.unit_by_listing.get(key)
            unchanged = self._fingerprint_by_listing.get(key) == fingerprint
            if unit is not None and unit not in claimed and unchanged:
                assigned[key] = unit
                claimed.add(unit)
            else:
                pending.append(key)
        for key in pending:
            unit = self._pending_unit(key, fingerprints[key], claimed, day)
            assigned[key] = unit
            claimed.add(unit)
        for key, unit in assigned.items():
            self.unit_by_listing[key] = unit
            self._fingerprint_by_listing[key] = fingerprints[key]
            if fingerprints[key]:
                self.unit_by_fingerprint[fingerprints[key]] = unit
        return assigned

    def _pending_unit(self, key: str, fingerprint: str, claimed: set[str], day: str) -> str:
        candidates = (
            self.unit_by_fingerprint.get(fingerprint) if fingerprint else None,
            self.unit_by_listing.get(key),
        )
        for unit in candidates:
            if unit is not None and unit not in claimed:
                return unit
        return self._new_unit(key, day)

    def _new_unit(self, key: str, day: str) -> str:
        unit = key if key not in self._units else f"{key}@{day}"
        self._units.add(unit)
        return unit


@dataclass(frozen=True)
class PropertyHistories:
    """Price points per physical unit plus lookups from SUUMO ID or fingerprint."""

    by_unit: dict[str, list[PricePoint]] = field(default_factory=dict)
    unit_by_listing: dict[str, str] = field(default_factory=dict)
    unit_by_fingerprint: dict[str, str] = field(default_factory=dict)
    tracking_start_by_ward: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_listing_keys(cls, by_key: dict[str, list[PricePoint]]) -> PropertyHistories:
        return cls(by_unit=dict(by_key), unit_by_listing={key: key for key in by_key})

    def unit_id(self, url: str, property_id: str = "") -> str:
        key = listing_key(url, property_id)
        unit = self.unit_by_listing.get(key)
        if unit:
            return unit
        fingerprint = fingerprint_key(property_id)
        if fingerprint:
            return self.unit_by_fingerprint.get(fingerprint, key)
        return key

    def for_listing(self, url: str, property_id: str = "") -> list[PricePoint]:
        return self.by_unit.get(self.unit_id(url, property_id), [])

    def tenure_for_listing(
        self,
        url: str,
        property_id: str,
        *,
        ward_name: str,
        snapshot_date: str,
    ) -> ListingTenure | None:
        return listing_tenure(
            self.for_listing(url, property_id),
            snapshot_date,
            tracking_start=self.tracking_start_by_ward.get(ward_label(ward_name), ""),
        )


def _snapshot_fingerprints(payload: dict[str, Any]) -> dict[str, str]:
    fingerprints: dict[str, str] = {}
    for block in payload.get("configs") or []:
        for item in block.get("listings") or []:
            property_id = str(item.get("property_id") or "")
            key = listing_key(str(item.get("url") or ""), property_id)
            if key:
                fingerprints.setdefault(key, fingerprint_key(property_id))
    return fingerprints


def iter_linked_snapshots(
    payloads: list[dict[str, Any]],
    linker: UnitLinker | None = None,
) -> Iterator[tuple[dict[str, Any], dict[str, str]]]:
    """Yield each dated payload (oldest first) with its listing key -> unit id map."""
    active = linker or UnitLinker()
    for payload in payloads:
        day = str(payload.get("snapshot_date") or "")
        yield payload, active.link_day(day, _snapshot_fingerprints(payload))


def build_property_histories(
    publish_dir: Path | None = None,
    *,
    payloads: list[dict[str, Any]] | None = None,
) -> PropertyHistories:
    snapshots = payloads if payloads is not None else load_dated_payloads(publish_dir)
    linker = UnitLinker()
    points_by_unit: dict[str, list[PricePoint]] = defaultdict(list)
    tracking_start: dict[str, str] = {}
    for payload, units in iter_linked_snapshots(snapshots, linker):
        day = str(payload.get("snapshot_date") or "")
        if not day:
            continue
        for block in payload.get("configs") or []:
            ward_name = str(block.get("name") or "")
            listings = block.get("listings") or []
            if listings:
                tracking_start.setdefault(ward_label(ward_name), day)
            for item in listings:
                url = str(item.get("url") or "")
                unit = units.get(listing_key(url, str(item.get("property_id") or "")))
                if not unit:
                    continue
                points_by_unit[unit].append(
                    PricePoint(
                        snapshot_date=day,
                        price_man=item.get("price_man"),
                        name=str(item.get("name") or ""),
                        url=url,
                        ward_name=ward_name,
                    )
                )
    by_unit = {
        unit: _unique_days(sorted(points, key=lambda item: item.snapshot_date))
        for unit, points in points_by_unit.items()
    }
    return PropertyHistories(
        by_unit=by_unit,
        unit_by_listing=dict(linker.unit_by_listing),
        unit_by_fingerprint=dict(linker.unit_by_fingerprint),
        tracking_start_by_ward=tracking_start,
    )


def _unique_days(points: list[PricePoint]) -> list[PricePoint]:
    best: dict[str, PricePoint] = {}
    for point in points:
        current = best.get(point.snapshot_date)
        if current is None:
            best[point.snapshot_date] = point
            continue
        if _price_sort_key(point) < _price_sort_key(current):
            best[point.snapshot_date] = point
    return [best[day] for day in sorted(best)]


def _price_sort_key(point: PricePoint) -> tuple[int, int]:
    if point.price_man is None:
        return (1, 10**12)
    return (0, point.price_man)


def listing_tenure(
    points: list[PricePoint],
    snapshot_date: str,
    *,
    tracking_start: str = "",
) -> ListingTenure | None:
    """Summarize days on market and cuts up to snapshot_date.

    Suspected typos (one-day moves of SUSPECT_CHANGE_PCT or more) are not counted
    as cuts and are left out of the cumulative change.
    """
    seen = [point for point in points if point.snapshot_date <= snapshot_date]
    if not seen:
        return None
    try:
        observed_days = (
            date.fromisoformat(snapshot_date) - date.fromisoformat(seen[0].snapshot_date)
        ).days + 1
    except ValueError:
        return None
    cut_count = 0
    ratio = 1.0
    has_suspect = False
    previous_price: int | None = None
    for point in seen:
        price = point.price_man
        if price is None or price <= 0:
            continue
        if previous_price is not None and price != previous_price:
            if is_suspect_change(previous_price, price):
                has_suspect = True
            else:
                ratio *= price / previous_price
                if price < previous_price:
                    cut_count += 1
        previous_price = price
    first_seen = seen[0].snapshot_date
    return ListingTenure(
        first_seen=first_seen,
        observed_days=observed_days,
        since_tracking_start=bool(tracking_start) and first_seen <= tracking_start,
        cut_count=cut_count,
        total_change_pct=None if previous_price is None else (ratio - 1.0) * 100,
        has_suspect_jump=has_suspect,
    )


def format_tenure(tenure: ListingTenure | None) -> str:
    """Days this tracker has seen the unit; "以上" when it was listed before tracking began."""
    if tenure is None:
        return "-"
    suffix = "以上" if tenure.since_tracking_start else ""
    return f"{tenure.observed_days}日{suffix}"


def format_first_seen(tenure: ListingTenure | None) -> str:
    if tenure is None:
        return "-"
    return "監視開始前から" if tenure.since_tracking_start else tenure.first_seen


def format_cut_summary(tenure: ListingTenure | None) -> str:
    if tenure is None:
        return "-"
    if tenure.total_change_pct is None:
        return f"{tenure.cut_count}回"
    return f"{tenure.cut_count}回（初回比{tenure.total_change_pct:+.1f}%）"


def _price_change_pairs(
    pairs: list[tuple[str, int | None]],
) -> list[tuple[str, int | None]]:
    """Keep the first day, each price change, and the latest day."""
    kept: list[tuple[str, int | None]] = []
    for day, price in pairs:
        if not kept or price != kept[-1][1]:
            kept.append((day, price))
    if kept[-1] != pairs[-1]:
        kept.append(pairs[-1])
    return kept


def format_price_history(points: list[PricePoint] | list[tuple[str, int | None]]) -> str:
    if not points:
        return "-"
    pairs: list[tuple[str, int | None]] = []
    for item in points:
        if isinstance(item, tuple):
            pairs.append(item)
            continue
        snapshot_date = getattr(item, "snapshot_date", None)
        if snapshot_date is None:
            continue
        price_raw = getattr(item, "price_man", None)
        price_man = price_raw if isinstance(price_raw, int) else None
        pairs.append((str(snapshot_date), price_man))
    if not pairs:
        return "-"
    return " → ".join(f"{day} {format_man(price)}" for day, price in _price_change_pairs(pairs))


def changed_histories(
    histories: dict[str, list[PricePoint]],
) -> dict[str, list[PricePoint]]:
    changed: dict[str, list[PricePoint]] = {}
    for key, points in histories.items():
        prices = [p.price_man for p in points if p.price_man is not None]
        if len(points) >= 2 and len(set(prices)) >= 2:
            changed[key] = points
    return changed


def history_for_listing(
    histories: PropertyHistories,
    url: str,
    property_id: str = "",
) -> list[PricePoint]:
    return histories.for_listing(url, property_id)
