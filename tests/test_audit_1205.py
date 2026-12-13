"""2026-12-05 用 /audit 审现在这一版的目标流程和界面（workspace/output/审助手-1205-目标流程.md、审助手-1205-界面.md）
找到的问题，修掉以后的检查。编号：G = 目标流程报告，U = 界面报告。

账本、目标记录、设置文件都是临时的；不连网、不花钱，也不启动 Claude 程序。
"""

import asyncio
import datetime as dt
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import _support
import common
import ledger

import chat
import gui

WS = object()       # 一个窗口（测试里只当作标记）


class FakeReq:
    def __init__(self, body=None, sid=None):
        self._body = body if body is not None else {}
        self.match_info = {"sid": sid} if sid else {}

    async def json(self):
        return self._body


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)
        for p in (mock.patch.object(ledger, "USAGE_CSV", self.tmp / "usage.csv"),
                  mock.patch.object(ledger, "PENDING_CSV", self.tmp / "usage-pending.csv"),
                  mock.patch.object(ledger, "GOALS_LOG", self.tmp / "goals.jsonl"),
                  mock.patch.object(ledger, "GOALS_PROJECTS", self.tmp / "projects"),
                  mock.patch.object(gui, "LAST_SESSION", self.tmp / "last_session.txt")):
            p.start()
            self.addCleanup(p.stop)
        r = self.r = gui.Runner()
        r.s.update(monthly_cap=200.0, daily_cap=0, budget=20.0, goal_budget=10.0, goal_model="")
        p = mock.patch.object(gui, "RUNNER", r)
        p.start()
        self.addCleanup(p.stop)
        self.jobs, self.toasts, self.sent = [], [], []

        def start_job(coro):
            self.jobs.append(1)
            coro.close()
            r.busy = True

        async def toast(ws, text, level="info"):
            self.toasts.append(text)

        async def emit(payload, only=None):
            self.sent.append(payload)

        async def noop(*a, **k):
            pass
        r.start_job, r.toast, r.emit, r.close_client = start_job, toast, emit, noop
        r.bg = lambda coro: coro.close()       # “15 秒后强制停止”这类后台小任务不跑

    def slow_model_switch(self, secs=0.3):
        r = self.r
        r.s["goal_model"], r.model = "claude-sonnet-5-5", "claude-opus-5-5"

        async def set_model(model, user=False):
            await asyncio.sleep(secs)
            r.model = model
        r.set_model = set_model

    @staticmethod
    async def later(coro, secs=0.1):
        await asyncio.sleep(secs)
        await coro


