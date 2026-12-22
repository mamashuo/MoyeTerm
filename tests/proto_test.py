# -*- coding: utf-8 -*-
"""Telnet / FTP / TFTP 的离线自测：本地起服务器，把客户端各跑一遍。

  A. TFTP：模拟服务器（UDP，新 TID、blksize 选项），上传 / 下载 / 多块 / 取不存在的文件
  B. Telnet：模拟服务器（IAC 协商 + 提示符登录 + 回显），验证协商应答、自动登录、NAWS
  B2. Telnet 本地回显：不协商不回显的哑服务器，auto / on / off 三种模式
  C. FTP：pyftpdlib 真实 FTP 服务器，列目录 / 增删改名 / stat / 上传下载回环
  C2. FTP 主动模式（PORT）+ GBK 编码的服务器
  D. FTPS：显式（AUTH TLS）和隐式（990 端口），本地自签名证书
  E. 断开后手动重连：同一个会话对象重连（Telnet / FTP / TFTP）、改密码后重连、
     连接中途关掉时迟到的结果必须作废
运行：python tests/proto_test.py [pyftpdlib 所在目录]
"""
import os
import socket
import struct
import sys
import tempfile
import threading
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
if len(sys.argv) > 1:
    sys.path.insert(0, os.path.abspath(sys.argv[1]))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(ok)
    print("%s %s%s" % ("PASS" if ok else "FAIL", name, ("  —— " + str(detail)) if detail and not ok else ""),
          flush=True)


def wait_for(pred, timeout=8.0):
    """等条件成立。信号是跨线程发的，要转事件循环才会送到。"""
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance()
    t0 = time.time()
    while time.time() - t0 < timeout:
        if app is not None:
            app.processEvents()
        if pred():
            return True
        time.sleep(0.02)
    return False


# ================= A. TFTP =================
_RRQ, _WRQ, _DATA, _ACK, _ERROR, _OACK = 1, 2, 3, 4, 5, 6


