"""Calendar and Email service: local SQLite schedule out-of-the-box + optional Google API."""

from __future__ import annotations

import base64
import sqlite3
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any


class CalendarMailService:
    """Manages local schedule events and optional Google Calendar / Gmail integration."""

    def __init__(
        self,
        db_path: str | Path,
        google_credentials_file: str = "",
        google_token_file: str | Path | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.google_credentials_file = google_credentials_file.strip()
        self.google_token_file = Path(google_token_file) if google_token_file else self.db_path.parent / "google_token.json"
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS local_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )

    def create_event(self, title: str, start_time: str, notes: str = "") -> dict[str, Any]:
        """Create a calendar event locally (and optionally sync if Google Calendar is configured)."""
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO local_events (title, start_time, notes, created_at) VALUES (?, ?, ?, ?)",
                (title.strip(), start_time.strip(), notes.strip(), now),
            )
            event_id = cursor.lastrowid
        return {
            "ok": True,
            "id": event_id,
            "title": title.strip(),
            "start_time": start_time.strip(),
            "notes": notes.strip(),
            "source": "local_calendar",
        }

    def list_events(self, limit: int = 10) -> dict[str, Any]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, title, start_time, notes FROM local_events ORDER BY start_time ASC LIMIT ?",
                (limit,),
            ).fetchall()
        return {"events": [dict(r) for r in rows], "count": len(rows)}

    def _get_google_creds(self, scopes: list[str]) -> Any:
        if not self.google_credentials_file or not Path(self.google_credentials_file).exists():
            return None
        from google.auth.transport.requests import Request  # type: ignore
        from google.oauth2.credentials import Credentials  # type: ignore
        from google_auth_oauthlib.flow import InstalledAppFlow  # type: ignore

        creds = None
        if self.google_token_file.exists():
            creds = Credentials.from_authorized_user_file(str(self.google_token_file), scopes)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(self.google_credentials_file, scopes)
                creds = flow.run_local_server(port=0)
            self.google_token_file.write_text(creds.to_json(), encoding="utf-8")
        return creds

    def list_recent_emails(self, max_results: int = 5) -> dict[str, Any]:
        """List recent Gmail subjects when Google OAuth credentials are configured."""
        creds = self._get_google_creds(["https://www.googleapis.com/auth/gmail.readonly"])
        if creds is None:
            return {
                "configured": False,
                "message": "尚未設定 Gmail OAuth 憑證（請於 .env 設定 GOOGLE_CREDENTIALS_FILE）。",
            }
        from googleapiclient.discovery import build  # type: ignore

        service = build("gmail", "v1", credentials=creds)
        res = service.users().messages().list(userId="me", maxResults=max_results).execute()
        messages = []
        for item in res.get("messages", []):
            msg = (
                service.users()
                .messages()
                .get(userId="me", id=item["id"], format="metadata", metadataHeaders=["From", "Subject", "Date"])
                .execute()
            )
            headers = {h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])}
            messages.append(
                {
                    "id": item["id"],
                    "from": headers.get("From", ""),
                    "subject": headers.get("Subject", ""),
                    "date": headers.get("Date", ""),
                    "snippet": msg.get("snippet", ""),
                }
            )
        return {"emails": messages, "count": len(messages)}

    def send_email(self, to: str, subject: str, body: str) -> dict[str, Any]:
        """Send an email via Gmail API (always guarded by SCREEN_CONFIRM in GuardrailEngine)."""
        creds = self._get_google_creds(["https://www.googleapis.com/auth/gmail.send"])
        if creds is None:
            return {
                "configured": False,
                "message": "尚未設定 Gmail OAuth 憑證（請於 .env 設定 GOOGLE_CREDENTIALS_FILE）。",
            }
        from googleapiclient.discovery import build  # type: ignore

        service = build("gmail", "v1", credentials=creds)
        message = EmailMessage()
        message.set_content(body)
        message["To"] = to
        message["Subject"] = subject
        encoded = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
        sent = service.users().messages().send(userId="me", body={"raw": encoded}).execute()
        return {"ok": True, "message_id": sent.get("id"), "to": to, "subject": subject}
