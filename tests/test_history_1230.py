"""2026-12-30 重新打开长任务对话：你写的目标、每轮小结（花费、改了哪些文件、撤销）、验收结果都要在；干活时也能看别的对话。"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import types
import unittest
from pathlib import Path
from unittest import mock

import _support  # noqa: F401  （先导入：准备临时文件夹、固定界面语言）
import gui
import ledger
import snapshots
from claude_agent_sdk._internal import sessions as sdk_sessions

NOTE = "\n\n（我上传了这些文件，都在 workspace 里：uploads/spec.md、uploads/b.png）"
T0 = dt.datetime(2026, 12, 29, 21, 0, 0)      # 本机时间


def cli(name, args=""):
    return f"<command-name>{name}</command-name>\n            <command-message>x</command-message>\n            <command-args>{args}</command-args>"


def stamp(minutes: float) -> str:
    return (T0 + dt.timedelta(minutes=minutes)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def entry(uid, parent, role, content, at, **kw):
    if role == "assistant":
        content = [{"type": "text", "text": content}]
    return {"type": role, "uuid": uid, "parentUuid": parent, "sessionId": "s", "timestamp": stamp(at),
            "message": {"role": role, "content": content}, **kw}


def jsonl(*entries) -> str:
    return "\n".join(json.dumps(e, ensure_ascii=False) for e in entries) + "\n"


def row(minutes, tool, cost, model="claude-opus-5-6", sid="s", tokens=100):
    return {"time": T0 + dt.timedelta(minutes=minutes), "tool": tool, "session_id": sid, "cost": cost, "input": tokens,
            "output": tokens, "cache_read": tokens * 8, "cache_write": 0, "model": model}


class Typed(unittest.TestCase):
    def test_goal_handled_by_the_cli_is_shown_as_you_typed_it(self):
        self.assertEqual(gui.clean_user_text(cli("/goal", "造一个港口\n要能玩")), "/goal 造一个港口\n要能玩")
        for quiet in (cli("/compact", "Summarize"), "<local-command-stdout>Goal set</local-command-stdout>",
                      "[Request interrupted by user]", "<command-name>/goal</command-name>"):
            self.assertEqual(gui.clean_user_text(quiet), "", quiet[:40])
        self.assertEqual(gui.clean_user_text("what does <command-name>/goal</command-name> mean"),
                         "what does <command-name>/goal</command-name> mean")

    def test_attachments_go_back_to_chips(self):
        self.assertEqual(gui.split_files("看看这个" + NOTE), ("看看这个", ["uploads/spec.md", "uploads/b.png"]))
        self.assertEqual(gui.split_files(gui.with_files("看看", ["a.txt"])), ("看看", ["a.txt"]))
        self.assertEqual(gui.split_files("没有附件"), ("没有附件", []))

    def title(self, *entries, first="/goal"):
        f = gui.WORKSPACE.parent / "typed.jsonl"
        f.write_text(jsonl(*entries), encoding="utf-8")
        self.addCleanup(f.unlink)
        gui._TYPED.clear()
        with mock.patch.object(sdk_sessions, "_resolve_session_file_path", return_value=f):
            return gui.session_title(types.SimpleNamespace(session_id="s", custom_title=None, summary=None, first_prompt=first))

    def test_untitled_goal_chat_is_not_called_goal(self):
        self.assertEqual(self.title(entry("u1", None, "user", cli("/goal", "造一个港口" + NOTE), 0)), "造一个港口")

    def test_goal_with_only_an_attachment_uses_its_name(self):
        self.assertEqual(self.title(entry("u1", None, "user", cli("/goal", NOTE.strip()), 0)), "spec")

    def test_nothing_written_yet(self):
        self.assertEqual(self.title({"type": "tools-used"}), "/goal")
        self.assertEqual(gui._TYPED, {})             # 不记住“没有”：第一句写进来以后再看


class PastTurns(unittest.TestCase):
    CHAT = jsonl(
        entry("u1", None, "user", cli("/goal", "造一个港口" + NOTE), 0), entry("a1", "u1", "assistant", "做好了，看 SUMMARY.md", 199),
        entry("u2", "a1", "user", "再改一下颜色", 300),
        entry("e2", "u2", "assistant", "API Error: 400 You have reached your specified workspace API usage limits. "
              "You will regain access on 2027-01-01 at 00:00 UTC.", 301, isApiErrorMessage=True, apiErrorStatus=400))
    ROWS = [row(200, "gui", 16.0), row(200, "gui", 0.5, "claude-haiku-5-5"), row(200.2, "title", 0.01), row(5, "gui", 9, sid="别的对话"),
            row(301.5, "gui", 0.25), row(400, "gui", 0.04, tokens=0)]
    SAVES = [("ccc3333", 302), ("bbb2222", 200.5), ("aaa1111", 100)]

    def load(self, saves=None, latest="ccc3333", goals=(), changes=()):
        when = [(rev, (T0 + dt.timedelta(minutes=m)).timestamp()) for rev, m in (self.SAVES if saves is None else saves)]
        with mock.patch.object(sdk_sessions, "_read_session_file", lambda sid, d: self.CHAT), \
                mock.patch.object(ledger, "_rows", lambda: list(self.ROWS)), mock.patch.object(ledger, "goal_rows", lambda: list(goals)), \
                mock.patch.object(snapshots, "agent_saves", lambda n=300: when), \
                mock.patch.object(snapshots, "latest_agent_save", lambda: latest), \
                mock.patch.object(snapshots, "commit_changes", lambda rev: [dict(f) for f in changes]):
            return gui.history_items("s")[0]

    def test_each_turn_gets_its_summary_back(self):
        items = self.load()
        self.assertEqual([it["kind"] for it in items], ["user", "assistant", "turn", "user", "notice", "turn"])
        self.assertEqual((items[0]["text"], items[0]["files"]), ("/goal 造一个港口", ["uploads/spec.md", "uploads/b.png"]))
        first, second = items[2], items[5]
        self.assertAlmostEqual(first["cost"], 16.5)
        self.assertEqual(first["seconds"], 200 * 60)
        self.assertEqual(first["models"], {"claude-opus-5-6": 16.0, "claude-haiku-5-5": 0.5})
        self.assertEqual((first["commit"], first["can_undo"]), ("bbb2222", False))
        self.assertEqual((second["commit"], second["can_undo"]), ("ccc3333", True))
        self.assertAlmostEqual(second["cost"], 0.25)
        self.assertAlmostEqual(second["total"], 16.8)       # 起标题、后来补记的也算进累计，但不单独成一轮

    def test_old_errors_are_explained_not_quoted(self):
        note = self.load()[4]
        self.assertNotIn("API Error", note["text"])
        self.assertEqual(note["level"], "warn")             # 不带“重试”按钮

    def test_goal_result_is_shown_again(self):
        end = (T0 + dt.timedelta(minutes=200.6)).timestamp()
        goals = [{"sid": "s", "t": end, "status": "budget", "why": "花到预算了"}, {"sid": "别的", "t": end, "status": "done", "why": "x"},
                 {"t": end, "status": "done", "text": "旧记录没有对话编号"}]
        items = self.load(goals=goals)
        self.assertEqual([it["kind"] for it in items][:4], ["user", "assistant", "goal", "turn"])
        self.assertEqual((items[2]["status"], items[2]["text"]), ("stopped", "花到预算了"))

    def test_deliverables_come_first(self):
        """一轮改了一千多个文件：以前按字母取前 40 个，全是 archive/，成品一个也看不到"""
        many = [{"path": f"archive/f{i:04}.txt", "add": 1, "del": 0, "status": "A"} for i in range(900)]
        many += [{"path": f"output/v2/frames/{i}.png", "add": None, "del": None, "status": "A"} for i in range(80)]
        many += [{"path": "output/v2/game.mp4", "add": None, "del": None, "status": "A"}, {"path": "output/v2/SUMMARY.md", "add": 5, "del": 2, "status": "A"}]
        card = self.load(changes=many)[2]
        self.assertEqual([f["path"] for f in card["files"][:2]], ["output/v2/SUMMARY.md", "output/v2/game.mp4"])
        self.assertEqual((len(card["files"]), card["files_total"], card["outs_total"], card["add_total"], card["del_total"]), (40, 982, 82, 905, 2))

    def test_unreadable_ledger_still_opens_the_chat(self):
        with mock.patch.object(gui, "past_turns", side_effect=OSError("locked")), mock.patch.object(gui, "log"), \
                mock.patch.object(sdk_sessions, "_read_session_file", lambda sid, d: self.CHAT):
            self.assertEqual([it["kind"] for it in gui.history_items("s")[0]], ["user", "assistant", "user", "notice"])


class ChangeLists(unittest.TestCase):
    def test_saves_are_listed_and_counted_once(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            ws, repo = Path(tmp) / "ws", Path(tmp) / "repo"
            ws.mkdir()
            with mock.patch.object(snapshots, "WORKSPACE", ws), mock.patch.object(snapshots, "GIT_DIR", repo), \
                    mock.patch.object(snapshots, "_available", True):
                snapshots.ensure_repo()
                (ws / "a.txt").write_text("one\ntwo\n", encoding="utf-8")
                self.assertTrue(snapshots.snapshot_agent_turn(1, "写 a"))
                rev = snapshots.head()
                self.assertEqual([r for r, _ in snapshots.agent_saves()], [rev])
                self.assertEqual(snapshots.latest_agent_save(), rev)
                want = [{"path": "a.txt", "add": 2, "del": 0, "status": "A"}]
                self.assertEqual(snapshots.commit_changes(rev), want)
                with mock.patch.object(snapshots, "_git", side_effect=AssertionError("又算了一遍")):
                    self.assertEqual(snapshots.commit_changes(rev), want)
                (ws / "a.txt").write_text("mine\n", encoding="utf-8")
                snapshots.snapshot_user_changes()              # 你自己改过、存过档：这一轮不能再撤销
                self.assertEqual(snapshots.latest_agent_save(), "")
                self.assertEqual([r for r, _ in snapshots.agent_saves()], [rev])


class ReadOnly(unittest.TestCase):
    def ask(self, info):
        req = types.SimpleNamespace(match_info={"sid": "ABC"})
        with mock.patch.object(gui, "get_session_info", return_value=info), \
                mock.patch.object(gui, "history_items", lambda sid: ([{"kind": "user", "text": sid}], {})):
            return json.loads(asyncio.run(gui.api_read_session(req)).text)

    def test_reading_another_chat_does_not_switch_to_it(self):
        got = self.ask(types.SimpleNamespace(session_id="abc", custom_title="港口", summary=None, first_prompt="x", tag=None))
        self.assertEqual((got["title"], got["items"]), ("港口", [{"kind": "user", "text": "abc"}]))
        self.assertFalse(self.ask(None)["ok"])
        self.assertFalse(self.ask(types.SimpleNamespace(session_id="abc", custom_title="x", summary=None, first_prompt="x", tag=gui.HIDDEN_TAG))["ok"])


if __name__ == "__main__":
    unittest.main()
