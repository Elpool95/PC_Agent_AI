# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Icona nativa nella System Tray di Windows (Shell_NotifyIconW) senza dipendenze esterne."""

import ctypes
from ctypes import wintypes
import os
import sys
import threading

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_SHOW_EXISTING = WM_USER + 21
TRAY_WINDOW_TITLE = "PCAgentAITray_IPC_Window"
MSGFLT_ALLOW = 1
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_RIGHTALIGN = 0x0008
TPM_BOTTOMALIGN = 0x0020
TPM_RETURNCMD = 0x0100

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
IDI_APPLICATION = 32512

CMD_SHOW = 1001
CMD_GAMING = 1002
CMD_BALANCE = 1003
CMD_EXIT = 1004


if sys.platform == "win32":
    WNDPROC = ctypes.WINFUNCTYPE(
        ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )

    class _WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    class _NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
        ]


class WindowsTrayIcon:
    """Gestisce l'icona di PC Agent AI nella System Tray di Windows con menu rapido."""

    def __init__(
        self,
        tooltip: str = "PC Agent AI — Windows Monitor & Optimizer",
        icon_path: str | None = None,
        on_show=None,
        on_gaming=None,
        on_balance=None,
        on_exit=None,
    ):
        self.tooltip = tooltip[:127]
        self.icon_path = icon_path
        self.on_show = on_show
        self.on_gaming = on_gaming
        self.on_balance = on_balance
        self.on_exit = on_exit
        self._hwnd = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._running = False
        self._wndproc_ref = None
        self._class_name = f"PCAgentAITray_{id(self)}"

    @property
    def active(self) -> bool:
        return self._running and self._hwnd is not None

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        if self._thread is not None and self._thread.is_alive():
            return self.active
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)
        return self.active

    def stop(self) -> None:
        if sys.platform != "win32":
            return
        hwnd = self._hwnd
        self._running = False
        if hwnd:
            try:
                user32 = ctypes.windll.user32
                shell32 = ctypes.windll.shell32
                nid = _NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
                nid.hWnd = hwnd
                nid.uID = 1
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        self._hwnd = None

    def _dispatch_command(self, cmd_id: int) -> None:
        if cmd_id == CMD_SHOW and self.on_show:
            self.on_show()
        elif cmd_id == CMD_GAMING and self.on_gaming:
            self.on_gaming()
        elif cmd_id == CMD_BALANCE and self.on_balance:
            self.on_balance()
        elif cmd_id == CMD_EXIT and self.on_exit:
            self.on_exit()

    def _show_context_menu(self, hwnd) -> None:
        user32 = ctypes.windll.user32
        hmenu = user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            user32.AppendMenuW(hmenu, MF_STRING, CMD_SHOW, "Mostra PC Agent AI")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, CMD_GAMING, "Gaming Mode")
            user32.AppendMenuW(hmenu, MF_STRING, CMD_BALANCE, "Balance Mode")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, CMD_EXIT, "Esci")

            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            cmd = user32.TrackPopupMenu(
                hmenu,
                TPM_RIGHTALIGN | TPM_BOTTOMALIGN | TPM_RETURNCMD,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            if cmd:
                self._dispatch_command(int(cmd))
        finally:
            user32.DestroyMenu(hmenu)

    def _run_loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        shell32 = ctypes.windll.shell32

        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = (
            ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long
        )

        def _wndproc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAYICON:
                if lparam in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._dispatch_command(CMD_SHOW)
                elif lparam == WM_RBUTTONUP:
                    self._show_context_menu(hwnd)
                return 0
            if msg == WM_SHOW_EXISTING:
                self._dispatch_command(CMD_SHOW)
                return 0
            if msg == WM_COMMAND:
                self._dispatch_command(int(wparam) & 0xFFFF)
                return 0
            if msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(_wndproc)
        hinst = kernel32.GetModuleHandleW(None)
        wc = _WNDCLASSW()
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = self._class_name
        user32.RegisterClassW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(
            0, self._class_name, TRAY_WINDOW_TITLE, 0,
            0, 0, 0, 0, None, None, hinst, None,
        )
        if not hwnd:
            self._ready.set()
            return
        try:
            user32.ChangeWindowMessageFilterEx(hwnd, WM_SHOW_EXISTING, MSGFLT_ALLOW, None)
        except Exception:
            pass

        self._hwnd = hwnd
        hicon = None
        if self.icon_path and os.path.isfile(self.icon_path):
            hicon = user32.LoadImageW(None, self.icon_path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        if not hicon:
            hicon = user32.LoadIconW(None, IDI_APPLICATION)

        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = hicon
        nid.szTip = self.tooltip

        if shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            self._running = True
        self._ready.set()

        msg = wintypes.MSG()
        while self._running and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        try:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        except Exception:
            pass
        self._running = False
        self._hwnd = None
