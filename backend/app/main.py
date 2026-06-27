from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .automation import AutomationRunner
from .coordinates import get_screen_calibration
from .models import (
    AiConfigBody,
    AiPlanBody,
    AiRunBody,
    BadgeTestRequest,
    CaptureTemplateRequest,
    ChatMessageBody,
    CollectTestRequest,
    Graph,
    Profile,
    RecordAdvanceRequest,
    RunRequest,
    ScreenshotRequest,
    ScreenshotResponse,
    TemplateAsset,
    TestMatchRequest,
    TestMatchResponse,
    WebsiteTestRequest,
    WebsiteTestResponse,
)
from .recorder import ActionRecorder
from .site_demo import run_google_search_demo
from .storage import (
    add_template_from_image,
    delete_profile,
    get_profile,
    get_template,
    load_profiles,
    load_templates,
    template_path,
    upsert_profile,
)
from .vision import capture_screen, crop_region, image_to_data_url, save_screenshot


app = FastAPI(title="Maestro", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

runner = AutomationRunner()
recorder = ActionRecorder()

from .agent import AiAgent  # noqa: E402
from .autoreply import AutoReplyPatrol  # noqa: E402
from .browser import BrowserManager  # noqa: E402
from .flows_runner import FlowRunner  # noqa: E402

ai_agent = AiAgent(runner)
autoreply_patrol = AutoReplyPatrol(runner)
browser_manager = BrowserManager()
flow_runner = FlowRunner()


@app.get("/api/health")
def health() -> dict[str, object]:
    from .capture import has_accessibility_permission, has_screen_permission

    screen_ok = has_screen_permission()
    input_ok = has_accessibility_permission()
    notes: list[str] = []
    if not screen_ok:
        notes.append("缺少「屏幕录制」权限：系统设置 → 隐私与安全性 → 屏幕录制，勾选启动后端的终端，然后重启后端。")
    if not input_ok:
        notes.append("缺少「辅助功能」权限：系统设置 → 隐私与安全性 → 辅助功能，勾选启动后端的终端，然后重启后端。")
    if screen_ok and input_ok:
        notes.append("权限就绪。运行时把鼠标甩到屏幕右上角或按 ESC 可紧急停止。")
    return {
        "ok": screen_ok and input_ok,
        "screen_recording": screen_ok,
        "accessibility": input_ok,
        "mac_notes": notes,
    }


@app.get("/api/diagnostics/coordinates")
def coordinate_diagnostics() -> dict[str, object]:
    calibration = get_screen_calibration()
    return {
        "pointer": {"width": calibration.pointer_width, "height": calibration.pointer_height},
        "screenshot": {"width": calibration.screenshot_width, "height": calibration.screenshot_height},
        "scale": {"x": calibration.scale_x, "y": calibration.scale_y},
    }


@app.get("/api/profiles", response_model=list[Profile])
def profiles() -> list[Profile]:
    return load_profiles()


@app.post("/api/profiles", response_model=Profile)
def create_profile(profile: Profile) -> Profile:
    return upsert_profile(profile)


@app.put("/api/profiles/{profile_id}", response_model=Profile)
def update_profile(profile_id: str, profile: Profile) -> Profile:
    profile.id = profile_id
    return upsert_profile(profile)


@app.delete("/api/profiles/{profile_id}")
def remove_profile(profile_id: str) -> dict[str, bool]:
    return {"deleted": delete_profile(profile_id)}


def _log_outgoing_when_done(variables: dict[str, str]) -> None:
    """带 {{联系人}}/{{内容}} 变量的流程跑完且成功 → 发出的消息自动记入对话库。"""
    contact = (variables.get("联系人") or "").strip()
    content = (variables.get("内容") or "").strip()
    if not contact or not content:
        return

    import threading
    import time as _time

    def _watch() -> None:
        deadline = _time.time() + 600
        _time.sleep(1.0)
        while _time.time() < deadline and runner.status().running:
            _time.sleep(0.5)
        if "completed" in (runner.status().message or "").lower():
            try:
                from . import conversations

                conversations.add_message(contact, "me", content, source="sent")
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=_watch, daemon=True).start()


@app.post("/api/run")
def run(request: RunRequest) -> dict[str, str]:
    profile = get_profile(request.profile_id)
    if not profile:
        raise HTTPException(status_code=404, detail="profile not found")
    try:
        runner.start(profile, variables=request.variables)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _log_outgoing_when_done(request.variables or {})
    return {"status": "started"}


