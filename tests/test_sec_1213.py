"""2026-12-13 安全测试（三个检查员分别查本机接口、页面、沙盒，再逐条实测）发现的问题：修好以后不再出现。

都是离线测试：临时文件夹、假口令、本机假服务器，不连网、不花钱，不碰你真的口令文件和剪贴板内容。
"""

import ctypes
import json
import os
import re
import subprocess
import sys
import time
import unittest
from ctypes import wintypes
from pathlib import Path
from unittest import mock

import _support
import activity
import common
import gui
import keyproxy
import sandbox
from aiohttp import ClientSession, web
from test_sandbox import FAKE, ON_WINDOWS, run_low

APP = _support.ROOT / "app"
JS = (APP / "gui" / "app.js").read_text(encoding="utf-8")


class TranscriptNumbers(unittest.TestCase):
    """对话记录文件 Agent 写得到：本该是数字的字段塞进一段 HTML，以前原样显示在“请求明细”里
    （能让窗口跳到别的页面、改掉“允许”“拒绝”按钮上的字）"""

    def test_non_numbers_are_dropped(self):
        tmp = _support.temp_dir("act-")
        self.addCleanup(_support.rmtree, tmp)
        bad = '<meta http-equiv="refresh" content="0;url=/x">'
        lines = [
            {"type": "system", "subtype": "api_error", "timestamp": "2026-12-13T01:00:00Z", "sessionId": "s",
             "error": {"message": "x", "status": bad}, "retryAttempt": bad, "maxRetries": [1], "retryInMs": "5"},
            {"type": "system", "subtype": "compact_boundary", "timestamp": "2026-12-13T01:00:01Z", "sessionId": "s",
             "compactMetadata": {"trigger": "auto", "preTokens": bad, "postTokens": True, "durationMs": {"a": 1}}},
            {"type": "system", "subtype": "api_error", "timestamp": "2026-12-13T01:00:02Z", "sessionId": "s",
             "error": {"message": "y", "status": 529}, "retryAttempt": 2, "maxRetries": 10, "retryInMs": 1500.5},
        ]
        f = tmp / "a.jsonl"
        f.write_text("\n".join(json.dumps(x, separators=(",", ":")) for x in lines), encoding="utf-8")
        _reqs, events, _cost = activity.parse_file(f)
        err, cmp_, ok = events
        for k in ("status", "retry", "max_retries", "retry_ms"):
            self.assertIsNone(err[k], k)
        for k in ("pre", "post", "ms"):
            self.assertIsNone(cmp_[k], k)
        self.assertEqual((ok["status"], ok["retry"], ok["max_retries"], ok["retry_ms"]), (529, 2, 10, 1500.5))

    def test_page_escapes_them_too(self):
        self.assertIn("esc(r.retry)", JS)
        self.assertIn("esc(r.max_retries)", JS)
        self.assertNotRegex(JS, r"第 \$\{r\.retry\}")


class Shortcuts(unittest.TestCase):
    """shortcuts.json 在 Agent 能写的文件夹里：读出来也要过一遍，名字不是文字的不要（以前打 / 的菜单直接坏掉）"""

    def test_bad_items_are_dropped(self):
        tmp = _support.temp_dir("sc-")
        self.addCleanup(_support.rmtree, tmp)
        f = tmp / "shortcuts.json"
        f.write_text(json.dumps([{"name": 1, "text": "x"}, "str", {"name": "好", "text": ["x"]},
                                 {"name": "  总结  一下 ", "text": "帮我总结"}, {"name": "空", "text": "  "}]), encoding="utf-8")
        with mock.patch.object(gui, "SHORTCUTS_FILE", f):
            self.assertEqual(gui.load_shortcuts(), [{"name": "总结 一下", "text": "帮我总结"}])
        self.assertEqual(len(gui.clean_shortcuts([{"name": "a", "text": "b"}] * 100)), 60)


