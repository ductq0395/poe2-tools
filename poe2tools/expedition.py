"""Expedition: đọc encounter từ bộ nhớ game + tìm chỗ đặt mìn (port Poe2Expedition.cs / ExpeditionPlanner.cs
của POE2Radar, MIT). Chỉ gợi ý vị trí, không đặt hộ.

Đọc: detonator, remnant (ExpeditionRelic + mod Upside/Downside), marker (Animated+0x288 → đường .ao:
quái runic / quái thường / rương các loại), hang + boss của Logbook, mìn đã đặt, số mìn còn lại (HUD),
% bán kính / tầm đặt mìn từ mod khu vực (UiRoot[6]).
Tìm: thuật toán di truyền trên chuỗi điểm nổ (mỗi điểm trong tầm của điểm trước, đi được, không trúng remnant
nguy hiểm), điểm = phần thưởng trúng bán kính nổ nhân hệ số của remnant đã nổ trước đó.
"""
from __future__ import annotations

import math
import random
import re
import time

from .gamemem import IGS_UIROOT, UI_PARENT, UI_SELF, WORLD_TO_GRID, canon

ANIMATED_BASE = 0x288
MAPINFO_CHILD, HUD_CHILD = 6, 103
BASE_RADIUS, BASE_RANGE = 30.0, 87.0
RX_RADIUS = re.compile(r"(\d+)%\s+increased\s+(?:[^\n]*?\s)?Explosive\s+Radius", re.I)
RX_RANGE = re.compile(r"(\d+)%\s+increased\s+(?:[^\n]*?\s)?Explosive\s+Placement\s+Range", re.I)

# remnant nguy hiểm: khoá, nhãn, mẫu id mod, mặc định cảnh báo
DANGER = [
    ("ImmunePhysical", "Physical Immune", ["ImmunePhysicalDamage"], False),
    ("ImmuneFire", "Fire Immune", ["ImmuneFireDamage"], False),
    ("ImmuneCold", "Cold Immune", ["ImmuneColdDamage"], False),
    ("ImmuneLightning", "Lightning Immune", ["ImmuneLightningDamage"], False),
    ("ImmuneChaos", "Chaos Immune", ["ImmuneChaosDamage"], False),
    ("CritImmune", "Crit Immune", ["CannotBeCrit"], False),
    ("AilmentImmune", "Ailment Immune", ["ImmuneStatusAilments"], False),
    ("CurseImmune", "Curse Immune", ["ImmuneToCurses"], False),
    ("NoLeech", "No Leech", ["CannotBeLeechedFrom"], True),
    ("NoFlask", "No Flask Charges", ["GrantNoFlaskCharges"], False),
    ("Cull20", "20% Cull", ["CullingStrikeTwentyPercent", "CullingStrike"], True),
    ("AlwaysCrit", "Always Crit", ["AlwaysCrit"], False),
    ("CannotEvade", "Hits Can't Be Evaded", ["HitsCannotBeEvaded"], False),
    ("OverwhelmArmour", "Ignore Armour", ["IgnoreArmour"], False),
    ("ElemPen", "Elem Penetration", ["ColdPenetration", "FirePenetration", "LightningPenetration"], False),
    ("ElemAilments", "Elem Ailments", ["ElementalAilmentChance"], False),
    ("Bleed", "Bleed on Hit", ["BleedOnHit"], False),
    ("Poison", "Poison on Hit", ["AllDamagePoisons", "PoisonOnHit"], False),
    ("Block", "Monster Block", ["BlockChance"], False),
    ("Regen", "Monster Regen", ["RegenerateLife"], False),
    ("ReducedDmgTaken", "Reduced Dmg Taken", ["ReducedDamageTaken"], False),
    ("IncreasedSpeed", "Increased Speed", ["IncreasedSpeed"], False),
    ("Petrify", "Petrify on Hit", ["PetrifyOnHit"], False),
]
DEFAULT_WARN = {k for k, _l, _m, d in DANGER if d}
# remnant có lợi: khoá, mẫu, áp cho quái, áp cho rương, nhân, cộng
UPSIDE = [
    ("Logbooks", ["LogbookQuantity", "Logbook"], True, True, 1.50, 0.00),
    ("PackSize", ["PackSize"], True, False, 1.25, 0.00),
    ("Artifacts", ["ExpeditionCurrencyQuantity", "Artifact"], True, True, 1.00, 0.45),
    ("Quantity", ["ItemQuantity"], True, True, 1.00, 0.40),
    ("Rarity", ["ItemRarity"], True, True, 1.00, 0.35),
    ("Currency", ["BasicCurrency", "Currency"], True, True, 1.00, 0.45),
    ("RareMagic", ["RareMonsterChance", "MagicMonsterChance"], True, False, 1.00, 0.25),
    ("Uniques", ["Unique"], True, True, 1.00, 0.20),
    ("Waystones", ["Waystone", "ExpeditionMaps"], True, True, 1.00, 0.25),
    ("Experience", ["Experience"], True, False, 1.00, 0.15),
    ("MissingLife", ["MissingLife"], True, False, 1.00, 0.10),
]
OTHER_UPSIDE = (1.0, 0.10)
W = {"runic": 3.0, "runic_log": 3.0, "normal": 0.2, "currency": 2.0, "league": 2.0, "maps": 1.2, "uniques": 1.0,
     "other": 0.8}
