#!/usr/bin/env python3
"""A software ESP32 ear: scores real audio (WAV files) with the node's own pipeline and
publishes the scores over MQTT, exactly as firmware/main/app_main.c's score loop does.

Same pipeline as the device, step for step:
  - log-mel frames from frontend_core.cc — the SAME source firmware compiles, built
    natively by tools/setup_audio_ear.sh (via tools/build_native_frontend.sh);
  - the embedded int8 model and normalization (firmware/main/models/), normalized,
    quantized, and scored as reconstruction MSE like firmware/main/inference.cc;
  - err_mean / err_p95 / err_max / rms_dbfs aggregated per ~2 s clip, one score per
    --interval seconds, seq = boot_count * 1e9 + n, cfg = the real config hash.

Only scores leave this process; audio is read from the given files and never written
or sent anywhere. A node whose real ESP32 starts reporting is handed over automatically
(see tools/sim_ear.py).

Usage:
    python tools/audio_ear.py --normal DIR [--anomaly DIR --anomaly-node es-01 ...]
    python tools/audio_ear.py --normal DIR --dry-run     # print scores, no MQTT
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import importlib.util
import math
import os
import random
import sys
import time
import wave
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import sim_ear

REPO_ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = REPO_ROOT / "firmware" / "main" / "models"
FRONTEND_CONFIG = REPO_ROOT / "training" / "src" / "echo_sentry_train" / "frontend_config.py"
FIRMWARE_VERSION = "0.1.0" + sim_ear.SIMULATED_FW_SUFFIX
_LIB_NAMES = {"darwin": "libechosentry_frontend.dylib", "win32": "libechosentry_frontend.dll"}


def _load_frontend_config():  # noqa: ANN202 - generated module
    if not FRONTEND_CONFIG.exists():
        sys.exit(f"{FRONTEND_CONFIG} missing — run tools/setup_audio_ear.sh first")
    spec = importlib.util.spec_from_file_location("frontend_config", FRONTEND_CONFIG)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fc = _load_frontend_config()
WINDOW_SAMPLES = fc.WINDOW_SIZE_MS * fc.SAMPLE_RATE_HZ // 1000
WINDOW_STRIDE = fc.WINDOW_STRIDE_MS * fc.SAMPLE_RATE_HZ // 1000
CLIP_SPAN = (fc.CLIP_FRAMES - 1) * WINDOW_STRIDE + WINDOW_SAMPLES  # app_main.c's CLIP_SPAN_SAMPLES


class Frontend:
    """ctypes wrapper over the natively built frontend_core.cc (frontend_core.h's C API).

    One instance per ear for its whole run — like the firmware, whose frontend state
    spans the node's uptime, not one clip.
    """

    def __init__(self) -> None:
        lib_path = os.environ.get("ECHO_SENTRY_FRONTEND_LIB") or str(
            FRONTEND_CONFIG.parent / _LIB_NAMES.get(sys.platform, "libechosentry_frontend.so")
        )
        if not Path(lib_path).exists():
            sys.exit(f"{lib_path} missing — run tools/setup_audio_ear.sh first")
        lib = ctypes.CDLL(lib_path)
        lib.echo_sentry_frontend_create.restype = ctypes.c_void_p
        lib.echo_sentry_frontend_destroy.argtypes = [ctypes.c_void_p]
        lib.echo_sentry_frontend_process_frame.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_int16), ctypes.POINTER(ctypes.c_int16),
        ]
        self.window = lib.echo_sentry_frontend_window_sample_count()
        if (self.window, lib.echo_sentry_frontend_mel_channels()) != (WINDOW_SAMPLES,
                                                                       fc.MEL_CHANNELS):
            sys.exit("frontend library and frontend_config.py disagree on the frame shape — "
                     "re-run tools/setup_audio_ear.sh")
        self._lib = lib
        self._handle = lib.echo_sentry_frontend_create()

    def clip_frames(self, clip: np.ndarray) -> np.ndarray:
        frames = np.zeros((fc.CLIP_FRAMES, fc.MEL_CHANNELS), dtype=np.int16)
        for f in range(fc.CLIP_FRAMES):
            window = np.ascontiguousarray(clip[f * WINDOW_STRIDE : f * WINDOW_STRIDE + self.window])
            self._lib.echo_sentry_frontend_process_frame(
                self._handle,
                window.ctypes.data_as(ctypes.POINTER(ctypes.c_int16)),
                frames[f].ctypes.data_as(ctypes.POINTER(ctypes.c_int16)),
            )
        return frames


class Scorer:
    """firmware/main/inference.cc's ScoreVector() + inference_score_clip(), in numpy."""

    def __init__(self, model_dir: Path) -> None:
        from ai_edge_litert.interpreter import Interpreter

        tflite = model_dir / "model.tflite"
        self.model_id = "audio-ear-" + hashlib.sha256(tflite.read_bytes()).hexdigest()[:6]
        self.interpreter = Interpreter(model_path=str(tflite))
        self.interpreter.allocate_tensors()
        self.inp = self.interpreter.get_input_details()[0]
        self.out = self.interpreter.get_output_details()[0]
        norm = np.fromfile(model_dir / "normalization.bin", dtype="<f4")
        if norm.size != 2 * fc.VECTOR_DIM:
            sys.exit(f"normalization.bin has {norm.size} floats, expected {2 * fc.VECTOR_DIM}")
        self.mean, self.std = norm[: fc.VECTOR_DIM], norm[fc.VECTOR_DIM :]

    def _score_vector(self, vector: np.ndarray) -> float:
        in_scale, in_zero = self.inp["quantization"]
        out_scale, out_zero = self.out["quantization"]
        normalized = (vector.astype(np.float32) - self.mean) / self.std
        q = np.clip(np.round(normalized / in_scale) + in_zero, -128, 127).astype(np.int8)
        self.interpreter.set_tensor(self.inp["index"], q.reshape(self.inp["shape"]))
        self.interpreter.invoke()
        out = self.interpreter.get_tensor(self.out["index"]).reshape(-1).astype(np.float32)
        reconstructed = (out - out_zero) * out_scale
        return float(np.mean((normalized - reconstructed) ** 2))

    def score_clip(self, frames: np.ndarray) -> tuple[float, float, float]:
        fpv = fc.FRAMES_PER_VECTOR
        scores = sorted(
            self._score_vector(frames[s : s + fpv].reshape(-1))
            for s in range(0, len(frames) - fpv + 1, fc.VECTOR_STRIDE)
        )
        p95 = scores[int(0.95 * (len(scores) - 1))]
        return sum(scores) / len(scores), p95, scores[-1]


def read_wav(path: Path) -> np.ndarray:
    """Mono int16 at the frontend's sample rate (first channel; linear resample if needed)."""
    with wave.open(str(path), "rb") as w:
        width, channels, rate = w.getsampwidth(), w.getnchannels(), w.getframerate()
        raw = w.readframes(w.getnframes())
    if width == 2:
        pcm = np.frombuffer(raw, dtype="<i2")
    elif width == 4:
        pcm = (np.frombuffer(raw, dtype="<i4") >> 16).astype(np.int16)  # like audio_capture.c
    else:
        raise ValueError(f"{path}: {8 * width}-bit WAV not supported (use 16- or 32-bit PCM)")
    pcm = pcm[::channels]
    if rate != fc.SAMPLE_RATE_HZ:
        n = int(len(pcm) * fc.SAMPLE_RATE_HZ / rate)
        pcm = np.interp(np.linspace(0, len(pcm) - 1, n), np.arange(len(pcm)), pcm)
        pcm = pcm.astype(np.int16)
    return pcm


def wav_files(directory: Path) -> list[Path]:
    files = sorted(p for p in directory.rglob("*") if p.suffix.lower() == ".wav")
    if not files:
        sys.exit(f"no .wav files under {directory}")
    return files


def audio_stream(files: list[Path], seed: int) -> Iterator[np.ndarray]:
    """Endless shuffled playlist, yielded as consecutive clip-length chunks."""
    rng = random.Random(seed)
    buf = np.zeros(0, dtype=np.int16)
    while True:
        order = files[:]
        rng.shuffle(order)
        for path in order:
            buf = np.concatenate([buf, read_wav(path)])
            while len(buf) >= CLIP_SPAN:
                yield buf[:CLIP_SPAN]
                buf = buf[CLIP_SPAN:]


def rms_dbfs(clip: np.ndarray) -> float:
    # app_main.c sums over the frames' windows (overlapping); over a whole clip this is
    # the same to within a fraction of a dB.
    rms = math.sqrt(float(np.mean(clip.astype(np.float64) ** 2)))
    return 20.0 * math.log10(rms / 32768.0) if rms > 1.0 else -120.0


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sim_ear.add_common_args(p)
    p.add_argument("--normal", type=Path, required=True,
                   help="folder of normal-operation WAVs (searched recursively)")
    p.add_argument("--anomaly", type=Path, default=None,
                   help="folder of abnormal WAVs, played to --anomaly-node(s) after "
                        "--anomaly-after-s")
    p.add_argument("--anomaly-node", action="append", default=[],
                   help="node id that hears the --anomaly folder (repeatable)")
    p.add_argument("--anomaly-after-s", type=float, default=60.0)
    p.add_argument("--anomaly-duration-s", type=float, default=0.0,
                   help="0 = abnormal sound continues indefinitely once started")
    p.add_argument("--model-dir", type=Path, default=MODEL_DIR)
    p.add_argument("--dry-run", action="store_true",
                   help="print each score instead of publishing it (no broker needed)")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    if args.anomaly_node and args.anomaly is None:
        sys.exit("--anomaly-node needs --anomaly DIR")
    nodes = [f"es-0{i}" for i in range(1, args.nodes + 1)]

    scorer = Scorer(args.model_dir)
    normal_files = wav_files(args.normal)
    anomaly_files = wav_files(args.anomaly) if args.anomaly else []
    ears = {
        n: {
            "frontend": Frontend(),
            "normal": audio_stream(normal_files, seed=i),
            "anomaly": audio_stream(anomaly_files, seed=i) if n in args.anomaly_node else None,
            "seq": args.boot_count * sim_ear.SEQ_PER_BOOT,
        }
        for i, n in enumerate(nodes)
    }

    client = None
    watch = None
    if not args.dry_run:
        client = sim_ear.connect(args.host, args.port)
        watch = sim_ear.RealEarWatch(client, nodes, enabled=args.yield_to_real)
        sim_ear.wait_for_real_ears(watch, args.detect_s)
        sim_ear.publish_status(client, watch.simulated_nodes(), "online")

    print(f"audio_ear: {len(nodes)} node(s), {len(normal_files)} normal / "
          f"{len(anomaly_files)} anomaly WAVs, model {scorer.model_id}, cfg {fc.CONFIG_HASH}, "
          f"every {args.interval}s (ctrl-C to stop)", flush=True)
    start = time.monotonic()
    try:
        while True:
            elapsed = time.monotonic() - start
            active = watch.simulated_nodes() if watch else nodes
            for node in active:
                ear = ears[node]
                abnormal = (
                    ear["anomaly"] is not None and elapsed >= args.anomaly_after_s
                    and (args.anomaly_duration_s == 0.0
                         or elapsed < args.anomaly_after_s + args.anomaly_duration_s)
                )
                clip = next(ear["anomaly"] if abnormal else ear["normal"])
                err_mean, err_p95, err_max = scorer.score_clip(ear["frontend"].clip_frames(clip))
                payload = {
                    "v": 1, "node": node, "t": int(time.time()), "seq": ear["seq"],
                    "err_mean": round(err_mean, 6), "err_p95": round(err_p95, 6),
                    "err_max": round(err_max, 6), "rms_dbfs": round(rms_dbfs(clip), 2),
                    "bands": [0] * 16, "drops": 0,
                    "model": scorer.model_id, "cfg": fc.CONFIG_HASH, "fw": FIRMWARE_VERSION,
                }
                ear["seq"] += 1
                if client is None:
                    print(f"{node} {'ANOMALY' if abnormal else 'normal '} "
                          f"err_mean={payload['err_mean']:.4f} p95={payload['err_p95']:.4f} "
                          f"max={payload['err_max']:.4f} rms_dbfs={payload['rms_dbfs']}",
                          flush=True)
                else:
                    sim_ear.publish_score(client, node, payload)
            time.sleep(max(0.0, args.interval - (time.monotonic() - start - elapsed)))
    except KeyboardInterrupt:
        print("\naudio_ear: stopping")
        if client is not None:
            sim_ear.publish_status(client, watch.simulated_nodes(), "offline")
    finally:
        if client is not None:
            client.loop_stop()
            client.disconnect()


if __name__ == "__main__":
    main()
