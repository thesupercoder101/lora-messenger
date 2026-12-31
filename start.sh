#!/usr/bin/env bash
# Turns LoRa Messenger on.
#   ./start.sh         real version, using the LoRa HAT
#   ./start.sh demo    preview with fake replies, no HAT needed
#   ./start.sh stop    same as ./stop.sh
# If it is already running, this shows its address instead of starting another copy.
set -euo pipefail
cd "$(dirname "$0")"

mode="${1:-real}"
model_file=/proc/device-tree/model
service=/etc/systemd/system/lora-chat.service

on_pi() { [ -r "$model_file" ] && tr -d '\0' <"$model_file" | grep -q "Raspberry Pi"; }
has_screen() { [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; }

# Succeed once the page answers, give up after about 10 seconds
wait_for_page() {
  python3 - <<'EOF'
import sys, time, urllib.request
for _ in range(40):
    try:
        urllib.request.urlopen("http://127.0.0.1:8081/api/state", timeout=1)
        sys.exit(0)
    except OSError:
        time.sleep(0.25)
sys.exit(1)
EOF
}

case "$mode" in
  real|demo|stop) ;;
  *) echo "Usage: ./start.sh [demo|stop]" >&2; exit 1 ;;
esac

if [ "$mode" = stop ]; then
  exec bash stop.sh
fi

if ! command -v python3 >/dev/null; then
  echo "Python 3 is needed. Install it, then run this again." >&2
  exit 1
fi

hostname="$(hostname -s)"
echo "Remote URL: http://${hostname}.local:8081"

# Already running? Show where, and open the page if this computer has a screen
status=(--status)
if [ "$mode" = demo ]; then status+=(--demo); fi
if ! on_pi || has_screen; then status+=(--open); fi
if python3 lora_gui.py "${status[@]}"; then
  echo "It was already on, so nothing new was started. To stop it: ./stop.sh"
  exit 0
fi

echo "Starting LoRa Messenger..."
if on_pi; then
  echo "  Computer:          $(tr -d '\0' <"$model_file")"
else
  echo "  Computer:          $(uname -sm), not a Raspberry Pi"
fi
echo "  Python:            $(python3 --version 2>&1)"
echo "  Folder:            $PWD"
echo

# Real version on the Pi: runs in the background as a service
if [ "$mode" = real ] && on_pi; then
  if [ ! -f "$service" ]; then
    echo "First run: setting up this Pi."
    bash setup.sh
    exit 0  # the serial port only turns on after the reboot setup.sh asks for
  fi
  if ! sudo systemctl start lora-chat || ! wait_for_page; then
    {
      echo "ERROR: LoRa Messenger did not start. Service state: $(systemctl is-active lora-chat || true)"
      echo "The end of its log:"
      sudo journalctl -u lora-chat -n 20 --no-pager || true
    } >&2
    exit 1
  fi
  python3 lora_gui.py --status || true
  echo "To stop it: ./stop.sh    To watch its log: journalctl -u lora-chat -f"
  if has_screen && command -v xdg-open >/dev/null; then
    xdg-open http://localhost:8081 >/dev/null 2>&1 &
  fi
  exit 0
fi

# Demo, or a computer that is not a Pi: runs in this window.
# Listen on the local network so the printed remote URL works on other computers.
args=(--host 0.0.0.0 --port 8081)
if ! on_pi || has_screen; then
  args+=(--open)
fi
if [ "$mode" = demo ]; then
  args+=(--demo)
else
  echo "This is not a Raspberry Pi, so the page will say \"Not connected\"."
  echo "To send real messages, run ./start.sh on the Pi with the HAT."
fi
echo "Press Ctrl+C to stop, or run ./stop.sh from another terminal."
exec python3 lora_gui.py "${args[@]}"
