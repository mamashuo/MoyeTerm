# -*- coding: utf-8 -*-
"""状态栏部件：连接状态灯、自动省略的消息标签、资源监控条、日志指示器。

监控条每一项指标占一个固定宽度的槽位（标签 + 迷你仪表 + 等宽数字），
数字变化时左右相邻的内容不会位移。"""
import os
import subprocess

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPalette
from PySide6.QtWidgets import QLabel, QMenu, QSizePolicy, QToolButton, QWidget

from . import icons
from . import theme
from . import tooltip


def human_rate(b) -> str:
    """字节/秒 -> 人读速率。位数固定，不会在槽位里跳动。"""
    try:
        b = float(b)
    except (TypeError, ValueError):
        b = 0.0
    if b < 1024:
        return "%dB/s" % int(b)
    if b < 1024 * 1024:
        return "%.0fKB/s" % (b / 1024)
    if b < 1024 ** 3:
        return "%.1fMB/s" % (b / 1048576)
    return "%.1fGB/s" % (b / 1073741824)


class ElideLabel(QLabel):
    """超长自动右省略的标签；宽度跟随布局，不撑大窗口。"""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._fm = None

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, e):
        if not self.text():
            return super().paintEvent(e)
        p = QPainter(self)
        f = self.font()
        p.setFont(f)
        p.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        fm = QFontMetrics(f)
        txt = fm.elidedText(self.text(), Qt.TextElideMode.ElideRight,
                            max(10, self.width() - 8))
        p.drawText(self.rect().adjusted(4, 0, -4, 0),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, txt)


