"""One credential per OS account. Never fall back to plaintext storage."""

import os, sys, json, ctypes as ct
from ctypes import wintypes as w

TARGET = "gcompute/desktop/v1"


class Credential(ct.Structure):
    _fields_ = [
        ("Flags", w.DWORD),
        ("Type", w.DWORD),
        ("TargetName", w.LPWSTR),
        ("Comment", w.LPWSTR),
        ("LastWritten", w.FILETIME),
        ("CredentialBlobSize", w.DWORD),
        ("CredentialBlob", ct.c_void_p),
        ("Persist", w.DWORD),
        ("AttributeCount", w.DWORD),
        ("Attributes", ct.c_void_p),
        ("TargetAlias", w.LPWSTR),
        ("UserName", w.LPWSTR),
    ]


def windows(op, data):
    api = ct.WinDLL("advapi32", use_last_error=True)
    ptr = ct.POINTER(Credential)
    api.CredReadW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ct.POINTER(ptr)]
    api.CredWriteW.argtypes = [ptr, w.DWORD]
    api.CredFree.argtypes = [ct.c_void_p]
    api.CredFree.restype = None
    api.CredDeleteW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD]
    if op == "set":
        buf = ct.create_string_buffer(data.encode())
        c = Credential(
            Type=1,
            TargetName=TARGET,
            UserName="gcompute",
            Persist=2,
            CredentialBlobSize=len(buf) - 1,
            CredentialBlob=ct.addressof(buf),
        )
        if api.CredWriteW(ct.byref(c), 0):
            return
    elif op == "delete":
        if api.CredDeleteW(TARGET, 1, 0):
            return
    else:
        p = ptr()
        if api.CredReadW(TARGET, 1, 0, ct.byref(p)):
            try:
                return ct.string_at(
                    p.contents.CredentialBlob, p.contents.CredentialBlobSize
                ).decode()
            finally:
                api.CredFree(p)
    err = ct.get_last_error()
    if err == 1168 and op != "set":
        return None
    raise ct.WinError(err)


def vault(op="get", value=None):
    data = json.dumps(value)
    if os.name == "nt":
        raw = windows(op, data)
    else:
        try:
            if sys.platform == "darwin":
                from keyring.backends.macOS import Keyring
            else:
                from keyring.backends.SecretService import Keyring
        except ImportError:
            raise ValueError(
                "Use Python with keyring and a native system credential store."
            ) from None
        key = Keyring()
        if op == "set":
            return key.set_password(TARGET, "device", data)
        if op == "delete":
            return key.delete_password(TARGET, "device")
        raw = key.get_password(TARGET, "device")
    return json.loads(raw) if raw else None


def protect_backup(data):
    if os.name != "nt":
        return data

    class Blob(ct.Structure):
        _fields_ = [("size", w.DWORD), ("ptr", ct.c_void_p)]

    buf = ct.create_string_buffer(data)
    src = Blob(len(data), ct.addressof(buf))
    dest = Blob()
    api = ct.WinDLL("crypt32", use_last_error=True)
    if not api.CryptProtectData(
        ct.byref(src), None, None, None, None, 1, ct.byref(dest)
    ):
        raise ct.WinError(ct.get_last_error())
    try:
        return ct.string_at(dest.ptr, dest.size)
    finally:
        ct.windll.kernel32.LocalFree(ct.c_void_p(dest.ptr))
