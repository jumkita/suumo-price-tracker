"""Per-listing lookups shared by the static site and the Streamlit dashboard."""

from __future__ import annotations

from dataclasses import dataclass

from src.diff import PriceChange
from src.listing_display import ward_label
from src.market_comps import ComparableBasis, MarketComps, comparable_gap_pct
from src.property_history import ListingTenure, PropertyHistories
from src.unit_price import tsubo_unit_price_man

TENURE_BANDS: tuple[tuple[int, str], ...] = ((7, "1週間以内"), (30, "8〜30日"))
TENURE_LONG_LABEL = "31日以上"
CUT_COUNT_CAP = 3


def tenure_band_label(observed_days: int) -> str:
    return next(
        (label for limit, label in TENURE_BANDS if observed_days <= limit),
        TENURE_LONG_LABEL,
    )


def cut_band_label(cut_count: int) -> str:
    if cut_count >= CUT_COUNT_CAP:
        return f"{CUT_COUNT_CAP}回以上"
    return f"{cut_count}回"


@dataclass(frozen=True)
class DropContext:
    """Unit histories, comparables, and the snapshot day used to annotate listings."""

    histories: PropertyHistories
    comps: MarketComps | None
    snapshot_date: str

    def tenure(self, item: PriceChange) -> ListingTenure | None:
        return self.histories.tenure_for_listing(
            item.url,
            item.property_id,
            ward_name=item.ward_name,
            snapshot_date=self.snapshot_date,
        )

    def basis(self, ward_name: str, built_year: str) -> ComparableBasis | None:
        if self.comps is None:
            return None
        return self.comps.basis_for(ward_label(ward_name), built_year)

    def gap_pct(
        self,
        ward_name: str,
        built_year: str,
        price_man: int | None,
        area_sqm: float | None,
    ) -> float | None:
        return comparable_gap_pct(
            tsubo_unit_price_man(price_man, area_sqm),
            self.basis(ward_name, built_year),
        )
