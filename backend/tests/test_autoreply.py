"""多人自动回复巡逻器的纯逻辑部分：分诊匹配、气泡分类、冷却、配置。"""
from __future__ import annotations

import pytest

from app import autoreply as ar


# ---------------------------------------------------------------------
# 红点 ↔ 白名单联系人 行匹配（坐标都来自 2026-06-11 实测 OCR）
# ---------------------------------------------------------------------
SIDEBAR_TEXTS = [
    ("Alice", 444, 274),
    ("消息甲", 467, 294),       # 预览行，不是名字
    ("小美", 457, 338),
    ("Bob", 444, 403),
    ("消息壬", 472, 422),
]
WHITELIST = ["Alice", "Bob"]


def test_badge_matches_whitelist_row():
    # 红点在 Alice 行（px 坐标，scale=2 → 中心点 (598, 282)）
    badges = [(1180.0, 548.0, 32.0, 32.0)]
    hits = ar.match_badges_to_contacts(badges, SIDEBAR_TEXTS, WHITELIST, scale=2.0)
    assert hits == [("Alice", (444, 274))]


def test_badge_on_non_whitelist_row_ignored():
    # 红点在「小美」行（y≈338pt）→ 不在白名单，忽略
    badges = [(1180.0, 660.0, 32.0, 32.0)]
    assert ar.match_badges_to_contacts(badges, SIDEBAR_TEXTS, WHITELIST, scale=2.0) == []


def test_badge_picks_nearest_name_and_dedupes():
    # 两个红点：一个贴近 Bob 行，一个在 Alice 行；同一联系人只回一次
    badges = [
        (1180.0, 790.0, 32.0, 32.0),   # 中心 y=403pt → Bob
        (1180.0, 548.0, 32.0, 32.0),   # Alice
        (1182.0, 552.0, 30.0, 30.0),   # Alice 行的第二个红点（重复）
    ]
    hits = ar.match_badges_to_contacts(badges, SIDEBAR_TEXTS, WHITELIST, scale=2.0)
    assert ("Bob", (444, 403)) in hits and ("Alice", (444, 274)) in hits
    assert len(hits) == 2


def test_neighbor_row_badge_not_misattributed():
    """红点离名字超过半个行距（±28pt）→ 属于隔壁行，不能归到白名单名下。
    实测行距 64pt：曾因带宽过宽（±45）把相邻行红点误归，引发点错头像。"""
    # 红点中心 y=314pt：距 Alice(274) 40pt、距小美(338) 24pt → 谁都不该匹配 Alice
    badges = [(1180.0, 612.0, 32.0, 32.0)]
    assert ar.match_badges_to_contacts(badges, SIDEBAR_TEXTS, WHITELIST, scale=2.0) == []


# ---------------------------------------------------------------------
# 聊天面板解析：标题确认 + 左右气泡分类 + 杂质过滤
# ---------------------------------------------------------------------
WIN = (330.0, 180.0, 1120.0, 780.0)   # 实测微信窗口（点）
CHAT_TEXTS = [
    ("Alice", 642, 227),                  # 会话标题
    ("22:03", 1046, 391),               # 时间戳 → 过滤
    ("消息乙", 752, 439),      # 左 = 对方
    ("消息丙", 731, 495),            # 左 = 对方
    ("消息丁", 1183, 594),  # 右 = 我
    ("消息戊", 744, 690),        # 左 = 对方
    ("口", 715, 845),                    # 单字符杂质 → 过滤
    ("Alice", 444, 274),                  # 侧栏名字（分割线左侧）→ 不算气泡
    ("昨天 22:25", 577, 401),            # 侧栏时间 → 左侧排除
]


def test_split_bubbles_classifies_sides_and_title():
    out = ar.split_bubbles(CHAT_TEXTS, WIN, WHITELIST)
    assert out["title"] == "Alice"
    assert out["them"] == ["消息乙", "消息丙", "消息戊"]
    assert out["me"] == ["消息丁"]
    assert out["last_role"] == "them"      # 最后一条是对方说的 → 才需要回


def test_split_bubbles_last_role_me_means_nothing_to_reply():
    texts = [
        ("Alice", 642, 227),
        ("消息己", 752, 439),                 # 对方
        ("消息庚", 1183, 594),           # 我（更靠下 = 最后一条）
    ]
    out = ar.split_bubbles(texts, WIN, WHITELIST)
    assert out["last_role"] == "me"


def test_split_bubbles_no_whitelist_title():
    texts = [("陌生人甲", 642, 227), ("消息己", 752, 439)]
    out = ar.split_bubbles(texts, WIN, WHITELIST)
    assert out["title"] is None
    assert out["last_role"] == "them"


def test_junk_filter():
    assert ar._is_junk("22:03")
    assert ar._is_junk("昨天 22:25")
    assert ar._is_junk("星期三")
    assert ar._is_junk("口")
    assert not ar._is_junk("这是一条正常消息")


