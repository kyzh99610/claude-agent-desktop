"""多语言界面（2026-12-12）：语言设置、跟随系统、翻译函数，各语言对照表和源码里的中文原文对得上。

对照表的键是中文原文：以后改了中文、忘了改对照表，那句就会退回英文或中文。这里把源码里所有 _t("…") / T('…') /
TX('@…') / L`…` 找出来：英文必须全有（别的语言没翻的句子退回英文）；别的语言查占位符对不对、有没有残留简体中文。"""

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
import i18n_lite

APP = _support.ROOT / "app"
PY_DIR = APP / "i18n"
JS_DIR = APP / "gui" / "i18n"
HAN = re.compile(r"[一-鿿]")
# 要翻译的：有汉字或全角标点（和 app/gui/i18n-split.js 的 NEEDS 一样）
NEEDS = re.compile("[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef“”‘’]")
OTHER = [c for c in common.LANGS if c != "zh"]
# 用户要照着输入的命令词（/review 深度 这类）和桌面快捷方式的名字，翻译里可以留着
ALLOWED_ZH = re.compile(r"深度|标准|中文|目标：|快捷指令|语言|审代码|Claude 助手|简体中文|繁體中文")
# 只有简体才这么写的字：繁体中文、日文的译文里出现它们，多半是没翻或翻成了简体
SIMPLIFIED_ONLY = re.compile(r"[这们设个时对话实说动认读开关选项钮显页网记录换输发进过还让]")
# HTML 标签（命令行帮助里的 <task> 这种不算）
TAG = re.compile(r"</?(?:b|i|a|br|p|em|strong|small|code|kbd|pre|span|div|h\d|button|input|label|select|option|ul|ol|li|details|summary|svg|path|table|thead|tbody|tr|td|th|img|textarea|section)\b")


FULL_TAG = re.compile(r"<[^<>]*>?")
TR_ATTR = re.compile(r'\b(title|placeholder|aria-label|alt|data-tip)="[^"]*"')


def tag_shapes(s: str) -> list[str]:
    """一句话里的完整标签（带属性），可翻译的属性值清空：和 app.js 的 SHAPES 一样"""
    return sorted(TR_ATTR.sub(r'\1=""', t) for t in FULL_TAG.findall(s))


def fields(s: str) -> list[tuple]:
    """格式串里的占位符（编号、!r、:g），排好序：译文可以换顺序，但每个都要在、写法要一样。"""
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
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("_t", "_tx") and n.args:
                a = n.args[0]
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    out.append((p.name, a.value, n.lineno, len(n.args) - 1 if n.func.id == "_t" else 0))
    return out


def py_dict(lang: str) -> dict:
    return json.loads((PY_DIR / f"{lang}.json").read_text(encoding="utf-8"))


def js_dict(lang: str) -> dict:
    text = (JS_DIR / f"{lang}.js").read_text(encoding="utf-8")
    m = re.search(r'\(window\.I18N = window\.I18N \|\| \{\}\)\["([\w-]+)"\] = ', text)
    assert m and m.group(1) == lang, f"{lang}.js 开头的写法不对"
    return json.loads(text[m.end():].rstrip().rstrip(";"))


def sample_args(k: str, nargs: int) -> list:
    """按占位符的格式给个样例值：%Y、%H 这种是日期，其余给数字（数字也能当 !r、!s 和普通字符串用）"""
    specs = {int(name): spec for name, _c, spec in fields(k) if name.isdigit()}
    return [dt.datetime(2026, 12, 12, 8, 5) if re.search(r"%[A-Za-z]", specs.get(i, "")) else 1.5 for i in range(nargs)]


_PAGE_KEYS: list | None = None


