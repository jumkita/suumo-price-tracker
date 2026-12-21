"""Match SUUMO addresses to census town and chome names."""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

TOWN_GEO_DIR = Path(__file__).resolve().parent.parent / "data" / "geo" / "towns"
WATER_HCODE = "8154"
_KANJI_DIGITS = "零一二三四五六七八九"
_TOWN_NUMBER = re.compile(r"^(.+?)(\d+)(?:丁目)?")
_CHOME_SUFFIX = re.compile(r"(?:[一二三四五六七八九十]+|\d+)丁目$")
_WARD_PREFIX = re.compile(r"^.*?[区市]")
# SUUMO and the census sometimes use different kanji or kana for the same town.
_NAME_FOLD = str.maketrans({"ヶ": "ケ", "鶯": "鴬", "濤": "涛"})


def fold_town_name(name: str) -> str:
    return name.translate(_NAME_FOLD)


def town_stem(name: str) -> str:
    """Drop the chome suffix so 岩本町二丁目 and 岩本町 share one town key."""
    text = (name or "").strip()
    stem = _CHOME_SUFFIX.sub("", text)
    return stem or text


def same_town(left: str, right: str) -> bool:
    """True when two census names are the same town after dropping chome."""
    left_stem = town_stem(left)
    return bool(left_stem) and left_stem == town_stem(right)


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
