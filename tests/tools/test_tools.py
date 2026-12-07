import os
import re
import threading
import time
from pathlib import Path

from tools import base
from tools.exploitdb import SearchExploit
from tools.files import ListDir, ReadFile, WriteFile
from tools.nmap import NmapScan, parse_nmap_xml, summarize_nmap
from tools.registry import build_tools
from tools.scope import extract_host
from tools.shell import HostShell, KaliShell
from tools.web import Ffuf, Nikto, Whatweb

FX = Path(__file__).parent / "fixtures"
NMAP_XML = (Path(__file__).parent / "nmap_fixture.xml").read_text()


# ---- scope
def test_in_scope_ip_no_confirmation(env):
    env.stdout = NMAP_XML
    r = env.mk(NmapScan).run(target="172.30.0.11")
    assert r.ok and not r.blocked and env.confirmer.prompts == []


def test_out_of_scope_ip_blocked(env):
    r = env.mk(NmapScan).run(target="8.8.8.8")
    assert r.blocked and not r.ok and r.summary == "Blocked: 8.8.8.8 is out of scope."
    assert len(env.confirmer.prompts) == 1 and env.calls == []


def test_out_of_scope_runs_when_confirmed(env):
    env.stdout = NMAP_XML
    env.confirmer.answer = True
    assert env.mk(NmapScan).run(target="8.8.8.8").ok


def test_excluded_blocked_even_in_cidr(env):
    env.confirmer.answer = True
    r = env.mk(NmapScan).run(target="172.30.0.1")
    assert r.blocked and env.calls == []
    assert not env.scope.check_target("172.30.0.1").in_scope


def test_cidr_too_big_blocked(env):
    assert env.mk(NmapScan).run(target="172.30.0.0/16").blocked
    assert env.scope.check_target("172.30.0.0/24").excluded  # contains excluded .1
    assert env.scope.check_target("172.30.0.8/30").in_scope


def test_ranges(env):
    assert env.scope.check_target("172.30.0.2-20").in_scope
    assert not env.scope.check_target("172.30.0.1-20").in_scope
    assert not env.scope.check_target("172.30.0.200-300").in_scope


def test_hostnames(env):
    assert env.mk(NmapScan).run(target="evil.example.com").blocked
    assert env.scope.check_target("inlab.example").in_scope
    assert env.scope.check_target("juice.lab.local").in_scope
    assert not env.scope.check_target("nonexistent.invalid").in_scope


def test_url_host_extraction(env):
    assert extract_host("http://172.30.0.11:8080/a/b?x=1") == "172.30.0.11"
    assert extract_host("172.30.0.11:80/x") == "172.30.0.11"
    assert env.scope.check_target("http://172.30.0.11:3000/rest").in_scope
    assert not env.scope.check_target("http://8.8.8.8/").in_scope


def test_active_scanning_disabled(env):
    env.scope.active_scanning = False
    r = env.mk(NmapScan).run(target="172.30.0.11")
    assert r.blocked and env.confirmer.prompts == []


# ---- shells
def test_kali_shell_out_of_scope_blocked(env):
    r = env.mk(KaliShell).run(command="curl http://8.8.8.8/")
    assert r.blocked and env.calls == []
    r = env.mk(KaliShell).run(command="ping -c1 172.30.0.11")
    assert r.ok and env.calls[0][:3] == ["docker", "exec", "sentinel-kali"]


def test_kali_exploit_needs_confirmation(env):
    r = env.mk(KaliShell).run(command="sqlmap -u http://172.30.0.11/x")
    assert r.blocked and "EXPLOIT" in env.confirmer.prompts[0]


def test_host_shell_rules(env):
    t = env.mk(HostShell)
    assert not t.run(command="nmap 1.2.3.4").ok
    for bad in ["ls | wc", "ls; id", "ls && id", "echo $(id)", "ls `id`", "ls > /tmp/x"]:
        assert not t.run(command=bad).ok, bad
    assert t.run(command="ls -la").ok
    assert not t.run(command="/bin/ls").ok


def test_rm_rf_requires_confirmation(env):
    r = env.mk(KaliShell).run(command="rm -rf /tmp/foo")
    assert r.blocked and "DESTRUCTIVE" in env.confirmer.prompts[0] and "rm -rf" in env.confirmer.prompts[0]
    assert env.calls == []
    env.confirmer.answer = True
    assert env.mk(KaliShell).run(command="rm -rf /tmp/foo").ok


def test_destructive_patterns():
    for c in ["dd if=/dev/zero of=/dev/sda", "mkfs.ext4 /dev/sdb", "apt remove foo", "echo x > /etc/passwd",
              "chmod -R 777 /", ":(){ :|:& };:", "shred -u f", "pacman -Rns x"]:
        assert base.is_destructive(c), c
    assert not base.is_destructive("ls -la /tmp")


