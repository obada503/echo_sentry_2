"""Entrypoint — wires ingest -> detector -> alerting -> outbox -> forwarder -> sinks,
per comprehensive-plan.md §2.4.

Score-only: the hub receives scores and metadata over MQTT and never starts the
evidence HTTP intake (evidence.py), so no audio can reach or be stored on the Pi —
see LOCAL-TESTING-AND-ROLLOUT-PLAN.md.
"""

from __future__ import annotations

import asyncio
import json
import logging
import signal
import time

import structlog

from echo_sentry_hub.alerting import AlertEvent, AlertManager
from echo_sentry_hub.config import Settings
from echo_sentry_hub.detector import Detector
from echo_sentry_hub.forwarder import Forwarder
from echo_sentry_hub.ingest import MqttIngest
from echo_sentry_hub.models import SIMULATED_FW_SUFFIX, ScorePayload, StatusPayload
from echo_sentry_hub.sinks.base import Sink
from echo_sentry_hub.sinks.console import ConsoleSink
from echo_sentry_hub.sinks.powerbi import PowerBiSink
from echo_sentry_hub.sinks.teams import TeamsSink
from echo_sentry_hub.store import Store

log = structlog.get_logger(__name__)

# Conditions that never page directly — see comprehensive-plan.md §6. They still get
# recorded to the console sink (if enabled) for visibility; a real weekly-digest job
# would query `alert WHERE condition = 'degradation_trend'` on its own schedule.
_DIGEST_ONLY_CONDITIONS = {"degradation_trend"}


def configure_logging(level: str) -> None:
    logging.basicConfig(format="%(message)s", level=level)
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.add_log_level,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, level.upper(), logging.INFO)
        ),
    )


