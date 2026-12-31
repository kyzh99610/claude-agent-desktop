"""任务栏图标：大小正好的图标都在 icon.ico 里；只换我们自己的窗口；标题不再每秒变（变一次浏览器就换回糊的）"""
import re
import unittest
from pathlib import Path
from unittest import mock

import _support  # noqa: F401
from PIL import Image

import winicon

ROOT = _support.ROOT


class FakeWindows:
    """假装的 Windows：记住每个窗口现在的图标，收到换图标的消息就换。"""

    def __init__(self, dpi=144, hung=False):
        self.dpi, self.hung, self.icons, self.loaded = dpi, hung, {0: 7, 1: 8}, []

    def GetDpiForWindow(self, hwnd):
        return self.dpi

    def LoadImageW(self, _inst, path, kind, w, h, flags):
        self.loaded.append((Path(path).name, w, h))
        return 1000 + w

    def SendMessageTimeoutW(self, hwnd, msg, which, value, _flags, _ms, out):
        if self.hung:
            return 0
        if msg == 0x80:
            self.icons[which] = value
        out._obj.value = self.icons[which]
        return 1


class SharpIcon(unittest.TestCase):
    def run_with(self, fake, times=1):
        with mock.patch.object(winicon, "_user32", return_value=fake), mock.patch.object(winicon, "_loaded", {}), \
                mock.patch.object(winicon, "windows", return_value=[5]), mock.patch.object(winicon.os, "name", "nt"):
            return [winicon.refresh(Path("profile")) for _ in range(times)]

    def test_sets_exact_size_once(self):
        fake = FakeWindows()
        self.assertEqual(self.run_with(fake, 3), [1, 0, 0])            # 已经是我们的就不再发消息
        self.assertEqual(fake.icons, {1: 1048, 0: 1024})               # 150% 缩放：任务栏 48 像素，标题栏 24 像素
        self.assertEqual(fake.loaded, [("icon.ico", 48, 48), ("icon.ico", 24, 24)])

    def test_puts_it_back_after_the_browser_changes_it(self):
        fake = FakeWindows()
        self.run_with(fake)
        fake.icons[1] = 8
        self.assertEqual(self.run_with(fake), [1])
        self.assertEqual(fake.icons[1], 1048)

    def test_hung_window_is_left_alone(self):
        self.assertEqual(self.run_with(FakeWindows(hung=True)), [0])

    def test_not_windows(self):
        with mock.patch.object(winicon.os, "name", "posix"), mock.patch.object(winicon, "_user32") as api:
            self.assertEqual(winicon.refresh(Path("x")), 0)
        api.assert_not_called()

    def test_every_scaling_has_its_own_picture(self):
        with Image.open(winicon.ICON) as im:
            have = {w for w, _ in im.info["sizes"]}
        for percent in (100, 125, 150, 175, 200, 225, 250, 300):
            for base in (16, 32):
                self.assertIn(round(base * percent / 100), have, f"{percent}%")

    def test_page_title_always_ends_with_a_known_name(self):
        names = {"远航"}
        for f in (ROOT / "app/gui/i18n").glob("*.js"):
            names |= set(re.findall(r'^\s*"远航": "([^"]+)"', f.read_text(encoding="utf-8"), re.M))
        self.assertGreater(len(names), 2)
        self.assertLessEqual(names, set(winicon.NAMES))


class CalmTitle(unittest.TestCase):
    js = (ROOT / "app/gui/app.js").read_text(encoding="utf-8")

    def test_title_is_written_in_one_place(self):
        writes = re.findall(r"document\.title = ", self.js)
        self.assertEqual(len(writes), 2)                               # setTitle 里一处，开头翻译页面标题一处
        self.assertIn("if (document.title !== t) document.title = t;", self.js)

    def test_time_in_title_goes_by_the_minute(self):
        body = self.js[self.js.index("function liveTitle"):self.js.index("function updateLive")]
        self.assertIn("Math.floor(s / 60)", body)
        self.assertNotIn("elapsed()", body)


if __name__ == "__main__":
    unittest.main()
