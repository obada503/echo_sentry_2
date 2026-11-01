# Switching Between Testing and Production

Run on the Pi. Assumes the services from [PI-README.md](PI-README.md) §8.

## Testing → production

1. Flash each ESP32 and power it on ([PI-README.md](PI-README.md) §9). Its simulated ear stops on its own when the real one reports.
2. Confirm every real node reports:
   ```bash
   mosquitto_sub -h 127.0.0.1 -t 'echo-sentry/v1/+/score' -v
   ```
   Every node should show `"fw":"0.1.0"` (not `-sim`).
3. Stop the simulated ears and delete the test audio:
   ```bash
   sudo systemctl disable --now echo-sentry-ear
   rm -rf ~/echo-sentry-testdata
   ```
4. Point the hub at a fresh database, list the real nodes, and turn on the config guard (replace the node list with yours):
   ```bash
   sudo tee /etc/echo-sentry/hub.env >/dev/null <<EOF
   ECHO_SENTRY_DB_PATH=$HOME/echo-sentry-pilot/hub.db
   ECHO_SENTRY_MQTT__HOST=127.0.0.1
   ECHO_SENTRY_NODE_IDS='["es-01","es-02","es-03","es-04","es-05"]'
   ECHO_SENTRY_EXPECTED_CONFIG_HASH=adaf75
   ECHO_SENTRY_DEV_SINK=true
   EOF
   sudo systemctl restart echo-sentry-hub
   ```
5. Check that no audio is on the Pi and the old audio port is closed. Both commands should print nothing:
   ```bash
   find ~ -name '*.wav'
   ss -ltnp | grep 8765
   ```

Each real node can alert ~17 minutes after its first score.

## Production → testing

1. Get test audio back and turn the simulated ears on:
   ```bash
   cd ~/echo-sentry
   hub/.venv/bin/python tools/make_test_wavs.py
   sudo systemctl enable --now echo-sentry-ear
   ```
2. Use a separate test database so test data never mixes with pilot data:
   ```bash
   sudo sed -i "s|^ECHO_SENTRY_DB_PATH=.*|ECHO_SENTRY_DB_PATH=$HOME/echo-sentry-data/hub.db|" /etc/echo-sentry/hub.env
   sudo systemctl restart echo-sentry-hub
   ```

Simulated ears only fill in for node IDs with no real ESP32 reporting. A node that has ever reported from a real ESP32 in a database stays real there: simulated scores for it are quarantined. For a fully simulated test, unplug the ESP32s and use a database they have never written to.

## Notes

- Nothing in the code changes between the two modes. The difference is which services run, which database is used, and the settings in `/etc/echo-sentry/hub.env`.
- Re-flashing a node with `flash.sh` resets its boot counter. Afterwards, start a fresh database or give the node a new ID; otherwise the hub discards its scores as duplicates.
