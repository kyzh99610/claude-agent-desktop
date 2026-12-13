"""翻译对照表整理：改了界面文字以后跑一下。
- 删掉所有语言里已经没有代码在用的旧条目（app/i18n/*.json、app/gui/i18n/*.js）
- 列出英文缺的条目（英文必须有，测试会查）和别的语言缺多少（缺的会显示英文，可以以后再补）
用法：.venv\\Scripts\\python.exe tests\\i18n_tidy.py          只看不改
      .venv\\Scripts\\python.exe tests\\i18n_tidy.py --fix    删掉旧条目

Tidy the translation dictionaries after changing UI text: removes entries no code uses any more and lists missing ones.
Usage: python tests/i18n_tidy.py [--fix]"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("CLAUDE_UI_LANG", "zh")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

import test_i18n_1212 as t  # noqa: E402

LANGS = [c for c in t.i18n_lite.LANGS if c != "zh"]
KEEP = {"@one"}                      # 不是按条目查的（各语言单复数规则）


def page_file(lang: str) -> Path:
    return t.APP / "gui" / "i18n" / f"{lang}.js"


PAGE_HEADER = (
    "// {lang} 界面的对照表：键是 app.js / index.html 里的中文原文。带 HTML 的按 app/gui/i18n-split.js 切成一句一句（布局、样式不在键里），"
    "句子里的 ${{…}} 按出现顺序换成 {{0}}、{{1}}…；@ 开头的是同一个中文要不同说法时的编号。\n"
    "// 改了中文原文后跑 tests\\i18n_tidy.py --fix 删掉没人用的旧条目；英文必须有（tests/test_i18n_1212.py 会查），别的语言缺的显示英文\n")


def save_page(lang: str, d: dict) -> None:
    head = PAGE_HEADER.format(lang=lang) + f'(window.I18N = window.I18N || {{}})["{lang}"] = '
    page_file(lang).write_text(head + json.dumps(dict(sorted(d.items())), ensure_ascii=False, indent=1) + ";\n",
                               encoding="utf-8", newline="\n")


def save_back(lang: str, d: dict) -> None:
    (t.PY_DIR / f"{lang}.json").write_text(json.dumps(dict(sorted(d.items())), ensure_ascii=False, indent=1) + "\n",
                                          encoding="utf-8", newline="\n")


def main() -> int:
    fix = "--fix" in sys.argv
    page_used = t.page_keys(unittest.TestCase(), skip=False)
    if page_used is None:
        print("没找到 node 或 .tools-node 里的 acorn（双击 setup.bat 会装），页面部分没法查。")
        return 1
    page_used = set(page_used) | set(t.static_texts()) | KEEP
    back_used = {k for _, k, _, _ in t.py_keys()} | KEEP
    problems = 0
    for where, used, load, save in (("页面 page", page_used, t.js_dict, save_page), ("后台 backend", back_used, t.py_dict, save_back)):
        print(f"== {where}")
        for lang in LANGS:
            d = load(lang)
            stale = sorted(k for k in d if k not in used)
            missing = sorted(k for k in used if k not in d and not k.startswith("@") and t.NEEDS.search(k))
            if lang == "en" and missing:
                problems += len(missing)
            line = f"  {lang:6} 条目 {len(d)}｜没人用 {len(stale)}｜缺 {len(missing)}"
            print(line + ("（英文必须补上）" if lang == "en" and missing else ""))
            for k in stale[:5]:
                print(f"      没人用：{k[:70]!r}")
            if lang == "en":
                for k in missing[:20]:
                    print(f"      缺：{k[:70]!r}")
            if stale:
                problems += 0 if fix else len(stale)
                if fix:
                    for k in stale:
                        d.pop(k)
                    save(lang, d)
                    print(f"      已删掉 {len(stale)} 条")
    print("没问题。" if not problems else f"还有 {problems} 处要处理" + ("" if fix else "（加 --fix 删掉没人用的旧条目）"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