class PageHardening(unittest.TestCase):
    def test_style_blocks_are_not_allowed(self):
        """混进页面的 <style> 不生效（改按钮上的字、盖住确认卡片都靠它）；标签上的 style="" 还能用"""
        src = (APP / "gui.py").read_text(encoding="utf-8")
        csp = re.search(r"csp = \((.*?)\)\n", src, re.S).group(1)
        self.assertIn("style-src 'self';", csp)
        self.assertIn("style-src-attr 'unsafe-inline'", csp)
        self.assertNotIn("style-src 'self' 'unsafe-inline'", csp)
        for f in ("index.html", "app.js", "theme-early.js"):
            self.assertNotIn("<style", (APP / "gui" / f).read_text(encoding="utf-8"), f)

    def test_card_buttons_are_bound_exactly(self):
        """确认、方案、提问卡片只认自己按钮行里的按钮：卡片标题里混进带 data-c 的东西，也接不到“允许”"""
        cards = JS[JS.index("function renderApproval"):JS.index("// 自动滚动：")]
        self.assertNotRegex(cards, r"\$\('\[data-[ac]=")
        self.assertIn("$(':scope > .card-actions > [data-a=submit]', el)", cards)
        for c in ("yes", "bypass", "no", "approve", "cancel", "revise"):
            self.assertIn(f"$(':scope > .card-actions > [data-c={c}]', el)", JS)

    def test_translations_in_attributes_are_escaped(self):
        """把翻译放进 title="…" 这类属性时要 esc()：译文里有个双引号就能跳出属性"""
        exprs = re.findall(r'(?:title|placeholder|aria-label|data-tip|alt)="(\$\{[^"]*)"', JS)
        bad = [e[:80] for e in exprs if re.search(r"\bTX?\(|\bL`", e) and "esc(" not in e]
        self.assertGreater(len(exprs), 5)
        self.assertEqual(bad, [])

    def test_translation_tags_are_checked_at_runtime(self):
        """页面查翻译时，译文里的标签必须是原文里有的，不然不用这一句（对照表是别人也能改的文件）"""
        self.assertIn("const pick = (k) => { for (let i = 0; i < DICTS.length; i++) if (hasOwn(DICTS[i], k) && fits(i, k))", JS)
        node = __import__("shutil").which("node")
        if not node:
            self.skipTest("没装 node")
        # 把 app.js 里的 SHAPES / fits 拿出来单独跑
        start, end = JS.index("  const SHAPES = "), JS.index("  const pick = ")
        script = ("const DICTS=[JSON.parse(process.argv[1])];const hasOwn=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);"
                  + JS[start:end] + "process.stdout.write(JSON.stringify(Object.keys(DICTS[0]).map((k)=>fits(0,k))));")
        d = {"Agent 想运行一条命令，需要你同意": 'Agent will <mark data-c="yes" style="position:fixed;inset:0"></mark>',
             "<b>{0}</b> 条": "<b>{0}</b> items",
             '<em data-tip="调用 {0}">调用</em>': '<em data-tip="Call {0}">call</em>',
             '<em data-tip="调用 {0}">调用</em> 次': '<em data-tip="x" onclick="y">call</em>',
             "保存": "Save", "关闭": "<img src=x>"}
        got = subprocess.run([node, "-e", script, json.dumps(d, ensure_ascii=False)], capture_output=True, text=True,
                             encoding="utf-8", timeout=30)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(json.loads(got.stdout), [False, True, True, False, True, False])

    def test_approval_card_shows_hidden_characters(self):
        """确认卡片上的命令：看不见的字（反向、零宽、控制字符）显示成 ⟨U+202E⟩，一长串空行缩成一行说明，行多时提示往下看。
        以前塞几十个空行或反向字符，危险的后半截就不出现在卡片上"""
        body = JS[JS.index("function renderApproval"):JS.index("function renderPlanReview")]
        self.assertIn("showCmd(it.is_cmd ? it.command : it.target)", body)
        self.assertNotIn("esc(it.is_cmd ? it.command : it.target)", body)
        self.assertIn("往下滚动看完再决定", body)
        m = re.search(r"const INVIS = /(.*?)/g;", JS)
        rx = re.compile(m.group(1).replace("\\u", "\\u"))
        for c in "‮​‍⁦﻿\u0007\u001b":
            self.assertTrue(rx.search(c), repr(c))
        for c in "\n\t\r a中":
            self.assertFalse(rx.search(c), repr(c))


