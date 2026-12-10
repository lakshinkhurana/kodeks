#!/bin/sh
set -eu

: "${APP_ID:?Set APP_ID in Render}"
: "${PRIVATE_KEY:?Set PRIVATE_KEY in Render}"
: "${GITHUB_WEBHOOK_SECRET:?Set GITHUB_WEBHOOK_SECRET in Render}"
: "${URL:?Set URL in Render}"
: "${AI_AGENT_KEY:?Set AI_AGENT_KEY in Render}"

exec python -m uvicorn main:app --host 0.0.0.0 --port "${PORT:-8000}"
