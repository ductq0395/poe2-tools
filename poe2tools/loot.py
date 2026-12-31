"""Giá đồ rớt đọc thẳng nhãn đồ từ bộ nhớ game (gamemem.py) – không chụp màn hình, không OCR.

Chạy nền khi bật (loot_on), mỗi 1/loot_hz giây: lấy các nhãn đồ rớt đang hiện (chữ + vị trí trên màn hình),
tra giá poe.ninja bằng bảng giá của tab Đồ rớt (ground.PriceBook), gửi lớp "loot" cho overlay (giá bên phải nhãn).
Mặc định tắt. GGG cấm công cụ đọc bộ nhớ game – dùng là chấp nhận rủi ro bị khoá tài khoản.
"""
from __future__ import annotations

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor

import struct

from .gamemem import IGS_CAMERA, FullReader, GameMemError
from .ground import PriceBook, money, price_text

log = logging.getLogger("poe2tools.loot")


def unique_index(items: list[dict]) -> dict:
    """tên file ảnh (cuối URL icon poe.ninja) → các unique dùng ảnh đó (để lộ unique chưa identify)."""
    out = {}
    for it in items:
        if it.get("base") and it.get("icon") and it.get("div"):
            art = it["icon"].rsplit("/", 1)[-1].split("?")[0].rsplit(".", 1)[0]
            out.setdefault(art, []).append(it)
    return out


def value_of(ident: dict, book: PriceBook, uniques: dict, ex_rate: float):
    """(chữ hiện, div) cho 1 món theo danh tính đọc từ bộ nhớ."""
    if ident["rarity"] == 3 and ident["art"] in uniques:
        rows = sorted(uniques[ident["art"]], key=lambda r: r["div"])
        names = " / ".join(dict.fromkeys(r["name"] for r in rows))[:60]
        lo, hi = rows[0]["div"], rows[-1]["div"]
        txt = money((lo, lo * ex_rate)) if lo == hi else f"{money((lo, lo * ex_rate))} – {money((hi, hi * ex_rate))}"
        return f"{names}: {txt}", hi
    if ident["name"]:
        hit = book.lookup(ident["name"], guess=False)
        if hit:
            n = ident["stack"]
            div = hit["high"][0] * n
            return (f"{n}× " if n > 1 else "") + price_text({**hit, "low": (hit["low"][0] * n, hit["low"][1] * n),
                                                              "high": (div, hit["high"][1] * n)}), div
    return None, 0


def build(reader: FullReader, book: PriceBook, w: int, h: int, cfg, seconds: float, uniques: dict | None = None,
          ex_rate: float = 0, rewards: bool = False) -> tuple[dict | None, list]:
    a = reader.area()
    tags, found = [], []
    if rewards:
        for r in reader.reward_tiles(a["igs"], w, h):
            text, div = value_of(r, book, uniques or {}, ex_rate)
            if text and div >= cfg.loot_min_div:
                x, y, rw, rh = r["rect"]
                tags.append([x + rw / 2, y + rh / 2, text, div >= cfg.ground_hot_div, 14])
                found.append({"name": r["name"] or r["art"], "text": text, "hot": div >= cfg.ground_hot_div})
    if uniques is not None:                     # unique chưa identify trên đất: tên + giá trên đầu món
        c = reader.ptr(a["igs"] + IGS_CAMERA)
        raw = reader.rd(c + 0x190, 64) if c else b""
        cam = struct.unpack("<16f", raw) if len(raw) == 64 else None
        for e in reader.entities(a["area"]) if cam else []:
            if e.category != "item":
                continue
            it = reader.world_item(e)
            ident = reader._comp.get((e.addr, "#ident"))
            if ident is None and it:
                ident = reader.item_identity(it)
                reader._comp[(e.addr, "#ident")] = ident
            if not ident or ident["rarity"] != 3 or ident["identified"]:
                continue
            text, div = value_of(ident, book, uniques, ex_rate)
            if not text:
                continue
            x, y, z = e.world
            cw = x * cam[3] + y * cam[7] + z * cam[11] + cam[15]
            if cw <= 1e-4:
                continue
            sx = ((x * cam[0] + y * cam[4] + z * cam[8] + cam[12]) / cw / 2 + .5) * w
            sy = (.5 - (x * cam[1] + y * cam[5] + z * cam[9] + cam[13]) / cw / 2) * h
            if 0 < sx < w and 0 < sy < h:
                tags.append([sx, sy - 40, text, div >= cfg.ground_hot_div, 15])
                found.append({"name": ident["name"], "text": text, "hot": div >= cfg.ground_hot_div})
    for el, first, second in reader.ground_labels(a["igs"]) if cfg.loot_on else []:
        hit = book.lookup(first, second, guess=cfg.ground_guess)
        if not hit:
            continue
        div = hit["high"][0]
        if div < cfg.loot_min_div:
            continue
        rect = reader.ui_rect(el, w, h)
        if rect is None:
            continue
        x, y, rw, rh = rect
        if not (-50 < x < w and -50 < y < h):
            continue
        text = price_text(hit)
        hot = div >= cfg.ground_hot_div
        tags.append([x + rw, y + rh / 2, text, hot])
        found.append({"name": first, "text": text, "hot": hot})
    if not tags:
        return None, found
    return {"op": "show", "layer": "loot", "width": w, "seconds": seconds, "font": cfg.ground_font,
            "tags": tags}, found


