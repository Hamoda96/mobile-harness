"""Secrets in your computer's own credential store.

- macOS: the login keychain, through `security` (the way the GitHub CLI's keyring library
  does it: the value goes through stdin, never the command line).
- Linux: the Secret Service (GNOME Keyring, KWallet), through `secret-tool`.
- Windows: the Credential Manager.

mobile-harness config files keep only references (`secret:<name>`). A value is read when a
server starts, and only by mobile-harness itself: the guard never lets an agent read the
store. Values are stored base64-encoded, so any text survives every store unchanged.
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import sys

from . import proc

SERVICE = "mobile-harness"
PREFIX = "mh-base64:"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@-]{0,127}$")
TIMEOUT_S = 30
MAX_BYTES = 2048  # the macOS `security -i` command line has a 4 KB limit


class StoreError(RuntimeError):
    """The store cannot be used; the message says why (never with a secret in it)."""


def backend() -> str:
    """keychain, secret-service, windows, or "" when this computer has none we can use."""
    if sys.platform == "darwin" and shutil.which("security"):
        return "keychain"
    if os.name == "nt":
        return "windows"
    if shutil.which("secret-tool"):
        return "secret-service"
    return ""


def describe(kind: str | None = None) -> str:
    kind = backend() if kind is None else kind
    return {
        "keychain": "the macOS keychain",
        "secret-service": "your keyring (Secret Service)",
        "windows": "the Windows Credential Manager",
    }.get(kind, "no credential store")


def _check_name(name: str) -> None:
    if not NAME.match(name):
        raise StoreError(f"{name!r} is not a valid secret name")


def _encode(value: str) -> str:
    return PREFIX + base64.b64encode(value.encode("utf-8")).decode("ascii")


def _decode(stored: str) -> str:
    stored = stored.strip()
    if stored.startswith(PREFIX):
        return base64.b64decode(stored[len(PREFIX) :]).decode("utf-8")
    return stored  # written by another tool


def put(name: str, value: str) -> None:
    """Save (or replace) a secret, then read it back to be sure."""
    _check_name(name)
    if not value:
        raise StoreError("An empty secret cannot be saved")
    encoded = _encode(value)
    if len(encoded) > MAX_BYTES:
        raise StoreError(f"The secret is too long (over {MAX_BYTES * 3 // 4} characters)")
    kind = backend()
    if kind == "keychain":
        command = (
            f"add-generic-password -U -s '{SERVICE}' -a '{name}' -l '{SERVICE} {name}' "
            f"-w '{encoded}'\n"
        )
        result = proc.run(["security", "-i"], input_text=command, timeout=TIMEOUT_S)
        problem = "" if result.ok else (result.stderr or result.stdout).strip()
    elif kind == "secret-service":
        result = proc.run(
            [
                "secret-tool",
                "store",
                "--label",
                f"{SERVICE} {name}",
                "service",
                SERVICE,
                "account",
                name,
            ],
            input_text=encoded,
            timeout=TIMEOUT_S,
        )
        problem = "" if result.ok else (result.stderr or result.stdout).strip()
    elif kind == "windows":
        problem = _windows().write(name, encoded)
    else:
        raise StoreError("This computer has no credential store mobile-harness can use")
    if problem or get(name) != value:
        raise StoreError(f"Could not save {name} in {describe(kind)}: {problem or 'not found'}")


def get(name: str) -> str | None:
    """The secret, or None when it is not there."""
    _check_name(name)
    kind = backend()
    if kind == "keychain":
        result = proc.run(
            ["security", "find-generic-password", "-s", SERVICE, "-a", name, "-w"],
            timeout=TIMEOUT_S,
        )
        return _decode(result.stdout) if result.ok and result.stdout.strip() else None
    if kind == "secret-service":
        result = proc.run(
            ["secret-tool", "lookup", "service", SERVICE, "account", name], timeout=TIMEOUT_S
        )
        return _decode(result.stdout) if result.ok and result.stdout.strip() else None
    if kind == "windows":
        stored = _windows().read(name)
        return _decode(stored) if stored else None
    return None


def delete(name: str) -> bool:
    """Remove a secret. True if it was there."""
    _check_name(name)
    kind = backend()
    if kind == "keychain":
        result = proc.run(
            ["security", "delete-generic-password", "-s", SERVICE, "-a", name],
            timeout=TIMEOUT_S,
        )
        return result.ok
    if kind == "secret-service":
        there = get(name) is not None
        proc.run(["secret-tool", "clear", "service", SERVICE, "account", name], timeout=TIMEOUT_S)
        return there
    if kind == "windows":
        return _windows().delete(name)
    return False


# ---- Windows Credential Manager -----------------------------------------------------------


class _WindowsStore:
    """Generic credentials named `mobile-harness:<name>`, through advapi32."""

    TYPE_GENERIC = 1
    PERSIST_LOCAL_MACHINE = 2
    NOT_FOUND = 1168

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        class Credential(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
                ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        self.ctypes = ctypes
        self.Credential = Credential
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
        self.write_fn = advapi.CredWriteW
        self.write_fn.argtypes = [ctypes.POINTER(Credential), wintypes.DWORD]
        self.write_fn.restype = wintypes.BOOL
        self.read_fn = advapi.CredReadW
        self.read_fn.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(Credential)),
        ]
        self.read_fn.restype = wintypes.BOOL
        self.delete_fn = advapi.CredDeleteW
        self.delete_fn.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self.delete_fn.restype = wintypes.BOOL
        self.free_fn = advapi.CredFree
        self.free_fn.argtypes = [ctypes.c_void_p]
        self.free_fn.restype = None

    @staticmethod
    def target(name: str) -> str:
        return f"{SERVICE}:{name}"

    def write(self, name: str, value: str) -> str:
        ctypes = self.ctypes
        blob = value.encode("utf-8")
        buffer = ctypes.create_string_buffer(blob, len(blob))
        credential = self.Credential()
        credential.Type = self.TYPE_GENERIC
        credential.TargetName = self.target(name)
        credential.CredentialBlobSize = len(blob)
        credential.CredentialBlob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))
        credential.Persist = self.PERSIST_LOCAL_MACHINE
        credential.UserName = SERVICE
        if not self.write_fn(ctypes.byref(credential), 0):
            return f"Windows error {ctypes.get_last_error()}"
        return ""

    def read(self, name: str) -> str | None:
        ctypes = self.ctypes
        pointer = ctypes.POINTER(self.Credential)()
        if not self.read_fn(self.target(name), self.TYPE_GENERIC, 0, ctypes.byref(pointer)):
            return None
        try:
            found = pointer.contents
            return ctypes.string_at(found.CredentialBlob, found.CredentialBlobSize).decode("utf-8")
        finally:
            self.free_fn(pointer)

    def delete(self, name: str) -> bool:
        return bool(self.delete_fn(self.target(name), self.TYPE_GENERIC, 0))


_WINDOWS: _WindowsStore | None = None


def _windows() -> _WindowsStore:
    global _WINDOWS
    if _WINDOWS is None:
        _WINDOWS = _WindowsStore()
    return _WINDOWS
