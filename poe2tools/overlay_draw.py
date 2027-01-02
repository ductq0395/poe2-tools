"""Vẽ nội dung overlay bằng cairo – dùng chung cho overlay.py (Linux, GTK) và overlay_win.py (Windows).

Chỉ cần pycairo. Định dạng tin nhắn: xem overlay.py.
"""
import math
import sys

import cairo

FONT = "Segoe UI" if sys.platform == "win32" else "Noto Sans"
# cairo "toy" font API không tìm font dự phòng: Noto Sans thiếu mũi tên / ≈ → hiện ô vuông. Đổi sang ASCII khi vẽ.
SAFE = str.maketrans({"→": "->", "←": "<-", "↔": "<->", "≈": "~", "⇒": "=>"})


def safe(text) -> str:
    return str(text).translate(SAFE)


def paint(cr, layers: dict, width: float, images: dict):
    """Xoá trong suốt rồi vẽ mọi lớp (radar dưới cùng). width = bề ngang vùng vẽ theo pixel của cr."""
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_rgba(0, 0, 0, 0)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_OVER)
    cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    for name in sorted(layers, key=lambda n: n != "radar"):
        draw(cr, layers[name], width, images)


def blocks(layers: dict, width: float) -> list:
    """Vùng nuốt click [(x, y, rộng, cao)] theo pixel vùng vẽ."""
    out = []
    for m in layers.values():
        k = width / m["width"] if m.get("width") and width > 1 else 1
        for x, y, w, h in m.get("block") or []:
            out.append((int(x * k), int(y * k), max(1, int(w * k)), max(1, int(h * k))))
    return out


def image(images, path):
    if path not in images:
        if len(images) > 4:
            images.clear()
        try:
            images[path] = cairo.ImageSurface.create_from_png(path)
        except Exception:  # noqa: BLE001
            images[path] = None
    return images[path]


def draw(cr, msg, width, images):
    k = width / msg["width"] if msg.get("width") else 1    # pixel ảnh → pixel logic (scale màn hình)
    img = msg.get("image")
    if img and image(images, img["path"]) is not None:
        cr.save()
        xx, yx, xy, yy, x0, y0 = img["matrix"]
        cr.transform(cairo.Matrix(xx * k, yx * k, xy * k, yy * k, x0 * k, y0 * k))
        cr.set_source_surface(image(images, img["path"]), 0, 0)
        cr.get_source().set_filter(cairo.FILTER_NEAREST)
        cr.paint_with_alpha(img.get("alpha", 0.5))
        cr.restore()
    for x, y, bw, frac, color in msg.get("bars", []):
        x, y, bw, bh = x * k, y * k, bw * k, 7 * k
        cr.new_path()
        cr.rectangle(x - bw / 2, y, bw, bh)
        cr.set_source_rgba(.05, .05, .05, .75)
        cr.fill()
        cr.rectangle(x - bw / 2, y, bw * frac, bh)
        cr.set_source_rgb(*((.9, .15, .1) if frac < .3 else rgb(color)))
        cr.fill()
    cr.set_font_size(max(10, msg.get("font", 18) * .7))
    for x, y, r, color, shape, text in msg.get("dots", []):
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
            text = safe(text)
            cr.move_to(x + r + 3, y + 4)
            cr.set_source_rgba(0, 0, 0, .8)
            cr.text_path(text)
            cr.set_line_width(3)
            cr.stroke()
            cr.move_to(x + r + 3, y + 4)
            cr.set_source_rgb(*rgb(color))
            cr.show_text(text)
    for x, y, text, hot, *size in msg.get("tags", []):
        text = safe(text)
        cr.set_font_size(size[0] * k if size else msg.get("font", 18))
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
    for p in msg.get("panels", []):
        cr.set_font_size(15 * k)
        ascent, descent, *_ = cr.font_extents()
        lh = ascent + descent + 2
        plines = [(safe(t), c) for t, c in p["lines"]]
        tw = max((cr.text_extents(t).x_advance for t, _c in plines), default=0)
        x, y = min(p["x"] * k, width - tw - 20), p["y"] * k
        cr.new_path()
        cr.rectangle(x - 8, y - 6, tw + 16, lh * len(plines) + 12)
        cr.set_source_rgba(.06, .06, .07, .85)
        cr.fill()
        for i, (t, c) in enumerate(plines):
            cr.move_to(x, y + i * lh + ascent)
            cr.set_source_rgb(*rgb(c))
            cr.show_text(t)
    cr.set_font_size(msg.get("font", 18))
    for pts, color in msg.get("lines", []):
        cr.new_path()
        cr.set_dash([10 * k, 8 * k])
        cr.set_line_width(3)
        cr.set_source_rgba(*rgb(color), .8)
        cr.move_to(pts[0][0] * k, pts[0][1] * k)
        for x, y in pts[1:]:
            cr.line_to(x * k, y * k)
        cr.stroke()
        cr.set_dash([])
    for x, y, r, color, text in msg.get("rings", []):
        x, y, r = x * k, y * k, r * k
        cr.set_source_rgb(*rgb(color))
        cr.set_line_width(4)
        cr.new_path()                       # không thì cairo nối nét từ chữ vẽ trước sang vòng này
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.stroke()
        label(cr, x, y - r - 16, text, color, width)
    for x, y, ang, color, text in msg.get("arrows", []):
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
    text = safe(text)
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
