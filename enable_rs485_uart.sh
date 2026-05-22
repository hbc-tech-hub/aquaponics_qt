#!/usr/bin/env bash
set -Eeuo pipefail

CONFIG_FILE="/boot/firmware/config.txt"
if [[ ! -f "$CONFIG_FILE" ]]; then
  CONFIG_FILE="/boot/config.txt"
fi

if [[ ! -f "$CONFIG_FILE" ]]; then
  echo "未找到 config.txt，请手动检查 /boot/firmware/config.txt 或 /boot/config.txt"
  exit 1
fi

echo "使用配置文件：$CONFIG_FILE"

changed=0
for line in "dtoverlay=uart3" "dtoverlay=uart5"; do
  if grep -Eq "^[[:space:]]*${line}[[:space:]]*$" "$CONFIG_FILE"; then
    echo "已存在：$line"
  else
    echo "追加：$line"
    echo "$line" | sudo tee -a "$CONFIG_FILE" >/dev/null
    changed=1
  fi
done

echo
echo "当前串口设备："
ls -l /dev/serial0 /dev/serial1 /dev/ttyAMA* /dev/ttyS* /dev/ttyUSB* /dev/ttyACM* 2>/dev/null || true

echo
if [[ "$changed" -eq 1 ]]; then
  echo "已修改串口配置。请执行 sudo reboot，重启后再运行："
else
  echo "串口配置已存在。如继电器仍未初始化，重启后再运行："
fi
echo "  ls -l /dev/ttyAMA*"
echo "  cd ~/projects/aquaponics_system"
echo "  source .venv/bin/activate"
echo "  python aquaponics_qt_ui.py"
