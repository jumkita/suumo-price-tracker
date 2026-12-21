#!/usr/bin/env python
"""Save representative points for current towns missing from 2020 census polygons."""

from __future__ import annotations

import csv
import io
import json
import sys
import time
import unicodedata
import zipfile
from collections import defaultdict
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.town_address import (
    TOWN_LABEL_POINTS_PATH,
    align_town_to_geo,
    fold_town_name,
    geo_town_stems,
    town_names,
    town_stem,
)
from src.wards import TOKYO_23_WARDS, TOKYO_CITIES

ABR_TOWN_URLS = (
    "https://data.address-br.digital.go.jp/mt_town/pref/mt_town_pref13.csv.zip",
    "https://gov-csv-export-public.s3.ap-northeast-1.amazonaws.com/mt_town/pref/mt_town_pref13.csv.zip",
)
ABR_POS_URLS = (
    "https://data.address-br.digital.go.jp/mt_town_pos/pref/mt_town_pos_pref13.csv.zip",
    "https://gov-csv-export-public.s3.ap-northeast-1.amazonaws.com/mt_town_pos/pref/mt_town_pos_pref13.csv.zip",
)
GSI_SEARCH_URL = "https://msearch.gsi.go.jp/address-search/AddressSearch"
REQUEST_INTERVAL_SEC = 0.4
ATTRIBUTION = (
    "出典：デジタル庁「アドレス・ベース・レジストリ」の町字代表点を加工して作成。"
    "代表点がない町は国土地理院の住所検索結果を使っています。"
)


def download_csv(client: httpx.Client, urls: tuple[str, ...]) -> list[dict[str, str]]:
    last_error: Exception | None = None
    for url in urls:
        try:
            response = client.get(url)
            response.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                name = next(item for item in archive.namelist() if item.endswith(".csv"))
                text = archive.read(name).decode("utf-8")
            return list(csv.DictReader(io.StringIO(text)))
        except (httpx.HTTPError, StopIteration, zipfile.BadZipFile, UnicodeDecodeError) as exc:
            last_error = exc
    raise RuntimeError(f"failed to download {urls[0]}") from last_error


def abr_town_name(row: dict[str, str]) -> str:
    oaza = unicodedata.normalize("NFKC", row.get("oaza_cho") or "")
    chome = unicodedata.normalize("NFKC", row.get("chome") or "")
    return f"{oaza}{chome}".strip()


def gsi_point(
    client: httpx.Client,
    query: str,
    *,
    ward: str,
    stem: str,
) -> tuple[float, float] | None:
    response = client.get(GSI_SEARCH_URL, params={"q": query})
    response.raise_for_status()
    payload = response.json()
    if not payload:
        return None
    first = payload[0] or {}
    title = str((first.get("properties") or {}).get("title") or "")
    folded_title = fold_town_name(title)
    if ward not in title or fold_town_name(stem) not in folded_title:
        return None
    coords = (first.get("geometry") or {}).get("coordinates") or []
    if len(coords) < 2:
        return None
    return float(coords[0]), float(coords[1])


def average_point(points: list[tuple[float, float]]) -> tuple[float, float] | None:
    if not points:
        return None
    lon = sum(point[0] for point in points) / len(points)
    lat = sum(point[1] for point in points) / len(points)
    return lon, lat


def collect_unmapped_points(
    town_rows: list[dict[str, str]],
    pos_rows: list[dict[str, str]],
    client: httpx.Client,
) -> dict[str, dict[str, list[float]]]:
    pos_by_id = {
        (row.get("lg_code") or "", row.get("machiaza_id") or ""): row for row in pos_rows
    }
    watched = {code: name for name, code in (*TOKYO_23_WARDS, *TOKYO_CITIES)}
    grouped: dict[str, dict[str, list[tuple[float, float]]]] = defaultdict(lambda: defaultdict(list))
    missing_queries: dict[tuple[str, str], list[str]] = defaultdict(list)

    for row in town_rows:
        if row.get("ablt_date") or row.get("koaza") or row.get("oaza_cho_aka_flg") == "1":
            continue
        lg_code = row.get("lg_code") or ""
        area_code = lg_code[:5]
        ward = watched.get(area_code)
        if not ward:
            continue
        name = abr_town_name(row)
        stem = fold_town_name(town_stem(name))
        if not stem:
            continue
        geo_stems = geo_town_stems(town_names(area_code))
        aligned = align_town_to_geo(stem, geo_stems)
        if aligned in geo_stems:
            continue
        if aligned.startswith("神田") and align_town_to_geo(aligned[2:], geo_stems) in geo_stems:
            continue
        pos = pos_by_id.get((lg_code, row.get("machiaza_id") or ""), {})
        lon_text = pos.get("rep_lon") or ""
        lat_text = pos.get("rep_lat") or ""
        if lon_text and lat_text:
            grouped[area_code][aligned].append((float(lon_text), float(lat_text)))
        else:
            missing_queries[(area_code, aligned)].append(f"東京都{ward}{name}")

    for (area_code, stem), queries in missing_queries.items():
        if grouped[area_code].get(stem):
            continue
        points: list[tuple[float, float]] = []
        ward = watched.get(area_code) or ""
        for query in queries:
            point = gsi_point(client, query, ward=ward, stem=stem)
            time.sleep(REQUEST_INTERVAL_SEC)
            if point:
                points.append(point)
        if points:
            grouped[area_code][stem].extend(points)

    payload: dict[str, dict[str, list[float]]] = {}
    for area_code, towns in grouped.items():
        saved: dict[str, list[float]] = {}
        for stem, points in towns.items():
            averaged = average_point(points)
            if averaged:
                saved[stem] = [round(averaged[0], 6), round(averaged[1], 6)]
        if saved:
            payload[area_code] = saved
    return payload


def main() -> int:
    headers = {"User-Agent": "suumo-price-tracker/1.0 (personal research)"}
    with httpx.Client(follow_redirects=True, timeout=60.0, headers=headers) as client:
        town_rows = download_csv(client, ABR_TOWN_URLS)
        pos_rows = download_csv(client, ABR_POS_URLS)
        points = collect_unmapped_points(town_rows, pos_rows, client)
    TOWN_LABEL_POINTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    TOWN_LABEL_POINTS_PATH.write_text(
        json.dumps(
            {"attribution": ATTRIBUTION, "points": points},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    town_count = sum(len(towns) for towns in points.values())
    print(f"wrote {TOWN_LABEL_POINTS_PATH} towns={town_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
