"""Shell-command analysis for the safety layer (no I/O, no network).

- split a command line into simple commands (pipelines, lists, subshells, `bash -c`, eval, wrappers)
- find network programs and the targets they may hit, including IP notations that the
  resolver reads differently from nmap/curl (hex, decimal, octal, short dotted forms, IPv6)
- find destructive commands that plain regexes miss
Over-reporting is acceptable (it only costs a confirmation); missing a target is not.
"""
from __future__ import annotations

import ipaddress
import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass, field

NET_PROGS = {
    "nmap", "masscan", "rustscan", "curl", "wget", "nc", "ncat", "netcat", "socat", "ssh", "scp", "sftp", "ftp",
    "telnet", "ping", "ping6", "traceroute", "dig", "nslookup", "host", "whois", "hydra", "medusa", "nikto",
    "ffuf", "gobuster", "feroxbuster", "dirb", "wfuzz", "sqlmap", "whatweb", "wpscan", "msfconsole",
    "enum4linux", "enum4linux-ng", "smbclient", "smbmap", "rpcclient", "crackmapexec", "netexec", "nxc",
    "evil-winrm", "xfreerdp", "ldapsearch", "snmpwalk", "onesixtyone", "dnsrecon", "dnsenum", "fierce",
    "sslscan", "sslyze", "testssl.sh", "wafw00f",
    # added after the stress tests: file/db/remote-desktop/AD tools that connect somewhere
    "rsync", "sshfs", "vncviewer", "ettercap", "remmina", "rdesktop", "mysql", "mariadb", "psql", "redis-cli",
    "mongosh", "mongo", "smbget", "ldapdomaindump", "kerbrute", "bloodhound-python", "responder", "showmount",
}
_GIT_NET = {"clone", "fetch", "pull", "push", "ls-remote"}
_NET_FSTYPES = {"cifs", "smbfs", "smb3", "nfs", "nfs4", "sshfs", "fuse.sshfs", "davfs", "ceph", "glusterfs"}
IMPACKET = {n.lower() for n in (
    "GetUserSPNs GetNPUsers secretsdump psexec smbexec wmiexec atexec dcomexec smbclient mssqlclient lookupsid "
    "rpcdump samrdump ticketer getTGT getST GetADUsers ntlmrelayx reg services netview addcomputer raiseChild "
    "findDelegation changepasswd DumpNTLMInfo getPac goldenPac karmaSMB smbserver sniff sniffer split tstool "
    "rdp_check registry-read esentutl exchanger Get-GPPPassword GetLAPSPassword mimikatz mqtt_check ping ping6 "
    "wmipersist wmiquery opdump sambaPipe machine_role_check keylistattack describeTicket ticketConverter "
    "owneredit dacledit rbcd badsuccessor").split()}
# programs whose bare words are local file names: only host:path, user@host, //host and URL forms are hosts
SPEC_ONLY = {"rsync", "scp", "mount", "git", "sshfs"}
# programs that never need an outbound target (listeners, local tools)
LISTEN_ONLY = {"responder"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "ash"}
INTERPRETERS = {"perl", "ruby", "node", "nodejs", "php", "lua", "awk", "gawk"}
# programs that run another command; we look for a network program among their words
LAUNCHERS = {"docker", "podman", "nsenter", "chroot", "su", "runuser", "find", "parallel", "watch", "script",
             "screen", "tmux", "kubectl", "lxc", "firejail", "unshare", "busybox", "at", "flock", "ssh"}

# wrapper -> flags that take a value (everything else starting with - is a plain flag)
WRAPPERS: dict[str, set[str]] = {
    "sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U", "-r", "-t"}, "doas": {"-u", "-C"},
    "env": {"-u", "-C", "-S"}, "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "proxychains": {"-f"}, "proxychains4": {"-f"}, "nohup": set(), "nice": {"-n"}, "ionice": {"-c", "-n", "-p"},
    "stdbuf": {"-i", "-o", "-e"}, "time": {"-f", "-o"}, "command": set(), "exec": {"-a"}, "setsid": set(),
    "unbuffer": set(), "torsocks": set(), "taskset": {"-c"}, "strace": {"-e", "-o", "-p", "-s"},
    "xargs": {"-n", "-I", "-P", "-d", "-L", "-s", "-E", "-a", "-i"}, "busybox": set(),
}
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# shell reserved words: they sit in command position but the command follows them
RESERVED = {"for", "while", "until", "do", "done", "if", "then", "else", "elif", "fi", "case", "esac", "{", "}", "!",
            "coproc", "time", "select", "function", "in"}
_DECLARE = {"export", "declare", "typeset", "local", "readonly"}
_SEPCHARS = set("();<>|&")


def base(word: str) -> str:
    return word.rsplit("/", 1)[-1].lower()


def is_net_prog(word: str) -> bool:
    b = base(word)
    return b in NET_PROGS or b.startswith("impacket-") or _impacket_script(word)


