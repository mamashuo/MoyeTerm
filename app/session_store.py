# -*- coding: utf-8 -*-
"""会话与配置的持久化（config/ 目录，便携式，跟软件走）。"""
import json
import os
import shutil
import sys
import time

from . import secure_store


def _app_root():
    """软件所在目录（便携式：config/ logs/ 都跟着它走）。

    打成 PyInstaller 单文件 exe 后，模块的 __file__ 指向每次启动临时解压、
    退出即删的 _MEIPASS 目录——按它算会把 config 也放进临时目录，一退出就丢。
    所以 frozen 时一律以 exe 自身所在目录为准。"""
    if getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


APP_DIR = _app_root()
CONFIG_DIR = os.path.join(APP_DIR, "config")
SESSIONS_FILE = os.path.join(CONFIG_DIR, "sessions.json")
APP_FILE = os.path.join(CONFIG_DIR, "app.json")
SYNTAX_CUSTOM_FILE = os.path.join(CONFIG_DIR, "syntax_custom.json")
KNOWN_HOSTS = os.path.join(CONFIG_DIR, "known_hosts")
LOG_DIR = os.path.join(APP_DIR, "logs")
EDIT_DIR = os.path.join(CONFIG_DIR, "edit")
DOWNLOAD_DIR = os.path.join(APP_DIR, "downloads")     # TFTP 下载的缺省保存目录

_DEFAULT_APP = {
    "font_family": "Consolas",
    "font_pt": 11,
    "theme": "auto",        # auto=跟随系统 / light=浅色 / dark=夜间
    "syntax": "keywords",   # 终端语法高亮定义（syntax.ORDER 的键），默认同 MobaXterm
    # sidebar_visible 不再进默认值：会话栏每次打开都显示，显隐不记忆
    "transfer_visible": False,
    "ime": True,            # 终端允许输入法（关掉 = 按键不进输入法，英文直通）
    "geometry": None,
    "splitter": None,
    "side_split": None,     # 会话栏 | 主区 分隔条位置
}


def _ensure_dirs():
    for d in (CONFIG_DIR, LOG_DIR, EDIT_DIR):
        os.makedirs(d, exist_ok=True)


def quarantine(path):
    """读不出来的配置文件挪开留底（改名成 *.corrupt-时间戳）。

    不挪的话程序只能按「空的」继续跑，下一次保存就把它覆盖成空的，
    里头可能还救得回来的会话 / 指纹就彻底没了。"""
    try:
        os.replace(path, "%s.corrupt-%s" % (path, time.strftime("%Y%m%d-%H%M%S")))
    except OSError:
        pass


class SessionStore:
    """sessions.json：会话列表；密码走 DPAPI。"""

    def __init__(self):
        _ensure_dirs()
        self._sessions = []
        self._load()

    def _load(self):
        if not os.path.exists(SESSIONS_FILE):
            return
        try:
            with open(SESSIONS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            raw = data.get("sessions", [])
            if not isinstance(raw, list):
                raise ValueError("sessions 不是一个列表")
        except Exception:
            # 写了一半 / 编码不对 / 形状不对：原文件挪开留底，从空的开始
            quarantine(SESSIONS_FILE)
            return
        for s in raw:
            # 条目不是字典的丢掉；缺 id 的补一个——后面全是按 id 找会话，缺了会崩
            if isinstance(s, dict):
                if not s.get("id"):
                    s["id"] = self._new_id()
                self._sessions.append(s)

    def _new_id(self):
        used = {s.get("id") for s in self._sessions}
        while True:
            sid = "s_%d" % int(time.time() * 1000)
            if sid not in used:
                return sid
            time.sleep(0.002)

    def save(self):
        tmp = SESSIONS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"sessions": self._sessions}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, SESSIONS_FILE)

    def all(self):
        return [dict(s) for s in self._sessions]

    def get(self, sid):
        for s in self._sessions:
            if s["id"] == sid:
                return dict(s)
        return None

    def upsert(self, rec: dict):
        rec = dict(rec)
        if not rec.get("id"):
            rec["id"] = self._new_id()
            rec["created"] = time.strftime("%Y-%m-%d %H:%M:%S")
        for i, s in enumerate(self._sessions):
            if s["id"] == rec["id"]:
                # 对话框里留空的密码 / 密钥口令 = 沿用已保存的；但只在用户还要「记住」时才留：
                # 取消勾选「记住密码」之后，下次保存就把存过的密码抹掉
                if rec.get("save_password") and not rec.get("password_enc") and s.get("password_enc"):
                    rec["password_enc"] = s["password_enc"]
                if rec.get("save_key_pass") and not rec.get("key_pass_enc") and s.get("key_pass_enc"):
                    rec["key_pass_enc"] = s["key_pass_enc"]
                self._sessions[i] = rec
                break
        else:
            self._sessions.append(rec)
        self.save()
        return rec

    def delete(self, sid):
        self._sessions = [s for s in self._sessions if s["id"] != sid]
        self.save()

    # ---- 密码 ----
    @staticmethod
    def set_secret(rec: dict, field: str, plain: str):
        rec[field] = secure_store.protect_str(plain) if plain else ""

    @staticmethod
    def get_secret(rec: dict, field: str):
        enc = rec.get(field) or ""
        if not enc:
            return ""
        return secure_store.unprotect_str(enc) or ""


class AppSettings:
    """app.json：窗口几何、字体、面板可见性等。"""

    def __init__(self):
        _ensure_dirs()
        self.data = dict(_DEFAULT_APP)
        if os.path.exists(APP_FILE):
            try:
                with open(APP_FILE, "r", encoding="utf-8") as f:
                    self.data.update(json.load(f))
            except Exception:
                pass
        # 手改过的值类型不对（比如把字号写成字符串）就退回默认值：
        # 这些值后面都是按类型直接用的，类型错了会在启动 / 用到时崩
        for k, default in _DEFAULT_APP.items():
            if default is not None and type(self.data.get(k)) is not type(default):
                self.data[k] = default

    def get(self, k):
        return self.data.get(k, _DEFAULT_APP.get(k))

    def set(self, k, v):
        self.data[k] = v

    def save(self):
        tmp = APP_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, APP_FILE)


def new_session_log_path(name: str) -> str:
    _ensure_dirs()
    safe = "".join(c for c in name if c.isalnum() or c in "-_@.") or "session"
    ts = time.strftime("%Y%m%d-%H%M%S")
    path = os.path.join(LOG_DIR, "%s_%s.log" % (safe, ts))
    n = 2
    while os.path.exists(path):     # 同一秒里停了又开：另起一个文件，不接着往上一个里写
        path = os.path.join(LOG_DIR, "%s_%s_%d.log" % (safe, ts, n))
        n += 1
    return path


def clear_edit_dir():
    """清空远程编辑临时目录。"""
    if os.path.isdir(EDIT_DIR):
        shutil.rmtree(EDIT_DIR, ignore_errors=True)
    os.makedirs(EDIT_DIR, exist_ok=True)
