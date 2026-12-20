"""Multi-day drop counts, same-listing price index, and unit-price trend."""

from __future__ import annotations

import html
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.citywide import CitywideComparison, compare_citywide
from src.history import load_dated_payloads
from src.tokyo_map import LABEL_HALO_ATTRS
from src.unit_price import median_or_none, round_unit_price
from src.ward_stats import (
    IndexListing,
    aggregate_ward_unit_prices,
    build_listings_index,
    citywide_unit_price_summary,
    listings_from_index,
)
from src.wards import classify_tokyo_area

MARKET_TREND_NAME = "market_trend.json"
TREND_WINDOWS: tuple[int, ...] = (7, 30)
INDEX_BASE = 100.0


@dataclass(frozen=True)
class TrendChartSpec:
    key: str
    title: str
    unit: str
    decimals: int
    reference: float | None = None


# Medians by area kind keep coverage fixed; the citywide mean jumped when 市部 was added.
TREND_CHARTS: tuple[TrendChartSpec, ...] = (
    TrendChartSpec("drop_count", "値下げ件数", "件", 0),
    TrendChartSpec(
        "price_index",
        "継続掲載の売出価格指数（期間初日=100）",
        "",
        2,
        reference=INDEX_BASE,
    ),
    TrendChartSpec("ward_median_man", "23区の坪単価中央値", "万円/坪", 1),
    TrendChartSpec("city_median_man", "市部の坪単価中央値", "万円/坪", 1),
)


def _daily_price_ratio(comparison: CitywideComparison) -> float | None:
    """Geometric mean of today/yesterday prices over continuing listings (typos excluded)."""
    continuing = comparison.matched_count - len(comparison.suspect_changes)
    if continuing <= 0:
        return None
    log_sum = 0.0
    for item in [*comparison.drops, *comparison.rises]:
        if item.old_price_man and item.new_price_man:
            log_sum += math.log(item.new_price_man / item.old_price_man)
    return math.exp(log_sum / continuing)


def _change_stats(comparison: CitywideComparison | None) -> dict[str, Any]:
    if comparison is None:
        return {
            "drop_count": None,
            "drop_rate_pct": None,
            "new_count": None,
            "removed_count": None,
            "relisted_count": None,
            "suspect_count": None,
        }
    matched = comparison.matched_count
    return {
        "drop_count": len(comparison.drops),
        "drop_rate_pct": round(100.0 * len(comparison.drops) / matched, 3) if matched else None,
        "new_count": comparison.new_count,
        "removed_count": comparison.removed_count,
        "relisted_count": comparison.relisted_count,
        "suspect_count": len(comparison.suspect_changes),
    }


def _kind_median(listings: list[IndexListing], kind: str) -> float | None:
    units = [
        item.tsubo_man
        for item in listings
        if item.tsubo_man is not None and classify_tokyo_area(item.ward) == kind
    ]
    return round_unit_price(median_or_none(units))


