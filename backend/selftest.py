"""一键自检：在 Mac 上验证整套视觉 RPA 引擎是否就绪。

用法（在 backend/ 目录下，激活 .venv 后）:
    python selftest.py            # 纯检查，不动鼠标
    python selftest.py --move     # 额外演示一段拟人化鼠标移动（画一个方框）
    python selftest.py --find 确定  # 在当前屏幕上找一段文字并打印位置
    python selftest.py --app 微信   # 测试切换应用到前台

检查项:
  1. 依赖导入（pyobjc / Vision / OpenCV / numpy）
  2. 屏幕录制 & 辅助功能权限
  3. 整屏截图 + Retina 缩放系数
  4. Vision OCR：识别当前屏幕上的文字
  5. 拟人化数学逻辑（贝塞尔轨迹 / 延时分布 / 落点随机化）单元测试
"""
from __future__ import annotations

import sys
import time

PASS = "\033[92m[通过]\033[0m"
FAIL = "\033[91m[失败]\033[0m"
WARN = "\033[93m[注意]\033[0m"


def check_imports() -> bool:
    ok = True
    for mod in ("Quartz", "Vision", "cv2", "numpy", "PIL", "fastapi", "pynput"):
        try:
            __import__(mod)
            print(f"{PASS} 导入 {mod}")
        except Exception as exc:  # noqa: BLE001
            print(f"{FAIL} 导入 {mod}: {exc}")
            ok = False
    return ok


def check_permissions() -> bool:
    from app.capture import has_accessibility_permission, has_screen_permission

    screen = has_screen_permission()
    ax = has_accessibility_permission()
    print(f"{PASS if screen else FAIL} 屏幕录制权限"
          + ("" if screen else "（系统设置 → 隐私与安全性 → 屏幕录制，勾选你的终端，然后重启终端）"))
    print(f"{PASS if ax else FAIL} 辅助功能权限"
          + ("" if ax else "（系统设置 → 隐私与安全性 → 辅助功能，勾选你的终端，然后重启终端）"))
    return screen and ax


def check_capture():
    from app.capture import capture_screen

    t0 = time.time()
    shot = capture_screen()
    dt = time.time() - t0
    print(f"{PASS} 截屏 {shot.width_px}x{shot.height_px} 像素 / "
          f"{shot.width_pts:.0f}x{shot.height_pts:.0f} 点，缩放 {shot.scale:.2f}x，耗时 {dt:.2f}s")
    if abs(shot.scale - round(shot.scale)) > 0.01:
        print(f"{WARN} 缩放系数不是整数（{shot.scale:.3f}），说明开了「更多空间」等缩放档位——引擎已自动换算，无需处理")
    return shot


def check_ocr(shot) -> bool:
    from app.ocr import recognize

    t0 = time.time()
    lines = recognize(shot)
    dt = time.time() - t0
    print(f"{PASS} OCR 识别到 {len(lines)} 行文字，耗时 {dt:.2f}s（前 10 行）:")
    for line in lines[:10]:
        x, y, w, h = line.box_px
        print(f"     「{line.text[:30]}」 conf={line.confidence:.2f} @ ({x:.0f},{y:.0f},{w:.0f},{h:.0f})px")
    if not lines:
        print(f"{WARN} 一行文字都没识别到——确认屏幕上确实有文字，或检查屏幕录制权限")
    return len(lines) > 0


