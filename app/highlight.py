# -*- coding: utf-8 -*-
"""终端输入行语法高亮（MobaXterm 风格）。

只做逐字符分类 annotate(text) -> [kind...]，kind 取值：
  ""      普通
  "cmd"   已知命令（绿色加粗）
  "danger"危险命令（红色加粗）
  "str"   引号内字符串（橙色）
  "var"   $VAR / ${VAR}（青色）
  "opt"   -x / --long 选项（蓝色）
  "num"   纯数字词（紫色）
分析层不认识颜色，颜色由 theme.syntax_color(kind) 决定。
"""
import re

# 命令后面紧跟的仍是命令的引导词
_CMD_CONT = frozenset({
    "sudo", "doas", "env", "nice", "nohup", "time", "timeout",
    "command", "exec", "strace", "ltrace", "watch", "xargs",
})

KNOWN = frozenset("""
ls cd pwd cat less more head tail grep egrep fgrep zgrep find awk sed cut
sort uniq wc tr tee touch cp mv rm rmdir mkdir ln chmod chown chgrp stat
tar gzip gunzip zip unzip bzip2 xz zstd 7z compress cpio dump restore
ssh scp sftp sshfs rsync curl wget ping ping6 traceroute tracepath mtr
netstat ss ip ifconfig iwconfig ethtool route arp arp-scan tcpdump
iptables iptables-save ip6tables nft ufw firewall-cmd fail2ban-client
systemctl service chkconfig journalctl dmesg sysctl udevadm
uname uptime who w whoami id last lastlog users groups finger su sudo
ps top htop atop iotop iftop nethogs vnstat nload bmon glances
kill killall pkill pgrep nice renice ionice taskset lsof fuser
free df du mount umount lsblk findmnt blkid fdisk sfdisk parted gdisk
mkfs mke2fs e2fsck fsck resize2fs tune2fs dumpe2fs hdparm smartctl mdadm
apt apt-get apt-cache dpkg dselect snap flatpak yum dnf rpm pacman zypper
pip pip3 python python2 python3 pypy node nodejs npm npx yarn deno bun
php ruby gem perl java javac jar mvn gradle gcc g++ make cmake meson ninja
ld ar nm objdump readelf strings ldd gdb valgrind perf strace ltrace
git hg svn cvs diff patch merge
nano vi vim view ex emacs joe micro helix
echo printf yes seq xargs parallel basename dirname realpath readlink
md5sum sha1sum sha256sum sha512sum cksum base64 openssl gpg gnupg
jq yq xmllint xsltproc xmlstarlet convert mogrify identify ffmpeg ffprobe
date cal sleep clock hwclock timedatectl hostname hostnamectl localectl
loctl loginctl machinectl systemd-analyze busctl resolvectl networkctl
crontab at batch anacron systemd-run
nc ncat netcat socat openssl-s_client telnet ssh-keygen ssh-copy-id
screen tmux byobu flock setsid
export alias unalias source period set unset shift eval trap wait
which whereis type file whatis apropos man info help
history fc bind stty tput reset clear
write mesg wall talk
docker podman kubectl helm ctr crictl nerdctl compose
vagrant terraform ansible ansible-playbook puppet chef
mysql mysqldump psql pg_dump sqlite3 redis-cli mongosh mongo
nginx httpd apachectl apache2ctl haproxy caddy php-fpm supervisordctl
supervisorctl pm2 uwsgi gunicorn celery
zpool zfs btrfs scrub balance
ip6tables-restore arp-scan arping nslookup dig host resolvectl
lz4 lrzip pigz pbzip2
adduser useradd addgroup groupadd userdel usermod passwd chage gpasswd
getent getfacl setfacl runuser
aptitude tasksel dpkg-reconfigure locale localectl
update-alternatives dpkg-divert
""".split())

DANGEROUS = frozenset({
    "rm", "mkfs", "mkfs.ext2", "mkfs.ext3", "mkfs.ext4", "mkfs.vfat",
    "mkfs.xfs", "mkfs.btrfs", "dd", "shutdown", "reboot", "halt",
    "poweroff", "init", "fdisk", "wipefs", "format", "shred", "deluser",
    "dropdb", "droptable", "chmod", "chown",
})

_RE_VAR = re.compile(r"\$\{[^}]*\}|\$\w+|\$[#$?!@*-]")

_WHITES = " \t"
_BREAK = ";|&()<>"
_QUOTES = "\"'"


def _classify_word(word):
    """词（已去掉首尾空白）在命令位置之外的分类。"""
    if word.startswith("$"):
        return "var"
    if word.startswith("-") and len(word) > 1:
        return "opt"
    if word.isdigit():
        return "num"
    return ""


def annotate(text):
    """返回与 text 等长的 kind 列表。"""
    n = len(text)
    kinds = [""] * n
    expect_cmd = True
    i = 0
    while i < n:
        c = text[i]
        if c in _WHITES:
            i += 1
            continue
        if c in ";|&(":
            kinds[i] = ""
            expect_cmd = True
            i += 1
            continue
        if c in ">" or c == "<":
            expect_cmd = False
            i += 1
            continue
        if c in _QUOTES:
            j = i + 1
            while j < n and text[j] != c:
                j += 1
            j = min(j, n - 1)
            if j > i:
                for k in range(i, j + 1):
                    kinds[k] = "str"
            expect_cmd = False
            i = j + 1
            continue
        # 普通词：扫到空白/分隔符；词内引号直接吞掉
        j = i
        closed = 0
        while j < n and text[j] not in _WHITES and text[j] not in ";|&()<>(":
            if closed and text[j] == text[closed - 1]:
                closed = 0
            elif not closed and text[j] in _QUOTES:
                closed = j + 1
            j += 1
        if closed:                      # 引号没闭合，吞到行尾
            for k in range(closed - 1, j):
                kinds[k] = "str"
            break
        word = text[i:j]
        if expect_cmd and not word.startswith(("-", "$")):
            wl = word.lower().strip(_QUOTES)
            if wl in DANGEROUS:
                for k in range(i, j):
                    kinds[k] = "danger"
                expect_cmd = wl in _CMD_CONT
            elif wl in KNOWN:
                for k in range(i, j):
                    kinds[k] = "cmd"
                expect_cmd = wl in _CMD_CONT
            else:
                # 未知词：若形似提示符（user@host、[xxx]#、后缀冒号），后面仍是命令位
                expect_cmd = ("@" in word) or word.endswith(":") or word.endswith("#")
        else:
            kind = _classify_word(word)
            if kind:
                for k in range(i, j):
                    kinds[k] = kind
            expect_cmd = False
        i = j
    # 变量：词内部再补扫 $VAR（可与 opt/普通共存，覆盖优先）
    for m in _RE_VAR.finditer(text):
        for k in range(m.start(), m.end()):
            kinds[k] = "var"
    return kinds
