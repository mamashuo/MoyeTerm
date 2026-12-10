# -*- coding: utf-8 -*-
"""v7 新功能的离线测试：本地终端、日志指示器。

  A. shell 检测：找到的 shell、挑选规则、启动参数、WSL 的用法文本不被当成发行版
  B. 本地路径：面板写法（正斜杠）<-> 系统写法、根目录、上级、盘符根
  C. 本地文件适配器：列目录 / 权限 / 属主 / 复制（带进度）/ 改名 / 删除 / 回收站 / 传输队列
  D. 终端截获 shell 上报的当前目录（OSC 9;9 / 7 / 1337），序列被拆在两块输出里也能认
  E. 括号粘贴：远端开了 2004 才包 ESC[200~ … ESC[201~
  F. 本地会话 + 真的伪终端：cmd / PowerShell 起、cd、目录上报、exit、手动关、日志、启动失败
  G. 主窗口：本地终端按钮和下拉、标签页、文件面板跟着终端走、面板里复制 / 删除、重开 / 关闭
  H. 日志指示器：出现 / 跟随标签 / 菜单 / 复制路径 / 停止 / 重连另起文件
  I. 协议登记：local 不进新建会话的协议页；远程文件面板的路径钩子还是 POSIX 的
  J. v8 六条修正：浅色亮黄改黑、选区白屏、属主列显示用户、登录查磁盘、退出按钮；
     v9 再查：退出按钮文字居中、自带配色直选、菜单栏已删 / 会话栏默认显示 / 工具栏无断开按钮
运行：python tests/v7_test.py [测试依赖目录]
"""
import base64
import faulthandler
import json
import os
import shutil
import stat as statmod
import struct
import sys
import tempfile
import threading
import time
import traceback

faulthandler.enable(all_threads=True)

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))          # mobalite/
TASK = os.path.dirname(BASE)
sys.path.insert(0, BASE)
DEPS = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(TASK, "_testdeps")
sys.path.insert(0, DEPS)
_FONTS = os.path.join(TASK, "_testfonts")
if os.path.isdir(_FONTS):
    os.environ.setdefault("QT_QPA_FONTDIR", _FONTS)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

def _rm_tree(path):
    """删目录，连只读的也删：C 节故意建的 ro.txt 用普通 rmtree 删不掉，跑一半中断就会一直留在 Temp 里。"""
    def _writable(fn, p, _exc):
        try:
            os.chmod(os.path.dirname(p), 0o700)
            os.chmod(p, 0o700)
        except OSError:
            pass
        fn(p)
    try:
        shutil.rmtree(path, onexc=_writable)
    except OSError:
        pass


TMP = tempfile.mkdtemp(prefix="mobalite_v7_")
# 上一次没跑完留下的临时目录（里面可能有几十 MB 的测试文件）顺手清掉
for _d in os.listdir(tempfile.gettempdir()):
    if _d.startswith("mobalite_v7_") and os.path.join(tempfile.gettempdir(), _d) != TMP:
        _rm_tree(os.path.join(tempfile.gettempdir(), _d))
from app import session_store                                  # noqa: E402
session_store.CONFIG_DIR = os.path.join(TMP, "config")
session_store.SESSIONS_FILE = os.path.join(session_store.CONFIG_DIR, "sessions.json")
session_store.APP_FILE = os.path.join(session_store.CONFIG_DIR, "app.json")
session_store.KNOWN_HOSTS = os.path.join(session_store.CONFIG_DIR, "known_hosts")
session_store.LOG_DIR = os.path.join(TMP, "logs")
session_store.EDIT_DIR = os.path.join(TMP, "edit")

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt       # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent       # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox, QToolButton       # noqa: E402

RESULTS = []
QT_ERRORS = []
NOMOD = Qt.KeyboardModifier.NoModifier
LEFT = Qt.MouseButton.LeftButton
NOBTN = Qt.MouseButton.NoButton


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print("%s %s%s" % ("PASS" if ok else "FAIL", name,
                       ("  —— " + str(detail)) if detail and not ok else ""), flush=True)


def _hook(*exc):
    text = "".join(traceback.format_exception(*exc))
    QT_ERRORS.append(text)
    print(text, end="", flush=True)


sys.excepthook = _hook
APP = QApplication(sys.argv)


def pump(ms=60):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        APP.processEvents()
        time.sleep(0.005)


def wait_until(pred, timeout=10.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        APP.processEvents()
        if pred():
            return True
        time.sleep(0.02)
    return False


def type_in(term, text):
    """像敲键盘一样把一串字敲进终端（不发回车）。自己发按键事件：QTest.keyClicks 只认 ASCII，
    碰到中文路径会直接断言中止。"""
    for ch in text:
        QCoreApplication.sendEvent(term, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, NOMOD, ch))
    APP.processEvents()


def enter(term):
    QCoreApplication.sendEvent(term, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, NOMOD, "\r"))
    APP.processEvents()


def press(term, key, text):
    """按一个有专门键码的键（R / Q / 回车…）：断开后的快捷键认的是键码，不是打出来的字。"""
    QCoreApplication.sendEvent(term, QKeyEvent(QEvent.Type.KeyPress, key, NOMOD, text))
    APP.processEvents()


def conpty_threads():
    return [t.name for t in threading.enumerate() if t.name.startswith("conpty")]


# ---------- 回收站清场（只动原路径在测试临时目录里的项） ----------
BIN_ROOT = os.path.join("C:\\", "$Recycle.Bin")


def bin_items():
    """[(记录文件, 数据文件, 原路径)]。$I 文件（Win10 版本 2）：24 字节的头之后是路径长度
    和 UTF-16LE 的原路径。别的用户的回收站列不了，跳过。"""
    out = []
    if not os.path.isdir(BIN_ROOT):
        return out
    for sid in os.listdir(BIN_ROOT):
        d = os.path.join(BIN_ROOT, sid)
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for name in names:
            if not name.startswith("$I"):
                continue
            info = os.path.join(d, name)
            try:
                with open(info, "rb") as f:
                    head = f.read(28)
                    if len(head) < 28:
                        continue
                    ver, _size, _when = struct.unpack("<qqq", head[:24])
                    if ver == 2:
                        (n,) = struct.unpack("<i", head[24:28])
                        orig = f.read(n * 2).decode("utf-16-le").rstrip("\0")
                    else:
                        orig = f.read(520).decode("utf-16-le").rstrip("\0")
            except (OSError, ValueError, struct.error):
                continue
            out.append((info, os.path.join(d, "$R" + name[2:]), orig))
    return out


def _norm_prefix(prefix):
    return prefix.replace("\\", "/").lower().rstrip("/") + "/"


def bin_under(prefix):
    """回收站里原路径在 prefix 目录下的项（原路径的文件名，排好序）。斜杠方向随便。"""
    p = _norm_prefix(prefix)
    return sorted(os.path.basename(o) for _i, _d, o in bin_items()
                  if o.replace("\\", "/").lower().startswith(p))


def bin_purge(prefix):
    p = _norm_prefix(prefix)
    n = 0
    for info, data, orig in bin_items():
        if not orig.replace("\\", "/").lower().startswith(p):
            continue
        if os.path.isdir(data):
            shutil.rmtree(data, ignore_errors=True)
        elif os.path.exists(data):
            try:
                os.unlink(data)
            except OSError:
                pass
        try:
            os.unlink(info)
        except OSError:
            pass
        n += 1
    return n


def section_a():
    from app import local_shells
    print("== A. shell 检测 ==", flush=True)
    shells = local_shells.detect_shells()
    ids = [s["id"] for s in shells]
    check("检测到至少一个 shell", len(shells) >= 1, shells)
    check("每条都有 id / title / kind / path，主程序都在",
          all({"id", "title", "kind", "path"} <= set(s) and os.path.isfile(s["path"]) for s in shells))
    check("id 不重复", len(ids) == len(set(ids)), ids)
    check("Windows CMD 一定找得到", "cmd" in ids, ids)
    check("wsl 的用法文本没有被当成发行版",
          all(not s["title"].endswith(("\uff1a", "\u3002")) and not s["id"].startswith("wsl:-")
              for s in shells if s["kind"] == "wsl"), ids)
    check("WSL 发行版名每一条都像名字（没装的话是空的）",
          all("\n" not in d and " " not in d for d in local_shells._wsl_distros()))
    check("pick：上次用的还在就用它", local_shells.pick(shells, "cmd")["id"] == "cmd")
    ps = local_shells.shell_by_id(shells, "powershell")
    want = "powershell" if ps else ids[0]
    check("pick：记着的那个没了，退回 Windows PowerShell（没有就第一个）",
          local_shells.pick(shells, "wsl:nope")["id"] == want, want)
    check("pick：一个都没有返回 None", local_shells.pick([], "cmd") is None)
    check("default_shell 和 pick 一致", local_shells.default_shell()["id"] == want)
    cmd = local_shells.shell_by_id(shells, "cmd")
    argv, env = local_shells.launch(cmd)
    check("cmd：直接起，环境变量 PROMPT 里带目录上报、提示符照旧",
          argv == [cmd["path"]] and ']9;9;"$P"' in env["PROMPT"] and env["PROMPT"].endswith("$P$G"), env)
    if ps:
        argv, env = local_shells.launch(ps)
        script = base64.b64decode(argv[-1]).decode("utf-16-le")
        check("PowerShell：-NoLogo -NoExit -EncodedCommand，脚本里包了 prompt 并报目录、原来的 prompt 照调",
              argv[:4] == [ps["path"], "-NoLogo", "-NoExit", "-EncodedCommand"] and "]9;9;" in script
              and "function global:prompt" in script and "__mobalite_prompt0" in script and env == {},
              argv[:4])
    fake_wsl = {"id": "wsl:Ubuntu", "title": "WSL - Ubuntu", "kind": "wsl", "path": local_shells.WSL_EXE,
                "distro": "Ubuntu"}
    old = os.environ.get("WSLENV")
    try:
        os.environ["WSLENV"] = "FOO/p"
        argv, env = local_shells.launch(fake_wsl)
        check("WSL：--cd ~ -d 发行版；WSLENV 接上原有的；PROMPT_COMMAND 带进发行版",
              argv[-4:] == ["--cd", "~", "-d", "Ubuntu"]
              and env["WSLENV"] == "FOO/p;PROMPT_COMMAND" and "wslpath" in env["PROMPT_COMMAND"], env)
        os.environ["WSLENV"] = "PROMPT_COMMAND/u"
        _a, env = local_shells.launch(fake_wsl)
        check("WSL：WSLENV 里已经有 PROMPT_COMMAND 就不重复", env["WSLENV"] == "PROMPT_COMMAND/u")
    finally:
        if old is None:
            os.environ.pop("WSLENV", None)
        else:
            os.environ["WSLENV"] = old
    fake_bash = {"id": "bash:C:\\x", "title": "Git Bash", "kind": "bash", "path": "C:\\x\\bash.exe"}
    argv, env = local_shells.launch(fake_bash)
    check("bash：--login -i，PROMPT_COMMAND 用 cygpath 报目录",
          argv == ["C:\\x\\bash.exe", "--login", "-i"] and "cygpath -m" in env["PROMPT_COMMAND"], argv)
    check("_encoded 是 UTF-16LE 的 base64",
          local_shells._encoded("ab") == base64.b64encode("ab".encode("utf-16-le")).decode())
    return shells


