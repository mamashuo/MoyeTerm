# -*- coding: utf-8 -*-
"""统一的悬浮提示：小圆角矩形。

Qt 自带的 QToolTip 在这里显得笨重——系统边框和样式表内边距叠起来，上下各留 10px，
而且圆角做不干净。这里自己画一个：装一个全局事件过滤器截下 ToolTip 事件，凡是控件
自己设了 toolTip() 的（菜单项、标签页、列表项也算）都走它。浅色主题白底深字，
夜间深底浅字。

用法：tooltip.install(app)；要自己弹提示的地方调 tooltip.show(控件, 全局坐标, 文字)。"""
import re

from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QCursor, QFontMetrics, QGuiApplication, QPainter, QPen)
from PySide6.QtWidgets import QAbstractItemView, QMenu, QTabBar, QWidget

from . import theme

_PAD_X, _PAD_Y = 8, 4          # 文字四周的留白
_RADIUS = 6                    # 圆角
_SHADOW = 5                    # 投影占的边（窗口比提示框本身各大这么多）
_MAX_TEXT_W = 420              # 单行最宽，超了折行
_HIDE_MS = 12000               # 多久没动静自动消失
# 看着像带标签 / 实体的富文本（PySide6 里没有 mightBeRichText，自己认个大概）
_RX_RICH = re.compile(r"</?[A-Za-z][^>]*>|&[A-Za-z#0-9]+;")


def _wrap(fm: QFontMetrics, line: str, maxw: int):
    """一行文字按宽度折成几行。西文词尽量不在中间断开（退回上一个空格，退得太远就不退，
    长路径 / 长网址照样硬切）；中文这类没有空格的按字折。"""
    out = []
    while fm.horizontalAdvance(line) > maxw:
        cut, acc = 0, 0
        for ch in line:
            acc += fm.horizontalAdvance(ch)
            if acc > maxw:
                break
            cut += 1
        if 0 < cut < len(line) and line[cut] != " ":
            sp = line.rfind(" ", 0, cut)
            if sp > cut * 0.6:
                cut = sp
        if cut == 0:
            cut = 1
        out.append(line[:cut].rstrip())
        line = line[cut:].lstrip()
        if not line:
            break
    out.append(line)
    return out


class _TipWindow(QWidget):
    def __init__(self):
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.anchor = None         # 提示是挂在哪个控件上的
        self.text = ""
        self._lines = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    # ---------- 尺寸 ----------
    def _relayout(self, text):
        self.text = text
        fm = QFontMetrics(self.font())
        self._lines = []
        for ln in text.split("\n"):
            self._lines.extend(_wrap(fm, ln, _MAX_TEXT_W) if ln else [""])
        w = max(fm.horizontalAdvance(ln) for ln in self._lines)
        lh = fm.height()
        self.resize(w + _PAD_X * 2 + _SHADOW * 2,
                    lh * len(self._lines) + _PAD_Y * 2 + _SHADOW * 2)

    # ---------- 弹出 ----------
    def popup(self, text, anchor, gpos: QPoint):
        self._relayout(text)
        self.anchor = anchor
        scr = None
        if anchor is not None:
            try:
                scr = anchor.screen()
            except Exception:
                scr = None
        if scr is None:
            scr = QGuiApplication.screenAt(gpos) or QGuiApplication.primaryScreen()
        avail = scr.availableGeometry()
        w, h = self.width() - _SHADOW * 2, self.height() - _SHADOW * 2
        p = QPoint(gpos.x() + 2, gpos.y() + 22)      # 鼠标右下方一点
        if p.x() + w > avail.right():
            p.setX(gpos.x() - w - 2)
        if p.y() + h > avail.bottom():
            p.setY(gpos.y() - h - 20)
        p.setX(max(avail.left(), min(p.x(), avail.right() - w)))
        p.setY(max(avail.top(), min(p.y(), avail.bottom() - h)))
        self.move(p - QPoint(_SHADOW, _SHADOW))
        self.show()
        self._timer.start(_HIDE_MS)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        s = _SHADOW
        r = QRectF(s, s, self.width() - s * 2, self.height() - s * 2)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(s, 0, -1):                    # 几层渐淡的圆角矩形叠出柔和投影
            p.setBrush(QColor(0, 0, 0, 16 // i))
            p.drawRoundedRect(r.adjusted(-i, -i + 1, i, i + 1), _RADIUS + i, _RADIUS + i)
        p.setBrush(QColor(theme.U("tip_bg")))
        p.setPen(QPen(QColor(theme.U("tip_border")), 1.0))
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), _RADIUS, _RADIUS)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setPen(QColor(theme.U("tip_fg")))
        fm = QFontMetrics(self.font())
        lh = fm.height()
        left = int(Qt.AlignmentFlag.AlignLeft) | int(Qt.AlignmentFlag.AlignVCenter)
        x, y = s + _PAD_X, s + _PAD_Y
        for i, ln in enumerate(self._lines):
            p.drawText(QRectF(x, y + i * lh, self.width() - x - s - _PAD_X, lh), left, ln)


