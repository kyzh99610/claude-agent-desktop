"""2026-12-31：到了上限先暂停、恢复后自动接着做；存下来的长输出 Agent 能自己读；代码里叫 shutdown 的函数不再当成关机。
都来自真实任务里碰到的事：撞上 Console 上限时同一句话发了 4 遍；9 次去读存下来的输出，9 次被自己的安全规则拦下。"""
import datetime as dt
import time
import unittest
from unittest import mock

import _support  # noqa: F401
import common
import gui
import recovery
from test_recovery_1230 import SID, Base

WORKSPACE = "API Error: 400 You have reached your specified workspace API usage limits. You will regain access on 2027-01-01 at 00:00 UTC."
DAY = ("day", "今天已经花了约 $50.10，到了每日上限 $50", "到了每日花费上限 $50")


def in_hours(h: float) -> str:
    t = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=h)
    return f"You have reached your specified workspace API usage limits. You will regain access on {t:%Y-%m-%d} at {t:%H:%M} UTC."


class Words(unittest.TestCase):
    def test_points_to_the_page_that_has_the_limit(self):
        shown = common.api_error_help(WORKSPACE, 400)[0]
        self.assertIn("https://platform.claude.com/spending/spend-limits ", shown)
        self.assertIn("Workspace limits", shown)
        org = common.api_error_help(WORKSPACE.replace("workspace ", ""), 400)[0]
        self.assertNotIn("Workspace limits", org)
        self.assertRegex(org, r"\d+月\d+日 \d\d:\d\d 恢复")

    def test_tier_cap_resets_on_the_first(self):
        text = "You have reached your API usage limits: your organization has crossed its monthly API usage threshold."
        why, at = common.spend_limit(text)
        t = dt.datetime.fromtimestamp(at, dt.timezone.utc)
        self.assertEqual((t.day, t.hour), (1, 0))
        self.assertGreater(at, time.time())
        self.assertIn("Request tier increase", common.api_error_help(text, 429)[0])

    def test_other_errors_are_not_limits(self):
        for text in ("Your credit balance is too low", "Overloaded", "rate limit exceeded", "", None):
            self.assertIsNone(common.spend_limit(text), text)
        self.assertEqual(common.spend_limit("specified API usage limits. You will regain access on 2026-99-99")[1], 0.0)


class Console(Base):
    async def end_with(self, r, text):
        r.note_limit(text)
        await r.notice("error", common.api_error_help(text, 400)[0], None)
        await r.after_job()

    async def test_waits_until_access_is_back(self):
        r = self.runner()
        r.queue = [{"text": "下一件", "files": [], "goal": True}]
        await self.end_with(r, in_hours(3))
        self.assertEqual((r.paused["kind"], r.goal["status"], len(r.paused["queue"])), ("auto", "paused", 1))
        self.assertAlmostEqual(r.paused["next"], time.time() + 3 * 3600, delta=130)
        self.assertEqual(r.paused_meta()["limit"], "console")
        self.assertIn("自动接着做", r.items[-1]["text"])
        self.assertIn("spending/spend-limits", r.items[-1]["text"])
        r.probe = mock.Mock(return_value=True)
        await r.auto_tick()                                   # 还没到时间：不试
        r.probe.assert_not_called()
        r.paused["next"] = 0
        await r.auto_tick()
        self.assertEqual((len(r.jobs), r.goal["status"], len(r.queue)), (1, "active", 1))

    async def test_far_away_waits_for_you(self):
        r = self.runner()
        await self.end_with(r, in_hours(24 * 9))
        self.assertEqual(r.paused["kind"], "later")           # 要等好多天：到时候不自己开始，等你点
        self.assertEqual(r.items[-1]["level"], "error")
        self.assertEqual(recovery.load()["goal"]["text"], "做一个灯塔关卡")

    async def test_turned_off_stops_as_before(self):
        r = self.runner()
        r.s["auto_resume"] = False
        await self.end_with(r, in_hours(3))
        self.assertEqual((r.paused, r.goal["status"]), (None, "stopped"))


