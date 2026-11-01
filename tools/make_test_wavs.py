#!/usr/bin/env python3
"""Synthesizes machine-like test audio for tools/audio_ear.py — no download needed.

Writes 16 kHz / 16-bit mono WAVs:
  <out>/normal/   motor hum (mains harmonics) + fan blade-pass tone + airflow noise,
                  each file with slightly different speed and level
  <out>/anomaly/  the same machine with one fault added:
                    bearing  — repetitive impacts ringing at ~3 kHz
                    whine    — a new high-pitched tonal component
                    imbalance— strong once-per-revolution amplitude wobble
                    rattle   — random loose-part clicks
  <out>/off/      near-silence (machine switched off)

These are generated sounds, not recordings of anything. For real machine recordings,
use tools/fetch_dcase.py.

Usage: python tools/make_test_wavs.py [--out ~/echo-sentry-testdata/synthetic]
"""

from __future__ import annotations

import argparse
import wave
from pathlib import Path

import numpy as np

RATE = 16000


def _machine(rng: np.random.Generator, seconds: float) -> tuple[np.ndarray, np.ndarray, float]:
    t = np.arange(int(seconds * RATE)) / RATE
    mains = 50.0 * rng.uniform(0.995, 1.005)
    rpm_hz = 24.0 * rng.uniform(0.97, 1.03)  # shaft rotation
    hum = sum(a * np.sin(2 * np.pi * mains * k * t + rng.uniform(0, 6.28))
              for k, a in ((1, 0.30), (2, 0.15), (3, 0.08), (4, 0.04)))
    blade = 0.10 * np.sin(2 * np.pi * rpm_hz * 7 * t)  # 7-blade fan
    noise = rng.normal(0, 1, t.size)
    airflow = np.convolve(noise, np.ones(8) / 8, mode="same") * 0.25  # low-passed hiss
    return t, hum + blade + airflow, rpm_hz


def _fault(kind: str, rng: np.random.Generator, t: np.ndarray, rpm_hz: float) -> np.ndarray:
    if kind == "bearing":
        impulses = np.zeros(t.size)
        period = int(RATE / (rpm_hz * 3.6))  # outer-race defect frequency
        impulses[::period] = 1.0
        ring = np.exp(-np.arange(200) / 30) * np.sin(2 * np.pi * 3000 * np.arange(200) / RATE)
        return 0.6 * np.convolve(impulses, ring, mode="same")
    if kind == "whine":
        return 0.12 * np.sin(2 * np.pi * rng.uniform(2200, 2800) * t)
    if kind == "imbalance":
        return 0.5 * np.sin(2 * np.pi * rpm_hz * t)
    if kind == "rattle":
        clicks = (rng.random(t.size) < 8 / RATE) * rng.normal(0, 1.5, t.size)
        return np.convolve(clicks, np.exp(-np.arange(80) / 10), mode="same")
    raise ValueError(kind)


def _write(path: Path, signal: np.ndarray, level: float) -> None:
    signal = signal / (np.max(np.abs(signal)) + 1e-9) * level
    pcm = np.clip(signal * 32767, -32768, 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path,
                   default=Path.home() / "echo-sentry-testdata" / "synthetic")
    p.add_argument("--normal-files", type=int, default=30)
    p.add_argument("--anomaly-files", type=int, default=6, help="per fault kind")
    p.add_argument("--seconds", type=float, default=10.0)
    p.add_argument("--seed", type=int, default=7)
    args = p.parse_args()
    rng = np.random.default_rng(args.seed)

    for i in range(args.normal_files):
        _, sig, _ = _machine(rng, args.seconds)
        _write(args.out / "normal" / f"normal_{i:03d}.wav", sig, rng.uniform(0.25, 0.35))
    for kind in ("bearing", "whine", "imbalance", "rattle"):
        for i in range(args.anomaly_files):
            t, sig, rpm_hz = _machine(rng, args.seconds)
            _write(args.out / "anomaly" / f"anomaly_{kind}_{i:03d}.wav",
                   sig + _fault(kind, rng, t, rpm_hz), rng.uniform(0.25, 0.35))
    for i in range(3):
        _write(args.out / "off" / f"off_{i:03d}.wav",
               rng.normal(0, 1, int(args.seconds * RATE)), 0.001)
    print(f"wrote {args.normal_files} normal, {4 * args.anomaly_files} anomaly, 3 off WAVs "
          f"under {args.out}")


if __name__ == "__main__":
    main()
