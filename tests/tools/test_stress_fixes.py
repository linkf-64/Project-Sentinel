"""Regression tests for the stress-test fixes (exclusions, dynamic programs, forwards, plugin allowlist)."""
import time

import pytest

from tools.base import is_destructive, is_exploit
from tools.plugins import validate_spec
from tools.shell import KaliShell


def outcome(env, cmd):
    env.calls.clear()
    env.confirmer.prompts.clear()
    env.mk(KaliShell).run(command=cmd)
    return "RAN" if env.calls else ("CONFIRM" if env.confirmer.prompts else "HARD")


@pytest.mark.parametrize("cmd", [
    "nmap --exclude 172.30.0.1 172.30.0.0/24", "masscan 172.30.0.0/24 -p80 --exclude 172.30.0.1",
    "ssh -N -L 8080:127.0.0.1:80 user@172.30.0.12", "export T=172.30.0.12; nmap $T", "T=172.30.0.12 nmap $T",
    "curl -H 'X-Forwarded-For: 8.8.8.8' http://172.30.0.12/", "chmod +x exploit.py",
])
def test_runs_silently(env, cmd):
    assert outcome(env, cmd) == "RAN"


@pytest.mark.parametrize("cmd", [
    "nmap -sn 172.30.0.0/24", "nmap 172.30.0.0/24 --exclude 172.30.0.7", "nmap 172.30.0.*", "export T=8.8.8.8; nmap $T",
    "ssh -L 80:8.8.8.8:80 user@172.30.0.5", "./exploit 172.30.0.12", "python3 exploit.py 172.30.0.12",
])
def test_asks(env, cmd):
    assert outcome(env, cmd) == "CONFIRM"


@pytest.mark.parametrize("cmd", ["nmap 172.30.0.2,1", "ssh -L 80:172.30.0.1:80 user@172.30.0.5"])
def test_single_excluded_address_is_hard_blocked(env, cmd):
    assert outcome(env, cmd) == "HARD"


def test_span_prompt_names_the_excluded_host(env):
    outcome(env, "nmap -sn 172.30.0.0/24")
    assert "172.30.0.1" in env.confirmer.prompts[0] and "EXCLUDED" in env.confirmer.prompts[0]


def test_long_command_asks_and_is_fast(env):
    t = time.monotonic()
    assert outcome(env, "echo " + "dd " * 30000) == "CONFIRM"
    assert time.monotonic() - t < 1.0
    assert is_destructive("x" * 9000)


def test_exploit_name_rules():
    assert not is_exploit("gcc exploit.c -o exploit") and is_exploit("./exploit 1.2.3.4")


@pytest.mark.parametrize(
    "cmd",
    [
        ["taskset", "1", "bash"],
        ["flock", "/l", "nmap", "x"],
        ["find", ".", "-exec", "id", ";"],
        ["ssh", "h", "id"],
        ["git", "-c", "x=y", "log"],
        ["tar", "cf", "x", "y"],
    ],
)
def test_plugin_allowlist_rejects(cmd):
    with pytest.raises(ValueError):
        validate_spec({"name": "t_x", "description": "d", "command": cmd, "params": {}}, "t")


def test_plugin_allowlist_accepts_known_tools():
    validate_spec({"name": "t_x", "description": "d", "command": ["sudo", "-n", "nmap", "-sV", "{h}"],
                   "params": {"h": {"description": "h"}}}, "t")
