"""花钱相关：价格估算、单个对话上限、每月上限、/goal 的预算和“卡住就停”。

全部用临时账本和假的验收结果，不发任何请求。
"""

import json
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


def helper_msg(mid, out=100, read=10000, model="claude-sonnet-5-5", parent="toolu_checker"):
    """帮手（子代理）的一段完整消息：不发流式数据，用量带在消息里；同一次请求的几段内容编号和用量一样"""
    return gui.AssistantMessage(content=[], model=model, parent_tool_use_id=parent, message_id=mid, usage={
        "input_tokens": 5, "cache_read_input_tokens": read, "cache_creation_input_tokens": 0, "output_tokens": out})


class LiveCost(WithTempLedger):
    async def test_helper_requests_are_counted_once(self):
        """帮手的花费也算进本轮实时花费（实测：核对员花的钱以前漏算了一大半）；同一次请求的几段只算一次，输出变多补差价"""
        await self.r.handle(helper_msg("m1"), "", 0)
        one = self.r.live_cost
        self.assertGreater(one, 0)
        await self.r.handle(helper_msg("m1"), "", 0)                 # 同一次请求的下一段内容
        self.assertAlmostEqual(self.r.live_cost, one)
        await self.r.handle(helper_msg("m1", out=1100), "", 0)       # 输出多了 1000 token：只补这部分
        self.assertAlmostEqual(self.r.live_cost, one + 1000 * gui.price_for("claude-sonnet-5-5")[1] / 1e6)
        await self.r.handle(helper_msg("m2"), "", 0)                 # 另一次请求
        self.assertAlmostEqual(self.r.live_cost, 2 * one + 1000 * gui.price_for("claude-sonnet-5-5")[1] / 1e6)

    def write_sub_transcript(self, sid, aid, rows):
        d = gui.SUB_PROJECTS / "proj" / sid / "subagents"
        d.mkdir(parents=True, exist_ok=True)
        with (d / f"agent-{aid}.jsonl").open("w", encoding="utf-8") as f:
            f.write('{"type": "user", "message": {"content": "核对"}}\n')
            f.write("not json\n")
            for mid, read, out in rows:
                f.write(json.dumps({"type": "assistant", "message": {"id": mid, "model": "claude-sonnet-5-5", "usage": {
                    "input_tokens": 5, "cache_read_input_tokens": read, "cache_creation_input_tokens": 0,
                    "output_tokens": out}}}) + "\n")

    def agent_done(self, aid, read=None, out=None):
        usage = None if read is None else {"input_tokens": 5, "cache_read_input_tokens": read,
                                           "cache_creation_input_tokens": 0, "output_tokens": out}
        return gui.UserMessage(content=[gui.ToolResultBlock(tool_use_id="toolu_checker", content="完成")],
                               tool_use_result={"agentId": aid, "usage": usage, "resolvedModel": "claude-sonnet-5-5"})

    @staticmethod
    def sonnet(read, out):
        return gui.req_cost({"model": "claude-sonnet-5-5", "who": "helper", "in": 5, "cr": read, "cw": 0, "out": out,
                             "p": gui.price_for("claude-sonnet-5-5", read + 5)})

    async def test_helper_output_is_settled_from_its_transcript(self):
        """帮手的流式消息里输出 token 只有半截（实测）：帮手做完时按它的记录文件补准；
        最后一次请求还没写进记录文件（实测），按结果里带的用量补"""
        self.r.session_id = "s1"
        await self.r.handle(helper_msg("m1", read=10000, out=16), "", 0)    # 流里看到的：半截
        await self.r.handle(helper_msg("m2", read=11000, out=3), "", 0)
        self.write_sub_transcript("s1", "a1", [("m1", 10000, 99), ("m1", 10000, 99), ("m2", 11000, 242)])
        await self.r.handle(self.agent_done("a1", read=12000, out=1691), "", 0)
        want = self.sonnet(10000, 99) + self.sonnet(11000, 242) + self.sonnet(12000, 1691)
        self.assertAlmostEqual(self.r.live_cost, want)
        await self.r.handle(self.agent_done("a1", read=12000, out=1691), "", 0)   # 重复的结果不重复算
        self.assertAlmostEqual(self.r.live_cost, want)

    async def test_last_request_already_in_transcript_is_not_added_twice(self):
        """结果里的最后一次请求已经在记录文件里（或在流里见过）：认出是同一次，不重复算"""
        self.r.session_id = "s3"
        await self.r.handle(helper_msg("m1", read=10000, out=24), "", 0)
        self.write_sub_transcript("s3", "a3", [("m1", 10000, 1691)])
        await self.r.handle(self.agent_done("a3", read=10000, out=1691), "", 0)
        self.assertAlmostEqual(self.r.live_cost, self.sonnet(10000, 1691))

    async def test_helper_settled_from_result_without_transcript(self):
        """找不到记录文件：按结果里带的最后一次请求用量补（补在流里见过的那次请求上，不重复算）"""
        self.r.session_id = "s2"
        await self.r.handle(helper_msg("m1", out=24), "", 0)
        await self.r.handle(self.agent_done("a2", read=10000, out=1691), "", 0)
        self.assertAlmostEqual(self.r.live_cost, self.sonnet(10000, 1691))

    def test_sub_usage_rejects_odd_ids(self):
        """记录文件名来自 Claude 程序的结果：编号不像编号（带路径符号）就不去找"""
        self.assertEqual(gui.sub_usage("../x", "a1"), [])
        self.assertEqual(gui.sub_usage("s1", "a/../b"), [])

    async def test_streamed_requests_are_not_counted_twice(self):
        """要是哪天帮手也发流式数据了：已经按流式算过的请求，完整消息来了不再算"""
        ev = opus_start(inp=2000)
        ev.event["message"]["id"] = "m9"
        await self.r.track_live_cost(ev)
        before = self.r.live_cost
        await self.r.handle(helper_msg("m9", model="claude-opus-5-5"), "", 0)
        self.assertAlmostEqual(self.r.live_cost, before)
        await self.r.handle(helper_msg(None), "", 0)                 # 没有编号的不算（算不准是不是重复）
        self.assertAlmostEqual(self.r.live_cost, before)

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


