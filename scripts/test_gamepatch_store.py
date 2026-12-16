import hashlib, json, os, shutil, struct, sys, tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp())
os.environ["POE2_TOOLS_HOME"] = str(tmp / "cfg")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from poe2tools import gamepatch as g  # noqa: E402

U16 = lambda t: b"\xff\xfe" + t.encode("utf-16-le")
FOG = U16('{\r\n "version": 6,\r\n "nodes": [\r\n  {"a": [1,2]}\r\n ],\r\n "links": [\r\n  [1]\r\n ],\r\n "unused_links": []\r\n}')
ASH = U16('version 3\r\nextends "Metadata/Parent"\r\nAnimationController { metadata = "x" }\r\nlots of ash')
FOGATT = U16('version 3\r\nextends "Metadata/FmtParent"\r\nclient { AnimatedRender { x } FixedMesh { y } }')
GUIDE = U16('version 3\r\nextends "Metadata/FmtParent"\r\nAttachedAnimatedObject { "wind_stream_01.ao" }\r\nclient { FixedMesh { } }')
OTHER = b"other file" * 1000
FILES = {
    g.FOG_FILE: FOG,
    g.DELIRIUM_DIR + "/ashes.ao": ASH,
    g.DELIRIUM_DIR + "/sub/fogattachment.aoc": FOGATT,
    g.DELIRIUM_GUIDING: GUIDE,
    "art/other.dds": OTHER,
}
TEMPLATE = type("T", (), {"compressor": 13, "unk1": 1, "unk": [0, 0, 0, 0]})()


def make_index():
    data = b"".join(FILES.values())
    game_bundle = g.Bundle.from_raw(data, TEMPLATE).serialize()
    paths = list(FILES)
    rep = b"".join(struct.pack("<i", 1) + p.encode() + b"\0" for p in paths)
    path_bundle = g.Bundle.from_raw(rep, TEMPLATE).serialize()
    raw = struct.pack("<i", 1) + struct.pack("<i", 20) + b"Folders/metadata/pet" + struct.pack("<i", len(data))
    raw += struct.pack("<i", len(paths))
    off = 0
    for p in paths:
        raw += struct.pack("<Qiii", g.murmur64a(p.encode()), 0, off, len(FILES[p]))
        off += len(FILES[p])
    raw += struct.pack("<i", 1) + struct.pack("<Qiii", g.murmur64a(b""), 0, len(rep), len(rep))
    raw += path_bundle
    return g.Bundle.from_raw(raw, TEMPLATE).serialize(), game_bundle


# ---------- GGPK builder (version 3) ----------
def build_ggpk(out: Path, index: bytes, game_bundle: bytes):
    buf = bytearray(b"\0" * 28)

    def file_rec(name, content):
        nr = name.encode("utf-16-le") + b"\0\0"
        off = len(buf)
        buf.extend(struct.pack("<I4si", 44 + len(nr) + len(content), b"FILE", len(name) + 1)
                   + hashlib.sha256(content).digest() + nr + content)
        return off

    def dir_rec(name, children):  # children: [(name, off)]
        nr = name.encode("utf-16-le") + b"\0\0"
        ents = sorted((g.name_hash(n), o) for n, o in children)
        off = len(buf)
        ln = 48 + len(nr) + 12 * len(ents)
        buf.extend(struct.pack("<I4sii", ln, b"PDIR", len(name) + 1, len(ents)) + hashlib.sha256(name.encode()).digest()
                   + nr + b"".join(struct.pack("<Iq", h, o) for h, o in ents))
        return off

    pet = file_rec("pet.bundle.bin", game_bundle)
    meta = dir_rec("metadata", [("pet.bundle.bin", pet)])
    other = file_rec("zzz.bundle.bin", b"zz")
    folders = dir_rec("Folders", [("metadata", meta), ("zzz.bundle.bin", other)])
    idx = file_rec("_.index.bin", index)
    b2 = dir_rec("Bundles2", [("_.index.bin", idx), ("Folders", folders)])
    root = dir_rec("", [("Bundles2", b2)])
    struct.pack_into("<I4sIqq", buf, 0, 28, b"GGPK", 3, root, 0)
    out.write_bytes(buf)


def dir_hashes(path: Path):
    gg = g.Ggpk(path, False)
    out = {}
    for p in ("Bundles2", "Bundles2/Folders", "Bundles2/_.index.bin"):
        d, i = gg.find(p)[-1]
        out[p] = gg.node_hash(d["entries"][i][1])
    out["root"] = gg.node_hash(gg.root_off)
    gg.close()
    return out


def read_game(path: Path):
    st = g.open_store(path, False)
    try:
        b, files, dirs, pb = g.parse_index(g.Bundle(st.read("_.index.bin")).read_all())
        out = {}
        for p in FILES:
            r = files[g.murmur64a(p.encode())]
            out[p] = g.Bundle(st.read(b[r[1]][0] + ".bundle.bin")).read(r[2], r[3])
        return out, [x[0] for x in b]
    finally:
        st.finish()


