"""2026-12-30 按真实用法走一遍后修的：key 失效不再白等重试、翻旧对话不再打乱列表、标题、断线提示、换对话不等旧程序退出。"""

from __future__ import annotations

import asyncio
import json
import time
import types
import unittest
from unittest import mock

import _support  # noqa: F401  （先导入：准备临时文件夹、固定界面语言）
import gui
import keyproxy
from aiohttp import ClientSession, web


def info(**kw):
    d = dict(session_id="s", custom_title=None, summary=None, first_prompt=None, last_modified=0, tag=None)
    return types.SimpleNamespace(**{**d, **kw})


class Titles(unittest.TestCase):
    def test_english_titles_are_cut_between_words(self):
        for full in ("Windpost v0.3.5 Autonomous Development", "Autonomous Windpost Solo Development"):
            self.assertEqual(gui.cut_title(full), full)
        long = "Investigate the exported release build and every crash report"
        self.assertEqual(gui.cut_title(long), "Investigate the exported release build and every")
        self.assertLessEqual(len(gui.cut_title("x" * 90)), 48)
        self.assertEqual(gui.cut_title("字" * 30), "字" * 24)

    def test_untitled_chats_show_what_you_typed(self):
        """没起成标题时显示你打的话，不是发给模型的整段说明（英文界面里也冒出过“目标：…”）"""
        said = "Read the attached spec and build it. Then test it."
        for sent in (gui.GOAL_PROMPT.replace("{goal}", said), gui.AUDIT_PROMPT.replace("{goal}", said),
                     said + gui.PLAN_TAIL + "先写方案）", f"/goal {said}", said,
                     f"继续完成这个目标：{said}\n上次停下的原因：花到预算了"):
            cut = " ".join(sent.split())[:200]                # SDK 给的原话：前 200 个字、换行变空格
            self.assertEqual(gui.session_title(info(first_prompt=cut)), said, cut[:40])
        self.assertEqual(gui.session_title(info(custom_title="/goal 用法", first_prompt="x")), "/goal 用法")
        self.assertEqual(gui.without_command("/goals are fun"), "/goals are fun")

    def test_question_mark_is_not_followed_by_a_full_stop(self):
        self.assertEqual(gui.one_stop("Needs your answer: Easy or hard?. Reply"), "Needs your answer: Easy or hard? Reply")
        self.assertEqual(gui.one_stop("需要你回答：简单还是困难？。回复后"), "需要你回答：简单还是困难？回复后")


class ListOrder(unittest.TestCase):
    def test_only_looking_at_a_chat_does_not_move_it_up(self):
        lines = [{"type": "user", "timestamp": "2026-12-01T08:00:00.000Z"},
                 {"type": "assistant", "timestamp": "2026-12-01T09:00:00.000Z"}]
        looked = [{"type": "tools-used", "tools": []}, {"type": "cost-state", "startTime": 1}]    # 点开看看时程序写的
        f = gui.WORKSPACE.parent / "order.jsonl"
        f.write_text("\n".join(json.dumps(x, separators=(",", ":")) for x in lines + looked), encoding="utf-8")
        self.addCleanup(f.unlink)
        want = int(gui.dt.datetime(2026, 12, 1, 9, tzinfo=gui.dt.timezone.utc).timestamp() * 1000)
        with mock.patch("claude_agent_sdk._internal.sessions._resolve_session_file_path", return_value=f):
            self.assertEqual(gui.last_activity(info(session_id="o1", last_modified=want + 86_400_000)), want)
        with mock.patch("claude_agent_sdk._internal.sessions._resolve_session_file_path", return_value=None), \
                mock.patch.object(gui, "log"):
            self.assertEqual(gui.last_activity(info(session_id="o2", last_modified=123)), 123)      # 读不了：老办法


class Titling(unittest.IsolatedAsyncioTestCase):
    async def test_a_failed_title_is_tried_again(self):
        """额度用完时标题起不成：记着那句话，下一轮再试；起的时候不带 /goal"""
        r = gui.Runner()
        r.emit, r.emit_meta, r.session_id = mock.AsyncMock(), mock.AsyncMock(), "s"
        with mock.patch.object(gui, "api_client", side_effect=RuntimeError("limit")), mock.patch.object(gui, "log"):
            await r.auto_title("s", "/goal build it")
        self.assertEqual(r.untitled, "/goal build it")
        api = mock.Mock()
        api.messages.create.return_value = types.SimpleNamespace(
            usage=types.SimpleNamespace(input_tokens=1, output_tokens=1), content=[types.SimpleNamespace(type="text", text="Build It")])
        r.untitled, r.apply_title = None, mock.AsyncMock()
        with mock.patch.object(gui, "api_client", return_value=api), mock.patch.object(gui.ledger, "record"):
            await r.auto_title("s", "/goal build it")
        self.assertIsNone(r.untitled)
        self.assertTrue(api.messages.create.call_args.kwargs["messages"][0]["content"].endswith("\n\nbuild it"))
        r.apply_title.assert_awaited_once_with("s", "Build It", keep_custom=True)