def _impacket_script(word: str) -> bool:
    b = base(word)
    return b.endswith(".py") and (b[:-3] in IMPACKET or "impacket" in word.lower())


def is_net_call(prog: str, args: list[str]) -> bool:
    """Network program, including programs that only sometimes touch the network (mount, git)."""
    b = base(prog)
    if is_net_prog(prog):
        return True
    if b == "git":
        return any(a in _GIT_NET for a in args)
    if b == "mount":
        for k, a in enumerate(args):
            if a.startswith("//") or re.match(r"^[^/\s=]+:/", a):
                return True
            if a == "-t" and k + 1 < len(args) and args[k + 1].split(",")[0] in _NET_FSTYPES:
                return True
            if a.startswith("-t") and a[2:].split(",")[0] in _NET_FSTYPES:
                return True
            if a.startswith("--types=") and a[8:].split(",")[0] in _NET_FSTYPES:
                return True
    return False


def split_commands(cmd: str) -> list[list[str]]:
    """Split a command line into simple commands (lists of words). Never raises."""
    # a backtick is a command substitution: treat it like `$(` so a command that starts with one is seen as dynamic
    s = cmd.replace("\n", " ; ").replace("\r", " ; ").replace("`", " $( ")
    try:
        lex = shlex.shlex(s, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        toks = list(lex)
    except ValueError:  # unbalanced quotes: crude fallback
        spaced = re.sub(r"[;&|()<>]", lambda m: f" {m.group()} ", s).replace('"', " ").replace("'", " ")
        toks = spaced.split()
    segs: list[list[str]] = [[]]
    for t in toks:
        if t and all(c in _SEPCHARS for c in t):
            segs.append([])
        else:
            segs[-1].append(t)
    return [s for s in segs if s]


def unwrap(words: list[str]) -> int:
    """Index of the real program in a simple command, skipping assignments and wrappers (sudo, env...)."""
    i, n = 0, len(words)
    while i < n:
        if _ASSIGN.match(words[i]) or words[i] in RESERVED:
            i += 1
            continue
        w = base(words[i])
        if w not in WRAPPERS or words[i].startswith("$"):
            break
        vals = WRAPPERS[w]
        i += 1
        while i < n and words[i].startswith("-"):
            if words[i] == "--":
                i += 1
                break
            i += 2 if words[i] in vals else 1
        if w == "timeout" and i < n and re.match(r"^\d+(\.\d+)?[smhd]?$", words[i]):
            i += 1
    return i


def _dash_c(args: list[str]) -> str | None:
    """The command string of `sh -c STRING` (flags may be bundled, e.g. -lc)."""
    for k, a in enumerate(args):
        if a.startswith("-") and not a.startswith("--") and "c" in a[1:]:
            return args[k + 1] if k + 1 < len(args) else ""
    return None


# ---------------------------------------------------------------- IP notation
# digits / 0x hex parts separated by dots, optional /len or -range tail
NUMERIC_LIKE = re.compile(r"^(?:0x[0-9a-f]+|\d+)(?:\.(?:0x[0-9a-f]+|\d+))*\.?(?:/\d{1,3}|-[0-9a-fx.]+)?$", re.I)
_RANGE = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3})-(\d{1,3}(?:\.\d{1,3}){3}|\d{1,3})$")
_BARE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_PORTLIST = re.compile(r"^[0-9,\-]+$")
FILE_EXT_TLD = {"sh", "pl", "py", "md", "zip", "so"}   # file extensions that are also real TLDs


def ambiguous_ip(host: str) -> bool:
    """True when `host` looks like an IP address but is not a strict a.b.c.d / CIDR / a.b.c.d-e range.
    The resolver and nmap read such forms (octal 172.036.0.5, hex 0xac1e0005, decimal, 8.8.8) differently."""
    h = host.strip()
    if not h or not NUMERIC_LIKE.match(h):
        return False
    m = _RANGE.match(h)
    try:
        if m:
            ipaddress.ip_address(m.group(1))
            end = m.group(2)
            ipaddress.ip_address(end if "." in end else ".".join(m.group(1).split(".")[:3] + [end]))
            return False
        ipaddress.ip_network(h, strict=False)
        return False
    except ValueError:
        return True


_IGNORE_WORDS = {
    "smb", "ssh", "ftp", "http", "https", "rdp", "winrm", "ldap", "ldaps", "mssql", "mysql", "vnc", "wmi", "nfs",
    "telnet", "dir", "dns", "vhost", "fuzz", "s3", "tftp", "gcs", "help", "version", "all", "any", "a", "aaaa",
    "mx", "txt", "ns", "soa", "cname", "ptr", "srv", "axfr", "get", "post", "put", "delete", "head", "options",
    "patch", "start", "stop", "true", "false", "yes", "no", "on", "off", "tcp", "udp", "icmp", "ls", "id",
    "whoami", "pwd", "uname", "cat", "echo", "exit", "shares", "users", "groups", "sam", "lsa", "exec", "info",
    "sql", "kerberos", "spray", "enum", "localhost",
    "userenum", "passwordspray", "bruteuser", "bruteforce",   # kerbrute sub-commands
}
# flags whose NEXT word is a value (file, number, header...), not a host
_VALUE_FLAGS = {"-p", "-P", "-o", "-oN", "-oX", "-oG", "-oA", "-oS", "-oJ", "-oL", "-w", "-W", "-H", "-X",
                "-U", "-l", "-e", "-m", "-c", "-i", "-D"}   # NOT -A -n -r -b -L -d -x -t: those may hide a host
