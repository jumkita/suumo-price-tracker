"""Render a tile-free SVG choropleth of Tokyo municipalities."""

from __future__ import annotations

import html
import json
import math
from pathlib import Path
from typing import Any, Literal

from src.town_address import lookup_town_label_point, town_stem
from src.unit_price import LOW_SAMPLE_COUNT, format_unit_price
from src.wards import classify_tokyo_area

GEOJSON_PATH = Path(__file__).resolve().parent.parent / "data" / "geo" / "tokyo_municipalities.geojson"
MAP_SOURCE_NOTE = (
    "境界: 国土交通省「国土数値情報（行政区域データ）」を加工して作成。"
    "西多摩郡は監視対象外のためデータなし。"
)
TOWN_MAP_SOURCE_NOTE = (
    "町丁目の境界: 「令和2年国勢調査 小地域（町丁・字等別）境界データ」"
    "（政府統計の総合窓口）を加工して作成。2020年時点の区域です。"
    "境界にない町は、アドレス・ベース・レジストリ等の代表点に数字を出します。"
)
MAP_BASIS_NOTE = (
    "SUUMOの売出価格（成約価格ではありません）から計算。"
    f"＊は掲載{LOW_SAMPLE_COUNT}件未満の参考値。面積10m2未満は誤記とみなして除外。"
)
MapKind = Literal["ward", "city"]
METRIC_LABELS = {"mean": "平均", "median": "中央値"}
NO_DATA_FILL = "#e6e0d6"
LOW_FILL = (232, 243, 239)
HIGH_FILL = (15, 92, 76)
SVG_WIDTH = 640
SVG_HEIGHT = 520
SVG_PAD = 18
LEGEND_HEIGHT = 40
LABEL_FONT_SIZE = 9
VALUE_FONT_SIZE = 10
# A light outline keeps dark label text readable on the darkest (most expensive) fills.
LABEL_HALO_ATTRS = 'stroke="#fffdf8" stroke-width="2.5" stroke-linejoin="round" paint-order="stroke"'


def load_tokyo_geojson(path: Path | None = None) -> dict[str, Any]:
    geo_path = path or GEOJSON_PATH
    return json.loads(geo_path.read_text(encoding="utf-8"))


def _iter_rings(geometry: dict[str, Any]) -> list[list[list[float]]]:
    gtype = geometry.get("type")
    coords = geometry.get("coordinates") or []
    if gtype == "Polygon":
        return [ring for ring in coords if ring]
    if gtype == "MultiPolygon":
        rings: list[list[list[float]]] = []
        for polygon in coords:
            rings.extend(ring for ring in polygon if ring)
        return rings
    return []


def _feature_points(feature: dict[str, Any]) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    for ring in _iter_rings(feature.get("geometry") or {}):
        for pair in ring:
            if len(pair) >= 2:
                points.append((float(pair[0]), float(pair[1])))
    return points


def _bounds_for_kind(
    features: list[dict[str, Any]],
    kind: MapKind,
) -> tuple[float, float, float, float]:
    points: list[tuple[float, float]] = []
    for feature in features:
        name = str((feature.get("properties") or {}).get("name") or "")
        if classify_tokyo_area(name) != kind:
            continue
        points.extend(_feature_points(feature))
    if not points:
        raise RuntimeError(f"no map points for {kind}")
    lons = [lon for lon, _lat in points]
    lats = [lat for _lon, lat in points]
    return min(lons), min(lats), max(lons), max(lats)


def _projector(
    bounds: tuple[float, float, float, float],
    width: int,
    height: int,
    pad: int,
):
    min_lon, min_lat, max_lon, max_lat = bounds
    mid_lat = (min_lat + max_lat) / 2
    lon_scale = math.cos(math.radians(mid_lat))
    span_x = max((max_lon - min_lon) * lon_scale, 1e-9)
    span_y = max(max_lat - min_lat, 1e-9)
    inner_w = width - pad * 2
    inner_h = height - pad * 2
    scale = min(inner_w / span_x, inner_h / span_y)
    used_w = span_x * scale
    used_h = span_y * scale
    offset_x = pad + (inner_w - used_w) / 2
    offset_y = pad + (inner_h - used_h) / 2

    def project(lon: float, lat: float) -> tuple[float, float]:
        x = offset_x + (lon - min_lon) * lon_scale * scale
        y = offset_y + (max_lat - lat) * scale
        return x, y

    return project


def _ring_path(ring: list[list[float]], project) -> str:
    commands: list[str] = []
    for index, pair in enumerate(ring):
        x, y = project(float(pair[0]), float(pair[1]))
        commands.append(("M" if index == 0 else "L") + f"{x:.1f},{y:.1f}")
    commands.append("Z")
    return " ".join(commands)


