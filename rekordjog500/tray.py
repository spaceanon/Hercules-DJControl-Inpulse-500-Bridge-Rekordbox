"""A small icon next to the clock (notification area) with a menu: ctypes only, no new dependency.

The icon lives in a thread of its own with its own hidden window and message loop; a click or a menu choice only puts
a command word into `on_command` (thread-safe, e.g. `queue.put`). Commands: "open", "start", "stop", "quit".
"""

import ctypes as C
import threading
from ctypes import wintypes as W

from .pfade import APP_NAME, FROZEN

WM_USER = 0x0400
WM_TRAY = WM_USER + 1
WM_APP_STOP = WM_USER + 2
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_LBUTTONUP = 0x0202
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
MF_STRING, MF_SEPARATOR = 0, 0x800
TPM_RIGHTBUTTON, TPM_RETURNCMD = 2, 0x100
IDI_APPLICATION = 32512
COMMANDS = {1: "open", 2: "start", 3: "stop", 4: "quit"}
LRESULT = C.c_ssize_t
WNDPROC = C.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class NOTIFYICONDATA(C.Structure):
    _fields_ = [("cbSize", W.DWORD), ("hWnd", W.HWND), ("uID", W.UINT), ("uFlags", W.UINT),
                ("uCallbackMessage", W.UINT), ("hIcon", W.HICON), ("szTip", W.WCHAR * 128),
                ("dwState", W.DWORD), ("dwStateMask", W.DWORD), ("szInfo", W.WCHAR * 256),
                ("uVersion", W.UINT), ("szInfoTitle", W.WCHAR * 64), ("dwInfoFlags", W.DWORD),
                ("guidItem", C.c_byte * 16), ("hBalloonIcon", W.HICON)]


class WNDCLASS(C.Structure):
    _fields_ = [("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", C.c_int), ("cbWndExtra", C.c_int),
                ("hInstance", W.HINSTANCE), ("hIcon", W.HICON), ("hCursor", W.HANDLE), ("hbrBackground", W.HBRUSH),
                ("lpszMenuName", W.LPCWSTR), ("lpszClassName", W.LPCWSTR)]