def page_keys(test: unittest.TestCase, skip: bool = True) -> list[str] | None:
    """app.js 里每个 T('…') / TX('@…') / L`…`（用 acorn 解析；没装 node / acorn 时跳过，skip=False 时返回 None）。
    带块级 HTML 的按页面同一份 i18n-split.js 切成一句一句，得到的是真正要查的条目"""
    global _PAGE_KEYS
    if _PAGE_KEYS is not None:
        return _PAGE_KEYS
    node = shutil.which("node")
    acorn = _support.ROOT / ".tools-node" / "node_modules" / "acorn"
    if not node or not acorn.is_dir():
        if not skip:
            return None
        test.skipTest("没有 node / acorn")
    script = (
        "const fs=require('fs');const acorn=require(process.argv[1]);const S=require(process.argv[3]);"
        "const src=fs.readFileSync(process.argv[2],'utf8');const ast=acorn.parse(src,{ecmaVersion:'latest'});"
        "const keys=[];const add=(k)=>{const p=k.includes('<')?S.split(k):null;"
        "if(p)p.forEach((x)=>{if(x.key!==undefined)keys.push(x.key);});else keys.push(k);};"
        "(function w(n){if(!n||typeof n.type!=='string')return;"
        "if(n.type==='CallExpression'&&n.callee.type==='Identifier'&&(n.callee.name==='T'||n.callee.name==='TX')"
        "&&n.arguments[0]&&n.arguments[0].type==='Literal')(n.callee.name==='T'?add:(k)=>keys.push(k))(n.arguments[0].value);"
        "if(n.type==='TaggedTemplateExpression'&&n.tag.type==='Identifier'&&n.tag.name==='L')"
        "add(n.quasi.quasis.map((q,i)=>(i?'{'+(i-1)+'}':'')+q.value.cooked).join(''));"
        "for(const k of Object.keys(n)){const v=n[k];if(Array.isArray(v))v.forEach(w);else if(v&&typeof v.type==='string')w(v);}})(ast);"
        "process.stdout.write(JSON.stringify(keys));")
    out = subprocess.run([node, "-e", script, str(acorn), str(APP / "gui" / "app.js"), str(APP / "gui" / "i18n-split.js")],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    test.assertEqual(out.returncode, 0, out.stderr)
    _PAGE_KEYS = [k for k in json.loads(out.stdout) if NEEDS.search(k) or k.startswith("@")]
    return _PAGE_KEYS


def static_texts() -> list[str]:
    """index.html 里写死的中文（按钮、提示）"""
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
    return found


class English(unittest.TestCase):
    """英文是别的语言的退路：必须全有"""

    def test_backend_keys_all_translated(self):
        """每个 _t("中文") 在英文对照表里都有，占位符一样，按实际的参数个数能填进去"""
        en = py_dict("en")
        keys = py_keys()
        self.assertGreater(len(keys), 300)
        missing = [f"{f}:{ln} {k[:40]}" for f, k, ln, _ in keys if k not in en]
        self.assertEqual(missing, [], "英文对照表里缺这些（app/i18n/en.json）")
        for f, k, ln, nargs in keys:
            with self.subTest(at=f"{f}:{ln}"):
                self.assertEqual(fields(en[k]), fields(k), en[k])
                if nargs:
                    args = sample_args(k, nargs)
                    en[k].format(*args)                   # 格式写坏了会报错
                    k.format(*args)

    def test_page_keys_all_translated(self):
        en = js_dict("en")
        missing = sorted({k[:50] for k in page_keys(self) if k not in en})
        self.assertEqual(missing, [], "页面英文对照表里缺这些（app/gui/i18n/en.js）")

    def test_static_page_text_translated(self):
        en = js_dict("en")
        self.assertEqual([x for x in static_texts() if x not in en], [])


class EveryLanguage(unittest.TestCase):
    """每种语言：两份对照表都在、大部分句子翻了、占位符对得上、没残留中文"""

    def check_entries(self, lang: str, d: dict, brace: str):
        cjk = lang in ("zh-TW", "ja")
        for k, v in d.items():
            with self.subTest(lang=lang, key=k[:40]):
                self.assertIsInstance(v, str)
                self.assertTrue(v.strip() or k in "：；、，", "译文是空的")
                if brace == "py":
                    self.assertEqual(fields(v), fields(k), v)
                else:
                    self.assertEqual(sorted(re.findall(r"\{\d+\}", v)), sorted(re.findall(r"\{\d+\}", k)), v)
                # HTML 标签一个不少（页面上的句子有的带 <b>、<code>）
                self.assertEqual(sorted(TAG.findall(v)), sorted(TAG.findall(k)), v)
                if brace == "js":
                    # 页面的译文：每个标签连属性都要和原文一样（只有 title、提示这些属性里的字可以翻）。
                    # 对照表别人也能改，混进 style、data-c 之类就能盖住或冒充“允许”按钮（2026-12-13 安全测试）；页面遇到也不用这一句
                    self.assertEqual(tag_shapes(v), tag_shapes(k), v)
                rest = ALLOWED_ZH.sub("", v)
                if cjk:
                    self.assertFalse(SIMPLIFIED_ONLY.search(rest), f"像是简体中文：{v[:60]}")
                elif not k.startswith("@"):
                    self.assertFalse(HAN.search(rest), f"残留中文：{v[:60]}")

    def test_dictionaries(self):
        pkeys = {k for _f, k, _ln, _n in py_keys()}
        for lang in OTHER:
            with self.subTest(lang=lang):
                self.assertTrue((PY_DIR / f"{lang}.json").is_file(), f"缺 app/i18n/{lang}.json")
                self.assertTrue((JS_DIR / f"{lang}.js").is_file(), f"缺 app/gui/i18n/{lang}.js")
                back, page = py_dict(lang), js_dict(lang)
                self.check_entries(lang, back, "py")
                self.check_entries(lang, page, "js")
                # 大部分句子要翻（没翻的退回英文，所以不要求一句不差）
                covered = len(pkeys & back.keys()) / len(pkeys)
                self.assertGreater(covered, 0.9, f"{lang} 后台只翻了 {covered:.0%}")
                # 页面：没有 node / acorn（比如 GitHub 上跑测试时）就和英文表比
                pg = set(page_keys(self, skip=False) or js_dict("en"))
                covered = len(pg & page.keys()) / len(pg)
                self.assertGreater(covered, 0.9, f"{lang} 页面只翻了 {covered:.0%}")

    def test_backend_translations_format(self):
        """后台译文按实际的参数个数能填进去（格式写坏了程序会退回中文，但最好别坏）"""
        keys = py_keys()
        for lang in OTHER:
            back = py_dict(lang)
            for f, k, ln, nargs in keys:
                if nargs and k in back:
                    with self.subTest(lang=lang, at=f"{f}:{ln}"):
                        back[k].format(*sample_args(k, nargs))


class Translate(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(common, "UI_LANG", "fr")
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(common, "_DICTS", {
            "fr": {"已保存 {0} 项": "{0} éléments enregistrés", "坏的 {0}": "cassé {1}"},
            "en": {"已保存 {0} 项": "Saved {0} items", "只有英文 {0}": "English only {0} files", "坏的 {0}": "broken {0}"}})
        q.start()
        self.addCleanup(q.stop)

    def test_lookup_and_fill(self):
        self.assertEqual(common._t("已保存 {0} 项", 3), "3 éléments enregistrés")

    def test_missing_falls_back_to_english_then_chinese(self):
        self.assertEqual(common._t("只有英文 {0}", 1), "English only 1 file")    # 退回英文时英文的单复数照样处理
        self.assertEqual(common._t("没翻译的 {0}", 3), "没翻译的 3")

    def test_broken_translation_falls_back_to_chinese(self):
        """译文写坏了占位符：退回中文，不让一句提示把程序弄崩"""
        self.assertEqual(common._t("坏的 {0}", 3), "坏的 3")

    def test_chinese_mode_ignores_dictionary(self):
        with mock.patch.object(common, "UI_LANG", "zh"):
            self.assertEqual(common._t("已保存 {0} 项", 3), "已保存 3 项")

    def test_real_dictionaries_load(self):
        with mock.patch.object(common, "_DICTS", {}):
            with mock.patch.object(common, "UI_LANG", "en"):
                self.assertEqual(common._t("新对话"), "New chat")
            with mock.patch.object(common, "UI_LANG", "de"):
                self.assertNotEqual(common._t("新对话"), "新对话")

    def test_local_singular_rule(self):
        """德语这类有单复数的语言：对照表里的 @one 把“1 Schritte”换成“1 Schritt”，别的数字不动"""
        with mock.patch.object(common, "UI_LANG", "de"), \
                mock.patch.object(common, "_DICTS", {"de": {"@one": "Schritte=Schritt|Tool-Aufrufe=Tool-Aufruf",
                                                            "{0} 步（{1} 次工具调用）": "{0} Schritte ({1} Tool-Aufrufe)"}}):
            self.assertEqual(common._t("{0} 步（{1} 次工具调用）", 1, 1), "1 Schritt (1 Tool-Aufruf)")
            self.assertEqual(common._t("{0} 步（{1} 次工具调用）", 11, 2), "11 Schritte (2 Tool-Aufrufe)")

    def test_lite_matches_common(self):
        """命令行脚本用的 i18n_lite 和 common 查出来一样"""
        self.assertEqual(i18n_lite.translate("en", "新对话", (), {}), "New chat")
        self.assertEqual(i18n_lite.translate("zh", "新对话", (), {}), "新对话")


class Language(unittest.IsolatedAsyncioTestCase):
    def test_system_locale_names(self):
        """系统语言 → 支持的语言（像 Samsung Magician 那样跟系统）：港澳台用繁体，不支持的用英文"""
        cases = {"zh-CN": "zh", "zh-SG": "zh", "zh-TW": "zh-TW", "zh-HK": "zh-TW", "zh-MO": "zh-TW", "zh-Hant": "zh-TW",
                 "en-GB": "en", "ja-JP": "ja", "ko-KR": "ko", "es-MX": "es", "fr-CA": "fr", "de-AT": "de", "ru-RU": "ru",
                 "pt-BR": "pt", "pt-PT": "pt", "sv-SE": "en", "": "en"}
        for name, want in cases.items():
            with self.subTest(name=name):
                self.assertEqual(i18n_lite.match_lang(name), want)
        self.assertIn(i18n_lite.system_lang(), common.LANGS)

    def test_normalize(self):
        self.assertEqual(common.normalize("ZH-tw"), "zh-TW")
        self.assertEqual(common.normalize("auto"), "")
        self.assertEqual(common.normalize("klingon"), "")
        self.assertEqual(common.normalize(None), "")

    def test_every_language_has_native_name(self):
        self.assertEqual(set(common.LANG_NATIVE), set(common.LANGS))
        self.assertEqual(set(common.LANG_ENGLISH), set(common.LANGS))
        self.assertEqual(set(common.LANG_ZH), set(common.LANGS))

    def test_env_and_system_default(self):
        """.env 里写了就用写的；没写、写 auto 跟 Windows 的显示语言走；测试时用 CLAUDE_UI_LANG 固定"""
        tmp = _support.temp_dir()
        self.addCleanup(_support.rmtree, tmp)
        env = tmp / ".env"
        with mock.patch.object(common, "ENV_FILE", env), mock.patch.dict("os.environ", {"CLAUDE_UI_LANG": ""}), \
                mock.patch.object(i18n_lite, "system_lang", lambda: "ja"):
            env.write_text("LANGUAGE=en\n", encoding="utf-8")
            self.assertEqual(common.env_lang(), "en")
            env.write_text("LANGUAGE=zh-tw\n", encoding="utf-8")
            self.assertEqual(common.env_lang(), "zh-TW")
            env.write_text("LANGUAGE=auto\n", encoding="utf-8")
            self.assertEqual(common.env_lang(), "ja")
            env.write_text("LANGUAGE=klingon\n", encoding="utf-8")
            self.assertEqual(common.env_lang(), "ja")
            env.write_text("OTHER=1\n", encoding="utf-8")
            self.assertEqual(common.env_lang(), "ja")
        self.assertEqual(common.UI_LANG, "zh")          # 测试本身固定中文

    def test_system_prompt_follows_language(self):
        p = "- 用户是编程新手。用简体中文回答：先给结论。运行命令时 description 参数也必须用中文写。"
        self.assertEqual(common.prompt_for_lang(p), p)
        for lang, name, zh in (("en", "English", "英文"), ("ja", "Japanese", "日语"), ("zh-TW", "Traditional Chinese", "繁体中文")):
            with mock.patch.object(common, "UI_LANG", lang):
                out = common.prompt_for_lang(p)
            with self.subTest(lang=lang):
                self.assertNotIn("用简体中文回答", out)
                self.assertIn(f"用{zh}回答", out)
                self.assertIn(f"always talk to the user in {name}", out)

    async def test_page_gets_language_and_dictionaries(self):
        """页面拿到语言和要载的对照表：中文不载；英文载英文；别的语言先载英文（退路）再载自己的"""
        req = SimpleNamespace(query={}, cookies={gui.PAGE_COOKIE: gui.TOKEN})
        for lang, want, unwanted in (("zh", [], ["/static/i18n/"]), ("en", ["/static/i18n/en.js"], ["/static/i18n/fr.js"]),
                                     ("fr", ["/static/i18n/en.js", "/static/i18n/fr.js"], [])):
            with mock.patch.object(common, "UI_LANG", lang):
                resp = await gui.index(req)
            with self.subTest(lang=lang):
                self.assertIn(f'<meta name="lang" content="{lang}">', resp.text)
                for w in want:
                    self.assertIn(w, resp.text)
                for u in unwanted:
                    self.assertNotIn(u, resp.text)
                self.assertNotIn("__LANG__", resp.text)
                self.assertNotIn("<!--I18N-->", resp.text)
        if lang == "fr":
            self.assertLess(resp.text.index("/static/i18n/en.js"), resp.text.index("/static/i18n/fr.js"))

    async def save(self, r, body):
        return json.loads((await gui.api_save_settings(SimpleNamespace(json=mock.AsyncMock(return_value=body)))).text)

    async def test_switching_language_restarts_backend(self):
        """换语言：写进 .env、后台重启（页面重连后自动刷新）；正在干活时不让换"""
        r = gui.Runner()
        saved = {}
        with mock.patch.object(gui, "RUNNER", r), mock.patch.object(gui, "RESTART", mock.Mock(is_set=lambda: False)) as rs, \
                mock.patch.object(gui, "update_env", lambda d: saved.update(d)), \
                mock.patch.object(gui, "load_settings", lambda: r.s), mock.patch.object(r, "emit_meta", mock.AsyncMock()), \
                mock.patch.object(common, "system_lang", lambda: "zh"):
            r.busy = True
            body = await self.save(r, {"language": "en"})
            self.assertFalse(body["ok"])
            self.assertNotIn("LANGUAGE", saved)
            r.busy = False
            body = await self.save(r, {"language": "ko"})
            self.assertTrue(body["ok"], body)
            self.assertTrue(body.get("restart"))
            self.assertEqual(saved.get("LANGUAGE"), "ko")
            rs.set.assert_called_once()
            # 选的就是现在的语言：不重启
            rs.set.reset_mock()
            body = await self.save(r, {"language": "zh"})
            self.assertFalse(body.get("restart"))
            self.assertEqual(saved.get("LANGUAGE"), "zh")
            rs.set.assert_not_called()
            # 跟随系统：写空，系统也是中文就不用重启
            body = await self.save(r, {"language": "auto"})
            self.assertEqual(saved.get("LANGUAGE"), "")
            self.assertFalse(body.get("restart"))
            # 不认识的值：不改
            saved.clear()
            await self.save(r, {"language": "klingon"})
            self.assertNotIn("LANGUAGE", saved)

    def test_settings_report_language(self):
        s = gui.settings_json(gui.Runner().s)
        self.assertEqual(s["language"], "zh")
        self.assertEqual([x["code"] for x in s["languages"]], list(common.LANGS))
        self.assertEqual(s["languages"][2], {"code": "en", "name": "English"})
        self.assertIn(s["system_language"], common.LANGS)


class NoChineseMarkers(unittest.TestCase):
    """以前靠中文字判断的地方改成了标记：别的语言也认得出"""

    def test_goal_not_started_flag(self):
        self.assertEqual(gui.goal_outcome({"status": "stopped", "not_started": True, "reason": "Stopped"}), common._t("没开始"))
        self.assertEqual(gui.goal_outcome({"status": "stopped", "reason": "被停止了，没有开始"}), common._t("没开始"))   # 旧记录

    def test_undo_result_has_ok_flag(self):
        import snapshots
        self.assertTrue(snapshots.Undone("Undone: x").ok)
        self.assertFalse(getattr("已撤销：x", "ok", False))


INLINE_TAGS = {"a", "b", "strong", "i", "em", "code", "kbd", "br", "wbr", "small", "u", "s", "sub", "sup", "mark"}
TAG_NAME = re.compile(r"<!--|</?([a-zA-Z][\w-]*)")


def run_node(test: unittest.TestCase, script: str, *args: str):
    node = shutil.which("node")
    if not node:
        test.skipTest("没装 node")
    out = subprocess.run([node, "-e", script, *args], capture_output=True, text=True, encoding="utf-8", timeout=60)
    test.assertEqual(out.returncode, 0, out.stderr)
    return json.loads(out.stdout)


class Pieces(unittest.TestCase):
    """带 HTML 的界面文字按句子翻（app/gui/i18n-split.js）：改布局、改样式不会让 9 种语言的翻译对不上。
    以前整个设置窗口是一个 9000 字的条目，加宽一个输入框，别的语言整个窗口就退回英文（2026-12-13 改）"""

    SPLIT = APP / "gui" / "i18n-split.js"

    def test_no_layout_in_dictionary_keys(self):
        """对照表的键里只能有句子里的标签（粗体、链接、代码……），不能有 div、button 这些布局"""
        for lang in [c for c in i18n_lite.LANGS if c != "zh"]:
            for k in js_dict(lang):
                with self.subTest(lang=lang, key=k[:40]):
                    tags = {(m.group(1) or "!--").lower() for m in TAG_NAME.finditer(k)}
                    self.assertLessEqual(tags, INLINE_TAGS)

    def test_no_unused_entries(self):
        """没有代码在用的旧条目要删掉（改了中文原文、旧翻译留着没人发现）：跑 tests\\i18n_tidy.py --fix"""
        used = {k for _, k, _, _ in py_keys()} | {"@one"}
        for lang in [c for c in i18n_lite.LANGS if c != "zh"]:
            stale = sorted(k[:50] for k in py_dict(lang) if k not in used)
            self.assertEqual(stale, [], f"app/i18n/{lang}.json 里没人用的条目")
        used = set(page_keys(self)) | set(static_texts()) | {"@one"}
        for lang in [c for c in i18n_lite.LANGS if c != "zh"]:
            stale = sorted(k[:50] for k in js_dict(lang) if k not in used)
            self.assertEqual(stale, [], f"app/gui/i18n/{lang}.js 里没人用的条目")

    def test_split_cases(self):
        script = ("const S=require(process.argv[1]);const c=JSON.parse(process.argv[2]);"
                  "process.stdout.write(JSON.stringify(c.map((s)=>S.split(s))));")
        cases = ['<div title="关闭">保存</div>', "<b>粗体</b>正文", "<p>{0}共 {3} 条</p>", "<div>  文字  </div>",
                 '<input placeholder="一般留空" value="{0}">', "<div>{0}</div>", "没有标签 {0}"]
        got = run_node(self, script, str(self.SPLIT), json.dumps(cases, ensure_ascii=False))
        self.assertEqual(got[0], [{"lit": '<div title="'}, {"key": "关闭", "map": [], "attr": True},
                                  {"lit": '">'}, {"key": "保存", "map": [], "attr": False}, {"lit": "</div>"}])
        self.assertIsNone(got[1])                                   # 只有句子里的标签：整句翻
        self.assertEqual(got[2][1], {"key": "{0}共 {1} 条", "map": [0, 3], "attr": False})   # 一块里重新编号
        self.assertEqual(got[3], [{"lit": "<div>  "}, {"key": "文字", "map": [], "attr": False}, {"lit": "  </div>"}])
        self.assertEqual(got[4][1], {"key": "一般留空", "map": [], "attr": True})
        self.assertIsNone(got[5])                                   # 没有要翻译的
        self.assertIsNone(got[6])

    def test_split_is_lossless_for_every_template(self):
        """app.js 里每段带 HTML 的文字：切开再拼回去和原文一模一样（不丢字、不多字）"""
        node = shutil.which("node")
        acorn = _support.ROOT / ".tools-node" / "node_modules" / "acorn"
        if not node or not acorn.is_dir():
            self.skipTest("没有 node / acorn")
        script = (
            "const fs=require('fs');const acorn=require(process.argv[1]);const S=require(process.argv[3]);"
            "const ast=acorn.parse(fs.readFileSync(process.argv[2],'utf8'),{ecmaVersion:'latest'});const bad=[],frag=[];let n=0;"
            "const check=(k)=>{if(!k.includes('<'))return;const p=S.split(k);if(!p)return;n++;"
            "const back=p.map((x)=>x.key===undefined?x.lit:x.key.replace(/\\{(\\d+)\\}/g,(m,i)=>'{'+x.map[+i]+'}')).join('');"
            "if(back!==k)bad.push(k.slice(0,80));"
            "p.forEach((x)=>{if(x.key!==undefined&&!/[\\u4e00-\\u9fff]/.test(x.key))frag.push(x.key+' <- '+k.slice(0,60));});};"
            "(function w(x){if(!x||typeof x.type!=='string')return;"
            "if(x.type==='CallExpression'&&x.callee.type==='Identifier'&&x.callee.name==='T'&&x.arguments[0]&&x.arguments[0].type==='Literal')check(x.arguments[0].value);"
            "if(x.type==='TaggedTemplateExpression'&&x.tag.type==='Identifier'&&x.tag.name==='L')"
            "check(x.quasi.quasis.map((q,i)=>(i?'{'+(i-1)+'}':'')+q.value.cooked).join(''));"
            "for(const k of Object.keys(x)){const v=x[k];if(Array.isArray(v))v.forEach(w);else if(v&&typeof v.type==='string')w(v);}})(ast);"
            "process.stdout.write(JSON.stringify({n,bad,frag}));")
        got = run_node(self, script, str(acorn), str(APP / "gui" / "app.js"), str(self.SPLIT))
        self.assertGreater(got["n"], 50)
        self.assertEqual(got["bad"], [])
        # 只剩标点的一块 = 句子中间有个块级标签（比如按钮）把句子切断了：把那个标签放进 ${} 里，整句一个条目
        self.assertEqual(got["frag"], [], "句子被块级标签切断了")

    def test_page_loads_the_splitter_before_app(self):
        html = (APP / "gui" / "index.html").read_text(encoding="utf-8")
        self.assertLess(html.index("/static/i18n-split.js"), html.index("<!--I18N-->"))
        self.assertLess(html.index("<!--I18N-->"), html.index("/static/app.js"))


class Workflow(unittest.TestCase):
    """GitHub 上的自检（.github/workflows/tests.yml）和本地的锁文件、setup.bat 对得上"""

    def setUp(self):
        self.yml = (_support.ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")

    def test_acorn_version_matches_the_lock_file(self):
        """CI 单独装 acorn 来检查页面文字有没有漏翻：版本要和 app/tools-node-lock.json 里的一样"""
        lock = json.loads((APP / "tools-node-lock.json").read_text(encoding="utf-8"))
        version = lock["packages"]["node_modules/acorn"]["version"]
        self.assertIn(f"acorn@{version}", self.yml)

    def test_python_versions_match_setup(self):
        """setup.bat 接受的三个 Python 版本 CI 都要跑"""
        setup = (_support.ROOT / "setup.bat").read_text(encoding="utf-8")
        accepted = re.search(r"for %%V in \(([\d. ]+)\)", setup).group(1).split()
        matrix = re.search(r"python: \[([^\]]+)\]", self.yml).group(1)
        self.assertEqual(sorted(re.findall(r'"([\d.]+)"', matrix)), sorted(accepted))


if __name__ == "__main__":
    unittest.main()
