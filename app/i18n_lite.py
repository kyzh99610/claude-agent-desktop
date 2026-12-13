"""界面语言的精简版：只用 Python 自带的库。

给 check_setup.py（环境检查）和 install_extras.py（安装附加工具）用：它们在依赖包可能还没装好时就要能跑，
不能导入 common.py（它要 python-dotenv）。规则和 common.py 一样：.env 里的 LANGUAGE（zh / en），
没设过跟 Windows 的显示语言走；英文对照表是同一份 app/i18n_en.json。"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

APP = Path(__file__).resolve().parent
LANGS = ("zh", "en")


def _system_lang() -> str:
    try:
        import ctypes
        return "zh" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x04 else "en"
    except Exception:  # noqa: BLE001
        return "zh"


def _env_lang() -> str:
    forced = os.environ.get("CLAUDE_UI_LANG", "").strip().lower()
    if forced in LANGS:
        return forced
    try:
        for line in (APP.parent / ".env").read_text(encoding="utf-8-sig").splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip() == "LANGUAGE":
                v = v.split("#")[0].strip().strip("'\"").lower()
                if v in LANGS:
                    return v
    except OSError:
        pass
    return _system_lang()


UI_LANG = _env_lang()
_EN: dict | None = None
# 英文的单复数：“1 files” → “1 file”（只认这些词，$1、11 不算）
_ONE_RE = re.compile(r"(^|[^\d.,$])1 (step|tool call|call|file|chat|item|time|request|record|day|hour|minute|second|turn|token|round|reviewer|checker|check|place|change|folder|skill|tool|message|line|error|session|goal|helper|problem|issue|finding|server|row|attempt|question|task|part|page|result)s\b")


def _t(key: str, *args) -> str:
    global _EN
    if UI_LANG == "en":
        if _EN is None:
            try:
                _EN = json.loads((APP / "i18n_en.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                _EN = {}
        tr = _EN.get(key)
        if tr:
            try:
                return _ONE_RE.sub(r"\g<1>1 \g<2>", tr.format(*args)) if args else tr
            except (IndexError, KeyError, ValueError):
                pass
    return key.format(*args) if args else key
