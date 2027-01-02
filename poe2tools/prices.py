"""PoE2 prices from poe.ninja (public, no login).

Checked 22/11/2026:
- /poe2/api/data/index-state -> {economyLeagues:[{name, url, indexed, hardcore}]}
- /poe2/api/economy/exchange/current/overview?league=X&type=T -> {core:{primary:"divine", rates:{exalted, chaos}},
  lines:[{id, primaryValue (divine), volumePrimaryValue, sparkline:{totalChange, data}}], items:[{id, name, image, detailsId}]}
  Types with data: Currency, Fragments, Essences, Runes, SoulCores, Expedition, Delirium, Abyss, Breach, Idols,
  Ritual, UncutGems, LineageSupportGems (Omens empty).
- /poe2/api/economy/stash/... (uniques, gems…) -> 404 for PoE2 (đến 11/12; từ 1.0 đã có, xem dưới).

11/12/2026 (trước 1.0): league cũ chuyển sang oldEconomyLeagues; core.primary của Standard là "chaos"
(secondary "divine") – không được giả định primary = divine nữa, mọi giá đi qua primary_to_div().

23/12/2026: /poe2/api/economy/stash/current/item/overview?league=X&type=Unique… đã có dữ liệu:
lines:[{name, baseType, primaryValue, listingCount, corrupted, icon, sparkLine}] (không có volume, icon là URL đầy đủ).
Tài liệu: https://poe.ninja/docs/api
"""
from __future__ import annotations

import asyncio
import time

import httpx

from .config import USER_AGENT

NINJA = "https://poe.ninja/poe2/api"
POECDN = "https://web.poecdn.com"
TYPES = ["Currency", "Fragments", "Essences", "Runes", "SoulCores", "Expedition", "Delirium", "Abyss", "Breach",
         "Idols", "Ritual", "UncutGems", "LineageSupportGems", "Omens", "Verisium", "Forgemarks"]
UNIQUE_TYPES = ["UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueFlasks", "UniqueCharms", "UniqueJewels",
                "UniqueSanctumRelics", "UniqueTablets"]


def is_challenge(l: dict) -> bool:
    """League thử thách softcore trade (không phải Standard/Hardcore/HC/SSF/private)."""
    n = (l.get("name") or "").lower()
    return (not l.get("hardcore") and not l.get("isPrivate") and n not in ("standard", "hardcore")
            and not n.startswith("hc ") and "hardcore" not in n and "ruthless" not in n and "ssf" not in n.split())


def pick_league(current: list[dict]) -> str | None:
    """League thử thách đang chạy (poe.ninja liệt kê league mới nhất trước)."""
    return next((l["name"] for l in current if is_challenge(l)), None)


def primary_to_div(data: dict, divine_in_primary: float | None = None) -> float | None:
    """Hệ số đổi primaryValue của 1 overview ra divine.
    primary = divine → 1. Khác (vd chaos) → 1 / giá Divine Orb tính bằng primary: lấy từ dòng "divine" của
    chính overview đó, hoặc divine_in_primary (từ overview Currency), cuối cùng core.rates.divine."""
    core = data.get("core") or {}
    prim = (core.get("primary") or "divine").lower()
    if prim == "divine":
        return 1.0
    for ln in data.get("lines", []):
        if ln.get("id") == "divine" and ln.get("primaryValue"):
            return 1 / float(ln["primaryValue"])
    if divine_in_primary:
        return 1 / divine_in_primary
    r = (core.get("rates") or {}).get("divine")
    return float(r) if r else None      # rates = số món mỗi 1 primary


