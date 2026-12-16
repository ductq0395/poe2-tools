"""PoE2 game file patches (port of PoeRedux, MIT, https://github.com/Gineticus/PoeRedux).

* Minimap    – whole minimap visible from the start (shaders/minimap_visibility_pixel.hlsl + blending), with
               PoeRedux's statement-matching edits so a file patched earlier is matched too.
* Color Mods – color waystone / map mod lines by group (data/statdescriptions/*.csd).
* Atlas Fog  – no fog over the Atlas (metadata/materials/environment/worldmap/worldmap_fogofwar.fxgraph).
* Delirium   – no Delirium fog / ash (Delirium.cs): the .ao/.aoc objects under
               metadata/effects/environment/league_affliction and the full-screen guiding fog become empty objects.

Works on standalone Content.ggpk and Steam/Epic Bundles2/_.index.bin.

Storage (same as PoeRedux 1.2.3, 13/12/2026): the game's own bundles are never changed. Every patched file lives in
one bundle of ours, Bundles2/Folders/Poe2Tools_<0|1>.bundle.bin, and the index points those files there; turning a
patch off points the file back to its untouched original. _.index.bin keeps its stored hash and no directory hash
is recomputed, so the launcher sees nothing changed and does not "repair" the patch away.
Modifying game files is against GGG's ToS – the user accepts that risk.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
from pathlib import Path
from typing import Callable

try:
    import ooz  # package "pyooz"
except ImportError:  # app still runs, the patch tab explains how to install it
    ooz = None

from .config import CONFIG_DIR

BACKUP_ROOT = CONFIG_DIR / "game-backup"

# ----------------------------------------------------------------------------- patch definitions
STATDESC_DIR = "data/statdescriptions"       # PoE2 (PoE1 uses metadata/statdescriptions)
VIS_FILE = "shaders/minimap_visibility_pixel.hlsl"
BLEND_FILE = "shaders/minimap_blending_pixel.hlsl"
FOG_FILE = "metadata/materials/environment/worldmap/worldmap_fogofwar.fxgraph"
DELIRIUM_DIR = "metadata/effects/environment/league_affliction"
DELIRIUM_GUIDING = "metadata/effects/weather_attachments/league_delirium/guidingfog.ao"

GROUP_COLORS = {  # PoeRedux defaults
    "Dangerous": "#d12e2e",
    "Annoying": "#ffcc1b",
    "Good": "#4ae63a",
    "Great": "#0ebaff",
    "Neutral": "#e39eff",
}

MOD_LINES = [  # (stat id, text, category, default group) – PoeRedux ModLineCatalog.Poe2 (generated 2026-11-18) + ModColorDefaults.Poe2
    ('map_monsters_attack_speed_+%', '#% increased Monster Attack Speed', 'Monsters', 'Dangerous'),
    ('map_monsters_cast_speed_+%', '#% increased Monster Cast Speed', 'Monsters', 'Dangerous'),
    ('map_monsters_damage_+%', '#% increased Monster Damage', 'Monsters', 'Dangerous'),
    ('map_monsters_movement_speed_+%', '#% increased Monster Movement Speed', 'Monsters', 'Dangerous'),
    ('map_monsters_curse_effect_on_self_+%_final', '#% less effect of Curses on Monsters', 'Monsters', 'Annoying'),
    ('map_monsters_life_+%', '#% more Monster Life', 'Monsters', 'Annoying'),
    ('map_monsters_curse_effect_+%', '#% reduced effect of Curses on Monsters', 'Monsters', 'Annoying'),
    ('map_monsters_additional_chaos_resistance', '+#% Monster Chaos Resistance', 'Monsters', 'Annoying'),
    ('map_monsters_additional_cold_resistance', '+#% Monster Cold Resistance', 'Monsters', 'Annoying'),
    ('map_monsters_additional_elemental_resistance', '+#% Monster Elemental Resistances', 'Monsters', 'Annoying'),
    ('map_monsters_additional_fire_resistance', '+#% Monster Fire Resistance', 'Monsters', 'Annoying'),
    ('map_monsters_additional_lightning_resistance', '+#% Monster Lightning Resistance', 'Monsters', 'Annoying'),
    ('map_monsters_penetrate_elemental_resistances_%', 'Monster Damage Penetrates #% Elemental Resistances', 'Monsters', 'Dangerous'),
    ('map_monsters_elemental_ailment_chance_+%', 'Monster have #% increased Elemental Ailment Application', 'Monsters', 'Dangerous'),
    ('map_monsters_armour_break_physical_damage_%_dealt_as_armour_break', 'Monsters Break Armour equal to #% of Physical Damage dealt', 'Monsters', 'Annoying'),
    ('map_monsters_additional_strength_ratio_%_for_armour', 'Monsters are Armoured', 'Monsters', ''),
    ('map_monsters_additional_dexterity_ratio_%_for_evasion', 'Monsters are Evasive', 'Monsters', ''),
    ('map_monsters_%_all_damage_to_gain_as_chaos', 'Monsters deal #% of Damage as Extra Chaos', 'Monsters', 'Dangerous'),
    ('map_monsters_%_all_damage_to_gain_as_cold', 'Monsters deal #% of Damage as Extra Cold', 'Monsters', 'Dangerous'),
    ('map_monsters_%_all_damage_to_gain_as_fire', 'Monsters deal #% of Damage as Extra Fire', 'Monsters', 'Dangerous'),
    ('map_monsters_%_all_damage_to_gain_as_lightning', 'Monsters deal #% of Damage as Extra Lightning', 'Monsters', 'Dangerous'),
    ('map_monsters_%_physical_damage_to_gain_as_chaos', 'Monsters deal #% of Physical Damage as Extra Chaos', 'Monsters', 'Dangerous'),
    ('map_monsters_%_physical_damage_to_gain_as_cold', 'Monsters deal #% of Physical Damage as Extra Cold', 'Monsters', 'Dangerous'),
    ('map_monsters_%_physical_damage_to_gain_as_fire', 'Monsters deal #% of Physical Damage as Extra Fire', 'Monsters', 'Dangerous'),
    ('map_monsters_%_physical_damage_to_gain_as_lightning', 'Monsters deal #% of Physical Damage as Extra Lightning', 'Monsters', 'Dangerous'),
    ('map_monsters_maximum_life_%_to_add_to_maximum_energy_shield', 'Monsters gain #% of maximum Life as Extra maximum Energy Shield', 'Monsters', 'Annoying'),
    ('map_monsters_critical_strike_multiplier_+', 'Monsters have #% Critical Damage Bonus', 'Monsters', 'Dangerous'),
    ('map_monsters_chance_to_poison_on_hit_%', 'Monsters have #% chance to Poison on Hit', 'Monsters', 'Dangerous'),
    ('map_monsters_chance_to_inflict_bleeding_%', 'Monsters have #% chance to inflict Bleeding on Hit', 'Monsters', 'Dangerous'),
    ('map_monsters_accuracy_rating_+%', 'Monsters have #% increased Accuracy Rating', 'Monsters', 'Annoying'),
    ('map_monsters_ailment_threshold_+%', 'Monsters have #% increased Ailment Threshold', 'Monsters', 'Annoying'),
    ('map_monsters_area_of_effect_+%', 'Monsters have #% increased Area of Effect', 'Monsters', ''),
    ('map_monster_attack_cast_and_movement_speed_+%', 'Monsters have #% increased Attack, Cast and Movement Speed', 'Monsters', 'Dangerous'),
    ('map_monsters_critical_strike_chance_+%', 'Monsters have #% increased Critical Hit Chance', 'Monsters', 'Dangerous'),
    ('map_monsters_hit_damage_stun_multiplier_+%', 'Monsters have #% increased Stun Buildup', 'Monsters', 'Annoying'),
    ('map_monsters_stun_threshold_+%', 'Monsters have #% increased Stun Threshold', 'Monsters', 'Annoying'),
    ('map_monster_damage_+%_final_from_vital_atlas', 'Monsters in your Maps deal #% less Damage', 'Monsters', 'Dangerous'),
    ('map_monster_damage_+%_final_from_deadly_atlas', 'Monsters in your Maps deal #% more Damage', 'Monsters', 'Dangerous'),
    ('map_monsters_base_self_critical_strike_multiplier_-%', 'Monsters take #% reduced Extra Damage from Critical Hits', 'Monsters', 'Annoying'),
    ('map_rare_monster_num_additional_modifiers', 'Rare Monsters have # additional Modifier', 'Monsters', ''),
    ('map_rare_monster_modifiers_chance_%', 'Rare Monsters have a #% increased chance of Monster Modifiers', 'Monsters', 'Good'),
    ('map_additional_player_maximum_resistances_%', '#% maximum Player Resistances', 'Players', 'Dangerous'),
    ('map_elemental_weakness_curse_zones', 'Players are periodically Cursed with Elemental Weakness', 'Players', ''),
    ('map_enfeeble_curse_zones', 'Players are periodically Cursed with Enfeeble', 'Players', ''),
    ('map_temporal_chains_curse_zones', 'Players are periodically Cursed with Temporal Chains', 'Players', ''),
    ('map_player_charges_gained_+%', 'Players gain #% reduced Flask Charges', 'Players', 'Annoying'),
    ('map_player_cooldown_speed_+%_final', 'Players have #% less Cooldown Recovery Rate', 'Players', 'Annoying'),
    ('map_player_life_and_es_recovery_speed_+%_final', 'Players have #% less Recovery Rate of Life and Energy Shield', 'Players', 'Dangerous'),
    ('map_base_ground_fire_damage_to_deal_per_minute', 'Area has patches of Burning Ground', 'Area', 'Annoying'),
    ('map_ground_ice_base_magnitude', 'Area has patches of Chilled Ground', 'Area', 'Annoying'),
    ('map_ground_ice', 'Area has patches of Chilled Ground', 'Area', 'Annoying'),
    ('map_base_ground_fire_damage_to_deal_per_10_seconds', 'Area has patches of Ignited Ground', 'Area', 'Annoying'),
    ('map_ground_lightning', 'Area has patches of Shocked Ground', 'Area', 'Annoying'),
    ('map_ground_lightning_base_magnitude', 'Area has patches of Shocked Ground which increase Damage taken by #%', 'Area', 'Annoying'),
    ('map_packs_fire_projectiles', 'Area is inhabited by ranged monsters', 'Area', 'Dangerous'),
    ('map_number_of_magic_and_rare_packs_+%_and_rare_monster_modifiers_chance_%', '#% increased Monster Rarity', 'Rewards', 'Good'),
    ('map_pack_size_+%', '#% increased Pack size', 'Rewards', 'Good'),
    ('map_item_drop_rarity_+%', '#% increased Rarity of Items found in this Area', 'Rewards', 'Good'),
    ('map_map_item_drop_chance_+%', '#% increased Waystones found in Area', 'Rewards', 'Great'),
    ('map_number_of_magic_packs_+%', '#% increased number of Magic Monsters', 'Rewards', 'Good'),
    ('map_number_of_rare_packs_+%', '#% increased number of Rare Monsters', 'Rewards', 'Good'),
    ('map_number_of_magic_and_rare_packs_+%_final_and_rare_monster_modifiers_chance_+%_final_from_map', '#% more Magic and Rare Monsters Rare Monsters have #% more chance of Monster Modifiers', 'Rewards', 'Good'),
    ('map_pack_size_+%_final_from_map', '#% more Pack size', 'Rewards', 'Good'),
    ('map_item_drop_rarity_+%_final_from_map', '#% more Rarity of Items found in this Area', 'Rewards', 'Good'),
    ('map_map_item_drop_chance_+%_final_from_map', '#% more Waystones found in Area', 'Rewards', 'Great'),
    ('map_monsters_additional_number_of_projecitles', 'Monsters fire # additional Projectiles', 'Rewards', ''),
    ('map_monster_potency_+%', 'Monsters have #% increased Effectiveness', 'Rewards', 'Good'),
    ('map_monster_potency_+%_final_from_map', 'Monsters have #% more Effectiveness', 'Rewards', 'Good'),
]


# --- Minimap (Minimap.cs) ---
_FULLY = "res_color = float4(1.0f, 0.0f, 0.0f, 1.0f);"
_FLOOR = re.compile(r"[ \t]*res_color = max\(res_color, [0-9.]+f\);")
_WALK = re.compile(r"float4 walkable_color = float4\([^;]*\);")
_EDGE = re.compile(r"float4 walkability_map_color = lerp\(walkable_color, float4\([^)]*\), walkable_to_edge_ratio\);")


def _num(v: float) -> str:
    s = f"{v:.5f}".rstrip("0")
    return s + "0" if s.endswith(".") else s


def make_visibility(reveal: float) -> Callable[[bytes], bytes | None]:
    line = f"\tres_color = max(res_color, {_num(max(0.0, min(1.0, reveal)))}f);"

    def tf(data: bytes) -> bytes | None:
        text = data.decode("latin-1")
        m = _FLOOR.search(text)
        if m:
            return text.replace(m.group(0), line).encode("latin-1")
        lines = text.split("\r\n")
        idx = next((i for i, l in enumerate(lines) if _FULLY in l), -1)
        if idx < 0:
            return None
        lines.insert(idx + 1, line)
        return "\r\n".join(lines).encode("latin-1")
    return tf


def make_blending(fill=(0, 0, 0, 0.3), edge=(255, 255, 255, 0.1), edge_gain: float = 12.0) -> Callable[[bytes], bytes | None]:
    f = f"float4({_num(fill[0] / 255)}f, {_num(fill[1] / 255)}f, {_num(fill[2] / 255)}f, {_num(fill[3])}f)"
    e = (f"float4({_num(edge[0] / 255 * edge_gain)}f, {_num(edge[1] / 255 * edge_gain)}f, "
         f"{_num(edge[2] / 255 * edge_gain)}f, {_num(edge[3])}f)")

    def tf(data: bytes) -> bytes | None:
        text = data.decode("latin-1")
        if not _WALK.search(text) or not _EDGE.search(text):
            return None
        text = _WALK.sub(f"float4 walkable_color = {f};", text, count=1)
        text = _EDGE.sub(f"float4 walkability_map_color = lerp(walkable_color, {e}, walkable_to_edge_ratio);", text, count=1)
        return text.encode("latin-1")
    return tf


# --- Atlas fog (AtlasFog.cs): empty the "nodes" and "links" arrays of the fog-of-war material graph ---
def _empty_array(data: str, name: str) -> str:
    key = f'"{name}":'
    i = data.find(key)
    if i < 0:
        return data
    b = data.find("[", i)
    if b < 0:
        return data
    depth, j = 1, b + 1
    while j < len(data) and depth:
        if data[j] == "[":
            depth += 1
        elif data[j] == "]":
            depth -= 1
        j += 1
    if depth == 0:
        comma = data.find(",", j - 1)
        if 0 < comma < j + 5:
            data = data[:i] + f'"{name}": [],' + data[comma + 1:]
    return data


def patch_fog(data: bytes) -> bytes | None:
    text = data.decode("utf-16-le")
    body = text[1:] if text.startswith("\ufeff") else text
    out = _empty_array(_empty_array(body, "nodes"), "links")
    if out == body:
        return None
    return b"\xff\xfe" + out.encode("utf-16-le")

# --- Delirium (Delirium.cs): swap each fog/ash object for a stripped one with the same parent ---
def _lines(*ls: str) -> str:
    return "\r\n".join(ls)  # game files use CR LF


_EMPTY_FMT = _lines("version 3", 'extends "Metadata/FmtParent"')
_FMT_RENDER = _lines("version 3", 'extends "Metadata/FmtParent"', "",
                     "client", "{", "\tAnimatedRender", "\t{", "\t\tcannot_be_disabled = true", "\t}", "}")
_WEATHER_RIG = _lines(  # bare rig: skeleton + bones stay so anything attached still finds them
    "version 3",
    'extends "Metadata/Parent"',
    "BaseAnimationEvents", "{", "}",
    "AnimationController", "{",
    '\tmetadata = "Art/Models/Effects/enviro_effects/weather_attachments/generic_rig/weather_rig.amd"',
    "}",
    "client", "{",
    "\tClientAnimationController", "\t{",
    '\t\tskeleton = "Art/Models/Effects/enviro_effects/weather_attachments/generic_rig/weather_rig.ast"',
    "\t}",
    "\tBoneGroups", "\t{",
    '\t\tbone_group = "box false aux_box1 aux_box2 aux_box3 "',
    "\t}",
    "}")


def delirium_edit(text: str) -> str | None:
    if "Metadata/FmtParent" in text:
        new = _FMT_RENDER if "AnimatedRender" in text else _EMPTY_FMT
    elif "Metadata/Parent" in text:
        new = _WEATHER_RIG
    else:
        return None
    return None if text.lstrip("\ufeff") == new else new


def make_delirium_transform(counter: dict, fmt_only: bool = False) -> Callable[[bytes], bytes | None]:
    """fmt_only: guidingfog.ao – strip only the FmtParent mesh object, never a rig (wind_stream has its own)."""
    def tf(data: bytes) -> bytes | None:
        text = data.decode("utf-16-le", "replace")
        if not text or (fmt_only and "Metadata/FmtParent" not in text):
            return None
        new = delirium_edit(text)
        if new is None:
            return None
        counter["delirium"] = counter.get("delirium", 0) + 1
        return b"\xff\xfe" + new.encode("utf-16-le")
    return tf


# --- Color Mods (ColorMods.cs) ---
_OUR_MARKUP = re.compile(r"<rgb\(\d+,\d+,\d+\)>\{\{(.*?)\}\}")


def _markup(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    return f"rgb({int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)})"


def _recolor_line(line: str, color: str | None) -> str:
    if color is None:
        return _OUR_MARKUP.sub(lambda m: m.group(1), line)
    if "<" in line:
        return re.sub(r"<.*?>", lambda _m: f"<{color}>", line)
    return re.sub(r'".*?"', lambda m: f'"<{color}>{{{{{m.group(0).replace(chr(34), "")}}}}}"', line)


def _int_or_none(s: str) -> int | None:
    try:
        return int(s.replace("\t", "").split(" ")[0])
    except ValueError:
        return None


def recolor_text(text: str, colors: dict[str, str | None]) -> tuple[str, int]:
    """colors: first stat id -> rgb(...) markup, or None to remove our color. Returns (text, blocks found)."""
    lines = text.split("\r\n")
    state, color, left, found = "seek", None, 0, 0
    for i, line in enumerate(lines):
        if line.startswith("description"):
            state = "stat"
            continue
        if state == "stat":
            words = line.split(" ")
            if len(words) >= 2 and words[1] in colors:
                color = colors[words[1]]
                found += color is not None
                state = "count"
            else:
                state = "seek"
        elif state == "count":
            n = _int_or_none(line)
            if n is not None:
                left = n
                state = "recolor" if n > 0 else "count"
        elif state == "recolor":
            lines[i] = _recolor_line(line, color)
            left -= 1
            if left == 0:
                state = "count"
    return "\r\n".join(lines), found


def make_csd_transform(colors: dict[str, str | None], counter: dict) -> Callable[[bytes], bytes | None]:
    def tf(data: bytes) -> bytes | None:
        text = data.decode("utf-16-le")
        body = text[1:] if text.startswith("\ufeff") else text
        if not body or not any(k in body for k in colors):
            return None
        out, found = recolor_text(body, colors)
        counter["blocks"] = counter.get("blocks", 0) + found
        if out == body:
            return None
        return b"\xff\xfe" + out.encode("utf-16-le")
    return tf


# --------------------------------------------------------------------------- hashing
M64 = 0xFFFFFFFFFFFFFFFF


def murmur64a(data: bytes, seed: int = 0x1337B33F) -> int:
    """Path hash used by the bundle index since PoE 3.21.2 (input: lowercase utf-8)."""
    if not data:
        return 0xF42A94E69CFF42FE
    if data.endswith(b"/"):
        data = data[:-1]
    m, r = 0xC6A4A7935BD1E995, 47
    h = (seed ^ (len(data) * m)) & M64
    n8 = len(data) // 8
    for (k,) in struct.iter_unpack("<Q", data[: n8 * 8]):
        k = (k * m) & M64
        k ^= k >> r
        k = (k * m) & M64
        h = ((h ^ k) * m) & M64
    rem = data[n8 * 8:]
    if rem:
        h = ((h ^ int.from_bytes(rem, "little")) * m) & M64
    h = ((h ^ (h >> r)) * m) & M64
    return h ^ (h >> r)


# --------------------------------------------------------------------------- bundle (Oodle chunks)
HDR = struct.Struct("<iiiiiqqii4i")  # 60 bytes
# Oodle compressor id -> block decoder type used for stored (uncompressed) blocks
DECODER_TYPE = {8: 6, 9: 10, 11: 10, 12: 6, 13: 12}


class Bundle:
    def __init__(self, data: bytes):
        f = HDR.unpack_from(data, 0)
        (self.unc, _comp, _head, self.compressor, self.unk1, _u, _c,
         count, self.chunk_size, *self.unk) = f
        if self.chunk_size != 0x40000:
            raise ValueError(f"chunk size lạ: {self.chunk_size}")
        sizes = struct.unpack_from(f"<{count}i", data, HDR.size)
        pos = 12 + _head
        self.chunks: list[bytes] = []
        for s in sizes:
            self.chunks.append(data[pos:pos + s])
            pos += s
        self._raw: dict[int, bytes] = {}

    def chunk_raw_len(self, i: int) -> int:
        return self.chunk_size if i < len(self.chunks) - 1 else self.unc - self.chunk_size * i

    def raw_chunk(self, i: int) -> bytes:
        if i not in self._raw:
            n = self.chunk_raw_len(i)
            out = ooz.decompress(self.chunks[i], n)
            if len(out) != n:
                raise ValueError(f"giải nén chunk {i} thất bại")
            self._raw[i] = out
        return self._raw[i]

    def read(self, offset: int, size: int) -> bytes:
        if size == 0:
            return b""
        a, b = offset // self.chunk_size, (offset + size - 1) // self.chunk_size
        buf = b"".join(self.raw_chunk(i) for i in range(a, b + 1))
        start = offset - a * self.chunk_size
        return buf[start:start + size]

    def read_all(self) -> bytes:
        return b"".join(self.raw_chunk(i) for i in range(len(self.chunks)))

    @classmethod
    def from_raw(cls, raw: bytes, template: "Bundle") -> "Bundle":
        """A new bundle holding `raw` as stored (uncompressed) Oodle blocks, header fields copied from `template`."""
        b = cls.__new__(cls)
        b.compressor, b.unk1, b.chunk_size, b.unk = template.compressor, template.unk1, 0x40000, list(template.unk)
        b.unc, b._raw = len(raw), {}
        b.chunks = [b.stored(raw[i:i + b.chunk_size]) for i in range(0, len(raw), b.chunk_size)]
        return b

    def stored(self, raw: bytes) -> bytes:
        # Oodle block header: 0x0C magic | 0x40 uncompressed | 0x80 restart, then decoder type
        return bytes((0xCC, DECODER_TYPE.get(self.compressor, 6))) + raw

    def serialize(self) -> bytes:
        comp = sum(map(len, self.chunks))
        n = len(self.chunks)
        hdr = HDR.pack(self.unc, comp, 48 + 4 * n, self.compressor, self.unk1,
                       self.unc, comp, n, self.chunk_size, *self.unk)
        return hdr + struct.pack(f"<{n}i", *map(len, self.chunks)) + b"".join(self.chunks)

    def append(self, datas: list[bytes]) -> list[int]:
        """Append files at the end; only the last chunk and new ones are re-encoded."""
        last = len(self.chunks) - 1
        base = self.chunk_size * last if last >= 0 else 0
        tail = self.raw_chunk(last) if last >= 0 else b""
        offsets, pos, parts = [], self.unc, [tail]
        for d in datas:
            offsets.append(pos)
            pos += len(d)
            parts.append(d)
        buf = b"".join(parts)
        keep = self.chunks[:last] if last >= 0 else []
        new = [self.stored(buf[i:i + self.chunk_size]) for i in range(0, len(buf), self.chunk_size)]
        self.chunks = keep + new
        self.unc = base + len(buf)
        self._raw = {}
        return offsets

    def replace_raw(self, old: bytes, new: bytes) -> None:
        """Same-size content change: re-encode only the chunks that differ."""
        assert len(old) == len(new) == self.unc
        cs = self.chunk_size
        for i in range(len(self.chunks)):
            if old[i * cs:(i + 1) * cs] != new[i * cs:(i + 1) * cs]:
                self.chunks[i] = self.stored(new[i * cs:(i + 1) * cs])
        self._raw = {}


# --------------------------------------------------------------------------- GGPK container
TAG_FILE, TAG_PDIR, TAG_FREE, TAG_GGPK = b"FILE", b"PDIR", b"FREE", b"GGPK"


class Ggpk:
    def __init__(self, path: Path, writable: bool):
        self.f = open(path, "r+b" if writable else "rb")
        length, tag, self.version, self.root_off, self.first_free = struct.unpack("<I4sIqq", self.f.read(28))
        if tag != TAG_GGPK:
            raise ValueError("Không phải file GGPK")
        self.cw = 4 if self.version == 4 else 2  # char width of names
        self.enc = "utf-32-le" if self.version == 4 else "utf-16-le"

    def _read(self, off: int, n: int) -> bytes:
        self.f.seek(off)
        return self.f.read(n)

    def read_dir(self, off: int) -> dict:
        length, tag, name_len, count = struct.unpack("<I4sii", self._read(off, 16))
        assert tag == TAG_PDIR, f"PDIR expected at {off}"
        name = self._read(off + 48, (name_len - 1) * self.cw).decode(self.enc)
        ent_off = off + length - 12 * count
        raw = self._read(ent_off, 12 * count)
        entries = [struct.unpack_from("<Iq", raw, i * 12) for i in range(count)]
        return dict(off=off, length=length, name=name, entries=entries, ent_off=ent_off)

    def node_info(self, off: int) -> tuple[bytes, str]:
        length, tag, name_len = struct.unpack("<I4si", self._read(off, 12))
        name_at = off + (48 if tag == TAG_PDIR else 44)
        return tag, self._read(name_at, (name_len - 1) * self.cw).decode(self.enc)

    def node_hash(self, off: int) -> bytes:
        tag = self._read(off + 4, 4)
        return self._read(off + (16 if tag == TAG_PDIR else 12), 32)

    def find(self, path: str) -> list[tuple[dict, int]]:
        """Return chain [(dir, entry_index), ...] from root to the node at `path`."""
        chain, d = [], self.read_dir(self.root_off)
        parts = path.split("/")
        for depth, part in enumerate(parts):
            for i, (_h, off) in enumerate(d["entries"]):
                tag, name = self.node_info(off)
                if name.lower() == part.lower():
                    chain.append((d, i))
                    if depth < len(parts) - 1:
                        if tag != TAG_PDIR:
                            raise FileNotFoundError(path)
                        d = self.read_dir(off)
                    break
            else:
                raise FileNotFoundError(f"Không tìm thấy trong GGPK: {path}")
        return chain

    def read_file(self, path: str) -> bytes:
        d, i = self.find(path)[-1]
        off = d["entries"][i][1]
        length, tag, name_len = struct.unpack("<I4si", self._read(off, 12))
        data_off = off + 44 + name_len * self.cw
        return self._read(data_off, off + length - data_off)

    def exists(self, path: str) -> bool:
        try:
            self.find(path)
            return True
        except FileNotFoundError:
            return False

    def write_file(self, path: str, content: bytes, keep_hash: bool = False) -> list[tuple[dict, int]]:
        """Replace an existing file. keep_hash: store the old sha256 instead of the new one (for _.index.bin)."""
        chain = self.find(path)
        d, i = chain[-1]
        old_off = d["entries"][i][1]
        old_len, tag, name_len = struct.unpack("<I4si", self._read(old_off, 12))
        digest = self._read(old_off + 12, 32) if keep_hash else hashlib.sha256(content).digest()
        name_raw = self._read(old_off + 44, name_len * self.cw)  # includes terminator
        rec_len = 44 + len(name_raw) + len(content)
        rec = struct.pack("<I4si", rec_len, TAG_FILE, name_len) + digest + name_raw
        # 1) write the new record into a free slot (best fit) or at the end of the file
        new_off = self._alloc(rec_len)
        self.f.seek(new_off)
        self.f.write(rec)
        self.f.write(content)
        self.f.flush()
        # 2) point the parent entry to it
        self.f.seek(d["ent_off"] + 12 * i + 4)
        self.f.write(struct.pack("<q", new_off))
        self.f.flush()
        # 3) turn the old record into a FreeRecord at the head of the free list
        self.f.seek(old_off)
        self.f.write(struct.pack("<I4sq", old_len, TAG_FREE, self.first_free))
        self.first_free = old_off
        self.f.seek(20)
        self.f.write(struct.pack("<q", old_off))
        self.f.flush()
        return chain

    def _alloc(self, need: int) -> int:
        """Take a FreeRecord of exactly `need` bytes or >= need+16 (rest stays free); else EOF."""
        best = None  # (len, prev_ptr_pos, off, next)
        prev_ptr, off, seen = 20, self.first_free, 0
        while off and seen < 1_000_000:
            length, tag, nxt = struct.unpack("<I4sq", self._read(off, 16))
            if tag != TAG_FREE:
                break  # broken list: don't touch it
            if (length == need or length >= need + 16) and (best is None or length < best[0]):
                best = (length, prev_ptr, off, nxt)
            prev_ptr, off, seen = off + 8, nxt, seen + 1
        if best is None:
            self.f.seek(0, os.SEEK_END)
            return self.f.tell()
        length, prev_ptr, off, nxt = best
        if length == need:
            link = nxt
        else:  # split: remainder becomes a FreeRecord in the same list position
            link = off + need
            self.f.seek(link)
            self.f.write(struct.pack("<I4sq", length - need, TAG_FREE, nxt))
        self.f.seek(prev_ptr)
        self.f.write(struct.pack("<q", link))
        if prev_ptr == 20:
            self.first_free = link
        self.f.flush()
        return off

    def add_file(self, dir_path: str, name: str, content: bytes) -> None:
        """Create a new file in an existing directory. The directory record is rewritten with one more entry
        (sorted by name hash) but keeps its stored hash, like PoeRedux does for Bundles2/Folders."""
        chain = self.find(dir_path)
        parent, pi = chain[-1]
        d = self.read_dir(parent["entries"][pi][1])
        # safety: our name hash must reproduce the hashes already stored in this directory
        for h, off in d["entries"][:50]:
            if name_hash(self.node_info(off)[1]) != h:
                raise RuntimeError("Hash tên trong GGPK không khớp thuật toán – dừng để tránh hỏng file game.")
        nh = name_hash(name)
        if any(h == nh for h, _o in d["entries"]):
            raise RuntimeError(f"{dir_path}/{name} đã tồn tại")
        name_raw = name.encode(self.enc) + b"\0" * self.cw
        rec_len = 44 + len(name_raw) + len(content)
        file_off = self._alloc(rec_len)
        self.f.seek(file_off)
        self.f.write(struct.pack("<I4si", rec_len, TAG_FILE, len(name) + 1) + hashlib.sha256(content).digest() + name_raw)
        self.f.write(content)
        self.f.flush()
        # rewrite the directory record with the new entry
        old_off, old_len = d["off"], d["length"]
        head = self._read(old_off, d["ent_off"] - old_off)              # length,tag,name_len,count,hash,name
        entries = sorted(d["entries"] + [(nh, file_off)], key=lambda e: e[0])
        new_len = len(head) + 12 * len(entries)
        rec = struct.pack("<I4sii", new_len, TAG_PDIR, struct.unpack_from("<i", head, 8)[0], len(entries)) + head[16:] \
            + b"".join(struct.pack("<Iq", h, o) for h, o in entries)
        new_off = self._alloc(new_len)
        self.f.seek(new_off)
        self.f.write(rec)
        self.f.flush()
        self.f.seek(parent["ent_off"] + 12 * pi + 4)
        self.f.write(struct.pack("<q", new_off))
        self.f.flush()
        self.f.seek(old_off)
        self.f.write(struct.pack("<I4sq", old_len, TAG_FREE, self.first_free))
        self.first_free = old_off
        self.f.seek(20)
        self.f.write(struct.pack("<q", old_off))
        self.f.flush()

    def renew_hashes(self, paths: list[str]) -> None:
        """Recompute directory hashes bottom-up, but keep Root and its direct children unchanged
        (same rule as LibGGPK3, otherwise the launcher re-downloads everything)."""
        dirs: dict[int, int] = {}  # dir offset -> depth
        for p in paths:
            for depth, (d, _i) in enumerate(self.find(p)):
                dirs[d["off"]] = depth
        for off, depth in sorted(dirs.items(), key=lambda x: -x[1]):
            if depth < 2:
                continue
            d = self.read_dir(off)
            h = hashlib.sha256(b"".join(self.node_hash(o) for _h, o in d["entries"])).digest()
            self.f.seek(off + 16)
            self.f.write(h)
        self.f.flush()

    def close(self):
        self.f.close()


# --------------------------------------------------------------------------- storage backends
def name_hash(name: str) -> int:
    """GGPK directory entry hash: MurmurHash2 (seed 0) of the lowercase UTF-16 name (LibGGPK3 TreeNode.GetNameHash)."""
    data = name.lower().encode("utf-16-le")
    m, M = 0x5BD1E995, 0xFFFFFFFF
    h = len(data) & M
    n4 = len(data) // 4
    for (k,) in struct.iter_unpack("<I", data[:n4 * 4]):
        k = (k * m) & M
        h = ((h * m) & M) ^ (((k ^ (k >> 24)) * m) & M)
    rem = data[n4 * 4:]
    if rem:
        h = ((h ^ int.from_bytes(rem, "little")) * m) & M
    h = ((h ^ (h >> 13)) * m) & M
    return h ^ (h >> 15)


class GgpkStore:
    """No directory hash is recomputed (PoeRedux 1.2.3): Bundles2/Folders and _.index.bin keep their stored hashes,
    so Root/Bundles2 hashes stay valid and the launcher does not re-verify and undo the patch."""

    def __init__(self, path: Path, writable: bool):
        self.g = Ggpk(path, writable)

    def read(self, rel: str) -> bytes:
        return self.g.read_file("Bundles2/" + rel)

    def write(self, rel: str, data: bytes, keep_hash: bool = False) -> None:
        full = "Bundles2/" + rel
        if self.g.exists(full):
            self.g.write_file(full, data, keep_hash=keep_hash)
        else:
            d, _, name = full.rpartition("/")
            self.g.add_file(d, name, data)

    def finish(self) -> None:
        self.g.close()


class DirStore:
    def __init__(self, bundles2: Path):
        self.root = bundles2

    def read(self, rel: str) -> bytes:
        return (self.root / rel).read_bytes()

    def write(self, rel: str, data: bytes, keep_hash: bool = False) -> None:
        p = self.root / rel
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, p)

    def finish(self) -> None:
        pass



# ----------------------------------------------------------------------------- index
def parse_index(raw: bytes):
    """Returns bundles [(name, size_field_pos, size)], files {hash: (rec_pos, bundle, offset, size)},
    dirs {hash: (offset, size)}, path-data bundle bytes."""
    pos = 0
    (nb,) = struct.unpack_from("<i", raw, pos); pos += 4
    bundles = []
    for _ in range(nb):
        (n,) = struct.unpack_from("<i", raw, pos); pos += 4
        name = raw[pos:pos + n].decode("utf-8"); pos += n
        bundles.append((name, pos, struct.unpack_from("<i", raw, pos)[0])); pos += 4
    (nf,) = struct.unpack_from("<i", raw, pos); pos += 4
    files = {}
    for i, (h, bi, off, size) in enumerate(struct.iter_unpack("<Qiii", memoryview(raw)[pos:pos + 20 * nf])):
        files[h] = (pos + 20 * i, bi, off, size)
    pos += 20 * nf
    (nd,) = struct.unpack_from("<i", raw, pos); pos += 4
    dirs = {h: (off, size) for h, off, size, _rec in struct.iter_unpack("<Qiii", memoryview(raw)[pos:pos + 20 * nd])}
    pos += 20 * nd
    return bundles, files, dirs, raw[pos:]


def decode_paths(data: bytes) -> list[str]:
    """Path representation used by the index (same algorithm as LibBundle3)."""
    out, temp, base, pos, n = [], [], False, 0, len(data)
    while pos + 4 <= n:
        (idx,) = struct.unpack_from("<i", data, pos); pos += 4
        if idx == 0:
            base = not base
            if base:
                temp = []
            continue
        end = data.index(b"\0", pos)
        s = data[pos:end].decode("utf-8", "replace"); pos = end + 1
        idx -= 1
        if idx < len(temp):
            s = temp[idx] + s
        (temp if base else out).append(s)
    return out


def list_dir_files(dirs: dict, path_bundle: bytes, directory: str, suffix: str | tuple[str, ...],
                   recursive: bool = False) -> list[str]:
    data = Bundle(path_bundle).read_all()
    rec = dirs.get(murmur64a(directory.lower().encode()))
    prefix = directory.lower().rstrip("/") + "/"
    if rec and not recursive:
        off, size = rec
        hits = [p for p in decode_paths(data[off:off + size]) if p.lower().startswith(prefix) and p.lower().endswith(suffix)]
        if hits:
            return hits
    # fallback: walk every directory record
    hits = []
    for off, size in dirs.values():
        hits += [p for p in decode_paths(data[off:off + size]) if p.lower().startswith(prefix) and p.lower().endswith(suffix)]
    return sorted(set(hits))


# ----------------------------------------------------------------------------- backup manifest
class Backup:
    """Original of every file we change + sha256 of what we wrote (to detect game updates)."""

    def __init__(self, game_path: Path):
        self.dir = BACKUP_ROOT / hashlib.sha1(str(game_path).encode()).hexdigest()[:12]
        self.file = self.dir / "manifest.json"
        self.data = json.loads(self.file.read_text()) if self.file.exists() else {"game": str(game_path), "files": {}}

    def _orig(self, path: str) -> Path:
        return self.dir / "files" / path

    def source_for(self, path: str, current: bytes) -> bytes:
        """Original if `current` is our earlier output, else `current` (never patched / game updated)."""
        e = self.data["files"].get(path)
        if e and hashlib.sha256(current).hexdigest() == e["written"] and self._orig(path).exists():
            return self._orig(path).read_bytes()
        return current

    def original_if_ours(self, path: str, current: bytes) -> bytes | None:
        e = self.data["files"].get(path)
        if e and hashlib.sha256(current).hexdigest() == e["written"] and self._orig(path).exists():
            return self._orig(path).read_bytes()
        return None

    def record(self, path: str, original: bytes, written: bytes, orig_loc: list | None = None) -> None:
        p = self._orig(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(original)
        e = {"written": hashlib.sha256(written).hexdigest()}
        if orig_loc:
            e["orig"] = orig_loc        # [bundle name, offset, size] of the untouched original in the game's bundle
        self.data["files"][path] = e

    def forget(self, path: str) -> None:
        self.data["files"].pop(path, None)
        try:
            self._orig(path).unlink()
        except FileNotFoundError:
            pass

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps(self.data, indent=1))

    def patched(self) -> list[str]:
        return sorted(self.data["files"])


# ----------------------------------------------------------------------------- main entry
def game_running() -> bool:
    for p in Path("/proc").glob("[0-9]*/comm"):
        try:
            if p.read_text().strip().lower().startswith("pathofexile"):
                return True
        except OSError:
            pass
    return False


def open_store(path: Path, writable: bool):
    if path.suffix.lower() == ".ggpk":
        return GgpkStore(path, writable)
    if path.name.lower() == "_.index.bin":
        return DirStore(path.parent)
    raise ValueError("Cần đường dẫn tới Content.ggpk (bản standalone) hoặc Bundles2/_.index.bin (Steam/Epic)")


OUR_PREFIX = "Folders/Poe2Tools_"     # our bundle: Bundles2/Folders/Poe2Tools_0|1.bundle.bin


def build_index(raw: bytes, bundles: list, names: list[str], sizes: list[int], records: dict[int, tuple[int, int, int]]) -> bytes:
    """New index bytes: bundle list `names`/`sizes`, file records at old positions `records` {rec_pos: (bundle, off, size)}."""
    end_old = bundles[-1][1] + 4 if bundles else 4
    head = bytearray(struct.pack("<i", len(names)))
    for n, sz in zip(names, sizes):
        e = n.encode("utf-8")
        head += struct.pack("<i", len(e)) + e + struct.pack("<i", sz)
    body = bytearray(raw[end_old:])
    for pos, (bi, off, size) in records.items():
        struct.pack_into("<iii", body, pos - end_old + 8, bi, off, size)
    return bytes(head) + bytes(body)


def run(game_path: str, *, minimap: bool, reveal: float, colormods: bool, mod_choices: dict[str, str | None],
        group_colors: dict[str, str], atlasfog: bool, delirium: bool = False, dry_run: bool = False,
        restore_all: bool = False, log: Callable[[str], None] = print) -> dict:
    """Bring the game files to the wanted state. Each patched file is computed from its original (which stays
    untouched in the game's bundle) and stored in our own bundle; a patch turned off points the file back."""
    if ooz is None:
        raise RuntimeError("Thiếu thư viện pyooz: chạy  pipx inject poe2-tools pyooz  rồi bật lại app")
    path = Path(game_path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"Không thấy file: {path}")
    if game_running() and not dry_run:
        raise RuntimeError("Game đang chạy – tắt game trước khi patch.")

    backup = Backup(path.resolve())
    store = open_store(path, writable=not dry_run)
    summary = {"changed": [], "unchanged": 0, "mod_blocks": 0, "dry_run": dry_run, "missed": []}
    names = {VIS_FILE: "Minimap (lộ bản đồ)", BLEND_FILE: "Minimap (màu nền/viền)", FOG_FILE: "Atlas Fog",
             STATDESC_DIR: "Color Mods", DELIRIUM_DIR: "Delirium"}

    def miss(p: str, why: str) -> None:
        """Patch đang bật nhưng không áp được (game đổi file sau update) – báo rõ thay vì im lặng bỏ qua."""
        summary["missed"].append({"file": p, "patch": names.get(p, p), "why": why})
        log(f"  ⚠ {names.get(p, p)}: {why} – PoeRedux/tool có thể cần cập nhật cho bản game mới")
    try:
        log("Đọc _.index.bin …")
        index_bundle = Bundle(store.read("_.index.bin"))
        raw = index_bundle.read_all()
        bundles, files, dirs, path_bundle = parse_index(raw)
        if murmur64a(b"") not in dirs:
            raise RuntimeError("Phiên bản index không hỗ trợ.")
        bnames = [b[0] for b in bundles]
        bsizes = [b[2] for b in bundles]
        ours = {i for i, n in enumerate(bnames) if n.startswith(OUR_PREFIX)}
        cache: dict[int, Bundle] = {}

        def read_at(bi: int, off: int, size: int) -> bytes:
            if bi not in cache:
                if len(cache) > 8:
                    cache.clear()
                cache[bi] = Bundle(store.read(bnames[bi] + ".bundle.bin"))
            return cache[bi].read(off, size)

        # wanted transform per path (None = back to original)
        wanted: dict[str, Callable[[bytes], bytes | None] | None] = {}
        wanted[VIS_FILE] = None if (restore_all or not minimap) else make_visibility(reveal)
        wanted[BLEND_FILE] = None if (restore_all or not minimap) else make_blending()
        wanted[FOG_FILE] = None if (restore_all or not atlasfog) else patch_fog
        counter: dict = {}
        if colormods and not restore_all:
            log("Tìm file stat description (.csd) …")
            colors = {k: (_markup(group_colors.get(g, GROUP_COLORS.get(g, "#ffffff"))) if g else None)
                      for k, g in mod_choices.items()}
            tf = make_csd_transform(colors, counter)
            csd = list_dir_files(dirs, path_bundle, STATDESC_DIR, ".csd")
            log(f"  {len(csd)} file .csd trong {STATDESC_DIR}")
            for p in csd:
                wanted[p] = tf
        if delirium and not restore_all:
            log("Tìm file hiệu ứng Delirium (.ao/.aoc) …")
            dl = list_dir_files(dirs, path_bundle, DELIRIUM_DIR, (".ao", ".aoc"), recursive=True)
            log(f"  {len(dl)} file trong {DELIRIUM_DIR}")
            if not dl:
                miss(DELIRIUM_DIR, f"không còn thư mục {DELIRIUM_DIR} trong game")
            dtf = make_delirium_transform(counter)
            for p in dl:
                wanted[p] = dtf
            if files.get(murmur64a(DELIRIUM_GUIDING.encode())):
                wanted[DELIRIUM_GUIDING] = make_delirium_transform(counter, fmt_only=True)
        for p in backup.patched():          # anything we patched before and is now off -> original
            wanted.setdefault(p, None)
        by_hash = {murmur64a(p.lower().encode()): p for p in wanted}
        stray = [h for h, r in files.items() if r[1] in ours and h not in by_hash]
        if stray:                           # in our bundle but unknown to the manifest: keep as is
            log(f"  ! {len(stray)} file trong bundle của tool không có trong backup – giữ nguyên")

        in_ours: dict[int, tuple[bytes, list | None]] = {}   # rec_pos -> (content, original location for manifest)
        to_orig: dict[int, tuple[int, int, int]] = {}         # rec_pos -> original location
        for h in stray:
            r = files[h]
            in_ours[r[0]] = (read_at(r[1], r[2], r[3]), None)
        changed_any = False
        manifest_new: dict[str, tuple[bytes, list, bytes] | None] = {}  # path -> (original, orig loc, written) | None
        for p, tf in wanted.items():
            rec = files.get(murmur64a(p.lower().encode()))
            if rec is None:
                if tf is not None:
                    miss(p, f"không còn file {p} trong game")
                else:
                    log(f"  ! không có trong index: {p}")
                continue
            rec_pos, bi, off, size = rec
            current = read_at(bi, off, size)
            if bi in ours:
                o = backup.data["files"].get(p, {}).get("orig")
                if not o or o[0] not in bnames:
                    log(f"  ! {p}: không biết vị trí bản gốc – giữ nguyên trong bundle của tool")
                    in_ours[rec_pos] = (current, None)
                    continue
                oloc = (bnames.index(o[0]), o[1], o[2])
            else:
                oloc = (bi, off, size)
            orig = current if oloc == (bi, off, size) else read_at(*oloc)
            # file patched by the old (pre-16/12) method: content in the game bundle is ours, real original in backup
            legacy = backup.original_if_ours(p, orig) if bi not in ours else None
            source = legacy if legacy is not None else orig
            new = tf(source) if tf is not None else None
            if tf is not None and new is None and p in names:
                miss(p, "không tìm thấy đoạn cần sửa trong file")
            final = new if new is not None else source
            if final != orig:
                in_ours[rec_pos] = (final, [bnames[oloc[0]], oloc[1], oloc[2]])
                manifest_new[p] = (source, [bnames[oloc[0]], oloc[1], oloc[2]], final)
            else:
                to_orig[rec_pos] = oloc
                manifest_new[p] = None
            moved = (final != orig) != (bi in ours) or final != current
            if moved:
                changed_any = True
                summary["changed"].append(p)
                what = "khôi phục bản gốc" if final == orig else "patch"
                log(f"  {p}: {what} ({len(orig)} → {len(final)} bytes)")
            else:
                summary["unchanged"] += 1

        summary["mod_blocks"] = counter.get("blocks", 0)
        if colormods and not restore_all:
            on = sum(1 for g in mod_choices.values() if g)
            log(f"Dòng mod được tô màu tìm thấy trong game: {summary['mod_blocks']} (đang bật {on} loại; "
                "một stat có thể xuất hiện ở nhiều file, stat game không còn dùng sẽ không thấy)")
            if on and not summary["mod_blocks"]:
                miss(STATDESC_DIR, "không tô được dòng mod nào (danh sách stat có thể đã đổi)")
        if delirium and not restore_all:
            summary["delirium"] = counter.get("delirium", 0)
            log(f"Delirium: {summary['delirium']} object sương mù/tro được thay bằng object rỗng")
            if not summary["delirium"]:
                miss(DELIRIUM_DIR, "không có object Delirium nào khớp (cấu trúc file có thể đã đổi)")
        if summary["missed"]:
            log(f"⚠ {len(summary['missed'])} patch không khớp với file game hiện tại. Các patch khác vẫn "
                + ("được áp dụng." if not dry_run else "áp dụng được."))
        if not changed_any:
            log("Không có gì cần thay đổi.")
            return summary
        if dry_run:
            log(f"Dry run: sẽ đổi {len(summary['changed'])} file, không ghi gì.")
            return summary

        # our bundle: alternate between _0 and _1 so the live one is never overwritten before the index switches
        slot = max(ours) if ours else None
        old_name = bnames[slot] if slot is not None else ""
        new_name = OUR_PREFIX + ("1" if old_name.endswith("_0") else "0")
        records = dict((pos, loc) for pos, loc in to_orig.items())
        names2, sizes2 = list(bnames), list(bsizes)
        bundle_bytes = None
        if in_ours:
            if slot is None:
                slot = len(names2)
                names2.append(new_name)
                sizes2.append(0)
            names2[slot] = new_name
            buf, pos = bytearray(), 0
            for rp, (data, _o) in in_ours.items():
                records[rp] = (slot, pos, len(data))
                buf += data
                pos += len(data)
            sizes2[slot] = len(buf)
            bundle_bytes = Bundle.from_raw(bytes(buf), index_bundle).serialize()
        elif slot is not None and slot == len(names2) - 1:
            names2.pop()                    # nothing patched any more: drop our bundle from the index
            sizes2.pop()
        new_raw = build_index(raw, bundles, names2, sizes2, records)
        if len(new_raw) == len(raw):
            index_bundle.replace_raw(raw, new_raw)
        else:
            index_bundle = Bundle.from_raw(new_raw, index_bundle)
        if bundle_bytes is not None:        # our bundle first, index last
            log(f"Ghi {new_name}.bundle.bin ({len(bundle_bytes) / 1e6:.2f} MB, {len(in_ours)} file)")
            store.write(new_name + ".bundle.bin", bundle_bytes)
        log("Ghi _.index.bin (giữ hash cũ)")
        store.write("_.index.bin", index_bundle.serialize(), keep_hash=True)
        for p, v in manifest_new.items():
            if v is None:
                backup.forget(p)
            else:
                backup.record(p, v[0], v[2], v[1])
        backup.save()
        log(f"Xong. Bundle gốc của game không bị sửa; backup bản gốc ở {backup.dir}")
        return summary
    finally:
        store.finish()


def status(game_path: str) -> dict:
    if not game_path:
        return {"patched": [], "backup_dir": None}
    b = Backup(Path(game_path).expanduser().resolve())
    return {"patched": b.patched(), "backup_dir": str(b.dir)}