def run(path, **kw):
    a = dict(minimap=False, reveal=0.18, colormods=False, mod_choices={}, group_colors={}, atlasfog=True,
             delirium=True, log=lambda s: None)
    a.update(kw)
    return g.run(str(path), **a)


def check(path: Path, steam=False):
    pet_before = (path.parent / "Folders/metadata/pet.bundle.bin").read_bytes() if steam else None
    h0 = None if steam else dir_hashes(path)
    s = run(path, dry_run=True)
    assert len(s["changed"]) == 4 and not s["missed"], s
    s = run(path)
    assert len(s["changed"]) == 4 and not s["missed"], s
    cur, names = read_game(path)
    assert names[-1] == "Folders/Poe2Tools_0", names
    assert b'"nodes": [],' in cur[g.FOG_FILE].decode("utf-16-le").encode()
    assert "weather_rig.ast" in cur[g.DELIRIUM_DIR + "/ashes.ao"].decode("utf-16-le")
    assert "FixedMesh" not in cur[g.DELIRIUM_DIR + "/sub/fogattachment.aoc"].decode("utf-16-le")
    assert "wind_stream" not in cur[g.DELIRIUM_GUIDING].decode("utf-16-le")
    assert cur["art/other.dds"] == OTHER
    if steam:
        assert (path.parent / "Folders/metadata/pet.bundle.bin").read_bytes() == pet_before
    else:
        assert dir_hashes(path) == h0, "hashes changed"
        st = g.open_store(path, False); assert st.read("Folders/metadata/pet.bundle.bin") == GAME_BUNDLE; st.finish()
    # again: nothing to do
    s = run(path); assert not s["changed"], s
    # Delirium off -> those three go back, fog stays, bundle switches to _1
    s = run(path, delirium=False); assert len(s["changed"]) == 3, s
    cur, names = read_game(path)
    assert names[-1] == "Folders/Poe2Tools_1" and cur[g.DELIRIUM_DIR + "/ashes.ao"] == ASH and cur[g.FOG_FILE] != FOG
    # restore all -> original, our bundle dropped from index
    s = run(path, restore_all=True); assert len(s["changed"]) == 1, s
    cur, names = read_game(path)
    assert cur == FILES and not any(n.startswith("Folders/Poe2Tools_") for n in names), names
    # patch again after restore (GGPK: file _0 exists already as an orphan -> overwritten)
    s = run(path); assert len(s["changed"]) == 4
    s = run(path, restore_all=True); cur, _ = read_game(path); assert cur == FILES
    if not steam:
        assert dir_hashes(path) == h0


INDEX, GAME_BUNDLE = make_index()
# GGPK
gp = tmp / "standalone" / "Content.ggpk"; gp.parent.mkdir()
build_ggpk(gp, INDEX, GAME_BUNDLE)
check(gp)
print("GGPK ok")
# Steam layout
sd = tmp / "steam" / "Bundles2"; (sd / "Folders/metadata").mkdir(parents=True)
(sd / "_.index.bin").write_bytes(INDEX); (sd / "Folders/metadata/pet.bundle.bin").write_bytes(GAME_BUNDLE)
check(sd / "_.index.bin", steam=True)
print("Steam ok")


# legacy: a file patched by the old method (content appended in the game bundle, manifest without orig)
def legacy_case():
    gp2 = tmp / "legacy" / "Content.ggpk"; gp2.parent.mkdir()
    build_ggpk(gp2, INDEX, GAME_BUNDLE)
    st = g.open_store(gp2, True)
    raw = g.Bundle(st.read("_.index.bin")).read_all()
    b, files, dirs, pb = g.parse_index(raw)
    gb = g.Bundle(st.read("Folders/metadata/pet.bundle.bin"))
    patched = g.patch_fog(FOG)
    (off,) = gb.append([patched])
    new = bytearray(raw); r = files[g.murmur64a(g.FOG_FILE.encode())]
    struct.pack_into("<ii", new, r[0] + 12, off, len(patched)); struct.pack_into("<i", new, b[0][1], gb.unc)
    ib = g.Bundle(st.read("_.index.bin")); ib.replace_raw(raw, bytes(new))
    st.write("Folders/metadata/pet.bundle.bin", gb.serialize()); st.write("_.index.bin", ib.serialize()); st.finish()
    bk = g.Backup(gp2.resolve()); bk.record(g.FOG_FILE, FOG, patched); bk.save()
    s = run(gp2, delirium=False, atlasfog=False); assert s["changed"] == [g.FOG_FILE], s
    cur, _ = read_game(gp2); assert cur[g.FOG_FILE] == FOG
    s = run(gp2); cur, _ = read_game(gp2); assert b'"nodes": [],' in cur[g.FOG_FILE].decode("utf-16-le").encode()
    print("legacy ok")


legacy_case()
shutil.rmtree(tmp)
