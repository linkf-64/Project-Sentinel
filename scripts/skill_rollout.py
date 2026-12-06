"""Run Sentinel's real agent on a list of test questions with a candidate skill text (for SkillOpt).

Called by the SkillOpt adapter (skilltune/sentinel_env/), from Sentinel's own venv:

    .venv/bin/python scripts/skill_rollout.py job.json result.json

job.json: {"model": "sentinel-ft-heretic", "skill": "<skill text>",
           "items": [{"id": "...", "q": "...", "mode": "regular|kali"}, ...]}
result.json: [{"id", "answer", "seconds", "tools": [names], "messages": [...], "error"}, ...]

Only the skill text changes. The model, its weights and the Ollama files are never touched.
Actions that need confirmation (destructive, out of scope, exploit) are always declined
(confirmer None), so a test run can never do them.
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.session import Session  # noqa: E402
from core.config import load_config  # noqa: E402
from memory.history import History  # noqa: E402


def tools_called(messages: list[dict]) -> list[str]:
    names = []
    for m in messages:
        for tc in m.get("tool_calls") or []:
            names.append(tc.get("function", {}).get("name", ""))
        if m.get("role") == "user" and str(m.get("content", "")).startswith("Tool result for "):
            names.append(m["content"].split("Tool result for ", 1)[1].split(":", 1)[0])  # json_fallback
    return [n for n in names if n]


def main(job_path: str, out_path: str) -> None:
    job = json.loads(Path(job_path).read_text())
    base = load_config()
    base["llm"]["model"] = job["model"]
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write(job["skill"])
        skill_file = f.name
    q = base["agent"].setdefault("quick", {})
    q.update({"enabled": True, "prompt_file": skill_file, "model_prompt_files": {}})
    hist = History(":memory:")
    sessions: dict[str, Session] = {}
    results = []
    for item in job["items"]:
        mode = item.get("mode") or "regular"
        if mode not in sessions:
            cfg = copy.deepcopy(base)
            cfg["agent"]["mode"] = mode
            sessions[mode] = Session(cfg, None, hist, None)
            sessions[mode].agent.run("Say OK.", lambda _: None)  # warm the model and the prompt cache
        s = sessions[mode]
        s.agent.messages = []
        t = time.monotonic()
        err = None
        try:
            answer = s.agent.run(item["q"], lambda _: None)
        except Exception as e:  # model server down etc.: score 0, keep going
            answer, err = "", f"{type(e).__name__}: {e}"
        dt = time.monotonic() - t
        msgs = [s.agent.system, *s.agent.messages]
        results.append({"id": item["id"], "answer": answer, "seconds": round(dt, 2),
                        "tools": tools_called(s.agent.messages), "messages": msgs, "error": err})
        print(f"{item['id']}: {dt:5.1f}s tools={results[-1]['tools']}", file=sys.stderr, flush=True)
    Path(out_path).write_text(json.dumps(results, ensure_ascii=False, indent=1))
    Path(skill_file).unlink(missing_ok=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
