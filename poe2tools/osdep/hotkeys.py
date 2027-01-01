"""Phím tắt toàn cục trên Windows (RegisterHotKey). Linux gán phím trong desktop, gọi lệnh poe2-scan / poe2-atlas / poe2-craft.

start({"ctrl+shift+d": callback, …}) → chạy một thread riêng; trả về danh sách lỗi (phím đã bị app khác giữ, tên phím sai).
Callback chạy trong thread phím tắt – phải nhanh (app.py chuyển sang vòng asyncio).
"""
from __future__ import annotations

import threading

from . import IS_WIN

MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8, "super": 0x8}
MOD_NOREPEAT = 0x4000
NAMED = {**{f"f{i}": 0x6F + i for i in range(1, 25)}, "space": 0x20, "tab": 0x09, "home": 0x24, "end": 0x23,
         "insert": 0x2D, "delete": 0x2E, "pageup": 0x21, "pagedown": 0x22, "pause": 0x13, "`": 0xC0}


def parse(combo: str) -> tuple[int, int]:
    """"ctrl+shift+d" → (mods, virtual key). ValueError nếu sai."""
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if not parts:
        raise ValueError("phím trống")
    mods = 0
    for p in parts[:-1]:
        if p not in MODS:
            raise ValueError(f"không hiểu phím bổ trợ {p!r}")
        mods |= MODS[p]
    key = parts[-1]
    if len(key) == 1 and key.isalnum():
        vk = ord(key.upper())
    elif key in NAMED:
        vk = NAMED[key]
    else:
        raise ValueError(f"không hiểu phím {key!r}")
    return mods, vk


_thread = {"t": None, "tid": 0}


def stop():
    """Gỡ mọi phím đã đăng ký (kết thúc thread)."""
    if IS_WIN and _thread["tid"]:
        import ctypes
        ctypes.windll.user32.PostThreadMessageW(_thread["tid"], 0x0012, 0, 0)      # WM_QUIT
        if _thread["t"]:
            _thread["t"].join(2)
    _thread.update(t=None, tid=0)


def start(bindings: dict) -> list[str]:
    if not IS_WIN:
        return []
    stop()
    errors, parsed = [], []
    for combo, cb in bindings.items():
        if not combo:
            continue
        try:
            parsed.append((combo, *parse(combo), cb))
        except ValueError as e:
            errors.append(f"{combo}: {e}")
    ready = threading.Event()

    def run():
        import ctypes
        from ctypes import wintypes as W
        user32, kernel32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.windll.kernel32
        _thread["tid"] = kernel32.GetCurrentThreadId()
        actions = {}
        for i, (combo, mods, vk, cb) in enumerate(parsed, 1):
            if user32.RegisterHotKey(None, i, mods | MOD_NOREPEAT, vk):
                actions[i] = cb
            else:
                errors.append(f"{combo}: đã bị app khác giữ (lỗi {ctypes.get_last_error()})")
        ready.set()
        msg = W.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312 and msg.wParam in actions:      # WM_HOTKEY
                try:
                    actions[msg.wParam]()
                except Exception:  # noqa: BLE001
                    pass
        for i in actions:
            user32.UnregisterHotKey(None, i)

    t = threading.Thread(target=run, name="hotkeys", daemon=True)
    _thread["t"] = t
    t.start()
    ready.wait(3)
    return errors
