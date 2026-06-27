"""网页录制的纯逻辑：DOM 点击与视觉点击的时间相关、网络请求过滤、选择器清洗。"""
from __future__ import annotations

from app import webdriver as wd


# ---------------------------------------------------------------------
# DOM 点击 ↔ 视觉点击 的时间相关
# ---------------------------------------------------------------------
# clicks[].t 是 Date.now() 毫秒；视觉点击时间是 time.time() 秒
def test_correlate_click_matches_nearest_in_window():
    clicks = [
        {"t": 1000_000.0, "sel": "#a", "text": "甲"},   # 1000.0s
        {"t": 1003_000.0, "sel": "#b", "text": "乙"},   # 1003.0s
    ]
    hit = wd.correlate_click(clicks, 1003.1, tol=0.7)
    assert hit and hit["sel"] == "#b"


def test_correlate_click_returns_none_when_out_of_window():
    clicks = [{"t": 1000_000.0, "sel": "#a", "text": "甲"}]
    assert wd.correlate_click(clicks, 1002.0, tol=0.7) is None


def test_correlate_click_ignores_blank_selector():
    clicks = [{"t": 1000_000.0, "sel": "", "text": "x"},
              {"t": 1000_100.0, "sel": "button.go", "text": "去"}]
    hit = wd.correlate_click(clicks, 1000.05, tol=0.7)
    assert hit and hit["sel"] == "button.go"


def test_correlate_click_each_dom_click_used_once():
    clicks = [{"t": 1000_000.0, "sel": "#a", "text": ""}]
    seen: set[int] = set()
    first = wd.correlate_click(clicks, 1000.0, tol=0.7, used=seen)
    second = wd.correlate_click(clicks, 1000.0, tol=0.7, used=seen)
    assert first and first["sel"] == "#a"
    assert second is None          # 已被第一个点击认领，不重复用


# ---------------------------------------------------------------------
# 网络请求过滤：只留对逆向有用的接口类，丢静态资源
# ---------------------------------------------------------------------
def test_keep_request_keeps_api_types():
    for t in ("XHR", "Fetch", "Document", "WebSocket"):
        assert wd.keep_request_type(t)


def test_keep_request_drops_static_assets():
    for t in ("Image", "Font", "Stylesheet", "Media", "Script", "Other"):
        assert not wd.keep_request_type(t)


def test_merge_network_event_pairs_request_and_response():
    store: dict[str, dict] = {}
    wd.merge_network_event(store, "Network.requestWillBeSent", {
        "requestId": "1",
        "type": "XHR",
        "request": {"url": "https://x.com/api/feed", "method": "POST",
                    "postData": '{"page":1}'},
    })
    wd.merge_network_event(store, "Network.responseReceived", {
        "requestId": "1", "type": "XHR",
        "response": {"status": 200, "mimeType": "application/json"},
    })
    out = list(store.values())
    assert len(out) == 1
    r = out[0]
    assert r["url"].endswith("/api/feed") and r["method"] == "POST"
    assert r["post_data"] == '{"page":1}'
    assert r["status"] == 200 and r["mime"] == "application/json"


def test_merge_network_event_skips_static():
    store: dict[str, dict] = {}
    wd.merge_network_event(store, "Network.requestWillBeSent", {
        "requestId": "9", "type": "Image",
        "request": {"url": "https://x.com/a.png", "method": "GET"},
    })
    assert store == {}


# ---------------------------------------------------------------------
# 注入脚本里用到的 cssPath 不便单测（需浏览器），但收集脚本必须是字符串常量
# ---------------------------------------------------------------------
def test_injection_script_is_present_and_references_binding():
    assert "addEventListener" in wd.CLICK_HOOK_JS
    assert wd.BINDING_NAME in wd.CLICK_HOOK_JS
