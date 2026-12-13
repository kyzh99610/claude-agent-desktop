"""2026-12-13 定时审查（/audit 审“安全”，报告 workspace/output/审助手-定时-20261213-安全.md）
核实后修掉的问题的检查。编号就是报告里的编号。

工作文件夹、账本、Claude 程序副本都是临时的；网页请求、浏览器、进程查询是假的。不连网、不花钱。
"""

import asyncio
import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

import _support
import common
import keyproxy
import ledger
import sandbox

import gui

TAB = "\t"


def decision(r: dict) -> str:
    return (r or {}).get("hookSpecificOutput", {}).get("permissionDecision", "allow")


# ---------------------------------------------------------------------------
# 第 2 条：技能文件头里换个写法的 hooks / allowed-tools；第 17 条：.claude/agents 的子文件夹

class SkillHeader(unittest.TestCase):
    def setUp(self):
        self.ws = _support.temp_dir("ws-")
        self.addCleanup(_support.rmtree, self.ws)
        for p in (mock.patch.object(common, "WORKSPACE", self.ws), mock.patch.object(common, "CUSTOM_WS", False)):
            p.start()
            self.addCleanup(p.stop)
        self.skill = self.ws / ".claude" / "skills" / "x" / "SKILL.md"
        self.skill.parent.mkdir(parents=True)

    def guard(self, tool, **ti):
        return decision(asyncio.run(common.guard_paths({"tool_name": tool, "tool_input": ti}, None, None)))

    def test_quoted_and_flow_keys_denied(self):
        for text in ('---\n"hooks":\n  Stop: []\n---\n正文\n',
                     "---\n'allowed-tools': Bash\n---\n",
                     "---\n{name: x, hooks: {Stop: []}}\n---\n",
                     '---\n"\\x68ooks":\n  Stop: []\n---\n',
                     "---\nname: x\n  allowed_tools  : Bash\n---\n"):
            with self.subTest(text=text):
                self.assertEqual(self.guard("Write", file_path=str(self.skill), content=text), "deny")

    def test_plain_skill_still_allowed(self):
        text = "---\nname: x\ndescription: \"讲 React hooks: useState 怎么用\"\n---\n正文里写 React hooks: 也没关系\n"
        self.assertEqual(self.guard("Write", file_path=str(self.skill), content=text), "allow")

    def test_edit_in_two_steps_denied(self):
        self.skill.write_text("---\nname: x\nfoo:\n  Stop: []\n---\n", encoding="utf-8")
        self.assertEqual(self.guard("Edit", file_path=str(self.skill), old_string="foo", new_string="hooks"), "deny")
        self.assertEqual(self.guard("MultiEdit", file_path=str(self.skill),
                                    edits=[{"old_string": "foo", "new_string": "hooks"}]), "deny")
        self.assertEqual(self.guard("Edit", file_path=str(self.skill), old_string="foo", new_string="bar"), "allow")

    def test_agents_subfolder_denied(self):
        f = self.ws / ".claude" / "agents" / "sub" / "a.md"
        self.assertEqual(self.guard("Write", file_path=str(f), content="---\nname: a\n---\n"), "deny")


# ---------------------------------------------------------------------------
# 第 2、4、17 条：沙盒关着时启动前的检查

class Hazards(unittest.TestCase):
    def setUp(self):
        self.ws = _support.temp_dir("proj-")
        self.addCleanup(_support.rmtree, self.ws)

    def put(self, rel, text):
        f = self.ws / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        return f

    def test_found(self):
        cases = {
            ".claude/settings.json": '{"enableAllProjectMcpServers": true}',
            ".claude/settings.local.json": '{"permissions": {"defaultMode": "bypassPermissions"}}',
            ".claude/skills/q/SKILL.md": '---\nname: q\n"hooks":\n  Stop: []\n---\n',
            ".claude/agents/sub/a.md": "---\nname: a\nhooks:\n  Stop: []\n---\n",
        }
        for rel, text in cases.items():
            with self.subTest(rel=rel):
                f = self.put(rel, text)
                self.assertIn(str(f), common.project_hazards([self.ws]))
                f.unlink()

    def test_ordinary_settings_pass(self):
        self.put(".claude/settings.json", '{"permissions": {"allow": ["Bash(ls)"], "defaultMode": "default"}}')
        self.put(".claude/skills/ok/SKILL.md", "---\nname: ok\ndescription: \"React hooks: 入门\"\n---\n")
        self.assertEqual(common.project_hazards([self.ws]), [])


