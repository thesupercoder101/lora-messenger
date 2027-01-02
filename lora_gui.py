#!/usr/bin/env python3
"""LoRa Messenger: a web page for sending and receiving messages with the SX126X LoRa HAT.

    python3 lora_gui.py           use the HAT
    python3 lora_gui.py --demo    preview without a radio
    python3 lora_gui.py --open    also open the page in this computer's browser
    python3 lora_gui.py --status  say whether it is already running, without starting it

Only one copy runs at a time. Starting another just shows where the first one is.
"""

import argparse
import errno
import json
import socket
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import instance
from radio import CONFIG_PATH, CONNECTING, Radio

PAGE = Path(__file__).with_name("index.html")


class Handler(BaseHTTPRequestHandler):
    radio = None

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/":
            self._reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif url.path == "/api/state":
            try:
                query = parse_qs(url.query)
                after = int(query.get("after", ["0"])[0])
                since = float(query.get("since", ["0"])[0])
            except ValueError:
                after, since = 0, 0.0
            self._json(200, self.radio.state(after, since))
        else:
            self._json(404, {"error": "Not found"})

    def do_POST(self):
        # Requiring JSON stops other websites from posting here through your browser.
        if self.headers.get_content_type() != "application/json":
            return self._json(415, {"error": "Expected JSON"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 <= length <= 64_000:
                return self._json(413, {"error": "Request too large"})
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            if self.path == "/api/send":
                if "audio" in body:
                    self.radio.send(audio=body.get("audio"), mime=body.get("mime"),
                                    seconds=body.get("seconds"))
                else:
                    self.radio.send(text=body.get("text"))
            elif self.path == "/api/config":
                self.radio.configure(body)
            else:
                return self._json(404, {"error": "Not found"})
            self._json(200, {"ok": True})
        except ValueError as e:
            self._json(400, {"error": str(e)})
        except RuntimeError as e:
            self._json(503, {"error": str(e)})

    def _json(self, status, data):
        self._reply(status, json.dumps(data).encode(), "application/json")

    def _reply(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # the page polls every second; don't fill the log


def free_port(first):
    """Return the first port from `first` that nothing on this computer is using."""
    for port in range(first, first + 20):
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise SystemExit(f"Ports {first} to {first + 19} are all in use.")


def network_ip():
    """Return this computer's address on the local network, or None if it has none."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("8.8.8.8", 80))  # only picks a network; nothing is sent
            return s.getsockname()[0]
        except OSError:
            return None


def fetch_state(url):
    """Ask the running copy for its state, or return None if it doesn't answer."""
    try:
        with urllib.request.urlopen(url + "/api/state", timeout=3) as reply:
            return json.load(reply)
    except (OSError, ValueError):
        return None


def print_details(info, get_state):
    """Print where the page is and how the radio is doing."""
    state = get_state()
    for _ in range(20):  # give the radio up to 5 seconds to connect
        if not state or state["error"] != CONNECTING:
            break
        time.sleep(0.25)
        state = get_state()

    rows = [("Version", "demo, with fake replies" if info["demo"] else "real, using the LoRa HAT"),
            ("Local URL", info["url"])]
    if info.get("host") == "0.0.0.0":
        port = info["url"].rsplit(":", 1)[1]
        rows.append(("Remote URL", f"http://{socket.gethostname().split('.')[0]}.local:{port}  (same network)"))
        ip = network_ip()
        if ip:
            rows.append(("", f"http://{ip}:{port}  (if the .local address doesn't open)"))
    elif info.get("host"):
        rows.append(("Remote URL", "off, this copy only accepts this computer"))

    if not state:
        rows.append(("Radio", "unknown, the page is not answering"))
    else:
        config = state["config"]
        rows += [("Radio", "connected" if state["connected"] else "NOT CONNECTED"),
                 ("Frequency", f"{config['frequency']} MHz"),
                 ("LoRa address", config["address"]),
                 ("Power", f"{config['power']} dBm")]
        if not info["demo"]:
            rows += [("Serial port", config["port"]), ("Settings file", CONFIG_PATH)]
        if state["error"]:
            rows.append(("Error", state["error"]))
    for label, value in rows:
        print(f"  {label + ':' if label else '':<18} {value}")
    print(flush=True)


def show_running(args):
    """Describe the copy that is already running."""
    if args.status:
        print("LoRa Messenger is running.")
    else:
        print("LoRa Messenger is already running, so another copy was not started.")
    info = instance.running_info()
    if not info:
        print("It has not said where its page is yet. Try again in a moment.", flush=True)
        return
    print_details(info, lambda: fetch_state(info["url"]))
    if info["demo"] != args.demo:
        wanted = "demo" if args.demo else "real version"
        print(f"To use the {wanted} instead, stop this one first.", flush=True)
    if args.open:
        webbrowser.open(info["url"])


def main():
    parser = argparse.ArgumentParser(description="LoRa Messenger")
    parser.add_argument("--demo", action="store_true", help="run without a radio")
    parser.add_argument("--open", action="store_true", help="open the page in a browser")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--status", action="store_true",
                        help="exit with 0 if it is already running, 1 if not")
    args = parser.parse_args()

    lock = instance.acquire()  # held until this program ends
    if not lock:
        show_running(args)
        return
    if args.status:
        raise SystemExit(1)

    if args.demo or args.open:
        args.port = free_port(args.port)

    Handler.radio = Radio(demo=args.demo)
    try:
        server = ThreadingHTTPServer((args.host, args.port), Handler)
    except OSError as e:
        reason = (f"another program is using port {args.port}" if e.errno == errno.EADDRINUSE
                  else e)
        raise SystemExit(f"LoRa Messenger could not start: {reason}.")
    Handler.radio.start()
    info = {"url": f"http://localhost:{args.port}", "host": args.host, "demo": args.demo}
    instance.publish(lock, **info)

    def announce():
        if args.open:
            webbrowser.open(info["url"])
        print("LoRa Messenger is running.")
        print_details(info, Handler.radio.state)

    threading.Thread(target=announce, daemon=True).start()  # the page works meanwhile
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
