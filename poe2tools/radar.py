"""Radar trên map lớn (phím Tab): địa hình, quái, rương, cửa ra, POI… đọc từ bộ nhớ game (gamemem.py), vẽ bằng overlay.py.

Chạy nền khi bật (radar_on), mỗi 1/radar_hz giây: map lớn mở thì gửi lớp "radar" cho overlay, đóng thì gỡ.
Phép chiếu (theo POE2Radar, camera nghiêng 38.7°): tâm = giữa màn + Shift + (0, -20); tỉ lệ = Zoom × cao/677;
  màn = tâm + tỉ lệ × ((dx − dy)·cos, (dz − (dx + dy))·sin), d = ô lưới mục tiêu − ô lưới người chơi.
Mọi thứ mặc định tắt. GGG cấm công cụ đọc bộ nhớ game – dùng là chấp nhận rủi ro bị khoá tài khoản.
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import struct

from . import landmarks as landmarks_mod
from .gamemem import IGS_CAMERA, WORLD_TO_GRID, GameMemError, WorldReader, is_safe_zone

log = logging.getLogger("poe2tools.radar")

COS, SIN = math.cos(math.radians(38.7)), math.sin(math.radians(38.7))
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())

# loại hiển thị: tên, mặc định tắt
SHOW = {
    "terrain":    "Địa hình (vùng đi được)",
    "landmarks":  "Mốc cả map, kể cả chỗ chưa đi: phòng boss, lối ra/vào, checkpoint, abyss, supplies…",
    "monsters":   "Quái thường / magic",
    "rares":      "Quái rare / unique",
    "chests":     "Rương chưa mở",
    "transitions": "Cửa ra / chuyển khu",
    "pois":       "POI (icon minimap: waypoint, checkpoint, league mechanic…)",
    "npcs":       "NPC",
    "players":    "Người chơi khác",
    "watched":    "Vật đánh dấu: waypoint, checkpoint, strongbox, shrine, ritual, expedition, abyss…",
    "hide_done":  "Ẩn content đã ăn xong (altar Ritual, shrine, strongbox, Breach…) – nhớ theo từng map, cả khi đã đi xa",
    "threats":    "Quái có mod nguy hiểm (theo danh sách mod bạn nhập)",
    "hpbars":     "Thanh máu trên đầu quái magic / rare / unique (cả khi đóng map)",
}
# vật đánh dấu theo metadata (danh sách mặc định của POE2Radar): mẫu, nhãn, màu
WATCHED = [
    ("MiscellaneousObjects/Waypoint", "Waypoint", "#00ffff"),
    ("MiscellaneousObjects/Checkpoint", "Checkpoint", "#00ccff"),
    ("MiscellaneousObjects/Stash", "Stash", "#ffcc00"),
    ("QuestChests", "Quest Chest", "#ff9900"),
    ("QuestObjects", "Quest Object", "#ffff00"),
    ("ReforgingBench", "Reforging Bench", "#ff66cc"),
    ("StrongBoxes", "Strongbox", "#ff9933"),
    ("Shrine", "Shrine", "#99ff99"),
    ("LeagueRitual", "Ritual", "#ff3333"),
    ("RitualRuneInteractable", "Ritual", "#ff3333"),
    ("Expedition2/Expedition2Encounter", "Expedition", "#cc8833"),
    ("AbyssJumpInteractable", "Abyss Crack", "#33cccc"),
    ("Breach", "Breach", "#b46cff"),
    ("Delirium", "Delirium", "#d8d8e8"),
]


def watched(meta: str):
    """(nhãn, màu) nếu entity là vật đánh dấu. Bỏ quái / daemon: buff shrine gắn vào nhân vật
    (Monsters/Daemon/Shrines/ShrineColdDaemonPlayer), quái của Ritual (Monsters/LeagueRitual/…) – không thì nhãn chạy theo người.
    Bỏ cả vật dựng map Breach Stronghold (BreachTower_ArmBlockage…): cả map là Breach, không phải 1 Breach."""
    if "/Monsters/" in meta or "/Daemon" in meta or landmarks_mod.map_tileset(meta):
        return None
    return next(((lab, col) for pat, lab, col in WATCHED if pat in meta), None)


def threat_rules(text: str) -> list[list[str]]:
    """"Aura+Cold, Proximity" → [["aura", "cold"], ["proximity"]]: dấu phẩy = hoặc, dấu + = phải có hết."""
    return [[t.strip().lower() for t in alt.split("+") if t.strip()] for alt in (text or "").split(",") if alt.strip()]


def threat_match(mods: tuple, rules) -> str:
    for terms in rules:
        hit = [next((m for m in mods if t in m.lower()), None) for t in terms]
        if all(hit):
            return "+".join(dict.fromkeys(hit))
    return ""
RARITY_COLOR = {0: "#e05050", 1: "#6aa0ff", 2: "#ffe14a", 3: "#ff8c1a"}


def default_show() -> dict:
    return {k: k == "hide_done" for k in SHOW}         # chỉ "ẩn content đã xong" bật sẵn


# nhãn mốc (landmarks) ↔ nhãn vật đánh dấu cùng một loại content
SAME_KIND = {"Abyss Crack": "Abyss"}
DONE_RADIUS = 40            # ô lưới: mốc cách chỗ đã xong ít hơn thế thì coi là cùng một content
DONE_KEEP = 8               # nhớ chỗ đã xong của ngần này lần vào map gần nhất


def done_spots(reader, a: dict) -> list:
    """[(nhãn, ô)] content đã ăn trong lần vào map này. Entity chỉ có khi đứng gần nên phải nhớ lại."""
    key = (a["area"], a["seq"])
    book = reader.__dict__.setdefault("_done", {})
    spots = book.setdefault(key, [])
    while len(book) > DONE_KEEP:
        book.pop(next(iter(book)))
    for e in reader.entities(a["area"]):
        if e.category in ("monster", "player"):
            continue
        lab = (watched(e.meta) or (None,))[0]
        if lab in (None, "Waypoint", "Checkpoint", "Stash") or not reader.content_done(e):
            continue
        lab, g = SAME_KIND.get(lab, lab), (int(e.grid[0]), int(e.grid[1]))
        if not any(l == lab and abs(sg[0] - g[0]) + abs(sg[1] - g[1]) < 10 for l, sg in spots):
            spots.append((lab, g))
    return spots


def is_done(spots, label: str, g) -> bool:
    label = SAME_KIND.get(label, label)
    return any(l == label and abs(sg[0] - g[0]) + abs(sg[1] - g[1]) < DONE_RADIUS for l, sg in spots)


# mốc chỉ có trong nền đất (tile), không có cờ "đã xong": đứng trong bán kính (ô) của mốc mà quanh đó
# không còn entity nào của content (vật kích hoạt, quái…) thì coi như đã đóng. Breach đóng xong biến mất hết.
VANISH = {"Breach": 50}
VANISH_NEAR = 150           # ô: entity cách mốc ít hơn thế vẫn tính là content còn sống


def vanished(reader, a: dict, spots: list, lms: list, pg) -> None:
    """Thêm vào spots các mốc VANISH đã đứng tới mà không còn entity nào (nhớ theo lần vào map như done_spots)."""
    ents = None
    for lm in lms:
        lab, g = lm["label"], lm["grid"]
        if lab not in VANISH or abs(g[0] - pg[0]) + abs(g[1] - pg[1]) > VANISH[lab] or is_done(spots, lab, g):
            continue
        if ents is None:
            ents = [(e.meta, e.grid) for e in reader.entities(a["area"])
                    if "/Terrain/" not in e.meta and "/Effects/" not in e.meta]
        key = lab.lower()
        if not any(key in m.lower() and abs(eg[0] - g[0]) + abs(eg[1] - g[1]) < VANISH_NEAR for m, eg in ents):
            spots.append((lab, (int(g[0]), int(g[1]))))
            log.info("%s tại %s: không còn entity nào quanh mốc – coi như đã đóng", lab, g)


def project(g, player, z, pz, center, scale):
    dx, dy = g[0] - player[0], g[1] - player[1]
    dz = (z - pz) / WORLD_TO_GRID
    return center[0] + scale * (dx - dy) * COS, center[1] + scale * (dz - (dx + dy)) * SIN


def terrain_png(walk, area_id: int) -> str:
    """Ảnh địa hình RGBA (mỗi pixel = 1 ô lưới): trong xanh xám mờ, mép sáng. Lưu 1 lần mỗi khu vực."""
    import cv2
    import numpy as np
    path = RUNTIME / f"poe2-radar-{area_id:x}.png"
    if path.exists():
        return str(path)
    for old in RUNTIME.glob("poe2-radar-*.png"):
        old.unlink(missing_ok=True)
    w = (walk > 0).astype(np.uint8)
    edge = w - cv2.erode(w, np.ones((3, 3), np.uint8))
    img = np.zeros(w.shape + (4,), np.uint8)              # BGRA
    img[w > 0] = (150, 120, 90, 110)
    img[edge > 0] = (255, 230, 180, 255)
    cv2.imwrite(str(path), img)
    path.chmod(0o600)
    return str(path)


def build(reader: WorldReader, show: dict, w: int, h: int, seconds: float, threats: str = "",
          seen_mods: dict | None = None) -> dict | None:
    """Tin nhắn overlay lớp radar, None khi map lớn đóng / không ở trong game."""
    a = reader.area()
    if is_safe_zone(a["code"]):                     # hideout / town: không vẽ gì
        return {"empty": True, "map": False, "safe": True}
    if seen_mods is not None and getattr(reader, "_mods_seq", None) != (a["area"], a["seq"]):
        seen_mods.clear()                           # mod đã gặp tính theo từng khu vực
        reader._mods_seq = (a["area"], a["seq"])
    m = reader.large_map(a)
    bars = bool(show.get("hpbars"))
    if m is None and not bars:
        return None
    p = reader.player(a["area"])
    pw = reader.world(p) if p else None
    if pw is None:
        return None
    pg = (pw[0] / WORLD_TO_GRID, pw[1] / WORLD_TO_GRID)
    msg = {"op": "show", "layer": "radar", "width": w, "seconds": seconds, "dots": [], "bars": [], "font": 18}
    cam = None
    if bars:
        c = reader.ptr(a["igs"] + IGS_CAMERA)
        raw = reader.rd(c + 0x190, 64) if c else b""
        cam = struct.unpack("<16f", raw) if len(raw) == 64 else None
    if m is None:                       # map đóng: chỉ thanh máu
        show = {"hpbars": True}
        center, scale = (0, 0), 0
    else:
        center = (w / 2 + m["shift"][0], h / 2 + m["shift"][1] - 20)
        scale = m["zoom"] * h / 677
    if show.get("terrain"):
        walk = reader.terrain(a)
        if walk is not None:
            s = scale
            msg["image"] = {"path": terrain_png(walk, a["area"] ^ a["seq"]), "alpha": .55,
                            "matrix": [s * COS, -s * SIN, -s * COS, -s * SIN,
                                       center[0] - s * COS * (pg[0] - pg[1]), center[1] + s * SIN * (pg[0] + pg[1])]}
    marked = []                         # (nhãn, ô) đã vẽ làm mốc → "vật đánh dấu" trùng chỗ thì bỏ
    spots = done_spots(reader, a) if show.get("hide_done") and m is not None else []
    if show.get("landmarks") and m is not None:
        key = (a["area"], a["seq"])
        cache = getattr(reader, "_landmarks", None)
        if not cache or cache[0] != key:
            cache = reader._landmarks = (key, landmarks_mod.read(reader, a, reader.terrain(a)))
        lms = cache[1] + landmarks_mod.league_objects(reader.entities(a["area"]))
        if show.get("hide_done"):
            vanished(reader, a, spots, lms, pg)
        for lm in lms:
            marked.append((lm["label"], lm["grid"]))
            if is_done(spots, lm["label"], lm["grid"]):
                continue
            x, y = project(lm["grid"], pg, pw[2], pw[2], center, scale)
            if -50 < x < w + 50 and -50 < y < h + 50:
                msg["dots"].append([round(x, 1), round(y, 1), 9, lm["color"], 2, lm["label"]])
    want = {k for k, v in show.items() if v and k not in ("terrain", "hpbars", "landmarks", "hide_done")}
    rules = threat_rules(threats) if "threats" in want else []
    if want or cam:
        for e in reader.entities(a["area"]):
            if e.addr == p:
                continue
            c, dot = e.category, None
            if c == "monster" and (want & {"monsters", "rares", "threats"} or cam):
                cur, _mx = reader.hp(e)
                if cur <= 0 or reader.reaction(e) & 0x7F == 1:
                    continue
                r = reader.rarity(e)
                if cam and r >= 1:
                    x, y, z = e.world
                    cw = x * cam[3] + y * cam[7] + z * cam[11] + cam[15]
                    if cw > 1e-4:
                        sx = ((x * cam[0] + y * cam[4] + z * cam[8] + cam[12]) / cw / 2 + .5) * w
                        sy = (.5 - (x * cam[1] + y * cam[5] + z * cam[9] + cam[13]) / cw / 2) * h
                        if 0 < sx < w and 0 < sy < h:
                            mx = max(1, _mx)
                            msg["bars"].append([round(sx, 1), round(sy - 110, 1), (50, 70, 90, 110)[r],
                                                round(min(1, cur / mx), 3), RARITY_COLOR[r]])
                if m is None:
                    continue
                hit = ""
                if r >= 1 and (rules or seen_mods is not None):
                    mods = reader.mods(e)
                    if seen_mods is not None:
                        for mname in mods:
                            seen_mods.setdefault(mname, set()).add(e.id)
                    hit = threat_match(mods, rules) if rules else ""
                if hit:
                    dot = [9, "#ff2020", 3, hit[:40]]
                elif (r >= 2 and "rares" in want) or (r < 2 and "monsters" in want):
                    dot = [(3, 4, 6, 7)[r], RARITY_COLOR[r], 2 if r == 3 else 0,
                           e.meta.rsplit("/", 1)[-1][:18] if r == 3 else None]
            elif c == "chest" and "chests" in want and not reader.chest_opened(e):
                r = reader.rarity(e)
                dot = [3 + r, ("#d8d8d8", "#6aa0ff", "#ffe14a", "#ff8c1a")[r], 1, None]
            elif c == "transition" and "transitions" in want:
                dot = [7, "#c070ff", 3, "cửa"]
            elif c == "npc" and "npcs" in want:
                dot = [4, "#60e070", 0, None]
            elif c == "player" and "players" in want:
                dot = [5, "#a0ffa0", 2, None]
            if dot is None and "watched" in want and c not in ("monster", "player"):
                hit = watched(e.meta)
                if hit:
                    lab, col = hit
                    g = e.grid
                    dup = any(l == lab and abs(mg[0] - g[0]) + abs(mg[1] - g[1]) < 15 for l, mg in marked)
                    if not dup and not reader.content_done(e):       # icon mờ / rương mở / shrine đã ăn
                        dot = [7, col, 2, lab]
            if dot is None and "pois" in want and c not in ("monster", "player"):
                poi, done = reader.icon(e)
                if poi and not done:
                    dot = [8, "#40e0e0", 3, e.meta.rsplit("/", 1)[-1][:22]]
            if dot:
                x, y = project(e.grid, pg, e.world[2], pw[2], center, scale)
                if -50 < x < w + 50 and -50 < y < h + 50:
                    msg["dots"].append([round(x, 1), round(y, 1), *dot])
    if not msg["dots"] and not msg["bars"] and "image" not in msg:
        return {"empty": True, "map": m is not None}
    return msg


class Radar:
    """Vòng chạy nền; đọc cfg mỗi vòng nên bật/tắt trong tab Radar ăn ngay."""

    def __init__(self, cfg_get, send, size_get):
        self.cfg_get, self.send, self.size_get = cfg_get, send, size_get
        self.reader = WorldReader()
        self.status, self.error = "tắt", ""
        self.stats: dict = {}
        self.seen_mods: dict = {}       # mod quái magic/rare/unique đã gặp trong khu vực (để chọn mod cảnh báo)
        self._shown = False
        self._task: asyncio.Task | None = None
        self._pool = ThreadPoolExecutor(1, "radar")

    def start(self):
        self._task = asyncio.get_running_loop().create_task(self._loop())

    async def _loop(self):
        loop = asyncio.get_running_loop()
        while True:
            cfg = self.cfg_get()
            show = {**default_show(), **(cfg.radar_show or {})}
            if not cfg.radar_on or not any(show.values()):
                self._hide()
                self.status = "tắt"
                await asyncio.sleep(1)
                continue
            t0 = time.time()
            period = 1 / max(1, min(30, cfg.radar_hz))
            try:
                w, h = await loop.run_in_executor(self._pool, self.size_get)
                msg = await loop.run_in_executor(self._pool, build, self.reader, show, w, h, period * 6 + 0.5,
                                                 cfg.radar_threats, self.seen_mods)
                if len(self.seen_mods) > 2000:
                    self.seen_mods.clear()
                self.error = ""
            except GameMemError as e:
                msg, self.error = None, str(e)
            except Exception as e:  # noqa: BLE001
                log.exception("radar lỗi")
                msg, self.error = None, str(e)
                await asyncio.sleep(2)
            if msg is None or msg.get("empty"):
                self._hide()
                self.status = ("lỗi" if self.error else "đang ở hideout / town – không vẽ" if msg and msg.get("safe") else
                               "map lớn đang mở, chưa có gì trong tầm để vẽ (bật Địa hình để thấy bản đồ)"
                               if msg and msg.get("map") else "chờ mở map lớn (Tab)")
            else:
                self.send(**msg)
                self._shown = True
                self.status = "đang vẽ"
                self.stats = {"chấm": len(msg["dots"]), "thanh máu": len(msg["bars"]),
                              "ms": round((time.time() - t0) * 1000)}
            await asyncio.sleep(max(0.02, period - (time.time() - t0)) if msg and not msg.get("empty") else 0.25)

    def _hide(self):
        if self._shown:
            self.send(op="hide", layer="radar")
            self._shown = False

    def close(self):
        if self._task:
            self._task.cancel()
        self.reader.close()
        self._pool.shutdown(wait=False, cancel_futures=True)
