"""2026-12-09 定时审查（/audit 审“对话和历史”，报告 workspace/output/审助手-定时-20261209-对话和历史.md）
核实后修掉的问题的检查。编号就是报告里的编号。

存档用临时文件夹里的临时仓库；账本、设置、目标记录都是临时的。不连网、不花钱，也不启动 Claude 程序。
"""

import asyncio
import os
import subprocess
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import _support
import activity
import common
import ledger
import snapshots

import gui
from test_activity import assistant


class Snap(unittest.TestCase):
    """存档和撤销：第 2、3、4、5 条。"""

    def setUp(self):
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        for name, value in (("WORKSPACE", self.ws), ("GIT_DIR", self.tmp / "snap.git"),
                            ("CUSTOM_WS", True), ("_available", True)):
            p = mock.patch.object(snapshots, name, value)
            p.start()
            self.addCleanup(p.stop)
        (self.ws / "doc.txt").write_text("v1", encoding="utf-8")
        snapshots.ensure_repo()

    def junction(self, link, target):
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        if r.returncode != 0:
            self.skipTest("建不了目录联接")

    def test_2_undo_does_not_delete_files_behind_a_junction(self):
        """第 2 条：工作文件夹里有目录联接时，以前联接里（工作文件夹外面）的文件会被存档，撤销时被删掉"""
        outside = self.tmp / "outside"
        outside.mkdir()
        self.junction(self.ws / "link", outside)
        snapshots.snapshot_user_changes()
        (outside / "precious.txt").write_text("keep", encoding="utf-8")
        (self.ws / "doc.txt").write_text("agent v2", encoding="utf-8")
        self.assertTrue(snapshots.snapshot_agent_turn(1, "改 doc"))
        self.assertNotIn("link/precious.txt", [f["path"] for f in snapshots.commit_changes()])
        self.assertTrue(snapshots.undo_last_agent_turn().startswith("已撤销"))
        self.assertTrue((outside / "precious.txt").exists())
        self.assertEqual((self.ws / "doc.txt").read_text(encoding="utf-8"), "v1")

    def test_2_junction_already_in_old_snapshots_is_taken_out(self):
        """第 2 条：以前已经记进存档的联接内容，先从存档里拿掉（硬盘上的不动），之后撤销也不删它"""
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "precious.txt").write_text("keep", encoding="utf-8")
        self.junction(self.ws / "link", outside)
        snapshots._git("add", "-A")             # 模拟旧版：联接里的文件被记进了存档
        snapshots._git("commit", "-q", "-m", "旧版的存档")
        self.assertIn("precious.txt", snapshots._git("ls-files").stdout)
        snapshots.snapshot_user_changes()
        self.assertNotIn("precious.txt", snapshots._git("ls-files").stdout)
        (self.ws / "new.txt").write_text("x", encoding="utf-8")
        self.assertTrue(snapshots.snapshot_agent_turn(1, "新建"))
        self.assertTrue(snapshots.undo_last_agent_turn().startswith("已撤销"))
        self.assertTrue((outside / "precious.txt").exists())

    def test_2_folder_size_check_skips_junctions(self):
        """第 2 条：算文件夹大小时不钻进联接"""
        big = self.tmp / "big"
        big.mkdir()
        for i in range(30):
            (big / f"f{i}.txt").write_text("x", encoding="utf-8")
        self.junction(self.ws / "link", big)
        with mock.patch.object(common, "SNAPSHOT_MAX_FILES", 10):
            self.assertTrue(common.folder_fits_snapshots(self.ws))

    def test_3_upload_during_agent_turn_survives_undo(self):
        """第 3 条：Agent 干活时你上传的文件，以前被算成 Agent 的改动，撤销时一起删掉"""
        snapshots.snapshot_user_changes()
        (self.ws / "doc.txt").write_text("agent v2", encoding="utf-8")
        (self.ws / "uploads").mkdir()
        (self.ws / "uploads" / "contract.pdf").write_bytes(b"%PDF")
        self.assertTrue(snapshots.snapshot_agent_turn(1, "改 doc"))
        self.assertEqual([f["path"] for f in snapshots.commit_changes()], ["doc.txt"])
        self.assertTrue(snapshots.undo_last_agent_turn().startswith("已撤销"))
        self.assertTrue((self.ws / "uploads" / "contract.pdf").exists())

    def test_4_failed_reset_is_not_reported_as_undone(self):
        """第 4 条：文件被占用、撤销没做完时，以前照样说“已撤销”"""
        (self.ws / "doc.txt").write_text("agent v2", encoding="utf-8")
        self.assertTrue(snapshots.snapshot_agent_turn(1, "改 doc"))
        head = snapshots.head()
        real = snapshots._git

        def git(*args, **kw):
            if args[:3] == ("reset", "-q", "--hard") and args[3] == "HEAD~1":
                (self.ws / "doc.txt").write_text("v1", encoding="utf-8")    # 只撤回了一部分
                return SimpleNamespace(returncode=1, stdout="", stderr="unable to unlink")
            return real(*args, **kw)
        with mock.patch.object(snapshots, "_git", git):
            msg = snapshots.undo_last_agent_turn(head)
        self.assertFalse(msg.startswith("已撤销"), msg)
        self.assertIn("占用", msg)
        self.assertEqual(snapshots.head(), head)
        self.assertEqual((self.ws / "doc.txt").read_text(encoding="utf-8"), "agent v2")   # 回到 Agent 改完的样子，可以再撤

    def test_5_stale_index_lock_is_cleared_on_start(self):
        """第 5 条：存档做到一半被强行关掉留下的 index.lock，以前让之后的存档一直悄悄失败"""
        lock = snapshots.GIT_DIR / "index.lock"
        lock.write_text("", encoding="utf-8")
        old = time.time() - 600
        os.utime(lock, (old, old))
        snapshots.ensure_repo()
        (self.ws / "doc.txt").write_text("agent v2", encoding="utf-8")
        self.assertTrue(snapshots.snapshot_agent_turn(1, "改 doc"))

    def test_5_fresh_lock_is_left_alone(self):
        """第 5 条：刚建的锁（可能正有别的程序在存档）不删"""
        lock = snapshots.GIT_DIR / "index.lock"
        lock.write_text("", encoding="utf-8")
        snapshots.ensure_repo()
        self.assertTrue(lock.exists())


class RunnerBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)
        for p in (mock.patch.object(ledger, "USAGE_CSV", self.tmp / "usage.csv"),
                  mock.patch.object(ledger, "PENDING_CSV", self.tmp / "usage-pending.csv"),
                  mock.patch.object(gui, "LAST_SESSION", self.tmp / "last_session.txt"),
                  mock.patch.object(gui.snapshots, "snapshot_agent_turn", lambda *a, **k: False)):
            p.start()
            self.addCleanup(p.stop)
        r = self.r = gui.Runner()
        r.s.update(monthly_cap=200.0, daily_cap=0, budget=20.0, goal_budget=10.0, api_key="sk-ant-test")
        self.notices, self.toasts = [], []

        async def notice(level, text, *a, **k):
            self.notices.append(text)

        async def toast(ws, text, level="info"):
            self.toasts.append((text, r.busy))

        async def noop(*a, **k):
            pass
        r.notice, r.toast, r.emit, r.close_client = notice, toast, noop, noop
        r.bg = lambda coro: coro.close()


class Switching(RunnerBase):
    async def test_1_open_session_stays_switching_while_reading_history(self):
        """第 1 条：打开历史对话时，以前 reset_state 提前清掉了“正在切换”，读历史那几秒别的窗口的操作都被放行"""
        r, seen = self.r, []

        def history(sid):
            seen.append(r.switching)
            return [], {}
        with mock.patch.object(gui, "get_session_info", lambda *a: SimpleNamespace(custom_title="旧对话")), \
                mock.patch.object(gui, "history_items", history), \
                mock.patch.object(gui, "session_title", lambda info: "旧对话"), \
                mock.patch.object(gui.ledger, "session_cost", lambda sid: 5.5):
            await r.open_session("sid-1")
        self.assertEqual(seen, [True])
        self.assertFalse(r.switching)

    async def test_1_nested_new_chat_keeps_outer_flag(self):
        """第 1 条：别的操作里顺带调用 new_chat，以前它结束时把外面的“正在切换”也清掉了"""
        r = self.r
        r.switching = True
        await r.new_chat()
        self.assertTrue(r.switching)
        r.switching = False
        await r.new_chat()
        self.assertFalse(r.switching)

    async def test_1_warm_blocked_while_switching(self):
        """第 1 条：切换期间不预先启动（以前起点按 0 算，“已花”显示两倍）"""
        r = self.r
        r.switching = True
        r.reset_state("sid-1")
        called = []

        async def ensure():
            called.append(1)
        r.ensure_client = ensure
        await r.warm()
        self.assertEqual(called, [])


