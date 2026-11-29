import http.client
import socket
import ssl
import threading
import time
from typing import Any, Dict, Optional


class IPv4HTTPSConnection(http.client.HTTPSConnection):
    """
    HTTPSConnection that forces IPv4 (AF_INET) so traffic is always routed
    through net-merge's balanced IPv4 tunnel instead of leaking over a single
    adapter's native IPv6 route when a phone hotspot is IPv4-only.
    """

    def connect(self) -> None:
        infos = socket.getaddrinfo(self.host, self.port, socket.AF_INET, socket.SOCK_STREAM)
        last_err: Optional[Exception] = None
        for family, socktype, proto, _, sockaddr in infos:
            sock = None
            try:
                sock = socket.socket(family, socktype, proto)
                if self.timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                    sock.settimeout(self.timeout)
                sock.connect(sockaddr)
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
                return
            except Exception as exc:
                last_err = exc
                if sock:
                    try:
                        sock.close()
                    except Exception:
                        pass
        if last_err:
            raise last_err
        raise OSError(f"Impossibile risolvere IPv4 per {self.host}")


class MultiConnectionSpeedtest:
    """
    Runs a parallel multi-stream IPv4 Download & Upload speed test so that
    net-merge distributes TCP connections across all active networks
    (home Wi-Fi/Ethernet + tethered phones).
    """

    HOST = "speed.cloudflare.com"
    PORT = 443

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = False
        self._cancel_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._state: Dict[str, Any] = {
            "running": False,
            "phase": "idle",  # idle | ping | download | upload | done | error
            "progress": 0,
            "streams": 12,
            "ping_ms": None,
            "download_mbps": 0.0,
            "download_peak_mbps": 0.0,
            "upload_mbps": 0.0,
            "upload_peak_mbps": 0.0,
            "bytes_downloaded": 0,
            "bytes_uploaded": 0,
            "error": "",
            "started_at": None,
            "finished_at": None,
        }

    def get_state(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def start(self, streams: int = 12, duration_sec: float = 8.0) -> Dict[str, Any]:
        with self._lock:
            if self._running:
                return {"ok": False, "message": "Speedtest già in esecuzione."}
            streams = max(2, min(32, int(streams)))
            duration_sec = max(3.0, min(20.0, float(duration_sec)))
            self._running = True
            self._cancel_event.clear()
            self._state = {
                "running": True,
                "phase": "ping",
                "progress": 5,
                "streams": streams,
                "ping_ms": None,
                "download_mbps": 0.0,
                "download_peak_mbps": 0.0,
                "upload_mbps": 0.0,
                "upload_peak_mbps": 0.0,
                "bytes_downloaded": 0,
                "bytes_uploaded": 0,
                "error": "",
                "started_at": time.time(),
                "finished_at": None,
            }

        self._thread = threading.Thread(
            target=self._run_test,
            args=(streams, duration_sec),
            daemon=True,
        )
        self._thread.start()
        return {"ok": True, "message": f"Speedtest IPv4 avviato con {streams} connessioni parallele."}

    def cancel(self) -> Dict[str, Any]:
        self._cancel_event.set()
        return {"ok": True, "message": "Annullamento speedtest richiesto."}

    def _measure_ping(self) -> Optional[float]:
        samples = []
        ctx = ssl.create_default_context()
        for _ in range(3):
            if self._cancel_event.is_set():
                return None
            t0 = time.perf_counter()
            try:
                conn = IPv4HTTPSConnection(self.HOST, self.PORT, timeout=4, context=ctx)
                conn.request("GET", "/__down?bytes=0", headers={"User-Agent": "NetMergeStudio/1.0"})
                resp = conn.getresponse()
                resp.read()
                conn.close()
                samples.append((time.perf_counter() - t0) * 1000.0)
            except Exception:
                pass
        if not samples:
            return None
        return round(min(samples), 1)

    def _run_download(self, streams: int, duration_sec: float) -> bool:
        total_bytes = 0
        bytes_lock = threading.Lock()
        stop_at = time.perf_counter() + duration_sec
        ctx = ssl.create_default_context()
        errors = []

        def worker() -> None:
            nonlocal total_bytes
            while not self._cancel_event.is_set() and time.perf_counter() < stop_at:
                conn = None
                try:
                    conn = IPv4HTTPSConnection(self.HOST, self.PORT, timeout=6, context=ctx)
                    conn.request(
                        "GET",
                        "/__down?bytes=25000000",
                        headers={"User-Agent": "NetMergeStudio/1.0", "Cache-Control": "no-cache"},
                    )
                    resp = conn.getresponse()
                    while not self._cancel_event.is_set() and time.perf_counter() < stop_at:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        with bytes_lock:
                            total_bytes += len(chunk)
                except Exception as exc:
                    errors.append(str(exc))
                    time.sleep(0.15)
                finally:
                    if conn:
                        try:
                            conn.close()
                        except Exception:
                            pass

        threads = [threading.Thread(target=worker, daemon=True) for _ in range(streams)]
        t_start = time.perf_counter()
        for t in threads:
            t.start()

        prev_bytes = 0
        prev_t = t_start
        peak = 0.0

        while not self._cancel_event.is_set() and time.perf_counter() < stop_at:
            time.sleep(0.35)
            now = time.perf_counter()
            with bytes_lock:
                cur_bytes = total_bytes
            dt = max(now - prev_t, 0.1)
            inst_mbps = ((cur_bytes - prev_bytes) * 8.0) / (dt * 1_000_000.0)
            elapsed = max(now - t_start, 0.1)
            avg_mbps = (cur_bytes * 8.0) / (elapsed * 1_000_000.0)
            if inst_mbps > peak:
                peak = inst_mbps
            prev_bytes = cur_bytes
            prev_t = now
            pct = 10 + int(min(1.0, elapsed / duration_sec) * 42)
            with self._lock:
                self._state["download_mbps"] = round(avg_mbps, 2)
                self._state["download_peak_mbps"] = round(peak, 2)
                self._state["bytes_downloaded"] = cur_bytes
                self._state["progress"] = pct

        for t in threads:
            t.join(timeout=2.0)

        elapsed = max(time.perf_counter() - t_start, 0.1)
        with bytes_lock:
            final_bytes = total_bytes
        final_mbps = (final_bytes * 8.0) / (elapsed * 1_000_000.0)
        with self._lock:
            self._state["download_mbps"] = round(final_mbps, 2)
            self._state["download_peak_mbps"] = round(max(peak, final_mbps), 2)
            self._state["bytes_downloaded"] = final_bytes

        if final_bytes == 0 and errors:
            with self._lock:
                self._state["error"] = f"Errore download: {errors[0]}"
            return False
        return True

    def _run_upload(self, streams: int, duration_sec: float) -> bool:
        total_bytes = 0
        bytes_lock = threading.Lock()
        stop_at = time.perf_counter() + duration_sec
        ctx = ssl.create_default_context()
        payload = b"\x55" * (1024 * 1024)  # 1 MB chunks per POST
        upload_streams = max(2, min(streams, 10))
        errors = []

        def worker() -> None:
            nonlocal total_bytes
            while not self._cancel_event.is_set() and time.perf_counter() < stop_at:
                conn = None
                try:
                    conn = IPv4HTTPSConnection(self.HOST, self.PORT, timeout=8, context=ctx)
                    conn.request(
                        "POST",
                        "/__up",
                        body=payload,
                        headers={
                            "User-Agent": "NetMergeStudio/1.0",
                            "Content-Type": "application/octet-stream",
                            "Content-Length": str(len(payload)),
                        },
                    )
                    resp = conn.getresponse()
                    resp.read()
                    with bytes_lock:
                        total_bytes += len(payload)
                except Exception as exc:
                    errors.append(str(exc))
                    time.sleep(0.15)
                finally:
                    if conn:
                        try:
                            conn.close()
                        except Exception:
                            pass

        threads = [threading.Thread(target=worker, daemon=True) for _ in range(upload_streams)]
        t_start = time.perf_counter()
        for t in threads:
            t.start()

        prev_bytes = 0
        prev_t = t_start
        peak = 0.0

        while not self._cancel_event.is_set() and time.perf_counter() < stop_at:
            time.sleep(0.35)
            now = time.perf_counter()
            with bytes_lock:
                cur_bytes = total_bytes
            dt = max(now - prev_t, 0.1)
            inst_mbps = ((cur_bytes - prev_bytes) * 8.0) / (dt * 1_000_000.0)
            elapsed = max(now - t_start, 0.1)
            avg_mbps = (cur_bytes * 8.0) / (elapsed * 1_000_000.0)
            if inst_mbps > peak:
                peak = inst_mbps
            prev_bytes = cur_bytes
            prev_t = now
            pct = 55 + int(min(1.0, elapsed / duration_sec) * 42)
            with self._lock:
                self._state["upload_mbps"] = round(avg_mbps, 2)
                self._state["upload_peak_mbps"] = round(peak, 2)
                self._state["bytes_uploaded"] = cur_bytes
                self._state["progress"] = pct

        for t in threads:
            t.join(timeout=2.0)

        elapsed = max(time.perf_counter() - t_start, 0.1)
        with bytes_lock:
            final_bytes = total_bytes
        final_mbps = (final_bytes * 8.0) / (elapsed * 1_000_000.0)
        with self._lock:
            self._state["upload_mbps"] = round(final_mbps, 2)
            self._state["upload_peak_mbps"] = round(max(peak, final_mbps), 2)
            self._state["bytes_uploaded"] = final_bytes

        if final_bytes == 0 and errors:
            with self._lock:
                self._state["error"] = f"Errore upload: {errors[0]}"
            return False
        return True

    def _run_test(self, streams: int, duration_sec: float) -> None:
        try:
            ping = self._measure_ping()
            with self._lock:
                self._state["ping_ms"] = ping
                self._state["phase"] = "download"
                self._state["progress"] = 10

            if self._cancel_event.is_set():
                raise RuntimeError("Test annullato dall'utente.")

            ok_dl = self._run_download(streams, duration_sec)
            if not ok_dl:
                with self._lock:
                    self._state["phase"] = "error"
                    self._state["running"] = False
                    self._state["finished_at"] = time.time()
                return

            if self._cancel_event.is_set():
                raise RuntimeError("Test annullato dall'utente.")

            with self._lock:
                self._state["phase"] = "upload"
                self._state["progress"] = 55

            ok_ul = self._run_upload(streams, duration_sec)
            with self._lock:
                self._state["phase"] = "done" if ok_ul else "error"
                self._state["progress"] = 100
                self._state["running"] = False
                self._state["finished_at"] = time.time()
        except Exception as exc:
            with self._lock:
                self._state["phase"] = "error"
                self._state["error"] = str(exc)
                self._state["running"] = False
                self._state["finished_at"] = time.time()
        finally:
            with self._lock:
                self._running = False
