"""示教录制（demonstration recording）。

你亲手把流程做一遍，录制器在每次点击的瞬间自动"打标"：

1. 取**点击前**的屏幕快照（后台线程持续缓存，所以拿到的是按钮还在屏幕上的那一帧）；
2. OCR 找出点击位置的文字 → 存为**文字锚点**（回放时重新 OCR 定位，窗口移动/换分辨率都不怕）；
3. 裁剪点击周边小图 → 存为**图像模板**（文字找不到时自动兜底）；
4. 记录**归一化坐标**（最后兜底）+ 点击瞬间的**前台应用**（应用变化时自动补"切换应用"步骤）。

按键会被整理：连续打字合并成一个"输入文本"步骤，回车/Cmd 组合键转成 hotkey 步骤，
连续滚动合并成一个滚动步骤。录完直接得到一条三重定位兜底、可参数化、可被 AI
当技能调用的流程。

输入法（拼音打中文）的处理：键盘监听只能看到拼音按键，最终汉字只存在于
输入框里。所以录制期间后台用辅助功能 API 每 0.25s 读一次**焦点输入框的内容**；
停止时如果发现"打的全是字母、输入框里出现了中文"，自动用真实中文替换拼音。
个别应用不暴露辅助功能文本时退回拼音原文，请在步骤里手工改（或改成 {{变量}}）。
"""
from __future__ import annotations

import queue
import threading
import time
from typing import Any, Optional

from .models import RecorderStatus, Step, Target

# 点击周边裁剪模板的半径（逻辑点，乘以 Retina scale 得到像素）
_TPL_HALF_W_PTS = 64
_TPL_HALF_H_PTS = 30
# OCR 文字锚点：点击点到文字框的最大距离（逻辑点）
_ANCHOR_MAX_DIST_PTS = 36
# 文字太长就不当锚点（整段文章不适合做按钮标签）
_ANCHOR_MAX_CHARS = 60
# 两次点击间隔小于该值且位置接近 → 合并为双击
_DOUBLE_CLICK_GAP = 0.45
_DOUBLE_CLICK_DIST_PTS = 6.0
# 操作间隔超过该值才插入"等待"步骤（拟人化引擎自己会加小停顿）
_WAIT_THRESHOLD = 3.0
# 触控板惯性滚动会产生上百个小事件，合并后的滚动行数要封顶
_SCROLL_CAP = 40
# 这些"应用"上的事件直接丢弃：
# - Dock/程序坞：点它就是切应用手势，回放靠自动生成的"切换应用"步骤；
# - Floatbar：我们自己的悬浮小条
_DROP_APPS = {"dock", "程序坞", "floatbar"}
# 系统伪应用（中英文）：点击保留，但不算"切换到了某应用"
_SYSTEM_APPS = {
    "window server", "windowserver", "systemuiserver",
    "control center", "controlcenter", "控制中心",
    "notification center", "notificationcenter", "通知中心",
    "spotlight", "聚焦",
}


def _front_app_name() -> Optional[str]:
    """前台应用名。优先从窗口列表拿（实时快照）；NSWorkspace 在没有
    NSRunLoop 的后台进程里会返回陈旧值，只作兜底。"""
    try:
        from .windows import frontmost_app_from_windows

        name = frontmost_app_from_windows()
        if name:
            return name
    except Exception:  # noqa: BLE001
        pass
    try:
        from .apps import frontmost_app_name

        return frontmost_app_name()
    except Exception:  # noqa: BLE001
        return None


def _floatbar_pids() -> set[int]:
    """悬浮小条进程 pid（点在它上面的事件要丢弃）。"""
    try:
        from . import config

        pid = int((config.BASE_DIR / "data" / "floatbar.pid").read_text().strip())
        return {pid}
    except Exception:  # noqa: BLE001
        return set()


def _has_cjk(text: str) -> bool:
    return any("一" <= ch <= "鿿" for ch in text or "")


def _read_focused_text() -> Optional[str]:
    """辅助功能 API：读当前键盘焦点元素的文本内容（输入框里的字）。

    这是拿到输入法**最终汉字**的唯一可靠途径——键盘监听只能看到拼音按键。
    应用不支持辅助功能时返回 None（调用方退回拼音原文）。
    """
    try:
        from ApplicationServices import (
            AXUIElementCopyAttributeValue,
            AXUIElementCreateSystemWide,
            kAXFocusedUIElementAttribute,
            kAXValueAttribute,
        )

        err, focused = AXUIElementCopyAttributeValue(
            AXUIElementCreateSystemWide(), kAXFocusedUIElementAttribute, None
        )
        if err != 0 or focused is None:
            return None
        err, value = AXUIElementCopyAttributeValue(focused, kAXValueAttribute, None)
        if err != 0 or value is None:
            return None
        text = str(value)
        return text if text.strip() else None
    except Exception:  # noqa: BLE001
        return None


