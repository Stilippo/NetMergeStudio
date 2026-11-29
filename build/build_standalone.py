"""
Builds a single-file, zero-dependency standalone Windows executable:
  dist/NetMergeStudio.exe

Bundles Python runtime, psutil, the unified Web UI, custom icon, UAC Admin manifest,
net-merge.exe, and wintun.dll into one portable executable.
"""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build"
APP_DIR = ROOT / "app"
DIST_DIR = ROOT / "dist"
WORK_DIR = ROOT / "build_pyi"


def main() -> None:
    ico = BUILD_DIR / "app.ico"
    if not ico.is_file():
        subprocess.check_call([sys.executable, str(BUILD_DIR / "make_icon.py")])

    net_merge = ROOT / "net-merge.exe"
    wintun = ROOT / "wintun.dll"
    if not net_merge.is_file() or not wintun.is_file():
        raise SystemExit(
            "ERRORE: net-merge.exe e wintun.dll devono essere nella cartella principale prima della build."
        )

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--noconsole",
        "--uac-admin",
        "--name",
        "NetMergeStudio",
        "--icon",
        str(ico),
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(WORK_DIR),
        "--specpath",
        str(WORK_DIR),
        "--paths",
        str(APP_DIR),
        "--add-data",
        f"{APP_DIR / 'static'};static",
        "--add-data",
        f"{ico};.",
        "--add-binary",
        f"{net_merge};bin",
        "--add-binary",
        f"{wintun};bin",
        str(APP_DIR / "desktop_app.py"),
    ]

    print("Avvio build standalone PyInstaller...")
    subprocess.check_call(cmd, cwd=str(ROOT))

    out_exe = DIST_DIR / "NetMergeStudio.exe"
    if not out_exe.is_file():
        raise SystemExit("Build terminata ma dist/NetMergeStudio.exe non trovato!")

    size_mb = out_exe.stat().st_size / (1024 * 1024)
    print(f"Build completata con successo: {out_exe} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
