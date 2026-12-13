# -*- coding: utf-8 -*-
"""终端控件：pyte 终端仿真 + QPainter 渲染 + 自定义回看缓冲。

观感：白底黑字（夜间=深底亮字）、经典 ANSI 色、竖条光标、选中即复制、
MobaXterm 同款的全终端语法着色（见 syntax.py）、网址单击打开、全部输出里查找。
"""
import bisect
import os
import re
import time
import unicodedata
import urllib.parse

import pyte
from PySide6.QtCore import (QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer, QUrl,
                            Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QFontMetrics, QFontMetricsF,
                           QGuiApplication, QInputMethodEvent, QKeySequence, QPainter,
                           QPen, QShortcut)
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from . import icons
from . import syntax
from . import theme
from .find_bar import FindBar
from .theme import TERM_PAD_X, TERM_PAD_Y

_SCROLL_LINES = 5000  # 回看行数
_SYN_CACHE_MAX = 6000 # 语法命中缓存（按行文本）
_DBG = bool(os.environ.get("MOYETERM_DBG") or os.environ.get("MOBALITE_DBG"))

# 查找：全部命中 / 当前命中的底色（带透明度，盖在终端底色上）
_FIND_FILL = (255, 201, 60, 70)
_FIND_CUR_FILL = (255, 152, 0, 185)
_FIND_CUR_LINE = "#ff9800"


class _Row(list):
    """滚出屏幕的一行（格子列表）。text / low 是这一行的文字和它的小写形式，第一次用到才算。"""
    __slots__ = ("lid", "text", "low")


class BacklogScreen(pyte.Screen):
    """在整屏滚动时把滚出的行（含颜色属性）收进 backlog，供向上回看。

    scrolled：一共滚出过多少行。回看历史里的行按它往下编号（最早的回看行是
    scrolled - len(backlog)），屏幕第 y 行的行号是 scrolled + y——查找靠行号认行，
    新输出把内容顶上去之后，同一行内容的行号不变。"""

    def __init__(self, columns, lines, backlog=_SCROLL_LINES):
        super().__init__(columns, lines)
        import collections
        self.backlog = collections.deque(maxlen=backlog)
        self.scrolled = 0

    def index(self):
        # 无滚动区且光标在底行 => 整屏上滚，第 0 行将被滚出
        if self.margins is None and self.cursor.y == self.lines - 1:
            row = _Row(self.buffer[0][x] for x in range(self.columns))
            row.lid = self.scrolled
            row.text = row.low = None
            self.scrolled += 1
            self.backlog.append(row)
        super().index()


_NAV = {
    Qt.Key.Key_Up: b"\x1b[A", Qt.Key.Key_Down: b"\x1b[B",
    Qt.Key.Key_Right: b"\x1b[C", Qt.Key.Key_Left: b"\x1b[D",
    Qt.Key.Key_Home: b"\x1b[H", Qt.Key.Key_End: b"\x1b[F",
    Qt.Key.Key_Insert: b"\x1b[2~", Qt.Key.Key_Delete: b"\x1b[3~",
    Qt.Key.Key_PageUp: b"\x1b[5~", Qt.Key.Key_PageDown: b"\x1b[6~",
    Qt.Key.Key_F1: b"\x1bOP", Qt.Key.Key_F2: b"\x1bOQ",
    Qt.Key.Key_F3: b"\x1bOR", Qt.Key.Key_F4: b"\x1bOS",
    Qt.Key.Key_F5: b"\x1b[15~", Qt.Key.Key_F6: b"\x1b[17~",
    Qt.Key.Key_F7: b"\x1b[18~", Qt.Key.Key_F8: b"\x1b[19~",
    Qt.Key.Key_F9: b"\x1b[20~", Qt.Key.Key_F10: b"\x1b[21~",
    Qt.Key.Key_F11: b"\x1b[23~", Qt.Key.Key_F12: b"\x1b[24~",
}

_CTRL_KEYS = {
    Qt.Key.Key_Space: b"\x00", Qt.Key.Key_At: b"\x00",
    Qt.Key.Key_BracketLeft: b"\x1b", Qt.Key.Key_Backslash: b"\x1c",
    Qt.Key.Key_BracketRight: b"\x1d", Qt.Key.Key_AsciiCircum: b"\x1e",
    Qt.Key.Key_Underscore: b"\x1f",
}

# 应用光标键模式（DECCKM，ESC[?1h）下方向键和 Home / End 的序列——全屏程序进入时会开这个模式，
# 之后它按 terminfo 只认这一种（xterm 的 kcuu1 = ESC O A）。pyte 把它记在 screen.mode 里，
# 值是模式号左移 5 位：1 << 5
_DECCKM = 1 << 5
_NAV_APP = {
    Qt.Key.Key_Up: b"\x1bOA", Qt.Key.Key_Down: b"\x1bOB",
    Qt.Key.Key_Right: b"\x1bOC", Qt.Key.Key_Left: b"\x1bOD",
    Qt.Key.Key_Home: b"\x1bOH", Qt.Key.Key_End: b"\x1bOF",
}

# 括号粘贴模式（DECSET 2004），同样是模式号左移 5 位。远端开着它的时候，粘贴要用
# ESC[200~ … ESC[201~ 把内容包起来，它才知道这是一次粘贴、不是敲了一串回车
_BP_MODE = 2004 << 5

# 一段完整的 OSC：ESC ] 内容 结尾（BEL 或 ESC \）
_OSC_RX = re.compile(rb"\x1b\]([^\x07\x1b]*)(?:\x07|\x1b\\)")
_OSC_CWD = "9;9;"                            # ConEmu / Windows Terminal / 本程序的本地 shell
_OSC_ITERM = "1337;CurrentDir="              # iTerm2
_OSC_URL = "7;file://"                       # 一类 shell 的写法
_CWD_URL = re.compile(r"^/[A-Za-z]:/")            # file:///C:/Users/x
_CWD_OK = re.compile(r"^([A-Za-z]:[\\/]|\\\\)")   # C:\x、C:/x、\\server\share
_OSC_TAIL_MAX = 8192


def _osc_cwd(body: bytes) -> str:
    """OSC 的内容 -> 当前目录（正斜杠）；不是目录上报、或者对不上本机路径的返回空串。

    认这三种：OSC 9;9;"C:\\path"（ConEmu / Windows Terminal / 本程序的本地 shell）、
    OSC 1337;CurrentDir=path（iTerm2）、OSC 7 file://主机/C:/path。
    OSC 7 报 Linux 路径的那种（WSL 里别的 shell 直接报 /home/x）没法对到本机目录，不认。"""
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return ""
    if text.startswith(_OSC_CWD):
        p = text[len(_OSC_CWD):]
    elif text.startswith(_OSC_ITERM):
        p = text[len(_OSC_ITERM):]
    elif text.startswith(_OSC_URL):
        path = "/" + urllib.parse.unquote(text[len(_OSC_URL):].partition("/")[2])
        if not _CWD_URL.match(path):
            return ""
        p = path[1:]
    else:
        return ""
    p = p.strip().strip('"')
    if not _CWD_OK.match(p):
        return ""
    return p.replace("\\\\", "/").replace("\\", "/")


