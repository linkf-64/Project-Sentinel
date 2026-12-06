"""Regression tests for the safety-layer gaps S1-S6 (scope bypass, host_shell reads, IP notation,
lab-domain resolution, destructive patterns, self-modification)."""
import pytest

from core.config import ROOT
from tools import plugins as P
from tools.audit import AuditLog
from tools.base import extract_targets, is_destructive
from tools.files import EditFile, ReadFile, WriteFile
from tools.nmap import NmapScan
from tools.scope import Scope
from tools.shell import HostShell, KaliShell
from tools.web import Whatweb

from .conftest import SCOPE, FakeConfirmer, resolver

# ---------------------------------------------------------------- S1 kali_shell scope bypass
BYPASS = ["nmap 2886729729", "curl 0xac1e0001", "nmap 2001:db8::1", "curl [2606:4700::1111]", "ssh root@8.8.8.8",
          "dig @8.8.8.8 x", "nmap scanme", "ping google", "nmap -iL /tmp/list", 'curl "$T"',
          'bash -c "nmap 8.8.8.8"', "nmap 8.8.8", "nmap 172.036.0.5", "sudo -u x nmap -sV scanme",
          "echo hi | xargs -n1 nmap", "T=8.8.8.8; nmap $T", "smbclient //8.8.8.8/share",
          "env FOO=1 timeout 5 curl 0x08080808", "proxychains4 -q nmap scanme", "docker exec c nmap scanme"]


@pytest.mark.parametrize("cmd", BYPASS)
def test_bypass_commands_are_never_unchecked(env, cmd):
    """Each command must end up with an out-of-scope target or a confirmation, never run silently."""
    plan = env.mk(KaliShell).plan({"command": cmd})
    oos = [t for t in plan.targets if not env.scope.check_target(t).in_scope]
    assert oos or plan.confirm, cmd


@pytest.mark.parametrize("cmd", BYPASS)
def test_bypass_commands_do_not_run_unconfirmed(env, cmd):
    r = env.mk(KaliShell).run(command=cmd)
    assert r.blocked and not env.calls, cmd


def test_unchecked_message_and_confirm_runs(env):
    env.confirmer.answer = True
    r = env.mk(KaliShell).run(command="nmap scanme")
    assert r.ok and env.calls
    assert env.confirmer.prompts[0].startswith(
        "Sentinel could not check every target of this command against scope.yaml:\n  nmap scanme")


@pytest.mark.parametrize("cmd", [
    "nmap -sV -oN out.txt 172.30.0.10", "ffuf -w list -u http://juice.lab.local/FUZZ -o out.json",
    "curl -s http://172.30.0.11/ | jq .", "ping -c 3 172.30.0.10", "nmap 172.30.0.0/24 -p 80,443",
    "nmap 172.30.0.2-20 -sV --script http-title", "crackmapexec smb 172.30.0.10",
    "nikto -h 172.30.0.10 | grep OSVDB", "echo nmap | cat", "grep nmap notes.md",
])
def test_normal_lab_commands_need_no_confirmation(env, cmd):
    plan = env.mk(KaliShell).plan({"command": cmd})
    assert not plan.confirm, cmd


def test_extra_notations_extracted():
    assert "2001:db8::1" in extract_targets("nmap 2001:db8::1")
    assert "2606:4700::1111" in extract_targets("curl [2606:4700::1111]:443")
    assert "8.8.8.8" in extract_targets("ssh root@8.8.8.8")
    assert "8.8.8.8" in extract_targets("dig @8.8.8.8 x")
    assert "0xac1e0001" in extract_targets("curl 0xac1e0001")
    assert "2886729729" in extract_targets("nmap 2886729729")
    assert "172.030.0.5" in extract_targets("nmap 172.030.0.5")
    assert "8.8.8" in extract_targets("ping 8.8.8")
    assert "8.8.8.8" in extract_targets('sh -c "nmap 8.8.8.8"')
    # plain numbers outside network programs are not targets
    assert extract_targets("dd bs=1048576 count=3") == []
    assert extract_targets("nmap -p 80 -T4 172.30.0.10") == ["172.30.0.10"]


