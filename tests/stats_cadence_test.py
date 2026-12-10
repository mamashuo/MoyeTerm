# -*- coding: utf-8 -*-
"""验证远端采样脚本的刷新节奏：CPU/网速每秒，连接数每 5 秒，内存每 10 秒，开机时长每 60 秒。
磁盘不在采样里（改成在状态栏点「磁盘」手动刷新，见 ssh_reconnect_test.py 第 6 节）。

走的是和 app 里一样的通道（sh -s + stdin 喂脚本），连满 63 秒后按本机收到的时刻统计间隔。
首行也会检查：网速必须是 0（不能是开机以来的原始字节数）。

运行：python tests/stats_cadence_test.py [host] [user] [key_path] [seconds]
"""
import os
import re
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app.ssh_session import _STATS_SCRIPT  # noqa: E402


def gaps_of(ts):
    return [b - a for a, b in zip(ts, ts[1:])]


def med(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else 0.0


def main():
    host, user, key = (sys.argv[1:4] if len(sys.argv) > 3
                       else ("192.168.2.1", "root", r"E:\文档\id_rsa"))
    secs = float(sys.argv[4]) if len(sys.argv) > 4 else 63.0
    import paramiko
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(hostname=host, username=user, key_filename=key, timeout=15,
              allow_agent=True, look_for_keys=False)
    ch = c.get_transport().open_session(timeout=10)
    ch.settimeout(3.0)
    ch.exec_command("sh -s")
    ch.sendall(_STATS_SCRIPT.encode("ascii"))
    ch.shutdown_write()
    t0 = time.monotonic()
    buf = b""
    seen = []          # (t, {k: v})
    while time.monotonic() - t0 < secs:
        try:
            data = ch.recv(4096)
        except Exception:
            break
        if not data:
            break
        buf += data
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            d = dict(re.findall(r"(\w+)=(-?\d+)", line.decode("ascii", "ignore")))
            if "cpu" in d:
                seen.append((time.monotonic() - t0, d))
    # 对照：远端现在自己报的开机秒数。最后一次 up 采样是几秒前到的，要加上这段流逝时间再比
    t_live = time.monotonic() - t0          # 和采样到达时刻用同一个起点
    _, out, _ = c.exec_command("cut -d. -f1 /proc/uptime", timeout=10)
    live_up = int(out.read().decode("ascii").strip() or 0)
    ch.close()
    c.close()

    print("共收到 %d 行采样（%.0f 秒）" % (len(seen), secs), flush=True)
    for key in ("cpu", "rx", "conns", "mem", "up"):
        ts = [t for t, d in seen if key in d]
        g = gaps_of(ts)
        avg = sum(g) / len(g) if g else 0
        print("  %-5s 出现 %2d 次，平均间隔 %5.2f 秒，范围 %.2f~%.2f"
              % (key, len(ts), avg, min(g or [0]), max(g or [0])), flush=True)
    print("  首行样例:", seen[0][1], flush=True)
    print("  末行样例:", seen[-1][1], flush=True)

    # 节奏按「第几行带出」核对才是精确的：远端每一轮对齐到整秒，远端偶尔忙一拍时
    # 那一行会晚到、下一行照常回到整秒，所以到达间隔只看中位数，不卡每一次。
    lines = [d for _t, d in seen]
    ts = [t for t, _ in seen]
    conns_ts = [t for t, d in seen if "conns" in d]
    up_times = [t for t, d in seen if "up" in d]
    ups = [int(d["up"]) for t, d in seen if "up" in d]
    checks = [
        ("63 秒内行数 ≥ 62（每秒一行）", len(seen) >= 62, "%d 行" % len(seen)),
        ("到达间隔中位数 0.95~1.05 秒", 0.95 <= med(gaps_of(ts)) <= 1.05,
         "%.2f 秒" % med(gaps_of(ts))),
        ("首行把连接数 / 内存 / 开机时长一次带全",
           all(k in lines[0] for k in ("cpu", "rx", "tx", "conns", "mem", "up")), lines[0]),
        ("连接数固定每 5 行带出一次",
           all((("conns" in d) == (i % 5 == 0)) for i, d in enumerate(lines)),
           "%d 次" % sum("conns" in d for d in lines)),
        ("内存固定每 10 行带出一次",
           all((("mem" in d) == (i % 10 == 0)) for i, d in enumerate(lines)),
           "%d 次" % sum("mem" in d for d in lines)),
        ("开机时长固定每 60 行带出一次",
           all((("up" in d) == (i % 60 == 0)) for i, d in enumerate(lines)),
           "%d 次" % sum("up" in d for d in lines)),
        ("磁盘不再自动采样（交给手动刷新）", all("disk" not in d for d in lines),
           "%d 次" % sum("disk" in d for d in lines)),
        ("内存到达间隔中位数 9.7~10.3 秒",
           9.7 <= med(gaps_of([t for t, d in seen if "mem" in d])) <= 10.3,
           "%.2f 秒" % med(gaps_of([t for t, d in seen if "mem" in d]))),
        ("连接数到达间隔中位数 4.7~5.3 秒",
           4.7 <= med(gaps_of(conns_ts)) <= 5.3, "%.2f 秒" % med(gaps_of(conns_ts))),
        ("开机时长出现 2 次，间隔 58~62 秒",
           len(ups) == 2 and 58 <= gaps_of([t for t, d in seen if "up" in d])[0] <= 62,
           "%d 次" % len(ups)),
        ("开机时长跟远端 /proc/uptime 对得上（按采样到达时刻折算后相差不超过 3 秒）",
           len(ups) == 2
           and abs(ups[-1] + (t_live - up_times[-1]) - live_up) <= 3,
           (ups[-1], round(t_live - up_times[-1], 1), live_up)),
    ]
    ok = len(seen) > 0
    for name, good, detail in checks:
        ok = ok and good
        print("  [%s] %s（%s）" % ("OK" if good else "!!", name, detail), flush=True)
    first = lines[0]
    good = int(first.get("rx", 0)) < 10_000_000 and int(first.get("cpu", -1)) == 0
    ok = ok and good
    print("  [%s] 首行网速为 0（不是开机以来的原始字节数）、CPU 为 0" % ("OK" if good else "!!"),
          flush=True)
    print("CADENCE %s" % ("PASS" if ok else "FAIL"), flush=True)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
