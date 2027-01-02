"""Chỉ hướng trên Atlas: đọc danh sách node từ bộ nhớ game (atlas_mem.py) → chọn mục tiêu → mũi tên (overlay.py).

Bấm phím (lệnh poe2-atlas) khi đang mở Atlas = bật chỉ đường: app đọc lại node mỗi atlas_interval giây trong
atlas_seconds giây, nên kéo Atlas thì vòng tròn/mũi tên chạy theo. Bấm lần nữa = tắt.
Mục tiêu đang trong màn hình thì khoanh tròn, ngoài màn hình thì mũi tên ở mép, kèm đường đi qua các node
(ít map phải chạy nhất, tính từ các node đã chạy). Đọc được cả node còn sương mù.

Toạ độ: node +0x100 là toạ độ canvas Atlas (game đã cộng phần kéo); màn hình = (canvas + 20) × cao/1600 × zoom × atlas_scale
+ (atlas_offset_x, atlas_offset_y) – theo POE2Radar; atlas_debug lưu ảnh kiểm tra ở ~/.config/poe2-tools/atlas-debug.jpg.
Node quá xa (phối cảnh làm toạ độ canvas vô nghĩa) thì lấy hướng theo ô lưới, nắn bằng các node gần màn hình.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor

from .atlas_mem import AtlasMemError, AtlasReader, hops, path
from .config import CONFIG_DIR

log = logging.getLogger("poe2tools.atlas")

DEBUG_IMG = CONFIG_DIR / "atlas-debug.jpg"
TOWER = re.compile(r"^Map(PrecursorTower|SwampTower|UniqueInitialTower)")


def _mech(name):
    return lambda n: name in n.mechanics


# loại mục tiêu: tên hiện, màu, mặc định (bật, số mũi tên), nhận dạng node, tính cả node đã chạy
KINDS = {
    "hideout":    ("Player Hideout", "#e8b84a", True, 1, lambda n: n.code.startswith("Hideout"), True),
    "tower":      ("Precursor Tower", "#7fb3ff", True, 1, lambda n: bool(TOWER.match(n.code)), False),
    "citadel":    ("Citadel", "#d98c4a", True, 3,
                   lambda n: "Citadel" in n.code and n.code != "MapUberBoss_JadeCitadel", False),
    # Matriarch / Patriarch Halls (cột sáng trên Atlas): boss rơi Origin Cradle / Origin Spark
    "origin":     ("Origin (Spark/Cradle)", "#ff8a3d", True, 2, lambda n: n.code.startswith("MapMothersoul"), False),
    # boss Ritual (King in the Mists): mở bằng "An Audience with the King"
    "crux":       ("Crux of Nothingness", "#c04040", True, 1, lambda n: n.code.startswith("RitualLeagueBoss"), False),
    # Breach Stronghold (mở bằng Breachstone): cụm Hive Colony ở giữa + 3 Hive Fortress → chỉ vào node giữa
    "stronghold": ("Breach Stronghold", "#d070ff", True, 1, lambda n: n.code == "ChayulaLeague_TowerBoss", False),
    "breach":     ("Breach", "#b46cff", True, 1, _mech("breach"), False),
    "castle":     ("Castle", "#e05050", False, 1, lambda n: n.code.startswith("Conquerors_Castle_"), False),
    "boss":       ("Boss (pinnacle)", "#ff6b6b", False, 1,
                   lambda n: "UberBoss" in n.code and ("Citadel" not in n.code or n.code == "MapUberBoss_JadeCitadel"),
                   False),
    "unique":     ("Unique map", "#ffa040", False, 1,
                   lambda n: n.code.startswith("MapUnique") and "Merchant" not in n.code and not TOWER.match(n.code),
                   False),
    "merchant":   ("Merchant", "#9fe0a0", False, 1, lambda n: "Merchant" in n.code, False),
    "outpost":    ("Recruitment Outpost", "#c0a0ff", False, 1,
                   lambda n: n.code == "Conquerors_Endgame_Recruit", False),
    "delirium":   ("Delirium", "#d8d8e8", False, 1, _mech("delirium"), False),
    "mirror":     ("Grand Mirror", "#b0b0b0", False, 1, lambda n: "map_delirium_has_giga_mirror" in n.stats, False),
    "ritual":     ("Ritual", "#e04848", False, 1, _mech("ritual"), False),
    "incursion":  ("Incursion", "#e0b040", False, 1, _mech("incursion"), False),
    "expedition": ("Expedition", "#8cc8ff", False, 1, _mech("expedition"), False),
    "abyss":      ("Abyss", "#a8e040", False, 1, _mech("abyss"), False),
    "essence":    ("Essence", "#60c8f0", False, 1, lambda n: "essence" in n.mechanics or "Essence" in n.headline,
                   False),
    "mapboss":    ("Map Boss", "#d0a060", False, 1, lambda n: "Map Boss" in n.headline, False),
}


def default_kinds() -> dict:
    return {k: {"on": v[2], "max": v[3]} for k, v in KINDS.items()}


def kinds_of(n) -> list[str]:
    return [k for k, v in KINDS.items() if v[4](n)]


# ---------------- hình học ----------------
class Projection:
    """canvas → pixel màn hình. Node quá xa thì dùng phép affine ô lưới → canvas (nắn từ node gần màn hình).

    Màn hình = (toạ độ canvas + nửa cỡ node) × cao/1600 × zoom × atlas_scale + offset; zoom = ScaleMul của node
    (+0x118, 0.85…1.25 khi lăn chuột). Affine làm trên toạ độ canvas nên đổi zoom không làm lệch node xa.
    """

    def __init__(self, nodes, w: int, h: int, cfg):
        import numpy as np
        self.w, self.h = w, h
        self.s = h / 1600 * cfg.atlas_scale
        self.ox, self.oy = cfg.atlas_offset_x, cfg.atlas_offset_y
        self.by_grid = {n.grid: n for n in nodes}
        self.zoom = next((n.zoom for n in nodes if 0.05 < n.zoom < 20), 1.0)
        self.half = next((n.w / 2 for n in nodes if 0 < n.w < 400), 20.0)
        near = [n for n in nodes if self._sane(self.raw(n))]
        self.affine, self.anchors, self.shift = None, [], (0.0, 0.0)
        if len(near) >= 6:
            cx, cy = w / 2, h / 2
            near.sort(key=lambda n: math.hypot(self.raw(n)[0] - cx, self.raw(n)[1] - cy))
            near = near[:60]
            # vài node gần tâm làm mốc: khi kéo / zoom giữa 2 lần đọc đầy đủ, node xa dịch theo độ dịch của mốc
            self.anchors = [(n, self.canvas(n)) for n in near[:8]]
            a = np.array([[n.grid[0], n.grid[1], 1] for n in near], float)
            b = np.array([self.canvas(n) for n in near], float)
            self.affine, *_ = np.linalg.lstsq(a, b, rcond=None)

    def canvas(self, n):
        return n.x + self.half, n.y + self.half

    def screen(self, cx, cy):
        k = self.s * self.zoom
        return cx * k + self.ox, cy * k + self.oy

    def raw(self, n):
        return self.screen(*self.canvas(n))

    def _sane(self, p) -> bool:
        return all(map(math.isfinite, p)) and -2 * self.w < p[0] < 3 * self.w and -2 * self.h < p[1] < 3 * self.h

    def __call__(self, n):
        p = self.raw(n)
        if self._sane(p) or self.affine is None:
            return p
        g = self.affine.T @ [n.grid[0], n.grid[1], 1]
        return self.screen(float(g[0]) + self.shift[0], float(g[1]) + self.shift[1])

    def watch(self, chosen) -> list:
        """Node cần đọc lại mỗi khung hình: mục tiêu, node trên đường đi, mốc."""
        seen, out = set(), []
        for n in [t["node"] for t in chosen] + [self.by_grid[g] for t in chosen for g in t["path"] if g in self.by_grid] \
                + [a[0] for a in self.anchors]:
            if n.el not in seen:
                seen.add(n.el)
                out.append(n)
        return out

    def moved(self):
        """Sau khi đọc lại toạ độ: độ dịch trung bình của mốc (cho node xa dùng phép affine)."""
        if self.anchors:
            self.zoom = self.anchors[0][0].zoom
        d = [(self.canvas(n)[0] - p[0], self.canvas(n)[1] - p[1]) for n, p in self.anchors]
        if d:
            self.shift = (sum(a for a, _ in d) / len(d), sum(b for _, b in d) / len(d))


def choose(nodes, edges, kinds: dict, proj: Projection) -> list[dict]:
    """Mục tiêu theo từng loại đang bật: ít map phải chạy nhất (BFS trên đường nối từ các node đã chạy), rồi gần tâm màn."""
    sources = [n.grid for n in nodes if n.completed or n.code.startswith("Hideout")]
    bfs = hops(edges, sources) if edges and sources else {"dist": {}, "prev": {}}
    out = []
    for kind, (name, color, _on, _max, match, done_ok) in KINDS.items():
        opt = kinds.get(kind) or {}
        if not opt.get("on") or int(opt.get("max", 0)) <= 0:
            continue
        cand = []
        for n in nodes:
            if not match(n) or (n.completed and not done_ok):
                continue
            px, py = proj(n)
            cand.append({"node": n, "kind": kind, "name": name, "color": color, "hops": bfs["dist"].get(n.grid),
                         "screen": math.hypot(px - proj.w / 2, py - proj.h / 2)})
        cand.sort(key=lambda t: (t["hops"] is None, t["hops"] or 0, t["screen"]))
        for t in cand[: int(opt["max"])]:
            t["path"] = path(bfs["prev"], t["node"].grid) if t["hops"] else [t["node"].grid]
            out.append(t)
    return out


def overlay_msg(chosen: list[dict], proj: Projection, seconds: float) -> dict:
    """Vòng tròn (mục tiêu trong màn), mũi tên ở mép (ngoài màn), đường đi qua các node. Toạ độ pixel màn hình."""
    w, h = proj.w, proj.h
    cx, cy = w / 2, h / 2
    x0, y0, x1, y1 = 110, round(h * 0.11), w - 110, round(h * 0.80)
    arrows, rings, lines = [], [], []
    for t in chosen:
        sx, sy = proj(t["node"])
        label = f"{t['name']} · {t['hops']} map" if t["hops"] else t["name"]
        pts = [proj(proj.by_grid[g]) for g in t["path"] if g in proj.by_grid]
        if len(pts) >= 2:
            lines.append([[[float(x), float(y)] for x, y in pts], t["color"]])
        if x0 <= sx <= x1 and y0 <= sy <= y1:
            rings.append([float(sx), float(sy), 34, t["color"], label])
            continue
        ang = math.atan2(sy - cy, sx - cx)
        k = min((x1 - cx) / math.cos(ang) if math.cos(ang) > 1e-6 else 1e9,
                (x0 - cx) / math.cos(ang) if math.cos(ang) < -1e-6 else 1e9,
                (y1 - cy) / math.sin(ang) if math.sin(ang) > 1e-6 else 1e9,
                (y0 - cy) / math.sin(ang) if math.sin(ang) < -1e-6 else 1e9)
        ax, ay = cx + k * math.cos(ang), cy + k * math.sin(ang)
        side = abs(ax - x0) < 1 or abs(ax - x1) < 1          # mép trái/phải: xếp chồng theo chiều dọc
        for _ in range(20):
            if not any(math.hypot(ax - b[0], ay - b[1]) < 64 for b in arrows):
                break
            if side:
                ay = ay + 64 if ay + 64 <= y1 else y0
            else:
                ax = ax + 160 if ax + 160 <= x1 else x0
        arrows.append([ax, ay, ang, t["color"], label])
    return {"op": "show", "width": w, "seconds": seconds, "tags": [], "arrows": arrows, "rings": rings, "lines": lines}


def save_debug(image, nodes, proj: Projection, chosen) -> None:
    """Ảnh màn hình + vị trí node tính ra (xanh lá) + mục tiêu (màu loại) để kiểm tra phép chiếu. Chỉ trên máy."""
    import cv2
    try:
        img = image.copy()
        for n in nodes:
            x, y = proj.raw(n)
            if -40 < x < proj.w + 40 and -40 < y < proj.h + 40:
                cv2.circle(img, (int(x), int(y)), 16, (80, 255, 80), 2)
                cv2.putText(img, n.name[:14], (int(x) + 18, int(y) + 5), 0, 0.5, (80, 255, 80), 1, cv2.LINE_AA)
        for t in chosen:
            x, y = proj(t["node"])
            c = t["color"].lstrip("#")
            cv2.circle(img, (int(x), int(y)), 28, tuple(int(c[i:i + 2], 16) for i in (4, 2, 0)), 4)
        DEBUG_IMG.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(DEBUG_IMG), img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    except Exception as e:  # noqa: BLE001
        log.warning("không lưu được ảnh kiểm tra Atlas: %s", e)


def debug_shot(capture, got) -> None:
    """Chụp + ghi ảnh kiểm tra ở luồng nền; lỗi (vd Windows thiếu mss) chỉ ghi log, không làm hỏng chỉ đường."""
    try:
        save_debug(capture(), got["nodes"], got["proj"], got["chosen"])
    except Exception as e:  # noqa: BLE001
        log.warning("không chụp được ảnh kiểm tra Atlas: %s", e)


# ---------------- điều phối ----------------
class AtlasScanner:
    """Bật/tắt chỉ đường. Dùng chung cửa sổ overlay với GroundScanner (send)."""

    def __init__(self, db, send):
        self.db, self.send = db, send
        self.size_get = None            # app gắn screen_size(): khỏi chụp màn hình chỉ để biết kích thước
        self.running = False
        self.status = ""
        self.last: dict = {}            # {at, nodes, edges, counts, targets, error}
        self.reader = AtlasReader()
        self._size = None               # (w, h) màn hình, lấy từ 1 ảnh chụp
        self._task: asyncio.Task | None = None
        self._pool = ThreadPoolExecutor(1, "atlas")

    def toggle(self, cfg, capture) -> bool:
        if self.running:
            self.running = False
            return False
        self.running = True
        self._task = asyncio.get_running_loop().create_task(self._loop(cfg, capture))
        return True

    def _say(self, cfg, text: str, seconds: float = 3):
        self.status = text
        self.send(op="show", tags=[[None, 40, text, False]], width=None, seconds=seconds, font=cfg.ground_font)

    def read(self, cfg) -> dict:
        """1 lần đọc: node, đường nối, mục tiêu đã chọn (không vẽ)."""
        nodes = self.reader.nodes()
        edges = self.reader.edges(nodes)
        w, h = self._size or (2560, 1440)
        proj = Projection(nodes, w, h, cfg)
        chosen = choose(nodes, edges, {**default_kinds(), **(cfg.atlas_kinds or {})}, proj)
        counts = {k: 0 for k in KINDS}
        for n in nodes:
            for k in kinds_of(n):
                if KINDS[k][5] or not n.completed:
                    counts[k] += 1
        self.last = {"at": time.time(), "nodes": len(nodes), "edges": len(edges), "counts": counts, "error": "",
                     "targets": [{"kind": t["kind"], "name": t["name"], "color": t["color"], "hops": t["hops"],
                                  "map": t["node"].name, "grid": list(t["node"].grid),
                                  "state": "đã chạy" if t["node"].completed else
                                           "mở được" if t["node"].accessible else "chưa mở",
                                  "content": [c for c in (t["node"].headline, *t["node"].mechanics) if c]}
                                 for t in chosen]}
        return {"nodes": nodes, "proj": proj, "chosen": chosen, "watch": proj.watch(chosen)}

    def frame(self, got) -> bool:
        """Giữa 2 lần đọc đầy đủ: chỉ đọc lại toạ độ các node đang vẽ (vài chục byte) → mũi tên chạy mượt khi kéo."""
        if not self.reader.positions(got["watch"]):
            return False
        got["proj"].moved()
        return True

    async def _loop(self, cfg, capture):
        loop = asyncio.get_running_loop()
        started, sent = time.time(), None
        debug = cfg.atlas_debug         # ảnh kiểm tra: chụp SAU khi mũi tên đã hiện, ở luồng khác
        try:
            if self._size is None:
                if self.size_get:
                    self._size = await loop.run_in_executor(self._pool, self.size_get)
                else:
                    shot = await loop.run_in_executor(self._pool, capture)
                    self._size = (shot.shape[1], shot.shape[0])
            misses = 0
            while self.running and time.time() - started < cfg.atlas_seconds:
                t0 = time.time()
                try:
                    got = await loop.run_in_executor(self._pool, self.read, cfg)
                    misses = 0
                except AtlasMemError as e:
                    misses += 1
                    self.last = {**self.last, "error": str(e)}
                    if misses * cfg.atlas_interval > 1.5:      # Atlas đóng hẳn (không phải đọc hụt 1 lần)
                        self._say(cfg, f"Atlas: {e}", 3)
                        sent = None
                        break
                    await asyncio.sleep(cfg.atlas_interval)
                    continue
                if not got["chosen"]:
                    self._say(cfg, "Atlas: không còn mục tiêu nào (loại đang bật)", 3)
                    sent = None
                    break
                # đọc đầy đủ (node, đường nối, chọn mục tiêu) mỗi atlas_interval giây; giữa các lần đó vẽ
                # atlas_fps khung/giây chỉ với toạ độ mới của node đang vẽ
                frame_dt = 1 / max(5.0, cfg.atlas_fps)
                while True:
                    f0 = time.time()
                    msg = overlay_msg(got["chosen"], got["proj"], max(1.0, cfg.atlas_interval * 4 + 1))
                    msg["font"], msg["layer"] = cfg.ground_font, "atlas"
                    key = (msg["arrows"], msg["rings"], msg["lines"])
                    if key != sent:
                        self.send(**msg)
                        sent = key
                        if debug:
                            debug = False
                            loop.run_in_executor(None, debug_shot, capture, got)
                    if not self.running or f0 + frame_dt - t0 >= cfg.atlas_interval:
                        break
                    await asyncio.sleep(max(0.0, frame_dt - (time.time() - f0)))
                    if not await loop.run_in_executor(self._pool, self.frame, got):
                        break
                self.status = f"chỉ {len(got['chosen'])} mục tiêu"
                await asyncio.sleep(max(0.0, cfg.atlas_interval - (time.time() - t0)))
        except Exception as e:  # noqa: BLE001
            log.exception("chỉ đường Atlas lỗi")
            self.last = {**self.last, "error": str(e)}
            self._say(cfg, f"Atlas lỗi: {e}", 5)
            sent = None
        finally:
            self.running = False
        if sent is not None:
            self.send(op="hide", layer="atlas")
            self.status = "đã tắt"

    def close(self):
        self.running = False
        self.reader.close()
        self._pool.shutdown(wait=False, cancel_futures=True)
