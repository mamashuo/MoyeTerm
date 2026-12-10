# -*- coding: utf-8 -*-
"""会话基类 + 按协议建会话。

界面上所有协议的会话都长一个样（信号、is_connected、close、日志），区别在能力：
  SSH     终端 + SFTP 浏览 + 远端资源监控   （ssh_session.SshSession，老接口一样）
  Telnet  只有终端
  串口    只有终端（serial_session.SerialSession）
  FTP     只有文件浏览（browse_sftp/open_sftp 返回 FTP 适配器）+ 日志台
  TFTP    只有按文件名的上传下载 + 日志台
"""
import os
import threading

from PySide6.QtCore import QObject, Signal

from . import protocols


def safe_emit(signal, *args):
    """在工作线程里发信号。

    程序退出时会话对象可能已经先一步被回收，emit 会抛
    RuntimeError: Signal source has been deleted——那时已经没人听了，忽略即可。"""
    try:
        signal.emit(*args)
    except RuntimeError:
        pass


class BaseSession(QObject):
    """非 SSH 协议的会话基类。字段和方法名与 SshSession 保持一致，界面不用分叉。"""
    sig_state = Signal(str)          # 'connecting' / 'connected' / 'closed'
    sig_error = Signal(str)
    sig_data = Signal(bytes)         # 给终端的字节流（Telnet）
    sig_stats = Signal(dict)         # 资源监控（仅 SSH 会发）
    sig_log = Signal(str)            # 给日志台的文字行（FTP / TFTP）

    protocol = "ssh"
    has_stats = False

    def __init__(self, params: dict):
        super().__init__()
        self.params = dict(params)
        self.closed_by_user = False
        self._alive = False
        self._lock = threading.Lock()
        self._log_fh = None
        self.rx_total = 0
        self.last_resize_err = ""
        # 连接代数：每 start() 一次加一。连着的那次被关掉或者重连之后，旧一代的连接线程
        # 可能还在跑（卡在 TCP 超时里），它迟到的 connected / 错误 / closed 一概不理
        self._gen = 0

    # ---------- 生命周期 ----------
    def start(self, cols: int, rows: int):
        raise NotImplementedError

    def reconnect(self, cols: int, rows: int):
        """断开后手动重连：同一个会话对象再走一遍连接流程。

        界面上的信号、日志开关、文件面板都还连着这个对象，不用重新建标签页。"""
        self.closed_by_user = False
        self.start(cols, rows)

    def _emit_state(self, st):
        self.sig_state.emit(st)

    def close(self):
        self.closed_by_user = True
        self._alive = False

    @property
    def is_connected(self):
        return self._alive

    def write(self, data: bytes):
        pass

    def resize(self, cols: int, rows: int):
        pass

    # ---------- 日志 ----------
    def start_log(self, path: str):
        self.stop_log()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._log_fh = open(path, "ab")

    def stop_log(self):
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except Exception:
                pass
            self._log_fh = None

    def log_line(self, text: str):
        """往日志台输出一行；开着「记录日志」时同时写进文件。"""
        self.sig_log.emit(text)
        fh = self._log_fh
        if fh is not None:
            try:
                fh.write((text.rstrip("\r\n") + "\n").encode("utf-8"))
                fh.flush()
            except Exception:
                pass

    # ---------- 文件（默认不支持） ----------
    def browse_sftp(self):
        raise OSError("%s 不支持文件浏览" % protocols.INFO[self.protocol]["title"])

    def open_sftp(self):
        raise OSError("%s 不支持文件传输" % protocols.INFO[self.protocol]["title"])


def create_session(params: dict):
    p = protocols.of(params)
    if p == "local":
        from .local_session import LocalSession
        return LocalSession(params)
    if p == "ssh":
        from .ssh_session import SshSession
        return SshSession(params)
    if p == "telnet":
        from .telnet import TelnetSession
        return TelnetSession(params)
    if p == "serial":
        from .serial_session import SerialSession
        return SerialSession(params)
    if p == "ftp":
        from .ftp_fs import FtpSession
        return FtpSession(params)
    from .tftp import TftpSession
    return TftpSession(params)