@app.post("/api/stop")
def stop() -> dict[str, str]:
    runner.stop()
    return {"status": "stopping"}


@app.get("/api/status")
def status():
    return runner.status()


@app.get("/api/logs")
def logs(since: int = 0):
    return runner.logs_since(since)


def _capture_with_ocr(ocr: bool, region, delay: float) -> ScreenshotResponse:
    import time as _time

    from PIL import Image as _Image

    from .capture import capture_screen as capture_native
    from .models import OcrText
    from .ocr import recognize
    from .storage import SCREENSHOT_DIR, ensure_dirs

    if delay > 0:
        _time.sleep(delay)

    # 截图瞬间的前台应用——用于录制时自动生成"切换应用"步骤
    front_app: str | None = None
    try:
        from .apps import frontmost_app_name

        front_app = frontmost_app_name()
    except Exception:  # noqa: BLE001
        pass

    try:
        shot = capture_native()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"could not capture screenshot: {exc}") from exc

    texts: list[OcrText] = []
    if ocr:
        try:
            for line in recognize(shot):
                texts.append(OcrText(text=line.text, confidence=line.confidence, box=list(line.box_px)))
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"OCR 失败: {exc}") from exc

    image = _Image.fromarray(shot.image)
    if region is not None:
        image = crop_region(image, region)

    ensure_dirs()
    path = SCREENSHOT_DIR / f"screen_{_time.strftime('%Y%m%d_%H%M%S')}.png"
    image.save(path)

    return ScreenshotResponse(
        image=image_to_data_url(image),
        width=image.width,
        height=image.height,
        saved_path=str(path),
        scale=shot.scale,
        texts=texts,
        front_app=front_app,
    )


@app.post("/api/screenshot", response_model=ScreenshotResponse)
def screenshot(request: ScreenshotRequest) -> ScreenshotResponse:
    return _capture_with_ocr(request.ocr, request.region, request.delay)


# ---------------------------------------------------------------------
# 悬浮小条：随手截图 → 前端自动接收
# ---------------------------------------------------------------------
_pending_shot: dict = {"seq": 0, "shot": None}


@app.post("/api/record/snap")
def record_snap():
    """由悬浮小条触发：立即截图+OCR，存为待领取状态。
    小条不抢焦点，所以 front_app 仍是用户正在操作的应用。"""
    shot = _capture_with_ocr(True, None, 0.0)
    _pending_shot["seq"] += 1
    _pending_shot["shot"] = shot
    return {"ok": True, "seq": _pending_shot["seq"]}


@app.get("/api/record/pending")
def record_pending(since: int = 0):
    """前端轮询：有比 since 新的截图就带回（不清除，幂等）。"""
    if _pending_shot["shot"] is not None and _pending_shot["seq"] > since:
        return {"seq": _pending_shot["seq"], "screenshot": _pending_shot["shot"]}
    return {"seq": _pending_shot["seq"], "screenshot": None}


# ---------------------------------------------------------------------
# 悬浮小条进程管理（pid 文件防重复，--reload 重启也不会拉起第二个）
# ---------------------------------------------------------------------
def _floatbar_pid() -> int | None:
    import os

    from . import config

    pid_file = config.BASE_DIR / "data" / "floatbar.pid"
    try:
        pid = int(pid_file.read_text().strip())
        os.kill(pid, 0)  # 探活，不发信号
        return pid
    except Exception:  # noqa: BLE001
        return None


@app.get("/api/floatbar")
def floatbar_status():
    return {"running": _floatbar_pid() is not None}