class TerminalWidget(QWidget):
    sig_input = Signal(bytes)
    sig_resized = Signal(int, int)
    sig_syntax_changed = Signal(str)     # 用户在右键菜单里换了语法高亮定义
    sig_ime_changed = Signal(bool)       # 用户在右键菜单里开关了输入法
    sig_edit_syntax = Signal()           # 右键菜单「自定义关键字…」
    sig_view_syntax = Signal(str)        # 右键菜单「查看规则详情…」
    sig_toggle_echo = Signal(bool)       # 右键菜单「本地回显」（只有 Telnet 会话有这一项）
    sig_reconnect = Signal()             # 断开后点了「重新连接」/ 按了 R、回车、Ctrl+Shift+R
    sig_close = Signal()                 # 断开后按了 Q / 右键菜单「退出」：关掉这个标签
    sig_message = Signal(str)            # 给状态栏的一句话（打开了哪个网址等）
    sig_cwd = Signal(str)                # shell 上报了当前目录（track_cwd 打开时才有）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cols, self._rows = 80, 24
        self._pt = 11
        self._family = "Consolas"
        self.screen = BacklogScreen(self._cols, self._rows)
        self._stream = pyte.ByteStream(self.screen)
        self._connected = False
        self._ever_connected = False            # 连上过至少一次（断开后保留最后一屏）
        self._idle_title = "尚未连接"
        self._idle_sub = "从左侧会话栏双击一个会话，或按 Ctrl+N 新建"
        self._idle_retry = False                # 占位页上画「重新连接」按钮（连不上的时候）
        self._idle_btn = QRect()                # 那个按钮的矩形（点击命中用）
        self._pill_btn = QRect()                # 断开提示条上「重新连接」那一截的矩形
        self._pill_btn2 = QRect()               # 同一条上的「退出」按钮（描边的那截）
        self._reconnecting = False              # 正在重连：提示条只说「正在重新连接」，不给按钮
        self._btn_hover = False
        self._quit_hover = False                # 鼠标停在「退出」按钮上
        self._focused = False
        self._dirty = False
        self._offset = 0                       # 回看偏移（0=底部实时）
        self._sel = None                       # ((x, abs_y), (x, abs_y))
        self._anchor = None
        self._last_dblclick = 0.0
        self._preedit = ""                     # 输入法组字中的文本（还没发给远端）
        self._preedit_pos = 0                  # 组字光标在预编辑文本里的位置
        self._ime = True                       # 允许输入法；关掉 = 按键不进输入法，英文直通
        self._readonly = False                 # 只读台（FTP/TFTP 日志）：按键不发出去
        self._idle_icon = "terminal"           # 占位页的大图标（FTP/TFTP 日志台换成各自的）
        self._local_echo = False               # 本地回显：发出去的按键自己画出来（Telnet 用）
        self._lnm = False                      # 换行回到行首（串口的「LF 自动补回车」）
        self.echo_query = None                 # 回调：当前是否本地回显（右键菜单用；None=没有这项）
        self._qc = {}                          # 颜色名 -> QColor 缓存
        self._wide = {}                       # 字符 -> 是否宽字符 缓存
        self._fonts = {}
        self._syntax_key = syntax.DEFAULT
        self._syntax = syntax.get(self._syntax_key)
        self._syn_cache = {}
        self._over_url = False                 # 鼠标正停在一个网址上（手形光标）
        self._last_key_at = None               # 断开状态下上一个按键是什么时候（判断是不是在连续打字）
        # 查找（回看历史 + 当前屏幕的全部输出）
        self._find_q = ""                      # 要找的文字
        self._find_ci = True                   # 不区分大小写
        self._find_lids = []                   # 有命中的行的行号（升序）
        self._find_hits = {}                   # 行号 -> [(起始列, 结束列), …]
        self._find_cur = None                  # 当前命中 (行号, 起始列)
        self._find_cur_idx = 0                 # 当前命中在全部命中里排第几（从 0 数）
        self._find_done = 0                    # 回看历史已经扫到哪个行号
        self._find_touched = set()             # 上次扫描之后动过的屏幕行
        # 本地终端：截获 shell 上报的当前目录（OSC 9;9 / OSC 7 / OSC 1337;CurrentDir=），
        # 发 sig_cwd 让左边的文件面板跟着走。pyte 自己把 OSC 整段吃掉，所以要在这里先扫一遍
        self.track_cwd = False
        self._osc_tail = b""                   # 上一次输出末尾没收到结尾的那一段 OSC
        # 断开后占位页 / 提示条 / 右键菜单上的字。远程会话是「重新连接 / 退出」，
        # 本地终端说的是「重新打开 / 关闭」（见 SessionView）
        self.retry_text = "重新连接"
        self.quit_text = "退出"             # 提示条上写成「退出 Q」，右键菜单写成「退出（Q）」
        self.gone_text = "连接已断开 · 输出已保留，可继续翻看和复制"
        self._make_base_font()
        self.setFont(self._base_font)
        self._update_metrics()
        self._compute_grid()

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.IBeamCursor)

        # Ctrl+V / Ctrl+Ins / Shift+Ins 粘贴：用系统标准快捷键兜底，
        # 优先级高于 keyPressEvent，绕开 IME/平台差异
        sc = QShortcut(QKeySequence.StandardKey.Paste, self)
        sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        sc.activated.connect(self.paste)

        # 查找条浮在右上角；快捷键同 MobaXterm（Ctrl+Shift+F 打开，F3 / Ctrl+Shift+F3 下一个）
        self._find_bar = FindBar(self)
        self._find_bar.hide()
        self._find_bar.sig_changed.connect(self._find_changed)
        self._find_bar.sig_next.connect(lambda: self._find_step(1))
        self._find_bar.sig_prev.connect(lambda: self._find_step(-1))
        self._find_bar.sig_closed.connect(self.close_find)
        sc = QShortcut(QKeySequence("Ctrl+Shift+F"), self)
        sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        sc.activated.connect(self.open_find)
        self._find_keys = []
        for seq, delta in (("F3", 1), ("Ctrl+Shift+F3", 1), ("Shift+F3", -1)):
            k = QShortcut(QKeySequence(seq), self)
            k.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            k.setEnabled(False)                # 查找条没开时 F3 照常发给远端
            k.activated.connect(lambda d=delta: self._find_step(d))
            self._find_keys.append(k)
        self._find_timer = QTimer(self)
        self._find_timer.setSingleShot(True)
        self._find_timer.setInterval(150)      # 输出刷屏时最多每 150ms 重找一次
        self._find_timer.timeout.connect(self._find_outdated)

        self._paint_timer = QTimer(self)
        self._paint_timer.setInterval(30)
        self._paint_timer.timeout.connect(self._on_paint_timer)
        self._paint_timer.start()

    # ---------- 尺寸/字体 ----------
    def _make_base_font(self):
        self._base_font = QFont(self._family)
        self._base_font.setPointSize(self._pt)
        self._base_font.setFixedPitch(True)
        self._base_font.setStyleHint(QFont.StyleHint.Monospace)

    def _update_metrics(self):
        # 字符的自然步进多半不是整像素（11pt Consolas ≈ 8.06px）。格子按整像素算，
        # 而文本是一段一段画的，按自然步进走的话长行会相对格子网格越漂越远，
        # 着色段接缝处的空格就忽大忽小。给字体补一个字距，让步进正好等于格宽。
        adv = QFontMetricsF(self._base_font).horizontalAdvance("M")
        self._cw = max(4, int(round(adv)))
        self._base_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, self._cw - adv)
        fm = QFontMetrics(self._base_font)
        self._ch = max(6, fm.height() + 2)
        self._ascent = fm.ascent() + 1

    def set_font_pt(self, pt: int):
        self.set_terminal_font(self._family, pt)

    def set_terminal_font(self, family: str, pt: int):
        pt = max(6, min(32, int(pt)))
        family = family or "Consolas"
        if family == self._family and pt == self._pt:
            return
        self._family = family
        self._pt = pt
        self._make_base_font()
        self.setFont(self._base_font)
        self._fonts.clear()
        self._update_metrics()
        self._sel = None
        self._compute_grid(force=True)
        self.update()

    @property
    def font_pt(self):
        return self._pt

    def apply_theme(self):
        """主题切换后调用：清颜色缓存并重绘。"""
        self._qc.clear()
        self._find_bar.apply_theme()
        self.update()

    # ---------- 语法高亮 ----------
    def set_syntax(self, key: str, force: bool = False):
        key = key if syntax.is_valid(key) else syntax.DEFAULT
        if key == self._syntax_key and not force:
            return
        self._syntax_key = key
        self._syntax = syntax.get(key)
        self._syn_cache.clear()
        self.update()

    @property
    def syntax_key(self):
        return self._syntax_key

    def _is_wide(self, ch):
        """是否东亚宽字符（CJK 等）。pyte 给这类字符占两格。"""
        r = self._wide.get(ch)
        if r is None:
            r = unicodedata.east_asian_width(ch) in ("W", "F")
            self._wide[ch] = r
        return r

    def _row_marks(self, text, compact=False):
        c = self._syn_cache.get(text)
        if c is None:
            c = self._syntax.scan(text) if self._syntax is not None else ()
            if len(self._syn_cache) >= _SYN_CACHE_MAX:
                self._syn_cache.clear()
            self._syn_cache[text] = c
        return c

    def _fold(self, cells):
        """一行格子 -> (文字, 下标映射, 各字符占几格)。

        文字是「折叠」过的：宽字符（CJK 等）在 pyte 里占两格——字 + 一个空的占位格，
        折叠后只剩字本身，所以文字下标不等于格子列。有宽字符时返回 cmap / cwid
        （文字下标 -> 起始格列、占几格），没有宽字符时后两项是 None（下标就是列）。
        超出已有格子的部分补空格，补到一整行宽。"""
        ncells = len(cells)
        chars, cmap, cwid = [], None, None
        x = 0
        while x < self._cols:
            cell = cells[x] if x < ncells else None
            data = cell.data if (cell is not None and cell.data) else " "
            span = 2 if (data > "\x7f" and self._is_wide(data) and x + 1 < ncells
                         and not cells[x + 1].data) else 1
            if span == 2:
                if cmap is None:            # 第一个宽字符之前的文字下标就等于格子列
                    cmap, cwid = list(range(len(chars))), [1] * len(chars)
                cwid.append(2)
            elif cmap is not None:
                cwid.append(1)
            if cmap is not None:
                cmap.append(x)
            chars.append(data)
            x += span
        return "".join(chars), cmap, cwid

    def _row_runs(self, cells):
        """一行格子 -> 绘制段。

        run = [前景名, 背景名, 粗, 斜, 下划, 删除, 起始列, 文本, 占格数]。
        先把同样式的相邻格子并成一段，再套上语法命中（MobaXterm 同款：终端里每一行
        都参与着色，输出/历史/当前输入行都算）。"""
        dfg, term_bg = theme.TERM_FG(), theme.TERM_BG()
        runs = []
        cur = None
        ncells = len(cells)
        chars = [] if self._syntax is not None else None   # 每格一个字符（占位格记作空格）
        cchars = cmap = cwid = None               # 折叠掉占位格的文本 + 下标映射
        x = 0
        while x < self._cols:
            cell = cells[x] if x < ncells else None
            data = cell.data if (cell is not None and cell.data) else " "
            if cell is None:
                fgn, bgn, bold, italic, under, strike = (dfg, term_bg, False,
                                                         False, False, False)
            else:
                fgn = self._cname(cell.fg, dfg)
                bgn = self._cname(cell.bg, term_bg)
                if cell.reverse:
                    fgn, bgn = bgn, fgn
                bold = bool(cell.bold)
                italic = bool(cell.italics)
                under = bool(cell.underscore)
                strike = bool(cell.strikethrough)
            # 宽字符（CJK 等）：pyte 占两格——字 + 一个空占位格，这里跨两格画
            span = 2 if (data > "\x7f" and self._is_wide(data) and x + 1 < ncells
                         and not cells[x + 1].data) else 1
            if (cur is not None and cur[0] == fgn and cur[1] == bgn
                    and cur[2] == bold and cur[3] == italic
                    and cur[4] == under and cur[5] == strike
                    and span == 1 and len(cur[7]) == cur[8]):
                cur[7] += data
                cur[8] += 1
            else:
                cur = [fgn, bgn, bold, italic, under, strike, x, data, span]
                runs.append(cur)
            if chars is not None:
                if span == 2:
                    if cchars is None:
                        cchars, cmap, cwid = list(chars), list(range(len(chars))), [1] * len(chars)
                    chars.append(data)
                    cchars.append(data)
                    cmap.append(x)
                    cwid.append(2)
                elif cchars is not None:
                    cchars.append(data)
                    cmap.append(x)
                    cwid.append(1)
                chars.append(data)
            x += span
        if self._syntax is not None:
            marks = self._row_marks("".join(cchars if cchars is not None else chars))
            if marks and cchars is not None:
                # 折叠文本的下标 -> 单元格列（宽字符的命中要连占位格一起算）
                marks = tuple((cmap[s], cmap[e - 1] + cwid[e - 1], c, f)
                              for s, e, c, f in marks)
            if marks:
                runs = self._apply_marks(runs, marks, dfg, term_bg)
        return runs

    @staticmethod
    def _apply_marks(runs, marks, dfg, dbg):
        """把语法命中区间套到绘制段上：只重染「默认前景+默认背景」的格子。"""
        out = []
        mi, nm = 0, len(marks)
        for run in runs:
            fgn, bgn, bold, italic, under, strike, x0, text, span = run
            x1 = x0 + span
            while mi < nm and marks[mi][1] <= x0:
                mi += 1
            if fgn != dfg or bgn != dbg or mi >= nm or marks[mi][0] >= x1:
                out.append(run)
                continue
            if span != len(text):       # 宽字符是不可分的整体：盖到字格就连占位格一起染
                s, e, color, flags = marks[mi]
                out.append((theme.syntax_name(color), bgn, bold or bool(flags & 2),
                            italic, under or bool(flags & 1), strike, x0, text, span))
                continue
            j, pos = mi, x0
            while pos < x1:
                while j < nm and marks[j][1] <= pos:
                    j += 1
                if j < nm and marks[j][0] <= pos:
                    s, e, color, flags = marks[j]
                    e = min(e, x1)
                    out.append((theme.syntax_name(color), bgn, bold or bool(flags & 2),
                                italic, under or bool(flags & 1), strike,
                                pos, text[pos - x0:e - x0], e - pos))
                    pos = e
                else:
                    nxt = x1 if j >= nm else min(marks[j][0], x1)
                    out.append((fgn, bgn, bold, italic, under, strike, pos,
                                text[pos - x0:nxt - x0], nxt - pos))
                    pos = nxt
        return out

    def _compute_grid(self, force=False):
        cols = max(2, (self.width() - TERM_PAD_X * 2) // self._cw)
        rows = max(2, (self.height() - TERM_PAD_Y * 2) // self._ch)
        if cols < 8 or rows < 3:
            return        # 刚建出来、还没布局开的小尺寸不当真：真拿它缩屏幕，这时的输出会被挤成每行一两个字
        if force or (cols, rows) != (self._cols, self._rows):
            if _DBG:
                print("[dbg] screen resize %sx%s -> %sx%s (id=%s)"
                      % (self.screen.columns, self.screen.lines, cols, rows,
                         id(self.screen)), flush=True)
            self._cols, self._rows = cols, rows
            # pyte 的 resize 参数顺序是 (lines, columns)，与 __init__ 相反！
            self.screen.resize(rows, cols)
            self._sel = None
            if self._find_q:
                # 回看行缓存的折叠文字（_Row.text/_Row.low）是按旧列宽算的，列宽一变
                # 就全作废：不清的话，命中下标超出新列宽的 cmap 会越界崩，列号也全错
                for r in self.screen.backlog:
                    r.text = r.low = None
                self._find_rescan_all()       # 行宽变了，文字和列号都得重算
            self.sig_resized.emit(cols, rows)
            self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._compute_grid()
        self._place_find_bar()

    def _place_find_bar(self):
        """查找条贴在终端右上角；终端太窄时跟着变窄，不伸出边界。"""
        b = self._find_bar
        w = min(b.sizeHint().width(), max(150, self.width() - 16))
        b.setFixedWidth(w)
        b.setFixedHeight(b.sizeHint().height())
        b.move(max(8, self.width() - w - 10), 8)

    @property
    def cols(self):
        return self._cols

    @property
    def rows(self):
        return self._rows

    # ---------- 数据进出 ----------
    def feed(self, data: bytes):
        if _DBG:
            print("[dbg] feed %d bytes cols=%s cursor=(%s,%s): %r"
                  % (len(data), self.screen.columns, self.screen.cursor.x,
                     self.screen.cursor.y, data[:48]), flush=True)
        if self.track_cwd:
            self._scan_cwd(data)
        self._stream.feed(data)
        self._dirty = True
        if self._find_q and self._find_bar.isVisible():
            # 查找开着：记住这次动过哪些屏幕行（pyte 自己维护的脏行集合，取走后清掉），
            # 下一次重找只看这些行和新滚进历史的行
            self._find_touched.update(self.screen.dirty)
            self.screen.dirty.clear()
            if not self._find_timer.isActive():
                self._find_timer.start()

    def clear_screen(self):
        """真正的清屏：屏幕和回看历史一起清空，光标回到左上角，终端状态复位。

        什么都不发给远端，连没连上都能用。清完之后 shell 的下一条提示符会从最上面出来。"""
        self.screen.reset()
        self.screen.backlog.clear()
        self._stream = pyte.ByteStream(self.screen)
        self._osc_tail = b""
        if self._lnm:
            self.screen.mode.add(20)   # 「换行回到行首」是我们自己加的，清屏后留着
        self._offset = 0
        self._sel = self._anchor = None
        self._dirty = True
        if self._find_q:
            self._find_rescan_all()
        self.update()

    def set_connected(self, ok: bool):
        if ok:
            self._ever_connected = True
            self._reconnecting = False
        else:
            self._last_key_at = None       # 从断开这一刻起重新数「是不是在连续打字」
        self._connected = ok
        self.update()

    def set_idle(self, title: str, sub: str = "", retry: bool = False):
        """还没连上时占位页的标题/副标题（正在连接 / 连接失败…）。
        retry=True：页上画一个「重新连接」按钮。"""
        self._idle_title, self._idle_sub, self._idle_retry = title, sub, bool(retry)
        if not self._ever_connected:
            self.close_find()               # 占位页上没有可查找的输出
        self.update()

    def set_reconnecting(self, on: bool = True):
        """断开后正在重新连接：保留着的那一屏照样压暗，提示条换成「正在重新连接…」。"""
        self._reconnecting = bool(on)
        self.update()

    def set_idle_icon(self, name: str):
        """占位页的大图标换成别的线性图标（ftp=folder、tftp=repeat）。"""
        self._idle_icon = name or "terminal"
        self.update()

    def _on_paint_timer(self):
        if self._dirty:
            self._dirty = False
            self._offset = min(self._offset, len(self.screen.backlog))
            self.update()

    # ---------- 坐标换算 ----------
    def _total_lines(self):
        return len(self.screen.backlog) + self._rows

    def _cell_at(self, pos: QPoint):
        x = max(0, min(self._cols - 1, (pos.x() - TERM_PAD_X) // self._cw))
        y = max(0, min(self._rows - 1, (pos.y() - TERM_PAD_Y) // self._ch))
        abs_y = len(self.screen.backlog) - self._offset + y
        return x, abs_y

    def _line_cells(self, abs_y):
        n = len(self.screen.backlog)
        if 0 <= abs_y < n:
            return self.screen.backlog[abs_y]
        y = abs_y - n
        if 0 <= y < self._rows:
            return [self.screen.buffer[y][x] for x in range(self._cols)]
        return []

    def _sel_norm(self):
        if not self._sel:
            return None
        (ax, ay), (bx, by) = self._sel
        if (ay, ax) > (by, bx):
            (ax, ay), (bx, by) = (bx, by), (ax, ay)
        return ax, ay, bx, by

    def _has_sel(self):
        r = self._sel_norm()
        return bool(r) and (r[0] != r[2] or r[1] != r[3])

    # ---------- 复制/粘贴 ----------
    def _selected_text(self):
        if not self._has_sel():
            return ""
        ax, ay, bx, by = self._sel_norm()
        lines = []
        for abs_y in range(ay, by + 1):
            cells = self._line_cells(abs_y)
            if not cells:
                lines.append("")
                continue
            x1 = ax if abs_y == ay else 0
            x2 = bx + 1 if abs_y == by else len(cells)
            text = "".join(c.data for c in cells[x1:x2]).rstrip()
            lines.append(text)
        return "\n".join(lines)

    def copy_selection(self):
        t = self._selected_text()
        if t:
            QApplication.clipboard().setText(t)
        return t

    def select_all(self):
        self._sel = ((0, 0), (self._cols - 1, self._total_lines() - 1))
        self.update()

    def paste(self):
        if self._readonly:
            return                     # 只读台没有可输入的地方
        t = QApplication.clipboard().text()
        if t:
            self._offset = 0
            text = t.replace("\r\n", "\n").replace("\n", "\r").encode("utf-8")
            if _BP_MODE in self.screen.mode:
                # 远端开了「括号粘贴」（PSReadLine、bash 5 起默认都开）：整块贴进去，
                # 多行内容不会每一行都被当成一条命令立刻执行
                self._send(b"\x1b[200~" + text + b"\x1b[201~")
            else:
                self._send(text)

    # ---------- 当前目录上报（本地终端） ----------
    def _scan_cwd(self, data: bytes):
        """从输出里认出 shell 报的当前目录。一段 OSC 可能被拆在两块输出里，
        没认到结尾的那一截留着，和下一块拼起来再认。"""
        buf = self._osc_tail + data
        self._osc_tail = b""
        end = 0
        for m in _OSC_RX.finditer(buf):
            end = m.end()
            path = _osc_cwd(m.group(1))
            if path:
                self.sig_cwd.emit(path)
        # 末尾没写完的那一段 OSC：从最后一个 ESC ] 起留着。ESC 和 ] 也可能被拆开——
        # 末尾孤零零一个 ESC 也得留，不然下一块开头的 ] 就对不上了
        i = buf.rfind(b"\x1b]", end)
        if i < 0 and buf.endswith(b"\x1b") and len(buf) - 1 >= end:
            i = len(buf) - 1
        if i >= 0 and len(buf) - i <= _OSC_TAIL_MAX:
            self._osc_tail = buf[i:]

    # ---------- 颜色 ----------
    def _cname(self, value, fallback):
        """pyte 颜色名 -> 十六进制字符串（'default' 或未知取 fallback）。"""
        if value is None or value == "default":
            return fallback
        key = theme.ansi_color(value)
        return key if key.startswith("#") else fallback

    def _qc_get(self, name):
        c = self._qc.get(name)
        if c is None:
            c = QColor(name)
            self._qc[name] = c
        return c

    def _font_for(self, bold, italic):
        key = (bold, italic)
        f = self._fonts.get(key)
        if f is None:
            f = QFont(self._base_font)
            if bold:
                f.setBold(True)
            if italic:
                f.setItalic(True)
            self._fonts[key] = f
        return f

    # ---------- 绘制 ----------
    def paintEvent(self, e):
        p = QPainter(self)
        term_bg = theme.TERM_BG()
        dfg = theme.TERM_FG()
        p.fillRect(self.rect(), self._qc_get(term_bg))
        live = self._connected
        # 「重新连接」按钮的矩形每次重画重新算（位置随文字和窗口宽度变）
        self._idle_btn = QRect()
        self._pill_btn = QRect()
        self._pill_btn2 = QRect()
        if not live and not self._ever_connected:
            self._paint_idle(p)
            return

        scr = self.screen
        n_back = len(scr.backlog)
        offset = min(self._offset, n_back)
        top_abs = n_back - offset
        sel = self._sel_norm()
        if sel and sel[0] == sel[2] and sel[1] == sel[3]:
            sel = None   # 退化选区（单击）不高亮

        # 选区底色
        if sel:
            ax, ay, bx, by = sel
            selc = QColor(*theme.TERM_SEL())
            for y in range(self._rows):
                abs_y = top_abs + y
                if not (ay <= abs_y <= by):
                    continue
                x1 = ax if abs_y == ay else 0
                x2 = (bx + 1) if abs_y == by else self._cols
                p.fillRect(TERM_PAD_X + x1 * self._cw, TERM_PAD_Y + y * self._ch,
                           (x2 - x1) * self._cw, self._ch, selc)

        # 查找命中：先铺底色再画文字，文字保持本色
        if self._find_q and self._find_bar.isVisible():
            self._paint_finds(p, top_abs)

        # 文本：按样式合并成 run 一次画一段。
        # run = [前景名, 背景名, 粗, 斜, 下划, 删除, 起始列, 文本, 占格数]
        cw, ch = self._cw, self._ch
        center = Qt.AlignmentFlag.AlignCenter
        for y in range(self._rows):
            abs_y = top_abs + y
            cells = self._line_cells(abs_y)
            if not cells:
                continue
            base_y = TERM_PAD_Y + y * ch
            for fgn, bgn, bold, italic, under, strike, x0, text, span in self._row_runs(cells):
                px = TERM_PAD_X + x0 * cw
                if bgn != term_bg:
                    p.fillRect(px, base_y, cw * span, ch, self._qc_get(bgn))
                if not text.strip() and not under and not strike:
                    continue
                p.setFont(self._font_for(bold, italic))
                p.setPen(self._qc_get(fgn))
                if span != len(text):
                    p.drawText(QRectF(px, base_y, cw * span, ch), center, text)
                else:
                    p.drawText(px, base_y + self._ascent, text)
                if under or strike:
                    p.setPen(self._qc_get(fgn))
                    if under:
                        yy = base_y + self._ascent + 1
                        p.drawLine(px, yy, px + cw * span, yy)
                    if strike:
                        yy = base_y + ch // 2
                        p.drawLine(px, yy, px + cw * span, yy)

        # 光标：竖条画在光标列左缘（= 最后一个字符之后），不遮字
        # 输入法组字中的文本还没发给远端，终端缓冲里没有它，得自己画在光标处
        preedit_on = bool(self._preedit) and live
        if preedit_on:
            self._paint_preedit(p)
        elif offset == 0 and live and not self._readonly:    # 只读台没有输入位置，不画光标
            cur_x, cur_y = scr.cursor.x, scr.cursor.y
            cx = TERM_PAD_X + cur_x * cw
            cy = TERM_PAD_Y + cur_y * ch
            if self._focused:
                bar_w = max(2, cw // 7)
                p.fillRect(cx, cy, bar_w, ch, self._qc_get(theme.TERM_CURSOR()))
            else:
                p.setPen(self._qc_get(theme.U("handle")))
                p.drawRect(cx + 1, cy + 1, cw - 2, ch - 2)

        # 滚动指示条
        if n_back:
            track_h = self.height() - 4
            total = self._total_lines()
            frac = max(0.0, (n_back - offset) / total)
            size = max(30, int(track_h * self._rows / total))
            ypos = 2 + int(track_h * frac)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._qc_get(theme.U("handle")))
            p.setOpacity(0.7)
            p.drawRoundedRect(QRectF(self.width() - 5, ypos, 3, size), 1.5, 1.5)
            p.setOpacity(1.0)

        if not live:
            # 断开后不清屏：最后一屏压暗保留，还能翻看、复制，一眼看得出已不在会话里
            p.setOpacity(0.5)
            p.fillRect(self.rect(), self._qc_get(term_bg))
            p.setOpacity(1.0)
            if self._reconnecting:
                self._pill_btn = QRect()
                self._pill_btn2 = QRect()
                self._paint_pill(p, "正在重新连接…", center=True)
            else:
                # 提示条中间是一截「重新连接」按钮（快捷键 R），点它就重连
                self._paint_reconnect_pill(p, self.gone_text)

        # 回看提示：画在压暗层之后，断开着回看时它也清楚
        if offset > 0:
            hint = "回看中，共 %d 行历史（滚轮向下 / PgDn 回到底部）" % n_back
            self._paint_pill(p, hint)
        if self._find_bar.isVisible():
            self._paint_bar_shadow(p)

    def _paint_finds(self, p, top_abs):
        """查找命中：当前命中是实色橙底 + 描边，其余是淡黄底。只画得出现在屏幕上的行。"""
        scr = self.screen
        n_back = len(scr.backlog)
        base = scr.scrolled - n_back           # 回看历史第一行的行号
        hits, cur = self._find_hits, self._find_cur
        if not hits:
            return
        cw, ch = self._cw, self._ch
        fill = QColor(*_FIND_FILL)
        cur_fill = QColor(*_FIND_CUR_FILL)
        cur_line = self._qc_get(_FIND_CUR_LINE)
        for y in range(self._rows):
            abs_y = top_abs + y
            lid = base + abs_y if abs_y < n_back else scr.scrolled + (abs_y - n_back)
            spans = hits.get(lid)
            if not spans:
                continue
            top = TERM_PAD_Y + y * ch
            for c0, c1 in spans:
                r = QRectF(TERM_PAD_X + c0 * cw, top, (c1 - c0) * cw, ch)
                p.setPen(Qt.PenStyle.NoPen)
                if cur is not None and cur == (lid, c0):
                    p.fillRect(r, cur_fill)
                    p.setPen(cur_line)
                    p.drawRect(r.adjusted(0.5, 0.5, -0.5, -0.5))
                else:
                    p.fillRect(r, fill)
        p.setPen(Qt.PenStyle.NoPen)

    def _paint_bar_shadow(self, p):
        """查找条底下的投影：几层渐淡的圆角矩形叠出来。"""
        r = QRectF(self._find_bar.geometry()).adjusted(-0.5, -0.5, 0.5, 0.5)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(5, 0, -1):
            p.setBrush(QColor(0, 0, 0, 20 // i))
            p.drawRoundedRect(r.adjusted(-i, -i + 2, i, i + 2), 6 + i, 6 + i)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    def _cursor_rect(self):
        """远端光标格子在控件里的位置（给输入法定位候选窗用）。"""
        scr = self.screen
        n_back = len(scr.backlog)
        vis_y = min(self._rows - 1, min(self._offset, n_back) + scr.cursor.y)
        return QRect(TERM_PAD_X + scr.cursor.x * self._cw, TERM_PAD_Y + vis_y * self._ch,
                     max(2, self._cw // 7), self._ch)

    def _paint_preedit(self, p):
        """把输入法组字文本画在光标处：淡底 + 下划线 + 组字光标。

        中文输入法下敲的字母先进组字、还没发给远端，不画出来就是「输入没显示」。"""
        scr = self.screen
        r = self._cursor_rect()
        x0, y0 = r.x(), r.y()
        max_w = self.width() - x0 - TERM_PAD_X
        f = self._font_for(False, False)
        p.setFont(f)
        fm = QFontMetricsF(f)
        text = self._preedit
        while text and fm.horizontalAdvance(text) > max_w:   # 本行放不下的部分先不显示
            text = text[:-1]
        adv = max(self._cw, fm.horizontalAdvance(text))
        p.fillRect(QRectF(x0, y0, adv, self._ch), self._qc_get(theme.U("accent_soft")))
        p.setPen(self._qc_get(theme.TERM_FG()))
        p.drawText(QRectF(x0, y0, adv, self._ch),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        p.setPen(self._qc_get(theme.U("accent")))
        # 注意：PySide6 6.12 里 drawLine(QRectF) 这个重载调不通，用两点式
        p.drawLine(QPointF(x0, y0 + self._ch - 2.0), QPointF(x0 + adv, y0 + self._ch - 2.0))
        cx = x0 + min(fm.horizontalAdvance(text[:self._preedit_pos]), adv - 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.fillRect(QRectF(cx, y0 + 2.0, 2.0, self._ch - 4.0),
                   self._qc_get(theme.TERM_CURSOR()))

    def _paint_pill(self, p, text, center=False):
        f = QFont(self._base_font)
        f.setBold(False)
        f.setPointSizeF(max(7.0, self._pt - 1.5))
        p.setFont(f)
        fm = QFontMetrics(f)
        w = fm.horizontalAdvance(text) + 20
        if center:
            x, y = (self.width() - w) // 2, 14
        else:
            x = self.width() - w - 14
            y = self.height() - fm.height() - 14
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._qc_get(theme.U("pill_bg")))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.drawRoundedRect(QRectF(x, y, w, fm.height() + 10), 9, 9)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setPen(self._qc_get(theme.U("pill_fg")))
        p.drawText(QRectF(x, y, w, fm.height() + 10),
                   Qt.AlignmentFlag.AlignCenter, text)

    def _paint_reconnect_pill(self, p, text):
        """断开后的提示条：左边一句说明，中间一截实色的「重新连接」按钮（后面跟着快捷键 R），
        右边一截描边的「退出」按钮（快捷键 Q）。两个按钮的矩形记在 _pill_btn / _pill_btn2
        里给鼠标命中用。"""
        center_v = Qt.AlignmentFlag.AlignVCenter
        f = QFont(self._base_font)
        f.setPointSizeF(max(7.0, self._pt - 1.0))
        p.setFont(f)
        fm = QFontMetrics(f)
        fb = QFont(f)
        fb.setBold(True)
        retry = self.retry_text
        quit_text = self.quit_text + " Q"
        w_btn = QFontMetrics(fb).horizontalAdvance(retry)
        w_key = fm.horizontalAdvance("R")
        w_quit = fm.horizontalAdvance(quit_text)
        pad, gap = 16, 14
        btn_w = 10 + w_btn + 8 + w_key + 10      # 按钮里：留白 + 文字 + 空隙 + 快捷键 + 留白
        btn2_w = 10 + w_quit + 10
        max_w = max(180, self.width() - 24)
        # 终端太窄就省略说明，再窄连「退出」按钮也不放，保证「重新连接」完整
        room = max_w - (pad * 2 + gap * 3 + btn_w + btn2_w)
        if fm.horizontalAdvance(text) > room:
            text = fm.elidedText(text, Qt.TextElideMode.ElideRight, max(40, room))
        w_text = fm.horizontalAdvance(text)
        w = pad + w_text + gap + btn_w + gap + btn2_w + pad
        if w > max_w:
            btn2_w = 0
            w = pad + w_text + gap + btn_w + pad
        w = max(w, 160)
        h = fm.height() + 12
        x, y = (self.width() - w) // 2, 14
        btn = QRectF(x + pad + w_text + gap, y + 2, btn_w, h - 4)
        btn2 = QRectF(btn.right() + gap, y + 2, btn2_w, h - 4)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._qc_get(theme.U("pill_bg")))
        p.drawRoundedRect(QRectF(x, y, w, h), h / 2, h / 2)
        # 「重新连接」是实色的：一眼看得出这一截能点
        on = theme.U("accent_hover" if self._btn_hover else "accent")
        p.setBrush(self._qc_get(on))
        p.drawRoundedRect(btn, (h - 4) / 2, (h - 4) / 2)
        # 「退出」描边：跟主按钮分清主次；悬停时也变实色
        if btn2_w:
            if self._quit_hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(self._qc_get(theme.U("accent")))
                p.drawRoundedRect(btn2, (h - 4) / 2, (h - 4) / 2)
            else:
                p.setPen(QPen(self._qc_get(theme.U("pill_fg")), 1))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(btn2.adjusted(0.5, 0.5, -0.5, -0.5),
                                  (h - 5) / 2, (h - 5) / 2)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setPen(self._qc_get(theme.U("pill_fg")))
        p.drawText(QRectF(x + pad, y, w_text + 6, h), Qt.AlignmentFlag.AlignLeft | center_v, text)
        tx = btn.left() + 10
        p.setFont(fb)
        p.setPen(self._qc_get(theme.U("accent_text")))
        p.drawText(QRectF(tx, y, w_btn + 4, h), Qt.AlignmentFlag.AlignLeft | center_v, retry)
        p.setFont(f)
        p.setOpacity(0.7)
        p.drawText(QRectF(tx + w_btn + 8, y, w_key + 4, h),
                   Qt.AlignmentFlag.AlignLeft | center_v, "R")
        p.setOpacity(1.0)
        if btn2_w:
            # 按钮文字画在深色胶囊上（浅色主题下胶囊也是深的）：用胶囊自己的文字色，
            # 不能用界面文字色——浅色主题下那是深灰，落在深底上看不见
            p.setFont(f)
            p.setPen(self._qc_get(theme.U("accent_text" if self._quit_hover else "pill_fg")))
            # 以前用 AlignLeft 画在这个矩形上：左边距 0、右边 20px，字明显偏左
            p.drawText(btn2, Qt.AlignmentFlag.AlignCenter, quit_text)
        self._pill_btn = btn.toRect()
        self._pill_btn2 = btn2.toRect() if btn2_w else QRect()

    def _paint_idle(self, p):
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pm = icons.svg_pixmap(self._idle_icon, theme.U("disabled"), 64, 1.3)
        cx, cy = self.width() // 2, self.height() // 2
        p.drawPixmap(cx - pm.width() // 2, cy - pm.height() - 10, pm)
        max_w = max(60, self.width() - 80)
        f = QFont(self.font())
        f.setPointSize(12)
        f.setBold(True)
        p.setFont(f)
        p.setPen(self._qc_get(theme.U("text")))
        p.drawText(QRectF(0, cy + 4, self.width(), 26), Qt.AlignmentFlag.AlignCenter,
                   QFontMetrics(f).elidedText(self._idle_title, Qt.TextElideMode.ElideMiddle,
                                              max_w))
        f.setPointSize(9)
        f.setBold(False)
        p.setFont(f)
        p.setPen(self._qc_get(theme.U("disabled")))
        p.drawText(QRectF(0, cy + 30, self.width(), 22), Qt.AlignmentFlag.AlignCenter,
                   QFontMetrics(f).elidedText(self._idle_sub, Qt.TextElideMode.ElideMiddle,
                                              max_w))
        self._idle_btn = QRect()
        if not self._idle_retry:
            return
        # 连不上 / 没连上：一个「重新连接」按钮（实色），点它或者按 R、回车、Ctrl+Shift+R
        left_v = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        fb = QFont(self._base_font)
        fb.setPointSizeF(max(8.0, self._pt))
        fb.setBold(True)
        fm = QFontMetrics(fb)
        fh = QFont(fb)
        fh.setBold(False)
        fh.setPointSizeF(max(7.0, self._pt - 1.5))
        label, hint = self.retry_text, "按 R %s · 按 Q 关闭" % self.retry_text
        bw = 12 + 14 + 8 + fm.horizontalAdvance(label) + 14      # 留白 + 图标 + 文字
        bh = fm.height() + 14
        w_hint = QFontMetrics(fh).horizontalAdvance(hint)
        bx, by = cx - (bw + 14 + w_hint) // 2, cy + 58           # 按钮和旁边的快捷键提示一起居中
        btn = QRectF(bx, by, bw, bh)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._qc_get(theme.U("accent_hover" if self._btn_hover else "accent")))
        p.drawRoundedRect(btn, 8, 8)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        white = theme.U("accent_text")
        p.drawPixmap(bx + 12, int(by + (bh - 14) / 2),
                     icons.svg_pixmap("refresh", white, 14, 1.4))
        p.setFont(fb)
        p.setPen(self._qc_get(white))
        p.drawText(QRectF(bx + 12 + 14 + 8, by, bw, bh), left_v, label)
        p.setFont(fh)
        p.setPen(self._qc_get(theme.U("text2")))
        p.drawText(QRectF(bx + bw + 14, by, w_hint + 8, bh), left_v, hint)
        self._idle_btn = btn.toRect()

    # ---------- 滚动 ----------
    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if dy == 0:
            return
        n_back = len(self.screen.backlog)
        step = 3 * max(1, abs(dy) // 120)
        if dy > 0:
            self._offset = min(n_back, self._offset + step)
        else:
            self._offset = max(0, self._offset - step)
        self._sel = None
        self.update()

    def scroll_to_bottom(self):
        if self._offset:
            self._offset = 0
            self.update()

    def scroll_page(self, up: bool):
        n_back = len(self.screen.backlog)
        if up:
            self._offset = min(n_back, self._offset + max(3, self._rows - 2))
        else:
            self._offset = max(0, self._offset - max(3, self._rows - 2))
        self.update()

    # ---------- 鼠标 ----------
    def _over_reconnect_btn(self, pos):
        """断开后才有的「重新连接」按钮：鼠标是不是停在它上面。"""
        if self._connected or self._reconnecting:
            return False
        r = self._pill_btn if self._ever_connected else self._idle_btn
        return not r.isEmpty() and r.contains(pos)

    def _over_quit_btn(self, pos):
        """断开提示条上的「退出」按钮：鼠标是不是停在它上面。"""
        if self._connected or self._reconnecting:
            return False
        return not self._pill_btn2.isEmpty() and self._pill_btn2.contains(pos)

    def mousePressEvent(self, e):
        pos = e.position().toPoint()
        if e.button() == Qt.MouseButton.LeftButton and self._over_reconnect_btn(pos):
            e.accept()
            self.sig_reconnect.emit()
        elif e.button() == Qt.MouseButton.LeftButton and self._over_quit_btn(pos):
            e.accept()
            self.sig_close.emit()
        elif e.button() == Qt.MouseButton.LeftButton:
            # 只记录起点；单击不放入选区（否则会留下洗不掉的单格高亮）
            self._anchor = self._cell_at(pos)
            self._sel = None
            self.update()
        elif e.button() == Qt.MouseButton.MiddleButton and not self._readonly:
            self.paste()

    def mouseDoubleClickEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        now = time.monotonic()
        triple = (now - self._last_dblclick) < 0.45
        self._last_dblclick = now
        cell = self._cell_at(e.position().toPoint())
        if triple:
            self._sel = ((0, cell[1]), (self._cols - 1, cell[1]))
        else:
            cells = self._line_cells(cell[1])
            if not cells:
                return
            x = cell[0]

            def is_word(i):
                ch = cells[i].data
                if not ch:     # 宽字符后面的占位格：算作前面那个字的一部分
                    return i > 0 and bool(cells[i - 1].data)
                return bool(ch.strip()) and ch not in "|<>=()[]{}'\",;"
            x0 = x
            while x0 > 0 and is_word(cells[x0 - 1]):
                x0 -= 1
            x1 = x
            while x1 < len(cells) - 1 and is_word(cells[x1 + 1]):
                x1 += 1
            self._sel = ((x0, cell[1]), (x1, cell[1]))
        self.update()

    def mouseMoveEvent(self, e):
        pos = e.position().toPoint()
        over = self._over_reconnect_btn(pos)
        over_quit = self._over_quit_btn(pos)
        # 拖选的时候不用管网址
        over_url = False
        if not over and not over_quit and not (e.buttons() & Qt.MouseButton.LeftButton):
            cx, ay = self._cell_at(pos)
            over_url = self._url_at(cx, ay) is not None
        if over != self._btn_hover or over_quit != self._quit_hover or over_url != self._over_url:
            self._btn_hover, self._quit_hover, self._over_url = over, over_quit, over_url
            self.update()
        # 停在「重新连接 / 退出」按钮或网址上是手形；其余时候照旧（终端是工字，只读台是箭头）
        self.setCursor(Qt.CursorShape.PointingHandCursor
                       if (over or over_quit or over_url) else
                       (Qt.CursorShape.ArrowCursor if self._readonly
                        else Qt.CursorShape.IBeamCursor))
        if e.buttons() & Qt.MouseButton.LeftButton and self._anchor:
            self._sel = (self._anchor, self._cell_at(pos))
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self._has_sel():
            self.copy_selection()  # 选中即复制（MobaXterm 行为）
            return
        # 单击（没拖出选区）落在网址上：用默认浏览器打开
        pos = e.position().toPoint()
        cell = self._cell_at(pos)
        if self._anchor is not None and self._anchor == cell:
            url = self._url_at(cell[0], cell[1])
            if url is not None:
                self._open_url(url)
        self._anchor = None

    # ---------- 网址 ----------
    def _url_at(self, x, abs_y):
        """(列, 绝对行) 那一格落在网址上就返回网址文字，否则 None。

        用的是语法高亮里同一条网址正则，但不管高亮开没开：关了高亮网址照样能点。"""
        if not 0 <= x < self._cols:
            return None
        cells = self._line_cells(abs_y)
        if not cells:
            return None
        text, cmap, cwid = self._fold(cells)
        for s, e in syntax.url_spans(text):
            c0, c1 = (cmap[s], cmap[e - 1] + cwid[e - 1]) if cmap is not None else (s, e)
            if c0 <= x < c1:
                return text[s:e]
        return None

    def _open_url(self, url):
        """用系统默认浏览器打开网址。网址规则只认 http / https，别的东西打不开。"""
        # 句尾的标点和落单的右括号是句子的一部分，不属于网址
        url = url.rstrip(".,;:!?\"'")
        for close, open_ in (")", "("), ("]", "["), ("}", "{"):
            while url.endswith(close) and url.count(close) > url.count(open_):
                url = url[:-1]
        if QDesktopServices.openUrl(QUrl(url)):
            self.sig_message.emit("已用默认浏览器打开 %s" % url)
        else:
            self.sig_message.emit("打不开网址（系统里没有关联的浏览器）：%s" % url)

    def _context_menu(self):
        """构建右键菜单。返回 (menu, 语法单选组, 其它动作 {名字: QAction})。"""
        from PySide6.QtGui import QActionGroup
        m = QMenu(self)
        has_sel = self._has_sel()
        acts = {}
        if not self._connected:
            # 断开了（或者压根没连上）：头两项是重新连接和退出
            acts["reconnect"] = m.addAction(icons.icon("refresh"),
                                            "%s（R）" % self.retry_text)
            acts["close"] = m.addAction(icons.icon("x"), "%s（Q）" % self.quit_text)
            m.addSeparator()
        acts["copy"] = a_copy = m.addAction(icons.icon("copy"), "复制")
        a_copy.setEnabled(has_sel)
        if not self._readonly:
            acts["paste"] = a_paste = m.addAction(icons.icon("clipboard"), "粘贴")
        m.addSeparator()
        acts["selall"] = m.addAction("全选")
        acts["find"] = m.addAction(icons.icon("search"), "查找…（Ctrl+Shift+F）")
        sub = m.addMenu(icons.icon("hash"), "语法高亮")
        grp = QActionGroup(sub)
        for key, title, desc in syntax.ORDER:
            a = sub.addAction(title)
            a.setCheckable(True)
            a.setChecked(key == self._syntax_key)
            a.setToolTip(desc)
            a.setData(key)
            grp.addAction(a)
        acts["syntax_menu"] = sub
        sub.addSeparator()
        acts["syntax_detail"] = sub.addAction(icons.icon("eye"), "查看规则详情…")
        acts["syntax_edit"] = sub.addAction(icons.icon("edit"), "自定义关键字…")
        m.addSeparator()
        acts["clear"] = m.addAction(icons.icon("clear"), "清屏")
        if not self._readonly:
            m.addSeparator()
            acts["ime"] = a_ime = m.addAction("使用输入法（中文输入）")
            a_ime.setCheckable(True)
            a_ime.setChecked(self._ime)
            a_ime.setToolTip("关闭后按键不经过输入法直接发出（英文直通）\n快捷键 Ctrl+Shift+I")
            if self.echo_query is not None:       # Telnet 和串口会话才有「本地回显」
                m.addSeparator()
                acts["echo"] = a_echo = m.addAction("本地回显")
                a_echo.setCheckable(True)
                a_echo.setChecked(bool(self.echo_query()))
                a_echo.setToolTip("服务器不回显按键时打开；屏幕上出现重复字符就关掉")
        return m, grp, acts

    def _run_menu_action(self, m, grp, acts, act):
        if act is None:
            return False
        if act.actionGroup() is grp:
            self.sig_syntax_changed.emit(act.data())
        elif act is acts.get("reconnect"):
            self.sig_reconnect.emit()
        elif act is acts.get("close"):
            self.sig_close.emit()
        elif act is acts["copy"]:
            self.copy_selection()
        elif act is acts.get("paste"):
            self.paste()
        elif act is acts["selall"]:
            self.select_all()
        elif act is acts.get("find"):
            self.open_find()
        elif act is acts.get("clear"):
            self.clear_screen()
        elif act is acts.get("ime"):
            self.sig_ime_changed.emit(act.isChecked())
        elif act is acts.get("syntax_detail"):
            self.sig_view_syntax.emit(self._syntax_key)
        elif act is acts.get("syntax_edit"):
            self.sig_edit_syntax.emit()
        elif act is acts.get("echo"):
            self.sig_toggle_echo.emit(act.isChecked())
        else:
            return False
        return True

    def contextMenuEvent(self, e):
        m, grp, acts = self._context_menu()
        act = m.exec(e.globalPos())
        self._run_menu_action(m, grp, acts, act)

    # ---------- 查找（回看历史 + 当前屏幕的全部输出） ----------
    def open_find(self):
        """打开查找条（右键菜单 / Ctrl+Shift+F）。输入框拿到焦点，里头原来的文字全选。"""
        self._place_find_bar()
        self._find_bar.show()
        for k in self._find_keys:
            k.setEnabled(True)
        self._find_bar.start()
        if self._find_q:
            self._find_rescan_all()       # 关着的时候可能来了新输出，重找一遍再定位
        self.update()

    def close_find(self):
        """关掉查找条，高亮一起消失，焦点还给终端。"""
        was = self._find_bar.isVisible()
        self._find_bar.hide()
        for k in self._find_keys:
            k.setEnabled(False)
        if was:
            self.setFocus()
        self.update()

    def find_is_open(self) -> bool:
        return self._find_bar.isVisible()

    def _find_changed(self, text, case_sensitive):
        self._find_q = text
        self._find_ci = not case_sensitive
        self._find_rescan_all()

    def _find_rescan_all(self):
        """换了要找的文字：回看历史和当前屏幕从头到尾重新找一遍。"""
        self._find_timer.stop()
        self._find_lids, self._find_hits = [], {}
        self._find_done = 0
        self._find_base = 0
        self._find_touched = set(range(self._rows))
        self._find_cur, self._find_cur_idx = None, 0
        if not self._find_q:
            self._find_bar.set_count(0, 0)
            self.update()
            return
        self._find_scan_new(reset=True)
        if self._find_lids:
            # 先定位到当前显示范围里的第一处；显示范围里没有，就从头开始
            i = bisect.bisect_left(self._find_lids, self._find_top_lid())
            self._find_goto(i if i < len(self._find_lids) else 0)
        else:
            self._find_bar.set_count(0, 0)
            self.update()

    def _find_top_lid(self):
        """屏幕最上面一行的行号（当前滚动位置）。"""
        scr = self.screen
        return scr.scrolled - self._offset

    def _find_row_hay(self, row):
        """一行用来搜的文字（不区分大小写时是小写形式）。回看历史里的行把结果记在行对象上。"""
        keep = isinstance(row, _Row)
        if self._find_ci:
            hay = row.low if keep else None
            if hay is None:
                hay = self._fold(row)[0].lower()
                if keep:
                    row.low = hay
        else:
            hay = row.text if keep else None
            if hay is None:
                hay = self._fold(row)[0]
                if keep:
                    row.text = hay
        return hay

    def _find_collect(self, lid, cells):
        """在一行里找出全部命中，记进 _find_lids / _find_hits。返回命中数。"""
        hay = self._find_row_hay(cells)
        q = self._find_q
        if self._find_ci:
            q = q.lower()
        spans, start = [], 0
        while True:
            k = hay.find(q, start)
            if k < 0:
                break
            spans.append((k, k + len(q)))
            start = k + 1                       # 允许重叠命中
        _text, cmap, cwid = self._fold(cells)   # 文字下标 -> 格子列
        if cmap is not None:
            # 防御：万一 hay 还是旧列宽的缓存、命中下标超出新列宽，丢掉这些命中也别越界
            spans = [(cmap[s], cmap[e - 1] + cwid[e - 1]) for s, e in spans
                     if e <= len(cmap)]
        if not spans:
            return 0
        if lid not in self._find_hits:
            bisect.insort(self._find_lids, lid)
        self._find_hits[lid] = spans
        return len(spans)

    def _find_scan_new(self, reset=False):
        """有新输出之后再找一遍：只扫新滚进回看历史的行和动过的屏幕行，其余沿用上次的结果。
        reset=True 时（刚换了要找的文字）回看历史也从头扫。"""
        scr = self.screen
        n_back = len(scr.backlog)
        base = scr.scrolled - n_back
        lids, hits = self._find_lids, self._find_hits
        if reset:
            self._find_done, self._find_base = base, base
        elif base > self._find_base:
            # 回看历史满了，最早的行被挤掉：它们的命中也跟着作废
            k = bisect.bisect_left(lids, base)
            for lid in lids[:k]:
                del hits[lid]
            del lids[:k]
            self._find_base = base
        # 从还没扫过的第一行扫到回看历史的末尾；已经被挤掉的行（行号小于 base）跳过
        for lid in range(max(self._find_done, base), scr.scrolled):
            self._find_collect(lid, scr.backlog[lid - base])
        self._find_done = scr.scrolled
        touched, self._find_touched = self._find_touched, set()
        for y in touched:
            lid = scr.scrolled + y
            cells = [scr.buffer[y][x] for x in range(self._cols)]
            if not self._find_collect(lid, cells) and lid in hits:
                # 这一行还在，但上面的命中没了（被改掉 / 被别的内容顶上来）
                del hits[lid]
                del lids[bisect.bisect_left(lids, lid)]
        self._find_restore_cur()

    def _find_outdated(self):
        """输出刷屏时最多每 150ms 重找一次（见 feed），别每一帧都全扫。"""
        if self._find_q and self._find_bar.isVisible():
            self._find_scan_new()
            self.update()

    def _find_total(self):
        return sum(len(s) for s in self._find_hits.values())

    def _find_hit_at(self, idx):
        """全部命中里排第 idx 的那一处（0 起）-> (行号, 起始列)；越界返回 None。"""
        seen = 0
        for lid in self._find_lids:
            spans = self._find_hits[lid]
            if idx < seen + len(spans):
                return lid, spans[idx - seen][0]
            seen += len(spans)
        return None

    def _find_index_of(self, cur):
        """(行号, 起始列) 在全部命中里排第几；这一处已经不存在返回 None。"""
        seen = 0
        for lid in self._find_lids:
            spans = self._find_hits[lid]
            for j, (c0, _e) in enumerate(spans):
                if (lid, c0) == cur:
                    return seen + j
            seen += len(spans)
        return None

    def _find_restore_cur(self):
        """重新找过之后，当前命中还认原来那一处（同一行内容的行号不变）；
        那一处没了就停在原来的序号上。"""
        total = self._find_total()
        idx = self._find_index_of(self._find_cur) if self._find_cur is not None else None
        if idx is None:
            idx = self._find_cur_idx if total else None
        if idx is None:
            self._find_cur = None
            self._find_bar.set_count(0, total)
            return
        idx = min(idx, total - 1)
        self._find_cur, self._find_cur_idx = self._find_hit_at(idx), idx
        self._find_bar.set_count(idx + 1, total)

    def _find_step(self, delta):
        """下一个 / 上一个；到头了绕回来。"""
        if not self._find_lids:
            return
        idx = self._find_cur_idx if self._find_cur is not None else (-1 if delta > 0 else 0)
        self._find_goto(idx + delta)

    def _find_goto(self, idx):
        total = self._find_total()
        if not total:
            self._find_cur, self._find_cur_idx = None, 0
            self._find_bar.set_count(0, 0)
            self.update()
            return
        idx %= total
        self._find_cur, self._find_cur_idx = self._find_hit_at(idx), idx
        self._find_bar.set_count(idx + 1, total)
        self._find_reveal(*self._find_cur)
        self.update()

    def _find_reveal(self, lid, c0):
        """把命中所在的行滚进屏幕：已经看得见（而且没被右上角的查找条挡住）就不动，否则让它居中。"""
        scr = self.screen
        n_back = len(scr.backlog)
        if lid < scr.scrolled - n_back:
            return                          # 已经被挤出回看历史
        if lid < scr.scrolled:
            abs_y = lid - (scr.scrolled - n_back)      # 回看历史里
        else:
            abs_y = n_back + (lid - scr.scrolled)      # 当前屏幕上
        y = abs_y - (n_back - self._offset)
        if 0 <= y < self._rows:
            c1 = next((b for a, b in self._find_hits[lid] if a == c0), c0)
            r = QRect(TERM_PAD_X + c0 * self._cw, TERM_PAD_Y + y * self._ch,
                      (c1 - c0) * self._cw, self._ch)
            bar = self._find_bar
            if not (bar.isVisible() and r.intersects(bar.geometry())):
                return                      # 看得见，也没被挡着
        self._offset = max(0, min(n_back, n_back + self._rows // 2 - abs_y))
        self._sel = None

    # ---------- 键盘 ----------
    def _app_cursor_mode(self) -> bool:
        """远端程序有没有开「应用光标键模式」（DECCKM）。"""
        return _DECCKM in self.screen.mode

    def event(self, e):
        # Qt 默认把 Tab / Shift+Tab 当成「键盘焦点移到下一个控件」：终端收到 Tab 焦点会跳到
        # 文件面板或标签栏，按键根本发不到远端——debconf / whiptail 那类对话框就是靠 Tab
        # 从列表跳到 <Ok> 的，于是在我们的终端里怎么按都没反应。终端必须自己吃下这两个键
        if e.type() == QEvent.Type.KeyPress and e.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.keyPressEvent(e)
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        key = e.key()
        mods = e.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

        if key == Qt.Key.Key_PageUp and shift:
            self.scroll_page(True)
            return
        if key == Qt.Key.Key_PageDown and shift:
            self.scroll_page(False)
            return

        # 编辑快捷键（QShortcut Paste 处理 Ctrl+V/Ctrl+Ins/Shift+Ins；
        # 这里再兜一层，防被 IME/平台吞掉）
        if ctrl and shift and key == Qt.Key.Key_C:
            self.copy_selection()
            return
        if ctrl and shift and key == Qt.Key.Key_A:
            # 全选在 Ctrl+Shift+A：Ctrl+A（\x01）是 readline 的回行首，MobaXterm / PuTTY
            # 都把它透传给远端——落到下面 Ctrl+A..Z 的通用映射发出去，别在这截住
            self.select_all()
            return
        if ctrl and key in (Qt.Key.Key_C, Qt.Key.Key_Insert) and not shift and self._has_sel():
            self.copy_selection()
            self._sel = None
            self.update()
            return
        # 断开了（或者压根没连上）：R 重新连接，Q 关掉这个标签；回车 / Ctrl+Shift+R 照旧能重连。
        # 连着的时候这些键不拦，照常发给远端；正在重连时按键发不出去，也不当快捷键。
        # 正在敲命令时掉线，后面的字母还在一个接一个地来——那是在打字，不是在按快捷键：
        # 距上一个按键不到半秒的 R / Q / 回车不算（不然接着打一个 q 标签就没了）
        if not self._connected and not self._reconnecting:
            plain = not ctrl and not alt
            if ctrl and shift and key == Qt.Key.Key_R:
                self.sig_reconnect.emit()
                return
            now = time.monotonic()
            deliberate = self._last_key_at is None or now - self._last_key_at >= 0.5
            if plain and deliberate and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter,
                                                Qt.Key.Key_R):
                self.sig_reconnect.emit()
                return
            if plain and deliberate and key == Qt.Key.Key_Q:
                self.sig_close.emit()
                return
            if plain and e.text():
                self._last_key_at = now
        if self._readonly:
            return                     # 只读台：到这里为止，不再往外发任何按键

        # Ctrl+Shift+I：输入法开关（随手可切，不用去菜单找）
        if ctrl and shift and key == Qt.Key.Key_I:
            self.sig_ime_changed.emit(not self._ime)
            return

        if ctrl and key == Qt.Key.Key_V:
            self.paste()
            return
        if ctrl and key in (Qt.Key.Key_C, Qt.Key.Key_Insert) and not shift:
            if key == Qt.Key.Key_C:
                self._send(b"\x03")    # 无选区的 Ctrl+C = 中断信号
            return

        # 滚动后任意输入先回到底部
        if self._offset:
            self._offset = 0
            self.update()

        seq = None
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            seq = b"\r"
        elif key == Qt.Key.Key_Backspace:
            seq = b"\x7f"
        elif key == Qt.Key.Key_Escape:
            seq = b"\x1b"
        elif key == Qt.Key.Key_Tab:
            seq = (b"\x1b[Z" if shift else b"\t")
        elif key == Qt.Key.Key_Backtab:          # Shift+Tab 在多数平台上是这个键码
            seq = b"\x1b[Z"
        elif key in _NAV:
            seq = _NAV[key]
            if key in _NAV_APP and self._app_cursor_mode():
                seq = _NAV_APP[key]
        elif ctrl and Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            seq = bytes([key - Qt.Key.Key_A + 1])
        elif ctrl and key in _CTRL_KEYS:
            seq = _CTRL_KEYS[key]

        if seq is not None:
            if alt:
                seq = b"\x1b" + seq
            self._send(seq)
            return

        text = e.text()
        if text and not ctrl and not alt:
            self._send(text.encode("utf-8"))
        elif text and alt:
            self._send(b"\x1b" + text.encode("utf-8"))

    # ---------- 输入法 ----------
    def set_ime_enabled(self, on: bool):
        """关掉 = 按键不经过输入法直接发出。系统输入法停在中文模式时，开着输入法
        敲字母会先进组字——组字内容画在光标处，但想「敲什么发什么」的人可以关掉。"""
        on = bool(on)
        if on == self._ime:
            return
        self._ime = on
        self._preedit = ""
        try:
            QGuiApplication.inputMethod().reset()
            QGuiApplication.inputMethod().commit()
        except Exception:
            pass
        if not self._readonly:          # 只读台永远不开输入法
            self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, on)
        self.update()

    def set_readonly(self, on: bool = True):
        """只读台：只看不发（FTP/TFTP 这类没有远端 shell 的会话用它显示日志）。"""
        self._readonly = bool(on)
        if on:
            self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self._ime = False
            self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, False)
            self._preedit = ""

    def inputMethodEvent(self, e):
        pre = e.preeditString()
        pos = len(pre)
        for attr in e.attributes():
            if attr.type == QInputMethodEvent.AttributeType.Cursor:
                pos = max(0, min(len(pre), attr.start))
        self._preedit = pre
        self._preedit_pos = pos
        s = e.commitString()
        if s:
            self._send(s.encode("utf-8"))
        if pre and self._offset:
            self._offset = 0
        self.update()

    def inputMethodQuery(self, query):
        """告诉输入法光标在哪：候选窗才会跟着光标出现，而不是跑到屏幕角落。"""
        q = Qt.InputMethodQuery
        if query == q.ImEnabled:
            return self._ime and not self._readonly
        if query == q.ImCursorRectangle:
            return self._cursor_rect()
        if query == q.ImFont:
            return self._base_font
        if query == q.ImHints:
            return Qt.InputMethodHint.ImhNoPredictiveText | Qt.InputMethodHint.ImhNoAutoUppercase
        return None

    def _send(self, data: bytes):
        self.sig_input.emit(data)
        if self._local_echo:
            self._echo_local(data)

    def set_local_echo(self, on: bool):
        """开 = 发出去的按键自己画出来。Telnet 服务器说了不回显（或者压根不协商）时用；
        由会话决定开不开，这里只管画。"""
        self._local_echo = bool(on)

    def set_lnm(self, on: bool):
        """换行符同时回到行首（终端的 LNM 模式，同 PuTTY / MobaXterm 的 Implicit CR in every LF）：
        串口设备只发 \\n 不发 \\r 时，输出才不会一行比一行往右缩。"""
        self._lnm = bool(on)
        if on:
            self.screen.mode.add(20)

    def _echo_local(self, data: bytes):
        """本地回显：画出来的样子跟服务器回显的一样。转义序列（方向键、功能键、Alt 组合键）
        不画；退格要擦掉光标前一个字符；回车换行；控制字符画成 ^X。"""
        if len(data) > 1 and data[:1] == b"\x1b":
            return

        def flush(bb):
            # 退格判断要看「前面这些字符画上去之后」的光标位置，不能攒到最后一起画：
            # 粘贴进来的整块数据里带退格时，光标还没动过，会把该擦的字漏掉
            if not bb:
                return
            if self._offset:
                self._offset = 0
            self.feed(bb)
            del bb[:]

        out = bytearray()
        for b in data:
            if b == 0x1b:
                continue
            if b in (0x08, 0x7f):
                flush(out)
                if self.screen.cursor.x > 0:
                    flush(bytearray(b"\b \b"))
            elif b in (0x0d, 0x0a):
                out += b"\r\n"
            elif b == 0x09:
                out += b"\t"
            elif b < 0x20:
                out += ("^%c" % (b + 64)).encode("ascii")
            else:
                out.append(b)
        flush(out)

    # ---------- 焦点 ----------
    def focusInEvent(self, e):
        self._focused = True
        self.update()

    def focusOutEvent(self, e):
        self._focused = False
        self.update()
