"""2026-12-02 审查命令行版、批量处理、安装、说明（workspace/output/审助手现版-命令行安装说明.md）找到、核实后修掉的几条。

命令行版用假的 Claude 客户端，批量处理用假的 API 客户端，账本是临时的；不连网、不花钱，也不启动 Claude 程序。
"""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

import _support
import common
import ledger

import chat
from claude_agent_sdk import ResultError, ResultMessage

ROOT = _support.ROOT
SID = "11111111-2222-3333-4444-555555555555"


def result(subtype="success", is_error=False, cost=0.01):
    return ResultMessage(subtype=subtype, duration_ms=1, duration_api_ms=1, is_error=is_error, num_turns=1,
                         session_id=SID, total_cost_usd=cost, model_usage={}, errors=[], result="")


class FakeClient:
    """假的 Claude 客户端：记下每次连接用的设置和发出去的话。连太多次就报错（以前会无限重连，测试不能跟着卡死）"""
    instances: list = []
    reply = staticmethod(lambda: result())
    fail_with = None

    def __init__(self, options=None):
        self.options, self.sent, self.model = options, [], None
        FakeClient.instances.append(self)
        if len(FakeClient.instances) > 6:
            raise RuntimeError("连续重新连接了 6 次以上")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def query(self, text):
        self.sent.append(text)

    async def receive_response(self):
        if FakeClient.fail_with:
            raise FakeClient.fail_with
        yield FakeClient.reply()

    async def set_model(self, model):
        self.model = model

    async def get_context_usage(self):
        return {"totalTokens": 0}


class ChatCase(unittest.IsolatedAsyncioTestCase):
    """每个测试一个临时账本、临时的“上次对话”文件、假的 Claude 客户端；每月剩 $200、今天剩 $20、对话上限 $20。"""

    def setUp(self):
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)
        FakeClient.instances, FakeClient.fail_with = [], None
        FakeClient.reply = staticmethod(lambda: result())
        self.s = dict(common.load_settings(), budget=20.0, monthly_cap=200.0, daily_cap=20.0,
                      main_model="claude-opus-5-5", fallback_model="claude-sonnet-5-5")
        self.month_spent, self.day_spent = 0.0, 0.0
        for p in (mock.patch.object(ledger, "USAGE_CSV", self.tmp / "usage.csv"),
                  mock.patch.object(ledger, "PENDING_CSV", self.tmp / "usage-pending.csv"),
                  mock.patch.object(ledger, "spent_this_cycle", lambda: self.month_spent),
                  mock.patch.object(ledger, "spent_today", lambda: self.day_spent),
                  mock.patch.object(ledger, "restored_cost", lambda sid, projects=None: None),
                  mock.patch.object(ledger, "session_cost", lambda sid: 0.0),
                  mock.patch.object(chat, "LAST_SESSION", self.tmp / "last_session.txt"),
                  mock.patch.object(chat, "STDERR_LOG", self.tmp / "cli-stderr.log"),
                  mock.patch.object(chat, "S", self.s),
                  mock.patch.object(chat, "read_spend_caps", lambda: {}),     # 不读你真实 .env 里的上限
                  mock.patch.object(chat, "ClaudeSDKClient", FakeClient),
                  mock.patch.object(chat, "start_sandbox", mock.AsyncMock(return_value=None)),   # 不去给真文件夹打沙盒标记
                  mock.patch.object(chat.snapshots, "snapshot_user_changes", lambda: None),
                  mock.patch.object(chat.snapshots, "snapshot_agent_turn", lambda *a: False)):
            p.start()
            self.addCleanup(p.stop)

    def feed(self, lines, hook=None):
        it = iter(lines)

        async def ask(prompt):
            line = next(it)
            if hook:
                hook(line)
            return line
        p = mock.patch.object(chat, "ask", ask)
        p.start()
        self.addCleanup(p.stop)

    async def run_main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            await chat.main_async(argv)
        return out.getvalue()

    def sent(self):
        return [c.sent for c in FakeClient.instances]