class _TftpServer(threading.Thread):
    """最小 TFTP 服务器，脾气照 Tftpd64 来（2026-12-21 对着真的 Tftpd64 抓包核对过）：
    每个传输换一条新的 UDP 套接字（TID）；带选项的请求回 OACK，之后——
      读请求等客户端的 ACK 0；写请求等客户端的第一块 DATA，先等到 ACK 就判成
      意外的包，回「错误 4：Illegal TFTP operation」（RFC 2347）。
    以前这版模拟服务器在 OACK 之后一律等 ACK 0，是照着错误理解写的：
    「OACK 之后多发 ACK 0」的客户端在这里通过，到真的 Tftpd64 上传必报错误 4。

    negotiate=False       不理会选项的服务器：块大小固定 512，数据块超过它也回错误 4
    reject_options=True   把选项当脏数据的服务器：带选项的请求一律回错误 4
    name_encoding         服务器按什么编码理解文件名（缺省 UTF-8，像 Linux 上的 tftpd-hpa；
                          Windows 上的 Tftpd64 是本机代码页，中文系统 = GBK）"""

    def __init__(self, root, port=0, negotiate=True, reject_options=False, name_encoding="utf-8"):
        super().__init__(daemon=True)
        self.root = root
        self.negotiate = negotiate
        self.reject_options = reject_options
        self.name_encoding = name_encoding
        self.log = []            # ("rrq"/"wrq", 文件名原始字节, 请求里带的选项)，另有各种异常
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", port))
        self.port = self.sock.getsockname()[1]

    def run(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(65536)
            except OSError:
                return
            try:
                threading.Thread(target=self._handle, args=(data, addr), daemon=True).start()
            except Exception as e:
                self.log.append(("error", repr(e)))

    def _bad(self, tid, addr, what, detail):
        self.log.append((what, detail))
        tid.sendto(struct.pack("!HH", _ERROR, 4) + b"Illegal TFTP operation\0", addr)

    def _handle(self, data, addr):
        op = struct.unpack("!H", data[:2])[0]
        parts = data[2:].split(b"\0")
        raw = parts[0]
        opts = {}
        for i in range(2, len(parts) - 1, 2):
            opts[parts[i].decode().lower()] = parts[i + 1].decode()
        self.log.append(("rrq" if op == _RRQ else "wrq", raw, tuple(sorted(opts))))
        path = os.path.join(self.root, os.path.basename(raw.decode(self.name_encoding, "replace")))
        blk = 512
        first = None
        tid = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        tid.bind(("127.0.0.1", 0))
        tid.settimeout(3)
        try:
            if opts and self.reject_options:
                self._bad(tid, addr, "rejected", tuple(opts))
                return
            if opts and self.negotiate:
                blk = int(opts.get("blksize", 512))
                tid.sendto(struct.pack("!H", _OACK) + ("blksize\0%d\0" % blk).encode(), addr)
                first, addr = tid.recvfrom(65536)
                head = struct.unpack("!HH", first[:4])
                if op == _RRQ:
                    if head != (_ACK, 0):
                        self._bad(tid, addr, "bad_after_oack", head)
                        return
                    first = None                 # ACK 0 收下了，下面才开始发数据
                elif head[0] != _DATA:
                    self._bad(tid, addr, "bad_after_oack", head)   # Tftpd64：Peer sent unexpected message
                    return
            if op == _RRQ:
                if not os.path.exists(path):
                    tid.sendto(struct.pack("!HH", _ERROR, 1) + b"File not found\0", addr)
                    return
                with open(path, "rb") as f:
                    n = 1
                    while True:
                        chunk = f.read(blk)
                        tid.sendto(struct.pack("!HH", _DATA, n) + chunk, addr)
                        d, addr = tid.recvfrom(65536)
                        if len(chunk) < blk:
                            break
                        n += 1
            else:
                if first is None:
                    tid.sendto(struct.pack("!HH", _ACK, 0), addr)  # 没协商选项的写请求：先回 ACK 0
                with open(path, "wb") as f:
                    n = 1
                    while True:
                        if first is not None:
                            d, first = first, None
                        else:
                            d, addr = tid.recvfrom(65536)
                        head = struct.unpack("!HH", d[:4])
                        if head[0] != _DATA or head[1] != n:
                            continue
                        if len(d) - 4 > blk:
                            self._bad(tid, addr, "oversize", len(d) - 4)
                            return
                        f.write(d[4:])
                        tid.sendto(struct.pack("!HH", _ACK, n), addr)
                        if len(d) - 4 < blk:
                            break
                        n += 1
        except socket.timeout:
            self.log.append(("timeout", raw))
        finally:
            tid.close()


def test_tftp():
    print("== A. TFTP ==", flush=True)
    from app.tftp import TftpClient, TftpError
    tmp = tempfile.mkdtemp(prefix="mobalite_tftp_")
    srv = _TftpServer(tmp, port=0)
    srv.start()
    c = TftpClient("127.0.0.1", srv.port, blksize=1024, timeout=2.0)
    small = os.path.join(tmp, "small.txt")
    big = os.path.join(tmp, "big.bin")
    with open(small, "wb") as f:
        f.write(b"hello tftp\n")
    payload = bytes((i * 7 + 3) & 0xFF for i in range(10000))     # 10 块
    with open(big, "wb") as f:
        f.write(payload)
    down = os.path.join(tmp, "down")
    cb = []
    c.get("small.txt", os.path.join(down, "small.txt"), lambda n, t: cb.append((n, t)))
    check("下载小文件", open(os.path.join(down, "small.txt"), "rb").read() == b"hello tftp\n")
    check("下载回调有进度", bool(cb) and cb[-1][0] == 11, cb[-1:])
    c.get("big.bin", os.path.join(down, "big.bin"))
    check("下载多块文件内容一致", open(os.path.join(down, "big.bin"), "rb").read() == payload)
    cb2 = []
    up = os.path.join(tmp, "up.bin")
    with open(up, "wb") as f:
        f.write(payload[:5000])
    c.put(up, "up.bin", lambda n, t: cb2.append((n, t)))
    check("上传文件内容一致", open(os.path.join(tmp, "up.bin"), "rb").read() == payload[:5000])
    check("上传回调带总大小", bool(cb2) and cb2[-1] == (5000, 5000), cb2[-1:])
    with open(os.path.join(tmp, "exact.bin"), "wb") as f:
        f.write(b"x" * 2048)
    c.get("exact.bin", os.path.join(down, "exact.bin"))
    check("整块大小的文件也能正常结束", os.path.getsize(os.path.join(down, "exact.bin")) == 2048)
    try:
        c.get("nope.txt", os.path.join(down, "nope.txt"))
        check("取不存在的文件要报错", False)
    except TftpError as e:
        check("取不存在的文件要报错", "File not found" in str(e) or "错误" in str(e), e)
    keep = os.path.join(down, "keep.txt")
    with open(keep, "wb") as f:
        f.write(b"old content")
    try:
        c.get("nope.txt", keep)
        refused = False
    except TftpError:
        refused = True
    check("取文件被拒：不碰本地同名文件（以前会把它清成 0 字节）",
          refused and open(keep, "rb").read() == b"old content", open(keep, "rb").read()[:20])
    try:
        TftpClient("127.0.0.1", 1, timeout=0.5, retries=1).get("a", os.path.join(down, "a"))
        check("没人应答要报错", False)
    except TftpError as e:
        check("没人应答要报错", True)
    except OSError as e:
        check("没人应答要报错", True, e)
    check("服务器看到 4 次取、1 次放，每个请求都带了 blksize 选项",
          [x for x in srv.log if x[0] in ("rrq", "wrq")][:5]
          == [("rrq", b"small.txt", ("blksize",)), ("rrq", b"big.bin", ("blksize",)),
              ("wrq", b"up.bin", ("blksize",)), ("rrq", b"exact.bin", ("blksize",)),
              ("rrq", b"nope.txt", ("blksize",))], srv.log[:6])
    check("OACK 之后没有多发的 ACK（真的 Tftpd64 会判成非法操作、回错误 4）",
          not any(x[0] == "bad_after_oack" for x in srv.log), srv.log)

    # --- 不理会选项的服务器：块大小要回到 512（RFC 2347：没被确认的选项等于没提过） ---
    plain = _TftpServer(tmp, port=0, negotiate=False)
    plain.start()
    c2 = TftpClient("127.0.0.1", plain.port, timeout=2.0)
    got2 = os.path.join(down, "big512.bin")
    c2.get("big.bin", got2)
    check("不理会选项的服务器：下载按 512 一块收全（不回退的话第一块就被当成传完了）",
          open(got2, "rb").read() == payload and c2.blksize == 512,
          (c2.blksize, os.path.getsize(got2)))
    try:
        c2.put(big, "up512.bin")
        up2, d2 = (open(os.path.join(tmp, "up512.bin"), "rb").read() == payload
                   and not any(x[0] == "oversize" for x in plain.log)), plain.log[-3:]
    except TftpError as e:
        up2, d2 = False, e
    check("不理会选项的服务器：上传按 512 一块发、内容一致", up2 and c2.blksize == 512,
          (c2.blksize, d2))
    plain.sock.close()
    try:
        c2.port = srv.port                # 同一个客户端对象转回去对会协商的服务器传
        c2.put(big, "again.bin")
        again, d2 = open(os.path.join(tmp, "again.bin"), "rb").read() == payload, c2.blksize
    except TftpError as e:
        again, d2 = False, e
    check("上一次回退到 512 不串到下一次传输（重新申请、按服务器给的来）",
          again and c2.blksize == 1428, d2)
    srv.sock.close()

    # --- 把选项当脏数据的服务器：不带选项再发一次 ---
    rej = _TftpServer(tmp, port=0, reject_options=True)
    rej.start()
    c3 = TftpClient("127.0.0.1", rej.port, timeout=2.0)
    try:
        c3.put(small, "plain.txt")
        ok3, d3 = (open(os.path.join(tmp, "plain.txt"), "rb").read() == b"hello tftp\n"
                   and c3.blksize == 512), c3.blksize
    except TftpError as e:
        ok3, d3 = False, e
    check("拒绝带选项的请求：不带选项再发一次，照样传上去（RFC 2347）", ok3, d3)
    check("重发的请求里确实没有选项",
          [x[2] for x in rej.log if x[0] == "wrq"] == [("blksize",), ()], rej.log)
    rej.sock.close()

    # --- 文件名编码 ---
    ansi = _TftpServer(tmp, port=0, name_encoding="mbcs")      # 像 Windows 上的 Tftpd64
    ansi.start()
    c4 = TftpClient("127.0.0.1", ansi.port, timeout=2.0)
    c4.put(small, "中文文件名.bin")
    made = [x[1] for x in ansi.log if x[0] == "wrq"]
    check("中文文件名上传：按本机代码页发，服务器存出正确的名字（不是乱码名）",
          made == ["中文文件名.bin".encode("mbcs")]
          and os.path.isfile(os.path.join(tmp, "中文文件名.bin")), [ascii(m) for m in made])
    ansi.sock.close()

    utf8 = _TftpServer(tmp, port=0)          # 缺省按 UTF-8 理解文件名，像 Linux 上的 tftpd-hpa
    utf8.start()
    with open(os.path.join(tmp, "配置文件.bin"), "wb") as f:
        f.write(b"cfg")
    c5 = TftpClient("127.0.0.1", utf8.port, timeout=2.0)
    got5 = os.path.join(down, "cfg.bin")
    c5.get("配置文件.bin", got5)
    asked = [x[1] for x in utf8.log if x[0] == "rrq"]
    check("取 UTF-8 存名的中文文件：本机代码页没找到，换 UTF-8 重取就拿到了",
          open(got5, "rb").read() == b"cfg"
          and asked[:2] == ["配置文件.bin".encode("mbcs"), "配置文件.bin".encode("utf-8")],
          [ascii(a) for a in asked])
    utf8.sock.close()


# ================= B. Telnet =================
IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240


class _TelnetServer(threading.Thread):
    """接受一个连接：收账号密码、发协商、回显所有数据，并把收到的原始字节记下来。"""

    def __init__(self):
        super().__init__(daemon=True)
        self.raw = bytearray()
        self.got = threading.Event()
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.err = ""

    def run(self):
        try:
            c, _ = self.sock.accept()
            c.settimeout(8)
            self._session(c)
        except Exception as e:
            self.err = repr(e)
        finally:
            self.got.set()

    def _session(self, c):
        def line():
            buf = b""
            while not buf.endswith(b"\r\n"):
                d = c.recv(1)
                if not d:
                    return buf
                self.raw += d
                buf += d
            return buf
        c.sendall(b"\xff\xfb\x01\xff\xfb\x03\xff\xfd\x18\xff\xfd\x1f")   # WILL ECHO/SGA DO TTYPE/NAWS
        c.sendall(b"\xff\xfa\x18\x01\xff\xf0\xff\xfa \x01\xff\xf0\xff\xfa$\x01\xff\xf0")
        c.sendall(b"\r\nDevice login: ")
        u = line()
        c.sendall(b"Password: ")
        p = line()
        c.sendall(b"\r\nWelcome, %s (pw=%s)\r\ndev> " % (u.strip(), p.strip()))
        while True:
            d = c.recv(4096)
            if not d:
                break
            self.raw += d
            out, i = bytearray(), 0
            while i < len(d):                   # 只回显数据，IAC 协商序列不回显
                if d[i] == 0xFF and i + 1 < len(d) and d[i + 1] in (250, 251, 252, 253, 254):
                    if d[i + 1] == 250:
                        j = d.find(b"\xff\xf0", i)
                        i = len(d) if j < 0 else j + 2
                    else:
                        i += 3
                elif d[i] == 0xFF and i + 1 < len(d) and d[i + 1] == 0xFF:
                    out.append(0xFF)
                    i += 2
                else:
                    out.append(d[i])
                    i += 1
            if out:
                c.sendall(bytes(out))


def test_telnet():
    print("== B. Telnet ==", flush=True)
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication(sys.argv)
    from app.telnet import TelnetSession
    srv = _TelnetServer()
    srv.start()
    s = TelnetSession({"host": "127.0.0.1", "port": srv.port, "username": "admin", "password": "s3cret"})
    states, errs, data = [], [], bytearray()
    echo = []
    s.sig_state.connect(lambda st: states.append(st))
    s.sig_error.connect(lambda e: errs.append(e))
    s.sig_data.connect(lambda d: data.extend(d))
    s.sig_local_echo.connect(lambda on: echo.append(on))
    s.start(120, 40)
    check("连上并收到欢迎语", wait_for(lambda: b"Welcome, admin (pw=s3cret)" in data), bytes(data))
    check("提示符也在", wait_for(lambda: data.endswith(b"dev> ")), bytes(data[-30:]))
    check("服务器说它来回显 → 本地回显自动关掉", bool(echo) and echo[-1] is False, echo)
    raw = bytes(srv.raw)
    check("回 DO ECHO / DO SGA", b"\xff\xfd\x01" in raw and b"\xff\xfd\x03" in raw)
    check("回 WILL TTYPE + 终端类型", b"\xff\xfb\x18" in raw
          and b"\xff\xfa\x18\x00XTERM-256COLOR\xff\xf0" in raw, raw)
    naws = b"\xff\xfa\x1f" + bytes([0, 120, 0, 40]) + b"\xff\xf0"
    check("回 WILL NAWS + 窗口大小", b"\xff\xfb\x1f" in raw and naws in raw, raw)
    check("答终端速率", b"\xff\xfa \x0038400,38400\xff\xf0" in raw)
    check("自动填了账号和密码", b"admin\r\n" in raw and b"s3cret\r\n" in raw)
    before = len(data)
    s.write(b"ls -la\r\n")
    check("键盘输入被远端回显", wait_for(lambda: data[before:].endswith(b"ls -la\r\n")),
          bytes(data[before:]))
    s.write(b"\xff\x00")                                   # 数据里的 0xFF 要转义成 IAC IAC
    s.resize(100, 50)
    check("窗口变化后重发 NAWS", wait_for(
        lambda: b"\xff\xfa\x1f" + bytes([0, 100, 0, 50]) + b"\xff\xf0" in bytes(srv.raw)))
    check("0xFF 被转义成 IAC IAC", b"\xff\xff\x00" in bytes(srv.raw), bytes(srv.raw[-40:]))
    s.close()
    check("关闭后状态变 closed", wait_for(lambda: states and states[-1] == "closed"), states)
    s2 = TelnetSession({"host": "127.0.0.1", "port": 1, "username": "", "password": ""})
    e2 = []
    s2.sig_error.connect(e2.append)
    s2.start(80, 24)
    check("连不上的端口报网络错误",
          wait_for(lambda: bool(e2)) and ("网络" in e2[0] or "超时" in e2[0]), e2)
    check("协商应答没有多余来回（没有 DO/WILL 打架）", raw.count(b"\xff\xfd\x01") == 1, raw.count(b"\xff\xfd\x01"))


class _MuteTelnetServer(threading.Thread):
    """不协商、不回显的「哑」服务器（很多网络设备就是这样）：只把收到的字节记下来。"""

    def __init__(self):
        super().__init__(daemon=True)
        self.raw = bytearray()
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]

    def run(self):
        try:
            c, _ = self.sock.accept()
            c.settimeout(10)
            while True:
                d = c.recv(4096)
                if not d:
                    break
                self.raw += d
        except OSError:
            pass


