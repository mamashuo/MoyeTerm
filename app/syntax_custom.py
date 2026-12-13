# -*- coding: utf-8 -*-
"""自定义关键字着色（对应 MobaXterm 的「自定义语法高亮」）。

规则存在 config/syntax_custom.json：
{
  "base": "keywords",     # 叠加在哪套内置定义之上（off = 只用自己的关键字）
  "ci": true,             # 「不区分大小写」的默认值（每条规则可以单独改）
  "rules": [
    {"text": "connection refused", "color": "red", "match": "word",
     "ci": true, "bold": false, "underline": false}
  ]
}

match：word  = 整词（短语按空白拆开，词间允许几个空格）
      sub   = 子串（出现在哪都算）
      regex = 正则表达式
color：调色板名（red / green / yellow / blue / magenta / cyan / url）或 #rrggbb。
自定义规则优先于内置定义：同一段文字两边都命中时，用自定义的颜色。
"""
import json
import os
import re

from . import session_store

KINDS = (("word", "整词"), ("sub", "子串"), ("regex", "正则"))
_KIND_LABEL = dict(KINDS)

# 取色器里预置的颜色：前几个是着色槽的名字（跟主题深浅走），后面是固定色
PALETTE = [("red", "红"), ("green", "绿"), ("yellow", "黄"), ("blue", "蓝"),
           ("magenta", "洋红"), ("cyan", "青"), ("#e67e22", "橙"),
           ("#8e44ad", "紫"), ("#16a085", "蓝绿"), ("#e84393", "粉"),
           ("#8d6e63", "棕"), ("#7f8c8d", "灰")]

DEFAULT = {
    "base": "keywords",
    "ci": True,
    "rules": [
        {"text": "timeout", "color": "yellow", "match": "word"},
        {"text": "killed", "color": "red", "match": "word"},
        {"text": "retry", "color": "cyan", "match": "word"},
    ],
}

_UNDERLINE = 1
_BOLD = 2


def _norm(cfg):
    # 配置在模块导入时就会被读取；文件被手改成别的形状也不能抛异常，否则整个程序起不来
    if not isinstance(cfg, dict):
        return _norm(DEFAULT)
    cfg = dict(cfg)
    base = cfg.get("base")
    cfg["base"] = base if isinstance(base, str) and base else "off"
    cfg["ci"] = bool(cfg.get("ci", True))
    rules = []
    raw = cfg.get("rules")
    for r in (raw if isinstance(raw, (list, tuple)) else []):
        if not isinstance(r, dict) or not str(r.get("text") or "").strip():
            continue
        rules.append({
            "text": str(r["text"]),
            "color": str(r.get("color") or "red"),
            "match": r.get("match") if r.get("match") in _KIND_LABEL else "word",
            "ci": r.get("ci"),
            "bold": bool(r.get("bold")),
            "underline": bool(r.get("underline")),
        })
    cfg["rules"] = rules
    return cfg


def load():
    """读 config/syntax_custom.json；没有或坏了就用出厂示例。"""
    path = session_store.SYNTAX_CUSTOM_FILE
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return _norm(json.load(f))
        except (OSError, ValueError):
            pass
    return _norm(DEFAULT)


def save(cfg):
    cfg = _norm(cfg)
    os.makedirs(os.path.dirname(session_store.SYNTAX_CUSTOM_FILE), exist_ok=True)
    tmp = session_store.SYNTAX_CUSTOM_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, session_store.SYNTAX_CUSTOM_FILE)
    return cfg


def _gates(text):
    """给子串/整词规则一个「起始子串」门控：行里没有这个子串就不跑正则。"""
    head = text.lstrip()[:2]
    if len(head) < 2 or not head.isascii() or not head.isalnum():
        return None
    return (head.lower(), head.upper(), head[:1].upper() + head[1:].lower())


def compile_rule(rule, default_ci=True):
    """一条规则 -> (颜色, 编译好的正则, 门控, flags)。正则写错会抛 re.error。"""
    from . import syntax
    text = str(rule.get("text") or "").strip()
    if not text:
        raise ValueError("关键字为空")
    ci = rule.get("ci")
    ci = default_ci if ci is None else bool(ci)
    reflags = re.IGNORECASE if ci else 0
    kind = rule.get("match") or "word"
    if kind == "regex":
        rx = re.compile(text, reflags)
        gates = None
    elif kind == "sub":
        rx = re.compile(re.escape(text), reflags)
        gates = _gates(text)
    else:
        pat = r"\s+".join(re.escape(p) for p in text.split())
        if re.match(r"[A-Za-z0-9_]", text[0]):
            pat = r"(?<![A-Za-z0-9_&-])(?:" + pat + ")"   # 左边不能紧贴字母数字
        if re.match(r"[A-Za-z0-9_]", text[-1]):
            pat += r"(?![A-Za-z0-9_-])"                  # 右边不能紧贴字母数字
        rx = re.compile(pat, reflags)
        gates = _gates(text)
    flags = 0
    if rule.get("bold"):
        flags |= _BOLD
    if rule.get("underline"):
        flags |= _UNDERLINE
    color = str(rule.get("color") or "red")
    if not color.startswith("#"):
        color = color if color in ("red", "green", "yellow", "blue", "magenta", "cyan", "url") \
            else "red"
    return color, rx, gates, flags


def build(cfg):
    """由规则生成一套着色定义（key = custom）。"""
    from . import syntax
    cfg = _norm(cfg)
    base = syntax._DEFS.get(cfg["base"])
    if base is not None and base.key == "custom":
        base = None
    # 写坏的规则（正则语法错等）跳过：不能让一条规则把整个程序拖到起不来。
    # 「自定义关键字」对话框打开时会逐条校验并标红，用户照着改即可。
    regexes = []
    for r in cfg["rules"]:
        try:
            regexes.append(compile_rule(r, cfg["ci"]))
        except (re.error, ValueError, TypeError, OverflowError, RecursionError):
            continue
    regexes = tuple(regexes)

    def scan(text, _regexes=regexes, _base=base):
        if not text.strip():
            return ()
        taken = bytearray(len(text))
        out = []
        for color, rx, gates, flags in _regexes:
            if gates and not any(g in text for g in gates):
                continue
            for m in rx.finditer(text):
                s, e = m.span()
                if e <= s or 1 in taken[s:e]:
                    continue
                taken[s:e] = b"\x01" * (e - s)
                out.append((s, e, color, flags))
        if _base is not None:
            for s, e, color, flags in _base.scan(text):
                if e <= s or 1 in taken[s:e]:
                    continue
                taken[s:e] = b"\x01" * (e - s)
                out.append((s, e, color, flags))
        out.sort()
        return tuple(out)

    n = len(regexes)
    if not n:
        desc = "还没有关键字。点「编辑关键字」添加。"
    else:
        title = base.title if base is not None else None
        desc = "%d 条自定义关键字" % n + ("，叠加在「%s」之上" % title if title else "，不叠加内置定义")
    return syntax.Definition("custom", "自定义关键字", desc, scanner=scan)
