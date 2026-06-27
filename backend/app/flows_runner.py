"""通用 flow-runner —— 把 flows/ 里的站点流程作为**子进程**跑起来，给前端入口用。

注意边界：这是**通用**的 job 编排（起子进程、tail 日志、状态/停止），**不含任何站点逻辑**
——站点逻辑全在 `flows/` 子进程里（它是打 127.0.0.1:8000 的 HTTP 客户端）。所以这层
不违反「引擎保持通用」的架构红线。照 main.py 里 floatbar 的 subprocess 范式做。

子进程 ↔ runner 约定（见 flows/_spine）：stdout 上
  __PROGRESS__ {json} / __RESULT__ {json} / __ERROR__ {json}
分别表示进度 / 最终结果 / 错误；其余行是纯人读日志。
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Optional

# flows 目录 = 仓库根/flows（本文件在 backend/app/ 下）
FLOWS_DIR = Path(__file__).resolve().parents[2] / "flows"
MANIFEST = FLOWS_DIR / "manifest.json"
RUN_PY = FLOWS_DIR / "run.py"
RUNS_DIR = FLOWS_DIR / "runs"
# flows 设计为 system python3 跑（某些流程用的 openpyxl 在系统 python3，backend venv 没有）
FLOW_PYTHON = os.environ.get("MAESTRO_FLOW_PYTHON", "python3")

P_PROGRESS = "__PROGRESS__ "
P_RESULT = "__RESULT__ "
P_ERROR = "__ERROR__ "

_MAX_LOGS = 1000


def classify_line(raw: str) -> tuple[str, Any]:
    """把子进程一行 stdout 分类成 (kind, payload)。
    kind ∈ {progress, result, error, log}；前三种 payload 是 dict，log 是原始字符串。"""
    line = raw.rstrip("\n")
    for prefix, kind in ((P_PROGRESS, "progress"), (P_RESULT, "result"), (P_ERROR, "error")):
        if line.startswith(prefix):
            try:
                return kind, json.loads(line[len(prefix):])
            except json.JSONDecodeError:
                return "log", line
    return "log", line


def _level_of(plain: str) -> str:
    if "✅" in plain:
        return "success"
    if "⚠️" in plain:
        return "warn"
    if "❌" in plain:
        return "error"
    return "info"


def load_manifest() -> dict:
    """读 flows/manifest.json（通用读取，不 import 站点逻辑）。"""
    try:
        with open(MANIFEST, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"flows": []}


class FlowRunner:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._flow_id: Optional[str] = None
        self._run_id: Optional[str] = None
        self._started_at: Optional[float] = None
        self._logs: list[dict] = []
        self._seq = 0
        self._last_progress: Optional[dict] = None
        self._result: Optional[dict] = None
        self._error: Optional[dict] = None
        self._returncode: Optional[int] = None

    # ---- 查询 ----
    def list_flows(self) -> list[dict]:
        return load_manifest().get("flows", [])

    def _find(self, flow_id: str) -> Optional[dict]:
        return next((f for f in self.list_flows() if f.get("id") == flow_id), None)

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def status(self) -> dict:
        return {
            "running": self.is_running(),
            "flow_id": self._flow_id,
            "run_id": self._run_id,
            "started_at": self._started_at,
            "last_progress": self._last_progress,
            "result": self._result,
            "error": self._error,
            "returncode": self._returncode,
        }

    def logs_since(self, since: int = 0) -> list[dict]:
        with self._lock:
            return [e for e in self._logs if e["seq"] > since]

    # ---- 运行 ----
    def start(self, flow_id: str, params: Optional[dict] = None) -> str:
        params = params or {}
        with self._lock:
            if self.is_running():
                raise RuntimeError("已有流程在运行（屏幕独占），请先停止或等待")
            entry = self._find(flow_id)
            if not entry:
                raise ValueError("未知 flow_id: %s" % flow_id)
            # 轻校验：必填且无默认值的参数必须给（快速反馈；权威校验在 run.py）
            for p in entry.get("params", []):
                if p.get("required") and "default" not in p:
                    val = params.get(p["name"])
                    if val is None or str(val).strip() == "":
                        raise ValueError("缺少必填参数：%s" % p.get("label", p["name"]))

            RUNS_DIR.mkdir(parents=True, exist_ok=True)
            run_id = time.strftime("%Y%m%d_%H%M%S")
            log_path = RUNS_DIR / (run_id + ".log")
            argv = [FLOW_PYTHON, str(RUN_PY), flow_id, json.dumps(params, ensure_ascii=False)]
            proc = subprocess.Popen(
                argv,
                cwd=str(FLOWS_DIR),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            # 复位状态
            self._proc = proc
            self._flow_id = flow_id
            self._run_id = run_id
            self._started_at = time.time()
            self._logs = []
            self._seq = 0
            self._last_progress = None
            self._result = None
            self._error = None
            self._returncode = None
            self._append("info", "启动流程 %s" % entry.get("label", flow_id))

        threading.Thread(target=self._reader, args=(proc, log_path), daemon=True).start()
        return run_id

    def stop(self) -> dict:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:  # noqa: BLE001
                pass
        return {"status": "stopping"}

    # ---- 内部 ----
    def _append(self, level: str, message: str, **extra: Any) -> None:
        """调用方需持锁。"""
        self._seq += 1
        entry = {"seq": self._seq, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                 "level": level, "message": message}
        entry.update(extra)
        self._logs.append(entry)
        if len(self._logs) > _MAX_LOGS:
            self._logs = self._logs[-_MAX_LOGS:]

    def _ingest(self, raw: str) -> None:
        kind, payload = classify_line(raw)
        with self._lock:
            if kind == "progress":
                self._last_progress = payload
                self._append("info", str(payload.get("msg", "")), progress=payload)
            elif kind == "result":
                self._result = payload
                self._append("success", "完成", result=payload)
            elif kind == "error":
                self._error = payload
                self._append("error", str(payload.get("msg", "出错")))
            else:
                text = str(payload).strip()
                if text:
                    self._append(_level_of(text), text)

    def _reader(self, proc: subprocess.Popen, log_path: Path) -> None:
        try:
            with open(log_path, "w", encoding="utf-8") as lf:
                assert proc.stdout is not None
                for raw in proc.stdout:
                    lf.write(raw)
                    lf.flush()
                    self._ingest(raw)
        except Exception:  # noqa: BLE001
            pass
        proc.wait()
        with self._lock:
            self._returncode = proc.returncode
            if proc.returncode not in (0, None) and self._error is None:
                self._error = {"msg": "流程异常退出 (code %s)" % proc.returncode}
                self._append("error", self._error["msg"])
            else:
                self._append("success" if proc.returncode == 0 else "warn",
                             "流程结束 (code %s)" % proc.returncode)