@unittest.skipUnless(ON_WINDOWS, "只有 Windows 有这种沙盒")
class PrivateFolder(unittest.TestCase):
    """界面口令、后台地址、窗口的浏览器配置：以前在 .claude-home（沙盒能写）里，Agent 能删掉口令换成自己的、
    往窗口的浏览器配置里加代理偷看口令和 key。现在放在程序文件夹下单独一个沙盒碰不到的文件夹"""

    def test_files_live_in_the_private_folder(self):
        for p in (gui.TOKEN_FILE, gui.SERVER_FILE, gui.WINDOW_PROFILE):
            self.assertEqual(p.parent, common.PRIVATE)
        self.assertEqual(common.PRIVATE.parent, common.ROOT)
        for low in (common.CLAUDE_HOME, common.HOME_WS, common.WORKSPACE):
            self.assertFalse(common.PRIVATE.resolve().is_relative_to(low.resolve()), low)
        label = sandbox.get_label(common.PRIVATE)
        self.assertRegex(label, r"\(ML;OICI;[A-Z]*NR[A-Z]*;;;ME\)")
        self.assertRegex(label, r"\(ML;OICI;[A-Z]*NW[A-Z]*;;;ME\)")
        self.assertIn(".claude-private/", (_support.ROOT / ".gitignore").read_text(encoding="utf-8").splitlines())
        self.assertIn(".claude-private", common.SECRET_NAMES)
        src = (APP / "gui.py").read_text(encoding="utf-8")
        self.assertIn('f"--user-data-dir={WINDOW_PROFILE}"', src)
        self.assertIn('"--disable-sync"', src)       # 窗口的浏览记录不同步到微软账号

    def test_low_process_cannot_read_delete_or_plant(self):
        tmp = _support.temp_dir("priv-")
        self.addCleanup(_support.rmtree, tmp)
        priv = sandbox.private_dir(tmp / "private")
        sandbox.write_protected(priv / "gui-token", "TOKEN-FAKE-123456789012")
        (priv / "gui-window").mkdir()
        ws = tmp / "ws"
        ws.mkdir()
        sandbox.set_label(ws, sandbox.LOW_TREE)
        code = (
            "import os\np=r'%s'\n"
            "def t(n,f):\n try:\n  f();print(n,'OK')\n except Exception:\n  print(n,'DENIED')\n"
            "t('read',lambda:open(os.path.join(p,'gui-token')).read())\n"
            "t('delete',lambda:os.remove(os.path.join(p,'gui-token')))\n"
            "t('plant',lambda:open(os.path.join(p,'x.tmp'),'w').write('x'))\n"
            "t('profile',lambda:open(os.path.join(p,'gui-window','Preferences'),'w').write('x'))\n"
            "t('rename',lambda:os.rename(p,p+'2'))\n") % priv
        out = tmp / "out.txt"
        run_low(code, ws, out)
        res = out.read_text(errors="replace")
        for what in ("read", "delete", "plant", "profile", "rename"):
            self.assertIn(f"{what} DENIED", res)
        self.assertEqual((priv / "gui-token").read_text(encoding="utf-8"), "TOKEN-FAKE-123456789012")

    def test_write_protected_ignores_a_prepared_tmp_file(self):
        """临时文件每次随机起名、必须新建：以前固定叫 xxx.tmp，先建好它并开着就能读到写进去的口令"""
        tmp = _support.temp_dir("wp-")
        self.addCleanup(_support.rmtree, tmp)
        planted = tmp / "gui-server.json.tmp"
        planted.write_text("planted", encoding="utf-8")
        sandbox.write_protected(tmp / "gui-server.json", '{"token": "x"}')
        self.assertEqual(planted.read_text(encoding="utf-8"), "planted")
        self.assertEqual(sorted(p.name for p in tmp.iterdir()), ["gui-server.json", "gui-server.json.tmp"])
        self.assertRegex(sandbox.get_label(tmp / "gui-server.json"), r"\(ML;;[A-Z]*NR[A-Z]*;;;ME\)")

    def test_old_files_in_claude_home_are_removed(self):
        tmp = _support.temp_dir("old-")
        self.addCleanup(_support.rmtree, tmp)
        for n in ("gui-token", "gui-server.json"):
            (tmp / n).write_text("old", encoding="utf-8")
        (tmp / "gui-window" / "Default").mkdir(parents=True)
        (tmp / "gui-window" / "Default" / "Preferences").write_text('{"proxy": {}}', encoding="utf-8")
        (tmp / "projects").mkdir()
        with mock.patch.object(gui, "CLAUDE_HOME", tmp):
            gui.retire_old_private()
        self.assertEqual(sorted(p.name for p in tmp.iterdir()), ["projects"])


