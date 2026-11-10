"""Print drone_body state lines published by the scene. Runs on system Python."""

from __future__ import annotations

import sys
import time

from gz.msgs10.stringmsg_pb2 import StringMsg
from gz.transport13 import Node


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: state_printer.py OBJECT_NAME RATE_HZ", file=sys.stderr)
        return 2
    object_name, rate_text = argv[1], argv[2]
    try:
        rate_hz = float(rate_text)
    except ValueError:
        print(f"drydock: bad rate {rate_text}", file=sys.stderr)
        return 2
    if rate_hz <= 0:
        print("drydock: rate must be > 0", file=sys.stderr)
        return 2

    topic = f"/drydock/{object_name}/state"
    latest = {"line": None}
    node = Node()

    def on_message(msg: StringMsg) -> None:
        latest["line"] = msg.data

    if not node.subscribe(StringMsg, topic, on_message):
        print(f"drydock: cannot subscribe to {topic}", file=sys.stderr)
        return 1

    print(f"drydock: watching {topic}", flush=True)
    period = 1.0 / rate_hz
    next_print = time.monotonic()
    printed = None
    while True:
        now = time.monotonic()
        if now >= next_print:
            line = latest["line"]
            if line and line != printed:
                print(f"{object_name} {line}", flush=True)
                printed = line
            next_print = now + period
        time.sleep(min(0.01, period))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
