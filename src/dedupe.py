"""Collapse multi-agency duplicate listings into one cheapest unit."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import defaultdict
from dataclasses import replace
from functools import lru_cache
from typing import Any, TypeVar

from src.db import ListingRow
from src.scraper.suumo import Listing, listing_key

FINGERPRINT_PREFIX = "fp_"
# Bounded so a long-running dashboard cannot grow the cache without limit; a few days of
# Tokyo listings fit comfortably.
FINGERPRINT_CACHE_SIZE = 65536
RowT = TypeVar("RowT", Listing, ListingRow)

# Marketing / agency noise often appended to titles
_NOISE_PATTERNS = (
    re.compile(r"[【\[（(][^】\]）)]*[】\]）)]"),
    re.compile(r"(仲介手数料無料|リノベ|フルリノベ|リフォーム済|即入居可)"),
)
# Agencies write the same building down to the lot number, the chome, or only the town,
# so only the town part identifies the building reliably.
_KANJI_CHOME = re.compile(r"[一二三四五六七八九十]+丁目.*$")
_FIRST_DIGIT = re.compile(r"\d.*$")
# "3LDK+S（納戸）" and "3SLDK" are the same plan as "3LDK"; agencies differ on whether
# they mention the storage room.
_LAYOUT_CORE = re.compile(r"(\d+)\s*S?\s*(L?D?K|R)")


def normalize_text(value: str) -> str:
    text = unicodedata.normalize("NFKC", value or "")
    text = text.lower()
    for pattern in _NOISE_PATTERNS:
        text = pattern.sub("", text)
    text = re.sub(r"[\s\u3000・･./／\-ー_]+", "", text)
    return text.strip()


def town_level_address(address: str) -> str:
    text = unicodedata.normalize("NFKC", address or "")
    text = _KANJI_CHOME.sub("", text)
    text = _FIRST_DIGIT.sub("", text)
    return normalize_text(text)


def layout_core(layout: str) -> str:
    match = _LAYOUT_CORE.search(unicodedata.normalize("NFKC", layout or "").upper())
    if match is None:
        return normalize_text(layout)
    return f"{match.group(1)}{match.group(2)}".lower()


@lru_cache(maxsize=FINGERPRINT_CACHE_SIZE)
def fingerprint_from_fields(
    name: str,
    address: str,
    layout: str,
    area_sqm: float | None,
) -> str:
    area_key = f"{round(area_sqm, 1):.1f}" if area_sqm is not None else ""
    payload = "|".join(
        [
            normalize_text(name),
            town_level_address(address),
            layout_core(layout),
            area_key,
        ]
    )
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]
    return f"{FINGERPRINT_PREFIX}{digest}"


def property_fingerprint(listing: Listing | ListingRow) -> str:
    """Stable identity across agencies for the same physical unit."""
    return fingerprint_from_fields(
        listing.name, listing.address, listing.layout, listing.area_sqm
    )


def fingerprint_key(property_id: str) -> str:
    """Return property_id when it is a cross-agency fingerprint, else an empty string."""
    text = (property_id or "").strip()
    return text if text.startswith(FINGERPRINT_PREFIX) else ""


def _price_sort_key(price_man: int | None, url: str, property_id: str) -> tuple[int, int, str]:
    # Prefer known prices; among them, cheapest first. Equal prices keep the same
    # agency every day; search-result order would otherwise flip the kept SUUMO ID.
    agency_key = listing_key(url, property_id)
    if price_man is None:
        return (1, 10**12, agency_key)
    return (0, price_man, agency_key)


def collapse_to_cheapest(listings: list[RowT]) -> list[RowT]:
    """Keep one row per physical property, using the lowest asking price."""
    groups: dict[str, list[RowT]] = defaultdict(list)
    for listing in listings:
        groups[property_fingerprint(listing)].append(listing)

    collapsed = [
        replace(
            min(group, key=lambda item: _price_sort_key(item.price_man, item.url, item.property_id)),
            property_id=fingerprint,
        )
        for fingerprint, group in groups.items()
    ]
    collapsed.sort(key=lambda item: (item.name, item.property_id))
    return collapsed


def _dict_fingerprint(item: dict[str, Any]) -> str:
    return fingerprint_from_fields(
        str(item.get("name") or ""),
        str(item.get("address") or ""),
        str(item.get("layout") or ""),
        item.get("area_sqm"),
    )


def _dict_sort_key(item: dict[str, Any]) -> tuple[int, int, str]:
    price = item.get("price_man")
    return _price_sort_key(
        None if price is None else int(price),
        str(item.get("url") or ""),
        str(item.get("property_id") or ""),
    )


def collapse_listing_dicts(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        groups[_dict_fingerprint(item)].append(item)
    collapsed = [
        {**min(group, key=_dict_sort_key), "property_id": fingerprint}
        for fingerprint, group in groups.items()
    ]
    collapsed.sort(key=lambda item: (str(item.get("name") or ""), item["property_id"]))
    return collapsed


def collapse_payload_duplicates(payload: dict[str, Any]) -> dict[str, Any]:
    """Collapse a published snapshot again with the current fingerprint rule.

    Archived days were collapsed at scrape time with whatever rule was current then;
    collapsing every day the same way keeps day-to-day comparisons consistent.
    """
    configs = []
    total = 0
    for block in payload.get("configs") or []:
        listings = collapse_listing_dicts(list(block.get("listings") or []))
        total += len(listings)
        configs.append({**block, "listings": listings, "listing_count": len(listings)})
    return {**payload, "configs": configs, "listing_count": total}
