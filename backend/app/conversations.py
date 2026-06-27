"""对话记忆库：跨会话记住"和谁聊过什么"。

纯视觉方案只能看到屏幕上当前可见的几条消息，AI 个性化回复一翻页就"失忆"。
这里用 SQLite 把对话沉淀下来，三个入口往里写：

- 自动：带 {{联系人}}/{{内容}} 变量的流程运行成功后，发出的消息自动入库
  （main.py 的 /api/run 和 agent 的技能调度都会挂这个钩子）；
- HTTP API：/api/conversations/...，外部大脑（Claude / 自研 Agent）把 OCR
  读到的对方消息写进来；
- MCP 工具：chat_history / log_chat_message，任何 MCP 客户端直接读写。

读出来喂给 AI：agent 在调度/探索前用 brief() 把近期对话拼进提示词，
模型回复就能接得上之前的话茬。

同一条消息在时间窗内重复写入（OCR 反复读屏）会被去重。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from . import config

DB_FILE = config.DATA_DIR / "conversations.db"
ROLES = ("me", "them")
DEDUPE_MINUTES = 30      # 同联系人+同角色+同文本，这个窗口内只记一次


def _connect(db_path: Optional[Path] = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path else DB_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute(
        """CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            contact TEXT NOT NULL,
            role TEXT NOT NULL,
            text TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            created_at TEXT NOT NULL
        )"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_messages_contact ON messages(contact, id)")
    return con


def add_message(
    contact: str,
    role: str,
    text: str,
    source: str = "manual",
    db_path: Optional[Path] = None,
    dedupe_minutes: int = DEDUPE_MINUTES,
) -> bool:
    """追加一条消息。时间窗内的完全重复（OCR 重读）返回 False 不入库。

    role: "me"=用户自己发的，"them"=对方发的。
    source: sent=自动化发送 / ocr=屏幕读取 / manual=手动补录。
    """
    contact = contact.strip()
    text = text.strip()
    if role not in ROLES:
        raise ValueError(f"role 必须是 {ROLES} 之一，收到 {role!r}")
    if not contact or not text:
        raise ValueError("contact 和 text 不能为空")
    now = datetime.now()
    con = _connect(db_path)
    try:
        cutoff = (now - timedelta(minutes=dedupe_minutes)).isoformat(timespec="seconds")
        dup = con.execute(
            "SELECT 1 FROM messages WHERE contact=? AND role=? AND text=? AND created_at>=? LIMIT 1",
            (contact, role, text, cutoff),
        ).fetchone()
        if dup:
            return False
        con.execute(
            "INSERT INTO messages(contact, role, text, source, created_at) VALUES(?,?,?,?,?)",
            (contact, role, text, source, now.isoformat(timespec="seconds")),
        )
        con.commit()
        return True
    finally:
        con.close()


def recent(contact: str, limit: int = 20, db_path: Optional[Path] = None) -> list[dict]:
    """某联系人最近 limit 条消息，按时间正序（旧→新），方便直接拼对话。"""
    con = _connect(db_path)
    try:
        rows = con.execute(
            "SELECT role, text, source, created_at FROM messages "
            "WHERE contact=? ORDER BY id DESC LIMIT ?",
            (contact.strip(), limit),
        ).fetchall()
    finally:
        con.close()
    return [
        {"role": r, "text": t, "source": s, "created_at": ts}
        for r, t, s, ts in reversed(rows)
    ]


def contacts(db_path: Optional[Path] = None) -> list[dict]:
    """所有联系人 + 消息数 + 最后一条，按最近活跃排序。"""
    con = _connect(db_path)
    try:
        rows = con.execute(
            "SELECT contact, COUNT(*), MAX(id) FROM messages GROUP BY contact"
        ).fetchall()
        out = []
        for contact_name, count, last_id in rows:
            last = con.execute(
                "SELECT text, created_at FROM messages WHERE id=?", (last_id,)
            ).fetchone()
            out.append({
                "contact": contact_name,
                "count": count,
                "last_text": last[0],
                "last_at": last[1],
                "_last_id": last_id,
            })
    finally:
        con.close()
    out.sort(key=lambda c: c["_last_id"], reverse=True)
    for c in out:
        c.pop("_last_id")
    return out


def contact_names(db_path: Optional[Path] = None) -> list[str]:
    return [c["contact"] for c in contacts(db_path=db_path)]


def brief(contact: str, limit: int = 12, db_path: Optional[Path] = None) -> str:
    """近期对话的提示词友好摘要：每行「我：…」或「<联系人>：…」。没记录返回空串。"""
    msgs = recent(contact, limit=limit, db_path=db_path)
    if not msgs:
        return ""
    lines = []
    for m in msgs:
        who = "我" if m["role"] == "me" else contact
        lines.append(f"{who}：{m['text']}（{m['created_at'][5:16].replace('T', ' ')}）")
    return "\n".join(lines)


def clear(contact: str, db_path: Optional[Path] = None) -> int:
    """删除某联系人的全部记录，返回删掉的条数。"""
    con = _connect(db_path)
    try:
        cur = con.execute("DELETE FROM messages WHERE contact=?", (contact.strip(),))
        con.commit()
        return cur.rowcount
    finally:
        con.close()
