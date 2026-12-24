"""Parse one SUUMO used-condo detail page into article facts."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup

from src.listing_fields import parse_floor_from_detail_html, parse_floor_text
from src.scraper.suumo import FetchFunc, default_fetch

logger = logging.getLogger(__name__)

YEN_MAN_PATTERN = re.compile(r"(\d+)\s*万\s*(\d+)\s*円")
YEN_PATTERN = re.compile(r"(\d[\d,]*)\s*円")
ORIENTATION_PATTERN = re.compile(r"(北東|北西|南東|南西|北|南|東|西)(?:向き)?")
FEATURE_ORIENTATION_PATTERN = re.compile(
    r"バルコニー\s*(北東|北西|南東|南西|北|南|東|西)向き"
)
EMPTY_VALUES = {"", "-", "－", "―", "なし"}


@dataclass(frozen=True)
class ListingDetail:
    """Facts taken from one SUUMO detail page. Missing fields stay empty."""

    url: str = ""
    orientation: str = ""
    feature_orientation: str = ""
    floor: str = ""
    structure: str = ""
    total_units: str = ""
    balcony_sqm: str = ""
    management_fee_yen: int | None = None
    repair_reserve_yen: int | None = None
    management_type: str = ""
    rights: str = ""
    deal_type: str = ""
    handover: str = ""
    reform: str = ""
    zoning: str = ""
    parking: str = ""
    feature_text: str = ""
    nearby: tuple[str, ...] = field(default_factory=tuple)
    fetched: bool = False

    @property
    def monthly_cost_yen(self) -> int | None:
        if self.management_fee_yen is None or self.repair_reserve_yen is None:
            return None
        return self.management_fee_yen + self.repair_reserve_yen

    @property
    def orientation_conflict(self) -> bool:
        overview = _orientation_token(self.orientation)
        feature = _orientation_token(self.feature_orientation)
        return bool(overview and feature and overview != feature)


def _orientation_token(text: str) -> str:
    match = ORIENTATION_PATTERN.search(text or "")
    if match is None:
        return ""
    return match.group(1)


def parse_yen_amount(text: str) -> int | None:
    raw = (text or "").replace(",", "").replace("，", "").replace(" ", "")
    if not raw or raw in EMPTY_VALUES:
        return None
    man = YEN_MAN_PATTERN.search(raw)
    if man:
        return int(man.group(1)) * 10000 + int(man.group(2))
    yen = YEN_PATTERN.search(raw)
    if yen:
        return int(yen.group(1))
    man_only = re.search(r"(\d+)\s*万", raw)
    if man_only:
        return int(man_only.group(1)) * 10000
    return None


def _clean_cell(text: str) -> str:
    return " ".join((text or "").split())


def _table_map(soup: BeautifulSoup) -> dict[str, str]:
    values: dict[str, str] = {}
    for th in soup.select("th"):
        label = _clean_cell(th.get_text(" ", strip=True)).replace("ヒント", "").strip()
        if not label:
            continue
        td = th.find_next("td")
        if td is None:
            continue
        value = _clean_cell(td.get_text(" ", strip=True))
        if value in EMPTY_VALUES:
            continue
        values.setdefault(label, value)
    return values


def _first_value(table: dict[str, str], *labels: str) -> str:
    for label in labels:
        for key, value in table.items():
            if label in key:
                return value
    return ""


def _management_type(fee_text: str) -> str:
    match = re.search(r"（([^）]+)）", fee_text or "")
    if match:
        return match.group(1)
    return ""


def _nearby_lines(soup: BeautifulSoup) -> tuple[str, ...]:
    lines: list[str] = []
    for item in soup.select("li"):
        text = _clean_cell(item.get_text(" ", strip=True))
        facility = any(
            token in text
            for token in ("スーパー", "コンビニ", "小学校", "中学校", "学校", "病院", "公園", "ドラッグ")
        )
        if facility and "徒歩" in text and ("ｍ" in text or "m" in text or "分" in text):
            if text not in lines:
                lines.append(text)
        if len(lines) >= 6:
            break
    return tuple(lines)


def _deal_type(table: dict[str, str], feature_text: str) -> str:
    from_table = _first_value(table, "取引態様")
    if from_table:
        return from_table
    match = re.search(r"取引態様[:：]\s*[＜<]?([^＞>\s]+)", feature_text or "")
    if match:
        return match.group(1)
    return ""


def parse_listing_detail_html(html: str, *, url: str = "") -> ListingDetail:
    soup = BeautifulSoup(html or "", "lxml")
    table = _table_map(soup)
    feature_text = _clean_cell(soup.get_text(" ", strip=True))
    feature_orientation = ""
    feature_match = FEATURE_ORIENTATION_PATTERN.search(feature_text)
    if feature_match:
        feature_orientation = feature_match.group(1)
    fee_text = _first_value(table, "管理費")
    floor = parse_floor_from_detail_html(html) or parse_floor_text(
        _first_value(table, "所在階")
    )
    structure = ""
    floor_structure = _first_value(table, "所在階/構造・階建", "構造・階建て", "構造・階建")
    if "/" in floor_structure:
        structure = floor_structure.split("/", 1)[1].strip()
    elif floor_structure and "階建" in floor_structure:
        structure = floor_structure
    balcony = _first_value(table, "その他面積")
    balcony_match = re.search(r"([0-9.]+)\s*m", balcony)
    return ListingDetail(
        url=url,
        orientation=_first_value(table, "向き"),
        feature_orientation=feature_orientation,
        floor=floor,
        structure=structure,
        total_units=_first_value(table, "総戸数"),
        balcony_sqm=balcony_match.group(1) if balcony_match else "",
        management_fee_yen=parse_yen_amount(fee_text),
        repair_reserve_yen=parse_yen_amount(_first_value(table, "修繕積立金")),
        management_type=_management_type(fee_text),
        rights=_first_value(table, "敷地の権利形態"),
        deal_type=_deal_type(table, feature_text),
        handover=_first_value(table, "引渡可能時期"),
        reform=_first_value(table, "リフォーム"),
        zoning=_first_value(table, "用途地域"),
        parking=_first_value(table, "駐車場"),
        feature_text=feature_text[:2000],
        nearby=_nearby_lines(soup),
        fetched=True,
    )


def fetch_listing_detail(
    url: str,
    *,
    fetch: FetchFunc | None = None,
) -> ListingDetail:
    target = (url or "").strip()
    if not target:
        return ListingDetail()
    fetcher = fetch or default_fetch
    try:
        html = fetcher(target)
    except Exception as exc:  # noqa: BLE001 - daily draft must continue without the page
        logger.warning("listing detail fetch failed url=%s err=%s", target, exc)
        return ListingDetail(url=target)
    if not html:
        return ListingDetail(url=target)
    return parse_listing_detail_html(html, url=target)
