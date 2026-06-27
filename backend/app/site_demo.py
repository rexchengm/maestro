from __future__ import annotations

import platform
import subprocess
import time
import urllib.parse

from .humanize import HumanInput
from .models import WebsiteTestRequest, WebsiteTestResponse


def _sleep(seconds: float) -> None:
    time.sleep(max(seconds, 0))


def _applescript_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _open_chrome_window(browser: str, url: str) -> None:
    if platform.system() != "Darwin":
        return
    browser_name = _applescript_text(browser)
    target_url = _applescript_text(url)
    script = f'''
    tell application "{browser_name}"
      activate
      set demoWindow to make new window
      set URL of active tab of demoWindow to "{target_url}"
      set bounds of demoWindow to {{80, 60, 1500, 980}}
    end tell
    '''
    subprocess.run(["osascript", "-e", script], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_google_search_demo(request: WebsiteTestRequest) -> WebsiteTestResponse:
    actions: list[str] = []
    if not request.query.strip():
        return WebsiteTestResponse(ok=False, message="搜索关键词不能为空", actions=actions)

    human = HumanInput()

    if platform.system() == "Darwin":
        _open_chrome_window(request.browser, "https://www.google.com")
        actions.append(f"打开独立 {request.browser} 窗口到 Google")
        _sleep(0.8)
    else:
        import webbrowser

        webbrowser.open("https://www.google.com")
        actions.append("打开默认浏览器到 Google")

    _sleep(request.wait_after_open)

    query_url = f"https://www.google.com/search?q={urllib.parse.quote_plus(request.query.strip())}"
    human.hotkey(["cmd" if platform.system() == "Darwin" else "ctrl", "l"])
    _sleep(0.2)
    human.type_text(query_url)
    human.press_key("enter")
    actions.append(f"搜索：{request.query.strip()}")
    _sleep(request.wait_after_search)

    if request.click_result:
        from .capture import screen_size_pts

        screen_w, screen_h = screen_size_pts()
        x = request.click_x if request.click_x is not None else min(410, int(screen_w) - 1)
        y = request.click_y if request.click_y is not None else min(440, int(screen_h) - 1)
        human.click((float(x), float(y)))
        actions.append(f"点击搜索结果区域：{x}, {y}")
        _sleep(1.0)

    return WebsiteTestResponse(ok=True, message="网站测试已执行", actions=actions)