def section_b():
    from app import local_fs
    print("== B. 本地路径 ==", flush=True)
    check("面板写法 -> 系统写法", local_fs.to_win("C:/Users/x/a.txt") == "C:\\Users\\x\\a.txt"
          and local_fs.to_win("//srv/share/x") == "\\\\srv\\share\\x")
    check("传输队列拼出来的 /C:/x 也认", local_fs.to_win("/C:/x/y") == "C:\\x\\y")
    check("系统写法 -> 面板写法，盘符根带斜杠", local_fs.to_panel("C:\\x") == "C:/x"
          and local_fs.to_panel("C:\\") == "C:/")
    check("规范化：绝对路径、去掉 ..、盘符大写、斜杠统一",
          local_fs.normalize("c:/users/../x") == "C:/x" and local_fs.normalize("C:") == "C:/"
          and local_fs.normalize("\\\\srv\\share\\d") == "//srv/share/d"
          and local_fs.normalize(TMP).lower() == os.path.realpath(TMP).replace("\\", "/").lower(),
          (local_fs.normalize("c:/users/../x"), local_fs.normalize(TMP)))
    short = next((p for p in (os.environ.get("TEMP"), os.environ.get("TMP")) if p and "~" in p), None)
    check("8.3 短路径（ADMINI~1）换成长路径；换不了的原样返回",
          (local_fs.normalize(short) == os.path.realpath(short).replace("\\", "/") if short else True)
          and local_fs.normalize("C:/no~such~dir") == "C:/no~such~dir"
          and local_fs.normalize(TMP) == local_fs.normalize(os.path.realpath(TMP)),
          (short, local_fs.normalize(short) if short else None))
    check("什么算根：盘符根和共享根", local_fs.is_root("C:/") and local_fs.is_root("//srv/share")
          and not local_fs.is_root("C:/x") and not local_fs.is_root("//srv/share/x"))
    check("上级目录；已经在根上还是根", local_fs.parent("C:/x/y") == "C:/x"
          and local_fs.parent("C:/") == "C:/" and local_fs.parent("//srv/share/x") == "//srv/share/")
    check("拼路径、盘符根", local_fs.join("C:/", "a b.txt") == "C:/a b.txt"
          and local_fs.join("C:/x", "y") == "C:/x/y" and local_fs.drive_root("D:/x/y") == "D:/"
          and local_fs.drive_root("//srv/share/a/b") == "//srv/share/")
    home = local_fs.home()
    check("用户目录是面板写法", home[1:3] == ":/" and "\\" not in home, home)
    return local_fs


def section_c(local_fs):
    print("== C. 本地文件适配器 ==", flush=True)
    fs = local_fs.LocalFs()
    check("适配器能当上下文管理器；不要求传输队列先建目录", fs.needs_dirs is False)
    with local_fs.LocalFs() as f2:
        f2.listdir_attr(local_fs.home())
    d = os.path.join(TMP, "lfs", "子目录 二")
    os.makedirs(d)
    open(os.path.join(d, "a.txt"), "w", encoding="utf-8").write("hello")
    open(os.path.join(d, "中文 名.txt"), "w", encoding="utf-8").write("中")
    open(os.path.join(d, "run.bat"), "w").write("@echo off")
    ro = os.path.join(d, "ro.txt")
    open(ro, "w").write("r")
    os.chmod(ro, statmod.S_IREAD)
    os.mkdir(os.path.join(d, "folder"))
    rd = local_fs.normalize(d)
    names = {e.filename: e for e in fs.listdir_iter(rd)}
    check("列目录：文件和文件夹都在，中文名、空格没问题",
          set(names) == {"a.txt", "中文 名.txt", "run.bat", "ro.txt", "folder"}, sorted(names))
    check("合成的权限位：txt 644、bat 755、只读 444、目录 755；mode_real 都是真的",
          statmod.S_IMODE(names["a.txt"].st_mode) == 0o644
          and statmod.S_IMODE(names["run.bat"].st_mode) == 0o755
          and statmod.S_IMODE(names["ro.txt"].st_mode) == 0o444
          and statmod.S_IMODE(names["folder"].st_mode) == 0o755 and statmod.S_ISDIR(names["folder"].st_mode)
          and all(e.mode_real for e in names.values()),
          {k: oct(v.st_mode) for k, v in names.items()})
    check("大小、时间；目录不报大小", names["a.txt"].st_size == 5 and names["folder"].st_size == 0
          and names["a.txt"].st_mtime > 1_500_000_000)
    check("属主查得到（自己建的文件属主是自己）", bool(names["a.txt"].owner) and "—" not in names["a.txt"].owner,
          names["a.txt"].owner)
    check("listdir_attr 和 listdir_iter 一样", [e.filename for e in fs.listdir_attr(rd)]
          == [e.filename for e in fs.listdir_iter(rd)])
    st = fs.stat(rd + "/a.txt")
    check("stat 跟随到文件", st.filename == "a.txt" and st.st_size == 5)
    for label, fn, kind in (("stat", lambda: fs.stat(rd + "/nope"), "找不到"),
                            ("列目录", lambda: fs.listdir_attr(rd + "/nope"), "找不到"),
                            ("列目录", lambda: fs.listdir_attr("C:/System Volume Information"), "拒绝访问")):
        try:
            list(fn())
            if kind == "拒绝访问":
                print("      （这个账户连 System Volume Information 都能列，「拒绝访问」那一项跳过）")
            else:
                check("%s失败要抛 IOError" % label, False, "没抛")
        except IOError as e:
            msg = str(e)
            check("%s失败：IOError，一句话（「%s…」），没有 [Errno] 也没有「。：」" % (label, kind),
                  bool(msg) and kind in msg and "[Errno" not in msg and "。" not in msg, msg)
    # 该失败的要失败——都在临时目录里试（这个会话可能是管理员，别拿系统目录做实验）
    for label, fn, kind in (("mkdir 已有目录", lambda: fs.mkdir(rd), "已存在"),
                            ("rename 到已有的目录上", lambda: fs.rename(rd + "/a.txt", rd), ""),
                            ("rmdir 非空目录", lambda: fs.rmdir(rd), "")):
        try:
            fn()
            check("%s 要报错" % label, False, "没抛")
        except IOError as e:
            msg = str(e)
            check("%s：IOError，一句话，没有 [Errno] 也没有「。：」" % label,
                  bool(msg) and (not kind or kind in msg) and "[Errno" not in msg and "。" not in msg, msg)
    check("失败的调用没有改动任何东西", os.path.isfile(os.path.join(d, "a.txt")) and os.path.isdir(rd))
    fs.mkdir(rd + "/new")
    fs.rename(rd + "/new", rd + "/new2")
    check("mkdir / rename", os.path.isdir(os.path.join(d, "new2")) and not os.path.exists(os.path.join(d, "new")))
    fs.rmdir(rd + "/new2")
    check("rmdir", not os.path.exists(os.path.join(d, "new2")))
    marks = []
    fs.put(rd + "/a.txt", rd + "/../copy/deep/out.bin", callback=lambda a, b: marks.append((a, b)))
    out = os.path.join(TMP, "lfs", "copy", "deep", "out.bin")
    check("put：自己把上层目录建出来；进度从 0 到总长", os.path.exists(out) and marks[0][0] == 0
          and marks[-1][0] == marks[-1][1] == 5, marks)
    marks = []
    fs.get(rd + "/a.txt", os.path.join(TMP, "lfs", "back.txt"), callback=lambda a, b: marks.append((a, b)))
    check("get：进度；内容一样", open(os.path.join(TMP, "lfs", "back.txt")).read() == "hello"
          and marks[-1][0] == 5, marks)
    fs.unlink(rd + "/ro.txt")
    check("unlink：只读文件也能删（先去掉只读属性）", not os.path.exists(ro))
    fs.put(rd + "/a.txt", rd + "/folder/moved.txt")
    fs.remove(rd + "/folder/moved.txt")
    check("remove：删文件", not os.path.exists(os.path.join(d, "folder", "moved.txt")))

    class _S:
        def open_sftp(self):
            return local_fs.LocalFs()

    from app import transfer
    mgr = transfer.TransferManager(_S())
    job = mgr.enqueue("up", os.path.join(d, "a.txt"), rd + "/queue/ok/a.txt")
    check("传输队列：往不存在的目录里「复制」自己会建目录，任务完成",
          wait_until(lambda: job.finished, 10) and job.status == "完成"
          and os.path.exists(os.path.join(d, "queue", "ok", "a.txt")), job.status)
    big = os.path.join(TMP, "lfs", "big.bin")
    with open(big, "wb") as f:                  # 稀疏文件：占 512MB 的「长度」，不占时间也不占多少磁盘
        f.seek(512 * 1024 * 1024 - 1)
        f.write(b"\0")
    job = mgr.enqueue("down", os.path.join(TMP, "lfs", "copybig.bin"), local_fs.normalize(big))
    check("传输队列：拷到一半能取消", wait_until(lambda: job.done > 0, 10)
          and (mgr.cancel(job), wait_until(lambda: job.finished, 10))[1] and job.status == "已取消"
          and 0 < job.done < job.size, (job.status, job.done, job.size))
    try:
        os.unlink(os.path.join(TMP, "lfs", "copybig.bin"))
    except OSError:
        pass
    job = mgr.enqueue("down", os.path.join(TMP, "lfs", "x.bin"), rd + "/nope.bin")
    check("传输队列：源文件没了 -> 失败，一句话",
          wait_until(lambda: job.finished, 10) and job.status.startswith("失败")
          and "[Errno" not in job.status and "。" not in job.status, job.status)
    mgr.close()

    v1 = os.path.join(TMP, "lfs", "v1.txt")
    v2 = os.path.join(TMP, "lfs", "v2dir", "v2.txt")
    open(v1, "w").write("1")
    os.makedirs(os.path.dirname(v2))
    open(v2, "w").write("2")
    lfs = local_fs.normalize(os.path.join(TMP, "lfs"))       # 回收站里记的是长路径
    got = local_fs.recycle([local_fs.to_win(local_fs.normalize(v1)), local_fs.to_win(local_fs.normalize(v2))])
    check("recycle：移到回收站，原处没有了", got and not os.path.exists(v1) and not os.path.exists(v2))
    check("回收站里能找到原路径（能还原）", bin_under(lfs) == ["v1.txt", "v2.txt"], bin_under(lfs))
    check("recycle：空列表算成功；不存在的路径返回 False",
          local_fs.recycle([]) is True and local_fs.recycle([os.path.join(TMP, "lfs", "nope.txt")]) is False)
    check("清场：把测试扔进回收站的两项删掉", bin_purge(lfs) == 2 and bin_under(lfs) == [])
    return local_fs.normalize(d)