class ChatFixes(ChatCase):
    async def test_a_few_cents_left_does_not_reconnect_forever(self):
        """1.2 额度只剩一两美分：以前每句话刚连上就要求重连，无限循环、一句也发不出去。现在和图形界面一样按 $0.05 的下限比"""
        for label, month, day in [("每月剩 $0.01", 199.99, 0.0), ("今天剩 $0.02", 50.0, 19.98)]:
            with self.subTest(label):
                FakeClient.instances = []
                self.month_spent, self.day_spent = month, day
                text = await self.run_main(["你好"])
                self.assertEqual(self.sent(), [["你好"]])
                self.assertNotIn("额度变了", text)

    async def test_handoff_only_starts_new_conversation_when_it_worked(self):
        """1.3 /handoff：交接这一轮没做成（被上限拦下、花到上限停下），不开新对话去读可能是旧的 PROGRESS.md"""
        with mock.patch.object(ledger, "spend_cap_hit", lambda s, extra=0.0: ("month", "这个月已经花了约 $200.00，到了每月上限 $200", "")):
            self.feed(["/handoff", "/exit"])
            text = await self.run_main([])
        self.assertEqual(len(FakeClient.instances), 1)
        self.assertNotIn("已交接", text)
        self.assertIn("交接没完成", text)

        FakeClient.instances = []
        FakeClient.reply = staticmethod(lambda: result("error_max_budget_usd", True, 20.0))
        self.feed(["/handoff", "/exit"])
        text = await self.run_main([])
        self.assertEqual(self.sent(), [[chat.HANDOFF_PROMPT]])
        self.assertIn("交接没完成", text)

        FakeClient.instances = []                                    # 做成了：照旧开新对话接着做
        FakeClient.reply = staticmethod(lambda: result())
        self.feed(["/handoff", "/exit"])
        text = await self.run_main([])
        self.assertEqual(self.sent(), [[chat.HANDOFF_PROMPT], [chat.HANDOFF_RESUME]])
        self.assertIn("已交接", text)

    async def test_errors_on_the_first_sentence_are_explained(self):
        """1.4 一次性任务的第一句出错（额度不足、断网）：以前冒到 main()，显示“Agent 进程出错”或英文报错并退出"""
        for err, want in [(ResultError("Claude Code returned an error result: Credit balance is too low", data={}),
                           "API 额度不足"),
                          (ConnectionError("Connection error"), "连不上 Anthropic 服务器")]:
            with self.subTest(type(err).__name__):
                FakeClient.instances, FakeClient.fail_with = [], err
                text = await self.run_main(["帮我汇总表格"])          # 不再往外抛
                self.assertIn("[出错了]", text)
                self.assertIn(want, text)

    async def test_model_switch_survives_a_reconnect(self):
        """1.6 /model haiku 之后自动重连（过了午夜、别处又花了钱）：以前新连接按默认的 Opus 建，悄悄多花钱"""
        def hook(line):
            if line == "你好":
                chat.STATE.day = "2000-01-01"                        # 假装过了午夜
        self.feed(["/model haiku", "你好", "/exit"], hook)
        await self.run_main([])
        first, second = FakeClient.instances
        self.assertEqual(first.model, "claude-haiku-5-5")
        self.assertEqual(second.options.model, "claude-haiku-5-5")
        self.assertEqual(second.sent, ["你好"])
        self.assertEqual(second.options.fallback_model, "claude-sonnet-5-5")

    async def test_model_names_are_checked_and_priced(self):
        """1.14 /model：打错的名字不换（以前直接换，下一轮才报错）；换成更贵的模型说一声贵几倍"""
        self.feed(["/model claude-opsu-5-5", "/model claude-fable-5-2", "/exit"])
        text = await self.run_main([])
        self.assertIn("不认识 claude-opsu-5-5", text)
        self.assertEqual(FakeClient.instances[0].model, "claude-fable-5-2")
        self.assertIn("2 倍", text)

    async def test_resume_with_a_task_sends_it(self):
        """1.14 chat.bat --resume 帮我…：以前后面的话被丢掉"""
        chat.LAST_SESSION.write_text(SID, encoding="utf-8")
        await self.run_main(["--resume", "帮我汇总", "表格"])
        self.assertEqual(len(FakeClient.instances), 1)
        self.assertEqual(FakeClient.instances[0].options.resume, SID)
        self.assertEqual(FakeClient.instances[0].sent, ["帮我汇总 表格"])

    async def test_decimal_conversation_cap_is_shown_as_is(self):
        """1.7 单个对话上限填 $0.5、$2.5：以前显示成 “$0”“$2”"""
        self.s["budget"] = 0.5
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(ledger, "spend_cap_hit", lambda s, extra=0.0: None):
            chat.explain_error(result("error_max_budget_usd", True, 0.5))
            chat.banner()
            self.s["budget"] = 2.5
            await chat.handle_input(FakeClient(), "/cost")
        text = out.getvalue()
        self.assertIn("单次对话花费上限 $0.5]", text)
        self.assertIn("单次对话上限 $0.5", text)
        self.assertIn("上限 $2.5）", text)

    def test_help_says_what_ctrl_c_does(self):
        """1.13 命令行版没法只停一轮：/help 里写明 Ctrl+C 会退出、下次用 resume.bat 接着"""
        self.assertIn("Ctrl+C", chat.HELP)
        self.assertIn("resume.bat", chat.HELP)


