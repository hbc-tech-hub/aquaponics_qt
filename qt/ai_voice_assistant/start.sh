#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

if [ ! -d ".venv" ]; then
  echo "未找到 .venv，请先运行 ./install_raspberry_pi.sh"
  exit 1
fi

source .venv/bin/activate
python app.py
