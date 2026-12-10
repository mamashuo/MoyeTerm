# -*- coding: utf-8 -*-
"""左侧会话管理栏（MobaXterm 风格）：快速连接、搜索、两行式会话列表、右键管理。

条目用自绘委托：协议图标 + 名称 + 地址副标题，选中时浅色底 + 左侧强调条，
已打开的会话右侧亮一个小圆点。样式表由 MainWindow 按当前主题套 make_side_qss()。
"""
from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QPushButton,
                               QStyle, QStyledItemDelegate, QToolButton,
                               QVBoxLayout, QWidget)

from . import icons
from . import protocols
from . import theme

ROLE_REC = Qt.ItemDataRole.UserRole          # 会话记录
ROLE_SUB = Qt.ItemDataRole.UserRole + 1      # 副标题 user@host:port（别的协议带 scheme）
ROLE_KEY = Qt.ItemDataRole.UserRole + 2      # 匹配「已打开」用的键
ROLE_OPEN = Qt.ItemDataRole.UserRole + 3     # 是否已在标签页里打开
ROLE_PROTO = Qt.ItemDataRole.UserRole + 4    # 协议（决定图标）


class _SessionDelegate(QStyledItemDelegate):
    ROW_H = 48

    def __init__(self, sidebar):
        super().__init__(sidebar.listw)
        self._sb = sidebar

    def sizeHint(self, option, index):
        return QSize(200, self.ROW_H)

    def paint(self, p, option, idx):
        r = option.rect
        row = idx.row()
        sel = bool(option.state & QStyle.StateFlag.State_Selected)
        hov = (not sel) and self._sb._hover_row == row
        inner = r.adjusted(4, 2, -4, -2)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        if sel or hov:
            p.setBrush(QColor(theme.S("sel" if sel else "hover")))
            p.drawRoundedRect(QRectF(inner), 6, 6)
        if sel:
            p.setBrush(QColor(theme.S("accent")))
            p.drawRoundedRect(QRectF(inner.left() + 1, inner.top() + 11, 3.0,
                                    inner.height() - 22), 1.5, 1.5)

        # 图标：按协议换（显示器 / >_ / 文件夹 / 一来一回）
        glyph = protocols.protocol_glyph(idx.data(ROLE_PROTO) or "ssh")
        pm = icons.svg_pixmap(glyph, theme.S("accent") if sel else theme.S("dim"), 18)
        dsize = pm.deviceIndependentSize()
        ix, iy = inner.left() + 14, inner.center().y() - dsize.height() / 2
        p.drawPixmap(QPointF(ix, iy), pm)

        name = idx.data(Qt.ItemDataRole.DisplayRole) or ""
        sub = idx.data(ROLE_SUB) or ""
        tx = ix + dsize.width() + 10
        opened = bool(idx.data(ROLE_OPEN))
        right = inner.right() - (22 if opened else 10)
        if right - tx < 24:
            return

        f = QFont(option.font)
        f.setBold(True)
        fm = QFontMetrics(f)
        p.setFont(f)
        p.setPen(theme.S("sel_text" if sel else "fg"))
        p.drawText(QRectF(tx, inner.top() + 7, right - tx, 18),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(name, Qt.TextElideMode.ElideRight, int(right - tx)))

        f.setBold(False)
        f.setPointSizeF(max(7.5, f.pointSizeF() - 1.5))
        fm = QFontMetrics(f)
        p.setFont(f)
        p.setPen(QColor(theme.S("dim")))
        p.drawText(QRectF(tx, inner.top() + 25, right - tx, 16),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(sub, Qt.TextElideMode.ElideMiddle, int(right - tx)))

        if opened:
            dot = icons.dot(theme.S("accent"), 8)
            ds = dot.deviceIndependentSize()
            p.drawPixmap(QPointF(inner.right() - ds.width() - 10,
                                 inner.center().y() - ds.height() / 2), dot)