_LONG_VALUE_FLAGS = {"--script", "--script-args", "--top-ports", "--max-rate", "--min-rate", "--data", "--data-raw",
                     "--header", "--user-agent", "--output", "--wordlist", "--proxy", "--cookie", "--delay",
                     "--threads", "--timeout", "--rate", "--level", "--risk", "--dbms", "--method", "--request",
                     "--user", "--password", "--max-time", "--connect-timeout", "--ports"}
# extra value-taking flags per program (their value is a user name, format, module...: never a host)
_CME = {"-u", "-p", "-d", "-H", "-M", "-o", "-x", "-X", "-t", "--port", "--smb-port", "--threads", "--timeout"}
PROG_VALUE_FLAGS: dict[str, set[str]] = {
    "crackmapexec": _CME,
    "evil-winrm": {"-u", "-p", "-H", "-s", "-e", "-P", "-c"},
    "medusa": {"-u", "-U", "-P", "-M", "-n", "-t", "-m", "-O", "-e"},
    "hydra": {"-l", "-L", "-p", "-P", "-s", "-t", "-m", "-e"},
    "wpscan": {
        "--enumerate",
        "-e",
        "--passwords",
        "--usernames",
        "--api-token",
        "--wordlist",
        "--plugins-detection",
        "--detection-mode",
        "--format",
        "-f",
        "--max-threads",
        "-t",
        "--throttle",
    },
    "ffuf": {
        "-of",
        "-o",
        "-w",
        "-mc",
        "-fc",
        "-ms",
        "-fs",
        "-ml",
        "-fl",
        "-mw",
        "-fw",
        "-mr",
        "-fr",
        "-t",
        "-p",
        "-rate",
        "-e",
        "-X",
        "-d",
        "-b",
        "-H",
        "-timeout",
        "-maxtime",
        "-recursion-depth",
    },
    "mysql": {"-u", "-P", "-D", "-e", "-S"},
    "mariadb": {"-u", "-P", "-D", "-e", "-S"},
    "psql": {"-U", "-d", "-p", "-c", "-f"},
    "redis-cli": {"-p", "-a", "-n", "-c"},
    "mongosh": {"-u", "-p", "--port", "--authenticationDatabase", "--eval"},
    "mongo": {"-u", "-p", "--port"},
    "impacket": {
        "-hashes",
        "-aesKey",
        "-dc-ip",
        "-target-ip",
        "-dc-host",
        "-port",
        "-codec",
        "-outputfile",
        "-select",
        "-request-user",
        "-users-file",
        "-usersfile",
        "-format",
        "-save",
        "-name",
        "-spn",
        "-impersonate",
        "-domain",
        "-computer-name",
        "-computer-pass",
        "-service-name",
        "-session-id",
        "-file",
    },
    "ldapdomaindump": {"-u", "-p", "-o", "-r", "-n"},
    "kerbrute": {"-d", "--dc", "-t", "-o", "-v"},
    "bloodhound-python": {"-d", "-dc", "-ns", "-gc", "-u", "-p", "-c", "-w", "--dns-timeout", "-k"},
    "xfreerdp": {"-u"},
    "smbget": {"-U", "-w", "-o", "-D"},
    "responder": {"-I", "-i", "-e"},
    "msfconsole": {"-x", "-r", "-p", "-m", "-o", "-O", "-l"},
}
PROG_VALUE_FLAGS["netexec"] = PROG_VALUE_FLAGS["nxc"] = PROG_VALUE_FLAGS["crackmapexec"]
PROG_VALUE_FLAGS["bloodhound-python"] -= {"-k"}
# flags whose value is request DATA (header, body, cookie, user name): never a connection target
_CURL_DATA = {"-H", "--header", "-d", "--data", "--data-raw", "--data-binary", "--data-urlencode", "--data-ascii",
              "-b", "--cookie", "-A", "--user-agent", "-e", "--referer", "-F", "--form", "--form-string", "-u",
              "--user", "--json", "--oauth2-bearer", "-w", "--write-out", "-c", "--cookie-jar", "--url-query"}