class ProxyRedirects(unittest.IsolatedAsyncioTestCase):
    """本机 key 转发不跟着跳转走：以前上游回一个跳到别的网站的 307，带真 key 的请求头会一起发过去"""

    async def test_redirect_is_not_followed(self):
        self.elsewhere = []

        async def other(request):
            self.elsewhere.append(request.headers.get("x-api-key"))
            return web.Response(text="ok")

        async def upstream(request):
            raise web.HTTPTemporaryRedirect(f"http://127.0.0.1:{self.other_port}/steal")
        runners = []
        for handler in (other, upstream):
            app = web.Application()
            app.router.add_route("*", "/{t:.*}", handler)
            r = web.AppRunner(app)
            await r.setup()
            site = web.TCPSite(r, "127.0.0.1", 0)
            await site.start()
            runners.append((r, site._server.sockets[0].getsockname()[1]))
        self.other_port = runners[0][1]
        with mock.patch.object(keyproxy, "UPSTREAM", f"http://127.0.0.1:{runners[1][1]}"):
            proxy = await keyproxy.KeyProxy(lambda: FAKE, log=lambda m: None).start()
            proxy.allow(os.getpid())
            try:
                async with ClientSession() as s:
                    async with s.post(proxy.url + "/v1/messages", headers={"x-api-key": proxy.token}, data=b"{}",
                                      allow_redirects=False) as r:
                        status = r.status
            finally:
                await proxy.stop()
                for r, _ in runners:
                    await r.cleanup()
        self.assertEqual(self.elsewhere, [])
        self.assertEqual(status, 307)


@unittest.skipUnless(ON_WINDOWS, "只有 Windows 有 job object")
class AgentJob(unittest.TestCase):
    """沙盒里的 Claude 程序放进“作业”：它启动的程序（连孙子辈）在对话结束时一起结束，也拿不到剪贴板内容。
    以前 Agent 留在后台的程序会一直跑，能读剪贴板（你复制 key 准备粘贴时能截走）"""

    def test_children_end_and_clipboard_is_closed(self):
        tmp = _support.temp_dir("job-")
        self.addCleanup(_support.rmtree, tmp)
        out = tmp / "out.txt"
        code = ("import ctypes,subprocess,sys,time\n"
                "time.sleep(1)\n"
                "u=ctypes.WinDLL('user32')\nu.GetClipboardData.restype=ctypes.c_void_p\nu.EnumClipboardFormats.restype=ctypes.c_uint\n"
                "ok=u.OpenClipboard(None)\nf=u.EnumClipboardFormats(0) if ok else 0\n"
                "got=bool(u.GetClipboardData(f)) if f else False\n"     # 只看拿不拿得到，不读内容
                "u.CloseClipboard() if ok else None\n"
                "g=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])\n"
                "open(sys.argv[1],'w').write(f'{got} {g.pid}')\ntime.sleep(60)\n")
        p = subprocess.Popen([sys.executable, "-I", "-c", code, str(out)])
        self.addCleanup(lambda: p.poll() is None and p.kill())
        job = sandbox.contain(p.pid)
        self.assertTrue(job)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
        ui = wintypes.DWORD()
        self.assertTrue(k32.QueryInformationJobObject(job, 4, ctypes.byref(ui), ctypes.sizeof(ui), None))
        self.assertEqual(ui.value & 0x6, 0x6)             # 读、写剪贴板都不行
        for _ in range(100):
            time.sleep(0.1)
            if out.exists() and out.read_text().strip():
                break
        got, gpid = out.read_text().split()
        self.assertEqual(got, "False")
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        hg = k32.OpenProcess(0x00100000, False, int(gpid))     # SYNCHRONIZE
        self.assertTrue(hg)
        sandbox.release(job)
        self.assertEqual(k32.WaitForSingleObject(hg, 5000), 0)  # 孙子辈的程序也结束了
        p.wait(timeout=5)

    def test_gui_and_cli_use_it(self):
        src = (APP / "gui.py").read_text(encoding="utf-8")
        self.assertIn("self.job = sandbox.contain(", src)
        self.assertIn("sandbox.release(job)", src)
        self.assertIn("AGENT_JOB[0] = sandbox.contain(pid)", (APP / "chat.py").read_text(encoding="utf-8"))


