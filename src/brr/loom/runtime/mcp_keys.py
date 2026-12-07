"""OS-backed MCP credentials. Values cross the CLI only through a no-echo terminal."""

import ctypes as c
import getpass
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import warnings


KEY = re.compile(r"[A-Z_][A-Z0-9_]{0,127}")
RESERVED = {"HOME", "PATH", "TMPDIR", "LANG", "NODE_OPTIONS", "NODE_PATH", "BASH_ENV", "ENV"}
PREFIXES = ("BRNRD_", "LD_", "DYLD_", "PYTHON")


def names(spec: dict) -> tuple[str, ...]:
    keys = spec.get("keys", [])
    if not isinstance(keys, list) or any(
        not isinstance(key, str) or not KEY.fullmatch(key) or key in RESERVED or key.startswith(PREFIXES)
        for key in keys
    ):
        raise ValueError("MCP keys must be a list of environment variable names for credentials")
    if len(set(keys)) != len(keys):
        raise ValueError("each MCP key name must be unique")
    return tuple(sorted(keys))


def service(root: Path, server: str) -> str:
    namespace = hashlib.sha256(os.fsencode(root.resolve())).hexdigest()
    return f"brnrd.mcp/{namespace}/{server}"


class StoreError(ValueError):
    pass


class Keychain:
    def __init__(self):
        self.api = c.CDLL("/System/Library/Frameworks/Security.framework/Security")
        self.core = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        ptr, binary, size = c.c_void_p, c.c_char_p, c.c_uint32
        ids = [ptr, size, binary, size, binary]
        self.api.SecKeychainFindGenericPassword.argtypes = [*ids, c.POINTER(size), c.POINTER(ptr), c.POINTER(ptr)]
        self.api.SecKeychainAddGenericPassword.argtypes = [*ids, size, binary, c.POINTER(ptr)]
        self.api.SecKeychainItemModifyAttributesAndData.argtypes = [ptr, ptr, size, binary]
        self.api.SecKeychainItemFreeContent.argtypes = [ptr, ptr]
        self.api.SecKeychainSetUserInteractionAllowed.argtypes = [c.c_ubyte]
        self.core.CFRelease.argtypes = [ptr]
        self.core.CFRelease.restype = None

    @staticmethod
    def _identity(service, key):
        service, key = service.encode(), key.encode()
        return None, len(service), service, len(key), key

    def read(self, service, key):
        # A body must never cause a Keychain approval dialog.
        if self.api.SecKeychainSetUserInteractionAllowed(False):
            raise StoreError("macOS Keychain is unavailable")
        size, pointer = c.c_uint32(), c.c_void_p()
        try:
            status = self.api.SecKeychainFindGenericPassword(
                *self._identity(service, key), c.byref(size), c.byref(pointer), None,
            )
        finally:
            self.api.SecKeychainSetUserInteractionAllowed(True)
        if status == -25300:  # errSecItemNotFound
            return None
        if status:
            raise StoreError("macOS Keychain is locked or denied access")
        try:
            return c.string_at(pointer, size.value).decode()
        finally:
            self.api.SecKeychainItemFreeContent(None, pointer)

    def write(self, service, key, value):
        identity, data = self._identity(service, key), value.encode()
        status = self.api.SecKeychainAddGenericPassword(*identity, len(data), data, None)
        if status == -25299:  # errSecDuplicateItem
            item = c.c_void_p()
            status = self.api.SecKeychainFindGenericPassword(*identity, None, None, c.byref(item))
            if not status:
                try:
                    status = self.api.SecKeychainItemModifyAttributesAndData(item, None, len(data), data)
                finally:
                    self.core.CFRelease(item)
        if status:
            raise StoreError("macOS Keychain could not save the key")


