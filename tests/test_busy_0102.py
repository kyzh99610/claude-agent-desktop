"""2027-01-02 从一次真实的长任务里找到的毛病：
- Opus 繁忙了二十来秒，Claude 程序就换成备用模型，整个对话重新读一遍，那一步多花了 $1，页面上也没说。长对话先等它恢复。
- 文件夹太大没开自动存档时，“这一轮做好的文件”一直是空的，验收员也被告知“没有文件改动”。
- “该收尾了”说早了（$7 的事还剩 $3.3）；做完以后上下文显示 0。"""
import asyncio
import json
import os
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import _support
from aiohttp import ClientSession, web
from claude_agent_sdk import SystemMessage

import gui
import keyproxy
import snapshots
from test_task_cap_0102 import runner, said

OPUS, SONNET = "claude-opus-5-6", "claude-sonnet-5-6"


def main_body(main=True):
    return json.dumps({"model": OPUS, "system": [{"type": "text", "text": "x", "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
                       "tools": [{"name": "Agent"}] if main else [], "messages": []}, separators=(",", ":")).encode()


def req(tokens=0, out=0, model=OPUS, **kw):
    return {"model": model, "who": "main", "in": 0, "cr": tokens, "cw": 0, "w1h": None, "w5m": None, "out": out,
            "p": gui.price_for(model), **kw}


class Relay(unittest.IsolatedAsyncioTestCase):
    """本机转发：主对话的请求没发成，自己等几秒再发。"""

    async def asyncSetUp(self):
        self.answers, self.seen, self.asked = [], 0, []

        async def upstream(request):
            self.seen += 1
            return web.json_response({"ok": 1}, status=self.answers.pop(0) if self.answers else 200)
        app = web.Application()
        app.router.add_route("*", "/{t:.*}", upstream)
        self.up = web.AppRunner(app)
        await self.up.setup()
        site = web.TCPSite(self.up, "127.0.0.1", 0)
        await site.start()
        self.patch = mock.patch.object(keyproxy, "UPSTREAM", f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}")
        self.patch.start()
        self.addCleanup(mock.patch.stopall)
        self.proxy = await keyproxy.KeyProxy(lambda: "sk-fake", log=lambda m: None, check_pid=False).start()
        self.waits = [0.05] * 50

        async def on_busy(status):
            self.asked.append(status)
            return self.waits.pop(0) if self.waits else None
        self.proxy.on_busy = on_busy

    async def asyncTearDown(self):
        await self.proxy.stop()
        await self.up.cleanup()

    async def post(self, body=None, timeout=10):
        async with ClientSession() as s, s.post(self.proxy.url + "/v1/messages", data=body or main_body(), timeout=timeout,
                                                headers={"x-api-key": self.proxy.token}) as r:
            await r.read()
            return r.status

    async def test_waits_and_sends_again(self):
        self.answers = [529, 503]
        self.assertEqual(await self.post(), 200)
        self.assertEqual((self.asked, self.seen), ([529, 503], 3))

    async def test_gives_up_when_told(self):
        self.answers, self.waits = [529] * 9, [0.05]
        self.assertEqual(await self.post(), 529)
        self.assertEqual(self.seen, 2)

    async def test_only_the_main_chat_and_only_outages(self):
        self.answers = [529]
        self.assertEqual(await self.post(main_body(False)), 529)          # 帮手的、起标题的：照常
        for status in (400, 401, 429):
            self.answers = [status]
            self.assertEqual(await self.post(), status)
        self.assertEqual(self.asked, [])

    async def test_offline(self):
        self.waits = [0.05]
        with mock.patch.object(keyproxy, "UPSTREAM", "http://127.0.0.1:9"):
            self.assertEqual(await self.post(), 502)
        self.assertEqual(self.asked, [502, 502])
        self.assertTrue(self.proxy.down_at)

    async def test_stops_when_the_program_hangs_up(self):
        self.answers, self.waits = [529] * 9, [1.2] * 9
        with self.assertRaises(asyncio.TimeoutError):
            await self.post(timeout=0.5)
        await asyncio.sleep(1.5)
        self.assertEqual(self.seen, 1)
        self.assertEqual(self.proxy.last_data, {})

    async def test_a_broken_answer_never_blocks_the_request(self):
        self.proxy.on_busy = mock.AsyncMock(side_effect=ValueError)
        self.answers = [529]
        self.assertEqual(await self.post(), 529)


class WaitOut(unittest.IsolatedAsyncioTestCase):
    def long_chat(self, tokens=280000, **kw):
        r = runner(self, model=OPUS, live_reqs=[req(tokens)], **kw)
        r.s = {**r.s, "fallback_model": SONNET, "cache_1h": True}
        return r

    async def test_a_long_chat_waits_then_lets_it_swap(self):
        r = self.long_chat()
        self.assertAlmostEqual(r.swap_cost(), 1.06, delta=0.05)           # 真实那次是 $1.07
        self.assertEqual(await r.wait_out(529), gui.HOLD_STEPS[0])
        self.assertEqual(await r.wait_out(529), gui.HOLD_STEPS[1])
        notes = [i for i in r.items if i["kind"] == "notice"]
        self.assertEqual(len(notes), 1)                                   # 一条提示里更新，不刷屏
        self.assertIn("约多花 $1.06", notes[0]["text"])
        r.hold_at = time.time() - gui.HOLD_MAX - 1
        self.assertIsNone(await r.wait_out(529))

    async def test_no_waiting_when_it_makes_no_sense(self):
        self.assertIsNone(await self.long_chat(tokens=20000).wait_out(529))      # 短对话：换了也不多花什么
        self.assertIsNone(await self.long_chat(interrupted=True).wait_out(529))
        self.assertIsNone(await self.long_chat(swapped=SONNET).wait_out(529))
        for spare in (None, "", OPUS):                                           # 没有备用的：Claude 程序自己会一直重试
            r = self.long_chat()
            r.s["fallback_model"] = spare
            self.assertIsNone(await r.wait_out(529))

    async def test_says_when_the_model_changed(self):
        r = self.long_chat()
        await r.wait_out(529)
        ev = lambda model, nested=None: SimpleNamespace(event={"type": "message_start", "message": {"model": model}},  # noqa: E731
                                                        parent_tool_use_id=nested)
        self.assertFalse(await r.model_swapped(ev(OPUS)))
        self.assertFalse(await r.model_swapped(ev(SONNET, "helper")))            # 帮手本来就用别的模型
        self.assertTrue(await r.model_swapped(ev(SONNET + "-20261201")))
        self.assertIsNone(r.retry_idx)
        self.assertIn("换成 Sonnet 5.6 接着做", r.items[0]["text"])
        self.assertIn("约多花 $1.06", r.items[0]["text"])
        self.assertFalse(await r.model_swapped(ev(SONNET)))                      # 一轮只说一次
        self.assertEqual(len(r.items), 1)

    async def test_recovered(self):
        r = self.long_chat()
        await r.wait_out(529)
        await r.retry_recovered()
        self.assertEqual((r.hold_at, r.holds, r.retry_idx), (0.0, 0, None))
        self.assertIn("已恢复", r.items[0]["text"])


class Reminders(unittest.IsolatedAsyncioTestCase):
    def test_not_too_early(self):
        """真实那次的最近几步（$）：以前在还剩 $3.3 时就说“开始收尾，不开新的部分”。"""
        r = runner(self, turn_cap=7.0, live_cost=3.70)
        r.live_reqs = [req(out=round(c / 20 * 1e6)) for c in (0.227, 0.067, 0.571, 0.438, 0.301, 0.354)]
        self.assertIn("花了一半", said({"hookSpecificOutput": {"additionalContext": "".join(r.money_notes())}}))
        r.live_cost = 5.5
        self.assertIn("开始收尾", "".join(r.money_notes()))
        r.live_cost = 6.35
        self.assertIn("马上到了", "".join(r.money_notes()))

    async def test_context_size_without_an_answer(self):
        for usage in (mock.AsyncMock(side_effect=asyncio.TimeoutError), mock.AsyncMock(return_value={"totalTokens": 0})):
            r = runner(self, client=SimpleNamespace(get_context_usage=usage), live_reqs=[req(263958, 529)], nudged=True)
            await r.update_context()
            self.assertEqual(r.context_tokens, 264487)


    async def test_the_cap_is_said_again_after_compaction(self):
        """压缩把前面的提醒也压掉了：真实那次 Agent 后来只看到“USD budget: $6.77/$41.77”，不确定自己的上限是多少"""
        r = runner(self, turn_cap=10.0, live_cost=5.1)
        self.assertIn("花了一半", said(await r.on_post_tool({}, "t", None)))
        r.silent_tools = 0
        self.assertEqual(said(await r.on_post_tool({}, "t", None)), "")
        await r.handle(SystemMessage(subtype="compact_boundary", data={"compact_metadata": {"trigger": "auto"}}), "", 0.0)
        r.silent_tools = 0
        self.assertIn("上限 $10.00", said(await r.on_post_tool({}, "t", None)))

    async def test_context_size_follows_the_work(self):
        """以前整个任务期间都是开始时的数：新对话做半小时，页面上一直是 0"""
        r = runner(self)
        r.emit = mock.AsyncMock()
        start = lambda read, nested=None: SimpleNamespace(parent_tool_use_id=nested, event={"type": "message_start", "message": {  # noqa: E731
            "model": OPUS, "usage": {"input_tokens": 2, "cache_read_input_tokens": read, "output_tokens": 1}}})
        await r.track_live_cost(start(90000))
        await r.track_live_cost(start(5000, "helper"))                    # 帮手有自己的上下文，不算
        self.assertEqual(r.context_tokens, 90003)
        self.assertIn(90003, [c.args[0].get("ctx") for c in r.emit.await_args_list])
        await r.track_live_cost(start(30000))                             # 压缩过：跟着变小
        self.assertEqual(r.context_tokens, 30003)


class NoSnapshots(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ws = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.ws)
        for m in (snapshots, gui):
            p = mock.patch.object(m, "WORKSPACE", self.ws)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(snapshots, "available", lambda: False)
        p.start()
        self.addCleanup(p.stop)
        self.t0 = time.time()
        for rel in ("output/art/new.jpg", "src/old.py", "src/edited.py", ".cache/x.bin", "node_modules/a/b.js", "uploads/mine.png"):
            f = self.ws / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"1")
        os.utime(self.ws / "src/old.py", (self.t0 - 900, self.t0 - 900))

    def test_finds_what_this_turn_made(self):
        self.assertEqual({f["path"] for f in snapshots.recent_files(self.t0 - 1)},
                         {"output/art/new.jpg", "src/old.py", "src/edited.py"})      # old.py 是刚复制进来的：创建时间是现在
        later = time.time() + 2
        os.utime(self.ws / "src/edited.py", (later + 1, later + 1))
        got = snapshots.recent_files(later)
        self.assertEqual([(f["path"], f["status"]) for f in got], [("src/edited.py", "M")])

    def test_the_goal_check_sees_them(self):
        self.assertEqual(snapshots.changed_files("", 20, "", 0.0), [])
        lines = snapshots.changed_files("", 20, "src/edited.py", self.t0 - 1)
        self.assertTrue(lines[0].startswith("新建 src/edited.py"), lines)
        self.assertEqual(len(lines), 3)
        self.assertEqual(len(gui.written_files(lines)), 3)
        self.assertGreater(runner(self).new_goal("做完它", "")["since"], self.t0 - 1)

    def test_reopened_chats(self):
        turn = {"at": time.time() + 1, "cost": 0.1, "total": 0.1, "commit": "", "models": {}, "goal": None,
                "tokens": {k: 0 for k in ("input", "output", "cache_read", "cache_write")}}
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(self.t0 - 1))
        rows = [{"type": "user", "uuid": "u1", "timestamp": stamp, "message": {"role": "user", "content": "画一张图"}},
                {"type": "assistant", "uuid": "a1", "timestamp": stamp, "message": {"role": "assistant", "model": OPUS, "content": [
                    {"type": "text", "text": "画好了：output/art/new.jpg"}]}}]
        with mock.patch.object(gui, "full_transcript", lambda sid: rows):
            items, _ = gui.transcript_items("s1", [turn])
        card = next(i for i in items if i["kind"] == "turn")
        self.assertIn("output/art/new.jpg", [f["path"] for f in card["files"]])
        self.assertEqual((card["outs_total"], card["can_undo"]), (1, False))


if __name__ == "__main__":
    unittest.main()
