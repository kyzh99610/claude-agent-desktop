"""环境检查：双击 check.bat 运行。

前 6 项完全免费；第 7 项会问你要不要发两条极小的测试请求（合计约 1 美分），
用来确认额度真的能扣、Agent SDK 能正常干活。
"""

from __future__ import annotations

import asyncio
import dataclasses
import os
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from i18n_lite import _t  # noqa: E402

try:
    import ledger  # noqa: E402
    from common import WORKSPACE as ROOT_WS  # noqa: E402
    from common import (CLAUDE_HOME, WORKSPACE_HELP, api_client, build_options,  # noqa: E402
                        is_workspace_error, load_settings, mask)
    MISSING = None
except ModuleNotFoundError as _e:
    # 2026-12-02 审查发现：依赖包没装全时（setup.bat 装到一半断网），以前开头这里就甩出英文报错，
    # 第 2 项“没装就双击 setup.bat”永远轮不到。先记下来，到第 2 项再说
    MISSING = _e.name

OK, BAD, WARN = _t("  [通过]"), _t("  [失败]"), _t("  [注意]")


def step(n: int, title: str) -> None:
    print(f"\n[{n}] {title}")


def main() -> int:
    os.system("")
    problems = 0
    print("=" * 60 + _t("\n 环境检查\n") + "=" * 60)

    step(1, "Python")
    v = sys.version_info
    if (3, 12) <= v[:2] < (3, 15):
        print(f"{OK} Python {v.major}.{v.minor}.{v.micro}（{sys.executable}）")
    else:
        print(_t('{0} 需要 Python 3.12–3.14（锁定的依赖包不支持别的版本），当前 {1}.{2}', BAD, v.major, v.minor))
        problems += 1

    step(2, _t("依赖包"))
    missing = 0
    for pkg in ("claude-agent-sdk", "anthropic", "python-dotenv"):
        try:
            print(f"{OK} {pkg} {version(pkg)}")
        except Exception:
            print(_t('{0} 没装 {1}，请双击 setup.bat', BAD, pkg))
            missing += 1
    if MISSING:
        print(_t('{0} 缺少 {1}（安装没有完成），请双击 setup.bat', BAD, MISSING))
        missing += 1
    if missing:
        print(_t("\n依赖包没装全，其余检查先跳过。双击 setup.bat 重新安装（要联网），装好后再运行一次。"))
        return 1

    step(3, _t("Claude 程序（SDK 自带）"))
    import claude_agent_sdk

    exe = Path(claude_agent_sdk.__file__).parent / "_bundled" / ("claude.exe" if os.name == "nt" else "claude")
    if exe.exists():
        env = {**os.environ, "CLAUDE_CONFIG_DIR": str(CLAUDE_HOME)}
        try:
            out = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=60, env=env)
            print(f"{OK} {out.stdout.strip() or out.stderr.strip()}")
        except Exception as e:
            print(_t('{0} 程序存在但运行失败：{1}', BAD, e))
            problems += 1
    else:
        print(_t('{0} 找不到 {1}，请双击 setup.bat 重新安装', BAD, exe))
        problems += 1
    # Git：自动存档 / 撤销靠它；Agent 的命令行（Bash）也靠 Git 自带的 Git Bash，没有就退回 PowerShell
    from common import GIT_BASH, HAS_GIT
    if HAS_GIT and GIT_BASH:
        print(_t('{0} Git 和 Git Bash（自动存档、撤销、Agent 的命令行）', OK))
    elif HAS_GIT:
        print(_t('{0} 有 Git 但没找到 Git Bash：Agent 改用 PowerShell 运行命令（每次请求多约 3000 token）', WARN))
    else:
        print(_t('{0} 没装 Git：不能自动存档和撤销，Agent 改用 PowerShell 运行命令。建议安装 Git for Windows：https://git-scm.com/download/win', WARN))

    step(4, "API key")
    s = load_settings()
    key = s["api_key"]
    if not key:
        # key 在图形界面里粘贴（README 安装第 3、4 步），不让人去手改 .env（2026-12-02 审查发现）
        print(_t('{0} 还没填 API key。双击 gui.bat 打开图形界面，在“设置”里粘贴 key、点“验证并保存”（第一次打开会自动弹出；怎么创建 key 见 README 安装第 3 步）。', BAD))
        print(_t("\n还差这一步，其余检查先跳过。"))
        return 1
    if not key.startswith("sk-ant-"):
        print(_t('{0} key 应该以 sk-ant- 开头，现在是 {1}。在图形界面的“设置”里重新粘贴一下。', BAD, mask(key)))
        return 1
    print(_t('{0} 已读取 {1}', OK, mask(key)))
    if s["workspace_id"]:
        print(_t('{0} 工作区 ID：{1}', OK, s['workspace_id']))

    step(5, _t("连接 API（免费）"))
    import anthropic

    client = api_client(s)
    try:
        ids = {m.id for m in client.models.list()}
    except anthropic.AuthenticationError:
        print(_t('{0} key 无效（401）。去 https://platform.claude.com/keys/api-keys 重新创建一个。', BAD))
        return 1
    except anthropic.APIConnectionError as e:
        print(_t('{0} 连不上 Anthropic 服务器：{1}。检查网络或代理。', BAD, e))
        return 1
    except anthropic.APIStatusError as e:
        print(f"{BAD} {WORKSPACE_HELP if is_workspace_error(str(e)) else _t('API 报错：') + str(e)[:300]}")
        return 1
    needed = {s["main_model"], s["fallback_model"], s["scout_model"], s["researcher_model"],
              s["worker_model"], s["batch_model"]}
    print(_t('{0} key 有效，账号可用 {1} 个模型', OK, len(ids)))
    for m in sorted(needed):
        # 模型在图形界面里选，不让人去手改 .env（2026-12-02 审查发现）
        print(f"{OK if m in ids else WARN} {m}{'' if m in ids else _t(' —— 账号里没有这个模型，在图形界面的 设置（帮手、批量处理等在 设置 → 更多设置）里换一个')}")
    print(f"  {ledger.cycle_summary()}")

    step(6, _t("附加工具（免费）"))
    problems_soft = check_extras()
    if problems_soft:
        print(_t('  有 {0} 项附加工具没装好（不影响基本对话），双击 setup.bat 可以补装。', problems_soft))

    step(7, _t("实际测试（可选，约 $0.01）"))
    try:
        ans = input(_t("  要发两条极小的测试请求，确认额度能扣、Agent 能干活吗？[y/N] ")).strip().lower()
    except EOFError:        # 没有键盘输入（比如被别的程序调用）：当作跳过，不要报错
        ans = ""
    if ans not in ("y", "yes", "是"):
        print(_t("  已跳过。"))
    else:
        problems += live_test(client, s)

    print("\n" + "=" * 60)
    if problems:
        print(_t(' 有 {0} 项没通过，按上面的提示处理后再运行一次。', problems))
    else:
        print(_t(" 全部就绪！双击 gui.bat 打开图形界面（命令行版是 cli/chat.bat）。"))
    print("=" * 60)
    return 1 if problems else 0


