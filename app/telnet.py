# -*- coding: utf-8 -*-
"""极简 Telnet 客户端：TCP + IAC 协商，把远端字节流原样交给终端（pyte）。

协商：ECHO / SGA / BINARY、终端类型（xterm-256color）、窗口大小（NAWS）、
终端速率、环境变量询问；其余选项一律拒绝，避免来回拉扯。
可选的自动登录：远端出现 login: / password: 提示时把保存的账号填进去。"""
import re
import socket
import threading
import time

from PySide6.QtCore import Signal

from .sessions import BaseSession, safe_emit

IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
BINARY, ECHO, SGA, TTYPE, NAWS, TSPEED, NEWENVIRON = 0, 1, 3, 24, 31, 32, 36
TERM_TYPE = "XTERM-256COLOR"            # RFC 1091：终端类型用大写发
_WANT_FROM_SERVER = (ECHO, SGA, BINARY, TTYPE, NAWS, TSPEED, NEWENVIRON)   # 对方要开，我们同意
_WE_CAN_DO = (TTYPE, NAWS, BINARY)      # 对方要我们开，我们做得到

_DATA, _IAC, _OPT, _SUB, _SUB_IAC = range(5)


def _fmt_exc(e):
    msg = str(e) or e.__class__.__name__
    return msg[:400]


class TelnetProtocol:
    """字节流 -> 纯数据 + 协商应答。send() 由会话提供（带锁的 socket 发送）。
    feed() 在读线程里调用。"""

    def __init__(self, send):
        self._send = send
        self._state = _DATA
        self._cmd = None
        self._sub = bytearray()
        self.we_do = {}          # 选项 -> 我们有没有要求对方开（DO）
        self.we_will = {}        # 选项 -> 我们有没有答应对方开（WILL）
        self.size = (80, 24)

    def feed(self, data: bytes) -> bytes:
        if IAC not in data and self._state == _DATA:
            return data          # 快速路径：绝大多数包里没有 IAC
        out = bytearray()
        for b in data:
            st = self._state
            if st == _DATA:
                if b == IAC:
                    self._state = _IAC
                else:
                    out.append(b)
            elif st == _IAC:
                if b == IAC:                     # IAC IAC = 数据里的 0xFF
                    out.append(IAC)
                    self._state = _DATA
                elif b in (WILL, WONT, DO, DONT):
                    self._cmd = b
                    self._state = _OPT
                elif b == SB:
                    self._sub = bytearray()
                    self._state = _SUB
                else:                            # NOP / AYT / IP / SE …：不理会
                    self._state = _DATA
            elif st == _OPT:
                self._negotiate(self._cmd, b)
                self._cmd = None
                self._state = _DATA
            elif st == _SUB:
                if b == IAC:
                    self._state = _SUB_IAC
                else:
                    self._sub.append(b)
            else:                                # _SUB_IAC
                if b == IAC:
                    self._sub.append(IAC)
                    self._state = _SUB
                elif b == SE:
                    self._subnegotiate(bytes(self._sub))
                    self._state = _DATA
                else:                            # 不合规的流：丢弃这个字节继续收
                    self._state = _SUB
        return bytes(out)

    def _negotiate(self, cmd, opt):
        if cmd == WILL:
            if opt in _WANT_FROM_SERVER:
                if self.we_do.get(opt) is not True:
                    self.we_do[opt] = True
                    self._send(bytes([IAC, DO, opt]))
            elif self.we_do.get(opt) is not False:
                self.we_do[opt] = False
                self._send(bytes([IAC, DONT, opt]))
        elif cmd == DO:
            if opt in _WE_CAN_DO:
                if self.we_will.get(opt) is not True:
                    self.we_will[opt] = True
                    self._send(bytes([IAC, WILL, opt]))
                    if opt == NAWS:
                        self.send_naws(*self.size)
            elif self.we_will.get(opt) is not False:
                self.we_will[opt] = False
                self._send(bytes([IAC, WONT, opt]))
        elif cmd == WONT:
            if self.we_do.get(opt) is not False:
                self.we_do[opt] = False
                self._send(bytes([IAC, DONT, opt]))
        elif cmd == DONT:
            if self.we_will.get(opt) is not False:
                self.we_will[opt] = False
                self._send(bytes([IAC, WONT, opt]))

    @staticmethod
    def _naws(v):
        hi, lo = (v >> 8) & 0xFF, v & 0xFF
        out = bytearray([hi])
        if hi == IAC:
            out.append(IAC)
        out.append(lo)
        if lo == IAC:
            out.append(IAC)
        return bytes(out)

    def send_naws(self, cols, rows):
        self.size = (int(cols), int(rows))
        if self.we_will.get(NAWS) is True:
            self._send(b"".join([bytes([IAC, SB, NAWS]), self._naws(cols),
                                 self._naws(rows), bytes([IAC, SE])]))

    def _subnegotiate(self, payload):
        if not payload:
            return
        opt, kind = payload[0], payload[1] if len(payload) > 1 else None
        body = None
        if opt == TTYPE and kind == 1:                   # SEND -> IS
            body = b"".join([bytes([TTYPE, 0]), TERM_TYPE.encode("ascii")])
        elif opt == TSPEED and kind == 1:
            body = bytes([TSPEED, 0]) + b"38400,38400"
        elif opt == NEWENVIRON and kind == 1:            # 空的环境变量表
            body = bytes([NEWENVIRON, 0])
        if body is not None:
            self._send(b"".join([bytes([IAC, SB]), body, bytes([IAC, SE])]))


