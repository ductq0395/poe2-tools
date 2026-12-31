"""Gợi ý xếp quân Battlefield (Conquerors): chấm điểm từng (quân, ô) theo trait / tag / kháng trong
ConquerorsTroopTypes.dat, rồi tìm cách xếp tốt nhất bằng quy hoạch động bitmask. Port từ BattlefieldAdvisor.cs
của POE2Radar (MIT). Chỉ gợi ý, không xếp hộ."""
from __future__ import annotations

import math

SIEGE_LANE = 2          # ô siege: hàng sau, làn 3


def has(lst, key):
    k = key.lower()
    return any(x.lower() == k for x in lst)


def score_placement(unit: dict, lane: int, front: bool, ef: list, eb: list) -> tuple[float, str]:
    t = unit["troop"]
    P, T, R = t["props"], t["tags"], t["res"]
    melee, ranged = has(T, "Melee"), has(T, "Ranged")
    healer = "heals" in t["desc"].lower() or any(has(P, k) for k in ("BuffsAllies", "BuffAlliedLife", "MotivatingPercent", "AlliesIntangible"))
    tank = has(P, "Sturdy") or has(P, "BlocksRanged") or has(R, "PhysicalResistant")
    fire = has(P, "DamageFire") or has(P, "EmpowersMeleeWithFire")
    cold = has(P, "DamageCold")
    light = has(P, "DamageLightning") or has(P, "EmpowersWithLightning")
    elem = fire or cold or light
    breaks = has(P, "ArmourBreaking")
    cw = min(1.35, max(0.20, math.log2(unit["count"] + 1) / 6))
    st = {"score": 0.0, "pos": (0.0, ""), "neg": (0.0, "")}

    def add(d, label):
        st["score"] += d
        if d > st["pos"][0] and label:
            st["pos"] = (d, label)
        if d < st["neg"][0] and label:
            st["neg"] = (d, label)

    if front:
        if melee and not healer:
            add(24 * cw, "Front tank" if tank else "Front melee")
        elif ranged or healer:
            add(-28, "Frail in front")
        if tank:
            add(14 * cw, "Front tank")
        if has(P, "DazesFrontline") or has(P, "Unstoppable"):
            add(10 * cw, "Frontline")
    else:
        if ranged or healer or has(P, "TargetsBackLine"):
            add(24 * cw, "Back healer" if healer else "Back ranged")
        elif melee and not has(P, "ThrownWeapon"):
            add(-18, "Melee in back")
        if healer and lane in (1, 2):
            add(8 * cw, "Center heals")

    def enemy(es, mult):
        if not es or es["count"] <= 0:
            return
        et = es["troop"]
        EP, ET, ER = et["props"], et["tags"], et["res"]
        th = min(1.5, max(0.45, math.log2(es["count"] + 1) / 8)) * mult * cw
        for prop, tag, wgt, lab in (("EffectiveUndead", "Undead", 42, "vs Undead"), ("EffectiveBeasts", "Beast", 42, "vs Beasts"),
                                    ("EffectiveHumans", "Human", 34, "vs Humans"), ("EffectiveLightweight", "Lightweight", 34, "vs Light"),
                                    ("EffectiveGargantuan", "Gargantuan", 42, "vs Giant")):
            if has(P, prop) and has(ET, tag):
                add(wgt * th, lab)
        blocks, physr, unholy = has(EP, "BlocksRanged"), has(ER, "PhysicalResistant"), has(EP, "UnholyMagic")
        eranged = has(ET, "Ranged") or has(EP, "ThrownWeapon")
        if breaks and (blocks or physr):
            add(34 * th, "Breaks armor")
        if has(P, "ImmunityUndeadMagic") and unholy:
            add(36 * th, "Anti-Unholy")
        if has(P, "TargetsBackLine") and not es["front"] and (unholy or eranged or has(EP, "BuffsAllies")):
            add(28 * th, "Snipes back")
        if has(P, "BlocksRanged") and front and eranged:
            add(24 * th, "Blocks rng")
        if has(P, "DazeRanged") and eranged:
            add(24 * th, "Dazes rng")
        if fire and has(ER, "FireVulnerable"):
            add(28 * th, "Fire vs weak")
        if fire and has(ER, "FireResistant"):
            add(-22 * th, "Fire resisted")
        if cold and has(ER, "ColdVulnerable"):
            add(28 * th, "Cold vs weak")
        if light and has(ER, "LightningVulnerable"):
            add(28 * th, "Ltng vs weak")
        if light and has(ER, "LightningResistant"):
            add(-22 * th, "Ltng resisted")
        if elem and physr:
            add(30 * th, "Elem vs PhysR")
        if ranged and not breaks and blocks:
            add((-10 if elem else -24) * th, "Blocked by shield")
        if not elem and not breaks and physr:
            add(-18 * th, "Phys resisted")
        if front and has(R, "PhysicalResistant") and not any(has(EP, k) for k in ("DamageFire", "DamageCold", "DamageLightning")):
            add(18 * th, "Phys tank")
        if has(R, "FireVulnerable") and (has(EP, "DamageFire") or has(EP, "EmpowersMeleeWithFire")):
            add(-28 * th, "Weak to Fire!")
        if has(R, "ColdVulnerable") and has(EP, "DamageCold"):
            add(-28 * th, "Weak to Cold!")
        if has(R, "LightningVulnerable") and (has(EP, "DamageLightning") or has(EP, "EmpowersWithLightning")):
            add(-28 * th, "Weak to Ltng!")

    enemy(ef[lane], 1.0 if front else 0.75)
    enemy(eb[lane], 0.55 if front else (1.2 if has(P, "TargetsBackLine") else 0.85))
    if has(P, "EffectiveBeasts") and not any(e and has(e["troop"]["tags"], "Beast") for e in ef + eb):
        add(-8, "No Beasts")
    n = (ef[lane]["count"] if ef[lane] else 0) + (eb[lane]["count"] if eb[lane] else 0)
    if n > 0:
        st["score"] += math.log2(n + 1) * cw * 0.8
    pos, neg = st["pos"], st["neg"]
    why = pos[1] if pos[0] >= 18 else neg[1] if neg[0] <= -16 else pos[1] or ("Frontline" if front else "Backline")
    return st["score"], why


