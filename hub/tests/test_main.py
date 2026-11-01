from __future__ import annotations

import asyncio
import socket

import pytest
from echo_sentry_hub.__main__ import Hub
from echo_sentry_hub.config import EvidenceConfig, Settings
from echo_sentry_hub.ingest import IngestMessage
from echo_sentry_hub.models import ScorePayload

SEQ_PER_BOOT = 1_000_000_000  # firmware/main/telemetry.c


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _score(seq: int, t: int = 1_789_435_200, fw: str = "1.0") -> ScorePayload:
    return ScorePayload(
        node="es-01", t=t, seq=seq, err_mean=1.0, err_p95=1.4, err_max=2.0,
        rms_dbfs=-40.0, model="m", cfg="c", fw=fw,
    )


@pytest.fixture
def hub(tmp_path, monkeypatch) -> Hub:
    settings = Settings(
        db_path=tmp_path / "hub.db",
        evidence=EvidenceConfig(listen_host="127.0.0.1", listen_port=_free_port()),
    )
    h = Hub(settings)

    async def _noop() -> None:
        return None

    # No broker in unit tests — messages are fed straight into the ingest queue.
    monkeypatch.setattr(h.ingest, "start", _noop)
    monkeypatch.setattr(h.ingest, "stop", _noop)
    return h


async def test_hub_exposes_no_evidence_endpoint_and_still_stores_scores(hub):
    run = asyncio.create_task(hub.run())
    await asyncio.sleep(0.2)
    try:
        with pytest.raises(OSError):
            await asyncio.open_connection("127.0.0.1", hub.settings.evidence.listen_port)

        hub.ingest.queue.put_nowait(IngestMessage(kind="score", node="es-01", payload=_score(1)))
        rows = []
        for _ in range(50):
            await asyncio.sleep(0.05)
            rows = hub.store.scores_since(node="es-01", since_ts=0)
            if rows:
                break
    finally:
        hub.request_stop()
        await run
    assert len(rows) == 1


async def test_scores_after_reboot_are_stored_not_dropped_as_duplicates(hub):
    hub.store.connect()
    try:
        await hub._handle_score("es-01", _score(1 * SEQ_PER_BOOT + 0))
        await hub._handle_score("es-01", _score(1 * SEQ_PER_BOOT + 0))  # QoS1 redelivery
        await hub._handle_score("es-01", _score(2 * SEQ_PER_BOOT + 0))  # after reboot
        rows = hub.store.scores_since(node="es-01", since_ts=0)
    finally:
        hub.store.close()
    assert [r["seq"] for r in rows] == [SEQ_PER_BOOT, 2 * SEQ_PER_BOOT]


def test_check_offline_flags_silent_node_once_and_recovers(hub):
    cfg = hub.settings.detector
    limit = cfg.offline_after_missed * cfg.score_interval_s

    hub._mark_seen("es-01", now=1000.0)
    assert hub.check_offline(now=1000.0 + limit) == []
    assert hub.check_offline(now=1000.0 + limit + 1) == ["es-01"]
    assert hub.check_offline(now=1000.0 + limit + 60) == []  # already flagged, not repeated

    hub._mark_seen("es-01", now=2000.0)  # scores resume
    assert hub.check_offline(now=2001.0) == []


def test_check_offline_ignores_nodes_never_seen(hub):
    assert hub.check_offline(now=10_000_000.0) == []


async def test_first_real_score_retires_simulated_history(hub):
    hub.store.connect()
    try:
        for seq in range(3):
            await hub._handle_score("es-01", _score(seq, fw="0.0.0-sim"))
        alert_id = hub.store.open_alert(
            node="es-01", condition="anomaly", severity="high", opened_ts=1, peak_z=9.0
        )
        await hub._handle_score("es-01", _score(SEQ_PER_BOOT, fw="0.1.0"))  # real ESP32
        await hub._handle_score("es-01", _score(5, fw="0.0.0-sim"))  # stray fake score

        rows = hub.store.scores_since(node="es-01", since_ts=0)
        reasons = {(r["fw"], r["seq"]): r["quarantine_reason"] for r in rows}
        alert = hub.store.most_recent_alert(node="es-01", condition="anomaly")
    finally:
        hub.store.close()
    assert alert_id and alert is None  # simulated alerts don't set a cooldown on the real node
    assert reasons[("0.1.0", SEQ_PER_BOOT)] is None
    assert reasons[("0.0.0-sim", 5)] == "simulated_after_real"
    assert all(reasons[("0.0.0-sim", s)] == "simulated" for s in range(3))


async def test_real_node_is_remembered_across_hub_restarts(hub, tmp_path):
    hub.store.connect()
    await hub._handle_score("es-01", _score(SEQ_PER_BOOT, fw="0.1.0"))
    hub.store.close()

    restarted = Hub(Settings(db_path=tmp_path / "hub.db"))
    restarted.store.connect()
    try:
        await restarted._handle_score("es-01", _score(1, fw="0.0.0-sim"))
        row = restarted.store.scores_since(node="es-01", since_ts=0)[-1]
    finally:
        restarted.store.close()
    assert row["quarantine_reason"] == "simulated_after_real"


async def test_scores_below_machine_off_floor_are_stored_but_not_scored(tmp_path):
    from echo_sentry_hub.config import DetectorConfig

    hub = Hub(Settings(db_path=tmp_path / "hub.db",
                       detector=DetectorConfig(machine_off_rms_dbfs=-60.0)))
    hub.store.connect()
    try:
        quiet = _score(1).model_copy(update={"rms_dbfs": -80.0})
        await hub._handle_score("es-01", quiet)
        await hub._handle_score("es-01", _score(2))  # rms_dbfs -40: machine running
        rows = hub.store.scores_since(node="es-01", since_ts=0)
    finally:
        hub.store.close()
    assert [(r["seq"], r["quarantine_reason"]) for r in rows] == [(1, "machine_off"), (2, None)]
    assert rows[0]["state"] is None and rows[1]["state"] is not None
