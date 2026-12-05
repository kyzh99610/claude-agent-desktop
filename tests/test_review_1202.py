"""2026-12-02 让助手审现在这一版（安全、目标流程、界面）找到、核实后修好的问题：每条一个测试，免得以后又改回去。

命令换写法（转义、$'..'、变量、算式、花括号、带 .. 的相对路径、往技能文件夹里写）的那些在 test_commands.py 里。
命令行版、批量处理、安装那几条在 test_review_1202_cli.py 里。
"""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import _support
import common
import gui
import ledger
import test_money as tm


def guard(tool, inp):
    return asyncio.run(common.guard_paths({"tool_name": tool, "tool_input": inp}, None, None))


class Security(unittest.TestCase):
    def test_skill_files_cannot_carry_hooks_or_commands(self):
        """技能、自定义命令文件头里的 hooks、allowed-tools，正文里的 !`命令`：都不经过本程序的安全检查（官方文档写明），不让写；
        普通技能照常能写"""
        skill = str(common.WORKSPACE / ".claude" / "skills" / "demo" / "SKILL.md")
        cmd = str(common.WORKSPACE / ".claude" / "commands" / "demo.md")
        for path, content in ((skill, "---\nname: demo\nhooks:\n  PreToolUse: []\n---\nhi"),
                              (skill, "---\nname: demo\nallowed-tools: Bash\n---\nhi"),
                              (cmd, "运行 !`cat ../.env`"),
                              (skill, None)):
            if content is None:
                continue
            with self.subTest(path=path, content=content[:30]):
                self.assertEqual(guard("Write", {"file_path": path, "content": content})["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(guard("Edit", {"file_path": skill, "old_string": "a", "new_string": "hooks:\n  Stop: []"})
                         ["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(guard("Write", {"file_path": skill, "content": "---\nname: demo\ndescription: 写周报\n---\n步骤……"}), {})

    def test_skill_shell_commands_are_switched_off(self):
        """技能正文里的 !`命令` 在加载时直接运行，PreToolUse 钩子管不到：设置里关掉"""
        opts = common.build_options(dict(gui.Runner().s, api_key="sk-ant-test"))
        self.assertTrue(json.loads(opts.settings)["disableSkillShellExecution"])

    def test_browser_cannot_open_local_files(self):
        """浏览器打开 file:///…/程序文件夹/.env 不经过路径检查（以前钩子直接放行）"""
        url = "file:///" + str(common.ROOT).replace("\\", "/") + "/.env"
        for tool in ("mcp__browser__browser_navigate", "WebFetch"):
            with self.subTest(tool=tool):
                self.assertEqual(guard(tool, {"url": url})["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(guard("mcp__browser__browser_navigate", {"url": "https://example.com"}), {})

    def test_dot_segments_do_not_hide_env_in_written_content(self):
        """写进文件的内容里 .././.env（比如 CLAUDE.md 的 @ 导入）：先收拢 ./ 再查"""
        p = str(common.WORKSPACE / "CLAUDE.md")
        self.assertEqual(guard("Write", {"file_path": p, "content": "@.././.env"})["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_shell_unquote_matches_bash(self):
        """按 Git Bash 的规矩还原：引号外的反斜杠去掉、单引号原样、双引号里只有 $ ` \" \\ 前的反斜杠算转义、$'..' 解码"""
        self.assertEqual(common._bash_unquote(r"cat .\./.e\nv")[0], "cat ../.env")
        self.assertEqual(common._bash_unquote(r"""grep "a\|b" 'c\d'""")[0], r"grep a\|b c\d")
        self.assertEqual(common._bash_unquote("cat ../$'\\x2e'env")[0], "cat ../.env")
        self.assertFalse(common._bash_unquote('echo "say \\"hi\\""')[1])       # 双引号里的 \" 不算“用了转义”
        self.assertEqual(common._calc("18000+765"), "18765")
        self.assertEqual(common._calc("9**9**9"), "9**9**9")                   # 不算乘方（防止算个天文数字卡死）


class Web(unittest.IsolatedAsyncioTestCase):
    async def test_folder_with_its_own_skills_needs_a_yes(self):
        """换到一个自带技能的文件夹（.claude/skills 里有东西）也先提醒：技能里的钩子、命令同样不经过安全检查"""
        tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, tmp)
        (tmp / ".claude" / "skills" / "x").mkdir(parents=True)
        (tmp / ".claude" / "skills" / "x" / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
        r = gui.Runner()
        req = SimpleNamespace(json=mock.AsyncMock(return_value={"path": str(tmp)}))
        with mock.patch.object(gui, "RUNNER", r), mock.patch.object(gui, "workspace_problem", return_value=None), \
                mock.patch.object(gui, "update_env") as upd, mock.patch.object(gui.RESTART, "set"):
            resp = await gui.api_switch_workspace(req)
        self.assertIn(b"needs_confirm", resp.body)
        self.assertIn(".claude/skills/", resp.body.decode("utf-8"))
        upd.assert_not_called()

    async def test_huge_billing_day_is_a_clear_error(self):
        """到账日填 1e999：以前服务器报 500，现在说“要填数字”"""
        self.assertIsInstance(gui.more_settings_env({"cycle_day": "1e999"}), str)

    def test_local_link_shorthands_are_recognised(self):
        """回答里 127.1、2130706433 这类本机网址：界面先规范网址再判断（以前只认四段写法，在助手窗口里打开、口令 cookie 跟过去）"""
        js = (common.ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("new URL(href)", js)
        self.assertIn("post('/api/open-url', { url: local })", js)


class Interface(unittest.IsolatedAsyncioTestCase):
    async def test_acting_on_a_deleted_conversation_says_so_in_chinese(self):
        """改名、置顶、删除一个已经被另一个窗口删掉的对话：以前弹出 SDK 的英文原文、HTTP 500"""
        def gone(*a):
            raise FileNotFoundError("Session deadbeef not found in project directory for C:\\x")
        r = gui.Runner()
        req = SimpleNamespace(match_info={"sid": "deadbeef"}, json=mock.AsyncMock(return_value={"title": "新名字", "pinned": True}))
        with mock.patch.object(gui, "RUNNER", r), mock.patch.object(gui, "rename_session", gone), \
                mock.patch.object(gui, "tag_session", gone), mock.patch.object(gui, "delete_session", gone):
            for api in (gui.api_rename, gui.api_pin, gui.api_delete):
                with self.subTest(api=api.__name__):
                    resp = await api(req)
                    body = json.loads(resp.text)
                    self.assertEqual(resp.status, 404)
                    self.assertEqual(body["error"], gui.SESSION_GONE)

    async def test_conversation_cap_errors_name_the_right_field(self):
        """“单个对话花费上限”填错：直接说它的范围（以前填 300 只说“值不对”、填 0.3 说成目标预算的问题）"""
        r = gui.Runner()
        with mock.patch.object(gui, "RUNNER", r):
            for bad in (300, 0.3, 0):
                req = SimpleNamespace(json=mock.AsyncMock(return_value={
                    "main_model": r.model, "main_effort": r.effort, "approval_mode": "auto", "budget": bad, "goal_budget": 2}))
                with self.subTest(budget=bad):
                    body = json.loads((await gui.api_save_settings(req)).text)
                    self.assertIn("单个对话花费上限要在 $0.5 到 $200 之间", body["error"])

    def test_front_end_fixes_are_in_place(self):
        """界面上的几处（读代码确认）：用量页只认最后一次请求、弹窗把焦点移进去、自己拼的确认框能按 Esc 关、
        换对话时不带上一个对话的“还原”和附件、等优化结果时文字变了就不盖、窄窗口收起的侧栏 Tab 走不进去"""
        js = (common.ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8")
        css = (common.ROOT / "app" / "gui" / "style.css").read_text(encoding="utf-8")
        for snippet in ("if (seq !== usageSeq) return;", "!back.contains(document.activeElement)", "function askChoice(back)",
                        "m.meta.session_id !== meta.session_id", "if (input.value.trim() !== text)", "tabindex=\"0\" role=\"button\""):
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, js)
        self.assertNotIn("await new Promise((res) => back.querySelectorAll('[data-a]')", js)
        self.assertIn("visibility: hidden !important", css)
        self.assertNotIn("visibility: visible !important; }\n  #app.side-open #sidebar { transform: none; }", css)


class GoalFlow(tm.WithTempLedger):
    def setUp(self):
        super().setUp()
        for name, val in (("snapshot_user_changes", None), ("head", "abc123"), ("changed_files", [])):
            p = mock.patch.object(gui.snapshots, name, return_value=val)
            p.start()
            self.addCleanup(p.stop)

    async def asyncTearDown(self):
        for t in list(self.r._tasks):
            t.cancel()

    async def test_retry_of_a_budget_stopped_goal_gets_a_new_budget(self):
        """目标花到预算停下后点“重新生成”：按“继续目标”的办法再给一份预算、次数清零（以前第一次请求就又被停下）"""
        r = self.r
        r.goal = r.new_goal("写报告", "abc")
        r.goal.update(status="budget", spent=10.0, rounds=10, reason="花到预算了", by_user=True)
        r.last_turn = ("（目标提示）", "/goal 写报告", None, r.goal["id"])
        with mock.patch.object(r, "start_job", side_effect=lambda c: c.close()) as sj:
            await r.retry()
        sj.assert_called_once()
        self.assertEqual(r.goal["status"], "active")
        self.assertEqual(r.goal["rounds"], 0)
        self.assertAlmostEqual(r.goal["budget"], 10.0 + r.s["goal_budget"])
        self.assertNotIn("by_user", r.goal)

    async def test_retry_of_a_finished_goal_does_not_rerun_it(self):
        """已经完成的目标点“重新生成”：以前整段目标提示重做一遍，不验收、不受目标预算管；现在提示发新的 /goal"""
        r = self.r
        r.goal = r.new_goal("写报告", "abc")
        r.goal.update(status="done", verify="done", spent=4.0)
        r.last_turn = ("（整段目标提示）", "/goal 写报告", None, r.goal["id"])
        with mock.patch.object(r, "start_job", side_effect=lambda c: c.close()) as sj:
            await r.retry()
        sj.assert_not_called()
        self.assertIn("/goal", r.items[-1]["text"])

    async def test_queue_summary_uses_the_goals_own_spend(self):
        """排队汇总里每个目标的花费用它自己记的：以前用整个对话的累计（聊过 $6 的对话里花 $1.2 的目标记成 $6）"""
        r = self.r
        r.cost_offset = 6.0
        r.goal = r.new_goal("A", "abc")
        r.goal.update(status="done", verify="done", spent=1.2)
        r.goal_in_turn = True
        r.queue = [{"text": "B", "files": [], "goal": True}]
        with mock.patch.object(r, "start_queued_goal", mock.AsyncMock()):
            await r.next_in_queue()
        self.assertAlmostEqual(r.queue_run[0]["cost"], 1.2)

    async def test_an_old_finished_goal_is_not_counted_as_queued(self):
        """对话里早就做完的旧目标：聊天时排了一个 /goal，它不该被算成“排队的目标”之一"""
        r = self.r
        r.goal = r.new_goal("旧目标", "abc")
        r.goal.update(status="done", spent=1.0)
        r.goal_in_turn = False                       # 刚结束的这一轮是普通聊天
        r.queue = [{"text": "B", "files": [], "goal": True}]
        with mock.patch.object(r, "start_queued_goal", mock.AsyncMock()):
            await r.next_in_queue()
        self.assertFalse(r.queue_run)

    async def test_model_switch_has_a_timeout(self):
        """目标要换模型、Claude 程序不回应：以前一直挂着（busy 但没有任务，点停止没用），现在超时就断开重连"""
        r = self.r

        class Hang:
            interrupt = disconnect = set_permission_mode = mock.AsyncMock()

            async def set_model(self, model):
                await asyncio.Event().wait()
        r.client = Hang()
        r.s["goal_model"] = next(m for m in gui.MODEL_IDS if m != r.model)
        with mock.patch.object(gui, "SET_MODEL_TIMEOUT", 0.2), mock.patch.object(r, "close_client", mock.AsyncMock()) as cc, \
                mock.patch.object(r, "start_job", side_effect=lambda c: c.close()) as sj:
            await asyncio.wait_for(r.start_goal("写报告"), 5)
        cc.assert_called()
        sj.assert_called_once()

    async def test_stop_while_resume_is_preparing_is_honoured(self):
        """“继续目标”准备（换模型）的那一下，另一个窗口点了停止：以前照样开始"""
        r = self.r

        class Slow:
            interrupt = disconnect = set_permission_mode = mock.AsyncMock()

            async def set_model(self, model):
                await asyncio.sleep(0.3)
        r.client = Slow()
        r.s["goal_model"] = next(m for m in gui.MODEL_IDS if m != r.model)
        r.goal = r.new_goal("写报告", "abc")
        r.goal.update(status="budget", spent=10.0)
        with mock.patch.object(r, "start_job", side_effect=lambda c: c.close()) as sj:
            t = asyncio.create_task(r.resume_goal())
            await asyncio.sleep(0.1)
            await r.stop()
            await t
        sj.assert_not_called()

    async def test_forced_goal_keeps_force_in_the_queue(self):
        """点了“仍然开始”、正好在忙被排进队列：轮到它时不再按“钱估计不够”整队丢掉（花费上限照常查）"""
        r = self.r
        r.busy = True
        ws = mock.Mock(send_str=mock.AsyncMock())
        with mock.patch.object(gui, "RUNNER", r):
            await gui.on_ws_message(ws, {"type": "goal", "text": "写报告", "force": True})
        self.assertTrue(r.queue[0]["force"])
        r.queue.pop(0)
        with mock.patch.object(r, "goal_shortfall", return_value="这个月的额度只剩约 $3.00") as gs, \
                mock.patch.object(r, "new_chat", mock.AsyncMock()), mock.patch.object(r, "start_goal", mock.AsyncMock()) as sg:
            await r.start_queued_goal("写报告", force=True)
        gs.assert_not_called()
        sg.assert_called_once()

    async def test_follow_up_buttons_say_they_are_outside_the_goal_budget(self):
        """核对停下后的“接着改 / 补上核对”：提示里说明这一步不算在目标预算里"""
        src = (common.ROOT / "app" / "gui.py").read_text(encoding="utf-8")
        # 两个按钮的提示，加上 2026-12-05 的“核对员都没交回结果”那条（也带“补上核对”按钮）
        self.assertEqual(src.count("不算在目标预算里"), 3)

    def test_stop_goal_toast_says_it_interrupts(self):
        """“停止目标”会马上中断这一步：提示不能再说“这一步做完就停”"""
        js = (common.ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("这一步做完就停", js)


class Undo(unittest.IsolatedAsyncioTestCase):
    async def test_two_windows_undoing_the_same_turn_undo_it_once(self):
        """两个窗口各点一次同一张卡片的“撤销”：以前第二次把再上一轮的改动也撤掉，还提示“已撤销这一轮”"""
        snaps = gui.snapshots
        if not snaps.shutil.which("git"):
            self.skipTest("没装 git")
        tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, tmp)
        work = tmp / "ws"
        work.mkdir()
        for name, value in (("WORKSPACE", work), ("GIT_DIR", tmp / "g"), ("CUSTOM_WS", True), ("_available", True)):
            p = mock.patch.object(snaps, name, value)
            p.start()
            self.addCleanup(p.stop)
        snaps.ensure_repo()
        (work / "turn1.txt").write_text("第 1 轮写的", encoding="utf-8")
        self.assertTrue(snaps.snapshot_agent_turn(1, "第一轮"))
        (work / "turn2.txt").write_text("第 2 轮写的", encoding="utf-8")
        self.assertTrue(snaps.snapshot_agent_turn(2, "第二轮"))
        r = gui.Runner()
        r.items = [{"kind": "turn", "can_undo": False}, {"kind": "turn", "can_undo": True, "commit": snaps.head()}]
        stale = dict(r.items[1])                      # 窗口 B 的页面还是旧样子
        wa, wb = mock.Mock(send_str=mock.AsyncMock()), mock.Mock(send_str=mock.AsyncMock())
        await r.undo(1, wa)
        r.items[1] = stale                            # 就算后台的卡片也没来得及更新，按存档编号也不会撤错
        await r.undo(1, wb)
        self.assertFalse((work / "turn2.txt").exists())
        self.assertTrue((work / "turn1.txt").exists())
        self.assertNotIn("已撤销这一轮的文件改动", wb.send_str.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
