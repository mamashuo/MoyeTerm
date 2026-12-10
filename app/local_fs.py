# -*- coding: utf-8 -*-
"""本地文件的面板适配器：和 paramiko 的 SFTPClient 那一小部分接口一致
（normalize / listdir_iter / listdir_attr / stat / mkdir / rename / unlink / rmdir /
get / put / close，能当上下文管理器用），文件面板和传输队列不用分叉。

路径一律用正斜杠：C:/Users/x、//server/share/dir。
条目照 ftp_fs._attr 的做法用 paramiko.SFTPAttributes 造。Windows 没有 ls 那一套权限位，
这里按文件类型合成一组（目录 drwxr-xr-x、只读文件 -r--r--r--、可执行 -rwxr-xr-x、
其余 -rw-r--r--），mode_real=True 让权限列照常显示；属主是安全描述符里的所有者
（和资源管理器「所有者」一列一致）。

删除走回收站（recycle），和资源管理器里按 Delete 一样能还原。
"""
import ctypes
import ctypes.wintypes as wt
import os
import shutil
import stat as statmod
import threading

import paramiko

_EXE = (".exe", ".bat", ".cmd", ".com", ".ps1", ".vbs", ".js", ".msi", ".scr", ".py", ".lnk")
_CHUNK = 1024 * 1024
_OWNER_LIMIT = 6000        # 超过这么多条目的目录不再逐个查所有者（列出来要紧）
_LOCK = threading.Lock()


def to_win(path) -> str:
    """面板路径（正斜杠）-> 系统路径。传输队列会把目标拼成 /C:/x 的样子，也认。"""
    path = (path or "").strip()
    if len(path) >= 3 and path[0] == "/" and path[2] == ":" and path[1].isalpha():
        path = path[1:]
    return os.path.normpath(path.replace("/", "\\"))


def to_panel(win: str) -> str:
    """系统路径 -> 面板路径。盘符根写成 C:/（和远程的 / 一样带末尾斜杠）。"""
    p = win.replace("\\", "/")
    if len(p) == 2 and p[1] == ":":
        p += "/"
    return p


def _expand(win: str) -> str:
    """8.3 短路径（C:\\Users\\ADMINI~1）换成长路径（C:\\Users\\Administrator）；
    那个目录已经不在了之类换不了的，原样返回。"""
    n = _kernel32.GetLongPathNameW(win, None, 0)
    if not n:
        return win
    buf = ctypes.create_unicode_buffer(n + 1)
    return buf.value if _kernel32.GetLongPathNameW(win, buf, n + 1) else win


def normalize(path) -> str:
    p = to_panel(os.path.abspath(to_win(path)))
    if "~" in p:
        p = to_panel(_expand(to_win(p)))       # 系统有时给的是短路径（环境变量 TEMP 里就常是）
    # 盘符统一成大写：C:/x 和 c:/x 是同一个目录，面板按字符串认目录，得写成一样
    return p[0].upper() + p[1:] if p[1:2] == ":" else p


def home() -> str:
    return normalize(os.path.expanduser("~"))


def join(path, name) -> str:
    return to_panel(os.path.join(to_win(path), name))


def _why(e: OSError) -> str:
    """系统报错的一句话（「拒绝访问」「系统找不到指定的路径」）。
    中文版末尾带句号，后面还要接「：路径」，所以去掉。"""
    return (e.strerror or str(e)).rstrip("\u3002")


def _clean(fn, *args):
    """系统调用的报错换成一句人话（「拒绝访问：C:/Windows/…」），文件面板直接显示。"""
    try:
        return fn(*args)
    except OSError as e:
        raise IOError(_why(e)) from None


def _long(win: str) -> str:
    """超过 MAX_PATH 的路径要加 \\\\?\\ 前缀系统才认（UNC 是 \\\\?\\UNC\\）。
    前缀一加系统就不再帮忙规范化，所以只给已经是绝对规范路径的用。"""
    if len(win) < 248 or win.startswith("\\\\?\\"):
        return win
    if win.startswith("\\\\"):
        return "\\\\?\\UNC\\" + win[2:]
    return "\\\\?\\" + win


def parent(path) -> str:
    """面板路径的上一级；已经在盘符根 / 共享根就返回它自己。"""
    return to_panel(os.path.dirname(to_win(path.rstrip("/")) or "\\"))


def is_root(path) -> bool:
    p = (path or "").rstrip("/")
    if len(p) == 2 and p[1] == ":":            # C:
        return True
    if p.startswith("//"):                    # //server/share
        return len([s for s in p[2:].split("/") if s]) <= 2
    return False


def drive_root(path) -> str:
    """所在盘的根（C:/）；UNC 路径给到共享根（//server/share）。"""
    p = path or "C:\\"
    if p.startswith("//"):
        parts = [s for s in p[2:].split("/") if s][:2]
        return "//" + "/".join(parts) + "/"
    return p[:2].upper() + "/" if p[1:2] == ":" else "C:/"


