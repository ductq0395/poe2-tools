"""Cửa sổ trong suốt vẽ giá lên màn hình (Wayland layer-shell). Tiến trình con của poe2-tools.
Bản Windows: overlay_win.py; phần vẽ dùng chung: overlay_draw.py.

Chạy bằng Python hệ thống (/usr/bin/python3) vì gi/cairo là gói pacman, không có trong venv của pipx.
Tag có cỡ chữ riêng thì canh giữa tại x (giá trong ô); không có thì nằm bên phải x (cạnh nhãn đồ rớt).
Nhận lệnh JSON từng dòng qua stdin, tự thoát khi stdin đóng (server tắt):
  {"op": "hide"}
  {"op": "show", "tags": [[x|null, y, "text", hot, cỡ chữ?]], "width": <bề ngang ảnh chụp|null>, "seconds": 6, "font": 18}
  Atlas (atlas.py) thêm: "arrows": [[x, y, góc rad, "#rrggbb", "nhãn"]] (mũi tên ở mép màn hình, chĩa theo góc),
                         "rings": [[x, y, bán kính, "#rrggbb", "nhãn"]] (khoanh mục tiêu đang thấy),
                         "lines": [[[[x, y], …], "#rrggbb"]] (đường đi qua các node, nét đứt)
  Radar (radar.py) thêm: "image": {"path": png, "matrix": [xx, yx, xy, yy, x0, y0], "alpha": 0..1} (địa hình),
                         "dots": [[x, y, bán kính, "#rrggbb", hình 0 tròn/1 vuông/2 thoi/3 vòng, "nhãn"|null]],
                         "bars": [[x, y, rộng, tỉ lệ máu 0..1, "#rrggbb"]] (thanh máu trên đầu quái)
  Mechanics (mechanics.py): "panels": [{"x", "y", "lines": [["chữ", "#rrggbb"]]}] (khung chữ nền tối)
  Craft (craft.py): "block": [[x, y, rộng, cao]] – vùng nuốt click (click không tới game), vd ô đồ khi đã trúng mod.
  "layer": tên lớp (mặc định "main"). Mỗi lớp giữ nội dung + hẹn giờ riêng, vẽ chồng lên nhau;
  {"op": "hide", "layer": x} chỉ gỡ lớp đó, không có "layer" thì gỡ hết.
"""
import json
import sys
import threading
from pathlib import Path

import cairo
import gi

sys.path.insert(0, str(Path(__file__).parent))      # chạy bằng python -I: tự thêm thư mục mình để nạp overlay_draw
import overlay_draw  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import GLib, Gtk, GtkLayerShell  # noqa: E402


class Overlay:
    def __init__(self):
        self.layers, self.timers, self.images = {}, {}, {}
        w = self.window = Gtk.Window()
        GtkLayerShell.init_for_window(w)
        GtkLayerShell.set_namespace(w, "poe2-tools")
        GtkLayerShell.set_layer(w, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_exclusive_zone(w, -1)     # phủ cả panel
        for edge in ("TOP", "BOTTOM", "LEFT", "RIGHT"):
            GtkLayerShell.set_anchor(w, getattr(GtkLayerShell.Edge, edge), True)
        w.set_app_paintable(True)
        visual = w.get_screen().get_rgba_visual()
        if visual:
            w.set_visual(visual)
        w.connect("draw", self.on_draw)
        # vùng nhận chuột rỗng → mọi click đi thẳng vào game; trừ vùng "block" (craft: chặn click vào ô đồ)
        for sig in ("size-allocate", "map"):
            w.connect(sig, lambda *_: self.apply_input())
        w.add_events(0x100 | 0x200)                     # BUTTON_PRESS | BUTTON_RELEASE: nhận rồi bỏ
        threading.Thread(target=self.read_stdin, daemon=True).start()

    def read_stdin(self):
        for line in sys.stdin:
            GLib.idle_add(self.handle, json.loads(line))
        GLib.idle_add(Gtk.main_quit)

    def handle(self, msg):
        name = msg.get("layer")
        names = [name] if name else list(self.layers)
        for n in names:
            if n in self.timers:
                GLib.source_remove(self.timers.pop(n))
        if msg["op"] == "hide":
            for n in names:
                self.layers.pop(n, None)
            self.refresh()
            return
        name = name or "main"
        self.layers[name] = msg
        self.timers[name] = GLib.timeout_add(int(msg["seconds"] * 1000), self.timed_hide, name)
        self.refresh()

    def timed_hide(self, name):
        self.timers.pop(name, None)
        self.layers.pop(name, None)
        self.refresh()
        return False

    def apply_input(self):
        region = cairo.Region()
        for x, y, w, h in overlay_draw.blocks(self.layers, self.window.get_allocated_width()):
            region.union(cairo.RectangleInt(x, y, w, h))
        self.window.input_shape_combine_region(region)

    def refresh(self):
        self.apply_input()
        if self.layers:
            self.window.show_all()
            self.window.queue_draw()
        else:
            self.window.hide()      # gỡ hẳn cửa sổ khi rảnh để game giữ direct scanout

    def on_draw(self, window, cr):
        overlay_draw.paint(cr, self.layers, window.get_allocated_width(), self.images)
        return True


if __name__ == "__main__":
    if not GtkLayerShell.is_supported():
        sys.exit("desktop không hỗ trợ wlr-layer-shell")
    if "--check" not in sys.argv:
        Overlay()
        Gtk.main()