def test_telnet_echo():
    print("== B2. Telnet 本地回显 ==", flush=True)
    from app.telnet import TelnetSession
    srv = _MuteTelnetServer()
    srv.start()
    s = TelnetSession({"host": "127.0.0.1", "port": srv.port, "echo": "auto"})
    states, echo = [], []
    s.sig_state.connect(states.append)
    s.sig_local_echo.connect(lambda on: echo.append(on))
    s.start(80, 24)
    check("连上哑服务器", wait_for(lambda: states and states[-1] == "connected"), states)
    check("auto + 服务器不回显 → 开本地回显", bool(echo) and echo[-1] is True, echo)
    s.set_echo("off")
    check("手动关掉", wait_for(lambda: echo[-1] is False), echo)
    s.set_echo("on")
    check("手动打开", wait_for(lambda: echo[-1] is True), echo)
    s.set_echo("auto")
    check("切回 auto 仍是开", wait_for(lambda: echo[-1] is True), echo)
    s.write(b"show version\r\n")
    check("按键照样发给服务器", wait_for(lambda: bytes(srv.raw).endswith(b"show version\r\n")),
          bytes(srv.raw))
    s.close()


# ================= C. FTP =================
def test_ftp():
    print("== C. FTP ==", flush=True)
    from PySide6.QtCore import QCoreApplication
    QCoreApplication.instance() or QCoreApplication(sys.argv)
    tmp = tempfile.mkdtemp(prefix="mobalite_ftp_")
    os.makedirs(os.path.join(tmp, "sub", "deep"))
    with open(os.path.join(tmp, "a.txt"), "wb") as f:
        f.write(b"alpha\r\nbeta\r\n")
    with open(os.path.join(tmp, "big.dat"), "wb") as f:
        f.write(bytes((i * 13) & 0xFF for i in range(70000)))
    with open(os.path.join(tmp, "sub", "inner.txt"), "wb") as f:
        f.write(b"inner")
    import logging
    logging.getLogger("pyftpdlib").setLevel(logging.CRITICAL)
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import FTPHandler
    from pyftpdlib.servers import FTPServer
    auth = DummyAuthorizer()
    auth.add_user("tester", "pw123", tmp, perm="elradfmwMT")
    handler = FTPHandler
    handler.authorizer = auth
    handler.banner = "220 MobaLite test FTP ready"
    handler.log_prefix = ""
    srv = FTPServer(("127.0.0.1", 0), handler)
    port = srv.socket.getsockname()[1]
    threading.Thread(target=srv.serve_forever, kwargs={"timeout": 0.2}, daemon=True).start()

    from app.ftp_fs import FtpSession, _parse_list_line
    s = FtpSession({"host": "127.0.0.1", "port": port, "username": "tester",
                    "password": "pw123", "passive": True, "encoding": "utf-8"})
    states, errs, logs = [], [], []
    s.sig_state.connect(states.append)
    s.sig_error.connect(errs.append)
    s.sig_log.connect(logs.append)
    s.start(80, 24)
    check("登录成功", wait_for(lambda: states and states[-1] == "connected"), states + errs)
    check("欢迎语进了日志台", any("MobaLite test FTP ready" in x for x in logs), logs)
    with s.browse_sftp() as f:
        names = sorted(a.filename for a in f.listdir_attr("/"))
        check("列根目录", names == ["a.txt", "big.dat", "sub"], names)
        a = next(x for x in f.listdir_attr("/") if x.filename == "a.txt")
        d = next(x for x in f.listdir_attr("/") if x.filename == "sub")
        import stat as st
        check("目录/文件类型、大小",
              st.S_ISREG(a.st_mode) and a.st_size == 13 and st.S_ISDIR(d.st_mode),
              (oct(a.st_mode), a.st_size, oct(d.st_mode)))
        check("修改时间合理", abs(time.time() - a.st_mtime) < 600, a.st_mtime)
        check("登录目录", f.normalize(".") == "/", f.normalize("."))
        st1 = f.stat("/sub")
        st2 = f.stat("/sub/inner.txt")
        check("stat：目录与文件（大小）", st.S_ISDIR(st1.st_mode) and st2.st_size == 5,
              (oct(st1.st_mode), st2.st_size))
        try:
            f.stat("/nope")
            check("stat 不存在的路径报错", False)
        except IOError:
            check("stat 不存在的路径报错", True)
        f.mkdir("/newdir")
        check("新建目录", st.S_ISDIR(f.stat("/newdir").st_mode))
        f.rename("/newdir", "/renamed")
        check("重命名", st.S_ISDIR(f.stat("/renamed").st_mode))
        f.mkdir("/renamed/x")
        f.remove("/renamed/x") if False else f.rmdir("/renamed/x")
        check("删除目录", not any(a.filename == "x" for a in f.listdir_attr("/renamed")))
        f.rmdir("/renamed")
    t = s.open_sftp()
    up = os.path.join(tmp, "..", "mobalite_up_%d.bin" % port)
    payload = bytes((i * 31 + 7) & 0xFF for i in range(120000))
    with open(up, "wb") as fh:
        fh.write(payload)
    cb = []
    t.put(up, "/up.bin", lambda n, total: cb.append((n, total)))
    check("上传内容一致", open(os.path.join(tmp, "up.bin"), "rb").read() == payload)
    check("上传回调带总大小", cb and cb[-1] == (120000, 120000), cb[-1:])
    down = os.path.join(tmp, "..", "mobalite_down_%d.dat" % port)
    cb2 = []
    t.get("/big.dat", down, lambda n, total: cb2.append((n, total)))
    check("下载内容一致", open(down, "rb").read() == open(os.path.join(tmp, "big.dat"), "rb").read())
    check("下载回调带总大小（SIZE）", cb2 and cb2[-1] == (70000, 70000), cb2[-1:])
    try:
        t.get("/nope.txt", down + ".x")
        check("下载不存在的文件报错", False)
    except Exception as e:
        check("下载不存在的文件报错", "550" in str(e), str(e))
    t.close()
    # 新连接上第一件事就是下载：服务器默认是 ASCII 模式，SIZE 也得能取到总大小
    t2 = s.open_sftp()
    cb3 = []
    fresh = down + ".fresh"
    t2.get("/a.txt", fresh, lambda n, total: cb3.append((n, total)))
    check("新连接直接下载：总大小与内容", cb3[-1:] == [(13, 13)] and open(fresh, "rb").read() == b"alpha\r\nbeta\r\n",
          cb3[-1:])
    try:
        os.remove(fresh)
    except OSError:
        pass
    t2.close()
    bad = FtpSession({"host": "127.0.0.1", "port": port, "username": "tester",
                      "password": "wrong", "passive": True, "encoding": "utf-8"})
    e3 = []
    bad.sig_error.connect(e3.append)
    bad.start(80, 24)
    check("密码错报「登录被拒绝」", wait_for(lambda: bool(e3)) and "拒绝" in e3[0], e3)
    s.close()
    check("关闭后不再连接", wait_for(lambda: not s.is_connected))
    check("关闭后状态变 closed", wait_for(lambda: states and states[-1] == "closed"), states)
    srv.close_all()
    for p in (up, down):
        try:
            os.remove(p)
        except OSError:
            pass
    # LIST 兜底解析
    rows = [
        ("drwxr-xr-x   2 root     root       4096 Jan  1 12:00 etc", ("etc", True, 4096)),
        ("-rw-r--r--   1 owner    group   1234567 2024-11-25 09:40 a b c.txt", ("a b c.txt", False, 1234567)),
        ("-rw-r--r-- 1 root root 99 2024-11-25 09:40:00.000000000 +0800 full-iso.log", ("full-iso.log", False, 99)),
        ("-rw-r--r-- 1 root root 99 Jan  1 12:00 2024.log", ("2024.log", False, 99)),
        ("lrwxrwxrwx   1 root     root          7 Nov 30  2025 link -> target", ("link", False, 7)),
        ("-rw-r--r-- 1 root root 0 Jan  1  2024 old.log", ("old.log", False, 0)),
        ("11-25-24  09:40AM                 0 win.txt", ("win.txt", False, 0)),
        ("11-25-24  09:40AM       <DIR>          windir", ("windir", True, 0)),
        ("total 3", None),
    ]
    for line, want in rows:
        r = _parse_list_line(line)
        got = None if r is None else r[:3]
        check("LIST 解析 %r" % line[:28], got == want, got)


