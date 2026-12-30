"""界面语言（2026-12-12）：多语言，默认跟 Windows 的显示语言走，可以在 设置 → 外观 里手动选。

只用 Python 自带的库：check_setup.py（环境检查）、install_extras.py（安装附加工具）、chat.py / batch.py 在依赖包
可能还没装好时就要能显示提示，不能先导入 common.py（它要 python-dotenv）。common.py 也从这里拿语言列表和查表的办法。

- 中文（简体）是原文：源码里的中文就是查表的键，原样显示，不查表。
- 其他语言按 app/i18n/<语言>.json 查；这一句没翻的，退回英文（app/i18n/en.json），英文也没有才显示中文。
- .env 里 LANGUAGE 写了某个语言就用它；空着或写 auto 就跟系统（像 Samsung Magician 那样自适应）。"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

APP = Path(__file__).resolve().parent
DICT_DIR = APP / "i18n"

# 支持的语言：代码 → 用这种语言自己写的名字（设置里的下拉框就这么显示，像 Steam 安装包选语言那样）
LANG_NATIVE = {"zh": "简体中文", "zh-TW": "繁體中文", "en": "English", "ja": "日本語", "ko": "한국어",
               "es": "Español", "fr": "Français", "de": "Deutsch", "ru": "Русский", "pt": "Português (Brasil)"}
LANGS = tuple(LANG_NATIVE)
# 告诉模型“用户读什么语言”时用的英文名；改中文提示词里“用简体中文回答”时用的中文名
LANG_ENGLISH = {"zh": "Simplified Chinese", "zh-TW": "Traditional Chinese", "en": "English", "ja": "Japanese",
                "ko": "Korean", "es": "Spanish", "fr": "French", "de": "German", "ru": "Russian", "pt": "Brazilian Portuguese"}
LANG_ZH = {"zh": "简体中文", "zh-TW": "繁体中文", "en": "英文", "ja": "日语", "ko": "韩语", "es": "西班牙语",
           "fr": "法语", "de": "德语", "ru": "俄语", "pt": "巴西葡萄牙语"}
_LOWER = {k.lower(): k for k in LANGS}

# 英文的单复数：“1 files” → “1 file”（只认这些词，$1、11 不算）
_ONE_RE = re.compile(r"(^|[^\d.,$])1 (step|tool call|call|file|chat|item|time|request|record|day|hour|minute|second"
                     r"|turn|token|round|reviewer|checker|check|place|change|folder|skill|tool|message|line|error"
                     r"|session|goal|helper|problem|issue|finding|server|row|attempt|question|task|part|page|result|snapshot)s\b")


def match_lang(name: str) -> str:
    """系统的区域名（zh-CN、zh-TW、ja-JP、pt-BR……）→ 支持的语言；不支持的用英文。"""
    n = (name or "").replace("_", "-").strip().lower()
    if n.startswith("zh"):
        return "zh-TW" if any(t in n for t in ("-tw", "-hk", "-mo", "hant")) else "zh"
    base = n.split("-")[0]
    return base if base in LANGS else "en"


def system_lang() -> str:
    """Windows 的显示语言（不是“区域格式”）。读不到时用中文（本程序原来的样子）。"""
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        buf = ctypes.create_unicode_buffer(85)
        if k32.LCIDToLocaleName(k32.GetUserDefaultUILanguage(), buf, 85, 0):
            return match_lang(buf.value)
    except Exception:  # noqa: BLE001  （不是 Windows）
        pass
    return "zh"


def normalize(value) -> str:
    """设置里的写法 → 语言代码；空的、auto、不认识的都返回 ""（= 跟系统）。"""
    return _LOWER.get(str(value or "").strip().lower(), "")


def read_env_setting(env_file) -> str:
    """.env 里 LANGUAGE 的值（规范成语言代码；没写、写 auto 返回 ""）。不用 dotenv：依赖包没装好时也要能读。"""
    try:
        for line in Path(env_file).read_text(encoding="utf-8-sig").splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip() == "LANGUAGE":
                return normalize(v.split("#")[0].strip().strip("'\""))
    except OSError:
        pass
    return ""


def env_lang(env_file=None) -> str:
    forced = normalize(os.environ.get("CLAUDE_UI_LANG", ""))      # 测试用：固定语言
    if forced:
        return forced
    return read_env_setting(env_file or APP.parent / ".env") or system_lang()


def load_dict(lang: str) -> dict:
    try:
        return json.loads((DICT_DIR / f"{lang}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def lookup(lang: str, key: str, cache: dict):
    """按 这种语言 → 英文 的顺序查；返回（译文, 出自哪种语言），都没有返回 None。"""
    if lang == "zh":
        return None
    for code in ((lang, "en") if lang != "en" else ("en",)):
        if code not in cache:
            cache[code] = load_dict(code)
        tr = cache[code].get(key)
        if tr:
            return tr, code
    return None


def _one_local(lang: str, cache: dict):
    """别的有单复数的语言：对照表里的 "@one" 写着“复数=单数|……”（德语 Schritte=Schritt），数字是 1 时换成单数。"""
    key = ("@one", lang)
    if key not in cache:
        raw = (cache.get(lang) or {}).get("@one") or ""
        pairs = dict(p.split("=", 1) for p in raw.split("|") if p.count("=") == 1 and all(p.split("=")))
        alt = "|".join(re.escape(w) for w in sorted(pairs, key=len, reverse=True))
        cache[key] = (pairs, re.compile(r"(^|[^\d.,$])1 (" + alt + r")(?![\w-])")) if alt else None
    return cache[key]


def translate(lang: str, key: str, args: tuple, cache: dict) -> str:
    hit = lookup(lang, key, cache)
    if hit:
        tr, code = hit
        try:
            out = tr.format(*args) if args else tr
            if args and code == "en":
                return _ONE_RE.sub(r"\g<1>1 \g<2>", out)
            one = _one_local(code, cache) if args else None
            return one[1].sub(lambda m: f"{m.group(1)}1 {one[0][m.group(2)]}", out) if one else out
        except (IndexError, KeyError, ValueError):      # 译文写坏了占位符：退回中文，不让一句提示把程序弄崩
            pass
    return key.format(*args) if args else key


UI_LANG = env_lang()
_DICTS: dict = {}


def _t(key: str, *args) -> str:
    return translate(UI_LANG, key, args, _DICTS)


def _tx(ident: str, zh: str) -> str:
    """同一个中文在别的语言里要不同说法时用：按编号查（比如 @file.deleted），中文界面和查不到时用 zh。"""
    hit = lookup(UI_LANG, ident, _DICTS)
    return hit[0] if hit else zh
