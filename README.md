# PoE2 tools (local)

Công cụ tự chạy trên máy cho **Path of Exile 2**, tách từ app PoE1 (poe-wealth). Giữ những gì PoE2 dùng được; phần theo dõi tài sản (snapshot rương) chờ GGG mở API rương cho PoE2.

- Server chỉ nghe `127.0.0.1:8788` (khác port app PoE1 nên chạy song song được), có chặn DNS-rebinding/CSRF.
- Không cần POESESSID: giá lấy từ poe.ninja (công khai), map/trade đọc từ file log của game.
- Dữ liệu ở `~/.config/poe2-tools/` (không nằm trong repo).

## Cài và chạy (CachyOS / fish)

```fish
pipx install -e ~/Downloads/poe2-tools
poe2-tools
# mở http://127.0.0.1:8788
```

- Sửa file Python: `pkill -f poe2-tools; poe2-tools`. Chỉ sửa `static/index.html`: Ctrl+Shift+R.
- Đổi dependency: `pipx install -e --force ~/Downloads/poe2-tools`.
- Đổi port: `env POE2_TOOLS_PORT=8790 poe2-tools`. Log chi tiết: `env POE2_TOOLS_DEBUG=1 poe2-tools`.

## Cài và chạy (Windows 10/11)

Mở **PowerShell** (không cần quyền Admin) và chạy từng khối:

```powershell
# 1. Python + Git (bỏ qua nếu đã có; Python cần >= 3.11)
winget install -e --id Python.Python.3.13
winget install -e --id Git.Git
# → đóng PowerShell, mở lại

# 2. pipx
py -m pip install --user pipx
py -m pipx ensurepath
# → đóng PowerShell, mở lại

# 3. Tải và cài poe2-tools
cd $HOME
git clone https://github.com/ductq0395/poe2-tools.git
pipx install -e .\poe2-tools

# 4. Chạy
poe2-tools
# mở http://127.0.0.1:8788
```

- Để cửa sổ PowerShell mở trong lúc dùng; tắt app bằng **Ctrl+C** hoặc đóng cửa sổ.
- **Cập nhật**: `cd $HOME\poe2-tools; git pull`, rồi tắt và chạy lại `poe2-tools`. Nếu `pyproject.toml` đổi dependency: `pipx install -e --force .`
- **Gỡ**: `pipx uninstall poe2-tools` (dữ liệu trong `%USERPROFILE%\.config\poe2-tools` vẫn giữ).
- **Đổi port**: `$env:POE2_TOOLS_PORT=8790; poe2-tools`
- **Tự chạy khi bật máy** (tuỳ chọn): Win+R → `shell:startup` → chuột phải *New → Shortcut* → nhập `%USERPROFILE%\.local\bin\poe2-tools.exe`.
- Dữ liệu nằm ở `%USERPROFILE%\.config\poe2-tools` (thay cho `~/.config/...` trên Linux).
- Lỗi `'poe2-tools' is not recognized`: chưa mở lại PowerShell sau `pipx ensurepath`, hoặc chạy `py -m pipx ensurepath` lần nữa.
- Repo đang để riêng tư: người khác cần được thêm làm collaborator (hoặc mở public) mới `git clone` được.
- `Client.txt` và `My Games\Path of Exile 2` được tự tìm ở `C:\Program Files (x86)\Grinding Gear Games\Path of Exile 2\…`, `C:\Program Files (x86)\Steam\steamapps\common\Path of Exile 2\…` và `%USERPROFILE%\Documents\My Games\Path of Exile 2`. Cài ở chỗ khác thì nhập trong **Cài đặt**.
- **Patch game**: đường dẫn kiểu `C:\Program Files (x86)\Grinding Gear Games\Path of Exile 2\Content.ggpk`; `pyooz` có sẵn bản cho Windows.

Lần đầu: không cần chọn league – "Tự chuyển sang league thử thách mới nhất" bật sẵn, app hỏi poe.ninja mỗi 10–60 phút và tự đổi khi có league mới (vd `Conquerors of Wraeclast` từ 1.0). Muốn cố định league: tab **Cài đặt** → "Lấy list" → chọn league (tự tắt "Tự chuyển") → Lưu. League đã kết thúc hiện "⚠ league đã kết thúc" cạnh tên league ở thanh trên.

## Thanh trên cùng

- League, giá 1 Divine theo Exalted và Chaos.
- Link poe.ninja PoE2.
- **Loot filter ↗**: mở FilterBlade (PoE2); dòng dưới là tuổi filter đang dùng (file mới nhất trong `My Games/Path of Exile 2/OnlineFilters` hoặc `*.filter`, tự tìm trong prefix Proton), đỏ khi cũ hơn N ngày.

