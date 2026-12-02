#!/usr/bin/env python3
"""Install the diagnostic skill and optional command-line entry points."""
import argparse
import os
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description="安装 clash-proxy-doctor")
    parser.add_argument("--dest", type=Path, default=Path.home() / ".workbuddy/skills/clash-proxy-doctor")
    parser.add_argument("--bin", action="store_true", help="在 ~/.local/bin 创建 clash-doctor、clash-bench、clash-fix、clash-region、clash-feel")
    args = parser.parse_args()
    dest = args.dest.expanduser().resolve()
    files = [ROOT / name for name in ("SKILL.md", "README.md", "LICENSE", "CHANGELOG.md") if (ROOT / name).is_file()]
    files.extend(sorted((ROOT / "scripts").glob("*.py")))
    for folder in ("references", "docs"):
        files.extend(p for p in sorted((ROOT / folder).rglob("*")) if p.is_file())
    commands = {}
    if args.bin:
        if os.name == "nt":
            parser.error("--bin 适用于 macOS 和 Linux。Windows 使用 python scripts/doctor.py 等入口。")
        commands = {Path.home() / ".local/bin" / ("clash-" + n): dest / "scripts" / (n + ".py")
                    for n in ("doctor", "bench", "fix", "region", "feel")}
        for path, target in commands.items():
            if os.path.lexists(path) and (not path.is_symlink() or path.resolve() != target):
                parser.error(f"命令已存在，请核对 {path}")

    if dest.exists():
        if not all((dest / p.relative_to(ROOT)).is_file() and (dest / p.relative_to(ROOT)).read_bytes() == p.read_bytes()
                   for p in files):
            parser.error("目标目录已存在且版本不同。请备份原目录后升级，或用 --dest 安装到其他目录。")
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            staged = Path(tmp) / "skill"
            for source in files:
                target = staged / source.relative_to(ROOT)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
            staged.rename(dest)
    for path, target in commands.items():
        target.chmod(target.stat().st_mode | 0o100)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_symlink():
            path.symlink_to(target)
    print(f"已安装 {dest}")
    if commands:
        print("命令目录 ~/.local/bin")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