# ---------- 条目 ----------
def _mode(is_dir, is_link, attrs, name):
    """按文件类型合成 ls -l 那样的权限位：可写只给属主（-rw-r--r--，不是 rw-rw-rw-）。"""
    if is_link:
        return statmod.S_IFLNK | 0o777
    if is_dir:
        return statmod.S_IFDIR | 0o755
    perm = 0o111 if name.lower().endswith(_EXE) else 0
    if not attrs & statmod.FILE_ATTRIBUTE_READONLY:
        perm |= 0o200
    return statmod.S_IFREG | 0o444 | perm


def _mk(name, st, is_link):
    a = paramiko.SFTPAttributes()
    a.filename = name
    is_dir = statmod.S_ISDIR(st.st_mode)
    a.st_mode = _mode(is_dir, is_link, getattr(st, "st_file_attributes", 0), name)
    a.st_size = 0 if is_dir else st.st_size
    a.st_atime = st.st_atime
    a.st_mtime = st.st_mtime
    a.mode_real = True
    return a


# ---------- 所有者（安全描述符 -> 账户名） ----------
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_P = ctypes.POINTER(ctypes.c_void_p)
_advapi32.GetNamedSecurityInfoW.argtypes = [wt.LPCWSTR, ctypes.c_int, wt.DWORD, _P, _P,
                                            ctypes.c_void_p, ctypes.c_void_p, _P]
_advapi32.GetNamedSecurityInfoW.restype = wt.DWORD
_advapi32.LookupAccountSidW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.LPWSTR,
                                        ctypes.POINTER(wt.DWORD), wt.LPWSTR,
                                        ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]
