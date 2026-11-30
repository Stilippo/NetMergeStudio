"""
Standalone Windows Desktop Entry Point for NetMerge Studio (.exe).
Runs the local HTTP/SSE backend, opens a dedicated Edge/Chrome app window,
and provides a native Windows System Tray icon with clean shutdown (zero extra deps).
"""

import ctypes
import ctypes.wintypes as wt
import os
import sys
import threading
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import server as srv
from version import APP_NAME, APP_VERSION, get_bundle_dir

PORT = 8765
URL = f"http://127.0.0.1:{PORT}"

# Win32 constants for native System Tray
WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040

TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
MF_STRING = 0x0000
MF_SEPARATOR = 0x0800

ID_OPEN = 1001
ID_UPDATE = 1002
ID_EXIT = 1003

ERROR_ALREADY_EXISTS = 183


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
    ]


WNDPROCTYPE = ctypes.WINFUNCTYPE(ctypes.c_longlong, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROCTYPE),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HANDLE),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


def _load_tray_icon() -> int:
    user32 = ctypes.windll.user32
    ico_candidates = [
        get_bundle_dir() / "app.ico",
        get_bundle_dir() / "build" / "app.ico",
    ]
    for p in ico_candidates:
        if p.is_file():
            h = user32.LoadImageW(None, str(p), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
            if h:
                return h
    # Fallback default application icon
    return user32.LoadIconW(None, 32512)


def run_tray_loop(http_server) -> None:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    shell32 = ctypes.windll.shell32

    user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_longlong

    nid_ref = [None]

    def shutdown_app(hwnd: int) -> None:
        if nid_ref[0] is not None:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid_ref[0]))
            nid_ref[0] = None
        try:
            srv.manager.shutdown()
        except Exception:
            pass
        try:
            threading.Thread(target=http_server.shutdown, daemon=True).start()
        except Exception:
            pass
        user32.PostQuitMessage(0)

    def show_context_menu(hwnd: int) -> None:
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, MF_STRING, ID_OPEN, f"Apri {APP_NAME}")
        user32.AppendMenuW(menu, MF_STRING, ID_UPDATE, "Controlla Aggiornamenti")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, ID_EXIT, "Ferma Aggregazione e Esci")

        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        user32.TrackPopupMenu(menu, TPM_LEFTALIGN | TPM_BOTTOMALIGN, pt.x, pt.y, 0, hwnd, None)
        user32.PostMessageW(hwnd, 0, 0, 0)
        user32.DestroyMenu(menu)

    def wnd_proc(hwnd, msg, wparam, lparam):
        if msg == WM_TRAYICON:
            if lparam == WM_LBUTTONDBLCLK:
                srv.open_app_window(URL)
                return 0
            if lparam == WM_RBUTTONUP:
                show_context_menu(hwnd)
                return 0
        elif msg == WM_COMMAND:
            cmd_id = wparam & 0xFFFF
            if cmd_id == ID_OPEN:
                srv.open_app_window(URL)
            elif cmd_id == ID_UPDATE:
                srv.updater.check_async()
                srv.open_app_window(URL)
            elif cmd_id == ID_EXIT:
                shutdown_app(hwnd)
            return 0
        elif msg == WM_DESTROY:
            shutdown_app(hwnd)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    hinst = kernel32.GetModuleHandleW(None)
    cls_name = "NetMergeStudioTrayWindow"
    wc = WNDCLASSW()
    wc.lpfnWndProc = WNDPROCTYPE(wnd_proc)
    wc.hInstance = hinst
    wc.lpszClassName = cls_name
    user32.RegisterClassW(ctypes.byref(wc))

    hwnd = user32.CreateWindowExW(0, cls_name, APP_NAME, 0, 0, 0, 0, 0, None, None, hinst, None)

    nid = NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
    nid.hWnd = hwnd
    nid.uID = 1
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    nid.uCallbackMessage = WM_TRAYICON
    nid.hIcon = _load_tray_icon()
    nid.szTip = f"{APP_NAME} v{APP_VERSION}"
    nid_ref[0] = nid
    shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    # Ensure auto-updater cleanly removes tray icon and stops net-merge before replacing .exe
    def _before_update_replace() -> None:
        if nid_ref[0] is not None:
            try:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid_ref[0]))
                nid_ref[0] = None
            except Exception:
                pass
        try:
            srv.manager.shutdown()
        except Exception:
            pass

    srv.updater._on_before_replace = _before_update_replace

    msg = wt.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


def main() -> None:
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    # Single-instance mutex: if already running, just reopen the GUI window
    kernel32 = ctypes.windll.kernel32
    mutex = kernel32.CreateMutexW(None, True, "Local\\NetMergeStudio_SingleInstance_8765")
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        srv.open_app_window(URL)
        return

    http_server = srv.create_server("127.0.0.1", PORT)
    server_thread = threading.Thread(target=http_server.serve_forever, daemon=True)
    server_thread.start()

    # Open dedicated app window immediately
    threading.Timer(0.35, lambda: srv.open_app_window(URL)).start()

    try:
        run_tray_loop(http_server)
    finally:
        try:
            srv.manager.shutdown()
        except Exception:
            pass
        try:
            http_server.server_close()
        except Exception:
            pass
        if mutex:
            kernel32.ReleaseMutex(mutex)
            kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    main()
