"""2026-12-03 用 /audit 分头审旧版代码（花钱和记账，workspace/output/审助手-花钱-分头审.md）找到、现版里还在的问题，修掉以后的检查。

账本、目标记录、对话记录都是临时的；不连网、不花钱，也不启动 Claude 程序。
"""

import asyncio
import json
import os
import subprocess
import sys
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import _support
import common
import ledger

import chat
import gui

ROOT = _support.ROOT
CAPS = {"monthly_cap": 100.0, "daily_cap": 0, "budget": 20.0}


class TempLedger(unittest.TestCase):
    def setUp(self):
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)
        self.csv, self.pending = self.tmp / "usage.csv", self.tmp / "usage-pending.csv"
        for p in (mock.patch.object(ledger, "USAGE_CSV", self.csv), mock.patch.object(ledger, "PENDING_CSV", self.pending),
                  mock.patch.object(ledger, "GOALS_LOG", self.tmp / "goals.jsonl")):
            p.start()
            self.addCleanup(p.stop)

    def header(self):
        return ",".join(ledger.FIELDS) + "\r\n"

    def write(self, text, encoding="utf-8"):
        self.csv.write_bytes(text.encode(encoding))


class LedgerFailsClosed(TempLedger):
    """账本读不懂时，每月、每日上限按“已经到了”处理（以前读不懂的行跳过、读不了的文件当空的，算成 $0，上限静默失效）"""

    def test_emptied_file_gets_a_header_again(self):
        """H1-3 账本被清空成 0 字节：以前下一笔被当成表头，之后每一笔都读不出"""
        self.write("")
        ledger.record("gui", "a", 7.0)
        ledger.record("gui", "a", 8.0)
        self.assertAlmostEqual(ledger.spent_this_cycle(), 15.0)
        self.assertIsNone(ledger.ledger_problem())

    def test_excel_time_format_still_counts(self):
        """H1-2 Excel 存过以后时间写成 2026/12/3 9:48（去掉秒）：以前整行丢掉"""
        now = ledger.dt.datetime.now()
        self.write(self.header() + f"{now:%Y/%m/%d} {now.hour}:{now:%M},gui,a,150,0,0,0,0,claude-opus-5-5\r\n"
                   + f"{now.month}/{now.day}/{now:%Y} {now:%H:%M},gui,a,5,0,0,0,0,claude-opus-5-5\r\n")
        self.assertAlmostEqual(ledger.spent_this_cycle(), 155.0)
        self.assertAlmostEqual(ledger.spent_today(), 155.0)
        self.assertIsNone(ledger.ledger_problem())
        self.assertEqual(ledger.spend_cap_hit(CAPS)[0], "month")

    def test_unreadable_rows_block_with_the_line_numbers(self):
        """读不懂的行：按到了上限处理，说清楚是哪几行、怎么恢复"""
        self.write(self.header() + "2026-12-03T09:00:00,gui,a,1,0,0,0,0,x\r\n" + "昨天下午,gui,a,150,0,0,0,0,x\r\n")
        hit = ledger.spend_cap_hit(CAPS)
        self.assertEqual(hit[0], "ledger")
        self.assertIn("第 3 行", hit[1])
        self.assertIn("改好或删掉", ledger.cap_tail(hit, "月", "日"))
        self.assertIn("第 3 行", ledger.usage_report("cycle")["problem"])

    def test_nan_is_not_written_and_a_hand_written_nan_blocks(self):
        """H1-6 nan：以前写进去以后合计成了 nan，上限永远不触发"""
        ledger.record("gui", "a", float("nan"))
        ledger.record("gui", "a", 2.0)
        self.assertAlmostEqual(ledger.spent_this_cycle(), 2.0)
        self.assertIsNone(ledger.ledger_problem())
        with self.csv.open("a", encoding="utf-8") as f:
            f.write(f"{ledger.dt.datetime.now().isoformat(timespec='seconds')},gui,a,nan,0,0,0,0,x\r\n")
        self.assertEqual(ledger.spend_cap_hit(CAPS)[0], "ledger")

    def test_missing_newline_at_the_end(self):
        """H1-4 最后一行没有换行（手改过）：以前下一笔粘在它后面，两笔都坏了"""
        now = ledger.dt.datetime.now().isoformat(timespec="seconds")
        self.write(self.header() + f"{now},gui,a,3,0,0,0,0,x")
        ledger.record("gui", "a", 4.0)
        self.assertAlmostEqual(ledger.spent_this_cycle(), 7.0)
        self.assertIsNone(ledger.ledger_problem())

    def test_utf16_file_blocks_and_is_not_written_into(self):
        """H1 附带：另存成 UTF-16（Excel 的“Unicode 文本”）：现在读成 $0 放行，还往里追加 UTF-8 把它写坏"""
        now = ledger.dt.datetime.now().isoformat(timespec="seconds")
        self.write("﻿" + self.header() + f"{now},gui,a,150,0,0,0,0,x\r\n", encoding="utf-16-le")
        before = self.csv.read_bytes()
        hit = ledger.spend_cap_hit(CAPS)
        self.assertEqual(hit[0], "ledger")
        self.assertIn("UTF-16", hit[1])
        ledger.record("gui", "a", 1.0)
        self.assertEqual(self.csv.read_bytes(), before)            # 没往里写
        self.assertIn(",gui,a,1.000000,", self.pending.read_text(encoding="utf-8"))   # 先记在暂存账本里

    def test_unreadable_file_blocks(self):
        """H1-5 账本读不了（被独占打开）：以前当成空的，已花 150、上限 100 也不拦"""
        self.csv.mkdir()          # 打不开的“文件”（Windows 上打开文件夹会报“拒绝访问”）
        hit = ledger.spend_cap_hit(CAPS)
        self.assertEqual(hit[0], "ledger")
        self.assertIn("读不了", hit[1])

    def test_header_missing_blocks(self):
        now = ledger.dt.datetime.now().isoformat(timespec="seconds")
        self.write(f"{now},gui,a,150,0,0,0,0,x\r\n")
        self.assertIn("第一行不是表头", ledger.spend_cap_hit(CAPS)[1])

    def test_calibration_found_after_gbk_save(self):
        """H1 附带：账本在 Excel 里存成 GBK 后“校准”两个字成了乱码，以前整笔校准差额算进今天，每日上限被误拦"""
        ledger.record("gui", "a", 3.0, {}, "claude-opus-5-5")
        ledger.calibrate(53.0)
        raw = self.csv.read_text(encoding="utf-8").replace(ledger.CALIBRATION, "��")
        self.csv.write_bytes(raw.encode("utf-8"))
        self.assertAlmostEqual(ledger.spent_today(), 3.0)
        self.assertAlmostEqual(ledger.spent_this_cycle(), 53.0)

    def test_several_programs_writing_at_once_lose_nothing(self):
        """M6 界面、命令行、批量处理同时记账：以前只有线程锁，几个程序一起写会丢行、出现重复表头"""
        script = self.tmp / "writer.py"
        script.write_text(
            "import sys\n"
            f"sys.path.insert(0, {str(ROOT / 'app')!r})\n"
            "import ledger\nfrom pathlib import Path\n"
            "ledger.USAGE_CSV = Path(sys.argv[1]); ledger.PENDING_CSV = Path(sys.argv[2])\n"
            # 每笔金额都不一样：一模一样的两行（同一秒、同一对话、同样的钱）账本只算一次
            "for i in range(40):\n    ledger.record('gui', sys.argv[3], 0.01 + i / 1e6)\n", encoding="utf-8")
        env = dict(os.environ, PYTHONUTF8="1")
        procs = [subprocess.Popen([sys.executable, str(script), str(self.csv), str(self.pending), f"p{i}"], env=env)
                 for i in range(5)]
        for p in procs:
            self.assertEqual(p.wait(timeout=120), 0)
        rows = ledger._all_raw()
        self.assertEqual(len(rows), 200)
        self.assertEqual(self.csv.read_text(encoding="utf-8").count("time,tool"), 1)


