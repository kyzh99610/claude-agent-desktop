"""2026-12-11 定时审查（/audit 审“命令行和安装”，报告 workspace/output/审助手-定时-20261211-命令行和安装.md）
核实后修掉的问题的检查。编号就是报告里的编号（“疑1”是“存疑”里的第 1 条）。

账本、设置、“上次对话”文件、批量处理的文件夹都是临时的；Claude 客户端和 API 客户端是假的。不连网、不花钱。
"""

import contextlib
import datetime as dt
import io
import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from dotenv import dotenv_values

import _support
import anthropic
import common
import ledger

import chat
import gui
from claude_agent_sdk import ClaudeAgentOptions, ProcessError, SystemMessage
import test_review_1202_cli as cli_base
from test_review_1202_cli import FakeClient


# ---------------------------------------------------------------------------
# 批量处理：第 1、2、5、11 条

class Batch(unittest.TestCase):
    setUp = cli_base.BatchFixes.setUp      # 只借它的准备工作（临时文件夹），不把它的测试再跑一遍

    def submit_ok(self, record_error=None):
        """确认提交、服务器收下（批次 msgbatch_1）。record_error：记账时出这个错"""
        (self.tmp / "input" / "a.txt").write_text("内容", encoding="utf-8")
        client = SimpleNamespace(messages=SimpleNamespace(
            count_tokens=lambda **kw: SimpleNamespace(input_tokens=1000),
            batches=SimpleNamespace(create=lambda **kw: SimpleNamespace(id="msgbatch_1"))))
        out = io.StringIO()
        rec = mock.patch.object(ledger, "record", side_effect=record_error) if record_error else contextlib.nullcontext()
        with contextlib.redirect_stdout(out), rec, \
                mock.patch.object(self.batch, "load_settings", return_value=dict(self.s)), \
                mock.patch("builtins.input", lambda prompt="": "y"):
            self.assertTrue(self.batch.submit(client, self.s))
        return out.getvalue()

    def test_1_state_is_saved_even_if_recording_fails(self):
        """1 交上去以后记账出错：以前 state.json 没写上，下次双击当成没有批次、重新交一遍。现在先存 state.json"""
        text = self.submit_ok(record_error=PermissionError("usage.csv 被锁住"))
        state = json.loads((self.tmp / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["batch_id"], "msgbatch_1")
        self.assertEqual(state["est"], 0.0)           # 估价没记上：取回时按实际花费整笔记
        self.assertIn("msgbatch_1", text)

    def test_1_normal_submit_records_estimate(self):
        """1 正常提交：state.json 有估价，账本里也记了这笔估价"""
        self.submit_ok()
        state = json.loads((self.tmp / "state.json").read_text(encoding="utf-8"))
        self.assertGreater(state["est"], 0)
        self.assertAlmostEqual(ledger.session_cost("msgbatch_1"), state["est"], places=5)
        self.assertFalse((self.tmp / "state.json.tmp").exists())

    def collect(self, created, est, out_tokens=10):
        """取回一个成功的结果（Haiku，很便宜），提交时间 created、估价 est"""
        (self.tmp / "state.json").write_text(json.dumps({
            "batch_id": "msgbatch_2", "model": "claude-haiku-5-5", "files": {"file-00000": "a.txt"},
            "est": est, "created": created}), encoding="utf-8")
        usage = SimpleNamespace(input_tokens=100, output_tokens=out_tokens, cache_read_input_tokens=0,
                                cache_creation_input_tokens=0)
        msg = SimpleNamespace(content=[SimpleNamespace(type="text", text="总结")], stop_reason="end_turn", usage=usage)
        res = SimpleNamespace(custom_id="file-00000", result=SimpleNamespace(type="succeeded", message=msg))
        client = SimpleNamespace(messages=SimpleNamespace(batches=SimpleNamespace(
            retrieve=lambda bid: SimpleNamespace(processing_status="ended",
                                                 request_counts=SimpleNamespace(processing=0, succeeded=1, errored=0)),
            results=lambda bid: [res])))
        with contextlib.redirect_stdout(io.StringIO()):
            self.batch.wait_and_collect(client)

    def test_2_refund_goes_to_the_day_it_was_submitted(self):
        """2 昨天提交、今天取回、实际比估价少：以前退回的负数记在今天，“今天已花”成了负数，每日上限被放宽"""
        yesterday = (dt.datetime.now() - dt.timedelta(days=1)).replace(microsecond=0)
        ledger.record("batch", "msgbatch_2", 5.0, {}, "claude-haiku-5-5", when=yesterday)
        self.collect(yesterday.isoformat(), 5.0)
        self.assertGreaterEqual(ledger.spent_today(), 0.0)
        self.assertLess(ledger.spent_today(), 0.01)
        self.assertLess(ledger.session_cost("msgbatch_2"), 0.01)     # 合起来就是实际花费

    def test_5_broken_state_file_is_explained(self):
        """5 state.json 空了、半截、缺字段：以前每次都甩英文报错。现在用中文说怎么办，不崩"""
        client = SimpleNamespace(messages=SimpleNamespace(batches=SimpleNamespace(
            retrieve=mock.Mock(side_effect=AssertionError("不该去服务器查")))))
        for content in ("", '{"batch_id": "msgb', "{}"):
            with self.subTest(content=content):
                (self.tmp / "state.json").write_text(content, encoding="utf-8")
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.batch.wait_and_collect(client)
                self.assertIn("坏了", out.getvalue())
                self.assertIn("删掉", out.getvalue())

    def run_main(self, submit):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                mock.patch.object(self.batch, "load_settings", return_value=dict(self.s)), \
                mock.patch.object(self.batch, "require_api_key", lambda s: None), \
                mock.patch.object(self.batch, "api_client", lambda s: object()), \
                mock.patch.object(self.batch, "submit", submit):
            self.batch.main()
        return out.getvalue()

    def test_11_ctrl_c_before_submitting_says_nothing_was_sent(self):
        """11 估价时按 Ctrl+C：以前也说“批次还在服务器上处理”，其实根本没交"""
        text = self.run_main(mock.Mock(side_effect=KeyboardInterrupt))
        self.assertIn("还没有提交", text)
        self.assertNotIn("还在服务器上", text)

    def test_11_api_errors_are_in_chinese(self):
        """11 429 之类的 API 报错：以前原样打印英文 “Error code: 429 …”"""
        err = anthropic.RateLimitError.__new__(anthropic.RateLimitError)     # 不建真的网络响应
        Exception.__init__(err, "Error code: 429 - {'type': 'error', 'error': {'type': 'rate_limit_error'}}")
        err.status_code = 429
        text = self.run_main(mock.Mock(side_effect=err))
        self.assertNotIn("Error code", text)
        self.assertIn("API 报错", text)

    def test_1_leftover_collecting_file_is_mentioned(self):
        """1 上次取回结果时中途断了，state-collecting.json 留着：以前没人读它，现在提示一句"""
        (self.tmp / "state-collecting.json").write_text("{}", encoding="utf-8")
        text = self.run_main(mock.Mock(return_value=False))
        self.assertIn("中途中断", text)


# ---------------------------------------------------------------------------
# 命令行版：第 3、6、23 条，存疑第 1 条

class Chat(cli_base.ChatCase):
    async def test_3_raising_the_cap_reconnects(self):
        """3 在图形界面调高了上限：以前开着的命令行窗口还按旧额度发，Claude 程序在旧额度处停下"""
        caps = {}
        chat.read_spend_caps = mock.Mock(side_effect=lambda: dict(caps))
        self.addCleanup(setattr, chat, "read_spend_caps", lambda: {})

        def hook(line):
            if line == "第二句":
                caps.update(budget=50.0, daily_cap=100.0)       # 两句话之间去界面调高了上限
        self.feed(["第一句", "第二句", "/exit"], hook)
        text = await self.run_main([])
        self.assertEqual(len(FakeClient.instances), 2)
        self.assertEqual(FakeClient.instances[1].sent, ["第二句"])
        self.assertGreater(FakeClient.instances[1].options.max_budget_usd, 40)
        self.assertIn("额度变了", text)

    async def test_3_no_reconnect_when_nothing_changed(self):
        """3 上限没变、只是正常花了钱：不重连"""
        self.feed(["第一句", "第二句", "/exit"])
        await self.run_main([])
        self.assertEqual(len(FakeClient.instances), 1)

    def test_6_session_is_remembered_as_soon_as_it_starts(self):
        """6 新对话第一轮还没做完就中断：以前 last_session.txt 还是上一个对话，resume.bat 接错"""
        chat.LAST_SESSION.write_text("旧对话", encoding="utf-8")
        chat.show(SystemMessage(subtype="init", data={"session_id": "abc-123"}))
        self.assertEqual(chat.LAST_SESSION.read_text(encoding="utf-8"), "abc-123")

    def test_6_crash_backfills_the_turn(self):
        """6 Claude 程序崩溃（ProcessError）：以前直接退出，这一轮的钱不进账本；现在和 Ctrl+C 一样补记"""
        chat.STATE.session_id = "11111111-2222-3333-4444-555555555555"
        filled = []

        def run(coro):
            coro.close()
            raise ProcessError("Claude 程序退出了", exit_code=1)
        with mock.patch.object(chat, "load_settings", return_value=self.s), \
                mock.patch.object(chat, "require_api_key", lambda s: None), \
                mock.patch.object(chat.snapshots, "ensure_repo", lambda: None), \
                mock.patch.object(chat, "banner", lambda: None), \
                mock.patch.object(chat.asyncio, "run", run), \
                mock.patch.object(ledger, "restored_cost", lambda sid, projects=None: (1.5, {})), \
                mock.patch.object(ledger, "backfill_missing",
                                  lambda tool, sid, base, model="", *rest: filled.append((sid, base)) or 1.5), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit):
                chat.main()
        self.assertEqual(filled, [("11111111-2222-3333-4444-555555555555", 1.5)])
        self.assertIn("补记了", out.getvalue())

    def test_23_help_does_not_send_anything(self):
        """23 chat.bat --help：以前被当成一句话发给模型，白花一次钱"""
        for arg in ("--help", "-h"):
            with self.subTest(arg), mock.patch.object(chat.sys, "argv", ["chat.py", arg]), \
                    mock.patch.object(chat, "load_settings", side_effect=AssertionError("不该开始对话")), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                chat.main()
            self.assertIn("用法", out.getvalue())

    async def test_doubt1_fallback_same_as_main_model_is_dropped(self):
        """存疑 1 默认模型改成 Sonnet、备用模型也是 Sonnet：以前只在 /model 换过时才去掉，第一次连接原样传进去"""
        self.s.update(main_model="claude-sonnet-5-5", fallback_model="claude-sonnet-5-5")
        opts = ClaudeAgentOptions(model="claude-sonnet-5-5", fallback_model="claude-sonnet-5-5")
        with mock.patch.object(chat, "build_options", lambda *a, **k: opts):
            await self.run_main(["你好"])
        self.assertIsNone(FakeClient.instances[0].options.fallback_model)


