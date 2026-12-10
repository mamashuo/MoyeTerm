# -*- coding: utf-8 -*-
"""v6 新功能的离屏测试（不需要网络；串口用 pyserial 自带的 loop:// 自环，走的是真的 pyserial）。

  A. 清屏：屏幕 + 回看历史一起清空、终端状态复位、不发给远端；菜单里没有「重置终端」
  B. 断开后 R 重新连接 / Q 关标签；连着的时候是普通按键；正在连续打字时不算快捷键
  C. Tab / Shift+Tab 原样发给远端（焦点不跑）；应用光标键模式（DECCKM）
  D. 网址：单击用默认浏览器打开；拖选、点空白不打开；停在上面是手形
  E. 查找：回看历史 + 当前屏幕、自动定位、上一个 / 下一个、区分大小写、
     新输出之后当前命中不变、被挤出的历史不残留、高亮真画出来、快捷键
  F. 悬浮提示：小圆角、浅色白底 / 夜间深底、过滤器接管按钮 / 菜单项 / 标签页 / 列表项
  G. 状态栏：最左边是已启动时长；点「磁盘」发信号
  H. 文件面板：权限串、属主文字、FTP 列表 / MLSD 里的属主和权限
  I. 串口：帧格式规范化、自环收发、重连、打不开的报错、连接中关掉、磁盘手动刷新的结果
  J. 文件面板：连上后「回登录目录」是异步的，这期间用户去了别的目录（或者面板发现连上之前
     导航已经发出去了），迟到的登录目录不能把用户拉走
运行：python tests/v6_test.py [测试依赖目录]
"""
import faulthandler
import os
import sys
import tempfile
import threading
import time
import traceback

faulthandler.enable(all_threads=True)

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))          # mobalite/
TASK = os.path.dirname(BASE)
sys.path.insert(0, BASE)
DEPS = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(TASK, "_testdeps")
sys.path.insert(0, DEPS)
_FONTS = os.path.join(TASK, "_testfonts")
if os.path.isdir(_FONTS):
    os.environ.setdefault("QT_QPA_FONTDIR", _FONTS)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

TMP = tempfile.mkdtemp(prefix="mobalite_v6_")
from app import session_store                                  # noqa: E402
session_store.CONFIG_DIR = os.path.join(TMP, "config")
session_store.SESSIONS_FILE = os.path.join(session_store.CONFIG_DIR, "sessions.json")
session_store.APP_FILE = os.path.join(session_store.CONFIG_DIR, "app.json")
session_store.KNOWN_HOSTS = os.path.join(session_store.CONFIG_DIR, "known_hosts")
session_store.LOG_DIR = os.path.join(TMP, "logs")
session_store.EDIT_DIR = os.path.join(TMP, "edit")

import pyte.modes as mo                                        # noqa: E402
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt       # noqa: E402
from PySide6.QtGui import QColor, QHelpEvent, QKeyEvent, QMouseEvent          # noqa: E402
from PySide6.QtTest import QTest                               # noqa: E402
from PySide6.QtWidgets import (QApplication, QLineEdit, QListWidget, QListWidgetItem,  # noqa: E402
                               QMainWindow, QMenu, QTabBar, QToolButton, QVBoxLayout,
                               QWidget)

RESULTS = []
QT_ERRORS = []
NOMOD = Qt.KeyboardModifier.NoModifier
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
LEFT = Qt.MouseButton.LeftButton
NOBTN = Qt.MouseButton.NoButton


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print("%s %s%s" % ("PASS" if ok else "FAIL", name,
                       ("  —— " + str(detail)) if detail and not ok else ""), flush=True)


def _hook(*exc):
    text = "".join(traceback.format_exception(*exc))
    QT_ERRORS.append(text)
    print(text, end="", flush=True)


sys.excepthook = _hook
APP = QApplication(sys.argv)


def pump(ms=60):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        APP.processEvents()
        time.sleep(0.005)


