"""Đọc trạng thái PoE2 từ bộ nhớ (chỉ ĐỌC qua osdep/procmem: /proc/<pid>/mem hoặc ReadProcessMemory; không ghi, không bấm hộ).

Port từ POE2Radar (MIT, xem THIRD_PARTY.md); offset đo lại trên bản Steam 31/12/2026, chỗ nào lệch thì ghi chú.
  GameStates (AOB) → InGameState: +0x290 AreaInstance, +0x308 UiRoot, +0x328 Camera
  AreaInstance: +0xA8 dòng WorldAreas (mã, tên), +0xCC level, +0x5D0 người chơi, +0x750 entity đang thức (std::map)
  Entity: +0x08 details (+0x08 metadata wstring, +0x28 bảng tên component), +0x10 vector component, +0x88 id
GGG cấm công cụ đọc bộ nhớ game – dùng là chấp nhận rủi ro bị khoá tài khoản.
"""
from __future__ import annotations

import itertools
import math
import os
import re
import struct
import time
from dataclasses import dataclass, field

from .osdep import procmem

GAME_EXE = "PathOfExile.exe"
GAMESTATES_AOB = re.compile(rb"\x48\x39\x2D(....)\x0F\x85....\xB9....\xE8....\x48\x8B\xF8\x48\x89\x44\x24\x50", re.S)
WORLD_TO_GRID = 250 / 23

IGS_AREA, IGS_UIROOT, IGS_CAMERA = 0x290, 0x308, 0x328
AREA_INFO, AREA_LEVEL, AREA_SEQ, AREA_PLAYERS, AREA_AWAKE = 0xA8, 0xCC, 0x8E0, 0x5D0, 0x750
E_DETAILS, E_COMPONENTS, E_ID = 0x08, 0x10, 0x88
D_NAME, D_LOOKUP = 0x08, 0x28
VISUAL_ID = 0x40000000


class GameMemError(RuntimeError):
    pass


SAFE_ZONE = re.compile(r"Hideout.*|(C_)?G\d+_town|G_Endgame_Town|P\d+_Town", re.I)


def is_safe_zone(code: str) -> bool:
    """Hideout / town (mã lấy từ Client.txt: HideoutDreadnought, G1_town, C_G1_town, G_Endgame_Town, P1_Town…).
    Không tính Delirium_Act1Town (khu đánh nhau)."""
    return bool(SAFE_ZONE.fullmatch(code))


def find_pid() -> int | None:
    return procmem.find_pid()


def canon(p: int) -> bool:
    return 0x10000 <= p <= 0x7FFFFFFFFFFF


class GameMem:
    """Mở tiến trình game, đọc thô, tìm GameStates/InGameState. Tự mở lại khi game khởi động lại."""

    def __init__(self):
        self.pid = None
        self.proc = None
        self.slot = 0
        self._retry_at = 0.0

    # ---- đọc thô
    def rd(self, a: int, n: int) -> bytes:
        return self.proc.read(a, n) if self.proc else b""

    def ptr(self, a: int) -> int:
        b = self.rd(a, 8)
        if len(b) < 8:
            return 0
        p = struct.unpack("<Q", b)[0]
        return p if canon(p) else 0

    def u8(self, a):
        b = self.rd(a, 1)
        return b[0] if b else 0

    def u32(self, a):
        b = self.rd(a, 4)
        return struct.unpack("<I", b)[0] if len(b) == 4 else 0

    def i32(self, a):
        b = self.rd(a, 4)
        return struct.unpack("<i", b)[0] if len(b) == 4 else 0

    def f32(self, a):
        b = self.rd(a, 4)
        return struct.unpack("<f", b)[0] if len(b) == 4 else 0.0

    def vec(self, a: int, stride: int = 8, limit: int = 100000) -> tuple[int, int]:
        """std::vector {first, last}: (first, số phần tử) hoặc (0, 0)."""
        f, l = self.ptr(a), self.ptr(a + 8)
        if not f or l < f or (l - f) % stride or (l - f) // stride > limit:
            return 0, 0
        return f, (l - f) // stride

    def wstr(self, a: int, n: int = 64) -> str:
        if not a:
            return ""
        return self.rd(a, n * 2).decode("utf-16le", "replace").split("\0")[0]

    def astr(self, a: int, n: int = 64) -> str:
        out = bytearray()
        for c in self.rd(a, n):
            if not 0x20 <= c < 0x7f:
                break
            out.append(c)
        return out.decode()

    def stdwstr(self, a: int) -> str:
        """std::wstring MSVC: buffer/ptr @0, size @0x10 (≤7 ký tự thì nằm ngay trong buffer)."""
        n = self.i32(a + 0x10)
        if not 0 < n <= 1024:
            return ""
        return self.wstr(a, n) if n < 8 else self.wstr(self.ptr(a), n)

    # ---- mở game
    def attach(self):
        # đã mở và game còn sống: không quét lại /proc (quét ~600 tiến trình mỗi vòng làm game giật)
        if self.proc is not None and self.proc.alive():
            return
        now = time.monotonic()
        if now < self._retry_at:
            raise GameMemError("Game chưa chạy (không thấy PathOfExile.exe)")
        pid = find_pid()
        if pid is None:
            self.close()
            self._retry_at = now + 3            # game chưa bật: 3 giây mới tìm lại
            raise GameMemError("Game chưa chạy (không thấy PathOfExile.exe)")
        self.close()
        try:
            self.proc = procmem.open_game(pid)
        except procmem.ProcError as e:
            raise GameMemError(str(e)) from e
        self.pid = pid
        regions = self.proc.exec_regions
        for a, b in regions:
            for m in GAMESTATES_AOB.finditer(self.rd(a, b - a)):
                slot = a + m.start() + 7 + struct.unpack("<i", m.group(1))[0]
                if self.ptr(slot):
                    self.slot = slot
                    self.on_attach()
                    return
        raise GameMemError("Không tìm thấy GameStates trong game (bản vá mới đổi code?)")

    def on_attach(self):
        """Lớp con xoá cache khi mở tiến trình mới."""

    def ingame(self) -> int:
        gs = self.ptr(self.slot)
        if not gs:
            raise GameMemError("Game đang loading / màn chọn nhân vật")
        cands = []
        v = self.ptr(gs + 0x10)
        if v:
            cands.append(self.ptr(v))
        cands += [self.ptr(gs + 0x50 + i * 0x10) for i in range(13)]
        for c in cands:
            if c and self.ptr(c + IGS_AREA) and self.ptr(c + IGS_UIROOT):
                return c
        raise GameMemError("Chưa vào game (không thấy InGameState)")

    def close(self):
        if self.proc is not None:
            self.proc.close()
        self.proc = self.pid = None
        self.slot = 0


