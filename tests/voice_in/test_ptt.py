import io
import threading
import time

from voice.ptt import PTTServer, main, send


def mk(tmp_path):
    ev = []
    s = PTTServer(lambda: ev.append("start"), lambda: ev.append("stop"),
                  lambda: ev.append("kill"), path=str(tmp_path / "s.sock"))
    s.start()
    return s, ev


def test_socket_toggle(tmp_path):
    s, ev = mk(tmp_path)
    try:
        assert send("toggle", s.path) == "recording"
        assert send("ping", s.path) == "recording"
        assert send("toggle", s.path) == "idle"
        assert send("start", s.path) == "recording"
        assert send("start", s.path) == "recording"  # idempotent
        assert send("stop", s.path) == "idle"
        assert send("kill", s.path) == "killed"
        assert ev == ["start", "stop", "start", "stop", "kill"]
        assert oct(__import__("os").stat(s.path).st_mode & 0o777) == "0o600"
    finally:
        s.close()


def test_cli(tmp_path, monkeypatch, capsys):
    s, ev = mk(tmp_path)
    monkeypatch.setattr("voice.ptt.socket_path", lambda cfg=None: s.path)
    try:
        assert main(["toggle"]) == 0
        assert capsys.readouterr().out.strip() == "recording"
        assert main(["bogus"]) == 2
    finally:
        s.close()
    assert main(["toggle"]) == 1  # server gone


def test_terminal_fallback(tmp_path):
    s, ev = mk(tmp_path)
    try:
        s.start_terminal(io.StringIO("\n\n")).join(2)
        assert ev == ["start", "stop"]
    finally:
        s.close()


def test_socket_path_prefers_run_user(monkeypatch, tmp_path):
    import os
    from voice import ptt
    run = tmp_path / "run-user"
    run.mkdir(mode=0o700)
    real = ptt.Path
    monkeypatch.setattr(ptt, "Path", lambda p: run if p == f"/run/user/{os.getuid()}" else real(p))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "other"))
    assert ptt.socket_path() == str(run / "sentinel.sock")


def test_socket_path_falls_back_to_xdg_runtime_dir(monkeypatch, tmp_path):
    from voice import ptt
    real = ptt.Path
    monkeypatch.setattr(ptt, "Path", lambda p: real(tmp_path / "missing") if str(p).startswith("/run/user/") else real(p))
    xdg = tmp_path / "xdg"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(xdg))
    assert ptt.socket_path() == str(xdg / "sentinel.sock")
    assert xdg.is_dir()
