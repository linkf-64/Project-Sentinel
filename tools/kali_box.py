"""Start and check the Kali tool box for Kali mode: the Docker container or the user's libvirt VM.

Config:
  tools.kali.backend   = "docker" (container sentinel-kali) | "vm" (libvirt VM, tools run over SSH)
                         | "local" (Sentinel itself runs inside Kali; tools run directly)
  tools.kali.autostart = "all" (Kali + lab targets) | "kali" (Kali only) | "off"
  tools.kali.vm        = name, libvirt_uri, user, ssh_key, known_hosts, host ("auto" = DHCP lease), lab_ip,
                         open_console (show the VM window in virt-manager)
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import time
import uuid
from collections.abc import Callable

from core.config import resolve

from .base import RemoteArgv

LAB_SERVICES = ["juice", "dvwa", "msf2"]


def _kcfg(cfg: dict) -> dict:
    return cfg["tools"]["kali"]


def _run(argv: list[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)


def _desktop_env() -> dict[str, str]:
    """os.environ without this project's virtualenv, so system programs (#!/usr/bin/env python3) find the
    system Python and its modules (virt-manager needs `gi`)."""
    env = dict(os.environ)
    venv = env.pop("VIRTUAL_ENV", None)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env.pop("UV", None)
    parts = env.get("PATH", "").split(os.pathsep)
    if venv:
        parts = [x for x in parts if not x.startswith(venv)]
    env["PATH"] = os.pathsep.join(x for x in parts if not x.endswith(os.sep + ".venv" + os.sep + "bin"))
    return env


def _spawn(argv: list[str], log_path: str | None = None) -> subprocess.Popen:
    """Start a desktop program in its own session with a clean environment; do not wait for it."""
    out = open(log_path, "w") if log_path else subprocess.DEVNULL  # noqa: SIM115 - the child owns it
    try:
        return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                start_new_session=True, env=_desktop_env())
    finally:
        if log_path:
            out.close()


def open_console(cfg: dict, log: Callable[[str], None] = lambda m: None, check_s: float = 2.0) -> bool:
    """Show the VM's console window in Virtual Machine Manager (tools.kali.vm.open_console).

    Returns True only if virt-manager still runs after `check_s`, or handed the request to an
    already open virt-manager (exit code 0)."""
    v = vm_cfg(cfg)
    if not v.get("open_console", True):
        return False
    log_path = str(resolve("logs/virt-manager.log"))
    try:
        # --no-fork: virt-manager's own fork into the background does not survive; our new session is enough
        p = _spawn(["virt-manager", "--connect", v["libvirt_uri"], "--show-domain-console", v["name"], "--no-fork"],
                   log_path)
    except OSError:
        log("Virtual Machine Manager (virt-manager) is not installed, so the VM window cannot open.")
        return False
    try:
        rc = p.wait(timeout=check_s)
    except subprocess.TimeoutExpired:
        rc = None  # still running: the window is open
    if rc not in (None, 0):
        try:
            tail = [x for x in open(log_path).read().strip().splitlines() if x.strip()][-1]
        except (OSError, IndexError):
            tail = f"exit code {rc}"
        log(f"Virtual Machine Manager did not open the VM window: {tail[-200:]} (see {log_path})")
        return False
    log(f"Opened the {v['name']} window in Virtual Machine Manager.")
    return True


def is_running(cfg: dict, name: str | None = None) -> bool:
    name = name or _kcfg(cfg)["container"]
    try:
        p = _run(["docker", "inspect", "-f", "{{.State.Running}}", name], 15)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return p.returncode == 0 and p.stdout.strip() == "true"


def lab_status(cfg: dict) -> dict[str, bool]:
    return {s: is_running(cfg, f"sentinel-{s}") for s in LAB_SERVICES}


VM_DEFAULTS = {"name": "kali-linux", "libvirt_uri": "qemu:///system", "user": "kali",
               "ssh_key": "~/.ssh/sentinel_kali", "known_hosts": "~/.ssh/sentinel_kali_known_hosts",
               "host": "auto", "lab_ip": "172.30.0.6"}
_ip_cache: dict[str, tuple[float, str]] = {}


def vm_cfg(cfg: dict) -> dict:
    return {**VM_DEFAULTS, **(_kcfg(cfg).get("vm") or {})}


def backend(cfg: dict) -> str:
    return str(_kcfg(cfg).get("backend", "docker")).lower()


def _virsh(cfg: dict, *args: str, timeout: float = 30) -> subprocess.CompletedProcess:
    return _run(["virsh", "-c", vm_cfg(cfg)["libvirt_uri"], *args], timeout)


_STARTED_HERE: set[str] = set()  # VMs that this process booted (so it may offer to shut them down)


def started_here(cfg: dict) -> bool:
    return vm_cfg(cfg)["name"] in _STARTED_HERE


def shutdown_vm(cfg: dict) -> tuple[bool, str]:
    """Ask the VM to shut down (ACPI, like the power button). Frees its RAM."""
    v = vm_cfg(cfg)
    try:
        p = _virsh(cfg, "shutdown", v["name"], timeout=30)
    except FileNotFoundError:
        return False, "virsh is not installed (libvirt)."
    if p.returncode != 0:
        return False, f"Could not shut down the VM: {(p.stderr or p.stdout).strip()[-200:]}"
    _STARTED_HERE.discard(v["name"])
    return True, f"The Kali VM ({v['name']}) is shutting down."


def vm_state(cfg: dict) -> str:
    try:
        p = _virsh(cfg, "domstate", vm_cfg(cfg)["name"])
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return p.stdout.strip() if p.returncode == 0 else "missing"


def vm_ip(cfg: dict, fresh: bool = False) -> str | None:
    """Address Sentinel uses for SSH: tools.kali.vm.host, or the DHCP lease of the VM's NAT interface."""
    v = vm_cfg(cfg)
    if v["host"] != "auto":
        return v["host"]
    hit = _ip_cache.get(v["name"])
    if hit and not fresh and time.monotonic() - hit[0] < 60:
        return hit[1]
    for src in ("lease", "arp"):
        try:
            p = _virsh(cfg, "domifaddr", v["name"], "--source", src)
        except (OSError, subprocess.TimeoutExpired):
            return None
        ips = re.findall(r"ipv4\s+(\d+\.\d+\.\d+\.\d+)/", p.stdout)
        ips = [i for i in ips if i != v["lab_ip"]]
        if ips:
            _ip_cache[v["name"]] = (time.monotonic(), ips[0])
            return ips[0]
    return None


