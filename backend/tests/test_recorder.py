from __future__ import annotations

from app.recorder import ActionRecorder


def test_recorded_clicks_are_marked_as_pointer_coordinates() -> None:
    """没有打标信息（截屏/OCR 失败）时退化为坐标步骤。"""
    recorder = ActionRecorder()
    recorder._events = [{"type": "click", "delay": 0, "x": 320, "y": 240, "button": "left"}]

    steps = recorder._to_steps()

    assert len(steps) == 1
    assert steps[0].target.x == 320
    assert steps[0].target.y == 240
    assert steps[0].target.coordinate_space == "pointer"


def test_anchored_click_becomes_text_step_with_template_fallback() -> None:
    """示教打标成功 → 文字锚点 + 图像模板 + 归一化位置三重定位。"""
    recorder = ActionRecorder()
    recorder._events = [{
        "type": "click", "delay": 0, "x": 100, "y": 200, "button": "left", "app": "微信",
        "anchor": {
            "text": "文件传输助手",
            "template_id": "tpl123",
            "center_norm": [0.1, 0.2],
            "box_norm": [0.05, 0.18, 0.1, 0.04],
            "scale": 2.0,
        },
    }]

    steps = recorder._to_steps()

    assert [s.action for s in steps] == ["app", "click"]
    assert steps[0].value == "微信"           # 自动补"切换应用"
    target = steps[1].target
    assert target.mode == "text"
    assert target.text == "文件传输助手"
    assert target.template_id == "tpl123"      # 图像兜底
    assert target.recorded_center_norm == [0.1, 0.2]
    assert target.recorded_scale == 2.0
    assert target.position_fallback is True


def test_typing_is_coalesced_and_enter_becomes_hotkey() -> None:
    recorder = ActionRecorder()
    recorder._events = [
        {"type": "key", "delay": 0, "value": "h", "mods": []},
        {"type": "key", "delay": 0.1, "value": "i", "mods": []},
        {"type": "key", "delay": 0.1, "value": "space", "mods": []},
        {"type": "key", "delay": 0.1, "value": "5", "mods": []},
        {"type": "key", "delay": 0.1, "value": "backspace", "mods": []},
        {"type": "key", "delay": 0.2, "value": "enter", "mods": []},
    ]

    steps = recorder._to_steps()

    assert [s.action for s in steps] == ["input", "hotkey"]
    assert steps[0].value == "hi "             # backspace 删掉了 5
    assert steps[1].value == "enter"


def test_cmd_combo_becomes_hotkey_and_cmd_tab_is_dropped() -> None:
    recorder = ActionRecorder()
    recorder._events = [
        {"type": "key", "delay": 0, "value": "f", "mods": ["cmd"]},
        {"type": "key", "delay": 0.1, "value": "tab", "mods": ["cmd"]},
    ]

    steps = recorder._to_steps()

    assert len(steps) == 1
    assert steps[0].action == "hotkey"
    assert steps[0].value == "cmd+f"


def test_fast_double_click_is_merged() -> None:
    recorder = ActionRecorder()
    click = {"type": "click", "x": 320, "y": 240, "button": "left"}
    recorder._events = [
        {**click, "delay": 0},
        {**click, "delay": 0.2},
    ]

    steps = recorder._to_steps()

    assert len(steps) == 1
    assert steps[0].action == "double_click"


def test_console_events_are_filtered_everywhere() -> None:
    """控制台（启动录制的浏览器）里的事件全部丢弃——包括中途点的
    "停止示教"按钮，不会混进流程。"""
    recorder = ActionRecorder()
    recorder._ignore_app = "Google Chrome"
    recorder._events = [
        {"type": "click", "delay": 0, "x": 10, "y": 10, "button": "left", "app": "Google Chrome"},
        {"type": "click", "delay": 1, "x": 100, "y": 100, "button": "left", "app": "微信"},
        {"type": "click", "delay": 1, "x": 30, "y": 30, "button": "left", "app": "Google Chrome"},
        {"type": "key", "delay": 1, "value": "h", "mods": [], "app": "微信"},
        {"type": "click", "delay": 1, "x": 20, "y": 20, "button": "left", "app": "Google Chrome"},
    ]

    steps = recorder._to_steps()

    assert [s.action for s in steps] == ["app", "click", "input"]
    assert steps[0].value == "微信"


def test_localized_dock_and_floatbar_events_are_dropped() -> None:
    """中文系统里 Dock 叫「程序坞」——也要当切应用手势丢弃；悬浮小条同理。"""
    recorder = ActionRecorder()
    recorder._events = [
        {"type": "click", "delay": 0, "x": 500, "y": 1070, "button": "left", "app": "程序坞"},
        {"type": "click", "delay": 1, "x": 100, "y": 100, "button": "left", "app": "微信"},
        {"type": "click", "delay": 1, "x": 900, "y": 50, "button": "left", "app": "Floatbar"},
    ]

    steps = recorder._to_steps()

    assert [s.action for s in steps] == ["app", "click"]
    assert steps[0].value == "微信"
    assert all("程序坞" not in s.value for s in steps)


