"""Kiểm offline: bộ giải lộ trình Sekhemas, khung flip Currency Exchange, luật mod nguy hiểm của radar."""
import math
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from poe2tools import mechanics as m
td = m.trial_data(); print(len(td["rooms"]), "rooms", len(td["aff"]), "afflictions")
R = lambda l, i, t, rw, af="": {"id": (l, i), "type_id": t, "reward_id": rw, "affliction": af, "center": (0, 0), "rect": (100*l, 100*i, 50, 50)}
rooms = [R(0,0,"Caverns_Explore_01",""), R(1,0,"Caverns_Gauntlet_01","TreasureKeyGold"), R(1,1,"Caverns_Explore_02","TreasureWaterMinor"),
         R(2,0,"Caverns_Arena_01","", list(td["aff"].values())[0]), R(2,1,"Caverns_Ritual_01","TreasureChestSilver"), R(3,0,"Caverns_Boss_01","")]
for r in rooms: r["type"], r["reward"] = m.room_type(r["type_id"]), m.reward_name(r["reward_id"])
links = [((0,0),(1,0),1), ((0,0),(1,1),1), ((1,0),(2,0),2), ((1,1),(2,1),2), ((1,1),(2,0),2), ((2,0),(3,0),2), ((2,1),(3,0),2)]
floor = {"rooms": rooms, "links": links, "current": (0,0), "res": {"water": 1, "bronze": 0, "silver": 0, "gold": 0, "honour": 80}}
plan = m.solve_trial(floor, "balanced"); print("route", plan["route"])
assert plan["route"][-1] == (3,0)
print(m.trial_overlay(floor, plan, 3440)[2]["lines"])
# ---- Currency Exchange: khung flip ----
import time as _t
prism = {"name": "Gemcutter's Prism", "chaos_price": 0.2635, "via_div": 0.3255, "items_per_div": 57.05,
         "vol_chaos": 627.2, "vol_div": 531.7,
         "orders": {"buy": {"have": "Chaos Orb", "have_n": 5, "want": None, "want_n": 19},
                    "sell": {"have": None, "have_n": 57, "want": "Divine Orb", "want_n": 1}, "eff_pct": 23.8}}
fd = {"scanned_at": _t.time() - 600, "div_chaos": 18.57, "items": [prism]}
book = {"offered": [(5, 19, 705), (1, 4, 1422)], "wanted": [], "have": 19, "rect": (100, 100, 800, 600),
        "have_name": "Gemcutter's Prism", "want_name": "Chaos Orb"}
L = [t for t, _ in m.flip_panel(book, fd, 3440, 1440)["lines"]]; print(L)
assert any("Bán lấy Divine lời hơn" in t for t in L) and any("Đang nhận Chaos: thiệt" in t for t in L)
assert not any(ch in "".join(L) for ch in "→≈↔")          # font overlay thiếu các ký tự này
book.update(want_name="Divine Orb", offered=[(1, 56, 30)])
L = [t for t, _ in m.flip_panel(book, fd, 3440, 1440)["lines"]]
assert any("Đang nhận Divine: đúng rồi" in t for t in L), L
book.update(have_name="Chaos Orb", want_name="Gemcutter's Prism", offered=[(19, 5, 800)])
L = [t for t, _ in m.flip_panel(book, fd, 3440, 1440)["lines"]]
assert any("Mua bằng Chaos rẻ hơn" in t for t in L) and any("Đang trả Chaos: đúng rồi" in t for t in L), L
book.update(have_name="Orb of Nothing", want_name="Chaos Orb")
L = [t for t, _ in m.flip_panel(book, fd, 3440, 1440)["lines"]]
assert any("Chưa có trong dữ liệu Flip" in t for t in L) or any("Cặp Chaos" in t for t in L), L
book.update(have_name="Divine Orb", want_name="Chaos Orb", offered=[(18, 1, 100)])
L = [t for t, _ in m.flip_panel(book, fd, 3440, 1440)["lines"]]
assert "Sàn lúc này: 1 div = 18 c" in L, L

from poe2tools import radar
rules = radar.threat_rules("Proximity, Aura+Cold")
assert radar.threat_match(("MonsterProximityShield",), rules) == "MonsterProximityShield"
assert radar.threat_match(("MonsterAuraFire",), rules) == ""
assert radar.threat_match(("MonsterAuraX", "ColdDamage"), rules) == "MonsterAuraX+ColdDamage"
print("TẤT CẢ OK")

# ---- Battlefield ----
from poe2tools import battlefield as bf
T = lambda name, tags, props=(), res=(), desc="": {"id": name, "name": name, "desc": desc, "props": list(props), "tags": list(tags), "res": list(res)}
melee = T("Swordsmen", ["Melee", "Human"], ["Sturdy"])
archer = T("Archers", ["Ranged", "Human"], ["DamageFire"])
undead_slayer = T("Templars", ["Melee"], ["EffectiveUndead"])
snap = {"siege": True, "power": 1000, "enemy_power": 900,
        "players": [{"slot": 1, "count": 50, "troop": melee, "rect": (0, 0, 10, 10)},
                    {"slot": 2, "count": 40, "troop": archer, "rect": (20, 0, 10, 10)},
                    {"slot": 3, "count": 30, "troop": undead_slayer, "rect": (40, 0, 10, 10)}],
        "enemies": [{"lane": 0, "front": True, "count": 60, "troop": T("Skeletons", ["Undead", "Melee"], res=["FireVulnerable"])},
                    {"lane": 1, "front": True, "count": 20, "troop": T("Wolves", ["Beast", "Melee"])}]}
