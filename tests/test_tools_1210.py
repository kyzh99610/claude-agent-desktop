"""2026-12-10 给 Agent 加的工具（用户：“给它也安装些我会常用到的mcp和tools以及各种工具组吧”）。

- 浏览器工具：平时用装好的 Playwright MCP 带 Edge；安全沙盒里改用无界面 Chromium（以前沙盒里一律没有浏览器）
- 查文档：Context7 之外加微软文档、DeepWiki，三个都自动放行、一个开关管
- 命令行小工具（pandoc、rg）进 PATH；安装时核对 SHA-256，对不上不装
- npm 的 .ps1 启动文件删掉（沙盒里 PowerShell 不许运行 .ps1，tsc、eslint、prettier 会全报错）

都是离线测试：临时文件夹、假的下载内容，不连网、不花钱，也不启动 Claude 程序。
"""

import hashlib
import io
import json
import os
import zipfile
from pathlib import Path
from unittest import mock
import unittest

import _support
import common
import gui
import install_extras
import keyproxy
import sandbox

FAKE = "sk-ant-api03-FAKE-" + "q9Z1" * 20
NODE = r"C:\fake\node.exe"


def fake_tools_node() -> Path:
    """一个装好了 Playwright MCP 的假 .tools-node。"""
    root = _support.temp_dir()
    cli = root / "node_modules" / "@playwright" / "mcp" / "cli.js"
    cli.parent.mkdir(parents=True)
    cli.write_text("// fake", encoding="utf-8")
    return root


