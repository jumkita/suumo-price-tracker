"""Buyer search prefs so highlights are not just citywide extremes."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.diff import PriceChange, select_highlight_drops
from src.listing_display import built_age_years, parse_built_year, ward_label
from src.wards import TOKYO_23_WARDS, TOKYO_CITIES, AreaKind

BUYER_PREFS_NAME = "buyer_prefs.json"

LAYOUT_CHOICES: tuple[str, ...] = (
    "1K",
    "1DK",
    "1LDK",
    "2DK",
    "2LDK",
    "3LDK",
    "4LDK+",
)
BUILT_AGE_CHOICES: tuple[int, ...] = (10, 15, 20, 25, 30, 40)
MIN_BUILT_YEAR_CHOICES: tuple[int, ...] = (1990, 1995, 2000, 2005, 2010, 2015, 2020)
MIN_AREA_CHOICES: tuple[int, ...] = (40, 50, 55, 60, 70, 80)
MAX_WALK_CHOICES: tuple[int, ...] = (5, 10, 15, 20)
LAYOUT_TOKEN_PATTERN = re.compile(r"(\d+)(S?L?D?K)", re.IGNORECASE)


@dataclass(frozen=True)
class BuyerPrefs:
    wards: tuple[str, ...] = ()
    price_min_man: int | None = None
    price_max_man: int | None = None
    max_built_age: int | None = None
    min_built_year: int | None = None
    min_area_sqm: float | None = None
    max_walk_minutes: int | None = None
    layouts: tuple[str, ...] = ()

    def is_empty(self) -> bool:
        return not (
            self.wards
            or self.price_min_man is not None
            or self.price_max_man is not None
            or self.max_built_age is not None
            or self.min_built_year is not None
            or self.min_area_sqm is not None
            or self.max_walk_minutes is not None
            or self.layouts
        )

    def normalized(self) -> BuyerPrefs:
        low = self.price_min_man
        high = self.price_max_man
        if low is not None and high is not None and low > high:
            low, high = high, low
        wards = tuple(dict.fromkeys(item for item in self.wards if item and item != "-"))
        layouts = tuple(dict.fromkeys(item for item in self.layouts if item))
        return BuyerPrefs(
            wards=wards,
            price_min_man=low,
            price_max_man=high,
            max_built_age=self.max_built_age,
            min_built_year=self.min_built_year,
            min_area_sqm=self.min_area_sqm,
            max_walk_minutes=self.max_walk_minutes,
            layouts=layouts,
        )


def area_pref_choices() -> tuple[tuple[str, AreaKind], ...]:
    wards = tuple((name, "ward") for name, _code in TOKYO_23_WARDS)
    cities = tuple((name, "city") for name, _code in TOKYO_CITIES)
    return wards + cities


def parse_layout_token(text: str) -> tuple[int, str] | None:
    match = LAYOUT_TOKEN_PATTERN.search((text or "").upper().replace(" ", ""))
    if match is None:
        return None
    kind = match.group(2).upper().replace("S", "")
    return int(match.group(1)), kind


def layout_matches(listing_layout: str, wanted: tuple[str, ...]) -> bool:
    if not wanted:
        return True
    got = parse_layout_token(listing_layout)
    if got is None:
        return False
    rooms, kind = got
    for raw in wanted:
        plus = raw.endswith("+")
        token = raw[:-1] if plus else raw
        need = parse_layout_token(token)
        if need is None:
            continue
        need_rooms, need_kind = need
        if plus:
            if rooms >= need_rooms and need_kind in kind:
                return True
            continue
        if rooms == need_rooms and kind == need_kind:
            return True
    return False


def drop_matches_prefs(
    change: PriceChange,
    prefs: BuyerPrefs,
    snapshot_date: str,
) -> bool:
    prefs = prefs.normalized()
    if prefs.is_empty():
        return True
    ward = ward_label(change.ward_name)
    if prefs.wards and ward not in prefs.wards:
        return False
    price = change.new_price_man
    if prefs.price_min_man is not None and (price is None or price < prefs.price_min_man):
        return False
    if prefs.price_max_man is not None and (price is None or price > prefs.price_max_man):
        return False
    if prefs.max_built_age is not None:
        age = built_age_years(change.built_year, snapshot_date)
        if age is None or age > prefs.max_built_age:
            return False
    if prefs.min_built_year is not None:
        year = parse_built_year(change.built_year)
        if year is None or year < prefs.min_built_year:
            return False
    if prefs.min_area_sqm is not None:
        if change.area_sqm is None or change.area_sqm < prefs.min_area_sqm:
            return False
    if prefs.max_walk_minutes is not None:
        if change.walk_minutes is None or change.walk_minutes > prefs.max_walk_minutes:
            return False
    if prefs.layouts and not layout_matches(change.layout, prefs.layouts):
        return False
    return True


def filter_drops_by_prefs(
    drops: list[PriceChange],
    prefs: BuyerPrefs,
    snapshot_date: str,
) -> list[PriceChange]:
    prefs = prefs.normalized()
    if prefs.is_empty():
        return list(drops)
    return [item for item in drops if drop_matches_prefs(item, prefs, snapshot_date)]


def select_pref_highlights(
    drops: list[PriceChange],
    limit: int,
    prefs: BuyerPrefs,
    snapshot_date: str,
) -> list[PriceChange]:
    return select_highlight_drops(
        filter_drops_by_prefs(drops, prefs, snapshot_date),
        limit,
    )


def _optional_int(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_float(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _string_tuple(value: object) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(str(item) for item in value if item)


def buyer_prefs_from_mapping(raw: dict[str, Any] | None) -> BuyerPrefs:
    if not isinstance(raw, dict):
        return BuyerPrefs()
    price_min = raw.get("price_min_man", raw.get("priceMin"))
    price_max = raw.get("price_max_man", raw.get("priceMax"))
    max_age = raw.get("max_built_age", raw.get("maxAge"))
    min_year = raw.get("min_built_year", raw.get("minBuiltYear"))
    min_area = raw.get("min_area_sqm", raw.get("minArea"))
    max_walk = raw.get("max_walk_minutes", raw.get("maxWalk"))
    return BuyerPrefs(
        wards=_string_tuple(raw.get("wards")),
        price_min_man=_optional_int(price_min),
        price_max_man=_optional_int(price_max),
        max_built_age=_optional_int(max_age),
        min_built_year=_optional_int(min_year),
        min_area_sqm=_optional_float(min_area),
        max_walk_minutes=_optional_int(max_walk),
        layouts=_string_tuple(raw.get("layouts")),
    ).normalized()


def buyer_prefs_to_mapping(prefs: BuyerPrefs) -> dict[str, Any]:
    prefs = prefs.normalized()
    min_area = prefs.min_area_sqm
    area_value: int | float | None
    if min_area is None:
        area_value = None
    elif float(min_area).is_integer():
        area_value = int(min_area)
    else:
        area_value = min_area
    return {
        "wards": list(prefs.wards),
        "price_min_man": prefs.price_min_man,
        "price_max_man": prefs.price_max_man,
        "max_built_age": prefs.max_built_age,
        "min_built_year": prefs.min_built_year,
        "min_area_sqm": area_value,
        "max_walk_minutes": prefs.max_walk_minutes,
        "layouts": list(prefs.layouts),
    }


def load_buyer_prefs(path: Path) -> BuyerPrefs:
    if not path.exists():
        return BuyerPrefs()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return BuyerPrefs()
    if not isinstance(raw, dict):
        return BuyerPrefs()
    return buyer_prefs_from_mapping(raw)


def save_buyer_prefs(path: Path, prefs: BuyerPrefs) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(buyer_prefs_to_mapping(prefs), ensure_ascii=False, indent=2) + "\n"
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == text:
                return
        except (OSError, UnicodeError):
            pass
    path.write_text(text, encoding="utf-8")


def format_buyer_prefs(prefs: BuyerPrefs) -> str:
    prefs = prefs.normalized()
    if prefs.is_empty():
        return "条件なし（全市況）"
    parts: list[str] = []
    if prefs.wards:
        parts.append(
            "・".join(prefs.wards) if len(prefs.wards) <= 3 else f"{len(prefs.wards)}エリア"
        )
    if prefs.price_min_man is not None or prefs.price_max_man is not None:
        low = str(prefs.price_min_man) if prefs.price_min_man is not None else "下限なし"
        high = str(prefs.price_max_man) if prefs.price_max_man is not None else "上限なし"
        parts.append(f"{low}〜{high}万円")
    if prefs.min_built_year is not None:
        parts.append(f"{prefs.min_built_year}年以降")
    if prefs.max_built_age is not None:
        parts.append(f"築{prefs.max_built_age}年以内")
    if prefs.min_area_sqm is not None:
        area = (
            str(int(prefs.min_area_sqm))
            if float(prefs.min_area_sqm).is_integer()
            else str(prefs.min_area_sqm)
        )
        parts.append(f"{area}m2以上")
    if prefs.max_walk_minutes is not None:
        parts.append(f"徒歩{prefs.max_walk_minutes}分以内")
    if prefs.layouts:
        parts.append("・".join(prefs.layouts))
    return " ／ ".join(parts)
