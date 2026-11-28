#!/usr/bin/env bash
# Run SkillOpt for all three models, one after the other. Logs: skilltune/runs/<model>.log
set -uo pipefail
# Keep the laptop awake while the runs work (KDE suspends an idle laptop and pauses the run).
if [ -z "${SKILLTUNE_INHIBITED:-}" ] && command -v systemd-inhibit >/dev/null; then
  SKILLTUNE_INHIBITED=1 exec systemd-inhibit --what=sleep:idle --who=Sentinel-SkillOpt --why="SkillOpt runs" --mode=block "$0" "$@"
fi
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HERE/runs"
for m in "$@"; do
  echo "=== $m start $(date '+%F %T')"
  if "$HERE/run.sh" "$m" > "$HERE/runs/$m.log" 2>&1; then echo "=== $m done $(date '+%F %T')"
  else echo "=== $m FAILED (exit $?) $(date '+%F %T'), see runs/$m.log"; fi
done
