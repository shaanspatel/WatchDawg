#!/usr/bin/env bash
set -euo pipefail

ROBOT_HOST="${1:-unitree@192.168.123.18}"
REMOTE_DIR="${2:-~/H4H}"

echo "[deploy] target=${ROBOT_HOST}:${REMOTE_DIR}"
ssh "${ROBOT_HOST}" "mkdir -p ${REMOTE_DIR}"

rsync -az --delete \
  --exclude ".git" \
  --exclude ".venv" \
  --exclude "__pycache__" \
  --exclude "logs" \
  --exclude "artifacts" \
  ./ "${ROBOT_HOST}:${REMOTE_DIR}/"

echo "[deploy] completed"
echo "[next] ssh ${ROBOT_HOST}"
echo "[next] cd ${REMOTE_DIR} && python3 -m sentinel_dog.main --config config.yaml --scenario fall_recovery"
