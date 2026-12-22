# -*- coding: utf-8 -*-
"""主窗口：会话栏 | 文件面板 | 终端 三栏 + 多标签 + 传输队列停靠面板。"""
import time

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QGuiApplication, QKeySequence, QPainter,
                           QShortcut)
from PySide6.QtWidgets import (QApplication, QDialog, QDockWidget, QFrame, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QMainWindow,
                               QMenu, QMessageBox, QPushButton, QSizePolicy, QSplitter,
                               QStackedWidget, QTabBar, QTabWidget, QToolButton,
                               QVBoxLayout, QWidget)

from . import icons
from . import local_shells
from . import protocols
from . import syntax
from . import theme
from . import tooltip
from .connect_dialog import ConnectDialog
from .custom_syntax_dialog import CustomSyntaxDialog
from .local_panel import LocalPanel
from .session_manager import SessionSidebar
from .session_store import new_session_log_path
from .sessions import create_session
from .settings_dialog import SettingsDialog
from .sftp_panel import SftpPanel
from .statusbar import ConnLabel, ElideLabel, LogChip, StatsBar
from .syntax_detail_dialog import SyntaxDetailDialog
from .terminal import TerminalWidget
from .tftp_panel import TftpPanel
from .transfer import TransferManager, TransferPanel, human_size

_MSG_SECONDS = 12      # 状态栏消息自动消失的秒数
APP_BUILD_DATE = "2026.12.22"   # 「关于」里展示的最新版修改日期（每轮改动更新这一处）


def _about_text():
    """关于对话框的正文（独立成函数：离屏测试直接取文本断言，弹模态框测不了）。"""
    return ("<h3>MoyeTerm</h3>"
            "<p>最新版本修改日期：" + APP_BUILD_DATE + "</p>"
            "<p>轻量的 SSH / Telnet / 串口 / 本地终端 / FTP / TFTP 客户端，Python + PySide6 + paramiko + pyte。</p>"
            "<p>语法高亮与 MobaXterm 同款：对终端里的全部内容按定义着色，"
            "在终端里右键 → 「语法高亮」切换、查看规则详情或关闭。</p>")


class _TabBar(QTabBar):
    """标签栏：在选中标签顶部画一条强调色短线（样式表画不了的细节）；
    鼠标中键点在哪个标签上，就关掉哪个（不改当前选中的标签）；双击哪个标签就重命名哪个。"""

    sig_middle_close = Signal(int)    # 中键松开时所在的标签序号
    sig_rename = Signal(int)         # 双击的标签序号

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mid_tab = -1            # 中键按下时在哪个标签上（按在一个、松在另一个上不算）

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.MiddleButton:
            self._mid_tab = self.tabAt(e.position().toPoint())
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.MiddleButton:
            i, self._mid_tab = self._mid_tab, -1
            if i >= 0 and i == self.tabAt(e.position().toPoint()):
                self.sig_middle_close.emit(i)
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            i = self.tabAt(e.position().toPoint())
            if i >= 0:
                self.sig_rename.emit(i)
                e.accept()
                return
        super().mouseDoubleClickEvent(e)

    def paintEvent(self, e):
        super().paintEvent(e)
        i = self.currentIndex()
        if i < 0:
            return
        r = self.tabRect(i)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.U("accent"))
        w = min(30, max(14, r.width() - 44))
        p.drawRoundedRect(QRectF(r.center().x() - w / 2, r.top() + 1.0, w, 3.0), 1.5, 1.5)


