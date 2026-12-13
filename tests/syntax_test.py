# -*- coding: utf-8 -*-
"""syntax.py 单元测试：各定义的命中区间、颜色、性能。运行：python tests/syntax_test.py"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import syntax  # noqa: E402

FAILS = []


def mark(text, marks):
    """把命中区间渲染成 <color:片段>，便于断言。"""
    out, pos = [], 0
    for s, e, color, _flags in marks:
        out.append(text[pos:s])
        out.append("<%s:%s>" % (color, text[s:e]))
        pos = e
    out.append(text[pos:])
    return "".join(out).rstrip()


def expect(name, key, text, want):
    got = mark(text, syntax.get(key).scan(text))
    if got != want:
        FAILS.append("%s\n    text: %r\n    want: %s\n    got : %s"
                     % (name, text, want, got))
    else:
        print("  ok  %s" % name)


def expect_none(name, key, text):
    marks = syntax.get(key).scan(text)
    if marks:
        FAILS.append("%s: expected no marks, got %s" % (name, mark(text, marks)))
    else:
        print("  ok  %s" % name)


def test_keywords():
    print("[keywords 标准关键字]")
    k = "keywords"
    expect("error + Failed + IP", k,
           "Oct 12 10:00:01 host sshd[123]: error: Failed password for root from 10.0.0.1 port 22",
           "Oct 12 10:00:01 host sshd[123]: <red:error>: <red:Failed> password for root "
           "from <magenta:10.0.0.1> port 22")
    expect("chkconfig OK", k, "[  OK  ] Started checkfs.service",
           "[  <green:OK>  ] Started checkfs.service")
    expect("chkconfig FAILED", k, "[FAILED] Failed to start foo.service",
           "[<red:FAILED>] <red:Failed> to start foo.service")
    expect("warning/cannot", k, "Warning: disk almost full, cannot write",
           "<yellow:Warning>: disk almost full, <yellow:cannot> write")
    expect("last login", k, "Last login: Sat Dec  5 22:10:55 2026 from 192.168.2.12",
           "<cyan:Last login:> Sat Dec  5 22:10:55 2026 from <magenta:192.168.2.12>")
    expect("info/loading/enabled", k, "INFO loading config; service enabled",
           "<cyan:INFO> <cyan:loading> config; service <green:enabled>")
    expect("no X found", k, "rm: cannot remove: no such file found",
           "rm: <yellow:cannot> remove: <red:no such file found>")
    expect("no X Y found", k, "no matching entry found",
           "<red:no matching entry found>")
    expect_none("no XYZ found too long (MobaXterm 原版同样不染)", k,
                "no matching host key found")
    expect("connection refused", k, "ssh: connect to host x port 22: Connection refused",
           "ssh: connect to host x port 22: Connection <red:refused>")
    expect("closed", k, "Connection closed by remote host",
           "Connection <yellow:closed> by remote host")
    expect("not responding", k, "server is not responding",
           "server is <yellow:not responding>")
    expect("delim yes/no", k, "foo=true bar=no baz=ok qux=yes",
           "foo=<green:true> bar=<red:no> baz=<green:ok> qux=<green:yes>")
    expect("not found", k, "bash: lsfoo: command not found",
           "bash: lsfoo: <yellow:command not found>")
    expect("plain not found", k, "xyzabc: not found",
           "xyzabc: <yellow:not found>")
    expect("out of memory", k, "Killed: out of memory", "Killed: <yellow:out of memory>")
    expect("low disk", k, "Warn: low disk space", "Warn: <yellow:low disk> space")
    expect("caught signal", k, "nginx: caught signal 15",
           "nginx: <yellow:caught signal 15>")
    expect("unable to", k, "Unable to resolve host x",
           "<yellow:Unable to> resolve host x")
    expect("url underline", k, "see http://example.com/x?y=1 now",
           "see <url:http://example.com/x?y=1> now")
    expect("null/none/localhost", k, "value = null, none, localhost",
           "value = <magenta:null>, <magenta:none>, <magenta:localhost>")
    expect("invalid argument", k, "fcntl: invalid argument",
           "fcntl: <red:invalid argument>")
    expect("bad file descriptor", k, "read: bad file descriptor",
           "read: <red:bad file descriptor>")
    expect("segfault", k, "process crashed: segmentation fault",
           "process crashed: <red:segmentation fault>")
    expect("not ok / not supported", k, "result: not ok; feature not supported",
           "result: <red:not ok>; feature <red:not supported>")
    expect("中文", k, "扩展安全维护已启用。操作失败，出现错误",
           "扩展安全维护<green:已启用>。操作<red:失败>，出现<red:错误>")
    expect("中文 警告/未找到", k, "警告：未找到配置文件，无法继续",
           "<yellow:警告>：<yellow:未找到>配置文件，<yellow:无法>继续")
    expect("ipv4 in banner", k, "IPv4 address for ppp0:   100.82.34.128",
           "IPv4 address for ppp0:   <magenta:100.82.34.128>")
    expect("trailing spaces kept", k, "ok=ok ", "ok=<green:ok>")   # mark() 会 rstrip
    # 不应命中
    expect_none("inside word", k, "enabledness reenabled errored")
    expect("plural errors", k, "2 errors", "2 <red:errors>")
    expect_none("255.255.255.0 not IP", k, "netmask 255.255.255.0")
    expect_none("digits block null", k, "null2 3none")
    expect("句首的 no 不染（problem 是关键字）", k, "no problem here", "no <red:problem> here")
    # flags
    marks = syntax.get(k).scan("go http://a.b/c x")
    assert marks[0][3] == syntax.UNDERLINE, marks


def test_unix():
    print("[unix Unix Shell]")
    k = "unix"
    expect("prompt + var + comment", k,
           'root@ubuntu:~# echo "$HOME" # comment && ls | grep -c root',
           'root@ubuntu:~# <cyan:echo> "<yellow:$HOME>" '
           '<green:# comment && ls | grep -c root>')
    expect("control + subst", k, 'if [ -f "$1" ]; then printf "%s" "$(cmd)" ; fi',
           '<magenta:if> [ -f "<yellow:$1>" ]; <magenta:then> <cyan:printf> "%s" '
           '"<red:$(cmd)>" ; <magenta:fi>')
    expect("ops", k, 'cmd 2>/dev/null || echo $? && echo $((1+2))',
           'cmd 2><blue:/dev/null> <blue:||> <cyan:echo> <yellow:$?> <blue:&&> '
           '<cyan:echo> <yellow:$((1+2))>')
    expect_none("prompt # not comment", k, "root@ubuntu:~# ls -la")
    expect_none("bracket prompt # not comment", k, "[root@r ~]# ls")
    expect("toplevel comment", k, "# top-level comment", "<green:# top-level comment>")
    expect("export PATH", k, "export PATH=/usr/bin:$PATH",
           "<cyan:export> PATH=/usr/bin:<yellow:$PATH>")
    expect("case-sensitive", k, "ECHO IF done", "ECHO IF <magenta:done>")
    expect("注释优先于 $() 等规则", k,
           'ls $(pwd) # note $(x) && echo $HOME',
           'ls <red:$(pwd)> <green:# note $(x) && echo $HOME>')
    expect("引号里的 # 不算注释", k, 'echo "# not a comment" && ls',
           '<cyan:echo> "# not a comment" <blue:&&> ls')


def test_cisco():
    print("[cisco]")
    k = "cisco"
    expect("interface", k, "interface GigabitEthernet0/1",
           "<magenta:interface> <yellow:GigabitEthernet0/1>")
    expect("gi short + fast", k, "int Gi0/1 then FastEthernet1/0/3",
           "int <yellow:Gi0/1> then <yellow:FastEthernet1/0/3>")
    expect("no shutdown", k, " no shutdown", " <red:no> <red:shutdown>")
    expect("hostname rest", k, "hostname R1-EDGE", "<green:hostname R1-EDGE>")
    expect("description rest", k, " description Uplink to core",
           " <green:description Uplink to core>")
    expect("ip + netmask", k, " ip address 192.168.1.1 255.255.255.0",
           " <cyan:ip address> <yellow:192.168.1.1> 255.255.255.0")
    expect("bang line", k, "! backup config", "<blue:! backup config>")
    expect("vlan", k, "switchport access vlan 10",
           "<magenta:switchport> access <yellow:vlan 10>")
    expect("up/down", k, "Line protocol: up  State: down",
           "Line protocol: <green:up>  State: <red:down>")
    expect("mac", k, "  MAC: 00:1a:2b:3c:4d:5e", "  MAC: <yellow:00:1a:2b:3c:4d:5e>")
    expect("hostname mid-line not green", k, "show hostname detail",
           "<cyan:show> hostname detail")
    # v10：改名「网络配置」并扩展覆盖华为 VRP / 中兴 ZXR10 等常见网络设备
    assert syntax.get(k).title == "网络配置", syntax.get(k).title
    expect("huawei comment #", k, "  # Huawei VRP config", "<blue:  # Huawei VRP config>")
    expect("huawei sysname rest", k, "sysname Core-SW01", "<green:sysname Core-SW01>")
    expect("huawei undo shutdown", k, " undo shutdown", " <red:undo> <red:shutdown>")
    expect("huawei Vlanif + GE + 10GE + Eth-Trunk", k,
           "interface Vlanif100 GE0/0/1 10GE1/0/1 Eth-Trunk1",
           "<magenta:interface> <yellow:Vlanif100> <yellow:GE0/0/1> <yellow:10GE1/0/1> <yellow:Eth-Trunk1>")
    expect("huawei port link-type trunk", k, " port link-type trunk",
           " <magenta:port link-type> <magenta:trunk>")
    expect("huawei port default vlan", k, " port default vlan 100",
           " <magenta:port default> <yellow:vlan 100>")
    expect("huawei vlan batch", k, "vlan batch 10 20", "<magenta:vlan batch> 10 20")
    expect("huawei route-static", k, "ip route-static 10.0.0.0 255.0.0.0 192.168.1.1",
           "<cyan:ip route-static> <yellow:10.0.0.0> 255.0.0.0 <yellow:192.168.1.1>")
    expect("huawei display bgp peer", k, "display bgp peer",
           "<cyan:display> <magenta:bgp> <cyan:peer>")
    expect("huawei 3-group mac", k, "MAC 00e0-fc12-3456", "MAC <yellow:00e0-fc12-3456>")
    expect("huawei syslog", k, "%%01IFNET/4/LINK_STATE: down",
           "<cyan:%%01IFNET/4/LINK_STATE>: <red:down>")
    expect("zte interfaces", k,
           "interface gei-0/1/0/1 xgei-0/1/0/2 smartgroup1 gpon-onu_1/1/1:1",
           "<magenta:interface> <yellow:gei-0/1/0/1> <yellow:xgei-0/1/0/2> "
           "<yellow:smartgroup1> <yellow:gpon-onu_1/1/1:1>")
    expect("cisco/zte 3-group mac + syslog", k,
           "%OSPF-5-ADJCHG neighbor 001a.2b3c.4d5e",
           "<cyan:%OSPF-5-ADJCHG> <cyan:neighbor> <yellow:001a.2b3c.4d5e>")
    expect("administratively down", k, "Gi0/1 is administratively down",
           "<yellow:Gi0/1> is <red:administratively down>")


def test_describe_rules():
    print("[describe_rules 规则内省]")
    for key, title, _desc in syntax.ORDER:
        info = syntax.describe_rules(key)
        assert info["key"] == key and info["title"] == title, info
        assert info["desc"] and info["sample"], info
        if key != "off":
            assert info["groups"], "empty groups for %s" % key
    cisco_info = syntax.describe_rules("cisco")
    joined = "\n".join(g["items"] for g in cisco_info["groups"])
    for needle in ("undo", "sysname", "Vlanif", "Eth-Trunk", "gei-"):
        assert needle in joined, "missing %s in cisco describe_rules" % needle
    cmd_info = syntax.describe_rules("cmdline")
    cmd_joined = "\n".join(g["items"] for g in cmd_info["groups"])
    assert "rm" in cmd_joined and "ls" in cmd_joined, cmd_joined
    print("  ok  all %d syntax profiles introspected" % len(syntax.ORDER))


def test_removed_profiles():
    """已下线的内置配置（perl / sql）：清单里没有、旧配置里的陈旧 key 要安全回落到默认。"""
    print("[已下线配置 / 陈旧 key]")
    keys = [k for k, _t, _d in syntax.ORDER]
    for gone in ("perl", "sql"):
        assert gone not in keys, keys
        assert not syntax.is_valid(gone), "%s 仍在 _DEFS 里" % gone
        assert syntax.get(gone) is syntax.get(syntax.DEFAULT), \
            "%s 陈旧 key 没回落到默认定义" % gone
        assert syntax.sample_for(gone) == syntax.sample_for(syntax.DEFAULT)
        info = syntax.describe_rules(gone)
        assert info["key"] == syntax.DEFAULT, info["key"]
    # 自定义关键字「叠加到」一个已下线的内置配置：不叠加，也不报错
    from app import syntax_custom
    d = syntax_custom.build({"ci": True, "base": "perl",
                             "rules": [{"match": "word", "text": "foo", "color": "red"}]})
    assert d is not None and d.scan("foo bar"), "base 失效时自定义规则应照常生效"
    print("  ok  perl / sql 已下线，陈旧 key 回落到 %s" % syntax.DEFAULT)


def test_corrupt_custom():
    """config/syntax_custom.json 被手改坏/损坏时程序也要能启动：
    规则在模块导入时编译，异常一旦冒出来就是「双击没反应」。"""
    print("[损坏的自定义关键字配置]")
    import json
    import subprocess
    import tempfile
    from app import syntax_custom
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    child = ("import sys; sys.path.insert(0, %r); from app import session_store; "
             "session_store.SYNTAX_CUSTOM_FILE = sys.argv[1]; import app.syntax; "
             "print('STARTED')" % root)
    bad = {
        "坏正则": {"base": "keywords", "ci": True,
                     "rules": [{"text": "(", "match": "regex"}]},
        "整个是数组": [1, 2, 3],
        "rules不是列表": {"rules": 5},
    }
    tmp = tempfile.mkdtemp(prefix="moye_badcfg_")
    path = os.path.join(tmp, "cfg.json")
    for name, data in bad.items():
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        p = subprocess.run([sys.executable, "-c", child, path],
                           capture_output=True, timeout=90)
        if p.returncode != 0 or b"STARTED" not in p.stdout:
            FAILS.append("损坏的 syntax_custom.json（%s）让程序起不来：%s"
                         % (name, p.stderr.decode("utf-8", "replace")[-240:]))
        else:
            print("  ok  配置损坏（%s）不影响启动" % name)
    d = syntax_custom.build({"ci": True, "base": "off", "rules": [
        {"text": "(", "match": "regex"},
        {"text": "timeout", "match": "word", "color": "yellow"}]})
    if d is None or [m[2] for m in d.scan("timeout")] != ["yellow"]:
        FAILS.append("坏规则没有跳过 / 好规则没生效: %r" % (d.scan("timeout") if d else None))
    else:
        print("  ok  坏规则跳过，好规则照常生效")
    if syntax_custom._norm([1, 2, 3])["rules"] != syntax_custom._norm(syntax_custom.DEFAULT)["rules"]:
        FAILS.append("非字典配置没有回落到出厂示例")
    else:
        print("  ok  非字典配置回落到出厂示例")


def test_cmdline():
    print("[cmdline]")
    k = "cmdline"
    expect("rm danger + opt + str", k, 'root@ubuntu:~# rm -rf /tmp/x && echo "hi"',
           'root@ubuntu:~# <red:rm> <blue:-rf> /tmp/x && <green:echo> <yellow:"hi">')
    expect_none("prose not colored", k, "this will find the file for you")
    expect("bracket prompt", k, "[user@h ~]$ grep -c root /etc/passwd",
           '[user@h ~]$ <green:grep> <blue:-c> root /etc/passwd')
    expect("venv + var + num", k, "(venv) u@h:~/x$ ls -la $HOME 2>/dev/null",
           "(venv) u@h:~/x$ <green:ls> <blue:-la> <magenta:$HOME> <cyan:2>>/dev/null")


def test_perf():
    print("[性能]")
    rows = [
        "Oct 12 10:00:01 host sshd[123]: error: Failed password for invalid user root from 10.0.0.1 port 22 ssh2",
        "drwxr-xr-x  12 root root   4096 Dec  5 22:13 checkpoints.py           -rw-r--r-- 1 n n",
        "Loaded: loaded (/lib/systemd/system/ssh.service; enabled; vendor preset: enabled)  info: ok",
        "        " * 20,
    ]
    for key in ("keywords", "unix", "cisco", "cmdline"):
        d = syntax.get(key)
        t0 = time.perf_counter()
        n = 0
        for _ in range(60):                 # 60 屏 × 4 行
            for r in rows:
                n += len(d.scan(r))
        dt = (time.perf_counter() - t0) / 240 * 1000
        print("  %-9s %.3f ms/行  (hits=%d)" % (key, dt, n))


if __name__ == "__main__":
    test_keywords()
    test_unix()
    test_cisco()
    test_removed_profiles()
    test_corrupt_custom()
    test_cmdline()
    test_describe_rules()
    test_perf()
    print()
    if FAILS:
        print("FAILED %d:" % len(FAILS))
        for f in FAILS:
            print("-", f)
        sys.exit(1)
    print("ALL PASS")
