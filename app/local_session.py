# -*- coding: utf-8 -*-
"""本地终端的会话：在伪终端（ConPTY）里跑本机的 shell。

界面只认 BaseSession 那一套（信号、is_connected、close、日志、browse_sftp / open_sftp），
所以本地终端和 SSH 标签页长得一样：左边文件面板（本机文件）、右边终端，能记录日志、
能拖文件、能排传输队列。
"""
import os
import threading

from .conpty import ConPty
from . import local_shells
from .local_fs import LocalFs
from .sessions import BaseSession, safe_emit


class LocalSession(BaseSession):
    protocol = "local"
    has_stats = False

    def __init__(self, params: dict):
        super().__init__(params)
        # 参数里记的是 shell 的 id；那个 shell 已经不在了就退回默认的
        shells = local_shells.detect_shells()
        self.shell = local_shells.shell_by_id(shells, params.get("shell")) \
            or local_shells.pick(shells, None)
        self._pty = None
        self._log_lock = threading.Lock()

    # ---------- 生命周期 ----------
    def start(self, cols: int, rows: int):
        self._gen += 1
        gen = self._gen
        self.closed_by_user = False
        self._alive = False
        if self._pty is not None:              # 上一个还没收干净：先收掉
            old, self._pty = self._pty, None
            old.close()
        if self.shell is None:
            self.sig_error.emit("没有找到可以打开的 shell（PowerShell / CMD）")
            self._emit_state("closed")
            return
        try:
            argv, extra = local_shells.launch(self.shell, self.params.get("cwd"))
            env = dict(os.environ)
            env.update(extra)
            pty = ConPty(argv, max(cols, 20), max(rows, 5), cwd=os.path.expanduser("~"),
                         env=env, on_output=lambda d: self._on_output(gen, d),
                         on_exit=lambda: self._on_exit(gen))
        except OSError as e:
            self.sig_error.emit("启动本地终端失败：%s" % e)
            self._emit_state("closed")
            return
        self._pty = pty
        self._alive = True
        self._emit_state("connected")          # 进程已经起来了，接下来就是等提示符

    def _on_output(self, gen, data):
        if gen != self._gen:                   # 已经重开过：这是上一个 shell 迟到的输出
            return
        self.rx_total += len(data)
        self._log_write(data)
        safe_emit(self.sig_data, data)         # 输出线程：终端自己排队重画

    def _on_exit(self, gen):
        if gen != self._gen:
            return
        self._alive = False
        self._pty = None
        self.stop_log()
        safe_emit(self.sig_state, "closed")    # 用户敲了 exit，或者进程被结束了

    def close(self):
        """手动断开：收掉伪终端（先关输入端让 shell 自己退出，等不到再结束它）。
        收摊可能要等 shell 一两秒，放后台线程里做，界面不等。"""
        self.closed_by_user = True
        self._alive = False
        self._gen += 1                         # 它之后的退出回调不再理
        pty, self._pty = self._pty, None
        self.stop_log()
        self._emit_state("closed")
        if pty is not None:
            threading.Thread(target=pty.close, daemon=True, name="conpty-stop").start()

    @property
    def is_connected(self):
        return self._alive and self._pty is not None and self._pty.alive()

    # ---------- 输入 / 尺寸 ----------
    def write(self, data: bytes):
        if self._pty is not None:
            self._pty.write(data)

    def resize(self, cols: int, rows: int):
        if self._pty is not None and self._alive:
            self._pty.resize(max(1, cols), max(1, rows))

    # ---------- 日志（原样的字节流，和 SSH 一样） ----------
    def _log_write(self, data):
        fh = self._log_fh
        if fh is None:
            return
        try:
            with self._log_lock:
                fh.write(data)
                fh.flush()
        except Exception:
            pass

    # ---------- 文件 ----------
    def browse_sftp(self):
        if not self.is_connected:
            raise OSError("本地终端已经退出")
        return LocalFs()

    def open_sftp(self):
        return self.browse_sftp()