# ---------------------------------------------------------------------------
# 设置和 .env 示例：第 4、21 条

class Settings(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)
        r = self.r = gui.Runner()
        r.s.update(monthly_cap=200.0, daily_cap=20.0, budget=20.0, goal_budget=10.0, audit_budget=15.0)
        for p in (mock.patch.object(gui, "RUNNER", r),
                  mock.patch.dict(os.environ, {"MONTHLY_CREDIT_USD": "200"}),
                  mock.patch.object(ledger, "USAGE_CSV", self.tmp / "usage.csv"),
                  mock.patch.object(ledger, "PENDING_CSV", self.tmp / "usage-pending.csv")):
            p.start()
            self.addCleanup(p.stop)

    async def test_21_lowering_credit_below_daily_cap_is_refused(self):
        """21 每日上限 20，只把每月额度从 200 改成 10：以前按旧上限查过了，存下“每日 20 > 每月 10”，以后每次保存都报错"""
        upd = mock.Mock()
        with mock.patch.object(gui, "update_env", upd):
            resp = await gui.api_save_settings(SimpleNamespace(json=mock.AsyncMock(
                return_value={"more": {"monthly_credit": 10}})))
        data = json.loads(resp.text)
        self.assertFalse(data["ok"])
        self.assertIn("每日花费上限", data["error"])
        upd.assert_not_called()

    def test_4_env_example_cap_follows_the_credit(self):
        """4 .env.example 以前写死 MONTHLY_CAP_USD=200：照着它改了每月额度，每月上限还是 200"""
        vals = dotenv_values(_support.ROOT / ".env.example", interpolate=False)
        vals["MONTHLY_CREDIT_USD"] = "100"
        caps = common.spend_caps(lambda k, d=None: vals.get(k) or d)
        self.assertEqual(caps["monthly_cap"], 100.0)


if __name__ == "__main__":
    unittest.main()
