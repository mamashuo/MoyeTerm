# -*- coding: utf-8 -*-
"""界面层端到端（离屏渲染，不需要显示器）：本地起 Telnet / FTP / TFTP 服务器，
把主窗口、会话栏、四种会话标签页、会话对话框都跑一遍。

  A. 会话栏：四种协议的副标题、老记录兼容
  B. Telnet：终端占满、本地回显（auto / 关）、右键菜单项、状态栏、设备断开后回车重连
  C. FTP：文件面板 + 只读日志台（粘贴不往外发）、上传下载回环、隐藏文件、断开与重连
  D. TFTP：面板取 / 放文件、保存目录存回记录、失败提示、最近文件名、Ctrl+Shift+R 重连
  E. 快速连接框的地址写法
  F. 新建会话对话框：字段随协议换、记录来回一致
  G. 存密码的规矩；标签图标；自定义关键字预览能画出来
  H. 鼠标中键关标签；认证失败后重连要先重问密码；深色主题的颜色（纯黑底 + 指定的三个颜色）
运行：python tests/ui_proto_test.py [pyftpdlib 所在目录]
"""
import faulthandler
import os
import re
import sys
import tempfile
import time
import traceback

faulthandler.enable(all_threads=True)       # 原生崩溃时把各线程的 Python 调用栈打出来

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))          # mobalite/
TASK = os.path.dirname(BASE)                                                 # 任务文件夹
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(TASK, "scripts"))
DEPS = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(TASK, "_testdeps")
sys.path.insert(0, DEPS)
# 离屏平台在 Windows 上找不到字体（Qt 不再自带字体）：指到一小份系统字体上，不然画不出字
_FONTS = os.path.join(TASK, "_testfonts")
if os.path.isdir(_FONTS):
    os.environ.setdefault("QT_QPA_FONTDIR", _FONTS)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

TMP = tempfile.mkdtemp(prefix="mobalite_ui_")
from app import session_store                                  # noqa: E402
session_store.CONFIG_DIR = os.path.join(TMP, "config")         # 配置全部指到临时目录，别碰开发用的 config/
session_store.SESSIONS_FILE = os.path.join(session_store.CONFIG_DIR, "sessions.json")
session_store.APP_FILE = os.path.join(session_store.CONFIG_DIR, "app.json")
session_store.SYNTAX_CUSTOM_FILE = os.path.join(session_store.CONFIG_DIR, "syntax_custom.json")
session_store.KNOWN_HOSTS = os.path.join(session_store.CONFIG_DIR, "known_hosts")
session_store.LOG_DIR = os.path.join(TMP, "logs")
session_store.EDIT_DIR = os.path.join(TMP, "edit")
session_store.DOWNLOAD_DIR = os.path.join(TMP, "downloads")

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt       # noqa: E402
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent                   # noqa: E402
from PySide6.QtWidgets import QApplication                      # noqa: E402

RESULTS = []
QT_ERRORS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print("%s %s%s" % ("PASS" if ok else "FAIL", name,
                       ("  —— " + str(detail)) if detail and not ok else ""), flush=True)


def _hook(*exc):
    """Qt 的槽函数 / paintEvent 里抛出的异常会走到这里：记下来，最后一条都不许有。
    同时照样打印——吞掉异常只会让人误以为测试跑完了。"""
    text = "".join(traceback.format_exception(*exc))
    QT_ERRORS.append(text)
    print(text, end="", flush=True)


sys.excepthook = _hook

APP = QApplication(sys.argv)


def mouse(widget, typ, x, y, button):
    """往控件里塞一个鼠标事件（按下 / 松开），坐标是控件自己的局部坐标。"""
    pos = QPointF(float(x), float(y))
    gpos = QPointF(widget.mapToGlobal(QPoint(int(x), int(y))))
    mod = Qt.KeyboardModifier.NoModifier
    QApplication.sendEvent(widget, QMouseEvent(typ, pos, gpos, button, button, mod))
    APP.processEvents()


def click(widget, x, y, button=Qt.MouseButton.LeftButton):
    """合成一次点击：按下 + 松开。"""
    mouse(widget, QEvent.Type.MouseButtonPress, x, y, button)
    mouse(widget, QEvent.Type.MouseButtonRelease, x, y, button)


def pump(ms=60):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        APP.processEvents()
        time.sleep(0.005)


