# -*- coding: utf-8 -*-
"""TFTP 客户端（RFC 1350 + blksize 选项 RFC 2348）+ 会话。

TFTP 走 UDP，没有连接、没有认证、也没有目录列表：只能按文件名取（GET）或放（PUT）。
这里的客户端用一条本地 UDP 套接字，收到服务器第一个应答后把套接字 connect 到
对方的数据端口（TID），之后只在这一对端口之间收发；超时重传，服务器回 ERROR 就报错。
"""
import os
import socket
import struct

from .sessions import BaseSession

_RRQ, _WRQ, _DATA, _ACK, _ERROR, _OACK = 1, 2, 3, 4, 5, 6


class TftpError(OSError):
    pass


def _split_nulls(data: bytes):
    parts = data.split(b"\0")
    return [p.decode("utf-8", "replace") for p in parts]


class TftpClient:
    def __init__(self, host, port=69, blksize=1428, timeout=3.0, retries=5, encoding=None):
        self.host = host
        self.port = int(port or 69)
        self.req_blksize = max(8, min(65464, int(blksize)))   # 每次传输先申请的块大小
        self.blksize = self.req_blksize                      # 本次传输实际生效的（协商之后）
        self.timeout = float(timeout)
        self.retries = int(retries)
        # 文件名按哪种编码变成字节发出去。None = 自动（见 _encode_name）；测试里可以指定
        self.encoding = encoding or None
        self._utf8_names = False       # 取文件时本机代码页没找到、换 UTF-8 重试过
        self._sock = None

    def _encode_name(self, name):
        """文件名变成字节。TFTP 协议没规定编码，各服务器各凭习惯：Windows 上的 Tftpd64
        按本机代码页解释（中文系统 = GBK），传 UTF-8 过去它会建出乱码名的文件；Linux 上的
        tftpd-hpa 用 UTF-8。默认跟 Windows 自带的 tftp 客户端一样用本机代码页，
        本机代码页表示不了的字符（emoji 之类）才按 UTF-8 发。"""
        name = name.replace("\\", "/")
        if self.encoding:
            return name.encode(self.encoding, "replace")
        if self._utf8_names:
            return name.encode("utf-8")
        try:
            return name.encode("mbcs")
        except UnicodeEncodeError:
            return name.encode("utf-8")

    # ---------- 底层 ----------
    def _close(self, tell_server=True):
        s, self._sock = self._sock, None
        if s is None:
            return
        if tell_server:
            try:
                s.sendto(struct.pack("!HH", _ERROR, 0) + b"transfer ended\0",
                         s.getpeername())
            except OSError:
                pass
        try:
            s.close()
        except OSError:
            pass

    def _recv(self, last_pkt):
        """收一个包；超时就重发上一个包（last_pkt），重试次数用完报超时。"""
        for _ in range(self.retries):
            try:
                return self._sock.recv(65536)
            except socket.timeout:
                if last_pkt is not None:
                    self._sock.send(last_pkt)
        raise TftpError("服务器没有应答（%s:%s），检查地址、端口和防火墙"
                        % (self.host, self.port))

    def _request(self, opcode, name, blksize):
        """发一次 RRQ / WRQ（blksize 为 None 时不带选项），新开一条本地 UDP 套接字（新 TID），
        等服务器的第一个包，收到后把套接字 connect 到对方的数据端口，之后只在这一对端口间收发。"""
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(self.timeout)
        self._sock = s
        pkt = struct.pack("!H", opcode) + self._encode_name(name) + b"\0octet\0"
        if blksize is not None:
            pkt += b"blksize\0" + str(blksize).encode("ascii") + b"\0"
        server = (self.host, self.port)
        first = None
        for _ in range(self.retries):
            try:
                s.sendto(pkt, server)
                first, addr = s.recvfrom(65536)
                break
            except socket.timeout:
                continue
        if first is None:
            self._close(tell_server=False)
            raise TftpError("服务器没有应答（%s:%s），检查地址、端口和防火墙"
                            % (self.host, self.port))
        s.connect(addr)                          # 锁定服务器的数据端口（TID）
        return first

    def _start(self, opcode, name):
        """发 RRQ / WRQ，先带 blksize 选项。返回 (第一包的 opcode, 第一包)。

        协商结果写进 self.blksize：
          - OACK 里有 blksize：用服务器给的值（RFC 2348：只能比申请的小或相等）；
          - OACK 里没有 blksize，或服务器根本不理会选项（直接回 DATA / ACK 0）：
            这个选项等于没提过（RFC 2347），块大小回到标准的 512。不回退的话，
            取文件会在第一块（512 < 申请值）就被当成传完了，放文件则按大块发数据，
            按 512 收的服务器处理不了；
          - 服务器对带选项的请求直接回 ERROR：有的服务器把选项当多余的脏数据，
            RFC 2347 允许客户端不带选项再请求一次，重试时块大小同样是 512。"""
        for attempt in range(2):
            req = self.req_blksize if attempt == 0 else None
            first = self._request(opcode, name, req)
            if len(first) < 4:
                raise TftpError("服务器的应答不符合 TFTP 协议")
            op = struct.unpack("!H", first[:2])[0]
            if op != _ERROR or req is None:
                break
            code = struct.unpack("!H", first[2:4])[0]
            if code in (1, 2):
                break       # 服务器读懂了请求、只是文件不存在或没权限：不带选项重发没有意义
            self._close(tell_server=False)       # 出错的传输到此为止，重发要换新的 TID
        try:
            self._err(first)
        except TftpError as e:
            e.at_request = True                 # 请求本身被拒（文件不存在之类），不是传到一半出错
            raise
        self.blksize = 512
        if op == _OACK:
            opts = _split_nulls(first[2:])
            for i in range(0, len(opts) - 1, 2):
                if opts[i].lower() == "blksize":
                    try:
                        self.blksize = max(8, min(req, int(opts[i + 1])))
                    except ValueError:
                        pass
        return op, first

    @staticmethod
    def _err(first):
        if len(first) < 2:
            raise TftpError("服务器的应答不符合 TFTP 协议")
        if struct.unpack("!H", first[:2])[0] == _ERROR:
            code = struct.unpack("!H", first[2:4])[0] if len(first) >= 4 else 0
            msg = first[4:].split(b"\0", 1)[0].decode("utf-8", "replace")
            err = TftpError("服务器返回错误 %d：%s" % (code, msg or "未说明原因"))
            err.code = code                   # get() 靠它分辨「没这个文件」和别的错
            raise err

    # ---------- 取文件 ----------
    def get(self, remote, local, callback=None):
        """GET：服务器 -> 本地文件。callback(已收字节, 总字节或 0) 每块回调一次。"""
        try:
            self._get(remote, local, callback)
            return
        except TftpError as e:
            # 服务器说没这个文件，而文件名里有本机代码页之外的写法（中文之类）：
            # 对方也许是按 UTF-8 存名字的（Linux 上的 tftpd-hpa），换 UTF-8 再取一次
            non_ascii = remote != remote.encode("ascii", "ignore").decode("ascii")
            if not (getattr(e, "at_request", False) and getattr(e, "code", -1) in (0, 1)
                    and non_ascii and not self.encoding and not self._utf8_names):
                raise
        self._close(tell_server=False)
        self._utf8_names = True
        self._get(remote, local, callback)

    def _get(self, remote, local, callback=None):
        op, first = self._start(_RRQ, remote)
        if op not in (_OACK, _DATA):
            raise TftpError("服务器的应答不符合 TFTP 协议")
        ack0 = struct.pack("!HH", _ACK, 0)
        if op == _OACK:
            # RFC 2347：取文件的 OACK 由客户端回 ACK 0 来确认（放文件不是这样，见 put）
            self._sock.send(ack0)
            first = None                           # 接下来才是第一个数据块
        d = os.path.dirname(local)
        if d:
            os.makedirs(d, exist_ok=True)
        done = 0
        expect = 1
        last_ack = ack0                # 等下一块时超时要重发的包（RFC 1350：重发上一个包）
        f = None
        try:
            while True:
                if first is None:
                    first = self._recv(last_ack)
                self._err(first)
                if struct.unpack("!H", first[:2])[0] != _DATA:
                    first = None                   # 又来一个 OACK：再回一次 ACK 0
                    continue
                block = struct.unpack("!H", first[2:4])[0]
                payload = first[4:]
                first = None
                last = struct.pack("!HH", _ACK, block)
                if block != (expect & 0xFFFF):     # 重复的旧块：只回 ACK，不写
                    self._sock.send(last)
                    last_ack = last
                    continue
                if f is None:
                    # 第一块数据到了才碰本地文件。以前是先 open 再发请求，请求被拒
                    # （文件不存在之类）就把同名的旧文件清成了 0 字节
                    f = open(local, "wb")
                f.write(payload)
                done += len(payload)
                if callback:
                    callback(done, 0)
                self._sock.send(last)
                last_ack = last                    # 重传时重发的是最后一块的 ACK，不是 ACK 0
                if len(payload) < self.blksize:
                    break
                expect += 1
        except TftpError as e:
            if done == 0:
                e.at_request = True                # 一个字节都没收到：等于请求被拒
            raise
        finally:
            if f is not None:
                f.close()
        self._close(tell_server=False)

    # ---------- 放文件 ----------
    def put(self, local, remote, callback=None):
        """PUT：本地文件 -> 服务器。callback(已发字节, 总字节) 每块回调一次。"""
        total = os.path.getsize(local)
        op, first = self._start(_WRQ, remote)
        if op == _OACK:
            # RFC 2347：写请求的 OACK 由客户端接着发来的第一块 DATA 确认，不回 ACK 0
            # （只有读请求才用 ACK 0 确认）。多发这个 ACK 0，Tftpd64 这类严格的服务器会
            # 当成意外的包，回「错误 4：Illegal TFTP operation」，上传永远失败
            pass
        elif struct.unpack("!HH", first[:4]) != (_ACK, 0):
            # 服务器不理会选项：对写请求的应答直接就是 ACK 0
            raise TftpError("服务器的应答不符合 TFTP 协议")
        done = 0
        block = 1
        with open(local, "rb") as f:
            while True:
                payload = f.read(self.blksize)
                pkt = struct.pack("!HH", _DATA, block) + payload
                acked = False
                for _ in range(self.retries):
                    self._sock.send(pkt)
                    # 超时重传重发当前 DATA 块（RFC 1350：重发最后一个包），
                    # 和 GET 侧重发最后一块的 ACK 是同一课
                    resp = self._recv(pkt)
                    self._err(resp)
                    if struct.unpack("!HH", resp[:4]) == (_ACK, block):
                        acked = True
                        break
                    # 别的块号的 ACK：丢包重传后错位了，重发当前块
                if not acked:
                    raise TftpError("服务器没有确认第 %d 块，传输中止" % block)
                done += len(payload)
                if callback:
                    callback(done, total)
                if len(payload) < self.blksize:
                    break
                block = (block + 1) & 0xFFFF
        self._close(tell_server=False)


