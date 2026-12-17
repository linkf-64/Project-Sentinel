# Project: Sentinel v1.0

Sentinel is a local, voice-driven security assistant. It operates offline on your computer.

- It listens with push-to-talk, transcribes your speech, and speaks its replies.
- It runs security tools in an isolated Kali Linux container.
- It searches your own notes and gives citations.
- A local LLM (Qwen3.5 9B abliterated, through Ollama) gives the answers.

Every network action goes through `scope.yaml`. Every action goes into `logs/audit.jsonl`.

**Intended use:** authorized penetration testing of systems that you own or have written permission to test, CTFs, and lab practice. Do not use Sentinel against other systems.

## Models and Hugging Face

The app and the fine-tuned models are also on Hugging Face: [linkf-64/Project-Sentinel](https://huggingface.co/linkf-64/Project-Sentinel).

| File | Ollama name | Size | Description |
|---|---|---|---|
| [`gguf/sentinel-ft.gguf`](https://huggingface.co/linkf-64/Project-Sentinel/blob/main/gguf/sentinel-ft.gguf) | `sentinel-ft` | 5.7 GB | Sentinel fine-tune of Qwen3.5 9B |
| [`gguf/sentinel-ft-heretic.gguf`](https://huggingface.co/linkf-64/Project-Sentinel/blob/main/gguf/sentinel-ft-heretic.gguf) | `sentinel-ft-heretic` | 5.7 GB | The same fine-tune, abliterated (Heretic) |

`./scripts/setup.sh` downloads both models, checks their SHA-256 and makes the Ollama models. You do not need the steps below unless you want to do it by hand.

To load a model into Ollama by hand:

1. Download the GGUF file:

   ```sh
   hf download linkf-64/Project-Sentinel gguf/sentinel-ft.gguf --local-dir .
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
| Operating system | Linux: Arch Linux / CachyOS, Ubuntu 22.04 or later, Debian 12 or later, or Fedora 42 or later. Windows 10 or 11 through WSL2 (see [Windows (WSL2)](#windows-wsl2)). macOS is not supported. |
| RAM | 16 GB |
| Free disk space | 35 GB (2 models 11.4 GB, Kali image 5.7 GB, lab images 4 GB, voice 0.4 GB, plus room for one model download) |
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

The script finds your distro, installs the system packages, makes the Python environment, downloads the voice and the two Sentinel models, builds the Kali container image, starts the lab, indexes your notes, and does the tests.

You do not need a Kali VM. Kali mode uses a Docker container by default. See [Modes and Kali](#modes-and-kali).

Where the script gets each part:

| Part | Arch / CachyOS | Ubuntu / Debian | Fedora |
|---|---|---|---|
| System packages | `pacman` | `apt` | `dnf` |
| Docker and `docker compose` | `pacman` | `apt` (`docker.io`). If `docker compose` does not work after that, the script offers Docker's official repository (get.docker.com). | `dnf` (`moby-engine`), with the same fallback |
| uv (Python) | `pacman` | Official installer (astral.sh), into `~/.local/bin` | Official installer (astral.sh), into `~/.local/bin` |
| Ollama | `pacman` (CUDA, Vulkan or CPU build) | Official installer (ollama.com) | Official installer (ollama.com) |

The script asks before it runs each installer. It downloads the installer to a temporary file first, and it does not pipe it into a shell.

On other distros, install these parts yourself: git, curl, PortAudio, Docker with the compose plugin, uv and Ollama. Then do `./scripts/setup.sh --check` to see what is missing.

Other options:

| Command | Result |
|---|---|
| `./scripts/setup.sh --check` | Shows what is not done. It changes nothing. |
| `./scripts/setup.sh --yes` | Does all steps without questions. |
| `./scripts/setup.sh --no-lab` | Does not build or start the lab. |
| `./scripts/setup.sh --no-model` | Does not download the LLM. |

You can do the setup script again at any time. It skips steps that are complete.

## Windows (WSL2)

On Windows, Sentinel runs in Ubuntu inside WSL2. Windows shows the Sentinel window and plays its voice (WSLg). The setup is the same as on Ubuntu.

| Item | Requirement |
|---|---|
| Windows | Windows 11, or Windows 10 version 22H2 with the current WSL from the Microsoft Store |
| RAM | 16 GB. Give WSL at least 12 GB (step 3). |
| GPU | NVIDIA: Ollama uses the GPU through the Windows driver. Intel and AMD: Ollama runs on the CPU only, so the answers are slower. |

**NOTE:** Native Windows (without WSL2) is not supported.

### Install

1. Open PowerShell as administrator, and install Ubuntu:

   ```powershell
   wsl --install -d Ubuntu-24.04
   ```

2. Restart Windows if it asks. Open "Ubuntu 24.04" from the Start menu, and make your Linux user name and password.
3. Give WSL more memory. By default, it gets only half of your RAM. Make the file `%UserProfile%\.wslconfig` with this text:

   ```ini
   [wsl2]
   memory=12GB
   ```

4. In PowerShell, update and restart WSL:

   ```powershell
   wsl --update
   wsl --shutdown
   ```

5. Open Ubuntu again. Get Sentinel and do the setup script:

   ```sh
   git clone https://github.com/linkf-64/Project-Sentinel.git ~/sentinel
   cd ~/sentinel
   ./scripts/setup.sh
   ```

   Keep Sentinel in your Linux home folder (`~`). Do not put it in `/mnt/c`, because file access there is much slower.

6. Start Sentinel from the Ubuntu terminal:

   ```sh
   cd ~/sentinel
   uv run python -m gui.app
   ```

The setup script finds WSL. It also does these steps for WSL:

- It checks that systemd runs. New Ubuntu installs in WSL have systemd on. If it is off, the script tells you how to turn it on.
- It installs the ALSA PulseAudio plugin, and it writes `~/.asoundrc`. Then the microphone and the speaker go through WSLg.
- It accepts Docker Desktop, if you use Docker Desktop with WSL integration. You do not need Docker Desktop: the script can install Docker inside Ubuntu.

If the microphone does not work, open Windows Settings > Privacy & security > Microphone, and turn on "Let desktop apps access your microphone".

### Push-to-talk shortcut on Windows

A Windows desktop shortcut can send the push-to-talk command into WSL.

1. In Ubuntu, get the full path of `uv`:

   ```sh
   command -v uv
   ```

2. In PowerShell, get the name of your WSL distro with `wsl -l -v`.
3. On the Windows desktop, right-click and select New > Shortcut.
4. Type this as the location. Replace `Ubuntu-24.04`, `/home/me/.local/bin/uv` and `/home/me/sentinel` with your values:

   ```
   C:\Windows\System32\wsl.exe -d Ubuntu-24.04 -- /home/me/.local/bin/uv run --project /home/me/sentinel python -m voice.ptt toggle
   ```

5. Name it "Sentinel talk", and click Finish.
6. Right-click the shortcut, and select Properties.
7. Set "Shortcut key" (for example `Ctrl+Alt+Space`), and set "Run" to "Minimized". Click OK.
8. Do steps 3 to 7 again with `kill` in place of `toggle`, for the kill switch.

You can also use the Mic button and the Stop button in the Sentinel window.

### Limits on Windows

- Kali mode uses the Docker backend. The `vm` backend (libvirt) does not work in WSL.
- With Docker Desktop, the lab network is inside Docker Desktop's own VM. The lab firewall script is not necessary there.
- The voice delay can be higher than on Linux, because sound goes through WSLg.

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

1. Start push-to-talk. Wayland has no global hotkey, so bind a desktop shortcut to `uv run python -m voice.ptt toggle` (see [Push-to-talk shortcut](#push-to-talk-shortcut)). Or use the Mic button in the GUI.
2. Speak.
3. Start the same command again to stop. Sentinel transcribes, thinks and speaks.

How to stop Sentinel:

- In `push_to_talk` mode, "Sentinel, stop" is heard only after you press push-to-talk.
- The instant kill switch is the PTT socket `kill` command (`uv run python -m voice.ptt kill`, bind it to a second shortcut) or the Stop button in the GUI.
- In always-on modes (`wakeword`, `both`, `always`), "Sentinel, stop" works at any time.

See `voice/README.md` for more about the push-to-talk socket.

### Push-to-talk shortcut

Desktop shortcuts do not always use your shell's `PATH`. So use the full path of `uv`. Get it with `command -v uv`. In the commands below, replace `/full/path/to/uv` and `/path/to/sentinel`.

| Shortcut | Command |
|---|---|
| Talk (toggle) | `/full/path/to/uv run --project /path/to/sentinel python -m voice.ptt toggle` |
| Kill switch | `/full/path/to/uv run --project /path/to/sentinel python -m voice.ptt kill` |

KDE Plasma:

1. Open System Settings > Keyboard > Shortcuts.
2. Click Add New > Command or Script.
3. Paste the Talk command, and set a key, for example `Ctrl+Alt+Space`.
4. Do steps 2 and 3 again for the Kill switch command.

GNOME (Ubuntu, Debian, Fedora):

1. Open Settings > Keyboard > View and Customize Shortcuts > Custom Shortcuts.
2. Click Add Shortcut (`+`).
3. Type the name "Sentinel talk", paste the Talk command, and set a key.
4. Do steps 2 and 3 again for the Kill switch command.

### Example requests

- "Scan the lab web server."
- "Enumerate DVWA."
- "What did my notes say about Kerberoasting?"
- "Search exploits for vsftpd 2.3.4."

## Modes and Kali

Sentinel has 2 modes. Select the mode with the switch in the app, or with `--mode` on the command line.

| Mode | What it does | Models |
|---|---|---|
| Regular mode | A general assistant. It has notes search and web search. It has no Kali tools and no scans. | All models |
| Kali mode | A pentest copilot. It runs Kali tools against the lab. Every target goes through `scope.yaml`. | `sentinel-ft-heretic` only |

```sh
uv run python -m gui.app --mode kali
uv run python main.py --text --mode kali
```

### Where the Kali tools run

Set `tools.kali.backend` to select where the Kali tools run. There are 3 backends.

| Backend | What you need | Use it when |
|---|---|---|
| `docker` (default) | Docker. `setup.sh` builds the `sentinel-kali` image (5.7 GB). | You want Kali mode to work with no more setup. |
| `vm` | A libvirt/KVM Kali VM that you make yourself. See the steps below. | You want a full Kali desktop that you can also use by hand. |
| `local` | Sentinel installed inside Kali Linux. | Your computer or VM already runs Kali. |

With the `docker` backend, Kali mode starts the `sentinel-kali` container for you. The container is on the isolated lab network at `172.30.0.5`. To stop it, run `docker stop sentinel-kali`.

`tools.kali.autostart` controls what Kali mode starts:

| Value | Result |
|---|---|
| `kali` (default) | Only Kali. Start the lab targets yourself (see [Lab](#lab)). |
| `all` | Kali and all lab targets. They need about 3 GB more RAM. |
| `off` | Nothing. You start Kali yourself. |

### Settings for one computer only

Put settings that apply only to your computer in `config.local.yaml`. Git ignores this file, and Sentinel merges it over `config.yaml`. Example:

```yaml
tools:
  kali:
    backend: "vm"
    vm:
      user: "myuser"
```

### Optional: use a Kali VM

Do these steps only if you want the `vm` backend.

1. Install libvirt and Virtual Machine Manager, then start libvirt:

   ```sh
   # Arch / CachyOS
   sudo pacman -S libvirt qemu-desktop virt-manager dnsmasq
   # Ubuntu / Debian
   sudo apt install libvirt-daemon-system qemu-kvm virt-manager dnsmasq-base
   # Fedora
   sudo dnf install @virtualization
   ```

   Then start libvirt, and add yourself to the `libvirt` group:

   ```sh
   sudo systemctl enable --now libvirtd
   sudo usermod -aG libvirt "$USER"
   ```

2. Log out and log in again.
3. In Virtual Machine Manager, make a Kali Linux VM. The default name is `kali-linux`, but you can use a different name. Use the "Installer" or the "QEMU" image from kali.org. Give it at least 4 GB RAM.
4. Give the VM a first network card on the `default` NAT network. Sentinel connects over SSH through this card.
5. Start the lab bridge, so that the second card has a network to join:

   ```sh
   docker compose -f docker/docker-compose.yml --profile vm up -d labdhcp
   ```

6. Add a second network card. Set "Network source" to "Bridge device", the device name to `br-sentinel`, and the MAC address to `52:54:00:30:00:06`. The `labdhcp` container gives the address `172.30.0.6` to this MAC address only.
7. Start the VM, and log in.
8. In the VM, start SSH:

   ```sh
   sudo systemctl enable --now ssh
   ```

9. Connect Sentinel to your VM. The script asks for your VM name and your VM login user, copies an SSH key into the VM, and writes your settings to `config.local.yaml`:

   ```sh
   scripts/vm_setup.sh
   ```

   Each user connects their own VM. `config.local.yaml` is git-ignored, so your VM name, user and address stay on your computer.

10. Start Sentinel in Kali mode. It starts the VM, opens its window, and waits for SSH. Then it checks that the VM has the lab address `172.30.0.6`.

If a step fails, Sentinel tells you which one: no IP address, SSH off, or the key not accepted. To shut down the VM when you leave Kali mode, set `tools.kali.vm.shutdown_on_leave` to `ask`, `always` or `never`.

**CAUTION:** The VM has internet through its NAT card. Only the scope check stops a tool from reaching the internet. Keep the scope check on, and do not add networks to `scope.yaml` that you do not own.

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

**CAUTION:** Metasploitable 2 and DVWA are vulnerable on purpose. Do not publish their ports, and do not connect them to another network.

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

- To use a different Ollama model, change `llm.model`.
- To use a different server (llama-server, vLLM, a server on another computer, or a cloud endpoint), change `llm.base_url` and `llm.model`. The server must support the OpenAI `/v1/chat/completions` API.
- To use an API key, set `llm.api_key_env` to the name of an environment variable. Put the key in that variable. Do not put keys in `config.yaml`.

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

Lint (the rules are in `pyproject.toml` under `[tool.ruff]`):

```sh
uv run ruff check .
```
