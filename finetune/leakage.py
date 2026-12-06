"""Group-aware train/eval split and train/eval leakage check.

Why: rows made from the same template (for example "Run a quick port scan on <host>.") must not sit on both
sides of the split, or the eval score is too optimistic.

Group key (see `group_key`):
  1. `_family` field, if a generator set one.
  2. Else the prompt skeleton: lowercase user text, with hostnames, IPs, URLs, quoted strings and numbers
     replaced by placeholders.
Groups are also merged when two prompts are near duplicates (Jaccard >= `threshold` on word 3-grams), so a
reworded copy stays on the same side.

Leakage check (`find_leaks`): an eval row leaks if it has an identical skeleton, or Jaccard >= threshold on
word 3-grams, with any train row. It uses skeleton buckets plus MinHash banding, then confirms with exact
Jaccard. It is fast (well under 1 s for a few thousand rows).
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable

import numpy as np

THRESHOLD = 0.8
_NPERM, _BANDS = 64, 16  # 16 bands x 4 rows: a pair at Jaccard 0.8 is found with p > 0.999

_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://\S+")
_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?(?::\d+)?\b")
_HOST = re.compile(r"\b(?:[a-z0-9][a-z0-9-]*\.)+[a-z][a-z0-9-]*\b(?::\d+)?")
_QUOTED = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'|`[^`\n]*`")
_NUM = re.compile(r"\b\d+\b")
_WS = re.compile(r"\s+")


def user_text(ex: dict) -> str:
    return "\n".join((m.get("content") or "") for m in ex.get("messages", []) if m.get("role") == "user")


def full_text(ex: dict) -> str:
    """All non-system content plus tool calls.

    Catches rows whose prompts differ but whose whole exchange is the same."""
    parts = []
    for m in ex.get("messages", []):
        if m.get("role") == "system":
            continue
        parts.append(m.get("content") or "")
        for c in m.get("tool_calls") or []:
            f = c.get("function", {})
            parts.append(f"{f.get('name', '')} {f.get('arguments', '')}")
    return "\n".join(parts)


def skeleton(text: str) -> str:
    """Normalized prompt skeleton: placeholders for URLs, IPs, hostnames, quoted strings and numbers."""
    s = text.lower()
    s = _QUOTED.sub(" <q> ", s)
    s = _URL.sub(" <url> ", s)
    s = _IP.sub(" <ip> ", s)
    s = _HOST.sub(" <host> ", s)
    s = _NUM.sub(" <n> ", s)
    s = re.sub(r"[^\w<>]+", " ", s)
    return _WS.sub(" ", s).strip()


def group_key(ex: dict) -> str:
    fam = ex.get("_family")
    return f"family:{fam}" if fam else "skel:" + skeleton(user_text(ex))


def shingles(text: str, n: int = 3) -> frozenset:
    words = text.lower().split()
    if len(words) < n:
        return frozenset([" ".join(words)])
    return frozenset(" ".join(words[i:i + n]) for i in range(len(words) - n + 1))


def jaccard(a: frozenset, b: frozenset) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


_MASK = (1 << 64) - 1
_A = [(_h_seed * 0x9E3779B97F4A7C15 + 0xD1B54A32D192ED03) & _MASK | 1 for _h_seed in range(1, _NPERM + 1)]
_B = [(_h_seed * 0xC2B2AE3D27D4EB4F + 0x165667B19E3779F9) & _MASK for _h_seed in range(1, _NPERM + 1)]


def _h(s: str) -> int:
    return int.from_bytes(hashlib.blake2b(s.encode(), digest_size=8).digest(), "little")


def _minhash(sh: frozenset) -> list[int]:
    if not sh:
        return [0] * _NPERM
    base = np.fromiter((_h(s) for s in sh), dtype=np.uint64, count=len(sh))
    with np.errstate(over="ignore"):
        mixed = base[:, None] * np.array(_A, dtype=np.uint64)[None, :] + np.array(_B, dtype=np.uint64)[None, :]
    return mixed.min(axis=0).tolist()


def _candidates(shs: list[frozenset]) -> set[tuple[int, int]]:
    """Index pairs that share at least one MinHash band."""
    rows_per = _NPERM // _BANDS
    buckets: dict[tuple, list[int]] = defaultdict(list)
    for i, sh in enumerate(shs):
        sig = _minhash(sh)
        for b in range(_BANDS):
            buckets[(b, tuple(sig[b * rows_per:(b + 1) * rows_per]))].append(i)
    pairs: set[tuple[int, int]] = set()
    for idx in buckets.values():
        for x in range(len(idx)):
            for y in range(x + 1, len(idx)):
                pairs.add((idx[x], idx[y]))
    return pairs


def near_duplicate_pairs(texts: list[str], threshold: float = THRESHOLD) -> list[tuple[int, int, float]]:
    shs = [shingles(t) for t in texts]
    out = []
    for i, j in sorted(_candidates(shs)):
        s = jaccard(shs[i], shs[j])
        if s >= threshold:
            out.append((i, j, s))
    return out


# ------------------------------------------------------------------ leakage check
def find_leaks(train: list[dict], evals: list[dict], threshold: float = THRESHOLD) -> list[dict]:
    """Eval rows that match a train row by skeleton, or by Jaccard on word 3-grams.

    Jaccard is measured on the user prompt and on the whole exchange (`full_text`).
    Returns dicts: {"eval_index", "train_index", "reason", "jaccard"}; one per leaking eval row (best match).
    """
    t_txt, e_txt = [user_text(x) for x in train], [user_text(x) for x in evals]
    by_skel: dict[str, int] = {}
    for i, t in enumerate(t_txt):
        by_skel.setdefault(skeleton(t), i)
    leaks: dict[int, dict] = {}
    for ei, t in enumerate(e_txt):
        ti = by_skel.get(skeleton(t))
        if ti is not None:
            leaks[ei] = {"eval_index": ei, "train_index": ti, "reason": "skeleton",
                         "jaccard": jaccard(shingles(t), shingles(t_txt[ti]))}
    n_t = len(train)
    for reason, view in (("jaccard(prompt)", user_text), ("jaccard(exchange)", full_text)):
        shs = [shingles(view(x)) for x in train + evals]
        for i, j in sorted(_candidates(shs)):
            if (i < n_t) == (j < n_t):
                continue
            ti, ej = (i, j - n_t) if i < n_t else (j, i - n_t)
            sim = jaccard(shs[ti], shs[n_t + ej])
            if sim >= threshold and (
                ej not in leaks or leaks[ej]["reason"] != "skeleton" and sim > leaks[ej]["jaccard"]
            ):
                leaks[ej] = {"eval_index": ej, "train_index": ti, "reason": reason, "jaccard": sim}
    return [leaks[k] for k in sorted(leaks)]


def format_leaks(leaks: list[dict], train: list[dict], evals: list[dict], limit: int = 10) -> str:
    lines = []
    for lk in leaks[:limit]:
        e, t = (
            user_text(evals[lk["eval_index"]]).strip().replace("\n", " "),
            user_text(train[lk["train_index"]]).strip().replace("\n", " "),
        )
        lines.append(f"  [{lk['reason']}, jaccard {lk['jaccard']:.2f}]\n    eval : {e[:110]}\n    train: {t[:110]}")
    if len(leaks) > limit:
        lines.append(f"  ... and {len(leaks) - limit} more")
    return "\n".join(lines)


# ------------------------------------------------------------------ group-aware split
class _UF:
    def __init__(self, n: int):
        self.p = list(range(n))

    def find(self, x: int) -> int:
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def build_groups(rows: list[dict], threshold: float = THRESHOLD) -> list[list[int]]:
    """Index groups: same family/skeleton, or near-duplicate prompts, end up in one group."""
    uf = _UF(len(rows))
    first: dict[str, int] = {}
    for i, ex in enumerate(rows):
        k = group_key(ex)
        if k in first:
            uf.union(first[k], i)
        else:
            first[k] = i
    for view in (user_text, full_text):
        for i, j, _ in near_duplicate_pairs([view(x) for x in rows], threshold):
            uf.union(i, j)
    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(len(rows)):
        groups[uf.find(i)].append(i)
    return list(groups.values())


def group_split(rows: list[dict], stratum: Callable[[dict], str], share: Callable[[str], float] | float,
                seed: int = 0, threshold: float = THRESHOLD) -> tuple[list[dict], list[dict]]:
    """Deterministic split where every group lands wholly in train or wholly in eval.

    Each stratum (for example the data source) gets about share * size rows in eval. Groups are taken in a
    seeded hash order, so the result does not depend on input order. A group joins eval if that keeps the
    stratum within its target (a group may overshoot by at most half its size, so big families can still go).
    """
    share_of = share if callable(share) else (lambda _s, v=share: v)
    groups = build_groups(rows, threshold)
    # a group with rows from several strata counts for its most common stratum
    info = []
    for g in groups:
        st = Counter(stratum(rows[i]) for i in g).most_common(1)[0][0]
        key = min(group_key(rows[i]) + "\0" + user_text(rows[i]) for i in g)
        order = hashlib.sha256(f"{seed}\0{key}".encode()).hexdigest()
        info.append((st, order, g))
    totals = Counter()
    for st, _o, g in info:
        totals[st] += len(g)
    target = {st: round(share_of(st) * n) for st, n in totals.items()}
    taken: Counter = Counter()
    eval_idx: set[int] = set()
    for st, _o, g in sorted(info, key=lambda t: (t[0], t[1])):
        if taken[st] >= target[st]:
            continue
        if taken[st] + len(g) > target[st] + len(g) // 2:
            continue
        taken[st] += len(g)
        eval_idx.update(g)
    train = [r for i, r in enumerate(rows) if i not in eval_idx]
    ev = [r for i, r in enumerate(rows) if i in eval_idx]
    return train, ev


def source_label(ex: dict) -> str:
    s = ex.get("_source", "?")
    return "sentinel-v2/" + ex.get("_kind", "") if s.startswith("sentinel-v2") else s.split("/")[0]


def iter_texts(rows: Iterable[dict]) -> list[str]:
    return [user_text(r) for r in rows]