def _feature_path(feature: dict[str, Any], project) -> str:
    return " ".join(_ring_path(ring, project) for ring in _iter_rings(feature.get("geometry") or {}))


def _centroid(feature: dict[str, Any], project) -> tuple[float, float]:
    rings = _iter_rings(feature.get("geometry") or {})
    if not rings:
        return 0.0, 0.0
    largest = max(rings, key=len)
    xs: list[float] = []
    ys: list[float] = []
    for pair in largest:
        x, y = project(float(pair[0]), float(pair[1]))
        xs.append(x)
        ys.append(y)
    return sum(xs) / len(xs), sum(ys) / len(ys)


def _features_centroid(features: list[dict[str, Any]], project) -> tuple[float, float]:
    xs: list[float] = []
    ys: list[float] = []
    for feature in features:
        for ring in _iter_rings(feature.get("geometry") or {}):
            for pair in ring:
                x, y = project(float(pair[0]), float(pair[1]))
                xs.append(x)
                ys.append(y)
    if not xs:
        return 0.0, 0.0
    return sum(xs) / len(xs), sum(ys) / len(ys)


def _lerp_color(ratio: float) -> str:
    clamped = min(1.0, max(0.0, ratio))
    channels = [
        int(LOW_FILL[i] + (HIGH_FILL[i] - LOW_FILL[i]) * clamped)
        for i in range(3)
    ]
    return f"#{channels[0]:02x}{channels[1]:02x}{channels[2]:02x}"


def _value_for_stat(stat: dict[str, Any] | None, metric: str) -> float | None:
    if not stat:
        return None
    key = "median_man" if metric == "median" else "mean_man"
    value = stat.get(key)
    if value is None:
        return None
    return float(value)


def map_value_text(value: float | None, priced_count: int) -> str:
    if value is None:
        return "-"
    marker = "*" if priced_count < LOW_SAMPLE_COUNT else ""
    return f"{value:.0f}{marker}"


def _escape(value: str) -> str:
    return html.escape(value, quote=True)


def _town_label_markup(
    stem: str,
    value: float,
    count: int,
    cx: float,
    cy: float,
    *,
    show_name: bool,
) -> str:
    value_text = map_value_text(value, count)
    if not show_name:
        return (
            f'<text class="price-map-label price-map-value" x="{cx:.1f}" y="{cy:.1f}" '
            f'text-anchor="middle" font-size="{VALUE_FONT_SIZE}" font-weight="700" '
            f'fill="#1c1a17" {LABEL_HALO_ATTRS}>{value_text}</text>'
        )
    return (
        f'<text class="price-map-label" x="{cx:.1f}" y="{cy:.1f}" text-anchor="middle" '
        f'font-size="{LABEL_FONT_SIZE}" fill="#1c1a17" {LABEL_HALO_ATTRS}>'
        f'<tspan x="{cx:.1f}" dy="-0.35em">{_escape(stem)}</tspan>'
        f'<tspan class="price-map-value" x="{cx:.1f}" dy="1.15em" '
        f'font-size="{VALUE_FONT_SIZE}" font-weight="700">{value_text}</tspan>'
        f"</text>"
    )


def _legend_svg(value_range: tuple[float, float] | None, metric: str, *, top: int) -> str:
    low = "#{:02x}{:02x}{:02x}".format(*LOW_FILL)
    high = "#{:02x}{:02x}{:02x}".format(*HIGH_FILL)
    label = METRIC_LABELS.get(metric, "平均")
    low_text, high_text = (
        (f"{value_range[0]:.0f}", f"{value_range[1]:.0f}") if value_range else ("-", "-")
    )
    bar_x, bar_w = 24, 160
    text_y = top + 26
    return (
        '<defs><linearGradient id="price-map-gradient" x1="0" x2="1" y1="0" y2="0">'
        f'<stop offset="0" stop-color="{low}"/><stop offset="1" stop-color="{high}"/>'
        "</linearGradient></defs>"
        f'<rect x="{bar_x}" y="{top + 8}" width="{bar_w}" height="10" rx="3" '
        'fill="url(#price-map-gradient)"/>'
        f'<text x="{bar_x}" y="{text_y + 8}" font-size="10" fill="#5f574e">{low_text}</text>'
        f'<text x="{bar_x + bar_w}" y="{text_y + 8}" font-size="10" fill="#5f574e" '
        f'text-anchor="end">{high_text}</text>'
        f'<text x="{bar_x + bar_w + 12}" y="{top + 17}" font-size="11" fill="#1c1a17">'
        f"{label}坪単価（万円/坪）</text>"
        f'<text x="{bar_x + bar_w + 12}" y="{text_y + 8}" font-size="10" fill="#5f574e">'
        f"＊{LOW_SAMPLE_COUNT}件未満は参考値 ／ グレーはデータなし</text>"
    )


