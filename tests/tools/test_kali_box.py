"""tools.kali_box with a fake docker: no containers are started."""
import subprocess

import pytest

from core.config import load_config
from tools import kali_box


class FakeDocker:
    def __init__(self, running=(), fail_up=False):
        self.running = set(running)
        self.calls = []
        self.fail_up = fail_up

    def __call__(self, argv, timeout):
        self.calls.append(argv)
        if argv[:2] == ["docker", "inspect"]:
            up = argv[-1] in self.running
            return subprocess.CompletedProcess(argv, 0, "true\n" if up else "false\n", "")
        if argv[:2] == ["docker", "compose"]:
            if self.fail_up:
                return subprocess.CompletedProcess(argv, 1, "", "Cannot connect to the Docker daemon")
            if "--profile" in argv:
                self.running |= {"sentinel-kali", "sentinel-juice", "sentinel-dvwa", "sentinel-msf2"}
            else:
                self.running.add("sentinel-kali")
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[:2] == ["docker", "exec"]:
            return subprocess.CompletedProcess(argv, 0 if argv[2] in self.running else 1, "", "")
        raise AssertionError(argv)


@pytest.fixture
def cfg():
    c = load_config()
    c["tools"]["kali"]["backend"] = "docker"
    return c


def test_all_starts_kali_and_lab(cfg, monkeypatch):
    d = FakeDocker()
    monkeypatch.setattr(kali_box, "_run", d)
    cfg["tools"]["kali"]["autostart"] = "all"
    ok, msg = kali_box.ensure_kali(cfg, wait_s=2)
    assert ok and "lab targets are ready" in msg
    up = [c for c in d.calls if c[:2] == ["docker", "compose"]]
    assert len(up) == 1 and up[0][-4:] == ["--profile", "all", "up", "-d"]


def test_kali_only(cfg, monkeypatch):
    d = FakeDocker()
    monkeypatch.setattr(kali_box, "_run", d)
    cfg["tools"]["kali"]["autostart"] = "kali"
    ok, msg = kali_box.ensure_kali(cfg, wait_s=2)
    assert ok and msg == "Kali box is ready."
    assert [c for c in d.calls if c[:2] == ["docker", "compose"]][0][-3:] == ["up", "-d", "kali"]


def test_already_running_does_nothing(cfg, monkeypatch):
    d = FakeDocker(running={"sentinel-kali", "sentinel-juice", "sentinel-dvwa", "sentinel-msf2"})
    monkeypatch.setattr(kali_box, "_run", d)
    ok, _ = kali_box.ensure_kali(cfg, wait_s=2)
    assert ok and not [c for c in d.calls if c[:2] == ["docker", "compose"]]


def test_off_and_failure(cfg, monkeypatch):
    d = FakeDocker()
    monkeypatch.setattr(kali_box, "_run", d)
    cfg["tools"]["kali"]["autostart"] = "off"
    ok, msg = kali_box.ensure_kali(cfg)
    assert not ok and "off" in msg and not [c for c in d.calls if c[:2] == ["docker", "compose"]]
    cfg["tools"]["kali"]["autostart"] = "all"
    monkeypatch.setattr(kali_box, "_run", FakeDocker(fail_up=True))
    ok, msg = kali_box.ensure_kali(cfg)
    assert not ok and "Cannot connect" in msg


# ---- VM backend (fake virsh / ssh / docker)
class FakeVM(FakeDocker):
    def __init__(self, state="shut off", ssh_ok=True, lab_ip=True, **kw):
        super().__init__(**kw)
        self.state, self.ssh_ok, self.lab_ip = state, ssh_ok, lab_ip

    def __call__(self, argv, timeout):
        if argv[0] == "virsh":
            self.calls.append(argv)
            sub = argv[3]
            if sub == "domstate":
                return subprocess.CompletedProcess(argv, 0, self.state + "\n", "")
            if sub == "start":
                self.state = "running"
                return subprocess.CompletedProcess(argv, 0, "Domain started\n", "")
            if sub == "domifaddr":
                out = " vnet0  52:54:00:12:34:56  ipv4  192.168.122.50/24\n" if self.state == "running" else ""
                return subprocess.CompletedProcess(argv, 0, out, "")
        if argv[0] == "ssh":
            self.calls.append(argv)
            cmd = argv[-1]
            if not self.ssh_ok:
                return subprocess.CompletedProcess(argv, 255, "", "Permission denied")
            if "grep -q" in cmd:
                return subprocess.CompletedProcess(argv, 0 if self.lab_ip else 1, "", "")
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[:2] == ["docker", "stop"]:
            self.calls.append(argv)
            self.running.discard(argv[-1])
            return subprocess.CompletedProcess(argv, 0, "", "")
        return super().__call__(argv, timeout)


SPAWNED: list = []


class FakeProc:
    def __init__(self, rc=None):
        self.rc = rc

    def wait(self, timeout=None):
        if self.rc is None:
            import subprocess
            raise subprocess.TimeoutExpired("virt-manager", timeout)
        return self.rc


