"""Note draft posting without live credentials."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from typing import Any

import pytest

from src.note_article import AUTHOR_PLACEHOLDER
from src.note_draft import NOTE_JSON_NAME, NOTE_MD_NAME, NOTE_SCHEMA_VERSION
from src.note_post import (
    RESULT_FAILED,
    RESULT_POSTED_DRAFT,
    RESULT_SKIPPED_NO_COOKIE,
    RESULT_SKIPPED_NO_DRAFT,
    SESSION_COOKIE_ENV,
    STATUS_JSON_NAME,
    NotePostStatus,
    already_posted,
    assert_draft_only_endpoint,
    content_sha256,
    create_note_draft,
    load_local_env,
    normalize_session_cookie,
    post_daily_note_draft,
    write_post_status,
)

ROOT = Path(__file__).resolve().parent.parent
_SCRIPT_SPEC = importlib.util.spec_from_file_location(
    "post_note_draft",
    ROOT / "scripts" / "post_note_draft.py",
)
assert _SCRIPT_SPEC is not None and _SCRIPT_SPEC.loader is not None
_POST_SCRIPT = importlib.util.module_from_spec(_SCRIPT_SPEC)
_SCRIPT_SPEC.loader.exec_module(_POST_SCRIPT)
post_note_draft_main = _POST_SCRIPT.main

TITLE = "テストタイトル"
MARKDOWN = (
    f"# {TITLE}\n\n"
    "本文です。\n\n"
    f"> **{AUTHOR_PLACEHOLDER}**\n"
    "> （※公開前に手動追記：自分が来年買うならこう動く／ここが刺さったを2〜3行で記入）\n"
)


class FakeNoteClient:
    def __init__(self, responses: dict[tuple[str, str], tuple[int, Any]]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, str, dict[str, Any] | None, dict[str, str] | None]] = []

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        query: dict[str, str] | None = None,
    ) -> tuple[int, Any, str]:
        assert_draft_only_endpoint(method, path)
        self.calls.append((method, path, json_body, query))
        status, payload = self.responses[(method, path)]
        return status, payload, json.dumps(payload, ensure_ascii=False)


def _write_draft(publish_dir: Path, *, snapshot_date: str = "2026-12-23") -> None:
    payload = {
        "schema_version": NOTE_SCHEMA_VERSION,
        "snapshot_date": snapshot_date,
        "previous_date": "2026-12-22",
        "title": TITLE,
        "markdown": MARKDOWN,
        "selected_property_id": "id1",
        "selected_property_name": "テスト",
        "char_count": 10,
        "candidates": [],
        "headline_kind": "drop",
    }
    (publish_dir / NOTE_JSON_NAME).write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    (publish_dir / NOTE_MD_NAME).write_text(MARKDOWN, encoding="utf-8")


def test_normalize_session_cookie_accepts_raw_or_named_value() -> None:
    assert normalize_session_cookie("abc123") == "abc123"
    assert normalize_session_cookie("_note_session_v5=abc123; Path=/") == "abc123"
    assert normalize_session_cookie("bad cookie") == ""


def test_publish_endpoints_are_rejected() -> None:
    with pytest.raises(RuntimeError, match="not allowed"):
        assert_draft_only_endpoint("PUT", "/api/v1/text_notes/1")
    with pytest.raises(RuntimeError, match="publish"):
        assert_draft_only_endpoint("POST", "/api/v2/notes/nxxx/change_status")


def test_skip_when_cookie_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(SESSION_COOKIE_ENV, raising=False)
    _write_draft(tmp_path)
    status = post_daily_note_draft(tmp_path)
    assert status.result == RESULT_SKIPPED_NO_COOKIE
    saved = json.loads((tmp_path / STATUS_JSON_NAME).read_text(encoding="utf-8"))
    assert saved["publish"] is False
    assert "NOTE_SESSION_COOKIE" in saved["reason"]
    assert (tmp_path / NOTE_MD_NAME).read_text(encoding="utf-8") == MARKDOWN


def test_skip_when_draft_missing(tmp_path: Path) -> None:
    status = post_daily_note_draft(tmp_path)
    assert status.result == RESULT_SKIPPED_NO_DRAFT


def test_successful_draft_save_never_publishes(tmp_path: Path) -> None:
    _write_draft(tmp_path)
    client = FakeNoteClient(
        {
            ("GET", "/api/v2/current_user"): (200, {"data": {"id": 1, "urlname": "me"}}),
            ("POST", "/api/v1/text_notes"): (201, {"data": {"id": 99, "key": "nabc"}}),
            ("POST", "/api/v1/text_notes/draft_save"): (201, {"data": {"result": True}}),
        }
    )
    status = post_daily_note_draft(tmp_path, client=client)
    assert status.result == RESULT_POSTED_DRAFT
    assert status.note_id == "99"
    assert status.edit_url == "https://note.com/notes/nabc/edit"
    assert status.publish is False
    methods_paths = [(method, path) for method, path, _body, _query in client.calls]
    assert methods_paths == [
        ("GET", "/api/v2/current_user"),
        ("POST", "/api/v1/text_notes"),
        ("POST", "/api/v1/text_notes/draft_save"),
    ]
    save_body = client.calls[2][2]
    assert save_body is not None
    assert AUTHOR_PLACEHOLDER in str(save_body["body"])
    assert save_body["name"] == TITLE
    assert client.calls[2][3] == {"id": "99", "is_temp_saved": "true"}
    saved = json.loads((tmp_path / STATUS_JSON_NAME).read_text(encoding="utf-8"))
    dumped = json.dumps(saved, ensure_ascii=False)
    assert "cookie" not in dumped.lower()
    assert saved["publish"] is False


def test_failed_login_does_not_remove_markdown(tmp_path: Path) -> None:
    _write_draft(tmp_path)
    client = FakeNoteClient(
        {
            ("GET", "/api/v2/current_user"): (401, {"error": "login"}),
        }
    )
    status = post_daily_note_draft(tmp_path, client=client, session_cookie="secret-cookie")
    assert status.result == RESULT_FAILED
    assert "secret-cookie" not in status.reason
    assert (tmp_path / NOTE_MD_NAME).exists()
    saved = json.loads((tmp_path / STATUS_JSON_NAME).read_text(encoding="utf-8"))
    assert "secret-cookie" not in json.dumps(saved)


def test_second_run_does_not_create_another_draft(tmp_path: Path) -> None:
    _write_draft(tmp_path)
    digest = content_sha256(TITLE, MARKDOWN)
    write_post_status(
        tmp_path,
        NotePostStatus(
            snapshot_date="2026-12-23",
            result=RESULT_POSTED_DRAFT,
            reason="posted",
            title=TITLE,
            content_sha256=digest,
            note_id="99",
            note_key="nabc",
            edit_url="https://note.com/notes/nabc/edit",
            posted_at="2026-12-23T07:00:00+09:00",
        ),
    )
    client = FakeNoteClient({})
    status = post_daily_note_draft(tmp_path, client=client)
    assert status.result == RESULT_POSTED_DRAFT
    assert client.calls == []
    assert already_posted(
        json.loads((tmp_path / STATUS_JSON_NAME).read_text(encoding="utf-8")),
        "2026-12-23",
        digest,
    )


def test_missing_author_placeholder_blocks_post() -> None:
    client = FakeNoteClient({})
    with pytest.raises(RuntimeError, match="著者コメント"):
        create_note_draft(client, title=TITLE, markdown="本文だけ")


def test_load_local_env_does_not_override_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text("NOTE_SESSION_COOKIE=from-file\n", encoding="utf-8")
    monkeypatch.setenv(SESSION_COOKIE_ENV, "from-env")
    load_local_env(env_path)
    assert os.environ[SESSION_COOKIE_ENV] == "from-env"
    monkeypatch.delenv(SESSION_COOKIE_ENV, raising=False)
    load_local_env(env_path)
    assert os.environ[SESSION_COOKIE_ENV] == "from-file"


def test_cli_returns_zero_when_posting_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_draft(tmp_path)
    monkeypatch.delenv(SESSION_COOKIE_ENV, raising=False)
    monkeypatch.setattr(
        "sys.argv",
        ["post_note_draft.py", "--out-dir", str(tmp_path)],
    )
    assert post_note_draft_main() == 0
    saved = json.loads((tmp_path / STATUS_JSON_NAME).read_text(encoding="utf-8"))
    assert saved["result"] == RESULT_SKIPPED_NO_COOKIE
    assert (tmp_path / NOTE_MD_NAME).exists()