class Tray:
    def __init__(self, on_command, labels, tip=APP_NAME):
        self.on_command = on_command
        self.labels = dict(labels)       # {"open": text, "start": ..., "stop": ..., "quit": ...}
        self.tip = tip
        self.hwnd = None
        self.ready = threading.Event()
        self.error = None
        self.thread = None
        self.taskbar_created = 0

    def start(self, timeout=5.):
        self.thread = threading.Thread(target=self.run, name="symbol", daemon=True)
        self.thread.start()
        self.ready.wait(timeout)
        return self.error is None and self.hwnd is not None

    def stop(self):
        if self.hwnd:
            user32 = C.WinDLL("user32")
            user32.PostMessageW.argtypes = (W.HWND, W.UINT, W.WPARAM, W.LPARAM)
            user32.PostMessageW(self.hwnd, WM_APP_STOP, 0, 0)
        if self.thread is not None:
            self.thread.join(timeout=3)

    # ---- inside the thread -------------------------------------------------------------------
    def notify(self, message):
        data = NOTIFYICONDATA()
        data.cbSize = C.sizeof(NOTIFYICONDATA)
        data.hWnd, data.uID = self.hwnd, 1
        data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        data.uCallbackMessage = WM_TRAY
        data.hIcon = self.icon
        data.szTip = self.tip[:127]
        return bool(self.shell32.Shell_NotifyIconW(message, C.byref(data)))

    def menu(self):
        user32 = self.user32
        popup = user32.CreatePopupMenu()
        for number, name in COMMANDS.items():
            if name == "quit":
                user32.AppendMenuW(popup, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(popup, MF_STRING, number, self.labels.get(name, name))
        point = W.POINT()
        user32.GetCursorPos(C.byref(point))
        user32.SetForegroundWindow(self.hwnd)          # otherwise the menu does not close on a click elsewhere
        choice = user32.TrackPopupMenu(popup, TPM_RIGHTBUTTON | TPM_RETURNCMD, point.x, point.y, 0, self.hwnd, None)
        user32.DestroyMenu(popup)
        if choice in COMMANDS:
            self.on_command(COMMANDS[choice])

    def procedure(self, hwnd, message, wparam, lparam):
        try:
            if message == WM_TRAY:
                if lparam == WM_RBUTTONUP:
                    self.menu()
                elif lparam in (WM_LBUTTONDBLCLK, WM_LBUTTONUP):
                    self.on_command("open")
                return 0
            if message == WM_COMMAND and wparam in COMMANDS:     # (also used by the tests)
                self.on_command(COMMANDS[wparam])
                return 0
            if message == self.taskbar_created and self.taskbar_created:
                self.notify(NIM_ADD)                             # Explorer restarted: put the icon back
                return 0
            if message == WM_APP_STOP:
                self.notify(NIM_DELETE)
                self.user32.DestroyWindow(hwnd)
                return 0
            if message == WM_DESTROY:
                self.user32.PostQuitMessage(0)
                return 0
        except Exception:                                        # a callback must never kill the loop
            return 0
        return self.user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def run(self):
        try:
            self.user32 = user32 = C.WinDLL("user32", use_last_error=True)
            self.shell32 = shell32 = C.WinDLL("shell32", use_last_error=True)
            kernel32 = C.WinDLL("kernel32")
            kernel32.GetModuleHandleW.restype = W.HMODULE
            user32.DefWindowProcW.argtypes = (W.HWND, W.UINT, W.WPARAM, W.LPARAM)
            user32.DefWindowProcW.restype = LRESULT
            user32.CreateWindowExW.restype = W.HWND
            user32.CreateWindowExW.argtypes = (W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int, C.c_int,
                                               C.c_int, W.HWND, W.HMENU, W.HINSTANCE, C.c_void_p)
            user32.RegisterClassW.argtypes = (C.POINTER(WNDCLASS),)
            user32.LoadIconW.restype = W.HICON
            user32.LoadIconW.argtypes = (W.HINSTANCE, C.c_void_p)
            user32.CreatePopupMenu.restype = W.HMENU
            user32.AppendMenuW.argtypes = (W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR)
            user32.TrackPopupMenu.argtypes = (W.HMENU, W.UINT, C.c_int, C.c_int, C.c_int, W.HWND, C.c_void_p)
            user32.DestroyMenu.argtypes = (W.HMENU,)
            user32.SetForegroundWindow.argtypes = (W.HWND,)
            user32.DestroyWindow.argtypes = (W.HWND,)
            user32.GetMessageW.argtypes = (C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT)
            user32.DispatchMessageW.argtypes = (C.POINTER(W.MSG),)
            shell32.Shell_NotifyIconW.argtypes = (W.DWORD, C.POINTER(NOTIFYICONDATA))
            self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
            self.callback = WNDPROC(self.procedure)               # kept: the loop uses it as long as it runs
            instance = kernel32.GetModuleHandleW(None)
            window_class = WNDCLASS()
            window_class.lpfnWndProc = self.callback
            window_class.hInstance = instance
            window_class.lpszClassName = f"RekordJogSymbol{id(self)}"
            if not user32.RegisterClassW(C.byref(window_class)):
                raise C.WinError(C.get_last_error())
            # the .exe carries its own icon (number 1), Python has none for this program
            self.icon = (user32.LoadIconW(kernel32.GetModuleHandleW(None), C.c_void_p(1)) if FROZEN else None) or \
                user32.LoadIconW(None, C.c_void_p(IDI_APPLICATION))
            self.hwnd = user32.CreateWindowExW(0, window_class.lpszClassName, APP_NAME, 0, 0, 0, 0, 0,
                                               None, None, instance, None)
            if not self.hwnd:
                raise C.WinError(C.get_last_error())
            if not self.notify(NIM_ADD):
                raise OSError("Shell_NotifyIcon")
        except Exception as error:
            self.error = error
            self.hwnd = None
            self.ready.set()
            return
        self.ready.set()
        message = W.MSG()
        while user32.GetMessageW(C.byref(message), None, 0, 0) > 0:
            user32.TranslateMessage(C.byref(message))
            user32.DispatchMessageW(C.byref(message))
        self.hwnd = None