@app.post("/api/floatbar/start")
def floatbar_start():
    import subprocess
    import sys

    from . import config

    if _floatbar_pid() is not None:
        return {"running": True}
    script = config.BASE_DIR / "floatbar.py"
    if not script.exists():
        raise HTTPException(status_code=500, detail="floatbar.py 不存在")
    subprocess.Popen(
        [sys.executable, str(script)],
        cwd=str(config.BASE_DIR),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return {"running": True}


@app.post("/api/floatbar/stop")
def floatbar_stop():
    import os
    import signal

    from . import config

    pid = _floatbar_pid()
    if pid is not None:
        try:
            os.kill(pid, signal.SIGTERM)
        except Exception:  # noqa: BLE001
            pass
    (config.BASE_DIR / "data" / "floatbar.pid").unlink(missing_ok=True)
    return {"running": False}


@app.post("/api/record/advance")
def record_advance(request: RecordAdvanceRequest):
    """边录边执行：真实执行刚生成的步骤，然后自动截下一张图。

    录制体验从「点选 → 手动切窗口操作 → 掐时间重拍」变成
    「点选 → 引擎替你执行 → 新截图自动回来」。"""
    from .models import AutomationSettings

    settings = request.settings or AutomationSettings()
    statuses: list[str] = []
    for step in request.steps:
        try:
            statuses.append(runner.execute_single(step, settings))
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if statuses[-1] != "success":
            break  # 失败就别继续点了，把现场截图带回去看
    shot = _capture_with_ocr(True, None, max(request.capture_delay, 0.0))
    return {"statuses": statuses, "screenshot": shot}


@app.post("/api/vision/badges")
def vision_badges(request: BadgeTestRequest):
    """红点检测可视化测试：截屏 → 检测 → 把截图和红点框一起返回，
    让用户能直接看到引擎"看到了什么"。"""
    import time as _time

    from PIL import Image as _Image

    from .capture import capture_screen as capture_native
    from .matcher import find_unread_badges

    if request.delay > 0:
        _time.sleep(request.delay)

    front_app: str | None = None
    try:
        from .apps import frontmost_app_name

        front_app = frontmost_app_name()
    except Exception:  # noqa: BLE001
        pass

    try:
        shot = capture_native()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"截屏失败: {exc}") from exc

    region = None
    if request.region_norm and len(request.region_norm) == 4:
        region = tuple(request.region_norm)
    badges = find_unread_badges(shot.image, shot.scale, region_norm=region)

    return {
        "count": len(badges),
        "badges": [list(b) for b in badges],
        "image": image_to_data_url(_Image.fromarray(shot.image)),
        "width": shot.width_px,
        "height": shot.height_px,
        "scale": shot.scale,
        "front_app": front_app,
    }


@app.post("/api/vision/collect")
def vision_collect(request: CollectTestRequest):
    """列表采集可视化测试：截屏 → OCR → 按区域/排除词整理成数组，
    连同截图一起返回，让用户看到循环将拿到哪些条目。"""
    import time as _time

    from PIL import Image as _Image

    from .capture import capture_screen as capture_native
    from .matcher import collect_text_items
    from .ocr import recognize

    if request.delay > 0:
        _time.sleep(request.delay)
    try:
        shot = capture_native()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"截屏失败: {exc}") from exc

    region = None
    if request.region_norm and len(request.region_norm) == 4:
        region = tuple(request.region_norm)
    try:
        pairs = collect_text_items(
            recognize(shot), shot.width_px, shot.height_px,
            region_norm=region, exclude=request.exclude,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"OCR 失败: {exc}") from exc

    return {
        "count": len(pairs),
        "items": [{"text": t, "box": list(b)} for (t, b) in pairs],
        "image": image_to_data_url(_Image.fromarray(shot.image)),
        "width": shot.width_px,
        "height": shot.height_px,
        "scale": shot.scale,
    }


@app.post("/api/vision/elements")
def vision_elements(request: BadgeTestRequest):
    """元素打标可视化：和 AI 看到的完全一致——裁到前台窗口 → 切分 → 编号叠加图。
    让用户直接看到 AI 眼中的可点元素（含无文字的输入框）。"""
    import time as _time

    import numpy as np
    from PIL import Image as _Image

    from . import ai as _ai
    from .elements import render_marked
    from .vision import image_to_data_url

    if request.delay > 0:
        _time.sleep(request.delay)
    try:
        ctx = _ai.build_context()
        marked = render_marked(ctx.image_rgb, ctx.elements)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"元素切分失败: {exc}") from exc

    return {
        "count": len(ctx.elements),
        "elements": [
            {"mark": e.mark, "kind": e.kind, "text": e.text, "box": list(e.box_px)}
            for e in ctx.elements
        ],
        "image": image_to_data_url(marked),
        "width": int(np.asarray(ctx.image_rgb).shape[1]),
        "height": int(np.asarray(ctx.image_rgb).shape[0]),
        "scale": ctx.scale,
        "front_app": ctx.front_app,
    }