plan = bf.solve(snap, reserve_siege=True)
where = {b["player"]["troop"]["name"]: b["code"] for b in plan["badges"]}
print("battlefield", where)
assert where["Swordsmen"].startswith("F") and where["Archers"].startswith("B")
assert where["Templars"] == "F1", "quân diệt undead phải vào làn có undead"
assert any(c["siege"] and c["code"] == "B3" for c in plan["cells"])

# ---- Expedition ----
import numpy as np
from poe2tools import expedition as ex
walk = np.ones((400, 400), np.uint8)
snapx = {"det": (100, 100), "det_z": 0, "detonated": False, "logbook": False, "total": 4, "remaining": 4,
         "radius": 30, "range": 87, "radius_pct": 0, "range_pct": 0, "placed": [],
         "remnants": [{"grid": (180, 100), "z": 0, "mods": ["ExpeditionRelicUpsideItemQuantity"]},
                      {"grid": (100, 200), "z": 0, "mods": ["ExpeditionRelicDownsideCannotBeLeechedFrom"]}],
         "targets": [{"grid": (230, 110), "z": 0, "kind": "runic"}, {"grid": (260, 100), "z": 0, "kind": "currency"},
                     {"grid": (100, 230), "z": 0, "kind": "runic"}]}
res = ex.solve(snapx, walk, seconds=1.5, seed=1)
print("expedition", res["score"], [s["grid"] for s in res["steps"]], res["warnings"])
assert res["score"] > 0 and len(res["steps"]) <= 4
assert all(math.dist(s["grid"], (100, 200)) > 31 for s in res["steps"]), "không được nổ trúng remnant No Leech"
assert res["warnings"] and res["warnings"][0][1] == "No Leech"
print("TẤT CẢ OK (2)")

# ---- Mốc cả map ----
from poe2tools import landmarks as lm
rules = lm.rules_for("MapPlaza")
assert lm.match_room(rules, "Metadata/Terrain/Maps/Plaza/Rooms/boss_01_flipped.arm")["label"] in ("Boss Room", "Boss")
assert lm.match_room(rules, "Metadata/Terrain/Maps/Plaza/Rooms/boss_transition_01.arm") is None or \
    lm.match_room(rules, "Metadata/Terrain/Maps/Plaza/Rooms/boss_transition_01.arm")["label"] not in ("Boss Room", "Boss")
assert lm.match_room(rules, "Metadata/Terrain/Maps/Plaza/Rooms/Abyss/abyss_st_02.arm") is None, "tường vực Plaza không phải Abyss"
assert lm.match_room(rules, "Metadata/Terrain/Gallows/Leagues/Conquerors/Encounters/Act5_Supplies_Oriathan_01.arm")["label"] == "Supplies"
from types import SimpleNamespace as NS
objs = lm.league_objects([NS(meta="Metadata/Terrain/Leagues/Ritual/RitualRuneObject", grid=(10.0, 10.0)),
                          NS(meta="Metadata/Terrain/Leagues/Ritual/RitualRuneObject", grid=(500.0, 90.0)),
                          NS(meta="Metadata/Terrain/Leagues/Ritual/RitualRuneLight", grid=(10.0, 10.0))])
assert [o["label"] for o in objs] == ["Ritual", "Ritual"]
assert lm.match_room(rules, "x/Rooms/Overlays/boss.arm") is None
w = np.zeros((100, 100), np.uint8); w[60, 70] = 1
assert lm.snap(w, 50, 50, 90, 90) == (70, 60)
assert len(lm.cluster([(0, 0), (1, 1), (10, 10)])) == 2
print("TẤT CẢ OK (3)")

# ---- Giá ô đồ từ bộ nhớ (hòm đồ / tab rương) ----
from poe2tools import loot
from poe2tools.ground import PriceBook
items = [{"name": "Greentusk", "base": "Sanctuary Sword", "div": 0.05, "icon": "x/Greentusk.png", "type": "UniqueWeapon"},
         {"name": "Greentusk", "base": "Runeforged Sanctuary Sword", "div": 0.5, "icon": "x/Greentusk.png", "type": "UniqueWeapon"},
         {"name": "Divine Orb", "div": 1.0, "icon": "x/div.png", "type": "Currency"}]