# ================= C2. FTP 主动模式 + GBK 编码 =================
def test_ftp_modes():
    print("== C2. FTP 主动模式 + GBK 编码 ==", flush=True)
    import logging
    logging.getLogger("pyftpdlib").setLevel(logging.CRITICAL)
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import FTPHandler
    from pyftpdlib.servers import FTPServer
    from app.ftp_fs import FtpSession
    tmp = tempfile.mkdtemp(prefix="mobalite_ftp2_")
    with open(os.path.join(tmp, "说明文档.txt"), "wb") as f:
        f.write("中文文件名的服务器\n".encode("gbk"))
    auth = DummyAuthorizer()
    auth.add_user("tester", "pw123", tmp, perm="elradfmwMT")
    handler = FTPHandler
    handler.authorizer = auth
    handler.encoding = "gbk"              # 老的中文 Windows FTP 服务器
    handler.log_prefix = ""
    srv = FTPServer(("127.0.0.1", 0), handler)
    port = srv.socket.getsockname()[1]
    threading.Thread(target=srv.serve_forever, kwargs={"timeout": 0.2}, daemon=True).start()
    s = FtpSession({"host": "127.0.0.1", "port": port, "username": "tester",
                    "password": "pw123", "passive": False, "encoding": "gbk"})
    states, errs, logs = [], [], []
    s.sig_state.connect(states.append)
    s.sig_error.connect(errs.append)
    s.sig_log.connect(logs.append)
    s.start(80, 24)
    check("主动模式（PORT）：登录成功", wait_for(lambda: bool(states)) and states[-1] == "connected",
          states + errs)
    if states and states[-1] == "connected":
        check("日志台写明是主动模式", any("主动模式" in x for x in logs), logs)
        with s.browse_sftp() as f:
            names = [a.filename for a in f.listdir_attr("/")]
        check("GBK 服务器上的中文文件名解对了", names == ["说明文档.txt"], names)
        down = os.path.join(tmp, "..", "mobalite_gbk_%d.txt" % port)
        t = s.open_sftp()
        t.get("/说明文档.txt", down)
        got = open(down, "rb").read()
        up = os.path.join(tmp, "..", "mobalite_gbk_up_%d.txt" % port)
        with open(up, "wb") as fh:
            fh.write(b"gbk upload")
        t.put(up, "/上传测试.txt")
        t.close()
        for p in (down, up):
            try:
                os.remove(p)
            except OSError:
                pass
        check("GBK：下载内容一致（数据连接也走主动模式）", got == "中文文件名的服务器\n".encode("gbk"), got)
        check("GBK：中文远程名的上传成功", os.path.isfile(os.path.join(tmp, "上传测试.txt")),
              os.listdir(tmp))
        s.close()
    srv.close_all()


