# -*- coding: utf-8 -*-
"""配置文件健壮性回归：config/ 里的文件被写坏 / 手改坏时，程序不能启动即崩、不能丢数据、不能连不上。

运行：python tests/robustness_test.py
覆盖：
  - sessions.json 写了一半 / 形状不对 → 原文件挪开留底（*.corrupt-时间戳），从空的开始，
    不被下一次保存覆盖成「没有会话」
  - sessions.json 条目残缺 → 坏条目剔除、缺 id 的补上，按 id 查 / 改 / 删不崩
  - app.json 值类型不对 → 退回默认值
  - app.json 窗口几何 / 分隔条手改坏 → 主窗口照常建得起来
  - known_hosts 坏一行 → 挪开留底、从空文件重新记指纹，不再每次连接都失败
全部文件都落在临时目录，不碰真实配置。"""
import glob
import json
import os
import shutil
import sys
import tempfile
import traceback

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))          # mobalite/
sys.path.insert(0, BASE)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_FONTS = os.path.join(os.path.dirname(BASE), "_testfonts")    # 离屏平台要指定字体目录，同 v7_test
if os.path.isdir(_FONTS):
    os.environ.setdefault("QT_QPA_FONTDIR", _FONTS)

TMP = tempfile.mkdtemp(prefix="moyeterm_robust_")
for _d in os.listdir(tempfile.gettempdir()):                 # 上次没跑完留下的临时目录顺手清掉
    if _d.startswith("moyeterm_robust_") and _d != os.path.basename(TMP):
        shutil.rmtree(os.path.join(tempfile.gettempdir(), _d), ignore_errors=True)

from app import session_store                                  # noqa: E402
session_store.CONFIG_DIR = os.path.join(TMP, "config")
session_store.SESSIONS_FILE = os.path.join(session_store.CONFIG_DIR, "sessions.json")
session_store.APP_FILE = os.path.join(session_store.CONFIG_DIR, "app.json")
session_store.SYNTAX_CUSTOM_FILE = os.path.join(session_store.CONFIG_DIR, "syntax_custom.json")
session_store.KNOWN_HOSTS = os.path.join(session_store.CONFIG_DIR, "known_hosts")
session_store.LOG_DIR = os.path.join(TMP, "logs")
session_store.EDIT_DIR = os.path.join(TMP, "edit")

RESULTS = []
APP = None


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print("%s %s%s" % ("PASS" if ok else "FAIL", name,
                       ("  —— " + str(detail)) if detail and not ok else ""), flush=True)


def reset_config():
    """每个用例从干净的 config/ 开始。"""
    shutil.rmtree(session_store.CONFIG_DIR, ignore_errors=True)


