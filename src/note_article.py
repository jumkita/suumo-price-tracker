"""Fill the condo DD article template from listing facts. Do not invent data."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from src.diff import PriceChange, drop_rate_pct, format_man
from src.drop_context import DropContext
from src.listing_display import (
    built_age_years,
    format_built_age,
    parse_built_year,
    seismic_code,
    ward_label,
)
from src.listing_fields import parse_station_name, parse_walk_minutes
from src.note_competitors import NO_COMPETITOR_LABEL, CompetitorListing
from src.note_detail import ListingDetail
from src.property_history import format_price_history
from src.unit_price import format_unit_price, tsubo_count, tsubo_unit_price_man

ARTICLE_CHAR_MIN = 2000
ARTICLE_CHAR_MAX = 2500
AUTHOR_PLACEHOLDER = "著者コメント"
AUTHOR_PLACEHOLDER_NOTE = (
    "（※公開前に手動追記：自分が来年買うならこう動く／ここが刺さったを2〜3行で記入）"
)
BANNED_PHRASES = (
    "確認できたこと",
    "まだ言えないこと",
    "確認できたかできないか",
    "内見する価値はある。申し込みは内見のあと",
    "深さは記事側で作らない",
)
CITYWIDE_MARKERS = (
    "値下げ件数",
    "継続掲載件数",
    "当日の市況",
    "23区の市況",
)
PROMPT_NOTE_MARKERS = (
    "深さは記事側で作らない",
    "ここはAIが埋めず",
    "プレースホルダーのまま残す",
)
PRICE_BAND_GAP_PCT = 5.0
STAR_FILLED = "★"
STAR_EMPTY = "☆"
SAME_BUDGET_GAP_MAN = 500
SAME_BUDGET_GAP_PCT = 10.0
NEW_SEISMIC_YEAR = 1984
TRANSITION_SEISMIC_YEAR = 1981
MARKDOWN_TABLE_PATTERN = re.compile(r"^\s*\|.+\|\s*$", re.MULTILINE)

Verdict = Literal["追う", "条件付きで追う", "追わない"]
PriceLine = Literal["高い", "妥当", "安い"]


@dataclass(frozen=True)
class AxisScore:
    name: str
    stars: int
    meaning: str


@dataclass(frozen=True)
class ArticleScores:
    overall: AxisScore
    axes: tuple[AxisScore, ...]
    verdict: Verdict
    price_line: PriceLine


def count_article_chars(text: str) -> int:
    """Count visible article characters, excluding whitespace."""
    return len(re.sub(r"\s+", "", text or ""))


def star_text(score: int) -> str:
    filled = max(1, min(5, int(score)))
    return STAR_FILLED * filled + STAR_EMPTY * (5 - filled)


def verdict_from_overall(score: int) -> Verdict:
    if score >= 4:
        return "追う"
    if score == 3:
        return "条件付きで追う"
    return "追わない"


def seismic_article_label(built_year: str) -> str:
    """Article wording for seismic code, independent of dashboard labels."""
    year = parse_built_year(built_year)
    if year is None:
        return ""
    if year >= NEW_SEISMIC_YEAR:
        return "新耐震基準"
    if year >= TRANSITION_SEISMIC_YEAR:
        return "新耐震の目安（確認済証の日付を要確認）"
    return "旧耐震"


def _layout_label(item: PriceChange) -> str:
    return (item.layout or "").replace("（納戸）", "") or "間取り不明"


def competitor_label(competitor: CompetitorListing) -> str:
    bits = [competitor.name]
    if competitor.price_man is not None:
        bits.append(format_man(competitor.price_man))
    if competitor.layout:
        bits.append(competitor.layout)
    if competitor.area_sqm is not None:
        bits.append(f"{competitor.area_sqm:.2f}㎡")
    if competitor.floor:
        bits.append(competitor.floor)
    return "・".join(bits)


def same_budget(item: PriceChange, competitor: CompetitorListing) -> bool:
    if item.new_price_man is None or competitor.price_man is None:
        return False
    gap = abs(item.new_price_man - competitor.price_man)
    limit = max(SAME_BUDGET_GAP_MAN, int(item.new_price_man * SAME_BUDGET_GAP_PCT / 100))
    return gap <= limit


def _station_walk(item: PriceChange) -> tuple[str, int | None]:
    station = item.station_name or parse_station_name(item.station)
    walk = (
        item.walk_minutes
        if item.walk_minutes is not None
        else parse_walk_minutes(item.station)
    )
    return station, walk


def _tsubo_text(price_man: int | None, area_sqm: float | None) -> str:
    unit = tsubo_unit_price_man(price_man, area_sqm)
    if unit is None:
        return ""
    return format_unit_price(unit)


def _yen_man_label(yen: int | None) -> str:
    if yen is None:
        return ""
    man = yen // 10000
    rest = yen % 10000
    if man and rest:
        return f"{man}万{rest}円"
    if man:
        return f"{man}万円"
    return f"{yen}円"


def _price_line(
    item: PriceChange,
    competitor: CompetitorListing | None,
) -> PriceLine:
    if competitor is None:
        return "妥当"
    target_unit = tsubo_unit_price_man(item.new_price_man, item.area_sqm)
    other_unit = tsubo_unit_price_man(competitor.price_man, competitor.area_sqm)
    if target_unit is None or other_unit is None or other_unit <= 0:
        if (
            item.new_price_man is not None
            and competitor.price_man is not None
            and competitor.price_man > 0
        ):
            gap = (item.new_price_man - competitor.price_man) / competitor.price_man * 100
        else:
            return "妥当"
    else:
        gap = (target_unit - other_unit) / other_unit * 100
    if gap >= PRICE_BAND_GAP_PCT:
        return "高い"
    if gap <= -PRICE_BAND_GAP_PCT:
        return "安い"
    return "妥当"


def score_article(
    item: PriceChange,
    detail: ListingDetail,
    competitor: CompetitorListing | None,
    snapshot_date: str,
) -> ArticleScores:
    station, walk = _station_walk(item)
    place = 3
    if walk is not None and walk <= 7:
        place = 4
    elif walk is not None and walk >= 16:
        place = 2
    if detail.nearby and place < 4 and walk is not None and walk <= 10:
        place = 4

    seismic = seismic_code(item.built_year)
    seismic_label = seismic_article_label(item.built_year)
    age = built_age_years(item.built_year, snapshot_date)
    building = 3
    if seismic == "旧耐震":
        building = 2
    elif seismic == "新耐震" and age is not None and age <= 15:
        building = 4

    unit = 3
    if item.area_sqm is not None and item.area_sqm >= 70 and "3LDK" in (item.layout or ""):
        unit = 4
    if detail.orientation_conflict:
        unit = min(unit, 3)
    if item.area_sqm is not None and item.area_sqm < 40:
        unit = 2

    management = 3
    price_line = _price_line(item, competitor)
    price = 3
    if price_line == "安い":
        price = 4
    elif price_line == "高い":
        price = 2

    deal = 3
    rights = detail.rights
    if rights and "所有権" not in rights:
        deal = 2
    if detail.orientation_conflict or (detail.reform == "" and "リフォーム履歴有" in detail.feature_text):
        deal = 2
    if not detail.fetched:
        deal = min(deal, 3)

    overall = 3
    if price <= 2 or deal <= 1:
        overall = 2
    elif (
        place >= 4
        and unit >= 4
        and price >= 4
        and deal >= 3
        and not detail.orientation_conflict
    ):
        overall = 4
    if detail.orientation_conflict:
        overall = min(overall, 3)

    verdict = verdict_from_overall(overall)
    walk_text = f"徒歩{walk}分" if walk is not None else "駅距離は掲載待ち"
    axes = (
        AxisScore("Place", place, f"{station or '最寄駅'}{walk_text}。毎日の動線で見る"),
        AxisScore(
            "Building",
            building,
            f"{format_built_age(item.built_year, snapshot_date)}"
            + (f"・{seismic_label}" if seismic_label else "")
            + "。住み続けられる骨格か",
        ),
        AxisScore(
            "Unit",
            unit,
            (
                "向きの掲載が割れている"
                if detail.orientation_conflict
                else f"{_layout_label(item)}"
                + (f"・{item.area_sqm:.2f}㎡" if item.area_sqm is not None else "")
            ),
        ),
        AxisScore(
            "Management",
            management,
            (
                f"月額{_yen_man_label(detail.monthly_cost_yen)}"
                if detail.monthly_cost_yen is not None
                else "月額は掲載待ち。資料がない項目で星は上げない"
            ),
        ),
        AxisScore(
            "Price",
            price,
            (
                f"近い競合と比べて{price_line}"
                if competitor is not None
                else "直接競合なし。売出とスペックで見る"
            ),
        ),
        AxisScore(
            "Deal",
            deal,
            (
                "向きまたはリフォームの掲載が割れている"
                if deal <= 2
                else (detail.rights or "権利と取引条件を掲載から見る")
            ),
        ),
    )
    overall_meaning = f"{verdict}。今の価格は{price_line}"
    if competitor is not None:
        overall_meaning += f"。比較相手は{competitor.name}"
    else:
        overall_meaning += f"。{NO_COMPETITOR_LABEL}"
    return ArticleScores(
        overall=AxisScore("総合", overall, overall_meaning),
        axes=axes,
        verdict=verdict,
        price_line=price_line,
    )


def suggest_dd_title(item: PriceChange, scores: ArticleScores) -> str:
    station, walk = _station_walk(item)
    price = format_man(item.new_price_man)
    if station and walk is not None:
        walk_text = f"{station}徒歩{walk}分"
    elif walk is not None:
        walk_text = f"徒歩{walk}分"
    else:
        walk_text = "駅距離掲載"
    return (
        f"【{item.name} {price}】{walk_text}・{_layout_label(item)}。{scores.verdict}。"
    )


def _lead_lines(
    item: PriceChange,
    snapshot_date: str,
    detail: ListingDetail,
) -> list[str]:
    station, walk = _station_walk(item)
    walk_text = f"徒歩{walk}分" if walk is not None else ""
    area = f"{item.area_sqm:.2f}㎡" if item.area_sqm is not None else ""
    url = item.url or detail.url
    link = f"[{item.name}]({url})" if url else item.name
    location = item.address or ward_label(item.ward_name)
    built = item.built_year or ""
    second = (
        f"{location}、{station}{walk_text}、売出**{format_man(item.new_price_man)}**、"
        f"{_layout_label(item)}"
        + (f"・{area}" if area else "")
        + (f"、{built}" if built else "")
        + "。購入前提は実需（住む）。"
    )
    return [
        f"対象日は{snapshot_date}。掲載はSUUMOの{link}。",
        second,
    ]


def _scorecard_bullets(scores: ArticleScores) -> str:
    rows = [
        f"* **{scores.overall.name}：{star_text(scores.overall.stars)}**（{scores.overall.meaning}）"
    ]
    for axis in scores.axes:
        rows.append(f"* **{axis.name}：{star_text(axis.stars)}**（{axis.meaning}）")
    return "\n".join(rows)


def _competitor_choice(
    item: PriceChange,
    competitor: CompetitorListing | None,
) -> str:
    if competitor is None:
        return f"{NO_COMPETITOR_LABEL}。対象物件の売出とスペックだけで判定する。"
    if same_budget(item, competitor):
        return f"同じ予算なら、先に{competitor.name}を見る。"
    return f"比較するなら、先に{competitor.name}を見る。"


def _conclusion_block(
    item: PriceChange,
    scores: ArticleScores,
    detail: ListingDetail,
    competitor: CompetitorListing | None,
) -> str:
    price = format_man(item.new_price_man)
    lines = [
        f"**{scores.verdict}。今の{price}は{scores.price_line}。**",
        "",
        (
            f"* **買うならいくらまでか**：掲載の向きと室内が希望と一致し、"
            f"長期修繕計画と積立残高が家計に乗るなら、今の**{price}**で検討を続ける。"
            "室内の追加工事や積立不足が見えたら、その費用を乗せて見直す。根拠のない指値は置かない。"
        ),
        (
            "* **即見送り条件**：希望する向きと現地のバルコニー向きが違う、"
            "住み始めに大きな工事が必要、長期修繕の負担が家計に乗らない。"
        ),
        f"* **競合との選択**：{_competitor_choice(item, competitor)}",
        "",
        f"> **向いている人**：{_layout_label(item)}で、駅徒歩圏に住みたい世帯。掲載の築年と月額を許容できる人。",
        "> **見送る人**：掲載にない向きや眺望階が必須の人。管理資料を見る前に価格だけ決めたい人。",
        "",
        f"> **{AUTHOR_PLACEHOLDER}**",
        f"> {AUTHOR_PLACEHOLDER_NOTE}",
    ]
    if detail.orientation_conflict:
        lines[0] += "掲載の向きが割れているので、希望と違う向きなら見送る。"
    return "\n".join(lines)


def _spec_block(item: PriceChange, detail: ListingDetail, snapshot_date: str) -> str:
    station, walk = _station_walk(item)
    tsubo = tsubo_count(item.area_sqm)
    price_bits = [f"**{format_man(item.new_price_man)}**"]
    if item.area_sqm is not None and tsubo is not None:
        price_bits.append(f"{item.area_sqm:.2f}㎡（{tsubo:.2f}坪）")
        unit = _tsubo_text(item.new_price_man, item.area_sqm)
        if unit:
            price_bits.append(f"坪単価**{unit.replace('万円/坪', '万円')}**")
    location = item.address or "掲載の住所"
    walk_text = f"{station}徒歩{walk}分" if station and walk is not None else (station or "駅距離は掲載待ち")
    unit_bits = [_layout_label(item)]
    if item.area_sqm is not None:
        unit_bits.append(f"{item.area_sqm:.2f}㎡")
    floor = detail.floor or item.floor
    if floor:
        unit_bits.append(floor)
    if detail.orientation:
        unit_bits.append(f"向き{detail.orientation}")
    if detail.balcony_sqm:
        unit_bits.append(f"バルコニー{detail.balcony_sqm}㎡")
    built = item.built_year or "築年掲載待ち"
    age = format_built_age(item.built_year, snapshot_date)
    seismic = seismic_article_label(item.built_year)
    building_bits = [built, age]
    if detail.structure:
        building_bits.append(detail.structure)
    if detail.total_units:
        building_bits.append(f"総戸数{detail.total_units}")
    if seismic:
        building_bits.append(seismic)
    monthly = ""
    if detail.management_fee_yen is not None:
        monthly += f"管理費{_yen_man_label(detail.management_fee_yen)}"
    if detail.repair_reserve_yen is not None:
        monthly += ("、" if monthly else "") + f"修繕積立{_yen_man_label(detail.repair_reserve_yen)}"
    if detail.monthly_cost_yen is not None:
        monthly += f"。ローンとは別に**毎月{_yen_man_label(detail.monthly_cost_yen)}**が出ていく。"
    else:
        monthly = "月額は掲載に出ていない。"
    rights = detail.rights or "権利は掲載待ち"
    return "\n".join(
        [
            f"* **価格・単価**：{'、'.join(price_bits)}。同じ広さの住戸として総額の説明に使う。",
            f"* **立地**：{location}、{walk_text}。毎日駅を使う世帯の動線になる。",
            f"* **住戸**：{'・'.join(unit_bits)}。広さと階は、暮らしの前提になる。",
            f"* **建物**：{'、'.join(building_bits)}。棟の規模は、修繕の話のまとまり方に出る。",
            f"* **維持費**：{rights}。{monthly}",
        ]
    )


def _price_block(
    item: PriceChange,
    detail: ListingDetail,
    competitor: CompetitorListing | None,
    competitor_detail: ListingDetail,
    context: DropContext,
) -> str:
    lines: list[str] = []
    if competitor is None:
        lines.append(
            f"{NO_COMPETITOR_LABEL}。売出**{format_man(item.new_price_man)}**"
            f"と坪単価{_tsubo_text(item.new_price_man, item.area_sqm) or '掲載待ち'}で見る。"
        )
    else:
        lines.append(
            f"第一比較は、入力データにある{competitor.name}"
            f"（**{format_man(competitor.price_man)}**"
            + (f"・{competitor.area_sqm:.2f}㎡" if competitor.area_sqm is not None else "")
            + (f"・{competitor.layout}" if competitor.layout else "")
            + (f"・徒歩{competitor.walk_minutes}分" if competitor.walk_minutes is not None else "")
            + (f"・{competitor.built_year}" if competitor.built_year else "")
            + "）。"
        )
        lines.append("")
        if item.area_sqm is not None and competitor.area_sqm is not None:
            lines.append(
                f"* **広さ・単価**：本物件 {item.area_sqm:.2f}㎡・"
                f"**{_tsubo_text(item.new_price_man, item.area_sqm) or '掲載待ち'}** vs 競合 "
                f"{competitor.area_sqm:.2f}㎡・"
                f"**{_tsubo_text(competitor.price_man, competitor.area_sqm) or '掲載待ち'}**。"
            )
        floor = detail.floor or item.floor
        other_floor = competitor_detail.floor or competitor.floor
        orientation_left = detail.orientation or "掲載待ち"
        orientation_right = competitor_detail.orientation or "掲載待ち"
        balcony_left = f"{detail.balcony_sqm}㎡" if detail.balcony_sqm else "掲載待ち"
        balcony_right = (
            f"{competitor_detail.balcony_sqm}㎡" if competitor_detail.balcony_sqm else "掲載待ち"
        )
        if floor or other_floor or detail.orientation or competitor_detail.orientation:
            lines.append(
                f"* **バルコニー・向き**：本物件 {balcony_left}・{orientation_left}"
                f" vs 競合 {balcony_right}・{orientation_right}。"
            )
        if detail.monthly_cost_yen is not None and competitor_detail.monthly_cost_yen is not None:
            gap = detail.monthly_cost_yen - competitor_detail.monthly_cost_yen
            gap_text = (
                f"差は毎月約**{_yen_man_label(abs(gap))}**。"
                if gap
                else "月額は同水準。"
            )
            lines.append(
                f"* **月額維持費**：本物件 **{_yen_man_label(detail.monthly_cost_yen)}** vs 競合 "
                f"**{_yen_man_label(competitor_detail.monthly_cost_yen)}**。{gap_text}"
            )
        scale_left = "・".join(
            bit for bit in (detail.structure, f"{detail.total_units}" if detail.total_units else "") if bit
        ) or "掲載待ち"
        scale_right = "・".join(
            bit
            for bit in (
                competitor_detail.structure,
                f"{competitor_detail.total_units}" if competitor_detail.total_units else "",
            )
            if bit
        ) or "掲載待ち"
        if scale_left != "掲載待ち" or scale_right != "掲載待ち":
            lines.append(f"* **規模**：本物件 {scale_left} vs 競合 {scale_right}。")
    history = format_price_history(context.histories.for_listing(item.url, item.property_id))
    if history and history != "-":
        extra = ""
        prices = [
            point.price_man
            for point in context.histories.for_listing(item.url, item.property_id)
            if point.price_man is not None
        ]
        rose_after_cut = any(
            later > earlier for earlier, later in zip(prices, prices[1:])
        )
        if rose_after_cut or item.relisted:
            extra = "価格の戻りや掲載URLの変更があるので、募集の出し方や条件が変わった可能性がある。"
        lines.extend(["", f"この住戸の売出の動きは、{history}。{extra}値下げ幅だけでは安さの理由にしない。"])
    rate = drop_rate_pct(item)
    if item.old_price_man is not None and item.new_price_man is not None and rate is not None:
        lines.append(
            f"前日は**{format_man(item.old_price_man)}**から**{format_man(item.new_price_man)}**"
            f"（{rate:.1f}%）。"
        )
    deal_bits = []
    if detail.rights:
        deal_bits.append(detail.rights)
    if detail.deal_type:
        deal_bits.append(detail.deal_type)
    if detail.handover:
        deal_bits.append(f"引渡{detail.handover}")
    if deal_bits:
        lines.extend(["", "取引条件は" + "、".join(deal_bits) + "。"])
    if detail.orientation_conflict:
        lines.append(
            f"向きは概要が{detail.orientation}、特徴文が{detail.feature_orientation}向き。"
            "暮らしの前提が掲載の中で割れている。"
        )
    return "\n".join(lines)


def _live_block(item: PriceChange, detail: ListingDetail) -> str:
    station, walk = _station_walk(item)
    walk_text = f"{station}徒歩{walk}分" if station and walk is not None else (station or "駅距離は掲載待ち")
    nearby = ""
    if detail.nearby:
        nearby = "周辺は" + "、".join(detail.nearby[:4]) + "。買い物と学校の距離の事実だけ置く。"
    elif "スーパー" in detail.feature_text or "小学校" in detail.feature_text:
        nearby_bits = re.findall(r"[^。]*?(?:スーパー|小学校|中学校)[^。]*", detail.feature_text)
        if nearby_bits:
            nearby = "掲載の周辺は、" + "。".join(nearby_bits[:4]) + "。"
    unit = f"{_layout_label(item)}"
    if item.area_sqm is not None:
        unit += f"・{item.area_sqm:.2f}㎡"
    floor = detail.floor or item.floor
    if floor:
        unit += f"、{floor}"
    lines = [
        f"* **生活動線**：{walk_text}。通勤の起点として使う。{nearby}",
        f"* **間取りと注意点**：{unit}。広さと階が、実需の部屋の使い方を決める。",
    ]
    conflict_bits: list[str] = []
    if detail.orientation_conflict:
        conflict_bits.append(
            f"向きは概要が{detail.orientation}、特徴文がバルコニー{detail.feature_orientation}向き。"
            "日当たりと時間帯の前提が変わる。"
        )
    elif detail.orientation:
        conflict_bits.append(f"掲載の向きは{detail.orientation}。")
    if "角住戸" in detail.feature_text:
        conflict_bits.append("掲載の特徴に角住戸とある。二面の向きは現地で取る。")
    if "リフォーム履歴有" in detail.feature_text and not detail.reform:
        conflict_bits.append("特徴文はリフォーム履歴有、概要のリフォーム欄は空欄。工事範囲は掲載に出ていない。")
    if conflict_bits:
        lines.append("* **掲載の食い違い**：" + "".join(conflict_bits))
    return "\n".join(lines)


def _hold_block(
    item: PriceChange,
    detail: ListingDetail,
    snapshot_date: str,
    competitor_detail: ListingDetail,
) -> str:
    seismic = seismic_article_label(item.built_year)
    skeleton = (
        f"{item.built_year or '築年掲載待ち'}、{format_built_age(item.built_year, snapshot_date)}"
        + (f"、{seismic}" if seismic else "")
        + (f"、{detail.structure}" if detail.structure else "")
        + (f"、総戸数{detail.total_units}" if detail.total_units else "")
        + "。住み続けられる骨格かを、この数字で見る。"
    )
    lines = [skeleton]
    if detail.management_type:
        lines.append(f"管理形態は{detail.management_type}。")
    if detail.monthly_cost_yen is not None:
        monthly = f"管理費と修繕積立で**毎月{_yen_man_label(detail.monthly_cost_yen)}**。"
        if competitor_detail.monthly_cost_yen is not None:
            gap = detail.monthly_cost_yen - competitor_detail.monthly_cost_yen
            if gap:
                monthly += f"比較相手より毎月約**{_yen_man_label(abs(gap))}**{'高い' if gap > 0 else '安い'}。"
        lines.append(monthly)
    lines.append(
        "長期修繕計画と積立残高は掲載に出ていない。内見時に資料を取る。"
        "積立不足や近い一時金が見えたら、今の価格は見直す。"
    )
    if not detail.parking:
        lines.append("駐車場は掲載が空欄。車を持つ世帯は、空きと料金を聞く。")
    return "\n\n".join(lines)


def _sell_block(item: PriceChange, snapshot_date: str, context: DropContext) -> str:
    station, walk = _station_walk(item)
    age = built_age_years(item.built_year, snapshot_date)
    lines = [
        f"{_layout_label(item)}"
        + (f"・{item.area_sqm:.0f}㎡超" if item.area_sqm and item.area_sqm >= 70 else "")
        + (f"・{station}徒歩{walk}分" if station and walk is not None else "")
        + "は、次の実需にも説明しやすい骨格。"
    ]
    if age is not None:
        lines.append(f"売却時点では築年が進む。いま築{age}年の住戸は、年数がそのまま出口の説明になる。")
    history = format_price_history(context.histories.for_listing(item.url, item.property_id))
    if history and history != "-":
        lines.append(f"募集価格の軌跡は{history}。")
    lines.append("値上がりを支える根拠は、この入力データにはない。**値上がり前提では買わない。**")
    return "\n\n".join(lines)


def _risk_block(
    detail: ListingDetail,
    competitor: CompetitorListing | None,
) -> str:
    risks: list[str] = []
    if detail.orientation_conflict:
        risks.append(
            "1. **向きの掲載割れ**：バルコニーに立ち、方位を自分で取る。希望と違えば見送る。"
        )
    elif not detail.orientation:
        risks.append(
            "1. **向きが掲載で一本になっていない**：バルコニーで方位を取る。希望と違えば見送る。"
        )
    if "リフォーム履歴有" in detail.feature_text and not detail.reform:
        risks.append(
            f"{len(risks) + 1}. **リフォームの中身が掲載にない**：工事箇所と時期を聞く。追加費用が出る室内なら今の価格を見直す。"
        )
    risks.append(
        f"{len(risks) + 1}. **修繕負担**：長期修繕計画と積立残高を取る。家計に乗らないなら見送る。"
    )
    if competitor is not None and len(risks) < 3:
        risks.append(
            f"{len(risks) + 1}. **近い競合**：{competitor.name}と階・向き・月額を比べる。競合の方が暮らしに合うなら見送る。"
        )
    return "\n".join(risks[:3])


def _viewing_block(
    item: PriceChange,
    competitor: CompetitorListing | None,
) -> str:
    lines = [
        "* バルコニーの向き、角の二面、前面建物、日当たり",
        "* 室内とリフォームの範囲・時期",
        "* 共用部、過去の大規模修繕",
        "* 長期修繕計画、積立残高",
        "* 管理規約（ペット、駐車場、楽器、リフォーム制限）",
        "* 告知事項",
        "* 自治体のハザードマップ（洪水・高潮等の浸水想定確認）",
        "",
    ]
    if competitor is not None:
        lead = "同じ予算なら、先に" if same_budget(item, competitor) else "比較するなら、先に"
        lines.append(f"**{lead}{competitor.name}を見る。**")
    else:
        lines.append(f"**{NO_COMPETITOR_LABEL}。対象物件の掲載条件だけで先に見る点を固定する。**")
    return "\n".join(lines)


def _premise_block(snapshot_date: str, competitor: CompetitorListing | None) -> str:
    materials = "SUUMO掲載"
    if competitor is not None:
        materials += f"と、同日の{competitor.name}"
    return (
        f"*本記事は{snapshot_date}時点の{materials}を材料にしている。*\n"
        "*購入判断は、現地と重要事項説明で行う。*"
    )


def _section(heading: str, body: str) -> str:
    return f"## {heading}\n\n{body}".rstrip()


def format_dd_article(
    item: PriceChange,
    *,
    snapshot_date: str,
    context: DropContext,
    detail: ListingDetail | None = None,
    competitor: CompetitorListing | None = None,
    competitor_detail: ListingDetail | None = None,
) -> tuple[str, str, ArticleScores]:
    detail = detail or ListingDetail()
    competitor_detail = competitor_detail or ListingDetail()
    scores = score_article(item, detail, competitor, snapshot_date)
    title = suggest_dd_title(item, scores)
    sections = [
        f"# {title}\n\n" + "\n".join(_lead_lines(item, snapshot_date, detail)),
        _section("スコアカード", _scorecard_bullets(scores)),
        _section(
            "結論：この値段で追う価値はあるか",
            _conclusion_block(item, scores, detail, competitor),
        ),
        _section("物件の骨格", _spec_block(item, detail, snapshot_date)),
        _section(
            "1. なぜこの値段か（Price + Deal）",
            _price_block(item, detail, competitor, competitor_detail, context),
        ),
        _section("2. 住めるか（Place + Unit）", _live_block(item, detail)),
        _section(
            "3. 持てるか（Building + Management）",
            _hold_block(item, detail, snapshot_date, competitor_detail),
        ),
        _section("4. 売れるか（出口）", _sell_block(item, snapshot_date, context)),
        _section("リスクの順位（重い順）", _risk_block(detail, competitor)),
        _section("内見で見る点", _viewing_block(item, competitor)),
        _premise_block(snapshot_date, competitor),
    ]
    markdown = "\n\n---\n\n".join(sections).rstrip() + "\n"
    return title, markdown, scores


def fallback_markdown(snapshot_date: str, headline_kind: str) -> tuple[str, str]:

    if headline_kind == "first_day":
        title = f"【{snapshot_date}】Note下書き（初日・物件記事は翌日から）"
        body = (
            f"# {title}\n\n"
            "前日比較ができないため、特定物件のDD記事にはしていません。\n"
            "翌日以降、あなたの注目1位を既定にした1物件記事を出します。\n"
        )
        return title, body
    title = f"【{snapshot_date}】Note下書き（注目できる値下げなし）"
    body = (
        f"# {title}\n\n"
        "本日、あなたの注目に入る値下げはありませんでした。\n"
        "特定物件のDD記事にはしていません。\n"
    )
    return title, body


def article_constraint_errors(markdown: str) -> list[str]:
    errors: list[str] = []
    for phrase in BANNED_PHRASES:
        if phrase in markdown:
            errors.append(f"banned:{phrase}")
    for marker in CITYWIDE_MARKERS:
        if marker in markdown:
            errors.append(f"citywide:{marker}")
    for marker in PROMPT_NOTE_MARKERS:
        if marker in markdown:
            errors.append(f"prompt:{marker}")
    if AUTHOR_PLACEHOLDER not in markdown:
        errors.append("missing_author_placeholder")
    if MARKDOWN_TABLE_PATTERN.search(markdown or ""):
        errors.append("markdown_table")
    if "## 結論：この値段で追う価値はあるか" not in markdown and "特定物件のDD記事にはしていません" not in markdown:
        errors.append("missing_v2_conclusion_heading")
    return errors
