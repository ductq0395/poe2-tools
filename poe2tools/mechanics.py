"""League mechanic đọc từ bộ nhớ game (port từ POE2Radar). Mặc định tắt hết; bật trong tab Radar.

- Currency Exchange: khi mở sàn, khung bên cạnh hiện độ sâu sổ lệnh (tỉ giá, số lượng ở mỗi mức),
  bao nhiêu món "I Have" sẽ khớp được ở giá tốt nhất.
- Trial of the Sekhemas: khi mở bản đồ tầng, chấm điểm từng phòng (rủi ro affliction vs phần thưởng),
  khoanh lộ trình nên đi tới phòng boss. Dữ liệu phòng/affliction: data/sekhemas.json (POE2Radar, MIT).
- Battlefield (Conquerors): gợi ý ô cho từng đội quân theo quân địch từng làn (battlefield.py).
- Expedition: khi có detonator chưa nổ, tìm chuỗi điểm đặt mìn (expedition.py) chạy nền vài giây,
  vẽ số thứ tự lên mặt đất (và trên map lớn nếu mở), đánh dấu remnant nguy hiểm.
Chỉ đọc, không bấm hộ. GGG cấm công cụ đọc bộ nhớ game – dùng là chấp nhận rủi ro bị khoá tài khoản.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import struct
import threading

from . import arbitrage, battlefield, expedition
from .gamemem import IGS_CAMERA, WORLD_TO_GRID, FullReader, GameMemError

log = logging.getLogger("poe2tools.mechanics")

FEATURES = {
    "exchange": "Currency Exchange: flip – bán lấy / mua bằng Chaos hay Divine lời hơn, chu trình arbitrage sau phí (dữ liệu tab Flip + sàn trong game)",
    "sekhemas": "Trial of the Sekhemas: chấm điểm phòng + lộ trình nên đi (khi mở bản đồ tầng)",
    "battlefield": "Battlefield (Conquerors): gợi ý xếp quân vào 8 ô theo quân địch",
    "expedition": "Expedition: gợi ý chỗ đặt mìn + cảnh báo remnant nguy hiểm",
}


def cam_matrix(reader, igs):
    c = reader.ptr(igs + IGS_CAMERA)
    raw = reader.rd(c + 0x190, 64) if c else b""
    return struct.unpack("<16f", raw) if len(raw) == 64 else None


def to_screen(cam, x, y, z, w, h):
    cw = x * cam[3] + y * cam[7] + z * cam[11] + cam[15]
    if cw <= 1e-4:
        return None
    sx = ((x * cam[0] + y * cam[4] + z * cam[8] + cam[12]) / cw / 2 + .5) * w
    sy = (.5 - (x * cam[1] + y * cam[5] + z * cam[9] + cam[13]) / cw / 2) * h
    return (sx, sy) if -100 < sx < w + 100 and -100 < sy < h + 100 else None
EXP_DANGER = {k: lab for k, lab, _m, _d in expedition.DANGER}
PROFILES = {"balanced": "Cân bằng", "honour": "Giữ Honour", "rewards": "Ưu tiên phần thưởng", "nohit": "Không trúng đòn"}

_TRIAL = None


def trial_data():
    global _TRIAL
    if _TRIAL is None:
        d = json.loads((Path(__file__).parent / "data" / "sekhemas.json").read_text())
        aff = {a["id"]: a["name"] for a in d.get("afflictions", [])}
        desc = {}
        for a in d.get("afflictions", []):
            desc.setdefault(a["name"], set()).add(a.get("description", ""))
        _TRIAL = {"rooms": set(d.get("rooms", [])), "aff": aff, "desc": {k: " ".join(v) for k, v in desc.items()}}
    return _TRIAL


def room_type(tid: str) -> str:
    part = tid.split("_")[1] if tid.count("_") >= 1 else ""
    return {"Arena": "Hourglass", "Lair": "Chalice", "Explore": "Escape"}.get(part, part)


def reward_name(rid: str) -> str:
    v = rid.lower()
    tier = "Gold" if "gold" in v else "Silver" if "silver" in v else "Bronze"
    if "key" in v:
        return tier + " Key"
    if "cache" in v or "chest" in v:
        return tier + " Cache"
    if "fountain" in v or "water" in v:
        return "Large Fountain" if any(k in v for k in ("large", "major", "legend")) else "Fountain"
    if "honour" in v or "honor" in v:
        return "Honour"
    for k, name in (("merchant", "Merchant"), ("pledge", "Pledge to Kochai"), ("boon", "Boon")):
        if k in v:
            return name
    return rid


def _has(text, *words):
    return any(w in text for w in words)


def room_score(room: dict, profile: str, res: dict | None) -> float:
    mult = {"honour": 1.8, "nohit": 1.6, "rewards": 0.7}.get(profile, 1.0)
    honour = (res or {}).get("honour")
    if honour is not None and honour < 35:
        mult *= 1.5
    risk = {"escape": 1, "ritual": 2, "chalice": 3, "hourglass": 4, "gauntlet": 5, "boss": 0}.get(room["type"].lower(), 4)
    aff = (room["affliction"] + " " + trial_data()["desc"].get(room["affliction"], "")).strip().lower()
    if aff and aff not in ("none", "no affliction"):
        risk += 3
        if _has(aff, "ends the trial", "cannot restore", "deceptive mirror", "spiked exit", "death toll", "additional random minor"):
            risk += 12
        elif _has(aff, "honour", "honor", "damage", "trap"):
            risk += 5
        elif _has(aff, "movement", "speed", "sluggish", "blind", "vision"):
            risk += 2
        if profile == "nohit" and _has(aff, "on room completion", "after completing", "deceptive mirror"):
            risk += 20
    rw = room["reward"].lower()
    benefit = (7 if _has(rw, "large fountain", "honour", "honor") else 4 if _has(rw, "fountain", "boon", "merchant")
               else 5 if "gold" in rw else 3 if "silver" in rw else 2 if _has(rw, "bronze", "cache", "key", "water", "pledge")
               else 0)
    if profile == "rewards" and _has(rw, "key", "cache"):
        benefit *= 2
    if _has(rw, "curse", "affliction"):
        benefit -= 3
    if honour is not None and honour < 50 and _has(rw, "fountain", "honour", "honor"):
        benefit *= 1.6
    return benefit - risk * mult


def solve_trial(floor: dict, profile: str):
    """Lộ trình tổng điểm cao nhất tới phòng cuối (quy hoạch động từ tầng cuối ngược lên)."""
    rooms = {r["id"]: r for r in floor["rooms"]}
    cur = floor["current"]
    if cur not in rooms:
        return None
    last = max(i[0] for i in rooms)
    if sum(1 for i in rooms if i[0] == last) != 1 or cur[0] >= last:
        return None
    opts = {}
    for f, t, st in floor["links"]:
        if st > 0 and f in rooms and t in rooms:
            opts.setdefault(f, []).append((t, st))
    selectable = {t for t, st in opts.get(cur, []) if st == 1}
    if not selectable:
        return None
    score, nxt, own = {}, {}, {}
    for rid in sorted(rooms, key=lambda i: (-i[0], i[1])):
        own[rid] = room_score(rooms[rid], profile, floor["res"])
        if rid[0] == last:
            score[rid] = own[rid]
            continue
        cands = sorted({t for t, _st in opts.get(rid, []) if (rid != cur or t in selectable) and t in score},
                       key=lambda t: (-score[t], t[1]))
        if cands:
            nxt[rid] = cands[0]
            score[rid] = own[rid] + score[cands[0]]
    if cur not in nxt:
        return None
    route, i = [], cur
    while i in nxt:
        i = nxt[i]
        route.append(i)
    return {"route": route, "own": own, "selectable": selectable}


def trial_overlay(floor: dict, plan: dict, w: int) -> tuple[list, list, dict]:
    rings, tags = [], []
    for r in floor["rooms"]:
        if r["id"] not in plan["own"] or r["id"][0] <= floor["current"][0] or not r["rect"]:
            continue
        x, y, rw, rh = r["rect"]
        on = r["id"] in plan["route"]
        col = "#66e066" if on and r["id"] in plan["selectable"] else "#ffd24a" if on else "#888888"
        if on:
            rings.append([x + rw / 2, y + rh / 2, max(rw, rh) * .62, col, None])
        tags.append([x + rw / 2, y + rh + 12, f"{plan['own'][r['id']]:+.0f}", on and r["id"] in plan["selectable"], 12])
    lines = [["Trial of the Sekhemas", "#9a9488"]]
    res = floor["res"]
    if res:
        hon = f"{res['honour']:.0f}%" if res.get("honour") is not None else "?"
        lines.append([f"Honour {hon} · nước {res['water']} · chìa {res['bronze']}/{res['silver']}/{res['gold']}", "#e8e8e8"])
    rooms = {r["id"]: r for r in floor["rooms"]}
    for k, rid in enumerate(plan["route"][:4]):
        r = rooms[rid]
        lines.append([f"{'→' if k == 0 else ' '} {r['type'] or '?'} · {r['reward'] or '–'}"
                      + (f" · {r['affliction']}" if r["affliction"] else "") + f"  ({plan['own'][rid]:+.0f})",
                      "#66e066" if k == 0 else "#c0c0c0"])
    return rings, tags, {"x": w - 560, "y": 120, "lines": lines}


CHAOS, DIVINE = "Chaos Orb", "Divine Orb"
SHORT = {CHAOS: "Chaos", DIVINE: "Divine"}
GOLD, GREY, WHITE, GREEN, RED = "#e6c84d", "#9a9488", "#e8e8e8", "#66e066", "#ff7060"


def num(v: float) -> str:
    return f"{v:.3g}" if v < 100 else f"{v:,.0f}"


def flip_panel(book: dict, fdata: dict, w: int, h: int, graph=None) -> dict:
    """Khung flip cạnh Currency Exchange: món đang đổi bán lấy / mua bằng Chaos hay Divine lời hơn.
    Giá cặp đang đặt lấy từ sổ lệnh trong game (lúc này), cặp kia từ dữ liệu tab Flip (poe.ninja).
    graph (arbitrage.Graph): thêm chu trình Chaos/Divine sau phí, tính lại với giá sàn của cặp đang mở,
    cảnh báo dữ liệu lệch và cơ hội tốt nhất khác trên thị trường."""
    have, want = book.get("have_name", ""), book.get("want_name", "")
    dc = float(fdata.get("div_chaos") or 0)                 # chaos mỗi divine
    items = {x["name"]: x for x in fdata.get("items", [])}
    # giá sàn của cặp đang mở, xoay chiều theo Market Ratio; lệch poe.ninja quá 3 lần thì bỏ (đọc sai)
    live = arbitrage.sane(arbitrage.live_rates(book), items, dc)
    money = (CHAOS, DIVINE)
    item = have if have and have not in money else want if want and want not in money else ""
    lines = []
    if not item:
        lines.append(["Flip: Divine / Chaos", GOLD])
        if {have, want} == set(money) and (have, want) in live:
            r = live[(have, want)]                          # want nhận mỗi 1 have đưa
            lines.append([f"Sàn lúc này: 1 div = {num(r if have == DIVINE else 1 / r)} c", WHITE])
        if dc:
            lines.append([f"poe.ninja: 1 div = {num(dc)} c", WHITE])
    else:
        selling = item == have
        other = want if selling else have
        lines.append([f"Flip: {item}", GOLD])
        it = items.get(item)
        # giá 1 món theo chaos: cặp Chaos / cặp Divine (poe.ninja), cặp đang đặt thì lấy sàn trong game
        price = {}
        if it:
            ipd = float(it.get("items_per_div") or 0)
            price = {CHAOS: float(it["chaos_price"]), DIVINE: float(it.get("via_div") or (dc / ipd if ipd else 0))}
        src = {}
        pair = (item, other) if selling else (other, item)
        if other in money and pair in live and (dc or other == CHAOS):
            k = 1 if other == CHAOS else dc
            price[other] = (live[pair] if selling else 1 / live[pair]) * k    # bán: nhận bao nhiêu; mua: trả bao nhiêu
            src = {other: "sàn lúc này"}
        if CHAOS in price:
            lines.append([f"Cặp Chaos: 1 cái = {num(price[CHAOS])} c ({src.get(CHAOS, 'poe.ninja')})", WHITE])
        if DIVINE in price and dc:
            per_div = dc / price[DIVINE] if price[DIVINE] else 0
            lines.append([f"Cặp Divine: {num(per_div)} cái = 1 div, 1 cái ~ {num(price[DIVINE])} c "
                          f"({src.get(DIVINE, 'poe.ninja')})", WHITE])
        if len(price) == 2 and min(price.values()) > 0:
            c, d = price[CHAOS], price[DIVINE]
            pct = abs(d - c) / min(c, d) * 100
            if pct < 1:
                lines.append(["Chaos và Divine gần như ngang giá (chênh dưới 1%)", WHITE])
            elif selling:
                good = DIVINE if d > c else CHAOS
                lines.append([f"Bán lấy {SHORT[good]} lời hơn {pct:.0f}%", GREEN])
            else:
                good = CHAOS if c < d else DIVINE
                lines.append([f"Mua bằng {SHORT[good]} rẻ hơn {pct:.0f}%", GREEN])
            if other in money and pct >= 1:
                verb = "nhận" if selling else "trả"
                lines.append([f"Đang {verb} {SHORT[other]}: đúng rồi", GREEN] if other == good else
                             [f"Đang {verb} {SHORT[other]}: thiệt {pct:.0f}%, đổi sang {SHORT[good]}", RED])
        elif not it:
            lines.append(["Chưa có trong dữ liệu Flip (ít giao dịch hoặc chưa quét tab Flip)", GREY])
        if graph is not None and item in graph.skipped:
            lines.append([f"Cảnh báo: giá 2 cặp lệch {graph.skipped[item] * 100:+.0f}% – poe.ninja ít dữ liệu, kiểm tra trước", RED])
        cyc = []
        if graph is not None and graph.div_chaos:
            cyc = graph.item_cycles(item, live)
            if cyc:
                lines.append([f"Chu trình (sau phí {graph.fee * 100:.1f}%/bước"
                              + (", cặp này theo sàn lúc này" if live else "") + "):", GREY])
                for p, path in cyc:
                    lines.append([f"  {arbitrage.path_text(path)}: {p * 100:+.1f}%",
                                  GREEN if p >= 0.03 else WHITE if p >= 0 else GREY])
        # lệnh gợi ý chỉ khi chu trình (theo sàn lúc này nếu có) còn lời sau phí – không thì khuyên sai
        if it and it.get("orders") and (graph is None or (cyc and cyc[0][0] >= 0.03)):
            o = it["orders"]
            lines.append([f"Lệnh gợi ý (poe.ninja): mua bằng {SHORT[o['buy']['have']]}, bán lấy {SHORT[o['sell']['want']]}", GREY])
            lines.append([f"  Lệnh mua: đưa {o['buy']['have_n']} {SHORT[o['buy']['have']]} lấy {o['buy']['want_n']} cái", WHITE])
            lines.append([f"  Lệnh bán: đưa {o['sell']['have_n']} cái lấy {o['sell']['want_n']} {SHORT[o['sell']['want']]}", WHITE])
        if it:
            lines.append([f"Giao dịch/ngày: cặp Chaos {num(it['vol_chaos'])} div, cặp Divine {num(it['vol_div'])} div", GREY])
    if graph is not None and graph.div_chaos:
        other_best = [(p, path) for p, path in graph.top(4) if item not in path][:2]
        if other_best:
            lines.append(["Cơ hội khác (poe.ninja, sau phí):", GREY])
            lines += [[f"  {arbitrage.path_text(path)}: {p * 100:+.1f}%", GOLD] for p, path in other_best]
    if fdata.get("scanned_at"):
        age = (time.time() - fdata["scanned_at"]) / 60
        lines.append([f"Dữ liệu Flip {age:.0f} phút trước" + (f", 1 div = {num(dc)} c" if dc and item else ""), GREY])
    rect = book["rect"]
    x, y = (rect[0] + rect[2] + 12, rect[1] + 40) if rect and rect[0] + rect[2] + 480 < w else (w - 500, 120)
    return {"x": x, "y": y, "lines": lines}


class Mechanics:
    def __init__(self, cfg_get, send, size_get):
        self.cfg_get, self.send, self.size_get = cfg_get, send, size_get
        self.flip_get = None             # app gắn: dữ liệu tab Flip (poe.ninja cặp chaos / divine)
        self.reader = FullReader()
        self.status, self.error = "tắt", ""
        self.last: dict = {}
        self._shown = False
        self._task = None
        self._pool = ThreadPoolExecutor(1, "mechanics")
        self.exp_state = expedition.ExpeditionState()
        self.exp_plan = None             # kết quả tìm gần nhất
        self._exp_key = None             # (khu vực, số remnant, số mục tiêu, số mìn) đã tìm
        self._exp_busy = False

    def _exp_solve(self, snap, walk, warn, key):
        try:
            plan = expedition.solve(snap, walk, warn, seconds=3.0)
            plan.pop("env", None)
            self.exp_plan = {**plan, "key": key}
        except Exception:  # noqa: BLE001
            log.exception("expedition planner lỗi")
        finally:
            self._exp_busy = False

    def _expedition(self, a, w, h, warn):
        r = self.reader
        snap = self.exp_state.read(r, a, r.entities(a["area"]))
        if not snap or snap["detonated"]:
            return None
        key = (a["area"], a["seq"], len(snap["remnants"]), len(snap["targets"]), snap["total"],
               sum(1 for x in snap["remnants"] if x["mods"]))
        if key != self._exp_key and not self._exp_busy and snap["total"] > 0:
            self._exp_key, self._exp_busy = key, True
            threading.Thread(target=self._exp_solve, args=(snap, r.terrain(a), warn, key), daemon=True).start()
        plan = self.exp_plan if self.exp_plan and self.exp_plan["key"][:2] == key[:2] else None
        cam = cam_matrix(r, a["igs"])
        z = snap["det_z"]
        dots, tags = [], []
        if plan and cam:
            for i, st in enumerate(plan["steps"], 1):
                gx, gy = st["grid"]
                pt = to_screen(cam, gx * WORLD_TO_GRID, gy * WORLD_TO_GRID, z, w, h)
                if pt:
                    dots.append([pt[0], pt[1], 14, "#ffb020", 3, None])
                    tags.append([pt[0], pt[1], str(i), i == 1, 16])
        if cam:
            for (gx, gy), why in (plan or {}).get("warnings", []):
                pt = to_screen(cam, gx * WORLD_TO_GRID, gy * WORLD_TO_GRID, z, w, h)
                if pt:
                    dots.append([pt[0], pt[1], 16, "#ff2020", 2, why])
        lines = [["Expedition", "#9a9488"],
                 [f"Mìn: còn {snap['remaining'] if snap['remaining'] >= 0 else '?'} / tổng {snap['total']}"
                  f" · bán kính +{snap['radius_pct']}% · tầm +{snap['range_pct']}%", "#e8e8e8"],
                 [f"Remnant {len(snap['remnants'])} · mục tiêu {len(snap['targets'])}", "#e8e8e8"]]
        if self._exp_busy:
            lines.append(["Đang tìm chỗ đặt mìn…", "#8fe3ff"])
        if plan:
            lines.append([f"Gợi ý {len(plan['steps'])} điểm · điểm số {plan['score']:.1f}", "#66e066"])
            for (_g, why) in plan["warnings"][:5]:
                lines.append([f"Tránh remnant: {why}", "#ff7060"])
        return dots, tags, {"x": w - 560, "y": 120, "lines": lines}

    def _graph(self, fdata: dict):
        """Đồ thị arbitrage dựng lại khi dữ liệu Flip hoặc cài đặt đổi."""
        cfg = self.cfg_get()
        key = (fdata.get("scanned_at"), cfg.flip_fee, cfg.flip_max_spread, cfg.flip_min_volume)
        if getattr(self, "_graph_key", None) != key:
            self._graph_key = key
            self._graph_obj = arbitrage.Graph(fdata, float(cfg.flip_fee), float(cfg.flip_max_spread), float(cfg.flip_min_volume))
        return self._graph_obj

    def start(self):
        self._task = asyncio.get_running_loop().create_task(self._loop())

    def _build(self, on: dict, w: int, h: int, seconds: float, profile: str = "balanced", warn=None):
        a = self.reader.area()
        panels, last = [], {}
        if on.get("exchange"):
            book = self.reader.exchange(a["igs"], w, h)
            if book:
                fdata = self.flip_get() if self.flip_get else {}
                panels.append(flip_panel(book, fdata, w, h, self._graph(fdata)))
                last["exchange"] = {k: book[k] for k in ("offered", "wanted", "have", "have_name", "want_name")}
        rings, tags = [], []
        if on.get("sekhemas") and a["code"].startswith("Sanctum"):
            td = trial_data()
            floor = self.reader.trial(a["igs"], w, h, td["rooms"], td["aff"])
            if floor:
                for r in floor["rooms"]:
                    r["type"], r["reward"] = room_type(r["type_id"]), reward_name(r["reward_id"])
                plan = solve_trial(floor, profile)
                if plan:
                    rg, tg, pn = trial_overlay(floor, plan, w)
                    rings += rg
                    tags += tg
                    panels.append(pn)
                    last["sekhemas"] = pn["lines"]
        if on.get("battlefield"):
            snap = self.reader.battlefield(a["igs"], w, h)
            if snap:
                plan = battlefield.solve(snap, reserve_siege=snap["siege"])
                tg, pn = battlefield.overlay(snap, plan, w)
                tags += tg
                panels.append(pn)
                last["battlefield"] = pn["lines"]
        dots = []
        if on.get("expedition"):
            got = self._expedition(a, w, h, set(warn) if warn is not None else None)
            if got:
                dots += got[0]
                tags += got[1]
                panels.append(got[2])
                last["expedition"] = got[2]["lines"]
        if not panels:
            return None, last
        return {"op": "show", "layer": "mechanics", "width": w, "seconds": seconds, "panels": panels,
                "rings": rings, "tags": tags, "dots": dots}, last

    async def _loop(self):
        loop = asyncio.get_running_loop()
        while True:
            cfg = self.cfg_get()
            on = {k: bool((cfg.mech_on or {}).get(k)) for k in FEATURES}
            if not any(on.values()):
                self._hide()
                self.status = "tắt"
                await asyncio.sleep(1)
                continue
            t0 = time.time()
            msg = None
            try:
                w, h = await loop.run_in_executor(self._pool, self.size_get)
                msg, self.last = await loop.run_in_executor(self._pool, self._build, on, w, h, 3,
                                                            cfg.mech_trial_profile, cfg.mech_exp_warn)
                self.error = ""
            except GameMemError as e:
                self.error = str(e)
            except Exception as e:  # noqa: BLE001
                log.exception("mechanics lỗi")
                self.error = str(e)
                await asyncio.sleep(2)
            if msg is None:
                self._hide()
                self.status = "chờ mở cửa sổ" if not self.error else "lỗi"
            else:
                self.send(**msg)
                self._shown = True
                self.status = "đang hiện"
            await asyncio.sleep(max(0.1, 0.5 - (time.time() - t0)))

    def _hide(self):
        if self._shown:
            self.send(op="hide", layer="mechanics")
            self._shown = False

    def close(self):
        if self._task:
            self._task.cancel()
        self.reader.close()
        self._pool.shutdown(wait=False, cancel_futures=True)
