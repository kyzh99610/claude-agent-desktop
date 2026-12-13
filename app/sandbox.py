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
    """低级别的程序（沙盒里的 Agent）不准读写这个文件。不支持（不是 Windows）、文件不在时什么也不做。"""
    if supported() and Path(path).exists():
        set_label(path, PROTECT)


def write_protected(path, text: str) -> None:
    """写一个存密钥的文件，从头到尾都不让低级别的程序读到：先建空文件、打上标记，再写内容、换过去。
    （以前 .env 先写临时文件再改名，新文件不带标记，沙盒里就能读到）"""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(b"")
    if supported():
        set_label(tmp, PROTECT)
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)          # 改名时文件的安全标记跟着走


def bundled_cli() -> Path:
    import claude_agent_sdk
    return Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude.exe"


def agent_cli(home: Path) -> Path:
    """Claude 程序的一份副本，文件上打“低级别”标记：助手照常启动它，Windows 自动让它（和它跑的所有命令）在低级别运行。"""
    src, dst = bundled_cli(), home / "agent-bin" / "claude.exe"
    st = src.stat()
    if not dst.exists() or (dst.stat().st_size, int(dst.stat().st_mtime)) != (st.st_size, int(st.st_mtime)):
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name("claude.exe.new")
        shutil.copy2(src, tmp)         # copy2 连修改时间一起复制：下次比较大小和时间就知道要不要更新
        try:
            os.replace(tmp, dst)
        except OSError:
            if not dst.exists():       # 旧的正在用、换不掉：先用旧的，下次再换
                raise
            tmp.unlink(missing_ok=True)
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


def prepare(*, root: Path, home: Path, workspaces: list[Path], secrets: list[Path],
            user_secrets: list[Path] | None = None, log=print) -> dict:
    """打好所有标记，准备好低级别的 Claude 程序。第一次要把工作文件夹里已有的文件都改一遍（大文件夹要几十秒），
    之后只在换了新文件夹时才做；存密钥的文件每次启动都再标一遍（便宜）。返回 STATE。"""
    STATE.update(ok=False, problem="", cli="", tmp="", warnings=[])
    if supported() and user_secrets:
        STATE["warnings"] = protect_user_secrets(user_secrets, log)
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