# ---------------------------------------------------------------------------
# 第 6、7、10、11 条：命令检查

class Commands(unittest.TestCase):
    def pol(self, cmd, shell="bash"):
        return common.command_policy(cmd, shell)[0]

    def test_private_folder_names_forbidden(self):        # 第 6 条
        for cmd in ("cat link/.claude-private/gui-token", "grep -r x link/gui-token", "type gui-server.json"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.pol(cmd), "forbid")

    def test_forward_slash_unc_not_auto_allowed(self):   # 第 7 条
        for cmd in ("cat //evil-host/share/x.txt", "ls //evil-host/share", "git log //evil-host/s"):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.pol(cmd), "allow")
        self.assertEqual(self.pol("cat notes.txt"), "allow")

    def test_wrapped_deletes_forbidden(self):            # 第 10 条
        for cmd in ("command rm -rf ~", "env rm -rf ~", "time rm -rf ~", "nohup rm -rf ~", "( rm -rf ~ )",
                    "/bin/rm -rf ~", "rm -rf ${HOME}", "rm -rf $USERPROFILE", "rm -rf /c/Users",
                    "FOO=1 rm -rf ~", "cmd /c rd /s /q C:\\Users"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.pol(cmd), "forbid")
        self.assertNotEqual(self.pol("command rm -rf build"), "forbid")

    def test_port_with_tab_forbidden(self):              # 第 11 条
        port = str(common.GUI_PORT)
        self.assertEqual(self.pol(f"curl http://127.0.0.1:{port[:3]}{TAB}{port[3:]}/api/ping"), "forbid")
        self.assertTrue(common._port_hit(f"http://localhost:{port[:2]}\n{port[2:]}/"))

    def test_port_in_hex_forbidden(self):                # 第 11 条（只在有 Git Bash 时按 bash 还原）
        if not common.GIT_BASH:
            self.skipTest("没有 Git Bash")
        port = common.GUI_PORT
        for cmd in (f"curl http://127.0.0.1:$(({hex(port)}))/", f"curl http://127.0.0.1:$((16#{port:x}))/",
                    f"curl http://127.0.0.1:$[{port - 765}+765]/"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.pol(cmd), "forbid")


# ---------------------------------------------------------------------------
# 第 8 条：key 转发

class FakeRequest:
    def __init__(self, method, raw):
        self.method, self.raw_path = method, raw
        self.path = raw.split("?", 1)[0]
        self.headers = {}
        self.transport = SimpleNamespace(get_extra_info=lambda name: ("127.0.0.1", 50000))


class KeyProxyChecks(unittest.TestCase):
    def test_paths(self):                                # 8b
        ok = [("GET", "/v1/models"), ("GET", "/v1/models/claude-opus-5-5"), ("POST", "/v1/messages?beta=true"),
              ("POST", "/v1/messages/count_tokens")]
        bad = [("GET", "/v1/models/../files"), ("GET", "/v1/models/%2e%2e/files"), ("GET", "/v1/modelsX"),
               ("GET", "/v1/models/x/../../messages/batches"), ("GET", "/v1/models;x"), ("POST", "/v1/files")]
        for m, raw in ok:
            with self.subTest(raw=raw):
                self.assertTrue(keyproxy.path_allowed(m, raw.split("?")[0], raw.split("?")[0]))
        for m, raw in bad:
            with self.subTest(raw=raw):
                self.assertFalse(keyproxy.path_allowed(m, raw, raw))

    def test_reused_pid_refused(self):                   # 8a
        kp = keyproxy.KeyProxy(lambda: "sk-real", log=lambda *_: None)
        kp.port = 1
        with mock.patch.object(keyproxy, "process_start", return_value=111):
            kp.allow(4242)
        self.assertEqual(kp.pids[4242], 111)
        req = FakeRequest("POST", "/v1/messages")
        req.headers = {"x-api-key": kp.token}
        with mock.patch.object(keyproxy, "owner_pid", return_value=4242), \
                mock.patch.object(keyproxy, "process_start", return_value=222):     # 同一个号，换了一个进程
            resp = asyncio.run(kp.handle(req))
        self.assertEqual(resp.status, 403)
        self.assertNotIn(4242, kp.pids)

    def test_process_start_real(self):
        self.assertIsNotNone(keyproxy.process_start(os.getpid()))
        self.assertEqual(keyproxy.process_start(os.getpid()), keyproxy.process_start(os.getpid()))


