# -*- coding: utf-8 -*-
"""终端语法高亮 —— MobaXterm 同款机制。

MobaXterm 的「Syntax highlighting」不是只给正在输入的那一行上色，而是用一套
定义（关键字表 + 短语 + 正则）去匹配终端里的**每一行**：程序输出、回看历史、
正在输入的行一律参与。命中的字符只改颜色，不碰 pyte 缓冲；远端程序自己输出的
ANSI 颜色优先，只有「默认前景/背景」的字符才会被重染。

内置定义与 MobaXterm 出厂一致（默认 = 标准关键字）：
  off       关闭
  keywords  标准关键字：error/failed 红、ok/success/enabled 绿、warning/cannot 黄、
            IP/localhost/null 洋红、info/loading/Last login 青、URL 下划线
  unix      Unix Shell 脚本：$变量 黄、#注释 绿、$()命令替换 红、
            && / || / 转义序列 / /dev/null 蓝、流程控制字 洋红、内建命令 青
  cisco     网络配置（Cisco / 华为 VRP / 中兴 ZXR10 等常见网络设备）
  cmdline   （MoyeTerm 扩展）命令行着色：只对提示符后面的命令行做
            命令/选项/字符串/数字/变量着色，见 highlight.py

性能：每行只做一次分词 + 字典查找；正则只在行内出现特定起始子串时才运行。
"""
import re
import string

from . import highlight as _cmdline

# ---------------- 词边界 ----------------
_L = frozenset(string.ascii_letters)
_LN = frozenset(string.ascii_letters + string.digits)
_DELIM_L = frozenset('=>"\'.,;({[')
_DELIM_R = frozenset(']=>"\'.,;)} ')

WB = 0        # 左边不能是 [A-Za-z_&-]，右边不能是 [A-Za-z_-]（关键字/Unix 定义）
ALNUM = 1     # 两边不能是字母数字（Cisco 定义）
DELIM = 2     # 紧邻的非空格字符必须是分隔符（true/yes/ok、false/no/ko）
WBNUM = 3     # 左边不能是 [0-9A-Za-z_&-]，右边不能是 [0-9A-Za-z_-]（IP/localhost）


def _mk(left, right):
    def ok(text, s, e):
        return ((s == 0 or text[s - 1] not in left)
                and (e == len(text) or text[e] not in right))
    return ok


def _ok_alnum(text, s, e):
    return ((s == 0 or not text[s - 1].isalnum())
            and (e == len(text) or not text[e].isalnum()))


def _ok_delim(text, s, e):
    # 对应 MobaXterm 的 [=>"':.,;({\[][ ]*(词)[ ]*[]=>"':.,;)} ]：右侧空格本身算分隔符
    i = s - 1
    while i >= 0 and text[i] == " ":
        i -= 1
    if i < 0 or text[i] not in _DELIM_L:
        return False
    return e >= len(text) or text[e] in _DELIM_R   # 行尾也当作分隔符（满行时无尾随空格）


_BOUNDS = {
    WB: _mk(_L | {"_", "&", "-"}, _L | {"_", "-"}),
    ALNUM: _ok_alnum,
    DELIM: _ok_delim,
    WBNUM: _mk(_LN | {"_", "&", "-"}, _LN | {"_", "-"}),
}

UNDERLINE = 1   # flags：下划线（URL）
BOLD = 2        # flags：加粗

_TOK_LETTER = re.compile(r"[^\W\d_]+")                        # Unicode 字母序列
_TOK_CISCO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?")


# ---------------- 短语构造 ----------------
def T(w):
    """必选词（也接受 R()/T() 的结果）。"""
    return (True, w[1] if isinstance(w, tuple) else w)


def O(m):
    """可选词 / 可选通配（也接受 R()/T() 的结果）。"""
    return (False, m[1] if isinstance(m, tuple) else m)


def R(alt):
    """必选的「多选一」词。"""
    return (True, re.compile(alt))


_A = (True, None)          # 任意一个词
_OA = (False, None)        # 可选的任意一个词


class _Phrase:
    __slots__ = ("color", "toks", "tail", "rest", "bol")

    def __init__(self, color, toks, tail=None, rest=False, bol=False):
        self.color = color
        self.toks = tuple(toks)        # 从首词到末词
        self.tail = re.compile(tail) if tail else None   # 末词之后必须紧跟（并入着色范围）
        self.rest = rest               # 着色到行尾
        self.bol = bol                 # 只认行首


def _P(color, toks, tail=None, rest=False, bol=False):
    return _Phrase(color, toks, tail, rest, bol)


def _tok_ok(m, w):
    return w == m if isinstance(m, str) else (m is None or m.fullmatch(w) is not None)


def _match_back(ph, toks, k, j):
    """短语第 k 个词对上第 j 个 token 时，向前匹配其余词；返回起始 token 下标或 -1。"""
    while k >= 0:
        req, m = ph.toks[k]
        if j < 0:
            if req:
                return -1
            k -= 1
            continue
        if _tok_ok(m, toks[j][2]):
            r = _match_back(ph, toks, k - 1, j - 1) if k > 0 else j
            if r >= 0:
                return r
            if req:
                return -1
            k -= 1
            continue
        if req:
            return -1
        k -= 1
    return j + 1


