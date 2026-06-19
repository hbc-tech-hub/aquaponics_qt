#!/usr/bin/env bash
set -Eeuo pipefail

echo "[1/4] Checking dpkg status..."
if ! dpkg-query -W bash >/dev/null 2>&1; then
  echo "dpkg status looks corrupted. Trying /var/backups/dpkg.status.0 ..."
  if [[ -f /var/backups/dpkg.status.0 ]]; then
    sudo cp /var/lib/dpkg/status "/var/lib/dpkg/status.bad.$(date +%Y%m%d_%H%M%S)" 2>/dev/null || true
    sudo cp /var/backups/dpkg.status.0 /var/lib/dpkg/status
    sudo dpkg --configure -a || true
  else
    echo "Cannot find /var/backups/dpkg.status.0. Please repair dpkg status first."
    exit 1
  fi
fi

echo "[2/4] Installing Fcitx5 Chinese input method..."
sudo apt update
sudo apt install -y \
  fcitx5 fcitx5-chinese-addons fcitx5-frontend-gtk3 fcitx5-frontend-qt5 im-config \
  ibus ibus-libpinyin \
  matchbox-keyboard

echo "[3/4] Configuring environment..."
im-config -n fcitx5 || true
mkdir -p "$HOME/.config/autostart"
cat >"$HOME/.config/autostart/fcitx5.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Fcitx 5
Exec=fcitx5 -d
X-GNOME-Autostart-enabled=true
EOF

PROFILE_SNIPPET='
# Chinese input method
export GTK_IM_MODULE=fcitx
export QT_IM_MODULE=fcitx
export XMODIFIERS=@im=fcitx
'
for profile in "$HOME/.profile" "$HOME/.xprofile"; do
  touch "$profile"
  if ! grep -q "QT_IM_MODULE=fcitx" "$profile"; then
    printf "%s\n" "$PROFILE_SNIPPET" >> "$profile"
  fi
done

echo "[4/4] Done. Please reboot, then choose Pinyin in the Fcitx5 tray menu."