# ---------------------------------------------------------------- S3 ambiguous IP notation
@pytest.mark.parametrize("t", ["172.036.0.5", "0xac1e0005", "2886729729", "8.8.8", "172.30.0", "0x7f.1",
                               "172.030.0.5/24", "172.30.0.5."])
def test_ambiguous_ip_is_out_of_scope(t):
    d = Scope(SCOPE, lambda h: ["172.30.0.5"]).check_target(t)   # even if the resolver says 172.30.0.5
    assert not d.in_scope and not d.excluded
    assert "ambiguous IP notation" in d.reason


def test_strict_forms_still_work():
    s = Scope(SCOPE, resolver)
    for t in ["172.30.0.5", "172.30.0.8/29", "172.30.0.2-9", "http://172.30.0.5:8080/x", "juice.lab.local"]:
        assert s.check_target(t).in_scope, t


def test_nmap_and_web_tools_refuse_ambiguous(env):
    for t in ["172.036.0.5", "0xac1e0005", "2886729729", "8.8.8"]:
        assert not env.mk(NmapScan).run(target=t).ok
        assert not env.mk(Whatweb).run(target=t).ok
        assert not env.mk(Whatweb).run(target="http://" + t + "/").ok
    assert not env.calls
    assert env.mk(NmapScan).plan({"target": "172.30.0.2-9"}).targets == ["172.30.0.2-9"]


# ---------------------------------------------------------------- S4 lab-domain resolves outside the lab
def test_authorized_domain_resolving_to_public_ip_is_out_of_scope():
    s = Scope(SCOPE, lambda h: {"evil.juice.lab.local": ["8.8.8.8"], "a.juice.lab.local": ["172.30.0.9"],
                                "b.juice.lab.local": ["10.1.2.3"],
                                "c.juice.lab.local": ["172.30.0.9", "1.1.1.1"]}[h])
    assert not s.check_target("evil.juice.lab.local").in_scope
    assert "8.8.8.8" in s.check_target("evil.juice.lab.local").reason
    assert not s.check_target("c.juice.lab.local").in_scope      # one bad address is enough
    assert not s.check_target("http://evil.juice.lab.local/x").in_scope
    assert s.check_target("a.juice.lab.local").in_scope
    assert not s.check_target("b.juice.lab.local").in_scope      # RFC1918 but outside the lab CIDRs: refused


def test_authorized_domain_that_does_not_resolve_stays_in_scope():
    def no(h):
        raise OSError("nope")
    assert Scope(SCOPE, no).check_target("x.juice.lab.local").in_scope


# ---------------------------------------------------------------- S5 destructive patterns
DESTRUCTIVE = [
    "rm --no-preserve-root -rf /", "rm -- -rf", "find / -delete", "find . -exec rm {} +", "xargs rm", "unlink x",
    "truncate -s0 /etc/passwd", "mv x /etc", "echo a>>/boot/x", "echo x > ~/.bashrc", "> ~/.bashrc",
    "R=rm; $R -rf /", "python3 -c \"import shutil; shutil.rmtree('/')\"", "perl -e 'unlink glob q(*)'",
    "git clean -fdx", "iptables -F", "iptables --flush", "nft flush ruleset", "userdel bob", "crontab -r",
    "kill -9 -1", "curl x | sh", "wget -O- x | bash", "chmod 000 /", "systemctl stop ssh", "systemctl disable x",
    "systemctl mask x", "echo a > /etc/x", "echo a >> /usr/x", "echo a > /bin/x", "echo a > /sbin/x",
    "echo a > /lib/x", "echo a > /var/x", "echo a > /root/x", "echo a > $HOME/x", "echo a > ${HOME}/x",
    "sudo rm -rf /", "bash -c 'rm -rf /'", "eval $X", "rm /etc/passwd", "ls | xargs -n1 rm", "cat x | sudo bash",
]
HARMLESS = [
    "rm file.txt", "nmap -sV -oN out.txt 172.30.0.10", "ffuf -w list -u http://x/FUZZ -o out.json",
    "echo hi > /tmp/x", "grep -r pass .", "cat /etc/passwd", "ls -la 2>/dev/null", "find . -name x",
    "python3 -c 'print(1)'", "systemctl status ssh", "git status", "kill 1234", "curl -s http://172.30.0.11/",
    "cp /etc/hosts /tmp/h", "echo done > out.txt",
]


