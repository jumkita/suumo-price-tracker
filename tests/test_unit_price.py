"""Tsubo unit-price conversion tests."""

from __future__ import annotations

from src.unit_price import (
    collect_unit_prices,
    format_unit_price,
    mean_or_none,
    median_or_none,
    tsubo_unit_price_man,
)


def test_tsubo_unit_price_uses_standard_tsubo_area() -> None:
    # 60m2 is about 18.15 tsubo; 6,000万円 / 18.15 ≒ 330.6万円/坪
    value = tsubo_unit_price_man(6000, 60.0)
    assert value is not None
    assert round(value, 1) == 330.6


def test_tsubo_unit_price_skips_missing_or_zero_area() -> None:
    assert tsubo_unit_price_man(None, 60.0) is None
    assert tsubo_unit_price_man(5000, None) is None
    assert tsubo_unit_price_man(5000, 0) is None
    assert tsubo_unit_price_man(0, 60.0) is None


def test_tsubo_unit_price_rejects_implausibly_small_area() -> None:
    # A 1LDK listed as 3.37m2 would otherwise show about 7,000万円/坪.
    assert tsubo_unit_price_man(7280, 3.37) is None
    assert tsubo_unit_price_man(1250, 12.14) is not None


def test_collect_unit_prices_drops_unusable_rows() -> None:
    values = collect_unit_prices([(6000, 60.0), (None, 50.0), (4000, None)])
    assert len(values) == 1


def test_mean_and_median_ignore_empty() -> None:
    assert mean_or_none([]) is None
    assert median_or_none([]) is None
    assert mean_or_none([100.0, 200.0, 300.0]) == 200.0
    assert median_or_none([100.0, 400.0, 200.0]) == 200.0


def test_format_unit_price() -> None:
    assert format_unit_price(None) == "-"
    assert format_unit_price(330.6) == "331万円/坪"
    assert format_unit_price(85.64) == "85.6万円/坪"