def section_d():
    from app.terminal import TerminalWidget, _osc_cwd
    print("== D. 目录上报的截获 ==", flush=True)
    E = b"\x1b"
    cases = [
        (b'9;9;"C:\\Users\\x"', "C:/Users/x"), (b"9;9;C:\\Windows\\System32", "C:/Windows/System32"),
        (b"1337;CurrentDir=D:/work", "D:/work"), (b"7;file://localhost/C:/Users/x", "C:/Users/x"),
        (b"7;file:///C:/Users/a%20b", "C:/Users/a b"),
        ("0;管理员: cmd.exe".encode("utf-8"), ""), (b"7;file://host/home/u", ""),
        (b"9;9;/mnt/c/x", ""), (b"9;9;", ""), (b"9;9;relative\\path", ""),
    ]
    for body, want in cases:
        check("OSC %-36r -> %r" % (body, want), _osc_cwd(body) == want, _osc_cwd(body))
    check("半个 UTF-8 字符不崩", _osc_cwd(b"9;9;C:\\x\xe4") == "")
    t = TerminalWidget()
    got = []
    t.sig_cwd.connect(got.append)
    t.feed(E + b']9;9;"C:\\Users"\x07')
    check("没打开 track_cwd 不发信号", got == [])
    t.track_cwd = True
    t.feed(b"abc" + E + b']9;9;"C:\\Wi')
    check("序列没结束：先不发", got == [])
    t.feed(b'ndows"\x07def' + E + b"]9;9;C:\\Program Files" + E + b"\\ end")
    check("拼上下一块认出来；同一块里有两个报两次；BEL 和 ESC\\ 两种结尾都认",
          got == ["C:/Windows", "C:/Program Files"], got)
    check("目录上报那串字符不会画到屏幕上", "]9;9;" not in "\n".join(t.screen.display))
    t.feed(E + b"]0;title" + E + b"]9;9;\"C:\\x\"")
    check("残片前面隔着一个别的 OSC 也没关系（残片只留最后那一段）", t._osc_tail == E + b']9;9;"C:\\x"', t._osc_tail)
    t.feed(b"\x07 tail")
    check("补上结尾就认出来", got[-1] == "C:/x", got)
    t._osc_tail = E + b"]9;9;" + b"x" * 9000
    t.feed(b" more")
    check("残片太长（不可能是路径）就丢掉", t._osc_tail == b"", t._osc_tail[:40])
    t._osc_tail = E + b"]9;9;\"C:\\z"
    t.clear_screen()
    check("清屏把残片也清掉（之后那段不会被当成完整序列）", t._osc_tail == b"" and got[-1] == "C:/x", got)
    t2 = TerminalWidget()
    t2.track_cwd = True
    got2 = []
    t2.sig_cwd.connect(got2.append)
    for b in E + b']9;9;"C:\\a\\b\\c"\x1b\\':
        t2.feed(bytes([b]))                     # 一个字节一块：最碎的情况
    check("一个字节一块输出也能认出来", got2 == ["C:/a/b/c"], got2)
    t3 = TerminalWidget()
    t3.track_cwd = True
    got3 = []
    t3.sig_cwd.connect(got3.append)
    stream = (E + b']9;9;"D:\\x"\x07') * 5      # 每段 13 字节
    for cut in range(1, 13):                    # 切点落在段内的每一个位置上
        got3.clear()
        for i in range(0, len(stream), cut):
            t3.feed(stream[i:i + cut])
        if got3 != ["D:/x"] * 5:
            break
    check("任意切块：5 次上报一次不少（13 种切点都试了）", got3 == ["D:/x"] * 5, (cut, got3))
    t3._osc_tail = E + b"]9;9;\"C:\\a" + b"\xe4\xb8"        # 中文路径：一个汉字被拆成两半
    t3.feed(b"\xad\xe6\x96\x87\"\x07")
    check("UTF-8 的多字节字符被拆开也能拼回来", got3[-1] == "C:/a中文", got3[-1:])
    return TerminalWidget


def section_e():
    from app.terminal import TerminalWidget
    print("== E. 括号粘贴 ==", flush=True)
    sent = []
    t = TerminalWidget()
    t.sig_input.connect(sent.append)
    APP.clipboard().setText("echo a\r\necho b\n")
    t.paste()
    check("远端没开括号粘贴：和以前一样，换行变回车直接发", sent == [b"echo a\recho b\r"], sent)
    t.feed(b"\x1b[?2004h")
    t.paste()
    check("远端开了括号粘贴：整块包在 ESC[200~ … ESC[201~ 里，不会一行一行被执行",
          sent[-1] == b"\x1b[200~echo a\recho b\r\x1b[201~", sent[-1])
    t.feed(b"\x1b[?2004l")
    t.paste()
    check("远端关掉了就恢复直接发", sent[-1] == b"echo a\recho b\r", sent[-1])
    t.feed(b"\x1b[?2004h")
    t.clear_screen()
    t.paste()
    check("清屏（终端状态复位）后不会再包", sent[-1] == b"echo a\recho b\r", sent[-1])
    t.set_readonly(True)
    n = len(sent)
    t.paste()
    check("只读台不粘贴", len(sent) == n)


