"""Giá đồ rớt trên map: chụp màn hình → OCR tên đồ → giá poe.ninja → vẽ cạnh món (overlay.py).
Đang mở hòm đồ / tab rương thì hiện giá từng ô thay cho đồ rớt (panels.py).

Mỗi lần bấm phím quét đúng 1 lần. Không đọc bộ nhớ game, không gửi phím/chuột vào game.
Cần Linux + Wayland (COSMIC, sway, Hyprland) và extra "overlay" (rapidocr-onnxruntime, rapidfuzz).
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
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import panels
from .config import CONFIG_DIR

log = logging.getLogger("poe2tools.ground")
SYSTEM_PYTHON = "/usr/bin/python3"
OVERLAY = Path(__file__).with_name("overlay.py")
TIERS = ("lesser", "greater", "perfect", "ancient")


# ---------------- tra tên ----------------

def norm(text):
    text = re.sub(r"(?<!\d)0(?=[a-z])", "o", text.lower())  # OCR reads "Orb" as "0rb"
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


# ---------------- OCR ----------------

def merge_rows(lines):
    """Join OCR boxes that are pieces of the same label row."""
    out = []
    for x0, y0, x1, y1, text in sorted(lines, key=lambda b: b[0]):
        for i, (a0, b0, a1, b1, t) in enumerate(out):
            h = min(y1 - y0, b1 - b0)
            if abs((y0 + y1) - (b0 + b1)) / 2 < h * 0.35 and -h * 0.5 < x0 - a1 < h * 0.6:
                out[i] = (a0, min(y0, b0), max(x1, a1), max(y1, b1), f"{t} {text}")
                break
        else:
            out.append((x0, y0, x1, y1, text))
    return sorted(out, key=lambda b: b[1])


def line_below(line, lines):
    x0, _, x1, y1, _ = line
    h = y1 - line[1]
    for other in lines:
        if other is line:
            continue
        same_center = abs((other[0] + other[2]) - (x0 + x1)) / 2 < h * 1.5
        if same_center and -h * 0.4 < other[1] - y1 < h * 0.7:
            return other
    return None


class Reader:
    def __init__(self, scale=1.0):
        from rapidocr_onnxruntime import RapidOCR
        self.ocr = RapidOCR()
        self.scale = scale

    def lines(self, bgr):
        import cv2
        if self.scale != 1:
            bgr = cv2.resize(bgr, None, fx=self.scale, fy=self.scale,
                             interpolation=cv2.INTER_AREA)
        result, _ = self.ocr(bgr, use_cls=False)
        out = []
        for box, text, score in result or []:
            if float(score) < 0.5:
                continue
            xs = [p[0] / self.scale for p in box]
            ys = [p[1] / self.scale for p in box]
            out.append((min(xs), min(ys), max(xs), max(ys), text))
        return merge_rows(out)


def find_prices(lines, book, cfg):
    found, used = [], set()
    for line in lines:
        if id(line) in used:
            continue
        below = line_below(line, lines)
        hit = book.lookup(line[4], below[4] if below else "", cfg.ground_guess)
        if not hit:
            continue
        box = line[:4]
        # The row under a unique's name is its base type, not another item.
        if hit["two_lines"]:
            used.add(id(below))
            box = (min(box[0], below[0]), box[1], max(box[2], below[2]), below[3])
        div, ex = hit["high"]
        if ex and ex < cfg.ground_min_ex:
            continue
        found.append({"box": box, "text": price_text(hit), "name": hit["name"],
                      "hot": div >= cfg.ground_hot_div and not hit["unsure"]})
    return found


# ---------------- chụp màn hình ----------------
def capture():
    """Ảnh màn hình (BGR). COSMIC cần grim >= 1.5 (ext-image-copy-capture)."""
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


DEBUG_DIR = CONFIG_DIR / "last-scans"
KEEP = 3


def save_scan(image, info: dict) -> None:
    """Giữ KEEP lần quét gần nhất (ảnh màn hình + kết quả từng ô), chỉ trên máy này, để tìm lỗi nhận sai/thiếu."""
    import cv2
    try:
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        DEBUG_DIR.chmod(0o700)
        name = time.strftime("%Y%m%d-%H%M%S")
        cv2.imwrite(str(DEBUG_DIR / f"{name}.png"), image, [cv2.IMWRITE_PNG_COMPRESSION, 3])
        (DEBUG_DIR / f"{name}.json").write_text(json.dumps(info, ensure_ascii=False, indent=1))
        for ext in ("png", "json"):
            for old in sorted(DEBUG_DIR.glob(f"*.{ext}"))[:-KEEP]:
                old.unlink()
    except OSError as e:
        log.warning("không lưu được lần quét: %s", e)


# ---------------- hòm đồ / tab rương ----------------
def panel_tags(shown, ex_per_div: float, cfg) -> dict:
    tags, found, titles = [], [], []
    for title, items in shown:
        if not items:
            titles.append(f"{title}: không có món nào có giá")
            continue
        total = sum(i["low"] for i in items if i["sure"])
        cell = items[0]["box"][2]
        if title == "Favours":              # đây là hàng để mua → món đắt nhất có ích hơn tổng
            best = max(items, key=lambda i: i["low"])
            total = best["low"]
            titles.append(f"Đắt nhất: {best['name']} {money((total, total * ex_per_div))}")
        else:
            titles.append(f"{title}: {money((total, total * ex_per_div))}")
        top = min(i["box"][1] for i in items)
        left, right = min(i["box"][0] for i in items), max(i["box"][0] + i["size"][0] * cell for i in items)
        tags.append([(left + right) / 2, max(20, top - cell * .3), titles[-1], total >= cfg.ground_hot_div, cell * .30])
        for i in sorted(items, key=lambda i: -i["high"]):
            (x, y, c), (w, h) = i["box"], i["size"]
            lo, hi = money((i["low"], i["low"] * ex_per_div)), money((i["high"], i["high"] * ex_per_div))
            text = lo if i["sure"] else f"? {lo} – {hi}" if i["count"] else f"{hi}/cái"
            hot = i["sure"] and i["high"] >= cfg.ground_hot_div
            found.append({"name": f"{i['count'] or '?'} × {i['name']}", "text": text, "hot": hot})
            tags.append([x + w * c / 2, y + (h - .16) * c, lo if i["sure"] else f"? {hi}" if i["count"] else text, hot, c * .19])
    return {"tags": tags, "found": found, "title": " · ".join(titles)}


# ---------------- điều phối ----------------
def _low_priority():
    # nice theo thread; các thread OCR tạo từ đây thừa hưởng → game được ưu tiên CPU
    if sys.platform == "linux":
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)


class GroundScanner:
    def __init__(self):
        self.last: dict = {}            # {at, took, found:[{name, text, hot}], error}
        self.running = False
        self._child: subprocess.Popen | None = None
        self._reader: Reader | None = None
        self._book: PriceBook | None = None
        self._book_at = 0.0
        self._icons: panels.IconBook | None = None
        self._uniques: panels.UniqueBook | None = None
        self._pool = ThreadPoolExecutor(1, "ocr", initializer=_low_priority)

    # --- cửa sổ overlay
    def _send(self, **msg):
        if self._child is None or self._child.poll() is not None:
            self._child = subprocess.Popen([SYSTEM_PYTHON, "-I", str(OVERLAY)], stdin=subprocess.PIPE,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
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
    def _work(self, cfg, prices) -> dict:
        """{tags, width, found, title} – found/title cho tab Đồ rớt trên web."""
        image = capture()
        panels.trace.clear()
        got = self._read(cfg, prices, image)
        if cfg.ground_keep_scans:
            info = {"title": got["title"], "found": got["found"], "cells": list(panels.trace)}
            self._pool.submit(save_scan, image, info)       # ghi sau khi giá đã hiện
        return got

    def _read(self, cfg, prices, image) -> dict:
        if self._reader is None:
            self._reader = Reader()
        rate = prices.rates.get("exalted") or 0
        if self._book is None or self._book_at != prices.loaded_at:
            self._book, self._icons = PriceBook(prices.items, rate), None
            self._book_at = prices.loaded_at
        if cfg.ground_panels and not cfg.loot_stash:        # loot_stash: giá hòm đồ đã đọc từ bộ nhớ (loot.py)
            if self._icons is None:
                self._icons, self._uniques = panels.IconBook(prices.items), panels.UniqueBook(prices.items)
            shown = panels.scan(image, self._icons, self._uniques, self._reader.ocr)
            if shown:
                return {"width": image.shape[1], **panel_tags(shown, rate, cfg)}
        self._reader.scale = min(1.0, max(0.3, float(cfg.ground_scale)))
        found = find_prices(self._reader.lines(image), self._book, cfg)
        return {"width": image.shape[1], "title": "Đồ rớt", "found": found,
                "tags": [[f["box"][2], (f["box"][1] + f["box"][3]) / 2, f["text"], f["hot"]] for f in found]}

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
            if cfg.ground_panels and self._book_at != prices.loaded_at:
                if panels.missing_icons(prices.items) > 20:
                    self._status(cfg, "Đang tải icon (~10 MB, chỉ lần đầu)…", 60)
                await panels.fetch_icons(prices.items)
            started = time.time()
            self._send(op="hide")               # giá cũ không được lọt vào ảnh chụp
            await asyncio.sleep(0.08)
            got = await asyncio.get_running_loop().run_in_executor(self._pool, self._work, cfg, prices)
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
    if sys.platform != "linux" or not os.environ.get("WAYLAND_DISPLAY"):
        return ["Chỉ chạy trên Linux + Wayland, và poe2-tools phải được bật từ trong phiên desktop"]
    out = [f"Thiếu thư viện Python {m}" for m in ("rapidocr_onnxruntime", "rapidfuzz") if not importlib.util.find_spec(m)]
    if not shutil.which("grim") and not shutil.which("cosmic-screenshot"):
        out.append("Thiếu grim")
    try:
        r = subprocess.run([SYSTEM_PYTHON, "-I", str(OVERLAY), "--check"], capture_output=True, text=True, timeout=10)
        if r.returncode:
            out.append("Overlay: " + (r.stderr.strip().splitlines() or ["lỗi không rõ"])[-1])
    except (OSError, subprocess.TimeoutExpired) as e:
        out.append(f"Overlay: {e}")
    return out
