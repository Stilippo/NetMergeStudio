import argparse
import json
import mimetypes
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict
from urllib.parse import urlparse

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from drivers import UsbDriverManager
from net_manager import NetworkManager
from speedtest import MultiConnectionSpeedtest
from updater import AppUpdater
from version import APP_VERSION, get_static_dir

STATIC_DIR = get_static_dir()

manager: NetworkManager
speedtester: MultiConnectionSpeedtest
updater: AppUpdater
driver_manager: UsbDriverManager


def _json_response(handler: BaseHTTPRequestHandler, data: Any, status: int = 200) -> None:
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def _read_json_body(handler: BaseHTTPRequestHandler) -> Dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0") or 0)
    if length <= 0:
        return {}
    raw = handler.rfile.read(length)
    try:
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


class AppHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        # Keep console quiet unless debugging
        pass

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/ping":
            _json_response(self, {"ok": True})
            return

        if path == "/api/snapshot":
            snap = manager.get_snapshot()
            snap["speedtest"] = speedtester.get_state()
            snap["update"] = updater.get_state()
            snap["drivers"] = driver_manager.get_state()
            _json_response(self, snap)
            return

        if path == "/api/update":
            _json_response(self, updater.get_state())
            return

        if path == "/api/drivers":
            _json_response(self, driver_manager.get_state())
            return

        if path == "/api/policy":
            _json_response(self, manager.check_windows_policy())
            return

        if path == "/api/speedtest":
            _json_response(self, speedtester.get_state())
            return

        if path == "/api/stream":
            self._handle_sse()
            return

        # Serve static assets
        if path == "/" or path == "":
            rel = "index.html"
        else:
            rel = path.lstrip("/")

        target = (STATIC_DIR / rel).resolve()
        try:
            target.relative_to(STATIC_DIR.resolve())
        except ValueError:
            self.send_error(HTTPStatus.FORBIDDEN)
            return

        if not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        ctype, _ = mimetypes.guess_type(str(target))
        if not ctype:
            ctype = "application/octet-stream"
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8" if ctype.startswith("text/") or "javascript" in ctype else ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        body = _read_json_body(self)

        if path == "/api/engine/start":
            res = manager.start_engine(body.get("mode"))
            _json_response(self, res)
            return

        if path == "/api/engine/stop":
            res = manager.stop_engine()
            _json_response(self, res)
            return

        if path == "/api/engine/cleanup":
            res = manager.cleanup_routes()
            _json_response(self, res)
            return

        if path == "/api/config":
            cfg = manager.update_config(body)
            _json_response(self, {"ok": True, "config": cfg})
            return

        if path == "/api/adapter":
            name = str(body.get("name") or "").strip()
            if not name:
                _json_response(self, {"ok": False, "message": "Nome scheda mancante."}, status=400)
                return
            entry = manager.update_adapter_config(name, body)
            _json_response(self, {"ok": True, "adapter": entry})
            return

        if path == "/api/router/select":
            router_key = str(body.get("router_key") or "").strip()
            adapter_name = str(body.get("adapter") or "").strip()
            if not router_key or not adapter_name:
                _json_response(self, {"ok": False, "message": "Parametri mancanti."}, status=400)
                return
            res = manager.select_router_adapter(router_key, adapter_name)
            _json_response(self, res)
            return

        if path == "/api/capture":
            proc_name = str(body.get("process_name") or "").strip() or None
            res = manager.capture_bypassing_connections(proc_name)
            _json_response(self, res)
            return

        if path == "/api/public-ip/check":
            res = manager.refresh_public_ips_async(force=True)
            _json_response(self, res)
            return

        if path == "/api/policy/fix":
            res = manager.apply_windows_policy_fix()
            _json_response(self, res)
            return

        if path == "/api/speedtest/start":
            streams = int(body.get("streams", 12) or 12)
            duration = float(body.get("duration", 8.0) or 8.0)
            res = speedtester.start(streams=streams, duration_sec=duration)
            _json_response(self, res)
            return

        if path == "/api/speedtest/cancel":
            res = speedtester.cancel()
            _json_response(self, res)
            return

        if path == "/api/update/check":
            res = updater.check_async()
            _json_response(self, res)
            return

        if path == "/api/update/install":
            res = updater.install_update()
            _json_response(self, res)
            return

        if path == "/api/drivers/check":
            res = driver_manager.check_async()
            _json_response(self, res)
            return

        if path == "/api/drivers/install":
            target = str(body.get("target") or "").strip()
            res = driver_manager.install_driver(target)
            _json_response(self, res)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def _handle_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        try:
            while True:
                snap = manager.get_snapshot()
                snap["speedtest"] = speedtester.get_state()
                snap["update"] = updater.get_state()
                snap["drivers"] = driver_manager.get_state()
                payload = f"data: {json.dumps(snap, ensure_ascii=False)}\n\n".encode("utf-8")
                self.wfile.write(payload)
                self.wfile.flush()
                time.sleep(1.0)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return


def open_app_window(url: str) -> None:
    """Open the GUI in a sleek standalone Chromium/Edge app window if available."""
    candidates = [
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe"),
    ]
    for exe in candidates:
        if exe and os.path.isfile(exe):
            try:
                subprocess.Popen(
                    [exe, f"--app={url}", "--window-size=1280,840"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except Exception:
                pass
    webbrowser.open(url)


def create_server(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    global manager, speedtester, updater, driver_manager
    manager = NetworkManager()
    speedtester = MultiConnectionSpeedtest()
    updater = AppUpdater(on_before_replace=manager.shutdown)
    auto_drv = bool(manager.get_config().get("auto_check_usb_drivers", True))
    driver_manager = UsbDriverManager(auto_check=auto_drv)
    return ThreadingHTTPServer((host, port), AppHandler)


def main() -> None:
    # Under pythonw.exe on Windows, stdout/stderr are None; redirect safely so print/flush never crash
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    parser = argparse.ArgumentParser(description="NetMerge Studio — GUI Unificata Aggregazione Rete")
    parser.add_argument("--host", default="127.0.0.1", help="Indirizzo di ascolto (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Porta HTTP locale (default 8765)")
    parser.add_argument("--open", action="store_true", help="Apri automaticamente la finestra dell'app")
    args = parser.parse_args()

    server = create_server(args.host, args.port)
    url = f"http://{args.host}:{args.port}"
    print(f"NetMerge Studio v{APP_VERSION} attivo su {url}")
    sys.stdout.flush()

    def _shutdown_handler(signum: int, frame: Any) -> None:
        print("\nArresto NetMerge Studio...")
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _shutdown_handler)
    signal.signal(signal.SIGTERM, _shutdown_handler)

    if args.open:
        threading.Timer(0.6, lambda: open_app_window(url)).start()

    try:
        server.serve_forever()
    finally:
        manager.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
