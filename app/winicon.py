"""任务栏图标：窗口是借 Edge / Chrome 开的，它只拿网页的小图标（150% 缩放时 24 像素）放大一倍交给任务栏，
看着发糊（2026-12-31 用户截图发现）。这里把 icon.ico 里大小正好的那张直接交给窗口。
窗口标题每变一次，浏览器都会换回它自己那张，所以要隔一会儿看一眼（gui.py 每秒一次，一次不到 1 毫秒）。"""
from __future__ import annotations

import os
from pathlib import Path

ICON = Path(__file__).resolve().parent / "gui" / "icon.ico"
NAMES = ("远航", "遠航", "Farsail")        # 页面标题总以这个结尾；从对话里点开的普通网页不是，不去动它的图标
_loaded: dict[int, int] = {}               # 像素大小 → 图标句柄（这个进程退出时 Windows 会收回）
_api = None


def _user32():
    global _api
    if _api is None:
        import ctypes
        from ctypes import wintypes as w
        u = ctypes.WinDLL("user32")
        u.FindWindowExW.restype, u.FindWindowExW.argtypes = w.HWND, [w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR]
        u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        u.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
        u.IsWindowVisible.argtypes = u.GetDpiForWindow.argtypes = [w.HWND]
        u.LoadImageW.restype = ctypes.c_void_p
        u.LoadImageW.argtypes = [w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT]
        u.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT,
                                          ctypes.POINTER(ctypes.c_size_t)]
        _api = u
    return _api


def windows(profile: Path) -> list[int]:
    """用这个窗口配置开着的、我们自己的窗口。浏览器会留一个看不见的窗口，名字就是配置文件夹的路径，靠它认出是哪个进程。"""
    import ctypes
    from ctypes import wintypes as w
    u = _user32()
    holder = u.FindWindowExW(w.HWND(-3), None, "Chrome_MessageWindow", str(profile))      # -3：只在看不见的消息窗口里找
    if not holder:
        return []
    pid = w.DWORD()
    u.GetWindowThreadProcessId(holder, ctypes.byref(pid))
    found: list[int] = []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(hwnd, _):
        owner = w.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid.value and u.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(1024)
            u.GetWindowTextW(hwnd, title, 1024)
            if title.value.endswith(NAMES):
                found.append(hwnd)
        return True

    u.EnumWindows(each, 0)
    return found


def _icon(px: int) -> int:
    if px not in _loaded:
        _loaded[px] = _user32().LoadImageW(None, str(ICON), 1, px, px, 0x10) or 0          # 1：图标；0x10：从文件读
    return _loaded[px]


def refresh(profile: Path) -> int:
    """图标不是我们那张的窗口，换成清晰的。返回换了几个；不是 Windows、没有窗口、窗口没反应时什么都不做。"""
    if os.name != "nt":
        return 0
    import ctypes
    u, changed = _user32(), 0

    def send(hwnd, msg, which, value=0):
        out = ctypes.c_size_t()
        ok = u.SendMessageTimeoutW(hwnd, msg, which, value, 2, 300, ctypes.byref(out))      # 2：窗口卡住就不等
        return out.value if ok else None

    for hwnd in windows(profile):
        dpi = u.GetDpiForWindow(hwnd) or 96
        big, small = _icon(round(32 * dpi / 96)), _icon(round(16 * dpi / 96))
        now = send(hwnd, 0x7F, 1)                      # 问它现在用的大图标
        if not big or now is None or now == big:
            continue
        send(hwnd, 0x80, 1, big)                       # 大图标：任务栏、Alt+Tab
        if small:
            send(hwnd, 0x80, 0, small)
        changed += 1
    return changed
