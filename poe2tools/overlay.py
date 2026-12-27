"""Cửa sổ trong suốt vẽ giá lên màn hình (Wayland layer-shell). Tiến trình con của poe2-tools.

Chạy bằng Python hệ thống (/usr/bin/python3) vì gi/cairo là gói pacman, không có trong venv của pipx.
Tag có cỡ chữ riêng thì canh giữa tại x (giá trong ô); không có thì nằm bên phải x (cạnh nhãn đồ rớt).
Nhận lệnh JSON từng dòng qua stdin, tự thoát khi stdin đóng (server tắt):
  {"op": "hide"}
  {"op": "show", "tags": [[x|null, y, "text", hot, cỡ chữ?]], "width": <bề ngang ảnh chụp|null>, "seconds": 6, "font": 18}
"""
import json
import sys
import threading

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import GLib, Gtk, GtkLayerShell  # noqa: E402


class Overlay:
    def __init__(self):
        self.msg, self.timer = {"tags": []}, None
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
        # vùng nhận chuột rỗng → mọi click đi thẳng vào game
        for sig in ("size-allocate", "map"):
            w.connect(sig, lambda *_: w.input_shape_combine_region(cairo.Region()))
        threading.Thread(target=self.read_stdin, daemon=True).start()

    def read_stdin(self):
        for line in sys.stdin:
            GLib.idle_add(self.handle, json.loads(line))
        GLib.idle_add(Gtk.main_quit)

    def handle(self, msg):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        if msg["op"] == "hide":
            self.window.hide()      # gỡ hẳn cửa sổ khi rảnh để game giữ direct scanout
            return
        self.msg = msg
        self.window.show_all()
        self.window.queue_draw()
        self.timer = GLib.timeout_add(int(msg["seconds"] * 1000), self.timed_hide)

    def timed_hide(self):
        self.timer = None
        self.window.hide()
        return False

    def on_draw(self, window, cr):
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.select_font_face("Noto Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        width = window.get_allocated_width()
        k = width / self.msg["width"] if self.msg.get("width") else 1    # pixel ảnh → pixel logic (scale màn hình)
        for x, y, text, hot, *size in self.msg["tags"]:
            cr.set_font_size(size[0] * k if size else self.msg.get("font", 18))
            ascent, descent, *_ = cr.font_extents()
            h, tw = ascent + descent, cr.text_extents(text).x_advance
            pad = 3 if size else 7
            x = (width - tw) / 2 if x is None else min(x * k - tw / 2 if size else x * k + 22, width - tw - 10)
            y *= k
            fg, bg = ((1, 1, 1), (.70, .13, .11)) if hot else ((1, .88, .54), (.1, .1, .1))
            cr.rectangle(x - pad, y - h / 2 - 1, tw + 2 * pad, h + 2)
            cr.set_source_rgb(*bg)
            cr.fill_preserve()
            cr.set_source_rgb(*fg)
            cr.set_line_width(1)
            cr.stroke()
            cr.move_to(x, y - h / 2 + ascent)
            cr.show_text(text)
        return True


if __name__ == "__main__":
    if not GtkLayerShell.is_supported():
        sys.exit("desktop không hỗ trợ wlr-layer-shell")
    if "--check" not in sys.argv:
        Overlay()
        Gtk.main()
