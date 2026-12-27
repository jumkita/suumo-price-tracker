from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.buyer_prefs import (
    BUYER_PREFS_NAME,
    BuyerPrefs,
    format_buyer_prefs,
    load_buyer_prefs,
    select_pref_highlights,
)
from src.citywide import compare_citywide
from src.daily_insight import TOP_DROP_COUNT, previous_payload
from src.db import init_db
from src.diff import drop_rate_pct, format_drop_rate
from src.history import load_daily_payload
from src.listing_display import ward_label
from src.note_article import count_article_chars
from src.note_draft import (
    COPY_JSON_PATH,
    COPY_MD_PATH,
    NOTE_JSON_NAME,
    NOTE_MD_NAME,
    build_drop_context,
    build_note_draft,
    dated_note_md_name,
    load_note_draft,
)
from src.note_post import STATUS_JSON_NAME, load_post_status

PUBLISH_DIR = ROOT / "data" / "published"
NONE_LABEL = "指定なし"

st.set_page_config(page_title="Note下書き", page_icon="📝", layout="centered")


def _note_page_prefs() -> BuyerPrefs:
    if "pref_price_min" not in st.session_state and "pref_wards" not in st.session_state:
        return load_buyer_prefs(PUBLISH_DIR / BUYER_PREFS_NAME)
    year_choice = str(st.session_state.get("pref_min_built_year") or NONE_LABEL)
    age_choice = str(st.session_state.get("pref_max_age") or NONE_LABEL)
    area_choice = str(st.session_state.get("pref_min_area") or NONE_LABEL)
    walk_choice = str(st.session_state.get("pref_max_walk") or NONE_LABEL)
    return BuyerPrefs(
        wards=tuple(st.session_state.get("pref_wards") or ()),
        price_min_man=int(st.session_state.get("pref_price_min") or 0) or None,
        price_max_man=int(st.session_state.get("pref_price_max") or 0) or None,
        min_built_year=None
        if year_choice == NONE_LABEL
        else int(year_choice.replace("年以降", "")),
        max_built_age=None if age_choice == NONE_LABEL else int(age_choice.replace("年以内", "")),
        min_area_sqm=None
        if area_choice == NONE_LABEL
        else float(area_choice.replace("m2以上", "")),
        max_walk_minutes=None
        if walk_choice == NONE_LABEL
        else int(walk_choice.replace("分以内", "")),
        layouts=tuple(st.session_state.get("pref_layouts") or ()),
    ).normalized()

init_db()

st.title("Note下書き")
st.caption(
    "毎日の記事は自動で作ります。"
    "Note へ入れる場合は下書き保存までで、公開はしません。"
    "著者コメントの追記と公開は手作業です。"
)

current = load_daily_payload(PUBLISH_DIR / "daily_prices.json")
if current is None:
    st.info("公開データがありません。ダッシュボードで「最新データを読み込み」を実行してください。")
    st.stop()

snapshot_date = str(current.get("snapshot_date") or "")
previous = previous_payload(PUBLISH_DIR, snapshot_date)
comparison = compare_citywide(current, previous)
prefs = _note_page_prefs()
highlights = (
    select_pref_highlights(comparison.drops, TOP_DROP_COUNT, prefs, snapshot_date)
    if comparison is not None
    else []
)

selected_property_id = ""
if highlights:
    labels: list[str] = []
    id_by_label: dict[str, str] = {}
    for rank, item in enumerate(highlights, start=1):
        label = (
            f"{rank}. {ward_label(item.ward_name)} {item.name}"
            f"（{format_drop_rate(drop_rate_pct(item))}）"
        )
        labels.append(label)
        id_by_label[label] = item.property_id
    selected_label = st.selectbox(
        "あなたの注目から物件を選ぶ（既定は値下げ率1位）",
        labels,
        index=0,
    )
    selected_property_id = id_by_label[str(selected_label)]
else:
    st.info("注目できる値下げがないため、物件を選ぶ一覧は出していません。")