_tip = None      # 全局唯一的那个提示窗
_filter = None   # app 上装的过滤器


def _text_for(obj, ev):
    """ToolTip 事件落在 obj 的 ev.pos() 上：该显示什么文字。"""
    if isinstance(obj, QMenu):
        a = obj.actionAt(ev.pos())
        return a.toolTip() if a is not None else ""
    if isinstance(obj, QTabBar):
        i = obj.tabAt(ev.pos())
        return obj.tabToolTip(i) if i >= 0 else ""
    if isinstance(obj, QAbstractItemView):
        idx = obj.indexAt(ev.pos())
        return (idx.data(Qt.ItemDataRole.ToolTipRole) or "") if idx.isValid() else ""
    if isinstance(obj, QWidget):
        # 列表的视口收到事件：交回列表本身去取项上的提示
        host = obj.parentWidget()
        if isinstance(host, QAbstractItemView) and host.viewport() is obj:
            return _text_for(host, ev)
        return obj.toolTip() or ""
    return ""


def _window():
    """全局唯一的那个提示窗。程序退出阶段它的 C++ 对象可能已经先一步销毁（事件过滤器
    这时还会被调用）：探一下，没了就把引用清掉。"""
    global _tip
    if _tip is None:
        return None
    try:
        _tip.objectName()
    except RuntimeError:
        _tip = None
    return _tip


def _shown():
    """正在显示着的提示窗；没显示返回 None。"""
    tip = _window()
    return tip if (tip is not None and tip.isVisible()) else None


class _TipFilter(QObject):
    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.Type.ToolTip:
            text = _text_for(obj, ev)
            shown = _shown()
            if not text:
                # 这里没有提示文字：同一个控件上还挂着我们的提示（鼠标从有提示的项挪到了
                # 没提示的项）就收起来，其余交给 Qt 照常往父控件找
                if shown is not None and shown.anchor is obj:
                    shown.hide()
                return False
            try:
                gpos = ev.globalPos()
            except AttributeError:
                return False
            if _RX_RICH.search(text):
                return False               # 带格式的提示交给 Qt 自带的 QToolTip
            show(obj, gpos, text)
            return True
        if _shown() is not None:
            gone = (t in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress,
                          QEvent.Type.Wheel, QEvent.Type.ApplicationDeactivate,
                          QEvent.Type.ApplicationStateChange)
                    or (t == QEvent.Type.MouseMove and bool(ev.buttons()))
                    or (t == QEvent.Type.Hide and obj is _tip.anchor))
            if not gone and t == QEvent.Type.MouseMove:
                # 鼠标已经挪出了提示所挂的控件：收起来
                a = _tip.anchor
                try:
                    inside = (isinstance(a, QWidget)
                              and a.rect().contains(a.mapFromGlobal(QCursor.pos())))
                except RuntimeError:
                    inside = False
                gone = not inside
            if gone:
                _tip.hide()
        return False


def show(anchor, gpos: QPoint, text: str):
    """在 gpos（全局坐标）旁边弹出提示。anchor 是提示所挂的控件（用来判断屏幕和何时消失），
    可以是 None。同样一段文字正在显示时不重复弹出。"""
    global _tip
    if not text:
        hide()
        return
    if _window() is None:
        _tip = _TipWindow()
    elif _tip.isVisible():
        if _tip.text == text and _tip.anchor is anchor:
            return
        _tip.hide()
    _tip.popup(text, anchor, QPoint(gpos))


def hide():
    shown = _shown()
    if shown is not None:
        shown.hide()


def refresh():
    """主题切换后调用：还显示着的提示按新配色重画。"""
    shown = _shown()
    if shown is not None:
        shown.update()


def install(app):
    global _filter
    if _filter is None:
        _filter = _TipFilter(app)
        app.installEventFilter(_filter)