class Switching(unittest.IsolatedAsyncioTestCase):
    async def test_new_chat_does_not_wait_for_the_old_program(self):
        """旧程序退出要约 1 秒：新对话先显示；再连接、删除、点回那个对话时才等它写完"""
        r = gui.Runner()
        r.emit, r.emit_meta = mock.AsyncMock(), mock.AsyncMock()
        gone = asyncio.Event()
        r.client, r.session_id = mock.Mock(disconnect=gone.wait), "old"
        await asyncio.wait_for(r.new_chat(), 1)
        self.assertIsNone(r.client)
        await asyncio.wait_for(r.wait_closed("another"), 1)           # 别的对话不用等
        for wait in (r.wait_closed("old"), r.wait_closed(), r.close_client()):
            t = asyncio.create_task(wait)
            await asyncio.sleep(0.01)
            self.assertFalse(t.done())
            t.cancel()
        self.assertEqual(list(r.closing.values()), ["old"])
        gone.set()
        await asyncio.wait_for(r.wait_closed("old"), 1)
        await asyncio.sleep(0)
        self.assertEqual(r.closing, {})


class Proxy(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.status, self.release = 200, asyncio.Event()

        async def upstream(request):
            resp = web.StreamResponse(status=self.status)
            await resp.prepare(request)
            await resp.write(b"event: ping\n\n")
            await self.release.wait()
            return resp
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", upstream)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        self.addAsyncCleanup(runner.cleanup)
        p = mock.patch.object(keyproxy, "UPSTREAM", f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}")
        p.start()
        self.addCleanup(p.stop)
        self.key = "k"
        self.proxy = await keyproxy.KeyProxy(lambda: self.key, log=lambda *_: None, check_pid=False).start()
        self.addAsyncCleanup(self.proxy.stop)

    async def ask(self, s):
        return await s.post(self.proxy.url + "/v1/messages", json={}, headers={"x-api-key": self.proxy.token})

    async def test_a_rejected_key_is_not_retried(self):
        """key 过期（401）、没权限（403）：告诉 Claude 程序别重试；服务器忙（529）照常重试"""
        self.release.set()
        async with ClientSession() as s:
            for status, want in ((401, "false"), (403, "false"), (529, None), (429, None)):
                self.status = status
                r = await self.ask(s)
                self.assertEqual((r.status, r.headers.get("x-should-retry")), (status, want))
            self.key = ""
            r = await self.ask(s)
            self.assertEqual((r.status, r.headers.get("x-should-retry")), (401, "false"))

    async def test_knows_how_long_the_server_has_been_silent(self):
        self.assertIsNone(self.proxy.quiet_since())                    # 没有请求在等
        t0 = time.time()
        async with ClientSession() as s:
            r = await self.ask(s)
            await r.content.readany()
            at = self.proxy.quiet_since()
            self.assertGreaterEqual(at, t0 - 0.1)
            await asyncio.sleep(0.2)
            self.assertEqual(self.proxy.quiet_since(), at)             # 没有新数据：时间不动
            self.release.set()
            await r.read()
            await asyncio.sleep(0.05)
        self.assertIsNone(self.proxy.quiet_since())


class CapReached(unittest.IsolatedAsyncioTestCase):
    async def test_the_reason_ends_up_last(self):
        """花到目标预算停下：原因挪到最后面；你自己点的停止还是只说“已停止”"""
        r = gui.Runner()
        r.emit, r.emit_meta, r.stop = mock.AsyncMock(), mock.AsyncMock(), mock.AsyncMock()
        r.goal = {"status": "active", "budget": 1, "spent": 0.5, "text": "x"}
        r.live_cost = 0.6
        await r.check_live_budget()
        await r.add({"kind": "assistant", "text": "one more step"})
        await r.stopped_notice()
        shown = [i for i in r.items if not i.get("hidden")]
        self.assertEqual([i["kind"] for i in shown], ["assistant", "notice"])
        self.assertIn("$1", shown[-1]["text"])
        await r.stopped_notice()
        self.assertEqual(r.items[-1]["text"], gui._t("已停止。"))


class NoticeStyle(unittest.TestCase):
    def test_notice_levels_do_not_share_a_class_with_anything_else(self):
        """“提示”级的说明曾经和图表悬浮框重名（.tip），被 position: absolute 挪到屏幕外，一直没人看见"""
        import re
        css = (gui.ROOT / "app/gui/style.css").read_text(encoding="utf-8")
        used = set(re.findall(r'notice\(\s*"(\w+)"', (gui.ROOT / "app/gui.py").read_text(encoding="utf-8")))
        self.assertLessEqual({"tip", "info", "warn", "error"}, used | {"warn"})
        for level in used | {"warn"}:
            for rule in re.findall(rf"(?m)^\s*\.{level}\b[^{{]*{{([^}}]*)}}", css):
                self.assertNotIn("position", rule, level)


if __name__ == "__main__":
    unittest.main()
