#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
#
# Fork only (offline-windows.yml): Arm's own Windows build of the stm32f4 platform's pinned arm-none-eabi toolchain,
# trimmed like tools/install-arm-toolchain.sh trims the Linux one (the Cortex-M4 hard-float multilib, C only, no gdb, no
# manuals), as a zip with one folder, arm-none-eabi-<version>.
#
#   tools/offline/windows/arm-win.sh OUT.zip
#
# Checked against the SHA-256 Arm publishes beside the archive (.sha256asc).
set -euo pipefail
OUT=$(realpath -m "$1")
mkdir -p "$(dirname "$OUT")"
mkdir -p "$(dirname "$OUT")"
ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
VER=$("$ROOT/tools/platform_toolchain.sh" stm32f4 version)
ARCH=arm-gnu-toolchain-$VER-mingw-w64-i686-arm-none-eabi
URL=https://developer.arm.com/-/media/Files/downloads/gnu/$VER/binrel/$ARCH.zip
W=${WORK:-$PWD/arm-win-work}
NAME=arm-none-eabi-$VER
rm -rf "$W" && mkdir -p "$W" && cd "$W"
curl -fsSL --retry 5 --retry-delay 20 -o "$ARCH.zip" "$URL"
curl -fsSL --retry 5 --retry-delay 20 -o "$ARCH.zip.sha256asc" "$URL.sha256asc"
want=$(awk '{print $1; exit}' "$ARCH.zip.sha256asc")
echo "$want  $ARCH.zip" | sha256sum -c -
if command -v unzip >/dev/null; then unzip -q "$ARCH.zip"; else python -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall()' "$ARCH.zip"; fi
rm "$ARCH.zip"
src=$(find . -maxdepth 3 -type f -path "*/bin/arm-none-eabi-gcc.exe" -printf '%h\n' | head -1)
[ -n "$src" ] || { echo "arm-win: no bin/arm-none-eabi-gcc.exe in $ARCH.zip" >&2; exit 1; }
mv "$(dirname "$src")" "$NAME"
T=$NAME
rm -rf "$T/share" "$T"/bin/*gdb* "$T"/libexec/gcc/arm-none-eabi/*/cc1plus.exe "$T"/libexec/gcc/arm-none-eabi/*/f951.exe \
	"$T"/arm-none-eabi/lib/arm "$T"/lib/gcc/arm-none-eabi/*/arm "$T"/bin/arm-none-eabi-g++.exe "$T"/bin/arm-none-eabi-c++.exe \
	"$T"/bin/arm-none-eabi-gfortran.exe "$T"/arm-none-eabi/include/c++ "$T"/lib/python* "$T"/include
for d in "$T"/arm-none-eabi/lib/thumb/* "$T"/lib/gcc/arm-none-eabi/*/thumb/*; do
	[ "$(basename "$d")" = "v7e-m+fp" ] || rm -rf "$d"
done
[ -d "$T/arm-none-eabi/lib/thumb/v7e-m+fp/hard" ] || { echo "arm-win: the thumb/v7e-m+fp/hard multilib is missing" >&2; exit 1; }
du -sh "$T"
rm -f "$OUT" && zip -qr -9 "$OUT" "$T"
ls -l "$OUT"
