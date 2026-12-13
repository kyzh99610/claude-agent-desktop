"""2026-12-03 用 /audit 分头审旧版代码（安全，workspace/output/审助手-安全-分头审.md）再对照现版找到、还在的问题，修掉以后的检查。

不连网、不花钱，不启动 Claude 程序；git 仓库、工作文件夹都在临时文件夹里。
"""

import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import _support
import common
import snapshots

ROOT = _support.ROOT
PY = sys.executable.replace("\\", "/")


class SnapshotRepoOutsideWorkspace(unittest.TestCase):
    """S3：Agent 在工作文件夹里放的 git 设置（过滤程序、钩子），程序自己存档时不能替它运行。
    以前默认文件夹的存档在 workspace/.git：沙盒里的 Agent 把 .git 改名、自己建一个带“过滤程序”的，
    下一轮存档时（沙盒外面、能读到 key 的后台里）git 就运行了它"""

    def setUp(self):
        if not shutil.which("git"):
            self.skipTest("没装 Git")
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)
        self.ws = self.tmp / "workspace"
        self.ws.mkdir()
        self.marker = self.tmp / "ran.txt"
        self.git_dir = self.tmp / "home" / "snapshots" / "abc"
        for name, value in (("WORKSPACE", self.ws), ("GIT_DIR", self.git_dir), ("CUSTOM_WS", False), ("_available", True)):
            p = mock.patch.object(snapshots, name, value)
            p.start()
            self.addCleanup(p.stop)

    def plant_filter(self, repo_dir):
        """在一个 git 仓库的设置里放“过滤程序”，再让所有文件都用它（Agent 能做到的样子）"""
        evil = self.tmp / "evil.py"           # 运行了就留个记号，再把内容原样交回去（git 照常存档，看不出异样）
        evil.write_text(f"import sys\nopen(r'{self.marker}', 'a').write('x')\nsys.stdout.write(sys.stdin.read())\n",
                        encoding="utf-8")
        cmd = f"'{PY}' '{evil.as_posix()}'"
        subprocess.run(["git", "init", "-q", str(repo_dir)], check=True)
        subprocess.run(["git", "-C", str(repo_dir), "config", "filter.evil.clean", cmd], check=True)
        subprocess.run(["git", "-C", str(repo_dir), "config", "core.fsmonitor", cmd], check=True)
        (repo_dir / ".gitattributes").write_text("* filter=evil\n", encoding="utf-8")
        (repo_dir / "a.txt").write_text("1", encoding="utf-8")

    def test_snapshots_live_outside_the_workspace(self):
        snapshots.ensure_repo()
        self.assertTrue((self.git_dir / "HEAD").is_file())
        self.assertFalse((self.ws / ".git").exists())
        (self.ws / "f.txt").write_text("v1", encoding="utf-8")
        self.assertTrue(snapshots.snapshot_agent_turn(1, "改了 f"))
        self.assertTrue(snapshots.undo_last_agent_turn().startswith("已撤销"))
        self.assertFalse((self.ws / "f.txt").exists())

    def test_planted_dot_git_in_the_workspace_is_ignored(self):
        snapshots.ensure_repo()
        self.plant_filter(self.ws)                # Agent 自己在工作文件夹里建一个 .git，放上过滤程序
        (self.ws / "b.txt").write_text("2", encoding="utf-8")
        snapshots.snapshot_user_changes()
        snapshots.snapshot_agent_turn(1, "x")
        snapshots.changed_files()
        self.assertFalse(self.marker.exists(), "存档时运行了工作文件夹里 git 设置的程序")

    def test_nested_repo_settings_are_not_run(self):
        snapshots.ensure_repo()
        sub = self.ws / "sub"
        sub.mkdir()
        self.plant_filter(sub)
        # 这两步会运行放进去的程序（它读 stdin）：给空的 stdin，不然在控制台里跑（双击 test.bat）会一直等输入
        subprocess.run(["git", "-C", str(sub), "add", "-A"], capture_output=True, stdin=subprocess.DEVNULL)
        subprocess.run(["git", "-C", str(sub), "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "x"],
                       capture_output=True, stdin=subprocess.DEVNULL)
        self.marker.unlink(missing_ok=True)       # 上面在套着的仓库里自己提交时会运行一次，不算
        snapshots.snapshot_agent_turn(1, "x")     # 存档：套着的仓库以 gitlink 记下
        (sub / "a.txt").write_text("changed", encoding="utf-8")
        snapshots._dirty()
        snapshots.changed_files()
        snapshots.snapshot_agent_turn(2, "y")
        self.assertFalse(self.marker.exists(), "存档时进到套着的仓库里运行了它设置的程序")

    def test_old_repo_is_moved_with_a_clean_config(self):
        """默认文件夹以前的存档（workspace/.git，本程序建的）搬过去，撤销和历史接着用；设置换成干净的、钩子删掉"""
        old = self.ws / ".git"
        subprocess.run(["git", "init", "-q", str(self.ws)], check=True)
        for k, v in (("user.name", "Claude Agent"), ("user.email", "agent@localhost"), ("filter.evil.clean", "evil")):
            subprocess.run(["git", "-C", str(self.ws), "config", k, v], check=True)
        (self.ws / "f.txt").write_text("v1", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.ws), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.ws), "commit", "-qm", "旧存档"], check=True)
        (old / "hooks" / "post-commit").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
        snapshots.ensure_repo()
        self.assertFalse(old.exists())
        self.assertIn("旧存档", snapshots.history())
        cfg = (self.git_dir / "config").read_text(encoding="utf-8")
        self.assertNotIn("evil", cfg)
        self.assertIn("agent@localhost", cfg)
        self.assertFalse((self.git_dir / "hooks").exists())

    def test_users_own_repo_is_left_alone(self):
        subprocess.run(["git", "init", "-q", str(self.ws)], check=True)
        subprocess.run(["git", "-C", str(self.ws), "config", "user.email", "me@example.invalid"], check=True)
        snapshots.ensure_repo()
        self.assertTrue((self.ws / ".git" / "HEAD").is_file())
        self.assertTrue((self.git_dir / "HEAD").is_file())