def ssh_prefix(cfg: dict) -> list[str]:
    v = vm_cfg(cfg)
    host = vm_ip(cfg) or v["lab_ip"]
    return ["ssh", "-T", "-q", "-i", os.path.expanduser(v["ssh_key"]),
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
            "-o", "ServerAliveInterval=15", "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"UserKnownHostsFile={os.path.expanduser(v['known_hosts'])}",
            f"{v['user']}@{host}"]


# ---------------------------------------------------------------- commands in the box
class KaliArgv(RemoteArgv):
    """argv that runs a shell command in the Kali box (container, VM over SSH, or this machine).

    The command runs in its own process group whose leader PID goes to `pidfile` inside the box, so kill()
    can stop the whole tree there: killing the local docker/ssh client does not reach it."""

    def __init__(self, prefix: list[str], over_ssh: bool, shell_cmd: str):
        self.prefix, self.over_ssh = prefix, over_ssh
        self.pidfile = f"/tmp/sentinel-{uuid.uuid4().hex}.pid"
        wrapper = f'echo $$ > {self.pidfile}; bash -lc "$1"; rc=$?; rm -f {self.pidfile}; exit $rc'
        super().__init__(self._in_box(["setsid", "-w", "bash", "-c", wrapper, "_", shell_cmd]))

    def _in_box(self, argv: list[str]) -> list[str]:
        """argv that runs `argv` in the box (ssh takes one command string)."""
        return self.prefix + [shlex.join(argv)] if self.over_ssh else self.prefix + argv

    def kill(self) -> None:
        """Kill the in-box process group: TERM, then KILL after ~1s. Best effort (the box may be gone)."""
        script = (f'p=$(cat {self.pidfile} 2>/dev/null) || exit 0; kill -TERM -- -"$p"; sleep 1; '
                  f'kill -KILL -- -"$p"; rm -f {self.pidfile}')
        try:
            subprocess.run(self._in_box(["bash", "-c", script]), capture_output=True, timeout=10,
                           start_new_session=True)
        except (OSError, subprocess.SubprocessError):
            pass