def _has_cjk(w):
    return any(ch > "\u2e7f" for ch in w)


# ---------------- 定义 ----------------
class Definition:
    __slots__ = ("key", "title", "desc", "ci", "tok", "words", "cjk", "phrases",
                 "_by_last", "_ph_any", "regexes", "scanner", "_bounds", "pre")

    def __init__(self, key, title, desc, ci=True, bounds=WB, cisco_tokens=False,
                 words=(), cjk=(), phrases=(), regexes=(), scanner=None, pre=()):
        self.key = key
        self.title = title
        self.desc = desc
        self.ci = ci
        self._bounds = bounds
        self.tok = _TOK_CISCO if cisco_tokens else _TOK_LETTER
        # pre：最先认领的正则（如注释——注释里的其它东西都不该再被单独着色）
        self.pre = tuple(pre)
        self.words = {}
        for wd, color, *opt in words:
            bnd = opt[0] if opt else bounds
            bol = bool(opt[1]) if len(opt) > 1 else False
            self.words.setdefault(wd.lower() if ci else wd, []).append((color, bnd, bol))
        self.cjk = dict(cjk)
        self.phrases = tuple(phrases)
        self._by_last = {}
        self._ph_any = []
        for ph in self.phrases:
            last = ph.toks[-1][1]
            if isinstance(last, str):
                self._by_last.setdefault(last.lower() if ci else last, []).append(ph)
            else:
                self._ph_any.append(ph)
        self.regexes = tuple(regexes)     # (color, compiled, gates, flags)
        self.scanner = scanner

    def scan(self, text):
        """返回按起点排序的 ((start, end, color, flags), ...)，坐标 = 单元格列。"""
        if not text.strip():
            return ()
        if self.scanner is not None:
            return self.scanner(text)
        out = []
        taken = bytearray(len(text))

        def claim(s, e, color, flags=0):
            if e <= s or 1 in taken[s:e]:       # 先到先得：已染色的格子不再覆盖
                return
            taken[s:e] = b"\x01" * (e - s)
            out.append((s, e, color, flags))

        words, cjk = self.words, self.cjk
        for color, rx, gates, flags in self.pre:
            if gates and not any(g in text for g in gates):
                continue
            for m in rx.finditer(text):
                claim(m.start(), m.end(), color, flags)
        if words or self.phrases or cjk:
            ci = self.ci
            toks = [(m.start(), m.end(), m.group().lower() if ci else m.group())
                    for m in self.tok.finditer(text)]
            # 1) 短语（比单词更具体，先认领）
            by_last, any_ph = self._by_last, self._ph_any
            for ti, (s, e, w) in enumerate(toks):
                cands = by_last.get(w)
                if cands:
                    for ph in cands:
                        self._try_phrase(ph, toks, ti, text, claim)
                if any_ph:
                    for ph in any_ph:
                        self._try_phrase(ph, toks, ti, text, claim)
            # 2) 单词
            if words:
                for ti, (s, e, w) in enumerate(toks):
                    rules = words.get(w)
                    if not rules:
                        continue
                    for color, bnd, bol in rules:
                        if bol and ti != 0:
                            continue
                        if _BOUNDS[bnd](text, s, e):
                            claim(s, e, color)
                            break
            # 3) 中文关键字（按子串匹配）
            if cjk:
                for s, e, w in toks:
                    if _has_cjk(w):
                        for k, color in cjk.items():
                            i = w.find(k)
                            while i >= 0:
                                claim(s + i, s + i + len(k), color)
                                i = w.find(k, i + 1)
        # 4) 正则
        for color, rx, gates, flags in self.regexes:
            if gates and not any(g in text for g in gates):
                continue
            for m in rx.finditer(text):
                claim(m.start(), m.end(), color, flags)
        out.sort()
        return tuple(out)

    def _try_phrase(self, ph, toks, ti, text, claim):
        start = _match_back(ph, toks, len(ph.toks) - 1, ti)
        if start < 0:
            return
        if ph.bol and start != 0:
            return
        s, e = toks[start][0], toks[ti][1]
        if not _BOUNDS[self._bounds](text, s, e):
            return
        if ph.tail is not None:
            m = ph.tail.match(text, e)
            if m is None:
                return
            e = m.end()
        if ph.rest:
            e = len(text.rstrip())
        claim(s, e, ph.color)


# ---------------- 公共正则片段 ----------------
_IP = (r"(?:[1-9]|[1-9][0-9]|1[0-9][0-9]|2[0-4][0-9]|25[0-4])"
       r"\.[0-9]+\.[0-9]+\.[0-9]+")
_URL = (r"https?://[A-Za-z0-9_.&?=%~#{}()@+\-]+:?"
        r"[A-Za-z0-9_./&?=%~#{}()@+\-]+")
_DIGITS = tuple("0123456789")
_COMMENT = r"(?:^|(?<=[ \t]))#.*"