class Daily(Base):
    async def test_goal_stopped_by_the_daily_cap_goes_on_after_midnight(self):
        r = self.runner()
        r.queue = [{"text": "下一件", "files": [], "goal": True}]
        r.note_day_cap(DAY)
        r.goal["status"], r.goal["cut"], r.interrupted = "budget", True, True       # check_live_budget 叫停时的样子
        await r.notice("tip", "今天到上限了")
        await r.after_job()
        self.assertEqual((r.paused["kind"], r.paused["limit"], r.goal["status"], len(r.paused["queue"])), ("auto", "day", "paused", 1))
        self.assertEqual(dt.datetime.fromtimestamp(r.paused["next"]).time().hour, 0)
        self.assertIn("零点", r.items[-1]["text"])
        self.assertTrue(r.waits_for_limit())                     # 这时关了窗口，后台不会等满 12 小时就退出
        r.probe = lambda: True
        await r.auto_tick()
        self.assertEqual(r.jobs, [])
        r.s["daily_cap"] = (r.s.get("daily_cap") or 0) + 50     # 你调高了上限：不用等到零点
        await r.auto_tick()
        self.assertEqual((len(r.jobs), r.goal["status"]), (1, "active"))
        self.assertNotIn("cut", r.goal)
        self.assertFalse(r.waits_for_limit())

    async def test_still_over_the_cap_keeps_waiting(self):
        r = self.runner()
        r.note_day_cap(DAY)
        r.interrupted = True
        await r.after_job()
        r.paused["next"], r.probe = 0, mock.Mock()
        with mock.patch.object(gui.ledger, "spend_cap_hit", return_value=("month", "", "")):
            await r.auto_tick()
        r.probe.assert_not_called()
        self.assertEqual(r.jobs, [])

    async def test_offline_after_raising_the_cap_keeps_its_pace(self):
        r = self.runner()
        r.note_day_cap(DAY)
        r.interrupted = True
        await r.after_job()
        r.s["daily_cap"], r.probe = (r.s.get("daily_cap") or 0) + 50, mock.Mock(return_value=False)
        for _ in range(3):
            await r.auto_tick()
        self.assertEqual((r.probe.call_count, r.jobs), (1, []))

    def test_no_key_is_not_offline(self):
        r = self.runner()
        r.s["api_key"] = ""
        self.assertTrue(gui.Runner.probe(r))

    async def test_your_own_stop_wins(self):
        r = self.runner()
        r.note_day_cap(DAY)
        r.interrupted = r.user_stopped = True
        self.assertFalse(await r.hold(r.goal))

    async def test_queue_is_kept_not_dropped(self):
        """到了每日上限：排着的目标、普通消息都留到零点以后。以前整队丢掉，嘴上说“留给明天”"""
        for first in ({"text": "写说明", "files": [], "goal": True}, {"text": "写说明", "files": [], "display": None}):
            r = self.runner(goal=False)
            r.queue = [first, {"text": "再下一件", "files": [], "goal": True}]
            r.turn_open = False
            with mock.patch.object(gui.ledger, "spend_cap_hit", return_value=DAY):
                await r.next_in_queue()
            self.assertEqual((r.busy, r.queue, [q["text"] for q in r.paused["queue"]]), (False, [], ["写说明", "再下一件"]))
            self.assertEqual((r.paused_meta()["text"].endswith("写说明"), r.paused_meta()["queued"]), (True, 1))

    async def test_not_enough_left_today_also_waits(self):
        r = self.runner(goal=False)
        r.turn_open = False
        with mock.patch.object(r, "goal_shortfall", return_value="今天的额度只剩约 $1"), \
                mock.patch.object(r, "short_today", return_value=True):
            await r.start_queued_goal("写说明")
        self.assertEqual((r.paused["limit"], len(r.paused["queue"])), ("day", 1))
        r = self.runner(goal=False)                              # 每日上限本身就太低：等到明天也一样，照旧说清楚、不排
        r.turn_open = False
        with mock.patch.object(r, "goal_shortfall", return_value="今天的额度只剩约 $1"), \
                mock.patch.object(r, "short_today", return_value=False):
            await r.start_queued_goal("写说明")
        self.assertIsNone(r.paused)
        self.assertEqual(r.items[-1]["level"], "error")


