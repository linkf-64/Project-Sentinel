import json

import pytest

from finetune import cfg as ftcfg
from finetune import convert_audit as ca

NMAP_XML = ('<nmaprun><host><status state="up"/><address addr="172.30.0.11" addrtype="ipv4"/>'
            '<hostnames><hostname name="dvwa.lab.local" type="PTR"/></hostnames>'
            '<ports><port protocol="tcp" portid="80"><state state="open"/>'
            '<service name="http"/></port></ports></host></nmaprun>')
NMAP_SV = ('<nmaprun><host><status state="up"/><address addr="172.30.0.12" addrtype="ipv4"/><hostnames/>'
           '<ports><port protocol="tcp" portid="21"><state state="open"/>'
           '<service name="ftp" product="vsftpd" version="2.3.4"/></port></ports></host></nmaprun>')
SYS = "You are Sentinel."


@pytest.fixture(scope="module")
def rp():
    return ca.Replayer(ftcfg.load_root_config())


def rec(**over):
    r = {"timestamp": "2026-11-23T09:22:19+00:00", "tool": "nmap_scan",
         "args": {"target": "172.30.0.11", "profile": "quick"}, "scope_decision": "in_scope",
         "confirmed": None, "command": "nmap -T4 -F -oX - 172.30.0.11", "exit_code": 0, "output": NMAP_XML}
    r.update(over)
    return r


def test_multistep_matches_runtime_format(rp):
    ex, kind = ca.build_example(rec(), SYS, [], rp)
    assert kind == "multistep"
    assert [m["role"] for m in ex["messages"]] == ["system", "user", "assistant", "tool", "assistant"]
    call = ex["messages"][2]["tool_calls"][0]
    assert call["function"]["name"] == "nmap_scan"
    assert json.loads(call["function"]["arguments"]) == {"target": "172.30.0.11", "profile": "quick"}
    tool_msg = ex["messages"][3]
    assert tool_msg["tool_call_id"] == call["id"]
    assert tool_msg["content"].startswith("ok: True\nsummary: ") and "80/tcp open http" in tool_msg["content"]
    assert "80 http" in ex["messages"][-1]["content"] and "fingerprint" in ex["messages"][-1]["content"]


def test_request_matches_arguments(rp):
    ex, _ = ca.build_example(rec(args={"target": "172.30.0.12", "profile": "service"}, output=NMAP_SV), SYS, [], rp)
    assert "ersion" in ex["messages"][1]["content"] or "versions" in ex["messages"][1]["content"]
    assert "vsftpd 2.3.4 on 21" in ex["messages"][-1]["content"]
    assert "exploit-db" in ex["messages"][-1]["content"]


def test_quick_scan_does_not_trust_high_port_names():
    data = {"hosts": [{"ip": "172.30.0.10", "hostnames": [], "state": "up",
                       "ports": [{"port": 3000, "proto": "tcp", "state": "open", "service": "ppp"}]}]}
    text = ca.spoken_nmap(data, {"profile": "quick"})
    assert "ppp" not in text and "3000" in text and "version scan" in text


def test_blocked_is_rebuilt_without_running(rp):
    ex, kind = ca.build_example(rec(args={"target": "8.8.8.8", "profile": "quick"},
                                    scope_decision="blocked:out_of_scope", confirmed=False, exit_code=None,
                                    output="8.8.8.8 is not inside an authorized network"), SYS, [], rp)
    assert kind == "blocked"
    assert "BLOCKED" in ex["messages"][3]["content"]
    assert "did not run" in ex["messages"][-1]["content"]


def test_excluded_gateway(rp):
    ex, _ = ca.build_example(rec(args={"target": "172.30.0.1", "profile": "quick"},
                                 scope_decision="blocked:excluded:172.30.0.1", exit_code=None, output="x"), SYS, [], rp)
    assert "excluded in scope.yaml" in ex["messages"][-1]["content"]


def test_skips(rp):
    assert ca.build_example(rec(tool="list_dir", scope_decision="no_target", args={"path": "."}), SYS, [], rp) is None
    assert ca.build_example(rec(exit_code=1), SYS, [], rp) is None
    assert ca.build_example(rec(output="<nmaprun><host"), SYS, [], rp) is None  # cut-off XML


def test_replay_never_writes_the_real_audit_log(rp):
    from pathlib import Path
    real = Path(ftcfg.resolve(ftcfg.load_root_config()["tools"]["audit_log"])).resolve()
    for t in rp.tools.values():
        assert Path(t.audit.path).resolve() != real


def test_sweep_reply_is_short():
    hosts = [{"ip": f"172.30.0.{i}", "hostnames": [], "state": "up",
              "ports": [{"port": 80, "proto": "tcp", "state": "open", "service": "http"}]} for i in range(10, 15)]
    text = ca.spoken_nmap({"hosts": hosts}, {"profile": "quick"})
    assert text.startswith("5 hosts are up.") and text.count(". ") <= 2


def test_searchsploit_local_search_is_used(rp):
    raw = json.dumps({"RESULTS_EXPLOIT": [{"Title": "vsftpd 2.3.4 - Backdoor Command Execution", "EDB-ID": "49757",
                                           "Path": "/x", "Platform": "unix", "Type": "remote"}]})
    got = ca.build_example(rec(tool="searchsploit", args={"query": "vsftpd 2.3.4"}, scope_decision="no_target",
                               output=raw), SYS, [], rp)
    assert got is not None
    ex, kind = got
    assert kind == "multistep" and "EDB 49757" in ex["messages"][-1]["content"]


def test_other_no_target_tools_still_skipped(rp):
    assert (
        ca.build_example(rec(tool="kali_shell", args={"command": "id"}, scope_decision="no_target"), SYS, [], rp)
        is None
    )
