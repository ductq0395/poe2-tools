"""Cửa sổ trong suốt vẽ giá lên màn hình (Wayland layer-shell). Tiến trình con của poe2-tools.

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
import math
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
        width = self.window.get_allocated_width()
        for m in self.layers.values():
            k = width / m["width"] if m.get("width") and width > 1 else 1
            for x, y, w, h in m.get("block") or []:
                region.union(cairo.RectangleInt(int(x * k), int(y * k), max(1, int(w * k)), max(1, int(h * k))))
        self.window.input_shape_combine_region(region)

    def refresh(self):
        self.apply_input()
        if self.layers:
            self.window.show_all()
            self.window.queue_draw()
        else:
            self.window.hide()      # gỡ hẳn cửa sổ khi rảnh để game giữ direct scanout

    def image(self, path):
        if path not in self.images:
            if len(self.images) > 4:
                self.images.clear()
            try:
                self.images[path] = cairo.ImageSurface.create_from_png(path)
            except Exception:  # noqa: BLE001
                self.images[path] = None
        return self.images[path]

    def on_draw(self, window, cr):
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.select_font_face("Noto Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        width = window.get_allocated_width()
        for name in sorted(self.layers, key=lambda n: n != "radar"):      # radar nằm dưới cùng
            self.msg = self.layers[name]
            self.draw(cr, width)
        return True

    def draw(self, cr, width):
        k = width / self.msg["width"] if self.msg.get("width") else 1    # pixel ảnh → pixel logic (scale màn hình)
        img = self.msg.get("image")
        if img and self.image(img["path"]) is not None:
            cr.save()
            xx, yx, xy, yy, x0, y0 = img["matrix"]
            cr.transform(cairo.Matrix(xx * k, yx * k, xy * k, yy * k, x0 * k, y0 * k))
            cr.set_source_surface(self.image(img["path"]), 0, 0)
            cr.get_source().set_filter(cairo.FILTER_NEAREST)
            cr.paint_with_alpha(img.get("alpha", 0.5))
            cr.restore()
        for x, y, bw, frac, color in self.msg.get("bars", []):
            x, y, bw, bh = x * k, y * k, bw * k, 7 * k
            cr.new_path()
            cr.rectangle(x - bw / 2, y, bw, bh)
            cr.set_source_rgba(.05, .05, .05, .75)
            cr.fill()
            cr.rectangle(x - bw / 2, y, bw * frac, bh)
            cr.set_source_rgb(*((.9, .15, .1) if frac < .3 else rgb(color)))
            cr.fill()
        cr.set_font_size(max(10, self.msg.get("font", 18) * .7))
        for x, y, r, color, shape, text in self.msg.get("dots", []):
            x, y, r = x * k, y * k, r * k
            cr.new_path()
            if shape == 1:
                cr.rectangle(x - r, y - r, 2 * r, 2 * r)
            elif shape == 2:
                cr.move_to(x, y - r * 1.3)
                cr.line_to(x + r, y)
                cr.line_to(x, y + r * 1.3)
                cr.line_to(x - r, y)
                cr.close_path()
            else:
                cr.arc(x, y, r, 0, 2 * math.pi)
            cr.set_source_rgb(*rgb(color))
            if shape == 3:
                cr.set_line_width(2.5)
                cr.stroke()
            else:
                cr.fill_preserve()
                cr.set_source_rgba(0, 0, 0, .7)
                cr.set_line_width(1)
                cr.stroke()
            if text:
                cr.move_to(x + r + 3, y + 4)
                cr.set_source_rgba(0, 0, 0, .8)
                cr.text_path(text)
                cr.set_line_width(3)
                cr.stroke()
                cr.move_to(x + r + 3, y + 4)
                cr.set_source_rgb(*rgb(color))
                cr.show_text(text)
        for x, y, text, hot, *size in self.msg.get("tags", []):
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
        for p in self.msg.get("panels", []):
            cr.set_font_size(15 * k)
            ascent, descent, *_ = cr.font_extents()
            lh = ascent + descent + 2
            tw = max((cr.text_extents(t).x_advance for t, _c in p["lines"]), default=0)
            x, y = min(p["x"] * k, width - tw - 20), p["y"] * k
            cr.new_path()
            cr.rectangle(x - 8, y - 6, tw + 16, lh * len(p["lines"]) + 12)
            cr.set_source_rgba(.06, .06, .07, .85)
            cr.fill()
            for i, (t, c) in enumerate(p["lines"]):
                cr.move_to(x, y + i * lh + ascent)
                cr.set_source_rgb(*rgb(c))
                cr.show_text(t)
        cr.set_font_size(self.msg.get("font", 18))
        for pts, color in self.msg.get("lines", []):
            cr.new_path()
            cr.set_dash([10 * k, 8 * k])
            cr.set_line_width(3)
            cr.set_source_rgba(*rgb(color), .8)
            cr.move_to(pts[0][0] * k, pts[0][1] * k)
            for x, y in pts[1:]:
                cr.line_to(x * k, y * k)
            cr.stroke()
            cr.set_dash([])
        for x, y, r, color, text in self.msg.get("rings", []):
            x, y, r = x * k, y * k, r * k
            cr.set_source_rgb(*rgb(color))
            cr.set_line_width(4)
            cr.new_path()                       # không thì cairo nối nét từ chữ vẽ trước sang vòng này
            cr.arc(x, y, r, 0, 2 * math.pi)
            cr.stroke()
            label(cr, x, y - r - 16, text, color, width)
        for x, y, ang, color, text in self.msg.get("arrows", []):
            x, y, s = x * k, y * k, 30 * k
            ca, sa = math.cos(ang), math.sin(ang)
            cr.new_path()
            cr.move_to(x + ca * s, y + sa * s)                         # mũi
            cr.line_to(x - ca * s * .6 - sa * s * .7, y - sa * s * .6 + ca * s * .7)
            cr.line_to(x - ca * s * .25, y - sa * s * .25)
            cr.line_to(x - ca * s * .6 + sa * s * .7, y - sa * s * .6 - ca * s * .7)
            cr.close_path()
            cr.set_source_rgb(*rgb(color))
            cr.fill_preserve()
            cr.set_source_rgb(.05, .05, .05)
            cr.set_line_width(2)
            cr.stroke()
            label(cr, x - ca * s * 2.2, y - sa * s * 2.2, text, color, width)    # nhãn lùi vào trong màn hình


def rgb(color: str):
    c = color.lstrip("#")
    return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))


def label(cr, x, y, text, color, width):
    ascent, descent, *_ = cr.font_extents()
    h, tw = ascent + descent, cr.text_extents(text).x_advance
    x = min(max(10, x - tw / 2), width - tw - 10)
    cr.new_path()
    cr.rectangle(x - 6, y - h / 2 - 2, tw + 12, h + 4)
    cr.set_source_rgba(.07, .07, .07, .85)
    cr.fill_preserve()
    cr.set_source_rgb(*rgb(color))
    cr.set_line_width(1.5)
    cr.stroke()
    cr.move_to(x, y - h / 2 + ascent)
    cr.show_text(text)


if __name__ == "__main__":
    if not GtkLayerShell.is_supported():
        sys.exit("desktop không hỗ trợ wlr-layer-shell")
    if "--check" not in sys.argv:
        Overlay()
        Gtk.main()
