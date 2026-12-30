"""没做完的事随时记在磁盘上：电脑死机、断电、程序被强制关掉以后，重新打开还能接着做。

2026-12-30：一个目标常常要跑几小时。以前中途死机一次，目标、预算、排着的任务全没了，重新打开时一句提示也没有，
只能自己去左边翻是哪个对话、再把整段目标重发一遍。

- 干活时每 10 秒记一次：在做哪个对话、什么目标、花了多少、后面还排着什么。正常做完就删掉。
- 启动时还在，就是上次没做完：界面上问你要不要接着做（不自动开始，免得一开机就花钱）。
- 断网、服务器繁忙停下的（gui.Runner.hold）也记在这里：等的时候电脑关了，照样接得上。

每个工作文件夹一份，放在沙盒读不到也写不了的 .claude-private 里。
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import common
import sandbox

FOLDER = common.PRIVATE / "unfinished"
VERSION = 1


def path() -> Path:
    return FOLDER / (hashlib.sha1(str(common.WORKSPACE).lower().encode("utf-8")).hexdigest()[:12] + ".json")


def save(data: dict) -> bool:
    try:
        FOLDER.mkdir(parents=True, exist_ok=True)
        sandbox.write_protected(path(), json.dumps({**data, "v": VERSION}, ensure_ascii=False))
        return True
    except (OSError, TypeError, ValueError):
        return False


def clear() -> None:
    try:
        path().unlink(missing_ok=True)
    except OSError:
        pass


def alive(pid) -> bool:
    """这个编号的进程还在、而且是 Python（编号会被别的程序重新用，所以还要看名字）。"""
    if os.name != "nt" or not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or pid == os.getpid():
        return False
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32")
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    k32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code, size, name = wintypes.DWORD(), wintypes.DWORD(1024), ctypes.create_unicode_buffer(1024)
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:      # 259 = 还在运行
            return False
        return bool(k32.QueryFullProcessImageNameW(h, 0, name, ctypes.byref(size))) and "python" in Path(name.value).name.lower()
    finally:
        k32.CloseHandle(h)


def _money(v) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 1e6 else 0.0


def load() -> dict | None:
    """上次没做完的事；没有、读不出、版本不对都返回 None。只留认识的内容，类型不对的当没有。"""
    try:
        d = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return _clean(d) if isinstance(d, dict) and d.get("v") == VERSION else None


def _clean(d, depth: int = 0) -> dict | None:
    if not isinstance(d, dict) or depth > 3:
        return None
    if d.get("kind") == "running" and alive(d.get("pid")):      # 另一个后台还在跑它（比如太忙、没回应这边的问话）
        return None
    goal, turn = d.get("goal"), d.get("turn")
    if not (isinstance(goal, dict) and isinstance(goal.get("text"), str) and goal["text"].strip()):
        goal = None
    if not (isinstance(turn, dict) and isinstance(turn.get("plan") or turn.get("prompt"), str)):
        turn = None
    if goal:
        goal = {**goal, "spent": _money(goal.get("spent")), "budget": _money(goal.get("budget"))}
    return {
        "kind": str(d.get("kind") or ""), "sid": str(d.get("sid") or ""), "title": str(d.get("title") or ""),
        "at": _time(d.get("at")),
        "goal": goal, "turn": turn, "why": str(d.get("why") or ""),
        "queue": [q for q in d.get("queue") or [] if isinstance(q, dict) and isinstance(q.get("text"), str)
                  and isinstance(q.get("files", []), list)],
        "queue_run": d["queue_run"] if isinstance(d.get("queue_run"), list) else None,
        "model": str(d.get("model") or ""), "before": str(d.get("before") or "") or None, "effort": str(d.get("effort") or ""),
        "live": _money(d.get("live")), "tries": 0, "total": int(_money(d.get("total"))), "next": 0.0,
        "older": _clean(d.get("older"), depth + 1),      # 更早一件没接着做的（上次问你时没点，又开始了新的，结果又断了）
    }


def _time(v) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < 1e11 else 0.0
