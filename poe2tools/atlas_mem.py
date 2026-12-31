"""Đọc Atlas từ bộ nhớ PoE2 (chỉ ĐỌC qua /proc/<pid>/mem, không ghi, không bấm hộ).

Cách lần ra dữ liệu port từ POE2Radar (MIT, xem THIRD_PARTY.md), offset đo lại trên bản Steam 31/12/2026:
  GameStates (AOB "48 39 2D ?? ?? ?? ?? 0F 85 …") → InGameState (+0x308 UiRoot) → World panel (21 con)
  → con 0 → con 6 = canvas Endgame. Node Atlas là các UiElement con của canvas, cùng 1 vtable.
  Node: +0x100 toạ độ trên canvas (float x, y; game đổi khi kéo Atlas), +0x320 dòng WorldAreas (mã, tên),
        +0x338 dòng EndgameMapAtlas (nội dung), +0x348 ô lưới (int x, y), +0x357 trạng thái (4 bit thấp).
  Nội dung: dòng +0x38 → nội dung chính (+0x30 tên hiện, vd "Powerful Map Boss");
            +0x48 số stat, +0x50 mảng (dòng stat, file) 16 byte → stat id "map_atlas_node_has_breach"…
  Đường nối: canvas +0x648 vector cạnh 20 byte {int; nguồn (x, y); đích (x, y)}.
Nội dung đọc được cả ở node còn sương mù. Offset lệch sau bản vá thì hàm dò sẽ báo lỗi, không đoán bừa.

Lưu ý: GGG cấm công cụ đọc bộ nhớ game – dùng là chấp nhận rủi ro bị khoá tài khoản.
"""
from __future__ import annotations

import struct
from collections import Counter, defaultdict, deque
from dataclasses import dataclass

from .gamemem import IGS_UIROOT, GameMem, GameMemError, canon as _canon, find_pid  # noqa: F401

# UiElement
SELF, CHILDREN, CHILDREN_END, PARENT = 0x08, 0x10, 0x18, 0xB8
RELPOS, SCALE, FLAGS, SIZE = 0x100, 0x118, 0x168, 0x270
VISIBLE_BIT = 0x0B
WORLD_PANEL_INDEX, WORLD_PANEL_CHILDREN = 23, 21
# node Atlas
N_WORLDAREA, N_CONTENT, N_GRID, N_STATE = 0x320, 0x338, 0x348, 0x357
EDGES_AT = (0x648, 0x5F8, 0x5F0, 0x5E8)     # vị trí vector cạnh đã gặp (mới nhất trước)
EDGE_STRIDE = 20
HAS = "map_atlas_node_has_"


AtlasMemError = GameMemError


@dataclass
class Node:
    el: int
    grid: tuple
    state: int
    code: str
    name: str
    x: float
    y: float
    w: float
    zoom: float
    visible: bool
    headline: str = ""
    mechanics: tuple = ()          # "breach", "delirium", … (từ stat map_atlas_node_has_*)
    stats: tuple = ()              # mọi stat id của node (để dò thêm loại mới)

    @property
    def completed(self) -> bool:
        return self.state & 3 == 3

    @property
    def accessible(self) -> bool:
        return self.state & 3 in (1, 2)

    def as_dict(self) -> dict:
        return {"grid": list(self.grid), "state": self.state, "code": self.code, "name": self.name,
                "x": self.x, "y": self.y, "headline": self.headline, "mechanics": list(self.mechanics),
                "completed": self.completed, "accessible": self.accessible}