CAVE_RUNIC, CAVE_ARTIFACT, BOSS_RUNIC = 3, 3, 10


def classify_marker(sub: str):
    s = sub.lower()
    for key, kind in (("elitemarker", "runic"), ("monstermarker", "normal"), ("chestcurrency", "currency"),
                      ("chestmaps", "maps"), ("chestuniques", "uniques"), ("chesttrinkets", "jewellery"),
                      ("chestjewellery", "jewellery"), ("chestleague", "league"), ("chestexpedition", "league"),
                      ("chestessence", "essence"), ("chestfragments", "fragments"), ("chestarmour", "armour"),
                      ("chestweapon", "weapon"), ("chestmarker", "other")):
        if key in s:
            return kind
    return None


def is_exp(meta: str) -> bool:
    return "Expedition" in meta and (meta.endswith(("/ExpeditionDetonator", "/ExpeditionRelic", "/ExpeditionMarker",
                                                    "/ExpeditionExplosive"))
                                     or any(k in meta for k in ("ExpeditionSubareaEntrance", "ExpeditionChamber",
                                                                "ExpeditionBossDispenser")))


# ---------------- đọc bộ nhớ ----------------

class ExpeditionState:
    """Gom dần trạng thái encounter trong 1 khu vực (marker chỉ đọc 1 lần)."""

    def __init__(self):
        self.reset(None)

    def reset(self, area):
        self.area = area
        self.bonus = None
        self.max_exp = 0
        self.det = None
        self.detonated = False
        self.remnants: dict = {}
        self.targets: dict = {}
        self._hud = None

    def _animated_meta(self, r, e) -> str:
        an = r.component(e.addr, "Animated")
        base = r.ptr(an + ANIMATED_BASE) if an else 0
        det = r.ptr(base + 0x08) if base else 0
        m = r.stdwstr(det + 0x08) if det else ""
        return m if m.startswith("Metadata/") and m.lower().endswith(".ao") else ""

    def _child(self, r, el, i):
        k = r.ui_children(el) if canon(el) else []
        return k[i] if 0 <= i < len(k) and canon(k[i]) else 0

    def _shown(self, r, el):
        for _ in range(16):
            if not el:
                return True
            if not r.ui_visible(el):
                return False
            p = r.ptr(el + UI_PARENT)
            if p == el:
                return True
            el = p
        return True

    def _counter(self, r, panel):
        if not panel or r.ptr(panel + UI_SELF) != panel:
            return 0
        c = self._child
        hint = c(r, c(r, c(r, panel, 1), 0), 0)
        if not hint or "place explosives" not in r.ui_text(hint).lower():
            return 0
        cnt = c(r, c(r, c(r, c(r, c(r, panel, 1), 1), 0), 0), 0)
        return cnt if cnt and self._shown(r, cnt) else 0

    def _remaining(self, r, igs) -> int:
        if self._hud:
            cnt = self._counter(r, self._hud[0])
            t = r.ui_text(cnt).strip() if cnt == self._hud[1] else ""
            if t.isdigit():
                return int(t)
        self._hud = None
        root = r.ptr(igs + IGS_UIROOT)
        kids = r.ui_children(root) if root else []
        order = ([HUD_CHILD] if HUD_CHILD < len(kids) else []) + [i for i in range(len(kids)) if i != HUD_CHILD]
        for i in order:
            hud = kids[i]
            if not canon(hud) or not self._shown(r, hud):
                continue
            panel = self._child(r, self._child(r, hud, 10), 17)
            cnt = self._counter(r, panel)
            t = r.ui_text(cnt).strip() if cnt else ""
            if t.isdigit() and int(t) <= 99:
                self._hud = (panel, cnt)
                return int(t)
        return -1

    def _bonuses(self, r, igs):
        root = r.ptr(igs + IGS_UIROOT)
        info = self._child(r, root, MAPINFO_CHILD) if root else 0
        rad = rng = 0
        q, seen, texts = [info] if info else [], set(), set()
        while q and len(seen) < 800:
            el = q.pop()
            if not canon(el) or el in seen:
                continue
            seen.add(el)
            t = r.ui_text(el)
            if len(t) > 10 and "explosive" in t.lower() and t not in texts:
                texts.add(t)
                m = RX_RADIUS.search(t)
                rad += int(m.group(1)) if m else 0
                m = RX_RANGE.search(t)
                rng += int(m.group(1)) if m else 0
            k = r.ui_children(el)
            if len(k) <= 64:
                q += k
        return min(rad, 500), min(rng, 500)

    def read(self, r, a: dict, ents: list) -> dict | None:
        if a["area"] != self.area:
            self.reset(a["area"])
        placed = []
        for e in ents:
            m = e.meta
            if not is_exp(m):
                continue
            g = e.grid
            if g[0] < 0 or g[1] < 0:
                continue
            if m.endswith("/ExpeditionDetonator"):
                self.det = (g, e.world[2])
                if r.icon(e)[1]:
                    self.detonated = True
            elif m.endswith("/ExpeditionExplosive"):
                placed.append(g)
            elif m.endswith("/ExpeditionRelic"):
                mods = r.mods(e)
                if mods or e.id not in self.remnants:
                    self.remnants[e.id] = {"grid": g, "z": e.world[2], "mods": list(mods)}
            elif m.endswith("/ExpeditionMarker"):
                if e.id in self.targets or len(self.targets) >= 2048:
                    continue
                sub = self._animated_meta(r, e)
                kind = classify_marker(sub) if sub else None
                if kind:
                    self.targets[e.id] = {"grid": g, "z": e.world[2], "kind": kind}
            elif "ExpeditionSubareaEntrance" in m or "ExpeditionChamber" in m:
                self.targets[e.id] = {"grid": g, "z": e.world[2], "kind": "cave"}
            elif "ExpeditionBossDispenser" in m:
                self.targets[e.id] = {"grid": g, "z": e.world[2], "kind": "boss"}
        if not self.det:
            return None
        if self.bonus is None:
            self.bonus = self._bonuses(r, a["igs"])
        rem = self._remaining(r, a["igs"])
        if rem >= 0:
            self.max_exp = max(self.max_exp, rem + len(placed))
        rad, rng = self.bonus
        return {"det": self.det[0], "det_z": self.det[1], "detonated": self.detonated,
                "logbook": a["code"].lower().startswith("expeditionlogbook_"), "total": self.max_exp, "remaining": rem,
                "radius": BASE_RADIUS * (100 + rad) / 100, "range": BASE_RANGE * (100 + rng) / 100,
                "radius_pct": rad, "range_pct": rng,
                "remnants": list(self.remnants.values()), "targets": list(self.targets.values()), "placed": placed}