def write_bytes(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def write_json(path, obj):
    write_bytes(path, json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def quarantined(path):
    return sorted(glob.glob(path + ".corrupt-*"))


# ---------------- sessions.json ----------------
def t_sessions_truncated():
    """写了一半的文件（断电 / 同步工具冲突）：留底 + 从空的开始，留底不能被后面的保存冲掉。"""
    from app.session_store import SessionStore
    reset_config()
    half = '{"sessions": [{"id": "s1", "name": "生产服务器", "host": "10.0.0.'
    write_bytes(session_store.SESSIONS_FILE, half.encode("utf-8"))
    st = SessionStore()
    check("写了一半的 sessions.json：按「没有会话」启动", st.all() == [])
    qs = quarantined(session_store.SESSIONS_FILE)
    check("写了一半的 sessions.json：原文件已挪开留底", not os.path.exists(session_store.SESSIONS_FILE)
          and len(qs) == 1)
    check("留底文件内容与原文件一致", qs and read_bytes(qs[0]) == half.encode("utf-8"))
    st.upsert({"name": "新会话", "host": "1.2.3.4"})
    check("之后的保存生成新文件，留底还在", os.path.exists(session_store.SESSIONS_FILE)
          and len(quarantined(session_store.SESSIONS_FILE)) == 1
          and len(st.all()) == 1)


def t_sessions_bad_shape():
    """合法 JSON 但形状不对：留底 + 从空的开始，不能因为按字典/下标去用而崩。"""
    from app.session_store import SessionStore
    for label, obj in (("sessions 不是列表", {"sessions": {"a": 1}}), ("整个是数组", [1, 2, 3])):
        reset_config()
        write_json(session_store.SESSIONS_FILE, obj)
        st = SessionStore()
        check("sessions.json %s：按「没有会话」启动" % label, st.all() == [])
        check("sessions.json %s：原文件已挪开留底" % label,
              not os.path.exists(session_store.SESSIONS_FILE)
              and len(quarantined(session_store.SESSIONS_FILE)) == 1)


def t_sessions_bad_entries():
    """条目残缺：非字典的剔除、缺 id 的补上；按 id 查 / 改 / 删都不崩。"""
    from app.session_store import SessionStore
    reset_config()
    write_json(session_store.SESSIONS_FILE, {"sessions": [
        {"name": "没有id", "host": "a"}, "junk", None, 7,
        {"id": "s2", "name": "好的", "host": "b"}]})
    st = SessionStore()
    allr = st.all()
    check("坏条目剔除、缺 id 的补上", [s.get("name") for s in allr] == ["没有id", "好的"]
          and all(isinstance(s.get("id"), str) and s["id"] for s in allr)
          and len({s["id"] for s in allr}) == 2, allr)
    check("没有条目被丢（文件是好的，不该留底）", not quarantined(session_store.SESSIONS_FILE))
    sid = allr[0]["id"]
    rec = st.get(sid)
    rec["name"] = "改过"
    st.upsert(rec)
    st.delete("s2")
    names = [s["name"] for s in st.all()]
    check("按 id 查 / 改 / 删不崩，结果正确", names == ["改过"] and len(SessionStore().all()) == 1, names)


def t_sessions_normal():
    """正常文件原样读出来（回归：别把好的弄坏）。"""
    from app.session_store import SessionStore
    reset_config()
    src = {"sessions": [{"id": "s1", "name": "甲", "host": "h1", "port": 2222, "auth": "key",
                         "password_enc": "x"},
                        {"id": "s2", "name": "乙", "host": "h2"}]}
    write_json(session_store.SESSIONS_FILE, src)
    st = SessionStore()
    check("正常的 sessions.json 原样读出", st.all() == src["sessions"])
    rec = {"name": "丙"}
    got = st.upsert(rec)
    check("新会话照常分配 id 并落盘", got["id"].startswith("s_")
          and len(SessionStore().all()) == 3 and not quarantined(session_store.SESSIONS_FILE))
    reset_config()
    write_json(session_store.SESSIONS_FILE, {})
    st = SessionStore()
    check("sessions.json 是空对象：按「没有会话」启动，不当成损坏", st.all() == []
          and os.path.exists(session_store.SESSIONS_FILE)
          and not quarantined(session_store.SESSIONS_FILE))


# ---------------- app.json ----------------
def t_settings_types():
    """值类型不对的退回默认值，类型对的保留。"""
    from app.session_store import AppSettings
    reset_config()
    write_json(session_store.APP_FILE, {"font_pt": "很大", "ime": "yes", "font_family": 123,
                                        "geometry": [7, 20, 1320, 790], "theme": "dark",
                                        "syntax": "cisco", "side_split": [200, 900]})
    s = AppSettings()
    check("app.json 类型不对的值退回默认", s.get("font_pt") == 11 and s.get("ime") is True
          and s.get("font_family") == "Consolas", dict(s.data))
    check("app.json 类型对的值保留", s.get("geometry") == [7, 20, 1320, 790]
          and s.get("theme") == "dark" and s.get("syntax") == "cisco")


def t_settings_junk():
    """整个文件不是对象：用默认设置启动。"""
    from app.session_store import AppSettings
    for label, data in (("数组", b"[1,2,3]"), ("半个", b'{"font_pt": 1'), ("空", b"")):
        reset_config()
        write_bytes(session_store.APP_FILE, data)
        try:
            s = AppSettings()
            check("app.json %s：用默认设置启动" % label, s.get("font_pt") == 11 and s.get("syntax") == "keywords")
        except Exception as e:
            check("app.json %s：用默认设置启动" % label, False, repr(e))


def t_bad_geometry():
    """窗口几何 / 分隔条被手改成奇怪的类型：主窗口照常建得起来。"""
    from app.mainwindow import MainWindow
    from app.session_store import AppSettings, SessionStore
    for bad in (12345, {"a": 1}, ["a", "b", "c", "d"], [10, 20, "x", "y"], "abcd", [[], (), {}, None],
                ["x", "y"]):
        reset_config()
        s = AppSettings()
        s.set("geometry", bad)
        s.set("side_split", bad)
        try:
            win = MainWindow(s, SessionStore())
            win.close()
            win.deleteLater()
            APP.processEvents()
            check("窗口几何/分隔条为 %r 时主窗口照常建立" % (bad,), True)
        except Exception as e:
            check("窗口几何/分隔条为 %r 时主窗口照常建立" % (bad,), False, "%s: %s" % (type(e).__name__, e))


# ---------------- known_hosts ----------------
def t_known_hosts():
    """known_hosts 坏一行：不再每次连接都失败；坏文件留底，新指纹照常往新文件里记。"""
    import paramiko
    from app import ssh_session
    reset_config()
    load = getattr(ssh_session, "load_known_hosts", None)
    if load is None:
        check("ssh_session 提供 load_known_hosts()", False, "没有这个函数")
        return
    check("没有 known_hosts 文件时什么都不做", load(paramiko.SSHClient()) is False
          and not os.path.exists(session_store.KNOWN_HOSTS))

    # 完好的那一行用 paramiko 现生成一个真 key，不凭记忆手写
    k = paramiko.ECDSAKey.generate()
    good = ("example.com %s %s\r\n" % (k.get_name(), k.get_base64())).encode("utf-8")
    write_bytes(session_store.KNOWN_HOSTS, good)
    c = paramiko.SSHClient()
    check("完好的 known_hosts 正常加载", load(c) is True and len(c.get_host_keys()) == 1
          and not quarantined(session_store.KNOWN_HOSTS))

    for label, data in (("base64 残缺", b"example.com ssh-ed25519 !!!not-base64!!!\n"),
                        ("二进制乱码", b"\x00\x01\x02\xff\xfe garbage \x9c\x8b\n")):
        write_bytes(session_store.KNOWN_HOSTS, data)
        c = paramiko.SSHClient()
        try:
            r = load(c)
            qs = quarantined(session_store.KNOWN_HOSTS)
            check("known_hosts %s：加载函数不抛异常" % label, r is False)
            check("known_hosts %s：坏文件已挪开留底" % label, len(qs) == 1 and read_bytes(qs[0]) == data)
            check("known_hosts %s：新建了空文件，之后的自动记录仍写回这里" % label,
                  os.path.exists(session_store.KNOWN_HOSTS)
                  and os.path.getsize(session_store.KNOWN_HOSTS) == 0
                  and getattr(c, "_host_keys_filename", None) == session_store.KNOWN_HOSTS)
        except Exception as e:
            check("known_hosts %s：加载函数不抛异常" % label, False, "%s: %s" % (type(e).__name__, e))


TESTS = (t_sessions_truncated, t_sessions_bad_shape, t_sessions_bad_entries, t_sessions_normal,
         t_settings_types, t_settings_junk, t_known_hosts)


def main():
    global APP
    from PySide6.QtWidgets import QApplication
    APP = QApplication(sys.argv)
    for fn in TESTS + (t_bad_geometry,):
        try:
            fn()
        except Exception:
            RESULTS.append(False)
            print("FAIL %s 抛异常\n%s" % (fn.__name__, traceback.format_exc()), end="", flush=True)
    print()
    bad = RESULTS.count(False)
    print("%s（%d 项，失败 %d）" % ("ALL PASS" if not bad else "FAILED", len(RESULTS), bad))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