IGNORE_VALUE: dict[str, set[str]] = {
    "curl": _CURL_DATA,
    "wget": {"--header", "--post-data", "--body-data", "--user-agent", "-U", "--referer", "--user", "--password",
             "--http-user", "--http-password", "--http-passwd", "--load-cookies", "--save-cookies"},
    "ffuf": {"-H", "-d", "-b"},
    "sqlmap": {"--headers", "--data", "--cookie", "--user-agent", "-A", "--referer", "-H", "--header", "--auth-cred"},
    "gobuster": {"-H", "-c", "-a", "-U", "-P", "--headers", "--useragent", "--cookies"},
    "wfuzz": {"-H", "-d", "-b"}, "feroxbuster": {"-H", "-b", "-a", "--data", "--headers", "--user-agent"},
    "ssh": {"-D"},
}
_HOSTFLAG_PROGS = {"mysql", "mariadb", "psql", "redis-cli", "mongosh", "mongo", "medusa"}
_INDIRECT_FLAGS = ("-iL", "-iR", "--input-list", "--includefile", "--target-file", "--hosts-file")
_NC = {"nc", "ncat", "netcat"}
_SOCAT_LOCAL = {"STDIO", "STDIN", "STDOUT", "STDERR", "EXEC", "SYSTEM", "FILE", "OPEN", "CREATE", "PIPE", "GOPEN",
                "PTY", "TUN", "UNIX", "UNIX-CONNECT", "ABSTRACT", "ABSTRACT-CONNECT", "SHELL", "READLINE"}
_SOCAT_OUT = {"TCP", "TCP4", "TCP6", "TCP-CONNECT", "TCP4-CONNECT", "TCP6-CONNECT", "UDP", "UDP4", "UDP6",
              "UDP-CONNECT", "UDP4-CONNECT", "UDP6-CONNECT", "UDP-DATAGRAM", "UDP4-DATAGRAM", "UDP6-DATAGRAM",
              "OPENSSL", "OPENSSL-CONNECT", "SSL", "SCTP", "SCTP4", "SCTP6", "SCTP-CONNECT", "UDPLITE", "IP",
              "IP4", "IP6", "IP-SENDTO", "IP4-SENDTO", "IP6-SENDTO", "RAWIP"}
_SOCAT_PROXY = {"SOCKS4", "SOCKS4A", "SOCKS5", "PROXY"}
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def is_hostname(t: str) -> bool:
    """Dotted DNS name with an alphabetic TLD. Linear time (no regex backtracking)."""
    if not t or len(t) > 253:
        return False
    labels = t.split(".")
    if len(labels) < 2:
        return False
    for lab in labels:
        if not lab or len(lab) > 63 or lab[0] == "-" or lab[-1] == "-":
            return False
        if not all(c.isascii() and (c.isalnum() or c == "-") for c in lab):
            return False
    return len(labels[-1]) >= 2 and labels[-1].isalpha()


FILE_EXT = {"txt", "xml", "json", "log", "py", "sh", "conf", "lst", "gz", "html", "php", "csv", "md", "yaml", "yml",
            "out", "bin", "so", "jpg", "png", "gif", "cfg", "ini", "pl", "rb", "js", "zip", "tar", "rc", "db",
            "pcap", "dic", "jar", "war", "exe", "elf", "bak", "tmp", "cnf", "list", "c", "h", "pem", "key", "crt",
            "sql", "pdf", "docx", "doc", "xlsx", "css", "go", "toml", "config", "aspx", "asp", "jsp", "tgz", "xz",
            "bz2", "pcapng", "sqlite", "hccapx", "pot", "kdbx", "dat", "hex", "ps1", "nse", "lua", "rst", "cap",
            "hash", "hashes", "ovpn", "rdp", "kirbi", "ccache", "dmp", "raw", "img", "iso", "mp4", "svg", "ico"}


def _split_host(tok: str) -> tuple[str | None, bool]:
    """Reduce a command word to a host-like string. Returns (host, is_cidr_or_range). (None, _) for paths."""
    t = tok
    if "://" not in t and "@" in t:
        t = t.rpartition("@")[2]                   # user@host, DOMAIN/user:pw@host
        if not t:
            return None, False
    if t.startswith("//"):
        t = t[2:].split("/")[0]
    elif "/" in t and "://" not in t:
        head, _, tail = t.partition("/")
        if tail.isdigit() and head:
            return t, True                         # CIDR
        if ":" in head and not head.startswith("["):
            t = head                               # scp / nfs: host:/path
        else:
            return None, False                     # a path
    if "@" in t:
        t = t.rsplit("@", 1)[1]
    m = re.fullmatch(r"\[([^\]]+)\](?::\d+)?", t)
    if m:
        t = m.group(1)
    return t or None, False