def section_f(shells, local_fs, home):
    from app.local_session import LocalSession
    from app.terminal import TerminalWidget
    print("== F. 本地会话 + 真伪终端 ==", flush=True)
    avail = {s["id"] for s in shells}
    for sid in ("cmd", "powershell"):
        if sid not in avail:
            continue
        title = local_shells_title(shells, sid)
        states, cwds, raw = [], [], []
        s = LocalSession({"protocol": "local", "shell": sid, "name": title})
        t0 = time.time()
        s.sig_state.connect(lambda st: states.append((st, round(time.time() - t0, 2))))
        term = TerminalWidget()
        term.track_cwd = True
        term.sig_cwd.connect(cwds.append)
        s.sig_state.connect(lambda st: term.set_connected(st == "connected"))
        s.sig_data.connect(term.feed)
        s.sig_data.connect(raw.append)
        term.sig_input.connect(s.write)
        s.start(110, 30)
        check("%s：start() 同步返回时已经 connected" % title,
              bool(states) and states[-1][0] == "connected" and s.is_connected, states)
        check("%s：shell 起在用户目录，第一次出提示符就报了当前目录" % title,
              wait_until(lambda: bool(cwds), 25) and cwds[0].lower().rstrip("/") == home.lower(),
              cwds[:2])
        with s.browse_sftp() as bf:
            check("%s：连着的时候能开文件适配器" % title, isinstance(bf, local_fs.LocalFs)
                  and len(bf.listdir_attr(home)) > 0)
        n = len(cwds)
        type_in(term, ("cd /d " if sid == "cmd" else "cd ") + "C:\\Windows")
        enter(term)
        check("%s：cd 之后报了新目录" % title,
              wait_until(lambda: len(cwds) > n, 15) and cwds[-1].lower() == "c:/windows", cwds[-2:])
        raw.clear()
        type_in(term, "cd" if sid == "cmd" else "(Get-Location).Path")
        enter(term)
        check("%s：shell 自己也认为在 C:\\Windows（不是我们单方面这么记）" % title,
              wait_until(lambda: b"c:\\windows" in b"".join(raw).lower(), 15), b"".join(raw)[-120:])
        logf = os.path.join(TMP, "logs", "%s.log" % sid)
        s.start_log(logf)
        type_in(term, "echo mobalite-log-marker")
        enter(term)
        check("%s：记录日志是原始字节流（敲的命令原样在里面）" % title,
              wait_until(lambda: os.path.exists(logf)
                         and b"mobalite-log-marker" in open(logf, "rb").read(), 15))
        type_in(term, "exit")
        enter(term)
        check("%s：敲 exit 自己退出，发 closed" % title,
              wait_until(lambda: states[-1][0] == "closed", 15) and not s.is_connected, states)
        check("%s：退出时日志文件关掉" % title, s._log_fh is None)
        try:
            s.browse_sftp()
            check("%s：退出后开文件适配器要报错" % title, False, "没抛")
        except OSError:
            check("%s：退出后开文件适配器要报错" % title, True)
    s = LocalSession({"protocol": "local", "shell": "cmd", "name": "cmd"})
    states = []
    s.sig_state.connect(states.append)
    s.start(100, 30)
    wait_until(lambda: s._pty is not None, 5)
    s.close()
    check("手动关：同步发 closed、closed_by_user，不算连着",
          states == ["connected", "closed"] and s.closed_by_user and not s.is_connected, states)
    s.start(100, 30)
    check("重开：同一个会话对象又是 connected", s.is_connected and states[-1] == "connected", states)
    s.close()
    import app.local_session as ls
    orig = ls.local_shells.launch
    ls.local_shells.launch = lambda *_a, **_k: (_ for _ in ()).throw(OSError("起不来 [WinError 5]"))
    try:
        s = LocalSession({"protocol": "local", "shell": "cmd", "name": "cmd"})
        errs, states = [], []
        s.sig_error.connect(errs.append)
        s.sig_state.connect(states.append)
        s.start(100, 30)
        check("启动失败：报「启动本地终端失败」+ closed，不算连着",
              bool(errs) and "启动本地终端失败" in errs[0] and states == ["closed"] and not s.is_connected,
              (errs, states))
    finally:
        ls.local_shells.launch = orig
    s = LocalSession({"protocol": "local", "shell": "wsl:not-installed"})
    check("参数里的 shell 不在了：用默认的", s.shell["id"] in avail, s.shell)
    check("会话和伪终端的线程都收干净了", wait_until(lambda: not conpty_threads(), 20), conpty_threads())


def local_shells_title(shells, sid):
    for s in shells:
        if s["id"] == sid:
            return s["title"]


