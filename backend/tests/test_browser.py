"""独立调试浏览器：启动参数拼装、端口解析、profile 隔离（纯逻辑）。"""
from __future__ import annotations

from app import browser as br


def test_launch_args_has_debug_port_and_profile():
    args = br.launch_args("/Chromium", "/tmp/prof", port=9222, url="")
    assert args[0] == "/Chromium"
    assert "--remote-debugging-port=9222" in args
    assert "--user-data-dir=/tmp/prof" in args
    # 别让"是否默认浏览器""恢复上次会话"等弹窗打断自动化
    assert "--no-first-run" in args
    assert "--no-default-browser-check" in args


def test_launch_args_appends_url_last():
    args = br.launch_args("/Chromium", "/tmp/prof", port=9222, url="https://example.com")
    assert args[-1] == "https://example.com"


def test_launch_args_blank_url_falls_back_to_about_blank():
    # 没给 URL 也必须有起始页，否则 Chrome 可能不开 page 标签、CDP 接不上
    args = br.launch_args("/Chromium", "/tmp/prof", port=9222, url="")
    assert args[-1] == "about:blank"


def test_debug_base_matches_webdriver():
    """独立浏览器用的端口必须就是 CDP 客户端默认连的那个，否则接不上。"""
    from app import webdriver

    assert f":{br.DEBUG_PORT}" in webdriver.DEBUG_BASE


def test_profile_dir_under_data():
    p = br.profile_dir()
    assert p.name == "browser_profile"
    assert "data" in p.parts
