"""保存设置（.env）、花费账本、自动存档和撤销。全部在临时文件夹里做，不碰你的真实文件。"""

import datetime as dt
import io
import os
import unittest
from unittest import mock

import _support
import gui
import ledger
import snapshots
from dotenv import dotenv_values


class EnvFile(unittest.TestCase):
    AWKWARD = [r"C:\Users\me\Documents\Project #2", r"C:\Users\me\${HOME}\x", r"C:\My Files\a b", "it's here",
               "plain", "20", r'C:\a "b"\c', "", "中文 文件夹"]

    def test_values_survive_a_round_trip(self):
        """带 # $ 空格 引号 的值写进 .env 再读回来，一个字都不变"""
        for v in self.AWKWARD:
            with self.subTest(value=v):
                line = f"K={gui.env_quote(v)}"
                self.assertEqual(dotenv_values(stream=io.StringIO(line), interpolate=False).get("K"), v)

    def test_update_keeps_everything_else(self):
        """改一项设置：其他行（包括注释）原样保留，新设置加在后面"""
        tmp = _support.temp_dir()
        env = tmp / ".env"
        env.write_text("# 我的注释\nWORKSPACE_DIR=\nSESSION_BUDGET_USD=20\n", encoding="utf-8")
        try:
            with mock.patch.object(gui, "ENV_FILE", env):
                gui.update_env({"WORKSPACE_DIR": r"C:\My Files\项目 #2", "NEW_KEY": "x"})
            text = env.read_text(encoding="utf-8")
            vals = dotenv_values(env, interpolate=False)
        finally:
            _support.rmtree(tmp)
        self.assertTrue(text.startswith("# 我的注释\n"))
        self.assertEqual(vals["WORKSPACE_DIR"], r"C:\My Files\项目 #2")
        self.assertEqual(vals["SESSION_BUDGET_USD"], "20")
        self.assertEqual(vals["NEW_KEY"], "x")


