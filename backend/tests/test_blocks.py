"""封装块：extract 规则执行器 + 块注册表 + 引擎 block 动作分发（纯加法，不依赖真机）。"""
from __future__ import annotations

import json

import pytest

from app import blocks, extract
from app.automation import AutomationRunner
from app.models import Profile, Step


def t(text, x, y, w=60, h=20):
    return {"text": text, "box": [x, y, w, h]}


# ---------------- extract.apply_rule ----------------
def test_regex_named_groups():
    texts = [t("阅读 5.7万 赞 12", 0, 0), t("无关行", 0, 30)]
    rule = {"type": "regex", "pattern": r"阅读\s*(?P<read>[\d.]+)万?.*赞\s*(?P<like>\d+)"}
    assert extract.apply_rule(texts, 2.0, rule) == [{"read": "5.7", "like": "12"}]


def test_regex_fields_mode():
    texts = [t("张三 13800000000", 0, 0)]
    rule = {"type": "regex", "pattern": r"(\S+)\s+(\d{11})", "fields": ["name", "phone"]}
    assert extract.apply_rule(texts, 2.0, rule) == [{"name": "张三", "phone": "13800000000"}]


def test_regex_region_filter():
    # scale=1, screen 1000x1000；region 只要左半屏(x<0.5)
    texts = [t("命中", 100, 100), t("被排除", 950, 100)]
    rule = {"type": "regex", "pattern": r".+", "region_norm": [0, 0, 0.5, 1]}
    rows = extract.apply_rule(texts, 1.0, rule, screen_wh=(1000, 1000))
    assert rows == [{"match": "命中"}]


def test_column_rule():
    texts = [t("AI工程师", 100, 100), t("15-25K", 1000, 100), t("大模型", 100, 200)]
    rule = {"type": "column", "y_tol": 18, "columns": [
        {"name": "title", "x_lo": 0, "x_hi": 900},
        {"name": "salary", "x_lo": 900, "x_hi": 1400}]}
    rows = extract.apply_rule(texts, 1.0, rule)
    assert rows == [{"title": "AI工程师", "salary": "15-25K"},
                    {"title": "大模型", "salary": ""}]


# ---------------- 块注册表 CRUD ----------------
def test_blocks_registry_crud(tmp_path, monkeypatch):
    monkeypatch.setattr(blocks, "BLOCKS_FILE", tmp_path / "blocks.json")
    assert blocks.load_blocks() == []
    b = blocks.upsert_block({"name": "读阅读赞", "kind": "extract", "impl": {"rule": {}}})
    assert b["id"] and b["created_at"] and b["updated_at"]
    assert blocks.get_block(b["id"])["name"] == "读阅读赞"
    b["name"] = "改名了"
    blocks.upsert_block(b)
    assert blocks.get_block(b["id"])["name"] == "改名了"
    assert len(blocks.load_blocks()) == 1  # 更新不新增
    assert blocks.delete_block(b["id"]) is True
    assert blocks.get_block(b["id"]) is None


def test_blocks_rejects_bad_kind(tmp_path, monkeypatch):
    monkeypatch.setattr(blocks, "BLOCKS_FILE", tmp_path / "blocks.json")
    with pytest.raises(ValueError):
        blocks.upsert_block({"name": "x", "kind": "宇宙射线"})


# ---------------- 引擎 block 动作分发 ----------------
def _runner():
    r = AutomationRunner()
    r._vars = {}
    return r


def test_block_steps_runs_substeps_and_propagates_failure(monkeypatch):
    r = _runner()
    prof = Profile(name="_t", steps=[])

    # 成功：子步骤全 success（wait 0 是无害步）
    ok_block = {"id": "b1", "kind": "steps", "name": "等一下",
                "impl": {"steps": [{"action": "wait", "value": "0"}]}}
    monkeypatch.setattr(blocks, "get_block", lambda i: ok_block if i == "b1" else None)
    step = Step(action="block", value="b1")
    assert r._execute_step(prof, step) == "success"

    # 失败传播：子步骤里 app 空名 → error，fail_skip=0 → 块返回 error
    bad_block = {"id": "b2", "kind": "steps", "name": "坏块",
                 "impl": {"steps": [{"action": "app", "value": ""}]}}
    monkeypatch.setattr(blocks, "get_block", lambda i: bad_block if i == "b2" else None)
    assert r._execute_step(prof, Step(action="block", value="b2")) == "error"