# ================= D. FTPS（显式 / 隐式） =================
def _make_cert(path):
    """自签名证书 + 私钥（同一个 PEM 文件），给本地 FTPS 测试服务器用。"""
    import datetime
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .sign(key, hashes.SHA256()))
    with open(path, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM,
                                  serialization.PrivateFormat.TraditionalOpenSSL,
                                  serialization.NoEncryption()))
        f.write(cert.public_bytes(serialization.Encoding.PEM))


def test_ftps():
    print("== D. FTPS ==", flush=True)
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import FTPHandler, TLS_FTPHandler
    from pyftpdlib.servers import FTPServer
    from app.ftp_fs import FtpSession
    tmp = tempfile.mkdtemp(prefix="mobalite_ftps_")
    with open(os.path.join(tmp, "secret.txt"), "wb") as f:
        f.write(b"top secret\n")
    work = tempfile.mkdtemp(prefix="mobalite_ftps_work_")   # 证书和下载放服务器目录外面
    cert = os.path.join(work, "cert.pem")
    _make_cert(cert)
    auth = DummyAuthorizer()
    auth.add_user("tester", "pw123", tmp, perm="elradfmwMT")

    class ImplicitHandler(TLS_FTPHandler):
        """隐式 FTPS：一接受连接就开始 TLS 握手，握手完成后才发 220。"""

        def handle(self):
            self.secure_connection(self.ssl_context)

        def handle_ssl_established(self):
            FTPHandler.handle(self)

    def serve(handler, port):
        handler.authorizer = auth
        handler.certfile = cert
        handler.tls_control_required = True      # 不先 AUTH TLS 不许登录
        handler.tls_data_required = True         # 不 PROT P 不许传数据
        handler.banner = "220 FTPS test ready"
        handler.log_prefix = ""
        srv = FTPServer(("127.0.0.1", port), handler)
        threading.Thread(target=srv.serve_forever, kwargs={"timeout": 0.2}, daemon=True).start()
        return srv

    def roundtrip(tag, port):
        s = FtpSession({"host": "127.0.0.1", "port": port, "username": "tester",
                        "password": "pw123", "tls": True, "passive": True})
        states, errs, logs = [], [], []
        s.sig_state.connect(states.append)
        s.sig_error.connect(errs.append)
        s.sig_log.connect(logs.append)
        s.start(80, 24)
        check("%s：登录成功" % tag, wait_for(lambda: bool(states)) and states[-1] == "connected",
              states + errs)
        if not (states and states[-1] == "connected"):
            s.close()
            return
        check("%s：欢迎语进了日志台" % tag, any("FTPS test ready" in x for x in logs), logs)
        with s.browse_sftp() as f:
            names = sorted(a.filename for a in f.listdir_attr("/"))
        check("%s：列目录（数据连接也走 TLS）" % tag, names == ["secret.txt"], names)
        down = os.path.join(work, "down_%d.txt" % port)
        t = s.open_sftp()
        t.get("/secret.txt", down)
        got = open(down, "rb").read()
        try:
            os.remove(down)
        except OSError:
            pass
        check("%s：下载内容一致" % tag, got == b"top secret\n", got)
        t.close()
        s.close()

    try:
        srv = serve(TLS_FTPHandler, 0)
    except Exception as e:                      # 本机缺 PyOpenSSL 之类
        check("显式 FTPS 测试服务器起不来（环境问题，跳过）", False, repr(e))
        return
    roundtrip("显式 FTPS（AUTH TLS）", srv.socket.getsockname()[1])
    srv.close_all()
    try:
        srv2 = serve(ImplicitHandler, 990)
    except OSError as e:
        print("SKIP 隐式 FTPS：990 端口被占用（%s）" % e, flush=True)
    else:
        roundtrip("隐式 FTPS（990 端口）", 990)
        srv2.close_all()

    # 勾了 FTPS 但服务器是明文 FTP：AUTH TLS 被拒，提示要清楚
    plain = serve(FTPHandler, 0)
    bad = FtpSession({"host": "127.0.0.1", "port": plain.socket.getsockname()[1],
                      "username": "tester", "password": "pw123", "tls": True})
    e4 = []
    bad.sig_error.connect(e4.append)
    bad.start(80, 24)
    check("明文服务器上勾了 FTPS → 提示取消勾选",
          wait_for(lambda: bool(e4)) and "FTPS" in e4[0], e4)
    plain.close_all()


