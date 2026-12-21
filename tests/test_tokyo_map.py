"""Tokyo SVG choropleth tests."""

from __future__ import annotations

from src.tokyo_map import (
    load_tokyo_geojson,
    map_value_text,
    render_tokyo_map_svg,
    render_town_map_svg,
)
from src.town_address import load_town_geojson
from src.ward_stats import resolve_town_display_stats, ward_stats_map


def test_geojson_covers_wards_and_cities() -> None:
    collection = load_tokyo_geojson()
    names = {
        str((feature.get("properties") or {}).get("name") or "")
        for feature in collection.get("features") or []
    }
    assert "千代田区" in names
    assert "八王子市" in names
    assert "奥多摩町" in names
    assert "大島町" not in names


def test_ward_map_svg_contains_mean_labels() -> None:
    stats = ward_stats_map(
        {
            "wards": [
                {
                    "ward": "千代田区",
                    "mean_man": 1018.3,
                    "median_man": 911.1,
                    "priced_count": 461,
                }
            ]
        }
    )
    svg = render_tokyo_map_svg(stats, kind="ward", metric="mean")
    assert "price-map-svg" in svg
    assert 'data-ward="千代田区"' in svg
    assert "1018" in svg
    assert "平均坪単価（万円/坪）" in svg
    assert 'font-size="10"' in svg
    assert 'paint-order="stroke"' in svg
    city_svg = render_tokyo_map_svg(stats, kind="city", metric="median")
    assert 'data-ward="八王子市"' in city_svg
    assert 'data-ward="奥多摩町"' in city_svg
    assert "中央値坪単価（万円/坪）" in city_svg


def test_low_sample_areas_are_marked() -> None:
    stats = ward_stats_map(
        {
            "wards": [
                {"ward": "武蔵村山市", "mean_man": 90.4, "median_man": 90.4, "priced_count": 2},
                {"ward": "八王子市", "mean_man": 155.0, "median_man": 143.0, "priced_count": 490},
            ]
        }
    )
    svg = render_tokyo_map_svg(stats, kind="city", metric="mean")
    assert ">90*<" in svg
    assert ">155<" in svg
    assert map_value_text(None, 0) == "-"


def test_town_map_svg_paints_chomes_with_parent_town_price() -> None:
    geojson = load_town_geojson("13101")
    geo_names = [
        str((feature.get("properties") or {}).get("name") or "")
        for feature in geojson.get("features") or []
    ]
    display = resolve_town_display_stats(
        [{"town": "岩本町", "mean_man": 800.0, "median_man": 780.0, "priced_count": 24}],
        geo_names,
    )
    svg = render_town_map_svg(display, geojson, metric="median")
    assert 'data-map-kind="town"' in svg
    assert 'data-town="岩本町一丁目"' in svg
    assert 'data-town="岩本町二丁目"' in svg
    assert 'data-filter-town="岩本町"' in svg
    assert "岩本町 中央値 780万円/坪" in svg
    assert 'data-map-title="岩本町 中央値 780万円/坪 / 24件"' in svg
    assert "780万円/坪" in svg
    assert svg.count('class="price-map-label price-map-value"') == 1
    assert ">780<" in svg
    assert ">岩本町</tspan>" not in svg
    assert 'stroke="#fffdf8" stroke-width="0.6"' not in svg
    assert "中央値坪単価（万円/坪）" in svg


def test_town_map_svg_shows_selected_town_name() -> None:
    geojson = load_town_geojson("13101")
    geo_names = [
        str((feature.get("properties") or {}).get("name") or "")
        for feature in geojson.get("features") or []
    ]
    display = resolve_town_display_stats(
        [{"town": "岩本町", "mean_man": 800.0, "median_man": 780.0, "priced_count": 24}],
        geo_names,
    )
    svg = render_town_map_svg(display, geojson, metric="median", selected_town="岩本町")
    assert ">岩本町</tspan>" in svg
    assert ">780<" in svg
    assert 'class="price-map-area is-selected"' in svg


def test_town_map_svg_draws_representative_point_for_unmapped_town() -> None:
    geojson = load_town_geojson("13207")
    geo_names = [
        str((feature.get("properties") or {}).get("name") or "")
        for feature in geojson.get("features") or []
    ]
    display = resolve_town_display_stats(
        [{"town": "代官山", "mean_man": 210.0, "median_man": 205.0, "priced_count": 4}],
        geo_names,
    )
    svg = render_town_map_svg(
        display,
        geojson,
        metric="mean",
        extra_towns={"代官山": {"mean_man": 210.0, "median_man": 205.0, "priced_count": 4}},
        label_points={"代官山": (139.359945, 35.717169)},
    )
    assert 'data-town="代官山"' in svg
    assert 'data-filter-town="代官山"' in svg
    assert "代官山 平均 210万円/坪 / 4件" in svg
    assert "<circle " in svg
    assert ">210*<" in svg
    selected = render_town_map_svg(
        display,
        geojson,
        metric="mean",
        extra_towns={"代官山": {"mean_man": 210.0, "median_man": 205.0, "priced_count": 4}},
        label_points={"代官山": (139.359945, 35.717169)},
        selected_town="代官山",
    )
    assert ">代官山</tspan>" in selected
