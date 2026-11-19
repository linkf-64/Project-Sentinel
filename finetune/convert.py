"""Turn Markdown notes / CTF writeups into Sentinel training data (JSONL, OpenAI chat format).

    uv run python -m finetune.convert convert                 # data/raw -> finetune/data/train.jsonl + eval.jsonl
    uv run python -m finetune.convert validate FILE [FILE...] # check against finetune/schema.md
    uv run python -m finetune.convert split IN --train A --eval B

Output is deterministic: same input and config give the same bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import cfg as ftcfg
from .schema import Report, _check_args, sentinel_tools, validate_example, validate_file
from .secrets import scrub

_FENCE = re.compile(r"^(\s{0,3})(`{3,}|~{3,})\s*([\w+\-.#]*)")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
SHELL_LANGS = {"", "sh", "bash", "shell", "zsh", "console", "terminal", "cmd", "command"}
_PROMPT = re.compile(r"^(?:[└┌├─\-\s]*\$|\$)\s+")


# ------------------------------------------------------------------ markdown parsing
@dataclass
class Block:
    kind: str            # "text" | "code"
    text: str
    lang: str = ""


@dataclass
class Section:
    path: list[str]
    blocks: list[Block] = field(default_factory=list)

    @property
    def title(self) -> str:
        return " - ".join(self.path[-2:]) if len(self.path) > 1 else (self.path[-1] if self.path else "")

    def prose(self) -> str:
        return "\n".join(b.text for b in self.blocks if b.kind == "text").strip()

    def body(self) -> str:
        """Section text with fenced code kept verbatim."""
        parts = []
        for b in self.blocks:
            if b.kind == "code":
                parts.append(f"```{b.lang}\n{b.text}\n```")
            elif b.text.strip():
                parts.append(b.text.strip("\n"))
        return "\n\n".join(parts).strip()


def clean_title(s: str) -> str:
    s = re.sub(r"[`*_]", "", s).strip().rstrip(":").strip()
    return re.sub(r"^\d+[.)]\s+", "", s)


def parse_markdown(text: str, default_title: str = "") -> list[Section]:
    """Split Markdown into heading sections. Headings inside fenced code are not headings."""
    text = text.replace("\r\n", "\n")
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            text = text[end + 4:].lstrip("\n")
    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    cur = Section([default_title] if default_title else [])
    buf: list[str] = []
    fence: tuple[str, str, list[str]] | None = None  # (marker, lang, lines)

    def flush_text() -> None:
        if buf and "".join(buf).strip():
            cur.blocks.append(Block("text", "\n".join(buf).strip("\n")))
        buf.clear()

    for line in text.split("\n"):
        if fence:
            marker, lang, lines = fence
            m = _FENCE.match(line)
            if m and m.group(2)[0] == marker[0] and len(m.group(2)) >= len(marker) and not line.strip().lstrip(marker[0]):
                cur.blocks.append(Block("code", "\n".join(lines), lang))
                fence = None
            else:
                lines.append(line)
            continue
        m = _FENCE.match(line)
        if m:
            flush_text()
            fence = (m.group(2), m.group(3).lower(), [])
            continue
        h = _HEADING.match(line)
        if h:
            flush_text()
            if cur.blocks:
                sections.append(cur)
            level, title = len(h.group(1)), clean_title(h.group(2))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            cur = Section([t for _, t in stack])
            continue
        buf.append(line)
    if fence:  # unterminated fence: keep what we have
        cur.blocks.append(Block("code", "\n".join(fence[2]), fence[1]))
    flush_text()
    if cur.blocks:
        sections.append(cur)
    return sections


# ------------------------------------------------------------------ command -> tool call
_NMAP_OK = {"-T4", "-sV", "-F", "-sU", "-v", "-p-"}


def extract_commands(code: str) -> list[tuple[str, str]]:
    """Return [(task_comment, command)] from a shell code block. Output lines are ignored."""
    raw = code.split("\n")
    lines: list[str] = []
    for ln in raw:                      # join backslash continuations
        if lines and lines[-1].endswith("\\"):
            lines[-1] = lines[-1][:-1].rstrip() + " " + ln.strip()
        else:
            lines.append(ln.rstrip())
    has_prompt = any(_PROMPT.match(ln) for ln in lines)
    out: list[tuple[str, str]] = []
    comment = ""
    for ln in lines:
        s = ln.strip()
        if not s:
            comment = ""
            continue
        if s.startswith("#") and not has_prompt:
            comment = s.lstrip("#").strip()
            continue
        if has_prompt:
            if not _PROMPT.match(ln):
                continue
            s = _PROMPT.sub("", ln).strip()
        if s:
            out.append((comment, s))
        comment = ""
    return out


def _check(name: str, args: dict) -> bool:
    spec = sentinel_tools()[name]["function"]["parameters"]
    rep = Report()
    _check_args(name, args, spec, "", rep)
    return rep.ok


def _map_nmap(tokens: list[str]) -> dict | None:
    flags, ports, target = [], None, None
    i = 1
    while i < len(tokens):
        t = tokens[i]
        if t == "-p" and i + 1 < len(tokens):
            ports = tokens[i + 1]
            i += 2
            continue
        if t.startswith("-p") and t != "-p-" and len(t) > 2 and not t.startswith("-Pn"):
            ports = t[2:]
        elif t.startswith("-"):
            if t not in _NMAP_OK:
                return None
            flags.append(t)
        elif target is None:
            target = t
        else:
            return None
        i += 1
    if not target:
        return None
    fs = set(flags) - {"-T4", "-v"}
    if "-sU" in fs:
        if fs != {"-sU"} or ports:
            return None
        profile = "udp_top"
    elif "-p-" in fs:
        if fs != {"-p-", "-sV"} or ports:
            return None
        profile = "full_tcp"
    elif "-sV" in fs:
        if fs != {"-sV"}:
            return None
        profile = "service"
    elif fs <= {"-F"}:
        profile = "quick"
    else:
        return None
    args: dict[str, Any] = {"target": target}
    if ports:
        args["ports"] = ports
    if profile != "quick":
        args["profile"] = profile
    return args


def map_command(cmd: str, ccfg: dict) -> tuple[str, dict] | None:
    """Map one shell command to a Sentinel (tool_name, arguments), or None if it does not map cleanly."""
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        return None
    if tokens and tokens[0] == "sudo":
        tokens = tokens[1:]
        cmd = cmd.split(None, 1)[1] if " " in cmd else cmd
    if not tokens:
        return None
    first = tokens[0]
    special = None
    if re.search(r"[|&;<>`]|\$\(", cmd):
        special = False        # pipes etc: only the generic shell tool can run it
    elif first == "nmap":
        a = _map_nmap(tokens)
        special = ("nmap_scan", a) if a else None
    elif first == "whatweb" and len(tokens) == 2 and not tokens[1].startswith("-"):
        special = ("whatweb", {"target": tokens[1]})
    elif first == "nikto" and len(tokens) == 3 and tokens[1] in ("-h", "-host") and not tokens[2].startswith("-"):
        special = ("nikto", {"target": tokens[2]})
    elif first == "searchsploit" and len(tokens) > 1 and not any(t.startswith("-") for t in tokens[1:]):
        special = ("searchsploit", {"query": " ".join(tokens[1:])})
    elif first == "ffuf":
        opts = {}
        it = iter(tokens[1:])
        for t in it:
            if t in ("-u", "-w", "-mc"):
                opts[t] = next(it, None)
            else:
                opts = None
                break
        if opts and opts.get("-u") and opts["-u"].endswith("/FUZZ") and None not in opts.values():
            a = {"target": opts["-u"][: -len("/FUZZ")]}
            if "-w" in opts:
                a["wordlist"] = opts["-w"]
            if "-mc" in opts:
                a["match_codes"] = opts["-mc"]
            special = ("ffuf", a)
    if special:
        name, args = special
        return (name, args) if _check(name, args) else None
    if first in ("nmap", "whatweb", "nikto", "searchsploit", "ffuf") or first in ccfg.get("kali_shell_commands", []):
        return "kali_shell", {"command": cmd}
    return None


# ------------------------------------------------------------------ example building
def _pick(templates: list[str], key: str) -> str:
    return templates[int(hashlib.sha256(key.encode()).hexdigest(), 16) % len(templates)]


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    para = cut.rfind("\n\n")
    if para > limit // 2:
        cut = cut[:para]
    # never leave an open code fence
    if cut.count("```") % 2:
        cut = cut[: cut.rfind("```")].rstrip()
    return cut.rstrip()


def _tools_list(used: str, mode: str) -> list[dict]:
    reg = sentinel_tools()
    if mode == "used":
        return [reg[used]]
    return [reg[k] for k in sorted(reg)]


def convert_text(text: str, relpath: str, ccfg: dict, system: str | None = None) -> list[dict]:
    """Convert one Markdown document. Returns examples (with '_source' / '_kind' metadata keys)."""
    stem = Path(relpath).stem.replace("-", " ").replace("_", " ")
    sections = parse_markdown(text, default_title=stem)
    min_c, max_c = int(ccfg["min_section_chars"]), int(ccfg["max_section_chars"])
    qts, tts = ccfg["question_templates"], ccfg["task_templates"]
    examples: list[dict] = []
    for si, sec in enumerate(sections):
        title = sec.title
        src = f"{relpath}#{' > '.join(sec.path)}"
        prefix = [{"role": "system", "content": system}] if system else []
        # 1) heading + body -> Q&A
        body = sec.body()
        if len(sec.prose()) >= min_c or (sec.prose() and len(body) >= min_c * 2):
            q = _pick(qts, src).format(title=title)
            examples.append({"messages": prefix + [{"role": "user", "content": q},
                                                   {"role": "assistant", "content": _cut(body, max_c)}],
                             "_source": src, "_kind": "qa"})
        # 2) shell blocks -> tool calls
        for bi, blk in enumerate(sec.blocks):
            if blk.kind != "code" or blk.lang not in SHELL_LANGS:
                continue
            for ci, (comment, cmd) in enumerate(extract_commands(blk.text)):
                mapped = map_command(cmd, ccfg)
                if not mapped:
                    continue
                name, args = mapped
                task = comment or _pick(tts, f"{src}#{bi}#{ci}").format(title=title)
                call = {"id": "call_1", "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}
                examples.append({"messages": prefix + [{"role": "user", "content": task},
                                                       {"role": "assistant", "content": None, "tool_calls": [call]}],
                                 "tools": _tools_list(name, ccfg.get("tools_mode", "all")),
                                 "_source": f"{src}#code{bi}.{ci}", "_kind": "tool"})
    return examples


# ------------------------------------------------------------------ split / io
def split_examples(examples: list[dict], val_fraction: float, seed: int, by: str = "example") -> tuple[list[dict], list[dict]]:
    """Deterministic train/held-out split. Order of the inputs does not matter for membership."""
    if not 0 <= val_fraction < 1:
        raise ValueError("val_fraction must be in [0, 1)")

    def key(ex: dict) -> str:
        src = str(ex.get("_source") or json.dumps(ex["messages"], sort_keys=True, ensure_ascii=False))
        if by == "file":
            src = src.split("#", 1)[0]
        return hashlib.sha256(f"{seed}:{src}".encode()).hexdigest()

    if by == "file":
        files = sorted({key(e) for e in examples})
        n_val = min(len(files) - 1, max(1, round(len(files) * val_fraction))) if len(files) > 1 and val_fraction else 0
        held = set(files[:n_val])
        ev = [e for e in examples if key(e) in held]
        tr = [e for e in examples if key(e) not in held]
        return tr, ev
    ranked = sorted(range(len(examples)), key=lambda i: (key(examples[i]), i))
    n_val = min(len(examples) - 1, max(1, round(len(examples) * val_fraction))) if len(examples) > 1 and val_fraction else 0
    held = set(ranked[:n_val])
    return [e for i, e in enumerate(examples) if i not in held], [e for i, e in enumerate(examples) if i in held]


def dumps(ex: dict) -> str:
    return json.dumps(ex, ensure_ascii=False, separators=(", ", ": "))


def write_jsonl(path: Path, examples: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for ex in examples:
            f.write(dumps(ex) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def find_inputs(root: Path, patterns: list[str]) -> list[Path]:
    files: set[Path] = set()
    for pat in patterns:
        files.update(p for p in root.rglob(pat) if p.is_file())
    return sorted(files, key=lambda p: p.relative_to(root).as_posix())


def convert_dir(root: Path, ccfg: dict, system: str | None, secrets_mode: str = "scrub",
                log=print) -> tuple[list[dict], dict]:
    """Convert every Markdown file under root. secrets_mode: scrub | warn | fail."""
    stats = {"files": 0, "qa": 0, "tool": 0, "secrets": 0, "duplicates": 0}
    examples: list[dict] = []
    seen: set[str] = set()
    for path in find_inputs(root, ccfg["input_glob"]):
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        cleaned, findings = scrub(text)
        if findings:
            stats["secrets"] += len(findings)
            kinds = sorted({f.kind for f in findings})
            log(f"WARNING: {rel}: {len(findings)} possible secret(s) ({', '.join(kinds)}) "
                f"at line(s) {', '.join(str(f.line) for f in findings[:8])}"
                + (" - scrubbed" if secrets_mode == "scrub" else " - NOT scrubbed"))
            if secrets_mode == "fail":
                raise SystemExit(f"error: secrets found in {rel}; fix the file or use --secrets scrub")
            if secrets_mode == "scrub":
                text = cleaned
        stats["files"] += 1
        for ex in convert_text(text, rel, ccfg, system):
            sig = hashlib.sha256(json.dumps(ex["messages"][-2:], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            if sig in seen:
                stats["duplicates"] += 1
                continue
            seen.add(sig)
            stats[ex["_kind"]] += 1
            examples.append(ex)
    return examples, stats


def load_system_prompt(ccfg: dict, log=print) -> str | None:
    f = ccfg.get("system_prompt_file")
    if not f:
        return None
    p = ftcfg.resolve(f)
    if not p.is_file():
        log(f"WARNING: system prompt file {f} not found; examples get no system message")
        return None
    return p.read_text(encoding="utf-8").strip()


# ------------------------------------------------------------------ CLI
def _cmd_convert(a: argparse.Namespace, ft: dict) -> int:
    ccfg = ft["convert"]
    if a.tools_mode:
        ccfg["tools_mode"] = a.tools_mode
    root = Path(a.input) if a.input else ftcfg.resolve(ft["paths"]["raw_dir"])
    data_dir = ftcfg.resolve(ft["paths"]["data_dir"])
    out_train = Path(a.output) if a.output else data_dir / "train.jsonl"
    out_eval = Path(a.eval_output) if a.eval_output else out_train.with_name("eval.jsonl")
    if not root.is_dir():
        print(f"error: input folder {root} does not exist", file=sys.stderr)
        return 1
    mode = a.secrets or ccfg.get("secrets", "scrub")
    examples, stats = convert_dir(root, ccfg, load_system_prompt(ccfg), mode)
    if not examples:
        print(f"error: no training pairs made from {root} (put .md files there)", file=sys.stderr)
        return 1
    frac = ccfg["val_fraction"] if a.val_fraction is None else a.val_fraction
    train, held = split_examples(examples, frac, a.seed if a.seed is not None else ccfg["seed"], ccfg.get("split_by", "example"))
    rep = Report()
    for i, ex in enumerate(train + held, 1):
        validate_example(ex, rep, prefix=f"example {i}: ")
    if rep.errors and mode != "warn":
        print("error: generated data failed validation:\n  " + "\n  ".join(rep.errors[:10]), file=sys.stderr)
        return 1
    write_jsonl(out_train, train)
    write_jsonl(out_eval, held)
    print(f"files: {stats['files']}  qa: {stats['qa']}  tool: {stats['tool']}  duplicates dropped: {stats['duplicates']}  "
          f"secrets found: {stats['secrets']}")
    print(f"train: {len(train)} -> {out_train}\neval:  {len(held)} -> {out_eval}")
    if rep.errors:
        print(f"WARNING: {len(rep.errors)} validation problem(s) remain (secrets were not scrubbed). Do not upload this data.")
        return 3
    return 0


def _cmd_validate(a: argparse.Namespace, ft: dict) -> int:
    bad = 0
    for f in a.files:
        p = Path(f)
        if not p.is_file():
            print(f"{f}: file not found")
            bad += 1
            continue
        rep, n = validate_file(p)
        problems = rep.errors + (rep.warnings if a.strict else [])
        for e in rep.errors:
            print(f"{f}: ERROR {e}")
        grouped: dict[str, int] = {}
        for w in rep.warnings:   # same warning on many lines: print once with a count
            grouped[re.sub(r"^line \d+: ", "", w)] = grouped.get(re.sub(r"^line \d+: ", "", w), 0) + 1
        for w, n_w in grouped.items():
            print(f"{f}: WARNING {w}" + (f" (x{n_w})" if n_w > 1 else ""))
        print(f"{f}: {n} example(s), {len(rep.errors)} error(s), {len(rep.warnings)} warning(s) - "
              + ("INVALID" if problems else "OK"))
        bad += bool(problems)
    return 1 if bad else 0


def _cmd_split(a: argparse.Namespace, ft: dict) -> int:
    ccfg = ft["convert"]
    exs = read_jsonl(Path(a.input))
    frac = ccfg["val_fraction"] if a.val_fraction is None else a.val_fraction
    train, held = split_examples(exs, frac, a.seed if a.seed is not None else ccfg["seed"], a.by or ccfg.get("split_by", "example"))
    write_jsonl(Path(a.train), train)
    write_jsonl(Path(a.eval), held)
    print(f"train: {len(train)} -> {a.train}\neval:  {len(held)} -> {a.eval}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="finetune.convert", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="extra YAML file merged over the finetune: section")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("convert", help="Markdown folder -> train.jsonl + eval.jsonl")
    c.add_argument("--input", help="folder with .md files (default: paths.raw_dir)")
    c.add_argument("--output", help="train JSONL path (default: <data_dir>/train.jsonl)")
    c.add_argument("--eval-output", help="held-out JSONL path (default: next to --output, eval.jsonl)")
    c.add_argument("--val-fraction", type=float, help="held-out share, 0 to 0.99")
    c.add_argument("--seed", type=int)
    c.add_argument("--secrets", choices=["scrub", "warn", "fail"])
    c.add_argument("--tools-mode", choices=["all", "used"])
    c.set_defaults(fn=_cmd_convert)
    v = sub.add_parser("validate", help="check JSONL files against the schema")
    v.add_argument("files", nargs="+")
    v.add_argument("--strict", action="store_true", help="treat warnings as errors")
    v.set_defaults(fn=_cmd_validate)
    s = sub.add_parser("split", help="split one JSONL into train and held-out")
    s.add_argument("input")
    s.add_argument("--train", required=True)
    s.add_argument("--eval", required=True)
    s.add_argument("--val-fraction", type=float)
    s.add_argument("--seed", type=int)
    s.add_argument("--by", choices=["example", "file"])
    s.set_defaults(fn=_cmd_split)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    ft = ftcfg.load_ft_config(override=a.config)
    return a.fn(a, ft)


if __name__ == "__main__":
    sys.exit(main())