# ---------------- entity ----------------
@dataclass
class Entity:
    addr: int
    id: int
    meta: str
    world: tuple             # (x, y, z) toạ độ thế giới
    category: str            # monster npc player chest transition object item other
    hp: tuple = (0, 0)       # (hiện tại, tối đa)
    rarity: int = 0          # 0 thường, 1 magic, 2 rare, 3 unique
    reaction: int = 0        # Positioned.Reaction; & 0x7F == 1 là phe mình
    poi: bool = False        # có icon minimap (game đánh dấu)
    done: bool = False       # icon đã mờ (encounter xong) / rương đã mở
    mods: tuple = ()
    extra: dict = field(default_factory=dict)

    @property
    def grid(self):
        return self.world[0] / WORLD_TO_GRID, self.world[1] / WORLD_TO_GRID

    @property
    def friendly(self) -> bool:
        return self.reaction & 0x7F == 1


BREAKABLE = ("Urn", "Vase", "Pot", "Jar", "Sack", "Barrel", "Crate", "Debris", "Rubble", "Basket", "Coffin")
NONCOMBAT = ("MonsterMods", "Summoned", "/Daemon/", "Invisible")


def category(meta: str) -> str:
    if "/NPC/" in meta:
        return "npc"
    if "/Monsters/" in meta:
        return "other" if any(k in meta for k in NONCOMBAT) else "monster"
    if "/Characters/" in meta:
        return "player"
    if "/Chests" in meta:
        return "other" if any(k in meta for k in BREAKABLE) else "chest"
    if "Transition" in meta:
        return "transition"
    if "WorldItem" in meta:
        return "item"
    if "/Terrain/" in meta:
        return "object"
    return "other"


# offset component (Steam 31/12/2026)
RENDER_POS = 0x138
LIFE_HEALTH, LIFE_MANA, LIFE_ES = 0x1B0, 0x208, 0x248
VITAL_MAX, VITAL_CUR = 0x2C, 0x30
POSITIONED_REACTION = 0x1E0
CHEST_OPENED = 0x168
SHRINE_TAKEN = 0x24          # component Shrine: 1 = đã ăn (như ExileApi PoE1; đo lại trên PoE2 1/2027)
ICON_DONE = 0x10
PLAYER_NAME, PLAYER_LEVEL = 0x1B0, 0x204


