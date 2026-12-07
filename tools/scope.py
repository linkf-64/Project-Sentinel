"""Scope enforcement: decides whether a target may be touched."""
from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlparse

from core.config import ROOT, load_config

from .cmdscan import ambiguous_ip

Net = ipaddress.IPv4Network | ipaddress.IPv6Network
_RANGE_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3})-(\d{1,3}(?:\.\d{1,3}){3}|\d{1,3})$")


def _range_bounds(m: re.Match) -> tuple[ipaddress.IPv4Address, ipaddress.IPv4Address]:
    """(first, last) address of an a.b.c.d-e / a.b.c.d-w.x.y.z match of _RANGE_RE. Raises ValueError."""
    end = m.group(2)
    lo = ipaddress.ip_address(m.group(1))
    hi = ipaddress.ip_address(end if "." in end else ".".join(m.group(1).split(".")[:3] + [end]))
    return lo, hi


@dataclass
class ScopeDecision:
    target: str
    in_scope: bool
    excluded: bool = False  # hard block, never overridable
    reason: str = ""
    host: str = ""
    contained: bool = True  # False when the span is not inside an authorized network
    span: bool = False      # the target is a range/CIDR (not one address or one name)


def _default_resolver(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None)
    return sorted({i[4][0] for i in infos})


def extract_host(target: str) -> str:
    """Return the host/IP/CIDR/range part of a target, stripping URL scheme, port, path."""
    t = target.strip()
    if not t:
        return t
    try:
        if "://" in t:
            return urlparse(t).hostname or ""
        if "/" in t:
            try:
                ipaddress.ip_network(t, strict=False)
                return t  # CIDR
            except ValueError:
                return urlparse("//" + t).hostname or ""
        if "@" in t:  # user@host (and user@host:port)
            return extract_host(t.rsplit("@", 1)[1])
    except ValueError:  # e.g. an unbalanced IPv6 bracket: no host, so the target is refused
        return ""
    if t.count(":") == 1:  # host:port
        return t.split(":")[0]
    return t


