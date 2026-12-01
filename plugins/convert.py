"""convert: one offline helper tool (encode/decode, hashes, hash type, JWT decode, subnet maths).

One tool with an `action` parameter: one schema in the prompt instead of five (small model context).
No network, no programs.

Small 9B models make mistakes with base64, hex and CIDR maths in their head; these tools do it exactly.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import hashlib
import html
import ipaddress
import json
import urllib.parse

from core.interfaces import ToolResult
from tools.base import BaseTool, Plan, ToolError, schema

MAX_IN = 20000


def _text(kw: dict, key: str = "text") -> str:
    v = kw.get(key)
    if v is None or str(v) == "":
        raise ToolError(f"missing {key}")
    v = str(v)
    if len(v) > MAX_IN:
        raise ToolError(f"{key} is too long (max {MAX_IN} characters)")
    return v


def _ok(text: str, summary: str) -> ToolResult:
    return ToolResult(True, text, summary, {"exit_code": 0})


def _b64d(s: str, url: bool = False) -> bytes:
    s = s.strip()
    s += "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s) if url else base64.b64decode(s, validate=False)


def _show(b: bytes) -> str:
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return "(binary) hex: " + b.hex()


_ENC = {
    "base64": lambda s: base64.b64encode(s.encode()).decode(),
    "base64url": lambda s: base64.urlsafe_b64encode(s.encode()).decode().rstrip("="),
    "hex": lambda s: s.encode().hex(),
    "url": lambda s: urllib.parse.quote(s, safe=""),
    "html": lambda s: html.escape(s),
    "rot13": lambda s: codecs.encode(s, "rot13"),
}
_DEC = {
    "base64": lambda s: _show(_b64d(s)),
    "base64url": lambda s: _show(_b64d(s, url=True)),
    "hex": lambda s: _show(bytes.fromhex(s.strip().removeprefix("0x").replace(" ", "").replace(":", ""))),
    "url": lambda s: urllib.parse.unquote_plus(s),
    "html": lambda s: html.unescape(s),
    "rot13": lambda s: codecs.decode(s, "rot13"),
}


_ALGOS = ("md5", "sha1", "sha256", "sha512", "ntlm")


def _ntlm(s: str) -> str:
    try:
        return hashlib.new("md4", s.encode("utf-16le")).hexdigest()
    except ValueError:  # OpenSSL 3 without legacy provider
        return _md4(s.encode("utf-16le"))


def _md4(msg: bytes) -> str:
    """Pure-Python MD4 (RFC 1320), only for NTLM when OpenSSL lacks it."""
    def f(x, y, z): return (x & y) | (~x & z)
    def g(x, y, z): return (x & y) | (x & z) | (y & z)
    def h(x, y, z): return x ^ y ^ z
    def rol(v, n): return ((v << n) | (v >> (32 - n))) & 0xFFFFFFFF
    ml = len(msg) * 8
    msg += b"\x80" + b"\x00" * ((55 - len(msg)) % 64) + ml.to_bytes(8, "little")
    a, b, c, d = 0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476
    for i in range(0, len(msg), 64):
        X = [int.from_bytes(msg[i + j:i + j + 4], "little") for j in range(0, 64, 4)]
        aa, bb, cc, dd = a, b, c, d
        for k in range(16):
            s = (3, 7, 11, 19)[k % 4]
            a, b, c, d = d, rol((a + f(b, c, d) + X[k]) & 0xFFFFFFFF, s), b, c
        for k in range(16):
            s, idx = (3, 5, 9, 13)[k % 4], (k % 4) * 4 + k // 4
            a, b, c, d = d, rol((a + g(b, c, d) + X[idx] + 0x5A827999) & 0xFFFFFFFF, s), b, c
        for k in range(16):
            s = (3, 9, 11, 15)[k % 4]
            idx = (0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15)[k]
            a, b, c, d = d, rol((a + h(b, c, d) + X[idx] + 0x6ED9EBA1) & 0xFFFFFFFF, s), b, c
        a, b, c, d = (a + aa) & 0xFFFFFFFF, (b + bb) & 0xFFFFFFFF, (c + cc) & 0xFFFFFFFF, (d + dd) & 0xFFFFFFFF
    return b"".join(v.to_bytes(4, "little") for v in (a, b, c, d)).hex()



_HASH_TYPES = [  # (regex, names) for identify_hash; most likely first
    (r"^\$2[abxy]?\$\d\d\$[./A-Za-z0-9]{53}$", "bcrypt (hashcat 3200)"),
    (r"^\$argon2(id|i|d)\$", "Argon2"),
    (r"^\$6\$", "sha512crypt (hashcat 1800)"),
    (r"^\$5\$", "sha256crypt (hashcat 7400)"),
    (r"^\$1\$", "md5crypt (hashcat 500)"),
    (r"^\$apr1\$", "Apache apr1 MD5 (hashcat 1600)"),
    (r"^\$y\$", "yescrypt"),
    (r"^\$P\$|^\$H\$", "phpass / WordPress (hashcat 400)"),
    (r"^pbkdf2_sha256\$", "Django PBKDF2-SHA256 (hashcat 10000)"),
    (r"^\$krb5tgs\$23\$", "Kerberos TGS-REP etype 23 (hashcat 13100)"),
    (r"^\$krb5asrep\$23\$", "Kerberos AS-REP etype 23 (hashcat 18200)"),
    (r"^[^:]+::[^:]*:[0-9a-f]{16}:[0-9a-f]{32}:", "NetNTLMv2 (hashcat 5600)"),
    (r"^[0-9a-fA-F]{32}:[0-9a-fA-F]{32}$", "LM:NTLM pair (hashcat 1000 for the NTLM part)"),
    (r"^\*[0-9A-F]{40}$", "MySQL 4.1+ (hashcat 300)"),
    (r"^[0-9a-fA-F]{32}$", "MD5 (hashcat 0) or NTLM (hashcat 1000)"),
    (r"^[0-9a-fA-F]{40}$", "SHA-1 (hashcat 100)"),
    (r"^[0-9a-fA-F]{64}$", "SHA-256 (hashcat 1400)"),
    (r"^[0-9a-fA-F]{128}$", "SHA-512 (hashcat 1700)"),
    (r"^[0-9a-fA-F]{16}$", "MySQL 3.x / half LM / CRC-64"),
    (r"^[0-9a-fA-F]{8}$", "CRC32 / Adler32"),
]


def identify_hash(h: str) -> str:
    import re
    h = h.strip()
    hits = [n for rx, n in _HASH_TYPES if re.search(rx, h)]
    return ("Probable: " + "; ".join(hits)) if hits else "Unknown hash format."


def jwt_decode(tok: str) -> str:
    import datetime as dt
    tok = tok.strip().removeprefix("Bearer ").strip()
    if tok.count(".") != 2:
        raise ToolError("a JWT has three parts separated by '.'")
    h, p, sig = tok.split(".")
    try:
        header, payload = json.loads(_b64d(h, True)), json.loads(_b64d(p, True))
    except (ValueError, binascii.Error) as e:
        raise ToolError(f"cannot decode the token: {e}") from None
    notes = []
    alg = str(header.get("alg", "")).lower()
    if alg in ("none", ""):
        notes.append("alg is none/empty: no signature (forged tokens work if the server accepts this).")
    elif alg.startswith("hs"):
        notes.append("HMAC shared secret: test for a weak secret (hashcat 16500).")
    if "exp" not in payload:
        notes.append("No exp claim: the token does not expire.")
    if not sig:
        notes.append("The signature part is empty.")
    for k in ("exp", "iat", "nbf"):
        if isinstance(payload.get(k), (int, float)):
            payload[k] = f"{payload[k]} ({dt.datetime.fromtimestamp(payload[k], dt.timezone.utc):%Y-%m-%d %H:%M UTC})"
    return (f"Header: {json.dumps(header)}\nPayload: {json.dumps(payload, indent=1)}\n"
            f"Notes: {' '.join(notes) or 'none'}")


def cidr_info(net: str, ip: str = "") -> str:
    try:
        n = ipaddress.ip_interface(net.strip()).network
        test = ipaddress.ip_address(ip.strip()) if ip.strip() else None
    except ValueError as e:
        raise ToolError(str(e)) from None
    lines = [f"Network: {n}", f"Netmask: {n.netmask}", f"Addresses: {n.num_addresses}"]
    if n.version == 4:
        small = n.prefixlen >= 31
        first = n.network_address + (0 if small else 1)
        last = n.broadcast_address - (0 if small else 1)
        lines += [f"Broadcast: {n.broadcast_address}",
                  f"Usable hosts: {n.num_addresses if small else n.num_addresses - 2} ({first} - {last})"]
    lines.append(f"Private: {n.is_private}")
    if test is not None:
        lines.append(f"{test} inside {n}: {test in n}")
    return "\n".join(lines)


def hashes(text: str, alg: str) -> str:
    algs = _ALGOS if alg in ("", "all") else (alg,)
    if any(a not in _ALGOS for a in algs):
        raise ToolError(f"format for hash: all or one of {', '.join(_ALGOS)}")
    return "\n".join(f"{a}: {_ntlm(text) if a == 'ntlm' else hashlib.new(a, text.encode()).hexdigest()}"
                     for a in algs)


ACTIONS = ("decode", "encode", "hash", "identify_hash", "jwt", "cidr")


class Convert(BaseTool):
    name, risk = "convert", "read"
    low_effort = True  # tiny schema, no network: also in Low effort
    schema = schema(
        "convert",
        "Use for EVERY base64/hex/url decode or encode, hash, hash type, JWT or subnet question: models get "
        "these wrong in their head. decode/encode: format base64|base64url|hex|"
        "url|html|rot13. hash: format all|md5|sha1|sha256|sha512|ntlm. cidr: subnet maths, format = IP to test.",
        {"action": {"type": "string", "enum": list(ACTIONS)},
         "text": {"type": "string"},
         "format": {"type": "string"}},
        ["action", "text"])

    def plan(self, kw):
        a = kw.get("action")
        if a not in ACTIONS:
            raise ToolError(f"action must be one of {', '.join(ACTIONS)}")
        _text(kw)
        fmt = str(kw.get("format") or "").strip().lower()
        if a in ("decode", "encode") and fmt not in _ENC:
            raise ToolError(f"format for {a}: one of {', '.join(_ENC)}")
        return Plan(command=f"convert {a} {fmt}".strip())

    def execute(self, kw, plan):
        a, t = kw["action"], _text(kw)
        fmt = str(kw.get("format") or "").strip()
        if a in ("decode", "encode"):
            try:
                out = (_DEC if a == "decode" else _ENC)[fmt.lower()](t)
            except (binascii.Error, ValueError) as e:
                raise ToolError(f"not valid {fmt}: {e}") from None
        elif a == "hash":
            out = hashes(t, fmt.lower())
        elif a == "identify_hash":
            out = identify_hash(t)
        elif a == "jwt":
            out = jwt_decode(t)
        else:
            out = cidr_info(t, fmt)
        return _ok(out, f"convert {a}")


TOOLS = [Convert]