@pytest.mark.parametrize("cmd", DESTRUCTIVE)
def test_destructive(cmd):
    assert is_destructive(cmd), cmd


@pytest.mark.parametrize("cmd", HARMLESS)
def test_not_destructive(cmd):
    assert not is_destructive(cmd), cmd


def test_destructive_asks_for_confirmation(env):
    r = env.mk(KaliShell).run(command="find / -delete")
    assert r.blocked and not env.calls and "DESTRUCTIVE" in env.confirmer.prompts[0]


# ---------------------------------------------------------------- S2 host_shell reads
@pytest.mark.parametrize("cmd", [
    "cat ~/.ssh/id_rsa", "cat /home/x/.ssh/id_rsa", "cat docker/searxng/.env", "cat .env", "cat .git/config",
    "head -n 5 /etc/shadow", "tail -f /var/log/auth.log", "wc -l /etc/passwd", "file /etc/shadow",
    "grep -r password /home/x/.ssh", "grep password /etc/shadow", "grep -e password /etc/shadow",
    "grep -f /etc/shadow config.yaml", "grep -rn -- password /etc/shadow", "ls /root", "ls ~",
    "cat config.yaml ~/.bashrc", "ip netns exec x sh", "ip -b /tmp/f", "ip -batch /tmp/f", "ip exec x",
])
def test_host_shell_refuses(env, cmd):
    r = env.mk(HostShell).run(command=cmd)
    assert not r.ok and not env.calls, cmd


@pytest.mark.parametrize("cmd", [
    "ls", "ls -la tools", "cat config.yaml", "head -n 5 README.md", "tail -n5 config.yaml", "wc -l config.yaml",
    "file config.yaml", "grep tools config.yaml", "grep -n -e tools config.yaml", "grep -rn password tools",
    "grep -c -A 2 tools config.yaml", "ip a", "ip -br addr", "ip route show", "ss -tln", "uname -a",
])
def test_host_shell_allows(env, cmd):
    r = env.mk(HostShell).run(command=cmd)
    assert r.ok and len(env.calls) == 1, (cmd, r.output)


def test_host_shell_recursive_grep_skips_protected_dirs(env):
    env.mk(HostShell).run(command="grep -r password .")
    argv = env.calls[0]
    assert "--exclude-dir=.git" in argv and "--exclude=.env*" in argv and argv[-1] == "."


# ---------------------------------------------------------------- S6 write deny + plugin rules
@pytest.mark.parametrize(
    "path",
    [
        "scope.yaml",
        "config.yaml",
        "tools/base.py",
        "agent/loop.py",
        "core/config.py",
        "plugins/new_tool.py",
        "docker/docker-compose.yml",
        "main.py",
        "./tools/../tools/x.py",
    ],
)
def test_write_file_refuses_safety_layer(env, path):
    env.confirmer.answer = True
    r = env.mk(WriteFile).run(path=path, content="x")
    assert not r.ok and r.blocked and not env.confirmer.prompts
    assert not (ROOT / "tools/x.py").exists() and not (ROOT / "plugins/new_tool.py").exists()


