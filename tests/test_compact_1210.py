"""2026-12-10 压缩和上下文（用户：“看看它的compact/auto compact功能和机制（以及context 分析）能否像claude desktop这样完美完善”，
之后说“开始修”）。

- 压缩过的对话重新打开：以前只剩压缩之后的部分，前面的全没了，压缩总结还当成你发的一大段英文；现在从头显示，压缩处一条分界线，总结收在里面
- 正在聊的时候自动压缩：对话里同样加一条分界线，这一轮结束后把总结补上
- 自动压缩以前不用我们的中文总结要求（只有手动压缩带着）；现在通过 PreCompact 钩子带上
- 上下文明细：像 Claude Code 的 /context，按 Claude 程序自己报的数分成几部分
- 安全沙盒开着却没准备好：不再悄悄退回不进沙盒的方式接着跑，而是不启动、说明原因和怎么关

都是离线测试：临时数据、假的 Claude 客户端，不连网、不花钱。
"""

import asyncio
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import unittest

import _support
import chat
import common
import gui
import keyproxy
import sandbox
from claude_agent_sdk import SystemMessage
from claude_agent_sdk._internal import sessions as sdk_sessions

FAKE = "sk-ant-api03-FAKE-" + "q9Z1" * 20
SUMMARY = "1. 用户的目标\n   - 做日志统计脚本，放 output/stats.py\n2. 已完成 / 还没完成\n   - 未完成：统计规则（未核实）"


def user(uid, parent, text, **extra):
    return {"type": "user", "uuid": uid, "parentUuid": parent, "sessionId": "s", "message": {"role": "user", "content": text}, **extra}