# ---- files
def _files_env(env):
    root = env.tmp / "proj"
    (root / "data" / "notes").mkdir(parents=True)
    (root / "reports").mkdir()
    env.cfg["tools"]["files"] = {"read_dirs": [str(root / "data")], "write_dirs": [str(root / "data/notes")],
                                 "max_read_bytes": 10}
    (root / "data" / "a.txt").write_text("hello world, long text")
    (env.tmp / "secret.txt").write_text("secret")
    return root


def test_files(env):
    root = _files_env(env)
    assert env.mk(ReadFile).run(path=str(root / "data/a.txt")).data["truncated"]
    assert not env.mk(ReadFile).run(path=str(root / "data/../../secret.txt")).ok
    assert not env.mk(ReadFile).run(path="/etc/passwd").ok
    os.symlink(env.tmp / "secret.txt", root / "data" / "link.txt")
    assert not env.mk(ReadFile).run(path=str(root / "data/link.txt")).ok
    os.symlink(env.tmp, root / "data" / "notes" / "esc")
    assert not env.mk(WriteFile).run(path=str(root / "data/notes/esc/x.txt"), content="x").ok
    assert not (env.tmp / "x.txt").exists()
    assert env.mk(WriteFile).run(path=str(root / "data/notes/n.txt"), content="hi").ok
    assert not env.mk(WriteFile).run(path=str(root / "data/a2.txt"), content="hi").ok
    assert env.mk(ListDir).run(path=str(root / "data")).ok


def _proj_env(env):
    root = env.tmp / "proj"
    for d in ("data/notes", "reports", "tools", ".git", "models"):
        (root / d).mkdir(parents=True)
    (root / "tools" / "x.py").write_text("A = 1\nB = 2\n")
    (root / ".env").write_text("SECRET=1")
    env.cfg["tools"]["files"] = {
        "read_dirs": [str(root)],
        "write_dirs": [str(root / "data/notes"), str(root / "reports")],
        "confirm_write_dirs": [str(root)],
        "deny": [str(root / ".git"), str(root / "models")],
    }
    return root


def test_project_writes_need_confirm(env):
    from tools.files import EditFile
    root = _proj_env(env)
    # free folder: no question
    assert env.mk(WriteFile).run(path=str(root / "data/notes/n.md"), content="hi").ok and not env.confirmer.prompts
    # elsewhere in the project: asks, and a "no" blocks it
    r = env.mk(WriteFile).run(path=str(root / "tools/new_tool.py"), content="print(1)\n")
    assert r.blocked and not (root / "tools/new_tool.py").exists()
    assert "create a file" in env.confirmer.prompts[-1] and "print(1)" in env.confirmer.prompts[-1]
    env.confirmer.answer = True
    assert env.mk(WriteFile).run(path=str(root / "tools/new_tool.py"), content="print(1)\n").ok
    assert (root / "tools/new_tool.py").read_text() == "print(1)\n"
    # edit_file: exact single match, confirmed
    assert env.mk(EditFile).run(path=str(root / "tools/x.py"), old_text="B = 2", new_text="B = 3").ok
    assert (root / "tools/x.py").read_text() == "A = 1\nB = 3\n"
    assert "Replace" in env.confirmer.prompts[-1]
    assert "matches 0 times" in env.mk(EditFile).run(path=str(root / "tools/x.py"), old_text="zzz", new_text="y").output
    # protected paths and paths outside the project never work, even with "yes"
    for bad in (root / ".git/config", root / ".env", root / "models/m.bin", env.tmp / "outside.txt", Path("/etc/x")):
        r = env.mk(WriteFile).run(path=str(bad), content="x")
        assert not r.ok and (not bad.exists() or bad.read_text() != "x"), bad
    assert (root / ".env").read_text() == "SECRET=1"
    assert not env.mk(ReadFile).run(path=str(root / ".env")).ok
    assert env.mk(ReadFile).run(path=str(root / "tools/x.py")).ok
    assert any(ln["tool"] == "edit_file" and ln["confirmed"] is True for ln in env.audit_lines())


# ---- nmap
def test_nmap_parse():
    xml = (Path(__file__).parent / "nmap_fixture.xml").read_text()
    d = parse_nmap_xml(xml)
    h = d["hosts"][0]
    assert h["ip"] == "172.30.0.11" and h["hostnames"] == ["juice.lab.local"]
    assert {k: v for k, v in h["ports"][0].items() if k not in ("extrainfo", "scripts")} == {
        "port": 80, "proto": "tcp", "state": "open", "service": "http", "product": "Apache httpd", "version": "2.4.7"}
    s = summarize_nmap(d)
    assert s == "172.30.0.11: 2 open ports, 80 http Apache httpd 2.4, 3306 mysql MySQL."


