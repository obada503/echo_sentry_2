# Testing & Rollout: Quick Summary

**Rule:** the ESP32 sends scores only. No audio is ever saved or sent to the Pi.

| Read | For |
|---|---|
| [PI-README.md](PI-README.md) | **Start here.** All commands, from cloning on the Pi to a real ESP32 |
| [SWITCHOVER.md](SWITCHOVER.md) | Testing ↔ production |
| [GAPS-IN-PLAIN-TERMS.md](GAPS-IN-PLAIN-TERMS.md) | What's fixed, what's open |
| [LOCAL-TESTING-AND-ROLLOUT-PLAN.md](LOCAL-TESTING-AND-ROLLOUT-PLAN.md) | Data rule, change record, go-live criteria |

| Step | Where | Done when |
|---|---|---|
| 1 | Pi: install, tests | `38 passed` |
| 2 | Pi: made-up scores | Scores in `hub.db` |
| 3 | Pi: real audio | Abnormal sound opens an alert |
| 4 | Pi: simulated handover | Fake ear stops; fake history quarantined |
| 5 | Pi + PC + ESP32 | Real scores, today's time, no audio |
| 6 | Pi | SWITCHOVER.md done |
| 7 | Site | Pilot reviewed before trusting alerts |
