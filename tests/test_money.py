"""花钱相关：价格估算、单个对话上限、每月上限、/goal 的预算和“卡住就停”。

全部用临时账本和假的验收结果，不发任何请求。
"""

import os
import unittest
from unittest import mock

import _support
import common
import gui
import ledger


def opus_start(inp=0, read=0, write=0, out=1, model="claude-opus-5-5"):
    return mock.Mock(parent_tool_use_id=None, event={"type": "message_start", "message": {"model": model, "usage": {
        "input_tokens": inp, "cache_read_input_tokens": read, "cache_creation_input_tokens": write,
        "output_tokens": out}}})


class Prices(unittest.TestCase):
    def test_number_parsing_in_env(self):
        """.env 里的数字手改写错了也不至于打不开：写错就用默认值"""
        for raw, want in [("20", 20), ("200k", 200000), ("$1,000", 1000), ("20刀", 7), ("", 7), ("-5", 7), ("0", 7)]:
            with self.subTest(raw=raw):
                self.assertEqual(common._num(raw, 7), want)

    def test_model_prices(self):
        """价格表：带日期后缀的模型名也认得，Haiku 输入超过 10 万 token 按高一档算"""
        self.assertEqual(common.model_price("claude-haiku-5-5"), (0.10, 0.50, 0.01))
        self.assertEqual(common.model_price("claude-haiku-5-5", 150_000), (0.50, 2.50, 0.05))
        self.assertEqual(common.model_price("claude-opus-5-5-20261101"), common.PRICES["claude-opus-5-5"])
        self.assertIsNone(common.model_price("some-other-model"))
        self.assertIsNone(common.model_price(None))

    def test_settings_limits(self):
        """设置：目标预算不能超过对话上限；每月上限写错时退回每月额度；旧的审批写法能认"""
        tmp = _support.temp_dir()
        env = tmp / ".env"
        env.write_text("SESSION_BUDGET_USD=5\nGOAL_BUDGET_USD=50\nMONTHLY_CAP_USD=abc\nMONTHLY_CREDIT_USD=150\n"
                       "APPROVAL_MODE=all\n", encoding="utf-8")
        saved = dict(os.environ)
        try:
            for k in ("SESSION_BUDGET_USD", "GOAL_BUDGET_USD", "MONTHLY_CAP_USD", "MONTHLY_CREDIT_USD", "APPROVAL_MODE"):
                os.environ.pop(k, None)
            with mock.patch.object(common, "ENV_FILE", env):
                s = common.load_settings()
        finally:
            os.environ.clear()
            os.environ.update(saved)
            _support.rmtree(tmp)
        self.assertEqual((s["budget"], s["goal_budget"], s["monthly_cap"], s["approval_mode"]), (5, 5, 150, "bypass"))
        self.assertEqual(s["api_key"], "")

    def test_daily_cap_setting(self):
        """每日上限：没写默认 $20，写 0 或 off 表示不限，写错用默认值"""
        for raw, want in [(None, 20), ("0", 0), ("0.0", 0), ("$0", 0), ("off", 0), ("12.5", 12.5), ("二十", 20), ("20", 20)]:
            with self.subTest(raw=raw):
                tmp = _support.temp_dir()
                env = tmp / ".env"
                env.write_text("" if raw is None else f"DAILY_CAP_USD={raw}\n", encoding="utf-8")
                saved = dict(os.environ)
                try:
                    os.environ.pop("DAILY_CAP_USD", None)
                    with mock.patch.object(common, "ENV_FILE", env):
                        got = common.load_settings()["daily_cap"]
                finally:
                    os.environ.clear()
                    os.environ.update(saved)
                    _support.rmtree(tmp)
                self.assertEqual(got, want)


class WithTempLedger(unittest.IsolatedAsyncioTestCase):
    """每个测试一个空的临时账本，和一个干净的 Runner（对话上限 $20、每月上限 $200）。"""

    def setUp(self):
        self.tmp = _support.temp_dir()
        self.csv = self.tmp / "usage.csv"
        p = mock.patch.object(ledger, "USAGE_CSV", self.csv)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(_support.rmtree, self.tmp)
        self.r = gui.Runner()
        self.r.s.update(budget=20.0, monthly_cap=200.0, goal_budget=10.0, daily_cap=0, api_key="sk-ant-test")

    def spend_this_month(self, usd: float):
        ledger.record("gui", "earlier", usd, {}, "claude-opus-5-5")