def wait_until(pred, timeout=8.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        APP.processEvents()
        if pred():
            return True
        time.sleep(0.02)
    return False


def key(t, k, mods=NOMOD, text=""):
    """往控件里塞一对按下 / 松开事件（走 keyPressEvent）。text 是这个键打出来的字。"""
    for typ in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        QCoreApplication.sendEvent(t, QKeyEvent(typ, k, mods, text))


def click(widget, x, y):
    pos, gpos = QPointF(float(x), float(y)), QPointF(widget.mapToGlobal(QPoint(int(x), int(y))))
    QCoreApplication.sendEvent(widget, QMouseEvent(
        QEvent.Type.MouseButtonPress, pos, gpos, LEFT, LEFT, NOMOD))
    QCoreApplication.sendEvent(widget, QMouseEvent(
        QEvent.Type.MouseButtonRelease, pos, gpos, LEFT, NOBTN, NOMOD))
    APP.processEvents()


def move(widget, x, y, pressed=False):
    pos, gpos = QPointF(float(x), float(y)), QPointF(widget.mapToGlobal(QPoint(int(x), int(y))))
    QCoreApplication.sendEvent(widget, QMouseEvent(
        QEvent.Type.MouseMove, pos, gpos, NOBTN, LEFT if pressed else NOBTN, NOMOD))
    APP.processEvents()


def press(widget, x, y, release_at=None):
    """按下，拖到 release_at，松开（拖出选区）。"""
    a = QPointF(float(x), float(y))
    b = QPointF(*(float(v) for v in (release_at or (x, y))))
    ga = QPointF(widget.mapToGlobal(QPoint(int(x), int(y))))
    gb = QPointF(widget.mapToGlobal(QPoint(int(b.x()), int(b.y()))))
    QCoreApplication.sendEvent(widget, QMouseEvent(QEvent.Type.MouseButtonPress, a, ga, LEFT, LEFT, NOMOD))
    QCoreApplication.sendEvent(widget, QMouseEvent(QEvent.Type.MouseMove, b, gb, NOBTN, LEFT, NOMOD))
    QCoreApplication.sendEvent(widget, QMouseEvent(QEvent.Type.MouseButtonRelease, b, gb, LEFT, NOBTN, NOMOD))
    APP.processEvents()


def make_term():
    from app.terminal import TerminalWidget
    t = TerminalWidget()
    t.resize(900, 520)
    t.show()
    pump(80)
    t.set_connected(True)
    return t


def row_text(t, y, in_backlog=False):
    cells = t.screen.backlog[y] if in_backlog else t._line_cells(len(t.screen.backlog) + y)
    return "".join(c.data or "" for c in cells).rstrip()


def near_count(img, hexcolor, tol=40):
    target = QColor(hexcolor)
    n = 0
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            if abs(c.red() - target.red()) + abs(c.green() - target.green()) \
                    + abs(c.blue() - target.blue()) < tol:
                n += 1
    return n


def main():
    from app import protocols, theme, tooltip
    from app.ftp_fs import FtpFs, _attr, _mode_from_str, _unix_facts, _parse_list_line
    from app.serial_session import SerialSession
    from app.sftp_panel import _owner_text, _owner_tip, _perm_str, _perm_text
    from app.ssh_session import SshSession
    from app.statusbar import StatsBar
    import app.terminal as term_mod
    import app.tooltip as tip_mod
    from app.terminal import TERM_PAD_X, TERM_PAD_Y

    # ================= A. 清屏 =================
    print("== A. 清屏 ==", flush=True)
    t = make_term()
    sent = []
    t.sig_input.connect(sent.append)
    for i in range(70):
        t.feed(("row %02d something here\r\n" % i).encode())
    pump(60)
    n_back = len(t.screen.backlog)
    check("准备：输出滚出了回看历史", n_back >= 40, n_back)
    t.feed(b"\x1b[?1049h\x1b[?25l")            # 全屏程序进过（开过模式、藏了光标）
    t._offset, t._sel = 5, ((0, 0), (2, 3))
    t.clear_screen()
    scr = t.screen
    # pyte 里「空格子」的 data 是一个空格：数的是非空白字符
    nonempty = sum(1 for y in range(t.rows) for x in range(t.cols)
                   if (scr.buffer[y][x].data or "").strip())
    check("清屏：回看历史清空", len(scr.backlog) == 0, len(scr.backlog))
    check("清屏：屏幕上的字全没了", nonempty == 0, nonempty)
    check("清屏：光标回到左上角，滚动位置 / 选区 / 终端模式都复位",
          (scr.cursor.x, scr.cursor.y) == (0, 0) and t._offset == 0 and t._sel is None
          and scr.mode == {mo.DECAWM, mo.DECTCEM}, (scr.cursor.x, scr.cursor.y, scr.mode))
    check("清屏：什么都不发给远端", sent == [], sent)
    t.feed(b"after clear\r\n")
    check("清完之后来的输出从第一行开始", row_text(t, 0) == "after clear", repr(row_text(t, 0)))
    m, grp, acts = t._context_menu()
    check("右键菜单：有「清屏」「查找」，没有「重置终端」",
          {"clear", "find"} <= set(acts) and "reset" not in acts, set(acts))
    for i in range(30):
        t.feed(("x%d\r\n" % i).encode())
    t._run_menu_action(m, grp, acts, acts["clear"])
    check("右键菜单的「清屏」就是这件事", len(scr.backlog) == 0 and sent == [], len(scr.backlog))
    m.deleteLater()
    t.set_lnm(True)
    t.feed(b"aaa\nbbb\n")
    check("「换行回到行首」：只发 \\n 的输出不会一行比一行往右缩",
          row_text(t, 0) == "aaa" and row_text(t, 1) == "bbb", (row_text(t, 0), row_text(t, 1)))
    t.clear_screen()
    check("清屏后「换行回到行首」还留着", mo.LNM in scr.mode and scr.mode != {mo.DECAWM, mo.DECTCEM})
    t.close()

    # ================= B. R / Q =================
    print("== B. 断开后 R / Q ==", flush=True)
    t = make_term()
    rec, clo, inp = [], [], []
    t.sig_reconnect.connect(lambda: rec.append(1))
    t.sig_close.connect(lambda: clo.append(1))
    t.sig_input.connect(inp.append)
    key(t, Qt.Key.Key_R, text="r")
    key(t, Qt.Key.Key_Q, text="q")
    check("连着的时候 R / Q 是普通按键，原样发给远端", inp[-2:] == [b"r", b"q"] and rec == [] and clo == [],
          (inp, rec, clo))
    t.set_connected(False)                       # 断开
    key(t, Qt.Key.Key_R, text="r")
    check("断开后按 R → 重新连接", rec == [1] and clo == [], (rec, clo))
    key(t, Qt.Key.Key_Q, text="q")
    check("断开后按 Q → 关掉这个标签", clo == [1], (rec, clo))
    key(t, Qt.Key.Key_A, text="a")
    key(t, Qt.Key.Key_Q, text="q")               # 接着打出来的 q：是在打字
    check("正在连续打字时接着敲出的 q 不算快捷键（不然标签莫名没了）", clo == [1], clo)
    t._last_key_at = time.monotonic() - 1.0      # 停了半秒以上
    key(t, Qt.Key.Key_Q, text="q")
    check("停顿之后再按才算：关掉", clo == [1, 1], clo)
    t._last_key_at = None
    key(t, Qt.Key.Key_R, SHIFT, "R")
    check("大写 R（Shift+R）也重新连接", rec == [1, 1], rec)
    key(t, Qt.Key.Key_R, CTRL, "\x12")
    check("断开后 Ctrl+R 不是快捷键（照旧是发给远端的 Ctrl+R）", rec == [1, 1] and inp[-1] == b"\x12", (rec, inp[-1]))
    t.set_reconnecting(True)                     # 正在重连
    t._last_key_at = None
    key(t, Qt.Key.Key_R, text="r")
    key(t, Qt.Key.Key_Q, text="q")
    check("正在重连时按 R / Q 不理", rec == [1, 1] and clo == [1, 1], (rec, clo))
    t.set_reconnecting(False)
    t._last_key_at = None
    key(t, Qt.Key.Key_Return, text="\r")
    key(t, Qt.Key.Key_R, CTRL | SHIFT)
    check("回车 / Ctrl+Shift+R 照旧能重连", rec == [1, 1, 1, 1], rec)
    pump(40)                                     # 提示条的按钮矩形是画的时候算的
    pill = t._pill_btn
    check("断开提示条还画得出「重新连接」按钮", not pill.isEmpty() and pill.width() > 50, (pill.width(), pill.height()))
    t.grab()
    t.close()

    # ================= C. Tab / 应用光标键模式 =================
    print("== C. Tab / 应用光标键模式 ==", flush=True)
    t = make_term()
    inp = []
    t.sig_input.connect(inp.append)
    holder = QWidget()
    lay = QVBoxLayout(holder)
    other = QLineEdit()
    lay.addWidget(other)
    lay.addWidget(t)
    win = QMainWindow()
    win.setCentralWidget(holder)
    win.resize(900, 560)
    win.show()
    win.activateWindow()
    pump(80)
    t.setFocus()
    pump(40)
    key(t, Qt.Key.Key_Tab)
    key(t, Qt.Key.Key_Backtab, SHIFT)
    check("Tab / Shift+Tab 原样发给远端（以前被 Qt 当成切换焦点，根本发不出去）",
          inp[-2:] == [b"\t", b"\x1b[Z"], inp[-2:])
    active = APP.activeWindow() is win
    check("按完 Tab 焦点还在终端上（没跳到别的控件）",
          not active or APP.focusWidget() is t, (active, APP.focusWidget(), other))
    # 对话框里靠方向键走：普通模式发 ESC [ A，全屏程序开了应用光标键模式之后发 ESC O A
    key(t, Qt.Key.Key_Up)
    key(t, Qt.Key.Key_Down)
    t.feed(b"\x1b[?1h")
    key(t, Qt.Key.Key_Up)
    key(t, Qt.Key.Key_Down)
    key(t, Qt.Key.Key_Home)
    key(t, Qt.Key.Key_End)
    t.feed(b"\x1b[?1l")
    key(t, Qt.Key.Key_Up)
    check("应用光标键模式：进出各发各的序列",
          inp[-7:] == [b"\x1b[A", b"\x1b[B", b"\x1bOA", b"\x1bOB", b"\x1bOH", b"\x1bOF", b"\x1b[A"], inp[-7:])
    win.close()
    pump(40)

    # ================= D. 网址 =================
    print("== D. 网址 ==", flush=True)
    opened = []

    class _Desk:
        ok = True

        @staticmethod
        def openUrl(url):
            opened.append(url.toString())
            return _Desk.ok

    real_desk = term_mod.QDesktopServices
    term_mod.QDesktopServices = _Desk
    try:
        t = make_term()
        msgs = []
        t.sig_message.connect(msgs.append)
        t.feed(b"see https://example.com/a?b=1 now and https://b.io/x. ok (https://c.io/p(a))\r\n")
        pump(40)

        def at(col, row=0):
            return (TERM_PAD_X + col * t._cw + t._cw // 2, TERM_PAD_Y + row * t._ch + t._ch // 2)

        text, _cmap, _w = t._fold(t._line_cells(0))
        spans = term_mod.syntax.url_spans(text)
        check("准备：一行里认出三个网址", len(spans) == 3, (spans, text))
        click(t, *at(spans[0][0] + 3))
        check("单击网址 → 交给系统用默认浏览器打开", opened == ["https://example.com/a?b=1"], opened)
        click(t, *at(spans[1][0] + 3))
        check("网址后面的句点不算网址的一部分", opened[-1] == "https://b.io/x", opened[-1])
        click(t, *at(spans[2][0] + 3))
        check("括号成对出现时留在网址里", opened[-1] == "https://c.io/p(a)", opened[-1])
        n = len(opened)
        click(t, *at(1))
        check("点在普通文字上不打开", len(opened) == n, opened)
        press(t, *at(spans[0][0] + 2), release_at=at(spans[0][0] + 10))
        check("从网址上拖出选区：是复制，不打开",
              len(opened) == n and t._has_sel() and t._selected_text().startswith("tps://exa"),
              (len(opened), t._selected_text()))
        move(t, *at(spans[0][0] + 3))
        check("停在网址上：手形光标", t._over_url is True
              and t.cursor().shape() == Qt.CursorShape.PointingHandCursor, (t._over_url, t.cursor().shape()))
        move(t, *at(1))
        check("挪到普通文字上：还是工字光标",
              t._over_url is False and t.cursor().shape() == Qt.CursorShape.IBeamCursor, t.cursor().shape())
        _Desk.ok = False
        click(t, *at(spans[0][0] + 3))
        check("系统没有关联的浏览器：在状态栏说明，不崩",
              msgs and "打不开网址" in msgs[-1] and "example.com" in msgs[-1], msgs)
        _Desk.ok = True
        n = len(opened)
        t.set_syntax("off")
        click(t, *at(spans[0][0] + 3))
        check("关了语法高亮（没有下划线了）网址照样能点", len(opened) == n + 1, opened[-1:])
        n = len(opened)
        t.set_connected(False)                    # 断开后留着的那一屏，网址也还能点
        click(t, *at(spans[2][0] + 3))
        check("断开后保留的输出里，网址照样能点", len(opened) == n + 1, opened[-1:])
        t.feed(b"\x1b[2;1Hftp://x.io/a abchttp://b.io")     # 写在空着的第 2 行上
        pump(40)
        text, _cmap, _w = t._fold(t._line_cells(1))
        check("只有 http / https 算网址；紧跟着字母的不算", text.rstrip() == "ftp://x.io/a abchttp://b.io"
              and term_mod.syntax.url_spans(text) == [], text)
        n = len(opened)
        click(t, *at(0, 1))
        click(t, *at(13, 1))
        check("ftp:// 和挨着字母的那串点了不打开", len(opened) == n, (opened[-1:], text))
        t.grab()
        t.close()
    finally:
        term_mod.QDesktopServices = real_desk

    # ================= E. 查找 =================
    print("== E. 查找 ==", flush=True)
    # 当前命中的底色 (255,152,0,185) 带透明度，画在浅色主题的白底终端上实际是 #FFB446
    HIT = "#ffb446"
    t = make_term()
    inp = []
    t.sig_input.connect(inp.append)
    t.activateWindow()
    t.setFocus()
    pump(40)
    # 100 行输出，第 10 / 40 / 55 / 98 行里有 needle（前三处大小写混着）；最后一处一定还在屏幕上
    for i in range(100):
        if i in (10, 40, 98):
            line = "line %03d Needle here" % i
        elif i == 55:
            line = "line 055 needle low"
        else:
            line = "line %03d plain text" % i
        t.feed((line + "\r\n").encode())
    pump(60)
    rows, scr = t.rows, t.screen
    n_back = len(scr.backlog)
    check("准备：前面的输出在回看历史里，最后一处还在屏幕上",
          n_back == 100 - (rows - 1) and 98 >= n_back, (n_back, rows))
    QTest.keyClick(t, Qt.Key.Key_F, CTRL | SHIFT)
    pump(60)
    bar = t._find_bar
    check("Ctrl+Shift+F 打开查找条（输入框拿到焦点）",
          t.find_is_open() and bar.ed.hasFocus(), (t.find_is_open(), APP.focusWidget()))
    bar.ed.setText("needle")                      # 走真实的输入框：textChanged → 重新查找
    check("全部输出里找到 4 处（3 处在回看历史里），不分大小写",
          len(t._find_lids) == 4 and sorted(t._find_hits) == [10, 40, 55, 98], t._find_hits)
    check("屏幕上就有一处（第 98 行）：不滚动，直接定位到它", bar.lbl.text() == "4 / 4"
          and t._find_cur == (98, 9) and t._offset == 0, (bar.lbl.text(), t._find_cur, t._offset))
    img = t.grab().toImage()
    check("当前命中真画成了橙色底", near_count(img, HIT) > 20, near_count(img, HIT))
    t.grab()
    bar.b_next.click()
    y10 = 10 - (n_back - t._offset)
    check("下一个：绕回第一处（在回看历史里），滚到那一行，没被查找条挡住", bar.lbl.text() == "1 / 4"
          and t._find_cur == (10, 9) and t._offset > 0 and 2 <= y10 < rows,
          (bar.lbl.text(), t._find_cur, t._offset, y10))
    bar.b_next.click()
    y40 = 40 - (n_back - t._offset)
    check("再下一个：2 / 4，滚到第 40 行的那一处", bar.lbl.text() == "2 / 4" and t._find_cur == (40, 9)
          and 2 <= y40 < rows, (bar.lbl.text(), t._find_cur, y40))
    bar.b_prev.click()
    check("上一个：回到 1 / 4", bar.lbl.text() == "1 / 4" and t._find_cur == (10, 9), (bar.lbl.text(), t._find_cur))
    bar.b_prev.click()
    check("再往上：绕回最后一处，滚回底部", bar.lbl.text() == "4 / 4" and t._find_cur == (98, 9)
          and t._offset == 0, (bar.lbl.text(), t._find_cur, t._offset))
    QTest.keyClick(t, Qt.Key.Key_F3)
    check("F3 = 下一个：绕回第一个", bar.lbl.text() == "1 / 4", bar.lbl.text())
    QTest.keyClick(t, Qt.Key.Key_F3, SHIFT)
    check("Shift+F3 = 上一个：绕回最后一个", bar.lbl.text() == "4 / 4", bar.lbl.text())
    QTest.keyClick(bar.ed, Qt.Key.Key_Return)
    check("查找框里回车 = 下一个", bar.lbl.text() == "1 / 4", bar.lbl.text())
    QTest.keyClick(bar.ed, Qt.Key.Key_Return, SHIFT)
    check("Shift+回车 = 上一个", bar.lbl.text() == "4 / 4", bar.lbl.text())
    bar.b_case.setChecked(True)
    check("区分大小写：只剩全小写的那一处", bar.lbl.text() == "1 / 1" and t._find_cur == (55, 9), (bar.lbl.text(), t._find_cur))
    bar.ed.setText("Needle")
    check("区分大小写：首字母大写的三处，先定位到屏幕上那处", bar.lbl.text() == "3 / 3"
          and t._find_cur == (98, 9) and sorted(t._find_hits) == [10, 40, 98], (bar.lbl.text(), t._find_cur))
    bar.ed.setText("zzz")
    check("找不到：显示「无匹配」，不高亮", bar.lbl.text() == "无匹配" and t._find_lids == []
          and near_count(t.grab().toImage(), HIT) == 0, bar.lbl.text())
    bar.b_case.setChecked(False)                  # 不区分大小写，找 needle
    bar.ed.setText("needle")
    bar.b_next.click()                            # 当前 = 第 10 行那一处（1 / 4）
    t.feed(b"fresh needle line\r\n")              # 查找开着的时候来了新输出
    check("新输出里的命中也找得到（最多 150ms 后重找），当前那一处不变",
          wait_until(lambda: len(t._find_lids) == 5, 5) and bar.lbl.text() == "1 / 5"
          and t._find_cur == (10, 9), (bar.lbl.text(), t._find_cur, t._find_lids))
    t.feed(b"needle again\r\n" * 3)
    check("再来三行：8 处，当前还是原来那一处",
          wait_until(lambda: len(t._find_lids) == 8, 5) and t._find_cur == (10, 9), (len(t._find_lids), t._find_cur))
    QTest.keyClick(bar.ed, Qt.Key.Key_Escape)
    pump(40)
    check("Esc 关闭查找条", not t.find_is_open(), t.find_is_open())
    img = t.grab().toImage()
    check("关掉之后高亮没了", near_count(img, HIT) == 0, near_count(img, HIT))
    QTest.keyClick(t, Qt.Key.Key_F3)
    check("查找条没开的时候 F3 照常发给远端", inp and inp[-1] == b"\x1bOR", inp[-1:])
    QTest.keyClick(t, Qt.Key.Key_F, CTRL | SHIFT)
    pump(60)
    check("再打开：接着用上次的文字", t.find_is_open() and bar.ed.text() == "needle" and len(t._find_lids) == 8,
          (bar.ed.text(), len(t._find_lids)))
    bar.ed.setText("")
    check("文字清空：计数归零", bar.lbl.text() == "0 / 0" and t._find_lids == [], bar.lbl.text())
    t.close_find()

    # 回看历史满了之后，被挤出去的行不能留下过期命中
    import collections
    t2 = make_term()
    for i in range(30):
        t2.feed(("x line %d\r\n" % i).encode())
    t2.open_find()
    t2._find_bar.ed.setText("x")
    t2.screen.backlog = collections.deque(t2.screen.backlog, maxlen=10)   # 把回看历史缩到 10 行
    for i in range(30, 40):
        t2.feed(("x line %d\r\n" % i).encode())
    base = t2.screen.scrolled - 10
    check("回看历史满了：被挤出的行的命中清掉，也没有串到别的行上",
          wait_until(lambda: min(t2._find_lids) == base, 5)
          and len(t2._find_lids) == 10 + t2.rows - 1 and max(t2._find_lids) == t2.screen.scrolled + t2.rows - 2,
          (min(t2._find_lids), base, len(t2._find_lids), t2.screen.scrolled, t2.rows))
    t2.close_find()
    t2.close()

    # ================= F. 悬浮提示 =================
    print("== F. 悬浮提示 ==", flush=True)
    APP.setStyle("Fusion")
    APP.setPalette(theme.make_palette())
    APP.setStyleSheet(theme.make_app_qss())
    tooltip.install(APP)

    def tip_at(widget, pos):
        APP.sendEvent(widget, QHelpEvent(QEvent.Type.ToolTip, pos, widget.mapToGlobal(pos)))
        pump(40)
        tip = tip_mod._tip
        return tip if (tip is not None and tip.isVisible()) else None

    btn = QToolButton()
    btn.setText("A")
    btn.setToolTip("复制\n第二行")
    btn.resize(60, 26)
    btn.show()
    pump(40)
    tip = tip_at(btn, QPoint(10, 10))
    check("设了 toolTip 的按钮：弹的是自己画的提示", tip is not None and tip.text == "复制\n第二行",
          None if tip is None else tip.text)
    img = tip.grab().toImage()
    w, h = img.width(), img.height()
    lh = btn.fontMetrics().height()
    check("个头小：两行文字，上下留白合起来不到一个字高",
          h < lh * 2 + 22 and w < btn.fontMetrics().horizontalAdvance("第二行") + 2 * 8 + 2 * 5 + 4, (w, h, lh))
    check("浅色主题：白底深字", img.pixelColor(w // 2, 7).name().lower() == "#ffffff"
          and near_count(img, "#1f2430") > 5, (img.pixelColor(w // 2, 7).name(), w, h))
    check("圆角：四个角是透明的，不是直角", all(img.pixelColor(x, y).alpha() < 70 for x, y in ((6, 6), (w - 7, 6), (6, h - 7), (w - 7, h - 7))),
          [img.pixelColor(x, y).alpha() for x, y in ((6, 6), (w - 7, 6), (6, h - 7), (w - 7, h - 7))])
    theme.set_mode("dark")
    tooltip.refresh()
    pump(20)
    check("夜间主题：深底浅字", tip.grab().toImage().pixelColor(w // 2, 7).name().lower() == "#1a1a1f")
    theme.set_mode("light")
    tooltip.refresh()
    key(btn, Qt.Key.Key_A)
    check("一按键提示就收起来", not tip.isVisible())
    btn.setToolTip("<b>粗体</b>")
    check("带格式的富文本提示不接管（交给 Qt 自带的）", tip_at(btn, QPoint(10, 10)) is None)
    btn.close()
    menu = QMenu()
    act = menu.addAction("一项")
    act.setToolTip("菜单项的提示")
    menu.popup(QPoint(200, 200))
    pump(60)
    r = menu.actionGeometry(act)
    tip = tip_at(menu, r.center())
    check("菜单项的提示也走它", tip is not None and tip.text == "菜单项的提示")
    menu.hide()
    tb = QTabBar()
    tb.addTab("标签一")
    tb.setTabToolTip(0, "标签页的提示")
    tb.show()
    pump(40)
    tip = tip_at(tb, tb.tabRect(0).center())
    check("标签页的提示也走它", tip is not None and tip.text == "标签页的提示")
    tb.close()
    lw = QListWidget()
    it = QListWidgetItem("条目")
    it.setToolTip("列表项的提示")
    lw.addItem(it)
    lw.show()
    pump(40)
    rect = lw.visualItemRect(it)
    tip = tip_at(lw.viewport(), rect.center())
    check("列表项的提示也走它（事件落在视口上）", tip is not None and tip.text == "列表项的提示")
    lw.close()
    plain = QLineEdit()
    plain.show()
    pump(30)
    check("没设提示的控件：什么都不弹", tip_at(plain, QPoint(5, 5)) is None)
    plain.close()
    tooltip.hide()
    check("没有残留的提示窗", tip_mod._tip is None or not tip_mod._tip.isVisible())

    # ================= G. 状态栏 =================
    print("== G. 状态栏 ==", flush=True)
    sb = StatsBar()
    sb.show()
    pump(40)
    chips = sb._measure()[0]
    check("最左边一项是「已启动」", sb.KEYS[0] == "uptime" and chips[0][0] == "uptime" and sb.LABELS["uptime"] == "已启动")
    check("开机时长：不满一天「几时几分」，满了「几天几时」",
          (sb.uptime_text(0), sb.uptime_text(3661), sb.uptime_text(90061), sb.uptime_text(1234567),
           sb.uptime_text(None)) == ("0时00分", "1时01分", "1天1时", "14天6时", "—"),
          [sb.uptime_text(v) for v in (0, 3661, 90061, 1234567, None)])
    sb.set_values({"uptime": 90061, "disk": 42, "conns": 7})
    texts = {c[0]: sb._text(c[0], c[5]) for c in chips}
    check("各项的文字", texts == {"uptime": "1天1时", "cpu": "—", "mem": "—", "disk": "42%",
                                 "rx": "—", "tx": "—", "conns": "7"}, texts)
    check("连接数的提示写着每 5 秒，磁盘的提示写着点这里手动刷新",
          "5 秒" in sb.TIPS["conns"] and "1 分钟" in sb.TIPS["uptime"] and "点这里" in sb.TIPS["disk"])
    got = []
    sb.sig_click.connect(got.append)
    disk = next(c for c in chips if c[0] == "disk")
    click(sb, disk[3] + 2, sb.height() // 2)
    check("点「磁盘」→ 发出 disk", got == ["disk"], got)
    up = chips[0]
    click(sb, up[3] + 2, sb.height() // 2)
    check("点别的项也报出来（主窗口只对 disk 有反应）", got == ["disk", "uptime"], got)
    sb.grab()
    sb.close()
    ssh = SshSession({"host": "x"})
    got_stats, got_msgs = [], []
    ssh.sig_stats.connect(got_stats.append)
    ssh.sig_message.connect(got_msgs.append)
    check("没连上的时候点磁盘：不发查询", ssh.refresh_disk() is False)
    ssh._disk_done("23\n12G / 50G\n")
    check("df 的结果：使用率进监控条，人读的在状态栏", got_stats == [{"disk": 23}]
          and got_msgs and "23%" in got_msgs[-1] and "12G / 50G" in got_msgs[-1], (got_stats, got_msgs))
    ssh._disk_done("")
    check("远端没给结果：在状态栏说刷新失败", "失败" in got_msgs[-1], got_msgs[-1])

    # ================= H. 文件面板的权限 / 属主 =================
    print("== H. 权限 / 属主 ==", flush=True)
    perm = {"drwxr-xr-x": 0o40755, "lrwxrwxrwx": 0o120777, "-rw-------": 0o100600,
            "crw-rw-r--": 0o20664, "-rwsr-xr-x": 0o104755, "drwxr-sr-x": 0o42755,
            "drwxrwxrwt": 0o41777, "-rwx--x--x": 0o100711}
    check("权限串 -> 数字 -> 权限串，来回一致（含 setuid / setgid / 粘滞位 / 设备）",
          all(_mode_from_str(s) == v and _perm_str(v) == s for s, v in perm.items()),
          {s: (_mode_from_str(s), _perm_str(v)) for s, v in perm.items() if _mode_from_str(s) != v or _perm_str(v) != s})
    check("带 ACL 的 + / SELinux 的 . 不影响；认不出的给 None",
          _mode_from_str("drwxr-x---+") == 0o40750 and _mode_from_str("-rw-r--r--.") == 0o100644
          and _mode_from_str("xxxxxxxxxx") is None and _mode_from_str("rwx") is None)
    import paramiko
    import stat as statmod
    fake = _attr("a.txt", False)
    check("FTP 适配器自己补的假权限位不显示成权限", fake.st_mode == statmod.S_IFREG | 0o644
          and _perm_text(fake) == "—" and _owner_text(fake) == "—" and _owner_tip(fake) == "")
    real = _attr("etc", True, mode=0o40750, owner="root", group="root")
    check("列表里带出来的真权限和属主照显示", _perm_text(real) == "drwxr-x---" and _owner_text(real) == "root"
          and _owner_tip(real) == "属主 root · 组 root", (_perm_text(real), _owner_text(real), _owner_tip(real)))
    a = paramiko.SFTPAttributes()                 # SFTP：只有数字 uid / gid
    a.st_mode, a.st_uid, a.st_gid = 0o100644, 0, 1000
    check("SFTP 条目：名字没翻出来之前先显示数字 uid", _perm_text(a) == "-rw-r--r--" and _owner_text(a) == "0"
          and _owner_tip(a) == "属主 0 · 组 1000", (_perm_text(a), _owner_text(a), _owner_tip(a)))
    a.owner, a.group = "root", "users"
    check("翻出来之后：名字，提示里带数字 id", _owner_text(a) == "root"
          and _owner_tip(a) == "属主 root（uid 0） · 组 users（gid 1000）", _owner_tip(a))
    check("符号链接的权限串以 l 开头", _perm_str(0o120777) == "lrwxrwxrwx")
    check("UNIX 风格 LIST 行：权限位 / 属主 / 组都取出来",
          _unix_facts("-rw-r--r--   1 root   root    1234 Jan  1 12:00 a.txt") == (0o100644, "root", "root"),
          _unix_facts("-rw-r--r--   1 root   root    1234 Jan  1 12:00 a.txt"))
    r = _parse_list_line("-rw-r--r-- alice 99 Feb  2 2020 b.txt")
    check("只列属主、不列组的服务器也认（名字 / 大小照旧解析）",
          _unix_facts("-rw-r--r-- alice 99 Feb  2 2020 b.txt") == (0o100644, "alice", None)
          and r is not None and r[:3] == ("b.txt", False, 99) and r[4] is False, r)
    check("Windows 风格 / total 行没有权限信息", _unix_facts("11-12-2020 09:30AM <DIR> pub") == (None, None, None)
          and _unix_facts("total 3") == (None, None, None))

    class _Ftp:
        @staticmethod
        def mlsd(_path):
            return [("etc", {"type": "dir", "unix.mode": "0755", "unix.owner": "root",
                             "unix.group": "root", "modify": "20260102030405"}),
                    ("f", {"type": "file", "size": "12", "unix.mode": "100644",
                           "unix.uid": "1000", "unix.gid": "1000"}),
                    ("l", {"type": "OS.unix-slink", "unix.mode": "777"}),
                    ("plain", {"type": "file", "size": "3"})]

    out = {e.filename: e for e in FtpFs._mlsd(_Ftp(), "/")}
    check("MLSD 的 UNIX 扩展事实：带类型位的权限原样用",
          out["etc"].st_mode == 0o40755 and out["etc"].owner == "root" and out["etc"].group == "root"
          and _perm_text(out["etc"]) == "drwxr-xr-x")
    check("MLSD：数字的 uid / gid 也能当属主显示", out["f"].st_mode == 0o100644
          and _owner_text(out["f"]) == "1000" and _owner_tip(out["f"]) == "属主 1000 · 组 1000")
    check("MLSD：只给后三位的权限从 type 补上文件类型（符号链接）",
          out["l"].st_mode == 0o120777 and statmod.S_ISLNK(out["l"].st_mode), oct(out["l"].st_mode))
    check("MLSD：没有 UNIX 事实的条目不冒充有权限", _perm_text(out["plain"]) == "—" and _owner_text(out["plain"]) == "—")

    # ================= I. 串口 =================
    print("== I. 串口 ==", flush=True)
    cfg = protocols.serial_config({"host": " loop:// ", "port": 9600, "serial_databits": 9,
                                   "serial_stopbits": "2", "serial_parity": "o", "serial_flow": "RTSCTS"})
    check("串口帧格式规范化（非法的数据位退回 8）",
          cfg == {"port": "loop://", "baud": 9600, "bytes": 8, "stopbits": 2.0, "parity": "O",
                  "flow": "rtscts", "crlf": False}, cfg)
    check("空记录 = 默认帧格式", protocols.serial_config({}) == {
        "port": "", "baud": 115200, "bytes": 8, "stopbits": 1.0, "parity": "N", "flow": "none", "crlf": False})
    check("地址：serial://COM3:115200；pyserial 的网址原样写", protocols.url_of(
        {"protocol": "serial", "host": "COM3", "port": 115200}) == "serial://COM3:115200"
        and protocols.label_of({"protocol": "serial", "host": "loop://"}) == "serial://loop://")
    check("串口属于「右边是可输入的终端」的协议", "serial" in protocols.TERMINALS
          and protocols.protocol_glyph("serial") == "plug")
    states, data = [], []
    ser = SerialSession({"protocol": "serial", "host": "loop://", "port": 115200,
                         "serial": protocols.serial_config({"host": "loop://"})})
    ser.sig_state.connect(states.append)
    ser.sig_data.connect(data.append)
    ser.start(80, 24)
    check("pyserial 自环：连上", wait_until(lambda: ser.is_connected and states and states[-1] == "connected", 10), states)
    check("pyserial 真的按这些参数打开了（115200 8N1 无流控）",
          ser.ser.baudrate == 115200 and ser.ser.bytesize == 8 and ser.ser.parity == "N"
          and ser.ser.stopbits == 1 and not ser.ser.xonxoff and not ser.ser.rtscts,
          (ser.ser.baudrate, ser.ser.bytesize, ser.ser.parity, ser.ser.stopbits))
    check("串口默认不本地回显（设备一般自己回显）", ser.local_echo() is False and ser.resize(120, 40) is None)
    ser.write(b"hello serial\r")
    check("写进去的字经自环收回来", wait_until(lambda: b"".join(data) == b"hello serial\r", 5), data)
    ser.close()
    check("关掉：状态 closed", wait_until(lambda: states[-1] == "closed") and not ser.is_connected, states)
    ser.reconnect(80, 24)
    check("重连：同一个会话对象再开一次", wait_until(lambda: states.count("connected") == 2 and ser.is_connected, 10), states)
    ser.close()
    wait_until(lambda: states[-1] == "closed")
    bad = SerialSession({"protocol": "serial", "host": "COM250", "port": 115200,
                         "serial": protocols.serial_config({"host": "COM250"})})
    errs, bstates = [], []
    bad.sig_error.connect(errs.append)
    bad.sig_state.connect(bstates.append)
    bad.start(80, 24)
    check("打不开的串口：说明是哪个口、为什么，然后回到 closed",
          wait_until(lambda: errs, 10) and "COM250" in errs[0] and "没有这个串口" in errs[0]
          and wait_until(lambda: bstates[-1] == "closed"), (errs, bstates))

    class _FakePort:
        def read(self, _n):
            time.sleep(0.05)
            return b""

        def write(self, d):
            return len(d)

        def close(self):
            pass

    real_serial = sys.modules["app.serial_session"].serial

    class _SlowSerial:
        def __init__(self, port=None, **_kw):
            time.sleep(0.6)                       # 打开得很慢：正好在「连接中」
            self.port = port
            self._p = _FakePort()

        def __getattr__(self, name):
            return getattr(self._p, name)

    sys.modules["app.serial_session"].serial = type("M", (), {"Serial": _SlowSerial})
    try:
        slow = SerialSession({"protocol": "serial", "host": "COM9", "port": 115200,
                              "serial": protocols.serial_config({"host": "COM9"})})
        sstates = []
        slow.sig_state.connect(sstates.append)
        slow.start(80, 24)
        check("连接中：有一次打开串口的尝试在进行", slow._connecting is True and slow.is_connected is False)
        slow.close()
        check("连接中关掉：马上是 closed", sstates == ["closed"], sstates)
        pump(900)                                  # 那次慢的打开这时才完成：结果必须丢弃
        check("被取消的那次打开迟到的结果没把会话变成「已连上」", not slow.is_connected, slow.is_connected)
    finally:
        sys.modules["app.serial_session"].serial = real_serial
    from app.serial_session import available_ports
    check("能列出本机的串口（没有也给个空表）", isinstance(available_ports(), list))

    # ================= J. 文件面板：迟到的「登录目录」不能盖掉后来的导航 =================
    print("== J. 迟到的登录目录 ==", flush=True)
    from app.sftp_panel import SftpPanel
    from app.transfer import TransferManager

    class _Ent:
        def __init__(self, name):
            self.filename, self.st_mode, self.st_size, self.st_mtime = name, 0o100644, 10, 1700000000
            self.st_uid, self.st_gid = 0, 0

    class _SlowHomeSftp:
        """问登录目录要等测试放行才答（慢线路）；列别的目录立刻答。"""

        def __init__(self, sess):
            self.sess = sess

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def normalize(self, _path):
            self.sess.gate.wait(8)
            return self.sess.home

        def listdir_iter(self, path):
            self.sess.lists.append(path)
            return iter([_Ent("a.txt"), _Ent("b.txt")])

        def stat(self, _p):
            raise IOError("no")

    class _SlowHomeSession:
        def __init__(self):
            self.is_connected = True
            self.gate = threading.Event()
            self.home = "/home/me"
            self.lists = []              # 实际列过哪些目录，按先后

        def browse_sftp(self):
            return _SlowHomeSftp(self)

    panels = []

    def new_panel():
        s = _SlowHomeSession()
        p = SftpPanel(s, TransferManager(s))
        panels.append(p)
        return p, s

    p1, s1 = new_panel()
    p1._poll_connected()                 # 面板发现连上了：切到列表、去问登录目录（卡在半路）
    p1.cd("/etc", force=True)            # 这段时间里用户已经去了别的目录
    check("用户去的目录照常列出来", wait_until(lambda: p1.cwd == "/etc" and p1._pending is None),
          (p1.cwd, p1._pending))
    s1.gate.set()                        # 登录目录这时才答
    pump(600)
    check("迟到的「回登录目录」没有把用户拉走",
          p1.cwd == "/etc" and p1._target == "/etc" and s1.lists == ["/etc"], (p1.cwd, s1.lists))

    p2, s2 = new_panel()
    p2._poll_connected()
    pump(150)
    check("没人动过：等登录目录的时候先不列别的", s2.lists == [], s2.lists)
    s2.gate.set()
    check("登录目录回来了就去列它", wait_until(lambda: p2.cwd == "/home/me" and p2._pending is None),
          (p2.cwd, s2.lists))

    p3, s3 = new_panel()
    p3._poll_connected()
    s3.is_connected = False
    p3._poll_connected()                 # 等的过程中断开了：未完成的请求作废
    s3.gate.set()
    pump(600)
    check("等登录目录时断开了：不列、不报错", s3.lists == [] and p3.cwd == "/" and QT_ERRORS == [],
          (s3.lists, p3.cwd, QT_ERRORS[:1]))

    p4, s4 = new_panel()
    p4.cd("/etc", force=True)            # 面板自己还没发现连上（它 400 毫秒才轮询一次），导航已经发出去了
    p4._poll_connected()                 # 面板这时才发现连上
    s4.gate.set()                        # 就算它去问登录目录也让立刻答：看会不会盖掉 /etc
    wait_until(lambda: p4.cwd == "/etc" and p4._pending is None)
    pump(700)                            # 给可能有的「回登录目录」留够时间露头
    check("发现连上时已经有导航在路上：不回登录目录盖掉它", s4.lists == ["/etc"] and p4.cwd == "/etc",
          (p4.cwd, s4.lists))
    p4._poll_connected()                 # 再轮询一次也不会补一次「回登录目录」
    pump(300)
    check("之后轮询到连接正常也不会再回登录目录", s4.lists == ["/etc"] and p4.cwd == "/etc", (s4.lists, p4.cwd))
    for p in panels:
        p._conn_timer.stop()
        p._tx_timer.stop()
        p.close()

    bad_n = RESULTS.count(False)
    check("整个过程 Qt 槽函数 / paintEvent 没有抛异常", QT_ERRORS == [], QT_ERRORS[:3])
    print("%s（%d 项，失败 %d）" % ("ALL PASS" if not bad_n else "FAILED", len(RESULTS), bad_n))
    sys.exit(1 if bad_n else 0)


if __name__ == "__main__":
    main()
