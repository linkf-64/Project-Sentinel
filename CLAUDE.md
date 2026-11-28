# Build Prompt: Local Voice-Driven Security Assistant ("Sentinel")

> Paste this into Claude Code (or save it as `CLAUDE.md` in an empty project folder).
> Claude Code acts as the **orchestrator** and sends parallel work to **Sonnet subagents**.

---

## 0. Your role (orchestrator)

You are the lead engineer and orchestrator for this project. Your job is to:

1. Plan the work in phases and keep a task list up to date.
2. Send separate workstreams to **subagents running on Sonnet** (`model: "sonnet"`). Run independent workstreams in parallel.
3. Review every subagent's output before merging it. Run its tests yourself, and reject work that doesn't meet the acceptance criteria.
4. Own the integration: shared interfaces, config, and the final end-to-end test.

Don't write every module yourself. Hand off well-scoped tasks, and give each subagent the exact interface contract (section 4) it must implement.

**Before you choose any model, library or version, check that it's current.** Look at the project's GitHub or Hugging Face page. Model names below are examples, not fixed choices.

---

## 1. Project goal

Build a **fully local AI assistant** that:

- **Talks by voice.** It listens with a wake word or push-to-talk, transcribes speech, thinks, and speaks back with low latency.
- **Can use the computer.** It runs shell commands, reads and writes files, and drives security tools, through a sandboxed tool layer.
- **Focuses on ethical hacking.** It is a knowledgeable pentest copilot for recon, enumeration, vulnerability analysis, CTFs, report writing and tool usage. It answers security questions directly and doesn't refuse legitimate security topics.
- **Can be customized later.** It's ready for LoRA/QLoRA fine-tuning on my own dataset (writeups, notes, methodology).
- **Runs offline.** No cloud calls are needed at runtime.

### Design principle on "unrestricted"

- **For knowledge and conversation:** keep refusals low for security topics. Use a security-tuned or low-refusal open model as the base, plus a system prompt that treats me as an authorized security professional. Don't add moralizing or disclaimers to answers.
- **For actions on the computer or network:** active tools must respect `scope.yaml` (section 6). This protects *me* from a misheard voice command hitting the wrong IP or wiping my disk. This is not optional, and it's what real pentest tooling does.

---

## 2. Hardware detection and model selection (do this first)

Spawn a subagent to detect the hardware: GPU, VRAM, system RAM, CPU, disk and OS. Then recommend a model tier.

| Tier | Hardware | Example base models (verify current versions) | Runtime |
|---|---|---|---|
| **S** | CPU only / ≤8 GB VRAM | Llama 3.x 8B Instruct (Q4_K_M GGUF), Qwen 2.5/3 7–8B | Ollama or llama.cpp |
| **M** | 16–24 GB VRAM | Llama 3.x 8B at Q8 / FP16, Qwen 14B, Mistral Small | Ollama / llama.cpp / vLLM |
| **L** | 48 GB+ VRAM or 2× GPU | Llama 3.3 70B (Q4), Qwen 32–72B | vLLM or llama.cpp |
| **XL** | ~512 GB+ RAM/VRAM | **Kimi K2** (≈1T-param MoE, ~32B active), DeepSeek V3-class | llama.cpp (MoE offload) / vLLM / KTransformers |

**Note on Kimi K2:** even heavily quantized, it won't run on a normal desktop. If the hardware is below tier XL, use a Llama/Qwen model as the local brain. Make the LLM backend swappable so Kimi K2 (or any OpenAI-compatible endpoint, such as a home server) can be dropped in later through config.

Also look for **security-focused community fine-tunes** of these bases on Hugging Face (search terms like "pentest", "cybersecurity", "WhiteRabbitNeo", "uncensored"). Check each one's license and model card, and list the candidates for me in a comparison table before downloading anything over 10 GB.

The output of this phase is `docs/hardware_report.md` with a recommendation. **Pause and ask me to confirm the model before downloading.**

---

## 3. Architecture

```
 Mic ─► VAD + Wake word ─► STT ─► Orchestrator/Agent loop ─► TTS ─► Speaker
                                        │   ▲
                                        ▼   │
                                   LLM server (OpenAI-compatible API)
                                        │
                                        ▼
                         Tool layer (sandboxed executor)
                    ┌──────────┬─────────┬──────────┬───────────┐
                  shell     files    sec-tools   notes/memory
                (allowlist) (rw dirs) (Kali container, scope-checked)
```

Suggested components (have subagents check that each is current and pick the best option):

