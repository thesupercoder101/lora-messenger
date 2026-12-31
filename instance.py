"""Makes sure only one copy of LoRa Messenger runs at a time.

The running copy holds a lock on a small file that also says where its page is. The system
releases the lock when the program ends, even after a crash, so it can't get stuck.
"""

import json
import time

from radio import CONFIG_PATH

LOCK_PATH = CONFIG_PATH.with_name("running.lock")

try:
    import fcntl

    def _lock(f):
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
except ImportError:  # Windows
    import msvcrt

    def _lock(f):
        f.seek(1 << 20)  # Windows blocks reading locked bytes, so lock one past the text
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)


def acquire():
    """Return the lock file, to be kept open while running, or None if another copy has it."""
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    f = open(LOCK_PATH, "a+b", buffering=0)
    for attempt in range(3):  # a --status check may hold the lock for an instant
        try:
            _lock(f)
        except OSError:
            time.sleep(0.1)
        else:
            f.truncate(0)
            return f
    f.close()
    return None


def publish(f, **info):
    """Record where the running copy's page is."""
    f.write(json.dumps(info).encode())


def running_info():
    """Return what the running copy published, or {} if it hasn't said within 2 seconds."""
    for _ in range(20):
        try:
            return json.loads(LOCK_PATH.read_bytes())
        except (OSError, ValueError):
            time.sleep(0.1)  # it is still starting
    return {}
