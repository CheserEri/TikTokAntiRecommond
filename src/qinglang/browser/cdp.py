"""极简 CDP 浏览器桥（仅依赖标准库）。

思路借鉴自 F:\\Code\\LingYu\\src\\lingyu\\bot\\browser.py：

- 自实现 RFC 6455 WebSocket 客户端，不引入 websocket-client；
- 用本机 Edge/Chrome，通过 ``--remote-debugging-port`` 暴露 CDP；
- 页面内签名由抖音自己的 JS 完成，程序只借浏览器环境读取数据。

与 LingYu 的区别：清朗推荐需要用户登录态，因此这里使用**持久化 profile**
（默认 ``~/.qinglang/douyin-profile``），并提供：

- ``launch_detached``：有界面启动浏览器，供用户扫码登录，浏览器保持运行；
- ``BrowserSession``：优先附着到已运行在调试端口上的浏览器；没有时用同一个
  profile 以无头方式启动。
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

_LOGGER = Callable[[str, str], None]

_WINDOWS_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)
_WINDOWS_LOCAL_CANDIDATES = (
    r"Microsoft\Edge\Application\msedge.exe",
    r"Google\Chrome\Application\chrome.exe",
)

_DEFAULT_DEBUG_PORT = 9222
_INTERNAL_PAGE_PREFIXES = ("edge://", "chrome://", "devtools://", "about:blank#")


def find_browser() -> str:
    """返回可用的 Chromium 系浏览器路径；找不到返回空串。"""
    if sys.platform != "win32":
        return ""
    for candidate in _WINDOWS_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    local = os.environ.get("LOCALAPPDATA") or ""
    if local:
        for relative in _WINDOWS_LOCAL_CANDIDATES:
            candidate = Path(local) / relative
            if candidate.is_file():
                return str(candidate)
    return ""


def browser_available() -> bool:
    return bool(find_browser())


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _http_get_json(url: str, timeout: float = 1.5) -> Any:
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def probe_debug_port(port: int) -> bool:
    """调试端口上是否有可用的浏览器。"""
    try:
        data = _http_get_json(f"http://127.0.0.1:{int(port)}/json/version", 1.2)
        return isinstance(data, dict) and bool(data.get("webSocketDebuggerUrl"))
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# 极简 WebSocket（RFC 6455 客户端）
# --------------------------------------------------------------------------- #


class _WebSocket:
    def __init__(self, url: str, timeout: float = 30.0) -> None:
        if not url.startswith("ws://"):
            raise ValueError(f"不支持的 WebSocket 地址：{url}")
        rest = url[5:]
        host_port, _, path = rest.partition("/")
        path = "/" + path
        host, _, port_text = host_port.partition(":")
        port = int(port_text or 80)
        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(handshake.encode("ascii"))
        header = self._read_until(b"\r\n\r\n")
        status_line = header.split(b"\r\n", 1)[0].decode("latin-1")
        if "101" not in status_line:
            raise OSError(f"WebSocket 握手失败：{status_line}")

    def _read_until(self, marker: bytes) -> bytes:
        data = b""
        while marker not in data:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise OSError("连接被关闭")
            data += chunk
        return data

    def _read_exact(self, count: int) -> bytes:
        data = b""
        while len(data) < count:
            chunk = self._sock.recv(count - len(data))
            if not chunk:
                raise OSError("连接被关闭")
            data += chunk
        return data

    def send_text(self, text: str) -> None:
        payload = text.encode("utf-8")
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        mask = os.urandom(4)
        header += mask
        masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def recv_text(self) -> str:
        buffer = b""
        while True:
            first, second = self._read_exact(2)
            fin = first & 0x80
            opcode = first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read_exact(8))[0]
            payload = self._read_exact(length) if length else b""
            if opcode == 0x9:  # ping → pong
                self._send_control(0xA, payload)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode == 0x8:  # close
                raise OSError("WebSocket 被对端关闭")
            buffer += payload
            if fin:
                return buffer.decode("utf-8", "replace")

    def _send_control(self, opcode: int, payload: bytes) -> None:
        header = bytearray([0x80 | opcode])
        header.append(0x80 | len(payload))
        mask = os.urandom(4)
        header += mask
        masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def close(self) -> None:
        try:
            self._send_control(0x8, b"")
        except Exception:
            pass
        try:
            self._sock.close()
        except Exception:
            pass

    def settimeout(self, seconds: float) -> None:
        try:
            self._sock.settimeout(max(0.05, seconds))
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# CDP 会话
# --------------------------------------------------------------------------- #


def _list_targets(port: int, timeout: float = 1.5) -> list[dict[str, Any]]:
    try:
        data = _http_get_json(f"http://127.0.0.1:{int(port)}/json/list", timeout)
    except Exception:
        return []
    return data if isinstance(data, list) else []


def _pick_page_target(
    targets: list[dict[str, Any]], prefer_url: str = ""
) -> dict[str, Any] | None:
    pages = [
        target
        for target in targets
        if target.get("type") == "page" and target.get("webSocketDebuggerUrl")
    ]
    if not pages:
        return None
    if prefer_url:
        for page in pages:
            if prefer_url in str(page.get("url", "")):
                return page
    for page in pages:
        if str(page.get("url", "")).startswith("about:blank"):
            return page
    for page in pages:
        url = str(page.get("url", "")).lower()
        if url.startswith(_INTERNAL_PAGE_PREFIXES):
            continue
        return page
    return pages[0]


def _new_tab(port: int, url: str = "about:blank") -> dict[str, Any]:
    endpoint = f"http://127.0.0.1:{int(port)}/json/new?{urllib.parse.quote(url, safe='')}"
    request = urllib.request.Request(endpoint, method="PUT")
    with urllib.request.urlopen(request, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _kill_tree(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                creationflags=0x08000000,
            )
        except Exception:
            pass
    try:
        process.terminate()
        process.wait(timeout=5)
    except Exception:
        try:
            process.kill()
        except Exception:
            pass


class BrowserSession:
    """附着到调试端口上的浏览器，或用持久 profile 启动一个无头浏览器。"""

    def __init__(
        self,
        profile_dir: str | Path,
        *,
        headless: bool = True,
        port: int = 0,
        timeout: float = 30.0,
        logger: _LOGGER | None = None,
        prefer_url: str = "douyin.com",
    ) -> None:
        self._profile_dir = str(profile_dir)
        self._headless = headless
        self._port = int(port or 0)
        self._timeout = float(timeout)
        self._log = logger or (lambda level, message: None)
        self._prefer_url = prefer_url
        self._process: subprocess.Popen | None = None
        self._ws: _WebSocket | None = None
        self._message_id = 0
        self._attached = False

    @property
    def port(self) -> int:
        return self._port

    @property
    def attached(self) -> bool:
        return self._attached

    def start(self, url: str = "about:blank") -> "BrowserSession":
        if self._port and probe_debug_port(self._port):
            self._attach()
            if url and url != "about:blank":
                self.navigate(url)
            return self
        exe = find_browser()
        if not exe:
            raise RuntimeError("未找到 Edge / Chrome，请先安装 Microsoft Edge")
        if not self._port:
            self._port = _free_port()
        Path(self._profile_dir).mkdir(parents=True, exist_ok=True)
        args = [
            exe,
            f"--remote-debugging-port={self._port}",
            f"--user-data-dir={self._profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--mute-audio",
            "--window-size=1280,900",
            "--remote-allow-origins=*",
        ]
        if self._headless:
            args += ["--headless=new", "--disable-gpu", "--disable-extensions"]
        args.append(url)
        creation = 0x08000000 if sys.platform == "win32" else 0
        self._process = subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creation,
        )
        self._ws = self._connect_page()
        self._call("Network.enable")
        self._call("Page.enable")
        return self

    def _attach(self) -> None:
        targets = _list_targets(self._port)
        chosen = _pick_page_target(targets, self._prefer_url)
        if chosen is None:
            chosen = _new_tab(self._port, "about:blank")
        ws_url = chosen.get("webSocketDebuggerUrl")
        if not ws_url:
            raise RuntimeError("调试端口上没有可用的页面目标")
        self._ws = _WebSocket(str(ws_url), timeout=self._timeout)
        self._call("Network.enable")
        self._call("Page.enable")
        self._attached = True

    def _connect_page(self) -> _WebSocket:
        deadline = time.time() + self._timeout
        last_error = ""
        while time.time() < deadline:
            if self._process is not None and self._process.poll() is not None:
                code = self._process.poll()
                raise RuntimeError(
                    f"浏览器启动后立刻退出（退出码 {code}）。"
                    "若该 profile 正被另一个浏览器占用，请先关闭它"
                )
            try:
                targets = _list_targets(self._port)
                chosen = _pick_page_target(targets)
                if chosen is not None:
                    return _WebSocket(
                        str(chosen["webSocketDebuggerUrl"]), timeout=self._timeout
                    )
            except Exception as exc:
                last_error = str(exc)
            time.sleep(0.3)
        raise RuntimeError(f"浏览器调试端口未就绪：{last_error}")

    def close(self) -> None:
        if self._ws is not None:
            self._ws.close()
            self._ws = None
        if not self._attached and self._process is not None:
            _kill_tree(self._process)
            self._process = None

    def __enter__(self) -> "BrowserSession":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    # -- CDP 基础 ---------------------------------------------------------- #

    def _call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        if self._ws is None:
            raise RuntimeError("浏览器会话未启动")
        self._message_id += 1
        message_id = self._message_id
        self._ws.send_text(
            json.dumps({"id": message_id, "method": method, "params": params or {}})
        )
        deadline = time.time() + (timeout if timeout else self._timeout)
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise RuntimeError(f"CDP {method} 超时")
            self._ws.settimeout(remaining)
            try:
                message = json.loads(self._ws.recv_text())
            except (TimeoutError, OSError) as exc:
                raise RuntimeError(
                    f"浏览器连接超时或已断开（CDP {method}），"
                    "请重新打开登录浏览器后重试"
                ) from exc
            if message.get("id") == message_id:
                if "error" in message:
                    raise RuntimeError(f"CDP {method} 失败：{message['error']}")
                return message.get("result") or {}

    def navigate(self, url: str) -> None:
        self._call("Page.navigate", {"url": url})

    def current_url(self) -> str:
        try:
            return str(self.evaluate("location.href") or "")
        except Exception:
            return ""

    def wait_for(
        self, condition: str, timeout: float = 20.0, interval: float = 0.25
    ) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.evaluate(f"!!({condition})"):
                    return True
            except Exception:
                pass
            time.sleep(interval)
        return False

    def evaluate(self, expression: str, await_promise: bool = False) -> Any:
        result = self._call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "awaitPromise": await_promise,
                "returnByValue": True,
                "timeout": int(self._timeout * 1000),
            },
        )
        if result.get("exceptionDetails"):
            raise RuntimeError(
                f"页面脚本出错：{result['exceptionDetails'].get('text')}"
            )
        return (result.get("result") or {}).get("value")

    _XHR_TEMPLATE = (
        "new Promise((resolve) => {"
        "  const x = new XMLHttpRequest();"
        "  x.open('GET', %s, true);"
        "  x.timeout = %d;"
        "  x.onreadystatechange = () => {"
        "    if (x.readyState === 4) {"
        "      resolve(x.status + '\\u0001' + (x.responseText || ''));"
        "    }"
        "  };"
        "  x.onerror = () => resolve('-1\\u0001');"
        "  x.ontimeout = () => resolve('-2\\u0001');"
        "  x.send();"
        "})"
    )

    def xhr_get(self, path: str, timeout_ms: int = 15000) -> tuple[int, str]:
        """在页面里发同源 GET。必须用 XHR，站点的安全 SDK 会 hook 它补签名。"""
        expression = self._XHR_TEMPLATE % (json.dumps(path), int(timeout_ms))
        raw = self.evaluate(expression, await_promise=True)
        status_text, _, body = str(raw or "").partition("\u0001")
        try:
            return int(status_text), body
        except ValueError:
            return 0, body

    # -- 受信任输入（自动化执行器使用）----------------------------------- #

    def click_at(self, x: float, y: float) -> None:
        """在页面坐标处发送真实的鼠标左键点击。"""
        for event_type in ("mousePressed", "mouseReleased"):
            self._call(
                "Input.dispatchMouseEvent",
                {
                    "type": event_type,
                    "x": float(x),
                    "y": float(y),
                    "button": "left",
                    "clickCount": 1,
                },
            )
            time.sleep(0.04)

    def bring_to_front(self) -> None:
        """把浏览器页面置于前台，保证键盘/手势输入能够被页面接收。"""
        try:
            self._call("Page.bringToFront", timeout=3.0)
        except Exception:
            pass

    def wheel(
        self,
        delta_y: float,
        x: float | None = None,
        y: float | None = None,
        timeout: float = 4.0,
    ) -> None:
        """发送鼠标滚轮事件（用于切换推荐流下一条视频）。"""
        if x is None or y is None:
            dims = self.evaluate(
                "({x: Math.round(innerWidth / 2), y: Math.round(innerHeight / 2)})"
            ) or {}
            x = dims.get("x", 640)
            y = dims.get("y", 400)
        self._call(
            "Input.dispatchMouseEvent",
            {
                "type": "mouseWheel",
                "x": float(x),
                "y": float(y),
                "deltaX": 0,
                "deltaY": float(delta_y),
            },
            timeout=timeout,
        )

    def scroll_gesture(self, delta_y: float) -> None:
        """发送合成的向下滚动手势，兼容推荐流内部轮播容器。"""
        dims = self.evaluate(
            "({x: Math.round(innerWidth / 2), y: Math.round(innerHeight / 2)})"
        ) or {}
        x = float(dims.get("x", 640))
        y = float(dims.get("y", 400))
        self._call(
            "Input.synthesizeScrollGesture",
            {
                "x": x,
                "y": y,
                "yDistance": -abs(float(delta_y)),
                "speed": 1200.0,
                "gestureSourceType": "mouse",
            },
            timeout=5.0,
        )

    def press_key(
        self, key: str, code: str | None = None, windows_vk: int | None = None
    ) -> None:
        for event_type in ("keyDown", "keyUp"):
            params: dict[str, Any] = {"type": event_type, "key": key}
            if code:
                params["code"] = code
            if windows_vk is not None:
                params["windowsVirtualKeyCode"] = windows_vk
                params["nativeVirtualKeyCode"] = windows_vk
            self._call("Input.dispatchKeyEvent", params)


def launch_detached(
    profile_dir: str | Path,
    url: str = "https://www.douyin.com/",
    *,
    port: int = _DEFAULT_DEBUG_PORT,
    timeout: float = 15.0,
) -> str:
    """以有界面方式启动持久化浏览器用于扫码登录，浏览器保持运行。

    返回值：``already_running`` / ``started``。
    """
    if probe_debug_port(port):
        return "already_running"
    exe = find_browser()
    if not exe:
        raise RuntimeError("未找到 Edge / Chrome，请先安装 Microsoft Edge")
    Path(profile_dir).mkdir(parents=True, exist_ok=True)
    args = [
        exe,
        f"--remote-debugging-port={int(port)}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--remote-allow-origins=*",
        "--window-size=1280,900",
        url,
    ]
    creation = 0
    if sys.platform == "win32":
        creation = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    process = subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation,
        close_fds=True,
    )
    deadline = time.time() + timeout
    while time.time() < deadline:
        if probe_debug_port(port):
            return "started"
        if process.poll() is not None:
            raise RuntimeError(
                f"浏览器启动后立刻退出（退出码 {process.returncode}）。"
                "可能是该登录 profile 正被另一个浏览器进程占用，请先全部关闭后重试"
            )
        time.sleep(0.3)
    raise RuntimeError("浏览器调试端口未就绪，请检查 Edge/Chrome 是否可正常启动")
