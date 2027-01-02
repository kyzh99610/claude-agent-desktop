"""2027-01-02：从让它做游戏的真实记录里找到的几处毛病。

- 每件事能单独定“最多花多少”，Agent 自己看得到还剩多少，快用完先收尾，到了就停、留一个接着做的按钮；
- 核对员交了结果、目标预算却用完了：先把结果说完再停（以前 $3.75 的核对结果一条也没告诉用户）；
- 命令半天没动静：只停这一步（以前干等到 15 分钟时限）；
- 做好的图片直接显示；../README.md 不再误拦；查文档的服务多试一次。
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import _support
import common
import gui
import quiet
import sandbox
from claude_agent_sdk import ToolResultBlock, UserMessage


# 虚拟环境里的 python.exe 只是个外壳，会再开一个真的：测试里直接用真的那个，数起来才清楚
PYTHON = getattr(sys, "_base_executable", sys.executable)


def runner(case, **live):
    r = gui.Runner()
    r.busy, r.turn_kind = True, "normal"
    r.stops, r.toasts = [], []

    async def stop(user=True):
        r.stops.append(user)
        r.interrupted = True

    async def toast(ws, text, level="info"):
        r.toasts.append(text)
    r.stop, r.toast = stop, toast
    for k, v in live.items():
        setattr(r, k, v)
    p = mock.patch.object(gui, "RUNNER", r)
    p.start()
    case.addCleanup(p.stop)
    return r


def said(res):
    return (res.get("hookSpecificOutput") or {}).get("additionalContext", "")


class MoneyNotes(unittest.IsolatedAsyncioTestCase):
    """上限快到时跟着工具结果提醒 Agent，每一档只说一次"""

    async def test_each_level_once(self):
        r = runner(self, turn_cap=10.0)
        seen = []
        for cost in (0.1, 0.2, 5.0, 5.5, 8.1, 8.5, 9.5, 9.7):
            r.live_cost = cost
            r.silent_tools = 0
            seen.append(said(await r.on_post_tool({}, "t", None)))
        self.assertEqual([bool(x) for x in seen], [True, False, True, False, True, False, True, False])
        self.assertIn("$10.00", seen[0])
        self.assertIn("整个对话的上限", seen[0])             # 说清楚该看哪个数
        self.assertIn("收尾", seen[4])
        self.assertIn("$1.90", seen[4])
        self.assertIn("不再调用工具", seen[6])

    async def test_expensive_steps_wrap_up_earlier(self):
        """一步就要几毛钱的：剩得还多也要早点收尾，不然下一步就超了"""
        r = runner(self, turn_cap=5.0, live_cost=3.4)
        with mock.patch.object(gui.Runner, "steps_cost", lambda self: (0.7, 0.7)):
            self.assertIn("开始收尾", said(await r.on_post_tool({}, "t", None)))          # 只够两步了
            r.live_cost = 3.8
            self.assertIn("不再调用工具", said(await r.on_post_tool({}, "t", None)))

    async def test_silent_without_a_cap_and_for_helpers(self):
        r = runner(self, live_cost=3.0)
        self.assertEqual(await r.on_post_tool({}, "t", None), {})
        r.turn_cap = 1.0
        self.assertEqual(await r.on_post_tool({"agent_id": "a"}, "t", None), {})

    async def test_failed_steps_get_it_too(self):
        r = runner(self, turn_cap=2.0, live_cost=1.95)
        res = await r.on_tool_failed({}, "t", None)
        self.assertEqual(res["hookSpecificOutput"]["hookEventName"], "PostToolUseFailure")
        self.assertIn("马上到了", said(res))

    async def test_goal_counts_only_this_share(self):
        """目标：说的是这一份预算，以前几轮花掉的不算"""
        r = runner(self, goal_in_turn=True, live_cost=2.0,
                   goal={"text": "x", "status": "active", "budget": 20.0, "spent": 15.0})
        self.assertIn("$5.00", said(await r.on_post_tool({}, "t", None)))

    async def test_follow_up_of_a_finished_goal_has_no_goal_note(self):
        r = runner(self, goal_in_turn=True, live_cost=2.0,
                   goal={"text": "x", "status": "done", "budget": 20.0, "spent": 15.0})
        self.assertEqual(said(await r.on_post_tool({}, "t", None)), "")


class TaskCap(unittest.IsolatedAsyncioTestCase):
    def test_what_counts_as_a_number(self):
        for v, want in ((5, 5.0), ("7", 7.0), ("2.345", 2.35), (0, None), (0.05, None), (-3, None), (1e9, None),
                        ("abc", None), (None, None), (float("nan"), None), (float("inf"), None), ([], None), ({}, None)):
            with self.subTest(v=v):
                self.assertEqual(gui.cap_value(v), want)

    async def test_stops_at_the_cap_and_leaves_a_button(self):
        r = runner(self, turn_cap=3.0, live_cost=2.9)
        await r.check_live_budget()
        self.assertEqual(r.stops, [])
        r.live_cost = 3.01
        await r.check_live_budget()
        await asyncio.sleep(0)
        await r.check_live_budget()
        await asyncio.sleep(0)
        self.assertEqual(r.stops, [False])                    # 只停一次，而且不算你点的停止：后面排着的照做
        r.items.append({"kind": "tool", "status": "ok"})
        await r.stopped_notice()
        last = r.items[-1]
        self.assertEqual((last["action"], last["cap"], last["send_text"]), ("more", 3.0, gui.MORE_TEXT))
        self.assertIn("$3", last["text"])
        self.assertEqual(sum(1 for x in r.items if x.get("action") == "more" and not x.get("hidden")), 1)

    async def test_goal_turns_do_not_use_it(self):
        r = runner(self, goal_in_turn=True, goal={"text": "x", "status": "active", "budget": 20.0, "spent": 0.0}, live_cost=5.0)
        await r.check_live_budget()
        self.assertEqual(r.stops, [])

    async def test_sent_with_the_message_queue_and_retry(self):
        r = runner(self)
        got = []

        async def send(text, files, display=None):
            got.append((text, r.next_cap))
        r.send = send
        r.busy = False
        await gui.on_ws_message(object(), {"type": "send", "text": "做脸", "files": [], "cap": 7})
        self.assertEqual(got[-1], ("做脸", 7.0))
        await gui.on_ws_message(object(), {"type": "send", "text": "不定", "files": []})
        self.assertEqual(got[-1], ("不定", None))
        r.busy = True
        await gui.on_ws_message(object(), {"type": "send", "text": "排着", "files": [], "cap": 2})
        self.assertEqual(r.queue[-1]["cap"], 2.0)
        r.goal = None
        await r.after_job()
        self.assertEqual(got[-1], ("排着", 2.0))

    async def test_goal_gets_its_own_budget(self):
        r = runner(self, busy=False)
        started = []
        r.use_goal_model = mock.AsyncMock()
        r.start_job = lambda coro: (started.append(1), coro.close())
        r.next_cap = 4.0
        await r.start_goal("整理表格")
        self.assertEqual((r.goal["budget"], r.goal["cap"], r.next_cap), (4.0, 4.0, None))
        self.assertEqual(r.goal_share(r.goal), 4.0)           # “继续目标”再给的也是这么多
        r.busy = False
        await r.start_goal("另一个")
        self.assertEqual(r.goal["budget"], r.s["goal_budget"])
        self.assertNotIn("cap", r.goal)

    async def test_asking_first_keeps_the_cap(self):
        """“钱可能不够”那一问带着你定的数，点“仍然开始”不会丢"""
        r = runner(self, busy=False)
        sent, started = [], []

        async def emit(m, only=None):
            sent.append(m)

        async def start_goal(text, short_cache=False):
            started.append((text, r.next_cap))
        r.emit, r.start_goal = emit, start_goal
        r.goal_warning = mock.AsyncMock(return_value="可能不够")
        for name in [n for n in ("goal_money_warning", "forecast_warning") if hasattr(r, n)]:
            setattr(r, name, r.goal_warning)
        await gui.on_ws_message(object(), {"type": "goal", "text": "审查港口", "force": True, "cap": 6})
        self.assertEqual(started, [("审查港口", 6.0)])

    async def test_change_while_working(self):
        r = runner(self, turn_cap=3.0, live_cost=2.0, money_level=2)
        await r.change_cap(1.5)
        self.assertEqual(r.turn_cap, 3.0)                     # 比已经花掉的还少：不照办，说一声
        self.assertIn("2.00", r.toasts[-1])
        await r.change_cap(6.0)
        self.assertEqual((r.turn_cap, r.money_level), (6.0, -1))
        await r.change_cap(None)
        self.assertIsNone(r.turn_cap)
        r.goal_in_turn, r.goal = True, {"text": "x", "status": "active", "budget": 20.0, "spent": 1.0}
        await r.change_cap(9.0)
        self.assertEqual((r.goal["budget"], r.goal["cap"]), (9.0, 9.0))
        await r.change_cap(None)
        self.assertEqual(r.goal["budget"], round(1.0 + r.s["goal_budget"], 4))
        r.busy = False
        await r.change_cap(5.0)
        self.assertNotIn("cap", r.goal)

    async def test_resume_gives_only_what_is_left(self):
        """断了接着做：只给剩下的，不是又给一整份"""
        r = runner(self, turn_cap=10.0, live_cost=7.5, goal_in_turn=False, last_turn=("做脸", None, []), session_id="s", turn_open=True)
        self.assertEqual(r.journal()["turn"]["cap"], 2.5)
        r.live_cost = 9.9
        self.assertEqual(r.journal()["turn"]["cap"], 1.0)     # 至少够说清楚做到哪了
        # 接着做的途中又断了：记的还是最早那句话，钱按这一次剩的算
        r.origin = {"prompt": "做脸", "display": None, "files": [], "cap": 2.5}
        r.last_turn, r.turn_cap, r.live_cost = (gui.RESUME_HEAD + "……", None, []), 2.5, 2.0
        self.assertEqual((r.journal()["turn"]["prompt"], r.journal()["turn"]["cap"]), ("做脸", 0.5))
        r.turn_cap = None
        self.assertNotIn("cap", r.journal()["turn"])

    async def test_wraps_up_by_itself_still_offers_to_go_on(self):
        """赶在上限前自己收尾的：也留“再给一份接着做”的按钮"""
        for level, want in ((3, True), (2, False)):
            with self.subTest(level=level):
                r = runner(self)

                async def ended(*a, **k):
                    r.money_level, r.result_ok = level, True
                r.over_limit = mock.AsyncMock(return_value=None)
                r.ensure_client, r.update_context = ended, mock.AsyncMock()

                async def nothing():
                    return
                    yield
                r.client = SimpleNamespace(query=mock.AsyncMock(), receive_response=nothing)
                r.next_cap = 4.0
                with mock.patch.object(gui.snapshots, "snapshot_user_changes", lambda: None):
                    await r._turn("做脸")
                self.assertEqual(any(x.get("action") == "more" for x in r.items), want)


class ReportIsAlwaysTold(unittest.IsolatedAsyncioTestCase):
    """核对员交了结果、预算却用完了：再给几毛钱让它说完，然后才停"""

    def goal(self, **kw):
        return {"text": "x", "status": "done", "verify": "running", "budget": 15.0, "spent": 11.0, **kw}

    async def test_tells_then_stops(self):
        r = runner(self, goal=self.goal(), checkers=1, checker_ids={"c1"}, live_cost=3.9)
        r.settle_sub_cost = mock.AsyncMock(side_effect=lambda *a: setattr(r, "live_cost", 4.2) or r.check_live_budget())

        async def settle(tr, tid):
            r.live_cost = 4.2
            await r.check_live_budget()
        r.settle_sub_cost = settle
        res = await r.on_post_tool({"tool_response": {"x": 1}}, "c1", None)
        self.assertEqual(r.stops, [])                         # 以前就停在这一刻
        self.assertIn("核对结果告诉用户", said(res))
        self.assertTrue(r.goal["verify_tell"])
        self.assertNotIn("核对结果", said(await r.on_post_tool({}, "t2", None)))      # 只说一次
        r.live_cost = 4.0 + r.last_words() + 0.01             # 不听、接着干：留的钱花完照样停
        await r.check_live_budget()
        await asyncio.sleep(0)
        self.assertEqual(r.stops, [False])

    async def test_still_checking_stops_as_before(self):
        r = runner(self, goal=self.goal(), checkers=2, checkers_back=1, checker_ids={"c1", "c2"}, live_cost=4.2)
        await r.check_live_budget()
        await asyncio.sleep(0)
        self.assertEqual(r.stops, [False])
        self.assertNotIn("verify_tell", r.goal)

    async def test_result_counted_once_in_any_order(self):
        for first in ("hook", "message"):
            with self.subTest(first=first):
                r = runner(self, goal=self.goal(budget=50.0), checkers=1, checker_ids={"c1"})
                r.settle_sub_cost = mock.AsyncMock()
                msg = UserMessage(content=[ToolResultBlock(tool_use_id="c1", content="3 处问题")])
                steps = [lambda: r.on_post_tool({}, "c1", None), lambda: r.handle(msg, "p", time.time())]
                for s in steps if first == "hook" else steps[::-1]:
                    await s()
                self.assertEqual(r.checkers_back, 1)

    async def test_button_fixes_without_checking_again(self):
        r = runner(self, goal=self.goal(verify_tell=True, verify_told=True), checkers=1, checkers_back=1,
                   result_ok=True, interrupted=False, live_cost=4.5)
        await r.finish_verify()
        self.assertEqual(r.goal["verify"], "unfinished")
        last = next(x for x in reversed(r.items) if x.get("action"))
        self.assertEqual((last["action"], last["send_text"]), ("fix_again", gui.FIX_AGAIN))
        self.assertIn("结果在上面", last["text"])
        self.assertFalse({"verify_tell", "verify_told"} & set(r.goal))


@unittest.skipUnless(os.name == "nt", "只有 Windows 有作业")
class QuietCommand(unittest.TestCase):
    """真的开几个程序来看：睡着的认得出来，在算的、在读写的不误报，停只停它开出来的"""

    def setUp(self):
        self.procs = []

    def tearDown(self):
        for p, job in self.procs:
            quiet.Watch(p.pid, 0.0, job).stop()               # 先停它开出来的，不然外层一关，里面的就没人管了
            p.kill()
            p.wait()
            p.stdout.close()
            sandbox.release(job)

    def start(self, code, since=None):
        """一个“Claude 程序”（只等着），它下面开一条命令"""
        root = ("import subprocess,sys,time;time.sleep(0.6);"
                "c=subprocess.run([sys.executable,'-c',sys.argv[1]]);print('back',c.returncode,flush=True);time.sleep(60)")
        p = subprocess.Popen([PYTHON, "-c", root, code], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        job = quiet.track(p.pid)
        self.assertTrue(job)
        self.procs.append((p, job))
        return p, quiet.Watch(p.pid, time.time(), job)

    def test_asleep_busy_and_writing(self):
        tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, tmp)
        cases = {"asleep": "import time;time.sleep(60)",
                 "busy": "while True: pass",
                 "writing": f"import time\nf=open({str(tmp / 'x')!r},'wb',0)\nwhile True: f.write(b'x'*5000); time.sleep(.1)"}
        on = {k: self.start(c) for k, c in cases.items()}
        time.sleep(1.5)
        for _ in range(4):
            got = {k: w.look() for k, (_, w) in on.items()}
            time.sleep(0.7)
        self.assertGreater(got["asleep"], 0.5)
        self.assertEqual((got["busy"], got["writing"]), (0.0, 0.0))
        p, w = on["asleep"]
        self.assertGreaterEqual(w.stop(), 1)
        self.assertEqual(p.stdout.readline().split()[0], "back")       # 命令回来了，“Claude 程序”自己还活着
        self.assertIsNone(p.poll())
        self.assertIsNone(on["busy"][0].poll())

    def test_older_helpers_are_not_part_of_the_command(self):
        p, w = self.start("import time;time.sleep(60)")
        time.sleep(1.2)
        self.assertEqual(quiet.children(p.pid, time.time() + 30, w.job), {})
        self.assertTrue(quiet.children(p.pid, w.since, w.job))

    def test_no_job_means_never_quiet(self):
        w = quiet.Watch(os.getpid(), 0.0, None)
        self.assertEqual([w.look(), w.look()], [0.0, 0.0])

    def test_tracking_does_not_kill(self):
        p = subprocess.Popen([PYTHON, "-c", "import time;time.sleep(20)"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            sandbox.release(quiet.track(p.pid))
            time.sleep(0.3)
            self.assertIsNone(p.poll())                       # 不是沙盒：关掉点名用的作业，程序照常跑
        finally:
            p.kill()
            p.wait()


class QuietRules(unittest.IsolatedAsyncioTestCase):
    def test_commands_that_wait_on_purpose(self):
        for c in ("Start-Sleep 600; Get-Content log.txt", "sleep 300 && cat log", "python -c 'import time; time.sleep(900)'",
                  "gh run watch 123", "npm test -- --watch", "timeout /t 60"):
            self.assertTrue(quiet.WAITS.search(c), c)
        for c in ("godot --path game", "python build.py", ".\\tools\\test.ps1", "node sleepy.js"):
            self.assertFalse(quiet.WAITS.search(c), c)

    async def watching(self, secs, **kw):
        r = runner(self, client=SimpleNamespace(_transport=SimpleNamespace(_process=SimpleNamespace(pid=1))), **kw)
        r.items = [{"kind": "tool", "name": "PowerShell", "desc": "运行命令：godot", "detail": "godot", "status": "running",
                    "t0": time.time() * 1000}]
        r.tool_idx = {"t1": 0}
        w = mock.Mock(quiet=time.time() - secs, look=mock.Mock(return_value=secs), stop=mock.Mock(return_value=2))
        r.cmd_watch = (("t1",), w)
        return r, w

    async def test_says_so_then_stops_only_this_step(self):
        r, w = await self.watching(100)
        await r.watch_command()
        self.assertIsNone(r.stuck)
        w.look.return_value = quiet.WARN + 5
        await r.watch_command()
        self.assertEqual((r.stuck["desc"], r.stuck["keep"]), ("运行命令：godot", False))
        self.assertEqual(r.meta()["stuck"], r.stuck)
        w.stop.assert_not_called()
        w.look.return_value, w.quiet = quiet.STOP + 5, time.time() - quiet.STOP - 5
        await r.watch_command()
        w.stop.assert_called_once()
        self.assertEqual(r.stops, [])                         # 整件事没停
        self.assertIsNone(r.stuck)
        self.assertIn("10 分钟", r.items[-1]["text"])
        note = said(await r.on_tool_failed({}, "t1", None))
        self.assertIn("10 分钟没有任何动静", note)
        self.assertIn("程序把它停掉了", note)
        self.assertEqual(await r.on_tool_failed({}, "t2", None), {})      # 只说一次

    async def test_keep_waiting(self):
        r, w = await self.watching(quiet.WARN + 5)
        await r.watch_command()
        await gui.on_ws_message(object(), {"type": "keep_waiting"})
        self.assertTrue(r.stuck["keep"])
        w.look.return_value = quiet.STOP * 3
        await r.watch_command()
        w.stop.assert_not_called()
        await gui.on_ws_message(object(), {"type": "stop_step"})      # 改主意了，照样能停
        w.stop.assert_called_once()
        self.assertIn("用户让程序把它停掉了", r.step_note)

    async def test_waiting_commands_and_finished_ones_are_left_alone(self):
        r, w = await self.watching(quiet.STOP * 3)
        r.items[0]["detail"] = "Start-Sleep 1200; cat log"
        await r.watch_command()
        w.stop.assert_not_called()
        self.assertIsNone(r.cmd_watch)
        r, w = await self.watching(quiet.STOP * 3)
        r.items[0]["status"] = "ok"
        await r.watch_command()
        w.stop.assert_not_called()

    async def test_a_helpers_command_is_explained_to_the_helper(self):
        """帮手的命令卡住：为什么停，说给那个帮手听；以前会错说给主 Agent 的下一步（2027-01-02 自己复查时发现）。"""
        r, w = await self.watching(quiet.STOP + 5)
        w.quiet = time.time() - quiet.STOP - 5
        await r.watch_command()
        self.assertEqual(await r.on_post_tool({}, "main-step", None), {})
        self.assertEqual(await r.on_tool_failed({"agent_id": "a1"}, "other", None), {})
        self.assertIn("程序把它停掉了", said(await r.on_tool_failed({"agent_id": "a1"}, "t1", None)))
        self.assertEqual(r.step_note, "")

    async def test_nothing_to_stop_when_idle(self):
        r, w = await self.watching(quiet.STOP)
        r.busy = False
        await r.stop_step()
        w.stop.assert_not_called()


class Pictures(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ws = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.ws)
        (self.ws / "output").mkdir()
        (self.ws / "output" / "a.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
        (self.ws / "output" / "a.svg").write_text("<svg onload='alert(1)'/>")
        (self.ws / "output" / "a.txt").write_text("x")
        for name in ("WORKSPACE",):
            for mod in (gui, common):
                if hasattr(mod, name):
                    p = mock.patch.object(mod, name, self.ws)
                    p.start()
                    self.addCleanup(p.stop)

    async def get(self, path):
        return await gui.api_picture(SimpleNamespace(query={"path": path}))

    async def test_only_pictures_inside_the_folder(self):
        r = await self.get("output/a.png")
        self.assertEqual((r.status, r.headers["Content-Type"], r.headers["X-Content-Type-Options"]), (200, "image/png", "nosniff"))
        for bad in ("output/a.svg", "output/a.txt", "output/none.png", "../a.png", "C:/Windows/Web/Screen/img100.jpg", "", "output"):
            with self.subTest(path=bad):
                self.assertEqual((await self.get(bad)).status, 404)
        with mock.patch.object(gui, "MAX_PICTURE", 4):
            self.assertEqual((await self.get("output/a.png")).status, 413)

    async def test_route_needs_the_token(self):
        src = Path(gui.__file__).read_text(encoding="utf-8")
        self.assertIn("/api/picture", src)
        js = (Path(gui.__file__).parent / "gui" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("/api/picture?token", js)            # 口令只放请求头，不进网址


class SmallFixes(unittest.TestCase):
    def test_own_readme_is_not_the_programs(self):
        """你自己项目里的 ../README.md 不再误拦；默认文件夹里它真的指到程序的 README，照样拦"""
        for cmd in ("Get-Content ../README.md", "cd tools; cat ../README.md"):
            hit = [why for pat, why in common.FORBIDDEN if __import__("re").search(pat, cmd, __import__("re").I)]
            self.assertEqual(hit, [], cmd)
        self.assertTrue([1 for pat, _ in common.FORBIDDEN if __import__("re").search(pat, "cat ../app/gui.py", __import__("re").I)])

    def test_docs_servers_get_a_second_look(self):
        """第一遍没连上的再看一遍；两遍都不行才先不接"""
        tries = {}

        def connect(addr, timeout=None):
            tries[addr[0]] = tries.get(addr[0], 0) + 1
            if tries[addr[0]] < 2 or "deepwiki" in addr[0]:
                raise OSError("busy")
            return mock.MagicMock()
        with mock.patch("socket.create_connection", connect):
            common.check_docs({"docs_mcp": True}, wait=0.5)
        self.addCleanup(common.DOCS_DOWN.clear)
        self.assertEqual(set(common.DOCS_DOWN), {"deepwiki"})


if __name__ == "__main__":
    unittest.main()
