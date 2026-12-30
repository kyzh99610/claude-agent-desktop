"""Windows 安全沙盒：Claude 程序和 Agent 跑的所有命令都在“低完整性级别”下运行（浏览器沙盒用的同一个机制，不用管理员权限）。

为什么要它（2026-12-02 用户：“怎么老能变着法子的读到我的 api key，严查！”）：
Agent 跑命令用的就是你的 Windows 账号。以前的防线是“看命令文字像不像在读 key”，换个写法、写个小程序就能绕过；
同一个账号的程序还能直接读出别的程序内存里的 key（实测）。这些靠检查文字永远堵不完。

现在由 Windows 来挡：
- 低级别的程序不准读、写打了“普通级别 + 不准低级别读”标记的文件（.env、界面口令、存档用的 git），换什么写法都被系统拒绝；
- 低级别的程序打不开普通级别程序的内存（助手后台里有 key）；
- 低级别的程序只能往打了“低级别”标记的文件夹里写（工作文件夹、Claude 程序自己的配置文件夹），程序文件夹改不了；
- Claude 程序本身也不拿真 key：真 key 只在助手后台，由本机转发（keyproxy.py）替它加上。
实测（scratchpad lowil_feasibility.py / lowil_prototype.py）：Python 和各种库、联网、PowerShell、Claude 程序都正常；
Git Bash（msys）在低级别下起不来，所以沙盒里改用 PowerShell 跑命令。
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import sys
from ctypes import wintypes
from pathlib import Path
from common import _t

PROTECT = "S:(ML;;NRNWNX;;;ME)"          # 普通级别：低级别的程序不准读、写、运行
PROTECT_TREE = "S:(ML;OICI;NRNWNX;;;ME)"  # 同上，连里面的文件一起
READ_ONLY_TREE = "S:(ML;OICI;NW;;;ME)"    # 普通级别：低级别的程序能读，不能写（存档用的 .git）
LOW_TREE = "S:(ML;OICI;NW;;;LW)"          # 低级别：沙盒里的程序能写（工作文件夹、Claude 程序的配置文件夹）
LOW_FILE = "S:(ML;;NW;;;LW)"              # 程序文件打这个：不管谁启动，它都在低级别运行

LABEL_SECURITY_INFORMATION = 0x10


SE_FILE_OBJECT = 1
MARK_VERSION = 1

STATE = {"ok": False, "problem": _t("还没准备"), "cli": "", "tmp": ""}


def supported() -> bool:
    return sys.platform == "win32"


def _api():
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    adv.GetSecurityDescriptorSacl.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL),
                                              ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL)]
    adv.SetNamedSecurityInfoW.argtypes = [wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p,
                                          ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    adv.SetNamedSecurityInfoW.restype = wintypes.DWORD
    adv.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
                                          ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    adv.GetNamedSecurityInfoW.restype = wintypes.DWORD
    adv.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR), ctypes.c_void_p]
    k32.LocalFree.argtypes = [ctypes.c_void_p]
    return adv, k32


def set_label(path, sddl: str) -> None:
    """给文件或文件夹打完整性标记。文件夹的标记带 OICI 时会传给里面已有和以后新建的文件。
    只改标记本身（LABEL_SECURITY_INFORMATION）：加“不继承上一层”的开关要管理员权限（实测错误 1314），
    所以单独标过的项要在上一层打完以后再标一遍（prepare 里这样做了）。"""
    adv, k32 = _api()
    sd = ctypes.c_void_p()
    if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(sd), None):
        raise OSError(ctypes.get_last_error(), _t("安全标记写法不对"))
    try:
        present, defaulted, sacl = wintypes.BOOL(), wintypes.BOOL(), ctypes.c_void_p()
        adv.GetSecurityDescriptorSacl(sd, ctypes.byref(present), ctypes.byref(sacl), ctypes.byref(defaulted))
        err = adv.SetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, LABEL_SECURITY_INFORMATION, None, None, None, sacl)
        if err:
            raise OSError(err, _t('给 {0} 设置安全标记失败（错误 {1}）', path, err))
    finally:
        k32.LocalFree(sd)


def get_label(path) -> str:
    """文件现在的完整性标记（SDDL 写法，比如 S:(ML;;NRNWNX;;;ME)）；没有显式标记时是空字符串（等于普通级别、只防写）。"""
    adv, k32 = _api()
    sd = ctypes.c_void_p()
    err = adv.GetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, LABEL_SECURITY_INFORMATION, None, None, None, None, ctypes.byref(sd))
    if err:
        raise OSError(err, _t('读 {0} 的安全标记失败', path))
    try:
        s = wintypes.LPWSTR()
        adv.ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, LABEL_SECURITY_INFORMATION, ctypes.byref(s), None)
        text = s.value or ""
        k32.LocalFree(s)
        return text
    finally:
        k32.LocalFree(sd)


def protect(path) -> None:
    """低级别的程序（沙盒里的 Agent）不准读写这个文件（文件夹连里面的一起）。不支持（不是 Windows）、不在时什么也不做。"""
    if supported() and Path(path).exists():
        set_label(path, PROTECT_TREE if Path(path).is_dir() else PROTECT)


def private_dir(path) -> Path:
    """建一个沙盒里的程序读不到、写不了、删不掉也改不了名的文件夹（放口令、窗口的浏览器配置）。
    它的上一层必须是普通级别（程序文件夹）：放在沙盒能写的文件夹里，里面的文件照样能被删掉换掉（2026-12-13 实测）。"""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    if supported():
        set_label(path, PROTECT_TREE)
    return path


def write_protected(path, text: str) -> None:
    """写一个存密钥的文件，从头到尾都不让低级别的程序读到：先建空文件、打上标记，再写内容、换过去。
    （以前 .env 先写临时文件再改名，新文件不带标记，沙盒里就能读到）"""
    path = Path(path)
    # 临时文件每次随机起名、必须是新建的：以前固定叫 xxx.tmp，有人先建好它并开着，就能在写进内容后读到（2026-12-13 安全测试）
    tmp = path.with_name(f"{path.name}.{os.urandom(6).hex()}.tmp")
    with open(tmp, "xb"):
        pass
    if supported():
        set_label(tmp, PROTECT)
    with open(tmp, "r+b") as f:
        f.write(text.encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())       # 先真的写到硬盘再换过去：不然正好断电时，换上去的可能是一份空文件（key 就没了）
    os.replace(tmp, path)          # 改名时文件的安全标记跟着走


class _BasicLimit(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]


class _ExtendedLimit(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BasicLimit), ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


KILL_ON_JOB_CLOSE = 0x2000
# 不准读、写剪贴板，不准改系统设置、显示设置，不准切换桌面、注销关机
UI_LIMITS = 0x2 | 0x4 | 0x8 | 0x10 | 0x40 | 0x80


def _k32_jobs():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    return k32


def contain(pid) -> int | None:
    """把沙盒里的 Claude 程序放进一个“作业”（Windows job object）：它以后启动的所有程序都在里面，
    关掉这个作业（release，对话结束、换对话、助手退出时）就全部结束，Agent 留在后台的程序不会一直跑下去；
    里面的程序也读不了、改不了剪贴板（以前沙盒里能读到剪贴板：你复制 key 准备粘贴到设置里时，留在后台的程序能截走，
    2026-12-13 安全测试实测）。放不进去时返回 None（照常运行，只是少了这一层）。"""
    if not supported() or not pid:
        return None
    k32 = _k32_jobs()
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None
    try:
        ext = _ExtendedLimit()
        ext.BasicLimitInformation.LimitFlags = KILL_ON_JOB_CLOSE
        ui = wintypes.DWORD(UI_LIMITS)
        if not (k32.SetInformationJobObject(job, 9, ctypes.byref(ext), ctypes.sizeof(ext))
                and k32.SetInformationJobObject(job, 4, ctypes.byref(ui), ctypes.sizeof(ui))):
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject")
        proc = k32.OpenProcess(0x0100 | 0x0001, False, int(pid))     # PROCESS_SET_QUOTA | PROCESS_TERMINATE
        if not proc:
            raise OSError(ctypes.get_last_error(), "OpenProcess")
        try:
            if not k32.AssignProcessToJobObject(job, proc):
                raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject")
        finally:
            k32.CloseHandle(proc)
        return job
    except OSError:
        k32.CloseHandle(job)
        raise


def release(job) -> None:
    """关掉 contain 建的作业：里面还在跑的程序（Agent 留在后台的）全部结束。"""
    if job:
        _k32_jobs().CloseHandle(job)


def bundled_cli() -> Path:
    import claude_agent_sdk
    return Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude.exe"


_HASHES: dict = {}


def _sha256(p: Path, cache: bool = False) -> str:
    """文件内容的 sha256。cache：程序自带的那份按（路径、大小、修改时间）记住，不用每次都算（三百多 MB）"""
    st = p.stat()
    key = (str(p), st.st_size, st.st_mtime_ns)
    if cache and key in _HASHES:
        return _HASHES[key]
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if cache:
        _HASHES[key] = h.hexdigest()
    return h.hexdigest()


def agent_cli(home: Path) -> Path:
    """Claude 程序的一份副本，文件上打“低级别”标记：助手照常启动它，Windows 自动让它（和它跑的所有命令）在低级别运行。"""
    src, dst = bundled_cli(), home / "agent-bin" / "claude.exe"
    # 比内容（sha256），不只比大小和修改时间：agent-bin 在沙盒能写的地方，Agent 能换成一个大小、时间都一样的假程序，
    # 下次启动时助手就把它当 Claude 程序跑、key 转发也认它（2026-12-13 定时审查发现）
    if not dst.exists() or _sha256(dst) != _sha256(src, cache=True):
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name("claude.exe.new")
        shutil.copy2(src, tmp)
        try:
            os.replace(tmp, dst)
        except OSError:
            # 旧的正在用、盖不掉：以前先接着用旧的，可旧的可能就是被换过的假程序。正在运行的程序能改名：
            # 先把它挪开再放新的；还不行就报错（沙盒没准备好，不启动），不用一个对不上的程序（2026-12-13 定时审查发现）
            old = dst.with_name(f"claude.exe.old-{os.getpid()}-{int.from_bytes(os.urandom(4), 'big')}")
            try:
                os.replace(dst, old)
                os.replace(tmp, dst)
            except OSError:
                tmp.unlink(missing_ok=True)
                raise
        for stale in dst.parent.glob("claude.exe.old-*"):
            try:
                stale.unlink()             # 以前挪开的旧副本：不在运行了就删掉
            except OSError:
                pass
    set_label(dst, LOW_FILE)
    return dst


def protect_user_secrets(paths: list[Path], log=print) -> list[str]:
    """你电脑上别的存密钥的地方（~/.ssh、~/.aws、~/.claude……，用户 2026-12-02 同意加的）：沙盒不准读写。
    文件夹连里面的文件一起标，以后新建的也自动带上；不存在的跳过（以后出现了，下次启动时再标）。
    这些在程序文件夹外面，标不上（比如个别文件被别的程序锁着）只记一笔，不影响沙盒本身。返回标不上的。"""
    failed = []
    for p in paths:
        try:
            if p.is_dir():
                set_label(p, PROTECT_TREE)
            elif p.is_file():
                set_label(p, PROTECT)
        except OSError as e:
            failed.append(f"{p}（{e}）")
            log(f"sandbox: could not protect {p}: {e!r}")
    return failed


def protected(path) -> bool:
    """这个文件夹自己已经带着“低级别不准读写、往里传”的标记（PROTECT_TREE；Windows 会把写法整理成 NWNRNX）。"""
    label = get_label(path)
    return "ML;OICI;" in label and ";ME)" in label and "NR" in label and "NW" in label


def protect_app_data(paths: list[Path], log=print, on: bool = True) -> list[str]:
    """浏览器、聊天软件这些存登录状态的大文件夹（common.SANDBOX_APP_DATA）：整个标成沙盒不准读写。
    动辄几万个文件，每次都标一遍太慢：文件夹自己已经带着标记就跳过（里面新建的文件自动带上），没有才整个标一遍（第一次几秒）。
    on=False（设置里关掉了）：把标过的撤掉（里面的文件一起）。返回标不上 / 撤不掉的（比如个别文件被锁着，只记一笔）。"""
    failed = []
    for p in paths:
        try:
            if not p.is_dir() or protected(p) == on:
                continue
            log(f"sandbox: {'protecting' if on else 'unprotecting'} {p}")
            set_label(p, PROTECT_TREE if on else "S:")
        except OSError as e:
            failed.append(f"{p}（{e}）")
            log(f"sandbox: could not {'protect' if on else 'unprotect'} {p}: {e!r}")
    return failed


def prepare(*, root: Path, home: Path, workspaces: list[Path], secrets: list[Path],
            user_secrets: list[Path] | None = None, app_data: list[Path] | None = None, app_data_on: bool = True,
            log=print) -> dict:
    """打好所有标记，准备好低级别的 Claude 程序。第一次要把工作文件夹里已有的文件都改一遍（大文件夹要几十秒），
    之后只在换了新文件夹时才做；存密钥的文件每次启动都再标一遍（便宜）。返回 STATE。"""
    STATE.update(ok=False, problem="", cli="", tmp="", warnings=[])
    if supported() and user_secrets:
        STATE["warnings"] = protect_user_secrets(user_secrets, log)
    if supported() and app_data:
        STATE["warnings"] += protect_app_data(app_data, log, on=app_data_on)
    if not supported():
        STATE["problem"] = _t("不是 Windows，没有这种沙盒")
        return STATE
    try:
        mark_file = home / "sandbox.json"
        try:
            done = json.loads(mark_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            done = {}
        if done.get("version") != MARK_VERSION:
            done = {"version": MARK_VERSION, "low": []}
        # 1. 先把不让沙盒碰的标好。下面第 2 步给上一层打“低级别”往下传时，单独标过的保留自己的（实测 scratchpad label_order.py）
        snaps = home / "snapshots"
        snaps.mkdir(parents=True, exist_ok=True)

        def guard_items():
            set_label(snaps, PROTECT_TREE)                 # 你自己的文件夹的存档（git）：沙盒不准读写
            for ws in workspaces:
                if (ws / ".git").is_dir():
                    set_label(ws / ".git", READ_ONLY_TREE)  # 默认文件夹的存档：沙盒能读不能写（防它往 git 设置里塞程序让助手去跑）
            for p in secrets:
                protect(p)
        guard_items()
        # 2. 沙盒能写的地方：Claude 程序的配置文件夹（对话记录、方案草稿）和工作文件夹
        for p in [home, *workspaces]:
            key = str(p.resolve()).lower()
            if key in done["low"] and "(ML;OICI;NW;;;LW)" in get_label(p):
                continue
            log(f"sandbox: labelling {p} (first time, may take a while)")
            set_label(p, LOW_TREE)
            done["low"] = [x for x in done["low"] if x != key] + [key]
        guard_items()                                      # 保险起见再标一遍（便宜）
        tmp = home / "agent-tmp"
        tmp.mkdir(exist_ok=True)
        STATE["cli"] = str(agent_cli(home))
        STATE["tmp"] = str(tmp)
        mark_file.write_text(json.dumps(done, ensure_ascii=False), encoding="utf-8")
        STATE["ok"] = True
    except Exception as e:  # noqa: BLE001
        STATE["problem"] = _t('安全沙盒没准备好：{0}', e)
        log(f"sandbox prepare failed: {e!r}")
    return STATE
