"""Mốc trên cả map, kể cả vùng chưa đi tới: client có sẵn bố cục map (lưới ô địa hình + danh sách phòng)
ngay khi vào khu vực, trước khi server gửi quái / cửa ở gần. Port ý tưởng từ POE2Radar (MIT):
- Terrain (AreaInstance+0x940): +0x18 số ô (rộng, cao), +0x28 vector ô 0x38 byte; ô +0x08 → file .tdt
  (+0x08 đường dẫn, +0x28 → tên ngắn). Mỗi ô = 23×23 ô lưới.
- Đồ thị phòng (AreaInstance+0x4D8): vector đồ thị (bước 0x98), +0x58 vector phòng (bước 0x38):
  +0x00 → mô tả (+0x08 đường dẫn .arm), +0x08 ô nhỏ nhất (x, y), +0x10 ô lớn nhất.
- Luật đặt tên: data/radar_targets.json (POE2Radar) + vài luật riêng cho map endgame.
"""
from __future__ import annotations

import fnmatch
import json
import struct
from pathlib import Path

from .gamemem import canon

TERRAIN_AT, T_TILES, TILE_SIZE, CELL = 0x940, 0x18, 0x38, 23
AREA_GRAPHS, GRAPH_STRIDE, GRAPH_ROOMS, ROOM_STRIDE = 0x4D8, 0x98, 0x58, 0x38

# luật riêng (mẫu tên phòng, nhãn, số tối đa – 0 = không giới hạn) – áp sau catalog, cho map endgame
EXTRA_ROOMS = [
    ("*/rooms/unique/entrance*.arm", "Lối vào", 1),
    ("*/rooms/unique/exit*.arm", "Lối ra", 2),
    ("*checkpoint*.arm", "Checkpoint", 6),
    ("*/rooms/unique/boss*.arm", "Boss", 1),
    # nội dung league (vẽ hết, không giới hạn số): chỉ phòng nằm trong thư mục Leagues (tên tileset như Plaza/Rooms/Abyss là tường vực, không phải Abyss)
    ("*/leagues/*abyss*.arm", "Abyss", 0),
    ("*/leagues/*supplies*.arm", "Supplies", 0),
    ("*/leagues/stonecircle/*.arm", "Stone circle", 0),
    ("*/leagues/*breach*.arm", "Breach", 0),
    ("*/leagues/*ritual*.arm", "Ritual", 0),
    ("*/leagues/*expedition*.arm", "Expedition", 0),
    ("*/leagues/*delirium*.arm", "Delirium", 0),
    ("*/leagues/*strongbox*.arm", "Strongbox", 0),
    ("*/leagues/*shrine*.arm", "Shrine", 0),
    ("*/leagues/*essence*.arm", "Essence", 0),
]
COLORS = {"Boss": "#ff4040", "Boss Room": "#ff4040", "Lối ra": "#c070ff", "Lối vào": "#a0a0a0",
          "Checkpoint": "#00ccff", "Abyss": "#33cccc", "Supplies": "#ffcc00", "Ritual": "#ff3333",
          "Breach": "#b46cff", "Delirium": "#d8d8e8", "Expedition": "#cc8833"}
# thư mục league mà cả map dựng bằng nó (Hive Fortress / Hive Colony của Breach Stronghold = BreachTower):
# phòng, vật trang trí trong đó không phải content league nằm rải trong map → không đánh dấu
MAP_TILESETS = ("/leagues/breach/breachtower/",)


def map_tileset(path: str) -> bool:
    p = path.lower()
    return any(t in p for t in MAP_TILESETS)


# entity nội dung league client biết sẵn trên cả map (vd 5 altar Ritual = RitualRuneObject): mẫu → nhãn
LEAGUE_OBJECTS = [("/Leagues/Ritual/RitualRuneObject", "Ritual")]
LEAGUE_SKIP = ("Light", "Effect", "Interactable", "BloodPool")     # BloodPool: vũng máu trang trí cạnh altar Ritual