def check_humanize_math() -> bool:
    import random

    from app.humanize import (
        bezier_path,
        click_point_in_box,
        move_duration,
        rand_lognorm,
        think_pause,
    )

    ok = True
    rng = random.Random(42)

    # 贝塞尔轨迹：终点必须精确，路径点数合理
    for _ in range(200):
        start = (rng.uniform(0, 1700), rng.uniform(0, 1000))
        end = (rng.uniform(0, 1700), rng.uniform(0, 1000))
        path = bezier_path(start, end, rng=rng)
        if path[-1] != end:
            print(f"{FAIL} 贝塞尔轨迹终点不精确: {path[-1]} != {end}")
            ok = False
            break
    else:
        print(f"{PASS} 贝塞尔轨迹 200 次随机测试：终点精确命中")

    # 两条同起终点的轨迹应当不同（有随机性）
    a = bezier_path((0, 0), (800, 600))
    b = bezier_path((0, 0), (800, 600))
    mid_diff = abs(a[len(a) // 2][0] - b[len(b) // 2][0]) + abs(a[len(a) // 2][1] - b[len(b) // 2][1])
    if mid_diff < 0.5:
        print(f"{WARN} 两条轨迹几乎相同（中点差 {mid_diff:.2f}px），随机性偏弱")
    else:
        print(f"{PASS} 轨迹随机性：同样起终点两条路径中点相差 {mid_diff:.1f}px")

    # 移动耗时：在配置范围内，且距离越远越慢（统计意义上）
    short = sum(move_duration(80, 24) for _ in range(300)) / 300
    long = sum(move_duration(1200, 24) for _ in range(300)) / 300
    if not (0.2 <= short <= 1.5 and 0.2 <= long <= 1.5 and long > short):
        print(f"{FAIL} 移动耗时异常: 短距离均值 {short:.2f}s, 长距离均值 {long:.2f}s")
        ok = False
    else:
        print(f"{PASS} Fitts 定律耗时：短距离均值 {short:.2f}s < 长距离均值 {long:.2f}s")

    # 延时分布：全部落在 clamp 范围内
    samples = [rand_lognorm(0.65, 0.45, 0.18, 2.6) for _ in range(2000)]
    tp = [think_pause() for _ in range(500)]
    if min(samples) < 0.18 or max(samples) > 2.6 or min(tp) < 0.18 or max(tp) > 2.6:
        print(f"{FAIL} 延时越界: [{min(samples):.3f}, {max(samples):.3f}]")
        ok = False
    else:
        spread = len(set(round(s, 2) for s in samples))
        print(f"{PASS} 随机延时：2000 个样本都在 [0.18, 2.6]s，{spread} 个不同取值")

    # 点击落点：永远在框内，且不总是同一个点
    box = (100.0, 200.0, 80.0, 30.0)
    pts = [click_point_in_box(box) for _ in range(1000)]
    inside = all(100 <= p[0] <= 180 and 200 <= p[1] <= 230 for p in pts)
    distinct = len(set((round(p[0]), round(p[1])) for p in pts))
    if not inside:
        print(f"{FAIL} 点击落点跑出按钮范围")
        ok = False
    else:
        print(f"{PASS} 点击落点：1000 次全部在按钮内，分布在 {distinct} 个不同位置")
    return ok


def check_matcher() -> bool:
    from app.matcher import normalize_text, text_match_score

    ok = True
    cases = [
        ("确定", "确定", 1.0),
        ("确定", "取消  确定", 0.7),     # 子串
        ("OK", "ok", 1.0),               # 大小写
        ("确定", "确 定", 1.0),          # OCR 多识别出空格
        ("登录", "登陆", 0.3),           # 形近字：fuzzy 给分但不应满分
    ]
    for target, cand, min_score in cases:
        s = text_match_score(target, cand)
        if s < min_score:
            print(f"{FAIL} 文字匹配 {target!r} vs {cand!r}: {s:.2f} < {min_score}")
            ok = False
    if ok:
        print(f"{PASS} 文字模糊匹配：子串/大小写/全半角/空格 用例全部通过")
    if normalize_text("Ａ Ｂ　ｃ") != "abc":
        print(f"{FAIL} 全角归一化异常")
        ok = False
    return ok


def demo_move():
    from app.humanize import HumanInput

    print("3 秒后开始演示拟人化移动（沿屏幕中央画一个方框）。把鼠标甩到右上角可中止。")
    time.sleep(3)
    human = HumanInput()
    from app.capture import screen_size_pts

    w, h = screen_size_pts()
    cx, cy, r = w / 2, h / 2, min(w, h) * 0.2
    corners = [(cx - r, cy - r), (cx + r, cy - r), (cx + r, cy + r), (cx - r, cy + r), (cx - r, cy - r)]
    for p in corners:
        human.move_to(p)
    print(f"{PASS} 移动演示完成（注意观察：曲线轨迹、变速、每次路径都不同）")


def demo_app(name: str):
    from app.apps import activate_app, frontmost_app_name

    print(f"尝试切换到「{name}」…")
    ok = activate_app(name, timeout=10)
    print(f"{PASS if ok else FAIL} 切换{'成功' if ok else '失败'}，当前前台: {frontmost_app_name()}")


def demo_find(text: str):
    from app.capture import capture_screen
    from app.matcher import find_text
    from app.ocr import recognize

    shot = capture_screen()
    hit = find_text(text, recognize(shot), shot)
    if hit is None:
        print(f"{WARN} 屏幕上没找到「{text}」")
        return
    x, y, w, h = shot.px_box_to_pts(hit.box_px)
    print(f"{PASS} 找到「{hit.line.text}」 相似度 {hit.score:.2f} → 逻辑坐标 ({x + w / 2:.0f}, {y + h / 2:.0f}) 点")


def main() -> int:
    print("=== 视觉 RPA 自检 ===\n")
    ok = check_imports()
    print()
    perm = check_permissions()
    print()
    ok = check_humanize_math() and ok
    print()
    ok = check_matcher() and ok
    print()
    if perm:
        shot = check_capture()
        check_ocr(shot)
    else:
        print(f"{WARN} 权限未就绪，跳过截屏/OCR 测试")
        ok = False

    if "--move" in sys.argv and perm:
        print()
        demo_move()
    if "--find" in sys.argv and perm:
        idx = sys.argv.index("--find")
        if idx + 1 < len(sys.argv):
            print()
            demo_find(sys.argv[idx + 1])
    if "--app" in sys.argv:
        idx = sys.argv.index("--app")
        if idx + 1 < len(sys.argv):
            print()
            demo_app(sys.argv[idx + 1])

    print("\n=== 自检" + ("全部通过 ===" if ok and perm else "存在问题，见上方标记 ==="))
    return 0 if (ok and perm) else 1


if __name__ == "__main__":
    sys.exit(main())