def build_market_trend(
    publish_dir: Path | None = None,
    *,
    payloads: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    snapshots = payloads if payloads is not None else load_dated_payloads(publish_dir)
    points: list[dict[str, Any]] = []
    previous: dict[str, Any] | None = None
    index_value = INDEX_BASE
    for payload in snapshots:
        listings = listings_from_index(build_listings_index(payload))
        citywide = citywide_unit_price_summary(listings)
        comparison = compare_citywide(payload, previous)
        ratio = _daily_price_ratio(comparison) if comparison is not None else None
        if ratio is not None:
            index_value *= ratio
        points.append(
            {
                "snapshot_date": str(payload.get("snapshot_date") or ""),
                "listing_count": int(payload.get("listing_count") or citywide["listing_count"]),
                **_change_stats(comparison),
                "price_index": round(index_value, 4),
                "mean_man": citywide["mean_man"],
                "median_man": citywide["median_man"],
                "ward_median_man": _kind_median(listings, "ward"),
                "city_median_man": _kind_median(listings, "city"),
                "wards": [
                    {
                        "ward": row.ward,
                        "mean_man": row.mean_man,
                        "median_man": row.median_man,
                        "priced_count": row.priced_count,
                    }
                    for row in aggregate_ward_unit_prices(listings, include_empty_wards=False)
                ],
            }
        )
        previous = payload
    return {
        "schema_version": 2,
        "point_count": len(points),
        "points": points,
    }


def slice_trend_points(
    points: list[dict[str, Any]],
    days: int,
) -> list[dict[str, Any]]:
    if days <= 0:
        return []
    return list(points[-days:])


def trend_series(points: list[dict[str, Any]], key: str) -> list[tuple[str, float]]:
    """Chart points for one metric; the price index is rebased to the window's first day."""
    series = [
        (str(item.get("snapshot_date") or ""), float(item[key]))
        for item in points
        if item.get(key) is not None
    ]
    if key == "price_index" and series and series[0][1] > 0:
        base = series[0][1]
        series = [(day, value / base * INDEX_BASE) for day, value in series]
    return series


def _window_sum(points: list[dict[str, Any]], key: str) -> int:
    return sum(int(item[key]) for item in points if item.get(key) is not None)


def trend_window_summary(points: list[dict[str, Any]]) -> str:
    """One-line reading of a trend window for consultants."""
    if not points:
        return ""
    rates = [float(item["drop_rate_pct"]) for item in points if item.get("drop_rate_pct") is not None]
    parts = [f"値下げ 計{_window_sum(points, 'drop_count')}件"]
    if rates:
        parts[0] += f"（継続掲載の1日平均{sum(rates) / len(rates):.2f}%）"
    parts.append(
        f"新規 {_window_sum(points, 'new_count')}件・掲載終了 {_window_sum(points, 'removed_count')}件"
    )
    index = trend_series(points, "price_index")
    if len(index) >= 2:
        parts.append(f"売出価格指数 {index[-1][1] - INDEX_BASE:+.2f}%")
    excluded = []
    relisted = _window_sum(points, "relisted_count")
    suspects = _window_sum(points, "suspect_count")
    if relisted:
        excluded.append(f"掲載替え{relisted}件")
    if suspects:
        excluded.append(f"入力ミスの疑い{suspects}件")
    if excluded:
        parts.append("・".join(excluded) + "は除外")
    return " ／ ".join(parts)


def trend_window_charts(points: list[dict[str, Any]]) -> list[tuple[TrendChartSpec, str]]:
    charts: list[tuple[TrendChartSpec, str]] = []
    for spec in TREND_CHARTS:
        svg = svg_series_chart(
            trend_series(points, spec.key),
            label=spec.title,
            unit=spec.unit,
            decimals=spec.decimals,
            reference=spec.reference,
        )
        if svg:
            charts.append((spec, svg))
    return charts


def svg_series_chart(
    points: list[tuple[str, float]],
    *,
    label: str,
    unit: str,
    width: int = 640,
    height: int = 180,
    decimals: int = 1,
    reference: float | None = None,
) -> str:
    if not points:
        return ""
    pad_left, pad_right, pad_top, pad_bottom = 56, 16, 16, 28
    chart_w = width - pad_left - pad_right
    chart_h = height - pad_top - pad_bottom
    values = [value for _, value in points]
    if reference is not None:
        values.append(reference)
    vmin = min(values)
    vmax = max(values)
    if vmin == vmax:
        vmin -= 1
        vmax += 1

    def x_at(index: int) -> float:
        if len(points) == 1:
            return pad_left + chart_w / 2
        return pad_left + chart_w * index / (len(points) - 1)

    def y_at(value: float) -> float:
        return pad_top + chart_h * (1 - (value - vmin) / (vmax - vmin))

    def fmt(value: float) -> str:
        return f"{value:.{decimals}f}"

    safe_label = html.escape(label, quote=True)
    coords = []
    dots = []
    for index, (day, value) in enumerate(points):
        x = x_at(index)
        y = y_at(value)
        coords.append(f"{x:.1f},{y:.1f}")
        dots.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.2" fill="#0f5c4c">'
            f"<title>{html.escape(day)}: {fmt(value)}{html.escape(unit)}</title></circle>"
        )
    reference_line = ""
    if reference is not None:
        ref_y = y_at(reference)
        reference_line = (
            f'<line x1="{pad_left}" y1="{ref_y:.1f}" x2="{width - pad_right}" y2="{ref_y:.1f}" '
            'stroke="#b8ad9e" stroke-dasharray="4 4"/>'
        )
    first_label = points[0][0][5:] if len(points[0][0]) >= 10 else points[0][0]
    last_label = points[-1][0][5:] if len(points[-1][0]) >= 10 else points[-1][0]
    last_x = x_at(len(points) - 1)
    last_y = y_at(points[-1][1])
    label_y = last_y - 8 if last_y > pad_top + 14 else last_y + 16
    return (
        f'<svg viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="{safe_label}" style="width:100%;height:auto">'
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#fffdf8" rx="12"/>'
        f'<text x="{pad_left - 6}" y="{pad_top + 4}" font-size="11" fill="#5f574e" '
        f'text-anchor="end">{fmt(vmax)}</text>'
        f'<text x="{pad_left - 6}" y="{pad_top + chart_h}" font-size="11" fill="#5f574e" '
        f'text-anchor="end">{fmt(vmin)}</text>'
        f'<text x="{pad_left}" y="{height - 8}" font-size="11" fill="#5f574e">{html.escape(first_label)}</text>'
        f'<text x="{width - pad_right}" y="{height - 8}" font-size="11" fill="#5f574e" '
        f'text-anchor="end">{html.escape(last_label)}</text>'
        f"{reference_line}"
        f'<polyline fill="none" stroke="#0f5c4c" stroke-width="2.5" points="{" ".join(coords)}"/>'
        f"{''.join(dots)}"
        f'<text x="{last_x:.1f}" y="{label_y:.1f}" font-size="12" font-weight="700" fill="#1c1a17" '
        f'text-anchor="end" {LABEL_HALO_ATTRS}>{fmt(points[-1][1])}{html.escape(unit)}</text>'
        f"</svg>"
    )