class GoalFlow(Base):
    async def test_g1_stop_goal_while_switching_model(self):
        """G1 换模型那几秒里点“停止目标”：以前拦不住，目标照样开跑，而且不受目标预算管"""
        self.slow_model_switch()
        await asyncio.gather(gui.on_ws_message(WS, {"type": "goal", "text": "做个东西"}),
                             self.later(gui.on_ws_message(WS, {"type": "goal_stop"})))
        self.assertEqual(self.jobs, [])
        self.assertEqual(self.r.goal["status"], "stopped")
        self.assertFalse(self.r.busy)

    async def test_g2_retry_takes_busy_before_switching_model(self):
        """G2 目标停下后点“重试”：以前换模型那几秒没占住，另一个窗口发的话同时开一轮"""
        r = self.r
        self.slow_model_switch()
        r.goal = r.new_goal("写报告", "")
        r.goal["status"] = "budget"
        r.last_turn = ("（目标提示）", "/goal 写报告", None, r.goal["id"])
        await asyncio.gather(gui.on_ws_message(WS, {"type": "retry"}),
                             self.later(gui.on_ws_message(WS, {"type": "send", "text": "另一个窗口的话"})))
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual([q["text"] for q in r.queue], ["另一个窗口的话"])

    async def test_g3_message_while_stopping_goes_back(self):
        """G3 点了停止、这一轮还没收尾时补一句：以前提示“已排队”，收尾时被悄悄清掉；现在退回输入框"""
        r = self.r
        r.busy, r.user_stopped = True, True
        await gui.on_ws_message(WS, {"type": "send", "text": "补一句"})
        self.assertEqual(r.queue, [])
        back = [p for p in self.sent if p.get("op") == "unsent"]
        self.assertEqual(back[0]["text"], "补一句")
        self.assertIn("停止", back[0]["why"])

    async def test_g4_undo_sends_what_was_queued(self):
        """G4 / U3 撤销期间别的窗口排进来的话：以前撤销完一直不发"""
        r = self.r
        r.items = [{"kind": "turn", "can_undo": True, "commit": "c1"}]
        r.queue = [{"text": "撤销时发的", "files": [], "display": None}]
        with mock.patch.object(gui.snapshots, "undo_last_agent_turn", lambda c: gui.snapshots.Undone("已撤销这一轮")):
            await r.undo(0, WS)
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual(r.queue, [])
        self.assertTrue(r.items[0].get("undone"))
        self.assertTrue(any(p.get("op") == "meta" and p["meta"]["busy"] for p in self.sent))   # 撤销时别的窗口也显示“忙”

    async def test_g5_answering_goal_question_takes_busy_first(self):
        """G5 回答目标的问题：以前先通知界面再开工，中间另一个窗口发的话会同时开一轮"""
        r = self.r
        r.goal = r.new_goal("写报告", "")
        r.goal["status"] = "waiting"

        async def slow_meta():
            await asyncio.sleep(0.2)
        r.emit_meta = slow_meta
        await asyncio.gather(gui.on_ws_message(WS, {"type": "send", "text": "选第一个"}),
                             self.later(gui.on_ws_message(WS, {"type": "send", "text": "另一句"}), 0.05))
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual([q["text"] for q in r.queue], ["另一句"])

    async def test_g6_retry_of_follow_up_still_counts_for_the_goal(self):
        """G6 对“补上核对”那一轮点重试：以前这一轮的钱不算进目标"""
        r = self.r
        r.goal = r.new_goal("写报告", "")
        r.goal.update(status="done", verify="unfinished")
        r.last_turn = ("（补核对说明）", "/review", None, None, r.goal["id"])
        await gui.on_ws_message(WS, {"type": "retry"})
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual(r.next_followup, r.goal["id"])

    async def test_g7_audit_has_its_own_budget(self):
        """G7 /audit 用自己的预算；预算比以前的 /audit 一般花的还少时，开工前就提醒"""
        r = self.r
        r.s.update(goal_budget=10.0, audit_budget=15.0)
        self.assertEqual(r.new_goal(gui.AUDIT_TAG + "审登录", "")["budget"], 15.0)
        self.assertEqual(r.new_goal("写报告", "")["budget"], 10.0)
        r.s["audit_budget"] = 8.0
        fc = {"n": 3, "median": 10.5, "low": 10.3, "high": 11.1, "costs": [10.3, 10.5, 11.1]}
        with mock.patch.object(ledger, "goal_forecast", lambda model, kind="": fc):
            warn = r.goal_shortfall(audit=True)
        self.assertIn("/audit 预算", warn or "")

    async def test_g7_settings_accept_audit_budget(self):
        """G7 设置里能改 /audit 预算（写进 .env、读回来）"""
        resp = await gui.api_save_settings(FakeReq({"audit_budget": 12}))
        self.assertTrue(json.loads(resp.text)["ok"], resp.text)
        self.assertEqual(self.r.s["audit_budget"], 12.0)
        self.assertEqual(gui.settings_json(self.r.s)["audit_budget"], 12.0)

    async def test_g8_handoff_keeps_the_stopped_goal(self):
        """G8 目标花到上限停下后交接：以前新对话里目标直接没了"""
        r = self.r
        r.goal = r.new_goal("写报告", "")
        r.goal["status"] = "budget"
        turns, ran = [], []

        async def fake_turn(prompt, display=None, files=None):
            r.result_seen = r.result_ok = True
            r.interrupted = False
            turns.append(prompt)
        r._turn = fake_turn
        r.start_job = lambda coro: ran.append(asyncio.ensure_future(coro))
        # 12-09 起交接要确认 PROGRESS.md 真的写出来了：这里当作写好了（不往真的工作文件夹里写）
        with mock.patch.object(gui, "progress_written", lambda since: True):
            await r.handoff()
            await ran[0]
        self.assertEqual(len(turns), 2)
        self.assertEqual((r.goal or {}).get("text"), "写报告")
        self.assertEqual(r.goal["status"], "budget")

    async def test_g9_goal_leaves_plan_mode(self):
        """G9 /plan 没批准就发 /goal：以前目标在只读的方案模式里跑，什么都改不了"""
        self.r.planning = True
        await gui.on_ws_message(WS, {"type": "goal", "text": "做个东西"})
        self.assertFalse(self.r.planning)
        self.assertEqual(len(self.jobs), 1)

    async def test_g10_workspace_switch_rechecks_after_scanning(self):
        """G10 / U9 换文件夹：扫文件夹那几秒里开始了任务，就不重启（以前随后被强杀）"""
        r = self.r
        target = self.tmp / "另一个文件夹"
        target.mkdir()
        self.addCleanup(gui.RESTART.clear)

        def scan(path):
            r.busy = True          # 扫的这几秒里有一件事开始了
            return True
        with mock.patch.object(gui, "folder_fits_snapshots", scan), \
                mock.patch.object(gui, "workspace_problem", lambda p: None), \
                mock.patch.object(gui, "remember_workspace", lambda *a: None), \
                mock.patch.object(gui, "update_env") as upd:
            resp = await gui.api_switch_workspace(FakeReq({"path": str(target)}))
        self.assertFalse(json.loads(resp.text)["ok"])
        self.assertFalse(gui.RESTART.is_set())
        upd.assert_not_called()
        self.assertFalse(r.switching)

    async def test_g11_judge_error_after_switching_conversation(self):
        """G11 验收出错时已经换了对话：不去改新对话的卡片、不动旧目标（以前用旧编号去改）"""
        r = self.r
        g = r.goal = r.new_goal("写报告", "")

        def judge(*a, **k):
            r.goal = None          # 验收那几秒里换了对话
            raise RuntimeError("timeout")
        r.judge_goal = judge
        with mock.patch.object(gui.snapshots, "changed_files", lambda *a, **k: []):
            out = await r.on_stop({"last_assistant_message": "做完了"}, None, None)
        self.assertEqual(out, {})
        self.assertEqual(g["status"], "active")

    async def test_g12_checkers_all_failed_is_not_verified(self):
        """G12 派了核对员、一个结果都没交回来：不算“已核对”"""
        r = self.r
        r.goal = {"text": "x", "status": "done", "verify": "running", "verify_from": 0.0, "verify_n": 0, "verify_back": 0}
        r.checkers, r.checkers_back, r.result_ok, r.interrupted, r.live_cost = 2, 0, True, False, 1.0
        r.items = []
        await r.finish_verify()
        self.assertEqual(r.goal["verify"], "unfinished")
        self.assertTrue(any(it.get("send_cmd") for it in r.items))      # 有“补上核对”按钮

    def test_g13_unknown_model_is_priced_not_free(self):
        """G13 价格表里没有的模型：实时花费按最贵的估（以前按 0，目标预算、每日上限的实时止损都不起作用）"""
        self.assertEqual(gui.price_for("claude-nova-9-9"), max(common.PRICES.values(), key=lambda v: v[1]))
        self.assertEqual(gui.price_for("claude-haiku-5-5"), common.PRICES["claude-haiku-5-5"])
        self.assertIsNone(gui.price_for(""))

    async def test_g14_cli_handoff_keeps_model(self):
        """G14 命令行里 /model 换了模型再 /handoff：以前新对话悄悄换回默认模型"""
        calls = []
        old = chat.STATE.model
        self.addCleanup(setattr, chat.STATE, "model", old)

        async def run_session(resume=None, first_prompt=None, one_shot=False, model=None):
            calls.append(model)
            if len(calls) == 1:
                chat.STATE.model = "claude-sonnet-5-5"
                return "handoff", None
            return "exit", None
        with mock.patch.object(chat, "run_session", run_session), mock.patch("builtins.print"):
            await chat.run_main([], None, None, False, None)
        self.assertEqual(calls, [None, "claude-sonnet-5-5"])

    async def test_g15_open_deleted_conversation(self):
        """G15 / U4 打开另一个窗口已经删掉的对话：不切过去，说一声（以前切到一个不存在的空白对话）"""
        r = self.r
        r.session_id = "keep-me"
        with mock.patch.object(gui, "get_session_info", lambda sid, d: None):
            await r.open_session("abc", WS)
        self.assertEqual(r.session_id, "keep-me")
        self.assertIn(gui.SESSION_GONE, self.toasts)
        self.assertTrue(any(p.get("op") == "sessions_changed" for p in self.sent))

    async def test_g16_buttons_come_back_when_queue_is_cleared(self):
        """G16 / U30 点了“允许这一步”、还在排队时按停止：按钮恢复能点（以前一直显示“已让它重试”）"""
        r = self.r
        said = "我确认要执行刚才被智能判断拦下的这一步：ls。这正是我要的，请重试。"
        r.items = [{"kind": "notice", "used": False, "retry_text": said, "action": "allow_blocked"}]
        r.busy = True
        await gui.on_ws_message(WS, {"type": "send", "text": said})
        self.assertTrue(r.items[0]["used"])          # 排上了就算用过
        await r.stop()
        self.assertFalse(r.items[0]["used"])

    async def test_g16_switching_does_not_grey_out_the_button(self):
        """G16 正在切换对话时点“补上核对”：被拦下，按钮不变灰（以前先变灰、消息却没发出去）"""
        r = self.r
        r.items = [{"kind": "notice", "used": False, "send_cmd": "/review", "action": "review"}]
        r.switching = True
        await gui.on_ws_message(WS, {"type": "send", "text": "（核对说明）", "display": "/review"})
        self.assertFalse(r.items[0]["used"])
        self.assertEqual(r.queue, [])

    async def test_g17_old_error_notice_does_not_redo_the_latest_turn(self):
        """G17 / U29 往上翻点旧出错提示上的“重试”：以前把后来已经成功的最近一轮再做一遍"""
        r = self.r
        r.items = [{"kind": "notice", "level": "error"}, {"kind": "user", "text": "后来又说的话"}]
        r.last_turn = ("后来又说的话", None, None, None)
        await gui.on_ws_message(WS, {"type": "retry", "idx": 0})
        self.assertEqual(self.jobs, [])
        self.assertTrue(self.toasts)
        await gui.on_ws_message(WS, {"type": "retry", "idx": 1})      # 最近一轮的提示照常能重试
        self.assertEqual(len(self.jobs), 1)

    async def test_g18_retry_plan_goes_back_to_plan_mode(self):
        """G18 重试 /plan 那一轮：重新进方案模式（以前重发“先不要动手”，却不在方案模式里）"""
        r = self.r
        r.last_turn = ("改登录页" + gui.PLAN_TAIL + "只读需要的文件……）", "/plan 改登录页", None, None)
        await gui.on_ws_message(WS, {"type": "retry"})
        self.assertTrue(r.planning)
        self.assertEqual(len(self.jobs), 1)

    def test_g19_goal_that_never_started(self):
        """G19 排队的目标一开始就被花费上限拦下：汇总写“没开始”（以前写“停下了（约 $0.00）”）"""
        self.assertEqual(gui.goal_outcome({"status": "stopped", "reason": "到了花费上限，没有开始"}), "没开始")
        self.assertEqual(gui.goal_outcome({"status": "stopped", "reason": "你手动停止了目标模式"}), "停下了")

    async def test_g20_new_chat_says_what_was_dropped(self):
        """G20 换对话时排着的目标不带过去：说一声是哪几件（以前悄悄清掉）"""
        r = self.r
        r.queue = [{"text": "下一个目标", "files": [], "goal": True}]
        await r.new_chat()
        self.assertEqual(r.queue, [])
        self.assertTrue(any("换了对话" in str(it.get("text")) and "下一个目标" in str(it.get("text")) for it in r.items))

    async def test_g21_audit_prefix_is_not_shown(self):
        """G21 /audit 的内部开头不露出来：目标条、goals.jsonl、重新打开的历史都写成 /audit …"""
        r = self.r
        r.goal = r.new_goal(gui.AUDIT_TAG + "审登录", "")
        self.assertEqual(r.meta()["goal"]["shown"], "/audit 审登录")
        self.assertEqual(gui.history_display(gui.goal_prompt(gui.AUDIT_TAG + "审登录")), "/audit 审登录")
        self.assertEqual(gui.history_display(gui.goal_prompt("写报告")), "/goal 写报告")
        self.assertEqual(gui.history_display("普通的一句话"), "普通的一句话")
        r.goal["status"] = "done"
        await r.goal_ended(r.goal)
        self.assertEqual(ledger.goal_rows()[-1]["text"], "/audit 审登录")

    async def test_g22_stop_goal_does_not_stay_busy_on_error(self):
        """G22 “停止目标”（在等回答时）收尾出错：别让“正在干活”一直卡着"""
        r = self.r
        r.goal = r.new_goal("写报告", "")
        r.goal["status"] = "waiting"

        async def boom(g):
            raise RuntimeError("disk")
        r.goal_ended = boom
        await r.stop_goal()
        self.assertFalse(r.busy)

    async def test_g23_retry_notice_updated_when_retries_fail(self):
        """G23 “服务器繁忙，N 秒后自动重试……不用管它”：重试用完失败后改掉这句"""
        r = self.r

        async def ensure():
            await r.on_retry({"error_status": 529, "retry_delay_ms": 1000, "attempt": 1, "max_retries": 3})
            raise RuntimeError("Overloaded")
        r.ensure_client = ensure
        await r._turn("你好")
        note = next(it for it in r.items if it.get("label"))
        self.assertIn("没成功", note["text"])
        self.assertNotIn("不用管它", note["text"])

    async def test_g24_question_shown_even_near_budget(self):
        """G24 花到 90% 预算时验收员要问你的问题：照样显示、等你回答（以前只说到预算了）"""
        r = self.r
        r.goal = r.new_goal("写报告", "")
        r.goal.update(budget=1.0, spent=0.95)
        r.judge_goal = lambda *a, **k: {"status": "needs_user", "reason": "要选格式", "say": "要 Word 还是 PDF"}
        with mock.patch.object(gui.snapshots, "changed_files", lambda *a, **k: []):
            await r.on_stop({"last_assistant_message": "x"}, None, None)
        self.assertEqual(r.goal["status"], "waiting")
        self.assertIn("Word 还是 PDF", r.items[-1]["text"])

    def test_g26_goal_log_uses_cross_process_lock(self):
        """G26 goals.jsonl 也加跨程序的锁（以前 6 个程序同时写约 12% 的行丢了或写坏）"""
        used = []
        real = ledger._file_lock

        def spy(*a, **k):
            used.append(1)
            return real(*a, **k)
        with mock.patch.object(ledger, "_file_lock", spy):
            ledger.record_goal({"id": "x1", "status": "done", "cost": 1.0})
        self.assertEqual(used, [1])

    async def test_g30_null_text_does_not_make_a_goal(self):
        """G30 消息里 text 是 null：以前建出一个叫“None”的目标"""
        await gui.on_ws_message(WS, {"type": "goal", "text": None})
        self.assertIsNone(self.r.goal)
        self.assertEqual(self.jobs, [])


