"""Foreground Rekordbox client-area snapshots using Windows GDI."""

import ctypes as C
import struct
from ctypes import wintypes as W
from pathlib import PureWindowsPath
from time import perf_counter


def _bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments
    return function


class RekordboxCapture:
    def __init__(self):
        user = C.WinDLL("user32", use_last_error=True)
        kernel = C.WinDLL("kernel32", use_last_error=True)
        gdi = C.WinDLL("gdi32", use_last_error=True)
        self.dpi_context = _bind(user, "SetThreadDpiAwarenessContext", W.HANDLE, W.HANDLE)
        self.foreground = _bind(user, "GetForegroundWindow", W.HWND)
        self.window_pid = _bind(user, "GetWindowThreadProcessId", W.DWORD, W.HWND, C.POINTER(W.DWORD))
        self.client_rect = _bind(user, "GetClientRect", W.BOOL, W.HWND, C.POINTER(W.RECT))
        self.to_screen = _bind(user, "ClientToScreen", W.BOOL, W.HWND, C.POINTER(W.POINT))
        self.to_client = _bind(user, "ScreenToClient", W.BOOL, W.HWND, C.POINTER(W.POINT))
        self.window_at = _bind(user, "WindowFromPoint", W.HWND, W.POINT)
        self.ancestor = _bind(user, "GetAncestor", W.HWND, W.HWND, W.UINT)
        self.post = _bind(user, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
        self.metrics = _bind(user, "GetSystemMetrics", C.c_int, C.c_int)
        self.dc = _bind(user, "GetDC", W.HDC, W.HWND)
        self.release_dc = _bind(user, "ReleaseDC", C.c_int, W.HWND, W.HDC)
        self.open_process = _bind(kernel, "OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
        self.image_name = _bind(kernel, "QueryFullProcessImageNameW", W.BOOL, W.HANDLE, W.DWORD,
                                W.LPWSTR, C.POINTER(W.DWORD))
        self.close_handle = _bind(kernel, "CloseHandle", W.BOOL, W.HANDLE)
        self.compatible_dc = _bind(gdi, "CreateCompatibleDC", W.HDC, W.HDC)
        self.delete_dc = _bind(gdi, "DeleteDC", W.BOOL, W.HDC)
        self.create_bitmap = _bind(gdi, "CreateDIBSection", W.HBITMAP, W.HDC, W.LPCVOID, W.UINT,
                                   C.POINTER(C.c_void_p), W.HANDLE, W.DWORD)
        self.select = _bind(gdi, "SelectObject", W.HANDLE, W.HDC, W.HANDLE)
        self.delete_bitmap = _bind(gdi, "DeleteObject", W.BOOL, W.HANDLE)
        self.flush = _bind(gdi, "GdiFlush", W.BOOL)
        self.copy = _bind(gdi, "BitBlt", W.BOOL, W.HDC, C.c_int, C.c_int, C.c_int, C.c_int,
                          W.HDC, C.c_int, C.c_int, W.DWORD)

    def is_rekordbox(self, window):
        pid = W.DWORD()
        self.window_pid(window, C.byref(pid))
        process = self.open_process(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
        if not process:
            return False
        try:
            name = C.create_unicode_buffer(32768)
            size = W.DWORD(len(name))
            return (self.image_name(process, 0, name, C.byref(size))
                    and PureWindowsPath(name.value).name.casefold() == "rekordbox.exe")
        finally:
            self.close_handle(process)

    def capture(self, region=None, *, client_size=None):
        """Return (width, height, BGRA pixels, start time, end time)."""
        previous = self.dpi_context(W.HANDLE(-4))  # Per-monitor DPI aware v2
        if not previous:
            raise C.WinError(C.get_last_error())
        try:
            window = self.foreground()
            if not window or not self.is_rekordbox(window):
                raise OSError("No Rekordbox window in the foreground of this Windows desktop.")
            geometry = self.geometry(window)
            left, top, width, height = geometry
            if client_size is not None and (width, height) != tuple(client_size):
                raise ValueError(f"Rekordbox window size {(width, height)} differs from the profile.")
            x, y, crop_width, crop_height = region or (0, 0, width, height)
            if min(x, y) < 0 or min(crop_width, crop_height) <= 0 or x + crop_width > width or y + crop_height > height:
                raise ValueError("The image area lies outside Rekordbox.")
            origin_x, origin_y = left + x, top + y
            screen_x, screen_y, screen_width, screen_height = (self.metrics(index) for index in (76, 77, 78, 79))
            if (origin_x < screen_x or origin_y < screen_y or origin_x + crop_width > screen_x + screen_width
                    or origin_y + crop_height > screen_y + screen_height):
                raise OSError("The measurement area must lie completely on the screen.")
            started = perf_counter()
            pixels = self.read_pixels(origin_x, origin_y, crop_width, crop_height)
            ended = perf_counter()
            if self.foreground() != window or self.geometry(window) != geometry:
                raise OSError("The Rekordbox window changed during the capture.")
            return crop_width, crop_height, pixels, started, ended
        finally:
            self.dpi_context(previous)

    def geometry(self, window):
        rect, origin = W.RECT(), W.POINT()
        if not self.client_rect(window, C.byref(rect)) or not self.to_screen(window, C.byref(origin)):
            raise C.WinError(C.get_last_error())
        return origin.x, origin.y, rect.right, rect.bottom

    def click(self, window, point, client_size):
        """Post a click to the validated Rekordbox client without moving the system cursor."""
        previous = self.dpi_context(W.HANDLE(-4))
        if not previous:
            raise C.WinError(C.get_last_error())
        try:
            if not window or window != self.foreground() or not self.is_rekordbox(window):
                raise OSError("Rekordbox left the foreground.")
            if self.geometry(window)[2:] != tuple(client_size):
                raise OSError("The Rekordbox window size changed.")
            position = W.POINT(*point)
            if not self.to_screen(window, C.byref(position)):
                raise C.WinError(C.get_last_error())
            target = self.window_at(position)
            if not target or self.ancestor(target, 2) != window or window != self.foreground():
                raise OSError("The Rekordbox target is covered.")
            if not self.to_client(target, C.byref(position)):
                raise C.WinError(C.get_last_error())
            coordinates = (position.y & 0xFFFF) << 16 | (position.x & 0xFFFF)
            if not self.post(target, 0x0201, 1, coordinates):
                raise C.WinError(C.get_last_error())
            if not self.post(target, 0x0202, 0, coordinates):
                raise C.WinError(C.get_last_error())
        finally:
            self.dpi_context(previous)

    def read_pixels(self, x, y, width, height):
        screen = self.dc(None)
        if not screen:
            raise C.WinError(C.get_last_error())
        memory = bitmap = old = None
        try:
            memory = self.compatible_dc(screen)
            if not memory:
                raise C.WinError(C.get_last_error())
            pixels = C.c_void_p()
            header = C.create_string_buffer(bitmap_header(width, height))
            bitmap = self.create_bitmap(screen, header, 0, C.byref(pixels), None, 0)
            if not bitmap:
                raise C.WinError(C.get_last_error())
            old = self.select(memory, bitmap)
            if not old or not self.copy(memory, 0, 0, width, height, screen, x, y, 0x00CC0020) or not self.flush():
                raise C.WinError(C.get_last_error())
            return C.string_at(pixels, width * height * 4)
        finally:
            if old:
                self.select(memory, old)
            if bitmap:
                self.delete_bitmap(bitmap)
            if memory:
                self.delete_dc(memory)
            self.release_dc(None, screen)


def bitmap_header(width, height):
    return struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, width * height * 4, 0, 0, 0, 0)


def write_bitmap(path, width, height, pixels):
    header = struct.pack("<2sIHHI", b"BM", 54 + len(pixels), 0, 0, 54)
    with path.open("xb") as stream:
        stream.write(header + bitmap_header(width, height) + pixels)
