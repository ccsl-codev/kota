#!/usr/bin/env bash
# KOTA step 2, tokens: prepare a cregit-token-pipeline run of one release, then start it
# detached with cstart (setsid), so the harness cannot kill it.
#
#   scripts/run_tokens.sh --tag v7.3 --seed <earlier work dir> [--memory-limit 6GB] ...
#   scripts/run_tokens.sh --tag v7.3 --dry-run      # write the run directory, print, stop
#   scripts/run_tokens.sh --force ...               # start below the memory estimate
#
# Every other flag goes to `python -m kota.stages.tokens prepare` (see its --help). The run
# directory is <work-root>/runs/<tag>/tokens; ctp writes metrics.tsv, resources.tsv, state/
# and its log under ctp/ there, and resources.tsv, metrics.tsv and ctp.log link to them.
# Cost rows after the run: python -m kota.stages.tokens cost --run-dir <dir> --release <tag>
set -euo pipefail

KOTA_DIR=$(cd "$(dirname "$0")/.." && pwd -P)
DRY_RUN=0
FORCE=0
ARGS=()
for a in "$@"; do
    case "$a" in
        --dry-run) DRY_RUN=1 ;;
        --force) FORCE=1 ;;
        -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
        *) ARGS+=("$a") ;;
    esac
done

out=$(cd "$KOTA_DIR" && env -u LD_LIBRARY_PATH UV_PYTHON_PREFERENCE=managed \
    uv run --quiet --python 3.12 python -m kota.stages.tokens prepare "${ARGS[@]}")
field() { python3 -I -c 'import json,sys; print(json.loads(sys.argv[1])[sys.argv[2]])' "$out" "$1"; }
run_dir=$(field run_dir)
launch=$(field launch)
peak=$(field expected_peak_gb)

echo "run dir:   $run_dir"
echo "from step: $(field from_step)"
echo "command:   $(field command)"

avail_gb=$(awk '/^MemAvailable:/ {printf "%.1f", $2 / 1048576}' /proc/meminfo)
echo "memory:    expected peak ${peak} GB, MemAvailable ${avail_gb} GB"

if [ "$DRY_RUN" = 1 ]; then
    echo "dry run: not started. Start it with: bash $launch"
    exit 0
fi
if awk -v a="$avail_gb" -v p="$peak" 'BEGIN { exit !(a < p) }'; then
    echo "refusing to start: MemAvailable ${avail_gb} GB is below the expected peak ${peak} GB." >&2
    echo "Free memory, lower --memory-limit or --blame-jobs, or pass --force." >&2
    exit 1
fi

date -u +%Y-%m-%dT%H:%M:%SZ > "$run_dir/started-at"
bash "$launch"
echo "ledgers:   $run_dir/resources.tsv  $run_dir/metrics.tsv  $run_dir/ctp.log"
