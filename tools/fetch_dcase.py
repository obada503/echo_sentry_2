#!/usr/bin/env python3
"""Downloads real machine recordings for tools/audio_ear.py: one machine type from the
DCASE 2024 Challenge Task 2 development dataset (Zenodo record 10902294, CC BY 4.0;
16 kHz mono WAVs of fans, pumps, bearings, ... in normal and anomalous condition).

Each machine is one ~300 MB zip. WAVs are sorted by their file name into
<out>/<machine>/normal/ and <out>/<machine>/anomaly/; the zip is deleted afterwards.

These are public recordings of lab machines, not of your site. They still are audio
files: keep them outside the repo (the default location is), and delete the folder
before the Pi goes into production (LOCAL-TESTING-AND-ROLLOUT-PLAN.md, data rule).

Usage: python tools/fetch_dcase.py [--machine fan] [--out ~/echo-sentry-testdata/dcase2024]
"""

from __future__ import annotations

import argparse
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

RECORD_URL = "https://zenodo.org/records/10902294/files/dev_{machine}.zip?download=1"
MACHINES = ("fan", "bearing", "gearbox", "slider", "valve", "ToyCar", "ToyTrain")


def download(url: str, dest: Path) -> None:
    with urllib.request.urlopen(url) as resp, dest.open("wb") as f:  # noqa: S310 - fixed https URL
        total = int(resp.headers.get("Content-Length", 0))
        done = 0
        while chunk := resp.read(1 << 20):
            f.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r  {done >> 20} / {total >> 20} MB", end="", flush=True)
    print()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--machine", choices=MACHINES, default="fan")
    p.add_argument("--out", type=Path,
                   default=Path.home() / "echo-sentry-testdata" / "dcase2024")
    args = p.parse_args()

    target = args.out / args.machine
    target.mkdir(parents=True, exist_ok=True)
    zip_path = args.out / f"dev_{args.machine}.zip"
    if not zip_path.exists():
        print(f"downloading DCASE 2024 dev_{args.machine}.zip (~300 MB)...")
        download(RECORD_URL.format(machine=args.machine), zip_path.with_suffix(".part"))
        zip_path.with_suffix(".part").rename(zip_path)

    counts = {"normal": 0, "anomaly": 0}
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.infolist():
            name = Path(member.filename).name  # flatten: never trust archive paths
            if not name.lower().endswith(".wav"):
                continue
            label = "anomaly" if "anomaly" in name else "normal" if "normal" in name else None
            if label is None:
                continue
            (target / label).mkdir(exist_ok=True)
            with zf.open(member) as src, (target / label / name).open("wb") as dst:
                shutil.copyfileobj(src, dst)
            counts[label] += 1
    zip_path.unlink()

    if not counts["normal"]:
        sys.exit(f"no labelled WAVs found in dev_{args.machine}.zip")
    print(f"{counts['normal']} normal, {counts['anomaly']} anomaly WAVs in {target}")


if __name__ == "__main__":
    main()