class SessionView(QWidget):
    """一个会话标签页。右边是终端，左边按协议定：
         SSH     SFTP 文件面板 + 可输入的终端
         Telnet  没有左边栏，终端占满
         FTP     文件面板（走 FTP） + 只读日志台
         TFTP    按文件名取 / 放的小面板 + 只读日志台
         本地终端 本机文件面板（跟着 shell 的当前目录走）+ 伪终端里跑的本机 shell"""

    def __init__(self, mw, params):
        super().__init__()
        self.mw = mw
        self.params = params
        self.protocol = protocols.of(params)
        self.state = "connecting"     # connecting / connected / closed
        self.log_enabled = False
        self.log_path = None          # 这个会话的日志文件（状态栏的日志指示器指着它）
        self.last_error = ""
        self.stats = {}               # 最近一份远端资源数据（切标签回来时状态栏直接复用）
        self.custom_name = None       # 手动改过的标签名（None = 没改过，用会话名）

        self.session = create_session(params)
        self.manager = TransferManager(self.session)
        self.terminal = TerminalWidget()
        self.terminal.set_terminal_font(mw.settings.get("font_family"),
                                        mw.settings.get("font_pt"))
        self.terminal.set_syntax(mw.settings.get("syntax"))
        console = self.protocol not in protocols.TERMINALS      # FTP / TFTP：右边只看不输
        if console:
            self.terminal.set_readonly(True)
            self.terminal.set_idle_icon(protocols.protocol_glyph(self.protocol))
            self.session.sig_log.connect(self._on_log)
            self.manager.sig_done.connect(self._on_tx_done)
        if self.protocol in ("telnet", "serial"):
            # 本地回显由会话决定开不开（Telnet 是 auto / on / off，串口默认不回显），终端照着画
            self.session.sig_local_echo.connect(self.terminal.set_local_echo)
            self.terminal.echo_query = self.session.local_echo
            if self.protocol == "serial" and self.params.get("serial", {}).get("crlf"):
                # 会话设置里的「每行 LF 自动补回车」
                self.terminal.set_lnm(True)
        if self.protocol == "local":
            # 本地终端不是「连接」：断开后的那套话换成「退出 / 重新打开」
            t = self.terminal
            t.retry_text, t.quit_text = "重新打开", "关闭"
            t.gone_text = "本地终端已退出 · 输出已保留，可继续翻看和复制"
            t.set_idle_icon(protocols.protocol_glyph("local"))
        self.terminal.set_idle(*self._idle_text("connecting"))
        self.terminal.sig_ime_changed.connect(mw.set_ime)
        self.terminal.sig_edit_syntax.connect(mw.open_custom_syntax)
        self.terminal.sig_view_syntax.connect(mw.open_syntax_detail)
        if not mw.settings.get("ime"):
            self.terminal.set_ime_enabled(False)
        self.terminal.sig_syntax_changed.connect(mw.set_syntax)
        self.terminal.sig_toggle_echo.connect(lambda on: mw.set_telnet_echo(self, on))
        # 终端里的「重新连接」按钮 / R / 回车 / Ctrl+Shift+R / 右键菜单；Q 关掉这个标签
        self.terminal.sig_reconnect.connect(lambda: mw.reconnect_view(self))
        self.terminal.sig_close.connect(lambda: mw._close_view(self))
        self.terminal.sig_message.connect(mw.set_status)
        if self.protocol == "ssh":
            self.sftp = SftpPanel(self.session, self.manager, mw.settings)
        elif self.protocol == "ftp":
            self.sftp = SftpPanel(self.session, self.manager, mw.settings, label="FTP")
        elif self.protocol == "tftp":
            self.sftp = TftpPanel(self.session, self.manager, mw.settings)
            self.sftp.sig_dir_changed.connect(self._on_dir_changed)
        elif self.protocol == "local":
            # 左边是本机的文件面板；shell 每次出提示符都报当前目录，面板跟着走
            self.sftp = LocalPanel(self.session, self.manager, mw.settings)
            self.terminal.track_cwd = True
            self.terminal.sig_cwd.connect(self._on_cwd)
        else:
            self.sftp = None
        if self.sftp is not None:
            self.sftp.sig_status.connect(mw.set_status)
        self._start_pending = True   # 等拿到布局后的真实尺寸再开 PTY

        self.btn_close = QToolButton()
        self.btn_close.setToolTip("关闭标签（Ctrl+W）")
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setFixedSize(18, 18)
        self.btn_close.clicked.connect(lambda: mw._close_view(self))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        if self.sftp is not None:
            split = QSplitter(Qt.Orientation.Horizontal)
            split.addWidget(self.sftp)
            split.addWidget(self.terminal)
            split.setStretchFactor(0, 0)
            split.setStretchFactor(1, 1)
            split.setChildrenCollapsible(False)
            # 文件面板五列（名称 / 大小 / 权限 / 属主 / 修改时间）要摆得开
            split.setSizes([520, 760])
            lay.addWidget(split)
        else:
            lay.addWidget(self.terminal)

        self.session.sig_data.connect(self.terminal.feed)
        self.terminal.sig_input.connect(self.session.write)
        # 会话给状态栏带的话（目前只有 SSH：手动刷新磁盘的结果）
        if hasattr(self.session, "sig_message"):
            self.session.sig_message.connect(mw.set_status)
        self.terminal.sig_resized.connect(self._on_first_resize)
        self.terminal.sig_resized.connect(self.session.resize)
        self.session.sig_state.connect(self._on_state)
        self.session.sig_error.connect(self._on_error)
        self.session.sig_stats.connect(self._on_stats)
        self.terminal.sig_resized.connect(self._on_term_resized)
        # 兜底：万一布局尺寸恰好没变，500ms 后也要启动
        QTimer.singleShot(500, lambda: self._maybe_start(True))

    def _on_first_resize(self, c, r):
        self._maybe_start()

    def _maybe_start(self, final=False):
        """拿到像样的终端尺寸再开会话。标签页刚建出来、布局还没完成时控件只有几像素宽，
        这时候开会话，一上来就有的输出（TFTP 的就绪说明）会被挤成每行一两个字，
        所以头一次 resize 不认，等到真正的尺寸；500ms 兜底时不管多大都开。"""
        if not self._start_pending:
            return
        t = self.terminal
        if not final and (t.cols < 40 or t.rows < 8):
            return
        self._start_pending = False
        self.session.start(t.cols, t.rows)

    def _on_stats(self, d):
        self.stats.update(d)
        self.mw.on_stats(self, self.stats)

    def _on_term_resized(self, c, r):
        self.mw.on_term_resized(self, c, r)

    def _on_log(self, text):
        """日志台（FTP / TFTP）的一行：复用终端来显示，语法着色、翻看、复制都现成。"""
        self.terminal.feed((str(text).rstrip("\r\n") + "\r\n").encode("utf-8"))

    def _on_tx_done(self, job):
        """一个传输任务结束了：往日志台（FTP / TFTP）写一行结果。"""
        arrow = "↑ 上传" if job.kind == "up" else "↓ 下载"
        if self.protocol == "tftp":
            # TFTP 面板发起时已经把「谁 → 谁」写进日志台了，这里只报结果
            size = "（%s）" % human_size(job.size) if job.size else ""
            self._on_log("  └ %s%s" % (job.status, size if job.status == "完成" else ""))
            return
        src, dst = (job.local, job.remote) if job.kind == "up" else (job.remote, job.local)
        if job.status == "完成":
            size = "（%s）" % human_size(job.size) if job.size else ""
            self._on_log("%s  %s  →  %s  完成%s" % (arrow, src, dst, size))
        else:
            self._on_log("%s  %s  →  %s  %s" % (arrow, src, dst, job.status))

    def _on_dir_changed(self, path):
        self.mw.save_session_field(self.params.get("sid"), "tftp_dir", path)

    def _on_cwd(self, path):
        """本地终端的 shell 报了当前目录：左边的文件面板跟着走。"""
        if self.sftp is not None and self.state == "connected":
            self.sftp.follow(path)

    def _on_state(self, st):
        if st == "connected" and not self.session.is_connected:
            # connected 在路上时会话已经被关了（取消连接 / 关标签）：当作已断开，
            # 不然界面会停在「已连接」而实际上没有连接
            st = "closed"
        self.state = st
        self.terminal.set_reconnecting(False)
        if st == "connected":
            self.terminal.set_connected(True)
            # 登录成功自动查一次远端磁盘占用（SSH 才有这一项）；之后在状态栏点「磁盘」手动刷
            if hasattr(self.session, "refresh_disk"):
                self.session.refresh_disk()
            if self.protocol == "ftp":
                self._on_log("已连接 %s：左边浏览目录，双击下载或编辑，拖入文件上传。"
                             % self.session_key())
        else:
            # 没连上过才看得到占位页；closed 时页上带「重新连接」按钮
            self.terminal.set_idle(*self._idle_text(st), retry=(st == "closed"))
            self.terminal.set_connected(False)
        self.mw.on_session_state(self, st)

    def _idle_text(self, st):
        """终端占位页的标题/副标题（只在从没连上过时才会被看到）。"""
        if self.protocol == "local":
            title = self.params.get("name") or protocols.INFO["local"]["title"]
            if st == "connecting":
                return "正在启动本地终端…", title
            if self.last_error:
                return "启动失败", self.last_error
            return "本地终端没有启动", "按 R 重新打开，或点「重新连接」"
        target = protocols.label_of(self.params)
        title = protocols.INFO[self.protocol]["title"]
        if self.protocol != "ssh":
            target = "%s · %s" % (title, target)
        if st == "connecting":
            return "正在连接…", target
        if self.last_error:
            return "连接失败", self.last_error
        return "未能连接 " + target, "检查网络、端口和认证方式后重新连接"

    def _on_error(self, msg):
        self.last_error = msg
        self.mw.set_status("⚠ " + msg)

    def reconnect(self):
        """断开后重连：会话对象复用，标签页、日志开关、文件面板都还在；
        终端里上一段的输出留着，中间画一条分界线。"""
        s = self.session
        if s.is_connected or self.state == "connecting":
            return False
        t = self.terminal
        self.last_error = ""
        self.state = "connecting"
        self._start_pending = False
        if t._ever_connected:
            t.scroll_to_bottom()
            t.feed(("\r\n\x1b[90m── %s 重新连接 ──\x1b[0m\r\n"
                    % time.strftime("%H:%M:%S")).encode("utf-8"))
            t.set_reconnecting(True)      # 保留的那一屏压暗，提示条换成「正在重新连接…」
        else:
            t.set_idle(*self._idle_text("connecting"))
        if self.log_enabled and getattr(s, "_log_fh", None) is None:
            # 手动断开时会顺手关掉日志文件：接着记，另起一个文件
            path = new_session_log_path(self.display_name())
            s.start_log(path)
            self.log_path = path
        # 先告诉主窗口进入「连接中」：TFTP 是同步连上的，晚说会被 connected 盖掉
        self.mw.on_session_state(self, "connecting")
        s.reconnect(t.cols, t.rows)
        return True

    def shutdown(self):
        # 关页后 500ms 的兜底启动定时器（见 __init__ 末尾）别再把这个已关的会话
        # 重新拉起来：SSH/串口/本地 shell 会各漏一条没人管的连接/进程
        self._start_pending = False
        if self.sftp is not None:
            self.sftp.close_all_watchers()
        self.manager.close()
        if self.state == "connecting":
            # 还在连就关了标签：会话会发一个 closed，别让它往状态栏报「已断开…想再连」
            try:
                self.session.sig_state.disconnect(self._on_state)
            except (RuntimeError, TypeError):
                pass
        self.session.close()

    def display_name(self):
        # 手动改过的标签名优先：重连、连接状态变化都不会把它冲掉
        # （MobaXterm 也是这样：改过名的标签，名字是锁定的）
        return self.custom_name or self.params.get("name") or protocols.label_of(self.params)

    def session_key(self):
        return protocols.label_of(self.params)


