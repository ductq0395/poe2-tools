"""Mở tiến trình game và đọc bộ nhớ (chỉ ĐỌC, không ghi).

  open_game() -> Proc: .pid, .read(addr, n) -> bytes (b"" khi lỗi), .exec_regions [(đầu, cuối)] của file exe, .close()
  find_pid(), game_running()

Linux (Proton): /proc/<pid>/mem + /proc/<pid>/maps.  Windows: OpenProcess + ReadProcessMemory + VirtualQueryEx.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from . import IS_WIN

GAME_EXE = "PathOfExile.exe"


class ProcError(RuntimeError):
    pass


def _is_game(name: str) -> bool:
    """PathOfExile.exe (standalone), PathOfExileSteam.exe, PathOfExileEGS.exe, PathOfExile_x64*.exe…"""
    n = name.lower()
    return n.startswith("pathofexile") and n.endswith(".exe")


# ============================================================ Linux
class _LinuxProc:
    def __init__(self, pid: int):
        try:
            self.fd = os.open(f"/proc/{pid}/mem", os.O_RDONLY)
        except OSError as e:
            raise ProcError(f"Không mở được bộ nhớ game ({e.strerror}). Chạy poe2-tools cùng user với game; "
                            "nếu vẫn lỗi: kernel.yama.ptrace_scope phải ≤ 1") from e
        self.pid = pid
        base, self.exec_regions = None, []
        with open(f"/proc/{pid}/maps") as f:
            for line in f:
                parts = line.split()
                a, b = (int(x, 16) for x in parts[0].split("-"))
                if base is None and line.rstrip().endswith("/" + GAME_EXE):
                    base = a
                if base is not None and base < a < base + 0x10000000 and "x" in parts[1]:
                    self.exec_regions.append((a, b))

    def alive(self) -> bool:
        return self.fd is not None and os.path.exists(f"/proc/{self.pid}")

    def read(self, a: int, n: int) -> bytes:
        try:
            return os.pread(self.fd, n, a)
        except (OSError, OverflowError, ValueError):
            return b""

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def _linux_find_pid() -> int | None:
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/cmdline", "rb") as f:
                exe = f.read().split(b"\0")[0]
        except OSError:
            continue
        if exe.replace(b"\\", b"/").endswith(b"/" + GAME_EXE.encode()) or exe == GAME_EXE.encode():
            return int(d)
    return None


def _linux_game_running() -> bool:
    for p in Path("/proc").glob("[0-9]*/comm"):
        try:
            if p.read_text().strip().lower().startswith("pathofexile"):
                return True
        except OSError:
            pass
    return False


# ============================================================ Windows
if IS_WIN:
    import ctypes
    from ctypes import wintypes as W

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    TH32CS_SNAPPROCESS, TH32CS_SNAPMODULE, TH32CS_SNAPMODULE32 = 0x2, 0x8, 0x10
    PROCESS_VM_READ, PROCESS_QUERY_INFORMATION = 0x10, 0x400
    MEM_COMMIT = 0x1000
    PAGE_EXEC = 0x10 | 0x20 | 0x40 | 0x80
    PAGE_GUARD = 0x100
    INVALID_HANDLE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", W.DWORD), ("cntThreads", W.DWORD),
                    ("th32ParentProcessID", W.DWORD), ("pcPriClassBase", W.LONG), ("dwFlags", W.DWORD),
                    ("szExeFile", W.WCHAR * 260)]

    class MODULEENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", W.DWORD), ("th32ModuleID", W.DWORD), ("th32ProcessID", W.DWORD),
                    ("GlblcntUsage", W.DWORD), ("ProccntUsage", W.DWORD), ("modBaseAddr", ctypes.c_void_p),
                    ("modBaseSize", W.DWORD), ("hModule", ctypes.c_void_p), ("szModule", W.WCHAR * 256),
                    ("szExePath", W.WCHAR * 260)]

    class MEMORY_BASIC_INFORMATION(ctypes.Structure):
        _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                    ("AllocationProtect", W.DWORD), ("PartitionId", W.WORD), ("RegionSize", ctypes.c_size_t),
                    ("State", W.DWORD), ("Protect", W.DWORD), ("Type", W.DWORD)]

    def _fn(name, res, *args):
        f = getattr(_k32, name)
        f.restype, f.argtypes = res, list(args)
        return f

    _Snapshot = _fn("CreateToolhelp32Snapshot", ctypes.c_void_p, W.DWORD, W.DWORD)
    _PFirst = _fn("Process32FirstW", W.BOOL, ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W))
    _PNext = _fn("Process32NextW", W.BOOL, ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W))
    _MFirst = _fn("Module32FirstW", W.BOOL, ctypes.c_void_p, ctypes.POINTER(MODULEENTRY32W))
    _MNext = _fn("Module32NextW", W.BOOL, ctypes.c_void_p, ctypes.POINTER(MODULEENTRY32W))
    _Open = _fn("OpenProcess", ctypes.c_void_p, W.DWORD, W.BOOL, W.DWORD)
    _Close = _fn("CloseHandle", W.BOOL, ctypes.c_void_p)
    _RPM = _fn("ReadProcessMemory", W.BOOL, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
               ctypes.POINTER(ctypes.c_size_t))
    _ExitCode = _fn("GetExitCodeProcess", W.BOOL, ctypes.c_void_p, ctypes.POINTER(W.DWORD))
    _VQ = _fn("VirtualQueryEx", ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p,
              ctypes.POINTER(MEMORY_BASIC_INFORMATION), ctypes.c_size_t)


def _win_processes():
    snap = _Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap in (None, INVALID_HANDLE):
        return
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = _PFirst(snap, ctypes.byref(e))
        while ok:
            yield e.th32ProcessID, e.szExeFile
            ok = _PNext(snap, ctypes.byref(e))
    finally:
        _Close(snap)


def _win_find_pid() -> int | None:
    return next((pid for pid, name in _win_processes() if _is_game(name)), None)


class _WinProc:
    def __init__(self, pid: int):
        self.pid = pid
        self.h = _Open(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, pid)
        if not self.h:
            err = ctypes.get_last_error()
            raise ProcError(f"Không mở được bộ nhớ game (OpenProcess lỗi {err}). "
                            + ("Game chạy quyền Administrator thì poe2-tools cũng phải chạy quyền Administrator"
                               if err == 5 else ""))
        self._tls = threading.local()      # bộ đệm riêng mỗi thread
        base, size = self._module()
        self.exec_regions = []
        mbi, a = MEMORY_BASIC_INFORMATION(), base
        while a < base + size and _VQ(self.h, a, ctypes.byref(mbi), ctypes.sizeof(mbi)):
            start, n = mbi.BaseAddress or 0, mbi.RegionSize
            if mbi.State == MEM_COMMIT and mbi.Protect & PAGE_EXEC and not mbi.Protect & PAGE_GUARD:
                self.exec_regions.append((start, start + n))
            a = start + n

    def _module(self) -> tuple[int, int]:
        snap = _Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, self.pid)
        if snap in (None, INVALID_HANDLE):
            self.close()
            raise ProcError(f"Không liệt kê được module của game (lỗi {ctypes.get_last_error()})")
        try:
            m = MODULEENTRY32W()
            m.dwSize = ctypes.sizeof(m)
            ok = _MFirst(snap, ctypes.byref(m))
            while ok:
                if _is_game(m.szModule):
                    return m.modBaseAddr or 0, m.modBaseSize
                ok = _MNext(snap, ctypes.byref(m))
        finally:
            _Close(snap)
        self.close()
        raise ProcError("Không thấy module PathOfExile*.exe trong tiến trình game")

    def alive(self) -> bool:
        code = W.DWORD(0)
        return bool(self.h) and bool(_ExitCode(self.h, ctypes.byref(code))) and code.value == 259    # STILL_ACTIVE

    def read(self, a: int, n: int) -> bytes:
        if n <= 0 or a <= 0 or self.h is None:
            return b""
        buf = getattr(self._tls, "buf", None)
        if n > 1 << 20:                           # quét AOB cả vùng code: bộ đệm dùng 1 lần, không giữ lại
            buf = ctypes.create_string_buffer(n)
        elif buf is None or len(buf) < n:
            buf = self._tls.buf = ctypes.create_string_buffer(max(n, 4096))
        got = ctypes.c_size_t(0)
        if not _RPM(self.h, a, buf, n, ctypes.byref(got)) and not got.value:
            return b""
        return buf.raw[:got.value]

    def close(self):
        if getattr(self, "h", None):
            _Close(self.h)
        self.h = None


# ============================================================ chung
_last = {"pid": None, "at": 0.0}


def find_pid() -> int | None:
    """Nhớ kết quả: tiến trình cũ còn sống thì không quét lại (quét cả danh sách tiến trình tốn ~5 ms)."""
    now = time.monotonic()
    pid = _last["pid"]
    if pid is not None and (now - _last["at"] < 2 or (not IS_WIN and os.path.exists(f"/proc/{pid}"))):
        return pid
    if pid is None and now - _last["at"] < 2:
        return None
    pid = _win_find_pid() if IS_WIN else _linux_find_pid()
    _last.update(pid=pid, at=now)
    return pid


def game_running() -> bool:
    return _win_find_pid() is not None if IS_WIN else _linux_game_running()


def open_game(pid: int):
    return _WinProc(pid) if IS_WIN else _LinuxProc(pid)
