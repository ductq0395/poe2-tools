"""Dò vì sao patch Atlas Fog không ăn (chỉ đọc, không ghi gì vào game).

Chạy:  ~/.local/share/pipx/venvs/poe2-tools/bin/python ~/Downloads/poe2-tools/scripts/atlasfog-probe.py
Kết quả ghi ra ~/.config/poe2-tools/atlasfog-probe.txt
"""
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from poe2tools import gamepatch as g  # noqa: E402
from poe2tools.config import CONFIG_DIR  # noqa: E402

OUT = CONFIG_DIR / "atlasfog-probe.txt"
NAME_KEYS = ("worldmap", "fogofwar", "fog_of_war", "atlas")
TEXT_EXT = (".fxgraph", ".mat", ".hlsl", ".ffx", ".ao", ".aoc", ".ot", ".otc", ".json", ".txt", ".epk", ".pet", ".fxshader")
GREP = ("FogOfWar", "fogofwar", "fog_of_war", "WorldMap::Fog")
lines: list[str] = []


def say(s: str = "") -> None:
    print(s)
    lines.append(s)


def text_of(b: bytes) -> str:
    if b[:2] == b"\xff\xfe" or (len(b) > 8 and b[1:8:2] == b"\0\0\0\0"):
        return b.decode("utf-16-le", "replace")
    return b.decode("latin-1")


def main() -> None:
    cfg = json.loads((CONFIG_DIR / "config.json").read_text())
    path = Path(cfg["patch_game_path"]).expanduser()
    say(f"game: {path}  (mtime {path.stat().st_mtime:.0f})")
    store = g.open_store(path, writable=False)
    try:
        raw = g.Bundle(store.read("_.index.bin")).read_all()
        bundles, files, dirs, path_bundle = g.parse_index(raw)
        data = g.Bundle(path_bundle).read_all()
        allp: set[str] = set()
        for off, size in dirs.values():
            allp.update(g.decode_paths(data[off:off + size]))
        say(f"{len(allp)} path trong index")

        # 1) file fog hiện tại có phải bản tool đã ghi không
        bk = g.Backup(path.resolve())
        rec = files.get(g.murmur64a(g.FOG_FILE.encode()))
        cache: dict[int, g.Bundle] = {}

        def read(p: str) -> bytes:
            r = files[g.murmur64a(p.lower().encode())]
            if r[1] not in cache:
                cache[r[1]] = g.Bundle(store.read(bundles[r[1]][0] + ".bundle.bin"))
            return cache[r[1]].read(r[2], r[3])

        if rec:
            cur = read(g.FOG_FILE)
            want = bk.data["files"].get(g.FOG_FILE, {}).get("written")
            h = hashlib.sha256(cur).hexdigest()
            say(f"\n[1] {g.FOG_FILE}: {len(cur)} bytes, bundle {bundles[rec[1]][0]}")
            say("    = bản patch của tool" if h == want else f"    KHÁC bản tool ghi (sha {h[:12]}, mong đợi {str(want)[:12]}) → game/launcher đã ghi đè?")
        else:
            say(f"\n[1] KHÔNG còn {g.FOG_FILE} trong index")

        # 2) mọi path liên quan worldmap / fog of war / atlas
        cand = sorted(p for p in allp if any(k in p.lower() for k in NAME_KEYS))
        say(f"\n[2] {len(cand)} path có tên chứa {NAME_KEYS}:")
        for p in cand:
            r = files.get(g.murmur64a(p.lower().encode()))
            say(f"    {p}  ({r[3] if r else '?'} bytes)")

        # 3) file text (tên bất kỳ trong metadata/materials, shaders, hoặc có tên ở [2]) nhắc tới fog of war
        scan = [p for p in allp if p.lower().endswith(TEXT_EXT) and (
            p.lower().startswith(("metadata/materials/", "shaders/")) or p in cand)]
        say(f"\n[3] quét nội dung {len(scan)} file text tìm {GREP} …")
        by_b: dict[int, list[str]] = {}
        for p in scan:
            r = files.get(g.murmur64a(p.lower().encode()))
            if r and r[3] < 8_000_000:
                by_b.setdefault(r[1], []).append(p)
        hits = 0
        for bi, ps in by_b.items():
            cache.clear()
            for p in ps:
                try:
                    t = text_of(read(p))
                except Exception as e:  # noqa: BLE001
                    say(f"    ! {p}: {e}")
                    continue
                n = {k: t.count(k) for k in GREP if k in t}
                if n:
                    hits += 1
                    say(f"    {p}: {n}")
        say(f"    → {hits} file")
    finally:
        store.finish()
    OUT.write_text("\n".join(lines))
    print(f"\nĐã ghi {OUT}")


if __name__ == "__main__":
    main()
