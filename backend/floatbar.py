"""悬浮录制小条（影刀式）。

一个置顶、不抢焦点的小面板，由后端按需启动（也可手动运行）：

    .venv/bin/python floatbar.py

特性：
- NSPanel + NonactivatingPanel：点按钮时**前台应用保持不变**（微信还是前台），
  所以截图里记录的前台应用是对的，自动"切换应用"步骤照常生成；
- 置顶（StatusWindow 层级）+ 跟随所有空间/全屏窗口；
- 点「截图」时小条先隐藏 0.2s 再截，不会出现在截图里；
- 拖动空白处可移动位置；
- 后端关掉后小条会自动退出（健康检查 watchdog）。
"""
from __future__ import annotations

import atexit
import os
import threading
from pathlib import Path

import httpx
import objc
from AppKit import (
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSBackingStoreBuffered,
    NSButton,
    NSBezelStyleRounded,
    NSColor,
    NSFont,
    NSMakeRect,
    NSPanel,
    NSScreen,
    NSStatusWindowLevel,
    NSTextField,
    NSTimer,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
)
from Foundation import NSObject

BACKEND = os.environ.get("RPA_BACKEND", "http://127.0.0.1:8000")
PID_FILE = Path(__file__).resolve().parent / "data" / "floatbar.pid"

W, H = 196, 40


class BarController(NSObject):
    panel = objc.ivar()
    fails = objc.ivar()

    def initWithPanel_(self, panel):
        self = objc.super(BarController, self).init()
        if self is None:
            return None
        self.panel = panel
        self.fails = 0
        return self

    # ---- actions -------------------------------------------------------
    def snap_(self, sender):  # noqa: N802
        """隐藏小条 → 请求后端截图+OCR → 恢复显示。"""
        self.panel.orderOut_(None)

        def work():
            try:
                import time

                time.sleep(0.15)  # 等窗口真正从屏幕上消失再截
                httpx.post(f"{BACKEND}/api/record/snap", timeout=40)
            except Exception:
                pass
            self.performSelectorOnMainThread_withObject_waitUntilDone_(
                "showPanel:", None, False
            )

        threading.Thread(target=work, daemon=True).start()

    def showPanel_(self, _):  # noqa: N802
        self.panel.orderFrontRegardless()

    def stopRun_(self, sender):  # noqa: N802
        def work():
            try:
                httpx.post(f"{BACKEND}/api/stop", timeout=5)
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def quit_(self, sender):  # noqa: N802
        NSApplication.sharedApplication().terminate_(None)

    # ---- watchdog：后端没了就自动退出 ------------------------------------
    def watchdog_(self, timer):  # noqa: N802
        def work():
            try:
                httpx.get(f"{BACKEND}/api/health", timeout=2)
                self.fails = 0
            except Exception:
                self.fails = (self.fails or 0) + 1
                if self.fails >= 3:
                    self.performSelectorOnMainThread_withObject_waitUntilDone_(
                        "quit:", None, False
                    )

        threading.Thread(target=work, daemon=True).start()


def _make_button(title: str, frame, target, action: str, font_size: float = 12.0) -> NSButton:
    btn = NSButton.alloc().initWithFrame_(NSMakeRect(*frame))
    btn.setTitle_(title)
    btn.setBezelStyle_(NSBezelStyleRounded)
    btn.setFont_(NSFont.systemFontOfSize_(font_size))
    btn.setTarget_(target)
    btn.setAction_(action)
    return btn


def main() -> None:
    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    atexit.register(lambda: PID_FILE.unlink(missing_ok=True))

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # 不出现在 Dock

    # 默认贴在主屏右侧中部（避开右上角急停区）
    screen = NSScreen.mainScreen().frame()
    rect = NSMakeRect(screen.size.width - W - 14, screen.size.height * 0.55, W, H)

    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        rect,
        NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
        NSBackingStoreBuffered,
        False,
    )
    panel.setLevel_(NSStatusWindowLevel)
    panel.setCollectionBehavior_(
        NSWindowCollectionBehaviorCanJoinAllSpaces
        | NSWindowCollectionBehaviorFullScreenAuxiliary
    )
    panel.setBackgroundColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(0.08, 0.10, 0.12, 0.94))
    panel.setOpaque_(False)
    panel.setHasShadow_(True)
    panel.setMovableByWindowBackground_(True)   # 拖空白处移动
    panel.setHidesOnDeactivate_(False)
    panel.setBecomesKeyOnlyIfNeeded_(True)

    controller = BarController.alloc().initWithPanel_(panel)
    content = panel.contentView()

    # 拖动手柄提示
    grip = NSTextField.labelWithString_("⋮⋮")
    grip.setFrame_(NSMakeRect(6, 9, 16, 22))
    grip.setTextColor_(NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.35))
    content.addSubview_(grip)

    content.addSubview_(_make_button("📷 截图", (24, 6, 92, 28), controller, "snap:"))
    content.addSubview_(_make_button("■", (120, 6, 34, 28), controller, "stopRun:", 11))
    content.addSubview_(_make_button("✕", (158, 6, 30, 28), controller, "quit:", 11))

    NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
        5.0, controller, "watchdog:", None, True
    )

    panel.orderFrontRegardless()
    app.run()


if __name__ == "__main__":
    main()