class Ledger(unittest.TestCase):
    def setUp(self):
        self.tmp = _support.temp_dir()
        for p in (mock.patch.object(ledger, "USAGE_CSV", self.tmp / "usage.csv"),
                  mock.patch.dict(os.environ, {"CYCLE_START_DAY": "2"})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(_support.rmtree, self.tmp)

    def test_billing_cycle_starts_on_the_2nd(self):
        """账单周期从每月 2 号开始（跨年也对）"""
        self.assertEqual(ledger.cycle_start(dt.date(2026, 11, 14)), dt.date(2026, 11, 2))
        self.assertEqual(ledger.cycle_start(dt.date(2026, 11, 1)), dt.date(2026, 10, 2))
        self.assertEqual(ledger.cycle_start(dt.date(2026, 1, 1)), dt.date(2025, 12, 2))
        self.assertEqual(ledger.cycle_start(dt.date(2026, 12, 2)), dt.date(2026, 12, 2))

    def test_spending_adds_up(self):
        """本月花费 = 本周期内每一笔相加；上个周期的不算；按对话也能查"""
        ledger.record("gui", "s1", 1.25, {"input": 10}, "claude-opus-5-5")
        ledger.record("goal", "s1", 0.25, {}, "claude-haiku-5-5")
        ledger.record("gui", "s2", 2.0, {}, "claude-opus-5-5")
        old = (dt.datetime.combine(ledger.cycle_start(), dt.time.min) - dt.timedelta(days=1)).isoformat()
        with ledger.USAGE_CSV.open("a", newline="", encoding="utf-8") as f:
            f.write(f"{old},gui,s0,99.0,0,0,0,0,claude-opus-5-5\n")
        self.assertAlmostEqual(ledger.spent_this_cycle(), 3.5)
        self.assertAlmostEqual(ledger.session_cost("s1"), 1.5)

    def test_today_and_caps(self):
        """今天的花费只算零点以后的；每月上限先于每日上限；每日上限是 0 时不限"""
        ledger.record("gui", "s1", 3.0, {}, "claude-opus-5-5")
        yesterday = (dt.datetime.combine(dt.date.today(), dt.time.min) - dt.timedelta(seconds=1)).isoformat()
        with ledger.USAGE_CSV.open("a", newline="", encoding="utf-8") as f:
            f.write(f"{yesterday},gui,s0,7.0,0,0,0,0,claude-opus-5-5\n")
        self.assertAlmostEqual(ledger.spent_today(), 3.0)
        s = {"monthly_cap": 200.0, "daily_cap": 0}
        self.assertIsNone(ledger.spend_cap_hit(s))
        s["daily_cap"] = 3.5
        self.assertIsNone(ledger.spend_cap_hit(s))
        self.assertEqual(ledger.spend_cap_hit(s, extra=0.6)[0], "day")      # 加上这一轮还没记账的花费就到了
        s["monthly_cap"] = 2.0
        self.assertEqual(ledger.spend_cap_hit(s)[0], "month")

    def test_ledger_survives_usage_csv_open_in_excel(self):
        """usage.csv 被别的程序（比如 Excel）锁住时：这一笔先记到暂存文件，花费照样算得到；能写了自动并回去"""
        import ctypes
        if os.name != "nt":
            self.skipTest("只在 Windows 上模拟")
        with mock.patch.object(ledger, "PENDING_CSV", self.tmp / "usage-pending.csv"):
            ledger.record("gui", "s1", 1.0, {}, "m")
            k32 = ctypes.windll.kernel32
            k32.CreateFileW.restype = ctypes.c_void_p
            # 像 Excel 那样打开：别人只能读、不能写
            h = k32.CreateFileW(str(ledger.USAGE_CSV), 0x80000000, 0x1, None, 3, 0x80, None)
            self.assertNotEqual(h, ctypes.c_void_p(-1).value)
            try:
                ledger.record("gui", "s1", 2.0, {}, "m")
                self.assertTrue(ledger.PENDING_CSV.exists())
                self.assertAlmostEqual(ledger.spent_today(), 3.0)       # 两边都算上
                self.assertAlmostEqual(ledger.session_cost("s1"), 3.0)
            finally:
                k32.CloseHandle(ctypes.c_void_p(h))
            ledger.record("gui", "s1", 4.0, {}, "m")                     # 能写了：暂存的并回去
            self.assertFalse(ledger.PENDING_CSV.exists())
            self.assertAlmostEqual(ledger.spent_today(), 7.0)
            self.assertEqual(len(ledger._read(ledger.USAGE_CSV)), 3)

    def test_calibrate_to_the_console(self):
        """按网页上的真实花费校准：差多少补记一笔（多了也能往回减），之后上限按真实的算"""
        ledger.record("gui", "s1", 19.93, {}, "claude-opus-5-5")
        self.assertAlmostEqual(ledger.calibrate(20.81), 0.88)          # 网页：$200 剩 $179.19
        self.assertAlmostEqual(ledger.spent_this_cycle(), 20.81)
        # 校准补的是整个周期的差额：不算进今天（以前算进今天，校准一下就可能把每日上限顶满）
        self.assertAlmostEqual(ledger.spent_today(), 19.93)
        self.assertIsNone(ledger.spend_cap_hit({"monthly_cap": 200, "daily_cap": 20}))
        self.assertEqual(ledger.spend_cap_hit({"monthly_cap": 20.5, "daily_cap": 0})[0], "month")   # 每月上限照样按真实的算
        ledger.record("adjust", "s1", -0.5, {}, "重复记账修正")                                  # 修正今天记错的：算进今天
        self.assertAlmostEqual(ledger.spent_today(), 19.43)
        ledger.record("adjust", "s1", 0.5, {}, "重复记账修正")
        self.assertAlmostEqual(ledger.calibrate(20.81), 0.0)           # 已经一致：不再补记
        self.assertAlmostEqual(ledger.calibrate(20.0), -0.81)          # 本机估多了：往回减
        self.assertAlmostEqual(ledger.spent_this_cycle(), 20.0)

    def test_stamp_changes_when_money_is_recorded(self):
        """账本一记账，标记就变：界面据此刷新左下角"""
        before = ledger.stamp()
        ledger.record("gui", "s1", 0.5, {}, "m")
        self.assertNotEqual(ledger.stamp(), before)

    def test_per_model_increments(self):
        """SDK 给的是累计用量：换算成每一轮、每个模型的增量"""
        prev = {}
        ledger.model_deltas(prev, {"claude-opus-5-5": {"inputTokens": 10, "outputTokens": 5, "costUSD": 0.01}})
        d = ledger.model_deltas(prev, {
            "claude-opus-5-5": {"inputTokens": 12, "outputTokens": 9, "cacheReadInputTokens": 300, "costUSD": 0.015},
            "claude-haiku-5-5": {"inputTokens": 3, "outputTokens": 2, "costUSD": 0.0001}})
        self.assertEqual(d["claude-opus-5-5"]["input"], 2)
        self.assertEqual(d["claude-opus-5-5"]["cache_read"], 300)
        self.assertAlmostEqual(d["claude-opus-5-5"]["cost"], 0.005)
        self.assertEqual(d["claude-haiku-5-5"]["input"], 3)
        u = ledger.sum_model_usage({"a": {"inputTokens": 10, "cacheReadInputTokens": 90}})
        self.assertAlmostEqual(ledger.cache_hit_rate(u), 0.9)


class Snapshots(unittest.TestCase):
    """自动存档：Agent 每轮改了文件就存一份，/undo 能恢复；你自己改过的文件不会被撤销冲掉。"""

    def setUp(self):
        if not snapshots.shutil.which("git"):
            self.skipTest("没装 Git")
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)

    def use(self, work, git_dir, custom):
        work.mkdir(parents=True, exist_ok=True)
        for name, value in (("WORKSPACE", work), ("GIT_DIR", git_dir), ("CUSTOM_WS", custom), ("_available", True)):
            p = mock.patch.object(snapshots, name, value)
            p.start()
            self.addCleanup(p.stop)
        snapshots.ensure_repo()

    def undo_flow(self, ws):
        (ws / "mine.txt").write_text("user v1", encoding="utf-8")
        snapshots.snapshot_user_changes()
        base = snapshots.head()
        (ws / "agent.txt").write_text("agent made this", encoding="utf-8")
        (ws / "mine.txt").write_text("user v1 + agent edit", encoding="utf-8")
        files = snapshots.changed_files(base)
        self.assertTrue(any("agent.txt" in f for f in files), files)
        self.assertTrue(snapshots.snapshot_agent_turn(1, "帮我 改一下   文件"))
        self.assertFalse(snapshots.snapshot_agent_turn(2, "没有改动"))
        self.assertTrue(snapshots.undo_last_agent_turn().startswith("已撤销"))
        self.assertFalse((ws / "agent.txt").exists())
        self.assertEqual((ws / "mine.txt").read_text(encoding="utf-8"), "user v1")
        self.assertFalse(snapshots.undo_last_agent_turn().startswith("已撤销"))   # 没有可撤销的了
        # Agent 改完之后你又手动改了文件：不自动撤销，免得冲掉你的改动
        (ws / "a2.txt").write_text("x", encoding="utf-8")
        snapshots.snapshot_agent_turn(3, "第三轮")
        (ws / "mine.txt").write_text("user touched after", encoding="utf-8")
        self.assertFalse(snapshots.undo_last_agent_turn().startswith("已撤销"))
        self.assertTrue((ws / "a2.txt").exists())

    def test_default_folder(self):
        """默认工作文件夹：存档、列出改动、撤销"""
        ws = self.tmp / "workspace"
        self.use(ws, ws / ".git", False)
        self.undo_flow(ws)

    def test_your_own_folder(self):
        """你自己选的文件夹：存档放在程序文件夹里，不往你的文件夹里放 .git，也不存依赖包"""
        ws = self.tmp / "my-project"
        (ws / "node_modules" / "pkg").mkdir(parents=True)
        (ws / "node_modules" / "pkg" / "index.js").write_text("x", encoding="utf-8")
        self.use(ws, self.tmp / "snapshots" / "abc123", True)
        self.assertFalse((ws / ".git").exists())
        self.undo_flow(ws)
        tracked = snapshots._git("ls-files").stdout
        self.assertNotIn("node_modules", tracked)
        self.assertTrue((ws / "node_modules" / "pkg" / "index.js").exists())

    def test_files_named_in_goal_come_first(self):
        """目标里写明的交付文件排在清单最前面，不会被一堆实验脚本挤进“另外还有几个文件”"""
        ws = self.tmp / "workspace"
        self.use(ws, ws / ".git", False)
        base = snapshots.head()
        for i in range(25):
            (ws / f"exp_{i:02d}.py").write_text("x", encoding="utf-8")
        (ws / "output").mkdir()
        (ws / "output" / "审查-寻路.md").write_text("# 报告", encoding="utf-8")
        plain = snapshots.changed_files(base, 20)
        self.assertFalse(any("审查-寻路.md" in f for f in plain), plain)
        files = snapshots.changed_files(base, 20, first="报告保存到 output/审查-寻路.md。")
        self.assertIn("审查-寻路.md", files[0])
        self.assertEqual(files[-1], "……另外还有 6 个文件")

    def test_browser_snapshots_are_not_listed_as_changes(self):
        """浏览器工具留下的网页快照（.playwright-mcp）不存档，也不算“这一轮改动的文件”"""
        ws = self.tmp / "my-project"
        git_dir = self.tmp / "snapshots" / "abc123"
        self.use(ws, git_dir, True)
        (ws / ".playwright-mcp").mkdir()
        (ws / ".playwright-mcp" / "page-1.yml").write_text("- generic", encoding="utf-8")
        (ws / "report.md").write_text("# 报告", encoding="utf-8")
        files = snapshots.changed_files()
        self.assertTrue(any("report.md" in f for f in files), files)
        self.assertFalse(any("playwright" in f for f in files), files)
        # 以前建好的存档（忽略规则里还没有这一项）：下次启动时自动补上
        (git_dir / "info" / "exclude").write_text("node_modules/\n", encoding="utf-8")
        snapshots.ensure_repo()
        self.assertIn(".playwright-mcp/", (git_dir / "info" / "exclude").read_text(encoding="utf-8"))

    def test_default_folder_ignores_browser_snapshots(self):
        """默认工作文件夹的忽略规则里有 .playwright-mcp（老版本建的也会自动补上）"""
        text = (_support.common.HOME_WS / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".playwright-mcp/", text.splitlines())


if __name__ == "__main__":
    unittest.main()