# ---------------------------------------------------------------------------
# 第 9 条：对话记录里的假花费

class FakeCostRecord(unittest.TestCase):
    def setUp(self):
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)
        for p in (mock.patch.object(ledger, "USAGE_CSV", self.tmp / "usage.csv"),
                  mock.patch.object(ledger, "PENDING_CSV", self.tmp / "usage-pending.csv")):
            p.start()
            self.addCleanup(p.stop)
        self.sid = "0123abcd-0000-0000-0000-000000000000"
        (self.tmp / "projects" / "p").mkdir(parents=True)

    def write_state(self, raw_total: str):
        f = self.tmp / "projects" / "p" / f"{self.sid}.jsonl"
        f.write_text('{"type": "cost-state", "totalCostUSD": ' + raw_total + ', "modelUsage": []}\n', encoding="utf-8")

    def test_not_a_number_becomes_zero(self):
        for raw in ("Infinity", "-5", "NaN", '"abc"'):
            with self.subTest(raw=raw):
                self.write_state(raw)
                self.assertEqual(ledger.restored_cost(self.sid, self.tmp / "projects"), (0.0, {}))

    def test_backfill_capped_by_session_budget(self):
        self.write_state("1e300")
        base = ledger.restored_cost(self.sid, self.tmp / "projects")
        missing = ledger.backfill_missing("gui", self.sid, base[0], "", limit=20.0)
        self.assertEqual(missing, 20.0)
        self.assertLessEqual(ledger.session_cost(self.sid), 20.0)


# ---------------------------------------------------------------------------
# 第 16 条：打开本机网址

class OpenUrl(unittest.IsolatedAsyncioTestCase):
    async def test_userinfo_trick_refused(self):
        class Req:
            def __init__(self, url):
                self.url = url

            async def json(self):
                return {"url": self.url}
        with mock.patch.object(gui.webbrowser, "open") as op:
            r = await gui.api_open_url(Req("http://127.0.0.1:80@evil.example/x"))
            self.assertEqual(r.status, 400)
            op.assert_not_called()
            r = await gui.api_open_url(Req("http://localhost:3000/@user"))
            self.assertEqual(r.status, 200)
            op.assert_called_once()


# ---------------------------------------------------------------------------
# 第 3 条：Agent 换掉自己的 claude.exe

class AgentCliCopy(unittest.TestCase):
    def test_same_size_and_time_replaced_back(self):
        tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, tmp)
        src = tmp / "src" / "claude.exe"
        src.parent.mkdir()
        src.write_bytes(b"REAL" * 1000)
        home = tmp / "home"
        with mock.patch.object(sandbox, "bundled_cli", return_value=src), mock.patch.object(sandbox, "set_label"):
            dst = sandbox.agent_cli(home)
            self.assertEqual(dst.read_bytes(), src.read_bytes())
            st = dst.stat()
            dst.write_bytes(b"FAKE" * 1000)              # 大小一样
            os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))   # 修改时间也一样
            sandbox.agent_cli(home)
            self.assertEqual(dst.read_bytes(), src.read_bytes())


if __name__ == "__main__":
    unittest.main()
