"""Town and chome name matching tests."""

from __future__ import annotations

from src.town_address import kanji_number, town_key

CHIYODA = {
    "岩本町二丁目",
    "三崎町三丁目",
    "猿楽町二丁目",
    "二番町",
    "一番町",
    "外神田四丁目",
    "西ヶ原一丁目",
    "鴬谷町",
    "松涛二丁目",
}


def test_kanji_number_covers_chome_counts() -> None:
    assert kanji_number(2) == "二"
    assert kanji_number(10) == "十"
    assert kanji_number(12) == "十二"


def test_town_key_reads_suumo_chome_and_block_numbers() -> None:
    assert town_key("東京都千代田区岩本町２", CHIYODA) == "岩本町二丁目"
    assert town_key("東京都千代田区外神田４-12 - 11", CHIYODA) == "外神田四丁目"
    assert town_key("東京都千代田区二番町11-10", CHIYODA) == "二番町"
    assert town_key("東京都千代田区一番町", CHIYODA) == "一番町"


def test_town_key_drops_kanda_prefix_used_by_suumo() -> None:
    assert town_key("東京都千代田区神田三崎町３", CHIYODA) == "三崎町三丁目"
    assert town_key("東京都千代田区神田猿楽町２", CHIYODA) == "猿楽町二丁目"


def test_town_key_folds_kana_and_kanji_variants() -> None:
    assert town_key("東京都北区西ケ原１", CHIYODA) == "西ヶ原一丁目"
    assert town_key("東京都渋谷区鶯谷町", CHIYODA) == "鴬谷町"
    assert town_key("東京都渋谷区松濤２", CHIYODA) == "松涛二丁目"
