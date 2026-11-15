"""请求明细：从对话记录里读出每一次模型请求（合并同一条回复的多行、算用时和花费、读帮手的记录和出错重试），以及筛选和分页。"""

import json
import os
import time
import unittest
from unittest import mock

import _support
import activity
import gui
from aiohttp.test_utils import TestClient, TestServer

SID = "11111111-2222-3333-4444-555555555555"


def line(**d) -> str:
    return json.dumps(d, separators=(",", ":"), ensure_ascii=False)


def assistant(mid, ts, model="claude-opus-5-5", ref="req-1", sidechain=False, sid=SID, usage=None, stop="tool_use", **extra):
    u = {"input_tokens": 10, "cache_read_input_tokens": 90_000, "cache_creation_input_tokens": 3_000,
         "cache_creation": {"ephemeral_1h_input_tokens": 2_000, "ephemeral_5m_input_tokens": 1_000},
         "output_tokens": 500, "output_tokens_details": {"thinking_tokens": 200},
         "server_tool_use": {"web_search_requests": 2, "web_fetch_requests": 1},
         "service_tier": "standard", "inference_geo": "global", "speed": "standard"}
    if usage:
        u.update(usage)
    return line(type="assistant", timestamp=ts, sessionId=sid, isSidechain=sidechain, requestRef=ref,
                requestedModel=model, effort="medium",
                message={"id": mid, "model": model, "stop_reason": stop, "usage": u, "content": []}, **extra)