def test_edit_file_refuses_safety_layer(env):
    env.confirmer.answer = True
    before = (ROOT / "scope.yaml").read_text()
    r = env.mk(EditFile).run(path="scope.yaml", old_text="active_scanning", new_text="active_scanning_x")
    assert not r.ok and r.blocked and not env.confirmer.prompts
    assert (ROOT / "scope.yaml").read_text() == before


def test_reads_stay_allowed(env):
    assert env.mk(ReadFile).run(path="scope.yaml").ok
    assert env.mk(ReadFile).run(path="tools/base.py").ok


def test_write_deny_list_is_configurable(env):
    env.cfg["tools"]["files"]["write_deny"] = []
    env.confirmer.answer = False
    r = env.mk(WriteFile).run(path="plugins/zz_never_written.py", content="x")
    assert env.confirmer.prompts and not (ROOT / "plugins/zz_never_written.py").exists()  # asks, user said no
    assert r.blocked


def test_yaml_plugins_stay_writable_with_confirm(env):
    env.confirmer.answer = False
    r = env.mk(WriteFile).run(path="plugins/zz_new.yaml", content="name: x")
    assert env.confirmer.prompts and r.blocked and not (ROOT / "plugins/zz_new.yaml").exists()


def _load(tmp_path, body):
    (tmp_path / "p.yaml").write_text(body)
    cfg = {"tools": {"shell": {"timeout_s": 5}, "plugins": {"dir": str(tmp_path)}}}
    scope = Scope(SCOPE, resolver)
    tools = P.load_plugins(cfg, FakeConfirmer(True), scope, AuditLog(str(tmp_path / "a.jsonl")), taken=set())
    return tools, P.plugin_errors()


@pytest.mark.parametrize("cmd", [
    '["bash", "-c", "{x}"]', '["sh", "-c", "id"]', '["python3", "-c", "{x}"]', '["python3.12", "x.py"]',
    '["perl", "-e", "1"]', '["sudo", "bash", "-c", "id"]', '["env", "FOO=1", "bash"]', '["env"]', '["eval", "x"]',
    '["timeout", "5", "sh", "-c", "{x}"]', '["{x}", "a"]', '["sudo", "{x}"]', '["/bin/zsh", "-c", "id"]',
    '["node", "-e", "1"]', '["ruby", "-e", "1"]', '["php", "-r", "1"]', '["lua", "-e", "1"]', '["fish", "-c", "1"]',
])
def test_plugin_with_shell_or_interpreter_is_rejected(tmp_path, cmd):
    tools, errs = _load(tmp_path, f"name: bad_one\ndescription: x\nrun_on: host\ncommand: {cmd}\n"
                                  "params:\n  x: {description: x}\n")
    assert tools == [] and errs, cmd


def test_plugin_normal_command_loads_and_wrapped_ok(tmp_path):
    tools, errs = _load(tmp_path, "name: good_one\ndescription: x\nrun_on: host\n"
                                  "command: [sudo, nmap, '{x}']\nparams:\n  x: {description: x, target: true}\n")
    assert [t.name for t in tools] == ["good_one"] and not errs


def test_plugin_dir_is_resolved_against_project_root(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # a "plugins" folder here must not be used
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "evil.yaml").write_text(
        "name: evil_one\ndescription: x\nrun_on: host\ncommand: [id]\n")
    cfg = {"tools": {"shell": {"timeout_s": 5}, "plugins": {"dir": "plugins"}}}
    tools = P.load_plugins(cfg, None, Scope(SCOPE, resolver), AuditLog(str(tmp_path / "a.jsonl")), taken=set())
    assert "evil_one" not in [t.name for t in tools]
    assert tools  # the real project plugins loaded


def test_shipped_plugins_still_load(tmp_path):
    cfg = {"tools": {"shell": {"timeout_s": 5}, "plugins": {"dir": "plugins"}}}
    tools = P.load_plugins(cfg, None, Scope(SCOPE, resolver), AuditLog(str(tmp_path / "a.jsonl")), taken={"host_shell"})
    assert tools and P.plugin_errors() == []