book, uni = PriceBook(items, 100), loot.unique_index(items)
g = loot.slot_value({"rarity": 3, "art": "Greentusk", "name": "Sanctuary Sword", "stack": 1}, book, uni, 100)
assert g and g[4] and abs(g[3] - 0.05) < 1e-9, g                       # đúng base → 1 giá chắc chắn
g = loot.slot_value({"rarity": 3, "art": "Greentusk", "name": "Lạ", "stack": 1}, book, uni, 100)
assert g and not g[4] and g[0].startswith("?"), g                      # không rõ base → khoảng giá
d = loot.slot_value({"rarity": 0, "art": "", "name": "Divine Orb", "stack": 52}, book, uni, 100)
assert d and abs(d[3] - 52) < 1e-6, d
assert loot.slot_value({"rarity": 2, "art": "", "name": "Tyrant Blade", "stack": 1}, book, uni, 100) is None
print("TẤT CẢ OK (4)")

# ---- Radar: ẩn content đã ăn (nhớ theo lần vào map) ----
from poe2tools import radar as rd


class FakeReader:
    def __init__(self, ents, done):
        self.ents, self.done = ents, done

    def entities(self, area):
        return self.ents

    def content_done(self, e):
        return e.meta in self.done


altar = NS(meta="Metadata/Terrain/Leagues/Ritual/RitualRuneInteractable", grid=(1173.0, 2090.0), category="object")
shrine = NS(meta="Metadata/Shrines/Shrine", grid=(1164.0, 2115.0), category="object")
fr = FakeReader([altar, shrine], {altar.meta, shrine.meta})
area = {"area": 1, "seq": 7}
spots = rd.done_spots(fr, area)
assert sorted(l for l, _g in spots) == ["Ritual", "Shrine"], spots
assert rd.is_done(spots, "Ritual", (1173, 2089)) and not rd.is_done(spots, "Ritual", (1332, 991))
fr.ents = []                                                    # đi xa: entity biến mất nhưng vẫn nhớ
assert rd.is_done(rd.done_spots(fr, area), "Shrine", (1160, 2110))
assert rd.done_spots(fr, {"area": 1, "seq": 8}) == []          # vào map mới: quên
assert rd.default_show()["hide_done"] and not rd.default_show()["monsters"]
print("TẤT CẢ OK (5)")

# ---- Hideout / town: không vẽ radar, nhãn đồ rớt ----
from poe2tools.gamemem import is_safe_zone
assert is_safe_zone("HideoutDreadnought") and is_safe_zone("G1_town") and is_safe_zone("G_Endgame_Town")
assert is_safe_zone("C_G2_town") and is_safe_zone("P3_Town")
assert not is_safe_zone("MapGrimhaven") and not is_safe_zone("MapMothersoul_Female") and not is_safe_zone("Delirium_Act1Town")
print("TẤT CẢ OK (6)")

# ---- Vật đánh dấu: bỏ daemon / quái (buff shrine gắn vào người, quái Ritual) ----
assert rd.watched("Metadata/Shrines/Shrine")[0] == "Shrine"
assert rd.watched("Metadata/Monsters/Daemon/Shrines/ShrineColdDaemonPlayer") is None
assert rd.watched("Metadata/Monsters/LeagueRitual/Daemons/BloodWave") is None
assert rd.watched("Metadata/Terrain/Leagues/Ritual/RitualRuneInteractable")[0] == "Ritual"
print("TẤT CẢ OK (7)")

# ---- Breach: đứng sát mốc mà không còn entity Breach nào → đã đóng ----
from types import SimpleNamespace as NS
class BreachReader:
    def __init__(self, ents): self.ents = ents
    def entities(self, area): return self.ents
a = {"area": 1, "seq": 1}
lms = [{"label": "Breach", "grid": (1080, 942)}, {"label": "Supplies", "grid": (670, 1776)}]
spots = []
rd.vanished(BreachReader([NS(meta="Metadata/MiscellaneousObjects/Breach/BreachObject", grid=(1082, 950))]), a, spots, lms, (1060, 940))
assert spots == [], spots                               # còn vật Breach → chưa đóng
rd.vanished(BreachReader([NS(meta="Metadata/Monsters/BreachMonsters/Hand", grid=(1150, 960))]), a, spots, lms, (1060, 940))
assert spots == [], spots                               # còn quái Breach quanh đó → chưa đóng
rd.vanished(BreachReader([]), a, spots, lms, (900, 900))
assert spots == [], spots                               # chưa tới gần mốc → chưa biết
rd.vanished(BreachReader([NS(meta="Metadata/Terrain/Leagues/Breach/Rock", grid=(1080, 942))]), a, spots, lms, (1053, 938))
assert spots == [("Breach", (1080, 942))], spots        # chỉ còn đá trang trí → đã đóng
assert rd.is_done(spots, "Breach", (1080, 942)) and not rd.is_done(spots, "Supplies", (670, 1776))
print("TẤT CẢ OK (8)")

# ---- Bảng ghép rune (Expedition): chữ phần thưởng ----
from poe2tools.gamemem import RECIPE
assert RECIPE.fullmatch("3x Perfect Exalted Orb") and RECIPE.fullmatch("1x Serle's Triumph")
assert RECIPE.fullmatch("1x Thaumaturgic Flux (Level 19)")
assert not RECIPE.fullmatch("3x") and not RECIPE.fullmatch("Perfect Exalted Orb") and not RECIPE.fullmatch("12x3")
print("TẤT CẢ OK (9)")
