# -*- coding: utf-8 -*-
"""终端查找条：浮在终端右上角的小条。

[ 查找框 ] [Aa 区分大小写] [↑ 上一个] [↓ 下一个] [第几处 / 共几处] [× 关闭]

只管界面：输入、按钮、计数。搜哪里、怎么高亮、怎么滚到命中处都在 TerminalWidget 里。
快捷键同 MobaXterm：Ctrl+Shift+F 打开，回车 / F3 / Ctrl+Shift+F3 下一个，
Shift+回车 / Shift+F3 上一个，Esc 关闭。"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QToolButton, QWidget
from . import icons
from . import theme


class _Edit(QLineEdit):
    sig_next = Signal()
    sig_prev = Signal()
    sig_escape = Signal()

    def keyPressEvent(self, e: QKeyEvent):
        k, mods = e.key(), e.modifiers()
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # 回车找下一个，Shift+回车找上一个。中文输入法组字时的回车到不了这里
            (self.sig_prev if mods & Qt.KeyboardModifier.ShiftModifier
             else self.sig_next).emit()
            return
        if k == Qt.Key.Key_Escape:
            self.sig_escape.emit()
            return
        super().keyPressEvent(e)


class FindBar(QWidget):
    sig_changed = Signal(str, bool)      # (要找的文字, 是否区分大小写)
    sig_next = Signal()
    sig_prev = Signal()
    sig_closed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("FindBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)   # 顶层 QWidget 要它才吃样式表的底色
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 4, 5, 4)
        lay.setSpacing(3)

        self.ed = _Edit(self)
        self.ed.setObjectName("FindEdit")
        self.ed.setPlaceholderText("查找全部输出")
        self.ed.setClearButtonEnabled(True)
        self.ed.setMinimumWidth(110)
        self.ed.setFixedHeight(26)
        self.b_case = self._btn("Aa", "区分大小写", checkable=True)
        self.b_prev = self._btn("chevron-up", "上一个（Shift+回车 / Shift+F3）")
        self.b_next = self._btn("chevron-down", "下一个（回车 / F3）")
        self.lbl = QLabel("0 / 0")
        self.lbl.setObjectName("FindCount")
        self.lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.b_close = self._btn("x", "关闭查找（Esc）")
        for w in (self.ed, self.b_case, self.b_prev, self.b_next, self.lbl, self.b_close):
            lay.addWidget(w)

        self.ed.textChanged.connect(lambda t: self.sig_changed.emit(
            t, self.b_case.isChecked()))
        self.b_case.toggled.connect(lambda on: self.sig_changed.emit(self.ed.text(), on))
        self.b_next.clicked.connect(self.sig_next)
        self.b_prev.clicked.connect(self.sig_prev)
        self.ed.sig_next.connect(self.sig_next)
        self.ed.sig_prev.connect(self.sig_prev)
        self.ed.sig_escape.connect(self.sig_closed)
        self.b_close.clicked.connect(self.sig_closed)
        self.apply_theme()

    def _btn(self, what, tip, checkable=False):
        b = QToolButton()
        b.setObjectName("FindBtn")
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFixedSize(26, 26)
        if checkable:
            b.setCheckable(True)
        if len(what) == 1:                # 单字符的是文字按钮（Aa）
            b.setText(what)
            b._glyph = None
        else:
            b._glyph = what
        return b

    # ---------- 主题 ----------
    def apply_theme(self):
        u = theme.U
        self.setStyleSheet(
            "QWidget#FindBar { background: %(panel)s; border: 1px solid %(border)s;"
            " border-radius: 6px; }"
            "QLineEdit#FindEdit { background: %(input_bg)s; color: %(text)s;"
            " border: 1px solid %(handle)s; border-radius: 4px; padding: 0 6px;"
            " selection-background-color: %(accent)s; }"
            "QLineEdit#FindEdit:focus { border-color: %(accent)s; }"
            "QToolButton#FindBtn { border: none; border-radius: 4px; background: transparent;"
            " padding: 0; color: %(text2)s; font-weight: bold; }"
            "QToolButton#FindBtn:hover { background: %(hover)s; color: %(text)s; }"
            "QToolButton#FindBtn:checked { background: %(checked)s; color: %(accent_fg)s; }"
            "QLabel#FindCount { color: %(text2)s; padding: 0 5px; }"
            % {k: u(k) for k in ("panel", "border", "input_bg", "text", "handle", "accent",
                                 "text2", "hover", "checked", "accent_fg")})
        for b in (self.b_prev, self.b_next, self.b_close):
            if b._glyph:
                b.setIcon(icons.icon(b._glyph, u("text2"), 15, 2.2))

    # ---------- 对外 ----------
    def start(self):
        """打开时的样子：输入框拿到焦点，里头原来的文字全选，直接打字就换成新的。"""
        self.ed.setFocus()
        self.ed.selectAll()

    def query(self) -> str:
        return self.ed.text()

    def set_count(self, i, n):
        """计数：第 i 处 / 共 n 处。一处都没有时显示「无匹配」。"""
        if n:
            self.lbl.setText("%d / %d" % (i, n))
            self.lbl.setStyleSheet("color:%s; padding:0 5px;" % theme.U("text2"))
        else:
            self.lbl.setText("无匹配" if self.ed.text() else "0 / 0")
            self.lbl.setStyleSheet("color:%s; padding:0 5px;"
                                   % theme.U("led_red" if self.ed.text() else "text2"))