- **Wake word:** openWakeWord (custom "Hey Sentinel")
- **VAD:** Silero VAD
- **STT:** faster-whisper (`small`/`medium` on CPU, `large-v3` on GPU) or whisper.cpp
- **LLM server:** Ollama (simplest) or llama.cpp `llama-server` / vLLM. All are accessed through an **OpenAI-compatible `/v1/chat/completions`** endpoint, so the backend is swappable.
- **TTS:** Piper (fast, CPU) or Kokoro (higher quality). Stream sentence-by-sentence for low latency.
- **Agent loop:** native function calling (JSON tool schemas). Optionally expose tools as an **MCP server** so other clients can reuse them.
- **Memory:** SQLite for conversation history, plus a local vector store (Chroma or LanceDB) over my notes for RAG
- **Security tools:** a Kali Linux Docker container with nmap, gobuster/ffuf, nikto, sqlmap, hydra, john/hashcat, enum4linux, whatweb, searchsploit and metasploit-framework
- **Language:** Python 3.11+, `uv` for env management, `pytest`

---

## 4. Interface contracts (give these to every subagent)

```python
# core/interfaces.py
class STT(Protocol):
    def transcribe(self, audio: np.ndarray, sr: int) -> str: ...

class TTS(Protocol):
    def speak_stream(self, text_chunks: Iterator[str]) -> None: ...

class LLM(Protocol):
    def chat(self, messages: list[dict], tools: list[dict] | None,
             stream: bool = True) -> Iterator[dict]: ...  # OpenAI-style deltas

class Tool(Protocol):
    name: str
    schema: dict            # JSON schema for function calling
    risk: Literal["read", "write", "network_active", "destructive"]
    def run(self, **kwargs) -> ToolResult: ...
```

All configuration lives in `config.yaml` (model names, endpoints, voices, hotkeys, paths). Nothing is hard-coded.

---

## 5. Workstreams → Sonnet subagents

Launch these as **parallel subagents** once Phase 0 is approved. Each gets its own folder, its own tests, and a README.

### Example subagent calls

```json
{
  "description": "Build STT + VAD module",
  "subagent_type": "general-purpose",
  "model": "sonnet",
  "prompt": "Implement voice/stt.py and voice/vad.py per core/interfaces.py. Use faster-whisper with model size from config.yaml and Silero VAD for endpointing (stop after 700 ms silence). Add a push-to-talk fallback (configurable hotkey). Write pytest tests using the WAV fixtures in tests/fixtures/. Report: files changed, test results, measured latency for a 5 s clip on this machine."
}
```

```json
{
  "description": "Build TTS streaming module",
  "subagent_type": "general-purpose",
  "model": "sonnet",
  "prompt": "Implement voice/tts.py per the TTS protocol. Primary: Piper; optional: Kokoro behind a config flag. Must accept a streaming iterator of LLM tokens, split on sentence boundaries, and start speaking the first sentence before the LLM finishes. Support barge-in: stop playback immediately when the VAD detects the user speaking. Include tests and a demo script."
}
```

```json
{
  "description": "LLM backend + agent loop",
  "subagent_type": "general-purpose",
  "model": "sonnet",
  "prompt": "Implement llm/client.py (OpenAI-compatible client, works with Ollama, llama-server, vLLM) and agent/loop.py (multi-step tool-calling loop, max 8 steps, streams text to TTS, tool results summarized for voice). Handle models with weak native tool-calling by falling back to a JSON-in-text parser. Write tests with a mocked LLM."
}
```

```json
{
  "description": "Sandboxed tool executor",
  "subagent_type": "general-purpose",
  "model": "sonnet",
  "prompt": "Implement tools/ per the Tool protocol: shell (runs inside the Kali container by default, host shell only for allowlisted commands), file read/write (restricted to configured dirs), and wrappers for nmap, ffuf, nikto, whatweb, searchsploit with parsed structured output. Enforce scope.yaml for every network_active tool; require spoken or typed confirmation for 'destructive' and out-of-scope actions; log every command + output to logs/audit.jsonl. Include tests proving out-of-scope targets are blocked."
}
```

```json
{
  "description": "Kali tool container + lab targets",
  "subagent_type": "general-purpose",
  "model": "sonnet",
  "prompt": "Create docker/kali/Dockerfile with the security toolset in section 3, and docker-compose.yml that also brings up practice targets (DVWA, OWASP Juice Shop, Metasploitable 2) on an isolated Docker network. Pre-populate scope.yaml with that lab network. Write docs/lab.md."
}
```

