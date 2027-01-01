"""Overlay cho Windows: cửa sổ layered trong suốt, luôn nằm trên, click xuyên qua. Tiến trình con của poe2-tools.

Cùng giao thức stdin với overlay.py (xem docstring ở đó); phần vẽ dùng chung overlay_draw.py (pycairo).
cairo vẽ thẳng vào bộ nhớ của một DIB 32-bit (ARGB premultiplied, đúng định dạng UpdateLayeredWindow cần).
Vùng "block" (craft): cửa sổ nhỏ riêng, độ mờ 1/255 – nhận click thay game, không lấy focus.
Game phải chạy Windowed Fullscreen / Windowed (Fullscreen độc quyền sẽ che overlay).
"""
import ctypes
import json
import queue
import sys
import threading
import time
from ctypes import wintypes as W
from pathlib import Path

import cairo

sys.path.insert(0, str(Path(__file__).parent))      # chạy bằng python -I: tự thêm thư mục mình để nạp overlay_draw
import overlay_draw  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
WS_POPUP = 0x80000000
WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x8, 0x20, 0x80, 0x80000, 0x8000000
WM_DESTROY, WM_CLOSE, WM_TIMER, WM_MOUSEACTIVATE, WM_APP = 0x2, 0x10, 0x113, 0x21, 0x8000
MA_NOACTIVATEANDEAT = 4
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
HWND_TOPMOST = W.HWND(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x10, 0x40
ULW_ALPHA, LWA_ALPHA, AC_SRC_ALPHA = 2, 2, 1


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", W.UINT), ("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", W.HINSTANCE), ("hIcon", W.HICON), ("hCursor", W.HANDLE),
                ("hbrBackground", W.HBRUSH), ("lpszMenuName", W.LPCWSTR), ("lpszClassName", W.LPCWSTR),
                ("hIconSm", W.HICON)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                ("biClrImportant", W.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


def _sig(dll, name, res, *args):
    f = getattr(dll, name)
    f.restype, f.argtypes = res, list(args)
    return f


DefWindowProcW = _sig(user32, "DefWindowProcW", LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
RegisterClassExW = _sig(user32, "RegisterClassExW", W.ATOM, ctypes.POINTER(WNDCLASSEXW))
CreateWindowExW = _sig(user32, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int,
                       ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID)
DestroyWindow = _sig(user32, "DestroyWindow", W.BOOL, W.HWND)
ShowWindow = _sig(user32, "ShowWindow", W.BOOL, W.HWND, ctypes.c_int)
SetWindowPos = _sig(user32, "SetWindowPos", W.BOOL, W.HWND, W.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                    ctypes.c_int, W.UINT)
SetLayeredWindowAttributes = _sig(user32, "SetLayeredWindowAttributes", W.BOOL, W.HWND, W.COLORREF, W.BYTE, W.DWORD)
UpdateLayeredWindow = _sig(user32, "UpdateLayeredWindow", W.BOOL, W.HWND, W.HDC, ctypes.POINTER(W.POINT),
                           ctypes.POINTER(W.SIZE), W.HDC, ctypes.POINTER(W.POINT), W.COLORREF,
                           ctypes.POINTER(BLENDFUNCTION), W.DWORD)
GetMessageW = _sig(user32, "GetMessageW", W.BOOL, ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT)
TranslateMessage = _sig(user32, "TranslateMessage", W.BOOL, ctypes.POINTER(W.MSG))
DispatchMessageW = _sig(user32, "DispatchMessageW", LRESULT, ctypes.POINTER(W.MSG))
PostMessageW = _sig(user32, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
PostQuitMessage = _sig(user32, "PostQuitMessage", None, ctypes.c_int)
SetTimer = _sig(user32, "SetTimer", ctypes.c_size_t, W.HWND, ctypes.c_size_t, W.UINT, ctypes.c_void_p)
GetSystemMetrics = _sig(user32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
GetDC = _sig(user32, "GetDC", W.HDC, W.HWND)
ReleaseDC = _sig(user32, "ReleaseDC", ctypes.c_int, W.HWND, W.HDC)
CreateCompatibleDC = _sig(gdi32, "CreateCompatibleDC", W.HDC, W.HDC)
CreateDIBSection = _sig(gdi32, "CreateDIBSection", W.HBITMAP, W.HDC, ctypes.POINTER(BITMAPINFOHEADER), W.UINT,
                        ctypes.POINTER(ctypes.c_void_p), W.HANDLE, W.DWORD)
SelectObject = _sig(gdi32, "SelectObject", W.HGDIOBJ, W.HDC, W.HGDIOBJ)
GetModuleHandleW = _sig(kernel32, "GetModuleHandleW", W.HMODULE, W.LPCWSTR)


def dpi_aware():
    """Toạ độ theo pixel thật (như game và bộ nhớ game), không bị Windows phóng theo scale 125%/150%."""
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):     # PER_MONITOR_AWARE_V2
            return
    except AttributeError:
        pass
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        user32.SetProcessDPIAware()


class Overlay:
    def __init__(self):
        self.layers, self.expire, self.images = {}, {}, {}
        self.inbox = queue.Queue()
        self.blockers = []              # cửa sổ nuốt click đang dùng
        self.shown = False
        self.last_top = 0.0
        self.w, self.h = GetSystemMetrics(0), GetSystemMetrics(1)
        hinst = GetModuleHandleW(None)
        self._procs = [WNDPROC(self.wndproc), WNDPROC(self.block_proc)]     # giữ tham chiếu, không thì bị thu gom
        for name, proc in (("poe2-tools-overlay", self._procs[0]), ("poe2-tools-block", self._procs[1])):
            wc = WNDCLASSEXW(cbSize=ctypes.sizeof(WNDCLASSEXW), lpfnWndProc=proc, hInstance=hinst, lpszClassName=name)
            if not RegisterClassExW(ctypes.byref(wc)):
                raise OSError(f"RegisterClassExW lỗi {ctypes.get_last_error()}")
        self.hinst = hinst
        ex = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        self.hwnd = CreateWindowExW(ex, "poe2-tools-overlay", "poe2-tools", WS_POPUP, 0, 0, self.w, self.h,
                                    None, None, hinst, None)
        if not self.hwnd:
            raise OSError(f"CreateWindowExW lỗi {ctypes.get_last_error()}")
        # bộ nhớ ảnh: DIB top-down 32-bit, cairo vẽ thẳng vào
        screen = GetDC(None)
        self.memdc = CreateCompatibleDC(screen)
        ReleaseDC(None, screen)
        bmi = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=self.w, biHeight=-self.h,
                               biPlanes=1, biBitCount=32, biCompression=0)
        bits = ctypes.c_void_p()
        self.dib = CreateDIBSection(self.memdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not self.dib:
            raise OSError(f"CreateDIBSection lỗi {ctypes.get_last_error()}")
        SelectObject(self.memdc, self.dib)
        stride = cairo.Format.ARGB32.stride_for_width(self.w)
        buf = (ctypes.c_ubyte * (stride * self.h)).from_address(bits.value)
        self.surface = cairo.ImageSurface.create_for_data(buf, cairo.FORMAT_ARGB32, self.w, self.h, stride)
        SetTimer(self.hwnd, 1, 100, None)
        threading.Thread(target=self.read_stdin, daemon=True).start()

    # ---- luồng đọc lệnh
    def read_stdin(self):
        for line in sys.stdin:
            try:
                self.inbox.put(json.loads(line))
            except ValueError:
                continue
            PostMessageW(self.hwnd, WM_APP, 0, 0)
        PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    # ---- cửa sổ
    def wndproc(self, hwnd, msg, wp, lp):
        if msg == WM_APP:
            changed = False
            while True:
                try:
                    self.handle(self.inbox.get_nowait())
                    changed = True
                except queue.Empty:
                    break
            if changed:
                self.refresh()
            return 0
        if msg == WM_TIMER:
            now = time.monotonic()
            gone = [n for n, t in self.expire.items() if t <= now]
            for n in gone:
                self.expire.pop(n, None)
                self.layers.pop(n, None)
            if gone:
                self.refresh()
            elif self.shown and now - self.last_top > 2:      # game lấy lại lớp trên cùng thì đẩy overlay lên lại
                self.raise_all()
            return 0
        if msg == WM_CLOSE:
            DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            PostQuitMessage(0)
            return 0
        return DefWindowProcW(hwnd, msg, wp, lp)

    def block_proc(self, hwnd, msg, wp, lp):
        if msg == WM_MOUSEACTIVATE:
            return MA_NOACTIVATEANDEAT          # nuốt click, game giữ focus
        return DefWindowProcW(hwnd, msg, wp, lp)

    # ---- lệnh
    def handle(self, msg):
        name = msg.get("layer")
        names = [name] if name else list(self.layers)
        for n in names:
            self.expire.pop(n, None)
        if msg.get("op") == "hide":
            for n in names:
                self.layers.pop(n, None)
            return
        name = name or "main"
        self.layers[name] = msg
        self.expire[name] = time.monotonic() + float(msg.get("seconds", 5))

    def refresh(self):
        self.apply_blocks()
        if not self.layers:
            if self.shown:
                ShowWindow(self.hwnd, SW_HIDE)
                self.shown = False
            return
        cr = cairo.Context(self.surface)
        overlay_draw.paint(cr, self.layers, self.w, self.images)
        self.surface.flush()
        del cr
        blend = BLENDFUNCTION(0, 0, 255, AC_SRC_ALPHA)
        UpdateLayeredWindow(self.hwnd, None, ctypes.byref(W.POINT(0, 0)), ctypes.byref(W.SIZE(self.w, self.h)),
                            self.memdc, ctypes.byref(W.POINT(0, 0)), 0, ctypes.byref(blend), ULW_ALPHA)
        if not self.shown:
            ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            self.shown = True
            self.raise_all()

    def raise_all(self):
        self.last_top = time.monotonic()
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
        SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)
        for b in self.blockers:
            SetWindowPos(b, HWND_TOPMOST, 0, 0, 0, 0, flags)

    def apply_blocks(self):
        rects = overlay_draw.blocks(self.layers, self.w)
        ex = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        while len(self.blockers) < len(rects):
            b = CreateWindowExW(ex, "poe2-tools-block", "poe2-tools block", WS_POPUP, 0, 0, 1, 1,
                                None, None, self.hinst, None)
            SetLayeredWindowAttributes(b, 0, 1, LWA_ALPHA)       # gần như vô hình nhưng vẫn nhận click
            self.blockers.append(b)
        for b, (x, y, w, h) in zip(self.blockers, rects):
            SetWindowPos(b, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW)
        for b in self.blockers[len(rects):]:
            ShowWindow(b, SW_HIDE)

    def run(self):
        msg = W.MSG()
        while GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            TranslateMessage(ctypes.byref(msg))
            DispatchMessageW(ctypes.byref(msg))


if __name__ == "__main__":
    if sys.platform != "win32":
        sys.exit("overlay_win.py chỉ chạy trên Windows")
    dpi_aware()
    if "--check" in sys.argv:
        cairo.ImageSurface(cairo.FORMAT_ARGB32, 4, 4)
        sys.exit(0)
    sys.stdin.reconfigure(encoding="utf-8")
    Overlay().run()
