"""Save the daily article as a Note draft. Never publish."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx

from src.note_article import AUTHOR_PLACEHOLDER
from src.note_draft import NOTE_JSON_NAME, NOTE_MD_NAME, load_note_draft
from src.note_html import html_body_length, markdown_to_note_html

JST = ZoneInfo("Asia/Tokyo")
NOTE_BASE_URL = "https://note.com"
SESSION_COOKIE_ENV = "NOTE_SESSION_COOKIE"
SESSION_COOKIE_NAME = "_note_session_v5"
STATUS_JSON_NAME = "note_post_status.json"
STATUS_SCHEMA_VERSION = 1
REQUEST_TIMEOUT_SEC = 30.0
NOTE_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
ALLOWED_ENDPOINTS = frozenset(
    {
        ("GET", "/api/v2/current_user"),
        ("POST", "/api/v1/text_notes"),
        ("POST", "/api/v1/text_notes/draft_save"),
    }
)
PUBLISH_MARKERS = ("publish", "change_status", "free_body")
RESULT_SKIPPED_NO_COOKIE = "skipped_no_cookie"
RESULT_SKIPPED_NO_DRAFT = "skipped_no_draft"
RESULT_POSTED_DRAFT = "posted_draft"
RESULT_FAILED = "failed"
COOKIE_VALUE_PATTERN = re.compile(r"^[A-Za-z0-9%._~+/=-]+$")


class NoteHttp(Protocol):
    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        query: dict[str, str] | None = None,
    ) -> tuple[int, Any, str]:
        ...


@dataclass(frozen=True)
class NotePostStatus:
    snapshot_date: str
    result: str
    reason: str
    title: str
    content_sha256: str
    note_id: str = ""
    note_key: str = ""
    edit_url: str = ""
    posted_at: str = ""
    publish: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": STATUS_SCHEMA_VERSION,
            "snapshot_date": self.snapshot_date,
            "result": self.result,
            "reason": self.reason,
            "title": self.title,
            "content_sha256": self.content_sha256,
            "note_id": self.note_id,
            "note_key": self.note_key,
            "edit_url": self.edit_url,
            "posted_at": self.posted_at,
            "publish": False,
            "remaining_manual_steps": [
                "著者コメントを追記する",
                "内容を確認してから Note 上で公開する",
            ],
        }


class HttpxNoteClient:
    """Authenticated Note client. Cookie stays in headers and is never logged."""

    def __init__(self, session_cookie: str, *, timeout: float = REQUEST_TIMEOUT_SEC) -> None:
        cookie = normalize_session_cookie(session_cookie)
        if not cookie:
            raise ValueError("Note session cookie is empty")
        self._cookie = cookie
        self._timeout = timeout

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        query: dict[str, str] | None = None,
    ) -> tuple[int, Any, str]:
        assert_draft_only_endpoint(method, path)
        url = f"{NOTE_BASE_URL}{path}"
        if query:
            url = f"{url}?{urlencode(query)}"
        headers = {
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
            "User-Agent": NOTE_USER_AGENT,
            "Cookie": f"{SESSION_COOKIE_NAME}={self._cookie}",
        }
        if json_body is not None:
            headers["Content-Type"] = "application/json"
        with httpx.Client(follow_redirects=False, timeout=self._timeout, headers=headers) as client:
            response = client.request(method, url, json=json_body)
        text = response.text or ""
        parsed: Any = None
        try:
            parsed = response.json() if text else None
        except json.JSONDecodeError:
            parsed = None
        return response.status_code, parsed, text


def load_local_env(env_path: Path) -> None:
    """Load KEY=VALUE pairs from a gitignored .env without overriding real env."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        if key and key not in os.environ:
            os.environ[key] = value