# ================= E. 断开后手动重连 =================
class _LoginServer(threading.Thread):
    """模拟一台网络设备的 Telnet：每条连接先要账号密码，收到 exit 就由服务器把连接掐断
    （相当于线路断了 / 设备重启）。每条连接收到的账号密码记在 logins 里。"""

    def __init__(self):
        super().__init__(daemon=True)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.logins = []
        self.lock = threading.Lock()

    def run(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c):
        def line():
            buf = b""
            while True:
                d = c.recv(1)
                if not d:
                    return buf
                if d == b"\n" and not buf:       # 客户端的 \r\n：\n 不算新的一行
                    continue
                if d == b"\r" or d == b"\n":
                    return buf
                buf += d

        try:
            c.settimeout(30)
            c.sendall(b"\r\nlogin: ")
            user = line()
            c.sendall(b"password: ")
            pw = line()
            with self.lock:
                self.logins.append((user.decode("utf-8", "replace"), pw.decode("utf-8", "replace")))
            c.sendall(b"\r\nSW1> ")
            while True:
                cmd = line()
                if cmd.strip() == b"exit":
                    break                       # 服务器主动断开
                c.sendall(b"\r\nok " + cmd.strip() + b"\r\nSW1> ")
        except OSError:
            pass
        finally:
            try:
                c.close()
            except OSError:
                pass


