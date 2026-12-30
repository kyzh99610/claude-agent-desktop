"""/audit 分头审代码（2026-12-02）：还是一个目标，只是开头的说明换成“分角度同时派审查员、再派一个推翻‘没问题’”。

为什么做：11-30、12-01 让助手一个人从头审自己旧版代码，已知问题 21 个只完整找到 6 个（报出来的 31 条 0 条错）；
12-01 晚上按方面分给 4 个同时审，找出的真问题明显多。
"""

import json
import unittest
from unittest import mock

import _support
import common
import gui
import ledger
import test_money as tm

TAG = gui.AUDIT_TAG


class Reviewer(unittest.TestCase):
    def setUp(self):
        self.s = common.load_settings()

    def test_reviewer_agent(self):
        """审查员：默认 Sonnet、高思考档；能写小脚本、能跑命令；设置里换模型就跟着换"""
        a = common.build_agents(dict(self.s, reviewer_model=""))["reviewer"]
        self.assertEqual(a.model, common.REVIEWER_DEFAULT)
        self.assertEqual(a.effort, "high")
        self.assertIn("Write", a.tools)
        self.assertNotIn("Edit", a.tools)            # 不改被审的代码：只写新的实验脚本
        self.assertIn(common.SHELL_TOOL, a.tools)
        self.assertIn("checked, no problem", a.prompt)
        opus = common.build_agents(dict(self.s, reviewer_model="claude-opus-5-5"))["reviewer"]
        self.assertEqual(opus.model, "claude-opus-5-5")

    def test_sandbox_gives_it_powershell(self):
        """开着沙盒（没有 Git Bash）：审查员和别的帮手一样用 PowerShell"""
        a = common.build_agents(self.s, "PowerShell")["reviewer"]
        self.assertIn("PowerShell", a.tools)
        self.assertNotIn("Bash", a.tools)

    def test_default_setting(self):
        with mock.patch.dict(common.os.environ, {}, clear=False):
            common.os.environ.pop("REVIEWER_MODEL", None)
            self.assertEqual(common.load_settings()["reviewer_model"], common.REVIEWER_DEFAULT)

    def test_setting_is_saved_and_reconnects(self):
        """更多设置里能选审查员模型（只认模型列表里的）；改了以后下一句话重新连接，Claude 程序才拿到新的审查员"""
        self.assertEqual(gui.more_settings_env({"reviewer_model": "claude-opus-5-5"}), {"REVIEWER_MODEL": "claude-opus-5-5"})
        self.assertIsInstance(gui.more_settings_env({"reviewer_model": "gpt-9"}), str)
        r = gui.Runner()
        before = r.wanted_params()
        r.s["reviewer_model"] = "claude-opus-5-5"
        self.assertTrue(r.wanted_params() != before)
        self.assertIn("reviewer_model", gui.settings_json(r.s)["more"])


class Text(unittest.TestCase):
    def test_tag_added_once(self):
        """网页发 audit 标记：加上开头；钱不够点“仍然开始”时网页原样发回加过开头的，不再加一次；普通目标不变"""
        self.assertEqual(gui.goal_text_of({"text": " 审登录 ", "audit": True}), TAG + "审登录")
        self.assertEqual(gui.goal_text_of({"text": TAG + "审登录", "force": True}), TAG + "审登录")
        self.assertEqual(gui.goal_text_of({"text": TAG + "审登录", "audit": True}), TAG + "审登录")
        self.assertEqual(gui.goal_text_of({"text": "写报告"}), "写报告")
        self.assertEqual(gui.goal_text_of({"text": "   ", "audit": True}), "")
        self.assertEqual(gui.goal_text_of({"text": TAG + "  "}), "")

    def test_prompt_and_display(self):
        """/audit：模型拿到分头审的说明（里面是你的原话、不带内部开头）；对话和排队栏里显示 /audit 你的原话"""
        p = gui.goal_prompt(TAG + "审一下 app 的记账")
        self.assertTrue(p.startswith("目标：审一下 app 的记账\n"))
        for must in ("subagent_type 都填 reviewer", "推翻", "跨文件", "没实测", "同一条回复里一次发出几个"):
            self.assertIn(must, p)
        self.assertNotIn(TAG, p)
        self.assertEqual(gui.goal_display(TAG + "审一下"), "/audit 审一下")
        self.assertEqual(gui.goal_prompt("写报告"), gui.GOAL_PROMPT.format(goal="写报告"))
        self.assertEqual(gui.goal_display("写报告"), "/goal 写报告")

    def test_queue_label(self):
        self.assertEqual(gui.queue_label({"text": TAG + "审登录", "goal": True}), "/audit 审登录")
        self.assertEqual(gui.queue_label({"text": "写报告", "goal": True}), "/goal 写报告")
        long = gui.queue_label({"text": TAG + "很长" * 80, "goal": True})
        self.assertTrue(long.startswith("/audit ") and len(long) <= 61, long)


