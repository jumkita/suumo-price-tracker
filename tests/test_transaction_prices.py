"""MLIT transaction CSV aggregation tests."""

from __future__ import annotations

from pathlib import Path

from src.transaction_prices import (
    build_transaction_unit_prices,
    decode_transaction_csv,
    transaction_tsubo_man,
)

FIXTURE = Path(__file__).parent / "fixtures" / "mlit_condo_transactions.csv"


def test_transaction_tsubo_skips_open_ended_area() -> None:
    assert transaction_tsubo_man("90000000", "45") is not None
    assert transaction_tsubo_man("70000000", "2000㎡以上") is None


def test_build_transaction_unit_prices_keeps_trade_condos_only() -> None:
    text = FIXTURE.read_text(encoding="utf-8")
    payload = build_transaction_unit_prices(text)
    chiyoda = next(row for row in payload["wards"] if row["ward"] == "千代田区")
    assert payload["transaction_count"] == 2
    assert chiyoda["count"] == 2
    assert chiyoda["median_man"] is not None
    districts = {row["district"]: row for row in payload["districts"]}
    assert districts["岩本町"]["count"] == 1
    assert "somewhere" not in districts


def test_decode_transaction_csv_reads_cp932() -> None:
    raw = "種類,価格情報区分\n中古マンション等,不動産取引価格情報\n".encode("cp932")
    assert "中古マンション等" in decode_transaction_csv(raw)
