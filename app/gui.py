"""图形界面：双击 gui.bat 打开。

在本机启动一个只有你自己能访问的小网页服务（127.0.0.1），再用 Edge 的“应用窗口”打开，
看起来就像一个独立软件。底层和 chat.bat 是同一套 Agent 配置（同样的省钱设置、帮手、存档、记账）。
关掉窗口后，后台服务会自己退出。
"""

from __future__ import annotations

import asyncio
import dataclasses
import difflib
import hashlib
import datetime as dt
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common  # noqa: E402
from common import _t  # noqa: E402
from common import COMPACT_INSTRUCTIONS, DEEP_CHECKER_DEFAULT, PRICES, SANDBOX_USER_SECRETS, api_error_help, cache_write_mult, headless_browser, model_key, model_price  # noqa: E402
from common import (CACHE_KEEP_CHOICES, CLAUDE_HOME, CUSTOM_WS, ENV_FILE, HOME_WS, LOGS, MEMORY_FILE, OUTPUT, ROOT,  # noqa: E402
                    WORKSPACE, WORKSPACE_HELP, WORKSPACE_NOTE, api_client, build_options, command_policy,
                    folder_fits_snapshots, is_workspace_error, load_settings, load_workspaces, mask, odd_path,
                    permission_mode_for, remember_workspace, workspace_problem)

# Agent 运行的 Python 脚本输出中文时不乱码
os.environ.setdefault("PYTHONUTF8", "1")
# 会话列表要读这套程序自己的对话记录（.claude-home），而不是你 Claude Code 的
os.environ["CLAUDE_CONFIG_DIR"] = str(CLAUDE_HOME)

import activity  # noqa: E402
import keyproxy  # noqa: E402
import quiet  # noqa: E402
import ledger  # noqa: E402
import recovery  # noqa: E402
import sandbox  # noqa: E402
import shortcut  # noqa: E402
import snapshots  # noqa: E402
import updater  # noqa: E402
import winicon  # noqa: E402
from aiohttp import WSMsgType, web  # noqa: E402
from chat import HANDOFF_FILE, HANDOFF_PROMPT, HANDOFF_RESUME, LAST_SESSION, describe_tool, short  # noqa: E402
from claude_agent_sdk import (  # noqa: E402
    AssistantMessage,
    HookMatcher,
    ClaudeSDKClient,
    CLINotFoundError,
    PermissionResultAllow,
    PermissionResultDeny,
    PermissionUpdate,
    ProcessError,
    ResultError,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    delete_session,
    get_session_info,
    get_session_messages,
    list_sessions,
    rename_session,
    tag_session,
)
from markdown_it import MarkdownIt  # noqa: E402

GUI_DIR = Path(__file__).resolve().parent / "gui"
UPLOADS = WORKSPACE / "uploads"
sandbox.private_dir(common.PRIVATE)
SERVER_FILE = common.PRIVATE / "gui-server.json"
WINDOW_PROFILE = common.PRIVATE / "gui-window"
TOKEN_FILE = common.PRIVATE / "gui-token"
GUI_LOG = LOGS / "gui.log"
STDERR_LOG = LOGS / "cli-stderr.log"
PREFERRED_PORT = 18765
MAX_UPLOAD = 50 * 1024 * 1024
CONTEXT_NUDGE_TOKENS = 120_000
# 上下文大小（像 Cursor 那样可以切换）：到这么大就自动压缩。Opus / Sonnet / Fable 都原生支持 100 万、不加价；
# Haiku 超过 10 万整次请求按 5 倍价
CONTEXT_SIZES = (100_000, 200_000, 400_000, 1_000_000)
# 闲置压缩：主对话的缓存保留 1 小时，从最后一次请求算起。50 分钟没动静就压缩（留出压缩本身要的时间）；
# 过了 58 分钟还没压（比如电脑睡着了）就不压了：缓存多半已经过期，这时压缩要按全价重读，划不来
IDLE_COMPACT_AFTER = 50 * 60
IDLE_COMPACT_LATEST = 58 * 60
# 续缓存（设置里选了保留 2 / 4 / 8 小时）：官方最久 1 小时，但每读一次就重新算。离上次请求 57 分钟时把它原样再读一遍
# （不生成回答，只收缓存读的钱）；过了 59 分钟就不续了：过期以后再读，等于按 2 倍价重写一遍
KEEP_EVERY = 57 * 60
KEEP_LATEST = 59 * 60
PREFIX_TOKENS = 13_000
APPROVAL_IDX = 4                    # wanted_params() 里审批模式的位置（只切换审批模式时只改这一项）              # 系统提示 + 工具说明（实测约 1.3 万，各个对话共用，压缩不掉）
JOURNAL_EVERY = 10                  # 干活时每隔几秒把“做到哪了”记到磁盘（recovery.py）
AUTO_WAIT = (60, 120, 300, 600, 900, 1800)     # 断网、服务器繁忙停下后，隔多久自动接着做（一直没进展就越等越久）
LIMIT_WAIT = 25 * 3600     # 消费上限、每日上限在这么久以内会恢复的，到时候自动接着做；更久的留着等你点
AUTO_TRIES, AUTO_TOTAL = 10, 30     # 连续这么多次一点进展都没有、或者一件事一共接了这么多次：不再自动接
RESUME_HEAD = "（接着做："            # 发给模型的“接着做”开头；重新打开对话时按它认出来，不显示整段说明
QUIET_AFTER = 45                    # 服务器这么多秒没有任何回应，就在“思考中”旁边说一声
HIDDEN_TAG = "__hidden"
ARCHIVED_TAG = "archived"      # 整理对话时“归档”的：不在侧边栏列出，能在“已归档”里找回
RESTART = threading.Event()            # 换了工作文件夹：当前进程退出，新进程用新文件夹接着服务
WS_NAME = WORKSPACE.name if CUSTOM_WS else _t("workspace（默认）")
TITLE_PROMPT = "给下面这条请求起一个简短的中文标题（不超过 12 个字），只输出标题本身，不要引号和句号：\n\n"
if common.UI_LANG != "zh":      # 别的语言：自动起的对话标题也用用户的语言
    TITLE_PROMPT = (f"Give the request below a short {common.lang_name()} title (at most 6 words; for Chinese, Japanese or "
                    "Korean at most 12 characters). Output only the title, no quotes or period:\n\n")

MODELS = [
    {"id": "claude-fable-5-2", "name": "Fable 5.2", "note": _t("最强，Opus 的两倍价，留给最难的活"), "price": "$8 / $40"},
    {"id": "claude-opus-5-6", "name": "Opus 5.6", "note": _t("日常最聪明（推荐）"), "price": "$4 / $20"},
    {"id": "claude-opus-5-5", "name": "Opus 5.5", "note": _t("上一代 Opus，价格一样"), "price": "$4 / $20"},
    {"id": "claude-sonnet-5-6", "name": "Sonnet 5.6", "note": _t("均衡，约一半价格"), "price": "$2 / $10"},
    {"id": "claude-sonnet-5-5", "name": "Sonnet 5.5", "note": _t("上一代 Sonnet，价格一样"), "price": "$2 / $10"},
    {"id": "claude-haiku-5-5", "name": "Haiku 5.5", "note": _t("最快最省"), "price": "$0.10 / $0.50"},
]
MODEL_IDS = {m["id"] for m in MODELS}
MODEL_NAME = {m["id"]: m["name"] for m in MODELS}
MODEL_CHOICES = MODEL_IDS | set(common.LATEST_MODEL)      # 设置里能存的：具体型号，或者 opus 这样的系列名（自动用最新一代）


def model_choice(s: dict, key: str) -> str:
    """这一项在 .env 里是怎么写的（opus 或具体型号）；对话里临时改过、对不上了就给具体型号。"""
    raw, now = (s.get("model_choice") or {}).get(key) or "", s.get(key) or ""
    return (raw.lower() if raw.lower() in common.LATEST_MODEL else raw) if common.latest_model(raw) == now else now


def model_choices(used: set[str]) -> list[dict]:
    """设置里列出来的模型：每一系先给“最新”，再给上一代；有哪一项固定着现在这一代的，也列出来。"""
    family, out = {v: k for k, v in common.LATEST_MODEL.items()}, []
    for m in MODELS:
        f = family.get(m["id"])
        if f:
            name, ver = m["name"].split(" ", 1)
            out.append({**m, "id": f, "name": _t("{0} 最新（现在 {1}）", name, ver)})
            if m["id"] in used:
                out.append({**m, "note": _t("固定用这一代，不自动换")})
        else:
            out.append(m)
    return out
EFFORTS = ["low", "medium", "high", "xhigh", "max"]

def _highlight(code: str, lang: str, attrs) -> str:
    """代码块语法高亮（Pygments）。认不出语言就返回空字符串，按普通文本显示。"""
    if not lang:
        return ""
    try:
        from pygments import highlight
        from pygments.formatters import HtmlFormatter
        from pygments.lexers import get_lexer_by_name
        return highlight(code, get_lexer_by_name(lang), HtmlFormatter(nowrap=True))
    except Exception:  # noqa: BLE001
        return ""


MD = MarkdownIt("commonmark", {"html": False, "breaks": True, "highlight": _highlight}).enable(
    ["table", "strikethrough"])
SHORTCUTS_FILE = CLAUDE_HOME / "shortcuts.json"

# ---- /goal：给一个目标，Agent 一直干到验收通过（借鉴 Claude Code 的 /goal，用 SDK 的 Stop 钩子实现）
GOAL_MAX_ROUNDS = 10
GOAL_PROMPT = """目标：{goal}

请自主工作，直到这个目标完全达成：
1. 先用任务清单工具（TaskCreate）把计划列成几步，做的过程中用 TaskUpdate 及时更新每一步的状态；
2. 一步一步做，遇到问题自己想办法解决；
3. 做完后自己验证（运行、打开、读回文件、检查输出）；
4. 最后汇报：做了什么、交付物在哪里、怎么验证的。
除非缺少只有我能提供的信息，否则不要停下来问我。"""
# ---- /audit：分头审代码。还是一个目标（验收、预算、排队、核对都照旧），只是开头的说明换成“分角度派审查员、再推翻‘没问题’”。
# 2026-11-30、12-01 实测一个人从头审到尾：已知问题 21 个只完整找到 6 个，报出来的 31 条 0 条错；漏掉的多半写在“查过没问题”里、
# 或是跨几个文件和流程的连锁问题。12-01 晚上按方面分给 4 个审查同时审现版代码，找出的真问题明显多
# 2026-12-03 实测打分（同两道题、同一份答案、同一个盲评员，Opus 主模型 + Sonnet 审查员 + 深度核对）：
# 安全 10 条完整找到 5 条、部分 3 条（一个人审 3 + 1）；花钱 11 条完整 6 条、部分 1 条（一个人审 5 + 1）。
# 两份报告共 50 条问题，逐条对照代码核实 0 条错（9 条说重了或细节不准）；答案以外还找出现版里还在的真问题（存档用的 git
# 能被沙盒里的 Agent 借来跑程序、账本读不懂时上限失效等）。花 $10.3 + $10.6（一个人审约 $3.4 一道），35 / 31 分钟。
# 两边都漏的：伪造“拦下”提示、环境变量里的订阅令牌、核对门槛不看模型、补核对的钱不算进目标、到账日只能填到 28、停下时估价偏低
AUDIT_TAG ="分头审代码："        # 目标文字带这个开头就是 /audit：排队、钱不够时“仍然开始”、继续目标都原样带着，不用另记
AUDIT_PROMPT = """目标：{goal}

这是一次代码审查，请分头审。实测一个人从头读到尾，已知问题只能完整找到三分之一左右，而且报出来的几乎都对——漏掉的多半是报告里写成“查过没问题”的地方，和跨好几个文件、好几个流程的连锁问题。所以这样做：
1. 先摸清要审的代码（可以派帮手 scout）：有哪些部分、从哪些入口进来、关键的规则和数据在哪几处被读写。用任务清单工具（TaskCreate）列计划，做的过程中用 TaskUpdate 更新。
2. 把审查分成 3 到 5 个角度，在同一条回复里一次发出几个 Agent 调用（subagent_type 都填 reviewer），让审查员同时审。给每个审查员：要审的文件夹、它负责的角度和该从哪些入口或文件看起、我的原话要求、写实验脚本的草稿文件夹 output/审查脚本/<角度>/。不要告诉它你觉得哪里没问题。
   - 角度按“问题会出在哪”来分，不要只按文件分；至少一个角度专门顺着流程跨文件追：同一条规则、同一份数据的所有入口（界面、命令行、批量、重试、恢复、换一天）是不是一致，一处改了状态以后别处还对不对。
3. 审查员都交回以后，把它们说“查过、挡得住、没问题”的地方全部收集起来（包括你自己觉得没问题的），再派一个审查员（同样是 reviewer）专门去推翻这些说法：换各种写法、边界值、异常顺序真去试。它推翻的算进问题。
4. 合并去重：每一条你都自己打开引用的那几行确认，确认不了的标“存疑”；同一个根因的合成一条。按严重程度排序，每条写清楚文件和行号、怎么触发、影响多大、建议怎么改。
5. 报告里“查过没问题”的部分，只写真去试过的，并写明试了什么；只读过代码、没试的写“没实测”。
6. 照我的要求保存报告（我没说放哪就放 output/），最后汇报：发现几条、最严重的是哪几条、报告在哪。
不要修改被审的代码（实验脚本只写在草稿文件夹里）。除非缺少只有我能提供的信息，否则不要停下来问我。"""


def is_audit(text: str) -> bool:
    return str(text or "").startswith(AUDIT_TAG)


def goal_prompt(text: str) -> str:
    return AUDIT_PROMPT.format(goal=text[len(AUDIT_TAG):]) if is_audit(text) else GOAL_PROMPT.format(goal=text)


def goal_text_of(m: dict) -> str:
    """网页发来的目标：/audit 发的带 audit 标记，这里加上开头。钱不够时点“仍然开始”，网页把加过开头的原样发回来，不再加一次。"""
    text = str(m.get("text") or "").strip()      # text 是 null 时以前建出一个叫“None”的目标
    tagged = is_audit(text)
    rest = text[len(AUDIT_TAG):].strip() if tagged else text
    if not rest:
        return ""
    if m.get("audit") or (tagged and m.get("force")):
        return AUDIT_TAG + rest
    if tagged:
        # 用 /goal 打的话正好以内部开头开始：以前被当成 /audit，换上贵得多的提示（2026-12-05 审查发现）。
        # 冒号换成半角：你的原话意思不变，只是不再被认成 /audit
        return AUDIT_TAG[:-1] + ":" + rest
    return text


def goal_display(text: str) -> str:
    """对话里、排队栏里显示的命令：/audit 去掉内部用的开头，看起来就是你打的那句。"""
    return f"/audit {text[len(AUDIT_TAG):]}" if is_audit(text) else f"/goal {text}"


def shown_goal(text: str) -> str:
    """目标条、排队汇总、goals.jsonl 里写的目标：/audit 的写成“/audit …”，不露出内部用的开头“分头审代码：”。"""
    return goal_display(text) if is_audit(text) else text


# 验收通过后的核对：让主模型派核对员（另一个模型、全新上下文）逐条对照原始资料核对成品，再按结果改成品。
# 实测自动审查报告里约 9% 的结论是错的、36% 只对一半（多是心算的数字、没实测的“很少发生”），验收员只看汇报查不出来
CHECKERS_MARK = "<<派核对员>>"       # 验收后的核对、/review 里“怎么派核对员”这一句：按设置里的核对员模型换成下面的话
DEEP_MARK = "<<派深度核对员>>"       # /review 深度：这一次一定用深度核对
FIX_RULE = ("按核对结果修改成品：任何一个核对员说不属实或部分属实的条目，都先自己打开它引的那几行看一眼再决定怎么改"
            "（核对员也会说错；几个核对员之间、或和你看到的不一致时，以你自己看到的代码和资料为准，对不上的标“存疑”）："
            "不属实的改正或删掉，部分属实的改准，存疑的注明“存疑”。改成品用 Edit 工具一处一处改，不要用 sed 或正则脚本批量替换"
            "（实测会留下 \\1 之类的残文、吞掉半句），改完把改过的地方读回来看一眼。")
VERIFY_PROMPT = """目标已经验收通过。最后一步：核对成品，免得把错的交给用户。
- 成品是较大的代码改动（做了新功能、新建了文件、或者改了三个以上的文件）：请核对员审一遍这次的改动。<<派核对员>>
  告诉它这次没有报告，要审的是代码改动本身：改了哪些文件（或者让它看 git diff）、用户要的是什么；让它照“审改动”的要求找真 bug
  （改法和需求对不上、新加的东西别处没跟上、改了行为的函数有调用的地方没跟上、换个场景后状态对不对：换一个世界或文件、刷新、读旧档、对象没了），
  每条写清楚文件和行号、怎么触发。它找出的问题你自己打开代码确认，属实的改掉、再测一遍；最后用两三句话告诉用户审出几处、改了哪些。
- 成品里没有需要对照代码、数据或资料核实的事实性结论，也不是较大的代码改动（比如只是做了表格或 PPT、改了一两处代码并且已经测过）：用一句话说明“这次不需要核对”，然后结束。
- 否则<<派核对员>>
- <<改成品>>在成品开头加一小段“核对结果”：一共几条，属实、部分属实、不属实、存疑各几条，改了哪几条。
- 最后用两三句话告诉用户核对结果和改了什么。""".replace("<<改成品>>", FIX_RULE)


def checker_dispatch(s: dict, deep: bool | None = None) -> str:
    """派几个核对员。Haiku 很便宜，同时派三个、各自核对全部条目：2026-11-19 实测同一个 Haiku 核对员每次抓到的错差别很大，
    三次合起来在一份报告上抓到的和一个 Opus 核对员差不多、在另一份上把已知的 6 处全抓到了，钱只要 Opus 的五分之一。
    换成别的模型（贵）时只派一个，条目多就分批。深度核对（设置里选了，或 /review 深度）：派一个深度核对员。"""
    if deep if deep is not None else s.get("verify_mode") == "deep":
        return ("用 Agent 工具派一个深度核对员（subagent_type 填 deep_checker；它高思考档逐条细查，慢一些、贵一些）："
                "只告诉它成品文件的路径和要核对的范围（成品只在回答里、没有文件时，把要核对的结论原文贴给它），"
                "不要告诉它你觉得哪些是对的。条目很多（超过 30 条）时分成两批，同时派两个，每个核对一半。")
    if "haiku" in str(s.get("checker_model") or "claude-haiku-5-5"):
        return ("用 Agent 工具同时派三个核对员（subagent_type 都填 checker），每个都核对全部条目、互相独立"
                "（同一个核对员每次抓到的错不一样，三个合起来能多抓不少，Haiku 核对员一个只要几分钱）："
                "只告诉它们成品文件的路径和要核对的范围（成品只在回答里、没有文件时，把要核对的结论原文贴给它们），"
                "不要告诉它们你觉得哪些是对的。")
    return ("用 Agent 工具派核对员（subagent_type 填 checker）：只告诉它成品文件的路径和要核对哪些部分（成品只在回答里、"
            "没有文件时，把要核对的结论原文贴给它），不要告诉它你觉得哪些是对的。条目多（超过 15 条）时分成几批，"
            "同时派几个核对员，每个核对一部分。")


FIX_AGAIN = "按刚才核对员的结果把成品改完"
NO_CHECK_RE = re.compile(r"(不|无)(需要|用|必)(另外|再)?(派核对员|核对|核实)|没有(需要|要|什么)(对照资料)?(核对|核实)"
                         # 英文界面时它多半用英文说
                         r"|\bno (separate |further |extra )?(check|checker|fact-check|verification)s? (is |are )?(needed|required)"
                         r"|\b(doesn't|does not|don't|do not) need (a |any |another )?(separate )?(check|checker|fact-check|verification)",
                         re.I)
VERIFY_LOOK = _t("接着看要不要核对（报告里的结论、较大的代码改动），")


def with_checkers(text: str, s: dict) -> str:
    return text.replace(DEEP_MARK, checker_dispatch(s, deep=True)).replace(CHECKERS_MARK, checker_dispatch(s))
VERIFY_MIN_LEFT = 0.50      # 剩的钱（目标预算、对话上限、今天、这个月）不到这么多就不核对：Sonnet 核对员时实测 $0.2–1.1（中间值约 $0.5），
                            # 换成 Haiku 核对员实测 4 份 $0.12–0.32（大头是主模型改报告）；留宽一点，免得核到一半就停、钱白花
# 深度核对要剩多少钱（核对员 + 主模型改报告）：2026-11-20/21 实测整段核对 Sonnet 当深度核对员 $0.74、$1.32，
# Opus $1.6–2.2（有一份 Opus 查完 $1.65、主模型还没改就到了目标预算；11-22 一份整段 $2.17，所以 Opus 留到 $2.5）
VERIFY_MIN_LEFT_DEEP = {"sonnet": 1.50, "opus": 2.50, "fable": 4.50}


def deep_min_left(s: dict) -> float:
    m = str(s.get("deep_checker_model") or DEEP_CHECKER_DEFAULT)
    return next((v for k, v in VERIFY_MIN_LEFT_DEEP.items() if k in m), 0.50 if "haiku" in m else 1.50)


# 标准核对也看核对员用的模型：Haiku 三个合起来几分钱；在“更多设置”里换成 Sonnet、Opus 后一个核对员就要 $0.2–1 以上，
# 再加上主模型改成品，以前一律剩 $0.5 就开始，多半核到一半被目标预算停下、钱白花
VERIFY_MIN_LEFT_STD = {"haiku": VERIFY_MIN_LEFT, "sonnet": 1.00, "opus": 1.50, "fable": 2.50}


def std_min_left(s: dict) -> float:
    m = str(s.get("checker_model") or "claude-haiku-5-5")
    return next((v for k, v in VERIFY_MIN_LEFT_STD.items() if k in m), 1.00)
VERIFY_CN ={"running": _t("正在核对"), "done": _t("已核对"), "skipped": _t("不需要核对"), "unfinished": _t("核对没做完"), "no_money": _t("钱不够没核对")}
# Claude 程序“智能判断”拦截时给的规则名 → 大白话（只翻常见的，其余照原文显示）；hard_deny 的规则用户也不能放行
BLOCK_REASONS_CN = {
    "destructive or unwanted actions": _t("可能有破坏性，或者不是你想要的"),
    "irreversible local destruction": _t("可能删掉或覆盖你原有的文件"),
    "unverifiable deletion target": _t("要删的东西范围不够明确"),
    "irreversible deletion (general)": _t("删掉后可能找不回来"),
    "git destructive": _t("可能破坏 git 历史"),
    "code from external": _t("要运行从网上拿来的代码"),
    "credential leakage": _t("可能泄露密码或密钥"),
    "credential exploration": _t("在翻找密码或密钥"),
    "self-modification": _t("在改它自己的设置或权限"),
    "security weaken": _t("会降低安全设置"),
    "external system writes": _t("要改动外部系统"),
    "real-world transactions": _t("涉及真实的付款或交易"),
    "data exfiltration": _t("可能把你的数据发到外面"),
}
# 这些规则拦下的不给“一键放行”按钮：密钥、给自己加权限、绕过安全检查。确实需要的话，自己看清楚后在输入框里说明
HARD_BLOCKS = {"data exfiltration", "credential leakage", "credential materialization", "credential exploration",
               "self-modification", "auto-mode bypass", "security weaken", "safety bypass flag", "exfil scouting"}
BLOCKED_LOG = LOGS / "blocked.log"
# 真正被智能判断拦下时，工具结果开头就是这一句。以前只看内容里有没有“auto mode classifier”：
# Agent 跑一条故意失败、把这句话打到屏幕上的命令就能冒充，自己挑一个“能放行”的原因，骗你点“允许”
CLASSIFIER_DENY = "Permission for this action was denied by the Claude Code auto mode classifier"
_INVISIBLE = re.compile(r"[\u0000-\u0008\u000b-\u001f\u007f​-‏‪-‮⁦-⁩﻿]")


def classifier_block(content) -> bool:
    text = content if isinstance(content, str) else " ".join(
        str(c.get("text", "")) if isinstance(c, dict) else str(c) for c in (content or []))
    return text.lstrip().startswith(CLASSIFIER_DENY)


def visible(text: str) -> str:
    """去掉看不见的控制字符、改变文字方向的字符：卡片上显示的、点“允许”发出去的，就是你看到的这些字"""
    return _INVISIBLE.sub("", text)
# 长任务里连着调了这么多次工具还没跟用户说话，就提醒它说说进展（每轮最多几次）
PROGRESS_NUDGE_AFTER, PROGRESS_NUDGE_MAX = 5, 3
PROGRESS_NUDGE = "用户有一阵子没看到你的进展了。用一两句简体中文告诉用户你正在做什么、做到哪一步了，然后接着做。"
if common.UI_LANG != "zh":
    PROGRESS_NUDGE = PROGRESS_NUDGE.replace("简体中文", common.LANG_ZH.get(common.UI_LANG, "英文"))
# 这件事自己的花费上限（你定的“最多花”、目标预算）：Claude 程序每一步都告诉模型花了多少，可那是整个对话的上限。
# 2026-12-31 的真实任务里目标预算已经是 0，它看到的还是“剩 $17”，所以从不收尾，都是做到一半被掐断。
# 下面几句跟着工具结果带给它，每档只说一次：开始、过半、该收尾、马上停。
MONEY_NOTES = (
    "（程序说明：这件事单独定了花费上限 ${cap}，到现在花了约 ${used}。以这个数为准，“USD budget”说的是整个对话的上限。先安排好，别做到一半钱就用完。）",
    "（程序说明：这件事的上限 ${cap} 已经花了一半（约 ${used}）。看看剩下的事够不够钱，先做最要紧的。）",
    "（程序说明：这件事只剩约 ${left}（上限 ${cap}）。开始收尾：把改到一半的改完、保证能用，不开新的部分，不再派帮手。用户下次发话时这条作废。）",
    "（程序说明：这件事的上限 ${cap} 马上到了，只剩约 ${left}，到了会被强行停下。现在就停手，不再调用工具：用几句简体中文告诉用户做完了什么、还差什么、下次从哪里接着做。用户下次发话时这条作废，照常干活。）",
)
# 核对员已经交了结果、目标预算却用完了：以前当场停下，花钱查出来的问题一条也没告诉你（2026-12-31 实际遇到：$3.75、13 分钟）
TELL_NOTE = ("（程序说明：目标预算用完了，核对员的结果已经拿到。不要再改文件，也不要再派核对员。现在就用简体中文把核对结果告诉用户："
             "一共几处问题，按要紧程度列出来，每处一两句话说清楚在哪里、会怎样；已经改好的标明。没有问题就直接说没有。）")
if common.UI_LANG != "zh":
    MONEY_NOTES = tuple(x.replace("简体中文", common.LANG_ZH.get(common.UI_LANG, "英文")) for x in MONEY_NOTES)
    TELL_NOTE = TELL_NOTE.replace("简体中文", common.LANG_ZH.get(common.UI_LANG, "英文"))

MORE_TEXT = _t("接着做完刚才没做完的事")


def cap_value(v) -> float | None:
    """网页传来的“最多花多少”：不是数、太小、太大都当成没定。"""
    try:
        x = round(float(v), 2)
    except (TypeError, ValueError, OverflowError):
        return None
    return x if 0.1 <= x <= 10000 else None


# 回答不是正常说完的（ResultMessage.stop_reason）：告诉用户发生了什么、怎么办
STOP_NOTICES = {
    "refusal": _t("这次回答被 Claude 的安全机制中途停下了（refusal）。如果你的请求本身是正常的，多半是误判："
               "换个说法、说明一下用途再试，或者换成 Sonnet 试试。"),
    "max_tokens": _t("这次回答太长，写到上限被截断了。回复“继续”就能让它接着写。"),
    "model_context_window_exceeded": _t("对话太长，上下文装满了，回答没写完。先发 /compact 压缩一下，或者交接后开新对话再继续。"),
}
GOAL_JUDGE_SCHEMA = {
    "type": "object",
    # 先写理由、再下结论：结构化输出按这个顺序生成，结论放前面等于没想就判
    "properties": {
        "reason": {"type": "string"},
        "status": {"type": "string", "enum": ["done", "continue", "needs_user"]},
        "next": {"type": "string"},
        "say": {"type": "string"},
    },
    "required": ["reason", "status", "next", "say"],
    "additionalProperties": False,
}
GOAL_JUDGE_SYSTEM = """你是严格但务实的验收员。你会拿到：用户的目标、AI 助手最后的汇报、它最近做过的步骤，
以及程序自动查到的、目标期间新建或改动的文件清单（这份清单是真实的，可以直接当证据）。
判断目标是否已经真正完成。规则：
- 要有和目标相符的证据。要运行程序、修 bug、做测试的目标，要有运行或检查的结果；要写文件、报告、做分析的目标，
  交付文件出现在文件清单里、汇报说清了结论和出处（文件、行号、链接），就算有证据，不必再读回文件。
- 只是嘴上说“做完了”、拿不出上面任何一种证据，算没完成。
- 助手如实说明的局限（比如“没有运行游戏”“这几条待实测”）不算没完成，除非目标本身要求运行或测试。
- 助手明确说缺少只有用户能提供的信息（账号、选择、文件等）并向用户提了问题，算 needs_user。
- 不要提出目标里没有的新要求，不要追求完美。
输出一个 JSON 对象：reason 是一两句中文判断依据（先写），status 是 "done"、"continue" 或 "needs_user"，
next 是没完成时下一步具体该做什么（一句话；完成了就留空），
say 是给用户看的一句大白话（30 字以内）：做完了就说交付了什么，没做完就说还差什么，需要用户回答就说要问什么；
不要提“验收员”“文件清单”“汇报”“证据”这些词，用户不懂。例如“报告已经写好，在 output 里”“还没看到报告文件，让它再确认一下”。"""
if common.UI_LANG != "zh":      # 别的语言：给用户看的 say、reason 用用户的语言写
    GOAL_JUDGE_SYSTEM += (f"\nThe user reads {common.lang_name()}: write reason, next and say in {common.lang_name()} "
                          "(same rules as above).")
REWRITE_SYSTEM = """你是提示词优化助手。用户要把一段请求发给一个 AI 助手，这个助手能读写电脑上 workspace 文件夹里的文件、
运行命令、上网查资料、写代码。请把请求改写得更清楚、更容易一次做对。
规则：
- 用和原文相同的语言。
- 绝不添加用户没说过的事实、数字、要求或偏好；拿不准的地方用【待确认：……】标出来，最多 2 处。
- 删掉客套话和重复，但保留所有具体信息：文件名、路径、数字、链接、格式、语气要求。
- 简单的请求改完仍然只有一两句，不要硬套模板。
- 只有复杂的请求才分成几行：目标 / 已知信息 / 具体要求 / 交付形式（文件放 output 文件夹）/ 怎样算完成。
- 只输出改写后的请求本身，不要任何解释或前后缀。"""
if common.UI_LANG != "zh":      # 拿不准的地方用用户语言的标记（对照表里有各语言的写法）
    REWRITE_SYSTEM = REWRITE_SYSTEM.replace("【待确认：……】", _t("【待确认：……】"))
DEFAULT_SHORTCUTS = [
    {"name": _t("总结"), "text": _t("用 5 条要点总结下面的内容，最后一句话给出结论：\n")},
    {"name": _t("翻译成中文"), "text": _t("把下面的内容翻译成自然流畅的简体中文，保留原有格式：\n")},
    {"name": _t("翻译成英文"), "text": "Translate the following into natural, fluent English and keep the formatting:\n"},
    {"name": _t("润色"), "text": _t("帮我润色下面这段文字：更通顺、更专业，但不要改变原意。先给改好的版本，再列出主要改动：\n")},
    {"name": _t("做成表格"), "text": _t("把下面的信息整理成一张清晰的表格（Markdown），再存成 Excel 放进 output：\n")},
    {"name": _t("解释给新手"), "text": _t("用大白话给完全不懂的人解释下面这个东西，举一个生活中的例子：\n")},
    {"name": _t("检查错别字"), "text": _t("检查下面文字里的错别字、病句和标点问题，逐条列出原文和修改建议：\n")},
    {"name": _t("写邮件"), "text": _t("帮我写一封邮件。收件人：\n目的：\n语气：礼貌正式\n要点：\n")},
]

def retire_old_private() -> None:
    """以前放在 .claude-home 里的口令、后台地址、窗口的浏览器配置（沙盒能改的地方）：删掉，换新的位置重新建。
    旧的浏览器配置不搬：可能被改过（比如加了代理）。窗口的主题、缩放会恢复默认一次"""
    for name in ("gui-token", "gui-server.json"):
        try:
            (CLAUDE_HOME / name).unlink(missing_ok=True)
        except OSError:
            pass
    if (CLAUDE_HOME / "gui-window").is_dir():
        shutil.rmtree(CLAUDE_HOME / "gui-window", ignore_errors=True)


def load_token() -> str:
    """接口口令。保存在本机，这样后台重启后，已经开着的窗口能自动重新连上。"""
    retire_old_private()
    f = TOKEN_FILE
    try:
        t = f.read_text(encoding="utf-8").strip()
        if len(t) >= 20:
            return t
    except OSError:
        pass
    t = secrets.token_urlsafe(24)
    sandbox.write_protected(f, t)       # 拿到口令就能自己批准自己的操作：沙盒里的程序读不到它
    return t


TOKEN = load_token()
SANDBOX_TASK: asyncio.Task | None = None    # 安全沙盒的准备（打标记）：serve() 里在后台开始


def sandbox_status(s: dict) -> str:
    """设置里显示的一句话：安全沙盒现在是什么状态。"""
    if not sandbox.supported():
        return _t("这台电脑不是 Windows，没有安全沙盒")
    if not s.get("sandbox", True):
        return _t("已关闭：Agent 的命令用你的账号直接跑，只靠检查命令文字挡读 key")
    if SANDBOX_TASK is not None and not SANDBOX_TASK.done():
        return _t("正在准备（第一次要给工作文件夹设置权限）")
    if sandbox.STATE.get("ok") and keyproxy.ACTIVE is not None:
        warn = sandbox.STATE.get("warnings") or []
        return (_t("已开启：Agent 的命令在低级别沙盒里跑，读不到 .env、界面口令和 ~/.claude、~/.ssh、~/.aws；Claude 程序不拿真 key。")
                + (_t("浏览器工具在沙盒里用没有窗口的 Chromium（看不到窗口，可以让它截图）") if headless_browser()
                   else _t("沙盒里没有浏览器工具（Edge 在沙盒里起不来）：双击 setup.bat 装上沙盒用的 Chromium 就有了"))
                + (_t('。有 {0} 处没标上：{1}', len(warn), '；'.join(warn)[:200]) if warn else ""))
    # 没准备好时 Agent 不会启动（12-10 起不再悄悄退回不进沙盒的方式）：在这里说清楚，关掉开关就是你自己选的按原来的方式跑
    return _t('{0}：为了安全，Agent 不会启动。可以重启程序再试；关掉这个开关就按原来的方式跑', sandbox.STATE.get('problem') or _t('没准备好'))


def prepare_sandbox() -> dict:
    """打好安全沙盒要的标记（sandbox.prepare）：存密钥的文件不让沙盒读，工作文件夹和 Claude 程序的配置文件夹让它写。"""
    return sandbox.prepare(root=ROOT, home=CLAUDE_HOME,
                           workspaces=sorted({WORKSPACE.resolve(), HOME_WS.resolve()}, key=str),
                           secrets=[ENV_FILE, common.PRIVATE],
                           user_secrets=SANDBOX_USER_SECRETS, app_data=common.SANDBOX_APP_DATA,
                           app_data_on=(RUNNER.s if RUNNER else load_settings()).get("protect_app_data", True), log=log)
def update_status(s: dict) -> str:
    """设置里“更新”下面的一句话。"""
    v = updater.VERSION
    if updater.dev_checkout():
        return _t("v{0}。这是用 git 下载的副本，自动更新不管它，用 git pull 更新", v)
    if UPDATE_RESULT and UPDATE_RESULT["state"] == "failed":
        return _t("v{0}。更新没装上：{1}。程序还是原来的版本，照常能用；下次打开时会再试", v, UPDATE_RESULT.get("error") or "?")
    head = (_t("v{0}（刚从 v{1} 更新过来）", v, UPDATE_RESULT.get("from")) if UPDATE_RESULT else f"v{v}")
    st = UPDATE.get("state")
    if st == "ready":
        return _t("{0}。新版本 v{1} 已经下载好、签名核对过：下次打开程序时自动装上，也可以点左下角的“现在更新”", head, UPDATE.get("version"))
    if st == "checking":
        return _t("{0}。正在检查有没有新版本…", head)
    if st == "error":
        return _t("{0}。上次检查没成功：{1}", head, UPDATE.get("error") or "?")
    if st == "latest":
        return _t("{0}，已经是最新版（{1} 查过）", head, time.strftime("%m-%d %H:%M", time.localtime(UPDATE.get("checked") or 0)))
    if not s.get("auto_update", True):
        return _t("{0}。自动更新关着，可以点“现在检查”", head)
    return _t("{0}。打开程序一分钟后会查一次有没有新版本", head)


def update_meta() -> dict | None:
    """左下角要显示的：有新版本可以装、刚更新过、更新没装上。"""
    if UPDATE_RESULT:
        return UPDATE_RESULT
    if UPDATE.get("state") == "ready":
        return {"state": "ready", "version": UPDATE.get("version"), "url": UPDATE.get("url")}
    return None


async def run_update_check() -> None:
    """查一次、有就下载核对好（同一时间只查一次）。出错时如果之前已经下载好了一版，照样能装那一版。"""
    global UPDATE_LOCK
    if UPDATE_LOCK is None:
        UPDATE_LOCK = asyncio.Lock()
    async with UPDATE_LOCK:
        UPDATE["state"] = "checking"
        await RUNNER.emit_meta()
        try:
            st = await asyncio.to_thread(updater.check_and_stage)
        except updater.UpdateError as e:
            st = {"state": "error", "error": str(e)[:300], "checked": time.time()}
        except Exception as e:  # noqa: BLE001
            log(f"update check: {traceback.format_exc()}")
            st = {"state": "error", "error": short(e, 200), "checked": time.time()}
        if st["state"] == "error" and (have := await asyncio.to_thread(updater.staged)):
            st = {**st, "state": "ready", "version": have["version"], "url": have["url"]}
        log(f"update check: {st['state']} {st.get('version') or st.get('error') or ''}")
        UPDATE.clear()
        UPDATE.update(st)
        await RUNNER.emit_meta()


async def update_loop() -> None:
    """自动更新：打开一分钟后查一次，以后每天一次（设置里关掉就不查；git 副本不查）。"""
    global UPDATE_WAKE
    UPDATE_WAKE = asyncio.Event()
    if (have := await asyncio.to_thread(updater.staged)) and not updater.dev_checkout():
        UPDATE.update(state="ready", version=have["version"], url=have["url"])    # 上次下载好、还没装的
    try:
        await asyncio.wait_for(UPDATE_WAKE.wait(), 60)
    except TimeoutError:
        pass
    while True:
        UPDATE_WAKE.clear()
        if RUNNER.s.get("auto_update", True) and not updater.dev_checkout():
            await run_update_check()
        try:
            await asyncio.wait_for(UPDATE_WAKE.wait(), 24 * 3600)
        except TimeoutError:
            pass


async def api_update_check(request):
    """设置里的“现在检查”（自动更新关着也能用）。"""
    if updater.dev_checkout():
        return fail(_t("这是用 git 下载的副本，用 git pull 更新"))
    await run_update_check()
    return ok(status=update_status(RUNNER.s), ready=UPDATE.get("state") == "ready")


async def api_update_apply(request):
    """左下角的“现在更新”：后台退出，装更新的进程换好文件再把它重新打开，窗口自动重连、刷新成新版。"""
    global UPDATING
    if updater.dev_checkout() or not await asyncio.to_thread(updater.staged):
        return fail(_t("没有下载好的新版本，先在设置里点“现在检查”"))
    if RUNNER.busy or RUNNER.queue or RESTART.is_set() or RUNNER.switching:
        return fail(_t("Agent 正在干活，等它做完再更新（或者下次打开程序时自动装上）"))
    log(f"update: applying v{UPDATE.get('version')} now")
    UPDATING = True
    RESTART.set()
    return ok()


def load_update_result() -> None:
    """装完更新重新打开时（--updated）：读装更新的进程留下的结果，界面上说一声。"""
    global UPDATE_RESULT
    if "--updated" not in sys.argv:
        return
    res = updater.result()
    if not res:
        return
    if res.get("ok") and res.get("to") == updater.VERSION:
        UPDATE_RESULT = {"state": "updated", "version": updater.VERSION, "from": res.get("from")}
    elif not res.get("ok"):
        UPDATE_RESULT = {"state": "failed", "error": str(res.get("error") or "")[:300]}


def start_staged_update() -> bool:
    """打开程序时有下载好、核对过的新版本（自动更新开着）：交给装更新的进程，装完它会重新打开程序。
    装更新后重新打开的那次（--updated）、换文件夹重启（--restart）不再装，免得装不上时一直重来。"""
    if (any(a in sys.argv for a in ("--restart", "--updated")) or updater.dev_checkout()
            or not load_settings().get("auto_update", True)):
        return False
    try:
        if not updater.staged():
            return False
        log("update: installing the downloaded version before starting")
        updater.spawn_apply(os.getpid(), [a for a in sys.argv[1:] if a == "--no-window"])
        return True
    except Exception:  # noqa: BLE001  装不了就照常打开旧版
        log(f"update: {traceback.format_exc()}")
        return False


PORT = 0
STARTED = str(int(time.time()))
# 自动更新的状态（updater.check_and_stage 的结果：state = checking / latest / ready / error）
UPDATE: dict = {"state": ""}
# 这次启动是装完更新后重新打开的：装上了（updated）还是没装上（failed）。只在这个进程里显示
UPDATE_RESULT: dict | None = None
UPDATING = False                        # 点了“现在更新”：后台退出时交给装更新的进程
UPDATE_LOCK: asyncio.Lock | None = None
UPDATE_WAKE: asyncio.Event | None = None


def log(msg: str) -> None:
    try:
        with GUI_LOG.open("a", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg.rstrip()}\n")
    except OSError:
        pass


def trim_logs(limit: int = 5_000_000) -> None:
    """日志超过 5 MB 就换一份新的（旧的留一份 .old）：以前一直往后写，几个月不管会越来越大。"""
    for f in (GUI_LOG, STDERR_LOG, BLOCKED_LOG):
        try:
            if f.exists() and f.stat().st_size > limit:
                os.replace(f, f.with_name(f.name + ".old"))
        except OSError:
            pass


def log_stderr(line: str) -> None:
    try:
        with STDERR_LOG.open("a", encoding="utf-8") as f:
            f.write(line.rstrip() + "\n")
    except OSError:
        pass


def render_md(text: str) -> str:
    return MD.render(text or "")


_cycle_cache: dict = {"t": 0.0, "v": None}


def cycle_info() -> dict:
    """本账单周期的花费（缓存 3 秒：页面状态更新很频繁，不用每次都重读整个账本）。"""
    if _cycle_cache["v"] is not None and time.time() - _cycle_cache["t"] < 3:
        return _cycle_cache["v"]
    _cycle_cache.update(t=time.time(), v=_cycle_info())
    return _cycle_cache["v"]


def _cycle_info() -> dict:
    return {
        "spent": round(ledger.spent_this_cycle(), 4),
        "today": round(ledger.spent_today(), 4),
        "credit": ledger.monthly_credit(),
        "start": ledger.cycle_start().isoformat(),
        "key_expires": os.environ.get("KEY_EXPIRES", "").strip(),
    }


def explain_result(msg: ResultMessage, budget: float, cap_hit: tuple | None = None) -> tuple[str, str | None]:
    """把出错的结果翻译成大白话。返回（说明，建议的按钮）。
    cap_hit：花费到上限停下时，是每月 / 每日上限到了（ledger.spend_cap_hit），不是这个对话的上限。"""
    text = " ".join(msg.errors or []) + " " + (msg.result or "")
    if msg.subtype == "error_max_budget_usd":
        if cap_hit:
            return (_t('{0}，自动停下了。', cap_hit[1]) + ledger.cap_tail(cap_hit, _t("可以在设置里调高每月上限，或者等下个月额度到账。"),
                                                                 _t("明天会自动恢复；着急的话在设置里调高每日上限。"))), "settings"
        return _t('这个对话已经花到上限 ${0:g}，自动停下了。点“新对话”继续，或者在设置里调高上限。', budget), "new"
    known = api_error_help(text, msg.api_error_status)
    if known:
        return known
    return _t('出错了：{0}（详细记录在 logs 文件夹）', short(text, 300) or msg.subtype), None


def progress_written(since: float) -> bool:
    """交接这一轮有没有真的写出 PROGRESS.md（修改时间晚于这一轮开始，留 2 秒误差）。"""
    try:
        return (WORKSPACE / HANDOFF_FILE).stat().st_mtime >= since - 2
    except OSError:
        return False


class SandboxNotReady(RuntimeError):
    """安全沙盒开着但没准备好：这次不启动 Agent（不悄悄退回不进沙盒的方式）。"""

    def __str__(self) -> str:
        return (_t('{0}。为了安全，这次没有启动 Agent：不进沙盒的话，它跑的命令有可能读到你的 API key。可以重启程序再试；要先用起来，点“打开设置”，在 更多设置 里把“Windows 安全沙盒”关掉，再点“重试”（就按原来的方式跑：只靠检查命令文字拦危险操作）。', self.args[0] if self.args else _t('安全沙盒没准备好')))


def explain_exception(e: Exception) -> str:
    if isinstance(e, common.UnsafeProjectSettings):
        return str(e)
    if isinstance(e, SandboxNotReady):
        return str(e)
    if isinstance(e, CLINotFoundError):
        return _t("找不到 Claude 程序。请双击 setup.bat 重新安装。")
    if isinstance(e, ProcessError):
        return _t('Agent 进程出错：{0}。可以先双击 cli/check.bat 检查环境。', short(e, 200))
    low = str(e).lower()
    if "not logged in" in low or "/login" in low:
        return _t("还没有可用的 API key。点左下角“设置”，粘贴你的 key。")
    known = api_error_help(str(e))     # Claude 程序启动失败、结果出错时带出来的 API 错误：同样翻译成大白话
    if known:
        return known[0]
    # 没有说明文字的错误（比如超时）至少说出是哪种错，以前只显示“出错了：”（2026-12-09 定时审查发现）
    return _t('出错了：{0}', short(e, 300) or type(e).__name__)


TASK_CREATED = re.compile(r"Task #(\w+) created")


def price_for(model: str | None, prompt_tokens: int = 0):
    """模型的每百万 token 价格（输入, 输出, 缓存读）；Haiku 的长输入按高一档算。
    价格表里没有的模型（新出的型号）按最贵的估：以前按 0 算，实时花费一直是 $0，目标预算、每日上限的实时止损都不起作用
    （2026-12-05 审查发现；最后结账用 Claude 程序自己报的数，不受影响）。和批量处理的做法一样。"""
    p = model_price(model, prompt_tokens)
    if p is None and model:
        if model not in _UNKNOWN_PRICE:
            _UNKNOWN_PRICE.add(model)
            log(f"price unknown, estimating with the most expensive model: {model}")
        p = max(PRICES.values(), key=lambda v: v[1])
    return p


_UNKNOWN_PRICE: set[str] = set()


def short_mid(v, n: int) -> str:
    """太长的从中间省略，开头和结尾都留着（排队的几个目标开头常常一模一样，区别在后面）。"""
    s = " ".join(str(v).split())
    if len(s) <= n:
        return s
    head = n * 11 // 20
    return s[:head] + "…" + s[-(n - head - 1):]


# 服务器繁忙时先等一等再换备用模型（Runner.wait_out）：换一次多花不到这么多就不等；隔几秒再试；一共最多等多久
SWAP_CHEAP, HOLD_STEPS, HOLD_MAX = 0.15, (4, 6, 10, 15, 20, 30), 180.0


def model_label(model: str | None) -> str:
    """模型在页面上的名字（Opus 5.6）。"""
    k = model_key(model)
    return next((m["name"] for m in MODELS if model_key(m["id"]) == k), str(model or "")) if k else str(model or "")


def req_parts(r: dict) -> dict:
    """一次模型请求各类 token 花的钱（美元）。缓存写有“保留 1 小时 / 5 分钟”的细分时按真实档位算（2 倍 / 1.25 倍），
    没有细分时按设置估（主对话 1 小时、帮手 5 分钟）。"""
    p = r.get("p")
    if not p:
        return {"in": 0.0, "cw": 0.0, "cr": 0.0, "out": 0.0}
    if r.get("w1h") is not None or r.get("w5m") is not None:
        cw = (int(r.get("w1h") or 0) * 2.0 + int(r.get("w5m") or 0) * 1.25) * p[0]
    else:
        cw = r.get("cw", 0) * p[0] * (cache_write_mult() if r.get("who") == "main" else 1.25)
    return {"in": r.get("in", 0) * p[0] / 1e6, "cw": cw / 1e6, "cr": r.get("cr", 0) * p[2] / 1e6,
            "out": r.get("out", 0) * p[1] / 1e6}


def req_cost(r: dict) -> float:
    return sum(req_parts(r).values())


SUB_PROJECTS: Path | None = None       # 对话记录所在的文件夹（None = CLAUDE_HOME/projects；测试时改到临时文件夹）


def usage_key(u: dict) -> tuple:
    """一次请求输入那一侧的 token 数（输入、缓存读、缓存写）：流里、记录文件里、结果里都是准的，用来认出同一次请求。"""
    return tuple(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


def sub_usage(session_id: str, agent_id: str) -> list[tuple[str, str, dict]]:
    """帮手自己的记录文件里每次请求的最终用量：[(请求编号, 模型, usage)]。同一次请求的几段只留输出最多的那段。"""
    base = SUB_PROJECTS or CLAUDE_HOME / "projects"
    if not re.fullmatch(r"[\w-]{1,80}", session_id or "") or not re.fullmatch(r"[\w-]{1,80}", agent_id or ""):
        return []
    best: dict[str, tuple[str, dict]] = {}
    for f in base.glob(f"*/{session_id}/subagents/agent-{agent_id}.jsonl"):
        try:
            with f.open(encoding="utf-8") as fh:
                for line in fh:
                    if '"assistant"' not in line:
                        continue
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    m = d.get("message") if isinstance(d, dict) and d.get("type") == "assistant" else None
                    u = m.get("usage") if isinstance(m, dict) else None
                    mid = m.get("id") if isinstance(m, dict) else None
                    if not isinstance(u, dict) or not mid:
                        continue
                    old = best.get(mid)
                    if old is None or int(u.get("output_tokens") or 0) >= int(old[1].get("output_tokens") or 0):
                        best[mid] = (str(m.get("model") or ""), u)
        except OSError:
            continue
    return [(mid, model, u) for mid, (model, u) in best.items()]


def unfinished_cost(reqs: list[dict]) -> float:
    """中途停止时没跑完的请求花了多少。Claude 程序自己的累计花费不算这些请求（实测），可 API 照样收已经处理的部分：
    输入和缓存按请求开始时报告的算（准确），输出按已经流出来的字数估（约 3 个字符一个 token）。"""
    total = 0.0
    for r in reqs:
        # 跑完的请求会报告停下的原因（stop_reason）。被打断的没有——它也会收到“消息结束”，所以不能看那个（实测）
        if r.get("stop") or not r.get("p"):
            continue
        total += req_cost({**r, "out": max(int(r.get("out", 0)), int(r.get("chars", 0)) // 3)})
    return total


def req_report(reqs: list[dict], keep: int = 80) -> dict:
    """一轮里所有模型请求的明细和汇总（给“请求明细”面板）：每次请求一行，加上按 token 类型的花费、缓存省了多少。"""
    rows, parts, saved = [], {"in": 0.0, "cw": 0.0, "cr": 0.0, "out": 0.0}, 0.0
    for r in reqs:
        pr = req_parts(r)
        for k in parts:
            parts[k] += pr[k]
        if r.get("p"):
            saved += r.get("cr", 0) * (r["p"][0] - r["p"][2]) / 1e6     # 缓存读如果按正常输入价要多花的
        ttft = r["first"] - r["t0"] if r.get("first") else None
        gen = r["t1"] - r["first"] if r.get("t1") and r.get("first") and r["t1"] > r["first"] else None
        total_in = r.get("in", 0) + r.get("cr", 0) + r.get("cw", 0)
        rows.append({"model": r.get("model"), "who": r.get("who"), "in": r.get("in", 0), "cr": r.get("cr", 0),
                     "cw": r.get("cw", 0), "w1h": r.get("w1h"), "out": r.get("out", 0), "cost": round(sum(pr.values()), 8),
                     "hit": round(r.get("cr", 0) / total_in, 3) if total_in else None,
                     "ttft": round(ttft, 2) if ttft is not None else None,
                     "tps": round(r.get("out", 0) / gen, 1) if gen else None, "stop": r.get("stop")})
    def avg(key: str):
        vals = [r[key] for r in rows if r[key] is not None]
        return round(sum(vals) / len(vals), 2) if vals else None
    # 主模型、帮手各多少次、平均首字和速度都按全部请求算（以前前端只拿到最后 80 行，超过 80 次时算错，“+”号还加反了）
    return {"rows": rows[-keep:], "count": len(rows), "helpers": sum(1 for r in rows if r["who"] == "helper"),
            "ttft_avg": avg("ttft"), "tps_avg": avg("tps"),
            "parts": {k: round(v, 8) for k, v in parts.items()}, "saved": round(saved, 8)}


def queue_label(q: dict) -> str:
    """排队那一栏显示的字（取消排队时也按它来对：前面那条刚发出去、位置变了也不会删错）。"""
    if q.get("goal") and not q.get("display"):
        cmd, rest = goal_display(str(q.get("text") or "")).split(" ", 1)
        return f"{cmd} " + short_mid(rest, 59 - len(cmd))
    return short_mid(q.get("display") or q.get("text") or _t("（文件）"), 60)


def with_files(text: str, files: list[str] | None) -> str:
    """发给模型的话：带了文件就在后面写明。"""
    return text + ("\n\n（我上传了这些文件，都在 workspace 里：" + "、".join(files) + "）" if files else "")


def goal_with_notes(g: dict) -> str:
    """给验收员看的目标：你中途插话改过要求的，一起给它（不然按原来的要求判“没完成”）。"""
    notes = g.get("notes") or []
    return g["text"] + ("\n\n干活途中用户又补充了（和上面冲突时以补充的为准）：\n" + "\n".join(f"- {n}" for n in notes) if notes else "")


def find_queued(queue: list[dict], m: dict) -> int:
    """网页点的是排队里的哪一条：前面那条刚发出去、位置变了就按显示的字找。找不到返回 -1。"""
    try:
        i = int(m.get("idx", -1))
    except (TypeError, ValueError):
        i = -1
    shown, labels = str(m.get("text") or ""), [queue_label(q) for q in queue]
    if shown and not (0 <= i < len(labels) and labels[i] == shown):
        i = labels.index(shown) if shown in labels else -1
    return i if 0 <= i < len(queue) else -1


def dropped_note(items: list[dict]) -> str:
    """到了花费上限、排着的事不做了：写清楚是哪几件，第二天好重新发（以前只说“排队的 2 条”）。"""
    if not items:
        return ""
    names = "；".join(queue_label(q) for q in items[:5]) + (_t('……共 {0} 件', len(items)) if len(items) > 5 else "")
    return _t('排队的 {0} 件事先不做了：{1}。之后可以重新发。', len(items), names)


GOAL_STATUS_CN = {"done": _t("完成"), "budget": _t("花到上限停下"), "stalled": _t("卡住停下"), "stopped": _t("停下了"), "waiting": _t("在等你回答"),
                  "active": _t("没做完")}


def usd(v: float) -> str:
    """金额：不到 1 美分的也显示出来（以前一律两位小数，便宜的目标都显示成 $0.00）。"""
    v = float(v or 0)
    return f"${v:.2f}" if v >= 0.1 or v == 0 else f"${v:.3f}" if v >= 0.01 else f"${v:.4f}"


def next_midnight() -> float:
    """今晚零点（多留半分钟）：每日上限从这时起重新算"""
    return dt.datetime.combine(dt.date.today() + dt.timedelta(days=1), dt.time(0, 0, 30)).timestamp()


def resume_why(p: dict) -> str:
    """告诉模型为什么断的（发给模型的话，不翻译）。"""
    if p["kind"] == "crash":
        return "电脑或程序中途突然关掉了。最后几步可能只做了一半：先看看文件和程序现在是什么样，别假设已经做完。"
    return f"{p['why'] or '网络或服务器出了问题'}，中途断了，现在恢复了。"


def goal_outcome(r: dict) -> str:
    """一个目标的结果：完成（已核对）/ 花到上限停下（已写出 output/a.md 等 2 个文件）……"""
    # not_started：一步也没做就停了（2026-12-12 起按标记认；以前的记录里只有中文原因，照旧认“没有开始”）
    if r.get("not_started") or "没有开始" in str(r.get("reason") or ""):
        return _t("没开始")          # 一开始就被花费上限拦下、或准备时被停止：以前写成“停下了（约 $0.00）”
    text = GOAL_STATUS_CN.get(r.get("status"), _t("没开始"))
    if r.get("status") == "done" and r.get("verify") in VERIFY_CN and r.get("verify") != "running":
        text += _t("，") + VERIFY_CN[r['verify']]
    elif r.get("status") != "done" and r.get("files"):
        n = r.get("files_n") or len(r["files"])
        text += _t('，已写出 {0}', r['files'][0]) + (_t(' 等 {0} 个文件', n) if n > 1 else "")
    return text


def written_files(changed: list[str]) -> list[str]:
    """snapshots.changed_files 的结果里新建、修改的文件路径（不要删除的、不要“另外还有”）。"""
    out = []
    for c in changed:
        if c.startswith(("新建 ", "修改 ")):
            out.append(re.sub(r"（[\d,]+ 字节）$", "", c[3:]).strip())   # 只去掉结尾的大小：文件名里本身有全角括号（报告（终稿）.docx）的照样完整
    return out


def queue_summary(recs: list[dict]) -> str:
    """一串排队的目标都处理完了：每个的结果和花费，写成一条提示。"""
    done = sum(r.get("status") == "done" for r in recs)
    total = sum(r.get("cost") or 0 for r in recs)
    items = _t("；").join(_t('{0}. {1}：{2}（约 {3}）', i, short_mid(shown_goal(r.get('text') or ''), 36), goal_outcome(r), usd(r.get('cost') or 0)) for i, r in enumerate(recs, 1))
    return (_t('排队的 {0} 个目标处理完了：{1} 个完成，一共约 {2}。{3}。每个目标都在左边历史列表里各自的对话中。', len(recs), done, usd(total), items))


def similar(a: str, b: str) -> bool:
    return bool(a and b) and difflib.SequenceMatcher(None, a, b).ratio() > 0.6


def result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(x.get("text", "")) for x in content if isinstance(x, dict))
    return ""


def plan_on_create(plan: dict, pending: dict, tool_id: str, content) -> None:
    """任务清单：TaskCreate 的结果里有编号（Task #3 created…），记下这一项。"""
    info = pending.pop(tool_id, None)
    m = TASK_CREATED.search(result_text(content))
    if info and m:
        plan[m.group(1)] = {"id": m.group(1), "subject": info["subject"], "active": info["active"], "status": "pending"}


def plan_on_update(plan: dict, inp: dict) -> None:
    tid = str(inp.get("taskId") or inp.get("id") or "")
    if tid in plan:
        if inp.get("status") in ("pending", "in_progress", "completed"):
            plan[tid]["status"] = inp["status"]
        elif inp.get("status") == "deleted":
            plan.pop(tid)
            return
        if inp.get("subject"):
            plan[tid]["subject"] = inp["subject"]
        if inp.get("activeForm"):
            plan[tid]["active"] = inp["activeForm"]


TYPED_COMMAND = re.compile(r"\s*<command-name>(/[\w:.-]+)</command-name>.*?<command-args>(.*)</command-args>\s*", re.S)
# 程序自己发的（压缩）、只改设置的命令：不是你说的话，重新打开对话时不显示
QUIET_COMMANDS = {"/compact", "/clear", "/context", "/cost", "/model", "/effort"}
FILES_NOTE = re.compile(r"\s*（我上传了这些文件，都在 workspace 里：([^\n]*)）\s*\Z")


def typed_command(text: str) -> str:
    """Claude 程序自己认得的命令（比如它自带的 /goal），记录里包着一层标签：还原成你打的那句。不是就返回空字符串。
    以前这种一律不显示：重新打开目标对话，你写的目标整段不见，侧栏标题也只剩“/goal”（2026-12-30，真实的 6 个对话都这样）。"""
    m = TYPED_COMMAND.fullmatch(text or "")
    return f"{m.group(1)} {m.group(2).strip()}".strip() if m and m.group(1).lower() not in QUIET_COMMANDS else ""


def split_files(text: str) -> tuple[str, list[str]]:
    """发给模型的话 → 你打的字、带的附件（with_files 反过来）。重新打开时附件照样显示成小标签，不是一句内部说明。"""
    m = FILES_NOTE.search(text or "")
    return (text[:m.start()], [f for f in m.group(1).split("、") if f]) if m else (text, [])


def clean_user_text(text: str) -> str:
    t = typed_command(text) or (text or "").strip()
    if t.startswith("<") or t.startswith("[Request interrupted") or t.startswith("Caveat:"):
        return ""
    return t


# ---------------------------------------------------------------------------
# 对话：整个程序同一时间只跑一个对话，所有打开的窗口看到的是同一份内容
# ---------------------------------------------------------------------------

class Runner:
    job = None      # 沙盒里的 Claude 程序所在的“作业”（sandbox.contain）
    saving = False  # 这一轮说完了，正在存档
    fail_until, fail_limit = 0.0, ""      # 因为上限停下的：几时恢复；是哪种上限（console：Anthropic 那边的；day：你设的每日上限）
    paused: dict | None = None    # 没做完、等着接着做的事（recovery.py）：断网停下的到时间自动接着做，死机断掉的等你点
    frozen = False                # 程序正在退出：磁盘上记的“没做完的事”不再动
    probing = False
    fail = ""                     # 这一轮是因为断网、服务器繁忙停下的：原因
    turn_open = False             # 一轮正在做（还没收尾）
    moved = False                 # 这一轮有没有进展（至少完成过一次模型请求）
    origin: dict | None = None    # 正在“接着做”的那一轮，最早你说的是什么
    tries = total_tries = 0       # 连续几次自动接着做都没有进展；这件事一共自动接着做了几次
    saved_at = 0.0                # 上次把“没做完的事”记到磁盘的时间

    def __init__(self) -> None:
        self.s = load_settings()
        self.model = self.s["main_model"]
        self.effort = self.s["main_effort"]
        self.clients: set[web.WebSocketResponse] = set()
        self.client: ClaudeSDKClient | None = None
        self.busy = False
        self.task: asyncio.Task | None = None
        self.queue: list[dict] = []       # Agent 忙的时候你发的消息，排队等着
        self.connect_lock = asyncio.Lock()
        self.closing: dict[asyncio.Task, str | None] = {}     # 正在后台退出的旧程序 → 它是哪个对话的
        self.client_params: tuple | None = None   # 当前 Agent 进程是用什么设置启动的
        self._tasks: set[asyncio.Task] = set()
        self.shot_cancel = False
        self.model_before_goal: str | None = None   # 目标按设置换了模型：做完换回这个
        self.queue_run: list[dict] | None = None    # 一串排队目标的结果（全部处理完时贴汇总）
        self.user_stopped = False                   # 这一轮是你点了停止（目标花到预算自己停的不算）
        self.reset_state()

    def goal_record(self) -> dict:
        """一串排队的目标里，刚结束的这个：目标、结果、这个目标花了多少。
        花费用目标自己记的（含核对）：以前用整个对话的累计，在聊过一阵的对话里开的第一个目标会把之前聊天的钱也算进去"""
        g = self.goal or {}
        cost = g.get("spent") if g.get("spent") is not None else self.cost_offset + self.cost_seen
        return {"text": g.get("text", ""), "status": g.get("status", ""), "cost": round(cost, 5),
                "verify": g.get("verify"), "files": g.get("files"), "files_n": g.get("files_n"), "reason": g.get("reason", ""),
                "not_started": bool(g.get("not_started"))}

    def reset_state(self, session_id: str | None = None, keep_queue: bool = False) -> None:
        """keep_queue：排队的目标接着在新对话里做时，队列和做完的记录留着；你自己换对话时都清掉。"""
        if not keep_queue:
            self.queue.clear()          # 换对话时不带上一段对话里排队的消息
            self.queue_run = None
        self.session_id = session_id
        self.title = ""
        self.items: list[dict] = []
        self.cost_seen = 0.0           # 当前 Agent 进程报告的累计花费
        self.cost_offset = 0.0         # 之前进程（换思考强度、断线重连）已经花掉的
        self.model_prev: dict = {}      # SDK 报告的按模型累计用量（用来算每轮增量）
        self.turn = 0
        self.nudged = False
        self.pending: dict[str, tuple[asyncio.Future, int]] = {}
        self.tool_idx: dict[str, int] = {}
        self.stream_q: list[int] = []
        self.context_tokens = 0
        self.compact_point: int | None = None   # Claude 程序报的“到多少自动压缩”（get_context_usage）；还没问到时是 None
        self.interrupted = False
        self.result_seen = False
        self.result_ok = False
        self.first_display = ""
        self.pending_title: str | None = None
        self.untitled: str | None = None      # 还没起成标题：用这句话起，成了就清掉
        self.resumed = session_id is not None
        self.think_idx: int | None = None
        self.msg_block = ""                 # 这条回复里上一块是什么（思考 / 文字 / 工具）
        self.msg_thinks: list[int] = []     # 这条回复里的思考是第几条
        self.live_cost = 0.0                  # 本轮实时估算的花费（从流式数据算）
        self.live_streams: dict[str, dict] = {}
        self.live_reqs: list[dict] = []       # 本轮每一次模型请求的明细（主模型和帮手的都算）
        self.live_ids: set[str] = set()       # 已经从流式数据算过钱的请求编号
        self.live_sub: dict[str, float] = {}  # 帮手的请求（没有流式数据）按完整消息算过多少钱
        self.sub_keys: dict[tuple, str] = {}  # 帮手请求输入那一侧的 token 数 → 请求编号（认出结果里的最后一次请求）
        self.retry_idx: int | None = None     # 本轮“服务器繁忙，正在重试”那条提示
        # 正在换对话（新对话 / 打开历史）。换对话本身也会调用这里：保留原来的值，不在这里清掉。
        # 2026-12-09 定时审查发现：以前打开历史时这里提前清掉了标记，读历史那几秒里另一个窗口发话、预启动、删除都被放行，
        # “已花”显示成两倍、发的话从界面上消失
        self.switching = getattr(self, "switching", False)
        # 闲置压缩用：上一轮结束的时间、上一轮最后一次主对话请求的真实上下文大小（按账单算的，比估算准）
        self.last_active = 0.0
        self.last_ctx = 0
        self.cache_at = 0.0                   # 缓存从什么时候算起：上一次主对话请求开始的时间（续过就是续的时间）
        self.keep_done = 0                    # 上一轮以后续了几次缓存
        self.keep_ok = False                  # 上一轮是正常的一轮，可以续
        self.keep_retry = 0.0                 # 没续成（网络、繁忙）：这个时间以后再试
        if keyproxy.ACTIVE is not None:
            keyproxy.ACTIVE.kept = None       # 换了对话：上一个对话的请求不留着
        self.steer_sent: list[dict] = []      # 插的话：已经交给 Claude 程序、它还没回“收到”的
        self.idle_armed = False               # 上一轮是正常的一轮（不是压缩），可以在闲置时压缩一次
        self.idle_run: dict | None = None     # 正在做的闲置压缩（压缩前多大、用的模型）
        self.compact_post: int | None = None  # 最近一次压缩后剩多少 token
        self.compact_items: list[int] = []     # 这一轮加的压缩分界线（位置）
        self.turn_kind = "normal"
        self.last_turn_cost = 0.0
        # 主对话缓存只保留 5 分钟：只用于“后面还排着目标”的目标。它做完会马上换到新对话做下一个，
        # 这个对话的缓存反正用不上了，写缓存按 1.25 倍而不是 2 倍收（实测昨天的自动任务能省约 18%）
        self.short_cache = False
        self.checkers = 0                     # 这一轮派了几次核对员
        self.checker_ids: set[str] = set()    # 这一轮派核对员的那几次调用；结果回来几个记在 checkers_back
        self.reports: set[str] = set()        # 已经交了结果的是哪几次
        self.checkers_back = 0
        self.silent_tools = 0                 # 上次跟用户说话以来，主 agent 调了几次工具
        self.nudges = 0                       # 本轮已经提醒它说进展几次了
        self.turn_started = 0.0
        self.quiet_since = 0.0        # 服务器从什么时候起没有任何回应（不到 QUIET_AFTER 秒是 0）
        self.cmd_watch: tuple | None = None   # 正在跑的命令：（是哪几条, quiet.Watch）
        self.stuck: dict | None = None        # 半天没动静的那条命令，页面上问你要不要停掉这一步
        self.keep_waiting: tuple = ()         # 你点过“继续等”的那几条
        self.step_note = ""                   # 这一步被停掉了：跟着结果告诉 Agent 为什么
        self.step_ids: set[str] = set()       # 说的是哪几条命令（帮手的命令，要说给帮手听，别说给主 Agent）
        self.last_live_emit = 0.0
        self.last_cap_check = 0.0             # 这一轮里上次按实时花费查每月 / 每日上限的时间
        self.cap_idx: int | None = None       # “花到上限了”那条说明在第几条
        self.cap_stop_sent = False            # 这一轮已经因为每月 / 每日上限停过了
        self.turn_cap: float | None = None    # 这一轮最多花多少（你在输入框下面定的；目标用目标预算，不用它）
        self.next_cap: float | None = None    # 下一轮的：开始前放在这里，开始时用掉
        self.goal_in_turn = False             # 这一轮是不是目标的一轮
        self.hold_at, self.holds = 0.0, 0     # 服务器繁忙：从什么时候开始等的、等了几次（wait_out）
        self.swapped = ""                     # 这一轮里 Claude 程序换成了哪个备用模型（说过一次就不再说）
        self.money_level = -1                 # 花费提醒说到第几档了（MONEY_NOTES）
        self.goal: dict | None = None         # /goal 的目标和进度
        self.plan: dict[str, dict] = {}       # Agent 的任务清单（计划）
        self.planning = False                 # /plan：先出方案，批准后才动手
        self.task_pending: dict[str, dict] = {}
        self.last_turn: tuple | None = None   # 用于“重试”

    # ---- 推送给页面 ----
    async def emit(self, payload: dict, only: web.WebSocketResponse | None = None) -> None:
        data = json.dumps(payload, ensure_ascii=False)
        for ws in ([only] if only else list(self.clients)):
            try:
                await ws.send_str(data)
            except Exception:
                self.clients.discard(ws)

    async def add(self, item: dict) -> int:
        self.items.append(item)
        idx = len(self.items) - 1
        await self.emit({"op": "add", "idx": idx, "item": item})
        return idx

    async def update(self, idx: int, **patch) -> None:
        self.items[idx].update(patch)
        await self.emit({"op": "update", "idx": idx, "patch": patch})

    async def fill_compact_summary(self, idxs: list[int], sid: str) -> None:
        """这一轮压缩过：从对话记录里取出压缩时写的总结，放进分界线（SDK 的消息里不带总结的文字）。
        一轮里只压缩一次是常态；万一压了两次，只有最后一条拿得到（前面那条重新打开对话时会补上）。"""
        text = (await asyncio.to_thread(latest_compact_summary, sid)).strip()
        idx = idxs[-1]
        if not text or sid != self.session_id or idx >= len(self.items) or self.items[idx].get("kind") != "compacted":
            return          # 这期间换了对话、清了屏：不往别的对话里塞
        await self.update(idx, summary=text, html=render_md(text))

    async def notice(self, level: str, text: str, action: str | None = None, **extra) -> int:
        """extra：按钮要用的东西，比如 send_text（点了就替你发这句话）、send_cmd（点了就替你执行这条 / 命令）。"""
        return await self.add({"kind": "notice", "level": level, "text": text, "action": action, **extra})

    async def toast(self, ws, text: str, level: str = "info") -> None:
        await self.emit({"op": "toast", "text": text, "level": level}, only=ws)

    def meta(self) -> dict:
        return {
            "session_id": self.session_id, "title": self.title, "busy": self.busy, "model": self.model,
            "context_tokens": self.context_tokens, "compact_at": self.s["compact_at"],
            "compact_point": self.compact_point if self.compact_point and self.compact_point <= self.s["compact_at"] else None,
            "nudge_at": CONTEXT_NUDGE_TOKENS, "session_cost": round(self.cost_offset + self.cost_seen, 4),
            "effort": self.effort, "version": STARTED, "cache_write_mult": cache_write_mult(),
            "budget": self.s["budget"], "cycle": {**cycle_info(), "daily_cap": self.s.get("daily_cap") or 0},
            "has_key": bool(self.s["api_key"]),
            "approval_mode": self.s["approval_mode"],
            "workspace": {"name": WS_NAME, "path": str(WORKSPACE), "custom": CUSTOM_WS, "snap": snapshots.available()},
            "queue": [queue_label(q) for q in self.queue],
            "queue_items": [{"label": queue_label(q), "steer": bool(q.get("steer")), "goal": bool(q.get("goal")),
                             # 能放回输入框改的：只有字、没带文件、不是 /review 这类命令
                             "text": q["text"] if not (q.get("files") or q.get("display") or q.get("goal")) else ""}
                            for q in self.queue],
            "steering": [queue_label(q) for q in self.steer_sent], "can_retry": bool(self.last_turn),
            "goal": self.goal and {**self.goal, "shown": shown_goal(self.goal.get("text") or "")},
            "plan": list(self.plan.values()), "planning": self.planning,
            "turn_started": self.turn_started if self.busy else 0,
            "quiet_since": self.quiet_since if self.busy else 0, "saving": self.busy and self.saving,
            "stuck": self.stuck if self.busy else None,
            # 这一轮的结果到了、钱已经记进账本：不再报“进行中”的钱（以前收尾、核对那几秒里额度和目标条把这一轮算两遍，
            # 2026-12-05 审查发现）。self.live_cost 本身不清零，finish_verify 还要用它算核对花了多少
            "live_cost": 0.0 if self.result_seen else round(self.live_cost, 5),
            "turn_cap": self.turn_cap if self.busy else None,
            "context_sizes": list(CONTEXT_SIZES), "idle_compact": self.s.get("idle_compact", True),
            "idle_possible": bool(self.s.get("cache_1h", True)), "idle_min": self.s.get("idle_compact_min", 50000),
            "idle_at": self.idle_compact_at() * 1000 if self.idle_candidate() else 0,
            "cache_until": round(self.cache_until() * 1000), "cache_keep": self.keep_hours(),
            "last_ctx": self.last_ctx, "resume": self.paused_meta(),
            "update": update_meta(),
        }

    async def emit_meta(self) -> None:
        await self.emit({"op": "meta", "meta": self.meta()})

    def snapshot(self) -> dict:
        return {"op": "reset", "items": self.items, "meta": self.meta()}

    def bg(self, coro) -> asyncio.Task:
        """启动后台小任务，并留住引用（否则可能被回收）。"""
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def wanted_params(self) -> tuple:
        # 花费上限和日期也算在内：Claude 程序的上限是连接时按“还剩多少”定的，
        # 改了上限、或者过了午夜（每日额度重新算），下一句话就重新连接、拿新的额度（接着同一个对话）
        # key 只放摘要：这组参数万一被打印、记进日志，也不会露出 key 本身
        key_id = hashlib.sha256(self.s["api_key"].encode("utf-8")).hexdigest()[:16] if self.s["api_key"] else ""
        # 上下文大小也在内：切换后下一句话按新的上限重新连接（接着同一个对话，缓存不受影响）
        return (self.model, self.effort, self.planning, key_id, self.s["approval_mode"],
                self.s["browser"], self.s.get("docs_mcp"), self.s["budget"], self.s["monthly_cap"],
                self.s.get("daily_cap"), dt.date.today().isoformat(), self.s["compact_at"], self.short_cache,
                # “更多设置”里的帮手、核对员、备用模型和 1 小时缓存：Claude 程序连接时才拿到。以前改了不重连，
                # 界面这边已经按新的核对员算派几个、要剩多少钱，实际跑的还是旧的
                *(self.s.get(k) for k in ("checker_model", "deep_checker_model", "scout_model", "researcher_model",
                                          "worker_model", "fallback_model", "reviewer_model", "cache_1h", "sandbox")))

    def params_with_approval(self) -> tuple | None:
        """Claude 程序那边只是切换了审批模式：连接参数里只更新这一项。以前整组换成“想要的”，
        别的还没生效的改动（上下文大小、花费上限、过了午夜的每日额度……）就被当成已经生效，不再重新连接了。"""
        if self.client_params is None:
            return None
        p = list(self.client_params)
        p[APPROVAL_IDX] = self.s["approval_mode"]
        return tuple(p)

    # ---- Agent 进程 ----
    async def ensure_client(self) -> None:
        async with self.connect_lock:
            # 预先启动期间你换了模型、思考强度、key 或方案模式：用新设置重新连接（接着同一个对话）
            if self.client and (self.client_params != self.wanted_params() or await asyncio.to_thread(self.budget_stale)):
                await self._close()
            if not self.client:
                await self._connect()

    async def wait_sandbox(self) -> None:
        """安全沙盒第一次要把工作文件夹里已有的文件都改一遍标记（后台线程，大文件夹要几十秒）：连 Claude 程序前等它做完。
        没准备好（比如文件夹在不支持的磁盘上）就不启动，抛 SandboxNotReady：不悄悄退回不进沙盒的方式"""
        task = SANDBOX_TASK
        if task is None:
            return
        if not task.done():
            await asyncio.wait([task], timeout=2)
        if not task.done():
            await self.notice("info", _t("第一次开启安全沙盒：正在给工作文件夹设置权限，稍等一会儿（只有这一次）。"))
            await asyncio.shield(task)
        # 沙盒开着却没准备好：不启动 Agent（以前退回不进沙盒照样跑，只提示一句——安全上退了一步却还在干活）。
        # 你在 设置 → 更多设置 里把沙盒关掉，就是你自己选的按原来的方式跑
        if not sandbox.STATE.get("ok"):
            raise SandboxNotReady(sandbox.STATE.get("problem") or _t("安全沙盒没准备好"))
        if keyproxy.ACTIVE is None:
            raise SandboxNotReady(_t("本机 key 转发没启动起来"))

    async def warm(self) -> None:
        """你开始打字时，提前把 Agent 程序启动好，第一句回得更快（启动不花钱）。"""
        # 正在打开历史对话时不预先启动：以前这时连上，起点按 0 算，“已花”会算成两倍（审查时实测 $5.3 显示成 $10.3）
        if self.client or self.busy or self.switching or not self.s["api_key"] or self.connect_lock.locked():
            return
        try:
            await self.ensure_client()
        except Exception as e:  # noqa: BLE001
            log(f"warm: {e!r}")

    async def _connect(self) -> None:
        await self.wait_closed()          # 上一个对话的程序还在退出：等它写完记录再接着同一份记录往下写
        params = self.wanted_params()
        s = dict(self.s, cache_1h=False) if self.short_cache else self.s
        if s.get("sandbox", True):
            await self.wait_sandbox()
            # 别的程序重写过的密钥文件会丢掉标记（比如 Claude Code 重写 ~/.claude.json，2026-12-13 安全测试发现）：每次连之前再标一遍（很快）
            await asyncio.to_thread(sandbox.protect_user_secrets, SANDBOX_USER_SECRETS, log)
        await asyncio.to_thread(common.check_docs, s)
        if common.DOCS_DOWN:
            log("docs servers unreachable, skipped: " + ", ".join(f"{k} ({v})" for k, v in sorted(common.DOCS_DOWN.items())))
        opts = build_options(s, can_use_tool=self.can_use_tool, resume=self.session_id, stderr=log_stderr)
        # 单个对话的花费上限按整个对话算：重新连接时只给剩下的额度；也不超过这个月、今天剩下的额度
        # （一个 /goal 会在一轮里接着干好几次，中间不经过“发消息前检查”，这里兜底）
        # 先看对话记录里恢复出来的累计花费：本机账本少记过的话（强行结束、命令行版按 Ctrl+C），以多的那个为准，额度才不会给多
        old_total = self.cost_offset + self.cost_seen
        base = await asyncio.to_thread(ledger.restored_cost, self.session_id) if self.session_id else None
        given = await asyncio.to_thread(self.cli_budget_left, max(old_total, base[0]) if base else old_total)
        opts = dataclasses.replace(opts, max_budget_usd=given)
        fallback = None if opts.fallback_model == self.model else opts.fallback_model
        hooks = dict(opts.hooks or {})
        # 验收（Haiku 最多 40 秒，加上重试和查文件）可能超过默认的 60 秒：超时的话 Claude 程序会直接停，验收结果作废
        hooks["Stop"] = [HookMatcher(matcher=None, hooks=[self.on_stop], timeout=180)]
        hooks["PostToolUse"] = [HookMatcher(matcher=None, hooks=[self.on_post_tool])]
        hooks["PostToolUseFailure"] = [HookMatcher(matcher=None, hooks=[self.on_tool_failed])]
        if self.planning:
            opts = dataclasses.replace(opts, permission_mode="plan")
        opts = dataclasses.replace(opts, model=self.model, fallback_model=fallback, effort=self.effort,
                                   include_partial_messages=True, hooks=hooks,
                                   # 我们发的话它真的读进去时回报一声：插的话靠这个知道收到了没（handle 里的 on_steer_seen）
                                   extra_args={**(opts.extra_args or {}), "replay-user-messages": None})
        client = ClaudeSDKClient(options=opts)
        await client.connect()
        if opts.cli_path and keyproxy.ACTIVE is not None:
            # 本机 key 转发只认这个进程的连接：Agent 自己拿替身口令去用会被拒
            keyproxy.ACTIVE.allow(getattr(getattr(getattr(client, "_transport", None), "_process", None), "pid", None))
        if opts.cli_path:
            # 放进“作业”：Agent 启动的程序在对话结束时一起结束，也读不了剪贴板（sandbox.contain）
            sandbox.release(self.job)
            try:
                self.job = sandbox.contain(getattr(getattr(getattr(client, "_transport", None), "_process", None), "pid", None))
            except OSError as e:
                self.job = None
                log(f"sandbox job: {e!r}")
        else:
            # 没开沙盒：建一个不加限制的作业，只用来看手上的命令开了哪些程序、还有没有动静（watch_command）
            sandbox.release(self.job)
            try:
                self.job = quiet.track(getattr(getattr(getattr(client, "_transport", None), "_process", None), "pid", None))
            except Exception as e:  # noqa: BLE001
                self.job = None
                log(f"track job: {e!r}")
        self.client = client
        self.client_params = params
        # 接着旧对话时，新进程会从对话记录里恢复这个对话的累计花费，报告的累计数从那里接着加（实测）：
        # 以它为起点算每轮增量，不然之前的花费会再记一遍。没有恢复（新对话、或者以后版本不恢复）时，
        # 新进程从 0 开始，on_result 里“累计数变小就当成从 0 开始”的规则照样算对
        self.model_prev = {}
        if base:
            missing = await asyncio.to_thread(ledger.backfill_missing, "gui", self.session_id, base[0], self.model or "",
                                            float(s.get("budget") or 0))     # 最多按单个对话的上限补（2026-12-13 定时审查发现）
            if missing:
                log(f"backfill {self.session_id}: ${missing:.4f}")
                old_total = max(old_total, ledger.session_cost(self.session_id))
            self.cost_seen = base[0]
            self.cost_offset = max(0.0, old_total - base[0])     # 记录里没有的（比如强制停止时按估算补记的）
            ledger.model_deltas(self.model_prev, base[1])
        else:
            self.cost_offset = old_total
            self.cost_seen = 0.0
        self.cli_given, self.cli_seen0 = given, self.cost_seen      # 这个进程拿到多少额度、当时它报的累计是多少

    def budget_stale(self) -> bool:
        """Claude 程序手里的额度比现在真剩的多：连上以后别处又花了钱（命令行版、批量处理、按网页余额校准）。
        它只在连接时拿一次额度，不重连的话这一轮会按旧额度放行，能冲过每月、每日上限"""
        given = getattr(self, "cli_given", None)
        if given is None:
            return False
        its_left = given - (self.cost_seen - self.cli_seen0)
        return self.cli_budget_left() < its_left - 0.02

    def cli_budget_left(self, conv_spent: float | None = None) -> float:
        """交给 Claude 程序的花费上限：这个对话、这个月、今天剩下的额度里最少的那个（它自己会在到点时停下）。"""
        conv = self.cost_offset + self.cost_seen if conv_spent is None else conv_spent
        left = [self.s["budget"] - conv,
                self.s["monthly_cap"] - ledger.spent_this_cycle()]
        if self.s.get("daily_cap"):
            left.append(self.s["daily_cap"] - ledger.spent_today())
        return max(0.05, min(left))

    async def close_client(self, wait: bool = True) -> None:
        """wait=False：换对话时用。旧程序退出要约 1 秒，不用等它就能先把新对话显示出来（2026-12-30 实测）。"""
        async with self.connect_lock:      # 等正在进行的预先启动结束，再关掉
            await self._close(wait)

    async def _close(self, wait: bool = True) -> None:
        client, self.client = self.client, None
        self.client_params = None
        job, self.job = self.job, None
        if client or job:
            task = asyncio.create_task(self._shut(client, job))
            self.closing[task] = self.session_id
            task.add_done_callback(lambda t: self.closing.pop(t, None))
        if wait:
            await self.wait_closed()

    async def _shut(self, client, job) -> None:
        if client:
            try:
                await asyncio.wait_for(client.disconnect(), 15)
            except Exception as e:  # noqa: BLE001
                log(f"disconnect: {e!r}")
        sandbox.release(job)         # Agent 留在后台的程序（沙盒里的）一起结束

    async def wait_closed(self, sid: str | None = None) -> None:
        """等还在后台退出的旧程序真正结束：它退出时还会往对话记录里写几行。sid：只等这个对话的。"""
        tasks = [t for t, s in list(self.closing.items()) if sid is None or s == sid]
        if tasks:
            await asyncio.wait(tasks)

    # ---- 页面发来的操作 ----
    # 换对话的过程中要等好几步（关掉旧的 Claude 程序、读历史）：这段时间标记“正在切换”，
    # 另一个窗口这时发来的消息不会开始新任务（以前会开始，然后被这边的“清空”抹掉）
    def forget_goal_model(self) -> None:
        """你自己换了对话：目标临时换的模型不再带过去，换回原来的（以前新对话还停在目标用的模型上）。"""
        if self.model_before_goal:
            self.model, self.model_before_goal = self.model_before_goal, None

    async def new_chat(self, keep_queue: bool = False) -> None:
        prev, self.switching = self.switching, True   # 别的操作里顺带调用时，不提前清掉外面的标记
        try:
            await self.close_client(wait=False)
            self.leave_paused()
            if not keep_queue:
                self.forget_goal_model()
            dropped = [] if keep_queue else list(self.queue)
            self.reset_state(keep_queue=keep_queue)
            await self.emit(self.snapshot())
            await self.note_dropped(dropped)
        finally:
            self.switching = prev

    def leave_paused(self) -> None:
        """等着自动接着做的时候，你去看别的对话了：不自动把你拉回去，改成等你点。"""
        if self.paused is not None and self.paused["kind"] == "auto":
            self.paused["kind"] = "later"

    async def note_dropped(self, dropped: list[dict]) -> None:
        """你自己换了对话，排着的事（比如目标在等你回答时排的下一个目标）不带过去：说一声是哪几件（以前悄悄清掉）。"""
        if dropped:
            await self.notice("info", _t("换了对话，") + dropped_note(dropped))

    async def open_session(self, sid: str, ws=None) -> None:
        prev, self.switching = self.switching, True
        try:
            try:
                info = await asyncio.to_thread(get_session_info, sid, str(WORKSPACE))
            except Exception:  # noqa: BLE001   读不了信息：照旧打开
                log(traceback.format_exc())
                info = False
            if info is None:
                # 另一个窗口已经删掉了：不切过去（以前切到一个不存在的对话，空白一片，下一句话还会出错，2026-12-05 审查发现）
                if ws is not None:
                    await self.toast(ws, SESSION_GONE, "error")
                await self.emit({"op": "sessions_changed"})
                return
            await self.close_client(wait=False)
            self.leave_paused()
            await self.wait_closed(sid)       # 刚离开又点回来的对话：它的记录还在写，等写完再读
            self.forget_goal_model()
            dropped = list(self.queue)
            self.reset_state(sid)
            self.items, self.plan = await asyncio.to_thread(history_items, sid)
            if info:
                self.title = session_title(info)
                if not info.custom_title:      # 以前没起成标题的（那时额度用完、断网）：下一轮做完补上
                    self.untitled = next((x.get("text") for x in self.items if x.get("kind") == "user"), None)
            # 上下文大小按记录里最后一次请求估：以前打开后显示 0，在很长的旧对话里换模型也不提醒“缓存要重写、多花钱”
            self.context_tokens = HIST_CTX.pop(sid, 0)
            self.cost_offset = await asyncio.to_thread(ledger.session_cost, sid)   # 这个对话之前已经花的
            await self.emit(self.snapshot())
            await self.note_dropped(dropped)
        finally:
            self.switching = prev

    def start_job(self, coro) -> None:
        self.busy = True
        self.task = asyncio.create_task(self._job(coro))

    async def watch_quiet(self) -> None:
        """服务器很久没有任何回应（连心跳都没有）时告诉页面：以前断线了也只显示“思考中”，看不出是在想还是卡住了。"""
        while True:
            await asyncio.sleep(5)
            await self.watch_command()
            at = keyproxy.ACTIVE.quiet_since() if keyproxy.ACTIVE else None
            at = at if at and time.time() - at >= QUIET_AFTER else 0.0
            if at != self.quiet_since:
                self.quiet_since = at
                await self.emit_meta()
            if time.time() - self.saved_at >= JOURNAL_EVERY:
                await self.sync_journal()

    async def watch_command(self) -> None:
        """手上的命令半天没动静（程序做完了不退出、在等一个不会来的东西）：先在页面上说一声，你可以只停这一步；
        没人管就到点自动停，免得像 2027-01-01 那次一样干等 15 分钟。停的只是这条命令，Agent 会接着做。"""
        run = [(tid, self.items[i]) for tid, i in list(self.tool_idx.items()) if i < len(self.items)
               and self.items[i].get("status") == "running" and self.items[i].get("name") in ("Bash", "PowerShell")]
        key = tuple(tid for tid, _ in run)
        pid = getattr(getattr(getattr(self.client, "_transport", None), "_process", None), "pid", None)
        if not run or not pid or any(quiet.WAITS.search(str(it.get("detail") or "")) for _, it in run):
            self.cmd_watch = None
        elif not self.cmd_watch or self.cmd_watch[0] != key:
            self.cmd_watch = (key, quiet.Watch(pid, min(it.get("t0") or time.time() * 1000 for _, it in run) / 1000, self.job))
        secs = 0.0
        if self.cmd_watch:
            try:
                secs = await asyncio.to_thread(self.cmd_watch[1].look)
            except Exception:  # noqa: BLE001      查不了就当没这回事，不影响干活
                log(traceback.format_exc())
        stuck = None
        if secs >= quiet.WARN:
            keep = key == self.keep_waiting
            if secs >= quiet.STOP and not keep:
                await self.stop_step(auto=True)
                return
            since = round((time.time() - secs) * 1000, -3)
            stuck = {"desc": short(str(run[0][1].get("desc") or ""), 120), "since": since, "keep": keep,
                     "until": 0 if keep else since + quiet.STOP * 1000}
        if (stuck and {**stuck, "since": 0, "until": 0}) != (self.stuck and {**self.stuck, "since": 0, "until": 0}):
            self.stuck = stuck
            await self.emit_meta()

    async def stop_step(self, auto: bool = False) -> None:
        """只停手上这条命令：停掉它开出来的程序，Agent 拿到结果接着做（“停止”会把整件事停下）。"""
        w = self.cmd_watch
        if not w or not self.busy:
            return
        mins = max(1, round((time.time() - w[1].quiet) / 60)) if w[1].quiet else 0
        self.step_note = (f"（程序说明：这条命令{f'有 {mins} 分钟没有任何动静（几乎不用处理器，也不读写文件）' if mins else '还没跑完'}，"
                          + ("程序把它停掉了。" if auto else "用户让程序把它停掉了。")
                          + "它要做的事可能早就做完了，只是没有退出：先看看该有的文件、输出在不在，在的话接着往下做。"
                          "要重跑就先弄清它为什么不退出，并把 timeout 设短一点。）")
        self.step_ids = set(w[0])
        self.cmd_watch, had = None, self.stuck
        self.stuck = None
        n = await asyncio.to_thread(w[1].stop)
        log(f"stop step: auto={auto} quiet={mins}min processes={n}")
        if not n:
            self.step_note = ""
            self.stuck = had
            return
        if auto:
            await self.notice("info", _t('这条命令 {0} 分钟没有动静，已经自动停掉这一步，Agent 会接着做。', mins))
        await self.emit_meta()

    async def _job(self, coro) -> None:
        watch = asyncio.create_task(self.watch_quiet())
        try:
            await coro
        except asyncio.CancelledError:
            await self.notice("error", _t("Agent 程序没有响应，已经强制停下。下一句话会重新连接（对话内容还在）。"))
        except Exception as e:  # noqa: BLE001
            log(traceback.format_exc())
            await self.notice("error", explain_exception(e))
        finally:
            watch.cancel()
            self.quiet_since = 0.0
            self.cmd_watch, self.stuck, self.keep_waiting, self.step_note = None, None, (), ""
            self.task = None
            try:
                await self.after_job()
            except Exception:  # noqa: BLE001
                # 收尾本身出了错：至少别让“正在干活”一直卡着（以前卡住以后，发什么都只是排队）
                log(traceback.format_exc())
                self.busy = False
                try:
                    await self.emit_meta()
                except Exception:  # noqa: BLE001
                    pass

    async def after_job(self) -> None:
        """一轮结束后的收尾：补记账、目标收尾、换回模型、接着做排队的下一件事。"""
        g = self.goal
        self.turn_open = False
        in_goal = bool(g and getattr(self, "goal_in_turn", False))
        if in_goal:
            await self.finish_verify()         # 没等到结算就断了：核对算没做完（先算核对花了多少，下面会清零实时花费）
        if not getattr(self, "result_seen", True) and self.live_cost > 0.0001:
            # 这一轮没等到结算就断了（强制停止、Claude 程序崩溃）：按实时估算记账，月度上限和对话上限都不会漏算
            est = round(self.live_cost, 6)
            self.cost_offset += est
            await asyncio.to_thread(ledger.record, "gui", self.session_id or "", est, {}, self.model or "")
            if in_goal:
                g["spent"] = round(g.get("spent", 0) + est, 5)    # 目标花了多少也算上（下次估钱用）
            self.live_cost = 0.0
        if await self.hold(g if in_goal else None):       # 断网、服务器繁忙：先不算结束，过一会儿自动接着做
            self.note_activity()
            await self.emit_meta()
            await self.emit({"op": "sessions_changed"})
            return
        if in_goal and g.get("status") == "active":
            # 没走到结算就结束了（崩溃、强制停止、没设 key）：目标标成停下。
            # 以前一直显示“进行中”，下一句普通的话也被当成目标来验收，模型也换不回来
            g["status"], g["reason"] = "stopped", (_t("被停止了") if self.user_stopped else _t("出错停下了"))
        if in_goal and g.get("status") not in ("active", "waiting"):
            try:
                await self.goal_ended(g)
            except Exception:  # noqa: BLE001
                log(traceback.format_exc())    # 记账出了错也要接着往下：换回模型、做排着的下一件事
        if self.user_stopped:
            self.queue.clear()      # 你点了停止：排着的也不做了（目标花到自己的预算停下不算，后面排着的照常做）
        self.note_activity()
        run, self.idle_run = self.idle_run, None
        if run is not None:
            await self.idle_report(run)
        await self.next_in_queue()
        await self.sync_journal()
        await self.emit_meta()
        await self.emit({"op": "sessions_changed"})

    # ---- 没做完的事：随时记在磁盘上，断了能接着做（recovery.py）----
    def journal(self) -> dict | None:
        """现在在做的、后面排着的；都没有就是 None。"""
        if not self.busy and not self.queue:
            return self.paused
        g = self.goal if self.busy and self.turn_open and getattr(self, "goal_in_turn", False) else None
        g = g if g and g.get("status") == "active" else None
        turn = None
        if self.busy and self.turn_open and not g:
            if self.planning:
                turn = {"plan": getattr(self, "plan_task", "")}
            elif self.turn_kind == "normal" and self.last_turn and not (self.goal and self.goal.get("status") == "done"
                                                                       and getattr(self, "goal_in_turn", False)):
                turn = {"prompt": self.last_turn[0], "display": self.last_turn[1], "files": self.last_turn[2] or []}
                if turn["prompt"].startswith(RESUME_HEAD) and self.origin:
                    turn = dict(self.origin)     # 接着做的途中又断了：记最早你说的那句，不记“接着做”
                turn.pop("cap", None)
                if self.turn_cap:                # 接着做时只给剩下的（断几次都是），至少够说清楚做到哪了
                    turn["cap"] = round(max(self.turn_cap - self.live_cost, self.turn_cap * 0.1, 0.1), 2)
        return {"kind": "running", "pid": os.getpid(), "sid": self.session_id or "", "title": self.title, "at": time.time(),
                "goal": dict(g) if g else None, "turn": turn, "why": "", "queue": [dict(q) for q in self.queue],
                "queue_run": self.queue_run, "model": self.model, "before": self.model_before_goal, "effort": self.effort,
                "live": 0.0 if self.result_seen or not self.busy else round(self.live_cost, 5),
                "tries": self.tries, "total": self.total_tries, "next": 0.0, "older": self.paused}

    async def sync_journal(self) -> None:
        if self.frozen:
            return
        self.saved_at, d = time.time(), self.journal()
        await asyncio.to_thread(recovery.save, d) if d else await asyncio.to_thread(recovery.clear)

    def load_unfinished(self) -> None:
        """启动时：上次没做完就断了的，问你要不要接着做；已经花掉、没来得及记账的钱先补记上。"""
        d = recovery.load()
        if d is None:
            return
        if d["live"] > 0.0001:
            ledger.record("gui", d["sid"], round(d["live"], 6), {}, d["model"])
            if d["goal"]:
                d["goal"]["spent"] = round(d["goal"]["spent"] + d["live"], 5)
            d["live"] = 0.0
        if not (d["goal"] or d["turn"] or d["queue"]):
            d = d["older"]                    # 断在收尾的时候：这件其实做完了，看看更早的那件
        if not d:
            recovery.clear()
            return
        d["kind"] = d["kind"] if d["kind"] == "crash" else "later" if d["kind"] in ("auto", "later") else "crash"
        self.paused = d
        recovery.save(d)
        log(f"unfinished: {d['kind']} {d['sid']} goal={bool(d['goal'])} queue={len(d['queue'])}")

    async def hold(self, g: dict | None) -> bool:
        """这一轮因为断网、服务器繁忙停下（Claude 程序自己重试 10 次还是不行）：以前就这么算了，半夜断一次网，
        整晚的活都停在那里。现在先不算结束，隔一会儿自动接着做；目标的预算、每日上限照样管着。"""
        why, self.fail = self.fail, ""
        until, self.fail_until = self.fail_until, 0.0
        limit, self.fail_limit = self.fail_limit, ""
        moved, self.moved = self.moved, False
        self.tries = 0 if moved else self.tries
        if (not why or self.user_stopped or (self.interrupted and limit != "day") or not self.s.get("auto_resume", True) or self.planning
                or self.turn_kind != "normal" or not self.last_turn or self.tries >= AUTO_TRIES or self.total_tries >= AUTO_TOTAL
                or (g and (g.get("status") not in (("active", "stopped", "budget") if limit == "day" else ("active", "stopped"))
                           or g.get("by_user")))):
            self.tries = self.total_tries = 0
            return False
        self.turn_open = True                # 按“正在做”的样子记下来
        if g:
            g["status"], g["reason"] = "active", ""
            g.pop("cut", None)
        d = self.journal()
        self.turn_open = False
        self.pause_with(d, why, until, limit)
        d.update(tries=self.tries + 1, total=self.total_tries + 1)
        if g:
            g["status"], g["reason"] = "paused", why
        said = False
        for i in range(len(self.items) - 1, -1, -1):       # “稍后再发一次”+“重试”按钮换成一句：恢复后会自动接着做
            it = self.items[i]
            if it.get("kind") == "user":
                break
            if it.get("kind") != "notice" or it.get("hidden"):
                continue
            if it.get("level") == "error" or (limit == "day" and it.get("level") == "tip" and not said):
                said = True
                if d["kind"] == "auto":
                    await self.update(i, level="tip", action=None, text=self.pause_text(d))
            elif it.get("label"):                          # “自动重试也没成，原因看下面”：下面那句已经说清楚了
                await self.update(i, hidden=True)
        if not said and limit:
            await self.notice("tip", self.pause_text(d))
        if not self.result_seen:             # 没走到结算（那里会存档）：把做到一半的改动先存上，算 Agent 的，不算成你的
            await asyncio.to_thread(snapshots.snapshot_agent_turn, self.turn, self.last_turn[0])
        await self.sync_journal()
        return True

    def pause_with(self, d: dict, why: str, until: float, limit: str) -> None:
        """记下“先停在这里”：断网这类隔一会儿看一次；到了上限的等它恢复，要等一天以上的不自动开始，等你点。"""
        now = time.time()
        soon = now + AUTO_WAIT[min(self.tries, len(AUTO_WAIT) - 1)]
        d.update(kind="auto" if until - now <= LIMIT_WAIT else "later", why=why, live=0.0, limit=limit, since=max(now, until),
                 cap=self.s.get("daily_cap"),
                 next=max(until + 60, soon) if until and limit != "day" else until or soon)
        self.paused, self.queue, self.queue_run, self.busy = d, [], None, False
        log(f"{d['kind']} resume in {round(d['next'] - now)}s: {why} (try {d.get('tries', 0) + 1})")

    def pause_text(self, d: dict) -> str:
        if d["limit"] == "day":
            return _t("{0}，先停在这里。过了零点会自动接着做，排着的也都留着。想现在就接着做，在设置里调高每日上限就行。", d["why"])
        if d["limit"]:
            return _t("{0}，先停在这里。{1} 恢复，到时候会自动接着做，不用守着。想现在就接着做：在 {2} 调高上限，再点上面的“现在就试”。",
                      d["why"], common.clock_time(d["next"] - 60), common.LIMITS_URL)
        return _t("{0}，先停在这里。恢复以后会自动接着做，不用守着。", d["why"])

    def note_limit(self, text: str) -> None:
        """这一轮是被 Anthropic 那边的消费上限拦下的：记下几时恢复，收尾时先暂停（hold），不算“出错停下”。"""
        got = None if self.fail else common.spend_limit(text)
        if got and got[1]:
            self.fail, self.fail_until, self.fail_limit = got[0], got[1], "console"

    def note_day_cap(self, hit) -> None:
        """到了你设的每日上限：这一轮收尾时先暂停，过了零点自动接着做（以前就这么停了，还说“明天会自动恢复”）。"""
        if hit and hit[0] == "day":
            self.fail, self.fail_until, self.fail_limit = hit[2], next_midnight(), "day"

    def short_today(self) -> bool:
        """钱不够是因为今天已经花掉一些（过了零点就够了），不是每日上限本身就太低。"""
        return self.money_left(new_session=True)[0][1] == _t("今天的额度") and ledger.spent_today() > 0.01

    async def queue_until_tomorrow(self, first: dict, why: str) -> bool:
        """排着的下一个目标今天的钱不够了：整队留到零点以后再开始。以前嘴上说“留给明天”，其实整队丢掉了。"""
        if not self.s.get("auto_resume", True) or self.user_stopped:
            return False
        self.queue.insert(0, first)
        self.turn_open = False
        d = self.journal()
        self.tries = 0
        self.pause_with(d, why, next_midnight(), "day")
        await self.notice("tip", self.pause_text(d))
        await self.sync_journal()
        await self.emit_meta()
        return True

    def paused_meta(self) -> dict | None:
        p = self.paused
        if p is None:
            return None
        g, t = p["goal"], p["turn"] or {}
        text = (shown_goal(g["text"]) if g else t.get("display") or t.get("plan") or t.get("prompt")
                or (queue_label(p["queue"][0]) if p["queue"] else ""))
        return {"kind": p["kind"], "why": p["why"], "limit": p.get("limit") or "", "text": short(text, 200), "goal": bool(g), "last": round(p["at"] * 1000),
                "next": round(p["next"] * 1000), "queued": len(p["queue"]) - (0 if g or p["turn"] else 1),
                "spent": g.get("spent") if g else None, "here": bool(p["sid"]) and p["sid"] == self.session_id}

    def probe(self) -> bool:
        """现在连得上吗（只问一句模型列表，不花钱）。key、额度这类问题不算连不上：接着做，让它报出真正的原因。"""
        if not self.s["api_key"]:       # 没有 key 时发请求报的是“连不上”，会一直当成断网等下去：接着做，让它说清楚缺 key
            return True
        import anthropic
        try:
            common.api_client(self.s).with_options(timeout=15, max_retries=0).models.list(limit=1)
        except (anthropic.APIConnectionError, anthropic.InternalServerError, anthropic.RateLimitError):
            return False
        except anthropic.APIError:
            pass
        return True

    def waits_for_limit(self) -> bool:
        """正在等上限恢复，到时候会自己接着做（最多一天，见 LIMIT_WAIT）"""
        p = self.paused
        return p is not None and p["kind"] == "auto" and bool(p.get("limit")) and time.time() < p["next"]

    async def auto_tick(self) -> None:
        """到时间了：先看连不连得上，连得上就接着做；还不行就过一分钟再看，最多等 12 小时。"""
        p = self.paused
        if p is None or p["kind"] != "auto" or self.busy or self.switching or self.probing:
            return
        if p.get("limit") == "day":       # 每日上限：过了零点，或者你在设置里调高了，就接着做
            if time.time() < p["next"] and self.s.get("daily_cap") == p.get("cap"):
                return
            if await asyncio.to_thread(ledger.spend_cap_hit, self.s) or self.paused is not p or self.busy:
                return
            p["cap"] = self.s.get("daily_cap")      # 调高以后万一正好断网：按下面的间隔再试，不要每两秒试一次
        elif time.time() < p["next"]:
            return
        self.probing = True
        try:
            up = await asyncio.to_thread(self.probe)
        except Exception as e:  # noqa: BLE001
            log(f"probe: {e!r}")
            up = True
        finally:
            self.probing = False
        if self.paused is not p or p["kind"] != "auto" or self.busy or self.switching:
            return
        if up:
            try:
                await self.carry_on()
            except Exception:  # noqa: BLE001
                log(traceback.format_exc())
            return
        if time.time() - p.get("since", time.time()) > BUSY_GRACE:
            p["kind"] = "later"
        p["next"] = time.time() + 60
        await self.emit_meta()

    async def carry_on(self, ws=None) -> None:
        """接着做没做完的事：打开那个对话，目标、预算、排着的都放回去，再请它从断的地方接着干。"""
        if self.paused is None or self.busy:
            return
        p, queue, run = self.paused, self.queue, self.queue_run
        self.paused, self.busy = p.get("older"), True
        try:
            await self._carry_on(p, ws)
        except Exception:      # 没接上：放回去等你点（不再自动试，免得一直报错、一直显示“正在干活”）
            self.paused, self.queue, self.queue_run, self.busy = {**p, "kind": "later"}, queue, run, False
            await self.sync_journal()
            await self.emit_meta()
            raise

    async def _carry_on(self, p: dict, ws) -> None:
        if p["sid"] and p["sid"] != self.session_id:
            await self.open_session(p["sid"], ws)
            if self.session_id != p["sid"]:               # 那个对话已经删了
                self.busy = False
                await self.sync_journal()
                await self.emit_meta()
                return
        elif not p["sid"] and self.session_id:
            await self.new_chat()
        if p["model"] in MODEL_IDS and p["model"] != self.model:
            await self.set_model(p["model"])
        if p["effort"] in EFFORTS and p["effort"] != self.effort:
            await self.set_effort(p["effort"])
        self.queue, self.queue_run = p["queue"] + self.queue, p["queue_run"]
        self.tries, self.total_tries = p["tries"], p["total"]
        g, t = p["goal"], p["turn"]
        self.origin = t
        self.next_cap = cap_value(t.get("cap")) if t and not g else None
        if p["kind"] == "crash" and p["sid"]:             # 断之前改的文件算 Agent 的，不算成你的改动
            await asyncio.to_thread(snapshots.snapshot_agent_turn, 0, (g or {}).get("text") or p["title"] or "…")
        if g and p["before"] in MODEL_IDS:
            self.model_before_goal = p["before"]
        if not p["sid"] and (g or t):                     # 还没真正开始就断了：从头来
            if g:
                await self.start_goal(g["text"])
            elif t.get("plan"):
                await self.start_plan(t["plan"])
            else:
                self.start_job(self._turn(t["prompt"], display=t.get("display"), files=t.get("files")))
        elif g:
            self.goal = {**self.new_goal(g["text"], ""), **g, "status": "active", "reason": ""}
            if self.goal["spent"] >= self.goal["budget"] * 0.9:
                self.goal["budget"] = round(self.goal["spent"] + self.goal_share(g), 4)
            await self.emit_meta()
            if await self.cancelled_before_start(_t("接着做")):
                return
            self.start_job(self._turn(f"继续完成这个目标：{g['text']}\n上次停下的原因：{resume_why(p)}先确认还差什么，再接着做，做完自己验证。",
                                      display=_t("接着做")))
        elif t and t.get("plan"):
            await self.start_plan(t["plan"])
        elif t:
            self.start_job(self._turn(f"{RESUME_HEAD}{resume_why(p)}先看看上一件事做到哪了，再接着做完；已经做完就直接告诉我结果。）",
                                      display=_t("接着做")))
        else:                                             # 只剩排着的
            await self.next_in_queue()
            await self.sync_journal()
            await self.emit_meta()

    def take_over(self) -> None:
        """你在同一个对话里自己发了话：不再自动接着做。目标标成停下（可以点“继续目标”），排着的放回去。"""
        p = self.paused
        if p is None or not p["sid"] or p["sid"] != self.session_id:
            return
        self.paused, self.queue, self.queue_run = p.get("older"), p["queue"] + self.queue, p["queue_run"]
        if p["goal"]:
            self.goal = {**self.new_goal(p["goal"]["text"], ""), **p["goal"], "status": "stopped", "reason": p["why"] or _t("中途断了")}

    async def drop_paused(self) -> None:
        """你点了“不用了”：不再接着做；排着的也不做，说一声是哪几件。"""
        p = self.paused
        if p is None or self.busy:
            return
        self.paused = p.get("older")
        self.busy = True
        self.tries = self.total_tries = 0
        try:
            if self.goal and self.goal.get("status") == "paused":
                self.goal["status"], self.goal["reason"] = "stopped", p["why"] or _t("中途断了")
                await self.goal_ended(self.goal)
            if p["queue"]:
                await self.notice("info", dropped_note(p["queue"]).strip())
            self.queue_run = p["queue_run"]
            await self.next_in_queue()
        except Exception:  # noqa: BLE001
            log(traceback.format_exc())
            self.busy = False
        await self.sync_journal()
        await self.emit_meta()

    # ---- 目标的钱：开工前估够不够、验收后够不够核对、结束时记一笔 ----
    def money_left(self, extra: float = 0.0, new_session: bool = False) -> list[tuple[float, str]]:
        """还能花多少，从少到多排：（剩多少, 是哪个上限）。extra：这一轮还没记进账本的花费。"""
        out = [(self.s["monthly_cap"] - ledger.spent_this_cycle() - extra, _t("这个月的额度"))]
        if self.s.get("daily_cap"):
            out.append((self.s["daily_cap"] - ledger.spent_today() - extra, _t("今天的额度")))
        spent = 0.0 if new_session else self.cost_offset + self.cost_seen + extra
        out.append((self.s["budget"] - spent, _t("这个对话的花费上限")))
        return sorted(out, key=lambda x: x[0])

    def goal_shortfall(self, new_session: bool = False, audit: bool = False,
                       model: str | None = None, extra: float = 0.0) -> str | None:
        """开工前估一下剩的钱够不够做完一个目标：按这个模型最近做的目标一般花多少（中间值，至少 3 个才估）。
        够（或者没有可参考的）返回 None；不够返回一句说明。目标预算不算在内：那是你有意设的，到了可以点“继续目标”。
        audit：/audit 分头审代码比一般目标贵得多，只跟以前的 /audit 比（也不把它们算进一般目标的估算）。
        model：批准方案后的目标接着用当前模型（换不了），按它估，也不提“换成 Sonnet”；extra：这一轮还没记账的花费。"""
        gm = self.s.get("goal_model") or ""
        fixed = bool(model)
        model = model or (gm if gm in MODEL_IDS else self.model)
        try:
            fc = ledger.goal_forecast(model, kind="audit" if audit else "")
        except Exception:  # noqa: BLE001   记录文件坏了之类：不估，照常开始
            log(traceback.format_exc())
            fc = None
        if not fc:
            return None
        ab = float(self.s.get("audit_budget") or self.s["goal_budget"])
        if audit and fc["median"] > ab:
            # /audit 预算比以前的 /audit 一般花的还少：大概率审到一半被停下，先说一声（以前不提醒，2026-12-05 审查发现）
            return (_t('最近 {0} 次 /audit 一般花 ${1:.2f}，比“/audit 预算” ${2:g} 多，很可能审到一半就停下；可以在 设置 → 更多设置 里调高', fc['n'], fc['median'], ab))
        amount, label = self.money_left(extra=extra, new_session=new_session)[0]
        # 已经花到上限（剩 0）：交给原来的上限检查，它会直接说“到了每日上限，没有发出去”
        if amount >= fc["median"] or amount < 0.01:
            return None
        more = sum(c > amount for c in fc["costs"])
        tip = ("" if fixed or not model.startswith(("claude-opus", "claude-fable"))
               else _t("；想接着做，可以在设置里把“/goal 用哪个模型”换成便宜的 Sonnet"))
        return (_t('{0}只剩约 ${1:.2f}，最近 {2} 个用 {3} 做的目标里有 {4} 个花得比这多（中间值 ${5:.2f}），这个目标很可能做到一半就停下{6}', label, amount, fc['n'], MODEL_NAME.get(model, model), more, fc['median'], tip))

    def verify_skip(self, g: dict) -> str | None:
        """验收通过后要不要核对：None = 核对；"" = 不核对（关掉了、已经核对过）；其他 = 钱不够，说给你听的原因。"""
        if not self.s.get("verify_goals", True) or g.get("verify"):
            return ""
        left = self.money_left(extra=self.live_cost)
        left.append((g.get("budget", 1e9) - g.get("spent", 0) - self.live_cost, _t("目标预算")))
        amount, label = min(left, key=lambda x: x[0])
        deep = self.s.get("verify_mode") == "deep"
        if deep and amount >= deep_min_left(self.s):
            g["verify_deep"] = True
            return None
        if amount >= std_min_left(self.s):
            # 钱不够深度核对：改用标准核对，总比不核对好（2026-11-20 实测，6 个目标里 3 个因为剩的钱不够深度核对整个跳过了）
            g["verify_deep"] = False
            if deep:
                g["verify_fallback"] = _t('{0}只剩约 ${1:.2f}，不够深度核对', label, amount)
            return None
        return _t('{0}只剩约 ${1:.2f}', label, max(0.0, amount))

    async def finish_verify(self) -> None:
        """核对这一段结束：派过核对员就算核对了；它判断不需要核对就算跳过；被停止、出错、到上限算没做完。"""
        g = self.goal
        if not g or g.get("verify") != "running":
            return
        g["verify_cost"] = round(max(0.0, self.live_cost - g.pop("verify_from", 0.0)), 4)
        dispatched = self.checkers - g.pop("verify_n", 0)
        back = self.checkers_back - g.pop("verify_back", 0)
        g.pop("verify_stop", None)
        g.pop("verify_told", None)
        tell = g.pop("verify_tell", False)
        if tell and self.result_ok and not self.interrupted:
            # 结果已经告诉你了，只是没钱改：“接着改”按上面的结果改，不用再花一次核对的钱
            g["verify"] = "unfinished"
            await self.notice("tip", _t("核对员查完了，结果在上面。目标预算用完了，列出来的问题还没改完。"
                                     "点“接着改”就按核对结果改完，不用重新核对。"
                                     "（这一步不算在目标预算里，只受对话、每天、每月的花费上限管。）"),
                              "fix_again", send_text=FIX_AGAIN)
        elif self.interrupted or not self.result_ok:
            g["verify"] = "unfinished"
            if dispatched > 0 and back >= dispatched:
                # 核对员都交了结果、只是改成品时停下的：结果就在对话里，接着改就行，重发 /review 等于把核对员的钱再花一遍
                # （2026-11-21 实测：Opus 深度核对员花了 $1.65 查完，主模型还没动手改就到了目标预算）
                await self.notice("tip", _t("核对员已经查完了，只是改成品时停下了（被停止、出错或者到了花费上限），成品可能还没改或只改了一部分。"
                                         "点“接着改”就按核对结果改完：结果就在对话里，不用重新核对。"
                                         "（这一步不算在目标预算里，只受对话、每天、每月的花费上限管。）"),
                                  "fix_again", send_text=FIX_AGAIN)
            else:
                await self.notice("tip", _t("核对没做完（被停止、出错或者到了花费上限）：成品可能只改了一部分，看的时候留意。"
                                         "想补上就点“补上核对”（这一步不算在目标预算里：深度核对一次一般 $0.7–1.3，"
                                         "审代码这类很长的报告约 $1.5–2.5；标准核对几毛钱）。"),
                                  "review", send_cmd="/review 深度" if g.get("verify_deep") else "/review")
        else:
            # 没派核对员、但这段时间改过成品（它自己对照原文核了一遍）：算核对过，不算跳过。
            # 以前只看派没派核对员，会把它自己核完的汇报当成“不需要核对”收起来
            start = g.get("verify_item0")
            edited = start is not None and any(it.get("kind") == "tool" and it.get("name") in ("Edit", "Write", "NotebookEdit")
                                               for it in self.items[start:])
            if dispatched > 0 and back == 0 and not edited:
                # 派了核对员，可一个结果都没交回来（都出错了）：不算核对过（以前照样显示“已核对”，2026-12-05 审查发现）
                g["verify"] = "unfinished"
                await self.notice("tip", _t("核对员都没交回结果（出错了），成品其实没有被核对过。"
                                         "想补上就点“补上核对”（这一步不算在目标预算里）。"),
                                  "review", send_cmd="/review 深度" if g.get("verify_deep") else "/review")
            else:
                g["verify"] = "done" if dispatched > 0 or edited else "skipped"
            if g["verify"] == "skipped":
                await self.note_no_check(g)
        g.pop("verify_card", None)
        g.pop("verify_item0", None)
        await self.emit_meta()

    async def note_no_check(self, g: dict) -> None:
        """判断不需要核对：卡片上写一句，收起它那句“这次不需要核对……”，免得它把真正的汇报（改了哪里、怎么验证的）
        顶下去、成了最后一句话（2026-11-25 实测：三个改代码的目标，最后一句都是“这次不需要核对”）。"""
        card, start = g.get("verify_card"), g.get("verify_item0")
        if start is not None:
            for i in range(start, len(self.items)):
                it = self.items[i]
                txt = it.get("text") or ""
                # 只收起说“不需要核对”的那句短话；别的回答（比如它自己核对完的汇报）照常显示
                if it.get("kind") == "assistant" and not it.get("hidden") and len(txt) < 300 and NO_CHECK_RE.search(txt):
                    await self.update(i, hidden=True)
        if card is not None and card < len(self.items):
            text = str(self.items[card].get("text") or "")
            await self.update(card, text=text.split(VERIFY_LOOK)[0] + _t("成品里没有要对照资料核实的结论，不用另外核对。"))

    async def goal_ended(self, g: dict) -> None:
        """目标这一轮结束、不再继续（完成或停下）：记一笔花费（下次开工前估钱用）；没做完的，说清楚已经写出了哪些文件。"""
        cut = g.pop("cut", False)
        if g.pop("not_run", False):          # 到了花费上限，一步也没做：不记、不列文件
            return
        if g.get("status") != "done":
            try:
                files = written_files(await asyncio.to_thread(snapshots.changed_files, g.get("base", ""), 50, "", g.get("since", 0.0)))
            except Exception:  # noqa: BLE001
                files = []
            g["files"], g["files_n"] = files[:5], len(files)
            # 花到上限、出错停下的才提醒（你自己点的停止不用说）
            if files and (g.get("status") == "budget" or g.get("status") == "stopped" and not self.user_stopped
                          and not g.get("by_user")):
                names = "、".join(files[:3]) + (_t(' 等 {0} 个文件', len(files)) if len(files) > 3 else "")
                await self.notice("info", _t('这个目标停下之前已经写出了 {0}。', names) + (
                    _t("它是花到上限被直接停下的，没经过验收：成品可能已经差不多了，打开看看；") if cut
                    else _t("可以打开看看做到哪了；")) + _t("要接着做完就点顶部的“继续目标”。"))
        rec = {"id": g.get("id") or "", "t": round(time.time()), "model": g.get("model") or self.model,
               "status": g.get("status"), "cost": round(g.get("spent", 0), 5), "verify": g.get("verify") or "",
               "verify_cost": g.get("verify_cost"), "text": short(shown_goal(g.get("text") or ""), 80),
               "sid": self.session_id or "", "why": short(g.get("reason") or "", 200)}     # 重新打开这个对话时显示验收结果
        if is_audit(g.get("text") or ""):
            rec["kind"] = "audit"            # 开工前估钱时 /audit 只跟 /audit 比
        if rec["id"]:
            await asyncio.to_thread(ledger.record_goal, rec)
        await self.emit_meta()

    # ---- 闲置压缩（对话放着快 1 小时、缓存快过期时，趁缓存还在先压缩）----
    def note_activity(self) -> None:
        """一轮结束：记下时间和这一轮最后一次主对话请求的真实上下文大小；正常的一轮之后才允许闲置时压缩一次。"""
        self.last_active = self.cache_at = time.time()
        self.keep_done, self.keep_retry = 0, 0.0
        self.keep_ok = self.turn_kind == "normal" and bool(self.session_id)
        mains = [r for r in self.live_reqs if r.get("who") == "main"]
        if mains:
            r = mains[-1]        # 最后一次请求的输入 + 它的回答：下次要重读 / 重写的就是这些
            self.last_ctx = int(r.get("in", 0) + r.get("cr", 0) + r.get("cw", 0) + r.get("out", 0))
            self.cache_at = r.get("t0") or self.cache_at      # 保留多久从请求开始算，不是从答完算
        if self.turn_kind == "compact":
            self.last_ctx = (self.compact_post or 0) + PREFIX_TOKENS if self.result_ok else self.last_ctx
        self.idle_armed = self.turn_kind == "normal" and self.result_ok and bool(self.session_id)
        self.cache_key = (self.model, self.effort)        # 缓存是用这个模型和思考强度建的

    def idle_candidate(self) -> bool:
        """不看时间的条件都满足：开着闲置压缩、缓存是 1 小时的、上一轮正常结束、对话内容够长、空闲、没有排队和进行中的目标。"""
        g = self.goal or {}
        return bool(self.s.get("idle_compact", True) and self.s.get("cache_1h", True) and not self.short_cache
                    and self.idle_armed and self.paused is None
                    and not self.busy and not self.queue and not self.switching and self.session_id and self.last_active
                    and g.get("status") not in ("active", "waiting")
                    # 之后换过模型或思考强度：缓存接不上，压缩要按全价重读，不划算
                    and getattr(self, "cache_key", None) == (self.model, self.effort)
                    and self.last_ctx - PREFIX_TOKENS >= self.s.get("idle_compact_min", 50000))

    def idle_compact_due(self, now: float | None = None) -> bool:
        if not self.idle_candidate() or self.keep_left():      # 还要续缓存：续完最后一次再说
            return False
        idle = (now or time.time()) - (self.cache_at if self.keep_done else self.last_active)
        if idle >= IDLE_COMPACT_LATEST:       # 错过了（电脑睡着过）：缓存多半已过期，不压了
            self.idle_armed = False
            return False
        return idle >= IDLE_COMPACT_AFTER

    def idle_compact_at(self) -> float:
        """什么时候会做闲置压缩（要续缓存的，等续完最后一次）。"""
        left = self.keep_left()
        base = self.cache_at if left or self.keep_done else self.last_active
        return base + left * KEEP_EVERY + IDLE_COMPACT_AFTER

    # ---- 续缓存（设置里选了保留 2 / 4 / 8 小时）----
    def keep_hours(self) -> int:
        """缓存能保留几小时：没开沙盒时请求不经过本机转发，续不了，就是官方的 1 小时。"""
        return self.s.get("cache_keep", 1) if self.s.get("cache_1h", True) and keyproxy.ACTIVE is not None \
            and self.s.get("sandbox", True) else 1

    def keep_left(self) -> int:
        """还要续几次。换过模型或思考强度、压缩过、换了对话：那份缓存用不上了，不续。"""
        kept = keyproxy.ACTIVE.kept if keyproxy.ACTIVE is not None else None
        if not (self.keep_ok and kept and self.session_id and not self.short_cache and not self.busy and not self.switching
                and getattr(self, "cache_key", None) == (self.model, self.effort)
                and self.session_id.encode() in kept["body"]):
            return 0
        return max(0, self.keep_hours() - 1 - self.keep_done)

    def cache_until(self) -> float:
        """现在这份缓存能用到什么时候（算上还会续的）。没有、或者用不上了返回 0。"""
        if self.busy or not (self.session_id and self.last_active and self.last_ctx and self.turn_kind == "normal") \
                or getattr(self, "cache_key", None) != (self.model, self.effort):
            return 0.0
        if self.short_cache or not self.s.get("cache_1h", True):
            return self.cache_at + 300
        return self.cache_at + 3600 + self.keep_left() * KEEP_EVERY

    async def keep_cache(self, now: float | None = None) -> bool:
        """缓存快过期、还要接着保留：把上一次请求原样再读一遍（不生成回答），重新算 1 小时。返回这次有没有续。"""
        now = now or time.time()
        if now < self.keep_retry or now - self.cache_at < KEEP_EVERY or not self.keep_left():
            return False
        # 错过了（电脑睡着过）就不续：过期以后再读等于按 2 倍价重写。到了花费上限也不续
        if now - self.cache_at >= KEEP_LATEST or ledger.spend_cap_hit(self.s) \
                or self.cost_offset + self.cost_seen >= self.s["budget"]:
            self.keep_ok = False
            await self.emit_meta()
            return False
        sid = self.session_id
        r = await keyproxy.ACTIVE.refresh()
        if r.get("error"):
            log(f"keep cache {sid}: {r['error']}")
            if sid == self.session_id:
                self.keep_retry = now + 20
                self.keep_ok = self.keep_ok and bool(r.get("again"))
                await self.emit_meta()
            return False
        u = r["usage"]
        cc = u.get("cache_creation") or {}
        req = {"who": "main", "in": int(u.get("input_tokens") or 0), "cr": int(u.get("cache_read_input_tokens") or 0),
               "cw": int(u.get("cache_creation_input_tokens") or 0), "out": int(u.get("output_tokens") or 0),
               "w1h": cc.get("ephemeral_1h_input_tokens"), "w5m": cc.get("ephemeral_5m_input_tokens")}
        req["p"] = price_for(r["model"], req["in"] + req["cr"] + req["cw"])
        cost = round(req_cost(req), 6)
        await asyncio.to_thread(ledger.record, "keep", sid, cost, {"input": req["in"], "output": req["out"], "cache_read": req["cr"],
                                                                   "cache_write": req["cw"]}, r["model"])
        log(f"keep cache {sid}: read {req['cr']} write {req['cw']} ${cost:.4f}")
        if sid != self.session_id:            # 这期间换了对话：钱照记，别的不动
            return True
        self.cost_offset += cost
        if not self.busy:                     # 这期间你又说话了：那一轮自己会重新算
            self.cache_at, self.keep_done = r["at"], self.keep_done + 1
            if req["cw"] > req["cr"]:         # 没读到缓存、反而重写了一遍（不该发生）：不再续，免得每次都按 2 倍价付
                self.keep_ok = False
        await self.emit_meta()
        return True

    async def idle_tick(self) -> bool:
        """后台每隔几秒问一次：该续缓存就续；到时间了就开始闲置压缩。返回是否开始压缩了。"""
        await self.keep_cache()
        if not self.idle_compact_due():
            return False
        self.idle_armed = False
        # 到了花费上限（这个月、今天、这个对话）：不为了省钱再花钱，也不在对话里留下“没发出去”之类的提示
        if ledger.spend_cap_hit(self.s) or self.cost_offset + self.cost_seen >= self.s["budget"]:
            await self.emit_meta()            # 左上角“几点会自动压缩”的提示跟着消失
            return False
        # 先开始（占住）再通知界面：以前先等通知发完，这期间别的窗口发的话会同时开一轮（2026-12-05 审查发现）
        self.idle_run = {"pre": self.last_ctx, "model": self.model}
        log(f"idle compact: {self.session_id} ctx {self.last_ctx}")
        self.start_job(self._turn("/compact " + COMPACT_INSTRUCTIONS,
                                  display=_t("闲置压缩：放了一阵没动，趁缓存还在，先把前面的内容总结成要点")))
        return True

    async def idle_report(self, run: dict) -> None:
        """闲置压缩做完：说清楚花了多少、回来时大约省多少；失败了也说一声。"""
        if not self.result_ok or self.compact_post is None:
            await self.notice("info", _t("闲置压缩没做成（对话内容没变）。回来接着聊时，第一句话会按 2 倍价把内容重新写进缓存，之后恢复正常。"))
            return
        # 都按“对话内容”算（不含各对话共用、压缩不掉的系统提示和工具说明）：压缩前取账单上的真实大小
        before = max(0, (run.get("pre_meta") or run["pre"]) - PREFIX_TOKENS)   # 前后都用 Claude 程序自己数的，口径一致
        post = self.compact_post
        p = price_for(run["model"], run["pre"])
        saved = max(0, before - post) * p[0] * 2.0 / 1e6 if p else 0.0
        cost = self.last_turn_cost
        await self.notice("info", _t('放了一阵没动静，缓存快过期了，已自动压缩（对话内容 {0}K → {1}K token，花了 ${2:.3f}）。回来接着聊时，不用按 2 倍价把整段内容重新写进缓存，第一句话大约少花 ${3:.2f}。不想要的话，点右上角的“上下文”关掉闲置压缩。', before // 1000, max(1, post // 1000), cost, saved))

    async def next_in_queue(self) -> None:
        """换回模型，接着做排队的下一件事；没有就空闲下来。“停止目标”之后也调用（排着的目标可能在等它）。"""
        waiting = bool(self.goal and self.goal.get("status") == "waiting")
        if self.model_before_goal and not (self.goal and self.goal.get("status") in ("active", "waiting")):
            prev, self.model_before_goal = self.model_before_goal, None
            await self.set_model(prev)       # 目标结束了：换回原来的模型（等你回答问题时先不换）
        # 目标在等你回答问题时，排着的下一个目标先不开始（不然问题没人答，就换到新对话去了）
        nxt = self.queue.pop(0) if self.queue and not (waiting and self.queue[0].get("goal")) else None
        chained = bool(nxt and nxt.get("goal"))
        self.next_cap = cap_value((nxt or {}).get("cap"))
        # 一串排队的目标：每做完一个记一笔（同一个目标只记一次），全部处理完在最后一个对话里贴一条汇总
        # 只记刚结束的这个目标（这一轮是目标的一轮，或者你刚手动停的）：以前对话里早就做完的旧目标，
        # 聊天时排了一个 /goal，也会被算成“排队的目标”之一（2026-12-02 审查发现）
        just_ended = getattr(self, "goal_in_turn", False) or bool(self.goal and self.goal.get("stopped_now"))
        if (chained or self.queue_run is not None) and self.goal and just_ended and not waiting and not self.goal.get("recorded"):
            self.goal["recorded"] = True
            self.queue_run = (self.queue_run or []) + [self.goal_record()]
        if chained:
            await self.start_queued_goal(nxt["text"], force=bool(nxt.get("force")))
        elif nxt:
            hit = await asyncio.to_thread(ledger.spend_cap_hit, self.s)
            if not (hit and hit[0] == "day" and await self.queue_until_tomorrow(nxt, hit[2])):
                await self.send(nxt["text"], nxt["files"], nxt.get("display"))     # 先接上下一件事，中间不出现空档
        else:
            self.busy = False
        if self.queue_run and not chained and not self.queue:
            await self.notice("info", queue_summary(self.queue_run))
            self.queue_run = None

    async def start_goal(self, text: str, short_cache: bool = False) -> None:
        self.busy = True        # 先占住：下面要等一下，免得另一个窗口这时也开始一件事
        self.short_cache = short_cache
        if self.planning:
            # 还停在方案模式（/plan 没批准）：先退出。以前目标在“只读、不准动手”的模式里跑，什么都改不了、白花钱（2026-12-05 审查发现）
            self.planning = False
            await self.apply_mode(self.normal_mode())
        try:
            # 你自己还没存档的改动先存好，再记起点：验收、“已经写出的文件”只列目标期间改的，不把你的改动算进去
            await asyncio.to_thread(snapshots.snapshot_user_changes)
            base = await asyncio.to_thread(snapshots.head)       # 验收时列出从这里以来改过的文件
        except Exception:  # noqa: BLE001
            base = ""
        self.goal = self.new_goal(text, base)
        cap, self.next_cap = self.next_cap, None
        if cap:                              # 你给这个目标单独定了上限：用它，不用设置里的目标预算
            self.goal["budget"] = self.goal["cap"] = cap
        await self.use_goal_model()
        self.goal["model"] = self.model
        await self.emit_meta()
        if await self.cancelled_before_start(_t("这个目标")):
            return
        self.start_job(self._turn(goal_prompt(text), display=goal_display(text)))

    def goal_budget_for(self, text: str) -> float:
        """一个目标（或再给一份时）的预算：/audit 用自己的预算。它一次实测要 $10–11，以前用默认的目标预算 $10，
        大多审到最后被停下、核对也跟着降级或跳过，开工前还不提醒（2026-12-05 审查发现）。"""
        return float(self.s.get("audit_budget") or self.s["goal_budget"]) if is_audit(text) else self.s["goal_budget"]

    def goal_share(self, g: dict) -> float:
        """再给这个目标一份预算是多少：你单独定过的照你定的，没定过的照设置。"""
        return cap_value(g.get("cap")) or self.goal_budget_for(g.get("text") or "")

    def new_goal(self, text: str, base: str) -> dict:
        """一个新目标的进度记录。id、model 用来记花费（goals.jsonl），下次开工前按它估钱够不够。"""
        return {"text": text, "status": "active", "rounds": 0, "max": GOAL_MAX_ROUNDS, "reason": "",
                "budget": self.goal_budget_for(text), "spent": 0.0, "stall": 0, "last_gap": "", "base": base, "since": time.time(),
                "id": uuid.uuid4().hex[:12], "model": self.model}

    async def cancelled_before_start(self, what: str) -> bool:
        """开始前要准备几秒（存档、切换模式）：这期间你点了停止，就不开始了。
        以前停止的标记会在这一轮开始时被清掉，照样开始。
        也看 interrupted：这期间点的是目标条上的“停止目标”（只停这一件，不清排队），以前拦不住，目标照样开跑、
        还不受目标预算管（2026-12-05 审查发现）。调用前各入口都已清掉上一次的停止标记（新对话也会清）。"""
        if not (self.user_stopped or self.interrupted):
            return False
        if self.goal and self.goal.get("status") == "active":
            self.goal["status"], self.goal["reason"] = "stopped", _t("被停止了，没有开始")
            self.goal["not_started"] = True
        if self.planning:
            await self.exit_plan()
        await self.notice("info", _t('已停止，{0}没有开始。', what))
        await self.next_in_queue()            # 换回原来的模型；排着的你点停止时已经清掉了
        await self.emit_meta()
        return True

    async def use_goal_model(self) -> None:
        """设置里给目标单独选了模型（比如省钱用 Sonnet）：目标开始时换过去，做完由 _job 换回来。"""
        gm = self.s.get("goal_model") or ""
        if not gm or gm not in MODEL_IDS or gm == self.model:
            return
        if self.model_before_goal is None:
            self.model_before_goal = self.model
        await self.set_model(gm)
        await self.notice("info", _t('按设置，这个目标用 {0} 来做；做完会换回 {1}。', MODEL_NAME[gm], MODEL_NAME.get(self.model_before_goal, self.model_before_goal)))

    async def drop_queue(self, text: str, why: str) -> None:
        """排着的目标这次都不开始（到了花费上限、剩的钱估计不够）：说清楚是哪几件，提示留在当前对话里。"""
        dropped = [{"text": text, "goal": True}] + self.queue
        self.queue.clear()
        await self.release_buttons(dropped)
        self.busy = False
        await self.notice("error", why + dropped_note(dropped), "settings")
        if self.queue_run:
            await self.notice("info", queue_summary(self.queue_run))
            self.queue_run = None

    async def start_queued_goal(self, text: str, force: bool = False) -> None:
        """排队的目标：上一件事做完后，在新对话里开始。先看花费上限：到了就整队不做，提示留在当前对话里。
        还没到、但剩的钱估计不够做完一个目标（没人看着，做到一半停下就白花了）：也先不开始，留给明天。
        force：你点过“仍然开始”的，不再估钱够不够（花费上限照常查）。"""
        hit = await asyncio.to_thread(ledger.spend_cap_hit, self.s)
        cap = self.next_cap
        first = {"text": text, "files": [], "goal": True, "force": force} | ({"cap": cap} if cap else {})
        if hit and hit[0] == "day" and await self.queue_until_tomorrow(first, hit[2]):
            return
        if hit:
            await self.drop_queue(text, f"{hit[1]}。" + ledger.cap_tail(hit, _t("可以在设置里调高每月上限。"),
                                                                        _t("每日上限明天会自动恢复，也可以在设置里调高。")))
            return
        short_of = None if force else await asyncio.to_thread(self.goal_shortfall, True, is_audit(text))
        if short_of and await asyncio.to_thread(self.short_today) and await self.queue_until_tomorrow(
                first, _t("今天剩的钱估计不够做完下一个目标")):
            return
        if short_of:
            await self.drop_queue(text, _t('{0}。没人看着的时候做到一半停下，花的钱就白花了，所以排着的先不开始。', short_of))
            return
        # 换新对话但留着队列和记录（以前先复制再放回：换的这十几秒里别的窗口排进来的被吞掉、取消掉的又回来了）
        await self.new_chat(keep_queue=True)
        if self.user_stopped:              # 换对话的时候你点了停止：这个和后面排着的都不做了
            self.queue.clear()
            self.busy = False
            await self.notice("info", _t('已停止，排着的目标不再开始（{0} 也没开始）。', queue_label({'text': text, 'goal': True})))
            if self.queue_run:
                await self.notice("info", queue_summary(self.queue_run))
                self.queue_run = None
            return
        more = bool(self.queue)
        await self.notice("info", _t("上一件事做完了，按排队在新对话里开始下一个目标（上一个对话在左边的历史列表里）。")
                          + (_t("后面还排着目标，这个目标的缓存只保留 5 分钟：做完马上换下一个，用不着保留 1 小时，写缓存便宜三分之一多。")
                             if more else ""))
        self.next_cap = cap                  # 换新对话那一步不该把它带丢
        await self.start_goal(text, short_cache=more)

    def normal_mode(self) -> str:
        return permission_mode_for(self.s)

    async def start_plan(self, text: str) -> None:
        """先出方案：Agent 只读文件、想清楚步骤，交给你批准后才开始改文件和运行命令。"""
        self.busy = True        # 先占住：下面要等 Claude 程序切换模式，免得另一个窗口这时也开始一件事
        self.short_cache = False
        self.planning = True
        self.plan_task = text
        if self.client:
            try:
                await asyncio.wait_for(self.client.set_permission_mode("plan"), 10)
            except Exception:  # noqa: BLE001
                await self.close_client()      # 切不过去就重新连接：下一句话会以方案模式启动
        await self.emit_meta()
        prompt = (f"{text}\n\n（先不要动手改任何东西：只读需要的文件、想清楚，然后给我一份简洁的"
                  + common.LANG_ZH.get(common.UI_LANG, "中文").replace("简体中文", "中文") + "方案："
                  "要做哪几步、会产生或修改哪些文件、大概要多久、有什么风险。方案写好后提交给我批准。）")
        if await self.cancelled_before_start(_t("方案")):
            return
        self.start_job(self._turn(prompt, display=f"/plan {text}"))

    async def exit_plan(self) -> None:
        """退出方案模式：恢复正常（可以改文件、运行命令）。"""
        if not self.planning:
            return
        self.planning = False
        if self.client:
            self.bg(self.apply_mode(self.normal_mode()))   # 后台切换，不堵网页的消息通道
        await self.emit_meta()

    async def resume_goal(self) -> None:
        """目标停下后（预算用完、卡住、达到次数上限）再给一次机会：重新给一份预算和次数。"""
        g = self.goal
        if not g or g["status"] in ("active", "done"):
            return
        why = g.get("reason") or ""
        g.update(status="active", rounds=0, stall=0, last_gap="", reason="")
        g.pop("by_user", None)          # 以前留着“你手动停过”：之后再因出错、花到上限停下，不列已经写出的文件
        g["budget"] = round(g.get("spent", 0) + self.goal_share(g), 4)
        self.busy = True
        self.short_cache = False            # 你亲手点的“继续目标”：人在，缓存照常保留 1 小时
        await self.use_goal_model()
        g["model"] = self.model
        await self.emit_meta()
        if await self.cancelled_before_start(_t("继续目标")):      # 换模型这一两秒里另一个窗口点了停止（以前照样开始）
            return
        self.start_job(self._turn(f"继续完成这个目标：{g['text']}\n上次停下的原因：{why}。先确认还差什么，再接着做，做完自己验证。",
                                  display=_t("继续目标")))

    async def stop_goal(self) -> None:
        g = self.goal
        if g and g.get("status") == "done" and g.get("verify") == "running" and self.busy:
            # 核对中点“停止核对”：只停核对，目标照样算完成，排着的照常做（不是全局的停止，那会清掉排队）
            await self.stop(user=False)
            return
        if not g or g.get("status") not in ("active", "waiting"):
            await self.emit_meta()
            return
        g["status"], g["reason"], g["by_user"] = "stopped", _t("你手动停止了目标模式"), True
        if self.busy:
            # 正在干活：这一步也停下（以前只改状态，这一轮照样干完，这段时间目标预算也不再管）；排着的照常接着做
            await self.emit_meta()
            await self.stop(user=False)
            return
        # 不在干活（在等你回答）：这里就收尾——记一笔、换回原来的模型、排着的接着做
        # （以前只在有排队时才动，目标条一直显示“等你回答”，下一句普通的话还用目标的模型发）
        self.busy = True     # 先占住再收尾：以前收尾那一会儿另一个窗口能开始一轮，之后 busy 又被这里改回 False
        g["stopped_now"] = True     # 排队汇总只算“刚停的”这个（以前早就手动停过的旧目标也混进后面的汇总）
        try:
            await self.goal_ended(g)
            await self.next_in_queue()
        except Exception:  # noqa: BLE001
            # 收尾出了错也别让“正在干活”一直卡着（以前只能重启，2026-12-05 审查发现）
            log(traceback.format_exc())
            if not self.task:
                self.busy = False
        finally:
            g.pop("stopped_now", None)
        await self.emit_meta()

    def judge_goal(self, goal: str, last: str, steps: list[str], files: list[str] | None = None) -> dict:
        """用 Haiku 验收：目标真的完成了吗？files 是程序自己查到的、目标期间新建或改动的文件（真实存在）。"""
        content = (f"用户的目标：\n{goal}\n\nAI 助手最后的汇报：\n{(last or '（没有文字汇报）')[-4000:]}\n\n"
                   "最近做过的步骤：\n" + ("\n".join(f"- {s}" for s in steps) or "（没有）")
                   + "\n\n目标期间新建或改动的文件（程序自动查到的，真实存在）：\n"
                   + ("\n".join(f"- {f}" for f in files) if files else "（没有文件改动）"))
        import anthropic

        # 只重试一次：每次最多 40 秒，加上偶尔的第二次调用也在验收钩子的 180 秒以内（默认重试两次，最坏会超时，
        # 超时后验收结果还会在后台改动已经结束的目标）
        client = api_client(self.s).with_options(max_retries=1)
        args = dict(model="claude-haiku-5-5", max_tokens=2000, system=GOAL_JUDGE_SYSTEM,
                    messages=[{"role": "user", "content": content}])
        fmt = {"format": {"type": "json_schema", "schema": GOAL_JUDGE_SCHEMA}}   # 结构化输出：保证是合法 JSON
        try:  # 验收只要一个结论，不需要“思考”：关掉思考更快更省
            r = client.messages.create(**args, thinking={"type": "disabled"}, output_config=fmt, timeout=40)
        except anthropic.BadRequestError:
            r = client.messages.create(**args, output_config={"effort": "low", **fmt}, timeout=40)
        cost = (r.usage.input_tokens * 0.10 + r.usage.output_tokens * 0.50) / 1e6
        ledger.record("goal", self.session_id or "", cost,
                      {"input": r.usage.input_tokens, "output": r.usage.output_tokens}, "claude-haiku-5-5")
        text = next((b.text for b in r.content if b.type == "text"), "")
        m = re.search(r"\{.*\}", text, re.S)
        data = json.loads(m.group(0)) if m else {}
        if data.get("status") not in ("done", "continue", "needs_user"):
            raise ValueError(_t('验收结果看不懂：{0}', short(text, 120)))
        return data

    async def on_post_tool(self, input_data, tool_use_id, context):
        """连着调了好几次工具、一句话都没跟用户说：提醒它用一两句话说说进展。
        做法来自 Anthropic 的 Opus 5.5 提示指南（沉默的时段约少一半，花费没有可测的变化）；每轮最多提醒几次。"""
        if input_data.get("agent_id"):      # 帮手内部的工具调用不算
            return self.with_notes("PostToolUse", self.why_stopped(tool_use_id))
        await self.hand_over()
        if tool_use_id in self.checker_ids:
            # 核对员交结果了：先记下来，再按它的记录补准花费。这时才发现超了预算的，留一点钱让它把结果告诉你
            self.count_report(tool_use_id)
            if isinstance(input_data.get("tool_response"), dict):
                await self.settle_sub_cost(input_data["tool_response"], tool_use_id)
        notes = self.step_notes(tool_use_id)
        self.silent_tools += 1
        if self.silent_tools >= PROGRESS_NUDGE_AFTER and self.nudges < PROGRESS_NUDGE_MAX:
            self.silent_tools, self.nudges = 0, self.nudges + 1
            notes.append(PROGRESS_NUDGE)
        return self.with_notes("PostToolUse", notes)

    @staticmethod
    def with_notes(event: str, notes: list[str]) -> dict:
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": "\n".join(notes)}} if notes else {}

    def why_stopped(self, tool_use_id: str | None) -> list[str]:
        """这条命令是不是刚被停掉的：是就说明为什么（同时停掉几条的，每条都说）。"""
        if not self.step_note or tool_use_id not in self.step_ids:
            return []
        self.step_ids.discard(tool_use_id)
        said = self.step_note
        if not self.step_ids:
            self.step_note = ""
        return [said]

    def step_notes(self, tool_use_id: str | None = None) -> list[str]:
        """跟着这一步的结果要说给 Agent 听的：这一步为什么被停掉了、钱还够不够。"""
        return self.why_stopped(tool_use_id) + self.money_notes()

    def count_report(self, tool_use_id: str | None) -> None:
        """一个核对员的结果回来了：钩子和对话消息都会报一次，谁先到都只算一个。"""
        if tool_use_id in self.checker_ids and tool_use_id not in self.reports:
            self.reports.add(tool_use_id)
            self.checkers_back += 1

    def steps_cost(self) -> tuple[float, float]:
        """最近几次请求平均花多少、最贵的花多少。"""
        last = [req_cost(r) for r in self.live_reqs[-6:]] or [0.0]
        return sum(last) / len(last), max(last)

    def last_request_cost(self) -> float:
        """主模型最近几次请求里最贵的一次：估一估再做一步要多少钱。"""
        return max([req_cost(r) for r in self.live_reqs[-4:]] or [0.0])

    def last_words(self) -> float:
        """预算用完以后，留给它把核对结果说完的钱：够两三次请求，最多 $1.5。"""
        return min(1.5, max(0.5, 4 * self.last_request_cost()))

    def money_notes(self) -> list[str]:
        """这件事自己的上限快到了：提醒它收尾。返回要跟着这一步结果带给它的话（每档只说一次）。"""
        g = self.goal
        if g and g.get("verify") == "running":
            if g.get("verify_tell") and not g.get("verify_told"):
                g["verify_told"] = True
                return [TELL_NOTE]
            return []
        if self.goal_in_turn and g and g["status"] == "active":
            cap = g.get("budget", 0) - g.get("spent", 0)      # 这一份预算：以前几轮花掉的不算在里面
        else:
            cap = 0 if self.goal_in_turn else self.turn_cap or 0
        if cap <= 0 or self.interrupted:
            return []
        used, (step, top) = self.live_cost, self.steps_cost()
        left = max(0.0, cap - used)
        # 按平均一步花多少估，再封个顶：只看最贵的那一步会说早，$7 的事还剩 $3.3 就叫它收尾（2027-01-02 实际遇到）
        stop = min(max(cap * 0.06, 2 * step, 1.2 * top), cap * 0.25)
        wrap = min(max(cap * 0.2, 5 * step), cap * 0.35)
        level = 3 if left <= stop else 2 if left <= wrap else 1 if used >= cap * 0.5 else 0
        if level <= self.money_level:
            return []
        self.money_level = level
        return [MONEY_NOTES[level].format(cap=f"{cap:.2f}", used=f"{used:.2f}", left=f"{left:.2f}")]

    # ---- 插话：Agent 干活时说的话，等它手上这一步做完就带给它（不用等整件事做完）----
    # 话先留在我们的队里，等工具刚做完、下一次请求还没发时才交给 Claude 程序。一收到就交的话（实测 2026-12-27）：
    # 它正在写最后的回答时会另起一轮、我们以为已经做完了；你点停止以后它还会自己接着跑一轮
    async def on_tool_failed(self, input_data, tool_use_id, context):
        """这一步出错了（PostToolUse 不会触发）：插的话照样带给它。"""
        if input_data.get("agent_id"):
            return self.with_notes("PostToolUseFailure", self.why_stopped(tool_use_id))
        await self.hand_over()
        return self.with_notes("PostToolUseFailure", self.step_notes(tool_use_id))

    async def hand_over(self) -> None:
        """把插的话交给 Claude 程序：它会和这一步的结果一起读到。"""
        if self.interrupted or not self.client or self.turn_kind != "normal" or self.last_turn is None:
            return                                  # 压缩、交接那一轮不插：那一轮只做它自己的事
        for q in [q for q in self.queue if q.get("steer")]:
            if q not in self.queue:                 # 几个工具同时做完、或者你刚取消了
                continue
            self.queue.remove(q)
            q["prompt"] = with_files(q["text"], q.get("files"))
            self.steer_sent.append(q)
            try:
                await self.client.query(q["prompt"])
            except Exception as e:  # noqa: BLE001
                log(f"steer: {e!r}")
                self.steer_sent.remove(q)
                self.queue.insert(0, q)             # 没交成：留在队里，这一轮做完再发
                break
            await self.emit_meta()

    async def on_steer_seen(self, text: str) -> None:
        """Claude 程序回报“这句话读进去了”：在对话里显示在它读到的位置。"""
        q = next((q for q in self.steer_sent if q["prompt"].strip() == text.strip()), None)
        if q is None:
            return                                  # 这一轮开头那句话也会回报一次，不用管
        self.steer_sent.remove(q)
        await self.add({"kind": "user", "text": q.get("display") or q["text"], "steer": True,
                        "files": [Path(f).name for f in q.get("files") or []]})
        if self.last_turn:                          # 重新生成时也带上
            self.last_turn = (f"{self.last_turn[0]}\n\n（干活途中我又补充：{q['prompt']}）", self.last_turn[1] or self.last_turn[0],
                              *self.last_turn[2:])
        if self.goal and self.goal_in_turn:         # 验收时也要知道你中途改了主意
            self.goal.setdefault("notes", []).append(q["prompt"])
        await self.emit_meta()

    async def steer_leftover(self) -> None:
        """这一轮结束了，还有话交给了 Claude 程序、它没读到（刚交出去你就点了停止、到了花费上限）：
        关掉这个进程，免得它自己接着跑一轮；不是你点的停止，就放回队里照常发。"""
        if not self.steer_sent:
            return
        left, self.steer_sent = self.steer_sent, []
        await self.close_client()
        if not self.user_stopped:
            self.queue[:0] = left

    async def on_stop(self, input_data, tool_use_id, context):
        """Stop 钩子：Agent 每次想停下来时触发。目标没达成就让它接着干。"""
        g = self.goal
        if not g or g["status"] != "active" or self.interrupted:
            return {}
        last = input_data.get("last_assistant_message") or next(
            (it.get("text", "") for it in reversed(self.items) if it.get("kind") == "assistant"), "")
        steps = [it["desc"] for it in self.items if it.get("kind") == "tool"][-15:]
        idx = await self.add({"kind": "goal", "status": "checking", "text": _t("正在验收：目标完成了吗？")})
        try:
            files = await asyncio.to_thread(snapshots.changed_files, g.get("base", ""), 20, g["text"] + "\n" + last,
                                            g.get("since", 0.0))
            v = await asyncio.to_thread(self.judge_goal, goal_with_notes(g), last, steps, files)
        except Exception as e:  # noqa: BLE001
            log(f"goal judge: {e!r}")
            if g is not self.goal:
                # 验收那几秒里换了对话：卡片编号已经是新对话的了，别去改（以前可能改坏新对话里不相干的一条）
                return {}
            g["status"], g["reason"] = "stopped", _t("验收出错，先停下来了")
            await self.update(idx, status="stopped", text=_t('验收出错（{0}），先停下来。可以再发一次 /goal。', short(e, 80)))
            await self.emit_meta()
            return {}
        if g is not self.goal or g["status"] != "active":
            # 验收那几秒里你点了“停止目标”或换了对话：验收结果不再采用（以前照样让它再干一轮，或者把“已停止”改回“完成”去核对）
            await self.update(idx, status="stopped", text=_t("目标已停止，这次验收的结果不再采用。"))
            return {}
        reason = short(v.get("reason") or "", 200).rstrip("。.；; ")   # 后面还要接“。”，免得出现“。。”（实测）
        # 卡片上给你看的是 say（一句大白话）；reason 写得细，留给模型自己看（以前卡片上贴的就是 reason，满是“文件清单”这类词）
        say = short(v.get("say") or "", 80).rstrip("。.；; ") or reason
        if self.interrupted and v["status"] != "done":
            # 验收时你按了停止：没完成的不再接着干（完成的照样算完成，只是不核对，见下面）
            g["status"], g["reason"] = "stopped", _t("你按了停止")
            await self.update(idx, status="stopped", text=_t('你按了停止。还没完成：{0}。要接着做就点“继续目标”。', say))
            await self.emit_meta()
            return {}
        if v["status"] == "done":
            g["status"], g["reason"] = "done", say
            skip = "" if self.interrupted else await asyncio.to_thread(self.verify_skip, g)   # 验收时你点了停止：不核对
            if skip is None:
                # 状态已经是“完成”：核对中途被停止、到了上限，成品照样算做完了；它再想停下时也不再验收。
                # 记下这时已经派过几次核对员（验收前它自己派的不算“核对过”）
                g["verify"], g["verify_from"], g["verify_n"] = "running", self.live_cost, self.checkers
                g["verify_back"] = self.checkers_back
                # 记下目标卡片和这时的条目数：最后判断不需要核对时，改卡片、收起那句“这次不需要核对”
                g["verify_card"], g["verify_item0"] = idx, len(self.items)
                mode = "deep" if g.get("verify_deep") else "standard"
                who = _t("深度核对员（高思考档逐条细查）") if mode == "deep" else _t("核对员（另一个模型）")
                note = _t('（{0}，改用标准核对）', g.pop('verify_fallback')) if g.get("verify_fallback") else ""
                # 改代码、做表格这类常常没有要核实的结论，会自己跳过：卡片上别先说“请核对员逐条核对”（2026-11-25 三个改代码的目标都跳过了）
                await self.update(idx, status="done", text=_t('目标达成：{0}。{1}有就请{2}逐条核对{3}。', say, VERIFY_LOOK, who, note))
                await self.emit_meta()
                return {"decision": "block", "reason": with_checkers(VERIFY_PROMPT, dict(self.s, verify_mode=mode))}
            if skip:
                g["verify"] = "no_money"
            await self.update(idx, status="done", text=_t('目标达成：{0}', say) + (_t('（{0}，没有核对）', skip) if skip else ""))
            await self.emit_meta()
            return {}
        spent = g.get("spent", 0) + self.live_cost
        if v["status"] == "needs_user":
            # 先于“花到预算”：验收员要你回答的问题照样给你看（以前花到 90% 时只说到预算了，问题被吞掉，也没法直接回复）
            near = spent >= g.get("budget", 1e9) * 0.9
            g["status"], g["reason"] = "waiting", say
            await self.update(idx, status="needs_user", text=one_stop(_t('需要你回答：{0}。回复后会自动继续这个目标。', say))
                              + (_t('（目标预算也快用完了：约 ${0:.2f} / ${1:g}）', spent, g['budget']) if near else ""))
            await self.emit_meta()
            return {}
        if v["status"] != "done" and spent >= g.get("budget", 1e9) * 0.9:
            g["status"], g["reason"] = "budget", _t('花到预算了（约 ${0:.2f} / ${1:g}）', spent, g['budget'])
            await self.update(idx, status="stopped", text=_t('还没完成（{0}），但已经花了约 ${1:.2f}，到预算了，先停下。觉得值得继续就点“继续目标”。', say, spent))
            await self.emit_meta()
            return {}
        if v["status"] == "continue":
            g["stall"] = g.get("stall", 0) + 1 if similar(reason, g.get("last_gap", "")) else 0
            g["last_gap"] = reason
            if g["stall"] >= 2:
                g["status"], g["reason"] = "stalled", _t('连续 3 次都卡在同一件事：{0}', say)
                await self.update(idx, status="stopped", text=_t('卡住了：连续 3 次都差同一件事（{0}）。为了不白花钱先停下。补充一点信息，或者把目标改小一点再继续。', say))
                await self.emit_meta()
                return {}
        hit = await asyncio.to_thread(ledger.spend_cap_hit, self.s, self.live_cost)
        if hit:
            g["status"], g["reason"] = "budget", hit[2]
            await self.update(idx, status="stopped", text=_t('还没完成（{0}），但{1}，先停下。', say, hit[1])
                                                           + ledger.cap_tail(hit, _t("可以在设置里调高每月上限。"),
                                                                             _t("明天会自动恢复，也可以在设置里调高每日上限后点“继续目标”。")))
            await self.emit_meta()
            return {}
        if g["rounds"] >= g["max"]:
            g["status"], g["reason"] = "stopped", _t('继续了 {0} 次还没完成', g['max'])
            await self.update(idx, status="stopped", text=_t('已经继续了 {0} 次还没完成，先停下来：{1}。你可以补充说明，或者把目标拆小一点再发 /goal。', g['max'], say))
            await self.emit_meta()
            return {}
        g["rounds"] += 1
        g["reason"] = say
        await self.update(idx, status="continue", text=_t('还没完成：{0}（第 {1}/{2} 次继续）', say, g['rounds'], g['max']))
        await self.emit_meta()
        nxt = short(v.get("next") or "", 200)
        return {"decision": "block",
                "reason": f"目标还没有完成：{reason}。" + (f"下一步：{nxt}。" if nxt else "")
                          + "请继续完成它，不要停下来问用户（除非缺少只有用户能提供的信息）；做完后自己验证，并说明怎么验证的。"
                          + "（这是程序自动验收的意见。跟用户说话时用大白话，不要提验收员、文件清单、hook 这些内部机制。）"}

    async def send(self, text: str, files: list[str], display: str | None = None) -> None:
        """display：对话里显示的字（/review 这类命令发出去的是一长段说明，对话里只显示命令本身）。"""
        # 先占住：下面通知界面时要等一下，以前这期间另一个窗口发的话、闲置压缩会同时开一轮（2026-12-05 审查发现）
        self.busy = True
        await self.mark_block_retried(text.strip(), display)    # 真发出去了，按钮才变灰（以前被拦下的也变灰）
        if self.goal and self.goal["status"] == "waiting":
            self.goal["status"] = "active"      # 你回答了，目标继续
            await self.emit_meta()
        self.short_cache = False                # 你自己发的话：人在，缓存保留 1 小时（隔一会儿再问也还在）
        g = self.goal
        # 目标已完成、核对没做完：这一句是补核对或接着改的话，这一轮的花费算进目标，做完把“核对没做完”改成“已核对”
        self.next_followup = g.get("id") if g and g.get("status") == "done" and g.get("verify") in ("unfinished", "no_money") \
            and (text.strip().rstrip("。.") == FIX_AGAIN or (display or "").startswith("/review")) else None
        # /review 就是标准核对（按设置里的核对员模型决定派几个），/review 深度 才派深度核对员。以前 /review 跟着设置走，
        # 默认深度时两个一模一样；钱不够深度、退回标准核对后点“补上核对”，反而又发起更贵的深度核对
        prompt = with_checkers(text, dict(self.s, verify_mode="standard"))
        if text.strip().rstrip("。.") == FIX_AGAIN:   # 核对员查完、改成品时停下了：照同样的规矩接着改
            prompt = f"{FIX_AGAIN}。{FIX_RULE}已经改过的不要重复改。成品开头的“核对结果”小段没有就加上。最后用两三句话说改了什么。"
            display = display or text
        display = display or (text if prompt == text else None)
        prompt = with_files(prompt, files)
        self.start_job(self._turn(prompt, display=display or "/review", files=[Path(f).name for f in files]))

    async def change_cap(self, cap: float | None, ws=None) -> None:
        """正在做的这件事改“最多花多少”。已经花掉的比它多：不照办，免得一点就被停下，改成先说一声。"""
        g = self.goal
        on_goal = bool(self.busy and self.goal_in_turn and g and g["status"] == "active")
        used = (g.get("spent", 0) if on_goal else 0) + self.live_cost
        if not self.busy or self.turn_kind != "normal" or self.goal_in_turn and not on_goal:
            return
        if cap and cap <= used + 0.01:
            await self.toast(ws, _t('这件事已经花了约 ${0:.2f}，上限要比它大。想现在就停，点停止。', used), "error")
            return
        if on_goal:
            g["budget"] = cap or round(g.get("spent", 0) + self.goal_budget_for(g.get("text") or ""), 4)
            g.pop("cap", None)
            if cap:
                g["cap"] = cap
        else:
            self.turn_cap = cap
        self.money_level = -1                   # 上限变了：按新的重新提醒
        await self.emit_meta()
        await self.sync_journal()

    async def handoff(self) -> None:
        async def job():
            started = time.time()
            await self._turn(HANDOFF_PROMPT, display=_t("请把目前的进度写进 PROGRESS.md，准备交接"))
            if self.result_seen and self.result_ok and not self.interrupted:
                if not progress_written(started):
                    # 2026-12-09 定时审查发现：以前只看这一轮正常结束，Agent 没写文件也照样换新对话、显示“已读取”，
                    # 旧对话的上下文就丢了
                    await self.notice("error", _t('交接没完成：{0} 没有写出来，还留在原来的对话里。可以再点一次交接。', HANDOFF_FILE))
                    return
                old_title = self.title
                await self.close_client()
                if self.user_stopped:       # 关旧程序的那几秒里你点了停止：不开始第二轮（以前停止标记被下一轮开头清掉，照样跑）
                    await self.notice("info", _t("已停止：进度已经写进 PROGRESS.md，还没开新对话接着做。"))
                    return
                # 停下没做完、在等你回答的目标也带到新对话：目标条、“继续目标”都还在（以前只带了排队的，
                # 这个目标直接没了，等回答的那个也没记账，2026-12-05 审查发现）
                g = self.goal if self.goal and self.goal.get("status") in ("stopped", "budget", "stalled", "waiting") else None
                self.reset_state(keep_queue=True)   # 排着的消息、目标接到新对话里做（以前悄悄清掉，一条也没发）
                self.goal = g
                self.title = self.pending_title = short(_t("接续：") + old_title, 40)
                await self.emit(self.snapshot())
                await self._turn(HANDOFF_RESUME, display=_t("接着之前的任务继续（已读取 PROGRESS.md）"))
        self.start_job(job())

    async def compact(self) -> None:
        self.start_job(self._turn("/compact " + COMPACT_INSTRUCTIONS,
                                  display=_t("压缩上下文：把前面的内容总结一下，后面每一轮更省钱")))

    async def _turn(self, prompt: str, display: str | None = None, files: list[str] | None = None) -> None:
        started = time.time()
        self.turn_started = started
        self.live_cost = 0.0
        self.last_cap_check, self.cap_stop_sent, self.cap_idx = started, False, None
        self.live_streams = {}
        self.live_reqs = []
        self.live_ids, self.live_sub, self.sub_keys = set(), {}, {}
        self.retry_idx = None
        self.silent_tools = self.nudges = 0
        self.hold_at, self.holds, self.swapped = 0.0, 0, ""
        self.checkers = self.checkers_back = 0
        self.checker_ids, self.reports = set(), set()
        self.money_level = -1
        self.interrupted = False
        self.user_stopped = False
        self.result_seen = False
        self.result_ok = False
        self.fail, self.moved, self.turn_open = "", False, True
        self.fail_until, self.fail_limit = 0.0, ""
        self.goal_in_turn = bool(self.goal and self.goal["status"] == "active")
        self.followup_goal, self.next_followup = getattr(self, "next_followup", None), None
        self.turn_kind = "compact" if prompt.startswith("/compact") else "normal"
        # 目标按目标预算管，压缩只做它自己的事：都不用“这件事最多花”
        self.turn_cap, self.next_cap = None if self.goal_in_turn or self.turn_kind == "compact" else self.next_cap, None
        self.last_turn_cost = 0.0
        self.compact_post = None          # 这一轮有没有压缩，看这一轮自己的分界线（不用上一次压缩留下的数）
        self.compact_items = []           # 这一轮加的压缩分界线（位置）：轮末从对话记录里补上总结
        if prompt.startswith("/compact") or prompt in (HANDOFF_PROMPT, HANDOFF_RESUME):
            # 压缩、交接这一轮不能“重新生成”：以前会把上一句已经答过的话再发一遍（再花一次钱，甚至再改一次文件）
            self.last_turn = None
        else:
            # 记下是不是目标的一轮：出错后点“重试”，目标照样接着验收、照样算目标的预算（以前重试就没了目标模式）
            # 也记下是不是“补上核对 / 接着改”那一轮：重试时花的钱照样算进目标
            self.last_turn = (prompt, display, files, self.goal.get("id") if self.goal_in_turn else None, self.followup_goal)
        if not self.title:
            self.title = short(display or prompt, 40)
        if not self.first_display:
            self.first_display = display or prompt
        await self.add({"kind": "user", "text": display if display is not None else prompt, "files": files or []})
        await self.emit_meta()
        await self.sync_journal()
        if not self.s["api_key"]:
            await self.notice("error", _t("还没有设置 API key。点左下角“设置”，把 key 粘贴进去。"), "settings")
            return
        blocked = await self.over_limit(prompt)
        if blocked:
            hit = await asyncio.to_thread(ledger.spend_cap_hit, self.s) if self.queue else None
            if hit and hit[0] == "day" and self.s.get("auto_resume", True) and not self.user_stopped:
                await self.queue_until_tomorrow(self.queue.pop(0), hit[2])
                self.busy = True        # 只是每日上限到了：你刚发的这句没发出去，排着的留到零点以后
            dropped = list(self.queue)
            self.queue.clear()          # 排队的消息也先不发，不然每条都要提示一遍
            await self.release_buttons(dropped + [{"text": prompt, "display": display}])
            if self.goal_in_turn:       # 目标这一轮到了上限，没发出去：别一直显示“进行中”
                fresh = self.goal.get("rounds", 0) == 0 and not self.goal.get("spent")
                # 一步也没做的才算“没有开始”、不记账；做过几轮的（你回答问题后、点了继续目标）照实记成花到上限
                self.goal["status"], self.goal["reason"] = ("stopped", _t("到了花费上限，没有开始")) if fresh else ("budget", blocked[0])
                self.goal["not_started"] = bool(fresh)
                self.goal["not_run"] = fresh
            await self.notice("error", blocked[0] + dropped_note(dropped), blocked[1])
            await self.emit_meta()
            return
        try:
            await asyncio.to_thread(snapshots.snapshot_user_changes)
            if self.goal_in_turn and not self.short_cache and any(q.get("goal") for q in self.queue):
                # 一下子排了好几个目标：第一个刚开始，后面的就排进来了。它做完同样会马上换新对话，
                # 缓存也只要保留 5 分钟（以前第一个总是 1 小时；实测这样一个目标多花约 $0.2）
                self.short_cache = True
            await self.ensure_client()
            if self.interrupted:          # 连接期间你点了停止
                await self.notice("info", _t("已停止。"))
                return
            await self.client.query(prompt)
            async for msg in self.client.receive_response():
                await self.handle(msg, prompt, started)
        except ResultError as e:
            if not self.result_seen:
                self.fail = common.is_transient(str(e))
                self.note_limit(str(e))
                await self.notice("error", explain_exception(e))
            await self.close_client()       # 进程可能已经退出，下一句话重新连接
        except SandboxNotReady as e:
            log(f"sandbox not ready: {e.args!r}")
            await self.notice("error", str(e), "settings")
        except Exception as e:  # noqa: BLE001
            log(traceback.format_exc())
            # 干到一半 Claude 程序自己退出了（崩溃、内存不够）：也当成过一会儿能好的，重新连上接着做
            self.fail = common.is_transient(str(e)) or (_t("Claude 程序意外退出")
                                                        if isinstance(e, ProcessError) and self.live_reqs
                                                        and not common.spend_limit(str(e)) else "")
            self.note_limit(str(e))
            await self.notice("error", explain_exception(e))
            await self.close_client()   # 进程可能坏了，下一句话重新连
        finally:
            self.moved = bool(self.live_reqs)
            await self.finish_streams()
            await self.steer_leftover()
            if self.retry_idx is not None and self.retry_idx < len(self.items):
                # “服务器繁忙，N 秒后自动重试……不用管它”：重试用完失败了、或你点了停止，改掉这句
                # （以前一直留着“不用管它”，和下面的出错提示矛盾，2026-12-05 审查发现）
                idx, self.retry_idx = self.retry_idx, None
                label = self.items[idx].get("label") or _t("服务器出了点问题")
                await self.update(idx, level="info", text=(_t('{0}，重试后已恢复。', label) if self.result_ok
                                                           else _t('{0}：已停止，不再重试。', label) if self.interrupted
                                                           else _t('{0}，自动重试后还是没成功，原因见下面的提示。', label)))
            for fut, _ in list(self.pending.values()):
                if not fut.done():
                    fut.set_result(None)
            await self.update_context()
            if self.turn_cap and self.money_level >= 3 and self.result_ok and not self.interrupted:
                # 它自己赶在上限前收了尾：没做完的话，一点就能接着做（到了上限被停下的那种，说明里已经带着按钮）
                await self.notice("tip", _t('这件事的上限 ${0:g} 快用完了，它先收了尾。还有没做完的，可以再给一份接着做。', self.turn_cap),
                                  "more", send_text=MORE_TEXT, cap=self.turn_cap)

    async def over_limit(self, prompt: str) -> tuple[str, str] | None:
        """发新消息之前先看花费：到了上限就不发，一分钱也不再花（以前到了上限还能接着发，每句话都会再花一次请求）。"""
        spent = self.cost_offset + self.cost_seen
        if spent >= self.s["budget"] and prompt not in (HANDOFF_PROMPT, HANDOFF_RESUME):
            return (_t('这个对话已经花到上限 ${0:g}（约 ${1:.2f}），为了不超支，这句话没有发出去。点“新对话”继续，或者在设置里调高“单个对话花费上限”。', self.s['budget'], spent), "new")
        hit = await asyncio.to_thread(ledger.spend_cap_hit, self.s)
        if hit:
            tail = ledger.cap_tail(hit, _t("可以在设置里调高“每月花费上限”，或者等下个月额度到账。"),
                                   _t("明天会自动恢复；着急的话在设置里调高“每日花费上限”。"))
            return _t('{0}，为了不超支，这句话没有发出去。{1}', hit[1], tail), "settings"
        return None

    async def retry(self) -> None:
        if not self.last_turn:
            return
        prompt, display, files, gid, fu = (*self.last_turn, None, None)[:5]
        g = self.goal
        if gid and g and g.get("id") == gid and g.get("status") == "done":
            # 目标已经完成：重发整段目标提示时既不验收、也不受目标预算管（2026-12-02 审查发现），不在这里重做
            await self.notice("info", _t("这个目标已经完成了。要重新做，请再发一次 /goal。"))
            return
        plan_text = display[6:] if display and display.startswith("/plan ") and prompt.startswith(display[6:]) else ""
        if plan_text:
            # 重试 /plan 那一轮：按 /plan 重新开始（先进方案模式）。以前直接重发“先不要动手”的说明，却不在方案模式里
            await self.start_plan(plan_text)
            return
        # 先占住：下面换模型最多要等 10 秒，以前这期间另一个窗口发的话会同时开一轮（2026-12-05 审查发现）
        self.busy = True
        if gid and g and g.get("id") == gid and g.get("status") in ("stopped", "budget", "stalled", "max", "waiting"):
            # 按“继续目标”的办法：次数、卡住计数清零，再给一份预算，换成目标用的模型。以前只把状态改回“进行中”：
            # 花到预算停下的，第一次请求就又被停下（白读一遍整段对话）；次数到上限的，下一次验收马上又停
            if g.get("status") != "waiting":
                g.update(rounds=0, stall=0, last_gap="")
                g["budget"] = round(g.get("spent", 0) + self.goal_share(g), 4)
            g.update(status="active", reason="")
            g.pop("by_user", None)
            await self.use_goal_model()
            g["model"] = self.model
            await self.emit_meta()
        if await self.cancelled_before_start(_t("重试")):     # 换模型那几秒里点了停止：不开始
            return
        if fu and g and g.get("id") == fu:
            self.next_followup = fu       # 重试“补上核对 / 接着改”那一轮：花的钱照样算进目标（以前重试的这一轮不算）
        self.start_job(self._turn(prompt, display=display, files=files))

    async def track_live_cost(self, msg) -> None:
        """边干边算钱：每次模型请求开始时按输入算一次，输出 token 增加时补上。只是估算，最终以本轮结算为准。"""
        ev = msg.event or {}
        key = msg.parent_tool_use_id or "main"
        kind = ev.get("type")
        now = time.time()
        if kind == "message_start":
            # 一次模型请求开始：记下这次请求的明细（像 OpenRouter 的 Activity：模型、各类 token、首字延迟、速度、花费）
            m = ev.get("message") or {}
            u = m.get("usage") or {}
            cc = u.get("cache_creation") or {}
            r = {"model": m.get("model") or "", "who": "main" if key == "main" else "helper",
                 "in": int(u.get("input_tokens", 0) or 0), "cr": int(u.get("cache_read_input_tokens", 0) or 0),
                 "cw": int(u.get("cache_creation_input_tokens", 0) or 0),
                 "w1h": cc.get("ephemeral_1h_input_tokens"), "w5m": cc.get("ephemeral_5m_input_tokens"),
                 "out": int(u.get("output_tokens", 0) or 0), "t0": now, "first": None, "t1": None, "stop": None}
            r["p"] = price_for(r["model"], r["in"] + r["cw"] + r["cr"])
            self.live_streams[key] = r
            self.live_reqs.append(r)
            if m.get("id"):
                self.live_ids.add(m["id"])
            self.live_cost += req_cost(r)
            if key == "main":                  # 对话有多长也边做边更新：以前整个任务期间都是开始时的数，新对话就一直是 0
                self.context_tokens = self.main_tokens() or self.context_tokens
        elif kind == "message_delta":
            s = self.live_streams.get(key)
            out = int(((ev.get("usage") or {}).get("output_tokens", 0)) or 0)
            if s and out > s["out"]:
                if s["p"]:
                    self.live_cost += (out - s["out"]) * s["p"][1] / 1e6
                s["out"] = out
            if s:
                s["stop"] = (ev.get("delta") or {}).get("stop_reason") or s["stop"]
        elif kind == "content_block_delta":
            s = self.live_streams.get(key)
            if s and s["first"] is None:
                s["first"] = now           # 第一个字出来了：首字延迟 = 这时 - 请求开始
            if s:                          # 已经输出了多少字：中途停止时用来估算输出 token（停止的请求不会报告输出数）
                d = ev.get("delta") or {}
                s["chars"] = s.get("chars", 0) + len(d.get("text") or d.get("thinking") or d.get("partial_json") or "")
            return
        elif kind == "message_stop":
            s = self.live_streams.get(key)
            if s:
                s["t1"] = now
            return
        else:
            return
        await self.check_live_budget()

    def add_sub_usage(self, mid: str | None, model: str, u) -> bool:
        """帮手的一次请求补进本轮实时花费：按请求编号记着已经算了多少，只补差价（已按流式算过的主模型请求不算）。"""
        if not isinstance(u, dict) or not mid or mid in self.live_ids:
            return False
        cc = u.get("cache_creation") or {}
        r = {"model": model or "", "who": "helper", "in": int(u.get("input_tokens", 0) or 0),
             "cr": int(u.get("cache_read_input_tokens", 0) or 0), "cw": int(u.get("cache_creation_input_tokens", 0) or 0),
             "w1h": cc.get("ephemeral_1h_input_tokens"), "w5m": cc.get("ephemeral_5m_input_tokens"),
             "out": int(u.get("output_tokens", 0) or 0)}
        r["p"] = price_for(r["model"], r["in"] + r["cw"] + r["cr"])
        add = req_cost(r) - self.live_sub.get(mid, 0.0)
        if add <= 0:
            return False
        self.live_sub[mid] = self.live_sub.get(mid, 0.0) + add
        self.live_cost += add
        return True

    async def track_sub_cost(self, msg) -> None:
        """帮手（子代理，比如核对员）的请求不发流式数据，只在完整消息里带用量（实测）。输入、缓存是准的，
        输出 token 只是半截（16 / 99、24 / 1691），最后一次回答根本不发——帮手做完时再按它的记录文件补准（settle_sub_cost）。"""
        if msg.message_id and isinstance(msg.usage, dict):
            self.sub_keys[usage_key(msg.usage)] = msg.message_id
        if self.add_sub_usage(msg.message_id, msg.model, msg.usage):
            await self.check_live_budget()

    async def settle_sub_cost(self, result: dict, tool_use_id: str | None) -> None:
        """帮手做完：按它自己的记录文件把每次请求的最终用量补齐。结果到的时候，最后一次请求（它的回答）往往还没写进
        记录文件（实测），可结果里带着这一次的准确用量：按输入那一侧的 token 数认出是不是流里见过的同一次请求，只补差价。"""
        aid = str(result.get("agentId") or "")
        rows = await asyncio.to_thread(sub_usage, self.session_id or "", aid) if aid else []
        last = result.get("usage")
        if isinstance(last, dict):
            known = dict(self.sub_keys)
            known.update({usage_key(u): mid for mid, _, u in rows})
            mid = known.get(usage_key(last)) or f"agent-last:{aid or tool_use_id}"
            rows = rows + [(mid, str(result.get("resolvedModel") or ""), last)]
        if any([self.add_sub_usage(mid, model, u) for mid, model, u in rows]):
            await self.check_live_budget()

    async def cap_notice(self, text: str, action: str | None = None, **extra) -> None:
        """花到上限、程序自己叫停的说明。记住它在哪：停下来之前还会冒出几步，最后要挪到最下面。"""
        self.cap_idx = len(self.items)
        await self.notice("tip", text, action, **extra)

    async def stopped_notice(self) -> None:
        """这一轮被停下了。花到上限停的：把原因放到最后；以前最后只有一句“已停止”，原因压在前面几步上面，回来看不明白。"""
        idx, self.cap_idx = self.cap_idx, None
        if idx is None or idx >= len(self.items):
            await self.notice("info", _t("已停止。"))
            return
        said = {k: v for k, v in self.items[idx].items() if k != "hidden"}      # 按钮（“再给一份接着做”）也跟着挪
        await self.update(idx, hidden=True)
        await self.add(said)

    async def check_live_budget(self) -> None:
        g = self.goal
        over = g and g.get("spent", 0) + self.live_cost >= g.get("budget", 1e9) and not self.interrupted
        stopping = False      # 这次已经因为目标预算叫停了：同一刻月 / 日上限也到了，不再停第二次、发第二条（2026-12-05 审查发现）
        if over and g["status"] == "active":
            g["status"] = "budget"
            g["reason"] = _t('花到预算了（约 ${0:.2f} / ${1:g}）', g.get('spent', 0) + self.live_cost, g['budget'])
            g["cut"] = True                     # 没经过验收就停了：成品可能已经差不多了
            await self.cap_notice(_t('目标模式花到预算 ${0:g} 了，先停下来。觉得值得继续就点顶部的“继续目标”。', g['budget']))
            self.bg(self.stop(user=False))      # 不是你点的停止：后面排着的目标照常做
            stopping = True
        elif over and g["status"] == "done" and g.get("verify") == "running" and not g.get("verify_stop"):
            sent = self.checkers - g.get("verify_n", 0)
            if (sent > 0 and self.checkers_back - g.get("verify_back", 0) >= sent
                    and g.get("spent", 0) + self.live_cost < g["budget"] + self.last_words()):
                # 核对员都交了结果：钱已经花了，再花几毛让它把查出来的告诉你，然后才停。帮手的花费是它做完时才补准的，
                # 以前一补就超、当场停下，总是停在它正要说结果的那一刻
                if not g.get("verify_tell"):
                    g["verify_tell"] = True
                    await self.notice("tip", _t('目标预算 ${0:g} 用完了。核对员已经查完，先让它把结果告诉你再停（多花几毛钱）。', g['budget']))
            else:
                # 核对也算在目标预算里：花到了就停下核对（目标本身已经验收通过，照样算完成）
                g["verify_stop"] = True
                await self.cap_notice(_t('核对花到目标预算 ${0:g} 了，先停下。目标本身已经验收通过。', g['budget']))
                self.bg(self.stop(user=False))
                stopping = True
        elif (self.turn_cap and self.live_cost >= self.turn_cap and not self.interrupted and not self.cap_stop_sent
              and not self.result_seen):
            await self.cap_notice(_t('到了你给这件事定的上限 ${0:g}，先停下了。已经写好的文件都留着。', self.turn_cap),
                                  "more", send_text=MORE_TEXT, cap=self.turn_cap)
            self.bg(self.stop(user=False))      # 不是你点的停止：后面排着的照常做
            stopping = True
        if stopping:
            self.cap_stop_sent = True
        if not self.interrupted and not self.cap_stop_sent and time.time() - self.last_cap_check > 5.0:
            # 这一轮进行中也按实时花费查每月 / 每日上限：Claude 程序手里的额度是连接时算的，
            # 之后命令行版、批量处理、别的窗口花的钱它看不见，以前这一轮能冲过上限（2026-12-03 /audit 审旧版时提出）
            self.last_cap_check = time.time()
            hit = await asyncio.to_thread(ledger.spend_cap_hit, self.s, self.live_cost)
            if hit and not self.interrupted and not self.cap_stop_sent:
                self.cap_stop_sent = True
                self.note_day_cap(hit)
                if g and g["status"] == "active":
                    g["status"], g["reason"], g["cut"] = "budget", hit[2], True
                await self.cap_notice(_t('{0}，这一轮先停下。', hit[1]) + ledger.cap_tail(
                    hit, _t("可以在设置里调高每月上限。"), _t("明天会自动恢复，也可以在设置里调高每日上限。")))
                self.bg(self.stop(user=False))
        if time.time() - self.last_live_emit > 1.0:
            self.last_live_emit = time.time()
            await self.emit({"op": "live", "cost": round(self.live_cost, 5), "ctx": self.context_tokens})

    async def end_thinking(self) -> None:
        if self.think_idx is not None:
            idx, self.think_idx = self.think_idx, None
            secs = max(1, round(time.time() - self.items[idx].get("started", time.time())))
            await self.update(idx, streaming=False, seconds=secs)

    async def finish_streams(self) -> None:
        await self.end_thinking()
        for idx in self.stream_q:
            it = self.items[idx]
            if it.get("text", "").strip():
                await self.update(idx, html=render_md(it["text"]), streaming=False)
            else:
                await self.update(idx, hidden=True, streaming=False)
        self.stream_q.clear()

    async def on_retry(self, data: dict) -> None:
        """Claude 程序在自动重试（服务器繁忙 529、限流 429、网络断了）：告诉用户在等什么，而不是干转圈。"""
        status = data.get("error_status")
        label, detail = {529: (_t("Anthropic 服务器繁忙"), _t("过载很常见，一般很快恢复")),
                         429: (_t("请求被限流"), _t("发得太快，或者速率、额度到上限了"))}.get(
            status, (_t("服务器没有响应"), _t("可能是网络或服务器的问题")) if data.get("no_response") or status is None
            else (_t('服务器出错（{0}）', status), _t("通常是临时的")))
        if status == 502 and keyproxy.ACTIVE is not None and keyproxy.ACTIVE.down_at:
            label, detail = _t("连不上 Anthropic 服务器"), _t("检查一下网络或 VPN")
        secs = max(1, round((data.get("retry_delay_ms") or 0) / 1000))
        text = (_t('{0}（{1}），{2} 秒后自动重试（第 {3}/{4} 次）。不用管它；等太久可以点停止。', label, detail, secs, data.get('attempt', '?'), data.get('max_retries', '?')))
        if self.retry_idx is None:
            self.retry_idx = await self.add({"kind": "notice", "level": "warn", "text": text, "action": None,
                                             "label": label})
        else:
            await self.update(self.retry_idx, text=text, label=label)

    def swap_cost(self) -> float:
        """现在换成备用模型要多花多少：缓存是分模型的，整个对话得按“写缓存”的价重新读一遍。"""
        new, old = price_for(self.s.get("fallback_model")), price_for(self.model)
        if not new or not old:
            return 0.0
        return max(0.0, (self.main_tokens() or self.last_ctx) * (new[0] * cache_write_mult() - old[2]) / 1e6)

    async def wait_out(self, status: int) -> float | None:
        """服务器繁忙、连不上，主对话的一次请求没发成：返回几秒后再发一次，None = 不等，照常告诉 Claude 程序。
        Claude 程序等二十来秒就换成备用模型，而且这一轮后面都用它。对话短时换了就换了；长的先等它恢复，
        2027-01-02 的真实任务里快做完时换了一次：那一步花了 $1.07，平时只要 $0.1，最后的总结也是小一号的模型写的。"""
        spare = self.s.get("fallback_model")
        if not self.busy or self.interrupted or not spare or model_key(spare) == model_key(self.model):
            return None                       # 没有备用模型：Claude 程序自己会多等一阵，等不到再由“接着做”那一套管
        extra, now = self.swap_cost(), time.time()
        if extra < SWAP_CHEAP or self.swapped:
            return None
        self.hold_at = self.hold_at or now
        if now - self.hold_at >= HOLD_MAX:
            return None
        secs = HOLD_STEPS[min(self.holds, len(HOLD_STEPS) - 1)]
        self.holds += 1
        offline = keyproxy.ACTIVE is not None and keyproxy.ACTIVE.down_at
        log(f"hold: status={'offline' if offline else status} try={self.holds} wait={secs}s swap would cost ${extra:.2f}")
        label = _t("连不上 Anthropic 服务器") if offline else _t("Anthropic 服务器繁忙")
        text = _t('{0}，先等它恢复，{1} 秒后再试。不急着换成 {2}：前面的内容要重新读一遍，约多花 ${3:.2f}。最多等 {4} 分钟，不用管它。',
                  label, secs, model_label(spare), extra, max(1, round(HOLD_MAX / 60)))
        if self.retry_idx is None:
            self.retry_idx = await self.add({"kind": "notice", "level": "warn", "text": text, "action": None, "label": label})
        else:
            await self.update(self.retry_idx, text=text, label=label)
        return secs

    async def model_swapped(self, msg) -> bool:
        """主对话的这次请求换了模型（繁忙时 Claude 程序会换成备用的）：说一声换了什么、多花了多少。"""
        ev = msg.event or {}
        m = ev.get("message") or {} if ev.get("type") == "message_start" else {}
        new = m.get("model") or ""
        if msg.parent_tool_use_id or not new or not self.model or model_key(new) in (None, model_key(self.model)) or self.swapped:
            return False
        self.swapped = new
        extra = self.swap_cost()
        text = _t('{0} 一直没恢复，这一轮后面换成 {1} 接着做，你下一句话会用回 {0}。', model_label(self.model), model_label(new))
        if extra >= 0.05:
            text += _t('前面的内容要重新读一遍，约多花 ${0:.2f}。', extra)
        text += _t("宁可多等也不想换：在设置里把“主模型出错、繁忙时换用”选成和主模型一样的。")
        log(f"model swapped: {self.model} -> {new} extra ${extra:.2f}")
        idx, self.retry_idx = self.retry_idx, None
        if idx is not None:
            await self.update(idx, level="warn", text=text)
        else:
            await self.notice("warn", text)
        return True

    async def retry_recovered(self) -> None:
        self.hold_at, self.holds = 0.0, 0
        if self.retry_idx is not None:
            idx, self.retry_idx = self.retry_idx, None
            await self.update(idx, level="info", text=_t('{0}，重试后已恢复。', self.items[idx].get('label', _t('服务器出了点问题'))))

    async def on_blocked(self, b) -> None:
        """Claude 程序自己的“智能判断”拦下了一步：本来只在步骤里显示一个小红叉，用户看不出发生了什么。
        这里用大白话说清楚拦了什么、为什么；能放行的给一个“允许这一步”按钮（官方做法：用户亲口点名这一步就算明确同意），
        并记到 logs/blocked.log，以后同类拦截多了再有针对性地调教它。"""
        text = str(b.content)
        m = re.search(r"Reason:\s*\[([^\]]+)\]", text)
        rule = m.group(1).strip() if m else ""
        it = self.items[self.tool_idx[b.tool_use_id]] if b.tool_use_id in self.tool_idx else {}
        what, cmd = it.get("desc") or _t("一个操作"), it.get("detail") or ""
        cn = BLOCK_REASONS_CN.get(rule.lower(), "")
        hard = rule.lower() in HARD_BLOCKS
        try:
            with BLOCKED_LOG.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"time": dt.datetime.now().isoformat(timespec="seconds"), "session": self.session_id,
                                    "tool": it.get("name"), "what": what, "command": cmd, "rule": rule},
                                   ensure_ascii=False) + "\n")
        except OSError:
            pass
        why = _t('（它觉得{0}）', cn) if cn else _t('（规则：{0}）', rule) if rule else ""
        shown = visible(cmd or what)   # 下面原样完整显示的内容；同意时发出去的也只有这些，不藏任何看不到的字
        allow = not hard and len(shown) <= 600
        tail = (_t("这类操作不能放行，Agent 会换别的办法。") if hard else
                _t("Agent 会先换别的办法；如果下面这一步正是你要它做的，看清楚后点按钮让它重试。") if allow else
                _t("这一步内容太长，为了安全不提供一键放行；确实需要的话，看清楚后自己在输入框里说明。"))
        await self.add({"kind": "notice", "level": "warn", "text": _t('智能判断拦下了一步{0}。{1}', why, tail),
                        "block_cmd": shown, "action": "allow_blocked" if allow else None, "used": False,
                        "retry_text": f"我确认要执行刚才被智能判断拦下的这一步：{shown}。这正是我要的，请重试。"
                                      if allow else ""})

    async def mark_block_retried(self, text: str, display: str | None = None) -> None:
        """“允许这一步”“接着改”“补上核对”只能用一次：发出去以后按钮变灰（刷新页面、断线重连、第二个窗口里也一样），
        不会重复排队、重复花钱（以前后两个只在当前窗口里变灰，重连后又能点，再点就再花一次）。"""
        for i, it in enumerate(self.items):
            if it.get("kind") != "notice" or it.get("used"):
                continue
            if (it.get("retry_text") and it["retry_text"] == text) or (it.get("send_text") and it["send_text"] == text) \
                    or (it.get("send_cmd") and display and it["send_cmd"] == display):
                await self.update(i, used=True)

    async def release_buttons(self, dropped: list[dict]) -> None:
        """排着的消息没发就被清掉了（点了停止、到了上限、取消排队）：它们对应的“允许这一步”“接着改”“补上核对”按钮恢复能点
        （以前一直显示“已让它重试”，其实没发出去，2026-12-05 审查发现）。"""
        for q in dropped:
            display = q.get("display")
            said = {str(q.get("text") or "").strip(), str(display or "").strip()} - {""}   # “接着改”发出去的是长说明，显示的是原话
            for i, it in enumerate(self.items):
                if it.get("kind") == "notice" and it.get("used") and (
                        it.get("retry_text") in said or it.get("send_text") in said
                        or (it.get("send_cmd") and display and it["send_cmd"] == display)):
                    await self.update(i, used=False)

    async def unsent(self, ws, m: dict, why: str) -> None:
        """发来的话这时不能发、也不能排队：原话退回这个窗口（输入框是空的就放回去），并说明原因。"""
        text = str(m.get("text") or "").strip()
        kind = m.get("type")
        if kind == "goal":
            g = goal_text_of(m)
            text = goal_display(g) if g else text
        elif kind == "plan" and text:
            text = f"/plan {text}"
        elif m.get("display") and str(m.get("display")).startswith("/"):
            text = str(m["display"])           # /review 这类命令：退回命令本身，不是发出去的那一长段说明
        files = [f for f in (m.get("files") or []) if isinstance(f, str)]
        await self.emit({"op": "unsent", "text": text, "files": files, "why": why}, only=ws)

    async def handle(self, msg, prompt: str, started: float) -> None:
        if isinstance(msg, StreamEvent):
            if not await self.model_swapped(msg) and (self.retry_idx is not None or self.hold_at):
                await self.retry_recovered()
            await self.track_live_cost(msg)
            if msg.parent_tool_use_id:
                return
            ev = msg.event or {}
            kind = ev.get("type")
            block_type = (ev.get("content_block") or {}).get("type")
            delta_type = (ev.get("delta") or {}).get("type")
            before = self.msg_block
            if kind == "message_start":
                self.msg_block, self.msg_thinks = "", []
            elif kind == "content_block_start":
                self.msg_block = block_type
            if kind == "content_block_start" and block_type == "thinking":
                await self.end_thinking()
                self.think_idx = await self.add({"kind": "thinking", "text": "", "streaming": True,
                                                 "note": before == "thinking", "started": time.time()})
                self.msg_thinks.append(self.think_idx)
            elif kind == "message_delta" and no_reasoning(ev.get("usage")):
                for idx in self.msg_thinks:
                    if self.items[idx]["text"].strip():
                        await self.update(idx, note=True)
            elif kind == "content_block_delta" and delta_type == "thinking_delta" and self.think_idx is not None:
                piece = ev["delta"].get("thinking", "")
                if piece:
                    self.items[self.think_idx]["text"] += piece
                    await self.emit({"op": "delta", "idx": self.think_idx, "text": piece})
            elif kind in ("content_block_stop", "message_stop"):
                await self.end_thinking()
            elif kind == "content_block_start" and block_type == "text":
                self.stream_q.append(await self.add({"kind": "assistant", "text": "", "html": "", "streaming": True}))
            elif kind == "content_block_delta" and delta_type == "text_delta":
                piece = ev["delta"].get("text", "")
                if not self.stream_q:
                    self.stream_q.append(await self.add({"kind": "assistant", "text": "", "html": "", "streaming": True}))
                idx = self.stream_q[-1]
                self.items[idx]["text"] += piece
                await self.emit({"op": "delta", "idx": idx, "text": piece})
            return

        if isinstance(msg, SystemMessage):
            data = msg.data or {}
            if msg.subtype == "init" and data.get("session_id"):
                self.session_id = data["session_id"]
                await self.emit_meta()
            elif msg.subtype == "api_retry":
                await self.on_retry(data)
            elif msg.subtype == "compact_boundary":
                meta = data.get("compact_metadata") or {}
                pre, post = meta.get("pre_tokens"), meta.get("post_tokens")
                sizes = f"（{pre // 1000}K → {max(1, post // 1000)}K token）" if isinstance(pre, int) and isinstance(post, int) else ""
                self.compact_post = post if isinstance(post, int) else None
                self.money_level = -1          # 花费上限的提醒跟着早期内容一起被压缩掉了：下一步再说一遍
                # 对话里加一条“这里压缩过一次”的分界线（重新打开历史时也是这样显示）；总结这一轮结束后从对话记录里补上
                item = compacted_item(meta, "idle" if self.idle_run is not None else None)
                self.compact_items.append(await self.add(item))
                if self.idle_run is not None:
                    self.idle_run["pre_meta"] = pre if isinstance(pre, int) else None   # 闲置压缩：做完再一起说明
                elif meta.get("trigger") == "manual":
                    await self.notice("info", _t('已压缩上下文{0}：前面的内容总结成了要点，后面每一轮更省钱。', sizes))
                else:
                    await self.notice("info", _t('对话比较长了，已经自动压缩了早期内容{0}，后面每一轮更省钱。点上面分界线里的“压缩时写的总结”能看到它还记得什么。', sizes))
            return

        if isinstance(msg, AssistantMessage):
            nested = msg.parent_tool_use_id is not None
            if nested:
                await self.track_sub_cost(msg)
            if msg.error and not nested:
                # Claude 程序自己生成的英文报错（“Invalid API key”之类，不是模型的回答）：
                # 这一轮结束时会用中文说明原因和怎么办，这里不再重复显示英文原文
                return
            for b in msg.content:
                if isinstance(b, TextBlock) and not nested:
                    if not b.text.strip():
                        if self.stream_q:
                            await self.update(self.stream_q.pop(0), hidden=True, streaming=False)
                        continue
                    self.silent_tools = 0          # 跟用户说过话了，重新数
                    if self.stream_q:
                        await self.update(self.stream_q.pop(0), text=b.text, html=render_md(b.text), streaming=False)
                    else:
                        await self.add({"kind": "assistant", "text": b.text, "html": render_md(b.text),
                                        "streaming": False})
                elif isinstance(b, ToolUseBlock):
                    if not nested and b.name == "TaskCreate":
                        inp = b.input or {}
                        self.task_pending[b.id] = {"subject": str(inp.get("subject") or inp.get("description") or "")[:120],
                                                   "active": str(inp.get("activeForm") or "")[:120]}
                    elif not nested and b.name == "TaskUpdate":
                        plan_on_update(self.plan, b.input or {})
                        await self.emit_meta()
                    elif not nested and b.name == "Agent" and (b.input or {}).get("subagent_type") in ("checker", "deep_checker"):
                        self.checkers += 1
                        self.checker_ids.add(b.id)
                    desc = describe_tool(b)
                    if desc:
                        detail = (b.input or {}).get("command") if b.name in ("Bash", "PowerShell") else None
                        self.tool_idx[b.id] = await self.add({
                            "kind": "tool", "id": b.id, "name": b.name, "desc": desc, "detail": detail,
                            "nested": nested, "status": "running", "t0": round(time.time() * 1000)})
            return

        if isinstance(msg, UserMessage):
            tr = getattr(msg, "tool_use_result", None)
            for b in msg.content if isinstance(msg.content, list) else []:      # 先记“结果回来了”，再补花费：补了才知道超没超预算
                if isinstance(b, ToolResultBlock) and not b.is_error:
                    self.count_report(b.tool_use_id)
            if isinstance(tr, dict) and tr.get("agentId") and msg.parent_tool_use_id is None:
                tid = next((b.tool_use_id for b in (msg.content if isinstance(msg.content, list) else [])
                            if isinstance(b, ToolResultBlock)), None)
                await self.settle_sub_cost(tr, tid)
            if self.steer_sent and msg.parent_tool_use_id is None:
                await self.on_steer_seen(msg.content if isinstance(msg.content, str)
                                         else "\n".join(b.text for b in msg.content if isinstance(b, TextBlock)))
            for b in msg.content if isinstance(msg.content, list) else []:
                if isinstance(b, ToolResultBlock) and b.is_error and classifier_block(b.content):
                    await self.on_blocked(b)
                if isinstance(b, ToolResultBlock) and b.tool_use_id in self.task_pending:
                    plan_on_create(self.plan, self.task_pending, b.tool_use_id, b.content)
                    await self.emit_meta()
                if isinstance(b, ToolResultBlock) and b.tool_use_id in self.tool_idx:
                    await self.update(self.tool_idx[b.tool_use_id], status="error" if b.is_error else "ok")
            return

        if isinstance(msg, ResultMessage):
            await self.on_result(msg, prompt, started)

    async def on_result(self, msg: ResultMessage, prompt: str, started: float) -> None:
        self.result_seen = True
        total = msg.total_cost_usd or 0.0
        if not total and self.cost_seen > 0:
            # 结果里没带累计花费（None / 0）：这一轮按 0 算、累计数不动。以前累计数被清成 0，下一轮把整个累计又记一遍
            # （2026-12-03 /audit 审旧版时实测：真实 3.2，记成 6.2）
            total = self.cost_seen
        delta = total - self.cost_seen if total >= self.cost_seen else total
        self.cost_seen = total
        self.last_turn_cost = delta
        self.session_id = msg.session_id or self.session_id
        if self.session_id:
            try:
                LAST_SESSION.write_text(self.session_id, encoding="utf-8")
            except OSError:      # 文件被占用、没有权限：以前抛错，这一轮的花费跟着没记上（2026-12-03 /audit 审旧版时实测）
                pass
        self.result_ok = msg.subtype == "success" and not msg.is_error
        if self.compact_items and self.session_id:
            self.bg(self.fill_compact_summary(list(self.compact_items), self.session_id))
            self.compact_items = []
        if STOP_NOTICES.get(msg.stop_reason or ""):
            await self.notice("tip", STOP_NOTICES[msg.stop_reason])
        if self.goal and getattr(self, "goal_in_turn", False):
            self.goal["spent"] = round(self.goal.get("spent", 0) + delta, 5)
        deltas = ledger.model_deltas(self.model_prev, msg.model_usage)
        turn_usage = ledger.sum_deltas(deltas)
        ledger.record_models("gui", self.session_id or "", deltas, fallback_cost=delta)
        if self.interrupted:
            # 你点了停止：被打断的那次请求 Claude 程序不算进累计花费，但 API 照样收钱。按实时数据补记，花费上限才不会少算
            lost = round(unfinished_cost(self.live_reqs), 6)
            if lost > 0.00005:
                ledger.record("gui", self.session_id or "", lost, {}, self.model or "")   # 模型栏只写模型名（用量页按它分组）
                self.cost_offset += lost
                delta += lost
                self.last_turn_cost += lost     # “补上核对 / 接着改”那一轮被停下：被打断那次请求的钱也算进目标（下面按它记）
                if self.goal and getattr(self, "goal_in_turn", False):
                    self.goal["spent"] = round(self.goal.get("spent", 0) + lost, 5)

        self.turn += 1
        commit, files = "", []
        # 项目里有几百 MB 的录像、安装包时，存一次档要几十秒：页面写明在存档（以前还写着“思考中”，像是没说完）
        self.saving = True
        await self.emit_meta()
        try:
            changed = await asyncio.to_thread(snapshots.snapshot_agent_turn, self.turn, prompt)
            if changed:
                commit = await asyncio.to_thread(snapshots.head)
                files = await asyncio.to_thread(snapshots.commit_changes, commit)
            if not snapshots.available():           # 文件夹太大没开存档：按文件的时间找出这一轮做了哪些
                files = await asyncio.to_thread(snapshots.recent_files, started)
            elif self.s.get("snapshot_max_mb"):     # 太大没存档的（比如录像）：照样列在做好的文件里
                files = files + [{"path": p, "add": None, "del": None, "status": "M"}
                                 for p in await asyncio.to_thread(snapshots.big_files, started)]
        finally:
            self.saving = False
        # 这一轮没改文件（比如压缩）就不动前面卡片的撤销按钮：以前上一轮改过文件的那张也被关掉，撤不了了
        # （2026-12-09 定时审查发现；撤销前会核对存档编号，不会撤错）
        for i, it in enumerate(self.items if changed else []):
            if it.get("kind") == "turn" and it.get("can_undo"):
                await self.update(i, can_undo=False)
        await self.add({
            "kind": "turn", "at": round(time.time() * 1000), "cost": round(delta, 5), "total": round(self.cost_offset + total, 4),
            "budget": self.s["budget"],
            "cache_hit": ledger.cache_hit_rate(turn_usage), "seconds": round(time.time() - started),
            "changed": changed, "can_undo": changed, "commit": commit, **card_files(files, self.items),
            "models": {m: round(d["cost"], 5) for m, d in deltas.items()},
            "tokens": turn_usage, "reqs": req_report(self.live_reqs)})
        # 出错、花到上限停下的第一轮也起标题：不然侧边栏显示的是整段原话（实测“目标：只读审查 DemoGame2（C:\Users\…”）
        if self.turn == 1 and self.session_id:
            if self.pending_title:
                title, self.pending_title = self.pending_title, None
                # 第一轮里你已经自己改了名：不再改回“接续：…”（2026-12-09 定时审查发现）
                self.bg(self.apply_title(self.session_id, title, keep_custom=True))
            elif not self.resumed:
                self.untitled = self.first_display or prompt
        if self.untitled and self.session_id:     # 上次没起成（额度用完、断网）的，这一轮做完再试一次
            text, self.untitled = self.untitled, None
            self.bg(self.auto_title(self.session_id, text))
        if self.goal and self.goal["status"] == "active" and getattr(self, "goal_in_turn", False):
            # 这一轮结束时目标还是“进行中”，说明最后一次停下没有经过验收（被停止、出错，或者连续继续的次数到上限）
            if msg.subtype == "error_max_budget_usd" and not self.interrupted:
                # 花到上限被 Claude 程序停下：标成“花到上限停下”（以前是“出错停下了”，成品可能已经写完了）
                hit = await asyncio.to_thread(ledger.spend_cap_hit, self.s)
                self.goal["status"], self.goal["reason"] = "budget", (hit[2] if hit else _t("到了这个对话的花费上限"))
                self.goal["cut"] = True
            else:
                # 连续继续的次数到上限在验收里就处理了；走到这里又没被停止、没出错，是验收自己没赶上（超时、出错）
                self.goal["status"] = "stopped"
                self.goal["reason"] = (_t("被停止了") if self.interrupted else _t("出错停下了") if msg.is_error
                                       else _t("验收没赶上（验收程序超时或出错）"))
            await self.emit_meta()
        if getattr(self, "goal_in_turn", False):
            await self.finish_verify()
        fu = getattr(self, "followup_goal", None)
        if fu and self.goal and self.goal.get("id") == fu:
            g = self.goal
            g["spent"] = round(g.get("spent", 0) + self.last_turn_cost, 5)
            g["verify_cost"] = round((g.get("verify_cost") or 0) + self.last_turn_cost, 4)
            if not msg.is_error and msg.subtype == "success" and not self.interrupted:
                g["verify"] = "done"
            # 再记一笔（同一个 id 以最后一行为准）：以前只改了内存里的数，goals.jsonl 还是补核对之前的花费和“没做完”，
            # 下次开工前估钱偏低（2026-12-05 审查发现）
            try:
                await self.goal_ended(g)
            except Exception:  # noqa: BLE001
                log(traceback.format_exc())
            await self.emit_meta()
        if msg.is_error or msg.subtype != "success":
            if self.interrupted:
                await self.stopped_notice()
            else:
                hit = (await asyncio.to_thread(ledger.spend_cap_hit, self.s)
                       if msg.subtype == "error_max_budget_usd" else None)     # 是哪个上限到了：说清楚
                text, action = explain_result(msg, self.s["budget"], hit)
                self.note_day_cap(hit)
                if msg.subtype != "error_max_budget_usd":
                    said = " ".join(msg.errors or []) + " " + (msg.result or "")
                    self.fail = common.is_transient(said, msg.api_error_status)
                    self.note_limit(said)
                await self.notice("error", text, action)

    async def auto_title(self, sid: str, text: str) -> None:
        """用最便宜的 Haiku 给新对话起个标题（每次不到 0.01 美分）。"""
        def gen() -> str:
            r = api_client(self.s).messages.create(
                model="claude-haiku-5-5", max_tokens=60, output_config={"effort": "low"},
                messages=[{"role": "user", "content": TITLE_PROMPT + without_command(text)[:2000]}])
            cost = (r.usage.input_tokens * 0.10 + r.usage.output_tokens * 0.50) / 1e6
            ledger.record("title", sid, cost, {"input": r.usage.input_tokens, "output": r.usage.output_tokens},
                          "claude-haiku-5-5")
            return next((b.text for b in r.content if b.type == "text"), "")
        try:
            title = await asyncio.to_thread(gen)
        except Exception as e:  # noqa: BLE001
            log(f"auto title: {e!r}")
            if sid == self.session_id:
                self.untitled = text
            return
        title = cut_title(clean_title(title))
        if title:   # 第一轮还在跑时你已经自己改了名字：不拿自动起的盖掉
            await self.apply_title(sid, title, keep_custom=True)

    async def apply_title(self, sid: str, title: str, keep_custom: bool = False) -> None:
        """keep_custom：你已经自己改过名就不改（自动起的标题、交接后的“接续：…”）。"""
        if keep_custom:
            try:
                info = await asyncio.to_thread(get_session_info, sid, str(WORKSPACE))
                if info and info.custom_title:
                    return
            except Exception:  # noqa: BLE001
                pass
        try:
            await asyncio.to_thread(rename_session, sid, title, str(WORKSPACE))
        except Exception as e:  # noqa: BLE001
            log(f"rename: {e!r}")
            return
        if sid == self.session_id:
            self.title = title
            await self.emit_meta()
        await self.emit({"op": "sessions_changed"})

    def main_tokens(self) -> int:
        """这个对话现在有多长：主对话最后一次请求读的加上它答的。"""
        r = next((r for r in reversed(self.live_reqs) if r.get("who") == "main"), None)
        return sum(int(r.get(k) or 0) for k in ("in", "cr", "cw", "out")) if r else 0

    async def update_context(self) -> None:
        if not self.client:
            return
        try:
            cu = await asyncio.wait_for(self.client.get_context_usage(), 10)
        except Exception as e:  # noqa: BLE001
            log(f"context usage: {e!r}")
            cu = {}
        # 问不到就按最后一次请求算：以前一直停在 0，26 万 token 的对话看着像是空的（2027-01-02 实际遇到）
        self.context_tokens = int(cu.get("totalTokens", 0) or 0) or self.main_tokens() or self.context_tokens
        # Claude 程序真正开始自动压缩的位置：上限减去它留的余量（实测 2026-12-10：每档都留 3.3 万，400K 档在 367K 压缩）
        point = cu.get("autoCompactThreshold")
        self.compact_point = point if isinstance(point, int) and point > 0 else None
        # 目标模式自己跑完的那一轮不提醒“换件事开新对话”：排着的下一个目标本来就在新对话里做，提示只是噪音（实测）。
        # 你接着在这个对话里说话时，下一轮照样会提醒
        if self.context_tokens > CONTEXT_NUDGE_TOKENS and not self.nudged and not getattr(self, "goal_in_turn", False):
            self.nudged = True
            await self.notice(
                "tip", _t('这个对话已经占用约 {0}K token 的上下文。每次请求都要把它们重读一遍：缓存只是打折（约 5% 价），内容越长，折后也越贵。同一件事接着做没关系；换一件事时，建议交接后开新对话。', self.context_tokens // 1000), "handoff")

    # ---- 权限：运行命令前问你 ----
    async def can_use_tool(self, tool_name: str, input_data: dict, context):
        if tool_name == "AskUserQuestion":
            return await self.ask_questions(input_data)
        if tool_name == "ExitPlanMode":
            return await self.review_plan(input_data)
        # “全部放行”说好了不弹卡片，可 Claude 程序有几样在这一档下照样来问，比如命令里有一行以 #requires 开头，
        # 哪怕只是往文件里写一个 .ps1（2026-12-27 实测）。危险命令在这之前已经被钩子拦下，走不到这里
        if self.s["approval_mode"] == "bypass" and not self.planning:
            return PermissionResultAllow(updated_input=input_data)
        is_cmd = tool_name in ("Bash", "PowerShell")
        if is_cmd and command_policy(input_data.get("command", ""))[0] == "allow":
            return PermissionResultAllow(updated_input=input_data)
        target = None if is_cmd else (input_data.get("file_path") or input_data.get("url") or input_data.get("path"))
        if not is_cmd and not target:
            # 没有路径、网址的工具（比如在网页里执行脚本）：参数完整显示，以前截到 300 字，后面看不到的部分照样被批准
            full = json.dumps(input_data, ensure_ascii=False)
            target = full if len(full) <= 4000 else full[:4000] + _t('……（还有 {0} 字没显示，看不全建议点拒绝）', len(full) - 4000)
        decision = await self.wait_for_user({
            "kind": "approval", "tool": tool_name, "is_cmd": is_cmd, "command": input_data.get("command"),
            "purpose": input_data.get("description"), "target": target, "status": "pending"})
        rid, idx, answer = decision
        choice = (answer or {}).get("choice")
        reason = ((answer or {}).get("reason") or "").strip()
        if choice == "bypass":
            # 卡片上点了“改成全部放行”：记成以后的默认，并通过这次的答复让 Claude 程序马上切过去
            # （不在这里调 set_permission_mode：它正等着这次答复，同一时刻再发控制请求容易卡住）
            await self.update(idx, status="allowed_bypass")
            await self.set_approval("bypass", live=False)
            if self.planning:       # 方案模式里不切：不然会悄悄跳出方案模式、没批准就开始动手；批准方案后自然按全部放行
                return PermissionResultAllow(updated_input=input_data)
            return PermissionResultAllow(updated_input=input_data, updated_permissions=[
                PermissionUpdate(type="setMode", mode=self.normal_mode(), destination="session")])
        if choice == "yes":
            await self.update(idx, status="allowed")
            return PermissionResultAllow(updated_input=input_data)
        await self.update(idx, status="denied", reason=reason)
        return PermissionResultDeny(
            message="用户拒绝了这个操作。" + (f"用户的话：{reason}" if reason else "请换一种不需要它的方法，或者先问用户。"))

    async def review_plan(self, input_data: dict):
        plan_text = str(input_data.get("plan") or _t("（Agent 没有写出方案内容）"))
        task = getattr(self, "plan_task", "")
        notes = (await self.plan_goal_notes() if task and not (self.goal and self.goal["status"] in ("active", "waiting"))
                 else [])
        _, idx, answer = await self.wait_for_user({"kind": "plan_review", "html": render_md(plan_text),
                                                   "text": plan_text, "status": "pending", "notes": notes})
        choice = (answer or {}).get("choice")
        reason = ((answer or {}).get("reason") or "").strip()
        if choice == "approve":
            self.planning = False
            await self.update(idx, status="approved")
            task, self.plan_task = getattr(self, "plan_task", ""), ""   # 用一次就清掉：以前不在方案模式时批准“提交方案”，会拿上一次 /plan 的任务建目标
            if task and not (self.goal and self.goal["status"] in ("active", "waiting")):
                # 方案和目标联动：批准后自动进入目标模式，做完由验收员检查，没做完会接着干
                self.goal = self.new_goal(task, await asyncio.to_thread(snapshots.head))
                self.goal_in_turn = True
            await self.emit_meta()
            return PermissionResultAllow(updated_input=input_data, updated_permissions=[
                PermissionUpdate(type="setMode", mode=self.normal_mode(), destination="session")])
        if choice == "revise" and reason:
            await self.update(idx, status="revise", reason=reason)
            return PermissionResultDeny(message=f"用户希望修改方案：{reason}。请按这个意见改好方案，再提交给用户批准。")
        self.planning = False
        await self.update(idx, status="cancelled")
        await self.emit_meta()
        if self.client:
            # 放到后台切换：这里正处在“等你答复”的回调里，同步切换可能卡住整轮
            self.bg(self.apply_mode(self.normal_mode()))
        return PermissionResultDeny(message="用户取消了这个方案。不要执行，简短确认一句就停下。", interrupt=False)

    async def plan_goal_notes(self) -> list[str]:
        """批准方案后自动按目标来做，但它接着用正在跑的这一轮，不走 /goal 开工前那一套：换不了“目标用的模型”，
        也没先估钱够不够（2026-12-05 审查发现）。把这两件事写在方案卡片上，批准前就看得到。"""
        notes = []
        gm = self.s.get("goal_model") or ""
        if gm in MODEL_IDS and gm != self.model:
            now, want = MODEL_NAME.get(self.model, self.model), MODEL_NAME[gm]
            notes.append(_t('批准后接着用 {0} 做：这一轮正在进行，中途换不了模型，设置里“/goal 用哪个模型”（{1}）这次不生效。想用 {2} 做，可以点取消，再用 /goal 发这个任务。', now, want, want))
        try:
            warn = await asyncio.to_thread(self.goal_shortfall, False, False, self.model or None, self.live_cost)
        except Exception:  # noqa: BLE001   估不出来就不提，照常让你批准
            log(traceback.format_exc())
            warn = None
        if warn:
            notes.append(warn + _t("。批准后钱不够时会自动停下，已经写好的文件会留着。"))
        return notes

    async def ask_questions(self, input_data: dict):
        questions = input_data.get("questions", [])
        _, idx, answer = await self.wait_for_user({"kind": "question", "questions": questions, "status": "pending"})
        answers = (answer or {}).get("answers")
        if not answers:
            await self.update(idx, status="skipped")
            return PermissionResultDeny(message="用户跳过了这个问题，请按你认为最合理的方式继续，并说明你的假设。")
        await self.update(idx, status="answered", answers=answers)
        return PermissionResultAllow(updated_input={"questions": questions, "answers": answers})

    async def wait_for_user(self, item: dict) -> tuple[str, int, dict | None]:
        rid = secrets.token_hex(6)
        item["id"] = rid
        fut = asyncio.get_running_loop().create_future()
        idx = await self.add(item)
        self.pending[rid] = (fut, idx)
        try:
            return rid, idx, await fut
        finally:
            self.pending.pop(rid, None)

    def resolve(self, rid: str, payload: dict | None) -> bool:
        entry = self.pending.get(rid)
        if entry and not entry[0].done():
            entry[0].set_result(payload)
            return True
        return False

    async def stop(self, user: bool = True) -> None:
        """user：你点的停止（排着的也一起不做了）；目标花到自己的预算由程序停下时传 False，排着的照常接着做。"""
        if not self.busy:
            return
        already = self.interrupted
        self.interrupted = True
        if user:
            self.user_stopped = True
            dropped = list(self.queue)
            self.queue.clear()
            await self.release_buttons(dropped)
        if already:
            # 这一轮已经叫停过（双击“停止核对”、程序刚因为预算停下你又点了停止）：排着的照上面清掉，
            # 但不再中断一次、不再多排一个强制收尾（2026-12-05 审查发现）
            return
        for fut, _ in list(self.pending.values()):
            if not fut.done():
                fut.set_result(None)
        if self.client:
            try:
                await asyncio.wait_for(self.client.interrupt(), 10)
            except Exception as e:  # noqa: BLE001
                log(f"interrupt: {e!r}")
        task = self.task

        async def force():
            await asyncio.sleep(15)
            if task is not None and self.task is task and not task.done():
                log("force stop: agent did not react to interrupt")
                task.cancel()
                await self.close_client()
        self.bg(force())

    async def set_model(self, model: str, user: bool = False) -> None:
        """user：你自己选的模型（菜单、设置）——以你的为准，目标做完也不再换回别的。"""
        if user:
            self.model_before_goal = None
        self.model = model
        if self.client:
            try:
                # 最多等 10 秒（和切换审批模式、停止一样）：Claude 程序不回应时，以前要卡约一分钟，这期间点停止没用
                await asyncio.wait_for(self.client.set_model(model), SET_MODEL_TIMEOUT)
            except Exception:  # noqa: BLE001
                await self.close_client()   # 下一句话用新模型重新连接
        await self.emit_meta()

    async def set_approval(self, mode: str, live: bool = True) -> None:
        """命令审批两档，马上生效，并记成以后的默认：auto 智能判断 / bypass 全部放行。
        危险命令、读密钥、改程序文件不管哪一档都会被拦下（钩子里执行）。
        live=False：调用方会自己让 Claude 程序切换（审批卡片的答复里带上 setMode）。"""
        if mode in ("auto", "bypass") and mode != self.s["approval_mode"]:
            update_env({"APPROVAL_MODE": mode})
            self.s["approval_mode"] = mode
            if self.client and not self.planning:
                if live:
                    self.bg(self.apply_mode(self.normal_mode()))
                else:
                    self.client_params = self.params_with_approval()
        if mode == "bypass" and not self.planning:      # 已经弹出来、还在等你的卡片也一起放行，不用再逐张点
            for rid, (_, idx) in list(self.pending.items()):
                if self.items[idx].get("kind") == "approval":
                    self.resolve(rid, {"choice": "yes"})
        await self.emit_meta()

    async def apply_mode(self, mode: str) -> None:
        """让 Claude 程序切换审批模式：放在后台、最多等 10 秒，不占住网页的消息通道
        （审批卡片正在等你时切换，Claude 程序可能顾不上回应；以前会把“允许”“停止”都堵住）。
        超时就等下一句话用新设置重新连接。"""
        client = self.client
        if not client:
            return
        try:
            await asyncio.wait_for(client.set_permission_mode(mode), 10)
            if client is self.client:
                self.client_params = self.params_with_approval()
        except Exception as e:  # noqa: BLE001
            log(f"set_permission_mode({mode}): {e!r}")
            if client is self.client:
                self.client_params = None      # 和想要的设置对不上：下一句话会重新连接

    async def set_effort(self, effort: str) -> None:
        """思考强度不能在进程运行中修改：断开后，下一句话用新强度接着同一个对话。"""
        self.effort = effort
        if self.client:
            await self.close_client()
        await self.emit_meta()

    async def undo(self, idx: int, ws) -> None:
        it = self.items[idx] if 0 <= idx < len(self.items) else {}
        if self.busy:      # 撤销时 Agent 又在存档（git add），两边会撞上 git 的锁
            await self.toast(ws, _t("Agent 正在干活，等它做完再撤销"), "error")
            return
        if not it.get("can_undo"):
            await self.toast(ws, _t("这一轮已经撤销过了，或者后面又有了新的一轮"), "error")
            return
        self.busy = True       # 撤销期间别的窗口不能发消息（以前撤销时没占住）
        await self.emit_meta()  # 别的窗口也显示“忙”
        try:
            result = await asyncio.to_thread(snapshots.undo_last_agent_turn, it.get("commit") or "")
        except Exception as e:  # noqa: BLE001
            log(traceback.format_exc())
            result = _t('撤销没做成：{0}', short(e, 120))
        # 推送完界面再放开“忙”：以前先放开，等推送的那一下另一个窗口发的话会和排队的那句同时跑两轮（2026-12-09 定时审查发现）
        try:
            if getattr(result, "ok", False):            # 撤销成功（按标记认，不按中文字认：别的语言也对）
                await self.update(idx, can_undo=False, undone=True)
                await self.toast(ws, _t("已撤销这一轮的文件改动"), "ok")
            else:
                await self.toast(ws, result, "error")
        finally:
            self.busy = False
        # 撤销期间别的窗口发的话排进了队列：接着发出去（以前 busy 改回 False 就完了，排着的一直不发，
        # 后台也因为队列不空关不掉，2026-12-05 审查发现）
        await self.next_in_queue()
        await self.emit_meta()


RUNNER: Runner | None = None
SET_MODEL_TIMEOUT = 10      # 让 Claude 程序换模型最多等几秒（测试里改短）


# ---------------------------------------------------------------------------
# 历史对话
# ---------------------------------------------------------------------------

def one_stop(text: str) -> str:
    """“简单还是困难？。”：填进去的话自己带了问号、感叹号，后面就不要再跟句号。"""
    return re.sub(r"([?？!！…])[.。]", r"\1", text)


def clean_title(text: str) -> str:
    """Haiku 起的标题偶尔带格式：“**标题：建材审查**”“会话标题：船只渡海审查”“瘟疫审查标题”（侧边栏实际见过），去掉这些。"""
    t = " ".join(str(text or "").split())
    t = re.sub(r"[*#`\"“”‘’「」《》]", "", t).strip(" 。.：:")
    t = re.sub(r"^(会话|对话)?(标题|title)\s*[：:]\s*", "", t, flags=re.I).strip()
    if t.endswith("标题") and len(t) > 4:
        t = t[:-2]
    return t.strip(" 。.：:")


def cut_title(t: str) -> str:
    """中文 24 个字够了；英文按 48 个字母算，在词和词之间断（以前一律 24，切成“Harbour v0.3.5 Autonomou”）。"""
    if re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", t):
        return t[:24]
    return t if len(t) <= 48 else t[:49].rsplit(" ", 1)[0].rstrip(" ,;:-")[:48]


def without_command(text: str) -> str:
    """去掉开头的 /goal、/audit、/plan：以前起标题时连命令一起发，起成了“Goal Command Usage”。"""
    return re.sub(r"^\s*/(goal|audit|plan)\b\s*", "", str(text or ""), flags=re.I) or str(text or "")


def prompt_title(text: str) -> str:
    """没起成标题的对话显示你打的那句话，不是发给模型的整段内部说明（“目标：… 请自主工作，直到…”）。
    对话列表里拿到的原话只有前 200 个字、换行变成了空格，所以按开头认，不像 history_display 那样对整段。"""
    t = " ".join(str(text or "").split())
    for head in ("目标：", "继续完成这个目标："):
        if t.startswith(head):
            t = t[len(head):]
            for tpl in (AUDIT_PROMPT, GOAL_PROMPT, "{goal}上次停下的原因："):
                t = t.split(tpl.split("{goal}", 1)[1].strip()[:9], 1)[0]
            break
    return without_command(t.split(" ".join(PLAN_TAIL.split()), 1)[0]).strip()


_TYPED: dict[str, str] = {}      # 对话 → 开头那条命令的全文


def first_typed(sid: str) -> str:
    """对话列表里只给了命令的名字（“/goal”）时，从记录开头找你打的整句。"""
    if sid not in _TYPED:
        text = ""
        try:
            from claude_agent_sdk._internal import sessions as sdk_sessions
            with open(sdk_sessions._resolve_session_file_path(sid, str(WORKSPACE)), encoding="utf-8", errors="replace") as f:
                for line, _n in zip(f, range(200)):
                    if "<command-args>" in line:
                        text = typed_command(message_text((json.loads(line).get("message") or {}).get("content")))
                        if text:
                            break
        except Exception as e:  # noqa: BLE001   读不了就还显示命令的名字
            log(f"first typed: {e!r}")
        said, files = split_files(text)
        # 只写了 /goal、内容全在附件里的：用附件的名字（“Harbour_v2_Spec”），不要光一个“/goal”
        said = Path(files[0]).stem if files and re.fullmatch(r"/\S+\s*", said) else said
        if not said:          # 刚开始的对话，第一句还没写进记录：下次再看
            return ""
        _TYPED[sid] = said
    return _TYPED[sid]


def session_title(info) -> str:
    said = info.first_prompt or info.summary or ""
    if not info.custom_title and re.fullmatch(r"\s*/[\w:.-]+\s*", said):
        said = first_typed(info.session_id) or said
    raw = info.custom_title or prompt_title(said) or _t("新对话")
    # 只清理看得出是模型带了格式的（**、#、“标题：”开头）。以前对你自己改的名字也清理：
    # “修改网页标题”变成“修改网页”、“《三体》读书笔记”变成“三体读书笔记”，侧边栏和顶栏对不上
    looks_formatted = re.search(r"\*\*|^\s*#|^\s*(会话|对话)?(标题|title)\s*[：:]", raw, re.I)
    t = clean_title(raw) if looks_formatted else " ".join(str(raw).split())
    return short(t or _t("新对话"), 60)


_ACTIVE: dict[str, tuple[int, int]] = {}      # 对话 → (文件修改时间, 最后一次说话的时间)


def last_activity(info) -> int:
    """最后一次真正说话的时间（毫秒）。不用文件修改时间：只是点开看看、改名、置顶也会往记录里写几行，
    以前翻一遍旧对话，它们就全跑到“今天”最上面（2026-12-30 发现）。这几行没有时间，所以取记录末尾最后一个时间。"""
    mtime = info.last_modified
    hit = _ACTIVE.get(info.session_id)
    if hit and hit[0] == mtime:
        return hit[1]
    at = mtime
    try:
        from claude_agent_sdk._internal import sessions as sdk_sessions
        path = sdk_sessions._resolve_session_file_path(info.session_id, str(WORKSPACE))
        with open(path, "rb") as f:
            f.seek(max(0, f.seek(0, os.SEEK_END) - 256 * 1024))
            stamps = re.findall(rb'"timestamp":"(\d{4}-[^"]{10,30})"', f.read())
        if stamps:
            said = dt.datetime.fromisoformat(stamps[-1].decode("ascii").replace("Z", "+00:00"))
            at = min(mtime, int(said.timestamp() * 1000))
    except Exception as e:  # noqa: BLE001   读不了就还用文件修改时间
        log(f"last activity: {e!r}")
    _ACTIVE[info.session_id] = (mtime, at)
    return at


def list_sessions_json(archived: bool | None = False) -> list[dict]:
    """侧边栏的对话列表。平时不列归档了的（整理时收起来的，能恢复）；archived=True 只列归档的，None 全列（用量页配标题用）。"""
    out = []
    for info in list_sessions(directory=str(WORKSPACE), limit=1000):
        if info.tag == HIDDEN_TAG or not (info.first_prompt or info.custom_title or info.summary):
            continue
        is_archived = info.tag == ARCHIVED_TAG
        if archived is not None and is_archived != archived:
            continue
        out.append({"id": info.session_id, "title": session_title(info), "updated": last_activity(info),
                    "pinned": info.tag == "pinned", "archived": is_archived})
    return sorted(out, key=lambda x: x["updated"], reverse=True)


HIST_CTX: dict[str, int] = {}     # 读历史时顺便记下：这个对话最后一次请求的上下文大小（打开后显示、换模型时提醒用）
PLAN_TAIL = "\n\n（先不要动手改任何东西："


def history_display(text: str) -> str:
    """重新打开历史对话时，用户那一句显示成当时打的命令（/goal x、/audit x、/plan x、继续目标），
    不是发给模型的那一整段说明（以前 /audit 显示成整段内部提示，2026-12-05 审查发现）。"""
    for tpl, cmd in ((AUDIT_PROMPT, "/audit"), (GOAL_PROMPT, "/goal")):
        head, tail = tpl.split("{goal}", 1)
        tail = tail.strip()
        if text.startswith(head) and text.endswith(tail) and len(text) > len(head) + len(tail):
            return f"{cmd} {text[len(head):len(text) - len(tail)].strip()}"
    if text.startswith("继续完成这个目标：") and "\n上次停下的原因：" in text:
        return _t("接着做") if "中途突然关掉了。" in text or "中途断了，现在恢复了。" in text else _t("继续目标")
    if text.startswith(RESUME_HEAD):
        return _t("接着做")
    if PLAN_TAIL in text:
        return "/plan " + text.split(PLAN_TAIL, 1)[0].strip()
    return text


def full_transcript(sid: str) -> list[dict] | None:
    """整个对话的记录，压缩过的也从头到尾：要显示的消息，加上每次压缩的分界线（system / compact_boundary）。

    SDK 的 get_session_messages 只从最新一段往回走，碰到压缩的分界线就停（它故意不跟 logicalParentUuid），
    所以压缩过的对话重新打开只剩压缩后那一小段，开头还是一大段英文总结，像是你发的（2026-12-10 实测：
    记录 446 行的对话只显示 4 条）。这里从分界线顺着 logicalParentUuid 接回压缩前那一段，每一段都用 SDK 自己的
    拼接办法（包括并行工具的结果）。用到 SDK 的内部函数（SDK 版本固定在 requirements.txt）：读不了就返回 None，
    调用方退回 get_session_messages 的老样子，不会打不开对话。"""
    try:
        from claude_agent_sdk._internal import sessions as sdk_sessions
        content = sdk_sessions._read_session_file(sid, str(WORKSPACE))
        if not content:
            return []
        entries = sdk_sessions._parse_transcript_entries(content)
        by_uuid = {e["uuid"]: e for e in entries}
        chain = sdk_sessions._build_conversation_chain(entries)
        segments, followed = [], set()
        while chain:
            segments.append(chain)
            root = chain[0]
            back = root.get("logicalParentUuid") if root.get("subtype") == "compact_boundary" else None
            if not back or back not in by_uuid or back in followed:
                break
            followed.add(back)
            walk, seen, cur = [], set(), by_uuid[back]
            while cur is not None and cur["uuid"] not in seen:
                seen.add(cur["uuid"])
                walk.append(cur)
                parent = cur.get("parentUuid")
                cur = by_uuid.get(parent) if parent else None
            walk.reverse()
            chain = sdk_sessions._recover_orphaned_parallel_tool_results(by_uuid, walk, seen)
        out, shown = [], set()
        for seg in reversed(segments):
            for e in seg:
                # 压缩时原样留下的最近一段（compactMetadata.preservedSegment）万一前后两段都带着，只显示一次
                if e["uuid"] in shown:
                    continue
                if (e.get("type") == "system" and e.get("subtype") == "compact_boundary" or steer_text(e)
                        or sdk_sessions._is_visible_message(e)):
                    shown.add(e["uuid"])
                    out.append(e)
        return out
    except Exception as e:  # noqa: BLE001
        log(f"full transcript {sid}: {e!r}")
        return None


def steer_text(e: dict) -> str:
    """对话记录里“干活时插的话”（Claude 程序记成附加信息，不是普通的一条消息）。不是就返回空字符串。"""
    a = e.get("attachment") if e.get("type") == "attachment" and not e.get("isSidechain") else None
    if not isinstance(a, dict) or a.get("type") != "queued_command" or a.get("commandMode") != "prompt" or a.get("isMeta"):
        return ""
    return message_text(a.get("prompt")).strip()


def message_text(content) -> str:
    """一条消息里的文字（content 可能是字符串，也可能是一串块）。"""
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def compacted_item(meta: dict | None, trigger: str | None = None) -> dict:
    """对话里“这里压缩过一次”的分界线。summary 是压缩时写的总结（之后模型只记得这些要点和最近用过的文件）。"""
    meta = meta or {}

    def num(*keys):
        for k in keys:
            if isinstance(meta.get(k), int):
                return meta[k]
        return None
    return {"kind": "compacted", "trigger": trigger or meta.get("trigger") or "auto",
            "pre": num("preTokens", "pre_tokens"), "post": num("postTokens", "post_tokens"), "summary": "", "html": ""}


def latest_compact_summary(sid: str) -> str:
    """这个对话最近一次压缩写的总结（Claude 程序写在对话记录里，SDK 的消息里不带）。没有就返回空字符串。"""
    entries = full_transcript(sid) or []
    for e in reversed(entries):
        if e.get("isCompactSummary"):
            return message_text((e.get("message") or {}).get("content"))
    return ""


def entry_time(e: dict) -> float:
    try:
        return dt.datetime.fromisoformat(str(e.get("timestamp") or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def past_turns(sid: str) -> list[dict]:
    """这个对话以前每一轮的小结：花费按账本，改了哪些文件按自动存档（存档紧跟在记账后面）。
    以前小结只在当场显示：跑了一晚上的对话，关掉程序再打开，花了多少、改了哪些文件、“撤销”全没了（2026-12-30 发现）。"""
    turns: list[dict] = []
    for r in sorted((r for r in ledger._rows() if r["session_id"] == sid), key=lambda r: r["time"]):
        at = r["time"].timestamp()
        used = any(r[k] for k in ("input", "output", "cache_read", "cache_write"))
        late = turns and at - turns[-1]["at"] > 2 and not used       # 后来补记的一笔（上次没来得及结账），不是新的一轮
        if r["tool"] not in ("gui", "chat") or late:                 # 起标题、验收、补记：算进累计，不单独成一轮
            if turns:
                turns[-1]["aside"] += r["cost"]
            continue
        if not turns or at - turns[-1]["at"] > 2:      # 同一轮按模型分成几行，时间一样
            turns.append({"at": at, "cost": 0.0, "aside": 0.0, "models": {},
                          "tokens": {k: 0 for k in ("input", "output", "cache_read", "cache_write")}})
        t = turns[-1]
        t["cost"] += r["cost"]
        t["models"][r["model"]] = round(t["models"].get(r["model"], 0) + r["cost"], 5)
        for k in t["tokens"]:
            t["tokens"][k] += r[k]
    saves = snapshots.agent_saves() if turns else []
    goals = [g for g in ledger.goal_rows() if g.get("sid") == sid and g.get("why")] if turns else []
    total = 0.0
    for n, t in enumerate(turns):
        until = min(t["at"] + 900, turns[n + 1]["at"] if n + 1 < len(turns) else float("inf"))
        t["commit"] = next((rev for rev, at in reversed(saves) if t["at"] - 2 <= at < until), "")     # saves 是新的在前
        t["goal"] = next((g for g in goals if t["at"] - 2 <= g["t"] < until), None)
        total += t["cost"] + t.pop("aside")
        t["total"] = round(total, 4)
    saved = [t for t in turns if t["commit"]][-PAST_FILES:]
    if saved:
        with ThreadPoolExecutor(4) as pool:
            for t, files in zip(saved, pool.map(lambda t: snapshots.commit_changes(t["commit"]), saved)):
                t["files"] = files
    return turns


PAST_FILES = 12      # 重新打开时最多给最近几轮列出改了哪些文件


def past_goal_item(g: dict) -> dict:
    """目标验收的结果（完成、停下、等你回答）那一行。"""
    done, why = g.get("status") == "done", str(g["why"])
    return {"kind": "goal", "status": "done" if done else "needs_user" if g.get("status") == "waiting" else "stopped",
            "text": _t('目标达成：{0}', why) if done else why}


def card_files(changes: list[dict], items: list[dict]) -> dict:
    """卡片上列哪些文件（最多 40 个）：回答里提到的在前，再是 output 里最外层的成品。
    以前按字母排：一轮改了一千多个文件时，前 40 个全是 archive/…，做好的成品一个也看不到（2026-12-30 实际遇到）。"""
    said = next((x.get("text") or "" for x in reversed(items) if x.get("kind") == "assistant" and (x.get("text") or "").strip()), "")

    def rank(f: dict) -> tuple:
        path = f["path"]
        name = path.rsplit("/", 1)[-1]
        return (len(name) < 4 or name not in said, not path.startswith("output/"), path.count("/"))
    done = [f for f in changes if f["path"].startswith("output/") and f["status"] != "D"]
    return {"files": sorted(changes, key=rank)[:40], "files_total": len(changes), "outs_total": len(done),
            "add_total": sum(f.get("add") or 0 for f in changes), "del_total": sum(f.get("del") or 0 for f in changes)}


def past_turn_item(t: dict, started: float, latest: str, items: list[dict]) -> dict:
    return {"kind": "turn", "past": True, "at": round(t["at"] * 1000), "cost": round(t["cost"], 5), "total": t["total"],
            "budget": 0, "cache_hit": ledger.cache_hit_rate(t["tokens"]), "seconds": max(0, round(t["at"] - started)) if started else 0,
            "changed": bool(t["commit"]), "can_undo": bool(t["commit"]) and t["commit"] == latest, "commit": t["commit"],
            **card_files(t.get("files") or [], items), "models": t["models"], "tokens": t["tokens"], "reqs": None}


def no_reasoning(usage) -> bool:
    """这条回复没有真的思考（思考用量是 0）：里面那段“思考”就是写给你看的进展说明。"""
    d = usage.get("output_tokens_details") if isinstance(usage, dict) else None
    return isinstance(d, dict) and d.get("thinking_tokens") == 0


def history_items(sid: str) -> tuple[list[dict], dict]:
    """重新打开的对话：聊天记录，加上每一轮结束时的小结（花费、改了哪些文件、能不能撤销）。"""
    try:
        turns = past_turns(sid)
        latest = snapshots.latest_agent_save() if any(t["commit"] for t in turns) else ""
    except Exception as e:  # noqa: BLE001   账本、存档读不了：照样能打开对话，只是没有小结
        log(f"past turns {sid}: {e!r}")
        turns, latest = [], ""
    return transcript_items(sid, turns, latest)


def transcript_items(sid: str, turns: list[dict], latest: str = "") -> tuple[list[dict], dict]:
    """把保存的对话记录转换成页面显示用的条目，并恢复任务清单。压缩过的对话从头显示，每次压缩一条分界线。"""
    items: list[dict] = []
    todo, started = list(turns), 0.0
    found: list[dict] | None = None

    def close_turns(before: float) -> None:
        nonlocal started, found
        while todo and todo[0]["at"] + 1 < before:      # 账本的时间只到秒
            t = todo.pop(0)
            if started and not t["commit"] and not snapshots.available() and len(todo) < PAST_FILES:
                if found is None:            # 没开存档的文件夹：按文件的时间找（后来又改过的就不算在这一轮了）
                    found = snapshots.recent_files(started)
                t["files"] = [f for f in found if started - 2 <= f["at"] <= t["at"] + 5]
            if items:
                turn = past_turn_item(t, started, latest, items)
                items.extend([past_goal_item(t["goal"]), turn] if t.get("goal") else [turn])
            started = 0.0
    tool_idx: dict[str, int] = {}
    last_block = this_block = (None, None)      # 上一块、这一块：（哪条回复，什么内容）
    plan: dict[str, dict] = {}
    task_pending: dict[str, dict] = {}
    entries = full_transcript(sid)
    if entries is None:
        try:
            entries = [{"type": m.type, "message": m.message} for m in get_session_messages(sid, directory=str(WORKSPACE))]
        except Exception as e:  # noqa: BLE001
            log(f"history {sid}: {e!r}")
            return [{"kind": "notice", "level": "error", "text": _t("读取这个对话的记录失败了。"), "action": None}], {}
    for e in entries:
        if at := entry_time(e):
            close_turns(at)
            started = started or at
        if e.get("isApiErrorMessage"):
            # 出错时 Claude 程序写的英文原文（“API Error: 400 You have reached…”）：和当时一样用大白话说
            text = message_text((e.get("message") or {}).get("content")).strip()
            said = api_error_help(text, e.get("apiErrorStatus"))
            items.append({"kind": "notice", "level": "warn", "text": said[0] if said else text, "action": None})
            continue
        if e.get("subtype") == "compact_boundary":
            items.append(compacted_item(e.get("compactMetadata")))
            continue
        if e.get("isCompactSummary"):
            # 压缩时写的总结：收进上面那条分界线里（点开才看），不再当成你发的一大段英文
            text = message_text((e.get("message") or {}).get("content")).strip()
            if not items or items[-1].get("kind") != "compacted":
                items.append(compacted_item(None))
            items[-1].update(summary=text, html=render_md(text))
            continue
        if e.get("type") == "attachment":
            text, files = split_files(clean_user_text(steer_text(e)))
            items.append({"kind": "user", "text": text, "files": files, "steer": True})
            continue
        m = SimpleNamespace(type=e.get("type"), message=e.get("message"))
        content = (m.message or {}).get("content")
        if m.type == "user":
            if isinstance(content, str):
                text = clean_user_text(content)
            else:
                texts = []
                for b in content or []:
                    if b.get("type") == "tool_result":
                        if b.get("tool_use_id") in task_pending:
                            plan_on_create(plan, task_pending, b.get("tool_use_id"), b.get("content"))
                        i = tool_idx.get(b.get("tool_use_id"))
                        if i is not None:
                            items[i]["status"] = "error" if b.get("is_error") else "ok"
                    elif b.get("type") == "text":
                        texts.append(clean_user_text(b.get("text", "")))
                text = "\n".join(t for t in texts if t)
            if text:
                text, files = split_files(text)
                items.append({"kind": "user", "text": history_display(text), "files": files})
        elif m.type == "assistant" and isinstance(content, list):
            u = (m.message or {}).get("usage")
            if isinstance(u, dict):
                try:
                    HIST_CTX[sid] = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens",
                                                                    "cache_creation_input_tokens", "output_tokens"))
                except (TypeError, ValueError):
                    pass
            mid = (m.message or {}).get("id")
            for b in content:
                last_block, this_block = this_block, (mid, b.get("type"))
                if b.get("type") == "text" and (b.get("text") or "").strip():
                    items.append({"kind": "assistant", "text": b["text"], "html": render_md(b["text"]),
                                  "streaming": False})
                elif b.get("type") == "thinking" and (b.get("thinking") or "").strip():
                    items.append({"kind": "thinking", "text": b["thinking"], "streaming": False,
                                  "note": bool(mid) and last_block == (mid, "thinking") or no_reasoning(u)})
                elif b.get("type") == "tool_use":
                    block = ToolUseBlock(id=b.get("id", ""), name=b.get("name", ""), input=b.get("input") or {})
                    if block.name == "TaskCreate":
                        task_pending[block.id] = {"subject": str(block.input.get("subject") or "")[:120],
                                                  "active": str(block.input.get("activeForm") or "")[:120]}
                    elif block.name == "TaskUpdate":
                        plan_on_update(plan, block.input)
                    desc = describe_tool(block)
                    if desc:
                        tool_idx[block.id] = len(items)
                        items.append({"kind": "tool", "id": block.id, "name": block.name, "desc": desc,
                                      "detail": None, "nested": False, "status": "ok"})
    close_turns(float("inf"))
    return items, plan


# ---------------------------------------------------------------------------
# 设置（写回 .env）
# ---------------------------------------------------------------------------

def env_quote(v: str) -> str:
    """写进 .env 的值：带 # $ 空格 引号的要加引号，不然读回来会被截断或展开
    （比如文件夹叫“项目 #2”，以前读回来只剩“项目”，会悄悄打开另一个文件夹）。单引号里的内容原样保留。"""
    v = str(v)
    if not re.search(r"[#$\s'\"]", v):
        return v
    if "'" not in v:
        return f"'{v}'"
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'


def update_env(changes: dict[str, str]) -> None:
    # 只按真正的换行分行：splitlines 还会在 U+2028 这些字符处断开，把一行拆成两行（2026-12-03 /audit 实测）
    lines = ENV_FILE.read_text(encoding="utf-8-sig").replace("\r\n", "\n").split("\n") if ENV_FILE.exists() else []
    while lines and not lines[-1]:
        lines.pop()
    done = set()
    for i, line in enumerate(lines):
        m = re.match(r"\s*([A-Z_][A-Z0-9_]*)\s*=", line)
        if m and m.group(1) in changes:
            lines[i] = f"{m.group(1)}={env_quote(changes[m.group(1)])}"
            done.add(m.group(1))
    for k, v in changes.items():
        if k not in done:
            lines.append(f"{k}={env_quote(v)}")
    # 先建空的临时文件、打上“沙盒不准读”的标记再写 key 进去（以前直接写临时文件再改名，新的 .env 不带标记）
    sandbox.write_protected(ENV_FILE, "\n".join(lines) + "\n")


def settings_json(s: dict) -> dict:
    chosen = {k: model_choice(s, k) for k in ("main_model", "goal_model", *MORE_MODEL_KEYS.values())}
    return {
        "main_model": chosen["main_model"], "choices": model_choices(set(chosen.values())), "main_effort": s["main_effort"], "approval_mode": s["approval_mode"],
        "budget": s["budget"], "browser": s["browser"], "goal_budget": s["goal_budget"], "monthly_cap": s["monthly_cap"],
        "audit_budget": s.get("audit_budget") or 15.0,
        "daily_cap": s.get("daily_cap") or 0, "goal_model": chosen["goal_model"],
        "verify_goals": s.get("verify_goals", True),
        "verify_mode": s.get("verify_mode", "standard"),
        "checker_model": MODEL_NAME.get(s.get("checker_model") or "", s.get("checker_model") or ""),
        "key_masked": mask(s["api_key"]) if s["api_key"] else "",
        "key_expires": os.environ.get("KEY_EXPIRES", "").strip(), "models": MODELS, "efforts": EFFORTS,
        "workspace": str(WORKSPACE), "docs_mcp": s.get("docs_mcp", True),
        "memory": MEMORY_FILE.read_text(encoding="utf-8") if MEMORY_FILE.exists() else "",
        "sandbox_status": sandbox_status(s),
        "update_status": update_status(s), "update_ready": UPDATE.get("state") == "ready",
        "language": common.UI_LANG,                     # 现在用的语言
        "language_setting": s.get("language", ""),      # 设置里选的（空 = 跟随系统）
        "system_language": common.system_lang(),
        "languages": [{"code": k, "name": v} for k, v in common.LANG_NATIVE.items()],
        # “更多设置”：以前只能在 .env 里改的（你说“怎么天天让我在代码里改，不能做成界面吗”）
        "more": {k: chosen[k] for k in MORE_MODEL_KEYS.values()} | {
            "batch_effort": s.get("batch_effort"), "cache_1h": s.get("cache_1h", True),
            "cache_hours": s.get("cache_keep", 1) if s.get("cache_1h", True) else 0,
            "idle_compact": s.get("idle_compact", True), "sandbox": s.get("sandbox", True),
            "protect_app_data": s.get("protect_app_data", True), "auto_update": s.get("auto_update", True),
            "auto_resume": s.get("auto_resume", True), "snapshot_max_mb": s.get("snapshot_max_mb", 0),
            "monthly_credit": ledger.monthly_credit(), "cycle_day": ledger._cycle_day(),
            "workspace_id": s.get("workspace_id") or ""},
    }


# 设置页“更多设置”里的模型：.env 的名字 → 设置字典里的名字
MORE_MODEL_KEYS = {"CHECKER_MODEL": "checker_model", "DEEP_CHECKER_MODEL": "deep_checker_model",
                   "SCOUT_MODEL": "scout_model", "RESEARCHER_MODEL": "researcher_model", "WORKER_MODEL": "worker_model",
                   "FALLBACK_MODEL": "fallback_model", "BATCH_MODEL": "batch_model", "REVIEWER_MODEL": "reviewer_model"}


def more_settings_env(more: dict) -> dict | str:
    """“更多设置”交上来的值 → 要写进 .env 的几行；有不对的值就返回说给你听的原因。没交的项不动。"""
    out = {}
    for env, key in MORE_MODEL_KEYS.items():
        if key in more:
            if more[key] not in MODEL_CHOICES:
                return _t("更多设置里有个模型不对，请重新选一下")
            out[env] = more[key]
    if "batch_effort" in more:
        if more["batch_effort"] not in EFFORTS:
            return _t("批量处理的思考深度不对，请重新选一下")
        out["BATCH_EFFORT"] = more["batch_effort"]
    for env, key in (("CACHE_1H", "cache_1h"), ("IDLE_COMPACT", "idle_compact"), ("SANDBOX", "sandbox"),
                     ("PROTECT_APP_DATA", "protect_app_data"), ("AUTO_UPDATE", "auto_update"), ("AUTO_RESUME", "auto_resume")):
        if key in more:
            out[env] = "1" if flag(more[key]) else "0"
    if "cache_hours" in more:                   # 0 = 5 分钟；1 = 官方最久的 1 小时；更久靠续
        if more["cache_hours"] not in (0, *CACHE_KEEP_CHOICES) or isinstance(more["cache_hours"], bool):
            return _t("提示缓存保留多久不对，请重新选一下")
        out["CACHE_1H"] = "1" if more["cache_hours"] else "0"
        out["CACHE_KEEP_HOURS"] = str(more["cache_hours"] or 1)
    if "snapshot_max_mb" in more:
        if more["snapshot_max_mb"] not in common.SNAPSHOT_MB_CHOICES or isinstance(more["snapshot_max_mb"], bool):
            return _t("存档的大小上限不对，请重新选一下")
        out["SNAPSHOT_MAX_FILE_MB"] = str(more["snapshot_max_mb"])
    if "workspace_id" in more:
        wid = str(more["workspace_id"] or "").strip()
        if wid and not re.fullmatch(r"wrkspc_[A-Za-z0-9_-]{4,80}", wid):
            return _t("工作区 ID 应该是 wrkspc_ 开头的一串字母数字（在 Console 的 Workspaces 页 ID 列），不需要就留空")
        out["WORKSPACE_ID"] = wid
    try:
        if "monthly_credit" in more:
            credit = float(more["monthly_credit"])
            if not 1 <= credit <= 10000:
                return _t("每月额度要在 $1 到 $10000 之间")
            out["MONTHLY_CREDIT_USD"] = f"{credit:g}"
        if "cycle_day" in more:
            day = float(more["cycle_day"])
            if day != int(day) or not 1 <= day <= 31:
                return _t("额度到账日要填 1 到 31 号（月份没那么多天时按月末算）")
            out["CYCLE_START_DAY"] = str(int(day))
    except (TypeError, ValueError, OverflowError):      # 1e999 转整数是 OverflowError：以前服务器直接报 500
        return _t("每月额度和到账日要填数字")
    return out


# ---------------------------------------------------------------------------
# 文件
# ---------------------------------------------------------------------------

def inside_workspace(rel: str) -> Path | None:
    if odd_path(rel) or odd_path(str(WORKSPACE / rel)):
        # 回答里的 //主机/共享 链接：以前先解析再检查，一点就去连那台机器（可能把 Windows 登录凭据发过去），
        # 连不上卡 21 秒、整个后台不响应（2026-12-03 /audit 审旧版、对照现版实测）
        return None
    try:
        p = (WORKSPACE / rel).resolve()
        p.relative_to(WORKSPACE.resolve())
        return p
    except (ValueError, OSError):
        return None


def upload_name(name: str) -> str:
    """上传时的文件名：有的程序（还有浏览器遇到引号、换行时）会把文件名写成 %E6%B0%B4 这样的编码，还原成原来的字。
    还原不了（不是合法的 UTF-8）就照原样用。"""
    if re.search(r"%[0-9A-Fa-f]{2}", name or ""):
        try:
            return urllib.parse.unquote(name, errors="strict")
        except UnicodeDecodeError:
            return name
    return name


def safe_name(name: str) -> str:
    name = Path(name.replace("\\", "/")).name
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    # CON、NUL.txt、COM1 这类是 Windows 保留的设备名：写进去不会成为文件（2026-11-30 助手审自己旧代码时提出）
    if re.fullmatch(r"(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?", name, re.IGNORECASE):
        name = "_" + name
    name = name or _t("文件")
    if len(name) > 120:   # 太长时截掉中间，后缀（.pdf 这些）留着：以前一起截掉了（2026-12-09 定时审查发现）
        stem, dot, ext = name.rpartition(".")
        name = stem[:119 - len(ext)] + "." + ext if dot and 0 < len(ext) <= 10 else name[:120]
    return name


def unique_path(folder: Path, name: str) -> Path:
    p = folder / name
    stem, suffix, n = p.stem, p.suffix, 2
    while p.exists():
        p = folder / f"{stem} ({n}){suffix}"
        n += 1
    return p


def list_files_json() -> list[dict]:
    groups = []
    for label, base in ((_t("Agent 做好的文件"), OUTPUT), (_t("你上传的文件"), UPLOADS)):
        files = []
        if base.exists():
            found = [p for p in base.rglob("*")
                     if p.is_file() and not any(x.startswith(".") for x in p.relative_to(base).parts)]
            found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for p in found[:300]:
                st = p.stat()
                files.append({"name": p.relative_to(base).as_posix(), "path": p.relative_to(WORKSPACE).as_posix(),
                              "size": st.st_size, "mtime": int(st.st_mtime * 1000)})
        groups.append({"label": label, "dir": base.relative_to(WORKSPACE).as_posix(), "files": files})
    return groups


# ---------------------------------------------------------------------------
# 网页接口
# ---------------------------------------------------------------------------

def allowed_hosts() -> set[str]:
    return {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}


def ok(**data) -> web.Response:
    return web.json_response({"ok": True, **data}, dumps=lambda o: json.dumps(o, ensure_ascii=False))


def flag(v) -> bool:
    """开关：true / 1 / "1" / "true" / "on" 算开。以前直接按真假判断，传字符串 "0" 也算开（2026-12-03 /audit 实测）"""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v == 1
    return str(v or "").strip().lower() in ("1", "true", "on", "yes")


async def jbody(request) -> dict:
    """接口收到的 JSON 必须是一个对象：传列表、数字、不是 JSON 时以前直接出错返回 500（2026-12-03 /audit 实测）"""
    try:
        d = await request.json()
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise web.HTTPBadRequest(text=json.dumps({"ok": False, "error": _t("请求的格式不对")}, ensure_ascii=False),
                                 content_type="application/json")
    return d


def fail(msg: str, status: int = 400) -> web.Response:
    return web.json_response({"ok": False, "error": msg}, status=status,
                             dumps=lambda o: json.dumps(o, ensure_ascii=False))


def token_ok(value) -> bool:
    """口令对不对：按固定时间比较；带了非英文字符的直接算错（以前 compare_digest 遇到它会出错，页面返回 500，
    2026-12-03 /audit 审旧版、对照现版实测）"""
    value = str(value or "")
    return value.isascii() and secrets.compare_digest(value, TOKEN)


@web.middleware
async def guard(request: web.Request, handler):
    # 只接受本机地址访问，并且接口必须带启动时生成的口令，防止别的网页偷偷调用
    if request.headers.get("Host", "") not in allowed_hosts():
        raise web.HTTPForbidden(text="forbidden")
    origin = request.headers.get("Origin")
    if origin and origin not in {f"http://{h}" for h in allowed_hosts()}:
        # 别的网页发来的请求（浏览器会带上它自己的 Origin）：一律不收。以前只有 /ws 查，说明里写的是都查（2026-12-03 /audit 提出）
        raise web.HTTPForbidden(text="forbidden")
    if request.path.startswith("/api/") and not token_ok(request.headers.get("X-Token")):
        return fail(_t("无权访问"), 403)
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        log(traceback.format_exc())
        return fail(_t('出错了：{0}', os_error_cn(e)), 500)


def os_error_cn(e: Exception) -> str:
    """接口里意外出错时给人看的话：常见的系统错误说人话（以前直接带出 [Errno 28] No space left on device 这类原文）。"""
    win = getattr(e, "winerror", None)
    no = getattr(e, "errno", None)
    if isinstance(e, OSError):
        if no == 28 or win == 112:
            return _t("磁盘满了，清理一些空间再试。")
        if win == 32 or win == 33:
            return _t("文件被别的程序占用着（比如在 Excel、Word 里开着），关掉它再试。")
        if no == 13 or win == 5:
            return _t("没有权限：文件可能是只读的、被别的程序占用，或者在受保护的文件夹里。")
        if win == 1155:
            return _t("这种文件没有能打开它的程序。可以点“在文件夹中显示”，自己选程序打开。")
        if no == 2 or win in (2, 3):
            return _t("找不到这个文件或文件夹（可能已经被移走或删掉了）。")
    return _t("程序内部出了点问题（详情记在 logs/gui.log），再试一次；一直不行就重启远航。")


LAUNCH_CODES: dict[str, float] = {}     # 一次性开窗口码 → 过期时间
PAGE_COOKIE = "gk"


def new_launch_code() -> str:
    """开窗口时带上的一次性码：用一次就作废、2 分钟内有效。页面用它换一个脚本读不到的 cookie。
    （不把固定口令放进网址：窗口的启动命令行别的程序也看得到）"""
    now = time.time()
    for k in [k for k, t in LAUNCH_CODES.items() if t < now]:
        LAUNCH_CODES.pop(k, None)
    code = secrets.token_urlsafe(18)
    LAUNCH_CODES[code] = now + 120
    return code


FORBIDDEN_PAGE = (_t("<!doctype html><meta charset='utf-8'><title>远航</title>"
                  "<body style='font:15px system-ui;padding:40px;line-height:1.8'>"
                  "<h3>请从桌面快捷方式「远航」或 gui.bat 打开</h3>"
                  "<p>这个页面只给远航自己的窗口用（防止别的程序冒充你操作）。</p></body>"))


async def index(request: web.Request) -> web.Response:
    # 只有助手自己开的窗口能打开页面：第一次带一次性码换 cookie，之后靠 cookie。
    # 以前任何能访问本机的程序（包括 Agent 自己跑的 curl）都能拿到页面里的口令，进而自己批准自己、改花费上限
    code = request.query.get("k", "")
    if code and LAUNCH_CODES.pop(code, 0) > time.time():
        resp = web.HTTPFound("/")
        resp.set_cookie(PAGE_COOKIE, TOKEN, httponly=True, samesite="Strict", path="/")
        raise resp
    if not token_ok(request.cookies.get(PAGE_COOKIE, "")):
        return web.Response(text=FORBIDDEN_PAGE, content_type="text/html", status=403,
                            headers={"Cache-Control": "no-store"})
    html = (GUI_DIR / "index.html").read_text(encoding="utf-8")
    html = html.replace("__TOKEN__", TOKEN).replace("__V__", STARTED).replace("__LANG__", common.UI_LANG)
    # 对照表：中文不用；别的语言先载英文（没翻的句子退回英文），再载这种语言
    langs = [] if common.UI_LANG == "zh" else ["en"] if common.UI_LANG == "en" else ["en", common.UI_LANG]
    html = html.replace("<!--I18N-->", "".join(f'<script src="/static/i18n/{c}.js?v={STARTED}"></script>' for c in langs))
    # 页面只加载自己的东西：模型回答里就算混进了网络图片或外部脚本，浏览器也不会去请求
    csp = ("default-src 'self'; img-src 'self' data: blob:; "
           # 只允许写在标签上的 style=""，不允许 <style> 块：混进页面的 <style> 改不了按钮上的字、盖不住确认卡片（2026-12-13 安全测试）
           "style-src 'self'; style-src-attr 'unsafe-inline'; "
           "script-src 'self'; "    # 不允许任何内联脚本、onclick= 和 javascript: 链接：混进页面的东西也执行不了
           f"connect-src 'self' ws://127.0.0.1:{PORT} ws://localhost:{PORT}; "
           "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
    return web.Response(text=html, content_type="text/html",
                        headers={"Cache-Control": "no-store", "Content-Security-Policy": csp})


async def api_ping(request):
    return ok(pid=os.getpid())


async def api_launch_code(request):
    """第二次双击图标时，新开的启动程序用它要一个一次性开窗口码（要先有口令，口令只存在程序自己的文件夹里）。"""
    return ok(code=new_launch_code())


async def api_sessions(request):
    every = await asyncio.to_thread(list_sessions_json, None)
    want = request.query.get("archived") == "1"
    return ok(sessions=[x for x in every if x["archived"] == want], archived_n=sum(x["archived"] for x in every))


async def api_read_session(request):
    """只看一个对话，不切过去：Agent 干活时也能翻以前的对话（以前得等它做完，长任务一跑就是几个小时）。"""
    sid = sid_of(request)
    try:
        info = await asyncio.to_thread(get_session_info, sid, str(WORKSPACE))
    except Exception:  # noqa: BLE001   编号不对、读不了
        info = None
    if not info or info.tag == HIDDEN_TAG:
        return fail(SESSION_GONE)
    items, _plan = await asyncio.to_thread(history_items, sid)
    HIST_CTX.pop(sid, None)
    return ok(id=sid, title=session_title(info), items=items)


async def api_sessions_bulk(request):
    """整理对话：一次归档、恢复或永久删除好几个。正在进行的那个对话先停下才能动。"""
    d = await jbody(request)
    action, ids = d.get("action"), d.get("ids")
    if action not in ("archive", "restore", "delete") or not isinstance(ids, list) or not ids or len(ids) > 1000:
        return fail(_t("参数不对"))
    if RUNNER.switching:
        return fail(_t("正在切换对话，稍等一下再试"))
    if not all(isinstance(i, str) and re.fullmatch(r"[0-9a-fA-F-]{8,64}", i) for i in ids):
        return fail(_t("参数不对"))
    done = skipped = 0
    for sid in dict.fromkeys(i.lower() for i in ids):     # 大写的编号也认成同一个对话（以前能绕过“正在进行的不能动”）
        if sid == RUNNER.session_id and action != "restore":
            if RUNNER.busy:
                skipped += 1               # 正在干活的对话不动
                continue
            await RUNNER.new_chat()
        try:
            if action == "delete":
                await RUNNER.wait_closed(sid)
                await asyncio.to_thread(delete_session, sid, str(WORKSPACE))
                forget_last_session(sid)
            else:
                await asyncio.to_thread(tag_session, sid, ARCHIVED_TAG if action == "archive" else None, str(WORKSPACE))
            done += 1
        except Exception as e:  # noqa: BLE001
            log(f"bulk {action} {sid}: {e!r}")
            skipped += 1
    await sessions_changed()
    return ok(done=done, skipped=skipped)


SESSION_GONE = _t("这个对话已经不在了（可能在另一个窗口删掉了），列表已刷新。")


def sid_of(request) -> str:
    """网址里的对话编号统一成小写：以前大写的编号能绕过“正在进行的对话不能删”（Windows 文件名不分大小写，删的是同一个）"""
    return str(request.match_info["sid"]).strip().lower()


async def sessions_changed() -> None:
    """对话列表变了（改名、置顶、删除、整理）：告诉所有窗口刷新侧栏。以前只有做这件事的窗口刷新，
    别的窗口还列着已删的对话，点进去是一个空白的对话（2026-12-05 审查发现）"""
    await RUNNER.emit({"op": "sessions_changed"})


def forget_last_session(sid: str) -> None:
    """删掉的正好是“上次的对话”：清掉这个记录，resume.bat、命令行的 /resume 不再去接一个已经不在的对话。"""
    try:
        if LAST_SESSION.exists() and LAST_SESSION.read_text(encoding="utf-8").strip().lower() == sid:
            LAST_SESSION.unlink()
    except OSError:
        pass


async def session_op(fn, *args):
    """改名、置顶、删除一个对话。它已经不在了（另一个窗口删掉了）：以前弹出 SDK 的英文原文“Session … not found …”"""
    if RUNNER is not None:
        await RUNNER.wait_closed(args[0])     # 它的程序还在退出、还会往记录里写几行：删早了会又冒出来
    try:
        await asyncio.to_thread(fn, *args)
    except Exception as e:  # noqa: BLE001
        if "not found" in str(e).lower():
            return fail(SESSION_GONE, 404)
        raise
    return None


async def api_rename(request):
    sid = sid_of(request)
    title = " ".join(str((await jbody(request)).get("title", "")).split())[:80]
    if not title:
        return fail(_t("名字不能为空"))
    if (gone := await session_op(rename_session, sid, title, str(WORKSPACE))) is not None:
        return gone
    if sid == RUNNER.session_id:
        RUNNER.title = title
        await RUNNER.emit_meta()
    await sessions_changed()
    return ok()


async def api_delete(request):
    sid = sid_of(request)
    if RUNNER.switching:
        return fail(_t("正在切换对话，稍等一下再试"))
    if sid == RUNNER.session_id:
        if RUNNER.busy:
            return fail(_t("这个对话正在进行中，先点停止再删除"))
        await RUNNER.new_chat()
    if (gone := await session_op(delete_session, sid, str(WORKSPACE))) is not None:
        return gone
    forget_last_session(sid)
    await sessions_changed()
    return ok()


async def api_files(request):
    return ok(groups=await asyncio.to_thread(list_files_json), workspace=str(WORKSPACE))


# 可以直接用默认程序打开的文件类型（文档、表格、图片、网页、音视频等）
# 点一下就直接打开的文件类型。旧版 Office（.doc .xls .ppt）和 .rtf 可能带宏或嵌入对象，不在这里：只在文件夹里选中，由你决定
SAFE_OPEN = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".log", ".xml", ".yaml", ".yml", ".ini",
    ".pdf", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico", ".tif", ".tiff",
    ".html", ".htm", ".mp3", ".wav", ".m4a", ".mp4", ".mov", ".avi", ".mkv", ".zip", ".7z",
}


def find_in_workspace(name: str) -> Path | None:
    """回答里只写了文件名（没写文件夹）时，按 output → uploads → 整个工作文件夹的顺序找。
    按文件名精确比较（不当通配符），跳过依赖包这类大文件夹，最多看 2 万个文件：你自己选的大文件夹里也不会卡住。"""
    skip = {".git", "node_modules", ".claude", "__pycache__", ".venv", "venv", "dist", "build", ".next", ".cache"}
    target, seen = name.lower(), 0
    for base in (OUTPUT, UPLOADS, WORKSPACE):
        if not base.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in skip and not d.startswith(".venv")]
            for f in filenames:
                if f.lower() == target:
                    return Path(dirpath) / f
            seen += len(filenames)
            if seen > 20000:
                return None
    return None


async def api_open(request):
    data = await jbody(request)
    raw = str(data.get("path", "")).strip()
    if raw in ("output", "uploads"):            # 你自己的文件夹里这两个子文件夹用到时才建：点“打开”时先建好
        (WORKSPACE / raw).mkdir(parents=True, exist_ok=True)
    p = inside_workspace(raw)
    if (not p or not p.exists()) and raw and "/" not in raw and "\\" not in raw:
        p = await asyncio.to_thread(find_in_workspace, raw)
        p = inside_workspace(str(p)) if p else None      # 找到的也再查一遍：工作文件夹里的目录联接可能指到外面
    if not p or not p.exists():
        return fail(_t('在工作文件夹里找不到“{0}”', short(raw, 60)))
    if p.is_file() and not data.get("reveal") and p.suffix.lower() not in SAFE_OPEN:
        # .bat / .vbs / .py / .exe 这类文件双击会直接运行：只在文件夹里显示，由你决定
        subprocess.Popen(["explorer", "/select,", str(p)])
        return ok(note=_t("这类文件双击会直接运行程序，为了安全只在文件夹里帮你选中它。"))
    if data.get("reveal") and p.is_file():
        subprocess.Popen(["explorer", "/select,", str(p)])
    else:
        os.startfile(str(p))  # noqa: S606  用系统默认程序打开
    return ok()


LOCAL_URL = re.compile(r"^https?://(127\.\d+\.\d+\.\d+|localhost|\[::1\]|0\.0\.0\.0)(?=[:/?#]|$)", re.IGNORECASE)


def _local_host(url: str) -> bool:
    """按浏览器的理解取主机名再看一遍：http://127.0.0.1:80@别的网站/ 前半截像本机，实际去的是 @ 后面的网站
    （2026-12-13 定时审查发现）"""
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return bool(re.fullmatch(r"127\.\d+\.\d+\.\d+|localhost|::1|0\.0\.0\.0", host))


PICTURES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp"}
MAX_PICTURE = 25 << 20


async def api_picture(request):
    """“这一轮做好的文件”里的图片直接显示出来（以前只有文件名，要一张张点开）。只给工作文件夹里的图片，svg 不在内：它能带脚本。"""
    p = inside_workspace(str(request.query.get("path", "")))
    kind = PICTURES.get(p.suffix.lower()) if p else None
    if not kind or common.protected_reason(p) or not p.is_file():
        return fail(_t("打不开这张图片"), 404)
    if p.stat().st_size > MAX_PICTURE:
        return fail(_t("图片太大，不直接显示"), 413)
    return web.FileResponse(p, headers={"Content-Type": kind, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


async def api_open_url(request):
    """回答里指向本机（127.0.0.1、localhost）的网址：用系统默认浏览器打开，不在助手窗口里打开。
    助手窗口里存着页面口令的 cookie，cookie 不分端口：Agent 在本机另起一个服务、让你点开它的预览链接，口令就会被带过去"""
    url = str((await jbody(request)).get("url", "")).strip()
    if not LOCAL_URL.match(url) or len(url) > 2000 or any(c in url for c in "\r\n\t \"<>") or not _local_host(url):
        return fail(_t("只能打开本机的网页地址"))
    webbrowser.open(url)
    return ok()


class UploadTooBig(Exception):
    pass


MAX_UPLOAD_FILES, MAX_UPLOAD_TOTAL = 50, 200 << 20


async def api_upload(request):
    """一次最多 MAX_UPLOAD_FILES 个文件、合计 MAX_UPLOAD_TOTAL。出错（太大、传到一半断开）时这一批已经存下的都删掉：
    以前文件个数、总量不限，传到一半断开会留下半个文件，超限时同一批里更早的文件还留着（2026-12-03 /audit 审旧版时提出）"""
    UPLOADS.mkdir(parents=True, exist_ok=True)
    reader = await request.multipart()
    saved, done = [], []
    total = 0
    try:
        while (part := await reader.next()) is not None:
            if not getattr(part, "filename", None):
                continue
            if len(saved) >= MAX_UPLOAD_FILES:
                raise UploadTooBig(_t('一次最多传 {0} 个文件', MAX_UPLOAD_FILES))
            dest = unique_path(UPLOADS, safe_name(upload_name(part.filename)))
            size = 0
            try:
                f = dest.open("xb")              # 同名文件同时上传也不会互相覆盖
            except FileExistsError:
                dest = unique_path(UPLOADS, f"{dest.stem}-{secrets.token_hex(2)}{dest.suffix}")
                f = dest.open("xb")
            done.append(dest)
            with f:
                while chunk := await part.read_chunk(1 << 16):
                    size += len(chunk)
                    total += len(chunk)
                    if size > MAX_UPLOAD:
                        raise UploadTooBig(_t('{0} 超过 50MB，太大了', part.filename))
                    if total > MAX_UPLOAD_TOTAL:
                        raise UploadTooBig(_t('这一批合计超过 {0}MB，太大了，分几次传', MAX_UPLOAD_TOTAL // (1 << 20)))
                    f.write(chunk)
            saved.append({"name": dest.name, "path": dest.relative_to(WORKSPACE).as_posix(), "size": size})
    except (Exception, asyncio.CancelledError) as e:  # noqa: BLE001   传到一半断开、写不进去：这一批都不留
        for d in done:
            try:
                d.unlink(missing_ok=True)
            except OSError:
                pass
        if isinstance(e, UploadTooBig):
            return fail(str(e))
        raise
    return ok(files=saved)


async def api_get_settings(request):
    return ok(settings=settings_json(RUNNER.s))


async def api_storage(request):
    """自动存档、对话记录、日志各占多少硬盘。"""
    def look() -> dict:
        return {**snapshots.storage(), "chats": snapshots.folder_size(CLAUDE_HOME / "projects"), "logs": snapshots.folder_size(LOGS)}
    return ok(**await asyncio.to_thread(look), on=snapshots.available())


async def api_storage_clean(request):
    if RUNNER.busy or RUNNER.switching:
        return fail(_t("Agent 正在干活，等它做完再清理"))
    RUNNER.switching = True       # 清理时要占着存档：这会儿别开始新的一轮
    try:
        freed = await asyncio.to_thread(snapshots.clean_up)
    finally:
        RUNNER.switching = False
    log(f"snapshots cleaned: {freed / 1e6:.0f} MB")
    return ok(freed=freed)


def scrub(text: str) -> str:
    """诊断信息里去掉 key、口令、文件夹路径和用户名：要能放心贴到网上。"""
    text = re.sub(r"sk-ant-[\w-]+", "sk-ant-***", text)
    text = re.sub(r"(?i)(\b[a-z]:[\\/]|\\\\[\w.-]+\\)[^\n\"'<>|*?]*", "<path>", text)
    text = re.sub(r"(?i)(decode json:?).*", r"\1 …", text)          # 这种报错会带上一段原文，可能是对话内容
    text = re.sub(r"wrkspc_\w+", "wrkspc_***", re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<email>", text))
    user = os.environ.get("USERNAME") or ""
    return text.replace(user, "<user>") if len(user) > 2 else text


def diagnostics() -> str:
    """出问题时贴给别人看的：版本、系统、关键设置、最近的日志。不含 key、对话内容、文件名。"""
    import platform
    from importlib.metadata import version
    s = RUNNER.s
    try:
        tail = GUI_LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
    except OSError:
        tail = []
    rows = [("app", updater.VERSION), ("windows", platform.version()), ("python", platform.python_version()),
            ("sdk", version("claude-agent-sdk")), ("git", "yes" if shutil.which("git") else "no"),
            ("language", common.UI_LANG), ("model", RUNNER.model), ("effort", RUNNER.effort), ("context", s["compact_at"]),
            ("approval", s["approval_mode"]), ("sandbox", f"{s.get('sandbox', True)} / {sandbox_status(s)}"),
            ("custom folder", CUSTOM_WS), ("snapshots", snapshots.available()), ("browser tool", s["browser"]),
            ("key set", bool(s["api_key"])), ("workspace id set", bool(s.get("workspace_id")))]
    return scrub("\n".join(f"{k}: {v}" for k, v in rows) + "\n\nlast log lines:\n" + "\n".join(tail))


async def api_diagnostics(request):
    return ok(text=await asyncio.to_thread(diagnostics))


async def api_save_settings(request):
    d = await jbody(request)
    if RUNNER.switching:
        # 切换对话途中保存：可能在半路换模型（2026-12-05 审查发现）
        return fail(_t("正在切换对话，稍等一下再保存"))
    # 没带的项保持现在的值：网页只发改过的项，两个窗口都开着设置时，不会把另一个窗口刚改的审批方式、上限改回去
    s0 = RUNNER.s
    pick, effort = str(d.get("main_model") or model_choice(s0, "main_model")), d.get("main_effort", s0["main_effort"])
    model = common.latest_model(pick)               # pick 是存进 .env 的（可以是 opus），model 是现在真正用的型号
    mode = d.get("approval_mode", s0["approval_mode"])
    try:
        budget = float(d.get("budget", s0["budget"]))
        goal_budget = float(d.get("goal_budget", RUNNER.s["goal_budget"]))
        audit_budget = float(d.get("audit_budget", RUNNER.s.get("audit_budget") or 15.0))
        monthly_cap = float(d.get("monthly_cap", RUNNER.s["monthly_cap"]))
        if "daily_cap" in d and d["daily_cap"] in (None, ""):
            return fail(_t("每日花费上限不能留空：不想限制就填 0"))      # 以前留空会被当成 0（不限）悄悄存下
        daily_cap = float(d.get("daily_cap", RUNNER.s.get("daily_cap") or 0))
    except (TypeError, ValueError):
        return fail(_t("花费上限要填数字"))
    if not 0.5 <= budget <= 200:
        # 先单独查它：以前填 300 提示“设置的值不对”、填 0.3 或清空提示的是“目标预算不能超过……”，答非所问
        return fail(_t("单个对话花费上限要在 $0.5 到 $200 之间"))
    if not 0.1 <= goal_budget <= 100:
        return fail(_t("目标预算要在 $0.1 到 $100 之间"))
    if not 0.1 <= audit_budget <= 100:
        return fail(_t("/audit 预算要在 $0.1 到 $100 之间"))
    if audit_budget > budget:
        return fail(_t('/audit 预算（${0:g}）不能超过单个对话花费上限（${1:g}）：超过的部分会被对话上限先拦下', audit_budget, budget))
    if not 1 <= monthly_cap <= 10000:
        return fail(_t("每月花费上限要在 $1 到 $10000 之间"))
    goal_model = str(d.get("goal_model", model_choice(RUNNER.s, "goal_model")) or "")
    if goal_model and goal_model not in MODEL_CHOICES:
        return fail(_t("目标模式的模型不对，请重新选一下"))
    if goal_budget > budget:
        return fail(_t('目标预算（${0:g}）不能超过单个对话花费上限（${1:g}）：超过的部分会被对话上限先拦下，设了也没用', goal_budget, budget))
    if model not in MODEL_IDS or effort not in EFFORTS or mode not in ("auto", "bypass") or not 0.5 <= budget <= 200:
        return fail(_t("设置的值不对，请检查一下"))
    more = more_settings_env(d.get("more") or {})
    if isinstance(more, str):
        return fail(more)
    old_credit = ledger.monthly_credit()
    if "MONTHLY_CREDIT_USD" in more and abs(monthly_cap - RUNNER.s["monthly_cap"]) < 0.005             and abs(RUNNER.s["monthly_cap"] - old_credit) < 0.005:
        # 每月上限原本就等于每月额度（默认如此）、这次只改了额度：上限跟着改。以前上限留在旧数，
        # 额度从 200 改成 100 后还能多花 100，正好是会扣到 Console 绑定的银行卡的那一段
        monthly_cap = float(more["MONTHLY_CREDIT_USD"])
    # 每日上限放在每月上限跟着额度改了之后再查（2026-12-11 定时审查发现）：以前先查，只把额度从 200 调成 10 时
    # 按旧上限 200 查过了，存下“每日 20 > 每月 10”，以后保存任何设置都报每日上限不对
    if daily_cap and not 0.5 <= daily_cap <= monthly_cap:
        return fail(_t('每日花费上限要在 $0.5 到每月上限 ${0:g} 之间（填 0 表示不限）', monthly_cap))
    # 语言：语言代码，或 "auto"（跟随系统）。实际用的语言变了才重启
    lang = d.get("language")
    lang_set = None if lang is None else ("" if lang == "auto" else common.normalize(lang) or None)
    lang_changed = lang_set is not None and (lang_set or common.system_lang()) != common.UI_LANG
    if lang_changed and (RUNNER.busy or RUNNER.queue or RESTART.is_set()):
        return fail(_t("Agent 正在干活，等它做完再换语言（换语言要重启后台）"))
    old_model, old_effort = RUNNER.s["main_model"], RUNNER.s["main_effort"]
    old_app_data = RUNNER.s.get("protect_app_data", True)
    # 审批方式马上切换（正在干活的这一轮也立刻按新的来）。以前只写进 .env，界面显示已改，这一轮剩下的时间还是旧的档位
    await RUNNER.set_approval(mode)
    update_env({"MAIN_MODEL": pick, "MAIN_EFFORT": effort, "APPROVAL_MODE": mode,
                "SESSION_BUDGET_USD": f"{budget:g}", "ENABLE_BROWSER": "1" if flag(d.get("browser", s0["browser"])) else "0",
                "ENABLE_DOCS_MCP": "1" if flag(d.get("docs_mcp", s0.get("docs_mcp", True))) else "0",
                "GOAL_BUDGET_USD": f"{goal_budget:g}", "AUDIT_BUDGET_USD": f"{audit_budget:g}",
                "MONTHLY_CAP_USD": f"{monthly_cap:g}", "DAILY_CAP_USD": f"{daily_cap:g}", "GOAL_MODEL": goal_model,
                **({"VERIFY_GOALS": "1" if flag(d["verify_goals"]) else "0"} if "verify_goals" in d else {}),
                **({"VERIFY_MODE": d["verify_mode"]} if d.get("verify_mode") in ("standard", "deep") else {}),
                **({"LANGUAGE": lang_set} if lang_set is not None else {}), **more})
    RUNNER.s = load_settings()
    _cycle_cache["v"] = None            # 每月额度、到账日可能改了
    # 只有“默认模型/思考强度”真的改了才动当前对话。以前每次保存都换回默认：你在这个对话里换成 Sonnet、
    # 再去设置里改个每日上限，对话就被悄悄换回 Opus，缓存要重写，也没像手动换模型那样提醒要多花多少
    changed = model != old_model or effort != old_effort
    notes = [_t("已保存。花费上限、审批方式、外接工具下一句话就按新的来。")]
    if RUNNER.s.get("auto_update", True) and UPDATE_WAKE is not None and not UPDATE.get("checked"):
        UPDATE_WAKE.set()                   # 刚打开自动更新、还没查过：马上查一次
    if RUNNER.s.get("protect_app_data", True) != old_app_data and sandbox.supported():
        # 马上加上 / 撤掉浏览器、聊天软件数据上的标记（第一次加要几秒），不用等下次启动
        on = RUNNER.s.get("protect_app_data", True)
        bad = await asyncio.to_thread(sandbox.protect_app_data, common.SANDBOX_APP_DATA, log, on)
        notes.append(_t("浏览器和聊天软件的数据已经加上保护。") if on else _t("浏览器和聊天软件的数据上的保护已经撤掉。"))
        if bad:
            notes.append(_t('有 {0} 处没弄成：{1}', len(bad), '；'.join(bad)[:200]))
    if changed and RUNNER.busy:
        notes.append(_t("Agent 正在干活，当前对话先不换模型；新对话会用新的默认设置。"))
    elif changed:
        if model != old_model:
            await RUNNER.set_model(model, user=True)
        if effort != old_effort and RUNNER.effort != effort:
            await RUNNER.set_effort(effort)
        notes.append(_t("当前对话也换成了新的默认模型和思考强度。"))
    if monthly_cap > ledger.monthly_credit() + 0.005:
        notes.append(_t('注意：每月上限 ${0:g} 比每月额度 ${1:g} 高，超出额度的部分会从 Console 绑定的卡里扣。', monthly_cap, ledger.monthly_credit()))
    await RUNNER.emit_meta()
    if lang_changed:
        # 界面语言：后台重启后按新语言生成文字（模块里的文字表是启动时定的），页面断线重连后自己刷新
        log(f"switch language -> {lang_set or 'auto'}")
        RESTART.set()
        return ok(note="".join(notes), restart=True)
    return ok(note="".join(notes))


async def api_memory(request):
    text = (await jbody(request)).get("text")
    if not isinstance(text, str):          # 以前 null 会写成 "None" 把偏好冲掉（2026-12-03 /audit 实测）
        return fail(_t("偏好要填文字"))
    if len(text) > 20000:
        return fail(_t("偏好写得太长了（这个文件每次对话都会发送，越短越省钱）"))
    common.write_safely(MEMORY_FILE, text.rstrip() + "\n")
    return ok(note=_t("已保存。从下一个新对话开始生效。"))


async def api_diff(request):
    commit = request.query.get("commit", "")
    path = request.query.get("path", "")
    if not re.fullmatch(r"[0-9a-f]{4,40}", commit) or not inside_workspace(path):
        return fail(_t("参数不对"))
    text = await asyncio.to_thread(snapshots.commit_diff, commit, path)
    return ok(diff=text[:200_000], truncated=len(text) > 200_000)


async def api_calibrate(request):
    """按网页上显示的剩余额度校准本机账本。"""
    d = await jbody(request)
    credit = ledger.monthly_credit()
    try:
        remaining = float(d.get("remaining"))
    except (TypeError, ValueError):
        return fail(_t("请填网页上显示的剩余额度（数字，比如 179.19）"))
    if not 0 <= remaining <= credit:
        return fail(_t('剩余额度应该在 $0 到每月额度 ${0:g} 之间', credit))
    spent, note = round(credit - remaining, 6), ""
    if remaining <= 0:
        # 网页剩 $0：额度用完了，每月上限比额度高时还会接着另外扣钱，网页上这个数只能说明“至少花了额度那么多”。
        # 本机记的更多就不往回扣：以前一律拉回到额度，超出额度的花费从账上消失，每月上限跟着放松
        # （2026-12-01 助手审自己旧代码时提出：实际花 $250、额度 $200、上限 $300，校准后以为还能花 $100）
        here = await asyncio.to_thread(ledger.spent_this_cycle)
        if here > spent:
            spent = round(here, 6)
            note = _t("网页剩 $0 只能说明额度用完了，本机记的比额度多，没往回扣；超出额度另外扣了多少，以 Console 的 Cost 页为准")
    diff = await asyncio.to_thread(ledger.calibrate, spent)
    _cycle_cache["v"] = None
    await RUNNER.emit_meta()
    return ok(diff=round(diff, 4), spent=round(spent, 4), note=note)


async def api_usage(request):
    days = {"7d": 7, "30d": 30, "all": None}.get(request.query.get("range", "cycle"), "cycle")
    titles = {}
    try:
        # 所有文件夹的对话都认：以前只认当前文件夹，换文件夹以前的对话、后台对话在调用记录里显示“—”（2026-12-03 /audit 审旧版时提出）
        titles = {k: v["title"] for k, v in (await asyncio.to_thread(all_session_titles)).items()}
    except Exception as e:  # noqa: BLE001
        log(f"usage titles: {e!r}")
    return ok(usage=await asyncio.to_thread(ledger.usage_report, days, titles))


# 上下文明细里各部分的中文名和归类：对话内容 / 系统提示和工具 / 技能和偏好（三种颜色，和用量面板同一套）
CTX_NAMES = {"System prompt": (_t("系统提示"), "system"), "System tools": (_t("内置工具说明"), "system"),
             "MCP tools": (_t("外接工具（MCP）说明"), "system"), "Custom agents": (_t("帮手（子 Agent）说明"), "system"),
             "Memory files": (_t("我的偏好（CLAUDE.md）"), "prefs"), "Skills": (_t("技能包目录"), "prefs"),
             "Messages": (_t("对话内容"), "conversation")}
CTX_ATTACH_NAMES = {"prompt_snapshot": _t("系统提示快照"), "queued_command": _t("干活时排进来的消息"), "file": _t("读过的文件"),
                    "skill_listing": _t("技能包目录"), "deferred_tools_record": _t("按需加载的工具清单"),
                    "deferred_tools_delta": _t("按需加载的工具清单（变动）"), "agent_listing_delta": _t("帮手清单（变动）"),
                    "environment": _t("运行环境说明"), "date": _t("日期"), "budget_usd": _t("花费上限"), "todo": _t("任务清单"),
                    "task_status": _t("任务清单"), "compact_file_reference": _t("压缩后带回的文件"), "instructions": _t("我的偏好")}


def context_summary(cu: dict) -> dict:
    """把 get_context_usage 的结果（和 Claude Code 的 /context 同一份数据）整理成界面要的样子。只留数字和名字。"""
    def n(v) -> int:
        try:
            return max(0, int(v or 0))
        except (TypeError, ValueError):
            return 0
    groups = {"conversation": 0, "system": 0, "prefs": 0}
    fixed, deferred = [], 0
    for c in cu.get("categories") or []:
        name, tok = str(c.get("name") or ""), n(c.get("tokens"))
        if c.get("isDeferred"):
            deferred += tok           # 按需加载的工具：说明不在上下文里，用到才调出来
            continue
        if name in ("Autocompact buffer", "Free space") or not tok:
            continue
        label, group = CTX_NAMES.get(name, (name, "system"))
        groups[group] += tok
        if group != "conversation":
            fixed.append({"name": label, "group": group, "tokens": tok})
    mb = cu.get("messageBreakdown") or {}
    # id：页面按它找“工具返回的结果”“附加信息”这两项（名字会随界面语言变）
    parts = [{"name": k, "id": v, "tokens": n(mb.get(v))} for k, v in (
        (_t("工具返回的结果"), "toolResultTokens"), (_t("工具调用"), "toolCallTokens"), (_t("Agent 的回答"), "assistantMessageTokens"),
        (_t("你的消息"), "userMessageTokens"), (_t("附加信息"), "attachmentTokens"))]
    other = n(mb.get("unattributedTokens")) + n(mb.get("redirectedContextTokens"))
    if other:
        parts.append({"name": _t("其他"), "tokens": other})
    tools = sorted(({"name": str(t.get("name") or ""), "call": n(t.get("callTokens")), "result": n(t.get("resultTokens"))}
                    for t in mb.get("toolCallsByType") or [] if isinstance(t, dict)),
                   key=lambda t: t["call"] + t["result"], reverse=True)[:6]
    attach = sorted(({"name": CTX_ATTACH_NAMES.get(str(a.get("name")), str(a.get("name") or "")), "tokens": n(a.get("tokens"))}
                     for a in mb.get("attachmentsByType") or [] if isinstance(a, dict)),
                    key=lambda a: a["tokens"], reverse=True)[:5]
    mcp: dict[str, dict] = {}
    for t in cu.get("mcpTools") or []:
        srv = mcp.setdefault(str(t.get("serverName") or ""), {"name": str(t.get("serverName") or ""), "tools": 0, "loaded": 0, "tokens": 0})
        srv["tools"] += 1
        srv["loaded"] += 1 if t.get("isLoaded") else 0
        srv["tokens"] += n(t.get("tokens"))
    skills = cu.get("skills") or {}
    return {"total": n(cu.get("totalTokens")), "max": n(cu.get("maxTokens")), "point": n(cu.get("autoCompactThreshold")),
            "groups": groups, "fixed": fixed, "deferred": deferred, "parts": [p for p in parts if p["tokens"]],
            "tools": [t for t in tools if t["call"] + t["result"]], "attachments": [a for a in attach if a["tokens"]],
            "memory": [{"name": Path(str(m.get("path") or "")).name or "CLAUDE.md", "tokens": n(m.get("tokens"))}
                       for m in cu.get("memoryFiles") or [] if isinstance(m, dict)],
            "skills": {"count": n(skills.get("includedSkills")), "tokens": n(skills.get("tokens"))},
            "mcp": sorted(mcp.values(), key=lambda s: s["name"])}


async def api_context(request):
    """上下文明细（像 Claude Code 的 /context）：Claude 程序自己报的各部分各占多少。不花钱：不给模型发请求。"""
    r = RUNNER
    if not r.client:
        await r.warm()          # 刚打开的历史对话还没连上：先连上（启动不花钱）
    if not r.client:
        if r.s.get("sandbox", True) and SANDBOX_TASK is not None and SANDBOX_TASK.done() and not sandbox.STATE.get("ok"):
            return ok(context=None, reason=_t("安全沙盒没准备好，Agent 没有启动，看不了明细（原因见对话里的提示）。"))
        return ok(context=None, reason=_t("还没连上 Claude 程序（没填 key，或者正在打开对话），过一会儿再看。"))
    try:
        cu = await asyncio.wait_for(r.client.get_context_usage(), 15)
    except Exception as e:  # noqa: BLE001
        log(f"context detail: {e!r}")
        return ok(context=None, reason=_t("Claude 程序这会儿没回明细，等它做完这一步再看。"))
    d = context_summary(cu if isinstance(cu, dict) else {})
    r.context_tokens = d["total"] or r.context_tokens
    r.compact_point = d["point"] or r.compact_point
    await r.emit_meta()
    return ok(context=d)


def all_session_titles() -> dict:
    """所有文件夹里的对话标题（请求明细要用：帮手、换过文件夹的对话也要认得出来）。“后台对话”是程序自己开的。"""
    out = {}
    for info in list_sessions(limit=3000):
        has_text = info.first_prompt or info.custom_title or info.summary
        out[info.session_id] = {"title": session_title(info) if has_text else "", "hidden": info.tag == HIDDEN_TAG}
    return out


def activity_start(rng: str) -> float | None:
    """请求明细的时间范围 → 起点（秒）。"""
    now = dt.datetime.now()
    if rng == "today":
        return dt.datetime.combine(now.date(), dt.time()).timestamp()
    if rng in ("7d", "30d"):                 # 和用量页一样按日历天算（含今天），两边的“近 7 天”是同一段
        return dt.datetime.combine(now.date() - dt.timedelta(days=int(rng[:-1]) - 1), dt.time()).timestamp()
    if rng == "cycle":
        return dt.datetime.combine(ledger.cycle_start(), dt.time()).timestamp()
    return None


async def api_activity(request):
    q = request.query
    try:
        offset, limit = int(q.get("offset", 0)), int(q.get("limit", 50))
    except ValueError:
        return fail(_t("参数不对"))
    titles = {}
    try:
        titles = await asyncio.to_thread(all_session_titles)
    except Exception as e:  # noqa: BLE001
        log(f"activity titles: {e!r}")
    data = await asyncio.to_thread(activity.query, activity_start(q.get("range", "today")), q.get("model", ""),
                                   q.get("who", ""), q.get("sid", ""), q.get("kind", ""), offset, limit, titles)
    data["current"] = RUNNER.session_id if RUNNER else None
    return ok(**data)


async def api_pin(request):
    sid = sid_of(request)
    pinned = flag((await jbody(request)).get("pinned"))
    if (gone := await session_op(tag_session, sid, "pinned" if pinned else None, str(WORKSPACE))) is not None:
        return gone
    await sessions_changed()
    return ok()


def clean_shortcuts(items: list) -> list[dict]:
    """快捷指令只留名字、内容都是文字的（最多 60 条）。读文件时也过一遍：文件在 Agent 能写的文件夹里，
    以前原样交给页面，名字写成数字之类，打 / 的菜单就坏了（2026-12-13 安全测试）"""
    clean = []
    for x in items[:60]:
        if not isinstance(x, dict) or not isinstance(x.get("name"), str) or not isinstance(x.get("text"), str):
            continue
        name = " ".join(x["name"].split())[:20]
        text = x["text"][:4000]
        if name and text.strip():
            clean.append({"name": name, "text": text})
    return clean


def load_shortcuts() -> list[dict]:
    try:
        data = json.loads(SHORTCUTS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return clean_shortcuts(data)
    except (OSError, ValueError):
        pass
    return DEFAULT_SHORTCUTS


async def api_get_shortcuts(request):
    return ok(items=load_shortcuts())


async def api_save_shortcuts(request):
    items = (await jbody(request)).get("items")
    if not isinstance(items, list) or len(items) > 60:
        return fail(_t("最多 60 条快捷指令"))
    clean = clean_shortcuts(items)
    common.write_safely(SHORTCUTS_FILE, json.dumps(clean, ensure_ascii=False, indent=1))
    return ok(items=clean)


def export_markdown(r: "Runner") -> str:
    lines = [f"# {r.title or _t('对话记录')}", "", _t('导出时间：{0:%Y-%m-%d %H:%M}', dt.datetime.now()), ""]
    for it in r.items:
        k = it.get("kind")
        if k == "user":
            files = _t("（附件：") + "、".join(it["files"]) + "）" if it.get("files") else ""
            lines += [_t("## 你"), "", it.get("text", "") + files, ""]
        elif k == "assistant" and not it.get("hidden") and it.get("text", "").strip():
            lines += ["## Claude", "", it["text"], ""]
        elif k == "tool":
            lines += [_t('> 步骤：{0}', it.get('desc', '')), ""]
        elif k == "turn":
            lines += [_t('<sub>本轮 ${0:.4f}</sub>', it.get('cost', 0)), ""]
    return "\n".join(lines)


async def api_export(request):
    if not RUNNER.items:
        return fail(_t("这个对话还是空的"))
    # 标题里的 / 先换掉：以前“修复 a/b 的问题”导出成“b 的问题-….md”（2026-12-09 定时审查发现）
    title = re.sub(r"[/\\]", "_", RUNNER.title or _t("未命名"))
    name = safe_name(_t('对话记录-{0}-{1:%m%d-%H%M}.md', title, dt.datetime.now()))
    OUTPUT.mkdir(parents=True, exist_ok=True)
    dest = unique_path(OUTPUT, name)
    dest.write_text(export_markdown(RUNNER), encoding="utf-8")
    return ok(path=dest.relative_to(WORKSPACE).as_posix())


# ---- 工作文件夹：最近用过的、弹出系统的“选择文件夹”、切换（切换后程序自动重启几秒）----
def workspace_json() -> dict:
    recent = []
    for r in load_workspaces().get("recent", []):
        if isinstance(r, dict) and r.get("path"):
            p = Path(r["path"])
            recent.append({"path": str(p), "name": p.name, "snap": bool(r.get("snap")),
                           "ok": workspace_problem(p) is None, "current": CUSTOM_WS and p == WORKSPACE})
    return {"path": str(WORKSPACE), "name": WS_NAME, "custom": CUSTOM_WS, "home": str(HOME_WS),
            "snap": snapshots.available(), "recent": recent, "note": WORKSPACE_NOTE}


async def api_workspaces(request):
    return ok(**workspace_json())


def pick_folder_dialog(initial: str) -> str:
    """弹出 Windows 自己的“选择文件夹”窗口（tkinter 在后台线程里开，用完就关）。"""
    import tkinter
    from tkinter import filedialog
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return filedialog.askdirectory(parent=root, initialdir=initial, mustexist=True,
                                       title=_t("选择让 Agent 干活的文件夹")) or ""
    finally:
        root.destroy()


async def api_workspace_pick(request):
    try:
        path = await asyncio.to_thread(pick_folder_dialog, str(WORKSPACE if CUSTOM_WS else Path.home()))
    except Exception as e:  # noqa: BLE001
        log(f"folder dialog: {e!r}")
        return fail(_t("打不开选择文件夹的窗口，可以直接粘贴文件夹路径"))
    if not path:
        return ok(path="")
    why = workspace_problem(Path(path))
    return ok(path=str(Path(path)), problem=why or "")


async def api_switch_workspace(request):
    d = await jbody(request)
    raw = str(d.get("path") or "").strip().strip('"')
    target = HOME_WS if d.get("home") or not raw else Path(raw)
    why = workspace_problem(target)
    if why:
        return fail(why)
    target = Path(os.path.expandvars(str(target))).expanduser().resolve()
    if target == WORKSPACE.resolve():
        return fail(_t("现在用的就是这个文件夹"))
    if RESTART.is_set() or RUNNER.switching:
        # 已经在换（另一个窗口刚点过）：以前两边都提示成功，实际用的是最后写进设置的那个
        return fail(_t("正在切换，稍等几秒再试"))
    if RUNNER.busy or RUNNER.queue:
        return fail(_t("Agent 正在干活，等它做完再换文件夹"))
    custom = target != HOME_WS.resolve()
    found = [n for n in (".claude/settings.json", ".claude/settings.local.json", ".mcp.json") if (target / n).is_file()]
    # 自带的技能、自定义命令、帮手也要提醒：技能文件头里的 hooks、正文里的 ! 命令同样不经过安全检查（2026-12-02 审查发现）
    found += [n + "/" for n in (".claude/skills", ".claude/commands", ".claude/agents")
              if (target / n).is_dir() and any((target / n).iterdir())]
    if custom and found and not d.get("confirm_settings"):
        # 这个文件夹自带 Claude 的项目设置：里面的钩子会在每次开对话时运行命令，不经过本程序的安全检查和审批，
        # 也没有 Claude Code 平时的“信任这个文件夹吗”这一问。从网上下载的项目要先看清楚
        return ok(needs_confirm=True, files=found)
    snap = True
    if custom:
        # 大文件夹要扫几秒：这期间占住（别的窗口发的话会退回输入框），扫完再看一次忙不忙。
        # 以前这几秒里别的窗口开始的任务，随后被重启强杀，钱花了、话也丢了（2026-12-05 审查发现）
        RUNNER.switching = True
        try:
            snap = await asyncio.to_thread(folder_fits_snapshots, target)
        finally:
            RUNNER.switching = False
        if RUNNER.busy or RUNNER.queue or RESTART.is_set():
            return fail(_t("Agent 刚开始干活，等它做完再换文件夹"))
        remember_workspace(target, snap)
    update_env({"WORKSPACE_DIR": str(target) if custom else ""})
    log(f"switch workspace -> {target}")
    RESTART.set()
    return ok(name=target.name if custom else _t("workspace（默认）"), snap=snap)


async def api_rewrite(request):
    """用 Haiku 把你的提示词改写得更清楚（每次不到 0.01 美分）。不会自动发送，改完放回输入框给你确认。"""
    text = str((await jbody(request)).get("text", "")).strip()
    if not text:
        return fail(_t("先在输入框里写点什么"))
    if len(text) > 8000:
        return fail(_t("太长了，这么长的内容直接发就好"))
    if not RUNNER.s["api_key"]:
        return fail(_t("还没有设置 API key"))

    def run() -> tuple[str, float]:
        r = api_client(RUNNER.s).messages.create(
            model="claude-haiku-5-5", max_tokens=1500, output_config={"effort": "low"},
            system=REWRITE_SYSTEM, messages=[{"role": "user", "content": text}])
        cost = (r.usage.input_tokens * 0.10 + r.usage.output_tokens * 0.50) / 1e6
        ledger.record("rewrite", RUNNER.session_id or "", cost,
                      {"input": r.usage.input_tokens, "output": r.usage.output_tokens}, "claude-haiku-5-5")
        return next((b.text for b in r.content if b.type == "text"), "").strip(), cost

    try:
        new, cost = await asyncio.to_thread(run)
    except Exception as e:  # noqa: BLE001
        log(f"rewrite: {e!r}")
        # 说人话：以前直接带出英文原文（Connection error. 之类）
        known, low = api_error_help(str(e)), str(e).lower()
        why = known[0] if known else (_t("连不上 Anthropic 的服务器，检查一下网络再试") if "connection" in low or "timed out" in low
                                      else short(e, 150))
        return fail(_t('优化失败：{0}', why))
    if not new:
        return fail(_t("没有得到改写结果，原文保持不变"))
    return ok(text=new, cost=cost)


def clipboard_image_bytes() -> bytes | None:
    try:
        from PIL import ImageGrab
        img = ImageGrab.grabclipboard()
    except Exception:  # noqa: BLE001
        return None
    if img is None or isinstance(img, list):
        return None
    import io
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


async def api_screenshot(request):
    """截图提问：打开 Windows 自带的截图工具，你框选后图片进剪贴板，这里等着取出来存到 uploads。"""
    import ctypes

    seq = ctypes.windll.user32.GetClipboardSequenceNumber
    before = seq()
    RUNNER.shot_cancel = False
    if (await jbody(request)).get("launch", True):
        try:
            os.startfile("ms-screenclip:")  # noqa: S606
        except OSError as e:
            log(f"screenclip: {e!r}")
            return fail(_t("打不开 Windows 的截图工具。可以按 Win+Shift+S 自己截图，截好后在输入框里按 Ctrl+V 粘贴。"))
    for _ in range(180):             # 最多等 90 秒
        await asyncio.sleep(0.5)
        if RUNNER.shot_cancel:
            return fail(_t("已取消截图"))
        if seq() == before:
            continue
        before = seq()
        now = await asyncio.to_thread(clipboard_image_bytes)
        if now:
            UPLOADS.mkdir(parents=True, exist_ok=True)
            dest = unique_path(UPLOADS, _t('截图-{0:%m%d-%H%M%S}.png', dt.datetime.now()))
            dest.write_bytes(now)
            return ok(name=dest.name, path=dest.relative_to(WORKSPACE).as_posix())
    return fail(_t("没等到截图（90 秒内没有截）。可以再点一次。"))


async def api_screenshot_cancel(request):
    RUNNER.shot_cancel = True
    return ok()


async def api_set_key(request):
    import anthropic

    d = await jbody(request)
    key = str(d.get("key", "")).strip().strip('"').strip("'")
    if not key.startswith("sk-ant-") or len(key) < 40 or any(c.isspace() for c in key):
        return fail(_t("格式不对：key 应该以 sk-ant- 开头，中间没有空格。复制的时候别漏了字符。"))
    ws_id = RUNNER.s.get("workspace_id") or ""

    def check() -> int:
        c = anthropic.Anthropic(api_key=key, max_retries=1,
                                default_headers={"anthropic-workspace-id": ws_id} if ws_id else None)
        return len(list(c.models.list()))

    try:
        await asyncio.to_thread(check)
    except anthropic.AuthenticationError:
        return fail(_t("这个 key 无效（可能复制不完整、已删除或已过期）。"))
    except anthropic.APIConnectionError:
        return fail(_t("连不上 Anthropic 服务器，检查一下网络或代理。"))
    except anthropic.APIStatusError as e:
        if is_workspace_error(str(e)):
            return fail(WORKSPACE_HELP)
        # 说人话：限流、服务器出错、没权限分开说（以前是英文原文，分不清是 key 错了还是服务器暂时坏了）
        known = api_error_help(str(e), getattr(e, "status_code", None))
        return fail(_t('验证没通过：{0}', known[0]) if known else _t('验证失败：{0}', short(e, 200)))
    days = d.get("days")
    expires = (dt.date.today() + dt.timedelta(days=int(days))).isoformat() if days else ""
    update_env({"ANTHROPIC_API_KEY": key, "KEY_EXPIRES": expires})
    RUNNER.s = load_settings()
    if not RUNNER.busy:
        await RUNNER.close_client()   # 下一句话用新 key 重新连接
    await RUNNER.emit_meta()
    return ok(masked=mask(key), expires=expires)


async def ws_handler(request: web.Request):
    origin = request.headers.get("Origin")
    if not token_ok(request.query.get("t")) or (origin and origin not in {f"http://{h}" for h in allowed_hosts()}):
        raise web.HTTPForbidden(text="forbidden")
    ws = web.WebSocketResponse(heartbeat=25, max_msg_size=8 * 1024 * 1024)
    await ws.prepare(request)
    RUNNER.clients.add(ws)
    WATCH.touch(True)
    await RUNNER.emit(RUNNER.snapshot(), only=ws)
    if snapshots.REPAIRED:
        note, snapshots.REPAIRED = snapshots.REPAIRED, ""
        log(f"snapshots repaired: {note}")
        await RUNNER.toast(ws, note, "info")
    try:
        async for m in ws:
            if m.type == WSMsgType.TEXT:
                try:
                    await on_ws_message(ws, json.loads(m.data))
                except Exception as e:  # noqa: BLE001
                    log(traceback.format_exc())
                    await RUNNER.toast(ws, explain_exception(e), "error")
    finally:
        RUNNER.clients.discard(ws)
        WATCH.touch()
    return ws


async def on_ws_message(ws, m: dict) -> None:
    r, kind = RUNNER, m.get("type")
    if kind == "approve":
        r.resolve(str(m.get("id")), {"choice": m.get("choice"), "reason": m.get("reason", "")})
        return
    if kind == "answer":
        r.resolve(str(m.get("id")), {"answers": m.get("answers")} if m.get("answers") else None)
        return
    if kind == "stop":
        await r.stop()
        return
    if kind == "ping":
        return
    if kind in ("plan_exit", "goal_resume", "goal_stop") and (RESTART.is_set() or r.switching):
        # 刚点开历史对话（旧的 Agent 程序还没关完）、正在换工作文件夹：这时动目标或方案，可能接到新对话上去
        await r.toast(ws, _t("正在切换，稍等一下再试。"), "error")
        return
    if kind == "plan_exit":
        await r.exit_plan()
        return
    if kind in ("resume_go", "resume_drop") or (kind == "goal_resume" and r.paused and (r.goal or {}).get("status") == "paused"):
        if r.busy or r.switching or RESTART.is_set():
            await r.toast(ws, _t("Agent 正在干活，等它做完，或者先点停止。"), "error")
        elif kind == "resume_drop":
            await r.drop_paused()
        else:
            r.user_stopped = r.interrupted = False
            await r.carry_on(ws)
        return
    if kind == "goal_resume":
        if r.busy:
            await r.toast(ws, _t("Agent 正在干活，等它做完再继续目标"), "error")
        else:
            r.user_stopped = r.interrupted = False
            await r.resume_goal()
        return
    if kind == "goal_stop":
        await r.stop_goal()
        return
    if kind == "warm":
        r.bg(r.warm())
        return
    if kind == "unqueue":
        i = find_queued(r.queue, m)
        if i >= 0:
            await r.release_buttons([r.queue.pop(i)])
            await r.emit_meta()
        return
    if kind == "steer_queued":                  # 排着的一条改成插话：移到最前面，这一步做完就带给它
        i = find_queued(r.queue, m)
        if i >= 0 and not r.queue[i].get("goal") and not r.queue[i].get("steer"):
            q = r.queue.pop(i)
            r.queue.insert(sum(1 for x in r.queue if x.get("steer")), {**q, "steer": True})
            await r.emit_meta()
        return
    display = short(str(m.get("display") or ""), 200) or None    # /review 这类命令：对话里只显示命令本身
    if kind == "steer":                         # 插话：没在干活时就是普通的一句话
        kind, steer = "send", r.busy
    else:
        steer = False
    if kind in ("send", "goal", "plan"):
        # 发不出去、也不能排队的时候：把原话退回给这个窗口（网页发出后已经清空了输入框，以前只闪一下提示，打的字就没了）
        why = (_t("正在切换工作文件夹，几秒后自动刷新，这句话没有发出去。") if RESTART.is_set()
               else _t("正在停止，这句话没有发出去，等几秒再发。") if r.busy and r.user_stopped
               else _t("正在切换，这句话没有发出去，稍等一下再发。") if r.switching and not r.busy
               else _t("Agent 正在干活，/plan 不能排队，等它做完再发。") if kind == "plan" and r.busy else "")
        if why:
            await r.unsent(ws, m, why)
            return
    if kind == "stop_step":                     # 只停手上这条命令
        await r.stop_step()
        return
    if kind == "keep_waiting":
        if r.cmd_watch and r.stuck:
            r.keep_waiting = r.cmd_watch[0]
            r.stuck = {**r.stuck, "keep": True, "until": 0}
            await r.emit_meta()
        return
    cap = cap_value(m.get("cap"))
    if kind == "cap":                           # 正在做的这件事：改“最多花多少”（空着就是不单独定）
        await r.change_cap(cap, ws)
        return
    if kind == "send" and r.busy:
        text = str(m.get("text") or "").strip()
        files = [f for f in (m.get("files") or []) if isinstance(f, str) and inside_workspace(f)]
        if text or files:
            q = {"text": text or _t("请看一下我上传的文件。"), "files": files, "display": display} | ({"cap": cap} if cap else {})
            if steer:                           # 排在别的前面：要是这一轮没赶上，也是下一句就发
                r.queue.insert(sum(1 for x in r.queue if x.get("steer")), {**q, "steer": True})
                await r.emit_meta()
                return
            r.queue.append(q)
            await r.mark_block_retried(text, display)    # 排上了就算用过（停止时排着的被清掉，按钮会恢复）
            await r.emit_meta()
            await r.toast(ws, _t("已排队：当前任务做完后自动发送"), "ok")
        return
    if kind == "goal" and r.busy:
        # 目标也能排队：一个做完接着下一个，每个在新对话里做（各管各的，不背着上一段的上下文，省钱）
        text = goal_text_of(m)
        if text:
            # 点了“仍然开始”（force）的也记着：以前排进来以后丢了这个标记，轮到它时又因为“钱估计不够”整队不做
            r.queue.append({"text": text, "files": [], "goal": True} | ({"force": True} if m.get("force") else {})
                           | ({"cap": cap} if cap else {}))
            await r.emit_meta()
            await r.toast(ws, _t("已排队：当前任务做完后，在新对话里开始这个目标"), "ok")
        return
    if kind == "approval" and m.get("mode") in ("auto", "bypass"):
        await r.set_approval(m["mode"])
        return
    # 上下文大小、闲置压缩开关只是改设置：正在干活时也能改，下一句话（重新连接时）生效
    if kind == "context_size":
        try:
            v = int(m.get("value") or 0)
        except (TypeError, ValueError):
            v = 0
        if v not in CONTEXT_SIZES:
            await r.toast(ws, _t("上下文大小不对"), "error")
            return
        update_env({"COMPACT_AT_TOKENS": str(v)})
        r.s = load_settings()           # 下一句话按新上限重新连接（接着同一个对话）
        r.compact_point = None          # 旧上限下报的压缩位置作废：下一句话后再问；这之前界面按新上限减 33K 估
        await r.emit_meta()
        return
    if kind == "idle_compact":
        update_env({"IDLE_COMPACT": "1" if flag(m.get("on")) else "0"})
        r.s = load_settings()
        await r.emit_meta()
        return
    if RESTART.is_set():
        await r.toast(ws, _t("正在切换工作文件夹，几秒后自动刷新。"), "error")
        return
    if r.switching:
        await r.toast(ws, _t("正在切换对话，稍等一下再试。"), "error")
        return
    if r.busy:
        await r.toast(ws, _t("Agent 正在干活，等它做完，或者先点停止。"), "error")
        return
    r.user_stopped = r.interrupted = False      # 你开始一件新事：上一次停止留下的标记清掉（准备期间再点停止才算数）
    if kind in ("send", "goal", "plan", "retry", "compact", "handoff"):
        r.take_over()
        r.tries = r.total_tries = 0
        r.next_cap = cap if kind in ("send", "goal") else r.turn_cap if kind == "retry" else None
    if kind == "send":
        text = str(m.get("text") or "").strip()
        files = [f for f in (m.get("files") or []) if isinstance(f, str) and inside_workspace(f)]
        if text or files:
            await r.send(text or _t("请看一下我上传的文件。"), files, display)
    elif kind == "new":
        await r.new_chat()
    elif kind == "open":
        await r.open_session(str(m.get("id") or "").strip().lower(), ws)
    elif kind == "model" and m.get("model") in MODEL_IDS:
        await r.set_model(m["model"], user=True)
    elif kind == "effort" and m.get("effort") in EFFORTS:
        await r.set_effort(m["effort"])
    elif kind == "undo":
        await r.undo(int(m.get("idx", -1)), ws)
    elif kind == "handoff":
        await r.handoff()
    elif kind == "plan":
        text = str(m.get("text") or "").strip()
        if text:
            await r.start_plan(text)
    elif kind == "goal":
        text = goal_text_of(m)
        if text:
            # 剩的钱估计不够做完：先问你一句（你点“仍然开始”会带着 force 再发一次）。
            # 估算要读文件（第一次还要翻以前的对话记录）：先占住，免得另一个窗口、闲置压缩这时也开始一件事
            r.busy = True
            try:
                warn = None if m.get("force") else await asyncio.to_thread(r.goal_shortfall, False, is_audit(text))
            except Exception:  # noqa: BLE001
                log(traceback.format_exc())
                warn = None                    # 估不出来就照常开始，别因为估算卡住
            if warn:
                await r.emit({"op": "goal_confirm", "text": text, "warn": warn, "cap": cap}, only=ws)
                await r.next_in_queue()        # 等着的这一会儿别的窗口排进来的，接着发；没有就空闲下来
                await r.emit_meta()
                return
            r.next_cap = cap                     # 上面问“仍然开始”之前可能等过一会儿：以这次发来的为准
            await r.start_goal(text)
    elif kind == "retry":
        idx = m.get("idx")
        if isinstance(idx, int) and not isinstance(idx, bool) and any(
                it.get("kind") == "user" for it in r.items[max(0, idx + 1):]):
            # 点的是往上翻到的一条旧出错提示：“重试”只能重做最近一轮，以前会把后来已经成功的那一轮再做一遍（再花钱、再改文件）
            await r.toast(ws, _t("这条出错提示是之前的，后面已经又聊过了。要重做那件事，直接再说一遍就好。"), "error")
            return
        await r.retry()
    elif kind == "compact":
        # 刚打开的历史对话还没连上 Claude 程序（r.client 是空的）也能压缩：以前提示“还没开始或很短”，其实没压缩（2026-12-05 审查发现）
        if r.client or (r.session_id and r.items):
            await r.compact()
        else:
            await r.toast(ws, _t("这个对话还没开始，不需要压缩。"))



def make_app() -> web.Application:
    app = web.Application(middlewares=[guard], client_max_size=MAX_UPLOAD + 1024 * 1024)
    app.router.add_get("/", index)
    app.router.add_static("/static/", GUI_DIR)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/api/ping", api_ping)
    app.router.add_post("/api/launch-code", api_launch_code)
    app.router.add_get("/api/sessions", api_sessions)
    app.router.add_get("/api/sessions/{sid}/read", api_read_session)
    app.router.add_post("/api/sessions/{sid}/rename", api_rename)
    app.router.add_post("/api/sessions/{sid}/delete", api_delete)
    app.router.add_post("/api/sessions-bulk", api_sessions_bulk)
    app.router.add_get("/api/files", api_files)
    app.router.add_get("/api/picture", api_picture)
    app.router.add_post("/api/open", api_open)
    app.router.add_post("/api/open-url", api_open_url)
    app.router.add_post("/api/upload", api_upload)
    app.router.add_get("/api/settings", api_get_settings)
    app.router.add_post("/api/settings", api_save_settings)
    app.router.add_get("/api/storage", api_storage)
    app.router.add_post("/api/storage/clean", api_storage_clean)
    app.router.add_get("/api/diagnostics", api_diagnostics)
    app.router.add_post("/api/key", api_set_key)
    app.router.add_post("/api/memory", api_memory)
    app.router.add_get("/api/diff", api_diff)
    app.router.add_get("/api/usage", api_usage)
    app.router.add_get("/api/context", api_context)
    app.router.add_get("/api/activity", api_activity)
    app.router.add_post("/api/calibrate", api_calibrate)
    app.router.add_post("/api/sessions/{sid}/pin", api_pin)
    app.router.add_get("/api/shortcuts", api_get_shortcuts)
    app.router.add_post("/api/shortcuts", api_save_shortcuts)
    app.router.add_post("/api/export", api_export)
    app.router.add_post("/api/rewrite", api_rewrite)
    app.router.add_post("/api/screenshot", api_screenshot)
    app.router.add_post("/api/screenshot/cancel", api_screenshot_cancel)
    app.router.add_get("/api/workspaces", api_workspaces)
    app.router.add_post("/api/workspace/pick", api_workspace_pick)
    app.router.add_post("/api/workspace", api_switch_workspace)
    app.router.add_post("/api/update/check", api_update_check)
    app.router.add_post("/api/update/apply", api_update_apply)
    return app


# ---------------------------------------------------------------------------
# 窗口和生命周期
# ---------------------------------------------------------------------------

class Watch:
    """没有窗口连着一段时间后自动退出，避免后台服务一直挂着。"""

    def __init__(self) -> None:
        self.last = time.time()
        self.had_client = False

    def touch(self, connected: bool = False) -> None:
        self.last = time.time()
        self.had_client = self.had_client or connected


WATCH = Watch()


def find_browser() -> str | None:
    candidates = []
    for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            candidates.append(Path(base) / "Microsoft/Edge/Application/msedge.exe")
            candidates.append(Path(base) / "Google/Chrome/Application/chrome.exe")
    for c in candidates:
        if c.exists():
            return str(c)
    return shutil.which("msedge") or shutil.which("chrome")


def open_window(port: int, code: str | None = None):
    """code：一次性开窗口码。本进程就是后台时自己生成；后台已经在跑时，向它要一个（见 main）。"""
    url = f"http://127.0.0.1:{port}/?k={code or new_launch_code()}"
    exe = find_browser()
    if exe:
        try:
            return subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={WINDOW_PROFILE}",
                                     "--window-size=1320,880", "--no-first-run", "--no-default-browser-check",
                                     # 不同步：新的窗口配置会自动登录你的微软账号、把这个窗口的浏览记录同步上去（2026-12-13 实测弹出同步页）
                                     "--disable-sync", "--disable-features=Translate", "--lang=zh-CN"])
        except OSError as e:
            log(f"open window: {e!r}")
    webbrowser.open(url)
    return None


def running_server() -> dict | None:
    try:
        info = json.loads(SERVER_FILE.read_text(encoding="utf-8"))
        req = urllib.request.Request(f"http://127.0.0.1:{info['port']}/api/ping", headers={"X-Token": info["token"]})
        with urllib.request.urlopen(req, timeout=2) as resp:
            return info if resp.status == 200 else None
    except Exception:  # noqa: BLE001
        return None


async def icon_loop() -> None:
    """开着窗口时，保证任务栏上是清晰的图标（见 winicon.py）。出错只记一次日志，不影响别的。"""
    failed = False
    while True:
        await asyncio.sleep(1)
        if RUNNER.clients:
            try:
                await asyncio.to_thread(winicon.refresh, WINDOW_PROFILE)
            except Exception:  # noqa: BLE001
                if not failed:
                    log(traceback.format_exc())
                failed = True


def pick_port(wait: bool = False) -> int:
    """wait：换工作文件夹后重启时，等旧进程把端口让出来（最多 15 秒），已经打开的窗口才能连回同一个地址。"""
    deadline = time.time() + (15 if wait else 0)
    while True:
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", PREFERRED_PORT))
                return PREFERRED_PORT
            except OSError:
                pass
        if time.time() >= deadline:
            break
        time.sleep(0.3)
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]
        except OSError:
            raise RuntimeError(_t("找不到可用的端口")) from None


async def serve(no_window: bool) -> None:
    global RUNNER, SANDBOX_TASK
    RUNNER = Runner()
    trim_logs()
    snap_task = asyncio.create_task(asyncio.to_thread(snapshots.ensure_repo))     # 大项目要扫几秒：窗口先开，不等它
    try:
        await asyncio.to_thread(RUNNER.load_unfinished)
    except Exception:  # noqa: BLE001   记录坏了：当没有，照常启动
        log(traceback.format_exc())
    load_update_result()
    # Windows 安全沙盒：本机 key 转发（真 key 只在这个进程里），再在后台打标记（第一次要几十秒；连 Claude 程序前会等它）
    proxy = None
    if sandbox.supported():
        proxy = await keyproxy.KeyProxy(lambda: RUNNER.s.get("api_key") or "", log=log).start()
        proxy.on_busy = RUNNER.wait_out
        SANDBOX_TASK = asyncio.create_task(asyncio.to_thread(prepare_sandbox))
    app = make_app()
    web_runner = web.AppRunner(app, access_log=None)
    await web_runner.setup()
    await web.TCPSite(web_runner, "127.0.0.1", PORT).start()
    # 里面有界面口令：先打上“沙盒不准读”的标记再写（退出时会删掉，下次启动重新建）
    sandbox.write_protected(SERVER_FILE, json.dumps({"port": PORT, "token": TOKEN, "pid": os.getpid()}))
    log(f"started on {PORT}" + (f" in {WORKSPACE}" if CUSTOM_WS else ""))
    window = None if no_window else open_window(PORT)
    awake, ledger_seen = False, (ledger.stamp(), dt.date.today())
    update_task = asyncio.create_task(update_loop())
    icon_task = asyncio.create_task(icon_loop())
    try:
        while True:
            await asyncio.sleep(2)
            waiting = RUNNER.paused is not None and RUNNER.paused["kind"] == "auto"
            if (RUNNER.busy or waiting) != awake:    # 干活期间不让电脑自动睡眠（过夜跑排队的目标），干完恢复
                awake = RUNNER.busy or waiting
                keep_awake(awake)
            if waiting:
                RUNNER.bg(RUNNER.auto_tick())
            if RUNNER.clients and (st := (ledger.stamp(), dt.date.today())) != ledger_seen:
                # 账本变了（包括命令行版、批量处理、别的进程花的钱）：左下角马上跟着更新（以前只在这个窗口自己干活时才刷新）
                # 过了零点也更新一次：以前放着不动时“今天已用”一直停在昨天的数（2026-12-03 /audit 审旧版时提出）
                ledger_seen = st
                _cycle_cache["v"] = None
                await RUNNER.emit_meta()
            if RESTART.is_set():                # 换了工作文件夹：退出，由新进程接着服务
                break
            try:
                await RUNNER.idle_tick()        # 对话放着快 1 小时：趁缓存还在先压缩（只在窗口开着时）
            except Exception:  # noqa: BLE001
                log(traceback.format_exc())
            if RUNNER.clients:
                WATCH.touch(True)
                continue
            if RUNNER.waits_for_limit():     # 关着窗口等每日上限、消费上限恢复：下面的 12 小时从恢复以后才开始算，免得等到一半就退出
                WATCH.last = time.time()
                continue
            idle = time.time() - WATCH.last
            # 还在干活、或者还有排着的目标时关了窗口：后台接着做完（以前只等 10 分钟就退出，排队的目标全没了）。
            # 目标都有预算、次数和每日上限兜底，不会无限跑；再加一个 12 小时的保险
            if (RUNNER.busy or RUNNER.queue or waiting) and idle < BUSY_GRACE:
                continue
            if window is not None and window.poll() is not None and WATCH.had_client and idle > 8:
                break
            if idle > (90 if WATCH.had_client else 240):
                break
    finally:
        log("stopping")
        if RUNNER.busy or RUNNER.queue:          # 关窗口后等了 12 小时还没做完：留着记录，下次打开能接着做
            d = RUNNER.journal()
            RUNNER.frozen = True
            await asyncio.to_thread(recovery.save, {**d, "kind": "later"})
        update_task.cancel()
        icon_task.cancel()
        snap_task.cancel()
        if UPDATING:
            # 点了“现在更新”：交给装更新的进程（它等这个进程退出、换文件，再像换文件夹那样重新起来，窗口自动重连、刷新）
            updater.spawn_apply(os.getpid(), ["--no-window", "--restart"])
        elif RESTART.is_set():
            # 先叫新进程起来（它会等端口让出来），再主动关掉网页的连接：不然要等连接超时，换文件夹得半分钟
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--no-window", "--restart"],
                             cwd=str(ROOT), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for ws in list(RUNNER.clients):
            try:
                await ws.close(code=1012, message=b"restart")    # 1012：服务重启，网页会自动重连
            except Exception:  # noqa: BLE001
                pass
        await RUNNER.stop()
        await RUNNER.close_client()
        await web_runner.cleanup()
        if proxy is not None:
            await proxy.stop()
        try:
            if json.loads(SERVER_FILE.read_text(encoding="utf-8")).get("pid") == os.getpid():
                SERVER_FILE.unlink()
        except (OSError, ValueError):
            pass


BUSY_GRACE = 12 * 3600          # 关了窗口以后，后台最多再接着干多久（秒）


def keep_awake(on: bool) -> None:
    """干活时请 Windows 别自动睡眠（屏幕照常可以关）；没活了撤销。进程退出时 Windows 也会自动撤销。"""
    if os.name != "nt":
        return
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except Exception as e:  # noqa: BLE001
        log(f"keep awake: {e!r}")


def message_box(text: str) -> None:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, _t("远航"), 0x10)
    except Exception:  # noqa: BLE001
        pass


def hide_child_consoles() -> None:
    """用 pythonw 启动时没有控制台，子程序（git、Agent 程序、PowerShell）会各自弹出黑窗口。
    这里先建一个隐藏的控制台，子程序都用它，就不会闪窗口了。"""
    if os.name != "nt" or not sys.executable.lower().endswith("pythonw.exe"):
        return
    try:
        import ctypes
        k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
        if not k32.GetConsoleWindow() and k32.AllocConsole():
            u32.ShowWindow(k32.GetConsoleWindow(), 0)
    except Exception as e:  # noqa: BLE001
        log(f"hide console: {e!r}")


def rename_old_shortcut() -> None:
    """从“Claude 助手”更新上来的：桌面图标换成新名字。换不了不要紧，照常打开。"""
    try:
        desktop = shortcut.desktop_dir()
        if desktop and (new := shortcut.rename_old(desktop, common.UI_LANG, ROOT)):
            log(f"desktop shortcut renamed: {new.name}")
    except Exception as e:  # noqa: BLE001
        log(f"rename shortcut: {e!r}")


def main() -> None:
    global PORT
    no_window = "--no-window" in sys.argv
    try:
        info = running_server()
        if info and not no_window:
            # 已经开着：向正在运行的后台要一个一次性开窗口码，再开一个窗口
            req = urllib.request.Request(f"http://127.0.0.1:{info['port']}/api/launch-code", method="POST",
                                         headers={"X-Token": info["token"]})
            with urllib.request.urlopen(req, timeout=5) as resp:
                open_window(info["port"], json.loads(resp.read())["code"])
            return
        if start_staged_update():
            return
        hide_child_consoles()
        rename_old_shortcut()
        if not CUSTOM_WS:
            UPLOADS.mkdir(parents=True, exist_ok=True)   # 你自己选的文件夹里，上传时才建
        PORT = pick_port(wait="--restart" in sys.argv)
        sys.modules["common"].LIVE_PORTS.add(PORT)          # 换了随机端口也照样不许 Agent 访问（以前规则只认 18765）
        if "--restart" in sys.argv and PORT != PREFERRED_PORT:
            no_window = False      # 换文件夹重启后没拿回原来的端口：旧窗口连不上了，开个新窗口
        asyncio.run(serve(no_window))
    except KeyboardInterrupt:
        pass
    except Exception as e:  # noqa: BLE001
        log(traceback.format_exc())
        message_box(_t('远航启动失败：\n{0}\n\n详细信息在 logs\\gui.log', short(e, 300)))


if __name__ == "__main__":
    main()