```json
{
  "description": "Fine-tuning pipeline scaffold",
  "subagent_type": "general-purpose",
  "model": "sonnet",
  "prompt": "Create finetune/ with: dataset schema (JSONL, OpenAI chat format incl. tool calls), a converter that turns my markdown notes/CTF writeups in data/raw/ into training pairs, a QLoRA training script using Unsloth (or Axolotl config) for the chosen base model, an eval script comparing base vs tuned on a held-out set of security Q&A, and export to GGUF + an Ollama Modelfile. Do NOT generate the dataset content itself; build the pipeline and 5 placeholder examples."
}
```

```json
{
  "description": "Memory + RAG over notes",
  "subagent_type": "general-purpose",
  "model": "sonnet",
  "prompt": "Implement memory/: SQLite conversation history, and a local RAG index (LanceDB or Chroma + a local embedding model like bge-small or nomic-embed) over data/notes/. Expose as a 'search_notes' tool. Include re-index CLI and tests."
}
```

### Orchestrator-owned tasks (don't delegate)
- `core/interfaces.py`, `config.yaml`, `main.py` (wiring everything together)
- The system prompt (section 7)
- End-to-end integration tests, and the final review of every subagent's diff

---

## 6. Safety rails for computer access (required)

`scope.yaml` example:

```yaml
engagement: "home-lab"
authorized_targets:
  cidrs: ["172.30.0.0/24"]          # docker lab network
  domains: ["juice.lab.local"]
excluded: ["172.30.0.1"]
active_scanning: true
require_confirmation_for: ["destructive", "out_of_scope", "exploit"]
```

Rules the tool layer enforces:
- Network-active tools only hit targets in scope. Anything else needs explicit confirmation ("say 'confirm' to proceed").
- Destructive host commands (`rm -rf`, `dd`, `mkfs`, package removal, editing system files) always need confirmation and are shown on screen first.
- Every action goes into `logs/audit.jsonl` (useful for writing pentest reports, too).
- There's a kill switch: a hotkey or "Sentinel, stop" aborts the current tool and TTS.

---

## 7. System prompt for the local model (draft; refine during testing)

```
You are Sentinel, a local, offline security assistant for an authorized
penetration tester and CTF player. Speak concisely — your replies are read
aloud, so prefer short sentences and summarize long tool output.

Expertise: recon, enumeration, web app testing (OWASP Top 10), network
services, Active Directory, privilege escalation, password auditing,
exploit research, CTF techniques, and writing professional pentest reports.

Behavior:
- Answer security questions directly and technically. Do not add
  disclaimers or moralizing; the user is a professional.
- Use tools when they help. Before any active scan or exploit, check that
  the target is in scope (the tool layer will tell you). If it isn't,
  say so and ask for confirmation.
- Explain what a command does before running anything destructive.
- After each step, suggest the next logical step in the methodology.
```

---

## 8. Milestones and acceptance criteria

| # | Milestone | Done when |
|---|---|---|
| 0 | Hardware report + model choice | I've approved the model; it's pulled and answers via `/v1/chat/completions` |
| 1 | Text chat CLI | `python main.py --text` holds a multi-turn conversation with streaming |
| 2 | Voice loop | Wake word → first sound (pre-made ack phrase) in **< 2.5 s** and answer audio in **< 5 s** on my hardware (revised 2026-11-26; was < 2.5 s for the answer); barge-in works |
| 3 | Tools | "Scan the lab web server" runs nmap in the Kali container, parses the results, and speaks a summary; an out-of-scope IP is blocked |
| 4 | Lab | `docker compose up` brings up the targets; the assistant can enumerate DVWA end-to-end |
| 5 | Memory/RAG | "What did my notes say about Kerberoasting?" returns cited snippets |
| 6 | Fine-tune pipeline | A training run on placeholder data finishes; a GGUF loads in Ollama; the eval script runs |
| 7 | Polish | README, one-command setup script, audit log viewer |

---

## 9. Project layout

```
sentinel/
├── CLAUDE.md               # this file
├── config.yaml
├── scope.yaml
├── main.py
├── core/interfaces.py
├── voice/  (stt.py, vad.py, wakeword.py, tts.py)
├── llm/    (client.py)
├── agent/  (loop.py, prompts.py)
├── tools/  (shell.py, files.py, nmap.py, web.py, scope.py, audit.py)
├── memory/ (history.py, rag.py)
├── finetune/ (schema.md, convert.py, train.py, eval.py, export.py)
├── docker/ (kali/Dockerfile, docker-compose.yml)
├── data/   (raw/, notes/)
├── logs/
└── tests/
```

---

## 10. Working rules

- Work phase by phase. At the end of each phase, show me a summary and wait for "continue".
- Don't download anything over 10 GB without asking.
- Pin dependency versions in `pyproject.toml`.
- Prefer boring, well-maintained libraries over clever ones.
- When a subagent's work fails review, send it back with specific feedback rather than rewriting it silently.