class BatchFixes(unittest.TestCase):
    def setUp(self):
        import batch
        self.batch = batch
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)
        (self.tmp / "input").mkdir()
        (self.tmp / "prompt.txt").write_text("总结成三条", encoding="utf-8")
        for p in (mock.patch.object(ledger, "USAGE_CSV", self.tmp / "usage.csv"),
                  mock.patch.object(ledger, "PENDING_CSV", self.tmp / "usage-pending.csv"),
                  mock.patch.object(batch, "INPUT", self.tmp / "input"),
                  mock.patch.object(batch, "PROMPT_FILE", self.tmp / "prompt.txt"),
                  mock.patch.object(batch, "STATE_FILE", self.tmp / "state.json"),
                  mock.patch.object(batch, "OUTPUT", self.tmp / "output")):
            p.start()
            self.addCleanup(p.stop)
        self.s = dict(common.load_settings(), batch_model="claude-opus-5-5", batch_effort="low",
                      monthly_cap=200.0, daily_cap=20.0)

    def submit(self, tokens, answer="n", **caps):
        """交一批：count_tokens 报 tokens 个输入 token（一个文件），返回屏幕上的字和问没问“确认提交吗”"""
        asked = []
        client = SimpleNamespace(messages=SimpleNamespace(
            count_tokens=lambda **kw: SimpleNamespace(input_tokens=tokens),
            batches=SimpleNamespace(create=mock.Mock(side_effect=AssertionError("不该真的提交")))))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                mock.patch.object(self.batch, "load_settings", return_value=dict(self.s, **caps)), \
                mock.patch("builtins.input", lambda prompt="": asked.append(prompt) or answer):
            self.assertFalse(self.batch.submit(client, self.s))
        return out.getvalue(), asked

    def test_batch_bigger_than_the_daily_cap_says_so(self):
        """1.8 这一批估价 $30、每日上限 $20、今天一分没花：以前说“今天已经花了约 $30…明天再提交”，明天也交不上"""
        (self.tmp / "input" / "a.txt").write_text("内容", encoding="utf-8")
        text, asked = self.submit(15_000_000)                         # Opus 五折：约 $30
        self.assertFalse(asked)
        self.assertIn("比每日上限 $20 还多", text)
        self.assertIn("分几批", text)
        self.assertNotIn("今天已经花了约 $30", text)
        text, _ = self.submit(15_000_000, monthly_cap=25.0, daily_cap=0)
        self.assertIn("比每月上限 $25 还多", text)

        ledger.record("gui", "earlier", 15.0, {}, "claude-opus-5-5")   # 今天已经花了 $15，这一批约 $10
        text, asked = self.submit(5_000_000)
        self.assertFalse(asked)
        self.assertIn("今天已经花了约 $15.00，再加上这一批估计的 $10.04 会超过每日上限 $20", text)

    def test_sample_file_is_pointed_out(self):
        """1.12 batch/input 里自带的示例文件：提交前提醒一句，免得跟着一起处理"""
        (self.tmp / "input" / "示例-省钱小贴士.txt").write_text("示例", encoding="utf-8")
        text, asked = self.submit(1000)
        self.assertTrue(asked)
        self.assertIn("示例-省钱小贴士.txt 是自带的示例文件", text)
        sample = ROOT / "batch" / "input" / "示例-省钱小贴士.txt"
        if sample.exists():                                            # README 里也写了
            self.assertIn("示例-省钱小贴士.txt", (ROOT / "docs" / "guide.zh-CN.md").read_text(encoding="utf-8"))

    def test_too_big_batch_is_stopped_before_sending(self):
        """1.9 整批超过服务器的上限（256MB）：以前交上去才被拒，打出一句英文“API 报错”"""
        (self.tmp / "input" / "a.txt").write_text("内容" * 1000, encoding="utf-8")
        with mock.patch.object(self.batch, "MAX_BATCH_MB", 0.001):
            text, asked = self.submit(1000)
        self.assertFalse(asked)
        self.assertIn("分成几批", text)

    def test_failed_files_show_the_reason(self):
        """1.9 某个文件没处理成功：以前只显示 “errored”，看不出为什么"""
        self.batch.STATE_FILE.write_text(json.dumps({
            "batch_id": "b1", "model": "claude-sonnet-5-5", "files": {"file-00000": "大图.png", "file-00001": "b.txt"},
            "est": 0.01, "created": "2026-12-02T10:00:00"}), encoding="utf-8")
        N = SimpleNamespace
        errored = N(type="errored", error=N(type="error", error=N(type="invalid_request_error", message="image too large")))
        client = N(messages=N(batches=N(
            retrieve=lambda bid: N(processing_status="ended", request_counts=N(processing=0, succeeded=0, errored=2)),
            results=lambda bid: [N(custom_id="file-00000", result=errored),
                                 N(custom_id="file-00001", result=N(type="expired"))])))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.batch.wait_and_collect(client)
        text = out.getvalue()
        self.assertIn("大图.png：出错了", text)
        self.assertIn("image too large", text)
        self.assertIn("b.txt：过期了", text)