class Hub:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.store = Store(settings.db_path)
        self.detector = Detector(self.store, settings.detector, settings.node_ids)
        self.alerting = AlertManager(self.store, settings.alerting)
        self.ingest = MqttIngest(settings.mqtt, settings.node_ids)

        self.sinks: dict[str, Sink] = {}
        if settings.teams.workflow_url:
            self.sinks["teams"] = TeamsSink(settings.teams)
        if settings.powerbi.push_url:
            self.sinks["powerbi"] = PowerBiSink(settings.powerbi)
        if settings.dev_sink or not self.sinks:
            self.sinks["console"] = ConsoleSink()

        self.forwarder = Forwarder(self.store, self.sinks)
        self._stop = asyncio.Event()
        # Dead-man detection: wall-clock receipt time of each node's latest score, and
        # the nodes currently flagged offline. In memory only — a hub restart re-learns.
        self._last_score_at: dict[str, float] = {}
        self._offline: set[str] = set()
        # Nodes that have reported from real firmware; loaded from the store on first use.
        self._real_nodes: set[str] | None = None

    async def run(self) -> None:
        self.store.connect()
        await self.ingest.start()

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._stop.set)
            except NotImplementedError:
                pass  # non-POSIX dev environments (e.g. Windows)

        tasks = [
            asyncio.create_task(self._consume_loop(), name="consume"),
            asyncio.create_task(self._baseline_loop(), name="baseline"),
            asyncio.create_task(self.forwarder.run(), name="forwarder"),
            asyncio.create_task(self._offline_loop(), name="offline"),
        ]
        try:
            await self._stop.wait()
        finally:
            self.forwarder.stop()
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.ingest.stop()
            self.store.close()

    def request_stop(self) -> None:
        self._stop.set()

    async def _consume_loop(self) -> None:
        while True:
            message = await self.ingest.queue.get()
            if message.kind == "score":
                assert isinstance(message.payload, ScorePayload)
                self._mark_seen(message.node)
                await self._handle_score(message.node, message.payload)
            elif message.kind == "status":
                assert isinstance(message.payload, StatusPayload)
                log.info("hub.node_status", node=message.node, status=message.payload.status)
            # health/evidence-announce messages are validated on receipt (see ingest.py)
            # but don't drive any state.

    # ---- dead-man detection ---------------------------------------------------------

    def _mark_seen(self, node: str, now: float | None = None) -> None:
        self._last_score_at[node] = time.time() if now is None else now
        if node in self._offline:
            self._offline.discard(node)
            log.info("hub.node_back_online", node=node)

    def check_offline(self, now: float | None = None) -> list[str]:
        """Flags nodes that have missed `offline_after_missed` score intervals.

        Returns the nodes newly flagged on this call. A node that has never reported
        since the hub started is not flagged — there's nothing to compare against.
        """
        now = time.time() if now is None else now
        cfg = self.settings.detector
        limit = cfg.offline_after_missed * cfg.score_interval_s
        newly_offline = [
            node for node, seen in self._last_score_at.items()
            if node not in self._offline and now - seen > limit
        ]
        for node in newly_offline:
            self._offline.add(node)
            log.warning(
                "hub.node_offline", node=node, silent_s=int(now - self._last_score_at[node])
            )
        return newly_offline

    async def _offline_loop(self) -> None:
        while True:
            await asyncio.sleep(self.settings.detector.score_interval_s)
            self.check_offline()

    async def _handle_score(self, node: str, payload: ScorePayload) -> None:
        # Real-ear handover: the first real score for a node retires its simulated
        # history; simulated scores for that node from then on are quarantined.
        if self._real_nodes is None:
            self._real_nodes = await asyncio.to_thread(
                self.store.nodes_with_real_scores, SIMULATED_FW_SUFFIX
            )
        if not payload.simulated and node not in self._real_nodes:
            self._real_nodes.add(node)
            retired = await asyncio.to_thread(
                self.store.retire_simulated_history, node, SIMULATED_FW_SUFFIX
            )
            log.info("hub.real_node_detected", node=node, fw=payload.fw,
                     simulated_scores_retired=retired)

        expected = self.settings.expected_config_hash
        quarantine_reason = None
        if expected is not None and payload.cfg != expected:
            quarantine_reason = "cfg_mismatch"
        elif payload.simulated and node in self._real_nodes:
            quarantine_reason = "simulated_after_real"
        elif (off_floor := self.settings.detector.machine_off_rms_dbfs) is not None \
                and payload.rms_dbfs < off_floor:
            # A stopped machine is not an anomalous one (comprehensive-plan.md §5, "Also
            # required"): stored for the record, never scored or used in a baseline.
            quarantine_reason = "machine_off"
        quarantined = quarantine_reason is not None
        raw = payload.model_dump_json()

        score_id = await asyncio.to_thread(
            self.store.insert_score,
            node=node, ts=payload.t, seq=payload.seq, err_mean=payload.err_mean,
            err_p95=payload.err_p95, err_max=payload.err_max, rms_dbfs=payload.rms_dbfs,
            model=payload.model, cfg=payload.cfg, fw=payload.fw, raw=raw,
            quarantined=quarantined, quarantine_reason=quarantine_reason,
        )
        if score_id is None:
            return  # duplicate delivery (QoS1 redelivery) — already stored, nothing to do
        if quarantined:
            log.warning("hub.score_quarantined", node=node, reason=quarantine_reason,
                        cfg=payload.cfg, expected=expected)
            return

        result = await asyncio.to_thread(
            self.detector.process_score, node=node, err_mean=payload.err_mean, ts=payload.t
        )
        await asyncio.to_thread(
            self.store.update_score_detector_outputs, score_id,
            z=result.z, z_corrected=result.z_corrected, z_ewma=result.ewma,
            cusum=result.cusum, state=result.state,
        )

        events = await asyncio.to_thread(self.alerting.handle_result, result)
        for event in events:
            await self._enqueue_notifications(event)

    async def _enqueue_notifications(self, event: AlertEvent) -> None:
        payload = {
            "kind": event.kind, "alert_id": event.alert_id, "node": event.node,
            "condition": event.condition, "severity": event.severity, "ts": event.ts,
            "peak": event.peak,
        }
        body = json.dumps(payload)
        target_sinks = list(self.sinks)
        if event.condition in _DIGEST_ONLY_CONDITIONS:
            target_sinks = [s for s in target_sinks if s == "console"]
        for sink_name in target_sinks:
            await asyncio.to_thread(
                self.store.enqueue_outbox, sink=sink_name, payload=body, created_ts=event.ts
            )

    async def _baseline_loop(self) -> None:
        """Recalibrates each node's baseline (comprehensive-plan.md §5, Stage 1).

        Checked hourly rather than strictly at midnight — recalibrate_baseline() is
        cheap and idempotent, so the exact cadence doesn't matter as long as it's
        regular; comprehensive-plan.md's "nightly" is a recommendation, not a
        correctness requirement.
        """
        while True:
            now = int(time.time())
            for node in self.settings.node_ids:
                await asyncio.to_thread(self.detector.recalibrate_baseline, node, now)
            # Nodes still without a first baseline are retried every minute, so a new
            # node can alert ~17 min after its first score rather than up to an hour later.
            for _ in range(60):
                await asyncio.sleep(60)
                now = int(time.time())
                for node in self.settings.node_ids:
                    if not await asyncio.to_thread(self.detector.has_baseline, node):
                        await asyncio.to_thread(self.detector.recalibrate_baseline, node, now)


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    hub = Hub(settings)
    asyncio.run(hub.run())


if __name__ == "__main__":
    main()