def section_g(shells, d, local_fs, home, ps):
    from app import local_panel, protocols
    from app.local_panel import LocalPanel
    from app.mainwindow import MainWindow
    from app.session_store import AppSettings, SessionStore
    settings = AppSettings()
    store = SessionStore()
    win = MainWindow(settings, store)
    win._no_autocollapse = True
    win.resize(1500, 900)
    win.show()
    pump(150)
    marks = {}            # 标签页 -> 它的终端收到的目录上报

    def run_cmd(v, cmd, timeout=15.0):
        """在本地终端里敲一条命令并回车，等 shell 再出一次提示符（下一次目录上报）。"""
        n = len(marks[v])
        type_in(v.terminal, cmd)
        enter(v.terminal)
        return wait_until(lambda: len(marks[v]) > n, timeout)

    print("== G. 主窗口：本地终端 ==", flush=True)
    b = win.b_local
    check("工具栏最左边是「本地终端」分裂按钮（主体 + 小箭头菜单）",
          isinstance(b, QToolButton) and b.text() == "本地终端" and b.menu() is win.m_local
          and b.popupMode() == QToolButton.ToolButtonPopupMode.MenuButtonPopup and not b.icon().isNull()
          and win.findChild(QToolButton, "LocalBtn") is b and b.iconSize().width() == 18)
    check("欢迎页的提示里提到本地终端", "本地终端" in win.welcome.hint.text())
    # v9：菜单栏删了（入口都在工具栏 / 会话栏右键 / 终端右键 / 窗口叉叉）；
    # 会话栏打开就显示（显隐不再记忆到配置）；「关于」在工具栏最右。
    check("菜单栏删掉了",
          not any(c.metaObject().className() == "QMenuBar" for c in win.children()))
    check("打开就显示会话栏（显隐不再记忆）",
          win.sidebar.isVisible() and win.a_sidebar.isChecked(),
          (win.sidebar.isVisible(), win.a_sidebar.isChecked()))
    tb_texts = [a.text() for a in win.tb.actions()]
    check("工具栏最右是「关于」，且没有「断开 / 关闭」",
          bool(tb_texts) and tb_texts[-1] == "关于" and not {"断开", "关闭"} & set(tb_texts), tb_texts)
    win._fill_local_menu()
    acts = win.m_local.actions()
    checked = [a.text() for a in acts if a.isChecked()]
    check("下拉里是本机检测到的 shell；当前默认的那个打勾",
          [a.text() for a in acts] == [s["title"] for s in shells] and checked == [local_pick_title(shells)],
          ([a.text() for a in acts], checked))
    win.open_local_terminal("cmd")
    v = win.active_view()
    marks[v] = []
    v.terminal.sig_cwd.connect(marks[v].append)
    check("开出来一个标签页：标题是 shell 名、协议 local、左边是本地面板、会话键是「本地终端」",
          win.tabs.count() == 1 and win.tabs.tabText(0) == "Windows CMD" and v.protocol == "local"
          and isinstance(v.sftp, LocalPanel) and v.session_key() == "本地终端" and win.stack.currentIndex() == 1,
          (win.tabs.count(), win.tabs.tabText(0)))
    check("终端打开目录截获；断开后那套话换成「重新打开 / 关闭」",
          v.terminal.track_cwd and v.terminal.retry_text == "重新打开" and v.terminal.quit_text == "关闭"
          and "本地终端已退出" in v.terminal.gone_text and v.terminal._idle_icon == "local")
    check("选过的 shell 记进 app.json",
          json.load(open(session_store.APP_FILE, encoding="utf-8")).get("local_shell") == "cmd"
          and settings.get("local_shell") == "cmd")
    check("连上：状态灯、状态栏说的是本地终端的话，工具栏上也没有「断开 / 关闭」（v9 删了）",
          wait_until(lambda: v.state == "connected", 20) and win.led._text == "已连接 本地终端"
          and not {"断开", "关闭"} & {a.text() for a in win.tb.actions()}
          and not win.tabs.tabIcon(0).isNull()
          and win.lbl_term.isVisible() and win.lbl_term.text() == "%d×%d" % (v.terminal.cols, v.terminal.rows)
          and "本地终端已打开" in win.lbl_msg.text(),
          (v.state, win.led._text, [a.text() for a in win.tb.actions()], win.lbl_msg.text()))
    check("shell 第一次出提示符，左边的面板就落在用户目录（列表也出来了）",
          wait_until(lambda: v.sftp.cwd.lower() == home.lower() and v.sftp.stack.currentWidget() is v.sftp.view
                     and v.sftp._entries is not None and len(marks[v]) >= 1, 20),
          (v.sftp.cwd, v.sftp.hint.text(), marks[v][:2]))
    check("面板自己不知道 shell 在哪之前先去用户目录，跟上来之后不重复读",
          len(marks[v]) >= 1 and v.sftp._target.lower() == home.lower() and v.sftp._pending is None)
    check("路径栏显示 Windows 写法（反斜杠）", v.sftp.path_edit.text() == local_fs.to_win(v.sftp.cwd),
          v.sftp.path_edit.text())
    check("本地面板的路径钩子是 Windows 的；盘符根就是最上一层",
          v.sftp.root_path() == "C:/" and v.sftp._is_root("C:/") and not v.sftp._is_root("C:/x")
          and v.sftp._parent_of("C:/Windows") == "C:/" and v.sftp._parent_of("C:/") == "C:/"
          and v.sftp._norm_path("c:\\windows\\..") == "C:/" and v.sftp._join("C:/", "a.txt") == "C:/a.txt"
          and v.sftp.TEXT["edit"] == "打开" and v.sftp.TEXT["copy_to"] == "复制到…"
          and v.sftp.path_edit.placeholderText() == "本地路径，回车跳转"
          and v.sftp.b_root.toolTip() == "回到盘符根目录" and v.sftp.RESTORE_LAST is False,
          (v.sftp.cwd, v.sftp.root_path()))
    check("在终端里 cd：面板跟着走到 C:/Windows（列表出来了）",
          run_cmd(v, "cd /d C:\\Windows") and wait_until(lambda: v.sftp.cwd.lower() == "c:/windows"
                                                       and v.sftp._pending is None, 15),
          (v.sftp.cwd, v.sftp._pending))
    check("路径栏跟着变成 C:\\Windows；列出了东西",
          v.sftp.path_edit.text() == "C:\\Windows" and v.sftp.model.rowCount() > 10,
          (v.sftp.path_edit.text(), v.sftp.model.rowCount()))
    seq = v.sftp._seq
    check("目录没变的命令：面板不重新读", run_cmd(v, "echo hi") and v.sftp._seq == seq, (seq, v.sftp._seq))
    check("在面板里手动去别的目录：面板去了；再在终端里敲命令，又被拉回 shell 所在的目录",
          (v.sftp.cd("C:/Program Files"), wait_until(lambda: v.sftp.cwd == "C:/Program Files", 15))[1]
          and run_cmd(v, "echo back") and wait_until(lambda: v.sftp.cwd.lower() == "c:/windows", 15),
          (v.sftp.cwd, v.sftp._target))
    # 把 shell 带到测试目录（路径里有空格和中文）：面板跟过去，然后在面板里复制 / 删
    work = os.path.join(TMP, "工作 目录", "work")
    os.makedirs(os.path.join(work, "panel-dir"), exist_ok=True)
    open(os.path.join(work, "panel-a.txt"), "w").write("a")
    wslash = local_fs.normalize(work)          # 面板里的写法（长路径、正斜杠）
    check("cd 到带空格和中文的目录：面板跟过去",
          run_cmd(v, 'cd /d "%s"' % work)
          and wait_until(lambda: v.sftp.cwd == wslash and v.sftp._pending is None
                         and v.sftp.model.rowCount() >= 3, 15),
          (v.sftp.cwd, v.sftp.model.rowCount()))

    def row_of(name):
        """面板模型里叫这个名字的行号；还没有就 -1。"""
        return next((r for r in range(v.sftp.model.rowCount()) if v.sftp.model.item(r, 0).text() == name), -1)

    check("面板里有「..」和那两个东西，文件夹排在文件前面",
          [v.sftp.model.item(r, 0).text() for r in range(v.sftp.model.rowCount())]
          == ["..", "panel-dir", "panel-a.txt"])
    job = v.manager.enqueue("up", os.path.join(d, "a.txt"), v.sftp._join(v.sftp.cwd, "copied.txt"))
    check("往面板所在目录「复制」一个文件：任务完成、面板自动刷新出它",
          wait_until(lambda: job.finished, 15) and job.status == "完成"
          and wait_until(lambda: row_of("copied.txt") > 0, 15),
          (job.status, v.sftp.model.rowCount()))
    check("复制来的内容和原来一样", open(os.path.join(work, "copied.txt")).read() == "hello")
    win.a_transfer.setChecked(True)
    check("传输队列面板：本地会话的任务方向一栏写的是「复制」不是「上传」",
          wait_until(lambda: win.dock.isVisible() and win.transfer_panel.model.rowCount() == 1
                     and win.transfer_panel.model.item(0, 0).text() == "a.txt", 5)
          and win.transfer_panel.model.item(0, 1).text() == "→ 复制",
          [win.transfer_panel.model.item(0, c).text() for c in range(6)])
    errs = len(QT_ERRORS)
    win.transfer_panel.view.grab()                     # 强制把每一格真画一遍
    pump(120)
    check("传输队列面板的进度格画得出来（重绘不抛异常）", len(QT_ERRORS) == errs,
          QT_ERRORS[errs:1])
    win.a_transfer.setChecked(False)

    class _Ask:
        """替掉删除确认框：answer 是 Yes / No。"""

        StandardButton = QMessageBox.StandardButton
        answer = None

        @staticmethod
        def question(*_a, **_k):
            return _Ask.answer

    real_q = local_panel.QMessageBox
    local_panel.QMessageBox = _Ask
    try:
        sm = v.sftp.view.selectionModel()
        flags = sm.SelectionFlag.Select | sm.SelectionFlag.Rows
        for name in ("copied.txt", "panel-a.txt"):
            sm.select(v.sftp.proxy.mapFromSource(v.sftp.model.index(row_of(name), 0)), flags)
        _Ask.answer = QMessageBox.StandardButton.No
        v.sftp.delete_selected()
        pump(400)
        check("删除确认选「否」：什么都不动", os.path.exists(os.path.join(work, "copied.txt")))
        _Ask.answer = QMessageBox.StandardButton.Yes
        v.sftp.delete_selected()
        check("面板里删除 = 移到回收站：原处没了、面板刷新",
              wait_until(lambda: not os.path.exists(os.path.join(work, "copied.txt"))
                         and not os.path.exists(os.path.join(work, "panel-a.txt"))
                         and row_of("copied.txt") < 0 and row_of("panel-a.txt") < 0, 15),
              [v.sftp.model.item(r, 0).text() for r in range(v.sftp.model.rowCount())])
        check("扔进回收站的那两项能找回（原路径在测试目录里）",
              wait_until(lambda: bin_under(wslash) == ["copied.txt", "panel-a.txt"], 10),
              bin_under(wslash))
    finally:
        local_panel.QMessageBox = real_q
    check("清场：回收站里测试项删掉", bin_purge(wslash) == 2 and bin_under(wslash) == [])
    target = local_fs.to_win(v.sftp._join(v.sftp.cwd, "x.xyz"))     # 面板给的是长路径
    opened = []
    real_start = local_panel.os.startfile
    try:
        local_panel.os.startfile = lambda p, *a: opened.append(p)
        v.sftp.edit_file(v.sftp._join(v.sftp.cwd, "x.xyz"))
        check("双击 / 「打开」：直接打开本机上的那一份（不下载副本、不回传）", opened == [target], opened)

        def no_assoc(p, verb=None):
            opened.append(verb)
            raise OSError("没有关联程序")

        opened.clear()
        local_panel.os.startfile = no_assoc
        v.sftp.edit_file(v.sftp._join(v.sftp.cwd, "x.xyz"))
        check("没有关联程序：改走系统的「打开方式」（openas）", opened == [None, "openas"], opened)

        def never(*_a):
            raise OSError("都不行")

        local_panel.os.startfile = never
        v.sftp.edit_file(v.sftp._join(v.sftp.cwd, "x.xyz"))
        check("真的打不开：状态栏报一句「无法打开」，不崩", "无法打开" in win.lbl_msg.text(), win.lbl_msg.text())
    finally:
        local_panel.os.startfile = real_start
    check("「复制路径」给的是反斜杠写法（贴进 cmd 就能用）",
          v.sftp._copy_text("C:/Program Files/x") == "C:\\Program Files\\x")
    v.sftp._ask_text = lambda *a, **k: ("新建 的", True)
    v.sftp._mkdir()
    check("面板里新建文件夹；列表刷新出它",
          wait_until(lambda: os.path.isdir(os.path.join(work, "新建 的")) and row_of("新建 的") > 0, 10),
          [v.sftp.model.item(r, 0).text() for r in range(v.sftp.model.rowCount())])
    v.sftp._ask_text = lambda *a, **k: ("改过", True)
    v.sftp._rename(v.sftp.model.item(row_of("新建 的"), 0))
    check("面板里改名", wait_until(lambda: os.path.isdir(os.path.join(work, "改过"))
                               and not os.path.exists(os.path.join(work, "新建 的"))
                               and row_of("改过") > 0 and row_of("新建 的") < 0, 10),
          [v.sftp.model.item(r, 0).text() for r in range(v.sftp.model.rowCount())])
    # 下拉：点另一项 -> 新标签页是那个 shell，并且记下来
    win._fill_local_menu()
    v2 = None
    if ps:
        next(a for a in win.m_local.actions() if a.text() == "Windows PowerShell").trigger()
        v2 = win.active_view()
        check("下拉里选 Windows PowerShell：新标签页，记成默认",
              win.tabs.count() == 2 and v2 is not v and v2.params.get("shell") == "powershell"
              and v2.session.shell["id"] == "powershell" and settings.get("local_shell") == "powershell"
              and win.tabs.tabText(1) == "Windows PowerShell")
        check("两个本地终端同时开着：cmd 那个还连着", v.session.is_connected)
        marks[v2] = []
        v2.terminal.sig_cwd.connect(marks[v2].append)
        check("PowerShell 标签页也连上、面板落在用户目录",
              wait_until(lambda: v2.state == "connected" and v2.sftp.cwd.lower() == home.lower()
                         and v2.sftp._entries is not None, 40), (v2.state, v2.sftp.cwd))
        win._fill_local_menu()
        check("下拉里打勾的换成了 PowerShell", [a.text() for a in win.m_local.actions() if a.isChecked()]
              == ["Windows PowerShell"])
        b.click()                               # 只点主体那一半（不带小箭头）
        v3 = win.active_view()
        check("点主体：开上次用的 shell", win.tabs.count() == 3 and v3.params.get("shell") == "powershell")
        win._close_view(v3)
        check("关掉一个本地终端标签：别的标签不受影响", win.tabs.count() == 2
              and v.session.is_connected and v2.session.is_connected)
        win._close_view(v2)
        win.tabs.setCurrentWidget(v)
        pump(80)
    win._toggle_active()                       # 断开动作（v9 起工具栏上没有这颗按钮了）
    check("断开动作：标签页断开，状态栏说的是本地终端的话",
          v.state == "closed" and v.session.closed_by_user
          and win.lbl_msg.text().startswith("本地终端已关闭") and "按 R 重新打开" in win.lbl_msg.text()
          and win.led._text == "未连接 本地终端" and not v.terminal._connected,
          (v.state, win.lbl_msg.text(), win.led._text))
    check("断开后文件面板收起来，提示重新打开后显示 shell 所在的目录；底部的「N 个项目」不留在提示下面",
          wait_until(lambda: v.sftp.stack.currentWidget() is v.sftp.hint, 5)
          and "本地终端已经退出" in v.sftp.hint.text() and v.sftp.lbl_info.text() == "",
          (v.sftp.hint.text(), v.sftp.lbl_info.text()))
    _m, _grp, tacts = v.terminal._context_menu()
    check("断开后右键菜单头两项是「重新打开（R）」「关闭（Q）」",
          tacts["reconnect"].text() == "重新打开（R）" and tacts["close"].text() == "关闭（Q）")
    press(v.terminal, Qt.Key.Key_R, "r")
    check("按 R 重新打开：又是已连接", wait_until(lambda: v.state == "connected", 20)
          and win.led._text == "已连接 本地终端")
    check("重新打开的 shell 起在用户目录，面板跟着到用户目录（不闪回断开前浏览的地方）",
          wait_until(lambda: v.sftp.cwd.lower() == home.lower() and v.sftp.stack.currentWidget() is v.sftp.view
                     and v.sftp._entries is not None and v.sftp._pending is None, 20),
          (v.sftp.cwd, v.sftp._target))
    check("重开后在终端里 cd，面板照样跟",
          run_cmd(v, "cd /d C:\\") and wait_until(lambda: v.sftp.cwd == "C:/" and v.sftp._pending is None, 15),
          v.sftp.cwd)
    check("盘符根：没有「..」那一行；路径栏是 C:\\",
          v.sftp.model.rowCount() > 0 and not v.sftp.model.item(0, 0).text().startswith("..")
          and v.sftp.root_path() == "C:/" and v.sftp.path_edit.text() == "C:\\",
          [v.sftp.model.item(r, 0).text() for r in range(min(3, v.sftp.model.rowCount()))])
    type_in(v.terminal, "exit")
    enter(v.terminal)
    check("在终端里敲 exit：自己退出（不是手动关）",
          wait_until(lambda: v.state == "closed", 15) and not v.session.closed_by_user
          and win.lbl_msg.text().startswith("本地终端已退出"), (v.state, win.lbl_msg.text()))
    pump(700)
    press(v.terminal, Qt.Key.Key_Q, "q")
    check("按 Q 关掉标签页，回到欢迎页",
          win.tabs.count() == 0 and win.stack.currentIndex() == 0 and win.active_view() is None)
    check("本地终端都关了以后线程收干净", wait_until(lambda: not conpty_threads(), 20), conpty_threads())
    return win, marks


