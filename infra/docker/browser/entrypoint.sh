#!/bin/bash
set -euo pipefail

DISPLAY_NUM=99
RESOLUTION="1920x1080x24"
PROFILE_DIR="${PROFILE_DIR:-/home/pwuser/pw-profile}"
VNC_PASSWD="${VNC_PASSWD:-/vnc/passwd}"

rm -f "/tmp/.X${DISPLAY_NUM}-lock"
Xvfb ":${DISPLAY_NUM}" -screen 0 "${RESOLUTION}" -nolisten tcp &
XVFB_PID=$!

for _ in $(seq 1 30); do
  if xdpyinfo -display ":${DISPLAY_NUM}" >/dev/null 2>&1; then break; fi
  sleep 0.5
done

if [ -f "${VNC_PASSWD}" ]; then
  x11vnc -display ":${DISPLAY_NUM}" -localhost -rfbport 5901 -rfbauth "${VNC_PASSWD}" -forever -shared -noxdamage &
else
  x11vnc -display ":${DISPLAY_NUM}" -localhost -rfbport 5901 -forever -shared -noxdamage &
fi
VNC_PID=$!

export DISPLAY=":${DISPLAY_NUM}"

CHROME="$(ls -d /ms-playwright/chromium-*/chrome-linux*/chrome 2>/dev/null | head -n1)"
if [ -z "${CHROME}" ]; then
  echo "chromium binary not found in /ms-playwright" >&2
  exit 1
fi

# Control service для per-user sidecar'ов (этап 4): Xvfb+x11vnc+Chromium+websockify
# на юзера, noVNC-доступ, export/inject storage_state. Port: 127.0.0.1:9230.
SIDECAR_BASE_DIR="${SIDECAR_BASE_DIR:-/home/pwuser/sidecars}"
SIDECAR_CONTROL_PORT="${SIDECAR_CONTROL_PORT:-9230}"
# Docker может создать точку bind-mount чуть позже старта entrypoint — ждём
if ! mkdir -p "${SIDECAR_BASE_DIR}" 2>/dev/null; then
  for _ in $(seq 1 20); do
    [ -d "${SIDECAR_BASE_DIR}" ] && break
    sleep 0.5
  done
fi

CONTROL_PID=""
if [ -d "${SIDECAR_BASE_DIR}" ]; then
  python3 /opt/hh-sidecar/control_service.py \
    --port "${SIDECAR_CONTROL_PORT}" \
    --base-dir "${SIDECAR_BASE_DIR}" \
    --chromium "${CHROME}" &
  CONTROL_PID=$!
else
  echo "WARNING: sidecar base dir ${SIDECAR_BASE_DIR} unavailable; sidecar control disabled" >&2
fi

trap 'kill ${XVFB_PID} ${VNC_PID} ${CONTROL_PID} 2>/dev/null || true' TERM INT

exec "${CHROME}" \
  --remote-debugging-port=9222 \
  --user-data-dir="${PROFILE_DIR}" \
  --no-first-run \
  --no-default-browser-check \
  --no-sandbox \
  --disable-dev-shm-usage