class SecretService:
    def __init__(self):
        self.tool = "/usr/bin/secret-tool"
        if not os.access(self.tool, os.X_OK):
            raise StoreError("Secret Service is unavailable; install libsecret's secret-tool")

    def _run(self, args, data=None):
        try:
            return subprocess.run([self.tool, *args], input=data if data is not None else b"",
                                  capture_output=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            raise StoreError("Secret Service is unavailable or locked") from None

    def read(self, service, key):
        result = self._run(["lookup", "service", service, "key", key])
        if result.returncode == 1 and not result.stderr:
            return None
        if result.returncode:
            raise StoreError("Secret Service is unavailable or locked")
        return result.stdout.decode()

    def write(self, service, key, value):
        result = self._run(["store", "--label", "brnrd MCP credential", "service", service, "key", key],
                           value.encode())
        if result.returncode:
            raise StoreError("Secret Service could not save the key")


def store():
    if sys.platform == "darwin":
        try:
            return Keychain()
        except OSError:
            raise StoreError("macOS Keychain is unavailable") from None
    if sys.platform == "linux":
        return SecretService()
    raise StoreError("no supported OS credential store")


def load(root: Path, server: str, keys: tuple[str, ...]) -> dict[str, str]:
    if not keys:
        return {}
    try:
        backend = store()
    except StoreError as exc:
        raise StoreError(f"Cannot load MCP keys {', '.join(keys)}: {exc}") from None
    namespace = service(root, server)
    values = {}
    missing = []
    for key in keys:
        try:
            value = backend.read(namespace, key)
        except (StoreError, UnicodeError):
            raise StoreError(f"MCP key {key} could not be read from the OS credential store") from None
        if not value or "\0" in value:
            missing.append(key)
        else:
            values[key] = value
    if missing:
        raise StoreError("Missing MCP keys: " + ", ".join(missing) + ". Set each from your terminal with "
                         f"brnrd mcp-key {server} KEY.")
    return values


def add_parser(sub):
    parser = sub.add_parser("mcp-key", help="save a kit's MCP key in the OS credential store")
    parser.add_argument("server", help="kit/server (use @commit if ambiguous)")
    parser.add_argument("key", help="environment variable name declared by the server")
    parser.add_argument("--home", help="loom home whose credential store gets the key")
    parser.set_defaults(func=write_key)


def write_key(args):
    from .home import home_for
    from .mcp import select

    try:
        # Owner CLI only. Refuse room calls even when the harness has a PTY,
        # and refuse redirections before getpass can fall back to echoed input.
        if any(os.environ.get(name) for name in ("BRNRD_ROOM", "BRNRD_BODY_SHELL", "BRNRD_WAKE")):
            raise StoreError("MCP keys must be set outside the loom in the owner's terminal")
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            raise StoreError("MCP keys need an interactive terminal with echo disabled")
        home = home_for(args.home)
        server = select(home.root, args.server)
        if args.key not in names(server.spec):
            raise StoreError("this MCP server does not declare that key name")
        backend = store()
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            value = getpass.getpass(f"{args.key}: ")
        if not value or "\0" in value:
            raise StoreError("enter a non-empty MCP key")
        backend.write(service(home.root, server.name), args.key, value)
    except (OSError, EOFError, KeyboardInterrupt, getpass.GetPassWarning, UnicodeError):
        print("MCP key could not be saved in the OS credential store", file=sys.stderr)
        raise SystemExit(1) from None
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from None
    print(f"Saved {args.key} for {server.name} in the OS credential store.")


def redact(result, values):
    """Scrub decoded JSON strings (including field names) before hashing or printing."""
    secrets = sorted(set(values), key=len, reverse=True)
    if not secrets:
        return result, False
    pattern = re.compile("|".join(map(re.escape, secrets)))
    marker = "[REDACTED]"
    # A short secret can itself occur in the usual marker.
    if pattern.search(marker):
        marker = next(chr(code) for code in range(0xE000, 0xF900) if not pattern.search(chr(code)))
    changed = False

    def clean(value):
        nonlocal changed
        if isinstance(value, dict):
            return {clean(key): clean(item) for key, item in value.items()}
        if isinstance(value, list):
            return [clean(item) for item in value]
        if isinstance(value, str):
            value, count = pattern.subn(lambda match: marker, value)
            changed |= bool(count)
        return value

    return clean(result), changed