def test_all_console_events_are_kept_as_fallback() -> None:
    """整段录制都发生在控制台同名应用里（比如就是要自动化浏览器）——
    绝不能返回空，原样保留。"""
    recorder = ActionRecorder()
    recorder._ignore_app = "Google Chrome"
    recorder._events = [
        {"type": "click", "delay": 0, "x": 10, "y": 10, "button": "left", "app": "Google Chrome"},
        {"type": "click", "delay": 1, "x": 50, "y": 50, "button": "left", "app": "Google Chrome"},
    ]

    steps = recorder._to_steps()

    clicks = [s for s in steps if s.action == "click"]
    assert len(clicks) == 2


def test_dock_clicks_are_dropped_and_app_step_comes_from_next_event() -> None:
    """点 Dock 图标是切应用手势：丢弃该点击，切换由下一个事件自动补步骤。"""
    recorder = ActionRecorder()
    recorder._events = [
        {"type": "click", "delay": 0, "x": 500, "y": 1070, "button": "left", "app": "Dock"},
        {"type": "click", "delay": 1, "x": 100, "y": 100, "button": "left", "app": "微信"},
    ]

    steps = recorder._to_steps()

    assert [s.action for s in steps] == ["app", "click"]
    assert steps[0].value == "微信"


def test_system_pseudo_apps_do_not_create_app_switch() -> None:
    recorder = ActionRecorder()
    recorder._events = [
        {"type": "click", "delay": 0, "x": 100, "y": 100, "button": "left", "app": "微信"},
        {"type": "click", "delay": 1, "x": 1200, "y": 10, "button": "left", "app": "Control Center"},
    ]

    steps = recorder._to_steps()

    # 只有一次"切换应用"（微信），控制中心的点击保留但不算切换
    assert [s.action for s in steps] == ["app", "click", "click"]
    assert steps[0].value == "微信"


def test_app_at_point_hits_topmost_window() -> None:
    """(owner, layer, pid, x, y, w, h)。中文系统里 Dock 进程叫「程序坞」。"""
    from app.windows import app_at_point

    wins = [
        ("程序坞", 20, 300, 0.0, 840.0, 1440.0, 60.0),          # 程序坞条（窄条）
        ("程序坞", -2147483623, 300, 0.0, 0.0, 1440.0, 900.0),  # 桌面壁纸/切屏动画（全屏）
        ("微信", 0, 501, 100.0, 100.0, 800.0, 600.0),
        ("Google Chrome", 0, 502, 0.0, 0.0, 1440.0, 900.0),
    ]
    assert app_at_point(700, 870, wins) == "Dock"          # 点在程序坞条上 → 统一返回 "Dock"
    assert app_at_point(400, 300, wins) == "微信"          # 壁纸被穿透
    assert app_at_point(50, 50, wins) == "Google Chrome"   # 壁纸被穿透，不会误判成程序坞
    assert app_at_point(5000, 5000, wins) is None
    # 悬浮小条：按 pid 丢弃
    floatbar = [("python3.11", 3, 777, 1200.0, 300.0, 200.0, 48.0), *wins]
    assert app_at_point(1250, 320, floatbar, drop_pids={777}) == "Floatbar"


def test_frontmost_app_from_windows_skips_system_windows() -> None:
    from app.windows import frontmost_app_from_windows

    wins = [
        ("控制中心", 25, 100, 1300.0, 0.0, 140.0, 24.0),        # 菜单栏部件
        ("程序坞", -2147483623, 300, 0.0, 0.0, 1440.0, 900.0),  # 壁纸
        ("python3.11", 3, 777, 1200.0, 300.0, 200.0, 48.0),     # 悬浮小条（非 layer 0）
        ("微信", 0, 501, 100.0, 100.0, 800.0, 600.0),
        ("Google Chrome", 0, 502, 0.0, 0.0, 1440.0, 900.0),
    ]
    assert frontmost_app_from_windows(wins) == "微信"


def test_pinyin_is_replaced_by_focused_text_samples() -> None:
    """输入法还原：打的是拼音字母，但打字期间焦点输入框采样到了中文
    → 输入步骤用真实中文。"""
    recorder = ActionRecorder()
    recorder._ax_samples = [(100.5, "nihao"), (100.9, "你好")]
    recorder._events = [
        {"type": "key", "delay": 0, "t": 100.0, "value": "n", "mods": []},
        {"type": "key", "delay": 0.1, "t": 100.1, "value": "i", "mods": []},
        {"type": "key", "delay": 0.1, "t": 100.2, "value": "h", "mods": []},
        {"type": "key", "delay": 0.1, "t": 100.3, "value": "a", "mods": []},
        {"type": "key", "delay": 0.1, "t": 100.4, "value": "o", "mods": []},
        {"type": "key", "delay": 0.1, "t": 100.5, "value": "space", "mods": []},
        {"type": "key", "delay": 0.2, "t": 100.7, "value": "enter", "mods": []},
    ]

    steps = recorder._to_steps()

    assert [s.action for s in steps] == ["input", "hotkey"]
    assert steps[0].value == "你好"      # 拼音被还原成汉字
    assert steps[1].value == "enter"     # 发送动作保留


