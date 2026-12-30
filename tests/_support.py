"""测试共用的准备工作。

- 把 app 文件夹加进导入路径；
- 万一哪个测试不小心发了真实请求，也只会发到一个不存在的本机地址（立刻失败，不花钱）；
- 提供临时文件夹、临时账本，测试不碰你的真实数据（.env、花费记录、对话记录）。
"""

from __future__ import annotations

import atexit
import os
import shutil
import socket
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
# 界面语言固定中文：测试比对的是中文提示。你在设置里换成英文也不影响测试（模块里的文字表导入时就按语言生成了）
os.environ["CLAUDE_UI_LANG"] = "zh"

import common  # noqa: E402  （导入时会读你的 .env，只读不改）

os.environ["ANTHROPIC_BASE_URL"] = "http://127.0.0.1:9"     # 9 号端口没有服务：误发的请求立刻失败


def temp_dir(prefix: str = "claude-test-") -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix))


def rmtree(path: Path) -> None:
    """删临时文件夹（git 的存档文件是只读的，Windows 上要先去掉只读才删得掉）。"""
    def fix(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=fix)
    else:
        shutil.rmtree(path, onerror=fix)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# 测试过程中界面后台写的日志（比如模拟断网时的报错记录）都写到临时文件夹，不混进你真实的 logs
import gui  # noqa: E402

_LOGS = temp_dir("claude-test-logs-")
gui.GUI_LOG, gui.STDERR_LOG, gui.BLOCKED_LOG = _LOGS / "gui.log", _LOGS / "cli-stderr.log", _LOGS / "blocked.log"
atexit.register(rmtree, _LOGS)
# 目标记录（开工前估钱用）也写到临时文件夹；补记以前的目标时只看一个空的对话记录文件夹，不读你真实的对话
import ledger  # noqa: E402

ledger.GOALS_LOG = _LOGS / "goals.jsonl"
ledger.GOALS_PROJECTS = _LOGS / "projects"
gui.SUB_PROJECTS = _LOGS / "projects"
# 账本连同“暂存账本”一起换成临时的：以前只换了 usage.csv，真实的 usage-pending.csv 会被并进临时账本再删掉，那几笔钱就丢了
ledger.USAGE_CSV = _LOGS / "usage.csv"
ledger.PENDING_CSV = _LOGS / "usage-pending.csv"
# 设置也换成一份空的 .env：测试结果不随你在“更多设置”里改的选项变，改设置的测试也只写这份临时文件。
# 你 .env 里的值在导入时已经进了环境变量，这里一并去掉（包括可能配的中转地址，免得盖掉上面那个不存在的本机地址）
from dotenv import dotenv_values  # noqa: E402

for _k in (dotenv_values(common.ENV_FILE, interpolate=False) if common.ENV_FILE.exists() else {}):
    if _k != "ANTHROPIC_BASE_URL":
        os.environ.pop(_k, None)
_ENV = _LOGS / ".env"
_ENV.write_text("ANTHROPIC_API_KEY=sk-ant-test-not-a-real-key\nLANGUAGE=zh\n", encoding="utf-8")   # 假 key：真用到的测试只连本机的假服务
# 界面语言固定中文：测试里比对的是中文提示（英文 Windows 上没设语言时会默认英文）
common.UI_LANG = "zh"
common.ENV_FILE = gui.ENV_FILE = _ENV
os.environ["ANTHROPIC_BASE_URL"] = "http://127.0.0.1:9"
# 自动存档默认关掉、指向临时文件夹：以前目标相关的测试会对你真实的工作文件夹跑 git（有没存档的改动时还会提交一份）
import snapshots  # noqa: E402

import recovery  # noqa: E402

recovery.FOLDER = _LOGS / "unfinished"
snapshots._available = False
snapshots.GIT_DIR = _LOGS / "no-snapshots.git"
