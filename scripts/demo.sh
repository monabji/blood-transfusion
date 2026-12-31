#!/usr/bin/env bash
set -euo pipefail

# Blood Transfusion — ~20-second terminal demo
# Showcases: audit -> status (safe preview of on) -> tune -> inspect --cache-diff -> receipt --png
#
# Usage:
#   ./scripts/demo.sh [--fast] [--safe] [--live] [--binary ./transfusion] [--out receipt.png]

BINARY="./transfusion"
FAST=0
SAFE=1
RECEIPT_OUT="receipt.png"

usage() {
    cat <<'EOF'
Blood Transfusion terminal demo (~20s paced)

Usage:
  ./scripts/demo.sh [OPTIONS]

Options:
  --fast              Disable sleep pacing (for CI / quick verification)
  --safe              Read-only demo mode; never mutates user configs (default)
  --live              Run `on --mode=balanced` instead of read-only `status`
  --binary <path>     Path to transfusion binary (default: ./transfusion)
  --out <path>        Output path for PNG receipt card (default: receipt.png)
  -h, --help          Show this help message
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --fast)
            FAST=1
            shift
            ;;
        --safe)
            SAFE=1
            shift
            ;;
        --live)
            SAFE=0
            shift
            ;;
        --binary)
            [ $# -ge 2 ] || { printf 'error: --binary requires a value\n' >&2; exit 2; }
            BINARY="$2"
            shift 2
            ;;
        --binary=*)
            BINARY="${1#*=}"
            shift
            ;;
        --out)
            [ $# -ge 2 ] || { printf 'error: --out requires a value\n' >&2; exit 2; }
            RECEIPT_OUT="$2"
            shift 2
            ;;
        --out=*)
            RECEIPT_OUT="${1#*=}"
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            printf 'error: unknown option: %s (run with --help for usage)\n' "$1" >&2
            exit 2
            ;;
    esac
done

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
    C_RESET=$'\033[0m'
    C_BOLD=$'\033[1m'
    C_DIM=$'\033[2m'
    C_RED=$'\033[38;5;203m'
    C_CYAN=$'\033[38;5;81m'
    C_GREEN=$'\033[38;5;114m'
    C_YELLOW=$'\033[38;5;221m'
else
    C_RESET=""
    C_BOLD=""
    C_DIM=""
    C_RED=""
    C_CYAN=""
    C_GREEN=""
    C_YELLOW=""
fi

pause() {
    local secs="$1"
    if [ "$FAST" -eq 0 ]; then
        sleep "$secs"
    fi
}

banner() {
    printf '\n%s%s====================================================================%s\n' "$C_RED" "$C_BOLD" "$C_RESET"
    printf '%s%s  BLOOD TRANSFUSION%s  %sSub-millisecond prompt-cache-aware LLM proxy%s\n' "$C_RED" "$C_BOLD" "$C_RESET" "$C_DIM" "$C_RESET"
    printf '%s%s====================================================================%s\n' "$C_RED" "$C_BOLD" "$C_RESET"
    if [ "$SAFE" -eq 1 ]; then
        printf '%sMode: read-only safe preview (no user config files modified)%s\n' "$C_DIM" "$C_RESET"
    fi
}

step_header() {
    local idx="$1"
    local title="$2"
    local cmd_display="$3"
    printf '\n%s%s[%s/5] %s%s\n' "$C_CYAN" "$C_BOLD" "$idx" "$title" "$C_RESET"
    printf '%s$ %s%s\n' "$C_GREEN" "$cmd_display" "$C_RESET"
}

run_step() {
    if ! "$@"; then
        printf '%s(note: step exited non-zero — e.g. no local telemetry DB yet)%s\n' "$C_YELLOW" "$C_RESET"
    fi
}

if [ ! -x "$BINARY" ]; then
    printf '%serror:%s binary not found or not executable: %s\n' "$C_RED" "$C_RESET" "$BINARY" >&2
    printf 'Build it first with:\n  blood build --release --opt=s -o ./transfusion\n' >&2
    exit 1
fi

banner
pause 1.5

# 1. Offline cost & silent cache-bust audit
step_header "1" "Offline Cost Leaks & Silent Cache Busts" "${BINARY} audit"
run_step "$BINARY" audit
pause 4

# 2. Proxy status (safe read-only) or live switch-on
if [ "$SAFE" -eq 1 ]; then
    step_header "2" "Local Proxy Status (read-only preview; run 'on --mode=balanced' to enable)" "${BINARY} status"
    run_step "$BINARY" status
else
    step_header "2" "Enable Sub-Millisecond Local Proxy" "${BINARY} on --mode=balanced"
    run_step "$BINARY" on --mode=balanced
fi
pause 3.5

# 3. Dry-run model-aware compaction & output cap tuner
step_header "3" "Model-Aware Compaction Windows (dry-run preview)" "${BINARY} tune"
run_step "$BINARY" tune
pause 4

# 4. Live cache-bust diff detector
step_header "4" "Live Cache-Bust Diff Detector" "${BINARY} inspect --cache-diff"
run_step "$BINARY" inspect --cache-diff
pause 4

# 5. Shareable 2400x1260 dark-mode PNG receipt card
step_header "5" "Shareable 2400x1260 Dark-Mode Receipt Card" "${BINARY} receipt --png --out ${RECEIPT_OUT}"
run_step "$BINARY" receipt --png --out "$RECEIPT_OUT"
pause 3

printf '\n%s%sDone!%s %sTry: %s audit | %s on --mode=balanced | %s receipt --png --copy%s\n\n' \
    "$C_GREEN" "$C_BOLD" "$C_RESET" "$C_DIM" "$BINARY" "$BINARY" "$BINARY" "$C_RESET"
