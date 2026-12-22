# -*- coding: utf-8 -*-
"""SFTP 浏览器：目录浏览、上传/下载、增删改名、拖入上传、双击编辑自动回传。

切换目录的响应速度靠这几件事保证：
  * 目录列表走会话里常驻的 SFTP 浏览通道（ssh_session.browse_sftp），
    不再每切一次目录就重开通道；
  * 结果整批一次性填进模型（关更新 + 关动态排序），不再逐格 setItem 触发
    「每插一格就重排一次 + 重算一次列宽」；
  * 列宽固定（名称列自适应，其余按字宽算死），不随内容抖动；
  * 每次切目录带序号，过期的结果直接丢弃，快速连点不会串目录；
  * 最近访问过的目录留缓存，回退/前进先秒出缓存，再后台静默刷新。
"""
import os
import posixpath
import stat as statmod
import time
from collections import OrderedDict

from PySide6.QtCore import (QItemSelectionModel, QObject, QSortFilterProxyModel,
                            QSize, Qt, QTimer, Signal)
from PySide6.QtGui import (QFont, QFontMetrics, QKeySequence, QShortcut, QStandardItem,
                           QStandardItemModel)
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QMenu, QMessageBox, QProgressBar, QProgressDialog,
                               QStackedWidget, QStyle, QToolButton, QTreeView,
                               QVBoxLayout, QWidget)

from . import icons
from . import session_store
from . import theme
from .ssh_session import run_async
from .statusbar import ElideLabel
from .transfer import TransferManager, human_size, natkey

ROLE_PATH = Qt.ItemDataRole.UserRole + 1
ROLE_ISDIR = Qt.ItemDataRole.UserRole + 2
ROLE_SIZE = Qt.ItemDataRole.UserRole + 3
ROLE_MTIME = Qt.ItemDataRole.UserRole + 4

_COL_NAME, _COL_SIZE, _COL_PERM, _COL_OWNER, _COL_MTIME = 0, 1, 2, 3, 4

_TYPE_CHARS = ((statmod.S_ISDIR, "d"), (statmod.S_ISLNK, "l"), (statmod.S_ISCHR, "c"),
               (statmod.S_ISBLK, "b"), (statmod.S_ISFIFO, "p"), (statmod.S_ISSOCK, "s"))


def _type_char(mode):
    for test, ch in _TYPE_CHARS:
        if test(mode):
            return ch
    return "-"


def _perm_str(mode):
    """权限位 -> ls -l 那样的十个字符（drwxr-xr-x），带 setuid / setgid / 粘滞位。"""
    bits = _type_char(mode)
    for shift, special in ((6, statmod.S_ISUID), (3, statmod.S_ISGID), (0, statmod.S_ISVTX)):
        v = (mode >> shift) & 7
        x = "x" if v & 1 else "-"
        if mode & special:
            if special == statmod.S_ISVTX:
                x = "t" if x == "x" else "T"
            else:
                x = "s" if x == "x" else "S"
        bits += ("r" if v & 4 else "-") + ("w" if v & 2 else "-") + x
    return bits


def _perm_text(e):
    """权限列。权限位是真的才显示：FTP 适配器在没有列表权限信息的条目上补的假权限位
    （mode_real=False）不拿出来冒充。"""
    mode = e.st_mode or 0
    return _perm_str(mode) if getattr(e, "mode_real", True) else "—"


def _owner_text(e):
    """属主列：用户名 > 数字 uid；都没有显示 —。"""
    name = getattr(e, "owner", None)
    if name:
        return name
    uid = getattr(e, "st_uid", None)
    return str(uid) if uid is not None else "—"


def _owner_tip(e):
    """属主格子的悬浮提示：属主和组的名字，名字后面跟数字 id。"""
    owner, group = getattr(e, "owner", None), getattr(e, "group", None)
    uid, gid = getattr(e, "st_uid", None), getattr(e, "st_gid", None)
    if not owner and not group and uid is None and gid is None:
        return ""
    user = owner or (str(uid) if uid is not None else "?")
    grp = group or (str(gid) if gid is not None else "?")
    return "属主 %s%s · 组 %s%s" % (
        user, "（uid %s）" % uid if owner and uid is not None else "",
        grp, "（gid %s）" % gid if group and gid is not None else "")


def _mtime_str(ts):
    try:
        fmt = "%m-%d %H:%M" if time.localtime(ts).tm_year == time.localtime().tm_year \
            else "%Y-%m-%d"
        return time.strftime(fmt, time.localtime(ts))
    except Exception:
        return "-"


def _friendly(e):
    return str(e) or e.__class__.__name__


class _SortProxy(QSortFilterProxyModel):
    """直通代理：点表头排序时由面板在 Python 里排好再整批重填。

    不用 QSortFilterProxyModel 自己的排序——它每比较一次都要回调 Python 的
    lessThan，几千行的目录会卡上好几秒。"""

    def __init__(self, panel):
        super().__init__(panel)
        self._panel = panel

    def sort(self, column, order):
        self._panel._on_sort(column, order)

    def lessThan(self, left, right):   # 不走逐比较排序
        return False


