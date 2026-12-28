"""Tests for SQLite + FTS5 long-term memory and habit tracking."""

from pathlib import Path

from jarvis.brain.memory import MemoryStore


def test_remember_recall_chinese_and_english(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "mem.db")
    store.remember("work_folder", "D:\\Projects\\Alpha", category="path", importance=5)
    store.remember("coffee_pref", "喜歡早上喝無糖美式咖啡", category="preference", importance=4)

    # English FTS5 search
    eng_hits = store.recall("Alpha")
    assert len(eng_hits) == 1
    assert eng_hits[0].key == "work_folder"

    # Traditional Chinese substring fallback search
    zh_hits = store.recall("無糖美式")
    assert len(zh_hits) == 1
    assert zh_hits[0].key == "coffee_pref"

    # Update existing key
    store.remember("coffee_pref", "改喝燕麥拿鐵", category="preference", importance=5)
    updated = store.recall("燕麥拿鐵")
    assert len(updated) == 1
    assert updated[0].importance == 5

    # Forget key
    assert store.forget("coffee_pref") is True
    assert store.recall("燕麥拿鐵") == []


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
    assert "使用 3 次" in summary