def wait_until(pred, timeout=12.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        APP.processEvents()
        if pred():
            return True
        time.sleep(0.02)
    return False


def keys(terminal, text):
    """像敲键盘一样一个字符一个字符发（走终端的 _send，本地回显会跟着生效）。"""
    for ch in text:
        terminal._send(ch.encode("utf-8"))
        APP.processEvents()
        time.sleep(0.004)


def screen_text(t):
    lines = ["".join(c.data or "" for c in row) for row in t.screen.backlog]
    lines += list(t.screen.display)
    return "\n".join(lines)


def console_text(v):
    return screen_text(v.terminal)


def menu_names(v):
    m, _grp, acts = v.terminal._context_menu()
    names = set(acts)
    m.deleteLater()
    return names


def tab_count(win):
    return win.tabs.count()


def close_active(win):
    pump(80)
    win._close_active_tab()
    pump(80)


def main():
    import proto_servers
    from app import icons, protocols, theme
    from app.connect_dialog import ConnectDialog
    from app.custom_syntax_dialog import CustomSyntaxDialog
    from app.mainwindow import MainWindow
    from app.secure_store import protect_str
    from app.session_manager import ROLE_OPEN, ROLE_PROTO, ROLE_SUB
    from app.session_store import AppSettings, SessionStore
    from app.sftp_panel import SftpPanel
    from app.tftp_panel import TftpPanel

    info, stop = proto_servers.start_all(BASE, DEPS, os.path.join(TMP, "root"))
    settings = AppSettings()
    store = SessionStore()
    recs = {
        "ssh": {"id": "t_ssh", "protocol": "ssh", "name": "软路由", "host": "192.168.2.1",
                "port": 22, "username": "root", "auth": "key"},
        "telnet": {"id": "t_tel", "protocol": "telnet", "name": "交换机", "host": "127.0.0.1",
                   "port": proto_servers.TELNET_PORT},
        "ftp": {"id": "t_ftp", "protocol": "ftp", "name": "文件服务器", "host": "127.0.0.1",
                "port": proto_servers.FTP_PORT, "username": "tester", "save_password": True,
                "password_enc": protect_str(proto_servers.FTP_PASS)},
        "tftp": {"id": "t_tftp", "protocol": "tftp", "name": "配置备份", "host": "127.0.0.1",
                 "port": proto_servers.TFTP_PORT},
        # v4 之前存的老记录：没有 protocol 字段
        "old": {"id": "t_old", "name": "老记录", "host": "10.0.0.9", "port": 22,
                "username": "root", "auth": "password"},
    }
    for r in recs.values():
        store.upsert(dict(r))
    win = MainWindow(settings, store)
    win._no_autocollapse = True
    win.resize(1500, 900)
    win.show()
    pump(120)

    # ================= A. 会话栏 =================
    print("== A. 会话栏 ==", flush=True)
    win.sidebar.reload()
    sb = win.sidebar.listw
    subs = {sb.item(i).data(ROLE_SUB).split("//")[-1]: sb.item(i).data(ROLE_PROTO) for i in range(sb.count())}
    check("五种会话都在列表里", sb.count() == 5, sb.count())
    check("SSH 副标题还是 user@host:port",
          any(s == "root@192.168.2.1:22" and p == "ssh" for s, p in subs.items()), subs)
    check("老记录（没有 protocol）当 SSH",
          any(s == "root@10.0.0.9:22" and p == "ssh" for s, p in subs.items()), subs)
    check("Telnet / FTP / TFTP 的副标题带 scheme",
          any(s == "127.0.0.1:%d" % proto_servers.TELNET_PORT and p == "telnet" for s, p in subs.items())
          and any(s.startswith("tester@") and p == "ftp" for s, p in subs.items())
          and any(s == "127.0.0.1:%d" % proto_servers.TFTP_PORT and p == "tftp" for s, p in subs.items()),
          subs)
    win.sidebar.grab()                                   # 自绘委托真画一遍
    side = win.sidebar.quick
    side.setText("ftp://tester:pw@127.0.0.1:1")          # 端口 1：连接会被立刻拒绝，顺带看报错路径
    got = []
    win.sidebar.sig_quick.connect(lambda rec, rt: got.append((rec, rt)))
    win.sidebar._quick_go()
    check("快速连接框：回车后发出 (记录, 运行时口令)",
          len(got) == 1 and got[0][0]["protocol"] == "ftp" and got[0][0]["port"] == 1
          and got[0][1]["password"] == "pw" and side.text() == "", got)
    stray = [w for w in win._views() if w.protocol == "ftp"]
    check("被拒绝的连接：报「FTP 连接失败」而不是一直转圈",
          wait_until(lambda: bool(stray) and stray[0].last_error, 15)
          and "FTP 连接失败" in stray[0].last_error and stray[0].state == "closed",
          [(w.state, w.last_error) for w in stray])
    # 连不上的那一页：有「重新连接」按钮，点了 / 按回车就再试一次
    sv = stray[0]
    win.tabs.setCurrentWidget(sv)
    pump(60)
    check("没连上：占位页带重连入口，右键菜单第一项是重新连接",
          sv.terminal._idle_retry is True and "reconnect" in menu_names(sv))
    check("没连上：工具栏上也没有「断开 / 关闭」按钮（v9 起不再放）",
          not {"断开", "关闭"} & {a.text() for a in win.tb.actions()},
          [a.text() for a in win.tb.actions()])
    win.grab()
    pump(40)
    btn = sv.terminal._idle_btn
    check("占位页上画出了重连按钮", not btn.isEmpty() and btn.width() > 60 and btn.height() > 14, (btn.width(), btn.height()))
    gen0 = sv.session._gen
    click(sv.terminal, btn.center().x(), btn.center().y())
    check("点占位页的按钮 → 又试了一次连接（照样失败，回到 closed）",
          wait_until(lambda: sv.session._gen == gen0 + 1 and sv.state == "closed", 15)
          and "FTP 连接失败" in sv.last_error, (sv.session._gen, sv.state, sv.last_error))
    QCoreApplication.sendEvent(sv.terminal, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                                                      Qt.KeyboardModifier.NoModifier))
    check("在失败页上按回车 → 再试一次",
          wait_until(lambda: sv.session._gen == gen0 + 2 and sv.state == "closed", 15),
          (sv.session._gen, sv.state))
    QCoreApplication.sendEvent(sv.terminal, QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_R,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
    check("Ctrl+Shift+R 也一样", wait_until(lambda: sv.session._gen == gen0 + 3 and sv.state == "closed", 15),
          (sv.session._gen, sv.state))
    for w in stray:
        win._close_view(w)
    pump(60)
    msgs = []
    win.sidebar.sig_status.connect(msgs.append)
    side.setText("http://x y")
    win.sidebar._quick_go()
    check("认不出的地址：不连接并在状态栏说明", len(got) == 1 and msgs and "认不出" in msgs[-1], msgs)

    # ================= B. Telnet =================
    print("== B. Telnet ==", flush=True)
    win.connect_rec(recs["telnet"])
    v = win.active_view()
    check("Telnet 标签页建起来了，右边是终端、没有左边栏",
          v is not None and v.protocol == "telnet" and v.sftp is None
          and win.tabs.tabIcon(win.tabs.currentIndex()).isNull() is False)
    check("连上（状态 connected）", wait_until(lambda: v.state == "connected"), (v.state, v.last_error))
    check("收到设备的登录提示", wait_until(lambda: "Username:" in console_text(v)), console_text(v)[-200:])
    check("服务器不协商不回显 → 自动开本地回显",
          v.session.local_echo() is True and v.terminal._local_echo is True)
    keys(v.terminal, "admin")
    check("敲的字立刻显示在终端里（本地回显）", console_text(v).rstrip().endswith("Username: admin"),
          repr(console_text(v)[-40:]))
    keys(v.terminal, "\r")
    check("回车后设备要密码", wait_until(lambda: "Password:" in console_text(v)), console_text(v)[-200:])
    keys(v.terminal, "123456\r")
    check("登录后出现提示符 Switch>", wait_until(lambda: "Switch>" in console_text(v)))
    keys(v.terminal, "show version\r")
    check("命令有回显、设备有应答",
          wait_until(lambda: "Uptime is 3 days" in console_text(v)), console_text(v)[-200:])
    check("命令只出现一次（没有重复字符）", console_text(v).count("show version") == 1,
          console_text(v).count("show version"))
    keys(v.terminal, "abcx")
    keys(v.terminal, "\x7f")                       # 退格：擦掉 x
    keys(v.terminal, "\r")
    check("退格在本地回显下能擦掉前一个字符", "abcx\r" not in console_text(v), repr(console_text(v)[-60:]))
    names = menu_names(v)
    check("右键菜单：有 本地回显 / 输入法 / 粘贴", {"echo", "ime", "paste"} <= names, names)
    check("状态栏：显示终端尺寸、不显示资源监控",
          win.lbl_term.isVisible() and win.lbl_term.text() == "%d×%d" % (v.terminal.cols, v.terminal.rows)
          and win.stats.isVisible() is False,
          (win.lbl_term.isVisible(), win.lbl_term.text(), win.stats.isVisible()))
    check("状态灯：已连接 telnet://…",
          "已连接" in win.led._text and "telnet://127.0.0.1:%d" % proto_servers.TELNET_PORT in win.led._text,
          win.led._text)
    check("会话栏里这条标成「已打开」", v.session_key() in win.sidebar._opened, win.sidebar._opened)
    win.grab()
    win.set_telnet_echo(v, False)
    pump(60)
    check("菜单里关掉本地回显：立刻生效",
          v.terminal._local_echo is False and v.session.local_echo() is False)
    check("关掉的状态存回会话记录", store.get("t_tel").get("telnet_echo") == "off", store.get("t_tel"))
    keys(v.terminal, "show ip int br\r")
    check("关掉回显后：敲的命令不显示，设备照样应答",
          wait_until(lambda: "GigabitEthernet0/0" in console_text(v))
          and "show ip int br" not in console_text(v), console_text(v)[-200:])
    win.set_telnet_echo(v, True)
    pump(60)
    check("再打开：恢复", v.terminal._local_echo is True and store.get("t_tel").get("telnet_echo") == "on")
    # 设备主动断开 → 提示条上出现「重新连接」→ 回车重连
    n_user = console_text(v).count("Username:")
    keys(v.terminal, "exit\r")
    check("设备断开连接：状态变 closed，而且不是用户关的",
          wait_until(lambda: v.state == "closed" and not v.session.closed_by_user, 12),
          (v.state, v.session.closed_by_user))
    win.grab()
    pump(40)
    pill = v.terminal._pill_btn
    check("断开后：终端提示条上画出了「重新连接」那一截",
          not pill.isEmpty() and pill.width() > 50 and pill.top() >= 0, (pill.width(), pill.height()))
    QCoreApplication.sendEvent(v.terminal, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                                                      Qt.KeyboardModifier.NoModifier))
    check("回车 → 重连成功，又收到设备的登录提示",
          wait_until(lambda: v.state == "connected" and console_text(v).count("Username:") > n_user, 12),
          (v.state, v.last_error))
    check("重连后终端里留着上次的内容，中间有分界线", "重新连接" in console_text(v))
    win._toggle_active()                       # 连着的时候喊断开 = 断开（原来在工具栏按钮上）
    check("连着时断开动作生效 = 断开", wait_until(lambda: v.state == "closed"), v.state)
    win.reconnect_view(v)
    check("主窗口的 reconnect_view 也能重连", wait_until(lambda: v.state == "connected"), (v.state, v.last_error))
    check("正在连接 / 已连接时再喊重连：不理会",
          win.reconnect_view(v) is False and v.reconnect() is False)
    close_active(win)
    check("关标签后 Telnet 会话结束", wait_until(lambda: not v.session._alive))

    # ================= C. FTP =================
    print("== C. FTP ==", flush=True)
    win.connect_rec(recs["ftp"])                   # 存过密码：不该弹密码框
    v = win.active_view()
    check("FTP 标签页：左边文件面板 + 右边只读日志台",
          v.protocol == "ftp" and isinstance(v.sftp, SftpPanel) and v.sftp.label == "FTP"
          and v.terminal._readonly is True)
    check("用存好的密码登录成功", wait_until(lambda: v.state == "connected"), (v.state, v.last_error))
    check("面板列出服务器根目录（含中文名）",
          wait_until(lambda: v.sftp.cwd == "/" and v.sftp.model.rowCount() >= 5),
          (v.sftp.cwd, v.sftp._pending, v.sftp.model.rowCount()))
    listing = [v.sftp.model.item(r, 0).text() for r in range(v.sftp.model.rowCount())]
    check("目录和文件都在", {"pub", "firmware", "readme.txt", "配置备份-2026-12-06.txt", "big.bin"} <= set(listing),
          listing)
    check("隐藏文件永远显示（. 开头的也在，面板上没有开关）",
          ".hidden-note.txt" in listing and not hasattr(v.sftp, "b_hidden"), listing)
    check("日志台：欢迎语 + 连接方式 + 用法提示",
          "220 MobaLite test FTP server ready" in console_text(v)
          and "被动模式" in console_text(v) and "已连接 ftp://tester@127.0.0.1:%d" % proto_servers.FTP_PORT
          in console_text(v), console_text(v))
    sent = []
    v.terminal.sig_input.connect(sent.append)
    APP.clipboard().setText("DELE readme.txt")
    v.terminal.paste()
    QCoreApplication.sendEvent(v.terminal, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_V,
                                                     Qt.KeyboardModifier.ControlModifier))
    v.terminal.setFocus()
    QCoreApplication.sendEvent(v.terminal, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A,
                                                     Qt.KeyboardModifier.ControlModifier))
    check("只读日志台：粘贴 / Ctrl+V 不会往服务器发任何东西", sent == [], sent)
    names = menu_names(v)
    check("只读台右键菜单：没有 粘贴 / 输入法 / 本地回显 / 重置终端，有 复制 / 全选 / 查找 / 清屏",
          not ({"paste", "ime", "echo", "reset"} & names)
          and {"copy", "selall", "syntax_menu", "find", "clear"} <= names,
          names)
    check("状态栏：FTP 不显示终端尺寸和资源监控",
          win.lbl_term.isVisible() is False and win.stats.isVisible() is False,
          (win.lbl_term.isVisible(), win.stats.isVisible()))
    v.sftp.cd("/firmware")
    check("切目录", wait_until(lambda: v.sftp.cwd == "/firmware" and v.sftp.model.rowCount() == 3),
          (v.sftp.cwd, v.sftp.model.rowCount(),
           [v.sftp.model.item(r, 0).text() for r in range(v.sftp.model.rowCount())]))
    down = os.path.join(TMP, "dl", "v1.bin")
    job = v.manager.enqueue("down", down, "/firmware/v1.0.0.bin")
    check("下载完成，内容一致",
          wait_until(lambda: job.finished) and job.status == "完成"
          and open(down, "rb").read() == proto_servers._FTP_FILES["firmware/v1.0.0.bin"],
          job.status)
    check("日志台记下了这次下载（完成信号从工作线程发来，要下一次事件循环才送达）",
          wait_until(lambda: "↓ 下载  /firmware/v1.0.0.bin" in console_text(v)
                     and "完成" in console_text(v)), console_text(v).strip()[-200:])
    up = os.path.join(TMP, "up", "上传测试.txt")
    os.makedirs(os.path.dirname(up))
    with open(up, "wb") as f:
        f.write("来自 MobaLite 的上传\n".encode("utf-8"))
    job = v.manager.enqueue("up", up, "/uploaded/上传测试.txt")
    check("上传到子目录（自动建目录）",
          wait_until(lambda: job.finished) and job.status == "完成"
          and os.path.isfile(os.path.join(info["ftp_root"], "uploaded", "上传测试.txt")), job.status)
    win.grab()
    win.disconnect_active()
    check("断开：状态变 closed，文件面板收回提示",
          wait_until(lambda: v.state == "closed"
                     and v.sftp.stack.currentWidget() is v.sftp.hint),      # 面板 400ms 才轮询一次
          (v.state, v.sftp.stack.currentWidget() is v.sftp.hint))
    check("状态灯变未连接", "未连接" in win.led._text, win.led._text)
    win.grab()
    pump(40)
    pill = v.terminal._pill_btn
    check("FTP 只读台断开后也有「重新连接」按钮", not pill.isEmpty() and pill.width() > 50, (pill.width(), pill.height()))
    n_hello = console_text(v).count("MobaLite test FTP server ready")
    click(v.terminal, pill.center().x(), pill.center().y())
    check("点提示条上的按钮 → 重新登录成功",
          wait_until(lambda: v.state == "connected", 12) and console_text(v).count("MobaLite test FTP server ready")
          == n_hello + 1, (v.state, v.last_error))
    check("日志台里记了分界线", "重新连接" in console_text(v))
    check("文件面板回到断开前所在的目录 /firmware（不是登录目录）",
          wait_until(lambda: v.sftp.cwd == "/firmware" and v.sftp.stack.currentWidget() is v.sftp.view
                     and v.sftp.model.rowCount() == 3, 12),
          (v.sftp.cwd, v.sftp._pending, v.sftp.model.rowCount()))
    win.grab()

    # ================= C3. 文件面板：名称列能拖 =================
    print("== C3. 名称列能拖 ==", flush=True)
    from PySide6.QtWidgets import QHeaderView            # noqa: E402
    from app.sftp_panel import _COL_NAME, _COL_SIZE, _StretchHeader   # noqa: E402
    panel = v.sftp
    hh = panel.view.header()
    vp = hh.viewport()
    pump(60)
    Stretch, Interactive = QHeaderView.ResizeMode.Stretch, QHeaderView.ResizeMode.Interactive
    L, LB = Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton
    edge = lambda: hh.sectionViewportPosition(_COL_NAME) + hh.sectionSize(_COL_NAME)   # noqa: E731
    total = lambda: sum(hh.sectionSize(i) for i in range(5))                           # noqa: E731
    y = max(4, vp.height() // 2)
    check("文件面板用的是可拖的表头", isinstance(hh, _StretchHeader), type(hh).__name__)
    check("换表头后 QTreeView 自带表头的默认值都在：文字左对齐、列可拖动、首列不可拖、表头可见",
          int(hh.defaultAlignment()) == int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
          and hh.sectionsMovable() and not hh.isFirstSectionMovable() and not hh.isHidden(),
          (int(hh.defaultAlignment()), hh.sectionsMovable(), hh.isFirstSectionMovable(), hh.isHidden()))
    check("名称列默认占满剩余宽度", hh.sectionResizeMode(_COL_NAME) == Stretch and total() == vp.width(),
          (hh.sectionSize(_COL_NAME), vp.width(), total()))
    w0 = hh.sectionSize(_COL_NAME)

    def drag(x0, dx):
        mouse(vp, QEvent.Type.MouseButtonPress, x0, y, L)
        steps = max(1, abs(dx) // 4)
        for i in range(1, steps + 1):
            mouse(vp, QEvent.Type.MouseMove, x0 + dx * i // steps, y, LB)
        mouse(vp, QEvent.Type.MouseButtonRelease, x0 + dx, y, L)
        pump(40)

    sort0 = (hh.sortIndicatorSection(), hh.sortIndicatorOrder())
    mouse(vp, QEvent.Type.MouseMove, edge() - 1, y, Qt.MouseButton.NoButton)
    check("悬停在名称列右边界上：左右箭头光标", vp.cursor().shape() == Qt.CursorShape.SplitHCursor,
          vp.cursor().shape())
    mouse(vp, QEvent.Type.MouseMove, 4, y, Qt.MouseButton.NoButton)
    check("离开边界：恢复普通箭头", vp.cursor().shape() == Qt.CursorShape.ArrowCursor, vp.cursor().shape())
    drag(edge() - 1, 60)
    check("拖名称列右边界 → 名称列变宽 60（以前占满模式的列怎么拖都不动）",
          hh.sectionSize(_COL_NAME) == w0 + 60 and hh.sectionResizeMode(_COL_NAME) == Interactive,
          (w0, hh.sectionSize(_COL_NAME), hh.sectionResizeMode(_COL_NAME)))
    w1 = hh.sectionSize(_COL_NAME)
    drag(edge() - 1, -120)
    check("往左拖 → 名称列变窄 120", hh.sectionSize(_COL_NAME) == w1 - 120, (w1, hh.sectionSize(_COL_NAME)))
    w2 = hh.sectionSize(_COL_NAME)
    win_w = win.width()
    win.resize(win_w + 120, win.height())
    pump(150)
    check("手动调过之后面板变宽：名称列保持用户设的宽度", hh.sectionSize(_COL_NAME) == w2,
          (w2, hh.sectionSize(_COL_NAME)))
    mouse(vp, QEvent.Type.MouseButtonPress, edge(), y, L)
    mouse(vp, QEvent.Type.MouseButtonRelease, edge(), y, L)
    mouse(vp, QEvent.Type.MouseButtonDblClick, edge(), y, L)
    mouse(vp, QEvent.Type.MouseButtonRelease, edge(), y, L)
    pump(60)
    check("双击名称列右边界 → 恢复占满剩余宽度",
          hh.sectionResizeMode(_COL_NAME) == Stretch and total() == vp.width() and hh.sectionSize(_COL_NAME) > w2,
          (hh.sectionSize(_COL_NAME), vp.width(), total()))
    check("双击边界不算点表头：排序没有变", (hh.sortIndicatorSection(), hh.sortIndicatorOrder()) == sort0)
    click(vp, edge() - 1, y)
    pump(40)
    check("只在边界上点一下没拖：名称列仍然占满", hh.sectionResizeMode(_COL_NAME) == Stretch,
          hh.sectionResizeMode(_COL_NAME))
    n1, s1 = hh.sectionSize(_COL_NAME), hh.sectionSize(_COL_SIZE)
    drag(hh.sectionViewportPosition(_COL_SIZE) + hh.sectionSize(_COL_SIZE) - 1, 30)
    check("拖「大小」列的右边界：大小列变宽、名称列让出同样的宽度，总宽仍等于视口",
          hh.sectionSize(_COL_SIZE) == s1 + 30 and hh.sectionSize(_COL_NAME) == n1 - 30 and total() == vp.width(),
          (n1, hh.sectionSize(_COL_NAME), s1, hh.sectionSize(_COL_SIZE), total(), vp.width()))
    win.resize(win_w, win.height())
    pump(120)
    win.grab()
    close_active(win)

    # ================= D. TFTP =================
    print("== D. TFTP ==", flush=True)
    win.connect_rec(recs["tftp"])
    v = win.active_view()
    check("TFTP 标签页：左边取/放面板 + 右边只读日志台",
          v.protocol == "tftp" and isinstance(v.sftp, TftpPanel) and v.terminal._readonly is True)
    check("会话就绪（UDP 无连接）", wait_until(lambda: v.state == "connected"), v.state)
    check("日志台有就绪说明", "TFTP 会话已就绪" in console_text(v), console_text(v))
    p = v.sftp
    check("保存目录缺省在软件目录的 downloads", os.path.normpath(p.save_dir)
          == os.path.normpath(session_store.DOWNLOAD_DIR), p.save_dir)
    p.cb_recent.setCurrentText("startup-config")
    p._download()
    got = os.path.join(p.save_dir, "startup-config")

    def idle():                       # 队列里没有进行中的任务
        return bool(v.manager.jobs) and all(j.finished for j in v.manager.jobs)
    check("按文件名取下来，内容一致",
          wait_until(idle) and v.manager.jobs[-1].status == "完成"
          and open(got, "rb").read() == proto_servers._TFTP_FILES["startup-config"],
          [j.status for j in v.manager.jobs])
    check("日志台和面板都报了完成",          # 完成信号从工作线程发来，要下一次事件循环才送达
          wait_until(lambda: "下载完成" in p.lbl_info.text())
          and "↓ 下载  startup-config" in console_text(v) and "完成" in console_text(v),
          (console_text(v).strip()[-200:], p.lbl_info.text()))
    p.cb_recent.setCurrentText("firmware.bin")
    p._download()
    check("多块文件（60 KB）内容一致",
          wait_until(lambda: os.path.isfile(os.path.join(p.save_dir, "firmware.bin"))
                     and sum(1 for j in v.manager.jobs if not j.finished) == 0)
          and os.path.getsize(os.path.join(p.save_dir, "firmware.bin")) == 60000)
    new_dir = os.path.join(TMP, "tftp_out")
    p._set_dir(new_dir)
    check("改保存目录 → 存回会话记录", store.get("t_tftp").get("tftp_dir") == new_dir
          and p.ed_dir.text() == new_dir, store.get("t_tftp"))
    local = os.path.join(TMP, "put", "hello.txt")
    os.makedirs(os.path.dirname(local))
    with open(local, "wb") as f:
        f.write(b"hello from mobalite\n")
    p.ed_local.setText(local)
    p.ed_remote.setText("")
    p._upload()
    srv_file = os.path.join(info["tftp_root"], "hello.txt")
    check("上传：远程名留空 = 用本地文件名",
          wait_until(lambda: os.path.isfile(srv_file) and sum(1 for j in v.manager.jobs if not j.finished) == 0)
          and open(srv_file, "rb").read() == b"hello from mobalite\n", [j.status for j in v.manager.jobs])
    p.cb_recent.setCurrentText("nope.cfg")
    p._download()
    check("取不存在的文件：报服务器的原话",
          wait_until(lambda: "nope.cfg" in console_text(v) and "失败" in console_text(v)
                     and sum(1 for j in v.manager.jobs if not j.finished) == 0)
          and "File not found" in console_text(v), console_text(v)[-300:])
    check("面板信息行用红色提示失败", "失败" in p.lbl_info.text(), p.lbl_info.text())
    check("最近取过的文件名被记住", settings.get("tftp_recent")[0] == "nope.cfg"
          and p.cb_recent.itemText(0) == "nope.cfg", settings.get("tftp_recent"))
    win.grab()
    win.disconnect_active()
    check("TFTP 手动断开：状态 closed",
          wait_until(lambda: v.state == "closed"), v.state)
    QCoreApplication.sendEvent(v.terminal, QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_R,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
    check("只读日志台上按 Ctrl+Shift+R → 重新就绪，日志台里有分界线",
          wait_until(lambda: v.state == "connected")
          and console_text(v).count("TFTP 会话已就绪") == 2 and "重新连接" in console_text(v),
          (v.state, console_text(v)[-160:]))
    close_active(win)

    # ================= E. 快速连接的地址写法 =================
    print("== E. 地址写法 ==", flush=True)
    pq = protocols.parse_quick

    def parsed(s):
        r = pq(s)
        return None if r is None else (r[0]["protocol"], r[0]["host"], r[0]["port"],
                                       r[0]["username"], r[1])
    check("host", parsed("1.2.3.4") == ("ssh", "1.2.3.4", 22, "root", {}), parsed("1.2.3.4"))
    check("user@host:port", parsed("root@192.168.2.1:2333") == ("ssh", "192.168.2.1", 2333, "root", {}),
          parsed("root@192.168.2.1:2333"))
    check("ssh://… 带路径只取主机", parsed("ssh://git@github.com:22/a/b") == ("ssh", "github.com", 22, "git", {}),
          parsed("ssh://git@github.com:22/a/b"))
    check("telnet://host", parsed("telnet://192.168.2.1") == ("telnet", "192.168.2.1", 23, "", {}),
          parsed("telnet://192.168.2.1"))
    check("ftp://user:密码@host:port", parsed("ftp://tester:pw@127.0.0.1:2121")
          == ("ftp", "127.0.0.1", 2121, "tester", {"password": "pw"}), parsed("ftp://tester:pw@127.0.0.1:2121"))
    check("ftp://host → 匿名", parsed("ftp://10.0.0.5") == ("ftp", "10.0.0.5", 21, "anonymous", {}),
          parsed("ftp://10.0.0.5"))
    check("tftp://host:port", parsed("tftp://10.0.0.5:6969") == ("tftp", "10.0.0.5", 6969, "", {}),
          parsed("tftp://10.0.0.5:6969"))
    check("[IPv6]:端口", parsed("[::1]:2222") == ("ssh", "::1", 2222, "root", {}), parsed("[::1]:2222"))
    check("TFTP 没有账号", pq("tftp://a:b@10.0.0.5") is None)
    check("空 / 带空格 / 不认识的 scheme", pq("") is None and pq("a b") is None and pq("http://x") is None)
    # 串口：光写 COM 口 / 带波特率 / 带 scheme
    check("COM3 → 串口，默认 115200", parsed("COM3") == ("serial", "COM3", 115200, "", {}), parsed("COM3"))
    check("com5:9600 → 串口（不分大小写，口名统一成大写）",
          parsed("com5:9600") == ("serial", "COM5", 9600, "", {}), parsed("com5:9600"))
    srec = pq("serial://COM7:230400")[0]
    check("serial://COM7:230400 → 串口记录带默认帧格式",
          (srec["protocol"], srec["host"], srec["port"]) == ("serial", "COM7", 230400)
          and srec["serial_databits"] == 8 and srec["serial_parity"] == "N"
          and srec["serial_flow"] == "none", srec)

    # ================= F. 新建会话对话框 =================
    print("== F. 会话对话框 ==", flush=True)
    full = {
        "ssh": {"id": "d1", "protocol": "ssh", "name": "n", "host": "h", "port": 2222,
                "username": "u", "auth": "password", "save_password": True},
        "telnet": {"id": "d2", "protocol": "telnet", "name": "n", "host": "h", "port": 2323,
                   "username": "", "telnet_echo": "off"},
        "ftp": {"id": "d3", "protocol": "ftp", "name": "n", "host": "h", "port": 2121,
                "username": "bob", "ftp_passive": False, "ftp_tls": True, "ftp_encoding": "gbk"},
        "tftp": {"id": "d4", "protocol": "tftp", "name": "n", "host": "h", "port": 6969,
                 "username": "", "tftp_dir": r"E:\tftp"},
        "serial": {"id": "d5", "protocol": "serial", "name": "n", "host": "COM7", "port": 115200,
                   "username": "", "serial_databits": 7, "serial_stopbits": 2,
                   "serial_parity": "E", "serial_flow": "xonxoff", "serial_crlf": True,
                   "serial_echo": "on"},
    }
    full["ssh"]["ssh_compress"] = True
    for proto in protocols.KEYS:
        dlg = ConnectDialog(None, full[proto])
        out, rt = dlg.result_record()
        keys_to_keep = [k for k in full[proto] if k not in ("save_password", "password_enc")]
        same = all(out.get(k) == full[proto][k] for k in keys_to_keep)
        check("编辑 %s 会话：保存后字段不变" % proto.upper(),
              same and out["auth"] == full[proto].get("auth", "password") and rt["password"] == "",
              {k: (out.get(k), full[proto].get(k)) for k in keys_to_keep if out.get(k) != full[proto].get(k)})
        check("%s：只显示自己这一栏的字段" % proto.upper(),
              dlg.cb_enc.isHidden() == (proto != "ftp") and dlg.cb_echo.isHidden() == (proto != "telnet")
              and dlg.ed_dir.isHidden() == (proto != "tftp")
              and dlg.cb_auth.isHidden() == (proto != "ssh")
              and dlg.chk_pasv.isHidden() == (proto != "ftp")
              and dlg.chk_compress.isHidden() == (proto != "ssh")
              and dlg.cb_sport.isHidden() == (proto != "serial")
              and dlg.cb_baud.isHidden() == (proto != "serial")
              and dlg.ed_host.isHidden() == (proto == "serial"),
              (dlg.cb_enc.isHidden(), dlg.cb_echo.isHidden(), dlg.ed_dir.isHidden()))
        dlg.show()
        pump(40)
        dlg.grab()
        dlg.close()
    dlg = ConnectDialog(None, {"id": None})                  # 全新的：默认还是 SSH / 22 / root
    check("全新对话框默认 SSH、22、root", dlg._proto == "ssh" and dlg.ed_port.text() == "22"
          and dlg.ed_user.text() == "root" and dlg.ed_user.isHidden() is False)
    dlg.set_protocol("telnet")
    check("切到 Telnet：默认端口 23、用户名清空（不自动登录）",
          dlg.ed_port.text() == "23" and dlg.ed_user.text() == "", (dlg.ed_port.text(), dlg.ed_user.text()))
    dlg.set_protocol("ftp")
    check("切到 FTP：21、匿名", dlg.ed_port.text() == "21" and dlg.ed_user.text() == "anonymous",
          (dlg.ed_port.text(), dlg.ed_user.text()))
    dlg.set_protocol("ssh")
    check("切回 SSH：22、root", dlg.ed_port.text() == "22" and dlg.ed_user.text() == "root",
          (dlg.ed_port.text(), dlg.ed_user.text()))
    dlg.set_protocol("ftp")
    dlg.ed_host.setText("files.example.com")
    dlg.ed_user.setText("")
    dlg.ed_password.setText("s3cret")
    dlg.chk_save_pw.setChecked(True)
    out, rt = dlg.result_record()
    check("新建 FTP：用户名留空 = 匿名，密码只进运行时",
          out["protocol"] == "ftp" and out["username"] == "anonymous" and rt["password"] == "s3cret"
          and out["password_enc"] and out["auth"] == "password", out)
    dlg.set_protocol("telnet")
    out, _rt = dlg.result_record()
    check("切到 Telnet：不再带 FTP 的那几项", "ftp_passive" not in out and "ftp_tls" not in out
          and out["telnet_echo"] == "auto" and out["id"] is None, out)
    dlg.set_protocol("ssh")
    dlg.cb_auth.setCurrentIndex(1)
    dlg.ed_key.setText(r"E:\keys\id_rsa")
    dlg.ed_key_pass.setText("pp")
    dlg.chk_save_kp.setChecked(True)
    out, rt = dlg.result_record()
    check("SSH 私钥：记住口令才落盘（加密），运行时口令照给",
          out["auth"] == "key" and out["key_path"] == r"E:\keys\id_rsa" and out["save_key_pass"]
          and out["key_pass_enc"] and rt["key_passphrase"] == "pp" and "password_enc" not in out, out)
    # SSH 的「压缩」选项
    dlg.cb_auth.setCurrentIndex(0)
    dlg.chk_compress.setChecked(True)
    out, _rt = dlg.result_record()
    check("SSH：勾了「压缩」存进会话记录", out["ssh_compress"] is True and "ssh_compress" not in full["tftp"], out)
    dlg.chk_compress.setChecked(False)
    out, _rt = dlg.result_record()
    check("SSH：没勾就是不压缩", out["ssh_compress"] is False, out)
    # 串口会话对话框
    dlg.set_protocol("serial")
    check("切到串口：端口框里变成波特率 115200，下拉框同步",
          dlg.ed_port.text() == "115200" and dlg.cb_baud.currentText() == "115200",
          (dlg.ed_port.text(), dlg.cb_baud.currentText()))
    dlg._accept()
    check("串口没选：确定不了", dlg.result() != ConnectDialog.DialogCode.Accepted)
    dlg.cb_sport.setCurrentText("COM12")
    dlg.cb_baud.setCurrentText("921600")
    dlg.cb_bits.setCurrentText("7")
    dlg.cb_stop.setCurrentText("1.5")
    dlg.cb_par.setCurrentIndex(2)            # 奇校验 Odd
    dlg.cb_flow.setCurrentIndex(2)           # RTS/CTS
    dlg.chk_crlf.setChecked(True)
    dlg.ed_name.setText("开发板")
    dlg._accept()
    out, _rt = dlg.result_record()
    check("串口会话：口名进 host、波特率进 port、帧格式各就各位",
          dlg.result() == ConnectDialog.DialogCode.Accepted
          and out["protocol"] == "serial" and out["host"] == "COM12" and out["port"] == 921600
          and out["name"] == "开发板" and out["username"] == ""
          and out["serial_databits"] == 7 and out["serial_stopbits"] == 1.5
          and out["serial_parity"] == "O" and out["serial_flow"] == "rtscts" and out["serial_crlf"],
          out)
    dlg.set_protocol("ssh")
    check("从串口切回 SSH：端口框换回 22", dlg.ed_port.text() == "22", dlg.ed_port.text())
    p = win._resolve_params({"id": None, "protocol": "serial", "host": "COM12", "port": 921600,
                             "serial_parity": "O", "serial_flow": "rtscts"})
    check("串口记录 → 连接参数：帧格式规范化后交给会话",
          p["serial"] == {"port": "COM12", "baud": 921600, "bytes": 8, "stopbits": 1.0, "parity": "O",
                          "flow": "rtscts", "crlf": False} and p["echo"] == "off", p)
    p = win._resolve_params(dict(recs["ssh"], ssh_compress=True))
    check("SSH 勾了压缩 → 连接参数 compress=True（没勾 / 老记录是 False）",
          p["compress"] is True and win._resolve_params(recs["ssh"])["compress"] is False, p)
    dlg.deleteLater()

    # ================= G. 杂项 =================
    print("== G. 杂项 ==", flush=True)
    s = SessionStore()
    s.upsert({"id": "s1", "name": "a", "host": "h", "save_password": True, "password_enc": "AAA"})
    s.upsert({"id": "s1", "name": "a", "host": "h", "save_password": True})       # 留空 = 不变
    check("存过密码、还勾着记住：编辑后密码还在", s.get("s1").get("password_enc") == "AAA", s.get("s1"))
    s.upsert({"id": "s1", "name": "a", "host": "h", "save_password": False})      # 取消记住
    check("取消「记住密码」：存过的密码被抹掉", not s.get("s1").get("password_enc"), s.get("s1"))
    ics = {p: icons.tab_icon("connected", p).cacheKey() for p in protocols.KEYS}
    check("五种协议各有各的标签图标", len(set(ics.values())) == 5
          and all(icons.tab_icon("connected", p).isNull() is False for p in protocols.KEYS), ics)
    cd = CustomSyntaxDialog(settings, win)
    cd.show()
    pump(120)
    img = cd.preview.grab().toImage()
    hits = {k: 0 for k in ("red", "yellow", "cyan")}

    def near(c, target):
        return abs(c.red() - target.red()) + abs(c.green() - target.green()) + abs(c.blue() - target.blue()) < 40
    tgts = {k: theme.syntax_color(k) for k in hits}
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            for k, t in tgts.items():
                if near(c, t):
                    hits[k] += 1
    check("自定义关键字预览画出了三种颜色（红 / 黄 / 青）", all(n > 30 for n in hits.values()), hits)
    cd.grab()
    cd.close()

    # ================= H. 中键关标签 / 重问密码 / 深色主题 =================
    print("== H. 中键关标签 / 重问密码 / 深色主题 ==", flush=True)
    MID = Qt.MouseButton.MiddleButton
    LEFT = Qt.MouseButton.LeftButton
    win.connect_rec(recs["ftp"])
    pump(200)
    v_ftp = win.active_view()
    win.connect_rec(recs["tftp"])
    pump(200)
    v_tftp = win.active_view()
    check("开了两个标签，当前是后开的那个", tab_count(win) == 2 and v_tftp is win.tabs.widget(1)
          and win.active_view() is v_tftp, tab_count(win))
    tb = win.tabs.tabBar()
    r0 = tb.tabRect(0)
    check("标签栏上量得出标签的位置", r0.width() > 40, (r0.width(), r0.height()))
    mouse(tb, QEvent.Type.MouseButtonPress, r0.center().x(), r0.center().y(), MID)
    mouse(tb, QEvent.Type.MouseButtonRelease, r0.center().x(), r0.center().y(), MID)
    check("中键点一个非当前的标签：关掉它，当前标签不变",
          tab_count(win) == 1 and win.tabs.widget(0) is v_tftp and win.active_view() is v_tftp
          and wait_until(lambda: not v_ftp.session.is_connected), [win.tabs.widget(0)])
    win.connect_rec(recs["ftp"])
    pump(200)
    v_ftp = win.active_view()
    r0, r1 = tb.tabRect(0), tb.tabRect(1)
    mouse(tb, QEvent.Type.MouseButtonPress, r0.center().x(), r0.center().y(), MID)
    mouse(tb, QEvent.Type.MouseButtonRelease, r1.center().x(), r1.center().y(), MID)
    check("中键按在一个标签上、松到另一个上：不算，什么都不关", tab_count(win) == 2, tab_count(win))
    # 标签栏只有标签那么宽：空白处要量到所有标签的右边之外
    free_x = tb.tabRect(1).right() + 60
    check("（下面点的是标签栏的空白处，不在任何标签上）", tb.tabAt(QPoint(free_x, r0.center().y())) == -1,
          (tb.width(), tb.tabRect(0), tb.tabRect(1)))
    mouse(tb, QEvent.Type.MouseButtonPress, free_x, r0.center().y(), MID)
    mouse(tb, QEvent.Type.MouseButtonRelease, free_x, r0.center().y(), MID)
    check("中键点在标签栏的空白处：什么都不关", tab_count(win) == 2, tab_count(win))
    r0 = tb.tabRect(0)
    mouse(tb, QEvent.Type.MouseButtonPress, r0.center().x(), r0.center().y(), LEFT)
    mouse(tb, QEvent.Type.MouseButtonRelease, r0.center().x(), r0.center().y(), LEFT)
    check("左键点标签：照旧是切换过去", win.active_view() is v_tftp and tab_count(win) == 2, tab_count(win))
    r1 = tb.tabRect(1)
    click(tb, r1.center().x(), r1.center().y(), MID)
    check("中键点当前的标签：关掉它，旁边的顶上来",
          tab_count(win) == 1 and win.tabs.widget(0) is v_tftp and win.active_view() is v_tftp,
          [win.tabs.widget(0)])
    close_active(win)
    check("两个标签都关了", tab_count(win) == 0, tab_count(win))

    # 连接还在进行中：工具栏按钮是「取消连接」，点了就回到 closed，不会卡在「正在连接」
    import app.telnet as telnet_mod
    real_connect = telnet_mod.socket.create_connection

    def slow_connect(*a, **k):
        time.sleep(0.8)                          # 让「连接中」停留一会儿，好检查
        return real_connect(*a, **k)

    telnet_mod.socket.create_connection = slow_connect
    try:
        win.connect_rec(recs["telnet"])
        v = win.active_view()
        check("连接中：状态是 connecting（取消动作随时可用）",
              v.state == "connecting", v.state)
        win._toggle_active()
        check("取消连接 → 马上是 closed，状态栏说了「已断开」",
              v.state == "closed" and "已断开" in win.lbl_msg.text(), (v.state, win.lbl_msg.text()))
        win.grab()
        pump(60)
        check("取消后的页面上有「重新连接」按钮（不会一直写着「正在连接」）",
              v.terminal._idle_retry is True and not v.terminal._idle_btn.isEmpty(),
              (v.terminal._idle_title, v.terminal._idle_btn))
        pump(1200)                               # 那次被取消的连接这时才完成：结果必须被丢弃
        check("被取消的那次连接迟到的结果没有把界面改成「已连接」",
              v.state == "closed" and not v.session.is_connected, v.state)
        win.reconnect_view(v)
        check("取消之后重新连接成功", wait_until(lambda: v.state == "connected", 12), (v.state, v.last_error))
        close_active(win)
        win.connect_rec(recs["telnet"])          # 还在连的时候直接关标签
        v = win.active_view()
        n = tab_count(win)
        win._close_view(v)
        pump(1200)
        check("连接中关标签：标签没了，状态栏没有冒出「已断开…想再连」",
              tab_count(win) == n - 1 and "想再连" not in win.lbl_msg.text(), win.lbl_msg.text())
    finally:
        telnet_mod.socket.create_connection = real_connect

    # 上次是认证失败的：重连前重问密码
    import app.mainwindow as mw_mod
    win.connect_rec(dict(recs["ftp"], id="t_bad", name="错密码",
                         password_enc=protect_str("wrong-pw")))
    v = win.active_view()
    check("密码错的会话：登录被拒绝", wait_until(lambda: v.state == "closed" and "拒绝" in (v.last_error or ""), 12),
          (v.state, v.last_error))
    calls = []

    class _FakeInput:
        @staticmethod
        def getText(parent, title, label, echo=None, *a, **k):
            calls.append((title, label))
            return (_FakeInput.answer, True)

    real_input = mw_mod.QInputDialog
    mw_mod.QInputDialog = _FakeInput
    try:
        _FakeInput.answer = "pw123"
        check("重连前弹框重问密码（说明里写了留空 = 沿用上次的）",
              win.reconnect_view(v) is True and len(calls) == 1 and "留空" in calls[0][1]
              and v.session.params["password"] == "pw123", calls)
        check("输入正确密码后重连成功", wait_until(lambda: v.state == "connected", 12), (v.state, v.last_error))
        win.disconnect_active()
        wait_until(lambda: v.state == "closed")
        v.last_error = "FTP 登录被拒绝：530"      # 假装上一次还是认证失败
        _FakeInput.answer = ""
        check("留空 → 沿用上次的密码，照样重连",
              win.reconnect_view(v) is True and v.session.params["password"] == "pw123"
              and wait_until(lambda: v.state == "connected", 12), (v.state, v.last_error))
        win.disconnect_active()
        wait_until(lambda: v.state == "closed")
        v.last_error = "FTP 登录被拒绝：530"
        gen0 = v.session._gen

        def _cancel(parent, title, label, echo=None, *a, **k):
            return ("", False)
        _FakeInput.getText = staticmethod(_cancel)
        check("取消输入 → 不重连", win.reconnect_view(v) is False and v.session._gen == gen0
              and v.state == "closed", (v.session._gen, v.state))
        # 不是认证失败的断开（网络原因 / 手动断开）：不问密码，直接重连
        v.last_error = ""
        check("不是认证失败的：不问密码直接重连", win.reconnect_view(v) is True
              and wait_until(lambda: v.state == "connected", 12), (v.state, v.last_error))
    finally:
        mw_mod.QInputDialog = real_input
    win.disconnect_active()
    close_active(win)

    # 深色主题的颜色（终端纯黑底 + 用户指定的三个颜色）
    from app import syntax
    saved = settings.get("theme")
    settings.set("theme", "dark")
    win._apply_theme()
    check("夜间主题：终端底色是纯黑", theme.TERM_BG() == "#000000", theme.TERM_BG())
    check("夜间主题：IP = #FF4DFF、青 = #54CCEF、绿 = #19ED93、链接 = 青",
          theme.syntax_color("magenta").name() == "#ff4dff" and theme.syntax_color("cyan").name() == "#54ccef"
          and theme.syntax_color("green").name() == "#19ed93" and theme.syntax_color("url").name() == "#54ccef",
          {k: theme.syntax_color(k).name() for k in ("magenta", "cyan", "green", "url")})

    def colors_of(text):
        return {text[s:e]: c for s, e, c, _f in syntax.get("keywords").scan(text)}
    c1 = colors_of("ip 192.168.2.1 port 22")
    check("语法高亮把 IP 地址归到 magenta 槽（也就是 #FF4DFF）", c1.get("192.168.2.1") == "magenta", c1)
    c2 = colors_of("see https://example.com/x now")
    check("链接归到 url 槽", c2.get("https://example.com/x") == "url", c2)
    win.connect_rec(recs["tftp"])
    pump(200)
    v = win.active_view()
    v.terminal.feed(b"\x1b[32mgreen\x1b[0m \x1b[36mcyan\x1b[0m \x1b[35mmagenta\x1b[0m")
    pump(120)
    img = v.terminal.grab().toImage()
    bg = img.pixelColor(2, 2)

    def near_count(hexcolor, tol=40):
        """离指定颜色足够近的像素数（字的笔画是实色，边缘才和底色混合）。"""
        t = QColor(hexcolor)
        n = 0
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                if abs(c.red() - t.red()) + abs(c.green() - t.green()) + abs(c.blue() - t.blue()) < tol:
                    n += 1
        return n
    counts = {h: near_count(h) for h in ("#19ed93", "#54ccef", "#ff4dff")}
    check("真画出来的终端：底色像素是 #000000", bg.name().lower() == "#000000", bg.name())
    check("真画出来的 ANSI 绿 / 青 / 品红 = 指定的三个颜色", all(n > 20 for n in counts.values()), counts)
    win.disconnect_active()
    win.grab()                                   # 断开提示条 + 按钮（深色）
    for w in win._views():
        win._close_view(w)
    pump(80)
    win.grab()                                   # 只剩欢迎页（深色）
    settings.set("theme", "light")
    win._apply_theme()
    check("浅色主题：终端底色不是黑（界面部分没动）",
          theme.TERM_BG() != "#000000", theme.TERM_BG())
    check("浅色主题的语法高亮颜色 = 夜间那一套（IP #FF4DFF、青 #54CCEF、绿 #19ED93）",
          theme.syntax_color("magenta").name() == "#ff4dff"
          and theme.syntax_color("cyan").name() == "#54ccef"
          and theme.syntax_color("green").name() == "#19ed93"
          and theme.syntax_color("yellow").name() == "#f7c331",
          {k: theme.syntax_color(k).name() for k in ("magenta", "cyan", "green", "yellow")})
    check("浅色主题的悬浮提示是白底、提示条（画在白底终端上）仍是深色胶囊",
          theme.U("tip_bg").lower() == "#ffffff" and theme.U("pill_bg").lower() != "#ffffff",
          (theme.U("tip_bg"), theme.U("pill_bg")))
    settings.set("theme", saved)
    win._apply_theme()

    # ================= I. 断开后按 Q 关标签 / 串口标签（pyserial 自环） =================
    print("== I. 按 Q 关标签 / 串口标签 ==", flush=True)
    win.connect_rec(recs["telnet"])
    v = win.active_view()
    check("Telnet 连上", wait_until(lambda: v.state == "connected", 12), (v.state, v.last_error))
    win.disconnect_active()
    wait_until(lambda: v.state == "closed")
    n = tab_count(win)
    names = menu_names(v)
    check("断开后的右键菜单：第一组是 重新连接 / 退出", {"close", "reconnect"} <= names, names)
    QCoreApplication.sendEvent(v.terminal, QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Q, Qt.KeyboardModifier.NoModifier, "q"))
    pump(80)
    check("断开后在终端里按 Q → 关掉这个标签",
          tab_count(win) == n - 1 and wait_until(lambda: not v.session._alive), tab_count(win))
    win.connect_rec({"id": None, "protocol": "serial", "name": "自环", "host": "loop://",
                     "port": 115200})
    v = win.active_view()
    check("串口标签页：右边是终端、没有左边栏、不显示资源监控",
          v.protocol == "serial" and v.sftp is None and v.terminal._readonly is False
          and win.stats.isVisible() is False, (v.protocol, win.stats.isVisible()))
    check("串口连上（pyserial 自环）", wait_until(lambda: v.state == "connected", 12),
          (v.state, v.last_error))
    check("串口标签的图标画得出来", win.tabs.tabIcon(win.tabs.currentIndex()).isNull() is False)
    keys(v.terminal, "abc\r")
    check("串口标签里敲的字，经自环回到终端上显示出来",
          wait_until(lambda: console_text(v).rstrip().endswith("abc")), repr(console_text(v)[-60:]))
    win.grab()
    win.disconnect_active()
    wait_until(lambda: v.state == "closed")
    QCoreApplication.sendEvent(v.terminal, QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_R, Qt.KeyboardModifier.NoModifier, "r"))
    check("串口断开后按 R → 重新打开串口",
          wait_until(lambda: v.state == "connected", 12), (v.state, v.last_error))
    win.disconnect_active()
    close_active(win)
    win.connect_rec({"id": None, "protocol": "serial", "name": "没有的口", "host": "COM250",
                     "port": 115200})
    v = win.active_view()
    check("打不开的串口：报清楚是哪个口、为什么",
          wait_until(lambda: v.state == "closed" and v.last_error, 15)
          and "COM250" in v.last_error and "没有这个串口" in v.last_error, v.last_error)
    close_active(win)

    # ================= J. 传输队列：完成时间 + 点标题排序 =================
    print("== J. 传输队列 ==", flush=True)
    from app.transfer import TransferManager, TransferPanel, _COLS      # noqa: E402
    tq = os.path.join(TMP, "tq")
    os.makedirs(tq)
    for n, size in (("b.txt", 100), ("fail-x.bin", 300), ("slow-one.bin", 5000)):
        with open(os.path.join(tq, n), "wb") as f:
            f.write(b"\0" * size)

    class _FakeSftp:
        needs_dirs = False

        def put(self, local, remote, callback=None):
            self._run(remote, os.path.getsize(local), callback)

        def get(self, remote, local, callback=None):
            self._run(remote, 1000 if "a10" in remote else 9, callback)

        @staticmethod
        def _run(remote, size, callback):
            if remote.startswith("fail"):
                raise OSError("connection reset by peer")
            if remote.startswith("slow"):
                for _ in range(200):            # 约 10 秒：测试期间一直是「传输中」，最后取消掉
                    time.sleep(0.05)
                    callback(size // 200, size)
                return
            callback(size, size)

        def close(self):
            pass

    class _FakeSession:
        protocol = "ssh"

        def open_sftp(self):
            return _FakeSftp()

    panel = TransferPanel()
    panel.resize(900, 300)
    panel.show()
    mgr = TransferManager(_FakeSession())
    panel.bind(mgr)
    dl = lambda n: os.path.join(tq, "dl", n)     # noqa: E731
    jobs = [mgr.enqueue("up", os.path.join(tq, "b.txt"), "b.txt"),
            mgr.enqueue("down", dl("a10.bin"), "a10.bin"),
            mgr.enqueue("down", dl("a2.bin"), "a2.bin"),
            mgr.enqueue("up", os.path.join(tq, "fail-x.bin"), "fail-x.bin"),
            mgr.enqueue("up", os.path.join(tq, "slow-one.bin"), "slow-one.bin"),
            mgr.enqueue("down", dl("queued.txt"), "queued.txt")]
    check("四个已结束 + 一个传输中 + 一个排队",
          wait_until(lambda: all(j.finished for j in jobs[:4]) and jobs[4].status == "传输中"
                     and jobs[5].status == "排队中", 8), [j.status for j in jobs])
    panel._refresh()                                  # 面板自己 300ms 才刷一次，这里立刻刷
    # 取某一列的全部单元格；空格子给 None（修复前只有 6 列，这样会报一条条 FAIL 而不是一上来就崩）
    col = lambda c: [(panel.model.item(r, c).text() if panel.model.item(r, c) else None)   # noqa: E731
                     for r in range(panel.model.rowCount())]
    hh = panel.view.horizontalHeader()
    ENQ = ["b.txt", "a10.bin", "a2.bin", "fail-x.bin", "slow-one.bin", "queued.txt"]
    T_ASC = ["b.txt", "a10.bin", "a2.bin", "fail-x.bin", "slow-one.bin", "queued.txt"]
    T_DESC = ["fail-x.bin", "a2.bin", "a10.bin", "b.txt", "slow-one.bin", "queued.txt"]
    check("列：文件 / 方向 / 大小 / 进度 / 速度 / 状态 / 完成时间",
          [panel.model.headerData(c, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole)
           for c in range(panel.model.columnCount())]
          == ["文件", "方向", "大小", "进度", "速度", "状态", "完成时间"],
          [_COLS, panel.model.columnCount()])
    check("缺省按入队先后，没有排序指示", col(0) == ENQ and not hh.isSortIndicatorShown(), col(0))
    tcol = col(6)
    check("已结束的任务有完成时间（月-日 时:分:秒），没结束的没有",
          all(t is not None and re.match(r"^\d\d-\d\d \d\d:\d\d:\d\d$", t) for t in tcol[:4])
          and tcol[4:] == ["", ""], tcol)
    check("完成时间和任务自己的结束时刻对得上",
          bool(tcol[0]) and tcol[0] == time.strftime("%m-%d %H:%M:%S", time.localtime(jobs[0].end_time)),
          (tcol[0], jobs[0].end_time))

    def click_header(c):
        x = hh.sectionViewportPosition(c) + hh.sectionSize(c) // 2
        click(hh.viewport(), x, max(2, hh.height() // 2))
        pump(40)

    click_header(0)
    check("点「文件」：自然序升序（a2 排在 a10 前面）+ 升序指示",
          col(0) == ["a2.bin", "a10.bin", "b.txt", "fail-x.bin", "queued.txt", "slow-one.bin"]
          and hh.isSortIndicatorShown() and hh.sortIndicatorSection() == 0
          and hh.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder, col(0))
    click_header(0)
    check("再点「文件」：降序", col(0) == ["slow-one.bin", "queued.txt", "fail-x.bin", "b.txt",
                                          "a10.bin", "a2.bin"]
          and hh.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder, col(0))
    click_header(0)
    check("第三下点「文件」：回到入队先后，指示消失", col(0) == ENQ and not hh.isSortIndicatorShown(), col(0))
    click_header(6)
    check("点「完成时间」：早完成的在前，没结束的排在最后", col(0) == T_ASC, col(0))
    click_header(6)
    check("再点「完成时间」：晚完成的在前，没结束的仍然排在最后", col(0) == T_DESC, col(0))
    click_header(2)
    check("点「大小」：按字节数排（不是按文字排）",
          col(0) == ["fail-x.bin", "queued.txt", "a2.bin", "b.txt", "a10.bin", "slow-one.bin"], col(0))
    click_header(5)
    check("点「状态」：排队 / 传输中 → 失败 → 已取消 → 完成",
          col(0) == ["queued.txt", "slow-one.bin", "fail-x.bin", "b.txt", "a10.bin", "a2.bin"], col(0))
    click_header(1)
    check("点「方向」：上传在前、下载在后",
          col(0) == ["b.txt", "fail-x.bin", "slow-one.bin", "a10.bin", "a2.bin", "queued.txt"], col(0))

    def rows_ok():
        """每一行的七格说的是同一个任务，_row_map 也指着这个任务。"""
        by_name = {j.name: j for j in mgr.jobs}
        for r in range(panel.model.rowCount()):
            j = by_name.get(col(0)[r])
            if (j is None or col(5)[r] != j.status or bool(col(6)[r]) != (j.end_time is not None)
                    or panel.model.item(r, 0).data(Qt.ItemDataRole.UserRole) != j.id
                    or panel._row_map.get(j.id) != r):
                return False
        return True

    check("排序之后每一行仍然是同一个任务的七格（右键菜单按行找任务才找得对）", rows_ok(), [col(0), col(5)])
    a2 = next(j for j in mgr.jobs if j.name == "a2.bin")
    panel._remove(a2)
    check("排序状态下「从列表移除」：少一行，其余任务的行都对得上",
          panel.model.rowCount() == 5 and "a2.bin" not in col(0) and rows_ok(), [col(0), col(5)])

    # 下面两项必须在 slow-one 还在传的时候做（它要传 10 秒）；新入队那项放在队列空了以后
    click_header(5)                      # 状态升序
    check("此时 slow-one 还在传输中、queued.txt 还在排队",
          jobs[4].status == "传输中" and jobs[5].status == "排队中", [j.status for j in jobs])
    mgr.cancel(jobs[5])
    panel._refresh()
    q = col(0).index("queued.txt")
    check("排队中被取消的任务：状态已取消、有完成时间", col(5)[q] == "已取消" and bool(col(6)[q]),
          (col(5)[q], col(6)[q]))
    from PySide6.QtCore import QItemSelectionModel       # noqa: E402
    sm = panel.view.selectionModel()
    r = col(0).index("slow-one.bin")
    sm.select(panel.model.index(r, 0), QItemSelectionModel.SelectionFlag.Select
              | QItemSelectionModel.SelectionFlag.Rows)
    pump(30)
    mgr.cancel(jobs[4])
    panel._refresh()
    pump(30)
    check("行随状态挪动时，选中的还是原来那个任务",
          [col(0)[i.row()] for i in sm.selectedRows()] == ["slow-one.bin"]
          and col(0) == ["fail-x.bin", "slow-one.bin", "queued.txt", "b.txt", "a10.bin"],
          (col(0), [i.row() for i in sm.selectedRows()]))
    check("传输中被取消的任务也有完成时间",
          jobs[4].end_time is not None and bool(col(6)[col(0).index("slow-one.bin")]), col(6))
    wait_until(lambda: not mgr._worker.is_alive() or mgr._queue == [], 5)   # 慢任务停了，队列空了
    click_header(0)                      # 文件名升序
    j7 = mgr.enqueue("down", dl("a1.bin"), "a1.bin")
    check("新入队的小任务马上传完", wait_until(lambda: j7.finished, 5), j7.status)
    panel._refresh()
    check("排序状态下新入队的任务出现在它该在的位置（不是简单追加到末尾）",
          col(0)[:2] == ["a1.bin", "a10.bin"], col(0))
    check("转了一圈之后每一行仍然对得上", rows_ok(), [col(0), col(5)])
    click_header(5)                      # 状态升序
    click_header(5)                      # 状态降序
    click_header(5)                      # 回到入队先后
    check("回到入队先后，行依然正确",
          col(0) == [n for n in ENQ if n != "a2.bin"] + ["a1.bin"] and rows_ok()
          and not hh.isSortIndicatorShown(), col(0))
    mgr.close()
    wait_until(lambda: not mgr._worker.is_alive(), 8)
    panel.close()

    # ================= K. 标签页重命名（右键菜单 / 双击） =================
    print("== K. 标签页重命名 ==", flush=True)
    from PySide6.QtTest import QTest                          # noqa: E402
    from PySide6.QtGui import QFocusEvent                     # noqa: E402
    from PySide6.QtWidgets import QLineEdit                   # noqa: E402
    win.connect_rec(recs["telnet"])
    v1 = win.active_view()
    win.connect_rec(recs["telnet"])
    v2 = win.active_view()
    default = v2.display_name()
    tb = win.tabs.tabBar()
    idx, i1 = win.tabs.indexOf(v2), win.tabs.indexOf(v1)
    L = Qt.MouseButton.LeftButton

    def editor():
        e = win._tab_editor
        return e[0] if e else None

    def enter(e):
        QTest.keyClick(e, Qt.Key.Key_Return)
        pump(40)

    items = win._tab_menu_items(v2)
    check("标签右键菜单：「重命名标签页」；没改过名时没有「恢复默认名称」",
          [t for t, _f in items] == ["重命名标签页"], items)
    check("标签栏右键走自己的菜单（不是默认菜单）",
          tb.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu)
    win._tab_menu(QPoint(-5, -5))                    # 点在标签栏空白处：不该弹任何东西
    win.rename_tab(idx)
    ed = editor()
    check("开始重命名：标签上盖着输入框，预填当前名字并全选",
          isinstance(ed, QLineEdit) and ed.parentWidget() is tb and ed.text() == default
          and ed.hasSelectedText() and tb.tabRect(idx).contains(ed.geometry()),
          (type(ed).__name__, getattr(ed, "text", lambda: None)(), tb.tabRect(idx),
           getattr(ed, "geometry", lambda: None)()))
    win.rename_tab(idx)
    check("已经在改名时不会再开第二个输入框", editor() is ed)
    ed.setText("生产交换机")
    enter(ed)
    check("回车确认 → 标签名变了，提示跟着变，输入框收起",
          win.tabs.tabText(idx) == "生产交换机" and "生产交换机" in win.tabs.tabToolTip(idx)
          and editor() is None and v2.custom_name == "生产交换机" and v2.display_name() == "生产交换机",
          (win.tabs.tabText(idx), win.tabs.tabToolTip(idx)))
    check("别的标签不受影响", win.tabs.tabText(i1) == default, win.tabs.tabText(i1))
    win.activateWindow()
    pump(30)
    if win.isActiveWindow():
        check("确认后焦点回到终端", v2.terminal.hasFocus())
    else:
        # 离屏平台下窗口成不了活动窗口，setFocus 不产生真的焦点转移：焦点归属只在真窗口里成立
        check("（离屏下窗口不是活动窗口，焦点归属无法在这里验）", True)
    check("改名不写回会话记录（只是这个标签页的名字）",
          (store.get("t_tel") or {}).get("name") == "交换机", store.get("t_tel"))
    win.rename_tab(idx)
    editor().setText("不该生效")
    QTest.keyClick(editor(), Qt.Key.Key_Escape)
    pump(40)
    check("Esc 取消：名字不变、输入框收起",
          win.tabs.tabText(idx) == "生产交换机" and editor() is None, win.tabs.tabText(idx))
    win.rename_tab(idx)
    editor().setText("失焦确认")
    # 点别处 = 输入框失焦（离屏下用失焦事件模拟）
    QCoreApplication.sendEvent(editor(), QFocusEvent(QEvent.Type.FocusOut))
    pump(40)
    check("点别处（输入框失焦）也算确认", win.tabs.tabText(idx) == "失焦确认" and editor() is None,
          (win.tabs.tabText(idx), editor()))
    win._refresh_tab(v2)
    win.on_session_state(v2, "connecting")
    win.on_session_state(v2, "connected")
    check("状态刷新、重新连接都不覆盖手动改过的名字", win.tabs.tabText(idx) == "失焦确认",
          win.tabs.tabText(idx))
    c = tb.tabRect(idx).center()
    mouse(tb, QEvent.Type.MouseButtonDblClick, c.x(), c.y(), L)
    pump(40)
    check("双击标签 → 进入重命名，预填现在的名字",
          editor() is not None and editor().text() == "失焦确认", editor())
    editor().setText("")
    enter(editor())
    check("清空后回车 → 恢复默认名字",
          win.tabs.tabText(idx) == default and v2.custom_name is None and editor() is None,
          (win.tabs.tabText(idx), v2.custom_name))
    win.rename_tab(idx)
    editor().setText("再改一次")
    enter(editor())
    items = win._tab_menu_items(v2)
    check("改过名后右键菜单多出「恢复默认名称」",
          [t for t, _f in items] == ["重命名标签页", "恢复默认名称"], items)
    dict(items)["恢复默认名称"]()
    check("恢复默认名称", win.tabs.tabText(idx) == default and v2.custom_name is None,
          (win.tabs.tabText(idx), v2.custom_name))
    win.rename_tab(idx)
    win._close_tab(idx)
    pump(60)
    check("正在改名时关掉标签：改名作废，不出错",
          win._tab_editor is None and win.tabs.indexOf(v2) == -1, win._tab_editor)
    win._close_view(v1)
    check("两个标签都关了，回到欢迎页", win.tabs.count() == 0 and win.stack.currentIndex() == 0,
          (win.tabs.count(), win.stack.currentIndex()))

    # ================= L. 2026-12-22 三条：浅色进度填充 / 工具栏顺序 / 关于日期 =================
    print("== L. 浅色进度填充 / 工具栏顺序 / 关于日期 ==", flush=True)
    from PySide6.QtWidgets import QWidgetAction, QTableView, QHeaderView       # noqa: E402
    from PySide6.QtGui import QStandardItem, QStandardItemModel              # noqa: E402
    from app.transfer import _ProgressDelegate
    import app.mainwindow as mw

    # ---- 1. 进度填充色：浅色比 accent 浅一档，深色不变 ----
    was_mode = theme.get_mode()
    theme.set_mode("light")
    check("浅色：进度填充 prog_fill 比 accent 浅（不再整格实心深蓝）",
          theme.U("prog_fill") != theme.U("accent")
          and QColor(theme.U("prog_fill")).lightness() > QColor(theme.U("accent")).lightness(),
          (theme.U("prog_fill"), theme.U("accent")))
    theme.set_mode("dark")
    check("深色：prog_fill = accent，观感不变",
          theme.U("prog_fill") == theme.U("accent"), (theme.U("prog_fill"), theme.U("accent")))
    theme.set_mode("light")
    tv = QTableView()
    m2 = QStandardItemModel(0, 1)
    it = QStandardItem()
    m2.appendRow([it])
    it.setData(1.0, Qt.ItemDataRole.UserRole)
    tv.setModel(m2)
    tv.setItemDelegateForColumn(0, _ProgressDelegate(tv))
    tv.verticalHeader().setVisible(False)
    tv.verticalHeader().setDefaultSectionSize(24)
    tv.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    tv.resize(200, 60)
    tv.show()
    pump(30)
    cell = tv.visualRect(m2.index(0, 0))
    # visualRect 给的是 viewport 坐标，必须抓 viewport（抓 tv 会把表头也带上，
    # 取样点就落到表头底色上了——2026-12-22 实测踩坑）
    probe = lambda img: QColor(img.pixel(cell.left() + 8, cell.center().y()))   # noqa: E731
    p1 = probe(tv.viewport().grab().toImage())
    check("浅色渲染：进度格填充像素 = prog_fill（不是 accent）",
          p1 == QColor(theme.U("prog_fill")), (p1.name(), theme.U("prog_fill")))
    theme.set_mode("dark")
    p2 = probe(tv.viewport().grab().toImage())
    check("深色渲染：填充像素 = accent（prog_fill=accent）",
          p2 == QColor(theme.U("accent")), (p2.name(), theme.U("accent")))
    tv.close()
    theme.set_mode(was_mode)

    # ---- 2. 工具栏顺序：新建会话、会话栏、本地终端 ----
    items = []
    for a in win.tb.actions():
        if a.isSeparator():
            continue
        w = a.defaultWidget() if isinstance(a, QWidgetAction) else None
        # 弹簧（expanding spacer）是裸 QWidget，没有 .text()，要 getattr 兜底
        t = (getattr(w, "text", lambda: "")() if w is not None else a.text()) or ""
        if t:
            items.append(t)
    check("工具栏前三：新建会话、会话栏、本地终端",
          items[:3] == ["新建会话", "会话栏", "本地终端"], items)
    check("工具栏整体顺序（后面各项不变）",
          items == ["新建会话", "会话栏", "本地终端", "传输队列", "记录日志", "A-", "A+", "设置", "关于"],
          items)

    # ---- 3. 关于里的最新版修改日期 ----
    txt = mw._about_text()
    check("关于里有一行「最新版本修改日期」",
          ("最新版本修改日期：" + mw.APP_BUILD_DATE) in txt, txt[:120])
    check("日期格式是 yyyy.mm.dd",
          re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", mw.APP_BUILD_DATE) is not None, mw.APP_BUILD_DATE)

    win.grab()
    check("整个过程 Qt 槽函数 / paintEvent 没有抛异常", QT_ERRORS == [], QT_ERRORS[:3])
    win.grab()
    win.close()
    pump(100)
    stop()

    bad = RESULTS.count(False)
    print("%s（%d 项，失败 %d）" % ("ALL PASS" if not bad else "FAILED", len(RESULTS), bad))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
