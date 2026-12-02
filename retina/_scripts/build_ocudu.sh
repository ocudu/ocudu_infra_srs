#!/bin/bash

# SPDX-FileCopyrightText: Copyright (C) 2021-2026 Software Radio Systems Limited
# SPDX-License-Identifier: BSD-3-Clause-Open-MPI

set -e

# Profile with the builders to run. Available: builders (default), builders-rt, builders-asan, builders-tsan
PROFILE=${1:-builders}

AMARI_ARGS=()
PROFILE_ARGS=(--profile "${PROFILE}")
# amari-zmq driver is added automatically when AMARISOFT_PATH is set, except for the rt build (no ZMQ)
if [[ -n "$AMARISOFT_PATH" ]]; then
    AMARI_ARGS=(--amari-path "$AMARISOFT_PATH")
    if [[ "$PROFILE" != "builders-rt" ]]; then
        PROFILE_ARGS+=(--profile builders-amari)
    fi
fi

cd $RETINA_PATH/_scripts
python3 generate_env.py --ocudu-path ${OCUDU_PATH} "${AMARI_ARGS[@]}"
docker compose "${PROFILE_ARGS[@]}" up

# Alternatively, you can run the build container with custom flags:
# docker compose run --rm ocudu-builder \
#   builder.sh -b build_retina -m "gnb" -c clang \
#   -DBUILD_TESTING=False -DCMAKE_BUILD_TYPE=Debug -DASSERT_LEVEL=PARANOID \
#   -DENABLE_TSAN=True -DEXIT_TIMEOUT=120 \
#   /builds/ocudu/ocudu