def league_objects(ents) -> list[dict]:
    """Mốc từ entity Metadata/Terrain/Leagues/… (có trong danh sách thức dù ở xa)."""
    out = []
    for e in ents:
        m = e.meta.split("@")[0]
        if "/Terrain/Leagues/" not in m or map_tileset(m):
            continue
        label = next((lab for pat, lab in LEAGUE_OBJECTS if pat in m), None)
        if label is None:
            if any(k in m.rsplit("/", 1)[-1] for k in LEAGUE_SKIP):
                continue
            label = m.split("/Terrain/Leagues/", 1)[1].split("/", 1)[0]
        g = e.grid
        if not any(o["label"] == label and abs(o["grid"][0] - g[0]) + abs(o["grid"][1] - g[1]) < 10 for o in out):
            out.append({"grid": (int(g[0]), int(g[1])), "label": label, "color": COLORS.get(label, "#ffd24a")})
    return out
NON_ARENA = ("bossentrance", "bosstransition", "boss_transition", "boss_side", "boss_door", "boss_exit", "bossman_exit")

_CAT = None


def _like(s: str, pat: str) -> bool:
    return fnmatch.fnmatchcase(s.lower(), pat.lower())


def _norm(p: str) -> str:
    p = (p or "").strip().split(":")[0]
    return p[:-5] + ".tdt" if p.lower().endswith(".tdtx") else p


def catalog():
    """{khu vực: [luật]}; luật = {pat, path (bool), rooms, label, n}."""
    global _CAT
    if _CAT is None:
        d = json.loads((Path(__file__).parent / "data" / "radar_targets.json").read_text())
        _CAT = {}
        for area, items in d.items():
            rules = []
            for it in items if isinstance(items, list) else []:
                if not isinstance(it, dict) or (it.get("TargetType") or "").lower() == "entity":
                    continue
                label = it.get("DisplayName") or it.get("Name")
                if not label:
                    continue
                for e in [it] + [x for x in it.get("Alternatives") or [] if isinstance(x, dict)]:
                    pat = _norm(e.get("Name") or "")
                    rooms = [r.strip() for r in it.get("Rooms") or [] if r and r.strip()]
                    if not pat or (pat == "*" and not rooms):
                        continue
                    rules.append({"pat": pat, "path": "/" in pat or pat.lower().endswith(".tdt"), "rooms": rooms,
                                  "label": label, "n": e.get("ExpectedCount", it.get("ExpectedCount", 0)) or 0})
            _CAT[area] = rules
    return _CAT


def rules_for(code: str) -> list:
    cat = catalog()
    out = list(cat.get(code, []))
    for area, rules in cat.items():
        if area not in ("*", code) and ("*" in area or "?" in area) and _like(code, area):
            out += rules
    return out + cat.get("*", [])


def match_tile(rules, path: str, short: str):
    p = _norm(path)
    for r in rules:
        if r["rooms"]:
            continue
        if r["path"]:
            if (_like(p, r["pat"]) if "*" in r["pat"] or "?" in r["pat"] else r["pat"].lower() in p.lower()):
                return r
        elif short and (_like(short, r["pat"]) if "*" in r["pat"] else short.lower() == r["pat"].lower()):
            return r
    return None


def match_room(rules, path: str):
    if "/rooms/overlays/" in path.lower():
        return None
    file = path.rsplit("/", 1)[-1].lower()
    for r in rules:
        if not r["rooms"]:
            continue
        if r["label"].lower() == "boss room" and any(k in file for k in NON_ARENA):
            continue
        if any(_like(path, rp) for rp in r["rooms"]):
            return r
    for pat, label, n in EXTRA_ROOMS:
        if "/leagues/" in pat and map_tileset(path):
            continue
        if label == "Boss" and any(k in file for k in NON_ARENA):
            continue
        if _like(path, pat):
            return {"label": label, "n": n}
    return None


def snap(walk, x0, y0, x1, y1):
    """Ô đi được gần tâm hình chữ nhật nhất (để mốc không rơi vào tường)."""
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    if walk is None:
        return cx, cy
    h, w = walk.shape
    for rad in range(0, 65):
        for dx in range(-rad, rad + 1):
            for dy in (-rad, rad) if abs(dx) != rad else range(-rad, rad + 1):
                x, y = cx + dx, cy + dy
                if x0 <= x <= x1 and y0 <= y <= y1 and 0 <= x < w and 0 <= y < h and walk[y, x]:
                    return x, y
    return None


