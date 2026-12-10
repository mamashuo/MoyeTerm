# -*- coding: utf-8 -*-
"""Windows 伪终端（ConPTY，Windows 10 1809 起系统自带）。

本机的 cmd / PowerShell / bash 要跑在真正的控制台里才有行编辑、颜色和全屏程序：
这里用系统 API 开一个伪终端，一头交给 shell，另一头给我们读写字节。只用 ctypes，
不引第三方库。

    pty = ConPty(["cmd.exe"], cols=100, rows=30, cwd=..., env={...}, on_output=cb, on_exit=cb)
    pty.write(b"dir\\r")
    pty.resize(120, 40)
    pty.close()            # 先关输入端让 shell 自己退出，等不到再结束进程
"""
import ctypes
import ctypes.wintypes as wt
import subprocess
import threading
import time

_ATTR_PSEUDOCONSOLE = 0x00020016       # PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_CREATE_UNICODE_ENVIRONMENT = 0x00000400   # 自己给环境变量块时必须带上
_STARTF_USESTDHANDLES = 0x00000100         # STARTUPINFO.dwFlags
_STILL_ACTIVE = 259
_READ_BUF = 64 * 1024

HPCON = wt.HANDLE                        # 伪终端句柄（就是指针宽的整数）


class COORD(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class _STARTUPINFOW(ctypes.Structure):       # ctypes.wintypes 里没有现成的，自己照着 SDK 写
    _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR),
                ("lpTitle", wt.LPWSTR), ("dwX", wt.DWORD), ("dwY", wt.DWORD),
                ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD), ("dwXCountChars", wt.DWORD),
                ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                ("lpReserved2", ctypes.POINTER(ctypes.c_byte)), ("hStdInput", wt.HANDLE),
                ("hStdOutput", wt.HANDLE), ("hStdError", wt.HANDLE)]


class _STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", _STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE),
                ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]


