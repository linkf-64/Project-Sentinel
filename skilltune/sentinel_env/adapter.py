"""SkillOpt environment for Sentinel: the target is Sentinel's real agent (model + tools + system prompt).

SkillOpt changes only the skill text. Rollouts run scripts/skill_rollout.py in Sentinel's own venv;
the model weights and Ollama files are never touched.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

from skillopt.datasets.base import SplitDataLoader
from skillopt.envs.base import EnvAdapter
from skillopt.envs.task_output import confined_task_output_dir

from sentinel_env.judge import judge
from sentinel_env.scoring import score

SENTINEL_ROOT = Path(__file__).resolve().parents[2]


class SentinelLoader(SplitDataLoader):
    def load_split_items(self, split_path: str) -> list[dict]:
        items = []
        for line in (Path(split_path) / "items.jsonl").read_text().splitlines():
            if line.strip():
                d = json.loads(line)
                d["question"] = d["q"]
                d["task_type"] = f"{d['mode']}-{'tool' if d.get('tool') else 'direct'}"
                items.append(d)
        return items


class SentinelAdapter(EnvAdapter):
    def __init__(self, split_dir: str = "", data_path: str = "", split_mode: str = "split_dir",
                 split_ratio: str = "2:1:1", split_seed: int = 42, split_output_dir: str = "",
                 analyst_workers: int = 2, failure_only: bool = False, minibatch_size: int = 6,
                 edit_budget: int = 3, seed: int = 42, limit: int = 0,
                 sentinel_model: str = "", sentinel_root: str = "", rollout_timeout: int = 3600) -> None:
        if not sentinel_model:
            raise ValueError("env.sentinel_model is required (an Ollama model name)")
        self.analyst_workers = analyst_workers
        self.failure_only = failure_only
        self.minibatch_size = minibatch_size
        self.edit_budget = edit_budget
        self.sentinel_model = sentinel_model
        self.root = Path(sentinel_root) if sentinel_root else SENTINEL_ROOT
        self.rollout_timeout = int(rollout_timeout)
        self.dataloader = SentinelLoader(split_dir=split_dir, data_path=data_path, split_mode=split_mode,
                                         split_ratio=split_ratio, split_seed=split_seed,
                                         split_output_dir=split_output_dir, seed=seed, limit=limit)

    def setup(self, cfg: dict) -> None:
        super().setup(cfg)
        self.dataloader.setup(cfg)

    def get_dataloader(self):
        return self.dataloader

    def build_env_from_batch(self, batch, **kwargs):
        return list(batch.payload or [])

    def build_train_env(self, batch_size: int, seed: int, **kwargs):
        return self.build_env_from_batch(self.dataloader.build_train_batch(batch_size=batch_size, seed=seed, **kwargs))

    def build_eval_env(self, env_num: int, split: str, seed: int, **kwargs):
        return self.build_env_from_batch(
            self.dataloader.build_eval_batch(env_num=env_num, split=split, seed=seed, **kwargs))

    def build_reference_text(self, item: dict) -> str:
        tool = f"\nExpected tool: {item['tool']}" if item.get("tool") else "\nNo tool needed."
        return "Facts a correct answer must contain: " + "; ".join(item.get("facts") or []) + tool

    def run_sentinel(self, items: list[dict], skill_content: str, out_dir: str) -> list[dict]:
        job = {"model": self.sentinel_model, "skill": skill_content,
               "items": [{"id": i["id"], "q": i["q"], "mode": i["mode"]} for i in items]}
        with tempfile.TemporaryDirectory() as td:
            jp, rp = Path(td, "job.json"), Path(td, "res.json")
            jp.write_text(json.dumps(job))
            with open(Path(out_dir, "sentinel_rollout.log"), "a") as log:
                subprocess.run([str(self.root / ".venv/bin/python"), str(self.root / "scripts/skill_rollout.py"),
                                str(jp), str(rp)], cwd=self.root, check=True, stderr=log, stdout=log,
                               timeout=self.rollout_timeout)
            return json.loads(rp.read_text())

    def rollout(self, env_manager, skill_content: str, out_dir: str, **kwargs) -> list[dict]:
        items: list[dict] = env_manager
        os.makedirs(out_dir, exist_ok=True)
        res = {r["id"]: r for r in self.run_sentinel(items, skill_content, out_dir)}
        facts = judge(items, {k: v["answer"] for k, v in res.items()})
        out = []
        for it in items:
            r = res[it["id"]]
            sc = score(it, r, facts[it["id"]])
            d = confined_task_output_dir(out_dir, it["id"], map_unsafe=True)
            os.makedirs(d, exist_ok=True)
            convo = [m for m in r["messages"] if m.get("content") or m.get("tool_calls")]
            convo.append({"role": "user", "content": f"[grader] {sc['reason']} (time {r['seconds']}s)"})
            Path(d, "conversation.json").write_text(json.dumps(convo, ensure_ascii=False, indent=1))
            out.append({"id": it["id"], "hard": sc["hard"], "soft": sc["soft"], "predicted_answer": r["answer"],
                        "question": it["q"], "task_description": it["q"], "task_type": it["task_type"],
                        "ground_truth": "; ".join(it["facts"]), "reference_text": self.build_reference_text(it),
                        "fail_reason": sc["reason"], "seconds": r["seconds"], "tools": r["tools"],
                        "target_system_prompt": skill_content, "target_user_prompt": it["q"], "n_turns": 1})
        Path(out_dir, "rollouts.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
        return out

    def get_task_types(self) -> list[str]:
        seen = []
        for it in self.dataloader.train_items + self.dataloader.val_items + self.dataloader.test_items:
            if it["task_type"] not in seen:
                seen.append(it["task_type"])
        return seen or ["regular-direct"]