def test_pinyin_restored_when_send_is_a_click_not_enter() -> None:
    """打完字不按回车、直接点"发送"按钮：替换窗口右端是触发提交的事件时间，
    依然能用到点击瞬间采到的中文样本。"""
    recorder = ActionRecorder()
    recorder._ax_samples = [(103.0, "你好")]   # 点击"发送"瞬间 OCR/AX 采到
    recorder._events = [
        {"type": "key", "delay": 0, "t": 100.0, "value": "n", "mods": [], "app": "微信"},
        {"type": "key", "delay": 0.1, "t": 100.1, "value": "i", "mods": [], "app": "微信"},
        {"type": "click", "delay": 2.9, "t": 103.0, "x": 600, "y": 700, "button": "left",
         "app": "微信", "anchor": {"text": "发送", "center_norm": [0.5, 0.8], "scale": 2.0}},
    ]

    steps = recorder._to_steps()

    assert [s.action for s in steps] == ["app", "input", "click"]
    assert steps[1].value == "你好"


def test_english_typing_is_not_touched_by_ime_correction() -> None:
    """纯英文输入：哪怕采样里有别处的中文，时间窗外/无中文都不替换。"""
    recorder = ActionRecorder()
    recorder._ax_samples = [(50.0, "历史聊天记录")]   # 时间窗之外
    recorder._events = [
        {"type": "key", "delay": 0, "t": 100.0, "value": "h", "mods": []},
        {"type": "key", "delay": 0.1, "t": 100.1, "value": "i", "mods": []},
        {"type": "key", "delay": 0.2, "t": 100.3, "value": "enter", "mods": []},
    ]

    steps = recorder._to_steps()

    assert steps[0].value == "hi"


def test_consecutive_scrolls_are_coalesced() -> None:
    recorder = ActionRecorder()
    recorder._events = [
        {"type": "scroll", "delay": 0, "x": 0, "y": 0, "value": -2},
        {"type": "scroll", "delay": 0.3, "x": 0, "y": 0, "value": -3},
    ]

    steps = recorder._to_steps()

    assert len(steps) == 1
    assert steps[0].action == "scroll"
    assert steps[0].value == str((-2 - 3) * 5)


def test_browser_click_becomes_web_click_with_vision_fallback() -> None:
    """浏览器点击 + CDP 拿到选择器 → web_click（value=选择器），
    同时把视觉锚点存进 target 作为回放兜底。"""
    recorder = ActionRecorder()
    recorder._events = [{
        "type": "click", "delay": 0, "x": 400, "y": 300, "button": "left",
        "app": "Google Chrome", "t": 1000.0,
        "anchor": {"text": "关注", "template_id": "tpl9",
                   "center_norm": [0.3, 0.25], "scale": 2.0},
    }]
    recorder._web_clicks = [{"t": 1000_000.0, "sel": "button.follow-btn", "text": "关注"}]

    steps = recorder._to_steps()

    web = next(s for s in steps if s.action == "web_click")
    assert web.value == "button.follow-btn"      # 首选：DOM 选择器
    assert web.target.text == "关注"              # 兜底：视觉锚点保留
    assert web.target.template_id == "tpl9"


def test_browser_click_without_dom_match_stays_vision() -> None:
    """CDP 没对上（时间窗外）→ 退回纯视觉点击，不生成 web_click。"""
    recorder = ActionRecorder()
    recorder._events = [{
        "type": "click", "delay": 0, "x": 400, "y": 300, "button": "left",
        "app": "Google Chrome", "t": 5000.0,
        "anchor": {"text": "按钮", "template_id": "t", "center_norm": [0.3, 0.25], "scale": 2.0},
    }]
    recorder._web_clicks = [{"t": 1000_000.0, "sel": "#x", "text": ""}]  # 差了几千秒

    steps = recorder._to_steps()
    assert [s.action for s in steps if s.action in ("web_click", "click")] == ["click"]


def test_non_browser_click_never_becomes_web_click() -> None:
    """微信里的点击即使有遗留的 web_clicks 也不会变成 web_click。"""
    recorder = ActionRecorder()
    recorder._events = [{
        "type": "click", "delay": 0, "x": 100, "y": 200, "button": "left",
        "app": "微信", "t": 1000.0,
        "anchor": {"text": "发送", "template_id": "t", "center_norm": [0.1, 0.2], "scale": 2.0},
    }]
    recorder._web_clicks = [{"t": 1000_000.0, "sel": "#send", "text": "发送"}]

    steps = recorder._to_steps()
    assert all(s.action != "web_click" for s in steps)
