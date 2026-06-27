"""Web-page steps via the Chrome DevTools Protocol (CDP).

For web pages, DOM-level targeting (CSS selector / XPath) is far more
reliable than pixel vision. This module talks to a Chrome started with:

    open -a "Google Chrome" --args --remote-debugging-port=9222

Selectors: values starting with "/", "(" or "./" are treated as XPath;
everything else as a CSS selector.

Reliability notes:
- clicks are dispatched with Input.dispatchMouseEvent at the element's
  on-screen coordinates → they are *trusted* events, indistinguishable
  from a real mouse for the page;
- typing uses Input.insertText after focusing the element (works with
  React/Vue controlled inputs because a real `input` event fires);
- every action opens a fresh websocket, so a crashed/refreshed tab never
  wedges the runner.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable, Optional

DEBUG_BASE = "http://127.0.0.1:9222"


class CDPError(RuntimeError):
    pass


def cdp_available(base: str = DEBUG_BASE) -> bool:
    """Chrome 调试端口活着且有可操作的网页标签 → 才启用 DOM/网络录制。"""
    try:
        return bool(list_tabs(base))
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------
# 录制期网页捕获的纯逻辑（可单测，不需要真浏览器）
# ---------------------------------------------------------------------
# 对"逆向接口"有价值的请求类型；静态资源（图片/字体/样式/脚本）丢弃。
_API_RESOURCE_TYPES = {"xhr", "fetch", "document", "websocket", "eventsource"}


def keep_request_type(resource_type: str) -> bool:
    return (resource_type or "").strip().lower() in _API_RESOURCE_TYPES


def merge_network_event(store: dict[str, dict], method: str, params: dict) -> None:
    """把 CDP 的 Network.* 事件按 requestId 合并成一条记录（请求+响应）。"""
    rid = str(params.get("requestId", ""))
    if not rid:
        return
    if method == "Network.requestWillBeSent":
        if not keep_request_type(params.get("type", "")):
            return
        req = params.get("request", {}) or {}
        store[rid] = {
            "url": req.get("url", ""),
            "method": req.get("method", ""),
            "type": params.get("type", ""),
            "post_data": req.get("postData"),
            "status": None,
            "mime": None,
            "t": params.get("wallTime") or params.get("timestamp"),
        }
    elif method == "Network.responseReceived":
        rec = store.get(rid)
        if rec is None:
            return
        resp = params.get("response", {}) or {}
        rec["status"] = resp.get("status")
        rec["mime"] = resp.get("mimeType")


def correlate_click(clicks: list[dict], t_click: float, tol: float = 0.7,
                    used: Optional[set] = None) -> Optional[dict]:
    """把一次视觉点击（time.time() 秒）对应到页面上报的 DOM 点击。

    选时间最接近、带非空选择器、还没被认领过的那一条。clicks 里的 t 是
    Date.now() 毫秒（同机墙钟，可直接比）。"""
    best = None
    best_dt = tol
    for i, c in enumerate(clicks):
        if used is not None and i in used:
            continue
        if not str(c.get("sel", "")).strip():
            continue
        dt = abs(float(c.get("t", 0)) / 1000.0 - t_click)
        if dt <= best_dt:
            best, best_dt, best_i = c, dt, i
    if best is None:
        return None
    if used is not None:
        used.add(best_i)
    return best


# ---------------------------------------------------------------------
# 录制期注入脚本：捕获页面真实点击 → 计算稳定选择器 → 经 binding 回传
# ---------------------------------------------------------------------
BINDING_NAME = "__rpaClick"

CLICK_HOOK_JS = """
(function(){
  if (window.__rpaHooked) return; window.__rpaHooked = true;
  function esc(s){ return (window.CSS && CSS.escape) ? CSS.escape(s) : s; }
  function cssPath(el){
    if (!(el instanceof Element)) return '';
    for (var i=0;i<['data-testid','data-test','data-id','name','aria-label'].length;i++){
      var a=['data-testid','data-test','data-id','name','aria-label'][i];
      var v=el.getAttribute&&el.getAttribute(a);
      if (v) return el.tagName.toLowerCase()+'['+a+'="'+esc(v)+'"]';
    }
    if (el.id) return '#'+esc(el.id);
    var parts=[];
    while (el && el.nodeType===1 && parts.length<5){
      if (el.id){ parts.unshift('#'+esc(el.id)); break; }
      var sel=el.tagName.toLowerCase(), nth=1, sib=el;
      while ((sib=sib.previousElementSibling)){ if (sib.tagName===el.tagName) nth++; }
      sel+=':nth-of-type('+nth+')';
      parts.unshift(sel);
      el=el.parentElement;
    }
    return parts.join(' > ');
  }
  document.addEventListener('click', function(e){
    try{
      var el=e.target;
      var info={sel:cssPath(el),
                text:((el.innerText||el.value||'')+'').trim().slice(0,40),
                t:Date.now(), url:location.href};
      if (window.__rpaClick) window.__rpaClick(JSON.stringify(info));
    }catch(_){}
  }, true);
})();
"""


class WebRecorder:
    """录制期间挂一条常驻 CDP 连接，对当前 Chrome 标签做两件事：

    1. 开 Network 域，收集页面发出的 XHR/fetch/文档请求（URL、方法、
       postData、状态、类型）——为日后"直连接口替代界面自动化"打底；
    2. 注入捕获式 click 监听，把每次真实点击的**稳定选择器**经 binding
       回传——录制器据此把网页点击记成 web_click，而不是像素模板。

    全程 best-effort：Chrome 没开调试端口就整体 no-op，录制退回纯视觉。
    """

    def __init__(self, base: str = DEBUG_BASE, url_contains: str = "") -> None:
        self.base = base
        self.url_contains = url_contains.strip()
        self.clicks: list[dict] = []
        self.requests: dict[str, dict] = {}
        self._sess: Optional[_Session] = None
        self._stop = threading.Event()
        self._reader: Optional[threading.Thread] = None
        self._id = 0

    def start(self) -> bool:
        tabs = list_tabs(self.base)
        if not tabs:
            return False
        tab = tabs[0]
        if self.url_contains:
            for t in tabs:
                if self.url_contains in (t.get("url") or ""):
                    tab = t
                    break
        self._sess = _Session(tab["webSocketDebuggerUrl"])
        # 顺序：开 Network/Page/Runtime → 注册 binding → 新文档与当前文档都注入钩子
        for method, params in (
            ("Network.enable", {}),
            ("Page.enable", {}),
            ("Runtime.enable", {}),
            ("Runtime.addBinding", {"name": BINDING_NAME}),
            ("Page.addScriptToEvaluateOnNewDocument", {"source": CLICK_HOOK_JS}),
            ("Runtime.evaluate", {"expression": CLICK_HOOK_JS}),
        ):
            self._send(method, params)
        self._stop.clear()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._sess is not None:
            self._sess.close()
        if self._reader is not None:
            self._reader.join(timeout=3.0)
        self._reader = None

    def network(self) -> list[dict]:
        """收集到的请求，按时间排序。"""
        rows = list(self.requests.values())
        rows.sort(key=lambda r: r.get("t") or 0)
        return rows

    def _send(self, method: str, params: dict) -> None:
        if self._sess is None:
            return
        self._id += 1
        try:
            self._sess.ws.send(json.dumps({"id": self._id, "method": method, "params": params}))
        except Exception:  # noqa: BLE001
            pass

    def _read_loop(self) -> None:
        while not self._stop.is_set() and self._sess is not None:
            try:
                raw = self._sess.ws.recv(timeout=1.0)
            except TimeoutError:
                continue
            except Exception:  # noqa: BLE001  连接被关 → 退出
                return
            try:
                msg = json.loads(raw)
            except Exception:  # noqa: BLE001
                continue
            method = msg.get("method", "")
            params = msg.get("params", {}) or {}
            if method == "Runtime.bindingCalled" and params.get("name") == BINDING_NAME:
                try:
                    self.clicks.append(json.loads(params.get("payload", "{}")))
                except Exception:  # noqa: BLE001
                    pass
            elif method.startswith("Network."):
                try:
                    merge_network_event(self.requests, method, params)
                except Exception:  # noqa: BLE001
                    pass


def _locator_js(selector: str) -> str:
    sel = json.dumps(selector)
    if selector.startswith(("/", "(", "./")):
        return (
            f"document.evaluate({sel}, document, null, "
            "XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue"
        )
    return f"document.querySelector({sel})"


def list_tabs(base: str = DEBUG_BASE) -> list[dict]:
    import httpx

    try:
        tabs = httpx.get(f"{base}/json/list", timeout=3).json()
    except Exception as exc:  # noqa: BLE001
        raise CDPError(
            "无法连接 Chrome 调试端口 9222。请先完全退出 Chrome，再执行: "
            'open -a "Google Chrome" --args --remote-debugging-port=9222'
        ) from exc
    return [t for t in tabs if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]


class _Session:
    """One short-lived websocket connection to a tab."""

    def __init__(self, ws_url: str):
        from websockets.sync.client import connect

        self.ws = connect(ws_url, max_size=20 * 1024 * 1024, open_timeout=5)
        self._id = 0

    def cmd(self, method: str, **params):
        self._id += 1
        self.ws.send(json.dumps({"id": self._id, "method": method, "params": params}))
        deadline = time.time() + 15
        while time.time() < deadline:
            msg = json.loads(self.ws.recv(timeout=15))
            if msg.get("id") == self._id:
                if "error" in msg:
                    raise CDPError(str(msg["error"].get("message", msg["error"])))
                return msg.get("result", {})
        raise CDPError(f"CDP 命令超时: {method}")

    def eval(self, expression: str):
        res = self.cmd("Runtime.evaluate", expression=expression, returnByValue=True)
        exc = res.get("exceptionDetails")
        if exc:
            text = exc.get("exception", {}).get("description") or exc.get("text", "JS 异常")
            raise CDPError(f"页面脚本出错: {text[:300]}")
        return res.get("result", {}).get("value")

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass


class ChromeCDP:
    """High-level web actions. Operates on the frontmost page tab by default;
    pass `url_contains` to pick a specific tab."""

    def __init__(self, base: str = DEBUG_BASE, url_contains: str = ""):
        self.base = base
        self.url_contains = url_contains.strip()

    def _open(self) -> _Session:
        tabs = list_tabs(self.base)
        if not tabs:
            raise CDPError("Chrome 没有打开任何网页标签")
        tab = tabs[0]
        if self.url_contains:
            for t in tabs:
                if self.url_contains in (t.get("url") or ""):
                    tab = t
                    break
        return _Session(tab["webSocketDebuggerUrl"])

    # ---- actions -------------------------------------------------------
    def goto(self, url: str) -> None:
        s = self._open()
        try:
            if not url.startswith(("http://", "https://", "file://", "about:")):
                url = "https://" + url
            s.cmd("Page.navigate", url=url)
        finally:
            s.close()

    def wait(self, selector: str, timeout: float, sleep: Callable[[float], None]) -> bool:
        deadline = time.time() + max(timeout, 0.5)
        probe = f"!!({_locator_js(selector)})"
        while time.time() < deadline:
            s = self._open()
            try:
                if s.eval(probe):
                    return True
            except CDPError:
                pass  # page mid-navigation; retry
            finally:
                s.close()
            sleep(0.4)
        return False

    def _rect(self, s: _Session, selector: str) -> Optional[dict]:
        js = f"""(() => {{
          const el = {_locator_js(selector)};
          if (!el) return null;
          el.scrollIntoView({{block: 'center', inline: 'center'}});
          const r = el.getBoundingClientRect();
          return {{x: r.x + r.width / 2, y: r.y + r.height / 2, w: r.width, h: r.height}};
        }})()"""
        return s.eval(js)

    def click(self, selector: str) -> bool:
        s = self._open()
        try:
            rect = self._rect(s, selector)
            if not rect or rect["w"] <= 0:
                return False
            x, y = rect["x"], rect["y"]
            s.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
            s.cmd(
                "Input.dispatchMouseEvent", type="mousePressed", x=x, y=y,
                button="left", clickCount=1,
            )
            time.sleep(0.06)
            s.cmd(
                "Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y,
                button="left", clickCount=1,
            )
            return True
        finally:
            s.close()

    def input(self, selector: str, text: str) -> bool:
        s = self._open()
        try:
            rect = self._rect(s, selector)
            if not rect:
                return False
            # Focus + clear through the DOM so controlled inputs notice.
            cleared = s.eval(f"""(() => {{
              const el = {_locator_js(selector)};
              if (!el) return false;
              el.focus();
              if ('value' in el) {{
                const setter = Object.getOwnPropertyDescriptor(
                  Object.getPrototypeOf(el), 'value')?.set;
                if (setter) setter.call(el, ''); else el.value = '';
                el.dispatchEvent(new Event('input', {{bubbles: true}}));
              }}
              return true;
            }})()""")
            if not cleared:
                return False
            s.cmd("Input.insertText", text=text)
            return True
        finally:
            s.close()