class Turns(RunnerBase):
    def msg(self, total):
        return SimpleNamespace(total_cost_usd=total, session_id="11111111-2222", subtype="success", is_error=False,
                               stop_reason=None, model_usage={}, errors=[], result="", api_error_status=None)

    async def test_16_turn_without_changes_keeps_previous_undo(self):
        """第 16 条：没改文件的一轮（比如压缩）以前也把上一轮的撤销按钮关掉"""
        r = self.r
        r.items = [{"kind": "turn", "can_undo": True, "commit": "abc"}]
        r.turn = 3
        r.result_seen = False
        await r.on_result(self.msg(1.0), "/compact", 0)
        self.assertTrue(r.items[0]["can_undo"])

    async def test_7_handoff_without_progress_file_stays(self):
        """第 7 条：交接这一轮没写出 PROGRESS.md，以前照样换新对话、显示“已读取”"""
        r, turns, ran = self.r, [], []

        async def fake_turn(prompt, display=None, files=None):
            r.result_seen = r.result_ok = True
            r.interrupted = False
            turns.append(prompt)
        r._turn = fake_turn
        r.start_job = lambda coro: ran.append(asyncio.ensure_future(coro))
        with mock.patch.object(gui, "WORKSPACE", self.tmp):
            await r.handoff()
            await ran[0]
        self.assertEqual(len(turns), 1)
        self.assertTrue(any("PROGRESS.md" in n for n in self.notices), self.notices)

    async def test_7_handoff_with_fresh_progress_file_switches(self):
        """第 7 条：写出来了就照常换新对话"""
        r, turns, ran = self.r, [], []

        async def fake_turn(prompt, display=None, files=None):
            r.result_seen = r.result_ok = True
            r.interrupted = False
            if not turns:
                (self.tmp / "PROGRESS.md").write_text("进度", encoding="utf-8")
            turns.append(prompt)
        r._turn = fake_turn
        r.start_job = lambda coro: ran.append(asyncio.ensure_future(coro))
        with mock.patch.object(gui, "WORKSPACE", self.tmp):
            await r.handoff()
            await ran[0]
        self.assertEqual(len(turns), 2)

    async def test_15_handoff_title_does_not_override_manual_rename(self):
        """第 15 条：交接后第一轮里你自己改了名，以前第一轮结束时被改回“接续：…”"""
        renamed = []
        with mock.patch.object(gui, "get_session_info", lambda *a: SimpleNamespace(custom_title="我起的名字")), \
                mock.patch.object(gui, "rename_session", lambda *a: renamed.append(a)):
            await self.r.apply_title("sid-1", "接续：旧标题", keep_custom=True)
            self.assertEqual(renamed, [])
            await self.r.apply_title("sid-1", "你点了改名")      # 你自己改名照常改
        self.assertEqual(len(renamed), 1)

    async def test_12_undo_stays_busy_until_ui_is_updated(self):
        """第 12 条：撤销收尾时以前先放开“忙”再推送界面，这一下另一个窗口发的话会和排队的同时跑"""
        r = self.r
        r.items = [{"kind": "turn", "can_undo": True, "commit": "abc"}]

        async def noop(*a, **k):
            pass
        r.update, r.next_in_queue, r.emit_meta = noop, noop, noop
        with mock.patch.object(gui.snapshots, "undo_last_agent_turn", lambda c: gui.snapshots.Undone("已撤销：x")):
            await r.undo(0, object())
        self.assertEqual(self.toasts, [("已撤销这一轮的文件改动", True)])
        self.assertFalse(r.busy)


class Small(unittest.TestCase):
    def setUp(self):
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)

    def test_10_goal_with_line_separator_is_kept(self):
        """第 10 条：目标文字里带 U+2028（网页、PDF 复制来的）时，以前这条目标从列表里消失"""
        with mock.patch.object(ledger, "GOALS_LOG", self.tmp / "goals.jsonl"):
            ledger.record_goal({"id": "g1", "text": "第一行 第二行", "ended": "2026-12-09 10:00"})
            ledger.record_goal({"id": "g2", "text": "普通", "ended": "2026-12-09 11:00"})
            self.assertEqual(sorted(r["id"] for r in ledger.goal_rows()), ["g1", "g2"])

    def test_10_request_with_line_separator_is_counted(self):
        """第 10 条：回复里带 U+2028 时，以前那一行被拆开、少算一次请求"""
        activity._cache.clear()
        f = self.tmp / "s.jsonl"
        f.write_text("\n".join([assistant("m1", "2026-12-09T10:00:00.000Z", stop="end_turn"),
                                assistant("m2", "2026-12-09T10:01:00.000Z", stop="end_turn", note="甲 乙"),
                                assistant("m3", "2026-12-09T10:02:00.000Z", stop="end_turn")]) + "\n",
                     encoding="utf-8")
        reqs, _, _ = activity.parse_file(f)
        self.assertEqual(len(reqs), 3)

    def test_26_error_without_text_names_its_type(self):
        """第 26 条：没有说明文字的错误以前只显示“出错了：”"""
        self.assertIn("TimeoutError", gui.explain_exception(TimeoutError()))

    def test_24_long_upload_name_keeps_suffix(self):
        """第 24 条：上传的文件名太长时，以前把后缀 .pdf 也截掉了"""
        name = gui.safe_name("很长" * 100 + ".pdf")
        self.assertTrue(name.endswith(".pdf"), name)
        self.assertLessEqual(len(name), 120)

    def test_24_export_keeps_title_with_slash(self):
        """第 24 条：标题里带 /，以前导出的文件名丢了前半截"""
        runner = SimpleNamespace(items=[{"kind": "user", "text": "hi"}], title="修复 a/b 的问题")
        with mock.patch.object(gui, "RUNNER", runner), mock.patch.object(gui, "OUTPUT", self.tmp / "output"), \
                mock.patch.object(gui, "WORKSPACE", self.tmp), \
                mock.patch.object(gui, "export_markdown", lambda r: "# x"):
            resp = asyncio.run(gui.api_export(None))
        files = [p.name for p in (self.tmp / "output").iterdir()]
        self.assertTrue(files and files[0].startswith("对话记录-修复 a_b 的问题-"), (files, resp.text))


if __name__ == "__main__":
    unittest.main()
