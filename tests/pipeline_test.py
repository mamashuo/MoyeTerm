# -*- coding: utf-8 -*-
"""无头管线测试：paramiko 连接 + pyte 终端仿真 + SFTP 收发，全走一遍。"""
import os
import socket
import sys
import tempfile
import time

import paramiko
import pyte

# 默认连局域网软路由；本机不在 192.168.2.x 网段时命令行传 host user key（如走 Tailscale）
HOST, USER, KEY = (sys.argv[1:4] if len(sys.argv) > 3
                   else ("192.168.2.1", "root", r"E:\文档\id_rsa"))


def main():
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, key_filename=KEY, timeout=15, banner_timeout=20)
    print("PASS ssh connect")

    tr = client.get_transport()
    tr.set_keepalive(15)
    ch = tr.open_session()
    ch.settimeout(0.5)
    ch.get_pty(term="xterm-256color", width=100, height=30)
    ch.invoke_shell()

    scr = pyte.Screen(100, 30)
    stream = pyte.ByteStream(scr)
    buf = b""
    deadline = time.time() + 6
    while time.time() < deadline:
        try:
            d = ch.recv(65536)
        except socket.timeout:
            if b"# " in buf or b"$ " in buf:
                break
            continue
        if not d:
            break
        buf += d
        stream.feed(d)
        if b"# " in buf:
            break
    text = "\n".join(scr.display)
    print("--- screen tail ---")
    print(text[-500:])
    print("-------------------")
    assert ("#" in text or "$" in text), "no shell prompt on screen"
    print("PASS pyte screen shows prompt")

    sftp = client.open_sftp()
    names = sftp.listdir("/")
    print("PASS sftp listdir / (%d entries)" % len(names))

    tp = tempfile.mktemp(suffix=".mbt")
    payload = b"mobalite roundtrip \xe4\xb8\xad\xe6\x96\x87\n" * 100
    with open(tp, "wb") as f:
        f.write(payload)
    remote = "/tmp/mobalite_test.bin"
    sftp.put(tp, remote)
    sftp.get(remote, tp + ".dl")
    with open(tp + ".dl", "rb") as f:
        data = f.read()
    assert data == payload, "roundtrip mismatch"
    os.remove(tp)
    os.remove(tp + ".dl")
    try:
        sftp.unlink(remote)
    except IOError:
        pass
    sftp.close()
    print("PASS sftp put/get roundtrip")

    ch.close()
    client.close()
    print("ALL PASS")


if __name__ == "__main__":
    sys.exit(main())