def render_tokyo_map_svg(
    ward_stats: dict[str, dict[str, Any]],
    *,
    kind: MapKind = "ward",
    metric: str = "mean",
    geojson: dict[str, Any] | None = None,
    width: int = SVG_WIDTH,
    height: int = SVG_HEIGHT,
) -> str:
    collection = geojson or load_tokyo_geojson()
    if kind == "ward":
        allowed = {"ward"}
    else:
        allowed = {"city", "other"}
    features = [
        feature
        for feature in collection.get("features") or []
        if classify_tokyo_area(str((feature.get("properties") or {}).get("name") or ""))
        in allowed
    ]
    bounds = _bounds_for_kind(collection.get("features") or [], kind)
    project = _projector(bounds, width, height, SVG_PAD)
    values = [
        value
        for name, stat in ward_stats.items()
        if classify_tokyo_area(name) == kind
        for value in [_value_for_stat(stat, metric)]
        if value is not None
    ]
    vmin = min(values) if values else 0.0
    vmax = max(values) if values else 1.0
    if vmin == vmax:
        vmax = vmin + 1.0

    total_height = height + LEGEND_HEIGHT
    metric_label = METRIC_LABELS.get(metric, "平均")
    parts = [
        f'<svg class="price-map-svg" viewBox="0 0 {width} {total_height}" '
        f'role="img" aria-label="東京の{metric_label}坪単価マップ" data-map-kind="{kind}" '
        'style="width:100%;height:auto;max-width:760px">'
        f'<rect x="0" y="0" width="{width}" height="{total_height}" fill="#fffdf8" rx="16"/>'
    ]
    for feature in features:
        name = str((feature.get("properties") or {}).get("name") or "")
        stat = ward_stats.get(name)
        value = _value_for_stat(stat, metric)
        monitored = classify_tokyo_area(name) == kind
        if not monitored or value is None:
            fill = NO_DATA_FILL
        else:
            fill = _lerp_color((value - vmin) / (vmax - vmin))
        path = _feature_path(feature, project)
        cx, cy = _centroid(feature, project)
        count = int((stat or {}).get("priced_count") or 0)
        label = format_unit_price(value) if value is not None else "データなし"
        title = f"{name} {metric_label} {label} / {count}件"
        clickable = "true" if monitored else "false"
        parts.append(
            f'<g class="price-map-area" data-ward="{_escape(name)}" data-kind="{classify_tokyo_area(name)}" '
            f'data-clickable="{clickable}" data-map-title="{_escape(title)}">'
            f'<path d="{path}" fill="{fill}" stroke="#fffdf8" stroke-width="1.1">'
            f"<title>{_escape(title)}</title></path>"
        )
        if monitored:
            short = name.replace("市", "").replace("区", "")
            value_text = map_value_text(value, count)
            parts.append(
                f'<text class="price-map-label" x="{cx:.1f}" y="{cy:.1f}" text-anchor="middle" '
                f'font-size="{LABEL_FONT_SIZE}" fill="#1c1a17" {LABEL_HALO_ATTRS}>'
                f'<tspan x="{cx:.1f}" dy="-0.35em">{short}</tspan>'
                f'<tspan class="price-map-value" x="{cx:.1f}" dy="1.15em" '
                f'font-size="{VALUE_FONT_SIZE}" font-weight="700">{value_text}</tspan>'
                f"</text>"
            )
        parts.append("</g>")
    parts.append(_legend_svg((vmin, vmax) if values else None, metric, top=height))
    parts.append("</svg>")
    return "".join(parts)


