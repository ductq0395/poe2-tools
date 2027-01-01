"""Craft trên ô đồ giữa tab Currency (tablet: tab Fragment/Tablet). Mặc định tắt.

Hai chế độ:
- semi (bán tự động): bạn tự đập currency như thường; tool đọc mod sau mỗi lần đập, trúng mod là phủ một
  vùng nuốt click lên ô đồ (overlay "block") → click tiếp không tới game, không lỡ tay đập mất mod ngon.
- auto (tự động): tool tự chuột phải vào currency rồi chuột trái vào đồ theo kịch bản (như simulator
  Craft of Exile), dừng khi trúng mod / hết currency / hết số lần cho phép / bấm phím lần nữa.
  Gửi chuột qua osdep/mouse.py (Linux /dev/uinput, Windows SendInput). GGG cấm macro nhiều hành động mỗi phím: rủi ro khoá tài khoản.

Không có tab Currency (hoặc Fragment/Tablet cho tablet) đang mở với đồ trong ô giữa → báo lỗi, không chạy.

Mod mong muốn (mỗi dòng 1 mod, khớp id mod của game, không phân biệt hoa thường; * là ký tự đại diện,
không có * thì khớp một phần tên):  IncreasedLife >= 100   ·   MovementVelocity   ·   *Resist* >= 40
Giá trị so sánh = trung bình các số của mod (vd Adds 7 to 120 → 63.5). Chỉ xét mod explicit.
Trúng = có ít nhất craft_need dòng khớp.

Kịch bản (chế độ auto), mỗi dòng 1 lệnh, chạy từ trên xuống rồi lặp lại; luôn dừng ngay khi trúng:
  use <tên currency> [if <điều kiện>]      đập currency (tên như trong game, vd Chaos Orb)
  stop [if <điều kiện>]                    dừng
  goto <số dòng> [if <điều kiện>]          nhảy tới dòng (đếm từ 1, chỉ tính dòng lệnh)
Điều kiện nối bằng "and": rarity=normal|magic|rare · mods<2 (so sánh < <= > >= = với số mod explicit)
  · hit / !hit (đã trúng chưa) · has <mẫu> / !has <mẫu> (có mod khớp mẫu).
Vd:  use Orb of Transmutation if rarity=normal
     use Orb of Augmentation if rarity=magic and mods<2
     use Regal Orb if rarity=magic and has Life
     stop if rarity=magic
"""
from __future__ import annotations

import fnmatch
import logging
import re
import threading
import time

from .gamemem import FullReader, GameMemError
from .osdep.mouse import InputError, VirtualMouse

log = logging.getLogger("poe2tools.craft")

RARITY = {"normal": 0, "magic": 1, "rare": 2, "unique": 3}
OPS = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
       "=": lambda a, b: a == b, "==": lambda a, b: a == b}
TABLET_WORDS = ("Tablet",)
FRAGMENT_WORDS = ("Tablet", "Splinter", "Fragment", "Key", "Crest", "Breachstone", "Simulacrum", "Writ")


class CraftError(Exception):
    pass


# ---------------- mod mong muốn ----------------
def _pat(p: str) -> str:
    p = p.strip()
    return p if "*" in p or "?" in p else f"*{p}*"


def parse_target(text: str) -> list[dict]:
    out = []
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.match(r"^(.+?)\s*(<=|>=|==|<|>|=)\s*(-?\d+(?:\.\d+)?)$", line)
        if m:
            out.append({"pat": _pat(m.group(1)), "op": m.group(2), "val": float(m.group(3)), "text": line})
        else:
            out.append({"pat": _pat(line), "op": None, "val": None, "text": line})
    return out


def mod_value(vals) -> float:
    return sum(vals) / len(vals) if vals else 1.0


def matches(rule: dict, mod: tuple) -> bool:
    _kind, mid, vals = mod
    if not fnmatch.fnmatchcase(mid.lower(), rule["pat"].lower()):
        return False
    return rule["op"] is None or OPS[rule["op"]](mod_value(vals), rule["val"])


def explicit(mods) -> list:
    return [m for m in mods if m[0] == "explicit"]


def evaluate(mods, rules, need: int) -> tuple[bool, list[str]]:
    """(trúng?, các dòng đã khớp)."""
    ex = explicit(mods)
    got = [r["text"] for r in rules if any(matches(r, m) for m in ex)]
    return bool(rules) and len(got) >= max(1, need), got