## Các tab

### Giá
- Mọi món trên Currency Exchange mà poe.ninja có cho PoE2: Currency, Fragments, Essences, Runes, Soul Cores, Expedition, Delirium, Abyss, Breach, Idols, Ritual, Uncut Gems, Lineage Support Gems, Omens.
- Giá theo div / exalted / chaos (hoặc tự động: ≥ 0.1 div hiện div, nhỏ hơn hiện exalted), % thay đổi 7 ngày + biểu đồ nhỏ, khối lượng/ngày (div). Lọc loại, tên, khối lượng; sắp xếp theo cột.
- Unique (vũ khí, giáp, trang sức, flask, charm, jewel, relic, tablet): cột cuối là số listing thay cho khối lượng, nên lọc KL/ngày > 0 sẽ ẩn unique.

### Flip
- So giá mỗi món qua cặp **chaos** và cặp **divine** trên Currency Exchange; gợi ý 2 lệnh tỉ lệ số nguyên và lời ước tính theo vốn. Khối lượng tính bằng div/ngày. Không quét lại trong 25 phút. Không tự đặt lệnh.
- **Tự quét** (ô "Tự quét [30] phút", 0 = tắt): dữ liệu cũ hơn N phút thì hỏi poe.ninja (ETag); có dữ liệu mới thì quét, chưa có thì 5 phút sau hỏi lại, cũ quá 60 phút thì quét luôn. Các lần dữ liệu đổi ghi trong `flip_auto.json`.

### Đồ rớt (chỉ Linux + Wayland)
Bấm phím tắt trong game: chụp màn hình 1 lần → OCR tên đồ → vẽ giá cạnh từng món. Không đọc bộ nhớ game, không gửi phím/chuột.

```fish
sudo pacman -S --needed grim gtk3 gtk-layer-shell python-gobject python-cairo noto-fonts
pipx install --force -e ~/Downloads/poe2-tools"[overlay]"
pkill -f poe2-tools; poe2-tools
```

- COSMIC Settings → Keyboard → Custom shortcuts: thêm phím với lệnh `~/.local/bin/poe2-scan` (ghi đường dẫn đầy đủ, tab Đồ rớt có nút Copy). Server chưa chạy thì lệnh này tự bật nền.
- Chỉnh thời gian hiện, giá tối thiểu, mức tô đỏ, cỡ chữ, độ nét OCR trong tab **Đồ rớt**.
- **Hòm đồ và tab rương Currency, Expedition, Ritual, Essence, Fragment, Breach, Socketables, Delirium, Abyss**: đang mở thì cùng phím đó hiện giá từng ô (đã nhân số lượng) và tổng. Nhận món bằng icon (tải ~10 MB lần đầu, lưu ở `~/.config/poe2-tools/icons/`), số lượng bằng OCR; Greater/Perfect phân biệt theo dấu II/III.
  - Unique trong hòm đồ và Favours lấy giá bản thường (Runeforged/Runemastered icon y hệt, đắt hơn), không xét roll. Không có giá: đồ rare, waystone, tablet, uncut gem (icon không cho biết level). Món chưa phân biệt được (Thaumaturgic Flux các level, vài essence gần cùng màu) hiện `?` và không cộng vào tổng.
  - **Cửa sổ Favours (Ritual trong map)**: giá từng omen/unique và món đắt nhất. Tìm cửa sổ bằng chữ "Favours" nên cần game tiếng Anh.
  - Rê chuột lên ô nào thì tooltip che ô đó. Các tab khác (tab thường, quad…) chưa hỗ trợ: chỉ hiện giá hòm đồ.
  - Đổi độ phân giải hoặc nhận sai vị trí ô trong tab: xoá `icons/layout.json` để dò lại.
- Unique chưa identify chỉ có tên base → `?` + khoảng giá; đồ trắng cùng base cũng hiện như vậy. Không có giá đồ rare.
- Chụp bằng `grim` (COSMIC cần ≥ 1.5), dự phòng `cosmic-screenshot`. Nhiều màn hình chưa hỗ trợ.

### Phiên farm
- Bắt đầu/Dừng phiên, gắn nhãn chiến thuật. Số map và map/giờ lấy từ Client.txt.
- Chưa có API rương nên **thu/chi tự nhập** (div) → lời/giờ, lời/map, bảng **So sánh chiến thuật** theo nhãn.

