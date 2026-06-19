#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [[ -f ".env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source ".env"
  set +a
fi

: "${AQUA_LLM_MODEL:=qwen3.6-plus}"
: "${AQUA_LLM_BASE_URL:=https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1}"

export QT_IM_MODULE="${QT_IM_MODULE:-ibus}"
export GTK_IM_MODULE="${GTK_IM_MODULE:-ibus}"
export XMODIFIERS="${XMODIFIERS:-@im=ibus}"

PY_BIN="python3"
if [[ -x ".venv/bin/python" ]]; then
  PY_BIN=".venv/bin/python"
fi

mkdir -p logs
LOG_FILE="logs/ui_$(date +%Y%m%d_%H%M%S).log"
AUDIO_LOG="logs/startup_audio.log"
echo "[$(date '+%F %T')] startup script begin" >> "$AUDIO_LOG"

# Recover from a partially written/corrupted UI file, but only if the backup
# itself is valid Python. This prevents a bad .good file from overwriting the UI.
if ! "$PY_BIN" -m py_compile aquaponics_qt_ui.py >> "$AUDIO_LOG" 2>&1; then
  echo "[$(date '+%F %T')] aquaponics_qt_ui.py failed py_compile." >> "$AUDIO_LOG"
  if [[ -f "aquaponics_qt_ui.py.good" ]] && "$PY_BIN" -m py_compile aquaponics_qt_ui.py.good >> "$AUDIO_LOG" 2>&1; then
    cp -f aquaponics_qt_ui.py.good aquaponics_qt_ui.py
    echo "[$(date '+%F %T')] restored aquaponics_qt_ui.py from verified known-good backup." >> "$AUDIO_LOG"
  else
    echo "[$(date '+%F %T')] backup aquaponics_qt_ui.py.good is missing or invalid; refusing restore." >> "$AUDIO_LOG"
    exit 1
  fi
fi

# Play startup sound if file exists.
MUSIC_FILE=""
for f in "boot_music.wav" "boot_music.mp3" "boot_music.ogg" "boot.wav" "boot.mp3" "boot.ogg" "assets/boot_music.wav" "assets/boot_music.mp3" "assets/boot_music.ogg" "assets/boot.wav" "assets/boot.mp3" "assets/boot.ogg"; do
  if [[ -f "$f" ]]; then
    MUSIC_FILE="$f"
    break
  fi
done

# Allow forcing output device: export AQUA_AUDIO_DEVICE=plughw:2,0
AUDIO_DEVICE="${AQUA_AUDIO_DEVICE:-}"
if [[ -z "$AUDIO_DEVICE" ]] && command -v aplay >/dev/null 2>&1; then
  # Auto-pick first USB playback device for ALSA, fallback to default.
  USB_CARD="$(aplay -l 2>/dev/null | sed -n 's/^card \([0-9]\+\): .*USB.*/\1/p' | head -n1 || true)"
  if [[ -n "$USB_CARD" ]]; then
    AUDIO_DEVICE="plughw:${USB_CARD},0"
    # Try unmute/volume up for USB card controls (ignore unsupported controls).
    amixer -c "$USB_CARD" sset Master 95% unmute >> "$AUDIO_LOG" 2>&1 || true
    amixer -c "$USB_CARD" sset Speaker 95% unmute >> "$AUDIO_LOG" 2>&1 || true
    amixer -c "$USB_CARD" sset PCM 95% unmute >> "$AUDIO_LOG" 2>&1 || true
  fi
fi

if [[ -n "$MUSIC_FILE" ]]; then
  (
    echo "[$(date '+%F %T')] startup music file: $MUSIC_FILE" >> "$AUDIO_LOG"
    echo "[$(date '+%F %T')] audio device: ${AUDIO_DEVICE:-default}" >> "$AUDIO_LOG"
    if [[ "$MUSIC_FILE" == *.wav ]] && command -v aplay >/dev/null 2>&1; then
      if [[ -n "$AUDIO_DEVICE" ]]; then
        aplay -D "$AUDIO_DEVICE" "$MUSIC_FILE" >> "$AUDIO_LOG" 2>&1 && exit 0
      else
        aplay "$MUSIC_FILE" >> "$AUDIO_LOG" 2>&1 && exit 0
      fi
    fi
    if command -v mpg123 >/dev/null 2>&1; then
      if [[ -n "$AUDIO_DEVICE" ]]; then
        # mpg123 on some systems rejects "plughw:x,y" for -a; try default first then explicit.
        mpg123 -q "$MUSIC_FILE" >> "$AUDIO_LOG" 2>&1 && exit 0
        mpg123 -q -o alsa -a "$AUDIO_DEVICE" "$MUSIC_FILE" >> "$AUDIO_LOG" 2>&1 && exit 0
      else
        mpg123 -q "$MUSIC_FILE" >> "$AUDIO_LOG" 2>&1 && exit 0
      fi
    fi
    if command -v paplay >/dev/null 2>&1; then
      paplay "$MUSIC_FILE" >> "$AUDIO_LOG" 2>&1 && exit 0
    fi
    if command -v ffplay >/dev/null 2>&1; then
      ffplay -nodisp -autoexit -loglevel error "$MUSIC_FILE" >> "$AUDIO_LOG" 2>&1 && exit 0
    fi
    if command -v cvlc >/dev/null 2>&1; then
      cvlc --play-and-exit "$MUSIC_FILE" >> "$AUDIO_LOG" 2>&1 && exit 0
    fi
    echo "[$(date '+%F %T')] no available audio player or playback failed." >> "$AUDIO_LOG"
  ) &
else
  echo "[$(date '+%F %T')] boot music file not found." >> "$AUDIO_LOG"
fi

{
  echo "[$(date '+%F %T')] Launching Aquaponics UI"
  echo "Script dir: $SCRIPT_DIR"
  echo "Python: $PY_BIN"
  AQUA_BOOT_MUSIC_PLAYED=1 "$PY_BIN" aquaponics_qt_ui.py --fullscreen
} 2>&1 | tee -a "$LOG_FILE"