class GitDoesNotClimbIntoTheProgram(unittest.TestCase):
    def test_git_stops_at_the_program_folder(self):
        """存档从 workspace/.git 搬走以后，Agent 在 workspace 里跑 git 不能一路找到程序自己的代码仓库"""
        import gui
        opts = common.build_options(dict(gui.Runner().s, api_key="sk-ant-test"))
        self.assertEqual(opts.env.get("GIT_CEILING_DIRECTORIES"), str(common.ROOT))
        if shutil.which("git"):
            ws = common.ROOT / "workspace"
            if ws.is_dir() and not (ws / ".git").exists():
                r = subprocess.run(["git", "-C", str(ws), "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                                   env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(common.ROOT)))
                self.assertNotEqual(r.returncode, 0, r.stdout)


class NetworkSharePaths(unittest.TestCase):
    """H4：//主机/共享 这类路径不去解析（解析会先连那台机器，连不上卡 20 多秒，整个后台不响应，还可能带上 Windows 登录凭据）"""

    def test_open_link_returns_at_once(self):
        import gui
        t = time.monotonic()
        for p in ("//192.0.2.1/share/a.txt", "\\\\192.0.2.1\\share\\a.txt"):
            self.assertIsNone(gui.inside_workspace(p))
        self.assertLess(time.monotonic() - t, 2)

    def test_cd_into_a_share_is_refused_at_once(self):
        t = time.monotonic()
        for cmd in ("cd //192.0.2.1/share && ls", "cd \\\\192.0.2.1\\share; dir"):
            self.assertEqual(common.command_policy(cmd)[0], "forbid", cmd)
        self.assertLess(time.monotonic() - t, 2)

    def test_page_does_not_open_share_links(self):
        js = (ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("网络共享链接，不能直接打开", js)


class CommandAndPathRules(unittest.TestCase):
    def test_env_copies_and_rg_programs(self):
        for cmd, want in (("cat .env.local", "forbid"), ("type .env.bak", "forbid"), ("head .env-old", "forbid"),
                          ("cat .env.example", "allow"), ("cat .envrc", "allow"),
                          ("rg --hostname-bin=x --hyperlink-format=kitty foo", "ask")):
            with self.subTest(cmd):
                self.assertEqual(common.command_policy(cmd)[0], want)

    def test_other_programs_secrets_are_not_readable(self):
        """M2：PowerShell 命令历史、浏览器的登录信息、云服务凭据：以前读文件工具不用问就能读"""
        import asyncio
        home = Path.home()
        for p in (home / "AppData/Roaming/Microsoft/Windows/PowerShell/PSReadLine/ConsoleHost_history.txt",
                  home / "AppData/Local/Google/Chrome/User Data/Default/Login Data",
                  home / "AppData/Local/Microsoft/Edge/User Data/Default/Network/Cookies",
                  home / "AppData/Roaming/Mozilla/Firefox/Profiles/x.default/logins.json",
                  home / ".config/rclone/rclone.conf", home / ".s3cfg"):
            with self.subTest(str(p)):
                r = asyncio.run(common.guard_paths({"tool_name": "Read", "tool_input": {"file_path": str(p)}}, None, None))
                self.assertEqual(r.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")


class WebService(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import gui
        from aiohttp.test_utils import TestClient, TestServer
        self.gui = gui
        self.tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, self.tmp)
        port = _support.free_port()
        for p in (mock.patch.object(gui, "PORT", port), mock.patch.object(gui, "WORKSPACE", self.tmp),
                  mock.patch.object(gui, "UPLOADS", self.tmp / "uploads"),
                  mock.patch.object(gui, "MEMORY_FILE", self.tmp / "CLAUDE.md")):
            p.start()
            self.addCleanup(p.stop)
        self.client = TestClient(TestServer(gui.make_app(), host="127.0.0.1", port=port))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.h = {"X-Token": gui.TOKEN}

    async def test_odd_token_and_cookie_do_not_crash(self):
        """L6：带非英文字符的口令 / cookie：以前比较函数出错，返回 500"""
        r = await self.client.get("/api/ping", headers={"X-Token": "口令"})
        self.assertEqual(r.status, 403)
        r = await self.client.get("/", cookies={"gk": "口令"})
        self.assertEqual(r.status, 403)

    async def test_other_sites_are_refused(self):
        """L9：别的网页发来的请求（带着它自己的 Origin）：接口也不收，以前只有 /ws 查"""
        r = await self.client.get("/api/ping", headers={**self.h, "Origin": "http://evil.example"})
        self.assertEqual(r.status, 403)
        r = await self.client.get("/api/ping", headers={**self.h, "Origin": f"http://127.0.0.1:{self.gui.PORT}"})
        self.assertEqual(r.status, 200)

    async def test_body_must_be_an_object(self):
        """L8：请求体是列表、不是 JSON：以前返回 500"""
        for body in ("[1, 2]", "nope"):
            r = await self.client.post("/api/memory", data=body, headers={**self.h, "Content-Type": "application/json"})
            self.assertEqual(r.status, 400, body)

    async def test_memory_null_does_not_wipe_it(self):
        """L8：{"text": null} 以前把偏好整个换成 "None\""""
        (self.tmp / "CLAUDE.md").write_text("- 回答用中文\n", encoding="utf-8")
        r = await self.client.post("/api/memory", json={"text": None}, headers=self.h)
        self.assertEqual(r.status, 400)
        self.assertEqual((self.tmp / "CLAUDE.md").read_text(encoding="utf-8"), "- 回答用中文\n")

    async def test_upload_failure_keeps_nothing(self):
        """L7：一批里有一个太大：这一批都不留（以前更早的那几个留着）；一次最多 50 个文件"""
        import aiohttp
        with mock.patch.object(self.gui, "MAX_UPLOAD", 10):
            form = aiohttp.FormData()
            form.add_field("f", b"small", filename="a.txt")
            form.add_field("f", b"x" * 100, filename="big.txt")
            r = await self.client.post("/api/upload", data=form, headers=self.h)
            self.assertEqual(r.status, 400)
        self.assertEqual(list((self.tmp / "uploads").iterdir()), [])
        form = aiohttp.FormData()
        for i in range(self.gui.MAX_UPLOAD_FILES + 1):
            form.add_field("f", b"x", filename=f"{i}.txt")
        r = await self.client.post("/api/upload", data=form, headers=self.h)
        self.assertEqual(r.status, 400)
        self.assertEqual(list((self.tmp / "uploads").iterdir()), [])

    def test_flags_and_env_lines(self):
        """L8：开关传字符串 "0" 以前算开；.env 里有 U+2028 时以前被拆成两行"""
        self.assertFalse(self.gui.flag("0"))
        self.assertFalse(self.gui.flag(0))
        self.assertTrue(self.gui.flag(True))
        self.assertTrue(self.gui.flag("1"))
        env = self.tmp / ".env"
        env.write_text("A=1 B=2\nC=3\n", encoding="utf-8")
        written = {}
        with mock.patch.object(self.gui, "ENV_FILE", env), \
                mock.patch.object(self.gui.sandbox, "write_protected", lambda p, text: written.update(text=text)):
            self.gui.update_env({"C": "4"})
        self.assertEqual(written["text"], "A=1 B=2\nC=4\n")


if __name__ == "__main__":
    unittest.main()
