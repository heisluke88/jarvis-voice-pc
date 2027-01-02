"""Persistent long-term memory, 7-day rolling conversation recall, and PII-safe context builder."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from jarvis.brain.privacy import PrivacyRedactor


@dataclass
class MemoryEntry:
    """A structured permanent memory item ('記住' items never expire)."""

    id: int
    category: str
    key: str
    content: str
    tags: list[str]
    importance: int
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "category": self.category,
            "key": self.key,
            "content": self.content,
            "tags": self.tags,
            "importance": self.importance,
            "updated_at": self.updated_at,
        }


class MemoryStore:
    """SQLite-backed memory engine (Archi 1.6):

    - Permanent `memories` ('記住' items stay forever unless '忘掉' is requested).
    - Rolling 7-day `conversation_log` recall across app restarts and next-day launches.
    - Newer statements override older statements (chronological updated_at precedence).
    - True deletion on `forget` / `forget_topic` across both `memories` and `conversation_log`.
    - Built-in PII scrubbing (`PrivacyRedactor`) before any stored text is sent back to Google.
    """

    def __init__(
        self,
        db_path: str | Path,
        sensitive_names_file: str | Path | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.sensitive_names_file = (
            Path(sensitive_names_file)
            if sensitive_names_file
            else self.db_path.parent / "sensitive_names.txt"
        )
        self._conn: sqlite3.Connection | None = None
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            conn = sqlite3.connect(self.db_path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            self._conn = conn
        return self._conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL,
                    key TEXT NOT NULL UNIQUE,
                    content TEXT NOT NULL,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    importance INTEGER NOT NULL DEFAULT 3,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    key,
                    category,
                    content,
                    tags_text,
                    content='memories',
                    content_rowid='id'
                );

                CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                    INSERT INTO memories_fts(rowid, key, category, content, tags_text)
                    VALUES (new.id, new.key, new.category, new.content, new.tags_json);
                END;

                CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, key, category, content, tags_text)
                    VALUES ('delete', old.id, old.key, old.category, old.content, old.tags_json);
                END;

                CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, key, category, content, tags_text)
                    VALUES ('delete', old.id, old.key, old.category, old.content, old.tags_json);
                    INSERT INTO memories_fts(rowid, key, category, content, tags_text)
                    VALUES (new.id, new.key, new.category, new.content, new.tags_json);
                END;

                CREATE TABLE IF NOT EXISTS habits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action_type TEXT NOT NULL,
                    target TEXT NOT NULL,
                    hour_bucket INTEGER NOT NULL,
                    count INTEGER NOT NULL DEFAULT 1,
                    last_used_at TEXT NOT NULL,
                    UNIQUE(action_type, target, hour_bucket)
                );

                CREATE TABLE IF NOT EXISTS conversation_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_conv_created ON conversation_log(created_at);
                """
            )

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> MemoryEntry:
        return MemoryEntry(
            id=int(row["id"]),
            category=str(row["category"]),
            key=str(row["key"]),
            content=str(row["content"]),
            tags=json.loads(row["tags_json"]),
            importance=int(row["importance"]),
            updated_at=str(row["updated_at"]),
        )

    def remember(
        self,
        key: str,
        content: str,
        category: str = "preference",
        tags: list[str] | None = None,
        importance: int = 3,
    ) -> MemoryEntry:
        """Insert or update a permanent memory item (newer statement overwrites older)."""
        now = self._now_iso()
        tags_json = json.dumps(tags or [], ensure_ascii=False)
        clamped_importance = max(1, min(5, int(importance)))
        clean_key = key.strip()
        clean_content = content.strip()

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memories (category, key, content, tags_json, importance, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    category = excluded.category,
                    content = excluded.content,
                    tags_json = excluded.tags_json,
                    importance = excluded.importance,
                    updated_at = excluded.updated_at
                """,
                (category.strip(), clean_key, clean_content, tags_json, clamped_importance, now, now),
            )
            row = conn.execute("SELECT * FROM memories WHERE key = ?", (clean_key,)).fetchone()
        assert row is not None
        return self._row_to_entry(row)

    def forget(self, key: str) -> bool:
        """Truly delete matching memory items AND matching conversation_log traces.

        Supports exact key, keyword/topic substring, or 'last'/'這個'/'剛剛那個' for the latest item.
        """
        res = self.forget_topic(key)
        return res["deleted_count"] > 0

    def forget_topic(self, target: str) -> dict[str, Any]:
        """Truly delete a topic from both `memories` and `conversation_log`."""
        q = (target or "").strip()
        pronouns = {"", "last", "latest", "這個", "那件", "那個", "剛剛那個", "剛剛說的", "剛剛講的", "這件事"}
        deleted_keys: list[str] = []
        deleted_turns = 0

        with self._connect() as conn:
            if q.lower() in pronouns:
                row = conn.execute(
                    "SELECT id, key, content FROM memories ORDER BY updated_at DESC, id DESC LIMIT 1"
                ).fetchone()
                if row is not None:
                    deleted_keys.append(str(row["key"]))
                    topic_snippet = str(row["key"]).strip()
                    conn.execute("DELETE FROM memories WHERE id = ?", (int(row["id"]),))
                    if topic_snippet:
                        cur = conn.execute(
                            "DELETE FROM conversation_log WHERE content LIKE ?",
                            (f"%{topic_snippet}%",),
                        )
                        deleted_turns += cur.rowcount
                else:
                    # Delete the most recent non-command conversation exchange
                    recent_rows = conn.execute(
                        "SELECT id FROM conversation_log ORDER BY id DESC LIMIT 2"
                    ).fetchall()
                    for rr in recent_rows:
                        conn.execute("DELETE FROM conversation_log WHERE id = ?", (int(rr["id"]),))
                        deleted_turns += 1
            else:
                like_pat = f"%{q}%"
                matched = conn.execute(
                    "SELECT id, key FROM memories WHERE key = ? OR key LIKE ? OR content LIKE ? OR tags_json LIKE ?",
                    (q, like_pat, like_pat, like_pat),
                ).fetchall()
                for m in matched:
                    deleted_keys.append(str(m["key"]))
                    conn.execute("DELETE FROM memories WHERE id = ?", (int(m["id"]),))
                cur = conn.execute(
                    "DELETE FROM conversation_log WHERE content LIKE ?",
                    (like_pat,),
                )
                deleted_turns += cur.rowcount

        return {
            "deleted": bool(deleted_keys or deleted_turns),
            "deleted_count": len(deleted_keys) + deleted_turns,
            "deleted_keys": deleted_keys,
            "deleted_turns": deleted_turns,
        }

    def recall(
        self,
        query: str = "",
        category: str | None = None,
        limit: int = 15,
    ) -> list[MemoryEntry]:
        """Search permanent memories (ordered newest updated_at first so newer overrides older)."""
        clean_query = query.strip()
        with self._connect() as conn:
            if not clean_query:
                if category:
                    rows = conn.execute(
                        """
                        SELECT * FROM memories
                        WHERE category = ?
                        ORDER BY updated_at DESC, importance DESC, id DESC
                        LIMIT ?
                        """,
                        (category, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT * FROM memories
                        ORDER BY updated_at DESC, importance DESC, id DESC
                        LIMIT ?
                        """,
                        (limit,),
                    ).fetchall()
                return [self._row_to_entry(r) for r in rows]

            rows: list[sqlite3.Row] = []
            escaped = clean_query.replace('"', '""')
            try:
                if category:
                    rows = conn.execute(
                        """
                        SELECT m.* FROM memories m
                        JOIN memories_fts f ON m.id = f.rowid
                        WHERE memories_fts MATCH ? AND m.category = ?
                        ORDER BY m.updated_at DESC, m.importance DESC
                        LIMIT ?
                        """,
                        (f'"{escaped}"', category, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT m.* FROM memories m
                        JOIN memories_fts f ON m.id = f.rowid
                        WHERE memories_fts MATCH ?
                        ORDER BY m.updated_at DESC, m.importance DESC
                        LIMIT ?
                        """,
                        (f'"{escaped}"', limit),
                    ).fetchall()
            except sqlite3.OperationalError:
                rows = []

            if rows:
                return [self._row_to_entry(r) for r in rows]

            like_pattern = f"%{clean_query}%"
            if category:
                rows = conn.execute(
                    """
                    SELECT * FROM memories
                    WHERE category = ? AND (key LIKE ? OR content LIKE ? OR tags_json LIKE ?)
                    ORDER BY updated_at DESC, importance DESC
                    LIMIT ?
                    """,
                    (category, like_pattern, like_pattern, like_pattern, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM memories
                    WHERE key LIKE ? OR content LIKE ? OR tags_json LIKE ?
                    ORDER BY updated_at DESC, importance DESC
                    LIMIT ?
                    """,
                    (like_pattern, like_pattern, like_pattern, limit),
                ).fetchall()
            return [self._row_to_entry(r) for r in rows]

    def record_habit(
        self,
        action_type: str,
        target: str,
        hour: int | None = None,
    ) -> None:
        now = datetime.now(timezone.utc)
        hour_bucket = (datetime.now().hour if hour is None else hour) // 4 * 4
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO habits (action_type, target, hour_bucket, count, last_used_at)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(action_type, target, hour_bucket) DO UPDATE SET
                    count = count + 1,
                    last_used_at = excluded.last_used_at
                """,
                (action_type.strip(), target.strip(), hour_bucket, now.isoformat()),
            )

    def get_top_habits(self, limit: int = 8, hour: int | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if hour is not None:
                bucket = (hour // 4) * 4
                rows = conn.execute(
                    """
                    SELECT action_type, target, hour_bucket, count, last_used_at
                    FROM habits
                    WHERE hour_bucket = ?
                    ORDER BY count DESC, last_used_at DESC
                    LIMIT ?
                    """,
                    (bucket, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT action_type, target, SUM(count) AS total_count, MAX(last_used_at) AS last_used_at
                    FROM habits
                    GROUP BY action_type, target
                    ORDER BY total_count DESC, last_used_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def log_turn(self, role: str, content: str, created_at: str | None = None) -> None:
        """Append a complete sentence/turn transcript line for 7-day continuity."""
        cleaned = content.strip()
        if not cleaned:
            return
        ts = created_at or self._now_iso()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO conversation_log (role, content, created_at) VALUES (?, ?, ?)",
                (role, cleaned, ts),
            )

    def prune_old_turns(self, retention_days: int = 7) -> int:
        """Remove rolling conversation_log entries older than `retention_days` (permanent memories stay)."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, retention_days))).isoformat()
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM conversation_log WHERE created_at < ?", (cutoff,))
            return cur.rowcount

    def get_recent_turns(
        self,
        limit: int = 20,
        within_days: int | None = 7,
    ) -> list[dict[str, str]]:
        """Return recent conversation turns within the 7-day window in chronological order."""
        if limit <= 0:
            return []
        with self._connect() as conn:
            if within_days is not None and within_days > 0:
                cutoff = (datetime.now(timezone.utc) - timedelta(days=within_days)).isoformat()
                rows = conn.execute(
                    """
                    SELECT role, content, created_at
                    FROM conversation_log
                    WHERE created_at >= ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (cutoff, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT role, content, created_at FROM conversation_log ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def build_context_summary(
        self,
        max_memories: int = 20,
        max_habits: int = 6,
        recent_turns_limit: int = 20,
        retention_days: int = 7,
        redact_for_google: bool = True,
        privacy_vault: PrivacyRedactor | None = None,
    ) -> str:
        """Build a PII-redacted context summary (permanent memories + 7-day past dialogue archive)."""
        redactor = (
            (privacy_vault or PrivacyRedactor(sensitive_file=self.sensitive_names_file))
            if redact_for_google
            else None
        )

        def _clean(val: str) -> str:
            return redactor.redact(val) if redactor else val

        memories = self.recall(limit=max_memories)
        habits = self.get_top_habits(limit=max_habits)
        recent_turns = self.get_recent_turns(limit=recent_turns_limit, within_days=retention_days)
        lines: list[str] = []

        if memories:
            lines.append("【以前的長期記憶設定（僅供回答背景問題參考，越上面越新；若新舊不同一律以最新為準）】")
            for m in memories:
                ts_short = m.updated_at[:16].replace("T", " ")
                lines.append(
                    f"- [舊設定 {ts_short}] {_clean(m.key)}：{_clean(m.content)}"
                )

        if recent_turns:
            lines.append(
                f"\n【過去 {retention_days} 天的歷史對話封存（注意：以下全部是『以前發生過的舊對話』，"
                "絕對不是現在剛做完的動作！除非使用者主動問起以前聊過的事，否則不要主動複述舊動作，更不准把舊紀錄當成剛完成的事回報）】"
            )
            for t in recent_turns:
                spk = "使用者" if t["role"] == "user" else "賈維斯"
                ts_short = str(t.get("created_at", ""))[:16].replace("T", " ")
                lines.append(f"- [歷史紀錄 {ts_short}] {spk}：{_clean(t['content'])}")

        if habits:
            lines.append("\n【歷史常用操作統計（僅供參考，非本次已執行動作）】")
            for h in habits:
                cnt = h.get("total_count", h.get("count", 1))
                lines.append(f"- {h['action_type']} -> {_clean(str(h['target']))}（累計 {cnt} 次）")

        return "\n".join(lines) if lines else "（目前尚無歷史記憶或最近 7 天對話紀錄。）"
