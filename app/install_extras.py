"""安装附加工具（setup.bat 会自动运行；也可以单独运行，可重复运行）。

1. .venv-tools   agent 写脚本时用的 Python 库：表格、Word、PPT、PDF、画图、网页解析
2. .tools-node   生成 Word / PPT 的 Node 库，以及 dsoffice（DeepSeek 开源的 libreoffice-kit：
                 Office 文件转 PDF / 图片、重算 Excel 公式，不用安装 LibreOffice）
3. workspace/.claude/skills   Anthropic 官方技能包（Word、Excel、PPT、PDF、网页设计等；许可证见各技能文件夹）

缺 Node.js 时会跳过第 2 步，其余照常安装。

版本都固定在测试过的那一版，重装不会悄悄换成新版：
- Python 库：固定到测试过的版本，只接受修 bug 的小版本更新（~=）
- Node 库：按随项目一起的锁文件 app/tools-node-lock.json 精确安装（npm ci），连间接依赖也一模一样
- 技能包：固定到 anthropics/skills 的某一次提交（SKILLS_COMMIT），不跟着最新版变
想升级时，改这里的版本号 / 提交号，测一遍再用。
"""

from __future__ import annotations

import base64
import io
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import venv
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS_VENV = ROOT / ".venv-tools"
TOOLS_NODE = ROOT / ".tools-node"
SKILLS_DIR = ROOT / "workspace" / ".claude" / "skills"

PY_PACKAGES = [   # 2026-11-14 测试过的版本
    "pandas~=3.1.1", "numpy~=2.5.4", "openpyxl~=3.1.5", "xlsxwriter~=3.3.1", "matplotlib~=3.11.2",
    "python-docx~=1.2.0", "python-pptx~=1.0.2", "pypdf~=7.1.0", "pdfplumber~=0.11.10", "reportlab~=5.1.0",
    "pillow~=13.0.0", "requests~=2.34.2", "beautifulsoup4~=4.15.0", "lxml~=6.1.3", "markdown~=3.11.3",
    "jinja2~=3.1.6", "tabulate~=0.10.0", "charset-normalizer~=3.5.2", "markitdown[docx,pptx,xlsx,pdf]~=0.1.9",
]
NODE_OVERRIDES = {"fflate": "^0.8.3", "image-size": "^2.0.3"}
NODE_LOCK = ROOT / "app" / "tools-node-lock.json"     # 测试过的完整依赖树（43 个包；锁文件里另有一条是根项目自己）
# anthropics/skills 2026-11-14 的提交 “Update docx, pptx, xlsx, and pdf skills (#2217)”，和现在装着的一模一样
SKILLS_COMMIT = "1780c5e5a552fd4d1c9d6a7b0cab26b0c2bef064"
SKILLS_ZIP = f"https://github.com/anthropics/skills/archive/{SKILLS_COMMIT}.zip"
SKILLS = ["docx", "xlsx", "pptx", "pdf", "frontend-design", "skill-creator", "doc-coauthoring", "canvas-design",
          "theme-factory"]


def say(msg: str) -> None:
    print(msg, flush=True)


def install_python() -> bool:
    say("[1/4] 安装 agent 用的 Python 库（第一次大约 1~3 分钟）…")
    py = TOOLS_VENV / "Scripts" / "python.exe"
    # 环境还在、但跑不起来（升级 Python 后卸了旧版本，会报 No Python at …）：删掉重建。以前只看文件在不在，
    # 重跑 setup 永远修不好，Agent 运行的每个 python 命令也都指到这个坏环境
    if py.exists() and subprocess.run([str(py), "-c", "pass"], capture_output=True).returncode != 0:
        say("      原来的工具环境跑不起来了（多半是换过 Python 版本），重新建一个…")
        shutil.rmtree(TOOLS_VENV, ignore_errors=True)
    if not py.exists():
        venv.EnvBuilder(with_pip=True, clear=True).create(TOOLS_VENV)
    r = subprocess.run([str(py), "-m", "pip", "install", "-q", "--disable-pip-version-check", *PY_PACKAGES])
    if r.returncode:
        say("      失败了，检查网络后重新运行 setup.bat。")
        return False
    say("      完成。")
    return True


