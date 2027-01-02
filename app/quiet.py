"""一条命令半天没动静，多半是卡住了（2027-01-02）。

真实例子：Agent 用游戏引擎截图，5 秒就截完了，引擎却没退出；命令设的时限是 15 分钟，这 15 分钟全在干等，
页面上只有一个转圈。这里只看：命令开出来的那些程序还用不用处理器、读不读写东西。都没有，才算没动静。

只用 Windows 自带的接口；查不了（权限不够、不是 Windows）就当成有动静，绝不误报。"""

from __future__ import annotations

import ctypes
import os
import re
import time
from ctypes import wintypes

# 半分钟里平均用处理器不到 30%（一个核），又不读不写：算没动静（隔几秒去网上问一次结果的，每次都有读写，不算）。
# 实测（2027-01-02）：做完了没退出的 Godot 还在空画窗口，占用在 7%–24% 之间跳，读写是 0；真在算的命令占 98% 以上
CPU, IO, SPAN = 0.30, 256, 30.0
GAP = 60.0                         # 两次查看隔了这么久：电脑睡眠过，重新数
WARN, STOP = 300.0, 600.0          # 没动静这么多秒：先说一声；再过这么久没人管就停掉这一步
# 命令自己写了要等的（隔一会儿看一次结果）：不算卡住
WAITS = re.compile(r"\b(start-sleep|sleep|wait-event|timeout\s+/t|ping\s+(-n|127)|choice\s+/t)\b|--watch\b|\bgh\s+\w+\s+watch\b", re.IGNORECASE)
SKIP = {"conhost.exe", "openconsole.exe"}
SHELLS = {"pwsh.exe", "powershell.exe", "cmd.exe", "bash.exe", "sh.exe"}       # 它们等着别的程序时自己也会偶尔读写一点，不算


class _Entry(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("pid", wintypes.DWORD),
                ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                ("parent", wintypes.DWORD), ("pri", wintypes.LONG), ("flags", wintypes.DWORD), ("exe", wintypes.WCHAR * 260)]


class _Io(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("rc", "wc", "oc", "rb", "wb", "ob")]


def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = k.OpenProcess.restype = wintypes.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Entry)]
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k.GetProcessIoCounters.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Io)]
    return k


def _secs(t: wintypes.FILETIME) -> float:
    return ((t.dwHighDateTime << 32) + t.dwLowDateTime) / 1e7


def _look(k, pid: int) -> tuple[float, float, int] | None:
    """一个程序：（什么时候启动的，用了多少秒处理器，读写了多少字节）。看不了返回 None。"""
    h = k.OpenProcess(0x1000, False, pid)            # 只要“查基本信息”的权限
    if not h:
        return None
    try:
        t = [wintypes.FILETIME() for _ in range(4)]
        io = _Io()
        if not k.GetProcessTimes(h, *(ctypes.byref(x) for x in t)) or not k.GetProcessIoCounters(h, ctypes.byref(io)):
            return None
        return _secs(t[0]) - 11644473600, _secs(t[2]) + _secs(t[3]), io.rb + io.wb + io.ob
    finally:
        k.CloseHandle(h)


def track(pid) -> int | None:
    """没开沙盒时也建一个作业，只用来点名：不加任何限制，关掉它程序照常跑，要离开的也准它离开。建不了返回 None。"""
    if os.name != "nt" or not pid:
        return None
    import sandbox
    k = sandbox._k32_jobs()
    job = k.CreateJobObjectW(None, None)
    if not job:
        return None
    lim = sandbox._ExtendedLimit()
    lim.BasicLimitInformation.LimitFlags = 0x800            # JOB_OBJECT_LIMIT_BREAKAWAY_OK
    proc = k.OpenProcess(0x0101, False, int(pid))           # PROCESS_SET_QUOTA | PROCESS_TERMINATE（放进作业要这两样）
    ok = proc and k.SetInformationJobObject(job, 9, ctypes.byref(lim), ctypes.sizeof(lim)) and k.AssignProcessToJobObject(job, proc)
    if proc:
        k.CloseHandle(proc)
    if not ok:
        k.CloseHandle(job)
        return None
    return job