@pytest.fixture
def vmcfg(cfg, monkeypatch):
    monkeypatch.setattr(kali_box, "_spawn", lambda argv, log_path=None: SPAWNED.append(argv) or FakeProc())  # no window
    SPAWNED.clear()
    cfg["tools"]["kali"]["backend"] = "vm"
    cfg["tools"]["kali"]["autostart"] = "all"
    kali_box._ip_cache.clear()
    return cfg


def test_vm_boots_and_stops_container(vmcfg, monkeypatch):
    d = FakeVM(running={"sentinel-kali"})
    monkeypatch.setattr(kali_box, "_run", d)
    monkeypatch.setattr(kali_box.time, "sleep", lambda s: None)
    ok, msg = kali_box.ensure_kali(vmcfg)
    assert ok and "Kali VM is ready" in msg and "192.168.122.50" in msg and "no address" not in msg
    assert ["docker", "stop", "sentinel-kali"] in d.calls
    assert any(c[0] == "virsh" and c[3] == "start" for c in d.calls)
    lab_up = [c for c in d.calls if c[:2] == ["docker", "compose"]][0]
    assert lab_up[-4:] == ["labdhcp", "juice", "dvwa", "msf2"] and "kali" not in lab_up


def test_vm_already_running_no_start(vmcfg, monkeypatch):
    d = FakeVM(state="running", running={"sentinel-juice", "sentinel-dvwa", "sentinel-msf2"})
    monkeypatch.setattr(kali_box, "_run", d)
    ok, _ = kali_box.ensure_kali(vmcfg)
    assert ok and not any(c[0] == "virsh" and c[3] == "start" for c in d.calls)


def test_vm_ssh_refused_explains_setup(vmcfg, monkeypatch):
    monkeypatch.setattr(kali_box, "_run", FakeVM(ssh_ok=False))
    monkeypatch.setattr(kali_box.time, "sleep", lambda s: None)
    monkeypatch.setattr(kali_box, "_port_open", lambda h, p: True)
    ok, msg = kali_box.ensure_vm(vmcfg, wait_s=0.05)
    assert not ok and "does not accept" in msg and "authorized_keys" in msg
    monkeypatch.setattr(kali_box, "_port_open", lambda h, p: False)
    ok, msg = kali_box.ensure_vm(vmcfg, wait_s=0.05)
    assert not ok and "SSH server in the VM is off" in msg and "systemctl enable --now ssh" in msg


def test_vm_without_lab_ip_warns(vmcfg, monkeypatch):
    monkeypatch.setattr(kali_box, "_run", FakeVM(lab_ip=False))
    monkeypatch.setattr(kali_box.time, "sleep", lambda s: None)
    ok, msg = kali_box.ensure_kali(vmcfg)
    assert ok and "no address 172.30.0.6" in msg


def test_kali_argv_vm_uses_ssh_and_kill_over_ssh(vmcfg, monkeypatch):
    monkeypatch.setattr(kali_box, "vm_ip", lambda cfg, fresh=False: "192.168.122.50")
    a = kali_box.kali_argv(vmcfg, "nmap -sV 172.30.0.11")
    user = vmcfg["tools"]["kali"]["vm"]["user"]
    assert a[0] == "ssh" and f"{user}@192.168.122.50" in a and "BatchMode=yes" in a
    assert a[-1].startswith("setsid -w bash -c ") and a[-1].endswith("'nmap -sV 172.30.0.11'")
    issued = []
    monkeypatch.setattr(kali_box.subprocess, "run", lambda argv, **k: issued.append(argv))
    a.kill()
    assert issued[0][0] == "ssh" and a.pidfile in issued[0][-1] and "kill -TERM" in issued[0][-1]


def test_kali_argv_backend_name_is_case_insensitive(vmcfg, monkeypatch):
    """kali_argv must pick the same backend as ensure_kali: "VM" is the VM, not the docker container."""
    monkeypatch.setattr(kali_box, "vm_ip", lambda cfg, fresh=False: "192.168.122.50")
    vmcfg["tools"]["kali"]["backend"] = "VM"
    assert kali_box.backend(vmcfg) == "vm"
    a = kali_box.kali_argv(vmcfg, "id")
    assert a[0] == "ssh" and a.over_ssh


def test_kali_mode_opens_vm_window(vmcfg, monkeypatch):
    monkeypatch.setattr(kali_box, "_run", FakeVM())
    monkeypatch.setattr(kali_box.time, "sleep", lambda s: None)
    logs: list[str] = []
    ok, _ = kali_box.ensure_kali(vmcfg, logs.append)
    assert ok
    assert SPAWNED == [["virt-manager", "--connect", "qemu:///system", "--show-domain-console", "kali-linux",
                        "--no-fork"]]
    assert any("Virtual Machine Manager" in m for m in logs)


