"""JSON lines over Unix stream sockets: how every part of Blu talks to every other, and to Blu AOS's shell.

One JSON object a line. A server hands each connection to a handler on a thread of its own and learns who is calling
from the socket itself (SO_PEERCRED), never from what the caller says.
"""

import json
import os
import pwd
import socket
import socketserver
import struct
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

MAX_LINE = 8 * 1024 * 1024       # a line longer than this is refused (an audio chunk is far smaller)


class WireError(Exception):
    pass


def peer(sock: socket.socket) -> tuple[int, int, str]:
    """(pid, uid, account name) of the process at the other end of a Unix socket."""
    raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    pid, uid, _gid = struct.unpack("3i", raw)
    try:
        name = pwd.getpwuid(uid).pw_name
    except KeyError:
        name = str(uid)
    return pid, uid, name


def encode(message: dict) -> bytes:
    return (json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def lines(stream) -> Iterator[dict]:
    """The messages arriving on a binary file object, until it ends. A line that is not a JSON object is skipped."""
    while True:
        line = stream.readline(MAX_LINE + 1)
        if not line:
            return
        if len(line) > MAX_LINE:
            raise WireError("line too long")
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict):
            yield message


class Connection:
    """One open connection, from either end: send() and messages()."""

    def __init__(self, sock: socket.socket):
        self.sock = sock
        self._reader = sock.makefile("rb")
        self._lock = threading.Lock()

    def send(self, message: dict) -> None:
        with self._lock:
            self.sock.sendall(encode(message))

    def messages(self) -> Iterator[dict]:
        return lines(self._reader)

    def receive(self) -> dict | None:
        return next(self.messages(), None)

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def connect(path: Path | str, timeout: float | None = 10.0) -> Connection:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    sock.connect(str(path))
    return Connection(sock)


def call(path: Path | str, request: dict, timeout: float | None = 600.0) -> dict:
    """One request, one reply."""
    conn = connect(path, timeout)
    try:
        conn.send(request)
        reply = conn.receive()
        if reply is None:
            raise WireError("no reply")
        return reply
    finally:
        conn.close()


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(path: Path | str, handle: Callable[[Connection, str], None], mode: int = 0o660) -> _Server:
    """Listen at path; handle(connection, caller's account name) runs on a thread per connection. Returns the server,
    already running on a thread of its own (server.shutdown() stops it)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        path.unlink()

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            conn = Connection(self.request)
            try:
                _pid, _uid, name = peer(self.request)
                handle(conn, name)
            except (OSError, WireError):
                pass
            finally:
                conn.close()

    server = _Server(str(path), Handler)
    os.chmod(path, mode)
    threading.Thread(target=server.serve_forever, daemon=True, name=f"serve {path.name}").start()
    return server


def answer_each(handle: Callable[[dict, str], dict]) -> Callable[[Connection, str], None]:
    """A request-reply handler: every line in gets one line out."""
    def run(conn: Connection, caller: str) -> None:
        for request in conn.messages():
            try:
                reply = handle(request, caller)
            except Exception as error:          # one bad request never takes the service down
                reply = {"ok": False, "error": f"{type(error).__name__}: {error}"}
            conn.send(reply)
    return run
