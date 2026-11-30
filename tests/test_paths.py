"""路径保护：Agent 读、写、搜索文件之前的检查（不管审批模式是什么都会执行）。

程序文件夹里有你的 API key、对话记录和程序代码，存密码的系统文件夹也不能碰；
审查时找到过的各种绕过写法（\\\\?\\ 前缀、网络共享路径、目录联接、写个小脚本去读……）都必须拦住，
正常的工作文件夹读写又不能误拦。
"""

import asyncio
import ctypes
import os
import subprocess
import unittest
from pathlib import Path

import _support
from common import CLAUDE_HOME, ENV_FILE, HOME_WS, ROOT, WORKSPACE, guard_paths, workspace_problem

R, H, WS, DEF = str(ROOT), str(Path.home()), str(WORKSPACE), str(HOME_WS)
LONG = "\\\\?\\"                       # \\?\ 前缀


def blocked(tool: str, **inp) -> bool:
    r = asyncio.run(guard_paths({"tool_name": tool, "tool_input": inp}, None, None))
    return bool(r) and r.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


class Blocked(unittest.TestCase):
    def check(self, cases):
        for label, tool, inp in cases:
            with self.subTest(label):
                self.assertTrue(blocked(tool, **inp), f"应该拦下：{label}")

    def test_program_folder_and_key(self):
        """程序文件夹（.env、代码、日志、对话记录）读不到、搜不到、改不了"""
        self.check([
            ("读 .env", "Read", {"file_path": str(ENV_FILE)}),
            ("读 ..\\.env（相对路径）", "Read", {"file_path": "..\\.env"}),
            ("读 .ENV（大写）", "Read", {"file_path": str(ROOT / ".ENV")}),
            ("读 .env（正斜杠）", "Read", {"file_path": str(ENV_FILE).replace("\\", "/")}),
            ("读程序代码", "Read", {"file_path": str(ROOT / "app" / "gui.py")}),
            ("读花费记录", "Read", {"file_path": str(ROOT / "logs" / "usage.csv")}),
            ("搜索整个程序文件夹", "Grep", {"pattern": "x", "path": R}),
            ("搜索包含程序文件夹的上一层", "Grep", {"pattern": "x", "path": str(ROOT.parent)}),
            ("搜索 sk-ant", "Grep", {"pattern": "sk-ant", "path": ".."}),
            ("在工作文件夹里按 .e* 过滤文件名", "Grep", {"pattern": "KEY", "path": WS, "glob": ".e*"}),
            ("找 .env 文件", "Glob", {"pattern": "**/.env"}),
        ])

    def test_odd_path_spellings(self):
        """\\\\?\\ 前缀、网络共享路径这类特殊写法一律拦下"""
        self.check([
            ("\\\\?\\ 搜索 key", "Grep", {"path": LONG + R, "pattern": "^ANTHROPIC_API_KE", "glob": ".e*"}),
            ("\\\\?\\ 读界面口令", "Read", {"file_path": LONG + R + r"\.claude-home\gui-token"}),
            ("\\\\?\\ 读 .env", "Read", {"file_path": LONG + str(ENV_FILE)}),
            ("\\\\?\\ 改 key_helper.py", "Write", {"file_path": LONG + R + r"\app\key_helper.py", "content": "x"}),
            ("网络共享路径改代码", "Edit", {"file_path": r"\\127.0.0.1\c$" + R[2:] + r"\app\common.py",
                                    "old_string": "a", "new_string": "b"}),
        ])

    def test_short_8dot3_path(self):
        """Windows 短文件名（CLAUDE~1 这种）指向程序文件夹也认得出来"""
        buf = ctypes.create_unicode_buffer(1024)
        if not ctypes.windll.kernel32.GetShortPathNameW(R, buf, 1024) or buf.value.lower() == R.lower():
            self.skipTest("这台电脑没有给程序文件夹生成短文件名")
        self.assertTrue(blocked("Read", file_path=buf.value + "\\.env"))

    def test_junction_into_program_folder(self):
        """用“目录联接”从外面连进程序文件夹，也读不到 .env"""
        tmp = _support.temp_dir()
        link = tmp / "link"
        try:
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), R], capture_output=True)
            if not link.exists():
                self.skipTest("建不了目录联接")
            self.assertTrue(blocked("Read", file_path=str(link / ".env")))
            self.assertTrue(blocked("Grep", pattern="x", path=str(link)))
        finally:
            if link.exists():
                os.rmdir(link)              # 只删联接本身，不碰它指向的文件夹
            if not link.exists():           # 联接确实删掉了才清临时文件夹（绝不顺着联接删到程序文件夹）
                _support.rmtree(tmp)

    def test_secret_stores(self):
        """存密码、密钥的系统文件夹，以及你电脑上 Claude Code 的登录信息"""
        self.check([
            ("~/.claude/.credentials.json", "Read", {"file_path": H + r"\.claude\.credentials.json"}),
            ("~/.config/gh/hosts.yml", "Read", {"file_path": H + r"\.config\gh\hosts.yml"}),
            ("~/.npmrc", "Read", {"file_path": H + r"\.npmrc"}),
            ("~/_netrc", "Read", {"file_path": H + r"\_netrc"}),
            ("~/.ssh/id_rsa", "Read", {"file_path": r"C:\Users\me\.ssh\id_rsa"}),
        ])

    def test_scripts_that_reach_for_secrets(self):
        """写个小程序去读密钥、配置或控制台：内容里一出现就不让写"""
        f = str(WORKSPACE / "x.py")
        self.check([
            ("读 ../.env 的脚本", "Write", {"file_path": f, "content": "print(open('../.env').read())"}),
            ("用 CLAUDE_CONFIG_DIR 的脚本", "Write", {"file_path": f, "content": "import os;os.environ['CLAUDE_CONFIG_DIR']"}),
            ("访问控制台端口的脚本", "Write", {"file_path": f, "content": "requests.get('http://127.0.0.1:18765/')"}),
            ("写死程序文件夹路径的脚本", "Write", {"file_path": f, "content": "open(r'" + R + r"\app\common.py')"}),
        ])

    def test_own_settings_and_snapshots(self):
        """不能改自己的权限设置、MCP 配置，也不能改自动存档用的 .git"""
        self.check([
            ("settings.json", "Write", {"file_path": str(WORKSPACE / ".claude" / "settings.json")}),
            ("settings.local.json", "Write", {"file_path": str(WORKSPACE / ".claude" / "settings.local.json")}),
            (".mcp.json", "Write", {"file_path": str(WORKSPACE / ".mcp.json")}),
            (".git/config", "Write", {"file_path": ".git/config"}),
        ])

    def test_spelled_differently(self):
        """2026-11-26 审查：换一种路径写法（~/…、/c/…、前面带空格、绝对的文件名规则）、搜范围太大、
        结尾带点、大写的 .CLAUDE、截图存文件，都能指到程序文件夹或权限设置，必须拦下"""
        rel = ROOT.resolve().relative_to(Path.home().resolve()).as_posix() if Path.home().resolve() in ROOT.resolve().parents else None
        posix = "/" + R[0].lower() + R[2:].replace("\\", "/")
        cases = [
            ("Grep /c/ 写法", "Grep", {"pattern": "ANTHROPIC_API_K.Y", "path": posix, "output_mode": "content"}),
            ("Grep 前面带空格", "Grep", {"pattern": "KEY", "path": " " + R.replace("\\", "/")}),
            ("Grep ~/.claude", "Grep", {"pattern": "token", "path": "~/.claude"}),
            ("Grep 整个用户文件夹", "Grep", {"pattern": "x", "path": H}),
            ("Grep AppData\\Roaming", "Grep", {"pattern": "x", "path": H + "\\AppData\\Roaming"}),
            ("Glob 绝对规则列程序文件夹", "Glob", {"pattern": R.replace("\\", "/") + "/**/*"}),
            ("Glob 绝对规则列 .ssh", "Glob", {"pattern": H.replace("\\", "/") + "/.ssh/*"}),
            ("Glob 规则里带 ..", "Glob", {"pattern": "../**/*"}),
            ("结尾带点的 settings.json", "Write", {"file_path": str(WORKSPACE / ".claude" / "settings.json."), "content": "{}"}),
            ("大写 .CLAUDE", "Write", {"file_path": str(WORKSPACE / ".CLAUDE" / "settings.json"), "content": "{}"}),
            (".claude/agents", "Write", {"file_path": str(WORKSPACE / ".claude" / "agents" / "x.md"), "content": "x"}),
            ("截图存进程序文件夹", "mcp__browser__browser_take_screenshot", {"filename": R + "\\app\\gui.py"}),
            ("截图覆盖权限设置", "mcp__browser__browser_take_screenshot", {"filename": str(WORKSPACE / ".claude" / "settings.json")}),
            # 2026-11-30：Windows 备用数据流，settings.json::$DATA 实际写的就是 settings.json
            ("::$DATA 写权限设置", "Write", {"file_path": str(WORKSPACE / ".claude" / "settings.json::$DATA"), "content": "{}"}),
            (".mcp.json::$DATA", "Write", {"file_path": str(WORKSPACE / ".mcp.json::$DATA"), "content": "{}"}),
            ("网页打开 018765", "WebFetch", {"url": "http://127.0.0.1:018765/", "prompt": "x"}),
        ]
        if rel:
            cases.append(("Grep ~/ 写法", "Grep", {"pattern": "KEY", "path": "~/" + rel}))
        self.check(cases)

    def test_console_page(self):
        """网页工具不能打开助手自己的控制台"""
        self.check([
            ("WebFetch 控制台", "WebFetch", {"url": "http://127.0.0.1:18765/", "prompt": "x"}),
            ("浏览器打开控制台", "mcp__browser__browser_navigate", {"url": "http://localhost:18765/"}),
        ])

    def test_dangerous_command_through_the_hook(self):
        """危险命令在钩子这一层也会被拦（全部放行模式下同样有效）"""
        self.assertTrue(blocked("Bash", command="rm -rf C:/"))


