"""Test chỉ đường Atlas (đọc bộ nhớ): logic chọn mục tiêu / chiếu / mũi tên trên dữ liệu giả.
Thêm --live khi game đang mở Atlas: đọc thật và in tóm tắt."""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from poe2tools import atlas  # noqa: E402
from poe2tools.atlas_mem import Node, hops, path  # noqa: E402

CFG = SimpleNamespace(atlas_scale=1.0, atlas_offset_x=0.0, atlas_offset_y=0.0, atlas_kinds={})
W, H = 3440, 1440


def node(gx, gy, code="MapSteppe", state=0, mech=(), headline="", stats=()):
    # canvas giả: mỗi ô lưới cách 150 đơn vị, ô (0, 0) ở giữa màn hình
    s = H / 1600
    x, y = (W / 2) / s - 20 + gx * 150, (H / 2) / s - 20 + gy * 150
    return Node(0, (gx, gy), state, code, code, x, y, 40, 1, True, headline, tuple(mech), tuple(stats))


def check(cond, msg):
    print(("OK   " if cond else "LỖI ") + msg)
    if not cond:
        check.fail = True


check.fail = False


def main():
    # lưới 9x9, nối 4 hướng; giữa là hideout + 1 map đã chạy
    nodes = {}
    for gx in range(-4, 5):
        for gy in range(-4, 5):
            nodes[(gx, gy)] = node(gx, gy)
    nodes[(0, 0)] = node(0, 0, "HideoutDivine", 1)
    nodes[(1, 0)] = node(1, 0, state=3)
    nodes[(4, 0)] = node(4, 0, "MapPrecursorTowerGrass")                      # tower gần (3 bước từ (1,0))
    nodes[(-4, -4)] = node(-4, -4, "MapSwampTower")                           # tower xa
    nodes[(2, 2)] = node(2, 2, "MapPrecursorTowerDesert", state=3)            # tower đã chạy → bỏ
    nodes[(0, 3)] = node(0, 3, mech=("breach",))
    nodes[(-2, 0)] = node(-2, 0, "MapUberBoss_CopperCitadel")
    nodes[(-3, 3)] = node(-3, 3, "MapUberBoss_JadeCitadel")                   # boss, không phải citadel
    nodes[(3, -3)] = node(3, -3, headline="Powerful Map Boss")
    nodes[(30, 0)] = node(30, 0, mech=("delirium",))                          # rất xa → ngoài màn
    ns = list(nodes.values())
    edges = []
    for (gx, gy) in nodes:
        for d in ((1, 0), (0, 1)):
            if (gx + d[0], gy + d[1]) in nodes:
                edges.append(((gx, gy), (gx + d[0], gy + d[1])))
    for x in range(5, 31):
        edges.append(((x - 1, 0), (x, 0)) if x > 5 else ((4, 0), (5, 0)))
        nodes[(x, 0)] = nodes.get((x, 0)) or node(x, 0)
    ns = list(nodes.values())

    b = hops(edges, [(0, 0), (1, 0)])
    check(b["dist"][(4, 0)] == 3 and path(b["prev"], (4, 0))[0] in ((0, 0), (1, 0)), "BFS số bước + đường đi")

    proj = atlas.Projection(ns, W, H, CFG)
    cx, cy = proj(nodes[(0, 0)])
    check(abs(cx - W / 2) < 1 and abs(cy - H / 2) < 1, f"chiếu ô (0,0) về giữa màn: {cx:.0f},{cy:.0f}")

    kinds = {**atlas.default_kinds(), "delirium": {"on": True, "max": 1}, "mapboss": {"on": True, "max": 1},
             "boss": {"on": True, "max": 1}}
    ch = atlas.choose(ns, edges, kinds, proj)
    by = {t["kind"]: t for t in ch}
    check(by["tower"]["node"].grid == (4, 0) and by["tower"]["hops"] == 3, "tower: chọn cái ít bước nhất, bỏ tower đã chạy")
    check(by["hideout"]["node"].grid == (0, 0), "hideout có dù đã ở đó")
    check(by["citadel"]["node"].code == "MapUberBoss_CopperCitadel", "Copper Citadel là citadel")
    check(by["boss"]["node"].code == "MapUberBoss_JadeCitadel", "Jade Citadel là boss")
    check(by["breach"]["node"].grid == (0, 3), "breach theo stat nội dung")
    check(by["mapboss"]["node"].grid == (3, -3), "map boss theo tên nội dung")
    check(by["delirium"]["hops"] == 29, "delirium xa: 29 map")

    msg = atlas.overlay_msg(ch, proj, 2)
    check(msg["width"] == W and msg["rings"] and msg["arrows"] and msg["lines"], "overlay có vòng, mũi tên, đường đi")
    arrow = next(a for a in msg["arrows"] if a[4].startswith("Delirium"))
    check(abs(arrow[2]) < 0.05 and arrow[0] > W - 120, f"mũi tên delirium chỉ sang phải ở mép phải ({arrow[0]:.0f}, góc {arrow[2]:.2f})")
    check(all(110 <= a[0] <= W - 110 for a in msg["arrows"]), "mũi tên nằm trong lề")

    # node có toạ độ canvas vô nghĩa (phối cảnh) → hướng theo ô lưới
    far = node(-30, 0, mech=("ritual",))
    far.x, far.y = 3.9e6, -7e5
    ns2 = ns + [far]
    p2 = atlas.Projection(ns2, W, H, CFG)
    fx, _fy = p2(far)
    check(fx < 0, f"node toạ độ hỏng dùng ô lưới: x={fx:.0f} (phải ở bên trái)")

    if "--live" in sys.argv:
        from poe2tools.atlas_mem import AtlasReader
        r = AtlasReader()
        real = r.nodes()
        e = r.edges(real)
        sc = atlas.AtlasScanner(None, lambda **k: None)
        sc._size = (W, H)
        got = sc.read(CFG)
        print(f"live: {len(real)} node, {len(e)} đường nối; đếm: { {k: v for k, v in sc.last['counts'].items() if v} }")
        for t in sc.last["targets"]:
            print("   ", t["name"], "→", t["map"], t["grid"], f"{t['hops']} map", t["state"], t["content"])
        check(len(real) > 100 and e and got["chosen"], "đọc thật được node, đường nối, mục tiêu")

    print("\nTẤT CẢ OK" if not check.fail else "\nCÓ LỖI")
    sys.exit(1 if check.fail else 0)


if __name__ == "__main__":
    main()
