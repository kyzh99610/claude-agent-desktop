"""自动更新（2026-12-17）：只装签名对得上、比现在新、从 GitHub 下载的版本；不碰你的数据；装到一半出错全部换回去。

都是离线测试：临时文件夹、测试用的签名钥匙、假的下载（不连 GitHub）。
"""

import base64
import hashlib
import io
import json
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import _support
import gui
import updater
from aiohttp.test_utils import TestClient, TestServer
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

REAL_KEY = updater.PUBLIC_KEY          # 发布用的真公钥（下面的测试换成测试钥匙）
KEY = Ed25519PrivateKey.generate()
PUB = base64.b64encode(KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
BASE = {"app/gui.py": b"print('gui')\n", "app/updater.py": b"VERSION = 'x'\n", "requirements.txt": b"aiohttp\n"}


def make_zip(files: dict, links: tuple = ()) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
        for name in links:
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o120777 << 16)
            z.writestr(info, "../../target")
    return buf.getvalue()


def release(version: str = "9.0.0", files: dict | None = None, removed: list | None = None, key=KEY, **over):
    data = make_zip(files or BASE)
    m = {"app": updater.APP_ID, "version": version, "commit": "0" * 40, "zip": f"x-{version}.zip", "size": len(data),
         "sha256": hashlib.sha256(data).hexdigest(), "removed": removed or [], **over}
    raw = json.dumps(m).encode("utf-8")
    return data, raw, base64.b64encode(key.sign(raw))


