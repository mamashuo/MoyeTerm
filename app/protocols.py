# -*- coding: utf-8 -*-
"""协议元数据 + 会话地址的统一写法。

五种会话类型共用同一套记录（sessions.json 里的一条）：
  protocol: ssh（缺省）/ telnet / ftp / tftp / serial
  host, port, username, password_enc（DPAPI）…
  ssh 另有 ssh_compress
  ftp 另有 ftp_passive / ftp_tls / ftp_encoding
  telnet 另有 telnet_echo（auto / on / off）
  tftp 另有 tftp_dir（下载保存目录）
  serial：host 是串口名（COM3），port 是波特率（115200）——地址写出来就是 serial://COM3:115200；
          另有 serial_databits / serial_stopbits / serial_parity / serial_flow / serial_crlf / serial_echo
"""
import re

PROTOCOLS = [
    ("ssh", "SSH", "加密远程终端 + SFTP 文件浏览", 22, "root"),
    ("telnet", "Telnet", "明文远程终端（网络设备、老旧系统）", 23, ""),
    ("ftp", "FTP", "文件浏览、上传下载", 21, "anonymous"),
    ("tftp", "TFTP", "按文件名上传 / 下载（无目录、无认证）", 69, ""),
    ("serial", "串口", "本机串口终端（交换机 Console、开发板调试口）", 115200, ""),
]
INFO = {p: {"title": t, "desc": d, "port": port, "user": user}
        for p, t, d, port, user in PROTOCOLS}
KEYS = [p for p, *_ in PROTOCOLS]
# 本地终端不算一种「会话协议」：不进 PROTOCOLS（新建会话的对话框里没有这一页，
# 会话栏快速连接框也不认 local://），只在这里登记名字和图标——标签页、状态栏、
# 终端占位页都要用
INFO["local"] = {"title": "本地终端", "desc": "本机的 shell（PowerShell / CMD）", "port": 0, "user": ""}
TERMINALS = ("ssh", "telnet", "serial", "local")   # 右边是可输入的终端；其余两种右边是只读日志台

_GLYPH = {"ssh": "monitor", "telnet": "terminal", "serial": "plug", "ftp": "folder",
          "tftp": "repeat", "local": "local"}

# 串口帧格式（参考 MobaXterm 的 Advanced Serial settings）
SERIAL_DEFAULTS = {
    "serial_databits": 8,        # 5 / 6 / 7 / 8
    "serial_stopbits": 1,        # 1 / 1.5 / 2
    "serial_parity": "N",        # N 无 / E 偶 / O 奇 / M 标记 / S 空格
    "serial_flow": "none",       # none / xonxoff / rtscts
    "serial_crlf": False,        # 每行 LF 自动补 CR（设备只发 \n 时输出不成楼梯）
}
BAUD_RATES = [110, 300, 600, 1200, 2400, 4800, 9600, 14400, 19200, 28800, 38400, 57600,
              115200, 128000, 230400, 256000, 460800, 921600]


def serial_config(rec) -> dict:
    """会话记录（或连接参数）里的串口设置 -> 规范化的一组值，直接交给 pyserial。

    port 是串口名（COM3）；带 :// 的当成 pyserial 的网址原样交给它
    （loop:// 自环、socket:// 串口服务器、rfc2217:// 这类）。"""
    rec = rec or {}
    d = dict(SERIAL_DEFAULTS)
    for k in d:
        if rec.get(k) is not None:
            d[k] = rec[k]

    def pick(v, ok, default):
        try:
            v = type(default)(v)
        except (TypeError, ValueError):
            return default
        return v if ok(v) else default

    return {
        "port": str(rec.get("host") or "").strip(),
        "baud": pick(rec.get("port") or rec.get("serial_baud") or 115200,
                     lambda v: 50 <= v <= 4000000, 115200),
        "bytes": pick(d["serial_databits"], lambda v: v in (5, 6, 7, 8), 8),
        "stopbits": pick(d["serial_stopbits"], lambda v: v in (1.0, 1.5, 2.0), 1.0),
        "parity": pick(str(d["serial_parity"] or "N").strip().upper()[:1],
                       lambda v: v in "NEOMS", "N"),
        "flow": pick(str(d["serial_flow"] or "none").strip().lower(),
                     lambda v: v in ("none", "xonxoff", "rtscts"), "none"),
        "crlf": bool(d["serial_crlf"]),
    }