@app.get("/api/apps")
def running_apps():
    from .apps import list_running_apps
    from .models import AppInfo

    return [AppInfo(**item) for item in list_running_apps()]


# ---------------------------------------------------------------------
# AI（通义千问）
# ---------------------------------------------------------------------
@app.get("/api/ai/config")
def ai_config_get():
    from . import ai

    cfg = ai.load_config()
    key = cfg.get("api_key", "")
    return {
        "configured": bool(key),
        "key_hint": (key[:6] + "…" + key[-4:]) if len(key) > 12 else ("已设置" if key else ""),
        "model": cfg.get("model", ai.DEFAULT_MODEL),
        "vision": ai.is_vision_model(),
    }


@app.post("/api/ai/config")
def ai_config_set(body: AiConfigBody):
    from . import ai

    ai.save_config(api_key=body.api_key, model=body.model, vision=body.vision)
    return ai_config_get()


@app.post("/api/ai/plan")
def ai_plan(body: AiPlanBody):
    import time as _time

    from . import ai

    if not ai.available():
        raise HTTPException(status_code=400, detail="没有配置通义千问 API Key")
    if body.delay > 0:
        _time.sleep(body.delay)
    try:
        ctx = ai.build_context()
        steps = ai.plan_flow(body.task, ctx)
    except ai.AiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"AI 规划失败: {exc}") from exc
    return {"steps": steps}


@app.get("/api/ai/skills")
def ai_skills():
    """技能库：已录流程 + 各自的 {{变量}} 参数（AI 调度的依据，前端也用来展示）。"""
    from . import ai

    try:
        return {"skills": ai.skill_library()}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"读取技能库失败: {exc}") from exc


@app.post("/api/ai/run")
def ai_run(body: AiRunBody):
    from .models import AutomationSettings

    settings = body.settings or AutomationSettings()
    try:
        ai_agent.start(body.goal, settings, max_steps=body.max_steps, mode=body.mode)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"status": "started"}


@app.post("/api/ai/stop")
def ai_stop():
    ai_agent.stop()
    return {"status": "stopping"}


@app.get("/api/ai/status")
def ai_status():
    return {"running": ai_agent.is_running()}


# ---------------------------------------------------------------------
# 多人自动回复巡逻器
# ---------------------------------------------------------------------
@app.post("/api/autoreply/start")
def autoreply_start():
    try:
        autoreply_patrol.start()
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return autoreply_patrol.status()


@app.post("/api/autoreply/stop")
def autoreply_stop():
    autoreply_patrol.stop()
    return {"status": "stopping"}


@app.get("/api/autoreply/status")
def autoreply_status():
    return autoreply_patrol.status()


@app.get("/api/autoreply/config")
def autoreply_config_get():
    from . import autoreply

    return autoreply.load_config()


@app.post("/api/autoreply/config")
def autoreply_config_set(body: dict):
    from . import autoreply

    cfg = autoreply.load_config()
    cfg.update(body or {})
    return autoreply.save_config(cfg)


# ---------------------------------------------------------------------
# 对话记忆库：让 AI 回复能接上之前的话茬（不依赖屏幕上还看得见的几条）
# ---------------------------------------------------------------------
@app.get("/api/conversations")
def conversations_list():
    from . import conversations

    return {"contacts": conversations.contacts()}


@app.get("/api/conversations/{contact}")
def conversation_get(contact: str, limit: int = 50):
    from . import conversations

    return {"contact": contact, "messages": conversations.recent(contact, limit=limit)}


@app.post("/api/conversations/{contact}/messages")
def conversation_add(contact: str, body: ChatMessageBody):
    from . import conversations

    try:
        added = conversations.add_message(contact, body.role, body.text, source=body.source)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"added": added}


@app.delete("/api/conversations/{contact}")
def conversation_clear(contact: str):
    from . import conversations

    return {"deleted": conversations.clear(contact)}


# ---------------------------------------------------------------------
# 独立调试浏览器（Playwright 内核）：为 CDP 录制/网页步骤提供专用浏览器
# ---------------------------------------------------------------------
@app.post("/api/browser/launch")
def browser_launch(body: dict | None = None):
    url = str((body or {}).get("url", "")).strip()
    try:
        return browser_manager.launch(url)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/browser/stop")
def browser_stop():
    return browser_manager.stop()