class Interface(Base):
    async def test_u1_message_during_switch_comes_back(self):
        """U1 打开长对话的那几秒里按回车：原话退回输入框（以前输入框已经清空，话就丢了）"""
        r = self.r
        r.switching = True
        await gui.on_ws_message(WS, {"type": "goal", "text": "做个东西", "audit": True})
        back = [p for p in self.sent if p.get("op") == "unsent"]
        self.assertEqual(back[0]["text"], "/audit 做个东西")
        self.assertEqual(self.jobs, [])

    async def test_g29_booked_turn_not_counted_twice(self):
        """G29 这一轮的结果到了、钱已经记账：收尾那几秒里额度和目标条不再把“进行中”的钱再加一遍"""
        r = self.r
        r.busy, r.live_cost = True, 1.25
        r.result_seen = False
        self.assertEqual(r.meta()["live_cost"], 1.25)
        r.result_seen = True
        self.assertEqual(r.meta()["live_cost"], 0.0)
        self.assertEqual(r.live_cost, 1.25)        # 核对花了多少还要用它算

    async def test_u1_plan_while_busy_comes_back(self):
        """U1 干活时发 /plan：/plan 不能排队，以前只闪一下提示、打的字就没了；现在退回输入框"""
        r = self.r
        r.busy = True
        await gui.on_ws_message(WS, {"type": "plan", "text": "改一下登录页"})
        back = [p for p in self.sent if p.get("op") == "unsent"]
        self.assertEqual(back[0]["text"], "/plan 改一下登录页")
        self.assertEqual(r.queue, [])

    async def test_u4_list_changes_reach_every_window(self):
        """U4 改名、置顶、删除后所有窗口刷新侧栏（以前只有自己）；删掉的正好是“上次的对话”就清掉记录"""
        sid = "abcdef12-3456-7890-abcd-ef1234567890"
        gui.LAST_SESSION.write_text(sid, encoding="utf-8")
        with mock.patch.object(gui, "rename_session", lambda *a: None), \
                mock.patch.object(gui, "tag_session", lambda *a: None), \
                mock.patch.object(gui, "delete_session", lambda *a: None):
            for fn, body in ((gui.api_rename, {"title": "新名字"}), (gui.api_pin, {"pinned": True}), (gui.api_delete, {})):
                self.sent.clear()
                resp = await fn(FakeReq(body, sid))
                self.assertTrue(json.loads(resp.text)["ok"], resp.text)
                self.assertTrue(any(p.get("op") == "sessions_changed" for p in self.sent), fn.__name__)
        self.assertFalse(gui.LAST_SESSION.exists())

    async def test_u13_upper_case_id_cannot_delete_busy_conversation(self):
        """U13 大写的对话编号：以前能绕过“正在进行的对话不能删”"""
        r = self.r
        r.session_id, r.busy = "abcdef12-3456-7890-abcd-ef1234567890", True
        deleted = []
        with mock.patch.object(gui, "delete_session", lambda sid, d: deleted.append(sid)):
            resp = await gui.api_delete(FakeReq({}, r.session_id.upper()))
        self.assertEqual(resp.status, 400)
        self.assertEqual(deleted, [])

    async def test_u10_settings_keep_fields_that_were_not_sent(self):
        """U10 设置只发改过的项：没带的保持现在的值（两个窗口都开着设置时，不会把对方刚改的改回去）"""
        r = self.r
        await r.set_approval("bypass")
        resp = await gui.api_save_settings(FakeReq({"daily_cap": 5}))
        self.assertTrue(json.loads(resp.text)["ok"], resp.text)
        self.assertEqual(r.s["approval_mode"], "bypass")
        self.assertEqual(r.s["daily_cap"], 5.0)

    async def test_u11_compact_right_after_opening_history(self):
        """U11 打开历史长对话后直接点“压缩”：照常压缩（以前提示“很短，不需要压缩”，其实没做）"""
        r = self.r
        r.client, r.session_id = None, "abc"
        r.items = [{"kind": "user", "text": "以前的话"}]
        await gui.on_ws_message(WS, {"type": "compact"})
        self.assertEqual(len(self.jobs), 1)

    def test_u12_context_size_from_history(self):
        """U12 打开历史对话：上下文大小按记录里最后一次请求估（以前显示 0，换模型也不提醒要多花钱）"""
        usage = {"input_tokens": 10, "cache_read_input_tokens": 120000, "cache_creation_input_tokens": 0, "output_tokens": 500}
        msgs = [SimpleNamespace(type="assistant", message={"content": [{"type": "text", "text": "hi"}], "usage": usage})]
        # 12-10 起先读整个记录（压缩前的也要），读不了才用 get_session_messages：两条路都要算对
        entries = [{"type": "assistant", "message": msgs[0].message}]
        with mock.patch.object(gui, "full_transcript", lambda sid: entries):
            gui.history_items("s1")
        self.assertEqual(gui.HIST_CTX.pop("s1"), 120510)
        with mock.patch.object(gui, "full_transcript", lambda sid: None), \
                mock.patch.object(gui, "get_session_messages", lambda sid, directory=None: msgs):
            gui.history_items("s1")
        self.assertEqual(gui.HIST_CTX.pop("s1"), 120510)