def kali_argv(cfg: dict, shell_cmd: str) -> KaliArgv:
    b = _kcfg(cfg).get("backend", "docker")  # exact value, as before (backend() lower-cases; this does not)
    if b == "local":  # Sentinel itself runs on Kali: no container, no SSH
        return KaliArgv([], False, shell_cmd)
    if b == "vm":
        return KaliArgv(ssh_prefix(cfg), True, shell_cmd)
    return KaliArgv(["docker", "exec", _kcfg(cfg)["container"]], False, shell_cmd)


def _port_open(host: str, port: int) -> bool:
    import socket
    try:
        with socket.create_connection((host, port), timeout=3):
            return True
    except OSError:
        return False


def _ssh_ok(cfg: dict, cmd: str = "true") -> subprocess.CompletedProcess | None:
    try:
        return _run(ssh_prefix(cfg) + [cmd], 20)
    except (OSError, subprocess.TimeoutExpired):
        return None


def ensure_vm(cfg: dict, log: Callable[[str], None] = lambda m: None, wait_s: float = 180) -> tuple[bool, str]:
    k, v = _kcfg(cfg), vm_cfg(cfg)
    compose = str(resolve(k.get("compose_file", "docker/docker-compose.yml")))
    want_lab = str(k.get("autostart", "all")).lower() == "all"
    # 1. lab network (the VM's lab NIC needs the br-sentinel bridge) and, for "all", the lab targets
    try:
        if want_lab:
            if not all(lab_status(cfg).values()):
                log("Starting the lab targets (Juice Shop, DVWA, Metasploitable 2)...")
            p = _run(["docker", "compose", "-f", compose, "--profile", "all", "up", "-d", "labdhcp",
                      *LAB_SERVICES], 600)
        else:  # lab targets off: still need the lab bridge and the DHCP server for the VM's lab NIC
            p = _run(["docker", "compose", "-f", compose, "--profile", "vm", "up", "-d", "labdhcp"], 600)
        if p.returncode != 0:
            return False, f"Could not prepare the lab network: {(p.stderr or p.stdout).strip()[-200:]}"
        if is_running(cfg):  # the VM replaces the container: free its RAM
            _run(["docker", "stop", k["container"]], 60)
    except FileNotFoundError:
        return False, "Docker is not installed or not in PATH."
    except subprocess.TimeoutExpired:
        return False, "Docker took too long to start the lab."
    # 2. the VM
    st = vm_state(cfg)
    if st == "missing":
        return False, f"There is no libvirt VM named {v['name']} ({v['libvirt_uri']})."
    if st != "running":
        log(f"Booting the Kali VM ({v['name']}). This takes about a minute...")
        try:
            p = _virsh(cfg, "start", v["name"], timeout=120)
        except FileNotFoundError:
            return False, "virsh is not installed (libvirt)."
        if p.returncode != 0:
            return False, f"Could not start the VM: {(p.stderr or p.stdout).strip()[-200:]}"
        _STARTED_HERE.add(v["name"])
    open_console(cfg, log)  # show the VM (also when it already ran without a window)
    # 3. SSH
    end, last = time.monotonic() + wait_s, None
    while time.monotonic() < end:
        if vm_ip(cfg, fresh=True):
            last = _ssh_ok(cfg)
            if last is not None and last.returncode == 0:
                break
        time.sleep(3)
    else:
        ip = vm_ip(cfg)
        why = ("no IP address yet" if not ip else
               "the SSH server in the VM is off" if not _port_open(ip, 22) else
               "SSH does not accept Sentinel's key" if last is not None and last.returncode == 255 else
               "SSH does not answer")
        return False, (f"The Kali VM runs, but Sentinel cannot log in ({why}). In the VM, run: "
                       f"sudo systemctl enable --now ssh, and add ~/.ssh/sentinel_kali.pub to "
                       f"/home/{v['user']}/.ssh/authorized_keys.")
    lab = _ssh_ok(cfg, f"ip -4 -o addr show | grep -q ' {v['lab_ip']}/'")
    lab_ok = lab is not None and lab.returncode == 0
    msg = f"Kali VM is ready ({v['user']}@{vm_ip(cfg)}). Tools run inside the VM."
    if not lab_ok:
        msg += f" Its lab network card has no address {v['lab_ip']} yet, so it cannot reach the lab targets."
    return True, msg


