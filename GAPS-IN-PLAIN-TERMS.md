# Echo Sentry: Gaps, in Plain Terms

What was missing, what is fixed, and what is still open, checked against `comprehensive-plan.md`, the LED indicator's OpenSpec tasks, and the code.

**The goal:** the ESP32 listens, turns sound into a number (an **anomaly score**) every 10 seconds, and sends only that number to the Raspberry Pi. The Pi stores the numbers and raises alerts. **Audio is never saved or sent anywhere.**

Legend: ✅ fixed · 🟡 fixed in code, needs hardware to confirm · ⬜ setup step, done on the Pi by following PI-README · ❌ open

## A. Audio leaving the ESP32 (the "no audio" rule)

| # | Problem | Status |
|---|---|---|
| A1 | On a high score, the ESP32 recorded a 30-second clip and uploaded it to the Pi | 🟡 Upload removed; the firmware has not been compiled since |
| A2 | The Pi ran a web server (port 8765) that saved those clips | ✅ Not started; a test checks it |
| A3 | A WAV file (`five_seconds.wav`) was in the repo | ✅ Deleted, and `*.wav` is now ignored |

## B. Losing or misreading data

| # | Problem | Status |
|---|---|---|
| B1 | After any reboot, the ESP32 restarted its score counter at 0 and the Pi silently threw its scores away as repeats | 🟡 The counter now includes a boot number kept in the ESP32's settings memory |
| B2 | The Pi rejected the ESP32's short "online/offline" message | ✅ |
| B3 | The Pi never noticed a node that stopped reporting | ✅ `hub.node_offline` after 30 s of silence |
| B4 | A new node couldn't alert until the Pi's next **hourly** baseline run | ✅ Retried every minute until the node has a baseline |
| B5 | Silence from a switched-off machine would be scored as an anomaly; the setting for it existed but did nothing | ✅ Scores below `MACHINE_OFF_RMS_DBFS` are kept but not scored. Needs a real value from pilot data |

## C. Testing without the ESP32

| # | Problem | Status |
|---|---|---|
| C1 | None of the fixes were committed, so cloning on the Pi would get the old code | ✅ Committed (push still to do: PI-README §0) |
| C2 | The only fake ear sent made-up numbers; no way to test with real sound | ✅ `audio_ear.py` runs real WAV audio through the ESP32's own sound-processing code and model |
| C3 | No test audio | ✅ `make_test_wavs.py` (synthetic) and `fetch_dcase.py` (public machine recordings) |
| C4 | No automatic switch from fake ears to a real ESP32 | ✅ Fake ear steps aside per node; the Pi discards that node's fake history |

## D. Pi setup (no code)

| # | What | Status |
|---|---|---|
| D1 | Broker must accept the ESP32 (2-line settings file) | ⬜ PI-README §9 |
| D2 | The Pi must serve the time; without it, scores are dated 1970 and **no alert ever fires, with no error** | ⬜ PI-README §9 |
| D3 | The ESP32 expects the Pi at `10.42.0.1` (Pi hotspot) | ⬜ PI-README §9 |
| D4 | Only listed node names get a baseline | ⬜ SWITCHOVER.md step 4 |
| D5 | Python 3.13 (Raspberry Pi OS Trixie, 64-bit) | ⬜ PI-README §1 |

## E. Build problems

| # | Problem | Status |
|---|---|---|
| E1 | The settings generator (`gen_config.py`) crashed on Windows, so the firmware couldn't be built there | ✅ |
| E2 | The sound-processing library only built on macOS | ✅ Builds on Linux (Pi) and Windows |
| E3 | `app_main.c` used `malloc` without its header after the upload code was removed | ✅ |
| E4 | The firmware hasn't been compiled since these changes | ❌ Needs ESP-IDF on the PC (PI-README §9) |

## F. Still open

### LED indicator (from the hardware check of 16 Oct, commit 7842da8)

