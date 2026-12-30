"""安装附加工具（setup.bat 会自动运行；也可以单独运行，可重复运行）。

1. .venv-tools   agent 写脚本时用的 Python 库：表格、Word、PPT、PDF、画图、网页解析；
                 写代码用的 ruff（查错 + 排版）、pytest（跑测试）、pyyaml
2. .tools-node   生成 Word / PPT 的 Node 库，dsoffice（DeepSeek 开源的 libreoffice-kit：
                 Office 文件转 PDF / 图片、重算 Excel 公式，不用安装 LibreOffice）；
                 写 JavaScript 用的 typescript（类型检查）、eslint（查错）、prettier（排版）；浏览器工具 Playwright MCP
3. .tools-browser   浏览器工具在安全沙盒里用的无界面 Chromium（Playwright 官方那份；Edge 在沙盒里起不来）
4. .tools-bin    命令行小工具：pandoc（Word 技能读 .docx 用它）、ripgrep（rg，快速搜文件内容；沙盒里没有 grep）
5. workspace/.claude/skills   Anthropic 官方技能包（Word、Excel、PPT、PDF、网页设计等；许可证见各技能文件夹）

缺 Node.js 时会跳过第 2、3 步，其余照常安装。

版本都固定在测试过的那一版，重装不会悄悄换成新版：
- Python 库：固定到测试过的版本，只接受修 bug 的小版本更新（~=）
- Node 库：按随项目一起的锁文件 app/tools-node-lock.json 精确安装（npm ci），连间接依赖也一模一样
- 浏览器：用锁文件里那一版 Playwright 自己的安装命令，装它对应的那一版 Chromium
- 命令行小工具：固定版本，下载后对照官方发布页上的 SHA-256，对不上就不装
- 技能包：固定到 anthropics/skills 的某一次提交（SKILLS_COMMIT），不跟着最新版变
想升级时，改这里的版本号 / 提交号，测一遍再用。
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import venv
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from i18n_lite import UI_LANG, _t  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TOOLS_VENV = ROOT / ".venv-tools"
TOOLS_NODE = ROOT / ".tools-node"
TOOLS_BROWSER = ROOT / ".tools-browser"
TOOLS_BIN = ROOT / ".tools-bin"
SKILLS_DIR = ROOT / "workspace" / ".claude" / "skills"

PY_PACKAGES = [   # 2026-11-14 测试过的版本（ruff、pytest、pyyaml 是 2026-12-10 加的）
    "pandas~=3.1.1", "numpy~=2.5.4", "openpyxl~=3.1.5", "xlsxwriter~=3.3.1", "matplotlib~=3.11.2",
    "python-docx~=1.2.0", "python-pptx~=1.0.2", "pypdf~=7.1.0", "pdfplumber~=0.11.10", "reportlab~=5.1.0",
    "pillow~=13.0.0", "requests~=2.34.2", "beautifulsoup4~=4.15.0", "lxml~=6.1.3", "markdown~=3.11.3",
    "jinja2~=3.1.6", "tabulate~=0.10.0", "charset-normalizer~=3.5.2", "markitdown[docx,pptx,xlsx,pdf]~=0.1.9",
    "ruff~=0.17.7", "pytest~=9.2.0", "pyyaml~=6.0.4",
]
NODE_DEPS = {
    "@deepseek-ai/libreoffice-kit": "^0.1.3", "docx": "^9.15.4", "pptxgenjs": "^4.0.1",
    # 2026-12-10 加：浏览器工具（固定 0.0.83：common.BROWSER_BLOCKED 按这一版的工具列表写的，新版可能多出没管住的工具）
    "@playwright/mcp": "0.0.83",
    # 写 JavaScript / TypeScript 用：类型检查、查错、排版
    "typescript": "^7.0.2", "eslint": "^10.16.0", "@eslint/js": "^10.0.1", "globals": "^17.15.0", "prettier": "^3.10.2",
}
NODE_OVERRIDES = {"fflate": "^0.8.3", "image-size": "^2.0.3"}
# 命令行小工具：官方发布页上的固定版本和 SHA-256（GitHub 发布页给的 digest）
CLI_TOOLS = [
    ("pandoc", "https://github.com/jgm/pandoc/releases/download/3.14/pandoc-3.14-windows-x86_64.zip",
     "0144b96e8c7b023fd382ec5ef5bdc475e873f1019d6fa72502492df2c9a94a3b", "pandoc.exe"),
    ("ripgrep", "https://github.com/BurntSushi/ripgrep/releases/download/16.0.0/ripgrep-16.0.0-x86_64-pc-windows-msvc.zip",
     "f418ae83e63046a94a7b5f3a44bf3a169f66e689164856ecee02547131c73931", "rg.exe"),
]
NODE_LOCK = ROOT / "app" / "tools-node-lock.json"     # 测试过的完整依赖树（147 个包；锁文件里另有一条是根项目自己）
# anthropics/skills 2026-11-14 的提交 “Update docx, pptx, xlsx, and pdf skills (#2217)”，和现在装着的一模一样
SKILLS_COMMIT = "1780c5e5a552fd4d1c9d6a7b0cab26b0c2bef064"
SKILLS_ZIP = f"https://github.com/anthropics/skills/archive/{SKILLS_COMMIT}.zip"
SKILLS = ["docx", "xlsx", "pptx", "pdf", "frontend-design", "skill-creator", "doc-coauthoring", "canvas-design",
          "theme-factory"]


def say(msg: str) -> None:
    print(msg, flush=True)


def install_python() -> bool:
    say(_t("[1/6] 安装 agent 用的 Python 库（第一次大约 1~3 分钟）…"))
    py = TOOLS_VENV / "Scripts" / "python.exe"
    # 环境还在、但跑不起来（升级 Python 后卸了旧版本，会报 No Python at …）：删掉重建。以前只看文件在不在，
    # 重跑 setup 永远修不好，Agent 运行的每个 python 命令也都指到这个坏环境
    if py.exists() and subprocess.run([str(py), "-c", "pass"], capture_output=True).returncode != 0:
        say(_t("      原来的工具环境跑不起来了（多半是换过 Python 版本），重新建一个…"))
        shutil.rmtree(TOOLS_VENV, ignore_errors=True)
    if not py.exists():
        venv.EnvBuilder(with_pip=True, clear=True).create(TOOLS_VENV)
    r = subprocess.run([str(py), "-m", "pip", "install", "-q", "--disable-pip-version-check", *PY_PACKAGES])
    if r.returncode:
        say(_t("      失败了，检查网络后重新运行 setup.bat。"))
        return False
    say(_t("      完成。"))
    return True


def install_node() -> bool:
    say(_t("[2/6] 安装 Word/PPT 生成库、dsoffice、写代码用的工具和浏览器工具（约 260MB）…"))
    npm = shutil.which("npm")
    if not npm:
        say(_t("      没找到 Node.js，跳过。需要的话去 https://nodejs.org 安装 LTS 版，再运行一次 setup.bat。"))
        return True
    TOOLS_NODE.mkdir(exist_ok=True)
    # overrides：把两个有已知问题的底层库升到已修复的版本（fflate 解压畸形压缩包会卡死、image-size 解析冷门图片会卡死）
    (TOOLS_NODE / "package.json").write_text(json.dumps({
        "dependencies": NODE_DEPS,
        "overrides": NODE_OVERRIDES,
    }, indent=2), encoding="utf-8")
    flags = ["--silent", "--no-audit", "--no-fund", "--ignore-scripts", "--prefix", str(TOOLS_NODE)]
    r = None
    if NODE_LOCK.exists():
        # 按锁文件精确安装：每个包（包括间接依赖）都是测试过的那一版
        shutil.copyfile(NODE_LOCK, TOOLS_NODE / "package-lock.json")
        r = subprocess.run([npm, "ci", *flags])
        if r.returncode:
            say(_t("      按锁文件安装没成功，改用普通安装（版本可能比测试时新一点）…"))
    if r is None or r.returncode:
        r = subprocess.run([npm, "install", *flags])
    if r.returncode:
        say(_t("      失败了（不影响其他功能）。检查网络后可以重新运行 setup.bat。"))
        return False
    # npm 给每个命令放了 .ps1 和 .cmd 两个启动文件。PowerShell 优先用 .ps1，而 Windows 默认不许运行 .ps1 脚本
    # （2026-12-10 实测：沙盒里 Agent 打 tsc、eslint、prettier 全报“running scripts is disabled”）。删掉 .ps1，PowerShell 就用 .cmd
    for ps1 in (TOOLS_NODE / "node_modules" / ".bin").glob("*.ps1"):
        ps1.unlink(missing_ok=True)
    say(_t("      完成。"))
    return True


def install_browser() -> bool:
    """浏览器工具在安全沙盒里用的无界面 Chromium。用锁文件里那一版 Playwright 自己的安装命令装，版本和 MCP 对得上。
    2026-12-10 实测：电脑自带的 Edge 在低完整性级别下起不来；这份 Chromium 加 --no-sandbox 可以（整个进程本来就在沙盒里）。"""
    say(_t("[3/6] 下载浏览器工具在安全沙盒里用的 Chromium（装好约 290MB）…"))
    node = shutil.which("node")
    cli = TOOLS_NODE / "node_modules" / "playwright-core" / "cli.js"
    if not node or not cli.exists():
        say(_t("      上一步的 Node 库没装上，跳过（沙盒里就没有浏览器工具，其他功能不受影响）。"))
        return True
    env = dict(os.environ, PLAYWRIGHT_BROWSERS_PATH=str(TOOLS_BROWSER))
    r = subprocess.run([node, str(cli), "install", "chromium-headless-shell"], env=env)
    if r.returncode or not browser_exe():
        say(_t("      失败了（不影响其他功能）。检查网络后可以重新运行 setup.bat。"))
        return False
    say(_t("      完成。"))
    return True


def browser_exe() -> Path | None:
    return next(TOOLS_BROWSER.glob("chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe"), None)


def install_cli_tools() -> bool:
    say(_t("[4/6] 下载命令行小工具 pandoc、ripgrep（下载约 45MB，装好约 240MB）…"))
    ok = True
    for name, url, sha, exe in CLI_TOOLS:
        dest = TOOLS_BIN / name
        mark = dest / ".sha256"           # 记下装的是哪一份：以后这里换了版本号，重跑 setup.bat 会换成新的
        if mark.exists() and mark.read_text(encoding="utf-8").strip() == sha and next(dest.rglob(exe), None):
            say(_t('      {0} 已经装好', name))
            continue
        try:
            with urllib.request.urlopen(url, timeout=300) as resp:
                data = resp.read()
        except Exception as e:  # noqa: BLE001
            say(_t('      {0} 下载失败（{1}），不影响其他功能。之后可以重新运行 setup.bat。', name, e))
            ok = False
            continue
        if hashlib.sha256(data).hexdigest() != sha:
            say(_t('      {0} 下载的文件和官方发布的对不上（可能被网络中途改过），不装。', name))
            ok = False
            continue
        shutil.rmtree(dest, ignore_errors=True)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            zf.extractall(dest)          # 整个文件夹放进去：许可证文件也留着
        mark.write_text(sha, encoding="utf-8")
        say(f"      + {name}")
    return ok


def install_skills() -> bool:
    say(_t("[5/6] 下载 Anthropic 官方技能包…"))
    try:
        with urllib.request.urlopen(SKILLS_ZIP, timeout=120) as resp:
            data = resp.read()
        zipfile.ZipFile(io.BytesIO(data)).testzip()
    except Exception as e:  # noqa: BLE001  连接中途断开（IncompleteRead）、代理返回网页（BadZipFile）都不是 OSError，以前直接崩溃
        say(_t('      下载失败（{0}），不影响其他功能。之后可以重新运行 setup.bat。', e))
        return False
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(io.BytesIO(data)) as zf:
        zf.extractall(tmp)
        roots = [p for p in Path(tmp).iterdir() if p.is_dir()]
        src = roots[0] / "skills" if roots else Path(tmp)
        for name in SKILLS:
            if (src / name / "SKILL.md").exists():
                shutil.rmtree(SKILLS_DIR / name, ignore_errors=True)
                shutil.copytree(src / name, SKILLS_DIR / name)
                say(f"      + {name}")
            else:
                say(_t('      - 没找到 {0}，跳过', name))
    return True


def shortcut_path(desktop: Path, lang: str) -> Path:
    """中文界面叫“Claude 助手”，别的语言叫“Claude Helper”（窗口里、说明书里也是这么叫的）。
    桌面上已经有其中一个就更新它，不再多放一个。"""
    names = ["Claude 助手.lnk", "Claude Helper.lnk"]
    if not lang.startswith("zh"):
        names.reverse()
    return next((desktop / n for n in names if (desktop / n).exists()), desktop / names[0])


def create_shortcut() -> bool:
    """在桌面放一个快捷方式（不弹黑色命令行窗口）。"""
    say(_t("[6/6] 创建桌面快捷方式…"))
    pythonw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    icon = ROOT / "app" / "gui" / "icon.ico"
    if not pythonw.exists():
        say(_t("      没找到 .venv，跳过。"))
        return False
    # 桌面路径可能有中文（比如“桌面”或中文用户名）：让 PowerShell 用 UTF-8 输出，再按 UTF-8 读
    query = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; [Environment]::GetFolderPath('Desktop')"
    out = subprocess.run(["powershell", "-NoProfile", "-EncodedCommand",
                          base64.b64encode(query.encode("utf-16-le")).decode("ascii")], capture_output=True)
    desktop = out.stdout.decode("utf-8", "replace").strip()
    if not desktop:
        say(_t("      找不到桌面文件夹，跳过。可以直接双击 gui.bat。"))
        return False
    lnk = shortcut_path(Path(desktop), UI_LANG)
    tmp = Path(desktop) / "Claude-Assistant-tmp.lnk"   # 创建快捷方式的系统组件不认中文文件名：先用英文名，再改名

    def q(p) -> str:  # PowerShell 单引号字符串
        return "'" + str(p).replace("'", "''") + "'"

    script = (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({q(tmp)}); "
              f"$s.TargetPath = {q(pythonw)}; $s.Arguments = {q(chr(34) + str(ROOT / 'app' / 'gui.py') + chr(34))}; "
              f"$s.WorkingDirectory = {q(ROOT)}; $s.Description = 'Claude Assistant'; "
              + (f"$s.IconLocation = {q(str(icon) + ',0')}; " if icon.exists() else "")
              + "$s.Save()")
    # 用 -EncodedCommand（UTF-16 base64），中文名字才不会变成问号
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    r = subprocess.run(["powershell", "-NoProfile", "-EncodedCommand", encoded], capture_output=True, text=True)
    if r.returncode or not tmp.exists():
        say(_t("      失败了（程序所在的路径里可能有特殊字符）。可以直接双击 gui.bat。"))
        return False
    tmp.replace(lnk)
    say(_t('      已创建：{0}', lnk))
    return True


def main() -> int:
    ok = install_python()
    ok = install_node() and ok
    ok = install_browser() and ok
    ok = install_cli_tools() and ok
    ok = install_skills() and ok
    ok = create_shortcut() and ok
    say(_t("附加工具安装完成。") if ok else _t("部分附加工具没装上，按上面的提示处理；基本功能不受影响。"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
