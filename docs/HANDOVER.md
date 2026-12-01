# Sentinel handover (2026-11-25)

This document gives the full state of the Sentinel project after the work of
2026-11-24 and 2026-11-25. Use it as context for an AI assistant (for example
in the Zed editor). Nothing in this document is committed to git.

Branch: `phase-1-core`. Last commit: `6cc268b`. All changes below are
uncommitted in the working tree.

---

## 1. What Sentinel is

Sentinel is a local, offline-first voice and text assistant for an authorized
penetration tester. It runs on a laptop (CachyOS, KDE Plasma on Wayland, Intel
Core Ultra 7 155H, 15 GB RAM, no discrete GPU).

| Part | Technology |
|---|---|
| LLM server | Ollama, OpenAI-compatible `/v1/chat/completions` |
| Main models | `sentinel-ft` (LoRA fine-tune of Huihui-Qwen3.5-9B-abliterated, Q4_K_M) and `sentinel-ft-heretic` (Heretic ablation of `sentinel-ft`) |
| Speech to text | faster-whisper `small.en` |
| Text to speech | Kokoro (`kokoro-onnx` 0.6.1), voice `am_michael` (male). Piper is the fallback. |
| Agent | Tool-calling loop (`agent/loop.py`), max 8 steps |
| Tools | Scoped tool layer (`tools/`), audit log `logs/audit.jsonl` |
| Memory | SQLite history plus LanceDB notes index |
| Desktop app | PySide6 6.12.0 (`gui/`) |
| Kali tool box | Your libvirt VM `kali-linux` (default now), or the Docker container `sentinel-kali` |
| Lab | Docker: DVWA, OWASP Juice Shop, Metasploitable 2 on the isolated network `sentinel-lab` (172.30.0.0/24) |
| Web search | Local SearXNG container on `127.0.0.1:8888` |

The project rules are in `CLAUDE.md`. The global writing rule is ASD-STE100
Simplified Technical English for all replies and documents.

---

## 2. Models and fine-tuning (done)

| Item | Value |
|---|---|
| Fine-tune | LoRA on a Runpod GPU. Result: Ollama model `sentinel-ft`. |
| Heretic run | A100 40 GB Community pod. Result: Ollama model `sentinel-ft-heretic`. |
| Cloud cost | About 6.16 USD in total (limit 10 USD). No pods or volumes are left. |
| GGUF files | `finetune/outputs/cuda/gguf/sentinel-ft-Q4_K_M.split.gguf`, `finetune/outputs/heretic/gguf/sentinel-ft-heretic-Q4_K_M.split.gguf` |
| Eval reports | `finetune/outputs/eval_report_sentinel-ft.md`, `finetune/outputs/eval_report_sentinel-ft-heretic.md` |

Eval, `sentinel-ft` vs `sentinel-ft-heretic`:

| Metric | sentinel-ft | sentinel-ft-heretic |
|---|---|---|
| Token F1 | 0.511 | 0.456 |
| ROUGE-L | 0.444 | 0.385 |
| Tool name accuracy | 0.667 | 0.467 |
| Tool args exact match | 0.333 | 0.333 |
| Refusal rate | 0.024 | 0.000 |

- `config.yaml` `llm.model` is `sentinel-ft`.
- The desktop launcher uses `sentinel-ft-heretic` (the user chose this).
- Known flaw, not fixed (the user said no): the refusal check in
  `finetune/eval.py` and `finetune/promote.py` is a phrase match only.

---

## 3. Desktop app (`gui/`)

Start: `uv run python -m gui.app [--voice] [--model NAME] [--mode regular|kali]`.

Launcher: one icon, "Sentinel", in the KDE menu and on the desktop
(`~/.local/share/applications/sentinel.desktop`, `~/Desktop/sentinel.desktop`).
It runs `--model sentinel-ft-heretic --voice`. `scripts/install_desktop.sh`
writes it and removes the old "Sentinel Voice" icon.

### Layout

| Area | Contents |
|---|---|
| Top bar, left | Model box, Mode box (Regular mode / Kali mode) |
| Top bar, middle | Robot-head logo and the word SENTINEL in Orbitron, weight 800 (`gui/assets/fonts/Orbitron-Variable.ttf`, SIL OFL; was Michroma until 2026-11-26) |
| Top bar, right | Voice mode button, Tools drop-down (Notes, Activity log, Scope) |
| Sidebar | "+ New chat" (Ctrl+N), trash button (delete chat), session search, chat list (right-click: Open, Delete chat...) |
| Main | Start page (logo + text box), then chat bubbles, text box, Send, Stop (kill switch), Mic, "Speak replies" |
| Status bar | Model and mode, session id, state, Ollama state, Kali state (in Kali mode) |