class AtlasReader(GameMem):
    """Nhớ các con trỏ đã dò; tự dò lại khi game khởi động lại hoặc Atlas mở lại."""

    def __init__(self):
        super().__init__()
        self.vtable = 0            # vtable lớp node Atlas
        self.canvas = 0
        self.edges_at = 0
        self._tags: dict[int, tuple] = {}

    def on_attach(self):
        self.vtable = self.canvas = self.edges_at = 0
        self._tags.clear()

    _rd, _ptr, _u32, _wstr = GameMem.rd, GameMem.ptr, GameMem.u32, GameMem.wstr

    def _children(self, e: int) -> list[int]:
        a, b = self._ptr(e + CHILDREN), self._ptr(e + CHILDREN_END)
        if not a or b < a or (b - a) % 8 or (b - a) // 8 > 20000:
            return []
        raw = self._rd(a, b - a)
        return list(struct.unpack(f"<{len(raw) // 8}Q", raw))

    def _child(self, e: int, i: int) -> int:
        c = self._children(e) if e else []
        p = c[i] if i < len(c) else 0
        return p if _canon(p) and self._ptr(p + SELF) == p else 0

    def _visible(self, e: int) -> bool:
        for _ in range(16):
            if not e:
                break
            if not (self._u32(e + FLAGS) >> VISIBLE_BIT) & 1:
                return False
            p = self._ptr(e + PARENT)
            if p == e:
                break
            e = p
        return True

    # ---- dò
    def _endgame_canvas(self, ui: int) -> int:
        def ok(p):
            return p and len(self._children(p)) == WORLD_PANEL_CHILDREN and self._child(self._child(p, 0), 6)
        p = self._child(ui, WORLD_PANEL_INDEX)
        if not ok(p):
            p = next((q for i in range(min(len(self._children(ui)), 512)) if ok(q := self._child(ui, i))), 0)
        return self._child(self._child(p, 0), 6) if p else 0

    def _detect_nodes(self, canvas: int):
        seen, stack, byvt = set(), [canvas], defaultdict(list)
        while stack and len(seen) < 200000:
            e = stack.pop()
            if not _canon(e) or e in seen or self._ptr(e + SELF) != e:
                continue
            seen.add(e)
            vt = self._ptr(e)
            if vt:
                byvt[vt].append(e)
            stack += [c for c in self._children(e) if _canon(c)]
        best, bestn = 0, 0
        for vt, lst in byvt.items():
            if len(lst) < 50:
                continue
            coords, inr = set(), 0
            for e in lst:
                gx, gy = struct.unpack("<2i", self._rd(e + N_GRID, 8) or b"\0" * 8)
                if -512 <= gx <= 512 and -512 <= gy <= 512:
                    inr += 1
                    coords.add((gx, gy))
            if inr < len(lst) * 0.5 or len(coords) < 20 or len(coords) < inr * 0.5:
                continue
            if len(coords) > bestn:
                best, bestn = vt, len(coords)
        if not best:
            raise AtlasMemError("Không nhận ra node Atlas (bản vá mới đổi cấu trúc?)")
        self.vtable = best
        self.canvas = Counter(self._ptr(e + PARENT) for e in byvt[best]).most_common(1)[0][0]
        self.edges_at = 0
        self._tags.clear()

    # ---- nội dung node
    def _content(self, el: int) -> tuple:
        if el in self._tags:
            return self._tags[el]
        headline, stats = "", []
        row = self._ptr(el + N_CONTENT)
        if row:
            cr = self._ptr(row + 0x38)
            if cr:
                s = self._wstr(self._ptr(cr + 0x30)).strip()
                headline = s if 3 <= len(s) <= 64 else ""
            n = struct.unpack("<Q", self._rd(row + 0x48, 8) or b"\0" * 8)[0]
            arr = self._ptr(row + 0x50)
            if arr and 0 < n < 64:
                raw = self._rd(arr, n * 16)
                for i in range(len(raw) // 16):
                    sr = struct.unpack_from("<Q", raw, i * 16)[0]
                    s = self._wstr(self._ptr(sr), 80) if _canon(sr) else ""
                    if s.isascii() and len(s) > 3:
                        stats.append(s)
        mech = tuple(dict.fromkeys(s[len(HAS):] for s in stats if s.startswith(HAS)))
        out = (headline, mech, tuple(stats))
        self._tags[el] = out
        return out

    # ---- API
    def is_open(self) -> bool:
        self.attach()
        canvas = self._endgame_canvas(self._ptr(self.ingame() + IGS_UIROOT))
        return bool(canvas) and self._visible(canvas)

    def nodes(self) -> list[Node]:
        """Mọi node của Atlas đang mở (lỗi AtlasMemError nếu Atlas đóng / không đọc được)."""
        self.attach()
        ui = self._ptr(self.ingame() + IGS_UIROOT)
        canvas = self._endgame_canvas(ui)
        if not canvas or not self._visible(canvas):
            raise AtlasMemError("Atlas đang đóng – mở bản đồ World (tab Atlas)")
        for attempt in (0, 1):
            if not self.vtable or self._ptr(self.canvas + SELF) != self.canvas:
                self._detect_nodes(canvas)
            out = []
            for el in self._children(self.canvas):
                if not _canon(el):
                    continue
                buf = self._rd(el, 0x360)
                if len(buf) < 0x360 or struct.unpack_from("<Q", buf, 0)[0] != self.vtable \
                        or struct.unpack_from("<Q", buf, SELF)[0] != el:
                    continue
                wa = self._ptr(el + N_WORLDAREA)
                headline, mech, stats = self._content(el)
                x, y = struct.unpack_from("<2f", buf, RELPOS)
                out.append(Node(el, struct.unpack_from("<2i", buf, N_GRID), buf[N_STATE] & 0x0F,
                                self._wstr(self._ptr(wa)) if wa else "", self._wstr(self._ptr(wa + 8)) if wa else "",
                                x, y, struct.unpack_from("<f", buf, SIZE)[0], struct.unpack_from("<f", buf, SCALE)[0],
                                bool((struct.unpack_from("<I", buf, FLAGS)[0] >> VISIBLE_BIT) & 1),
                                headline, mech, stats))
            if len(out) >= 8:
                return out
            self.vtable = 0           # canvas cũ (game dựng lại Atlas khi mở lại) → dò lại 1 lần
        raise AtlasMemError("Không đọc được node Atlas")

    def positions(self, nodes: list[Node]) -> bool:
        """Đọc lại nhanh toạ độ canvas (+0x100) của vài node (khi kéo Atlas), sửa thẳng vào node. False nếu hụt."""
        for n in nodes:
            raw = self._rd(n.el + RELPOS, SCALE + 4 - RELPOS)
            if len(raw) < SCALE + 4 - RELPOS:
                return False
            x, y = struct.unpack_from("<2f", raw)
            z = struct.unpack_from("<f", raw, SCALE - RELPOS)[0]
            if not (abs(x) < 1e7 and abs(y) < 1e7 and 0.05 < z < 20):
                return False
            n.x, n.y, n.zoom = x, y, z
        return True

    def edges(self, nodes: list[Node]) -> list[tuple]:
        """Cạnh nối (ô lưới nguồn, ô lưới đích) – chỉ giữ cạnh có 2 đầu là node thật."""
        grids = {n.grid for n in nodes}
        order = ([self.edges_at] if self.edges_at else []) + [o for o in EDGES_AT if o != self.edges_at]
        for off in order + list(range(0x500, 0x800, 8)):
            b, e = self._ptr(self.canvas + off), self._ptr(self.canvas + off + 8)
            if not b or e <= b or (e - b) % EDGE_STRIDE or (e - b) // EDGE_STRIDE > 200000:
                continue
            raw = self._rd(b, e - b)
            out = []
            for i in range(len(raw) // EDGE_STRIDE):
                sx, sy, dx, dy = struct.unpack_from("<4i", raw, i * EDGE_STRIDE + 4)
                if (sx, sy) in grids and (dx, dy) in grids and (sx, sy) != (dx, dy):
                    out.append(((sx, sy), (dx, dy)))
            if out and len(out) * 4 >= (len(raw) // EDGE_STRIDE) * 3:
                self.edges_at = off
                return out
        return []

    def close(self):
        super().close()
        self.on_attach()


def hops(edges: list[tuple], sources) -> dict:
    """Số bước (node) ngắn nhất từ tập nguồn tới mọi node + node trước đó trên đường đi."""
    g = defaultdict(list)
    for a, b in edges:
        g[a].append(b)
        g[b].append(a)
    dist, prev, q = {}, {}, deque()
    for s in sources:
        if s not in dist:
            dist[s] = 0
            q.append(s)
    while q:
        cur = q.popleft()
        for nb in g[cur]:
            if nb not in dist:
                dist[nb], prev[nb] = dist[cur] + 1, cur
                q.append(nb)
    return {"dist": dist, "prev": prev}


def path(prev: dict, goal) -> list:
    out = [goal]
    while out[-1] in prev:
        out.append(prev[out[-1]])
    return out[::-1]