class CheckSetupFixes(unittest.TestCase):
    def run_check(self, settings, client=None):
        import check_setup
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                mock.patch.object(check_setup, "load_settings", return_value=settings), \
                mock.patch.object(check_setup.subprocess, "run", return_value=SimpleNamespace(stdout="2.0 (Claude Code)", stderr="")), \
                mock.patch.object(check_setup, "api_client", return_value=client), \
                mock.patch.object(check_setup, "check_extras", return_value=0), \
                mock.patch("builtins.input", lambda prompt="": ""):
            code = check_setup.main()
        return code, out.getvalue()

    def test_no_key_points_to_the_settings_window(self):
        """1.10 没填 key：以前让人打开 .env 手改（README 教的是在界面里粘贴）。共用的 require_api_key 在 common.py 里，另记"""
        code, text = self.run_check(dict(common.load_settings(), api_key=""))
        self.assertEqual(code, 1)
        self.assertNotIn("ANTHROPIC_API_KEY=", text)
        self.assertIn("设置", text)
        self.assertIn("README 安装第 3 步", text)
        self.assertNotIn("粘到等号后面", (ROOT / ".env.example").read_text(encoding="utf-8"))

    def test_missing_model_points_to_the_settings_window(self):
        """1.11 账号里没有某个模型：以前让人“检查 .env 拼写”，模型现在是在界面里选的"""
        client = SimpleNamespace(models=SimpleNamespace(list=lambda: [SimpleNamespace(id="claude-opus-5-5")]))
        s = dict(common.load_settings(), api_key="sk-ant-test-not-a-real-key", workspace_id="")
        _, text = self.run_check(s, client)
        self.assertIn("账号里没有这个模型", text)
        self.assertIn("更多设置", text)
        self.assertNotIn(".env", text)