class Limits(WithTempLedger):
    async def test_normal_message_goes_through(self):
        """没到上限：正常发"""
        self.assertIsNone(await self.r.over_limit("你好"))

    async def test_conversation_cap(self):
        """这个对话花到上限：不再发出去（交接给新对话的那句除外）"""
        self.r.cost_offset = 20.01
        self.assertEqual((await self.r.over_limit("你好"))[1], "new")
        self.assertIsNone(await self.r.over_limit(gui.HANDOFF_PROMPT))

    async def test_monthly_cap(self):
        """这个月花到上限：任何对话都不再发"""
        self.spend_this_month(200.5)
        self.assertEqual((await self.r.over_limit("你好"))[1], "settings")
        self.assertEqual((await self.r.over_limit(gui.HANDOFF_PROMPT))[1], "settings")

    async def test_daily_cap(self):
        """今天花到每日上限：不再发，并告诉你明天会恢复；每日上限是 0 时不限"""
        self.spend_this_month(5.5)
        self.assertIsNone(await self.r.over_limit("你好"))
        self.r.s["daily_cap"] = 5.0
        text, action = await self.r.over_limit("你好")
        self.assertIn("今天", text)
        self.assertIn("明天", text)
        self.assertEqual(action, "settings")

    async def test_goal_that_hits_the_cap_does_not_stay_active(self):
        """目标一开始就碰到花费上限：标记为停下，不会一直显示“进行中”"""
        self.r.s["daily_cap"] = 1.0
        self.spend_this_month(1.2)
        self.r.goal = {"text": "t", "status": "active", "rounds": 0, "max": 10, "reason": "", "budget": 5.0,
                       "spent": 0.0, "stall": 0, "last_gap": ""}
        await self.r._turn("做点事")
        self.assertEqual(self.r.goal["status"], "stopped")
        self.assertTrue(any(i["kind"] == "notice" and "今天" in i["text"] for i in self.r.items))

    def test_budget_handed_to_the_claude_program(self):
        """交给 Claude 程序的花费上限：对话、本月、今天剩下的额度里取最少的"""
        self.assertAlmostEqual(self.r.cli_budget_left(), 20.0)
        self.r.s["daily_cap"] = 5.0
        self.assertAlmostEqual(self.r.cli_budget_left(), 5.0)
        self.spend_this_month(3.0)
        self.assertAlmostEqual(self.r.cli_budget_left(), 2.0)
        self.r.cost_offset = 19.5
        self.assertAlmostEqual(self.r.cli_budget_left(), 0.5)