class Loot:
    def __init__(self, cfg_get, prices_get, send, size_get):
        self.cfg_get, self.prices_get, self.send, self.size_get = cfg_get, prices_get, send, size_get
        self.reader = FullReader()
        self.status, self.error = "tắt", ""
        self.found: list = []
        self._book, self._book_at, self._uniques = None, None, {}
        self._rewards_at, self._reward_tags = 0.0, []
        self._shown = False
        self._task = None
        self._pool = ThreadPoolExecutor(1, "loot")

    def start(self):
        self._task = asyncio.get_running_loop().create_task(self._loop())

    async def _loop(self):
        loop = asyncio.get_running_loop()
        while True:
            cfg = self.cfg_get()
            if not (cfg.loot_on or cfg.loot_uniques or cfg.loot_rewards):
                self._hide()
                self.status = "tắt"
                await asyncio.sleep(1)
                continue
            t0 = time.time()
            period = 1 / max(1, min(20, cfg.loot_hz))
            msg = None
            try:
                prices = self.prices_get()
                if prices.league != cfg.league or not prices.items:
                    self.status = "đang tải giá…"
                    await prices.refresh(cfg.league, 0)
                rate = prices.rates.get("exalted") or 0
                if self._book is None or self._book_at != prices.loaded_at:
                    self._book = PriceBook(prices.items, rate)
                    self._uniques = unique_index(prices.items)
                    self._book_at = prices.loaded_at
                w, h = await loop.run_in_executor(self._pool, self.size_get)
                rewards = cfg.loot_rewards and time.time() - self._rewards_at > 1      # dò cửa sổ thưởng 1 lần/giây
                if rewards:
                    self._rewards_at = time.time()
                msg, found = await loop.run_in_executor(
                    self._pool, build, self.reader, self._book, w, h, cfg, period * 6 + 0.5,
                    self._uniques if cfg.loot_uniques else None, rate, rewards)
                if rewards:
                    self._reward_tags = [t for t in (msg or {}).get("tags", []) if len(t) > 4 and t[4] == 14]
                elif self._reward_tags:                                         # giữ giá thưởng giữa 2 lần dò
                    msg = msg or {"op": "show", "layer": "loot", "width": w, "seconds": period * 6 + 0.5,
                                  "font": cfg.ground_font, "tags": []}
                    msg["tags"] = msg["tags"] + self._reward_tags
                self.found = found
                self.error = ""
            except GameMemError as e:
                self.error = str(e)
            except Exception as e:  # noqa: BLE001
                log.exception("giá đồ rớt lỗi")
                self.error = str(e)
                await asyncio.sleep(2)
            if msg is None:
                self._hide()
                self.status = "không có đồ có giá trên màn hình" if not self.error else "lỗi"
            else:
                self.send(**msg)
                self._shown = True
                self.status = f"{len(msg['tags'])} món có giá"
            await asyncio.sleep(max(0.03, period - (time.time() - t0)))

    def _hide(self):
        if self._shown:
            self.send(op="hide", layer="loot")
            self._shown = False

    def close(self):
        if self._task:
            self._task.cancel()
        self.reader.close()
        self._pool.shutdown(wait=False, cancel_futures=True)
