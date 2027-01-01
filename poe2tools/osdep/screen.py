"""Chụp màn hình (ảnh BGR numpy) và cỡ màn hình theo pixel thật.

Linux: grim / cosmic-screenshot (Wayland).  Windows: mss (màn hình chính), cỡ màn hình qua GetSystemMetrics.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile

from . import IS_WIN


def dpi_aware():
    """Windows: cho tiến trình thấy pixel thật (không bị phóng theo scale 125%/150%). Linux: không làm gì."""
    if not IS_WIN:
        return
    import ctypes
    user32 = ctypes.windll.user32
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except AttributeError:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        user32.SetProcessDPIAware()


def size() -> tuple[int, int] | None:
    """(rộng, cao) màn hình chính nếu hỏi được không cần chụp (Windows); Linux trả None → chụp 1 lần."""
    if IS_WIN:
        import ctypes
        dpi_aware()
        m = ctypes.windll.user32.GetSystemMetrics
        return m(0), m(1)
    return None


def capture():
    return _capture_win() if IS_WIN else _capture_linux()


def _capture_win():
    try:
        import mss
    except ImportError as e:
        raise RuntimeError("Thiếu thư viện Python mss (cài lại với extra [overlay])") from e
    import numpy as np
    dpi_aware()
    with mss.mss() as s:
        shot = s.grab(s.monitors[1])            # màn hình chính
        return np.ascontiguousarray(np.asarray(shot)[:, :, :3])   # BGRA → BGR


def _capture_linux():
    """COSMIC cần grim >= 1.5 (ext-image-copy-capture)."""
    import cv2
    errors = []
    with tempfile.TemporaryDirectory(dir=os.environ.get("XDG_RUNTIME_DIR")) as tmp:
        for cmd in (["grim", "-t", "ppm", f"{tmp}/a.ppm"],
                    ["cosmic-screenshot", "--interactive=false", "--modal=false", "--notify=false", f"--save-dir={tmp}"]):
            if not shutil.which(cmd[0]):
                errors.append(f"{cmd[0]}: chưa cài")
                continue
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
            except subprocess.TimeoutExpired:
                errors.append(f"{cmd[0]}: quá 8 giây")
                continue
            files = os.listdir(tmp)
            image = cv2.imread(os.path.join(tmp, files[0])) if files else None
            if image is not None:
                return image
            errors.append(f"{cmd[0]}: {r.stderr.strip() or 'không có ảnh'}")
    raise RuntimeError("Không chụp được màn hình – " + "; ".join(errors))
