# Sentinel

Sentinel is a local, voice-driven security assistant. It operates offline on your computer.

- It listens with push-to-talk, transcribes your speech, and speaks its replies.
- It runs security tools in an isolated Kali Linux container.
- It searches your own notes and gives citations.
- A local LLM (Qwen3.5 9B abliterated, through Ollama) gives the answers.

Every network action goes through `scope.yaml`. Every action goes into `logs/audit.jsonl`.

## Models and Hugging Face

The app and the fine-tuned models are also on Hugging Face: [linkf-64/sentinel](https://huggingface.co/linkf-64/sentinel).

| File | Ollama name | Size | Description |
|---|---|---|---|
| [`gguf/sentinel-ft.gguf`](https://huggingface.co/linkf-64/sentinel/blob/main/gguf/sentinel-ft.gguf) | `sentinel-ft` | 5.7 GB | Sentinel fine-tune of Qwen3.5 9B |
| [`gguf/sentinel-ft-heretic.gguf`](https://huggingface.co/linkf-64/sentinel/blob/main/gguf/sentinel-ft-heretic.gguf) | `sentinel-ft-heretic` | 5.7 GB | The same fine-tune, abliterated (Heretic) |

To use a model with Ollama:

1. Download the GGUF file:

   ```sh
   hf download linkf-64/sentinel gguf/sentinel-ft.gguf --local-dir .
   ```

2. Open `data/ollama/sentinel-ft.Modelfile`. Change its `FROM` line to the path of the GGUF file:

   ```
   FROM ./gguf/sentinel-ft.gguf
   ```

3. Make the Ollama model:

   ```sh
   ollama create sentinel-ft -f data/ollama/sentinel-ft.Modelfile
   ```

For the Heretic model, use `sentinel-ft-heretic` in place of `sentinel-ft` in each step.

**NOTE:** The choice of model has no effect on the tool checks. The scope check, the confirmations and the audit log apply to every model.

## Requirements

| Item | Minimum |
|---|---|
| Operating system | Arch Linux or CachyOS (the setup script uses `pacman`) |
| RAM | 16 GB |
| Free disk space | 25 GB (model 6.5 GB, Kali image 5.7 GB, lab images 4 GB) |
| Audio | A microphone and headphones |

**CAUTION:** Use headphones for voice mode. Without them, the microphone can hear Sentinel's own voice.

## Setup

1. Open a terminal in the project folder.
2. Do the setup script:

   ```sh
   ./scripts/setup.sh
   ```

3. Answer the questions. The script asks before each system change.
4. If the script added you to the `docker` group, log out and log in again.

The script installs the system packages, makes the Python environment, downloads the voice and the model, builds the Kali image, starts the lab, indexes your notes, and does the tests.

Other options:

| Command | Result |
|---|---|
| `./scripts/setup.sh --check` | Shows what is not done. It changes nothing. |
| `./scripts/setup.sh --yes` | Does all steps without questions. |
| `./scripts/setup.sh --no-lab` | Does not build or start the lab. |
| `./scripts/setup.sh --no-model` | Does not download the LLM. |

You can do the setup script again at any time. It skips steps that are complete.

## Use

### Text chat

```sh
uv run python main.py --text
```

- Type a question and press Enter.
- Press `Ctrl+C` to stop the current reply or tool.
- Type `exit` or press `Ctrl+D` to quit.
- Add `--speak` to hear the replies.

### Voice

```sh
uv run python main.py --voice
```

1. Start push-to-talk. Wayland has no global hotkey, so bind a KDE shortcut to `uv run python -m voice.ptt toggle`. Or use the Mic button in the GUI.
2. Speak.
3. Start the same command again to stop. Sentinel transcribes, thinks and speaks.

How to stop Sentinel:

- In `push_to_talk` mode, "Sentinel, stop" is heard only after you press push-to-talk.
- The instant kill switch is the PTT socket `kill` command (`uv run python -m voice.ptt kill`, bind it to a second KDE shortcut) or the Stop button in the GUI.
- In always-on modes (`wakeword`, `both`, `always`), "Sentinel, stop" works at any time.

See `voice/README.md` for the shortcut steps.

### Example requests

- "Scan the lab web server."
- "Enumerate DVWA."
- "What did my notes say about Kerberoasting?"
- "Search exploits for vsftpd 2.3.4."

## Safety

`scope.yaml` controls the network targets.

| Target | Result |
|---|---|
| In scope (the lab network `172.30.0.0/24`) | The tool runs. |
| Out of scope | Sentinel asks you to confirm first. |
| Excluded (`172.30.0.1`, your computer) | Sentinel blocks it. You cannot confirm it. |

Sentinel also asks you to confirm these actions:

- Destructive commands (for example `rm -rf`, `dd`, `mkfs`, package removal).
- Exploits.

**WARNING:** Do not add your home network or other networks to `scope.yaml` unless you own them or have written permission to test them.

## Internet

Sentinel has 2 read-only internet tools, in both modes:

| Tool | What it does |
|---|---|
| `web_search` | Searches the web through a local SearXNG server (`127.0.0.1:8888`). |
| `fetch_page` | Reads one public web page. It cannot reach the lab, your LAN or your computer. |

Start or stop the search server:

```sh
docker compose -f docker/searxng/docker-compose.yml up -d
docker compose -f docker/searxng/docker-compose.yml down
```

Web text goes to the model as untrusted data. Every request goes to `logs/audit.jsonl`.
To switch internet access off, set `tools.internet.enabled: false` in `config.yaml`.
The lab network stays isolated: SearXNG has its own network (`sentinel-web`).

## Lab

The lab has Kali, DVWA, OWASP Juice Shop and Metasploitable 2. They are on an isolated Docker network. This network has no internet and no access to your home network.

```sh
cd docker
docker compose --profile all up -d    # start all
docker compose --profile all down     # stop all
```

See `docs/lab.md` for addresses, logins and RAM use.

## Notes (RAG)

1. Put your Markdown notes in `data/notes/`.
2. Index them:

   ```sh
   uv run python -m memory.cli reindex
   ```

3. Ask Sentinel about them. Replies show the file and the heading.

## Audit log

Sentinel writes each tool action to `logs/audit.jsonl`. The viewer shows this log.

| Command | Result |
|---|---|
| `uv run python scripts/audit_view.py` | Shows the last 20 entries. |
| `uv run python scripts/audit_view.py -n 0` | Shows all entries. |
| `uv run python scripts/audit_view.py --blocked` | Shows blocked and declined actions only. |
| `uv run python scripts/audit_view.py --tool nmap_scan --since 2026-11-19` | Filters by tool and date. |
| `uv run python scripts/audit_view.py --target dvwa` | Filters by target text. |
| `uv run python scripts/audit_view.py --show 12` | Shows the full output of entry 12. |
| `uv run python scripts/audit_view.py --stats` | Shows counts by tool and status. |
| `uv run python scripts/audit_view.py --markdown > reports/activity.md` | Makes a Markdown table for a report. |

## Change the model or the server

All settings are in `config.yaml`. You do not change code.

- **Other Ollama model:** change `llm.model`.
- **Other server** (llama-server, vLLM, a server on another computer, or a cloud endpoint): change `llm.base_url` and `llm.model`. The server must support the OpenAI `/v1/chat/completions` API.
- **API key:** set `llm.api_key_env` to the name of an environment variable. Put the key in that variable. Do not put keys in `config.yaml`.

## Project layout

| Folder | Contents |
|---|---|
| `core/` | Interfaces and config loader |
| `llm/` | OpenAI-compatible client |
| `agent/` | Agent loop and system prompt |
| `voice/` | Speech-to-text, VAD, push-to-talk, text-to-speech |
| `tools/` | Tool layer, scope checks, audit log |
| `memory/` | Chat history and notes search |
| `finetune/` | Fine-tuning pipeline (dataset, QLoRA training, eval and GGUF/Ollama export) |
| `docker/` | Kali image and lab |
| `docs/` | Hardware report, model bake-off, lab guide |
| `scripts/` | Setup, audit viewer, bake-off, TTS demo |
| `tests/` | Tests (`uv run pytest`) |

## Desktop GUI

A PySide6 window with chat, session search, model selector, notes search, activity log, scope view and voice mode.

```sh
uv run python -m gui.app                       # model from config.yaml
uv run python -m gui.app --model sentinel-ft-heretic
uv run python -m gui.app --voice               # start with voice mode on
```

Install the launcher (KDE menu and Desktop icon "Sentinel"; it starts with voice mode on, and text chat works too):

```sh
scripts/install_desktop.sh      # writes ~/.local/share/applications/*.desktop and copies them to ~/Desktop
scripts/uninstall_desktop.sh    # removes them
```

Risky actions open a red confirmation dialog. Only the exact word `confirm` approves. The Stop button is the kill switch.
Voice mode needs a microphone. In push-to-talk mode, use the Mic button or a KDE shortcut bound to `uv run python -m voice.ptt toggle`.

## Tests

```sh
uv run pytest -q
```

The tests do not need Docker, the model or a microphone. The stress suites in `tests/stress/` (about 1,600 edge cases for the scope checks, the agent loop, the GUI and voice) take several minutes, so they are skipped by default. Run them before a release:

```sh
uv run pytest -q -m stress tests/stress
```
