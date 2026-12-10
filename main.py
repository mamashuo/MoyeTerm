# -*- coding: utf-8 -*-
"""MoyeTerm 入口。

调试/自检参数（正常使用不需要）：
  --debug-connect HOST --debug-user USER --debug-key PATH [--debug-password PW]
  --debug-shot OUT.png --debug-wait MS --debug-cmd "shell 命令"（回车执行）
  --debug-type "文本"（只输入不回车，用来看正在输入的那一行）
  --debug-theme light|dark  --debug-syntax keywords|unix|cisco|cmdline|off
  --debug-paste TEXT  --debug-upload 1  --debug-sftp 远程目录
  --debug-cdtest "目录1,目录2,…"（逐个切换并计时，结果打印到控制台）
  --debug-dlg settings|connect|custom|connect-telnet|connect-ftp|connect-tftp
      （弹出对话框并截它的图；connect-* 是预设了协议的新建会话对话框）
  --debug-proto ssh|telnet|ftp|tftp   配合 --debug-connect 用别的协议连
  --debug-tftp-get 远程文件名 / --debug-tftp-put 本地文件   截图前发起一次 TFTP 传输
  --debug-echo "文本"   Telnet：像敲键盘一样发一段字（不回车），看本地回显
"""
import argparse
import os
import posixpath
import sys
import time

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QInputMethodEvent, QKeyEvent
from PySide6.QtWidgets import QApplication

from app import icons
from app import theme
from app import tooltip
from app.connect_dialog import ConnectDialog
from app.custom_syntax_dialog import CustomSyntaxDialog
from app.mainwindow import MainWindow
from app.session_store import AppSettings, SessionStore
from app.settings_dialog import SettingsDialog

# --debug-demo-sessions 用：只在内存里，不写盘
_DEMO_SESSIONS = [
    {"name": "软路由", "host": "192.168.2.1", "port": 22, "username": "root",
     "auth": "key", "key_path": ""},
    {"name": "RackNerd 梯子", "host": "107.174.133.222", "port": 2333,
     "username": "root", "auth": "key", "key_path": ""},
    {"name": "Jetson Orin", "host": "172.23.240.210", "port": 22,
     "username": "nvidia", "auth": "password"},
    {"name": "wordpress-smilence-win", "host": "smilence.win", "port": 22,
     "username": "root", "auth": "password"},
    {"name": "交换机（Telnet）", "protocol": "telnet", "host": "192.168.2.2", "port": 23},
    {"name": "文件服务器（FTP）", "protocol": "ftp", "host": "192.168.2.3", "port": 21,
     "username": "anonymous"},
    {"name": "配置备份（TFTP）", "protocol": "tftp", "host": "192.168.2.4", "port": 69},
]


def keys_slow(terminal, text, delay=0.045):
    """像敲键盘一样一个字符一个字符发（走终端的 _send，本地回显会跟着生效），
    每个字符之间让事件循环转一下，画面和远端应答都是实时出来的。"""
    for ch in text:
        terminal._send(ch.encode("utf-8"))
        QApplication.processEvents()
        time.sleep(delay)
    QApplication.processEvents()


