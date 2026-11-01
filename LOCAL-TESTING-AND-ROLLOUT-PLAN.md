# Local Testing and Rollout Plan

| Document | Use it for |
|---|---|
| [PI-README.md](PI-README.md) | **Master guide.** Every command from cloning on the Pi through flashing a real ESP32 |
| [SWITCHOVER.md](SWITCHOVER.md) | Moving between the testing setup and production, in both directions |
| [GAPS-IN-PLAIN-TERMS.md](GAPS-IN-PLAIN-TERMS.md) | What is fixed and what is still open |
| this file | The data rule, the optional Windows rehearsal, the record of code changes, and go-live criteria |

## Data rule

The Raspberry Pi receives and stores anomaly scores and device metadata only. Raw audio is processed in the ESP32's working RAM and is never written to flash, a file, a database, or the network.

The original code broke this rule: the firmware uploaded a WAV clip on a high score, and the hub ran an HTTP server (port 8765) that saved it. Both are removed ([code changes](#code-changes-made)). Do not enable the firmware's capture mode or run `capture_serial.py` / `capture_server.py`: they record audio.

Test audio for the simulated ear (`tools/make_test_wavs.py`, `tools/fetch_dcase.py`) is generated or public, never recorded on site. It is stored outside the repo and deleted before production ([SWITCHOVER.md](SWITCHOVER.md)).

## Model limitation

The embedded TFLite model is a placeholder trained on synthetic audio. Because site audio can't be stored, it can't be retrained on your machines. Either train on a public dataset (DCASE/MIMII), or approve a separate training-data policy, before claiming machine-specific detection. The hub's per-node baseline is learned from scores alone and needs no audio. Don't describe the placeholder as validated.

## Optional: Windows rehearsal

Not required: [PI-README.md](PI-README.md) runs the same tests on the Pi. Needs Python 3.13 and Mosquitto (<https://mosquitto.org/download/>; check with `Get-Service mosquitto`).

```powershell
$repo = "D:\MyStuff\innovation\echo-sentry"
Set-Location "$repo\hub"
py -3.13 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -e . pytest pytest-asyncio
& .\.venv\Scripts\python.exe -m pytest
```

Expect `38 passed`. Alert test, hub window (fresh database each run, because the hub discards repeated sequence numbers):

```powershell
$testRoot = Join-Path $env:TEMP "echo-sentry-test"
Remove-Item -Recurse -Force $testRoot -ErrorAction SilentlyContinue
$env:ECHO_SENTRY_DB_PATH = Join-Path $testRoot "hub.db"
$env:ECHO_SENTRY_MQTT__HOST = "127.0.0.1"
$env:ECHO_SENTRY_DEV_SINK = "true"
$env:ECHO_SENTRY_DETECTOR__SCORE_INTERVAL_S = "1"
$env:ECHO_SENTRY_NODE_IDS = '["es-01","es-02","es-03"]'
& "$repo\hub\.venv\Scripts\python.exe" -m echo_sentry_hub
```

Fake-node window:

```powershell
& "$repo\hub\.venv\Scripts\python.exe" "$repo\tools\fake_node.py" --host 127.0.0.1 --nodes 3 --interval 1 --detect-s 0 --spike-node es-01 --spike-after-s 200 --spike-magnitude 1 --spike-duration-s 60
```

Expect a `sink.console` line with `"kind": "opened"` and `"condition": "anomaly"` for `es-01` shortly after the spike starts. A `degradation_trend` digest may appear too. Stop both with `Ctrl+C`; a traceback on Windows is harmless.

To try the audio ear on Windows, also install `pyyaml numpy ai-edge-litert` and run `tools/setup_audio_ear.sh` from Git Bash with `CXX=g++` (MinGW) or `clang++`.

## Code changes made

| Area | Change | Why |
|---|---|---|
| Firmware | `app_main.c` no longer calls `evidence_capture_and_upload()`; `evidence.c` is out of the build | Data rule |
| Firmware | `telemetry.c`: `seq = boot_count * 1e9 + n`, with the boot count kept in NVS | The hub silently discarded every score after a reboot |
| Firmware | `app_main.c` includes `<stdlib.h>` | `malloc` was only declared through the removed `evidence.h` |
| Hub | Evidence HTTP server not started; a test checks no port opens | Data rule |
| Hub | `StatusPayload` accepts the firmware's `{"status": ...}`; `hub.node_offline` after 3 missed scores | Dead nodes went unnoticed |
| Hub | First real score for a node quarantines its simulated history (`Store.retire_simulated_history`) | Real ears must not inherit a fake baseline |
| Hub | Nodes without a baseline retry every minute instead of hourly | First alert possible ~17 min after a node starts, not up to an hour later |
| Hub | Scores below `ECHO_SENTRY_DETECTOR__MACHINE_OFF_RMS_DBFS` are stored as `machine_off` and not scored | Required by comprehensive-plan.md §5; the setting existed but was ignored |
| Tools | `audio_ear.py`, `sim_ear.py`, `setup_audio_ear.sh` | Test with real sound and no ESP32, with automatic handover |
| Tools | `make_test_wavs.py`, `fetch_dcase.py` | Test audio |
| Tools | `fake_node.py`: `--boot-count`, status messages, handover | Restart and handover tests |
| Tools | `gen_config.py` uses UTF-8 and `$CXX`; `gen_frontend_tables.cc` defines `_USE_MATH_DEFINES`; `build_native_frontend.sh` builds on Linux and Windows | The firmware config step failed on Windows; the frontend only built on macOS |
| Repo | `five_seconds.wav` deleted; `*.wav` ignored; `.gitattributes` keeps `.sh` files LF | No audio in the repo; scripts must run on the Pi |
| Hub deploy | `hub/deploy/*.service` | Optional systemd services |

## Rollout stages

| Stage | Where | Guide | Done when |
|---|---|---|---|
| 1. Hub and simulated ears | Pi | PI-README §1–7 | Tests A–C pass; port 8765 closed |
| 2. Pi network for nodes | Pi | PI-README §9 | Hotspot, broker, and chrony restart without errors |
| 3. First real ESP32 | PC + ESP32 | PI-README §9 | Scores with `fw` `0.1.0` and today's time; handover logged |
| 4. Production switch | Pi | SWITCHOVER.md | Simulated ear off, test audio deleted, fresh database |
| 5. Pilot | Site | below | Thresholds set from reviewed results |

## Go-live criteria

- Hub tests pass on the Pi.
- A simulated fault opens an alert; a simulated restart loses no scores.
- No audio server is listening, `find ~ -name '*.wav'` prints nothing, and MQTT carries numbers only.
- Every real node reports scores with correct timestamps, without capture mode.
- A monitored pilot across all normal operating states is done. False alarms, missed events and outages are recorded, and thresholds are tuned with `tools/replay.py` on that history.
- The model-data approach is documented.