def local_pick_title(shells):
    from app import local_shells
    return local_shells.pick(shells, None)["title"]


def section_h(win, marks):
    from app import statusbar
    from app.session_store import new_session_log_path
    print("== H. 日志指示器 ==", flush=True)
    chip = win.log_chip
    check("没在记日志时指示器不占地方", not chip.isVisible())
    win.open_local_terminal("cmd")
    v = win.active_view()
    marks[v] = []
    wait_until(lambda: v.state == "connected", 20)
    check("没开日志：指示器藏着", not chip.isVisible() and chip.path() is None and not chip.text())
    win.a_log.setChecked(True)
    path = v.log_path
    check("点「记录日志」：指示器出现在状态栏右边，写着文件名",
          chip.isVisible() and chip.path() == path == os.path.normpath(v.session._log_fh.name)
          and chip.text() == os.path.basename(path) and os.path.isfile(path)
          and win.statusBar().isAncestorOf(chip), (chip.isVisible(), chip.text(), path))
    check("完整路径在悬浮提示里；状态栏消息不再念路径，改说入口在哪",
          path in chip.toolTip() and path not in win.lbl_msg.text() and "日志" in win.lbl_msg.text(),
          (chip.toolTip(), win.lbl_msg.text()))
    from PySide6.QtGui import QFontMetrics
    check("按钮上只有文件名那么宽（目录再长也不撑状态栏）",
          chip.sizeHint().width() <= QFontMetrics(chip.font()).horizontalAdvance(chip.text()) + 60,
          (chip.sizeHint().width(), chip.text()))
    check("主体是「点一下打开日志文件」，右边小箭头是菜单",
          chip.popupMode() == QToolButton.ToolButtonPopupMode.MenuButtonPopup
          and [a.text() for a in chip.menu().actions() if a.text()]
          == ["打开日志文件", "打开文件所在的位置", "复制文件路径", "停止记录"])
    type_in(v.terminal, "echo log-line-1")
    enter(v.terminal)
    check("日志内容原样写进去", wait_until(lambda: os.path.exists(path)
                                         and b"log-line-1" in open(path, "rb").read(), 10))
    calls = []
    real_sf, real_popen = statusbar.os.startfile, statusbar.subprocess.Popen
    statusbar.os.startfile = lambda p, *a: calls.append(("startfile", p))
    statusbar.subprocess.Popen = lambda cmd, *a, **k: calls.append(("popen", cmd))
    try:
        chip.open_file()
        check("点主体：用默认程序打开日志文件", calls == [("startfile", path)]
              and win.lbl_msg.text().startswith("已打开日志"), calls)
        chip._pick("locate")
        check("菜单「打开文件所在的位置」：资源管理器打开并选中这个文件",
              calls[-1] == ("popen", 'explorer.exe /select,"%s"' % path), calls[-1])
        chip._pick("copy")
        check("菜单「复制文件路径」：剪贴板里是完整路径",
              APP.clipboard().text() == path and win.lbl_msg.text().startswith("已复制"), APP.clipboard().text())
    finally:
        statusbar.os.startfile, statusbar.subprocess.Popen = real_sf, real_popen
    # 正在写的日志文件在 Windows 上删不掉：先停了再删，然后让指示器指向一个已经不在了的文件
    win.a_log.setChecked(False)
    os.unlink(path)
    chip.set_path(path)
    chip.open_file()
    check("日志文件已经被删了：报一句打不开，不崩", "打不开日志文件" in win.lbl_msg.text(), win.lbl_msg.text())
    chip.set_path(None)
    win.a_log.setChecked(True)
    path = v.log_path
    check("停了再开：指示器指到新的日志文件", os.path.isfile(path) and chip.path() == path, (path, chip.path()))
    p1 = new_session_log_path("x")
    open(p1, "wb").close()
    p2 = new_session_log_path("x")
    os.unlink(p1)
    check("同一秒里停了又开：文件名撞车就加序号，不接着往上一个文件里写",
          p1 != p2 and p2.startswith(p1[:-4] + "_") and p2.endswith(".log"), (p1, p2))
    win.open_local_terminal("cmd")
    v2 = win.active_view()
    wait_until(lambda: v2.state == "connected", 20)
    check("切到没记日志的标签页：指示器跟着藏起来", not chip.isVisible() and not win.a_log.isChecked(),
          (chip.isVisible(), win.a_log.isChecked()))
    win.tabs.setCurrentWidget(v)
    pump(80)
    check("切回来：指示器回来，还是那个文件；「记录日志」勾着",
          chip.isVisible() and chip.path() == path and win.a_log.isChecked())
    chip.sig_stop.emit()
    check("指示器菜单里「停止记录」：日志停了、按钮弹回，但状态栏日志文件按钮保留（v10）",
          not v.log_enabled and not win.a_log.isChecked() and chip.isVisible()
          and not chip.recording() and v.session._log_fh is None
          and v.log_path == path and chip.path() == path
          and not chip._acts["stop"].isVisible(),
          (win.a_log.isChecked(), chip.isVisible(), chip.recording(), chip.path()))
    win.tabs.setCurrentWidget(v2)
    pump(60)
    win.tabs.setCurrentWidget(v)
    pump(60)
    check("停止后切走再切回：日志文件按钮仍保留且为已停止状态",
          chip.isVisible() and not chip.recording() and chip.path() == path,
          (chip.isVisible(), chip.recording(), chip.path()))
    win.a_log.setChecked(True)
    old = v.log_path
    type_in(v.terminal, "exit")
    enter(v.terminal)
    check("shell 自己退出：指示器留着（指向上一个日志文件）",
          wait_until(lambda: v.state == "closed", 15) and chip.path() == old and chip.isVisible())
    press(v.terminal, Qt.Key.Key_R, "r")
    check("重新打开时日志接着记：另起一个文件，指示器指到新的",
          wait_until(lambda: v.state == "connected" and v.log_path not in (None, old), 20)
          and chip.path() == v.log_path and os.path.isfile(v.log_path) and win.a_log.isChecked(),
          (chip.path(), v.log_path))
    win._close_view(v)
    check("关掉标签页：指示器收起", not chip.isVisible() and chip.path() is None and win.tabs.count() == 1)
    win.settings.set("theme", "dark")
    win._apply_theme()
    win.settings.set("theme", "light")
    win._apply_theme()
    check("换主题不崩（指示器 / 本地终端按钮重新着色）", not win.b_local.icon().isNull())
    win.close()
    check("关窗口：所有本地终端一起收掉", wait_until(lambda: not conpty_threads(), 20), conpty_threads())


def section_i():
    from app import icons, protocols, transfer
    from app.local_session import LocalSession
    from app.ftp_fs import FtpSession
    from app.sessions import create_session
    from app.sftp_panel import SftpPanel
    print("== I. 协议登记 / 远程面板不变 ==", flush=True)
    check("local 不算会话协议：新建会话的协议页里没有它，快速连接框也不认 local://",
          "local" not in protocols.KEYS and "local" not in [p for p, *_ in protocols.PROTOCOLS]
          and len(protocols.PROTOCOLS) == 5 and protocols.parse_quick("local://") is None, protocols.KEYS)
    check("但标签页 / 状态栏要用的名字、图标、终端身份都登记了",
          protocols.of({"protocol": "local"}) == "local" and protocols.INFO["local"]["title"] == "本地终端"
          and "local" in protocols.TERMINALS and protocols.protocol_glyph("local") == "local"
          and protocols.label_of({"protocol": "local"}) == "本地终端"
          and not icons.tab_icon("connected", "local").isNull() and protocols.default_port("local") == 0)
    check("没见过的协议还是当 SSH", protocols.of({"protocol": "nope"}) == "ssh")
    check("create_session 认得 local", isinstance(create_session({"protocol": "local"}), LocalSession))
    check("FTP 还是 FTP", isinstance(create_session({"protocol": "ftp", "host": "x"}), FtpSession))

    class _Dummy:
        is_connected = False

        @staticmethod
        def browse_sftp():
            raise OSError("x")

    dummy = _Dummy()
    panel = SftpPanel(dummy, transfer.TransferManager(dummy))
    check("远程文件面板的路径钩子还是 POSIX 的",
          panel.ROOT == "/" and panel._norm_path("a/../b") == "/b" and panel._norm_path("") == "/"
          and panel._is_root("/") and not panel._is_root("/x") and panel.root_path() == "/"
          and panel._parent_of("/a/b") == "/a" and panel._parent_of("/a") == "/"
          and panel._join("/a", "b c") == "/a/b c" and panel._display("/a") == "/a"
          and panel._copy_text("/a") == "/a" and panel.cwd == "/" and panel._target == "/"
          and panel.RESTORE_LAST is True)
    check("远程面板的词没变", panel.TEXT["up_files"] == "上传文件到此…" and panel.TEXT["up_dir"] == "上传文件夹到此…"
          and panel.TEXT["copy_to"] == "下载…" and panel.TEXT["edit"] == "编辑（保存后自动回传）"
          and panel.TEXT["copy_path"] == "复制远程路径"
          and panel.path_edit.placeholderText() == "远程路径，回车跳转"
          and panel.b_root.toolTip() == "回到根目录 /" and panel.HINT == "连接后自动打开远程目录"
          and "连接已断开" in panel.HINT_OFF)
    panel.close()


