"""Area market table and comparable baselines by building age."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import quantiles

from src.listing_display import built_age_years, seismic_code
from src.unit_price import LOW_SAMPLE_COUNT, TSUBO_SQM, median_or_none, round_unit_price
from src.ward_stats import IndexListing
from src.wards import TOKYO_23_WARDS, TOKYO_CITIES, classify_tokyo_area

AGE_BANDS: tuple[tuple[str, int, int | None], ...] = (
    ("築10年以内", 0, 10),
    ("築11〜20年", 11, 20),
    ("築21〜30年", 21, 30),
    ("築31年以上", 31, None),
)
# Old-seismic-code units trade well below newer 31+ year stock, so they get their own band.
OLD_SEISMIC_BAND = "旧耐震"
COMPARABLE_BANDS: tuple[str, ...] = tuple(label for label, _low, _high in AGE_BANDS) + (
    OLD_SEISMIC_BAND,
)
# Below this many comparables the age band is too thin, so the whole area is used.
MIN_COMPARABLE_COUNT = 10
# Tokyo resale market reports quote a 70m2 unit as the family-size benchmark.
STANDARD_UNIT_SQM = 70.0
STANDARD_PRICE_ROUND_MAN = 10
GAP_BAND_PCT = 10.0
_KIND_ORDER = {"ward": 0, "city": 1, "other": 2}


def age_band_label(age: int | None) -> str | None:
    if age is None:
        return None
    for label, low, high in AGE_BANDS:
        if age >= low and (high is None or age <= high):
            return label
    return None


def comparable_band_label(built_year: str, snapshot_date: str) -> str | None:
    if seismic_code(built_year) == "旧耐震":
        return OLD_SEISMIC_BAND
    return age_band_label(built_age_years(built_year, snapshot_date))


@dataclass(frozen=True)
class BandStat:
    label: str
    median_man: float | None
    count: int


@dataclass(frozen=True)
class AreaMarketRow:
    ward: str
    kind: str
    count: int
    median_man: float | None
    p25_man: float | None
    p75_man: float | None
    standard_unit_man: int | None
    bands: tuple[BandStat, ...]

    @property
    def low_sample(self) -> bool:
        return self.count < LOW_SAMPLE_COUNT

    def band(self, label: str) -> BandStat | None:
        return next((item for item in self.bands if item.label == label), None)


@dataclass(frozen=True)
class ComparableBasis:
    label: str
    median_man: float
    count: int


def _quartiles(values: list[float]) -> tuple[float | None, float | None]:
    if not values:
        return None, None
    if len(values) == 1:
        return values[0], values[0]
    lower, _middle, upper = quantiles(values, n=4, method="inclusive")
    return lower, upper


def standard_unit_price_man(median_tsubo_man: float | None) -> int | None:
    """Convert a tsubo unit price into the asking price of a 70m2 unit."""
    if median_tsubo_man is None:
        return None
    raw = median_tsubo_man * STANDARD_UNIT_SQM / TSUBO_SQM
    return int(round(raw / STANDARD_PRICE_ROUND_MAN) * STANDARD_PRICE_ROUND_MAN)


def _area_row(ward: str, listings: list[IndexListing], snapshot_date: str) -> AreaMarketRow:
    units: list[float] = []
    by_band: dict[str, list[float]] = {label: [] for label in COMPARABLE_BANDS}
    for item in listings:
        if item.tsubo_man is None:
            continue
        units.append(item.tsubo_man)
        label = comparable_band_label(item.built_year, snapshot_date)
        if label:
            by_band[label].append(item.tsubo_man)
    lower, upper = _quartiles(units)
    median = median_or_none(units)
    return AreaMarketRow(
        ward=ward,
        kind=classify_tokyo_area(ward),
        count=len(units),
        median_man=round_unit_price(median),
        p25_man=round_unit_price(lower),
        p75_man=round_unit_price(upper),
        standard_unit_man=standard_unit_price_man(median),
        bands=tuple(
            BandStat(label, round_unit_price(median_or_none(values)), len(values))
            for label, values in by_band.items()
        ),
    )


def build_area_market_rows(
    listings: list[IndexListing],
    snapshot_date: str,
) -> list[AreaMarketRow]:
    """One row per monitored area with priced listings; 23区 first, then by median."""
    grouped: dict[str, list[IndexListing]] = {}
    for item in listings:
        grouped.setdefault(item.ward, []).append(item)
    names = [name for name, _code in TOKYO_23_WARDS] + [name for name, _code in TOKYO_CITIES]
    names.extend(ward for ward in grouped if ward not in names)
    rows = [
        _area_row(ward, grouped[ward], snapshot_date) for ward in names if grouped.get(ward)
    ]
    rows = [row for row in rows if row.count]
    rows.sort(key=lambda row: (_KIND_ORDER.get(row.kind, 9), -(row.median_man or 0.0)))
    return rows


@dataclass(frozen=True)
class MarketComps:
    rows: dict[str, AreaMarketRow]
    snapshot_date: str

    def basis_for(self, ward: str, built_year: str) -> ComparableBasis | None:
        """Median of the same area and age band, or the whole area when the band is thin."""
        row = self.rows.get(ward)
        if row is None:
            return None
        label = comparable_band_label(built_year, self.snapshot_date)
        band = row.band(label) if label else None
        if band is not None and band.median_man is not None and band.count >= MIN_COMPARABLE_COUNT:
            return ComparableBasis(f"{ward}・{label}", band.median_man, band.count)
        if row.median_man is not None and row.count >= MIN_COMPARABLE_COUNT:
            return ComparableBasis(f"{ward}全体", row.median_man, row.count)
        return None


def build_market_comps(listings: list[IndexListing], snapshot_date: str) -> MarketComps:
    rows = build_area_market_rows(listings, snapshot_date)
    return MarketComps(rows={row.ward: row for row in rows}, snapshot_date=snapshot_date)


def comparable_gap_pct(
    tsubo_man: float | None,
    basis: ComparableBasis | None,
) -> float | None:
    if tsubo_man is None or basis is None or basis.median_man <= 0:
        return None
    return (tsubo_man / basis.median_man - 1.0) * 100


def format_gap_pct(pct: float | None) -> str:
    if pct is None:
        return "-"
    rounded = int(round(pct))
    if rounded == 0:
        return "±0%"
    return f"{rounded:+d}%"


def gap_band_label(pct: float | None) -> str:
    if pct is None:
        return "-"
    # Same whole-percent rounding as format_gap_pct, so "-10%" is never labelled "within".
    rounded = round(pct)
    if rounded <= -GAP_BAND_PCT:
        return f"相場より{GAP_BAND_PCT:.0f}%以上安い"
    if rounded < GAP_BAND_PCT:
        return f"相場±{GAP_BAND_PCT:.0f}%以内"
    return f"相場より{GAP_BAND_PCT:.0f}%以上高い"


def format_band_stat(band: BandStat | None) -> str:
    if band is None or band.median_man is None:
        return "-"
    marker = "*" if band.count < LOW_SAMPLE_COUNT else ""
    return f"{band.median_man:.0f}{marker}（{band.count}件）"


def describe_basis(basis: ComparableBasis | None) -> str:
    if basis is None:
        return "比較できる掲載が少ないため相場比は出していません"
    return f"{basis.label}の坪単価中央値 {basis.median_man:.0f}万円/坪（{basis.count}件）と比較"
