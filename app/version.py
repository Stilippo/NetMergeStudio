import os
import shutil
import sys
from pathlib import Path

APP_NAME = "NetMerge Studio"
APP_VERSION = "1.0.2"
GITHUB_REPO = "Stilippo/NetMergeStudio"
GITHUB_RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"
GITHUB_LATEST_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_bundle_dir() -> Path:
    """Directory containing bundled read-only assets (static/, bin/, app.ico)."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def get_static_dir() -> Path:
    bundle = get_bundle_dir()
    candidate = bundle / "static"
    if candidate.is_dir():
        return candidate
    return bundle / "app" / "static"


def get_data_dir() -> Path:
    """Writable directory for gui-config.json, state/, engine.log, and extracted binaries."""
    if is_frozen():
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            d = Path(local_app) / "NetMergeStudio"
            d.mkdir(parents=True, exist_ok=True)
            return d
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def ensure_runtime_binaries() -> Path:
    """
    Locate net-merge.exe (+ wintun.dll).
    In source mode, uses the workspace folder directly.
    In frozen standalone .exe mode, extracts bundled net-merge.exe & wintun.dll
    into a persistent writable bin/ folder next to user data so net-merge can load wintun.dll.
    """
    if not is_frozen():
        return get_data_dir() / "net-merge.exe"

    # Prefer binaries sitting right next to NetMergeStudio.exe if user placed custom ones
    exe_dir = Path(sys.executable).resolve().parent
    if (exe_dir / "net-merge.exe").is_file() and (exe_dir / "wintun.dll").is_file():
        return exe_dir / "net-merge.exe"

    src_bin = get_bundle_dir() / "bin"
    dst_bin = get_data_dir() / "bin"
    dst_bin.mkdir(parents=True, exist_ok=True)

    for fname in ("net-merge.exe", "wintun.dll"):
        src = src_bin / fname
        dst = dst_bin / fname
        if src.is_file():
            need_copy = (not dst.is_file()) or (dst.stat().st_size != src.stat().st_size)
            if need_copy:
                try:
                    shutil.copy2(src, dst)
                except Exception:
                    pass
    return dst_bin / "net-merge.exe"