class Scope:
    def __init__(self, data: dict, resolver: Callable[[str], list[str]] | None = None):
        at = data.get("authorized_targets") or {}
        self.engagement = data.get("engagement", "")
        self.cidrs: list[Net] = [ipaddress.ip_network(c, strict=False) for c in (at.get("cidrs") or [])]
        # "*.lab.local" / ".lab.local": sub-domains only; "lab.local": the name and its sub-domains
        self.domains: list[str] = []
        self.wild_domains: list[str] = []
        for d in (at.get("domains") or []):
            d = str(d).lower().strip().rstrip(".")
            if d.startswith("*."):
                self.wild_domains.append(d[2:])
            elif d.startswith("."):
                self.wild_domains.append(d[1:])
            elif "*" in d or not d:
                raise ValueError(f"scope.yaml: unsupported domain entry {d!r} (use 'name' or '*.name')")
            else:
                self.domains.append(d)
        self.excluded_nets: list[Net] = []
        self.excluded_domains: list[str] = []
        for e in data.get("excluded") or []:
            try:
                self.excluded_nets.append(ipaddress.ip_network(str(e), strict=False))
            except ValueError:
                e = str(e).lower().rstrip(".")
                self.excluded_domains.append(e[2:] if e.startswith("*.") else e.lstrip("."))
        self.active_scanning = bool(data.get("active_scanning", False))
        self.require_confirmation_for = set(data.get("require_confirmation_for") or [])
        self.resolver = resolver or _default_resolver

    # -- helpers
    def _domain_match(self, host: str, domains: list[str]) -> bool:
        return any(host == d or host.endswith("." + d) for d in domains) or \
            (domains is self.domains and any(host.endswith("." + w) for w in self.wild_domains))

    def _check_span(self, target: str, lo, hi) -> ScopeDecision:
        for ex in self.excluded_nets:
            if ex.version == lo.version and not (hi < ex.network_address or lo > ex.broadcast_address):
                inside = any(c.version == lo.version and lo in c and hi in c for c in self.cidrs)
                return ScopeDecision(target, False, True, f"{target} includes excluded address {ex}",
                                     contained=inside, span=lo != hi)
        for c in self.cidrs:
            if c.version == lo.version and lo in c and hi in c:
                return ScopeDecision(target, True, reason=f"within {c}", span=lo != hi)
        return ScopeDecision(target, False, reason=f"{target} is not inside an authorized network", span=lo != hi)

    def excluded_overlaps(self, target: str) -> list[str] | None:
        """For a CIDR/range fully inside authorized CIDRs that only overlaps excluded addresses,
        return the overlapping excluded nets. None if not applicable (single IP, hostname, or otherwise out)."""
        host = extract_host(target)
        m = _RANGE_RE.match(host)
        try:
            if m:
                lo, hi = _range_bounds(m)
            else:
                net = ipaddress.ip_network(host, strict=False)
                lo, hi = net.network_address, net.broadcast_address
        except ValueError:
            return None
        if lo == hi or hi < lo:
            return None
        if not any(c.version == lo.version and lo in c and hi in c for c in self.cidrs):
            return None
        ov = [str(ex) if ex.prefixlen < ex.max_prefixlen else str(ex.network_address)
              for ex in self.excluded_nets
              if ex.version == lo.version and not (hi < ex.network_address or lo > ex.broadcast_address)]
        return ov or None

    def check_target(self, target: str) -> ScopeDecision:
        raw = target
        host = extract_host(target)
        if not host:
            return ScopeDecision(raw, False, reason="empty target", host=host)
        try:
            d = self._check_host(raw, host)
        except Exception as e:  # noqa: BLE001  (never let a odd target escape as an exception)
            d = ScopeDecision(raw, False, reason=f"cannot check {raw!r}: {e}")
        d.host = host
        return d

    def _check_host(self, raw: str, host: str) -> ScopeDecision:
        m = _RANGE_RE.match(host)
        if m:
            try:
                lo, hi = _range_bounds(m)
            except ValueError:
                return ScopeDecision(raw, False, reason="invalid range")
            if hi < lo:
                return ScopeDecision(raw, False, reason="invalid range")
            return self._check_span(raw, lo, hi)
        try:
            net = ipaddress.ip_network(host, strict=False)
            return self._check_span(raw, net.network_address, net.broadcast_address)
        except ValueError:
            pass
        if ambiguous_ip(host):  # getaddrinfo reads 172.036.0.5 / 0xac1e0005 as 172.30.0.5, nmap may not
            return ScopeDecision(raw, False, reason=f"{host}: ambiguous IP notation; write the address as a.b.c.d")
        h = host.lower().rstrip(".")
        if self._domain_match(h, self.excluded_domains):
            return ScopeDecision(raw, False, True, f"{h} is excluded")
        try:
            ips = self.resolver(h)
        except Exception:
            ips = None
        if ips:
            for ip in ips:
                try:
                    a = ipaddress.ip_address(ip)
                except ValueError:
                    continue
                if any(a in ex for ex in self.excluded_nets if ex.version == a.version):
                    return ScopeDecision(raw, False, True, f"{h} resolves to excluded {ip}")
        if self._domain_match(h, self.domains):
            # a lab name must not point outside the lab: if it resolves, EVERY address must be inside the
            # authorized CIDRs (loopback, link-local, LAN and public addresses are all refused).
            # (If it does not resolve here, lab names only resolve inside the Kali box: keep it in scope.)
            for ip in ips or []:
                try:
                    a = ipaddress.ip_address(ip)
                except ValueError:
                    return ScopeDecision(raw, False, reason=f"{h} resolves to an unreadable address {ip}")
                if not any(a in c for c in self.cidrs if c.version == a.version):
                    return ScopeDecision(raw, False, reason=f"{h} is an authorized domain but resolves to {ip}, "
                                                            f"which is outside the authorized networks")
            return ScopeDecision(raw, True, reason=f"{h} is an authorized domain")
        if not ips:
            return ScopeDecision(raw, False, reason=f"{h} does not resolve (treated as out of scope)")
        for ip in ips:
            sub = self._check_span(raw, ipaddress.ip_address(ip), ipaddress.ip_address(ip))
            if not sub.in_scope:
                return ScopeDecision(raw, False, sub.excluded, f"{h} resolves to {ip}, out of scope")
        return ScopeDecision(raw, True, reason=f"{h} resolves only to in-scope IPs")


def load_scope(cfg: dict | None = None, resolver=None) -> Scope:
    import yaml

    cfg = cfg or load_config()
    p = ROOT / cfg["tools"]["scope_file"]
    with p.open() as f:
        return Scope(yaml.safe_load(f), resolver)
