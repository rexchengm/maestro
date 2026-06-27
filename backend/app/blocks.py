"""封装块注册表（data/blocks.json）。

块 = 可复用、带参数、可被流程当**节点**调用的单元（设计见 docs/builder-redesign.md）。
这是纯加法能力：不动任何现有动作；流程里 `action="block"` 的步骤才会用到它。

block schema (dict)::

    {
      "id": "...", "name": "...", "kind": "steps|extract|python|flow",
      "params":  [ {"name","label","type","required","default",...} ],
      "returns": { ... },        # 可选，描述输出形状
      "impl":    { ...kind 特定... },
      "autonomy":"safe|L1", "desc":"...", "created_at","updated_at"
    }

impl by kind::

    steps   : {"steps": [Step dict, ...]}        # 步骤组 / 子流程宏
    extract : {"rule":  {...}}                    # 提取规则（见 extract.apply_rule）
    python  : {"flow_id": "<flows/manifest id>"}  # 复用 flows/ 的 python 动词
    flow    : {"profile_id": "<profiles id>"}     # 整个流程当块
"""
from __future__ import annotations

import json
from datetime import datetime

from . import config
from .models import new_id

BLOCKS_FILE = config.DATA_DIR / "blocks.json"

VALID_KINDS = {"steps", "extract", "python", "flow"}


def _read() -> list[dict]:
    if not BLOCKS_FILE.exists():
        return []
    try:
        data = json.loads(BLOCKS_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    if isinstance(data, dict):
        return list(data.get("blocks", []))
    return list(data) if isinstance(data, list) else []


def _write(blocks: list[dict]) -> None:
    BLOCKS_FILE.parent.mkdir(parents=True, exist_ok=True)
    BLOCKS_FILE.write_text(
        json.dumps({"blocks": blocks}, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def load_blocks() -> list[dict]:
    return _read()


def get_block(block_id: str) -> dict | None:
    b = next((b for b in _read() if b.get("id") == block_id), None)
    if b is not None:
        return b
    return _resolve_virtual(block_id)


def _resolve_virtual(block_id: str) -> dict | None:
    """把 py:<flow_id> / flow:<profile_id> 解析成块（无需落 blocks.json）。"""
    if block_id.startswith("py:"):
        fid = block_id[3:]
        for f in _flows_manifest():
            if f.get("id") == fid:
                return {"id": block_id, "name": f.get("label", fid), "kind": "python",
                        "desc": f.get("desc", ""), "params": f.get("params", []),
                        "autonomy": f.get("autonomy", "safe"), "impl": {"flow_id": fid}}
        return None
    if block_id.startswith("flow:"):
        pid = block_id[5:]
        try:
            from .storage import get_profile
            p = get_profile(pid)
        except Exception:  # noqa: BLE001
            p = None
        if p is not None:
            return {"id": block_id, "name": p.name, "kind": "flow",
                    "desc": f"{len(p.steps)} 步", "params": [], "autonomy": "safe",
                    "impl": {"profile_id": pid}}
    return None


def _flows_manifest() -> list[dict]:
    try:
        from pathlib import Path
        man = Path(__file__).resolve().parents[2] / "flows" / "manifest.json"
        if man.exists():
            data = json.loads(man.read_text(encoding="utf-8"))
            return list(data.get("flows", []))
    except Exception:  # noqa: BLE001
        pass
    return []


def unified_blocks() -> list[dict]:
    """调色板数据源：已编写块(steps/extract) + flows 的 python 动词 + 已存 profiles(flow)。"""
    out = [dict(b, source="authored") for b in _read()]
    for f in _flows_manifest():
        out.append({"id": "py:" + f["id"], "name": f.get("label", f["id"]),
                    "kind": "python", "desc": f.get("desc", ""), "params": f.get("params", []),
                    "autonomy": f.get("autonomy", "safe"), "impl": {"flow_id": f["id"]},
                    "source": "flows"})
    try:
        from .storage import load_profiles
        for p in load_profiles():
            out.append({"id": "flow:" + p.id, "name": p.name, "kind": "flow",
                        "desc": f"{len(p.steps)} 步", "params": [], "autonomy": "safe",
                        "impl": {"profile_id": p.id}, "source": "profiles"})
    except Exception:  # noqa: BLE001
        pass
    return out


def upsert_block(block: dict) -> dict:
    block = dict(block)
    if block.get("kind") not in VALID_KINDS:
        raise ValueError("块 kind 必须是 %s 之一" % "/".join(sorted(VALID_KINDS)))
    if not block.get("id"):
        block["id"] = new_id()
    now = datetime.now().isoformat(timespec="seconds")
    block.setdefault("created_at", now)
    block["updated_at"] = now
    blocks = _read()
    for i, b in enumerate(blocks):
        if b.get("id") == block["id"]:
            blocks[i] = block
            _write(blocks)
            return block
    blocks.append(block)
    _write(blocks)
    return block


def delete_block(block_id: str) -> bool:
    blocks = _read()
    n = len(blocks)
    blocks = [b for b in blocks if b.get("id") != block_id]
    _write(blocks)
    return len(blocks) < n
