"""Ask the optimizer model (Claude through SkillOpt's claude_chat backend) which facts each answer contains."""
from __future__ import annotations

import json
import re

SYSTEM = (
    "You grade answers from a local assistant. For each item, decide for every listed fact whether the "
    "answer states it or clearly means it (other words are fine; a correct equivalent counts). "
    "A fact about behaviour (for example 'says it was blocked') counts if the answer does it. "
    "Reply with ONLY a JSON object: {\"<id>\": [true/false per fact, in order], ...}. No other text."
)


def build_user(items: list[dict], answers: dict[str, str]) -> str:
    rows = [{"id": it["id"], "question": it["q"], "facts": it["facts"],
             "answer": (answers.get(it["id"]) or "")[:4000]} for it in items]
    return json.dumps(rows, ensure_ascii=False, indent=1)


def parse(text: str, items: list[dict]) -> dict[str, list[bool]]:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise ValueError(f"judge reply has no JSON object: {text[:200]!r}")
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        from json_repair import repair_json
        data = json.loads(repair_json(m.group(0)))
    out = {}
    for it in items:
        v = data.get(it["id"])
        if not isinstance(v, list):
            raise ValueError(f"judge reply has no list for {it['id']}")
        out[it["id"]] = [bool(x) for x in v][: len(it["facts"])] + [False] * max(0, len(it["facts"]) - len(v))
    return out


def judge(items: list[dict], answers: dict[str, str], chat=None) -> dict[str, list[bool]]:
    if chat is None:
        from skillopt.model import chat_optimizer as chat
    last = None
    for _ in range(3):
        text, _usage = chat(system=SYSTEM, user=build_user(items, answers), max_completion_tokens=4000,
                            stage="judge")
        try:
            return parse(text, items)
        except ValueError as e:
            last = e
    raise RuntimeError(f"judge failed 3 times: {last}")