@app.get("/api/browser/status")
def browser_status():
    return browser_manager.status()


@app.get("/api/web/tabs")
def web_tabs():
    """Chrome 调试端口状态 + 打开的标签页（网页步骤的前置检查）。"""
    from .webdriver import CDPError, list_tabs

    try:
        tabs = list_tabs()
        return {"ok": True, "tabs": [{"title": t.get("title", ""), "url": t.get("url", "")} for t in tabs]}
    except CDPError as exc:
        return {"ok": False, "error": str(exc), "tabs": []}


@app.post("/api/templates/capture", response_model=TemplateAsset)
def capture_template(request: CaptureTemplateRequest) -> TemplateAsset:
    from PIL import Image

    try:
        if request.source_path and Path(request.source_path).exists():
            image = Image.open(request.source_path)
            image.load()
        else:
            image = capture_screen(None)
        cropped = crop_region(image, request.region)
        if cropped.width < 8 or cropped.height < 8:
            raise HTTPException(
                status_code=400,
                detail=f"框选区域太小（{cropped.width}x{cropped.height}px），无法用于图像匹配，请拖出一个完整按钮大小的区域",
            )
        return add_template_from_image(request.name, cropped)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"could not capture template: {exc}") from exc


@app.post("/api/templates/upload", response_model=TemplateAsset)
async def upload_template(name: str, file: UploadFile = File(...)) -> TemplateAsset:
    from PIL import Image

    try:
        image = Image.open(file.file)
        image.load()
        return add_template_from_image(name or Path(file.filename or "template").stem, image)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"could not read image: {exc}") from exc


@app.get("/api/templates", response_model=list[TemplateAsset])
def templates() -> list[TemplateAsset]:
    return load_templates()


@app.get("/api/templates/{template_id}/image")
def template_image(template_id: str):
    asset = get_template(template_id)
    if not asset:
        raise HTTPException(status_code=404, detail="template not found")
    path = template_path(asset)
    if not path.exists():
        raise HTTPException(status_code=404, detail="template file missing")
    return FileResponse(path)


@app.post("/api/vision/test", response_model=TestMatchResponse)
def test_match(request: TestMatchRequest) -> TestMatchResponse:
    import time as _time

    if request.delay > 0:
        # 倒计时：让用户把目标应用切到前台，否则屏幕上只有控制台自己
        _time.sleep(request.delay)

    if request.target.mode == "coordinate":
        if request.target.x is None or request.target.y is None:
            return TestMatchResponse(found=False, message="coordinate target is incomplete")
        return TestMatchResponse(found=True, x=request.target.x, y=request.target.y, score=1, scale=1, message="coordinate")

    if request.target.mode == "text":
        from .capture import capture_screen as capture_native
        from .matcher import find_text
        from .ocr import recognize

        text = (request.target.text or "").strip()
        if not text:
            return TestMatchResponse(found=False, message="文字目标为空")
        try:
            shot = capture_native()
            hit = find_text(
                text,
                recognize(shot),
                shot,
                prefer_center_norm=tuple(request.target.recorded_center_norm)  # type: ignore[arg-type]
                if request.target.recorded_center_norm
                else None,
                index=max(request.target.match_index, 0),
            )
        except Exception as exc:  # noqa: BLE001
            return TestMatchResponse(found=False, message=f"OCR 失败: {exc}")
        if hit is None:
            return TestMatchResponse(found=False, message="未在屏幕上找到该文字")
        cx = int(hit.box_px[0] + hit.box_px[2] / 2)
        cy = int(hit.box_px[1] + hit.box_px[3] / 2)
        return TestMatchResponse(
            found=True, x=cx, y=cy, score=round(hit.score, 4), scale=shot.scale,
            message=f"匹配到「{hit.line.text}」",
        )

    if request.target.mode != "image" or not request.target.template_id:
        return TestMatchResponse(found=False, message="image template required")
    asset = get_template(request.target.template_id)
    if not asset:
        return TestMatchResponse(found=False, message="template not found")
    path = template_path(asset)
    if not path.exists():
        return TestMatchResponse(found=False, message="模板文件不存在")

    # 与运行时完全一致的匹配逻辑（多尺度 + 灰度/梯度双通道）
    import cv2
    import numpy as np
    from PIL import Image as _Image

    from .capture import capture_screen as capture_native
    from .matcher import match_template

    try:
        shot = capture_native()
    except Exception as exc:  # noqa: BLE001
        return TestMatchResponse(found=False, message=f"截屏失败: {exc}")

    tpl_rgb = np.asarray(_Image.open(path).convert("RGB"))
    if tpl_rgb.shape[0] < 8 or tpl_rgb.shape[1] < 8:
        return TestMatchResponse(found=False, message="模板太小（小于 8 像素），请重新框选")
    tpl_gray = cv2.cvtColor(tpl_rgb, cv2.COLOR_RGB2GRAY)

    expected_ratio = 1.0
    if request.target.recorded_scale:
        expected_ratio = shot.scale / request.target.recorded_scale
    hit = match_template(shot.gray(), tpl_gray, expected_ratio)
    if hit is None:
        return TestMatchResponse(found=False, message="未匹配（灰度和梯度通道都低于阈值）")
    cx = int(hit.box_px[0] + hit.box_px[2] / 2)
    cy = int(hit.box_px[1] + hit.box_px[3] / 2)
    channel = "灰度" if hit.channel == "gray" else "梯度（抗变色）"
    return TestMatchResponse(
        found=True, x=cx, y=cy, score=round(hit.score, 4),
        scale=hit.scale_used, message=f"{channel}通道匹配",
    )


