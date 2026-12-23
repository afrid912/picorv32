#!/usr/bin/env bash
# Run one or more hardware CI checks. Same command on a laptop, a server or a GitHub runner.
#
#   ci/run_check.sh <check> [<check> ...]
#   checks: filelist lint synth sdc-syntax sdc-rules sdc-ports   (or: rtl, sdc, all)
#
# Settings: ci/ci_control.cfg (or the file named by $CI_CONTROL).
# Results:  $CI_OUT/<check>.json, $CI_OUT/summary.md, tool logs in $CI_OUT/.
# Exit:     0 = all passed (warnings allowed), 1 = at least one check failed, 2 = setup error.
set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT" || exit 2
CFG=${CI_CONTROL:-ci/ci_control.cfg}
[ -f "$CFG" ] || { echo "ERROR: control file $CFG not found" >&2; exit 2; }

set -a                      # export every setting so the Python checks can read them
# shellcheck disable=SC1090
source "$CFG"
set +a

[ $# -gt 0 ] || { sed -n '2,10p' "$0"; exit 2; }

checks=()
for c in "$@"; do
  case "$c" in
    rtl) checks+=(filelist lint synth) ;;
    sdc) checks+=(sdc-syntax sdc-rules sdc-ports) ;;
    all) checks+=(filelist lint synth sdc-syntax sdc-rules sdc-ports) ;;
    filelist|lint|synth|sdc-syntax|sdc-rules|sdc-ports) checks+=("$c") ;;
    *) echo "ERROR: unknown check '$c'" >&2; exit 2 ;;
  esac
done

mkdir -p "$CI_OUT"
rc=0
for c in "${checks[@]}"; do
  echo "=== $c"
  python3 ci/lib/checks.py "$c" || rc=1
done
exit $rc
