#!/usr/bin/env bash
# Builds firmware/main/frontend_core.cc natively for the development machine, linked
# against the same signal/src/*.cc sources firmware compiles for the ESP32-S3 — see
# frontend_core.cc's header comment for why this is the anti-skew strategy rather than
# a from-scratch Python reimplementation. Output is loaded via ctypes by
# training/src/echo_sentry_train/features.py.
#
# Requires the esp-tflite-micro sources — firmware/managed_components/
# espressif__esp-tflite-micro (fetched by `idf.py reconfigure` in firmware/), or any
# checkout of github.com/espressif/esp-tflite-micro passed as $TFLM, which is what
# tools/setup_audio_ear.sh does on a machine without ESP-IDF (e.g. the Pi) — and
# firmware/main/gen/frontend_{config,tables}.h already generated (tools/gen_config.py).
#
# Usage: [TFLM=/path/to/esp-tflite-micro] [CXX=g++] tools/build_native_frontend.sh

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FIRMWARE_MAIN="$REPO_ROOT/firmware/main"
TFLM="${TFLM:-$REPO_ROOT/firmware/managed_components/espressif__esp-tflite-micro}"
SIGNAL_SRC="$TFLM/signal/src"
case "$(uname -s)" in
  Darwin) LIB_NAME=libechosentry_frontend.dylib ;;
  MINGW*|MSYS*|CYGWIN*) LIB_NAME=libechosentry_frontend.dll ;;
  *) LIB_NAME=libechosentry_frontend.so ;;
esac
OUT="$REPO_ROOT/training/src/echo_sentry_train/$LIB_NAME"

if [[ ! -d "$TFLM" ]]; then
  echo "error: $TFLM not found — run 'idf.py reconfigure' in firmware/ first, or set TFLM" >&2
  exit 1
fi
if [[ ! -f "$FIRMWARE_MAIN/gen/frontend_config.h" ]]; then
  echo "error: firmware/main/gen/frontend_config.h missing — run tools/gen_config.py first" >&2
  exit 1
fi

SRCS=(
  "$FIRMWARE_MAIN/frontend_core.cc"
  "$SIGNAL_SRC"/*.cc
  "$SIGNAL_SRC"/kiss_fft_wrappers/*.cc
)

"${CXX:-clang++}" -std=c++17 -O2 -shared -fPIC \
  -I "$FIRMWARE_MAIN" \
  -I "$TFLM" \
  -I "$TFLM/third_party/kissfft" \
  -o "$OUT" \
  "${SRCS[@]}"

echo "wrote $OUT"
