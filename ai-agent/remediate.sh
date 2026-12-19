#!/usr/bin/env bash
set -Eeuo pipefail

APP="bankapp"
CANDIDATE="bankapp-candidate"
PREVIOUS="bankapp-previous"

IMAGE="${IMAGE:?IMAGE environment variable is required}"

APP_PORT=8081
CANDIDATE_PORT=8082
ENV_FILE="/home/ubuntu/bankapp.env"
NETWORK="bankapp"

CUTOVER_STARTED=0

rollback() {
    set +e
    echo "Deployment failed. Starting rollback..."

    if docker inspect "$PREVIOUS" >/dev/null 2>&1; then
        docker rm -f "$APP" >/dev/null 2>&1 || true

        docker rename "$PREVIOUS" "$APP" || {
            echo "CRITICAL: Could not restore previous container name."
            return 1
        }

        docker start "$APP" || {
            echo "CRITICAL: Could not start previous application."
            return 1
        }
    elif docker inspect "$APP" >/dev/null 2>&1; then
        docker start "$APP" || {
            echo "CRITICAL: Could not restart existing application."
            return 1
        }
    else
        echo "CRITICAL: Previous application container is unavailable."
        return 1
    fi

    for attempt in {1..30}; do
        if curl -fsS "http://localhost:${APP_PORT}/login" >/dev/null; then
            echo "Rollback successful. Application is healthy."
            return 0
        fi
        sleep 2
    done

    echo "CRITICAL: Previous application did not recover."
    return 1
}

on_error() {
    local status=$?
    trap - ERR

    if [[ "$CUTOVER_STARTED" -eq 1 ]]; then
        rollback || echo "CRITICAL: Automatic rollback failed."
    fi

    exit "$status"
}

trap on_error ERR

echo "Checking required configuration..."
test -f "$ENV_FILE"
docker network inspect "$NETWORK" >/dev/null

echo "Checking existing application..."
docker inspect -f '{{.State.Running}}' "$APP" | grep -qx true
curl -fsS "http://localhost:${APP_PORT}/login" >/dev/null

echo "Checking previous backup..."
if docker inspect "$PREVIOUS" >/dev/null 2>&1; then
    echo "Previous backup already exists. Aborting."
    exit 1
fi

echo "Checking candidate port..."
if ss -ltn | grep -q ":${CANDIDATE_PORT}"; then
    echo "Port ${CANDIDATE_PORT} is already occupied. Aborting."
    exit 1
fi

echo "Pulling approved image..."
docker pull "$IMAGE"

echo "Starting candidate on port ${CANDIDATE_PORT}..."
docker rm -f "$CANDIDATE" 2>/dev/null || true

docker run -d \
    --name "$CANDIDATE" \
    --network "$NETWORK" \
    -p "${CANDIDATE_PORT}:8080" \
    --env-file "$ENV_FILE" \
    "$IMAGE"

echo "Validating candidate..."
sleep 15

if ! curl -fsS "http://localhost:${CANDIDATE_PORT}/login" >/dev/null; then
    docker logs "$CANDIDATE" || true
    docker rm -f "$CANDIDATE" || true
    echo "Candidate health check failed. Existing application untouched."
    exit 1
fi

echo "Candidate health check passed."

echo "Starting controlled cutover..."
CUTOVER_STARTED=1

docker stop "$APP"
docker rename "$APP" "$PREVIOUS"
docker rm -f "$CANDIDATE"

echo "Starting new application on port ${APP_PORT}..."

docker run -d \
    --name "$APP" \
    --restart unless-stopped \
    --network "$NETWORK" \
    -p "${APP_PORT}:8080" \
    --env-file "$ENV_FILE" \
    "$IMAGE"

sleep 15

curl -fsS "http://localhost:${APP_PORT}/login" >/dev/null

CUTOVER_STARTED=0

echo "Deployment recovery successful."
echo "Previous container retained as ${PREVIOUS}."
