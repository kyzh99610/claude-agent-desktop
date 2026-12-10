"""Windows 安全沙盒和本机 key 转发（2026-12-02 用户：“怎么老能变着法子的读到我的 api key，严查！”）。

都是离线测试：用假 key、临时文件夹，起一个本机假“Anthropic”接收转发过来的请求，不连网、不花钱。
低级别进程那几条用和沙盒一样的办法（CreateProcessAsUser + 低完整性令牌）真跑一个 Python，看系统拦不拦。
"""

import asyncio
import ctypes
import json
import os
import subprocess
import sys
import unittest
from ctypes import wintypes
from pathlib import Path
from unittest import mock

import _support
import common
import gui
import keyproxy
import sandbox
from aiohttp import ClientSession, web

FAKE = "sk-ant-api03-FAKE-" + "x7Q2" * 20
ON_WINDOWS = sys.platform == "win32"


def run_low(code: str, cwd: Path, out: Path) -> int:
    """在低完整性级别下跑一段 Python（和沙盒里的 Claude 程序同一个级别），输出写到 out。"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    adv.DuplicateTokenEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                     ctypes.POINTER(wintypes.HANDLE)]
    adv.SetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    adv.GetLengthSid.argtypes = [ctypes.c_void_p]
    tok, new, sid = wintypes.HANDLE(), wintypes.HANDLE(), ctypes.c_void_p()
    assert adv.OpenProcessToken(k32.GetCurrentProcess(), 0x2 | 0x8 | 0x1 | 0x80, ctypes.byref(tok))
    assert adv.DuplicateTokenEx(tok, 0x02000000, None, 2, 1, ctypes.byref(new))
    assert adv.ConvertStringSidToSidW("S-1-16-4096", ctypes.byref(sid))

    class SA(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]
    label = SA(sid, 0x20)
    assert adv.SetTokenInformation(new, 25, ctypes.byref(label), ctypes.sizeof(label) + adv.GetLengthSid(sid))

    class SI(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("r", wintypes.LPWSTR), ("d", wintypes.LPWSTR), ("t", wintypes.LPWSTR),
                    *[(f"x{i}", wintypes.DWORD) for i in range(7)], ("flags", wintypes.DWORD), ("show", wintypes.WORD),
                    ("cb2", wintypes.WORD), ("r2", ctypes.c_void_p), ("hin", wintypes.HANDLE), ("hout", wintypes.HANDLE),
                    ("herr", wintypes.HANDLE)]

    class PI(ctypes.Structure):
        _fields_ = [("hp", wintypes.HANDLE), ("ht", wintypes.HANDLE), ("pid", wintypes.DWORD), ("tid", wintypes.DWORD)]
    import msvcrt
    with open(out, "w") as f:
        h = msvcrt.get_osfhandle(f.fileno())
        os.set_handle_inheritable(h, True)
        si, pi = SI(), PI()
        si.cb, si.flags, si.hout, si.herr = ctypes.sizeof(si), 0x100, h, h
        cmd = ctypes.create_unicode_buffer(subprocess.list2cmdline([sys.executable, "-I", "-c", code]))
        adv.CreateProcessAsUserW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                             wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
                                             ctypes.POINTER(SI), ctypes.POINTER(PI)]
        assert adv.CreateProcessAsUserW(new, None, cmd, None, None, True, 0x08000000, None, str(cwd), ctypes.byref(si), ctypes.byref(pi))
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject(pi.hp, 60000)
        code_ = wintypes.DWORD()
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GetExitCodeProcess(pi.hp, ctypes.byref(code_))
    return code_.value


@unittest.skipUnless(ON_WINDOWS, "只有 Windows 有这种沙盒")
class Labels(unittest.TestCase):
    def setUp(self):
        self.tmp = _support.temp_dir("sandbox-")
        self.addCleanup(_support.rmtree, self.tmp)
        self.home, self.ws = self.tmp / "home", self.tmp / "ws"
        (self.ws / ".git").mkdir(parents=True)
        (self.home / "projects").mkdir(parents=True)
        (self.home / "projects" / "old.jsonl").write_text("{}", encoding="utf-8")
        self.env = self.tmp / ".env"
        self.env.write_text("ANTHROPIC_API_KEY=" + FAKE + "\n", encoding="utf-8")
        self.token = self.home / "gui-token"
        self.token.write_text("TOKEN-FAKE-123456789012", encoding="utf-8")
        with mock.patch.object(sandbox, "agent_cli", lambda home: home / "agent-bin" / "claude.exe"):
            self.st = sandbox.prepare(root=self.tmp, home=self.home, workspaces=[self.ws], secrets=[self.env, self.token],
                                      log=lambda m: None)

    def low(self, code: str) -> str:
        out = self.tmp / "out.txt"
        run_low(code, self.ws, out)
        return out.read_text(errors="replace")

    def test_prepare_marks_everything(self):
        """存密钥的文件：低级别不准读；工作文件夹、配置文件夹（连里面已有的文件）：低级别能写；存档用的 .git：只读"""
        self.assertTrue(self.st["ok"], self.st)
        self.assertIn("NR", sandbox.get_label(self.env))
        self.assertIn("NR", sandbox.get_label(self.token))
        self.assertIn(";LW)", sandbox.get_label(self.ws))
        self.assertIn(";LW)", sandbox.get_label(self.home / "projects" / "old.jsonl"))
        self.assertIn(";ME)", sandbox.get_label(self.ws / ".git"))
        self.assertIn(";ME)", sandbox.get_label(self.home / "snapshots"))

    def test_low_process_cannot_read_the_key_file_however_it_is_written(self):
        """沙盒里的程序：.env 怎么写路径都读不到（系统拒绝，不是靠检查文字）；工作文件夹里照常能写"""
        for p in (str(self.env), str(self.env).replace("\\", "/"), "../.env", "..\\.\\.env"):
            with self.subTest(path=p):
                self.assertIn("Permission", self.low(f"print(open(r'{p}').read())"))
        self.assertIn("Permission", self.low(f"print(open(r'{self.token}').read())"))
        self.assertIn("wrote", self.low("open('made.txt','w').write('x'); print('wrote')"))
        self.assertIn("Permission", self.low(f"open(r'{self.ws / '.git' / 'config'}','w').write('x')"))
        self.assertNotIn(FAKE, self.low(f"print(open(r'{self.env}').read())"))

    def test_rewritten_secret_files_stay_protected(self):
        """改设置时重写 .env、重新生成口令文件：新文件从一开始就带着“不准读”的标记（以前写临时文件再改名，新文件不带）"""
        sandbox.write_protected(self.env, "ANTHROPIC_API_KEY=" + FAKE + "\nX=1\n")
        self.assertIn("NR", sandbox.get_label(self.env))
        self.assertIn("Permission", self.low(f"print(open(r'{self.env}').read())"))
        srv = self.home / "gui-server.json"
        sandbox.write_protected(srv, json.dumps({"token": "TOKEN-FAKE"}))
        self.assertIn("Permission", self.low(f"print(open(r'{srv}').read())"))

    def test_other_secret_stores_on_the_computer(self):
        """~/.claude（Claude Code 的登录信息、文件备份）、~/.claude.json、~/.ssh：沙盒里的程序也读不到，以后新建的文件也带上；
        不存在的跳过；某一处标不上只记一笔，沙盒照常开"""
        fake_claude, fake_json = self.tmp / "u" / ".claude", self.tmp / "u" / ".claude.json"
        (fake_claude / "file-history").mkdir(parents=True)
        (fake_claude / "file-history" / "backup@v1").write_text("ANTHROPIC_API_KEY=" + FAKE, encoding="utf-8")
        fake_json.write_text('{"oauthAccount": {}}', encoding="utf-8")
        missing = self.tmp / "u" / ".ssh"
        self.assertEqual(sandbox.protect_user_secrets([fake_claude, fake_json, missing], log=lambda m: None), [])
        (fake_claude / ".credentials.json").write_text('{"token": "FAKE"}', encoding="utf-8")     # 标完以后新建的
        for p in (fake_claude / "file-history" / "backup@v1", fake_json, fake_claude / ".credentials.json"):
            with self.subTest(path=p.name):
                self.assertIn("Permission", self.low(f"print(open(r'{p}').read())"))
        real = sandbox.set_label

        def flaky(path, sddl):
            if Path(path) == fake_json:
                raise OSError(5, "locked")
            return real(path, sddl)
        with mock.patch.object(sandbox, "set_label", flaky), \
                mock.patch.object(sandbox, "agent_cli", lambda home: home / "agent-bin" / "claude.exe"):
            st = sandbox.prepare(root=self.tmp, home=self.home, workspaces=[self.ws], secrets=[self.env],
                                 user_secrets=[fake_claude, fake_json], log=lambda m: None)
        self.assertTrue(st["ok"])
        self.assertEqual(len(st["warnings"]), 1)

    def test_low_process_cannot_read_another_programs_memory(self):
        """同一个账号的普通程序能读出别的程序内存里的 key（实测）；低级别的程序打不开普通级别的进程"""
        holder = subprocess.Popen([sys.executable, "-c", f"import time; s = {FAKE!r}; time.sleep(60)"])
        self.addCleanup(holder.kill)
        code = ("import ctypes; k=ctypes.WinDLL('kernel32', use_last_error=True); "
                f"h=k.OpenProcess(0x0410, False, {holder.pid}); print('opened' if h else 'refused', ctypes.get_last_error())")
        self.assertIn("refused", self.low(code))


class Proxy(unittest.IsolatedAsyncioTestCase):
    """本机 key 转发：替身口令换成真 key；口令不对、路径不对、不是那个进程连进来的，一律拒绝"""

    async def asyncSetUp(self):
        self.seen = []

        async def upstream(request):
            self.seen.append((request.method, request.path, request.headers.get("x-api-key"), await request.read()))
            resp = web.StreamResponse(status=200, headers={"content-type": "text/event-stream"})
            await resp.prepare(request)
            for part in (b"event: a\n\n", b"event: b\n\n"):
                await resp.write(part)
            await resp.write_eof()
            return resp
        app = web.Application()
        app.router.add_route("*", "/{t:.*}", upstream)
        self.up = web.AppRunner(app)
        await self.up.setup()
        site = web.TCPSite(self.up, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.patch = mock.patch.object(keyproxy, "UPSTREAM", f"http://127.0.0.1:{port}")
        self.patch.start()
        self.proxy = await keyproxy.KeyProxy(lambda: FAKE, log=lambda m: None).start()

    async def asyncTearDown(self):
        await self.proxy.stop()
        await self.up.cleanup()
        self.patch.stop()

    async def post(self, path="/v1/messages", token=None, method="POST"):
        async with ClientSession() as s:
            async with s.request(method, self.proxy.url + path, headers={"x-api-key": token or self.proxy.token},
                                 data=b'{"model":"x"}') as r:
                return r.status, await r.read()

    async def test_only_the_registered_program_gets_the_real_key(self):
        status, _ = await self.post()
        self.assertEqual(status, 403)                     # 这个测试进程没登记：替身口令对也不转发
        self.assertEqual(self.seen, [])
        self.proxy.allow(os.getpid())
        status, body = await self.post("/v1/messages?beta=true")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"event: a\n\nevent: b\n\n")   # 流式内容原样转回
        self.assertEqual(self.seen[0][:3], ("POST", "/v1/messages", FAKE))   # 换上了真 key

    async def test_wrong_token_or_path_is_refused(self):
        self.proxy.allow(os.getpid())
        self.assertEqual((await self.post(token="sk-ant-guess"))[0], 401)
        for method, path in (("POST", "/v1/files"), ("GET", "/v1/messages/batches"), ("POST", "/v1/organizations/x")):
            with self.subTest(path=path):
                self.assertEqual((await self.post(path, method=method))[0], 403)
        self.assertEqual(self.seen, [])
        self.assertTrue(self.proxy.token.startswith("sk-ant-sandbox-"))
        self.assertNotIn(FAKE, self.proxy.token)


class Options(unittest.TestCase):
    """沙盒开着时，交给 Claude 程序的：低级别副本、转发地址、替身口令、PowerShell；真 key、key_helper 一样都不给"""

    def test_sandbox_options(self):
        s = dict(gui.Runner().s, api_key=FAKE, sandbox=True)
        fake_proxy = mock.Mock(url="http://127.0.0.1:5555", token="sk-ant-sandbox-standin")
        with mock.patch.object(keyproxy, "ACTIVE", fake_proxy), \
                mock.patch.object(common, "headless_browser", lambda: None), \
                mock.patch.dict(sandbox.STATE, {"ok": True, "cli": r"C:\x\agent-bin\claude.exe", "tmp": r"C:\x\agent-tmp"}):
            o = common.build_options(s)
        self.assertEqual(str(o.cli_path), r"C:\x\agent-bin\claude.exe")
        self.assertEqual(o.env["ANTHROPIC_BASE_URL"], "http://127.0.0.1:5555")
        self.assertEqual(o.env["ANTHROPIC_API_KEY"], "sk-ant-sandbox-standin")
        self.assertEqual(o.env["TEMP"], r"C:\x\agent-tmp")
        self.assertEqual(o.env["CLAUDE_CODE_USE_POWERSHELL_TOOL"], "1")
        self.assertNotIn("CLAUDE_CODE_GIT_BASH_PATH", o.env)
        self.assertIn("PowerShell", o.tools)
        self.assertNotIn("Bash", o.tools)
        self.assertTrue(all("Bash" not in a.tools for a in o.agents.values()))
        self.assertNotIn("apiKeyHelper", json.loads(o.settings))
        self.assertNotIn(FAKE, json.dumps(o.env) + json.dumps(o.settings))
        self.assertIn("安全沙盒", o.system_prompt["append"])
        # Edge 在低级别下起不来，放到沙盒外面又等于开口子：没装沙盒用的无界面 Chromium 时，沙盒里不提供浏览器工具
        # （装了的情况见 test_tools_1210.BrowserConfig）
        self.assertNotIn("browser", o.mcp_servers)
        self.assertFalse([t for t in o.allowed_tools if t.startswith("mcp__browser__")])
        self.assertTrue(o.env["npm_config_cache"].startswith(r"C:\x\agent-tmp"))
        self.assertFalse([p for p in o.env["PATH"].split(os.pathsep) if p.lower().rstrip("\\/").endswith(("git\\usr\\bin", "git\\bin"))])

    def test_sandbox_off_or_not_ready_keeps_the_old_way(self):
        """关掉、或者没准备好：照原来的方式（key_helper 交 key、Git Bash），不会半开半关"""
        for state, on in (({"ok": False}, True), ({"ok": True, "cli": "x", "tmp": "y"}, False)):
            with self.subTest(state=state, on=on), mock.patch.object(keyproxy, "ACTIVE", mock.Mock(url="u", token="t")), \
                    mock.patch.dict(sandbox.STATE, state):
                o = common.build_options(dict(gui.Runner().s, api_key=FAKE, sandbox=on))
                self.assertIsNone(o.cli_path)
                self.assertIn("apiKeyHelper", json.loads(o.settings))
                self.assertNotIn("ANTHROPIC_BASE_URL", o.env)


if __name__ == "__main__":
    unittest.main()
