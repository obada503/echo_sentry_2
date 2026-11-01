# Start Here

Echo Sentry: ESP32 "ears" listen to machines and send an anomaly score every 10 seconds to a Raspberry Pi, which stores the scores and raises alerts. Project overview and wiring: [README.md](README.md).

## Documents

| File | Purpose |
|---|---|
| [PI-README.md](PI-README.md) | **Every command, in order**, from cloning on the Pi through tests with simulated ears to bringing up a real ESP32 |
| [SWITCHOVER.md](SWITCHOVER.md) | Moving between the testing setup and production, in both directions |
| [GAPS-IN-PLAIN-TERMS.md](GAPS-IN-PLAIN-TERMS.md) | What was fixed and what is still open |
| [comprehensive-plan.md](comprehensive-plan.md) | The original design. Its audio-recording parts are superseded by the rule below |

## Data rule (team decision)

**Audio is never stored or sent anywhere.** The ESP32 processes sound in its working memory and sends only scores and device metadata. Nothing is written to flash, a file, a database, or the network.

- The original audio-clip upload (ESP32) and clip storage (Pi, port 8765) are removed.
- Never enable the firmware's capture mode or run `tools/capture_serial.py` / `tools/capture_server.py`: they record audio.
- Test audio for the simulated ear is generated or public (never recorded on site). It is kept outside the repo and deleted before production ([SWITCHOVER.md](SWITCHOVER.md)).

What this gives up: alerts can't be checked by listening, and the model can't learn from recordings of your own machines.

## Model limitation

The ESP32's model is a placeholder trained on synthetic sound. Detection is not validated for your machines. Without site audio, the path is to train it on public machine recordings (DCASE/MIMII), and to rely on the Pi's per-machine baseline, which is learned from scores alone.

## Steps

| Step | Where | Done when |
|---|---|---|
| 1 | Pi: install, tests | `38 passed` |
| 2 | Pi: made-up scores | Scores in `hub.db` |
| 3 | Pi: real audio | Abnormal sound opens an alert |
| 4 | Pi: simulated handover | Fake ear stops; fake history quarantined |
| 5 | Pi + PC + ESP32 | Real scores with today's time, no audio |
| 6 | Pi | SWITCHOVER.md done |
| 7 | Site | Pilot reviewed before trusting alerts |

## Go-live criteria

- Hub tests pass on the Pi.
- A simulated fault opens an alert, and a simulated restart loses no scores.
- No audio server is listening, `find ~ -name '*.wav'` prints nothing, and MQTT carries numbers only.
- Every real node reports scores with correct timestamps, without capture mode.
- A monitored pilot has covered all normal operating states. False alarms, missed events and outages are recorded, and thresholds are tuned with `tools/replay.py` on that history.
- The model's training data is documented, and the placeholder is not described as validated.
