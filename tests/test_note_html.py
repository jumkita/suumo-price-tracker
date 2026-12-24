"""Markdown to Note HTML conversion."""

from __future__ import annotations

from pathlib import Path

from src.note_article import AUTHOR_PLACEHOLDER, AUTHOR_PLACEHOLDER_NOTE
from src.note_draft import load_note_draft
from src.note_html import (
    html_body_length,
    markdown_to_note_html,
    strip_duplicate_title_heading,
)

SAMPLE = """# タイトルです

対象日は2026-12-23。掲載はSUUMOの[物件](https://suumo.jp/example)。
売出**6490万円**。

---

## スコアカード

* **総合：★★★☆☆**（条件付きで追う）

> **著者コメント**
> （※公開前に手動追記：自分が来年買うならこう動く／ここが刺さったを2〜3行で記入）

1. **向きの掲載割れ**：確認する

*本記事はテストです。*
"""


def test_strip_duplicate_title_heading() -> None:
    body = strip_duplicate_title_heading(SAMPLE, "タイトルです")
    assert not body.startswith("# タイトルです")
    assert "対象日は2026-12-23" in body


def test_markdown_to_note_html_keeps_author_placeholder_and_structure() -> None:
    html = markdown_to_note_html(
        SAMPLE,
        title="タイトルです",
        uuid_factory=lambda: "11111111-1111-1111-1111-111111111111",
    )
    assert AUTHOR_PLACEHOLDER in html
    assert AUTHOR_PLACEHOLDER_NOTE in html
    assert "<h2 " in html
    assert "スコアカード" in html
    assert "<ul>" in html
    assert "<ol>" in html
    assert "<blockquote " in html
    assert "<strong>6490万円</strong>" in html
    assert '<a href="https://suumo.jp/example">物件</a>' in html
    assert 'name="11111111-1111-1111-1111-111111111111"' in html
    assert "<em>本記事はテストです。</em>" in html
    assert "# タイトルです" not in html
    assert html_body_length(html) > 20


def test_javascript_links_are_escaped() -> None:
    html = markdown_to_note_html("[x](javascript:alert(1))", uuid_factory=lambda: "id")
    assert "<a " not in html
    assert 'href="javascript:' not in html


def test_published_daily_draft_keeps_author_placeholder() -> None:
    publish_dir = Path(__file__).resolve().parent.parent / "data" / "published"
    draft = load_note_draft(publish_dir)
    if draft is None:
        return
    html = markdown_to_note_html(draft.markdown, title=draft.title)
    if AUTHOR_PLACEHOLDER in draft.markdown:
        assert AUTHOR_PLACEHOLDER in html
