"""Radio state shared by the web GUI: settings, message history and the HAT itself."""

import base64
import binascii
import errno
import json
import random
import struct
import threading
import time
from collections import deque
from pathlib import Path

CONFIG_PATH = Path.home() / ".config" / "lora-chat" / "config.json"
BROADCAST = 0xFFFF
MAX_BYTES = 230  # the most one LoRa packet can carry (240-byte packet, minus addressing)
MAX_TEXT_BYTES = 2000  # a text message; longer messages are split into packets
MAX_AUDIO_BYTES = 16000  # a voice clip (about 5 seconds of compressed audio)
AUDIO_SECONDS = 5
AIR_SPEEDS = (2400, 4800, 9600, 19200, 38400, 62500)
POWERS = (10, 13, 17, 22)
RETRY_SECONDS = 5
CONNECTING = "Connecting..."

# Chunked packet format (both Pis must run this version to read it):
#   byte 0      protocol mark (0x02); plain text never starts with it
#   byte 1      type: 0 = text, 1 = audio/webm, 2 = audio/ogg, 3 = audio/mp4, 4 = audio/mpeg, 5 = audio/wav
#   bytes 2-3   message id (random, so chunks of different messages do not mix)
#   byte 4      chunk index (from 0)
#   byte 5      chunk count
#   bytes 6..   chunk data
# Short text (230 bytes or less) still goes as one plain-text packet, so the older app can read it.
PROTO = 0x02
HEADER = struct.Struct(">BBHBB")
CHUNK_BYTES = MAX_BYTES - HEADER.size
TEXT_TYPE = 0
MIME_TYPES = {"audio/webm": 1, "audio/ogg": 2, "audio/mp4": 3, "audio/mpeg": 4, "audio/wav": 5}
MIME_BY_CODE = {code: mime for mime, code in MIME_TYPES.items()}
REASSEMBLY_TIMEOUT = 30
PROGRESS_KEEP = 5  # how many finished incoming long messages stay in the state for a while


def validate(config):
    """Return a clean copy of config, or raise ValueError with a message for the user."""
    try:
        freq = int(config["frequency"])
        address = int(config["address"])
        power = int(config["power"])
        port = str(config["port"]).strip()
        air_speed = int(config.get("air_speed", AIR_SPEEDS[0]))
    except (KeyError, TypeError, ValueError):
        raise ValueError("Frequency, address and power must be whole numbers.")
    if not (850 <= freq <= 930 or 410 <= freq <= 493):
        raise ValueError("Frequency must be 850-930 MHz (or 410-493 MHz on the 400 MHz HAT).")
    if not 0 <= address < BROADCAST:
        raise ValueError("Address must be between 0 and 65534.")
    if power not in POWERS:
        raise ValueError("Power must be 10, 13, 17 or 22 dBm.")
    if air_speed not in AIR_SPEEDS:
        raise ValueError("Air speed must be 2400, 4800, 9600, 19200, 38400 or 62500 bps.")
    if not port.startswith("/dev/"):
        raise ValueError("Serial port must start with /dev/.")
    return {"frequency": freq, "address": address, "power": power, "port": port, "air_speed": air_speed}


class HatNode:
    """The real SX126X HAT."""

    def __init__(self, config):
        try:
            import sx126x  # imported here so demo mode works without Pi libraries
        except ImportError as e:
            raise RuntimeError(f"Raspberry Pi libraries are missing ({e.name}). Run this on the "
                               "Pi with the HAT, after setup.sh.")

        port = config["port"]
        self.air_speed = config["air_speed"]
        try:
            self.node = sx126x.sx126x(
                serial_num=port, freq=config["frequency"],
                addr=config["address"], power=config["power"], rssi=True,
                air_speed=self.air_speed)
        except OSError as e:  # includes pyserial's errors
            if e.errno == errno.ENOENT:
                raise RuntimeError(f"Serial port {port} does not exist. Run setup.sh and restart "
                                   "the Pi, or pick another port in Settings.")
            if e.errno == errno.EACCES:
                raise RuntimeError(f"No permission to use {port}. Run setup.sh and restart the Pi.")
            raise
        if not self.node.configured:
            self.close()
            raise RuntimeError("The LoRa HAT did not respond. Check that it is seated, the "
                               "M0/M1 jumpers are off and the UART jumper is on B.")

    def send(self, payload):
        n = self.node
        header = bytes([BROADCAST >> 8, BROADCAST & 0xFF, n.offset_freq,
                        n.addr >> 8, n.addr & 0xFF, n.offset_freq])
        n.send(header + payload)

    def read_packet(self):
        return self.node.read_packet()

    def close(self):
        self.node.ser.close()


