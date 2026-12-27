"""2026-12-27 加的两样：缓存保留 1 小时以上（快过期时自动续）、Agent 干活时插话。"""

from __future__ import annotations

import json
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import _support  # noqa: F401  （先导入：准备临时文件夹、固定界面语言）
import common
import gui
import keyproxy
from aiohttp import ClientSession, web
from claude_agent_sdk import UserMessage

SID = "11111111-2222-3333-4444-555555555555"
FAKE = "sk-ant-api03-" + "x" * 30


def main_body(**extra) -> bytes:
    d = {"model": "claude-opus-5-6", "max_tokens": 64000, "stream": True, "thinking": {"type": "adaptive"},
         "metadata": {"user_id": json.dumps({"session_id": SID})}, "tools": [{"name": "Agent", "input_schema": {}}],
         "system": [{"type": "text", "text": "你好 \ud83d", "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
         "messages": [{"role": "user", "content": "x"}], **extra}
    return json.dumps(d, separators=(",", ":")).encode()


class RefreshBody(unittest.TestCase):
    def test_only_the_main_conversation_is_kept(self):
        self.assertTrue(keyproxy.is_main_request(main_body()))
        self.assertFalse(keyproxy.is_main_request(main_body(tools=[{"name": "Read"}])))            # 帮手：不能再派帮手
        five = main_body().replace(b'"ttl":"1h"', b'"ttl":"5m"')
        self.assertFalse(keyproxy.is_main_request(five))
        # 对话里写着一模一样的字：引号前有反斜杠，不会认错
        said = main_body(tools=[], messages=[{"role": "user", "content": '"name":"Agent"'}])
        self.assertFalse(keyproxy.is_main_request(said))

    def test_nothing_is_generated_and_the_rest_is_unchanged(self):
        d = json.loads(keyproxy.refresh_body(main_body()))
        before = json.loads(main_body())
        self.assertEqual(d.pop("max_tokens"), 0)
        self.assertNotIn("stream", d)
        before.pop("max_tokens"), before.pop("stream")
        self.assertEqual(d, before)

    def test_refused_combinations_are_not_sent(self):
        for extra in ({"thinking": {"type": "enabled", "budget_tokens": 2000}}, {"tool_choice": {"type": "any"}},
                      {"output_config": {"format": {"type": "json_schema"}}}, {"compaction": {"x": 1}}):
            self.assertIsNone(keyproxy.refresh_body(main_body(**extra)), extra)


class Forwarding(unittest.IsolatedAsyncioTestCase):
    """真的过一遍转发：主对话的请求留下来，续的时候带真 key、不生成回答。"""

    async def asyncSetUp(self):
        self.seen, self.status = [], 200

        async def upstream(request):
            self.seen.append((dict(request.headers), json.loads(await request.read())))
            if self.status != 200:
                return web.json_response({"error": "x"}, status=self.status)
            return web.json_response({"model": "claude-opus-5-6", "usage": {"cache_read_input_tokens": 9000}})
        app = web.Application()
        app.router.add_route("*", "/{t:.*}", upstream)
        self.up = web.AppRunner(app)
        await self.up.setup()
        site = web.TCPSite(self.up, "127.0.0.1", 0)
        await site.start()
        patch = mock.patch.object(keyproxy, "UPSTREAM", f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}")
        patch.start()
        self.addCleanup(patch.stop)
        self.proxy = await keyproxy.KeyProxy(lambda: FAKE, log=lambda m: None, check_pid=False).start()

    async def asyncTearDown(self):
        await self.proxy.stop()
        await self.up.cleanup()

    async def post(self, body):
        async with ClientSession() as s, s.post(self.proxy.url + "/v1/messages?beta=true", data=body,
                                                headers={"x-api-key": self.proxy.token, "anthropic-beta": "b1"}) as r:
            await r.read()

    async def test_refresh(self):
        self.assertFalse((await self.proxy.refresh())["again"])           # 还没有可续的
        await self.post(main_body())
        await self.post(main_body(tools=[]))                              # 帮手的请求不会顶掉主对话的
        self.assertNotIn(FAKE, repr(self.proxy.kept))                     # 留下来的里面没有真 key
        r = await self.proxy.refresh()
        self.assertEqual(r["usage"]["cache_read_input_tokens"], 9000)
        headers, body = self.seen[-1]
        self.assertEqual((body["max_tokens"], body.get("stream"), len(body["tools"])), (0, None, 1))
        low = {k.lower(): v for k, v in headers.items()}
        self.assertEqual((low["x-api-key"], low["anthropic-beta"]), (FAKE, "b1"))

    async def test_failures(self):
        await self.post(main_body())
        for status, again in ((529, True), (429, True), (400, False), (401, False)):
            self.status = status
            r = await self.proxy.refresh()
            self.assertEqual((r["again"], "usage" in r), (again, False), status)
        self.proxy.kept = None
        await self.post(main_body())                                      # 出错的请求不留（缓存没建起来）
        self.assertIsNone(self.proxy.kept)


class Base(unittest.IsolatedAsyncioTestCase):
    def runner(self) -> gui.Runner:
        proxy = SimpleNamespace(kept=None, refresh=mock.AsyncMock(return_value={
            "usage": {"input_tokens": 2, "cache_read_input_tokens": 100_000, "cache_creation_input_tokens": 0},
            "model": "claude-opus-5-6", "at": time.time()}))
        for p in (mock.patch.object(keyproxy, "ACTIVE", proxy), mock.patch.object(gui.ledger, "record"),
                  mock.patch.object(gui.ledger, "spend_cap_hit", return_value=None)):
            p.start()
            self.addCleanup(p.stop)
        r = gui.Runner()
        r.s.update(cache_1h=True, cache_keep=4, sandbox=True, idle_compact=True, idle_compact_min=50_000, budget=20.0)
        r.session_id, r.model, r.turn_kind = SID, "claude-opus-5-6", "normal"
        r.cost_offset, r.cost_seen = 0.0, 0.0
        proxy.kept = {"body": main_body(), "path": "/v1/messages", "headers": {}, "at": time.time()}
        self.proxy = proxy
        return r


class KeepCache(Base):
    def idle(self, r, minutes: float) -> None:
        r.live_reqs = [{"who": "main", "in": 2, "cr": 120_000, "cw": 0, "out": 10, "t0": time.time() - minutes * 60}]
        r.result_ok = True
        r.note_activity()
        r.last_active = time.time() - minutes * 60

    async def test_renews_just_before_it_expires(self):
        r = self.runner()
        self.idle(r, 50)
        self.assertFalse(await r.keep_cache())
        self.idle(r, 57.5)
        self.assertTrue(await r.keep_cache())
        self.assertAlmostEqual(r.cost_offset, 0.020008, places=6)         # 10 万 token 按缓存读：$0.02
        name, sid, cost, usage, model = gui.ledger.record.call_args[0]
        self.assertEqual((name, sid, usage["cache_read"], model), ("keep", SID, 100_000, "claude-opus-5-6"))
        self.assertEqual(r.keep_left(), 2)
        self.assertFalse(await r.keep_cache())                            # 刚续过，不会马上又续

    async def test_stops_after_the_chosen_hours(self):
        r = self.runner()
        self.idle(r, 57.5)
        for _ in range(3):
            self.assertTrue(await r.keep_cache())
            r.cache_at = time.time() - 57.5 * 60
        self.assertFalse(await r.keep_cache())
        self.assertEqual(self.proxy.refresh.await_count, 3)               # 4 小时 = 官方的 1 小时 + 续 3 次

    async def test_default_is_the_official_hour(self):
        r = self.runner()
        r.s["cache_keep"] = 1
        self.idle(r, 57.5)
        self.assertFalse(await r.keep_cache())
        self.proxy.refresh.assert_not_awaited()

    async def test_never_after_it_expired(self):
        """电脑睡过去了、错过了时间：过期以后再读等于按 2 倍价重写，不续"""
        r = self.runner()
        self.idle(r, 59.5)
        self.assertFalse(await r.keep_cache())
        self.proxy.refresh.assert_not_awaited()
        self.assertEqual(r.keep_left(), 0)

    async def test_not_when_it_would_be_useless(self):
        for name, change in (("换了模型", {"model": "claude-sonnet-5-5"}), ("换了思考强度", {"effort": "max"}), ("在干活", {"busy": True}),
                             ("别的对话", {"session_id": "99999999-0000"}), ("5 分钟缓存", {"short_cache": True})):
            r = self.runner()
            self.idle(r, 57.5)
            for k, v in change.items():
                setattr(r, k, v)
            self.assertFalse(await r.keep_cache(), name)
            self.proxy.refresh.assert_not_awaited()

    async def test_spend_caps(self):
        r = self.runner()
        self.idle(r, 57.5)
        r.cost_offset = 20.0                                              # 这个对话到上限了
        self.assertFalse(await r.keep_cache())
        self.proxy.refresh.assert_not_awaited()

    async def test_a_miss_does_not_repeat(self):
        """没读到缓存、反而整段重写了：钱照记，不再续"""
        r = self.runner()
        self.idle(r, 57.5)
        self.proxy.refresh.return_value["usage"] = {"cache_read_input_tokens": 0, "cache_creation_input_tokens": 100_000}
        self.assertTrue(await r.keep_cache())
        self.assertAlmostEqual(r.cost_offset, 0.8, places=5)
        self.assertEqual(r.keep_left(), 0)

    async def test_network_trouble_is_retried_a_little_later(self):
        r = self.runner()
        self.idle(r, 57.5)
        self.proxy.refresh.return_value = {"error": "x", "again": True}
        self.assertFalse(await r.keep_cache())
        self.assertFalse(await r.keep_cache())
        self.assertEqual(self.proxy.refresh.await_count, 1)               # 20 秒内不重试
        self.assertFalse(await r.keep_cache(time.time() + 21))
        self.assertEqual(self.proxy.refresh.await_count, 2)
        self.proxy.refresh.return_value = {"error": "x", "again": False}
        await r.keep_cache(time.time() + 50)
        self.assertEqual(r.keep_left(), 0)

    async def test_switching_chats_meanwhile(self):
        """续的那几秒里换了对话：钱记在原来的对话上，新对话的数不动"""
        r = self.runner()
        self.idle(r, 57.5)

        async def slow():
            r.session_id, r.cost_offset = "other", 1.0
            return {"usage": {"cache_read_input_tokens": 1000}, "model": "claude-opus-5-6", "at": 1.0}
        self.proxy.refresh = slow
        self.assertTrue(await r.keep_cache())
        self.assertEqual(gui.ledger.record.call_args[0][1], SID)
        self.assertEqual((r.cost_offset, r.keep_done), (1.0, 0))

    async def test_idle_compaction_waits_for_the_last_renewal(self):
        r = self.runner()
        self.idle(r, 51)
        self.assertFalse(r.idle_compact_due())                            # 还会续：先不压缩
        self.assertAlmostEqual(r.idle_compact_at(), r.cache_at + 3 * gui.KEEP_EVERY + gui.IDLE_COMPACT_AFTER, delta=1)
        r.keep_done, r.cache_at = 3, time.time() - 51 * 60                # 续完最后一次又过了 51 分钟
        r.last_active = time.time() - 4 * 3600
        self.assertTrue(r.idle_compact_due())

    async def test_shown_until_when(self):
        r = self.runner()
        self.idle(r, 10)
        self.assertAlmostEqual(r.cache_until(), r.cache_at + 3600 + 3 * gui.KEEP_EVERY, delta=1)
        r.s["cache_keep"] = 1
        self.assertAlmostEqual(r.cache_until(), r.cache_at + 3600, delta=1)
        r.s["cache_1h"] = False
        self.assertAlmostEqual(r.cache_until(), r.cache_at + 300, delta=1)
        r.model = "claude-sonnet-5-5"
        self.assertEqual(r.cache_until(), 0)

    def test_setting(self):
        for v, want in ((0, ("0", "1")), (1, ("1", "1")), (8, ("1", "8"))):
            out = MORE({"cache_hours": v})
            self.assertEqual((out["CACHE_1H"], out["CACHE_KEEP_HOURS"]), want)
        for v in (3, "4", True, None, 24):
            self.assertIsInstance(MORE({"cache_hours": v}), str, v)
        for raw, want in (("4", 4), ("", 1), ("3", 1), ("abc", 1), ("999", 1), (None, 1)):
            self.assertEqual(common._keep_hours(raw), want)


MORE = gui.more_settings_env


class Steer(Base):
    def working(self) -> gui.Runner:
        r = self.runner()
        r.busy, r.interrupted, r.user_stopped = True, False, False
        r.last_turn = ("做个表", None, [], None, None)
        r.client = SimpleNamespace(query=mock.AsyncMock(), disconnect=mock.AsyncMock())
        r.close_client = mock.AsyncMock()
        return r

    async def ws(self, r, **m):
        with mock.patch.object(gui, "RUNNER", r):
            await gui.on_ws_message(SimpleNamespace(send_str=mock.AsyncMock()), m)

    async def test_waits_for_the_current_step(self):
        r = self.working()
        await self.ws(r, type="send", text="后面再做这个")
        await self.ws(r, type="steer", text="改成英文")
        r.client.query.assert_not_awaited()                               # 一收到不马上交（正在写最后的回答时会另起一轮）
        self.assertEqual([q["text"] for q in r.queue], ["改成英文", "后面再做这个"])
        await r.on_post_tool({"agent_id": "a1"}, None, None)              # 帮手里面的一步做完：不算
        r.client.query.assert_not_awaited()
        await r.on_post_tool({}, None, None)
        r.client.query.assert_awaited_once_with("改成英文")
        self.assertEqual([q["text"] for q in r.queue], ["后面再做这个"])
        self.assertEqual(r.meta()["steering"], ["改成英文"])
        await r.handle(UserMessage(content="改成英文"), "做个表", time.time())
        self.assertEqual((r.items[-1]["text"], r.items[-1]["steer"], r.steer_sent), ("改成英文", True, []))
        self.assertIn("改成英文", r.last_turn[0])                          # 重新生成时也带上
        self.assertEqual(r.last_turn[1], "做个表")                         # 对话里仍然只显示原话

    async def test_failed_steps_count_too(self):
        r = self.working()
        await self.ws(r, type="steer", text="别用这个库")
        await r.on_tool_failed({}, None, None)
        r.client.query.assert_awaited_once()

    async def test_promote_edit_and_goals(self):
        r = self.working()
        await self.ws(r, type="goal", text="写报告")
        await self.ws(r, type="send", text="第二句")
        shown = gui.queue_label(r.queue[1])
        await self.ws(r, type="steer_queued", idx=0, text=gui.queue_label(r.queue[0]))      # 目标要在新对话里做，不能插
        self.assertFalse(any(q.get("steer") for q in r.queue))
        await self.ws(r, type="steer_queued", idx=0, text=shown)          # 位置对不上：按字找
        self.assertEqual((r.queue[0]["text"], r.queue[0]["steer"]), ("第二句", True))
        self.assertEqual([(q["steer"], q["goal"], q["text"]) for q in r.meta()["queue_items"]],
                         [(True, False, "第二句"), (False, True, "")])

    async def test_not_into_compaction_or_after_stop(self):
        for change in ({"turn_kind": "compact"}, {"last_turn": None}, {"interrupted": True}, {"client": None}):
            r = self.working()
            r.queue = [{"text": "x", "files": [], "steer": True}]
            client = r.client
            for k, v in change.items():
                setattr(r, k, v)
            await r.hand_over()
            client.query.assert_not_awaited()
            self.assertEqual(len(r.queue), 1, change)

    async def test_unread_notes_never_start_a_turn_of_their_own(self):
        """交出去了、它还没读到，这一轮就结束了：关掉进程（不然它自己接着跑一轮），话放回队里照常发；你点的停止就不发"""
        for stopped, left in ((False, ["x"]), (True, [])):
            r = self.working()
            r.queue, r.user_stopped = [], stopped
            r.steer_sent = [{"text": "x", "files": [], "steer": True, "prompt": "x"}]
            await r.steer_leftover()
            r.close_client.assert_awaited_once()
            self.assertEqual(([q["text"] for q in r.queue], r.steer_sent), (left, []))

    async def test_failed_hand_over_stays_queued(self):
        r = self.working()
        r.queue = [{"text": "x", "files": ["a.txt"], "steer": True}]
        r.client.query.side_effect = OSError("gone")
        await r.hand_over()
        self.assertEqual((len(r.queue), r.steer_sent), (1, []))

    async def test_files_and_goal_check(self):
        r = self.working()
        r.goal, r.goal_in_turn = {"text": "写报告", "status": "active"}, True
        r.queue = [{"text": "照这个格式", "files": ["uploads/a.docx"], "steer": True}]
        await r.hand_over()
        sent = r.client.query.await_args[0][0]
        self.assertIn("uploads/a.docx", sent)
        await r.on_steer_seen(sent)
        self.assertEqual(r.items[-1]["files"], ["a.docx"])
        self.assertIn("照这个格式", gui.goal_with_notes(r.goal))            # 验收员也知道你中途补充了什么
        self.assertEqual(gui.goal_with_notes({"text": "写报告"}), "写报告")

    async def test_idle_steer_is_a_normal_message(self):
        r = self.runner()
        r.busy = False
        r.send = mock.AsyncMock()
        await self.ws(r, type="steer", text="你好")
        r.send.assert_awaited_once()

    def test_history_shows_it(self):
        note = {"type": "attachment", "uuid": "b", "parentUuid": "a", "attachment": {
            "type": "queued_command", "prompt": "改成英文", "commandMode": "prompt"}}
        self.assertEqual(gui.steer_text(note), "改成英文")
        self.assertEqual(gui.steer_text({**note, "isSidechain": True}), "")
        for a in ({"type": "queued_command", "prompt": "<task-notification>", "commandMode": "task-notification"},
                  {"type": "file", "prompt": "x", "commandMode": "prompt"}):
            self.assertEqual(gui.steer_text({"type": "attachment", "attachment": a}), "")
        with mock.patch.object(gui, "full_transcript", return_value=[
                {"type": "user", "message": {"content": "做个表"}}, note]):
            items, _ = gui.history_items(SID)
        self.assertEqual([(i["text"], bool(i.get("steer"))) for i in items], [("做个表", False), ("改成英文", True)])


class LatestModel(unittest.IsolatedAsyncioTestCase):
    """.env 里可以只写 opus / sonnet / haiku：自动用最新一代，不用每出一代就逐项改"""

    def test_family_names_follow_the_newest(self):
        with mock.patch.dict(common.LATEST_MODEL, {"opus": "claude-opus-9"}):
            self.assertEqual(common.latest_model(" Opus "), "claude-opus-9")
        self.assertEqual(common.latest_model("claude-opus-5-5"), "claude-opus-5-5")
        self.assertEqual(common.latest_model(""), "")
        for f, mid in common.LATEST_MODEL.items():
            self.assertIn(mid, gui.MODEL_IDS, f)                      # 换新一代时：模型列表、价格表要一起加
            self.assertIn(mid, common.PRICES, f)

    def test_page_shows_the_choice_but_requests_use_the_real_id(self):
        s = {**gui.Runner().s, "main_model": common.LATEST_MODEL["opus"], "worker_model": "claude-sonnet-5-5", "goal_model": "",
             "model_choice": {"main_model": "opus", "worker_model": "claude-sonnet-5-5", "goal_model": ""}}
        j = gui.settings_json(s)
        self.assertEqual((j["main_model"], j["more"]["worker_model"], j["goal_model"]), ("opus", "claude-sonnet-5-5", ""))
        ids = [c["id"] for c in j["choices"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertLessEqual({"opus", "sonnet", "haiku", "fable", "claude-opus-5-5", "claude-sonnet-5-5"}, set(ids))
        s["model_choice"]["main_model"] = common.LATEST_MODEL["opus"]   # 固定在现在这一代的：也列出来，不会显示成没选
        self.assertIn(common.LATEST_MODEL["opus"], [c["id"] for c in gui.settings_json(s)["choices"]])

    async def test_saving_something_else_keeps_the_family_name(self):
        """只改每日上限：.env 里的 opus 不能被换成写死的型号"""
        r = gui.Runner()
        r.s.update(main_model=common.LATEST_MODEL["opus"], goal_model="", model_choice={"main_model": "opus", "goal_model": ""})
        r.emit_meta, r.set_approval = mock.AsyncMock(), mock.AsyncMock()
        for body, want in (({"daily_cap": 10}, "opus"), ({"main_model": "sonnet"}, "sonnet"), ({"main_model": "claude-opus-5-5"}, "claude-opus-5-5")):
            r.set_model = mock.AsyncMock()
            with mock.patch.object(gui, "RUNNER", r), mock.patch.object(gui, "update_env") as upd, \
                    mock.patch.object(gui, "load_settings", return_value=r.s), mock.patch.object(gui, "jbody", mock.AsyncMock(return_value=body)):
                self.assertTrue(json.loads((await gui.api_save_settings(None)).text)["ok"], body)
            self.assertEqual(upd.call_args[0][0]["MAIN_MODEL"], want)
            if want == "opus":
                r.set_model.assert_not_awaited()
            else:
                r.set_model.assert_awaited_once_with(common.latest_model(want), user=True)   # 当前对话换的是真正的型号
        self.assertEqual(gui.more_settings_env({"worker_model": "sonnet"}), {"WORKER_MODEL": "sonnet"})
        self.assertIsInstance(gui.more_settings_env({"worker_model": "gpt"}), str)


if __name__ == "__main__":
    unittest.main()
