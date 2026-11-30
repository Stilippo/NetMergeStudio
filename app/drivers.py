"""
Detects Windows USB tethering drivers for iPhone (Apple Mobile Device Ethernet)
and Android (RNDIS) and provides opt-in 1-click installation via official Windows tools
(winget / Microsoft Store / pnputil). Never installs anything without explicit user choice.
"""

import json
import os
import shutil
import subprocess
import threading
import time
from typing import Any, Dict, List


def _run_hidden(cmd: List[str], timeout: float = 15.0) -> subprocess.CompletedProcess:
    startupinfo = None
    creationflags = 0
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        creationflags = subprocess.CREATE_NO_WINDOW
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        startupinfo=startupinfo,
        creationflags=creationflags,
    )


class UsbDriverManager:
    APPLE_DEVICES_STORE_ID = "9NP83LWLPZ9K"
    APPLE_ITUNES_WINGET_ID = "Apple.iTunes"

    def __init__(self, auto_check: bool = True) -> None:
        self._lock = threading.Lock()
        self._state: Dict[str, Any] = {
            "checked": False,
            "checking": False,
            "checked_at": None,
            "winget_available": bool(shutil.which("winget")),
            "apple": {
                "installed": False,
                "has_service": False,
                "has_store_app": False,
                "has_net_driver": False,
                "has_usb_driver": False,
                "detail": "Controllo in corso...",
            },
            "android": {
                "installed": True,
                "has_rndis": True,
                "detail": "Controllo in corso...",
            },
            "error_devices": [],
            "installing": False,
            "install_target": "",
            "install_phase": "",
            "install_log": [],
            "last_error": "",
        }
        if auto_check:
            threading.Timer(1.8, self.check_async).start()

    def get_state(self) -> Dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._state))

    def check_async(self) -> Dict[str, Any]:
        with self._lock:
            if self._state["checking"]:
                return {"ok": True, "message": "Controllo driver già in corso..."}
            self._state["checking"] = True
        threading.Thread(target=self._do_check, daemon=True).start()
        return {"ok": True, "message": "Scansione driver Tethering USB avviata..."}

    def _do_check(self) -> None:
        if os.name != "nt":
            with self._lock:
                self._state["checked"] = True
                self._state["checking"] = False
                self._state["checked_at"] = time.time()
            return

        ps_cmd = r"""
$repo = 'C:\Windows\System32\DriverStore\FileRepository'
$appleSvc = [bool](Get-Service -Name 'Apple Mobile Device Service' -ErrorAction SilentlyContinue)
$appleApp = [bool](Get-AppxPackage -Name '*AppleDevices*' -ErrorAction SilentlyContinue)
$appleInf = [bool](Get-ChildItem $repo -Directory -Filter '*netaapl*' -ErrorAction SilentlyContinue)
$appleUsb = [bool](Get-ChildItem $repo -Directory -Filter '*usbaapl*' -ErrorAction SilentlyContinue)
$rndisInf = [bool](Get-ChildItem $repo -Directory -Filter '*rndis*' -ErrorAction SilentlyContinue)
$errDevs = @()
try {
    $bad = Get-PnpDevice -Status Error -ErrorAction SilentlyContinue | Where-Object {
        $_.FriendlyName -match 'Apple|iPhone|iPad|Android|RNDIS|USB|Samsung|Xiaomi|Huawei|Pixel|OnePlus|Mobile|MTP|ADB|Network|Ethernet' -or
        $_.Class -in @('Net', 'USB', 'USBDevice', 'WPD', 'Unknown')
    }
    foreach ($d in $bad) {
        $errDevs += @{
            name = [string]($d.FriendlyName)
            class = [string]($d.Class)
            instance_id = [string]($d.InstanceId)
        }
    }
} catch {}
[PSCustomObject]@{
    appleSvc = $appleSvc
    appleApp = $appleApp
    appleInf = $appleInf
    appleUsb = $appleUsb
    rndisInf = $rndisInf
    errDevs = $errDevs
} | ConvertTo-Json -Depth 4 -Compress
"""
        try:
            res = _run_hidden(["powershell", "-NoProfile", "-Command", ps_cmd], timeout=12)
            raw = (res.stdout or "").strip()
            data = json.loads(raw) if raw.startswith("{") else {}

            apple_svc = bool(data.get("appleSvc", False))
            apple_app = bool(data.get("appleApp", False))
            apple_inf = bool(data.get("appleInf", False))
            apple_usb = bool(data.get("appleUsb", False))
            rndis_inf = bool(data.get("rndisInf", True))

            err_devs = data.get("errDevs") or []
            if isinstance(err_devs, dict):
                err_devs = [err_devs]
            clean_errs = [
                {
                    "name": str(d.get("name") or "Dispositivo USB sconosciuto"),
                    "class": str(d.get("class") or ""),
                    "instance_id": str(d.get("instance_id") or ""),
                }
                for d in err_devs
                if isinstance(d, dict)
            ][:8]

            apple_ok = apple_inf or apple_app or (apple_svc and apple_usb)
            if apple_ok:
                parts = []
                if apple_inf:
                    parts.append("Apple Mobile Device Ethernet")
                if apple_app:
                    parts.append("App Dispositivi Apple")
                if apple_svc and not parts:
                    parts.append("Apple Mobile Device Service")
                apple_detail = "Pronto per iPhone USB (" + ", ".join(parts) + ")."
            else:
                apple_detail = (
                    "Driver USB Apple non rilevati: senza questi driver Windows carica l'iPhone ma non crea "
                    "la scheda di rete per il Tethering USB."
                )

            android_detail = (
                "Driver Windows RNDIS presente: Android USB Tethering pronto all'uso."
                if rndis_inf
                else "Driver RNDIS generico non trovato nel DriverStore: usa Windows Update Driver Facoltativi."
            )

            with self._lock:
                self._state.update(
                    {
                        "checked": True,
                        "checking": False,
                        "checked_at": time.time(),
                        "winget_available": bool(shutil.which("winget")),
                        "apple": {
                            "installed": apple_ok,
                            "has_service": apple_svc,
                            "has_store_app": apple_app,
                            "has_net_driver": apple_inf,
                            "has_usb_driver": apple_usb,
                            "detail": apple_detail,
                        },
                        "android": {
                            "installed": rndis_inf,
                            "has_rndis": rndis_inf,
                            "detail": android_detail,
                        },
                        "error_devices": clean_errs,
                    }
                )
        except Exception as exc:
            with self._lock:
                self._state["checked"] = True
                self._state["checking"] = False
                self._state["checked_at"] = time.time()
                self._state["last_error"] = f"Controllo driver non riuscito: {exc}"

    def install_driver(self, target: str) -> Dict[str, Any]:
        target = str(target or "").strip().lower()
        if os.name != "nt":
            return {"ok": False, "message": "Disponibile solo su Windows."}

        # Instant UI shortcuts (non-blocking)
        if target == "apple_store_open":
            try:
                os.startfile(f"ms-windows-store://pdp/?ProductId={self.APPLE_DEVICES_STORE_ID}")
                return {
                    "ok": True,
                    "message": "Microsoft Store aperto su 'Dispositivi Apple'. Dopo l'installazione clicca Ricontrolla Driver.",
                }
            except Exception as exc:
                return {"ok": False, "message": f"Impossibile aprire Microsoft Store: {exc}"}

        if target == "windows_optional_updates":
            try:
                os.startfile("ms-settings:windowsupdate-optionalupdates")
                return {
                    "ok": True,
                    "message": "Aperta pagina Windows Update → Aggiornamenti facoltativi (driver USB).",
                }
            except Exception as exc:
                return {"ok": False, "message": f"Impossibile aprire Impostazioni Windows: {exc}"}

        if target == "android_scan":
            threading.Thread(target=self._do_scan_devices, daemon=True).start()
            return {"ok": True, "message": "Scansione hardware USB avviata (pnputil /scan-devices)..."}

        if target not in ("apple_itunes", "apple_devices"):
            return {"ok": False, "message": "Target driver non valido."}

        if not shutil.which("winget"):
            return {
                "ok": False,
                "message": "winget non è disponibile su questo PC. Usa il pulsante 'Apri Microsoft Store (Dispositivi Apple)'.",
            }

        with self._lock:
            if self._state["installing"]:
                return {"ok": False, "message": "Un'installazione driver è già in corso."}
            self._state["installing"] = True
            self._state["install_target"] = target
            self._state["install_phase"] = (
                "Installazione Dispositivi Apple (Microsoft Store) via winget..."
                if target == "apple_devices"
                else "Installazione driver Apple USB (iTunes) via winget..."
            )
            self._state["install_log"] = [self._state["install_phase"]]
            self._state["last_error"] = ""

        threading.Thread(target=self._do_winget_install, args=(target,), daemon=True).start()
        return {
            "ok": True,
            "message": "Installazione driver Apple avviata in background (può richiedere 1–2 minuti)...",
        }

    def _do_scan_devices(self) -> None:
        try:
            _run_hidden(["pnputil", "/scan-devices"], timeout=20)
        except Exception:
            pass
        self._do_check()

    def _do_winget_install(self, target: str) -> None:
        if target == "apple_devices":
            cmd = [
                "winget",
                "install",
                "--id",
                self.APPLE_DEVICES_STORE_ID,
                "--source",
                "msstore",
                "--accept-package-agreements",
                "--accept-source-agreements",
                "--silent",
            ]
        else:
            cmd = [
                "winget",
                "install",
                "--id",
                self.APPLE_ITUNES_WINGET_ID,
                "--exact",
                "--accept-package-agreements",
                "--accept-source-agreements",
                "--silent",
            ]

        try:
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                startupinfo=startupinfo,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if proc.stdout:
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue
                    # Filter noisy spinner lines
                    if len(line) <= 2 and all(ch in "-\\|/" for ch in line):
                        continue
                    with self._lock:
                        logs = self._state["install_log"]
                        logs.append(line[:180])
                        if len(logs) > 25:
                            del logs[:-25]

            rc = proc.wait(timeout=300)
            with self._lock:
                self._state["install_phase"] = "Scansione dispositivi USB e verifica driver..."
            try:
                _run_hidden(["pnputil", "/scan-devices"], timeout=20)
            except Exception:
                pass
            self._do_check()

            with self._lock:
                self._state["installing"] = False
                self._state["install_target"] = ""
                if rc == 0 or self._state["apple"]["installed"]:
                    self._state["install_phase"] = "Installazione completata! Scollega e ricollega l'iPhone via USB."
                    self._state["last_error"] = ""
                else:
                    self._state["install_phase"] = ""
                    self._state["last_error"] = (
                        f"winget ha restituito codice {rc}. Prova 'Apri Microsoft Store (Dispositivi Apple)'."
                    )
        except Exception as exc:
            with self._lock:
                self._state["installing"] = False
                self._state["install_target"] = ""
                self._state["install_phase"] = ""
                self._state["last_error"] = f"Errore installazione driver: {exc}"