class DemoNode:
    """Pretend radio: another node answers each message after a moment."""

    REPLIES = ("Got it, signal is clear here.", "Copy that.",
               "Loud and clear!", "Received. How far away are you?")

    def __init__(self, config):
        self.pending = deque()
        self.count = 0
        self.air_speed = AIR_SPEEDS[-1]  # demo sends fast, so clips do not take a minute

    def send(self, payload):
        time.sleep(0.05)
        if payload[:1] == bytes([PROTO]):
            return  # chunks of a long message or voice clip: no fake reply for each chunk
        text = self.REPLIES[self.count % len(self.REPLIES)]
        self.count += 1
        self.pending.append((time.time() + 1.5, text))

    def read_packet(self):
        if self.pending and self.pending[0][0] <= time.time():
            return 2, self.pending.popleft()[1].encode(), random.randint(-85, -45)
        return None

    def close(self):
        pass


class Radio:
    def __init__(self, demo=False):
        self.demo = demo
        self.config = {"frequency": 915, "address": random.randint(1, 999),
                       "power": 22, "port": "/dev/ttyAMA0", "air_speed": AIR_SPEEDS[0]}
        self.node = None
        self.error = CONNECTING
        self.last_log = None
        self.messages = deque(maxlen=500)
        self.next_id = 1
        self.radio_lock = threading.Lock()  # one user of the serial port at a time
        self.wake = threading.Event()
        self.data_lock = threading.Lock()   # guards messages, so the page never waits on the radio
        self.part_lock = threading.Lock()   # guards parts, incomplete incoming messages
        self.parts = {}                     # (sender, msg id) -> chunks received so far
        self.tx_queue = deque()             # (message id, packet) pairs waiting to go out, one by one
        self.tx_done = {}                   # message id -> packets sent so far (removed when all are sent)
        self.tx_from = {}                   # message id -> packet count of the message being sent
        self.tx_lock = threading.Lock()     # guards tx_queue, so progress counts stay exact
        self.tx_next_at = 0.0               # monotonic time when the next packet may go out
        self.rx_done = {}                   # message id set -> an incoming clip that just finished
        self.changed = {}                   # message id -> time it last changed (so the page sees updates)
        self._pending = {}                  # id -> placeholder message being received
        self.handover = threading.RLock()   # guards parts and _pending against state()
        if not demo:
            self._load()

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _load(self):
        try:
            self.config = validate({**self.config, **json.loads(CONFIG_PATH.read_text())})
        except FileNotFoundError:
            self._save()  # keep the random address across restarts
        except (ValueError, TypeError) as e:
            print(f"Ignoring bad settings in {CONFIG_PATH}: {e}")

    def _save(self):
        if self.demo:
            return
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps(self.config, indent=2))

    def _log(self, text):
        if text != self.last_log:  # it retries every few seconds; don't repeat the same error
            print(time.strftime("%H:%M:%S"), text, flush=True)
            self.last_log = text

    def _connect(self):
        """Open the radio with the current settings. Caller holds radio_lock."""
        self._disconnect(CONNECTING)
        try:
            self.node = (DemoNode if self.demo else HatNode)(self.config)
            self.error = None
            self._log("Radio connected.")
        except Exception as e:  # missing port, missing library, no reply from the HAT...
            self.error = str(e) or type(e).__name__
            self._log(f"Radio not connected: {self.error} Trying again every {RETRY_SECONDS} seconds.")

    def _disconnect(self, reason):
        if self.node:
            try:
                self.node.close()
            except Exception:
                pass
        self.node = None
        self.error = reason
        self.tx_queue.clear()
        if reason != CONNECTING:
            self._log(reason)

    def _run(self):
        while True:
            packet = None
            with self.radio_lock:
                if not self.node:
                    self._connect()
                if self.node:
                    try:
                        packet = self.node.read_packet()
                    except Exception as e:
                        self._disconnect(f"Radio connection lost: {e}")
                connected = self.node is not None
            if packet:
                sender, payload, rssi = packet
                self._handle_packet(sender, payload, rssi)
            self._send_next()
            busy = connected and bool(self.tx_queue)
            self.wake.wait(0.05 if busy else (0.1 if connected else RETRY_SECONDS))
            self.wake.clear()

    def _handle_packet(self, sender, payload, rssi):
        """Turn one received packet into a message, joining chunks when needed."""
        with self.handover:
            self._expire_parts(time.monotonic())  # clips that stopped arriving
            self._handle_packet_locked(sender, payload, rssi)

    def _expire_parts(self, now):
        """Mark incoming clips as failed if their packets stopped coming. Caller holds handover."""
        for old in [k for k, p in self.parts.items() if now - p["time"] > REASSEMBLY_TIMEOUT]:
            if self.parts[old]["clip"]:
                self._fill(old, None, now, retry=False)
            if old in self.parts:
                self.parts.pop(old, None)

    def _handle_packet_locked(self, sender, payload, rssi):
        if payload[:1] != bytes([PROTO]) or len(payload) < HEADER.size:
            self.add(sender=sender, text=payload.decode("utf-8", "replace"), rssi=rssi)
            return
        _, type_code, msg_id, index, count = HEADER.unpack_from(payload)
        mime = MIME_BY_CODE.get(type_code)
        if count < 1 or index >= count or (type_code != TEXT_TYPE and mime is None):
            return
        data = payload[HEADER.size:]
        now = time.monotonic()
        key = (sender, msg_id)
        if True:  # caller holds self.handover
            part = self.parts.get(key)
            if part is not None and (part["type"] != type_code or part["count"] != count):
                self.parts.pop(key)
                if part["clip"]:
                    self._fill(key, None, now, retry=False)
                self.parts.pop(key, None)
                return
            if part is None:
                # A clip is shown at once as a placeholder, so the page can show
                # "12 of 23 packets" while the rest arrives. The sound fills in at the end.
                part = {"type": type_code, "count": count, "chunks": {}, "time": now,
                        "clip": mime is not None, "show": None, "id": None,
                        "sender": sender, "mime": mime, "rssi": rssi, "message": None}
                self.parts[key] = part
                if part["clip"]:
                    part["id"], part["message"] = self._start_incoming_clip(sender, type_code, count, rssi)
            part["chunks"].setdefault(index, data)  # duplicate packets are counted once
            part["time"] = now
            got = len(part["chunks"])
            part["show"] = {"count": count, "packets": got}
            if got < count:
                return
            blob = b"".join(part["chunks"].get(i, b"") for i in range(count))
            if part["clip"]:
                self._fill(key, blob, now)
                return
            self.parts.pop(key)
        if type_code == TEXT_TYPE:
            self.add(sender=sender, text=blob.decode("utf-8", "replace"), rssi=rssi)

    def _fill(self, key, blob, now, retry=True):
        """Finish an incoming clip: add the sound, or mark it failed. Caller holds handover.
        retry=True: this is the last packet of a new message; if the id is taken, try again.
        retry=False: gave up; only update the placeholder that is already there."""
        part = self.parts.get(key)
        if part is None or not part.get("clip"):
            return
        ok = blob is not None and 0 < len(blob) <= MAX_AUDIO_BYTES
        audio = base64.b64encode(blob).decode("ascii") if ok else ""
        message = part["message"]
        if message is None:
            part["clip"] = False
            return
        with self.data_lock:
            if self._pending.get(part["id"]) is message:
                # The page showed the placeholder. It sees the same id get its sound now.
                message["pending"] = False
                message.pop("packets", None)
                message["audio"] = audio
                message["failed"] = not ok
                self._touch(part["id"])
            elif not (ok and retry):
                message.pop("pending", None)
                message.pop("packets", None)
                message["audio"] = ""
                message["failed"] = True
                self._touch(part["id"])
                self._pending.pop(part["id"], None)
                part["id"] = None
                part["clip"] = False
                return
            else:
                # No placeholder was shown. Add a complete message (with sound if it is OK).
                message = self.add(sender=part["sender"], text="", audio=audio, mime=part["mime"],
                                   rssi=part["rssi"])
                if not ok:
                    message["failed"] = True
                part["show"] = {"count": part["count"], "packets": len(part["chunks"])}
            self._pending.pop(part["id"], None)
            part["message"] = message
        if ok:
            self.rx_done[part["id"]] = time.monotonic()
            while len(self.rx_done) > PROGRESS_KEEP:
                del self.rx_done[next(iter(self.rx_done))]
            self.parts.pop(key, None)
        else:
            part["clip"] = False
            part["show"] = {"count": part["count"], "packets": len(part["chunks"]), "failed": True}
        self.wake.set()

    def _touch(self, msg_id):
        """Remember that a message changed, so the next state() call sends it again."""
        if msg_id is not None:
            self.changed[msg_id] = time.time()
            if len(self.changed) > 200:
                for old in sorted(self.changed, key=self.changed.get)[:len(self.changed) - 200]:
                    self.changed.pop(old, None)

    def add(self, **message):
        """Add a complete message with a new id."""
        with self.data_lock:
            message["id"] = self.next_id
            self.next_id += 1
            message["time"] = time.time()
            self.messages.append(message)
            return message

    def _start_incoming_clip(self, sender, type_code, count, rssi):
        """First packet of a clip: add the placeholder message that the page will show."""
        with self.data_lock:
            message = {"id": self.next_id, "sender": sender, "text": "",
                       "mime": MIME_BY_CODE[type_code], "rssi": rssi, "time": time.time(),
                       "pending": True, "packets": {"count": count, "packets": 0}}
            self.next_id += 1
            self.messages.append(message)
            self._pending[message["id"]] = message
            return message["id"], message

    def _frames(self, type_code, data):
        """Split data into LoRa packets. Chunk data is at most CHUNK_BYTES, so count fits one byte.
        Returns (msg_id, packets)."""
        msg_id = random.randint(1, 65535)
        chunks = [data[i:i + CHUNK_BYTES] for i in range(0, len(data), CHUNK_BYTES)]
        packets = [HEADER.pack(PROTO, type_code, msg_id, i, len(chunks)) + chunk
                   for i, chunk in enumerate(chunks)]
        return msg_id, packets

    def _gap(self, payload_len):
        """Approximate time one packet needs on the air, so queued packets do not overrun the HAT."""
        speed = getattr(self.node, "air_speed", None)
        if speed is None:
            speed = self.config.get("air_speed", AIR_SPEEDS[0])
        return max(0.08, payload_len * 8 / speed * 1.25 + 0.1)

    def _queue_or_send(self, frames, message, msg_id=None):
        with self.tx_lock:
            if not self.node:
                raise RuntimeError("Not sent: the radio is not connected.")
            if len(frames) == 1 and not self.tx_queue:
                try:
                    self.node.send(frames[0])
                except Exception as e:
                    self._disconnect(f"Radio connection lost: {e}")
                    raise RuntimeError("Not sent: the radio connection was lost.")
                self.tx_next_at = time.monotonic() + self._gap(len(frames[0]))
                self.add(**message)
                return
            self.tx_next_at = max(self.tx_next_at, time.monotonic() + self._gap(MAX_BYTES))
            added = self.add(**message)
            self.tx_done[added["id"]] = 0
            self.tx_from[added["id"]] = len(frames)
            self.tx_queue.extend((added["id"], packet) for packet in frames)
        self.wake.set()

    def _send_next(self):
        """Send one queued packet if it is time. Called from the radio loop."""
        if not self.tx_queue or time.monotonic() < self.tx_next_at:
            return
        with self.tx_lock:
            if not self.node:
                self.tx_queue.clear()
                self.tx_done.clear()
                self.tx_from.clear()
                return
            if not self.tx_queue or time.monotonic() < self.tx_next_at:
                return
            msg_id, payload = self.tx_queue.popleft()
            try:
                self.node.send(payload)
            except Exception as e:
                self._disconnect(f"Radio connection lost: {e}")
                return
            self.tx_next_at = time.monotonic() + self._gap(len(payload))
            self.wake.set()  # wake the loop at the next time, so the progress shown stays smooth
            if msg_id in self.tx_done:
                self.tx_done[msg_id] += 1
                if not any(mid == msg_id for mid, _ in self.tx_queue):
                    self.tx_done.pop(msg_id, None)  # finished: the bubble no longer shows packets
                    self.tx_from.pop(msg_id, None)

    def send(self, text=None, audio=None, mime=None, seconds=None):
        if audio is not None:
            return self._send_audio(audio, mime, seconds)
        return self._send_text(text)

    def _send_text(self, text):
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Type a message first.")
        text = text.strip()
        payload = text.encode("utf-8")
        if len(payload) > MAX_TEXT_BYTES:
            raise ValueError(f"Message is too long ({len(payload)} of {MAX_TEXT_BYTES} bytes).")
        if len(payload) <= MAX_BYTES:
            frames = [payload]  # plain text: the older app can still read short messages
            msg_id = None
        else:
            msg_id, frames = self._frames(TEXT_TYPE, payload)
        self._queue_or_send(frames, dict(sender=None, text=text, rssi=None), msg_id)

    def _send_audio(self, audio, mime, seconds):
        if not isinstance(audio, str) or not audio.strip():
            raise ValueError("The voice clip is empty.")
        type_code = MIME_TYPES.get(mime)
        if type_code is None:
            raise ValueError("Unsupported audio format.")
        if len(audio) > (MAX_AUDIO_BYTES // 3 + 2) * 4:
            raise ValueError(f"Voice clip is too big (limit {MAX_AUDIO_BYTES} bytes).")
        try:
            blob = base64.b64decode(audio, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("The voice clip is damaged.")
        if not 1 <= len(blob) <= MAX_AUDIO_BYTES:
            raise ValueError(f"Voice clip must be 1 to {MAX_AUDIO_BYTES} bytes.")
        if not isinstance(seconds, (int, float)) or not 0 < seconds <= 60:
            seconds = None
        else:
            seconds = round(float(seconds), 1)
        clean = base64.b64encode(blob).decode("ascii")
        msg_id, frames = self._frames(type_code, blob)
        self._queue_or_send(frames, dict(sender=None, text="", audio=clean, mime=mime,
                                         seconds=seconds, rssi=None), msg_id)

    def configure(self, changes):
        if not isinstance(changes, dict):
            raise ValueError("Invalid settings.")
        config = validate({**self.config, **changes})
        with self.radio_lock:
            self.config = config
            self._save()
            self._connect()
            self.wake.set()  # start listening now if the loop was waiting to retry
            if self.error:
                raise RuntimeError(f"Settings saved, but the radio is not connected: {self.error}")

    def state(self, after=0, since=0):
        """Messages newer than `after`, plus messages that changed after `since` (a clip that
        was still arriving). The page sends back the `now` it got last time as `since`."""
        # Packet progress: text = being sent (packets sent so far), queued = waiting to start,
        # done = incoming clip that just finished (the page removes its bar). A clip that is still
        # arriving carries its own packets count in its message.
        progress = {"text": {}, "done": {}}
        with self.tx_lock:
            for msg_id, sent in self.tx_done.items():
                progress["text"][str(msg_id)] = {"count": self.tx_from.get(msg_id, 0), "packets": sent}
        with self.handover:
            self._expire_parts(time.monotonic())
            with self.data_lock:
                for part in self.parts.values():
                    placeholder = self._pending.get(part["id"])
                    if placeholder is not None and part["show"] is not None:
                        if placeholder.get("packets") != part["show"]:
                            placeholder["packets"] = part["show"]
                            self._touch(placeholder["id"])
                for message_id in self.rx_done:
                    progress["done"][str(message_id)] = True
        queued = {}
        with self.tx_lock:
            for msg_id, count in self.tx_from.items():
                if msg_id in self.tx_done:
                    queued[str(msg_id)] = {"count": count}
        progress["queued"] = queued
        now = time.time()
        with self.data_lock:
            messages = [m for m in self.messages
                        if m["id"] > after or self.changed.get(m["id"], 0) > since]
            last_id = self.next_id - 1
        return {"connected": self.node is not None, "error": self.error, "demo": self.demo,
                "config": self.config, "max_bytes": MAX_TEXT_BYTES,
                "max_audio_bytes": MAX_AUDIO_BYTES, "audio_seconds": AUDIO_SECONDS,
                "messages": messages, "last_id": last_id, "progress": progress, "now": now}
