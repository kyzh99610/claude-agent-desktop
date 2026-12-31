"""项目本身：代码能编译、网页脚本没有语法错误、依赖版本锁定、.bat 换行符正确、要提交的文件里没有密钥和个人信息。"""

import ast
import json
import os
import py_compile
import re
import shutil
import subprocess
import unittest

import _support

ROOT = _support.ROOT


class Code(unittest.TestCase):
    def test_python_files_compile(self):
        """app 里的 Python 文件都能编译"""
        tmp = _support.temp_dir()
        try:
            for f in sorted((ROOT / "app").glob("*.py")):
                with self.subTest(file=f.name):
                    py_compile.compile(str(f), cfile=str(tmp / (f.stem + ".pyc")), doraise=True)
        finally:
            _support.rmtree(tmp)

    def test_page_scripts_parse(self):
        """界面的 JavaScript 没有语法错误（需要 Node.js）"""
        node = shutil.which("node")
        if not node:
            self.skipTest("没装 Node.js")
        for f in sorted((ROOT / "app" / "gui").glob("*.js")):
            with self.subTest(file=f.name):
                r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(r.returncode, 0, r.stderr[-500:])

    def test_bat_files_use_windows_line_endings(self):
        """.bat 必须是 Windows 换行（不然双击时命令会被拆错）"""
        for f in sorted([*ROOT.glob("*.bat"), *(ROOT / "cli").glob("*.bat"), *(ROOT / "dev").glob("*.bat")]):
            with self.subTest(file=f.name):
                data = f.read_bytes()
                self.assertEqual(data.count(b"\n"), data.count(b"\r\n"))


class Pins(unittest.TestCase):
    def test_requirements_are_pinned(self):
        """requirements.txt：Agent SDK 锁死版本（它带着 Claude 程序），其余锁到小版本"""
        lines = [ln.strip() for ln in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
                 if ln.strip() and not ln.startswith("#")]
        self.assertTrue(any(re.match(r"claude-agent-sdk==\d", ln) for ln in lines))
        for ln in lines:
            with self.subTest(line=ln):
                self.assertRegex(ln, r"(==|~=)\d")

    def test_extras_are_pinned(self):
        """附加工具：Python 库锁版本、技能包锁到固定提交、Node 库有锁文件"""
        tree = ast.parse((ROOT / "app" / "install_extras.py").read_text(encoding="utf-8"))
        values = {t.id: n.value for n in tree.body if isinstance(n, ast.Assign) for t in n.targets
                  if isinstance(t, ast.Name)}
        pkgs = ast.literal_eval(values["PY_PACKAGES"])
        self.assertTrue(pkgs)
        for p in pkgs:
            with self.subTest(package=p):
                self.assertRegex(p, r"(==|~=)\d")
        self.assertRegex(ast.literal_eval(values["SKILLS_COMMIT"]), r"^[0-9a-f]{40}$")
        lock = json.loads((ROOT / "app" / "tools-node-lock.json").read_text(encoding="utf-8"))
        self.assertIn("lockfileVersion", lock)
        self.assertTrue(lock.get("packages"))


class NothingPrivate(unittest.TestCase):
    """开源前的保险：要提交的文件里不能有 API key、.env、你的 Windows 用户名。"""

    def tracked_files(self):
        if not (ROOT / ".git").exists() or not shutil.which("git"):
            self.skipTest("这个文件夹还不是 git 仓库")
        out = subprocess.run(["git", "-C", str(ROOT), "-c", "core.quotepath=false", "ls-files"],
                             capture_output=True, text=True, encoding="utf-8").stdout
        return [ROOT / ln for ln in out.splitlines() if ln.strip()]

    def test_no_secrets_or_personal_info(self):
        """不提交 .env；文件内容里没有真实的 key，也没有你的 Windows 用户名"""
        files = self.tracked_files()
        names = {f.name.lower() for f in files}
        self.assertNotIn(".env", names)
        user = os.environ.get("USERNAME", "")
        check_user = len(user) >= 4 and user.lower() not in {"user", "admin", "administrator", "owner"}
        key = re.compile(r"sk-ant-[a-z0-9]{2,6}-[A-Za-z0-9_-]{20,}")
        for f in files:
            if not f.is_file() or f.suffix.lower() in {".ico", ".png", ".jpg"}:
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
            rel = f.relative_to(ROOT).as_posix()
            with self.subTest(file=rel):
                self.assertIsNone(key.search(text), "像是真实的 API key")
                if check_user:
                    self.assertNotIn(user.lower(), text.lower(), "含有你的 Windows 用户名")


class Docs(unittest.TestCase):
    """GitHub 页面：首页短、说明书在 docs 里；文件之间的链接、小标题的跳转、图片都要对得上"""
    PAGES = ("README.md", "README.zh-CN.md", ".github/SECURITY.md", ".github/CONTRIBUTING.md", "CHANGELOG.md", "docs/CHANGELOG.zh-CN.md",
             "docs/guide.md", "docs/guide.zh-CN.md")

    @staticmethod
    def anchors(text: str) -> set[str]:
        """GitHub 给小标题起的跳转名：小写，去掉标点，空格换成短横线。"""
        text = re.sub(r"^```.*?^```", "", text, flags=re.S | re.M)
        out = set()
        for h in re.findall(r"^#{1,6} +(.+?) *$", text, flags=re.M):
            h = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", h).replace("`", "").lower()
            out.add(re.sub(r"[^\w\- ]", "", h).replace(" ", "-"))
        return out

    def test_links_between_pages_work(self):
        for page in self.PAGES:
            f = ROOT / page
            text = f.read_text(encoding="utf-8")
            links = re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r'(?:href|src|srcset)="([^"]+)"', text)
            for link in links:
                if re.match(r"[a-z]+:", link):
                    continue
                with self.subTest(page=page, link=link):
                    path, _, frag = link.partition("#")
                    if path.startswith(("docs/demo/", "docs/screenshots/")) and not (ROOT / "docs" / "demo").exists():
                        continue          # 装好的程序里没有首页用的图（.gitattributes 里不打进安装包）
                    target = (f.parent / path).resolve() if path else f
                    self.assertTrue(target.exists(), "指向的文件不存在")
                    if frag:
                        self.assertIn(frag, self.anchors(target.read_text(encoding="utf-8")), "没有这个小标题")

    def test_front_page_stays_short(self):
        for page in ("README.md", "README.zh-CN.md"):
            self.assertLess(len((ROOT / page).read_text(encoding="utf-8").splitlines()), 130, page)

    def test_changelog_covers_this_version(self):
        import updater
        for page in ("CHANGELOG.md", "docs/CHANGELOG.zh-CN.md"):
            self.assertIn(f"## {updater.VERSION}\n", (ROOT / page).read_text(encoding="utf-8"), page)

    def test_download_link_matches_the_release_script(self):
        import updater
        name = f"{updater.NAME}.zip"
        self.assertIn('f"{updater.NAME}.zip"', (ROOT / "dev" / "release.py").read_text(encoding="utf-8"))
        for page in ("README.md", "README.zh-CN.md"):
            self.assertIn(f"https://github.com/{updater.REPO}/releases/latest/download/{name}", (ROOT / page).read_text(encoding="utf-8"), page)


if __name__ == "__main__":
    unittest.main()