class Parse(unittest.TestCase):
    def setUp(self):
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)
        activity._cache.clear()
        proj = self.tmp / "C--work"
        (proj / SID / "subagents").mkdir(parents=True)
        main = [
            line(type="api-request", id="req-1", timestamp="2026-11-15T10:00:00.000Z", querySource="sdk"),
            # 请求原文那类大行：里面就算出现 assistant 字样（转义过的）也不能当成回复
            line(type="api-request-blob", id="blob", body='{"type":"assistant","x":1}'),
            assistant("msg_A", "2026-11-15T10:00:02.000Z", stop=None),          # 第一块内容写完
            assistant("msg_A", "2026-11-15T10:00:05.500Z", stop="tool_use"),    # 同一条回复的最后一行
            line(type="api-request", id="req-2", timestamp="2026-11-15T10:01:00.000Z", querySource="sdk"),
            assistant("msg_B", "2026-11-15T10:01:03.000Z", model="claude-haiku-5-5", ref="req-2", stop="end_turn",
                      usage={"cache_read_input_tokens": 120_000, "cache_creation": {}, "cache_creation_input_tokens": 0,
                             "server_tool_use": {}}),
            # Claude 程序自己生成的报错消息：不是模型请求
            line(type="assistant", timestamp="2026-11-15T10:02:00.000Z", sessionId=SID,
                 message={"id": "msg_S", "model": "<synthetic>", "usage": {"input_tokens": 0}}),
            line(type="system", subtype="api_error", timestamp="2026-11-15T10:03:00.000Z", sessionId=SID, isSidechain=False,
                 error={"message": "Connection error.", "formatted": "Connection refused (ECONNREFUSED)"},
                 retryAttempt=2, maxRetries=10, retryInMs=1000),
            # 压缩：总结的请求不写进记录，只有一条分界线
            line(type="system", subtype="compact_boundary", timestamp="2026-11-15T10:04:00.000Z", sessionId=SID,
                 isSidechain=False, compactMetadata={"trigger": "auto", "preTokens": 331894, "postTokens": 3880, "durationMs": 10436}),
            # Claude 程序自己记的这个对话累计花费（含压缩）
            line(type="cost-state", sessionId=SID, totalCostUSD=1.0, modelUsage={}),
            "这一行不是 JSON",
        ]
        (proj / f"{SID}.jsonl").write_text("\n".join(main) + "\n", encoding="utf-8")
        sub = [
            line(type="api-request", id="req-3", timestamp="2026-11-15T10:00:10.000Z", querySource="agent:custom:scout"),
            assistant("msg_C", "2026-11-15T10:00:12.000Z", model="claude-haiku-5-5", ref="req-3", sidechain=True,
                      usage={"cache_read_input_tokens": 5_000, "cache_creation_input_tokens": 1_000,
                             "cache_creation": {"ephemeral_1h_input_tokens": 0, "ephemeral_5m_input_tokens": 1_000},
                             "server_tool_use": {}}),
        ]
        (proj / SID / "subagents" / "agent-1.jsonl").write_text("\n".join(sub) + "\n", encoding="utf-8")
        self.root = self.tmp

    def by_id(self):
        reqs, errors = activity.load_all(self.root)
        return {r["id"]: r for r in reqs}, errors

    def test_one_row_per_request_and_errors(self):
        """同一条回复的多行合成一条；Claude 程序自己的报错消息、请求原文、坏行都跳过；出错重试、压缩单独记"""
        reqs, events = self.by_id()
        self.assertEqual(sorted(reqs), ["msg_A", "msg_B", "msg_C"])
        errors = [e for e in events if e["kind"] == "error"]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["retry"], 2)
        self.assertIn("ECONNREFUSED", errors[0]["msg"])
        cmp = [e for e in events if e["kind"] == "compact"]
        self.assertEqual([(c["trigger"], c["pre"], c["post"], c["ms"]) for c in cmp], [("auto", 331894, 3880, 10436)])

    def test_unitemized_cost_from_the_programs_own_total(self):
        """压缩总结的花费没逐条记录：按 Claude 程序自己记的累计花费 - 逐条列出的推算；按模型筛选时不算"""
        d = activity.query(root=self.root)
        s = d["summary"]
        self.assertEqual(s["compacts"], 1)
        self.assertAlmostEqual(s["unitemized"], round(1.0 - s["cost"], 6), places=5)
        self.assertEqual(activity.query(root=self.root, model="claude-opus-5-5")["summary"]["unitemized"], 0)
        self.assertEqual(activity.query(root=self.root, kind="error")["total"], 1)      # 只看出错时不列压缩

    def test_timing_from_the_request_record(self):
        """用时 = 最后一行 - 发出请求；第一段 = 第一行 - 发出请求；速度 = 输出 ÷ 用时"""
        a = self.by_id()[0]["msg_A"]
        self.assertEqual(a["first"], 2.0)
        self.assertEqual(a["latency"], 5.5)
        self.assertEqual(a["tps"], round(500 / 5.5, 1))
        self.assertEqual(a["stop"], "tool_use")
        self.assertEqual(a["who"], "main")
        self.assertEqual(a["think"], 200)
        self.assertEqual((a["search"], a["fetch"]), (2, 1))

    def test_cost_uses_the_real_cache_tiers(self):
        """花费按真实的 1 小时 / 5 分钟缓存写档位算，加上联网搜索（每次 1 美分）"""
        a = self.by_id()[0]["msg_A"]
        p_in, p_out, p_cr = 4.0, 20.0, 0.20
        want = (10 * p_in + 2_000 * 2 * p_in + 1_000 * 1.25 * p_in + 90_000 * p_cr + 500 * p_out) / 1e6 + 2 * 0.01
        self.assertAlmostEqual(a["cost"], want, places=7)
        self.assertEqual(a["ctx"], 10 + 90_000 + 3_000)
        self.assertAlmostEqual(a["saved"], 90_000 * (p_in - p_cr) / 1e6, places=7)

    def test_haiku_long_prompt_price(self):
        """Haiku 一次请求超过 10 万 token：整次按高一档算"""
        b = self.by_id()[0]["msg_B"]
        self.assertEqual(b["price"], [0.50, 2.50, 0.05])
        self.assertAlmostEqual(b["cost"], (10 * 0.50 + 120_000 * 0.05 + 500 * 2.50) / 1e6, places=7)

    def test_helper_records_are_read(self):
        """帮手的记录（subagents 文件夹）也读到，算在同一个对话下，名字取自请求来源"""
        c = self.by_id()[0]["msg_C"]
        self.assertEqual(c["who"], "scout")
        self.assertEqual(c["sid"], SID)
        self.assertEqual(c["latency"], 2.0)

    def test_filters_and_pages(self):
        """按模型、主对话 / 帮手、对话、只看出错筛选；分页；新的在前"""
        q = lambda **kw: activity.query(root=self.root, **kw)   # noqa: E731
        allq = q()
        self.assertEqual(allq["summary"]["count"], 3)
        self.assertEqual(allq["summary"]["errors"], 1)
        self.assertEqual(allq["total"], 5)                                   # 3 次请求 + 1 次出错 + 1 次压缩
        self.assertEqual([r["kind"] for r in allq["rows"]][:2], ["compact", "error"])   # 10:04 压缩、10:03 出错最新
        self.assertEqual(q(model="claude-haiku-5-5")["summary"]["count"], 2)
        self.assertEqual(q(model="claude-haiku-5-5")["summary"]["errors"], 0)
        self.assertEqual([r["id"] for r in q(who="agent")["rows"]], ["msg_C"])
        self.assertEqual({r.get("id") for r in q(who="main")["rows"] if r["kind"] == "req"}, {"msg_A", "msg_B"})
        self.assertEqual(q(who="scout")["summary"]["count"], 1)
        self.assertEqual(q(who="scout")["summary"]["errors"], 0)          # 出错分不出是哪个帮手的：按名字筛选时不列
        self.assertEqual(q(kind="error")["total"], 1)
        self.assertEqual(q(sid="other")["summary"]["count"], 0)
        page = q(limit=2, offset=2)
        self.assertEqual(len(page["rows"]), 2)
        self.assertEqual(page["offset"], 2)
        late = activity._epoch("2026-11-15T10:00:30.000Z")
        self.assertEqual(q(start=late)["summary"]["count"], 1)            # 只剩 10:01 那条

    def test_summary_numbers(self):
        """汇总：命中率 = 缓存读 ÷ 全部上下文；用时中位数；按模型分组；对话列表带标题"""
        d = activity.query(root=self.root, titles={SID: {"title": "审查港口", "hidden": False}})
        s = d["summary"]
        ctx = (10 + 90_000 + 3_000) + (10 + 120_000) + (10 + 5_000 + 1_000)
        self.assertAlmostEqual(s["hit"], round((90_000 + 120_000 + 5_000) / ctx, 3))
        self.assertEqual(s["lat_p50"], 3.0)
        self.assertEqual({m["model"] for m in s["by_model"]}, {"claude-opus-5-5", "claude-haiku-5-5"})
        self.assertEqual(d["facets"]["sessions"][0]["title"], "审查港口")
        self.assertEqual(d["rows"][0]["title"], "审查港口")
        self.assertIsNone(d["series"])
        one = activity.query(root=self.root, sid=SID)
        self.assertEqual([x["cost"] > 0 for x in one["series"]], [True, True, True])   # 只看一个对话时给出每次请求的花费
        self.assertEqual(one["series"][0]["t"], min(x["t"] for x in one["series"]))  # 按时间顺序

    def test_unchanged_files_are_not_parsed_again(self):
        """记录文件没变就用缓存；文件变了才重新读"""
        activity.load_all(self.root)
        with mock.patch.object(activity, "parse_file", wraps=activity.parse_file) as pf:
            activity.load_all(self.root)
            pf.assert_not_called()
            f = next(self.root.rglob(f"{SID}.jsonl"))
            with f.open("a", encoding="utf-8") as fh:
                fh.write(line(type="api-request", id="req-9", timestamp="2026-11-15T11:00:00.000Z") + "\n")
            os.utime(f, (time.time() + 5, time.time() + 5))
            activity.load_all(self.root)
            self.assertEqual(pf.call_count, 1)


