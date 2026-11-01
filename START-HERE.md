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

**No recordings of our machines on the Pi.** The ESP32 hears sound, keeps it only in its working memory, and sends the Pi scores only.

- Removed: the ESP32's audio-clip upload and the Pi's clip server (`evidence.py`, port 8765).
- Allowed: temporary test sound files on the Pi (public lab recordings or computer-generated sound), used by the simulated ESP32 in place of a microphone. They're kept outside the repo and deleted before production ([SWITCHOVER.md](SWITCHOVER.md)).
- Don't use capture mode (it records our machines) until the team decides where training recordings are stored ([GAPS-IN-PLAIN-TERMS.md](GAPS-IN-PLAIN-TERMS.md), F12).

What this gives up: an alert comes without a clip to listen to.

## Model limitation

The ESP32's model is a placeholder trained on synthetic sound, so detection isn't validated for your machines. The real model needs the plan's 14-day recording of normal operation (comprehensive-plan.md §3–4), once the ESP32s are installed and the team has decided where those recordings are stored (not the Pi).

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