class Flow(tm.WithTempLedger):
    def setUp(self):
        super().setUp()
        self.jobs = []

        def start_job(coro):
            loc = coro.cr_frame.f_locals
            self.jobs.append((loc.get("prompt"), loc.get("display")))
            coro.close()
            self.r.busy = True
        self.r.start_job = start_job
        p = mock.patch.object(gui.snapshots, "head", lambda: "abc")
        p.start()
        self.addCleanup(p.stop)

    async def test_start_goal_uses_audit_prompt(self):
        await self.r.start_goal(TAG + "审记账")
        prompt, display = self.jobs[-1]
        self.assertIn("subagent_type 都填 reviewer", prompt)
        self.assertEqual(display, "/audit 审记账")
        self.assertEqual(self.r.goal["text"], TAG + "审记账")     # 继续目标、验收都带着它

    async def test_ws_starts_or_queues_an_audit(self):
        """不忙：按 /audit 开始，开工前估钱只跟以前的 /audit 比；忙：排进队里，排队栏显示 /audit"""
        ws = mock.Mock(send_str=mock.AsyncMock())
        seen = []

        def shortfall(new_session=False, audit=False):
            seen.append(audit)
            return None
        started = []

        async def start_goal(text, short_cache=False):
            started.append(text)
        self.r.goal_shortfall, self.r.start_goal = shortfall, start_goal
        with mock.patch.object(gui, "RUNNER", self.r):
            await gui.on_ws_message(ws, {"type": "goal", "text": "审记账", "audit": True})
            self.assertEqual(started, [TAG + "审记账"])
            self.assertEqual(seen, [True])
            self.r.busy = True
            await gui.on_ws_message(ws, {"type": "goal", "text": "审安全", "audit": True})
        self.assertEqual(self.r.queue[-1]["text"], TAG + "审安全")
        self.assertEqual(gui.queue_label(self.r.queue[-1]), "/audit 审安全")

    async def test_queued_audit_checks_audit_costs(self):
        seen = []

        def shortfall(new_session=False, audit=False):
            seen.append((new_session, audit))
            return None
        self.r.goal_shortfall = shortfall
        with mock.patch.object(self.r, "new_chat", mock.AsyncMock()), \
                mock.patch.object(self.r, "start_goal", mock.AsyncMock()) as sg:
            await self.r.start_queued_goal(TAG + "审界面")
        self.assertEqual(seen, [(True, True)])
        sg.assert_called_once()


class Forecast(tm.WithTempLedger):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(ledger, "GOALS_LOG", self.tmp / "goals.jsonl")
        p.start()
        self.addCleanup(p.stop)

    def test_audits_have_their_own_forecast(self):
        """/audit 贵得多：一般目标的估算不算它们，/audit 只跟 /audit 比"""
        for i, c in enumerate((1.0, 1.2, 1.4)):
            ledger.record_goal({"id": f"g{i}", "t": i, "model": "claude-opus-5-5", "status": "done", "cost": c})
        for i, c in enumerate((8.0, 9.0)):
            ledger.record_goal({"id": f"a{i}", "t": 10 + i, "model": "claude-opus-5-5", "status": "done", "cost": c,
                                "kind": "audit"})
        self.assertEqual(ledger.goal_forecast("claude-opus-5-5")["costs"], [1.0, 1.2, 1.4])
        self.assertIsNone(ledger.goal_forecast("claude-opus-5-5", kind="audit"))     # 不到 3 个不估
        ledger.record_goal({"id": "a2", "t": 20, "model": "claude-opus-5-5", "status": "done", "cost": 10.0, "kind": "audit"})
        self.assertEqual(ledger.goal_forecast("claude-opus-5-5", kind="audit")["median"], 9.0)

    async def test_finished_audit_is_recorded_as_audit(self):
        g = self.r.new_goal(TAG + "审记账", "")
        g.update(status="done", spent=7.5)
        await self.r.goal_ended(g)
        rows = [json.loads(x) for x in (self.tmp / "goals.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        mine = [x for x in rows if x.get("id") == g["id"]]
        self.assertEqual(mine[-1].get("kind"), "audit")
        g2 = self.r.new_goal("写报告", "")
        g2.update(status="done", spent=1.0)
        await self.r.goal_ended(g2)
        rows = [json.loads(x) for x in (self.tmp / "goals.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        self.assertNotIn("kind", [x for x in rows if x.get("id") == g2["id"]][-1])


class Page(unittest.TestCase):
    def test_command_in_the_page(self):
        js = (common.ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("cmd: '/audit'", js)
        self.assertIn("'/审代码': '/audit'", js)
        self.assertIn("type: 'goal', text: task, audit: true", js)
        self.assertNotIn("startsWith('/') && !attachments.length", js)   # 带着附件的命令也是命令，不当普通的话发
        self.assertIn("moreSel('reviewer_model'", js)


if __name__ == "__main__":
    unittest.main()