def install_node() -> bool:
    say("[2/4] 安装 Word/PPT 生成库和 dsoffice（约 190MB）…")
    npm = shutil.which("npm")
    if not npm:
        say("      没找到 Node.js，跳过。需要的话去 https://nodejs.org 安装 LTS 版，再运行一次 setup.bat。")
        return True
    TOOLS_NODE.mkdir(exist_ok=True)
    # overrides：把两个有已知问题的底层库升到已修复的版本（fflate 解压畸形压缩包会卡死、image-size 解析冷门图片会卡死）
    (TOOLS_NODE / "package.json").write_text(json.dumps({
        "dependencies": {"@deepseek-ai/libreoffice-kit": "^0.1.3", "docx": "^9.15.4", "pptxgenjs": "^4.0.1"},
        "overrides": NODE_OVERRIDES,
    }, indent=2), encoding="utf-8")
    flags = ["--silent", "--no-audit", "--no-fund", "--ignore-scripts", "--prefix", str(TOOLS_NODE)]
    r = None
    if NODE_LOCK.exists():
        # 按锁文件精确安装：每个包（包括间接依赖）都是测试过的那一版
        shutil.copyfile(NODE_LOCK, TOOLS_NODE / "package-lock.json")
        r = subprocess.run([npm, "ci", *flags])
        if r.returncode:
            say("      按锁文件安装没成功，改用普通安装（版本可能比测试时新一点）…")
    if r is None or r.returncode:
        r = subprocess.run([npm, "install", *flags])
    if r.returncode:
        say("      失败了（不影响其他功能）。检查网络后可以重新运行 setup.bat。")
        return False
    say("      完成。")
    return True


def install_skills() -> bool:
    say("[3/4] 下载 Anthropic 官方技能包…")
    try:
        with urllib.request.urlopen(SKILLS_ZIP, timeout=120) as resp:
            data = resp.read()
        zipfile.ZipFile(io.BytesIO(data)).testzip()
    except Exception as e:  # noqa: BLE001  连接中途断开（IncompleteRead）、代理返回网页（BadZipFile）都不是 OSError，以前直接崩溃
        say(f"      下载失败（{e}），不影响其他功能。之后可以重新运行 setup.bat。")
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
                say(f"      - 没找到 {name}，跳过")
    return True


def create_shortcut() -> bool:
    """在桌面放一个“Claude 助手”快捷方式（不弹黑色命令行窗口）。"""
    say("[4/4] 创建桌面快捷方式…")
    pythonw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    icon = ROOT / "app" / "gui" / "icon.ico"
    if not pythonw.exists():
        say("      没找到 .venv，跳过。")
        return False
    # 桌面路径可能有中文（比如“桌面”或中文用户名）：让 PowerShell 用 UTF-8 输出，再按 UTF-8 读
    query = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; [Environment]::GetFolderPath('Desktop')"
    out = subprocess.run(["powershell", "-NoProfile", "-EncodedCommand",
                          base64.b64encode(query.encode("utf-16-le")).decode("ascii")], capture_output=True)
    desktop = out.stdout.decode("utf-8", "replace").strip()
    if not desktop:
        say("      找不到桌面文件夹，跳过。可以直接双击 gui.bat。")
        return False
    lnk = Path(desktop) / "Claude 助手.lnk"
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
        say("      失败了（程序所在的路径里可能有特殊字符）。可以直接双击 gui.bat。")
        return False
    tmp.replace(lnk)
    say(f"      已创建：{lnk}")
    return True


def main() -> int:
    ok = install_python()
    ok = install_node() and ok
    ok = install_skills() and ok
    ok = create_shortcut() and ok
    say("附加工具安装完成。" if ok else "部分附加工具没装上，按上面的提示处理；基本功能不受影响。")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
