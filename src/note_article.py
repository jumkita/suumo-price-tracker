"""Fill the condo DD article template from listing facts. Do not invent data."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from src.diff import PriceChange, drop_rate_pct, format_man
from src.drop_context import DropContext
from src.listing_display import built_age_years, format_built_age, seismic_code, ward_label
from src.listing_fields import parse_station_name, parse_walk_minutes
from src.note_competitors import NO_COMPETITOR_LABEL, CompetitorListing
from src.note_detail import ListingDetail
from src.property_history import format_price_history
from src.unit_price import format_unit_price, tsubo_count, tsubo_unit_price_man

ARTICLE_CHAR_MIN = 2000
ARTICLE_CHAR_MAX = 2500
AUTHOR_PLACEHOLDER = "[著者コメント枠：公開前に手動追記]"
AUTHOR_PLACEHOLDER_NOTE = (
    "（※ここはAIが埋めず、プレースホルダーのまま残す。"
    "公開前に「自分が来年買うならこう動く／ここが刺さった」を2〜3行の肉声で追記する）"
)
BANNED_PHRASES = (
    "確認できたこと",
    "まだ言えないこと",
    "確認できたかできないか",
    "内見する価値はある。申し込みは内見のあと",
)
CITYWIDE_MARKERS = (
    "値下げ件数",
    "継続掲載件数",
    "当日の市況",
    "23区の市況",
)
PRICE_BAND_GAP_PCT = 5.0
STAR_FILLED = "★"
STAR_EMPTY = "☆"
SAME_BUDGET_GAP_MAN = 500
SAME_BUDGET_GAP_PCT = 10.0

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
            + (f"・{seismic}" if seismic else "")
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
        overall_meaning += f"。比較相手は{competitor_label(competitor)}"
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
    parts = [
        f"対象日は{snapshot_date}。掲載は {link}。",
        f"売出{format_man(item.new_price_man)}、{item.address or ward_label(item.ward_name)}、"
        f"{station}{walk_text}、{_layout_label(item)}"
        + (f"・{area}" if area else "")
        + "。",
        "購入前提は実需（住む）。",
    ]
    return parts


def _scorecard_table(scores: ArticleScores) -> str:
    rows = [
        "| 項目 | 星 | この物件での意味 |",
        "| --- | --- | --- |",
        f"| **総合** | {star_text(scores.overall.stars)} | {scores.overall.meaning} |",
    ]
    for axis in scores.axes:
        rows.append(f"| {axis.name} | {star_text(axis.stars)} | {axis.meaning} |")
    return "\n".join(rows)


def _competitor_choice(
    item: PriceChange,
    competitor: CompetitorListing | None,
) -> str:
    if competitor is None:
        return f"{NO_COMPETITOR_LABEL}。対象物件の売出とスペックだけで判定する。"
    prefix = "同じ予算の第一比較相手は" if same_budget(item, competitor) else "第一比較相手は"
    walk = f"・徒歩{competitor.walk_minutes}分" if competitor.walk_minutes is not None else ""
    return prefix + competitor_label(competitor) + walk + "。"


def _conclusion_block(
    item: PriceChange,
    scores: ArticleScores,
    detail: ListingDetail,
    competitor: CompetitorListing | None,
) -> str:
    price = format_man(item.new_price_man)
    lines = [
        f"**判定は、{scores.verdict}。今の{price}は{scores.price_line}。**",
        "",
        _competitor_choice(item, competitor),
    ]
    if competitor is not None and item.area_sqm is not None and competitor.area_sqm is not None:
        area_delta = item.area_sqm - competitor.area_sqm
        lines.append(
            f"面積差は{area_delta:+.2f}㎡。"
            f"坪単価は{_tsubo_text(item.new_price_man, item.area_sqm) or '掲載待ち'}"
            f"対{_tsubo_text(competitor.price_man, competitor.area_sqm) or '掲載待ち'}。"
        )
    lines.extend(
        [
            "",
            "**今の価格でよい条件**",
            "",
            "掲載の向きと室内が希望と一致し、長期修繕計画と積立残高が家計に乗るなら、今の価格で検討を続ける。",
            "",
            "**価格を見直す条件**",
            "",
            "室内の追加工事、積立不足、近い一時金が見えたら、その費用を乗せて見直す。根拠のない指値は置かない。",
            "",
            "**即見送り**",
            "",
        ]
    )
    skips = [
        "- 希望する向きと、現地のバルコニー向きが違う",
        "- 住み始めに大きな工事が必要で、その費用を今の価格に織り込めない",
        "- 長期修繕計画と積立から、近い将来の負担増が家計に乗らない",
    ]
    if competitor is not None:
        skips.append(
            f"- 比較すると、{competitor_label(competitor)}の方が暮らしの条件に合う"
        )
    else:
        skips.append(f"- {NO_COMPETITOR_LABEL}のまま、価格に見合う広さと駅距離が取れない")
    lines.extend(skips)
    lines.extend(
        [
            "",
            "**向いている人**",
            f"- {_layout_label(item)}で、駅徒歩圏に住みたい",
            "- 掲載の築年と月額を許容できる",
            "",
            "**見送る人**",
            "- 掲載にない向きや眺望階が必須",
            "- 管理資料を見る前に価格だけ決めたい",
            "",
            f"> **{AUTHOR_PLACEHOLDER}**",
            f"> {AUTHOR_PLACEHOLDER_NOTE}",
        ]
    )
    if detail.orientation_conflict:
        lines.insert(
            3,
            "掲載の向きが割れているので、希望と違う向きなら見送る。",
        )
    return "\n".join(lines)


def _spec_block(item: PriceChange, detail: ListingDetail, snapshot_date: str) -> str:
    station, walk = _station_walk(item)
    tsubo = tsubo_count(item.area_sqm)
    lines = [
        f"売出は{format_man(item.new_price_man)}。"
        + (
            f"{item.area_sqm:.2f}㎡（{tsubo:.2f}坪）なので、坪単価は{_tsubo_text(item.new_price_man, item.area_sqm)}。"
            if item.area_sqm is not None and tsubo is not None
            else ""
        )
        + "同じ広さの住戸として、総額の説明に使う。",
        f"所在は{item.address or '掲載の住所'}。{station}"
        + (f"徒歩{walk}分" if walk is not None else "")
        + "。毎日駅を使う世帯の動線になる。",
    ]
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
    lines.append("、".join(unit_bits) + "。広さと階は、暮らしの前提になる。")
    built = item.built_year or "築年掲載待ち"
    age = format_built_age(item.built_year, snapshot_date)
    structure = detail.structure or ""
    units = detail.total_units or ""
    lines.append(
        f"{built}、{age}。"
        + (f"{structure}。" if structure else "")
        + (f"総戸数{units}。" if units else "")
        + "棟の規模は、修繕の話のまとまり方に出る。"
    )
    monthly = ""
    if detail.management_fee_yen is not None:
        monthly += f"管理費は月{_yen_man_label(detail.management_fee_yen)}"
    if detail.repair_reserve_yen is not None:
        monthly += ("、" if monthly else "") + f"修繕積立金は月{_yen_man_label(detail.repair_reserve_yen)}"
    if detail.monthly_cost_yen is not None:
        monthly += f"。合計で月{_yen_man_label(detail.monthly_cost_yen)}"
    rights = detail.rights or "権利は掲載待ち"
    lines.append(
        f"権利は{rights}。"
        + (monthly + "。住宅ローンとは別に、毎月の持ち出しになる。" if monthly else "月額は掲載に出ていない。")
    )
    return "\n\n".join(lines)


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
            f"{NO_COMPETITOR_LABEL}。売出{format_man(item.new_price_man)}"
            f"と坪単価{_tsubo_text(item.new_price_man, item.area_sqm) or '掲載待ち'}で見る。"
        )
    else:
        lines.append(
            f"第一比較は{competitor.name}（{competitor.address}、{competitor.built_year}、"
            f"{competitor.layout}、{competitor.area_sqm:.2f}㎡、"
            f"{format_man(competitor.price_man)}）。"
            if competitor.area_sqm is not None
            else f"第一比較は{competitor.name}（{format_man(competitor.price_man)}）。"
        )
        diffs: list[str] = []
        if item.area_sqm is not None and competitor.area_sqm is not None:
            diffs.append(f"面積{item.area_sqm:.2f}㎡対{competitor.area_sqm:.2f}㎡")
        floor = detail.floor or item.floor
        other_floor = competitor_detail.floor or competitor.floor
        if floor or other_floor:
            diffs.append(f"階{floor or '掲載待ち'}対{other_floor or '掲載待ち'}")
        if detail.orientation or competitor_detail.orientation:
            diffs.append(
                f"向き{detail.orientation or '掲載待ち'}対{competitor_detail.orientation or '掲載待ち'}"
            )
        if detail.monthly_cost_yen is not None and competitor_detail.monthly_cost_yen is not None:
            diffs.append(
                f"月額{_yen_man_label(detail.monthly_cost_yen)}対"
                f"{_yen_man_label(competitor_detail.monthly_cost_yen)}"
            )
        if diffs:
            lines.append("掲載にある差は、" + "、".join(diffs) + "。")
    history = format_price_history(context.histories.for_listing(item.url, item.property_id))
    if history and history != "-":
        lines.append(f"この住戸の売出の動きは、{history}。いま市場に出ている価格で読む。")
    rate = drop_rate_pct(item)
    if item.old_price_man is not None and item.new_price_man is not None and rate is not None:
        lines.append(
            f"前日は{format_man(item.old_price_man)}から{format_man(item.new_price_man)}"
            f"（{rate:.1f}%）。値下げ幅だけでは安さの理由にしない。"
        )
    if item.relisted:
        lines.append("掲載URLが変わっている。同じ募集の単純な値下げとしてだけ読まない。")
    deal_bits = []
    if detail.rights:
        deal_bits.append(detail.rights)
    if detail.deal_type:
        deal_bits.append(detail.deal_type)
    if detail.handover:
        deal_bits.append(f"引渡{detail.handover}")
    if deal_bits:
        lines.append("取引条件は" + "、".join(deal_bits) + "。")
    if detail.orientation_conflict:
        lines.append(
            f"向きは概要が{detail.orientation}、特徴文が{detail.feature_orientation}向き。"
            "暮らしの前提が掲載の中で割れている。"
        )
    return "\n\n".join(lines)


def _live_block(item: PriceChange, detail: ListingDetail) -> str:
    station, walk = _station_walk(item)
    lines = [
        f"{station}"
        + (f"徒歩{walk}分" if walk is not None else "")
        + "。通勤の起点として使う。"
    ]
    if detail.nearby:
        lines.append("周辺は" + " / ".join(detail.nearby[:4]) + "。買い物と学校の距離の事実だけ置く。")
    elif "スーパー" in detail.feature_text or "小学校" in detail.feature_text:
        snippet = detail.feature_text
        nearby_bits = re.findall(r"[^。]*?(?:スーパー|小学校|中学校)[^。]*", snippet)
        if nearby_bits:
            lines.append("掲載の周辺は、" + "。".join(nearby_bits[:4]) + "。")
    unit = f"{_layout_label(item)}"
    if item.area_sqm is not None:
        unit += f"・{item.area_sqm:.2f}㎡"
    floor = detail.floor or item.floor
    if floor:
        unit += f"、{floor}"
    lines.append(unit + "。広さと階が、実需の部屋の使い方を決める。")
    if detail.orientation_conflict:
        lines.append(
            f"向きは概要が{detail.orientation}、特徴文がバルコニー{detail.feature_orientation}向き。"
            "日当たりと時間帯の前提が変わる。"
        )
    elif detail.orientation:
        lines.append(f"掲載の向きは{detail.orientation}。")
    if "角住戸" in detail.feature_text:
        lines.append("掲載の特徴に角住戸とある。二面の向きは現地で取る。")
    if "リフォーム履歴有" in detail.feature_text and not detail.reform:
        lines.append("特徴文はリフォーム履歴有、概要のリフォーム欄は空欄。工事範囲は掲載に出ていない。")
    return "\n\n".join(lines)


def _hold_block(
    item: PriceChange,
    detail: ListingDetail,
    snapshot_date: str,
) -> str:
    seismic = seismic_code(item.built_year)
    lines = [
        f"{item.built_year or '築年掲載待ち'}、{format_built_age(item.built_year, snapshot_date)}"
        + (f"、{seismic}の目安" if seismic else "")
        + (f"、{detail.structure}" if detail.structure else "")
        + (f"、総戸数{detail.total_units}" if detail.total_units else "")
        + "。住み続けられる骨格かを、この数字で見る。"
    ]
    if detail.management_type:
        lines.append(f"管理形態は{detail.management_type}。")
    if detail.monthly_cost_yen is not None:
        per_sqm = ""
        if item.area_sqm:
            if detail.management_fee_yen is not None:
                per_sqm = f"管理費は約{detail.management_fee_yen / item.area_sqm:.0f}円/㎡、"
            if detail.repair_reserve_yen is not None:
                per_sqm += f"修繕積立は約{detail.repair_reserve_yen / item.area_sqm:.0f}円/㎡。"
        lines.append(
            f"管理費と修繕積立で毎月{_yen_man_label(detail.monthly_cost_yen)}。"
            + per_sqm
            + "先に家計へ入れる数字。"
        )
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
    lines.append("値上がりを支える根拠は、この入力データにはない。値上がり前提では買わない。")
    return "\n\n".join(lines)


def _risk_block(
    detail: ListingDetail,
    competitor: CompetitorListing | None,
) -> str:
    risks: list[str] = []
    if detail.orientation_conflict:
        risks.append(
            "1. **向きの掲載割れ。** バルコニーに立ち、方位を自分で取る。希望と違えば見送る。"
        )
    elif not detail.orientation:
        risks.append(
            "1. **向きが掲載で一本になっていない。** バルコニーで方位を取る。希望と違えば見送る。"
        )
    if "リフォーム履歴有" in detail.feature_text and not detail.reform:
        risks.append(
            f"{len(risks) + 1}. **リフォームの中身が掲載にない。** 工事箇所と時期を聞く。追加費用が出る室内なら今の価格を見直す。"
        )
    risks.append(
        f"{len(risks) + 1}. **修繕負担。** 長期修繕計画と積立残高を取る。家計に乗らないなら見送る。"
    )
    if competitor is not None and len(risks) < 3:
        risks.append(
            f"{len(risks) + 1}. **近い競合。** {competitor_label(competitor)}と階・向き・月額を比べる。競合の方が暮らしに合うなら見送る。"
        )
    return "\n".join(risks[:3])


def _viewing_block(
    item: PriceChange,
    competitor: CompetitorListing | None,
) -> str:
    lines = [
        "- バルコニーの向き。角住戸の二面。前面建物との距離。午前と午後の日の入り方",
        "- 室内の傷み、設備の年式、リフォームした箇所と時期",
        "- エントランス、廊下、ゴミ置き場、駐輪場。過去の大規模修繕の実施年",
        "- 長期修繕計画、修繕積立金の残高、滞納の有無",
        "- 管理規約。ペット、駐車場、楽器、リフォーム制限",
        "- 告知事項",
        "- 自治体のハザードマップ。深さは記事側で作らない",
    ]
    if competitor is not None:
        lead = "同じ予算なら、先に" if same_budget(item, competitor) else "比較するなら、先に"
        lines.append(
            f"{lead}{competitor_label(competitor)}を見る。広さを優先する人だけ、対象物件を先に見る。"
        )
    else:
        lines.append(f"{NO_COMPETITOR_LABEL}。対象物件の掲載条件だけで先に見る点を固定する。")
    return "\n".join(lines)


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
    materials = "掲載"
    if competitor is not None:
        materials += f"と、価格比較に使った{competitor.name}"
    sections = [
        f"# {title}",
        "",
        *_lead_lines(item, snapshot_date, detail),
        "",
        "## スコアカード",
        "",
        _scorecard_table(scores),
        "",
        "## 結論",
        "",
        _conclusion_block(item, scores, detail, competitor),
        "",
        "## 物件の骨格",
        "",
        _spec_block(item, detail, snapshot_date),
        "",
        "## なぜこの値段か",
        "",
        _price_block(item, detail, competitor, competitor_detail, context),
        "",
        "## 住めるか",
        "",
        _live_block(item, detail),
        "",
        "## 持てるか",
        "",
        _hold_block(item, detail, snapshot_date),
        "",
        "## 売れるか",
        "",
        _sell_block(item, snapshot_date, context),
        "",
        "## リスクの順位",
        "",
        _risk_block(detail, competitor),
        "",
        "## 内見で見る点",
        "",
        _viewing_block(item, competitor),
        "",
        "## 短い前提",
        "",
        f"本記事は{snapshot_date}時点のSUUMO{materials}を材料にしている。"
        "成約価格、現地の状態、管理資料は含まない。購入判断は、現地と重要事項説明で行う。",
    ]
    markdown = "\n".join(sections).rstrip() + "\n"
    return title, markdown, scores


def fallback_markdown(snapshot_date: str, headline_kind: str) -> tuple[str, str]:

    if headline_kind == "first_day":
        title = f"【{snapshot_date}】Note下書き（初日・物件記事は翌日から）"
        body = (
            f"# {title}\n\n"
            "前日比較ができないため、特定物件のDD記事にはしていません。\n"
            "翌日以降、市況の注目1位を既定にした1物件記事を出します。\n"
        )
        return title, body
    title = f"【{snapshot_date}】Note下書き（注目できる値下げなし）"
    body = (
        f"# {title}\n\n"
        "本日、率で並べる注目値下げはありませんでした。\n"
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
    if AUTHOR_PLACEHOLDER not in markdown:
        errors.append("missing_author_placeholder")
    return errors
