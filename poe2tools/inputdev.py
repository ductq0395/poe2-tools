"""Chuột ảo qua /dev/uinput – bản Linux của osdep/mouse.py (chỉ dùng cho craft tự động – mặc định tắt).

Thiết bị con trỏ tuyệt đối (như chuột ảo của máy ảo): toạ độ = pixel màn hình (cả bố cục, scale 100%).
Không cần thư viện ngoài: ioctl kiểu cũ của uinput (uinput_user_dev). Cần quyền ghi /dev/uinput.
"""
from __future__ import annotations

import os
import struct
import time

UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_ABSBIT, UI_SET_PROPBIT = 0x40045564, 0x40045565, 0x40045567, 0x4004556E
UI_DEV_CREATE, UI_DEV_DESTROY = 0x5501, 0x5502
EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
BTN_LEFT, BTN_RIGHT, BTN_MIDDLE = 0x110, 0x111, 0x112
ABS_X, ABS_Y = 0, 1
INPUT_PROP_POINTER = 0
BUTTONS = {"left": BTN_LEFT, "right": BTN_RIGHT}


from .osdep.mouse import InputError


class VirtualMouse:
    def __init__(self, width: int, height: int, path: str = "/dev/uinput"):
        global fcntl
        import fcntl                # chỉ có trên Linux/Unix
        try:
            self.fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
        except OSError as e:
            raise InputError(f"không mở được {path} để gửi chuột ({e.strerror}) – cần quyền ghi uinput") from e
        try:
            fcntl.ioctl(self.fd, UI_SET_PROPBIT, INPUT_PROP_POINTER)
            for ev in (EV_SYN, EV_KEY, EV_ABS):
                fcntl.ioctl(self.fd, UI_SET_EVBIT, ev)
            for b in (BTN_LEFT, BTN_RIGHT, BTN_MIDDLE):
                fcntl.ioctl(self.fd, UI_SET_KEYBIT, b)
            for a in (ABS_X, ABS_Y):
                fcntl.ioctl(self.fd, UI_SET_ABSBIT, a)
            absmax, absmin = [0] * 64, [0] * 64
            absmax[ABS_X], absmax[ABS_Y] = width - 1, height - 1
            dev = struct.pack("<80sHHHHi", b"poe2-tools craft mouse", 0x06, 0x1209, 0x0001, 1, 0)
            dev += struct.pack("<64i", *absmax) + struct.pack("<64i", *absmin) + b"\0" * (64 * 4 * 2)
            os.write(self.fd, dev)
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
        except OSError as e:
            os.close(self.fd)
            raise InputError(f"không tạo được chuột ảo: {e}") from e
        time.sleep(0.5)            # chờ compositor nhận thiết bị mới

    def _ev(self, typ, code, val):
        t = time.time()
        os.write(self.fd, struct.pack("<qqHHi", int(t), int((t % 1) * 1e6), typ, code, val))

    def move(self, x: float, y: float):
        self._ev(EV_ABS, ABS_X, int(round(x)))
        self._ev(EV_ABS, ABS_Y, int(round(y)))
        self._ev(EV_SYN, 0, 0)

    def click(self, x: float, y: float, button: str = "left", hold: float = 0.04):
        self.move(x, y)
        time.sleep(0.03)
        b = BUTTONS[button]
        self._ev(EV_KEY, b, 1)
        self._ev(EV_SYN, 0, 0)
        time.sleep(hold)
        self._ev(EV_KEY, b, 0)
        self._ev(EV_SYN, 0, 0)

    def close(self):
        if getattr(self, "fd", None) is not None:
            try:
                fcntl.ioctl(self.fd, UI_DEV_DESTROY)
            finally:
                os.close(self.fd)
                self.fd = None