class Prices:
    def __init__(self):
        self.league = ""
        self.loaded_at = 0.0
        self.items: list[dict] = []           # {name, type, div, volume, change, spark, icon, id, detailsId}; unique thêm base, corrupted, listings
        self.div: dict[str, float] = {}        # name -> divine
        self.rates: dict[str, float] = {}      # "exalted"/"chaos" per divine
        self.errors: list[str] = []
        self._lock = asyncio.Lock()

    async def leagues(self) -> list[dict]:
        """League hiện tại (old=False) rồi league đã kết thúc (old=True)."""
        async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=30) as c:
            r = await c.get(f"{NINJA}/data/index-state")
            r.raise_for_status()
            d = r.json()
        out = []
        for key, old in (("economyLeagues", False), ("oldEconomyLeagues", True)):
            for l in d.get(key, []):
                out.append({"name": l["name"], "indexed": l.get("indexed"), "hardcore": l.get("hardcore"),
                            "isPrivate": l.get("isPrivate"), "old": old, "challenge": is_challenge(l)})
        return out

    async def refresh(self, league: str, max_age: float = 1800) -> None:
        async with self._lock:
            if league == self.league and time.time() - self.loaded_at < max_age:
                return
            items, div, rates, errors = [], {}, {}, []
            div_in_primary = None      # giá Divine Orb theo primary, lấy từ overview Currency (TYPES[0])
            async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=30) as c:
                for t in TYPES + UNIQUE_TYPES:
                    path = "stash/current/item" if t in UNIQUE_TYPES else "exchange/current"
                    try:
                        r = await c.get(f"{NINJA}/economy/{path}/overview", params={"league": league, "type": t})
                        if r.status_code != 200:
                            errors.append(f"{t}: HTTP {r.status_code}")
                            continue
                        data = r.json()
                    except Exception as e:  # noqa: BLE001
                        errors.append(f"{t}: {e}")
                        continue
                    core = data.get("core") or {}
                    prim = (core.get("primary") or "divine").lower()
                    if prim == "divine" and core.get("rates") and not rates:
                        rates = {k: float(v) for k, v in core["rates"].items()}
                    if prim != "divine" and div_in_primary is None:
                        div_in_primary = next((float(ln["primaryValue"]) for ln in data.get("lines", [])
                                               if ln.get("id") == "divine" and ln.get("primaryValue")), None)
                    k = primary_to_div(data, div_in_primary)
                    if not data.get("lines"):
                        continue
                    if not k:
                        errors.append(f"{t}: không đổi được '{prim}' ra divine")
                        continue
                    if t in UNIQUE_TYPES:
                        for ln in data["lines"]:
                            v = float(ln.get("primaryValue") or 0) * k
                            sp = ln.get("sparkLine") or {}
                            items.append({"id": ln.get("itemId"), "detailsId": ln.get("detailsId"), "name": ln["name"],
                                          "base": ln.get("baseType") or "", "corrupted": bool(ln.get("corrupted")),
                                          "listings": ln.get("listingCount"), "type": t, "div": v, "volume": 0.0,
                                          "change": sp.get("totalChange"), "spark": sp.get("data") or [],
                                          "icon": ln.get("icon") or ""})
                            div.setdefault(ln["name"], v)
                        continue
                    meta = {i["id"]: i for i in (core.get("items") or []) + (data.get("items") or [])}
                    for ln in data.get("lines", []):
                        m = meta.get(ln.get("id"))
                        if not m:
                            continue
                        v = float(ln.get("primaryValue") or 0) * k
                        sp = ln.get("sparkline") or {}
                        items.append({"id": m["id"], "detailsId": m.get("detailsId"), "name": m["name"], "type": t,
                                      "div": v, "volume": float(ln.get("volumePrimaryValue") or 0) * k,
                                      "change": sp.get("totalChange"), "spark": sp.get("data") or [],
                                      "icon": m["image"] if (m.get("image") or "").startswith("http") else
                                      POECDN + m["image"] if m.get("image") else ""})
                        div.setdefault(m["name"], v)
            div["Divine Orb"] = 1.0
            for key, name in (("exalted", "Exalted Orb"), ("chaos", "Chaos Orb")):
                if not rates.get(key) and div.get(name):
                    rates[key] = 1 / div[name]      # số món mỗi divine
            if not items and self.items and league == self.league:
                # mất mạng / poe.ninja lỗi lúc làm mới: giữ bảng giá cũ, thử lại sau ~5 phút
                self.errors = errors or ["poe.ninja không trả về giá"]
                self.loaded_at = time.time() - max(0.0, max_age - 300)
                return
            if not items:
                errors.insert(0, f"không có giá cho league '{league}' – sai tên league?")
            self.league, self.items, self.div, self.rates, self.errors = league, items, div, rates, errors
            self.loaded_at = time.time()

    def to_div(self, name: str) -> float | None:
        return self.div.get(name)