def section_j(win):
    """v8 的六条修正：浅色亮黄改黑、选区白屏、属主列、工具栏「关闭」、登录查磁盘、退出按钮。"""
    from app import local_fs
    from app import theme
    from app.sftp_panel import _owner_tip
    from app.terminal import TerminalWidget
    from app.theme import TERM_PAD_X, TERM_PAD_Y
    print("== J. v8 六条修正 ==", flush=True)

    # 浅色主题的 ANSI 亮黄（PowerShell 给输入的命令发 [93m，落在这一格）改近黑，夜间不动
    old_mode = theme.MODE
    theme.MODE = "light"
    light_bb = theme.ansi_color("brightbrown")
    theme.MODE = "dark"
    dark_bb = theme.ansi_color("brightbrown")
    theme.MODE = old_mode
    check("浅色终端的 ANSI 亮黄改成近黑（PowerShell 输入色），夜间还是原来的亮黄",
          light_bb == "#1c1e21" and dark_bb == "#ffdc5e", (light_bb, dark_bb))

    # 选区不含首行时，paintEvent 以前会拿未定义的 x1 画底色 -> NameError -> 整屏画不出来
    t = TerminalWidget()
    t.resize(700, 300)
    t.set_connected(True)          # 必须是连着的：没连上走占位页，根本不画选区
    for i in range(8):
        t.feed(b"line %02d\r\n" % i)
    APP.processEvents()
    t.grab()                       # 首次渲染把压着的 resize 事件放掉（_compute_grid 会清选区）
    nerr = len(QT_ERRORS)
    t._sel = ((3, 2), (9, 6))          # 首行不在选区里：以前第一次 fillRect 就炸
    img = t.grab().toImage()

    def px(x, y):
        c = img.pixelColor(TERM_PAD_X + x * t._cw + t._cw // 2,
                           TERM_PAD_Y + y * t._ch + t._ch // 2)
        return c.rgba()

    check("选区不含首行：重画不再抛异常（以前是 NameError，整屏内容消失）",
          len(QT_ERRORS) == nerr, QT_ERRORS[nerr:])
    check("选区底色铺在选中的行上，没选中的行没有", px(40, 4) != px(40, 7), (px(40, 4), px(40, 7)))
    t._sel = None

    # 断开提示条上的「退出」是一截按钮：矩形有了，点它发 sig_close
    t.set_connected(True)
    t.set_connected(False)
    t.grab()
    check("断开提示条上「退出」是一截按钮（矩形非空）",
          not t._pill_btn.isEmpty() and not t._pill_btn2.isEmpty(), (t._pill_btn, t._pill_btn2))
    fired = []
    t.sig_close.connect(lambda: fired.append(1))
    qc = t._pill_btn2.center()
    pos = QPointF(float(qc.x()), float(qc.y()))
    gpos = QPointF(t.mapToGlobal(QPoint(qc.x(), qc.y())))
    QCoreApplication.sendEvent(t, QMouseEvent(QEvent.Type.MouseButtonPress, pos, gpos, LEFT, LEFT, NOMOD))
    QCoreApplication.sendEvent(t, QMouseEvent(QEvent.Type.MouseButtonRelease, pos, gpos, LEFT, NOBTN, NOMOD))
    check("点「退出」按钮：发 sig_close 关掉标签", fired == [1], fired)

    # 「退出」里的字要落在按钮正中间（v8 用 AlignLeft 画在这个矩形上：左 0 右 20px，字贴着左缘）
    # 基线色是胶囊底 pill_bg：退出按钮非悬停时是透明的，透出来的是整条胶囊的底色，
    # 不是终端背景——用错了基线整行都算文字，检查会假绿（对照时踩过）
    from PySide6.QtGui import QColor
    from app import theme
    t.repaint()
    img = t.grab().toImage()
    b2 = t._pill_btn2
    bgc = QColor(theme.U("pill_bg"))
    cy = b2.center().y()
    xs = [x for x in range(b2.left() + 4, b2.right() - 3)     # 首尾让开描边线
          if img.pixelColor(x, cy) != bgc]
    pl = (min(xs) - b2.left()) if xs else -1
    pr = (b2.right() - max(xs)) if xs else -1
    check("「退出」按钮的字在正中间（左右留白差不多）",
          bool(xs) and len(xs) < (b2.width() - 8) / 2 and abs(pl - pr) <= 4, (pl, pr))

    # 属主列：提权进程建的文件，Windows 记的属主本来就是 Administrators 这个组；
    # 列表里显示当前用户，真实的组名给悬浮提示如实交代
    cu = local_fs.current_user()
    probe = os.path.join(TMP, "owner_probe.txt")
    with open(probe, "w") as f:
        f.write("x")
    own, grp = local_fs.owner_fields(probe)
    check("自己建的文件，属主列显示当前用户名（不是 Administrators 组）",
          bool(cu) and own == cu, (cu, own, grp))

    class _E:
        pass

    e = _E()
    e.owner, e.group, e.st_uid, e.st_gid = own, grp, None, None
    tip = _owner_tip(e)
    check("属主格子的悬浮提示把真实的组如实交代",
          tip.startswith("属主 " + cu) and (grp == "" or grp in tip), (grp, tip))
    od = os.path.join(TMP, "owner_dir")
    os.makedirs(od, exist_ok=True)
    with open(os.path.join(od, "b.txt"), "w") as f:
        f.write("x")
    row = {a.filename: a for a in local_fs.LocalFs().listdir_iter(od)}["b.txt"]
    check("列目录的条目带属主（=当前用户）和组两个字段",
          getattr(row, "owner", "") == cu and hasattr(row, "group"),
          (getattr(row, "owner", None), getattr(row, "group", None)))

    # 关键字颜色：点颜色按钮直接弹自带配色的色板（v9），不用先钻进取色器再翻自定义色槽
    from app.custom_syntax_dialog import CustomSyntaxDialog
    from app import syntax_custom
    dlg = CustomSyntaxDialog(win.settings)
    dlg._set_color(0, "cyan")
    check("关键字颜色直接点选自带配色（青）",
          dlg._rules[0]["color"] == "cyan" and dlg._color_button(0).text() == "青",
          (dlg._rules[0].get("color"), dlg._color_button(0).text()))
    check("色板把自带配色全列上了", dlg._color_items() == list(syntax_custom.PALETTE),
          dlg._color_items())
    dlg.deleteLater()

    # 工具栏 / 菜单栏：G 节查过新建窗口，这里对 H 节用过的这个窗口复核一遍
    # （H 节关过窗口，重新显示要走布局，先 show 回来再断言）
    win.show()
    pump(200)
    check("这个窗口也没有菜单栏，工具栏上没有「断开 / 关闭」、最右是「关于」",
          not any(c.metaObject().className() == "QMenuBar" for c in win.children())
          and not {"断开", "关闭"} & {a.text() for a in win.tb.actions()}
          and [a.text() for a in win.tb.actions()][-1] == "关于",
          [a.text() for a in win.tb.actions()])

    # 登录成功自动查一次磁盘（SSH 才有 refresh_disk；拿真的会话视图验证这层联动）
    win.open_local_terminal()
    v = None

    def _local_ready():
        nonlocal v
        v = win.active_view()
        return v is not None and v.state == "connected"

    check("本地终端重新开出来了", wait_until(_local_ready, 40),
          win.active_view().state if win.active_view() is not None else None)

    # 日志提示精简（v9：原来一句带引导的长文案，窄状态栏放不下）
    win.a_log.setChecked(True)
    log_file = v.log_path
    check("开始记录日志：状态栏就一句短的", win.lbl_msg.text() == "已开始记录日志",
          win.lbl_msg.text())
    win.log_chip._pick("copy")
    check("复制日志路径的提示也短了", win.lbl_msg.text() == "已复制日志路径",
          win.lbl_msg.text())
    win.a_log.setChecked(False)
    check("停止记录：也是一句话", win.lbl_msg.text() == "日志已停止", win.lbl_msg.text())
    if log_file:
        try:
            os.remove(log_file)
        except OSError:
            pass
    calls = []

    class _Rec:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, k):
            return getattr(self._inner, k)

        def refresh_disk(self):
            calls.append(1)
            return True

    real_sess = v.session
    v.session = _Rec(real_sess)        # 换成带 refresh_disk 的假会话（SSH 的行为）
    v._on_state("connected")
    check("状态变 connected 时自动查了一次磁盘", calls == [1], calls)
    v._on_state("connected")
    check("再次 connected（重连成功）也会自动查", calls == [1, 1], calls)
    v.session = real_sess
    win._close_view(v)
    pump(200)
    check("测试开的本地终端关掉了，伪终端线程收干净",
          wait_until(lambda: not conpty_threads(), 20), conpty_threads())