def children(root: int, since: float, job=None) -> dict[int, tuple[float, float, int, str]] | None:
    """root（Claude 程序）下面、since 以后启动的所有程序。有一个看不了就返回 None（说不准的不算没动静）。
    since 用来避开早就开着的：外接工具的服务、浏览器这些不属于这条命令。
    Git Bash 开程序时中间那一层会先退出，光顺着“谁开的谁”往下找会漏，所以把作业里的全算上。"""
    if os.name != "nt" or not root:
        return None
    k = _k32()
    snap = k.CreateToolhelp32Snapshot(2, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return None
    kids: dict[int, list[tuple[int, str]]] = {}
    exes: dict[int, str] = {}
    try:
        e = _Entry()
        e.dwSize = ctypes.sizeof(_Entry)
        more = k.Process32FirstW(snap, ctypes.byref(e))
        while more:
            kids.setdefault(e.parent, []).append((e.pid, e.exe.lower()))
            exes[e.pid] = e.exe.lower()
            more = k.Process32NextW(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    born = _look(k, root)
    if born is None:
        return None
    out: dict[int, tuple[float, float, int, str]] = {}
    todo, seen = [(root, born[0])], {root}
    while todo:
        pid, started = todo.pop()
        for kid, exe in kids.get(pid, []):
            if kid in seen or exe in SKIP:
                continue
            seen.add(kid)
            x = _look(k, kid)
            if x is None:
                return None
            if x[0] < started - 1:                   # 比“父程序”还早：编号被别的程序接着用了，不是它的孩子
                continue
            if x[0] >= since - 2:
                out[kid] = (*x, exe)
            todo.append((kid, x[0]))
    for pid in _in_job(k, job) if job else []:
        if pid in seen or exes.get(pid, "") in SKIP:
            continue
        x = _look(k, pid)
        if x is None:
            return None
        if x[0] >= since - 2:
            out[pid] = (*x, exes.get(pid, ""))
    return out


def _in_job(k, job) -> list[int]:
    """作业里现在有哪些程序。"""
    n = 1024

    class Ids(ctypes.Structure):
        _fields_ = [("assigned", wintypes.DWORD), ("count", wintypes.DWORD), ("pids", ctypes.c_size_t * n)]
    k.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    ids = Ids()
    if not k.QueryInformationJobObject(job, 3, ctypes.byref(ids), ctypes.sizeof(ids), None):
        return []
    return [int(p) for p in ids.pids[:ids.count]]


class Watch:
    """盯一条命令。look() 隔一阵叫一次，返回已经多少秒没动静（0 = 有动静，或者说不准）。
    没有作业就不看：说不准的时候宁可不说，也不把正在干活的当成卡住。"""

    def __init__(self, root: int, since: float, job=None):
        self.root, self.since, self.job = root, since, job
        self.last: dict[int, tuple[float, float, int, str]] | None = None
        self.at = self.quiet = 0.0
        self.hist: list[tuple[float, float]] = []       # 最近半分钟：（什么时候，一共用了多少秒处理器）

    def look(self) -> float:
        now, cur = time.time(), children(self.root, self.since, self.job)
        prev, was, self.last, self.at = self.last, self.at, cur, now
        cpu = sum(x[1] for x in (cur or {}).values())
        if not self.job or not cur or prev is None or set(cur) != set(prev) or not 0 < now - was < GAP:     # 有程序刚开、刚关：有动静
            self.hist, self.quiet = [(now, cpu)], 0.0
            return 0.0
        self.hist.append((now, cpu))
        while len(self.hist) > 2 and now - self.hist[1][0] >= SPAN:
            self.hist.pop(0)
        work = [p for p in cur if cur[p][3] not in SHELLS] or list(cur)
        io = sum(cur[p][2] - prev[p][2] for p in work)
        if io > IO or cpu - self.hist[0][1] > CPU * (now - self.hist[0][0]):
            self.quiet = 0.0
            return 0.0
        self.quiet = self.quiet or was
        return now - self.quiet

    def stop(self) -> int:
        """停掉这条命令开出来的程序（只停它的，Claude 程序、外接工具都不动）。返回停了几个。"""
        k, n = _k32(), 0
        for pid in children(self.root, self.since, self.job) or {}:
            h = k.OpenProcess(0x1001, False, pid)
            if not h:
                continue
            try:
                n += bool(k.TerminateProcess(h, 1))
            finally:
                k.CloseHandle(h)
        return n
