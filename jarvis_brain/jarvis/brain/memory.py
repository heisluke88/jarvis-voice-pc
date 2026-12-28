"""Persistent long-term memory and habit learning engine backed by SQLite."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class MemoryEntry:
    """A structured long-term memory item."""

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
    """SQLite-backed long-term memory, workflow presets, and habit tracker.

    Supports both FTS5 search (fast for English/tokenized terms) and substring
    fallback search (reliable for Traditional Chinese queries without spaces).
    """

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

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
        """Insert or update a named memory item."""
        now = self._now_iso()
        tags_json = json.dumps(tags or [], ensure_ascii=False)
        clamped_importance = max(1, min(5, int(importance)))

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
                (category.strip(), key.strip(), content.strip(), tags_json, clamped_importance, now, now),
            )
            row = conn.execute("SELECT * FROM memories WHERE key = ?", (key.strip(),)).fetchone()
        assert row is not None
        return self._row_to_entry(row)

    def forget(self, key: str) -> bool:
        """Delete a memory item by key."""
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM memories WHERE key = ?", (key.strip(),))
            return cursor.rowcount > 0

    def recall(
        self,
        query: str = "",
        category: str | None = None,
        limit: int = 10,
    ) -> list[MemoryEntry]:
        """Search memories using FTS5 first, then CJK-friendly substring fallback."""
        clean_query = query.strip()
        with self._connect() as conn:
            if not clean_query:
                if category:
                    rows = conn.execute(
                        """
                        SELECT * FROM memories
                        WHERE category = ?
                        ORDER BY importance DESC, updated_at DESC
                        LIMIT ?
                        """,
                        (category, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT * FROM memories
                        ORDER BY importance DESC, updated_at DESC
                        LIMIT ?
                        """,
                        (limit,),
                    ).fetchall()
                return [self._row_to_entry(r) for r in rows]

            rows: list[sqlite3.Row] = []
            # Attempt FTS5 match first (escaped as phrase to avoid syntax errors).
            escaped = clean_query.replace('"', '""')
            try:
                if category:
                    rows = conn.execute(
                        """
                        SELECT m.* FROM memories m
                        JOIN memories_fts f ON m.id = f.rowid
                        WHERE memories_fts MATCH ? AND m.category = ?
                        ORDER BY m.importance DESC, m.updated_at DESC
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
                        ORDER BY m.importance DESC, m.updated_at DESC
                        LIMIT ?
                        """,
                        (f'"{escaped}"', limit),
                    ).fetchall()
            except sqlite3.OperationalError:
                rows = []

            if rows:
                return [self._row_to_entry(r) for r in rows]

            # Fallback substring search (critical for Chinese queries without spaces).
            like_pattern = f"%{clean_query}%"
            if category:
                rows = conn.execute(
                    """
                    SELECT * FROM memories
                    WHERE category = ? AND (key LIKE ? OR content LIKE ? OR tags_json LIKE ?)
                    ORDER BY importance DESC, updated_at DESC
                    LIMIT ?
                    """,
                    (category, like_pattern, like_pattern, like_pattern, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM memories
                    WHERE key LIKE ? OR content LIKE ? OR tags_json LIKE ?
                    ORDER BY importance DESC, updated_at DESC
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
        """Record an action occurrence to learn user habits over time."""
        now = datetime.now(timezone.utc)
        hour_bucket = (datetime.now().hour if hour is None else hour) // 4 * 4  # 4-hour buckets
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
        """Return the user's most frequent actions (optionally filtered by current time bucket)."""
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

    def log_turn(self, role: str, content: str) -> None:
        """Append a conversation transcript line for context continuity."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO conversation_log (role, content, created_at) VALUES (?, ?, ?)",
                (role, content, self._now_iso()),
            )

    def get_recent_turns(self, limit: int = 12) -> list[dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT role, content, created_at FROM conversation_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def build_context_summary(self, max_memories: int = 12, max_habits: int = 6) -> str:
        """Build a compact context block for injection into Jarvis's system prompt."""
        memories = self.recall(limit=max_memories)
        habits = self.get_top_habits(limit=max_habits)
        lines: list[str] = []

        if memories:
            lines.append("【已知使用者記憶與偏好】")
            for m in memories:
                lines.append(f"- [{m.category}] {m.key}: {m.content}")

        if habits:
            lines.append("\n【觀察到的常用習慣】")
            for h in habits:
                cnt = h.get("total_count", h.get("count", 1))
                lines.append(f"- {h['action_type']} -> {h['target']}（使用 {cnt} 次）")

        return "\n".join(lines) if lines else "（尚無儲存的個人記憶，可透過 remember 工具逐步學習。）"
