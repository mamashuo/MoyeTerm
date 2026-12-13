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
    def __init__(self, host, port=69, blksize=1428, timeout=3.0, retries=5):
        self.host = host
        self.port = int(port or 69)
        self.blksize = max(8, min(65464, int(blksize)))
        self.timeout = float(timeout)
        self.retries = int(retries)
        self._sock = None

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

    def _start(self, opcode, name):
        """发 RRQ / WRQ，带回 blksize 选项。返回 (第一包的 opcode, 协商后的块大小)。"""
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(self.timeout)
        self._sock = s
        pkt = (struct.pack("!H", opcode) + name.replace("\\", "/").encode("utf-8")
               + b"\0octet\0blksize\0" + str(self.blksize).encode("ascii") + b"\0")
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
        op = struct.unpack("!H", first[:2])[0]
        if op == _OACK:
            opts = _split_nulls(first[2:])
            for i in range(0, len(opts) - 1, 2):
                if opts[i].lower() == "blksize":
                    try:
                        self.blksize = max(8, min(65464, int(opts[i + 1])))
                    except ValueError:
                        pass
        return op, first

    @staticmethod
    def _err(first):
        if struct.unpack("!H", first[:2])[0] == _ERROR:
            code = struct.unpack("!H", first[2:4])[0] if len(first) >= 4 else 0
            msg = first[4:].split(b"\0", 1)[0].decode("utf-8", "replace")
            raise TftpError("服务器返回错误 %d：%s" % (code, msg or "未说明原因"))

    # ---------- 取文件 ----------
    def get(self, remote, local, callback=None):
        """GET：服务器 -> 本地文件。callback(已收字节, 总字节或 0) 每块回调一次。"""
        op, first = self._start(_RRQ, remote)
        ack0 = struct.pack("!HH", _ACK, 0)
        if op == _OACK:
            self._sock.send(ack0)
            first = None                           # 接下来才是第一个数据块
        d = os.path.dirname(local)
        if d:
            os.makedirs(d, exist_ok=True)
        done = 0
        expect = 1
        last_ack = ack0                # 等下一块时超时要重发的包（RFC 1350：重发上一个包）
        with open(local, "wb") as f:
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
                f.write(payload)
                done += len(payload)
                if callback:
                    callback(done, 0)
                self._sock.send(last)
                last_ack = last                    # 重传时重发的是最后一块的 ACK，不是 ACK 0
                if len(payload) < self.blksize:
                    break
                expect += 1
        self._close(tell_server=False)

    # ---------- 放文件 ----------
    def put(self, local, remote, callback=None):
        """PUT：本地文件 -> 服务器。callback(已发字节, 总字节) 每块回调一次。"""
        total = os.path.getsize(local)
        op, first = self._start(_WRQ, remote)
        if op == _OACK:
            # RFC 2348：WRQ → OACK → 客户端 ACK 0 → 客户端直接发 DATA 1。服务器收到
            # DATA 1 之前不会再发任何包——在这等一个不存在的「ACK 0 应答」只会超时失败
            self._sock.send(struct.pack("!HH", _ACK, 0))
        else:
            # 服务器不理会选项：应答直接就是 ACK 0
            self._err(first)
            if len(first) < 4 or struct.unpack("!HH", first[:4]) != (_ACK, 0):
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