stored = load_note_draft(PUBLISH_DIR)
default_property_id = highlights[0].property_id if highlights else ""
use_stored = (
    stored is not None
    and stored.snapshot_date == snapshot_date
    and stored.selected_property_id == default_property_id
    and selected_property_id == default_property_id
)

if use_stored and stored is not None:
    draft = stored
else:
    cache_key = f"note_drop_context_{snapshot_date}"
    if cache_key not in st.session_state:
        with st.spinner("価格履歴と相場を読み込んでいます…"):
            st.session_state[cache_key] = build_drop_context(PUBLISH_DIR, current)
    context = st.session_state[cache_key]
    with st.spinner("下書きを生成しています…"):
        draft = build_note_draft(
            current,
            previous,
            publish_dir=PUBLISH_DIR,
            context=context,
            comparison=comparison,
            property_id=selected_property_id or None,
            fetch_details=True,
            prefs=prefs,
        )

dated_md = dated_note_md_name(snapshot_date) if snapshot_date else ""
st.subheader("記事と下書き保存の確認")
st.write(f"今日の本文: `{COPY_MD_PATH}`")
st.write(f"今日のJSON: `{COPY_JSON_PATH}`")
if dated_md:
    st.write(f"日付別ストック: `data/published/{dated_md}`")
st.write("過去日の記事は `data/published/note_draft_YYYY-MM-DD.md` に残します。")
st.caption(
    "GitHub: https://github.com/jumkita/suumo-price-tracker/blob/main/data/published/note_draft.md"
)
post_status = load_post_status(PUBLISH_DIR)
if post_status is None:
    st.info(
        f"`data/published/{STATUS_JSON_NAME}` はまだありません。"
        "日次Actionsのあと、下書き保存の結果がここに出ます。"
    )
else:
    result = str(post_status.get("result") or "")
    reason = str(post_status.get("reason") or "")
    st.write(f"Note下書き保存: `{result}`")
    if reason:
        st.write(reason)
    edit_url = str(post_status.get("edit_url") or "")
    if edit_url:
        st.write(f"編集画面: {edit_url}")
    if result == "posted_draft":
        st.success("Note に下書きがあります。公開はしていません。著者コメントを追記してから公開してください。")
    elif result == "skipped_no_cookie":
        st.warning(
            "GitHub Secret `NOTE_SESSION_COOKIE` が未設定のため、Note への保存は省略されています。"
            "記事ファイルは作成済みです。"
        )
    elif result == "failed":
        st.warning("Note への下書き保存に失敗しました。記事ファイルからコピーして貼り付けできます。")

if not (PUBLISH_DIR / NOTE_JSON_NAME).exists():
    st.info(
        "リポジトリに note_draft.json がまだ無い場合、ここでその場生成しています。"
        "日次Actions更新後は data/published/note_draft.json が同梱されます。"
    )

if highlights:
    st.caption(
        f"候補はあなたの注目（{format_buyer_prefs(prefs)}・値下げ率順・最大{TOP_DROP_COUNT}件）です。"
        "記事本文は選んだ1物件だけを扱います。"
    )

copy_text = f"{draft.title}\n\n{draft.markdown}"
st.subheader("タイトル＋本文（コピー用）")
st.code(copy_text, language="markdown")

st.subheader("推奨タイトル")
st.code(draft.title, language=None)

st.subheader("本文（Markdown）")
st.code(draft.markdown, language="markdown")
selected_name = draft.selected_property_name or next(
    (item.name for item in highlights if item.property_id == draft.selected_property_id),
    "",
)
count_text = f"対象物件: {selected_name}" if selected_name else "対象物件: なし"
st.write(
    f"文字数: {draft.char_count or count_article_chars(draft.markdown)} / {count_text}"
)
st.caption(
    f"`{NOTE_MD_NAME}` のタイトルと本文は、自動保存に失敗したときのコピー用です。"
    "著者コメント枠は公開前に手で追記します。公開ボタンは押しません。"
)