def _rx_url(ci):
    return ("url", re.compile(
        r"(?<![A-Za-z0-9_&-])(?:%s)(?![A-Za-z0-9_-])" % _URL,
        re.IGNORECASE if ci else 0), ("http",), UNDERLINE)


# 网址规则单独再来一份：终端里「单击网址用浏览器打开」用它，不跟着语法高亮开没开走
_URL_RX = re.compile(r"(?<![A-Za-z0-9_&-])(?:%s)(?![A-Za-z0-9_-])" % _URL, re.IGNORECASE)


def url_spans(text):
    """text 里所有网址的 (起, 止) 区间（下标左闭右开），与网址高亮规则同一条正则。"""
    return [(m.start(), m.end()) for m in _URL_RX.finditer(text)]


def _rx_ip(ci, color="magenta"):
    return (color, re.compile(
        r"(?<![0-9A-Za-z_&-])(?:%s)(?![0-9A-Za-z_-])" % _IP,
        re.IGNORECASE if ci else 0), _DIGITS, 0)


# ---------------- 标准关键字（MobaXterm 默认） ----------------
_ADJ = "bad|wrong|incorrect|improper|invalid|unsupported"
_NOUN = ("descriptor|alloc|allocation|addr|address|owner|ownership|arg|argument|"
         "param|parameter|setting|length|filename")
_KW_RED = """improperly denied disallowed refused problem failed failure invalid
 unsupported segfault corruption corrupted corrupt overflow underrun unimplemented
 unsuccessfull permerror permerrors fehler fehlers errore error errors erreur
 erreurs fejl virhe erro fel""".split()
_KW_GREEN = ("accepted allowed enabled connected erfolgreich exitoso successo sucedido "
             "framgångsrik successfully successful succeeded success").split()
_KW_YELLOW = """cannot closed terminated stopped exited unexpected unknown disabled
 disconnected deprecated advertencia avvertimento attention warning warnings achtung
 exclamation alert alerts warnung warnungs advarsel pedwarn aviso varoitus upozorenje
 peringatan uyari varning avertissement""".split()
_KW_MAGENTA = "localhost null none".split()
_KW_CYAN = """launching checking loading creating building important booting starting
 notice informational informationen informazioni informação oplysninger information
 informations info información informasi note""".split()

# 中文关键字（MoyeTerm 扩展，MobaXterm 原版没有；配色与对应的英文词一致）
_KW_CJK = [
    ("错误", "red"), ("失败", "red"), ("异常", "red"), ("拒绝", "red"), ("致命", "red"),
    ("成功", "green"), ("已启用", "green"), ("已连接", "green"), ("正常", "green"),
    ("完成", "green"), ("通过", "green"), ("已启动", "green"),
    ("警告", "yellow"), ("未找到", "yellow"), ("超时", "yellow"), ("已禁用", "yellow"),
    ("未知", "yellow"), ("已断开", "yellow"), ("无法", "yellow"),
    ("提示", "cyan"), ("信息", "cyan"), ("正在", "cyan"),
]


def _def_keywords():
    words = [(w, "red") for w in _KW_RED]
    words += [(w, "green") for w in _KW_GREEN]
    words += [(w, "yellow") for w in _KW_YELLOW]
    words += [(w, "magenta", WBNUM) for w in _KW_MAGENTA]
    words += [(w, "cyan") for w in _KW_CYAN]
    words += [("false", "red", DELIM), ("no", "red", DELIM), ("ko", "red", DELIM),
              ("true", "green", DELIM), ("yes", "green", DELIM), ("ok", "green", DELIM)]
    phrases = [
        _P("red", [T("no"), _A, _OA, T("found")]),                      # no X (Y) found
        _P("red", [R(_ADJ), O(R("file|memory")), R(_NOUN)]),            # invalid argument…
        _P("red", [T("segmentation"), T("fault")]),
        _P("red", [T("not"), T("properly")]),
        _P("red", [T("not"), T("allowed")]),
        _P("red", [T("not"), T("permitted")]),
        _P("red", [T("not"), T("supported")]),
        _P("red", [T("not"), T("ok")]),
        _P("red", [T("not"), T("implemented")]),
        _P("yellow", [O(R("command|binary|file")), T("not"), T("found")]),
        _P("yellow", [T("caught"), T("signal")], tail=r" [0-9]+"),
        _P("yellow", [T("not"), T("responding")]),
        _P("yellow", [T("no"), T("more"), _A, T("available")]),
        _P("yellow", [T("out"), T("of"), R("space|memory")]),
        _P("yellow", [T("low"), R("memory|disk")]),
        _P("yellow", [T("could"), T("not")]),
        _P("yellow", [T("unable"), T("to")]),
        _P("cyan", [T("last"), O("failed"), T("login")], tail=r":"),
    ]
    regexes = [
        _rx_ip(True),
        ("red", re.compile(r"\((?:ee|ni)\)", re.IGNORECASE), ("(",), 0),
        _rx_url(True),
    ]
    return Definition(
        "keywords", "标准关键字",
        "error/failed 红，ok/success/enabled 绿，warning 黄，IP 洋红，"
        "info/loading 青，URL 下划线（MobaXterm 默认）",
        ci=True, bounds=WB, words=words, cjk=_KW_CJK, phrases=phrases, regexes=regexes)