class LiveCost(WithTempLedger):
    async def test_estimate_while_streaming(self):
        """边干边算钱：输入、缓存读、输出都按价格表算"""
        await self.r.track_live_cost(opus_start(inp=2000, read=20000, out=1))
        await self.r.track_live_cost(mock.Mock(parent_tool_use_id=None,
                                               event={"type": "message_delta", "usage": {"output_tokens": 500}}))
        self.assertAlmostEqual(self.r.live_cost, (2000 * 4 + 20000 * 0.2 + 500 * 20) / 1e6)

    async def test_helper_cache_writes_use_5_minute_price(self):
        """帮手（子任务）的缓存写入按 5 分钟的 1.25 倍算"""
        ev = opus_start(write=1000, out=0, model="claude-haiku-5-5")
        ev.parent_tool_use_id = "helper-1"
        await self.r.track_live_cost(ev)
        self.assertAlmostEqual(self.r.live_cost, 1000 * 0.10 * 1.25 / 1e6)

    async def test_each_request_is_recorded(self):
        """每次模型请求都记一条明细：模型、各类 token、首字时间、结束时间；缓存写按真实的 1 小时 / 5 分钟档位算钱"""
        ev = opus_start(inp=100, read=1000, write=3849, out=1)
        ev.event["message"]["usage"]["cache_creation"] = {"ephemeral_1h_input_tokens": 3849, "ephemeral_5m_input_tokens": 0}
        await self.r.track_live_cost(ev)
        await self.r.track_live_cost(mock.Mock(parent_tool_use_id=None, event={"type": "content_block_delta", "delta": {}}))
        await self.r.track_live_cost(mock.Mock(parent_tool_use_id=None, event={
            "type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 200}}))
        await self.r.track_live_cost(mock.Mock(parent_tool_use_id=None, event={"type": "message_stop"}))
        r = self.r.live_reqs[0]
        self.assertEqual((r["model"], r["who"], r["in"], r["cr"], r["cw"], r["out"], r["stop"]),
                         ("claude-opus-5-5", "main", 100, 1000, 3849, 200, "end_turn"))
        self.assertIsNotNone(r["first"])
        self.assertIsNotNone(r["t1"])
        expect = (100 * 4 + 3849 * 4 * 2.0 + 1000 * 0.2 + 200 * 20) / 1e6       # 1 小时缓存写 = 输入价 × 2
        self.assertAlmostEqual(self.r.live_cost, expect)

    async def test_stopped_request_is_still_counted(self):
        """你点停止时没跑完的请求：Claude 程序的累计花费不算它，但 API 照样收。输入按开始时报告的算，输出按已经流出来的字数估"""
        ev = opus_start(inp=10, read=40_000, write=500, out=1)
        await self.r.track_live_cost(ev)
        await self.r.track_live_cost(mock.Mock(parent_tool_use_id=None, event={
            "type": "content_block_delta", "delta": {"type": "text_delta", "text": "字" * 300}}))
        # 被打断时 Claude 程序也会发“消息结束”，但没有停下的原因（实测）：照样算没跑完
        await self.r.track_live_cost(mock.Mock(parent_tool_use_id=None, event={"type": "message_stop"}))
        done = opus_start(inp=1, read=100, write=0, out=1)               # 一次早就跑完的请求（有停下的原因）：不补记
        self.r.live_reqs.insert(0, {**self.r.live_reqs[0], "in": 1, "cr": 100, "cw": 0, "t1": 1.0, "stop": "tool_use"})
        lost = gui.unfinished_cost(self.r.live_reqs)
        p_in, p_out, p_cr = 4.0, 20.0, 0.2
        self.assertAlmostEqual(lost, (10 * p_in + 500 * p_in * gui.cache_write_mult() + 40_000 * p_cr + 100 * p_out) / 1e6)
        del done

    def test_request_report(self):
        """请求明细：每行的命中率、首字延迟、速度；汇总的钱花在哪、缓存省了多少"""
        p = common.model_price("claude-haiku-5-5")
        reqs = [{"model": "claude-haiku-5-5", "who": "helper", "in": 50, "cr": 900, "cw": 50, "w1h": None, "w5m": 50,
                 "out": 100, "t0": 10.0, "first": 10.8, "t1": 12.8, "stop": "tool_use", "p": p}]
        rep = gui.req_report(reqs)
        row = rep["rows"][0]
        self.assertEqual(rep["count"], 1)
        self.assertAlmostEqual(row["hit"], 0.9)
        self.assertAlmostEqual(row["ttft"], 0.8)
        self.assertAlmostEqual(row["tps"], 50.0)                                # 100 token / 2 秒
        self.assertAlmostEqual(rep["parts"]["cw"], 50 * 0.10 * 1.25 / 1e6)      # 5 分钟缓存写 = 输入价 × 1.25
        self.assertAlmostEqual(rep["saved"], 900 * (0.10 - 0.01) / 1e6)
        self.assertAlmostEqual(row["cost"], sum(rep["parts"].values()), places=9)

    async def test_goal_stops_when_budget_is_used_up(self):
        """目标花到预算：马上停下来，并提示可以点“继续目标”"""
        stops = []

        async def fake_stop(user=True):
            stops.append(1)
            self.assertFalse(user, "预算到了是程序停的，不能当成你点的停止（会清掉排着的目标）")
        self.r.stop = fake_stop
        self.r.goal = {"text": "t", "status": "active", "rounds": 0, "max": 10, "reason": "", "budget": 0.05,
                       "spent": 0.0, "stall": 0, "last_gap": ""}
        await self.r.track_live_cost(opus_start(inp=2000))         # $0.008，还没到
        self.assertEqual(self.r.goal["status"], "active")
        await self.r.track_live_cost(opus_start(inp=20000))        # 再加 $0.08，超过 $0.05
        await gui.asyncio.sleep(0)
        self.assertEqual(self.r.goal["status"], "budget")
        self.assertEqual(stops, [1])
        self.assertTrue(any(i["kind"] == "notice" for i in self.r.items))


class GoalJudge(WithTempLedger):
    """Agent 每次想停下时，按验收结果决定：完成 / 接着干 / 停下。"""

    GAP = {"status": "continue", "reason": "还缺一张按月份汇总的柱状图", "next": "画图"}

    def setUp(self):
        super().setUp()
        p = mock.patch.object(gui.snapshots, "changed_files", lambda base="", limit=20: [])
        p.start()
        self.addCleanup(p.stop)
        self.verdicts = []
        self.r.judge_goal = lambda *a, **k: self.verdicts.pop(0)
        self.r.busy = True

    def goal(self, **kw):
        self.r.goal = {"text": "t", "status": "active", "rounds": 0, "max": 10, "reason": "", "budget": 5.0,
                       "spent": 0.0, "stall": 0, "last_gap": "", **kw}

    async def stop_once(self):
        res = await self.r.on_stop({"last_assistant_message": "做了一部分"}, None, None)
        return res.get("decision", "stop")

    async def test_done(self):
        """验收通过：停下，目标标记为完成"""
        self.goal()
        self.verdicts = [{"status": "done", "reason": "已验证"}]
        self.assertEqual(await self.stop_once(), "stop")
        self.assertEqual(self.r.goal["status"], "done")

    async def test_not_done_keeps_going(self):
        """还差东西：让它接着干，并告诉它差什么"""
        self.goal()
        self.verdicts = [dict(self.GAP)]
        res = await self.r.on_stop({"last_assistant_message": "x"}, None, None)
        self.assertEqual(res["decision"], "block")
        self.assertIn("柱状图", res["reason"])
        self.assertEqual(self.r.goal["rounds"], 1)

    async def test_stuck_on_the_same_thing_stops(self):
        """连续 3 次卡在同一件事：停下，不白花钱"""
        self.goal()
        self.verdicts = [dict(self.GAP), dict(self.GAP, reason="还缺按月份汇总的柱状图"), dict(self.GAP)]
        self.assertEqual([await self.stop_once() for _ in range(3)], ["block", "block", "stop"])
        self.assertEqual(self.r.goal["status"], "stalled")

    async def test_different_gaps_are_not_stuck(self):
        """每次差的东西不一样：不算卡住"""
        self.goal()
        self.verdicts = [dict(self.GAP), {"status": "continue", "reason": "文件还没有读回验证"},
                         {"status": "done", "reason": "已验证"}]
        self.assertEqual([await self.stop_once() for _ in range(3)], ["block", "block", "stop"])
        self.assertEqual(self.r.goal["status"], "done")

    async def test_near_goal_budget_stops(self):
        """花到目标预算的 90%：不再继续"""
        self.goal(budget=1.0, spent=0.95)
        self.verdicts = [dict(self.GAP)]
        self.assertEqual(await self.stop_once(), "stop")
        self.assertEqual(self.r.goal["status"], "budget")

    async def test_monthly_cap_stops_goal(self):
        """这个月花到上限：目标也停下"""
        self.spend_this_month(201)
        self.goal()
        self.verdicts = [dict(self.GAP)]
        self.assertEqual(await self.stop_once(), "stop")
        self.assertEqual(self.r.goal["status"], "budget")

    async def test_daily_cap_stops_goal(self):
        """今天花到每日上限：目标也停下，原因写清楚"""
        self.r.s["daily_cap"] = 1.0
        self.spend_this_month(1.1)
        self.goal()
        self.verdicts = [dict(self.GAP)]
        self.assertEqual(await self.stop_once(), "stop")
        self.assertEqual(self.r.goal["status"], "budget")
        self.assertIn("每日", self.r.goal["reason"])

    async def test_needs_user(self):
        """需要你回答问题：停下来等你"""
        self.goal()
        self.verdicts = [{"status": "needs_user", "reason": "要用哪个月的数据？"}]
        self.assertEqual(await self.stop_once(), "stop")
        self.assertEqual(self.r.goal["status"], "waiting")

    async def test_round_limit(self):
        """继续的次数用完：停下"""
        self.goal(rounds=10)
        self.verdicts = [dict(self.GAP)]
        self.assertEqual(await self.stop_once(), "stop")
        self.assertEqual(self.r.goal["status"], "stopped")

    async def test_judge_error_stops(self):
        """验收本身出错（比如断网）：停下，不会一直空转"""
        self.goal()

        def broken(*a, **k):
            raise ConnectionError("network down")
        self.r.judge_goal = broken
        self.assertEqual(await self.stop_once(), "stop")
        self.assertEqual(self.r.goal["status"], "stopped")

    async def test_user_pressed_stop(self):
        """你点了停止：不验收、不继续"""
        self.goal()
        self.r.interrupted = True
        self.assertEqual(await self.stop_once(), "stop")
        self.assertEqual(self.r.goal["status"], "active")
        self.assertEqual(self.verdicts, [])


class BatchPrice(unittest.TestCase):
    def test_haiku_long_prompt_in_a_batch(self):
        """批量处理按每条请求的输入长度取价格档（Haiku 超过 10 万 token 整条按高一档），再打五折"""
        import batch
        u = mock.Mock(input_tokens=120_000, output_tokens=1000, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        self.assertAlmostEqual(batch.batch_price("claude-haiku-5-5", u), (120_000 * 0.50 + 1000 * 2.50) / 1e6 * 0.5)
        u.input_tokens = 5000
        self.assertAlmostEqual(batch.batch_price("claude-haiku-5-5", u), (5000 * 0.10 + 1000 * 0.50) / 1e6 * 0.5)
        self.assertIsNone(batch.batch_price("gpt-x", u))


class ResumedCost(unittest.IsolatedAsyncioTestCase):
    """接着旧对话时，Claude 程序会恢复这个对话的累计花费，之后报告的累计数接着往上加（实测）：只记新增的部分。"""

    SID = "87d09195-1111-2222-3333-444444444444"

    def setUp(self):
        import json
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)
        proj = self.tmp / "projects" / "C--ws"
        proj.mkdir(parents=True)
        mu = lambda c, i: {"claude-haiku-5-5": {"inputTokens": i, "outputTokens": 10, "cacheReadInputTokens": 0,  # noqa: E731
                                                "cacheCreationInputTokens": 0, "costUSD": c, "webSearchRequests": 0}}
        lines = [json.dumps({"type": "user"}), json.dumps({"type": "cost-state", "sessionId": self.SID, "totalCostUSD": 0.1,
                                                            "modelUsage": mu(0.1, 100)}),
                 json.dumps({"type": "cost-state", "sessionId": self.SID, "totalCostUSD": 0.393283,
                             "modelUsage": mu(0.393283, 337555)})]
        (proj / f"{self.SID}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.projects = self.tmp / "projects"

    def test_reads_the_last_cost_state(self):
        total, usage = ledger.restored_cost(self.SID, self.projects)
        self.assertEqual(total, 0.393283)
        self.assertEqual(usage["claude-haiku-5-5"]["inputTokens"], 337555)
        self.assertIsNone(ledger.restored_cost("00000000-0000-0000-0000-000000000000", self.projects))
        self.assertIsNone(ledger.restored_cost("../../evil", self.projects))      # 不是对话 id：不去找文件
        self.assertIsNone(ledger.restored_cost(None, self.projects))

    async def test_reconnect_counts_only_new_spend(self):
        """重新连接（换上下文大小、思考强度、从历史里打开……）后的第一轮：只记这一轮新花的，不把之前的再记一遍"""
        class FakeClient:
            def __init__(self, options=None):
                pass

            async def connect(self):
                pass
        r = gui.Runner()
        r.session_id, r.cost_offset, r.cost_seen = self.SID, 0.0, 0.393283     # 上一个进程报告的累计
        real = ledger.restored_cost
        with mock.patch.object(gui, "ClaudeSDKClient", FakeClient),                 mock.patch.object(gui.ledger, "restored_cost", lambda sid: real(sid, self.projects)):
            await r._connect()
        self.assertAlmostEqual(r.cost_seen, 0.393283)
        self.assertAlmostEqual(r.cost_offset, 0.0)
        total = 0.393598                                       # 新进程报告的累计：接着恢复的数往上加
        delta = total - r.cost_seen if total >= r.cost_seen else total
        self.assertAlmostEqual(delta, 0.000315, places=6)
        new_usage = {"claude-haiku-5-5": {"inputTokens": 337557, "outputTokens": 12, "cacheReadInputTokens": 0,
                                          "cacheCreationInputTokens": 0, "costUSD": 0.393598, "webSearchRequests": 0}}
        d = ledger.model_deltas(r.model_prev, new_usage)["claude-haiku-5-5"]
        self.assertEqual(d["input"], 2)
        self.assertAlmostEqual(d["cost"], 0.000315, places=6)
        self.assertAlmostEqual(r.cost_offset + total, 0.393598)  # 这个对话一共花的，不翻倍

    async def test_new_process_without_restore_still_counts(self):
        """新对话（没有可恢复的记录）：从 0 开始，之前的留在 offset 里"""
        class FakeClient:
            def __init__(self, options=None):
                pass

            async def connect(self):
                pass
        r = gui.Runner()
        r.session_id, r.cost_offset, r.cost_seen = None, 0.0, 0.25
        with mock.patch.object(gui, "ClaudeSDKClient", FakeClient):
            await r._connect()
        self.assertEqual((r.cost_offset, r.cost_seen), (0.25, 0.0))


if __name__ == "__main__":
    unittest.main()
