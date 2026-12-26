"""Daily Note draft loading and dashboard rendering."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.build_site import build_site
from src.note_article import AUTHOR_PLACEHOLDER, AUTHOR_PLACEHOLDER_NOTE
from src.note_dashboard import (
    EMPTY_NOTE_DRAFT_MESSAGE,
    NOTE_DRAFT_SECTION_TITLE,
    load_dashboard_note_draft,
    render_note_draft_section_html,
)
from src.note_html import markdown_to_dashboard_html

SAMPLE_TITLE = "テスト物件の下書きタイトル"
UPDATED_TITLE = "翌日に差し替えた下書きタイトル"
SAMPLE_MARKDOWN = f"""# {SAMPLE_TITLE}

対象日は2026-12-24。売出**1480万円**。

## スコアカード

* **総合：★★★☆☆**（条件付きで追う）

> **{AUTHOR_PLACEHOLDER}**
> {AUTHOR_PLACEHOLDER_NOTE}
"""
UPDATED_MARKDOWN = f"""# {UPDATED_TITLE}

対象日は2026-12-25。売出**1400万円**。

> **{AUTHOR_PLACEHOLDER}**
> {AUTHOR_PLACEHOLDER_NOTE}
"""


def _write_json_draft(publish_dir: Path, *, title: str, markdown: str, snapshot_date: str) -> None:
    payload = {
        "schema_version": 4,
        "snapshot_date": snapshot_date,
        "title": title,
        "markdown": markdown,
        "selected_property_id": "fp-test",
        "prefs_summary": "条件なし（全市況）",
    }
    (publish_dir / "note_draft.json").write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )
    (publish_dir / "note_draft.md").write_text(markdown, encoding="utf-8")


def test_load_dashboard_note_draft_reads_published_json(tmp_path: Path) -> None:
    _write_json_draft(
        tmp_path,
        title=SAMPLE_TITLE,
        markdown=SAMPLE_MARKDOWN,
        snapshot_date="2026-12-24",
    )
    draft = load_dashboard_note_draft(tmp_path)
    assert draft is not None
    assert draft.title == SAMPLE_TITLE
    assert draft.snapshot_date == "2026-12-24"
    assert draft.selected_property_id == "fp-test"
    assert draft.prefs_summary == "条件なし（全市況）"
    assert AUTHOR_PLACEHOLDER in draft.body_markdown
    assert SAMPLE_TITLE in draft.copy_text
    assert "1480万円" in draft.copy_text


def test_load_dashboard_note_draft_falls_back_to_markdown(tmp_path: Path) -> None:
    (tmp_path / "note_draft.md").write_text(SAMPLE_MARKDOWN, encoding="utf-8")
    draft = load_dashboard_note_draft(tmp_path)
    assert draft is not None
    assert draft.title == SAMPLE_TITLE
    assert "スコアカード" in draft.markdown


def test_load_dashboard_note_draft_missing_files_returns_none(tmp_path: Path) -> None:
    assert load_dashboard_note_draft(tmp_path) is None


def test_load_dashboard_note_draft_ignores_broken_json_when_markdown_exists(
    tmp_path: Path,
) -> None:
    (tmp_path / "note_draft.json").write_text("{not-json", encoding="utf-8")
    (tmp_path / "note_draft.md").write_text(SAMPLE_MARKDOWN, encoding="utf-8")
    draft = load_dashboard_note_draft(tmp_path)
    assert draft is not None
    assert draft.title == SAMPLE_TITLE


def test_render_note_draft_section_html_shows_title_body_and_placeholder(
    tmp_path: Path,
) -> None:
    _write_json_draft(
        tmp_path,
        title=SAMPLE_TITLE,
        markdown=SAMPLE_MARKDOWN,
        snapshot_date="2026-12-24",
    )
    html = render_note_draft_section_html(load_dashboard_note_draft(tmp_path))
    assert NOTE_DRAFT_SECTION_TITLE in html
    assert SAMPLE_TITLE in html
    assert "スコアカード" in html
    assert AUTHOR_PLACEHOLDER in html
    assert AUTHOR_PLACEHOLDER_NOTE in html
    assert "タイトルと本文をコピー" in html
    assert "あなたの注目" in html
    assert "<table" not in html
    assert 'id="note-copy-source"' in html


def test_render_note_draft_section_html_empty_state() -> None:
    html = render_note_draft_section_html(None)
    assert NOTE_DRAFT_SECTION_TITLE in html
    assert EMPTY_NOTE_DRAFT_MESSAGE in html
    assert "note-copy-button" not in html


def test_dashboard_html_escapes_script_in_title(tmp_path: Path) -> None:
    title = '<script>alert(1)</script>'
    markdown = f"# {title}\n\n本文です。\n"
    _write_json_draft(
        tmp_path,
        title=title,
        markdown=markdown,
        snapshot_date="2026-12-24",
    )
    html = render_note_draft_section_html(load_dashboard_note_draft(tmp_path))
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_markdown_to_dashboard_html_keeps_author_placeholder() -> None:
    html = markdown_to_dashboard_html(SAMPLE_MARKDOWN, title=SAMPLE_TITLE)
    assert AUTHOR_PLACEHOLDER in html
    assert AUTHOR_PLACEHOLDER_NOTE in html
    assert "<h2>スコアカード</h2>" in html
    assert "<strong>1480万円</strong>" in html
    assert f"# {SAMPLE_TITLE}" not in html


def _minimal_daily_payload() -> dict:
    listing = {
        "property_id": "fp1",
        "name": "テストマンション",
        "address": "東京都千代田区",
        "price_man": 4800,
        "area_sqm": 60.0,
        "layout": "2LDK",
        "built_year": "2010年",
        "station": "東京メトロ半蔵門線「半蔵門」徒歩5分",
        "walk_minutes": 5,
        "floor": "3階",
        "url": "https://suumo.jp/x",
    }
    current = {
        "snapshot_date": "2026-09-08",
        "generated_at": "2026-09-08T08:00:00+09:00",
        "config_count": 1,
        "listing_count": 1,
        "configs": [
            {
                "name": "千代田区 中古マンション",
                "search_url": "https://suumo.jp/x",
                "max_pages": 1,
                "enabled": True,
                "listing_count": 1,
                "fetched_at": "2026-09-08T08:00:00",
                "listings": [listing],
            }
        ],
    }
    previous = {
        **current,
        "snapshot_date": "2026-09-07",
        "configs": [
            {
                **current["configs"][0],
                "listings": [{**listing, "price_man": 5000}],
            }
        ],
    }
    return {"current": current, "previous": previous}


def _write_minimal_publish(publish_dir: Path) -> None:
    payload = _minimal_daily_payload()
    (publish_dir / "daily_prices.json").write_text(
        json.dumps(payload["current"], ensure_ascii=False),
        encoding="utf-8",
    )
    (publish_dir / "daily_prices_2026-09-07.json").write_text(
        json.dumps(payload["previous"], ensure_ascii=False),
        encoding="utf-8",
    )
    (publish_dir / "daily_prices_2026-09-08.json").write_text(
        json.dumps(payload["current"], ensure_ascii=False),
        encoding="utf-8",
    )


def test_build_site_renders_published_note_draft(tmp_path: Path) -> None:
    publish = tmp_path / "published"
    site = tmp_path / "site"
    publish.mkdir()
    _write_minimal_publish(publish)
    _write_json_draft(
        publish,
        title=SAMPLE_TITLE,
        markdown=SAMPLE_MARKDOWN,
        snapshot_date="2026-12-24",
    )
    html = build_site(publish, site, enrich_floor=False).read_text(encoding="utf-8")
    assert NOTE_DRAFT_SECTION_TITLE in html
    assert SAMPLE_TITLE in html
    assert "スコアカード" in html
    assert AUTHOR_PLACEHOLDER in html
    assert AUTHOR_PLACEHOLDER_NOTE in html
    assert EMPTY_NOTE_DRAFT_MESSAGE not in html
    assert "タイトルと本文をコピー" in html


def test_build_site_updates_when_published_note_draft_changes(tmp_path: Path) -> None:
    publish = tmp_path / "published"
    site = tmp_path / "site"
    publish.mkdir()
    _write_minimal_publish(publish)
    _write_json_draft(
        publish,
        title=SAMPLE_TITLE,
        markdown=SAMPLE_MARKDOWN,
        snapshot_date="2026-12-24",
    )
    first = build_site(publish, site, enrich_floor=False).read_text(encoding="utf-8")
    assert SAMPLE_TITLE in first
    _write_json_draft(
        publish,
        title=UPDATED_TITLE,
        markdown=UPDATED_MARKDOWN,
        snapshot_date="2026-12-25",
    )
    second = build_site(publish, site, enrich_floor=False).read_text(encoding="utf-8")
    assert UPDATED_TITLE in second
    assert SAMPLE_TITLE not in second
    assert "対象日 2026-12-25" in second
    assert AUTHOR_PLACEHOLDER in second


def test_build_site_missing_note_draft_shows_empty_state(tmp_path: Path) -> None:
    publish = tmp_path / "published"
    site = tmp_path / "site"
    publish.mkdir()
    _write_minimal_publish(publish)
    html = build_site(publish, site, enrich_floor=False).read_text(encoding="utf-8")
    assert NOTE_DRAFT_SECTION_TITLE in html
    assert EMPTY_NOTE_DRAFT_MESSAGE in html


def test_streamlit_dashboard_page_renders_published_draft() -> None:
    source = (
        Path(__file__).resolve().parent.parent / "pages" / "1_ダッシュボード.py"
    ).read_text(encoding="utf-8")
    assert "load_dashboard_note_draft" in source
    assert "NOTE_DRAFT_SECTION_TITLE" in source
    assert "render_note_draft()" in source
    assert "draft.copy_text" in source
    assert "draft.body_markdown" in source
