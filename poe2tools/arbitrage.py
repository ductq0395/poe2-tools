"""Arbitrage qua Chaos / Divine cho khung flip cạnh Currency Exchange.

Cách tính lấy từ app poe-currency-arbitrage (cổng 8789): đồ thị tỉ giá từ dữ liệu tab Flip (poe.ninja),
mỗi món chỉ đổi được với 2 "hub" Chaos và Divine nên mọi chu trình đều qua hub, dài nhất 4 bước:
  3 bước: Chaos -> món -> Divine -> Chaos (hoặc chiều ngược lại)
  4 bước: Chaos -> món A -> Divine -> món B -> Chaos
Mỗi bước trừ phí (vàng / trượt giá) `fee`. Lọc dữ liệu hỏng trước khi tìm, không thì chu trình "lời" nhất
luôn là món có giá sai: bỏ món mà giá qua cặp Chaos và qua cặp Divine lệch quá `max_spread`, bỏ cặp giao dịch
ít hơn `min_volume` divine/ngày.

Khác app gốc: cặp đang mở trên Exchange dùng tỉ giá sàn trong game lúc này (`live`) thay cho poe.ninja.
"""
from __future__ import annotations

import math

CHAOS, DIVINE = "Chaos Orb", "Divine Orb"
HUBS = (CHAOS, DIVINE)
MAX_PROFIT = 1.0        # chu trình lãi ròng trên 100% = dữ liệu sai (giá lật chiều, món ít giao dịch) → không hiện
LIVE_FACTOR = 3.0       # giá sàn lệch poe.ninja quá 3 lần thì coi là đọc sai, dùng poe.ninja


class Graph:
    def __init__(self, fdata: dict, fee: float = 0.008, max_spread: float = 0.25, min_volume: float = 5.0):
        self.fee, self.max_spread, self.min_volume = fee, max_spread, min_volume
        self.div_chaos = dc = float(fdata.get("div_chaos") or 0)
        self.rates: dict[tuple[str, str], float] = {}
        self.skipped: dict[str, float] = {}          # tên -> độ lệch giá 2 cặp (món bị bỏ vì dữ liệu vô lý)
        self.items: dict[str, dict] = {}
        if dc <= 0:
            return
        self.rates[(DIVINE, CHAOS)], self.rates[(CHAOS, DIVINE)] = dc, 1 / dc
        for it in fdata.get("items", []):
            name, c, ipd = it.get("name"), float(it.get("chaos_price") or 0), float(it.get("items_per_div") or 0)
            if not name or c <= 0 or ipd <= 0 or name in HUBS:
                continue
            self.items[name] = it
            spread = (dc / ipd - c) / c
            if abs(spread) > max_spread:
                self.skipped[name] = spread
                continue
            if float(it.get("vol_chaos") or 0) >= min_volume:
                self.rates[(CHAOS, name)], self.rates[(name, CHAOS)] = 1 / c, c
            if float(it.get("vol_div") or 0) >= min_volume:
                self.rates[(DIVINE, name)], self.rates[(name, DIVINE)] = ipd, 1 / ipd
        self._top = None

    def _rate(self, a: str, b: str, live: dict | None) -> float:
        if live and (a, b) in live:
            return live[(a, b)]
        return self.rates.get((a, b), 0.0)

    def _mult(self, path: list[str], live: dict | None = None) -> float:
        m = 1.0
        for a, b in zip(path, path[1:]):
            r = self._rate(a, b, live)
            if r <= 0:
                return 0.0
            m *= r * (1 - self.fee)
        return m

    def _linked(self, live: dict | None) -> list[str]:
        """Món đổi được với CẢ Chaos và Divine (poe.ninja hoặc sàn lúc này)."""
        out = []
        for n in self.items:
            if all(self._rate(h, n, live) > 0 and self._rate(n, h, live) > 0 for h in HUBS):
                out.append(n)
        return out

    def item_cycles(self, name: str, live: dict | None = None, limit: int = 3, steps: int = 3) -> list[tuple[float, list[str]]]:
        """Chu trình có món `name`, lời giảm dần: [(lãi ròng, đường đi bắt đầu và kết thúc ở Chaos)].
        live: {(từ, đến): tỉ giá} của cặp đang mở trên Exchange (sàn lúc này), đè lên poe.ninja.
        steps=4 thêm chu trình qua 1 món nữa – lời của nó thường đến từ món kia nên khung flip chỉ dùng 3 bước."""
        out = []
        for path in ([CHAOS, name, DIVINE, CHAOS], [CHAOS, DIVINE, name, CHAOS]):
            m = self._mult(path, live)
            if m and m - 1 <= MAX_PROFIT:
                out.append((m - 1, path))
        best4 = {}
        for other in self._linked(live) if steps >= 4 else ():
            if other == name:
                continue
            for path in ([CHAOS, name, DIVINE, other, CHAOS], [CHAOS, other, DIVINE, name, CHAOS]):
                m = self._mult(path, live)
                if m and m - 1 <= MAX_PROFIT and m - 1 > best4.get(path[1] == name, (-9, None))[0]:
                    best4[path[1] == name] = (m - 1, path)
        out += best4.values()
        out.sort(key=lambda x: -x[0])
        return out[:limit]

    def top(self, n: int = 3, min_profit: float = 0.03, steps: int = 3) -> list[tuple[float, list[str]]]:
        """Chu trình lời nhất trên toàn thị trường (mỗi món 1 lần, như app arbitrage), theo poe.ninja."""
        if self._top is None:
            found = []
            names = self._linked(None)
            for x in names:
                for path in ([CHAOS, x, DIVINE, CHAOS], [CHAOS, DIVINE, x, CHAOS]):
                    m = self._mult(path)
                    if min_profit <= m - 1 <= MAX_PROFIT:
                        found.append((m - 1, path))
            if steps >= 4:
                for x in names:
                    for y in names:
                        if x != y:
                            m = self._mult([CHAOS, x, DIVINE, y, CHAOS])
                            if min_profit <= m - 1 <= MAX_PROFIT:
                                found.append((m - 1, [CHAOS, x, DIVINE, y, CHAOS]))
            found.sort(key=lambda t: -t[0])
            used, self._top = set(), []
            for p, path in found:
                its = {x for x in path if x not in HUBS}
                if its & used:
                    continue
                used |= its
                self._top.append((p, path))
        return self._top[:n]


