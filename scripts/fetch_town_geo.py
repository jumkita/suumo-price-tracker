#!/usr/bin/env python
"""Download simplified census town boundaries for the watched Tokyo municipalities."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.town_address import TOWN_GEO_DIR, WATER_HCODE
from src.wards import TOKYO_23_WARDS, TOKYO_CITIES

SOURCE_URL = "https://cdn.geolonia.com/e-stat-boundary-2020/13/{code}.json"
REQUEST_INTERVAL_SEC = 0.4
ATTRIBUTION = (
    "出典：「令和2年国勢調査 小地域（町丁・字等別）境界データ」"
    "（政府統計の総合窓口(e-Stat)）を加工して作成。"
    "境界データ: Geolonia e-stat-boundary-2020（CC BY 4.0）。"
)


def normalize_collection(payload: dict, area_code: str) -> dict:
    features = []
    for feature in payload.get("features") or []:
        properties = feature.get("properties") or {}
        name = str(properties.get("S_NAME") or properties.get("name") or "").strip()
        if not name or str(properties.get("HCODE") or "") == WATER_HCODE:
            continue
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "name": name,
                    "code": str(properties.get("KEY_CODE") or properties.get("code") or ""),
                    "area_code": area_code,
                },
                "geometry": feature.get("geometry"),
            }
        )
    return {
        "type": "FeatureCollection",
        "attribution": ATTRIBUTION,
        "features": features,
    }


def main() -> int:
    TOWN_GEO_DIR.mkdir(parents=True, exist_ok=True)
    codes = [code for _name, code in (*TOKYO_23_WARDS, *TOKYO_CITIES)]
    headers = {"User-Agent": "suumo-price-tracker/1.0 (personal research)"}
    with httpx.Client(follow_redirects=True, timeout=60.0, headers=headers) as client:
        for index, code in enumerate(codes):
            response = client.get(SOURCE_URL.format(code=code))
            response.raise_for_status()
            collection = normalize_collection(response.json(), code)
            path = TOWN_GEO_DIR / f"{code}.json"
            path.write_text(
                json.dumps(collection, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            print(f"wrote {path.name} features={len(collection['features'])}")
            if index + 1 < len(codes):
                time.sleep(REQUEST_INTERVAL_SEC)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
