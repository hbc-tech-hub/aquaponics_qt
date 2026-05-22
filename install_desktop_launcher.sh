#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="$HOME/Desktop"
if [[ ! -d "$DESKTOP_DIR" && -d "$HOME/桌面" ]]; then
  DESKTOP_DIR="$HOME/桌面"
fi
mkdir -p "$DESKTOP_DIR"

LAUNCHER_PATH="$DESKTOP_DIR/Aquaponics.desktop"
APP_LAUNCHER_DIR="$HOME/.local/share/applications"
APP_LAUNCHER_PATH="$APP_LAUNCHER_DIR/Aquaponics.desktop"
ICON_PATH="$SCRIPT_DIR/logo.png"
if [[ ! -f "$ICON_PATH" ]]; then
  ICON_PATH="applications-science"
fi

chmod +x "$SCRIPT_DIR/start_aquaponics.sh"
chmod +x "$SCRIPT_DIR/launch_aquaponics_desktop.sh"

mkdir -p "$APP_LAUNCHER_DIR"

cat >"$APP_LAUNCHER_PATH" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=鱼菜共生控制面板
Name[en_US]=Aquaponics UI
Comment=启动鱼菜共生 Qt 控制面板
Exec=$SCRIPT_DIR/launch_aquaponics_desktop.sh
Path=$SCRIPT_DIR
Terminal=false
StartupNotify=true
Categories=Utility;Science;
Icon=$ICON_PATH
EOF

cp -f "$APP_LAUNCHER_PATH" "$LAUNCHER_PATH"
chmod +x "$APP_LAUNCHER_PATH"
chmod +x "$LAUNCHER_PATH"

if command -v gio >/dev/null 2>&1; then
  gio set "$LAUNCHER_PATH" metadata::trusted true >/dev/null 2>&1 || true
fi

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APP_LAUNCHER_DIR" >/dev/null 2>&1 || true
fi

echo "桌面快捷方式已创建：$LAUNCHER_PATH"
echo "应用菜单入口已创建：$APP_LAUNCHER_PATH"
echo "如果双击没有反应：右键桌面图标，选择 Allow Launching / 允许运行。"
echo "运行日志位置：$SCRIPT_DIR/logs/"
