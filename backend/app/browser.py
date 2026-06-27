"""独立调试浏览器：用 Playwright 内核拉起一个专供自动化的 Chromium。

为什么要它：CDP 录制/网页步骤需要"开了调试端口的浏览器"。让用户重启
日常 Chrome 会关掉一堆标签，很烦。这里启动一个**独立实例**：

- 端口 9222 = CDP 客户端默认连的端口 → WebRecorder / ChromeCDP / web_click
  全都零配置直接接上；
- 独立 user-data-dir（data/browser_profile）→ 和日常 Chrome 互不干扰，
  登录态长期保持；
- 有界面（headed）→ 视觉兜底（OCR + 真鼠标）依然有效，CDP 走不通时能接管。

实现取舍：只用 Playwright 来**定位并启动**它下载好的 Chromium 内核，浏览器
作为独立子进程跑（PID 文件管理，沿用 floatbar 那套），不在服务器进程里常驻
Playwright driver——长驻服务里维护 driver 事件循环太脆，而进程级管理简单稳健。
所有控制都走已经写好、测过的原生 CDP（webdriver.py）。
"""
from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Optional

from . import config

DEBUG_PORT = 9222                       # 必须与 webdriver.DEBUG_BASE 的端口一致
PID_FILE = config.DATA_DIR / "browser.pid"


def profile_dir() -> Path:
    return config.DATA_DIR / "browser_profile"


def launch_args(executable: str, profile: str, port: int, url: str) -> list[str]:
    """拼装独立 Chromium 的启动参数（纯函数，便于测试）。"""
    args = [
        executable,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-session-crashed-bubble",       # 不弹"是否恢复上次会话"
        "--disable-infobars",
    ]
    # 必须给一个起始页，否则 Chrome 可能不开任何 page 标签（CDP 没法接）
    args.append(url.strip() or "about:blank")
    return args


def chromium_path() -> str:
    """Playwright 下载好的 Chromium 可执行文件路径。"""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        return p.chromium.executable_path


# ---------------------------------------------------------------------
# 进程管理（PID 文件，--reload 重启后端也不会拉起第二个）
# ---------------------------------------------------------------------
def _read_pid() -> Optional[int]:
    try:
        pid = int(PID_FILE.read_text().strip())
        os.kill(pid, 0)                 # 探活，不发信号
        return pid
    except Exception:  # noqa: BLE001
        return None


class BrowserManager:
    def is_running(self) -> bool:
        return _read_pid() is not None

    def status(self) -> dict:
        from .webdriver import cdp_available, list_tabs

        running = self.is_running()
        tabs: list[dict] = []
        cdp = False
        if running:
            cdp = cdp_available()
            if cdp:
                try:
                    tabs = [{"title": t.get("title", ""), "url": t.get("url", "")}
                            for t in list_tabs()]
                except Exception:  # noqa: BLE001
                    pass
        return {
            "running": running,
            "cdp_ready": cdp,
            "port": DEBUG_PORT,
            "profile": str(profile_dir()),
            "tabs": tabs,
        }

    def launch(self, url: str = "") -> dict:
        """拉起独立调试浏览器；已在运行则直接返回状态（幂等）。"""
        if self.is_running():
            return self.status()
        try:
            executable = chromium_path()
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                f"找不到 Playwright 的 Chromium 内核（{exc}）。"
                "请先在后端 venv 里执行：playwright install chromium"
            ) from exc
        prof = profile_dir()
        prof.mkdir(parents=True, exist_ok=True)
        args = launch_args(executable, str(prof), DEBUG_PORT, url)
        proc = subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        PID_FILE.write_text(str(proc.pid))
        # 等调试端口就绪（最多 ~10s），让调用方拿到"能用了"的状态
        from .webdriver import cdp_available

        for _ in range(40):
            if cdp_available():
                break
            time.sleep(0.25)
        return self.status()

    def stop(self) -> dict:
        pid = _read_pid()
        if pid is not None:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:  # noqa: BLE001
                pass
        PID_FILE.unlink(missing_ok=True)
        return {"running": False}