class Base(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(updater, "PUBLIC_KEY", PUB)
        p.start()
        self.addCleanup(p.stop)
        self.tmp = _support.temp_dir("upd-")
        self.addCleanup(_support.rmtree, self.tmp)


class Versions(unittest.TestCase):
    def test_parse_and_compare(self):
        self.assertEqual(updater.parse("v1.2.0"), (1, 2, 0))
        self.assertEqual(updater.parse("1.10.3"), (1, 10, 3))
        self.assertGreater(updater.parse("1.10.0"), updater.parse("1.9.9"))     # 按数字比，不按文字
        for bad in ("", "1.2", "v1.2.0-beta", "1.2.0.1", "x1.2.0", None):
            self.assertIsNone(updater.parse(bad), bad)
        self.assertIsNotNone(updater.parse(updater.VERSION))

    def test_private_folder_is_the_apps(self):
        import common
        self.assertEqual(updater.STAGE.parent, common.PRIVATE)       # 沙盒不准读写的地方
        self.assertEqual(updater.ROOT, common.ROOT)


class Paths(unittest.TestCase):
    def test_safe_paths(self):
        for good in ("app/gui.py", "README.md", ".env.example", ".gitignore", ".github/workflows/tests.yml",
                     "batch/input/示例-省钱小贴士.txt", "docs/screenshots/a.png", "tests/test_x.py"):
            self.assertTrue(updater.safe_path(good), good)
        for bad in ("../x.py", "app/../../x", "/etc/passwd", "C:/Windows/x", "C:x", "app\\gui.py", "a//b", "./a",
                    ".env", ".env.local", ".venv/Scripts/python.exe", ".venv-tools/x", ".claude-home/settings.json",
                    ".claude-private/gui-token", ".CLAUDE-PRIVATE/x", "workspace/a.txt", "logs/gui.log", ".git/config",
                    ".tools-node/node.exe", "node_modules/x", "batch/state.json", "batch/output/a", "batch/input/mine.txt",
                    "app/con.py", "app/NUL", "app/x.", "app/ x.py", "WORKSP~1/CLAUDE.md", ".CLAUD~1/gui-token",
                    "app/x.py:stream", ""):
            self.assertFalse(updater.safe_path(bad), bad)


class Zips(unittest.TestCase):
    def test_good_zip(self):
        self.assertEqual(sorted(updater.check_zip(make_zip(BASE))), sorted(BASE))

    def test_bad_zips_are_refused_whole(self):
        cases = [make_zip({**BASE, "../evil.py": b"x"}), make_zip({**BASE, ".env": b"ANTHROPIC_API_KEY=x"}),
                 make_zip({**BASE, "workspace/a.txt": b"x"}), make_zip(BASE, links=("app/link.py",)),
                 make_zip({**BASE, "APP/GUI.py": b"x"}),                       # 只差大小写的重名
                 make_zip({"app/gui.py": b"x", "requirements.txt": b""}),     # 少了 updater
                 b"not a zip"]
        for data in cases:
            with self.assertRaises(updater.UpdateError):
                updater.check_zip(data)
        with mock.patch.object(updater, "MAX_FILES", 3):
            with self.assertRaises(updater.UpdateError):
                updater.check_zip(make_zip({**BASE, "a.txt": b"", "b.txt": b""}))


class Signatures(Base):
    def test_good_manifest(self):
        _d, raw, sig = release()
        self.assertEqual(updater.check_manifest(raw, sig)["version"], "9.0.0")

    def test_refused(self):
        other = Ed25519PrivateKey.generate()
        _d, raw, sig = release()
        cases = [
            (raw.replace(b"9.0.0", b"9.0.1"), sig),                 # 改过内容
            release(key=other)[1:],                                 # 别人的钥匙签的
            (raw, base64.b64encode(b"x" * 64)),
            (raw, b"%%%"),
            release(version="0.0.1")[1:],                           # 旧版本：不能拿旧签名把你降回去
            release(version=updater.VERSION)[1:],
            release(app="other-app")[1:],
            release(removed=["../../x"])[1:],
            release(removed=[".env"])[1:],
            release(size=0)[1:],
            release(zip="../x.zip")[1:],
            release(sha256="abc")[1:],
        ]
        for raw2, sig2 in cases:
            with self.assertRaises(updater.UpdateError, msg=raw2[:120]):
                updater.check_manifest(raw2, sig2)

    def test_real_key_is_well_formed(self):
        self.assertEqual(len(base64.b64decode(REAL_KEY, validate=True)), 32)


class Urls(unittest.TestCase):
    def test_only_github_over_https(self):
        for good in ("https://api.github.com/repos/x/y/releases/latest", "https://github.com/x/y/releases/download/v1/a.zip",
                     "https://objects.githubusercontent.com/a", "https://release-assets.githubusercontent.com/a"):
            updater._check_url(good)
        for bad in ("http://github.com/x", "https://github.com.evil.example/x", "https://evil.example/github.com",
                    "https://user:pw@github.com/x", "https://github.com:8443/x", "file:///C:/x", "ftp://github.com/x"):
            with self.assertRaises(updater.UpdateError, msg=bad):
                updater._check_url(bad)

    def test_redirects_are_checked(self):
        h = updater._Redirect()
        with self.assertRaises(updater.UpdateError):
            h.redirect_request(mock.Mock(), None, 302, "Found", {}, "https://evil.example/a.zip")


class Downloads(Base):
    def fake_get(self, files: dict):
        def get(url, limit, accept="application/octet-stream"):
            data = files[url]
            if len(data) > limit:
                raise updater.UpdateError("too big")
            return data
        return get

    def gh(self, version="9.0.0", assets=("x-9.0.0.zip", "release.json", "release.json.sig")):
        return json.dumps({"tag_name": f"v{version}", "html_url": f"https://github.com/{updater.REPO}/releases/tag/v{version}",
                           "assets": [{"name": a, "browser_download_url": f"https://github.com/dl/{a}"} for a in assets]}).encode()

    def test_new_version_is_downloaded_checked_and_staged(self):
        data, raw, sig = release()
        files = {updater.API: self.gh(), "https://github.com/dl/x-9.0.0.zip": data,
                 "https://github.com/dl/release.json": raw, "https://github.com/dl/release.json.sig": sig}
        stage = self.tmp / "stage"
        with mock.patch.object(updater, "_get", self.fake_get(files)):
            st = updater.check_and_stage(stage)
        self.assertEqual((st["state"], st["version"]), ("ready", "9.0.0"))
        self.assertEqual(updater.staged(stage)["version"], "9.0.0")
        # 下载好以后被改过：不再认
        (stage / "update.zip").write_bytes(data + b"x")
        self.assertIsNone(updater.staged(stage))

    def test_nothing_newer(self):
        with mock.patch.object(updater, "_get", self.fake_get({updater.API: self.gh(updater.VERSION)})):
            self.assertEqual(updater.check_and_stage(self.tmp / "s")["state"], "latest")
        with mock.patch.object(updater, "_get", self.fake_get({updater.API: self.gh("0.9.0")})):
            self.assertIsNone(updater.latest())

    def test_bad_downloads_are_not_staged(self):
        data, raw, sig = release()
        good = {updater.API: self.gh(), "https://github.com/dl/x-9.0.0.zip": data,
                "https://github.com/dl/release.json": raw, "https://github.com/dl/release.json.sig": sig}
        bad_zip = make_zip({**BASE, "app/gui.py": b"evil"})
        cases = [
            {"https://github.com/dl/x-9.0.0.zip": bad_zip},                                   # 换了安装包
            {"https://github.com/dl/release.json.sig": base64.b64encode(b"y" * 64)},          # 签名不对
            {updater.API: self.gh(assets=("x-9.0.0.zip",))},                                  # 没签名
            {updater.API: self.gh("9.0.1")},                                                  # 标的版本和签名里的不一样
        ]
        for i, change in enumerate(cases):
            stage = self.tmp / f"s{i}"
            with mock.patch.object(updater, "_get", self.fake_get({**good, **change})):
                with self.assertRaises(updater.UpdateError, msg=i):
                    updater.check_and_stage(stage)
            self.assertIsNone(updater.staged(stage), i)
            self.assertFalse((stage / "ready.json").exists(), i)


class Apply(Base):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "app-root"
        files = {**BASE, "app/old_only.py": b"old", "tests/test_gone.py": b"old test", "README.md": b"old readme",
                 ".env": b"ANTHROPIC_API_KEY=sk-ant-keep", "workspace/mine.txt": b"mine",
                 ".claude-private/gui-token": b"tok", "batch/input/mine.txt": b"mine", "notes.txt": b"user file"}
        for name, data in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_bytes(data)
        self.stage = self.tmp / "stage"
        self.stage.mkdir()

    def stage_release(self, files, removed=()):
        data, raw, sig = release(files=files, removed=list(removed))
        (self.stage / "update.zip").write_bytes(data)
        (self.stage / "release.json").write_bytes(raw)
        (self.stage / "release.json.sig").write_bytes(sig)

    def read(self, name):
        return (self.root / name).read_bytes()

    def test_files_are_replaced_and_user_data_is_untouched(self):
        new = {**BASE, "app/gui.py": b"print('new gui')\n", "app/new.py": b"new", "README.md": b"new readme"}
        self.stage_release(new, removed=["tests/test_gone.py", "notes-never-shipped.txt", "batch/prompt.txt"])
        pip = mock.Mock(return_value=(True, ""))
        res = updater.apply(self.root, self.stage, pip=pip)
        self.assertTrue(res["ok"])
        self.assertEqual(self.read("app/gui.py"), b"print('new gui')\n")
        self.assertEqual(self.read("app/new.py"), b"new")
        self.assertFalse((self.root / "tests/test_gone.py").exists())            # 新版本删掉的测试
        self.assertEqual(self.read("app/old_only.py"), b"old")                     # 没在删除名单里的留着
        for name, data in ((".env", b"ANTHROPIC_API_KEY=sk-ant-keep"), ("workspace/mine.txt", b"mine"),
                           (".claude-private/gui-token", b"tok"), ("batch/input/mine.txt", b"mine"), ("notes.txt", b"user file")):
            self.assertEqual(self.read(name), data, name)
        pip.assert_not_called()                                                    # 库没变，不装
        self.assertFalse((self.stage / "backup").exists())
        self.assertEqual(list(self.root.rglob("*.update-tmp")), [])

    def test_new_libraries_are_installed_first(self):
        self.stage_release({**BASE, "requirements.txt": b"aiohttp\nnewlib\n", "app/gui.py": b"new"})
        pip = mock.Mock(return_value=(True, ""))
        updater.apply(self.root, self.stage, pip=pip)
        pip.assert_called_once()
        self.assertEqual(pip.call_args[0][0].read_bytes(), b"aiohttp\nnewlib\n")
        self.assertEqual(self.read("app/gui.py"), b"new")

    def test_library_failure_changes_nothing(self):
        self.stage_release({**BASE, "requirements.txt": b"newlib\n", "app/gui.py": b"new"})
        with self.assertRaises(updater.UpdateError):
            updater.apply(self.root, self.stage, pip=mock.Mock(return_value=(False, "no network")))
        self.assertEqual(self.read("app/gui.py"), BASE["app/gui.py"])
        self.assertEqual(self.read("requirements.txt"), BASE["requirements.txt"])

    def test_failure_halfway_puts_everything_back(self):
        new = {**BASE, "README.md": b"new readme", "app/gui.py": b"new gui", "app/zz_new.py": b"new"}
        self.stage_release(new, removed=["tests/test_gone.py"])
        real_replace, calls = updater.os.replace, []

        def flaky(src, dst):
            calls.append(dst)
            if len(calls) == 3:
                raise PermissionError("locked")
            return real_replace(src, dst)
        with mock.patch.object(updater.os, "replace", flaky):
            with self.assertRaises(updater.UpdateError):
                updater.apply(self.root, self.stage, pip=mock.Mock(return_value=(True, "")))
        self.assertEqual(self.read("README.md"), b"old readme")
        self.assertEqual(self.read("app/gui.py"), BASE["app/gui.py"])
        self.assertFalse((self.root / "app/zz_new.py").exists())
        self.assertTrue((self.root / "tests/test_gone.py").exists())
        self.assertEqual(list(self.root.rglob("*.update-tmp")), [])

    def test_tampered_stage_is_refused(self):
        self.stage_release({**BASE, "app/gui.py": b"new"})
        (self.stage / "update.zip").write_bytes(make_zip({**BASE, "app/gui.py": b"evil"}))
        with self.assertRaises(updater.UpdateError):
            updater.apply(self.root, self.stage, pip=mock.Mock(return_value=(True, "")))
        self.assertEqual(self.read("app/gui.py"), BASE["app/gui.py"])

    def test_apply_process_uses_only_the_standard_library(self):
        """装更新的进程不能加载第三方库：装新库时会被它自己占着（Windows 上换不掉）"""
        import ast
        tree = ast.parse((Path(updater.__file__)).read_text(encoding="utf-8"))
        top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        mods = {a.name.split(".")[0] for n in top if isinstance(n, ast.Import) for a in n.names}
        mods |= {n.module.split(".")[0] for n in top if isinstance(n, ast.ImportFrom) and n.module}
        import sys
        self.assertLessEqual(mods - {"__future__"}, set(sys.stdlib_module_names))


class Gui(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        port = _support.free_port()
        p = mock.patch.object(gui, "PORT", port)
        p.start()
        self.addCleanup(p.stop)
        self.client = TestClient(TestServer(gui.make_app(), host="127.0.0.1", port=port))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.r = gui.Runner()
        for target, attr, val in ((gui, "RUNNER", self.r), (gui, "UPDATE", {"state": ""}), (gui, "UPDATE_RESULT", None),
                                  (gui, "UPDATING", False)):
            p = mock.patch.object(target, attr, val)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(gui.RESTART.clear)

    async def post(self, path):
        resp = await self.client.post(path, json={}, headers={"X-Token": gui.TOKEN})
        return await resp.json()

    async def test_apply_needs_a_checked_download_and_an_idle_agent(self):
        with mock.patch.object(updater, "dev_checkout", return_value=False), mock.patch.object(updater, "staged", return_value=None):
            self.assertFalse((await self.post("/api/update/apply"))["ok"])
        self.assertFalse(gui.UPDATING)
        with mock.patch.object(updater, "dev_checkout", return_value=False), \
                mock.patch.object(updater, "staged", return_value={"version": "9.0.0"}), mock.patch.object(self.r, "busy", True):
            self.assertFalse((await self.post("/api/update/apply"))["ok"])
        self.assertFalse(gui.RESTART.is_set())
        with mock.patch.object(updater, "dev_checkout", return_value=False), \
                mock.patch.object(updater, "staged", return_value={"version": "9.0.0"}):
            self.assertTrue((await self.post("/api/update/apply"))["ok"])
        self.assertTrue(gui.UPDATING and gui.RESTART.is_set())

    async def test_git_copy_is_left_alone(self):
        with mock.patch.object(updater, "dev_checkout", return_value=True):
            self.assertFalse((await self.post("/api/update/check"))["ok"])
            self.assertFalse((await self.post("/api/update/apply"))["ok"])
            self.assertIn("git pull", gui.update_status({}))
            self.assertFalse(gui.start_staged_update())

    async def test_check_reports_errors_and_keeps_a_ready_download(self):
        with mock.patch.object(updater, "dev_checkout", return_value=False), \
                mock.patch.object(updater, "check_and_stage", side_effect=updater.UpdateError("连不上 GitHub：x")), \
                mock.patch.object(updater, "staged", return_value=None):
            r = await self.post("/api/update/check")
        self.assertTrue(r["ok"])
        self.assertIn("连不上 GitHub", r["status"])
        with mock.patch.object(updater, "dev_checkout", return_value=False), \
                mock.patch.object(updater, "check_and_stage", side_effect=updater.UpdateError("x")), \
                mock.patch.object(updater, "staged", return_value={"version": "9.0.0", "url": "u"}):
            r = await self.post("/api/update/check")
        self.assertTrue(r["ready"])
        self.assertEqual(gui.update_meta()["version"], "9.0.0")
        self.assertEqual(self.r.meta()["update"]["state"], "ready")

    def test_settings(self):
        self.assertEqual(gui.more_settings_env({"auto_update": False}), {"AUTO_UPDATE": "0"})
        s = gui.settings_json(self.r.s)
        self.assertIn("auto_update", s["more"])
        self.assertTrue(s["update_status"].startswith("v") or "git" in s["update_status"])
        js = (_support.ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8")
        for needle in ('id="more-auto_update"', "/api/update/check", "/api/update/apply", "renderUpdate(m.update)"):
            self.assertIn(needle, js)

    def test_startup_install_only_on_a_plain_start(self):
        staged = {"version": "9.0.0"}
        for argv, setting, want in ((["gui.py"], True, True), (["gui.py", "--no-window"], True, True),
                                    (["gui.py", "--updated"], True, False), (["gui.py", "--restart"], True, False),
                                    (["gui.py"], False, False)):
            with mock.patch.object(gui.sys, "argv", argv), mock.patch.object(updater, "dev_checkout", return_value=False), \
                    mock.patch.object(updater, "staged", return_value=staged), \
                    mock.patch.object(gui, "load_settings", return_value={"auto_update": setting}), \
                    mock.patch.object(updater, "spawn_apply") as sp:
                self.assertEqual(gui.start_staged_update(), want, argv)
            if want:
                self.assertEqual(sp.call_args[0][1], [a for a in argv[1:] if a == "--no-window"])

    def test_result_after_update(self):
        for res, state in (({"ok": True, "from": "1.0.0", "to": updater.VERSION, "time": time.time()}, "updated"),
                           ({"ok": False, "error": "pip install failed", "time": time.time()}, "failed")):
            with mock.patch.object(gui.sys, "argv", ["gui.py", "--updated"]), mock.patch.object(updater, "result", return_value=res):
                gui.load_update_result()
            self.assertEqual(gui.UPDATE_RESULT["state"], state)
            self.assertEqual(gui.update_meta()["state"], state)
            gui.UPDATE_RESULT = None
        with mock.patch.object(gui.sys, "argv", ["gui.py"]), mock.patch.object(updater, "result", return_value={"ok": False}):
            gui.load_update_result()
        self.assertIsNone(gui.UPDATE_RESULT)


if __name__ == "__main__":
    unittest.main()