class BrowserConfig(unittest.TestCase):
    def setUp(self):
        self.tools_node = fake_tools_node()
        self.exe = Path(r"C:\fake\chrome-headless-shell.exe")
        patches = [mock.patch.object(common, "TOOLS_NODE", self.tools_node),
                   mock.patch.object(common.shutil, "which", lambda name: NODE if name == "node" else None)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_outside_sandbox_uses_local_install_with_edge(self):
        cfg = common.browser_mcp(None)["browser"]
        self.assertEqual(cfg["command"], NODE)
        self.assertEqual(cfg["args"][0], str(self.tools_node / "node_modules" / "@playwright" / "mcp" / "cli.js"))
        self.assertEqual(cfg["args"][1:], ["--browser", "msedge"])      # 看得到窗口；Chromium 自带的沙盒照常开着

    def test_outside_sandbox_without_install_falls_back_to_npx(self):
        with mock.patch.object(common, "TOOLS_NODE", _support.temp_dir()):
            self.assertEqual(common.browser_mcp(None), common.BROWSER_MCP)

    def test_sandbox_uses_headless_chromium(self):
        with mock.patch.object(common, "headless_browser", lambda: self.exe):
            cfg = common.browser_mcp(r"C:\x\agent-tmp")["browser"]
        args = cfg["args"]
        for flag in ("--headless", "--isolated", "--no-sandbox"):
            self.assertIn(flag, args)
        self.assertEqual(args[args.index("--browser") + 1], "chromium")
        self.assertEqual(args[args.index("--executable-path") + 1], str(self.exe))
        # Playwright 要往 LOCALAPPDATA 下写个小文件，真 AppData 沙盒写不了（实测 EPERM）：指到沙盒自己的临时文件夹
        self.assertTrue(cfg["env"]["LOCALAPPDATA"].startswith(r"C:\x\agent-tmp"))

    def test_sandbox_without_chromium_or_install_has_no_browser(self):
        with mock.patch.object(common, "headless_browser", lambda: None):
            self.assertEqual(common.browser_mcp(r"C:\x\agent-tmp"), {})
        with mock.patch.object(common, "headless_browser", lambda: self.exe), \
                mock.patch.object(common, "TOOLS_NODE", _support.temp_dir()):
            self.assertEqual(common.browser_mcp(r"C:\x\agent-tmp"), {})   # 不会退回 npx 带 Edge（Edge 在沙盒里起不来）

    def sandbox_options(self, **extra):
        s = dict(gui.Runner().s, api_key=FAKE, sandbox=True, browser=True, **extra)
        with mock.patch.object(keyproxy, "ACTIVE", mock.Mock(url="http://127.0.0.1:5555", token="sk-ant-sandbox-standin")), \
                mock.patch.dict(sandbox.STATE, {"ok": True, "cli": r"C:\x\agent-bin\claude.exe", "tmp": r"C:\x\agent-tmp"}):
            return common.build_options(s)

    def test_sandbox_options_include_browser_with_the_same_limits(self):
        with mock.patch.object(common, "headless_browser", lambda: self.exe):
            o = self.sandbox_options()
        self.assertIn("--headless", o.mcp_servers["browser"]["args"])
        for t in common.BROWSER_BLOCKED:
            self.assertIn(t, o.disallowed_tools)
        for t in common.BROWSER_READONLY:
            self.assertIn(t, o.allowed_tools)
        matcher = o.hooks["PreToolUse"][0].matcher
        self.assertIn("mcp__browser__", matcher)                 # 打开 file:// 这类检查照样管着
        self.assertIn(common.SANDBOX_BROWSER_NOTE, o.system_prompt["append"])
        self.assertNotIn(common.SANDBOX_NO_BROWSER, o.system_prompt["append"])

    def test_sandbox_prompt_says_no_browser_when_not_installed(self):
        with mock.patch.object(common, "headless_browser", lambda: None):
            o = self.sandbox_options()
        self.assertNotIn("browser", o.mcp_servers)
        self.assertIn(common.SANDBOX_NO_BROWSER, o.system_prompt["append"])
        self.assertNotIn(common.SANDBOX_BROWSER_NOTE, o.system_prompt["append"])

    def test_playwright_version_is_the_same_everywhere(self):
        """BROWSER_BLOCKED 是按 0.0.83 的工具列表写的：npx 那条、安装清单、锁文件必须是同一版"""
        pinned = install_extras.NODE_DEPS["@playwright/mcp"]
        self.assertRegex(pinned, r"^\d+\.\d+\.\d+$")               # 精确版本，不带 ^
        self.assertIn(f"@playwright/mcp@{pinned}", common.BROWSER_MCP["browser"]["args"])
        lock = json.loads(install_extras.NODE_LOCK.read_text(encoding="utf-8"))
        self.assertEqual(lock["packages"]["node_modules/@playwright/mcp"]["version"], pinned)
        self.assertEqual(lock["packages"][""]["dependencies"], install_extras.NODE_DEPS)


class DocsServers(unittest.TestCase):
    def options(self, on: bool):
        return common.build_options(dict(gui.Runner().s, api_key=FAKE, sandbox=False, browser=False, docs_mcp=on))

    def test_three_docs_servers_auto_allowed(self):
        self.assertEqual(set(common.DOCS_MCP), {"context7", "mslearn", "deepwiki"})
        for cfg in common.DOCS_MCP.values():
            self.assertTrue(cfg["url"].startswith("https://"))
        o = self.options(True)
        for name in common.DOCS_MCP:
            self.assertIn(name, o.mcp_servers)
            self.assertIn(f"mcp__{name}", o.allowed_tools)

    def test_switch_off_removes_all_three(self):
        o = self.options(False)
        for name in common.DOCS_MCP:
            self.assertNotIn(name, o.mcp_servers)
            self.assertNotIn(f"mcp__{name}", o.allowed_tools)


class CliToolsOnPath(unittest.TestCase):
    def test_exe_folders_go_on_path(self):
        bin_root = _support.temp_dir()
        exe_dir = bin_root / "ripgrep" / "ripgrep-16.0.0-x86_64-pc-windows-msvc"
        exe_dir.mkdir(parents=True)
        (exe_dir / "rg.exe").write_bytes(b"")
        with mock.patch.object(common, "TOOLS_BIN", bin_root):
            path = common.tool_env()["PATH"].split(os.pathsep)
        self.assertIn(str(exe_dir), path)

    def test_missing_folder_is_fine(self):
        with mock.patch.object(common, "TOOLS_BIN", _support.temp_dir() / "nope"):
            common.tool_env()


def zip_with(name: str, data: bytes = b"exe") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"tool-1.0/{name}", data)
        zf.writestr("tool-1.0/LICENSE", "license")
    return buf.getvalue()


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class InstallCliTools(unittest.TestCase):
    def setUp(self):
        self.bin = _support.temp_dir()
        for p in (mock.patch.object(install_extras, "TOOLS_BIN", self.bin), mock.patch.object(install_extras, "say", lambda m: None)):
            p.start()
            self.addCleanup(p.stop)

    def test_pins_look_right(self):
        for name, url, sha, exe in install_extras.CLI_TOOLS:
            with self.subTest(tool=name):
                self.assertRegex(sha, r"^[0-9a-f]{64}$")
                self.assertRegex(url, r"^https://github\.com/[^/]+/[^/]+/releases/download/[\d.]+/")
                self.assertTrue(exe.endswith(".exe"))

    def test_checksum_mismatch_is_not_installed(self):
        data = zip_with("tool.exe")
        tools = [("tool", "https://example.invalid/t.zip", "0" * 64, "tool.exe")]
        with mock.patch.object(install_extras, "CLI_TOOLS", tools), \
                mock.patch.object(install_extras.urllib.request, "urlopen", lambda *a, **k: FakeResp(data)):
            self.assertFalse(install_extras.install_cli_tools())
        self.assertFalse((self.bin / "tool").exists())

    def test_good_download_installs_once_and_new_pin_reinstalls(self):
        data = zip_with("tool.exe")
        sha = hashlib.sha256(data).hexdigest()
        calls = []

        def urlopen(url, timeout=None):
            calls.append(url)
            return FakeResp(data)

        tools = [("tool", "https://example.invalid/t.zip", sha, "tool.exe")]
        with mock.patch.object(install_extras, "CLI_TOOLS", tools), \
                mock.patch.object(install_extras.urllib.request, "urlopen", urlopen):
            self.assertTrue(install_extras.install_cli_tools())
            self.assertTrue((self.bin / "tool" / "tool-1.0" / "tool.exe").exists())
            self.assertTrue((self.bin / "tool" / "tool-1.0" / "LICENSE").exists())
            self.assertTrue(install_extras.install_cli_tools())
            self.assertEqual(len(calls), 1)                      # 装过的不再下载
        data2 = zip_with("tool.exe", b"v2")
        tools2 = [("tool", "https://example.invalid/t2.zip", hashlib.sha256(data2).hexdigest(), "tool.exe")]
        with mock.patch.object(install_extras, "CLI_TOOLS", tools2), \
                mock.patch.object(install_extras.urllib.request, "urlopen", lambda *a, **k: FakeResp(data2)):
            self.assertTrue(install_extras.install_cli_tools())  # 换了版本号：重新装
        self.assertEqual((self.bin / "tool" / "tool-1.0" / "tool.exe").read_bytes(), b"v2")