class ConnLabel(QWidget):
    """状态灯 + 文字（绿=已连接 黄=连接中 灰=未连接 红=失败）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = "未连接"
        self._led = "led_gray"
        self.setFixedHeight(20)

    def set_state(self, text, led="led_gray"):
        if text != self._text or led != self._led:
            self._text = text
            self._led = led
            self.updateGeometry()
            self.update()

    def sizeHint(self):
        fm = QFontMetrics(self.font())
        return QSize(8 + 6 + fm.horizontalAdvance(self._text) + 4, 20)

    def paintEvent(self, e):
        p = QPainter(self)
        pm = icons.dot(theme.U(self._led), 8)
        h = self.height()
        p.drawPixmap(2, (h - 8) // 2, pm)
        p.setFont(self.font())
        p.setPen(QColor(theme.U("text2")))
        p.drawText(QRectF(14, 0, self.width() - 14, h),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._text)


class LogChip(QToolButton):
    """状态栏里的「日志」指示器：当前会话在记录日志（或者记过）时才出现，跟着当前标签走。

    以前点了「记录日志」只在状态栏中间说一句路径——那一格会自动消失，窄了还被截断，
    日志文件在哪儿、怎么打开都无从下手。现在这里常驻一个入口：
      主体点一下 = 用默认程序打开日志文件；
      右边的小箭头 = 打开日志文件 / 打开文件所在的位置 / 复制文件路径 / 停止记录；
      完整的路径在悬浮提示里。
    按钮上只写文件名（logs 目录下都是日志，目录不用占地方）。"""
    sig_stop = Signal()                # 菜单里点了「停止记录」（主窗口把「记录日志」取消勾选）
    sig_message = Signal(str)          # 给状态栏的一句话

    _ITEMS = (("open", "file-text", "打开日志文件"),
              ("locate", "folder", "打开文件所在的位置"),
              ("copy", "copy", "复制文件路径"),
              ("stop", "x", "停止记录"))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("LogChip")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.setAutoRaise(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._path = None
        self._recording = False
        self._acts = {}
        self._stop_sep = None
        m = QMenu(self)
        for i, (key, icon_name, text) in enumerate(self._ITEMS):
            if key == "stop":
                self._stop_sep = m.addSeparator()
            a = m.addAction(text)
            a.setIconVisibleInMenu(True)
            a.triggered.connect(lambda _c=False, k=key: self._pick(k))
            self._acts[key] = a
        self.setMenu(m)
        self.clicked.connect(self.open_file)
        self.apply_theme()
        # 一开始就藏着。set_path(None) 看到路径没变会直接返回，不会替我们藏
        self.hide()

    def path(self):
        return self._path

    def recording(self):
        return self._recording

    def set_path(self, path, recording=True):
        """当前会话的日志文件；None = 没记过，整个指示器收起来。
        recording=False 表示已停止记录，但保留按钮方便点开查看。"""
        recording = bool(path and recording)
        if path == self._path and recording == self._recording:
            return
        self._path = path
        self._recording = recording
        self.setVisible(bool(path))
        if self._stop_sep is not None:
            self._stop_sep.setVisible(recording)
        self._acts["stop"].setVisible(recording)
        self._refresh_icon()
        if path:
            self.setText(os.path.basename(path))
            prefix = "正在记录日志" if recording else "日志（已停止）"
            self.setToolTip("%s：%s\n点这里打开文件；右边的小箭头有更多选项" % (prefix, path))

    def _refresh_icon(self):
        if self._recording:
            self.setIcon(icons.icon("record", theme.U("led_red"), 12))
        else:
            self.setIcon(icons.icon("file-text", theme.U("text2"), 12))

    def apply_theme(self):
        self._refresh_icon()
        for key, icon_name, _text in self._ITEMS:
            self._acts[key].setIcon(icons.icon(icon_name, theme.U("text2"), 16))

    # ---------- 动作 ----------
    def _pick(self, key):
        if key == "stop":
            self.sig_stop.emit()               # 不要求文件还在
        elif key == "open":
            self.open_file()
        elif key == "locate":
            self.locate_file()
        elif key == "copy":
            if self._path:
                QGuiApplication.clipboard().setText(self._path)
                # 状态栏中间那一格窄：完整路径别念了，悬浮提示和「复制文件路径」菜单里都有
                self.sig_message.emit("已复制日志路径")

    def open_file(self):
        path = self._path
        if not path:
            return
        try:
            os.startfile(path)                 # 和资源管理器里双击一个样
            self.sig_message.emit("已打开日志文件")
        except OSError as e:
            self.sig_message.emit("打不开日志文件（可能已经被删了）：%s" % e)

    def locate_file(self):
        """资源管理器打开 logs 目录，并选中这个日志文件（一目录里几十个日志时好认）。"""
        path = self._path
        if not path:
            return
        try:
            # 路径里不会有双引号（Windows 路径不允许），explorer 只认引号不认反斜杠转义
            subprocess.Popen('explorer.exe /select,"%s"' % path)
        except OSError as e:
            self.sig_message.emit("打不开资源管理器：%s" % e)


class StatsBar(QWidget):
    """资源监控条：已启动时长 + CPU / 内存 / 磁盘（带迷你仪表）+ ↓↑ 网速 + 连接数。

    磁盘占用登录时自动查一次，之后点「磁盘」那一项手动刷新。"""
    sig_click = Signal(str)              # 点了哪一项（目前只有 disk 有反应）

    KEYS = ("uptime", "cpu", "mem", "disk", "rx", "tx", "conns")
    LABELS = {"uptime": "已启动", "cpu": "CPU", "mem": "内存", "disk": "磁盘", "rx": "↓",
              "tx": "↑", "conns": "连接"}
    TIPS = {
        "uptime": "远端已开机多长时间（每 1 分钟刷新）",
        "cpu": "远端 CPU 使用率（每 1 秒刷新）",
        "mem": "远端内存使用率（每 10 秒刷新）",
        "disk": "远端根分区 / 的使用率\n登录时自动查一次；之后点这里手动刷新",
        "rx": "接收速率（全网卡合计，不含 lo）",
        "tx": "发送速率（全网卡合计，不含 lo）",
        "conns": "ESTABLISHED 状态的 TCP 连接数（每 5 秒刷新）",
    }
    BAR_W = 38

    def __init__(self, parent=None):
        super().__init__(parent)
        self._vals = dict.fromkeys(self.KEYS, None)
        self._lbl_font = QFont(self.font())
        self._val_font = QFont("Consolas")
        self._val_font.setStyleHint(QFont.StyleHint.Monospace)
        self._chips = None       # 布局缓存：[(key, x, 标签宽, 数值x, 数值宽, 数值类型)]
        self._width = 0
        self._font_key = None    # 缓存是按哪套字体量的，字体变了要重量
        self.setFixedHeight(20)
        self.setMouseTracking(True)

    # ---------- 取值 ----------
    def set_values(self, d):
        """只更新 d 里出现的项（None 表示该项本轮没刷新，保持原值）。"""
        ch = False
        for k in self.KEYS:
            v = d.get(k)
            if v is not None and v != self._vals[k]:
                self._vals[k] = v
                ch = True
        if ch:
            self.update()

    def clear(self):
        self._vals = dict.fromkeys(self.KEYS, None)
        self.update()

    def has_data(self):
        return any(v is not None for v in self._vals.values())

    # ---------- 布局 ----------
    _TMAX = {"pct": "100%", "rate": "999.9MB/s", "n": "99999", "up": "999天23时"}   # 每类数值的最宽样例
    _GAP = 8      # 仪表条与数值之间的间距

    def _measure(self):
        """算出每个槽位的位置和总宽度（纯计算）。

        chip = (key, x, 标签宽, 数值x, 数值宽, 数值类型)；带仪表的项数值x = 仪表右侧。"""
        f = self.font()
        key = (f.key(), f.pointSizeF())
        if self._chips is not None and key == self._font_key:
            return self._chips, self._width
        self._font_key = key
        self._lbl_font = QFont(f)
        self._val_font = QFont("Consolas")
        self._val_font.setStyleHint(QFont.StyleHint.Monospace)
        pt = f.pointSizeF()
        if pt <= 0:                 # 字体按像素给的时候 pointSizeF 是 -1，换算成同样的视觉大小
            pt = (f.pixelSize() * 72.0 / max(1, self.logicalDpiY())) if f.pixelSize() > 0 else 9.0
        self._val_font.setPointSizeF(pt)
        fl, fv = QFontMetrics(self._lbl_font), QFontMetrics(self._val_font)
        x = 0
        chips = []
        n = len(self.KEYS)
        for i, k in enumerate(self.KEYS):
            lw = fl.horizontalAdvance(self.LABELS[k])
            has_bar = k in ("cpu", "mem", "disk")
            kind = ("up" if k == "uptime" else "pct" if has_bar
                    else "rate" if k in ("rx", "tx") else "n")
            vw = fv.horizontalAdvance(self._TMAX[kind])
            vx = x + lw + 5 + (self.BAR_W + self._GAP if has_bar else 0)
            chips.append((k, x, lw, vx, vw, kind))
            x = vx + vw
            if i < n - 1:
                x += 11     # 分隔线 + 两侧留白
        self._chips, self._width = chips, x
        return chips, x

    def sizeHint(self):
        # 必须给出宽度：否则 QStatusBar 会把它排成 0 宽，永远收不到绘制事件
        return QSize(self._measure()[1], 20)

    def minimumSizeHint(self):
        return self.sizeHint()

    @staticmethod
    def uptime_text(sec) -> str:
        """开机秒数 -> 人读时长：满一天给「几天几小时」，不满一天给「几时几分」。位数固定。"""
        try:
            sec = int(sec)
        except (TypeError, ValueError):
            return "—"
        d, r = divmod(max(0, sec), 86400)
        h, m = divmod(r // 60, 60)
        return "%d天%d时" % (d, h) if d else "%d时%02d分" % (h, m)

    def _text(self, k, kind):
        v = self._vals.get(k)
        if v is None:
            return "—"
        if kind == "up":
            return self.uptime_text(v)
        if kind == "pct":
            return "%d%%" % v
        if kind == "rate":
            return human_rate(v)
        return "%d" % v

    @staticmethod
    def _bar_x(chip):
        """仪表左缘（= 标签右侧）；数值在 _val_x。"""
        return chip[2] + chip[1] + 5

    # ---------- 绘制 ----------
    def paintEvent(self, e):
        chips, width = self._measure()
        if width != self.width():
            self.setFixedWidth(width)
        p = QPainter(self)
        h = self.height()
        text2 = QColor(theme.U("text2"))
        text = QColor(theme.U("text"))
        dim = QColor(theme.U("disabled"))
        track = QColor(theme.U("handle"))        # 轨道用半透明，深浅主题下都看得见
        track.setAlpha(110)
        accent = QColor(theme.U("accent"))
        hot = QColor(theme.U("led_red"))
        sep = QColor(theme.U("border"))
        left_v = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for chip in chips:
            k, x, lw, vx, vw, kind = chip
            has_bar = kind == "pct"
            p.setFont(self._lbl_font)
            p.setPen(text2)
            p.drawText(QRectF(x, 0, lw, h), left_v, self.LABELS[k])
            v = self._vals.get(k)
            if has_bar:
                bx = self._bar_x(chip)
                ty = (h - 5) / 2.0
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(track)
                p.drawRoundedRect(QRectF(bx, ty, self.BAR_W, 5), 2.5, 2.5)
                if v is not None:
                    w = max(3.0, self.BAR_W * min(100.0, max(0.0, float(v))) / 100.0)
                    p.setBrush(hot if v >= 90 else accent)
                    p.drawRoundedRect(QRectF(bx, ty, w, 5), 2.5, 2.5)
            p.setFont(self._val_font)
            if v is None:
                p.setPen(dim)
            else:
                p.setPen(hot if (has_bar and v >= 90) else text)
            p.drawText(QRectF(vx, 0, vw, h), left_v, self._text(k, kind))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        for chip in chips[:-1]:
            sx = chip[3] + chip[4] + 4
            p.fillRect(sx, 4, 1, h - 8, sep)

    # ---------- 交互 ----------
    def _chip_at(self, x):
        for chip in self._measure()[0]:
            if x < chip[3] + chip[4] + 5:
                return chip[0]
        return None

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            k = self._chip_at(ev.pos().x())
            if k is not None:
                self.sig_click.emit(k)
                return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        # 「磁盘」点了才有反应：停在它上面是手形
        k = self._chip_at(ev.pos().x())
        self.setCursor(Qt.CursorShape.PointingHandCursor if k == "disk"
                       else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(ev)

    def event(self, ev):
        if ev.type() == QEvent.Type.ToolTip:
            k = self._chip_at(ev.pos().x())
            if k is not None:
                tooltip.show(self, ev.globalPos(), self.TIPS[k])
                return True
        return super().event(ev)
