#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

mkdir -p logs
LOG_FILE="logs/desktop_launcher_$(date +%Y%m%d_%H%M%S).log"

export DISPLAY="${DISPLAY:-:0}"
export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"

{
  echo "[$(date '+%F %T')] desktop launcher begin"
  echo "Project dir: $SCRIPT_DIR"
  echo "DISPLAY: ${DISPLAY:-}"
  echo "XAUTHORITY: ${XAUTHORITY:-}"
  exec ./start_aquaponics.sh
} >>"$LOG_FILE" 2>&1
