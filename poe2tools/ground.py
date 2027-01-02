"""Phím quét giá (Super+D / poe2-scan): đọc bộ nhớ game 1 lần – nhãn đồ rớt, hòm đồ / tab rương đang mở,
cửa sổ phần thưởng, unique chưa identify (loot.snapshot) – tra bảng giá poe.ninja (PriceBook) rồi vẽ qua overlay.
Không chụp ảnh, không OCR (cách cũ nằm ở archive/ocr/), không gửi phím/chuột vào game.
Cũng giữ: overlay dùng chung (overlay.py / overlay_win.py), PriceBook tra tên đồ, capture() (kích thước màn hình,
ảnh kiểm tra Atlas).
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .gamemem import GameMemError
from .osdep import IS_WIN, screen

log = logging.getLogger("poe2tools.ground")
SYSTEM_PYTHON = "/usr/bin/python3"
OVERLAY = Path(__file__).with_name("overlay_win.py" if IS_WIN else "overlay.py")


def overlay_cmd() -> list[str]:
    """Linux: Python hệ thống (gi/cairo là gói pacman). Windows: chính Python của app (pycairo cài qua pip)."""
    return [sys.executable if IS_WIN else SYSTEM_PYTHON, "-I", str(OVERLAY)]


NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if IS_WIN else {}
TIERS = ("lesser", "greater", "perfect", "ancient")


# ---------------- tra tên ----------------

def norm(text):
    text = re.sub(r"(?<!\d)0(?=[a-z])", "o", text.lower())  # "0rb" → "orb" (từ thời OCR, vô hại)
    return re.sub(r"[^a-z0-9]", "", text)


def tiers(key):
    return {t for t in TIERS if key.startswith(t)}


class PriceBook:
    def __init__(self, items: list[dict], ex_per_div: float):
        rows = [{"name": i["name"], "base": i.get("base", ""), "div": i["div"], "ex": i["div"] * ex_per_div,
                 "corrupted": i.get("corrupted", False)} for i in items if i["div"]]
        self.full, self.names, self.bases = {}, {}, {}
        for r in rows:
            self.names.setdefault(norm(r["name"]), []).append(r)
            if r["base"]:
                self.full.setdefault(norm(r["name"] + r["base"]), []).append(r)
                self.bases.setdefault(norm(r["base"]), []).append(r)

    @staticmethod
    def _find(table, key, cutoff):
        from rapidfuzz import fuzz, process
        if len(key) < 5:
            return None
        if key in table:
            return table[key]
        digits = re.findall(r"\d+", key)
        for cand, _, _ in process.extract(key, table.keys(), scorer=fuzz.ratio,
                                          score_cutoff=cutoff, limit=5):
            # Gem levels and orb tiers change the price, so they must match exactly.
            if re.findall(r"\d+", cand) == digits and tiers(cand) == tiers(key):
                return table[cand]
        return None

    def lookup(self, text, below="", guess=True):
        """Return a hit for a label line, optionally with the line under it."""
        m = re.match(r"\s*(\d[\d,.]*)\s*[xX×]\s*(?=\D)", text)
        count = int(re.sub(r"\D", "", m.group(1))) if m else 1
        key = norm(text[m.end():] if m else text)
        rows, two_lines = None, False
        if below:
            rows = self._find(self.full, key + norm(below), 88)
            two_lines = rows is not None
        rows = rows or self._find(self.full, key, 90) or self._find(self.names, key, 90)
        unsure = False
        if rows is None and guess:
            rows = self._find(self.bases, key, 93)
            unsure = rows is not None
        if not rows:
            return None
        rows = [r for r in rows if not r["corrupted"]] or rows
        rows = sorted(rows, key=lambda r: r["ex"] or r["div"])
        low, high = rows[0], rows[-1]
        return {"name": low["name"] if not unsure else low["base"],
                "count": count, "unsure": unsure, "two_lines": two_lines,
                "low": (low["div"] * count, low["ex"] * count),
                "high": (high["div"] * count, high["ex"] * count)}


def number(v):
    return f"{v:.0f}" if v >= 10 else f"{v:.1f}".rstrip("0").rstrip(".")


def money(price):
    div, ex = price
    return f"{number(div)} div" if div >= 1 or not ex else f"{number(ex)} ex"


def price_text(hit):
    low, high = money(hit["low"]), money(hit["high"])
    text = low if low == high else f"{low} – {high}"
    return ("? " if hit["unsure"] else "") + text


# ---------------- chụp màn hình ----------------
def capture():
    """Ảnh màn hình (BGR) – osdep/screen.py (Linux grim, Windows mss)."""
    return screen.capture()


# ---------------- điều phối ----------------
def _low_priority():
    # nice theo thread → game được ưu tiên CPU
    if sys.platform == "linux":
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
    elif IS_WIN:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.SetThreadPriority(k32.GetCurrentThread(), -1)       # THREAD_PRIORITY_BELOW_NORMAL


class GroundScanner:
    def __init__(self):
        self.last: dict = {}            # {at, took, found:[{name, text, hot}], error}
        self.running = False
        self._child: subprocess.Popen | None = None
        self._book: PriceBook | None = None
        self._book_at = 0.0
        self._pool = ThreadPoolExecutor(1, "ground", initializer=_low_priority)
        self.size_get = None            # app gắn screen_size() – kích thước màn hình cho đọc bộ nhớ
        self._mem = None                # FullReader riêng (loot.py chạy ở luồng khác, không dùng chung)
        self._uq_at, self._uq = 0.0, {}

    # --- cửa sổ overlay
    def _send(self, **msg):
        if self._child is None or self._child.poll() is not None:
            self._child = subprocess.Popen(overlay_cmd(), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, text=True, encoding="utf-8", **NO_WINDOW)
        try:
            self._child.stdin.write(json.dumps(msg) + "\n")
            self._child.stdin.flush()
        except OSError:
            log.warning("overlay đã tắt")

    def _status(self, cfg, text: str, seconds: float = 5):
        self._send(op="show", tags=[[None, 40, text, False]], width=None, seconds=seconds, font=cfg.ground_font)

    def close(self):
        if self._child and self._child.poll() is None:
            self._child.stdin.close()
        self._pool.shutdown(wait=False, cancel_futures=True)

    # --- quét
    def _from_memory(self, cfg, prices) -> dict:
        """1 lần đọc bộ nhớ game → {width, title, found, tags}. Game chưa chạy / đọc lỗi → GameMemError."""
        from . import loot
        from .gamemem import FullReader
        if self._mem is None:
            self._mem = FullReader()
        rate = prices.rates.get("exalted") or 0
        if self._book is None or self._book_at != prices.loaded_at:
            self._book = PriceBook(prices.items, rate)
            self._book_at = prices.loaded_at
        if self._uq_at != prices.loaded_at:
            self._uq, self._uq_at = loot.unique_index(prices.items), prices.loaded_at
        if self.size_get:
            w, h = self.size_get()
        else:
            shot = capture()
            h, w = shot.shape[:2]
        tags, found = loot.snapshot(self._mem, self._book, self._uq, rate, w, h, cfg)
        return {"width": w, "title": "Bộ nhớ game", "found": found, "tags": tags}

    async def scan(self, cfg, prices) -> None:
        """Gọi sau khi problems() rỗng. Lỗi hiện trên overlay và trong self.last."""
        if self.running:
            return
        self.running = True
        started = time.time()
        try:
            if prices.league != cfg.league or not prices.items:
                self._status(cfg, "Đang tải giá…", 30)
                await prices.refresh(cfg.league, 0)
                if not prices.items:
                    raise RuntimeError(prices.errors[0] if prices.errors else "không tải được giá")
            try:
                got = await asyncio.get_running_loop().run_in_executor(self._pool, self._from_memory, cfg, prices)
            except GameMemError as e:
                raise RuntimeError(f"không đọc được bộ nhớ game – {e}") from e
            found = got["found"]
            if found:
                self._send(op="show", width=got["width"], seconds=cfg.ground_seconds, font=cfg.ground_font, tags=got["tags"])
            else:
                self._status(cfg, "Không thấy món nào có giá", 1.5)
            self.last = {"at": time.time(), "took": time.time() - started, "error": "", "title": got["title"],
                         "found": [{k: f[k] for k in ("name", "text", "hot")} for f in found]}
        except Exception as e:  # noqa: BLE001
            log.exception("quét đồ rớt lỗi")
            self.last = {"at": time.time(), "took": time.time() - started, "error": str(e), "found": []}
            self._status(cfg, f"Lỗi: {e}")
        finally:
            self.running = False
        if time.time() - prices.loaded_at > 1800:       # quét bằng giá đang có, làm mới sau cho lần tới
            await prices.refresh(cfg.league)


def problems() -> list[str]:
    """Những gì còn thiếu để quét được; rỗng = sẵn sàng."""
    if IS_WIN:
        # mss (chụp màn hình) chỉ còn cho ảnh kiểm tra Atlas – thiếu thì không chặn phím quét giá
        out = [f"Thiếu thư viện Python {m}" for m in ("rapidfuzz",) if not importlib.util.find_spec(m)]
    elif sys.platform != "linux" or not os.environ.get("WAYLAND_DISPLAY"):
        return ["Chỉ chạy trên Windows, hoặc Linux + Wayland (poe2-tools phải được bật từ trong phiên desktop)"]
    else:
        out = [f"Thiếu thư viện Python {m}" for m in ("rapidfuzz",) if not importlib.util.find_spec(m)]
        if not shutil.which("grim") and not shutil.which("cosmic-screenshot"):
            out.append("Thiếu grim")
    try:
        r = subprocess.run(overlay_cmd() + ["--check"], capture_output=True, text=True, timeout=10, **NO_WINDOW)
        if r.returncode:
            out.append("Overlay: " + (r.stderr.strip().splitlines() or ["lỗi không rõ"])[-1])
    except (OSError, subprocess.TimeoutExpired) as e:
        out.append(f"Overlay: {e}")
    return out