class GoalStopBase(WithTempLedger):
    """验收用的准备：假的验收结果、假的文件清单。"""

    GAP = {"status": "continue", "reason": "还缺一张按月份汇总的柱状图", "next": "画图"}

    def setUp(self):
        super().setUp()
        p = mock.patch.object(gui.snapshots, "changed_files", lambda base="", limit=20, first="", since=0.0: [])
        p.start()
        self.addCleanup(p.stop)
        self.verdicts = []
        self.r.judge_goal = lambda *a, **k: self.verdicts.pop(0)
        self.r.busy = True
        self.r.s["verify_goals"] = False        # 验收本身的规则；验收后的核对在 GoalVerify 里测

    def goal(self, **kw):
        self.r.goal = {"text": "t", "status": "active", "rounds": 0, "max": 10, "reason": "", "budget": 5.0,
                       "spent": 0.0, "stall": 0, "last_gap": "", **kw}

    async def stop_once(self):
        res = await self.r.on_stop({"last_assistant_message": "做了一部分"}, None, None)
        return res.get("decision", "stop")


class GoalJudge(GoalStopBase):
    """Agent 每次想停下时，按验收结果决定：完成 / 接着干 / 停下。"""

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

    async def test_card_says_it_in_plain_words(self):
        """卡片上给你看大白话（say），模型拿到的是细的理由，还被提醒别跟你讲内部机制"""
        self.goal()
        self.verdicts = [dict(self.GAP, reason="文件清单里没有 output/报告.md，汇报只说写好了，证据不足", say="还没看到报告文件，让它再确认一下")]
        res = await self.r.on_stop({"last_assistant_message": "x"}, None, None)
        card = next(i for i in self.r.items if i["kind"] == "goal" and i["status"] == "continue")["text"]
        self.assertIn("还没看到报告文件", card)
        self.assertNotIn("文件清单", card)
        self.assertIn("文件清单里没有", res["reason"])
        self.assertIn("不要提验收员", res["reason"])
        self.assertEqual(self.r.goal["reason"], "还没看到报告文件，让它再确认一下")
        self.assertIn("say", gui.GOAL_JUDGE_SCHEMA["required"])

    def test_titles_are_cleaned(self):
        """Haiku 起的标题偶尔带格式（侧边栏实际见过），显示前去掉"""
        for raw, want in (("**标题：DemoGame2建材审查**", "DemoGame2建材审查"), ("会话标题：船只渡海审查", "船只渡海审查"),
                          ("瘟疫审查标题", "瘟疫审查"), ("**审查世界格子与模拟主循环**", "审查世界格子与模拟主循环"),
                          ("改标题", "改标题"), ("“记账网页”。", "记账网页"), ("Title: 周报\n", "周报")):
            self.assertEqual(gui.clean_title(raw), want, raw)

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


