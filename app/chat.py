"""和 Agent 对话。双击 chat.bat 启动，输入 /help 查看命令。

也可以一次性执行一个任务后退出：  chat.bat 帮我把 output 里的表格汇总一下
"""

from __future__ import annotations

import asyncio
import datetime as dt
import dataclasses
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from i18n_lite import _t  # 只用自带库：依赖包没装好时也要能提示

try:
    import keyproxy  # noqa: E402
    import ledger  # noqa: E402
    import sandbox  # noqa: E402
    import snapshots  # noqa: E402
    from common import (CLAUDE_HOME, LOGS, PRICES, WORKSPACE, api_error_help, build_options, check_docs,  # noqa: E402
                        command_policy, load_settings, model_price, read_spend_caps, require_api_key)

    from claude_agent_sdk import (  # noqa: E402
        AssistantMessage,
        ClaudeSDKClient,
        CLINotFoundError,
        PermissionResultAllow,
        PermissionResultDeny,
        ProcessError,
        ResultError,
        ResultMessage,
        SystemMessage,
        TextBlock,
        ToolUseBlock,
    )
except ModuleNotFoundError as _e:
    # 2026-12-02 审查发现：setup.bat 装依赖包时断网、被杀毒软件拦了，包没装全，以前这里直接甩出一大段英文报错
    if __name__ != "__main__":
        raise
    print(_t('[缺少依赖包 {0}] 上次安装没有完成。请双击 setup.bat 重新安装（要联网），装好后再运行。', _e.name))
    sys.exit(1)

LAST_SESSION = CLAUDE_HOME / "last_session.txt"
STDERR_LOG = LOGS / "cli-stderr.log"
HANDOFF_FILE = "PROGRESS.md"
CONTEXT_NUDGE_TOKENS = 120_000
from common import LATEST_MODEL as MODEL_ALIASES  # noqa: E402  （/model opus = 现在最新的 Opus）

NO_COLOR = bool(os.environ.get("NO_COLOR"))
GRAY, CYAN, YELLOW, RED, RESET = ("", "", "", "", "") if NO_COLOR else (
    "\033[90m", "\033[96m", "\033[93m", "\033[91m", "\033[0m")

HELP = _t('\n命令（在“你>”后面输入）：\n  /help          显示这份说明\n  /new           开始新对话（清空记忆。最省钱的习惯：一件事一个对话）\n  /handoff       让 agent 把进度写进 {0}，再开新对话接着干（长任务省钱）\n  /resume        接着上一次关掉的对话继续\n  /model 名字    换主模型：opus / sonnet / haiku（只影响当前对话）\n  /cost          查看花费\n  /context       查看当前对话占用了多少上下文\n  /undo          撤销 agent 最近一轮对文件的改动\n  /history       查看自动存档记录\n  /paste         粘贴多行文字（粘完后单独一行输入 /end）\n  /exit          退出\n  Ctrl+C         马上停下，但会退出整个程序（命令行版没法只停这一轮）；下次双击 resume.bat 接着这个对话\n小技巧：把文件放进 workspace 文件夹，然后直接说“帮我看看 xxx.xlsx”。\n', HANDOFF_FILE).rstrip()

HANDOFF_PROMPT = f"""请把当前任务的进度写进 {HANDOFF_FILE}（覆盖旧内容，60 行以内），用这五个标题：
## 目标
## 用户的要求和偏好
## 已经发现的重要信息
## 已完成 / 还没完成
## 相关文件
只写接手的人需要知道的内容。写完只回复“已写好”。"""

HANDOFF_RESUME = f"接着之前的任务继续。先读 {HANDOFF_FILE}，用三句话总结目前进度和你建议的下一步，等我确认再动手。"


USAGE = _t("""用法：
  chat.bat                 开始对话（输入 /help 看命令）
  chat.bat 要做的事        做完这一件事就退出
  resume.bat               接着上一次的对话
  chat.bat --resume 要做的事  在上一次的对话里做完这件事就退出""")


class SessionState:
    def __init__(self) -> None:
        self.session_id: str | None = None
        self.cost_seen = 0.0          # SDK 报告的本会话累计花费
        self.model_prev: dict = {}    # SDK 报告的按模型累计用量（用来算每轮增量）
        self.turn = 0
        self.allow_all_commands = False
        self.nudged = False
        self.given = None             # 连接时交给 Claude 程序的额度、当时它报的累计、那天的日期
        self.seen0 = 0.0
        self.day = ""
        self.model: str | None = None  # /model 换过的主模型（重连时接着用）


