import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from version import (
    APP_VERSION,
    GITHUB_LATEST_API,
    GITHUB_RELEASES_URL,
    GITHUB_REPO,
    is_frozen,
)


def parse_semver(tag: str) -> Tuple[int, ...]:
    cleaned = re.sub(r"^[^0-9]*", "", str(tag or "").strip())
    parts = re.findall(r"\d+", cleaned)
    return tuple(int(p) for p in parts[:4]) if parts else (0,)


def is_newer_version(latest: str, current: str) -> bool:
    a = parse_semver(latest)
    b = parse_semver(current)
    max_len = max(len(a), len(b))
    a = a + (0,) * (max_len - len(a))
    b = b + (0,) * (max_len - len(b))
    return a > b


class AppUpdater:
    """
    Checks GitHub Releases (Stilippo/NetMergeStudio) for newer versions and,
    when running as the standalone NetMergeStudio.exe, downloads and applies
    the update automatically with progress tracking and auto-relaunch.
    """

    def __init__(self, on_before_replace: Optional[Callable[[], None]] = None) -> None:
        self._lock = threading.Lock()
        self._on_before_replace = on_before_replace
        self._state: Dict[str, Any] = {
            "current_version": APP_VERSION,
            "repo": GITHUB_REPO,
            "releases_url": GITHUB_RELEASES_URL,
            "can_self_update": is_frozen(),
            "checking": False,
            "checked_at": None,
            "update_available": False,
            "latest_version": APP_VERSION,
            "release_name": "",
            "release_notes": "",
            "release_url": GITHUB_RELEASES_URL,
            "download_url": "",
            "asset_name": "",
            "asset_size": 0,
            "installing": False,
            "install_progress": 0,
            "install_phase": "",
            "error": "",
        }
        # Non-blocking check shortly after startup
        threading.Timer(2.5, self.check_async).start()

    def get_state(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def check_async(self) -> Dict[str, Any]:
        with self._lock:
            if self._state["checking"] or self._state["installing"]:
                return {"ok": True, "message": "Controllo aggiornamenti già in corso."}
            self._state["checking"] = True
            self._state["error"] = ""
        threading.Thread(target=self._do_check, daemon=True).start()
        return {"ok": True, "message": "Controllo aggiornamenti avviato..."}

    def _do_check(self) -> None:
        try:
            req = urllib.request.Request(
                GITHUB_LATEST_API,
                headers={
                    "User-Agent": f"NetMergeStudio/{APP_VERSION}",
                    "Accept": "application/vnd.github+json",
                },
            )
            ctx = ssl.create_default_context()
            with urllib.request.urlopen(req, timeout=8, context=ctx) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))

            tag = str(data.get("tag_name") or "").strip()
            latest_ver = tag.lstrip("vV") or APP_VERSION
            rel_name = str(data.get("name") or tag)
            notes = str(data.get("body") or "").strip()
            html_url = str(data.get("html_url") or GITHUB_RELEASES_URL)

            # Pick the best Windows .exe asset
            download_url = ""
            asset_name = ""
            asset_size = 0
            assets = data.get("assets") or []
            for asset in assets:
                aname = str(asset.get("name") or "")
                if aname.lower() == "netmergestudio.exe":
                    download_url = str(asset.get("browser_download_url") or "")
                    asset_name = aname
                    asset_size = int(asset.get("size") or 0)
                    break
            if not download_url:
                for asset in assets:
                    aname = str(asset.get("name") or "")
                    if aname.lower().endswith(".exe"):
                        download_url = str(asset.get("browser_download_url") or "")
                        asset_name = aname
                        asset_size = int(asset.get("size") or 0)
                        break

            avail = is_newer_version(latest_ver, APP_VERSION)
            with self._lock:
                self._state.update(
                    {
                        "checking": False,
                        "checked_at": time.time(),
                        "update_available": avail,
                        "latest_version": latest_ver,
                        "release_name": rel_name,
                        "release_notes": notes[:1500],
                        "release_url": html_url,
                        "download_url": download_url,
                        "asset_name": asset_name,
                        "asset_size": asset_size,
                        "error": "",
                    }
                )
        except urllib.error.HTTPError as exc:
            msg = (
                "Nessuna release pubblicata ancora su GitHub."
                if exc.code == 404
                else f"Errore GitHub API (HTTP {exc.code})."
            )
            with self._lock:
                self._state["checking"] = False
                self._state["checked_at"] = time.time()
                self._state["error"] = msg
        except Exception as exc:
            with self._lock:
                self._state["checking"] = False
                self._state["checked_at"] = time.time()
                self._state["error"] = f"Impossibile verificare aggiornamenti: {exc}"

    def install_update(self) -> Dict[str, Any]:
        with self._lock:
            if self._state["installing"]:
                return {"ok": False, "message": "Aggiornamento già in corso."}
            if not self._state["update_available"]:
                return {"ok": False, "message": "Stai già usando l'ultima versione disponibile."}
            dl_url = self._state.get("download_url") or ""
            rel_url = self._state.get("release_url") or GITHUB_RELEASES_URL
            if not dl_url:
                return {
                    "ok": False,
                    "message": "Nessun file .exe allegato a questa release. Apri la pagina GitHub per scaricarla.",
                    "release_url": rel_url,
                }
            if not is_frozen():
                return {
                    "ok": False,
                    "message": "Stai eseguendo da codice sorgente: esegui 'git pull' oppure scarica il nuovo NetMergeStudio.exe dalla pagina Releases.",
                    "release_url": rel_url,
                    "download_url": dl_url,
                }
            self._state["installing"] = True
            self._state["install_progress"] = 5
            self._state["install_phase"] = "Download nuova versione in corso..."
            self._state["error"] = ""

        threading.Thread(target=self._do_install, args=(dl_url,), daemon=True).start()
        return {"ok": True, "message": "Download dell'aggiornamento avviato..."}

    def _do_install(self, download_url: str) -> None:
        current_exe = Path(sys.executable).resolve()
        tmp_dir = Path(tempfile.gettempdir()) / "NetMergeStudioUpdate"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        new_exe = tmp_dir / "NetMergeStudio_new.exe"

        try:
            req = urllib.request.Request(
                download_url,
                headers={"User-Agent": f"NetMergeStudio/{APP_VERSION}"},
            )
            ctx = ssl.create_default_context()
            with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                downloaded = 0
                with open(new_exe, "wb") as f:
                    while True:
                        chunk = resp.read(131072)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            pct = min(92, 5 + int((downloaded / total) * 87))
                        else:
                            pct = min(90, 15 + downloaded // 250000)
                        with self._lock:
                            self._state["install_progress"] = pct

            # Validate Windows PE header (MZ) and minimum size
            header = new_exe.read_bytes()[:2]
            if header != b"MZ" or new_exe.stat().st_size < 100_000:
                raise RuntimeError("Il file scaricato non sembra un eseguibile Windows valido.")

            with self._lock:
                self._state["install_progress"] = 96
                self._state["install_phase"] = "Applicazione aggiornamento e riavvio..."

            # Cleanly stop net-merge & restore routes/IPv6 before swapping executable
            if self._on_before_replace:
                try:
                    self._on_before_replace()
                except Exception:
                    pass

            # Write a robust PowerShell updater script that:
            # 1) Waits for BOTH this Python process (PID) AND the PyInstaller --onefile
            #    parent bootloader (PPID) to fully exit and release locks on current_exe.
            # 2) Retries replacing current_exe (cross-drive C: -> E: safe, AV-lock safe).
            # 3) Launches the updated executable via Start-Process and logs to update.log.
            pid = os.getpid()
            ppid = os.getppid()
            ps_script = tmp_dir / "apply_update.ps1"
            log_file = tmp_dir / "update.log"

            def _ps_quote(p: Path) -> str:
                return str(p).replace("'", "''")

            ps_content = f"""$ErrorActionPreference = 'Continue'
$log = '{_ps_quote(log_file)}'
function Write-Log($m) {{
    Add-Content -Path $log -Value ("[" + (Get-Date -Format 'HH:mm:ss') + "] " + $m) -Encoding UTF8
}}
$childPid = {pid}
$parentPid = {ppid}
$src = '{_ps_quote(new_exe)}'
$dst = '{_ps_quote(current_exe)}'
$dstDir = Split-Path -Parent $dst

Write-Log "Avvio aggiornamento: childPid=$childPid parentPid=$parentPid"
Write-Log "Origine: $src -> Destinazione: $dst"

# Wait up to 20s for both child Python process and PyInstaller bootloader parent to exit
for ($i = 0; $i -lt 40; $i++) {{
    $p1 = Get-Process -Id $childPid -ErrorAction SilentlyContinue
    $p2 = Get-Process -Id $parentPid -ErrorAction SilentlyContinue
    # Only wait on parent if it is actually the same executable (PyInstaller bootloader)
    if ($p2) {{
        try {{
            if ($p2.Path -and ($p2.Path -ne $dst)) {{ $p2 = $null }}
        }} catch {{
            $p2 = $null
        }}
    }}
    if (-not $p1 -and -not $p2) {{ break }}
    Start-Sleep -Milliseconds 500
}}
Start-Sleep -Milliseconds 600

# Retry copy/replace up to 30 times (15s) in case Windows Defender or bootloader holds a brief lock
$replaced = $false
for ($k = 1; $k -le 30; $k++) {{
    try {{
        Copy-Item -LiteralPath $src -Destination $dst -Force -ErrorAction Stop
        $replaced = $true
        Write-Log "File sostituito al tentativo $k."
        break
    }} catch {{
        Write-Log "Tentativo $k fallito: $($_.Exception.Message)"
        Start-Sleep -Milliseconds 500
    }}
}}

if ($replaced) {{
    Remove-Item -LiteralPath $src -Force -ErrorAction SilentlyContinue
    # Critical for PyInstaller --onefile: strip any inherited _PYI_* / _MEI* env vars
    # so the relaunched executable starts as a fresh top-level bootloader process!
    Get-ChildItem Env: | Where-Object {{ $_.Name -like '_PYI*' -or $_.Name -like '_MEI*' -or $_.Name -eq 'TCL_LIBRARY' -or $_.Name -eq 'TK_LIBRARY' }} | ForEach-Object {{
        Remove-Item -Path ("Env:" + $_.Name) -ErrorAction SilentlyContinue
    }}
    Write-Log "Riavvio di $dst..."
    try {{
        Start-Process -FilePath $dst -WorkingDirectory $dstDir
        Write-Log "Riavvio lanciato con successo."
    }} catch {{
        Write-Log "Errore riavvio: $($_.Exception.Message)"
    }}
}} else {{
    Write-Log "ERRORE: impossibile sostituire $dst dopo 30 tentativi."
}}
"""
            ps_script.write_text(ps_content, encoding="utf-8")

            # Clean environment: strip PyInstaller's _PYI_* and _MEI* variables before spawning updater
            clean_env = {
                k: v
                for k, v in os.environ.items()
                if not k.upper().startswith("_PYI") and not k.upper().startswith("_MEI")
            }

            # Use CREATE_NO_WINDOW + CREATE_NEW_PROCESS_GROUP (NEVER mix CREATE_NO_WINDOW with DETACHED_PROCESS!)
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            creationflags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-WindowStyle",
                    "Hidden",
                    "-File",
                    str(ps_script),
                ],
                env=clean_env,
                creationflags=creationflags,
                startupinfo=startupinfo,
                close_fds=True,
            )

            with self._lock:
                self._state["install_progress"] = 100
                self._state["install_phase"] = "Riavvio in corso..."

            time.sleep(0.8)
            os._exit(0)
        except Exception as exc:
            with self._lock:
                self._state["installing"] = False
                self._state["install_progress"] = 0
                self._state["install_phase"] = ""
                self._state["error"] = f"Aggiornamento non riuscito: {exc}"