class GoalVerify(GoalStopBase):
    """验收通过后：让主模型派核对员逐条核对成品；钱不够、关掉了就不核对；核对的结果分得清。"""

    def setUp(self):
        super().setUp()
        self.r.s["verify_goals"] = True
        self.r.s["verify_mode"] = "standard"     # 大多数用例测标准核对；深度核对、钱不够时改用标准，单独测

    async def test_done_then_verify(self):
        """验收通过：目标算完成，但先不停，让它派核对员（checker）核对；再想停下时直接停，不再验收"""
        self.goal()
        self.verdicts = [{"status": "done", "reason": "报告已写好。"}]
        res = await self.r.on_stop({"last_assistant_message": "报告在 output/a.md"}, None, None)
        card = next(i for i in self.r.items if i["kind"] == "goal")
        self.assertIn("报告已写好。接着看", card["text"])           # 验收理由自带句号时不会出现“。。”
        self.assertIn("有就请核对员", card["text"])
        self.assertEqual(res["decision"], "block")
        self.assertIn("checker", res["reason"])
        self.assertIn("不需要核对", res["reason"])          # 没有可核对的结论时允许跳过
        self.assertIn("Edit 工具一处一处改", res["reason"])   # 实测用正则脚本批量替换会留下 \1 残文
        self.assertIn("同时派三个核对员", res["reason"])       # Haiku 核对员：三个各自核对全部条目，合起来多抓不少
        self.assertIn("先自己打开它引的那几行", res["reason"])  # 核对员也会说错：被标出来的条目主模型都要自己看
        self.assertNotIn(gui.CHECKERS_MARK, res["reason"])
        self.assertEqual(self.r.goal["status"], "done")    # 核对中途停下，成品也算做完了
        self.assertEqual(self.r.goal["verify"], "running")
        self.assertEqual(await self.stop_once(), "stop")   # 核对完再停：不再验收（verdicts 已经空了，再验收会出错）
        self.assertEqual(self.r.goal["status"], "done")

    def test_checker_count_follows_the_model(self):
        """核对员是 Haiku 就同时派三个、各自核对全部；换成贵的模型只派一个，条目多才分批"""
        self.assertIn("同时派三个核对员", gui.checker_dispatch({}))
        self.assertIn("同时派三个核对员", gui.checker_dispatch({"checker_model": "claude-haiku-5-5"}))
        one = gui.checker_dispatch({"checker_model": "claude-sonnet-5-5"})
        self.assertNotIn("三个", one)
        self.assertIn("分成几批", one)
        self.assertIn("deep_checker", gui.checker_dispatch({"verify_mode": "deep"}))   # 设置里选了深度核对
        self.assertIn("deep_checker", gui.checker_dispatch({}, deep=True))             # /review 深度
        self.assertNotIn("deep_checker", gui.checker_dispatch({"verify_mode": "deep"}, deep=False))

    async def test_review_command_gets_the_checker_sentence(self):
        """/review 的说明里留着 <<派核对员>>，发出去时由后台按设置换成具体派法；对话里只显示 /review"""
        turns = []

        async def fake_turn(prompt, display=None, files=None):
            turns.append((prompt, display))
        self.r._turn = fake_turn
        self.r.start_job = lambda coro: gui.asyncio.ensure_future(coro)
        await self.r.send("请核对：" + gui.CHECKERS_MARK + "然后改。", [], "/review")
        await gui.asyncio.sleep(0)
        self.assertIn("同时派三个核对员", turns[0][0])
        self.assertNotIn(gui.CHECKERS_MARK, turns[0][0])
        self.assertEqual(turns[0][1], "/review")
        await self.r.send("请核对：" + gui.DEEP_MARK + "然后改。", [], "/review 深度")     # /review 深度：这一次派深度核对员
        await gui.asyncio.sleep(0)
        self.assertIn("deep_checker", turns[1][0])
        self.assertNotIn(gui.DEEP_MARK, turns[1][0])
        self.assertEqual(turns[1][1], "/review 深度")

    async def test_off(self):
        """设置里关掉核对：验收通过就停"""
        self.r.s["verify_goals"] = False
        self.goal()
        self.verdicts = [{"status": "done", "reason": "ok"}]
        self.assertEqual(await self.stop_once(), "stop")
        self.assertNotIn("verify", self.r.goal)

    async def test_not_enough_money_left(self):
        """目标预算只剩不到 $0.5：不核对，说清楚为什么"""
        self.goal(budget=1.0, spent=0.8)
        self.verdicts = [{"status": "done", "reason": "ok"}]
        self.assertEqual(await self.stop_once(), "stop")
        self.assertEqual(self.r.goal["verify"], "no_money")
        card = next(i for i in self.r.items if i["kind"] == "goal")
        self.assertIn("目标预算只剩约 $0.20", card["text"])
        self.assertIn("没有核对", card["text"])

    async def test_forty_cents_is_not_enough(self):
        """剩 $0.4 也不核对：实测核对一份报告中间值约 $0.5，再少多半核到一半就停"""
        self.goal(budget=1.0, spent=0.6)
        self.verdicts = [{"status": "done", "reason": "ok"}]
        self.assertEqual(await self.stop_once(), "stop")
        self.assertEqual(self.r.goal["verify"], "no_money")

    async def test_daily_cap_almost_reached(self):
        """今天的额度快用完：也不核对（这一轮还没记账的花费也算上）"""
        self.r.s["daily_cap"] = 2.0
        self.spend_this_month(1.6)
        self.r.live_cost = 0.2
        self.goal()
        self.verdicts = [{"status": "done", "reason": "ok"}]
        self.assertEqual(await self.stop_once(), "stop")
        self.assertEqual(self.r.goal["verify"], "no_money")
        self.assertIn("今天的额度", next(i for i in self.r.items if i["kind"] == "goal")["text"])

    async def test_outcomes(self):
        """派了核对员 = 已核对；它判断不需要 = 跳过；被停止 / 出错 = 没做完（并提示）"""
        for checkers, interrupted, ok, want in ((2, False, True, "done"), (0, False, True, "skipped"),
                                                (1, True, False, "unfinished"), (1, False, False, "unfinished")):
            with self.subTest(want=want, checkers=checkers):
                self.r.items = []
                self.goal(status="done", verify="running", verify_from=0.5)
                self.r.checkers, self.r.interrupted, self.r.result_ok, self.r.live_cost = checkers, interrupted, ok, 0.9
                # 正常结束的：派出去的核对员都交回了结果；被停止 / 出错的：核对员还没交回（交回了是“接着改”，另有测试）
                self.r.checkers_back = checkers if ok else 0
                await self.r.finish_verify()
                self.assertEqual(self.r.goal["verify"], want)
                self.assertAlmostEqual(self.r.goal["verify_cost"], 0.4)
                self.assertEqual(any("核对没做完" in i.get("text", "") for i in self.r.items), want == "unfinished")

    async def test_checkers_before_acceptance_dont_count(self):
        """验收前它自己派过核对员、验收后判断不需要核对：算“不需要核对”，不算“已核对”"""
        self.goal()
        self.r.checkers = 2
        self.verdicts = [{"status": "done", "reason": "ok"}]
        await self.r.on_stop({"last_assistant_message": "x"}, None, None)
        self.r.result_ok, self.r.interrupted = True, False
        await self.r.finish_verify()
        self.assertEqual(self.r.goal["verify"], "skipped")

    async def test_stop_pressed_during_acceptance(self):
        """验收的时候你点了停止：不再让它去核对"""
        self.goal()
        self.r.interrupted = True
        self.r.goal["status"] = "active"
        self.verdicts = [{"status": "done", "reason": "ok"}]
        # on_stop 一开始就看 interrupted；这里模拟“验收期间才点的停止”
        self.r.interrupted = False

        def judge(*a, **k):
            self.r.interrupted = True
            return {"status": "done", "reason": "ok"}
        self.r.judge_goal = judge
        self.assertEqual(await self.stop_once(), "stop")
        self.assertEqual(self.r.goal["status"], "done")
        self.assertNotIn("verify", self.r.goal)

    async def test_goal_budget_applies_to_verification(self):
        """核对也算在目标预算里：花到预算就停下核对（不是你点的停止，排着的照常做），目标照样算完成"""
        stops = []

        async def fake_stop(user=True):
            stops.append(user)
        self.r.stop = fake_stop
        self.goal(status="done", verify="running", budget=0.05)
        await self.r.track_live_cost(opus_start(inp=20000))        # $0.08，超过 $0.05
        await self.r.track_live_cost(opus_start(inp=20000))        # 再来一次：不重复停、不重复提示
        await gui.asyncio.sleep(0)
        self.assertEqual(stops, [False])
        self.assertEqual(self.r.goal["status"], "done")
        self.assertEqual(sum("核对花到目标预算" in i.get("text", "") for i in self.r.items), 1)

    async def test_checker_spend_counts_toward_goal_budget(self):
        """核对员（帮手）花的钱也算在目标预算里，记下的核对花费也包括它"""
        stops = []

        async def fake_stop(user=True):
            stops.append(user)
        self.r.stop = fake_stop
        self.goal(status="done", verify="running", budget=0.05)
        self.r.goal["verify_from"], self.r.goal["verify_n"] = 0.0, 0
        for i in range(10):                                          # 每次约 $0.011（Sonnet 读 1 万缓存 + 1000 输出）
            await self.r.handle(helper_msg(f"m{i}", out=1000), "", 0)
        await gui.asyncio.sleep(0)
        self.assertEqual(stops, [False])
        self.r.result_ok, self.r.interrupted = True, False
        await self.r.finish_verify()
        self.assertGreater(self.r.goal["verify_cost"], 0.05)

    async def test_stop_goal_during_verification(self):
        """核对中点“停止核对”（或发 /goal 停止）：只停这一轮，排着的照常做"""
        stops = []

        async def fake_stop(user=True):
            stops.append(user)
        self.r.stop = fake_stop
        self.goal(status="done", verify="running")
        self.r.busy = True
        await self.r.stop_goal()
        self.assertEqual(stops, [False])
        self.assertEqual(self.r.goal["status"], "done")

    async def test_checker_is_counted(self):
        """主模型派核对员（Agent 工具，subagent_type=checker）：记下来；派别的帮手不算"""
        from claude_agent_sdk import AssistantMessage, ToolUseBlock
        self.r.checkers = 0
        for n, kind in enumerate(("checker", "scout", "checker", "deep_checker")):
            await self.r.handle(AssistantMessage(content=[ToolUseBlock(id=f"t-{kind}-{n}", name="Agent",
                                                                       input={"subagent_type": kind, "description": "核对"})],
                                                 model="claude-opus-5-5"), "x", 0)
        self.assertEqual(self.r.checkers, 3)                      # 深度核对员也算派了核对员
        self.assertTrue(any(i.get("desc", "").startswith("交给核对员") for i in self.r.items))
        self.assertTrue(any(i.get("desc", "").startswith("交给深度核对员") for i in self.r.items))
        # 结果回来：核对员的算上（出错的不算），别的帮手不算
        for tid, err in (("t-checker-0", False), ("t-scout-1", False), ("t-checker-2", True), ("t-deep_checker-3", False)):
            await self.r.handle(gui.UserMessage(content=[gui.ToolResultBlock(tool_use_id=tid, content="结论", is_error=err)]),
                                "x", 0)
        self.assertEqual(self.r.checkers_back, 2)

    async def test_no_check_needed_is_said_on_the_card(self):
        """改代码这类没有要核实的结论：卡片上说“不用另外核对”，收起那句“这次不需要核对”，真正的汇报留在最后"""
        self.r.s["verify_mode"] = "deep"
        self.goal(budget=5.0, spent=1.0)
        self.r.items.append({"kind": "assistant", "text": "改好了：src/kingdom.js 两行……（长汇报）" * 30})
        self.verdicts = [{"status": "done", "reason": "改动和测试都在", "say": "两行改好了，测试通过"}]
        await self.r.on_stop({"last_assistant_message": "改好了"}, None, None)
        card = next(i for i in self.r.items if i["kind"] == "goal")
        self.assertIn("有就请深度核对员", card["text"])          # 先不说死“请核对员逐条核对”
        self.r.items.append({"kind": "assistant", "text": "这次不需要核对：交付的只是代码改动。"})
        self.r.checkers, self.r.interrupted, self.r.result_ok = 0, False, True
        await self.r.finish_verify()
        self.assertEqual(self.r.goal["verify"], "skipped")
        self.assertEqual(card["text"], "目标达成：两行改好了，测试通过。成品里没有要对照资料核实的结论，不用另外核对。")
        self.assertTrue(self.r.items[-1].get("hidden"))                    # 那句短话收起来
        self.assertFalse(self.r.items[0].get("hidden"))                    # 前面的长汇报不动
        self.assertNotIn("verify_card", self.r.goal)

    async def test_stopped_after_checkers_reported(self):
        """核对员都交了结果、改成品时到了上限：提示接着改（结果就在对话里），不叫你重发 /review 再花一遍核对员的钱"""
        self.goal(status="done", verify="running", verify_from=0.5, verify_n=0, verify_back=0)
        self.r.checkers, self.r.checkers_back, self.r.interrupted, self.r.result_ok = 1, 1, True, False
        await self.r.finish_verify()
        self.assertEqual(self.r.goal["verify"], "unfinished")
        tip = self.r.items[-1]
        self.assertEqual((tip["action"], tip["send_text"]), ("fix_again", gui.FIX_AGAIN))   # 点“接着改”就替你发这句话
        self.assertNotIn("/review", tip["text"])
        # 核对员还没交结果就停了：按钮是“补上核对”，用目标当时的核对方式
        self.goal(status="done", verify="running", verify_from=0.5, verify_n=0, verify_back=0, verify_deep=True)
        self.r.checkers, self.r.checkers_back = 1, 0
        await self.r.finish_verify()
        self.assertEqual((self.r.items[-1]["action"], self.r.items[-1]["send_cmd"]), ("review", "/review 深度"))
        # 照提示发这句话：带上改成品的规矩，对话里照原话显示
        turns = []

        async def fake_turn(prompt, display=None, files=None):
            turns.append((prompt, display))
        self.r._turn = fake_turn
        self.r.start_job = lambda coro: gui.asyncio.ensure_future(coro)
        await self.r.send(gui.FIX_AGAIN, [], None)
        await gui.asyncio.sleep(0)
        self.assertIn("Edit 工具一处一处改", turns[0][0])
        self.assertEqual(turns[0][1], gui.FIX_AGAIN)

    def test_checker_agent_is_defined(self):
        """核对员用设置里的模型，只能读和算，不能写文件"""
        agents = common.build_agents(dict(self.r.s, checker_model="claude-sonnet-5-6"))
        c = agents["checker"]
        self.assertEqual(c.model, "claude-sonnet-5-6")
        self.assertNotIn("Write", c.tools)
        self.assertNotIn("Edit", c.tools)
        self.assertIn("python -c", c.prompt)
        self.assertIn("Never leave an item as 存疑", c.prompt)      # 实测 Haiku 曾不查就标“存疑”
        default = common.build_agents({k: v for k, v in self.r.s.items() if k != "checker_model"})["checker"]
        self.assertEqual(default.model, "claude-haiku-5-5")         # 实测抓错不比 Sonnet 少，钱只要十分之一
        deep = agents["deep_checker"]                                # 深度核对员：高思考档、逐条细查，同样只能读和算
        self.assertEqual(deep.model, "claude-sonnet-5-6")            # 默认 Sonnet：实测和 Opus 差不多准，钱约一半
        opus = common.build_agents(dict(self.r.s, deep_checker_model="claude-opus-5-5"))["deep_checker"]
        self.assertEqual(opus.model, "claude-opus-5-5")
        self.assertEqual(deep.effort, "high")
        self.assertNotIn("Write", deep.tools)
        self.assertNotIn("Edit", deep.tools)
        self.assertIn("line-by-line", deep.prompt)
        self.assertIn("python -c", deep.prompt)
        self.assertIn("go through every hunk", deep.prompt)          # 审改动的报告：自己逐段过 diff 找漏（实测补出一个真 bug）
        self.assertIn("newly added to a list", deep.prompt)
        self.assertIn("one per line with file:line", deep.prompt)

    async def test_deep_check_when_money_allows(self):
        """深度核对（默认）：钱够就派深度核对员，卡片上写明"""
        self.r.s["verify_mode"] = "deep"
        self.goal(budget=5.0, spent=1.0)
        self.verdicts = [{"status": "done", "reason": "报告已写好"}]
        res = await self.r.on_stop({"last_assistant_message": "报告在 output/a.md"}, None, None)
        self.assertIn("deep_checker", res["reason"])
        self.assertNotIn("同时派三个核对员", res["reason"])
        self.assertIn("深度核对员", next(i for i in self.r.items if i["kind"] == "goal")["text"])

    async def test_falls_back_to_standard_when_deep_is_too_dear(self):
        """深度核对一份约 $1.2：剩的钱不到 $1.5 时改用标准核对（以前整个跳过）；不到 $0.5 才不核对"""
        self.r.s["verify_mode"] = "deep"
        self.goal(budget=2.0, spent=0.9)                            # 目标预算还剩 $1.1
        self.verdicts = [{"status": "done", "reason": "报告已写好"}]
        res = await self.r.on_stop({"last_assistant_message": "报告在 output/a.md"}, None, None)
        self.assertIn("同时派三个核对员", res["reason"])
        self.assertNotIn("deep_checker", res["reason"])
        card = next(i for i in self.r.items if i["kind"] == "goal")["text"]
        self.assertIn("不够深度核对，改用标准核对", card)
        self.goal(budget=2.0, spent=1.6)                            # 只剩 $0.4：标准核对也不够
        self.assertIn("目标预算只剩约 $0.40", self.r.verify_skip(self.r.goal))

    def test_deep_money_depends_on_checker_model(self):
        """深度核对要剩多少钱看深度核对员用哪个模型：Sonnet $1.5，Opus $2.5（实测 Opus 整段核对到过 $2.17）"""
        self.r.s["verify_mode"] = "deep"
        for model, left, deep in (("claude-sonnet-5-5", 1.6, True), ("claude-opus-5-5", 1.6, False),
                                  ("claude-opus-5-5", 2.3, False), ("claude-opus-5-5", 2.6, True), (None, 1.6, True)):
            with self.subTest(model=model, left=left):
                self.r.s["deep_checker_model"] = model
                self.goal(budget=5.0, spent=5.0 - left)
                self.assertIsNone(self.r.verify_skip(self.r.goal))
                self.assertEqual(self.r.goal["verify_deep"], deep)

    def test_deep_is_the_default(self):
        """.env 里没写核对方式时默认深度核对；写 standard 才是标准核对"""
        with mock.patch.dict(common.os.environ, {}, clear=False):
            for raw, want in ((None, "deep"), ("standard", "standard"), ("STANDARD ", "standard"), ("deep", "deep"), ("乱写", "deep")):
                with mock.patch.object(common, "load_dotenv"), mock.patch.object(common, "dotenv_values", return_value={}):
                    if raw is None:
                        common.os.environ.pop("VERIFY_MODE", None)
                    else:
                        common.os.environ["VERIFY_MODE"] = raw
                    self.assertEqual(common.load_settings()["verify_mode"], want, raw)


