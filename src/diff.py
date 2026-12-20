"""Daily snapshot diff helpers."""

from __future__ import annotations

from dataclasses import dataclass, field

from src.db import ListingRow
from src.dedupe import fingerprint_key
from src.listing_fields import parse_station_name, parse_walk_minutes
from src.scraper.suumo import listing_key

# One-day asking-price moves this large are typos in practice
# (e.g. 27億5000万円 -> 2億7500万円), so they are kept out of drop statistics.
SUSPECT_CHANGE_PCT = 30.0


@dataclass(frozen=True)
class PriceChange:
    property_id: str
    name: str
    old_price_man: int | None
    new_price_man: int | None
    delta_man: int | None
    url: str
    address: str
    station: str
    station_name: str = ""
    walk_minutes: int | None = None
    area_sqm: float | None = None
    layout: str = ""
    floor: str = ""
    ward_name: str = ""
    built_year: str = ""
    relisted: bool = False


@dataclass(frozen=True)
class DiffResult:
    price_drops: list[PriceChange]
    price_rises: list[PriceChange]
    new_listings: list[ListingRow]
    removed_listings: list[ListingRow]
    unchanged_count: int
    suspect_changes: list[PriceChange] = field(default_factory=list)
    relisted_count: int = 0

    @property
    def matched_count(self) -> int:
        return (
            self.unchanged_count
            + len(self.price_drops)
            + len(self.price_rises)
            + len(self.suspect_changes)
        )

    @property
    def drop_count(self) -> int:
        return len(self.price_drops)

    @property
    def rise_count(self) -> int:
        return len(self.price_rises)

    @property
    def new_count(self) -> int:
        return len(self.new_listings)

    @property
    def removed_count(self) -> int:
        return len(self.removed_listings)


@dataclass(frozen=True)
class ListingMatch:
    """Listings paired across two snapshots; relisted marks a SUUMO ID change."""

    pairs: list[tuple[ListingRow, ListingRow, bool]]
    new_listings: list[ListingRow]
    removed_listings: list[ListingRow]

    @property
    def relisted_count(self) -> int:
        return sum(1 for _prev, _curr, relisted in self.pairs if relisted)


def match_listings(previous: list[ListingRow], current: list[ListingRow]) -> ListingMatch:
    """Pair snapshots by SUUMO ID first, then by the cross-agency fingerprint.

    Dedupe keeps the cheapest agency's URL, so the SUUMO ID changes whenever another
    agency becomes the kept one. An ID-only match reports that unit as removed and new.
    """
    prev_by_key = {listing_key(item.url, item.property_id): item for item in previous}
    curr_by_key = {listing_key(item.url, item.property_id): item for item in current}
    pairs: list[tuple[ListingRow, ListingRow, bool]] = []
    unmatched_current: list[ListingRow] = []
    for key, curr in curr_by_key.items():
        prev = prev_by_key.pop(key, None)
        if prev is None:
            unmatched_current.append(curr)
        else:
            pairs.append((prev, curr, False))

    prev_key_by_fingerprint: dict[str, str] = {}
    for key, prev in prev_by_key.items():
        fingerprint = fingerprint_key(prev.property_id)
        if fingerprint:
            prev_key_by_fingerprint.setdefault(fingerprint, key)
    new_listings: list[ListingRow] = []
    for curr in unmatched_current:
        fingerprint = fingerprint_key(curr.property_id)
        prev_key = prev_key_by_fingerprint.pop(fingerprint, None) if fingerprint else None
        if prev_key is None:
            new_listings.append(curr)
            continue
        pairs.append((prev_by_key.pop(prev_key), curr, True))

    return ListingMatch(
        pairs=pairs,
        new_listings=new_listings,
        removed_listings=list(prev_by_key.values()),
    )


def price_change_pct(old: int | None, new: int | None) -> float | None:
    if old is None or old <= 0 or new is None:
        return None
    return (new - old) / old * 100


def is_suspect_change(old: int | None, new: int | None) -> bool:
    pct = price_change_pct(old, new)
    return pct is not None and abs(pct) >= SUSPECT_CHANGE_PCT


def _delta(old: int | None, new: int | None) -> int | None:
    if old is None or new is None:
        return None
    return new - old


def _to_change(
    prev: ListingRow,
    curr: ListingRow,
    delta: int | None,
    *,
    ward_name: str = "",
    relisted: bool = False,
) -> PriceChange:
    walk = curr.walk_minutes
    if walk is None:
        walk = parse_walk_minutes(curr.station)
    return PriceChange(
        property_id=curr.property_id,
        name=curr.name,
        old_price_man=prev.price_man,
        new_price_man=curr.price_man,
        delta_man=delta,
        url=curr.url,
        address=curr.address,
        station=curr.station,
        station_name=parse_station_name(curr.station),
        walk_minutes=walk,
        area_sqm=curr.area_sqm,
        layout=curr.layout,
        floor=curr.floor or "",
        ward_name=ward_name,
        built_year=curr.built_year or "",
        relisted=relisted,
    )


