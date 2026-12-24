#!/bin/sh
set -eu

: "${APP_ID:?Set APP_ID in Render}"
if [ -z "${PRIVATE_KEY:-}" ] && [ ! -f "${PRIVATE_KEY_PATH:-}" ]; then
    echo "Set PRIVATE_KEY or mount a key at PRIVATE_KEY_PATH" >&2
    exit 1
fi
: "${GITHUB_WEBHOOK_SECRET:?Set GITHUB_WEBHOOK_SECRET in Render}"
: "${URL:?Set URL in Render}"
: "${AI_AGENT_KEY:?Set AI_AGENT_KEY in Render}"

exec python -m uvicorn main:app --host 0.0.0.0 --port "${PORT:-8000}" --no-access-log
