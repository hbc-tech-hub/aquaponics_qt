#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

sudo apt-get update
sudo apt-get install -y \
  python3 python3-venv python3-pip \
  libportaudio2 portaudio19-dev \
  libsndfile1 \
  mpg123 \
  ffmpeg \
  libxcb-cursor0 \
  qtwayland5

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip wheel
python -m pip install -r requirements.txt

echo "安装完成。接下来复制 .env.example 为 .env 并填入 DASHSCOPE_API_KEY。"
