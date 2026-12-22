#!/bin/bash
# Runs the correlation tests on each .bin file in ./binaries (or ./bins).
# Results: correlation_results/<file>.txt
set -euo pipefail

CORRELATION="${CORRELATION:-/usr/local/bin/test_lib/correlation}"
RESULTS_DIR=correlation_results

shopt -s nullglob
if [ -d binaries ]; then
    FILES=( binaries/*.bin )
elif [ -d bins ]; then
    FILES=( bins/*.bin )
else
    echo "No binaries directory found."
    exit 1
fi
if [ ${#FILES[@]} -eq 0 ]; then
    echo "No .bin files found in the binaries directory."
    exit 1
fi

# One single-threaded process per file, at most one per core.
# CORRELATION_CORES overrides the number of cores to use.
MAX_JOBS=${CORRELATION_CORES:-$(nproc)}
echo "Correlation: ${#FILES[@]} files, up to $MAX_JOBS in parallel"

# A failed file does not stop the others: its name is written to correlation_failed.txt and
# the script exits with an error at the end
mkdir -p "$RESULTS_DIR" output_logs
FAILED=output_logs/correlation_failed.txt
rm -f "$FAILED"

for i in "${FILES[@]}"; do
    name=$(basename "${i%.bin}")
    result="$RESULTS_DIR/$name.txt"
    {
        # The result of a previous run must not be taken for the one of a failed file
        rm -f "$result"
        if "$CORRELATION" "$i" > "$result.tmp"; then
            mv "$result.tmp" "$result"
        else
            rm -f "$result.tmp"
            echo "$name" >> "$FAILED"
        fi
    } &
    while (( $(jobs -r | wc -l) >= MAX_JOBS )); do
        wait -n || true
    done
done
wait

if [ -s "$FAILED" ]; then
    echo "Correlation failed for: $(tr '\n' ' ' < "$FAILED")" >&2
    exit 1
fi