@app.post("/api/recorder/start")
def recorder_start() -> dict[str, str]:
    try:
        recorder.start()
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"status": "recording"}


@app.post("/api/recorder/stop")
def recorder_stop():
    steps = recorder.stop()
    network = recorder.last_network()
    # events 用于诊断：events>0 但 steps=0 说明事件被整理掉了；
    # events=0 说明压根没监听到（多半是权限问题）
    return {
        "status": "stopped",
        "steps": [step.model_dump() for step in steps],
        "events": recorder.status().events,
        # 录制期捕获的网页接口请求（XHR/fetch/文档）；非浏览器场景为空
        "network": network,
        "network_count": len(network),
    }


@app.get("/api/recorder/network")
def recorder_network():
    """上一次录制捕获到的网页接口请求——用于"逆向接口、直连 API"。"""
    return {"requests": recorder.last_network()}


@app.get("/api/recorder/status")
def recorder_status():
    return recorder.status()


@app.post("/api/demos/google-search", response_model=WebsiteTestResponse)
def google_search_demo(request: WebsiteTestRequest) -> WebsiteTestResponse:
    try:
        return run_google_search_demo(request)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"网站测试失败: {exc}") from exc


# ---------------------------------------------------------------------
# 站点流程（flows/ 客户层）：通用 flow-runner 把站点流程作为子进程跑，给前端入口用。
# 引擎不含站点逻辑——逻辑全在 flows/ 子进程里（它是打本后端 REST 的 HTTP 客户端）。
# ---------------------------------------------------------------------
@app.get("/api/flows")
def flows_list():
    return {"flows": flow_runner.list_flows()}


@app.post("/api/flows/run")
def flows_run(body: dict):
    flow_id = str((body or {}).get("flow_id", "")).strip()
    params = (body or {}).get("params") or {}
    if not flow_id:
        raise HTTPException(status_code=422, detail="缺少 flow_id")
    # 屏幕独占：已有 profile 运行 / AI 运行时拒绝，避免抢屏
    if runner.status().running:
        raise HTTPException(status_code=409, detail="有自动化流程正在运行，请先停止")
    if ai_agent.is_running():
        raise HTTPException(status_code=409, detail="AI 正在运行，请先停止")
    try:
        run_id = flow_runner.start(flow_id, params)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "started", "run_id": run_id}


@app.post("/api/flows/stop")
def flows_stop():
    return flow_runner.stop()


@app.get("/api/flows/status")
def flows_status():
    return flow_runner.status()


@app.get("/api/flows/logs")
def flows_logs(since: int = 0):
    return flow_runner.logs_since(since)


# ---------------------------------------------------------------------
# 封装块（blocks）：可复用、带参数、可被流程当节点调用的单元。
# 统一列表合并 已编写块(steps/extract) + flows 的 python 动词 + profiles(flow)。
# ---------------------------------------------------------------------
@app.get("/api/blocks")
def blocks_list():
    from . import blocks as blocks_mod

    return {"blocks": blocks_mod.unified_blocks()}


