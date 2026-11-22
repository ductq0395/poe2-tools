"""PoE2 prices from poe.ninja (public, no login).

Checked 22/11/2026:
- /poe2/api/data/index-state -> {economyLeagues:[{name, url, indexed, hardcore}]}
- /poe2/api/economy/exchange/current/overview?league=X&type=T -> {core:{primary:"divine", rates:{exalted, chaos}},
  lines:[{id, primaryValue (divine), volumePrimaryValue, sparkline:{totalChange, data}}], items:[{id, name, image, detailsId}]}
  Types with data: Currency, Fragments, Essences, Runes, SoulCores, Expedition, Delirium, Abyss, Breach, Idols,
  Ritual, UncutGems, LineageSupportGems (Omens empty).
- /poe2/api/economy/stash/... (uniques, gems…) -> 404 for PoE2.
"""
from __future__ import annotations

import asyncio
import time

import httpx

from .config import USER_AGENT

NINJA = "https://poe.ninja/poe2/api"
POECDN = "https://web.poecdn.com"
TYPES = ["Currency", "Fragments", "Essences", "Runes", "SoulCores", "Expedition", "Delirium", "Abyss", "Breach",
         "Idols", "Ritual", "UncutGems", "LineageSupportGems", "Omens"]


class Prices:
    def __init__(self):
        self.league = ""
        self.loaded_at = 0.0
        self.items: list[dict] = []           # {name, type, div, volume, change, spark, icon, id, detailsId}
        self.div: dict[str, float] = {}        # name -> divine
        self.rates: dict[str, float] = {}      # "exalted"/"chaos" per divine
        self.errors: list[str] = []
        self._lock = asyncio.Lock()

    async def leagues(self) -> list[dict]:
        async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=30) as c:
            r = await c.get(f"{NINJA}/data/index-state")
            r.raise_for_status()
            return [{"name": l["name"], "indexed": l.get("indexed"), "hardcore": l.get("hardcore")}
                    for l in r.json().get("economyLeagues", [])]

    async def refresh(self, league: str, max_age: float = 1800) -> None:
        async with self._lock:
            if league == self.league and time.time() - self.loaded_at < max_age:
                return
            items, div, rates, errors = [], {}, {}, []
            async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=30) as c:
                for t in TYPES:
                    try:
                        r = await c.get(f"{NINJA}/economy/exchange/current/overview", params={"league": league, "type": t})
                        if r.status_code != 200:
                            errors.append(f"{t}: HTTP {r.status_code}")
                            continue
                        data = r.json()
                    except Exception as e:  # noqa: BLE001
                        errors.append(f"{t}: {e}")
                        continue
                    core = data.get("core") or {}
                    if core.get("rates") and not rates:
                        rates = {k: float(v) for k, v in core["rates"].items()}
                    meta = {i["id"]: i for i in data.get("items", [])}
                    for ln in data.get("lines", []):
                        m = meta.get(ln.get("id"))
                        if not m:
                            continue
                        v = float(ln.get("primaryValue") or 0)
                        sp = ln.get("sparkline") or {}
                        items.append({"id": m["id"], "detailsId": m.get("detailsId"), "name": m["name"], "type": t,
                                      "div": v, "volume": float(ln.get("volumePrimaryValue") or 0),
                                      "change": sp.get("totalChange"), "spark": sp.get("data") or [],
                                      "icon": POECDN + m["image"] if m.get("image") else ""})
                        div.setdefault(m["name"], v)
            div["Divine Orb"] = 1.0
            if not items:
                errors.insert(0, f"không có giá cho league '{league}' – sai tên league?")
            self.league, self.items, self.div, self.rates, self.errors = league, items, div, rates, errors
            self.loaded_at = time.time()

    def to_div(self, name: str) -> float | None:
        return self.div.get(name)