def classify_word(tok: str, strong_only: bool = False) -> tuple[list[str], bool]:
    """Targets hidden in one argument of a network program, and whether it is an unchecked host-like word.
    strong_only: the word is a flag value, so only report unmistakable IP forms."""
    if not tok or tok == "-" or len(tok) > 300:
        return [], False
    t, is_net = _split_host(tok)
    if not t:
        return [], False
    if is_net:
        try:
            ipaddress.ip_network(t, strict=False)
            return [t], False
        except ValueError:
            return ([t], False) if NUMERIC_LIKE.match(t) else ([], False)
    try:
        ipaddress.IPv6Address(t.split("%")[0])
        return [t], False
    except ValueError:
        pass
    if "::" in t:                                  # rsync host::module, vncviewer host::port
        t = t.split("::")[0]
    if t.count(":") == 1:                          # host:port / host:file
        t = t.split(":")[0]
    if not t:
        return [], False
    if NUMERIC_LIKE.match(t):
        if t.isdigit():
            return ([t], False) if int(t) >= 65536 and not strong_only else ([], False)
        if _PORTLIST.match(t) and "." not in t:
            return [], False
        parts = t.rstrip(".").split("-")[0].split(".")
        if "0x" in t.lower() or len(parts) >= 3 or (not strong_only and len(parts) >= 2):
            return [t], False
        return [], False
    if is_hostname(t):
        ext = t.rsplit(".", 1)[1].lower()
        if ext in FILE_EXT and ext not in FILE_EXT_TLD:
            return [], False
        return ([t], False) if "@" in tok or ":" in tok else ([], not strong_only and ext in FILE_EXT_TLD)
    if not strong_only and _BARE.match(t) and t.lower() not in _IGNORE_WORDS:
        return [], True
    return [], False


# ------------------------------------------------ nmap octet specs (172.30.0.2,1  172.30.0-1.5  172.30.0.*)
_OCT = r"(?:\*|\d{1,3}(?:-\d{1,3})?(?:,\d{1,3}(?:-\d{1,3})?)*)"
_SPEC = re.compile(rf"^{_OCT}\.{_OCT}\.{_OCT}\.{_OCT}$")
EXPAND_CAP = 4096


def expand_octet_spec(tok: str) -> list[str] | None:
    """nmap-style per-octet lists/ranges/wildcards -> addresses (explicit lists) or one covering span.
    None when `tok` is not such a spec (or is a plain a.b.c.d / a.b.c.d-e range)."""
    if len(tok) > 100 or not _SPEC.match(tok):
        return None
    fields = tok.split(".")
    if not ("," in tok or "*" in tok or any("-" in f for f in fields[:3])):
        return None
    sets: list[list[int]] = []
    ranged = False
    for f in fields:
        if f == "*":
            vals, ranged = list(range(256)), True
        else:
            vals = []
            for part in f.split(","):
                lo, dash, hi = part.partition("-")
                a, b = int(lo), int(hi) if dash else int(lo)
                if a > 255 or b > 255 or b < a:
                    return None
                ranged = ranged or bool(dash)
                vals += range(a, b + 1)
        sets.append(sorted(set(vals)))
    total = 1
    for v in sets:
        total *= len(v)
    if not ranged and total <= EXPAND_CAP:
        out = [""]
        for k, v in enumerate(sets):
            out = [f"{o}{'.' if k else ''}{x}" for o in out for x in v]
        return out
    return [".".join(str(v[0]) for v in sets) + "-" + ".".join(str(v[-1]) for v in sets)]


@dataclass
class NetInfo:
    targets: list[str] = field(default_factory=list)
    unchecked: bool = False   # a network program ran and we cannot vouch for all its targets
    net_used: bool = False
    dynamic: bool = False     # a program word is built by substitution ($x, $(..), backticks)
    ignored: list[str] = field(default_factory=list)          # flag values that are data (headers, bodies, --exclude)
    exclusions: dict = field(default_factory=dict)             # target -> set of --exclude specs that apply to it

    def merge(self, r: NetInfo) -> None:
        self.net_used |= r.net_used
        self.unchecked |= r.unchecked
        self.dynamic |= r.dynamic
        self.ignored += r.ignored
        for t in r.targets:
            if t not in self.targets:
                self.targets.append(t)
        for t, e in r.exclusions.items():
            self.exclusions[t] = (self.exclusions[t] & e) if t in self.exclusions else set(e)


# ---------------------------------------------------------------- variables (T=1.2.3.4; nmap $T)
_VAR_REF = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
_LITERAL = re.compile(r"^[A-Za-z0-9_.:/@%+,=-]*$")
_SOURCE_PROC = re.compile(r"(?:^|[\s;&|({])(?:source|\.)\s+<\(")


def _track(words: list[str], env: dict) -> None:
    for w in words:
        if _ASSIGN.match(w):
            name, val = w.split("=", 1)
            if "$" in val or not _LITERAL.match(val) or env.get(name, 0) is None:
                env[name] = None                   # unknown value: stays unknown
            else:
                env.setdefault(name, set()).add(val)


def _expand_vars(args: list[str], env: dict) -> list[str]:
    out: list[str] = []
    for a in args:
        if "$" not in a:
            out.append(a)
            continue
        names = [m.group(1) or m.group(2) for m in _VAR_REF.finditer(a)]
        if not names or a.count("$") != len(names) or not all(env.get(n) for n in names):
            out.append(a)
            continue
        variants = [a]
        for n in sorted(set(names)):
            pat = re.compile(rf"\$(?:\{{{n}\}}|{n}\b)")
            variants = [pat.sub(lambda _m, val=val: val, v) for v in variants for val in sorted(env[n])][:16]
        out += variants
    return out


