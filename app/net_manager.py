import ctypes
import ipaddress
import json
import os
import re
import socket
import struct
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import psutil
except ImportError:
    psutil = None

from version import APP_VERSION, ensure_runtime_binaries, get_data_dir


BASE_DIR = get_data_dir()
NET_MERGE_EXE = ensure_runtime_binaries()
STATE_DIR = BASE_DIR / "state"
CONFIG_FILE = BASE_DIR / "gui-config.json"
ENGINE_LOG_FILE = STATE_DIR / "engine.log"

PHONE_KEYWORDS = [
    "ndis",
    "rndis",
    "apple mobile device",
    "iphone",
    "android",
    "samsung mobile",
    "xiaomi",
    "huawei",
    "pixel",
    "oneplus",
    "usb ethernet",
    "tether",
    "hotspot",
    "mobile broadband",
    "wwan",
    "cellular",
]

VIRTUAL_KEYWORDS = [
    "tailscale",
    "wireguard",
    "wintun",
    "vethernet",
    "vmware",
    "virtualbox",
    "hyper-v",
    "loopback",
    "tap-windows",
    "openvpn",
    "zerotier",
    "nordlynx",
    "proton",
    "net-merge",
    "teredo",
    "isatap",
    "bluetooth",
]

AUTO_CAPTURE_PROCESSES = {
    "epicgameslauncher.exe",
    "epicwebhelper.exe",
    "steam.exe",
    "steamwebhelper.exe",
    "battle.net.exe",
    "agent.exe",
    "eadesktop.exe",
    "eabackgroundservice.exe",
    "origin.exe",
    "upc.exe",
    "ubisoftconnect.exe",
    "galaxyclient.exe",
    "xboxpcapp.exe",
    "gamingservices.exe",
    "riotclientservices.exe",
    "qbittorrent.exe",
    "utorrent.exe",
    "bittorrent.exe",
    "deluge.exe",
    "transmission-qt.exe",
    "aria2c.exe",
    "idman.exe",
    "jdownloader2.exe",
    "curl.exe",
    "wget.exe",
}


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _run_hidden(cmd: List[str], timeout: float = 8.0) -> subprocess.CompletedProcess:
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


def default_config() -> Dict[str, Any]:
    return {
        "mode": "system",  # "system" | "socks"
        "socks_listen": "127.0.0.1:1080",
        "auto_weight": True,
        "ipv6": "auto",  # "auto" | "on" | "off"
        "force_ipv4_anti_bypass": True,
        "auto_capture_downloaders": True,
        "mtu": 9000,
        "dedup_same_router": True,
        "auto_check_usb_drivers": True,
        "dismiss_driver_prompt": False,
        "phone_cooling": False,
        "phone_cool_mbps": 20.0,
        "rescan_seconds": 2,
        "router_preferred": {},
        "adapters": {
            # "<name>": { "enabled": True, "alias": "", "limit_mbps": 0, "weight": 1, "is_phone": False }
        },
    }