def compare_listings(
    previous: list[ListingRow],
    current: list[ListingRow],
    *,
    ward_name: str = "",
) -> DiffResult:
    matched = match_listings(previous, current)
    drops: list[PriceChange] = []
    rises: list[PriceChange] = []
    suspects: list[PriceChange] = []
    unchanged = 0

    for prev, curr, relisted in matched.pairs:
        delta = _delta(prev.price_man, curr.price_man)
        if not delta:
            unchanged += 1
            continue
        change = _to_change(prev, curr, delta, ward_name=ward_name, relisted=relisted)
        if is_suspect_change(prev.price_man, curr.price_man):
            suspects.append(change)
        elif delta < 0:
            drops.append(change)
        else:
            rises.append(change)

    drops.sort(key=lambda item: (item.delta_man if item.delta_man is not None else 0, item.name))
    rises.sort(
        key=lambda item: (
            -(item.delta_man if item.delta_man is not None else 0),
            item.name,
        )
    )
    suspects.sort(key=lambda item: item.name)
    new_listings = sorted(matched.new_listings, key=lambda item: item.name)
    removed_listings = sorted(matched.removed_listings, key=lambda item: item.name)

    return DiffResult(
        price_drops=drops,
        price_rises=rises,
        new_listings=new_listings,
        removed_listings=removed_listings,
        unchanged_count=unchanged,
        suspect_changes=suspects,
        relisted_count=matched.relisted_count,
    )


def average_price(listings: list[ListingRow]) -> float | None:
    prices = [item.price_man for item in listings if item.price_man is not None]
    if not prices:
        return None
    return sum(prices) / len(prices)


def format_man(value: int | None) -> str:
    if value is None:
        return "-"
    if value >= 10000:
        oku = value // 10000
        man = value % 10000
        if man == 0:
            return f"{oku}億円"
        return f"{oku}億{man}万円"
    return f"{value}万円"


HIGHLIGHT_RATE_DECIMALS = 1


def drop_rate_pct(change: PriceChange) -> float | None:
    """Return the old→new drop as a percent of the old price.

    Price rises, missing prices, and a zero/negative old price are excluded
    so ranking never divides by zero or treats an increase as a highlight.
    """
    old = change.old_price_man
    new = change.new_price_man
    if old is None or old <= 0 or new is None:
        return None
    delta = change.delta_man if change.delta_man is not None else new - old
    if delta >= 0:
        return None
    return (-delta / old) * 100


def select_highlight_drops(
    drops: list[PriceChange],
    limit: int,
) -> list[PriceChange]:
    """Pick notable drops by rate, then by amount, then by name."""
    eligible = [item for item in drops if drop_rate_pct(item) is not None]
    eligible.sort(key=_highlight_sort_key)
    return eligible[:limit]


def format_drop_rate(pct: float | None) -> str:
    if pct is None:
        return "-"
    return f"△{pct:.{HIGHLIGHT_RATE_DECIMALS}f}%"


def format_highlight_change(change: PriceChange) -> str:
    return format_drop_highlight_text(
        old_price_man=change.old_price_man,
        new_price_man=change.new_price_man,
        delta_man=change.delta_man,
        drop_pct=drop_rate_pct(change),
    )


def format_drop_highlight_text(
    *,
    old_price_man: int | None,
    new_price_man: int | None,
    delta_man: int | None,
    drop_pct: float | None,
) -> str:
    price_span = f"{format_man(old_price_man)}→{format_man(new_price_man)}"
    amount = _signed_delta_man(delta_man)
    if drop_pct is None:
        return f"{price_span}（{amount}）"
    return f"{price_span}（△{drop_pct:.{HIGHLIGHT_RATE_DECIMALS}f}% / {amount}）"


def _highlight_sort_key(item: PriceChange) -> tuple[float, int, str]:
    rate = drop_rate_pct(item) or 0.0
    amount = item.delta_man if item.delta_man is not None else 0
    return (-rate, amount, item.name)


def _signed_delta_man(delta_man: int | None) -> str:
    if delta_man is None:
        return "-"
    if delta_man < 0:
        return f"-{format_man(-delta_man)}"
    if delta_man > 0:
        return f"+{format_man(delta_man)}"
    return format_man(0)
