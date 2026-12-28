"""“全部放行”就不再弹卡片：Claude 程序自己还来问的（比如命令里有一行 #requires）也直接放行。"""

from __future__ import annotations

import asyncio
import unittest
from unittest import mock

import _support  # noqa: F401  （先导入：准备临时文件夹、固定界面语言）
import chat
import common
import gui
from claude_agent_sdk import PermissionResultAllow

# 实际弹过卡片的那种命令：只是把一个脚本写进文件，脚本第一行是 #requires
CMD = "[IO.File]::WriteAllText(\"$PWD\\tools\\a.ps1\", @'\n#requires -Version 7\nGet-Date\n'@)"


class AllowAll(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        r = self.r = gui.Runner()
        r.emit = mock.AsyncMock()
        r.emit_meta = mock.AsyncMock()
        r.s["approval_mode"] = "bypass"
        p = mock.patch.object(gui, "update_env")
        p.start()
        self.addCleanup(p.stop)

    async def ask(self, tool="PowerShell", data=None):
        """问一次；弹出卡片在等人时返回 (任务, 卡片)"""
        t = asyncio.create_task(self.r.can_use_tool(tool, data or {"command": CMD}, None))
        for _ in range(5):
            await asyncio.sleep(0)
        return t, [i for i in self.r.items if i.get("status") == "pending"]

    async def test_no_card_when_everything_is_allowed(self):
        for tool, data in (("PowerShell", {"command": CMD}), ("Write", {"file_path": "a.txt", "content": "x"})):
            t, cards = await self.ask(tool, data)
            self.assertEqual(cards, [], tool)
            self.assertIsInstance(await t, PermissionResultAllow)

    async def test_still_asks_in_smart_mode_and_in_plan_mode(self):
        """智能判断照常问；方案还没批准时也照常问（不能悄悄开始动手）"""
        for mode, planning in (("auto", False), ("bypass", True)):
            self.r.s["approval_mode"], self.r.planning, self.r.items = mode, planning, []
            t, cards = await self.ask()
            self.assertEqual(len(cards), 1, (mode, planning))
            self.r.resolve(cards[0]["id"], {"choice": "no"})
            self.assertEqual((await t).behavior, "deny")

    async def test_switching_to_allow_all_releases_waiting_cards(self):
        """弹着两张卡片时改成全部放行：两张都放行；它向你提的问题不替你回答"""
        self.r.s["approval_mode"] = "auto"
        a, _ = await self.ask()
        b, cards = await self.ask()
        q = asyncio.create_task(self.r.wait_for_user({"kind": "question", "status": "pending"}))
        await asyncio.sleep(0)
        self.assertEqual(len(cards), 2)
        await self.r.set_approval("bypass")
        self.assertEqual([(await asyncio.wait_for(t, 2)).behavior for t in (a, b)], ["allow", "allow"])
        self.assertFalse(q.done())
        q.cancel()

    async def test_command_line_version(self):
        with mock.patch.object(chat, "S", {"approval_mode": "bypass"}), mock.patch.object(chat, "ask", mock.AsyncMock(return_value="n")) as ask:
            self.assertEqual((await chat.can_use_tool("PowerShell", {"command": CMD}, None)).behavior, "allow")
            ask.assert_not_awaited()
        with mock.patch.object(chat, "S", {"approval_mode": "auto"}), mock.patch.object(chat, "ask", mock.AsyncMock(return_value="n")) as ask, \
                mock.patch("builtins.print"):
            self.assertEqual((await chat.can_use_tool("PowerShell", {"command": CMD}, None)).behavior, "deny")
            ask.assert_awaited()

    async def test_dangerous_commands_are_blocked_before_that(self):
        """带 #requires 的危险命令：钩子先拦下，轮不到“全部放行”"""
        for tail in ('Get-Content "' + str(common.ENV_FILE) + '"', "Set-Content .claude\\settings.json '{}'", "Format-Volume -DriveLetter D"):
            out = await common.guard_paths({"tool_name": "PowerShell", "tool_input": {"command": "#requires -Version 7\n" + tail}}, None, None)
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny", tail)


if __name__ == "__main__":
    unittest.main()