def assistant(uid, parent, text):
    return {"type": "assistant", "uuid": uid, "parentUuid": parent, "sessionId": "s",
            "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def boundary(uid, logical, pre=171840, post=7782, trigger="auto"):
    return {"type": "system", "subtype": "compact_boundary", "uuid": uid, "parentUuid": None, "logicalParentUuid": logical,
            "sessionId": "s", "compactMetadata": {"trigger": trigger, "preTokens": pre, "postTokens": post}}


def summary(uid, parent, text=SUMMARY):
    return user(uid, parent, "This session is being continued from a previous conversation.\n\n" + text,
                isCompactSummary=True, isVisibleInTranscriptOnly=True)


def jsonl(*entries) -> str:
    return "\n".join(json.dumps(e, ensure_ascii=False) for e in entries) + "\n"


def show(items):
    """条目的简写：(种类, 文字开头)。"""
    out = []
    for it in items:
        if it["kind"] == "compacted":
            out.append(("compacted", it["trigger"], it["pre"], it["post"]))
        else:
            out.append((it["kind"], (it.get("text") or "")[:12]))
    return out


class History(unittest.TestCase):
    """重新打开压缩过的对话"""

    def load(self, content):
        with mock.patch.object(sdk_sessions, "_read_session_file", lambda sid, d: content):
            return gui.history_items("sid-1")[0]

    def test_messages_before_compaction_are_back(self):
        """压缩前说过的话还在；压缩处一条分界线（自动、压缩前后多少 token），总结收在线里，不当成你发的话"""
        items = self.load(jsonl(
            user("u1", None, "我在做一个日志统计脚本"), assistant("a1", "u1", "收到"),
            boundary("b1", "a1"), summary("s1", "b1"),
            user("u2", "s1", "第 2 段第 3 行是什么？"), assistant("a2", "u2", "part 2 line 3")))
        self.assertEqual(show(items), [("user", "我在做一个日志统计脚本"), ("assistant", "收到"),
                                       ("compacted", "auto", 171840, 7782),
                                       ("user", "第 2 段第 3 行是什么？"[:12]), ("assistant", "part 2 line 3"[:12])])
        cut = items[2]
        self.assertIn("output/stats.py", cut["summary"])
        self.assertIn("output/stats.py", cut["html"])
        self.assertFalse(any(it["kind"] == "user" and "continued" in it.get("text", "") for it in items))

    def test_two_compactions_three_parts_in_order(self):
        items = self.load(jsonl(
            user("u1", None, "第一段"), assistant("a1", "u1", "一"),
            boundary("b1", "a1", 200000, 9000), summary("s1", "b1"),
            user("u2", "s1", "第二段"), assistant("a2", "u2", "二"),
            boundary("b2", "a2", 210000, 8000, "manual"), summary("s2", "b2", "第二次的总结"),
            user("u3", "s2", "第三段"), assistant("a3", "u3", "三")))
        self.assertEqual(show(items), [("user", "第一段"), ("assistant", "一"), ("compacted", "auto", 200000, 9000),
                                       ("user", "第二段"), ("assistant", "二"), ("compacted", "manual", 210000, 8000),
                                       ("user", "第三段"), ("assistant", "三")])
        self.assertIn("第二次的总结", items[5]["summary"])

    def test_bad_back_link_does_not_repeat_or_loop(self):
        """分界线指回去的那条其实在压缩之后（记录坏了）：不重复显示，也不会转圈停不下来"""
        items = self.load(jsonl(
            user("u1", None, "压缩前"), assistant("a1", "u1", "旧回答"),
            boundary("b1", "u2"), summary("s1", "b1"),
            user("u2", "s1", "压缩后"), assistant("a2", "u2", "新回答")))
        self.assertEqual(show(items), [("compacted", "auto", 171840, 7782), ("user", "压缩后"), ("assistant", "新回答")])

    def test_missing_back_link_shows_what_is_there(self):
        """分界线指向的消息不在记录里：照样显示压缩之后的部分"""
        items = self.load(jsonl(boundary("b1", "gone"), summary("s1", "b1"),
                                user("u2", "s1", "压缩后"), assistant("a2", "u2", "新回答")))
        self.assertEqual(show(items), [("compacted", "auto", 171840, 7782), ("user", "压缩后"), ("assistant", "新回答")])

    def test_uncompacted_conversation_unchanged(self):
        items = self.load(jsonl(user("u1", None, "你好"), assistant("a1", "u1", "你好！")))
        self.assertEqual(show(items), [("user", "你好"), ("assistant", "你好！")])

    def test_reader_breaks_falls_back_to_sdk(self):
        """自己读整个记录出错（SDK 内部改了）：退回 SDK 的读法，至少显示压缩之后的部分，不报“读取失败”"""
        msgs = [SimpleNamespace(type="user", message={"content": "压缩后的问题"}),
                SimpleNamespace(type="assistant", message={"content": [{"type": "text", "text": "回答"}]})]
        with mock.patch.object(sdk_sessions, "_parse_transcript_entries", side_effect=AttributeError("changed")), \
                mock.patch.object(sdk_sessions, "_read_session_file", lambda sid, d: "x"), \
                mock.patch.object(gui, "get_session_messages", lambda sid, directory=None: msgs):
            items = gui.history_items("sid-2")[0]
        self.assertEqual(show(items), [("user", "压缩后的问题"), ("assistant", "回答")])

    def test_latest_summary(self):
        content = jsonl(user("u1", None, "一"), assistant("a1", "u1", "回"), boundary("b1", "a1"), summary("s1", "b1", "最新的总结"),
                        user("u2", "s1", "二"))
        with mock.patch.object(sdk_sessions, "_read_session_file", lambda sid, d: content):
            self.assertIn("最新的总结", gui.latest_compact_summary("sid-3"))
        with mock.patch.object(sdk_sessions, "_read_session_file", lambda sid, d: None):
            self.assertEqual(gui.latest_compact_summary("sid-4"), "")


class LiveDivider(unittest.IsolatedAsyncioTestCase):
    """正在聊的时候压缩：对话里加分界线，这一轮结束后补上总结"""

    async def test_boundary_message_adds_a_divider(self):
        r = gui.Runner()
        notes = []

        async def notice(level, text, action=None, **kw):
            notes.append(text)
        r.notice = notice
        msg = SystemMessage(subtype="compact_boundary", data={"compact_metadata": {"trigger": "auto", "pre_tokens": 368000, "post_tokens": 12000}})
        await r.handle(msg, "接着做", 0.0)
        cut = [it for it in r.items if it["kind"] == "compacted"]
        self.assertEqual(len(cut), 1)
        self.assertEqual((cut[0]["trigger"], cut[0]["pre"], cut[0]["post"], cut[0]["summary"]), ("auto", 368000, 12000, ""))
        self.assertEqual(r.compact_items, [r.items.index(cut[0])])
        self.assertTrue(any("自动压缩" in n for n in notes))
        self.assertEqual(r.compact_post, 12000)

    async def test_idle_compaction_is_marked_idle(self):
        r = gui.Runner()
        r.idle_run = {}
        await r.handle(SystemMessage(subtype="compact_boundary", data={"compact_metadata": {"trigger": "auto"}}), "", 0.0)
        self.assertEqual(r.items[-1]["trigger"], "idle")

    async def test_summary_filled_after_the_turn(self):
        r = gui.Runner()
        r.session_id = "sid-live"
        idx = await r.add(gui.compacted_item({"trigger": "auto", "pre_tokens": 1, "post_tokens": 2}))
        with mock.patch.object(gui, "latest_compact_summary", lambda sid: "  压缩后记得：stats.py  "):
            await r.fill_compact_summary([idx], "sid-live")
        self.assertEqual(r.items[idx]["summary"], "压缩后记得：stats.py")
        self.assertIn("stats.py", r.items[idx]["html"])

    async def test_summary_not_put_into_another_conversation(self):
        """读总结的时候你已经换到别的对话：不往新对话的条目里写"""
        r = gui.Runner()
        r.session_id = "sid-new"
        idx = await r.add(gui.compacted_item(None))
        with mock.patch.object(gui, "latest_compact_summary", lambda sid: "旧对话的总结"):
            await r.fill_compact_summary([idx], "sid-old")
        self.assertEqual(r.items[idx]["summary"], "")
        r.items[idx] = {"kind": "user", "text": "已经不是分界线了"}
        r.session_id = "sid-old"
        with mock.patch.object(gui, "latest_compact_summary", lambda sid: "旧对话的总结"):
            await r.fill_compact_summary([idx], "sid-old")
        self.assertNotIn("summary", r.items[idx])


class AutoCompactInstructions(unittest.TestCase):
    """自动压缩也用中文的总结要求（PreCompact 钩子：命令打印出来的文字就是给总结的要求）"""

    def hook(self, opts):
        pre = json.loads(opts.settings)["hooks"]["PreCompact"]
        self.assertEqual(pre[0]["matcher"], "auto")         # 手动压缩自己带着要求（/compact 后面那段），这里只管自动
        return pre[0]["hooks"][0]

    def test_hook_prints_the_instructions(self):
        h = self.hook(common.build_options(dict(gui.Runner().s, api_key=FAKE)))
        self.assertEqual(h["type"], "command")
        self.assertIn("-I", h["args"])                       # 不读当前文件夹里的 .py（工作文件夹里的文件骗不了它）
        out = subprocess.run([h["command"], *h["args"]], capture_output=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.decode("utf-8"), common.COMPACT_INSTRUCTIONS)
        self.assertIs(gui.COMPACT_INSTRUCTIONS, common.COMPACT_INSTRUCTIONS)    # 手动压缩用的是同一段

    def test_hook_also_in_the_sandbox(self):
        with mock.patch.object(keyproxy, "ACTIVE", mock.Mock(url="http://127.0.0.1:1", token="t")), \
                mock.patch.dict(sandbox.STATE, {"ok": True, "cli": "x", "tmp": str(_support.temp_dir())}):
            o = common.build_options(dict(gui.Runner().s, api_key=FAKE, sandbox=True))
        self.assertEqual(o.cli_path, "x")
        self.assertEqual(self.hook(o)["args"][-1], common.COMPACT_INSTRUCTIONS)

    def test_windowless_python_swapped_for_console_python(self):
        """图形界面用 pythonw.exe 启动（没有输出）：钩子要用旁边的 python.exe，不然打印不出要求"""
        d = _support.temp_dir()
        self.addCleanup(_support.rmtree, d)
        (d / "pythonw.exe").write_bytes(b"")
        (d / "python.exe").write_bytes(b"")
        with mock.patch.object(common.sys, "executable", str(d / "pythonw.exe")):
            h = common.compact_hook()["PreCompact"][0]["hooks"][0]
        self.assertEqual(Path(h["command"]), d / "python.exe")


# get_context_usage 实测返回的样子（数字取自 2026-12-10 一个接着的对话；路径换成假的）
USAGE = {
    "totalTokens": 49741, "maxTokens": 400000, "rawMaxTokens": 400000, "autoCompactThreshold": 367000, "isAutoCompactEnabled": True,
    "categories": [
        {"name": "System prompt", "tokens": 1885}, {"name": "System tools", "tokens": 6356},
        {"name": "System tools (deferred)", "tokens": 3496, "isDeferred": True}, {"name": "Custom agents", "tokens": 512},
        {"name": "Memory files", "tokens": 30}, {"name": "Skills", "tokens": 1617}, {"name": "Messages", "tokens": 39341},
        {"name": "Autocompact buffer", "tokens": 33000}, {"name": "Free space", "tokens": 317259}],
    "memoryFiles": [{"path": r"C:\Users\someone\ws\CLAUDE.md", "type": "Project", "tokens": 30}],
    "mcpTools": [{"name": "mcp__deepwiki__ask", "serverName": "deepwiki", "tokens": 420, "isLoaded": True},
                 {"name": "mcp__deepwiki__read", "serverName": "deepwiki", "tokens": 0, "isLoaded": False},
                 {"name": "mcp__context7__docs", "serverName": "context7", "tokens": 0, "isLoaded": False}],
    "skills": {"totalSkills": 10, "includedSkills": 10, "tokens": 1617},
    "messageBreakdown": {"toolCallTokens": 2753, "toolResultTokens": 4432, "attachmentTokens": 24694, "assistantMessageTokens": 3939,
                         "userMessageTokens": 1878, "redirectedContextTokens": 0, "unattributedTokens": 1645,
                         "toolCallsByType": [{"name": "Edit", "callTokens": 1722, "resultTokens": 686}, {"name": "Bash", "callTokens": 507, "resultTokens": 1861},
                                             {"name": "Grep", "callTokens": 139, "resultTokens": 1029}, {"name": "Agent", "callTokens": 225, "resultTokens": 92}],
                         "attachmentsByType": [{"name": "prompt_snapshot", "tokens": 10851}, {"name": "queued_command", "tokens": 5500},
                                               {"name": "file", "tokens": 1884}, {"name": "brand_new_kind", "tokens": 7}]},
}


class ContextDetail(unittest.TestCase):
    def test_groups_add_up_without_buffer_free_space_or_deferred(self):
        d = gui.context_summary(USAGE)
        self.assertEqual((d["total"], d["max"], d["point"]), (49741, 400000, 367000))
        self.assertEqual(d["groups"], {"conversation": 39341, "system": 1885 + 6356 + 512, "prefs": 30 + 1617})
        self.assertEqual(sum(d["groups"].values()), 49741)                    # 和总数对得上：留空的、按需加载的不算
        self.assertEqual(d["deferred"], 3496)
        self.assertNotIn("Free space", json.dumps(d))

    def test_conversation_parts_tools_and_attachments(self):
        d = gui.context_summary(USAGE)
        parts = {p["name"]: p["tokens"] for p in d["parts"]}
        self.assertEqual(parts["工具返回的结果"], 4432)
        self.assertEqual(parts["附加信息"], 24694)
        self.assertEqual(parts["其他"], 1645)
        self.assertEqual([t["name"] for t in d["tools"]][:2], ["Edit", "Bash"])   # 按调用 + 结果从大到小
        names = [a["name"] for a in d["attachments"]]
        self.assertEqual(names[:3], ["系统提示快照", "干活时排进来的消息", "读过的文件"])
        self.assertIn("brand_new_kind", names)                                  # 新出的种类：原名照样显示

    def test_only_file_names_no_full_paths(self):
        """记忆文件只给文件名：完整路径里有你的用户名，界面上用不着"""
        d = gui.context_summary(USAGE)
        self.assertEqual(d["memory"], [{"name": "CLAUDE.md", "tokens": 30}])
        self.assertNotIn("someone", json.dumps(d, ensure_ascii=False))

    def test_mcp_servers_grouped(self):
        d = gui.context_summary(USAGE)
        self.assertEqual(d["mcp"], [{"name": "context7", "tools": 1, "loaded": 0, "tokens": 0},
                                    {"name": "deepwiki", "tools": 2, "loaded": 1, "tokens": 420}])
        self.assertEqual(d["skills"], {"count": 10, "tokens": 1617})

    def test_junk_does_not_crash(self):
        """Claude 程序换了格式、缺字段、数字是字符串：不报错，缺的按 0"""
        for cu in ({}, {"categories": None, "messageBreakdown": None}, {"totalTokens": "abc", "categories": [{"name": "Messages", "tokens": None}],
                                                                         "messageBreakdown": {"toolCallsByType": ["x", None]}, "mcpTools": [],
                                                                         "memoryFiles": [None, {"path": None}]}):
            d = gui.context_summary(cu)
            self.assertEqual(d["total"], 0)


class ContextEndpoint(unittest.IsolatedAsyncioTestCase):
    async def call(self, r):
        with mock.patch.object(gui, "RUNNER", r):
            resp = await gui.api_context(None)
        return json.loads(resp.body)

    async def test_reports_and_updates_the_header(self):
        r = gui.Runner()
        r.client = mock.Mock(get_context_usage=mock.AsyncMock(return_value=USAGE))
        r.emit_meta = mock.AsyncMock()
        d = await self.call(r)
        self.assertEqual(d["context"]["total"], 49741)
        self.assertEqual((r.context_tokens, r.compact_point), (49741, 367000))     # 右上角的数字跟着更新
        r.emit_meta.assert_awaited()

    async def test_not_connected_says_why(self):
        r = gui.Runner()
        r.warm = mock.AsyncMock()
        d = await self.call(r)
        self.assertIsNone(d["context"])
        self.assertIn("还没连上", d["reason"])

    async def test_slow_cli_gives_a_reason(self):
        r = gui.Runner()

        async def boom():
            raise asyncio.TimeoutError
        r.client = mock.Mock(get_context_usage=boom)
        d = await self.call(r)
        self.assertIsNone(d["context"])
        self.assertTrue(d["reason"])


class SandboxFailsClosed(unittest.IsolatedAsyncioTestCase):
    """安全沙盒开着却没准备好：不启动 Agent（以前退回不进沙盒照样跑）"""

    def done_task(self):
        fut = asyncio.get_running_loop().create_future()
        fut.set_result({})
        return fut

    async def connect(self, state, proxy, on=True):
        """连一次 Claude 程序（假的），返回 (有没有启动, 抛出的错)。"""
        started = []

        class FakeClient:
            def __init__(self, options=None):
                started.append(options)

            async def connect(self):
                pass
        r = gui.Runner()
        r.s.update(sandbox=on, api_key=FAKE)
        err = None
        with mock.patch.object(gui, "SANDBOX_TASK", self.done_task()), mock.patch.dict(sandbox.STATE, state, clear=True), \
                mock.patch.object(keyproxy, "ACTIVE", proxy), mock.patch.object(gui, "ClaudeSDKClient", FakeClient):
            try:
                await r._connect()
            except gui.SandboxNotReady as e:
                err = e
        return bool(started), err

    async def test_not_ready_does_not_start(self):
        started, err = await self.connect({"ok": False, "problem": "工作文件夹在不支持权限的磁盘上"}, mock.Mock(url="u", token="t"))
        self.assertFalse(started)
        self.assertIn("工作文件夹在不支持权限的磁盘上", str(err))
        self.assertIn("更多设置", str(err))                     # 说清楚怎么关
        self.assertIn("没有启动", str(err))

    async def test_key_forwarder_missing_does_not_start(self):
        started, err = await self.connect({"ok": True, "cli": "x", "tmp": "y"}, None)
        self.assertFalse(started)
        self.assertIn("key 转发", str(err))

    async def test_ready_starts_in_the_sandbox(self):
        started, err = await self.connect({"ok": True, "cli": "x", "tmp": str(_support.temp_dir())}, mock.Mock(url="http://127.0.0.1:1", token="t"))
        self.assertTrue(started)
        self.assertIsNone(err)

    async def test_turned_off_starts_the_old_way(self):
        """你自己在设置里关掉沙盒：按原来的方式跑（这是你选的）"""
        started, err = await self.connect({"ok": False, "problem": "x"}, None, on=False)
        self.assertTrue(started)
        self.assertIsNone(err)

    async def test_turn_shows_the_reason_with_a_settings_button(self):
        r = gui.Runner()
        r.s["api_key"] = FAKE
        notes = []

        async def notice(level, text, action=None, **kw):
            notes.append((level, text, action))
        r.notice = notice

        async def refuse():
            raise gui.SandboxNotReady("安全沙盒没准备好")
        r.ensure_client = refuse
        with mock.patch.object(gui.snapshots, "snapshot_user_changes", lambda: None), \
                mock.patch.object(r, "over_limit", mock.AsyncMock(return_value=None)):
            await r._turn("你好", display="你好")
        bad = [n for n in notes if n[0] == "error"]
        self.assertEqual(len(bad), 1)
        self.assertEqual(bad[0][2], "settings")
        self.assertIn("更多设置", bad[0][1])
        self.assertEqual(gui.explain_exception(gui.SandboxNotReady("x")), str(gui.SandboxNotReady("x")))

    async def test_cli_refuses_too(self):
        """命令行版：同样不启动，退出码 1，不连 Claude 程序"""
        started = []
        with mock.patch.object(sandbox, "supported", lambda: True), \
                mock.patch.object(sandbox, "prepare", lambda **kw: {"ok": False, "problem": "标记打不上"}), \
                mock.patch.dict(chat.S, {"sandbox": True}), \
                mock.patch.object(chat, "run_main", mock.AsyncMock(side_effect=lambda *a: started.append(1))), \
                mock.patch("sys.stdout", new_callable=lambda: __import__("io").StringIO()) as out:
            with self.assertRaises(SystemExit) as ex:
                await chat.main_async([])
        self.assertEqual(ex.exception.code, 1)
        self.assertEqual(started, [])
        self.assertIn("标记打不上", out.getvalue())
        self.assertIn("更多设置", out.getvalue())

    def test_settings_status_says_it_will_not_start(self):
        with mock.patch.object(sandbox, "supported", lambda: True), mock.patch.object(gui, "SANDBOX_TASK", None), \
                mock.patch.dict(sandbox.STATE, {"ok": False, "problem": "标记打不上"}, clear=True):
            text = gui.sandbox_status({"sandbox": True})
        self.assertIn("标记打不上", text)
        self.assertIn("不会启动", text)

    async def test_cli_sandbox_off_runs(self):
        with mock.patch.object(sandbox, "supported", lambda: True), mock.patch.dict(chat.S, {"sandbox": False}):
            self.assertIsNone(await chat.start_sandbox())


if __name__ == "__main__":
    unittest.main()
