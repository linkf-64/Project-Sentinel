"""Short, structured digests of common command outputs (free, df, ip, ss) for the model.

The model misread raw tables in tests (for example "used" instead of "available" RAM, or a Docker
bridge as the laptop's IP). The shell tools put a digest line before the raw output.
Only plain single commands get a digest (no pipes or ;): the output must be the command's own.
"""
from __future__ import annotations

import re
import shlex

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_VIRTUAL = re.compile(r"^(docker\d*|br-|veth|virbr|vnet|tun|tap|lxc|cni|flannel|kube|podman|wg)")
_SIMPLE = re.compile(r"[|;&<>`$]")


def clean_raw(text: str) -> str:
    """Strip colour codes and runs of blank lines (fewer tokens, same content)."""
    t = _ANSI.sub("", text or "")
    t = re.sub(r"[ \t]+\n", "\n", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip("\n")


def _human(n: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024 or unit == "TiB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TiB"


def _free(args: list[str], out: str) -> str | None:
    human = any(a in ("-h", "--human") or (a.startswith("-") and not a.startswith("--") and "h" in a) for a in args)
    scale = 1024  # free's default unit is KiB
    for flag, mult in (("-b", 1), ("-k", 1024), ("-m", 1024 ** 2), ("-g", 1024 ** 3)):
        if flag in args:
            scale = mult

    def val(x: str) -> str:
        return x if human else _human(float(x) * scale)
    lines = out.splitlines()
    head = next((ln for ln in lines if "total" in ln and "used" in ln), None)
    mem = next((ln for ln in lines if ln.startswith("Mem:")), None)
    if not head or not mem:
        return None
    cols, vals = head.split(), mem.split()[1:]
    d = dict(zip(cols, vals))
    if "total" not in d:
        return None
    avail = d.get("available") or d.get("free")
    s = f"RAM: {val(avail)} available of {val(d['total'])} total ({val(d.get('used', '0'))} used)."
    swap = next((ln for ln in lines if ln.startswith("Swap:")), None)
    if swap and len(swap.split()) >= 3:
        _, st, su, *_ = swap.split()
        s += f" Swap: {val(su)} used of {val(st)}."
    return s


def _df(args: list[str], out: str) -> str | None:
    rows = [ln.split() for ln in out.splitlines()[1:] if ln.strip()]
    skip = ("tmpfs", "devtmpfs", "efivarfs", "overlay", "none", "udev")
    parts, seen = [], {}
    for r in rows:
        if len(r) < 6 or r[0] in skip or r[0].startswith(("tmpfs", "/dev/loop")):
            continue
        dev, size, avail, pct, mount = r[0], r[1], r[3], r[4], r[-1]
        if dev in seen:  # btrfs subvolumes: one disk, many mount points
            if mount == "/":
                parts[seen[dev]] = parts[seen[dev]].replace(parts[seen[dev]].split(":")[0], "/", 1)
            continue
        human = not size.isdigit()
        f = (lambda x: x) if human else (lambda x: _human(float(x) * 1024))
        seen[dev] = len(parts)
        parts.append(f"{mount}: {f(avail)} free of {f(size)} ({pct} used)")
    return ("Disk: " + "; ".join(parts) + ".") if parts else None


def _ip(args: list[str], out: str) -> str | None:
    if not any(a in ("a", "addr", "address", "-br", "-brief") for a in args) and args[:1] not in (["-4"], []):
        if not any(a.startswith("a") for a in args):
            return None
    found: list[tuple[str, str]] = []
    cur = None
    for line in out.splitlines():
        m = re.match(r"^(\S+?)(?:@\S+)?\s+(UP|DOWN|UNKNOWN|DORMANT|LOWERLAYERDOWN)\s+(.*)$", line)  # ip -br addr
        if m:
            for a in m.group(3).split():
                if re.match(r"\d+\.\d+\.\d+\.\d+/\d+", a):
                    found.append((m.group(1), a))
            continue
        m = re.match(r"^\d+:\s+(\S+?)(?:@\S+)?:\s", line)  # ip addr
        if m:
            cur = m.group(1)
            continue
        m = re.match(r"^\s+inet\s+(\d+\.\d+\.\d+\.\d+/\d+)", line)
        if m and cur:
            found.append((cur, m.group(1)))
    if not found:
        return None
    main = [(i, a) for i, a in found if i != "lo" and not _VIRTUAL.match(i)]
    virt = [(i, a) for i, a in found if i != "lo" and _VIRTUAL.match(i)]
    s = ("Main IPv4: " + ", ".join(f"{a.split('/')[0]} ({i})" for i, a in main) + ".") if main \
        else "No physical network interface has an IPv4 address."
    if virt:
        s += " Virtual (Docker/libvirt/VPN, not the machine's LAN address): " + \
             ", ".join(f"{a.split('/')[0]} ({i})" for i, a in virt) + "."
    return s


def _ss(args: list[str], out: str) -> str | None:
    if not any("l" in a for a in args if a.startswith("-")):
        return None
    ports = []
    for line in out.splitlines()[1:]:
        f = line.split()
        if len(f) >= 5 and (f[0] in ("LISTEN", "UNCONN") or f[1] in ("LISTEN", "UNCONN")):
            local = f[4] if f[0] in ("tcp", "udp") else f[3]
            proto = f[0] if f[0] in ("tcp", "udp") else ""
            ports.append(f"{proto + ' ' if proto else ''}{local}".strip())
    if not ports:
        return "No listening sockets."
    loc = [p for p in ports if re.search(r"(127\.\d+\.\d+\.\d+|\[::1\])(%\w+)?:|%lo:", p)]
    pub = [p for p in ports if p not in loc]
    s = f"Listening: {len(ports)} sockets."
    if pub:
        s += " Reachable from the network: " + ", ".join(pub[:15]) + ("..." if len(pub) > 15 else "") + "."
    if loc:
        s += " Local only: " + ", ".join(loc[:15]) + ("..." if len(loc) > 15 else "") + "."
    return s


_DIGESTS = {"free": _free, "df": _df, "ip": _ip, "ss": _ss}


def digest(command: str, stdout: str) -> str | None:
    """Digest for a plain single command, else None. Never raises."""
    if not command or _SIMPLE.search(command):
        return None
    try:
        argv = shlex.split(command)
    except ValueError:
        return None
    if argv and argv[0] == "sudo":
        argv = argv[1:]
    fn = _DIGESTS.get(argv[0]) if argv else None
    if fn is None:
        return None
    try:
        return fn(argv[1:], clean_raw(stdout))
    except Exception:  # noqa: BLE001  (a digest is optional; the raw output still goes to the model)
        return None


def with_digest(command: str, stdout: str) -> tuple[str | None, str]:
    """(digest or None, model-facing text: digest line + cleaned raw output)."""
    raw = clean_raw(stdout)
    d = digest(command, stdout)
    return d, (f"{d}\n--- raw output ---\n{raw}" if d else raw)
