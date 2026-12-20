#!/usr/bin/env bash
# Starts a mock gateway and studio-core on this machine, then creates a
# team, two agents and an API key for the end-to-end gate test.
# With STUDIO_EXECUTOR=celery (and VALKEY_URL) it also starts a Celery
# worker, and the runs execute there.
# Writes STUDIO_URL and STUDIO_API_KEY to $GITHUB_ENV when it is set.
set -euo pipefail

workdir="${E2E_DIR:-$(mktemp -d)}"
mkdir -p "$workdir"
gateway_port="${GATEWAY_PORT:-8080}"
studio_port="${STUDIO_PORT:-8000}"
studio="http://127.0.0.1:${studio_port}"
admin_password="e2e-$(openssl rand -hex 12)"
here="$(cd "$(dirname "$0")/.." && pwd)"

GATEWAY_CONFIG="$here/ci/gateway-mock.yaml" MOCK_SEED=7 \
  llmops-gateway serve --port "$gateway_port" >"$workdir/gateway.log" 2>&1 &
echo $! >"$workdir/gateway.pid"

export GATEWAY_URL="http://127.0.0.1:${gateway_port}"
export STUDIO_DATABASE_URL="sqlite+aiosqlite:///${workdir}/studio.db"
(
  cd "$here"
  STUDIO_ADMIN_USERNAME=admin STUDIO_ADMIN_PASSWORD="$admin_password" \
    python -m uvicorn llmops_studio.app:app --port "$studio_port" \
    >"$workdir/studio.log" 2>&1 &
  echo $! >"$workdir/studio.pid"
  if [ "${STUDIO_EXECUTOR:-inline}" = celery ]; then
    celery -A llmops_studio.worker.app worker -Q runs --concurrency 2 \
      --loglevel INFO >"$workdir/worker.log" 2>&1 &
    echo $! >"$workdir/worker.pid"
  fi
)

for url in "http://127.0.0.1:${gateway_port}/health" "$studio/health"; do
  for _ in $(seq 60); do
    curl -fsS "$url" >/dev/null 2>&1 && break
    sleep 1
  done
  curl -fsS "$url" >/dev/null || { cat "$workdir"/*.log; exit 1; }
done

jar="$workdir/cookies"
curl -fsS -c "$jar" -H 'content-type: application/json' \
  -d "{\"username\":\"admin\",\"password\":\"$admin_password\"}" \
  "$studio/api/v1/auth/login" >/dev/null
csrf="$(awk '$6 == "studio_csrf" {print $7}' "$jar")"

post() {
  curl -fsS -b "$jar" -H "X-CSRF-Token: $csrf" -H 'content-type: application/json' \
    -d "$2" "$studio$1"
}
post /api/v1/teams '{"slug":"support","name":"Support"}' >/dev/null
# The admin leads the team, else the team's project stays closed to it.
curl -fsS -b "$jar" -H "X-CSRF-Token: $csrf" -H 'content-type: application/json' \
  -X PUT -d '{"role":"lead"}' "$studio/api/v1/teams/support/members/admin" >/dev/null
post /api/v1/teams/support/agents '{"slug":"faq-bot","type":"rag"}' >/dev/null
post /api/v1/teams/support/agents '{"slug":"refund-bot","type":"chat"}' >/dev/null
key="$(post /api/v1/me/api-keys '{"name":"e2e","expires_in_days":1}' | jq -r .key)"


if [ -n "${GITHUB_ENV:-}" ]; then
  echo "::add-mask::$key"
  echo "STUDIO_URL=$studio" >>"$GITHUB_ENV"
  echo "STUDIO_API_KEY=$key" >>"$GITHUB_ENV"
else
  echo "STUDIO_URL=$studio"
  echo "STUDIO_API_KEY=$key"
  echo "E2E_DIR=$workdir"
fi
