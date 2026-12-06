#!/usr/bin/env bash
# Sentinel one-command setup (Arch / CachyOS, Ubuntu / Debian, Fedora).
#
#   ./scripts/setup.sh            # full setup, asks before each system change
#   ./scripts/setup.sh --yes      # do not ask
#   ./scripts/setup.sh --no-lab   # skip the Kali image and lab containers
#   ./scripts/setup.sh --no-model # skip the LLM download
#   ./scripts/setup.sh --check    # only report what is missing, change nothing
#
# Safe to run again: every step checks first and skips work that is already done.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

YES=0 LAB=1 MODEL=1 CHECK=0
for arg in "$@"; do
  case "$arg" in
    -y|--yes) YES=1 ;;
    --no-lab) LAB=0 ;;
    --no-model) MODEL=0 ;;
    --check) CHECK=1 ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

bold() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
ok()   { printf '  \033[32mok\033[0m   %s\n' "$*"; }
todo() { printf '  \033[33mtodo\033[0m %s\n' "$*"; MISSING=$((MISSING + 1)); }
warn() { printf '  \033[31mfail\033[0m %s\n' "$*"; }
die()  { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }
MISSING=0

ask() {  # ask "question" -> 0 if yes
  [[ $YES == 1 ]] && return 0
  local r; read -r -p "  $1 [Y/n] " r </dev/tty || return 1
  [[ -z $r || $r =~ ^[Yy] ]]
}

# sudo: use a graphical password prompt when SUDO_ASKPASS is set (e.g. from Claude Code).
SUDO=(sudo)
[[ -n ${SUDO_ASKPASS:-} ]] && SUDO=(sudo -A)

# docker: work even before a re-login has applied the docker group.
docker_cmd() {
  if docker info >/dev/null 2>&1; then docker "$@"; else "${SUDO[@]}" docker "$@"; fi
}

cfg() {  # cfg llm.model -> value from config.yaml
  uv run --quiet python -c '
import sys, yaml
v = yaml.safe_load(open("config.yaml"))
for k in sys.argv[1].split("."):
    v = v[k]
print(v)' "$1"
}

# uv's own installer puts uv in ~/.local/bin, which is not always in PATH yet.
export PATH="$HOME/.local/bin:$PATH"

# Download an official install script to a temp file, then run it (no curl | sh).
run_installer() {  # run_installer URL [sh args...]
  local url="$1" f rc=0; shift
  f="$(mktemp)"
  curl -fsSL -o "$f" "$url" && sh "$f" "$@" || rc=$?
  rm -f "$f"; return $rc
}

# ---------------------------------------------------------------- system packages
bold "System packages"
# shellcheck disable=SC1091
[[ -r /etc/os-release ]] && . /etc/os-release
DISTRO=""
case " ${ID:-} ${ID_LIKE:-} " in
  *" arch "*|*" cachyos "*|*" manjaro "*|*" endeavouros "*) DISTRO=arch ;;
  *" fedora "*) DISTRO=fedora ;;
  *" ubuntu "*) DISTRO=ubuntu ;;
  *" debian "*) DISTRO=debian ;;
esac
[[ -n $DISTRO ]] || die "this script supports Arch, Ubuntu, Debian and Fedora (found: ${PRETTY_NAME:-unknown}). See README.md for manual steps."
ok "distro: ${PRETTY_NAME:-$DISTRO} ($DISTRO)"

# Windows: Sentinel runs in WSL2 (README "Windows (WSL2)").
WSL=0
if grep -qi microsoft /proc/sys/kernel/osrelease 2>/dev/null; then
  WSL=1
  ok "Windows Subsystem for Linux (WSL2)"
  if [[ -d /run/systemd/system ]]; then ok "systemd runs in WSL"
  else
    todo "systemd is off in WSL (Docker and Ollama services need it)"
    echo "       Put these 2 lines in /etc/wsl.conf, then run 'wsl --shutdown' in Windows and open Ubuntu again:"
    echo "         [boot]"
    echo "         systemd=true"
  fi
  [[ -e /mnt/wslg/PulseServer ]] && ok "WSLg sound server" \
    || todo "WSLg (GUI and sound) not found: update WSL with 'wsl --update' in Windows"