def _env_strings(prefix: list[str]) -> list[str]:
    """Command strings given to `env -S STRING` (they are split and run)."""
    out = []
    for k, w in enumerate(prefix):
        if base(w) != "env":
            continue
        for j in range(k + 1, len(prefix)):
            a = prefix[j]
            if a in ("-S", "--split-string") and j + 1 < len(prefix):
                out.append(prefix[j + 1])
            elif a.startswith("--split-string="):
                out.append(a.split("=", 1)[1])
            elif a.startswith("-S") and len(a) > 2:
                out.append(a[2:])
    return out


def _canon(prog: str) -> str:
    b = base(prog)
    if b.startswith("impacket-") or _impacket_script(prog):
        return "impacket"
    return b


def _fields(spec: str) -> list[str]:
    return re.findall(r"\[[^\]]+\]|[^:]+", spec)


def _socat(args: list[str], info: NetInfo) -> list[str]:
    found: list[str] = []
    for a in args:
        if a == "-" or (a.startswith("-") and len(a) > 1):
            continue
        typ, _, rest = a.split(",")[0].partition(":")
        T = typ.upper()
        if "LISTEN" in T or T in _SOCAT_LOCAL:
            continue
        f = _fields(rest)
        if T in _SOCAT_OUT and f:
            hosts = f[:1]
        elif T in _SOCAT_PROXY and len(f) >= 2:
            hosts = f[:2]
        else:
            info.unchecked = True
            continue
        for h in hosts:
            t, bare = classify_word(h)
            found += t
            if bare or not t and h.startswith("$"):
                info.unchecked = True
            elif not t and h.lstrip("[").rstrip("]") not in _LOOPBACK:
                info.unchecked = True
    return found


def _scan_net_segment(prog: str, args: list[str], plain: Callable[..., list[str]], info: NetInfo,
                      env: dict | None = None) -> None:
    b = _canon(prog)
    info.net_used = True
    args = _expand_vars(args, env or {})
    ign = IGNORE_VALUE.get(b, set())
    vf = _VALUE_FLAGS | _LONG_VALUE_FLAGS | PROG_VALUE_FLAGS.get(b, set())
    needs = b not in LISTEN_ONLY and b not in ("rsync", "mount", "git", "socat")
    if b == "git":
        needs = any(a in ("pull", "fetch", "push", "ls-remote") for a in args)
    listen = b in _NC and (any(re.fullmatch(r"-[A-Za-z]*l[A-Za-z]*", a) for a in args) or "--listen" in args)
    found: list[str] = []
    kept: list[str] = []
    excl: list[str] = []
    msf_x: list[str] = []
    k = 0
    while k < len(args):
        a = args[k]
        k += 1
        if any(a.startswith(f) for f in _INDIRECT_FLAGS) or "$" in a or (b == "hydra" and a == "-M"):
            info.unchecked = True
        if a == "--":
            continue
        if a.startswith("-") and len(a) > 1:
            longf = a.startswith("--")
            name, eq, val = a.partition("=") if longf else (a, "", "")

            def nxt(eq: str = eq, val: str = val) -> str:  # called in this loop pass only
                nonlocal k
                if eq:
                    return val
                if k < len(args):
                    k += 1
                    return args[k - 1]
                return ""
            if name == "--exclude" and b in ("nmap", "masscan"):
                v = nxt()
                excl += [x for x in v.split(",") if x]
                info.ignored.append(v)
                continue
            if name == "--excludefile":
                info.unchecked = True
                nxt()
                continue
            if b == "curl" and name in ("--resolve", "--connect-to"):
                v = nxt()
                for part in _fields(v):
                    found += classify_word(part, True)[0]
                kept.append(a)
                continue
            if b == "ssh" and a[:2] in ("-L", "-R") and not longf:
                v = a[2:] if len(a) > 2 else nxt()
                f = _fields(v)
                if len(f) >= 3:
                    h = f[-2].strip("[]")
                    if h.lower() not in _LOOPBACK:   # loopback = the jump host itself, which is checked
                        t, bare = classify_word(h)
                        found += t
                        info.unchecked |= bare or not t
                elif len(f) == 2 and not f[1].isdigit():
                    pass                              # -L port:/unix/socket
                continue
            if b == "wget" and (name == "--span-hosts" or (not longf and "H" in a[1:])):
                info.unchecked = True
            if name in ign or (not longf and len(a) > 2 and a[:2] in ign):
                v = val if eq else (a[2:] if not longf and len(a) > 2 else nxt())
                info.ignored.append(v)
                continue
            if b in _HOSTFLAG_PROGS and not longf and len(a) > 2 and a[1] in "hH":
                found += classify_word(a[2:], True)[0]
                continue
            if (
                longf
                and name.startswith("--host")
                and not eq
                and len(name) > 6
                and name not in ("--hosts-file", "--hostname")
            ):
                found += classify_word(name[6:], True)[0]
                continue
            if longf and eq:
                found += classify_word(val, True)[0]
                kept.append(a)
                continue
            if a in vf:
                v = nxt()
                if b == "msfconsole" and a == "-x":
                    msf_x.append(v)
                else:
                    found += classify_word(v, True)[0]
                    kept += [a, v]
                continue
            kept.append(a)
            continue
        kept.append(a)
        if b == "ettercap" and "/" in a:
            for part in a.split("/"):
                if part:
                    found += classify_word(part, True)[0]
            continue
        m = re.match(r"^/(?:v|g|proxy):(.+)$", a)
        if m:                                       # xfreerdp / remmina
            found += classify_word(m.group(1), True)[0]
            continue
        if b == "socat":
            continue
        ex = expand_octet_spec(a)
        if ex:
            found += ex
            continue
        if b in SPEC_ONLY and not (":" in a or "@" in a or a.startswith("//")):
            continue
        t, bare = classify_word(a)
        found += t
        if bare:
            info.unchecked = True
    if b == "socat":
        found += _socat(args, info)
        needs = False
    if b == "msfconsole":
        needs = not msf_x or any(re.search(r"rhosts?\b", x, re.I) for x in msf_x)
        if any(a == "-r" or a.startswith("-r") for a in args) or not msf_x:
            info.unchecked = True
        for x in msf_x:
            found += plain(x, hosts=True)
    found += plain(shlex.join(kept), hosts=True)
    found = list(dict.fromkeys(found))
    for f in found:
        if f not in info.targets:
            info.targets.append(f)
        info.exclusions[f] = (info.exclusions[f] & set(excl)) if f in info.exclusions else set(excl)
    if not found and needs and not listen:
        info.unchecked = True