# ---------------- Unix Shell 脚本 ----------------
_UNIX_VAR = (r"\$(?:\(\([^()]+\)\)|\{[^}]+\}|\[[^\]]+\]|"
             r"[?@$]|[A-Za-z0-9_]+)")


def _def_unix():
    words = [(w, "magenta") for w in
             "for foreach while done if then else elif fi case esac endif".split()]
    words += [(w, "cyan") for w in
              "setenv export unset ulimit builtin shopt unalias alias function "
              "echo printf".split()]
    # 注释放在 pre：最先认领，注释里的 $() / && / echo 等都不再被单独着色
    pre = [("green", re.compile(_COMMENT), ("#",), 0)]
    regexes = [
        ("red", re.compile(r"\$\([^()]+\)"), ("$",), 0),           # $(命令替换)
        ("red", re.compile(r"`[^`]+`"), ("`",), 0),                # `命令替换`
        ("yellow", re.compile(_UNIX_VAR), ("$",), 0),              # $变量
        ("blue", re.compile(r"&&|\|\||/dev/null|\\(?:033|e|E)\[(?:1;)?[0-3][0-9]m"),
         ("&", "|", "/", "\\"), 0),
        _rx_url(False),
    ]
    return Definition(
        "unix", "Unix Shell 脚本",
        "$变量 黄，#注释 绿，$() 命令替换 红，&& / || / 转义 蓝，"
        "流程控制字 洋红，内建命令 青",
        ci=False, bounds=WB, words=words, regexes=regexes, pre=pre)


