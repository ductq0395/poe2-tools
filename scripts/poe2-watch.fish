#!/usr/bin/env fish
# Canh bộ vá PoE2: game tắt giữa chừng hoặc ngừng đọc/ghi đĩa quá lâu thì mở lại.
# Lưu ý: lúc TẢI file bộ vá không ghi gì vào log (lần 11/12: im 1 giờ 40 phút) → không dùng log để đo "đứng".
# Đo byte đọc/ghi THẬT xuống ổ (/proc/<pid>/io: read_bytes + write_bytes). KHÔNG dùng rchar/wchar:
# 12/12 client hiện hộp thoại "Connection failure" (HTTP 403) từ 02:59 tới 06:16 mà rchar/wchar của Wine vẫn
# tăng (đọc pipe/timer) nên bản cũ tưởng còn chạy và không mở lại.
# Chạy: fish ~/Downloads/poe2-tools/scripts/poe2-watch.fish   (Ctrl+C để dừng)
# Tự dừng khi log cho thấy đã vá xong / đã kết nối server, hoặc sau MAX_RESTARTS lần mở lại.

set LOG "/mnt/games/Path of Exile 2/logs/LatestClient.txt"
set LAUNCH steam://rungameid/11873659440282468352   # shortcut non-Steam PoE2 (compatdata 2764551770)
set STALL 600          # giây không đọc/ghi xuống ổ quá MIN_IO thì coi là đứng / kẹt hộp thoại lỗi (10 phút)
set MIN_IO 1048576     # byte: dưới 1 MB coi như không đổi (Wine thỉnh thoảng ghi lặt vặt)
set CHECK 30           # giây giữa 2 lần kiểm tra
set MAX_RESTARTS 30    # đêm mở league CDN hay 403 → cho mở lại nhiều lần, mỗi lần cách nhau ít nhất STALL
# Theo Client.txt của chính máy này: vá xong → client tự khởi động lại → log có "[STARTUP] Game Start"
set DONE_RE '\[STARTUP\] Game Start'

function stamp
    date '+%H:%M:%S'
end

function launch
    echo (stamp) "→ mở lại PoE2"
    steam $LAUNCH >/dev/null 2>&1 &
    disown
    sleep 60     # chờ launcher khởi động và mở log mới
end

function poe_running
    pgrep -f -i 'PathOfExile.*\.exe' >/dev/null
end

function poe_io
    # tổng read_bytes + write_bytes (I/O thật xuống ổ) của mọi tiến trình PathOfExile
    set total 0
    for p in (pgrep -f -i 'PathOfExile.*\.exe')
        for v in (string match -r -g '^(?:read_bytes|write_bytes): (\d+)' < /proc/$p/io 2>/dev/null)
            set total (math $total + $v)
        end
    end
    echo $total
end

set restarts 0
set down 0
set last_io -1
set last_change (date +%s)
echo (stamp) "Bắt đầu canh. Log: $LOG"
while true
    # LatestClient.txt mở mới mỗi lần client chạy nên grep cả file
    if test -f "$LOG"; and grep -q -E -- $DONE_RE "$LOG"
        echo (stamp) "✓ Log báo đã vá xong / đã vào server – dừng canh."
        break
    end

    set reason ""
    if not poe_running
        # vá xong client tự tắt rồi mở lại (--prev-proc-id) → phải vắng 2 lần liên tiếp mới tính
        set down (math $down + 1)
        if test $down -ge 2
            set reason "game không chạy (tắt giữa chừng?)"
        end
    else
        set down 0
        set io (poe_io)
        if test $last_io -lt 0; or test (math "abs($io - $last_io)") -ge $MIN_IO
            set last_io $io
            set last_change (date +%s)
        end
        set age (math (date +%s) - $last_change)
        if test $age -gt $STALL
            set reason "không đọc/ghi ổ "(math -s0 $age / 60)" phút (kẹt hộp thoại lỗi?)"
        end
    end

    if test -n "$reason"
        if test $restarts -ge $MAX_RESTARTS
            echo (stamp) "✗ Đã mở lại $MAX_RESTARTS lần vẫn không xong – dừng, xem log: $LOG"
            break
        end
        set restarts (math $restarts + 1)
        echo (stamp) "⚠ $reason – mở lại lần $restarts/$MAX_RESTARTS"
        if poe_running
            pkill -f -i 'PathOfExile.*\.exe'
            sleep 5
        end
        launch
        set down 0
        set last_io -1
        set last_change (date +%s)
    else if test $down -eq 0
        set last (tail -n 1 "$LOG" 2>/dev/null | string sub -s 21 -l 110)
        echo -ne "\r"(stamp)" ok · IO "(math -s1 $last_io / 1073741824)" GB · $last"(string repeat -n 10 ' ')
    end
    sleep $CHECK
end