class SessionSidebar(QWidget):
    sig_connect = Signal(dict)
    sig_quick = Signal(dict, dict)      # (会话记录, 运行时口令)
    sig_status = Signal(str)            # 快速连接框认不出地址时给状态栏的一句话
    sig_new = Signal()
    sig_edit = Signal(dict)
    sig_duplicate = Signal(dict)
    sig_delete = Signal(dict)
    sig_fold_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SideBar")
        self.setMinimumWidth(214)
        self.setMaximumWidth(380)
        self._store = None
        self._hover_row = -1
        self._opened = set()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(7)

        head = QHBoxLayout()
        head.setSpacing(4)
        title = QLabel("会话")
        title.setObjectName("SideHeader")
        self.b_add = self._tool("plus", "新建会话（Ctrl+N）", self.sig_new.emit)
        self.b_fold = self._tool("chevrons-left", "收起会话栏（Ctrl+Shift+B）",
                                 lambda: self.sig_fold_requested.emit())
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self.b_add)
        head.addWidget(self.b_fold)
        lay.addLayout(head)

        self.quick = QLineEdit()
        self.quick.setObjectName("SideQuick")
        self.quick.setPlaceholderText("快速连接  user@host:port 或 ftp://… telnet://… COM3")
        self.quick.returnPressed.connect(self._quick_go)
        self._quick_act = None
        lay.addWidget(self.quick)

        self.search = QLineEdit()
        self.search.setObjectName("SideSearch")
        self.search.setPlaceholderText("搜索会话…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self._search_act = None
        lay.addWidget(self.search)

        self.lbl = QLabel("")
        self.lbl.setObjectName("SideTitle")
        lay.addWidget(self.lbl)

        self.listw = QListWidget()
        self.listw.setObjectName("SideList")
        self.listw.setItemDelegate(_SessionDelegate(self))
        self.listw.setMouseTracking(True)
        self.listw.setUniformItemSizes(True)
        self.listw.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.listw.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.listw.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.listw.itemDoubleClicked.connect(
            lambda it: self.sig_connect.emit(it.data(ROLE_REC)))
        self.listw.entered.connect(self._on_entered)
        self.listw.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.listw.customContextMenuRequested.connect(self._menu)
        self.listw.viewport().installEventFilter(self)
        lay.addWidget(self.listw, 1)

        self.b_new = QPushButton(" 新建会话")
        self.b_new.setObjectName("SideNew")
        self.b_new.setIconSize(QSize(16, 16))
        self.b_new.clicked.connect(self.sig_new.emit)
        lay.addWidget(self.b_new)
        self.apply_theme()

    # ---------- 小工具 ----------
    def _tool(self, name, tip, slot):
        b = QToolButton()
        b.setObjectName("SideIcon")
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFixedSize(26, 26)
        b._icon_name = name
        b.clicked.connect(slot)
        return b

    def apply_theme(self):
        dim = theme.S("dim")
        self.b_add.setIcon(icons.icon("plus", dim, 16))
        self.b_fold.setIcon(icons.icon("chevrons-left", dim, 16))
        self.b_new.setIcon(icons.icon("plus", "#ffffff", 16))
        for box, name, act_attr in ((self.quick, "link", "_quick_act"),
                                    (self.search, "search", "_search_act")):
            old = getattr(self, act_attr)
            if old is not None:
                box.removeAction(old)
            a = box.addAction(icons.icon(name, dim, 15),
                              QLineEdit.ActionPosition.LeadingPosition)
            setattr(self, act_attr, a)
        if self.listw.itemDelegate() is not None:
            self.listw.viewport().update()

    # ---------- 悬停 ----------
    def _on_entered(self, idx):
        self._set_hover(idx.row() if idx.isValid() else -1)

    def _set_hover(self, row):
        if row == self._hover_row:
            return
        old, self._hover_row = self._hover_row, row
        for r in (old, row):
            if r >= 0:
                self.listw.viewport().update(self.listw.visualItemRect(self.listw.item(r)))

    def eventFilter(self, obj, ev):
        if obj is self.listw.viewport() and ev.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
            self._set_hover(-1)
        return super().eventFilter(obj, ev)

    # ---------- 数据 ----------
    def set_store(self, store):
        self._store = store
        self.reload()

    def set_opened(self, keys):
        """keys: 已在标签页里打开的会话键（user@host:port）。"""
        keys = set(keys or ())
        if keys == self._opened:
            return
        self._opened = keys
        for i in range(self.listw.count()):
            it = self.listw.item(i)
            it.setData(ROLE_OPEN, it.data(ROLE_KEY) in keys)
        self.listw.viewport().update()

    def reload(self):
        self._hover_row = -1
        self.listw.clear()
        if not self._store:
            return
        recs = self._store.all()
        kw = self.search.text().strip().lower()
        shown = 0
        for r in recs:
            text = "%s" % r.get("name", r.get("host"))
            sub = protocols.label_of(r)
            if kw and kw not in text.lower() and kw not in sub.lower():
                continue
            it = QListWidgetItem()
            it.setData(Qt.ItemDataRole.DisplayRole, text)
            it.setData(ROLE_SUB, sub)
            it.setData(ROLE_REC, r)
            it.setData(ROLE_KEY, sub)
            it.setData(ROLE_PROTO, protocols.of(r))
            it.setData(ROLE_OPEN, sub in self._opened)
            it.setToolTip("%s\n%s" % (text, sub))
            self.listw.addItem(it)
            shown += 1
        total = len(recs)
        if not total:
            self.lbl.setText("还没有保存的会话")
        elif kw:
            self.lbl.setText("匹配 %d / %d 个会话" % (shown, total))
        else:
            self.lbl.setText("%d 个会话" % total)

    def _filter(self, _kw):
        self.reload()

    def _quick_go(self):
        text = self.quick.text().strip()
        r = protocols.parse_quick(text)
        if not r:
            if text:
                self.sig_status.emit(
                    "认不出这个地址：%s（可写 user@host:port、ftp://user@host、telnet://host:端口 或 COM3）"
                    % text)
            return
        rec, runtime = r
        self.sig_quick.emit(rec, runtime)
        self.quick.clear()

    def connect_current(self):
        it = self.listw.currentItem()
        if it is not None:
            self.sig_connect.emit(it.data(ROLE_REC))

    def _menu(self, pos):
        from PySide6.QtGui import QGuiApplication
        it = self.listw.itemAt(pos)
        if it is None:
            m = QMenu(self)
            a = m.addAction(icons.icon("plus", theme.U("text2"), 16), "新建会话…")
            if m.exec(self.listw.mapToGlobal(pos)) is a:
                self.sig_new.emit()
            return
        rec = it.data(ROLE_REC)
        sub = protocols.label_of(rec)
        m = QMenu(self)
        a_c = m.addAction(icons.icon("link", theme.U("text2"), 16), "连接")
        m.addSeparator()
        a_e = m.addAction(icons.icon("edit", theme.U("text2"), 16), "编辑…")
        a_k = m.addAction("复制连接地址（%s）" % sub)
        a_d = m.addAction(icons.icon("copy", theme.U("text2"), 16), "复制会话")
        a_x = m.addAction(icons.icon("trash", theme.U("text2"), 16), "删除")
        act = m.exec(self.listw.mapToGlobal(pos))
        if act is a_c:
            self.sig_connect.emit(rec)
        elif act is a_e:
            self.sig_edit.emit(rec)
        elif act is a_k:
            QGuiApplication.clipboard().setText(sub)
        elif act is a_d:
            self.sig_duplicate.emit(rec)
        elif act is a_x:
            self.sig_delete.emit(rec)