class WelcomeWidget(QWidget):
    """没有打开任何会话时的欢迎页。"""

    def __init__(self, on_new, on_settings):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 40, 40, 40)
        lay.setSpacing(6)
        lay.addStretch(3)
        self.logo_lbl = QLabel()
        self.logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.t1 = QLabel("MoyeTerm")
        self.t1.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.t2 = QLabel("轻量的 SSH / Telnet / 串口 / 本地终端 / FTP / TFTP 客户端，MobaXterm 的观感与操作习惯")
        self.t2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.t2.setWordWrap(True)
        lay.addWidget(self.logo_lbl)
        lay.addWidget(self.t1)
        lay.addWidget(self.t2)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)
        self.b_new = QPushButton(" 新建会话")
        self.b_new.setObjectName("Primary")
        self.b_new.setIconSize(QSize(16, 16))
        self.b_new.setMinimumWidth(150)
        self.b_new.setMinimumHeight(34)
        self.b_new.clicked.connect(on_new)
        self.b_settings = QPushButton(" 设置")
        self.b_settings.setIconSize(QSize(16, 16))
        self.b_settings.setMinimumHeight(34)
        self.b_settings.clicked.connect(on_settings)
        row.addWidget(self.b_new)
        row.addWidget(self.b_settings)
        row.addStretch(1)
        lay.addSpacing(14)
        lay.addLayout(row)

        self.hint = QLabel("左侧双击已保存的会话即可连接　·　Ctrl+N 新建　·　"
                           "工具栏「本地终端」开本机的命令行　·　Ctrl+W / 鼠标中键关闭标签　·　"
                           "断开后按 R 重新连接　·　Ctrl+Shift+F 查找　·　终端里右键可切换语法高亮")
        self.hint.setObjectName("Hint")
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint.setWordWrap(True)
        lay.addSpacing(10)
        lay.addWidget(self.hint)
        lay.addStretch(5)
        self.apply_theme()

    def apply_theme(self):
        self.logo_lbl.setPixmap(icons.logo(88))
        self.t1.setStyleSheet("font-size:30px; font-weight:bold; color:%s; padding-top:6px;"
                              % theme.U("text"))
        self.t2.setStyleSheet("font-size:14px; color:%s;" % theme.U("text2"))
        self.hint.setStyleSheet("color:%s;" % theme.U("disabled"))
        self.b_new.setIcon(icons.icon("plus", "#ffffff", 16))
        self.b_settings.setIcon(icons.icon("settings", theme.U("text2"), 16))


class _RenameEdit(QLineEdit):
    """改标签名用的小输入框（盖在标签上）：回车确认、Esc 取消、点别处失焦也算确认。"""

    sig_done = Signal(bool)          # True = 确认，False = 取消

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.sig_done.emit(True)
        elif e.key() == Qt.Key.Key_Escape:
            self.sig_done.emit(False)
        else:
            super().keyPressEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.sig_done.emit(True)


