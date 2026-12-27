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

function check_total
    # số thư mục của lần "so file" đầy đủ gần nhất trong Client.txt (11/12: 6322); không có thì 6322
    set full (path dirname "$LOG")/Client.txt
    set n (awk '/Started patching/{n=0} /Got file list/{n++} /Finished checking files/{if(n>=1000) last=n} END{print last+0}' "$full" 2>/dev/null)
    test -n "$n"; and test "$n" -gt 0; and echo $n; or echo 6322
end

function fmt_min
    set m (math -s0 $argv[1] / 60)
    if test $m -ge 60
        echo (math -s0 $m / 60)"h"(math -s0 $m % 60)"m"
    else
        echo $m"m"
    end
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

set TOTAL (check_total)
set chk_t0 0; set chk_n0 0      # mốc để tính tốc độ so file
set dl_t0 0; set dl_io0 0       # mốc để tính tốc độ ghi khi tải
set restarts 0
set down 0
set last_io -1
set last_change (date +%s)
echo (stamp) "Bắt đầu canh. Log: $LOG · lần so file đầy đủ gần nhất: $TOTAL thư mục"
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
        set chk_t0 0; set dl_t0 0
        set down 0
        set last_io -1
        set last_change (date +%s)
    else if test $down -eq 0
        set now (date +%s)
        if grep -q "Finished checking files" "$LOG" 2>/dev/null
            # đang tải: log im, đo tốc độ ghi ổ
            if test $dl_t0 -eq 0; set dl_t0 $now; set dl_io0 $last_io; end
            set el (math $now - $dl_t0)
            set rate 0
            test $el -gt 0; and set rate (math -s1 "($last_io - $dl_io0) / $el / 1048576")
            set n403 (tail -n 200 "$LOG" | string match -c -- '*HTTP 403*')
            set line "ĐANG TẢI · ghi ổ ~$rate MB/s (TB từ lúc so xong) · I/O "(math -s1 $last_io / 1073741824)" GB"
            test $n403 -gt 0; and set line "$line · 403 gần đây: $n403/200 dòng"
        else if grep -q "Started patching" "$LOG" 2>/dev/null
            set n (grep -c "Got file list" "$LOG")
            if test $chk_t0 -eq 0; or test $n -lt $chk_n0
                set chk_t0 $now; set chk_n0 $n
            end
            set pct (math -s0 "min(99, $n * 100 / $TOTAL)")
            set el (math $now - $chk_t0)
            set eta "?"
            if test $el -ge 20; and test $n -gt $chk_n0
                set eta "~"(fmt_min (math "max(0, ($TOTAL - $n) * $el / ($n - $chk_n0))"))
            end
            set q (grep -c "Queue file to download" "$LOG")
            set line "SO FILE (Checking resources) $n/$TOTAL thư mục ≈ $pct% · còn $eta · cần tải $q file"
        else
            set line (tail -n 1 "$LOG" 2>/dev/null | string sub -s 21 -l 110)
        end
        echo -ne "\r"(stamp)" ok · $line"(string repeat -n 12 ' ')
    end
    sleep $CHECK
end