class Words(unittest.TestCase):
    def test_u7_more_errors_in_plain_chinese(self):
        """U7 超时、代理、证书、404，以及只有原文“Error code: 429”的：都翻译成中文"""
        self.assertIn("连不上", common.api_error_help("Request timed out.")[0])
        self.assertIn("请求太频繁", common.api_error_help("Error code: 429 - {'type': 'error'}")[0])
        self.assertIn("证书", common.api_error_help("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")[0])
        self.assertIn("代理", common.api_error_help("ProxyError: Unable to connect to proxy")[0])
        self.assertIn("404", common.api_error_help("Error code: 404 - not_found_error model: claude-x")[0])

    def test_u6_system_errors_in_plain_chinese(self):
        """U6 接口里意外出错：常见系统错误说人话（以前是 [Errno 28] No space left on device 这类原文）"""
        self.assertIn("磁盘满", gui.os_error_cn(OSError(28, "No space left on device")))
        e = OSError(22, "x")
        e.winerror = 32
        self.assertIn("占用", gui.os_error_cn(e))
        self.assertIn("logs", gui.os_error_cn(ValueError("x")))


class LedgerBits(unittest.TestCase):
    def setUp(self):
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)
        for p in (mock.patch.object(ledger, "USAGE_CSV", self.tmp / "usage.csv"),
                  mock.patch.object(ledger, "PENDING_CSV", self.tmp / "usage-pending.csv")):
            p.start()
            self.addCleanup(p.stop)

    def test_u32_time_with_timezone_counts(self):
        """U32 带时区的时间（别的程序写的）：换成本机时间照常算（以前和不带时区的比较出错，这一行被跳过）"""
        t = ledger.parse_time("2026-12-03T01:00:00+00:00")
        self.assertIsNone(t.tzinfo)
        self.assertEqual(t, dt.datetime(2026, 12, 3, 1, 0, tzinfo=dt.timezone.utc).astimezone().replace(tzinfo=None))
        now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        self.tmp.joinpath("usage.csv").write_text(",".join(ledger.FIELDS) + "\n" + f"{now},gui,a,3,0,0,0,0,claude-opus-5-5\n",
                                                  encoding="utf-8")
        self.assertAlmostEqual(ledger.spent_today(), 3.0)

    def test_u26_average_per_call_ignores_calibration(self):
        """U26 校准补记的差额不算一笔：“平均每笔”按真实记的算（以前 2 笔共 $15、校准后显示平均每笔 $50）"""
        ledger.record("gui", "s", 5.0)
        ledger.record("gui", "s", 10.0)
        ledger.record("adjust", "", 85.0, {}, ledger.CALIBRATION)
        t = ledger.usage_report("cycle")["totals"]
        self.assertEqual(t["calls"], 2)
        self.assertAlmostEqual(t["call_cost"], 15.0)
        self.assertAlmostEqual(t["cost"], 100.0)