def test_reconnect():
    print("== E. 断开后手动重连 ==", flush=True)
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication(sys.argv)

    # ---------- Telnet ----------
    import app.telnet as telnet_mod
    from app.telnet import TelnetSession
    srv = _LoginServer()
    srv.start()
    s = TelnetSession({"host": "127.0.0.1", "port": srv.port, "username": "admin",
                       "password": "s3cret", "echo": "off"})
    states, errs, data = [], [], bytearray()
    s.sig_state.connect(states.append)
    s.sig_error.connect(errs.append)
    s.sig_data.connect(data.extend)
    s.start(80, 24)
    check("Telnet 连上并自动登录", wait_for(lambda: data.count(b"SW1> ") >= 1), bytes(data))
    s.write(b"exit\r")                              # 服务器掐断连接
    check("服务器掐断后状态变 closed（不是用户关的）",
          wait_for(lambda: states and states[-1] == "closed") and s.closed_by_user is False, states)
    n0 = len(data)
    s.reconnect(100, 30)
    check("同一个会话对象重连：再次 connected，又收到提示符",
          wait_for(lambda: data[n0:].count(b"SW1> ") >= 1) and states[-1] == "connected",
          (states, bytes(data[n0:])))
    check("重连后自动登录从头来一遍（账号密码重新发过）", srv.logins == [("admin", "s3cret")] * 2, srv.logins)
    n1 = len(data)
    s.write(b"show clock\r")
    check("重连后收发正常", wait_for(lambda: b"ok show clock" in data[n1:]), bytes(data[n1:]))
    time.sleep(0.5)
    app.processEvents()
    check("旧连接的读线程没有补发迟到的 closed",
          states == ["connected", "closed", "connected"], states)
    s.params["password"] = "newpw"                  # 界面上重问过密码后走的就是这条路
    s.close()
    wait_for(lambda: states and states[-1] == "closed")
    s.reconnect(100, 30)
    check("重连用的是改过的密码", wait_for(lambda: len(srv.logins) >= 3) and srv.logins[2] == ("admin", "newpw"),
          srv.logins)
    s.close()
    wait_for(lambda: states and states[-1] == "closed")

    # 还在连接（TCP 握手卡着）的时候关掉：这条连接后来连上了也必须作废
    real_connect = telnet_mod.socket.create_connection

    def slow_connect(*a, **k):
        time.sleep(0.8)
        return real_connect(*a, **k)

    telnet_mod.socket.create_connection = slow_connect
    try:
        s2 = TelnetSession({"host": "127.0.0.1", "port": srv.port, "username": "", "password": ""})
        st2, er2 = [], []
        s2.sig_state.connect(st2.append)
        s2.sig_error.connect(er2.append)
        s2.start(80, 24)
        time.sleep(0.2)
        s2.close()
        check("Telnet：连接中就关掉 → 马上是 closed（界面不会停在「正在连接」）", st2 == ["closed"], st2)
        time.sleep(1.6)                             # 等那次连接真的完成
        app.processEvents()
        check("Telnet：迟到的 connected 被丢弃，会话不会自己活过来",
              st2 == ["closed"] and er2 == [] and not s2.is_connected and not s2._connecting,
              (st2, er2, s2.is_connected, s2._connecting))
        s2.reconnect(80, 24)                        # 取消之后同一个会话照样能重连
        check("取消之后再重连：连上了", wait_for(lambda: st2[-1:] == ["connected"] and s2.is_connected), st2)
        s2.close()
    finally:
        telnet_mod.socket.create_connection = real_connect

    # ---------- TFTP ----------
    from app.tftp import TftpSession
    t = TftpSession({"host": "127.0.0.1", "port": 6969})
    st3, logs3 = [], []
    t.sig_state.connect(st3.append)
    t.sig_log.connect(logs3.append)
    t.start(80, 24)
    t.close()
    t.reconnect(80, 24)
    t.close()
    check("TFTP：断开 → 重连 → 再断开，状态一路正确",
          st3 == ["connected", "closed", "connected", "closed"]
          and sum(1 for x in logs3 if "就绪" in x) == 2, (st3, logs3))
    check("重连后 closed_by_user 清掉了（再断开时又是用户关的）", t.closed_by_user is True)

    # ---------- FTP ----------
    import logging
    logging.getLogger("pyftpdlib").setLevel(logging.CRITICAL)
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import FTPHandler
    from pyftpdlib.servers import FTPServer
    from app.ftp_fs import FtpSession
    tmp = tempfile.mkdtemp(prefix="mobalite_rc_")
    with open(os.path.join(tmp, "note.txt"), "wb") as fh:
        fh.write(b"reconnect me\n")

    class SlowHandler(FTPHandler):
        """欢迎语要等一会儿才发：客户端会停在「连接中」。"""

        def handle(self):
            time.sleep(1.2)
            FTPHandler.handle(self)

    auth = DummyAuthorizer()
    auth.add_user("tester", "pw123", tmp, perm="elradfmwMT")
    handler = SlowHandler
    handler.authorizer = auth
    handler.banner = "220 slow server ready"
    handler.log_prefix = ""
    srv2 = FTPServer(("127.0.0.1", 0), handler)
    port = srv2.socket.getsockname()[1]
    threading.Thread(target=srv2.serve_forever, kwargs={"timeout": 0.2}, daemon=True).start()

    f = FtpSession({"host": "127.0.0.1", "port": port, "username": "tester",
                    "password": "pw123", "passive": True, "encoding": "utf-8"})
    st4, er4 = [], []
    f.sig_state.connect(st4.append)
    f.sig_error.connect(er4.append)
    f.start(80, 24)
    check("FTP 登录成功", wait_for(lambda: st4 and st4[-1] == "connected"), st4 + er4)
    f.close()
    f.reconnect(80, 24)
    check("FTP 断开后重连成功", wait_for(lambda: st4[-1:] == ["connected"] and len(st4) == 3), st4)
    with f.browse_sftp() as fs:
        names = [a.filename for a in fs.listdir_attr("/")]
    check("重连后列目录正常", names == ["note.txt"], names)
    f.params["password"] = "wrong"
    f.close()
    f.reconnect(80, 24)
    check("改错密码后重连：报「登录被拒绝」并回到 closed",
          wait_for(lambda: er4 and st4[-1] == "closed") and "拒绝" in er4[0], (st4, er4))
    f.params["password"] = "pw123"
    f.reconnect(80, 24)
    check("改回正确密码再重连成功", wait_for(lambda: st4[-1] == "connected" and len(st4) == 6), st4)
    f.close()
    time.sleep(0.4)
    app.processEvents()
    check("整个过程中状态序列干净（没有多出来的 closed）",
          st4 == ["connected", "closed", "connected", "closed", "closed", "connected", "closed"], st4)

    # 还在等欢迎语的时候关掉：后来登录成功了也必须作废，不许再发 connected
    f2 = FtpSession({"host": "127.0.0.1", "port": port, "username": "tester",
                     "password": "pw123", "passive": True, "encoding": "utf-8"})
    st5, er5 = [], []
    f2.sig_state.connect(st5.append)
    f2.sig_error.connect(er5.append)
    f2.start(80, 24)
    time.sleep(0.3)
    f2.close()
    check("FTP：连接中就关掉，马上是 closed", st5 == ["closed"], st5)
    time.sleep(1.8)                                 # 等欢迎语到、登录完成
    app.processEvents()
    check("FTP：迟到的登录结果被丢弃（没有 connected，没有报错，会话没活过来）",
          st5 == ["closed"] and er5 == [] and not f2.is_connected and f2._ftp is None,
          (st5, er5, f2.is_connected, f2._ftp))
    srv2.close_all()


def main():
    test_tftp()
    test_telnet()
    test_telnet_echo()
    test_ftp()
    test_ftp_modes()
    test_ftps()
    test_reconnect()
    bad = RESULTS.count(False)
    print("%s（%d 项，失败 %d）" % ("ALL PASS" if not bad else "FAILED", len(RESULTS), bad))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
