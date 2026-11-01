#!/usr/bin/env bash
# One-time setup for tools/audio_ear.py on a machine without ESP-IDF (e.g. the Pi):
#   1. fetches the esp-tflite-micro sources the firmware's frontend is built against
#      (the version the firmware's component manager resolves; see main/idf_component.yml),
#   2. generates firmware/main/gen/*.h and training/.../frontend_config.py from
#      config/frontend.yaml (tools/gen_config.py — needs PyYAML and a C++ compiler),
#   3. builds frontend_core.cc natively (tools/build_native_frontend.sh).
#
# Usage: [PYTHON=hub/.venv/bin/python] [CXX=g++] bash tools/setup_audio_ear.sh

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TFLM_VERSION="${TFLM_VERSION:-v1.4.1}"
export TFLM="${TFLM:-$REPO_ROOT/tools/.esp-tflite-micro}"
export CXX="${CXX:-clang++}"
PYTHON="${PYTHON:-python3}"

if [[ ! -d "$TFLM/signal/src" ]]; then
  git clone --depth 1 --branch "$TFLM_VERSION" \
    https://github.com/espressif/esp-tflite-micro.git "$TFLM"
fi

"$PYTHON" "$REPO_ROOT/tools/gen_config.py"
bash "$REPO_ROOT/tools/build_native_frontend.sh"