def cluster(cells, gap=2):
    cells, out = set(cells), []
    while cells:
        stack, grp = [cells.pop()], []
        while stack:
            c = stack.pop()
            grp.append(c)
            near = [d for d in cells if abs(d[0] - c[0]) <= gap and abs(d[1] - c[1]) <= gap]
            for d in near:
                cells.discard(d)
            stack += near
        out.append(grp)
    return out


def read(reader, a: dict, walk) -> list[dict]:
    """[{grid, label, color}] cho khu vực hiện tại."""
    code, ai = a["code"], a["area"]
    rules = rules_for(code)
    marks = []                          # (nhãn, số tối đa, độ lớn, x0, y0, x1, y1)
    raw = reader.rd(ai + TERRAIN_AT + T_TILES, 40)
    if len(raw) == 40:
        tw, th, first, last, _end = struct.unpack("<qqQQQ", raw)
        if 0 < tw <= 4096 and 0 < th <= 4096 and canon(first) and last - first == tw * th * TILE_SIZE:
            data = reader.rd(first, last - first)
            seen, groups = {}, {}
            for i in range(len(data) // TILE_SIZE):
                tgt = struct.unpack_from("<Q", data, i * TILE_SIZE + 8)[0]
                if not canon(tgt):
                    continue
                if tgt not in seen:
                    det = reader.ptr(tgt + 0x28)
                    seen[tgt] = match_tile(rules, reader.stdwstr(tgt + 0x08), reader.stdwstr(det) if det else "")
                r = seen[tgt]
                if r:
                    groups.setdefault((r["label"], r["n"]), []).append((i % tw, i // tw))
            for (label, n), cells in groups.items():
                for g in cluster(cells):
                    xs, ys = [c[0] for c in g], [c[1] for c in g]
                    marks.append((label, n, len(g), min(xs) * CELL, min(ys) * CELL, (max(xs) + 1) * CELL - 1,
                                  (max(ys) + 1) * CELL - 1))
    g0, g1 = struct.unpack("<QQ", reader.rd(ai + AREA_GRAPHS, 16) or b"\0" * 16)
    if canon(g0) and g1 > g0 and (g1 - g0) % GRAPH_STRIDE == 0 and (g1 - g0) // GRAPH_STRIDE <= 64:
        rooms_seen = set()
        for gi in range((g1 - g0) // GRAPH_STRIDE):
            rf, rl = struct.unpack("<QQ", reader.rd(g0 + gi * GRAPH_STRIDE + GRAPH_ROOMS, 16))
            if not canon(rf) or rl <= rf or (rl - rf) % ROOM_STRIDE or (rl - rf) // ROOM_STRIDE > 4096:
                continue
            for k in range((rl - rf) // ROOM_STRIDE):
                room = rf + k * ROOM_STRIDE
                d = reader.ptr(room)
                path = reader.stdwstr(d + 0x08) if d else ""
                if not path.lower().endswith(".arm"):
                    continue
                x0, y0, x1, y1 = struct.unpack("<4i", reader.rd(room + 0x08, 16))
                if x0 < 0 or y0 < 0 or x1 < x0 or y1 < y0 or (path, x0, y0) in rooms_seen:
                    continue
                rooms_seen.add((path, x0, y0))
                r = match_room(rules, path)
                if r:
                    marks.append((r["label"], r["n"], (x1 - x0 + 1) * (y1 - y0 + 1), x0 * CELL, y0 * CELL,
                                  (x1 + 1) * CELL - 1, (y1 + 1) * CELL - 1))
    out, per = [], {}
    for label, n, size, x0, y0, x1, y1 in sorted(marks, key=lambda m: -m[2]):
        if n and per.get(label, 0) >= n:
            continue
        pt = snap(walk, x0, y0, x1, y1)
        if pt is None or any(o["label"] == label and abs(o["grid"][0] - pt[0]) + abs(o["grid"][1] - pt[1]) < 40 for o in out):
            continue
        per[label] = per.get(label, 0) + 1
        out.append({"grid": pt, "label": label, "color": COLORS.get(label, "#ffd24a")})
    return out
