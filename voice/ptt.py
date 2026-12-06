"""Push-to-talk triggers.

Wayland has no global hotkeys for ordinary apps and evdev needs the `input`
group, so PTT is driven by:
  (a) a UNIX socket ($XDG_RUNTIME_DIR/sentinel.sock) that a KDE global shortcut
      pokes via `python -m voice.ptt toggle|start|stop|kill`;
  (b) a terminal fallback (Enter toggles).
"""
from __future__ import annotations

import logging
import os
import socket
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)
COMMANDS = ("toggle", "start", "stop", "kill", "ping")


def socket_path(cfg: dict[str, Any] | None = None) -> str:
    p = (cfg or {}).get("voice", {}).get("ptt_socket")
    if p:
        return str(p)
    return os.path.join(_runtime_dir(), "sentinel.sock")


def _runtime_dir() -> str:
    """The same folder for the app and for every shortcut that sends it a command.

    /run/user/<uid> first: on WSL2 a terminal and a Windows `wsl.exe` shortcut can get different
    XDG_RUNTIME_DIR values (or none), but both see /run/user/<uid> when systemd runs. On normal
    Linux XDG_RUNTIME_DIR is that same folder."""
    uid = os.getuid()
    run = Path(f"/run/user/{uid}")
    try:
        if run.is_dir() and run.stat().st_uid == uid and os.access(run, os.W_OK):
            return str(run)
    except OSError:
        pass
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/sentinel-{uid}"
    Path(rt).mkdir(mode=0o700, exist_ok=True)
    return rt


class PTTServer:
    """Listens on a UNIX socket; calls on_start/on_stop/on_kill. Tracks `active`."""

    def __init__(self, on_start: Callable[[], None], on_stop: Callable[[], None],
                 on_kill: Callable[[], None] | None = None, path: str | None = None,
                 cfg: dict[str, Any] | None = None):
        self.path = path or socket_path(cfg)
        self.on_start, self.on_stop, self.on_kill = on_start, on_stop, on_kill
        self.active = False
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stopping = False

    def start(self) -> None:
        if os.path.exists(self.path):
            os.unlink(self.path)  # stale socket
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(self.path)
        os.chmod(self.path, 0o600)  # owner only
        s.listen(4)
        s.settimeout(0.3)
        self._sock = s
        self._thread = threading.Thread(target=self._serve, daemon=True, name="ptt-sock")
        self._thread.start()

    @property
    def started(self) -> bool:
        """True after start() (the socket server thread exists)."""
        return self._thread is not None

    def close(self) -> None:
        self._stopping = True
        if self._thread:
            self._thread.join(timeout=2)
        if self._sock:
            self._sock.close()
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass

    def _serve(self) -> None:
        while not self._stopping:
            try:
                conn, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                try:
                    conn.settimeout(1)
                    cmd = conn.recv(64).decode().strip()
                    conn.sendall((self.handle(cmd) + "\n").encode())
                except OSError:
                    pass
                except Exception:  # noqa: BLE001 - bad bytes or a failing callback must not end the thread
                    log.exception("ptt command failed")
                    try:
                        conn.sendall(b"error\n")
                    except OSError:
                        pass

    def handle(self, cmd: str) -> str:
        with self._lock:
            if cmd == "toggle":
                cmd = "stop" if self.active else "start"
            if cmd == "start":
                if not self.active:
                    self.active = True
                    self.on_start()
                return "recording"
            if cmd == "stop":
                if self.active:
                    self.active = False
                    self.on_stop()
                return "idle"
            if cmd == "kill":
                if self.on_kill:
                    self.on_kill()
                return "killed"
            if cmd == "ping":
                return "recording" if self.active else "idle"
        return "error unknown command"

    # terminal fallback ---------------------------------------------------
    def start_terminal(self, stream=None) -> threading.Thread:
        """Press Enter to start, Enter again to stop. Reads `stream` (default stdin)."""
        stream = stream or sys.stdin

        def run():
            for _ in stream:
                self.handle("toggle")

        t = threading.Thread(target=run, daemon=True, name="ptt-tty")
        t.start()
        return t


def send(cmd: str, path: str | None = None, cfg: dict[str, Any] | None = None) -> str:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2)
    try:
        s.connect(path or socket_path(cfg))
        s.sendall(cmd.encode())
        return s.recv(64).decode().strip()
    finally:
        s.close()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or argv[0] not in COMMANDS:
        print(f"usage: python -m voice.ptt {'|'.join(COMMANDS)}", file=sys.stderr)
        return 2
    try:
        print(send(argv[0]))
    except OSError as e:
        print(f"sentinel not running ({e})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