def main():
    ap = argparse.ArgumentParser(prog="MoyeTerm")
    ap.add_argument("--debug-connect")
    ap.add_argument("--debug-port", type=int, default=22)
    ap.add_argument("--debug-user", default="root")
    ap.add_argument("--debug-key", default="")
    ap.add_argument("--debug-password", default="")
    ap.add_argument("--debug-shot", default="")
    ap.add_argument("--debug-wait", type=int, default=6000)
    ap.add_argument("--debug-cmd", default="")
    ap.add_argument("--debug-type", default="")
    ap.add_argument("--debug-ime", default="",
                    help="模拟输入法组字（预编辑文本），看它是否画在光标处")
    ap.add_argument("--debug-ime-off", action="store_true", help="先关掉输入法再模拟")
    ap.add_argument("--debug-theme", default="")
    ap.add_argument("--debug-syntax", default="")
    ap.add_argument("--debug-paste", default="")
    ap.add_argument("--debug-upload", default="")
    ap.add_argument("--debug-sftp", default="")
    ap.add_argument("--debug-cdtest", default="")
    ap.add_argument("--debug-dlg", default="")
    ap.add_argument("--debug-proto", default="", help="ssh|telnet|ftp|tftp，配合 --debug-connect")
    ap.add_argument("--debug-tftp-get", default="", help="TFTP：截图前取一个文件（看日志台）")
    ap.add_argument("--debug-tftp-put", default="", help="TFTP：截图前上传一个本地文件")
    ap.add_argument("--debug-echo", default="",
                    help="Telnet：像敲键盘一样发一段字（不回车），看本地回显")
    ap.add_argument("--debug-telnet-login", default="", help="账号:密码，像真人一样敲进登录提示")
    ap.add_argument("--debug-dl", default="", help="截图前从远端下载这个文件（看传输与日志台）")
    ap.add_argument("--debug-sidebar", type=int, default=-1,
                    help=">=0 时关闭连接后自动收起会话栏（截图用；会话栏现在打开就显示）")
    ap.add_argument("--debug-demo-sessions", action="store_true",
                    help="往会话列表里塞几条只在内存里的演示会话（不落盘）")
    ap.add_argument("--debug-menu", default="",
                    help="弹出终端右键菜单并截它的图；写 main 截整个菜单（默认只截「语法高亮」子菜单）")
    ap.add_argument("--debug-disconnect", action="store_true",
                    help="截图前 1.5 秒主动断开（看断开后保留输出的效果）")
    ap.add_argument("--debug-reconnect", action="store_true",
                    help="截图前：断开 → 1 秒后手动重连 → 再敲一条命令（看断开提示条和重连后的状态）")
    ap.add_argument("--debug-drop", action="store_true",
                    help="截图前让远端自己退出（敲 exit），看掉线后的重连提示条")
    ap.add_argument("--debug-v6", default="",
                    help="v6 功能的真实窗口截图序列（要配合 --debug-connect）：给一个文件名前缀，"
                         "依次存 属主列 / 查找条 / 右键菜单 / 悬浮提示（整屏抓的）/ 断开提示条 / 串口对话框 / SSH 对话框")
    ap.add_argument("--debug-v7", default="",
                    help="v7 功能的真实窗口截图序列（不用连任何主机）：给一个文件名前缀，依次存 "
                         "欢迎页 / 本地终端 / shell 下拉 / 日志指示器 / 悬浮提示 / 指示器菜单 / 面板右键菜单 / 退出后")
    ap.add_argument("--debug-v10", default="",
                    help="v10 功能的真实窗口截图序列（不用连任何主机）：给一个文件名前缀，依次存 "
                         "欢迎页（关于在最右）/ 记录日志 / 停止记录后（按钮保留）/ 指示器菜单 / 规则详情 / 自定义关键字")
    args, _unknown = ap.parse_known_args()

    app = QApplication(sys.argv)
    app.setStyle("Fusion")             # 统一走 Fusion + 自带 QSS，深浅两套主题表现一致
    app.setApplicationName("MoyeTerm")
    app.setWindowIcon(icons.app_icon())
    tooltip.install(app)              # 悬浮提示统一走自己画的小圆角矩形
    store = SessionStore()
    settings = AppSettings()
    if args.debug_theme or args.debug_syntax:
        # 调试覆盖只留在内存里，不许被写回用户的 app.json
        settings.save = lambda: None
    if args.debug_theme:
        settings.set("theme", args.debug_theme)
    if args.debug_syntax:
        settings.set("syntax", args.debug_syntax)
    if args.debug_demo_sessions:
        for i, rec in enumerate(_DEMO_SESSIONS):
            store._sessions.append(dict(rec, id="demo_%d" % i))

    pref = settings.get("theme") or "auto"
    if pref == "auto":
        try:
            mode = ("dark" if QGuiApplication.styleHints().colorScheme()
                    == Qt.ColorScheme.Dark else "light")
        except Exception:
            mode = "light"
    else:
        mode = pref
    theme.set_mode(mode)
    app.setPalette(theme.make_palette())
    app.setStyleSheet(theme.make_app_qss())

    win = MainWindow(settings, store)
    if args.debug_sidebar >= 0:
        win._no_autocollapse = True
    # 每次打开都是最大化；--debug-wait-ms 小的截图调试不需要铺满全屏
    if args.debug_shot or args.debug_dlg or args.debug_menu or args.debug_v6 or args.debug_v7 \
            or args.debug_v10:
        if args.debug_v6 or args.debug_v7 or args.debug_v10:
            win.setGeometry(7, 20, 1320, 790)
        if args.debug_v7 or args.debug_v10:
            # 调试窗口只管显示、不抢键盘焦点（截图时用户可能正在别的窗口里干活）
            win.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        win.show()
    else:
        win.showMaximized()
    state = {"dlg": None, "menu": None}

    def do_cmd():
        v = win.active_view()
        if v is None or not v.session.is_connected:
            print("[debug] NOT connected when cmd due", flush=True)
            return
        if v.protocol == "telnet":
            # Telnet：一个键一个键地敲（连回车），走本地回显，跟真人输入一样
            keys_slow(v.terminal, args.debug_cmd + "\r")
        else:
            v.terminal.sig_input.emit((" " + args.debug_cmd + "\r").encode("utf-8"))
        print("[debug] cmd sent", flush=True)

    def do_type():
        v = win.active_view()
        if v is not None:
            v.terminal.sig_input.emit(args.debug_type.encode("utf-8"))
            print("[debug] typed (no Enter): %r" % args.debug_type, flush=True)

    def do_echo():
        """像敲键盘一样发字（不回车）：开着本地回显时终端里要能看到。"""
        v = win.active_view()
        if v is None:
            return
        for ch in args.debug_echo:
            v.terminal._send(ch.encode("utf-8"))
            QApplication.processEvents()
            time.sleep(0.04)
        s = v.session
        print("[debug] echo typed=%r  local_echo=%s  mode=%r" % (
            args.debug_echo, getattr(s, "local_echo", lambda: None)(),
            s.params.get("echo")), flush=True)

    def do_tftp():
        v = win.active_view()
        if v is None or v.protocol != "tftp":
            print("[debug] no tftp view", flush=True)
            return
        p = v.sftp
        if args.debug_tftp_get:
            p.cb_recent.setCurrentText(args.debug_tftp_get)
            p._download()
        if args.debug_tftp_put:
            p.ed_local.setText(args.debug_tftp_put)
            p.ed_remote.setText(os.path.basename(args.debug_tftp_put))
            p._upload()
        print("[debug] tftp enqueued get=%r put=%r dir=%s"
              % (args.debug_tftp_get, args.debug_tftp_put, p.save_dir), flush=True)

    def do_login():
        """Telnet：在 Username: / Password: 提示下像真人一样敲账号密码。"""
        t = win.active_view().terminal
        user, _, pw = args.debug_telnet_login.partition(":")
        keys_slow(t, user + "\r")
        time.sleep(0.6)                  # 等设备把下一个提示送过来
        keys_slow(t, pw + "\r")
        print("[debug] telnet login typed", flush=True)

    def do_dl():
        v = win.active_view()
        if v is None:
            return
        local = os.path.join(os.environ.get("TEMP", "."), "mobalite_dl_" + os.path.basename(args.debug_dl))
        v.manager.enqueue("down", local, args.debug_dl)
        print("[debug] download enqueued %s -> %s" % (args.debug_dl, local), flush=True)

    def do_ime():
        """模拟输入法组字：预编辑文本应当画在光标处（而不是什么都看不见）。"""
        v = win.active_view()
        if v is None:
            return
        t = v.terminal
        if args.debug_ime_off:
            t.set_ime_enabled(False)
        ev = QInputMethodEvent(args.debug_ime, [QInputMethodEvent.Attribute(
            QInputMethodEvent.AttributeType.Cursor, len(args.debug_ime), 1, None)])
        QCoreApplication.sendEvent(t, ev)
        print("[debug] ime preedit=%r  ime_on=%s  WA_InputMethodEnabled=%s  cursor_rect=%r"
              % (args.debug_ime, t._ime,
                 t.testAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled),
                 t.inputMethodQuery(Qt.InputMethodQuery.ImCursorRectangle)), flush=True)

    def do_paste():
        v = win.active_view()
        if v is None:
            print("[debug] no view for paste", flush=True)
            return
        QApplication.clipboard().setText(args.debug_paste)
        ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_V,
                       Qt.KeyboardModifier.ControlModifier)
        QCoreApplication.sendEvent(v.terminal, ev)
        print("[debug] paste sent: %r" % args.debug_paste, flush=True)

    def do_upload():
        v = win.active_view()
        if v is None or v.sftp is None:
            print("[debug] no file panel for upload", flush=True)
            return
        p = os.path.join(os.environ.get("TEMP", "."), "mobalite_upload_test.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write("upload test\n")
        v.sftp.manager.enqueue("up", p, "/root/mobalite_upload_test.txt")
        print("[debug] upload enqueued", flush=True)

    def do_sftp():
        """等真正连上了再去那个目录（exe 第一次启动慢，固定时间靠不住；没连上时 cd 是空操作）。"""
        v = win.active_view()
        if v is None or not v.session.is_connected or v.state != "connected":
            state["sftp_tries"] = state.get("sftp_tries", 0) + 1
            if state["sftp_tries"] < 150:            # 最多等 45 秒
                QTimer.singleShot(300, do_sftp)
            else:
                print("[debug] sftp cd: gave up waiting for the connection", flush=True)
            return
        state.pop("sftp_tries", None)
        if v.sftp is not None and hasattr(v.sftp, "cd"):
            v.sftp.cd(args.debug_sftp, force=True)
            print("[debug] sftp cd %s" % args.debug_sftp, flush=True)

    def sftp_settled(v):
        """指定了 --debug-sftp 时：那个目录已经列出来了（接下来要断开，得先真在那里待过）。"""
        if not args.debug_sftp or v.sftp is None or not hasattr(v.sftp, "cd"):
            return True
        want = posixpath.normpath(args.debug_sftp)
        return v.sftp.cwd == want and v.sftp._pending is None

    def do_disconnect():
        v = win.active_view()
        if v is not None:
            v.session.close()
            print("[debug] session closed", flush=True)

    def do_reconnect():
        """等真正连上了再断开（exe 第一次启动慢，固定时间靠不住）。"""
        v = win.active_view()
        if v is None:
            return
        if v.session.is_connected and v.state == "connected" and sftp_settled(v):
            win.disconnect_active()
            print("[debug] disconnected", flush=True)
            state.pop("rc_tries", None)
            QTimer.singleShot(1500, do_reconnect_go)
            return
        state["rc_tries"] = state.get("rc_tries", 0) + 1
        if state["rc_tries"] < 150:                 # 最多等 45 秒
            QTimer.singleShot(300, do_reconnect)
        else:
            print("[debug] reconnect test: gave up waiting for the first connection", flush=True)

    def do_reconnect_go():
        v = win.active_view()
        if v is None:
            return
        if v.state == "closed":
            ok = win.reconnect_active()
            print("[debug] reconnect -> %s" % ok, flush=True)
            state.pop("rg_tries", None)
            QTimer.singleShot(1500, do_reconnect_cmd)
            return
        state["rg_tries"] = state.get("rg_tries", 0) + 1
        if state["rg_tries"] < 150:
            QTimer.singleShot(300, do_reconnect_go)
        else:
            print("[debug] reconnect test: never reached closed", flush=True)

    def do_reconnect_cmd():
        v = win.active_view()
        if v is None:
            return
        if v.session.is_connected and v.state == "connected":
            keys_slow(v.terminal, "uptime\r")
            return
        state["rcmd_tries"] = state.get("rcmd_tries", 0) + 1
        if state["rcmd_tries"] < 150 and v.state != "closed":
            QTimer.singleShot(300, do_reconnect_cmd)
        else:
            print("[debug] NOT connected when reconnect-cmd due (state=%r)" % v.state, flush=True)

    def do_drop():
        v = win.active_view()
        if v is None or not v.session.is_connected:
            print("[debug] NOT connected when drop due", flush=True)
            return
        v.terminal.sig_input.emit(b"\rexit\r")      # 远端 shell 退出 = 连接被对端关掉
        print("[debug] sent exit (remote closes the session)", flush=True)

    def do_cdtest():
        """逐个切目录并计时（从发起到列表填充完）。"""
        v = win.active_view()
        if v is None or v.sftp is None or not hasattr(v.sftp, "cd"):
            return
        sftp = v.sftp
        queue = [p.strip() for p in args.debug_cdtest.split(",") if p.strip()]
        results = []
        t0 = {"t": 0.0}
        orig = sftp._listed

        def timed(seq, path, entries):
            orig(seq, path, entries)
            if t0["t"]:
                results.append((path, time.time() - t0["t"], len(entries)))
                t0["t"] = 0.0
                nxt()

        def nxt():
            if queue:
                p = queue.pop(0)
                t0["t"] = time.time()
                sftp.cd(p, force=True)
            else:
                sftp._listed = orig
                for p, dt, n in results:
                    print("[cdtest] %-40s %4d 项  %6.1f ms" % (p, n, dt * 1000), flush=True)
                QTimer.singleShot(400, do_shot)

        sftp._listed = timed
        nxt()

    def do_dlg():
        if args.debug_dlg == "settings":
            state["dlg"] = SettingsDialog(settings, win)
        elif args.debug_dlg == "custom":
            state["dlg"] = CustomSyntaxDialog(settings, win)
        elif args.debug_dlg.startswith("connect-"):
            proto = args.debug_dlg.split("-", 1)[1]
            state["dlg"] = ConnectDialog(win, {"protocol": proto})
        else:
            state["dlg"] = ConnectDialog(win)
        state["dlg"].show()

    def do_menu():
        v = win.active_view()
        if v is None:
            return
        m, _grp, acts = v.terminal._context_menu()
        if args.debug_menu == "main":
            # 整个终端右键菜单（看 Telnet 的「本地回显」、只读台少了哪些项）
            pick = m
        else:
            state["menu_root"] = m        # 子菜单挂在主菜单下，主菜单得留引用
            pick = acts["syntax_menu"]
        state["menu"] = pick
        t = v.terminal
        pick.popup(t.mapToGlobal(QPoint(t.width() // 3, t.height() // 2)))

    def do_shot():
        v = win.active_view()
        if v is not None:
            t = v.terminal
            print("[debug] conn=%s alive=%s rx=%s cols/rows=%sx%s backlog=%s resize_err=%r"
                  % (v.session.is_connected, v.session._alive, v.session.rx_total,
                     t.cols, t.rows, len(t.screen.backlog), v.session.last_resize_err),
                  flush=True)
            print("[debug] cursor=(%s,%s) syntax=%s cache=%d"
                  % (t.screen.cursor.x, t.screen.cursor.y, t.syntax_key,
                     len(t._syn_cache)), flush=True)
            if args.debug_type:
                scr = t.screen
                row = t._line_cells(len(scr.backlog) + scr.cursor.y)
                row_text = "".join((c.data if c.data else " ") for c in row)
                print("[debug] cursor row repr: %r" % row_text.rstrip(), flush=True)
                print("[debug] row marks: %r"
                      % [(s, e, c) for s, e, c, _f in t._row_marks(row_text)], flush=True)
            print("[debug] screen tail:\n" + "\n".join(
                (ln.rstrip() or "<blank>") for ln in t.screen.display[-8:]), flush=True)
            print("[debug] protocol=%s readonly=%s local_echo=%s"
                  % (v.protocol, t._readonly, t._local_echo), flush=True)
            if v.sftp is not None and hasattr(v.sftp, "cwd"):
                print("[debug] sftp cwd=%s rows=%d cache=%d pending=%r"
                      % (v.sftp.cwd, v.sftp.model.rowCount(), len(v.sftp._cache),
                         v.sftp._pending), flush=True)
            elif v.sftp is not None:
                print("[debug] file panel=%s save_dir=%s info=%r"
                      % (type(v.sftp).__name__, v.sftp.save_dir,
                         v.sftp.lbl_info.text()), flush=True)
            print("[debug] stats bar: %r visible=%s term_dim_visible=%s"
                  % (win.stats._vals, win.stats.isVisible(), win.lbl_term.isVisible()),
                  flush=True)
            print("[debug] status bar text: led=%r msg=%r term=%r"
                  % (win.led._text, win.lbl_msg.text(), win.lbl_term.text()), flush=True)
            tb_texts = [a.text() for a in win.tb.actions()]
            print("[debug] view state=%r last_error=%r by_user=%s | nodisc=%s toolbar=%s | "
                  "pill_btn=%s pill2=%s idle_btn=%s"
                  % (v.state, v.last_error, v.session.closed_by_user,
                     "断开" not in tb_texts and "关闭" not in tb_texts, tb_texts,
                     t._pill_btn, t._pill_btn2, t._idle_btn), flush=True)
        path = os.path.abspath(args.debug_shot)
        if state["dlg"] is not None and state["dlg"].isVisible():
            ok = state["dlg"].grab().save(path)
        elif state["menu"] is not None and state["menu"].isVisible():
            ok = state["menu"].grab().save(path)     # 只截菜单自身，不碰桌面
        else:
            ok = win.grab().save(path)
        print("[debug] shot saved=%s -> %s" % (ok, path), flush=True)
        QTimer.singleShot(200, app.quit)

    def v6_wait(done, what, fn, tries=150, tag="v6"):
        """每 200ms 看一眼 done()，成真就走 fn()；等太久（30 秒）也往下走，并在控制台留一笔。"""
        ok = done()
        state[tag + "_tries"] = state.get(tag + "_tries", 0) + 1
        if ok or state[tag + "_tries"] > tries:
            gave_up = not ok
            state[tag + "_tries"] = 0
            if gave_up:
                print("[debug] %s: gave up waiting for %s" % (tag, what), flush=True)
            fn()
        else:
            QTimer.singleShot(200, lambda: v6_wait(done, what, fn, tries, tag))

    def shot_composite(prefix, name, popup, at, fit=True, anchor=None, tag="shot"):
        """程序窗口 + 弹出的菜单 / 提示合成一张图（v6 / v7 截图序列共用）。两个控件各自
        grab / render，全程不读屏幕——程序窗口在后台时，按矩形截屏幕会把桌面上别的东西拍进来；
        菜单也不用真的弹出来。at：弹层左上角在程序窗口里的位置。fit：按内容大小排（菜单没显示过，
        尺寸还不对）；悬浮提示自己排好了大小，别动。

        真弹出来时弹层是独立的顶层窗口，Qt 会让它避开屏幕边；合成图只有程序窗口那么大，伸到
        窗口外面的部分会被裁掉——所以下面放不下就挪到 anchor 上面、右边放不下就往左挪。"""
        from PySide6.QtGui import QPainter, QPixmap
        base = win.grab()
        popup.ensurePolished()
        if fit:
            popup.resize(popup.sizeHint())
        x = max(0, min(at.x(), win.width() - popup.width() - 4))
        y = at.y()
        if y + popup.height() > win.height() and anchor is not None:
            y = max(0, anchor.mapTo(win, QPoint(0, 0)).y() - popup.height() - 2)
        at = QPoint(x, y)
        popup.move(win.mapToGlobal(at))
        out = QPixmap(base.size())
        out.setDevicePixelRatio(base.devicePixelRatio())
        p = QPainter(out)
        p.drawPixmap(0, 0, base)
        popup.render(p, at)
        p.end()
        ok = out.save("%s_%s.png" % (prefix, name))
        print("[debug] %s composite %s saved=%s at=(%d,%d) size=%dx%d"
              % (tag, name, ok, at.x(), at.y(), popup.width(), popup.height()), flush=True)
        return ok

    def shot_tip(prefix, name, widget, tag="shot"):
        """悬浮提示画到窗口图上：用提示窗自己的排版和定位（会避开屏幕边），只是不真的 show。"""
        tip = tooltip._window()
        if tip is None:
            tooltip._tip = tip = tooltip._TipWindow()
        real_show = tip.show
        tip.show = lambda: None
        try:
            tip.popup(widget.toolTip(), widget,
                      widget.mapToGlobal(QPoint(widget.width() // 2, widget.height() // 2)))
        finally:
            tip.show = real_show
        ok = shot_composite(prefix, name, tip, win.mapFromGlobal(tip.pos()), fit=False, tag=tag)
        print("[debug] %s tip size=%dx%d text=%r anchor=%s bg=%s composite saved=%s"
              % (tag, tip.width(), tip.height(), tip.text, type(tip.anchor).__name__,
                 theme.U("tip_bg"), ok), flush=True)
        return ok

    def do_v6():
        """v6 功能的真实窗口截图序列：文件面板属主列 → 查找条 → 右键菜单 → 悬浮提示
        （用它自己的排版画到窗口图上，不读屏幕）→ 断开提示条 → 串口 / SSH 对话框。"""
        from PySide6.QtWidgets import QToolButton
        prefix = os.path.abspath(args.debug_v6)
        v = win.active_view()
        if v is None:
            print("[debug] v6: no view", flush=True)
            app.quit()
            return
        t = v.terminal
        print("[debug] v6 theme=%s syntax=%s" % (theme.MODE, t.syntax_key), flush=True)

        def shot(name, widget=None):
            path = "%s_%s.png" % (prefix, name)
            ok = (widget if widget is not None else win).grab().save(path)
            print("[debug] v6 shot %s saved=%s" % (name, ok), flush=True)

        def step_sftp():
            p = v.sftp
            cols = p.model.columnCount()
            rows = [[p.model.item(r, c).text() if p.model.item(r, c) is not None else None
                     for c in range(cols)] for r in range(min(5, p.model.rowCount()))]
            print("[debug] v6 sftp cwd=%s rows=%d cols=%d head=%s" % (p.cwd, p.model.rowCount(), cols, rows),
                  flush=True)
            print("[debug] v6 header widths=%s" % [p.view.header().sectionSize(c) for c in range(cols)],
                  flush=True)
            print("[debug] v6 stats=%r" % win.stats._vals, flush=True)
            shot("1_main")
            t.sig_input.emit(b" echo see https://example.com/path?x=1 docs\r")
            QTimer.singleShot(700, step_listing)

        def step_listing():
            t.sig_input.emit(b" ls -l /etc | head -60\r")
            QTimer.singleShot(1800, step_find)

        def step_find():
            t.open_find()
            t._find_bar.ed.setText("root")
            QTimer.singleShot(500, step_find_shot)

        def step_find_shot():
            print("[debug] v6 find label=%r lids=%d cur=%r offset=%d bar=%dx%d"
                  % (t._find_bar.lbl.text(), len(t._find_lids), t._find_cur, t._offset,
                     t._find_bar.width(), t._find_bar.height()), flush=True)
            shot("2_find")
            t.close_find()
            m, _grp, _acts = t._context_menu()
            state["v6_menu"] = m
            m.popup(t.mapToGlobal(QPoint(t.width() // 3, t.height() // 2)))
            QTimer.singleShot(500, step_menu)

        def step_menu():
            print("[debug] v6 menu items=%s" % [a.text() for a in state["v6_menu"].actions()], flush=True)
            state["v6_menu"].grab().save("%s_3_menu.png" % prefix)
            state["v6_menu"].hide()
            # 悬浮提示挂在工具栏「记录日志」按钮旁边
            btn = next((b for b in win.findChildren(QToolButton) if b.defaultAction() is win.a_log), None)
            if btn is None:
                print("[debug] v6: toolbar button for a_log not found", flush=True)
                step_drop()
                return
            state["v6_btn"] = btn
            QTimer.singleShot(300, step_tip)

        def step_tip():
            # 真实的鼠标不在按钮上，提示真弹出来一来鼠标移动事件就会被收走（正常行为）：
            # 所以不弹，用提示窗自己的排版画到窗口图上
            shot_tip(prefix, "4_tip", state["v6_btn"], tag="v6")
            win.disconnect_active()
            QTimer.singleShot(1200, step_drop)

        def step_drop():
            print("[debug] v6 state=%r find_open=%s pill_btn=%r pill2=%r"
                  % (v.state, t.find_is_open(), t._pill_btn, t._pill_btn2),
                  flush=True)
            shot("5_drop")
            state["v6_dlgs"] = [
                ConnectDialog(win, {"protocol": "serial", "name": "开发板", "host": "COM3", "port": 115200}),
                ConnectDialog(win, {"protocol": "ssh", "name": "软路由", "host": "192.168.2.1", "port": 22,
                                    "username": "root", "auth": "key", "ssh_compress": True}),
            ]
            for d in state["v6_dlgs"]:
                d.show()
            QTimer.singleShot(700, step_dlgs)

        def step_dlgs():
            for d, name in zip(state["v6_dlgs"], ("6_serial", "7_ssh")):
                shot(name, d)
                d.close()
            QTimer.singleShot(300, app.quit)

        def connected():
            return v.state == "connected" and v.session.is_connected and v.sftp is not None

        def listed():
            p = v.sftp
            return p.cwd == "/etc" and p._pending is None and p.model.rowCount() > 10

        def owners_done():
            p = v.sftp
            for r in range(p.model.rowCount()):
                it = p.model.item(r, 3)
                if it is not None and it.text() and not it.text().isdigit():
                    return True
            return False

        def disk_done():
            return win.stats._vals.get("disk") is not None

        # 一步一步来：每步等它的条件成真再发起下一步（等不到也会往下走，截图里能看出问题）
        steps = [
            (connected, "first connection", lambda: v.sftp.cd("/etc", force=True)),
            (listed, "/etc listing", lambda: win._stats_clicked("disk")),
            (lambda: owners_done() and disk_done(), "owner names / disk", step_sftp),
        ]

        def run_steps(i):
            if i < len(steps):
                done, what, fn = steps[i]
                v6_wait(done, what, lambda: (fn(), run_steps(i + 1)))

        # 诊断：提示是被哪种事件收走的（真实鼠标不在按钮上时，鼠标移动事件会收走它）
        orig_filter = tooltip._filter.eventFilter

        def logged_filter(obj, ev):
            shown = tooltip._shown() is not None
            r = orig_filter(obj, ev)
            if shown and tooltip._shown() is None:
                print("[debug] v6 tip hidden by %s on %s" % (ev.type(), type(obj).__name__), flush=True)
            return r

        tooltip._filter.eventFilter = logged_filter
        run_steps(0)

    def do_v7():
        """v7 功能的真实窗口截图序列：欢迎页 → 本地终端（面板跟着 cd 走）→ shell 下拉 →
        日志指示器（状态栏 / 悬浮提示 / 菜单）→ 本地面板右键菜单 → 退出后的提示条。
        菜单和提示都不真的弹出来，用 shot_composite / shot_tip 画到窗口图上（不读屏幕）。"""
        from app import local_fs, sftp_panel
        prefix = os.path.abspath(args.debug_v7)
        print("[debug] v7 theme=%s" % theme.MODE, flush=True)

        def shot(name, widget=None):
            path = "%s_%s.png" % (prefix, name)
            ok = (widget if widget is not None else win).grab().save(path)
            print("[debug] v7 shot %s saved=%s" % (name, ok), flush=True)

        def composite(name, popup, at, fit=True, anchor=None):
            return shot_composite(prefix, name, popup, at, fit=fit, anchor=anchor, tag="v7")

        def tip_composite(name, widget):
            return shot_tip(prefix, name, widget, tag="v7")

        def later(ms, fn):
            QTimer.singleShot(ms, fn)

        def view():
            return win.active_view()

        def step_start():
            shot("0_welcome")
            win.open_local_terminal()                 # 不指定：开默认的 shell（Windows PowerShell）
            later(300, lambda: v6_wait(local_ready, "local terminal", step_cmds, tag="v7"))

        def local_ready():
            v = view()
            if v is None or v.state != "connected" or v.sftp is None:
                return False
            p = v.sftp
            return (p.cwd.lower() == local_fs.home().lower() and p._pending is None
                    and p.stack.currentWidget() is p.view and p.model.rowCount() > 5)

        def step_cmds():
            v = view()
            t = v.terminal
            print("[debug] v7 shell=%s rows=%d cols=%d panel rows=%d" % (v.params.get("shell"), t.rows, t.cols,
                                                                        v.sftp.model.rowCount()), flush=True)
            t.sig_input.emit("echo \"你好，MoyeTerm 本地终端\"\r".encode("utf-8"))
            later(900, lambda: t.sig_input.emit(b"cd C:\\Windows\r"))
            later(2400, lambda: t.sig_input.emit(
                b"Get-ChildItem *.log | Select-Object -First 4 Name,Length,LastWriteTime\r"))
            later(4200, lambda: v6_wait(lambda: view().sftp.cwd.lower() == "c:/windows"
                                        and view().sftp._pending is None and view().sftp.model.rowCount() > 5,
                                        "panel at C:/Windows", step_main, tag="v7"))

        def step_main():
            v = view()
            p = v.sftp
            print("[debug] v7 panel cwd=%r rows=%d path=%r pending=%r"
                  % (p.cwd, p.model.rowCount(), p.path_edit.text(), p._pending), flush=True)
            # 工具栏上没有「断开 / 关闭」按钮了（v9 删掉：和提示条上的按钮重复）
            tb_texts = [a.text() for a in win.tb.actions()]
            print("[debug] v7 toolbar=%s nodisc=%s"
                  % (tb_texts, "断开" not in tb_texts and "关闭" not in tb_texts), flush=True)
            shot("1_local")
            b = win.b_local
            win._fill_local_menu()
            print("[debug] v7 toolbar button=%r popup=%s dropdown=%s" % (
                b.text(), b.popupMode(),
                [(a.text(), a.isChecked()) for a in win.m_local.actions()]), flush=True)
            composite("2_dropdown", win.m_local, b.mapTo(win, QPoint(0, b.height())))
            win.a_log.setChecked(True)
            later(400, lambda: view().terminal.sig_input.emit(
                "Write-Output \"这一行会记进日志\"\r".encode("utf-8")))
            later(1600, after_cmd)

        def after_cmd():
            chip = win.log_chip
            print("[debug] v7 chip visible=%s text=%r path=%r" % (
                chip.isVisible(), chip.text(), chip.path()), flush=True)
            shot("3_log")
            shot("3_log_statusbar", win.statusBar())
            tip_composite("4_log_tip", chip)
            composite("5_log_menu", chip.menu(),
                      chip.mapTo(win, QPoint(chip.width() // 2, chip.height())), anchor=chip)
            step_panel_menu()

        def step_panel_menu():
            p = view().sftp
            captured = {}

            class _Capture(sftp_panel.QMenu):      # 面板的右键菜单：只把它截下来，不真的弹
                def exec(self, *_a):
                    captured["m"] = self
                    return None

            real = sftp_panel.QMenu
            sftp_panel.QMenu = _Capture
            try:
                p._menu(QPoint(80, 96))
            finally:
                sftp_panel.QMenu = real
            m = captured.get("m")
            if m is None:
                print("[debug] v7 panel menu NOT captured", flush=True)
            else:
                print("[debug] v7 panel menu items=%s" % [a.text() for a in m.actions()], flush=True)
                composite("6_panel_menu", m, p.view.mapTo(win, QPoint(80, 96)))
            step_exit()

        def step_exit():
            view().terminal.sig_input.emit(b"exit\r")
            later(900, lambda: v6_wait(lambda: view().state == "closed", "shell exit", step_done, tag="v7"))

        def step_done():
            v = view()
            t = v.terminal
            t.repaint()      # 强制重画一次，提示条上的按钮矩形就有了
            print("[debug] v7 state=%r msg=%r led=%r" % (
                v.state, win.lbl_msg.text(), win.led._text), flush=True)
            print("[debug] v7 pill btn=%r pill2=%r" % (t._pill_btn, t._pill_btn2), flush=True)
            shot("8_exited")
            later(400, app.quit)

        later(200, step_start)

    def do_v10():
        """v10 功能的真实窗口截图序列：欢迎页（「关于」已挪到最右、窗口标题 MoyeTerm）→
        本地终端 → 记录日志 → 停止记录（按钮保留，菜单里不再有「停止记录」）→
        语法高亮规则详情（网络配置）→ 自定义关键字（「不区分大小写」勾选态）。
        菜单不真的弹出来，用 shot_composite 画到窗口图上（不读屏幕）。"""
        from app import local_fs
        from app import syntax
        from app.syntax_detail_dialog import SyntaxDetailDialog
        prefix = os.path.abspath(args.debug_v10)
        print("[debug] v10 theme=%s title=%r" % (theme.MODE, win.windowTitle()), flush=True)

        def shot(name, widget=None):
            path = "%s_%s.png" % (prefix, name)
            ok = (widget if widget is not None else win).grab().save(path)
            print("[debug] v10 shot %s saved=%s" % (name, ok), flush=True)

        def composite(name, popup, at, anchor=None):
            return shot_composite(prefix, name, popup, at, anchor=anchor, tag="v10")

        def later(ms, fn):
            QTimer.singleShot(ms, fn)

        def view():
            return win.active_view()

        def menu_report(m):
            vis = [(a.text(), a.isVisible()) for a in m.actions() if a.text()]
            print("[debug] v10 menu items=%s" % vis, flush=True)
            return vis

        def about_report():
            aw = win.tb.widgetForAction(win.a_about)
            sw = win.tb.widgetForAction(win.a_settings)
            tb_w = win.tb.width()
            ax, aw_w = aw.mapTo(win, QPoint(0, 0)).x(), aw.width()
            sx = sw.mapTo(win, QPoint(0, 0)).x() + sw.width()
            print("[debug] v10 toolbar win_w=%d tb_w=%d about=(%d+%d) settings_right=%d about_right_gap=%d"
                  % (win.width(), tb_w, ax, aw_w, sx, (ax + aw_w) - tb_w), flush=True)

        def local_ready():
            v = view()
            if v is None or v.state != "connected" or v.sftp is None:
                return False
            p = v.sftp
            return (p.cwd.lower() == local_fs.home().lower() and p._pending is None
                    and p.stack.currentWidget() is p.view and p.model.rowCount() > 5)

        def chip_on():
            return win.log_chip.isVisible() and win.log_chip.recording()

        def chip_stopped():
            return win.log_chip.isVisible() and not win.log_chip.recording()

        def step_start():
            shot("0_welcome")
            about_report()
            win.open_local_terminal()                 # 不指定：开默认的 shell（Windows PowerShell）
            later(300, lambda: v6_wait(local_ready, "local terminal", step_log_on, tag="v10"))

        def step_log_on():
            win.a_log.setChecked(True)
            later(400, lambda: view().terminal.sig_input.emit(
                "Write-Output \"记录日志中\"\r".encode("utf-8")))
            later(1600, after_log_on)

        def after_log_on():
            chip = win.log_chip
            print("[debug] v10 chip on: visible=%s recording=%s path=%r"
                  % (chip.isVisible(), chip.recording(), chip.path()), flush=True)
            shot("1_log_on")
            shot("1_log_statusbar", win.statusBar())
            composite("1_log_menu", chip.menu(),
                      chip.mapTo(win, QPoint(chip.width() // 2, chip.height())), anchor=chip)
            menu_report(chip.menu())
            win.a_log.setChecked(False)               # 与菜单里点「停止记录」同一路径
            later(400, lambda: v6_wait(chip_stopped, "chip stopped", step_log_off, tag="v10"))

        def step_log_off():
            chip = win.log_chip
            stop_a = chip.menu().actions()[-1]
            sep = None
            for a in chip.menu().actions():
                if a.isSeparator():
                    sep = a
            print("[debug] v10 chip stopped: visible=%s recording=%s path_kept=%s "
                  "stop_visible=%s sep_visible=%s tip=%r"
                  % (chip.isVisible(), chip.recording(), bool(chip.path()),
                     stop_a.isVisible(), sep.isVisible() if sep is not None else None,
                     chip.toolTip()), flush=True)
            menu_report(chip.menu())
            shot("2_log_stopped")
            shot("2_log_statusbar", win.statusBar())
            composite("3_stopped_menu", chip.menu(),
                      chip.mapTo(win, QPoint(chip.width() // 2, chip.height())), anchor=chip)
            step_detail()

        def step_detail():
            d = SyntaxDetailDialog(win.settings, "cisco", win, win._edit_keywords)
            d.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            d.resize(1000, 700)
            d.show()
            state["v10_dlg"] = d
            later(700, step_detail_shot)

        def step_detail_shot():
            d = state["v10_dlg"]
            info = syntax.describe_rules(d.current_key())
            print("[debug] v10 detail: combo=%r meta=%r groups=%d sample_lines=%d"
                  % (d.cmb_key.currentText(), d.lbl_meta.text(), len(info["groups"]),
                     len(info["sample"].splitlines())), flush=True)
            shot("4_syntax_detail", d)
            d.close()
            d.deleteLater()
            step_custom()

        def step_custom():
            d = CustomSyntaxDialog(win.settings, win)
            d.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            d.resize(860, 640)
            d.chk_ci.setChecked(True)
            d.show()
            state["v10_dlg"] = d
            later(500, step_custom_shot)

        def step_custom_shot():
            d = state["v10_dlg"]
            print("[debug] v10 custom: chk_ci=%s text=%r"
                  % (d.chk_ci.isChecked(), d.chk_ci.text()), flush=True)
            shot("5_custom_check", d)
            d.close()
            d.deleteLater()
            later(300, app.quit)

        later(200, step_start)

    if args.debug_connect:
        proto = args.debug_proto or "ssh"
        rec = {
            "id": None, "name": "debug", "protocol": proto, "host": args.debug_connect,
            "port": args.debug_port, "username": args.debug_user,
            "auth": "key" if args.debug_key else "password",
            "key_path": args.debug_key, "save_password": False,
        }
        if proto == "ftp":
            rec.update(ftp_passive=True, ftp_tls=False, ftp_encoding="utf-8")
        runtime = {"password": args.debug_password, "key_passphrase": ""}
        print("[debug] connecting to %s (%s) ..." % (args.debug_connect, proto), flush=True)
        QTimer.singleShot(200, lambda: win.connect_rec(rec, runtime))

    if args.debug_v6:
        QTimer.singleShot(600, do_v6)          # 每一步自己等上一步的状态到位
    if args.debug_v7:
        QTimer.singleShot(500, do_v7)
    if args.debug_v10:
        QTimer.singleShot(500, do_v10)
    if args.debug_dlg:
        QTimer.singleShot(600, do_dlg)
    if args.debug_menu:
        QTimer.singleShot(max(1500, args.debug_wait - 1500), do_menu)
    if args.debug_disconnect:
        QTimer.singleShot(max(2500, args.debug_wait - 1500), do_disconnect)
    if args.debug_reconnect:
        QTimer.singleShot(4000, do_reconnect)      # 之后每一步都等上一步的状态到位
    if args.debug_drop:
        QTimer.singleShot(max(3000, args.debug_wait - 2500), do_drop)
    if args.debug_cmd:
        QTimer.singleShot(5300 if args.debug_telnet_login else 4000, do_cmd)   # 登录敲完再敲命令
    if args.debug_type:
        QTimer.singleShot(4500, do_type)
    if args.debug_ime:
        QTimer.singleShot(args.debug_wait - 1500, do_ime)
    if args.debug_paste:
        QTimer.singleShot(5000, do_paste)
    if args.debug_upload:
        QTimer.singleShot(4500, do_upload)
    if args.debug_sftp:
        QTimer.singleShot(3500, do_sftp)
    if args.debug_echo:
        QTimer.singleShot(args.debug_wait - 1500, do_echo)
    if args.debug_telnet_login:
        QTimer.singleShot(3200, do_login)
    if args.debug_tftp_get or args.debug_tftp_put:
        QTimer.singleShot(args.debug_wait - 3000, do_tftp)
    if args.debug_dl:
        QTimer.singleShot(args.debug_wait - 2500, do_dl)
    if args.debug_cdtest:
        QTimer.singleShot(3500, do_cdtest)
    if args.debug_shot and not args.debug_cdtest:
        QTimer.singleShot(args.debug_wait, do_shot)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