class SmallLedgerFixes(TempLedger):
    def test_bad_goal_rows_are_skipped(self):
        """低8 goals.jsonl 有一行 t 不是数字：以前开工前估钱整个失效，之后的目标也记不进去"""
        ledger.GOALS_LOG.write_text(json.dumps({"id": "bad", "t": "昨天", "cost": 1}) + "\n", encoding="utf-8")
        for i in range(3):
            ledger.record_goal({"id": f"g{i}", "t": 100 + i, "model": "m", "status": "done", "cost": 2.0 + i})
        self.assertEqual([d["id"] for d in ledger.goal_rows()], ["g0", "g1", "g2"])
        self.assertEqual(ledger.goal_forecast("m")["n"], 3)

    def test_restored_cost_takes_the_newest_copy(self):
        """低9 同一个对话在两个项目文件夹里都有：以前取找到的第一份，可能是旧的"""
        sid = "11111111-2222-3333-4444-555555555555"
        for name, cost, age in (("a", 5.0, 100), ("b", 9.0, 0)):
            d = self.tmp / "projects" / name
            d.mkdir(parents=True)
            f = d / f"{sid}.jsonl"
            f.write_text(json.dumps({"type": "cost-state", "totalCostUSD": cost}) + "\n", encoding="utf-8")
            os.utime(f, (time.time() - age, time.time() - age))
        self.assertEqual(ledger.restored_cost(sid, self.tmp / "projects")[0], 9.0)

    def test_gap_between_total_and_models_is_recorded(self):
        """低4 总价比按模型加起来多：以前差额不记"""
        deltas = {"claude-opus-5-5": {"input": 1, "output": 1, "cache_read": 0, "cache_write": 0, "cost": 0.8, "web": 0}}
        ledger.record_models("gui", "s", deltas, fallback_cost=1.0)
        self.assertAlmostEqual(ledger.session_cost("s"), 1.0)

    def test_batch_ids_are_not_counted_as_conversations(self):
        """低5 “N 个对话”以前把批量处理的批次号也算进去"""
        ledger.record("gui", "s1", 1.0, {}, "claude-opus-5-5")
        ledger.record("batch", "msgbatch_1", 1.0, {}, "claude-sonnet-5-5")
        self.assertEqual(ledger.usage_report("cycle")["totals"]["sessions"], 1)