fi

case $DISTRO in
  arch)
    PKGS=(uv git curl openssl portaudio nftables docker docker-compose docker-buildx)
    # Ollama build: Vulkan for Intel/AMD iGPUs, CUDA for NVIDIA, plain CPU otherwise.
    if lspci 2>/dev/null | grep -qi 'vga.*nvidia\|3d.*nvidia'; then PKGS+=(ollama-cuda)
    elif command -v vulkaninfo >/dev/null || lspci 2>/dev/null | grep -qiE 'vga.*(intel|amd|ati)'; then PKGS+=(ollama-vulkan)
    else PKGS+=(ollama)
    fi
    pkg_has()     { pacman -Qq "$1" >/dev/null 2>&1; }
    pkg_install() { "${SUDO[@]}" pacman -S --needed --noconfirm "$@"; }
    ;;
  ubuntu|debian)
    # libportaudio2: microphone and speaker; libxcb-cursor0: Qt 6 GUI on X11/XWayland
    PKGS=(git curl ca-certificates openssl zstd libportaudio2 nftables)
    # Qt 6 GUI libraries. Desktop installs have most of them; WSL2 and minimal installs do not.
    # "a|b": either name (Ubuntu 24.04 renamed some libraries with a t64 suffix).
    PKGS+=(libgl1 libegl1 libxkbcommon0 libxkbcommon-x11-0 libfontconfig1 libfreetype6 "libglib2.0-0t64|libglib2.0-0"
           libdbus-1-3 libx11-xcb1 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-randr0 libxcb-sync1
           libxcb-xfixes0 libxcb-shape0 libxcb-xkb1 libxcb-image0 libxcb-render-util0)
    [[ $WSL == 1 ]] && PKGS+=(libasound2-plugins)   # ALSA -> WSLg PulseAudio (microphone and speaker)
    pkg_has()     { dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -q "install ok installed"; }
    pkg_install() { "${SUDO[@]}" apt-get update -qq && "${SUDO[@]}" apt-get install -y "$@"; }
    ;;
  fedora)
    PKGS=(git curl openssl zstd portaudio nftables)
    # Qt 6 GUI libraries (WSL2 and minimal installs do not have them)
    PKGS+=(mesa-libGL mesa-libEGL libxkbcommon libxkbcommon-x11 fontconfig freetype glib2 dbus-libs libX11-xcb
           xcb-util-cursor xcb-util-wm xcb-util-keysyms xcb-util-image xcb-util-renderutil)
    [[ $WSL == 1 ]] && PKGS+=(alsa-plugins-pulseaudio)
    pkg_has()     { rpm -q "$1" >/dev/null 2>&1; }
    pkg_install() { "${SUDO[@]}" dnf install -y "$@"; }
    ;;
esac

pkg_pick() {  # pkg_pick "a|b" -> the installed name, else the first name the package manager knows
  local alt
  IFS='|' read -ra ALTS <<< "$1"
  for alt in "${ALTS[@]}"; do pkg_has "$alt" && { echo "$alt"; return; }; done
  if [[ $DISTRO == ubuntu || $DISTRO == debian ]]; then
    for alt in "${ALTS[@]}"; do
      [[ -n $(apt-cache policy "$alt" 2>/dev/null | awk '/Candidate:/ && $2 != "(none)" {print $2}') ]] && { echo "$alt"; return; }
    done
  fi
  echo "${ALTS[0]}"
}