class TelnetSession(BaseSession):
    protocol = "telnet"
    sig_local_echo = Signal(bool)    # 本地回显开关变了（终端照着画）

    def __init__(self, params: dict):
        super().__init__(params)
        self.sock = None
        self.proto = None
        self._tail = ""
        self._sent_user = False
        self._sent_pw = 0
        self._t0 = time.time()
        self._echo_on = None
        self._connecting = False     # 有一次连接尝试还在进行（握手没完成）

    def start(self, cols: int, rows: int):
        self._gen += 1
        self._connecting = True
        threading.Thread(target=self._connect_worker, args=(cols, rows, self._gen),
                         daemon=True).start()

    def _connect_worker(self, cols, rows, gen):
        p = self.params
        sock = None
        try:
            sock = socket.create_connection((p["host"], int(p.get("port") or 23)), timeout=15)
            sock.settimeout(0.5)
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            # 认下这次连接 + 清「连接中」标志在同一把锁里做（道理同 ssh_session._connect_worker）
            with self._lock:
                stale = gen != self._gen
                if not stale:
                    self.sock = sock
                    self.proto = TelnetProtocol(self._send_raw)
                    self.proto.size = (max(2, cols), max(2, rows))
                    self._t0 = time.time()
                    self._sent_user, self._sent_pw, self._tail = False, 0, ""   # 自动登录从头来
                    self._alive = True
                    self._connecting = False
            if stale:
                return                  # 这一次尝试已经作废（连接过程中被关掉或重连过）
            safe_emit(self.sig_state, "connected")
            self._sync_echo()
            self._read_loop(sock)
        except socket.timeout:
            self._connect_failed(gen, "连接超时（检查主机/端口/防火墙）")
        except socket.error as e:
            self._connect_failed(gen, "网络错误：%s（检查主机/端口/防火墙）" % _fmt_exc(e))
        except Exception as e:
            self._connect_failed(gen, "连接失败：%s" % _fmt_exc(e))
        finally:
            if gen == self._gen:
                # 只动自己这一代的：新一代（重连后的）已经连上的话不能把它掐掉
                self._alive = False
                if self.sock is sock:
                    self.sock = None
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            if gen == self._gen:
                safe_emit(self.sig_state, "closed")

    def _connect_failed(self, gen, msg):
        # 只动自己这一代的：已经被重连过的话，「连接中」是新一代的，不能替它清
        if gen == self._gen:
            self._connecting = False
            safe_emit(self.sig_error, msg)

    def _send_raw(self, data: bytes):
        if self.sock is None:
            return
        try:
            self.sock.sendall(data)
        except OSError:
            pass

    def _read_loop(self, sock):
        # 用传进来的这条连接收发，并且只认它：会话被关（sock 置空）或者重连（换了新 sock）
        # 就退出。以前每圈重新取 self.sock，关会话恰好落在两圈之间会报 'NoneType' 没法 recv
        proto = self.proto
        while self._alive and self.sock is sock:
            try:
                data = sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            if not data:
                break
            out = proto.feed(data)
            self._sync_echo()          # 服务器在协商里改了 ECHO 的态度，回显方式要跟着变
            if not out:
                continue
            self.rx_total += len(out)
            fh = self._log_fh
            if fh is not None:
                try:
                    fh.write(out)
                    fh.flush()
                except Exception:
                    pass
            safe_emit(self.sig_data, out)
            self._auto_login(out)

    # ---------- 可选的自动登录 ----------
    _RE_USER = re.compile(r"(?:login|user(?:name)?|account)\s*:?\s*$", re.IGNORECASE)
    _RE_PASS = re.compile(r"password(?:\s+again)?\s*:?\s*$", re.IGNORECASE)
    _RE_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

    def _auto_login(self, out):
        user = self.params.get("username") or ""
        pw = self.params.get("password") or ""
        if not user and not pw:
            return
        if time.time() - self._t0 > 60:
            return                          # 只在刚连上的一分钟里搭理登录提示
        text = out.decode("utf-8", "replace")
        tail = getattr(self, "_tail", "") + text
        tail = tail.split("\n")[-1]         # 只看还没换行的最后一行
        self._tail = tail[-160:]
        line = self._RE_ANSI.sub("", tail).replace("\x08", "").rstrip("\r ")
        sent_user = getattr(self, "_sent_user", False)
        n_pw = getattr(self, "_sent_pw", 0)
        if user and not sent_user and self._RE_USER.search(line):
            self._sent_user = True
            self.write(user.encode("utf-8") + b"\r\n")
            self._tail = ""
        elif pw and n_pw < 2 and (not user or sent_user) and self._RE_PASS.search(line):
            self._sent_pw = n_pw + 1
            self.write(pw.encode("utf-8") + b"\r\n")
            self._tail = ""

    # ---------- 本地回显 ----------
    # Telnet 的规矩（RFC 857）：缺省由客户端自己回显，服务器发 WILL ECHO 表示「我来回显」。
    # 很多网络设备的 Telnet 服务压根不协商，也不回显——不自己画出来就是「输入没显示」。
    #   auto：服务器没说它来回显，就本地回显；说了就关掉
    #   on / off：不管服务器，一律开 / 关（出现重复字符时选 off）
    def local_echo(self) -> bool:
        mode = self.params.get("echo") or "auto"
        if mode == "on":
            return True
        if mode == "off":
            return False
        return self.proto is not None and not self.proto.we_do.get(ECHO)

    def set_echo(self, mode: str):
        self.params["echo"] = mode
        self._sync_echo()

    def _sync_echo(self):
        on = self.local_echo()
        if on != self._echo_on:
            self._echo_on = on
            safe_emit(self.sig_local_echo, on)

    # ---------- 终端接口 ----------
    def write(self, data: bytes):
        sock = self.sock
        if sock is None or not self._alive:
            return
        try:
            sock.sendall(data.replace(b"\xff", b"\xff\xff"))    # 数据里的 0xFF 要转义
        except OSError:
            pass

    def resize(self, cols: int, rows: int):
        if self.proto is None:
            return                    # 还没连上：连上时会按当时的尺寸发一次
        try:
            self.proto.send_naws(max(2, cols), max(2, rows))
        except Exception as e:
            self.last_resize_err = "%s" % e

    def close(self):
        self.closed_by_user = True
        with self._lock:
            # 还有连接尝试在进行中：这次尝试作废，closed 由这里发（道理同 ssh_session.close）
            stale_attempt = self._connecting
            if stale_attempt:
                self._gen += 1
                self._connecting = False
            sock, self.sock = self.sock, None
        self._alive = False
        self.proto = None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        self.stop_log()
        if stale_attempt:
            self.sig_state.emit("closed")
