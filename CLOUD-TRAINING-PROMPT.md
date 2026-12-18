# Prompt for Claude Code: train Sentinel on a cloud GPU

## Before you start (on the Runpod website)

1. Add **10 USD** of credit, and no more.
2. On the **Billing** page, make sure that **auto-pay** (automatic top-up) is **off**.
3. On the **Settings** page, under **SSH Public Keys**, paste the content of `~/.ssh/id_ed25519.pub` and save.

Claude does not get access to your Runpod account. You start and terminate the pod yourself.

## Start Claude Code in this folder

Open a terminal and run:

```sh
cd ~/"Desktop/Projects/Project Sentinel/Sentinel"
~/.local/share/zed/external_agents/registry/claude-acp/v_0.109.1_111a86c09146e1c0_d6117a385ab98893/claude
```

(Or open this folder in Zed and use its Claude agent panel.)

Then copy everything in the box below and paste it into Claude.

```
You are helping me train the Sentinel model on a rented Runpod GPU.
The project is in this folder: ~/Desktop/Projects/Project Sentinel/Sentinel

Budget and access:
- I have 10 USD of Runpod credit, with auto-pay off. Keep the total under 10 USD.
- You do NOT have access to my Runpod account. I start and terminate the pod
  myself on the website. You work only over SSH, with my key ~/.ssh/id_ed25519.

Context you need:
- The training data is ready and validated (754 rows):
    finetune/data/train.jsonl (672 rows) and finetune/data/eval.jsonl (82 rows).
  It includes 37 multi-step examples from real lab scans (user -> tool call -> real
  tool result -> short spoken summary). finetune/data/final/MANIFEST.md lists all sources.
- Checked with the real 9B tokenizer: 701 training samples, 124,323 trainable
  tokens, only 2 rows over the 4096-token limit.
- The upload archive already exists: ~/Desktop/Projects/Project Sentinel/Sentinel/sentinel-train.tgz
  (code + config + data, about 460 KB).
- The cloud steps are in finetune/cloud/README.md and START-TRAINING.md.
- Base model: huihui-ai/Huihui-Qwen3.5-9B-abliterated (Apache-2.0).
  Fallback if it is not available: Qwen/Qwen3.5-9B.
- Training method: LoRA in bf16 (NOT QLoRA) on a 48 GB GPU, 3 epochs.
  The settings file is finetune/cloud/lora-48gb.yaml (load_in_4bit: false,
  batch 2 x grad_accum 8). Export: GGUF Q4_K_M, the same size as with QLoRA.
- Expected time: 2-3.5 hours in total (model download about 18 GB, training,
  export). Expected cost: about 1-2 USD at about 0.33-0.49 USD per hour.

Do these steps with me:

1. Tell me how to start a 48 GB pod on Runpod Community Cloud
   (https://www.runpod.io/console/pods), with a Runpod PyTorch template
   (CUDA 12.8 or newer), 100 GB disk and SSH on. GPU choice:
     | GPU        | VRAM  | USD/hour   | Time    | Total     | Use                         |
     | RTX A6000  | 48 GB | 0.33-0.49  | 2-3.5 h | 1-2 USD   | FIRST CHOICE (best value)   |
     | A40        | 48 GB | 0.40-0.44  | 2-3.5 h | 1-2 USD   | If no A6000 is free         |
     | L40S       | 48 GB | 0.79-0.86  | 1-2 h   | 1-2 USD   | Only if I want it faster    |
     | RTX 4090   | 24 GB | -          | -       | -         | DO NOT USE: LoRA won't fit  |
   All three 48 GB cards give the same model quality; only the speed changes.
   Prices change: tell me to check the price on the Deploy page.
   Wait while I start it.

2. Ask me for the line under "SSH over exposed TCP" (host, port, user).
   Test the connection with a harmless command (nvidia-smi). Make sure the GPU
   has about 48 GB (49140 MiB or near). If not, tell me to terminate the pod.

3. Upload the archive over scp:
   scp -P <port> -i ~/.ssh/id_ed25519 ~/"Desktop/Projects/Project Sentinel/Sentinel"/sentinel-train.tgz <user>@<host>:/workspace/

4. Over SSH on the pod: extract it, check the row counts, then start the training
   inside tmux or nohup, so it continues if the SSH connection drops.
   Use SKIP_CONVERT=1 so it does not overwrite my data, and TRAIN_CONFIG for LoRA:
     cd /workspace && tar xzf sentinel-train.tgz
     wc -l finetune/data/train.jsonl finetune/data/eval.jsonl   # expect 672 and 82
     TRAIN_CONFIG=finetune/cloud/lora-48gb.yaml SKIP_CONVERT=1 bash finetune/cloud/run_cloud.sh
   If it runs out of GPU memory, set batch_size 1 and grad_accum 16 in
   finetune/cloud/lora-48gb.yaml and run the train step again.
   Watch the log. Tell me the progress and the time used so far.
   If a step fails, show me the error and the fix. Do not restart from zero
   unless I say so.

5. When it finishes, download the result to my laptop:
   mkdir -p ~/"Desktop/Projects/Project Sentinel/Sentinel"/finetune/outputs/cuda
   scp -P <port> -i ~/.ssh/id_ed25519 -r <user>@<host>:/workspace/finetune/outputs/cuda/gguf \
       ~/"Desktop/Projects/Project Sentinel/Sentinel"/finetune/outputs/cuda/

6. Confirm the GGUF file is on my laptop and is not empty (about 5-6 GB).

7. THEN tell me to click Stop AND Terminate on the pod in the Runpod console,
   so the charges stop. Do not let me skip this. Tell me the cost so far.

8. On my laptop, create the Ollama model and compare it with the base model:
     cd ~/"Desktop/Projects/Project Sentinel/Sentinel"
     uv sync --group finetune
     ollama create sentinel-ft -f finetune/outputs/cuda/gguf/Modelfile
     uv run python -m finetune.promote --backend cuda
   Report whether the tuned model is better or worse, and whether it changed
   llm.model in config.yaml.

Rules:
- Never upload anything except sentinel-train.tgz.
- Keep my data and targets private; do not send them anywhere but my pod.
- Write your replies to me in ASD-STE100 Simplified Technical English.
```

## Notes

- If the credit gets to 0 USD, Runpod stops the pod. With auto-pay off, your card is not charged again.
- After training, copy the GGUF and Modelfile to `~/projects/sentinel/finetune/outputs/cuda/gguf/` too, if you want to use the model from the main project.
