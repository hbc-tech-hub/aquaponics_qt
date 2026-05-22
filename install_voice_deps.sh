#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PY_BIN="python3"
if [[ -x ".venv/bin/python" ]]; then
  PY_BIN=".venv/bin/python"
fi

PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
PIP_TIMEOUT="${PIP_TIMEOUT:-180}"
PIP_RETRIES="${PIP_RETRIES:-20}"

pip_install() {
  "$PY_BIN" -m pip install \
    --index-url "$PIP_INDEX_URL" \
    --trusted-host pypi.tuna.tsinghua.edu.cn \
    --timeout "$PIP_TIMEOUT" \
    --retries "$PIP_RETRIES" \
    "$@"
}

echo "Installing system audio and build dependencies..."
sudo apt update
sudo apt install -y \
  alsa-utils \
  flac \
  portaudio19-dev \
  python3-dev \
  build-essential \
  espeak-ng

echo
echo "Installing Python voice packages into: $PY_BIN"
echo "Using pip mirror: $PIP_INDEX_URL"
pip_install --upgrade pip setuptools wheel

for pkg in dashscope; do
  echo
  echo "Installing $pkg ..."
  pip_install --upgrade "$pkg"
done

if [[ "${INSTALL_FULL_VOICE_DEPS:-0}" == "1" ]]; then
  for pkg in SpeechRecognition PyAudio vosk; do
    echo
    echo "Installing optional package $pkg ..."
    pip_install --upgrade "$pkg"
  done
else
  echo
  echo "Skipped optional packages: SpeechRecognition PyAudio vosk"
  echo "The UI can use arecord + dashscope without SpeechRecognition/PyAudio."
  echo "To install optional packages later, run:"
  echo "  INSTALL_FULL_VOICE_DEPS=1 ./install_voice_deps.sh"
fi

echo
echo "Detected recording devices:"
arecord -l || true

echo
echo "Quick microphone test: recording 3 seconds..."
TEST_WAV="/tmp/aquaponics_mic_test.wav"
if arecord -q -d 3 -f S16_LE -r 16000 -c 1 "$TEST_WAV"; then
  ls -lh "$TEST_WAV"
  echo "Microphone test file: $TEST_WAV"
else
  echo "Microphone test failed."
  echo "Check the USB microphone connection and card/device number."
  echo "If needed, set AQUA_MIC_DEVICE=plughw:card,device in .env"
fi

echo
echo "Done. Restart the Aquaponics UI and open AI voice again."
echo "Make sure DASHSCOPE_API_KEY is set in .env for real-time Aliyun ASR."