class GoalForecast(WithTempLedger):
    """开工前估钱：按这个模型最近做的目标一般花多少，剩的额度不够就先问你；排队的直接留到明天。"""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(ledger, "GOALS_LOG", self.tmp / "goals.jsonl")
        p.start()
        self.addCleanup(p.stop)
        self.r.model = "claude-opus-5-5"
        self.r.s.update(goal_model="", daily_cap=2.0)

    def past_goals(self, *costs, model="claude-opus-5-5", status="done"):
        for i, c in enumerate(costs):
            ledger.record_goal({"id": f"{model}-{status}-{i}", "t": i, "model": model, "status": status, "cost": c})

    def test_needs_three_finished_goals(self):
        """不到 3 个做完的目标不估；停下没做完的不算；同一个目标“继续”后再记一行，以最后一行为准"""
        self.past_goals(1.0, 1.2)
        self.past_goals(0.1, 0.1, 0.1, status="budget")
        self.assertIsNone(ledger.goal_forecast("claude-opus-5-5"))
        # 第 0 个点了“继续目标”后做完，又记了一行：以最后一行为准（$1.0 → $2.0）
        ledger.record_goal({"id": "claude-opus-5-5-done-0", "t": 9, "model": "claude-opus-5-5", "status": "done", "cost": 2.0})
        ledger.record_goal({"id": "new", "t": 10, "model": "claude-opus-5-5", "status": "done", "cost": 1.4})
        fc = ledger.goal_forecast("claude-opus-5-5")
        self.assertEqual(fc["costs"], [1.2, 2.0, 1.4])
        self.assertAlmostEqual(fc["median"], 1.4)
        self.assertIsNone(ledger.goal_forecast("claude-sonnet-5-5"))

    def test_backfill_from_old_conversations(self):
        """第一次用：从以前的对话记录里补记目标（第一句是“目标：……”的），花费按账本里这个对话的总数"""
        import json
        proj = self.tmp / "projects" / "ws"
        proj.mkdir(parents=True)
        lines = {"aaaaaaaa-1": "目标：审查港口", "bbbbbbbb-2": "随便聊聊"}
        for sid, first in lines.items():
            (proj / f"{sid}.jsonl").write_text(
                json.dumps({"type": "user", "message": {"role": "user", "content": first}}, ensure_ascii=False) + "\n"
                + json.dumps({"type": "assistant", "message": {"model": "claude-opus-5-5", "content": []}}) + "\n",
                encoding="utf-8")
            ledger.record("gui", sid, 1.25, {}, "claude-opus-5-5")
        with mock.patch.object(ledger, "GOALS_PROJECTS", self.tmp / "projects"):
            rows = ledger.goal_rows()
            self.assertEqual([(r["id"], r["status"], r["cost"], r["text"]) for r in rows],
                             [("aaaaaaaa-1", "unknown", 1.25, "审查港口")])
            # 只补一次：之后新出现的对话记录不会再被当成“以前的目标”补进来（它们结束时自己会记）
            (proj / "cccccccc-3.jsonl").write_text((proj / "aaaaaaaa-1.jsonl").read_text(encoding="utf-8"), encoding="utf-8")
            ledger.record("gui", "cccccccc-3", 0.5, {}, "claude-opus-5-5")
            self.assertEqual([r["id"] for r in ledger.goal_rows()], ["aaaaaaaa-1"])

    def test_odd_transcript_lines_are_skipped(self):
        """对话记录里有奇怪的行（model 是 null、整行是数组、半截 JSON）：跳过，不让估算整个失败"""
        proj = self.tmp / "projects" / "ws"
        proj.mkdir(parents=True)
        (proj / "dddddddd-4.jsonl").write_text(
            '[1, 2]\n{"type": "user", "message": {"content": "目标：x"}}\n{"type": "assistant", "message": {"model": null}}\n'
            '{"type": "assistant", "message": "oops"}\n{"type": "assistant", "mess\n', encoding="utf-8")
        with mock.patch.object(ledger, "GOALS_PROJECTS", self.tmp / "projects"):
            self.assertEqual(ledger.goal_rows(), [])
        self.assertIsNone(self.r.goal_shortfall())

    def test_warns_when_today_is_short(self):
        """今天只剩 $0.50，最近的 Opus 目标一般要 $1.2：说清楚剩多少、一般要多少"""
        self.past_goals(0.9, 1.2, 1.5)
        self.spend_this_month(1.5)
        warn = self.r.goal_shortfall()
        self.assertIn("今天的额度只剩约 $0.50", warn)
        self.assertIn("3 个", warn)
        self.assertIn("中间值 $1.20", warn)
        self.assertIn("换成便宜的 Sonnet", warn)
        self.r.s["daily_cap"] = 20.0
        self.assertIsNone(self.r.goal_shortfall())
        self.r.s["daily_cap"] = 1.5                       # 已经花到上限：不估，交给“到了每日上限”的检查
        self.assertIsNone(self.r.goal_shortfall())

    def test_uses_the_goal_model(self):
        """设置里给目标选了 Sonnet：按 Sonnet 做过的目标估"""
        self.past_goals(0.9, 1.2, 1.5)
        self.past_goals(0.2, 0.3, 0.4, model="claude-sonnet-5-5")
        self.spend_this_month(1.5)
        self.r.s["goal_model"] = "claude-sonnet-5-5"
        self.assertIsNone(self.r.goal_shortfall())
        self.spend_this_month(0.3)                        # 只剩 $0.20：Sonnet 也不够，但不再劝你“换成 Sonnet”
        warn = self.r.goal_shortfall()
        self.assertIn("Sonnet", warn)
        self.assertNotIn("换成便宜的", warn)

    async def test_asks_before_starting(self):
        """钱可能不够：先发“确认”给页面，不开始；你点了“仍然开始”（force）才开始"""
        self.past_goals(0.9, 1.2, 1.5)
        self.spend_this_month(1.5)
        sent, started = [], []

        async def emit(payload, only=None):
            sent.append(payload)

        async def start_goal(text, short_cache=False):
            started.append(text)
        self.r.emit, self.r.start_goal = emit, start_goal
        with mock.patch.object(gui, "RUNNER", self.r):
            await gui.on_ws_message(object(), {"type": "goal", "text": "审查港口"})
            self.assertEqual(started, [])
            ask = [p for p in sent if p.get("op") == "goal_confirm"]
            self.assertEqual([p["text"] for p in ask], ["审查港口"])
            self.assertFalse(self.r.busy)                 # 问你的时候不占着：别的消息照常能发
            await gui.on_ws_message(object(), {"type": "goal", "text": "审查港口", "force": True})
        self.assertEqual(started, ["审查港口"])

    async def test_no_second_job_while_estimating(self):
        """估算要一会儿（第一次要翻以前的对话记录）：这期间另一个窗口发来的话排进队，不会同时开始两件事；
        估出来钱不够、页面去问你的时候，排进来的那句接着发出去"""
        import time as _time

        def slow_shortfall(new_session=False, audit=False):
            _time.sleep(0.3)
            return "今天的额度只剩约 $0.10"
        sent, started = [], []

        async def send(text, files, display=None):
            sent.append(text)
            self.r.busy = True

        async def start_goal(text, short_cache=False):
            started.append(text)

        async def emit(payload, only=None):
            pass
        self.r.goal_shortfall, self.r.send, self.r.start_goal, self.r.emit = slow_shortfall, send, start_goal, emit

        async def other_window():
            await gui.asyncio.sleep(0.1)
            await gui.on_ws_message(object(), {"type": "send", "text": "另一个窗口的话"})
            self.assertEqual(sent, [])                    # 正在估算：只是排队，没有开始
        with mock.patch.object(gui, "RUNNER", self.r):
            await gui.asyncio.gather(gui.on_ws_message(object(), {"type": "goal", "text": "审查港口"}), other_window())
        self.assertEqual(started, [])
        self.assertEqual(sent, ["另一个窗口的话"])        # 去问你的同时，把排进来的那句发出去
        self.assertEqual(self.r.queue, [])

    async def test_queued_goals_wait_for_tomorrow(self):
        """排队的目标没人看着：今天剩的钱估计不够就先都不开始，整队留到零点以后（2026-12-31 以前是丢掉、只列出名字）"""
        self.past_goals(0.9, 1.2, 1.5)
        self.spend_this_month(1.5)
        started = []

        async def start_goal(text, short_cache=False):
            started.append(text)
        self.r.start_goal = start_goal
        self.r.queue = [{"text": "目标二", "files": [], "goal": True}]
        self.r.busy = True
        await self.r.start_queued_goal("目标一")
        self.assertEqual(started, [])
        self.assertEqual([q["text"] for q in self.r.paused["queue"]], ["目标一", "目标二"])
        self.assertFalse(self.r.busy)
        note = next(i["text"] for i in self.r.items if i["kind"] == "notice")
        self.assertIn("过了零点会自动接着做", note)


