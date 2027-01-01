"""Config: stored only on this machine (~/.config/poe2-tools/config.json, chmod 600)."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("POE2_TOOLS_HOME", Path.home() / ".config" / "poe2-tools"))
CONFIG_FILE = CONFIG_DIR / "config.json"
DB_FILE = CONFIG_DIR / "poe2.sqlite3"

USER_AGENT = "poe2-local-tools/0.1 (personal local tool)"


@dataclass
class Config:
    league: str = ""                # poe.ninja / trade league name, e.g. "Runes of Aldur"
    league_auto: bool = True        # tự chuyển sang league thử thách mới nhất khi poe.ninja liệt kê
    # game log (map tracker / trade history) + filter age
    client_log_path: str = ""       # empty = auto-detect logs/Client.txt
    poe_docs_path: str = ""         # "My Games/Path of Exile 2" folder; empty = auto-detect
    filter_warn_days: float = 3.0
    # currency exchange flip
    flip_types: list = field(default_factory=lambda: ["Currency", "Fragments", "Essences", "Runes", "SoulCores", "Ritual"])
    flip_max_items: int = 150
    flip_min_volume: float = 5.0      # divine traded per day (poe.ninja volume)
    flip_min_spread: float = 5.0      # %
    flip_capital_div: float = 10.0
    flip_auto_minutes: int = 30       # tự quét khi dữ liệu cũ hơn N phút (0 = tắt); poe.ninja cache 30 phút
    flip_auto_max_minutes: int = 60   # ETag không đổi vẫn quét khi dữ liệu cũ hơn N phút
    # giá đồ rớt trên map (ground.py + overlay.py)
    ground_seconds: float = 6.0       # giá hiện bao lâu
    ground_min_ex: float = 1.0        # ẩn món rẻ hơn N exalted
    ground_hot_div: float = 1.0       # tô đỏ từ N divine
    ground_guess: bool = True         # chỉ có tên base (unique chưa identify) → "?" + khoảng giá
    ground_panels: bool = True        # đang mở hòm đồ / tab rương thì hiện giá từng ô (panels.py)
    ground_keep_scans: bool = True    # lưu 3 lần quét gần nhất ở last-scans/ để tìm lỗi (ảnh cả màn hình, chỉ trên máy)
    ground_scale: float = 0.75        # thu nhỏ ảnh trước OCR: nhỏ hơn = nhanh hơn, dễ sót hơn
    ground_font: int = 18
    # chỉ hướng trên Atlas (atlas.py): {loại: {"on": bool, "max": số mũi tên}}; thiếu loại = mặc định của atlas.KINDS
    atlas_kinds: dict = field(default_factory=dict)
    # craft trên ô đồ tab Currency / Fragment-Tablet (craft.py) – chỉ chạy khi bấm phím / nút
    craft_mode: str = "semi"          # semi: bạn tự đập, trúng mod thì chặn click · auto: tool tự đập theo kịch bản
    craft_target: str = ""            # mod mong muốn, mỗi dòng 1 mod, vd "IncreasedLife >= 100"
    craft_need: int = 1               # trúng khi khớp ít nhất bấy nhiêu dòng
    craft_script: str = ""            # kịch bản chế độ auto (use / stop / goto … if …)
    craft_delay: float = 0.25         # giây chờ giữa các click (auto)
    craft_max: int = 50               # auto: đập tối đa bấy nhiêu lần rồi dừng
    atlas_seconds: float = 120.0      # bấm phím 1 lần thì chỉ đường bao lâu (bấm lần nữa để tắt sớm)
    atlas_interval: float = 0.25      # giây giữa 2 lần đọc đầy đủ (node, đường nối, chọn mục tiêu)
    atlas_fps: float = 60.0           # khung/giây giữa các lần đó: chỉ đọc lại toạ độ node đang vẽ → kéo Atlas mượt
    atlas_scale: float = 1.0          # chỉnh phép chiếu node → màn hình nếu vòng tròn lệch
    atlas_offset_x: float = 0.0
    atlas_offset_y: float = 0.0
    atlas_debug: bool = True          # lưu atlas-debug.jpg (ảnh màn hình + node tính ra) mỗi lần bấm, chỉ trên máy
    # radar trên map lớn (radar.py, đọc bộ nhớ game) – mặc định tắt hết
    radar_on: bool = False
    radar_hz: float = 15.0
    radar_show: dict = field(default_factory=dict)    # {loại: bool}; thiếu = tắt
    radar_threats: str = ""           # mod quái nguy hiểm: "Aura+Cold, Proximity" (phẩy = hoặc, + = có hết)
    # giá đồ rớt từ bộ nhớ game (loot.py) – mặc định tắt
    loot_on: bool = False
    loot_hz: float = 8.0
    loot_min_div: float = 0.0         # ẩn món rẻ hơn N divine
    loot_uniques: bool = False        # hiện tên + giá unique chưa identify trên đất
    # Windows: phím tắt toàn cục (Linux gán phím trong desktop gọi poe2-scan / poe2-atlas / poe2-craft); "" = tắt
    win_key_scan: str = "ctrl+shift+d"
    win_key_atlas: str = "ctrl+shift+a"
    win_key_craft: str = "ctrl+shift+c"
    loot_stash: bool = False          # giá từng ô khi mở hòm đồ / tab rương (đọc bộ nhớ, thay cho quét ảnh)
    loot_rewards: bool = False        # giá phần thưởng Ritual / War Spoils / War Provisions khi mở cửa sổ thưởng
    mech_on: dict = field(default_factory=dict)      # league mechanic (mechanics.py): {tên: bool}; thiếu = tắt
    mech_trial_profile: str = "balanced"              # Sekhemas: balanced | honour | rewards | nohit
    mech_exp_warn: list | None = None                 # Expedition: khoá remnant phải tránh; None = mặc định (No Leech, Cull)
    # game file patch (PoeRedux port)
    patch_game_path: str = ""       # Content.ggpk or Bundles2/_.index.bin
    patch_minimap: bool = True
    patch_colormods: bool = True
    patch_atlasfog: bool = True
    patch_delirium: bool = True      # bỏ sương mù / tro Delirium
    minimap_reveal: float = 0.18
    mod_choices: dict = field(default_factory=dict)     # stat id -> group, "" = off; missing = default
    group_colors: dict = field(default_factory=dict)    # group -> "#rrggbb"; missing = default

    def public(self) -> dict:
        return asdict(self)


def load() -> Config:
    cfg = Config()
    if CONFIG_FILE.exists():
        data = json.loads(CONFIG_FILE.read_text())
        for k, v in data.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
    return cfg


def save(cfg: Config) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(CONFIG_DIR, 0o700)
    tmp = CONFIG_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(asdict(cfg), f, indent=2)
    os.replace(tmp, CONFIG_FILE)
