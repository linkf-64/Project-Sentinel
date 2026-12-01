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
    "sslscan", "sslyze", "testssl.sh",
}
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
_SEPCHARS = set("();<>|&")


def base(word: str) -> str:
    return word.rsplit("/", 1)[-1].lower()


def is_net_prog(word: str) -> bool:
    b = base(word)
    return b in NET_PROGS or b.startswith("impacket-")


def split_commands(cmd: str) -> list[list[str]]:
    """Split a command line into simple commands (lists of words). Never raises."""
    s = cmd.replace("\n", " ; ").replace("\r", " ; ").replace("`", " ; ")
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
        if _ASSIGN.match(words[i]):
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
_HOST_RE = re.compile(r"^(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}$")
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
}
# flags whose NEXT word is a value (file, number, header...), not a host
_VALUE_FLAGS = {"-p", "-P", "-o", "-oN", "-oX", "-oG", "-oA", "-oS", "-oJ", "-oL", "-w", "-W", "-H", "-X",
                "-U", "-l", "-e", "-m", "-c", "-i", "-D"}   # NOT -A -n -r -b -L -d -x -t: those may hide a host
_LONG_VALUE_FLAGS = {"--script", "--script-args", "--top-ports", "--max-rate", "--min-rate", "--data", "--data-raw",
                     "--header", "--user-agent", "--output", "--wordlist", "--proxy", "--cookie", "--delay",
                     "--threads", "--timeout", "--rate", "--level", "--risk", "--dbms", "--method", "--request",
                     "--user", "--password", "--max-time", "--connect-timeout", "--ports", "--exclude"}
_INDIRECT_FLAGS = ("-iL", "-iR", "--input-list", "--includefile", "--target-file", "--hosts-file")


def _split_host(tok: str) -> tuple[str | None, bool]:
    """Reduce a command word to a host-like string. Returns (host, is_cidr_or_range). (None, _) for paths."""
    t = tok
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
    if not tok or tok == "-":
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
    if _HOST_RE.match(t):
        ext = t.rsplit(".", 1)[1].lower()
        from .base import _FILE_EXT  # shared list of file extensions
        if ext in _FILE_EXT and ext not in FILE_EXT_TLD:
            return [], False
        return ([t], False) if "@" in tok or ":" in tok else ([], not strong_only and ext in FILE_EXT_TLD)
    if not strong_only and _BARE.match(t) and t.lower() not in _IGNORE_WORDS:
        return [], True
    return [], False


@dataclass
class NetInfo:
    targets: list[str] = field(default_factory=list)
    unchecked: bool = False   # a network program ran and we cannot vouch for all its targets
    net_used: bool = False


def _scan_net_segment(prog: str, args: list[str], plain: Callable[[str], list[str]], info: NetInfo) -> None:
    info.net_used = True
    found = list(plain(shlex.join([prog] + args)))
    skip = False
    for a in args:
        if any(a.startswith(f) for f in _INDIRECT_FLAGS) or "$" in a or (prog.endswith("hydra") and a == "-M"):
            info.unchecked = True
        if skip:
            skip = False
            found += classify_word(a, True)[0]
            continue
        if a == "--":
            continue
        if a.startswith("-") and len(a) > 1:
            if a.startswith("--") and "=" in a:
                found += classify_word(a.split("=", 1)[1], True)[0]
            elif a in _VALUE_FLAGS or a in _LONG_VALUE_FLAGS:
                skip = True
            continue
        t, bare = classify_word(a)
        found += t
        if bare:
            info.unchecked = True
    info.targets += [f for f in found if f not in info.targets]
    if not found:
        info.unchecked = True


def analyse(cmd: str, plain: Callable[[str], list[str]], depth: int = 0) -> NetInfo:
    """Network targets and unchecked-ness of a whole command. `plain` is the basic target extractor."""
    info = NetInfo()
    if depth > 4:
        info.unchecked = True
        return info
    segs = split_commands(cmd)
    for seg in segs:
        i = unwrap(seg)
        if i >= len(seg):
            continue
        prog, args = seg[i], seg[i + 1:]
        b = base(prog)
        sub: list[str] = []
        if b in SHELLS:
            inner = _dash_c(args)
            if inner:
                sub.append(inner)
        elif b == "eval":
            sub.append(" ".join(args))
        elif b in LAUNCHERS or b in INTERPRETERS or b.startswith("python"):
            sub += [a for a in args if " " in a]
        for s in sub:
            r = analyse(s, plain, depth + 1)
            info.net_used |= r.net_used
            info.unchecked |= r.unchecked
            info.targets += [t for t in r.targets if t not in info.targets]
        if is_net_prog(prog):
            _scan_net_segment(prog, args, plain, info)
        elif b in LAUNCHERS:  # e.g. docker exec c nmap x, find -exec curl {} ;
            for k, w in enumerate(args):
                if is_net_prog(w):
                    _scan_net_segment(w, args[k + 1:], plain, info)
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
_INLINE_BAD = re.compile(r"rmtree|os\.(remove|unlink|rmdir|system|popen|exec\w*)|\bunlink\b|\brmdir\b|"
                         r"subprocess|\bsystem\s*\(|\bexec\w*\s*\(|File\.delete|FileUtils|fs\.(rm|unlink)|"
                         r"\brm\s+-|\bshutil\b|`")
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
    if re.fullmatch(r"\$\{?\w+\}?|\"?\$\{?\w+\}?\"?", prog) or b == "eval":
        return True                                # the program name is hidden in a variable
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
    if b == "sed" and any(a.startswith("-i") or a == "--in-place" for a in args):
        return any(SYS_PATH.match(a) for a in args if not a.startswith("-"))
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
    if depth > 4:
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
    return False