_advapi32.LookupAccountSidW.restype = wt.BOOL
_advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_advapi32.ConvertSidToStringSidW.restype = wt.BOOL
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_kernel32.LocalFree.restype = ctypes.c_void_p
_kernel32.GetLongPathNameW.argtypes = [wt.LPCWSTR, wt.LPWSTR, wt.DWORD]
_kernel32.GetLongPathNameW.restype = wt.DWORD
_advapi32.GetUserNameW.argtypes = [wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
_advapi32.GetUserNameW.restype = wt.BOOL

_SE_FILE_OBJECT = 1
_OWNER_SECURITY_INFORMATION = 0x1
_ADMINS_SID = "S-1-5-32-544"     # BUILTIN\Administrators：提权进程建文件的「属主」是一个组
_owner_cache = {}
_user_cache = []


def current_user() -> str:
    """当前登录的用户名（GetUserNameW，进程里只查一次）。"""
    if _user_cache:
        return _user_cache[0]
    buf = ctypes.create_unicode_buffer(257)      # UNLEN=256，用户名最长 256 字符
    n = wt.DWORD(257)
    if _advapi32.GetUserNameW(buf, ctypes.byref(n)) and buf.value:
        _user_cache.append(buf.value)
        return buf.value
    return ""


def _sid_text(sid) -> str:
    s = ctypes.c_void_p()
    if _advapi32.ConvertSidToStringSidW(sid, ctypes.byref(s)) and s:
        try:
            return ctypes.wstring_at(s)
        finally:
            _kernel32.LocalFree(s)
    return ""


def _sid_name(sid) -> str:
    """SID -> 账户名（不带域前缀：SYSTEM、Administrators、Administrator…）。"""
    name = ctypes.create_unicode_buffer(256)
    dom = ctypes.create_unicode_buffer(256)
    n, m, use = wt.DWORD(256), wt.DWORD(256), wt.DWORD(0)
    ok = _advapi32.LookupAccountSidW(None, sid, name, ctypes.byref(n), dom,
                                     ctypes.byref(m), ctypes.byref(use))
    if not ok and ctypes.get_last_error() == 122:        # 名字比缓冲区长：按返回的长度再来
        name = ctypes.create_unicode_buffer(n.value + 1)
        dom = ctypes.create_unicode_buffer(m.value + 1)
        ok = _advapi32.LookupAccountSidW(None, sid, name, ctypes.byref(n), dom,
                                         ctypes.byref(m), ctypes.byref(use))
    return name.value if ok else ""


def owner_fields(win_path):
    """(属主显示名, 组名)。NTFS 的属主可以是「组」：管理员/提权进程创建的文件，
    Windows 一律把属主记成 BUILTIN\\Administrators（资源管理器里显示的也是这个），
    NTFS 里并不存「创建它的那个用户」。这种文件在列表里显示当前用户名，
    真实的组名放第二个返回值，悬浮提示里如实交代；查不到给 ("", "")。
    同一个 SID 只翻一次名字。"""
    try:
        psid, psd = ctypes.c_void_p(), ctypes.c_void_p()
        rc = _advapi32.GetNamedSecurityInfoW(_long(win_path), _SE_FILE_OBJECT,
                                             _OWNER_SECURITY_INFORMATION, ctypes.byref(psid),
                                             None, None, None, ctypes.byref(psd))
        if rc != 0:
            return "", ""
        try:
            key = _sid_text(psid)
            with _LOCK:
                val = _owner_cache.get(key)
            if val is None:
                name = _sid_name(psid)
                if key == _ADMINS_SID and name:
                    val = (current_user() or name, name)
                else:
                    val = (name, "")
                with _LOCK:
                    if len(_owner_cache) > 4096:
                        _owner_cache.clear()
                    _owner_cache[key] = val
            return val
        finally:
            _kernel32.LocalFree(psd)
    except Exception:
        return "", ""


def file_owner(win_path) -> str:
    """文件的所有者显示名（Administrators 组属主显示成当前用户，见 owner_fields）。"""
    return owner_fields(win_path)[0]


# ---------- 回收站 ----------
class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("wFunc", wt.UINT), ("pFrom", ctypes.c_wchar_p),
                ("pTo", ctypes.c_wchar_p), ("fFlags", wt.WORD),
                ("fAnyOperationsAborted", wt.BOOL), ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", ctypes.c_wchar_p)]


_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_shell32.SHFileOperationW.argtypes = [ctypes.POINTER(_SHFILEOPSTRUCTW)]
_shell32.SHFileOperationW.restype = ctypes.c_int

_FO_DELETE = 3
_FOF_SILENT = 0x0004
_FOF_NOCONFIRMATION = 0x0010
_FOF_ALLOWUNDO = 0x0040
_FOF_NOERRORUI = 0x0400


def recycle(win_paths) -> bool:
    """把一组文件 / 文件夹移到回收站（能还原），系统不收（网络位置、回收站放不下…）
    时不弹框直接返回 False——调用方自己决定怎么办。"""
    if not win_paths:
        return True
    buf = ctypes.create_unicode_buffer("\0".join(win_paths) + "\0\0")
    op = _SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = _FO_DELETE
    op.pFrom = ctypes.cast(buf, ctypes.c_wchar_p)
    op.pTo = None
    op.fFlags = _FOF_SILENT | _FOF_NOCONFIRMATION | _FOF_ALLOWUNDO | _FOF_NOERRORUI
    rc = _shell32.SHFileOperationW(ctypes.byref(op))
    return rc == 0 and not op.fAnyOperationsAborted


# ---------- 适配器 ----------
class LocalFs:
    """见模块说明。needs_dirs=False：传输队列不用先建目录，put 自己会建。"""

    needs_dirs = False

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def close(self):
        pass

    # ---------- 路径 ----------
    def normalize(self, path):
        return normalize(path)

    # ---------- 读 ----------
    def stat(self, path):
        """跟随符号链接。不存在抛 IOError（文件面板按这个认「打不开」）。"""
        win = to_win(path)
        try:
            st = os.stat(_long(win))
        except OSError as e:
            raise IOError(_why(e)) from None
        return _mk(os.path.basename(win), st, False)

    def listdir_iter(self, path):
        win = to_win(path)
        out = []
        try:
            with os.scandir(_long(win)) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)     # 用目录句柄里带的信息，不再挨个查
                    except OSError:
                        continue                             # 扫到一半没了的文件
                    a = _mk(e.name, st, statmod.S_ISLNK(st.st_mode))
                    a._local = os.path.join(win, e.name)
                    out.append(a)
        except OSError as e:
            raise IOError("%s：%s" % (_why(e), path)) from None
        if len(out) <= _OWNER_LIMIT:
            for a in out:
                a.owner, a.group = owner_fields(a._local)
        for a in out:
            yield a

    def listdir_attr(self, path):
        return list(self.listdir_iter(path))

    # ---------- 写 ----------
    def mkdir(self, path):
        _clean(os.mkdir, _long(to_win(path)))

    def rename(self, old, new):
        _clean(os.replace, to_win(old), to_win(new))

    def unlink(self, path):
        win = to_win(path)
        try:
            os.unlink(win)
        except PermissionError:
            # 只读文件：和服务器上的只读文件一样能删——先去掉只读属性
            _clean(os.chmod, win, statmod.S_IWRITE)
            _clean(os.unlink, win)
        except OSError as e:
            raise IOError(_why(e)) from None

    def rmdir(self, path):
        _clean(os.rmdir, to_win(path))

    def remove(self, path):
        try:
            self.unlink(path)
        except PermissionError:
            self.rmdir(path)

    # ---------- 复制 ----------
    @staticmethod
    def _copy(src, dst, cb):
        size = os.path.getsize(src)
        if cb:
            cb(0, size)
        with open(src, "rb") as fi, open(dst, "wb") as fo:
            while True:
                chunk = fi.read(_CHUNK)
                if not chunk:
                    break
                fo.write(chunk)
                if cb:
                    cb(fi.tell(), size)           # 取消：回调里抛异常，这一份没拷完的留在原地
        try:
            shutil.copystat(src, dst)             # 修改时间照搬（和 sftp 一份一份拷的不一样）
        except OSError:
            pass

    def get(self, remote, local, callback=None):
        _clean(self._copy, to_win(remote), local, callback)

    def put(self, local, remote, callback=None):
        win = to_win(remote)
        d = os.path.dirname(win)
        try:
            if d:
                os.makedirs(d, exist_ok=True)
        except OSError as e:
            raise IOError(_why(e)) from None
        _clean(self._copy, local, win, callback)
