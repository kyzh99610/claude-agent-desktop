"""自动更新（2026-12-17 用户要的“更简单方便安全的自动更新”）。

怎么用：程序每天看一次 GitHub 上的最新版本；有新的就在后台下载、核对签名，放进沙盒碰不到的 .claude-private/update；
下次打开时自动装上，也可以点左下角的“现在更新”马上装（重启一下后台，窗口自动刷新）。

为什么安全：
- 每个版本发布时用只存在发布者电脑上的私钥签名（dev/release.py）。这里只认签名对得上、版本比现在新的：
  就算 GitHub 账号被盗、下载被人中途换掉，假的更新也装不上；也不能拿旧版本的签名把你降回有漏洞的旧版
- 只从 GitHub 下载（https，跳转也只认 GitHub 的地址），大小、sha256 都要和签名里记的一样
- 压缩包里只要有一个文件的路径不对（..、绝对路径、链接），或者碰到你的数据（.env、对话历史、工作文件夹、
  .claude-private……），整个更新都不装
- 只换程序自己的文件，替换前先备份，中途出错全部换回去；要装新的库时先装库，装不上就整个不更新
- 用 git 下载的副本（开发用）不自动更新，用 git pull

装更新的那一步（apply）在单独的进程里做：等后台退出，再换文件、装库，最后重新打开程序。
这个进程只用 Python 自带的模块（不加载第三方库，装新库时才不会被自己占着）。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

if __name__ != "__main__":
    from common import _t
else:                                   # 装更新的进程：不加载 common（它会带进第三方库）
    def _t(key: str, *args) -> str:
        return key.format(*args) if args else key

VERSION = "1.4.0"
APP_ID = "claude-agent-desktop"          # 改名叫 Farsail 以前的名字。写在签名里，以前的版本靠它认更新：不能改
NAME = "farsail"                         # 安装包文件名用的
REPO = "kyzh99610/farsail"               # 1.3.7 及以前是 kyzh99610/claude-agent-desktop，GitHub 会自动跳转
API = f"https://api.github.com/repos/{REPO}/releases/latest"
# 发布用的签名公钥（Ed25519）。对应的私钥只在发布者电脑上（.claude-private/release-signing.pem，见 dev/release.py）
PUBLIC_KEY = "It27/tHJcgnTTanr3LUTirh3yynK/o06bH8RQ14okGs="
HOSTS = {"api.github.com", "github.com", "codeload.github.com", "objects.githubusercontent.com",
         "release-assets.githubusercontent.com"}
ROOT = Path(__file__).resolve().parent.parent
STAGE = ROOT / ".claude-private" / "update"      # 和 common.PRIVATE 同一个文件夹：沙盒不准读写
LOG = ROOT / "logs" / "update.log"
MAX_ZIP = 80 * 1024 * 1024
MAX_FILES = 5000
MAX_UNPACKED = 300 * 1024 * 1024
USER_AGENT = "farsail-updater"

# 压缩包里不许出现的地方：你的数据和装好的环境（和 .gitignore 对应）。batch/input 里只许自带的示例
_KEEP = re.compile(r"(?i)^(\.env(?!\.example$)[^/]*|\.venv[^/]*|\.claude-home|\.claude-private|workspace|logs|\.git"
                   r"|\.tools-[^/]*|node_modules|batch/state\.json|batch/output|batch/input)(/|$)")
_RESERVED = re.compile(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$")


class UpdateError(Exception):
    pass


def parse(v: str) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})", str(v or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def dev_checkout(root: Path = ROOT) -> bool:
    """用 git 下载的副本（开发用）：不自动更新，免得把没提交的改动盖掉。"""
    return (root / ".git").exists()


def safe_path(path: str) -> bool:
    """压缩包里的一个文件路径能不能装：相对路径、不往上跳、不碰你的数据、Windows 能用的名字。"""
    if not path or len(path) > 240 or path.startswith(("/", "\\")) or "\\" in path or ":" in path or "\0" in path:
        return False
    parts = path.split("/")
    # ~1 这种是 Windows 的短文件名（WORKSP~1 就是 workspace）：能绕过下面按名字的检查，一律不要
    if any(p in ("", ".", "..") or p != p.strip() or p.endswith(".") or _RESERVED.match(p) or re.search(r"~\d", p)
           for p in parts):
        return False
    if _KEEP.match(path) and not re.match(r"batch/input/示例-[^/]+$", path):
        return False
    return True


def check_zip(data: bytes) -> list[str]:
    """检查整个压缩包；返回里面的文件。有一处不对就整个不认（UpdateError）。"""
    import io
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise UpdateError(_t("下载的更新不是有效的压缩包：{0}", e)) from None
    names, seen, total = [], set(), 0
    for info in z.infolist():
        if info.is_dir():
            continue
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            raise UpdateError(_t("更新里有不该有的文件（{0}），不装", info.filename))
        if not safe_path(info.filename):
            raise UpdateError(_t("更新里有不该有的文件（{0}），不装", info.filename))
        if info.filename.lower() in seen:
            raise UpdateError(_t("更新里有不该有的文件（{0}），不装", info.filename))
        seen.add(info.filename.lower())
        total += info.file_size
        names.append(info.filename)
    if len(names) > MAX_FILES or total > MAX_UNPACKED:
        raise UpdateError(_t("更新的文件太多或太大，不装"))
    for must in ("app/gui.py", "app/updater.py", "requirements.txt"):
        if must not in names:
            raise UpdateError(_t("更新里少了 {0}，不装", must))
    return names


def verify(data: bytes, sig: bytes, key: str | None = None) -> bool:
    """data 的 Ed25519 签名（base64 文本）对不对得上发布公钥。"""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        pk = Ed25519PublicKey.from_public_bytes(base64.b64decode(key or PUBLIC_KEY, validate=True))
        pk.verify(base64.b64decode(sig.strip(), validate=True), data)
        return True
    except (InvalidSignature, ValueError, binascii.Error):
        return False


def check_manifest(raw: bytes, sig: bytes) -> dict:
    """签名过的版本说明（release.json）：签名对、是这个程序的、版本比现在新、各项写法都对。"""
    if not verify(raw, sig):
        raise UpdateError(_t("新版本的签名对不上，不装（可能是假的更新）"))
    try:
        m = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise UpdateError(_t("新版本的说明文件不对，不装")) from None
    v = parse(m.get("version", "")) if isinstance(m, dict) else None
    ok = (isinstance(m, dict) and m.get("app") == APP_ID and v is not None
          and isinstance(m.get("zip"), str) and re.fullmatch(r"[\w.-]{1,100}\.zip", m["zip"])
          and isinstance(m.get("size"), int) and 0 < m["size"] <= MAX_ZIP
          and isinstance(m.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", m["sha256"])
          and isinstance(m.get("removed", []), list)
          and all(isinstance(p, str) and safe_path(p) for p in m.get("removed", [])))
    if not ok:
        raise UpdateError(_t("新版本的说明文件不对，不装"))
    if v <= parse(VERSION):
        raise UpdateError(_t("签名里的版本（{0}）不比现在的新，不装", m["version"]))
    return m


def _check_url(url: str) -> None:
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or (u.hostname or "").lower() not in HOSTS or u.username or u.password or u.port not in (None, 443):
        raise UpdateError(_t("更新的下载地址不是 GitHub（{0}），不下载", u.hostname or url[:60]))


class _Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)                  # 跳转也只认 GitHub 的地址
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_Redirect)


def _get(url: str, limit: int, accept: str = "application/octet-stream") -> bytes:
    _check_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    try:
        with _OPENER.open(req, timeout=60) as r:
            data = r.read(limit + 1)
    except UpdateError:
        raise
    except Exception as e:  # noqa: BLE001  （断网、超时、GitHub 报错）
        raise UpdateError(_t("连不上 GitHub：{0}", e)) from None
    if len(data) > limit:
        raise UpdateError(_t("下载的安装包和签名里记的不一样，不装"))
    return data


def latest() -> dict | None:
    """GitHub 上的最新版本；不比现在新就返回 None。"""
    raw = _get(API, 2_000_000, "application/vnd.github+json")
    try:
        data = json.loads(raw)
        tag = str(data.get("tag_name") or "")
        assets = {a["name"]: a["browser_download_url"] for a in data.get("assets") or []
                  if isinstance(a, dict) and isinstance(a.get("name"), str) and isinstance(a.get("browser_download_url"), str)}
    except (ValueError, AttributeError, KeyError):
        raise UpdateError(_t("连不上 GitHub：{0}", "bad JSON")) from None
    v = parse(tag)
    if v is None or v <= parse(VERSION):
        return None
    url = str(data.get("html_url") or "")
    if not url.startswith(f"https://github.com/{REPO}/releases/"):
        url = f"https://github.com/{REPO}/releases"
    return {"version": ".".join(map(str, v)), "url": url, "assets": assets}


def download(info: dict, stage: Path = STAGE) -> dict:
    """下载、核对，放进 stage。都对了才写 ready.json（最后一步），返回签名里的版本说明。"""
    assets = info["assets"]
    if "release.json" not in assets or "release.json.sig" not in assets:
        raise UpdateError(_t("新版本 v{0} 没有签名，不自动装（可以去 GitHub 手动下载）", info["version"]))
    raw = _get(assets["release.json"], 512_000)
    sig = _get(assets["release.json.sig"], 4096)
    m = check_manifest(raw, sig)
    if parse(m["version"]) != parse(info["version"]):
        raise UpdateError(_t("签名里的版本（{0}）和 GitHub 上标的不一样，不装", m["version"]))
    if m["zip"] not in assets:
        raise UpdateError(_t("新版本 v{0} 没有签名，不自动装（可以去 GitHub 手动下载）", m["version"]))
    data = _get(assets[m["zip"]], m["size"])
    if len(data) != m["size"] or hashlib.sha256(data).hexdigest() != m["sha256"]:
        raise UpdateError(_t("下载的安装包和签名里记的不一样，不装"))
    check_zip(data)
    if stage.exists():
        shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True, exist_ok=True)
    (stage / "update.zip").write_bytes(data)
    (stage / "release.json").write_bytes(raw)
    (stage / "release.json.sig").write_bytes(sig)
    (stage / "ready.json").write_text(json.dumps({"version": m["version"], "url": info.get("url", "")}), encoding="utf-8")
    return m


def staged(stage: Path = STAGE) -> dict | None:
    """已经下载好、核对过、还能装的更新（每次都重新核对签名和 sha256）；没有就 None。"""
    try:
        ready = json.loads((stage / "ready.json").read_text(encoding="utf-8"))
        m = check_manifest((stage / "release.json").read_bytes(), (stage / "release.json.sig").read_bytes())
        data = (stage / "update.zip").read_bytes()
    except (OSError, ValueError, UpdateError):
        return None
    if len(data) != m["size"] or hashlib.sha256(data).hexdigest() != m["sha256"]:
        return None
    return {**m, "url": ready.get("url") or f"https://github.com/{REPO}/releases"}


def result(stage: Path = STAGE) -> dict | None:
    """上一次装更新的结果（装更新的进程写的）。"""
    try:
        r = json.loads((stage / "result.json").read_text(encoding="utf-8"))
        return r if isinstance(r, dict) else None
    except (OSError, ValueError):
        return None


def check_and_stage(stage: Path = STAGE) -> dict:
    """看一次有没有新版本；有就下载、核对好。返回现在的状态（给界面显示）。"""
    have = staged(stage)
    info = latest()
    if info is None:
        return {"state": "latest", "checked": time.time()}
    if have and parse(have["version"]) >= parse(info["version"]):
        return {"state": "ready", "version": have["version"], "url": have["url"], "checked": time.time()}
    m = download(info, stage)
    return {"state": "ready", "version": m["version"], "url": info["url"], "checked": time.time()}


def spawn_apply(wait_pid: int, gui_args: list[str], root: Path = ROOT) -> None:
    """开一个单独的进程去装更新：它等 wait_pid 退出，换文件，再用 gui_args 重新打开程序。"""
    exe = Path(sys.executable)
    subprocess.Popen([str(exe), str(root / "app" / "updater.py"), "apply", str(wait_pid), *gui_args],
                     cwd=str(root), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | 0x00000200,
                     close_fds=True)


# ---------- 下面是装更新的进程（只用 Python 自带的模块） ----------

def _log(msg: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def _wait_exit(pid: int, seconds: float = 90) -> bool:
    if os.name != "nt" or not pid:
        return True
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x00100000, False, pid)          # SYNCHRONIZE
    if not h:
        return True                                     # 已经退出了
    try:
        return k32.WaitForSingleObject(ctypes.c_void_p(h), int(seconds * 1000)) == 0
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def _python(exe: Path) -> Path:
    """装库用控制台版的 python.exe（pythonw 没有输出）。"""
    p = exe.with_name("python.exe")
    return p if p.exists() else exe


def apply(root: Path = ROOT, stage: Path = STAGE, pip=None) -> dict:
    """把 stage 里的更新装到 root。先核对 sha256，要装新库先装库；换文件前备份，出错全部换回去。
    pip(requirements 路径) -> (成功?, 说明)，测试时可以换掉。"""
    import io
    m = json.loads((stage / "release.json").read_text(encoding="utf-8"))
    data = (stage / "update.zip").read_bytes()
    if len(data) != m["size"] or hashlib.sha256(data).hexdigest() != m["sha256"]:
        raise UpdateError("update.zip does not match release.json")
    names = check_zip(data)
    z = zipfile.ZipFile(io.BytesIO(data))
    old_version = VERSION
    # 1. 库变了：先装库（装不上就整个不更新，文件一个都没动）
    new_req = z.read("requirements.txt")
    cur_req = (root / "requirements.txt").read_bytes() if (root / "requirements.txt").exists() else b""
    if new_req.replace(b"\r\n", b"\n") != cur_req.replace(b"\r\n", b"\n"):
        (stage / "requirements.txt").write_bytes(new_req)
        ok, why = (pip or _pip)(stage / "requirements.txt")
        if not ok:
            raise UpdateError(f"pip install failed: {why}")
    # 2. 换文件：先备份，出错全部换回去
    backup = stage / "backup"
    shutil.rmtree(backup, ignore_errors=True)
    changed: list[tuple[Path, Path | None]] = []        # (目标, 备份；None = 原来没有)
    extras_changed = False
    try:
        for name in names:
            new = z.read(name)
            target = root / name
            if target.is_file() and target.read_bytes() == new:
                continue
            if name in ("app/install_extras.py", "app/tools-node-lock.json"):
                extras_changed = True
            saved = None
            if target.exists():
                saved = backup / name
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, saved)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".update-tmp")
            tmp.write_bytes(new)
            changed.append((target, saved))
            os.replace(tmp, target)
        known = {n.lower() for n in names}
        for name in m.get("removed", []):
            target = root / name
            if (safe_path(name) and not name.startswith("batch/") and name.lower() not in known
                    and target.is_file() and not target.is_symlink()):
                saved = backup / name
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, saved)
                changed.append((target, saved))
                target.unlink()
    except Exception as e:  # noqa: BLE001  任何错都要换回去
        for target, saved in reversed(changed):
            try:
                if saved is not None:
                    shutil.copy2(saved, target)
                elif target.exists():
                    target.unlink()
            except OSError:
                pass
        for target, _s in changed:
            target.with_name(target.name + ".update-tmp").unlink(missing_ok=True)
        raise UpdateError(f"could not replace files, everything was put back: {e!r}") from None
    shutil.rmtree(backup, ignore_errors=True)
    return {"ok": True, "from": old_version, "to": m["version"], "files": len(changed), "extras": extras_changed}


def _pip(req: Path) -> tuple[bool, str]:
    py = _python(Path(sys.executable))
    try:
        r = subprocess.run([str(py), "-m", "pip", "install", "-r", str(req), "-q", "--disable-pip-version-check"],
                           check=False, capture_output=True, text=True, errors="replace", timeout=900,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, repr(e)
    return r.returncode == 0, (r.stderr or r.stdout)[-600:]


def _main(argv: list[str]) -> int:
    """python app/updater.py apply <等它退出的进程号> [重新打开程序时的参数…]"""
    if len(argv) < 2 or argv[0] != "apply":
        print(__doc__)
        return 2
    pid, gui_args = int(argv[1]), argv[2:]
    if not _wait_exit(pid):
        _log(f"apply: process {pid} did not exit, update not installed")
        return 1
    started = time.time()
    try:
        res = apply()
        _log(f"apply: {res['from']} -> {res['to']}, {res['files']} files in {time.time() - started:.1f}s")
        for f in ("ready.json", "update.zip", "release.json", "release.json.sig", "requirements.txt"):
            (STAGE / f).unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "error": str(e)[:500]}
        _log(f"apply failed: {e!r}")
    res["time"] = time.time()
    try:
        (STAGE / "result.json").write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    exe = Path(sys.executable)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | 0x00000200
    subprocess.Popen([str(exe), str(ROOT / "app" / "gui.py"), *gui_args, "--updated"], cwd=str(ROOT),
                     creationflags=flags, close_fds=True)
    if res.get("ok") and res.get("extras"):
        # 工具的安装脚本变了：程序已经打开，在后台把 Agent 用的工具补装好（几分钟；输出记在 logs/update.log）
        with LOG.open("a", encoding="utf-8") as out:
            subprocess.Popen([str(_python(exe)), str(ROOT / "app" / "install_extras.py")], cwd=str(ROOT),
                             stdout=out, stderr=subprocess.STDOUT, creationflags=flags, close_fds=True,
                             env={**os.environ, "PYTHONUTF8": "1"})
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
