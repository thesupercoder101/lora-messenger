#!/usr/bin/env bash
# Sets up LoRa Messenger on a Raspberry Pi and starts it on every boot.
# Run as your normal user: bash setup.sh
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
  echo "Run this as your normal user, without sudo." >&2
  exit 1
fi
cd "$(dirname "$0")"
dir="$(pwd)"
user="$(id -un)"

# rpi-lgpio replaces RPi.GPIO, which does not work on the Pi 5
sudo apt-get update
sudo apt-get install -y python3-serial python3-rpi-lgpio

# Turn the serial port on, and stop Linux using it as a login console
sudo raspi-config nonint do_serial_hw 0
sudo raspi-config nonint do_serial_cons 1
sudo usermod -aG dialout,gpio "$user"

sudo tee /etc/systemd/system/lora-chat.service >/dev/null <<EOF
[Unit]
Description=LoRa Messenger
After=network.target

[Service]
User=$user
WorkingDirectory=$dir
ExecStart=/usr/bin/python3 lora_gui.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable lora-chat

echo
echo "Done. Restart with: sudo reboot"
echo "It then starts by itself. Open http://$(hostname).local:8081 from a phone or laptop"
echo "on the same network, or http://localhost:8081 on the Pi itself."