# ---------------- tìm đường đặt mìn ----------------

def warn_reason(mods: list, warn: set):
    if not mods:
        return "Remnant chưa đọc được mod"
    for key, label, subs, _d in DANGER:
        if key in warn and any(s.lower() in m.lower() for m in mods for s in subs):
            return label
    return None


class Env:
    def __init__(self, snap: dict, walk, warn: set, explosives: int = 0):
        self.radius, self.range = min(snap["radius"], 200), min(snap["range"], 300)
        self.r2, self.range2 = self.radius ** 2, self.range ** 2
        self.max = max(0, min(40, explosives or snap["total"]))
        self.start = snap["det"]
        self.walk = walk
        self.relics, self.warns, self.warn_pins = [], [], []
        for r in snap["remnants"]:
            why = warn_reason(r["mods"], warn)
            x, y = r["grid"]
            if why:
                self.warn_pins.append((r["grid"], why))
                self.relics.append((x, y, True, False, 0, 0, 0, 0))
                self.warns.append((x, y))
                continue
            dup, mm, mi, cm, ci, any_up = False, 1.0, 0.0, 1.0, 0.0, False
            for mod in r["mods"]:
                lo = mod.lower()
                if "elitesduplicated" in lo:
                    dup = any_up = True
                    continue
                if ("upside" not in lo and "expeditionrelicmodifier" not in lo) or "downside" in lo:
                    continue
                hit = next((u for u in UPSIDE if any(s.lower() in lo for s in u[1])), None)
                chest, mon = "chest" in lo, "monster" in lo or "elite" in lo
                if hit:
                    _k, _s, am, ac, mul, inc = hit
                    to_m, to_c = mon or (not chest and am), chest or (not mon and ac)
                else:
                    (mul, inc), to_m, to_c = OTHER_UPSIDE, not chest, chest
                if to_m:
                    mm, mi = mm * mul, mi + inc
                if to_c:
                    cm, ci = cm * mul, ci + inc
                any_up = True
            if any_up:
                self.relics.append((x, y, False, dup, mm, mi, cm, ci))
        self.loot, self.goals = [], []          # (x, y, quái?, runic?, trọng số)
        rw = W["runic_log"] if snap["logbook"] else W["runic"]
        for t in snap["targets"]:
            x, y = t["grid"]
            k = t["kind"]
            if k == "runic":
                self.loot.append((x, y, True, True, rw))
            elif k == "normal":
                self.loot.append((x, y, True, False, W["normal"]))
            elif k == "cave":
                self.loot += [(x, y, True, True, W["runic_log"])] * CAVE_RUNIC + [(x, y, False, False, W["league"])] * CAVE_ARTIFACT
                self.goals.append(((x, y), CAVE_RUNIC * W["runic_log"] + CAVE_ARTIFACT * W["league"]))
            elif k == "boss":
                self.loot += [(x, y, True, True, W["runic_log"])] * BOSS_RUNIC
                self.goals.append(((x, y), BOSS_RUNIC * W["runic_log"]))
            else:
                self.loot.append((x, y, False, False, W.get(k, W["other"])))
        self.goals.sort(key=lambda g: -g[1])
        sx, sy = self.start
        self.excl = (sx - 6, sy - 6, sx + 6, sy + 6)

    def walkable(self, x, y):
        if not (math.isfinite(x) and math.isfinite(y)) or x < 0 or y < 0:
            return False
        if self.walk is None:
            return True
        gx, gy = int(x), int(y)
        return gy < self.walk.shape[0] and gx < self.walk.shape[1] and self.walk[gy, gx] > 0

    def hits_warn(self, p):
        pr2 = (self.radius + 1.5) ** 2
        return any((wx - p[0]) ** 2 + (wy - p[1]) ** 2 <= pr2 for wx, wy in self.warns)

    def valid(self, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        d2 = dx * dx + dy * dy
        if d2 < 1 or d2 > self.range2:
            return False
        x0, y0, x1, y1 = self.excl
        if x0 <= b[0] <= x1 and y0 <= b[1] <= y1:
            return False
        return self.walkable(a[0] + dx * .5, a[1] + dy * .5) and self.walkable(b[0], b[1])

    def score(self, path, detail=False):
        prev = self.start
        for i, p in enumerate(path):
            if not self.valid(prev, p) or self.hits_warn(p) or any((q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 < 1 for q in path[:i]):
                return (float("-inf"), []) if detail else float("-inf")
            prev = p
        rhit, lhit = [False] * len(self.relics), [False] * len(self.loot)
        total, poisoned, warns = 0.0, False, 0
        mm, mi, cm, ci, dup = 1.0, 0.0, 1.0, 0.0, 1.0
        steps = []
        for p in path:
            nrel = nloot = 0
            for i, (x, y, w, d, a1, a2, b1, b2) in enumerate(self.relics):
                if not rhit[i] and (x - p[0]) ** 2 + (y - p[1]) ** 2 <= self.r2:
                    rhit[i] = True
                    if w:
                        poisoned, warns = True, warns + 1
                    else:
                        nrel += 1
                        dup *= 2 if d else 1
                        mm, mi, cm, ci = mm * a1, mi + a2, cm * b1, ci + b2
            local = 0.0
            if not poisoned:
                mf, cf = mm * (1 + mi), cm * (1 + ci)
                for i, (x, y, mon, runic, wt) in enumerate(self.loot):
                    if not lhit[i] and (x - p[0]) ** 2 + (y - p[1]) ** 2 <= self.r2:
                        lhit[i] = True
                        nloot += 1
                        local += wt * mf * (dup if runic else 1) if mon else wt * cf
            total += local
            steps.append({"grid": p, "gain": local, "remnants": nrel, "loot": nloot})
        total -= warns * 1000
        return (total, steps) if detail else total

    # --- bước đi ---
    def step_toward(self, cur, goal):
        dx, dy = goal[0] - cur[0], goal[1] - cur[1]
        dist = math.hypot(dx, dy)
        if dist < 1:
            return None
        if dist <= self.range:
            g = (round(goal[0]), round(goal[1]))
            if self.valid(cur, g) and not self.hits_warn(g):
                return g
            for deg in range(0, 360, 30):
                c = (round(goal[0] + math.cos(math.radians(deg)) * self.radius * .65),
                     round(goal[1] + math.sin(math.radians(deg)) * self.radius * .65))
                if self.valid(cur, c) and not self.hits_warn(c):
                    return c
        base = math.atan2(dy, dx)
        for sc in (.94, .78, .62, .45):
            st = min(dist, self.range * sc)
            if st < 8:
                continue
            for deg in (0, 15, -15, 30, -30, 48, -48, 68, -68, 90, -90):
                a = base + math.radians(deg)
                c = (round(cur[0] + math.cos(a) * st), round(cur[1] + math.sin(a) * st))
                if self.valid(cur, c) and not self.hits_warn(c):
                    return c
        return None

    def rand_pt(self, center, radius, rng):
        radius = max(1.0, radius)
        ln = max(1.0, radius if rng.random() < .5 else max(rng.random(), rng.random()) * radius)
        a = rng.random() * 2 * math.pi
        x, y = round(center[0] + math.cos(a) * ln), round(center[1] + math.sin(a) * ln)
        while (x - center[0]) ** 2 + (y - center[1]) ** 2 > radius * radius:
            ddx, ddy = x - center[0], y - center[1]
            if abs(ddx) > abs(ddy):
                x -= int(math.copysign(1, ddx))
            else:
                y -= int(math.copysign(1, ddy))
        return x, y

    def next_valid(self, origin, prev, radius, rng):
        r = radius
        for _ in range(64):
            c = self.rand_pt(origin, r, rng)
            if self.valid(prev, c) and not self.hits_warn(c):
                return c
            r *= .96
        return None

    def walk_to(self, path, cur, goal, budget):
        g = 0
        while len(path) < self.max and g < budget and (cur[0] - goal[0]) ** 2 + (cur[1] - goal[1]) ** 2 > self.r2:
            g += 1
            nxt = self.step_toward(cur, goal)
            if not nxt:
                break
            path.append(nxt)
            cur = nxt
        return cur

    def fill(self, path, cur, rng):
        while len(path) < self.max:
            nxt = self.next_valid(cur, cur, self.range, rng)
            if not nxt or nxt in path:
                break
            path.append(nxt)
            cur = nxt
        return path

    def chain(self, rng, shuffle):
        path, cur, seen = [], self.start, set()
        for _ in range(min(len(self.goals), 8)):
            rem = self.max - len(path)
            if rem <= 0:
                break
            best, bm = None, float("-inf")
            for i, (g, wt) in enumerate(self.goals):
                if i in seen:
                    continue
                if any((p[0] - g[0]) ** 2 + (p[1] - g[1]) ** 2 <= self.r2 for p in path):
                    seen.add(i)
                    continue
                hops = max(1, math.ceil(max(0, math.dist(cur, g) - self.radius) / (self.range * .85)))
                if hops > rem:
                    continue
                m = wt / hops ** .75 * ((.4 + rng.random() * 1.2) if shuffle else 1)
                if m > bm:
                    best, bm = i, m
            if best is None:
                break
            seen.add(best)
            cur = self.walk_to(path, cur, self.goals[best][0], rem)
        return self.fill(path, cur, rng)

    def initial(self, rng):
        if self.goals and rng.random() < .6:
            return self.chain(rng, rng.random() < .8)
        path, cur = [], self.start
        good = [r for r in self.relics if not r[2]]
        if rng.random() < .5 and (good or self.loot):
            if good and (not self.loot or rng.random() < 2 / 3):
                r = rng.choice(good)
            else:
                r = rng.choice(self.loot)
            cur = self.walk_to(path, cur, (r[0], r[1]), self.max)
        return self.fill(path, path[-1] if path else self.start, rng)

    def mutate(self, orig, rng):
        if not orig:
            return self.initial(rng)
        path = list(orig)
        for _ in range(rng.randint(1, 3)):
            if rng.random() < .5 and self._skip_insert(path, rng):
                continue
            if rng.random() < .5 and self._swap(path, rng):
                continue
            i = rng.randrange(len(path))
            prev, cur = (self.start if i == 0 else path[i - 1]), path[i]
            for _t in range(10):
                if rng.random() < .5:
                    c = self.next_valid(prev, prev, self.range, rng) or cur
                else:
                    c = self.next_valid(cur, prev, max(self.range - math.dist(prev, cur), self.range * .2), rng) or cur
                if self.valid(prev, c) and (i == len(path) - 1 or self.valid(c, path[i + 1])):
                    path[i] = c
                    break
        return path

    def _skip_insert(self, path, rng):
        inner = len(path) - 2
        if inner <= 0:
            return False
        off = rng.randint(0, inner)
        if off == inner:
            k = rng.randrange(inner)
            mid = (round((path[k][0] + path[k + 1][0]) / 2), round((path[k][1] + path[k + 1][1]) / 2))
            if self.valid(path[k], mid) and self.valid(mid, path[k + 1]):
                path.pop()
                path.insert(k + 1, mid)
                return True
            off = 0
        for i in range(inner):
            k = 1 + (i + off) % inner
            if self.valid(path[k - 1], path[k + 1]):
                path.pop(k)
                nxt = self.next_valid(path[-1], path[-1], self.range, rng)
                if nxt:
                    path.append(nxt)
                return True
        return False

    def _swap(self, path, rng):
        inner = len(path) - 3
        if inner <= 0:
            return False
        off = rng.randrange(inner)
        for i in range(inner):
            k = 1 + (i + off) % inner
            if self.valid(path[k - 1], path[k + 1]) and self.valid(path[k], path[k + 2]):
                path[k], path[k + 1] = path[k + 1], path[k]
                return True
        return False


def solve(snap: dict, walk, warn: set | None = None, seconds: float = 3.0, pop: int = 40, seed=None,
          explosives: int = 0) -> dict:
    env = Env(snap, walk, DEFAULT_WARN if warn is None else warn, explosives)
    if env.max <= 0:
        return {"steps": [], "score": 0, "warnings": env.warn_pins, "iters": 0, "env": env}
    rng = random.Random(seed)
    t0 = time.time()
    batch = ([env.chain(rng, False)] if env.goals else [])
    while len(batch) < pop * 2 and time.time() - t0 < seconds:
        batch.append(env.initial(rng))
    best, best_s, iters = (batch[0] if batch else []), float("-inf"), 0
    while batch and time.time() - t0 < seconds:
        scored = sorted(((env.score(p), p) for p in batch), key=lambda x: -x[0])
        iters += 1
        if scored[0][0] > best_s:
            best_s, best = scored[0]
        keep = [p for _s, p in scored[:pop]]
        nb = [env.mutate(p, rng) if rng.random() < .5 else p for _pass in range(2) for p in keep]
        nb.append(best)
        nb += [env.initial(rng) for _ in range(pop // 2) if time.time() - t0 < seconds]
        batch = nb
    total, steps = env.score(best, detail=True) if best else (0, [])
    if total == float("-inf"):
        total, steps = 0, []
    return {"steps": steps, "score": total, "warnings": env.warn_pins, "iters": iters, "env": env}
