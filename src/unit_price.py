"""Tsubo unit-price helpers for listing and ward summaries."""

from __future__ import annotations

from statistics import mean, median

TSUBO_SQM = 3.305785
UNIT_PRICE_DECIMALS = 1
# Smaller areas in SUUMO data are parse or typing errors (e.g. 3.37m2 for a 1LDK).
MIN_VALID_AREA_SQM = 10.0
# Area statistics from fewer listings swing with one or two units, so they are reference only.
LOW_SAMPLE_COUNT = 20


def tsubo_count(area_sqm: float | None) -> float | None:
    if area_sqm is None or area_sqm <= 0:
        return None
    return float(area_sqm) / TSUBO_SQM


def tsubo_unit_price_man(
    price_man: int | float | None,
    area_sqm: float | None,
) -> float | None:
    """Return asking price in 万円 per tsubo, or None when inputs are unusable."""
    if area_sqm is None or area_sqm < MIN_VALID_AREA_SQM:
        return None
    tsubo = tsubo_count(area_sqm)
    if price_man is None or tsubo is None:
        return None
    price = float(price_man)
    if price <= 0:
        return None
    return price / tsubo


def collect_unit_prices(
    rows: list[tuple[int | float | None, float | None]],
) -> list[float]:
    values: list[float] = []
    for price_man, area_sqm in rows:
        unit = tsubo_unit_price_man(price_man, area_sqm)
        if unit is not None:
            values.append(unit)
    return values


def mean_or_none(values: list[float]) -> float | None:
    if not values:
        return None
    return float(mean(values))


def median_or_none(values: list[float]) -> float | None:
    if not values:
        return None
    return float(median(values))


def round_unit_price(value: float | None) -> float | None:
    if value is None:
        return None
    return round(float(value), UNIT_PRICE_DECIMALS)


def format_unit_price(value: float | None) -> str:
    rounded = round_unit_price(value)
    if rounded is None:
        return "-"
    if rounded >= 100:
        return f"{rounded:.0f}万円/坪"
    return f"{rounded:.1f}万円/坪"
