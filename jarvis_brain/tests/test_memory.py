"""Tests for Archi 1.6 SQLite + FTS5 permanent memory, 7-day recall, '忘掉' deletion, and PII scrubbing."""

from pathlib import Path

from jarvis.brain.memory import MemoryStore


def test_remember_recall_forget_and_pii_redaction(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "mem.db")
    store.remember("work_folder", "D:\\Projects\\Alpha", category="path", importance=5)
    store.remember("coffee_pref", "喜歡早上喝無糖美式咖啡", category="preference", importance=4)

    # English FTS5 search & Chinese substring search
    assert store.recall("Alpha")[0].key == "work_folder"
    assert store.recall("無糖美式")[0].key == "coffee_pref"

    # Newer statement overrides older statement
    store.remember("coffee_pref", "改喝燕麥拿鐵", category="preference", importance=5)
    updated = store.recall("燕麥拿鐵")
    assert len(updated) == 1
    assert updated[0].content == "改喝燕麥拿鐵"

    # Log conversation containing fake PII (phone, address, amount, client name)
    store.log_turn("user", "客戶林志明電話 0912-345-678，地址台北市信義區松仁路100號5樓，報價 128,000 元，記得下週三驗收。")

    # Context summary sent to Google MUST strip phone, address, amount, and client name while keeping non-PII topic
    google_ctx = store.build_context_summary(redact_for_google=True)
    assert "0912-345-678" not in google_ctx
    assert "松仁路100號" not in google_ctx
    assert "128,000" not in google_ctx
    assert "林志明" not in google_ctx
    assert "下週三驗收" in google_ctx

    # True '忘掉' deletes from BOTH permanent memories AND conversation_log
    assert store.forget("燕麥拿鐵") is True
    assert store.recall("燕麥拿鐵") == []
    assert store.forget("下週三驗收") is True
    assert "下週三驗收" not in store.build_context_summary(redact_for_google=True)


def test_habit_learning_and_context_summary(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "mem.db")
    for _ in range(3):
        store.record_habit("open_app", "VS Code", hour=9)
    store.record_habit("open_app", "Spotify", hour=9)

    top = store.get_top_habits(limit=2)
    assert top[0]["target"] == "VS Code"
    assert top[0]["total_count"] == 3

    summary = store.build_context_summary()
    assert "VS Code" in summary
    assert "3 次" in summary