class GuiTurn(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)
        for p in (mock.patch.object(ledger, "USAGE_CSV", self.tmp / "usage.csv"),
                  mock.patch.object(ledger, "PENDING_CSV", self.tmp / "usage-pending.csv"),
                  mock.patch.object(gui, "LAST_SESSION", self.tmp / "last-session"),
                  mock.patch.object(gui.snapshots, "snapshot_agent_turn", lambda *a, **k: False)):
            p.start()
            self.addCleanup(p.stop)
        self.r = gui.Runner()
        self.r.s.update(budget=20.0, monthly_cap=100.0, goal_budget=10.0, daily_cap=0, api_key="sk-ant-test")
        self.r.turn = 3

    def msg(self, total):
        return SimpleNamespace(total_cost_usd=total, session_id="11111111-2222", subtype="success", is_error=False,
                               stop_reason=None, model_usage={}, errors=[], result="", api_error_status=None)

    async def test_result_without_total_does_not_double_count(self):
        """低2 结果里没带累计花费（None）：以前累计数被清成 0，下一轮把整个累计又记一遍（真实 3.2 记成 6.2）"""
        for total in (3.0, None, 3.2):
            self.r.result_seen = False
            await self.r.on_result(self.msg(total), "x", 0)
        self.assertAlmostEqual(ledger.session_cost("11111111-2222"), 3.2)

    async def test_last_session_file_failing_does_not_lose_the_cost(self):
        """M4 写“上次对话”文件失败（被占用、没权限）：以前抛错，这一轮的花费没记上"""
        with mock.patch.object(gui.LAST_SESSION.__class__, "write_text", side_effect=PermissionError("locked")):
            await self.r.on_result(self.msg(1.5), "x", 0)
        self.assertAlmostEqual(ledger.session_cost("11111111-2222"), 1.5)

    async def test_running_turn_stops_at_the_monthly_cap(self):
        """H2 这一轮进行中，别处（命令行、批量处理）花的钱加上这一轮的实时花费到了每月上限：停下这一轮
        （以前只靠 Claude 程序连接时拿到的额度，看不见别处新花的钱）"""
        ledger.record("chat", "other", 99.0, {}, "claude-opus-5-5")
        self.r.live_cost, self.r.last_cap_check = 1.5, 0.0
        stops = []
        with mock.patch.object(self.r, "stop", lambda user=True: stops.append(user) or asyncio.sleep(0)):
            await self.r.check_live_budget()
            await asyncio.sleep(0.05)
            await self.r.check_live_budget()          # 停过一次就不再重复提醒
        self.assertEqual(stops, [False])
        notes = [i["text"] for i in self.r.items if i["kind"] == "notice"]
        self.assertEqual(len(notes), 1)
        self.assertIn("每月上限", notes[0])

    async def test_running_turn_under_the_cap_keeps_going(self):
        ledger.record("chat", "other", 10.0, {}, "claude-opus-5-5")
        self.r.live_cost, self.r.last_cap_check = 1.5, 0.0
        with mock.patch.object(self.r, "stop", side_effect=AssertionError("不该停")):
            await self.r.check_live_budget()


