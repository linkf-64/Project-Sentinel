"""Risk classes of a shell command for the safety gate: destructive and exploit-class (no I/O).

is_destructive: regex patterns over the raw text, plus a per-program check of every simple command
(cmdscan.split_commands) that plain regexes miss. Over-reporting only costs a confirmation.
"""
from __future__ import annotations

import re

from .cmdscan import INTERPRETERS, SHELLS, SOURCE_PROC, base, dash_c, env_strings, split_commands, unwrap

# ---------------------------------------------------------------- per-program checks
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
    if depth > 4 or SOURCE_PROC.search(cmd):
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
        inner = dash_c(args) if b in SHELLS else (" ".join(args) if b == "eval" else None)
        if inner and destructive_tokens(inner, depth + 1):
            return True
        if any(destructive_tokens(x, depth + 1) for x in env_strings(seg[:i])):
            return True
    return False


# ---------------------------------------------------------------- the gate's entry points
DESTRUCTIVE_PATTERNS = [
    r"\brm\s+(-[a-zA-Z]*[rRf][a-zA-Z]*|--recursive|--force)\b",
    r"\bmkfs(\.\w+)?\b", r"\bshred\b", r"\bwipefs\b", r"\bfdisk\b", r"\bparted\b",
    r"\b(apt|apt-get|aptitude)\s+(-\S+\s+)*(remove|purge|autoremove)\b",
    r"\b(dnf|yum|zypper)\s+(-\S+\s+)*(remove|erase)\b",
    r"\bpacman\s+(-\S*R\S*|--remove)\b",
    r"\b(pip3?|npm|gem|cargo)\s+uninstall\b",
    r">>?\s*/etc/", r"\btee\s+(-\S+\s+)*/etc/", r"\bsed\s+(-\S+\s+)*-i\S*\s.*\s/etc/",
    r"\b(cp|mv|install|ln|touch|chown|chmod)\s+.*\s/etc/",
    r"\bchmod\s+(-\S+\s+)*-R\s+\S*\s*/(\s|$)", r"\bchmod\s+-R\s+/(\s|$)", r"\bchown\s+-R\s+\S+\s+/(\s|$)",
    r":\s*\(\s*\)\s*\{.*\|.*&.*\}\s*;?\s*:",
    r"\b(shutdown|reboot|poweroff|halt)\b", r"\b(init|telinit)\s+[06]\b", r">\s*/dev/(sd|vd|hd|xvd|nvme|mmcblk)",
    # redirects (> or >>) into system dirs or the home dir
    r">>?\s*[\"']?(/(etc|boot|usr|bin|sbin|lib\w*|var|root|sys)(/|\b)|~|\$HOME|\$\{HOME\})",
    # download-and-run, also bash <(curl ...) and sh -c "$(curl ...)"
    r"\|\s*(sudo\s+(-\S+\s+)*)?(env\s+)?(\S*/)?((ba|da|z|k|c|tc|fi|a)?sh|python[\d.]*(?!\d)(?!\s+-m\s+json\.tool\b)|perl|ruby|php|node)\b",
    r"\b(ba|da|z|k)?sh\s+(-\S+\s+)*<\(", r"-c\s+[\"']?\$\(\s*(curl|wget)\b",
]
EXPLOIT_PATTERN = re.compile(r"\b(msfconsole|msfvenom|metasploit|sqlmap|hydra|medusa|searchsploit\s+-m)\b", re.I)
_DESTRUCTIVE = [re.compile(p) for p in DESTRUCTIVE_PATTERNS]
MAX_ANALYSE = 8192   # longer commands are not pattern-scanned; they need a confirmation instead


def is_destructive(cmd: str) -> bool:
    if len(cmd) > MAX_ANALYSE:
        return True                     # too long to vet cheaply: ask
    return any(p.search(cmd) for p in _DESTRUCTIVE) or destructive_tokens(cmd)


def is_exploit(cmd: str) -> bool:
    """Exploit-class tools anywhere in the command, or a program/script NAMED exploit* being run
    (`./exploit`, `python3 exploit.py`). A file name `exploit.py` given to chmod/cp/gcc/cat is not a run."""
    if EXPLOIT_PATTERN.search(cmd):
        return True
    if "exploit" not in cmd.lower():
        return False
    for seg in split_commands(cmd[:MAX_ANALYSE * 4]):
        i = unwrap(seg)
        if i >= len(seg):
            continue
        prog = base(seg[i])
        if prog.startswith("exploit"):
            return True
        if prog.startswith("python") or prog in INTERPRETERS or prog in ("bash", "sh", "zsh", "dash", "ruby", "perl"):
            script = next((a for a in seg[i + 1:] if not a.startswith("-")), "")
            if base(script).startswith("exploit"):
                return True
    return False
