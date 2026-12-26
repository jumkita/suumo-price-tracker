"""Load the published daily Note draft for dashboard display."""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from pathlib import Path

from src.note_draft import NOTE_JSON_NAME, NOTE_MD_NAME
from src.note_html import markdown_to_dashboard_html, strip_duplicate_title_heading

EMPTY_NOTE_DRAFT_MESSAGE = (
    "今日のブログ下書きはまだありません。日次更新のあと、ここに記事が出ます。"
)
NOTE_DRAFT_SECTION_TITLE = "今日のブログ下書き"
NOTE_COPY_BUTTON_LABEL = "タイトルと本文をコピー"
NOTE_COPY_FALLBACK_SUMMARY = "コピー用テキスト"


@dataclass(frozen=True)
class DashboardNoteDraft:
    title: str
    markdown: str
    snapshot_date: str = ""
    prefs_summary: str = ""
    selected_property_id: str = ""

    @property
    def body_markdown(self) -> str:
        return strip_duplicate_title_heading(self.markdown, self.title)

    @property
    def copy_text(self) -> str:
        title = self.title.strip()
        markdown = self.markdown.strip()
        if title and markdown:
            return f"{title}\n\n{markdown}"
        return title or markdown


def load_dashboard_note_draft(publish_dir: Path) -> DashboardNoteDraft | None:
    """Read the latest published draft. Missing or unreadable files return None."""
    title = ""
    markdown = ""
    snapshot_date = ""
    prefs_summary = ""
    selected_property_id = ""
    json_path = publish_dir / NOTE_JSON_NAME
    md_path = publish_dir / NOTE_MD_NAME
    if json_path.exists():
        try:
            raw = json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            raw = None
        if isinstance(raw, dict):
            title = str(raw.get("title") or "").strip()
            markdown = str(raw.get("markdown") or "")
            snapshot_date = str(raw.get("snapshot_date") or "").strip()
            prefs_summary = str(raw.get("prefs_summary") or "").strip()
            selected_property_id = str(raw.get("selected_property_id") or "").strip()
    if not markdown.strip() and md_path.exists():
        try:
            markdown = md_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            markdown = ""
    if not title:
        title = _title_from_markdown(markdown)
    if not title and not markdown.strip():
        return None
    return DashboardNoteDraft(
        title=title,
        markdown=markdown,
        snapshot_date=snapshot_date,
        prefs_summary=prefs_summary,
        selected_property_id=selected_property_id,
    )


def render_note_draft_section_html(draft: DashboardNoteDraft | None) -> str:
    if draft is None:
        return (
            f'<section class="card" id="note-draft">'
            f"<h2>{html.escape(NOTE_DRAFT_SECTION_TITLE)}</h2>"
            f'<p class="empty-note">{html.escape(EMPTY_NOTE_DRAFT_MESSAGE)}</p>'
            "</section>"
        )
    source_note = "あなたの注目の値下げ率1位です。"
    if draft.prefs_summary:
        source_note = f"あなたの注目（{_escape(draft.prefs_summary)}）の値下げ率1位です。"
    date_note = (
        f'<p class="sub">対象日 {_escape(draft.snapshot_date)}。'
        f"{source_note}"
        "毎日の更新後に、この欄の記事が入れ替わります。"
        "Note への自動保存は任意です。ここからコピーして貼り付けできます。</p>"
        if draft.snapshot_date
        else (
            f'<p class="sub">{source_note}'
            "毎日の更新後に、この欄の記事が入れ替わります。"
            "Note への自動保存は任意です。ここからコピーして貼り付けできます。</p>"
        )
    )
    body_html = markdown_to_dashboard_html(draft.markdown, title=draft.title)
    copy_text = html.escape(draft.copy_text)
    return f"""
    <section class="card" id="note-draft">
      <h2>{html.escape(NOTE_DRAFT_SECTION_TITLE)}</h2>
      {date_note}
      <h3 class="note-title">{_escape(draft.title)}</h3>
      <div class="note-article">{body_html}</div>
      <div class="note-copy-bar">
        <button type="button" id="note-copy-button">{html.escape(NOTE_COPY_BUTTON_LABEL)}</button>
        <span class="sub" id="note-copy-status" aria-live="polite"></span>
      </div>
      <details class="fold-inner">
        <summary>{html.escape(NOTE_COPY_FALLBACK_SUMMARY)}</summary>
        <textarea id="note-copy-source" class="note-copy-source" readonly>{copy_text}</textarea>
      </details>
    </section>
    """


def note_draft_copy_script() -> str:
    return """
(function () {
  var button = document.getElementById("note-copy-button");
  var source = document.getElementById("note-copy-source");
  var status = document.getElementById("note-copy-status");
  if (!button || !source) return;
  button.addEventListener("click", function () {
    var text = source.value || "";
    function show(message) {
      if (status) status.textContent = message;
    }
    function fallback() {
      source.focus();
      source.select();
      show("下のテキストを選択してコピーしてください");
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () {
        show("コピーしました");
      }).catch(fallback);
      return;
    }
    fallback();
  });
})();
"""


def _title_from_markdown(markdown: str) -> str:
    for line in (markdown or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("# "):
            return stripped[2:].strip()
        break
    return ""


def _escape(text: object) -> str:
    return html.escape("" if text is None else str(text), quote=True)
