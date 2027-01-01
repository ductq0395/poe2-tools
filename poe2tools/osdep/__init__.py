"""Phần phụ thuộc hệ điều hành – mọi chỗ khác dùng chung cho Linux và Windows.

  procmem   – mở tiến trình game, đọc bộ nhớ (Linux: /proc/<pid>/mem · Windows: ReadProcessMemory)
  mouse     – chuột cho craft tự động (Linux: /dev/uinput · Windows: SendInput)
  screen    – chụp màn hình, cỡ màn hình (Linux: grim · Windows: mss)
  overlay   – cửa sổ vẽ (Linux: overlay.py GTK layer-shell · Windows: overlay_win.py cửa sổ layered)
  hotkeys   – phím tắt toàn cục (Linux: gán trong desktop gọi poe2-scan… · Windows: RegisterHotKey trong app)
"""
import sys

IS_WIN = sys.platform == "win32"
IS_LINUX = sys.platform == "linux"
