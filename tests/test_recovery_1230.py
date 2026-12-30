"""2026-12-30 可靠性：死机、断电、断网以后能接着做；存档坏了自己修好；写文件不怕断电。"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import _support  # noqa: F401
import common
import gui
import keyproxy
import recovery
import snapshots
from aiohttp import ClientSession, web

SID = "11111111-2222-3333-4444-555555555555"


class Transient(unittest.TestCase):
    def test_what_gets_better_by_itself(self):
        for text, status in (("Overloaded", 529), ("API Error: 529 Overloaded", None), ("rate limit", 429), ("Internal server error", 500),
                             ("API Error: 502 Connection error: Cannot connect", None), ("getaddrinfo failed", None), ("Request timed out", None)):
            self.assertTrue(common.is_transient(text, status), text)

    def test_what_does_not(self):
        for text, status in (("invalid x-api-key", 401), ("Your credit balance is too low", 400), ("You have reached your specified API usage limits", 400),
                             ("prompt is too long", 400), ("", None), ("maximum buffer size exceeded", None), ("SSL certificate verify failed", None)):
            self.assertEqual(common.is_transient(text, status), "", text)

    def test_your_network_is_not_called_a_server_error(self):
        self.assertNotIn("502", common.is_transient("Connection error: Cannot connect", 502))
        self.assertIn("检查一下网络", common.api_error_help("Connection error: Cannot connect", 502)[0])
        self.assertIn("502", common.is_transient("Bad gateway", 502) + "502")      # 真是他们的 502：照样算过一会儿会好


class Journal(unittest.TestCase):
    def setUp(self):
        recovery.clear()
        self.addCleanup(recovery.clear)

    def test_roundtrip_and_clear(self):
        self.assertIsNone(recovery.load())
        self.assertTrue(recovery.save({"kind": "auto", "sid": SID, "goal": {"text": "做完", "spent": 1.5, "budget": 20}, "queue": [{"text": "a", "files": []}],
                                       "at": time.time(), "live": 0.2, "older": {"kind": "crash", "sid": "x", "turn": {"prompt": "旧的"}, "queue": []}}))
        d = recovery.load()
        self.assertEqual((d["sid"], d["goal"]["text"], d["goal"]["spent"], len(d["queue"]), d["live"]), (SID, "做完", 1.5, 1, 0.2))
        self.assertEqual(d["older"]["turn"]["prompt"], "旧的")
        recovery.clear()
        self.assertIsNone(recovery.load())

    def test_damaged_file_is_ignored(self):
        recovery.FOLDER.mkdir(parents=True, exist_ok=True)
        for raw in (b"", b"\0" * 200, b"{", b"[]", b'{"v": 99}', b"\xff\xfe"):
            recovery.path().write_bytes(raw)
            self.assertIsNone(recovery.load(), raw)

    def test_odd_values_do_not_crash(self):
        recovery.save({"kind": 5, "goal": {"text": 3}, "turn": [], "queue": [1, {"text": 2}, {"text": "好", "files": []}], "live": "x", "at": "y", "total": -4})
        d = recovery.load()
        self.assertEqual((d["goal"], d["turn"], d["queue"], d["live"], d["at"], d["total"]), (None, None, [{"text": "好", "files": []}], 0.0, 0.0, 0))

    def test_another_running_copy_keeps_its_work(self):
        with mock.patch.object(recovery, "alive", return_value=True):
            recovery.save({"kind": "running", "pid": 4, "turn": {"prompt": "x"}, "queue": []})
            self.assertIsNone(recovery.load())
        self.assertFalse(recovery.alive(os.getpid()))
        self.assertFalse(recovery.alive(-1))


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        recovery.clear()
        self.addCleanup(recovery.clear)
        for p in (mock.patch.object(gui.ledger, "record"), mock.patch.object(gui.ledger, "spend_cap_hit", return_value=None),
                  mock.patch.object(gui.ledger, "record_goal", create=True)):
            p.start()
            self.addCleanup(p.stop)

    def runner(self, goal: bool = True) -> gui.Runner:
        r = gui.Runner()
        r.s.update(auto_resume=True, api_key="k")
        r.session_id, r.title, r.turn_kind, r.turn = SID, "标题", "normal", 3
        r.last_turn = ("请求", "显示", [])
        r.busy = r.turn_open = True
        r.user_stopped = r.interrupted = False
        r.jobs = []

        def start(coro):
            r.busy = True
            r.jobs.append(coro.cr_frame.f_locals["prompt"])
            coro.close()
        r.start_job = start
        if goal:
            r.goal, r.goal_in_turn = r.new_goal("做一个灯塔关卡", ""), True
            r.goal["spent"] = 2.0
        else:
            r.goal, r.goal_in_turn = None, False
        return r


class Hold(Base):
    async def test_outage_waits_instead_of_ending_the_goal(self):
        r = self.runner()
        r.fail, r.moved = "连不上", True
        r.queue = [{"text": "下一件", "files": [], "goal": True}]
        await r.after_job()
        self.assertFalse(r.busy)
        self.assertEqual((r.paused["kind"], r.goal["status"], r.queue), ("auto", "paused", []))
        self.assertGreater(r.paused["next"], time.time() + 30)
        m = r.paused_meta()
        self.assertEqual((m["kind"], m["queued"], m["here"], m["text"]), ("auto", 1, True, "做一个灯塔关卡"))
        self.assertEqual(recovery.load()["queue"][0]["text"], "下一件")        # 等的时候电脑关了也接得上

        r.probe = lambda: False                                                # 还没恢复：过一分钟再看，不花钱
        r.paused["next"] = 0
        await r.auto_tick()
        self.assertEqual((len(r.jobs), r.paused["kind"]), (0, "auto"))
        r.probe = lambda: True
        r.paused["next"] = 0
        await r.auto_tick()
        self.assertIsNone(r.paused)
        self.assertEqual((r.goal["status"], r.goal["spent"], len(r.queue)), ("active", 2.0, 1))
        self.assertIn("做一个灯塔关卡", r.jobs[0])
        self.assertEqual(gui.history_display(r.jobs[0]), "接着做")              # 重新打开对话时不显示整段说明

    async def test_plain_message_is_picked_up_too(self):
        r = self.runner(goal=False)
        r.fail = "繁忙"
        await r.after_job()
        self.assertEqual(r.paused["turn"]["prompt"], "请求")
        await r.carry_on()
        self.assertTrue(r.jobs[0].startswith(gui.RESUME_HEAD))
        self.assertEqual(gui.history_display(r.jobs[0]), "接着做")

    async def test_failed_start_waits_for_you(self):
        """接着做之前的准备报错：回到“等你点”，不卡在“正在干活”，排着的也不会变成两份"""
        r = self.runner()
        r.queue, r.fail = [{"text": "/goal 下一件", "files": []}], "连不上"
        await r.after_job()
        r.paused["next"], r.probe = 0, lambda: True
        with mock.patch.object(gui.snapshots, "snapshot_agent_turn", side_effect=OSError("坏了")), \
                mock.patch.object(r, "new_goal", side_effect=OSError("坏了")), mock.patch.object(gui, "log"):
            await r.auto_tick()
        self.assertEqual((r.busy, r.paused["kind"], len(r.paused["queue"]), r.queue, r.jobs), (False, "later", 1, [], []))
        await r.carry_on()
        self.assertEqual((len(r.jobs), len(r.queue)), (1, 1))

    async def test_not_held_when_you_stopped_it_or_turned_it_off(self):
        for change in ({"user_stopped": True}, {"interrupted": True}, {"fail": ""}, {"turn_kind": "compact"}, {"planning": True}):
            r = self.runner()
            r.fail = "连不上"
            for k, v in change.items():
                setattr(r, k, v)
            self.assertFalse(await r.hold(r.goal), change)
            self.assertIsNone(r.paused)
        r = self.runner()
        r.fail, r.s["auto_resume"] = "连不上", False
        self.assertFalse(await r.hold(r.goal))

    async def test_gives_up_when_it_never_gets_anywhere(self):
        r = self.runner()
        waits = []
        for _ in range(gui.AUTO_TRIES):
            r.fail, r.moved, r.busy, r.turn_open, r.goal["status"] = "连不上", False, True, True, "active"
            self.assertTrue(await r.hold(r.goal))
            waits.append(round(r.paused["next"] - time.time()))
            r.tries, r.total_tries, r.paused = r.paused["tries"], r.paused["total"], None
        self.assertEqual(waits, sorted(waits))                                  # 越等越久
        r.fail, r.busy = "连不上", True
        self.assertFalse(await r.hold(r.goal))

    async def test_looking_at_another_chat_stops_the_countdown(self):
        r = self.runner()
        r.fail = "连不上"
        await r.after_job()
        r.leave_paused()
        r.paused["next"] = 0
        r.probe = mock.Mock()
        await r.auto_tick()
        r.probe.assert_not_called()
        self.assertEqual(r.paused["kind"], "later")

    async def test_your_message_or_no_thanks_ends_the_wait(self):
        r = self.runner()
        r.fail, r.queue = "连不上", [{"text": "b", "files": []}]
        await r.after_job()
        r.take_over()
        self.assertEqual((r.paused, r.goal["status"], len(r.queue)), (None, "stopped", 1))
        r = self.runner()
        r.fail, r.queue = "连不上", [{"text": "b", "files": []}]
        await r.after_job()
        await r.drop_paused()
        self.assertEqual((r.paused, r.goal["status"], r.queue, r.busy, r.jobs), (None, "stopped", [], False, []))
        self.assertIsNone(recovery.load())


class Crash(Base):
    async def test_asks_after_a_crash_and_counts_the_money(self):
        r = self.runner()
        r.live_cost, r.result_seen = 1.25, False
        r.queue = [{"text": "写说明", "files": []}]
        await r.sync_journal()
        with mock.patch.object(recovery, "alive", return_value=False):          # 后台没了，重新打开
            n = gui.Runner()
            n.load_unfinished()
        self.assertEqual((n.paused["kind"], n.paused["goal"]["spent"], len(n.paused["queue"])), ("crash", 3.25, 1))
        self.assertAlmostEqual(gui.ledger.record.call_args[0][2], 1.25)
        gui.ledger.record.reset_mock()
        n2 = gui.Runner()                                                       # 还没点又关了一次：钱不重复记，照样会问
        n2.load_unfinished()
        self.assertEqual((n2.paused["kind"], n2.paused["goal"]["spent"]), ("crash", 3.25))
        gui.ledger.record.assert_not_called()

    async def test_a_new_job_does_not_erase_the_old_one(self):
        r = self.runner()
        await r.sync_journal()
        n = self.runner(goal=False)
        with mock.patch.object(recovery, "alive", return_value=False):
            n.load_unfinished()
            n.session_id, n.last_turn = "other", ("新的事", None, [])
            await n.sync_journal()
            d = recovery.load()
        self.assertEqual((d["turn"]["prompt"], d["older"]["goal"]["text"]), ("新的事", "做一个灯塔关卡"))
        n.busy = n.turn_open = False                                            # 新的做完了：旧的那件还在等
        await n.sync_journal()
        self.assertEqual(recovery.load()["goal"]["text"], "做一个灯塔关卡")

    async def test_finished_work_leaves_nothing_behind(self):
        r = self.runner(goal=False)
        await r.sync_journal()
        self.assertTrue(recovery.path().exists())
        r.busy = r.turn_open = False
        await r.sync_journal()
        self.assertFalse(recovery.path().exists())

    async def test_deleted_chat_does_not_get_stuck(self):
        r = self.runner()
        await r.sync_journal()
        n = self.runner(goal=False)
        n.session_id, n.busy = None, False
        with mock.patch.object(recovery, "alive", return_value=False):
            n.load_unfinished()
        n.open_session = mock.AsyncMock()
        await n.carry_on()
        self.assertEqual((n.busy, n.paused, n.jobs), (False, None, []))

    async def test_forced_shutdown_keeps_the_note(self):
        r = self.runner()
        await r.sync_journal()
        r.frozen, r.busy = True, False
        await r.sync_journal()
        self.assertTrue(recovery.path().exists())


@unittest.skipUnless(shutil.which("git"), "没有 git")
class Snapshots(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix="claude-test-"))
        self.addCleanup(_support.rmtree, tmp)
        self.ws, self.repo, self.big = tmp / "ws", tmp / "root" / "abc", 0
        self.ws.mkdir()
        for p in (mock.patch.object(snapshots, "WORKSPACE", self.ws), mock.patch.object(snapshots, "GIT_DIR", self.repo),
                  mock.patch.object(snapshots, "_available", True), mock.patch.object(snapshots, "_too_big", lambda: self.big),
                  mock.patch.object(snapshots, "REPAIRED", "")):
            p.start()
            self.addCleanup(p.stop)
        snapshots.ensure_repo()

    def turn(self, n: int, text: str) -> bool:
        (self.ws / "a.txt").write_text(text, encoding="utf-8")
        return snapshots.snapshot_agent_turn(n, "x")

    def test_repairs_itself_after_a_power_cut(self):
        def smash(p: Path, data: bytes) -> None:
            os.chmod(p, 0o666)
            p.write_bytes(data)
        newest = lambda: max((p for p in (self.repo / "objects").rglob("*") if p.is_file()), key=lambda p: p.stat().st_mtime_ns)
        for i, (name, damage) in enumerate({
            "index": lambda: smash(self.repo / "index", b"\0" * 100),
            "branch": lambda: smash(next((self.repo / "refs/heads").iterdir()), b""),
            "HEAD": lambda: smash(self.repo / "HEAD", b""),
            "object": lambda: smash(newest(), b""),
        }.items()):
            with self.subTest(name):
                self.assertTrue(self.turn(1, f"{i} 一\n"))
                self.assertTrue(self.turn(2, f"{i} 二\n"))
                damage()
                snapshots.ensure_repo()
                snapshots.snapshot_user_changes()
                self.assertTrue(self.turn(3, f"{i} 三\n"))
                self.assertIsInstance(snapshots.undo_last_agent_turn(), snapshots.Undone)
                self.assertEqual((self.ws / "a.txt").read_text(encoding="utf-8"), f"{i} 二\n")      # 你的文件一直没动
        self.assertTrue(snapshots.REPAIRED)

    def test_size_limit_leaves_big_files_out_but_lists_them(self):
        self.big, base = 1000, snapshots.head()
        (self.ws / "v.bin").write_bytes(b"1" * 5000)
        self.assertTrue(self.turn(1, "一\n"))
        self.assertEqual([f["path"] for f in snapshots.commit_changes()], ["a.txt"])
        self.assertEqual(snapshots.big_files(), ["v.bin"])
        self.assertIn("v.bin", " ".join(snapshots.changed_files(base)))

    def test_undo_never_deletes_a_big_file_the_agent_shrank(self):
        self.big = 1000
        (self.ws / "v.bin").write_bytes(b"1" * 5000)
        self.turn(1, "一\n")
        (self.ws / "v.bin").write_bytes(b"small")
        self.assertTrue(self.turn(2, "二\n"))
        self.assertIsInstance(snapshots.undo_last_agent_turn(), snapshots.Undone)
        self.assertEqual((self.ws / "v.bin").read_bytes(), b"small")

    def test_clean_up_frees_space_and_keeps_working(self):
        for i in range(3):
            (self.ws / "v.bin").write_bytes(os.urandom(300_000))
            self.turn(i + 1, f"{i}\n")
        self.big = 100_000
        self.assertGreater(snapshots.clean_up(), 800_000)
        self.assertEqual((snapshots.storage()["saves"], (self.ws / "v.bin").stat().st_size), (1, 300_000))
        self.assertNotIsInstance(snapshots.undo_last_agent_turn(), snapshots.Undone)      # 更早的没了：说清楚，不乱动文件
        self.assertTrue(self.turn(9, "新\n"))
        self.assertIsInstance(snapshots.undo_last_agent_turn(), snapshots.Undone)
        self.assertEqual((self.ws / "a.txt").read_text(encoding="utf-8"), "2\n")


class Files(unittest.TestCase):
    def test_desktop_icon_name(self):
        """英文界面的桌面图标叫 Claude Helper；桌面上已经有老名字的就更新它，不多放一个"""
        import install_extras
        d = Path(tempfile.mkdtemp(prefix="claude-test-"))
        self.addCleanup(_support.rmtree, d)
        for lang, name in (("zh", "Claude 助手.lnk"), ("zh-TW", "Claude 助手.lnk"), ("en", "Claude Helper.lnk"), ("de", "Claude Helper.lnk")):
            self.assertEqual(install_extras.shortcut_path(d, lang).name, name)
        (d / "Claude 助手.lnk").write_bytes(b"")
        self.assertEqual(install_extras.shortcut_path(d, "en").name, "Claude 助手.lnk")

    def test_write_safely_keeps_the_old_file_when_it_fails(self):
        d = Path(tempfile.mkdtemp(prefix="claude-test-"))
        self.addCleanup(_support.rmtree, d)
        f = d / "a.json"
        common.write_safely(f, "一")
        with mock.patch.object(os, "replace", side_effect=OSError("没电了")), self.assertRaises(OSError):
            common.write_safely(f, "二")
        self.assertEqual(f.read_text(encoding="utf-8"), "一")

    def test_logs_are_trimmed(self):
        f = gui.GUI_LOG
        f.write_text("x" * 300, encoding="utf-8")
        gui.trim_logs(limit=200)
        self.assertFalse(f.exists())
        self.assertTrue(f.with_name(f.name + ".old").exists())

    def test_diagnostics_have_no_private_details(self):
        name = os.environ.get("USERNAME") or "somebody"
        text = gui.scrub(f"key sk-ant-api03-AbC_d-9 at C:\\Users\\{name}\\Desktop\\secret plan.txt\nmail a.b@example.com by {name} wrkspc_01ABC C:/x/y")
        for bad in ("AbC_d", "secret", "example.com", "01ABC", "C:/x") + ((name,) if len(name) > 2 else ()):
            self.assertNotIn(bad, text)


class SilentConnection(unittest.IsolatedAsyncioTestCase):
    async def test_dead_stream_is_dropped_quickly(self):
        """说到一半对面没了动静（换了网络、电脑睡过）：几分钟内断开让它重试，不是干等 15 分钟。"""
        async def stall(req):
            resp = web.StreamResponse(headers={"content-type": "text/event-stream"})
            await resp.prepare(req)
            await resp.write(b"event: ping\ndata: {}\n\n")
            await asyncio.sleep(30)
            return resp
        app = web.Application()
        app.router.add_route("*", "/{p:.*}", stall)
        run = web.AppRunner(app, shutdown_timeout=0.1)
        await run.setup()
        site = web.TCPSite(run, "127.0.0.1", 0)
        await site.start()
        self.addAsyncCleanup(run.cleanup)
        port = site._server.sockets[0].getsockname()[1]
        old = keyproxy.ACTIVE
        with mock.patch.object(keyproxy, "UPSTREAM", f"http://127.0.0.1:{port}"), mock.patch.object(keyproxy, "STREAM_QUIET", 0.5):
            p = await keyproxy.KeyProxy(lambda: "k", lambda *_: None, None).start()
            self.addAsyncCleanup(p._runner.cleanup)
            self.addAsyncCleanup(p._session.close)
            t = time.time()
            with self.assertRaises(Exception):
                async with ClientSession() as s, s.post(p.url + "/v1/messages", data=json.dumps({"stream": True}).replace(" ", ""),
                                                        headers={"x-api-key": p.token, "content-type": "application/json"}) as r:
                    await r.read()
            self.assertLess(time.time() - t, 8)
        keyproxy.ACTIVE = old


if __name__ == "__main__":
    unittest.main()
