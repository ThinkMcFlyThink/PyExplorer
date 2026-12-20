"""A small SFTP server on this computer, for the tests that need one (paramiko). It shows this computer's
own files, to a user "ann" who exists only here.

    server = LocalSftp()
    server.fs                       a file system of the app's, connected to it
    server.prefix + "/some/path"    the address of a file
    server.posix = False            as servers that can't rename over a file
    server.dates = False            as servers that don't keep the date a file is given
"""
from __future__ import annotations

import os
import socket
import threading

from explorer.vfs.sftp import CredentialsProvider, SFTPFileSystem

try:
    import paramiko
except ImportError:
    paramiko = None


class LocalSftp:
    posix = dates = True

    def __init__(self) -> None:
        server = self

        class Login(paramiko.ServerInterface):
            def check_auth_password(self, username, password):
                return paramiko.AUTH_SUCCESSFUL if (username, password) == ("ann", "secret") else paramiko.AUTH_FAILED

            def check_channel_request(self, kind, chanid):
                return paramiko.OPEN_SUCCEEDED

            def get_allowed_auths(self, username):
                return "password"

        class Handle(paramiko.SFTPHandle):
            def stat(self):
                return paramiko.SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))

        class Files(paramiko.SFTPServerInterface):
            @staticmethod
            def _try(fn):
                try:
                    return fn()
                except OSError as exc:
                    return paramiko.SFTPServer.convert_errno(exc.errno)

            def list_folder(self, path):
                def work():
                    out = []
                    for n in os.listdir(path):
                        a = paramiko.SFTPAttributes.from_stat(os.lstat(os.path.join(path, n)))
                        a.filename = n
                        out.append(a)
                    return out
                return self._try(work)

            def stat(self, path):
                return self._try(lambda: paramiko.SFTPAttributes.from_stat(os.stat(path)))

            def lstat(self, path):
                return self._try(lambda: paramiko.SFTPAttributes.from_stat(os.lstat(path)))

            def open(self, path, flags, attr):
                def work():
                    fh = os.fdopen(os.open(path, flags, 0o644), "wb" if flags & os.O_WRONLY else "rb")
                    handle = Handle(flags)
                    handle.filename, handle.readfile, handle.writefile = path, fh, fh
                    return handle
                return self._try(work)

            def _ok(self, fn):
                return self._try(lambda: (fn(), paramiko.SFTP_OK)[1])

            def remove(self, path):
                return self._ok(lambda: os.remove(path))

            def mkdir(self, path, attr):
                return self._ok(lambda: os.mkdir(path))

            def rmdir(self, path):
                return self._ok(lambda: os.rmdir(path))

            def chattr(self, path, attr):
                if not server.dates and attr.st_mtime is not None:
                    return paramiko.SFTP_OP_UNSUPPORTED
                return self._ok(lambda: paramiko.SFTPServer.set_file_attr(path, attr))

            def rename(self, old, new):
                return paramiko.SFTP_FAILURE if os.path.lexists(new) else self._ok(lambda: os.rename(old, new))

            def posix_rename(self, old, new):
                return self._ok(lambda: os.replace(old, new)) if server.posix else paramiko.SFTP_OP_UNSUPPORTED

        class Trust(CredentialsProvider):
            def confirm_host_key(self, host, key_type, fingerprint):
                return True

        key = paramiko.RSAKey.generate(2048)
        self._listener = socket.create_server(("127.0.0.1", 0))
        port = self._listener.getsockname()[1]
        self._transports = []

        def serve():
            while True:
                try:
                    sock, _ = self._listener.accept()
                except OSError:
                    return
                transport = paramiko.Transport(sock)
                transport.add_server_key(key)
                transport.set_subsystem_handler("sftp", paramiko.SFTPServer, Files)
                transport.start_server(server=Login())
                self._transports.append(transport)
        threading.Thread(target=serve, daemon=True).start()
        self.prefix = f"sftp://ann@127.0.0.1:{port}"
        self.fs = SFTPFileSystem(self.prefix, {"host": "127.0.0.1", "port": port, "user": "ann", "password": "secret"},
                                 Trust())

    def close(self) -> None:
        self.fs.close()
        self._listener.close()
        for transport in self._transports:
            transport.close()
