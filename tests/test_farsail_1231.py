"""2026-12-31 改名叫“远航”（Farsail），以及动手前的那句进展说明直接显示出来。"""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _support
import common  # noqa: F401
import gui
import shortcut
import updater
from claude_agent_sdk import StreamEvent

ROOT = Path(__file__).resolve().parent.parent


def lnk(root: Path, pad: bytes = b"L\x00" * 40) -> bytes:
    """快捷方式文件里和这里有关的部分：前面一段长短不定的内容，然后是按 UTF-16 存的参数"""
    return pad + f'"{root}\\app\\gui.py"'.encode("utf-16-le") + b"\x00" * 9


class Icon(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="claude-test-"))
        self.addCleanup(_support.rmtree, self.d)
        self.root = Path(r"C:\some where\Claude API")
        p = mock.patch.object(shortcut, "refresh_icons")      # 测试不去惊动真的桌面
        self.refreshed = p.start()
        self.addCleanup(p.stop)

    def names(self):
        return sorted(p.name for p in self.d.iterdir())

    def test_name_by_language(self):
        for lang, name in (("zh", "远航.lnk"), ("zh-TW", "远航.lnk"), ("en", "Farsail.lnk"), ("de", "Farsail.lnk")):
            self.assertEqual(shortcut.path_for(self.d, lang).name, name)
        (self.d / "远航.lnk").write_bytes(b"")
        self.assertEqual(shortcut.path_for(self.d, "en").name, "远航.lnk")      # 已经有一个就用它，不多放一个

    def test_old_icon_gets_the_new_name(self):
        for old in shortcut.OLD:
            for pad in (b"L\x00" * 40, b"L" * 77):
                with self.subTest(old=old, pad=len(pad)):
                    (self.d / old).write_bytes(lnk(self.root, pad))
                    self.assertEqual(shortcut.rename_old(self.d, "zh", self.root).name, "远航.lnk")
                    self.assertEqual(self.names(), ["远航.lnk"])
                    (self.d / "远航.lnk").unlink()

    def test_other_icons_are_left_alone(self):
        (self.d / "Claude 助手.lnk").write_bytes(lnk(Path(r"D:\another copy")))      # 打开的是另一份程序
        self.assertIsNone(shortcut.rename_old(self.d, "zh", self.root))
        self.assertEqual(self.names(), ["Claude 助手.lnk"])
        (self.d / "Claude 助手.lnk").write_bytes(lnk(self.root))
        (self.d / "Farsail.lnk").write_bytes(b"mine")                               # 已经有新名字的：不覆盖
        self.assertIsNone(shortcut.rename_old(self.d, "zh", self.root))
        self.assertEqual((self.d / "Farsail.lnk").read_bytes(), b"mine")
        self.assertIsNone(shortcut.rename_old(self.d / "nowhere", "zh", self.root))
        self.refreshed.assert_not_called()


class OldVersionsStillUpdate(unittest.TestCase):
    def test_the_signed_app_id_never_changes(self):
        """1.3.7 及以前的版本只认签名里写着这个名字的更新：改了它们就再也更新不了"""
        self.assertEqual(updater.APP_ID, "claude-agent-desktop")


def ev(**event):
    return StreamEvent(uuid="u", session_id="s", event=event, parent_tool_use_id=None)


def think(text):
    return [ev(type="content_block_start", content_block={"type": "thinking", "thinking": ""}),
            ev(type="content_block_delta", delta={"type": "thinking_delta", "thinking": text}),
            ev(type="content_block_stop")]


def tool():
    return [ev(type="content_block_start", content_block={"type": "tool_use", "name": "Read"}), ev(type="content_block_stop")]


def end(tokens):
    return [ev(type="message_delta", delta={"stop_reason": "tool_use"},
               usage={"output_tokens": 300, "output_tokens_details": {"thinking_tokens": tokens}}), ev(type="message_stop")]


class ProgressNotes(unittest.TestCase):
    def play(self, *replies):
        async def run():
            r = gui.Runner()
            with mock.patch.object(r, "track_live_cost", mock.AsyncMock()):
                for reply in replies:
                    for e in [ev(type="message_start", message={"id": "m"}), *reply]:
                        await r.handle(e, "", 0.0)
            return [(i["text"], bool(i.get("note")), i["streaming"]) for i in r.items if i["kind"] == "thinking"]
        return asyncio.run(run())

    def test_second_block_of_a_reply_is_the_note(self):
        got = self.play(think("想很久") + think("找到两个错，先修掉。") + tool() + end(4000), think("下一步") + tool() + end(90))
        self.assertEqual(got, [("想很久", False, False), ("找到两个错，先修掉。", True, False), ("下一步", False, False)])

    def test_reply_without_reasoning_is_a_note(self):
        self.assertEqual(self.play(think("基线没问题，接着看代码。") + tool() + end(0)), [("基线没问题，接着看代码。", True, False)])

    def test_reopened_chat_shows_the_same(self):
        def line(mid, block, tokens=50):
            return {"type": "assistant", "message": {"id": mid, "role": "assistant", "content": [block], "usage": {
                "input_tokens": 1, "output_tokens": 2, "output_tokens_details": {"thinking_tokens": tokens}}}}
        t, use = (lambda s: {"type": "thinking", "thinking": s, "signature": "x"}), {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "a"}}
        rows = [line("m1", t("想")), line("m1", t("说明")), line("m1", use), line("m2", t("另一条回复")), line("m3", t("只有说明"), 0)]
        with mock.patch.object(gui, "full_transcript", return_value=rows):
            got = [(i["text"], i["note"]) for i in gui.transcript_items("s", [])[0] if i["kind"] == "thinking"]
        self.assertEqual(got, [("想", False), ("说明", True), ("另一条回复", False), ("只有说明", True)])
