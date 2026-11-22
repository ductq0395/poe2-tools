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

Lần đầu: tab **Cài đặt** → "Lấy list" → chọn league (vd `Runes of Aldur`) → Lưu.

## Thanh trên cùng

- League, giá 1 Divine theo Exalted và Chaos.
- Link poe.ninja PoE2.
- **Loot filter ↗**: mở FilterBlade (PoE2); dòng dưới là tuổi filter đang dùng (file mới nhất trong `My Games/Path of Exile 2/OnlineFilters` hoặc `*.filter`, tự tìm trong prefix Proton), đỏ khi cũ hơn N ngày.

## Các tab

### Giá
- Mọi món trên Currency Exchange mà poe.ninja có cho PoE2: Currency, Fragments, Essences, Runes, Soul Cores, Expedition, Delirium, Abyss, Breach, Idols, Ritual, Uncut Gems, Lineage Support Gems, Omens.
- Giá theo div / exalted / chaos (hoặc tự động: ≥ 0.1 div hiện div, nhỏ hơn hiện exalted), % thay đổi 7 ngày + biểu đồ nhỏ, khối lượng/ngày (div). Lọc loại, tên, khối lượng; sắp xếp theo cột.
- poe.ninja chưa có giá unique/gem/waystone cho PoE2 (API trả 404) nên chưa có các mục đó.

### Flip
- So giá mỗi món qua cặp **chaos** và cặp **divine** trên Currency Exchange; gợi ý 2 lệnh tỉ lệ số nguyên và lời ước tính theo vốn. Khối lượng tính bằng div/ngày. Không quét lại trong 25 phút. Không tự đặt lệnh.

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

Cách dùng: tắt game → nhập `Content.ggpk` (standalone, vd `/mnt/games/Path of Exile 2/Content.ggpk`) hoặc `Bundles2/_.index.bin` (Steam/Epic) → **Kiểm tra** → **Áp dụng**. Sau mỗi lần game update phải áp dụng lại. Bản gốc backup ở `~/.config/poe2-tools/game-backup/`, nút **Khôi phục bản gốc** trả lại tất cả. Cần `pyooz` (có sẵn trong dependency). Sửa file game vi phạm ToS của GGG, có rủi ro bị ban.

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
| `game-backup/` | Bản gốc file game trước khi patch |
| `poe2-tools.log` | Log |

## Giới hạn

- Nhận diện map dựa trên mã vùng bắt đầu bằng `Map` trong Client.txt; nếu PoE2 đổi cách đặt tên, cần chỉnh `is_map_area` trong `poe2tools/gamelog.py`.
- Số lần chết đếm mọi dòng "has been slain" trong map (chưa lọc theo tên nhân vật).
- Danh sách dòng mod Color Mods sinh từ file game ngày 18/11/2026; sau bản 1.0 có thể đổi – cập nhật từ PoeRedux.

Bên thứ ba: xem `THIRD_PARTY.md`.