### Map & Trade
App đọc `logs/Client.txt` của PoE2 mỗi 20 giây (tự tìm, vd `/mnt/games/Path of Exile 2/logs/Client.txt`; hoặc nhập trong Cài đặt). Lần đầu chỉ đọc 150 MB cuối.
- **Map đã chạy**: mỗi map (theo seed) với thời gian trong map, tổng thời gian, số lần vào lại, số lần chết, thuộc phiên farm nào; tổng số map, TB/map, map/giờ; thống kê theo tên map.
- **Trade**: whisper mua/bán (`@From` / `@To`), món, giá, tab/ô; "đã giao dịch" đoán theo dòng `Trade accepted.`; thu/chi quy ra div theo poe.ninja.

### Patch game (port PoeRedux, MIT)
- **Minimap**: hiện toàn bộ minimap ngay từ đầu, chỉnh được độ hiện vùng chưa đi (mặc định 0.18).
- **Color Mods**: tô màu dòng mod waystone theo 5 nhóm (Dangerous, Annoying, Good, Great, Neutral), đổi được nhóm từng dòng và màu từng nhóm. Danh sách 68 dòng + nhóm mặc định lấy từ PoeRedux.
- **Atlas Fog**: bỏ sương mù che Atlas.
- **Delirium**: bỏ sương mù và tro Delirium (thay các object trong `metadata/effects/environment/league_affliction` và màn sương toàn màn hình `guidingfog.ao` bằng object rỗng, như PoeRedux). Fog vẫn tồn tại về mặt cơ chế – chỉ không vẽ ra.

Cách ghi (giống PoeRedux 1.2.3): không sửa bundle gốc của game; mọi file đã patch nằm trong bundle riêng `Bundles2/Folders/Poe2Tools_0|1.bundle.bin`, `_.index.bin` giữ hash cũ và không tính lại hash thư mục nào, nên launcher không "sửa" mất patch khi mở game (cách cũ trước 16/12 bị launcher ghi đè ở bản 1.0).

Cách dùng: tắt game → nhập `Content.ggpk` (standalone, vd `/mnt/games/Path of Exile 2/Content.ggpk`) hoặc `Bundles2/_.index.bin` (Steam/Epic) → **Kiểm tra** → **Áp dụng**. Sau mỗi lần game update phải áp dụng lại – luôn bấm **Kiểm tra** trước: patch nào không còn khớp file game (game đổi shader/file) sẽ hiện "⚠ Không khớp…", tắt patch đó hoặc chờ PoeRedux cập nhật. Bản gốc backup ở `~/.config/poe2-tools/game-backup/`, nút **Khôi phục bản gốc** trả lại tất cả. Cần `pyooz` (có sẵn trong dependency). Sửa file game vi phạm ToS của GGG, có rủi ro bị ban.

### Cài đặt
- League, đường dẫn Client.txt, thư mục `My Games/Path of Exile 2`, số ngày báo filter cũ.

## Không đưa sang từ app PoE1

| Tính năng PoE1 | Lý do |
| --- | --- |
| Snapshot rương, net worth, Theo tab, Item, Dọn rương, cảnh báo giá món đang giữ | PoE2 chưa có API rương – làm khi GGG mở API |
| Timeless, Timeless finder, Mercenary, Gem, Bài div, Vorici, Fusing, Anoint, chaos recipe, regex map/bestiary | Cơ chế chỉ có ở PoE1 |
| Challenge tracker | Chưa có nguồn danh sách/guide challenge PoE2 – thêm sau |
| Lab hôm nay | PoE2 không có Labyrinth kiểu PoE1 |

## Dữ liệu (`~/.config/poe2-tools/`)

| File | Nội dung |
| --- | --- |
| `config.json` | Cài đặt (chmod 600) |
| `poe2.sqlite3` | Phiên farm, map run, trade, vị trí đọc Client.txt |
| `flip_cache.json` | Kết quả quét Flip |
| `flip_auto.json` | ETag poe.ninja gần nhất + các lần dữ liệu đổi (tự quét Flip) |
| `icons/` | Icon poe.ninja + tỉ lệ ô đã dò (`layout.json`) |
| `game-backup/` | Bản gốc file game trước khi patch |
| `poe2-tools.log` | Log |

## Giới hạn

- Nhận diện map dựa trên mã vùng bắt đầu bằng `Map` trong Client.txt; nếu PoE2 đổi cách đặt tên, cần chỉnh `is_map_area` trong `poe2tools/gamelog.py`.
- Số lần chết đếm mọi dòng "has been slain" trong map (chưa lọc theo tên nhân vật).
- Danh sách dòng mod Color Mods sinh từ file game ngày 18/11/2026; sau bản 1.0 có thể đổi – cập nhật từ PoeRedux.

Bên thứ ba: xem `THIRD_PARTY.md`.