def normalize_session_cookie(raw: str) -> str:
    text = (raw or "").strip().strip('"').strip("'")
    if not text:
        return ""
    if SESSION_COOKIE_NAME in text:
        for part in text.split(";"):
            name, _, value = part.strip().partition("=")
            if name == SESSION_COOKIE_NAME:
                text = value.strip()
                break
    if not COOKIE_VALUE_PATTERN.match(text):
        return ""
    return text


def read_session_cookie() -> str:
    return normalize_session_cookie(os.environ.get(SESSION_COOKIE_ENV, ""))


def content_sha256(title: str, markdown: str) -> str:
    payload = f"{title}\n{markdown}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def status_path(publish_dir: Path) -> Path:
    return publish_dir / STATUS_JSON_NAME


def load_post_status(publish_dir: Path) -> dict[str, Any] | None:
    path = status_path(publish_dir)
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return raw if isinstance(raw, dict) else None


def write_post_status(publish_dir: Path, status: NotePostStatus) -> Path:
    path = status_path(publish_dir)
    path.write_text(
        json.dumps(status.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def assert_draft_only_endpoint(method: str, path: str) -> None:
    clean_path = path.split("?", 1)[0]
    lowered = f"{method} {clean_path}".lower()
    if any(marker in lowered for marker in PUBLISH_MARKERS):
        raise RuntimeError("Note publish endpoints are disabled")
    if (method.upper(), clean_path) not in ALLOWED_ENDPOINTS:
        raise RuntimeError(f"Note endpoint is not allowed: {method} {clean_path}")


def already_posted(previous: dict[str, Any] | None, snapshot_date: str, digest: str) -> bool:
    if not previous:
        return False
    return (
        str(previous.get("result") or "") == RESULT_POSTED_DRAFT
        and str(previous.get("snapshot_date") or "") == snapshot_date
        and str(previous.get("content_sha256") or "") == digest
        and previous.get("publish") is not True
    )


def extract_note_ids(payload: Any) -> tuple[str, str]:
    if not isinstance(payload, dict):
        return "", ""
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    note_id = data.get("id", payload.get("id"))
    note_key = data.get("key", payload.get("key", ""))
    return ("" if note_id is None else str(note_id), "" if note_key is None else str(note_key))


def edit_url_for_key(note_key: str) -> str:
    if not note_key:
        return ""
    return f"{NOTE_BASE_URL}/notes/{note_key}/edit"


def _now_jst() -> str:
    return datetime.now(JST).replace(microsecond=0).isoformat()


def _safe_reason(status_code: int, action: str) -> str:
    if status_code in {401, 403}:
        return f"{action}に失敗しました。セッションCookieの期限切れか未ログインの可能性があります"
    if status_code == 422:
        return f"{action}に失敗しました。Note側がリクエストを拒否しました"
    if status_code == 429:
        return f"{action}に失敗しました。アクセスが多すぎます"
    return f"{action}に失敗しました (HTTP {status_code})"


def _session_ok(client: NoteHttp) -> tuple[bool, str]:
    status_code, payload, _text = client.request("GET", "/api/v2/current_user")
    if status_code < 200 or status_code >= 300:
        return False, _safe_reason(status_code, "ログイン確認")
    if isinstance(payload, dict):
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        if data.get("id") or data.get("urlname") or data.get("nickname"):
            return True, ""
    return False, "ログイン確認に失敗しました。セッションCookieを取り直してください"


def create_note_draft(
    client: NoteHttp,
    *,
    title: str,
    markdown: str,
) -> tuple[str, str]:
    if AUTHOR_PLACEHOLDER not in markdown:
        raise RuntimeError("著者コメント枠が本文にないため、下書き保存を止めました")
    body_html = markdown_to_note_html(markdown, title=title)
    if AUTHOR_PLACEHOLDER not in body_html:
        raise RuntimeError("著者コメント枠がHTML変換後に残っていないため、下書き保存を止めました")

    ok, reason = _session_ok(client)
    if not ok:
        raise RuntimeError(reason)

    create_status, created, _created_text = client.request(
        "POST",
        "/api/v1/text_notes",
        json_body={"name": title},
    )
    if create_status < 200 or create_status >= 300:
        raise RuntimeError(_safe_reason(create_status, "下書きの新規作成"))
    note_id, note_key = extract_note_ids(created)
    if not note_id:
        raise RuntimeError("下書きは作成されましたが、記事IDを取得できませんでした")

    save_status, _saved, _saved_text = client.request(
        "POST",
        "/api/v1/text_notes/draft_save",
        query={"id": note_id, "is_temp_saved": "true"},
        json_body={
            "name": title,
            "body": body_html,
            "body_length": html_body_length(body_html),
            "index": True,
            "is_lead_form": False,
        },
    )
    if save_status < 200 or save_status >= 300:
        raise RuntimeError(_safe_reason(save_status, "下書き保存"))
    return note_id, note_key


def post_daily_note_draft(
    publish_dir: Path,
    *,
    client: NoteHttp | None = None,
    session_cookie: str | None = None,
) -> NotePostStatus:
    draft = load_note_draft(publish_dir)
    md_path = publish_dir / NOTE_MD_NAME
    json_path = publish_dir / NOTE_JSON_NAME
    if draft is None or not md_path.exists() or not json_path.exists():
        status = NotePostStatus(
            snapshot_date="",
            result=RESULT_SKIPPED_NO_DRAFT,
            reason="note_draft.md または note_draft.json がありません",
            title="",
            content_sha256="",
        )
        write_post_status(publish_dir, status)
        return status

    markdown = md_path.read_text(encoding="utf-8")
    title = draft.title
    digest = content_sha256(title, markdown)
    previous = load_post_status(publish_dir)
    if already_posted(previous, draft.snapshot_date, digest) and previous is not None:
        status = NotePostStatus(
            snapshot_date=draft.snapshot_date,
            result=RESULT_POSTED_DRAFT,
            reason="同じ日付・同じ本文の下書きは作成済みです",
            title=title,
            content_sha256=digest,
            note_id=str(previous.get("note_id") or ""),
            note_key=str(previous.get("note_key") or ""),
            edit_url=str(previous.get("edit_url") or ""),
            posted_at=str(previous.get("posted_at") or ""),
        )
        write_post_status(publish_dir, status)
        return status

    cookie = normalize_session_cookie(session_cookie) if session_cookie is not None else read_session_cookie()
    if client is None and not cookie:
        status = NotePostStatus(
            snapshot_date=draft.snapshot_date,
            result=RESULT_SKIPPED_NO_COOKIE,
            reason="NOTE_SESSION_COOKIE が未設定のため、Noteへの下書き保存を省略しました",
            title=title,
            content_sha256=digest,
        )
        write_post_status(publish_dir, status)
        return status

    http_client = client or HttpxNoteClient(cookie)
    try:
        note_id, note_key = create_note_draft(http_client, title=title, markdown=markdown)
    except Exception as exc:  # noqa: BLE001 - posting must not break the daily scrape
        status = NotePostStatus(
            snapshot_date=draft.snapshot_date,
            result=RESULT_FAILED,
            reason=_redact_secrets(str(exc), cookie),
            title=title,
            content_sha256=digest,
        )
        write_post_status(publish_dir, status)
        return status

    status = NotePostStatus(
        snapshot_date=draft.snapshot_date,
        result=RESULT_POSTED_DRAFT,
        reason="Noteに下書き保存しました。公開はしていません",
        title=title,
        content_sha256=digest,
        note_id=note_id,
        note_key=note_key,
        edit_url=edit_url_for_key(note_key),
        posted_at=_now_jst(),
    )
    write_post_status(publish_dir, status)
    return status


def _redact_secrets(message: str, cookie: str) -> str:
    text = message or ""
    if cookie:
        text = text.replace(cookie, "[redacted]")
    env_cookie = os.environ.get(SESSION_COOKIE_ENV, "")
    if env_cookie:
        text = text.replace(env_cookie, "[redacted]")
    return text