def analyse(cmd: str, plain: Callable[..., list[str]], depth: int = 0, env: dict | None = None) -> NetInfo:
    """Network targets and unchecked-ness of a whole command. `plain` is the basic target extractor
    (plain(text, hosts=False): hosts=True also reports hostname-like words)."""
    info = NetInfo()
    if depth > 4:
        info.unchecked = True
        return info
    env = {} if env is None else env
    if _SOURCE_PROC.search(cmd):
        info.unchecked = info.dynamic = True
    segs = split_commands(cmd)
    for seg in segs:
        i = unwrap(seg)
        _track(seg[:i], env)
        sub: list[str] = _env_strings(seg[:i])
        if i >= len(seg):
            for s in sub:
                info.merge(analyse(s, plain, depth + 1, env))
            continue
        prog, args = seg[i], seg[i + 1:]
        if base(prog) in _DECLARE:
            _track(args, env)
        b = base(prog)
        if "$" in prog:                            # the program itself is built by substitution
            info.unchecked = info.dynamic = True
        if b in SHELLS:
            inner = _dash_c(args)
            if inner:
                sub.append(inner)
        elif b == "eval":
            sub.append(" ".join(args))
        elif b in LAUNCHERS or b in INTERPRETERS or b.startswith("python"):
            sub += [a for a in args if " " in a]
        for s in sub:
            r = analyse(s, plain, depth + 1, env)
            info.merge(r)
            if b not in SHELLS and b != "eval":    # inline code of an interpreter: hostnames in it count
                for t in plain(s, hosts=True):
                    if t not in info.targets:
                        info.targets.append(t)
        if is_net_call(prog, args):
            _scan_net_segment(prog, args, plain, info, env)
        elif b.startswith("python") or b in INTERPRETERS:
            script = next((a for a in args if not a.startswith("-")), "")
            if script and _impacket_script(script):
                _scan_net_segment(script, args[args.index(script) + 1:], plain, info, env)
        elif b in LAUNCHERS:  # e.g. docker exec c nmap x, find -exec curl {} ;
            for k, w in enumerate(args):
                if is_net_call(w, args[k + 1:]):
                    _scan_net_segment(w, args[k + 1:], plain, info, env)
                    break
    # xargs / eval can feed targets we never see
    if info.net_used and any(base(w) in ("xargs", "eval") for seg in segs for w in seg[:unwrap(seg) + 1]):
        info.unchecked = True
    return info


# ---------------------------------------------------------------- destructive commands
SYS_PATH = re.compile(r"^(?:/|/(?:etc|boot|usr|bin|sbin|lib\w*|var|root|sys)(?:/.*)?|~.*|\$\{?HOME\}?.*)$")
_DANGER_PROGS = {"rm", "shred", "unlink", "truncate", "dd", "srm", "wipefs", "mv", "rmdir"} | SHELLS
_ANY_ARG_SYS = {"mv", "chmod", "chown", "chgrp", "touch", "tee", "truncate"}
_LAST_ARG_SYS = {"cp", "install", "ln", "rsync"}
_INLINE_BAD = re.compile(r"\$\(|rmtree|os\.(remove|unlink|rmdir|system|popen|exec\w*)|\bunlink\b|\brmdir\b|"
                         r"subprocess|\bsystem\s*\(|\bexec\w*\s*\(|File\.delete|FileUtils|fs\.(rm|unlink)|"
                         r"\brm\s+-|\bshutil\b|`")
