"""LƯU TRỮ – không còn được import. Cách cũ của phím quét giá (Super+D) trước 02/01/2027:
chụp màn hình → RapidOCR đọc tên đồ trên nhãn → tra PriceBook (poe2tools/ground.py) → vẽ giá cạnh nhãn;
đang mở hòm đồ / tab rương thì panels.py nhận từng ô bằng icon poe.ninja + OCR số lượng.
Đã thay bằng đọc bộ nhớ game (poe2tools/loot.py: snapshot, stash_tags, build) – nhanh hơn ~30 lần.

Các đoạn dưới đây được cắt nguyên từ poe2tools/ground.py; muốn dùng lại phải nối lại import
(PriceBook, price_text, money từ poe2tools.ground; panels từ archive/ocr/panels.py; capture từ poe2tools.osdep.screen)
và các cấu hình đã bỏ: ground_panels, ground_keep_scans, ground_scale. Phụ thuộc: rapidocr-onnxruntime, opencv-python.
"""
from __future__ import annotations

import json
import time

from poe2tools.config import CONFIG_DIR
from poe2tools.ground import log, money, price_text  # noqa: F401
from poe2tools.osdep.screen import capture  # noqa: F401

import panels  # noqa: F401  (archive/ocr/panels.py)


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



class OcrScan:
    """Các phương thức OCR cũ của GroundScanner (self._reader, self._book, self._icons, self._uniques, self._pool)."""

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