def _load():
    """把要用的系统函数声明清楚参数类型（64 位下句柄是指针宽，不声明会被截成 32 位）。
    注意函数名：建属性表的三个是 InitializeProcThreadAttributeList /
    UpdateProcThreadAttribute / DeleteProcThreadAttributeList，没有缩写。"""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    H = wt.HANDLE
    k.CreatePipe.argtypes = [ctypes.POINTER(H), ctypes.POINTER(H), ctypes.c_void_p, wt.DWORD]
    k.CreatePipe.restype = wt.BOOL
    k.CreatePseudoConsole.argtypes = [COORD, H, H, wt.DWORD, ctypes.POINTER(H)]
    k.CreatePseudoConsole.restype = ctypes.HRESULT
    k.ResizePseudoConsole.argtypes = [H, COORD]
    k.ResizePseudoConsole.restype = ctypes.HRESULT
    k.ClosePseudoConsole.argtypes = [H]
    k.ClosePseudoConsole.restype = None
    k.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wt.DWORD, wt.DWORD,
                                                    ctypes.POINTER(ctypes.c_size_t)]
    k.InitializeProcThreadAttributeList.restype = wt.BOOL
    k.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.c_size_t,
                                            ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
                                            ctypes.POINTER(ctypes.c_size_t)]
    k.UpdateProcThreadAttribute.restype = wt.BOOL
    k.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    k.DeleteProcThreadAttributeList.restype = None
    k.CreateProcessW.argtypes = [wt.LPCWSTR, wt.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.BOOL,
                                 wt.DWORD, ctypes.c_void_p, wt.LPCWSTR,
                                 ctypes.POINTER(_STARTUPINFOEXW),
                                 ctypes.POINTER(_PROCESS_INFORMATION)]
    k.ReadFile.argtypes = [H, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    k.ReadFile.restype = wt.BOOL
    k.WriteFile.argtypes = [H, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    k.WriteFile.restype = wt.BOOL
    k.GetExitCodeProcess.argtypes = [H, ctypes.POINTER(wt.DWORD)]
    k.WaitForSingleObject.argtypes = [H, wt.DWORD]
    k.TerminateProcess.argtypes = [H, wt.UINT]
    k.CloseHandle.argtypes = [H]
    return k


_K = _load()


def env_block(env):
    """环境变量字典 -> CreateProcess 要的那种双 \\0 结尾的大串。

    自己拼环境变量块有三个规矩：按名字排序（不分大小写）、不能带 `=C:` 这种开头就是等号的
    盘符伪变量（带着会报「参数错误」）、传给系统时要加「Unicode 环境」标志（见建进程那一段）。"""
    items = [(k, v) for k, v in env.items() if k and not k.startswith("=") and v is not None]
    items.sort(key=lambda kv: kv[0].upper())
    parts = ["%s=%s" % (k, v) for k, v in items]
    return "\0".join(parts) + "\0\0"


def _hr_error(hr):
    """CreatePseudoConsole 失败时给的是 HRESULT：把里面真正的 Win32 错误码取出来包成 OSError。"""
    code = hr & 0xFFFFFFFF
    if code & 0xFFFF0000 == 0x80070000:      # FACILITY_WIN32：低 16 位就是 Win32 错误码
        code &= 0xFFFF
    return ctypes.WinError(code)


class ConPty:
    """一个伪终端 + 跑在里面的进程。输出和退出都从工作线程里回调，回调里别做重活。"""

    def __init__(self, argv, cols, rows, cwd=None, env=None, on_output=None, on_exit=None):
        self._on_output = on_output or (lambda _data: None)
        self._on_exit = on_exit or (lambda: None)
        self._wlock = threading.Lock()
        self._closed = False
        self._exit_sent = False
        self._proc = None
        self._in_w = None
        self._out_r = None
        self._hpc = None
        self.pid = 0
        self._buf = ctypes.create_string_buffer(_READ_BUF)
        k = _K
        in_r, in_w, out_r, out_w = wt.HANDLE(), wt.HANDLE(), wt.HANDLE(), wt.HANDLE()
        for a, b in ((in_r, in_w), (out_r, out_w)):
            if not k.CreatePipe(ctypes.byref(a), ctypes.byref(b), None, 0):
                raise ctypes.WinError(ctypes.get_last_error())
        try:
            hpc = wt.HANDLE()
            hr = k.CreatePseudoConsole(COORD(max(1, cols), max(1, rows)), in_r, out_w, 0,
                                       ctypes.byref(hpc))
            if hr != 0:
                raise _hr_error(hr)
            # 新进程要通过「进程属性表」拿到这个伪终端
            need = ctypes.c_size_t(0)
            k.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(need))
            attr = ctypes.create_string_buffer(need.value)
            if not k.InitializeProcThreadAttributeList(attr, 1, 0, ctypes.byref(need)):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                # 这一项的值就是伪终端句柄本身（微软样例的写法）
                if not k.UpdateProcThreadAttribute(attr, 0, _ATTR_PSEUDOCONSOLE, hpc.value,
                                                   ctypes.sizeof(HPCON), None, None):
                    raise ctypes.WinError(ctypes.get_last_error())
                si = _STARTUPINFOEXW()
                si.StartupInfo.cb = ctypes.sizeof(_STARTUPINFOEXW)
                # 明说不给标准句柄：不然我们自己要有标准输出管道（比如从控制台里跑调试脚本时），
                # 子进程会把它继承过去，输出就绕开伪终端走管道了。没有标准句柄的时候，
                # 挂在伪终端上的进程自己会拿到伪终端的输入输出
                si.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
                si.lpAttributeList = ctypes.cast(attr, ctypes.c_void_p)
                pi = _PROCESS_INFORMATION()
                cmdline = ctypes.create_unicode_buffer(subprocess.list2cmdline(list(argv)))
                block = ctypes.c_wchar_p(env_block(env)) if env is not None else None
                flags = _EXTENDED_STARTUPINFO_PRESENT | \
                    (_CREATE_UNICODE_ENVIRONMENT if env is not None else 0)
                if not k.CreateProcessW(None, cmdline, None, None, False, flags, block, cwd,
                                        ctypes.byref(si), ctypes.byref(pi)):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                k.DeleteProcThreadAttributeList(attr)
        except Exception:
            for h in (in_r, in_w, out_r, out_w):
                if h:
                    k.CloseHandle(h)
            raise
        # 进程起来了：伪终端那头的两个管道端我们不再需要，关掉它们才能在读到末尾时拿到「管道已关闭」
        k.CloseHandle(pi.hThread)
        k.CloseHandle(in_r)
        k.CloseHandle(out_w)
        self._proc, self._in_w, self._out_r, self._hpc = pi.hProcess, in_w, out_r, hpc
        self.pid = pi.dwProcessId
        threading.Thread(target=self._read_loop, daemon=True, name="conpty-read").start()
        threading.Thread(target=self._wait_loop, daemon=True, name="conpty-wait").start()

    # ---------- 回调线程 ----------
    def _read_loop(self):
        k = _K
        n = wt.DWORD()
        try:
            while True:
                if not k.ReadFile(self._out_r, self._buf, _READ_BUF, ctypes.byref(n), None):
                    break
                if n.value:
                    try:
                        self._on_output(self._buf.raw[:n.value])
                    except Exception:
                        pass
        finally:
            if self._out_r:
                k.CloseHandle(self._out_r)
                self._out_r = None
            self._notify_exit()

    def _wait_loop(self):
        """进程自己退出（敲了 exit）：等一小会儿让最后一点输出读完，再收摊。"""
        proc = self._proc
        if proc:
            _K.WaitForSingleObject(proc, 0xFFFFFFFF)
        time.sleep(0.2)
        self.close()

    def _notify_exit(self):
        with self._wlock:
            first = not self._exit_sent
            self._exit_sent = True
        if first:
            try:
                self._on_exit()
            except Exception:
                pass

    # ---------- 对外 ----------
    def write(self, data: bytes):
        with self._wlock:
            if self._in_w is None:
                return
            buf = ctypes.create_string_buffer(data, max(1, len(data)))
            n = wt.DWORD()
            _K.WriteFile(self._in_w, buf, len(data), ctypes.byref(n), None)

    def resize(self, cols, rows):
        if self._hpc is not None and cols > 0 and rows > 0:
            _K.ResizePseudoConsole(self._hpc, COORD(cols, rows))

    def alive(self):
        proc = self._proc
        code = wt.DWORD()
        return bool(proc) and bool(_K.GetExitCodeProcess(proc, ctypes.byref(code))) \
            and code.value == _STILL_ACTIVE

    def close(self):
        """收摊：关输入端（shell 读到结束自己退出）→ 等一会儿 → 还活着就结束它 → 关伪终端。"""
        with self._wlock:
            if self._closed:
                return
            self._closed = True
            h_in, self._in_w = self._in_w, None
            proc, self._proc = self._proc, None
        k = _K
        if h_in:
            k.CloseHandle(h_in)
        if proc:
            k.WaitForSingleObject(proc, 1500)
            code = wt.DWORD()
            if k.GetExitCodeProcess(proc, ctypes.byref(code)) and code.value == _STILL_ACTIVE:
                k.TerminateProcess(proc, 1)
                k.WaitForSingleObject(proc, 2000)
            k.CloseHandle(proc)
        # ClosePseudoConsole 会等里面的进程树都退出才返回，放后台线程里调，不卡界面
        if self._hpc is not None:
            hpc, self._hpc = self._hpc, None
            threading.Thread(target=k.ClosePseudoConsole, args=(hpc,), daemon=True,
                             name="conpty-close").start()
        # 输出那头要等伪终端收了摊才会关；万一来不及，退出回调也不能拖着的界面的状态
        threading.Thread(target=self._late_exit, daemon=True, name="conpty-exit").start()

    def _late_exit(self):
        time.sleep(1.0)
        self._notify_exit()