_REMOVERS = {"apt", "apt-get", "aptitude", "dnf", "yum", "zypper", "npm", "pnpm", "yarn", "pip", "pip3", "pipx", "gem",
             "cargo", "snap", "flatpak", "brew", "conda", "dpkg", "apk", "pacman"}
_REMOVE_WORDS = {"uninstall", "remove", "rm", "purge", "erase", "autoremove", "un", "unlink", "del", "-R", "-Rns"}
_BAD_SERVICE = {"stop", "disable", "mask", "kill", "isolate", "poweroff", "reboot", "halt", "suspend", "hibernate"}


def _kill_pids(args: list[str]) -> list[str]:
    pids, sig, k = [], False, 0
    while k < len(args):
        a = args[k]
        if a == "--":
            pass
        elif a in ("-s", "-n", "-l"):
            sig = True
            k += 1
        elif a.startswith("-") and not sig:
            sig = True
        else:
            pids.append(a)
        k += 1
    return pids


def _seg_destructive(prog: str, args: list[str]) -> bool:
    b = base(prog)
    if "$" in prog or b == "eval":
        return True                                # the program name is hidden in a variable / substitution
    if b == "dd":
        return any(a.startswith(("if=", "of=")) for a in args)
    if b in _REMOVERS:
        sub = next((a for a in args if not a.startswith("-")), "")
        if sub in _REMOVE_WORDS or (b == "dpkg" and any(a in ("-r", "-P", "--remove", "--purge")
                                                       or a.startswith(("--remove", "--purge")) for a in args)):
            return True
    if b in ("init", "telinit"):
        return any(a in ("0", "6") for a in args)
    if b == "rm":
        return any(a.startswith("-") or a.startswith(("/", "~", ".", "*", "$")) for a in args)
    if b in ("unlink", "truncate", "srm", "userdel", "deluser", "groupdel", "delgroup", "killall5"):
        return True
    if b == "find":
        for k, a in enumerate(args):
            if a == "-delete":
                return True
            if a in ("-exec", "-execdir", "-ok", "-okdir") and k + 1 < len(args) and base(args[k + 1]) in _DANGER_PROGS:
                return True
    if b in _ANY_ARG_SYS and any(SYS_PATH.match(a) for a in args if not a.startswith("-")):
        return True
    if b in _LAST_ARG_SYS and args and SYS_PATH.match(args[-1]):
        return True
    if b == "sed" and any(
        a.startswith("--in-place") or (re.fullmatch(r"-[A-Za-z]*i[^ ]*", a) and not a.startswith("--")) for a in args
    ):
        return any(SYS_PATH.match(a) or a.startswith("/etc") for a in args if not a.startswith("-"))
    if b in ("perl", "ruby") and any(re.fullmatch(r"-[A-Za-z]*i\S*", a) for a in args if not a.startswith("--")):
        if any(SYS_PATH.match(a) for a in args if not a.startswith("-")):
            return True
    if b in ("chmod", "chown", "chgrp") and any(a in ("/", "/*", "000", "0000") for a in args):
        return True
    if b in ("python", "python3", "perl", "ruby", "node", "nodejs", "php", "lua") or b.startswith("python"):
        return any(_INLINE_BAD.search(a) for a in args if not a.startswith("-") or " " in a)
    if b == "git":
        if "clean" in args and any(a == "--force" or (a.startswith("-") and not a.startswith("--") and "f" in a)
                                   for a in args):
            return True
        return "reset" in args and "--hard" in args
    if b in ("iptables", "ip6tables", "iptables-nft", "iptables-legacy"):
        return any(a in ("-F", "--flush", "-X", "--delete-chain") for a in args)
    if b == "nft":
        return "flush" in args or "delete" in args
    if b == "ufw":
        return "disable" in args or "reset" in args
    if b == "crontab":
        return "-r" in args
    if b == "kill":
        return any(p in ("-1", "1") for p in _kill_pids(args))
    if b == "systemctl" or b == "service":
        return any(a in _BAD_SERVICE for a in args)
    return False


def destructive_tokens(cmd: str, depth: int = 0) -> bool:
    if depth > 4 or _SOURCE_PROC.search(cmd):
        return True
    for seg in split_commands(cmd):
        i = unwrap(seg)
        if i >= len(seg):
            continue
        prog, args = seg[i], seg[i + 1:]
        if _seg_destructive(prog, args):
            return True
        if any(base(w) == "xargs" for w in seg[:i]) and base(prog) in _DANGER_PROGS:  # xargs rm
            return True
        b = base(prog)
        inner = _dash_c(args) if b in SHELLS else (" ".join(args) if b == "eval" else None)
        if inner and destructive_tokens(inner, depth + 1):
            return True
        if any(destructive_tokens(x, depth + 1) for x in _env_strings(seg[:i])):
            return True
    return False
