"""
FTPFileSystem - plain FTP and FTPS (FTP over TLS). Uses Python's built-in
``ftplib`` so it works without installing anything.

One "control" connection is kept for listings; every file transfer opens
its own short-lived connection so a big download never blocks browsing.

FTPS checks the server's certificate the way a web browser does. A server
whose certificate no authority vouches for (a NAS's own, self-made one) is
shown to you once - its fingerprint - and remembered if you trust it, in
ftps_certificates.json in the settings folder. If it ever changes, we refuse
to connect, as for SSH server keys (vfs/sftp.py): someone may be in between.
"""
from __future__ import annotations

import calendar
import ftplib
import hashlib
import posixpath
import ssl
import threading
import time
from typing import BinaryIO, Iterator, Optional

from ..core.fileinfo import FileEntry
from ..core.paths import config_file
from ..core.storage import JsonStore
from . import patience
from .base import RemoteFileSystem, plain_name
from .sftp import CredentialsProvider

_pins_lock = threading.Lock()


def _pins() -> JsonStore:
    return JsonStore(config_file("ftps_certificates.json"))


def certificate_fingerprint(der: bytes) -> str:
    return hashlib.sha256(der).digest().hex(":")


def _unverified_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE         # (checked by its fingerprint instead)
    return context


class _TransferStream:
    """File-like wrapper around an FTP data connection."""

    def __init__(self, conn: ftplib.FTP, sock, mode: str) -> None:
        self._conn, self._sock = conn, sock
        self._fh = sock.makefile(mode)

    def read(self, n: int = -1) -> bytes:
        return self._fh.read(n)

    def write(self, data: bytes) -> int:
        self._fh.write(data)
        return len(data)

    def close(self) -> None:
        try:
            self._fh.close()
            self._sock.close()
            self._conn.voidresp()
        finally:
            try:
                self._conn.quit()
            except (OSError, ftplib.Error):
                self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FTPFileSystem(RemoteFileSystem):
    can_seek = False

    def __init__(self, prefix: str, conn: dict, credentials: CredentialsProvider) -> None:
        super().__init__(prefix, conn)
        self.scheme = conn.get("protocol", "ftp")
        self._credentials = credentials
        self._lock = threading.RLock()
        self._ftp: Optional[ftplib.FTP] = None
        self._mlsd_ok = True

    def _tls_connection(self, host: str, port: int) -> ftplib.FTP_TLS:
        """Connected and encrypted (before any password is sent), with the certificate checked."""
        ftp = ftplib.FTP_TLS(timeout=patience.seconds(20), context=ssl.create_default_context())
        try:
            ftp.connect(host, port)
            ftp.auth()
            return ftp                              # a certificate an authority vouches for
        except ssl.SSLCertVerificationError:
            ftp.close()
        ftp = ftplib.FTP_TLS(timeout=patience.seconds(20), context=_unverified_context())
        ftp.connect(host, port)
        ftp.auth()
        fingerprint = certificate_fingerprint(ftp.sock.getpeercert(binary_form=True) or b"")
        key = f"{host.lower()}:{port}"
        with _pins_lock:
            known = (_pins().load(default={}) or {}).get(key)
        if known == fingerprint:
            return ftp
        if known:
            ftp.close()
            raise OSError(f"The certificate of {host} is not the one you trusted before. Someone may be "
                          "intercepting the connection, so PyExplorer won't connect. If the server really has "
                          "a new certificate, remove its line from ftps_certificates.json in the settings folder.")
        if not self._credentials.confirm_host_key(host, "TLS certificate (no authority vouches for it)",
                                                  fingerprint):
            ftp.close()
            raise OSError("Certificate rejected")
        with _pins_lock:
            store = _pins()
            pins = store.load(default={}) or {}
            pins[key] = fingerprint
            store.save(pins)
        return ftp

    def _new_connection(self) -> ftplib.FTP:
        tls = self.scheme == "ftps"
        host, port = self.conn["host"], int(self.conn.get("port") or 21)
        if tls:
            ftp = self._tls_connection(host, port)
        else:
            ftp = ftplib.FTP(timeout=patience.seconds(20))
            ftp.connect(host, port)
        if not self.conn.get("password"):
            saved = self._credentials.saved_login(self.conn)          # remembered in the keyring?
            if saved:
                self.conn["user"], self.conn["password"] = saved
        user = self.conn.get("user") or "anonymous"
        password = self.conn.get("password") or ""
        try:
            ftp.login(user, password)
        except ftplib.error_perm:
            answer = self._credentials.ask_login(self.conn, "Please log in.")
            if not answer:
                raise OSError("Authentication cancelled")
            user, password = answer[0] or user, answer[1]
            ftp.login(user, password)
            self.conn["user"], self.conn["password"] = user, password
            if len(answer) > 2 and answer[2]:
                self._credentials.save_login(self.conn, user, password)
        if tls:
            ftp.prot_p()        # encrypt file transfers too
        ftp.encoding = "utf-8"
        return ftp

    def _control(self) -> ftplib.FTP:
        if self._ftp is not None:
            try:
                self._ftp.voidcmd("NOOP")
                return self._ftp
            except (OSError, ftplib.Error):
                self._ftp = None
        try:
            self._ftp = self._new_connection()
        except (ftplib.Error, OSError) as exc:
            raise OSError(f"Cannot connect to {self.conn['host']}: {exc}") from exc
        return self._ftp

    # -- listing -----------------------------------------------------------------
    def _list(self, remote: str):
        ftp = self._control()
        results = []
        if self._mlsd_ok:
            try:
                for name, facts in ftp.mlsd(remote, facts=["type", "size", "modify"]):
                    kind = facts.get("type", "file")
                    if kind in ("cdir", "pdir") or not plain_name(name):
                        continue
                    mtime = 0.0
                    if "modify" in facts:
                        try:
                            mtime = calendar.timegm(time.strptime(facts["modify"][:14], "%Y%m%d%H%M%S"))
                        except ValueError:
                            pass
                    results.append((name, kind == "dir", int(facts.get("size", 0) or 0), float(mtime)))
                return results
            except ftplib.error_perm:
                self._mlsd_ok = False          # old server: fall back to LIST
        lines = []
        ftp.retrlines("LIST " + remote, lines.append)
        for line in lines:                     # unix style: drwxr-xr-x 1 o g 4096 Jan 1 12:00 name
            parts = line.split(None, 8)
            if len(parts) < 9:
                continue
            name = parts[8].split(" -> ")[0]
            if not plain_name(name):
                continue
            size = int(parts[4]) if parts[4].isdigit() else 0
            results.append((name, line.startswith("d"), size, 0.0))
        return results

    def list_dir(self, path: str) -> Iterator[FileEntry]:
        remote = self.to_remote(path)
        with self._lock:
            rows = self._list(remote)
        folder_uri = self.to_uri(remote)
        for name, is_dir, size, mtime in rows:
            yield FileEntry(name, self.to_uri(posixpath.join(remote, name)), folder_uri, is_dir,
                            0 if is_dir else size, mtime, False, name.startswith("."))

    def stat(self, path: str) -> FileEntry:
        remote = self.to_remote(path)
        if remote == "/":
            return FileEntry("/", self.to_uri("/"), self.to_uri("/"), True)
        parent = posixpath.dirname(remote)
        name = posixpath.basename(remote)
        for entry in self.list_dir(self.to_uri(parent)):
            if entry.name == name:
                return entry
        raise FileNotFoundError(path)

    # -- changing ----------------------------------------------------------------
    def _cmd(self, method: str, *args):
        with self._lock:
            try:
                return getattr(self._control(), method)(*args)
            except ftplib.Error as exc:
                raise OSError(str(exc)) from exc

    def mkdir(self, path: str) -> None:
        self._cmd("mkd", self.to_remote(path))

    def rename(self, src: str, dst: str) -> None:
        self._cmd("rename", self.to_remote(src), self.to_remote(dst))

    def replace(self, src: str, dst: str) -> None:
        self.rename(src, dst)                    # (most servers rename over a file; the others say no)

    def remove_file(self, path: str) -> None:
        self._cmd("delete", self.to_remote(path))

    def remove_dir(self, path: str) -> None:
        self._cmd("rmd", self.to_remote(path))

    def open_read(self, path: str) -> BinaryIO:
        conn = self._new_connection()
        conn.voidcmd("TYPE I")
        return _TransferStream(conn, conn.transfercmd("RETR " + self.to_remote(path)), "rb")

    def open_write(self, path: str) -> BinaryIO:
        conn = self._new_connection()
        conn.voidcmd("TYPE I")
        return _TransferStream(conn, conn.transfercmd("STOR " + self.to_remote(path)), "wb")

    def close(self) -> None:
        with self._lock:
            if self._ftp is not None:
                try:
                    self._ftp.quit()
                except (OSError, ftplib.Error):
                    pass
            self._ftp = None
