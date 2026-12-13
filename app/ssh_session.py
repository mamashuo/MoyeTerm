# -*- coding: utf-8 -*-
"""SSH 会话核心：paramiko 连接、shell 通道读写、保活、日志、异步任务助手。"""
import errno
import os
import re
import socket
import threading
import traceback
from contextlib import contextmanager

import paramiko
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from . import session_store
from .sessions import safe_emit

_DBG = bool(os.environ.get("MOYETERM_DBG") or os.environ.get("MOBALITE_DBG"))

# 远端资源采样脚本：独立 exec 通道，每秒输出一行
#   cpu=NN rx=NN tx=NN [conns=NN] [mem=NN] [up=NN]
# CPU / 网速每秒；连接数每 5 秒、内存每 10 秒、开机时长每 60 秒才重新采样并带出一次。
# 磁盘占用不在这里采：要在状态栏点「磁盘」才跑一次 df（见 refresh_disk）。
# 全部读 /proc，纯 POSIX sh + awk，不需要远端装任何东西。
# 每轮睡到下一个整秒边界，循环周期正好 1 秒，按轮数取模才等于按时间（否则每轮多出
# 采样本身的几十毫秒，10 轮就漂成 10.4 秒）。远端 sleep 不认小数时退回整数秒。
_STATS_SCRIPT = r"""
pu=0;pi=1;du=0;dt=1;rx0=0;tx0=0;f=1;n=0
while :; do
  n=$((n+1))
  set -- $(awk '/^cpu /{print $2+$3+$4+$7+$8+$9, $5+$6}' /proc/stat 2>/dev/null); u=${1:-0}; i=${2:-1}
  set -- $(awk -F: '/:/{n=$1;gsub(/ /,"",n);if(n!="lo"){split($2,b," ");rx+=b[1];tx+=b[9]}}END{print rx+0,tx+0}' /proc/net/dev 2>/dev/null); rx=${1:-0}; tx=${2:-0}
  if [ "$f" = 1 ]; then f=0; du=0; dt=1; drx=0; dtx=0; else du=$((u-pu)); dt=$((u+i-pi)); [ "$dt" -le 0 ] && dt=1; drx=$((rx-rx0)); dtx=$((tx-tx0)); fi
  printf 'cpu=%d rx=%d tx=%d' "$((100*du/dt))" "$drx" "$dtx"
  if [ $((n % 5)) -eq 1 ]; then
    con=$(cat /proc/net/tcp /proc/net/tcp6 2>/dev/null | awk '$4=="01"{c++}END{print c+0}')
    printf ' conns=%s' "${con:-0}"
  fi
  if [ $((n % 10)) -eq 1 ]; then
    printf ' mem=%s' "$(awk '/^MemTotal:/{t=$2}/^MemAvailable:/{a=$2}END{print (t>0)?int(100*(t-a)/t):0}' /proc/meminfo 2>/dev/null)"
  fi
  up=0.00; read up _ < /proc/uptime 2>/dev/null
  if [ $((n % 60)) -eq 1 ]; then
    printf ' up=%s' "${up%.*}"
  fi
  printf '\n'
  pu=$u; pi=$((u+i)); rx0=$rx; tx0=$tx
  cs=$((100 - $(( ${up%.*}${up#*.} % 100 ))))
  sleep "$((cs / 100)).$(printf '%02d' $((cs % 100)))" 2>/dev/null || sleep 1
done
"""

# 手动刷新磁盘占用用的脚本（状态栏点「磁盘」）：第一行是使用率（整数），第二行是人读的
# 「已用 / 总量」。-P 固定成每个文件系统一行，好解析
_DISK_SCRIPT = r"""
df -P / 2>/dev/null | awk 'NR==2{gsub("%","",$5);print $5+0}'
df -Ph / 2>/dev/null | awk 'NR==2{print $3 " / " $2}'
"""

_RE_KV = re.compile(r"(\w+)=(-?\d+)")