def short(name: str) -> str:
    """Tên gọn cho overlay: Chaos / Divine, bỏ "Orb of", cắt tên quá dài."""
    if name in HUBS:
        return name.split()[0]
    s = name.replace("Orb of ", "").replace(" Orb", "")
    return s if len(s) <= 26 else s[:25] + "."


def path_text(path: list[str]) -> str:
    return " > ".join(short(x) for x in path)


def _oriented(rows, market: float) -> list[float]:
    """Mỗi dòng (A, B) → số I Want mỗi 1 I Have, chọn A/B hoặc B/A gần Market Ratio hơn (theo tỉ lệ)."""
    out = []
    for a, b, _c in rows:
        if a > 0 and b > 0:
            x, y = a / b, b / a
            out.append(x if abs(math.log(x / market)) <= abs(math.log(y / market)) else y)
    return out


def live_rates(book: dict) -> dict:
    """Tỉ giá sàn trong game của cặp đang mở: {(từ, đến): số món nhận mỗi 1 món đưa}.
    offered / wanted là 2 phía thị trường (mỗi phía tự ghi theo thứ tự món riêng): xoay theo Market Ratio
    (book["market"] = I Want / I Have), phía giá thấp = bán I Have vào (lấy giá cao nhất phía đó),
    phía giá cao = mua I Have (lấy giá thấp nhất)."""
    have, want, market = book.get("have_name", ""), book.get("want_name", ""), float(book.get("market") or 0)
    if not have or not want or market <= 0:
        return {}
    sides = [v for v in (_oriented(book.get("offered") or [], market), _oriented(book.get("wanted") or [], market)) if v]
    if not sides:
        return {}
    sides.sort(key=lambda v: sum(v) / len(v))
    out = {}
    if len(sides) == 2:
        bid, ask = max(sides[0]), min(sides[1])
    else:                                   # chỉ 1 phía: dưới Market Ratio là phía mua vào I Have, trên là phía bán
        bid, ask = (max(sides[0]), None) if min(sides[0]) <= market * 1.001 else (None, min(sides[0]))
    if bid:
        out[(have, want)] = bid             # đưa 1 I Have nhận bid I Want
    if ask:
        out[(want, have)] = 1 / ask         # đưa 1 I Want nhận 1/ask I Have
    return out


def expected_rate(a: str, b: str, items: dict, div_chaos: float) -> float:
    """Tỉ giá a -> b (số b nhận mỗi 1 a) theo poe.ninja, kể cả món bị lọc khỏi đồ thị; 0 nếu không biết."""
    if (a, b) == (DIVINE, CHAOS):
        return div_chaos
    if (a, b) == (CHAOS, DIVINE):
        return 1 / div_chaos if div_chaos else 0.0
    selling = b in HUBS                      # món -> hub, ngược lại hub -> món
    it = items.get(a if selling else b)
    if not it:
        return 0.0
    c, ipd = float(it.get("chaos_price") or 0), float(it.get("items_per_div") or 0)
    if c <= 0 or ipd <= 0:
        return 0.0
    hub = b if selling else a
    per_item = c if hub == CHAOS else 1 / ipd          # hub mỗi 1 món
    return per_item if selling else 1 / per_item


def sane(live: dict, items: dict, div_chaos: float, factor: float = LIVE_FACTOR) -> dict:
    """Bỏ tỉ giá sàn lệch poe.ninja quá `factor` lần (đọc sổ lệnh sai chiều…). Không có giá poe.ninja thì giữ."""
    out = {}
    for (a, b), r in live.items():
        e = expected_rate(a, b, items, div_chaos)
        if not e or 1 / factor <= r / e <= factor:
            out[(a, b)] = r
    return out
