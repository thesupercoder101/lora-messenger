#!/usr/bin/env bash
# Turns LoRa Messenger off, however it was started: the Pi service, a terminal or the demo.
set -euo pipefail

service=/etc/systemd/system/lora-chat.service
stopped=no

# Your own running copies, including any extra ones left over from before
copies() { pgrep -u "$(id -u)" -f '[Pp]ython[^ ]* ([^ ]*/)?lora_gui\.py' || true; }

show_processes() {
  local pid
  for pid in "$@"; do
    ps -p "$pid" -o pid,ppid,user,etime,args || true
  done
}

echo "Stopping LoRa Messenger..."
echo "  Computer: $(uname -sm)"
echo "  User: $(id -un) (UID $(id -u))"
echo

echo "Checking systemd service: $service"
if [ -f "$service" ]; then
  service_state="$(systemctl is-active lora-chat || true)"
  echo "  Current service state: ${service_state:-unavailable}"
  case "$service_state" in
    inactive|failed|unknown)
      echo "  Service does not need to be stopped."
      ;;
    *)
      echo "  Stopping service with: sudo systemctl stop lora-chat"
      sudo systemctl stop lora-chat
      echo "  Service state after stop: $(systemctl is-active lora-chat || true)"
      stopped=yes
      ;;
  esac
else
  echo "  Service file not found; skipping systemd stop."
fi

echo "Checking for lora_gui.py processes owned by UID $(id -u)..."
pids="$(copies)"
if [ -n "$pids" ]; then
  echo "  Matching processes (PID, parent PID, user, elapsed time, command):"
  show_processes $pids
  echo "  Sending SIGTERM to the matching processes..."
  kill $pids 2>/dev/null || true
  echo "  Waiting up to 3 seconds for them to exit..."
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    [ -z "$(copies)" ] && break
    sleep 0.3
  done
  remaining_pids="$(copies)"
  if [ -n "$remaining_pids" ]; then
    echo "ERROR: App processes are still running after SIGTERM:" >&2
    show_processes $remaining_pids >&2
    exit 1
  fi
  echo "  Matching app processes have exited."
  stopped=yes
else
  echo "  No matching app processes found."
fi

# Stop any remaining process listening on the app's port.
echo "Checking for remaining TCP listeners on port 8081..."
if command -v ss >/dev/null 2>&1; then
  echo "  Running: sudo ss -ltnp 'sport = :8081'"
  port_listeners="$(sudo ss -ltnp 'sport = :8081')"
  printf '%s\n' "$port_listeners"
  port_pids="$(printf '%s\n' "$port_listeners" | awk '
    {
      while (match($0, /pid=[0-9]+/)) {
        print substr($0, RSTART + 4, RLENGTH - 4)
        $0 = substr($0, RSTART + RLENGTH)
      }
    }
  ' | sort -u)"
  if [ -n "$port_pids" ]; then
    echo "  Listener processes (PID, parent PID, user, elapsed time, command):"
    show_processes $port_pids
    echo "  Sending SIGTERM with sudo kill to the listener processes..."
    sudo kill $port_pids
    echo "  SIGTERM sent to port 8081 listener processes."
    stopped=yes
  else
    echo "  No listener PIDs found for TCP port 8081."
  fi
else
  echo "  ss is not installed; skipping the port 8081 listener check."
fi

echo
if [ "$stopped" = no ]; then
  echo "LoRa Messenger was not running."
  exit 0
fi
echo "LoRa Messenger is off. To turn it on again: ./start.sh"
if [ -f "$service" ]; then
  echo "It also starts by itself the next time this Pi boots."
fi
