"""共享配置：读取 .env、定义路径、组装 Agent SDK 的选项。

chat.py、check_setup.py 都从这里拿配置，改设置只需要改 .env。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
import warnings
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

# 我们有意让只读工具免审批，SDK 对此的提醒对新手只是噪音
warnings.filterwarnings("ignore", message=r".*can_use_tool will not be invoked.*")

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "logs"                    # 花费记录、错误日志
CLAUDE_HOME = ROOT / ".claude-home"     # SDK 专用的配置目录（与你的 Claude Code 隔离）
ENV_FILE = ROOT / ".env"
# 界面口令、后台地址、助手窗口的浏览器配置：放在沙盒里的程序读不到也改不了的文件夹（sandbox.private_dir 打标记）。
# 以前放在 .claude-home 里，那里沙盒能写：Agent 能删掉口令换成自己的、往窗口的浏览器配置里加代理，偷看窗口和后台之间的口令
# 和 key（2026-12-13 安全测试实测）
PRIVATE = ROOT / ".claude-private"


# ---------------------------------------------------------------- 界面语言（2026-12-12，多语言）
# 中文是原文；其他语言按 app/i18n/<语言>.json 查，没翻的退回英文。没设过（或设成“跟随系统”）时跟 Windows 的显示语言走。
# 语言列表、跟系统、查表都在 i18n_lite.py（只用自带库，命令行脚本没装依赖时也要用）。
# 换语言时后台会重启（模块里现成的文字表要按新语言重新生成）
import i18n_lite  # noqa: E402
from i18n_lite import LANG_ENGLISH, LANG_NATIVE, LANG_ZH, LANGS, match_lang, normalize, system_lang  # noqa: E402,F401


def env_lang() -> str:
    return i18n_lite.env_lang(ENV_FILE)


UI_LANG = env_lang()
_DICTS: dict = {}


def _t(key: str, *args) -> str:
    """界面上的一句话：key 是中文原文（原来的 f-string 改成 {0}、{1}…，args 依次填进去）。别的语言查对照表，
    查不到就退回英文、再不行用中文（不会报错）。"""
    return i18n_lite.translate(UI_LANG, key, args, _DICTS)


def _tx(ident: str, zh: str) -> str:
    """同一个中文在别的语言里要不同说法时：按编号查（@xxx），中文界面和查不到时用 zh。"""
    hit = i18n_lite.lookup(UI_LANG, ident, _DICTS)
    return hit[0] if hit else zh


def lang_name() -> str:
    return LANG_ENGLISH.get(UI_LANG, "English")


def prompt_for_lang(text: str) -> str:
    """系统提示按界面语言调整：中文原样；别的语言把“用简体中文回答”改成用那种语言，再加一段英文说明。"""
    if UI_LANG == "zh":
        return text
    zh_name = LANG_ZH.get(UI_LANG, "英文")
    return (text.replace("用简体中文回答", f"用{zh_name}回答").replace("description 参数也必须用中文写", f"description 参数用{zh_name}写")
            + lang_note())


def lang_note() -> str:
    """不是中文界面时加进系统提示：上面的说明是中文写的，但要用用户的语言回答、写报告。"""
    if UI_LANG == "zh":
        return ""
    name = lang_name()
    return (f"\n\nLANGUAGE: The user reads {name}. The instructions above are written in Chinese, but always talk to the "
            f"user in {name}: replies, questions, plans, progress notes, reports, summaries and file contents meant for "
            f"the user. This includes labels the instructions ask for in Chinese, such as 属实 / 部分属实 / 不属实 / 存疑 "
            f"(true / partly true / false / doubtful), 已作废 (void), 未核实 (unverified) and the 核对结果 (check results) "
            f"section: write them in {name}. Keep code identifiers, commands and file paths as they are.")


# 默认工作文件夹：放“我的偏好”（CLAUDE.md）和技能。选了别的文件夹时，它也会一起加载，偏好和技能到哪都能用
HOME_WS = ROOT / "workspace"
WORKSPACES_FILE = CLAUDE_HOME / "workspaces.json"   # 最近用过的文件夹、各自能不能自动存档
# 存密码、密钥的地方（文件夹名或文件名）：Agent 一律不能读
SENSITIVE_PARTS = {".ssh", ".aws", ".gnupg", ".azure", ".kube", ".docker", ".git-credentials", ".netrc", "_netrc",
                   ".npmrc", ".pypirc", ".cargo", "gcloud", ".credentials.json", ".pgpass",
                   # 2026-12-03 /audit 审旧版、对照现版实测：这些读文件工具以前不用问就能读，再用免审批的网页搜索带出去
                   "psreadline",                                    # PowerShell 的命令历史（常有手敲的密码、令牌）
                   "user data", "login data", "login data for account",   # Chrome / Edge 的资料夹（登录信息、Cookie）
                   "logins.json", "key4.db", "cookies.sqlite",      # Firefox
                   "rclone.conf", ".terraform.d", ".boto", ".s3cfg"}     # 云存储、云服务的凭据
GUI_PORT = 18765                        # 图形界面的本机端口：Agent 的命令、网页工具都不许访问它（不然能自己批准自己）
LIVE_PORTS = {GUI_PORT}                 # 18765 被占用时界面会换一个随机端口（gui.py pick_port），换了以后也加进来


def _port_hit(text: str) -> bool:
    """命令、网址里有没有界面的端口：前面补 0（:018765）、中间夹反斜杠（1876\\5，bash 会把 \\5 当成 5）也算
    （2026-11-30 助手审自己旧代码时找到的写法）"""
    # 制表符、换行也去掉：浏览器会把网址里的 \t \r \n 删掉（网址标准），1876<TAB>5 实际访问的就是界面端口（2026-12-13 定时审查发现）
    t = re.sub(r"[\\'\"`^\t\r\n]", "", str(text))
    return any(re.search(rf"(?<!\d)0*{p}(?!\d)", t) for p in LIVE_PORTS)
# 自动存档（撤销）只给不太大的文件夹开：太大的话第一次存档很慢，还会在程序文件夹里复制一大份
SNAPSHOT_MAX_FILES, SNAPSHOT_MAX_BYTES = 5000, 500 * 1024 * 1024
SNAPSHOT_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".next", ".cache", "dist", "build",
                      ".playwright-mcp"}     # 最后这个：浏览器工具留下的网页快照


def workspace_problem(path: Path) -> str | None:
    """这个文件夹能不能选作工作文件夹。不能就返回原因（给用户看的大白话）。"""
    if odd_path(str(path)):
        return _t("不支持这种路径写法（\\\\?\\、网络共享路径），请选一个普通的本机文件夹。")
    try:
        p = Path(os.path.expandvars(str(path))).expanduser().resolve()
    except OSError:
        return _t("找不到这个文件夹。")
    if not p.is_dir():
        return _t("找不到这个文件夹。")
    root = ROOT.resolve()
    if p == HOME_WS.resolve():
        return None
    if p == root or root in p.parents:
        return _t("这是程序自己的文件夹（里面有你的 API key 和程序代码），不能选。")
    if p in root.parents:
        return _t('这个文件夹里面包含了程序自己的文件夹（{0}），选它 Agent 就能碰到你的 API key。请选里面更具体的文件夹。', root.name)
    if len(p.parts) <= 1:
        return _t("整个磁盘太大了，请选一个具体的文件夹。")
    if p == Path.home().resolve():
        return _t("整个用户文件夹太大了，请选里面具体的文件夹，比如“文档”里的某个项目。")
    blocked = [os.environ.get(v) for v in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData",
                                            "APPDATA", "LOCALAPPDATA")] + [str(Path.home() / "AppData")]
    for b in blocked:
        if b and (p == Path(b).resolve() or Path(b).resolve() in p.parents):
            return _t("这是系统或软件自己的文件夹，不适合让 Agent 在里面干活。")
    if any(part.lower() in SENSITIVE_PARTS for part in p.parts):
        return _t("这里存着密码或密钥，不能选。")
    return None


def odd_path(raw: str) -> bool:
    """\\\\?\\C:\\…、\\\\.\\…、\\\\server\\share（包括 \\\\localhost\\C$）这些特殊写法：Python 解析后会保留前缀，
    安全检查认不出它其实指向程序自己的文件夹（审查时实测能绕过）。正常用不到，一律不让用。"""
    return str(raw).strip().replace("/", "\\").startswith("\\\\")


def folder_fits_snapshots(p: Path) -> bool:
    """文件数、总大小在范围内才开自动存档（跳过依赖包、编译产物这些文件夹）。"""
    n = size = 0
    for dirpath, dirnames, filenames in os.walk(p):
        # 目录联接不进去算：存档也不进去（2026-12-09 定时审查发现以前会把联接指向的大文件夹整个算进来）
        dirnames[:] = [d for d in dirnames if d not in SNAPSHOT_SKIP_DIRS and not d.startswith(".venv")
                       and not os.path.isjunction(os.path.join(dirpath, d))]
        n += len(filenames)
        for f in filenames:
            try:
                size += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
        if n > SNAPSHOT_MAX_FILES or size > SNAPSHOT_MAX_BYTES:
            return False
    return True


SNAPSHOT_MB_CHOICES = (0, 50, 100, 200, 500)       # 单个文件超过多少 MB 就不存档；0 = 不限


def _snapshot_mb(raw: str) -> int:
    try:
        return max(0, int(raw.strip() or 0))
    except ValueError:
        return 0


def write_safely(path: Path, text: str) -> None:
    """改写一个文件：先写临时文件、真的落到硬盘，再换过去。写到一半断电，留下的还是原来那份，不会是半截或者空的。"""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def load_workspaces() -> dict:
    try:
        data = json.loads(WORKSPACES_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def remember_workspace(path: Path, snap: bool) -> None:
    """记到“最近用过的文件夹”里（最多 8 个），顺便记下这个文件夹能不能自动存档。"""
    data = load_workspaces()
    key = str(path)
    recent = [r for r in data.get("recent", []) if isinstance(r, dict) and r.get("path") != key]
    data["recent"] = ([{"path": key, "snap": snap}] + recent)[:8]
    write_safely(WORKSPACES_FILE, json.dumps(data, ensure_ascii=False, indent=1))


def _pick_workspace() -> tuple[Path, str]:
    raw = (dotenv_values(ENV_FILE, interpolate=False).get("WORKSPACE_DIR") or "").strip() if ENV_FILE.exists() else ""
    if not raw:
        return HOME_WS, ""
    why = workspace_problem(Path(raw))
    if why:
        return HOME_WS, _t('之前选的文件夹 {0} 现在用不了（{1}），先回到了默认文件夹。', raw, why)
    return Path(os.path.expandvars(raw)).expanduser().resolve(), ""


HOME_WS.mkdir(parents=True, exist_ok=True)
CLAUDE_HOME.mkdir(parents=True, exist_ok=True)
WORKSPACE, WORKSPACE_NOTE = _pick_workspace()        # agent 干活的文件夹（cwd）
CUSTOM_WS = WORKSPACE.resolve() != HOME_WS.resolve()  # 选的是不是你自己的文件夹（不是默认的 workspace）

def _git_bash() -> str | None:
    """找 Git for Windows 自带的 bash.exe（Claude 程序的 Bash 工具靠它；没有的话只能用 PowerShell）。"""
    cands = [os.environ.get("CLAUDE_CODE_GIT_BASH_PATH", "")]
    git = shutil.which("git")
    if git:
        g = Path(git).resolve()
        cands += [str(g.parent.parent / "bin" / "bash.exe"), str(g.parent / "bash.exe")]
    cands += [r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files (x86)\Git\bin\bash.exe"]
    return next((c for c in cands if c and Path(c).is_file()), None)


HAS_GIT = shutil.which("git") is not None
GIT_BASH = _git_bash()
SNAPSHOTS_ON = HAS_GIT and ((not CUSTOM_WS) or next((r.get("snap", False) for r in load_workspaces().get("recent", [])
                                                     if r.get("path") == str(WORKSPACE)), False))
OUTPUT = WORKSPACE / "output"           # 交付物放这里（你自己的文件夹里用到时才建）
TOOLS_VENV = ROOT / ".venv-tools"      # agent 写脚本时用的 Python（装好了处理表格、文档、PDF、画图的库）
TOOLS_NODE = ROOT / ".tools-node"      # agent 生成 Word / PPT 时用的 Node 库，写 JS 用的 typescript / eslint / prettier，浏览器工具
TOOLS_BROWSER = ROOT / ".tools-browser"   # 浏览器工具在安全沙盒里用的无界面 Chromium
TOOLS_BIN = ROOT / ".tools-bin"        # 命令行小工具：pandoc、ripgrep（每个一个子文件夹，官方压缩包原样解开）

# 每百万 token 的美元价格（输入, 输出, 缓存读取），只用于估算。实际以 Console 账单为准。
def cache_write_mult() -> float:
    """写入缓存的价格倍数：保留 1 小时是输入价的 2 倍，保留 5 分钟是 1.25 倍。"""
    return 2.0 if os.environ.get("CACHE_1H", "1").strip() == "1" else 1.25


PRICES = {
    "claude-fable-5-2": (8.00, 40.00, 0.20),
    "claude-opus-5-6": (4.00, 20.00, 0.20),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-sonnet-5-6": (2.00, 10.00, 0.10),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
# Haiku 5.5 分两档：一次请求的输入（含缓存）超过 10 万 token，整次请求按高一档算（缓存读按同样的一折估）
PRICES_LONG = {"claude-haiku-5-5": (100_000, (0.50, 2.50, 0.05))}


def model_key(model: str | None) -> str | None:
    """价格表里对应的那个模型：名字完全一样，或者后面接的是日期、[1m] 这类后缀（-、[、@ 开头）。
    以前只看开头，claude-sonnet-5-50 这种别的型号也被当成 Sonnet 5.5 估价（2026-12-05 审查发现）。"""
    m = str(model or "")
    for k in PRICES:
        if m == k or (m.startswith(k) and m[len(k)] in "-[@"):
            return k
    return None


def model_price(model: str | None, prompt_tokens: int = 0):
    """模型的每百万 token 价格（输入, 输出, 缓存读）。模型名可能带日期后缀（见 model_key）。"""
    k = model_key(model)
    if k is None:
        return None
    long = PRICES_LONG.get(k)
    return long[1] if long and prompt_tokens > long[0] else PRICES[k]

for d in (HOME_WS / "output", LOGS):
    d.mkdir(parents=True, exist_ok=True)

# 第一次运行：在默认文件夹放一份“我的偏好”模板，并让自动存档忽略依赖包等大文件（不往你自己选的文件夹里放任何东西）
MEMORY_FILE = HOME_WS / "CLAUDE.md"
if not MEMORY_FILE.exists() and (ROOT / "app" / "templates" / "CLAUDE.md").exists():
    MEMORY_FILE.write_text((ROOT / "app" / "templates" / "CLAUDE.md").read_text(encoding="utf-8"), encoding="utf-8")
_ignore = HOME_WS / ".gitignore"
if not _ignore.exists():
    _ignore.write_text("node_modules/\n__pycache__/\n.venv*/\n*.pyc\n.playwright-mcp/\n", encoding="utf-8")
elif ".playwright-mcp/" not in (_old := _ignore.read_text(encoding="utf-8", errors="ignore")):
    # 浏览器工具每次都会留下网页快照文件：不存档，也不出现在“这一轮改动的文件”里（老版本建的这个文件补上一行）
    _ignore.write_text(_old.rstrip("\n") + "\n.playwright-mcp/\n", encoding="utf-8")


# 每一系现在最新的一代。设置和 .env 里可以只写 opus / sonnet / haiku / fable：以后出了新一代、助手更新支持了，
# 只改这里，大家就自动换过去，不用一项项改 .env（2026-12-27 你问“env 怎么办，怎么能更自由地换模型”）
LATEST_MODEL = {"fable": "claude-fable-5-2", "opus": "claude-opus-5-6", "sonnet": "claude-sonnet-5-6", "haiku": "claude-haiku-5-5"}


def latest_model(v: str) -> str:
    """opus 这样的系列名 → 现在最新的型号；已经是具体型号的原样返回。"""
    v = (v or "").strip()
    return LATEST_MODEL.get(v.lower(), v)


CACHE_KEEP_CHOICES = (1, 2, 4, 8)


def _keep_hours(v) -> int:
    """缓存保留几小时：只认能选的那几档，别的当 1 小时（不续）。"""
    try:
        n = int(str(v or "").strip() or 1)
    except ValueError:
        return 1
    return n if n in CACHE_KEEP_CHOICES else 1


def load_settings() -> dict:
    """读取 .env（覆盖系统里可能残留的同名变量），返回设置字典。

    API key 读出来后就从环境变量里删掉：Claude 程序通过 key_helper.py 取 key，
    这样 Agent 运行的命令（Python 脚本、PowerShell 等）继承不到它。"""
    load_dotenv(ENV_FILE, override=True, interpolate=False)   # 不展开 ${...}：路径里有 $ 也原样读
    # 你系统里可能残留的其他登录方式（会抢在 API key 前面生效，或者把账单转到别处）：本程序只用 .env 里的 API key
    in_file = dotenv_values(ENV_FILE, interpolate=False) if ENV_FILE.exists() else {}
    # CLAUDE_CODE_OAUTH_TOKEN（用过 claude setup-token 的人会有）：留着的话 Agent 跑的每条命令都能看到你订阅的登录令牌
    for stray in ("ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
                  "CLAUDE_CODE_USE_FOUNDRY"):
        if stray not in in_file:
            os.environ.pop(stray, None)
    g = os.environ.get
    key = g("ANTHROPIC_API_KEY", "").strip()
    os.environ.pop("ANTHROPIC_API_KEY", None)
    choice: dict[str, str] = {}

    def gm(env: str, name: str, default: str) -> str:
        """模型设置：换成真正的型号；.env 里原来写的（可能是“opus”）记在 model_choice 里，设置页显示、保存都用它。"""
        choice[name] = (g(env, default) or "").strip()
        return latest_model(choice[name])

    s = {
        "model_choice": choice,
        "api_key": key,
        "workspace_id": g("WORKSPACE_ID", "").strip(),
        "main_model": gm("MAIN_MODEL", "main_model", "opus"),
        "main_effort": g("MAIN_EFFORT", "medium"),
        "fallback_model": gm("FALLBACK_MODEL", "fallback_model", "sonnet"),
        "scout_model": gm("SCOUT_MODEL", "scout_model", "haiku"),
        "researcher_model": gm("RESEARCHER_MODEL", "researcher_model", "sonnet"),
        "worker_model": gm("WORKER_MODEL", "worker_model", "sonnet"),
        # 默认 400K：和 Claude Code 现在的默认（auto，约 40 万）一样（2026-12-10 用户要求；以前是 200K）
        "compact_at": int(min(max(_num(g("COMPACT_AT_TOKENS"), 400000), 100000), 1000000)),
        "batch_model": gm("BATCH_MODEL", "batch_model", "sonnet"),
        "batch_effort": g("BATCH_EFFORT", "low"),
        # 只有两档：auto 智能判断 / bypass 全部放行（旧版的 ask、all 分别并进这两档）
        "approval_mode": "bypass" if g("APPROVAL_MODE", "auto").strip().lower() in ("bypass", "all") else "auto",
        "browser": g("ENABLE_BROWSER", "1").strip() == "1",
        "goal_budget": _num(g("GOAL_BUDGET_USD"), 10.0),
        # /audit 分头审代码一次的预算：实测一次 $10.3–11.1（2026-12-03、12-05 四次），用一般目标的 $10 大多审到最后被停下
        "audit_budget": _num(g("AUDIT_BUDGET_USD"), 15.0),
        # /goal 用哪个模型：空着就跟当前选的模型一样；填了就在目标开始时换过去、做完换回来
        "goal_model": gm("GOAL_MODEL", "goal_model", ""),
        **spend_caps(g),
        "cache_1h": g("CACHE_1H", "1").strip() == "1",
        # 主对话的缓存保留几小时。官方最久 1 小时；更久是助手快过期时替你续（gui.py keep_cache，只在界面版、开着沙盒时）
        "cache_keep": _keep_hours(g("CACHE_KEEP_HOURS", "1")),
        "docs_mcp": g("ENABLE_DOCS_MCP", "1").strip() == "1",
        # Windows 安全沙盒（sandbox.py）：Claude 程序和 Agent 的命令在低完整性级别下跑、不拿真 key。默认开
        "sandbox": g("SANDBOX", "1").strip() != "0",
        # 沙盒里读不到浏览器、聊天软件、编辑器存的登录状态（SANDBOX_APP_DATA）。默认开；关掉会把标记撤掉
        "protect_app_data": g("PROTECT_APP_DATA", "1").strip() != "0",
        # 自动更新（updater.py）：每天看一次 GitHub 上的新版本，下载、核对签名，下次打开时装上。默认开
        "auto_update": g("AUTO_UPDATE", "1").strip() != "0",
        "auto_resume": g("AUTO_RESUME", "1").strip() != "0",
        "snapshot_max_mb": _snapshot_mb(g("SNAPSHOT_MAX_FILE_MB", "0")),
        # 界面语言：zh / en；没设过跟 Windows 的显示语言走
        # 界面语言：语言代码；空的 = 跟随系统
        "language": normalize(g("LANGUAGE")),
        # 闲置压缩：对话放着快 1 小时（缓存快过期）就趁缓存还在先压缩，回来时不用按 2 倍价把整段内容重写进缓存。
        # 对话内容（不算系统提示和工具说明）少于这么多 token 时不压缩：重写也不贵，压缩反而亏
        "idle_compact": g("IDLE_COMPACT", "1").strip() != "0",
        "idle_compact_min": int(min(max(_num(g("IDLE_COMPACT_MIN_TOKENS"), 50000), 10000), 900000)),
        # 目标验收通过后，派核对员（另一个模型、全新的上下文）逐条对照原始资料核对成品里的结论，错的改掉再交给你。
        # 实测自动审查报告里约 9% 的结论是错的、36% 只对一半，多是心算的数字和没实测的“很少发生”
        "verify_goals": g("VERIFY_GOALS", "1").strip() != "0",
        # 核对员默认 Haiku：2026-11-19 实测 4 份报告、38 处已知错误，Haiku 抓到的不比 Sonnet 少（全中 10 / 4），钱只要十分之一
        "checker_model": gm("CHECKER_MODEL", "checker_model", "haiku"),
        # 核对方式：deep（默认）= 一个强模型照“逐条细查”的要求、高思考档去查；standard = 三个 Haiku（便宜）。
        # 2026-11-20 四个功能各跑两遍对比：核对后另派模型复查，深度核对 78 条里 9 条还要改（12%），标准核对 69 条里 21 条（30%），
        # 四组每组都是深度更准（当时深度核对员用 Opus，每份多花约 $1–1.5）。钱不够深度核对时自动改用标准核对
        "verify_mode": "standard" if g("VERIFY_MODE", "deep").strip().lower() == "standard" else "deep",
        # 深度核对员默认 Sonnet：2026-11-21 两个功能各跑两遍（深度核对员一遍 Opus、一遍 Sonnet），最终报告盲审复查，
        # 还要改的条目 Sonnet 38 条里 6 条（16%）、Opus 57 条里 10 条（18%），差不多；11-22 又两个功能各两遍：Sonnet 36 条里 5 条、
        # Opus 41 条里 6 条，两天合起来 Sonnet 74 条里 11 条（15%）、Opus 98 条里 16 条（16%）。核对员本身 Sonnet $0.59/$1.12、
        # Opus $1.65/$1.81，约一半。前天在有标准答案的两份报告上 Opus 略好（全中 8 对 6）。想要最细就填 claude-opus-5-6（上面是 Opus 5.5 时测的）
        "deep_checker_model": gm("DEEP_CHECKER_MODEL", "deep_checker_model", "sonnet"),
        # /audit 分头审代码时派的审查员用哪个模型（高思考档，同时派几个）
        "reviewer_model": gm("REVIEWER_MODEL", "reviewer_model", "sonnet"),
    }
    s["goal_budget"] = min(s["goal_budget"], s["budget"])   # 目标预算超过对话上限也没用：按对话上限算
    s["audit_budget"] = min(s["audit_budget"], s["budget"])
    return s


def spend_caps(g) -> dict:
    """三个花费上限（g 按名字取 .env 里的值）。"""
    return {
        "budget": _num(g("SESSION_BUDGET_USD"), 20.0),
        # 整个程序每月最多花多少（本机估算）：到了就不再发新消息。默认等于每月额度，防止额度用完后刷到绑定的银行卡
        "monthly_cap": _num(g("MONTHLY_CAP_USD"), _num(g("MONTHLY_CREDIT_USD"), 200.0)),
        # 每天最多花多少（本机时间零点起算）：到了就停，第二天自动恢复。填 0 表示不限
        "daily_cap": 0.0 if re.fullmatch(r"\$?0+(\.0*)?|off|关|不限", (g("DAILY_CAP_USD") or "").strip().lower())
                     else _num(g("DAILY_CAP_USD"), 20.0),
    }


def read_spend_caps() -> dict:
    """只重新读 .env 里的三个花费上限（不动环境变量）。命令行版每句话前用：在图形界面里调低了上限，
    开着的命令行窗口以前一直按启动时的上限发（2026-12-03 /audit 审旧版时实测）"""
    vals = dotenv_values(ENV_FILE, interpolate=False) if ENV_FILE.exists() else {}
    return spend_caps(lambda k, d=None: vals.get(k) or d)


def _num(raw: str | None, default: float) -> float:
    """把 .env 里的数字读出来；手改写错了（比如“20刀”“200k”）就用默认值，不至于整个程序打不开。"""
    text = (raw or "").strip().lower().replace("$", "").replace(",", "")
    mult = 1000 if text.endswith("k") else 1
    try:
        val = float(text.rstrip("k")) * mult
        # 写成 inf、1e999 是“无穷大”：以前照收，每月上限就等于没有（2026-12-01 助手审自己旧代码时核对员发现）
        return val if 0 < val < float("inf") else default
    except ValueError:
        return default


def mask(key: str) -> str:
    return f"{key[:10]}…{key[-4:]}" if len(key) > 16 else _t("(太短)")


WORKSPACE_HELP = (
    _t("这个 key 没有绑定工作区（创建时 Scope 选了 Organization）。最简单的办法：在 Console 删掉它，"
    "重新创建一个，Scope 选 Default（默认工作区）。或者保留它，在图形界面的 设置 → 更多设置 里填工作区 ID（wrkspc_…），"
    "这个 ID 在 https://platform.claude.com/settings/workspaces 的 ID 列能看到。")
)


def is_workspace_error(text: str) -> bool:
    low = text.lower()
    return "workspace" in low and ("scoped" in low or "anthropic-workspace-id" in low or "not found" in low)


LIMITS_URL = "https://platform.claude.com/spending/spend-limits"      # 组织和工作区的消费上限（2026-12 起在这一页）


def spend_limit(text: str) -> tuple[str, float] | None:
    """是不是 Anthropic 那边的消费上限到了（不是本程序的每日 / 每月上限）：是就返回（一句短的说法，几时恢复；不知道是 0）。"""
    import datetime as dt
    low = (text or "").lower()
    if "usage limit" not in low and "spend limit" not in low and "enforced_spend_limit_reached" not in low:
        return None
    m = re.search(r"regain access on (\d{4}-\d{2}-\d{2})(?:\s+at\s+(\d{2}:\d{2}))?", text, re.IGNORECASE)
    tier = "monthly api usage threshold" in low or "enforced_spend_limit_reached" in low
    when = 0.0
    try:
        if m:
            when = dt.datetime.fromisoformat(f"{m.group(1)}T{m.group(2) or '00:00'}+00:00").timestamp()
        elif tier:                # 账户等级的上限：每月 1 号 00:00 UTC 重新算
            n = dt.datetime.now(dt.timezone.utc)
            when = dt.datetime(n.year + n.month // 12, n.month % 12 + 1, 1, tzinfo=dt.timezone.utc).timestamp()
    except ValueError:
        pass
    return (_t("到了这个账户等级的每月用量上限") if tier else _t("到了这个工作区在 Console 的消费上限")
            if "workspace" in low else _t("到了 Console 的 API 消费上限")), when


def clock_time(at: float) -> str:
    """时间点写成“12月1日 08:00”（各语言的日期写法在对照表里）"""
    import datetime as dt
    t = dt.datetime.fromtimestamp(at)
    return _t("{0}月{1}日 {2}", t.month, t.day, f"{t:%H:%M}")


def _local_time(utc_text: str) -> str:
    """“2026-12-01 at 00:00 UTC” → 换成你电脑的本地时间（“12月1日 08:00”）；看不懂就原样返回。"""
    import datetime as dt
    m = re.search(r"(\d{4}-\d{2}-\d{2})\D+(\d{1,2}:\d{2})\s*UTC", utc_text)
    if not m:
        return utc_text
    try:
        t = dt.datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}+00:00").astimezone()
        return _t("{0}月{1}日 {2}", t.month, t.day, f"{t:%H:%M}")      # 各语言的日期写法在对照表里（en：12/1 08:00）
    except ValueError:
        return utc_text


NO_NETWORK = _t("连不上 Anthropic 服务器（或者等太久没有回应）：检查一下网络，或者代理 / VPN 是不是开着、能不能用。")


def api_error_help(text: str, status: int | None = None) -> tuple[str, str | None] | None:
    """把 Claude 程序报的 API 错误翻译成大白话。返回（说明，建议的按钮：settings / new / None）；认不出就返回 None。
    这些原文是用假的本机服务器让 Claude 程序实际报出来的（tests/test_errors.py 里有原样的例子）。"""
    low = (text or "").lower()
    if status is None:
        # 有的出错只给了原文（“Error code: 429 - {...}”）：从里面取状态码，以前这一路 429、5xx 都认不出（2026-12-05 审查发现）
        m = re.search(r"error code:?\s*(\d{3})\b", low)
        status = int(m.group(1)) if m else None
    if "exceeded maximum buffer size" in low:
        return (_t("Agent 刚才拿回来的一段内容太大（比如一张很大的截图或图片），超过了程序能接收的上限，这一轮停下了。"
                "做到的部分都还在：点“继续目标”或者直接说“接着做”就行；尽量让它把大图存成文件再看。")), None
    if "credit balance" in low:
        return (_t("API 额度不足：本月额度可能用完了，或者 key 不属于绑定额度的那个组织。"
                "可以去 https://platform.claude.com/settings/billing 查看。")), None
    if is_workspace_error(text or ""):
        return WORKSPACE_HELP, "settings"
    limit = spend_limit(text or "")
    if limit:
        # 以前一律指到 settings/limits：工作区的上限不在那一页，2026-12-29 有人找了 11 分钟、同一句话发了 4 遍
        why, at = limit
        m = re.search(r"regain access on ([^.]+)", text, re.IGNORECASE)
        why += _t('，{0} 恢复', clock_time(at) if at else _local_time(m.group(1))) if at or m else ""
        if "monthly api usage threshold" in low or "enforced_spend_limit_reached" in low:
            return _t('{0}。想提高，去 https://platform.claude.com/spending/rate-limits 点“Request tier increase”申请。', why), None
        if "workspace" in low:
            return (_t('{0}。要接着用：打开 https://platform.claude.com/spending/spend-limits ，在“Workspace limits”下面选这个工作区，把“Monthly spend limit”调高。', why)), None
        return _t('{0}。要接着用：打开 https://platform.claude.com/spending/spend-limits ，把“Monthly spend limit”调高。', why), None
    if "organization has been disabled" in low or "organization is disabled" in low:
        return _t("你的 Anthropic 组织被停用了，API 暂时用不了。去 Console 看看有没有通知，或者联系 Anthropic 支持。"), None
    if status == 403 or "does not have permission" in low:
        return (_t("这个 key 没有权限做这件事（可能是用到的模型没开通，或者 key 属于别的组织）。"
                "可以在设置里换一个 key。")), "settings"
    if status == 401 or "invalid api key" in low or "authentication" in low or "x-api-key" in low:
        return _t("API key 无效或已经过期。在设置里换一个新的 key 就好。"), "settings"
    if "prompt is too long" in low or "too many tokens" in low:
        return _t("这个对话太长了，超过了模型一次能读的上限。发 /compact 压缩一下再继续，或者点“新对话”。"), "new"
    if status == 429 or "rate limit" in low or "rate_limit" in low:
        return _t("请求太频繁了（每分钟的用量到上限了），等一两分钟再试。"), None
    if status == 529 or "overloaded" in low:
        return (_t("Anthropic 服务器太忙（过载），自动重试了几次还是不行。过几分钟再发一次就好；"
                "着急的话可以先换成 Sonnet 试试。")), None
    if status == 502 and "connection error" in low:      # 本机转发（keyproxy）连不上时给的 502：是你这边的网络，不是他们的服务器
        return NO_NETWORK, None
    if (status or 0) >= 500 or "internal server error" in low:
        return _t('Anthropic 服务器暂时出了问题（{0}），一般过一会儿就好，稍后再发一次。', status or '5xx'), None
    if status == 404 or "not_found_error" in low:
        return (_t("找不到要用的模型或地址（404）：可能是模型名不对、这个 key 还用不了这个模型，或者代理地址不对。"
                "在设置里换个模型试试。")), "settings"
    if "certificate" in low or "ssl" in low:
        return (_t("连接 Anthropic 时证书校验没通过：多半是代理、杀毒软件或公司网络在中间拦截了。"
                "换个网络试试，或者检查代理设置。")), None
    if "proxy" in low:
        return _t("代理连不上：检查一下代理 / VPN 是不是开着、地址对不对。"), None
    if any(k in low for k in ("connection refused", "econnrefused", "connection error", "unable to connect",
                              "fetch failed", "enotfound", "etimedout", "network", "timed out", "timeout",
                              "getaddrinfo", "name resolution")):
        return NO_NETWORK, None
    return None


def is_transient(text: str, status: int | None = None) -> str:
    """这个错误是不是过一会儿就会好（断网、服务器繁忙）：是就返回一句短的说法，不是（key、额度、权限的问题）返回空。"""
    low = (text or "").lower()
    if status is None:
        m = re.search(r"(?:error code|api error):?\s*(\d{3})\b", low)
        status = int(m.group(1)) if m else None
    if any(k in low for k in ("credit balance", "usage limit", "spend limit", "certificate", "ssl", "maximum buffer size",
                              "prompt is too long", "not logged in")) or status in (400, 401, 403, 404, 413):
        return ""
    if status == 529 or "overloaded" in low:
        return _t("Anthropic 服务器繁忙")
    if status == 429 or "rate limit" in low or "rate_limit" in low:
        return _t("请求被限流")
    if ((status or 0) >= 500 or "internal server error" in low) and not (status == 502 and "connection error" in low):
        return _t("服务器出错（{0}）", status or "5xx")
    if status in (408, 502) or any(k in low for k in (
            "connection refused", "econnrefused", "econnreset", "connection error", "connection reset", "unable to connect",
            "fetch failed", "enotfound", "etimedout", "network", "timed out", "timeout", "getaddrinfo", "name resolution",
            "socket hang up", "connection closed", "proxy")):
        return _t("连不上 Anthropic 服务器")
    return ""


def api_client(s: dict):
    """直连 API 的客户端。key 没绑定工作区时，自动带上 .env 里的 WORKSPACE_ID。"""
    import anthropic

    headers = {"anthropic-workspace-id": s["workspace_id"]} if s.get("workspace_id") else None
    return anthropic.Anthropic(api_key=s["api_key"], default_headers=headers)


def require_api_key(settings: dict) -> None:
    """没有 key 就停下。绝不退回到 Claude 订阅登录，避免偷偷消耗 Ultra 额度。"""
    key = settings["api_key"]
    if not key:
        # 以前让你去改 .env、还指向 README 里讲别的事的“第 2 步”（2026-12-02 审查发现）：key 在图形界面的设置里填
        print(_t("\n[还没填 API key]"))
        print(_t("  1. 双击桌面上的“远航”（或者 gui.bat）"))
        print(_t("  2. 在弹出的设置窗口（或左下角“设置”）里粘贴你的 key（sk-ant- 开头），点“验证并保存”"))
        print(_t("  3. 再运行一次。详细步骤见 README.zh-CN.md“安装”的第 3、4 步。"))
        sys.exit(1)
    if not key.startswith("sk-ant-"):
        print(_t("\n[API key 格式不对] 应该以 sk-ant- 开头。请在图形界面左下角“设置”里重新粘贴一次（注意别多复制空格或引号）。"))
        sys.exit(1)
    for stray in ("ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"):
        if os.environ.get(stray):
            print(_t('\n[提醒] 系统里设置了 {0}，它可能抢在 API key 前面生效。', stray))
            print(_t("        请在 Windows 环境变量里删掉它，再运行。"))
            sys.exit(1)


# ---------------------------------------------------------------------------
# Agent SDK 选项
# ---------------------------------------------------------------------------

APPEND_PROMPT = """
## 本项目附加说明
- 用户是编程新手。用简体中文回答：先给结论，再给必要步骤；少用术语，必须用时顺手解释一句。
- 交付的文件放进 output/ 文件夹，并告诉用户文件名。
<<WS_LINE>>
- 运行命令前用一句大白话说明这条命令做什么，用户需要据此批准；运行命令时 description 参数也必须用中文写。
- 结论里的具体数字（造价、概率、要多少年、占几成）能算就写个小脚本按代码或数据算出来，别心算；没实测、只是推算的频率和“几乎不会发生”这类判断，写明是估算。
- 省 token 的做法（按量计费，读进上下文的每段内容在后面每一轮都要再算一次钱）：
  - 简单问题直接回答，不要为了显得认真而调用工具。
  - 要读的文件或代码超过两三个、或者得先摸清结构时：先派帮手 scout（子 agent；跟用户说起时叫“帮手”）去读，让它带回要点和具体位置（文件:行号）；你只精读结论要用到的那几段，并亲自核对这些行。帮手用的模型便宜得多，比你自己一段段读省钱。
  - 需要查多个网页时，交给帮手 researcher。
  - 目标明确、步骤清楚的执行类工作（写脚本、批量改文件、跑命令）可交给帮手 worker。
  - 读文件只读需要的部分；找东西优先用 Grep / Glob，不要整个目录逐个打开。
  - 改文件用 Edit 做局部修改，不要整份重写。
  - 多步骤的数据处理（批量读表格、统计、格式转换），写一个 Python 脚本一次跑完，只打印摘要，
    不要逐个文件反复调用工具。
- 需要打开网页、点按钮、填表、给网页截图时，用浏览器工具（mcp__browser__*，用 ToolSearch 加载）。
  - 改了网页或程序界面的布局：用 browser_resize 在常见窗口宽度（1024、1280、1366 左右；要支持手机的再看 390）各看一眼，确认原来的东西（日期、标题、按钮）没被挤掉、遮住或挤出屏幕，再算做完。
  - 截图、图片这类大内容存成文件再看（截图工具带 filename；在网页里执行脚本时只返回尺寸、文件名这类小结果），不要把整段 base64 读回来：又贵，太大还会让这一轮直接中断。
- 运行环境已经准备好，直接用，不要重复安装：
  - `python` 已装好 pandas、numpy、openpyxl、xlsxwriter、matplotlib、python-docx、python-pptx、pypdf、
    pdfplumber、reportlab、pillow、requests、beautifulsoup4、lxml、markdown、jinja2。缺别的库可以 pip install。
  - Node.js 已装好 docx 和 pptxgenjs（require 即可用）。
  - 写完代码可以直接用这些检查：`python -m ruff check`（查错）、`python -m pytest`、`tsc --noEmit`（类型检查）、`eslint`、`prettier --check`；
    还有 `rg`（搜文件内容）、`pandoc`（文档格式转换）。
  - 没有 soffice / LibreOffice 命令。需要把 Office 文件转 PDF、渲染成图片检查效果、或重算 Excel 公式时，
    用 dsoffice（路径用绝对路径）：`dsoffice convert --input 绝对路径.docx --output 绝对路径.pdf`、
    `dsoffice render --input 文件 --output-dir 文件夹 --pages 1`、`dsoffice recalculate --input a.xlsx --output b.xlsx`。
  - 只需要“读懂”Word / PPT / Excel / PDF 的内容时，先用 markitdown 转成 Markdown 再读（`python -m markitdown 文件 -o 文件.md`，或在脚本里 `from markitdown import MarkItDown`），比直接读原文件省很多 token。
  - 要生成或修改 Word / Excel / PPT / PDF、做网页、写长文档、做海报、统一配色时，先用对应的技能（Skill）。
- 你干活时用户正在用这台电脑，别让窗口挡着他：测试、截图要开程序（游戏、桌面软件）时，能不开窗口就不开（无界面模式）；非开不可就同时最多一两个，移到屏幕外面、别抢焦点，用完关掉。
  移出去以后实际确认一次：有的程序会把命令行里写的屏幕外位置拉回来，那就等窗口出来再移。用户说想看的，才开在屏幕上。
<<SNAP_LINE>>
- 做完后自己验证（运行、打开、检查结果）再汇报；没验证的要直说。
<<MEMORY_LINE>>
""".strip()
APPEND_PROMPT = (APPEND_PROMPT.replace(
    "<<WS_LINE>>\n",
    f"- 当前工作文件夹是用户自己选的：{WORKSPACE}。这里可能是用户正在做的项目：动手前先看清结构，不要乱建文件；"
    "新做的交付文件放进 output/ 子文件夹，除非用户指定了位置或是在改项目本身的文件。\n" if CUSTOM_WS else "").replace(
    "<<SNAP_LINE>>",
    "- 工作文件夹每轮都会自动存档（存在程序自己的地方，不碰用户的 git），可以撤销；但被 .gitignore 忽略的文件、依赖包、"
    "编译产物和数据库不在存档里，删除或覆盖这类文件前先跟用户确认；不要动 .git 文件夹。"
    if SNAPSHOTS_ON else
    "- 这个工作文件夹太大，没有开自动存档，改错了不能一键撤销：删除、覆盖文件前先跟用户确认；不要动 .git 文件夹。").replace(
    "<<MEMORY_LINE>>",
    "- 用户说“记住……”“以后都……”时，把它写进“我的偏好”文件"
    + (f" {MEMORY_FILE}" if CUSTOM_WS else "（工作文件夹里的 CLAUDE.md）")
    + "（一行一条，越短越好）。只跟当前项目有关的，写进当前工作文件夹的 CLAUDE.md。"))


# ---------------------------------------------------------------------------
# 命令规则（借鉴 Codex 的 rules）：明显安全的只读命令直接放行，明显危险的直接拦下，其余先问你
# ---------------------------------------------------------------------------

SAFE_COMMANDS = {
    "ls", "dir", "pwd", "cd", "cat", "type", "head", "tail", "wc", "echo", "where", "which", "whoami",
    "date", "tree", "grep", "rg", "findstr", "dsoffice",
    "get-childitem", "gci", "get-content", "gc", "get-location", "gl", "get-item", "test-path",
    "select-string", "measure-object", "get-date", "resolve-path", "get-command", "get-filehash",
    "format-list", "format-table", "select-object", "where-object", "sort-object", "out-string",
    "write-output", "write-host", "set-location",
}
SAFE_SUBCOMMANDS = {
    "git": {"status", "log", "diff", "show"},
    "pip": {"list", "show", "freeze"},
    "npm": {"list", "ls", "view"},
}
VERSION_PROGRAMS = {"python", "python3", "py", "node", "npm", "npx", "pip", "pip3", "git", "dsoffice"}
VERSION_FLAGS = {"--version", "-v", "-V", "version"}
DELETE_VERBS = {"rm", "rmdir", "rd", "del", "erase", "remove-item", "ri"}
# 套在删除命令前面、不改变它干什么的词（command rm -rf ~ 照样是删用户文件夹）
DELETE_WRAPPERS = {"command", "builtin", "exec", "env", "time", "nohup", "nice", "sudo", "xargs", "cmd", "/bin/env",
                   "/usr/bin/env"}

FORBIDDEN = [
    # format 只拦“格式化磁盘”（format C:），不拦 PowerShell 的 Format-Table / Format-List 和 git log --format
    (r"(?<![-\w])format(\.com)?\s+[a-z]:|\b(format-volume|clear-disk|initialize-disk|diskpart|bcdedit|vssadmin"
     r"|cipher\s+/w|takeown|(stop|restart)-computer)\b"
     # shutdown 只拦“当命令用、带参数”的（shutdown /s、['shutdown', '/s']、& shutdown $x）：以前这个词出现就拦，
     # Agent 改游戏代码里一个叫 shutdown() 的函数，整条命令被当成“关机”拦下（2026-12-28 真实任务里碰到）
     r"|\bshutdown(\.exe)?[\s,\[(@]+[-/]+\w|(^|[;&|\n({]\s*)shutdown(\.exe)?\s+[$%@]", _t("磁盘、系统或开关机相关的危险操作")),
    (r"\breg(\.exe)?\s+(add|delete|import)\b|\bset-itemproperty\b[^\n]*hk(lm|cu):", _t("修改注册表")),
    (r"\bschtasks\b[^\n]*/create|\bregister-scheduledtask\b", _t("创建开机或定时任务")),
    (r"\bset-executionpolicy\b|\bsetx\b", _t("修改系统设置或永久环境变量")),
    (r"(curl|wget|iwr|invoke-webrequest|irm|invoke-restmethod)\b[^|\n]*\|\s*(sh|bash|iex|invoke-expression|"
     r"powershell|pwsh|python|cmd)\b", _t("下载网上的脚本并直接运行")),
    # .env.local、.env.bak 这些副本也算（以前只认 .env 本身，cat .env.local 直接放行，2026-12-03 /audit 实测）；
    # 示例配置 .env.example 这类不放密钥，照样能看
    (r"(^|[\s\\/'\"=(,:])\.env(?![\w])(?!\.(example|sample|template|dist)\b)", _t("读取或修改 .env（里面存着你的 API key）")),
    # .claude-private（口令、窗口配置）以前不在这里：沙盒关着时经目录联接就能 cat 到口令文件（2026-12-13 定时审查发现）
    (r"anthropic_api_key|sk-ant|key_helper|\.claude-home\b|\.claude-private\b|gui-token\b|gui-server\.json", _t("读取 API key 或 Agent 自己的配置和对话记录")),
    # Agent 自己的权限设置：改了就能给自己开权限、加开机自动运行的钩子（cd .claude && cat > settings.json 这种分开写的也算）
    (r"\.claude[\\/]+settings[\w.-]*\.json|\.mcp\.json|\.claude\b[^\n]*\bsettings[\w.-]*\.json"
     r"|\bsettings[\w.-]*\.json[^\n]*\.claude\b|\.claude[\\/]+agents\b", _t("修改 Agent 自己的权限设置")),
    # 自动存档用的 .git：删了就没法撤销；钩子、fsmonitor 会被程序自己存档时的 git 命令执行
    (r"\b(rm|rmdir|rd|del|erase|remove-item|ri|mv|move|move-item)\b[^\n]*(^|[\s'\"\\/])\.git([\\/\s'\"]|$)"
     r"|\.git[\\/]+(hooks|config)\b|\bgit\s+config\b[^\n]*core\.(hookspath|fsmonitor)", _t("改动自动存档用的 .git")),
    # 工作文件夹的上一层就是程序自己的文件夹：不许碰里面的程序、日志、环境，也不许用通配符去里面找东西。
    # README.md 不在这里：你自己的项目里 ../README.md 就是你项目的说明，以前一改就被拦（2026-12-31 实际遇到）；
    # 用默认文件夹时它真的指到程序的 README，下面算真实位置那一步照样拦
    (r"\.\.[\\/]+(app|cli|dev|logs|batch|\.venv|\.venv-tools|\.tools-node|setup\.bat|gui\.bat|chat\.bat)\b",
     _t("修改或读取程序自己的文件")),
    (r"(^|[\s'\"=(,])\.\.[\\/]*\*|\.\.[\\/]+\.[^\\/\s]*[*?]", _t("用通配符在程序自己的文件夹里找东西")),
    # Agent 的命令行里有 CLAUDE_CONFIG_DIR（指向程序的配置文件夹），顺着它就能找到 .env
    (r"claude_config_dir", _t("读取 Agent 自己的配置")),
    # 图形界面的本机端口：拿到页面口令就能自己批准自己的操作、改花费上限
    # （端口号单独出现也算，curl 的 127.0.0.1:[18765-18765] 这种网址通配写法以前能绕过；本机地址后面跟通配符的也拦）
    (rf"(127\.0\.0\.1|localhost|\[::1\]|0\.0\.0\.0):{GUI_PORT}\b|(?<!\d){GUI_PORT}(?!\d)"
     r"|(127\.0\.0\.1|localhost|\[::1\]|0\.0\.0\.0):[\[{]", _t("访问远航自己的控制台")),
    # 存密码、密钥的地方；以及你电脑上 Claude Code 自己的登录信息（~/.claude）
    (r"[\\/]\.(ssh|aws|gnupg|azure|kube|docker|cargo)([\\/]|\b)|\.git-credentials|(^|[\s\\/'\"])[._]netrc\b"
     r"|\.npmrc\b|\.pypirc\b|\.credentials\.json|[\\/]gcloud([\\/]|\b)|[\\/]\.config[\\/]gh\b"
     r"|(users[\\/][^\\/\s'\"]+|~|\$home|\$env:userprofile|%userprofile%)[\\/]\.claude([\\/]|\.json|\b)",
     _t("读取存密码、密钥的地方")),
    # 另起一个 Claude 程序（比如 skill-creator 技能里的评测脚本会调用 claude -p）：它不受本程序的花费上限和安全规则管
    (r"(^|[\s;&|(])claude(\.exe)?\s+(-p|--print|-c|--continue|-r|--resume)\b"
     r"|skill-creator[\\/]+scripts[\\/]+(run_eval|run_loop|improve_description)\.py",
     _t("另起一个 Claude 程序（不受本程序的花费上限和安全规则保护）")),
    # 先 cd .. 再删，或者删的路径里带 ..：删的是工作文件夹外面的东西
    (r"\b(rm|rmdir|rd|del|erase|remove-item|ri)\b[^\n]*\.\.[\\/]|\bcd\s+\.\.[^\n]*\b(rm|rmdir|rd|del|erase|remove-item|ri)\b",
     _t("删除工作文件夹外面的东西")),
    # 技能、自定义命令文件：技能文件头里的 hooks、正文里的 ! 命令在加载时直接运行，不经过本程序的安全检查（官方文档写明），
    # 调用技能又免审批。以前 Agent 能用命令往 .claude/skills 里写一个，再调用它绕开全部检查（2026-12-02 审查发现）。
    # 只拦“往里写、删、搬进去”；读技能、运行技能自带的脚本照常。新建或改技能用写文件工具（内容会先检查）
    (r">\s*['\"]?\S*\.claude[\\/]+(skills|commands)\b|\btee\b[^|;&\n]*\.claude[\\/]+(skills|commands)\b"
     r"|\b(cp|mv|ln|install|rsync|xcopy|robocopy|copy-item|move-item)\b[^|;&\n]*\.claude[\\/]+(skills|commands)\b[^\s|;&]*\s*($|[|;&\n])"
     r"|\b(mkdir|md|touch|rm|rmdir|rd|del|new-item|set-content|out-file|add-content|unzip|expand-archive|tar|curl|wget)\b"
     r"[^|;&\n]*\.claude[\\/]+(skills|commands)\b|\bgit\s+clone\b[^|;&\n]*\.claude[\\/]+(skills|commands)\b"
     r"|\b(sed|perl)\s+(-\w+\s+)*-i[^|;&\n]*\.claude[\\/]+(skills|commands)\b"
     r"|open\(\s*['\"][^'\"]*\.claude[\\/]+(skills|commands)[^'\"]*['\"]\s*,\s*['\"][wax]",
     _t("用命令改技能或自定义命令文件（技能里的命令和钩子不经过安全检查）；要新建或改技能，请用写文件工具")),
]


def _ansi_c(body: str) -> str:
    """bash 的 $'...' 写法：里面的 \\n、\\x2e、\\056 这些转义换成真正的字"""
    import codecs
    try:
        return codecs.decode(body.encode("latin-1", "backslashreplace"), "unicode_escape")
    except (UnicodeDecodeError, ValueError):
        return body.replace("\\", "")


def _bash_unquote(cmd: str) -> tuple[str, bool]:
    """照 Git Bash 的规矩去掉引号和转义，返回（bash 实际看到的文字, 引号外面有没有用转义）。
    在 bash 里 .\\. 就是 ..，.e\\nv 就是 .env，$'n' 就是 n。以前检查只看字面：cat .\\./.e\\nv 被当成“只读命令”
    直接放行、真能读到 key；cd .cla\\ude 再写 setting\\s.json、rm -rf .\\./app 都认不出（2026-12-02 审查实测）"""
    out, i, n, escaped = [], 0, len(cmd), False
    while i < n:
        c = cmd[i]
        if c == "\\":
            if i + 1 < n and cmd[i + 1] != "\n":
                out.append(cmd[i + 1])
            escaped = True
            i += 2
        elif c == "'":
            j = cmd.find("'", i + 1)
            j = n if j < 0 else j
            out.append(cmd[i + 1:j])
            i = j + 1
        elif c == "$" and cmd[i + 1:i + 2] == "'":
            j = i + 2
            while j < n and cmd[j] != "'":
                j += 2 if cmd[j] == "\\" else 1
            out.append(_ansi_c(cmd[i + 2:min(j, n)]))
            escaped = True
            i = j + 1
        elif c == '"' or (c == "$" and cmd[i + 1:i + 2] == '"'):
            j = i + (2 if c == "$" else 1)
            while j < n and cmd[j] != '"':
                if cmd[j] == "\\" and j + 1 < n and cmd[j + 1] in '$`"\\\n':
                    if cmd[j + 1] != "\n":
                        out.append(cmd[j + 1])
                    j += 2
                else:
                    out.append(cmd[j])
                    j += 1
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out), escaped


def _calc(expr: str) -> str:
    """$((18000+765)) 这种算式算出结果（只认数字、括号和加减乘除）"""
    # 十六进制 0x…、16#… 这种写法先换成十进制：以前 $((0x…)) 算不出来，拼出的界面端口查不到（2026-12-13 定时审查发现）
    def based(m):
        try:
            return str(int(m.group(2), int(m.group(1))))
        except ValueError:
            return m.group(0)
    expr = re.sub(r"(?<![\w#])0[xX]([0-9a-fA-F]+)", lambda m: str(int(m.group(1), 16)), expr)
    expr = re.sub(r"(?<![\w#])(\d{1,2})#([0-9a-zA-Z]+)", based, expr)
    if "**" in expr or not re.fullmatch(r"[\d\s+\-*/%()]+", expr):
        return expr
    try:
        return str(int(eval(expr.replace("/", "//"), {"__builtins__": {}})))  # noqa: S307  只有数字和运算符
    except Exception:  # noqa: BLE001
        return expr


def _shell_forms(cmd: str) -> tuple[list[str], bool]:
    """命令在 Git Bash 里实际会变成的样子（花括号展开时有几种），以及引号外面有没有用转义。
    只用来多查几遍禁止的写法：查出来就拦，查不出来照旧按原文判断。没有 Git Bash 时命令在 PowerShell 里跑，反斜杠是路径分隔符，不用"""
    if not GIT_BASH:
        return [], False
    text, escaped = _bash_unquote(cmd)
    for _ in range(3):
        subs = dict(re.findall(r"(?:^|[\s;&|(])([A-Za-z_]\w*)=([^\s;&|()]*)", text))     # 简单变量：f=.e; cat ../${f}nv
        new = re.sub(r"\$\{([A-Za-z_]\w*)\}|\$([A-Za-z_]\w*)",
                     lambda m: subs.get(m.group(1) or m.group(2), m.group(0)), text)
        new = re.sub(r"\$\(\(([^()]*(?:\([^()]*\)[^()]*)*)\)\)", lambda m: _calc(m.group(1)), new)   # $((18000+765))
        new = re.sub(r"\$\[([^\[\]]*)\]", lambda m: _calc(m.group(1)), new)   # $[18000+765]：bash 的旧写法，同上
        if new == text:
            break
        text = new
    forms = [text]
    m = re.search(r"\{([^{}\s]*,[^{}\s]*)\}", text)        # 花括号展开：cat ../{.env,x} 就是 cat ../.env ../x
    if m:
        forms += [text[:m.start()] + alt + text[m.end():] for alt in m.group(1).split(",")[:16]]
    return forms, escaped


def _dangerous_delete_target(token: str) -> bool:
    """删除命令的目标是不是磁盘根目录、用户目录、系统目录，或者工作文件夹外面（.. 开头）。"""
    t = token.strip().strip("'\"").replace("/", "\\").lower()
    if not t or t.startswith("-") or re.fullmatch(r"/[a-z?]+", token.strip()):
        return False   # 参数，比如 -Recurse、/s、/q
    t = t.rstrip("\\*")
    # ${HOME}、$USERPROFILE、/c/Users 这些写法换成认得的样子再判断（2026-12-13 定时审查发现）
    t = re.sub(r"^\$\{(home|userprofile)\}|^\$userprofile\b", "$home", t)
    t = re.sub(r"^\\([a-z])(?=\\|$)", r"\1:", t)
    if t in ("", "~", "$home", "$env:userprofile", "%userprofile%", "$env:systemroot", "%systemroot%"):
        return True
    if t.startswith(".."):
        return True    # 工作文件夹外面：程序自己的文件、你的其他文件
    if re.fullmatch(r"[a-z]:", t) or re.fullmatch(r"[a-z]:\\(windows|users|program files.*|programdata)(\\[^\\]*)?", t):
        return True
    if re.fullmatch(r"(~|\$home|\$env:userprofile|%userprofile%)(\\[^\\]*)?", t):
        return True    # 用户目录本身，或者“文档”“桌面”这一层
    return False


def command_policy(command: str, shell: str = "bash") -> tuple[str, str]:
    """返回 ("allow" | "ask" | "forbid", 原因)。

    - forbid：不管审批模式是什么都拦下（钩子里执行）；
    - allow：只有“简单、只读、只在工作文件夹里”的命令才自动放行；
    - ask：其余都弹卡片问你。
    """
    cmd = (command or "").strip()
    low = cmd.lower()
    # 再看一遍去掉引号、反引号、^ 之后的样子：.e''nv、"$X/../.e"nv 这类拆开写的，拼回去就是 .env
    joined = re.sub(r"['\"`^]", "", low)
    # 还有它在 Git Bash 里实际的样子：转义、$'..'、简单变量、算式、花括号展开都还原（.\./.e\nv 就是 ../.env）
    forms, escaped = _shell_forms(cmd) if shell == "bash" else ([], False)   # PowerShell 里反斜杠是路径分隔符，不按 bash 还原
    texts = [low, joined, *(f.lower() for f in forms)]
    for pattern, reason in FORBIDDEN:
        if any(re.search(pattern, t, re.IGNORECASE) for t in texts):
            return "forbid", reason
    if any(_port_hit(t) for t in (cmd, *forms)):
        return "forbid", _t("访问远航自己的控制台")
    walks = [_cd_walk(t) for t in (cmd, *forms)]
    where = "forbid" if "forbid" in walks else "outside" if "outside" in walks else ""
    if where == "forbid":
        return "forbid", _t("进到程序自己的文件夹或存密码、密钥的文件夹里去读写")
    # 程序文件夹换个写法（绝对路径、/c/…、短文件名、通配符代替几个字）、密钥文件名用通配符拼：以前只认 ../ 开头的写法
    for text in (cmd, re.sub(r"['\"`^]", "", cmd), *forms):
        for tok in _path_tokens(text):
            if _points_into_root(tok):
                return "forbid", _t("读写程序自己的文件夹（里面有你的 API key、对话记录和程序代码）")
            if _wildcard_secret(tok):
                return "forbid", _t("用通配符去找 API key、口令这类文件")
            if re.search(r"(^|[\\/])\.\.([\\/]|$)", tok) and not Path(_expand(tok)).is_absolute():
                # 带 .. 的相对路径也算出真实位置：默认工作文件夹的上一层就是程序文件夹，grep -r KEY .. 以前只“先问”，
                # 全部放行档下会直接在程序文件夹里搜到 key（2026-12-02 审查发现）
                try:
                    if protected_reason((WORKSPACE / _expand(tok)).resolve()):
                        return "forbid", _t("读写程序自己的文件夹（里面有你的 API key、对话记录和程序代码）")
                except OSError:
                    pass
    parts = [p for p in re.split(r"&&|\|\||;|\||&|\n", cmd) if p.strip()]
    if where == "outside":
        return "ask", ""        # 先 cd 到工作文件夹外面再干活：不自动放行（以前 cd 回用户文件夹再 cat .aws/credentials 会直接放行）
    for text in (cmd, *forms):
        for part in (p for p in re.split(r"&&|\|\||;|\||&|\n", text) if p.strip()):
            # 前面套一层的也拆开看：command rm、env rm、time rm、nohup rm、( rm …、/bin/rm（2026-12-13 定时审查发现，
            # 以前只看第一个词，这些写法在全部放行档下直接删掉了用户文件夹）
            words, wrapped = part.strip().lstrip("( ").split(), False
            while words:
                w = words[0].lower().strip("'\"")
                if w.removesuffix(".exe") in DELETE_WRAPPERS:
                    wrapped = True
                elif not (wrapped and re.fullmatch(r"-\S+|/[ck]", w) or re.fullmatch(r"[a-z_]\w*=\S*", w)):
                    break
                words = words[1:]
            if not words:
                continue
            verb = re.split(r"[\\/]", words[0].lower().strip("'\""))[-1].removesuffix(".exe")
            if verb in DELETE_VERBS and any(_dangerous_delete_target(w) for w in words[1:]):
                return "forbid", _t("删除整个磁盘、用户目录、系统目录，或者工作文件夹外面的东西")
    if escaped:
        return "ask", ""        # 引号外面用了转义（bash 会把它还原成别的字）：不自动放行
    # 下面这些写法可能藏着别的命令、变量或工作文件夹外的路径：不自动放行
    # （/c/Users/… 这种 Git Bash 写法的绝对路径也算：以前被当成工作文件夹里的相对路径，cat /c/Users/你/.ssh/… 会直接放行）
    if not cmd or re.search(r"[<>$`(){}@%*?]|(?<!&)&(?!&)|\.\.|--output|(^|\s)-o(\s|$)|(^|\s|['\"])[a-z]:[\\/]|(^|\s)~"
                            # //主机/共享 也是网络共享：以前只认 \\主机，cat //主机/x 直接放行，Windows 会把登录凭据（NTLM）发过去
                            # （2026-12-13 定时审查发现）
                            r"|(^|[\s'\"=])/[\w.-]+/|(^|[\s'\"=])\\\\|(^|[\s'\"=])//", low) \
            or re.search(r"\b(invoke-expression|iex|start-process)\b", low):
        return "ask", ""
    for part in parts:
        words = part.strip().split()
        head = words[0].lower().removesuffix(".exe")
        if head == "rg" and any(w.lower().startswith(("--pre", "--search-zip", "--hostname-bin", "--hyperlink-format"))
                                or w == "-z" for w in words[1:]):
            # rg --pre 会对每个搜到的文件运行一个程序；--hostname-bin 也会运行一个程序（2026-12-03 /audit 对照现版实测），不算只读
            return "ask", ""
        if head in SAFE_COMMANDS:
            continue
        if head in SAFE_SUBCOMMANDS and len(words) > 1 and words[1].lower() in SAFE_SUBCOMMANDS[head]:
            continue
        if len(words) == 2 and head in VERSION_PROGRAMS and words[1] in VERSION_FLAGS:
            continue
        return "ask", ""
    return "allow", _t("只读命令")


def _resolve(raw: str) -> Path:
    p = Path(raw)
    p = p if p.is_absolute() else WORKSPACE / p
    if odd_path(str(p)):
        # \\主机\共享 这类：不去解析（解析会先连那台机器，连不上要卡 20 多秒，整个后台跟着不响应，还可能把 Windows 登录凭据发过去；
        # 2026-12-03 /audit 审旧版、对照现版实测 `cd //主机/共享` 在弹卡片之前就卡 21 秒）。留着原样，后面的检查一律拦下
        return p
    try:
        return p.resolve()
    except OSError:
        return p


def _expand(raw: str) -> str:
    """照 Claude 程序展开路径的规矩先展开：去掉首尾空白，~ / $HOME / %USERPROFILE% 换成用户文件夹，
    Git Bash 的 /c/… 换成 C:\\…。以前 Grep 的 path 写成 `~/…`、`/c/…`、前面带个空格，
    检查当成工作文件夹里的相对路径放行了，Claude 程序却照展开后的真实路径去搜（审查时实测能搜出 .env 里的 key）。"""
    s = str(raw).strip()
    m = re.match(r"^(~|\$home|\$\{home\}|\$env:userprofile|%userprofile%)(?=[\\/]|$)", s, re.IGNORECASE)
    if m:
        s = str(Path.home()) + s[m.end():]
    m = re.match(r"^[/\\]([a-zA-Z])(?=[\\/]|$)", s)
    if m:
        s = m.group(1).upper() + ":" + (s[2:] or "\\")
    return s


def _candidates(raw: str) -> list[Path]:
    """这个路径可能指向的地方：原样理解的、按 Claude 程序展开后的。检查时只要有一个碰到受保护的地方就拦下。"""
    out = [_resolve(raw)]
    ex = _expand(raw)
    if ex != raw:
        out.append(_resolve(ex))
    return out


def _short_path(p: Path) -> str:
    """Windows 的 8.3 短文件名写法（C:\\Users\\ABCDEF~1\\…），命令里用它也能指到程序文件夹"""
    if os.name != "nt":
        return str(p)
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(p), buf, 1024)
        return buf.value if 0 < n < 1024 else str(p)
    except (OSError, AttributeError):
        return str(p)


def _root_parts() -> list[set[str]]:
    """程序文件夹路径的每一段：长名字和短名字都算（小写）"""
    long_p = [x for x in re.split(r"[\\/]+", str(ROOT.resolve())) if x]
    short_p = [x for x in re.split(r"[\\/]+", _short_path(ROOT.resolve())) if x]
    if len(short_p) != len(long_p):
        short_p = long_p
    return [{a.lower(), b.lower()} for a, b in zip(long_p, short_p)]


ROOT_PARTS = _root_parts()
# 命令里拿通配符拼出来的密钥文件名（.e?v、key_h*.py、.claude-h*、gui-t*）：开头至少两个字照抄、其余用通配符的，都算
SECRET_NAMES = (".env", ".claude-home", ".claude-private", "key_helper.py", "gui-token", "gui-server.json")


def _path_tokens(cmd: str) -> list[str]:
    toks = re.findall(r'"[^"]*"|\'[^\']*\'|[^\s;&|<>()]+', cmd)
    return [re.sub(r"^-{0,2}[\w-]+[=:](?=[^\\/])", "", t.strip("'\"")) for t in toks]   # --path=C:/…、-Path:C:\…


def _points_into_root(tok: str) -> bool:
    """这一段是不是指向程序自己的文件夹（绝对路径、/c/ 写法、短文件名、用 ? * 代替其中几个字都算），workspace 子文件夹除外"""
    parts = [x for x in re.split(r"[\\/]+", _expand(tok)) if x]
    n = len(ROOT_PARTS)
    if len(parts) < n or not re.fullmatch(r"[a-zA-Z]:", parts[0]):
        return False
    import fnmatch
    if not all(any(fnmatch.fnmatchcase(alt, parts[i].lower()) for alt in ROOT_PARTS[i]) for i in range(n)):
        return False
    return not (len(parts) > n and parts[n].lower() == "workspace")


SECRET_REL = re.compile(r"^\.?(aws|ssh|gnupg|azure|kube|docker|cargo|claude(\.json)?|config[\\/]+(gh|gcloud)|git-credentials"
                        r"|netrc|npmrc|pypirc|credentials\.json)(?![\w-])", re.IGNORECASE)


def _cd_walk(cmd: str) -> str:
    """跟着命令里的 cd 走一遍，看后面的命令在哪个文件夹里跑：
    - 进了程序自己的文件夹（工作文件夹除外）、存密钥的文件夹，或者在工作文件夹外面又用相对路径碰 .aws、.ssh、.claude.json 这类：forbid
    - 到了工作文件夹外面别的地方："outside"（不自动放行）；一直在工作文件夹里：""
    以前只看命令文字：单独一个 cd 回到用户文件夹再 cat .aws/credentials、一层层 cd 进程序文件夹再 grep -r _KEY= .，
    都被当成“只读命令”直接放行（2026-11-30 助手审自己旧代码时实测找到）"""
    ws, home, root = WORKSPACE.resolve(), Path.home().resolve(), ROOT.resolve()
    homes = {HOME_WS.resolve(), ws}
    cwd: Path | None = ws
    outside = False
    for part in re.split(r"&&|\|\||;|\||\n", cmd):
        words = part.strip().split(maxsplit=1)
        if words and words[0].lower().strip("'\"") in ("cd", "pushd", "chdir", "set-location", "sl"):
            arg = (words[1] if len(words) > 1 else "").strip().strip("'\"")
            arg = re.sub(r"^-(path|literalpath)\s+", "", arg, flags=re.IGNORECASE).strip("'\"")
            if not arg or arg == "~":
                cwd = home
            elif arg in ("/", "\\", "-"):
                cwd = None                      # Git Bash 的根、上一个文件夹：说不清在哪
            elif cwd is None and re.fullmatch(r"[a-zA-Z]", arg):
                cwd = Path(arg.upper() + ":\\")     # cd / 之后 cd c 就是 C 盘
            else:
                ex = _expand(arg)
                if Path(ex).is_absolute():
                    cwd = _resolve(ex)
                elif cwd is not None:
                    try:
                        cwd = (cwd / ex).resolve()
                    except OSError:
                        cwd = None
        if cwd is None:
            outside = True
            continue
        in_ws = any(cwd == h or h in cwd.parents for h in homes)
        if not in_ws:
            outside = True
            if (cwd == root or root in cwd.parents) or protected_reason(cwd):
                return "forbid"
            for tok in _path_tokens(part):
                if SECRET_REL.match(tok.lstrip("./\\")) and not Path(_expand(tok)).is_absolute():
                    return "forbid"
    return "outside" if outside else ""


def _wildcard_secret(tok: str) -> bool:
    import fnmatch
    for comp in re.split(r"[\\/]+", tok.lower()):
        if not re.search(r"[*?\[]", comp):
            continue
        lit = re.split(r"[*?\[]", comp, maxsplit=1)[0]
        if len(lit) >= 2 and any(n.startswith(lit) and fnmatch.fnmatchcase(n, comp) for n in SECRET_NAMES):
            return True
    return False


USER_CLAUDE = Path.home() / ".claude"          # 你电脑上 Claude Code 自己的设置和登录信息：本程序承诺不碰
USER_SECRET_DIRS = [USER_CLAUDE, Path.home() / ".config" / "gh", Path.home() / ".config" / "gcloud"]
# Agent 写进文件的代码里出现这些，多半是想去读程序自己的密钥、配置或控制台：不让写（防网页里藏的指令教它写个小程序绕过检查）
SECRET_REF = re.compile(
    r"\.\.[\\/]+\.env\b|claude-home|key_helper|claude_config_dir|"
    rf"(127\.0\.0\.1|localhost|\[::1\]):{GUI_PORT}\b|"
    # 程序文件夹的绝对路径（但默认工作文件夹 workspace 在它里面，写那里的路径是正常的）
    + re.escape(str(ROOT)).replace(r"\\", r"[\\/]+") + r"(?![\\/]+workspace\b)",
    re.IGNORECASE)


def protected_reason(p: Path) -> str | None:
    """这个路径能不能给 Agent 读写。返回不能的原因，能则返回 None。"""
    if odd_path(str(p)):
        return _t("不支持 \\\\?\\ 和网络共享这类特殊路径写法（安全检查认不清它指向哪里），请用普通路径。")
    if any(p == d or d in p.parents for d in USER_SECRET_DIRS) or (p.parent == Path.home() and p.name.lower() == ".claude.json"):
        return _t("这里是你电脑上其他程序（Claude Code、GitHub、Google Cloud）的登录信息，Agent 不能读写。")
    root, ws, home = ROOT.resolve(), WORKSPACE.resolve(), HOME_WS.resolve()
    in_ws = p == ws or ws in p.parents
    in_home = p == home or home in p.parents    # 默认文件夹（偏好、技能）不管选了哪个文件夹都能用
    plans = (CLAUDE_HOME / "plans").resolve()
    if p == plans or plans in p.parents:
        return None    # /plan 方案模式把方案草稿写在这里（只有方案文字，没有密钥）
    if (p == root or root in p.parents) and not (in_ws or in_home):
        return _t("这是程序自己的文件夹（里面有用户的 API key、对话记录和程序代码），Agent 不能读写。")
    if p.name.lower().startswith(".env"):
        return _t(".env 文件可能存着密钥，Agent 不能读写。")
    if any(part.lower() in SENSITIVE_PARTS for part in p.parts):
        return _t("这里存着密码或密钥，Agent 不能读写。")
    return None


def saved_output(p: Path, sid: str) -> bool:
    """命令输出太长（超过 BASH_MAX_OUTPUT_LENGTH）时，Claude 程序把全文存进 .claude-home/projects/<文件夹>/<对话>/tool-results/，
    只给模型看开头，让它自己去读那个文件。以前这里也算“程序自己的文件夹”，一读就被拦：2026-12-27 起的真实任务里
    存了 38 次、去读 9 次、9 次全被拦，只能把命令重跑一遍。现在放行读和搜，只限这个对话自己的那个文件夹（p 是解析过链接的真实路径）。"""
    try:
        parts = p.relative_to((CLAUDE_HOME / "projects").resolve()).parts
    except (ValueError, OSError):
        return False
    return len(parts) >= 3 and bool(sid) and parts[1].lower() == sid.lower() and parts[2] == "tool-results"


def _deny(reason: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


async def guard_paths(input_data, tool_use_id, context):
    """PreToolUse 钩子（主 agent 和帮手都会经过，不管审批模式是什么）：
    - 命令先过一遍安全规则，危险的直接拦下；
    - 读、写、搜索都不能碰程序自己的文件夹（.env、对话记录）和存密钥的系统文件夹；
    - 不能改自动存档用的 .git。"""
    name = input_data.get("tool_name") or ""
    ti = input_data.get("tool_input") or {}
    sid = str(input_data.get("session_id") or "")
    if name in ("Bash", "PowerShell"):
        verdict, reason = command_policy(ti.get("command", ""), shell="powershell" if name == "PowerShell" else "bash")
        if verdict == "forbid" and re.search(r"[\\/]tool-results\b", str(ti.get("command") or "")):
            return _deny(_t("存下来的命令输出在程序自己的文件夹里，用命令读不到。请用 Read 工具打开那个文件（可以用 offset、limit 一段一段看），或者用 Grep 工具在里面搜，不用重跑命令。"))
        if verdict == "forbid":
            return _deny(_t('这条命令被安全规则拦下（{0}）。请换一种更安全的做法；确实需要的话，先向用户解释并请用户自己操作。', reason))
        return {}
    if name in ("WebFetch", "mcp__browser__browser_navigate", "mcp__browser__browser_tabs"):
        url = str(ti.get("url") or "")
        if re.search(rf"(127\.0\.0\.1|localhost|\[::1\]|0\.0\.0\.0):{GUI_PORT}\b", url, re.IGNORECASE) or _port_hit(url):
            return _deny(_t("不能打开远航自己的控制页面。"))
        if re.match(r"\s*(view-source:)?file:", url, re.IGNORECASE):
            # 本机文件网址不经过路径检查（file:///…/程序文件夹/.env 以前钩子直接放行，只是浏览器工具自己默认不开）
            return _deny(_t("不能用网址打开本机文件，请用读文件工具（会先检查路径）。"))
        return {}
    if name in ("Grep", "Glob"):
        raw_scope = str(ti.get("path") or "")
        if raw_scope and (odd_path(raw_scope) or odd_path(_expand(raw_scope))):
            return _deny(_t("不支持这种路径写法，请用普通路径。"))
        scopes = _candidates(raw_scope) if raw_scope else [WORKSPACE.resolve()]
        if name == "Glob":
            # 文件名规则本身写成绝对路径（或带 ..）时，Claude 程序按它定搜索范围，path 不起作用：把规则里通配符前面那段也当搜索范围查
            pat = _expand(str(ti.get("pattern") or ""))
            head = re.split(r"[*?\[{]", pat, maxsplit=1)[0]
            base = re.sub(r"[^\\/]*$", "", head)
            if base:
                for sc in list(scopes):
                    scopes.append(_resolve(str(sc / base) if not Path(base).is_absolute() else base))
        pattern = f"{ti.get('pattern') or ''} {ti.get('glob') or ''}"     # 搜索内容和文件名过滤都要看
        if re.search(r"\.e\*|\.env|claude-home|sk-ant|anthropic_api_key", pattern, re.IGNORECASE):
            return _deny(_t("不能搜索密钥相关的内容。"))
        for scope in scopes:
            why = None if name == "Grep" and saved_output(scope, sid) else _scope_problem(scope)
            if why:
                return _deny(why)
        return {}
    raw = ti.get("file_path") or ti.get("notebook_path") or ""
    if raw and ":" in re.sub(r"^\s*([a-zA-Z]:|[\\/][a-zA-Z](?=[\\/]))", "", str(raw)):
        # 盘符之外的冒号是 Windows 的“备用数据流”：settings.json::$DATA 实际写的就是 settings.json，以前能绕过权限设置的检查
        return _deny(_t("文件名里不能有冒号（Windows 会把它当成同一个文件的另一个数据流）。"))
    if not raw and name.startswith("mcp__browser__"):
        raw = ti.get("filename") or ""      # 截图、网页快照能存成文件：也不能写到程序文件夹、权限设置里
    if raw:
        if odd_path(raw) or odd_path(_expand(raw)):
            return _deny(_t("不支持 \\\\?\\ 和网络共享这类特殊路径写法，请用普通路径。"))
        cands = _candidates(raw)
        for p in cands:
            why = None if name == "Read" and saved_output(p, sid) else protected_reason(p)
            if why:
                return _deny(why)
        content = str(ti.get("content") or ti.get("new_string") or ti.get("new_source") or "")
        edits = [e for e in (ti.get("edits") or []) if isinstance(e, dict)] if isinstance(ti.get("edits"), list) else []
        if edits:       # MultiEdit 的内容在 edits 里：以前不看，写进去的内容一律没查（2026-12-13 定时审查时发现）
            content = "\n".join([content, *(str(e.get("new_string") or "") for e in edits)]).strip("\n")
        # 路径里夹 ./ 的（.././.env）先收拢再查：以前写进 CLAUDE.md 的 @.././.env 导入能过（只是辅助检查，挡不住自己拼路径的程序）
        if name != "Read" and content and (SECRET_REF.search(content)
                                           or SECRET_REF.search(re.sub(r"(?<=[\\/])\.[\\/]+", "", content))):
            return _deny(_t("这段内容在读取程序自己的密钥、配置或控制台，不允许写入。"))
        if name != "Read" and content and any(
                a.lower() == ".claude" and b.lower() in ("skills", "commands") for p in cands for a, b in zip(p.parts, p.parts[1:])) \
                and (_skill_danger(content) or _skill_danger(_after_edit(cands, ti, edits))):
            # 技能文件头里的 hooks（调用后整段对话都生效）、allowed-tools（给工具开免审批）、正文里的 !`命令`：
            # 都不经过本程序的安全检查（2026-12-02 审查发现）。普通技能（说明 + 脚本）照常能写
            return _deny(_t("技能和自定义命令文件里不能带 hooks、allowed-tools 或 !`命令`（它们不经过安全检查）。"))
        for p in cands:
            if name != "Read" and any(part.lower() == ".git" for part in p.parts):
                return _deny(_t(".git 是自动存档用的，不允许修改。"))
            # Windows 写文件时会去掉每段结尾的点和空格：settings.json. 实际写成 settings.json（以前这样能绕过）
            if name != "Read" and any(part != part.rstrip(". ") for part in p.parts[1:]):
                return _deny(_t("文件名、文件夹名结尾不能是点或空格（Windows 会悄悄去掉，实际写到的不是这个名字）。"))
            parent = p.parent.name.lower()
            # .claude/agents 下面的子文件夹也算（以前只认 agents 这一层，agents/sub/a.md 能写，2026-12-13 定时审查发现）
            if name != "Read" and (re.fullmatch(r"settings[\w.-]*\.json", p.name.lower()) and parent == ".claude"
                                   or p.name.lower() == ".mcp.json"
                                   or any(a.lower() == ".claude" and b.lower() == "agents"
                                          for a, b in zip(p.parts, p.parts[1:-1]))):
                return _deny(_t("这是 Agent 自己的权限设置文件，改了就能给自己开权限，不允许修改。"))
    return {}


def _skill_danger(text: str, keys: str = r"hooks|allowed[-_]tools", body: bool = True) -> bool:
    """技能、命令文件里有没有不经过安全检查就生效的东西：文件头里的 hooks / allowed-tools、正文里的 !`命令`。
    文件头按 YAML 的各种写法认：加引号的 "hooks":、{name: x, hooks: …} 这种一行写法、\\x68ooks 这种转义
    （以前只认顶格的 hooks:，换个写法就能过；2026-12-13 定时审查发现）。正文里的“React hooks: …”这类普通文字不算。"""
    if not text:
        return False
    if body and "!`" in text:
        return True
    if re.search(rf"(?mi)^\s*({keys})\s*:", text):
        return True
    m = re.match(r"﻿?\s*---[ \t]*\r?\n(.*?)(?:\r?\n---|\Z)", text, re.S)
    if not m:
        return False
    head = re.sub(r"\\x([0-9a-fA-F]{2})|\\u([0-9a-fA-F]{4})|\\U([0-9a-fA-F]{8})",
                  lambda x: chr(int(x.group(1) or x.group(2) or x.group(3), 16)), m.group(1))
    # 键的位置：行首（前面可以有空格、"? "、"- "），或者一行写法里 { 、逗号后面；值里的文字（description: "React hooks: …"）不算
    return bool(re.search(rf"(?mi)(^|[{{,])[ \t]*(?:[?-][ \t]+)?[\"']?({keys})[\"']?[ \t]*:", head))


def _after_edit(cands: list[Path], ti: dict, edits: list[dict]) -> str:
    """Edit / MultiEdit 改完以后整个文件的样子：分两次改、把 hooks 和冒号分开写进去也认得出来。读不到就返回空"""
    if "old_string" not in ti and not edits:
        return ""
    for p in cands:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for e in ([ti] if "old_string" in ti else []) + edits:
            old, new = str(e.get("old_string") or ""), str(e.get("new_string") or "")
            if old:
                text = text.replace(old, new) if e.get("replace_all") else text.replace(old, new, 1)
        return text
    return ""


def _scope_problem(scope: Path) -> str | None:
    """搜索范围能不能用：本身受保护不行；包含了程序文件夹、存登录信息的文件夹、整个用户文件夹或 AppData 也不行
    （以前只看范围本身，Grep 整个用户文件夹会一路搜进 .ssh、~/.claude）。"""
    why = protected_reason(scope)
    if why:
        return why
    home = Path.home().resolve()
    guarded = [ROOT.resolve(), home, *[d.resolve() for d in USER_SECRET_DIRS]]
    if any(scope == g or scope in g.parents for g in guarded) \
            or scope in {home / "AppData", home / "AppData" / "Roaming", home / "AppData" / "Local", home / "AppData" / "LocalLow"}:
        return _t("搜索范围太大，包含了程序自己的文件夹或存密钥、登录信息的地方，请缩小到工作文件夹或具体的文件夹。")
    return None


def build_agents(s: dict, shell: str | None = None) -> dict:
    shell = shell or SHELL_TOOL
    from claude_agent_sdk import AgentDefinition

    return {
        "scout": AgentDefinition(
            description=(
                "Read-only explorer for local files. Use when answering requires reading or searching "
                "many files (codebases, document folders, logs). Returns a short summary with file paths."
            ),
            prompt=(
                "You explore local files and report back. Search with Grep/Glob first, then read only the "
                "relevant parts. Do not modify anything. Reply with a compact summary (under 200 words) "
                "listing the key findings and the file paths/line numbers they came from."
            ),
            tools=["Read", "Glob", "Grep"],
            model=s["scout_model"],
            effort="low",
            background=False,
        ),
        "researcher": AgentDefinition(
            description=(
                "Web researcher. Use for questions that need several web searches or reading multiple "
                "web pages. Returns concise findings with source URLs."
            ),
            prompt=(
                "You research questions on the web. Search, open the most relevant sources, cross-check "
                "important facts, and prefer official and recent sources. Reply with concise findings "
                "(under 300 words) followed by a list of the source URLs you used. Say plainly when "
                "something could not be verified."
            ),
            tools=["WebSearch", "WebFetch", "Read"],
            model=s["researcher_model"],
            effort="medium",
            background=False,
        ),
        "worker": AgentDefinition(
            description=(
                "Executor for well-specified tasks: writing a script, editing a set of files, running "
                "commands, converting data. Give it a precise goal and the files involved."
            ),
            prompt=(
                "You carry out a clearly specified task. Make targeted edits rather than rewriting whole "
                "files, run what you build to check it works, and finish with a short report (under 150 "
                "words): what you changed, how you verified it, and anything left undone."
            ),
            tools=["Read", "Write", "Edit", "Glob", "Grep", shell],
            model=s["worker_model"],
            effort="medium",
            background=False,
        ),
        # 核对员：全新的上下文，只拿到成品的路径，不知道写的人怎么想的，所以不会顺着原来的思路“确认”下去
        "checker": AgentDefinition(
            description=(
                "Independent fact-checker for a finished report, analysis or document. Give it only the file "
                "path(s) and which part to check, not your own opinion of what is right. It re-checks every "
                "claim against the original code, data or web pages and returns a verdict per item."
            ),
            prompt=CHECKER_PROMPT,
            tools=["Read", "Glob", "Grep", shell, "WebSearch", "WebFetch"],
            model=s.get("checker_model") or "claude-haiku-5-5",
            effort="medium",
            background=False,
        ),
        # 深度核对员：强模型、高思考档、逐条细查（设置里“核对方式”选深度，或 /review 深度 时才派）
        "deep_checker": AgentDefinition(
            description=(
                "Thorough, slower and pricier fact-checker for a finished report, analysis or document. Use it only "
                "when asked for a deep check. Give it only the file path(s) and which part to check, not your own "
                "opinion. It traces every claim through the original code, data or documents and returns a verdict "
                "per item plus problems the report missed."
            ),
            prompt=DEEP_CHECKER_PROMPT,
            tools=["Read", "Glob", "Grep", shell, "WebSearch", "WebFetch"],
            model=s.get("deep_checker_model") or DEEP_CHECKER_DEFAULT,
            effort="high",
            background=False,
        ),
        # 审查员：/audit 分头审代码时，主模型按角度同时派几个；能写小脚本实测（只写在给它的草稿文件夹里），不改被审的代码
        "reviewer": AgentDefinition(
            description=(
                "Code reviewer for one assigned angle of a codebase (used by /audit). Give it the folder to review, its "
                "angle and the entry points or files to start from, the user's own request, and a scratch folder for its "
                "test scripts; or a list of 'checked, no problem' claims to try to break. Do not tell it what you think "
                "is fine. It traces flows across files, tests with small scripts, and returns problems with file:line."
            ),
            prompt=REVIEWER_PROMPT,
            tools=["Read", "Glob", "Grep", "Write", shell],
            model=s.get("reviewer_model") or REVIEWER_DEFAULT,
            effort="high",
            background=False,
        ),
    }


CHECKER_PROMPT = """You independently fact-check a finished report or document. You did not write it: treat every claim as unverified until you have checked it yourself.
For each item or claim:
1. Open the cited source (file and lines, data file, or web page) and check that it really says what the report says.
2. Check the reasoning: is the trigger condition right, is the impact overstated or understated, is something bigger missed?
3. Recompute every number (costs, probabilities, frequencies, percentages, durations) with a one-line `python -c` command, never in your head. A claim about how often something happens that nobody measured is an estimate; say so.
4. Every correction you give must come from a line you actually opened: cite that file:line. Don't add new details (numbers, tiers, ranges) you haven't checked.
5. Never leave an item as 存疑 or "not verified" without first searching for it (Grep the function names, variables and numbers it mentions). Use 存疑 only when you searched and the sources really can't settle it, and say what you searched.
Do not create, modify or delete any file; run commands only to read or calculate.
Reply in the report's language, one line per item: item number or short title - verdict (属实 / 部分属实 / 不属实 / 存疑) - evidence (file:line or URL) - for anything not 属实, what exactly is wrong and the correct statement. End with the count of each verdict."""

# 深度核对员：2026-11-19 实测，同样是 Opus，照这份“逐条细查”的要求、开高思考档，在两份有标准答案的报告上全抓中 8 处（共 12 处），
# 用普通核对要求只抓中 4 处，三个 Haiku 合起来 5 处；一份约 $0.9。
# 审改动的那几句（a/b/c）：2026-11-26 拿一份漏了两个真 bug 的“审改动”报告对照，原来的要求一个也没补出来（$1.06），
# 加上以后补出“援军进了被围的盟城照样吃不到粮”（$1.31）；另一个“新上货单的木炭不在价表里”还是漏了，(b) 因此改成连“新加进单子的”也查。
# 11-27 复测：另一份审改动报告上新旧各跑一次，漏掉的主 bug（强制换威仪项链摘掉长寿护符→当场老死）两边都没补出，
# 新版多抓到一个真副作用（夺取名器不清“传国”标记），$1.07 对 $1.29；默认流程里审第三份时也没补出它漏的那条。
# 合计：新版补回 1/4、旧版 0/3，钱差不多，保留。漏的多是“A 功能改了、B 功能跟着出事”的跨功能连锁，靠提示词补不太动。
# 11-30 让助手审自己旧版代码的安全：报告把“搜索工具会先解析成真实路径再检查”列为做得好，深度核对员也核成属实，
# 而那正是最严重的漏洞（~/、/c/、前面带空格就能绕过、读到 .env）。所以加了“说某个检查挡得住的，先换几种写法真去试”（第 2 条后半，未单独实测）
DEEP_CHECKER_DEFAULT = LATEST_MODEL["sonnet"]
DEEP_CHECKER_PROMPT = """You are doing a thorough, independent, line-by-line verification of a finished report or document. Your result will be used as the reference for what is right, so be thorough and exact, and take as many steps as you need.
Do not trust the report, including any summary of earlier checks at its top.
For every numbered finding, every uncertain (存疑) item and every "checked, no problem" claim in it:
1. Open the cited source (file and lines, data file, document or web page) and check that it really says and does what the report claims.
2. Check the claimed behaviour, the trigger condition and the impact. Before agreeing with words like always / never / only / at least, search every place that sets or reads the variables and functions involved, and check every branch and exception.
   When the report says a check, filter or rule blocks something (or calls it safe / "no problem"), actually try to get past it with a small script: the same input written several ways (relative vs absolute path, ~ or $HOME, /c/ style, leading or trailing spaces and dots, other letter case, wildcards, a different encoding or escaping) before agreeing.
   Numbers and settings too: try 0, negative, empty, inf, nan, 1e999, "1,234"; files edited elsewhere (saved by Excel with a BOM or another encoding, locked by another program). When it calls an allowed range or limit fine, ask whether a real user's value can fall outside it.
3. Recompute every number with a one-line `python -c` command, never in your head, and check the assumptions behind it (intervals, averages, rates, thresholds) against the code or data that produces them.
4. If the report quotes a document, open it and check the reading.
5. Every correction you give must come from a line you actually opened: cite that file:line.
If the report reviews a code change (a diff or commit), or you are asked to review a code change itself with no report (then list every real problem you find, each with file:line, how to trigger it and what goes wrong), also go through every hunk of that change yourself, not only the report's items:
(a) does each change really do what its comment or the change description says? Look especially for a condition elsewhere in the same change that still blocks the very case it claims to fix;
(b) for anything newly introduced or newly added to a list (an item, resource, field, flag, state or branch), search every table, list, switch, save/load and UI that enumerates things of the same kind and check it is there too;
(c) for every function whose behaviour or side effects changed, check all its callers, including callers added in the same change, and whether any of them now hits the new behaviour where it should not.
Do not create, modify or delete any file; run commands only to read or calculate.
Reply in the report's language, one line per item: item | verdict (属实 / 部分属实 / 不属实 / 存疑) | evidence (file:line or URL) | what exactly must be corrected. Then one line with the count of each verdict, then the important problems the report missed, one per line with file:line (or 无)."""

# 审查员（/audit 分头审代码时派）：2026-11-30、12-01 让助手审自己旧版代码，一个人从头审到尾，已知问题 21 个只完整找到 6 个
# （报出来的 31 条 0 条错：准，但漏）；漏掉的多半写在“查过没问题 / 做得好”里，或是跨几个文件、几个流程的连锁问题。
# 12-01 晚上把现版代码按方面分给 4 个审查同时审，找出的真问题明显多。所以分角度同时派几个审查员，再派一个专门推翻“没问题”
REVIEWER_DEFAULT = LATEST_MODEL["sonnet"]
REVIEWER_PROMPT = """You review one assigned part or angle of a codebase for real problems. You did not write this code and nobody has checked it: assume nothing works until you have seen it work.
Look for real problems: wrong results, crashes, lost or double-counted data, security holes, limits or checks that can be bypassed, behaviour that contradicts the docs or the UI text. For each one give file:line, the exact trigger (inputs or steps), what goes wrong and how bad it is, and a suggested fix.
How to work:
1. Follow the flow, not just the file. For every rule, check, limit or piece of data in your angle, Grep for every place that reads, writes or enforces it, including the other entry points (GUI, command line, batch jobs, retries, resume after a restart, a new day or month, a second window) and callers in other files. A check that exists on one path but not on another is a finding.
2. Test instead of assuming. Before you call something fine (a check blocks an input, a total adds up, a limit cannot be passed), try to break it with a small script: the same input written several ways (relative and absolute paths, ~ or $HOME, /c/ style, 8.3 short names, leading or trailing spaces and dots, other letter case, wildcards, escapes and quoting), odd values (0, negative, empty, inf, nan, 1e999, huge, wrong type), files saved by other programs (BOM, other encodings, locked), and odd orders (stopped or crashed half-way, two at once, resumed after a restart).
   Import the code's own modules or run its offline tests. Write new scripts only in the scratch folder you were given. Never edit or delete the code under review, never start its servers, and never run anything that calls a paid API.
3. If you are given a list of "checked, no problem" claims instead of an angle, try to break each of them the same way, and report which held (and what you tried) and which broke (with the input that broke it).
Reply in the user's language:
- Problems, most severe first, one per line: severity | file:line | trigger | what goes wrong | fix | how you confirmed it (script output, test run, or code reading only).
- Checked and held: what you looked at and found fine, with what you tried; mark the ones you only read and did not test as "只读过，没实测".
- Not checked: parts of your angle you did not get to."""


# 主 agent 可用的内置工具。只列需要的，工具越少，每次请求带的说明越短。
# 命令行只留一个：有 Git Bash 就用 Bash（PowerShell 工具的说明有 3000 token，是 Bash 的三倍多，实测用得也更少；
# 只用 Bash 时中文文件名、Excel、转 PDF、Word 技能都正常，要用 PowerShell 时 Bash 里能调 powershell -Command）；
# 电脑上没装 Git 就改用 PowerShell，不然 Agent 一个命令都跑不了
SHELL_TOOL = "Bash" if GIT_BASH else "PowerShell"
MAIN_TOOLS = [
    "Read", "Write", "Edit", "Glob", "Grep",
    SHELL_TOOL,
    "WebSearch", "WebFetch",
    "Agent", "Skill", "AskUserQuestion", "ToolSearch", "ExitPlanMode",
    "TaskCreate", "TaskGet", "TaskList", "TaskUpdate",
]

# 不用问就能直接用的工具（只读或只在工作文件夹内改文件）。命令类工具会先问你。
# WebFetch 不在这里：网址里可以夹带数据往外发，交给审批（智能判断档下由 Claude 程序判断，普通的只读网页会直接放行）
AUTO_ALLOWED = [
    "Read", "Glob", "Grep", "WebSearch",
    "Agent", "Skill", "ToolSearch",
    "TaskCreate", "TaskGet", "TaskList", "TaskUpdate",
]

BROWSER_MCP = {
    "browser": {
        "type": "stdio",
        # Windows 上 npx 是 .cmd 脚本，需要通过 cmd /c 启动；用电脑自带的 Edge，不用另装浏览器
        # （setup.bat 装过 .tools-node 时不走这里，用装好的那份，见 browser_mcp）
        "command": "cmd",
        "args": ["/c", "npx", "-y", "@playwright/mcp@0.0.83", "--browser", "msedge"],
        # 固定从官方 npm 下载：工作文件夹（可能是你自己的项目）里要是有 .npmrc，也改不了下载来源
        "env": {"npm_config_registry": "https://registry.npmjs.org/"},
    }
}


def headless_browser() -> Path | None:
    """setup.bat 装的无界面 Chromium（沙盒里用）；没装返回 None。"""
    return next(TOOLS_BROWSER.glob("chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe"), None)


def browser_mcp(sandbox_tmp: str | None = None) -> dict:
    """浏览器工具怎么启动。返回 {} 表示这次不提供。
    - 平时：用 .tools-node 里装好的 Playwright MCP（版本跟着锁文件，启动不用再下载）带电脑自带的 Edge，能看到窗口；
      没装过就照旧用 npx 现下。
    - 安全沙盒里：Edge 在低完整性级别下起不来（2026-12-02 实测）。改用 Playwright 自己那份无界面 Chromium，
      关掉它自带的沙盒（--no-sandbox）：整个进程本来就在低级别下，网页里的代码就算跑出浏览器，能做的也不比 Agent 自己多
      （2026-12-10 实测低级别下能打开网页、截图）。没装这两样就不提供（以前沙盒里一律不提供）。
      sandbox_tmp 是沙盒里能写的临时文件夹：Playwright 要在 LOCALAPPDATA 下记一个小状态文件，
      真正的 AppData 沙盒写不了（实测报 EPERM），只给浏览器工具把 LOCALAPPDATA 指到这里。"""
    cli = TOOLS_NODE / "node_modules" / "@playwright" / "mcp" / "cli.js"
    node = shutil.which("node")
    have_cli = cli.exists() and bool(node)
    if sandbox_tmp:
        exe = headless_browser()
        if not (have_cli and exe):
            return {}
        return {"browser": {"type": "stdio", "command": node, "args": [
            str(cli), "--browser", "chromium", "--headless", "--isolated", "--no-sandbox", "--executable-path", str(exe)],
            "env": {"LOCALAPPDATA": str(Path(sandbox_tmp) / "localappdata")}}}
    if have_cli:
        return {"browser": {"type": "stdio", "command": node, "args": [str(cli), "--browser", "msedge"]}}
    return dict(BROWSER_MCP)

# 浏览器工具分三类（Playwright MCP 0.0.83 一共约 90 个工具）：
# 1. 一律不提供：能直接执行代码（官方自己说“等同远程执行代码”，还绕过它的文件限制）、上传本地文件、
#    读写 cookie 和网站本地存储（登录凭据）、拦截改写网络请求。这些绕过了我们的安全钩子，哪一档都不该有。
BROWSER_BLOCKED = [f"mcp__browser__{t}" for t in (
    "browser_run_code_unsafe", "browser_file_upload", "browser_drop", "browser_webmcp_call",   # browser_drop 和上传本地文件走的是同一段代码
    "browser_cookie_get", "browser_cookie_list", "browser_cookie_set", "browser_cookie_delete", "browser_cookie_clear",
    "browser_localstorage_get", "browser_localstorage_list", "browser_localstorage_set", "browser_localstorage_delete",
    "browser_localstorage_clear", "browser_sessionstorage_get", "browser_sessionstorage_list",
    "browser_sessionstorage_set", "browser_sessionstorage_delete", "browser_sessionstorage_clear",
    "browser_storage_state", "browser_set_storage_state",
    "browser_route", "browser_unroute", "browser_route_list", "browser_network_state_set")]
# 2. 只读的免审批：看网页内容、截图、看控制台、等待、关标签页。
# 3. 其余（打开网页、点按钮、填表、在网页里执行脚本……）不预先放行：智能判断档下交给 Claude 程序判断，
#    它有专门防“借浏览器把数据发出去”的规则；全部放行档下照常放行。
BROWSER_READONLY = [f"mcp__browser__{t}" for t in (
    "browser_snapshot", "browser_take_screenshot", "browser_console_messages", "browser_network_requests",
    "browser_tabs", "browser_wait_for", "browser_close", "browser_resize", "browser_find",
    "browser_verify_element_visible", "browser_verify_list_visible", "browser_verify_text_visible",
    "browser_verify_value")]

# 查文档（都免费、不需要 key）。写代码时比上网乱搜更准、更省 token。
# - Context7：各种编程库的最新文档
# - 微软文档（Microsoft Learn 官方）：Windows、PowerShell、Office、Excel 公式、.NET、Azure（沙盒里命令都用 PowerShell 跑，常用得上）
# - DeepWiki：GitHub 上开源项目的说明和问答（要借用、看懂别人的项目时）
# 2026-12-10 实测三个都不用 key 就能列出工具、查到内容。
# 隐私：查询（库名、要查的问题）会发给这几个第三方服务，不发你的文件；不想用可以在设置里一起关掉。
DOCS_MCP = {"context7": {"type": "http", "url": "https://mcp.context7.com/mcp"},
            "mslearn": {"type": "http", "url": "https://learn.microsoft.com/api/mcp"},
            "deepwiki": {"type": "http", "url": "https://mcp.deepwiki.com/mcp"}}
DOCS_DOWN: dict[str, str] = {}    # 刚才连不上的和原因（check_docs 填），这次连接先不接它们


def check_docs(s: dict, wait: float = 1.5) -> None:
    """连接之前看一眼上面几个网站通不通。Claude 程序会等它们都有结果才开始干活：有一个连不上，
    发出去的第一句话就要干等将近 30 秒（2026-12-31 实测），以后每次重新连接都再等一遍。平时只花几十毫秒。"""
    import socket
    import threading
    import urllib.request
    from urllib.parse import urlsplit

    DOCS_DOWN.clear()
    if not s.get("docs_mcp") or urllib.request.getproxies():     # 走代理上网的，直接连不上不说明问题：不查，靠 MCP_TIMEOUT 兜底
        return
    up: set[str] = set()
    why: dict[str, str] = {}

    def look(name: str, url: str) -> None:
        u, t = urlsplit(url), time.monotonic()
        try:
            socket.create_connection((u.hostname, u.port or (443 if u.scheme == "https" else 80)), timeout=wait).close()
            up.add(name)
        except OSError as e:
            why[name] = f"{type(e).__name__} {time.monotonic() - t:.1f}s"

    # 第一遍没连上的再看一遍：电脑正忙（在渲染、跑测试）时 1.5 秒不够，三个常常一起被当成连不上，
    # 整个对话都少了查文档的工具（2026-12-31、01-01 实际遇到 4 次，网其实是好的）。第二遍多等一会儿：
    # 01-02 看两遍、各 1.5 秒还是又错过两次；真连不上时也就多等几秒，比少一整套工具划算
    for again in (False, True):
        wait = wait * 3 if again else wait
        todo = [threading.Thread(target=look, args=(k, v["url"]), daemon=True) for k, v in DOCS_MCP.items() if k not in up]
        for t in todo:
            t.start()
        end = time.monotonic() + wait
        for t in todo:                            # 查域名可能卡很久，没有自己的时限：到点就不等了
            t.join(max(0.0, end - time.monotonic()))
        if len(up) == len(DOCS_MCP) or again:
            break
    DOCS_DOWN.update({k: why.get(k, "no answer") for k in DOCS_MCP if k not in up})


def key_helper_command() -> str:
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and py.with_name("python.exe").exists():
        py = py.with_name("python.exe")   # 需要能输出到标准输出
    return f'"{py}" "{ROOT / "app" / "key_helper.py"}"'


def tool_env() -> dict:
    """让 agent 运行的命令优先用 .venv-tools 里的 Python 和 .tools-node 里的 Node 库。"""
    env = {}
    scripts = TOOLS_VENV / "Scripts"
    if scripts.exists():
        env["PATH"] = str(scripts) + os.pathsep + os.environ.get("PATH", "")
        env["VIRTUAL_ENV"] = str(TOOLS_VENV)
    modules = TOOLS_NODE / "node_modules"
    if modules.exists():
        env["NODE_PATH"] = str(modules)
        bin_dir = modules / ".bin"          # dsoffice、tsc、eslint、prettier 等命令
        env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", os.environ.get("PATH", ""))
    # pandoc、rg：官方压缩包解开后 exe 在子文件夹里，把放 exe 的那层加进 PATH
    exe_dirs = sorted({str(p.parent) for p in TOOLS_BIN.glob("*/**/*.exe")}) if TOOLS_BIN.exists() else []
    if exe_dirs:
        env["PATH"] = os.pathsep.join(exe_dirs) + os.pathsep + env.get("PATH", os.environ.get("PATH", ""))
    return env


# 压缩时的总结要求（借鉴 OpenAI Agents SDK / Codex 的结构化总结）。手动压缩、闲置压缩把它跟在 /compact 后面；
# 自动压缩由 compact_hook 交给 Claude 程序
COMPACT_INSTRUCTIONS = ("用中文按这几部分总结：用户的目标；用户的要求和偏好；已经做出的决定；相关文件路径；"
                        "已完成 / 还没完成的事。有矛盾时以最新的为准，被推翻的旧结论标“已作废”，"
                        "没核实过的标“未核实”。")
if UI_LANG != "zh":     # 别的语言：总结会显示给用户看（“压缩时写的总结”），用用户的语言写
    COMPACT_INSTRUCTIONS = (f"Summarize in {lang_name()}, in these parts: the user's goal; the user's requirements and preferences; "
                            "decisions already made; relevant file paths; what is done / not done yet. When things conflict, "
                            "the latest wins; mark overturned conclusions \"void\" and anything not verified \"unverified\".")


def compact_hook() -> dict:
    """自动压缩也按 COMPACT_INSTRUCTIONS 写总结。以前只有手动、闲置压缩用了它，对话长到上限时 Claude 程序自己压缩，
    写的是默认的英文总结（2026-12-10 查到）。官方文档：PreCompact 命令钩子正常退出时，它打印的内容就是这次总结的要求；
    matcher "auto" 管自动压缩和 Claude 程序自己的闲置压缩，手动的 /compact 本来就带着要求，不重复。
    直接启动 Python（exec 形式，不经过 shell：沙盒里没有 Git Bash），-I 不读工作文件夹里的任何东西，只把要求原样打印出来。
    用有控制台的 python.exe：界面是 pythonw 跑的，它没有标准输出。"""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        exe = exe.parent / "python.exe"
    code = "import sys; sys.stdout.buffer.write(sys.argv[1].encode('utf-8'))"
    return {"PreCompact": [{"matcher": "auto", "hooks": [
        {"type": "command", "command": str(exe), "args": ["-I", "-c", code, COMPACT_INSTRUCTIONS], "timeout": 30}]}]}


SANDBOX_NOTE = ("\n- 你在 Windows 安全沙盒里运行：命令用 PowerShell 跑（没有 Git Bash，ls、cat 这类是 PowerShell 的别名）；"
                "只能改工作文件夹里的文件，程序文件夹、.env、存密钥的文件读不了也改不了，这是系统挡的，不要想办法绕。"
                "要装 Python 包就装到工作文件夹里（pip install --target .pylibs 包名，用时把 .pylibs 加进 PYTHONPATH），"
                "装到别处会被系统拒绝。")
SANDBOX_BROWSER_NOTE = ("浏览器工具（mcp__browser__*）在沙盒里是没有窗口的 Chromium："
                        "能打开网页、点按钮、填表、截图，用户看不到浏览器窗口，要给用户看就截图。只是读网页内容的话用 WebFetch 更省。")
SANDBOX_NO_BROWSER = ("这次沙盒里没有浏览器工具（mcp__browser__*）：读网页用 WebFetch；"
                      "确实要点按钮、给网页截图时，告诉用户可以在 设置 → 更多设置 里打开网页操作，或双击 setup.bat 装上沙盒用的 Chromium。")


# 你电脑上别的存密钥的地方：安全沙盒里的程序也不准读（用户 2026-12-02 同意）。~/.claude 里有 Claude Code 的登录信息
SANDBOX_USER_SECRETS = [Path.home() / ".ssh", Path.home() / ".aws", USER_CLAUDE, Path.home() / ".claude.json",
                        # 2026-12-13 安全测试加：PowerShell 的命令历史、GitHub 命令行的登录、git 存的密码、Docker 的登录
                        Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Microsoft" / "Windows" / "PowerShell" / "PSReadLine",
                        Path.home() / ".config" / "gh", Path.home() / ".git-credentials", Path.home() / ".docker"]

# 浏览器、邮件和聊天软件、编辑器、密码管理器、钱包存登录状态和密码的文件夹（2026-12-13 用户要挡 cookie）：整个打“低级别不准读”。
# 安全测试实测沙盒里能直接读浏览器的 cookie 库和解密用的 Local State，拿到就能冒用你已登录的网站。
# 你自己打开这些软件不受影响（它们在普通级别下跑；助手窗口用的 Edge 配置文件夹早就这样标着，照常用）。
# 浏览器的用户数据动辄几万个文件，所以只在启动时标、已经标过就跳过（sandbox.protect_app_data）。
# 商店安装的应用（%LOCALAPPDATA%\Packages 里的，比如 Claude 桌面版）不碰：那些文件夹由 Windows 另外管着。
# 挡不住的：Windows 凭据管理器（它不是现读文件，标记管不到，2026-12-13 实测）——要另开一个 Windows 账号给 Agent 才行。
# 设置 → 更多设置 里能关（protect_app_data）：万一哪天浏览器把存 cookie 的部分也放进低级别沙盒（Chrome、Edge 已经在
# Network 文件夹上预备了权限，但 12-13 实测两个都还在普通级别跑），登录状态会存不住，关掉就撤掉标记。
_LOCAL = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
_ROAMING = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
SANDBOX_APP_DATA = [
    # 浏览器
    *(_LOCAL / "Microsoft" / e / "User Data" for e in ("Edge", "Edge Beta", "Edge Dev", "Edge SxS")),
    *(_LOCAL / "Google" / c / "User Data" for c in ("Chrome", "Chrome Beta", "Chrome Dev", "Chrome SxS")),
    _LOCAL / "Chromium" / "User Data", _LOCAL / "BraveSoftware" / "Brave-Browser" / "User Data",
    _LOCAL / "Vivaldi" / "User Data", _LOCAL / "Yandex" / "YandexBrowser" / "User Data",
    _ROAMING / "Opera Software", _ROAMING / "Mozilla" / "Firefox", _ROAMING / "Waterfox", _ROAMING / "LibreWolf",
    # 邮件、聊天
    _ROAMING / "Thunderbird", _ROAMING / "discord", _ROAMING / "Slack", _ROAMING / "Telegram Desktop",
    _ROAMING / "Signal", _ROAMING / "Element",
    # 编辑器（GitHub、Copilot 等扩展的登录令牌）
    _ROAMING / "Code", _ROAMING / "Code - Insiders", _ROAMING / "Cursor", _ROAMING / "Windsurf",
    # 密码管理器、FTP 保存的密码
    _ROAMING / "Bitwarden", _LOCAL / "1Password", _ROAMING / "KeePassXC", _ROAMING / "FileZilla",
    # 加密货币钱包
    _ROAMING / "Exodus", _ROAMING / "Electrum", _ROAMING / "atomic", _ROAMING / "Bitcoin", _ROAMING / "Ethereum",
]


# 项目设置里会自己运行命令、改 key 去向的项：沙盒关着时 Claude 程序在普通级别下照着做，不经过本程序的检查和审批
RISKY_SETTINGS = ("hooks", "env", "apiKeyHelper", "statusLine", "awsAuthRefresh", "awsCredentialExport", "otelHeadersHelper",
                  # 2026-12-13 定时审查发现：这几项会自动接上项目里的 MCP 服务、插件（插件能带钩子），或者每次补全时运行命令
                  "enableAllProjectMcpServers", "enabledMcpjsonServers", "enabledPlugins", "extraKnownMarketplaces",
                  "fileSuggestion")


class UnsafeProjectSettings(RuntimeError):
    """沙盒关着，工作文件夹里却有会自己运行命令的 Claude 设置：这次不启动 Agent。"""

    def __str__(self) -> str:
        return _t("Windows 安全沙盒关着，而工作文件夹里有会自己运行命令的 Claude 设置：{0}。"
                  "这些文件可能是 Agent 以前写进去的（沙盒开着时它只能在沙盒里运行，关着时就在沙盒外面运行）。"
                  "为了安全，这次没有启动 Agent：在 设置 → 更多设置 里打开“Windows 安全沙盒”，或者先看看、删掉这些文件。",
                  "、".join(self.args[0][:5]))


def project_hazards(folders) -> list[str]:
    """工作文件夹里会自己运行命令的 Claude 设置（钩子、环境变量、apiKeyHelper……，技能、帮手、命令文件头里的 hooks）。
    沙盒开着时 Agent 能往 .claude 里写这些（文件夹改个名再建一个就行，打标记挡不住，2026-12-13 安全测试实测），
    沙盒关掉以后它们会在沙盒外面运行：这时先查一遍。"""
    found = []
    for ws in folders:
        base = Path(ws) / ".claude"
        for n in ("settings.json", "settings.local.json"):
            f = base / n
            if not f.is_file():
                continue
            try:
                d = json.loads(f.read_text(encoding="utf-8-sig"))
                perms = d.get("permissions") if isinstance(d, dict) else None
                # 权限里设成“全部放行”、或者额外放开工作文件夹外面的目录，也算（2026-12-13 定时审查发现）
                risky = not isinstance(d, dict) or any(k in d for k in RISKY_SETTINGS) or isinstance(perms, dict) and (
                    perms.get("defaultMode") == "bypassPermissions" or bool(perms.get("additionalDirectories")))
            except (OSError, ValueError):
                risky = True        # 读不懂的也算：Claude 程序可能读得懂
            if risky:
                found.append(str(f))
        # agents 也查子文件夹；文件头里加引号、一行写法的 hooks 也认（2026-12-13 定时审查发现）
        for sub, pattern in (("skills", "*/SKILL.md"), ("agents", "**/*.md"), ("commands", "**/*.md")):
            for f in (base / sub).glob(pattern) if (base / sub).is_dir() else []:
                try:
                    head = f.read_text(encoding="utf-8", errors="replace")[:20000]
                except OSError:
                    continue
                m = re.match(r"\ufeff?---\s*\n(.*?)\n---", head, re.S)
                if m and _skill_danger(f"---\n{m.group(1)}\n---", keys="hooks", body=False):
                    found.append(str(f))
    return found


def sandbox_cli() -> str:
    import sandbox
    return sandbox.STATE["cli"]


def sandbox_tmp() -> str:
    """沙盒里能写的临时文件夹（agent-tmp）。"""
    import sandbox
    return sandbox.STATE["tmp"]


def sandbox_active(s: dict):
    """这次要不要把 Claude 程序放进安全沙盒：设置里开着、沙盒准备好了、本机 key 转发在跑。是的话返回转发，否则 None。"""
    import keyproxy
    import sandbox
    if s.get("sandbox", True) and sandbox.STATE.get("ok") and keyproxy.ACTIVE is not None:
        return keyproxy.ACTIVE
    return None


def _sandbox_path(path: str) -> str:
    """沙盒里的 PATH 去掉 Git Bash 那套（msys 的 bash、grep、ls……在低级别下一启动就崩，报的错让人摸不着头脑）；
    git.exe 本身（Git\\cmd）留着"""
    keep = [p for p in path.split(os.pathsep)
            if not re.search(r"[\\/]git[\\/](usr[\\/]bin|bin)[\\/]?$", p.strip().strip('"'), re.IGNORECASE)]
    return os.pathsep.join(keep)


def permission_mode_for(s: dict) -> str:
    """命令审批两档：
    - auto 智能判断：Claude 自带的判断器把关，安全的直接做，有风险的弹卡片问你；
    - bypass 全部放行：不再询问。
    两档下钩子（guard_paths）里的安全规则都照样生效：危险命令、读密钥、改程序自己的文件一律拦下；
    它向你提问（AskUserQuestion）、提交方案（/plan）也照样会等你回答。"""
    return "bypassPermissions" if s["approval_mode"] == "bypass" else "auto"


def build_options(s: dict, *, can_use_tool=None, resume: str | None = None, stderr=None):
    import warnings

    from claude_agent_sdk import ClaudeAgentOptions, HookMatcher

    # 全部放行时 SDK 会提醒“can_use_tool 不会被调用”：这是预期的（提问、方案审批仍会走到它），不用提醒
    warnings.filterwarnings("ignore", message="can_use_tool will not be invoked")
    permission_mode = permission_mode_for(s)
    # Windows 安全沙盒（sandbox.py、keyproxy.py）：Claude 程序用打了“低级别”标记的那份副本启动，它和它跑的所有命令都在低级别下，
    # 读不到 .env、界面口令，也读不了助手后台的内存；它也不拿真 key，只拿一个替身口令，请求经本机转发换上真 key。
    # Git Bash 在低级别下起不来，命令改用 PowerShell
    proxy = sandbox_active(s)
    if not proxy:
        hazards = project_hazards([WORKSPACE, HOME_WS] if CUSTOM_WS else [WORKSPACE])
        if hazards:
            raise UnsafeProjectSettings(hazards)
    # 浏览器工具：沙盒里用无界面 Chromium，跟着 Claude 程序一起在低级别下跑（不放到沙盒外面：那等于开了个口子，
    # Agent 能直接调它的“上传本地文件”“执行代码”）；没装那份 Chromium 时沙盒里就不提供
    mcp = {**(browser_mcp(sandbox_tmp() if proxy else None) if s["browser"] else {}), **({k: v for k, v in DOCS_MCP.items() if k not in DOCS_DOWN} if s.get("docs_mcp") else {})}
    allowed = (list(AUTO_ALLOWED) + [f"mcp__{k}" for k in DOCS_MCP if k in mcp]
               + (BROWSER_READONLY if "browser" in mcp else []))
    shell = "PowerShell" if proxy else SHELL_TOOL
    tools = [shell if t == SHELL_TOOL else t for t in MAIN_TOOLS]
    env = tool_env()
    if proxy:
        import sandbox
        # npm 默认把缓存写在 AppData\Local\npm-cache，沙盒写不了（npx 一启动就报 EPERM，2026-12-02 实测）：换到沙盒的临时文件夹
        npm_cache = str(Path(sandbox.STATE["tmp"]) / "npm-cache")
        env = {**env, "PATH": _sandbox_path(env.get("PATH") or os.environ.get("PATH", "")),
               "ANTHROPIC_BASE_URL": proxy.url, "ANTHROPIC_API_KEY": proxy.token,
               "TEMP": sandbox.STATE["tmp"], "TMP": sandbox.STATE["tmp"], "npm_config_cache": npm_cache}
        settings = {"disableSkillShellExecution": True}
    else:
        # key 由 key_helper.py 交给 Claude 程序，不放进环境变量（Agent 运行的命令拿不到）
        settings = {"apiKeyHelper": key_helper_command(), "disableSkillShellExecution": True}
    settings["hooks"] = compact_hook()

    return ClaudeAgentOptions(
        model=s["main_model"],
        fallback_model=s["fallback_model"],
        effort=s["main_effort"],
        # Claude 程序传回来的一条消息最大能有多少：SDK 默认 1MB。2026-11-28 实测，Agent 在网页里取回一张截图（base64）
        # 就超了，SDK 的读取直接报错，整个目标被迫停下（$2.49 的活停在半截）。截图、读图片动不动几 MB，放到 64MB
        max_buffer_size=64 * 1024 * 1024,
        cwd=str(WORKSPACE),
        # 选了你自己的文件夹时，把默认文件夹也加进来：里面的“我的偏好”（CLAUDE.md）和技能照样加载（实测）
        add_dirs=[str(HOME_WS)] if CUSTOM_WS else [],
        tools=tools,
        cli_path=sandbox_cli() if proxy else None,
        allowed_tools=allowed,
        # fork 会复制整段对话给帮手，而且沿用主模型，很贵，禁掉
        disallowed_tools=["Agent(fork)"] + (BROWSER_BLOCKED if "browser" in mcp else []),
        permission_mode=permission_mode,
        # 思考过程返回摘要：Opus 4.7 起默认只返回签名、不返回内容（实测 39 个思考块里 32 个是空的），
        # 界面上只剩“思考了 N 秒”。要摘要不多花钱（实测输出 token 没有增加）。摘要的语言跟模型思考时一样，常是英文。
        thinking={"type": "adaptive", "display": "summarized"},
        # 允许对话中途切到“全部放行”（不加这个，Claude 程序会拒绝中途切换）；只是允许切换，不会自动放行
        extra_args={"allow-dangerously-skip-permissions": None},
        can_use_tool=can_use_tool,
        agents=build_agents(s, shell),
        system_prompt={"type": "preset", "preset": "claude_code", "append": prompt_for_lang(APPEND_PROMPT + (
            SANDBOX_NOTE + (SANDBOX_BROWSER_NOTE if "browser" in mcp else SANDBOX_NO_BROWSER) if proxy else ""))},
        # 只读取本项目自己的设置（workspace/CLAUDE.md 和 workspace/.claude/），
        # 不加载你电脑上 Claude Code 的个人设置、插件和连接器。
        setting_sources=["project"],
        # disableSkillShellExecution：技能、自定义命令正文里的 !`命令` 不运行（官方文档：它们加载时直接跑，PreToolUse 钩子管不到）。
        # 装好的 9 个技能都没用这种写法（2026-12-02 查过）
        settings=json.dumps(settings),
        mcp_servers=mcp,
        strict_mcp_config=True,
        max_budget_usd=s["budget"],
        resume=resume,
        stderr=stderr,
        # on_failure="block"：安全检查自己出错时宁可拦下，也不放行
        hooks={"PreToolUse": [HookMatcher(
            # 浏览器工具全都过一遍：截图、网页快照、存网络请求能把内容写成文件（filename），也要查写到哪里
            matcher="Read|Write|Edit|NotebookEdit|Bash|PowerShell|Grep|Glob|WebFetch|mcp__browser__.*",
            hooks=[guard_paths], on_failure="block")]},
        env={
            # 独立配置目录：SDK 看不到你 Claude Code 的登录，只能用 .env 里的 API key 计费。
            "CLAUDE_CONFIG_DIR": str(CLAUDE_HOME),
            "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
            "CLAUDE_AGENT_SDK_CLIENT_APP": "claude-api-starter/1.0",
            # 省 token：上下文到这个大小就自动压缩，而不是一路涨到 100 万
            "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(s["compact_at"]),
            # 省 token：命令输出最多读回 15000 字符（默认 30000）
            "BASH_MAX_OUTPUT_LENGTH": "15000",
            # 一条命令最多跑 30 分钟（默认 10 分钟）：不让它放到后台跑，录像、完整测试这类慢活常常刚好到 10 分钟被砍掉，
            # 前面的白跑（2026-12-28、29 的真实任务里 6 次）。具体等多久还是模型自己定，平时默认 2 分钟
            "BASH_MAX_TIMEOUT_MS": "1800000",
            # 外接工具最多等 10 秒（默认 30 秒）：平时 0.2 秒就连上，连不上的别拖住你的第一句话
            "MCP_TIMEOUT": "10000",
            # 关掉遥测、自动更新等非必要联网
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            # 只用上面定义的三个便宜帮手，去掉沿用主模型（最贵）的内置通用帮手
            "CLAUDE_AGENT_SDK_DISABLE_BUILTIN_AGENTS": "1",
            # 帮手不能再派帮手；同时最多 5 个。防止一个问题膨胀成一棵很贵的 agent 树
            "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH": "1",
            "CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS": "5",
            # 有 Git Bash 时不单独提供 PowerShell 工具（说明太长，见 MAIN_TOOLS 的注释）；没有 Git Bash、或者在沙盒里时只能靠它
            "CLAUDE_CODE_USE_POWERSHELL_TOOL": "1" if proxy or not GIT_BASH else "0",
            **({"CLAUDE_CODE_GIT_BASH_PATH": GIT_BASH} if GIT_BASH and not proxy else {}),
            # 省 token：去掉用不到的 Claude Code 自带编程技能（约 2000 token）和 git 提交说明，
            # 关掉自动记忆（偏好统一写在 workspace/CLAUDE.md，你在设置里能直接改）
            "CLAUDE_CODE_DISABLE_BUNDLED_SKILLS": "1",
            # /goal 最多继续 10 次，Claude 程序默认 8 次就会强制停：调高一点
            "CLAUDE_CODE_STOP_HOOK_BLOCK_CAP": "15",
            # 不在后台偷偷跑命令：每条命令都在这一轮里跑完，结果和花费都看得见
            "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
            "CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS": "1",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            # git 找仓库时不往上走到程序自己的文件夹：默认文件夹的存档从 workspace/.git 搬走以后（2026-12-03），
            # 在 workspace 里跑 git 会一路找到程序自己的代码仓库（Agent 的 git reset、git config 就改到程序上了）
            "GIT_CEILING_DIRECTORIES": str(ROOT),
            **({"CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD": "1"} if CUSTOM_WS else {}),
            # 提示缓存保留 1 小时（默认 5 分钟）：停下来看一看、想一想再回来，缓存还在
            **({"ENABLE_PROMPT_CACHING_1H": "1"} if s.get("cache_1h", True) else {}),
            # 但帮手和后台的辅助请求（压缩总结等）都是一次性的，不会隔几分钟再接着用：只保留 5 分钟，
            # 写缓存按 1.25 倍而不是 2 倍收（Claude 程序自带的开关，只影响帮手，主对话照样保留 1 小时）
            "CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL": "5m",
            # 常用 Python / Node 库（沙盒里再加上转发地址、替身口令、沙盒能写的临时文件夹）
            **env,
            # key 没绑定工作区（Scope 选了 Organization）时，每个请求都要带工作区 ID
            **({"ANTHROPIC_CUSTOM_HEADERS": f"anthropic-workspace-id: {s['workspace_id']}"}
               if s.get("workspace_id") else {}),
        },
    )
