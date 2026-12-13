"""英文界面（2026-12-12）：语言设置、翻译函数、两份英文对照表和源码里的中文原文对得上。

对照表的键是中文原文：以后改了中文、忘了改英文，那句英文界面就会显示中文。这里把源码里所有 _t("…") / T('…') / L`…`
找出来，查对照表里有没有、占位符对不对得上。"""

from __future__ import annotations

import ast
import datetime as dt
import json
import re
import shutil
import string
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import _support

import common
import gui

APP = _support.ROOT / "app"
PY_DICT = APP / "i18n_en.json"
JS_DICT = APP / "gui" / "i18n-en.js"
HAN = re.compile(r"[一-鿿]")


def fields(s: str) -> list[tuple]:
    """格式串里的占位符（编号、!r、:g），排好序：英文可以换顺序，但每个都要在、写法要一样。"""
    out = []
    for _lit, name, spec, conv in string.Formatter().parse(s):
        if name is not None:
            out.append((name, conv or "", spec or ""))
    return sorted(out)


def py_keys() -> list[tuple[str, str, int, int]]:
    """所有 Python 文件里 _t("中文", 参数…) 的（文件, 键, 行号, 参数个数）。"""
    out = []
    for p in sorted(APP.glob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_t" and n.args:
                a = n.args[0]
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    out.append((p.name, a.value, n.lineno, len(n.args) - 1))
    return out


def js_dict() -> dict:
    text = JS_DICT.read_text(encoding="utf-8")
    body = text[text.index("window.I18N_EN = ") + len("window.I18N_EN = "):].rstrip().rstrip(";")
    return json.loads(body)


class Dictionaries(unittest.TestCase):
    def test_backend_keys_all_translated(self):
        """每个 _t("中文") 在英文对照表里都有，占位符一样，按实际的参数个数能填进去"""
        en = json.loads(PY_DICT.read_text(encoding="utf-8"))
        keys = py_keys()
        self.assertGreater(len(keys), 300)
        missing = [f"{f}:{ln} {k[:40]}" for f, k, ln, _ in keys if k not in en]
        self.assertEqual(missing, [], "英文对照表里缺这些（app/i18n_en.json）")
        for f, k, ln, nargs in keys:
            with self.subTest(at=f"{f}:{ln}"):
                self.assertEqual(fields(en[k]), fields(k), en[k])
                if nargs:
                    # 按占位符的格式给个样例值：%Y、%H 这种是日期，其余给数字（数字也能当 !r、!s 和普通字符串用）
                    specs = {int(name): spec for name, _c, spec in fields(k) if name.isdigit()}
                    args = [dt.datetime(2026, 12, 12, 8, 5) if re.search(r"%[A-Za-z]", specs.get(i, "")) else 1.5 for i in range(nargs)]
                    en[k].format(*args)                   # 格式写坏了会报错
                    k.format(*args)

    def test_backend_dict_has_no_chinese_leftovers(self):
        """英文里不该残留中文（命令里的“深度”这类用户要照着输入的词除外）"""
        en = json.loads(PY_DICT.read_text(encoding="utf-8"))
        allowed = re.compile(r"深度|标准|中文|目标：|快捷指令|语言|Claude 助手")   # 桌面快捷方式就叫“Claude 助手”
        bad = [k[:30] for k, v in en.items() if HAN.search(allowed.sub("", v))]
        self.assertEqual(bad, [])

    def test_page_dict_placeholders(self):
        """页面对照表：占位符一样、英文不为空、不残留中文"""
        en = js_dict()
        self.assertGreater(len(en), 400)
        allowed = re.compile(r"深度|标准|中文|目标：|语言|审代码")   # 用户照着输入的命令
        for k, v in en.items():
            with self.subTest(key=k[:40]):
                self.assertTrue(v.strip())
                self.assertEqual(sorted(re.findall(r"\{\d+\}", v)), sorted(re.findall(r"\{\d+\}", k)))
                self.assertFalse(HAN.search(allowed.sub("", v)), v)

    def test_page_keys_all_translated(self):
        """app.js 里每个 T('中文') / L`中文 ${x}` 在页面对照表里都有（用 acorn 解析；没装 node 就跳过）"""
        node = shutil.which("node")
        acorn = _support.ROOT / ".tools-node" / "node_modules" / "acorn"
        if not node or not acorn.is_dir():
            self.skipTest("没有 node / acorn")
        script = (
            "const fs=require('fs');const acorn=require(process.argv[1]);"
            "const src=fs.readFileSync(process.argv[2],'utf8');const ast=acorn.parse(src,{ecmaVersion:'latest'});"
            "const keys=[];(function w(n){if(!n||typeof n.type!=='string')return;"
            "if(n.type==='CallExpression'&&n.callee.type==='Identifier'&&n.callee.name==='T'&&n.arguments[0]"
            "&&n.arguments[0].type==='Literal')keys.push(n.arguments[0].value);"
            "if(n.type==='TaggedTemplateExpression'&&n.tag.type==='Identifier'&&n.tag.name==='L')"
            "keys.push(n.quasi.quasis.map((q,i)=>(i?'{'+(i-1)+'}':'')+q.value.cooked).join(''));"
            "for(const k of Object.keys(n)){const v=n[k];if(Array.isArray(v))v.forEach(w);else if(v&&typeof v.type==='string')w(v);}})(ast);"
            "process.stdout.write(JSON.stringify(keys));")
        out = subprocess.run([node, "-e", script, str(acorn), str(APP / "gui" / "app.js")],
                             capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        keys = json.loads(out.stdout)
        self.assertGreater(len(keys), 300)
        en = js_dict()
        missing = sorted({k[:50] for k in keys if HAN.search(k) and k not in en})
        self.assertEqual(missing, [], "页面对照表里缺这些（app/gui/i18n-en.js）")

    def test_static_page_text_translated(self):
        """index.html 里写死的中文（按钮、提示）在页面对照表里都有"""
        from html.parser import HTMLParser
        found = []

        class P(HTMLParser):
            def handle_starttag(self, tag, attrs):
                found.extend(v.strip() for k, v in attrs
                             if k in ("title", "placeholder", "aria-label", "alt", "data-tip") and v and HAN.search(v))

            def handle_data(self, d):
                if HAN.search(d):
                    found.append(d.strip())
        P().feed((APP / "gui" / "index.html").read_text(encoding="utf-8"))
        en = js_dict()
        self.assertEqual([x for x in found if x not in en], [])


class Translate(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(common, "UI_LANG", "en")
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(common, "_EN", {"已保存 {0} 项": "Saved {0} items", "坏的 {0}": "broken {1}"})
        q.start()
        self.addCleanup(q.stop)

    def test_lookup_and_fill(self):
        self.assertEqual(common._t("已保存 {0} 项", 3), "Saved 3 items")

    def test_unknown_key_falls_back_to_chinese(self):
        self.assertEqual(common._t("没翻译的 {0}", 3), "没翻译的 3")

    def test_broken_translation_falls_back_to_chinese(self):
        """英文写坏了占位符：退回中文，不让一句提示把程序弄崩"""
        self.assertEqual(common._t("坏的 {0}", 3), "坏的 3")

    def test_chinese_mode_ignores_dictionary(self):
        with mock.patch.object(common, "UI_LANG", "zh"):
            self.assertEqual(common._t("已保存 {0} 项", 3), "已保存 3 项")

    def test_real_dictionary_loads(self):
        with mock.patch.object(common, "_EN", None):
            self.assertEqual(common._t("新对话"), "New chat")


class Language(unittest.IsolatedAsyncioTestCase):
    def test_env_and_system_default(self):
        """.env 里写了就用写的；没写跟 Windows 的显示语言走；测试时用 CLAUDE_UI_LANG 固定"""
        tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, tmp)
        env = tmp / ".env"
        with mock.patch.object(common, "ENV_FILE", env), mock.patch.dict("os.environ", {"CLAUDE_UI_LANG": ""}):
            env.write_text("LANGUAGE=en\n", encoding="utf-8")
            self.assertEqual(common.env_lang(), "en")
            env.write_text("LANGUAGE=klingon\n", encoding="utf-8")
            with mock.patch.object(common, "system_lang", lambda: "zh"):
                self.assertEqual(common.env_lang(), "zh")
            with mock.patch.object(common, "system_lang", lambda: "en"):
                self.assertEqual(common.env_lang(), "en")
        self.assertEqual(common.UI_LANG, "zh")          # 测试本身固定中文

    def test_system_prompt_follows_language(self):
        p = "- 用户是编程新手。用简体中文回答：先给结论。运行命令时 description 参数也必须用中文写。"
        self.assertEqual(common.prompt_for_lang(p), p)
        with mock.patch.object(common, "UI_LANG", "en"):
            out = common.prompt_for_lang(p)
        self.assertNotIn("用简体中文回答", out)
        self.assertIn("always talk to the user in English", out)

    async def test_page_gets_language(self):
        req = SimpleNamespace(query={}, cookies={gui.PAGE_COOKIE: gui.TOKEN})
        with mock.patch.object(common, "UI_LANG", "en"):
            resp = await gui.index(req)
        self.assertIn('<meta name="lang" content="en">', resp.text)
        self.assertIn("/static/i18n-en.js", resp.text)
        self.assertNotIn("__LANG__", resp.text)

    async def test_switching_language_restarts_backend(self):
        """换语言：写进 .env、后台重启（页面重连后自动刷新）；正在干活时不让换"""
        r = gui.Runner()
        saved = {}
        with mock.patch.object(gui, "RUNNER", r), mock.patch.object(gui, "RESTART", mock.Mock(is_set=lambda: False)) as rs, \
                mock.patch.object(gui, "update_env", lambda d: saved.update(d)), \
                mock.patch.object(gui, "load_settings", lambda: r.s), mock.patch.object(r, "emit_meta", mock.AsyncMock()):
            r.busy = True
            body = json.loads((await gui.api_save_settings(SimpleNamespace(json=mock.AsyncMock(return_value={"language": "en"})))).text)
            self.assertFalse(body["ok"])
            self.assertNotIn("LANGUAGE", saved)
            r.busy = False
            body = json.loads((await gui.api_save_settings(SimpleNamespace(json=mock.AsyncMock(return_value={"language": "en"})))).text)
            self.assertTrue(body["ok"], body)
            self.assertTrue(body.get("restart"))
            self.assertEqual(saved.get("LANGUAGE"), "en")
            rs.set.assert_called_once()
            # 选的就是现在的语言：不重启
            rs.set.reset_mock()
            body = json.loads((await gui.api_save_settings(SimpleNamespace(json=mock.AsyncMock(return_value={"language": "zh"})))).text)
            self.assertFalse(body.get("restart"))
            rs.set.assert_not_called()

    def test_settings_report_language(self):
        self.assertEqual(gui.settings_json(gui.Runner().s)["language"], "zh")


if __name__ == "__main__":
    unittest.main()
