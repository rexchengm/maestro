"""多人自动回复巡逻器：红点分诊 → 白名单 → 记忆回复 → 冷却保护。

无人值守的核心循环（一个后台线程，API 启停）：

1. 切到微信，截屏，在侧栏区域找未读红点（find_unread_badges，
   自带 macOS 红绿灯按钮排除）；
2. **分诊**：红点所在行的名字是否在白名单里？不在 → 完全不碰
   （不点开 = 不清掉红点，留给用户自己看）；
3. 在 → 点开会话，OCR 读聊天面板：先用顶部标题确认"我在和谁说话"
   （防止点串行），再按气泡左右把对方的新消息入对话库；
4. 冷却检查（单人冷却 + 每小时上限，防回复风暴 / 双 bot 互聊）；
5. 取该联系人的对话记忆 + 人设，让大模型生成口语化回复
   （拿不准就 skip，宁可不回不乱回）；
6. 点输入框 → 输入 → 回车发送 → 记入对话库。

几何判定都基于微信窗口实时边界（frontmost_window_bounds），
分割线/左右气泡用窗口宽度的比例，分辨率无关。

安全边界：
- 默认白名单为空，谁都不会被自动回复；
- 群聊/广播红点不在白名单 → 永远跳过；
- 引擎被别的流程占用时本轮直接让路；
- ESC / 鼠标甩右上角的急停在每个执行步骤里照常生效。
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from . import config

CONFIG_FILE = config.DATA_DIR / "autoreply.json"

DEFAULTS: dict = {
    "contacts": {},            # {"Alice": {"persona": "朋友，语气随意"}}
    "poll_seconds": 15,        # 没红点时多久巡一轮
    "cooldown_seconds": 45,    # 同一联系人两次自动回复的最小间隔
    "max_replies_per_hour": 12,
    "history_limit": 12,       # 注入回复模型的历史条数
}

# ---------------------------------------------------------------------
# 平台布局预设
#
# 红点检测是纯视觉的（颜色+形状），不挑平台；平台差异全在"窗口几何"：
# 侧栏分割线在哪、气泡左右怎么分、标题带和输入区多高。把这些抽成
# 可替换的布局预设，节点上写个名字（如"自定义平台名"）即可切换；
# 比例没标定过的平台，在 autoreply.json 的 "layouts" 里加一条就行，
# 不用改代码。所有值都是窗口宽高的比例或点值，分辨率无关。
# ---------------------------------------------------------------------
LAYOUTS: dict[str, dict] = {
    "微信": {
        "divider": 0.27,          # 侧栏/聊天面板分割线 ≈ 窗口宽度比例
        "me_side": 0.58,          # 气泡中心超过此比例 → 自己发的（右侧）
        "header_pts": 70.0,       # 窗口顶部找会话标题的带高
        "input_strip_pts": 110.0, # 窗口底部输入区带高（不算气泡）
        "row_band_pts": 28.0,     # 红点↔侧栏名字的同行判定带宽（≤半行距）
        "input_x": 0.62,          # 点输入框的横向位置（窗口宽度比例）
        "input_y_offset": 55.0,   # 点输入框距窗口底部的距离（点）
    },
}
DEFAULT_LAYOUT = "微信"


def get_layout(name: str = "") -> dict:
    """取布局预设：内置 → autoreply.json 的 layouts 覆盖/新增 → 默认微信。"""
    base = dict(LAYOUTS[DEFAULT_LAYOUT])
    key = (name or "").strip() or DEFAULT_LAYOUT
    if key in LAYOUTS:
        base.update(LAYOUTS[key])
    custom = load_config().get("layouts", {})
    if isinstance(custom, dict) and key in custom and isinstance(custom[key], dict):
        base.update(custom[key])
    return base


# 兼容旧引用的默认值（= 微信布局）
DIVIDER_RATIO = LAYOUTS["微信"]["divider"]
ME_SIDE_RATIO = LAYOUTS["微信"]["me_side"]
HEADER_BAND_PTS = LAYOUTS["微信"]["header_pts"]
INPUT_STRIP_PTS = LAYOUTS["微信"]["input_strip_pts"]
ROW_BAND_PTS = LAYOUTS["微信"]["row_band_pts"]
PENDING_TTL = 600.0      # 待回条目最多保留 10 分钟


# ---------------------------------------------------------------------
# 纯逻辑（可单测）
# ---------------------------------------------------------------------
def match_badges_to_contacts(
    badges_px: list[tuple[float, float, float, float]],
    texts: list[tuple[str, float, float]],
    whitelist: list[str],
    scale: float,
    band: float = ROW_BAND_PTS,
) -> list[tuple[str, tuple[float, float]]]:
    """红点（px 框）↔ 侧栏联系人名（点坐标）按行配对。

    返回 [(联系人, 点击坐标点)]，点击坐标用名字文本的中心（点行即开会话）。
    只认白名单里的精确名字；同一联系人多个红点去重。
    """
    names = [
        (t, cx, cy) for (t, cx, cy) in texts
        if t.strip() in {w.strip() for w in whitelist}
    ]
    hits: dict[str, tuple[float, float]] = {}
    for (bx, by, bw, bh) in badges_px:
        bcy = (by + bh / 2) / scale
        best: tuple[float, str, float, float] | None = None
        for (t, cx, cy) in names:
            dy = abs(cy - bcy)
            if dy <= band and (best is None or dy < best[0]):
                best = (dy, t.strip(), cx, cy)
        if best is not None and best[1] not in hits:
            hits[best[1]] = (best[2], best[3])
    return [(name, pt) for name, pt in hits.items()]


_JUNK_PATTERNS = (
    re.compile(r"^[\d:：\s]+$"),                      # 22:03 / 9:5
    re.compile(r"^(昨天|今天|前天|星期[一二三四五六日天])"),  # 时间戳行
    re.compile(r"^\d{1,2}月\d{1,2}日"),
)


def _is_junk(text: str) -> bool:
    t = text.strip()
    if len(t) <= 1:
        return True
    return any(p.match(t) for p in _JUNK_PATTERNS)


def split_bubbles(
    texts: list[tuple[str, float, float]],
    win_bounds: tuple[float, float, float, float],
    whitelist: list[str],
    layout: Optional[dict] = None,
) -> dict:
    """聊天面板解析：{"title": 白名单联系人或 None, "them": [...], "me": [...]}。

    - title：窗口顶部标题带里出现的白名单名字（确认点开的是谁）；
    - them/me：分割线右侧、标题带以下、输入区以上的文本按左右分类，
      时间戳/单字符等杂质过滤，保持纵向顺序；
    - layout：平台布局预设（get_layout），默认微信。
    """
    lay = layout or LAYOUTS[DEFAULT_LAYOUT]
    wx, wy, ww, wh = win_bounds
    divider = wx + ww * lay["divider"]
    me_line = wx + ww * lay["me_side"]
    top = wy + lay["header_pts"]
    bottom = wy + wh - lay["input_strip_pts"]
    wanted = {w.strip() for w in whitelist}

    title: Optional[str] = None
    rows: list[tuple[float, str, bool]] = []   # (cy, text, is_me)
    for (t, cx, cy) in texts:
        if cx <= divider:
            continue
        if cy <= top:
            if title is None and t.strip() in wanted:
                title = t.strip()
            continue
        if cy >= bottom or _is_junk(t):
            continue
        rows.append((cy, t.strip(), cx >= me_line))
    rows.sort(key=lambda r: r[0])
    return {
        "title": title,
        "them": [t for (_y, t, me) in rows if not me],
        "me": [t for (_y, t, me) in rows if me],
        # 最后一条可见气泡是谁说的：只有对方收尾才需要回，防止重复回复
        "last_role": ("me" if rows[-1][2] else "them") if rows else None,
    }


class CooldownTracker:
    """单人冷却 + 每小时条数上限（防回复风暴 / 两个 bot 互聊死循环）。"""

    def __init__(self, cooldown_seconds: float, max_per_hour: int,
                 now: Callable[[], float] = time.time) -> None:
        self.cooldown = cooldown_seconds
        self.max_per_hour = max_per_hour
        self._now = now
        self._stamps: dict[str, list[float]] = {}

    def allow(self, contact: str) -> bool:
        t = self._now()
        stamps = [s for s in self._stamps.get(contact, []) if t - s < 3600]
        self._stamps[contact] = stamps
        if stamps and t - stamps[-1] < self.cooldown:
            return False
        return len(stamps) < self.max_per_hour

    def stamp(self, contact: str) -> None:
        self._stamps.setdefault(contact, []).append(self._now())


def chat_needs_reply(fresh: int, last_role: Optional[str],
                     db_last_role: Optional[str]) -> bool:
    """这个会话当前需要回吗？

    必须对方收尾（last_role=them）才考虑回；在此前提下：
    - 有新入库的消息 → 回；
    - 没有新消息，但对话库里最后一条也是对方 → 说明欠着没回（比如上一轮
      撞上冷却期）→ 回。
    对话库做仲裁是为了防 OCR 漏识别自己的气泡导致重复回复。
    """
    if last_role != "them":
        return False
    return fresh > 0 or db_last_role == "them"


def step_whitelist(value: str) -> list[str]:
    """节点参数里的白名单：逗号/顿号分隔；留空 → 用自动回复配置的联系人。"""
    raw = (value or "").strip()
    if raw:
        return [p.strip() for p in re.split(r"[,，、]", raw) if p.strip()]
    return list(load_config()["contacts"].keys())


def texts_pts(lines, scale: float) -> list[tuple[str, float, float]]:
    """OCR 行 → (文本, 中心x, 中心y)，逻辑点坐标。"""
    out = []
    for line in lines:
        x, y, w, h = line.box_px
        out.append((line.text, (x + w / 2) / scale, (y + h / 2) / scale))
    return out


def sidebar_region(shot, app_name: str = "微信",
                   layout: Optional[dict] = None) -> Optional[tuple[float, float, float, float]]:
    """把红点搜索限制在目标应用窗口左侧（侧栏）区域，归一化到整屏。"""
    lay = layout or LAYOUTS[DEFAULT_LAYOUT]
    try:
        from .windows import frontmost_window_bounds

        bounds = frontmost_window_bounds(app_name)
        if not bounds:
            return None
        wx, wy, ww, wh = bounds
        sw = shot.width_px / shot.scale
        sh = shot.height_px / shot.scale
        return (max(wx, 0) / sw, max(wy, 0) / sh,
                min(ww * (lay["divider"] + 0.05), sw) / sw, min(wh, sh) / sh)
    except Exception:  # noqa: BLE001
        return None


def input_click_point(win_bounds: tuple[float, float, float, float],
                      layout: Optional[dict] = None) -> tuple[float, float]:
    """聊天输入框的点击坐标（窗口相对定位）。"""
    lay = layout or LAYOUTS[DEFAULT_LAYOUT]
    wx, wy, ww, wh = win_bounds
    return (wx + ww * lay["input_x"], wy + wh - lay["input_y_offset"])


# 引擎节点（ai_reply）共用的全局冷却器：跨流程运行持续生效
_engine_cd: CooldownTracker | None = None
_engine_cd_params: tuple = ()


def engine_cooldown(cfg: dict) -> CooldownTracker:
    global _engine_cd, _engine_cd_params
    params = (cfg["cooldown_seconds"], cfg["max_replies_per_hour"])
    if _engine_cd is None or _engine_cd_params != params:
        _engine_cd = CooldownTracker(*params)
        _engine_cd_params = params
    return _engine_cd


def load_config(path: Optional[Path] = None) -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))   # 深拷贝默认值
    p = path or CONFIG_FILE
    if p.exists():
        try:
            cfg.update(json.loads(p.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            pass
    return cfg


def save_config(cfg: dict, path: Optional[Path] = None) -> dict:
    p = path or CONFIG_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    merged = json.loads(json.dumps(DEFAULTS))
    merged.update(cfg)
    p.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return merged


# ---------------------------------------------------------------------
# 巡逻器本体
# ---------------------------------------------------------------------
class AutoReplyPatrol:
    def __init__(self, runner) -> None:
        self.runner = runner
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._cooldown: CooldownTracker | None = None
        self._pending: dict[str, float] = {}
        self.stats: dict = {"cycles": 0, "replies": 0, "skips": 0,
                            "last_cycle": None, "last_reply": None, "last_error": None}

    # -- 生命周期 -------------------------------------------------------
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running():
            raise RuntimeError("自动回复巡逻已在运行")
        cfg = load_config()
        if not cfg["contacts"]:
            raise RuntimeError("白名单为空：先在 /api/autoreply/config 里配置要自动回复的联系人")
        from . import ai
        if not ai.available():
            raise RuntimeError("没有配置大模型 API Key，无法生成回复")
        self._stop.clear()
        self._cooldown = CooldownTracker(cfg["cooldown_seconds"], cfg["max_replies_per_hour"])
        self._pending: dict[str, float] = {}   # 冷却期欠下的回复：联系人 → 记账时间
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> dict:
        cfg = load_config()
        return {
            "running": self.is_running(),
            "watching": sorted(cfg["contacts"].keys()),
            "poll_seconds": cfg["poll_seconds"],
            "pending": sorted(self._pending.keys()),
            **self.stats,
        }

    # -- 主循环 ---------------------------------------------------------
    def _loop(self) -> None:
        log = self.runner._log
        cfg = load_config()
        log("info", f"🛡 自动回复巡逻启动：盯 {('、'.join(cfg['contacts']) or '（空）')}，"
                    f"每 {cfg['poll_seconds']}s 一轮。期间请把屏幕交给自动化。")
        while not self._stop.is_set():
            try:
                cfg = load_config()
                self._cycle(cfg)
            except Exception as exc:  # noqa: BLE001
                self.stats["last_error"] = str(exc)
                log("warn", f"🛡 本轮巡逻异常（继续下一轮）：{exc}")
            self._stop.wait(max(cfg["poll_seconds"], 5))
        log("info", "🛡 自动回复巡逻已停止")

    def _cycle(self, cfg: dict) -> None:
        """一轮巡逻。核心原则：**每动一次屏幕就重新截屏**，绝不用旧坐标点击。

        每个小回合三件事按优先级做一件，然后重截屏进下一回合：
        A. 当前打开的会话有新内容/欠回复 → 直接在里面回（同一联系人连发的
           第二条不会出红点——消息进的是已打开窗口，自动算已读，只能这样补）；
        B. 侧栏有白名单红点 → 只点开**一个**（点完会话内容变了、侧栏会重排，
           老坐标全部作废，所以剩下的留给下一回合用新截图处理）；
        C. 待回队列里有人冷却结束 → 用搜索打开他的会话（下一回合 A 接手）。
        """
        from .capture import capture_screen
        from .matcher import find_unread_badges
        from .ocr import recognize
        from .windows import frontmost_window_bounds

        self.stats["cycles"] += 1
        self.stats["last_cycle"] = time.strftime("%H:%M:%S")
        if self.runner.status().running:
            return                       # 引擎被别的流程占用，本轮让路

        whitelist = list(cfg["contacts"].keys())
        if not whitelist:
            return
        if not self._activate_wechat():
            return

        handled: set[str] = set()        # 本轮已处理/已放弃的联系人
        clicked: set[str] = set()        # 本轮已点开过的（防点击循环）
        for _round in range(4):          # 一轮最多推进 4 个会话
            if self._stop.is_set():
                return
            shot = capture_screen()
            texts = self._texts_pts(recognize(shot), shot.scale)
            bounds = frontmost_window_bounds("微信")

            # A. 当前打开的会话
            if bounds:
                parsed = split_bubbles(texts, bounds, whitelist)
                title = parsed["title"]
                if title and title not in handled:
                    acted = self._reply_in_open_chat(title, parsed, bounds, cfg)
                    handled.add(title)
                    if acted:
                        continue         # 屏幕变了，重截屏再看

            # B. 红点分诊：一次只点一个，下一回合用新截图确认身份并回复
            badges = find_unread_badges(shot.image, shot.scale,
                                        region_norm=self._sidebar_region(shot))
            hits = [
                (c, pt) for c, pt in
                match_badges_to_contacts(badges, texts, whitelist, shot.scale)
                if c not in handled and c not in clicked
            ]
            if hits:
                contact, (cx, cy) = hits[0]
                self.runner._log("info", f"🛡 「{contact}」有未读，点开会话…")
                clicked.add(contact)
                self._step("click", name=f"打开{contact}会话", x=int(cx), y=int(cy))
                time.sleep(0.9)
                continue                 # 身份确认交给下一回合的 A（新截图）

            # C. 冷却结束的欠账：主动开会话补回
            contact = self._next_pending(handled)
            if contact and contact not in clicked:
                self.runner._log("info", f"🛡 冷却结束，回头处理「{contact}」欠下的回复…")
                clicked.add(contact)
                if self._open_via_search(contact):
                    continue
                handled.add(contact)
                continue
            return                       # 没事可做，本轮结束

    # -- 在已打开的会话里读消息并回复 -----------------------------------
    def _reply_in_open_chat(self, contact: str, parsed: dict, bounds, cfg: dict) -> bool:
        """返回 True = 本回合动过屏幕（入库了新消息或发了回复）。"""
        from . import ai, conversations

        log = self.runner._log
        fresh = 0
        for msg in parsed["them"][-6:]:
            if conversations.add_message(contact, "them", msg, source="ocr"):
                fresh += 1
        owed = contact in self._pending
        if fresh:
            log("info", f"🛡 收到「{contact}」新消息 {fresh} 条，最新：{parsed['them'][-1]}")
        elif not owed:
            return False                 # 没新内容也没欠账，这个会话不用管

        if parsed["last_role"] != "them":
            # 最后一条是自己说的 → 对方那几条已经回过了，欠账也一笔勾销
            self._pending.pop(contact, None)
            return False

        assert self._cooldown is not None
        if not self._cooldown.allow(contact):
            self.stats["skips"] += 1
            self._pending[contact] = time.time()   # 记欠账，冷却结束主动补
            log("info", f"🛡 「{contact}」在冷却期/已达每小时上限，记入待回队列")
            return bool(fresh)

        persona = cfg["contacts"].get(contact, {}).get("persona", "")
        brief = conversations.brief(contact, limit=cfg["history_limit"])
        try:
            decision = ai.compose_reply(contact, persona, brief)
        except Exception as exc:  # noqa: BLE001
            log("warn", f"🛡 回复生成失败：{exc}")
            return bool(fresh)
        if decision.get("skip") or not str(decision.get("reply", "")).strip():
            self.stats["skips"] += 1
            self._pending.pop(contact, None)
            log("info", f"🛡 AI 决定不回（{decision.get('reason') or '无需回复'}）")
            return bool(fresh)
        reply = str(decision["reply"]).strip()

        ix, iy = input_click_point(bounds)
        ok = (
            self._step("click", name="点输入框", x=int(ix), y=int(iy)) == "success"
            and self._step("input", name="输入回复", value=reply) == "success"
            and self._step("hotkey", name="发送", value="enter") == "success"
        )
        if not ok:
            log("warn", f"🛡 发送步骤失败，未回复「{contact}」")
            return True
        conversations.add_message(contact, "me", reply, source="sent")
        self._cooldown.stamp(contact)
        self._pending.pop(contact, None)
        self.stats["replies"] += 1
        self.stats["last_reply"] = f"{contact}: {reply}"
        log("success", f"🛡 已自动回复「{contact}」：{reply}")
        return True

    # -- 待回队列 / 搜索开会话 -------------------------------------------
    def _next_pending(self, handled: set[str]) -> Optional[str]:
        now = time.time()
        for contact, ts in list(self._pending.items()):
            if now - ts > PENDING_TTL:
                self._pending.pop(contact, None)
                continue
            if contact in handled:
                continue
            if self._cooldown is not None and self._cooldown.allow(contact):
                return contact
        return None

    def _open_via_search(self, contact: str) -> bool:
        """cmd+f 搜索打开会话（和「微信发消息」技能同款，已实战验证）。"""
        ok = (
            self._step("hotkey", name="打开搜索", value="cmd+f") == "success"
            and self._step("input", name="搜索联系人", value=contact) == "success"
        )
        if not ok:
            return False
        time.sleep(1.2)
        ok = self._step("hotkey", name="进入会话", value="enter") == "success"
        time.sleep(0.9)
        return ok

    # -- 小工具 ----------------------------------------------------------
    def _activate_wechat(self) -> bool:
        try:
            from .apps import activate_app

            ok = activate_app("微信", timeout=6)
            time.sleep(0.7)
            return ok
        except Exception:  # noqa: BLE001
            return False

    def _step(self, action: str, name: str, x: int | None = None,
              y: int | None = None, value: str = "") -> str:
        from .models import AutomationSettings, Step, Target

        step = Step(action=action, name=name, value=value)  # type: ignore[arg-type]
        if x is not None and y is not None:
            step.target = Target(mode="coordinate", x=x, y=y, coordinate_space="pointer")
        self.runner._stop.clear()
        try:
            return self.runner._execute_step_public(step, AutomationSettings(start_delay=0))
        except Exception as exc:  # noqa: BLE001
            self.runner._log("warn", f"🛡 步骤「{name}」异常：{exc}")
            return "error"

    @staticmethod
    def _texts_pts(lines, scale: float) -> list[tuple[str, float, float]]:
        return texts_pts(lines, scale)

    def _sidebar_region(self, shot) -> Optional[tuple[float, float, float, float]]:
        return sidebar_region(shot)
