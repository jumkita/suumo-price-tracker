"""Town and chome name matching tests."""

from __future__ import annotations

from src.town_address import (
    align_town_to_geo,
    fold_town_name,
    kanji_number,
    lookup_town_label_point,
    same_town,
    town_key,
    town_stem,
    unmapped_town_rows,
)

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


def test_town_stem_drops_chome_and_keeps_plain_town_names() -> None:
    assert town_stem("岩本町二丁目") == "岩本町"
    assert town_stem("外神田四丁目") == "外神田"
    assert town_stem("一番町") == "一番町"
    assert town_stem("神田岩本町") == "神田岩本町"


def test_same_town_matches_chome_to_parent_town() -> None:
    assert same_town("岩本町二丁目", "岩本町") is True
    assert same_town("九段南四丁目", "九段南") is True
    assert same_town("岩本町", "神田岩本町") is False
    assert same_town("", "岩本町") is False


def test_align_town_to_geo_maps_ooaza_only_when_needed() -> None:
    hino = {"大字新井", "大字石田", "石田"}
    assert align_town_to_geo("新井三丁目", hino) == "大字新井"
    assert align_town_to_geo("石田二丁目", hino) == "石田"
    assert align_town_to_geo("大字新井", hino) == "大字新井"
    assert align_town_to_geo("岩本町二丁目", {"岩本町"}) == "岩本町"


def test_align_town_to_geo_maps_cho_suffix_only_when_needed() -> None:
    chofu = {"下布田", "布田"}
    machida = {"能ケ谷", "金井", "金井町"}
    assert align_town_to_geo("下布田町", chofu) == "下布田"
    assert align_town_to_geo("能ケ谷町", machida) == "能ケ谷"
    assert align_town_to_geo("金井町", machida) == "金井町"
    assert align_town_to_geo("小野路", {"小野路町"}) == "小野路町"


def test_fold_town_name_covers_compatibility_kanji() -> None:
    assert fold_town_name("金井ヶ丘") == "金井ケ丘"
    assert fold_town_name("髙島平") == "高島平"


def test_unmapped_town_rows_keeps_towns_missing_from_census() -> None:
    extra = unmapped_town_rows(
        [
            {"town": "岩本町", "priced_count": 2, "mean_man": 600.0},
            {"town": "代官山", "priced_count": 4, "mean_man": 210.0},
        ],
        ["岩本町一丁目", "岩本町二丁目"],
    )
    assert list(extra) == ["代官山"]
    assert extra["代官山"]["priced_count"] == 4


def test_lookup_town_label_point_folds_kana_variants() -> None:
    points = {"金井ケ丘": (139.467194, 35.574385)}
    assert lookup_town_label_point("金井ヶ丘", points) == (139.467194, 35.574385)
    assert lookup_town_label_point("藤の台", points) is None


def test_town_key_folds_kana_and_kanji_variants() -> None:
    assert town_key("東京都北区西ケ原１", CHIYODA) == "西ヶ原一丁目"
    assert town_key("東京都渋谷区鶯谷町", CHIYODA) == "鴬谷町"
    assert town_key("東京都渋谷区松濤２", CHIYODA) == "松涛二丁目"
