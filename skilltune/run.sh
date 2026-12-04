#!/usr/bin/env bash
# Tune Sentinel's skill text for one model with SkillOpt (optimizer: Claude via `claude -p`).
#   skilltune/run.sh sentinel-ft-heretic | sentinel-ft | qwen3.5-9b   [--cfg-options key=value ...]
# Only the skill text changes. The script checks that the Ollama model digests are the same
# before and after the run, and stops with an error if one changed.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SO="${SKILLOPT_DIR:-$HOME/.local/share/sentinel-skillopt/SkillOpt}"
M="${1:?model: sentinel-ft-heretic | sentinel-ft | qwen3.5-9b}"; shift
SRC="$HERE/configs/$M.yaml"; [ -f "$SRC" ] || { echo "no config $SRC" >&2; exit 1; }
# the configs hold @ROOT@ / @SKILLOPT@ placeholders; fill in this computer's paths
CFG="$(mktemp --suffix=.yaml)"; trap 'rm -f "$CFG"' EXIT
sed -e "s#@ROOT@#$(dirname "$HERE")#g" -e "s#@SKILLOPT@#$SO#g" "$SRC" > "$CFG"
export CLAUDE_CLI_BIN="${CLAUDE_CLI_BIN:-$(command -v claude || ls -d "$HOME"/.local/share/zed/external_agents/registry/claude-acp/*/claude 2>/dev/null | tail -1)}"
[ -x "$CLAUDE_CLI_BIN" ] || { echo "claude CLI not found; set CLAUDE_CLI_BIN" >&2; exit 1; }
export CLAUDE_SETTING_SOURCES=project     # keep the user's own Claude settings and CLAUDE.md out of the optimizer

digests() { curl -sf http://127.0.0.1:11434/api/tags | python3 -c \
  "import json,sys;[print(m['name'],m['digest']) for m in sorted(json.load(sys.stdin)['models'],key=lambda m:m['name'])]"; }
before=$(digests)
cd "$SO"
"$SO/.venv/bin/python" "$HERE/run_train.py" --config "$CFG" "$@"
after=$(digests)
if [ "$before" != "$after" ]; then echo "ERROR: an Ollama model digest changed during the run" >&2; diff <(echo "$before") <(echo "$after") >&2; exit 2; fi
echo "model digests unchanged"