# ---------------------------------------------------------------------
# 冷却器
# ---------------------------------------------------------------------
def test_cooldown_blocks_within_window():
    clock = {"t": 1000.0}
    cd = ar.CooldownTracker(cooldown_seconds=45, max_per_hour=3, now=lambda: clock["t"])
    assert cd.allow("Alice")
    cd.stamp("Alice")
    assert not cd.allow("Alice")          # 45s 内
    clock["t"] += 50
    assert cd.allow("Alice")              # 冷却过了
    assert cd.allow("Bob")              # 互不影响


def test_cooldown_hourly_cap():
    clock = {"t": 0.0}
    cd = ar.CooldownTracker(cooldown_seconds=1, max_per_hour=2, now=lambda: clock["t"])
    for _ in range(2):
        assert cd.allow("Alice")
        cd.stamp("Alice")
        clock["t"] += 10
    assert not cd.allow("Alice")          # 一小时内最多 2 条
    clock["t"] += 3600
    assert cd.allow("Alice")


# ---------------------------------------------------------------------
# 平台布局预设
# ---------------------------------------------------------------------
def test_get_layout_defaults_to_wechat(monkeypatch):
    monkeypatch.setattr(ar, "load_config", lambda path=None: dict(ar.DEFAULTS))
    lay = ar.get_layout("")
    assert lay["divider"] == 0.27 and lay["me_side"] == 0.58


def test_get_layout_custom_platform_from_config(monkeypatch):
    monkeypatch.setattr(ar, "load_config", lambda path=None: {
        **ar.DEFAULTS,
        "layouts": {"app-b": {"divider": 0.35, "me_side": 0.62, "app": "app-b"}},
    })
    lay = ar.get_layout("app-b")
    assert lay["divider"] == 0.35          # 平台覆盖值
    assert lay["header_pts"] == 70.0       # 没覆盖的继承微信默认
    assert lay["app"] == "app-b"


def test_split_bubbles_respects_custom_layout(monkeypatch):
    monkeypatch.setattr(ar, "load_config", lambda path=None: dict(ar.DEFAULTS))
    # 把"我方线"挪到 0.90：原本算"我"的右侧气泡（x=1183 → 比例 0.76）变成对方
    custom = {**ar.LAYOUTS["微信"], "me_side": 0.90}
    out = ar.split_bubbles(CHAT_TEXTS, WIN, WHITELIST, custom)
    assert "消息丁" in out["them"]
    assert out["me"] == []


def test_input_click_point():
    x, y = ar.input_click_point((330.0, 180.0, 1120.0, 780.0))
    assert x == 330 + 1120 * 0.62 and y == 180 + 780 - 55


# ---------------------------------------------------------------------
# 节点判定逻辑
# ---------------------------------------------------------------------
def test_chat_needs_reply_matrix():
    # 对方收尾 + 有新消息 → 回
    assert ar.chat_needs_reply(1, "them", "them")
    # 对方收尾 + 没新消息但库里欠着（上轮冷却没回）→ 回
    assert ar.chat_needs_reply(0, "them", "them")
    # 对方收尾 + 没新消息且库里最后是我（OCR 漏看了我的气泡）→ 不重复回
    assert not ar.chat_needs_reply(0, "them", "me")
    # 自己收尾 → 永远不回（哪怕有"新"消息——那是 OCR 变体）
    assert not ar.chat_needs_reply(1, "me", "them")
    assert not ar.chat_needs_reply(0, None, None)


def test_step_whitelist_parses_or_falls_back(tmp_path, monkeypatch):
    assert ar.step_whitelist("Alice, Bob、张三") == ["Alice", "Bob", "张三"]
    monkeypatch.setattr(ar, "load_config",
                        lambda path=None: {**ar.DEFAULTS, "contacts": {"Alice": {}}})
    assert ar.step_whitelist("") == ["Alice"]


# ---------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------
def test_config_defaults_and_roundtrip(tmp_path):
    p = tmp_path / "autoreply.json"
    cfg = ar.load_config(path=p)
    assert cfg["contacts"] == {}        # 默认空名单：不会替任何人乱回
    cfg["contacts"]["Alice"] = {"persona": "朋友，随意"}
    ar.save_config(cfg, path=p)
    again = ar.load_config(path=p)
    assert again["contacts"]["Alice"]["persona"] == "朋友，随意"
    assert again["poll_seconds"] >= 5   # 默认值合并进来


# ---------------------------------------------------------------------
# 回复生成的 JSON 解析（不真调大模型）
# ---------------------------------------------------------------------
def test_compose_reply_parses_json(monkeypatch):
    from app import ai

    monkeypatch.setattr(
        ai, "_chat",
        lambda messages, temperature=0.2, retries=1:
            '{"reply":"回复占位","skip":false,"reason":""}',
    )
    out = ai.compose_reply("Alice", "朋友，随意", "我：…\nAlice：…")
    assert out["skip"] is False
    assert out["reply"] == "回复占位"


def test_compose_reply_skip(monkeypatch):
    from app import ai

    monkeypatch.setattr(
        ai, "_chat",
        lambda messages, temperature=0.2, retries=1:
            '{"reply":"","skip":true,"reason":"跳过原因占位"}',
    )
    out = ai.compose_reply("Alice", "朋友", "Alice：[表情]")
    assert out["skip"] is True
