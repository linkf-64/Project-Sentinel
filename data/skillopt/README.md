# SkillOpt question set

`questions.jsonl`: test questions for tuning `agent/skills/` with SkillOpt.
Every line has `"source": "claude-written, user style"`. Claude wrote them on 2026-11-27,
in the style of the user's own messages. They are NOT real chat history and NOT
fine-tune data. Do not add them to `finetune/` or `DATASET/`.

Fields: `q` (question), `mode` (regular | kali), `facts` (what a correct answer
must contain; the scorer checks these), `tool` (optional, the tool that should run).

Kali questions that scan lab targets need the lab running (see docs/HANDOVER.md section 8).