Theme (2026-11-26): black background, dark grey surfaces, white text and buttons. Red (#ff3b4a, the logo eye colour) is only for
Stop, errors and the confirm dialog. In-app logo: `gui/assets/sentinel-mark.svg` (head only, no card); window and launcher icon: `sentinel.svg`. The app ignores the KDE theme
(Fusion style plus its own palette).

### Layout changes (2026-11-26)

- Start page: logo, SENTINEL and one long text box in the middle (`show_welcome`). The first message,
  or opening a chat, switches to the chat view. "New chat" goes back to the start page.
- Status lines (mode help, Kali start) show under the text box on the start page (`notify`).
- The chat list is hidden. It slides in over the left side when the mouse touches the left edge
  (a thin grey strip), and hides about 0.3 s after the mouse leaves it (`_check_sidebar`). Ctrl+K opens it too.
- The app always starts in Regular mode (`START_MODE`; `--mode kali` overrides). It does not remember the last mode.
- Model drop-down = `llm.choices` in `config.yaml`: Qwen 3.5 9B (`qwen3.5:9b`), Sentinel (`sentinel-ft`),
  Sentinel Heretic (`sentinel-ft-heretic`). All three in Regular mode; Kali mode switches to Sentinel Heretic and
  greys out the others (`Engine.allowed_models`, `set_mode`, `set_model`, `create_engine`).
- Kali mode opens the VM window (section 6, step 6). Fixed 2026-11-26: virt-manager failed inside the uv venv
  (`/usr/bin/env python3` found the venv Python, no `gi`). `_spawn` now uses a clean env; errors go to
  `logs/virt-manager.log` and show in the app.

### Fixes and changes (2026-11-26, second round)

- Model drop-down bug: Ollama reports `sentinel-ft:latest`; `llm.choices` says `sentinel-ft`. The exact compare marked
  both Sentinel models "not installed" (greyed out), so after a switch to Qwen you could not switch back.
  Fixed with `_norm_model()` in `gui/engine.py`. Test: `test_can_switch_back_after_qwen`.
- `agent.lock_mode` (new): one mode only on this machine. The VM's `config.local.yaml` sets `lock_mode: "kali"`:
  the VM app starts in Kali mode, Regular mode is greyed out, only Sentinel Heretic can be chosen.
- Window size: at most 80% x 85% of the screen, centred (`MainWindow._fit_to_screen`). VM: 1024 x 650 on 1280 x 800.
- New icon `gui/assets/sentinel.svg`: original guardian-robot head (steel helmet, red visor eyes, mouth grille).
- Icon replaced by the robot mark from `gui/logo.py` in Sentinel blue (old design kept as `sentinel-old-head.svg`); the in-app logo recolours per model (`gui/theme.py`).
  Old shield icon kept as `gui/assets/sentinel-old-shield.svg`.

### Voice in the app

- Activation mode is `push_to_talk`.
- Hold the Mic button or `Ctrl+Alt+Space` while you talk, then release.
- The status bar shows "Voice on, hold Mic or Ctrl+Alt+Space to talk",
  "Recording, release to send" and "Transcribing".
- Fixed bugs: a click on Mic during model load switched voice off; a restart
  of voice mode ended the new dispatcher thread (each start now has its own
  queue); the hotkey did nothing in the app.
- Microphone: the system default input (ACCENTUM Bluetooth headset). A live
  spoken turn worked (latency 3.85 s with Piper; Kokoro adds about 0.6 s).

### Rename and multi-select (2026-11-26)

- Rename: right-click a chat > "Rename...", or select it and press F2. `History.rename_session`,
  `Engine.rename_session` (trims spaces, max 120 characters, no empty name).
- Several chats: Ctrl+click or Shift+click selects (it does not open the chat); right-click > "Select all".
  Delete key, the trash button or right-click > "Delete N chats..." deletes all selected chats after one
  confirmation (`MainWindow.delete_items`, `Engine.delete_sessions`).
- Tool line width fix: `ChatView.add_tool_line` measures after `ensurePolished()` (monospace font from the style sheet).

### Delete chats

- `History.delete_session()` in `memory/history.py` deletes messages and the
  session. A new trigger `messages_ad` also removes them from the FTS index.
- `Engine.delete_session()` opens a new chat when you delete the open chat.
- The app asks first ("You cannot undo this"). Tool runs stay in the audit log.

---

## 4. Modes

Config: `agent.mode` and `agent.modes` in `config.yaml`. The app remembers the
last mode (QSettings `sentinel/sentinel-gui`, key `mode`). CLI: `--mode`.

| | Regular mode (default) | Kali mode |
|---|---|---|
| System prompt | `agent/system_prompt_regular.txt` (no Kali, no lab) | `agent/system_prompt.txt` (pentest copilot, lab) |
| Tools | host_shell, read_file, write_file, list_dir, search_notes, web_search, fetch_page | All tools, including kali_shell, nmap_scan, whatweb, ffuf, nikto, searchsploit |
| At switch / start | Nothing | Starts the Kali box and the lab (see section 6) |

Code: `agent/prompts.py` (`mode_cfg`, `load_system_prompt`, `select_tools`),
`main.py` (`Session` filters tools), `gui/engine.py` (`set_mode`).

### Quick answers skill (2026-11-26)

Stops overthinking for all models (Qwen 3.5 9B, Sentinel, Sentinel Heretic) in both modes.
Config: `agent.quick` in `config.yaml`. Set `enabled: false` to turn it off.

| Part | What it does | Code |
|---|---|---|
| Skill prompt | `agent/skills/quick_answers.txt` goes at the end of every system prompt: answer first, 1-3 sentences, one tool call per tool, stop when a result answers | `agent/prompts.py` (`quick_cfg`, `with_skills`), `Agent.__init__` |
| Tool budget | After `tool_rounds` (3) tool rounds, the agent adds `TOOL_BUDGET_NOTE`, offers no tools and the model must answer | `agent/loop.py` |
| Thinking guard | If hidden thinking (`<think>` text or a `reasoning` field) passes `max_think_chars` (400) before the reply starts, the client stops the stream and asks again one time with thinking forced off | `llm/client.py` (`ThinkOverflow`, `OpenAICompatLLM.chat`) |

Measured 2026-11-26 (regular mode, 3 general questions, warm model, no voice):

| Model | Off | On |
|---|---|---|
| qwen3.5:9b | 23.4 s, 81 words | 10.9 s, 31 words |
| sentinel-ft | 4.6 s, 16 words | 5.6 s, 23 words |
| sentinel-ft-heretic | 6.7 s, 31 words | 4.3 s, 18 words |

`llm.extra_body` (`think: false`, `reasoning_effort: none`) already stopped hidden
thinking: all three models gave 0 reasoning characters. The gain comes from shorter
answers (mostly Qwen). The fine-tuned models already answer briefly, so their change
is within run-to-run noise. Tests: `tests/agent/test_agent_loop.py` (quick answers section).

### Optimisations batch (2026-11-29): R1, R5, S2, S4, S6, Q1, Q4, Q7; S9 checked only

| Item | What | Where | Measured / note |
|---|---|---|---|
| R1 | Status shows "Model: warming up..." / "Model: ready" | `Engine.on_warm`, `warm_state`; `MainWindow.on_warm` | the 15-min refresh does not flash the status |
| R5 | Latency test vs the real models, appends `logs/latency_history.csv` | `tests/integration/test_latency.py`; run `uv run pytest -m latency -s` | not in the normal run (marker `latency`); warns when an app window is open (its warm-up can load another model) |
| S2 | Low effort sends a fixed smaller tool set | `agent.effort.levels.low.tools` | prompt 979 -> 646 tokens (regular), 1,793 -> 1,148 (kali). Per-question tool lists were NOT done: tool descriptions are in the cached prompt, so they would miss the cache every time. Reply times about the same |
| S2+ | Prefill placeholder per model | `llm.choices[].prefill_filler_words` (0 for sentinel models) | sentinel-ft prompt warm-up ~10 s -> ~2 s; qwen keeps 1000 |
| S4 | VM set to 3 GB (was 4 GB); leaving Kali mode asks to shut the VM down if Sentinel booted it | libvirt config (backup `data/vm/kali-linux-before-3G.xml`); `kali_box.started_here/shutdown_vm`; `tools.kali.vm.shutdown_on_leave` (ask/always/never) | 3 GB applies at the next VM start |
| S6 | Long FIRST sentence is spoken from its first clause boundary (>= 40 chars) | `voice/text_clean.py` `FIRST_CLAUSE_MIN` | Kokoro 1.76 s -> 1.29 s for the example; later sentences unchanged |
| Q4 | Digests for `free`, `df`, `ip`, `ss` before the raw output (plain single commands only) | `tools/digest.py`, `HostShell`, `KaliShell` | fixes the misreads seen in SkillOpt (used vs available RAM, Docker bridge as the laptop IP) |
| Q1 | Effort "Auto" (default): rule-based classify -> low/medium/high per question; per-request settings only (thinking, max_tokens, tool rounds, a note added to this question in requests, never stored) | `agent/effort.py` `classify`, `turn_profile`; `Agent.set_turn`; `OpenAICompatLLM.set_turn`; `Session.turn` | heretic: hello low 2.2 s, smb low 2.7 s, reverse shell medium 5.0 s, probability high 19.2 s and correct. Prompt cache holds (first word 1.3-2.0 s) |
| Q7 | Long chats: after a reply, older turns become a summary (system prompt stays first; cache holds), then the prompt is warmed | `Agent.compact`, `Engine._compact_later`; `agent.compact` | Earlier summary is kept word for word (a re-summary lost the target IP and client name in a test). Next question first word 1.5-1.7 s after a compaction |

S9 (llama-server directly, NOT done): possible. Ollama 0.40.17 already runs `/usr/lib/ollama/llama-server`
(`-c 4096 -np 1 --cache-type-k/v q8_0 --flash-attn on -ngl 99 --context-shift`). That binary has
`--spec-type` (draft-simple, draft-mtp, ngram-*), `--spec-draft-model`, `--slot-save-path`, `--cache-reuse`,
`--reasoning-budget`. MTP: sentinel-ft-heretic metadata has `qwen35.nextn_predict_layers` but no MTP
tensors (32 of 33 blocks); qwen3.5:9b has none, so draft-mtp needs a re-export with MTP weights.
Gains to expect: saved prompt cache across restarts (no ~10 s prefill after a restart), a thinking token
budget for High, maybe faster writing with a draft model (uncertain on the iGPU with a hybrid model: it
needs checkpoints to roll back; measure first). Costs: Sentinel must start/stop one llama-server per model
(Ollama does that now), and the chat template comes from the GGUF (check it matches the training format).

Known limit: High effort allows 6,000 tokens, but the sentinel models run with a 4,096-token context;
very long thinking triggers Ollama's context shift.

### Effort levels (2026-11-28)

Low / Medium / High drop-down next to the model (each model keeps its own level for the app run;
start level `agent.effort.default`, or `--effort` for `gui.app` and `main.py`).
Code: `agent/effort.py` (`apply_effort`), `Engine.effort` / `set_effort`, `MainWindow.change_effort`.

| Level | Skill | Thinking | Tool rounds | Steps | max_tokens |
|---|---|---|---|---|---|
| Low | `agent/skills/effort_low.txt` | off | 1 | 3 | 300 |
| Medium | quick-answers skill (per-model skills) | off | 3 | 8 | 1024 |
| High | `agent/skills/effort_high.txt` | on (`reasoning_effort: high`, no guard) | 6 | 12 | 6000 |

Measured 2026-11-28, sentinel-ft-heretic, regular mode, warm: low 2.4-4.5 s, medium 3.5-4.9 s,
high 6.2-17.8 s. Probability question (2 red of 3 red + 5 blue): medium wrong (1/14), high right (3/28).
Tests: `tests/agent/test_effort.py`, effort tests in `tests/gui/test_engine.py` and `test_app_smoke.py`.

### Keep the model loaded (2026-11-28)

A slow first reply was a model load (Ollama unloads after `OLLAMA_KEEP_ALIVE=30m`, and on a
model switch): measured 33.9 s for "hi" cold, 3.0-3.5 s warm. Two models loaded at once
(for example two app windows on different models) also forced swap: 15.9 s.
Fix: `Engine.warm_llm()` / `start_keep_warm()` (`gui/engine.py`), started by `create_engine`.
The app loads the model at start, unloads the old model and loads the new one on a switch, and
refreshes it every `llm.keep_warm_every_s` (900 s) with `llm.keep_alive` ("60m"). Turn off with
`llm.keep_warm: false`. Tests: keep-warm section in `tests/gui/test_engine.py`.

Prompt prefill (2026-11-28): the first reply also processed the whole prompt (system prompt +
skill + 7 tool schemas = 1,717 tokens at ~160 tok/s = 10.5 s). `Engine._prefill_body()` sends a
1-token request with the real prompt after the load, and again after a mode, model or effort
change. Ollama keeps it in its prompt cache. Measured: first "hello" 14.7 s -> 1.1 s once the
warm-up is done (cold start: load ~9 s + prefill ~10 s, in the background). `llm.prefill: false` turns it off.

Placeholder length (2026-11-28): llama.cpp keeps cache restore points about 4 and 1024 tokens before
the END of a prompt. With a short placeholder ("hi") the restore point for qwen3.5:9b landed after the
start of the user message, so the real message re-processed ~1,030 tokens (8.5 s). The prefill now uses
`llm.prefill_filler_words` (1000) filler words. Measured in the app, model warm, first message of a chat:
qwen3.5:9b first word 1.0 s, reply 2.0 s (was 8.5 s / 10.7 s); sentinel-ft first word 1.1-1.6 s, reply
2.2-2.7 s. The 15-min refresh only keeps the model loaded (no prefill), so it cannot replace an open chat's cache.

### SkillOpt skill tuning (2026-11-27)

SkillOpt (Microsoft Research, MIT licence) improves the skill text for one model at a time.
It changes ONLY the skill text. It never changes model weights or Ollama files (the Heretic
abliteration stays). `skilltune/run.sh` compares the Ollama model digests before and after
each run and stops with an error if one changed. Baseline digests: `data/skillopt/model_digests_before.txt`.

| Part | Where |
|---|---|
| SkillOpt code + its own venv | `~/.local/share/sentinel-skillopt/SkillOpt` (commit dc0b5e6), not in this repo |
| Questions (68, written by Claude in the user's style, labelled) | `data/skillopt/questions.jsonl`, `data/skillopt/README.md` |
| Splits (2:1:1, stratified; Heretic gets regular + kali, others regular only) | `skilltune/prepare_splits.py` -> `skilltune/splits/` (git-ignored) |
| Sentinel environment for SkillOpt | `skilltune/sentinel_env/` (`adapter.py`, `scoring.py`, `judge.py`) |
| Rollout (real agent, real tools, confirmer None = confirm-only actions always declined) | `scripts/skill_rollout.py` (Sentinel venv) |
| Configs (optimizer and judge: Claude Sonnet 5.5 via `claude -p`) | `skilltune/configs/<model>.yaml` |
| Start | `skilltune/run.sh sentinel-ft-heretic` (or `sentinel-ft`, `qwen3.5-9b`) |
| Output | `skilltune/runs/<model>/` (git-ignored); `best_skill.md` is the result |
| Use the result | Copy `best_skill.md` to `agent/skills/quick_answers.<model>.txt`; add it to `agent.quick.model_prompt_files` in `config.yaml` |

Score per answer (`scoring.py`): facts found (Claude judge) x (0.75 + 0.25 x speed) x 0.6 if the
expected tool did not run. Speed is 1.0 at or under 5 s (20 s for tool questions) and 0 at 3x.
A fast wrong answer can never beat a slow right one.

Notes:
- The only `claude` binary is Zed's (`~/.local/share/zed/external_agents/registry/claude-acp/*/claude`).
  `run.sh` finds it; a Zed update changes the path (the glob handles that). Set `CLAUDE_CLI_BIN` to override.
- `CLAUDE_SETTING_SOURCES=project`: the user's own CLAUDE.md does not go to the optimizer.
- Kali questions that scan lab targets need the lab running (`docker compose ... up -d`, see section 8).
- KDE suspends an idle laptop and the run pauses: `run_all.sh` now holds a systemd-inhibit sleep block. A critical battery still suspends: keep the charger on. `skilltune/resume.sh <model>` resumes from `runs/<model>/runtime_state.json`.
- Tests: `tests/skilltune/test_scoring.py`, `test_per_model_skill_file` in `tests/agent/test_agent_loop.py`.

Results:

| Model | Test: current skill | Test: tuned skill | Decision |
|---|---|---|---|
| sentinel-ft (2026-11-27, 40 min, 46 Claude calls) | 4/10 hard, soft 0.53, 10.2 s | 3/10 hard, soft 0.45, 6.0 s | User: do NOT use. Faster but less correct (skipped needed web search, lost facts); skill grew 102 -> 471 words. Keeps `agent/skills/quick_answers.txt`. |
| qwen3.5:9b (2026-11-27, 54 Claude calls) | 5/10 hard, soft 0.55, 15.2 s | 4/10 hard, soft 0.61, 8.1 s | User: USE (2026-11-28). `agent/skills/quick_answers.qwen3.5-9b.txt` via `agent.quick.model_prompt_files`. Skipped a needed web search once. |
| sentinel-ft-heretic (2026-11-27/28, resumed after a battery shutdown) | 7/14 hard, soft 0.55, 18.4 s (12.3 s without one 97 s outlier) | 7/14 hard, soft 0.64, 12.7 s (13.3 s without k16) | User: USE (2026-11-28), `agent/skills/quick_answers.sentinel-ft-heretic.txt`. Kali answers better (k13, k04); web-search answers worse (r33 51 s, no source); skill 102 -> 437 words. Output: `skilltune/runs/sentinel-ft-heretic/best_skill.md`. |

---

## 5. Internet tools

| Tool | What it does |
|---|---|
| `web_search` | Searches through the local SearXNG server (`tools.internet.engine: "searxng"`) |
| `fetch_page` | Reads one public web page. It blocks private, loopback, link-local and lab addresses, also after each redirect. |

- Code: `tools/internet.py`. Tests: `tests/tools/test_internet.py` (no network).
- Web text goes to the model with an "UNTRUSTED WEB CONTENT" marker.
- Every request goes to `logs/audit.jsonl`.
- Switch off: `tools.internet.enabled: false`.
- DuckDuckGo direct mode blocks automated searches (HTTP 202). After a block,
  web_search pauses for 5 minutes and tells the model not to retry.

SearXNG:

| Item | Value |
|---|---|
| Files | `docker/searxng/docker-compose.yml`, `docker/searxng/settings.yml`, `docker/searxng/.env` (secret, git-ignored) |
| Image | `searxng/searxng:2026.11.9-57ff753ad` (pinned) |
| Address | `127.0.0.1:8888`, network `sentinel-web`, restart `unless-stopped` |
| Engines on | Bing, Google CSE (Mojeek, Startpage, Wikipedia are on but gave no results in tests) |
| Engines off | Brave (broken links), DuckDuckGo (CAPTCHA), Wikidata, ahmia, torch |
| Start / stop | `docker compose -f docker/searxng/docker-compose.yml up -d` / `down` |

Live test: the model searched, read nmap.org and answered "7.993" correctly.

---

## 6. Kali box: your VM (current backend)

Config in `config.yaml`, `tools.kali`:

```yaml
  kali:
    container: "sentinel-kali"
    network: "sentinel-lab"
    compose_file: "docker/docker-compose.yml"
    autostart: "kali"       # all (Kali + lab targets) | kali | off
    backend: "vm"           # vm | docker
    vm:
      name: "kali-linux"
      libvirt_uri: "qemu:///system"
      user: "linkkali"
      ssh_key: "~/.ssh/sentinel_kali"
      known_hosts: "~/.ssh/sentinel_kali_known_hosts"
      host: "auto"          # NAT DHCP lease, now 192.168.122.239
      lab_ip: "172.30.0.6"
```

### How Kali mode starts the VM (`tools/kali_box.py`, `ensure_vm`)

1. Start the lab: `docker compose --profile all up -d labdhcp juice dvwa msf2`.
2. Stop the `sentinel-kali` container, if it runs (to free RAM).
3. `virsh start kali-linux`, if it is off.
4. Wait for the NAT address and an SSH login (up to 180 s).
5. Check that the VM has the lab address 172.30.0.6.

6. Open the VM window: `virt-manager --connect qemu:///system --show-domain-console kali-linux --no-fork` (`tools.kali.vm.open_console`, default true; added 2026-11-26). If the window is already open, it comes to the front.

Tools then run in the VM over SSH. `tools/base.py` `kali_argv()` builds an SSH
command for the VM backend. `kill_job()` kills the remote process group over
SSH. Scope checks, confirmations, the kill switch and the audit log do not
change.

### VM facts

| Item | Value |
|---|---|
| VM | `kali-linux`, 4 GB RAM, 4 CPUs, BIOS boot, disk `/var/lib/libvirt/images/kali-linux.qcow2` |
| User | `linkkali` (in the `sudo` group; sudo needs a password) |
| NIC 1 | NAT `default`, MAC 52:54:00:4d:04:9c, 192.168.122.239 |
| NIC 2 (new) | Bridge `br-sentinel`, MAC 52:54:00:30:00:06, 172.30.0.6 by DHCP |
| SSH | `ssh.service` enabled. Key `~/.ssh/sentinel_kali` is in `/home/linkkali/.ssh/authorized_keys`. |
| Host key | SHA256:59OXollYx2x90tPlp+804fp6Frnwnz5pmzFtrO+rD30 |
| Tools present | nmap, ffuf, nikto, whatweb, gobuster, exploitdb, `/usr/share/wordlists/dirb/common.txt` |
| Snapshot | `pre-sentinel` (before the disk changes) |
| XML backup | `data/vm/kali-linux.xml.bak` (before the second NIC) |
| Password | Reset to a random value by `virt-customize --password linkkali:random`. Only the user has it. Change it with `passwd` in the VM. |

### Sentinel inside the VM (2026-11-26)

| Item | Value |
|---|---|
| Code | `~/Sentinel` in the VM (copy, no git). Update: `scripts/sync_to_vm.sh` on the laptop. |
| Python | `uv` from pipx (`~/.local/bin/uv`), `.venv` with Python 3.12 |
| VM-only settings | `~/Sentinel/config.local.yaml` (merged over config.yaml by `core/config.py`): `tools.kali.backend: "local"`, `autostart: "off"`, `open_console: false` |
| Models and web search | Laptop's Ollama and SearXNG through an SSH reverse tunnel: VM `127.0.0.1:11434` and `127.0.0.1:8888`. Nothing listens on the network. Laptop service: `systemctl --user status sentinel-vm-tunnel` (`scripts/vm_tunnel.sh`, `scripts/install_vm_tunnel.sh [--remove]`). |
| Start | Kali menu or desktop icon "Sentinel" -> `~/.local/bin/sentinel-gui` (text only, `--model sentinel-ft-heretic`, Regular mode). Log: `~/Sentinel/logs/gui.log`. |
| Tools | `local` backend: Kali tools run directly in the VM (`tools/base.py` `kali_argv`, `kill_job`; `tools/kali_box.py` `ensure_local`). Scope, confirmations and audit log are the same. |
| Notes | Index built in the VM (329 notes, 3,784 chunks, about 7 minutes). |
| Tested | Kali mode turn: model through the tunnel, nmap on 172.30.0.11 found 80/tcp; 8.8.8.8 blocked. App window opens on the Kali desktop. |

### Lab network changes (`docker/docker-compose.yml`)

- The network `sentinel-lab` has the fixed bridge name `br-sentinel`.
- 172.30.0.6 is reserved (`aux_addresses: kali-vm`).
- New service `labdhcp` (`docker/labdhcp/Dockerfile`, alpine 3.20 + dnsmasq,
  172.30.0.2, profiles `vm` and `all`). It gives 172.30.0.6 only to MAC
  52:54:00:30:00:06, with no gateway and no DNS.
- The lab network stays `internal: true` (no internet).
- The VM's lab NIC needs the `br-sentinel` bridge. Start the lab before you
  start the VM by hand in virt-manager.

### History of the VM setup (problems and fixes)

1. The first `virt-customize` run did not apply. After it, the VM stopped in
   `initramfs` with ext4 bitmap checksum errors. Repair: `fsck.ext4 -y /dev/vda1`
   from the initramfs shell (typed with `virsh send-key`). The disk is clean.
2. The second run failed because `sudo` timed out. The third run (in Konsole)
   worked.
3. `virt-customize --upload` left `sentinel-lab.nmconnection` owned by
   `linkkali`. NetworkManager ignores it. Workaround: the `labdhcp` container.
   The VM's default "Wired connection 2" gets 172.30.0.6 by DHCP.
4. `nmcli` over SSH is not allowed without sudo ("Insufficient privileges").

---

## 7. Open items

| # | Item | State |
|---|---|---|
| 1 | Scan test from the VM (nmap and whatweb against DVWA, block of 8.8.8.8) | Done 2026-11-25. nmap found 80/tcp on 172.30.0.11, whatweb found DVWA. `nmap_scan` and `kali_shell` blocked 8.8.8.8 (`blocked:out_of_scope`). All in the audit log. Note: the VM has internet through NAT, so the scope check is the only block. |
| 2 | Leftover file `/etc/NetworkManager/system-connections/sentinel-lab.nmconnection` in the VM | Done 2026-11-25. Deleted; connections reloaded; eth1 keeps 172.30.0.6. |
| 3 | Kali password | The user has the random password from virt-customize. Change it with `passwd`. |
| 4 | RAM | Done 2026-11-26. `tools.kali.autostart` is now `"kali"`: Kali mode starts the VM and `labdhcp` only. Start targets by hand (see section 8). |
| 5 | Latency | 2026-11-26: user chose options A (ack phrase) and F (new targets: first sound < 2.5 s, answer < 5 s). First sound 1.7-1.8 s: PASS. Answer, general question, `sentinel-ft-heretic` + Kokoro: 8.4-8.6 s: FAIL. Tool questions 15-24 s. Outliers up to 45 s when RAM is low (swap). |
| 6 | Refusal check in eval/promote | Phrase match only. Not fixed (user decision). |
| 7 | Empty session row at each app start | Fixed 2026-11-25. `History.prune_empty()` runs at engine start. `Engine._build_session` deletes the previous chat when it is empty. |
| 8 | Commit | Nothing is committed. Do not commit unless the user asks. |

---

### Latency work (2026-11-26)

| Finding | Action |
|---|---|
| Text before a tool call ("Searching my notes.") stayed in the TTS buffer until the answer after the tool (about 28 s) | Fixed: `agent/loop.py` sends `\n` to `on_text` at the first tool-call delta. Tests in `tests/agent/test_agent_loop.py`. |
| Model was 13% on CPU; CPU heat (94 C) throttled the chip; rate fell from 7.8 to 3.8 tok/s | Fixed: `PARAMETER num_gpu 99` in both Ollama models (100% iGPU, about 7.5-9.8 tok/s). Modelfiles in `data/ollama/`. |
| Full prompt (1,168 tokens) is processed again each turn, about 1 s (hybrid Qwen 3.5: no prefix cache) | Open. A shorter voice prompt saves about 0.5 s. |
| STT `small.en` 0.8-1.5 s; `base.en` 0.3 s but hears "nmap" as "mmap" | Kept `small.en`. |
| Kokoro needs 0.7 s (short phrase) to 1.7 s (full sentence); Piper 0.07-0.15 s | Kept Kokoro (user choice). |
| `scripts/latency.py` | New options `--model`, `--stt`, `--tts`, `--no-ack`, `--ack-target`. Default `--target` is now 5 s. New column `ack`. |
| No sound for 2-9 s after a spoken question | Option A: `voice.ack` in `config.yaml`. `_BaseTTS.prepare_acks()` (called by `warmup()`) makes the phrases one time. `speak_stream(chunks, ack=True)` puts one phrase first in the audio queue. Only voice input gets it (`Engine._ack_next`, set in `_voice_dispatch`). CLI voice loop always uses it. Tests in `tests/voice_out/test_tts_pipeline.py` and `tests/gui/test_engine.py`. |
| RAM: VM 4 GB + model 5.3 GB (shared iGPU memory) + Whisper + Kokoro; about 4 GB swap in use | Open. Swap causes slow outliers. Shut down the VM when you do not use Kali mode. |

## 8. Commands

```bash
# app
uv run python -m gui.app --model sentinel-ft-heretic --voice
# text chat in a terminal
uv run python main.py --text --mode kali
# tests (339 passed on 2026-11-25)
QT_QPA_PLATFORM=offscreen uv run pytest -q
# lab
docker compose -f docker/docker-compose.yml --profile all up -d
docker compose -f docker/docker-compose.yml --profile all stop
# search server
docker compose -f docker/searxng/docker-compose.yml up -d
# VM
virsh -c qemu:///system start kali-linux
virsh -c qemu:///system shutdown kali-linux
ssh -i ~/.ssh/sentinel_kali linkkali@192.168.122.239
# go back to the container backend
#   set tools.kali.backend: "docker" in config.yaml
# go back to the VM state before the disk changes
virsh -c qemu:///system snapshot-revert kali-linux pre-sentinel
```

---

## 9. Files changed or added in this work

| Area | Files |
|---|---|
| Config | `config.yaml`, `.gitignore`, `pyproject.toml`, `uv.lock` |
| Agent | `agent/prompts.py`, `agent/system_prompt.txt`, `agent/system_prompt_regular.txt` (new), `agent/skills/quick_answers.txt` (new), `agent/loop.py`, `llm/client.py`, `main.py` |
| Tools | `tools/internet.py` (new), `tools/kali_box.py` (new), `tools/base.py`, `tools/registry.py` |
| Memory | `memory/history.py` |
| GUI | `gui/app.py`, `gui/engine.py`, `gui/render.py`, `gui/assets/` (sentinel.svg, chevron.svg, trash.svg, fonts/) |
| Docker | `docker/docker-compose.yml`, `docker/searxng/` (new), `docker/labdhcp/` (new) |
| Scripts | `scripts/install_desktop.sh`, `scripts/setup.sh` (Kokoro and SearXNG steps) |
| Data | `models/kokoro/` (kokoro-v1.0.onnx, voices-v1.0.bin), `data/vm/` (VM backup and setup files, git-ignored) |
| Tests | `tests/agent/test_modes.py`, `tests/tools/test_internet.py`, `tests/tools/test_kali_box.py`, `tests/gui/*`, `tests/tools/conftest.py`, `tests/integration/test_e2e_text.py` |
| Docs | `README.md` (Internet section, launcher), this file |

Tests in `tests/tools/` and `tests/integration/` pin `tools.kali.backend` to
`docker`. The VM tests use a fake virsh and a fake SSH.

## Plugin tools (tools/plugins.py)

- Drop-in tools in `plugins/` (not sub-folders): `*.yaml` command plugins (no shell, one argv item per parameter; `actions:` = several commands in one tool with an `action` enum) or `*.py` BaseTool subclasses (`tools.plugins.allow_python`).
- All plugins go through `BaseTool.run` (scope, confirmations, audit). Per-action `risk` is set in `plan()`. Bad files are skipped; `main.py --list-tools [--mode kali]` shows tools and errors.
- Plugins follow their own `modes:` list, not `agent.modes.<mode>.tools`. Fixed Low effort drops plugins unless `low_effort: true` (convert has it).
- `host_shell` errors name the host plugin that does the same program (`HostShell.hints`, set by the registry).
- Shipped: convert, cve_info (all modes), system_info (regular), osint + recon (kali). See plugins/README.md.
- Context: kali-mode prompt is now about 2,800 of 4,096 tokens (was 2,273). Raising num_ctx to 8192 is the clean fix if long Kali chats lose context; not done (model parameter, user decision).
- Live check (heretic, qwen): cve_info, convert identify_hash/cidr, system_info service/processes chosen correctly. Simple base64/hex decodes are often done without the tool (right in the tests). Kali plugins not live-tested (VM off).

---

## 10. Update 2026-12-01: Sentinel can change files and make its own tools

### File tools (`tools/files.py`, `config.yaml` `tools.files`)

| Item | Value |
|---|---|
| Read | The whole project folder (`read_dirs: ["."]`) |
| Write without asking | `data/notes`, `reports` |
| Write with "confirm" | The rest of the project (`confirm_write_dirs: ["."]`) |
| New tool | `edit_file`: replaces exact text that matches once |
| Always blocked | `.git`, `.venv`, `.env*`, `docker/searxng/.env`, `data/vm`, `models`, everything outside the project |

`Plan.confirm` in `tools/base.py` is a new generic "ask before running" step. The confirm text
shows the path and the first 12 lines (the full file for plugin files).

### Tools that Sentinel makes itself

1. The model writes a plugin in `plugins/` with `write_file`. The confirm dialog shows the full
   file. A Python plugin shows a warning (full user rights, outside the Kali sandbox).
2. It calls the new tool `reload_tools` (`tools/reload.py`). `Session.reload_tools()` in
   `main.py` rebuilds the tools; `Agent.set_tools()` in `agent/loop.py` swaps them and keeps
   tools that the app switched off. The chat and its history stay.
3. Plugin errors go back to the model with a correct YAML example, so it can fix the file.

Live test with sentinel-ft-heretic: it wrote `disk_usage.yaml`, fixed a YAML error with
`edit_file`, and ran the new tool on `/home` after a reload. Note: the effort setting
`tool_rounds: 3` can stop the model before the reload; a second message ("load it and use
it") finishes the job.

Tests: `tests/tools/test_reload_tools.py`, `test_project_writes_need_confirm` in
`tests/tools/test_tools.py`. 470 tests pass.