def check_extras() -> int:
    """检查 setup.bat 装的附加工具：只提示，不算失败。"""
    root = Path(__file__).resolve().parent.parent
    missing = 0
    for pkg in ("aiohttp", "markdown-it-py", "pygments", "pillow"):
        try:
            print(_t('{0} 界面用的 {1} {2}', OK, pkg, version(pkg)))
        except Exception:
            print(_t('{0} 没装 {1}（图形界面需要），双击 setup.bat', WARN, pkg))
            missing += 1
    tools_py = root / ".venv-tools" / "Scripts" / "python.exe"
    if tools_py.exists():
        r = subprocess.run([str(tools_py), "-c", "import pandas, openpyxl, docx, pptx, pypdf, matplotlib, ruff, pytest, yaml; print(pandas.__version__)"],
                           capture_output=True, text=True, timeout=120)
        if r.returncode == 0:
            print(_t('{0} Agent 用的 Python 库（表格、Word、PPT、PDF、画图，ruff、pytest）', OK))
        else:
            print(_t('{0} Agent 用的 Python 库不完整', WARN))
            missing += 1
    else:
        print(_t('{0} 没有 .venv-tools（Agent 处理表格、文档要用）', WARN))
        missing += 1
    dsoffice = root / ".tools-node" / "node_modules" / ".bin" / "dsoffice.cmd"
    print(_t('{0} dsoffice（Office 转 PDF / 图片）', OK) if dsoffice.exists() else _t('{0} 没有 dsoffice（需要 Node.js）', WARN))
    missing += 0 if dsoffice.exists() else 1
    node_bin = root / ".tools-node" / "node_modules" / ".bin"
    js = [n for n in ("tsc", "eslint", "prettier") if not (node_bin / f"{n}.cmd").exists()]
    print(_t('{0} 没有 {1}（写 JavaScript 用，需要 Node.js）', WARN, '、'.join(js)) if js else _t('{0} 写 JavaScript 用的 tsc、eslint、prettier', OK))
    missing += 1 if js else 0
    pw = root / ".tools-node" / "node_modules" / "@playwright" / "mcp" / "cli.js"
    chs = next((root / ".tools-browser").glob("chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe"), None)
    print(_t('{0} 浏览器工具（沙盒里也能用）', OK) if pw.exists() and chs else _t('{0} 浏览器工具没装全（安全沙盒里就没有浏览器）', WARN))
    missing += 0 if pw.exists() and chs else 1
    cli = [n for n, exe in (("pandoc", "pandoc.exe"), ("ripgrep", "rg.exe"))
           if not next((root / ".tools-bin" / n).rglob(exe), None)]
    print(_t('{0} 没有 {1}（命令行小工具）', WARN, '、'.join(cli)) if cli else _t('{0} 命令行小工具 pandoc、rg', OK))
    missing += 1 if cli else 0
    skills = root / "workspace" / ".claude" / "skills"
    n = len([p for p in skills.glob("*/SKILL.md")]) if skills.exists() else 0
    print(_t('{0} 技能包 {1} 个', OK if n else WARN, n) + ("" if n else _t("（Word / Excel / PPT / PDF 技能）")))
    missing += 0 if n else 1
    return missing


