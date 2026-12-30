"""发布新版本（给维护的人用）：打包、签名、上传到 GitHub Releases，装好的程序就能自动更新。

用法（在用 git 下载的副本里）：
  1. 把 app/updater.py 里的 VERSION 改成新版本号，提交、推上去，等 GitHub 上的自检通过
  2. python dev/release.py --notes 更新说明.md          正式发布（打 v<VERSION> 标签）
     python dev/release.py --dry-run 输出文件夹          只打包、签名，不上传（试一试）

签名私钥：.claude-private/release-signing.pem（Ed25519；只在发布者电脑上，沙盒读不到，不进 git）。
丢了就再也发不出装好的程序认的更新（只能让大家手动下载一次带新公钥的版本），记得另外备份一份。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import updater  # noqa: E402

KEY = ROOT / ".claude-private" / "release-signing.pem"


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, encoding="utf-8",
                          check=True).stdout


def sign(data: bytes, key_file: Path = KEY) -> bytes:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = serialization.load_pem_private_key(key_file.read_bytes(), password=None)
    assert isinstance(key, Ed25519PrivateKey), "签名私钥不是 Ed25519"
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    if base64.b64encode(pub).decode() != updater.PUBLIC_KEY:
        sys.exit("签名私钥和 app/updater.py 里的 PUBLIC_KEY 对不上：装好的程序不会认这次的签名")
    return base64.b64encode(key.sign(data))


def build(out: Path, commit: str = "HEAD", key_file: Path = KEY) -> list[Path]:
    """打包 commit 这一版：安装包、签名过的 release.json 和签名。返回要上传的文件。"""
    version = updater.VERSION
    sha = git("rev-parse", commit).strip()
    tree_version = git("show", f"{sha}:app/updater.py")
    if f'VERSION = "{version}"' not in tree_version:
        sys.exit(f"{commit} 里的 app/updater.py 版本号不是 {version}（先提交改好的版本号）")
    out.mkdir(parents=True, exist_ok=True)
    zip_name = f"{updater.APP_ID}-{version}.zip"
    zip_path = out / zip_name
    git("archive", "--format=zip", "-o", str(zip_path), sha)
    data = zip_path.read_bytes()
    names = updater.check_zip(data)              # 和装的时候同一套检查：发出去的一定装得上
    # 以前发过、这一版没有了的文件：装更新时删掉（比如改名、删掉的测试，留着会在 test.bat 里出错）
    ever = {p for p in git("log", "--format=", "--name-only", "--no-renames", sha).splitlines() if p.strip()}
    removed = sorted(p for p in ever - set(names) if updater.safe_path(p) and not p.startswith("batch/"))
    manifest = {"app": updater.APP_ID, "version": version, "commit": sha, "zip": zip_name, "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(), "removed": removed}
    raw = json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8")
    sig = sign(raw, key_file)
    if not updater.verify(raw, sig):
        sys.exit("签名自检没通过")
    (out / "release.json").write_bytes(raw)
    (out / "release.json.sig").write_bytes(sig)
    # 同一个包再放一份、名字里不带版本号：首页的“下载”按钮能一直指向最新版。自动更新只认上面带版本号的那个
    fixed = out / f"{updater.APP_ID}.zip"
    fixed.write_bytes(data)
    print(f"v{version}  {sha[:7]}  {len(names)} 个文件  {len(data) / 1024:.0f} KB  删除 {len(removed)} 个旧文件")
    return [fixed, zip_path, out / "release.json", out / "release.json.sig"]


def main() -> None:
    ap = argparse.ArgumentParser(description="打包、签名、发布新版本")
    ap.add_argument("--notes", type=Path, help="更新说明（Markdown 文件）")
    ap.add_argument("--dry-run", type=Path, metavar="DIR", help="只打包、签名到 DIR，不上传")
    a = ap.parse_args()
    if a.dry_run:
        build(a.dry_run)
        return
    if not a.notes or not a.notes.is_file():
        sys.exit("要发布的话给一个更新说明文件：--notes 文件.md")
    tag = f"v{updater.VERSION}"
    if git("status", "--porcelain").strip():
        sys.exit("还有没提交的改动")
    git("fetch", "-q", "origin")
    head, remote = git("rev-parse", "HEAD").strip(), git("rev-parse", "origin/main").strip()
    if head != remote:
        sys.exit("这一版还没推到 GitHub（或者 GitHub 上有更新的提交）：先同步")
    if git("ls-remote", "--tags", "origin", f"refs/tags/{tag}").strip():
        sys.exit(f"GitHub 上已经有 {tag} 了：先改 app/updater.py 里的版本号")
    with tempfile.TemporaryDirectory() as d:
        files = build(Path(d), head)
        subprocess.run(["gh", "release", "create", tag, "--repo", updater.REPO, "--target", head, "--title", tag,
                        "--notes-file", str(a.notes), "--latest", *map(str, files)], check=True)
    print(f"已发布 {tag}")


if __name__ == "__main__":
    main()