# ---------------- kịch bản ----------------
def parse_cond(text: str):
    terms = []
    for t in re.split(r"\s+and\s+", (text or "").strip(), flags=re.I) if text and text.strip() else []:
        t = t.strip()
        if t.lower() in ("hit", "!hit"):
            terms.append(("hit", t.startswith("!")))
        elif (m := re.match(r"^rarity\s*=\s*(\w+)$", t, re.I)) and m.group(1).lower() in RARITY:
            terms.append(("rarity", RARITY[m.group(1).lower()]))
        elif m := re.match(r"^mods\s*(<=|>=|==|<|>|=)\s*(\d+)$", t, re.I):
            terms.append(("mods", m.group(1), int(m.group(2))))
        elif m := re.match(r"^(!?)has\s+(.+)$", t, re.I):
            terms.append(("has", bool(m.group(1)), _pat(m.group(2))))
        else:
            raise CraftError(f"điều kiện không hiểu: {t!r}")
    return terms


def check(terms, state: dict) -> bool:
    for t in terms:
        if t[0] == "hit" and state["hit"] == t[1]:
            return False
        if t[0] == "rarity" and state["rarity"] != t[1]:
            return False
        if t[0] == "mods" and not OPS[t[1]](len(explicit(state["mods"])), t[2]):
            return False
        if t[0] == "has":
            has = any(fnmatch.fnmatchcase(m[1].lower(), t[2].lower()) for m in explicit(state["mods"]))
            if has == t[1]:
                return False
    return True


def parse_script(text: str) -> list[dict]:
    out = []
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.match(r"^(.*?)\s+if\s+(.*)$", line, re.I)
        body, cond = (m.group(1).strip(), m.group(2)) if m else (line, "")
        if m := re.match(r"^(?:use|đập)\s+(.+)$", body, re.I):
            step = {"op": "use", "arg": m.group(1).strip()}
        elif re.match(r"^(?:stop|dừng)$", body, re.I):
            step = {"op": "stop"}
        elif m := re.match(r"^goto\s+(\d+)$", body, re.I):
            step = {"op": "goto", "arg": int(m.group(1))}
        else:
            raise CraftError(f"lệnh không hiểu: {line!r}")
        step["cond"], step["text"] = parse_cond(cond), line
        out.append(step)
    for s in out:
        if s["op"] == "goto" and not 1 <= s["arg"] <= len(out):
            raise CraftError(f"goto {s['arg']}: không có dòng đó")
    if not any(s["op"] == "use" for s in out):
        raise CraftError("kịch bản chưa có lệnh use")
    return out


def next_step(script, pc: int, state: dict, max_hops: int = 200):
    """Từ dòng pc: trả về (bước 'use'/'stop', pc sau đó) – bỏ qua dòng điều kiện sai, đi theo goto."""
    for _ in range(max_hops):
        s = script[pc]
        nxt = (pc + 1) % len(script)
        if not check(s["cond"], state):
            pc = nxt
            continue
        if s["op"] == "goto":
            pc = s["arg"] - 1
            continue
        return s, nxt
    raise CraftError("kịch bản lặp vô hạn mà không đập gì (xem lại điều kiện / goto)")


# ---------------- đọc bàn craft ----------------
def _center(r):
    return r[0] + r[2] / 2, r[1] + r[3] / 2


def find_bench(reader: FullReader, w: int, h: int) -> dict:
    """{kind, item, rect, name, rarity, mods, currencies {tên: {rect, stack}}}; CraftError nếu không dùng được."""
    reader.attach()
    pages = reader.stash_pages(reader.ingame(), w, h)
    left = [p for p in pages if p["rect"] and p["rect"][0] < w / 2]
    right = [p for p in pages if p["rect"] and p["rect"][0] >= w / 2]
    bench = None
    for p in left:
        names = [i["name"] for i in p["items"]]
        if sum(i["stackable"] and "Orb" in i["name"] for i in p["items"]) >= 3:
            kind = "currency"
        elif any(any(k in n for k in FRAGMENT_WORDS) for n in names):
            kind = "tablet"
        else:
            continue
        slot = [i for i in p["items"] if i["direct"] and not i["stackable"]]
        bench = (kind, p, slot[0] if slot else None)
        break
    if bench is None:
        raise CraftError("Không thấy tab Currency (hoặc Fragment/Tablet cho tablet) đang mở trong rương – "
                         "không có tab đó thì không dùng được craft")
    kind, page, slot = bench
    if slot is None:
        raise CraftError(f"Chưa có đồ trong ô giữa tab {'Currency' if kind == 'currency' else 'Fragment/Tablet'}")
    is_tablet = any(k in slot["name"] for k in TABLET_WORDS)
    if is_tablet and kind != "tablet":
        raise CraftError("Tablet phải đặt vào ô của tab Fragment/Tablet")
    if kind == "tablet" and not is_tablet:
        raise CraftError("Tab Fragment/Tablet chỉ dùng để craft tablet – đồ thường đặt vào tab Currency")
    cur = {}
    for p in [page] + right:                       # currency trong tab, thiếu thì lấy trong túi đồ
        for i in p["items"]:
            if i["stackable"] and i["rect"] and i["name"] not in cur:
                cur[i["name"]] = {"rect": i["rect"], "stack": i["stack"]}
    return {"kind": kind, "item": slot["item"], "slot_el": slot["el"], "rect": slot["rect"], "name": slot["name"],
            "rarity": slot["rarity"], "mods": reader.item_mods(slot["item"]), "currencies": cur}