class TftpFs:
    """TFTP 的「文件接口」：只有 get / put（给传输队列用）。"""
    needs_dirs = False         # TFTP 没有目录可建，传输队列别去 stat/mkdir

    def __init__(self, host, port=69):
        self.client = TftpClient(host, port)

    def close(self):
        pass

    def stat(self, _path):
        raise OSError("TFTP 不支持查看文件属性")

    def get(self, remote, local, callback=None):
        try:
            self.client.get(remote, local, callback)
        except Exception:
            self.client._close()
            raise

    def put(self, local, remote, callback=None):
        try:
            self.client.put(local, remote, callback)
        except Exception:
            self.client._close()
            raise


class TftpSession(BaseSession):
    protocol = "tftp"

    def start(self, cols: int, rows: int):
        # UDP 无连接：会话一建立就是「已连接」，到真正传文件时才知道服务器在不在
        self._alive = True
        self.log_line("TFTP 会话已就绪：%s:%s（UDP，无连接、无认证、不能列目录）"
                      % (self.params.get("host"), self.params.get("port") or 69))
        self.log_line("在左边填远程文件名下载，或选本地文件上传；传输进度在右下角的传输队列里。")
        self.sig_state.emit("connected")

    def open_sftp(self):
        return TftpFs(self.params["host"], self.params.get("port") or 69)

    def close(self):
        self.closed_by_user = True
        self._alive = False
        self.log_line("会话已关闭")
        self.stop_log()
        self.sig_state.emit("closed")
