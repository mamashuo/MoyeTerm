# -*- coding: utf-8 -*-
"""highlight.annotate 词法单元测试（无 Qt 依赖）。"""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.highlight import annotate


def show(text):
    kinds = annotate(text)
    print("TEXT:", text)
    print("KIND:", "".join((k or ".")[0] for k in kinds))
    return kinds


def seg(text, kinds, kind):
    """取某 kind 的分段文本。"""
    out, buf = [], []
    for ch, k in zip(text, kinds):
        if k == kind:
            buf.append(ch)
        elif buf:
            out.append("".join(buf)); buf = []
    if buf:
        out.append("".join(buf))
    return out


fails = []

# 1. 普通命令 + 选项 + 参数 + 字符串 + 变量
t = 'grep -i "error log" /var/log/syslog | wc -l'
k = show(t)
cmds = seg(t, k, "cmd"); strs = seg(t, k, "str"); vars_ = seg(t, k, "var"); opts = seg(t, k, "opt")
print("  cmd=%s str=%s var=%s opt=%s" % (cmds, strs, vars_, opts))
if cmds != ["grep", "wc"] or strs != ['"error log"'] or vars_ != [] or opts != ["-i", "-l"]:
    fails.append("case1: %r" % [(cmds, strs, vars_, opts)])

# 2. 危险命令
t = "rm -rf /tmp/x"
k = show(t)
if seg(t, k, "danger") != ["rm"]:
    fails.append("case2 danger")
if seg(t, k, "opt") != ["-rf"]:
    fails.append("case2 opt")

# 3. sudo 引导（restart/nginx 是 systemctl 的参数，不应染成命令）
t = "sudo systemctl restart nginx"
k = show(t)
if seg(t, k, "cmd") != ["sudo", "systemctl"]:
    fails.append("case3 sudo chain: %s" % seg(t, k, "cmd"))

# 4. 提示符不误染（root@ubuntu:~# 不是已知命令）
t = "root@ubuntu:~# cd /root"
k = show(t)
if seg(t, k, "cmd") != ["cd"]:
    fails.append("case4 prompt")

# 5. 分号后的新命令
t = "cd /var && ls -la; echo done"
k = show(t)
if seg(t, k, "cmd") != ["cd", "ls", "echo"]:
    fails.append("case5 chain: %s" % seg(t, k, "cmd"))

# 6. $VAR 变量
t = "echo $HOME and ${PATH} ok"
k = show(t)
v = seg(t, k, "var")
if v != ["$HOME", "${PATH}"]:
    fails.append("case6 var: %s" % v)

# 7. 纯数字
t = "sleep 30"
k = show(t)
if seg(t, k, "num") != ["30"]:
    fails.append("case7 num: %s" % seg(t, k, "num"))

# 8. 管道后是命令位置（不算管道本身）
t = "cat /etc/passwd|grep root"
k = show(t)
if seg(t, k, "cmd") != ["cat", "grep"]:
    fails.append("case8 pipe tight")

# 9. 未知词不着色
t = "myalias --help"
k = show(t)
if seg(t, k, "cmd") != []:
    fails.append("case9 unknown")

# 10. 长行长度守恒
t = 'find / -name "*.conf" -mtime $DAYS | xargs tar czf backup_2024.tar.gz'
k = show(t)
if len(k) != len(t):
    fails.append("case10 length mismatch")

print()
if fails:
    print("FAIL", len(fails))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("ALL HIGHLIGHT TESTS PASS")