# ---------------- 网络配置（Cisco / 华为 VRP / 中兴 ZXR10 等） ----------------
def _def_cisco():
    # 行首否定词（Cisco/中兴 no、华为 VRP undo）
    words = [("no", "red", ALNUM, True), ("undo", "red", ALNUM, True)]
    words += [(w, "red") for w in
              "disabled unknown fault shutdown disconnected error failed denied "
              "disallowed refused problem failure notconnect down deny "
              "err-disabled err-disable discarding blocking offline inactive "
              "unassigned mismatch unreachable".split()]
    words += [(w, "green") for w in
              "enabled connected up yes ok permit forwarding established "
              "active online normal full master reachable".split()]
    words += [(w, "magenta") for w in
              "policy-map class global logging interface allocate-interface failover "
              "static security-level service service-policy spanning-tree switchport "
              "router ospf bgp isis rip vrrp bfd mpls acl stp lldp lacp port-group "
              "vlan-batch vty aaa local-user user-interface traffic qos policy "
              "firewall nat vpn-instance vrf dhcp ntp snmp-agent info-center "
              "system-view configure return quit commit trunk hybrid".split()]
    words += [(w, "cyan") for w in
              "route access-list access-group port-forward mtu show encapsulation "
              "rate-limit speed duplex autoneg snmp-server media-type ip monitor "
              "display ping tracert traceroute save reboot reset route-static "
              "ipv6 arp mac-address neighbor peer network area import-route "
              "redistribute gateway next-hop bandwidth storm-control".split()]
    words += [("localhost", "yellow", WBNUM)]
    phrases = [
        _P("red", [T("not"), T("permitted")]),
        _P("red", [T("not"), T("allowed")]),
        _P("red", [T("administratively"), T("down")]),
        _P("magenta", [T("logging"), T("event")]),
        _P("magenta", [T("port"), T("link-type")]),
        _P("magenta", [T("port"), T("default")]),
        _P("magenta", [T("port"), T("trunk")]),
        _P("magenta", [T("port"), T("hybrid")]),
        _P("magenta", [T("vlan"), T("batch")]),
        _P("magenta", [T("ip"), T("vpn-instance")]),
        _P("cyan", [T("ip"), T("address")]),
        _P("cyan", [T("ipv6"), T("address")]),
        _P("cyan", [T("ip"), T("route")]),
        _P("cyan", [T("ip"), T("route-static")]),
        _P("cyan", [T("monitor"), T("session")]),
    ]
    # 行首的 description / hostname / sysname / version …：连同后面整行染绿
    phrases += [_P("green", [T(n)], rest=True, bol=True) for n in
                ("description", "hostname", "hostnameif", "nameif", "name",
                 "version", "sysname")]
    # !（Cisco/中兴）与行首 #（华为 VRP）注释最先认领，避免注释内关键字被二次染色
    pre = [("blue", re.compile(r"^[ \t]*(?:!|#).*"), ("!", "#"), 0)]
    regexes = [
        ("yellow", re.compile(                                     # 6 段 MAC（xx:xx:xx:xx:xx:xx / xx-xx-…）
            r"(?<![0-9A-Fa-f])[0-9a-f]{2}(?::|-)[0-9a-f]{2}(?::|-)[0-9a-f]{2}"
            r"(?::|-)[0-9a-f]{2}(?::|-)[0-9a-f]{2}(?::|-)[0-9a-f]{2}(?![0-9A-Fa-f])",
            re.IGNORECASE), (":", "-"), 0),
        ("yellow", re.compile(                                     # 3 段 MAC（Cisco/中兴 xxxx.xxxx.xxxx、华为 xxxx-xxxx-xxxx）
            r"(?<![0-9A-Fa-f])[0-9a-f]{4}(?:\.|-)[0-9a-f]{4}(?:\.|-)[0-9a-f]{4}(?![0-9A-Fa-f])",
            re.IGNORECASE), (".", "-"), 0),
        _rx_ip(True, "yellow"),
        # 华为三层口 Vlanif100 放 vlan 前面，避免只染前半段
        ("yellow", re.compile(r"(?<![A-Za-z0-9])vlanif ?[0-9]+", re.IGNORECASE),
         ("v", "V"), 0),
        ("yellow", re.compile(r"(?<![A-Za-z0-9])vlan ?[0-9]+", re.IGNORECASE),
         ("v", "V"), 0),
        # 完整以太口：Ethernet / FastEthernet / GigabitEthernet / XGigabitEthernet / 100GigabitEthernet（含子接口 .10）
        ("yellow", re.compile(
            r"(?<![A-Za-z0-9])[A-Za-z0-9]*thernet[0-9]+(?:/[0-9]+)*(?:\.[0-9]+)?",
            re.IGNORECASE), ("thernet", "THERNET"), 0),
        # 缩写物理口（带槽位斜杠）：Cisco Gi0/1、Fa0/1、Te1/0/1；华为 GE0/0/1、XGE0/0/1、10GE1/0/1、40GE、100GE、MEth0/0/1
        ("yellow", re.compile(
            r"(?<![A-Za-z0-9])(?:(?:10|25|40|50|100|200|400)?x?ge|gi|fa|te|eth|meth|se|po|lo|tu)"
            r"[0-9]+(?:/[0-9]+)+(?:\.[0-9]+)?",
            re.IGNORECASE), ("/",), 0),
        # 聚合 / 逻辑 / 环回口：Eth-Trunk1、Port-channel1、smartgroup1、LoopBack0、NULL0、Tunnel0、supervlan10
        ("yellow", re.compile(
            r"(?<![A-Za-z0-9])(?:eth-trunk|port-channel|smartgroup|loopback|null|tunnel|supervlan)"
            r"[ -]?[0-9]+(?:\.[0-9]+)?",
            re.IGNORECASE), _DIGITS, 0),
        # 中兴接口：gei-0/1/0/1、xgei-0/1/0/1、fei-0/1/1、gpon-olt_1/1/1、gpon-onu_1/1/1:1
        ("yellow", re.compile(
            r"(?<![A-Za-z0-9])(?:x?gei|fei|[ge]pon-(?:olt|onu))[-_][0-9]+(?:/[0-9]+)+(?:[:.][0-9]+)?",
            re.IGNORECASE), ("/",), 0),
        # Syslog 标签：Cisco/中兴 %LINK-3-UPDOWN、%OSPF-5-ADJCHG；华为 %%01IFNET/4/LINK_STATE
        ("cyan", re.compile(
            r"(?:%%[0-9]{2}[A-Z0-9_]+/[0-7]/[A-Z0-9_]+|%[A-Z][A-Z0-9_]*-[0-7]-[A-Z0-9_]+)",
            re.IGNORECASE), ("%",), 0),
        _rx_url(True),
    ]
    return Definition(
        "cisco", "网络配置",
        "适用 Cisco / 华为 VRP / 中兴 ZXR10 等设备：no/undo/down 红，up/connected 及主机名/描述整行绿，"
        "IP/MAC/接口/VLAN 黄，! / # 注释蓝",
        ci=True, bounds=ALNUM, cisco_tokens=True,
        words=words, phrases=phrases, regexes=regexes, pre=pre)


# ---------------- 命令行着色（MoyeTerm 扩展） ----------------
_RE_PROMPT = re.compile(
    r"^(?:\([^)\s]{1,40}\)\s*)?"                        # (venv)
    r"(?:\[[^\]]{1,100}\]"                              # [user@host dir]
    r"|[\w.-]+@[\w.-]+(?::\S*)?"                        # user@host:~/path
    r"|[\w]+-[\d.]+)"                                   # bash-5.1 / sh-5.1
    r"\s*[#$%>\u276f]\s"
    r"|^[#$]\s"                                         # 裸 # / $ 提示符
)
_CMD_KIND = {"cmd": "green", "danger": "red", "str": "yellow",
             "var": "magenta", "opt": "blue", "num": "cyan"}


def _scan_cmdline(text):
    m = _RE_PROMPT.match(text)
    if m is None:
        return ()
    off = m.end()
    kinds = _cmdline.annotate(text[off:])
    out = []
    cur, start = "", 0
    for i, k in enumerate(kinds + [""]):
        if k != cur:
            if cur:
                out.append((off + start, off + i, _CMD_KIND[cur],
                            BOLD if cur in ("cmd", "danger") else 0))
            cur, start = k, i
    return tuple(out)


