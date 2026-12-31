"""1.4.1：最外面只留两个 .bat；batch 文件夹第一次用时才建，更新不碰它"""
import contextlib
import io
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _support  # noqa: F401

import batch
import updater

ROOT = _support.ROOT


class FirstBatchRun(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name) / "batch"
        for name, p in (("BATCH_DIR", self.d), ("INPUT", self.d / "input"), ("OUTPUT", self.d / "output"),
                        ("PROMPT_FILE", self.d / "prompt.txt"), ("STATE_FILE", self.d / "state.json")):
            m = mock.patch.object(batch, name, p)
            m.start()
            self.addCleanup(m.stop)
        m = mock.patch.object(batch.os, "startfile", create=True)      # 测试不真的打开文件夹
        self.opened = m.start()
        self.addCleanup(m.stop)

    def run_main(self):
        out = io.StringIO()
        with mock.patch.object(batch, "require_api_key") as key, mock.patch.object(batch, "submit") as submit, \
                contextlib.redirect_stdout(out):
            batch.main()
        key.assert_not_called()
        submit.assert_not_called()
        return out.getvalue()

    def test_makes_the_folder_and_spends_nothing(self):
        text = self.run_main()
        self.assertTrue((self.d / "input").is_dir())
        self.assertEqual(list((self.d / "input").iterdir()), [])
        self.assertGreater(len((self.d / "prompt.txt").read_text(encoding="utf-8")), 20)
        self.assertIn(str(self.d), text)
        self.opened.assert_called_once()
        self.assertFalse(batch.first_run())                            # 第二次就正常往下走

    def test_your_own_instructions_are_kept(self):
        self.d.mkdir()
        (self.d / "prompt.txt").write_text("my own", encoding="utf-8")
        self.run_main()
        self.assertEqual((self.d / "prompt.txt").read_text(encoding="utf-8"), "my own")

    def test_a_running_batch_is_not_taken_for_a_first_run(self):
        self.d.mkdir()
        (self.d / "state.json").write_text("{}", encoding="utf-8")
        self.assertFalse(batch.first_run())


class Layout(unittest.TestCase):
    def test_updates_never_touch_batch(self):
        for p in ("batch/prompt.txt", "batch/input/a.txt", "batch/x", "BATCH/prompt.txt"):
            self.assertFalse(updater.safe_path(p), p)

    def test_only_two_bats_in_front(self):
        self.assertEqual(sorted(f.name for f in ROOT.glob("*.bat")), ["gui.bat", "setup.bat"])

    def test_moved_bats_go_back_to_the_main_folder(self):
        for f in [*(ROOT / "cli").glob("*.bat"), *(ROOT / "dev").glob("*.bat")]:
            with self.subTest(f.name):
                text = f.read_text(encoding="utf-8")
                self.assertIn('cd /d "%~dp0.."', text)
                for script in re.findall(r"app\\\w+\.py", text):
                    self.assertTrue((ROOT / script.replace("\\", "/")).exists(), script)

    def test_agent_may_not_change_them(self):
        """它们在沙盒外面由你双击运行：不能让 Agent 从工作文件夹往上改"""
        import common
        for cmd in ("echo x > ../cli/chat.bat", "Set-Content ..\\cli\\batch.bat x", "del ../dev/test.bat"):
            self.assertTrue(any(re.search(r, cmd, re.I) for r, _why in common.FORBIDDEN), cmd)


if __name__ == "__main__":
    unittest.main()