class Cli(unittest.TestCase):
    def test_caps_are_read_again_from_the_settings_file(self):
        """M7 在图形界面里调低了每月上限：以前开着的命令行窗口一直按启动时的上限发"""
        tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, tmp)
        env = tmp / ".env"
        env.write_text("MONTHLY_CAP_USD=50\nDAILY_CAP_USD=0\nSESSION_BUDGET_USD=7\n", encoding="utf-8")
        with mock.patch.object(common, "ENV_FILE", env):
            self.assertEqual(common.read_spend_caps(), {"budget": 7.0, "monthly_cap": 50.0, "daily_cap": 0.0})
        self.assertIn("S.update(read_spend_caps())", (ROOT / "app" / "chat.py").read_text(encoding="utf-8"))

    def test_load_settings_caps_unchanged(self):
        s = common.load_settings()
        for k in ("budget", "monthly_cap", "daily_cap"):
            self.assertIn(k, s)


class Page(unittest.TestCase):
    def test_usage_page(self):
        js = (ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("'claude-fable-5-2': 'Fable 5.2'", js)                # M10 Fable 认得出、有自己的颜色
        self.assertIn("'claude-fable-5-2': 4", js)
        self.assertIn("--series-4", (ROOT / "app" / "gui" / "style.css").read_text(encoding="utf-8"))
        self.assertIn("不是数字", js)                                        # M5 校准框只收数字
        self.assertIn("u.problem", js)                                       # 账本读不懂：用量页上方说清楚
        src = (ROOT / "app" / "gui.py").read_text(encoding="utf-8")
        self.assertIn("await asyncio.to_thread(all_session_titles)", src)    # M9 调用记录认所有文件夹的对话

    def test_calibration_input_check(self):
        """M5 校准框：只填“$”以前当成 0（本周期一下用完、整个月被拦），“1,79”当成 179"""
        js = (ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8")
        start = js.index("let num = v.replace")
        code = js[start:js.index("try {", start)]
        # 页面文字现在走 T() / L``（英文界面），这里给个原样返回的替身
        probe = ("const toast = () => {}; const T = (s) => s; const L = (s, ...v) => String.raw({ raw: s }, ...v);\n"
                 "function check(v) { " + code.replace("return;", "return null;")
                 + " return Number(num); }\n"
                 "console.log(JSON.stringify(['$', '1,79', '0x10', '$1,234.5', '12.5', ' 7 '].map(check)));")
        try:
            out = subprocess.run(["node", "-e", probe], capture_output=True, text=True, timeout=30)
        except FileNotFoundError:
            self.skipTest("没装 node")
        self.assertEqual(json.loads(out.stdout), [None, None, None, 1234.5, 12.5, 7])


if __name__ == "__main__":
    unittest.main()