class GameReader(GameMem):
    """Khu vực, người chơi, danh sách entity. Cache địa chỉ component theo entity (xoá khi đổi khu vực)."""

    def __init__(self):
        super().__init__()
        self._area = 0
        self._comp: dict[tuple, int] = {}
        self._meta: dict[int, tuple] = {}

    def on_attach(self):
        self._area = 0
        self._comp.clear()
        self._meta.clear()

    def component(self, ent: int, name: str) -> int:
        key = (ent, name)
        if key in self._comp:
            return self._comp[key]
        out = 0
        details = self.ptr(ent + E_DETAILS)
        lookup = self.ptr(details + D_LOOKUP) if details else 0
        first, n = self.vec(ent + E_COMPONENTS, 8, 256)
        bfirst, bn = self.vec(lookup + 0x28, 16, 256) if lookup else (0, 0)
        if first and bfirst:
            raw = self.rd(bfirst, bn * 16)
            for i in range(len(raw) // 16):
                nameptr, idx = struct.unpack_from("<Qi", raw, i * 16)
                if 0 <= idx < n and canon(nameptr) and self.astr(nameptr, 32) == name:
                    out = self.ptr(first + idx * 8)
                    break
        self._comp[key] = out
        return out

    def meta(self, ent: int, eid: int) -> str:
        got = self._meta.get(ent)
        if got and got[0] == eid:
            return got[1]
        details = self.ptr(ent + E_DETAILS)
        m = self.stdwstr(details + D_NAME) if details else ""
        if got:                                   # địa chỉ được dùng lại cho entity khác → bỏ cache component
            for k in [k for k in self._comp if k[0] == ent]:
                del self._comp[k]
        self._meta[ent] = (eid, m)
        return m

    def area(self) -> dict:
        self.attach()
        igs = self.ingame()
        ai = self.ptr(igs + IGS_AREA)
        if ai != self._area:
            self._area = ai
            self._comp.clear()
            self._meta.clear()
        info = self.ptr(ai + AREA_INFO)
        return {"igs": igs, "area": ai, "code": self.wstr(self.ptr(info)), "name": self.wstr(self.ptr(info + 8)),
                "level": self.u8(ai + AREA_LEVEL), "seq": self.u32(ai + AREA_SEQ)}

    def player(self, ai: int) -> int:
        first, n = self.vec(ai + AREA_PLAYERS, 8, 4)
        for i in range(n):
            p = self.ptr(first + i * 8)
            if p and self.meta(p, self.u32(p + E_ID)).startswith("Metadata/Characters/"):
                return p
        return 0

    def world(self, ent: int):
        r = self.component(ent, "Render")
        b = self.rd(r + RENDER_POS, 12) if r else b""
        return struct.unpack("<3f", b) if len(b) == 12 else None

    def vital(self, life: int, off: int) -> tuple:
        b = self.rd(life + off + VITAL_MAX, 8)
        return struct.unpack("<2i", b)[::-1] if len(b) == 8 else (0, 0)    # (hiện tại, tối đa)

    def player_info(self, p: int) -> dict:
        pc, life = self.component(p, "Player"), self.component(p, "Life")
        return {"name": self.stdwstr(pc + PLAYER_NAME) if pc else "", "level": self.u8(pc + PLAYER_LEVEL) if pc else 0,
                "world": self.world(p),
                "hp": self.vital(life, LIFE_HEALTH) if life else (0, 0),
                "mana": self.vital(life, LIFE_MANA) if life else (0, 0),
                "es": self.vital(life, LIFE_ES) if life else (0, 0)}

    def entities(self, ai: int, limit: int = 200000) -> list[Entity]:
        """Entity đang thức (trong tầm mạng của client). Quái / cửa ở xa server chưa gửi nên client không có;
        danh sách +0x760 chỉ là doodad trang trí, không dùng."""
        return self._walk(ai + AREA_AWAKE, limit)

    def _walk(self, at: int, limit: int) -> list[Entity]:
        head = self.ptr(at)
        size = self.i32(at + 8)
        if not head or not 0 < size <= 100000:
            return []
        out, stack, seen = [], [self.ptr(head + 8)], set()
        while stack and len(seen) < limit:
            node = stack.pop()
            if not node or node == head or node in seen:
                continue
            seen.add(node)
            buf = self.rd(node, 0x30)
            if len(buf) < 0x30 or buf[0x19]:
                continue
            left, _par, right = struct.unpack_from("<3Q", buf, 0)
            eid = struct.unpack_from("<I", buf, 0x20)[0]
            ent = struct.unpack_from("<Q", buf, 0x28)[0]
            stack += [left, right]
            if not canon(ent) or eid >= VISUAL_ID:
                continue
            w = self.world(ent)
            if w is None:
                continue
            m = self.meta(ent, eid)
            out.append(Entity(ent, eid, m, w, category(m)))
        return out

    # ---- thông tin thêm cho từng entity (gọi khi cần, có cache địa chỉ component)
    def hp(self, e: Entity) -> tuple:
        life = self.component(e.addr, "Life")
        return self.vital(life, LIFE_HEALTH) if life else (0, 0)

    def reaction(self, e: Entity) -> int:
        pos = self.component(e.addr, "Positioned")
        return self.u8(pos + POSITIONED_REACTION) if pos else 0

    def icon(self, e: Entity) -> tuple:
        ic = self.component(e.addr, "MinimapIcon")
        return (bool(ic), bool(ic) and self.i32(ic + ICON_DONE) != 0)

    def chest_opened(self, e: Entity) -> bool:
        c = self.component(e.addr, "Chest")
        return bool(c) and self.u8(c + CHEST_OPENED) != 0

    def shrine_taken(self, e: Entity) -> bool:
        s = self.component(e.addr, "Shrine")
        return bool(s) and self.u8(s + SHRINE_TAKEN) != 0

    def content_done(self, e: Entity) -> bool:
        """Content đã ăn: icon minimap mờ (altar Ritual xong…), rương / strongbox đã mở, shrine đã ăn."""
        return self.icon(e)[1] or self.chest_opened(e) or self.shrine_taken(e)


# ---------------- map lớn / minimap, địa hình ----------------
MAP_SHIFT, MAP_DEFAULT_SHIFT, MAP_ZOOM = 0x350, 0x358, 0x394
UI_FLAGS, UI_VISIBLE_BIT = 0x168, 0x0B
TERRAIN_AT, T_WALKABLE, T_BYTES_PER_ROW = 0x940, 0xD0, 0x130
OMP_RARITY, OMP_MODS, MOD_STRIDE = 0x144, 0x168, 0x20


class WorldReader(GameReader):
    """Thêm: phần tử map (DefaultShift = (0, -20)), lưới đi được, rarity/mod quái."""

    def __init__(self):
        super().__init__()
        self._maps: list[int] = []
        self._maps_for, self._maps_at, self._ever = 0, 0.0, {}
        self._terrain_for = 0
        self._terrain = None

    def on_attach(self):
        super().on_attach()
        self._maps, self._maps_for, self._ever = [], 0, {}
        self._terrain_for, self._terrain = 0, None

    def _scan_maps(self, root: int, limit: int = 300000):
        """Duyệt theo chiều rộng (trong map cây giao diện có ~60 nghìn phần tử, map lớn nằm sâu)."""
        seen, q, out, i = set(), [root], [], 0
        while i < len(q) and len(seen) < limit:
            e = q[i]
            i += 1
            if not canon(e) or e in seen:
                continue
            seen.add(e)
            f, n = self.vec(e + 0x10, 8, 8192)
            if f:
                q += struct.unpack(f"<{n}Q", self.rd(f, n * 8))
            b = self.rd(e + MAP_DEFAULT_SHIFT, 8)
            if len(b) == 8 and struct.unpack("<2f", b) == (0.0, -20.0):
                z = self.f32(e + MAP_ZOOM)
                if 0.05 < z < 8:
                    out.append(e)
        return out

    def _shown_chain(self, e: int) -> bool:
        """Bản thân và mọi cấp cha đều bật cờ hiện (đóng map lớn có khi chỉ tắt cờ của cha)."""
        for _ in range(24):
            if not (self.u32(e + UI_FLAGS) >> UI_VISIBLE_BIT) & 1:
                return False
            p = self.ptr(e + 0xB8)
            if not p or p == e:
                return True
            e = p
        return True

    def large_map(self, a: dict) -> dict | None:
        """{shift, zoom} khi map lớn (Tab) đang mở, None nếu đóng.
        Có 2 phần tử DefaultShift = (0, -20): map lớn và minimap góc. Đang hiện = bản thân và mọi cấp cha bật cờ
        hiện. Cả hai cùng hiện thì lấy cái đã từng thấy bật/tắt (map lớn), chưa thấy thì lấy cái tìm ra sau."""
        if self._maps_for != a["area"] or not self._maps:
            now = time.time()
            if self._maps_for == a["area"] and now - self._maps_at < 2:
                return None
            self._maps_for, self._maps_at, self._ever = a["area"], now, {}
            self._maps = self._scan_maps(self.ptr(a["igs"] + IGS_UIROOT))
        shown = []
        for e in self._maps:
            if self.f32(e + MAP_DEFAULT_SHIFT + 4) != -20.0:
                self._maps = []
                return None
            v = self._shown_chain(e)
            self._ever.setdefault(e, set()).add(v)
            if v:
                shown.append(e)
        if not shown:
            return None
        toggled = [e for e in shown if len(self._ever[e]) == 2]
        best = (toggled or shown)[-1]
        sx, sy = struct.unpack("<2f", self.rd(best + MAP_SHIFT, 8))
        return {"el": best, "shift": (sx, sy), "zoom": self.f32(best + MAP_ZOOM)}

    def terrain(self, a: dict):
        """Lưới đi được (numpy uint8 h×w, 1 = đi được), cache theo khu vực."""
        import numpy as np
        if self._terrain_for == a["area"] and self._terrain is not None:
            return self._terrain
        t = a["area"] + TERRAIN_AT
        f, l, bpr = self.ptr(t + T_WALKABLE), self.ptr(t + T_WALKABLE + 8), self.i32(t + T_BYTES_PER_ROW)
        if not f or l <= f or not 0 < bpr < 65536 or (l - f) % bpr or l - f > 64 << 20:
            return None
        raw = np.frombuffer(self.rd(f, l - f), np.uint8)
        if raw.size != l - f:
            return None
        raw = raw.reshape(-1, bpr)
        walk = np.empty((raw.shape[0], bpr * 2), np.uint8)
        walk[:, 0::2] = (raw & 0x0F) != 0
        walk[:, 1::2] = (raw >> 4) != 0
        self._terrain_for, self._terrain = a["area"], walk
        return walk

    def rarity(self, e: Entity) -> int:
        omp = self.component(e.addr, "ObjectMagicProperties")
        r = self.i32(omp + OMP_RARITY) if omp else 0
        return r if 0 <= r <= 3 else 0

    def mods(self, e: Entity) -> tuple:
        """Id mod của quái (vd "MonsterAuraCold"), cache theo entity."""
        key = (e.addr, "#mods", e.id)
        if key in self._comp:
            return self._comp[key]
        omp = self.component(e.addr, "ObjectMagicProperties")
        out = []
        if omp:
            f, n = self.vec(omp + OMP_MODS, MOD_STRIDE, 64)
            for i in range(n):
                rec = self.ptr(f + i * MOD_STRIDE + 8)
                s = self.wstr(self.ptr(rec), 64) if rec else ""
                if s and s.isascii():
                    out.append(s)
        self._comp[key] = tuple(out)
        return self._comp[key]


# ---------------- UiElement: vị trí trên màn hình, nhãn đồ rớt ----------------
UI_SELF, UI_PARENT, UI_RELPOS, UI_SCALEMUL, UI_SCALEIDX = 0x08, 0xB8, 0x100, 0x118, 0x172
UI_POSMOD, UI_POSMOD_BIT, UI_SIZE, UI_TEXT = 0x108, 0x0A, 0x270, 0x358
GROUND_LABEL_PATH = (0x00542EF3, 0x00402EF3, 0x00502EF1)     # cờ (bỏ bit hiện) của chuỗi con dẫn tới hộp nhãn


class UiMixin:
    def ui_visible(self, el: int) -> bool:
        return bool((self.u32(el + UI_FLAGS) >> UI_VISIBLE_BIT) & 1)

    def ui_children(self, el: int) -> list[int]:
        f, n = self.vec(el + 0x10, 8, 8192)
        return [c for c in struct.unpack(f"<{n}Q", self.rd(f, n * 8))] if f else []

    def ui_text(self, el: int) -> str:
        return self.stdwstr(el + UI_TEXT)

    def _ui_pos(self, el: int, depth: int = 0):
        b = self.rd(el + UI_RELPOS, 8)
        x, y = struct.unpack("<2f", b) if len(b) == 8 else (0.0, 0.0)
        par = self.ptr(el + UI_PARENT)
        if not par or depth >= 64 or par == el:
            return x, y
        px, py = self._ui_pos(par, depth + 1)
        if (self.u32(el + UI_FLAGS) >> UI_POSMOD_BIT) & 1:
            mb = self.rd(el + UI_POSMOD, 8)
            if len(mb) == 8:
                mx, my = struct.unpack("<2f", mb)
                px, py = px + mx, py + my
        return px + x, py + y

    def ui_rect(self, el: int, w: int, h: int):
        """(x, y, rộng, cao) pixel màn hình, None nếu ẩn/không hợp lệ. Gốc giao diện 2560×1600."""
        if not self.ui_visible(el):
            return None
        idx, mul = self.u8(el + UI_SCALEIDX), self.f32(el + UI_SCALEMUL) or 1.0
        v1, v2 = w / 2560, h / 1600
        sw, sh = {1: (v1, v1), 2: (v2, v2), 3: (v1, v2)}.get(idx, (1, 1))
        sw, sh = sw * mul, sh * mul
        sb = self.rd(el + UI_SIZE, 8)
        if len(sb) < 8:
            return None
        zw, zh = struct.unpack("<2f", sb)
        px, py = self._ui_pos(el)
        if not (math.isfinite(px) and math.isfinite(py)) or zw * sw <= 1 or zh * sh <= 1:
            return None
        return px * sw, py * sh, zw * sw, zh * sh

    def ground_label_box(self, igs: int) -> int:
        ui = self.ptr(igs + IGS_UIROOT)

        def walk(el, step):
            if step == len(GROUND_LABEL_PATH):
                return el
            want = GROUND_LABEL_PATH[step] & ~(1 << UI_VISIBLE_BIT)
            for c in self.ui_children(el):
                if canon(c) and (self.u32(c + UI_FLAGS) & ~(1 << UI_VISIBLE_BIT)) == want:
                    got = walk(c, step + 1)
                    if got:
                        return got
            return 0
        return walk(ui, 0) if ui else 0

    def ground_labels(self, igs: int, limit: int = 20000) -> list[tuple]:
        """[(phần tử, dòng 1, dòng 2)] các nhãn đồ rớt đang hiện."""
        box = self.ground_label_box(igs)
        out, q, seen = [], [box] if box else [], set()
        while q and len(seen) < limit:
            el = q.pop()
            if not canon(el) or el in seen:
                continue
            seen.add(el)
            if el != box and not self.ui_visible(el):
                continue
            q += self.ui_children(el)
            t = self.ui_text(el)
            if len(t) < 2:
                continue
            lines = [s.strip() for s in t.split("\n")]
            if len(lines[0]) >= 2:
                out.append((el, lines[0], lines[1] if len(lines) > 1 and len(lines[1]) >= 2 else ""))
        return out


RECIPE = re.compile(r"(\d+)x [A-Z].{2,60}")      # chữ phần thưởng bảng ghép rune: "3x Perfect Exalted Orb"


# ---------------- Currency Exchange ----------------
EX_WANTED, EX_OFFERED, EX_RATIO_LABEL, EX_RATIO_CHILD, EX_HAVE_CHILD = 0x478, 0x490, 0x4A8, 14, 8
EX_MARKET_CHILD = 12                     # con thứ 12: chữ "8.10 : 1" (Market Ratio = I Want : I Have)
EX_WANT_NAME, EX_HAVE_NAME = 7, 10         # con thứ 7 / 10 của khung → con 0 = tên món ô I Want / I Have


class ExchangeMixin:
    def _stock(self, at: int, check_only: bool = False):
        first, last, end = struct.unpack("<3Q", self.rd(at, 24) or b"\0" * 24)
        n = (last - first) // 16 if first and last >= first and end >= last and (last - first) % 16 == 0 else 0
        if not 1 <= n <= 5000:
            return None
        raw = self.rd(first, (min(n, 4) if check_only else n) * 16)
        rows = [struct.unpack_from("<HH4xi4x", raw, i * 16) for i in range(len(raw) // 16)]
        if not any(g > 0 and v > 0 and c > 0 for g, v, c in rows[:4]):
            return None
        return rows

    def exchange(self, igs: int, w: int, h: int):
        """Sổ lệnh Currency Exchange đang mở: {offered, wanted: [(số món A, số món B, số lượng)], have, rect,
        want_name, have_name, market} hoặc None. offered / wanted là 2 phía của thị trường cặp này, mỗi phía
        ghi (A, B) theo thứ tự món riêng (không phải nhận : đưa) → xoay chiều theo market = I Want / I Have
        đọc từ dòng Market Ratio (xem arbitrage.live_rates)."""
        ui = self.ptr(igs + IGS_UIROOT)
        cached = getattr(self, "_ex_panel", 0)
        for panel in ([cached] if cached else []) + (self.ui_children(ui) if ui else []):
            if not canon(panel) or not self.ui_visible(panel):
                continue
            kids = self.ui_children(panel)
            if len(kids) <= EX_RATIO_CHILD:
                continue
            label = self.ptr(panel + EX_RATIO_LABEL)
            if not label or label != kids[EX_RATIO_CHILD] or self.ptr(label + UI_PARENT) != panel:
                continue
            offered = self._stock(panel + EX_OFFERED)
            if not offered:
                continue
            self._ex_panel = panel
            txt = self.ui_text(kids[EX_HAVE_CHILD]).strip().replace(",", "") if len(kids) > EX_HAVE_CHILD else ""
            def name(i):
                sub = self.ui_children(kids[i]) if len(kids) > i else []
                return self.ui_text(sub[0]).strip() if sub else ""
            mt = self.ui_text(kids[EX_MARKET_CHILD]) if len(kids) > EX_MARKET_CHILD else ""
            m = re.match(r"\s*([\d.,]+)\s*:\s*([\d.,]+)", mt.replace(",", ""))   # "8.10 : 1" = I Want : I Have
            try:
                market = float(m.group(1)) / float(m.group(2)) if m and float(m.group(2)) else 0.0
            except ValueError:
                market = 0.0
            return {"offered": offered, "wanted": self._stock(panel + EX_WANTED) or [],
                    "have": int(txt) if txt.isdigit() else 0, "rect": self.ui_rect(panel, w, h),
                    "want_name": name(EX_WANT_NAME), "have_name": name(EX_HAVE_NAME), "market": market}
        self._ex_panel = 0
        return None


# ---------------- Trial of the Sekhemas ----------------
TRIAL_FLOOR, TRIAL_LAYERS, TRIAL_ROOMTYPE, TRIAL_REWARD, TRIAL_AFFLICTION, TRIAL_LINKS = 0x318, 0x30, 0x508, 0x518, 0x528, 0x2C8


class TrialMixin:
    def _kids(self, el: int, limit: int) -> list[int]:
        k = self.ui_children(el) if canon(el) else []
        return k if len(k) <= limit else []

    def _relpos(self, el: int):
        b = self.rd(el + UI_RELPOS, 8)
        if len(b) < 8:
            return None
        x, y = struct.unpack("<2f", b)
        return (x, y) if math.isfinite(x) and math.isfinite(y) and abs(x) < 20000 and abs(y) < 20000 else None

    def _row_id(self, el: int, off: int) -> str:
        row = self.ptr(el + off)
        t = self.ptr(row) if row else 0
        return self.wstr(t, 96) if t else ""

    def _trial_rect(self, widget: int, root: int, w: int, h: int):
        """Mỗi cấp cha có tỉ lệ riêng: cộng vị trí từng cấp theo tỉ lệ của chính nó."""
        sb = self.rd(widget + UI_SIZE, 8)
        if len(sb) < 8:
            return None
        size = struct.unpack("<2f", sb)
        px = py = 0.0
        wsz = None
        modreq = False
        el = widget
        for depth in range(32):
            if not el or self.ptr(el + UI_SELF) != el or not self.ui_visible(el):
                return None
            rel = self._relpos(el)
            if rel is None:
                return None
            idx, mul = self.u8(el + UI_SCALEIDX), self.f32(el + UI_SCALEMUL) or 1.0
            v1, v2 = w / 2560, h / 1600
            sw, sh = {1: (v1, v1), 2: (v2, v2), 3: (v1, v2)}.get(idx, (1, 1))
            sw, sh = sw * mul, sh * mul
            if not (0 < sw <= 8 and 0 < sh <= 8):
                return None
            if depth == 0:
                wsz = (size[0] * sw, size[1] * sh)
            rx, ry = rel
            if modreq:
                mb = self.rd(el + UI_POSMOD, 8)
                if len(mb) == 8:
                    mx, my = struct.unpack("<2f", mb)
                    rx, ry = rx + mx, ry + my
            px, py = px + rx * sw, py + ry * sh
            if el == root:
                if not (8 <= wsz[0] <= 400 and 8 <= wsz[1] <= 400) or px >= w or py >= h:
                    return None
                return px, py, wsz[0], wsz[1]
            modreq = bool((self.u32(el + UI_FLAGS) >> UI_POSMOD_BIT) & 1)
            el = self.ptr(el + UI_PARENT)
        return None

    def trial(self, igs: int, w: int, h: int, known_rooms: set, afflictions: dict):
        """Bản đồ tầng Trial đang mở: {rooms: [{id (tầng, ô), type, reward, affliction, center, rect}],
        links: [(từ, tới, trạng thái)], current, res}. None khi không mở."""
        root = self.ptr(igs + IGS_UIROOT)
        hosts = self._kids(root, 512) if root else []
        order = ([hosts[90]] if len(hosts) > 90 else []) + hosts
        for host in order:
            if not canon(host) or not self.ui_visible(host):
                continue
            floor = self.ptr(host + TRIAL_FLOOR)
            layers = self._kids(self.ptr(floor + TRIAL_LAYERS), 16) if floor else []
            if len(layers) < 2:
                continue
            got = self._trial_floor(host, floor, layers, root, w, h, known_rooms, afflictions)
            if got:
                return got
        return None

    def _trial_floor(self, host, floor, layers, root, w, h, known_rooms, afflictions):
        panel = (self._kids(host, 128) or [0])[0]
        if not panel or not self.ui_visible(panel):
            return None
        proot = (self._kids(panel, 128) or [0])[0]
        pkids = self._kids(proot, 128)
        columns = self._kids(pkids[1], 16) if len(pkids) > 1 else []
        rooms, known = [], 0
        for li, layer in enumerate(layers):
            widgets = self._kids(layer, 16)
            origin = self._relpos(layer)
            if not widgets or origin is None or (li == len(layers) - 1 and len(widgets) != 1):
                return None
            vis = self._kids(columns[li], 16) if len(columns) == len(layers) else []
            for i, wd in enumerate(widgets):
                pos = self._relpos(wd)
                sb = self.rd(wd + UI_SIZE, 8)
                if pos is None or len(sb) < 8:
                    return None
                sz = struct.unpack("<2f", sb)
                if not all(math.isfinite(v) and 1 <= v <= 1000 for v in sz):
                    return None
                tid = self._row_id(wd, TRIAL_ROOMTYPE)
                if tid in known_rooms:
                    known += 1
                elif tid:
                    return None
                aid = self._row_id(wd, TRIAL_AFFLICTION)
                rect = self._trial_rect(vis[i], root, w, h) if len(vis) == len(widgets) else None
                rooms.append({"id": (li, i), "type_id": tid, "reward_id": self._row_id(wd, TRIAL_REWARD),
                              "affliction": afflictions.get(aid, "Unknown affliction") if aid else "",
                              "center": (origin[0] + pos[0] + sz[0] / 2, origin[1] + pos[1] + sz[1] / 2), "rect": rect})
        if known < 2 or len(columns) != len(layers):
            return None
        link_el = (self._kids(floor, 128) or [0])[0]
        first, last = self.ptr(link_el + TRIAL_LINKS), self.ptr(link_el + TRIAL_LINKS + 8)
        n = last - first if first and last else 0
        if not 24 <= n <= 24 * 256 or n % 24:
            return None
        raw = self.rd(first, n)

        def near(x, y):
            best = min(rooms, key=lambda r: (r["center"][0] - x) ** 2 + (r["center"][1] - y) ** 2)
            return best if (best["center"][0] - x) ** 2 + (best["center"][1] - y) ** 2 <= 120 ** 2 else None
        links = []
        for off in range(0, len(raw) - 23, 24):
            ax, ay, bx, by, st = struct.unpack_from("<4fi", raw, off)
            if st == 0:
                continue
            if not 1 <= st <= 4:
                return None
            if not all(math.isfinite(v) for v in (ax, ay, bx, by)):
                continue
            a, b = near(ax, ay), near(bx, by)
            if not a or not b:
                continue
            if a["id"][0] > b["id"][0]:
                a, b = b, a
            if b["id"][0] == a["id"][0] + 1:
                links.append((a["id"], b["id"], st))
        sources = list(dict.fromkeys(f for f, _t, st in links if st == 1))
        if len(sources) > 1:
            visited = list(dict.fromkeys(t for _f, t, st in links if st == 3))
            if visited:
                top = max(v[0] for v in visited)
                sources = [r for r in visited if r[0] == top and r in sources]
        if len(sources) != 1:
            return None
        return {"rooms": rooms, "links": links, "current": sources[0], "res": self._trial_res(root)}

    def _trial_res(self, root):
        kids = self._kids(root, 512)
        if len(kids) <= 13 or not self.ui_visible(kids[13]):
            return None
        slots = self._kids(kids[13], 32)
        if len(slots) < 6:
            return None
        vals = []
        for sl in slots[:4]:
            leaves = self._kids(sl, 16)
            if len(leaves) < 2:
                return None
            t = self.ui_text(leaves[1]).strip().replace(",", "")
            num = "".join(itertools.takewhile(str.isdigit, t))
            if not num:
                return None
            vals.append(int(num))
        honour = None
        bar = self._kids(slots[5], 16)
        if len(bar) >= 2:
            total, fill = self.f32(slots[5] + UI_SIZE), self.f32(bar[1] + UI_SIZE)
            if 0 < total < 2000 and 0 <= fill <= total:
                honour = 100 * fill / total
        return {"water": vals[0], "bronze": vals[1], "silver": vals[2], "gold": vals[3], "honour": honour}


# ---------------- Battlefield (Conquerors) ----------------
BF_ROW, BF_HOLDER, BF_STRIDE = 0x2D8, 0x2E0, 0x136
BF_ID, BF_NAME, BF_PROPS, BF_DESC, BF_TAGS, BF_RES = 0x000, 0x01D, 0x02D, 0x0B5, 0x0DD, 0x101
WORLD_PANEL_CHILD = 23


class BattlefieldMixin:
    def _bchild(self, el: int, i: int) -> int:
        k = self.ui_children(el) if canon(el) else []
        c = k[i] if 0 <= i < len(k) else 0
        return c if canon(c) and self.ptr(c + UI_SELF) == c else 0

    def _btext_is(self, el: int, text: str) -> bool:
        return bool(el) and self.ui_text(el).strip().lower() == text.lower()

    def _bnum(self, el: int) -> int:
        t = self.ui_text(el).replace(",", "").replace(" ", "") if el else ""
        return int(t) if t.isdigit() else 0

    def _brefs(self, row: bytes, off: int) -> list[str]:
        n, p = struct.unpack_from("<qQ", row, off)
        if not 1 <= n <= 24 or not canon(p):
            return []
        out = []
        for i in range(n):
            ref = self.ptr(p + i * 16)
            t = self.ptr(ref) if ref else 0
            name = self.wstr(t, 64) if t else ""
            if name:
                out.append(name)
        return out

    def _bslot(self, slot: int):
        portrait = self._bchild(slot, 0)
        if not portrait:
            return None
        holder, row = self.ptr(portrait + BF_HOLDER), self.ptr(portrait + BF_ROW)
        fn = self.ptr(holder + 8) if holder else 0
        if not row or not fn or self.wstr(fn, 64).lower() != "data/balance/conquerorstrooptypes.dat":
            return None
        cache = self.__dict__.setdefault("_bf_troops", {})
        info = cache.get(row)
        if info is None:
            raw = self.rd(row, BF_STRIDE)
            if len(raw) < BF_STRIDE:
                return None
            txt = lambda off, n: (lambda q: self.wstr(q, n) if canon(q) else "")(struct.unpack_from("<Q", raw, off)[0])
            tid, name = txt(BF_ID, 64), txt(BF_NAME, 64)
            if not tid.strip() or not name.strip():
                return None
            info = {"id": tid, "name": name, "desc": txt(BF_DESC, 192), "props": self._brefs(raw, BF_PROPS),
                    "tags": self._brefs(raw, BF_TAGS), "res": self._brefs(raw, BF_RES)}
            cache[row] = info
        return info, self._bnum(self._bchild(portrait, 0))

    def _bpanel_ok(self, panel: int, root: int) -> bool:
        if not canon(panel) or not self.ui_visible(panel) or self.ptr(panel + UI_SELF) != panel \
                or self.ptr(panel + UI_PARENT) != root:
            return False
        title = self._bchild(self._bchild(panel, 1), 0)
        button = self._bchild(self._bchild(self._bchild(panel, 2), 0), 0)
        return self._btext_is(title, "Battlefield") or self._btext_is(button, "Start Battle")

    def _benemy_ok(self, grid: int) -> bool:
        k = self.ui_children(grid) if canon(grid) and self.ptr(grid + UI_SELF) == grid else []
        return len(k) == 8 and any(self._bslot(c) for c in k)

    def _bfind_enemy(self, root: int):
        for idx in (WORLD_PANEL_CHILD, WORLD_PANEL_CHILD - 1):
            world = self._bchild(root, idx)
            preview = self._bchild(self._bchild(self._bchild(world, 20), 1), 25)
            grid = self._bchild(self._bchild(preview, 2), 0)
            if self._benemy_ok(grid):
                power = self._bchild(self._bchild(self._bchild(self._bchild(preview, 1), 0), 0), 2)
                return grid, power
        q, seen = [(root, 0)], set()
        while q and len(seen) < 3500:
            el, depth = q.pop(0)
            if not canon(el) or depth > 9 or el in seen or self.ptr(el + UI_SELF) != el:
                continue
            seen.add(el)
            if self.ui_text(el).lower().startswith("enemy power"):
                parent = self.ptr(el + UI_PARENT)
                anc = parent
                for _ in range(5):
                    if not anc or anc == root:
                        break
                    for c in self.ui_children(anc)[:32]:
                        grid = self._bchild(c, 0)
                        if self._benemy_ok(grid):
                            return grid, self._bchild(parent, 2)
                    anc = self.ptr(anc + UI_PARENT)
            kids = self.ui_children(el)
            if len(kids) <= 128:
                q += [(c, depth + 1) for c in kids]
        return 0, 0

    def battlefield(self, igs: int, w: int, h: int):
        """Màn xếp quân Battlefield: {siege, power, enemy_power, players: [{slot, count, troop, rect}],
        enemies: [{lane, front, count, troop}]}. None khi không mở / không đọc được quân địch."""
        root = self.ptr(igs + IGS_UIROOT)
        if not root:
            return None
        panel = getattr(self, "_bf_panel", 0)
        if not self._bpanel_ok(panel, root):
            self._bf_panel, self._bf_enemy, self._bf_troops = 0, (0, 0), {}
            panel = next((c for c in self.ui_children(root)[:512] if self._bpanel_ok(c, root)), 0)
            if not panel:
                return None
            self._bf_panel = panel
        roster_panel = self._bchild(panel, 5)
        bar = self._bchild(roster_panel, 0)
        roster = self._bchild(bar, 1)
        slots = self.ui_children(roster) if roster else []
        if not 1 <= len(slots) <= 8:
            return None
        players = []
        for i, sl in enumerate(slots):
            got = self._bslot(sl)
            rect = self.ui_rect(sl, w, h) if got else None
            if got and rect:
                players.append({"slot": i + 1, "count": got[1], "troop": got[0], "rect": rect})
        if not any(p["count"] > 0 for p in players):
            return None
        grid, power = getattr(self, "_bf_enemy", (0, 0))
        if not self._benemy_ok(grid):
            grid, power = self._bf_enemy = self._bfind_enemy(root)
        enemies = []
        for i, c in enumerate(self.ui_children(grid) if grid else []):
            got = self._bslot(c)
            if got and got[1] > 0:
                enemies.append({"lane": i % 4, "front": i >= 4, "count": got[1], "troop": got[0]})
        if not enemies:
            return None
        return {"siege": self.ui_visible(self._bchild(roster_panel, 1)) if self._bchild(roster_panel, 1) else False,
                "power": self._bnum(self._bchild(self._bchild(bar, 2), 1)), "enemy_power": self._bnum(power),
                "players": players, "enemies": enemies}


ITEM_MODS_RARITY, ITEM_MODS_IDENTIFIED, RENDERITEM_PATH, BASE_NAMEROW, ROW_NAME, STACK_COUNT = 0x94, 0x90, 0x28, 0x10, 0x30, 0x18
WORLDITEM_ITEM = 0x28
ITEM_MOD_VECS, ITEM_MOD_STRIDE = (("implicit", 0xA0), ("explicit", 0xB8), ("enchant", 0xD0)), 0x40
REWARD_TILE_ITEM = (0x4E0, 0x4F8)
REWARD_SIGNS = ("rituals remaining", "tribute to the king")
WAR_SIGNS = ("war spoils", "war provisions")


class FullReader(BattlefieldMixin, TrialMixin, ExchangeMixin, UiMixin, WorldReader):
    """Mọi thứ: khu vực, entity, map lớn, địa hình, giao diện, đồ vật."""

    def item_identity(self, item: int) -> dict:
        """{rarity, identified, art (tên file ảnh, khoá giá unique), name (tên base hiện), stack}."""
        mods = self.component(item, "Mods")
        rarity = self.i32(mods + ITEM_MODS_RARITY) if mods else 0
        ident = self.i32(mods + ITEM_MODS_IDENTIFIED) != 0 if mods else True
        ri = self.component(item, "RenderItem")
        path = self.wstr(self.ptr(ri + RENDERITEM_PATH), 128) if ri else ""
        art = path.rsplit("/", 1)[-1].rsplit(".", 1)[0] if path else ""
        base = self.component(item, "Base")
        row = self.ptr(base + BASE_NAMEROW) if base else 0
        name = self.wstr(self.ptr(row + ROW_NAME), 64).strip() if row else ""
        st = self.component(item, "Stack")
        n = self.i32(st + STACK_COUNT) if st else 1
        return {"rarity": rarity if 0 <= rarity <= 3 else 0, "identified": ident, "art": art, "name": name,
                "stack": n if 1 < n <= 1000000 else 1}

    def item_mods(self, item: int) -> list[tuple]:
        """[(loại "implicit"/"explicit"/"enchant", id mod, [giá trị])] – theo POE2Radar: Mods +0xA0/+0xB8/+0xD0,
        mỗi mục 0x40 byte: +0x00 vector giá trị int, +0x28 → dòng Mods.dat (+0 → id UTF-16)."""
        mods = self.component(item, "Mods")
        out = []
        for kind, off in ITEM_MOD_VECS if mods else ():
            f, l = struct.unpack("<QQ", self.rd(mods + off, 16) or b"\0" * 16)
            if not canon(f) or l <= f or (l - f) % ITEM_MOD_STRIDE or (l - f) > 32 * ITEM_MOD_STRIDE:
                continue
            raw = self.rd(f, l - f)
            for i in range(len(raw) // ITEM_MOD_STRIDE):
                vf, vl = struct.unpack_from("<QQ", raw, i * ITEM_MOD_STRIDE)
                row = struct.unpack_from("<Q", raw, i * ITEM_MOD_STRIDE + 0x28)[0]
                mid = self.wstr(self.ptr(row), 80) if canon(row) else ""
                if not mid or not mid.isascii():
                    continue
                vals = []
                if canon(vf) and 0 < vl - vf <= 32 and (vl - vf) % 4 == 0:
                    vals = list(struct.unpack(f"<{(vl - vf) // 4}i", self.rd(vf, vl - vf)))
                out.append((kind, mid, vals))
        return out

    def slot_item(self, el: int) -> int:
        """Item trong 1 ô giao diện (ô rương / túi / phần thưởng), 0 nếu trống."""
        return self._tile_item(el)

    def stash_pages(self, igs: int, w: int, h: int, limit: int = 300000) -> list[dict]:
        """Các trang rương/túi đang hiện có đồ: [{page, items: [{el, holder, item, rect, name, stack, direct}]}].
        Trang = tổ tiên gần nhất của ô đồ có cạnh ≥ 0.4 × cao màn hình (leo lên các cha cùng khung). direct = ô nằm thẳng dưới trang
        (ô craft giữa tab Currency), không nằm trong lưới ô con."""
        ui = self.ptr(igs + IGS_UIROOT)
        q, seen, slots = [ui], set(), []
        while q and len(seen) < limit:
            el = q.pop()
            if not canon(el) or el in seen:
                continue
            seen.add(el)
            if el != ui and not self.ui_visible(el):
                continue
            kids = self.ui_children(el)
            q += kids
            it = self._tile_item(el)
            if it:
                slots.append((el, it))
        pages = {}
        for el, it in slots:
            holder, page, cur = self.ptr(el + UI_PARENT), 0, el
            for _ in range(12):
                cur = self.ptr(cur + UI_PARENT)
                if not canon(cur) or cur == ui:
                    break
                r = self.ui_rect(cur, w, h)
                if r and r[2] >= 0.4 * h and r[3] >= 0.4 * h:
                    page = cur          # leo tiếp khi cha cùng khung (lưới currency nằm trong trang cùng cỡ)
                    for _ in range(4):
                        par = self.ptr(page + UI_PARENT)
                        pr = self.ui_rect(par, w, h) if canon(par) and par != ui else None
                        if not pr or max(abs(a - b) for a, b in zip(pr, r)) > 2:
                            break
                        page = par
                    break
            if not page:
                continue
            idn = self.item_identity(it)
            pages.setdefault(page, []).append({
                "el": el, "holder": holder, "item": it, "rect": self.ui_rect(el, w, h), "name": idn["name"],
                "stack": idn["stack"], "rarity": idn["rarity"], "art": idn["art"], "identified": idn["identified"],
                "direct": self.ptr(holder + UI_PARENT) == page,
                "stackable": bool(self.component(it, "Stack"))})
        return [{"page": p, "rect": self.ui_rect(p, w, h), "items": v} for p, v in pages.items()]

    def _recipe_rows(self, lst: int, w: int, h: int) -> list[tuple]:
        """Các dòng đang thấy của 1 danh sách công thức: [(chữ "3x Tên", ô chữ)]. Vùng thấy = tổ tiên đầu tiên
        thấp hơn danh sách (danh sách cuộn nằm trong khung cố định) – dòng ngoài vùng đó đang bị cuộn khuất."""
        lr = self.ui_rect(lst, w, h)
        if not lr:
            return []
        view, cur = None, lst
        for _ in range(6):
            cur = self.ptr(cur + UI_PARENT)
            r = self.ui_rect(cur, w, h) if canon(cur) else None
            if r is None:
                break
            if r[3] < lr[3] - 2:
                view = r
                break
        out = []
        for row in self.ui_children(lst)[:2000]:
            if not self.ui_visible(row):
                continue
            kids = self.ui_children(row)[:16]
            t = self.ui_text(kids[0]).strip() if kids else ""
            if not RECIPE.fullmatch(t):
                continue
            rect = self.ui_rect(kids[0], w, h)
            if not rect:
                continue
            cy = rect[1] + rect[3] / 2
            if view and not view[1] <= cy <= view[1] + view[3]:
                continue
            out.append((t, rect))
        return out

    def recipes(self, igs: int, w: int, h: int, limit: int = 300000) -> list[tuple]:
        """Bảng ghép rune (Expedition) đang mở: [(chữ phần thưởng "3x Perfect Exalted Orb", ô chữ)] các dòng đang thấy.
        Mỗi dòng = 1 phần tử có con đầu là chữ "Nx tên"; các dòng là con của 1 danh sách (cuộn được).
        Nhớ danh sách đã tìm (_recipe_list) để lần sau khỏi quét cả cây giao diện."""
        cached = getattr(self, "_recipe_list", 0)
        if cached and canon(cached) and self.ui_visible(cached):
            rows = self._recipe_rows(cached, w, h)
            if rows:
                return rows
        self._recipe_list = 0
        ui = self.ptr(igs + IGS_UIROOT)
        q, seen = [ui] if ui else [], set()
        while q and len(seen) < limit:
            el = q.pop()
            if not canon(el) or el in seen:
                continue
            seen.add(el)
            if el != ui and not self.ui_visible(el):
                continue
            kids = self.ui_children(el)
            if len(kids) >= 5:
                first = self.ui_children(kids[0])[:16]
                if first and RECIPE.fullmatch(self.ui_text(first[0]).strip()):
                    rows = self._recipe_rows(el, w, h)
                    if rows:
                        self._recipe_list = el
                        return rows
            q += kids
        return []

    def world_item(self, e: Entity) -> int:
        wi = self.component(e.addr, "WorldItem")
        return self.ptr(wi + WORLDITEM_ITEM) if wi else 0

    def _tile_item(self, tile: int) -> int:
        for off in REWARD_TILE_ITEM:
            it = self.ptr(tile + off) if canon(tile) else 0
            if it and self.component(it, "RenderItem"):
                return it
        return 0

    def _reward_grid(self, parent: int, need: int) -> int:
        best, best_n = 0, 0

        def check(c):
            nonlocal best, best_n
            kids = self.ui_children(c) if canon(c) and self.ui_visible(c) else []
            if not 1 <= len(kids) <= 128:
                return
            n = sum(1 for k in kids if self._tile_item(k))
            if n >= need and n > best_n and n * 2 >= len(kids):
                best, best_n = c, n
        kids = self.ui_children(parent)[:256]
        for c in kids:
            check(c)
        if not best:
            for c in kids:
                for g in self.ui_children(c)[:128] if canon(c) else []:
                    check(g)
        return best

    def reward_tiles(self, igs: int, w: int, h: int, limit: int = 20000) -> list[dict]:
        """Phần thưởng Ritual / War Spoils / War Provisions đang mở: [{item identity…, rect}]. Rỗng nếu đóng."""
        ui = self.ptr(igs + IGS_UIROOT)
        signs, q, seen = [], [ui], set()
        while q and len(seen) < limit and len(signs) < 8:
            el = q.pop()
            if not canon(el) or el in seen:
                continue
            seen.add(el)
            if el != ui and not self.ui_visible(el):
                continue
            q += self.ui_children(el)
            t = self.ui_text(el).strip().lower()
            if t and (any(k in t for k in REWARD_SIGNS) or t in WAR_SIGNS):
                signs.append((el, t in WAR_SIGNS))
        grid = 0
        for need in (2, 1):
            for el, war in signs:
                if need == 1 and not war:
                    continue
                cur = el
                for _ in range(8):
                    if not cur or cur == ui or grid:
                        break
                    grid = self._reward_grid(cur, need)
                    cur = self.ptr(cur + UI_PARENT)
                if grid:
                    break
            if grid:
                break
        out = []
        for tile in self.ui_children(grid) if grid else []:
            it = self._tile_item(tile)
            rect = self.ui_rect(tile, w, h) if it else None
            if rect:
                out.append({**self.item_identity(it), "rect": rect})
        return out

