"""自动存档：用 git 给 workspace 文件夹拍快照，不花任何 token。

- 每轮开始前：如果你自己改过文件，先存一份“你的改动”。
- 每轮结束后：如果 agent 改了文件，存一份“agent 第 N 轮”。
- /undo：把文件恢复到最近一轮 agent 动手之前的样子。
这个 git 仓库只在你电脑本地，不会上传到任何地方。

默认文件夹（workspace）的存档就在它自己的 .git 里；你自己选的文件夹，存档放在程序文件夹的
.claude-home/snapshots 里，不往你的文件夹里放任何东西，也不碰它原来的 git。
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess

from common import CLAUDE_HOME, CUSTOM_WS, SNAPSHOT_SKIP_DIRS, SNAPSHOTS_ON, WORKSPACE

AGENT_TAG = "[agent]"
_available: bool | None = None
GIT_DIR = (CLAUDE_HOME / "snapshots" / hashlib.sha1(str(WORKSPACE).lower().encode("utf-8")).hexdigest()[:12]
           if CUSTOM_WS else WORKSPACE / ".git")


def _git(*args: str, check: bool = False) -> subprocess.CompletedProcess:
    where = ["--git-dir", str(GIT_DIR), "--work-tree", str(WORKSPACE)] if CUSTOM_WS else []
    return subprocess.run(
        # 不跑仓库里的钩子、fsmonitor：Agent 在工作文件夹里改过 .git 设置的话，程序自己存档时也不会替它执行任何程序
        ["git", "-C", str(WORKSPACE), "-c", "core.hooksPath=NUL", "-c", "core.fsmonitor=false", *where, *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=check,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),   # 不弹黑色命令行窗口
    )


def available() -> bool:
    """装了 git，而且这个文件夹开了自动存档（太大的文件夹不开）。"""
    global _available
    if _available is None:
        _available = SNAPSHOTS_ON and shutil.which("git") is not None
    return _available


def _write_exclude() -> None:
    """你自己选的文件夹：依赖包、编译产物、浏览器快照不存档（你文件夹自己的 .gitignore 也照样生效）。
    每次启动都重写一遍，这样以后新增的忽略规则对以前建好的存档也生效。"""
    (GIT_DIR / "info").mkdir(exist_ok=True)
    (GIT_DIR / "info" / "exclude").write_text("\n".join(f"{d}/" for d in sorted(SNAPSHOT_SKIP_DIRS))
                                              + "\n.venv*/\n*.pyc\n", encoding="utf-8")


def ensure_repo() -> None:
    if not available():
        return
    if GIT_DIR.exists():
        if CUSTOM_WS:
            _write_exclude()
        return
    if CUSTOM_WS:
        GIT_DIR.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "--bare", str(GIT_DIR)], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _git("config", "core.bare", "false")
        _write_exclude()
    else:
        _git("init", "-q")
    # 只对这个本地仓库生效的署名，不改你电脑的全局 git 设置
    _git("config", "user.name", "Claude Agent")
    _git("config", "user.email", "agent@localhost")
    _git("config", "core.autocrlf", "false")
    _git("add", "-A")
    _git("commit", "-q", "--allow-empty", "-m", "初始快照")


def _dirty() -> bool:
    return bool(_git("status", "--porcelain").stdout.strip())


def snapshot_user_changes() -> None:
    if available() and _dirty():
        _git("add", "-A")
        _git("commit", "-q", "-m", "你的改动（自动存档）")


def snapshot_agent_turn(turn: int, prompt: str) -> bool:
    """agent 改了文件就存档，返回是否有改动。"""
    if not (available() and _dirty()):
        return False
    title = " ".join(prompt.split())[:50]
    _git("add", "-A")
    # 看提交成没成功（残留的 index.lock、文件夹里套着别的 git 仓库都会失败）：以前照样说“改了”，
    # 轮次卡片列的是上一次存档的文件，还显示“撤销”
    return _git("commit", "-q", "-m", f"{AGENT_TAG} 第{turn}轮：{title}").returncode == 0


def changed_files(base: str = "", limit: int = 20, first: str = "") -> list[str]:
    """从 base 那次存档以来（加上还没存档的）新建、修改、删除的文件。给 /goal 验收员当证据：它看不到你的硬盘。
    first：目标和汇报的原文，里面提到的文件排在最前面（实测一个目标写了二十多个实验脚本，交付的报告被挤到
    “另外还有 3 个文件”里，验收员看不到它，连着三次判“没完成”）。"""
    if not available():
        return []
    seen: dict[str, str] = {}
    q = ("-c", "core.quotepath=false")   # 中文文件名原样输出，不转义
    if base:
        for ln in _git(*q, "diff", "--name-status", base, "HEAD").stdout.splitlines():
            parts = ln.split("\t")
            if len(parts) >= 2:
                seen[parts[-1]] = parts[0][:1]
    for ln in _git(*q, "status", "--porcelain", "-uall").stdout.splitlines():
        code, path = ln[:2], ln[3:].strip().strip('"').split(" -> ")[-1]
        seen[path] = "D" if "D" in code else "A" if ("?" in code or "A" in code) else "M"
    items = sorted(seen.items(), key=lambda it: it[0].rsplit("/", 1)[-1] not in first) if first else list(seen.items())
    out = []
    for path, code in items[:limit]:
        p = WORKSPACE / path
        if code == "D" or not p.exists():
            out.append(f"删除 {path}")
        else:
            out.append(f"{'新建' if code == 'A' else '修改'} {path}（{p.stat().st_size:,} 字节）")
    if len(seen) > limit:
        out.append(f"……另外还有 {len(seen) - limit} 个文件")
    return out


def undo_last_agent_turn(expect: str = "") -> str:
    """expect：要撤销的那一轮的存档编号（卡片上记着）。最新存档不是它就不撤：两个窗口各点一次“撤销”时，
    以前第二次会把再上一轮的改动也撤掉，还提示“已撤销这一轮”（2026-12-02 审查实测）"""
    if not available():
        return "没装 git，无法撤销。"
    head = _git("log", "-1", "--format=%s").stdout.strip()
    if not head.startswith(AGENT_TAG):
        return "最近一次存档不是 agent 的改动，没有可撤销的内容。"
    if expect and _git("rev-parse", "--short", "HEAD").stdout.strip() != expect:
        return "这一轮已经撤销过了，或者之后又有了新的存档，为了不撤错，这次不自动撤销。"
    snapshot_user_changes_after_agent = _dirty()
    if snapshot_user_changes_after_agent:
        return "你在 agent 改完之后又手动改过文件，为了不丢你的改动，这次不自动撤销。"
    _git("reset", "-q", "--hard", "HEAD~1")
    return f"已撤销：{head[len(AGENT_TAG):].strip()}"


def history(n: int = 10) -> str:
    if not available():
        return "没装 git。"
    out = _git("log", f"-{n}", "--format=%h  %ad  %s", "--date=format:%m-%d %H:%M").stdout.strip()
    return out or "还没有存档。"


def head() -> str:
    """最新存档的编号（git 提交的短哈希）。"""
    if not available():
        return ""
    return _git("rev-parse", "--short", "HEAD").stdout.strip()


def commit_changes(rev: str = "HEAD") -> list[dict]:
    """某次存档改了哪些文件：路径、增加/删除的行数、状态（A 新建 / M 修改 / D 删除）。"""
    if not available():
        return []
    base = ("-c", "core.quotepath=false", "show", "--no-renames", "--format=")
    status = {}
    for line in _git(*base, "--name-status", rev).stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            status[parts[-1]] = parts[0][:1]
    out = []
    for line in _git(*base, "--numstat", rev).stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            add, dele, path = parts
            out.append({"path": path, "add": int(add) if add.isdigit() else None,
                        "del": int(dele) if dele.isdigit() else None, "status": status.get(path, "M")})
    return out


def commit_diff(rev: str, path: str) -> str:
    """某次存档里一个文件的具体改动（diff 文本）。"""
    if not available():
        return ""
    return _git("-c", "core.quotepath=false", "show", "--no-renames", "--no-color", "--format=", rev, "--",
                path).stdout