class NodeLaunchers(unittest.TestCase):
    def test_ps1_launchers_removed_after_install(self):
        root = _support.temp_dir()
        bin_dir = root / "node_modules" / ".bin"
        bin_dir.mkdir(parents=True)
        for n in ("tsc.ps1", "tsc.cmd", "eslint.ps1", "eslint.cmd"):
            (bin_dir / n).write_text("x", encoding="utf-8")
        with mock.patch.object(install_extras, "TOOLS_NODE", root), \
                mock.patch.object(install_extras, "NODE_LOCK", root / "missing-lock.json"), \
                mock.patch.object(install_extras.shutil, "which", lambda n: r"C:\fake\npm.cmd"), \
                mock.patch.object(install_extras.subprocess, "run", lambda *a, **k: mock.Mock(returncode=0)), \
                mock.patch.object(install_extras, "say", lambda m: None):
            self.assertTrue(install_extras.install_node())
        self.assertEqual(sorted(p.name for p in bin_dir.iterdir()), ["eslint.cmd", "tsc.cmd"])


class ContextSize(unittest.TestCase):
    """2026-12-10 用户：“现在claude 不是auto default成400k吗，试试也让他400k”"""

    def test_default_is_400k(self):
        env_file = _support.temp_dir() / ".env"
        env_file.write_text("MAIN_MODEL=claude-opus-5-5\n", encoding="utf-8")
        with mock.patch.object(common, "ENV_FILE", env_file), mock.patch.dict(os.environ):
            os.environ.pop("COMPACT_AT_TOKENS", None)
            self.assertEqual(common.load_settings()["compact_at"], 400_000)

    def test_real_compaction_point_reaches_the_page(self):
        """Claude 程序在上限减 33K 处压缩（400K 档是 367K）：界面显示它报的数，不再说“到 400K 附近”"""
        r = gui.Runner()

        async def usage():
            return {"totalTokens": 52_000, "autoCompactThreshold": 367_000}

        r.client = mock.Mock(get_context_usage=usage)
        r.s = {**r.s, "compact_at": 400_000}
        gui.asyncio.run(r.update_context())
        self.assertEqual(r.meta()["compact_point"], 367_000)
        r.s = {**r.s, "compact_at": 200_000}                  # 刚换小、还没重新问到：旧数比新上限还大，不显示
        self.assertIsNone(r.meta()["compact_point"])
        src = (_support.ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("m.compact_point", src)


class SandboxStatus(unittest.TestCase):
    def status(self, exe):
        with mock.patch.object(sandbox, "supported", lambda: True), \
                mock.patch.object(gui, "SANDBOX_TASK", None), \
                mock.patch.dict(sandbox.STATE, {"ok": True, "warnings": []}), \
                mock.patch.object(keyproxy, "ACTIVE", mock.Mock()), \
                mock.patch.object(gui, "headless_browser", lambda: exe):
            return gui.sandbox_status({"sandbox": True})

    def test_status_text_matches_what_is_installed(self):
        self.assertIn("Chromium", self.status(Path(r"C:\fake\chs.exe")))
        self.assertNotIn("沙盒里没有浏览器", self.status(Path(r"C:\fake\chs.exe")))
        self.assertIn("setup.bat", self.status(None))


if __name__ == "__main__":
    unittest.main()