def render_town_map_svg(
    town_stats: dict[str, dict[str, Any]],
    geojson: dict[str, Any],
    *,
    metric: str = "mean",
    width: int = SVG_WIDTH,
    height: int = SVG_HEIGHT,
    extra_towns: dict[str, dict[str, Any]] | None = None,
    label_points: dict[str, tuple[float, float]] | None = None,
    selected_town: str = "",
) -> str:
    """Choropleth of one municipality. Chomes of the same town share fill, border, and one label."""
    features = list(geojson.get("features") or [])
    points: list[tuple[float, float]] = []
    for feature in features:
        points.extend(_feature_points(feature))
    extra_towns = extra_towns or {}
    label_points = label_points or {}
    for town in extra_towns:
        pair = lookup_town_label_point(town, label_points)
        if pair is not None:
            points.append(pair)
    if not points:
        raise RuntimeError("no town map points")
    lons = [lon for lon, _lat in points]
    lats = [lat for _lon, lat in points]
    project = _projector((min(lons), min(lats), max(lons), max(lats)), width, height, SVG_PAD)
    values = [
        value
        for stat in (*town_stats.values(), *extra_towns.values())
        for value in [_value_for_stat(stat, metric)]
        if value is not None
    ]
    vmin = min(values) if values else 0.0
    vmax = max(values) if values else 1.0
    if vmin == vmax:
        vmax = vmin + 1.0
    total_height = height + LEGEND_HEIGHT
    metric_label = METRIC_LABELS.get(metric, "平均")
    grouped: dict[str, list[dict[str, Any]]] = {}
    for feature in features:
        name = str((feature.get("properties") or {}).get("name") or "")
        stat = town_stats.get(name) or {}
        stem = str(stat.get("label") or town_stem(name) or name)
        grouped.setdefault(stem, []).append(feature)
    parts = [
        f'<svg class="price-map-svg" viewBox="0 0 {width} {total_height}" '
        f'role="img" aria-label="町の{metric_label}坪単価マップ" data-map-kind="town" '
        'style="width:100%;height:auto;max-width:760px">'
        f'<rect x="0" y="0" width="{width}" height="{total_height}" fill="#fffdf8" rx="16"/>'
    ]
    labels: list[str] = []
    for stem, town_features in grouped.items():
        label_feature = town_features[0]
        label_stat = town_stats.get(str((label_feature.get("properties") or {}).get("name") or "")) or {}
        label_value = _value_for_stat(label_stat, metric)
        label_count = int(label_stat.get("priced_count") or 0)
        group_filter = stem
        for feature in town_features:
            name = str((feature.get("properties") or {}).get("name") or "")
            stat = town_stats.get(name)
            value = _value_for_stat(stat, metric)
            count = int((stat or {}).get("priced_count") or 0)
            fill = NO_DATA_FILL if value is None else _lerp_color((value - vmin) / (vmax - vmin))
            path = _feature_path(feature, project)
            town_label = str((stat or {}).get("label") or stem or name)
            price_label = format_unit_price(value) if value is not None else "データなし"
            title = f"{town_label} {metric_label} {price_label} / {count}件"
            filter_town = str((stat or {}).get("filter_town") or town_label)
            group_filter = filter_town or group_filter
            selected = selected_town in {stem, filter_town, town_label}
            selected_class = " is-selected" if selected else ""
            parts.append(
                f'<g class="price-map-area{selected_class}" data-town="{_escape(name)}" '
                f'data-filter-town="{_escape(filter_town)}" data-clickable="true" '
                f'data-map-title="{_escape(title)}">'
                f'<path d="{path}" fill="{fill}" stroke="{fill}" stroke-width="0.8">'
                f"<title>{_escape(title)}</title></path>"
            )
            parts.append("</g>")
        if label_value is not None:
            cx, cy = _features_centroid(town_features, project)
            labels.append(
                _town_label_markup(
                    stem,
                    label_value,
                    label_count,
                    cx,
                    cy,
                    show_name=selected_town in {stem, group_filter},
                )
            )
    for town, stat in extra_towns.items():
        pair = lookup_town_label_point(town, label_points)
        value = _value_for_stat(stat, metric)
        if pair is None or value is None:
            continue
        count = int(stat.get("priced_count") or 0)
        fill = _lerp_color((value - vmin) / (vmax - vmin))
        cx, cy = project(pair[0], pair[1])
        price_label = format_unit_price(value)
        title = f"{town} {metric_label} {price_label} / {count}件"
        selected = selected_town == town
        selected_class = " is-selected" if selected else ""
        parts.append(
            f'<g class="price-map-area{selected_class}" data-town="{_escape(town)}" '
            f'data-filter-town="{_escape(town)}" data-clickable="true" '
            f'data-map-title="{_escape(title)}">'
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="11" fill="{fill}" stroke="#1c1a17" '
            f'stroke-width="0.8"><title>{_escape(title)}</title></circle>'
            "</g>"
        )
        labels.append(
            _town_label_markup(town, value, count, cx, cy, show_name=selected)
        )
    parts.extend(labels)
    parts.append(_legend_svg((vmin, vmax) if values else None, metric, top=height))
    parts.append("</svg>")
    return "".join(parts)
