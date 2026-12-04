#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
#
# Fork only (offline-windows.yml): the csky-elf toolchain of the hrc7000 platform as Windows programs (a "Canadian
# cross": built on Linux, runs on Windows, compiles for C-SKY), with the configuration tools/build-csky-toolchain.sh
# gives the Linux one, so a build on Windows makes the same image.
#
#   tools/offline/windows/build-csky-win.sh LINUX_TOOLCHAIN OUT.zip
#
# LINUX_TOOLCHAIN: the Linux csky-elf toolchain of the same version (the platform's image has it in /opt/csky-elf). Its
# target libraries (newlib, libgcc) are C-SKY code, the same whatever runs the compiler, so they are copied from it; only
# binutils and the compiler itself are built here, for x86_64-w64-mingw32, linked statically (no DLL to carry).
# Needs: build-essential, mingw-w64 (gcc and g++), texinfo, bison, flex, zip, curl.
set -euo pipefail
LTC=$(cd "$1" && pwd)
OUT=$(realpath -m "$2")
mkdir -p "$(dirname "$OUT")"
mkdir -p "$(dirname "$OUT")"
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
REF="$ROOT/tools/build-csky-toolchain.sh"
GV=$("$ROOT/tools/platform_toolchain.sh" hrc7000 version)
# versions and checksums from the Linux toolchain's script, so the two can't drift apart
BV=$(sed -n 's/^BV=\([^;]*\);.*/\1/p' "$REF")
GSUM=$(sed -n "s/^$GV) GSUM=\([0-9a-f]*\).*/\1/p" "$REF")
BSUM=$(sed -n 's/^\([0-9a-f]\{64\}\)  binutils-\$BV\.tar\.xz$/\1/p' "$REF")
[ -n "$BV" ] && [ -n "$GSUM" ] && [ -n "$BSUM" ] || { echo "build-csky-win: can't read the versions from $REF" >&2; exit 1; }
HOST=x86_64-w64-mingw32
J=$(nproc)
W=${WORK:-$PWD/csky-win-work}
NAME=csky-elf-$GV
PREFIX=$W/$NAME
"$LTC/bin/csky-elf-gcc" --version | head -1 | grep -q " $GV" || { echo "build-csky-win: $LTC is not gcc $GV" >&2; exit 1; }
export PATH="$LTC/bin:$PATH"	# the build->target compiler a Canadian cross wants
mkdir -p "$W/src" && cd "$W/src"
[ -f binutils-$BV.tar.xz ] || curl -fsSL --retry 3 -O https://ftp.gnu.org/gnu/binutils/binutils-$BV.tar.xz
[ -f gcc-$GV.tar.xz ] || curl -fsSL --retry 3 -O https://ftp.gnu.org/gnu/gcc/gcc-$GV/gcc-$GV.tar.xz
sha256sum -c - <<SUMS
$BSUM  binutils-$BV.tar.xz
$GSUM  gcc-$GV.tar.xz
SUMS
[ -d binutils-$BV ] || tar xf binutils-$BV.tar.xz
[ -d gcc-$GV ] || { tar xf gcc-$GV.tar.xz; (cd gcc-$GV && ./contrib/download_prerequisites); }
STATIC="-static -static-libgcc -static-libstdc++"

echo "== binutils $BV for $HOST"
rm -rf "$W/b-binutils" && mkdir -p "$W/b-binutils" && cd "$W/b-binutils"
"$W/src/binutils-$BV/configure" --build=x86_64-linux-gnu --host=$HOST --target=csky-elf --prefix="$PREFIX" --disable-nls \
	--disable-werror --disable-gdb --disable-gdbserver --disable-sim --disable-gprofng LDFLAGS="$STATIC" > configure.log
make -j"$J" > make.log 2>&1 || { tail -60 make.log; exit 1; }
make install-strip > /dev/null

echo "== gcc $GV for $HOST"
# configured as the Linux compiler was (its gcc -v "Configured with"), whatever made it: the multilib layout and the
# defaults must match the target libraries copied from it below (the platform's image has a ck803 multilib)
CONF=$("$LTC/bin/csky-elf-gcc" -v 2>&1 | sed -n 's/^Configured with: //p')
[ -n "$CONF" ] || { echo "build-csky-win: no 'Configured with' from $LTC" >&2; exit 1; }
eval "set -- $CONF"
shift	# its configure script
ARGS=()
for a in "$@"; do
	case $a in
	--prefix=*|--build=*|--host=*|--with-sysroot=*|--with-build-sysroot=*|--with-native-system-header-dir=*|--with-gmp*|--with-mpfr*|--with-mpc*|--with-isl*|--with-system-zlib|--with-zstd*) ;;
	*) ARGS+=("$a") ;;
	esac
done
echo "configure: ${ARGS[*]}"
"$LTC/bin/csky-elf-gcc" -print-multi-lib > "$W/multilib-linux.txt"
rm -rf "$W/b-gcc" && mkdir -p "$W/b-gcc" && cd "$W/b-gcc"
"$W/src/gcc-$GV/configure" --build=x86_64-linux-gnu --host=$HOST --prefix="$PREFIX" "${ARGS[@]}" LDFLAGS="$STATIC" > configure.log
make -j"$J" all-gcc > make.log 2>&1 || { tail -80 make.log; exit 1; }
make install-strip-gcc > /dev/null

echo "== target libraries from $LTC"
# newlib and binutils' linker scripts (csky-elf/lib, csky-elf/include), libgcc and GCC's own headers
# (lib/gcc/csky-elf/<v>): what the Linux toolchain has and this one doesn't yet
mkdir -p "$PREFIX/csky-elf" "$PREFIX/lib/gcc/csky-elf/$GV"
cp -rn "$LTC/csky-elf/lib" "$LTC/csky-elf/include" "$PREFIX/csky-elf/"
cp -rn "$LTC/lib/gcc/csky-elf/$GV/." "$PREFIX/lib/gcc/csky-elf/$GV/"
rm -rf "$PREFIX/share" "$PREFIX/lib/gcc/csky-elf/$GV/plugin" "$PREFIX/include"
find "$PREFIX" -name '*.la' -delete
# each program a Windows .exe, none needing a DLL beyond Windows' own
for f in "$PREFIX/bin/csky-elf-gcc.exe" "$PREFIX/libexec/gcc/csky-elf/$GV/cc1.exe" "$PREFIX/bin/csky-elf-as.exe" "$PREFIX/bin/csky-elf-ld.exe"; do
	[ -f "$f" ] || { echo "build-csky-win: $f missing" >&2; exit 1; }
	if $HOST-objdump -p "$f" | grep 'DLL Name' | grep -viE 'kernel32|msvcrt|user32|advapi32|shell32|ws2_32|api-ms-win|ucrtbase|bcrypt|psapi' ; then
		echo "build-csky-win: $f needs a DLL above" >&2; exit 1
	fi
done
# the bundle job checks the Windows driver lists the same multilibs (it can run it, this job can't)
cp "$W/multilib-linux.txt" "$PREFIX/multilib-linux.txt"
du -sh "$PREFIX"
cd "$W" && rm -f "$OUT" && zip -qr -9 "$OUT" "$NAME"
ls -l "$OUT"
