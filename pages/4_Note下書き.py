from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.daily_insight import previous_payload
from src.db import init_db
from src.history import load_daily_payload
from src.note_draft import NOTE_JSON_NAME, build_note_draft, load_note_draft, rebuild_note_from_publish_dir

PUBLISH_DIR = ROOT / "data" / "published"

st.set_page_config(page_title="Note下書き", page_icon="📝", layout="centered")
init_db()

st.title("Note下書き")
st.caption(
    "Note への自動投稿はしません。"
    "下書きをコピーして Note の編集画面に貼り付けてください。"
)

current = load_daily_payload(PUBLISH_DIR / "daily_prices.json")
if current is None:
    st.info("公開データがありません。ダッシュボードで「最新データを読み込み」を実行してください。")
    st.stop()

stored = load_note_draft(PUBLISH_DIR)
if stored is not None and stored.snapshot_date == str(current.get("snapshot_date") or ""):
    draft = stored
else:
    with st.spinner("下書きを生成しています…"):
        rebuilt = rebuild_note_from_publish_dir(PUBLISH_DIR)
        if rebuilt is not None:
            draft = rebuilt
        else:
            previous = previous_payload(PUBLISH_DIR, str(current.get("snapshot_date") or ""))
            draft = build_note_draft(current, previous, publish_dir=PUBLISH_DIR)

if not (PUBLISH_DIR / NOTE_JSON_NAME).exists():
    st.info(
        "リポジトリに note_draft.json がまだ無い場合、ここでその場生成しています。"
        "日次Actions更新後は data/published/note_draft.json が同梱されます。"
    )

st.subheader("推奨タイトル")
st.code(draft.title, language=None)

st.subheader("本文（Markdown）")
st.code(draft.markdown, language="markdown")
st.write(f"文字数: {len(draft.markdown)} / 注目物件: {draft.highlight_count}件")
st.caption("タイトルと本文を選択してコピーし、Note の新規記事に貼り付けてください。")