| # | Problem | Why it matters | What to do |
|---|---|---|---|
| F1 | The microphone produces a loud blip when it powers on (at 0.06 s), so the LED **flashes white on every boot** | Looks like a clipping fault when there isn't one | Ignore clipping for the first fraction of a second after the first samples. Small change in `debug_led.c`, then re-check on the board |
| F2 | The sound-level-to-colour thresholds are fixed in code, not adjustable settings | A room whose normal level is near −30 dBFS **flickers between yellow and red**; calibration (task 6.2) can only change brightness | Make the thresholds Kconfig settings, like the floor and ceiling already are |
| F3 | LED tasks 3.3, 4.2, 4.4, 6.2–6.5 not yet verified (level accuracy, drop blink, fault priority, room calibration, LED noise, 1-hour drop test, fault injection) | The indicator is a debugging aid; these only affect trust in it | Verify on the board per `openspec/changes/add-debug-led-vu-meter/tasks.md` |

### From the comprehensive plan

| # | Gap | Why it matters |
|---|---|---|
| F4 | **Model is a placeholder** trained on fake sound; the model name reported is `unassigned` | Detection isn't proven for your machines. Train on public data (DCASE/MIMII) or approve a data policy |
| F5 | ✅ **Decided by the team: audio is not stored.** This drops the plan's milestones M1 (stream WAV to a PC) and M4 (14-day recording campaign), and the "evidence flywheel" (clip per alert, labelled later) | Accepted trade-off: alerts can't be checked by listening, and the model is trained on public data (F4) rather than on your machines |
| F6 | **Golden-vector test** (plan §8, milestone M2): proving the ESP32 and the PC compute the same features | The audio ear compiles the same source code, which lowers the risk. A check on the device itself still hasn't been done |
| F7 | Teams alert cards have no **Confirm / False alarm** buttons (no endpoint for them) | Operator feedback must go through `tools/label.py` instead |
| F8 | The ESP32 doesn't send **health** messages (memory, Wi-Fi strength, uptime) | Less visibility into a struggling node; the hub accepts them if they're ever added |
| F9 | The `bands` field (coarse spectrum) is always zeros | Diagnostic only; nothing uses it |
| F10 | The weekly digest for slow-degradation alerts isn't scheduled | Those alerts are only logged to the console |
| F11 | The broker accepts any device on the node Wi-Fi (no password) | Acceptable only while the node network is isolated (the Pi hotspot) |
| F12 | **What do we train the model on, now that audio isn't stored?** Needs a team decision | See below |

### F12: training data without stored audio

**What the plan and code assume.** The model learns only what *normal* sounds like (no fault examples are needed to train). The plan trains one model per machine on its own 14-day recording (§3.2, §4.3). The code follows the plan. `training/.../train.py` reads only a manifest (a CSV list of WAV files) built by `clean.py`, and `clean.py` only accepts site recordings from `tools/capture_server.py` (WAV plus a sidecar file per minute). Public datasets (MIMII/DCASE) appear only in `evaluate.py`, to check that the software reproduces published accuracy (plan §4.5, Tier A), not as training data. With no stored audio, that path is closed: **training needs recorded sound, so "train on live sounds" isn't possible as built.**

**Options for the team:**

| Option | Rule change? | Learns our machines? | Code needed |
|---|---|---|---|
| 1. Train on public recordings (MIMII/DCASE: real lab machines, not synthetic) | No | No. The Pi's per-machine baseline still adapts to each machine's scores | Small: a script that writes a manifest for a downloaded dataset (the manifest is just a CSV) |
| 2. One-time recording for training only, kept off the Pi on an encrypted drive, deleted after training | Yes, a written exception | Yes | None: the capture tools exist |
| 3. Store the ESP32's sound features (64-band log-mel), never audio; train on those | Team must agree features aren't "audio" (they can't be played back, but aren't zero-information) | Yes | Moderate: firmware sends features, a hub or PC tool saves them, `dataset.py` reads features instead of WAVs |

Suggested: start with option 1 now (no hardware, no rule change), and decide on option 3 before the pilot. Until then the placeholder model stays (F4).

## Not changing

The detection math, the database design, how alerts work, and the overall structure.
