"""Chuột cho craft tự động: VirtualMouse(rộng, cao) với .move(x, y), .click(x, y, "left"|"right"), .close().

Toạ độ = pixel màn hình chính (như toạ độ đọc từ bộ nhớ game khi chơi full màn hình / borderless).
Linux: thiết bị /dev/uinput (inputdev.py).  Windows: SendInput toạ độ tuyệt đối 0..65535 trên màn hình chính.
"""
from __future__ import annotations

import time

from . import IS_WIN


class InputError(Exception):
    pass


if IS_WIN:
    import ctypes
    from ctypes import wintypes as W

    MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE = 0x0001, 0x8000
    BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010)}

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("mouseData", W.DWORD), ("dwFlags", W.DWORD),
                    ("time", W.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class INPUT(ctypes.Structure):
        class _U(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT)]
        _anonymous_ = ("u",)
        _fields_ = [("type", W.DWORD), ("u", _U)]

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _SendInput = _user32.SendInput
    _SendInput.restype, _SendInput.argtypes = W.UINT, [W.UINT, ctypes.POINTER(INPUT), ctypes.c_int]

    class VirtualMouse:
        def __init__(self, width: int, height: int):
            self.w, self.h = max(2, width), max(2, height)

        def _send(self, flags: int, x: float = 0, y: float = 0):
            i = INPUT(type=0)
            i.mi = MOUSEINPUT(int(round(x * 65535 / (self.w - 1))), int(round(y * 65535 / (self.h - 1))), 0, flags, 0, 0)
            if _SendInput(1, ctypes.byref(i), ctypes.sizeof(i)) != 1:
                raise InputError(f"SendInput bị chặn (lỗi {ctypes.get_last_error()}) – game chạy quyền Administrator "
                                 "thì poe2-tools cũng phải chạy quyền Administrator")

        def move(self, x: float, y: float):
            self._send(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, x, y)

        def click(self, x: float, y: float, button: str = "left", hold: float = 0.04):
            down, up = BUTTONS[button]
            self.move(x, y)
            time.sleep(0.03)
            self._send(down)
            time.sleep(hold)
            self._send(up)

        def close(self):
            pass
else:
    def VirtualMouse(width: int, height: int):     # noqa: N802 – giữ tên như lớp
        from ..inputdev import VirtualMouse as _Uinput
        return _Uinput(width, height)