class Leftovers(Base):
    """第一次修完后剩下的几条（同一天接着修）。"""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.notes = []

        async def notice(level, text, action=None, **k):
            self.notes.append(text)
        self.r.notice = notice

    async def test_g27_plan_card_says_model_and_money(self):
        """G27 批准方案后的目标接着用当前模型、开工前也没估钱：方案卡片上先写清楚（以前什么都不说）"""
        r = self.r
        r.s["goal_model"], r.model = "claude-sonnet-5-5", "claude-opus-5-5"
        seen = []

        def shortfall(new_session=False, audit=False, model=None, extra=0.0):
            seen.append(model)
            return "今天的额度只剩约 $1.00，这个目标很可能做到一半就停下"
        r.goal_shortfall = shortfall
        notes = await r.plan_goal_notes()
        self.assertEqual(seen, ["claude-opus-5-5"])           # 按真正要用的模型估，不按设置里的目标模型
        self.assertIn("中途换不了模型", notes[0])
        self.assertIn("只剩约 $1.00", notes[1])

    async def test_g27_fixed_model_no_switch_tip(self):
        """G27 模型换不了时，钱不够的提示不再建议“把目标模型换成 Sonnet”"""
        r = self.r
        r.model, r.s["daily_cap"] = "claude-opus-5-5", 1.0
        fc = {"median": 2.0, "n": 5, "costs": [1.5, 2.0, 2.5, 3.0, 1.8]}
        with mock.patch.object(ledger, "goal_forecast", lambda model, kind="": fc):
            self.assertIn("Sonnet", r.goal_shortfall())
            fixed = r.goal_shortfall(model="claude-opus-5-5")
        self.assertIn("只剩约 $1.00", fixed)
        self.assertNotIn("Sonnet", fixed)

    async def test_g30_budget_and_cap_stop_once(self):
        """G30 目标预算和每日上限同一刻到：只停一次、只说一次（以前停两次、发两条）"""
        r = self.r
        r.busy, r.last_cap_check = True, 0.0
        r.goal = r.new_goal("写报告", "")
        r.goal["spent"], r.live_cost = 9.0, 1.5
        hit = ("day", "到了每日上限 $20", "今天的额度用完了", "settings")
        with mock.patch.object(ledger, "spend_cap_hit", lambda s, extra=0.0: hit):
            await r.check_live_budget()
        self.assertEqual(len([n for n in self.notes if "停" in n]), 1)
        self.assertEqual(r.goal["status"], "budget")

    async def test_g30_double_click_stop_interrupts_once(self):
        """G30 双击“停止核对”：只中断一次（以前中断两次、排两个强制收尾）；后点的是“停止”时排着的照样清掉"""
        r = self.r
        calls = []

        class Client:
            async def interrupt(self):
                calls.append(1)
        r.client, r.busy = Client(), True
        r.queue = [{"text": "排着的", "files": [], "display": None}]
        await r.stop(user=False)
        await r.stop(user=False)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(r.queue), 1)
        await r.stop(user=True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(r.queue, [])
        self.assertTrue(r.user_stopped)


class LeftoverWords(unittest.TestCase):
    def test_g21_goal_with_internal_prefix_is_not_audit(self):
        """G21 用 /goal 打的话正好以“分头审代码：”开头：不再被当成 /audit；“仍然开始”重发的 /audit 照样是 /audit"""
        tag = gui.AUDIT_TAG
        typed = gui.goal_text_of({"text": tag + "审登录"})
        self.assertFalse(gui.is_audit(typed))
        self.assertIn("审登录", typed)
        self.assertTrue(gui.is_audit(gui.goal_text_of({"text": tag + "审登录", "force": True})))
        self.assertTrue(gui.is_audit(gui.goal_text_of({"text": "审登录", "audit": True})))

    def test_u33_model_suffix_boundary(self):
        """U33 模型名只认日期、[1m] 这类后缀：claude-sonnet-5-50 这种别的型号不当成 Sonnet 5.5（按最贵的估）"""
        self.assertEqual(common.model_key("claude-sonnet-5-5-20261101"), "claude-sonnet-5-5")
        self.assertEqual(common.model_key("claude-opus-5-5[1m]"), "claude-opus-5-5")
        self.assertEqual(common.model_key("claude-haiku-5-5"), "claude-haiku-5-5")
        self.assertIsNone(common.model_key("claude-sonnet-5-50"))
        self.assertEqual(gui.price_for("claude-sonnet-5-50"), max(common.PRICES.values(), key=lambda v: v[1]))

    def test_u23_light_mode_contrast(self):
        """U23 浅色模式：绿底、红底上的白字和白底上的绿、红、黄字，对比度都要 >= 4.5（以前 3.5 / 4.4 / 3.6）"""
        import re
        css = (common.ROOT / "app" / "gui" / "style.css").read_text(encoding="utf-8")
        root = css[css.index(":root {"):css.index("}", css.index(":root {"))]

        def lum(hexv):
            c = [int(hexv[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
            return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

        def ratio(a, b):
            x, y = sorted((lum(a), lum(b)), reverse=True)
            return (x + 0.05) / (y + 0.05)
        var = {k: v for k, v in re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", root)}
        self.assertGreaterEqual(ratio(var["ok"], var["on-ok"]), 4.5)
        self.assertGreaterEqual(ratio(var["bad"], var["on-bad"]), 4.5)
        for k in ("ok", "bad", "warn"):
            self.assertGreaterEqual(ratio(var[k], var["bg"]), 4.5, k)


if __name__ == "__main__":
    unittest.main()