def live_test(client, s: dict) -> int:
    import anthropic

    # 6a. 直接调 API（Haiku 5.5，最便宜）
    try:
        r = client.messages.create(
            model="claude-haiku-5-5", max_tokens=200, output_config={"effort": "low"},
            messages=[{"role": "user", "content": "只回复两个字：收到"}],
        )
        text = next((b.text for b in r.content if b.type == "text"), "").strip()
        cost = (r.usage.input_tokens * 0.10 + r.usage.output_tokens * 0.50) / 1e6
        ledger.record("check", "api-test", cost, {"input": r.usage.input_tokens, "output": r.usage.output_tokens},
                      "claude-haiku-5-5")
        print(_t('{0} API 回复：{1}（约 ${2:.5f}）', OK, text, cost))
    except anthropic.APIStatusError as e:
        msg = str(e)
        if "credit balance" in msg.lower():
            print(_t('{0} 额度不足。去 https://platform.claude.com/settings/billing 看 Promotional credits 是否到账，以及 key 是不是在绑定额度的那个组织里创建的。', BAD))
        elif is_workspace_error(msg):
            print(f"{BAD} {WORKSPACE_HELP}")
        else:
            print(_t('{0} API 报错：{1}', BAD, msg[:300]))
        return 1

    # 6b. 跑一次 Agent SDK（同样用 Haiku，不带工具）
    from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock, query

    opts = dataclasses.replace(
        build_options(s), model="claude-haiku-5-5", fallback_model=None, effort="low",
        tools=[], allowed_tools=[], agents=None, max_turns=1, max_budget_usd=0.2,
        system_prompt="You are a test. Reply briefly.",
    )

    async def run() -> int:
        reply = ""
        async for m in query(prompt="只回复：Agent 正常", options=opts):
            if isinstance(m, AssistantMessage):
                reply += "".join(b.text for b in m.content if isinstance(b, TextBlock))
            elif isinstance(m, ResultMessage):
                cost = m.total_cost_usd or 0
                ledger.record("check", m.session_id or "", cost, ledger.sum_model_usage(m.model_usage),
                              "claude-haiku-5-5")
                if m.is_error:
                    err = " ".join(m.errors or []) + " " + (m.result or "")
                    print(f"{BAD} {WORKSPACE_HELP if is_workspace_error(err) else _t('Agent SDK 报错：') + (err.strip() or m.subtype)}")
                    return 1
                print(_t('{0} Agent SDK 回复：{1}（约 ${2:.5f}）', OK, reply.strip(), cost))
                try:  # 测试对话不显示在图形界面的历史列表里
                    from claude_agent_sdk import tag_session
                    os.environ.setdefault("CLAUDE_CONFIG_DIR", str(CLAUDE_HOME))
                    tag_session(m.session_id, "__hidden", str(ROOT_WS))
                except Exception:  # noqa: BLE001
                    pass
        return 0

    try:
        return asyncio.run(run())
    except Exception as e:
        print(_t('{0} Agent SDK 启动失败：{1}', BAD, e))
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(1)