def of(rec) -> str:
    """记录（或连接参数）的协议；老的记录没有这个字段，一律当 SSH。"""
    p = (rec or {}).get("protocol") or "ssh"
    return p if p in INFO else "ssh"


def protocol_glyph(protocol) -> str:
    """协议在线性图标体系里的名字（标签页、会话栏、日志台的占位图共用）：
    显示器 = 终端 + 文件面板，>_ = 纯终端，文件夹 = 文件浏览，一来一回 = 按文件名取放，
    带提示符的显示器 = 本机 shell。"""
    return _GLYPH.get(of({"protocol": protocol}), "monitor")


def default_port(protocol) -> int:
    return INFO[of({"protocol": protocol})]["port"]


def default_user(protocol) -> str:
    return INFO[of({"protocol": protocol})]["user"]


def url(protocol, user, host, port) -> str:
    """会话地址：ssh://user@host:22 / ftp://user@host:21 / telnet://host:23 / tftp://host:69
    / serial://COM3:115200（串口的「端口」位写的是波特率）
    FTP 的匿名账号照惯例不写出来：ftp://host:21"""
    if protocol == "ftp":
        if user and user != "anonymous":
            return "ftp://%s@%s:%s" % (user, host, port)
        return "ftp://%s:%s" % (host, port)
    if protocol == "ssh":
        return "ssh://%s@%s:%s" % (user or default_user(protocol), host, port)
    if protocol == "serial" and "://" in host:
        return "serial://" + host              # pyserial 的网址（loop:// 自环、socket:// 串口服务器）
    return "%s://%s:%s" % (protocol, host, port)


def url_of(rec) -> str:
    """由会话记录（或连接参数）生成地址。"""
    rec = rec or {}
    p = of(rec)
    return url(p, rec.get("username"), rec.get("host"), rec.get("port") or default_port(p))


def label_of(rec) -> str:
    """会话栏副标题 / 状态栏 / 「已打开」判断用的那一行字。
    SSH 保持老样子 user@host:port；别的协议带上 scheme，一眼看得出是什么连接。"""
    rec = rec or {}
    p = of(rec)
    if p == "local":
        return "本地终端"                  # 没有主机，状态栏 / 标签提示里就写这个
    if p == "ssh":
        return "%s@%s:%s" % (rec.get("username") or default_user(p), rec.get("host"),
                             rec.get("port") or default_port(p))
    return url_of(rec)


def parse_quick(s: str):
    """解析会话栏的快速连接框。

    支持的写法：
      host / host:port / user@host / user@host:port          -> SSH
      ssh://user@host:port   telnet://host:port
      ftp://user@host:port   ftp://user:密码@host:port       tftp://host:port
      COM3 / COM3:9600 / serial://COM3:115200               -> 串口（默认 115200）
    返回 (会话记录, 运行时口令字典)；解析失败返回 None。"""
    s = (s or "").strip()
    if not s or any(c.isspace() for c in s):
        return None
    proto = "ssh"
    if "://" in s:
        scheme, _, s = s.partition("://")
        scheme = scheme.lower()
        if scheme not in KEYS:
            return None
        proto = scheme
        if "/" in s:                      # 只取 authority，后面的路径不要
            s = s.split("/", 1)[0]
    elif re.match(r"^COM\d+(?::\d+)?$", s, re.IGNORECASE):
        proto = "serial"                  # 光写一个 COM 口也是串口
        s = s.upper()
    user, pw = "", ""
    if "@" in s:
        cred, _, s = s.rpartition("@")
        if ":" in cred:
            user, _, pw = cred.partition(":")
        else:
            user = cred
    host, port = s, default_port(proto)
    m6 = re.match(r"^\[([^\]]+)\](?::(\d+))?$", s)      # [IPv6]:端口
    if m6:
        host, port = m6.group(1), int(m6.group(2) or default_port(proto))
    elif s.count(":") == 1:
        h, _, p = s.partition(":")
        if p.isdigit():
            host, port = h, int(p)
    host = host.strip("[]")
    if not host:
        return None
    if proto == "serial":
        host = host.upper()               # 串口名不分大小写，统一写成 COM3
    if proto == "tftp" and (user or pw):
        return None                      # TFTP 没有账号
    rec = {"name": host, "protocol": proto, "host": host, "port": port,
           "username": user or default_user(proto), "id": None}
    if proto == "ssh":
        rec["auth"] = "password"
    elif proto == "serial":
        rec.update(SERIAL_DEFAULTS)
    runtime = {}
    if pw and proto in ("ssh", "ftp"):
        runtime["password"] = pw
    return rec, runtime