def refresh_item(reader: FullReader, bench: dict) -> dict | None:
    """Đọc lại nhanh đồ trong ô (sau mỗi lần đập). None nếu ô trống / rương đóng."""
    if not reader.ui_visible(bench["slot_el"]):
        return None
    it = reader.slot_item(bench["slot_el"])
    if not it:
        return None
    idn = reader.item_identity(it)
    return {**bench, "item": it, "rarity": idn["rarity"], "name": idn["name"], "mods": reader.item_mods(it)}


def summary(b: dict | None) -> dict:
    if not b:
        return {}
    return {"kind": b["kind"], "name": b["name"], "rarity": b["rarity"],
            "mods": [{"kind": k, "id": i, "values": v} for k, i, v in b["mods"]],
            "currencies": {n: c["stack"] for n, c in sorted(b["currencies"].items())}}


# ---------------- chạy ----------------
class Crafter:
    def __init__(self, cfg, send, screen_size):
        self.cfg, self.send, self.screen_size = cfg, send, screen_size
        self.reader = FullReader()
        self.running, self.mode, self.status, self.error = False, "", "", ""
        self.last: dict = {}
        self.history: list = []           # [{n, currency, mods, hit}]
        self._thread = None
        self._lock = threading.Lock()

    # --- giao tiếp
    def read(self) -> dict:
        w, h = self.screen_size()
        with self._lock:
            b = find_bench(self.reader, w, h)
        self.last = summary(b)
        return self.last

    def toggle(self) -> bool:
        if self.running:
            self.running = False
            return False
        c = self.cfg()
        rules = parse_target(c.craft_target)
        if not rules:
            raise CraftError("Chưa nhập mod mong muốn")
        script = parse_script(c.craft_script) if c.craft_mode == "auto" else None
        w, h = self.screen_size()
        with self._lock:
            find_bench(self.reader, w, h)         # báo lỗi ngay nếu chưa mở tab / chưa đặt đồ
        self.running, self.mode, self.error, self.history = True, c.craft_mode, "", []
        target = self._auto if c.craft_mode == "auto" else self._semi
        self._thread = threading.Thread(target=self._run, args=(target, rules, script), daemon=True, name="craft")
        self._thread.start()
        return True

    def _run(self, target, rules, script):
        try:
            target(rules, script)
        except (CraftError, GameMemError, InputError) as e:
            self.error = str(e)
            self._say(f"Craft dừng: {e}", "#ff6060")
        except Exception as e:  # noqa: BLE001
            log.exception("craft lỗi")
            self.error = str(e)
            self._say(f"Craft lỗi: {e}", "#ff6060")
        finally:
            self.running = False
            if self.error or self.mode == "semi":
                self.send(op="hide", layer="craftblock")

    def _say(self, text: str, color="#ffd24a", seconds=4):
        self.status = text
        w, _ = self.screen_size()
        self.send(op="show", layer="craft", width=w, seconds=seconds,
                  panels=[{"x": 40, "y": 60, "lines": [[text, color]]}])

    def _block(self, b: dict, lines, seconds=3600):
        w, _ = self.screen_size()
        x, y, rw, rh = b["rect"]
        self.send(op="show", layer="craftblock", width=w, seconds=seconds, block=[[x, y, rw, rh]],
                  rings=[[x + rw / 2, y + rh / 2, max(rw, rh) / 2 + 8, "#ff3030", "TRÚNG MOD – đã chặn click"]],
                  panels=[{"x": x, "y": y + rh + 30, "lines": [[t, "#80ff80"] for t in lines[:6]]}])

    # --- bán tự động
    def _semi(self, rules, _script):
        c = self.cfg()
        w, h = self.screen_size()
        with self._lock:
            b = find_bench(self.reader, w, h)
        self._say("Craft bán tự động: cứ đập, trúng mod thì ô đồ bị chặn click", seconds=3)
        blocked, gone, sig = False, 0.0, None
        while self.running:
            with self._lock:
                cur = refresh_item(self.reader, b)
            if cur is None:
                gone = gone or time.time()
                if time.time() - gone > 3:
                    raise CraftError("Rương đóng hoặc ô đồ trống")
                time.sleep(0.2)
                continue
            gone = 0.0
            b = cur
            s = (b["rarity"], tuple(b["mods"]))
            if s != sig:
                sig = s
                hit, got = evaluate(b["mods"], rules, c.craft_need)
                self.last = summary(b)
                if s and self.history is not None:
                    self.history.append({"n": len(self.history) + 1, "mods": [m[1] for m in explicit(b["mods"])],
                                         "hit": hit})
                    self.history = self.history[-200:]
                if hit and not blocked:
                    self._block(b, got)
                    self.status = "trúng mod: " + ", ".join(got)
                elif not hit and blocked:
                    self.send(op="hide", layer="craftblock")
                    self.status = "đang theo dõi"
                elif not hit:
                    self.status = f"đang theo dõi ({len(got)}/{max(1, c.craft_need)} mod)"
                blocked = hit
            time.sleep(0.05)
        self.send(op="hide", layer="craftblock")
        self.status = "đã tắt"

    # --- tự động
    def _auto(self, rules, script):
        c = self.cfg()
        w, h = self.screen_size()
        with self._lock:
            b = find_bench(self.reader, w, h)
        mouse = VirtualMouse(w, h)
        try:
            pc, n = 0, 0
            while self.running:
                hit, got = evaluate(b["mods"], rules, c.craft_need)
                self.last = summary(b)
                if hit:
                    self._block(b, got, seconds=15)       # chặn click thêm 15 giây cho chắc
                    self._say(f"Craft xong sau {n} lần: " + ", ".join(got), "#80ff80", 8)
                    self.status = f"trúng sau {n} lần: " + ", ".join(got)
                    time.sleep(1.0)
                    return
                step, pc = next_step(script, pc, {"hit": hit, "rarity": b["rarity"], "mods": b["mods"]})
                if step["op"] == "stop":
                    self._say(f"Craft dừng theo kịch bản sau {n} lần ({step['text']})", seconds=6)
                    return
                if n >= c.craft_max:
                    raise CraftError(f"đã đập {n} lần (giới hạn craft_max) mà chưa trúng")
                name = step["arg"]
                cur = b["currencies"].get(name) or next(
                    (v for k, v in b["currencies"].items() if k.lower() == name.lower()), None)
                if not cur or cur["stack"] <= 0:
                    raise CraftError(f"hết hoặc không thấy {name} trong tab / túi đồ")
                before = (b["rarity"], tuple(b["mods"]))
                self.status = f"lần {n + 1}: {name}"
                mouse.click(*_center(cur["rect"]), "right")
                time.sleep(c.craft_delay)
                mouse.click(*_center(b["rect"]), "left")
                n += 1
                t0, changed = time.time(), None
                while time.time() - t0 < 2.0:
                    time.sleep(0.05)
                    with self._lock:
                        changed = refresh_item(self.reader, b)
                    if changed is None:
                        raise CraftError("Rương đóng hoặc đồ bị lấy khỏi ô – dừng")
                    if (changed["rarity"], tuple(changed["mods"])) != before:
                        break
                else:
                    raise CraftError(f"đập {name} mà đồ không đổi (đồ không nhận currency này?) – "
                                     "có thể còn currency trên chuột")
                with self._lock:
                    fresh = find_bench(self.reader, w, h)       # số currency còn lại
                b = {**changed, "currencies": fresh["currencies"]}
                self.history.append({"n": n, "currency": name, "mods": [m[1] for m in explicit(b["mods"])],
                                     "hit": False})
                self.history = self.history[-200:]
                time.sleep(c.craft_delay)
            self.status = "đã dừng"
        finally:
            mouse.close()

    def close(self):
        self.running = False
