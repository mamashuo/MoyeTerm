# -*- coding: utf-8 -*-
"""矢量图标体系：Feather 风格线性图标（24x24 描边，按主题前景色着色）+
应用 Logo + 标签状态图标 + 文件类型图标。全部带缓存，主题切换时按新颜色重取。"""
from PySide6.QtCore import QByteArray, QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import (QColor, QFont, QIcon, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtSvg import QSvgRenderer

from . import theme

_S = """
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="%s" \
stroke-width="%s" stroke-linecap="round" stroke-linejoin="round">%s</svg>
"""

_STROKE = {
    "plus": '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>',
    "x": '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
    "settings": (
        '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 '
        '2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1 '
        '1-2 2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 '
        '2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 '
        '0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0 '
        '2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 '
        '2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 '
        '0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 '
        '0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/>'),
    "power": '<path d="M18.36 6.64a9 9 0 1 1-12.73 0"/><line x1="12" y1="2" x2="12" y2="12"/>',
    "sidebar": ('<rect x="3" y="3" width="18" height="18" rx="2" ry="2"/>'
                '<line x1="9" y1="3" x2="9" y2="21"/>'),
    "file-text": (
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>'
        '<polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/>'
        '<line x1="16" y1="17" x2="8" y2="17"/>'),
    "repeat": (
        '<polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/>'
        '<polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/>'),
    "upload": (
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
        '<polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/>'),
    "download": (
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
        '<polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/>'),
    "refresh": (
        '<polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/>'
        '<path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/>'),
    "trash": (
        '<polyline points="3 6 5 6 21 6"/>'
        '<path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>'
        '<line x1="10" y1="11" x2="10" y2="17"/><line x1="14" y1="11" x2="14" y2="17"/>'),
    "edit": '<path d="M17 3a2.828 2.828 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3z"/>',
    "folder-plus": (
        '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>'
        '<line x1="12" y1="11" x2="12" y2="17"/><line x1="9" y1="14" x2="15" y2="14"/>'),
    "eye": '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>',
    "eye-off": (
        '<path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94'
        'M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1 '
        '-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/>'),
    "up-level": '<polyline points="9 14 4 9 9 4"/><path d="M20 20v-7a4 4 0 0 0-4-4H4"/>',
    "root": '<line x1="19" y1="4" x2="5" y2="20"/>',
    "home": ('<path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'
             '<polyline points="9 22 9 12 15 12 15 22"/>'),
    "search": '<circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>',
    "chevrons-left": '<polyline points="11 17 6 12 11 7"/><polyline points="18 17 13 12 18 7"/>',
    "terminal": '<polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/>',
    "server": (
        '<rect x="2" y="2" width="20" height="8" rx="2" ry="2"/>'
        '<rect x="2" y="14" width="20" height="8" rx="2" ry="2"/>'
        '<line x1="6" y1="6" x2="6.01" y2="6"/><line x1="6" y1="18" x2="6.01" y2="18"/>'),
    "monitor": ('<rect x="2" y="3" width="20" height="14" rx="2" ry="2"/>'
                '<line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/>'),
    "type": ('<polyline points="4 7 4 4 20 4 20 7"/><line x1="9" y1="20" x2="15" y2="20"/>'
             '<line x1="12" y1="4" x2="12" y2="20"/>'),
    "key": ('<path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 '
            '0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4"/>'),
    "folder": '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>',
    "copy": ('<rect x="9" y="9" width="13" height="13" rx="2" ry="2"/>'
             '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'),
    "clipboard": (
        '<path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>'
        '<rect x="8" y="2" width="8" height="4" rx="1" ry="1"/>'),
    "maximize": (
        '<path d="M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3m0 18h3a2 2 0 0 0 2-2v-3'
        'M3 16v3a2 2 0 0 0 2 2h3"/>'),
    "clear": (
        '<path d="M21 4H8l-7 8 7 8h13a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2z"/>'
        '<line x1="18" y1="9" x2="12" y2="15"/><line x1="12" y1="9" x2="18" y2="15"/>'),
    "activity": '<polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/>',
    "link": (
        '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/>'
        '<path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>'),
    "info": ('<circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/>'
             '<line x1="12" y1="8" x2="12.01" y2="8"/>'),
    "check": '<polyline points="20 6 9 17 4 12"/>',
    "hash": ('<line x1="4" y1="9" x2="20" y2="9"/><line x1="4" y1="15" x2="20" y2="15"/>'
             '<line x1="10" y1="3" x2="8" y2="21"/><line x1="16" y1="3" x2="14" y2="21"/>'),
    "chevron-down": '<polyline points="6 9 12 15 18 9"/>',
    "chevron-up": '<polyline points="6 15 12 9 18 15"/>',
    "minus": '<line x1="5" y1="12" x2="19" y2="12"/>',
    # 串口：一只插头（Lucide 的 plug）
    "plug": ('<path d="M12 22v-5"/><path d="M9 8V2"/><path d="M15 8V2"/>'
             '<path d="M18 8v5a4 4 0 0 1-4 4h-4a 4 0 0 1-4-4V8z"/>'),
    # 本地终端：显示器里一个提示符（>_）
    "local": ('<rect x="2" y="3" width="20" height="14" rx="2" ry="2"/>'
              '<polyline points="6 8 9 11 6 14"/><line x1="12" y1="14" x2="17" y2="14"/>'),
    # 录像 / 记录：一个实心圆点
    "record": '<circle cx="12" cy="12" r="6"/>',
}

_cache = {}


def _dpr():
    from PySide6.QtGui import QGuiApplication
    try:
        scr = QGuiApplication.primaryScreen()
        return scr.devicePixelRatio() if scr is not None else 1.0
    except Exception:
        return 1.0


def _pm(size):
    d = _dpr()
    pm = QPixmap(int(round(size * d)), int(round(size * d)))
    pm.setDevicePixelRatio(d)
    pm.fill(Qt.GlobalColor.transparent)
    return pm


def svg_pixmap(name, color, size=18, stroke=1.9):
    key = ("svgpm", name, color, size, stroke)
    pm = _cache.get(key)
    if pm is None:
        data = (_S % (color, stroke, _STROKE[name])).encode("utf-8")
        r = QSvgRenderer(QByteArray(data))
        pm = _pm(size)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r.render(p, QRectF(0, 0, size, size))
        p.end()
        _cache[key] = pm
    return pm


def svg_image(name, color, size=18, dpr=1.0, stroke=1.9):
    """按指定的像素比渲染成 QImage。给样式表 url() 存盘用——样式表里的图片只认
    文件名里的 @2x 后缀，不认 QPixmap 自带的像素比。"""
    data = (_S % (color, stroke, _STROKE[name])).encode("utf-8")
    r = QSvgRenderer(QByteArray(data))
    side = max(1, int(round(size * dpr)))
    img = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    r.render(p, QRectF(0, 0, side, side))
    p.end()
    return img


def icon(name, color=None, size=18, stroke=1.9):
    """线性图标 QIcon；color 缺省取当前主题的工具栏图标色。"""
    color = color or theme.U("icon")
    key = ("icon", name, color, size, stroke)
    ic = _cache.get(key)
    if ic is None:
        ic = QIcon(svg_pixmap(name, color, size, stroke))
        _cache[key] = ic
    return ic


def tinted(name, key="text2", size=16, stroke=1.9):
    """按主题骨架色键着色的图标（如 'accent_fg'）。"""
    return icon(name, theme.U(key), size, stroke)


def dot(color, size=8):
    key = ("dot", color, size)
    pm = _cache.get(key)
    if pm is None:
        pm = _pm(size)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(QRectF(0.5, 0.5, size - 1, size - 1))
        p.end()
        _cache[key] = pm
    return pm


def protocol_glyph(protocol) -> str:
    """协议对应的线性图标名（定义在 protocols.py，那里才知道有哪些协议）。"""
    from . import protocols
    return protocols.protocol_glyph(protocol)


def tab_icon(state, protocol="ssh"):
    """标签页状态图标：协议图标（显示器 / >_ / 文件夹 / 一来一回）+ 右下角状态点
    （绿=已连接 黄=连接中 灰=未连接）。"""
    glyph = protocol_glyph(protocol)
    key = ("tab", state, theme.MODE, glyph)
    ic = _cache.get(key)
    if ic is None:
        size = 18
        pm = _pm(size)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        col = theme.U("text2")
        r = QSvgRenderer(QByteArray((_S % (col, 1.9, _STROKE[glyph])).encode("utf-8")))
        r.render(p, QRectF(0, 0, 16, 16))
        led = {"connected": "led_green", "connecting": "led_amber"}.get(state, "led_gray")
        p.setPen(Qt.PenStyle.NoPen)
        # 状态点衬一圈面板底色，保证在深浅主题下都干净
        bg = QColor(theme.U("panel"))
        p.setBrush(bg)
        p.drawEllipse(QPointF(13.5, 13.5), 4.2, 4.2)
        p.setBrush(QColor(theme.U(led)))
        p.drawEllipse(QPointF(13.5, 13.5), 3.0, 3.0)
        p.end()
        ic = QIcon(pm)
        _cache[key] = ic
    return ic


def file_icon(kind):
    """SFTP 列表用文件类型图标：'dir' / 'file' / 'link'（带缓存，整表共享同一个 QIcon）。"""
    key = ("file", kind, theme.MODE)
    ic = _cache.get(key)
    if ic is None:
        size = 16
        pm = _pm(size)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        if kind == "dir":
            p.setBrush(QColor("#e8a12a"))
            p.drawRoundedRect(QRectF(1.5, 2.5, 7.5, 6), 1.6, 1.6)          # 标签页
            p.setBrush(QColor("#f7c04b"))
            p.drawRoundedRect(QRectF(1.5, 5, 13, 8.5), 2, 2)                # 文件夹体
        else:
            # 带折角的书页
            path = QPainterPath()
            path.moveTo(3.5, 1.5)
            path.lineTo(10, 1.5)
            path.lineTo(12.5, 4)
            path.lineTo(12.5, 14.5)
            path.lineTo(3.5, 14.5)
            path.closeSubpath()
            p.setBrush(QColor("#ffffff" if theme.MODE == "light" else "#c2c8d0"))
            p.setPen(QPen(QColor(theme.U("handle")), 1.0))
            p.drawPath(path)
            fold = QPainterPath()
            fold.moveTo(10, 1.5)
            fold.lineTo(10, 4)
            fold.lineTo(12.5, 4)
            p.setBrush(QColor("#e3e7ec" if theme.MODE == "light" else "#8f96a0"))
            p.drawPath(fold)
        if kind == "link":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.U("accent")))
            p.drawEllipse(QPointF(12.5, 12.5), 3.6, 3.6)
            pen = QPen(QColor(theme.U("accent_text")), 1.2)
            p.setPen(pen)
            p.drawLine(QPointF(10.8, 12.5), QPointF(14.2, 12.5))
            p.drawLine(QPointF(13.0, 11.3), QPointF(14.2, 12.5))
            p.drawLine(QPointF(13.0, 13.7), QPointF(14.2, 12.5))
        p.end()
        ic = QIcon(pm)
        _cache[key] = ic
    return ic


def logo(size=256):
    """应用 Logo：蓝色渐变圆角方块 + 白色「>_」。"""
    key = ("logo", size)
    pm = _cache.get(key)
    if pm is None:
        pm = _pm(size)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = size * 0.22
        grad = QLinearGradient(0, 0, size, size)
        grad.setColorAt(0.0, QColor("#3b82f6"))
        grad.setColorAt(1.0, QColor("#6366f1"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(QRectF(0, 0, size, size), r, r)
        pen = QPen(QColor("#ffffff"), size * 0.085)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        x0, y0 = size * 0.27, size * 0.30
        p.drawLine(QPointF(x0, y0), QPointF(x0 + size * 0.16, y0 + size * 0.19))
        p.drawLine(QPointF(x0 + size * 0.16, y0 + size * 0.19), QPointF(x0, y0 + size * 0.38))
        p.drawLine(QPointF(size * 0.52, size * 0.68), QPointF(size * 0.75, size * 0.68))
        p.end()
        _cache[key] = pm
    return pm


def app_icon():
    key = ("appicon",)
    ic = _cache.get(key)
    if ic is None:
        ic = QIcon(logo(256))
        _cache[key] = ic
    return ic


def clear_cache():
    _cache.clear()
