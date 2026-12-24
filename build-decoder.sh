#!/bin/sh
# Build a private decoder on the receiver using its native system libraries.
set -eu
cd -- "$(dirname -- "$0")"
runtime="$PWD/runtime"
build_dir=$(mktemp -d "${TMPDIR:-/tmp}/hfdl-decoder-build.XXXXXXXX")
printf 'Decoder build files: %s\n' "$build_dir"

git clone --depth 1 --branch v2.2.3 "${1:-https://github.com/szpajder/libacars.git}" "$build_dir/libacars"
git clone --depth 1 --branch v1.7.0 "${2:-https://github.com/szpajder/dumphfdl.git}" "$build_dir/dumphfdl"

cmake -S "$build_dir/libacars" -B "$build_dir/libacars-build" \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$runtime" -DCMAKE_INSTALL_LIBDIR=lib
cmake --build "$build_dir/libacars-build" --parallel "${BUILD_JOBS:-2}"
cmake --install "$build_dir/libacars-build"

PKG_CONFIG_PATH="$runtime/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}" \
cmake -S "$build_dir/dumphfdl" -B "$build_dir/dumphfdl-build" \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$runtime" \
    -DSOAPYSDR=OFF -DETSY_STATSD=OFF -DSQLITE=OFF -DZMQ=OFF -DRDKAFKA=OFF
cmake --build "$build_dir/dumphfdl-build" --parallel "${BUILD_JOBS:-2}"
cmake --install "$build_dir/dumphfdl-build"

install -m 0644 "$build_dir/libacars/LICENSE.md" "$runtime/LICENSE-libacars.md"
install -m 0644 "$build_dir/dumphfdl/LICENSE" "$runtime/LICENSE-dumphfdl"
install -m 0644 "$build_dir/dumphfdl/etc/systable.conf" "$runtime/systable.conf"
LD_LIBRARY_PATH="$runtime/lib" "$runtime/bin/dumphfdl" --version