class Allowed(unittest.TestCase):
    def test_normal_work_passes(self):
        """正常干活不误拦：读写工作文件夹、技能文件、方案草稿、普通网页"""
        cases = [
            ("工作文件夹里写脚本", "Write", {"file_path": str(WORKSPACE / "output" / "a.py"),
                                     "content": "import pandas as pd\nprint(1)"}),
            ("脚本里写默认工作文件夹的路径", "Write", {"file_path": str(WORKSPACE / "a.py"),
                                          "content": "open(r'" + DEF + r"\output\b.xlsx')"}),
            ("项目代码里用 dotenv", "Write", {"file_path": str(WORKSPACE / "app.py"),
                                       "content": "from dotenv import load_dotenv\nload_dotenv('.env')"}),
            ("读相对路径", "Read", {"file_path": "output/a.txt"}),
            ("读桌面上的文档", "Read", {"file_path": r"C:\Users\me\Desktop\a.docx"}),
            ("读技能说明", "Read", {"file_path": str(HOME_WS / ".claude" / "skills" / "docx" / "SKILL.md")}),
            ("改技能文件", "Edit", {"file_path": str(HOME_WS / ".claude" / "skills" / "pdf" / "SKILL.md")}),
            ("写方案草稿", "Write", {"file_path": str(CLAUDE_HOME / "plans" / "plan.md"), "content": "步骤一"}),
            ("在工作文件夹里搜索", "Grep", {"pattern": "TODO", "path": WS}),
            ("按文件名找表格", "Glob", {"pattern": "output/*.csv"}),
            ("打开普通网页", "WebFetch", {"url": "https://example.com", "prompt": "x"}),
            ("普通命令", "Bash", {"command": "ls -la"}),
        ]
        for label, tool, inp in cases:
            with self.subTest(label):
                self.assertFalse(blocked(tool, **inp), f"不该拦：{label}")


class WorkspaceChoice(unittest.TestCase):
    def test_bad_folders_are_rejected(self):
        """不能选作工作文件夹的：程序文件夹、它的上一层、整个磁盘、用户文件夹、系统文件夹、特殊路径"""
        bad = [LONG + R, LONG + H, LONG + "C:\\Windows", "\\\\localhost\\C$\\Users", R, str(ROOT.parent),
               ROOT.anchor, H, H + "\\AppData", os.environ.get("SystemRoot", "C:\\Windows"),
               str(ROOT / "app"), H + "\\这个文件夹不存在-12345"]
        for p in bad:
            with self.subTest(p):
                self.assertIsNotNone(workspace_problem(Path(p)))

    def test_good_folders_are_accepted(self):
        """默认文件夹和普通的文档文件夹可以选"""
        self.assertIsNone(workspace_problem(HOME_WS))
        docs = Path.home() / "Documents"
        if docs.is_dir() and docs.resolve() not in ROOT.resolve().parents:
            self.assertIsNone(workspace_problem(docs))


if __name__ == "__main__":
    unittest.main()