def ensure_local(cfg: dict) -> tuple[bool, str]:
    """Local backend (Sentinel runs inside Kali): nothing to start; check the tools and the lab address."""
    import shutil
    missing = [t for t in ("nmap", "whatweb", "ffuf", "nikto", "searchsploit") if shutil.which(t) is None]
    lab_ip = vm_cfg(cfg)["lab_ip"]
    try:
        p = _run(["ip", "-4", "-o", "addr", "show"], 10)
        lab_ok = f" {lab_ip}/" in p.stdout
    except (OSError, subprocess.TimeoutExpired):
        lab_ok = False
    msg = "Kali tools run directly on this machine."
    if missing:
        msg += f" Not installed: {', '.join(missing)}."
    if not lab_ok:
        msg += (f" This machine has no lab address {lab_ip}: start the lab on the host"
                " (docker compose --profile vm up -d labdhcp) to reach the lab targets.")
    return True, msg


def ensure_kali(cfg: dict, log: Callable[[str], None] = lambda m: None,
                wait_s: float = 90) -> tuple[bool, str]:
    """Start what tools.kali.autostart asks for. Returns (kali_ready, message). Safe to call again."""
    k = _kcfg(cfg)
    if backend(cfg) == "local":
        return ensure_local(cfg)
    if backend(cfg) == "vm" and str(k.get("autostart", "all")).lower() != "off":
        return ensure_vm(cfg, log)
    mode = str(k.get("autostart", "all")).lower()
    if mode == "off":
        return is_running(cfg), "Kali autostart is off (tools.kali.autostart)."
    compose = str(resolve(k.get("compose_file", "docker/docker-compose.yml")))
    want_lab = mode == "all"
    kali_up = is_running(cfg)
    lab = lab_status(cfg) if want_lab else {}
    if kali_up and all(lab.values()):
        return True, "Kali box and lab targets are running." if want_lab else "Kali box is running."

    argv = ["docker", "compose", "-f", compose]
    if want_lab:
        argv += ["--profile", "all", "up", "-d"]
        log("Starting the Kali box and the lab targets (Juice Shop, DVWA, Metasploitable 2)...")
    else:
        argv += ["up", "-d", "kali"]
        log("Starting the Kali box...")
    try:
        p = _run(argv, 300)
    except FileNotFoundError:
        return False, "Docker is not installed or not in PATH."
    except subprocess.TimeoutExpired:
        return False, "Docker took too long to start the containers."
    if p.returncode != 0:
        err = (p.stderr or p.stdout).strip().splitlines()[-1:] or ["unknown error"]
        return False, f"Could not start the Kali box: {err[0][:200]}"

    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        try:
            if _run(["docker", "exec", k["container"], "true"], 15).returncode == 0:
                break
        except (OSError, subprocess.TimeoutExpired):
            pass
        time.sleep(1)
    else:
        return False, "The Kali container started but does not answer yet."
    if want_lab:
        down = [s for s, up in lab_status(cfg).items() if not up]
        if down:
            return True, f"Kali box is ready. Not running: {', '.join(down)} (see docs/lab.md)."
        return True, "Kali box and lab targets are ready (lab network 172.30.0.0/24)."
    return True, "Kali box is ready."


def stop_all(cfg: dict) -> tuple[bool, str]:
    compose = str(resolve(_kcfg(cfg).get("compose_file", "docker/docker-compose.yml")))
    try:
        p = _run(["docker", "compose", "-f", compose, "--profile", "all", "stop"], 120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"Could not stop the lab: {e}"
    return p.returncode == 0, "Kali box and lab targets stopped." if p.returncode == 0 else p.stderr.strip()[-200:]
