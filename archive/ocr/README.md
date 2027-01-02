# Lưu trữ: quét giá bằng chụp màn hình + OCR

Không còn được import, không còn chạy. Cất lại để tham khảo.

Đến 02/01/2027, phím quét giá (Super+D / `poe2-scan`) làm thế này:

1. Chụp cả màn hình (`grim` trên Linux, `mss` trên Windows).
2. `panels.py`: tìm hòm đồ / tab rương / cửa sổ Favours bằng cách so icon poe.ninja (tải ~10 MB icon vào
   `~/.config/poe2-tools/icons/`), đọc số lượng từng ô bằng OCR.
3. Không mở khung nào thì `ground_ocr.py` (`Reader`, `find_prices`): RapidOCR đọc tên trên nhãn đồ rớt, tra `PriceBook`.
4. Lưu 3 lần quét gần nhất ở `~/.config/poe2-tools/last-scans/` để tìm lỗi.

Mất ~2,5 giây mỗi lần (6–9 giây lần đầu sau khi mở app). Thay bằng đọc bộ nhớ game
(`poe2tools/loot.py`: `snapshot`, `stash_tags`, `build`), ~0,1 giây.

Cấu hình đã bỏ: `ground_panels`, `ground_keep_scans`, `ground_scale`, `ground_memory`.
Phụ thuộc đã bỏ khỏi extra `[overlay]`: `rapidocr-onnxruntime`.

Thư mục có thể xoá tay nếu không cần: `~/.config/poe2-tools/icons/`, `~/.config/poe2-tools/last-scans/`.