def load_known_hosts(client):
    """把 config/known_hosts 装进 SSHClient。返回 True = 文件存在且完好。

    paramiko 遇到一行坏的（编码不对 / key 的 base64 残缺）会拒绝整个文件并抛异常。
    连接前都要过这一步，不处理的话之后每一次连接都失败，报的还是一句看不懂的错，
    只能手动删文件才好。所以：坏文件挪开留底，按「第一次连这台机器」重新记指纹。"""
    path = session_store.KNOWN_HOSTS
    if not os.path.exists(path):
        return False
    try:
        client.load_host_keys(path)
        return True
    except Exception:
        session_store.quarantine(path)
        try:
            # 重建一个空文件再加载一次：AutoAddPolicy 只认「加载成功过的文件名」，
            # 不这样的话新指纹只留在内存里，下次启动又从头问一遍
            with open(path, "a", encoding="utf-8"):
                pass
            client.load_host_keys(path)
        except Exception:
            pass
        return False


def _clamp(v):
    return max(0, min(100, int(v)))


def _fmt_exc(e: Exception) -> str:
    msg = str(e) or e.__class__.__name__
    return msg[:400]


class SshSession(QObject):
    sig_state = Signal(str)          # 'connecting' / 'connected' / 'closed'
    sig_error = Signal(str)          # 连接/认证错误（连接阶段）
    sig_data = Signal(bytes)         # 远端输出原始字节
    sig_stats = Signal(dict)         # 资源占用（cpu/mem/disk/rx/tx/conns/uptime，只带这次变了的）
    sig_message = Signal(str)        # 给状态栏的一句话（手动刷新磁盘的结果等）
    has_stats = True                 # 状态栏的监控仪表只对 SSH 会话显示
    protocol = "ssh"

    def __init__(self, params: dict):
        super().__init__()
        self.params = dict(params)   # name/host/port/username/auth/password/key_path/key_passphrase
        self.client = None
        self.channel = None
        self.transport = None
        self._alive = False
        self._lock = threading.Lock()
        self._log_fh = None
        self.closed_by_user = False
        self.rx_total = 0            # 已收字节（诊断用）
        self.last_resize_err = ""
        self._sftp = None            # 常驻 SFTP 浏览通道
        self._sftp_lock = threading.Lock()
        self._gen = 0                # 连接代数（见 sessions.BaseSession）
        self._connecting = False     # 有一次连接尝试还在进行（握手 / 认证没完成）
        self._disk_busy = False      # 手动刷新磁盘的那次 df 还没跑完
        self._id_names = {}          # uid / gid -> 用户名 / 组名（文件面板的属主列用，按会话缓存）
        self._id_lock = threading.Lock()

    # ---------- 连接 ----------
    def start(self, cols: int, rows: int):
        self._gen += 1
        self._connecting = True
        self._disk_busy = False      # 重连了：上一条连接上的查询不算数
        self._drop_sftp()            # 重连后旧通道是死的，别留给下一次列目录去撞
        threading.Thread(target=self._connect_worker, args=(cols, rows, self._gen),
                         daemon=True).start()

    def reconnect(self, cols: int, rows: int):
        """断开后手动重连（与 BaseSession.reconnect 同义；SshSession 没有继承它）。"""
        self.closed_by_user = False
        self.start(cols, rows)

    def _drop_sftp(self):
        """丢掉常驻的 SFTP 浏览通道。拿不到锁（正有线程在用）就算了，不等它：
        那条旧通道下次用到时会是死的，browse_sftp 自己会丢弃重建。"""
        if not self._sftp_lock.acquire(blocking=False):
            return
        try:
            sf, self._sftp = self._sftp, None
        finally:
            self._sftp_lock.release()
        if sf is not None:
            try:
                sf.close()
            except Exception:
                pass

    def _connect_worker(self, cols: int, rows: int, gen: int):
        p = self.params
        client = paramiko.SSHClient()
        try:
            load_known_hosts(client)
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            kw = dict(
                hostname=p["host"], port=int(p.get("port") or 22),
                username=p.get("username") or "root",
                timeout=15, banner_timeout=20, auth_timeout=20,
                allow_agent=True, look_for_keys=False,
                # 压缩（会话设置里的「压缩」）：慢速连接 / 广域网时开着，服务器不支持就自动不压
                compress=bool(p.get("compress")),
            )
            if p.get("auth") == "key":
                kw["key_filename"] = p.get("key_path") or None
                if p.get("key_passphrase"):
                    kw["passphrase"] = p["key_passphrase"]
            else:
                kw["password"] = p.get("password") or ""
            client.connect(**kw)
            transport = client.get_transport()
            transport.set_keepalive(15)
            chan = transport.open_session(timeout=12)
            chan.settimeout(0.5)
            # paramiko 5.x：先 get_pty 再 invoke_shell（无参）
            chan.get_pty(term="xterm-256color", width=max(2, cols), height=max(2, rows))
            chan.invoke_shell()
            # 认下这次连接 + 清「连接中」标志在同一把锁里做：close() 也是在这把锁里看这个标志
            # 决定要不要自己发 closed 的，两边不能交错
            with self._lock:
                stale = gen != self._gen
                if not stale:
                    self.client = client
                    self.transport = transport
                    self.channel = chan
                    self._alive = True
                    self._connecting = False
            if stale:
                # 这一次尝试已经作废：连接过程中会话被关掉或者重连过。
                # 结果不留（不留着一条没人看的连接），信号也不发
                return
            safe_emit(self.sig_state, "connected")
            threading.Thread(target=self._stats_loop, daemon=True).start()
            self._read_loop()
        except paramiko.AuthenticationException:
            self._connect_failed(gen, "认证失败：用户名、密码或密钥不正确")
        except paramiko.SSHException as e:
            self._connect_failed(gen, "SSH 错误：%s" % _fmt_exc(e))
        except socket.error as e:
            self._connect_failed(gen, "网络错误：%s（检查主机/端口/防火墙）" % _fmt_exc(e))
        except FileNotFoundError as e:
            self._connect_failed(gen, "密钥文件不存在：%s" % _fmt_exc(e))
        except Exception as e:
            self._connect_failed(gen, "连接失败：%s" % _fmt_exc(e))
        finally:
            try:
                client.close()
            except Exception:
                pass
            if gen == self._gen:
                self._alive = False         # 对端关的连接也复位：资源监控线程跟着退出
                safe_emit(self.sig_state, "closed")

    def _connect_failed(self, gen, msg):
        # 只动自己这一代的：已经被重连过的话，「连接中」是新一代的，不能替它清
        if gen == self._gen:
            self._connecting = False
            safe_emit(self.sig_error, msg)

    def _read_loop(self):
        if _DBG:
            print("[dbg] read loop start", flush=True)
        # 只认进循环前拿到的这条通道：close() 在锁里把 self.channel 置 None，
        # 每圈重新取的话，关会话恰好落在两圈之间会在这抛 'NoneType' 没法 recv，
        # 变成一句吓人的「连接失败」（telnet.py 同款教训）
        chan = self.channel
        while self._alive:
            try:
                data = chan.recv(65536)
            except socket.timeout:
                continue
            except EOFError:
                if _DBG:
                    print("[dbg] recv EOFError", flush=True)
                break
            except OSError as e:
                if _DBG:
                    print("[dbg] recv OSError: %s" % e, flush=True)
                break
            if not data:
                if _DBG:
                    print("[dbg] recv empty (EOF)", flush=True)
                break
            self.rx_total += len(data)
            fh = self._log_fh
            if fh is not None:
                try:
                    fh.write(data)
                    fh.flush()
                except Exception:
                    pass
            safe_emit(self.sig_data, bytes(data))

    def _stats_loop(self):
        """独立 exec 通道采样远端资源：CPU/网速每秒，连接数每 5 秒，内存每 10 秒，
        开机时长每 60 秒。

        远端只在刷新时才带出 conns= / mem= / up=，这里把最近值并进来，每秒发一份完整的。
        磁盘不归这里管（手动刷新的结果走同一条 sig_stats）。"""
        ch = None
        last = {}
        try:
            ch = self.transport.open_session(timeout=10)
            ch.settimeout(2.0)
            # 脚本走 stdin 交给 sh，不经过登录 shell —— 登录 shell 是 fish/csh 也能跑
            ch.exec_command("sh -s")
            ch.sendall(_STATS_SCRIPT.encode("ascii"))
            ch.shutdown_write()
            buf = b""
            while self._alive:
                try:
                    data = ch.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    break
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    d = dict(_RE_KV.findall(line.decode("ascii", "ignore")))
                    if "cpu" not in d:
                        continue
                    for k in ("cpu", "mem"):
                        if k in d:
                            last[k] = _clamp(d[k])
                    for k in ("rx", "tx", "conns", "up"):
                        if k in d:
                            last["uptime" if k == "up" else k] = max(0, int(d[k]))
                    safe_emit(self.sig_stats, dict(last))
        except Exception:
            pass
        finally:
            if ch is not None:
                try:
                    ch.close()
                except Exception:
                    pass

    # ---------- 手动刷新磁盘占用 ----------
    def refresh_disk(self):
        """状态栏点了「磁盘」：另开一条 exec 通道跑一次 df，使用率走 sig_stats（disk=），
        人读的结果走 sig_message。上一次还没跑完就不再开。返回这次有没有发起。"""
        if not self.is_connected or self._disk_busy:
            return False
        self._disk_busy = True

        def job():
            with self._lock:
                t = self.transport
            if t is None or not t.is_active():
                raise OSError(errno.ENOTCONN, "会话未连接")
            ch = t.open_session(timeout=10)
            try:
                ch.settimeout(15)
                ch.exec_command("sh -s")        # 同资源采样：脚本走 stdin，不经过登录 shell
                ch.sendall(_DISK_SCRIPT.encode("ascii"))
                ch.shutdown_write()
                out = b""
                while len(out) < 65536:
                    data = ch.recv(4096)
                    if not data:
                        break
                    out += data
                return out.decode("utf-8", "replace")
            finally:
                ch.close()

        run_async(job, on_done=self._disk_done, on_fail=self._disk_fail)
        return True

    def _disk_done(self, out):
        self._disk_busy = False
        lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
        m = re.search(r"\d+", lines[0]) if lines else None
        if m is None:
            self._disk_fail("远端没有返回 df 的结果")
            return
        pct = _clamp(m.group())
        detail = "（%s）" % lines[1] if len(lines) > 1 else ""
        safe_emit(self.sig_stats, {"disk": pct})
        safe_emit(self.sig_message, "磁盘：根分区 / 已用 %d%%%s" % (pct, detail))

    def _disk_fail(self, e):
        self._disk_busy = False
        safe_emit(self.sig_message, "磁盘占用刷新失败：%s" % _fmt_exc(e))

    # ---------- uid / gid -> 用户名 / 组名 ----------
    def lookup_owners(self, uids, gids):
        """把一组数字 uid / gid 翻成用户名 / 组名（文件面板「属主」列用）。在工作线程里调用。

        返回 {"u0": "root", "g0": "root", …}，翻不出来的键不在结果里。结果按会话缓存，
        同一个 id 只问远端一次。"""
        want = sorted({("u", int(u)) for u in uids if u is not None}
                      | {("g", int(g)) for g in gids if g is not None})
        with self._id_lock:
            cache = self._id_names
            missing = [k for k in want if k not in cache]
            if missing:
                try:
                    found = self._ask_names(missing)
                except Exception as e:
                    # 没问到的不进缓存，下次列目录再试；会话断开时的失败不打堆栈
                    if not _expected_disconnect(e):
                        traceback.print_exc()
                    found = None
                if found is not None:
                    for k in missing:
                        cache[k] = found.get(k)     # 远端说没有的记成 None，不再反复问
            return {"%s%d" % k: cache[k] for k in want if cache.get(k)}

    def _ask_names(self, missing):
        """另开一条 exec 通道问远端：getent 查得到就用它，查不到（或没有 getent）用 id。"""
        with self._lock:
            t = self.transport
        if t is None or not t.is_active():
            raise OSError(errno.ENOTCONN, "会话未连接")
        lines = []
        for kind, i in missing:
            db, flag = ("passwd", "u") if kind == "u" else ("group", "g")
            lines.append('n=$(getent %s %d 2>/dev/null | cut -d: -f1); '
                         '[ -z "$n" ] && n=$(id -n%s %d 2>/dev/null); echo "%s%d $n"'
                         % (db, i, flag, i, kind, i))
        script = "\n".join(lines) + "\n"
        ch = t.open_session(timeout=10)
        try:
            ch.settimeout(8)
            ch.exec_command("sh -s")        # 同资源采样：脚本走 stdin，不经过登录 shell
            ch.sendall(script.encode("ascii"))
            ch.shutdown_write()
            out = b""
            while len(out) < 65536:
                data = ch.recv(4096)
                if not data:
                    break
                out += data
        finally:
            ch.close()
        found = {}
        for ln in out.decode("utf-8", "replace").splitlines():
            parts = ln.strip().split(None, 1)
            if (len(parts) == 2 and parts[0][:1] in ("u", "g") and parts[0][1:].isdigit()
                    and parts[1] not in ("", "?")):
                found[(parts[0][:1], int(parts[0][1:]))] = parts[1]
        return found

    # ---------- 会话操作 ----------
    @property
    def is_connected(self):
        return self.transport is not None and self.transport.is_active() and self._alive

    def write(self, data: bytes):
        if self.channel is not None:
            try:
                self.channel.sendall(data)
                if _DBG:
                    print("[dbg] write %d bytes: %r" % (len(data), data[:60]), flush=True)
            except (OSError, EOFError) as e:
                # paramiko 5.x 对端掉线时 write_all 抛的是 EOFError 不是 OSError，
                # 一样吞掉：连接死亡瞬间的按键不该刷一屏 traceback
                if _DBG:
                    print("[dbg] write FAILED: %s" % e, flush=True)

    def resize(self, cols: int, rows: int):
        if self.channel is not None:
            try:
                self.channel.resize_pty(width=max(2, cols), height=max(2, rows))
            except Exception as e:
                self.last_resize_err = "%s" % e

    @staticmethod
    def _new_sftp(t):
        try:
            return t.open_sftp(timeout=15)          # paramiko < 5.0
        except AttributeError:                       # paramiko >= 5.0
            from paramiko import SFTPClient
            return SFTPClient.from_transport(t)

    def open_sftp(self):
        """在工作线程中调用；每次返回独立 SFTP 通道，线程安全。
        给传输任务用（耗时长，不该占着浏览通道）。"""
        with self._lock:
            t = self.transport
        if t is None or not t.is_active():
            raise OSError("会话未连接")
        return self._new_sftp(t)

    @contextmanager
    def browse_sftp(self):
        """常驻的 SFTP 浏览通道（目录列表、mkdir/rename 等短操作用）。

        切一次目录不用再经历「开通道 + 子系统握手」的 3 个往返，只剩列表本身；
        通道坏掉时自动丢弃，下次调用重建。同一时刻只允许一个线程使用。"""
        with self._sftp_lock:
            t = self.transport
            if t is None or not t.is_active():
                raise OSError("会话未连接")
            if self._sftp is None:
                self._sftp = self._new_sftp(t)
            try:
                yield self._sftp
            except Exception as e:
                ch = getattr(self._sftp, "sock", None)
                dead = isinstance(e, (paramiko.SSHException, EOFError)) or (
                    ch is None or not getattr(ch, "active", False))
                if dead:
                    try:
                        self._sftp.close()
                    except Exception:
                        pass
                    self._sftp = None
                raise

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

    def close(self):
        self.closed_by_user = True
        with self._lock:
            # 还有连接尝试在进行中（握手 / 认证没完成）：这次尝试作废。它被作废后不会再发
            # closed，得由这里发，否则界面永远停在「正在连接」
            stale_attempt = self._connecting
            if stale_attempt:
                self._gen += 1
                self._connecting = False
            chan, t, client = self.channel, self.transport, self.client
            self.channel = self.transport = self.client = None
        self._alive = False
        self._drop_sftp()
        for obj in (chan, t, client):
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass
        self.stop_log()
        # 已经连上的不在这里作废——closed 由读线程退出时发，界面靠它变成「已断开」
        if stale_attempt:
            self.sig_state.emit("closed")