class MainWindow(QMainWindow):
    def __init__(self, settings, store):
        super().__init__()
        self.settings = settings
        self.store = store
        self._tab_editor = None     # 正在改名的标签：(输入框, 标签页)；None = 没在改
        self.setWindowTitle("MoyeTerm")
        self.setWindowIcon(icons.app_icon())
        self.resize(1320, 840)
        self._themed = []          # (QAction, 图标名, 颜色键)：换主题时重新着色

        self._build_views()
        self._build_sidebar()
        self._build_toolbar_menu()
        self._build_dock()
        self._build_statusbar()
        self._wire_sidebar()
        self._build_shortcuts()
        self.sidebar.set_store(store)
        self._init_theme()

        # 窗口每次都最大化打开；还原成普通窗口时用上次的大小和位置。
        # 记下来的位置要先确认还在某块屏幕上——多显示器拔掉/换了排列后，旧坐标可能
        # 落在屏幕外，那样标题栏就找不到了。
        try:
            geo = settings.get("geometry")
            if geo and len(geo) == 4 and self._geometry_on_screen(geo):
                self.setGeometry(*[int(v) for v in geo])
            sizes = settings.get("side_split")
            if sizes and len(sizes) == 2:
                self.vsplit.setSizes([int(x) for x in sizes])
        except Exception:
            pass      # app.json 被手改成奇怪的值：按默认窗口开，不值得为它启动失败

    # ---------- 构建 ----------
    def _build_views(self):
        self.stack = QStackedWidget()
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(False)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        tb = _TabBar()
        tb.setDrawBase(False)
        tb.setElideMode(Qt.TextElideMode.ElideRight)
        tb.setExpanding(False)
        tb.setUsesScrollButtons(True)
        tb.setIconSize(QSize(18, 18))
        tb.sig_middle_close.connect(self._close_tab)     # 中键点标签 = 关闭
        tb.sig_rename.connect(self.rename_tab)           # 双击标签 = 重命名
        tb.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tb.customContextMenuRequested.connect(self._tab_menu)
        self.tabs.setTabBar(tb)
        self.tabs.currentChanged.connect(self._tab_changed)

        corner = QWidget()
        corner.setObjectName("TabCorner")
        self.b_tab_new = QToolButton()
        self.b_tab_new.setToolTip("新建会话（Ctrl+N）")
        self.b_tab_new.setCursor(Qt.CursorShape.PointingHandCursor)
        self.b_tab_new.clicked.connect(self.open_new_dialog)
        cl = QHBoxLayout(corner)
        cl.setContentsMargins(0, 0, 6, 0)
        cl.addWidget(self.b_tab_new)
        self.tabs.setCornerWidget(corner, Qt.Corner.TopRightCorner)

        self.welcome = WelcomeWidget(self.open_new_dialog, self.open_settings)
        self.stack.addWidget(self.welcome)   # 0
        self.stack.addWidget(self.tabs)      # 1
        self.stack.setCurrentIndex(0)

    def _build_sidebar(self):
        self.sidebar = SessionSidebar()
        vsplit = QSplitter(Qt.Orientation.Horizontal)
        vsplit.addWidget(self.sidebar)
        vsplit.addWidget(self.stack)
        vsplit.setStretchFactor(0, 0)
        vsplit.setStretchFactor(1, 1)
        vsplit.setChildrenCollapsible(False)
        vsplit.setSizes([240, 1060])
        vsplit.setHandleWidth(1)
        self.vsplit = vsplit
        holder = QWidget()
        hl = QHBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(vsplit)
        self.setCentralWidget(holder)

    def _act(self, name, text, ck="text", checkable=False, tip=""):
        a = QAction(icons.icon(name, theme.U(ck)), text, self)
        if checkable:
            a.setCheckable(True)
        if tip:
            a.setToolTip(tip)
        self._themed.append((a, name, ck))
        return a

    def _build_toolbar_menu(self):
        tb = self.addToolBar("main")
        self.tb = tb                      # 状态联动里要按动作找工具栏上的按钮（藏/显示）
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        tb.setIconSize(QSize(18, 18))

        # 本地终端（MobaXterm 的「Start local terminal」）：主体一点就开上次用的 shell；
        # 右边的小箭头列出本机检测到的 shell，选哪个就记住哪个
        self.b_local = QToolButton()
        self.b_local.setObjectName("LocalBtn")
        self.b_local.setText("本地终端")
        self.b_local.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.b_local.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.b_local.setAutoRaise(True)
        self.b_local.setIconSize(QSize(18, 18))
        self.b_local.setToolTip("打开本机的 shell（PowerShell / CMD）\n"
                                "右边的小箭头可以换别的 shell")
        self.m_local = QMenu(self.b_local)
        self.m_local.aboutToShow.connect(self._fill_local_menu)
        self.b_local.setMenu(self.m_local)
        self.b_local.clicked.connect(lambda: self.open_local_terminal())

        a_new = self._act("plus", "新建会话", tip="新建会话（Ctrl+N）")
        a_new.setShortcut(QKeySequence("Ctrl+N"))
        a_new.triggered.connect(self.open_new_dialog)
        # 断开 / 重新连接不在工具栏上（v9：和断开提示条上的按钮重复，删了）。
        # 连着的关法：标签叉叉 / Ctrl+W；断了之后提示条上有「重新连接 R」和「退出 Q」。
        self.a_sidebar = self._act("sidebar", "会话栏", checkable=True,
                                   tip="显示 / 隐藏会话栏（Ctrl+Shift+B）")
        self.a_sidebar.setChecked(True)     # 打开就显示会话栏：这个显隐不再记忆到配置
        self.a_sidebar.toggled.connect(self._toggle_sidebar)
        self.a_transfer = self._act("repeat", "传输队列", checkable=True)
        self.a_transfer.toggled.connect(self._toggle_transfer)
        self.a_log = self._act("file-text", "记录日志", checkable=True,
                               tip="把当前会话的输出原样记录到 logs/ 目录\n"
                                   "记录中和停止后状态栏右边都会保留日志文件按钮，方便直接打开查看")
        self.a_log.toggled.connect(self._toggle_log)
        self.a_settings = self._act("settings", "设置", tip="主题 / 终端字体 / 语法高亮")
        self.a_settings.triggered.connect(self.open_settings)
        self.b_font_dn = QToolButton()
        self.b_font_dn.setText("A-")
        self.b_font_dn.setToolTip("终端字体减小")
        self.b_font_dn.clicked.connect(lambda: self._font_delta(-1))
        self.b_font_up = QToolButton()
        self.b_font_up.setText("A+")
        self.b_font_up.setToolTip("终端字体加大")
        self.b_font_up.clicked.connect(lambda: self._font_delta(1))

        # 工具栏顺序（2026-12-22 用户定的前三）：新建会话、会话栏、本地终端
        tb.addAction(a_new)
        tb.addAction(self.a_sidebar)
        tb.addWidget(self.b_local)
        tb.addSeparator()
        tb.addAction(self.a_transfer)
        tb.addSeparator()
        tb.addAction(self.a_log)
        tb.addWidget(self.b_font_dn)
        tb.addWidget(self.b_font_up)
        tb.addSeparator()
        tb.addAction(self.a_settings)
        # 菜单栏删了（v9：和工具栏重复）。没重复的几个入口都有别的去处：
        # 新建会话在工具栏最左、本地终端第三（都有按钮）；编辑会话 = 会话栏右键；
        # 清屏 = 终端右键；退出 = 窗口叉叉。剩下的「关于」通过伸缩占位右对齐到
        # 工具栏最右（窗口关闭按钮下方）。
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        spacer.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        spacer.setStyleSheet("background: transparent;")
        tb.addWidget(spacer)
        self.a_about = self._act("info", "关于", tip="关于 MoyeTerm")
        self.a_about.triggered.connect(self._about)
        tb.addAction(self.a_about)

    def _build_dock(self):
        self.dock = QDockWidget("传输队列", self)
        self.dock.setAllowedAreas(Qt.DockWidgetArea.BottomDockWidgetArea
                                  | Qt.DockWidgetArea.TopDockWidgetArea)
        self.transfer_panel = TransferPanel()
        self.dock.setWidget(self.transfer_panel)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.dock)
        self.dock.hide()

    def _sep(self):
        f = QFrame()
        f.setObjectName("StatusSep")
        f.setFrameShape(QFrame.Shape.NoFrame)
        f.setFixedHeight(18)
        return f

    def _build_statusbar(self):
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.led = ConnLabel()
        self.lbl_msg = ElideLabel("")
        self.stats = StatsBar()
        self.stats.hide()
        self.stats.sig_click.connect(self._stats_clicked)
        self.lbl_term = QLabel("")
        self.lbl_term.setObjectName("StatusDim")
        self.lbl_enc = QLabel("UTF-8")
        self.lbl_enc.setObjectName("StatusDim")
        # 日志指示器：当前会话的日志文件在这儿（点开文件；小箭头里是目录 / 路径 / 停止）
        self.log_chip = LogChip()
        self.log_chip.sig_stop.connect(lambda: self.a_log.setChecked(False))
        self.log_chip.sig_message.connect(self.set_status)
        # 固定分区：左=连接状态，中=临时消息（吃掉剩余宽度），右=日志/监控/终端尺寸/编码
        sb.addWidget(self.led)
        sb.addWidget(self._sep())
        sb.addWidget(self.lbl_msg, 1)
        sb.addPermanentWidget(self.log_chip)
        sb.addPermanentWidget(self._sep())
        sb.addPermanentWidget(self.stats)
        sb.addPermanentWidget(self._sep())
        sb.addPermanentWidget(self.lbl_term)
        sb.addPermanentWidget(self.lbl_enc)
        self._msg_timer = QTimer(self)
        self._msg_timer.setSingleShot(True)
        self._msg_timer.timeout.connect(lambda: self.lbl_msg.setText(""))
        self._sync_active_ui(None)
        self.set_status("左侧双击会话连接，或 Ctrl+N 新建。")

    def _wire_sidebar(self):
        s = self.sidebar
        s.sig_connect.connect(self._connect_saved)
        s.sig_quick.connect(self.connect_rec)       # (记录, 运行时口令)
        s.sig_status.connect(self.set_status)
        s.sig_new.connect(self.open_new_dialog)
        s.sig_edit.connect(lambda rec: self.open_edit_dialog(rec))
        s.sig_duplicate.connect(self._duplicate)
        s.sig_delete.connect(self._delete_session)
        s.sig_fold_requested.connect(lambda: self.a_sidebar.setChecked(False))

    def _build_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+W"), self, self._close_active_tab)
        QShortcut(QKeySequence("Ctrl+Shift+B"), self,
                  lambda: self.a_sidebar.setChecked(not self.a_sidebar.isChecked()))
        QShortcut(QKeySequence("Ctrl+Tab"), self, lambda: self._cycle_tab(1))
        QShortcut(QKeySequence("Ctrl+Shift+Tab"), self, lambda: self._cycle_tab(-1))

    # ---------- 主题 ----------
    def _init_theme(self):
        self._apply_theme()
        try:
            QGuiApplication.styleHints().colorSchemeChanged.connect(
                self._on_scheme_changed)
        except Exception:
            pass

    def _on_scheme_changed(self, *_):
        if (self.settings.get("theme") or "auto") == "auto":
            self._apply_theme()

    def _apply_theme(self):
        pref = self.settings.get("theme") or "auto"
        if pref == "auto":
            try:
                mode = ("dark" if QGuiApplication.styleHints().colorScheme()
                        == Qt.ColorScheme.Dark else "light")
            except Exception:
                mode = "light"
        else:
            mode = pref
        theme.set_mode(mode)
        app = QApplication.instance()
        app.setPalette(theme.make_palette())
        app.setStyleSheet(theme.make_app_qss())
        self.sidebar.setStyleSheet(theme.make_side_qss())
        self.sidebar.apply_theme()
        self.welcome.apply_theme()
        self.transfer_panel.apply_theme()
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if isinstance(w, SessionView):
                w.terminal.apply_theme()
                if w.sftp is not None:
                    w.sftp.apply_theme()
                self._refresh_tab(w)
        for obj, name, ck in self._themed:
            obj.setIcon(icons.icon(name, theme.U(ck), 16))
        self.b_tab_new.setIcon(icons.icon("plus", theme.U("text2"), 16))
        self.b_local.setIcon(icons.icon("local", theme.U("text"), 18))
        self.log_chip.apply_theme()
        self.led.update()
        self.stats.update()
        tooltip.refresh()                               # 正显示着的悬浮提示按新配色重画

    # ---------- 设置 / 语法高亮 ----------
    def open_settings(self):
        dlg = SettingsDialog(self.settings, self,
                             on_edit_keywords=self._edit_keywords,
                             on_view_syntax=self.open_syntax_detail)
        if dlg.exec() != SettingsDialog.DialogCode.Accepted:
            return
        vals = dlg.result_values()
        for k, v in vals.items():
            self.settings.set(k, v)
        self.settings.save()
        self._apply_theme()
        syntax.refresh_custom()          # 关键字规则可能在对话框里改过
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if isinstance(w, SessionView):
                w.terminal.set_terminal_font(vals["font_family"], vals["font_pt"])
                w.terminal.set_syntax(vals["syntax"], force=True)
                w.terminal.set_ime_enabled(vals.get("ime", True))
        d = syntax.get(vals["syntax"])
        self.set_status("设置已保存：%s主题 · %s %dpt · 语法高亮：%s"
                        % ("" if vals["theme"] == "auto" else
                           ("夜间" if vals["theme"] == "dark" else "浅色"),
                           vals["font_family"], vals["font_pt"],
                           d.title if d is not None else "关闭"))

    def set_syntax(self, key):
        """终端右键菜单切了语法高亮定义：存盘并对所有标签生效。"""
        key = key if syntax.is_valid(key) else syntax.DEFAULT
        if self.settings.get("syntax") == key:
            return
        self.settings.set("syntax", key)
        self.settings.save()
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if isinstance(w, SessionView):
                w.terminal.set_syntax(key)
        d = syntax.get(key)
        self.set_status("语法高亮：%s%s" % (d.title if d is not None else "关闭",
                                           "（点击终端右键可更换或关闭）"
                                           if d is not None else ""))

    def _edit_keywords(self):
        """从设置/规则详情对话框进来：只编辑规则；若当前已启用自定义关键字则立刻刷新终端。"""
        if CustomSyntaxDialog(self.settings, self).exec() == QDialog.DialogCode.Accepted:
            if self.settings.get("syntax") == "custom":
                for w in self._views():
                    w.terminal.set_syntax("custom", force=True)

    def open_syntax_detail(self, key=None):
        """查看各套语法高亮配置的详细规则，支持切换浏览与实时预览。"""
        if not key:
            key = self.settings.get("syntax") or syntax.DEFAULT
        SyntaxDetailDialog(self.settings, key, self, on_edit_custom=self._edit_keywords).exec()

    def open_custom_syntax(self):
        """编辑自定义关键字；确定后立刻启用「自定义关键字」这套定义。"""
        dlg = CustomSyntaxDialog(self.settings, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.settings.set("syntax", "custom")
        self.settings.save()
        for w in self._views():
            w.terminal.set_syntax("custom", force=True)
        d = syntax.get("custom")
        self.set_status("自定义关键字已保存并启用：%s" % (d.desc if d is not None else ""))

    def set_ime(self, on):
        """输入法开关：存盘并对所有终端生效。"""
        on = bool(on)
        if self.settings.get("ime") != on:
            self.settings.set("ime", on)
            self.settings.save()
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if isinstance(w, SessionView):
                w.terminal.set_ime_enabled(on)
        self.set_status("输入法已%s%s" % ("开启" if on else "关闭",
                                         "" if on else "：按键直接发出，不再进输入法"))

    def set_telnet_echo(self, view, on):
        """终端右键菜单里的「本地回显」（Telnet / 串口有这一项）：立刻生效并存回会话记录。"""
        mode = "on" if on else "off"
        view.session.set_echo(mode)
        rec = self.store.get(view.params.get("sid")) if view.params.get("sid") else None
        if rec is not None:
            rec["telnet_echo" if view.protocol == "telnet" else "serial_echo"] = mode
            self.store.upsert(rec)
        self.set_status("本地回显已%s%s" % (
            "开启" if on else "关闭",
            "：出现重复字符就关掉；服务器不回显就打开"))

    # ---------- 状态栏 ----------
    def set_status(self, msg):
        """临时消息：显示在状态栏中间的固定分区，若干秒后自动消失。"""
        self.lbl_msg.setText(msg or "")
        if msg:
            self._msg_timer.start(_MSG_SECONDS * 1000)
        else:
            self._msg_timer.stop()

    def on_term_resized(self, view, c, r):
        if view is self.active_view():
            self.lbl_term.setText("%d×%d" % (c, r))

    def on_stats(self, view, d):
        if view is not self.active_view():
            return
        self.stats.set_values(d)
        if view.session.is_connected:
            self.stats.show()

    def _stats_clicked(self, key):
        """点了监控条的哪一项：只有「磁盘」有反应——手动刷新一次远端根分区占用。"""
        if key != "disk":
            return
        v = self.active_view()
        s = v.session if v is not None else None
        if s is None or not s.is_connected or not hasattr(s, "refresh_disk"):
            return
        if s.refresh_disk():
            self.set_status("正在查询远端根分区占用…")

    # ---------- 会话 ----------
    def _resolve_params(self, rec, runtime=None):
        """会话记录 -> 连接参数。没存密码的 SSH / FTP 在这里弹框要密码；取消返回 None。"""
        runtime = runtime or {}
        proto = protocols.of(rec)
        p = {
            "sid": rec.get("id"),
            "name": rec.get("name") or rec.get("host"),
            "protocol": proto,
            "host": rec.get("host"),
            "port": int(rec.get("port") or protocols.default_port(proto)),
            "username": rec.get("username") or protocols.default_user(proto),
        }
        if proto == "tftp":
            p["tftp_dir"] = rec.get("tftp_dir") or ""
            return p
        if proto == "serial":
            p["serial"] = protocols.serial_config(rec)
            p["echo"] = "on" if rec.get("serial_echo") == "on" else "off"
            return p
        if proto == "telnet":
            p["echo"] = rec.get("telnet_echo") or "auto"
            p["password"] = runtime.get("password") or self.store.get_secret(rec, "password_enc")
            return p       # Telnet 没有密码也不问：到提示符那里手动输
        if proto == "ftp":
            p["passive"] = rec.get("ftp_passive", True) is not False
            p["tls"] = bool(rec.get("ftp_tls"))
            p["encoding"] = rec.get("ftp_encoding") or "utf-8"
        if proto == "ssh":
            p["auth"] = rec.get("auth", "password")
            p["compress"] = bool(rec.get("ssh_compress"))     # 会话设置里的「压缩」
            if p["auth"] == "key":
                p["key_path"] = rec.get("key_path") or ""
                kp = runtime.get("key_passphrase") or self.store.get_secret(rec, "key_pass_enc")
                p["key_passphrase"] = kp or ""
                return p
        pw = runtime.get("password") or self.store.get_secret(rec, "password_enc")
        if not pw:
            anonymous = proto == "ftp" and (p["username"] or "anonymous") == "anonymous"
            if not anonymous:
                text, ok = QInputDialog.getText(
                    self, "输入密码",
                    "%s@%s:%s 的密码：" % (p["username"], p["host"], p["port"]),
                    QLineEdit.EchoMode.Password)
                if not ok:
                    return None
                pw = text
        p["password"] = pw or ""
        return p

    def connect_rec(self, rec, runtime=None):
        p = self._resolve_params(rec, runtime)
        if p is None:
            return
        view = SessionView(self, p)
        # 「正在连接」要在标签页显示之前说：TFTP 建出来就是已连接，连上的那一下会把这句话清掉
        self.set_status("正在连接 %s …" % view.session_key())
        self._add_view(view, p.get("name") or p["host"])

    def open_local_terminal(self, shell_id=None):
        """开一个本地终端标签页（MobaXterm 的「Start local terminal」）。

        shell_id 是下拉里选的那个；没给就用上次用的（没有记录就用 Windows PowerShell）。
        选过的记下来，下次点主体直接开它。"""
        shells = local_shells.detect_shells()
        shell = local_shells.pick(shells, shell_id or self.settings.get("local_shell"))
        if shell is None:
            QMessageBox.warning(self, "本地终端",
                                "没有找到可以打开的 shell。\n"
                                "需要 PowerShell（系统自带）或 CMD。")
            return
        if self.settings.get("local_shell") != shell["id"]:
            self.settings.set("local_shell", shell["id"])
            self.settings.save()
        p = {"sid": None, "name": shell["title"], "protocol": "local", "shell": shell["id"],
             "host": "", "port": 0, "username": ""}
        self._add_view(SessionView(self, p), shell["title"])

    def _fill_local_menu(self):
        """本地终端的小箭头弹出来之前：列出本机检测到的 shell，当前默认的那个打勾。"""
        m = self.m_local
        m.clear()
        shells = local_shells.detect_shells()
        if not shells:
            m.addAction("没有找到可以打开的 shell").setEnabled(False)
            return
        cur = local_shells.pick(shells, self.settings.get("local_shell"))
        for sh in shells:
            a = m.addAction(sh["title"])
            a.setCheckable(True)
            a.setChecked(cur is not None and sh["id"] == cur["id"])
            a.setToolTip(sh["path"] + ("\n发行版 " + sh["distro"] if sh.get("distro") else ""))
            a.triggered.connect(lambda _c=False, sid=sh["id"]: self.open_local_terminal(sid))

    def _add_view(self, view, name):
        """建好的会话标签页放进标签栏并切过去。"""
        idx = self.tabs.addTab(view, icons.tab_icon("connecting", view.protocol), name)
        self.tabs.tabBar().setTabButton(idx, QTabBar.ButtonPosition.RightSide,
                                        view.btn_close)
        self.tabs.setCurrentIndex(idx)
        self.stack.setCurrentIndex(1)
        view.terminal.setFocus()
        self._refresh_tab(view)
        self._update_opened()

    def _connect_saved(self, rec):
        self.connect_rec(rec)

    def _refresh_tab(self, view):
        for i in range(self.tabs.count()):
            if self.tabs.widget(i) is view:
                self.tabs.setTabIcon(i, icons.tab_icon(view.state, view.protocol))
                self.tabs.setTabText(i, view.display_name())
                self.tabs.setTabToolTip(i, "%s · %s" % (view.display_name(),
                                                         view.session_key()))
        view.btn_close.setIcon(icons.icon("x", theme.U("text2"), 14))

    def save_session_field(self, sid, key, value):
        """把面板里改的一项设置存回会话记录（比如 TFTP 的保存目录）。"""
        rec = self.store.get(sid) if sid else None
        if rec is None:
            return
        if rec.get(key) == value:
            return
        rec[key] = value
        self.store.upsert(rec)
        self.sidebar.reload()

    def _update_opened(self):
        self.sidebar.set_opened(w.session_key() for w in self._views())

    def _views(self):
        return [self.tabs.widget(i) for i in range(self.tabs.count())
                if isinstance(self.tabs.widget(i), SessionView)]

    def on_session_state(self, view, st):
        self._refresh_tab(view)
        name = view.display_name()
        local = view.protocol == "local"     # 本地终端不是「连接」，话说得不一样
        if st == "connected":
            view.session.resize(view.terminal.cols, view.terminal.rows)
            self.set_status("本地终端已打开：左边是本机的文件面板，跟着终端的当前目录走"
                            if local else "")   # 连接状态由左侧状态灯常驻显示，不留旧消息
            if view is self.active_view():
                view.terminal.setFocus()
                # MobaXterm 行为：连接成功后自动收起左侧会话栏
                if self.sidebar.isVisible() and not getattr(self, "_no_autocollapse", False):
                    self.a_sidebar.setChecked(False)
        elif st == "connecting":
            # 只有手动重连会走到这里（头一次连接在 connect_rec 里已经说过「正在连接」）
            self.set_status(("正在重新打开 %s …" if local else "正在重新连接 %s …") % name)
        elif st == "closed":
            again = "按 R 重新打开，或点「重新连接」" if local else "想再连：在终端里按 R，或点「重新连接」"
            if view.session.closed_by_user:
                self.set_status(("本地终端已关闭：%s —— %s" if local
                                 else "已断开 %s —— %s") % (name, again))
            elif view.last_error:
                self.set_status(("启动失败：%s" if local else "连接失败：%s")
                                % view.last_error)
            else:
                self.set_status(("本地终端已退出：%s —— %s" if local
                                 else "连接已断开：%s —— %s") % (name, again))
        if view is self.active_view():
            self._sync_active_ui(view)

    def active_view(self):
        w = self.tabs.currentWidget()
        return w if isinstance(w, SessionView) else None

    def _sync_active_ui(self, view):
        if view is None:
            self.led.set_state("未连接", "led_gray")
            self.lbl_term.setText("")
            self.lbl_term.setVisible(True)
            self.stats.clear()
            self.stats.hide()
            self.transfer_panel.bind(None)
            self.a_log.blockSignals(True)
            self.a_log.setChecked(False)
            self.a_log.blockSignals(False)
            self.log_chip.set_path(None, False)
            return
        on = view.session.is_connected
        if on:
            self.led.set_state("已连接 %s" % view.session_key(), "led_green")
        elif view.state == "connecting":
            self.led.set_state("连接中 %s …" % view.session_key(), "led_amber")
        elif view.last_error:
            self.led.set_state("连接失败 %s" % view.session_key(), "led_red")
        else:
            self.led.set_state("未连接 %s" % view.session_key(), "led_gray")
        # 终端尺寸只对能输入的协议有意义；资源监控只有 SSH 会话才有
        self.lbl_term.setVisible(view.protocol in protocols.TERMINALS)
        if view.protocol in protocols.TERMINALS:
            self.lbl_term.setText("%d×%d" % (view.terminal.cols, view.terminal.rows))
        self.stats.set_values(view.stats)
        self.stats.setVisible(on and getattr(view.session, "has_stats", False))
        self.transfer_panel.bind(view.manager)
        self.a_log.blockSignals(True)
        self.a_log.setChecked(view.log_enabled)
        self.a_log.blockSignals(False)
        self.log_chip.set_path(view.log_path, view.log_enabled)      # 日志指示器跟着当前标签（含已停止保留状态）

    # ---------- 标签页 ----------
    def _tab_changed(self, _idx):
        self._sync_active_ui(self.active_view())
        v = self.active_view()
        if v is not None:
            v.terminal.setFocus()

    def _cycle_tab(self, d):
        n = self.tabs.count()
        if n > 1:
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + d) % n)

    def _close_tab(self, idx):
        w = self.tabs.widget(idx)
        if self._tab_editor is not None and self._tab_editor[1] is w:
            # 正在改名的标签被关掉：改名作废。不然等输入框失焦时再来找这个页面，它已经被删了
            self._rename_done(False)
        if isinstance(w, SessionView):
            w.shutdown()
        self.tabs.removeTab(idx)
        if isinstance(w, SessionView):
            # removeTab 只把页摘下来、不删（页面还挂在标签栏的内部堆栈上）：
            # 不自己删的话，每个关掉的会话页（终端缓冲 + 回看历史 + 语法缓存）
            # 都留到进程退出，内存随开关页单调涨
            w.deleteLater()
        self._update_opened()
        if self.tabs.count() == 0:
            self.stack.setCurrentIndex(0)
            self._sync_active_ui(None)

    def _close_view(self, view):
        for i in range(self.tabs.count()):
            if self.tabs.widget(i) is view:
                self._close_tab(i)
                return

    def _close_active_tab(self):
        i = self.tabs.currentIndex()
        if i >= 0:
            self._close_tab(i)

    # ---------- 标签页重命名（右键菜单，或双击标签） ----------
    def _tab_menu(self, pos):
        tb = self.tabs.tabBar()
        idx = tb.tabAt(pos)
        view = self.tabs.widget(idx) if idx >= 0 else None
        if not isinstance(view, SessionView):
            return
        m = QMenu(self)
        for text, fn in self._tab_menu_items(view):
            m.addAction(text, fn)
        m.exec(tb.mapToGlobal(pos))

    def _tab_menu_items(self, view):
        """标签右键菜单的条目：[(文字, 动作)]。"""
        items = [("重命名标签页", lambda: self.rename_tab(self.tabs.indexOf(view)))]
        if view.custom_name:
            items.append(("恢复默认名称", lambda: self._set_tab_name(view, None)))
        return items

    def _set_tab_name(self, view, name):
        view.custom_name = name
        self._refresh_tab(view)

    def rename_tab(self, idx):
        """就地改标签名：在标签上盖一个输入框，预填当前的名字并全选。
        只是这个标签页的名字，不写回会话记录；关掉标签页就没了。"""
        tb = self.tabs.tabBar()
        view = self.tabs.widget(idx) if 0 <= idx < self.tabs.count() else None
        if not isinstance(view, SessionView) or self._tab_editor is not None:
            return
        ed = _RenameEdit(tb)
        ed.setObjectName("TabRename")
        ed.setGeometry(tb.tabRect(idx).adjusted(5, 3, -5, -3))
        ed.setText(view.display_name())
        ed.selectAll()
        self._tab_editor = (ed, view)
        ed.sig_done.connect(self._rename_done)
        ed.show()
        ed.setFocus(Qt.FocusReason.OtherFocusReason)

    def _rename_done(self, ok):
        ed, view = self._tab_editor or (None, None)
        self._tab_editor = None
        if ed is None:
            return
        text = ed.text().strip()
        ed.hide()
        ed.deleteLater()
        if ok:
            # 清空后回车 = 恢复默认名字
            self._set_tab_name(view, text or None)
        if self.active_view() is view:
            view.terminal.setFocus()

    def disconnect_active(self):
        v = self.active_view()
        if v:
            self.set_status("正在断开…")     # 先说这句：FTP/TFTP 同步就发 closed，会把它换成「已断开」
            v.session.close()

    def _toggle_active(self):
        """工具栏 / 会话菜单的那个按钮：连着就断开，还在连就取消，断了就重新连接。"""
        v = self.active_view()
        if v is None:
            return
        if v.session.is_connected or v.state == "connecting":
            self.disconnect_active()
        else:
            self.reconnect_view(v)

    def reconnect_active(self):
        return self.reconnect_view(self.active_view())

    def reconnect_view(self, view):
        """手动重连。终端里的按钮、R / 回车 / Ctrl+Shift+R、右键菜单、工具栏都走到这里。"""
        if view is None or view.state != "closed" or view.session.is_connected:
            return False
        if not self._reask_password(view):
            return False
        return view.reconnect()

    def _reask_password(self, view):
        """上次是认证失败的：重连前再问一次，不然只会再失败一遍。
        留空 = 沿用上次的；取消 = 这次不重连了。"""
        err = view.last_error or ""
        if not any(k in err for k in ("认证失败", "登录被拒绝")):
            return True
        p = view.params
        key = None
        if view.protocol == "ssh":
            key = "key_passphrase" if p.get("auth") == "key" else "password"
        elif view.protocol == "ftp" and (p.get("username") or "anonymous") != "anonymous":
            key = "password"
        elif view.protocol == "telnet" and p.get("username"):
            key = "password"
        if key is None:
            return True
        label = "密钥口令" if key == "key_passphrase" else "密码"
        text, ok = QInputDialog.getText(
            self, "重新输入%s" % label,
            "%s 的%s（留空 = 沿用上次的）：" % (view.session_key(), label),
            QLineEdit.EchoMode.Password)
        if not ok:
            return False
        if text:
            p[key] = text
            view.session.params[key] = text      # 会话里存的是参数的一份拷贝
        return True

    # ---------- 对话框/侧栏 ----------
    def open_new_dialog(self):
        dlg = ConnectDialog(self)
        if dlg.exec() != ConnectDialog.DialogCode.Accepted:
            return
        rec, runtime = dlg.result_record()
        self.store.upsert(rec)
        self.sidebar.reload()
        self._update_opened()
        self.connect_rec(rec, runtime)

    def open_edit_dialog(self, rec):
        dlg = ConnectDialog(self, rec)
        if dlg.exec() != ConnectDialog.DialogCode.Accepted:
            return
        new_rec, _ = dlg.result_record()
        self.store.upsert(new_rec)
        self.sidebar.reload()
        self._update_opened()
        self.set_status("会话已保存：%s（重新连接生效）" % new_rec["name"])

    def _duplicate(self, rec):
        r = dict(rec)
        r["id"] = None
        r["name"] = (rec.get("name") or rec["host"]) + " 副本"
        self.store.upsert(r)
        self.sidebar.reload()

    def _delete_session(self, rec):
        if QMessageBox.question(
                self, "删除会话", "删除会话「%s」？" % rec.get("name"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                ) != QMessageBox.StandardButton.Yes:
            return
        self.store.delete(rec["id"])
        self.sidebar.reload()

    def _about(self):
        QMessageBox.about(self, "关于 MoyeTerm", _about_text())

    # ---------- 工具动作 ----------
    def _toggle_sidebar(self, on):
        # 显隐只管这个窗口：每次打开程序都显示会话栏（v9 用户要求），不记忆到配置
        self.sidebar.setVisible(on)
        if on:
            v = self.active_view()
            if v is not None:
                v.terminal.setFocus()

    def _toggle_transfer(self, on):
        self.dock.setVisible(on)
        if on:
            self.transfer_panel.bind(self.active_view().manager if self.active_view() else None)

    def _toggle_log(self, on):
        v = self.active_view()
        if v is None:
            self.a_log.setChecked(False)
            return
        if on:
            path = new_session_log_path(v.display_name())
            try:
                v.session.start_log(path)
            except OSError as e:
                v.session.stop_log()
                self.a_log.setChecked(False)       # 文件都建不出来：按钮弹回去
                self.set_status("日志文件建不了：%s" % e)
                return
            v.log_enabled = True
            v.log_path = path
            # 完整的路径不在这里念了（这一格会消失、窄了还被截断）：状态栏右边的
            # 「日志」指示器常驻，点一下就打开文件，小箭头里有目录
            self.log_chip.set_path(path, True)
            self.set_status("已开始记录日志")
        else:
            v.session.stop_log()
            v.log_enabled = False
            # 停止记录后保留 v.log_path 和状态栏按钮，方便直接打开/定位刚才的日志文件
            self.log_chip.set_path(v.log_path, False)
            self.set_status("日志已停止")

    def _font_delta(self, d):
        v = self.active_view()
        if v is None:
            return
        pt = v.terminal.font_pt + d
        v.terminal.set_font_pt(pt)
        self.settings.set("font_pt", pt)
        self.settings.save()
        self.set_status("终端字号：%d" % v.terminal.font_pt)

    # ---------- 退出 ----------
    @staticmethod
    def _geometry_on_screen(geo):
        """标题栏那一行至少要落在某块屏幕的工作区内，窗口才找得回来。"""
        try:
            x, y, w, h = (int(v) for v in geo)
        except (TypeError, ValueError):
            return False
        if w < 400 or h < 300:
            return False
        title = QPoint(x + w // 2, y + 8)
        mid = QPoint(x + w // 2, y + h // 2)
        return any(s.availableGeometry().contains(p) for s in QGuiApplication.screens()
                   for p in (title, mid))

    def closeEvent(self, e):
        # normalGeometry()：最大化时记的也是还原后的普通窗口大小
        g = self.normalGeometry()
        self.settings.set("geometry", [g.x(), g.y(), g.width(), g.height()])
        self.settings.set("side_split", self.vsplit.sizes())
        self.settings.save()
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if isinstance(w, SessionView):
                w.shutdown()
        super().closeEvent(e)
