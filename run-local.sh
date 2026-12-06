#!/usr/bin/env bash
# Run Genie on Harbor tasks locally, using this repository as the agent.
#
#   ./run-local.sh -i sqlite-with-gcov            # one task
#   ./run-local.sh -l 6 -n 3 --n-attempts 2       # first 6 tasks, 3 at a time
#
# Settings come from the environment, or from ENV_FILE (default ./.env):
#   MODEL               Harbor model, <provider>/<model>    (required)
#   OPENAI_API_KEY      key for an OpenAI-compatible endpoint, with
#   OPENAI_BASE_URL     its base URL (for example https://ollama.com/v1)
#   OLLAMA_CLOUD_KEY    or an Ollama Cloud key (use MODEL=ollama/<model>)
#   DATASET             default terminal-bench-sample@2.0
#   AGENT_REF           git ref of this repository to run, default main
#   GENIE_VERSION       pin a Genie release instead of the latest
#   GENIE_ARCHIVE_URL / GENIE_ARCHIVE_SHA256   run a specific Genie build
# Every other argument is passed to `harbor run`.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
env_file="${ENV_FILE:-${here}/.env}"
if [ -f "${env_file}" ]; then
  set -a
  # shellcheck disable=SC1090
  . "${env_file}"
  set +a
fi

: "${MODEL:?set MODEL to <provider>/<model>, for example openai/gpt-5 or ollama/glm-5.3-flash}"
dataset="${DATASET:-terminal-bench-sample@2.0}"
ref="${AGENT_REF:-main}"

# Agent env: only the variables that are set, so nothing empty overrides
# Genie's own defaults.
ae=()
for name in OPENAI_API_KEY OPENAI_BASE_URL OLLAMA_CLOUD_KEY OLLAMA_CLOUD_URL \
  ANTHROPIC_API_KEY GEMINI_API_KEY GENIE_VERSION GENIE_ARCHIVE_URL GENIE_ARCHIVE_SHA256 GODEBUG; do
  if [ -n "${!name:-}" ]; then
    ae+=(--ae "${name}=${!name}")
  fi
done

# Jobs go under this directory: Docker Desktop and colima share the home
# directory with containers, so the verifier's results reach the host.
jobs="${JOBS_DIR:-${here}/jobs}"
mkdir -p "${jobs}"

source_json="{\"repo_url\": \"https://github.com/sks/genie-harbor.git\", \"ref\": \"${ref}\"}"

PYTHONPATH="${here}${PYTHONPATH:+:${PYTHONPATH}}" exec harbor run \
  -d "${dataset}" \
  -a acp_pinned_agent:AcpPinned \
  -m "${MODEL}" \
  --ak "source=${source_json}" \
  -o "${jobs}" \
  --yes \
  "${ae[@]}" \
  "$@"
