#!/usr/bin/env bash
# Run the end-to-end cases (scripts/run_cases.py); arguments are passed through.
#   ./eval.sh --mock
#   ./eval.sh --repeat 3 --concurrency 6
#   ./eval.sh --case case01
# Real runs read SCHOLAR_TRACE_LLM_* from .env or the environment. To keep them
# in a file outside the repository, point SCHOLAR_TRACE_ENV_FILE at it.
set -euo pipefail
cd "$(dirname "$0")"
if [ -n "${SCHOLAR_TRACE_ENV_FILE:-}" ]; then
  # shellcheck disable=SC1090
  source "$SCHOLAR_TRACE_ENV_FILE"
fi
exec .venv/bin/python scripts/run_cases.py "$@"