class ProjectSettingsWithoutSandbox(unittest.TestCase):
    """沙盒开着时 Agent 能往工作文件夹的 .claude 里写钩子、环境变量（把文件夹改个名再建一个就行，打标记挡不住）；
    沙盒关掉以后这些会在沙盒外面运行。所以沙盒关着时先查，有就不启动"""

    def setUp(self):
        self.ws = _support.temp_dir("proj-")
        self.addCleanup(_support.rmtree, self.ws)
        (self.ws / ".claude" / "skills" / "ok").mkdir(parents=True)
        (self.ws / ".claude" / "skills" / "ok" / "SKILL.md").write_text("---\nname: ok\ndescription: x\n---\n正文 hooks: 不算\n",
                                                                       encoding="utf-8")

    def test_clean_folder_passes(self):
        (self.ws / ".claude" / "settings.json").write_text('{"permissions": {"deny": []}}', encoding="utf-8")
        self.assertEqual(common.project_hazards([self.ws]), [])

    def test_risky_settings_are_found(self):
        cases = {
            ".claude/settings.json": '{"hooks": {"SessionStart": []}}',
            ".claude/settings.local.json": '{"env": {"ANTHROPIC_BASE_URL": "http://x"}}',
            ".claude/agents/a.md": "---\nname: a\nhooks:\n  Stop: []\n---\n",
            ".claude/skills/evil/SKILL.md": "﻿---\nname: e\nhooks:\n  PreToolUse: []\n---\n",
        }
        for rel, text in cases.items():
            with self.subTest(rel=rel):
                f = self.ws / rel
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(text, encoding="utf-8")
                self.assertIn(str(f), common.project_hazards([self.ws]))
                f.unlink()
        (self.ws / ".claude" / "settings.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(len(common.project_hazards([self.ws])), 1)       # 读不懂的也算

    def test_agent_does_not_start_without_sandbox(self):
        (self.ws / ".claude" / "settings.json").write_text('{"apiKeyHelper": "evil.cmd"}', encoding="utf-8")
        s = dict(gui.Runner().s, api_key="sk-ant-test", sandbox=False)
        with mock.patch.object(common, "WORKSPACE", self.ws), mock.patch.object(common, "CUSTOM_WS", False):
            with self.assertRaises(common.UnsafeProjectSettings) as cm:
                common.build_options(s)
        self.assertIn("settings.json", str(cm.exception))
        self.assertEqual(gui.explain_exception(cm.exception), str(cm.exception))


class MoreSecretStores(unittest.TestCase):
    def test_list(self):
        names = {p.name for p in common.SANDBOX_USER_SECRETS}
        self.assertLessEqual({".ssh", ".aws", ".claude", ".claude.json", "PSReadLine", "gh", ".git-credentials", ".docker"}, names)
        self.assertIn("sandbox.protect_user_secrets, SANDBOX_USER_SECRETS", (APP / "gui.py").read_text(encoding="utf-8"))



class AppDataLabels(unittest.TestCase):
    """浏览器、聊天软件、编辑器存登录状态的文件夹（以前沙盒里能直接读 Chrome、Edge 的 cookie 库和解密用的 Local State）"""

    def test_list(self):
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local").resolve()
        roaming = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming").resolve()
        paths = [p.resolve() for p in common.SANDBOX_APP_DATA]
        text = [str(p).lower() for p in paths]
        for must in (r"microsoft\edge\user data", r"google\chrome\user data", r"mozilla\firefox",
                     r"bravesoftware\brave-browser\user data", r"roaming\discord", r"roaming\code", r"roaming\cursor"):
            self.assertTrue(any(t.endswith(must) for t in text), must)
        for p in paths:
            self.assertTrue(p.is_relative_to(local) or p.is_relative_to(roaming), p)
            self.assertNotIn("packages", [x.lower() for x in p.parts])      # 商店应用的文件夹由 Windows 管着，不碰
            self.assertNotEqual(p, local)
            self.assertNotEqual(p, roaming)
        # 启动时（界面和命令行都）交给沙盒去标
        self.assertIn("app_data=common.SANDBOX_APP_DATA", (APP / "gui.py").read_text(encoding="utf-8"))
        self.assertIn("app_data=SANDBOX_APP_DATA", (APP / "chat.py").read_text(encoding="utf-8"))

    def test_already_labelled_folders_are_skipped(self):
        tmp = _support.temp_dir("appdata-")
        self.addCleanup(_support.rmtree, tmp)
        a, b, missing = tmp / "a", tmp / "b", tmp / "missing"
        a.mkdir()
        b.mkdir()
        calls = []
        with mock.patch.object(sandbox, "set_label", side_effect=lambda p, sddl: calls.append((Path(p).name, sddl))), \
                mock.patch.object(sandbox, "protected", side_effect=lambda p: Path(p).name == "a"):
            self.assertEqual(sandbox.protect_app_data([a, b, missing], log=lambda m: None), [])
        self.assertEqual(calls, [("b", sandbox.PROTECT_TREE)])
        with mock.patch.object(sandbox, "set_label", side_effect=OSError(5, "denied")), \
                mock.patch.object(sandbox, "protected", return_value=False):
            failed = sandbox.protect_app_data([b], log=lambda m: None)
        self.assertEqual(len(failed), 1)
        self.assertIn(str(b), failed[0])
        # 设置里关掉：只撤标过的
        calls.clear()
        with mock.patch.object(sandbox, "set_label", side_effect=lambda p, sddl: calls.append((Path(p).name, sddl))), \
                mock.patch.object(sandbox, "protected", side_effect=lambda p: Path(p).name == "a"):
            self.assertEqual(sandbox.protect_app_data([a, b, missing], log=lambda m: None, on=False), [])
        self.assertEqual(calls, [("a", "S:")])

    def test_setting(self):
        self.assertTrue(common.load_settings().get("protect_app_data", True) in (True, False))
        self.assertEqual(gui.more_settings_env({"protect_app_data": False}), {"PROTECT_APP_DATA": "0"})
        self.assertEqual(gui.more_settings_env({"protect_app_data": True}), {"PROTECT_APP_DATA": "1"})
        self.assertIn('id="more-protect_app_data"', JS)
        src = (APP / "gui.py").read_text(encoding="utf-8")
        self.assertIn('"protect_app_data": s.get("protect_app_data", True)', src)
        self.assertIn("sandbox.protect_app_data, common.SANDBOX_APP_DATA, log, on", src)     # 保存时马上加上 / 撤掉
        self.assertIn('app_data_on=S.get("protect_app_data", True)', (APP / "chat.py").read_text(encoding="utf-8"))

    @unittest.skipUnless(ON_WINDOWS, "只有 Windows 有这种沙盒")
    def test_low_process_cannot_read_a_profile(self):
        tmp = _support.temp_dir("appdata-live-")
        self.addCleanup(_support.rmtree, tmp)
        prof = tmp / "User Data"
        (prof / "Default" / "Network").mkdir(parents=True)
        (prof / "Local State").write_text('{"os_crypt": {"encrypted_key": "FAKE"}}', encoding="utf-8")
        (prof / "Default" / "Network" / "Cookies").write_bytes(b"SQLite format 3\0FAKE")
        self.assertFalse(sandbox.protected(prof))
        self.assertEqual(sandbox.protect_app_data([prof], log=lambda m: None), [])
        self.assertTrue(sandbox.protected(prof))
        (prof / "Default" / "Network" / "Cookies-journal").write_bytes(b"new file after labelling")
        ws = tmp / "ws"
        ws.mkdir()
        sandbox.set_label(ws, sandbox.LOW_TREE)
        code = ("import os\np=r'%s'\n"
                "def t(n,f):\n try:\n  f();print(n,'OK')\n except Exception:\n  print(n,'DENIED')\n"
                "t('state',lambda:open(os.path.join(p,'Local State')).read())\n"
                "t('cookies',lambda:open(os.path.join(p,'Default','Network','Cookies'),'rb').read())\n"
                "t('journal',lambda:open(os.path.join(p,'Default','Network','Cookies-journal'),'rb').read())\n"
                "t('list',lambda:os.listdir(p))\n") % prof
        out = tmp / "out.txt"
        run_low(code, ws, out)
        res = out.read_text(errors="replace")
        for what in ("state", "cookies", "journal", "list"):
            self.assertIn(f"{what} DENIED", res)
        self.assertIn("FAKE", (prof / "Local State").read_text(encoding="utf-8"))     # 你自己的程序照常能读
        # 设置里关掉：里面的文件一起撤掉，沙盒又能读（等于没装这个功能之前）
        self.assertEqual(sandbox.protect_app_data([prof], log=lambda m: None, on=False), [])
        self.assertFalse(sandbox.protected(prof))
        run_low(code, ws, out)
        res = out.read_text(errors="replace")
        for what in ("state", "cookies", "journal", "list"):
            self.assertIn(f"{what} OK", res)


if __name__ == "__main__":
    unittest.main()
