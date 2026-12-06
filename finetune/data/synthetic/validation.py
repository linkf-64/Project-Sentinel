"""Checks for the synthetic dataset: CVSS scores, hash constants, record shape."""
import hashlib
import math
import re
import struct


def roundup(x):
    i = round(x * 100000)
    return i / 100000.0 if i % 10000 == 0 else (math.floor(i / 10000) + 1) / 10.0

def cvss31(vec):
    m = dict(p.split(":") for p in vec.split("/")[1:])
    AV = {"N": .85, "A": .62, "L": .55, "P": .2}[m["AV"]]
    AC = {"L": .77, "H": .44}[m["AC"]]
    changed = m["S"] == "C"
    PR = {"N": .85, "L": .68 if changed else .62, "H": .5 if changed else .27}[m["PR"]]
    UI = {"N": .85, "R": .62}[m["UI"]]
    cia = {"H": .56, "L": .22, "N": 0}
    iss = 1 - (1 - cia[m["C"]]) * (1 - cia[m["I"]]) * (1 - cia[m["A"]])
    imp = 7.52 * (iss - .029) - 3.25 * (iss - .02) ** 15 if changed else 6.42 * iss
    expl = 8.22 * AV * AC * PR * UI
    if imp <= 0:
        return 0.0
    return roundup(min(1.08 * (imp + expl), 10)) if changed else roundup(min(imp + expl, 10))

def md4(msg):  # pure-python MD4 for NTLM verification
    def F(x, y, z): return (x & y) | (~x & z)
    def G(x, y, z): return (x & y) | (x & z) | (y & z)
    def H(x, y, z): return x ^ y ^ z
    rol = lambda v, s: ((v << s) | (v >> (32 - s))) & 0xffffffff
    ml = len(msg) * 8
    msg += b"\x80" + b"\x00" * ((55 - len(msg)) % 64) + struct.pack("<Q", ml)
    a, b, c, dd = 0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476
    for off in range(0, len(msg), 64):
        X = struct.unpack("<16I", msg[off:off + 64])
        A, B, C, D = a, b, c, dd
        for i, s in zip(range(16), [3, 7, 11, 19] * 4):
            k = i
            A = rol((A + F(B, C, D) + X[k]) & 0xffffffff, s)
            A, B, C, D = D, A, B, C
        for i, s in zip(range(16), [3, 5, 9, 13] * 4):
            k = (i % 4) * 4 + i // 4
            A = rol((A + G(B, C, D) + X[k] + 0x5a827999) & 0xffffffff, s)
            A, B, C, D = D, A, B, C
        for i, s in zip(range(16), [3, 9, 11, 15] * 4):
            k = [0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15][i]
            A = rol((A + H(B, C, D) + X[k] + 0x6ed9eba1) & 0xffffffff, s)
            A, B, C, D = D, A, B, C
        a, b, c, dd = (a + A) & 0xffffffff, (b + B) & 0xffffffff, (c + C) & 0xffffffff, (dd + D) & 0xffffffff
    return struct.pack("<4I", a, b, c, dd).hex()

ALLOWED_IP = re.compile(r"^(192\.0\.2\.|198\.51\.100\.|203\.0\.113\.|10\.|192\.168\.|127\.0\.0\.[01]$|169\.254\.0\.0$|169\.254\.169\.254$|0\.0\.0\.0$)")


def check_constants():
    assert hashlib.md5(b"password").hexdigest() == "5f4dcc3b5aa765d61d8327deb882cf99"
    assert hashlib.sha1(b"password").hexdigest() == "5baa61e4c9b93f3f0682250b6cf8331b7ee68fd8"
    assert hashlib.sha256(b"password").hexdigest() == "5e884898da28047151d0e56f8dc6292773603d0d6aabbdd62a11ef721d1542d8"
    assert md4(b"abc") == "a448017aaf21d8525fc10ae87aa6729d"  # RFC 1320 test vector
    assert md4("password".encode("utf-16le")) == "8846f7eaee8fb117ad06bdd830b7586c"
    bc = "$2b$12$Q9ZSt8bTnBb3lr1yH5dZ8uQKX6bXAmJzA3a0nQe8V7QzM5nY1rC2e"
    assert len(bc) == 60 and re.fullmatch(r"\$2b\$12\$[./A-Za-z0-9]{53}", bc), len(bc)


def validate(examples):
    """Return a list of error strings for the example records."""
    errors = []
    for e in examples:
        text = "\n".join(m["content"] for m in e["messages"])
        for vec, score in e["_cvss"]:
            got = cvss31(vec)
            if got != score:
                errors.append(f"{e['id']}: {vec} expected {score} got {got}")
        for vec in set(re.findall(r"CVSS:3\.1/[A-Z:/]+[A-Z]", text)):
            if vec not in dict(e["_cvss"]):
                errors.append(f"{e['id']}: unverified vector {vec}")
    ids = set()
    for e in examples:
        if e["id"] in ids:
            errors.append("dup id " + e["id"])
        ids.add(e["id"])
        roles = [m["role"] for m in e["messages"]]
        if roles[0] != "system" or roles[-1] != "assistant":
            errors.append(e["id"] + " role order")
        for i, r in enumerate(roles[1:]):
            if r != ("user" if i % 2 == 0 else "assistant"):
                errors.append(e["id"] + " alternation")
        for m in e["messages"]:
            if not m["content"].strip():
                errors.append(e["id"] + " empty")
            for ip in re.findall(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])", m["content"]):
                if not ALLOWED_IP.match(ip):
                    errors.append(f"{e['id']}: non-documentation IP {ip}")
            if m["content"].count("```") % 2:
                errors.append(e["id"] + " unbalanced code fence")
    return errors