# Fresh package lists, so pkg_pick sees the real package names (not in --check mode: it changes nothing).
if [[ $CHECK == 0 && ( $DISTRO == ubuntu || $DISTRO == debian ) ]]; then "${SUDO[@]}" apt-get update -qq || true; fi

NEED=()
for p in "${PKGS[@]}"; do
  p="$(pkg_pick "$p")"
  if pkg_has "$p"; then ok "$p"; else todo "$p"; NEED+=("$p"); fi
done
if (( ${#NEED[@]} )) && [[ $CHECK == 0 ]]; then
  ask "Install ${NEED[*]} with the package manager?" && { pkg_install "${NEED[@]}" || warn "package install failed; continuing"; }
fi

if [[ $DISTRO != arch ]]; then
  # uv: the distros have no (or an old) package. Official installer, no sudo, into ~/.local/bin.
  if command -v uv >/dev/null; then ok "uv ($(uv --version 2>/dev/null))"
  else
    todo "uv (Python package manager)"
    if [[ $CHECK == 0 ]] && ask "Install uv with its official installer (astral.sh, into ~/.local/bin)?"; then
      run_installer https://astral.sh/uv/install.sh && ok "installed uv" || warn "uv install failed"
    fi
  fi

  # Docker Engine with the compose v2 plugin (`docker compose`). Distro packages first, else Docker's own repo.
  docker_ok() { command -v docker >/dev/null && docker compose version >/dev/null 2>&1; }
  if docker_ok; then ok "docker and docker compose ($(docker compose version --short 2>/dev/null))"
  else
    todo "docker with the compose plugin"
    if [[ $CHECK == 0 ]]; then
      # Use the distro's Docker only if it has compose v2 (Debian 12 has only the old compose v1).
      DPKGS=()
      case $DISTRO in
        ubuntu|debian)
          "${SUDO[@]}" apt-get update -qq || true
          cand() { apt-cache policy "$1" 2>/dev/null | awk '/Candidate:/ {print $2}'; }
          if [[ $(cand docker-compose-v2) != "" && $(cand docker-compose-v2) != "(none)" ]]; then DPKGS=(docker.io docker-compose-v2)
          elif [[ $(cand docker-compose) =~ ^2 ]]; then DPKGS=(docker.io docker-compose)
          fi
          [[ ${#DPKGS[@]} -gt 0 && $(cand docker-buildx) != "" && $(cand docker-buildx) != "(none)" ]] && DPKGS+=(docker-buildx)
          ;;
        fedora) DPKGS=(moby-engine docker-compose docker-buildx) ;;
      esac
      if (( ${#DPKGS[@]} )); then
        if ask "Install ${DPKGS[*]} from the distro?"; then
          pkg_install "${DPKGS[@]}" || warn "distro docker packages failed"
        fi
      else
        echo "  This distro has no Docker Compose v2 package."
      fi
      if ! docker_ok && ask "Install Docker Engine from Docker's official repository (get.docker.com)?"; then
        run_installer https://get.docker.com || warn "Docker install failed"
      fi
      docker_ok && ok "docker compose works" || warn "docker compose still does not work; see https://docs.docker.com/engine/install/"
    fi
  fi

  # Ollama: no distro package. Official installer (it adds the ollama systemd service and GPU support).
  if command -v ollama >/dev/null; then ok "ollama ($(ollama --version 2>/dev/null | awk '{print $NF}'))"
  else
    todo "ollama"
    if [[ $CHECK == 0 ]] && ask "Install Ollama with its official installer (ollama.com/install.sh, uses sudo)?"; then
      run_installer https://ollama.com/install.sh && ok "installed ollama" || warn "Ollama install failed"
    fi
  fi
fi

if [[ $CHECK == 1 ]] && ! command -v uv >/dev/null; then
  echo "  uv is missing, so the checks below that read config.yaml are skipped."
  echo "  $MISSING item(s) to do. Run without --check to fix them."
  exit 0
fi

# ---------------------------------------------------------------- services and groups
bold "Services"
for svc in docker ollama; do
  if [[ $svc == docker ]] && docker info >/dev/null 2>&1; then
    ok "docker answers ($(docker info --format '{{.OperatingSystem}}' 2>/dev/null))"; continue
  fi
  if [[ $svc == ollama ]] && curl -fs --max-time 3 http://127.0.0.1:11434/api/version >/dev/null 2>&1; then
    ok "ollama answers on 127.0.0.1:11434"; continue
  fi
  if systemctl is-active --quiet "$svc" 2>/dev/null; then ok "$svc is active"
  else
    todo "$svc is not active"
    if [[ $CHECK == 0 ]] && ask "Enable and start $svc?"; then
      "${SUDO[@]}" systemctl enable --now "$svc" || warn "could not start $svc; continuing"
    fi
  fi
done

# WSL: send ALSA (used by PortAudio) to the WSLg PulseAudio server, so the mic and speaker work.
if [[ $WSL == 1 && -e /mnt/wslg/PulseServer ]]; then
  if grep -qs "type pulse" "$HOME/.asoundrc"; then ok "~/.asoundrc sends sound to WSLg"
  elif [[ -e $HOME/.asoundrc ]]; then warn "~/.asoundrc exists and does not use pulse; Sentinel's mic may not work (see README)"
  else
    todo "~/.asoundrc (sound through WSLg)"
    if [[ $CHECK == 0 ]] && ask "Write ~/.asoundrc so sound goes through WSLg?"; then
      printf 'pcm.!default { type pulse fallback "sysdefault" }\nctl.!default { type pulse fallback "sysdefault" }\n' \
        > "$HOME/.asoundrc" && ok "wrote ~/.asoundrc"
    fi
  fi
fi

if id -nG "$USER" | grep -qw docker || getent group docker | grep -qw "$USER"; then
  ok "$USER is in the docker group"
  id -nG | grep -qw docker || echo "       (log out and in again so this session gets the group)"
else
  todo "$USER is not in the docker group"
  if [[ $CHECK == 0 ]] && ask "Add $USER to the docker group?"; then
    "${SUDO[@]}" usermod -aG docker "$USER"
    echo "       Log out and in again later. This script uses sudo for docker until then."
  fi
fi

# ---------------------------------------------------------------- python env
bold "Python environment"
if [[ $CHECK == 1 ]]; then
  [[ -d .venv ]] && ok ".venv exists" || todo ".venv (run: uv sync)"
else
  uv sync --quiet && ok "uv sync (pinned versions from uv.lock)"
fi
mkdir -p data/notes data/raw logs reports models

# ---------------------------------------------------------------- piper voice
bold "TTS voice"
VOICE="$(cfg voice.tts.piper_voice)"
VDIR="$(cfg voice.tts.voice_dir)"
if [[ -f "$VDIR/$VOICE.onnx" ]]; then ok "$VOICE"
else
  todo "$VOICE (about 60 MB)"
  if [[ $CHECK == 0 ]]; then
    uv run --quiet python -m piper.download_voices --download-dir "$VDIR" "$VOICE" && ok "downloaded $VOICE" \
      || warn "download of $VOICE failed; continuing"
  fi
fi

# Kokoro (default engine): model + voices from kokoro-onnx release model-files-v1.1, sha256-checked
KDIR="$(cfg voice.tts.kokoro_dir)"
KURL="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1"
declare -A KSHA=(
  [kokoro-v1.0.onnx]=beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a
  [voices-v1.0.bin]=bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d
)
mkdir -p "$KDIR"
for f in kokoro-v1.0.onnx voices-v1.0.bin; do
  if [[ -f "$KDIR/$f" ]] && echo "${KSHA[$f]}  $KDIR/$f" | sha256sum -c --quiet 2>/dev/null; then ok "kokoro $f"
  else
    todo "kokoro $f (kokoro-v1.0.onnx is about 325 MB)"
    if [[ $CHECK == 0 ]]; then
      curl -fsSL -o "$KDIR/$f.part" "$KURL/$f" && echo "${KSHA[$f]}  $KDIR/$f.part" | sha256sum -c --quiet \
        && mv "$KDIR/$f.part" "$KDIR/$f" && ok "downloaded kokoro $f" \
        || { rm -f "$KDIR/$f.part"; warn "kokoro $f download or checksum failed"; }
    fi
  fi
done

# ---------------------------------------------------------------- LLM
# The Sentinel fine-tunes are not in the Ollama registry. They are GGUF files on Hugging Face:
# https://huggingface.co/linkf-64/Project-Sentinel (gguf/). The script downloads one, checks its sha256,
# and makes the Ollama model from the Modelfile in data/ollama/.
HF_REPO="https://huggingface.co/linkf-64/Project-Sentinel/resolve/main/gguf"
declare -A HF_SHA=(
  [sentinel-ft]=c2cb9ab8e04bf637144f5274913400f1ab1a8fbe58861727190d3b7f103bb76d
  [sentinel-ft-heretic]=7fb9f651a38719492feb930edc059ae84bce2d043294f101b03c0395bf58065a
)

have_model() { ollama list 2>/dev/null | awk 'NR>1{sub(/:latest$/, "", $1); print $1}' | grep -qxF "$1"; }

hf_model() {  # hf_model sentinel-ft -> download the GGUF, check it, ollama create
  local name="$1" dir="models/gguf" gguf mf
  gguf="$dir/$name.gguf"; mf="$dir/$name.Modelfile"
  mkdir -p "$dir"
  if ! { [[ -f $gguf ]] && echo "${HF_SHA[$name]}  $gguf" | sha256sum -c --quiet 2>/dev/null; }; then
    echo "  Downloading $name.gguf (5.7 GB) from Hugging Face. You can stop and run the script again to resume."
    curl -fL -C - --retry 3 -o "$gguf.part" "$HF_REPO/$name.gguf" || { warn "download of $name failed"; return 1; }
    echo "  Checking sha256..."
    echo "${HF_SHA[$name]}  $gguf.part" | sha256sum -c --quiet \
      || { rm -f "$gguf.part"; warn "$name.gguf checksum is wrong; deleted it"; return 1; }
    mv "$gguf.part" "$gguf"
  fi
  sed "s|^FROM .*|FROM \"$ROOT/$gguf\"|" "data/ollama/$name.Modelfile" > "$mf"
  if ollama create "$name" -f "$mf"; then
    rm -f "$gguf" "$mf"   # Ollama keeps its own copy
    ok "made Ollama model $name"
  else
    warn "ollama create $name failed (the GGUF stays in $dir)"; return 1
  fi
}

get_model() {  # get_model NAME "why" -> make sure Ollama has the model
  local name="$1" why="$2"
  if have_model "$name"; then ok "$name"; return 0; fi
  if [[ -n ${HF_SHA[$name]:-} ]]; then
    todo "$name (5.7 GB from Hugging Face, $why)"
    [[ $CHECK == 0 ]] && ask "Download $name from Hugging Face?" && hf_model "$name"
  else
    todo "$name (about 6-7 GB, $why)"
    if [[ $CHECK == 0 ]] && ask "Run ollama pull $name?"; then
      ollama pull "$name" && ok "pulled $name" || warn "ollama pull $name failed; continuing"
    fi
  fi
  return 0
}

bold "LLM"
if [[ $MODEL == 1 ]]; then
  MODEL_NAME="$(cfg llm.model)"
  BASE_URL="$(cfg llm.base_url)"
  if [[ $BASE_URL != *127.0.0.1:11434* && $BASE_URL != *localhost:11434* ]]; then
    ok "llm.base_url is $BASE_URL (not local Ollama), so no model download"
  elif ! command -v ollama >/dev/null; then
    warn "ollama is not installed; the model step is skipped"
  else
    get_model "$MODEL_NAME" "the default model"
    [[ $MODEL_NAME != sentinel-ft-heretic ]] && get_model sentinel-ft-heretic "the only model for Kali mode"
  fi
else
  echo "  skipped (--no-model)"
fi

# ---------------------------------------------------------------- lab
bold "Kali container and lab"
if [[ $LAB == 1 ]]; then
  if docker_cmd image inspect sentinel-kali:latest >/dev/null 2>&1; then ok "sentinel-kali image"
  else
    todo "sentinel-kali image (about 5.7 GB, needs internet)"
    if [[ $CHECK == 0 ]] && ask "Build the Kali image now?"; then
      docker_cmd compose -f docker/docker-compose.yml build kali || warn "Kali image build failed; continuing"
    fi
  fi
  if [[ $CHECK == 0 ]]; then
    echo "  Lab targets: juice (Juice Shop), dvwa (DVWA + DB), msf2 (Metasploitable 2), all"
    if ask "Start Kali and all lab targets now?"; then
      docker_cmd compose -f docker/docker-compose.yml --profile all up -d || warn "lab start failed; continuing"
    else
      docker_cmd compose -f docker/docker-compose.yml up -d kali || warn "Kali start failed; continuing"
    fi
  fi
  if [[ $(docker_cmd info --format '{{.OperatingSystem}}' 2>/dev/null) == "Docker Desktop" ]]; then
    ok "lab -> host firewall not needed: with Docker Desktop, the lab network is inside Docker Desktop's own VM"
  elif systemctl is-enabled sentinel-lab-firewall.service >/dev/null 2>&1; then ok "lab -> host firewall"
  else
    todo "lab -> host firewall (lab boxes can reach host services on 172.30.0.1)"
    if [[ $CHECK == 0 ]] && ask "Block the lab from reaching this host (sudo, nftables + systemd unit)?"; then
      sudo scripts/lab_firewall.sh install || warn "lab firewall install failed; continuing"
    fi
  fi
else
  echo "  skipped (--no-lab)"
fi

# ---------------------------------------------------------------- web search (SearXNG)
bold "Web search (SearXNG)"
SX=docker/searxng
if [[ -f $SX/.env ]]; then ok "$SX/.env (secret)"
else
  todo "$SX/.env (secret)"
  [[ $CHECK == 0 ]] && (umask 077; printf 'SEARXNG_SECRET=%s\n' "$(openssl rand -hex 32)" > "$SX/.env") && ok "made $SX/.env"
fi
if docker_cmd ps --format '{{.Names}}' 2>/dev/null | grep -qx sentinel-searxng; then ok "sentinel-searxng is running (127.0.0.1:8888)"
else
  todo "sentinel-searxng container (image about 200 MB)"
  if [[ $CHECK == 0 ]] && ask "Start the local SearXNG search server now?"; then
    docker_cmd compose -f $SX/docker-compose.yml up -d && ok "started sentinel-searxng" \
      || warn "SearXNG start failed; continuing"
  fi
fi

# ---------------------------------------------------------------- notes index and tests
bold "Notes index"
if [[ $CHECK == 0 ]]; then
  uv run --quiet python -m memory.cli reindex && ok "notes indexed (data/notes)" \
    || warn "notes reindex failed; continuing"
fi

bold "Tests"
if [[ $CHECK == 0 ]]; then
  uv run pytest -q --no-header 2>&1 | tail -1 || true
fi

bold "Done"
if [[ $CHECK == 1 ]]; then
  echo "  $MISSING item(s) to do. Run without --check to fix them."
else
  cat <<'EOF'
  Text chat:   uv run python main.py --text
  Voice:       uv run python main.py --voice
  Audit log:   uv run python scripts/audit_view.py
  Lab docs:    docs/lab.md
EOF
fi