def grade(score: float, unit: dict) -> str:
    if unit["count"] <= 1:
        return "weak"
    return "strong" if score >= 42 else "good" if score >= 18 else "neutral" if score >= 0 else "weak"


def solve(snap: dict, reserve_siege: bool) -> dict:
    units = []
    for p in snap["players"]:
        if p["count"] > 0 and 1 <= p["slot"] <= 8 and all(u["slot"] != p["slot"] for u in units):
            units.append(p)
    units = units[:8]
    ef, eb = [None] * 4, [None] * 4
    for e in snap["enemies"]:
        if 0 <= e["lane"] <= 3:
            (ef if e["front"] else eb)[e["lane"]] = e
    cells = [(lane, front, f"{'F' if front else 'B'}{lane + 1}", reserve_siege and lane == SIEGE_LANE and not front)
             for lane in range(4) for front in (False, True)]
    open_cells = [c for c in cells if not c[3]]
    m, n = len(open_cells), len(units)
    sc = [[score_placement(u, c[0], c[1], ef, eb) for u in units] for c in open_cells]
    NEG = float("-inf")
    dp = [[NEG] * (1 << n) for _ in range(m + 1)]
    ch = [[-1] * (1 << n) for _ in range(m + 1)]
    dp[0][0] = 0
    for ci in range(m):
        for mask in range(1 << n):
            cur = dp[ci][mask]
            if cur == NEG:
                continue
            if n < m and cur > dp[ci + 1][mask]:
                dp[ci + 1][mask], ch[ci + 1][mask] = cur, -1
            for ui in range(n):
                if mask >> ui & 1:
                    continue
                nm, v = mask | 1 << ui, cur + sc[ci][ui][0]
                if v > dp[ci + 1][nm]:
                    dp[ci + 1][nm], ch[ci + 1][nm] = v, ui
    want = min(m, n)
    best = max((mk for mk in range(1 << n) if bin(mk).count("1") == want), key=lambda mk: dp[m][mk], default=0)
    assign, mk = [-1] * m, best
    for ci in range(m, 0, -1):
        u = ch[ci][mk]
        assign[ci - 1] = u
        if u >= 0:
            mk &= ~(1 << u)
    plan_cells, to_cell, oi = [], {}, 0
    for lane, front, code, siege in cells:
        if siege:
            plan_cells.append({"code": code, "siege": True, "unit": None, "grade": "good", "why": "Siege"})
            continue
        ui = assign[oi]
        if ui >= 0:
            s, why = sc[oi][ui]
            g = grade(s, units[ui])
            plan_cells.append({"code": code, "siege": False, "unit": units[ui], "score": s, "grade": g, "why": why})
            to_cell[units[ui]["slot"]] = (code, g, why)
        else:
            plan_cells.append({"code": code, "siege": False, "unit": None, "grade": "neutral", "why": "Empty"})
        oi += 1
    badges = [{"player": p, **dict(zip(("code", "grade", "why"), to_cell.get(p["slot"], ("BENCH", "weak", "Benched"))))}
              for p in snap["players"]]
    return {"cells": plan_cells, "badges": badges}


GRADE_COLOR = {"strong": "#66e066", "good": "#8fe3ff", "neutral": "#e8e8e8", "weak": "#ff7060"}


def overlay(snap: dict, plan: dict, w: int) -> tuple[list, dict]:
    tags = []
    for b in plan["badges"]:
        x, y, rw, rh = b["player"]["rect"]
        tags.append([x + rw / 2, y - 14, f"{b['code']} · {b['why']}", b["grade"] == "strong", 12])
    lines = [[f"Battlefield · sức mạnh {snap['power']:,} vs địch {snap['enemy_power']:,}", "#9a9488"]]
    by = {c["code"]: c for c in plan["cells"]}
    for row, lab in (("B", "Sau"), ("F", "Trước")):
        parts = []
        for lane in range(1, 5):
            c = by[f"{row}{lane}"]
            parts.append("SIEGE" if c["siege"] else (c["unit"]["troop"]["name"][:14] if c["unit"] else "–"))
        lines.append([f"{lab}: " + " | ".join(parts), "#e8e8e8"])
    for c in plan["cells"]:
        if c["unit"]:
            lines.append([f"{c['code']}: {c['unit']['troop']['name']} ×{c['unit']['count']} – {c['why']}", GRADE_COLOR[c["grade"]]])
    return tags, {"x": w - 620, "y": 120, "lines": lines}
