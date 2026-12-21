"""Match SUUMO addresses to census town and chome names."""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

TOWN_GEO_DIR = Path(__file__).resolve().parent.parent / "data" / "geo" / "towns"
TOWN_LABEL_POINTS_PATH = Path(__file__).resolve().parent.parent / "data" / "geo" / "town_label_points.json"
WATER_HCODE = "8154"
_KANJI_DIGITS = "零一二三四五六七八九"
_TOWN_NUMBER = re.compile(r"^(.+?)(\d+)(?:丁目)?")
_CHOME_SUFFIX = re.compile(r"(?:[一二三四五六七八九十]+|\d+)丁目$")
_WARD_PREFIX = re.compile(r"^.*?[区市]")
# SUUMO, ABR, and the census sometimes use different kanji or kana for the same town.
_NAME_FOLD = str.maketrans(
    {
        "ヶ": "ケ",
        "鶯": "鴬",
        "濤": "涛",
        "塚": "塚",
        "﨑": "崎",
        "髙": "高",
        "德": "徳",
        "簞": "箪",
        "戶": "戸",
        "神": "神",
    }
)


def fold_town_name(name: str) -> str:
    return name.translate(_NAME_FOLD)


def town_stem(name: str) -> str:
    """Drop the chome suffix so 岩本町二丁目 and 岩本町 share one town key."""
    text = (name or "").strip()
    stem = _CHOME_SUFFIX.sub("", text)
    return stem or text


def geo_town_stems(names: set[str] | frozenset[str]) -> set[str]:
    return {town_stem(name) for name in names if name}


def align_town_to_geo(name: str, geo_stems: set[str]) -> str:
    """Map a listing town onto the census town stem used by the map.

    Census files sometimes keep a 大字 prefix (大字新井) where SUUMO writes 新井.
    Exact stem matches win, so 石田 stays distinct from 大字石田 when both exist.
    """
    stem = town_stem(name)
    if not stem:
        return ""
    folded = {fold_town_name(item): item for item in geo_stems if item}
    exact = folded.get(fold_town_name(stem))
    if exact:
        return exact
    if stem.startswith("大字") and len(stem) > 2:
        bare = folded.get(fold_town_name(stem[2:]))
        if bare:
            return bare
    else:
        ooaza = folded.get(fold_town_name(f"大字{stem}"))
        if ooaza:
            return ooaza
    # Census files sometimes keep or drop a trailing 町 (下布田 / 下布田町).
    if stem.endswith("町") and len(stem) > 1:
        bare_cho = folded.get(fold_town_name(stem[:-1]))
        if bare_cho:
            return bare_cho
    else:
        with_cho = folded.get(fold_town_name(f"{stem}町"))
        if with_cho:
            return with_cho
    return stem


def same_town(left: str, right: str) -> bool:
    """True when two census names are the same town after dropping chome."""
    left_stem = town_stem(left)
    return bool(left_stem) and fold_town_name(left_stem) == fold_town_name(town_stem(right))


def kanji_number(value: int) -> str:
    if value <= 0 or value >= 100:
        return str(value)
    if value < 10:
        return _KANJI_DIGITS[value]
    tens, ones = divmod(value, 10)
    head = "十" if tens == 1 else _KANJI_DIGITS[tens] + "十"
    return head if ones == 0 else head + _KANJI_DIGITS[ones]


def _normalize_address(address: str) -> str:
    text = unicodedata.normalize("NFKC", address or "")
    text = re.sub(r"^東京都", "", text)
    text = _WARD_PREFIX.sub("", text, count=1)
    return text.replace("ヶ", "ケ").replace(" ", "").replace("　", "")


def _aliases(name: str) -> tuple[str, ...]:
    if name.startswith("神田") and len(name) > 2:
        return (name, name[2:])
    return (name,)


def town_key(address: str, names: set[str] | None = None) -> str:
    """Return the census town or chome name for a listing address.

    SUUMO writes chome as a trailing number (``岩本町２``) and sometimes prefixes
    ``神田`` where the census name does not (``神田三崎町``). A number followed by a
    hyphen is a block number when that chome does not exist (``二番町11-10``).
    """
    text = _normalize_address(address)
    if not text:
        return ""
    match = _TOWN_NUMBER.match(text)
    stem = match.group(1) if match else text
    number = int(match.group(2)) if match else None
    candidates: list[str] = []
    if number is not None:
        candidates.append(f"{stem}{kanji_number(number)}丁目")
    candidates.append(stem)
    if not names:
        return candidates[0]
    folded = {fold_town_name(name): name for name in names}
    for candidate in candidates:
        for alias in _aliases(candidate):
            matched = folded.get(fold_town_name(alias))
            if matched:
                return matched
    return candidates[0]


def town_geo_path(area_code: str, geo_dir: Path | None = None) -> Path:
    return (geo_dir or TOWN_GEO_DIR) / f"{area_code}.json"


@lru_cache(maxsize=64)
def town_names(area_code: str, geo_dir: str = "") -> frozenset[str]:
    path = town_geo_path(area_code, Path(geo_dir) if geo_dir else None)
    if not path.exists():
        return frozenset()
    payload = json.loads(path.read_text(encoding="utf-8"))
    names = {
        str((feature.get("properties") or {}).get("name") or "")
        for feature in payload.get("features") or []
    }
    names.discard("")
    return frozenset(names)


def load_town_geojson(area_code: str, geo_dir: Path | None = None) -> dict:
    path = town_geo_path(area_code, geo_dir)
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _town_label_points_payload(path: str = "") -> dict:
    points_path = Path(path) if path else TOWN_LABEL_POINTS_PATH
    if not points_path.exists():
        return {}
    payload = json.loads(points_path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else {}


def load_town_label_points(area_code: str, path: str = "") -> dict[str, tuple[float, float]]:
    """Representative points for towns that have no 2020 census polygon."""
    payload = _town_label_points_payload(path)
    towns = (payload.get("points") or {}).get(area_code) or {}
    loaded: dict[str, tuple[float, float]] = {}
    for town, pair in towns.items():
        if not town or not isinstance(pair, list) or len(pair) < 2:
            continue
        loaded[str(town)] = (float(pair[0]), float(pair[1]))
    return loaded


def lookup_town_label_point(
    town: str,
    label_points: dict[str, tuple[float, float]],
) -> tuple[float, float] | None:
    """Find a representative point, ignoring kana and compatibility-kanji variants."""
    if town in label_points:
        return label_points[town]
    folded = fold_town_name(town)
    for name, pair in label_points.items():
        if fold_town_name(name) == folded:
            return pair
    return None


def unmapped_town_rows(
    town_rows: list[dict],
    geo_names: set[str] | frozenset[str] | list[str],
) -> dict[str, dict]:
    """Town price rows whose names cannot be painted on the census polygons."""
    stems = geo_town_stems({name for name in geo_names if name})
    extra: dict[str, dict] = {}
    for row in town_rows:
        town = str(row.get("town") or "")
        if not town:
            continue
        aligned = align_town_to_geo(town, stems)
        if aligned in stems:
            continue
        extra[aligned or town] = row
    return extra