def section_k(win):
    """v10 五条需求回归：停日志保留按钮、网络配置+规则详情三入口、复选框白勾、关于右对齐、改名 MoyeTerm。"""
    from PySide6.QtGui import QColor
    from app import secure_store, statusbar, syntax, theme
    from app.custom_syntax_dialog import CustomSyntaxDialog
    from app.settings_dialog import SettingsDialog
    from app.syntax_detail_dialog import SyntaxDetailDialog
    from app.terminal import TerminalWidget
    print("== K. v10 五条需求 ==", flush=True)

    # 5) 改名 MoyeTerm + 历史 DPAPI 熵值兼容
    check("窗口标题与欢迎页大标题改为 MoyeTerm",
          win.windowTitle() == "MoyeTerm" and win.welcome.t1.text() == "MoyeTerm"
          and win.a_about.toolTip() == "关于 MoyeTerm",
          (win.windowTitle(), win.welcome.t1.text(), win.a_about.toolTip()))
    enc = secure_store.protect_str("v10-compat-secret")
    check("DPAPI 熵值保持历史兼容且加解密正常",
          secure_store._ENTROPY == b"MobaLite.v1.key"
          and secure_store.unprotect_str(enc) == "v10-compat-secret",
          secure_store._ENTROPY)

    # 4) 顶部快捷按钮里的「关于」最右对齐（在关闭按钮下方）
    win.show()
    win.resize(1280, 800)
    pump(150)
    w_about = win.tb.widgetForAction(win.a_about)
    w_settings = win.tb.widgetForAction(win.a_settings)
    tb_right = win.tb.rect().right()
    gap = (w_about.geometry().left() - w_settings.geometry().right()) if (w_about and w_settings) else -1
    margin_r = (tb_right - w_about.geometry().right()) if w_about else -1
    check("顶部工具栏「关于」右对齐贴近最右缘（在关闭按钮下方）",
          w_about is not None and w_settings is not None
          and 0 <= margin_r <= 14 and gap > 200,
          (margin_r, gap, tb_right, w_about.geometry() if w_about else None))

    # 2) 「网络配置」+ 规则详情弹窗 + 三个入口
    titles = {k: t for k, t, _d in syntax.ORDER}
    check("「Cisco 网络配置」改名为「网络配置」且描述涵盖 Cisco/华为/中兴",
          titles.get("cisco") == "网络配置" and "华为" in syntax.get("cisco").desc
          and "中兴" in syntax.get("cisco").desc,
          (titles.get("cisco"), syntax.get("cisco").desc))
    detail = SyntaxDetailDialog(win.settings, "cisco")
    detail.resize(820, 600)
    detail.show()
    pump(80)
    all_ok = True
    for key, _t, _d in syntax.ORDER:
        detail.select_key(key)
        pump(20)
        if detail.current_key() != key or not detail.browser.toPlainText().strip():
            all_ok = False
            break
    detail.select_key("cisco")
    pump(40)
    plain = detail.browser.toPlainText()
    check("规则详情弹窗可切换全部配置，且展示网络配置多厂商规则",
          all_ok and "undo" in plain and "sysname" in plain and "Vlanif" in plain and "gei-" in plain,
          (all_ok, plain[:160]))
    detail.close()
    detail.deleteLater()

    detail_no_edit = SyntaxDetailDialog(win.settings, "keywords", allow_edit=False)
    check("从自定义对话框内进入规则详情时隐藏二次编辑按钮防套娃", detail_no_edit.b_edit.isHidden())
    detail_no_edit.deleteLater()

    seen = []
    sdlg = SettingsDialog(win.settings, on_view_syntax=lambda k: seen.append(k))
    sdlg.cmb_syntax.setCurrentIndex(sdlg.cmb_syntax.findData("cisco"))
    sdlg.b_syn_detail.click()
    check("设置对话框「查看详情…」按钮传入当前选中配置", seen == ["cisco"], seen)
    sdlg.deleteLater()

    cdlg_btn = CustomSyntaxDialog(win.settings)
    check("自定义关键字对话框带「查看规则…」按钮", hasattr(cdlg_btn, "b_view_base")
          and "查看" in cdlg_btn.b_view_base.text())
    cdlg_btn.deleteLater()

    term = TerminalWidget()
    term.set_syntax("cisco")
    emitted = []
    term.sig_view_syntax.connect(lambda k: emitted.append(k))
    m, grp, acts = term._context_menu()
    check("终端右键「语法高亮」子菜单含「查看规则详情…」且触发当前配置",
          "syntax_detail" in acts and term._run_menu_action(m, grp, acts, acts["syntax_detail"])
          and emitted == ["cisco"], (list(acts.keys()), emitted))
    term.deleteLater()

    # 3) 复选框选中状态为白勾（浅/深双主题真实渲染像素检查）
    qss = theme.make_app_qss()
    check("QSS QCheckBox::indicator:checked 带 check_mark 图标",
          "QCheckBox::indicator:checked" in qss and "image: url(" in qss and "check_" in qss)
    orig_theme = win.settings.get("theme")
    for mode in ("light", "dark"):
        win.settings.set("theme", mode)
        win._apply_theme()
        cdlg = CustomSyntaxDialog(win.settings)
        cdlg.chk_ci.setChecked(True)
        cdlg.show()
        pump(80)
        img = cdlg.chk_ci.grab().toImage()
        # 复选框方框位于控件最左侧（16×16 区域内，避开 1px 边框）
        cy0 = max(2, img.height() // 2 - 6)
        cy1 = min(img.height() - 2, img.height() // 2 + 6)
        ac = QColor(theme.U("accent"))
        white_px = 0
        accent_px = 0
        for y in range(cy0, cy1):
            for x in range(2, min(15, img.width() - 1)):
                c = img.pixelColor(x, y)
                if c.red() >= 220 and c.green() >= 220 and c.blue() >= 220:
                    white_px += 1
                elif (abs(c.red() - ac.red()) + abs(c.green() - ac.green())
                      + abs(c.blue() - ac.blue())) <= 40:
                    accent_px += 1
        check("自定义关键字「不区分大小写」复选框在 %s 主题下画出了白勾（非纯色块）" % mode,
              white_px >= 12 and accent_px >= 40, (mode, white_px, accent_px))
        cdlg.close()
        cdlg.deleteLater()
    win.settings.set("theme", orig_theme)
    win._apply_theme()

    # 1) 停止记录日志后状态栏按钮保留且仍可打开/定位/复制，但隐藏「停止记录」项
    win.open_local_terminal()
    check("v10 日志测试开了本地终端", wait_until(lambda: win.active_view() is not None
                                          and win.active_view().state == "connected", 30))
    v = win.active_view()
    chip = win.log_chip
    win.a_log.setChecked(True)
    p = v.log_path
    check("记录中：按钮可见、recording=True、菜单含「停止记录」",
          chip.isVisible() and chip.recording() and chip.path() == p
          and chip._acts["stop"].isVisible(), (chip.isVisible(), chip.recording()))
    win.a_log.setChecked(False)
    vis_items = [a.text() for a in chip.menu().actions() if not a.isSeparator() and a.isVisible()]
    check("停止后：按钮仍保留、recording=False、菜单隐藏「停止记录」且提示注明已停止",
          chip.isVisible() and not chip.recording() and chip.path() == p
          and vis_items == ["打开日志文件", "打开文件所在的位置", "复制文件路径"]
          and "已停止" in chip.toolTip(),
          (chip.isVisible(), chip.recording(), vis_items, chip.toolTip()))
    opened = []
    real_sf = statusbar.os.startfile
    statusbar.os.startfile = lambda f, *a: opened.append(f)
    try:
        chip.open_file()
    finally:
        statusbar.os.startfile = real_sf
    check("停止后点状态栏日志文件按钮仍能直接打开原日志文件", opened == [p], opened)
    win._close_view(v)
    pump(120)
    check("关标签后保留的日志文件按钮才收起", not chip.isVisible() and chip.path() is None)
    if p and os.path.exists(p):
        try:
            os.remove(p)
        except OSError:
            pass
    check("v10 测试收尾伪终端线程已清净", wait_until(lambda: not conpty_threads(), 20), conpty_threads())


def main():
    from app.terminal import TerminalWidget
    shells = section_a()
    local_fs = section_b()
    home = local_fs.home()
    d = section_c(local_fs)
    section_d()
    section_e()
    section_f(shells, local_fs, home)
    win, marks = section_g(shells, d, local_fs, home, any(s["id"] == "powershell" for s in shells))
    section_h(win, marks)
    section_i()
    section_j(win)
    section_k(win)
    _rm_tree(TMP)
    check("测试的临时目录清掉了", not os.path.exists(TMP))
    check("以前中断留下的临时目录也清掉了", not [
        d for d in os.listdir(tempfile.gettempdir()) if d.startswith("mobalite_v7_")])


if __name__ == "__main__":
    crashed = None
    try:
        main()
    except Exception:
        crashed = traceback.format_exc()
        print(crashed, end="", flush=True)
    finally:
        ok = bool(RESULTS) and all(RESULTS) and not QT_ERRORS and crashed is None
        print("\n%d/%d 通过%s" % (sum(RESULTS), len(RESULTS), "" if ok else "（有失败）"), flush=True)
        if crashed is not None:
            print("测试没跑完：主流程抛了异常（见上面的回溯）", flush=True)
        if QT_ERRORS:
            print("Qt 槽函数里抛了 %d 次异常" % len(QT_ERRORS), flush=True)
        sys.stdout.flush()
        sys.exit(0 if ok else 1)
