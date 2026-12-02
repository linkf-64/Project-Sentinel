#!/usr/bin/env bash
# Sentinel one-command setup (Arch / CachyOS).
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

# ---------------------------------------------------------------- system packages
bold "System packages"
command -v pacman >/dev/null || die "this script supports Arch-based systems (pacman). See README.md for manual steps."

PKGS=(uv git portaudio docker docker-compose docker-buildx)
# Ollama build: Vulkan for Intel/AMD iGPUs, CUDA for NVIDIA, plain CPU otherwise.
if lspci 2>/dev/null | grep -qi 'vga.*nvidia\|3d.*nvidia'; then PKGS+=(ollama-cuda)
elif command -v vulkaninfo >/dev/null || lspci 2>/dev/null | grep -qiE 'vga.*(intel|amd|ati)'; then PKGS+=(ollama-vulkan)
else PKGS+=(ollama)
fi

NEED=()
for p in "${PKGS[@]}"; do
  if pacman -Qq "$p" >/dev/null 2>&1; then ok "$p"; else todo "$p"; NEED+=("$p"); fi
done
if (( ${#NEED[@]} )) && [[ $CHECK == 0 ]]; then
  ask "Install ${NEED[*]} with pacman?" && "${SUDO[@]}" pacman -S --needed --noconfirm "${NEED[@]}"
fi

# ---------------------------------------------------------------- services and groups
bold "Services"
for svc in docker ollama; do
  if systemctl is-active --quiet "$svc"; then ok "$svc is active"
  else
    todo "$svc is not active"
    if [[ $CHECK == 0 ]] && ask "Enable and start $svc?"; then
      "${SUDO[@]}" systemctl enable --now "$svc" || warn "could not start $svc; continuing"
    fi
  fi
done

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
bold "LLM"
if [[ $MODEL == 1 ]]; then
  MODEL_NAME="$(cfg llm.model)"
  BASE_URL="$(cfg llm.base_url)"
  if [[ $BASE_URL != *127.0.0.1:11434* && $BASE_URL != *localhost:11434* ]]; then
    ok "llm.base_url is $BASE_URL (not local Ollama), so no model download"
  elif ollama list 2>/dev/null | awk 'NR>1{print $1}' | grep -qxF "$MODEL_NAME"; then
    ok "$MODEL_NAME"
  else
    todo "$MODEL_NAME (about 6-7 GB)"
    if [[ $CHECK == 0 ]] && ask "Try ollama pull $MODEL_NAME?"; then
      if ollama pull "$MODEL_NAME"; then ok "pulled $MODEL_NAME"
      else
        warn "ollama pull $MODEL_NAME failed. A local fine-tune such as sentinel-ft is not in the Ollama registry."
        echo "       Build it with the finetune export step (finetune/export.py),"
        echo "       or pull the base model: ollama pull hf.co/mradermacher/Huihui-Qwen3.5-9B-abliterated-GGUF:Q4_K_M"
        echo "       and set llm.model to that name in config.yaml. Continuing with the other steps."
      fi
    fi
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
  if systemctl is-enabled sentinel-lab-firewall.service >/dev/null 2>&1; then ok "lab -> host firewall"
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