class NetworkManager:
    def __init__(self) -> None:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._config = self._load_config()

        # Live telemetry state
        self._prev_counters: Dict[str, Any] = {}
        self._prev_time: float = 0.0
        self._speed_windows: Dict[str, deque] = {}  # 3-second sliding window per adapter to smooth TCP bursts
        self._history: deque = deque(maxlen=90)  # 90 seconds of samples
        self._adapters_cache: List[Dict[str, Any]] = []
        self._win_adapters: Dict[str, Dict[str, Any]] = {}
        self._netmerge_list: Dict[str, Dict[str, Any]] = {}
        self._public_ips: Dict[str, Dict[str, Any]] = {}  # name -> {"local_ip", "public_ip", "checked_at"}
        self._pubip_checking: bool = False
        self._pubip_last_check: float = 0.0
        self._netmerge_version: str = self._read_version()
        self._policy_status: Dict[str, Any] = {
            "checked": False,
            "minimize_connections": None,
            "ok": False,
            "detail": "Controllo in corso...",
        }

        # Managed engine process (when started directly without separate elevation)
        self._engine_proc: Optional[subprocess.Popen] = None
        self._engine_mode: Optional[str] = None
        self._engine_started_at: Optional[float] = None
        self._last_error: str = ""

        # Background polling threads (non-blocking startup so HTTP server binds in <100ms)
        self._stop_event = threading.Event()
        self._meta_counter = 5
        self._disabled_ipv6_adapters: List[str] = []
        self._ipv6_orig_adapters: set = set()
        self._last_auto_capture: str = ""
        self._sample_once()

        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._poll_thread.start()

    # ------------------------------------------------------------------
    # Config persistence
    # ------------------------------------------------------------------
    def _load_config(self) -> Dict[str, Any]:
        cfg = default_config()
        # Load router_preferred dict safely
        if CONFIG_FILE.exists():
            try:
                loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cfg.update({k: v for k, v in loaded.items() if k not in ("adapters", "router_preferred")})
                    if isinstance(loaded.get("adapters"), dict):
                        cfg["adapters"] = loaded["adapters"]
                    if isinstance(loaded.get("router_preferred"), dict):
                        cfg["router_preferred"] = loaded["router_preferred"]
            except Exception:
                pass
        # Sync limits.json into gui-config on load if limits.json exists so they never drift
        limits_file = STATE_DIR / "limits.json"
        if limits_file.exists():
            try:
                ldata = json.loads(limits_file.read_text(encoding="utf-8"))
                lim_map = ldata.get("limits", {}) if isinstance(ldata, dict) else {}
                if isinstance(lim_map, dict):
                    adapters_cfg = cfg.setdefault("adapters", {})
                    for aname, aval in lim_map.items():
                        entry = adapters_cfg.setdefault(
                            aname,
                            {"enabled": True, "alias": "", "limit_mbps": 0, "weight": 1, "is_phone": None},
                        )
                        entry["limit_mbps"] = float(aval or 0)
                    # Clear stale limits in gui-config that were removed from limits.json
                    for aname, entry in adapters_cfg.items():
                        if aname not in lim_map and float(entry.get("limit_mbps", 0) or 0) > 0:
                            entry["limit_mbps"] = 0
            except Exception:
                pass
        return cfg

    def _save_config(self) -> None:
        try:
            CONFIG_FILE.write_text(
                json.dumps(self._config, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            pass

    def get_config(self) -> Dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._config))

    def update_config(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            for key in (
                "mode",
                "socks_listen",
                "auto_weight",
                "ipv6",
                "force_ipv4_anti_bypass",
                "auto_capture_downloaders",
                "mtu",
                "dedup_same_router",
                "auto_check_usb_drivers",
                "dismiss_driver_prompt",
                "phone_cooling",
                "phone_cool_mbps",
                "rescan_seconds",
            ):
                if key in patch:
                    self._config[key] = patch[key]
            self._save_config()
            return json.loads(json.dumps(self._config))

    def update_adapter_config(self, name: str, patch: Dict[str, Any]) -> Dict[str, Any]:
        # Find all sibling adapters on the same router so shared settings (limit_mbps, alias)
        # automatically stay synchronized across Ethernet + Wi-Fi of the same connection
        with self._lock:
            siblings = [name]
            for a in self._adapters_cache:
                if a["name"] == name:
                    for peer in a.get("same_router_with", []):
                        if peer not in siblings:
                            siblings.append(peer)
                    break

            adapters = self._config.setdefault("adapters", {})
            for target_name in siblings:
                entry = adapters.setdefault(
                    target_name,
                    {
                        "enabled": True,
                        "alias": "",
                        "limit_mbps": 0,
                        "weight": 1,
                        "is_phone": None,
                    },
                )
                keys_to_apply = ("limit_mbps", "alias") if target_name != name else ("enabled", "alias", "limit_mbps", "weight", "is_phone")
                for key in keys_to_apply:
                    if key in patch:
                        entry[key] = patch[key]
            self._save_config()

        # Sync alias & limit with net-merge state-dir for all interfaces of the same router
        limit_errors: List[str] = []
        if "alias" in patch:
            alias_str = str(patch["alias"] or "").strip()
            for target_name in siblings:
                self._apply_netmerge_alias(target_name, alias_str)
        if "limit_mbps" in patch:
            try:
                val = float(patch["limit_mbps"] or 0)
            except ValueError:
                val = 0.0
            for target_name in siblings:
                ok_lim, msg_lim = self._apply_netmerge_limit(target_name, val)
                if not ok_lim and msg_lim:
                    limit_errors.append(f"{target_name}: {msg_lim}")

        self._sample_once()

        # If enabled changed while engine is running, restart engine immediately so -include updates
        if "enabled" in patch:
            status = self._query_netmerge_status()
            if status.get("running"):
                self.start_engine(status.get("mode"))

        with self._lock:
            out = dict(self._config["adapters"][name])
            if limit_errors:
                out["limit_error"] = "; ".join(limit_errors)
            return out

    def select_router_adapter(self, router_key: str, adapter_name: str) -> Dict[str, Any]:
        with self._lock:
            prefs = self._config.setdefault("router_preferred", {})
            prefs[router_key] = adapter_name
            self._save_config()

        self._sample_once()
        status = self._query_netmerge_status()
        restarted = False
        if status.get("running"):
            self.start_engine(status.get("mode"))
            restarted = True

        return {
            "ok": True,
            "message": f"Selezionata {adapter_name} per questo router"
            + (" (aggregazione aggiornata)." if restarted else "."),
        }

    def _apply_netmerge_alias(self, adapter: str, alias: str) -> None:
        if not NET_MERGE_EXE.exists():
            return
        cmd = [str(NET_MERGE_EXE), "alias", "-state-dir", str(STATE_DIR), adapter]
        if alias:
            cmd.append(alias)
        try:
            _run_hidden(cmd, timeout=5)
        except Exception:
            pass

    def _apply_netmerge_limit(self, adapter: str, mbps: float) -> Tuple[bool, str]:
        if not NET_MERGE_EXE.exists():
            return False, "net-merge.exe non trovato"
        val = "0" if mbps <= 0 else (str(int(mbps)) if mbps.is_integer() else f"{mbps:.1f}")
        cmd = [str(NET_MERGE_EXE), "limit", "-state-dir", str(STATE_DIR), adapter, val]
        try:
            res = _run_hidden(cmd, timeout=5)
            out = (res.stdout or res.stderr or "").strip()
            return res.returncode == 0, out
        except Exception as exc:
            return False, str(exc)

    # ------------------------------------------------------------------
    # Metadata & Windows Policy
    # ------------------------------------------------------------------
    def _read_version(self) -> str:
        if not NET_MERGE_EXE.exists():
            return "non trovato"
        try:
            res = _run_hidden([str(NET_MERGE_EXE), "version"], timeout=4)
            return (res.stdout or res.stderr).strip() or "sconosciuta"
        except Exception:
            return "sconosciuta"

    def _query_windows_adapters(self) -> Dict[str, Dict[str, Any]]:
        if os.name != "nt":
            return {}
        ps_cmd = (
            "$gw = @{}; "
            "Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | ForEach-Object { "
            "if ($_.InterfaceAlias -and $_.NextHop -and $_.NextHop -ne '0.0.0.0') { $gw[$_.InterfaceAlias] = $_.NextHop } }; "
            "Get-NetAdapter | Select-Object Name, InterfaceDescription, Status, LinkSpeed, MacAddress, Virtual, "
            "@{N='Gateway';E={ if ($gw.ContainsKey($_.Name)) { $gw[$_.Name] } else { '' } }} "
            "| ConvertTo-Json -Compress"
        )
        try:
            res = _run_hidden(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                timeout=6,
            )
            raw = (res.stdout or "").strip()
            if not raw:
                return {}
            data = json.loads(raw)
            if isinstance(data, dict):
                data = [data]
            result: Dict[str, Dict[str, Any]] = {}
            for item in data:
                name = item.get("Name")
                if name:
                    result[name] = {
                        "description": item.get("InterfaceDescription") or "",
                        "status": item.get("Status") or "",
                        "link_speed": item.get("LinkSpeed") or "",
                        "mac": item.get("MacAddress") or "",
                        "virtual": bool(item.get("Virtual", False)),
                        "gateway": item.get("Gateway") or "",
                    }
            return result
        except Exception:
            return {}

    def _query_netmerge_list(self) -> Dict[str, Dict[str, Any]]:
        if not NET_MERGE_EXE.exists():
            return {}
        try:
            res = _run_hidden([str(NET_MERGE_EXE), "list"], timeout=6)
            out = (res.stdout or "") + "\n" + (res.stderr or "")
        except Exception:
            return {}

        parsed: Dict[str, Dict[str, Any]] = {}
        for line in out.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("USE "):
                body = line[4:].strip()
                # Example: Ethernet  v4 192.168.0.227  v6 2a0e:...  (index 15)
                parts = re.split(r"\s{2,}", body)
                name = parts[0].strip()
                ipv4 = ""
                ipv6 = ""
                if_index = 0
                phone_hint = "(phone hotspot)" in body.lower()
                idx_m = re.search(r"\(index\s+(\d+)\)", body)
                if idx_m:
                    if_index = int(idx_m.group(1))
                for p in parts[1:]:
                    if p.startswith("v4 "):
                        ipv4 = p[3:].strip()
                    elif p.startswith("v6 "):
                        ipv6 = p[3:].strip()
                parsed[name] = {
                    "netmerge_usable": True,
                    "netmerge_reason": "Pronta per l'aggregazione",
                    "ipv4": ipv4,
                    "ipv6": ipv6,
                    "if_index": if_index,
                    "phone_hint": phone_hint,
                }
            elif line.startswith("skip "):
                body = line[5:].strip()
                if ":" in body:
                    name, reason = body.split(":", 1)
                    parsed[name.strip()] = {
                        "netmerge_usable": False,
                        "netmerge_reason": reason.strip(),
                        "ipv4": "",
                        "ipv6": "",
                        "phone_hint": False,
                    }
        return parsed

    def check_windows_policy(self) -> Dict[str, Any]:
        if os.name != "nt":
            return {"checked": True, "minimize_connections": 0, "ok": True, "detail": "Non applicabile"}
        ps_cmd = (
            "$p='HKLM:\\SOFTWARE\\Policies\\Microsoft\\Windows\\WcmSvc\\GroupPolicy';"
            "if (Test-Path $p) { $v=(Get-ItemProperty -Path $p -Name fMinimizeConnections -ErrorAction SilentlyContinue).fMinimizeConnections; "
            "if ($null -ne $v) { Write-Output $v } else { Write-Output 'UNSET' } } else { Write-Output 'UNSET' }"
        )
        try:
            res = _run_hidden(["powershell", "-NoProfile", "-Command", ps_cmd], timeout=5)
            val = (res.stdout or "").strip()
            if val == "0":
                info = {
                    "checked": True,
                    "minimize_connections": 0,
                    "ok": True,
                    "detail": "Ottimale: Windows consente Wi-Fi, Ethernet e USB tethering attivi insieme.",
                }
            elif val == "UNSET":
                info = {
                    "checked": True,
                    "minimize_connections": None,
                    "ok": False,
                    "detail": "Predefinito Windows: può disattivare il Wi-Fi quando colleghi Ethernet o un telefono USB. Applica il fix per tenerli tutti attivi insieme.",
                }
            else:
                info = {
                    "checked": True,
                    "minimize_connections": val,
                    "ok": False,
                    "detail": f"Policy restrittiva attiva (fMinimizeConnections={val}): Windows limita le connessioni simultanee.",
                }
            with self._lock:
                self._policy_status = info
            return info
        except Exception as exc:
            return {
                "checked": True,
                "minimize_connections": None,
                "ok": False,
                "detail": f"Impossibile verificare la policy: {exc}",
            }

    def apply_windows_policy_fix(self) -> Dict[str, Any]:
        if os.name != "nt":
            return {"ok": False, "message": "Disponibile solo su Windows"}
        script = (
            "New-Item -Path 'HKLM:\\SOFTWARE\\Policies\\Microsoft\\Windows\\WcmSvc\\GroupPolicy' -Force | Out-Null; "
            "Set-ItemProperty -Path 'HKLM:\\SOFTWARE\\Policies\\Microsoft\\Windows\\WcmSvc\\GroupPolicy' "
            "-Name 'fMinimizeConnections' -Type DWord -Value 0; "
            "Restart-Service -Name 'WcmSvc' -Force -ErrorAction SilentlyContinue"
        )
        try:
            if is_admin():
                res = _run_hidden(["powershell", "-NoProfile", "-Command", script], timeout=12)
                if res.returncode != 0:
                    return {"ok": False, "message": (res.stderr or res.stdout).strip()}
            else:
                # Elevate via UAC ShellExecute
                elevate_cmd = (
                    f'Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden '
                    f'-ArgumentList "-NoProfile","-Command","{script.replace(chr(34), chr(39))}"'
                )
                res = _run_hidden(["powershell", "-NoProfile", "-Command", elevate_cmd], timeout=30)
                if res.returncode != 0:
                    return {
                        "ok": False,
                        "message": "Elevazione UAC annullata o non riuscita.",
                    }
            status = self.check_windows_policy()
            return {
                "ok": bool(status.get("ok")),
                "message": "Policy Windows aggiornata e servizio WcmSvc riavviato! Wi-Fi, Ethernet e telefoni USB ora restano connessi insieme (se il PC dovesse ancora scollegare il Wi-Fi, riavvia Windows una volta)."
                if status.get("ok")
                else "Modifica inviata, ma il valore non risulta ancora 0.",
                "policy": status,
            }
        except Exception as exc:
            return {"ok": False, "message": f"Errore durante l'applicazione del fix: {exc}"}

    @staticmethod
    def _has_global_ipv6(addr: str) -> bool:
        s = (addr or "").split("%", 1)[0].strip()
        if not s:
            return False
        try:
            ip = ipaddress.IPv6Address(s)
            return bool(ip.is_global)
        except ValueError:
            return False

    def _classify_adapter(self, name: str, desc: str, is_virtual: bool, phone_hint: bool) -> str:
        low_name = name.lower()
        low_desc = desc.lower()
        combined = f"{low_name} {low_desc}"
        if phone_hint or any(k in combined for k in PHONE_KEYWORDS):
            return "phone"
        if is_virtual or any(k in combined for k in VIRTUAL_KEYWORDS):
            return "virtual"
        if "wi-fi" in combined or "wifi" in combined or "wireless" in combined or "802.11" in combined:
            return "wifi"
        if "ethernet" in combined or "gbe" in combined or "lan" in combined or "realtek" in combined or "intel" in combined:
            return "ethernet"
        return "other"

    def _probe_single_public_ip(self, local_ip: str, if_index: int) -> str:
        """
        Query this exact adapter's public IPv4 using Windows IP_UNICAST_IF (opt 31)
        so it bypasses Wintun and checks the true internet exit path of each interface.
        """
        endpoints = [
            ("api4.ipify.org", 80, "/"),
            ("ipv4.icanhazip.com", 80, "/"),
            ("checkip.amazonaws.com", 80, "/"),
        ]
        for host, port, path in endpoints:
            sock = None
            try:
                infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
                if not infos:
                    continue
                remote_addr = infos[0][4]
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(3.5)
                if os.name == "nt" and if_index > 0:
                    # IP_UNICAST_IF = 31 on Windows (network byte order interface index)
                    sock.setsockopt(socket.IPPROTO_IP, 31, struct.pack("!I", if_index))
                sock.bind((local_ip, 0))
                sock.connect(remote_addr)
                req = f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: NetMergeStudio\r\nConnection: close\r\n\r\n"
                sock.sendall(req.encode("ascii"))
                chunks = []
                while True:
                    data = sock.recv(1024)
                    if not data:
                        break
                    chunks.append(data)
                raw = b"".join(chunks).decode("utf-8", errors="ignore")
                body = raw.split("\r\n\r\n", 1)[-1].strip().splitlines()
                if body:
                    cand = body[0].strip()
                    ipaddress.IPv4Address(cand)
                    return cand
            except Exception:
                continue
            finally:
                if sock:
                    try:
                        sock.close()
                    except Exception:
                        pass
        return ""

    def refresh_public_ips_async(self, force: bool = False) -> Dict[str, Any]:
        now = time.time()
        with self._lock:
            if self._pubip_checking:
                return {"ok": True, "message": "Controllo IP pubblici già in corso..."}
            if not force and (now - self._pubip_last_check) < 18.0:
                return {"ok": True, "message": "Controllo già aggiornato."}
            nm_copy = dict(self._netmerge_list)
            self._pubip_checking = True

        def _worker() -> None:
            results: Dict[str, Dict[str, Any]] = {}
            targets = [
                (name, info.get("ipv4", ""), int(info.get("if_index", 0) or 0))
                for name, info in nm_copy.items()
                if info.get("netmerge_usable") and info.get("ipv4")
            ]

            def _one(n: str, lip: str, idx: int) -> None:
                pub = self._probe_single_public_ip(lip, idx)
                if pub:
                    results[n] = {"local_ip": lip, "public_ip": pub, "checked_at": time.time()}

            threads = [threading.Thread(target=_one, args=t, daemon=True) for t in targets]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5.0)

            with self._lock:
                # Keep previous cached IP only if adapter still has same local_ip and probe failed
                merged = {}
                for n, lip, _ in targets:
                    if n in results:
                        merged[n] = results[n]
                    elif n in self._public_ips and self._public_ips[n].get("local_ip") == lip:
                        merged[n] = self._public_ips[n]
                self._public_ips = merged
                self._pubip_last_check = time.time()
                self._pubip_checking = False
            try:
                self._sample_once()
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True, "message": "Verifica IP pubblici avviata su tutte le reti..."}

    def _refresh_metadata(self) -> None:
        win = self._query_windows_adapters()
        nm = self._query_netmerge_list()
        pol = self.check_windows_policy()
        with self._lock:
            self._win_adapters = win
            self._netmerge_list = nm
            self._policy_status = pol
        self.refresh_public_ips_async(force=True)

    # ------------------------------------------------------------------
    # Telemetry Polling (1Hz)
    # ------------------------------------------------------------------
    def _poll_loop(self) -> None:
        # Initial metadata & policy fetch immediately on background thread
        try:
            self._refresh_metadata()
            self._sample_once()
        except Exception:
            pass

        while not self._stop_event.is_set():
            time.sleep(1.0)
            self._meta_counter += 1
            if self._meta_counter >= 4:
                self._meta_counter = 0
                try:
                    win = self._query_windows_adapters()
                    nm = self._query_netmerge_list()
                    with self._lock:
                        prev_usable = {
                            k: v.get("ipv4")
                            for k, v in self._netmerge_list.items()
                            if v.get("netmerge_usable")
                        }
                        new_usable = {
                            k: v.get("ipv4")
                            for k, v in nm.items()
                            if v.get("netmerge_usable")
                        }
                        self._win_adapters = win
                        self._netmerge_list = nm
                    # Re-check public IPs immediately when a phone/adapter appears or changes IP,
                    # or periodically every ~20s (in case user toggles phone Wi-Fi on/off!)
                    if new_usable != prev_usable:
                        self.refresh_public_ips_async(force=True)
                    else:
                        self.refresh_public_ips_async(force=False)
                except Exception:
                    pass
            try:
                self._sample_once()
            except Exception:
                pass

    def _sample_once(self) -> None:
        now = time.time()
        counters = psutil.net_io_counters(pernic=True) if psutil else {}
        if_addrs = psutil.net_if_addrs() if psutil else {}
        if_stats = psutil.net_if_stats() if psutil else {}

        with self._lock:
            win_map = dict(self._win_adapters)
            nm_map = dict(self._netmerge_list)
            pub_map = dict(self._public_ips)
            cfg_adapters = self._config.get("adapters", {})
            prev_counters = self._prev_counters
            dt = max(now - self._prev_time, 0.2) if self._prev_time > 0 else 1.0

        all_names = set(counters.keys()) | set(win_map.keys()) | set(nm_map.keys())
        adapters_out: List[Dict[str, Any]] = []
        total_down_mbps = 0.0
        total_up_mbps = 0.0
        per_adapter_speeds: Dict[str, Dict[str, float]] = {}

        # Parse live net-merge per-adapter stats from engine.log (via net-merge Mbps, active/total conns, limit)
        nm_stats = self._parse_engine_stats()
        dedup_enabled = bool(self._config.get("dedup_same_router", True))

        # Group usable non-phone adapters by router key (Default Gateway or /24 IPv4 subnet)
        router_groups: Dict[str, List[Dict[str, Any]]] = {}
        for name in sorted(all_names):
            nm_info = nm_map.get(name, {})
            if not nm_info.get("netmerge_usable"):
                continue
            win_info = win_map.get(name, {})
            gw = win_info.get("gateway") or ""
            ip4 = nm_info.get("ipv4") or ""
            parts = ip4.split(".")
            key = f"gw:{gw}" if gw else (f"sub:{'.'.join(parts[:3])}" if len(parts) == 4 else "")
            if not key:
                continue
            desc = win_info.get("description", "")
            is_virtual = bool(win_info.get("virtual", False))
            phone_hint = bool(nm_info.get("phone_hint", False))
            kind = self._classify_adapter(name, desc, is_virtual, phone_hint)
            user_cfg = cfg_adapters.get(name, {})
            is_phone_override = user_cfg.get("is_phone", None)
            is_phone = (kind == "phone") if is_phone_override is None else bool(is_phone_override)
            # Never deduplicate/shadow phone tethers against home Ethernet/Wi-Fi
            if is_phone:
                continue
            st = if_stats.get(name)
            speed_val = st.speed if st and st.speed else 0
            # Stability rank: Ethernet (0) > Phone USB (1) > Wi-Fi (2) > Other (3)
            rank_map = {"ethernet": 0, "phone": 1, "wifi": 2, "other": 3, "virtual": 4}
            router_groups.setdefault(key, []).append(
                {
                    "name": name,
                    "rank": rank_map.get(kind, 3),
                    "speed": speed_val,
                }
            )

        # Pick the single active adapter per router group (user preference or most stable),
        # splitting out subgroups if adapters on the same local gateway have known DIFFERENT public IPs.
        router_prefs = self._config.get("router_preferred", {})
        shadowed_by: Dict[str, str] = {}
        same_router_peers: Dict[str, List[str]] = {}
        adapter_router_key: Dict[str, str] = {}
        adapter_router_members: Dict[str, List[Dict[str, Any]]] = {}

        def _apply_router_subgroup(rkey: str, sub_members: List[Dict[str, Any]]) -> None:
            for m in sub_members:
                adapter_router_key[m["name"]] = rkey
            if len(sub_members) <= 1:
                return
            sub_members.sort(key=lambda m: (m["rank"], -m["speed"], m["name"].lower()))
            pref = router_prefs.get(rkey)
            winner = pref if pref and any(m["name"] == pref for m in sub_members) else sub_members[0]["name"]
            member_summaries = []
            for m in sub_members:
                nm = m["name"]
                wi = win_map.get(nm, {})
                st_m = if_stats.get(nm)
                member_summaries.append(
                    {
                        "name": nm,
                        "kind": self._classify_adapter(
                            nm,
                            wi.get("description", ""),
                            bool(wi.get("virtual", False)),
                            bool(nm_map.get(nm, {}).get("phone_hint", False)),
                        ),
                        "link_speed": wi.get("link_speed") or (f"{st_m.speed} Mbps" if st_m and st_m.speed else ""),
                        "active": nm == winner,
                        "recommended": nm == sub_members[0]["name"],
                    }
                )
            for m in sub_members:
                same_router_peers[m["name"]] = [x["name"] for x in sub_members if x["name"] != m["name"]]
                adapter_router_members[m["name"]] = member_summaries
                if m["name"] != winner and dedup_enabled:
                    shadowed_by[m["name"]] = winner

        for key, members in router_groups.items():
            if len(members) <= 1:
                _apply_router_subgroup(key, members)
                continue
            member_pubs: Dict[str, str] = {}
            for m in members:
                mname = m["name"]
                pinfo = pub_map.get(mname, {})
                lip = nm_map.get(mname, {}).get("ipv4") or ""
                if pinfo.get("local_ip") == lip and pinfo.get("public_ip"):
                    member_pubs[mname] = pinfo["public_ip"]
            known_pubs = set(member_pubs.values())
            if len(known_pubs) > 1:
                # Separate internet lines happen to use the same local gateway IP (e.g. 192.168.1.1)
                by_pub: Dict[str, List[Dict[str, Any]]] = {}
                for m in members:
                    pub = member_pubs.get(m["name"])
                    if pub:
                        by_pub.setdefault(pub, []).append(m)
                    else:
                        _apply_router_subgroup(f"{key}|unverified:{m['name']}", [m])
                for pub, sub in by_pub.items():
                    _apply_router_subgroup(f"{key}|pub:{pub}", sub)
            else:
                _apply_router_subgroup(key, members)

        for name in sorted(all_names):
            # Ignore loopback pseudo-interface
            if "loopback" in name.lower():
                continue

            win_info = win_map.get(name, {})
            nm_info = nm_map.get(name, {})
            st = if_stats.get(name)
            addrs = if_addrs.get(name, [])

            ipv4 = nm_info.get("ipv4") or ""
            ipv6 = nm_info.get("ipv6") or ""
            for a in addrs:
                if a.family == socket.AF_INET and not ipv4:
                    ipv4 = a.address
                elif a.family == socket.AF_INET6 and not ipv6 and self._has_global_ipv6(a.address):
                    ipv6 = a.address.split("%")[0]

            desc = win_info.get("description", "")
            is_virtual = bool(win_info.get("virtual", False))
            phone_hint = bool(nm_info.get("phone_hint", False))
            kind = self._classify_adapter(name, desc, is_virtual, phone_hint)

            # Skip pure virtual adapters that aren't usable by net-merge unless they are net-merge itself
            is_up = bool(st.isup) if st else (win_info.get("status", "").lower() == "up")
            usable = bool(nm_info.get("netmerge_usable", False))

            # Speed calculation (3-second sliding window smooths Windows TCP receive-window bursts
            # so capped links display their true sustained rate instead of sawtooth spikes)
            raw_down_mbps = 0.0
            raw_up_mbps = 0.0
            bytes_recv = 0
            bytes_sent = 0
            if name in counters:
                cur = counters[name]
                bytes_recv = cur.bytes_recv
                bytes_sent = cur.bytes_sent
                if name in prev_counters and self._prev_time > 0:
                    prev = prev_counters[name]
                    d_recv = max(0, cur.bytes_recv - prev.bytes_recv)
                    d_sent = max(0, cur.bytes_sent - prev.bytes_sent)
                    raw_down_mbps = (d_recv * 8.0) / (dt * 1_000_000.0)
                    raw_up_mbps = (d_sent * 8.0) / (dt * 1_000_000.0)

            win = self._speed_windows.setdefault(name, deque(maxlen=3))
            win.append((raw_down_mbps, raw_up_mbps))
            down_mbps = sum(x[0] for x in win) / len(win)
            up_mbps = sum(x[1] for x in win) / len(win)

            user_cfg = cfg_adapters.get(name, {})
            enabled = user_cfg.get("enabled", True)
            alias = user_cfg.get("alias", "")
            limit_mbps = float(user_cfg.get("limit_mbps", 0) or 0)
            weight = int(user_cfg.get("weight", 1) or 1)
            is_phone_override = user_cfg.get("is_phone", None)
            is_phone = (kind == "phone") if is_phone_override is None else bool(is_phone_override)

            # Same-router deduplication info
            same_router_with = same_router_peers.get(name, [])
            dedup_shadowed_by = shadowed_by.get(name, "")

            live_nm = nm_stats.get(name, {})
            nm_mbps = float(live_nm.get("nm_mbps", 0.0) or 0.0)
            direct_bypass_mbps = max(0.0, (down_mbps + up_mbps) - nm_mbps)

            # Count towards aggregated real-network total (exclude virtual/wintun double-counting)
            if kind != "virtual" and (usable or (is_up and ipv4 and not ipv4.startswith("169.254."))):
                total_down_mbps += down_mbps
                total_up_mbps += up_mbps
                per_adapter_speeds[name] = {
                    "down": round(down_mbps, 2),
                    "up": round(up_mbps, 2),
                }

            adapters_out.append(
                {
                    "name": name,
                    "display_name": alias or name,
                    "alias": alias,
                    "description": desc,
                    "kind": "phone" if is_phone else kind,
                    "is_phone": is_phone,
                    "auto_phone": kind == "phone",
                    "is_up": is_up,
                    "link_speed": win_info.get("link_speed") or (f"{st.speed} Mbps" if st and st.speed else ""),
                    "ipv4": ipv4,
                    "ipv6": ipv6,
                    "gateway": win_info.get("gateway", ""),
                    "usable": usable,
                    "reason": nm_info.get("netmerge_reason")
                    or ("Pronta" if usable else ("Disconnessa" if not is_up else "Esclusa / Virtuale")),
                    "enabled": bool(enabled) and not bool(dedup_shadowed_by),
                    "user_enabled": bool(enabled),
                    "dedup_shadowed_by": dedup_shadowed_by,
                    "router_key": adapter_router_key.get(name, ""),
                    "router_members": adapter_router_members.get(name, []),
                    "limit_mbps": limit_mbps,
                    "weight": weight,
                    "down_mbps": round(down_mbps, 2),
                    "up_mbps": round(up_mbps, 2),
                    "nm_mbps": nm_mbps,
                    "direct_bypass_mbps": round(direct_bypass_mbps, 2),
                    "nm_active": live_nm.get("active", 0),
                    "nm_total": live_nm.get("total", 0),
                    "nm_limit": live_nm.get("limit_mbps", 0.0),
                    "nm_weight": live_nm.get("weight", None),
                    "nm_failed": live_nm.get("failed", 0),
                    "same_router_with": same_router_with,
                    "bytes_recv": bytes_recv,
                    "bytes_sent": bytes_sent,
                }
            )

        # Mask helper so screenshots stay privacy-friendly (e.g. 101.57.229.x)
        def _mask_ip(ip_str: str) -> str:
            pts = ip_str.split(".")
            return f"{pts[0]}.{pts[1]}.{pts[2]}.x" if len(pts) == 4 else ip_str

        # Detect non-shadowed usable adapters that share the exact same PUBLIC IP
        # (e.g., phone USB tethering while phone is STILL connected to home Wi-Fi!)
        with self._lock:
            pub_map = dict(self._public_ips)

        pub_groups: Dict[str, List[Dict[str, Any]]] = {}
        for a in adapters_out:
            if not a["usable"] or a.get("dedup_shadowed_by"):
                a["public_ip_masked"] = ""
                a["same_public_ip_with"] = []
                continue
            pinfo = pub_map.get(a["name"], {})
            pub = pinfo.get("public_ip", "") if pinfo.get("local_ip") == a["ipv4"] else ""
            a["public_ip_masked"] = _mask_ip(pub) if pub else ""
            a["same_public_ip_with"] = []
            if pub:
                pub_groups.setdefault(pub, []).append(a)

        for pub, group in pub_groups.items():
            if len(group) > 1:
                for a in group:
                    a["same_public_ip_with"] = [x["display_name"] for x in group if x["name"] != a["name"]]

        # Sort: usable first, then phones/wifi/ethernet, then virtual
        kind_order = {"phone": 0, "ethernet": 1, "wifi": 2, "other": 3, "virtual": 4}
        adapters_out.sort(key=lambda a: (0 if a["usable"] else 1, kind_order.get(a["kind"], 5), a["name"].lower()))

        sample = {
            "ts": round(now, 2),
            "total_down_mbps": round(total_down_mbps, 2),
            "total_up_mbps": round(total_up_mbps, 2),
            "per_adapter": per_adapter_speeds,
        }

        with self._lock:
            self._prev_counters = counters
            self._prev_time = now
            self._adapters_cache = adapters_out
            self._history.append(sample)

    # ------------------------------------------------------------------
    # Engine Control (net-merge run / socks / off / cleanup)
    # ------------------------------------------------------------------
    def _query_netmerge_status(self) -> Dict[str, Any]:
        running_proc = self._engine_proc is not None and self._engine_proc.poll() is None
        nm_running = False
        waybar_data: Dict[str, Any] = {}
        raw_status = ""

        if NET_MERGE_EXE.exists():
            try:
                res = _run_hidden(
                    [str(NET_MERGE_EXE), "status", "-state-dir", str(STATE_DIR), "-waybar"],
                    timeout=3,
                )
                txt = (res.stdout or "").strip()
                if txt.startswith("{"):
                    waybar_data = json.loads(txt)
                    cls = str(waybar_data.get("class", "")).lower()
                    if cls in ("on", "merging", "active", "running") or "merging" in str(waybar_data.get("text", "")).lower():
                        nm_running = True
            except Exception:
                pass
            try:
                res2 = _run_hidden(
                    [str(NET_MERGE_EXE), "status", "-state-dir", str(STATE_DIR)],
                    timeout=3,
                )
                raw_status = (res2.stdout or "").strip()
                if "running" in raw_status.lower() or "merging" in raw_status.lower() or "active" in raw_status.lower():
                    if "not running" not in raw_status.lower() and "off" != raw_status.lower():
                        nm_running = True
            except Exception:
                pass

        is_running = running_proc or nm_running
        if not is_running and self._engine_proc is not None and self._engine_proc.poll() is not None:
            self._engine_proc = None

        return {
            "running": is_running,
            "mode": self._engine_mode if is_running else self._config.get("mode", "system"),
            "socks_listen": self._config.get("socks_listen", "127.0.0.1:1080"),
            "started_at": self._engine_started_at if is_running else None,
            "is_admin": is_admin(),
            "netmerge_version": self._netmerge_version,
            "netmerge_found": NET_MERGE_EXE.exists(),
            "waybar": waybar_data,
            "raw_status": raw_status,
            "last_error": self._last_error,
            "last_auto_capture": self._last_auto_capture,
        }

    def _compute_ipv6_disable_targets(
        self,
        usable_adapters: List[Dict[str, Any]],
        enabled_usable: List[Dict[str, Any]],
        ipv6_mode: str,
        force_ipv4: bool,
    ) -> List[str]:
        """
        Return only the usable adapters that actually need IPv6 temporarily disabled:
        - Never touch adapters when none have global IPv6 (avoids resetting IPv4-only NICs on Win10).
        - When ipv6_mode == 'off', or when at least one enabled adapter is IPv4-only while another
          has global IPv6, return only the adapters that have global IPv6 (or had it disabled by us).
        """
        if not force_ipv4:
            return []
        with self._lock:
            prev_orig = set(self._ipv6_orig_adapters)
        with_v6 = [
            a["name"]
            for a in usable_adapters
            if self._has_global_ipv6(a.get("ipv6", "")) or a["name"] in prev_orig
        ]
        if not with_v6:
            return []
        with_v6_set = set(with_v6)
        enabled_without_v6 = [a["name"] for a in enabled_usable if a["name"] not in with_v6_set]
        if ipv6_mode == "off" or enabled_without_v6:
            return with_v6
        return []

    def _wait_adapters_ready(self, names: List[str], timeout_sec: float = 6.0) -> None:
        if not names:
            return
        if not psutil:
            time.sleep(2.0)
            return
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            try:
                stats = psutil.net_if_stats()
                addrs = psutil.net_if_addrs()
                all_ready = True
                for name in names:
                    st = stats.get(name)
                    if not st or not st.isup:
                        all_ready = False
                        break
                    has_v4 = any(
                        a.family == socket.AF_INET and a.address and not a.address.startswith("169.254.")
                        for a in addrs.get(name, [])
                    )
                    if not has_v4:
                        all_ready = False
                        break
                if all_ready:
                    return
            except Exception:
                pass
            time.sleep(0.25)

    def start_engine(self, mode: Optional[str] = None) -> Dict[str, Any]:
        if not NET_MERGE_EXE.exists():
            return {"ok": False, "message": f"File net-merge.exe non trovato in {BASE_DIR}"}

        # Refresh adapter metadata immediately so start uses live interface state
        try:
            win = self._query_windows_adapters()
            nm = self._query_netmerge_list()
            with self._lock:
                self._win_adapters = win
                self._netmerge_list = nm
            self._sample_once()
        except Exception:
            pass

        with self._lock:
            cfg = json.loads(json.dumps(self._config))
            adapters = list(self._adapters_cache)
            already_disabled = list(self._disabled_ipv6_adapters)

        chosen_mode = mode or cfg.get("mode", "system")
        if chosen_mode not in ("system", "socks"):
            chosen_mode = "system"

        usable_adapters = [a for a in adapters if a["usable"]]
        enabled_usable = [a for a in usable_adapters if a["enabled"] and not a.get("dedup_shadowed_by")]
        if not enabled_usable and usable_adapters:
            return {
                "ok": False,
                "message": "Nessuna scheda di rete abilitata. Attiva almeno una connessione prima di avviare.",
            }

        ipv6_mode = str(cfg.get("ipv6", "auto"))
        force_ipv4 = bool(cfg.get("force_ipv4_anti_bypass", True))
        ipv6_targets: List[str] = []
        if chosen_mode == "system" and is_admin():
            ipv6_targets = self._compute_ipv6_disable_targets(
                usable_adapters, enabled_usable, ipv6_mode, force_ipv4
            )

        # Stop existing engine without blindly bouncing IPv6 on adapters that should remain IPv6-disabled
        self.stop_engine(restore_ipv6=False)
        time.sleep(0.4)

        if is_admin():
            target_set = set(ipv6_targets)
            to_restore = [n for n in already_disabled if n not in target_set]
            to_disable = [n for n in ipv6_targets if n not in set(already_disabled)]
            if to_restore:
                self._restore_ipv6_on_adapters(only_names=to_restore)
            if to_disable:
                self._disable_ipv6_on_adapters(to_disable)
                self._wait_adapters_ready(to_disable, timeout_sec=6.0)
                try:
                    nm_after = self._query_netmerge_list()
                    with self._lock:
                        self._netmerge_list = nm_after
                    self._sample_once()
                except Exception:
                    pass

        # Build flags
        subcmd = "run" if chosen_mode == "system" else "socks"
        mtu_val = max(1280, min(9000, int(cfg.get("mtu", 9000) or 9000)))
        cmd = [
            str(NET_MERGE_EXE),
            subcmd,
            "-state-dir",
            str(STATE_DIR),
            "-log",
            str(ENGINE_LOG_FILE),
            "-stats",
            "2s",
            "-rescan",
            f"{int(cfg.get('rescan_seconds', 2))}s",
            "-ipv6",
            ipv6_mode,
            "-mtu",
            str(mtu_val),
        ]

        if chosen_mode == "socks":
            cmd.extend(["-listen", str(cfg.get("socks_listen", "127.0.0.1:1080"))])
        else:
            cmd.append("-hidden")

        # Sync all saved speed limits to state/limits.json before starting
        for a in usable_adapters:
            self._apply_netmerge_limit(a["name"], float(a.get("limit_mbps", 0) or 0))

        # Only pass -include if user disabled or auto-dedup excluded at least one usable adapter
        if usable_adapters and len(enabled_usable) < len(usable_adapters):
            cmd.extend(["-include", ",".join(a["name"] for a in enabled_usable)])

        # Weights
        auto_weight = bool(cfg.get("auto_weight", True))
        if auto_weight:
            cmd.append("-auto-weight=true")
        else:
            cmd.append("-auto-weight=false")
            for a in enabled_usable:
                w = max(1, int(a.get("weight", 1) or 1))
                cmd.extend(["-weight", f"{a['name']}={w}"])

        # Phone adapters & cool-down:
        # Only pass -phone when phone_cooling is enabled so phones give 100% full speed by default
        if cfg.get("phone_cooling"):
            phone_names = [a["name"] for a in enabled_usable if a.get("is_phone")]
            if phone_names:
                cmd.extend(["-phone", ",".join(phone_names)])
            cmd.append("-phone-cooling")
            cmd.extend(["-phone-cool", str(float(cfg.get("phone_cool_mbps", 20.0)))])

        # Clear old log file
        try:
            ENGINE_LOG_FILE.write_text(
                f"[{time.strftime('%H:%M:%S')}] Avvio net-merge ({chosen_mode})...\n",
                encoding="utf-8",
            )
        except Exception:
            pass

        try:
            startupinfo = None
            creationflags = 0
            if os.name == "nt":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                creationflags = subprocess.CREATE_NO_WINDOW

            proc = subprocess.Popen(
                cmd,
                cwd=str(NET_MERGE_EXE.parent),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                startupinfo=startupinfo,
                creationflags=creationflags,
            )
            started_at = time.time()
            with self._lock:
                self._engine_proc = proc
                self._engine_mode = chosen_mode
                self._engine_started_at = started_at
                self._config["mode"] = chosen_mode
                self._last_error = ""
                self._last_auto_capture = ""
                self._save_config()

            if chosen_mode == "system" and is_admin() and cfg.get("auto_capture_downloaders", True):
                threading.Thread(
                    target=self._auto_capture_after_start,
                    args=(started_at,),
                    daemon=True,
                ).start()

            note = ""
            if chosen_mode == "system" and not is_admin():
                note = " (Se richiesto, accetta la finestra UAC di Windows per attivare l'adattatore virtuale Wintun)."
            return {
                "ok": True,
                "message": f"Aggregazione avviata in modalità {'Sistema (Wintun)' if chosen_mode == 'system' else 'Proxy SOCKS5'}{note}",
                "command": " ".join(cmd),
            }
        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)
            return {"ok": False, "message": f"Impossibile avviare net-merge: {exc}"}

    def _disable_ipv6_on_adapters(self, names: List[str]) -> None:
        if os.name != "nt" or not is_admin() or not names:
            return
        quoted = ",".join("'" + n.replace("'", "''") + "'" for n in names)
        ps = (
            f"@({quoted}) | ForEach-Object {{ "
            "Disable-NetAdapterBinding -Name $_ -ComponentID ms_tcpip6 -Confirm:$false -ErrorAction SilentlyContinue }"
        )
        try:
            _run_hidden(["powershell", "-NoProfile", "-Command", ps], timeout=10)
            with self._lock:
                self._disabled_ipv6_adapters = list(set(self._disabled_ipv6_adapters) | set(names))
                self._ipv6_orig_adapters.update(names)
        except Exception:
            pass

    def _restore_ipv6_on_adapters(
        self,
        extra_names: Optional[List[str]] = None,
        only_names: Optional[List[str]] = None,
    ) -> None:
        with self._lock:
            if only_names is not None:
                only_set = set(only_names)
                names = list(only_set)
                self._disabled_ipv6_adapters = [
                    n for n in self._disabled_ipv6_adapters if n not in only_set
                ]
                self._ipv6_orig_adapters -= only_set
            else:
                names = list(set(self._disabled_ipv6_adapters) | set(extra_names or []))
                self._disabled_ipv6_adapters = []
                self._ipv6_orig_adapters.clear()
        if os.name != "nt" or not is_admin() or not names:
            return
        quoted = ",".join("'" + n.replace("'", "''") + "'" for n in names)
        ps = (
            f"@({quoted}) | ForEach-Object {{ "
            "Enable-NetAdapterBinding -Name $_ -ComponentID ms_tcpip6 -Confirm:$false -ErrorAction SilentlyContinue }"
        )
        try:
            _run_hidden(["powershell", "-NoProfile", "-Command", ps], timeout=10)
        except Exception:
            pass

    def stop_engine(self, restore_ipv6: bool = True) -> Dict[str, Any]:
        # First try graceful net-merge off
        if NET_MERGE_EXE.exists():
            try:
                _run_hidden([str(NET_MERGE_EXE), "off", "-state-dir", str(STATE_DIR)], timeout=4)
            except Exception:
                pass

        with self._lock:
            proc = self._engine_proc
            self._engine_proc = None
            self._engine_started_at = None

        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        if restore_ipv6:
            self._restore_ipv6_on_adapters()
        return {"ok": True, "message": "Aggregazione fermata e rete ripristinata."}

    def cleanup_routes(self) -> Dict[str, Any]:
        if not NET_MERGE_EXE.exists():
            return {"ok": False, "message": "net-merge.exe non trovato"}
        # Also restore IPv6 on all physical adapters in case of an unexpected exit
        with self._lock:
            phys = [a["name"] for a in self._adapters_cache if a.get("kind") != "virtual"]
        if is_admin():
            self._restore_ipv6_on_adapters(phys)
        try:
            if is_admin():
                res = _run_hidden([str(NET_MERGE_EXE), "cleanup"], timeout=8)
                msg = (res.stdout or res.stderr).strip() or "Pulizia rotte completata."
                return {"ok": res.returncode == 0, "message": msg}
            else:
                elevate = (
                    f'Start-Process "{NET_MERGE_EXE}" -Verb RunAs -Wait -WindowStyle Hidden '
                    f'-ArgumentList "cleanup"'
                )
                res = _run_hidden(["powershell", "-NoProfile", "-Command", elevate], timeout=25)
                return {
                    "ok": res.returncode == 0,
                    "message": "Pulizia rotte eseguita con privilegi di amministratore."
                    if res.returncode == 0
                    else "Operazione UAC annullata.",
                }
        except Exception as exc:
            return {"ok": False, "message": f"Errore durante la pulizia: {exc}"}

    def _parse_engine_stats(self) -> Dict[str, Dict[str, Any]]:
        """Parse the latest stats block from engine.log (via net-merge Mbps, active/total conns)."""
        if not ENGINE_LOG_FILE.exists():
            return {}
        try:
            lines = ENGINE_LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            return {}

        # Find the last '--- HH:MM:SS' header
        last_sep = -1
        for i in range(len(lines) - 1, -1, -1):
            if lines[i].startswith("--- "):
                last_sep = i
                break
            if "net-merge is OFF" in lines[i]:
                return {}
        if last_sep < 0:
            return {}

        stats: Dict[str, Dict[str, Any]] = {}
        pat = re.compile(
            r"^(.+?)\s+v4\s+\S+\s+v6\s+\S+.*?via net-merge\s+([0-9.]+)\s+active\s+(\d+)\s+total\s+(\d+)"
        )
        lim_pat = re.compile(r"limit\s+([0-9.]+)\s+Mbit/s")
        w_pat = re.compile(r"\bw\s+([0-9.]+)/([0-9.]+)")
        fail_pat = re.compile(r"\bfailed\s+(\d+)")
        for line in lines[last_sep + 1 :]:
            s = line.strip()
            m = pat.match(s)
            if m:
                name = m.group(1).strip()
                lm = lim_pat.search(s)
                wm = w_pat.search(s)
                fm = fail_pat.search(s)
                stats[name] = {
                    "nm_mbps": float(m.group(2)),
                    "active": int(m.group(3)),
                    "total": int(m.group(4)),
                    "limit_mbps": float(lm.group(1)) if lm else 0.0,
                    "weight": float(wm.group(1)) if wm else None,
                    "weight_max": float(wm.group(2)) if wm else None,
                    "failed": int(fm.group(1)) if fm else 0,
                }
        return stats

    def read_logs(self, max_lines: int = 80) -> List[str]:
        if not ENGINE_LOG_FILE.exists():
            return []
        try:
            lines = ENGINE_LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
            return lines[-max_lines:]
        except Exception:
            return []

    def _get_physical_ips(self) -> Dict[str, str]:
        with self._lock:
            adapters = list(self._adapters_cache)
        ip_to_adapter: Dict[str, str] = {}
        for a in adapters:
            if a.get("kind") != "virtual" and a.get("ipv4"):
                ip_to_adapter[a["ipv4"]] = a["name"]
        return ip_to_adapter

    def _get_netmerge_pids(self) -> set:
        pids = set()
        if not psutil:
            return pids
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                nm = (proc.info.get("name") or "").lower()
                if nm in ("net-merge.exe", "net-merge-tray.exe"):
                    pids.add(proc.info["pid"])
            except Exception:
                pass
        return pids

    def get_bypassing_apps(self) -> List[Dict[str, Any]]:
        """
        Detect apps that hold ESTABLISHED external IPv4 TCP connections bound directly
        to physical NIC IPs (not through net-merge's Wintun adapter). Those pre-existing
        or direct-bound connections ignore both aggregation AND net-merge speed limits.
        """
        if not psutil:
            return []
        ip_map = self._get_physical_ips()
        if not ip_map:
            return []
        nm_pids = self._get_netmerge_pids()
        my_pid = os.getpid()
        by_proc: Dict[str, Dict[str, Any]] = {}

        try:
            conns = psutil.net_connections(kind="tcp4")
        except Exception:
            return []

        for c in conns:
            if c.status != "ESTABLISHED" or not c.laddr or not c.raddr:
                continue
            if c.laddr.ip not in ip_map:
                continue
            pid = c.pid or 0
            if pid in nm_pids or pid == my_pid or pid == 0:
                continue
            try:
                rip = ipaddress.ip_address(c.raddr.ip)
                if rip.is_private or rip.is_loopback or rip.is_link_local:
                    continue
            except Exception:
                continue

            try:
                pname = psutil.Process(pid).name()
            except Exception:
                pname = f"PID {pid}"

            entry = by_proc.setdefault(
                pname.lower(),
                {"process_name": pname, "connections": 0, "adapters": set()},
            )
            entry["connections"] += 1
            entry["adapters"].add(ip_map[c.laddr.ip])

        result = [
            {
                "process_name": v["process_name"],
                "connections": v["connections"],
                "adapters": sorted(v["adapters"]),
                "is_downloader": v["process_name"].lower() in AUTO_CAPTURE_PROCESSES,
            }
            for v in by_proc.values()
        ]
        result.sort(key=lambda x: (-x["connections"], x["process_name"].lower()))
        return result[:10]

    def capture_bypassing_connections(
        self,
        process_name: Optional[str] = None,
        process_names: Optional[set] = None,
    ) -> Dict[str, Any]:
        """
        Reset direct external TCP4 sockets for a given app (or set of apps, or all bypassing apps)
        via Win32 SetTcpEntry(MIB_TCP_STATE_DELETE_TCB) so downloads started BEFORE net-merge
        immediately reconnect through net-merge and obey bandwidth limits + aggregation.
        """
        if os.name != "nt":
            return {"ok": False, "message": "Disponibile solo su Windows."}
        if not is_admin():
            return {"ok": False, "message": "Richiede privilegi di Amministratore."}
        if not psutil:
            return {"ok": False, "message": "Modulo psutil non disponibile."}

        class MIB_TCPROW(ctypes.Structure):
            _fields_ = [
                ("dwState", ctypes.c_uint32),
                ("dwLocalAddr", ctypes.c_uint32),
                ("dwLocalPort", ctypes.c_uint32),
                ("dwRemoteAddr", ctypes.c_uint32),
                ("dwRemotePort", ctypes.c_uint32),
            ]

        MIB_TCP_STATE_DELETE_TCB = 12
        iphlpapi = ctypes.windll.iphlpapi
        ip_map = self._get_physical_ips()
        nm_pids = self._get_netmerge_pids()
        my_pid = os.getpid()
        target_low = (process_name or "").strip().lower()
        target_set = {str(p).strip().lower() for p in process_names} if process_names else set()

        closed = 0
        failed = 0
        try:
            conns = psutil.net_connections(kind="tcp4")
        except Exception as exc:
            return {"ok": False, "message": f"Impossibile leggere connessioni: {exc}"}

        for c in conns:
            if c.status != "ESTABLISHED" or not c.laddr or not c.raddr:
                continue
            if c.laddr.ip not in ip_map:
                continue
            pid = c.pid or 0
            if pid in nm_pids or pid == my_pid or pid == 0:
                continue
            try:
                rip = ipaddress.ip_address(c.raddr.ip)
                if rip.is_private or rip.is_loopback or rip.is_link_local:
                    continue
            except Exception:
                continue

            if target_low or target_set:
                try:
                    pname = psutil.Process(pid).name().lower()
                except Exception:
                    continue
                if target_low and pname != target_low:
                    continue
                if target_set and pname not in target_set:
                    continue

            try:
                row = MIB_TCPROW(
                    dwState=MIB_TCP_STATE_DELETE_TCB,
                    dwLocalAddr=struct.unpack("<I", socket.inet_aton(c.laddr.ip))[0],
                    dwLocalPort=socket.htons(c.laddr.port),
                    dwRemoteAddr=struct.unpack("<I", socket.inet_aton(c.raddr.ip))[0],
                    dwRemotePort=socket.htons(c.raddr.port),
                )
                rc = iphlpapi.SetTcpEntry(ctypes.byref(row))
                if rc == 0:
                    closed += 1
                else:
                    failed += 1
            except Exception:
                failed += 1

        if closed == 0:
            return {
                "ok": False,
                "message": "Nessuna connessione diretta trovata da riconnettere"
                + (f" per {process_name}." if process_name else "."),
            }
        who = f"di {process_name}" if process_name else "dirette"
        return {
            "ok": True,
            "closed": closed,
            "message": f"Riconnesse {closed} connessioni {who}: ora rientrano nell'aggregatore e rispettano i limiti!",
        }

    def _auto_capture_after_start(self, started_at: float) -> None:
        """
        Wait for net-merge Wintun routes to become active, then automatically reset pre-existing
        direct TCP4 connections of known downloaders/launchers (Epic, Steam, etc.) so they
        immediately reconnect across all aggregated adapters.
        """
        deadline = time.monotonic() + 8.0
        ready = False
        while time.monotonic() < deadline:
            with self._lock:
                if self._engine_started_at != started_at or self._engine_proc is None or self._engine_proc.poll() is not None:
                    return
            try:
                if ENGINE_LOG_FILE.exists():
                    txt = ENGINE_LOG_FILE.read_text(encoding="utf-8", errors="replace")
                    if "net-merge is ON" in txt:
                        ready = True
                        break
            except Exception:
                pass
            time.sleep(0.4)

        if not ready:
            return
        time.sleep(0.5)
        with self._lock:
            if self._engine_started_at != started_at or self._engine_proc is None or self._engine_proc.poll() is not None:
                return

        res = self.capture_bypassing_connections(process_names=AUTO_CAPTURE_PROCESSES)
        if res.get("ok") and res.get("closed", 0) > 0:
            with self._lock:
                self._last_auto_capture = f"Auto-catturate {res['closed']} connessioni launcher/download."

    def get_snapshot(self) -> Dict[str, Any]:
        engine = self._query_netmerge_status()
        with self._lock:
            adapters = list(self._adapters_cache)
            history = list(self._history)
            policy = dict(self._policy_status)
            cfg = json.loads(json.dumps(self._config))

        # Count unique usable connections (same-router duplicates count once!)
        usable_count = sum(1 for a in adapters if a["usable"] and not a.get("dedup_shadowed_by"))
        enabled_usable_count = sum(1 for a in adapters if a["usable"] and a["enabled"] and not a.get("dedup_shadowed_by"))
        phone_count = sum(1 for a in adapters if a["is_phone"] and (a["usable"] or a["is_up"]))
        latest = history[-1] if history else {"total_down_mbps": 0.0, "total_up_mbps": 0.0}
        bypassing_apps = self.get_bypassing_apps() if engine.get("running") and engine.get("mode") == "system" else []

        # Build clear user-facing alerts when active non-shadowed networks share the same public IP
        # (classic case: phone tethered via USB while still connected to home Wi-Fi!)
        shared_public_ip_alerts: List[Dict[str, Any]] = []
        seen_pub_masks = set()
        for a in adapters:
            if a.get("same_public_ip_with") and a.get("public_ip_masked"):
                mask = a["public_ip_masked"]
                if mask in seen_pub_masks:
                    continue
                seen_pub_masks.add(mask)
                group_adapters = [
                    x for x in adapters
                    if x.get("usable") and not x.get("dedup_shadowed_by") and x.get("public_ip_masked") == mask
                ]
                phones = [x["display_name"] for x in group_adapters if x.get("is_phone")]
                others = [x["display_name"] for x in group_adapters if not x.get("is_phone")]
                shared_public_ip_alerts.append(
                    {
                        "public_ip_masked": mask,
                        "adapters": [x["display_name"] for x in group_adapters],
                        "phones": phones,
                        "others": others,
                        "is_phone_on_home_wifi": bool(phones and others),
                    }
                )

        return {
            "engine": engine,
            "summary": {
                "total_down_mbps": latest["total_down_mbps"],
                "total_up_mbps": latest["total_up_mbps"],
                "usable_adapters": usable_count,
                "enabled_usable_adapters": enabled_usable_count,
                "phone_adapters": phone_count,
            },
            "adapters": adapters,
            "bypassing_apps": bypassing_apps,
            "shared_public_ip_alerts": shared_public_ip_alerts,
            "history": history,
            "policy": policy,
            "config": cfg,
            "logs": self.read_logs(50),
        }

    def shutdown(self) -> None:
        self._stop_event.set()
        self.stop_engine()