def test_block_steps_restores_outer_vars(monkeypatch):
    r = _runner()
    r._vars = {"index": "3"}
    blk = {"id": "b", "kind": "steps", "impl": {"steps": [{"action": "wait", "value": "0"}]}}
    monkeypatch.setattr(blocks, "get_block", lambda i: blk)
    r._execute_step(Profile(name="_t", steps=[]), Step(action="block", value="b", params={"q": "AI"}))
    # 块内把 params 并入变量，块结束后外层变量原样恢复（params 不泄漏）
    assert r._vars == {"index": "3"}


def test_block_extract_sets_out_var(monkeypatch):
    r = _runner()
    fixture = ([t("阅读 8.1万 赞 99", 0, 0)], 2.0, (1000.0, 1000.0))
    monkeypatch.setattr(r, "_grab_texts", lambda: fixture)
    blk = {"id": "e", "kind": "extract", "name": "读阅读赞",
           "impl": {"rule": {"type": "regex",
                             "pattern": r"阅读\s*(?P<read>[\d.]+)万?.*赞\s*(?P<like>\d+)"}}}
    monkeypatch.setattr(blocks, "get_block", lambda i: blk)
    step = Step(action="block", value="e", out="rows")
    assert r._execute_step(Profile(name="_t", steps=[]), step) == "success"
    assert json.loads(r._vars["rows"]) == [{"read": "8.1", "like": "99"}]


def test_block_unknown_id_not_found(monkeypatch):
    r = _runner()
    monkeypatch.setattr(blocks, "get_block", lambda i: None)
    assert r._execute_step(Profile(name="_t", steps=[]), Step(action="block", value="nope")) == "not_found"


def test_unified_blocks_merges_sources(tmp_path, monkeypatch):
    monkeypatch.setattr(blocks, "BLOCKS_FILE", tmp_path / "blocks.json")
    blocks.upsert_block({"name": "我的提取", "kind": "extract", "impl": {"rule": {}}})
    uni = blocks.unified_blocks()
    ids = {b["id"] for b in uni}
    assert any(b["kind"] == "extract" and b["source"] == "authored" for b in uni)
    assert "py:selftest" in ids                       # flows 的 python 动词进来了
    assert any(i.startswith("flow:") for i in ids)     # profiles 当子流程块进来了


def test_get_block_virtual_resolution():
    py = blocks.get_block("py:selftest")
    assert py and py["kind"] == "python" and py["impl"]["flow_id"] == "selftest"
    assert blocks.get_block("py:不存在") is None


def test_python_block_inline_via_selftest_subprocess():
    """python 块内联：起子进程跑 flows selftest，__RESULT__ 写入 out 变量（不依赖屏幕/后端）。"""
    r = _runner()
    step = Step(action="block", value="py:selftest", params={"echo": "块内联"}, out="r")
    status = r._execute_step(Profile(name="_t", steps=[]), step)
    assert status == "success"
    assert json.loads(r._vars["r"]) == {"ok": True, "echo": "块内联", "steps": 3}


def test_flow_block_inline_runs_subprofile(monkeypatch):
    r = _runner()
    sub = Profile(name="子流程", steps=[Step(action="wait", value="0")])
    monkeypatch.setattr("app.storage.get_profile", lambda pid: sub if pid == "x" else None)
    blk = {"id": "flow:x", "kind": "flow", "impl": {"profile_id": "x"}}
    monkeypatch.setattr(blocks, "get_block", lambda i: blk)
    assert r._execute_step(Profile(name="_t", steps=[]), Step(action="block", value="flow:x")) == "success"


def test_preview_block_extract_returns_rows(monkeypatch):
    r = _runner()
    monkeypatch.setattr(r, "_grab_texts", lambda: ([t("阅读 3.2万 赞 7", 0, 0)], 2.0, (1000.0, 1000.0)))
    blk = {"id": "e", "kind": "extract", "name": "x",
           "impl": {"rule": {"type": "regex",
                             "pattern": r"阅读\s*(?P<read>[\d.]+)万?.*赞\s*(?P<like>\d+)"}}}
    monkeypatch.setattr(blocks, "get_block", lambda i: blk)
    from app.models import AutomationSettings
    out = r.preview_block("e", {}, AutomationSettings())
    assert out["status"] == "success"
    assert out["result"] == [{"read": "3.2", "like": "7"}]