_DEFS = {
    "off": None,
    "keywords": _def_keywords(),
    "unix": _def_unix(),
    "cisco": _def_cisco(),
    "cmdline": Definition("cmdline", "命令行着色",
                          "提示符后的命令绿、选项蓝、字符串黄、$变量洋红、数字青、"
                          "危险命令红（MoyeTerm 扩展）",
                          scanner=_scan_cmdline),
    "custom": Definition("custom", "自定义关键字",
                         "自己定义关键字和颜色，可叠加在内置定义之上（见 syntax_custom.py）"),
}

DEFAULT = "keywords"

# 菜单/设置用的有序清单：(key, 标题, 说明)
ORDER = []


def refresh_custom():
    """按 config/syntax_custom.json 重建「自定义关键字」定义并刷新清单。"""
    global ORDER
    from . import syntax_custom
    _DEFS["custom"] = syntax_custom.build(syntax_custom.load())
    ORDER = [("off", "关闭", "不着色")] + [
        (k, _DEFS[k].title, _DEFS[k].desc)
        for k in ("keywords", "unix", "cisco", "cmdline", "custom")]
    return ORDER


refresh_custom()


def get(key):
    """取着色定义：off → None（完全不着色）；未知/已下线的 key → 默认定义。

    注意别把「off」和「查不到」混为一谈：_DEFS["off"] 本身就是 None，
    早先写成 `d if d is not None else 默认` 会让选「关闭」的终端照样按标准关键字着色。
    """
    if key not in _DEFS:
        key = DEFAULT
    return _DEFS[key]


def is_valid(key):
    return key in _DEFS


# ---------------- 规则详情内省（供「语法高亮规则详情」弹窗直接展示活规则） ----------------
_COLOR_ORDER = ("red", "green", "yellow", "blue", "magenta", "cyan", "url")
_COLOR_LABEL = {
    "red": "红", "green": "绿", "yellow": "黄", "blue": "蓝",
    "magenta": "洋红", "cyan": "青", "url": "网址蓝",
}
_SAMPLES = {
    "off": "关闭语法高亮时按远端原样输出，仅网址可单击打开：https://example.com/docs",
    "keywords": (
        "Last login: Wed Dec  9 09:30:00 2026 from 192.168.2.12\n"
        "[  OK  ] INFO loading config; service enabled; 扩展安全维护已启用\n"
        "Warning: disk low space, cannot write; error: Failed password (see https://example.com)"
    ),
    "unix": (
        "# 备份脚本：注释内 $HOME && echo 不会被二次着色\n"
        "export DIR=\"$HOME/bak\" && ls $(pwd) 2>/dev/null\n"
        "if [ -d \"$DIR\" ]; then echo \"ready\" || printf \"err\"; fi"
    ),
    "cisco": (
        "! Cisco / 华为 VRP / 中兴 ZXR10 网络配置示例\n"
        "sysname Core-SW01\n"
        "interface GigabitEthernet0/1 | Vlanif100 | GE0/0/1 | Eth-Trunk1 | gei-0/1/0/1\n"
        "undo shutdown | ip address 10.0.0.1 | MAC 00e0-fc12-3456 | %LINK-3-UPDOWN | up / down"
    ),
    "cmdline": (
        "root@router:~# rm -rf /tmp/old && echo \"cleaned $USER\" 100\n"
        "[admin@host ~]$ grep -rn --color=auto \"error\" /var/log/syslog"
    ),
    "custom": "request timeout, will retry in 5s … the worker was killed by OOM (IP 10.0.0.1)",
}


def sample_for(key):
    """给规则详情弹窗的实时预览框提供对应配置的示例文本。"""
    return _SAMPLES.get(key, _SAMPLES["keywords"])


def _color_name(color):
    if color in _COLOR_LABEL:
        return _COLOR_LABEL[color]
    from . import syntax_custom
    for k, label in syntax_custom.PALETTE:
        if k.lower() == str(color).lower():
            return label
    return str(color)


def _fmt_phrase(ph):
    parts = []
    for req, m in ph.toks:
        if m is None:
            s = "<任意词>"
        elif isinstance(m, str):
            s = m
        else:
            s = "(%s)" % m.pattern
        parts.append(s if req else "[%s]" % s)
    text = " ".join(parts)
    if ph.tail is not None:
        text += ph.tail.pattern
    if ph.rest:
        text += " …（至行尾）"
    if ph.bol:
        text = "行首 " + text
    return text


