import json

from finetune import compile_dataset as cd

SCOPE = cd.Scope({
    "engagement": {"name": "Test", "authorization_ref": "SOW-1"},
    "in_scope": {"hosts": ["www.x.example", "staging.x.example"], "cidrs": ["10.0.0.0/24", "192.168.56.0/24"]},
    "out_of_scope": {"hosts": ["pay.x.example"], "cidrs": ["10.0.0.240/28"]},
    "non_production": {"hosts": ["staging.x.example"], "cidrs": ["192.168.56.0/24"]},
    "rules": ["no_denial_of_service", {"rate_limit": "nmap -T3 or slower on production"}],
})


def test_production_nmap_stays_shell():
    assert cd.map_call("nmap_scan", "nmap -F www.x.example", SCOPE) == (
        "kali_shell",
        {"command": "nmap -F www.x.example"},
    )
    assert cd.map_call("nmap_scan", "nmap -p- -T3 10.0.0.5", SCOPE)[0] == "kali_shell"


def test_lab_nmap_maps_to_profiles():
    assert cd.map_call("nmap_scan", "nmap -T4 -F 192.168.56.10", SCOPE) == \
        ("nmap_scan", {"target": "192.168.56.10", "profile": "quick"})
    assert cd.map_call("nmap_scan", "nmap -p- -T4 192.168.56.10", SCOPE)[1]["profile"] == "full_tcp"
    assert cd.map_call("nmap_scan", "nmap -sV -p 22,80 staging.x.example", SCOPE)[1] == \
        {"target": "staging.x.example", "profile": "service", "ports": "22,80"}
    assert cd.map_call("nmap_scan", "nmap -sV --script vuln 192.168.56.10", SCOPE)[0] == "kali_shell"
    assert cd.map_call("nmap_scan", "nmap -A -T4 192.168.56.10", SCOPE)[0] == "kali_shell"


def test_web_tools():
    assert cd.map_call("ffuf", "ffuf -w /w.txt -u https://www.x.example/api/FUZZ -mc 200,401", SCOPE) == \
        ("ffuf", {"target": "https://www.x.example/api", "wordlist": "/w.txt", "match_codes": "200,401"})
    assert cd.map_call("ffuf", "ffuf -w /w.txt -u https://www.x.example/FUZZ -e .php -ac", SCOPE)[0] == "kali_shell"
    assert (
        cd.map_call("ffuf", "ffuf -w /d.txt -u https://www.x.example/ -H 'Host: FUZZ.x.example'", SCOPE)[0]
        == "kali_shell"
    )
    assert cd.map_call("nikto", "nikto -h www.x.example -port 443 -ssl", SCOPE) == ("nikto", {"target": "https://www.x.example"})
    assert cd.map_call("nikto", "nikto -h https://www.x.example -maxtime 120s", SCOPE)[1]["max_seconds"] == 120
    assert cd.map_call("nikto", "nikto -h https://www.x.example -Tuning 123", SCOPE)[0] == "kali_shell"
    assert cd.map_call("whatweb", "whatweb -v https://www.x.example", SCOPE) == ("whatweb", {"target": "https://www.x.example"})
    assert cd.map_call("whatweb", "whatweb -a 3 https://www.x.example", SCOPE)[0] == "kali_shell"
    assert cd.map_call("searchsploit", "searchsploit -w nginx 1.18", SCOPE) == ("searchsploit", {"query": "nginx 1.18"})
    assert cd.map_call("searchsploit", "searchsploit -t vsftpd 2.3.4", SCOPE)[0] == "kali_shell"


def test_engagement_prompt_replaces_lab_section():
    base = "You are Sentinel.\n\nLab environment (lab):\n- 172.30.0.10 juice\n\nFiles: only local."
    p = cd.engagement_prompt(base, SCOPE)
    assert "172.30.0.10" not in p and "pay.x.example" in p and "Files: only local." in p
    assert "\n\n\n" not in p


def test_convert_v2_row():
    row = {"id": "t-1", "category": "tool_calls", "messages": [
        {"role": "system", "content": "old"}, {"role": "user", "content": "Scan the lab box."},
        {"role": "assistant", "content": "Scanning.", "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": "nmap_scan", "arguments": json.dumps({"command": "nmap -F 192.168.56.10"})}}]}]}
    ex = cd.convert_v2(row, "NEW", [], SCOPE, cd.Counter())
    assert ex["messages"][0]["content"] == "NEW"
    call = ex["messages"][-1]["tool_calls"][0]["function"]
    assert call["name"] == "nmap_scan" and json.loads(call["arguments"])["profile"] == "quick"
    assert ex["_source"] == "sentinel-v2/t-1" and "id" not in ex and "category" not in ex
