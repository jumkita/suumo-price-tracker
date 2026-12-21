"""Parse MLIT transaction-price CSVs and aggregate condominium tsubo prices."""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

from src.unit_price import mean_or_none, median_or_none, round_unit_price, tsubo_unit_price_man
from src.wards import TOKYO_23_WARDS, TOKYO_CITIES, classify_tokyo_area

TRANSACTION_PRICES_NAME = "transaction_unit_prices.json"
TRANSACTION_SOURCE_NOTE = "出典：国土交通省 不動産情報ライブラリ"
CONDO_KIND = "中古マンション等"
TRADE_CATEGORY = "不動産取引価格情報"
YEN_PER_MAN = 10000
WATCHED_WARDS = {name for name, _code in (*TOKYO_23_WARDS, *TOKYO_CITIES)}


def decode_transaction_csv(raw: bytes) -> str:
    for encoding in ("cp932", "utf-8-sig", "utf-8"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("transaction CSV encoding is not cp932 or UTF-8")


def _as_float(value: str) -> float | None:
    text = (value or "").replace(",", "").strip()
    if not text or "以上" in text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def transaction_tsubo_man(price_yen: str, area_sqm: str) -> float | None:
    price = _as_float(price_yen)
    area = _as_float(area_sqm)
    if price is None or area is None:
        return None
    return round_unit_price(tsubo_unit_price_man(price / YEN_PER_MAN, area))


def iter_condo_transactions(text: str) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text))
    rows: list[dict[str, str]] = []
    for row in reader:
        if (row.get("種類") or "") != CONDO_KIND:
            continue
        if (row.get("価格情報区分") or "") != TRADE_CATEGORY:
            continue
        ward = (row.get("市区町村名") or "").strip()
        if ward not in WATCHED_WARDS:
            continue
        rows.append(row)
    return rows


def _summary(units: list[float]) -> dict[str, float | int | None]:
    return {
        "count": len(units),
        "mean_man": round_unit_price(mean_or_none(units)),
        "median_man": round_unit_price(median_or_none(units)),
    }


def build_transaction_unit_prices(
    text: str,
    *,
    period_from: str = "",
    period_to: str = "",
) -> dict[str, Any]:
    rows = iter_condo_transactions(text)
    by_ward: dict[str, list[float]] = {}
    by_district: dict[tuple[str, str], list[float]] = {}
    periods: set[str] = set()
    for row in rows:
        unit = transaction_tsubo_man(row.get("取引価格（総額）") or "", row.get("面積（㎡）") or "")
        if unit is None:
            continue
        ward = (row.get("市区町村名") or "").strip()
        district = (row.get("地区名") or "").strip()
        period = (row.get("取引時期") or "").strip()
        if period:
            periods.add(period)
        by_ward.setdefault(ward, []).append(unit)
        if district:
            by_district.setdefault((ward, district), []).append(unit)
    wards = []
    for name, _code in (*TOKYO_23_WARDS, *TOKYO_CITIES):
        summary = _summary(by_ward.get(name, []))
        wards.append(
            {
                "ward": name,
                "kind": classify_tokyo_area(name),
                **summary,
            }
        )
    districts = [
        {
            "ward": ward,
            "district": district,
            **_summary(units),
        }
        for (ward, district), units in sorted(by_district.items())
    ]
    ordered_periods = sorted(periods)
    return {
        "schema_version": 1,
        "source": TRANSACTION_SOURCE_NOTE,
        "kind": CONDO_KIND,
        "price_category": TRADE_CATEGORY,
        "period_from": period_from or (ordered_periods[0] if ordered_periods else ""),
        "period_to": period_to or (ordered_periods[-1] if ordered_periods else ""),
        "transaction_count": sum(len(units) for units in by_ward.values()),
        "wards": wards,
        "districts": districts,
    }


def load_transaction_csv(path: Path) -> str:
    return decode_transaction_csv(path.read_bytes())


def transaction_ward_map(payload: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not payload:
        return {}
    return {
        str(row.get("ward") or ""): row
        for row in payload.get("wards") or []
        if row.get("ward")
    }
