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
