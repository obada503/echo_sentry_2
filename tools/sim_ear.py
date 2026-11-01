"""Shared plumbing for the simulated ears (tools/fake_node.py, tools/audio_ear.py).

Both stand in for ESP32 nodes by publishing the same score/status messages the firmware
does (firmware/main/telemetry.c, net.c), tagged fw="<version>-sim" so the hub can tell
them apart (hub/src/echo_sentry_hub/models.py's SIMULATED_FW_SUFFIX).

Automatic switchover: `RealEarWatch` listens to every node's scores. As soon as a score
from real firmware (fw without the "-sim" suffix) arrives for a node this process is
simulating, that node's simulated ear stops for good — it never resumes, even if the
real ear later goes silent, so a dead ESP32 is reported offline by the hub instead of
being masked by fake data. The hub does its half in Hub._handle_score: it retires the
node's simulated history so the real ear builds its own baseline.
"""

from __future__ import annotations

import json
import signal
import threading
import time

import paho.mqtt.client as mqtt

TOPIC_PREFIX = "echo-sentry/v1"
SEQ_PER_BOOT = 1_000_000_000  # matches firmware/main/telemetry.c
SIMULATED_FW_SUFFIX = "-sim"  # matches hub/src/echo_sentry_hub/models.py


class RealEarWatch:
    """Tracks which nodes have a real ESP32 publishing, and stands simulated ones down."""

    def __init__(self, client: mqtt.Client, nodes: list[str], enabled: bool = True) -> None:
        self.client = client
        self.nodes = set(nodes)
        self.enabled = enabled
        self._real: set[str] = set()
        self._lock = threading.Lock()
        if enabled:
            client.on_message = self._on_message
            client.on_connect = self._on_connect  # re-subscribe after a broker reconnect
            client.subscribe(f"{TOPIC_PREFIX}/+/score", qos=0)

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:  # noqa: ANN001, ARG002
        client.subscribe(f"{TOPIC_PREFIX}/+/score", qos=0)

    def _on_message(self, client, userdata, msg) -> None:  # noqa: ANN001, ARG002
        try:
            node = msg.topic.split("/")[-2]
            fw = str(json.loads(msg.payload.decode("utf-8")).get("fw", ""))
        except (UnicodeDecodeError, json.JSONDecodeError, AttributeError, IndexError):
            return
        if node not in self.nodes or fw.endswith(SIMULATED_FW_SUFFIX):
            return
        with self._lock:
            if node in self._real:
                return
            self._real.add(node)
        print(f"real ear detected for {node} (fw {fw}): its simulated ear stops now",
              flush=True)

    def is_real(self, node: str) -> bool:
        with self._lock:
            return node in self._real

    def simulated_nodes(self) -> list[str]:
        return [n for n in sorted(self.nodes) if not self.is_real(n)]


def _raise_interrupt(signum, frame) -> None:  # noqa: ANN001, ARG001
    raise KeyboardInterrupt


def connect(host: str, port: int) -> mqtt.Client:
    # systemd stops services with SIGTERM: shut down like ctrl-C (publish "offline").
    signal.signal(signal.SIGTERM, _raise_interrupt)
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.connect(host, port, keepalive=30)
    client.loop_start()
    return client


def wait_for_real_ears(watch: RealEarWatch, seconds: float) -> None:
    """Listens before publishing anything, so a real ear that is already running isn't
    joined by a fake one (or has its retained status overwritten)."""
    if not watch.enabled or seconds <= 0:
        return
    print(f"listening {seconds:.0f}s for real ESP32 ears before simulating...", flush=True)
    time.sleep(seconds)


def publish_status(client: mqtt.Client, nodes: list[str], status: str) -> None:
    # Same payload firmware/main/net.c publishes on connect (and as its last-will).
    for node in nodes:
        info = client.publish(f"{TOPIC_PREFIX}/{node}/status",
                              json.dumps({"status": status}), qos=1, retain=True)
        info.wait_for_publish(timeout=2)


def publish_score(client: mqtt.Client, node: str, payload: dict) -> None:
    client.publish(f"{TOPIC_PREFIX}/{node}/score", json.dumps(payload), qos=1)


def add_common_args(p) -> None:  # noqa: ANN001 - argparse.ArgumentParser
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=1883)
    p.add_argument("--nodes", type=int, default=5)
    p.add_argument("--interval", type=float, default=10.0, help="seconds between scores")
    p.add_argument("--boot-count", type=int, default=0,
                   help="simulated node boot number; seq = boot_count * 1e9 + n, as the "
                        "firmware does. Re-run with a higher value to simulate a reboot")
    p.add_argument("--no-yield", dest="yield_to_real", action="store_false",
                   help="keep simulating a node even after a real ESP32 reports under its id")
    p.add_argument("--detect-s", type=float, default=12.0,
                   help="seconds to listen for real ears before starting (0 = don't wait)")
