"""SUUMO search-result scraper for new condominiums."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass

from bs4 import BeautifulSoup
from bs4.element import Tag

from src.listing_fields import parse_walk_minutes
from src.scraper.suumo import (
    DEFAULT_MAX_PAGES,
    DEFAULT_REQUEST_INTERVAL_SEC,
    FetchFunc,
    absolute_url,
    build_page_url,
    default_fetch,
    extract_property_id,
    parse_area_sqm,
    parse_price_man,
)
from src.wards import TOKYO_23_WARDS, TOKYO_CITIES, build_ward_search_url

logger = logging.getLogger(__name__)

NEW_CONDO_BS = "010"
USED_CONDO_BS = "011"
_UNPRICED_MARKERS = ("未定", "万円台", "～", "〜", "~")


@dataclass(frozen=True)
class NewCondoListing:
    listing_id: str
    property_id: str
    name: str
    address: str
    price_man: int
    area_sqm: float
    layout: str
    station: str
    url: str
    walk_minutes: int | None
    unit_type: str


def build_new_condo_search_url(ward_code: str) -> str:
    return build_ward_search_url(ward_code).replace(f"bs={USED_CONDO_BS}", f"bs={NEW_CONDO_BS}")


def parse_single_price_man(text: str) -> int | None:
    """Keep only a single asking price. Ranges, 未定, and 万円台 are not unit prices."""
    cleaned = " ".join((text or "").split())
    if not cleaned or any(marker in cleaned for marker in _UNPRICED_MARKERS):
        return None
    return parse_price_man(cleaned)


def parse_new_area_sqm(text: str) -> float | None:
    """Read ㎡ from cassette text. SUUMO writes the unit as m<sup>2</sup>."""
    cleaned = (text or "").replace(",", "").replace("㎡", "m2").replace("m²", "m2")
    cleaned = re.sub(r"m\s*2", "m2", cleaned, flags=re.IGNORECASE)
    return parse_area_sqm(cleaned)


def _text(node: Tag | None) -> str:
    if node is None:
        return ""
    return " ".join(node.get_text(" ", strip=True).split())


def _basic_map(unit: Tag) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for item in unit.select(".cassette_basic-item"):
        title = _text(item.select_one(".cassette_basic-title"))
        value = _text(item.select_one(".cassette_basic-value"))
        if title and value:
            mapping[title] = value
    return mapping


def _layout_and_area(text: str) -> tuple[str, float | None]:
    cleaned = " ".join((text or "").replace("／", "/").split())
    area = parse_new_area_sqm(cleaned)
    layout = cleaned.split("/", 1)[0].strip() if cleaned else ""
    return layout, area


def _append_listing(
    listings: list[NewCondoListing],
    seen: set[str],
    *,
    property_id: str,
    name: str,
    address: str,
    station: str,
    url: str,
    price_text: str,
    layout_text: str,
    unit_type: str,
) -> None:
    price_man = parse_single_price_man(price_text)
    layout, area_sqm = _layout_and_area(layout_text)
    if price_man is None or area_sqm is None:
        return
    listing_id = f"nc_{property_id}" if not unit_type else f"nc_{property_id}:{unit_type}"
    if listing_id in seen:
        return
    seen.add(listing_id)
    listings.append(
        NewCondoListing(
            listing_id=listing_id,
            property_id=property_id,
            name=name,
            address=address,
            price_man=price_man,
            area_sqm=area_sqm,
            layout=layout,
            station=station,
            url=url,
            walk_minutes=parse_walk_minutes(station),
            unit_type=unit_type,
        )
    )


def parse_new_listing_unit(unit: Tag, *, ward_name: str = "") -> list[NewCondoListing]:
    title = unit.select_one("a.cassette_header-title") or unit.select_one("h2 a")
    if title is None:
        return []
    href = title.get("href") or ""
    if not isinstance(href, str) or "/ms/shinchiku/" not in href:
        return []
    property_id = extract_property_id(href)
    if not property_id:
        return []
    mapping = _basic_map(unit)
    address = mapping.get("所在地") or mapping.get("住所") or ""
    if ward_name and ward_name not in address:
        return []
    name = _text(title) or f"物件{property_id}"
    station = mapping.get("交通") or ""
    url = absolute_url(href)
    listings: list[NewCondoListing] = []
    seen: set[str] = set()
    types = unit.select("li.cassette_plantable-list_item")
    if types:
        for item in types:
            _append_listing(
                listings,
                seen,
                property_id=property_id,
                name=name,
                address=address,
                station=station,
                url=url,
                price_text=_text(item.select_one(".cassette_plantable-price")),
                layout_text=_text(item.select_one(".cassette_plantable-layout")),
                unit_type=_text(item.select_one(".cassette_plantable-type")).removeprefix("タイプ："),
            )
        return listings
    price_text = _text(unit.select_one(".cassette_price-accent"))
    layout_text = _text(unit.select_one(".cassette_price-description"))
    _append_listing(
        listings,
        seen,
        property_id=property_id,
        name=name,
        address=address,
        station=station,
        url=url,
        price_text=price_text,
        layout_text=layout_text,
        unit_type="",
    )
    return listings


def parse_new_search_html(html: str, *, ward_name: str = "") -> list[NewCondoListing]:
    soup = BeautifulSoup(html, "lxml")
    listings: list[NewCondoListing] = []
    seen: set[str] = set()
    for unit in soup.select("div.cassette.property_unit"):
        for listing in parse_new_listing_unit(unit, ward_name=ward_name):
            if listing.listing_id in seen:
                continue
            seen.add(listing.listing_id)
            listings.append(listing)
    return listings


def scrape_new_search_results(
    search_url: str,
    *,
    ward_name: str = "",
    max_pages: int = DEFAULT_MAX_PAGES,
    request_interval_sec: float = DEFAULT_REQUEST_INTERVAL_SEC,
    fetch: FetchFunc | None = None,
) -> list[NewCondoListing]:
    if max_pages < 1:
        raise ValueError("max_pages must be >= 1")
    fetch_html = fetch or default_fetch
    listings: list[NewCondoListing] = []
    seen: set[str] = set()
    for page in range(1, max_pages + 1):
        page_url = build_page_url(search_url, page)
        logger.info("scraping new condos page=%s url=%s", page, page_url)
        html = fetch_html(page_url)
        soup = BeautifulSoup(html, "lxml")
        if not soup.select("div.cassette.property_unit"):
            logger.info("no new-condo cards on page=%s; stopping", page)
            break
        page_listings = parse_new_search_html(html, ward_name=ward_name)
        new_count = 0
        for listing in page_listings:
            if listing.listing_id in seen:
                continue
            seen.add(listing.listing_id)
            listings.append(listing)
            new_count += 1
        next_page = f"page={page + 1}"
        has_next = any(
            next_page in str(link.get("href") or "")
            for link in soup.select("a.sortbox_pagination-link")
        )
        if not has_next:
            break
        if page_listings and new_count == 0:
            break
        if page < max_pages:
            time.sleep(request_interval_sec)
    return listings


def all_new_condo_searches() -> list[tuple[str, str, str]]:
    """Return (ward label, area code, search URL) for the watched municipalities."""
    rows: list[tuple[str, str, str]] = []
    for name, code in (*TOKYO_23_WARDS, *TOKYO_CITIES):
        rows.append((name, code, build_new_condo_search_url(code)))
    return rows
