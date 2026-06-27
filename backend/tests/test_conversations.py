"""对话记忆库：入库、去重、查询、给 AI 的摘要格式。"""
from __future__ import annotations

import pytest

from app import conversations as conv


@pytest.fixture()
def db(tmp_path):
    return tmp_path / "conversations.db"


def test_add_and_recent_roundtrip(db):
    assert conv.add_message("Alice", "me", "消息甲", source="sent", db_path=db)
    assert conv.add_message("Alice", "them", "消息乙", source="ocr", db_path=db)
    msgs = conv.recent("Alice", db_path=db)
    assert [m["text"] for m in msgs] == ["消息甲", "消息乙"]
    assert msgs[0]["role"] == "me" and msgs[1]["role"] == "them"
    assert all(m["created_at"] for m in msgs)


def test_dedupe_same_message_in_window(db):
    """OCR 反复读屏会看到同一条消息，不应写重。"""
    assert conv.add_message("Alice", "them", "消息丙", db_path=db) is True
    assert conv.add_message("Alice", "them", "消息丙", db_path=db) is False
    assert conv.add_message("Alice", "them", "消息丙？", db_path=db) is True  # 不同文本照常入库
    assert len(conv.recent("Alice", db_path=db)) == 2


def test_recent_respects_limit_and_keeps_chronological_order(db):
    for i in range(30):
        conv.add_message("Alice", "me", f"消息{i}", db_path=db)
    msgs = conv.recent("Alice", limit=5, db_path=db)
    assert [m["text"] for m in msgs] == [f"消息{i}" for i in range(25, 30)]


def test_contacts_summary(db):
    conv.add_message("Alice", "me", "消息己", db_path=db)
    conv.add_message("Alice", "them", "消息辛", db_path=db)
    conv.add_message("张三", "me", "消息癸", db_path=db)
    out = {c["contact"]: c for c in conv.contacts(db_path=db)}
    assert out["Alice"]["count"] == 2
    assert out["Alice"]["last_text"] == "消息辛"
    assert out["张三"]["count"] == 1


def test_brief_is_prompt_friendly(db):
    conv.add_message("Alice", "me", "消息甲", db_path=db)
    conv.add_message("Alice", "them", "消息乙", db_path=db)
    brief = conv.brief("Alice", db_path=db)
    assert "我：消息甲" in brief
    assert "Alice：消息乙" in brief


def test_brief_empty_contact_returns_empty(db):
    assert conv.brief("不存在的人", db_path=db) == ""


def test_invalid_role_rejected(db):
    with pytest.raises(ValueError):
        conv.add_message("Alice", "robot", "hi", db_path=db)


def test_clear_contact(db):
    conv.add_message("Alice", "me", "1", db_path=db)
    conv.add_message("Alice", "me", "2", db_path=db)
    assert conv.clear("Alice", db_path=db) == 2
    assert conv.recent("Alice", db_path=db) == []
