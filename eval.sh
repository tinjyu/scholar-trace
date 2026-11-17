#!/usr/bin/env bash
# Run the end-to-end cases (scripts/run_cases.py); arguments are passed through.
#   ./eval.sh --mock
#   ./eval.sh --repeat 3 --concurrency 6
#   ./eval.sh --case case01
set -euo pipefail
cd "$(dirname "$0")"
ENV_FILE="$HOME/.config/scholar_trace/env.sh"
if [ -f "$ENV_FILE" ]; then
  # shellcheck disable=SC1090
  source "$ENV_FILE"
fi
exec .venv/bin/python scripts/run_cases.py "$@"
