"""自动存档：用 git 给 workspace 文件夹拍快照，不花任何 token。

- 每轮开始前：如果你自己改过文件，先存一份“你的改动”。
- 每轮结束后：如果 agent 改了文件，存一份“agent 第 N 轮”。
- /undo：把文件恢复到最近一轮 agent 动手之前的样子。
这个 git 仓库只在你电脑本地，不会上传到任何地方。

存档都放在程序文件夹的 .claude-home/snapshots 里（安全沙盒不准读写那里），不往工作文件夹里放任何东西，
也不碰你文件夹原来的 git。默认文件夹（workspace）的存档以前在它自己的 .git 里，第一次启动新版时搬过去。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import re
import stat
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from common import CLAUDE_HOME, CUSTOM_WS, SNAPSHOT_SKIP_DIRS, SNAPSHOTS_ON, WORKSPACE
from common import _t  # noqa: E402

AGENT_TAG = "[agent]"
_available: bool | None = None
_lock = threading.RLock()        # 存档、撤销、修复一次只做一件（启动时的检查在后台做，免得窗口等它）
REPAIRED = ""                    # 存档坏过、刚修好：跟你说一声（界面显示一次后清空）
# 2026-12-03 /audit 审旧版、再对照现版实测：默认文件夹的存档以前在 workspace/.git，安全沙盒里的 Agent 改不了它，
# 却能把整个 .git 改名、自己建一个新的，在 git 设置里放一个“过滤程序”再写个 .gitattributes 指向它；
# 下一轮程序自己存档（在沙盒外面、能读到 key 的后台里）时 git 就替它运行了这个程序。现在都放到沙盒碰不到的地方
GIT_DIR = CLAUDE_HOME / "snapshots" / hashlib.sha1(str(WORKSPACE).lower().encode("utf-8")).hexdigest()[:12]
SAFE_CONFIG = ("[core]\n\trepositoryformatversion = 0\n\tfilemode = false\n\tbare = false\n\tlogallrefupdates = true\n"
               "\tsymlinks = false\n\tignorecase = true\n\tautocrlf = false\n"
               "[user]\n\tname = Claude Agent\n\temail = agent@localhost\n")
# 只用程序自己定的设置；工作文件夹里套着的别的 git 仓库（Agent 能随便改它的设置）一律不进去看：
# git status 会进到套着的仓库里再跑一遍 git，那个仓库设置里的“过滤程序”就会在后台里运行
SAFE_FLAGS = ("-c", "core.hooksPath=NUL", "-c", "core.fsmonitor=false", "-c", "diff.ignoreSubmodules=all",
              "-c", "submodule.recurse=false", "-c", "status.submoduleSummary=false",
              "-c", "core.fsync=added,reference")      # 文件列表、存档编号也真的写到硬盘再算完：默认只管内容，断电会留下空文件


def _git(*args: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(WORKSPACE), *SAFE_FLAGS, "--git-dir", str(GIT_DIR), "--work-tree", str(WORKSPACE), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=check,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),   # 不弹黑色命令行窗口
    )


def available() -> bool:
    """装了 git，而且这个文件夹开了自动存档（太大的文件夹不开）。"""
    global _available
    if _available is None:
        _available = SNAPSHOTS_ON and shutil.which("git") is not None
    return _available


# 2026-12-09 定时审查发现：Agent 干活时你上传的文件、截图（都在 uploads 里）以前被算成 Agent 这一轮的改动，
# 点“撤销本轮”会把它们一起删掉。上传的文件是你的，不放进存档，撤销也不会碰
HIDE_ALWAYS = ("uploads",)


def _too_big() -> int:
    """设置里“单个文件超过多大就不存档”，换成字节；0 = 不限。"""
    from common import load_settings
    return load_settings()["snapshot_max_mb"] << 20


def big_files(since: float = 0.0) -> list[str]:
    """因为太大没有存档的文件（since 以后改过的）。验收和“做好的文件”照样要列出它们。"""
    out = []
    for rel in _links() if available() and _too_big() else []:
        try:
            st = os.lstat(WORKSPACE / rel)
            if stat.S_ISREG(st.st_mode) and st.st_mtime >= since:
                out.append(rel)
        except OSError:
            continue
    return out


def _links() -> list[str]:
    """工作文件夹里的目录联接（mklink /J）和符号链接，相对路径。只找不进去。
    设置了“太大的文件不存档”时，这些文件也算在里面。
    2026-12-09 定时审查发现：git 会钻进目录联接，把工作文件夹外面的文件记进存档，撤销时再把外面的真文件删掉。"""
    limit = _too_big()

    def look(d: str) -> tuple[list[str], list[str]]:
        links, folders = [], []
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError:
            return links, folders
        for e in entries:
            try:
                if e.is_symlink() or e.is_junction():
                    links.append(Path(os.path.relpath(e.path, WORKSPACE)).as_posix())
                elif e.is_dir(follow_symlinks=False) and e.name != ".git" and not (
                        CUSTOM_WS and (e.name in SNAPSHOT_SKIP_DIRS or e.name.startswith(".venv"))):
                    folders.append(e.path)       # 你选的文件夹里依赖包这些本来就不存档，不用进去找
                elif limit and e.is_file(follow_symlinks=False) and e.stat(follow_symlinks=False).st_size > limit:
                    links.append(Path(os.path.relpath(e.path, WORKSPACE)).as_posix())
            except (OSError, ValueError):
                continue
        return links, folders

    # 一层一层、几个文件夹一起看：每轮前后都要扫一遍，十万个文件的项目以前一次要两三秒
    out, level = [], [str(WORKSPACE)]
    with ThreadPoolExecutor(8) as pool:
        while level:
            found = list(pool.map(look, level, chunksize=1))
            out += [x for links, _ in found for x in links]
            level = [x for _, folders in found for x in folders]
    return sorted(out)


def _pattern(rel: str) -> str:
    """一个路径写成忽略规则：从工作文件夹开头算，特殊字符前面加反斜杠。"""
    return "/" + re.sub(r"([\\*?\[\]!# ])", r"\\\1", rel)


def _write_exclude(links: list[str] | None = None) -> None:
    """你自己选的文件夹：依赖包、编译产物、浏览器快照不存档（你文件夹自己的 .gitignore 也照样生效）。
    每个文件夹都不存档：上传的文件、目录联接和符号链接（见上）。每次存档前都重写一遍。"""
    lines = ([f"{d}/" for d in sorted(SNAPSHOT_SKIP_DIRS)] + [".venv*/", "*.pyc"]) if CUSTOM_WS else []
    lines += [_pattern(x) for x in (*HIDE_ALWAYS, *(links or []))]
    (GIT_DIR / "info").mkdir(parents=True, exist_ok=True)
    (GIT_DIR / "info" / "exclude").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _hidden_before() -> list[str]:
    """上次存档时没存的文件里，现在还在的。"""
    try:
        lines = (GIT_DIR / "info" / "exclude").read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return []
    rels = [re.sub(r"\\(.)", r"\1", x[1:]) for x in lines if x.startswith("/")]
    return [x for x in rels if x not in HIDE_ALWAYS and (WORKSPACE / x).is_file()]


def _hide_links(agent: bool = False) -> None:
    """存档前：更新忽略名单。以前已经记进存档的上传文件、联接里的文件，单独存一次把它们从存档里拿掉
    （只改存档，硬盘上的文件不动）。这样之后撤销时 git 不会去删它们。"""
    links = _links()
    if agent:       # 本来太大没存的文件，这一轮被 Agent 压小了：还是不算它新建的，不然一撤销就把你的文件删了
        links = sorted({*links, *_hidden_before()})
    _write_exclude(links)
    specs, gone = [f":(literal){x}" for x in (*HIDE_ALWAYS, *links)], False
    for i in range(0, len(specs), 150):          # 命令行有长度限制：大文件多的时候分几次
        if _git("ls-files", "--", *specs[i:i + 150]).stdout.strip():
            _git("rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", *specs[i:i + 150])
            gone = True
    if gone:
        _git("commit", "-q", "-m", "不再存档：上传的文件、文件夹联接、太大的文件")


def _clear_stale_lock() -> None:
    """存档做到一半程序被强行关掉，会留下 index.lock，之后每次存档、撤销都悄悄失败（2026-12-09 定时审查发现）。
    启动时发现放了两分钟以上的锁就删掉（正常存档几秒就完，不会留这么久）。"""
    lock = GIT_DIR / "index.lock"
    try:
        if lock.exists() and time.time() - lock.stat().st_mtime > 120:
            lock.unlink()
    except OSError:
        pass


def _move_old_repo() -> None:
    """默认文件夹以前的存档（workspace/.git）搬到 .claude-home/snapshots，撤销和历史接着用。
    只搬本程序自己建的（设置里署名是 agent@localhost），你自己建的仓库不动；搬过去以后设置整个换成程序自己的
    （原来那份 Agent 可能动过），钩子也删掉。搬不动就算了，在新地方重新开始存档。"""
    old = WORKSPACE / ".git"
    if CUSTOM_WS or old == GIT_DIR or GIT_DIR.exists() or not (old / "HEAD").is_file():
        return
    try:
        if "agent@localhost" not in (old / "config").read_text(encoding="utf-8", errors="replace"):
            return
        GIT_DIR.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(GIT_DIR))
    except OSError:
        return
    try:
        (GIT_DIR / "config").write_text(SAFE_CONFIG, encoding="utf-8")
        shutil.rmtree(GIT_DIR / "hooks", ignore_errors=True)
        (GIT_DIR / "info" / "attributes").unlink(missing_ok=True)
    except OSError:
        pass
    try:      # 搬过来的文件夹带着原来的标记（沙盒能读）：改成和这里别的存档一样，沙盒不准读写
        import sandbox
        if sandbox.supported():
            sandbox.set_label(GIT_DIR, sandbox.PROTECT_TREE)
    except Exception:  # noqa: BLE001
        pass


def _healthy() -> bool:
    """最新一次存档和文件列表都读得出来。"""
    try:
        if "agent@localhost" not in (GIT_DIR / "config").read_text(encoding="utf-8", errors="replace"):
            return False
    except OSError:
        return False
    return (_git("rev-parse", "--verify", "-q", "HEAD^{tree}").returncode == 0
            and _git("ls-files", "--error-unmatch", "--", ":(literal)does-not-exist").returncode == 1)


def _whole(rev: str) -> bool:
    """这次存档新加的内容都在、都读得出（断电时最后写的几个文件会变成空的）。"""
    if _git("ls-tree", "-r", "-t", rev).returncode:
        return False
    parent = _git("rev-parse", "--verify", "-q", f"{rev}~1").stdout.strip()
    listed = _git("rev-list", "--objects", rev, *([f"^{parent}"] if parent else []))
    if listed.returncode:
        return False
    names = "\n".join(x.split(" ", 1)[0] for x in listed.stdout.splitlines())
    r = subprocess.run(["git", *SAFE_FLAGS, "--git-dir", str(GIT_DIR), "cat-file", "--batch-check"], input=names + "\n",
                       capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode == 0 and "missing" not in r.stdout and not r.stderr.strip()


def _drop_empty_objects() -> int:
    """断电留下的空文件、全是 0 的文件：不删的话，git 以为内容已经存过了，同样的内容再也存不进去。"""
    n = 0
    for d in (GIT_DIR / "objects").glob("[0-9a-f][0-9a-f]"):
        for f in os.scandir(d):
            try:
                with open(f.path, "rb") as fh:
                    if fh.read(1) not in (b"", b"\0"):
                        continue
                os.chmod(f.path, 0o666)
                os.unlink(f.path)
                n += 1
            except OSError:
                continue
    return n


def _repair() -> bool:
    """2026-12-30 实测：断电时存档里只要有一个文件写了一半（编号、文件列表、内容，哪个都一样），之后每次存档、撤销都悄悄失败，
    再也不会好。现在启动时和存档失败时检查，坏了就修：退回最近一次完整的存档；全坏了就把旧的挪到一边，重新开始。
    只动存档，你文件夹里的文件一个也不碰。"""
    global REPAIRED
    head = GIT_DIR / "HEAD"
    try:
        if "agent@localhost" not in (GIT_DIR / "config").read_text(encoding="utf-8", errors="replace"):
            (GIT_DIR / "config").write_text(SAFE_CONFIG, encoding="utf-8")
        heads = GIT_DIR / "refs" / "heads"
        if not (head.exists() and head.read_text(encoding="utf-8", errors="replace").startswith("ref: refs/heads/")):
            names = [f.name for f in heads.iterdir()] if heads.is_dir() else []
            head.write_text(f"ref: refs/heads/{names[0] if names else 'master'}\n", encoding="utf-8")
        branch = GIT_DIR / head.read_text(encoding="utf-8").split(" ", 1)[1].strip()
        (GIT_DIR / "index.lock").unlink(missing_ok=True)
        _drop_empty_objects()
        now = branch.read_text(encoding="utf-8", errors="replace").strip() if branch.exists() else ""
        try:
            log = (GIT_DIR / "logs" / "HEAD").read_text(encoding="utf-8", errors="replace").split("\n")
        except OSError:
            log = []
        tried = [now] + [ln.split(" ")[1] for ln in reversed(log) if re.match(r"[0-9a-f]{40} [0-9a-f]{40} ", ln)]
        good = next((r for r in dict.fromkeys(tried) if re.fullmatch(r"[0-9a-f]{40}", r) and _whole(r)), "")
        if good:
            branch.parent.mkdir(parents=True, exist_ok=True)
            branch.write_text(good + "\n", encoding="utf-8")
            (GIT_DIR / "index").unlink(missing_ok=True)
            _git("reset", "-q", "--mixed", good)
            if _healthy():
                REPAIRED = _t("自动存档上次没写完整（多半是电脑突然关机），已经修好，之后照常存档、照常能撤销。")
                return True
        old = GIT_DIR.with_name(f"{GIT_DIR.name}.broken-{time.strftime('%Y%m%d-%H%M%S')}")
        os.rename(GIT_DIR, old)
    except (OSError, IndexError):
        return False
    _create()
    REPAIRED = _t("以前的自动存档坏了、修不好（多半是电脑突然关机），已经重新开始存档。之前几轮不能再撤销，你的文件没有受影响。")
    return True


def ensure_repo() -> None:
    if not available():
        return
    with _lock:
        _move_old_repo()
        if GIT_DIR.exists():
            _clear_stale_lock()
            _write_exclude(_links())
            if not _healthy():
                _repair()
            return
        _create()


def _create() -> None:
    GIT_DIR.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "--bare", str(GIT_DIR)], capture_output=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _git("config", "core.bare", "false")
    _write_exclude(_links())
    # 只对这个本地仓库生效的署名，不改你电脑的全局 git 设置
    _git("config", "user.name", "Claude Agent")
    _git("config", "user.email", "agent@localhost")
    _git("config", "core.autocrlf", "false")
    _git("add", "-A")
    _git("commit", "-q", "--allow-empty", "-m", "初始快照")


def _dirty() -> bool:
    r = _git("status", "--porcelain", "--ignore-submodules=all")
    return bool(r.stdout.strip()) or r.returncode != 0       # 看不了（存档坏了）：当成有改动，存的时候会发现、修好


def snapshot_user_changes() -> None:
    if not available():
        return
    with _lock:
        _hide_links()
        if _dirty():
            _commit("你的改动（自动存档）")


def _commit(message: str) -> bool:
    """存一次档。没存成、而且是存档自己坏了：修好再存一次。"""
    for again in (True, False):
        _git("add", "-A")
        if _git("commit", "-q", "-m", message).returncode == 0:
            return True
        if not again or _healthy() or not _repair():
            return False
    return False


def snapshot_agent_turn(turn: int, prompt: str) -> bool:
    """agent 改了文件就存档，返回是否有改动。"""
    if not available():
        return False
    with _lock:
        _hide_links(agent=True)
        if not _dirty():
            return False
        title = " ".join(prompt.split())[:50]
        # 看提交成没成功（残留的 index.lock、文件夹里套着别的 git 仓库都会失败）：以前照样说“改了”，
        # 轮次卡片列的是上一次存档的文件，还显示“撤销”
        return _commit(f"{AGENT_TAG} 第{turn}轮：{title}")


def recent_files(since: float, seconds: float = 5.0) -> list[dict]:
    """since 以后新建、改过的文件，新的在前。文件夹太大、没开自动存档时用它：按文件的时间找，不用存档。
    以前这种文件夹里“这一轮做好的文件”一直是空的，验收员也被告知“没有文件改动”（2027-01-02 实际遇到）。
    点开头的文件夹、依赖包、你上传的（uploads）不算；网络盘太慢时最多找 seconds 秒。"""
    out, todo, end = [], [str(WORKSPACE)], time.time() + seconds
    while todo and time.time() < end:
        try:
            with os.scandir(todo.pop()) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if not (e.name.startswith(".") or e.name in SNAPSHOT_SKIP_DIRS or e.is_junction()
                            or os.path.relpath(e.path, WORKSPACE) in HIDE_ALWAYS):
                        todo.append(e.path)
                    continue
                st = e.stat(follow_symlinks=False)
                made = getattr(st, "st_birthtime", st.st_ctime)
                if e.is_file(follow_symlinks=False) and max(made, st.st_mtime) >= since:
                    out.append({"path": os.path.relpath(e.path, WORKSPACE).replace(os.sep, "/"), "add": None, "del": None,
                                "status": "A" if made >= since else "M", "at": round(max(made, st.st_mtime), 1)})
            except OSError:
                continue
    return sorted(out, key=lambda f: -f["at"])


def changed_files(base: str = "", limit: int = 20, first: str = "", since: float = 0.0) -> list[str]:
    """从 base 那次存档以来（加上还没存档的）新建、修改、删除的文件。给 /goal 验收员当证据：它看不到你的硬盘。
    first：目标和汇报的原文，里面提到的文件排在最前面（实测一个目标写了二十多个实验脚本，交付的报告被挤到
    “另外还有 3 个文件”里，验收员看不到它，连着三次判“没完成”）。"""
    if not available() and not since:
        return []
    seen: dict[str, str] = {} if available() else {f["path"]: f["status"] for f in recent_files(since)}
    if seen or not available():
        return _listed(seen, limit, first)
    q = ("-c", "core.quotepath=false")   # 中文文件名原样输出，不转义
    if base:
        for ln in _git(*q, "diff", "--name-status", base, "HEAD").stdout.splitlines():
            parts = ln.split("\t")
            if len(parts) >= 2:
                seen[parts[-1]] = parts[0][:1]
    for ln in _git(*q, "status", "--porcelain", "-uall", "--ignore-submodules=all").stdout.splitlines():
        code, path = ln[:2], ln[3:].strip().strip('"').split(" -> ")[-1]
        seen[path] = "D" if "D" in code else "A" if ("?" in code or "A" in code) else "M"
    if _too_big():      # 太大没存档的：这次存档以来改过的也列上，不然验收看不到（比如录像）
        at = _git("log", "-1", "--format=%ct", base or "HEAD").stdout.strip()
        seen.update({x: "M" for x in big_files(float(at) if at.isdigit() else 0.0)})
    return _listed(seen, limit, first)


def _listed(seen: dict[str, str], limit: int, first: str) -> list[str]:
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


class Undone(str):
    """撤销成功时的提示文字，带个 ok 标记：界面按标记判断成没成功（以前看开头是不是“已撤销”，换了语言就认不出）。"""
    ok = True


def undo_last_agent_turn(expect: str = "") -> str:
    """expect：要撤销的那一轮的存档编号（卡片上记着）。最新存档不是它就不撤：两个窗口各点一次“撤销”时，
    以前第二次会把再上一轮的改动也撤掉，还提示“已撤销这一轮”（2026-12-02 审查实测）"""
    if not available():
        return _t("没装 git，无法撤销。")
    with _lock:
        return _undo(expect)


def _undo(expect: str) -> str:
    _hide_links(agent=True)      # 以前记进存档的联接、上传文件先拿掉（拿掉时会多一次存档，这次就不撤了，免得删到外面的文件）
    head = _git("log", "-1", "--format=%s").stdout.strip()
    if not head.startswith(AGENT_TAG):
        return _t("最近一次存档不是 agent 的改动，没有可撤销的内容。")
    if expect and not _git("rev-parse", "HEAD").stdout.startswith(expect):     # 存档变大后 git 的短编号会变长，只比开头
        return _t("这一轮已经撤销过了，或者之后又有了新的存档，为了不撤错，这次不自动撤销。")
    if not _git("rev-parse", "-q", "--verify", "HEAD~1").stdout.strip():
        return _t("更早的存档已经清理掉了，这一轮不能撤销了。")
    snapshot_user_changes_after_agent = _dirty()
    if snapshot_user_changes_after_agent:
        return _t("你在 agent 改完之后又手动改过文件，为了不丢你的改动，这次不自动撤销。")
    cur = _git("rev-parse", "HEAD").stdout.strip()
    r = _git("reset", "-q", "--hard", "HEAD~1")
    if r.returncode != 0 or _git("rev-parse", "HEAD").stdout.strip() == cur:
        # 2026-12-09 定时审查发现：文件被 Excel、Word 占着时只撤回了一部分，以前照样说“已撤销”，按钮也没了。
        # 现在把文件放回 Agent 改完的样子（撤了一半最乱），告诉你关掉再试，撤销按钮留着
        _git("reset", "-q", "--hard", cur)
        return _t("有文件正被别的程序占用（比如 Excel、Word），这次没有撤销，文件还是 Agent 改完的样子。关掉那些文件后再点一次撤销。")
    return Undone(_t("已撤销：{0}", head[len(AGENT_TAG):].strip()))


def folder_size(path: Path) -> int:
    total, stack = 0, [str(path)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    else:
                        total += e.stat(follow_symlinks=False).st_size
        except OSError:
            continue
    return total


def _delete_tree(path: Path) -> None:
    def fix(func, p, _exc):
        try:
            os.chmod(p, 0o666)
            func(p)
        except OSError:
            pass
    shutil.rmtree(path, onexc=fix)


def storage() -> dict:
    """自动存档占了多少：这个文件夹的、别的文件夹的。"""
    root = GIT_DIR.parent
    mine = other = 0
    for d in (root.iterdir() if root.is_dir() else []):
        size = folder_size(d)
        if d.name.split(".")[0] == GIT_DIR.name:
            mine += size
        else:
            other += size
    return {"mine": mine, "other": other, "saves": int(_git("rev-list", "--count", "HEAD").stdout.strip() or 0) if available() else 0}


def _packed_garbage() -> bool:
    """打成包的内容里有没有已经用不着的（没有就不用重新打包：几个 GB 的视频重新打一次要一分多钟）。"""
    packs = list((GIT_DIR / "objects" / "pack").glob("*.idx"))
    if not packs:
        return False
    used = set(x.split(" ", 1)[0] for x in _git("rev-list", "--objects", "--all", "--indexed-objects").stdout.splitlines())
    for idx in packs:
        for line in _git("verify-pack", "-v", str(idx)).stdout.splitlines() if idx.stat().st_size < 5_000_000 else []:
            if re.match(r"[0-9a-f]{40} ", line) and line[:40] not in used:
                return True
    return False


def clean_up() -> int:
    """从现在的样子重新开始存档：以前每一次的都从硬盘上删掉。返回腾出了多少字节。你文件夹里的文件不动。
    先把现在的样子存一次（设了大小上限的话，太大的文件这时就不存了），再把更早的历史“剪断”（git 的 shallow 记号），
    清掉没人用的内容。"""
    if not available() or not GIT_DIR.exists():
        return 0
    snapshot_user_changes()
    with _lock:
        before = storage()["mine"]
        for d in GIT_DIR.parent.glob(f"{GIT_DIR.name}.broken-*"):      # 修复时挪到一边的坏存档
            _delete_tree(d)
        rev = _git("rev-parse", "-q", "--verify", "HEAD").stdout.strip()
        if not rev:
            return 0
        (GIT_DIR / "shallow").write_text(rev + "\n", encoding="utf-8", newline="\n")
        shutil.rmtree(GIT_DIR / "changes", ignore_errors=True)
        _git("update-ref", "-d", "ORIG_HEAD")
        _git("reflog", "expire", "--expire=now", "--all")
        if _packed_garbage():
            _git("-c", "core.compression=1", "-c", "core.bigFileThreshold=5m", "-c", "pack.threads=4", "repack", "-a", "-d", "-q")
        _git("prune", "--expire=now")
        return max(0, before - storage()["mine"])


def history(n: int = 10) -> str:
    if not available():
        return _t("没装 git。")
    out = _git("log", f"-{n}", "--format=%h  %ad  %s", "--date=format:%m-%d %H:%M").stdout.strip()
    return out or _t("还没有存档。")


def head() -> str:
    """最新存档的编号（git 提交的短哈希）。"""
    if not available():
        return ""
    return _git("rev-parse", "--short", "HEAD").stdout.strip()


def agent_saves(n: int = 300) -> list[tuple[str, float]]:
    """最近 n 次存档里 agent 的那些，新的在前：（编号，时间）。"""
    if not available() or not GIT_DIR.exists():
        return []
    out = []
    for line in _git("log", f"-{n}", "--format=%h%x09%ct%x09%s").stdout.splitlines():
        rev, at, title = (line.split("\t", 2) + ["", ""])[:3]
        if title.startswith(AGENT_TAG) and at.isdigit():
            out.append((rev, float(at)))
    return out


def latest_agent_save() -> str:
    """能撤销的那一次：最新的存档就是 agent 的（之后你没再改过）。不能撤销返回空字符串。"""
    rev = head()
    return rev if any(r == rev for r, _ in agent_saves(1)) else ""


def commit_changes(rev: str = "HEAD") -> list[dict]:
    """某次存档改了哪些文件：路径、增加/删除的行数、状态（A 新建 / M 修改 / D 删除）。
    数行数要把每个文件都读一遍（一次改了上千个文件时要一秒多），存档不会再变：算过的记下来，重新打开对话时直接用。"""
    if not available():
        return []
    kept = GIT_DIR / "changes" / f"{rev}.json" if re.fullmatch(r"[0-9a-f]{7,40}", rev) else None
    if kept:
        try:
            return json.loads(kept.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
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
    if kept and out:
        try:
            kept.parent.mkdir(exist_ok=True)
            kept.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        except OSError:      # 记不下来就下次再算
            pass
    return out


def commit_diff(rev: str, path: str) -> str:
    """某次存档里一个文件的具体改动（diff 文本）。"""
    if not available():
        return ""
    return _git("-c", "core.quotepath=false", "show", "--no-renames", "--no-color", "--format=", rev, "--",
                path).stdout