def test_vm_window_can_be_switched_off(vmcfg, monkeypatch):
    vmcfg["tools"]["kali"]["vm"]["open_console"] = False
    monkeypatch.setattr(kali_box, "_run", FakeVM())
    monkeypatch.setattr(kali_box.time, "sleep", lambda s: None)
    ok, _ = kali_box.ensure_kali(vmcfg)
    assert ok and SPAWNED == []


def test_missing_virt_manager_is_not_fatal(vmcfg, monkeypatch):
    def boom(argv, log_path=None):
        raise FileNotFoundError("virt-manager")
    monkeypatch.setattr(kali_box, "_spawn", boom)
    monkeypatch.setattr(kali_box, "_run", FakeVM())
    monkeypatch.setattr(kali_box.time, "sleep", lambda s: None)
    logs: list[str] = []
    ok, _ = kali_box.ensure_kali(vmcfg, logs.append)
    assert ok and any("not installed" in m for m in logs)


def test_vm_window_crash_is_reported(vmcfg, monkeypatch, tmp_path):
    log = tmp_path / "vm.log"
    log.write_text("Traceback...\nModuleNotFoundError: No module named 'gi'\n")
    monkeypatch.setattr(kali_box, "resolve", lambda p: log if "virt-manager" in str(p) else p)
    monkeypatch.setattr(kali_box, "_spawn", lambda argv, log_path=None: FakeProc(rc=1))
    msgs: list[str] = []
    assert kali_box.open_console(vmcfg, msgs.append) is False
    assert "did not open" in msgs[0] and "No module named 'gi'" in msgs[0]


def test_vm_window_handed_to_open_virt_manager(vmcfg, monkeypatch):
    monkeypatch.setattr(kali_box, "_spawn", lambda argv, log_path=None: FakeProc(rc=0))
    assert kali_box.open_console(vmcfg) is True


def test_desktop_env_drops_project_venv(monkeypatch):
    monkeypatch.setenv("VIRTUAL_ENV", "/p/.venv")
    monkeypatch.setenv("PATH", "/p/.venv/bin:/usr/local/bin:/usr/bin")
    env = kali_box._desktop_env()
    assert "VIRTUAL_ENV" not in env and env["PATH"] == "/usr/local/bin:/usr/bin"


def test_local_backend_runs_directly_and_kills_locally(cfg, monkeypatch):
    cfg["tools"]["kali"]["backend"] = "local"
    a = kali_box.kali_argv(cfg, "nmap -sV 172.30.0.11")
    assert a[:3] == ["setsid", "-w", "bash"] and a[-1] == "nmap -sV 172.30.0.11"
    assert a.prefix == [] and not a.over_ssh
    issued = []
    monkeypatch.setattr(kali_box.subprocess, "run", lambda argv, **k: issued.append(argv))
    a.kill()
    assert issued[0][:2] == ["bash", "-c"] and a.pidfile in issued[0][2]


def test_local_backend_ensure_kali_starts_nothing(cfg, monkeypatch):
    cfg["tools"]["kali"]["backend"] = "local"
    calls = []

    def fake_run(argv, timeout):
        calls.append(argv)
        import subprocess
        return subprocess.CompletedProcess(argv, 0, "2: eth1 inet 172.30.0.6/24 brd", "")
    monkeypatch.setattr(kali_box, "_run", fake_run)
    monkeypatch.setattr(kali_box, "_spawn", lambda *a, **k: pytest.fail("no window in local mode"))
    ok, msg = kali_box.ensure_kali(cfg)
    assert ok and "directly" in msg and "no lab address" not in msg
    assert all(c[0] == "ip" for c in calls)   # no docker, no virsh


# ---- S4: remember who booted the VM; shut it down to free RAM
def test_started_here_only_after_our_boot(vmcfg, monkeypatch):
    kali_box._STARTED_HERE.clear()
    d = FakeVM(state="running", running={"sentinel-juice", "sentinel-dvwa", "sentinel-msf2"})
    monkeypatch.setattr(kali_box, "_run", d)
    monkeypatch.setattr(kali_box.time, "sleep", lambda s: None)
    kali_box.ensure_kali(vmcfg)
    assert not kali_box.started_here(vmcfg)          # it already ran: not ours to shut down
    d2 = FakeVM(running=set())
    monkeypatch.setattr(kali_box, "_run", d2)
    kali_box.ensure_kali(vmcfg)
    assert kali_box.started_here(vmcfg)


def test_shutdown_vm(vmcfg, monkeypatch):
    kali_box._STARTED_HERE.add("kali-linux")
    calls = []

    def run(argv, timeout):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "Domain is being shutdown\n", "")
    monkeypatch.setattr(kali_box, "_run", run)
    ok, msg = kali_box.shutdown_vm(vmcfg)
    assert ok and "shutting down" in msg and calls[-1][-2:] == ["shutdown", "kali-linux"]
    assert not kali_box.started_here(vmcfg)
    monkeypatch.setattr(
        kali_box, "_run", lambda argv, timeout: subprocess.CompletedProcess(argv, 1, "", "domain is not running")
    )
    ok, msg = kali_box.shutdown_vm(vmcfg)
    assert not ok and "not running" in msg
