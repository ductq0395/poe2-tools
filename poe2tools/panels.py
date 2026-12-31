"""Giá trong hòm đồ và các tab rương chuyên dụng (TABS): nhận món bằng ICON (poe.ninja), số lượng bằng OCR.

- Hòm đồ: lưới 12x5, cạnh ô = 52.6/1080 chiều cao màn hình. Pha của lưới dò từ các icon currency khớp mạnh.
- Tab rương: ô không nằm trên lưới, tỉ lệ icon có thể khác → dò tỉ lệ 1 lần cho mỗi tab rồi nhớ trong icons/layout.json.
  Tab nào đang mở = nhóm có nhiều icon khác nhau khớp nhất. Thêm tab mới chỉ cần thêm 1 dòng vào TABS.
- Cửa sổ Favours (Ritual trong map): tìm chữ "Favours" bằng OCR rồi suy ra lưới 12x10, cùng cỡ ô với hòm đồ.
- Unique (kể cả món nhiều ô): UniqueBook, dùng cho hòm đồ và Favours.
- Orb thường / Greater / Perfect dùng chung icon → đếm vạch "II" / "III" ở góc dưới phải.
- Icon gần như trùng nhau (Reliquary Key, essence cùng bậc…) mà không phân biệt được → trả khoảng giá, không cộng vào tổng.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from .config import CONFIG_DIR, USER_AGENT

log = logging.getLogger("poe2tools.panels")
ICON_DIR = CONFIG_DIR / "icons"
LAYOUT = ICON_DIR / "layout.json"
CELL = 52.6 / 1080              # cạnh 1 ô / chiều cao màn hình
FINE, COARSE = 64, 24           # cỡ chuẩn hoá của 1 ô khi so icon
MIN_SCORE = 0.62
trace: list[dict] = []          # nhật ký từng ô của lần quét gần nhất, ground.py ghi ra file để tìm lỗi
WHITE = 185
RIVAL, SLACK = 1.12, .5         # ứng viên có sai số < RIVAL × món khớp nhất + SLACK thì coi là chưa phân biệt được
COMMON = {"Orb of Transmutation", "Orb of Augmentation", "Regal Orb", "Exalted Orb", "Chaos Orb", "Orb of Alchemy", "Vaal Orb",
          "Divine Orb", "Orb of Annulment", "Orb of Chance", "Scroll of Wisdom", "Artificer's Orb", "Gemcutter's Prism",
          "Armourer's Scrap", "Blacksmith's Whetstone", "Lesser Jeweller's Orb"}
# tên hiển thị → (khoá trong layout.json, các type của prices.py hoặc tên món nằm trong tab đó)
TABS = {
    "Tab currency": ("cur", ("Currency",)),
    "Tab Expedition": ("expedition", ("Expedition", "Verisium")),
    "Tab Ritual": ("ritual", ("Ritual", "An Audience with the King")),    # món này poe.ninja xếp vào Fragments
    "Tab Essence": ("essence", ("Essences",)),
    "Tab Fragment": ("fragment", ("Fragments",)),
    "Tab Breach": ("breach", ("Breach",)),
    "Tab Socketables": ("socket", ("Runes", "SoulCores", "Idols")),
    "Tab Delirium": ("delirium", ("Delirium",)),
    "Tab Abyss": ("abyss", ("Abyss",)),
}
SLOT_BG = (22, 8, 8)            # nền ô (BGR)


# ---------------- icon ----------------
def icon_file(url: str) -> Path:
    return ICON_DIR / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".img")


def _todo(items: list[dict]) -> list[str]:
    return [u for u in sorted({i["icon"] for i in items if i.get("icon")}) if not icon_file(u).exists()]


def missing_icons(items: list[dict]) -> int:
    return len(_todo(items))


async def fetch_icons(items: list[dict]) -> int:
    """Tải icon còn thiếu. Trả số icon tải lỗi."""
    todo = _todo(items)
    if not todo:
        return 0
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    sem, failed = asyncio.Semaphore(8), 0

    async def one(c, url):
        nonlocal failed
        try:
            async with sem:
                r = await c.get(url)
            r.raise_for_status()
            icon_file(url).write_bytes(r.content)
        except Exception as e:  # noqa: BLE001
            failed += 1
            log.warning("icon %s: %s", url, e)

    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=30, follow_redirects=True) as c:
        await asyncio.gather(*(one(c, u) for u in todo))
    return failed


def _mask(size: int, bottom: float, corner: bool = False):
    """Bỏ vùng số lượng (trên trái), dấu bậc (dưới phải, trừ khi corner) và viền ô."""
    import numpy as np
    m = np.ones((size, size), np.float32)
    e = max(1, round(size * .04))
    m[:e] = m[-e:] = m[:, :e] = m[:, -e:] = 0
    m[:round(size * .29), :round(size * .64)] = 0
    if not corner:
        m[round(size * .62):, round(size * .56):] = 0
    m[round(size * bottom):] = 0
    return m


class IconBook:
    """Icon + giá của mọi món xếp chồng được."""

    def __init__(self, items: list[dict], bottom: float = 1.0):
        import cv2
        import numpy as np
        by_url = defaultdict(list)
        for i in items:
            if i.get("icon") and "base" not in i and i["div"]:
                by_url[i["icon"]].append(i)
        self.items, self.full = [], []
        for url, group in by_url.items():
            f = icon_file(url)
            img = cv2.imdecode(np.frombuffer(f.read_bytes(), np.uint8), cv2.IMREAD_UNCHANGED) if f.exists() else None
            if img is None or img.ndim != 3 or img.shape[0] != img.shape[1]:
                continue                # chưa tải được, hoặc món nhiều ô
            if img.shape[2] == 3:
                img = np.dstack([img, np.full(img.shape[:2], 255, np.uint8)])
            a = img[..., 3:].astype(np.float32) / 255
            self.full.append((img[..., :3] * a + np.array(SLOT_BG) * (1 - a)).astype(np.uint8))
            self.items.append(group)
        self.mask, self.vec, self.raw = {}, {}, {}
        for s in (COARSE, FINE):
            m = _mask(s, bottom)
            t = np.array([cv2.resize(f, (s, s), interpolation=cv2.INTER_AREA) for f in self.full], np.float32)
            self.mask[s], self.raw[s] = m, t
            self.vec[s] = self._norm(t.reshape(len(t), s, s, 3), m)
        self.corner = _mask(FINE, bottom, corner=True)
        self.probes = [n for n, g in enumerate(self.items) if g[0]["type"] == "Currency"
                       or g[0]["name"] in ("Verisium", "Liquid Verisium")]
        self.tabs = {t: [n for n, g in enumerate(self.items) if g[0]["type"] in types or g[0]["name"] in types] for t, (_, types) in TABS.items()}

    @staticmethod
    def _norm(x, w):
        """(n, s, s, 3) → vector đã trừ trung bình theo kênh, nhân sqrt(w), chuẩn hoá: tích vô hướng = NCC."""
        import numpy as np
        w = w[None, ..., None]
        mu = (x * w).sum((1, 2), keepdims=True) / w.sum()
        v = ((x - mu) * np.sqrt(w)).reshape(len(x), -1)
        return v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-3 * v.shape[1] ** .5)

    def rough(self, image, boxes, only=None):
        """Như match() nhưng chỉ so ở cỡ COARSE, nhanh hơn ~20 lần: [(điểm, chỉ số icon hợp nhất)]."""
        import cv2
        import numpy as np
        if not boxes:
            return []
        ids = np.array(only if only is not None else range(len(self.items)))
        soft, k = cv2.blur(image, (3, 3)), 1 / COARSE
        x = np.array([cv2.warpAffine(soft, np.float32([[c * k, 0, x + c * k / 2 - .5], [0, c * k, y + c * k / 2 - .5]]),
                                     (COARSE, COARSE), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                     borderMode=cv2.BORDER_REPLICATE) for x, y, c in boxes], np.float32)
        q = self._norm(x, self.mask[COARSE]) @ self.vec[COARSE][ids].T
        return [(float(v.max()), int(ids[v.argmax()])) for v in q]

    def match(self, image, boxes, only=None):
        """boxes: [(x, y, cạnh)] góc trên trái, số thực. Trả [(điểm, [chỉ số icon có thể là món này])]."""
        import cv2
        import numpy as np

        def crop(x, y, c, s):
            k = c / s
            M = np.float32([[k, 0, x + k / 2 - .5], [0, k, y + k / 2 - .5]])
            return cv2.warpAffine(soft, M, (s, s), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                  borderMode=cv2.BORDER_REPLICATE)
        if not boxes:
            return []
        ids = np.array(only if only is not None else range(len(self.items)))
        shifts = [(dx, dy) for dy in (-1.5, 0, 1.5) for dx in (-1.5, 0, 1.5)]
        soft = cv2.blur(image, (3, 3))      # COARSE thu nhỏ ~3 lần, làm mượt trước để không răng cưa
        x = np.array([crop(bx + dx, by + dy, c, COARSE) for bx, by, c in boxes for dx, dy in shifts], np.float32)
        q = self._norm(x, self.mask[COARSE]) @ self.vec[COARSE][ids].T
        q = q.reshape(len(boxes), len(shifts), -1)
        soft = image
        out = []
        for b, (bx, by, c) in enumerate(boxes):
            if q[b].max() < MIN_SCORE - .15:
                out.append((0.0, []))
                continue
            dx, dy = shifts[int(q[b].max(1).argmax())]
            cand = ids[np.argsort(-q[b].max(0))[:30]]
            near = [(dx + i, dy + j) for i in (-.8, 0, .8) for j in (-.8, 0, .8)]
            y = np.array([crop(bx + i, by + j, c, FINE) for i, j in near], np.float32)
            r = self._norm(y, self.mask[FINE]) @ self.vec[FINE][cand].T
            best = float(r.max())
            at, r = near[int(r.max(1).argmax())], r.max(0)
            close = cand[r > best - .08]
            if len(close) > 1:
                # so màu cần khớp chính xác, mà hình trong các icon cùng họ đặt lệch nhau → canh riêng từng ứng viên
                step = [i * .75 for i in range(-4, 5)]
                ys = np.array([crop(bx + at[0] + i, by + at[1] + j, c, FINE) for i in step for j in step], np.float32)
                fit = self._norm(ys, self.mask[FINE]) @ self.vec[FINE][close].T
                close = self._decide(ys[fit.argmax(0)], close)
            out.append((best, [int(n) for n in close]))
        return out

    def _decide(self, ys, close):
        """Icon cùng khuôn: essence chỉ khác màu, Reliquary Key chỉ khác huy hiệu góc dưới phải. NCC bỏ qua màu trung
        bình nên ở đây so thẳng điểm ảnh, chỉ cho phép lệch độ sáng chung, và chú trọng chỗ các ứng viên khác nhau.
        ys: ảnh ô đã canh riêng cho từng ứng viên."""
        import numpy as np
        # góc dưới phải chỉ dùng được khi không ứng viên nào có dấu bậc II/III
        m = self.mask[FINE] if any(len(self.items[n]) > 1 for n in close) else self.corner
        t = self.raw[FINE][close]
        w = m * t.std(0).mean(-1)
        if w.sum() <= 0:
            return close
        w = (w / w.sum())[..., None]
        err = []
        for one, y in zip(t, ys):
            ty, tt = (w * one).sum() / 3, (w * y).sum() / 3
            gain = float((w * (one - ty) * (y - tt)).sum() / max((w * (one - ty) ** 2).sum(), 1e-6))
            gain = min(1.35, max(.65, gain))
            shift = min(20, max(-20, tt - gain * ty))
            err.append(float((w * (y - gain * one - shift) ** 2).sum() / 3) ** .5)
        err = np.array(err)
        order = np.argsort(err)
        keep = err[order] < err[order[0]] * RIVAL + SLACK
        return close[order][keep]

    def _scan_gray(self, gray, only, cell, px, use):
        """Chạy use(bản đồ khớp, icon, đổi toạ độ) cho từng icon, song song. So dải giữa icon trên ảnh xám thu nhỏ."""
        import cv2
        f = min(1.0, px / cell)                 # thu nhỏ để ô còn ~px pixel
        small = cv2.resize(gray, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
        s = cell * f
        y0, y1, x0, x1 = round(s * .32), round(s * .66), round(s * .12), round(s * .88)

        def one(n):
            t = cv2.cvtColor(cv2.resize(self.full[n], (round(s), round(s)), interpolation=cv2.INTER_AREA),
                             cv2.COLOR_BGR2GRAY)[y0:y1, x0:x1]
            return use(cv2.matchTemplate(small, t, cv2.TM_CCOEFF_NORMED), n, lambda x, y: ((x - x0) / f, (y - y0) / f))
        with ThreadPoolExecutor(os.cpu_count() or 4) as pool:
            return list(pool.map(one, only))

    def tops(self, gray, only, cell, px) -> list[float]:
        """Điểm khớp cao nhất của từng icon."""
        return self._scan_gray(gray, only, cell, px, lambda r, n, at: float(r.max()))

    def peaks(self, gray, only, cell, need=.72, px=36, apart=None):
        """Tìm icon ở bất kỳ đâu trong ảnh xám. Trả [(điểm, x, y, chỉ số)] – góc trên trái của ô, đã bỏ trùng.
        apart: hai kết quả cách nhau ít hơn chừng này px thì coi là trùng (mặc định nửa ô)."""
        import cv2
        import numpy as np
        around = np.ones((9, 9), np.uint8)

        def use(r, n, at):
            ys, xs = np.nonzero((r > need) & (r >= cv2.dilate(r, around)))
            v = r[ys, xs]
            return [(float(v[i]), *at(int(xs[i]), int(ys[i])), n) for i in np.argsort(-v)[:80]]
        hits = sorted((h for found in self._scan_gray(gray, only, cell, px, use) for h in found), reverse=True)
        out, gap = [], apart or cell * .5
        grid = defaultdict(list)                # ô vuông cạnh gap → chỉ cần so với 9 ô lân cận
        for h in hits:
            i, j = int(h[1] // gap), int(h[2] // gap)
            if any(abs(h[1] - o[1]) <= gap and abs(h[2] - o[2]) <= gap
                   for a in (-1, 0, 1) for b in (-1, 0, 1) for o in grid.get((i + a, j + b), ())):
                continue
            grid[i, j].append(h)
            out.append(h)
        return out


# ---------------- unique ----------------
def icon_cells(url: str) -> tuple[int, int] | None:
    """Số ô (ngang, dọc) món chiếm trong hòm, ghi trong link poecdn: /gen/image/<base64 JSON>/…"""
    try:
        part = url.split("/gen/image/")[1].split("/")[0]
        meta = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))[2]
        return int(meta["w"]), int(meta["h"])
    except (IndexError, KeyError, ValueError, TypeError):
        return None


def plain(group: list[dict]) -> list[dict]:
    """Cùng 1 unique có bản Runeforged/Runemastered (đắt hơn nhiều, icon y hệt) → lấy giá bản thường, là bản rớt ra."""
    return [i for i in group if not i["base"].startswith(("Runeforged ", "Runemastered "))] or group


class UniqueBook:
    """Unique, kể cả món nhiều ô. Icon poecdn trong suốt, 47 px mỗi ô. Hình có thể nhỏ hơn số ô món chiếm
    (focus 2x3 ô, hình 2x2) và luôn nằm giữa → khoá shapes = (ô ngang, ô dọc, hình ngang, hình dọc)."""
    LOW, HIGH = 12, 32          # px mỗi ô khi so thô / so kỹ

    def __init__(self, items: list[dict]):
        import cv2
        import numpy as np
        by_url = defaultdict(list)
        for i in items:
            if i.get("icon") and "base" in i and i["div"]:
                by_url[i["icon"]].append(i)
        self.shapes: dict[tuple, dict] = {}
        for url, group in by_url.items():
            f = icon_file(url)
            img = cv2.imdecode(np.frombuffer(f.read_bytes(), np.uint8), cv2.IMREAD_UNCHANGED) if f.exists() else None
            if img is None or img.ndim != 3 or img.shape[2] != 4:
                continue
            h, w = (max(1, round(d / 47)) for d in img.shape[:2])
            W, H = icon_cells(url) or (w, h)
            g = self.shapes.setdefault((max(W, w), max(H, h), w, h), {"img": [], "items": []})
            g["img"].append(img)
            g["items"].append(plain(group))
        for (_, _, w, h), g in self.shapes.items():
            for s in (self.LOW, self.HIGH):
                small = np.array([cv2.resize(i, (w * s, h * s), interpolation=cv2.INTER_AREA) for i in g["img"]], np.float32)
                a = small[..., 3:] / 255
                # chỉ so phần có hình (nền ô đổi màu xanh/đỏ/lục theo trạng thái) và viền sát quanh hình:
                # món mảnh như gậy, focus cần cả đường bao
                ring = np.ones((s // 6 | 1, s // 6 | 1))
                m = np.array([cv2.dilate((x > .2).astype(np.float32), ring) for x in a[..., 0]])
                g[s] = self._prepare(small[..., :3] * a + np.array(SLOT_BG) * (1 - a), m)
            g.pop("img")

    @staticmethod
    def _prepare(t, m):
        import numpy as np
        m = m[..., None]
        n = m.sum((1, 2), keepdims=True).clip(1)
        d = (t - (t * m).sum((1, 2), keepdims=True) / n) * m
        flat = d.reshape(len(d), -1)
        flat = flat / (np.linalg.norm(flat, axis=1, keepdims=True) + 1e-6)
        return flat, np.repeat(m, 3, -1).reshape(len(d), -1), t.reshape(len(d), -1)

    @staticmethod
    def _ncc(x, prepared):
        """(số ô, số icon): NCC có mặt nạ riêng cho từng icon."""
        import numpy as np
        t, m, _ = prepared
        x = x.reshape(len(x), -1)
        top = x @ t.T
        var = 0
        for c in range(3):                      # phương sai theo từng kênh màu
            mc, xc = m[:, c::3], x[:, c::3]
            var = var + (xc ** 2) @ mc.T - (xc @ mc.T) ** 2 / mc.sum(1).clip(1)
        return top / np.sqrt(np.maximum(var, 25.0 * t.shape[1] * .2))

    def find(self, image, grid, need=.76) -> list[tuple]:
        """grid = (x0, y0, cạnh, cột, hàng). Trả [(điểm, cột, hàng, w, h, [nhóm món])] không chồng nhau."""
        import cv2
        import numpy as np
        x0, y0, c, cols, rows = grid
        soft = cv2.GaussianBlur(image, (0, 0), c / self.LOW / 3)
        hits = []

        def crop(src, x, y, w, h, s):
            M = np.float32([[c / s, 0, x + c / s / 2 - .5], [0, c / s, y + c / s / 2 - .5]])
            return cv2.warpAffine(src, M, (w * s, h * s), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                  borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        for (W, H, w, h), g in self.shapes.items():
            ox, oy = x0 + (W - w) / 2 * c, y0 + (H - h) / 2 * c
            at = [(i, j) for j in range(rows - H + 1) for i in range(cols - W + 1)]
            if not at:
                continue
            q = self._ncc(np.array([crop(soft, ox + i * c, oy + j * c, w, h, self.LOW) for i, j in at]), g[self.LOW])
            for n in np.flatnonzero(q.max(1) > need - .22):
                i, j = at[n]
                cand = np.argsort(-q[n])[:12]
                sub = tuple(p[cand] for p in g[self.HIGH])
                y = np.array([crop(image, ox + i * c + dx, oy + j * c + dy, w, h, self.HIGH)
                              for dx in (-1.5, 0, 1.5) for dy in (-1.5, 0, 1.5)])
                r = self._ncc(y, sub)
                y, r = y[int(r.max(1).argmax())].reshape(-1), r.max(0)
                if r.max() < need:
                    continue
                close = np.flatnonzero(r > r.max() - .05)
                if len(close) > 1:              # cùng khuôn khác màu → so thẳng điểm ảnh
                    m = sub[1][close].min(0)
                    err = np.array([(m * (y - sub[2][k]) ** 2).sum() for k in close]) ** .5
                    close = close[err < err.min() * RIVAL]
                hits.append((float(r.max()), i, j, W, H, [it for k in close for it in g["items"][cand[k]]]))
        hits.sort(key=lambda t: -t[0])
        used, out = set(), []
        for t in hits:
            cells = {(t[1] + a, t[2] + b) for a in range(t[3]) for b in range(t[4])}
            if not cells & used:
                used |= cells
                out.append(t)
        return out


# ---------------- đọc số ----------------
def _cut(image, x, y, c, x0, x1, y0, y1):
    return image[max(0, round(y + c * y0)):max(0, round(y + c * y1)), max(0, round(x + c * x0)):max(0, round(x + c * x1))]


def tier(image, x, y, c, y0=.69, y1=.85) -> int:
    """Số vạch trắng ở góc dưới phải: 0 = thường, 2 = Greater, 3 = Perfect (1 = đọc không rõ)."""
    import cv2
    import numpy as np
    a = _cut(image, x, y, c, .62, .97, y0, y1)
    if not a.size:
        return 0
    a = cv2.resize(a, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)      # ở 1440p mỗi vạch chỉ rộng ~2,5 px
    col = (a.min(-1) > 150).mean(0) > .7
    return int(np.count_nonzero(np.diff(np.concatenate([[0], col.astype(int)])) == 1))


def _number(image, box):
    """Ảnh (trắng trên đen) của số lượng ở góc trên trái, đã xoá nền icon; None nếu không có số."""
    import cv2
    import numpy as np
    x, y, c = box
    a = _cut(image, x, y, c, .02, .90, .03, .32)
    if min(a.shape[:2]) < 6:
        return None
    k = 210 / c                                 # chữ số cao ~35 px sau khi phóng
    g = cv2.resize(a, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC).min(-1)
    n, lab, st, _ = cv2.connectedComponentsWithStats((g > WHITE).astype(np.uint8), connectivity=8)
    group = None                                # [trái, trên, phải, dưới] của cụm số
    keep = np.zeros(g.shape, np.uint8)
    for m in sorted(range(1, n), key=lambda m: st[m][0]):
        bx, by, bw, bh, area = st[m]
        if bh < 5 or area < 25 or bh > 50 or bw > 45 or area < bw * bh * .16:
            continue                            # quá to, hoặc chỉ là đường viền mảnh của icon
        me = (lab == m).astype(np.uint8)
        ring = (cv2.dilate(me, np.ones((9, 9), np.uint8)) > 0) & (lab == 0)
        if np.median(g[ring]) > 115:            # chữ số có viền đen, mảng sáng của icon thì không
            continue
        if group is None:
            if bx > 45:                         # số luôn bắt đầu sát mép trái
                break
            if by > 38:                         # vụn icon ở dưới số
                continue
            group = [bx, by, bx + bw, by + bh]
        elif bx - group[2] > 20:
            break
        else:
            new = [group[0], min(group[1], by), max(group[2], bx + bw), max(group[3], by + bh)]
            tall = group[3] - group[1] >= 26    # đã đủ chiều cao 1 chữ số → mảnh sau phải cùng hàng
            if new[3] - new[1] > 48 or (tall and (by < group[1] - 11 or by + bh > group[3] + 11)):
                if bh >= 22 and bx - group[2] <= 14 and abs(by - group[1]) < 14:
                    return None             # có thể là chữ số chưa đọc được: thà bỏ còn hơn báo thiếu
                continue
            group = new
        keep |= me
    if group is None or not 24 <= group[3] - group[1] <= 48:
        return None
    # nét mảnh (gạch ngang của 4, 5) dưới ngưỡng WHITE: lấy lại phần mờ hơn nhưng dính liền với chữ số
    n2, lab2, st2, _ = cv2.connectedComponentsWithStats((g > 105).astype(np.uint8), connectivity=8)
    x0, y0, x1, y1 = max(0, group[0] - 14), max(0, group[1] - 3), group[2] + 5, group[3] + 3
    for m in np.unique(lab2[keep > 0]):
        if m and st2[m][3] <= 50 and st2[m][2] <= 130:
            keep |= (lab2 == m).astype(np.uint8)
    keep = cv2.dilate(keep, np.ones((3, 3), np.uint8))[y0:y1, x0:x1]
    v = np.clip((g[y0:y1, x0:x1].astype(np.float32) - 70) * 1.7, 0, 255) * (keep > 0)
    cols = np.flatnonzero(keep.any(0))
    return v[:, cols[0]:cols[-1] + 1].astype(np.uint8)


def counts(ocr, image, boxes) -> list[int | None]:
    """Đọc số lượng. Bộ nhận chữ kém với 1 chữ số đứng lẻ → lặp lại cả số 3 lần, 3 lần phải ra giống nhau."""
    import cv2
    import numpy as np
    out: list[int | None] = [None] * len(boxes)
    todo, imgs = [], []
    for i, b in enumerate(boxes):
        v = _number(image, b)
        if v is None:
            continue
        one = np.zeros((60, v.shape[1] + 6), np.uint8)
        top = (60 - v.shape[0]) // 2
        one[top:top + v.shape[0], 3:-3] = v
        edge = np.zeros((60, 14), np.uint8)
        todo.append(i)
        imgs.append(cv2.cvtColor(255 - np.hstack([edge, one, one, one, edge]), cv2.COLOR_GRAY2BGR))
    if not todo:
        return out
    rec = getattr(ocr, "text_rec", None) or ocr.text_recognizer      # tên đổi giữa rapidocr 1.2 và 1.4
    for i, (text, *_) in zip(todo, rec(imgs)[0]):
        t = re.sub(r"[^0-9]", "", text.translate(str.maketrans("OoIl|", "00111")))
        n = len(t) // 3
        if 1 <= n <= 4 and t == t[:n] * 3 and t[0] != "0" and int(t[:n]) <= 5000:      # rương chứa tối đa 5000
            out[i] = int(t[:n])
    return out


# ---------------- quét ----------------
def _phase(vals, cell):
    """Pha chung (mod cell) của nhiều toạ độ: trung bình vòng + tỉ lệ đồng thuận."""
    import numpy as np
    z = np.exp(2j * np.pi * np.array(vals) / cell)
    m = z.mean()
    return float(np.angle(m) / (2 * np.pi) * cell % cell), float(abs(m))


def _layout() -> dict:
    try:
        return json.loads(LAYOUT.read_text())
    except (OSError, ValueError):
        return {}


def _remember(key: str, value) -> None:
    d = _layout()
    if d.get(key) != value:
        LAYOUT.parent.mkdir(parents=True, exist_ok=True)
        LAYOUT.write_text(json.dumps({**d, key: value}))


def find_inventory(image, gray, book: IconBook) -> list[tuple]:
    """Các ô hòm đồ [(x, y, cạnh)], rỗng nếu hòm không mở."""
    H, W = gray.shape
    c = CELL * H
    ox, oy = max(0, round(W - .66 * H)), round(.47 * H)
    area = gray[oy:round(.86 * H), ox:]
    hits = book.peaks(area, book.probes, c)
    size, saved = f"inv {W}x{H}", None
    hits = [h for h in hits if h[0] > .82]
    if hits:
        px, ax = _phase([ox + h[1] for h in hits], c)
        py, ay = _phase([oy + h[2] for h in hits], c)
        if ax > .9 and ay > .9:
            saved = [px, py]
    known = _layout().get(size)
    if saved is None:                   # hòm chỉ có rune/essence…: dùng pha đã nhớ, hoặc vị trí chuẩn của PoE
        saved = known or [(W - 648 / 1080 * H) % c, (588 / 1080 * H) % c]
    if len(hits) >= 3:
        _remember(size, saved)
    # vị trí chuẩn (đúng trên mọi tỉ lệ màn hình), chỉnh cho khớp pha đo được
    x0, y0 = W - 648 / 1080 * H, 588 / 1080 * H
    return [x0 + (saved[0] - x0 + c / 2) % c - c / 2, y0 + (saved[1] - y0 + c / 2) % c - c / 2, c, 12, 5]


def cells(grid) -> list[tuple]:
    x0, y0, c, cols, rows = grid
    return [(x0 + i * c, y0 + j * c, c) for j in range(rows) for i in range(cols)]


def find_favours(image, ocr) -> list | None:
    """Lưới (x0, y0, cạnh, 12, 10) của cửa sổ Favours, None nếu không mở."""
    import cv2
    import numpy as np
    from rapidfuzz import fuzz
    H, W = image.shape[:2]
    c = CELL * H
    top, k = round(.04 * H), min(1.0, 600 / H)
    area = cv2.resize(image[top:round(.24 * H), :max(W // 2, round(W - .58 * H))], None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    # ảnh dẹt hơn 8:1 thì rapidocr coi là 1 dòng chữ và bỏ bước tìm chữ
    area = cv2.copyMakeBorder(area, 0, max(0, area.shape[1] // 6 - area.shape[0]), 0, 0, cv2.BORDER_CONSTANT)
    for box, text, _ in ocr(area, use_cls=False)[0] or []:
        if fuzz.ratio(re.sub("[^a-z]", "", text.lower()), "favours") < 80:
            continue
        cx, cy = (sum(p[a] for p in box) / 4 / k for a in (0, 1))
        x0, y0 = cx - 6 * c, cy + top + 2.18 * c
        if x0 < -c or y0 + 10 * c > H:
            continue
        # OCR lệch vài px → canh lại theo các đường kẻ (sáng hơn ô)
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
        part = gray[max(0, round(y0)):round(y0 + 10 * c), max(0, round(x0)):round(x0 + 12 * c)]
        across, down = part.mean(0), part.mean(1)

        def shift(line, start, n):
            at = np.arange(1, n) * c + start - max(0, round(start))
            xs = np.arange(len(line))
            score = [(np.interp(at + d, xs, line) - np.interp(at + d - 4, xs, line) / 2
                      - np.interp(at + d + 4, xs, line) / 2).sum() for d in np.arange(-7, 7.5, .5)]
            return float(np.arange(-7, 7.5, .5)[int(np.argmax(score))])
        return [x0 + shift(across, x0, 12), y0 + shift(down, y0, 10), c, 12, 10]
    return None


def find_tab(image, gray, book: IconBook, learn: bool) -> tuple[str, list[tuple], tuple | None]:
    """(tên tab đang mở, các ô có icon, tỉ lệ mới dò để ghi nhớ), ("", [], None) nếu không nhận ra tab nào trong TABS.
    Dò nhanh bằng ảnh xám, rồi ứng viên nào cũng phải qua đối chiếu màu cả ô (settle) mới được chọn.
    learn=False: chỉ nhận các tab đã biết tỉ lệ (nhanh); True: chỉ dò các tab CHƯA biết tỉ lệ."""
    import numpy as np
    H, W = gray.shape
    oy = round(.08 * H)
    area = gray[oy:round(.86 * H), :round(.66 * H)]
    base = CELL * H
    known = _layout()
    keys = {t: f"{TABS[t][0]} {W}x{H}" for t in TABS if book.tabs[t]}

    def strength(tab, k, px, most):
        only = book.tabs[tab]
        if len(only) > most:                # lấy đều; currency ưu tiên loại hay có
            common = [n for n in only if re.sub("^(Greater|Perfect) ", "", book.items[n][0]["name"]) in COMMON]
            only = common or only[::-(-len(only) // most)]
        return sum(max(0.0, v - .6) for v in book.tops(area, only, base * k, px))     # nhiều khớp yếu không thắng được ít khớp chắc

    def settle(tab, k, most):
        """[(điểm màu, ô, thuộc tab?)], mỗi chỗ 1 ô. Icon cùng họ khớp lệch nhau vài px → thử tối đa 3 vị trí mỗi chỗ."""
        c = base * k
        places, near = [], defaultdict(list)
        for h in book.peaks(area, book.tabs[tab], c, .55 if most > 100 else .68, apart=2.5):
            i, j = int(h[1] // c), int(h[2] // c)
            p = next((p for a in (-1, 0, 1) for b in (-1, 0, 1) for p in near.get((i + a, j + b), ())
                      if abs(p[0][0] - h[1]) < c / 2 and abs(p[0][1] - h[2]) < c / 2), None)
            if p is None and len(places) < most:
                p = []
                places.append(p)
                near[i, j].append(p)
            if p is not None and len(p) < 3:
                p.append((h[1], h[2]))
        flat = [(n, (x, oy + y, c)) for n, p in enumerate(places) for x, y in p]
        best = {}
        mine = set(book.tabs[tab])
        for (n, box), (score, i) in zip(flat, book.rough(image, [b for _, b in flat])):
            if score > best.get(n, (MIN_SCORE - .1,))[0]:
                best[n] = (score, box, i in mine)
        return list(best.values())

    def good(found):
        """Số ô khớp chắc và đúng nhóm; 0 nếu phần lớn icon trong khung thuộc nhóm khác (tab chưa hỗ trợ)."""
        firm = [f for f in found if f[0] > .76]
        mine = sum(f[2] for f in firm)
        return mine if mine >= len(firm) * .6 else 0

    if not learn:                           # 1. tab đã biết tỉ lệ
        first = sorted((t for t in keys if keys[t] in known), key=lambda t: -strength(t, known[keys[t]], 30, 40))[:3]
        n, tab = max(((good(settle(t, known[keys[t]], 30)), t) for t in first), default=(0, ""))
        if n < 2:
            return "", [], None
        return tab, [f[1] for f in settle(tab, known[keys[tab]], 600)], None
    # 2. (chỉ gọi khi bước 1 không ra gì) dò tỉ lệ cho các tab chưa biết: lấy tỉ lệ hợp nhất của mỗi tab, rồi so các tab bằng đối chiếu màu
    grid = [round(.7 + .05 * i, 2) for i in range(10)]
    rank = []
    for t in keys:
        if keys[t] not in known:
            rank.append(max((strength(t, k, 24, 24), k, t) for k in grid))
    n, k, tab = 0, 0.0, ""
    for _, k1, t in sorted(rank, reverse=True)[:4]:
        got = good(settle(t, k1, 30))
        if got > n:
            n, k, tab = got, k1, t
    if n < 4:
        return "", [], None                       # rương không mở, tab khác, hoặc quá ít món để chắc tỉ lệ
    # tinh chỉnh tỉ lệ bằng điểm màu của các ô chắc nhất (giữ nguyên tâm ô)
    sample = [f[1] for f in sorted(settle(tab, k, 30), reverse=True)[:10]]

    def fit(f):
        c = base * f
        return float(np.mean([m[0] for m in book.rough(image, [(x + (o - c) / 2, y + (o - c) / 2, c) for x, y, o in sample],
                                                       book.tabs[tab])]))
    k = max([k + .01 * d for d in range(-5, 6)], key=fit)
    # rough() dễ bị nền map mờ đánh lừa → kiểm lại bằng match() trước khi quét cả khung
    sure = [m for m in book.match(image, [(x + (o - base * k) / 2, y + (o - base * k) / 2, base * k) for x, y, o in sample])
            if m[0] > .8 and set(m[1]) & set(book.tabs[tab])]
    if len(sure) < 4:
        return "", [], None
    return tab, [f[1] for f in settle(tab, k, 600)], (keys[tab], round(k, 3))


def _name(group: list[dict], strokes: int) -> dict | None:
    """Chọn món trong nhóm dùng chung icon theo dấu bậc."""
    if len(group) == 1:
        return group[0]
    want = {0: "", 2: "Greater ", 3: "Perfect "}.get(strokes)
    tiers = {next((p for p in ("Greater ", "Perfect ") if i["name"].startswith(p)), ""): i for i in group}
    return tiers.get(want) if len(tiers) == len(group) else None      # Uncut gem các level: không biết level


def _entry(box, cand: list[dict], n: int | None, size=(1, 1)) -> dict:
    """{box, size, name, count, low, high (div, đã nhân số lượng), sure}. count None = không đọc được → giá 1 cái."""
    lo, hi = min(cand, key=lambda i: i["div"]), max(cand, key=lambda i: i["div"])
    sure = len(cand) == 1 or hi["div"] <= lo["div"] * 1.25
    names = list(dict.fromkeys(i["name"] for i in cand))
    name = cand[0]["name"] if sure or len(names) == 1 else " / ".join(names[:3]) + ("…" if len(names) > 3 else "")
    return {"box": box, "size": size, "count": n, "sure": sure and n is not None, "name": name,
            "low": lo["div"] * (n or 1), "high": hi["div"] * (n or 1)}


def _lit(image, box, full) -> bool:
    """Icon sáng bình thường (True) hay mờ như ô trống của tab rương."""
    import cv2
    import numpy as np
    x, y, c = box
    # chỉ xét dải giữa ô: phía trên có số lượng, góc dưới phải có dấu II/III trắng
    n = full.shape[0]
    a, b = _cut(image, x, y, c, .1, .9, .32, .64), full[round(n * .32):round(n * .64), round(n * .1):round(n * .9)]
    return bool(a.size and np.std(cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)) > .7 * np.std(cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)))


def read(image, boxes, book: IconBook, ocr, only=None, strict=.8) -> list[dict]:
    """Món xếp chồng trong từng ô. only = các icon của tab rương đang mở."""
    found = list(zip(boxes, book.match(image, boxes)))

    def note(box, ids, score, why, **more):
        trace.append({"box": [round(float(v), 1) for v in box], "score": round(float(score), 3), "result": why,
                      "names": [book.items[i][0]["name"] for i in ids[:4]], **more})
    for b, (score, ids) in found:
        if .3 < score < MIN_SCORE:
            note(b, ids, score, "bỏ: khớp yếu")
    got = [(b, ids, score) for b, (score, ids) in found if score >= MIN_SCORE]
    if only is not None:
        # so với MỌI món, không chỉ món của tab: tab lạ (tab chưa hỗ trợ) thì icon thuộc nhóm khác → không hiện gì
        mine = [g for g in got if set(g[1]) & set(only)]
        firm = [g for g in got if g[2] > strict]
        for b, ids, score in got:
            if not set(ids) & set(only):
                note(b, ids, score, "bỏ: món không thuộc tab này")
        if len([g for g in firm if set(g[1]) & set(only)]) < len(firm) * .6:
            return []
        got = [(b, [i for i in ids if i in only], score) for b, ids, score in mine]
    out = []
    for (box, ids, score), n in zip(got, counts(ocr, image, [g[0] for g in got])):
        if n is None and (score < strict or (only is not None and not _lit(image, box, book.full[ids[0]]))):
            note(box, ids, score, "bỏ: không đọc được số, coi là ô trống")
            continue                    # ô trống của tab rương (icon mờ, không có số), hoặc khớp nhầm
        t = tier(image, *box)
        note(box, ids, score, "hiện", count=n, tier=t)
        cand = []
        for i in ids:
            one = _name(book.items[i], t)
            cand += [one] if one else book.items[i]
        out.append(_entry(box, cand, n))
    return out


def read_grid(image, grid, book: IconBook, uniques: "UniqueBook", ocr) -> list[dict]:
    """Món xếp chồng + unique trong 1 lưới ô."""
    x0, y0, c, _, _ = grid
    out = read(image, cells(grid), book, ocr)
    taken = {(round((i["box"][0] - x0) / c), round((i["box"][1] - y0) / c)) for i in out}
    for _, i, j, w, h, group in uniques.find(image, grid):
        if not {(i + a, j + b) for a in range(w) for b in range(h)} & taken:
            out.append(_entry((x0 + i * c, y0 + j * c, c), group, 1, (w, h)))
    return out


def scan(image, book: IconBook, uniques: "UniqueBook", ocr) -> list[tuple[str, list[dict]]]:
    """[(tên khung, các món)]; rỗng = không mở khung nào → quét đồ rớt như thường."""
    import cv2
    trace.clear()
    if not book.probes:
        return []
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    out = []
    inv = read_grid(image, find_inventory(image, gray, book), book, uniques, ocr)
    if any(i["count"] for i in inv):
        out.append(("Hòm đồ", inv))         # rương mở thì hòm đồ luôn mở theo

    def tab(learn):
        name, boxes, scale = find_tab(image, gray, book, learn)
        got = read(image, boxes, book, ocr, book.tabs[name]) if name else []
        if scale and sum(i["count"] is not None for i in got) >= 3:
            _remember(*scale)               # chỉ nhớ khi chắc chắn, nhớ sai là hỏng mọi lần quét sau
        return [(name, got)] if any(i["count"] for i in got) else []    # không đọc được số nào = khớp nhầm
    known = tab(False) if out else []
    if known:
        return out + known
    favours = find_favours(image, ocr)
    if favours:
        return [("Favours", read_grid(image, favours, book, uniques, ocr))] + out
    return out + tab(True) if out else []
