# Echo Sentry on the Raspberry Pi: Commands

The master guide: commands only, in order, from clone to a real ESP32. Moving to production: [SWITCHOVER.md](SWITCHOVER.md). Background and go-live criteria: [LOCAL-TESTING-AND-ROLLOUT-PLAN.md](LOCAL-TESTING-AND-ROLLOUT-PLAN.md). Open issues: [GAPS-IN-PLAIN-TERMS.md](GAPS-IN-PLAIN-TERMS.md).

Needs **64-bit** Raspberry Pi OS **Trixie** (Python 3.13). Check with `uname -m` (expect `aarch64`) and `python3 --version`.

Two simulated ears stand in for the ESP32:

| Ear | Scores come from | Use for |
|---|---|---|
| `tools/fake_node.py` | made-up numbers | quick plumbing check |
| `tools/audio_ear.py` | real WAV audio, run through the ESP32's own frontend code and model | the real test |

Both hand over automatically: when a real ESP32 reports as `es-01`, the simulated `es-01` stops and the hub discards its simulated history ([how it works](#automatic-switchover-to-real-esp32-ears)).

---

## 0. On the Windows PC: publish the code

The changes are committed locally but not on GitHub yet; a clone would miss them.

```powershell
cd D:\MyStuff\innovation\echo-sentry
git status
git push -u origin mylocalbranch:pi-testing
```

`git status` should report a clean tree. The push creates a new `pi-testing` branch, so no existing branch is overwritten.

## 1. Install

```bash
sudo apt update
sudo apt install -y git mosquitto mosquitto-clients python3-venv chrony clang
sudo systemctl enable --now mosquitto
git clone -b pi-testing https://github.com/aabuyazid/echo-sentry.git ~/echo-sentry
cd ~/echo-sentry
python3 -m venv hub/.venv
hub/.venv/bin/python -m pip install --upgrade pip
hub/.venv/bin/python -m pip install -e hub pytest pytest-asyncio pyyaml numpy ai-edge-litert
hub/.venv/bin/python -m pytest hub
```

Expect `38 passed`.

## 2. Build the audio ear (once)

```bash
cd ~/echo-sentry
PYTHON=hub/.venv/bin/python bash tools/setup_audio_ear.sh
```

Expect `config hash: adaf75` and `wrote .../libechosentry_frontend.so`.

## 3. Get test audio

Synthetic machine sounds (instant, ~20 MB):

```bash
cd ~/echo-sentry
hub/.venv/bin/python tools/make_test_wavs.py
```

Real machine recordings, DCASE 2024 fan (~300 MB download, ~400 MB on disk):

```bash
hub/.venv/bin/python tools/fetch_dcase.py --machine fan
```

Result:

```
~/echo-sentry-testdata/synthetic/{normal,anomaly,off}/
~/echo-sentry-testdata/dcase2024/fan/{normal,anomaly}/
```

Other machines: `--machine bearing|gearbox|slider|valve|ToyCar|ToyTrain`.

Check the audio pipeline without MQTT (Ctrl+C to stop):

```bash
hub/.venv/bin/python tools/audio_ear.py --normal ~/echo-sentry-testdata/synthetic/normal \
  --anomaly ~/echo-sentry-testdata/synthetic/anomaly --anomaly-node es-01 \
  --anomaly-after-s 5 --nodes 2 --interval 1 --dry-run
```

`es-01` lines should switch from `normal` to `ANOMALY` after 5 s, with a clearly higher `err_mean` than `es-02`.

## 4. Test A: plumbing with made-up scores

Terminal 1 (hub):

```bash
cd ~/echo-sentry
rm -rf ~/es-test-a && mkdir -p ~/es-test-a
export ECHO_SENTRY_DB_PATH=~/es-test-a/hub.db ECHO_SENTRY_MQTT__HOST=127.0.0.1 ECHO_SENTRY_DEV_SINK=true
hub/.venv/bin/python -m echo_sentry_hub
```

Terminal 2 (fake ears; stop with Ctrl+C after ~60 s):

```bash
cd ~/echo-sentry
hub/.venv/bin/python tools/fake_node.py --host 127.0.0.1
```

Terminal 2, check:

```bash
hub/.venv/bin/python -c "import sqlite3,os; c=sqlite3.connect(os.path.expanduser('~/es-test-a/hub.db')); print(c.execute('select node,count(*) from score group by node').fetchall())"
```

Expect rows for `es-01` to `es-05`. In terminal 1, ~30 s after stopping: `hub.node_offline` per node. Stop the hub with Ctrl+C.

## 5. Test B: real audio, alert opens

Runs at 1 score/s instead of every 10 s, so the baseline (100 scores) forms in ~2 minutes instead of ~17.

Terminal 1:

```bash
cd ~/echo-sentry
rm -rf ~/es-test-b && mkdir -p ~/es-test-b
export ECHO_SENTRY_DB_PATH=~/es-test-b/hub.db ECHO_SENTRY_MQTT__HOST=127.0.0.1 ECHO_SENTRY_DEV_SINK=true
export ECHO_SENTRY_DETECTOR__SCORE_INTERVAL_S=1 ECHO_SENTRY_NODE_IDS='["es-01","es-02","es-03"]'
hub/.venv/bin/python -m echo_sentry_hub
```

Terminal 2 (DCASE fan; use `synthetic` folders instead if you skipped the download):

```bash
cd ~/echo-sentry
hub/.venv/bin/python tools/audio_ear.py --host 127.0.0.1 --nodes 3 --interval 1 --detect-s 0 \
  --normal ~/echo-sentry-testdata/dcase2024/fan/normal \
  --anomaly ~/echo-sentry-testdata/dcase2024/fan/anomaly \
  --anomaly-node es-01 --anomaly-after-s 200
```

Expect in terminal 1, ~2–3 min after the 200 s mark: a `sink.console` line with `"kind": "opened"`, `"node": "es-01"`, `"condition": "anomaly"`. A `degradation_trend` digest for `es-01` usually appears first; that is expected. Ctrl+C both about 6 minutes after starting the ear.

Tested on Windows with the synthetic set: the alarm opened 2¼ min after the abnormal sound started; `es-02` and `es-03` stayed `NORMAL`.

Check:

```bash
hub/.venv/bin/python -c "import sqlite3,os; c=sqlite3.connect(os.path.expanduser('~/es-test-b/hub.db')); print(c.execute('select node,baseline_median,state from detector_state').fetchall()); print(c.execute('select node,condition,peak_z from alert').fetchall())"
```

Expect a baseline for all three nodes and an `anomaly` alert for `es-01` only.

The embedded model is a placeholder trained on synthetic sound. Whether it separates a given machine's faults is exactly what this test shows; if the DCASE fan doesn't alert, try `--machine` with another type, and compare with the synthetic set.

## 6. Test C: automatic handover to a real ear (simulated)

Terminal 1:

```bash
cd ~/echo-sentry
rm -rf ~/es-test-c && mkdir -p ~/es-test-c
export ECHO_SENTRY_DB_PATH=~/es-test-c/hub.db ECHO_SENTRY_MQTT__HOST=127.0.0.1 ECHO_SENTRY_DEV_SINK=true
hub/.venv/bin/python -m echo_sentry_hub
```

Terminal 2:

```bash
cd ~/echo-sentry
hub/.venv/bin/python tools/audio_ear.py --host 127.0.0.1 --nodes 2 --interval 2 \
  --normal ~/echo-sentry-testdata/synthetic/normal
```

Terminal 3, after ~30 s: impersonate a real ESP32 `es-01` (firmware-style message, `fw` without `-sim`):

```bash
mosquitto_pub -h 127.0.0.1 -t echo-sentry/v1/es-01/score -m "{\"v\":1,\"node\":\"es-01\",\"t\":$(date +%s),\"seq\":1000000000,\"err_mean\":0.5,\"err_p95\":0.6,\"err_max\":0.7,\"rms_dbfs\":-30,\"model\":\"unassigned\",\"cfg\":\"adaf75\",\"fw\":\"0.1.0\"}"
```

Expect: terminal 2 prints `real ear detected for es-01 ... stops now`; terminal 1 logs `hub.real_node_detected` with `simulated_scores_retired`. Stop everything, then:

```bash
~/echo-sentry/hub/.venv/bin/python -c "import sqlite3,os; c=sqlite3.connect(os.path.expanduser('~/es-test-c/hub.db')); print(c.execute('select node,fw,quarantine_reason,count(*) from score group by 1,2,3').fetchall())"
mosquitto_pub -h 127.0.0.1 -t echo-sentry/v1/es-01/status -r -n
```

Expect `es-01` simulated rows marked `simulated`, one real row, and `es-02` unaffected. About 30 s after the impersonated score, the hub also logs `hub.node_offline` for `es-01`, because no real ESP32 follows up. That is correct.

## 7. Privacy checks

While the hub runs:

```bash
ss -ltnp | grep 8765
mosquitto_sub -h 127.0.0.1 -t 'echo-sentry/v1/#' -v
```

Expect no output from `ss`, and only small JSON number messages from `mosquitto_sub` (Ctrl+C to stop).

## 8. Optional: run as services

```bash
cd ~/echo-sentry
sudo mkdir -p /etc/echo-sentry
mkdir -p ~/echo-sentry-data
sudo tee /etc/echo-sentry/hub.env >/dev/null <<EOF
ECHO_SENTRY_DB_PATH=$HOME/echo-sentry-data/hub.db
ECHO_SENTRY_MQTT__HOST=127.0.0.1
ECHO_SENTRY_DEV_SINK=true
EOF
sudo tee /etc/echo-sentry/ear.env >/dev/null <<EOF
EAR_ARGS=--normal $HOME/echo-sentry-testdata/synthetic/normal
EOF
for s in hub ear; do
  sed "s|__USER__|$USER|; s|__REPO__|$HOME/echo-sentry|g" hub/deploy/echo-sentry-$s.service \
    | sudo tee /etc/systemd/system/echo-sentry-$s.service >/dev/null
done
sudo systemctl daemon-reload
sudo systemctl enable --now echo-sentry-hub echo-sentry-ear
journalctl -u echo-sentry-hub -f
```

---

## 9. When the real ESP32 arrives

### Files to change

None for the switchover itself. The hub tells real from simulated by the score's `fw` field. Real firmware sends `0.1.0`; simulated ears send `...-sim`.

| What | Where | Change | When |
|---|---|---|---|
| Node list | `ECHO_SENTRY_NODE_IDS` (env or `/etc/echo-sentry/hub.env`) | the real node IDs, e.g. `'["es-01"]'` (keep the single quotes) | before the pilot |
| Machine-off floor | `ECHO_SENTRY_DETECTOR__MACHINE_OFF_RMS_DBFS` | `rms_dbfs` just below the quietest running level seen in the pilot | after a few days of pilot data |
| Config guard | `ECHO_SENTRY_EXPECTED_CONFIG_HASH=adaf75` | add; also quarantines `fake_node.py` scores | before the pilot |
| Database | `ECHO_SENTRY_DB_PATH` | a fresh pilot database | before the pilot |
| Node identity, Wi-Fi, Pi address | flashed by `firmware/flash.sh` | no file edit | at flashing |
| Model | `firmware/main/models/model.tflite`, `normalization.bin` | a model trained on real normal sound | later (placeholder until then) |
| Model ID | `firmware/main/telemetry.c`, `MODEL_ID_PLACEHOLDER` | the new model's ID | with the new model |

### Pi setup (once): Wi-Fi hotspot, broker, clock

The hotspot takes over `wlan0`; connect the Pi to the internet by Ethernet first.

```bash
sudo nmcli device wifi hotspot ifname wlan0 ssid EchoSentryNet band bg password '<wifi-password>'
sudo nmcli connection modify Hotspot connection.autoconnect yes
sudo tee /etc/mosquitto/conf.d/echo-sentry.conf >/dev/null <<'EOF'
listener 1883 0.0.0.0
allow_anonymous true
EOF
sudo systemctl restart mosquitto
sudo tee /etc/chrony/conf.d/echo-sentry.conf >/dev/null <<'EOF'
allow 10.42.0.0/24
local stratum 10
EOF
sudo systemctl restart chrony
```

If `ufw` is enabled:

```bash
sudo ufw allow from 10.42.0.0/24 to any port 1883 proto tcp
sudo ufw allow from 10.42.0.0/24 to any port 123 proto udp
```

### Flash the ESP32 (on the PC, ESP-IDF v5.5 bash shell)

```bash
cd echo-sentry
python tools/gen_config.py
cd firmware
idf.py set-target esp32s3
idf.py build
read -rs WIFI_PASS
./flash.sh es-01 EchoSentryNet "$WIFI_PASS" 10.42.0.1
idf.py monitor
```

Expect `Wi-Fi connected`, `SNTP synced`, `MQTT connected`. Delete `firmware/build/nvs_provision.csv` afterwards (it holds the Wi-Fi password).

- Wire the INMP441 by the pin table in [README.md](README.md). The board's LED pin defaults to GPIO48 (DevKitC-1 v1.0).
- The ESP32-S3 joins 2.4 GHz WPA2 Wi-Fi only. To use an existing network instead of the hotspot, give the Pi a fixed IP, pass that IP to `flash.sh`, and use that subnet in place of `10.42.0.0/24` above.
- `flash.sh` resets the node's boot counter. After re-flashing a node that already reported, use a fresh hub database or a new node ID, or the hub discards its scores as duplicates.
- Never enable capture mode (it records audio).

### Watch the handover (Pi)

With the hub and an ear running (step 5, 6 or 8):

```bash
mosquitto_sub -h 127.0.0.1 -t 'echo-sentry/v1/es-01/score' -v
```

Expect messages with `"fw":"0.1.0"` and `t` equal to the current time (`date +%s`). The ear prints `real ear detected for es-01`, and the hub logs `hub.real_node_detected`. The real node can alert ~17 min after its first score (100 scores at 10 s).

### Go to production

Follow [SWITCHOVER.md](SWITCHOVER.md).

---

## Automatic switchover to real ESP32 ears

- **Ear side** (`tools/sim_ear.py`): each simulated ear listens to all score messages. It first waits `--detect-s` (12 s) before starting, so it never joins a real ear that is already running. When a score with a non-`-sim` `fw` appears for one of its node IDs, that node's simulated ear stops for good. It does not resume if the real ear later dies, so a dead ESP32 shows up as `hub.node_offline` and is never masked by fake data. `--no-yield` turns this off.
- **Hub side** (`Hub._handle_score`): the first real score for a node quarantines that node's simulated scores (`quarantine_reason = 'simulated'`) and clears its detector state and alerts. The real ear then builds its own baseline instead of being judged against the fake one. Simulated scores that still arrive for that node are quarantined as `simulated_after_real`. The hub remembers real nodes in the database, across restarts.
