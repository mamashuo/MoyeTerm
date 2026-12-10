# -*- coding: utf-8 -*-
"""SSH 真机（软路由）上的断开 / 重连 + v6 的几项远端功能。无界面（只用 QCoreApplication），不弹窗。

  1. 连上 → 用户手动断开 → 同一个会话对象重连：终端和 SFTP 浏览都恢复
  2. 远端自己退出（相当于掉线）→ closed 且不是用户关的 → 重连恢复
  3. 连接还在进行中的时候关掉：迟到的连接结果必须作废
  4. 会话设置里的「压缩」：勾了协商出 zlib 通道，没勾不压缩
  5. uid / gid 翻成用户名 / 组名（文件面板的属主列），和远端 stat 的结果对账
  6. 状态栏点「磁盘」手动刷新：结果和远端 df 对账；采样里不再带磁盘
运行：python tests/ssh_reconnect_test.py
"""
import os
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from PySide6.QtCore import QCoreApplication    # noqa: E402

# 默认连局域网软路由；本机不在 192.168.2.x 网段时命令行传 host user key（如走 Tailscale）
HOST, USER, KEY = (sys.argv[1:4] if len(sys.argv) > 3
                   else ("192.168.2.1", "root", r"E:\文档\id_rsa"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print("%s %s%s" % ("PASS" if ok else "FAIL", name, ("  —— " + str(detail)) if detail and not ok else ""),
          flush=True)


def wait_for(pred, timeout=15.0):
    app = QCoreApplication.instance()
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if pred():
            return True
        time.sleep(0.02)
    return False


def main():
    app = QCoreApplication(sys.argv)
    import paramiko
    from app.ssh_session import SshSession

    s = SshSession({"host": HOST, "port": 22, "username": USER, "auth": "key", "key_path": KEY})
    states, errs, data = [], [], bytearray()
    s.sig_state.connect(states.append)
    s.sig_error.connect(errs.append)
    s.sig_data.connect(data.extend)

    # ---------- 1. 手动断开 → 重连 ----------
    s.start(120, 40)
    check("连上并出现提示符", wait_for(lambda: states[-1:] == ["connected"] and b"# " in data, 20),
          (states, errs, bytes(data[-200:])))
    with s.browse_sftp() as f:
        home = f.normalize(".")
    check("SFTP 浏览通道可用", home.startswith("/"), home)
    old_chan, old_sftp = s.channel, s._sftp
    s.close()
    check("手动断开：状态变 closed", wait_for(lambda: states[-1:] == ["closed"]), states)
    n0 = len(data)
    s.reconnect(120, 40)
    check("同一个会话对象重连：再次 connected，又收到提示符",
          wait_for(lambda: states[-1:] == ["connected"] and len(states) == 3 and b"# " in data[n0:], 20),
          (states, errs, bytes(data[n0:])))
    check("换了一条新的连接和新的 SFTP 浏览通道",
          s.channel is not old_chan and s._sftp is None, (s.channel is old_chan, s._sftp is old_sftp))
    with s.browse_sftp() as f:
        names = f.listdir("/")
    check("重连后 SFTP 浏览正常", isinstance(names, list) and len(names) > 5, names)
    s.write(b"echo mobalite-42\r")
    check("重连后键盘输入有回应", wait_for(lambda: b"mobalite-42" in data[n0:]), bytes(data[n0:][-200:]))

    # ---------- 2. 远端退出（掉线）→ 重连 ----------
    s.write(b"\rexit\r")
    check("远端退出：状态变 closed，而且不是用户关的",
          wait_for(lambda: states[-1:] == ["closed"] and not s.closed_by_user, 20), states)
    check("掉线不发错误（输出原样留着）", errs == [], errs)
    n2 = len(data)
    s.reconnect(120, 40)
    check("掉线后手动重连：又连上了",
          wait_for(lambda: states[-1:] == ["connected"] and b"# " in data[n2:], 20),
          (states, errs, bytes(data[n2:])))
    time.sleep(1.0)
    app.processEvents()
    check("旧连接的读线程没有补发迟到的 closed", states == ["connected", "closed"] * 2 + ["connected"], states)
    s.close()
    check("再断开：closed", wait_for(lambda: states[-1:] == ["closed"]), states)

    # ---------- 3. 还在连接中的时候关掉 ----------
    real_connect = paramiko.SSHClient.connect

    def slow_connect(self, *a, **k):
        time.sleep(1.0)
        return real_connect(self, *a, **k)

    paramiko.SSHClient.connect = slow_connect
    try:
        s2 = SshSession({"host": HOST, "port": 22, "username": USER, "auth": "key", "key_path": KEY})
        st2, er2 = [], []
        s2.sig_state.connect(st2.append)
        s2.sig_error.connect(er2.append)
        s2.start(80, 24)
        time.sleep(0.3)
        s2.close()
        check("连接中就关掉：马上是 closed", st2 == ["closed"], st2)
        time.sleep(2.5)                         # 等那次连接真的建立完
        app.processEvents()
        check("迟到的 connected 被丢弃，会话没有自己活过来",
              st2 == ["closed"] and er2 == [] and not s2.is_connected and s2.client is None,
              (st2, er2, s2.is_connected, s2.client))
        paramiko.SSHClient.connect = real_connect
        s2.reconnect(80, 24)                    # 取消之后同一个会话照样能重连
        check("取消之后再重连：连上了", wait_for(lambda: st2[-1:] == ["connected"] and s2.is_connected, 20),
              (st2, er2))
        s2.close()
        wait_for(lambda: st2[-1:] == ["closed"])
    finally:
        paramiko.SSHClient.connect = real_connect

    def open_with(compress):
        """开一个新会话，等到提示符出来。返回 (会话, 状态列表, 收到的字节)。"""
        s = SshSession({"host": HOST, "port": 22, "username": USER, "auth": "key",
                        "key_path": KEY, "compress": compress})
        st, out = [], bytearray()
        s.sig_state.connect(st.append)
        s.sig_data.connect(out.extend)
        s.start(80, 24)
        wait_for(lambda: st[-1:] == ["connected"] and b"# " in out, 20)
        return s, st, out

    # ---------- 4. 压缩 ----------
    sz, stz, outz = open_with(True)
    t = sz.transport
    check("勾了「压缩」：和 OpenSSH 协商出 zlib 压缩通道（双向）",
          sz.is_connected and t is not None and t.local_compression != "none"
          and t.remote_compression != "none",
          (None if t is None else (t.local_compression, t.remote_compression), bytes(outz[-120:])))
    n = len(outz)
    sz.write(b"echo compressed-77\r")
    check("压缩通道上收发正常", wait_for(lambda: b"compressed-77" in outz[n:]), bytes(outz[n:][-120:]))
    sz.close()
    wait_for(lambda: stz[-1:] == ["closed"])
    sn, stn, outn = open_with(False)
    t = sn.transport
    check("没勾（默认 / 老记录）：不压缩", sn.is_connected and t is not None
          and t.local_compression == "none" and t.remote_compression == "none",
          None if t is None else (t.local_compression, t.remote_compression))

    # ---------- 5. uid / gid -> 用户名 / 组名 ----------
    names = sn.lookup_owners([0, 100000, 33], [0, 100000, 33])
    check("0 -> root、root 组 -> root；系统里没有的 id 不在结果里",
          names.get("u0") == "root" and names.get("g0") == "root"
          and "u100000" not in names and "g100000" not in names, names)
    check("结果记在会话缓存里（问过的不再问，远端说没有的也记下）",
          sn._id_names.get(("u", 0)) == "root" and ("u", 100000) in sn._id_names
          and sn._id_names[("u", 100000)] is None, sn._id_names)
    t0 = time.time()
    names2 = sn.lookup_owners([0], [0])
    dt = time.time() - t0
    check("再问一遍走缓存，不开新通道",
          names2 == {k: names[k] for k in ("u0", "g0")} and dt < 0.05, (names2, dt))
    with sn.browse_sftp() as f:
        attrs = f.listdir_attr("/etc")
    check("SFTP 列表带着数字 uid / gid", len(attrs) > 10
          and all(isinstance(a.st_uid, int) and isinstance(a.st_gid, int) for a in attrs), attrs[:2])
    # 对账：让远端 stat 自己说每个文件属主叫什么（%U / %G 认不出名字时给数字）
    _, out, _ = sn.client.exec_command(
        "cd /etc && stat -c '%u %U %g %G' -- " + " ".join("'%s'" % a.filename for a in attrs))
    oracle = {}
    for ln in out.read().decode("utf-8", "replace").splitlines():
        parts = ln.split()
        if len(parts) == 4:
            u, un, g, gn = parts
            if un != u:
                oracle["u" + u] = un
            if gn != g:
                oracle["g" + g] = gn
    got = sn.lookup_owners({a.st_uid for a in attrs}, {a.st_gid for a in attrs})
    check("/etc 这一页的属主 / 组名和远端 stat 说的一致", got == oracle, (got, oracle))
    sn.close()
    wait_for(lambda: stn[-1:] == ["closed"])
    check("断开后再问：给空结果，不抛异常", sn.lookup_owners([12345], [12345]) == {})

    # ---------- 6. 状态栏点「磁盘」：手动刷新 ----------
    s4, st4, _out4 = open_with(False)
    stats4, msgs4 = [], []
    s4.sig_stats.connect(stats4.append)
    s4.sig_message.connect(msgs4.append)
    check("采样里不再带磁盘占用", wait_for(lambda: len(stats4) >= 3, 15)
          and all("disk" not in d for d in stats4), stats4[-3:])
    check("采样带着开机时长和连接数", stats4 and stats4[0].get("uptime", 0) > 0
          and "conns" in stats4[0], stats4[0] if stats4 else None)
    check("refresh_disk：发起了查询", s4.refresh_disk() is True)
    check("查询结果：disk 是 0~100 的使用率，状态栏那句话里有人读的「已用 / 总量」",
          wait_for(lambda: any("disk" in d for d in stats4) and msgs4, 20)
          and 0 <= next(d["disk"] for d in stats4 if "disk" in d) <= 100
          and "根分区 /" in msgs4[-1] and " / " in msgs4[-1], (stats4[-1], msgs4))
    _, out, _ = s4.client.exec_command("df -P / | awk 'NR==2{print $5}'")
    pct = int(out.read().decode("ascii", "replace").strip().rstrip("%") or -1)
    check("使用率跟远端 df 对得上", next(d["disk"] for d in stats4 if "disk" in d) == pct,
          (next(d["disk"] for d in stats4 if "disk" in d), pct))
    s4.close()
    wait_for(lambda: st4[-1:] == ["closed"])
    n_msgs = len(msgs4)
    check("没连上的时候点磁盘：不发查询", s4.refresh_disk() is False and len(msgs4) == n_msgs)

    bad = RESULTS.count(False)
    print("%s（%d 项，失败 %d）" % ("ALL PASS" if not bad else "FAILED", len(RESULTS), bad))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