class SavedOutput(unittest.IsolatedAsyncioTestCase):
    def path(self, sid=SID, name="b1.txt"):
        return str(common.CLAUDE_HOME / "projects" / "C--demo" / sid / "tool-results" / name)

    async def ask(self, tool, sid=SID, **ti):
        r = await common.guard_paths({"tool_name": tool, "tool_input": ti, "session_id": sid}, None, None)
        return (r.get("hookSpecificOutput") or {}).get("permissionDecisionReason", "")

    async def test_own_output_can_be_read_and_searched(self):
        self.assertEqual(await self.ask("Read", file_path=self.path(), offset=50), "")
        self.assertEqual(await self.ask("Grep", path=self.path(), pattern="FAIL"), "")

    async def test_nothing_else_opens_up(self):
        other = "99999999-2222-3333-4444-555555555555"
        for tool, ti in (("Read", {"file_path": self.path(other)}), ("Write", {"file_path": self.path(), "content": "x"}),
                         ("Edit", {"file_path": self.path(), "old_string": "a", "new_string": "b"}),
                         ("Read", {"file_path": self.path(name="..\\..\\" + other + ".jsonl")}),
                         ("Read", {"file_path": str(common.CLAUDE_HOME / "projects" / "C--demo" / (SID + ".jsonl"))}),
                         ("Grep", {"path": str(common.CLAUDE_HOME / "projects"), "pattern": "x"}),
                         ("Grep", {"path": self.path(), "pattern": "sk-ant"}), ("Glob", {"path": self.path(name=""), "pattern": "*"})):
            self.assertTrue(await self.ask(tool, **ti), (tool, ti))
        self.assertTrue(await self.ask("Read", sid="", file_path=self.path("")))

    async def test_command_is_told_to_use_read(self):
        said = await self.ask("PowerShell", command=f'Get-Content "{self.path()}" | Select-Object -Last 5')
        self.assertIn("Read", said)
        self.assertNotIn("Read", await self.ask("PowerShell", command=f'Get-Content "{common.CLAUDE_HOME}\\settings.json"'))

    def test_slow_commands_get_half_an_hour(self):
        opts = common.build_options(common.load_settings())
        self.assertEqual(opts.env["BASH_MAX_TIMEOUT_MS"], "1800000")


class DeadDocsServer(unittest.TestCase):
    """有一个查文档的网站连不上，第一句话要等将近 30 秒：先看通不通，不通的这次不接"""

    def tearDown(self):
        common.DOCS_DOWN.clear()

    def check(self, dead=(), slow=(), proxies=None):
        class Sock:
            def close(self):
                pass

        def connect(addr, timeout=None):
            if addr[0] in slow:
                time.sleep(1.0)
            if addr[0] in dead:
                raise TimeoutError
            return Sock()
        t0 = time.monotonic()
        with mock.patch("socket.create_connection", connect), mock.patch("urllib.request.getproxies", return_value=proxies or {}):
            common.check_docs({"docs_mcp": True}, wait=0.2)
        return time.monotonic() - t0

    def test_dead_one_is_left_out(self):
        self.check(dead=["mcp.context7.com"])
        self.assertEqual(set(common.DOCS_DOWN), {"context7"})
        opts = common.build_options({**common.load_settings(), "docs_mcp": True})
        self.assertNotIn("context7", opts.mcp_servers)
        self.assertIn("mslearn", opts.mcp_servers)
        self.assertNotIn("mcp__context7", opts.allowed_tools)
        self.check()                                              # 下次连接时好了：又接上
        self.assertIn("context7", common.build_options({**common.load_settings(), "docs_mcp": True}).mcp_servers)

    def test_never_waits_long(self):
        self.assertLess(self.check(slow=["mcp.deepwiki.com"]), 1.1)          # 第一遍 0.2 秒，第二遍 0.6 秒
        self.assertEqual(set(common.DOCS_DOWN), {"deepwiki"})

    def test_behind_a_proxy_nothing_is_dropped(self):
        self.check(dead=["mcp.context7.com"], proxies={"https": "http://127.0.0.1:7890"})
        self.assertEqual(set(common.DOCS_DOWN), set())

    def test_slow_ones_get_ten_seconds(self):
        self.assertEqual(common.build_options(common.load_settings()).env["MCP_TIMEOUT"], "10000")


class Shutdown(unittest.TestCase):
    def test_a_function_called_shutdown_is_fine(self):
        for cmd in ("'func shutdown(code := 0) -> void:' | Set-Content a.gd", "git commit -m 'clean shutdown - fix sound'",
                    "rg -n shutdown game", "python -c \"srv.shutdown()\"", "Set-Content a.py 'shutdown = True'"):
            self.assertNotEqual(common.command_policy(cmd, "powershell")[0], "forbid", cmd)

    def test_real_ones_are_still_blocked(self):
        for cmd in ("shutdown /s /t 0", "shutdown.exe -r", "C:\\Windows\\System32\\shutdown.exe /s", "cmd /c shutdown /s",
                    "python -c \"import subprocess; subprocess.run(['shutdown', '/s'])\"", "$a='/s'; shutdown $a", "& shutdown @x",
                    "node -e \"spawn('shutdown', ['/s'])\"", "Start-Process shutdown -ArgumentList '/s'", "Stop-Computer -Force", "Restart-Computer"):
            self.assertEqual(common.command_policy(cmd, "powershell")[0], "forbid", cmd)
        self.assertEqual(common.command_policy("shutdown //s", "bash")[0], "forbid")


if __name__ == "__main__":
    unittest.main()