# ---------- 通用异步任务 ----------
class _AsyncSignals(QObject):
    done = Signal(object)
    fail = Signal(str)


def _expected_disconnect(e):
    """会话已经断开时半路失败的操作（列目录列到一半被断开 / 关标签）：意料之中，
    失败照常报给调用方，但不打堆栈——不然日志里全是这种噪音，真有问题反而看不见。"""
    return isinstance(e, OSError) and e.errno in (errno.ENOTCONN, errno.EIO)


class _AsyncTask(QRunnable):
    def __init__(self, fn, signals: _AsyncSignals):
        super().__init__()
        self.fn = fn
        self.sig = signals

    def run(self):
        try:
            r = self.fn()
        except Exception as e:
            if not _expected_disconnect(e):
                traceback.print_exc()
            self.sig.fail.emit(_fmt_exc(e))
        else:
            self.sig.done.emit(r)


_DISPATCH_PARENT = QObject()  # 常驻父对象：保证排队信号派发前 holder 不被回收


def run_async(fn, on_done=None, on_fail=None):
    """在工作线程池里跑 fn()，结果经信号回调回 GUI 线程。"""
    holder = _AsyncSignals()
    holder.setParent(_DISPATCH_PARENT)
    if on_done is not None:
        holder.done.connect(on_done)
    if on_fail is not None:
        holder.fail.connect(on_fail)
    task = _AsyncTask(fn, holder)
    QThreadPool.globalInstance().start(task)
