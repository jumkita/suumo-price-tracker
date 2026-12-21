"""New-condo parser tests using a saved SUUMO search page."""

from __future__ import annotations

from pathlib import Path

from src.scraper.suumo_new import parse_new_search_html, parse_single_price_man

FIXTURE = Path(__file__).parent / "fixtures" / "suumo_new_condo_page.html"


def test_parse_single_price_rejects_ranges_and_undecided() -> None:
    assert parse_single_price_man("2億500万円") == 20500
    assert parse_single_price_man("1億2600万円（予定）") == 12600
    assert parse_single_price_man("1億2600万円～1億6400万円／予定") is None
    assert parse_single_price_man("価格未定") is None
    assert parse_single_price_man("9000万円台～3億7000万円台") is None


def test_parse_new_search_html_keeps_priced_types_only() -> None:
    listings = parse_new_search_html(FIXTURE.read_text(encoding="utf-8"), ward_name="千代田区")
    by_id = {item.listing_id: item for item in listings}
    assert "nc_67722499:67B" in by_id
    assert by_id["nc_67722499:67B"].price_man == 20500
    assert by_id["nc_67722499:67B"].area_sqm == 67.39
    assert "nc_67736844:54A(4F)" in by_id
    assert by_id["nc_67736844:54A(4F)"].price_man == 12600
    assert "nc_21881917" in by_id
    assert by_id["nc_21881917"].price_man == 18900
    assert by_id["nc_21881917"].area_sqm == 61.44
    assert all(item.price_man > 0 for item in listings)
    assert all("千代田区" in item.address for item in listings)
    assert not any(item.property_id == "67737038" for item in listings)
