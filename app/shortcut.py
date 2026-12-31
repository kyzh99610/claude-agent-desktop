"""桌面图标的名字：中文界面叫“远航”，别的语言叫“Farsail”（窗口里、说明书里也是这么叫的）。
1.3.7 及更早的版本叫“Claude 助手”/“Claude Helper”：自动更新上来的，第一次打开时把图标换成新名字。"""
from __future__ import annotations

import os
from pathlib import Path

NAMES = ("远航.lnk", "Farsail.lnk")
OLD = ("Claude 助手.lnk", "Claude Helper.lnk")


def desktop_dir() -> Path | None:
    """你的桌面文件夹（可能被 OneDrive 挪到别处）；问不到就 None。"""
    if os.name != "nt":
        return None
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    ok = ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0      # 0x10：桌面上的文件所在的文件夹
    return Path(buf.value) if ok and buf.value else None


def refresh_icons() -> None:
    """图标的图案也换了：请 Windows 重新读一次，不然桌面上可能还是记着的旧图案。"""
    if os.name == "nt":
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x1000, None, None)      # SHCNE_ASSOCCHANGED，SHCNF_FLUSH


def path_for(desktop: Path, lang: str) -> Path:
    """桌面上已经有其中一个就用它，不再多放一个。"""
    names = NAMES if lang.startswith("zh") else NAMES[::-1]
    return next((desktop / n for n in names if (desktop / n).exists()), desktop / names[0])


def rename_old(desktop: Path, lang: str, root: Path) -> Path | None:
    """把改名以前的图标换成新名字。只动打开这个程序文件夹的那一个；已经有新名字的图标就什么都不做。"""
    new = path_for(desktop, lang)
    if new.exists():
        return None
    mine = str(root / "app" / "gui.py").lower()
    for name in OLD:
        try:
            raw = (desktop / name).read_bytes()
            # 快捷方式里按 UTF-16 存着要打开的程序，前面的内容长短不定：两种对齐都看
            if any(mine in raw[i:].decode("utf-16-le", "ignore").lower() for i in (0, 1)):
                (desktop / name).rename(new)
                refresh_icons()
                return new
        except OSError:
            continue
    return None
