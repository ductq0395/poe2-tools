"""Lệnh gán vào phím tắt của COSMIC; server chưa chạy thì bật lên.
  poe2-scan  – quét giá đồ rớt 1 lần
  poe2-atlas – bật/tắt chỉ đường trên Atlas (đọc bộ nhớ game)
  poe2-craft – bật/tắt craft trên ô đồ tab Currency (Fragment/Tablet cho tablet)"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = f"http://127.0.0.1:{os.environ.get('POE2_TOOLS_PORT', '8788')}"
URL = BASE + "/api/ground/scan"
TITLE = "PoE2 giá đồ rớt"


def fail(msg: str):
    """Chạy từ phím tắt thì không có terminal → báo bằng thông báo desktop."""
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "-a", "poe2-tools", TITLE, msg], check=False)
    sys.exit(msg)


def trigger() -> bool:
    """False nếu server chưa chạy."""
    req = urllib.request.Request(URL, data=b"{}", method="POST",
                                 headers={"Content-Type": "application/json", "x-local-app": "1"})
    try:
        urllib.request.urlopen(req, timeout=5).close()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            fail("Server đang chạy bản cũ: pkill -f poe2-tools rồi chạy lại poe2-tools")
        fail(json.loads(e.read())["detail"])
    except urllib.error.URLError:
        return False
    return True


def main():
    if trigger():
        return
    subprocess.Popen([sys.executable, "-m", "poe2tools.app"], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(40):
        time.sleep(0.25)
        if trigger():
            return
    fail("Không bật được poe2-tools – xem ~/.config/poe2-tools/poe2-tools.log")


def atlas():
    global URL, TITLE
    URL, TITLE = BASE + "/api/atlas/scan", "PoE2 Atlas"
    main()


def craft():
    global URL, TITLE
    URL, TITLE = BASE + "/api/craft/scan", "PoE2 Craft"
    main()


if __name__ == "__main__":
    atlas() if "--atlas" in sys.argv else main()
