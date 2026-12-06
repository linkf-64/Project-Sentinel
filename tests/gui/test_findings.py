"""Qt-free parts of the cleaner UI: findings from tool output, activity-log lookup, scope, robot poses."""
import json

from gui.findings import (
    load_scope,
    parse_findings,
    read_audit_record,
    scope_kind,
    targets_from_args,
)
from gui.logo import STATES, logo_svg, robot_pose

NMAP = """Starting Nmap 7.95
Nmap scan report for juice.lab.local (172.30.0.11)
PORT     STATE SERVICE VERSION
22/tcp   open  ssh     OpenSSH 9.6p1
80/tcp   open  http    nginx 1.27
3000/tcp open  http    Node.js Express framework
Nmap done: 1 IP address (1 host up)
"""

NIKTO = """- Nikto v2.5.0
+ Target IP:          172.30.0.11
+ Target Hostname:    juice.lab.local
+ Target Port:        3000
+ Start Time:         2026-11-30 10:00:00
+ Server: No banner retrieved
+ /: Retrieved x-powered-by header: Express.
+ /ftp/: Directory indexing found.
+ 8102 requests: 0 error(s) and 2 item(s) reported on remote host
+ End Time:           2026-11-30 10:00:11
+ 1 host(s) tested
"""


def test_targets_from_args():
    assert targets_from_args({"target": "juice.lab.local"}) == ["juice.lab.local"]
    assert targets_from_args({"url": "http://dvwa.lab.local:8080/login.php"}) == ["dvwa.lab.local"]
    assert targets_from_args({"host": "172.30.0.11:3000"}) == ["172.30.0.11"]
    assert targets_from_args({"target": "172.30.0.0/24"}) == ["172.30.0.0/24"]
    assert targets_from_args({"command": "ls"}) == [] and targets_from_args("x") == []


def test_nmap_findings_and_chips():
    f = parse_findings("nmap_scan", NMAP, {"target": "juice.lab.local"})
    assert f[0]["text"].startswith("3 open ports on juice.lab.local: 22 ssh, 80 http, 3000 http")
    assert [x["chip"] for x in f if x.get("chip_only")] == ["22/tcp ssh", "80/tcp http", "3000/tcp http"]


def test_nikto_findings_skip_banner_lines():
    f = parse_findings("nikto", NIKTO, {"host": "juice.lab.local"})
    texts = [x["text"] for x in f]
    assert texts == ["/: Retrieved x-powered-by header: Express", "/ftp/: Directory indexing found"]
    assert [x["sev"] for x in f] == ["Low", "Medium"]


def test_unknown_tool_and_garbage_never_raise():
    assert parse_findings("host_shell", "anything", {}) == []
    assert parse_findings("nmap_scan", None, None) == []


def test_scope_kind():
    assert scope_kind("in_scope") == "in"
    assert scope_kind("blocked:out_of_scope") == "out" and scope_kind("out_of_scope") == "out"
    assert scope_kind("blocked:excluded:172.30.0.1") == "excluded"
    assert scope_kind("in_scope;excluded_skipped:172.30.0.1") == "in"
    assert scope_kind("no_target") == "none" and scope_kind(None) == "none"


def test_read_audit_record_prefers_matching_args(tmp_path):
    p = tmp_path / "audit.jsonl"
    recs = [{"tool": "nmap_scan", "args": {"target": "a"}, "output": "A"},
            {"tool": "nikto", "args": {"host": "b"}, "output": "B"},
            {"tool": "nmap_scan", "args": {"target": "c"}, "output": "C"}]
    p.write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
    assert read_audit_record(p, "nmap_scan", {"target": "a"})["output"] == "A"
    assert read_audit_record(p, "nmap_scan", {"target": "zzz"})["output"] == "C"  # newest for the tool
    assert read_audit_record(p, "ffuf") is None
    assert read_audit_record(tmp_path / "missing.jsonl", "nikto") is None


def test_load_scope():
    sc = load_scope('engagement: "home-lab"\nauthorized_targets:\n  cidrs: ["172.30.0.0/24"]\n'
                    '  domains: ["juice.lab.local"]\nexcluded: ["172.30.0.1"]\n')
    assert sc == {"engagement": "home-lab", "cidrs": ["172.30.0.0/24"], "domains": ["juice.lab.local"],
                  "excluded": ["172.30.0.1"]}
    assert load_scope(":::") == {"engagement": "", "cidrs": [], "domains": [], "excluded": []}


def test_robot_poses_are_valid_svg_and_move():
    import xml.dom.minidom as minidom
    for st in STATES:
        for t in (0.0, 0.1, 0.33, 4.29):
            minidom.parseString(logo_svg("#3b82f6", 64, pose=robot_pose(st, t)))
    assert robot_pose("idle", 0.0)["eye_sy"] == 1.0 and robot_pose("idle", 4.275)["eye_sy"] < 0.2  # blink
    assert robot_pose("thinking", 0.0)["eye_dx"] != robot_pose("thinking", 0.7)["eye_dx"]     # eyes scan
    assert robot_pose("tool", 0.0)["tip"] != robot_pose("tool", 0.35)["tip"]                  # antenna blinks
    assert robot_pose("speaking", 0.0)["bars"] != robot_pose("speaking", 0.2)["bars"]         # grille moves


# ---- gui/state.py: pins, chat info, tool switches (Qt-free)
def test_gui_state_round_trip(tmp_path):
    from gui.state import GuiState
    p = tmp_path / "gui_state.json"
    st = GuiState(p)
    assert st.toggle_pin("a") is True and st.toggle_pin("b") is True and st.data["pinned"] == ["b", "a"]
    st.note_chat("a", "kali", "sentinel-ft-heretic")
    st.set_tool("host_shell", False)
    again = GuiState(p)
    assert again.is_pinned("a") and again.chat_info("a") == {"mode": "kali", "model": "sentinel-ft-heretic"}
    assert again.tools_off == {"host_shell"}
    again.set_tool("host_shell", True)
    again.forget(["a"])
    assert GuiState(p).tools_off == set() and not GuiState(p).is_pinned("a") and GuiState(p).chat_info("a") == {}


def test_gui_state_in_memory_and_broken_file(tmp_path):
    from gui.state import GuiState
    mem = GuiState(None)
    mem.toggle_pin("x")
    assert mem.is_pinned("x")
    bad = tmp_path / "gui_state.json"
    bad.write_text("{not json", encoding="utf-8")
    assert GuiState(bad).data == {"pinned": [], "chats": {}, "tools_off": []}


def test_gui_state_for_in_memory_history_writes_nothing():
    from gui.state import GuiState
    from memory.history import History

    assert History(":memory:").path is None
    assert GuiState.for_history(History(":memory:")).path is None


def test_date_group():
    from datetime import date, datetime, timedelta

    from gui.state import date_group
    today = date(2026, 12, 1)
    ts = lambda d: datetime.combine(today - timedelta(days=d), datetime.min.time()).timestamp() + 3600
    assert [date_group(ts(d), today) for d in (0, 1, 3, 7, 8, 40)] == \
        ["Today", "Yesterday", "Previous 7 days", "Previous 7 days", "Older", "Older"]
    assert date_group(None, today) == "Older"