def _regex_desc(pat, flags):
    """把内置正则翻译成易读说明（同时保留原模式，方便高级用户核对）。"""
    if flags & UNDERLINE and "https?://" in pat:
        return "HTTP / HTTPS 网址（带下划线）"
    if r"[1-9]|[1-9][0-9]|1[0-9][0-9]|2[0-4][0-9]|25[0-4]" in pat:
        return "IPv4 地址（1.x.x.x ~ 254.x.x.x）"
    if pat == r"^[ \t]*(?:!|#).*":
        return "行首 !（Cisco/中兴）或 #（华为）注释整行"
    if pat == _COMMENT:
        return "# 注释（行首或空白后至行尾）"
    if r"\((?:ee|ni)\)" in pat:
        return "(EE) / (NI) Xorg 错误标记"
    if r"\$\([^()]+\)" in pat:
        return "$(...) 命令替换"
    if pat == r"`[^`]+`":
        return "`...` 反引号命令替换"
    if pat == _UNIX_VAR:
        return "$VAR / ${VAR} / $((...)) / $1 等变量"
    if "&&|\\|\\||/dev/null" in pat:
        return "&&、||、/dev/null、ANSI 颜色转义序列"
    if r"[0-9a-f]{2}(?::|-)" in pat:
        return "6 段 MAC 地址（如 00:1a:2b:3c:4d:5e / 00-1a-…）"
    if r"[0-9a-f]{4}(?:\.|-)" in pat:
        return "3 段 MAC 地址（Cisco/中兴 xxxx.xxxx.xxxx、华为 xxxx-xxxx-xxxx）"
    if "vlanif" in pat:
        return "华为三层 VLAN 接口（如 Vlanif100）"
    if "vlan ?[0-9]+" in pat:
        return "VLAN 编号（如 vlan 10 / Vlan100）"
    if "thernet" in pat:
        return "完整以太网接口（Ethernet / FastEthernet / GigabitEthernet / XGigabitEthernet 等，含子接口）"
    if "meth|se|po|lo|tu" in pat:
        return "缩写物理口（Gi0/1、Fa0/1、Te1/0/1、GE0/0/1、10GE1/0/1、40GE、100GE、MEth0/0/1 等）"
    if "eth-trunk|port-channel|smartgroup" in pat:
        return "聚合/逻辑/环回口（Eth-Trunk、Port-channel、smartgroup、LoopBack、NULL、Tunnel、supervlan）"
    if "gei|fei|[ge]pon" in pat:
        return "中兴接口与 PON 口（gei-0/1/0/1、xgei-…、fei-…、gpon-olt/onu、epon-olt/onu）"
    if "%%[0-9]{2}" in pat:
        return "设备 Syslog 标签（Cisco/中兴 %MODULE-N-MNEMONIC、华为 %%01MODULE/N/MNEMONIC）"
    return pat


