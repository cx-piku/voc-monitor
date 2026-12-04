#!/bin/bash
# Enables I2C bus 1 (SEN55) and software I2C bus 3 (OLED) on the Pi Zero W.
# Run on the Pi:  sudo bash ~/setup-i2c.sh   then reboot.
set -euo pipefail
CFG=/boot/firmware/config.txt
OVERLAY='dtoverlay=i2c-gpio,bus=3,i2c_gpio_sda=5,i2c_gpio_scl=6'

echo "[1/4] Backing up $CFG to $CFG.bak-i2c"
cp -n "$CFG" "$CFG.bak-i2c" || true

echo "[2/4] Enabling hardware I2C bus 1 (raspi-config)"
raspi-config nonint do_i2c 0

echo "[3/4] Adding software I2C bus 3 on GPIO5/GPIO6"
if grep -qxF "$OVERLAY" "$CFG"; then
  echo "      already present"
else
  printf '\n[all]\n%s\n' "$OVERLAY" >> "$CFG"
fi

echo "[4/4] Installing i2c-tools and adding user to i2c/gpio groups"
apt-get install -y i2c-tools
usermod -aG i2c,gpio "${SUDO_USER:-cx-mslavoc}"

echo
grep -nE '^(dtparam=i2c_arm|dtoverlay=i2c-gpio)' "$CFG"
echo "Done. Now reboot:  sudo reboot"