class MissingPackages(unittest.TestCase):
    """1.5 依赖包没装全（setup.bat 装到一半断网）：以前 check.bat、chat.bat、batch.bat 甩出英文报错，gui.bat 毫无反应"""

    def run_blocked(self, script):
        # 另开一个 Python，假装这几个包没装（导入时报“找不到”）；它们一个都导入不了，也就不可能连网
        code = ("import runpy, sys\n"
                "for m in ('dotenv', 'claude_agent_sdk', 'anthropic'): sys.modules[m] = None\n"
                f"sys.argv = [{str(script)!r}]\n"
                f"runpy.run_path({str(script)!r}, run_name='__main__')\n")
        env = dict(os.environ, ANTHROPIC_BASE_URL="http://127.0.0.1:9", PYTHONUTF8="1")
        return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8",
                              env=env, stdin=subprocess.DEVNULL, timeout=120, cwd=str(ROOT))

    def test_scripts_say_run_setup_again(self):
        for name in ("check_setup.py", "chat.py", "batch.py"):
            with self.subTest(name):
                r = self.run_blocked(ROOT / "app" / name)
                self.assertEqual(r.returncode, 1)
                self.assertNotIn("Traceback", r.stderr)
                self.assertIn("setup.bat", r.stdout)

    def test_gui_bat_checks_packages_before_starting(self):
        text = (ROOT / "gui.bat").read_text(encoding="utf-8")
        m = re.search(r'python\.exe" -c "([^"]*find_spec[^"]*)"', text)
        self.assertTrue(m, "gui.bat 启动前要先查依赖包")
        self.assertLess(text.index("find_spec"), text.index("pythonw.exe\" \"app\\gui.py"))
        check = m.group(1)
        self.assertEqual(subprocess.run([sys.executable, "-c", check], timeout=60).returncode, 0)
        self.assertEqual(subprocess.run([sys.executable, "-c", check.replace("'dotenv'", "'dotenv_not_installed_x'")],
                                        timeout=60).returncode, 1)


class InstallDocs(unittest.TestCase):
    def test_setup_prefers_a_supported_python(self):
        """1.1 python.org 默认给 3.15 了：setup.bat 先找 3.14、3.13、3.12，再退回 py -3（它会挑最新的 3.15）"""
        setup = (ROOT / "setup.bat").read_text(encoding="utf-8")
        self.assertIn("for %%V in (3.14 3.13 3.12)", setup)
        self.assertLess(setup.index("for %%V in (3.14 3.13 3.12)"), setup.index("py -3 -m venv"))
        self.assertIn("py install 3.14", setup)

    def test_readme_says_how_to_get_3_14(self):
        """1.1 README：说清楚怎么装 3.14（独立安装程序或 py install 3.14）；“Add python.exe to PATH”只有旧安装程序才有"""
        readme = (ROOT / "docs" / "guide.zh-CN.md").read_text(encoding="utf-8")
        install = readme[readme.index("## 安装"):readme.index("## 日常使用")]
        self.assertIn("py install 3.14", install)
        self.assertIn("https://www.python.org/downloads/windows/", install)
        self.assertIn("如果有 “Add python.exe to PATH” 这个选项就勾上", install)
        self.assertNotIn('安装时勾选 "Add python.exe to PATH"', install)

    def test_node_lock_package_count_in_comment(self):
        """install_extras.py 的注释写的包数和锁文件对得上（锁文件第一条是根项目自己）"""
        lock = json.loads((ROOT / "app" / "tools-node-lock.json").read_text(encoding="utf-8"))
        n = len([k for k in lock["packages"] if k])
        src = (ROOT / "app" / "install_extras.py").read_text(encoding="utf-8")
        self.assertIn(f"完整依赖树（{n} 个包", src)


if __name__ == "__main__":
    unittest.main()
