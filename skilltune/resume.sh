#!/usr/bin/env bash
# Resume (or start) SkillOpt runs in the background; SkillOpt continues from runs/<model>/runtime_state.json.
#   skilltune/resume.sh sentinel-ft-heretic [more models]
cd "$(dirname "$0")" || exit 1
mkdir -p runs
setsid nohup ./run_all.sh "$@" >> runs/all.log 2>&1 < /dev/null &
echo "started: $*"