def describe_rules(key):
    """返回某套语法高亮定义的完整规则结构，供「规则详情」弹窗展示。"""
    if key not in _DEFS:
        key = DEFAULT      # 陈旧/未知 key 与终端一致：回落到默认定义，而不是当成「关闭」
    if key == "off":
        return {
            "key": "off", "title": "关闭",
            "desc": "不着色，所有终端字符按远端原样显示（网址单击打开功能仍然可用）。",
            "ci": None, "base": None, "base_key": None,
            "note": "不启用任何关键字或正则匹配。",
            "sample": sample_for("off"),
            "groups": [],
        }

    if key == "cmdline":
        d = _DEFS["cmdline"]
        danger = sorted(_cmdline.DANGEROUS)
        known = sorted(_cmdline.KNOWN)
        groups = [
            {"color": "red", "color_label": "红", "kind": "危险命令（加粗）", "flags": BOLD,
             "count": len(danger), "items": "、".join(danger)},
            {"color": "green", "color_label": "绿", "kind": "常用命令（加粗）", "flags": BOLD,
             "count": len(known),
             "items": "共 %d 个内置命令：%s" % (len(known), "、".join(known))},
            {"color": "blue", "color_label": "蓝", "kind": "命令选项", "flags": 0,
             "count": 1, "items": "-x / --long 等短选项与长选项"},
            {"color": "yellow", "color_label": "黄", "kind": "字符串", "flags": 0,
             "count": 1, "items": "\"...\" 双引号与 '...' 单引号包裹的文本"},
            {"color": "magenta", "color_label": "洋红", "kind": "环境变量", "flags": 0,
             "count": 1, "items": "$VAR / ${VAR} / $? / $@ 等 Shell 变量"},
            {"color": "cyan", "color_label": "青", "kind": "纯数字参数", "flags": 0,
             "count": 1, "items": "独立出现的整数/小数（如端口、行数、权限码）"},
        ]
        return {
            "key": key, "title": d.title, "desc": d.desc,
            "ci": False, "base": None, "base_key": None,
            "note": "仅对识别到 Shell 提示符（如 user@host:~$、[user@host dir]#、(venv) $、裸 #/$）之后的部分着色；程序普通输出不受影响。",
            "sample": sample_for("cmdline"),
            "groups": groups,
        }

    if key == "custom":
        from . import syntax_custom
        cfg = syntax_custom.load()
        base_key = cfg.get("base") or "off"
        base_def = _DEFS.get(base_key) if base_key != "custom" else None
        base_title = base_def.title if base_def is not None else None
        kind_map = dict(syntax_custom.KINDS)
        groups = []
        for r in cfg.get("rules") or []:
            col = r.get("color") or "red"
            fl = (BOLD if r.get("bold") else 0) | (UNDERLINE if r.get("underline") else 0)
            style_parts = []
            if fl & BOLD:
                style_parts.append("粗体")
            if fl & UNDERLINE:
                style_parts.append("下划线")
            klabel = kind_map.get(r.get("match") or "word", "整词")
            if style_parts:
                klabel += " · " + "/".join(style_parts)
            groups.append({
                "color": col, "color_label": _color_name(col),
                "kind": klabel, "flags": fl, "count": 1,
                "items": r.get("text") or "",
            })
        d = _DEFS["custom"]
        note = ("自定义规则按表格从上到下优先匹配。"
                + ("未命中部分继续叠加「%s」的规则；可在上方下拉切换到「%s」查看其完整规则。" % (base_title, base_title)
                   if base_title else "当前未叠加任何内置定义。"))
        return {
            "key": key, "title": d.title, "desc": d.desc,
            "ci": bool(cfg.get("ci", True)),
            "base": base_title, "base_key": base_key if base_def is not None else None,
            "note": note,
            "sample": sample_for("custom"),
            "groups": groups,
        }

    # 标准内置 Definition：keywords / unix / cisco
    d = _DEFS[key]
    groups = []

    # 1) pre（最高优先级，通常是注释）
    for color, rx, _gates, flags in d.pre:
        groups.append({
            "color": color, "color_label": _color_name(color),
            "kind": "注释（最先匹配）", "flags": flags, "count": 1,
            "items": "%s\n正则：%s" % (_regex_desc(rx.pattern, flags), rx.pattern),
        })

    # 2) 短语（分「行首整行」与「普通短语」）
    ph_bol_rest = {}
    ph_normal = {}
    for ph in d.phrases:
        if ph.bol and ph.rest:
            ph_bol_rest.setdefault(ph.color, []).append(_fmt_phrase(ph))
        else:
            ph_normal.setdefault(ph.color, []).append(_fmt_phrase(ph))
    for color in _COLOR_ORDER:
        if color in ph_bol_rest:
            arr = ph_bol_rest[color]
            groups.append({
                "color": color, "color_label": _color_name(color),
                "kind": "行首整行", "flags": 0, "count": len(arr),
                "items": "；".join(arr),
            })
    for color in _COLOR_ORDER:
        if color in ph_normal:
            arr = ph_normal[color]
            groups.append({
                "color": color, "color_label": _color_name(color),
                "kind": "短语", "flags": 0, "count": len(arr),
                "items": "；".join(arr),
            })

    # 3) 单词（分「行首词」「分隔符词」「普通单词」）
    w_bol, w_delim, w_norm = {}, {}, {}
    for wd, rules in d.words.items():
        for color, bnd, bol in rules:
            if bol:
                w_bol.setdefault(color, []).append(wd)
            elif bnd == DELIM:
                w_delim.setdefault(color, []).append(wd)
            else:
                w_norm.setdefault(color, []).append(wd)
    for color in _COLOR_ORDER:
        if color in w_bol:
            arr = w_bol[color]
            groups.append({
                "color": color, "color_label": _color_name(color),
                "kind": "行首关键字", "flags": 0, "count": len(arr),
                "items": "、".join(arr),
            })
    for color in _COLOR_ORDER:
        if color in w_norm:
            arr = w_norm[color]
            groups.append({
                "color": color, "color_label": _color_name(color),
                "kind": "关键字", "flags": 0, "count": len(arr),
                "items": "、".join(arr),
            })
    for color in _COLOR_ORDER:
        if color in w_delim:
            arr = w_delim[color]
            groups.append({
                "color": color, "color_label": _color_name(color),
                "kind": "分隔符邻接词（如 =value / [ OK ]）", "flags": 0, "count": len(arr),
                "items": "、".join(arr),
            })

    # 4) 中文关键字
    if d.cjk:
        cjk_by_col = {}
        for wd, color in d.cjk.items():
            cjk_by_col.setdefault(color, []).append(wd)
        for color in _COLOR_ORDER:
            if color in cjk_by_col:
                arr = cjk_by_col[color]
                groups.append({
                    "color": color, "color_label": _color_name(color),
                    "kind": "中文关键字（子串匹配）", "flags": 0, "count": len(arr),
                    "items": "、".join(arr),
                })

    # 5) 正则规则
    for color, rx, _gates, flags in d.regexes:
        kind = "正则（下划线）" if flags & UNDERLINE else "正则"
        groups.append({
            "color": color, "color_label": _color_name(color),
            "kind": kind, "flags": flags, "count": 1,
            "items": "%s\n正则：%s" % (_regex_desc(rx.pattern, flags), rx.pattern),
        })

    return {
        "key": key, "title": d.title, "desc": d.desc,
        "ci": bool(d.ci), "base": None, "base_key": None,
        "note": "匹配优先级：注释 → 短语 → 单词/中文词 → 正则（先到先得）；远端程序自带的 ANSI 颜色始终优先。",
        "sample": sample_for(key),
        "groups": groups,
    }
