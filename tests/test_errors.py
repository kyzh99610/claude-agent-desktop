"""出错时你看到什么：Claude 程序报的英文错误，要翻译成大白话并给出下一步。

下面的英文原文都是用假的本机服务器让 Claude 程序实际报出来的（key 过期、额度用完、Console 消费上限……），
最后一组测试会真的启动 Claude 程序再做一遍（不连 Anthropic，不花钱）。
"""

import asyncio
import dataclasses
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import _support
import common
import gui
from claude_agent_sdk import AssistantMessage, TextBlock

# (Claude 程序的原话, HTTP 状态码, 中文说明里必须有的字, 建议的按钮)
CLI_SAID = [
    ("Invalid API key · Fix external API key", 401, "过期", "settings"),
    ("Credit balance is too low", 400, "额度不足", None),
    ("API Error: 400 You have reached your specified API usage limits. You will regain access on 2026-12-01 at "
     "00:00 UTC.", 400, "消费上限", None),
    ("Failed to authenticate. API Error: 403 Your API key does not have permission to use the specified resource.",
     403, "没有权限", "settings"),
    ("API Error: Request rejected (429) · Number of request tokens has exceeded your per-minute rate limit", 429,
     "太频繁", None),
    ("API Error: 529 Overloaded. This is a server-side issue, usually temporary — try again in a moment.", 529,
     "太忙", None),
    ("API Error: 500 Internal server error. This is a server-side issue, usually temporary.", 500, "暂时出了问题", None),
    ("Prompt is too long · the request is ~1052111 tokens (limit 1000000) but this conversation is only ~400 tokens",
     400, "太长", "new"),
    ("API Error: 400 This organization has been disabled.", 400, "停用", None),
    ("API Error: Connection refused — a firewall or proxy may be blocking it (ECONNREFUSED)", None, "连不上", None),
]


def result(text, status, subtype="success"):
    return SimpleNamespace(errors=[], result=text, api_error_status=status, subtype=subtype, is_error=True)


class Explain(unittest.TestCase):
    def test_every_known_error_gets_plain_chinese(self):
        """每种常见错误都翻译成中文，并给出对的下一步（换 key / 新对话 / 等一会儿）"""
        for text, status, must, action in CLI_SAID:
            with self.subTest(text[:40]):
                shown, button = gui.explain_result(result(text, status), 20)
                self.assertIn(must, shown)
                self.assertEqual(button, action)
                self.assertFalse(shown.startswith("出错了："), "不该直接显示英文原文")

    def test_console_limit_shows_local_time(self):
        """Console 消费上限：恢复时间换成你电脑的本地时间"""
        shown, _ = gui.explain_result(result(CLI_SAID[2][0], 400), 20)
        self.assertRegex(shown, r"\d+月\d+日 \d\d:\d\d 恢复")

    def test_budget_stop(self):
        """对话花到上限：提示开新对话"""
        shown, button = gui.explain_result(result("", None, "error_max_budget_usd"), 20)
        self.assertIn("$20", shown)
        self.assertEqual(button, "new")

    def test_budget_stop_names_the_cap_that_was_reached(self):
        """花费到上限停下：是每日 / 每月上限到了就照实说，不再一律说“这个对话到上限了”"""
        shown, button = gui.explain_result(result("", None, "error_max_budget_usd"), 20,
                                           ("day", "今天已经花了约 $20.10，到了每日上限 $20", "到了每日花费上限 $20"))
        self.assertIn("每日上限", shown)
        self.assertIn("明天", shown)
        self.assertEqual(button, "settings")

    def test_startup_errors_are_translated_too(self):
        """Claude 程序启动失败、结果出错带出来的 API 错误：同样翻译成大白话"""
        shown = gui.explain_exception(Exception("Claude Code returned an error result: Credit balance is too low"))
        self.assertIn("额度不足", shown)

    def test_unknown_error_still_shows_something(self):
        """没见过的错误：照原样显示，并告诉你日志在哪"""
        shown, button = gui.explain_result(result("Something odd happened", 400), 20)
        self.assertIn("Something odd happened", shown)
        self.assertIsNone(button)


class NoEnglishDuplicate(unittest.IsolatedAsyncioTestCase):
    async def test_synthetic_error_text_is_not_shown_as_an_answer(self):
        """Claude 程序生成的英文报错不当成回答显示（结尾会有中文说明），正常回答照常显示"""
        r = gui.Runner()
        await r.handle(AssistantMessage(content=[TextBlock("Invalid API key · Fix external API key")],
                                        model="<synthetic>", error="authentication_failed"), "hi", 0)
        self.assertEqual([i for i in r.items if i["kind"] == "assistant"], [])
        await r.handle(AssistantMessage(content=[TextBlock("你好！")], model="claude-opus-5-5"), "hi", 0)
        self.assertEqual([i["text"] for i in r.items if i["kind"] == "assistant"], ["你好！"])


class RealProgram(unittest.TestCase):
    """真的启动 Claude 程序，连到一个假的本机服务器（只会回错误，不看请求内容），确认报错的样子没变。
    以后升级 SDK 时，如果 Claude 程序报错的写法变了，这里会提醒。每种约 1–5 秒。"""

    CASES = [(401, "authentication_error", "invalid x-api-key", "settings"),
             (400, "invalid_request_error", "You have reached your specified API usage limits. "
                                            "You will regain access on 2026-12-01 at 00:00 UTC.", None)]

    def run_cli(self, status, etype, emsg):
        class H(BaseHTTPRequestHandler):
            def _reply(self):
                n = int(self.headers.get("content-length") or 0)
                if n:
                    self.rfile.read(n)
                body = json.dumps({"type": "error", "error": {"type": etype, "message": emsg}}).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            do_GET = do_POST = do_HEAD = _reply

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        home = _support.temp_dir("claude-test-home-")      # 临时配置文件夹：测试对话不进你的历史列表
        s = common.load_settings()
        o = common.build_options(s)
        o = dataclasses.replace(o, model="claude-haiku-5-5", fallback_model=None, tools=[], allowed_tools=[],
                                agents=None, mcp_servers={}, max_turns=1, system_prompt="test",
                                env={**o.env, "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{srv.server_address[1]}",
                                     "CLAUDE_CODE_MAX_RETRIES": "0", "CLAUDE_CONFIG_DIR": str(home)})
        from claude_agent_sdk import ClaudeSDKClient, ResultMessage

        async def go():
            async with ClaudeSDKClient(options=o) as c:
                await c.query("hi")
                async for m in c.receive_response():
                    if isinstance(m, ResultMessage):
                        return m
        try:
            return asyncio.run(asyncio.wait_for(go(), 90)), s
        finally:
            srv.shutdown()
            srv.server_close()
            _support.rmtree(home)

    def test_real_program_errors_are_translated(self):
        """key 过期、Console 消费上限：真实的 Claude 程序报出来后，界面显示的是中文说明"""
        if not common.load_settings()["api_key"]:
            self.skipTest("还没填 API key（Claude 程序启动需要）")
        for status, etype, emsg, action in self.CASES:
            with self.subTest(status=status):
                msg, s = self.run_cli(status, etype, emsg)
                self.assertTrue(msg.is_error)
                shown, button = gui.explain_result(msg, s["budget"])
                self.assertFalse(shown.startswith("出错了："), shown)
                self.assertEqual(button, action)


if __name__ == "__main__":
    unittest.main()
