# -*- coding: utf-8 -*-
"""串口会话（pyserial）：串口收到的字节交给终端，终端的按键写回串口。

帧格式（波特率 / 数据位 / 停止位 / 校验 / 流控）参考 MobaXterm 的串口会话设置。
没有自动登录，也没有远端资源监控；断开后照样手动重连（R）。
串口名带 :// 的（loop:// 自环、socket:// 串口服务器、rfc2217://）原样交给 pyserial。"""
import re
import threading

from PySide6.QtCore import Signal

from .sessions import BaseSession, safe_emit

try:
    import serial
    from serial.tools import list_ports
except ImportError:            # 没装 pyserial：协议还在，连接的时候把话说明白
    serial = None
    list_ports = None


def _fmt_exc(e) -> str:
    msg = str(e) or e.__class__.__name__
    return msg[:400]


def available_ports():
    """本机现在的串口：[(口名, 描述), …]。没装 pyserial 或者枚举失败都给空表。"""
    if list_ports is None:
        return []
    try:
        return [(p.device, p.description or "") for p in list_ports.comports()]
    except Exception:
        return []


def _why_not(e) -> str:
    """打不开串口的原因说成人话。POSIX 上 pyserial 把系统错误码放在异常的 errno 里，
    Windows 上是整个塞进文字里（…FileNotFoundError(2, '系统找不到指定的文件。', …)）。"""
    text = str(e) or e.__class__.__name__
    code = getattr(e, "errno", None)
    if code is None:
        m = re.search(r"Error\((\d+),", text)
        code = int(m.group(1)) if m else None
    if code == 2:
        return "系统里没有这个串口（设备没插，或者驱动没装）"
    if code in (5, 13, 32):
        return "这个串口被别的程序占用了"
    # 别的：去掉「could not open port 'COMx': 」这层包装，只留系统的原话
    m = re.search(r"Error\(\d+,\s*'([^']*)'", text) or re.match(r"^\s*could not open port '.*?':\s*(.*)$", text)
    return (m.group(1) if m else text)[:400]


class SerialSession(BaseSession):
    protocol = "serial"
    sig_local_echo = Signal(bool)    # 本地回显开关变了（终端照着画）

    def __init__(self, params: dict):
        super().__init__(params)
        self.ser = None
        self._connecting = False     # 有一次打开串口的尝试还在进行
        self._wlock = threading.Lock()
        self._echo_on = None

    def start(self, cols: int, rows: int):
        # 串口没有「终端尺寸」一说，cols / rows 用不上，接口保持一致
        self._gen += 1
        self._connecting = True
        threading.Thread(target=self._connect_worker, args=(self._gen,), daemon=True).start()

    def _connect_worker(self, gen):
        cfg = self.params.get("serial") or {}
        name = cfg.get("port") or self.params.get("host") or ""
        ser = None
        try:
            if serial is None:
                raise RuntimeError("这个 MoyeTerm 没有带 pyserial，用不了串口")
            if not name:
                raise RuntimeError("没有选串口")
            kw = dict(baudrate=int(cfg.get("baud") or 115200), bytesize=cfg.get("bytes", 8),
                      stopbits=cfg.get("stopbits", 1), parity=cfg.get("parity", "N"),
                      timeout=0.2, write_timeout=5,
                      xonxoff=cfg.get("flow") == "xonxoff", rtscts=cfg.get("flow") == "rtscts")
            ser = (serial.serial_for_url(name, **kw) if "://" in name
                   else serial.Serial(port=name, **kw))
            # 认下这次连接 + 清「连接中」标志在同一把锁里做（道理同 ssh_session._connect_worker）
            with self._lock:
                stale = gen != self._gen
                if not stale:
                    self.ser = ser
                    self._alive = True
                    self._connecting = False
            if stale:
                return                  # 这一次尝试已经作废（连接过程中被关掉或重连过）
            safe_emit(self.sig_state, "connected")
            self._sync_echo()
            self._read_loop(ser)
        except Exception as e:
            self._connect_failed(gen, "打不开串口 %s：%s" % (name, _why_not(e)))
        finally:
            if gen == self._gen:
                # 只动自己这一代的：新一代（重连后的）已经连上的话不能把它掐掉
                self._alive = False
                if self.ser is ser:
                    self.ser = None
            if ser is not None:
                try:
                    ser.close()
                except Exception:
                    pass
            if gen == self._gen:
                safe_emit(self.sig_state, "closed")

    def _connect_failed(self, gen, msg):
        # 只动自己这一代的：已经被重连过的话，「连接中」是新一代的，不能替它清
        if gen == self._gen:
            self._connecting = False
            safe_emit(self.sig_error, msg)

    def _read_loop(self, ser):
        # 只认传进来的这个串口对象：会话被关（ser 置空）或者重连（换了新对象）就退出
        while self._alive and self.ser is ser:
            try:
                data = ser.read(4096)          # timeout 0.2s：没数据就空转一圈
            except Exception as e:
                if self._alive and self.ser is ser:
                    self.last_error = "串口读取出错：%s" % _fmt_exc(e)
                break
            if not data:
                continue
            self.rx_total += len(data)
            fh = self._log_fh
            if fh is not None:
                try:
                    fh.write(data)
                    fh.flush()
                except Exception:
                    pass
            safe_emit(self.sig_data, data)

    # ---------- 本地回显 ----------
    # 串口设备一般自己回显（getty / U-Boot 都回），所以默认不自己画；
    # 碰上不回显的设备，在终端右键菜单里打开「本地回显」
    def local_echo(self) -> bool:
        return (self.params.get("echo") or "off") == "on"

    def set_echo(self, mode: str):
        self.params["echo"] = "on" if mode == "on" else "off"
        self._sync_echo()

    def _sync_echo(self):
        on = self.local_echo()
        if on != self._echo_on:
            self._echo_on = on
            safe_emit(self.sig_local_echo, on)

    # ---------- 终端接口 ----------
    def write(self, data: bytes):
        ser = self.ser
        if ser is None or not self._alive:
            return
        try:
            with self._wlock:
                ser.write(data)
        except Exception:
            pass                    # 设备拔了：读线程会发现并收尾，这里不用再报

    def close(self):
        self.closed_by_user = True
        with self._lock:
            # 还有打开串口的尝试在进行：这次尝试作废，closed 由这里发（道理同 telnet.close）
            stale_attempt = self._connecting
            if stale_attempt:
                self._gen += 1
                self._connecting = False
            ser, self.ser = self.ser, None
        self._alive = False
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
        self.stop_log()
        if stale_attempt:
            self.sig_state.emit("closed")