class Endpoint(unittest.IsolatedAsyncioTestCase):
    async def test_activity_endpoint(self):
        """接口带口令能读到；范围、筛选参数传进去"""
        port = _support.free_port()
        for p in (mock.patch.object(gui, "PORT", port), mock.patch.object(gui, "RUNNER", gui.Runner()),
                  mock.patch.object(gui, "all_session_titles", return_value={})):
            p.start()
            self.addCleanup(p.stop)
        fake = {"summary": {"count": 0}, "rows": [], "total": 0, "offset": 0, "facets": {}, "series": None}
        client = TestClient(TestServer(gui.make_app(), host="127.0.0.1", port=port))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        with mock.patch.object(gui.activity, "query", return_value=fake) as q:
            r = await client.get("/api/activity?range=all&model=claude-opus-5-5&who=main&offset=5&limit=10",
                                 headers={"X-Token": gui.TOKEN})
            data = await r.json()
        self.assertTrue(data["ok"])
        args = q.call_args[0]
        self.assertEqual(args[:7], (None, "claude-opus-5-5", "main", "", "", 5, 10))
        self.assertEqual((await client.get("/api/activity")).status, 403)        # 没口令不行
        self.assertIsNotNone(gui.activity_start("today"))
        self.assertIsNone(gui.activity_start("all"))
        import datetime as dt
        week = dt.datetime.fromtimestamp(gui.activity_start("7d"))        # 和用量页一样按日历天：6 天前的零点
        self.assertEqual((week.hour, week.minute), (0, 0))
        self.assertEqual((dt.date.today() - week.date()).days, 6)


if __name__ == "__main__":
    unittest.main()
