"""Incremental sentence splitting and speech cleaning for streamed LLM text.

SentenceSplitter.feed(token) -> list of speakable sentences ready to synthesize.
SentenceSplitter.flush() -> whatever is left at end of stream.
split_stream(iterator) is a generator wrapper.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator

CODE_NOTICE = "I've put the command on screen."

# Abbreviations after which a period never ends a sentence.
_NEVER_END = {"e.g", "i.e", "vs", "cf", "approx", "dr", "mr", "mrs", "ms", "w/o", "viz"}
# These end a sentence only if the next word is capitalized ("The answer is no. The scan..."; "Fig. 3" does not).
_CAP_REQUIRED = {"etc", "no", "st", "al", "ca", "inc", "fig"}
_ANSI_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]")
_INVISIBLE_RE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u00ad]")

_TERM_RE = re.compile(r"[.!?]+[\"')\]*]*(?=\s)|\n")
_CLAUSE_RE = re.compile(r"[,;:\u2014\u2013](?=\s)|\s-\s")
_LIST_NUM_RE = re.compile(r"^[\s>*#|-]*\d{1,3}[.)]$")
_LAST_WORD_RE = re.compile(r"([A-Za-z][A-Za-z.]*)\.$")

SOFT_LIMIT = 200   # flush at a clause boundary once pending text is this long
HARD_LIMIT = 400   # flush at a space if no clause boundary shows up
FIRST_CLAUSE_MIN = 40  # first piece of a reply only: speak a clause early once it is this long,
                       # so a long first sentence does not hold back the first sound (0 = off)


def clean_for_speech(text: str) -> str:
    """Strip markdown and make symbols speakable. Returns '' if nothing speakable."""
    text = _INVISIBLE_RE.sub("", _ANSI_RE.sub("", text))
    lines = []
    for line in text.split("\n"):
        s = line.strip()
        if not s:
            continue
        if s.startswith("|") or s.endswith("|"):
            if re.fullmatch(r"[|\s:\-+=]+", s):
                continue
            cells = [c.strip() for c in s.strip("|").split("|") if c.strip()]
            s = ", ".join(cells)
        if re.fullmatch(r"([-*_=])\1{2,}", s.replace(" ", "")):
            continue  # horizontal rule
        s = re.sub(r"^#{1,6}\s*", "", s)
        s = re.sub(r"^(>\s*)+", "", s)
        s = re.sub(r"^[-*+\u2022]\s+", "", s)
        s = re.sub(r"^\[[ xX]\]\s+", "", s)
        lines.append(s)
    t = " ".join(lines)
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", t)          # images -> alt
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)            # links -> text
    t = re.sub(r"`+", "", t)
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    # __bold__ only when it is not a single identifier such as __init__
    t = re.sub(r"(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)",
               lambda m: m.group(0) if re.fullmatch(r"\w+", m.group(1)) else m.group(1), t)
    # *italic* only around words; glob stars such as *.txt stay
    t = re.sub(r"(?<![\w*])\*(?=[^\W_])([^*]+?)(?<=[^\W_.!?,:;)])\*(?![\w*])", r"\1", t)
    t = t.replace("**", "").replace("~~", "")
    t = re.sub(r"(?<!\w)_(?!\s)([^_]+?)(?<!\s)_(?!\w)", r"\1", t)
    # speakable symbols
    t = re.sub(r"(\d{1,3}(?:\.\d{1,3}){3})/(\d{1,2})\b", r"\1 slash \2", t)  # CIDR
    t = re.sub(r"\b(\d{1,5})/(tcp|udp)\b", r"\1 \2", t, flags=re.I)         # 80/tcp
    t = t.replace("->", " to ").replace("=>", " to ")
    t = re.sub(r"(?<=\d)%", " percent", t)
    t = re.sub(r"\s&\s", " and ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if not re.search(r"[^\W_]", t):
        return ""
    return t


class SentenceSplitter:
    def __init__(self, soft_limit: int = SOFT_LIMIT, hard_limit: int = HARD_LIMIT,
                 first_clause_min: int = FIRST_CLAUSE_MIN):
        self.soft_limit = soft_limit
        self.hard_limit = hard_limit
        self.first_clause_min = first_clause_min
        self._emitted = False
        self._buf = ""
        self._in_fence = False
        self._notice_said = False

    # -- public -----------------------------------------------------------
    def feed(self, token: str) -> list[str]:
        self._buf += token
        return self._drain(final=False)

    def flush(self) -> list[str]:
        out = self._drain(final=True)
        rest = clean_for_speech(self._buf) if not self._in_fence else ""
        self._buf = ""
        if rest:
            out.append(rest)
        return out

    # -- internals --------------------------------------------------------
    def _emit(self, raw: str, out: list[str]) -> None:
        c = clean_for_speech(raw)
        if c:
            out.append(c)
            self._emitted = True

    def _drain(self, final: bool) -> list[str]:
        out: list[str] = []
        while True:
            if self._in_fence:
                i = self._buf.find("```")
                if i < 0:
                    # keep only a possible partial closing fence
                    self._buf = self._buf[-2:] if not final else ""
                    break
                self._buf = self._buf[i + 3:]
                self._in_fence = False
                # drop remainder of the closing fence line (rare trailing chars)
                continue
            i = self._buf.find("```")
            if i >= 0:
                head, self._buf = self._buf[:i], self._buf[i + 3:]
                self._in_fence = True
                # text before the fence is a (possibly unterminated) sentence
                self._split_complete(head + "\n", out)
                if not self._notice_said:
                    self._notice_said = True
                    out.append(CODE_NOTICE)
                continue
            # hold back trailing backticks that may become a fence
            hold = len(self._buf) - len(self._buf.rstrip("`"))
            if hold and not final:
                body, tail = self._buf[:-hold], self._buf[-hold:]
                self._buf = body
                self._split_incremental(out)
                self._buf += tail
            else:
                self._split_incremental(out)
            break
        return out

    def _split_complete(self, text: str, out: list[str]) -> None:
        saved, self._buf = self._buf, text
        self._split_incremental(out)
        rest, self._buf = self._buf, saved
        self._emit(rest, out)

    def _split_incremental(self, out: list[str]) -> None:
        start = 0
        buf = self._buf
        pos = 0
        while True:
            m = _TERM_RE.search(buf, pos)
            if not m:
                break
            end = m.end()
            cand = buf[start:end]
            if m.group() != "\n":
                # need the following char to be present (lookahead ensures whitespace)
                nxt = buf[end:].lstrip()
                if "\n" in buf[end:len(buf) - len(nxt)]:
                    # a line break right after the terminator decides it at once (the agent loop sends
                    # "\n" before a tool call so the announcement is spoken while the tool runs)
                    if _LIST_NUM_RE.match(cand.strip()):
                        pos = end
                        continue
                elif not nxt:
                    break  # undecided until more text arrives
                elif self._is_false_boundary(cand, nxt):
                    pos = end
                    continue
            elif _LIST_NUM_RE.match(cand.strip()):
                pos = end
                continue
            self._emit(cand, out)
            start = pos = end
        pending = buf[start:]
        # first piece of the reply only (when necessary): a long first sentence is spoken from its
        # first clause boundary after first_clause_min characters, so the first sound comes sooner
        if not self._emitted and self.first_clause_min and len(pending) > self.first_clause_min:
            for cm in _CLAUSE_RE.finditer(pending):
                if cm.end() >= self.first_clause_min and pending[cm.end():].strip():
                    self._emit(pending[:cm.end()], out)
                    pending = pending[cm.end():]
                    start = len(buf) - len(pending)
                    break
        # long run without terminal punctuation: flush at a clause boundary
        while len(pending) >= self.soft_limit:
            cut = None
            for cm in _CLAUSE_RE.finditer(pending):
                if cm.end() >= self.soft_limit:
                    cut = cm.end()
                    break
            if cut is None and len(pending) >= self.hard_limit:
                cut = pending.rfind(" ", 0, self.hard_limit) + 1 or self.hard_limit
            if cut is None:
                break
            self._emit(pending[:cut], out)
            pending = pending[cut:]
            start = len(buf) - len(pending)
        self._buf = buf[start:]

    @staticmethod
    def _is_false_boundary(cand: str, nxt: str) -> bool:
        s = cand.rstrip("\"')]*").rstrip()
        if not s.endswith("."):
            return False  # ! and ? are real boundaries
        if s.endswith(".."):
            return True
        if _LIST_NUM_RE.match(s.strip()):
            return True
        m = _LAST_WORD_RE.search(s)
        if m:
            w = m.group(1).lower()
            if w in _NEVER_END:
                return True
            if w in _CAP_REQUIRED:
                return not nxt[0].isupper()
        # single-letter initial, e.g. "J. Smith"
        if re.search(r"(?:^|\s)[A-Z]\.$", s) and nxt[0].isupper():
            return True
        return False


def split_stream(tokens: Iterable[str]) -> Iterator[str]:
    sp = SentenceSplitter()
    for tok in tokens:
        yield from sp.feed(tok)
    yield from sp.flush()


def split_text(text: str) -> list[str]:
    return list(split_stream([text]))
