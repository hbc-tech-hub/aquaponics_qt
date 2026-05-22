# Aquaponics Qt Control Panel

Raspberry Pi touchscreen control software for a smart aquaponics system.

The app provides:

- PyQt5 local touchscreen UI
- Modbus RTU level, temperature, and 8-channel relay control
- GPIO flow sensor sampling
- SQLite local readings history
- Camera preview/snapshot support
- Qwen/DashScope AI text and voice assistant hooks
- Tailscale-friendly remote HTTP API for WeChat Mini Program or cloud bridge development

## Main Entry Points

- `aquaponics_qt_ui.py` - current main Qt application
- `start_aquaponics.sh` - normal Raspberry Pi launch script
- `launch_aquaponics_desktop.sh` - desktop launcher wrapper
- `WECHAT_REMOTE_API.md` - remote API contract for Mini Program integration

## Local Setup

On the Raspberry Pi:

```bash
cp .env.example .env
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.freeze.txt
./start_aquaponics.sh
```

The deployed Pi currently uses Debian 13 with Python 3.13. See `SYSTEM_INFO.md`.

## Secrets And Runtime Data

Do not commit:

- `.env`
- API keys
- SQLite databases
- logs
- `.venv`

Those are intentionally ignored by `.gitignore`.

## Remote Access

The Qt app starts a token-protected HTTP API on the Pi Tailscale address by default. See `WECHAT_REMOTE_API.md` for endpoints and WeChat integration notes.

