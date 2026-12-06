"""Secret detection and scrubbing. Data must not leave the machine with credentials in it."""
from __future__ import annotations

import re
from dataclasses import dataclass

# (kind, regex). A regex with a named group "secret" masks only that group; otherwise the whole match.
PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "private-key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----", re.S
        ),
    ),
    ("private-key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA)[0-9A-Z]{16}\b")),
    (
        "aws-secret-key",
        re.compile(r"(?i)aws_?secret_?(?:access_?)?key['\"]?\s*[=:]\s*['\"]?(?P<secret>[A-Za-z0-9/+=]{40})"),
    ),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b")),
    ("gitlab-token", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}\b")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("hf-token", re.compile(r"\bhf_[A-Za-z0-9]{30,}\b")),
    ("api-key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b")),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+(?P<secret>[A-Za-z0-9_\-\.=]{20,})")),
    ("url-credentials", re.compile(r"\b[a-z][a-z0-9+.\-]*://[^\s/:@]+:(?P<secret>[^\s/@]+)@")),
    (
        "password-flag",
        re.compile(
            r"(?i)(?:(?<![\w-])--?pass(?:word)?|sshpass\s+-p)[= ]\s*(?P<secret>'[^']+'|\"[^\"]+\"|[^\s'\"-][^\s'\"]*)"
        ),
    ),
    (
        "credential-assignment",
        re.compile(
            r"(?i)(?<!:)\b(?:password|passwd|pwd|secret|api[_\-]?key|apikey|access[_\-]?token|auth[_\-]?token|token|client[_\-]?secret)"
            r"['\"]?\s*[=:]\s*['\"]?(?P<secret>[^\s'\"<>$`{}()\[\],;]{6,})"
        ),
    ),
]

# Values that are clearly placeholders, not secrets.
_PLACEHOLDER = re.compile(
    r"(?i)^(?:x{3,}|\*{3,}|\.{3,}|<.*>|\[redacted.*\]|your[_\-].*|changeme|example|password|none|null|true|false|\$\w+|\$\{.*\})$"
)


@dataclass(frozen=True)
class Finding:
    kind: str
    line: int          # 1-based
    start: int         # offset in the text
    end: int           # span of the secret value (not the whole match)

    def describe(self) -> str:
        return f"line {self.line}: possible {self.kind}"


def _spans(text: str) -> list[tuple[str, int, int]]:
    spans: list[tuple[str, int, int]] = []
    for kind, rx in PATTERNS:
        for m in rx.finditer(text):
            if "secret" in rx.groupindex:
                s, e = m.start("secret"), m.end("secret")
                if _PLACEHOLDER.match(m.group("secret").strip("'\"")):
                    continue
            else:
                s, e = m.start(), m.end()
            spans.append((kind, s, e))
    spans.sort(key=lambda t: (t[1], -t[2]))
    merged: list[tuple[str, int, int]] = []
    for kind, s, e in spans:   # drop spans inside an earlier span
        if merged and s < merged[-1][2]:
            if e > merged[-1][2]:
                merged[-1] = (merged[-1][0], merged[-1][1], e)
            continue
        merged.append((kind, s, e))
    return merged


def find_secrets(text: str) -> list[Finding]:
    """All suspected secrets. Never returns the secret value itself."""
    out = []
    for kind, s, e in _spans(text):
        out.append(Finding(kind, text.count("\n", 0, s) + 1, s, e))
    return out


def scrub(text: str) -> tuple[str, list[Finding]]:
    """Replace each secret value with [REDACTED:kind]. Deterministic."""
    spans = _spans(text)
    findings = [Finding(k, text.count("\n", 0, s) + 1, s, e) for k, s, e in spans]
    out, pos = [], 0
    for kind, s, e in spans:
        out.append(text[pos:s])
        out.append(f"[REDACTED:{kind}]")
        pos = e
    out.append(text[pos:])
    return "".join(out), findings
