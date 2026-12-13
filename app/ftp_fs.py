# -*- coding: utf-8 -*-
"""FTP：文件适配器 + 会话。

FtpFs 把 ftplib.FTP 包装成 SFTP 那套方法（listdir_attr / stat / mkdir / rename /
get / put …），所以文件浏览器和传输队列不用为 FTP 分叉。列目录优先用 MLSD
（结构化、不依赖语言），服务器不支持时退回 LIST 并解析常见的几种格式。
"""
import calendar
import errno
import ftplib
import os
import posixpath
import re
import socket
import ssl
import stat as statmod
import threading
import time
from contextlib import contextmanager

import paramiko

from .sessions import BaseSession

_MONTHS = {m: i for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
# 第三段日期只认「时刻 / 年份 / 时区」：不然文件名的第一个词会被当成年份吃掉。
# 属主后面的组可有可无（有的服务器只列属主），没有它时让正则回溯到「属主 + 大小」
_RX_UNIX = re.compile(
    r"^(?P<mode>[-dlbcps][rwxsStTX-]{9}[.+]?)(?:\s+\d+)?\s+(?P<owner>\S+)(?:\s+(?P<group>\S+))?\s+"
    r"(?P<size>\d+)\s+"
    r"(?P<d1>\S+)\s+(?P<d2>\S+)"
    r"(?:\s+(?P<d3>\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?|\d{4}|[+-]\d{2}:?\d{2}))?\s+(?P<name>.*)$")
_RX_WIN = re.compile(
    r"^(?P<date>\d\d-\d\d-\d\d)\s+(?P<time>\d\d:\d\d\s?[AP]M)\s+(?P<dir><DIR>)?\s*"
    r"(?P<size>\d+)?\s(?P<name>.*)$", re.IGNORECASE)
# 权限串里每个字符对应的位（三组 rwx 各占 4 / 2 / 1）
_BIT = {"r": 4, "w": 2, "x": 1, "X": 1, "s": 1, "t": 1, "S": 0, "T": 0, "-": 0}
_TYPE_BITS = {"d": statmod.S_IFDIR, "l": statmod.S_IFLNK, "c": statmod.S_IFCHR,
              "b": statmod.S_IFBLK, "p": statmod.S_IFIFO, "s": statmod.S_IFSOCK,
              "-": statmod.S_IFREG}
# 连接类故障：换一条连接重试一次；服务器明确拒绝（5xx）不重试。
# 注意 ftplib.all_errors 本身是元组，要摊开再并进来（嵌在 except 里用到时才报 TypeError）
_DEAD = (ftplib.error_temp, ftplib.error_proto, EOFError, OSError)
_NET_ERRORS = (socket.error, EOFError) + tuple(ftplib.all_errors)


def _attr(name, is_dir, size=0, mtime=0, link=False, mode=None, owner=None, group=None):
    """一条文件记录。mode 给了（LIST / MLSD 里带出来的真实权限位）就用它；没给就按类型
    补一个够用的假权限位，并记上 mode_real=False——文件面板据此不把假权限当真显示。"""
    a = paramiko.SFTPAttributes()
    a.filename = name
    if mode:
        a.st_mode = mode
        a.mode_real = True
    elif link:
        a.st_mode = statmod.S_IFLNK | 0o777
        a.mode_real = False
    elif is_dir:
        a.st_mode = statmod.S_IFDIR | 0o755
        a.mode_real = False
    else:
        a.st_mode = statmod.S_IFREG | 0o644
        a.mode_real = False
    a.st_size = int(size or 0)
    a.st_mtime = float(mtime or 0)
    a.st_atime = float(mtime or 0)
    if owner:
        a.owner = str(owner)
    if group:
        a.group = str(group)
    return a


def _mode_from_str(s):
    """LIST 行开头的权限串（drwxr-xr-x，可带 ACL 的 + 或 SELinux 的 .）-> 数字权限位；
    认不出来返回 None。"""
    s = s[:10]
    if len(s) < 10 or s[0] not in _TYPE_BITS or any(ch not in _BIT for ch in s[1:]):
        return None
    mode = _TYPE_BITS[s[0]]
    for i, ch in enumerate(s[1:]):
        shift = 6 - 3 * (i // 3)
        if ch in "sS" and i == 2:
            mode |= statmod.S_ISUID
        elif ch in "sS" and i == 5:
            mode |= statmod.S_ISGID
        elif ch in "tT" and i == 8:
            mode |= statmod.S_ISVTX
        mode |= _BIT[ch] << shift
    return mode


def _unix_facts(line):
    """UNIX 风格的 LIST 行里的 (权限位, 属主, 组)；不是这种格式或没有的项是 None。"""
    m = _RX_UNIX.match(line)
    if m is None:
        return None, None, None
    return _mode_from_str(m.group("mode")), m.group("owner"), m.group("group")


def _year_time(mon, day, hh, mm):
    now = time.localtime()
    try:
        t = time.mktime((now.tm_year, mon, day, hh, mm, 0, 0, 0, -1))
    except (OverflowError, ValueError):
        return 0
    if t > time.time() + 6 * 3600:         # 「未来的时间」= 上一年的
        try:
            t = time.mktime((now.tm_year - 1, mon, day, hh, mm, 0, 0, 0, -1))
        except (OverflowError, ValueError):
            return 0
    return t


def _parse_list_line(line):
    """LIST 的一行 -> (名称, 是否目录, 大小, 修改时间)；认不出来返回 None。"""
    line = line.rstrip("\r\n")
    if not line or line.lower().startswith("total "):
        return None
    m = _RX_WIN.match(line)
    if m:
        mm, dd, yy = (int(x) for x in m.group("date").split("-"))
        yy += 2000 if yy < 70 else 1900
        hh, mi = m.group("time").split(":")
        hh = int(hh) % 12 + (12 if m.group("time").upper().endswith("PM") else 0)
        mi = int(mi[:2])        # "15AM" / "15 PM"：分钟里带着 AM/PM 后缀，先剥掉再转
        try:
            t = time.mktime((yy, mm, dd, hh, mi, 0, 0, 0, -1))
        except (OverflowError, ValueError):
            t = 0
        return m.group("name"), bool(m.group("dir")), int(m.group("size") or 0), t
    m = _RX_UNIX.match(line)
    if m:
        mode = m.group("mode")
        name = m.group("name")
        if mode[0] == "l" and " -> " in name:      # 符号链接：名字在箭头左边
            name = name.split(" -> ", 1)[0]
        d1, d2, d3 = m.group("d1"), m.group("d2"), m.group("d3")
        t = 0
        try:
            if re.fullmatch(r"\d{4}-\d\d-\d\d", d1) and ":" in d2:
                yy, mo, dd = (int(x) for x in d1.split("-"))
                hh, mi = (int(x) for x in d2.split(":")[:2])
                t = time.mktime((yy, mo, dd, hh, mi, 0, 0, 0, -1))
            elif d1[:3].lower() in _MONTHS:
                mo, dd = _MONTHS[d1[:3].lower()], int(d2)
                if ":" in d3:
                    hh, mi = (int(x) for x in d3.split(":")[:2])
                    t = _year_time(mo, dd, hh, mi)
                else:
                    t = time.mktime((int(d3), mo, dd, 0, 0, 0, 0, 0, -1))
        except (ValueError, OverflowError):
            t = 0
        return name, mode[0] == "d", int(m.group("size")), t, mode[0] == "l"
    return None


def _mdtm(s):
    """MDTM / MLSD modify 的 UTC 时间串（YYYYMMDDHHMMSS[.sss]）-> 本地时间戳。"""
    s = (s or "").strip()
    if len(s) < 14 or not s[:14].isdigit():
        return 0
    try:
        return calendar.timegm((int(s[0:4]), int(s[4:6]), int(s[6:8]),
                                int(s[8:10]), int(s[10:12]), int(s[12:14])))
    except (ValueError, OverflowError):
        return 0


def _size(ftp, path):
    """SIZE：先切到二进制。服务器处在 ASCII 模式（列过目录之后）时很多服务器会拒绝
    SIZE，而 ftplib 的 size() 自己不切模式。取不到返回 0。"""
    try:
        ftp.voidcmd("TYPE I")
        return int(ftp.size(path))
    except (ftplib.error_perm, ftplib.error_proto, ftplib.error_temp, TypeError, ValueError):
        return 0


class FtpFs:
    """给文件浏览器 / 传输队列用的远端文件接口（方法名与 SFTP 对齐）。

    own=True：这是传输任务专用的独立连接，close() 时断开，断了也不重连。"""

    def __init__(self, ftp, session=None, own=False):
        self._ftp = ftp
        self.session = session
        self.own = own
        # FTP 的控制连接不能并发用（ftplib 自己不加锁）：快速连点目录时几个线程各发各的
        # 命令会把这条连接搞乱，所以同一条连接上的操作一律串行
        self._mutex = threading.Lock() if (own or session is None) else session._fs_lock

    @property
    def ftp(self):
        if self.own or self.session is None:
            return self._ftp
        return self.session._ftp          # 浏览连接可能被会话重连过

    def close(self):
        if self.own:
            try:
                self._ftp.quit()
            except Exception:
                try:
                    self._ftp.close()
                except Exception:
                    pass

    def _run(self, fn):
        """fn(ftp)：连接类故障（超时、4xx、掉线）时让会话换一条连接重试一次。
        服务器明确拒绝（5xx）不重试，直接转成 OSError 报给界面。"""
        with self._mutex:
            f = self.ftp
            if f is None or f.file is None:
                raise IOError(errno.ENOTCONN, "会话未连接")
            try:
                return fn(self.ftp)
            except ftplib.error_perm as e:
                raise IOError(errno.ENOENT if str(e).startswith("550") else errno.EIO, str(e))
            except _DEAD as e:
                if self.own or self.session is None or not self.session.is_connected:
                    raise IOError(errno.EIO, "连接中断：%s" % e)
            except (AttributeError, ValueError):
                # 列到一半会话被关了（quit() 把连接对象清空，或者整个对象已经换成 None）：
                # 报「会话未连接」，别把 'NoneType' has no attribute 'readline' 这种原样甩出来
                f = self.ftp
                if f is None or f.file is None or f.sock is None:
                    raise IOError(errno.ENOTCONN, "会话未连接")
                raise
            self.session.reopen()
            try:
                return fn(self.ftp)
            except ftplib.error_perm as e:
                raise IOError(errno.ENOENT if str(e).startswith("550") else errno.EIO, str(e))
            except _DEAD as e:
                raise IOError(errno.EIO, "连接中断：%s" % e)

    # ---------- 目录 ----------
    def normalize(self, _path="."):
        return self._run(lambda f: f.pwd()) or "/"

    def pwd(self):
        return self._run(lambda f: f.pwd()) or "/"

    def listdir_iter(self, path):
        return iter(self.listdir_attr(path))

    def listdir(self, path):
        return [a.filename for a in self.listdir_attr(path)]

    def listdir_attr(self, path):
        return self._run(lambda f: self._listing(f, path))

    @staticmethod
    def _listing(ftp, path):
        try:
            return FtpFs._mlsd(ftp, path)
        except ftplib.error_perm as e:
            if str(e).startswith("550"):
                raise IOError(errno.ENOENT, str(e))       # 目录不存在
        except (ftplib.error_proto, ftplib.error_temp):
            pass                                          # 不支持 MLSD：退回 LIST
        return FtpFs._list(ftp, path)

    @staticmethod
    def _mlsd(ftp, path):
        out = []
        for name, facts in ftp.mlsd(path):
            if name in (".", ".."):
                continue
            typ = facts.get("type", "")
            if typ in ("cdir", "pdir"):
                continue
            try:
                size = int(facts.get("size") or 0)
            except ValueError:
                size = 0
            # UNIX 扩展事实（vsftpd / proftpd 等会给）：真实的权限位和属主 / 组
            raw = str(facts.get("unix.mode") or "")
            mode = int(raw, 8) if raw.isascii() and raw.isdigit() else None
            if mode is not None and not mode & 0o170000:
                # 只给了后三位八进制（644 / 755）：文件类型从 type 事实里补
                mode |= (statmod.S_IFLNK if typ.endswith("slink")
                         else statmod.S_IFDIR if typ == "dir" else statmod.S_IFREG)
            out.append(_attr(name, typ == "dir", size, _mdtm(facts.get("modify", "")),
                             link=typ.endswith("slink"), mode=mode,
                             owner=facts.get("unix.owner") or facts.get("unix.uid"),
                             group=facts.get("unix.group") or facts.get("unix.gid")))
        return out

    @staticmethod
    def _list(ftp, path):
        """LIST 兜底。先进目录再列（不带参数）：带参数的 LIST 在有的服务器上列出来的
        是目录自己那一行而不是里面的内容。列完把目录切回去。"""
        lines = []
        try:
            pwd = ftp.pwd()
        except Exception:
            pwd = None
        ftp.cwd(path)
        try:
            ftp.retrlines("LIST", lines.append)
        finally:
            if pwd:
                try:
                    ftp.cwd(pwd)
                except Exception:
                    pass
        out = []
        for ln in lines:
            r = _parse_list_line(ln)
            if r is None:
                continue
            if len(r) == 5:
                name, is_dir, size, mtime, link = r
            else:
                name, is_dir, size, mtime = r
                link = False
            if name in (".", ".."):
                continue
            mode, owner, group = _unix_facts(ln)
            out.append(_attr(name, is_dir, size, mtime, link=link, mode=mode,
                             owner=owner, group=group))
        return out

    def cwd(self, path):
        self._run(lambda f: f.cwd(path))

    def stat(self, path):
        """FTP 没有 stat：先试能不能进去（目录），再试 SIZE + MDTM（文件）。"""
        return self._run(lambda f: FtpFs._stat(f, path))

    @staticmethod
    def _stat(ftp, path):
        try:
            pwd = ftp.pwd()
        except Exception:
            pwd = None
        try:
            ftp.cwd(path)
            if pwd:
                ftp.cwd(pwd)
            return _attr(posixpath.basename(path.rstrip("/")) or path, True)
        except ftplib.error_perm:
            if pwd:
                try:
                    ftp.cwd(pwd)
                except Exception:
                    pass
        size, mtime, ok = _size(ftp, path), 0, False
        if size:
            ok = True
        try:
            mtime = _mdtm(ftp.sendcmd("MDTM " + path)[4:].strip())
            ok = True
        except ftplib.error_perm:
            pass
        if not ok:
            raise IOError(errno.ENOENT, "No such file or directory: %s" % path)
        return _attr(posixpath.basename(path), False, size, mtime)

    def mkdir(self, path):
        self._run(lambda f: f.mkd(path))

    def rename(self, a, b):
        self._run(lambda f: f.rename(a, b))

    def remove(self, path):
        self._run(lambda f: f.delete(path))

    unlink = remove

    def rmdir(self, path):
        self._run(lambda f: f.rmd(path))

    # ---------- 传输 ----------
    # get / put 跑在传输任务自己的连接上：出错原样抛出，传输队列显示服务器的原话
    def get(self, remote, local, callback=None):
        total = _size(self.ftp, remote)
        state = {"n": 0}

        def write(data):
            f.write(data)
            state["n"] += len(data)
            if callback:
                callback(state["n"], total)

        with open(local, "wb") as f:
            self.ftp.retrbinary("RETR " + remote, write, 32768)
        if callback and state["n"] == 0:
            callback(0, 0)

    def put(self, local, remote, callback=None):
        total = os.path.getsize(local)
        state = {"n": 0}

        def chunk(data):
            state["n"] += len(data)
            if callback:
                callback(state["n"], total)

        with open(local, "rb") as f:
            self.ftp.storbinary("STOR " + remote, f, 32768, callback=chunk)
        if callback and state["n"] == 0:
            callback(0, 0)


class _ImplicitTLS(ftplib.FTP_TLS):
    """FTPS 隐式模式（惯例跑在 990 端口）：TCP 一连上就是 TLS，没有 AUTH TLS 这一步，
    连欢迎语都是在 TLS 里面说的——所以不能先按明文去读欢迎语。"""

    def connect(self, host="", port=0, timeout=-999, source_address=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.sock = socket.create_connection((host, port), timeout, source_address)
        self.af = self.sock.family
        self.sock = self.context.wrap_socket(self.sock, server_hostname=host)
        self.file = self.sock.makefile("r", encoding=self.encoding)
        self.welcome = self.getresp()
        return self.welcome


class FtpSession(BaseSession):
    protocol = "ftp"

    def __init__(self, params: dict):
        super().__init__(params)
        self._ftp = None
        self._fs_lock = threading.Lock()     # 浏览连接串行用（见 FtpFs._run）

    def start(self, cols: int, rows: int):
        with self._lock:
            self._gen += 1
            gen = self._gen
        threading.Thread(target=self._connect_worker, args=(gen,), daemon=True).start()

    def _open(self):
        p = self.params
        enc = (p.get("encoding") or "utf-8").strip().lower() or "utf-8"
        host, port = p["host"], int(p.get("port") or 21)
        user, pw = p.get("username") or "anonymous", p.get("password") or ""
        ftp = None
        try:
            if p.get("tls") and port == 990:
                ftp = _ImplicitTLS(encoding=enc)        # 隐式 FTPS：一连上就是 TLS
                ftp.connect(host, port, timeout=20)
                ftp.login(user, pw)
            elif p.get("tls"):
                ftp = ftplib.FTP_TLS(encoding=enc)      # 显式 FTPS：明文连上后 AUTH TLS
                ftp.connect(host, port, timeout=20)
                try:
                    ftp.auth()
                except ftplib.error_perm as e:
                    raise ftplib.error_perm(
                        "AUTH TLS 被拒（%s）——服务器可能不支持 FTPS，取消勾选再试" % e)
                ftp.login(user, pw)
            else:
                ftp = ftplib.FTP(encoding=enc)
                ftp.connect(host, port, timeout=20)
                ftp.login(user, pw)
            if p.get("tls"):
                ftp.prot_p()                            # 数据连接也加密
        except BaseException:
            if ftp is not None:                         # 没登录成功的连接别留着
                try:
                    ftp.close()
                except Exception:
                    pass
            raise
        ftp.set_pasv(bool(p.get("passive", True)))
        return ftp

    def _connect_worker(self, gen):
        try:
            ftp = self._open()
        except ftplib.error_perm as e:
            if gen == self._gen:
                self.sig_error.emit("FTP 登录被拒绝：%s" % e)
        except ssl.SSLError as e:
            if gen == self._gen:
                self.sig_error.emit("FTPS 握手失败：%s（服务器不支持 FTPS 就取消勾选）" % e)
        except _NET_ERRORS as e:
            if gen == self._gen:
                self.sig_error.emit("FTP 连接失败：%s（检查主机/端口/防火墙）%s" % (
                    e, "；服务器若要 TLS 请勾选「FTPS」" if not self.params.get("tls") else ""))
        except Exception as e:
            if gen == self._gen:
                self.sig_error.emit("FTP 连接失败：%s" % e)
        else:
            # 认下连接（检查是否已被作废 + 赋值）与 close() 的作废在同一把锁里做，
            # 两边不能交错：不然连接进行中关标签，worker 照旧把新连接写回来，
            # 已登录的连接没人再关，界面还从「已断开」翻回「已连接」
            # （ssh_session / telnet / serial 都有这把锁，FTP 漏了）
            with self._lock:
                stale = gen != self._gen
                if not stale:
                    self._ftp = ftp
                    self._alive = True
            if stale:
                # 这一次尝试已经作废：结果不留（不留一条没人看的连接），信号也不发
                try:
                    ftp.close()
                except Exception:
                    pass
                return
            for ln in (ftp.getwelcome() or "").splitlines():
                self.log_line(ln)
            self.log_line("-- 被动模式：%s · 服务器编码：%s%s" % (
                "开" if self.params.get("passive", True) else "关（主动模式）",
                self.params.get("encoding") or "utf-8",
                " · FTPS" if self.params.get("tls") else ""))
            self.sig_state.emit("connected")
            return
        if gen == self._gen:
            self.sig_state.emit("closed")

    @property
    def is_connected(self):
        return self._alive and self._ftp is not None

    def reopen(self):
        """浏览连接断了：换一条新的，旧的丢掉（在工作线程里调用，失败把异常抛给调用方）。
        整个会话断开后的手动重连走 BaseSession.reconnect，不是这个。"""
        with self._lock:
            gen = self._gen
        ftp = self._open()                     # 网络往返在锁外，别把 close() 挡在外面
        with self._lock:
            if gen != self._gen:
                # 换连接的过程中会话被关了/重连过：这条新连接没人认，挂上去就成泄漏
                stale, old = ftp, None
            else:
                stale = None
                old, self._ftp = self._ftp, ftp
        if stale is not None:
            try:
                stale.close()
            except Exception:
                pass
            raise OSError("会话已关闭")
        if old is not None:
            try:
                old.close()
            except Exception:
                pass
        self.log_line("-- 重新连接服务器")

    @contextmanager
    def browse_sftp(self):
        if not self.is_connected:
            raise OSError("会话未连接")
        yield FtpFs(self._ftp, self)

    def open_sftp(self):
        """传输任务用：每次一条独立连接（FTP 的控制连接不能并发用）。"""
        if not self._alive:
            raise OSError("会话未连接")
        return FtpFs(self._open(), None, own=True)

    def close(self):
        self.closed_by_user = True
        with self._lock:
            self._gen += 1               # 进行中的连接尝试作废；closed 由这里自己发
            self._alive = False
            ftp, self._ftp = self._ftp, None
        if ftp is not None:              # quit 是网络往返，放锁外：worker 还能照常交接
            try:
                ftp.quit()
            except Exception:
                try:
                    ftp.close()
                except Exception:
                    pass
        self.stop_log()
        self.sig_state.emit("closed")