class _StretchHeader(QHeaderView):
    """文件列表的表头：「名称」列默认占满剩余宽度，但它和其他列一样能拖。

    Qt 的「占满剩余宽度」（Stretch）列不响应拖拽——鼠标落在它的分界线上，基类认为
    这一列不可调，光标是普通箭头，怎么拖都没反应。这里在按下时判断：落在名称列
    右边界的热区里（热区半宽和基类自己用的一致），就先把这一列换成手动模式（宽度
    保持当前值），再交给基类照常拖，拖动的就是名称列。只是点了一下没拖，松开时
    换回占满；拖窄以后右边会留出空白，双击它的分界线恢复占满。"""

    def __init__(self, stretch_col, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._stretch_col = stretch_col
        self._switched_size = None     # 这次按下把占满列换成了手动模式：记下当时的宽度
        self._own_cursor = False       # 表头视口上的左右箭头光标是不是我们自己设的
        # 换表头不会带上 QTreeView 自带表头的几项默认值（实测有 5 处不同），照抄过来
        self.setSectionsMovable(True)
        self.setFirstSectionMovable(False)
        self.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.setStretchLastSection(True)
        self.setVisible(True)

    def _near_edge(self, pos):
        """pos 是否落在占满那一列右边界的热区里。"""
        c = self._stretch_col
        if c < 0 or c >= self.count() or self.isSectionHidden(c):
            return False
        edge = self.sectionViewportPosition(c) + self.sectionSize(c)
        margin = max(2, self.style().pixelMetric(QStyle.PixelMetric.PM_HeaderMargin) // 2)
        return abs(pos.x() - edge) <= margin

    def _stretching(self):
        return self.sectionResizeMode(self._stretch_col) == QHeaderView.ResizeMode.Stretch

    def mousePressEvent(self, e):
        if (e.button() == Qt.MouseButton.LeftButton and self._stretching()
                and self._near_edge(e.position().toPoint())):
            c = self._stretch_col
            self._switched_size = self.sectionSize(c)
            self.setSectionResizeMode(c, QHeaderView.ResizeMode.Interactive)
            self.resizeSection(c, self._switched_size)
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if (self._switched_size is not None
                and self.sectionSize(self._stretch_col) == self._switched_size):
            # 按在热区里但没拖动：别因为点了一下就让名称列失去占满
            self.setSectionResizeMode(self._stretch_col, QHeaderView.ResizeMode.Stretch)
        self._switched_size = None

    def mouseMoveEvent(self, e):
        on_edge = (e.buttons() == Qt.MouseButton.NoButton and self._stretching()
                   and self._near_edge(e.position().toPoint()))
        if self._own_cursor and not on_edge:
            # 上次的光标是我们自己设的，基类不会替我们收回：离开分界线时先撤掉，
            # 再让基类按新位置决定（落到别的列的分界线上它会给自己的左右箭头）
            self._own_cursor = False
            self.viewport().unsetCursor()
        super().mouseMoveEvent(e)
        if on_edge:
            # 基类认为占满列不可调，不给左右箭头光标；这里补上，让人看得出这里能拖
            self._own_cursor = True
            self.viewport().setCursor(Qt.CursorShape.SplitHCursor)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._near_edge(e.position().toPoint()):
            # 双击名称列的分界线：恢复占满剩余宽度
            self._switched_size = None
            self.setSectionResizeMode(self._stretch_col, QHeaderView.ResizeMode.Stretch)
            e.accept()
            return
        super().mouseDoubleClickEvent(e)


class _SftpView(QTreeView):
    """QTreeView 子类：拖拽事件必须靠子类虚函数才能生效。"""

    def __init__(self, panel, parent=None):
        super().__init__(parent)
        self._panel = panel
        self.setAcceptDrops(True)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.setDropAction(Qt.DropAction.CopyAction)
            e.accept()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.setDropAction(Qt.DropAction.CopyAction)
            e.accept()
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        super().dragLeaveEvent(e)

    def dropEvent(self, e):
        self._panel.handle_drop(e)

    def keyPressEvent(self, e):
        key, mods = e.key(), e.modifiers()
        if key == Qt.Key.Key_Delete:
            self._panel.delete_selected()
            e.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            idx = self.currentIndex()
            if idx.isValid():
                self._panel.activate_index(idx)
            e.accept()
            return
        if key == Qt.Key.Key_Backspace and not (mods & Qt.KeyboardModifier.AltModifier):
            self._panel.go_parent()
            e.accept()
            return
        super().keyPressEvent(e)


class _DelSignals(QObject):
    prog = Signal(int, int, str)      # (已完成文件数, 总文件数, 当前文件名)


class SftpPanel(QWidget):
    sig_status = Signal(str)          # -> 主窗口状态栏
    CACHE_TTL = 2.0                   # 秒：这个时间内的缓存直接用，不再请求
    CACHE_MAX = 80

    # 这一套面板远程、本地通用（本地文件面板见 local_panel.LocalPanel）：
    # 下面这些是会变的部分——路径的写法、什么算根目录、界面上的词
    ROOT = "/"                        # 最上一层的目录
    HINT = "连接后自动打开远程目录"
    HINT_OFF = "连接已断开 —— 重新连接后回到这个目录（在终端里按 R，或点「重新连接」）"
    RESTORE_LAST = True               # 重连后回到断开前所在的目录（本地终端跟着 shell 走，关掉）
    TEXT = {
        "path_ph": "远程路径，回车跳转", "root_tip": "回到根目录 /",
        "up_files": "上传文件到此…", "up_dir": "上传文件夹到此…", "copy_to": "下载…",
        "edit": "编辑（保存后自动回传）", "copy_path": "复制远程路径",
        "pick_up": "选择要上传的文件", "pick_updir": "选择要上传的文件夹",
        "enq_up": "已加入 %d 个上传任务", "drop": "已加入 %d 个上传任务 → %s",
        "updir": "上传文件夹：已加入 %d 个文件", "down_to": "下载到哪个目录",
        "save_as": "保存到", "downdir": "下载文件夹：已加入 %d 个文件",
        "walk_fail": "遍历远程目录失败：%s",
    }

    def __init__(self, session, manager: TransferManager, settings=None, parent=None,
                 label="SFTP"):
        """label：文件面板背后的协议名（SFTP / FTP），出现在状态栏的报错前面。"""
        super().__init__(parent)
        self.session = session
        self.manager = manager
        self.settings = settings
        self.label = label
        self.cwd = self.ROOT
        self._entries = None
        self._sig = None
        self._edit_watch = {}     # remote_path -> dict(local, mtime, timer)
        self._tx_ids = set()      # 入队过的上传任务 id（用于完成时自动刷新）
        self._cache = OrderedDict()   # path -> (取回时间, entries)
        self._seq = 0             # 导航序号：旧请求的回调一律丢弃
        self._pending = None      # 正在读取的目录
        self._asked = False       # 这次连上之后已经发起过导航（哪怕面板自己还没发现连上）
        self._target = self.ROOT  # 用户要去的目录（结果回来只认它；cwd 是已显示的）
        self._col, self._desc = _COL_NAME, False
        self._had_listing = False # 列出过目录：重连后回到断开前所在的目录，而不是登录目录
        self._icon_buttons = []
        self.manager.sig_enqueued.connect(self._on_tx_enqueued)
        self._build_ui()
        self._conn_timer = QTimer(self)
        self._conn_timer.setInterval(400)
        self._conn_timer.timeout.connect(self._poll_connected)
        self._conn_timer.start()
        self._tx_timer = QTimer(self)
        self._tx_timer.setInterval(300)
        self._tx_timer.timeout.connect(self._poll_transfers)
        self._tx_timer.start()
        self._load_timer = QTimer(self)
        self._load_timer.setSingleShot(True)
        self._load_timer.setInterval(160)       # 读得快就不闪「读取中」
        self._load_timer.timeout.connect(self._show_loading)

    # ---------- UI ----------
    def _tool(self, name, tip, slot=None, checkable=False):
        b = QToolButton()
        b.setObjectName("Flat")
        b.setIcon(icons.icon(name, theme.U("text2"), 16))
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFixedSize(26, 26)
        if checkable:
            b.setCheckable(True)
        if slot is not None:
            b.clicked.connect(slot)
        self._icon_buttons.append([b, name])
        return b

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        bar = QHBoxLayout()
        bar.setContentsMargins(6, 6, 6, 6)
        bar.setSpacing(4)
        self.b_up = self._tool("up-level", "上级目录（Backspace）",
                               lambda: self.go_parent())
        self.b_root = self._tool("root", self.TEXT["root_tip"], lambda: self.cd(self.root_path()))
        self.b_home = self._tool("home", "回到登录目录", self.cd_home)
        self.path_edit = QLineEdit()
        self.path_edit.setObjectName("PathEdit")
        self.path_edit.setPlaceholderText(self.TEXT["path_ph"])
        self.path_edit.returnPressed.connect(
            lambda: self.cd(self.path_edit.text().strip() or self.ROOT))
        self.b_refresh = self._tool("refresh", "刷新（F5）",
                                    lambda: self.cd(self.cwd, force=True))
        # 隐藏文件（. 开头的）永远显示，没有开关：服务器上有什么就列什么
        for w in (self.b_up, self.b_root, self.b_home):
            bar.addWidget(w)
        bar.addWidget(self.path_edit, 1)
        bar.addWidget(self.b_refresh)
        lay.addLayout(bar)

        self.model = QStandardItemModel(0, 5, self)
        self.model.setHorizontalHeaderLabels(["名称", "大小", "权限", "属主", "修改时间"])
        self.proxy = _SortProxy(self)
        self.proxy.setDynamicSortFilter(False)
        self.proxy.setSourceModel(self.model)
        self.stack = QStackedWidget()
        self.view = _SftpView(self)
        self.view.setHeader(_StretchHeader(_COL_NAME))   # 名称列能拖的表头（必须在挂模型之前换）
        self.view.setModel(self.proxy)
        self.view.setRootIsDecorated(False)
        self.view.setItemsExpandable(False)
        self.view.setIndentation(0)
        self.view.setUniformRowHeights(True)
        self.view.setAlternatingRowColors(True)
        self.view.setAllColumnsShowFocus(True)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setIconSize(QSize(16, 16))
        self.view.setMouseTracking(True)
        self.view.doubleClicked.connect(self.activate_index)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)
        self.view.setSortingEnabled(True)
        self.view.sortByColumn(_COL_NAME, Qt.SortOrder.AscendingOrder)
        hh = self.view.header()
        hh.setSectionResizeMode(_COL_NAME, QHeaderView.ResizeMode.Stretch)
        for i in (_COL_SIZE, _COL_PERM, _COL_OWNER, _COL_MTIME):
            hh.setSectionResizeMode(i, QHeaderView.ResizeMode.Interactive)
        hh.setStretchLastSection(False)
        hh.setHighlightSections(False)
        hh.setCascadingSectionResizes(False)
        hh.setMinimumSectionSize(44)
        fm = self.view.fontMetrics()
        hh.resizeSection(_COL_SIZE, fm.horizontalAdvance("999.9 MB") + 22)
        # 权限列用等宽字体排（drwxr-xr-x 是十个字符），宽度按等宽字量
        self._mono = QFont("Consolas")
        self._mono.setStyleHint(QFont.StyleHint.Monospace)
        self._mono.setPointSizeF(self.view.font().pointSizeF())
        hh.resizeSection(_COL_PERM, QFontMetrics(self._mono).horizontalAdvance("drwxr-xr-x") + 20)
        hh.resizeSection(_COL_OWNER, min(fm.horizontalAdvance("systemd-resolve"), 118) + 16)
        hh.resizeSection(_COL_MTIME, fm.horizontalAdvance("2026-12-05") + 20)


        self.hint = QLabel(self.HINT)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint.setWordWrap(True)
        self.stack.addWidget(self.view)
        self.stack.addWidget(self.hint)
        self.stack.setCurrentWidget(self.hint)
        lay.addWidget(self.stack, 1)

        foot = QHBoxLayout()
        foot.setContentsMargins(10, 3, 8, 5)
        foot.setSpacing(8)
        self.lbl_info = ElideLabel("")
        self.lbl_info.setObjectName("StatusDim")
        self._prog_label = QLabel("")
        self._prog_label.setStyleSheet("color:%s; padding:0;" % theme.U("text2"))
        self._prog_bar = QProgressBar()
        self._prog_bar.setRange(0, 100)
        self._prog_bar.setFixedWidth(110)
        self._prog_bar.setFixedHeight(6)
        self._prog_bar.setTextVisible(False)
        self._prog_cancel = self._tool("x", "取消当前传输", self._cancel_current_transfer)
        for w in (self._prog_label, self._prog_bar, self._prog_cancel):
            w.hide()
        foot.addWidget(self.lbl_info, 1)
        for w in (self._prog_label, self._prog_bar, self._prog_cancel):
            foot.addWidget(w)
        lay.addLayout(foot)

        sc = QShortcut(QKeySequence.StandardKey.Refresh, self.view)   # F5 刷新
        sc.setContext(Qt.ShortcutContext.WidgetShortcut)
        sc.activated.connect(lambda: self.cd(self.cwd, force=True))

        self.apply_theme()

    # ---------- 主题 ----------
    def apply_theme(self):
        for b, name in self._icon_buttons:
            base = name
            col = theme.U("accent_fg") if (b.isCheckable() and b.isChecked()) \
                else theme.U("text2")
            b.setIcon(icons.icon(base, col, 16))
        self._ico_dir = icons.file_icon("dir")
        self._ico_file = icons.file_icon("file")
        self._ico_link = icons.file_icon("link")
        self._ico_up = icons.icon("up-level", theme.U("text2"), 16)
        self.hint.setStyleSheet("color:%s; padding:16px;" % theme.U("disabled"))
        self._prog_label.setStyleSheet("color:%s; padding:0;" % theme.U("text2"))
        if self._entries is not None:
            self._refill(keep_selection=True)

    # ---------- 连接状态 ----------
    def _poll_connected(self):
        ok = self.session.is_connected
        if ok and self.stack.currentWidget() is self.hint:
            self.stack.setCurrentWidget(self.view)
            if self.RESTORE_LAST and self._had_listing and self._target:
                self.cd(self._target, force=True)     # 手动重连：回到断开前所在的目录
            elif not self._asked:
                self.cd_home()                        # 第一次连上：去登录目录
            # 面板发现连上之前已经有导航发出去了：它自己在路上，不回登录目录盖掉它
        elif not ok and self.stack.currentWidget() is self.view:
            self._seq += 1               # 未完成的请求作废
            self._asked = False
            self._pending = None
            self._target = self.cwd
            self._load_timer.stop()
            self._cache.clear()
            self._entries = None
            self.hint.setText(self.HINT_OFF)
            self.stack.setCurrentWidget(self.hint)
            self._set_info("")             # 底部那句「N 个项目」是上一个目录的，别留在断开提示下面
            self._hide_progress()

    # ---------- 路径的写法（本地文件面板覆盖这几条） ----------
    def _norm_path(self, path):
        path = posixpath.normpath(path or "/")
        return path if path.startswith("/") else "/" + path

    def _is_root(self, path):
        return path == "/"

    def root_path(self):
        return "/"

    def _parent_of(self, path):
        p = posixpath.dirname(path.rstrip("/") or "/")
        return p or "/"

    def _join(self, path, name):
        return posixpath.join(path, name)

    def _display(self, path):
        """路径栏里显示的写法。"""
        return path

    def _copy_text(self, path):
        """「复制路径」复制到剪贴板的写法。"""
        return path

    # ---------- 传输进度（底部进度行 + 上传完成自动刷新） ----------
    def _on_tx_enqueued(self, job):
        if job.kind == "up":
            self._tx_ids.add(job.id)

    def _poll_transfers(self):
        jobs = self.manager.jobs
        active = [j for j in jobs if not j.finished]
        if active:
            run = next((x for x in active if x.status == "传输中"), active[-1])
            self._prog_label.setText(("↑ " if run.kind == "up" else "↓ ") + run.name)
            if run.size:
                self._prog_bar.setRange(0, 100)
                self._prog_bar.setValue(int(run.done / run.size * 100))
            else:
                self._prog_bar.setRange(0, 0)   # 忙碌态
            for w in (self._prog_label, self._prog_bar, self._prog_cancel):
                w.show()
        elif self._tx_ids:
            # 本面板发起的上传任务全部结束：有成功的就刷新当前目录
            self._hide_progress()
            by_id = {j.id: j for j in jobs}
            refresh = any(by_id.get(i) is not None and by_id[i].kind == "up"
                          and by_id[i].status == "完成" for i in self._tx_ids)
            self._tx_ids = set()
            if refresh and self.session.is_connected:
                self.cd(self.cwd, force=True)

    def _hide_progress(self):
        for w in (self._prog_label, self._prog_bar, self._prog_cancel):
            w.hide()

    def _cancel_current_transfer(self):
        jobs = [j for j in self.manager.jobs if not j.finished]
        if jobs:
            run = next((x for x in jobs if x.status == "传输中"), jobs[0])
            self.manager.cancel(run)
            self.sig_status.emit("已请求取消传输")

    # ---------- 浏览 ----------
    def cd_home(self):
        seq0 = self._seq

        def job():
            with self.session.browse_sftp() as sftp:
                return sftp.normalize(".")     # paramiko 5.x 没有 realpath()

        def go(path):
            # 等登录目录回来的这段时间里已经去了别的目录（或断开了）：以后去的为准，
            # 迟到的「回登录目录」不能把它盖掉
            if self._seq != seq0:
                return
            self.cd(path, force=True)

        run_async(job, on_done=lambda p: go(p or self.ROOT), on_fail=lambda e: go(self.ROOT))

    def go_parent(self):
        self.cd(self._parent_of(self.cwd))

    def _list(self, path):
        with self.session.browse_sftp() as sftp:
            # listdir_iter 默认一次预读 50 个 READDIR 请求（流水线），大目录不用逐个等
            out = list(sftp.listdir_iter(path))
            # 符号链接：补一次 stat 看指向的是不是目录（链接很少时才做）
            links = [a for a in out if statmod.S_ISLNK(a.st_mode or 0)]
            if 0 < len(links) <= 64:
                for a in links:
                    try:
                        st = sftp.stat(posixpath.join(path, a.filename))
                        a.is_dir_link = bool(statmod.S_ISDIR(st.st_mode or 0))
                    except IOError:
                        pass
            return out

    def cd(self, path, force=False):
        if not self.session.is_connected:
            return
        path = self._norm_path(path)
        if not force and path == self._target and (self._pending is None
                                                   or self._pending == path):
            return                          # 已经在这个目录（或正在读它）
        self._seq += 1
        self._asked = True
        seq = self._seq
        self._pending = path
        self._target = path                 # 用户要去的地方；结果回来只认它
        self.path_edit.setText(self._display(path))   # 立刻反馈，不等网络
        hit = self._cache.get(path)
        if hit is not None:
            age = time.time() - hit[0]
            if not force and age < self.CACHE_TTL:
                self._pending = None        # 刚看过，直接用缓存
                self._apply(path, hit[1])
                return
            if self.cwd != path:
                self._apply(path, hit[1])   # 先秒出旧缓存，再后台刷新
        self._load_timer.start()
        run_async(lambda: self._list(path),
                  on_done=lambda r: self._listed(seq, path, r),
                  on_fail=lambda e: self._list_failed(seq, path, e))

    def _show_loading(self):
        if self._pending:
            self._set_info("正在读取 %s …" % self._pending)

    @staticmethod
    def _sig_of(entries):
        return tuple((a.filename, a.st_mode, a.st_size, a.st_mtime) for a in entries)

    def _listed(self, seq, path, entries):
        if seq != self._seq:
            return                          # 过期结果：用户已经去了别的目录
        self._pending = None
        self._load_timer.stop()
        self._cache[path] = (time.time(), entries)
        self._cache.move_to_end(path)
        while len(self._cache) > self.CACHE_MAX:
            self._cache.popitem(last=False)
        if path == self._target:
            sig = self._sig_of(entries)
            if self.cwd == path and sig == self._sig:
                self._entries = entries     # 内容没变：保留选中与滚动位置
                self._set_info_default()
                return
            self._apply(path, entries, sig)
        # 用户已经去了别的目录：这次结果只进缓存

    def _list_failed(self, seq, path, e):
        if seq != self._seq:
            return
        self._pending = None
        self._load_timer.stop()
        msg = _friendly(e)
        if path == self._target:
            self._target = self.cwd         # 去不了，目标退回当前目录
            if self.cwd == path:
                self._set_info("刷新失败：%s" % msg, warn=True)
                if self._entries is None and not self._is_root(self.cwd):
                    self.cd_home()          # 重连后原来的目录没了：退回登录目录
            else:
                self.path_edit.setText(self._display(self.cwd))   # 路径栏回退到真正所在的目录
                self._set_info("无法打开 %s：%s" % (path, msg), warn=True)
        self.sig_status.emit("%s：%s" % (self.label, msg))

    def _apply(self, path, entries, sig=None):
        self.cwd = path
        self._target = path
        self._entries = entries
        self._had_listing = True
        self._sig = sig if sig is not None else self._sig_of(entries)
        self.path_edit.setText(self._display(path))
        self._refill(keep_selection=False)
        self._set_info_default()
        self._resolve_owners(entries)     # 数字 uid / gid 在后台翻成用户名 / 组名

    # ---------- 填充 ----------
    def _sort_key(self, e):
        c = self._col
        if c == _COL_SIZE:
            return int(e.st_size or 0)
        if c == _COL_PERM:
            return (e.st_mode or 0) & 0o7777
        if c == _COL_OWNER:
            return _owner_text(e).lower()
        if c == _COL_MTIME:
            return float(e.st_mtime or 0)
        return natkey(e.filename)

    def _on_sort(self, column, order):
        desc = order == Qt.SortOrder.DescendingOrder
        if (column, desc) == (self._col, self._desc) or self._entries is None:
            return
        self._col, self._desc = column, desc
        self._refill(keep_selection=True)

    def _parent_row(self, path):
        it = QStandardItem("..")
        it.setData(self._parent_of(path), ROLE_PATH)
        it.setData(True, ROLE_ISDIR)
        it.setToolTip("回到上级目录")
        it.setIcon(self._ico_up)
        return [it, QStandardItem(""), QStandardItem(""), QStandardItem(""), QStandardItem("")]

    def _make_row(self, path, e):
        name = e.filename
        mode = e.st_mode or 0
        is_dir = statmod.S_ISDIR(mode) or getattr(e, "is_dir_link", False)
        is_link = statmod.S_ISLNK(mode)
        size = int(e.st_size or 0)
        mtime = int(e.st_mtime or 0)
        it0 = QStandardItem(name)
        it0.setData(self._join(path, name), ROLE_PATH)
        it0.setData(is_dir, ROLE_ISDIR)
        it0.setData(size, ROLE_SIZE)
        it0.setData(mtime, ROLE_MTIME)
        it0.setIcon(self._ico_dir if is_dir else (self._ico_link if is_link else self._ico_file))
        it0.setToolTip(name)
        it1 = QStandardItem("" if is_dir else human_size(size))
        it1.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        it2 = QStandardItem(_perm_text(e))
        it2.setFont(self._mono)               # drwxr-xr-x 十个字符，等宽才对得齐
        it3 = QStandardItem(_owner_text(e))
        it3.setToolTip(_owner_tip(e) or name)
        it4 = QStandardItem(_mtime_str(e.st_mtime))
        return [it0, it1, it2, it3, it4]

    def _resolve_owners(self, entries):
        """属主列先显示数字 uid，再在后台把这一页里还没翻过的 id 翻成用户名 / 组名
        （只有 SSH 会话能翻）。不在列目录的路上等它：目录照常先出来，名字到了只改那一格。"""
        lookup = getattr(self.session, "lookup_owners", None)
        if lookup is None or not self.session.is_connected:
            return
        todo = [e for e in entries if getattr(e, "st_uid", None) is not None
                and not getattr(e, "_names_done", False)]
        if not todo:
            return
        for e in todo:
            e._names_done = True              # 这一页只问一次：问不到就一直是数字
        uids = {e.st_uid for e in todo if e.st_uid is not None}
        gids = {e.st_gid for e in todo if getattr(e, "st_gid", None) is not None}
        run_async(lambda: lookup(uids, gids),
                  on_done=lambda names: self._owners_done(entries, names),
                  on_fail=lambda _e: None)   # 翻不了就保持数字

    def _owners_done(self, entries, names):
        by_name = {}
        for e in entries:
            uid, gid = getattr(e, "st_uid", None), getattr(e, "st_gid", None)
            if uid is not None and names.get("u%d" % uid):
                e.owner = names["u%d" % uid]
            if gid is not None and names.get("g%d" % gid):
                e.group = names["g%d" % gid]
            by_name[e.filename] = e
        if self._entries is not entries:
            return                            # 用户已经去了别的目录：名字留在条目上，下次列出来直接用
        for r in range(self.model.rowCount()):
            it = self.model.item(r, _COL_NAME)
            e = by_name.get(str(it.text())) if it is not None else None
            if e is not None:
                cell = self.model.item(r, _COL_OWNER)
                cell.setText(_owner_text(e))
                cell.setToolTip(_owner_tip(e) or e.filename)

    def _refill(self, keep_selection=True):
        path, entries = self.cwd, self._entries
        if entries is None:
            return
        dirs, files = [], []
        for e in entries:
            mode = e.st_mode or 0
            if statmod.S_ISDIR(mode) or getattr(e, "is_dir_link", False):
                dirs.append(e)
            else:
                files.append(e)
        key, rev = self._sort_key, self._desc
        dirs.sort(key=key, reverse=rev)      # 目录永远排在文件前面
        files.sort(key=key, reverse=rev)
        sel = {it.data(ROLE_PATH) for it in self._sel_items()} if keep_selection else set()
        scroll = self.view.verticalScrollBar().value()

        self.view.setUpdatesEnabled(False)
        try:
            self.model.setRowCount(0)
            root = self.model.invisibleRootItem()
            if not self._is_root(path):
                root.appendRow(self._parent_row(path))
            for e in dirs:
                root.appendRow(self._make_row(path, e))
            for e in files:
                root.appendRow(self._make_row(path, e))
        finally:
            self.view.setUpdatesEnabled(True)
        if sel:
            sm = self.view.selectionModel()
            items = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
            for r in range(self.model.rowCount()):
                it = self.model.item(r, 0)
                if it is not None and it.data(ROLE_PATH) in sel:
                    sm.select(self.proxy.mapFromSource(it.index()), items)
        self.view.verticalScrollBar().setValue(scroll)
        self.view.viewport().update()

    # ---------- 底部信息行 ----------
    def _set_info(self, text, warn=False):
        self.lbl_info.setText(text)
        self.lbl_info.setStyleSheet("color:%s; padding-left:4px; padding-right:4px;"
                                    % theme.U("led_red" if warn else "text2"))

    def _set_info_default(self):
        n = self.model.rowCount() - (0 if self._is_root(self.cwd) else 1)
        self._set_info("%d 个项目" % max(0, n))

    # ---------- 交互 ----------
    def _map_index(self, proxy_idx):
        src = self.proxy.mapToSource(proxy_idx)
        return self.model.item(src.row(), 0)

    def activate_index(self, proxy_idx):
        item = self._map_index(proxy_idx)
        if item is None:
            return
        if item.data(ROLE_ISDIR):
            self.cd(item.data(ROLE_PATH))
        else:
            self.edit_file(item.data(ROLE_PATH))

    def _sel_items(self):
        return [self._map_index(i) for i in self.view.selectionModel().selectedRows(0)]

    def _menu(self, pos):
        idx = self.view.indexAt(pos)
        m = QMenu(self)
        target = self._map_index(idx) if idx.isValid() else None
        # 右键未选中的项：让它成为当前唯一选中项（支持多选后右键批量删）
        if target is not None and not self.view.selectionModel().isSelected(idx):
            self.view.selectionModel().clearSelection()
            self.view.selectionModel().select(
                idx, QItemSelectionModel.SelectionFlag.ClearAndSelect
                | QItemSelectionModel.SelectionFlag.Rows)
        T = self.TEXT
        a_up = m.addAction(icons.icon("upload", theme.U("text2"), 16), T["up_files"])
        a_updir = m.addAction(icons.icon("folder-plus", theme.U("text2"), 16), T["up_dir"])
        m.addSeparator()
        a_dl = m.addAction(icons.icon("download", theme.U("text2"), 16), T["copy_to"])
        a_edit = m.addAction(icons.icon("edit", theme.U("text2"), 16), T["edit"])
        m.addSeparator()
        a_mkdir = m.addAction(icons.icon("folder-plus", theme.U("text2"), 16), "新建文件夹")
        a_rename = m.addAction(icons.icon("edit", theme.U("text2"), 16), "重命名")
        a_del = m.addAction(icons.icon("trash", theme.U("text2"), 16), "删除")
        m.addSeparator()
        a_copy = m.addAction(icons.icon("copy", theme.U("text2"), 16), T["copy_path"])
        a_refresh = m.addAction(icons.icon("refresh", theme.U("text2"), 16), "刷新")
        on_item = target is not None and not str(target.text()).startswith("..")
        a_dl.setEnabled(on_item)
        a_edit.setEnabled(on_item and not target.data(ROLE_ISDIR))
        a_rename.setEnabled(on_item)
        a_del.setEnabled(on_item)
        a_copy.setEnabled(on_item)
        act = m.exec(self.view.viewport().mapToGlobal(pos))
        if act is None:
            return
        if act is a_up:
            self._upload_files_dialog()
        elif act is a_updir:
            self._upload_dir_dialog()
        elif act is a_dl:
            self._download(target)
        elif act is a_edit:
            self.edit_file(target.data(ROLE_PATH))
        elif act is a_mkdir:
            self._mkdir()
        elif act is a_rename:
            self._rename(target)
        elif act is a_del:
            self.delete_selected()
        elif act is a_copy:
            from PySide6.QtGui import QGuiApplication
            text = self._copy_text(target.data(ROLE_PATH))
            QGuiApplication.clipboard().setText(text)
            self.sig_status.emit("已复制：%s" % text)
        elif act is a_refresh:
            self.cd(self.cwd, force=True)

    # ---------- 拖放上传 ----------
    def handle_drop(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if not paths:
            return
        idx = self.view.indexAt(e.position().toPoint())
        it = self._map_index(idx) if idx.isValid() else None
        target = self.cwd
        if it is not None and it.data(ROLE_ISDIR) and not str(it.text()).startswith(".."):
            target = it.data(ROLE_PATH)       # 拖到文件夹上 = 传进那个文件夹
        n = 0
        for p in paths:
            if os.path.isdir(p):
                self.upload_dir(p, target)
                n += 1
            elif os.path.isfile(p):
                self.manager.enqueue("up", p, self._join(target, os.path.basename(p)))
                n += 1
        if n:
            self.sig_status.emit(self.TEXT["drop"] % (n, self._display(target)))
        e.acceptProposedAction()

    def _upload_files_dialog(self):
        files, _ = QFileDialog.getOpenFileNames(self, self.TEXT["pick_up"])
        for f in files:
            self.manager.enqueue("up", f, self._join(self.cwd, os.path.basename(f)))
        if files:
            self.sig_status.emit(self.TEXT["enq_up"] % len(files))

    def _upload_dir_dialog(self):
        d = QFileDialog.getExistingDirectory(self, self.TEXT["pick_updir"])
        if d:
            self.upload_dir(d, self.cwd)

    def upload_dir(self, local_dir, remote_dir):
        count = 0
        base = os.path.dirname(local_dir.rstrip("\\/")) or local_dir
        for root, _dirs, files in os.walk(local_dir):
            for f in files:
                lp = os.path.join(root, f)
                rel = os.path.relpath(lp, base).replace("\\", "/")
                self.manager.enqueue("up", lp, self._join(remote_dir, rel))
                count += 1
        self.sig_status.emit(self.TEXT["updir"] % count)

    # ---------- 下载 ----------
    def _download(self, item):
        if item is None:
            return
        rpath = item.data(ROLE_PATH)
        if item.data(ROLE_ISDIR):
            target = QFileDialog.getExistingDirectory(self, self.TEXT["down_to"])
            if not target:
                return
            name = posixpath.basename(rpath.rstrip("/")) or "root"
            self.download_dir(rpath, os.path.join(target, name))
        else:
            local, _ = QFileDialog.getSaveFileName(self, self.TEXT["save_as"],
                                                   os.path.basename(rpath))
            if not local:
                return
            self.manager.enqueue("down", local, rpath)

    def download_dir(self, rpath, local_dir):
        def job():
            sftp = self.session.open_sftp()
            try:
                files = []          # (remote_path, local_path)
                stack = [(rpath, local_dir)]
                while stack:
                    rd, ld = stack.pop()
                    try:
                        for e in sftp.listdir_attr(rd):
                            rp = posixpath.join(rd, e.filename)
                            lp = os.path.join(ld, e.filename)
                            if statmod.S_ISDIR(e.st_mode or 0):
                                stack.append((rp, lp))
                            else:
                                files.append((rp, lp))
                    except IOError:
                        pass
                return files
            finally:
                sftp.close()

        def done(files):
            for rp, lp in files:
                self.manager.enqueue("down", lp, rp)
            self.sig_status.emit(self.TEXT["downdir"] % len(files))
        run_async(job, on_done=done,
                  on_fail=lambda e: self.sig_status.emit(self.TEXT["walk_fail"] % e))

    # ---------- 增删改 ----------
    def _mkdir(self):
        name, ok = self._ask_text("新建文件夹", "文件夹名：")
        if not ok or not name:
            return
        path = self._join(self.cwd, name)

        def job():
            with self.session.browse_sftp() as sftp:
                sftp.mkdir(path)
        run_async(job, on_done=lambda _: (self.cd(self.cwd, force=True),
                                          self.sig_status.emit("已创建 %s" % path)),
                  on_fail=lambda e: self.sig_status.emit("创建失败：%s" % e))

    def _rename(self, item):
        if item is None:
            return
        old = item.data(ROLE_PATH)
        name, ok = self._ask_text("重命名", "新名称：", default=posixpath.basename(old))
        if not ok or not name:
            return
        new = posixpath.join(posixpath.dirname(old), name)

        def job():
            with self.session.browse_sftp() as sftp:
                sftp.rename(old, new)
        run_async(job, on_done=lambda _: (self.cd(self.cwd, force=True),
                                          self.sig_status.emit("已重命名")),
                  on_fail=lambda e: self.sig_status.emit("重命名失败：%s" % e))

    def delete_selected(self):
        """删除当前选中的项（支持多选），带进度对话框，完成后自动刷新。"""
        items = [it for it in self._sel_items()
                 if it is not None and not str(it.text()).startswith("..")]
        if not items:
            return
        paths = [(it.data(ROLE_PATH), bool(it.data(ROLE_ISDIR))) for it in items]
        nfiles = sum(1 for _, d in paths if not d)
        ndirs = len(paths) - nfiles
        names = "、".join(posixpath.basename(p.rstrip("/")) or p for p, _ in paths[:5])
        if len(paths) > 5:
            names += " 等"
        if QMessageBox.question(
                self, "删除确认",
                "确定删除 %d 项（文件 %d、目录 %d）？\n%s" % (len(paths), nfiles, ndirs, names),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                ) != QMessageBox.StandardButton.Yes:
            return

        sig = _DelSignals(self)
        state = {"cancel": False}
        dlg = QProgressDialog("正在统计要删除的文件…", "取消", 0, 100, self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(200)
        dlg.canceled.connect(lambda: state.update(cancel=True))

        def collect(sftp, path, files, dirs):
            st = sftp.stat(path)
            if not statmod.S_ISDIR(st.st_mode or 0):
                files.append(path)
                return
            for e in sftp.listdir_attr(path):
                p = posixpath.join(path, e.filename)
                if statmod.S_ISDIR(e.st_mode or 0):
                    collect(sftp, p, files, dirs)
                else:
                    files.append(p)
            dirs.append(path)

        def job():
            sftp = self.session.open_sftp()
            try:
                files, dirs = [], []
                for p, isd in paths:
                    if state["cancel"]:
                        break
                    if isd:
                        collect(sftp, p, files, dirs)
                    else:
                        files.append(p)
                total = len(files) or 1
                sig.prog.emit(0, total, "")
                n = 0
                for f in files:
                    if state["cancel"]:
                        break
                    sftp.unlink(f)
                    n += 1
                    sig.prog.emit(n, total, posixpath.basename(f))
                for d in dirs:               # 已收集顺序即最深在前
                    if state["cancel"]:
                        break
                    try:
                        sftp.rmdir(d)
                    except IOError:
                        pass
                return (state["cancel"], n, total)
            finally:
                sftp.close()

        def on_prog(i, total, name):
            dlg.setRange(0, total)
            dlg.setValue(i)
            dlg.setLabelText("正在删除 %d/%d：%s" % (i, total, name))

        def on_done(r):
            cancelled, n, _total = r
            dlg.close()
            dlg.deleteLater()
            sig.deleteLater()
            for p, _ in paths:
                w = self._edit_watch.pop(p, None)
                if w:
                    w["timer"].stop()
            self.cd(self.cwd, force=True)
            self.sig_status.emit("已取消删除（删了 %d 个文件）" % n if cancelled
                                 else "已删除 %d 项" % len(paths))

        def on_fail(e):
            dlg.close()
            dlg.deleteLater()
            sig.deleteLater()
            self.cd(self.cwd, force=True)
            self.sig_status.emit("删除失败：%s" % e)

        sig.prog.connect(on_prog)
        run_async(job, on_done=on_done, on_fail=on_fail)

    def _ask_text(self, title, label, default=""):
        text, ok = QInputDialog.getText(self, title, label, text=default)
        return text, ok

    # ---------- 双击编辑（改完自动回传） ----------
    def edit_file(self, rpath):
        if not self.session.is_connected:
            return
        key = rpath
        w = self._edit_watch.get(key)
        if w:
            try:
                os.startfile(w["local"])
                return
            except OSError:
                pass

        sid = id(self.session)
        local = os.path.join(session_store.EDIT_DIR, "s%d" % sid,
                             rpath.strip("/").replace("/", "_"))

        def job():
            sftp = self.session.open_sftp()
            try:
                st = sftp.stat(rpath)
                d = os.path.dirname(local)
                if d:
                    os.makedirs(d, exist_ok=True)
                sftp.get(rpath, local)
                return (os.path.getmtime(local), st.st_size)
            finally:
                sftp.close()

        def done(r):
            mtime, _size = r
            try:
                os.startfile(local)
            except OSError as e:
                self.sig_status.emit("无法打开编辑器：%s（可把该扩展名关联到编辑器）" % e)
                return
            timer = QTimer(self)
            timer.setInterval(1500)

            def check():
                try:
                    mt = os.path.getmtime(local)
                except OSError:
                    timer.stop()
                    return
                w2 = self._edit_watch.get(key)
                if w2 and mt > w2["mtime"] + 0.001:
                    w2["mtime"] = mt
                    self.manager.enqueue("up", local, rpath)
                    self.sig_status.emit("检测到修改，已回传：%s" % posixpath.basename(rpath))
            timer.timeout.connect(check)
            timer.start()
            self._edit_watch[key] = {"local": local, "mtime": mtime, "timer": timer}
            self.sig_status.emit("编辑中（保存后自动回传）：%s" % rpath)
        run_async(job, on_done=done,
                  on_fail=lambda e: self.sig_status.emit("下载失败：%s" % e))

    def close_all_watchers(self):
        for w in self._edit_watch.values():
            w["timer"].stop()
        self._edit_watch.clear()