class Reconnect(Exception):
    """额度变了（过了午夜、别处又花了钱）：重新连接拿新的额度，接着同一个对话再发这句话"""


STATE = SessionState()
S: dict = {}


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

async def ask(prompt: str) -> str:
    return (await asyncio.to_thread(input, prompt)).strip()


def short(v, n: int = 160) -> str:
    s = " ".join(str(v).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def rel(path) -> str:
    if not path:
        return "?"
    try:
        return str(Path(path).resolve().relative_to(WORKSPACE.resolve()))
    except ValueError:
        return str(path)


def log_stderr(line: str) -> None:
    with STDERR_LOG.open("a", encoding="utf-8") as f:
        f.write(line.rstrip() + "\n")


# ---------------------------------------------------------------------------
# 权限：运行命令前问你
# ---------------------------------------------------------------------------

async def answer_questions(input_data: dict) -> PermissionResultAllow:
    """Agent 主动提问（选择题）时，在终端里显示选项并收集回答。"""
    answers = {}
    for q in input_data.get("questions", []):
        print(f"\n{YELLOW}  ? {q.get('question', '')}{RESET}")
        options = q.get("options", [])
        for i, opt in enumerate(options, 1):
            print(f"    {i}. {opt.get('label', '')}  {GRAY}{opt.get('description', '')}{RESET}")
        tip = _t("输入编号（多选用逗号隔开），或直接打字回答") if q.get("multiSelect") else _t("输入编号，或直接打字回答")
        reply = await ask(f"    {tip}> ")
        try:
            idx = [int(x.strip()) - 1 for x in reply.replace("，", ",").split(",")]
            labels = [options[i]["label"] for i in idx if 0 <= i < len(options)]
            answers[q.get("question", "")] = ", ".join(labels) if labels else reply
        except ValueError:
            answers[q.get("question", "")] = reply
    return PermissionResultAllow(updated_input={"questions": input_data.get("questions", []), "answers": answers})


async def can_use_tool(tool_name: str, input_data: dict, context):
    if tool_name == "AskUserQuestion":
        return await answer_questions(input_data)
    # “全部放行”下 Claude 程序偶尔还会来问（见 gui.can_use_tool）：危险命令已经被钩子拦下，这里直接放行
    if S.get("approval_mode") == "bypass" and tool_name != "ExitPlanMode":
        return PermissionResultAllow(updated_input=input_data)

    is_cmd = tool_name in ("Bash", "PowerShell")
    if is_cmd and (STATE.allow_all_commands or command_policy(input_data.get("command", ""))[0] == "allow"):
        return PermissionResultAllow(updated_input=input_data)

    print()
    if is_cmd:
        print(_t('{0}  ┌ Agent 想运行一条命令{1}', YELLOW, RESET))
        if input_data.get("description"):
            print(_t('  │ 用途：{0}', input_data['description']))
        print(_t('  │ 命令：{0}', input_data.get('command', '')))
        hint = _t("y=允许   a=这次对话的命令都允许   n=拒绝（可在 n 后空格写原因）")
    else:
        target = input_data.get("file_path") or input_data.get("url") or input_data.get("path") or short(input_data, 200)
        print(_t('{0}  ┌ Agent 想使用 {1}{2}', YELLOW, tool_name, RESET))
        print(_t('  │ 对象：{0}', target))
        hint = _t("y=允许   n=拒绝（可在 n 后空格写原因）")
    ans = await ask(_t('  └ {0}\n    你的选择> ', hint))

    first, _, rest = ans.partition(" ")
    f = first.lower()
    if f in ("y", "yes", "ok", "是", "好", "允许"):
        return PermissionResultAllow(updated_input=input_data)
    if f == "a" and is_cmd:
        STATE.allow_all_commands = True
        print(_t('{0}  （这次对话后面的命令不再询问，/new 后恢复询问）{1}', GRAY, RESET))
        return PermissionResultAllow(updated_input=input_data)
    reason = rest.strip() if f in ("n", "no", "不", "否", "拒绝") else ans
    return PermissionResultDeny(
        message="用户拒绝了这个操作。" + (f"用户的话：{reason}" if reason else "请换一种不需要它的方法，或者先问用户。")
    )


# ---------------------------------------------------------------------------
# 显示 agent 的输出
# ---------------------------------------------------------------------------

def describe_tool(b: ToolUseBlock) -> str | None:
    n, i = b.name, (b.input or {})
    if n == "Agent":
        kind = i.get("subagent_type", "?")
        who = {"checker": _t("核对员"), "deep_checker": _t("深度核对员")}.get(kind, _t('帮手「{0}」', kind))
        return _t('交给{0}：{1}', who, short(i.get('description', ''), 80))
    if n == "Read":
        return _t('读取 {0}', rel(i.get('file_path')))
    if n == "Write":
        return _t('写入 {0}', rel(i.get('file_path')))
    if n == "Edit":
        return _t('修改 {0}', rel(i.get('file_path')))
    if n == "Glob":
        return _t('找文件 {0}', i.get('pattern', ''))
    if n == "Grep":
        return _t('搜索内容 “{0}”', short(i.get('pattern', ''), 60))
    if n == "WebSearch":
        return _t('上网搜索：{0}', short(i.get('query', ''), 80))
    if n == "WebFetch":
        return _t('打开网页：{0}', short(i.get('url', ''), 100))
    if n in ("Bash", "PowerShell"):
        return _t('运行命令：{0}', short(i.get('command', ''), 120))
    if n == "Skill":
        return _t('使用技能：{0}', i.get('skill') or i.get('command') or '')
    if n.startswith("mcp__browser__"):
        return _t('浏览器：{0}', n.removeprefix('mcp__browser__'))
    if n.startswith("mcp__context7__"):
        return _t('查编程文档：{0}', short(i.get('libraryName') or i.get('query') or i.get('libraryId') or '', 60))
    if n == "ExitPlanMode":
        return _t("提交方案，等你批准")
    if n.startswith("Task") or n in ("AskUserQuestion", "ToolSearch"):
        return None
    return n


def remember_session() -> None:
    """把当前对话记进 last_session.txt（resume.bat、/resume 接着它）。"""
    if STATE.session_id:
        try:
            LAST_SESSION.write_text(STATE.session_id, encoding="utf-8")
        except OSError:      # 写不进去也要接着记账（以前抛错，这一轮的花费没记上）
            pass


def show(msg) -> None:
    if isinstance(msg, SystemMessage):
        if msg.subtype == "init":
            STATE.session_id = (msg.data or {}).get("session_id") or STATE.session_id
            # 一开始就记下这个对话（2026-12-11 定时审查发现）：以前要等第一轮做完才写，新对话第一轮中途按 Ctrl+C
            # 或 Claude 程序崩溃时，resume.bat 接到的是上一个对话
            remember_session()
        return
    if isinstance(msg, AssistantMessage):
        nested = msg.parent_tool_use_id is not None   # 帮手（子 agent）发出的消息
        if msg.error and not nested:
            return      # Claude 程序自己生成的英文报错：这一轮结束时会用中文说明
        for b in msg.content:
            if isinstance(b, TextBlock) and b.text.strip() and not nested:
                print(f"\n{CYAN}Claude：{RESET}{b.text.strip()}")
            elif isinstance(b, ToolUseBlock):
                d = describe_tool(b)
                if d:
                    print(f"{GRAY}  {'   ↳ ' if nested else '· '}{d}{RESET}")


def explain_error(msg: ResultMessage) -> None:
    text = " ".join(msg.errors or []) + " " + (msg.result or "")
    if msg.subtype == "error_max_budget_usd" and (hit := ledger.spend_cap_hit(S)):   # 是每月 / 每日上限到了
        print(_t('{0}[{1}]{2} 自动停下了。', RED, hit[1], RESET) + ledger.cap_tail(
            hit, _t("可以在图形界面的 设置 → 花费上限 里调高每月上限，或者等下个月额度到账。"),
            _t("明天会自动恢复；着急的话在图形界面的 设置 → 花费上限 里调高每日上限。")))
    elif msg.subtype == "error_max_budget_usd":
        # 上限用 :g 显示：界面里能填 $0.5、$2.5 这样的小数，以前 :.0f 显示成 “$0”“$2”（2026-12-02 审查发现）
        print(_t('{0}[到达单次对话花费上限 ${1:g}]{2} 输入 /new 开新对话，或在图形界面的 设置 → 花费上限 里调高单个对话上限。', RED, S['budget'], RESET))
    elif known := api_error_help(text, msg.api_error_status):
        hint, action = known
        if action == "settings":
            hint += _t("（在图形界面的“设置”里改，命令行版也会用同样的设置）")
        elif action == "new":
            hint += _t("（命令行版：输入 /new 开新对话）")
        print(_t('{0}[出错了]{1} {2}', RED, RESET, hint))
    else:
        print(_t('{0}[出错了]{1} {2}\n  详细日志：{3}', RED, RESET, short(text, 300) or msg.subtype, STDERR_LOG))


def on_result(msg: ResultMessage, prompt: str, started: float) -> None:
    total = msg.total_cost_usd or 0.0
    if not total and STATE.cost_seen > 0:     # 结果里没带累计花费：这一轮按 0 算，累计数不动（以前下一轮把整个累计又记一遍）
        total = STATE.cost_seen
    delta = total - STATE.cost_seen if total >= STATE.cost_seen else total
    STATE.cost_seen = total
    STATE.session_id = msg.session_id or STATE.session_id
    remember_session()

    deltas = ledger.model_deltas(STATE.model_prev, msg.model_usage)
    turn_usage = ledger.sum_deltas(deltas)
    ledger.record_models("chat", STATE.session_id or "", deltas, fallback_cost=delta)

    STATE.turn += 1
    changed = snapshots.snapshot_agent_turn(STATE.turn, prompt)

    parts = [_t('本轮 ${0:.4f}', delta), _t('本次对话 ${0:.3f}（上限 ${1:g}）', total, S['budget'])]
    hit = ledger.cache_hit_rate(turn_usage)
    if hit is not None:
        parts.append(_t('缓存命中 {0:.0%}', hit))
    parts.append(_t('{0:.0f} 秒', time.time() - started))
    if changed:
        parts.append(_t("文件已存档，可 /undo"))
    print(f"{GRAY}  ── {' ｜ '.join(parts)} ──{RESET}")

    if msg.is_error or msg.subtype != "success":
        explain_error(msg)


async def maybe_nudge(client: ClaudeSDKClient) -> None:
    """对话太长时提醒开新对话：上下文越长，每一轮都越贵。"""
    if STATE.nudged:
        return
    try:
        cu = await asyncio.wait_for(client.get_context_usage(), timeout=10)
    except Exception:
        return
    tokens = int(cu.get("totalTokens", 0) or 0)
    if tokens > CONTEXT_NUDGE_TOKENS:
        STATE.nudged = True
        print(_t('{0}  [省钱提示] 这个对话已经占用约 {1}K token 的上下文。每次请求都要重读一遍：缓存只是打折（约 5% 价），内容越长折后也越贵。\n  同一件事接着做没关系；换一件事时，输入 /handoff 交接后开新对话，或直接 /new。{2}', YELLOW, tokens // 1000, RESET))


# ---------------------------------------------------------------------------
# 对话主循环
# ---------------------------------------------------------------------------

def budget_left() -> float:
    left = [S["budget"] - STATE.cost_seen, S["monthly_cap"] - ledger.spent_this_cycle()]
    if S.get("daily_cap"):
        left.append(S["daily_cap"] - ledger.spent_today())
    # 和连接时交出去的额度一样至少 $0.05（图形界面的 cli_budget_left 也是）。2026-12-02 审查发现：以前这里没有下限，
    # 只剩一两美分时“真剩的”永远比“交出去的 $0.05”少，每句话刚连上就要求重连，无限循环，一句也发不出去
    return max(0.05, min(left))


async def run_turn(client: ClaudeSDKClient, text: str) -> bool:
    """发一句话。这一轮正常做完（拿到成功的结果）返回 True；被上限拦下没发、或者这一轮出错停下返回 False。"""
    # 花费上限每句话前重新读：在图形界面里调低了，开着的命令行窗口以前一直按启动时的上限发（2026-12-03 /audit 审旧版时实测）
    try:
        S.update(read_spend_caps())
    except Exception:  # noqa: BLE001   设置文件正被改写、读不了：这句话还按原来的上限
        pass
    hit = ledger.spend_cap_hit(S)      # 每月、每日花费上限（和图形界面同一套设置）
    if hit:
        print(_t('{0}{1}，这句话没有发出去。', RED, hit[1])
              + ledger.cap_tail(hit, _t("可以在图形界面的 设置 → 花费上限 里调高每月上限，或者等下个月额度到账。"),
                                _t("明天会自动恢复；着急的话在图形界面的 设置 → 花费上限 里调高每日上限。")) + RESET)
        return False
    if STATE.cost_seen >= S["budget"] - 0.005 and text != HANDOFF_PROMPT:
        # 和图形界面一样：到了这个对话的上限就不发（以前照样发，每句话都要多花一次请求才被挡下）
        print(_t('{0}这个对话已经花到上限 ${1:g}，这句话没有发出去。输入 /handoff 交接给新对话接着做，或者 /new 开新对话；也可以在图形界面的 设置 → 花费上限 里调高单个对话上限。{2}', RED, S['budget'], RESET))
        return False
    # 调高也要重连（2026-12-11 定时审查发现）：以前只在“真剩的比交出去的少”时重连，在图形界面调高或取消上限后，
    # 开着的命令行窗口还按旧额度发，Claude 程序又在旧额度处停下，提示却按新上限说“到了上限”
    if STATE.given is not None and (STATE.day != dt.date.today().isoformat()
                                    or abs(budget_left() - (STATE.given - (STATE.cost_seen - STATE.seen0))) > 0.02):
        raise Reconnect(text)          # Claude 程序手里的额度和真剩的对不上（或过了午夜）：重新连接拿新的
    snapshots.snapshot_user_changes()
    started = time.time()
    ok = False
    await client.query(text)
    async for msg in client.receive_response():
        if isinstance(msg, ResultMessage):
            on_result(msg, text, started)
            ok = not msg.is_error and msg.subtype == "success"
        else:
            show(msg)
    await maybe_nudge(client)
    return ok


async def handoff(client: ClaudeSDKClient) -> tuple[str, str | None] | None:
    """交接：这一轮正常做完（进度写进了 PROGRESS.md）才开新对话，和图形界面一样。
    2026-12-02 审查发现：以前不管写没写成都开新对话——到了花费上限、交接这一轮被停下时，新对话照样去读
    PROGRESS.md，读到的可能是以前别的任务留下的旧进度，照着它接错活、白花钱"""
    if await run_turn(client, HANDOFF_PROMPT):
        return ("handoff", None)
    print(_t('{0}  交接没完成（{1} 可能没写好），还留在原来的对话里。{2}', YELLOW, HANDOFF_FILE, RESET))
    return None


def report_error(e: Exception) -> None:
    known = api_error_help(str(e))
    print(_t('{0}[出错了]{1} {2}', RED, RESET, known[0] if known else short(e, 300)))


async def guarded(coro):
    """跑一轮。这一轮出的错（额度、网络、key 这类）用中文说明后返回 None，不退出程序；
    要重新连接、找不到 Claude 程序、Claude 程序本身起不来，照样往外抛"""
    try:
        return await coro
    except Reconnect:
        raise
    except ResultError as e:             # 这一轮出错了（比如额度、网络），提示后继续
        report_error(e)
    except (CLINotFoundError, ProcessError):
        raise
    except Exception as e:  # noqa: BLE001  网络断开、认证失败等：提示后继续，不退出程序
        report_error(e)
    return None


async def read_paste() -> str:
    print(_t('{0}  粘贴内容，完成后单独一行输入 /end{1}', GRAY, RESET))
    lines = []
    while True:
        line = await asyncio.to_thread(input)
        if line.strip() == "/end":
            break
        lines.append(line)
    return "\n".join(lines).strip()


async def run_session(resume: str | None = None, first_prompt: str | None = None,
                      one_shot: bool = False, model: str | None = None) -> tuple[str, str | None]:
    """跑一个会话。返回下一步动作：("exit"|"new"|"resume"|"handoff"|"reconnect", 参数)。
    model：重新连接时接着用 /model 换过的主模型（不传就按设置里的默认模型）。"""
    global STATE
    STATE = SessionState()
    if resume:
        # 接着旧对话：Claude 程序会从记录里恢复这个对话的累计花费，报告的累计数从那里接着加。以它为起点，
        # 不然第一轮会把之前的花费再记一遍
        base = ledger.restored_cost(resume)
        if base:
            STATE.cost_seen = base[0]
            ledger.model_deltas(STATE.model_prev, base[1])
            missing = ledger.backfill_missing("chat", resume, base[0], S.get("main_model", ""),
                                             float(S.get("budget") or 0))   # 最多按单个对话的上限补（2026-12-13 定时审查发现）
            if missing:      # 上次按 Ctrl+C 停下的那一轮没记上：补上（每月、每日上限才算得准）
                print(_t('{0}  补记了上次中断那一轮没记上的 ${1:.4f}。{2}', GRAY, missing, RESET))
        STATE.session_id = resume
    check_docs(S)
    options = build_options(S, can_use_tool=can_use_tool, resume=resume, stderr=log_stderr)
    if model:
        # 2026-12-02 审查发现：以前重连（过了午夜、别处又花了钱）时按设置里的默认模型重建，/model 换成 Haiku 的
        # 悄悄换回 Opus（贵 40 倍）。
        options = dataclasses.replace(options, model=model)
        STATE.model = model
    # 备用模型和主模型一样时 Claude 程序不接受，去掉（图形界面也这样做）。2026-12-11 定时审查发现：以前只在换过模型时去掉，
    # 设置里默认模型改成 Sonnet、备用模型也是 Sonnet 时，命令行一开始就按原样传进去
    if options.fallback_model == options.model:
        options = dataclasses.replace(options, fallback_model=None)
    # 交给 Claude 程序的上限：这个对话（接着旧对话时扣掉之前已经花的）、这个月、今天剩下的额度里最少的那个
    spent_conv = max(ledger.session_cost(resume), STATE.cost_seen) if resume else 0.0
    left = [S["budget"] - spent_conv, S["monthly_cap"] - ledger.spent_this_cycle()]
    if S.get("daily_cap"):
        left.append(S["daily_cap"] - ledger.spent_today())
    STATE.given, STATE.seen0, STATE.day = max(0.05, min(left)), STATE.cost_seen, dt.date.today().isoformat()
    options = dataclasses.replace(options, max_budget_usd=STATE.given)

    async with ClaudeSDKClient(options=options) as client:
        pid = getattr(getattr(getattr(client, "_transport", None), "_process", None), "pid", None)
        if options.cli_path and keyproxy.ACTIVE is not None:
            # 本机 key 转发只认这个 Claude 程序的连接（和图形界面一样）
            keyproxy.ACTIVE.allow(pid)
        if options.cli_path:
            # 和图形界面一样放进“作业”：Agent 启动的程序跟着结束（重新连接时结束上一个的，退出时 Windows 自动结束），读不了剪贴板
            sandbox.release(AGENT_JOB[0])
            try:
                AGENT_JOB[0] = sandbox.contain(pid)
            except OSError:
                AGENT_JOB[0] = None
        if resume:
            print(_t('{0}  已接上次的对话。{1}', GRAY, RESET))
        if first_prompt:
            # 第一句（一次性任务、交接后的第一句、重连后补发的那句）和打字输入的一样处理出错。2026-12-02 审查发现：
            # 以前这里只接住了 Reconnect，额度不足、断网这些错误一路冒到 main()，提示成“Agent 进程出错，去跑 check.bat”
            # 或者一大段英文，程序直接退出。交接那句碰上重连，重连后接着把交接做完
            try:
                action = await guarded(handoff(client) if first_prompt == HANDOFF_PROMPT
                                       else run_turn(client, first_prompt))
            except Reconnect as r:
                return ("reconnect", r.args[0])
            if isinstance(action, tuple):
                return action
        if one_shot:
            return ("exit", None)

        while True:
            text = await ask(_t('\n{0}你>{1} ', YELLOW, RESET))
            if not text:
                continue
            try:
                action = await guarded(handle_input(client, text))
            except Reconnect as r:
                return ("reconnect", r.args[0])
            if action:
                return action


async def handle_input(client: ClaudeSDKClient, text: str) -> tuple[str, str | None] | None:
    """处理一行输入。返回会话动作（退出 / 新对话等），普通情况返回 None。"""
    if not text.startswith("/"):
        if text.lower() in ("exit", "quit", "退出"):
            return ("exit", None)
        await run_turn(client, text)
        return None

    cmd, _, arg = text.partition(" ")
    cmd, arg = cmd.lower(), arg.strip()
    if cmd in ("/exit", "/quit"):
        return ("exit", None)
    if cmd == "/new":
        return ("new", None)
    if cmd == "/resume":
        return ("resume", None)
    if cmd == "/handoff":
        return await handoff(client)

    if cmd == "/help":
        print(HELP)
    elif cmd == "/model":
        if not arg:
            print(_t("用法：/model opus 或 /model sonnet 或 /model haiku"))
        else:
            model = MODEL_ALIASES.get(arg.lower(), arg)
            price = model_price(model)
            if not price:
                # 2026-12-02 审查发现：以前随便输入什么都直接换，打错名字要到下一轮才报错
                print(_t('不认识 {0}，没有换（是不是拼错了？）。可以输入 opus / sonnet / haiku，或者完整的模型名：{1}', model, ' / '.join(PRICES)))
            else:
                await client.set_model(model)
                STATE.model = model
                base = model_price(S.get("main_model"))
                dearer = _t('，是默认的 {0} 的 {1:g} 倍', S['main_model'], price[0] / base[0]) if base and price[0] > base[0] else ""
                print(_t('{0}  主模型已换成 {1}（每百万 token 输入 ${2:g}、输出 ${3:g}{4}；只影响当前对话）{5}', GRAY, model, price[0], price[1], dearer, RESET))
    elif cmd == "/cost":
        print(_t('  本次对话：${0:.4f}（上限 ${1:g}）', STATE.cost_seen, S['budget']))
        print(f"  {ledger.cycle_summary()}")
        print(_t("  实际账单：https://platform.claude.com/spending/cost"))
    elif cmd == "/context":
        cu = await client.get_context_usage()
        point = cu.get("autoCompactThreshold") or S["compact_at"]
        print(_t('  当前上下文约 {0}K token（到 {1}K 左右会自动压缩）', int(cu.get('totalTokens', 0)) // 1000, int(point) // 1000))
        for c in cu.get("categories", [])[:8]:
            print(f"    {c.get('name')}: {int(c.get('tokens', 0)) // 1000}K")
    elif cmd == "/undo":
        print("  " + snapshots.undo_last_agent_turn())
    elif cmd == "/history":
        print(snapshots.history())
    elif cmd == "/paste":
        pasted = await read_paste()
        if pasted:
            await run_turn(client, pasted)
    else:
        print(_t("不认识这个命令，输入 /help 查看全部命令。"))
    return None


def banner() -> None:
    line = "=" * 64
    print(line)
    print(_t(" Claude Agent —— 用 API 额度运行，不占 Ultra 订阅"))
    print(_t(' 主模型 {0}（effort {1}）｜帮手 scout / researcher / worker', S['main_model'], S['main_effort']))
    print(_t(' 工作文件夹 {0}', WORKSPACE))
    print(_t(' 单次对话上限 ${0:g}｜命令审批：{1}｜浏览器工具：{2}', S['budget'], _t('全部放行') if S['approval_mode'] == 'bypass' else _t('智能判断'), _t('开') if S['browser'] else _t('关')))
    print(f" {ledger.cycle_summary()}")
    print(_t(" 输入 /help 查看命令，直接打字开始。"))
    print(line)


AGENT_JOB = [None]      # 沙盒里的 Claude 程序所在的“作业”（sandbox.contain）


async def start_sandbox():
    """Windows 安全沙盒（和图形界面同一套，见 sandbox.py）：打标记、开本机 key 转发。
    返回 key 转发；沙盒关着（或这台电脑用不了）返回 None；开着却没准备好返回 False：不启动（以前照原来的方式跑，只提示一句）。"""
    if not (sandbox.supported() and S.get("sandbox", True)):
        return None
    from common import ENV_FILE, HOME_WS, PRIVATE, SANDBOX_APP_DATA, SANDBOX_USER_SECRETS
    st = await asyncio.to_thread(sandbox.prepare, root=Path(__file__).resolve().parent.parent, home=CLAUDE_HOME,
                                 workspaces=sorted({WORKSPACE.resolve(), HOME_WS.resolve()}, key=str),
                                 secrets=[ENV_FILE, PRIVATE],
                                 user_secrets=SANDBOX_USER_SECRETS, app_data=SANDBOX_APP_DATA,
                                 app_data_on=S.get("protect_app_data", True), log=lambda m: None)
    if not st.get("ok"):
        print(_t('{0}  {1}。为了安全，这次没有启动 Agent：不进沙盒的话，它跑的命令有可能读到你的 API key。{2}', RED, st.get('problem') or _t('安全沙盒没准备好'), RESET))
        print(_t("  可以重启再试；要先用起来，打开图形界面（gui.bat），在 设置 → 更多设置 里把“Windows 安全沙盒”关掉，再运行这里。"))
        return False
    return await keyproxy.KeyProxy(lambda: S["api_key"], log=lambda m: None).start()


async def main_async(argv: list[str]) -> None:
    resume, first, one_shot, model = None, None, False, None
    proxy = await start_sandbox()
    if proxy is False:
        sys.exit(1)
    try:
        await run_main(argv, resume, first, one_shot, model)
    finally:
        if proxy is not None:
            await proxy.stop()


async def run_main(argv, resume, first, one_shot, model) -> None:
    if argv and argv[0] == "--resume":
        resume = LAST_SESSION.read_text(encoding="utf-8").strip() if LAST_SESSION.exists() else None
        if not resume:
            print(_t("  没有找到上一次的对话，开始新对话。"))
        if argv[1:]:
            # chat.bat --resume 帮我…：在上次的对话里做完这件事就退出（2026-12-02 审查发现：以前后面的话被丢掉）
            first, one_shot = " ".join(argv[1:]), True
    elif argv:
        first, one_shot = " ".join(argv), True

    while True:
        action, arg = await run_session(resume=resume, first_prompt=first, one_shot=one_shot, model=model)
        was_one_shot = one_shot
        resume, first, one_shot, model = None, None, False, None
        if action == "exit":
            break
        if action == "reconnect":       # 额度变了：接着同一个对话、同一个模型，用新的额度把这句话再发一次
            print(_t('{0}  额度变了（过了午夜，或者别处又花了钱），重新连接一下，接着这个对话。{1}', GRAY, RESET))
            resume, first, one_shot, model = STATE.session_id, arg, was_one_shot, STATE.model
            continue
        if action == "new":
            print(_t('{0}  ── 新对话 ──{1}', GRAY, RESET))
        elif action == "resume":
            if LAST_SESSION.exists():
                resume = LAST_SESSION.read_text(encoding="utf-8").strip()
            else:
                print(_t("  没有找到上一次的对话，开始新对话。"))
        elif action == "handoff":
            print(_t('{0}  ── 已交接，新对话读取 {1} 继续 ──{2}', GRAY, HANDOFF_FILE, RESET))
            first = HANDOFF_RESUME
            # 交接是接着做同一件事：用 /model 换过的模型照样带过去（以前悄悄换回默认，和界面版不一样，2026-12-05 审查发现）
            model = STATE.model

    print(_t('\n{0}\n再见！下次输入 /resume 可以接着这次的对话。', ledger.cycle_summary()))


def main() -> None:
    global S
    os.system("")  # 让 Windows 终端显示颜色
    if sys.argv[1:] in (["--help"], ["-h"], ["/?"]):
        # 以前 chat.bat --help 被当成一句话发给模型，白花一次钱（2026-12-11 定时审查发现）
        print(USAGE)
        return
    S = load_settings()
    require_api_key(S)
    snapshots.ensure_repo()
    banner()
    try:
        asyncio.run(main_async(sys.argv[1:]))
    except KeyboardInterrupt:
        print(_t('\n已中断。{0}{1}', backfill_note(), ledger.cycle_summary()))
    except CLINotFoundError:
        print(_t('{0}[找不到 Claude 程序]{1} 请双击 setup.bat 重新安装。', RED, RESET))
        sys.exit(1)
    except ProcessError as e:
        # Claude 程序崩溃也补记这一轮（2026-12-11 定时审查发现：以前只有 Ctrl+C 补记，崩溃那一轮的钱不进账本）
        print(_t('{0}[Agent 进程出错]{1} {2}\n  详细日志：{3}\n  可以先双击 check.bat 检查环境。', RED, RESET, e, STDERR_LOG)
              + (f"\n  {note}" if (note := backfill_note()) else ""))
        sys.exit(1)


def backfill_note() -> str:
    """这一轮的结算没等到（按了 Ctrl+C、Claude 程序崩溃）：对话记录里有 Claude 程序记的累计花费就当场补上，返回一句说明。
    以前要等下次 /resume 接着这个对话才补，不再接着就永远少记（2026-12-03 /audit 审旧版时提出）"""
    try:
        sid = STATE.session_id
        base = ledger.restored_cost(sid) if sid else None
        missing = ledger.backfill_missing("chat", sid, base[0], S.get("main_model", ""),
                                          float(S.get("budget") or 0)) if base else 0.0
        if missing:
            return _t('补记了这一轮没记上的 ${0:.4f}。', missing)
    except Exception:  # noqa: BLE001
        pass
    return ""


if __name__ == "__main__":
    main()