def test_nmap_tool_end_to_end(env):
    env.stdout = (Path(__file__).parent / "nmap_fixture.xml").read_text()
    r = env.mk(NmapScan).run(target="172.30.0.11", profile="service", ports="80,3306")
    assert r.ok and "2 open ports" in r.summary and r.data["hosts"][0]["ports"]
    assert "-oX -" in env.calls[0][-1] and "-p 80,3306" in env.calls[0][-1]
    assert not env.mk(NmapScan).run(target="172.30.0.11; id").ok


# ---- audit
def test_audit_allowed_and_blocked(env):
    env.mk(NmapScan).run(target="172.30.0.11")
    env.mk(NmapScan).run(target="8.8.8.8")
    lines = env.audit_lines()
    assert len(lines) == 2
    assert lines[0]["tool"] == "nmap_scan" and lines[0]["scope_decision"] == "in_scope"
    assert lines[1]["scope_decision"].startswith("blocked") and lines[1]["confirmed"] is False
    for k in ("timestamp", "args", "risk", "command", "exit_code", "duration_s", "output", "output_sha256"):
        assert k in lines[0]


from tools import audit as audit_mod  # noqa: E402


def test_audit_truncation_and_threads(env):
    def w():
        for _ in range(20):
            env.audit.log(tool="t", args={}, risk="read", scope="x", confirmed=None, command="c",
                          exit_code=0, duration_s=0, output="x" * (audit_mod.MAX_OUT + 1000))
    ts = [threading.Thread(target=w) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    L = env.audit_lines()
    assert len(L) == 80 and len(L[0]["output"]) == audit_mod.MAX_OUT


# ---- abort
def test_abort_kills_process():
    res = {}
    t = threading.Thread(target=lambda: res.update(r=base.run_process(["sleep", "60"], 120)))
    t0 = time.time()
    t.start()
    time.sleep(0.5)
    assert base.abort() == 1
    t.join(10)
    assert not t.is_alive() and time.time() - t0 < 10
    assert res["r"].aborted


def test_registry(env):
    names = {t.name for t in build_tools(env.cfg, env.confirmer, env.scope, env.audit)}
    assert {"kali_shell", "host_shell", "nmap_scan", "read_file", "write_file", "list_dir", "ffuf", "nikto",
            "whatweb", "searchsploit"} <= names


# ---- nmap excluded handling / in-container kill
def test_nmap_cidr_with_excluded_skips(env):
    env.stdout = (Path(__file__).parent / "nmap_fixture.xml").read_text()
    r = env.mk(NmapScan).run(target="172.30.0.0/24")
    assert r.ok and not r.blocked and env.confirmer.prompts == []
    assert "--exclude 172.30.0.1" in env.calls[0][-1]
    assert r.summary.startswith("Scanned 172.30.0.0/24, skipped excluded 172.30.0.1.")
    assert "excluded_skipped:172.30.0.1" in env.audit_lines()[-1]["scope_decision"]
    assert env.mk(NmapScan).run(target="172.30.0.1-20").ok


def test_nmap_excluded_single_and_big_cidr_still_blocked(env):
    assert env.mk(NmapScan).run(target="172.30.0.1").blocked
    r = env.mk(NmapScan).run(target="172.30.0.0/16")
    assert r.blocked and "out of scope" in r.summary
    assert env.calls == []


def test_other_tools_keep_hard_block(env):
    from tools.web import Ffuf
    assert env.mk(Ffuf).run(target="http://172.30.0.1").blocked
    assert env.mk(KaliShell).run(command="nmap 172.30.0.0/24").blocked


def test_abort_kills_in_container(monkeypatch):
    cfg = {"tools": {"kali": {"container": "kc"}}}
    from tools.kali_box import kali_argv
    argv = kali_argv(cfg, "sleep 100")
    assert argv[3] == "setsid" and argv.pidfile in argv[7] and argv[-1] == "sleep 100"
    issued = []
    monkeypatch.setattr(base.subprocess, "run", lambda a, **k: issued.append(a))

    class FakeP:
        pid = 999999

    base._jobs[FakeP.pid] = argv
    base._active.add(FakeP)
    monkeypatch.setattr(base, "_killpg", lambda p: None)
    try:
        assert base.abort() == 1
    finally:
        base._active.discard(FakeP)
        base._jobs.pop(FakeP.pid, None)
        base._aborted.discard(FakeP.pid)
    assert issued and issued[0][:3] == ["docker", "exec", "kc"]
    script = issued[0][-1]
    assert argv.pidfile in script and "kill -TERM" in script and "kill -KILL" in script


def test_nmap_target_normalization(env):
    t = env.mk(NmapScan)
    t.run(target="172.30.0.11:80", profile="quick")
    c = env.calls[-1][-1]
    assert "172.30.0.11:80" not in c and "-p 80" in c and c.rstrip().endswith("172.30.0.11")
    t.run(target="http://juice.lab.local:8080/x")
    c = env.calls[-1][-1]
    assert c.rstrip().endswith("juice.lab.local") and "-p 8080" in c and "http" not in c
    t.run(target="172.30.0.11:80", ports="22")
    assert "-p 22,80" in env.calls[-1][-1]
    t.run(target="172.30.0.0/28")
    assert env.calls[-1][-1].rstrip().endswith("172.30.0.0/28")
    assert t.run(target="8.8.8.8:53").blocked


def test_web_targets_keep_url_form(env):
    from tools.web import Nikto
    env.mk(Nikto).run(target="172.30.0.11:80")
    assert "http://172.30.0.11:80" in env.calls[-1][-1]


# ---- compact output, real-container fixtures, failure semantics
_MARKUP = re.compile(r"<\?xml|<nmaprun|<host|\{\s*\"|\"\s*:\s*[\[\{\"]|^\s*[\[\{]", re.M)


def _run(env, cls, fixture, **kw):
    env.stdout = (FX / fixture).read_text()
    return env.mk(cls).run(**kw)


def test_real_fixtures_compact_output(env):
    cases = [(NmapScan, "nmap.xml", dict(target="172.30.0.11"), "80/tcp open http Apache httpd 2.4.69 (Debian)"),
             (Whatweb, "whatweb.json", dict(target="172.30.0.11"), "PHP 8.5.12"),
             (Ffuf, "ffuf.jsonl", dict(target="http://172.30.0.11"), "403 /.htaccess"),
             (Nikto, "nikto.json", dict(target="http://172.30.0.11"), "/login.php: Admin login page"),
             (SearchExploit, "searchsploit.json", dict(query="vsftpd 2.3.4"), "EDB-17491")]
    for cls, fx, kw, expect in cases:
        r = _run(env, cls, fx, **kw)
        assert r.ok, (cls, r.summary)
        assert expect in r.output
        assert not _MARKUP.search(r.output), (cls, r.output[:200])
        assert len(r.output) <= 3100
        assert r.data["raw"] == (FX / fx).read_text() + ""  # raw kept in data
    # audit keeps the full raw output hash
    last = env.audit_lines()[-1]
    assert len(last["output_sha256"]) == 64


def test_nmap_output_lines(env):
    r = _run(env, NmapScan, "nmap.xml", target="172.30.0.11")
    assert r.output.splitlines()[0].startswith("host 172.30.0.11")
    assert r.data["hosts"][0]["ports"][0]["port"] == 80


def test_ffuf_paths_from_url_not_base64(env):
    r = _run(env, Ffuf, "ffuf.jsonl", target="http://172.30.0.11")
    paths = {x["path"] for x in r.data["results"]}
    assert "/config" in paths and "/.htpasswd" in paths


def test_failures_are_not_no_results(env):
    for cls, kw in [(Ffuf, dict(target="http://172.30.0.11")), (Nikto, dict(target="http://172.30.0.11")),
                    (Whatweb, dict(target="172.30.0.11")), (SearchExploit, dict(query="x")),
                    (NmapScan, dict(target="172.30.0.11"))]:
        env.stdout, env.rc, env.stderr = "", 1, "boom: bad thing"
        r = env.mk(cls).run(**kw)
        assert not r.ok and "boom" in r.output and "no " not in r.summary.lower().split("failed")[0]
        # exit 0 but empty / unparsable output must not be reported as "no results" either
        env.stdout, env.rc, env.stderr = "", 0, ""
        r = env.mk(cls).run(**kw)
        if cls is Ffuf:
            assert r.ok  # ffuf -json legitimately prints nothing when nothing matches
        else:
            assert not r.ok, cls
    env.stdout, env.rc = '{"results": []}', 0
    assert not env.mk(Ffuf).run(target="http://172.30.0.11").ok  # garbage on stdout, not NDJSON


def test_write_makes_missing_folders(env):
    root = _proj_env(env)
    # list_dir on a missing folder says that write_file can make it
    r = env.mk(ListDir).run(path=str(root / "data/plugins"))
    assert not r.ok and "write_file creates missing folders" in r.output
    # a confirmed write into a new nested folder lands at that exact path
    env.confirmer.answer = True
    target = root / "data/plugins/sub/tools.py"
    assert env.mk(WriteFile).run(path=str(target), content="X = 1\n").ok
    assert target.read_text() == "X = 1\n"
    assert "Missing parent folders are created" in str(WriteFile.schema)
