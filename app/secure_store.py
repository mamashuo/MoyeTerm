# -*- coding: utf-8 -*-
"""密码存储：Windows DPAPI 加密（绑定本机当前用户），不落明文。"""
import base64
import ctypes
import ctypes.wintypes as wt

# 历史上曾用名 MobaLite，刻意保留原熵值不变，保证旧 sessions.json 里存过的密码照常解密
_ENTROPY = b"MobaLite.v1.key"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _make_blob(data: bytes) -> _DATA_BLOB:
    buf = ctypes.create_string_buffer(data, len(data))
    ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    return _DATA_BLOB(len(data), ptr)


def _protect(data: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kb = _make_blob(data)
    eb = _make_blob(_ENTROPY)
    out = _DATA_BLOB()
    if not crypt32.CryptProtectData(
        ctypes.byref(kb), None, ctypes.byref(eb), None, None,
        _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out),
    ):
        raise OSError("CryptProtectData failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def _unprotect(data: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kb = _make_blob(data)
    eb = _make_blob(_ENTROPY)
    out = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(kb), None, ctypes.byref(eb), None, None,
        _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out),
    ):
        raise OSError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def protect_str(plain: str) -> str:
    """明文 -> DPAPI 密文的 base64 字符串。"""
    return base64.b64encode(_protect(plain.encode("utf-8"))).decode("ascii")


def unprotect_str(enc: str):
    """base64 密文 -> 明文；失败（换用户/损坏）返回 None。"""
    try:
        return _unprotect(base64.b64decode(enc)).decode("utf-8")
    except Exception:
        return None
