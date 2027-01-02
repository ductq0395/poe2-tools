"""Giá đồ rớt đọc thẳng nhãn đồ từ bộ nhớ game (gamemem.py) – không chụp màn hình, không OCR.

Chạy nền khi bật (loot_on), mỗi 1/loot_hz giây: lấy các nhãn đồ rớt đang hiện (chữ + vị trí trên màn hình),
tra giá poe.ninja bằng bảng giá của tab Đồ rớt (ground.PriceBook), gửi lớp "loot" cho overlay (giá bên phải nhãn).
Mặc định tắt. GGG cấm công cụ đọc bộ nhớ game – dùng là chấp nhận rủi ro bị khoá tài khoản.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import time
from concurrent.futures import ThreadPoolExecutor

import struct

from .gamemem import IGS_CAMERA, FullReader, GameMemError, is_safe_zone
from .ground import PriceBook, money, price_text

PRICE_MAX_AGE = 1800        # giây: poe.ninja cập nhật ~30 phút một lần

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


def slot_value(ident: dict, book: PriceBook, uniques: dict, ex_rate: float):
    """Giá 1 ô đồ: (chữ ngắn trên ô, tên, div thấp, div cao, chắc chắn) hoặc None."""
    if ident["rarity"] == 3:
        rows = sorted(uniques.get(ident["art"], []), key=lambda r: r["div"])
        rows = [r for r in rows if r.get("base") == ident["name"]] or rows    # cùng hình: base thường / Runemastered…
        if not rows:
            return None
        names = list(dict.fromkeys(r["name"] for r in rows))
        lo, hi = rows[0]["div"], rows[-1]["div"]
        short = money((lo, lo * ex_rate)) if lo == hi else f"? {money((lo, lo * ex_rate))}–{money((hi, hi * ex_rate))}"
        return short, " / ".join(names)[:60], lo, hi, lo == hi
    if not ident["name"]:
        return None
    hit = book.lookup(ident["name"], guess=False)
    if not hit:
        return None
    n = ident["stack"]
    lo, hi = hit["low"][0] * n, hit["high"][0] * n
    return money((hi, hi * ex_rate)), (f"{n} × " if n > 1 else "") + ident["name"], lo, hi, True


def stash_tags(reader: FullReader, book: PriceBook, uniques: dict, ex_rate: float, w: int, h: int,
               cfg, skip: list = ()) -> tuple[list, list]:
    """Hòm đồ / tab rương / trang bị đang mở: giá dưới mỗi ô + tổng mỗi trang (cách cũ quét ảnh: archive/ocr/panels.py).
    skip: điểm (x, y) của giá phần thưởng đã vẽ → bỏ trang chứa chúng (khỏi hiện 2 lần)."""
    tags, found = [], []
    for pg in reader.stash_pages(reader.area()["igs"], w, h):
        px, py, pw, ph = pg["rect"] or (0, 0, 0, 0)
        if pw >= .9 * w and ph >= .9 * h:           # HUD (flask / charm) – không phải cửa sổ đồ
            continue
        if any(px <= x <= px + pw and py <= y <= py + ph for x, y in skip):
            continue
        priced = []
        for it in pg["items"]:
            if not it["rect"]:
                continue
            v = slot_value(it, book, uniques, ex_rate)
            if v and v[3] >= cfg.loot_min_div:
                priced.append((it["rect"], *v))
        if not priced:
            continue
        total = sum(lo for *_, lo, hi, sure in priced if sure)
        cell = min(r[3] for r, *_ in priced)
        top = min(r[1] for r, *_ in priced)
        left = min(r[0] for r, *_ in priced)
        right = max(r[0] + r[2] for r, *_ in priced)
        title = f"Tổng: {money((total, total * ex_rate))}"
        tags.append([(left + right) / 2, max(20, top - cell * .3), title, total >= cfg.ground_hot_div, max(12, cell * .30)])
        for (x, y, rw, rh), short, name, lo, hi, sure in sorted(priced, key=lambda p: -p[4]):
            hot = sure and hi >= cfg.ground_hot_div
            tags.append([x + rw / 2, y + rh - cell * .16, short, hot, max(10, cell * .19)])
            found.append({"name": name, "text": short, "hot": hot})
    return tags, found


def build(reader: FullReader, book: PriceBook, w: int, h: int, cfg, seconds: float, uniques: dict | None = None,
          ex_rate: float = 0, rewards: bool = False) -> tuple[dict | None, list]:
    a = reader.area()
    tags, found = [], []
    safe = is_safe_zone(a["code"])              # hideout / town: bỏ nhãn đồ rớt (giá hòm đồ vẫn chạy riêng)
    if safe:
        uniques = None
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
    for el, first, second in reader.ground_labels(a["igs"]) if cfg.loot_on and not safe else []:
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


def snapshot(reader: FullReader, book: PriceBook, uniques: dict, ex_rate: float, w: int, h: int, cfg) -> tuple[list, list]:
    """Phím quét (Super+D) đọc bộ nhớ 1 lần: hòm đồ / tab rương đang mở + thưởng + đồ rớt + unique chưa identify.
    Dùng ngưỡng của tab Đồ rớt (ground_min_ex) thay cho ngưỡng nhãn tự động. (tags, found) cho overlay."""
    c = copy.copy(cfg)
    c.loot_on, c.loot_min_div = True, (cfg.ground_min_ex / ex_rate) if ex_rate else 0
    tags, found = stash_tags(reader, book, uniques, ex_rate, w, h, c)
    msg, more = build(reader, book, w, h, c, 0, uniques, ex_rate, rewards=True)
    rt, rf = recipe_tags(reader, book, w, h, c)
    return tags + (msg["tags"] if msg else []) + rt, found + more + rf


def recipe_tags(reader: FullReader, book: PriceBook, w: int, h: int, cfg) -> tuple[list, list]:
    """Bảng ghép rune (Expedition): giá phần thưởng cạnh từng dòng đang thấy (đã nhân số lượng)."""
    tags, found = [], []
    for text, (x, y, rw, rh) in reader.recipes(reader.area()["igs"], w, h):
        hit = book.lookup(text, guess=False)
        if not hit or hit["high"][0] < cfg.loot_min_div:
            continue
        price = price_text(hit)
        hot = hit["high"][0] >= cfg.ground_hot_div
        tags.append([x + rw, y + rh / 2, price, hot])
        found.append({"name": text, "text": price, "hot": hot})
    return tags, found


class Loot:
    def __init__(self, cfg_get, prices_get, send, size_get):
        self.cfg_get, self.prices_get, self.send, self.size_get = cfg_get, prices_get, send, size_get
        self.reader = FullReader()
        self.status, self.error = "tắt", ""
        self.found: list = []
        self._book, self._book_at, self._uniques = None, None, {}
        self._rewards_at, self._reward_tags = 0.0, []
        self._stash_at, self._stash_tags, self._stash_found = 0.0, [], []
        self._shown = False
        self._task = None
        self._price_task = None             # làm mới bảng giá trong nền (PRICE_MAX_AGE)
        self._pool = ThreadPoolExecutor(1, "loot")

    @staticmethod
    async def _refresh_prices(prices, league):
        try:
            await prices.refresh(league, PRICE_MAX_AGE)
        except Exception:  # noqa: BLE001
            log.exception("làm mới giá lỗi")

    def start(self):
        self._task = asyncio.get_running_loop().create_task(self._loop())

    async def _loop(self):
        loop = asyncio.get_running_loop()
        while True:
            cfg = self.cfg_get()
            if not (cfg.loot_on or cfg.loot_uniques or cfg.loot_rewards or cfg.loot_stash):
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
                elif time.time() - prices.loaded_at > PRICE_MAX_AGE and (self._price_task is None or self._price_task.done()):
                    # tải trong nền, overlay vẫn vẽ bằng giá cũ; xong thì _book_at đổi → dựng lại PriceBook
                    self._price_task = loop.create_task(self._refresh_prices(prices, cfg.league))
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
                if cfg.loot_stash and time.time() - self._stash_at > 0.5:          # hòm đồ / tab rương 2 lần/giây
                    self._stash_at = time.time()
                    skip = [(t[0], t[1]) for t in self._reward_tags]
                    self._stash_tags, self._stash_found = await loop.run_in_executor(
                        self._pool, stash_tags, self.reader, self._book, self._uniques, rate, w, h, cfg, skip)
                elif not cfg.loot_stash:
                    self._stash_tags, self._stash_found = [], []
                if self._stash_tags:
                    msg = msg or {"op": "show", "layer": "loot", "width": w, "seconds": period * 6 + 0.5,
                                  "font": cfg.ground_font, "tags": []}
                    msg["tags"] = msg["tags"] + self._stash_tags
                self.found = self._stash_found + found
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
