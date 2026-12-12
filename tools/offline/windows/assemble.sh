#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
#
# Fork only (offline-windows.yml, on a windows runner with Git Bash and MSYS2 in C:\msys64): puts the offline app
# together in OUT/RadioFoundry:
#
#   RadioFoundry.exe        the launcher (launcher.c), runs app\boot.pyw
#   app\boot.pyw            starts the server of the installed core and opens the app window
#   core\<id>\              src\, site\, app\ (the server), core.json        (package-core.sh)
#   toolchains\csky-elf-<v>\, toolchains\arm-none-eabi-<v>\                   (build-csky-win.sh, arm-win.sh)
#   runtime\python\         a whole CPython (the runner's, from actions/setup-python), with python3.exe for the Makefile
#   runtime\git\            MinGit: the Makefile's version string reads the commit
#   runtime\msys64\         the MSYS2 packages make and the Makefile's shell commands need, nothing else
#   tools\Zadig.exe         the WinUSB driver tool the flasher sends Arm radios to (DFU over WebUSB)
#   data\state.json         the installed core and the update channel
#
#   tools/offline/windows/assemble.sh CHANNEL CORE.zip CSKY.zip ARM.zip RadioFoundry.exe OUT
set -euo pipefail
CH=$1 CORE=$(realpath "$2") CSKY=$(realpath "$3") ARM=$(realpath "$4") EXE=$(realpath "$5") OUT=$(realpath -m "$6")
HERE=$(cd "$(dirname "$0")" && pwd)
MINGIT_URL=https://github.com/git-for-windows/git/releases/download/v2.47.1.windows.1/MinGit-2.47.1-64-bit.zip
MINGIT_SHA=50b04b55425b5c465d076cdb184f63a0cd0f86f6ec8bb4d5860114a713d2c29a
ZADIG_URL=https://github.com/pbatard/libwdi/releases/download/v1.5.1/zadig-2.9.exe
ZADIG_SHA=4ecaa95df3da3621486a043aef8b3050b8bafe7c901402871e816229ef82039b
MSYS=${MSYS_ROOT:-/c/msys64}
# the windows runner image no longer ships unzip: use it when there, Python's zipfile otherwise
unz() {	# unz ZIP DIR
	if command -v unzip >/dev/null; then unzip -q "$1" -d "$2"
	else python -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$(cygpath -w "$1")" "$(cygpath -w "$2")"; fi
}
B=$OUT/RadioFoundry
rm -rf "$B" && mkdir -p "$B"/{app,core,toolchains,runtime,tools,data}

echo "== core"
ID=$(python -c 'import json, sys, zipfile; print(json.loads(zipfile.ZipFile(sys.argv[1]).read("core.json"))["id"])' "$(cygpath -w "$CORE")")
unz "$CORE" "$B/core/$ID"

echo "== compilers"
unz "$CSKY" "$B/toolchains"
unz "$ARM" "$B/toolchains"
ls "$B/toolchains"

echo "== Python (${pythonLocation:?actions/setup-python first})"
PYDIR=$(cygpath -u "$pythonLocation")
cp -r "$PYDIR" "$B/runtime/python"
P=$B/runtime/python
rm -rf "$P"/Lib/test "$P"/Lib/idlelib "$P"/Lib/tkinter "$P"/Lib/turtledemo "$P"/tcl "$P"/Doc "$P"/Tools "$P"/include \
	"$P"/Lib/site-packages/pip* "$P"/Scripts
find "$P" -name __pycache__ -type d -prune -exec rm -rf {} +
cp "$P/python.exe" "$P/python3.exe"
mkdir -p "$P/Lib/site-packages"
cp "$HERE/sitecustomize.py" "$P/Lib/site-packages/sitecustomize.py"

echo "== MinGit"
curl -fsSL --retry 3 -o mingit.zip "$MINGIT_URL"
echo "$MINGIT_SHA  mingit.zip" | sha256sum -c -
unz mingit.zip "$B/runtime/git" && rm mingit.zip

echo "== MSYS2 (make and the Makefile's shell tools)"
M() { "$MSYS/usr/bin/bash.exe" -lc "$*"; }
M "pacman -S --noconfirm --needed make diffutils pacman-contrib" > /dev/null
WANT="msys2-runtime bash coreutils sed grep gawk make diffutils findutils which gzip tar"
# pactree also prints what a package provides (sh) and version bounds (gmp>=5.0): only installed package names stay
PKGS=$(for p in $WANT; do M "pactree -lu $p"; done | tr -d '\r' | sed 's/[<>=].*//' | sort -u)
echo "packages:" $PKGS
M "for p in $(echo $PKGS); do pacman -Qlq \$p 2>/dev/null; done" | tr -d '\r' | grep -v '/$' \
	| grep -vE '^/usr/share/(man|info|doc|locale|licenses|bash-completion|zsh)/' | while read -r f; do
	mkdir -p "$B/runtime/msys64$(dirname "$f")"
	cp -p "$MSYS$f" "$B/runtime/msys64$f" 2>/dev/null || true
done
mkdir -p "$B/runtime/msys64/tmp" "$B/runtime/msys64/etc"
cp -p "$MSYS/etc/fstab" "$B/runtime/msys64/etc/" 2>/dev/null || true
# MSYS2 packages don't declare msys2-runtime, and on the runner Git's own msys-2.0.dll on PATH hid its absence
for d in msys-2.0.dll; do
	[ -f "$B/runtime/msys64/usr/bin/$d" ] || { echo "missing runtime/msys64/usr/bin/$d" >&2; exit 1; }
done
du -sh "$B/runtime/msys64"

echo "== Zadig"
curl -fsSL --retry 3 -o "$B/tools/Zadig.exe" "$ZADIG_URL"
echo "$ZADIG_SHA  $B/tools/Zadig.exe" | sha256sum -c -

echo "== launcher"
cp "$EXE" "$B/RadioFoundry.exe"
cp "$HERE/boot.pyw" "$B/app/boot.pyw"
cp "$HERE/LEGGIMI.txt" "$B/LEGGIMI.txt"
python - "$B/data/state.json" "$ID" "$CH" <<'PY'
import json, sys
json.dump({"core": sys.argv[2], "channel": sys.argv[3]}, open(sys.argv[1], "w"), indent=1)
PY
du -sh "$B" "$B"/*