class ActionRecorder:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: list[dict[str, Any]] = []
        self._recording = False
        self._mouse_listener = None
        self._keyboard_listener = None
        self._started_at = 0.0
        self._last_at = 0.0
        self._mods: set[str] = set()
        self._ignore_app: Optional[str] = None
        # 点击锚点提取在工作线程里做（OCR 较慢，不能阻塞事件监听）
        self._queue: "queue.Queue[Optional[dict]]" = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._drain_fast = threading.Event()   # 停止时置位：剩余点击跳过 OCR，秒级收尾
        # 后台持续缓存屏幕快照（点击前那一帧，OCR 锚点用）。
        # 注意：pynput 回调里绝不能做耗时/objc 调用（事件监听回调慢了会被
        # macOS 静默禁用，之后就什么都录不到），所以这些全在后台线程做，
        # 回调里只读属性 + 入队，应用归属由工作线程解析。
        self._snapshot_stop = threading.Event()
        self._snapshot_thread: Optional[threading.Thread] = None
        self._latest_shot: Any = None
        # 焦点输入框文字采样 [(时间戳, 文本)]：还原输入法打出的最终汉字
        # 来源 1：辅助功能 API 周期采样 + 关键按键瞬间补采
        # 来源 2：AX 读不到（微信等自绘界面）→ OCR 输入框区域兜底
        self._ax_samples: list[tuple[float, str]] = []
        self._ax_thread: Optional[threading.Thread] = None
        self._last_click_pts: Optional[tuple[float, float]] = None  # 上次点击=输入框位置
        self._last_key_t = 0.0
        # 网页录制（CDP）：浏览器点击→选择器、网络请求捕获。无 Chrome 调试端口时为 None
        self._webrec: Any = None
        self._web_clicks: list[dict] = []
        self._net_requests: list[dict] = []

    # ------------------------------------------------------------------
    def status(self) -> RecorderStatus:
        with self._lock:
            return RecorderStatus(
                recording=self._recording,
                events=len(self._events),
                pending=self._queue.qsize(),
            )

    def start(self) -> None:
        with self._lock:
            if self._recording:
                return
            self._events = []
            self._recording = True
            self._started_at = time.time()
            self._last_at = self._started_at
            self._mods = set()
        try:
            from pynput import keyboard, mouse
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._recording = False
            raise RuntimeError(f"pynput is unavailable: {exc}") from exc

        # 录制是从控制台（浏览器）里点"开始"的——记下它，转步骤时只裁掉
        # 开头/结尾发生在控制台里的操作（中间的全保留，绝不丢步骤）
        self._ignore_app = _front_app_name()

        # 清空队列 + 启动锚点工作线程
        self._queue = queue.Queue()
        self._drain_fast.clear()
        self._worker = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker.start()
        # 屏幕快照缓存线程（截屏失败不影响录制，只是退化为坐标步骤）
        self._snapshot_stop.clear()
        self._latest_shot = None
        self._snapshot_thread = threading.Thread(target=self._snapshot_loop, daemon=True)
        self._snapshot_thread.start()
        # 焦点文本采样线程（输入法汉字还原；读不到就退回拼音）
        self._ax_samples = []
        self._last_click_pts = None
        self._last_key_t = 0.0
        self._ax_thread = threading.Thread(target=self._ax_loop, daemon=True)
        self._ax_thread.start()

        # 网页录制：Chrome 开了调试端口就挂上 CDP（DOM 选择器 + 网络请求）
        self._webrec = None
        self._web_clicks = []
        self._net_requests = []
        try:
            from .webdriver import WebRecorder, cdp_available

            if cdp_available():
                wr = WebRecorder()
                if wr.start():
                    self._webrec = wr
        except Exception:  # noqa: BLE001
            self._webrec = None

        mod_map = self._modifier_map(keyboard)

        # ⚠️ 以下回调必须极快（只读属性 + 入队），任何耗时调用都可能让
        # macOS 禁用事件监听，导致整段录制无声失败。
        # 事件属于哪个应用由工作线程解析（点击→窗口命中测试，按键→前台应用）。
        def on_click(x: int, y: int, button: object, pressed: bool) -> None:
            if not pressed:
                return
            self._enqueue(
                "click",
                x=int(x),
                y=int(y),
                button=str(button).replace("Button.", ""),
                _shot=self._latest_shot,
            )

        def on_scroll(x: int, y: int, dx: int, dy: int) -> None:
            self._enqueue("scroll", x=int(x), y=int(y), value=int(dy))

        def on_press(key: object) -> None:
            if key in mod_map:
                self._mods.add(mod_map[key])
                return
            if getattr(key, "name", None) == "esc" or str(key) == "Key.esc":
                return  # ESC 留给急停，不录
            char = getattr(key, "char", None)
            if char is not None and char.isprintable():
                label = char
            else:
                label = str(key).replace("Key.", "")
            self._enqueue("key", value=label, mods=sorted(self._mods))

        def on_release(key: object) -> None:
            if key in mod_map:
                self._mods.discard(mod_map[key])

        self._mouse_listener = mouse.Listener(on_click=on_click, on_scroll=on_scroll)
        self._keyboard_listener = keyboard.Listener(on_press=on_press, on_release=on_release)
        self._mouse_listener.start()
        self._keyboard_listener.start()

    def stop(self) -> list[Step]:
        with self._lock:
            was_recording = self._recording
            self._recording = False
        for listener in (self._mouse_listener, self._keyboard_listener):
            if listener:
                try:
                    listener.stop()
                except Exception:  # noqa: BLE001
                    pass
        self._mouse_listener = None
        self._keyboard_listener = None
        if was_recording:
            # 让积压的点击跳过 OCR 快速收尾，再等工作线程退出
            self._drain_fast.set()
            self._queue.put(None)
            if self._worker is not None:
                self._worker.join(timeout=12.0)
            # 兜底：worker 没处理完也绝不丢事件——剩余的直接收走（保坐标，丢锚点）
            try:
                while True:
                    event = self._queue.get_nowait()
                    if event is None:
                        continue
                    event.pop("_shot", None)
                    with self._lock:
                        self._events.append(event)
            except queue.Empty:
                pass
            self._worker = None
            self._snapshot_stop.set()
            self._snapshot_thread = None
            self._drain_fast.clear()
            # 收网页录制：DOM 点击 + 网络请求
            if self._webrec is not None:
                try:
                    self._webrec.stop()
                    self._web_clicks = list(self._webrec.clicks)
                    self._net_requests = self._webrec.network()
                except Exception:  # noqa: BLE001
                    pass
                self._webrec = None
        return self._to_steps()

    def last_network(self) -> list[dict]:
        """上一次录制捕获到的网络请求（XHR/fetch/文档）。"""
        return list(self._net_requests)

    # ------------------------------------------------------------------
    # 事件采集
    # ------------------------------------------------------------------
    @staticmethod
    def _modifier_map(keyboard) -> dict:  # noqa: ANN001
        mapping = {}
        for name, label in (
            ("cmd", "cmd"), ("cmd_l", "cmd"), ("cmd_r", "cmd"),
            ("ctrl", "ctrl"), ("ctrl_l", "ctrl"), ("ctrl_r", "ctrl"),
            ("alt", "alt"), ("alt_l", "alt"), ("alt_r", "alt"), ("alt_gr", "alt"),
            ("shift", "shift"), ("shift_l", "shift"), ("shift_r", "shift"),
        ):
            key = getattr(keyboard.Key, name, None)
            if key is not None:
                mapping[key] = label
        return mapping

    def _enqueue(self, event_type: str, **payload: Any) -> None:
        now = time.time()
        with self._lock:
            if not self._recording:
                return
            delay = now - self._last_at
            self._last_at = now
        self._queue.put({"type": event_type, "delay": round(delay, 3), "t": now, **payload})

    def _snapshot_loop(self) -> None:
        while not self._snapshot_stop.is_set():
            try:
                from .capture import capture_screen

                self._latest_shot = capture_screen()
            except Exception:  # noqa: BLE001
                pass
            self._snapshot_stop.wait(0.35)

    def _ax_loop(self) -> None:
        """每 0.25s 采样一次焦点输入框文本。打拼音的过程中输入框里
        已经是确认后的汉字，停止时用这些采样替换拼音原文。"""
        while not self._snapshot_stop.is_set():
            if self._recording:
                text = _read_focused_text()
                if text and len(text) <= 500:
                    samples = self._ax_samples
                    if not samples or samples[-1][1] != text:
                        samples.append((time.time(), text))
                        if len(samples) > 400:
                            del samples[:100]
            self._snapshot_stop.wait(0.25)

    def _worker_loop(self) -> None:
        while True:
            event = self._queue.get()
            if event is None:
                return
            try:
                event["app"] = self._resolve_app(event)
            except Exception:  # noqa: BLE001
                event.setdefault("app", None)
            try:
                self._maybe_sample_text(event)
            except Exception:  # noqa: BLE001
                pass
            if event["type"] == "click":
                try:
                    self._attach_anchor(event, fast=self._drain_fast.is_set())
                except Exception:  # noqa: BLE001
                    pass  # 打标失败 → 退化为坐标步骤
                event.pop("_shot", None)
                self._last_click_pts = (float(event["x"]), float(event["y"]))
            with self._lock:
                self._events.append(event)

    # ------------------------------------------------------------------
    # 输入法汉字采样（AX 优先，OCR 兜底）
    # ------------------------------------------------------------------
    def _maybe_sample_text(self, event: dict) -> None:
        """在关键时刻采样"输入框里现在是什么字"：

        - 空格/回车：输入法确认选字/发送的瞬间；
        - 打字后 3 秒内的点击：可能是点"发送"按钮（没按回车的发送方式）。

        先用辅助功能 API 读焦点元素；读不到（微信等自绘界面）就 OCR
        上一次点击位置附近的横条（通常就是输入框那一行）。"""
        ts = float(event.get("t") or time.time())
        etype = event["type"]
        if etype == "key":
            value = str(event.get("value", ""))
            is_confirm = value in ("space", "enter")
            self._last_key_t = ts
            if not is_confirm:
                return
        elif etype == "click":
            if ts - self._last_key_t > 3.0:
                return  # 点击前没在打字，与输入内容无关
        else:
            return

        got_cjk = False
        text = _read_focused_text()
        if text and len(text) <= 500:
            self._ax_samples.append((ts, text))
            got_cjk = _has_cjk(text)
        if not got_cjk:
            self._sample_input_text_ocr(ts)

    def _sample_input_text_ocr(self, ts: float) -> None:
        """OCR 兜底：识别「上一次点击位置」附近的横条（输入光标所在行）。
        微信这类不暴露辅助功能文本的应用全靠它。"""
        click = self._last_click_pts
        shot = self._latest_shot
        if click is None or shot is None:
            return
        try:
            from .ocr import recognize

            lines = recognize(shot)
        except Exception:  # noqa: BLE001
            return
        s = shot.scale
        cx, cy = click[0] * s, click[1] * s
        x_lo, x_hi = cx - 80.0 * s, cx + 520.0 * s
        y_lo, y_hi = cy - 30.0 * s, cy + 30.0 * s
        hits: list[tuple[float, str]] = []
        for line in lines:
            x, y, w, h = line.box_px
            mx, my = x + w / 2, y + h / 2
            if x_lo <= mx <= x_hi and y_lo <= my <= y_hi:
                hits.append((x, line.text.strip()))
        if not hits:
            return
        text = "".join(t for _, t in sorted(hits) if t).strip()
        if text and len(text) <= 500 and _has_cjk(text):
            self._ax_samples.append((ts, text))

    def _resolve_app(self, event: dict) -> Optional[str]:
        """事件属于哪个应用。

        点击/滚动：**现查**窗口列表（几毫秒）做命中测试——点在哪个应用的
        窗口上就算哪个应用。两个不能用的方案都踩过坑：
        - 问"前台应用是谁"：点击微信窗口把它带到前台的那一瞬间，前台还是
          上一个应用（被识别成谷歌）；
        - 用点击前缓存的窗口列表：触控板手势切 Space 后立刻点击，缓存里
          还是旧 Space 的窗口（同样识别成谷歌）。
        现查没有这两个问题：点击带来的置顶不改变"该点上最前的窗口"是谁，
        而手势切换在点击发生前就已完成、新窗口列表立刻可见。
        按键：到达工作线程时焦点早已切换完成，直接取前台应用。
        """
        if event["type"] in ("click", "scroll"):
            try:
                from .windows import app_at_point, list_windows

                owner = app_at_point(
                    float(event["x"]), float(event["y"]),
                    list_windows(), drop_pids=_floatbar_pids(),
                )
                if owner:
                    return owner
            except Exception:  # noqa: BLE001
                pass
        return _front_app_name()

    # ------------------------------------------------------------------
    # 点击打标：文字锚点 + 图像模板 + 归一化坐标
    # ------------------------------------------------------------------
    def _attach_anchor(self, event: dict, fast: bool = False) -> None:
        shot = event.get("_shot")
        if shot is None or (time.time() - getattr(shot, "taken_at", 0)) > 2.0:
            if fast:
                if shot is None:
                    return
            else:
                try:
                    from .capture import capture_screen

                    shot = capture_screen()
                except Exception:  # noqa: BLE001
                    return
        scale = shot.scale
        px, py = event["x"] * scale, event["y"] * scale

        anchor: dict[str, Any] = {
            "center_norm": [px / shot.width_px, py / shot.height_px],
            "scale": scale,
        }

        # 1) OCR：找点击位置的文字（fast=停止收尾中，跳过 OCR 保速度）
        text, box_px = (None, None) if fast else self._text_under_point(shot, px, py)
        if text:
            anchor["text"] = text
            anchor["box_norm"] = [
                box_px[0] / shot.width_px, box_px[1] / shot.height_px,
                box_px[2] / shot.width_px, box_px[3] / shot.height_px,
            ]

        # 2) 图像模板：裁点击周边小图（文字框优先，否则固定窗口）
        template_id = self._save_template(shot, px, py, box_px, text)
        if template_id:
            anchor["template_id"] = template_id

        if anchor.get("text") or anchor.get("template_id"):
            event["anchor"] = anchor

    @staticmethod
    def _text_under_point(shot, px: float, py: float):  # noqa: ANN001
        try:
            from .ocr import recognize

            lines = recognize(shot)
        except Exception:  # noqa: BLE001
            return None, None
        scale = shot.scale
        best = None
        best_key = None
        for line in lines:
            text = (line.text or "").strip()
            if not text or len(text) > _ANCHOR_MAX_CHARS:
                continue
            x, y, w, h = line.box_px
            pad = 4.0 * scale
            # 点到框的距离（在框内为 0）
            dx = max(x - px, 0.0, px - (x + w))
            dy = max(y - py, 0.0, py - (y + h))
            dist = (dx * dx + dy * dy) ** 0.5
            if dist > _ANCHOR_MAX_DIST_PTS * scale:
                continue
            inside = dx <= pad and dy <= pad
            # 优先：包含点击点的框 > 距离近的框；同级取面积小的（标签比段落准）
            key = (0 if inside else 1, dist, w * h)
            if best_key is None or key < best_key:
                best, best_key = line, key
        if best is None:
            return None, None
        return best.text.strip(), best.box_px

    @staticmethod
    def _save_template(shot, px: float, py: float, box_px, text):  # noqa: ANN001
        try:
            from PIL import Image

            from .storage import add_template_from_image

            scale = shot.scale
            if box_px is not None:
                pad = 10.0 * max(scale / 2.0, 1.0)
                x1 = box_px[0] - pad
                y1 = box_px[1] - pad
                x2 = box_px[0] + box_px[2] + pad
                y2 = box_px[1] + box_px[3] + pad
            else:
                x1 = px - _TPL_HALF_W_PTS * scale
                y1 = py - _TPL_HALF_H_PTS * scale
                x2 = px + _TPL_HALF_W_PTS * scale
                y2 = py + _TPL_HALF_H_PTS * scale
            h_img, w_img = shot.image.shape[:2]
            x1, y1 = int(max(x1, 0)), int(max(y1, 0))
            x2, y2 = int(min(x2, w_img)), int(min(y2, h_img))
            if x2 - x1 < 12 or y2 - y1 < 12:
                return None
            crop = Image.fromarray(shot.image[y1:y2, x1:x2])
            label = (text or "").strip()[:12] or time.strftime("%H%M%S")
            asset = add_template_from_image(f"示教·{label}", crop)
            return asset.id
        except Exception:  # noqa: BLE001
            return None

    # ------------------------------------------------------------------
    # 事件 → 步骤（纯函数，便于测试）
    # ------------------------------------------------------------------
    @staticmethod
    def _filter_console_events(events: list[dict], ignore: str) -> list[dict]:
        """丢掉发生在控制台（启动录制时的浏览器）里的事件——
        包括点"停止示教"按钮、中途回来看一眼的点击等。
        如果过滤后一个不剩（说明你就是在自动化这个浏览器，或应用归属
        全判错了），则原样保留，绝不返回空。"""
        if not ignore:
            return events
        kept = [e for e in events if (e.get("app") or "").strip().lower() != ignore]
        return kept if kept else events

    @staticmethod
    def _is_browser(app: str) -> bool:
        a = (app or "").lower()
        return any(b in a for b in ("chrome", "chromium", "edge", "brave"))

    def _to_steps(self) -> list[Step]:
        with self._lock:
            events = list(self._events)
            ignore = (self._ignore_app or "").strip().lower()
            web_clicks = list(self._web_clicks)
        events = self._filter_console_events(events, ignore)
        web_used: set[int] = set()

        steps: list[Step] = []
        text_buf: list[str] = []
        buf_span = [0.0, 0.0]   # 本段打字的起止时间（输入法汉字还原用）
        now_t = [0.0]           # 当前正在处理的事件时间（采样窗口的右端）
        current_app: Optional[str] = None
        last_click: Optional[dict] = None  # 双击合并用

        def note_key_time(event: dict) -> None:
            t = float(event.get("t", 0.0) or 0.0)
            if not text_buf:
                buf_span[0] = t
            buf_span[1] = t

        def flush_text() -> None:
            if not text_buf:
                return
            content = "".join(text_buf)
            text_buf.clear()
            corrected = self._ime_corrected(content, buf_span[0], now_t[0])
            if corrected is not None:
                content = corrected
            preview = content if len(content) <= 14 else content[:14] + "…"
            steps.append(Step(name=f"输入「{preview}」", action="input", value=content))

        def add_hotkey(combo: str) -> None:
            flush_text()
            steps.append(Step(name=f"快捷键 {combo}", action="hotkey", value=combo))

        for event in events:
            now_t[0] = float(event.get("t", 0.0) or 0.0)
            app = (event.get("app") or "").strip()
            if app.lower() in _DROP_APPS:
                # 程序坞上的点击就是"切应用"手势本身（悬浮小条同理），丢弃；
                # 回放时由下一个事件自动生成的"切换应用"步骤完成切换
                continue
            if app.lower() in _SYSTEM_APPS:
                app = ""  # 菜单栏/控制中心等系统部件，不算切换到了新应用

            # 操作间隔很久 → 插一个等待（小间隔交给拟人化引擎）
            if steps and event.get("delay", 0) > _WAIT_THRESHOLD:
                flush_text()
                seconds = min(round(float(event["delay"]), 1), 10.0)
                steps.append(Step(name=f"等待 {seconds} 秒", action="wait", value=str(seconds)))

            # 前台应用变化 → 自动补"切换应用"步骤
            if app and app != current_app:
                flush_text()
                last_click = None
                steps.append(Step(name=f"切换到「{app}」", action="app", value=app))
                current_app = app

            etype = event["type"]
            if etype == "click":
                flush_text()
                if self._merge_double_click(steps, last_click, event):
                    last_click = None
                    continue
                # 浏览器里的点击：CDP 拿到了 DOM 选择器 → 记成 web_click（更稳），
                # 视觉锚点作为回放兜底一并存进 target；否则退回纯视觉点击。
                web = None
                if web_clicks and self._is_browser(app):
                    from .webdriver import correlate_click

                    web = correlate_click(web_clicks, float(event.get("t", 0.0) or 0.0),
                                          tol=0.8, used=web_used)
                if web:
                    steps.append(self._web_click_step(event, web))
                else:
                    steps.append(self._click_step(event))
                last_click = {"event": event, "step_index": len(steps) - 1}
            elif etype == "scroll":
                flush_text()
                last_click = None
                amount = int(event.get("value", 0)) * 5
                if steps and steps[-1].action == "scroll" and event.get("delay", 1) <= 1.0:
                    # 触控板惯性滚动是上百个小事件：合并并封顶，回放才不会滚飞
                    prev = int(float(steps[-1].value or "0"))
                    total = max(-_SCROLL_CAP, min(_SCROLL_CAP, prev + amount))
                    steps[-1].value = str(total)
                    steps[-1].name = f"滚动 {steps[-1].value} 行"
                elif amount:
                    amount = max(-_SCROLL_CAP, min(_SCROLL_CAP, amount))
                    steps.append(Step(name=f"滚动 {amount} 行", action="scroll", value=str(amount)))
            elif etype == "key":
                last_click = None
                value = str(event.get("value", ""))
                mods = [m for m in event.get("mods", []) if m != "shift"]
                if mods:
                    if "cmd" in mods and value == "tab":
                        continue  # Cmd+Tab 切应用：由"切换应用"步骤代替
                    add_hotkey("+".join([*mods, value.lower()]))
                elif len(value) == 1:
                    note_key_time(event)
                    text_buf.append(value)
                elif value == "space":
                    note_key_time(event)
                    text_buf.append(" ")
                elif value == "backspace":
                    if text_buf:
                        text_buf.pop()
                    else:
                        add_hotkey("backspace")
                elif value == "enter":
                    add_hotkey("enter")
                else:
                    add_hotkey(value)

        flush_text()
        return steps

    def _ime_corrected(self, raw: str, t0: float, t_end: float) -> Optional[str]:
        """输入法还原：打的全是 ASCII 字母（拼音），而打字期间输入框里
        出现了中文 → 用输入框里的真实文本替换。

        采样窗口 = [开始打字前 0.6s, 触发提交的事件后 0.3s]——右端收得很紧，
        下一段打字的采样绝不会污染上一段。条件也刻意收紧：纯英文输入/
        密码框（读不到或没有中文）绝不会被误替换。"""
        s = raw.strip()
        if len(s) < 2 or not s.isascii() or not any(c.isalpha() for c in s):
            return None
        if t_end <= 0:
            return None
        best: Optional[str] = None
        for ts, text in list(self._ax_samples):
            if t0 - 0.6 <= ts <= t_end + 0.3 and _has_cjk(text):
                best = text   # 采样按时间序，取窗口内最后一个（最完整）
        return best.strip() if best else None

    @staticmethod
    def _merge_double_click(steps: list[Step], last_click: Optional[dict], event: dict) -> bool:
        """两次快速近距点击 → 把上一步改成双击。返回是否已合并。"""
        if not last_click or event.get("delay", 1) > _DOUBLE_CLICK_GAP:
            return False
        prev = last_click["event"]
        if prev.get("button") != event.get("button") or event.get("button") != "left":
            return False
        dx = abs(prev["x"] - event["x"])
        dy = abs(prev["y"] - event["y"])
        if dx > _DOUBLE_CLICK_DIST_PTS or dy > _DOUBLE_CLICK_DIST_PTS:
            return False
        step = steps[last_click["step_index"]]
        step.action = "double_click"  # type: ignore[assignment]
        step.name = step.name.replace("点击", "双击", 1)
        return True

    @classmethod
    def _web_click_step(cls, event: dict, web: dict) -> Step:
        """网页点击步骤：value=CSS 选择器（首选），target=视觉锚点（回放兜底）。
        选择器在回放时失效 → 引擎自动回退到图像/文字/坐标点击。"""
        vision = cls._click_step(event)          # 复用视觉锚点提取
        selector = str(web.get("sel", "")).strip()
        text = (web.get("text") or "").strip()
        label = f"「{text}」" if text else selector[:24]
        return Step(  # type: ignore[arg-type]
            name=f"网页点击 {label}",
            action="web_click",
            value=selector,
            target=vision.target,                # 兜底：图像/文字/坐标
        )

    @staticmethod
    def _click_step(event: dict) -> Step:
        button = event.get("button", "left")
        action = "right_click" if button == "right" else "click"
        anchor = event.get("anchor") or {}
        text = (anchor.get("text") or "").strip()
        template_id = anchor.get("template_id")

        if text or template_id:
            target = Target(
                mode="text" if text else "image",
                text=text or None,
                template_id=template_id,
                recorded_center_norm=anchor.get("center_norm"),
                recorded_box_norm=anchor.get("box_norm"),
                recorded_scale=anchor.get("scale"),
                position_fallback=True,
            )
            label = f"「{text}」" if text else "（图像模板）"
        else:
            target = Target(
                mode="coordinate",
                x=int(event["x"]),
                y=int(event["y"]),
                coordinate_space="pointer",
            )
            label = f"({event['x']}, {event['y']})"
        prefix = "右键" if action == "right_click" else "点击"
        return Step(name=f"{prefix}{label}", action=action, target=target)  # type: ignore[arg-type]