class GoalEnd(WithTempLedger):
    """目标结束：记一笔花费；花到上限停下的，标成“花到上限停下”并列出已经写出的文件。"""

    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(ledger, "GOALS_LOG", self.tmp / "goals.jsonl"),
                  mock.patch.object(gui, "LAST_SESSION", self.tmp / "last-session"),
                  mock.patch.object(gui.snapshots, "snapshot_agent_turn", lambda *a, **k: False),
                  mock.patch.object(gui.snapshots, "changed_files",
                                    lambda base="", limit=20, first="", since=0.0: ["新建 output/审查.md（2,048 字节）", "删除 old.txt"])):
            p.start()
            self.addCleanup(p.stop)
        self.r.goal_in_turn = True
        self.r.turn = 3                       # 不是第一轮：不会去自动起标题（那要发请求）
        self.r.goal = {"text": "审查港口", "status": "active", "rounds": 0, "max": 10, "reason": "", "budget": 10.0,
                       "spent": 0.0, "stall": 0, "last_gap": "", "base": "abc", "id": "g1", "model": "claude-opus-5-5"}

    async def end_turn(self, subtype):
        from types import SimpleNamespace
        msg = SimpleNamespace(total_cost_usd=1.5, session_id="11111111-2222", subtype=subtype, is_error=subtype != "success",
                              stop_reason=None, model_usage={}, errors=[], result="", api_error_status=None)
        self.r.result_seen = False
        await self.r.on_result(msg, "x", 0)
        await self.r.after_job()

    async def test_cap_stop_is_marked_as_budget_with_files(self):
        """到了每日上限被 Claude 程序停下：标成“花到上限停下”（以前是“出错停下了”），列出已经写出的文件"""
        self.r.s["daily_cap"] = 1.0
        await self.end_turn("error_max_budget_usd")
        g = self.r.goal
        self.assertEqual(g["status"], "budget")
        self.assertIn("每日", g["reason"])
        self.assertEqual(g["files"], ["output/审查.md"])
        self.assertTrue(any("已经写出了 output/审查.md" in i.get("text", "") for i in self.r.items))
        rec = ledger.goal_rows()[-1]
        self.assertEqual((rec["id"], rec["status"], rec["model"], rec["cost"]), ("g1", "budget", "claude-opus-5-5", 1.5))
        self.assertIn("花到上限停下，已写出 output/审查.md", gui.queue_summary([self.r.goal_record()]))

    async def test_done_goal_is_recorded_with_verification(self):
        """做完并核对了：记下来（下次估钱用），汇总里写“已核对”"""
        self.r.goal.update(status="done", verify="running", verify_from=0.0)
        self.r.checkers = self.r.checkers_back = 1
        self.r.result_ok = True
        await self.end_turn("success")
        rec = ledger.goal_rows()[-1]
        self.assertEqual((rec["status"], rec["verify"]), ("done", "done"))
        self.assertIn("完成，已核对", gui.queue_summary([self.r.goal_record()]))
        self.assertNotIn("files", self.r.goal)

    async def test_crash_during_verification_still_counts_the_cost(self):
        """核对时 Claude 程序崩了、没等到结算：核对花了多少、目标一共花了多少，都按实时估算记上"""
        self.r.goal.update(status="done", verify="running", verify_from=0.2, verify_n=0, spent=1.0)
        self.r.result_seen, self.r.live_cost = False, 0.5
        await self.r.after_job()
        g = self.r.goal
        self.assertEqual(g["verify"], "unfinished")
        self.assertAlmostEqual(g["verify_cost"], 0.3)
        self.assertAlmostEqual(g["spent"], 1.5)
        self.assertAlmostEqual(ledger.goal_rows()[-1]["cost"], 1.5)

    async def test_goal_blocked_before_starting_is_not_recorded(self):
        """到了花费上限、一步也没做的目标：不记花费，也不列文件"""
        self.r.goal.update(status="stopped", reason="到了花费上限，没有开始", not_run=True)
        self.r.result_seen = True
        await self.r.after_job()
        self.assertEqual(ledger.goal_rows(), [])
        self.assertNotIn("files", self.r.goal)

    def test_plan_goals_get_an_id(self):
        """批准方案后自动开始的目标，和 /goal 一样有 id、模型（以前没有，花费记不下来）"""
        g = self.r.new_goal("整理合同", "abc")
        self.assertTrue(g["id"])
        self.assertEqual(g["model"], self.r.model)


class BatchPrice(unittest.TestCase):
    def test_haiku_long_prompt_in_a_batch(self):
        """批量处理按每条请求的输入长度取价格档（Haiku 超过 10 万 token 整条按高一档），再打五折"""
        import batch
        u = mock.Mock(input_tokens=120_000, output_tokens=1000, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        self.assertAlmostEqual(batch.batch_price("claude-haiku-5-5", u), (120_000 * 0.50 + 1000 * 2.50) / 1e6 * 0.5)
        u.input_tokens = 5000
        self.assertAlmostEqual(batch.batch_price("claude-haiku-5-5", u), (5000 * 0.10 + 1000 * 0.50) / 1e6 * 0.5)
        # 价格表里没有的模型按最贵的算（以前是 None，这一批按 $0 记，完全不进账本）
        self.assertAlmostEqual(batch.batch_price("gpt-x", u), (5000 * 8.00 + 1000 * 40.00) / 1e6 * 0.5)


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
