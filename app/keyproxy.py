"""本机 key 转发：真 API key 只留在助手自己（普通级别）的进程里，Claude 程序不拿真 key。

沙盒里的 Claude 程序拿到的是一个“替身口令”，请求发到这里；这里核对口令、只放行发消息和数 token 这几种请求，
再确认连进来的确实是助手自己启动的那个 Claude 程序（按连接查进程号），然后换上真 key 转给 api.anthropic.com。
Agent 就算看到替身口令（它在 Claude 程序的环境变量里），自己拿去用也会被拒：连接不是从那个进程来的。
（2026-12-02 用户：“怎么老能变着法子的读到我的 api key，严查！”）
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import re
import secrets
import socket
import time
from ctypes import wintypes

from aiohttp import ClientSession, ClientTimeout, web
from common import _t

UPSTREAM = "https://api.anthropic.com"
# 流式回答每隔十几秒就有一次心跳；这么久什么都没有，多半是网络换了（电脑睡过、换了 Wi-Fi、VPN 断了）、连接已经死了。
# 以前要等 15 分钟才放弃，这期间一直显示“思考中”（2026-12-30）
STREAM_QUIET = 180
BUSY = {500, 502, 503, 504, 529}       # Anthropic 那边的临时故障：等一等多半就好
# Claude 程序要用到的只有这几种；别的（文件、批量、管理接口……）一律不转
ALLOWED = {("POST", "/v1/messages"), ("POST", "/v1/messages/count_tokens")}
ALLOWED_PREFIX = {("GET", "/v1/models")}
# 模型列表只认 /v1/models 和 /v1/models/<模型名>：以前按开头比对，/v1/models/../files 转出去被规整成 /v1/files
# （2026-12-13 定时审查发现）
MODELS_PATH = re.compile(r"/v1/models(/[A-Za-z0-9][A-Za-z0-9._:@-]*)?")
DROP_REQ = {"host", "x-api-key", "authorization", "content-length", "accept-encoding", "connection", "transfer-encoding"}
DROP_RESP = {"content-length", "transfer-encoding", "content-encoding", "connection", "keep-alive"}

ACTIVE: "KeyProxy | None" = None       # 正在运行的转发（build_options 按它决定要不要走沙盒）


def owner_pid(client_port: int, server_port: int) -> int | None:
    """本机 TCP 连接（127.0.0.1:client_port → 127.0.0.1:server_port）是哪个进程发起的。查不到返回 None。"""
    try:
        iph = ctypes.WinDLL("iphlpapi")
    except OSError:
        return None

    class Row(ctypes.Structure):
        _fields_ = [("state", wintypes.DWORD), ("laddr", wintypes.DWORD), ("lport", wintypes.DWORD),
                    ("raddr", wintypes.DWORD), ("rport", wintypes.DWORD), ("pid", wintypes.DWORD)]
    size = wintypes.DWORD(0)
    AF_INET, TCP_TABLE_OWNER_PID_CONNECTIONS = 2, 4
    iph.GetExtendedTcpTable(None, ctypes.byref(size), False, AF_INET, TCP_TABLE_OWNER_PID_CONNECTIONS, 0)
    for _ in range(3):
        buf = ctypes.create_string_buffer(size.value + 4096)
        size = wintypes.DWORD(len(buf))
        if iph.GetExtendedTcpTable(buf, ctypes.byref(size), False, AF_INET, TCP_TABLE_OWNER_PID_CONNECTIONS, 0) == 0:
            break
    else:
        return None
    n = ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0]
    rows = ctypes.cast(ctypes.addressof(buf) + 4, ctypes.POINTER(Row * n)).contents
    for r in rows:
        if socket.ntohs(r.lport & 0xFFFF) == client_port and socket.ntohs(r.rport & 0xFFFF) == server_port:
            return int(r.pid)
    return None


def process_start(pid: int) -> int | None:
    """进程的启动时间（Windows 的 FILETIME 数）。进程号会被重复用：同一个号、启动时间不同就是另一个进程。查不到返回 None"""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except OSError:
        return None
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    h = k32.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        t = [wintypes.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(wintypes.HANDLE(h), *(ctypes.byref(x) for x in t)):
            return None
        return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime
    finally:
        k32.CloseHandle(wintypes.HANDLE(h))


def path_allowed(method: str, path: str, raw_path: str) -> bool:
    """这个请求转不转。raw_path 是没解码的原样路径：里面有 ..、%2e、%2f、; 这些会被规整成别的路径的，一律不转"""
    if re.search(r"\.\.|%2e|%2f|%5c|;|\\", raw_path, re.IGNORECASE):
        return False
    if (method, path) in ALLOWED:
        return True
    return method == "GET" and bool(MODELS_PATH.fullmatch(path))


KEEP_MAX_BYTES = 32 * 1024 * 1024      # 太大的请求不留（Anthropic 自己的上限也是 32 MB）


def is_main_request(body: bytes) -> bool:
    """是不是主对话的请求：带着“保留 1 小时”的缓存标记，工具里有派帮手的 Agent（帮手、验收、起标题的请求都没有）。
    对话内容里写着同样的字也不会认错：在 JSON 的字符串里引号前面都有反斜杠。"""
    return b'"ttl":"1h"' in body and b'"name":"Agent"' in body and len(body) <= KEEP_MAX_BYTES


def refresh_body(raw: bytes) -> bytes | None:
    """把主对话的上一次请求改成“只读一遍缓存、一个字也不生成”（max_tokens: 0，官方给预热、续缓存用的写法）。
    官方不准和 max_tokens: 0 一起用的参数在里面时返回 None：不续，也不冒险改别的参数（改了缓存就对不上）。"""
    d = json.loads(raw)
    if ((d.get("thinking") or {}).get("type") == "enabled" or (d.get("output_config") or {}).get("format")
            or (d.get("tool_choice") or {}).get("type") in ("any", "tool") or d.get("compaction")):
        return None
    d.pop("stream", None)
    d["max_tokens"] = 0
    return json.dumps(d, separators=(",", ":")).encode("ascii")


def _error(status: int, message: str) -> web.Response:
    return web.json_response({"type": "error", "error": {"type": "permission_error" if status == 403 else "authentication_error",
                                                         "message": message}}, status=status,
                             headers={"x-should-retry": "false"})


class KeyProxy:
    def __init__(self, get_key, log=print, check_pid: bool = True):
        self.get_key, self.log, self.check_pid = get_key, log, check_pid
        self.token = "sk-ant-sandbox-" + secrets.token_urlsafe(32)
        self.pids: dict[int, int | None] = {}      # 进程号 → 启动时间（核对时用：进程号会被别的进程重复用）
        self.url, self.port = "", 0
        self.refused = 0
        self.last_data: dict[object, float] = {}   # 正在进行的请求 → 最后一次收到数据的时间（心跳也算）
        self.down_at = 0.0                         # 最近一次连不上 Anthropic 是什么时候（连上了就清零）
        self.kept: dict | None = None              # 主对话的上一次请求（只在内存里，续缓存时原样再读一遍）
        # 服务器繁忙、连不上时问一声：几秒后再发一次？（返回 None = 不等，照常告诉 Claude 程序）。见 gui.Runner.wait_out
        self.on_busy = None
        self._runner = None
        self._session: ClientSession | None = None

    def quiet_since(self) -> float | None:
        """正在等服务器回应时，最后一次收到数据是什么时候；没有请求在等就是 None（比如正在跑命令）。"""
        return max(self.last_data.values(), default=None)

    async def start(self) -> "KeyProxy":
        global ACTIVE
        app = web.Application(client_max_size=64 * 1024 * 1024)
        app.router.add_route("*", "/{tail:.*}", self.handle)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._session = ClientSession(timeout=ClientTimeout(total=None, sock_connect=30, sock_read=900), auto_decompress=False)
        ACTIVE = self
        return self

    async def stop(self) -> None:
        global ACTIVE
        if ACTIVE is self:
            ACTIVE = None
        if self._session:
            await self._session.close()
        if self._runner:
            await self._runner.cleanup()

    def allow(self, pid) -> None:
        """助手刚启动的 Claude 程序：只有它的连接才转发。"""
        if pid:
            self.pids[int(pid)] = process_start(int(pid))

    async def refresh(self) -> dict:
        """续缓存：把主对话的上一次请求再读一遍，不生成回答，缓存重新算 1 小时。只按缓存读的价收钱（输入价的 5%）。
        返回 {"usage", "model", "at"}；没成返回 {"error", "again"}（again：网络、繁忙这类，过一会儿可以再试）。"""
        kept, key = self.kept, self.get_key() or ""
        if not kept or not key:
            return {"error": "nothing kept", "again": False}
        body = await asyncio.to_thread(refresh_body, kept["body"])
        if body is None:
            return {"error": "request can't be refreshed", "again": False}
        # 这里要自己读回答：让服务器别压缩（这个连接不自动解压）
        headers = {**kept["headers"], "x-api-key": key, "accept-encoding": "identity"}
        at = time.time()
        try:
            async with self._session.post(UPSTREAM + kept["path"], headers=headers, data=body, allow_redirects=False,
                                          timeout=ClientTimeout(total=40)) as r:
                text = await r.text()
                if r.status != 200:
                    return {"error": f"HTTP {r.status} {text[:200]}", "again": r.status in (408, 409, 429) or r.status >= 500}
                d = json.loads(text)
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {e}", "again": True}
        return {"usage": d.get("usage") or {}, "model": d.get("model") or "", "at": at}

    def refuse(self, why: str, status: int = 403) -> web.Response:
        self.refused += 1
        self.log(f"keyproxy refused: {why}")
        return _error(status, _t('本机转发拒绝了这个请求（{0}）', why))

    async def handle(self, request: web.Request) -> web.StreamResponse:
        if not secrets.compare_digest(request.headers.get("x-api-key", ""), self.token):
            return self.refuse(_t("口令不对"), 401)
        if not path_allowed(request.method, request.path, request.raw_path.split("?", 1)[0]):
            return self.refuse(_t('不转发 {0} {1}', request.method, request.path))
        if self.check_pid:
            peer = request.transport.get_extra_info("peername") if request.transport else None
            pid = owner_pid(peer[1], self.port) if peer else None
            if pid is None or pid not in self.pids:
                return self.refuse(_t('连接来自进程 {0}，不是远航启动的 Claude 程序', pid))
            # 以前记下的进程号永远有效：Claude 程序退出后这个号被沙盒里新开的程序拿到，就能借真 key 发请求、不进账本
            # （2026-12-13 定时审查发现）。现在还要启动时间对得上
            if self.pids[pid] is not None and process_start(pid) != self.pids[pid]:
                self.pids.pop(pid, None)
                return self.refuse(_t('连接来自进程 {0}，不是远航启动的 Claude 程序', pid))
        key = self.get_key() or ""
        if not key:
            return self.refuse(_t("还没填 API key"), 401)
        headers = {k: v for k, v in request.headers.items() if k.lower() not in DROP_REQ}
        headers["x-api-key"] = key
        body = await request.read()
        at = time.time()                          # 缓存保留多久从请求开始算
        call = object()
        self.last_data[call] = at
        try:
            while True:
                done = await self._forward(request, headers, body, at, call)
                if not isinstance(done, float):
                    return done
                if not await self._pause(request, done, call):
                    return web.Response(status=499)       # 等的时候你点了停止
                at = time.time()
        finally:
            self.last_data.pop(call, None)

    async def _pause(self, request: web.Request, secs: float, call: object) -> bool:
        """等几秒再重发。Claude 程序那头断开了（你点了停止）就返回 False。"""
        end = time.time() + secs
        while (left := end - time.time()) > 0:
            self.last_data[call] = time.time()            # 是在等，不是断线了
            await asyncio.sleep(min(1.0, left))
            if request.transport is None or request.transport.is_closing():
                return False
        return True

    async def _wait(self, status: int, request: web.Request, body: bytes) -> float | None:
        """主对话的请求没发成：要不要自己等几秒再发。Claude 程序等二十来秒就换成备用模型，长对话换一次要多花一块多。"""
        if not self.on_busy or request.path != "/v1/messages" or not is_main_request(body):
            return None
        try:
            secs = await self.on_busy(status)
        except Exception as e:  # noqa: BLE001
            self.log(f"keyproxy on_busy: {e!r}")
            return None
        return float(secs) if secs else None

    async def _forward(self, request: web.Request, headers: dict, body: bytes, at: float, call: object) -> web.StreamResponse | float:
        """转一次。返回一个数（秒）= 没成，过这么久再转一次。"""
        try:
            # 不跟着跳转走：跳到别的网站时 aiohttp 会把带 key 的请求头一起带过去（2026-12-13 安全测试实测）
            live = b'"stream":true' in body or b'"stream": true' in body
            up_cm = self._session.request(request.method, UPSTREAM + request.path_qs, headers=headers, data=body,
                                          allow_redirects=False,
                                          timeout=ClientTimeout(total=None, sock_connect=30, sock_read=STREAM_QUIET if live else 900))
            up = await up_cm.__aenter__()
        except Exception as e:  # noqa: BLE001  连不上 Anthropic：照常给 Claude 程序一个它认得的错误，它会重试
            self.down_at = time.time()         # 是这台电脑连不上，不是 Anthropic 报的 502：页面按这个说（以前写成“服务器出错（502）”）
            if secs := await self._wait(502, request, body):
                return secs
            return web.json_response({"type": "error", "error": {"type": "api_error", "message": f"Connection error: {e}"}},
                                     status=502)
        self.down_at = 0.0
        if up.status in BUSY and (secs := await self._wait(up.status, request, body)):
            await up_cm.__aexit__(None, None, None)
            return secs
        if up.status == 200 and request.path == "/v1/messages" and is_main_request(body):
            self.kept = {"body": body, "path": request.path_qs, "at": at,
                         "headers": {k: v for k, v in headers.items() if k.lower() != "x-api-key"}}
        resp = None
        try:
            resp = web.StreamResponse(status=up.status, headers={k: v for k, v in up.headers.items() if k.lower() not in DROP_RESP})
            if up.headers.get("content-encoding"):
                resp.headers["content-encoding"] = up.headers["content-encoding"]
            if up.status in (401, 403):
                # key 失效、没权限：重试多少次都一样。不说的话 Claude 程序当成临时故障，重试 10 次、等两三分钟才报错，
                # 页面上还写着“通常是临时的，不用管它”（2026-12-30 实测）
                resp.headers["x-should-retry"] = "false"
            await resp.prepare(request)
            async for chunk in up.content.iter_any():
                self.last_data[call] = time.time()
                await resp.write(chunk)
            await resp.write_eof()
            return resp
        except asyncio.TimeoutError:                      # 说到一半没了动静：断开，Claude 程序会自己重试
            self.down_at = time.time()
            self.log(f"keyproxy: no data for {STREAM_QUIET}s, dropped the connection")
            if request.transport is not None:
                request.transport.abort()
            return resp or web.Response(status=502)
        except (ConnectionResetError, ConnectionError):
            return resp or web.Response(status=499)       # Claude 程序那头断开了（比如你点了停止）
        finally:
            await up_cm.__aexit__(None, None, None)