@app.post("/api/blocks")
def blocks_upsert(body: dict):
    from . import blocks as blocks_mod

    try:
        return blocks_mod.upsert_block(body or {})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.delete("/api/blocks/{block_id}")
def blocks_delete(block_id: str):
    from . import blocks as blocks_mod

    return {"deleted": blocks_mod.delete_block(block_id)}


@app.post("/api/blocks/test")
def blocks_test(body: dict):
    from .models import AutomationSettings

    block_id = str((body or {}).get("block_id", "")).strip()
    params = (body or {}).get("params") or {}
    if not block_id:
        raise HTTPException(status_code=422, detail="缺少 block_id")
    settings = AutomationSettings()
    try:
        return runner.preview_block(block_id, params, settings)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/blocks/{block_id}/source")
def block_source(block_id: str):
    """点开一个块看它的实现：python 块 → flows 源码；extract → 规则；steps/flow → 步骤 JSON。"""
    import json as _json
    from pathlib import Path

    from . import blocks as blocks_mod

    b = blocks_mod.get_block(block_id)
    if not b:
        raise HTTPException(status_code=404, detail="block not found")
    kind = b.get("kind")
    impl = b.get("impl", {})
    if kind == "python":
        flow_id = impl.get("flow_id")
        flows_dir = Path(__file__).resolve().parents[2] / "flows"
        try:
            man = _json.loads((flows_dir / "manifest.json").read_text(encoding="utf-8"))
            entry = next((f for f in man.get("flows", []) if f.get("id") == flow_id), None)
            if entry:
                site = entry.get("site")
                src = flows_dir / (str(site) + ".py")
                if src.exists():
                    return {"kind": "python", "lang": "python", "verb": entry.get("verb"),
                            "file": "flows/%s.py" % site, "source": src.read_text(encoding="utf-8")}
        except Exception:  # noqa: BLE001
            pass
        return {"kind": "python", "lang": "python", "source": "# 找不到对应源码（flow_id=%s）" % flow_id}
    if kind == "extract":
        return {"kind": "extract", "lang": "json",
                "source": _json.dumps(impl.get("rule", {}), ensure_ascii=False, indent=2)}
    if kind == "steps":
        return {"kind": "steps", "lang": "json",
                "source": _json.dumps(impl.get("steps", []), ensure_ascii=False, indent=2)}
    if kind == "flow":
        from .storage import get_profile
        p = get_profile(impl.get("profile_id"))
        steps = [s.model_dump() for s in p.steps] if p else []
        return {"kind": "flow", "lang": "json",
                "source": _json.dumps(steps, ensure_ascii=False, indent=2)}
    return {"kind": kind, "lang": "json", "source": _json.dumps(impl, ensure_ascii=False, indent=2)}


# ---------------------------------------------------------------------
# 图（graphs）：真节点图，与线性 profiles 并存。执行复用 runner 线程模型；
# 运行态复用 /api/status（含 active_node_id）+ /api/logs + /api/stop。
# ---------------------------------------------------------------------
@app.get("/api/graphs", response_model=list[Graph])
def graphs_list() -> list[Graph]:
    from . import graphs as graphs_mod

    return graphs_mod.load_graphs()


@app.post("/api/graphs", response_model=Graph)
def graphs_upsert(graph: Graph) -> Graph:
    from . import graphs as graphs_mod

    return graphs_mod.upsert_graph(graph)


@app.get("/api/graphs/{graph_id}", response_model=Graph)
def graphs_get(graph_id: str) -> Graph:
    from . import graphs as graphs_mod

    graph = graphs_mod.get_graph(graph_id)
    if not graph:
        raise HTTPException(status_code=404, detail="graph not found")
    return graph


@app.delete("/api/graphs/{graph_id}")
def graphs_delete(graph_id: str) -> dict[str, bool]:
    from . import graphs as graphs_mod

    return {"deleted": graphs_mod.delete_graph(graph_id)}


@app.post("/api/graphs/{graph_id}/run")
def graphs_run(graph_id: str, body: dict | None = None) -> dict[str, str]:
    from . import graphs as graphs_mod

    graph = graphs_mod.get_graph(graph_id)
    if not graph:
        raise HTTPException(status_code=404, detail="graph not found")
    variables = (body or {}).get("variables") or {}
    try:
        runner.start_graph(graph, variables=variables)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"status": "started"}
