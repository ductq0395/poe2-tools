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

- Sửa file Python: `pkill -f 'bin/python.*poe2-tools'; poe2-tools`. Chỉ sửa `static/index.html`: Ctrl+Shift+R.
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

# 3. Tải và cài poe2-tools (kèm [overlay] để có giá đồ rớt, Atlas, radar, craft)
cd $HOME
git clone https://github.com/ductq0395/poe2-tools.git
pipx install -e ".\poe2-tools[overlay]"

# 4. Chạy
poe2-tools
# mở http://127.0.0.1:8788
```

- Để cửa sổ PowerShell mở trong lúc dùng; tắt app bằng **Ctrl+C** hoặc đóng cửa sổ.
- **Cập nhật**: `cd $HOME\poe2-tools; git pull`, rồi tắt và chạy lại `poe2-tools`. Nếu `pyproject.toml` đổi dependency: `pipx install -e --force ".\poe2-tools[overlay]"` (từ 02/01/2027 không cần RapidOCR nữa: `pipx runpip poe2-tools uninstall -y rapidocr-onnxruntime onnxruntime` để gỡ).
- **Gỡ**: `pipx uninstall poe2-tools` (dữ liệu trong `%USERPROFILE%\.config\poe2-tools` vẫn giữ).
- **Đổi port**: `$env:POE2_TOOLS_PORT=8790; poe2-tools`
- **Tự chạy khi bật máy** (tuỳ chọn): Win+R → `shell:startup` → chuột phải *New → Shortcut* → nhập `%USERPROFILE%\.local\bin\poe2-tools.exe`.
- Dữ liệu nằm ở `%USERPROFILE%\.config\poe2-tools` (thay cho `~/.config/...` trên Linux).
- Lỗi `'poe2-tools' is not recognized`: chưa mở lại PowerShell sau `pipx ensurepath`, hoặc chạy `py -m pipx ensurepath` lần nữa.
- Repo đang để riêng tư: người khác cần được thêm làm collaborator (hoặc mở public) mới `git clone` được.
- `Client.txt` và `My Games\Path of Exile 2` được tự tìm ở `C:\Program Files (x86)\Grinding Gear Games\Path of Exile 2\…`, `C:\Program Files (x86)\Steam\steamapps\common\Path of Exile 2\…` và `%USERPROFILE%\Documents\My Games\Path of Exile 2`. Cài ở chỗ khác thì nhập trong **Cài đặt**.
- **Patch game**: đường dẫn kiểu `C:\Program Files (x86)\Grinding Gear Games\Path of Exile 2\Content.ggpk`; `pyooz` có sẵn bản cho Windows.
- **Overlay (Đồ rớt, Atlas, Radar, Giá từ bộ nhớ, Craft)** cần extra `[overlay]` (thêm `pycairo`; `mss` chỉ để chụp ảnh kiểm tra Atlas). Đã cài bản thường thì: `pipx install -e --force ".\poe2-tools[overlay]"`.
  - Game để **Windowed Fullscreen** (hoặc Windowed): Fullscreen độc quyền che mất overlay.
  - Game chạy quyền Administrator thì poe2-tools cũng phải chạy quyền Administrator (không thì không đọc được bộ nhớ, không gửi được chuột).
  - Phím tắt có sẵn trong app (không cần gán trong hệ điều hành): **Ctrl+Shift+D** quét giá (đồ rớt, hòm đồ / tab rương, bảng ghép rune – đọc bộ nhớ), **Ctrl+Shift+A** chỉ đường Atlas,
    **Ctrl+Shift+C** craft. Đổi/tắt trong **Cài đặt**; phím bị app khác giữ thì báo đỏ ngay dưới ô.
  - Chỉ dùng màn hình chính. Chưa thử trên máy Windows thật – gặp lỗi gửi log `%USERPROFILE%\.config\poe2-tools\poe2-tools.log`.

### Một repo cho cả Linux và Windows

Cùng một nhánh `main`; phần phụ thuộc hệ điều hành gom trong `poe2tools/osdep/` và chọn theo `sys.platform` lúc chạy:

| | Linux | Windows |
|---|---|---|
| Đọc bộ nhớ game (`osdep/procmem.py`) | `/proc/<pid>/mem` | `ReadProcessMemory` |
| Overlay | `overlay.py` (GTK layer-shell) | `overlay_win.py` (cửa sổ layered) |
| Phần vẽ overlay | `overlay_draw.py` (pycairo, dùng chung) | như Linux |
| Chụp màn hình (`osdep/screen.py`) | `grim` | `mss` |
| Chuột cho craft (`osdep/mouse.py`) | `/dev/uinput` (`inputdev.py`) | `SendInput` |
| Phím tắt | gán trong desktop → `poe2-scan` / `poe2-atlas` / `poe2-craft` | `osdep/hotkeys.py` (RegisterHotKey, trong app) |

Code tính năng (Atlas, radar, giá, craft…) dùng chung; sửa một chỗ là cả hai bản cùng có. Đừng `import` thư viện chỉ-Linux (fcntl, gi…) ở đầu file dùng chung.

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

### Giá đồ rớt / hòm đồ – phím quét (Linux + Wayland hoặc Windows, đọc bộ nhớ game)
Bấm phím tắt trong game: app **đọc bộ nhớ game 1 lần** (~0,1 giây) rồi vẽ giá poe.ninja cạnh từng món – nhãn đồ rớt,
unique chưa identify (lộ tên + giá), cửa sổ phần thưởng (Ritual, War Spoils…), hòm đồ / tab rương / trang bị đang mở
(giá từng ô và tổng mỗi trang). Chỉ đọc, không gửi phím/chuột. **GGG cấm công cụ đọc bộ nhớ game – dùng là chấp nhận rủi ro.**

```fish
sudo pacman -S --needed grim gtk3 gtk-layer-shell python-gobject python-cairo noto-fonts
pipx install --force -e ~/Downloads/poe2-tools"[overlay]"
pkill -f 'bin/python.*poe2-tools'; poe2-tools
```

- COSMIC Settings → Keyboard → Custom shortcuts: thêm phím với lệnh `~/.local/bin/poe2-scan` (ghi đường dẫn đầy đủ, tab Đồ rớt có nút Copy). Server chưa chạy thì lệnh này tự bật nền.
- Chỉnh thời gian hiện, giá tối thiểu (ex), mức tô đỏ, cỡ chữ trong tab **Đồ rớt**.
- Bảng giá poe.ninja tải sẵn lúc mở app và tự làm mới mỗi 30 phút (mất mạng thì giữ giá cũ) → bấm phím là hiện ngay.
- Trong hideout / town không hiện giá đồ rớt; giá hòm đồ vẫn hiện. Nhãn chỉ có tên base → `?` + khoảng giá. Không có giá đồ rare.
- `grim` chỉ còn dùng để biết kích thước màn hình (Linux) và ảnh kiểm tra Atlas. Nhiều màn hình chưa hỗ trợ.
- Cách cũ (chụp màn hình + OCR, nhận ô hòm đồ bằng icon) đã cất ở `archive/ocr/` – không còn chạy, không cần RapidOCR nữa.

### Atlas – chỉ hướng tới mục tiêu (Linux + Wayland hoặc Windows, đọc bộ nhớ game)
Mở Atlas (World) rồi bấm phím tắt: app đọc danh sách node Atlas **từ bộ nhớ game** (chỉ đọc qua `/proc/<pid>/mem` hoặc `ReadProcessMemory` trên Windows, không ghi, không bấm hộ),
khoanh tròn mục tiêu đang trong màn hình, mũi tên ở mép chỉ tới mục tiêu ngoài màn, kèm đường đi nét đứt qua các node và số map phải chạy
(đường ngắn nhất tính từ các map đã chạy). Đọc được cả node còn sương mù, không cần soi tower. Kéo Atlas thì mũi tên chạy theo
(đọc lại mỗi 0.25 s, ~20 ms/lần); bấm phím lần nữa để tắt, tự tắt sau 120 s hoặc khi đóng Atlas.

**GGG cấm công cụ đọc bộ nhớ game – dùng là chấp nhận rủi ro bị khoá tài khoản.**

- Cần gtk-layer-shell (overlay như tab Đồ rớt) và `grim` (chỉ để biết kích thước màn hình + ảnh kiểm tra); chạy lại `pipx install --force -e ~/Downloads/poe2-tools"[overlay]"` để có lệnh `poe2-atlas`.
- poe2-tools phải chạy cùng user với game (Steam/Proton). `kernel.yama.ptrace_scope` mặc định 1 vẫn đọc được.
- COSMIC Settings → Keyboard → Custom shortcuts: thêm phím với lệnh `~/.local/bin/poe2-atlas` (tab **Atlas** có nút Copy).
- Loại mục tiêu (mỗi loại 1 công tắc + số mũi tên tối đa): Player Hideout, Precursor Tower (gồm Sinking Spire), Citadel,
  Origin (Matriarch / Patriarch Halls – rơi Origin Cradle / Spark), Crux of Nothingness, Breach Stronghold, Breach (mặc định bật);
  Castle, Boss pinnacle, Unique map, Merchant, Recruitment Outpost, Delirium, Grand Mirror, Ritual, Incursion, Expedition, Abyss, Essence, Map Boss (mặc định tắt).
  Node đã chạy không được chỉ (trừ Hideout). Corruption không làm.
- Nhận loại theo mã map (`MapPrecursorTower…`, `Conquerors_Castle_…`, `…Citadel`) và stat nội dung của node (`map_atlas_node_has_breach`…), không đoán từ ảnh.
- Tab **Atlas** trên web: **Đọc Atlas ngay** (xem danh sách không cần overlay), số node mỗi loại, mục tiêu đang chỉ + số map phải chạy + nội dung.
- Vòng tròn lệch so với icon node: mở "Chỉnh phép chiếu" (tỉ lệ, lệch ngang/dọc). Mỗi lần bấm phím app lưu `atlas-debug.jpg` (ảnh màn hình + vị trí node tính ra) để so.
- Sau bản vá game offset có thể lệch: app báo lỗi rõ ("Không nhận ra node Atlas"…) chứ không chỉ bừa. Cách dò port từ POE2Radar (MIT, xem `THIRD_PARTY.md`), offset đo lại trên bản Steam 31/12/2026 – xem đầu file `poe2tools/atlas_mem.py`.
- Test logic (không cần game): `python3 scripts/test_atlas.py`; có game đang mở Atlas thì thêm `--live`.

### Radar (Linux + Wayland hoặc Windows, đọc bộ nhớ game) – mọi mục mặc định TẮT
Port từ POE2Radar. Chỉ đọc bộ nhớ, không ghi, không bấm phím hộ (không có auto-flask). **GGG cấm công cụ đọc bộ nhớ game – dùng là chấp nhận rủi ro bị khoá tài khoản.**
- **Radar trên map lớn (Tab):** địa hình đi được, quái thường / magic / rare / unique, rương, cửa chuyển khu, POI,
  NPC, người chơi, vật đánh dấu (waypoint, strongbox, shrine, ritual, expedition, abyss…). Bật từng loại.
  Quái / rương / cửa chỉ có khi tới gần (server chưa gửi thứ ở xa). Muốn thấy cả chỗ chưa đi thì bật
  **Mốc cả map**: phòng boss, lối ra/vào, checkpoint, abyss, supplies… đọc từ bố cục map client có sẵn khi vào khu vực.
- **Ẩn content đã ăn xong** (bật sẵn): altar Ritual đã làm, shrine đã ăn, strongbox / rương đã mở biến khỏi radar.
  Game chỉ cho biết trạng thái khi bạn đứng gần, nên app ghi nhớ chỗ đã xong theo từng lần vào map (8 map gần nhất) –
  đi xa vẫn ẩn. Content ăn trước khi bật app (hoặc trước khi khởi động lại app) sẽ hiện lại tới khi bạn đi ngang qua.
- **Cảnh báo quái nguy hiểm:** nhập mod (`Proximity, Aura+Cold`: phẩy = hoặc, `+` = có hết). Quái khớp mod được khoanh đỏ kèm tên mod.
  Danh sách mod đã gặp trong khu vực hiện ra để bấm thêm.
- **Thanh máu** trên đầu quái magic / rare / unique (chạy cả khi đóng map lớn).
- **Giá từ bộ nhớ (tự động):** giá cạnh nhãn đồ rớt liên tục không cần bấm phím, lộ tên và giá unique chưa identify,
  giá phần thưởng Ritual / War Spoils / War Provisions, giá từng ô và tổng mỗi trang khi mở hòm đồ / tab rương /
  trang bị (tên đúng cả Greater / Perfect, chạy nền không cần bấm phím).
- **League mechanic:**
  - Currency Exchange – khung flip cạnh cửa sổ: món ở ô I Have / I Want nên bán lấy / mua bằng Chaos hay Divine
    (cặp đang mở lấy giá sàn lúc này, cặp kia theo tab Flip), chu trình arbitrage Chaos > món > Divine > Chaos
    (và 4 bước qua 2 món) sau phí `flip_fee` (0,8%/bước), cảnh báo món có giá 2 cặp lệch quá `flip_max_spread` (25%),
    2 cơ hội lời nhất khác trên thị trường. Cách tính theo app poe-currency-arbitrage; dữ liệu cần tab Flip đã quét.
  - Trial of the Sekhemas: chấm điểm phòng và lộ trình nên đi. Có 4 kiểu chấm điểm.
  - Battlefield (Conquerors): gợi ý ô cho từng đội quân theo quân địch mỗi làn, chừa ô siege.
  - Expedition: tìm chuỗi điểm đặt mìn (khoảng 3 giây, chạy nền), vẽ số thứ tự lên mặt đất, tránh remnant nguy hiểm.
    Bạn chọn những remnant phải tránh; mặc định là No Leech và Cull.

### Craft – ô đồ giữa tab Currency (Linux + Wayland hoặc Windows, đọc bộ nhớ game) – chỉ chạy khi bấm
Mở rương ở tab **Currency**, đặt đồ vào ô giữa (tablet: ô của tab **Fragment/Tablet**). Không có tab đó thì
tool báo lỗi và không chạy. Nhập **mod mong muốn** (id mod của game, vd `IncreasedLife >= 100`; bấm "Đọc đồ trong ô"
rồi "+ mong muốn" để lấy id), rồi bấm nút hoặc phím tắt `poe2-craft`:
- **Bán tự động**: bạn tự đập như thường; trúng mod thì overlay phủ lên ô đồ, click không tới game.
- **Tự động**: tool tự chuột phải vào currency rồi chuột trái vào đồ theo kịch bản
  (`use Chaos Orb` · `stop if rarity=rare` · `goto 1 if !has Life`…), dừng khi trúng / hết currency / hết số lần.
  Chuột ảo qua `/dev/uinput`. Đây là macro bấm hộ – GGG cấm, rủi ro khoá tài khoản cao hơn đọc bộ nhớ.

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
| `icons/`, `last-scans/` | Của cách quét OCR cũ (`archive/ocr/`) – không còn dùng, xoá tay được |
| `atlas-debug.jpg` | Ảnh kiểm tra phép chiếu Atlas lần bấm gần nhất (tắt được trong tab Atlas) |
| `game-backup/` | Bản gốc file game trước khi patch |
| `poe2-tools.log` | Log |

## Giới hạn

- Nhận diện map dựa trên mã vùng bắt đầu bằng `Map` trong Client.txt; nếu PoE2 đổi cách đặt tên, cần chỉnh `is_map_area` trong `poe2tools/gamelog.py`.
- Số lần chết đếm mọi dòng "has been slain" trong map (chưa lọc theo tên nhân vật).
- Danh sách dòng mod Color Mods sinh từ file game ngày 18/11/2026; sau bản 1.0 có thể đổi – cập nhật từ PoeRedux.

Bên thứ ba: xem `THIRD_PARTY.md`.
