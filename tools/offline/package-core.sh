#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
#
# Fork only (offline-windows.yml): the "core" of the offline app for one channel, the part that changes with every
# version: the source tree (a shallow git clone with its submodules, which custom builds compile), the built site with
# the firmware images of every releasable radio, and the local server (tools/offline). One zip that unpacks to:
#
#   src/  site/  app/  core.json        core.json: {"id", "version", "commit", "channel", "repo", "time"}
#
#   tools/offline/package-core.sh fork|upstream OUTDIR       prints the zip's path on its last line
#
# Needs the compilers where the Makefile finds them (~/toolchains/csky-elf, ~/opt/arm-gnu-toolchain-*), git, zip and
# Python 3.11 or later with site/requirements.txt's packages.
set -euo pipefail
CH=$1
OUT=$(realpath -m "$2")
HERE=$(cd "$(dirname "$0")" && pwd)
case $CH in
fork) URL=${RFOUNDRY_FORK_URL:-https://github.com/dinopuma328-del/RadioFoundry} ;;
upstream) URL=https://github.com/RadioFoundry/RadioFoundry ;;
*) echo "usage: $0 fork|upstream OUTDIR" >&2; exit 2 ;;
esac
REF=${RFOUNDRY_CORE_REF:-main}
W=${WORK:-$PWD/core-work-$CH}
rm -rf "$W" && mkdir -p "$W" "$OUT"
git clone -q --depth 1 --branch "$REF" "$URL" "$W/src" >&2
cd "$W/src"
tools/checkout-submodules.sh >&2
COMMIT=$(git rev-parse HEAD)
VERSION=dev-${COMMIT:0:8}
ID=$CH-$VERSION
echo "package-core: $CH $URL $REF $COMMIT" >&2

# the images the site's flasher has for every releasable radio (pages.yml does the same for the C-SKY ones)
for tc in csky arm; do
	tools/release_build.sh --toolchain "$tc" --version "$VERSION" --out "$W/dist" >&2
done
args=(--strict --out "$W/site" --firmware "$W/dist" --repo-url "$URL" --ref "$REF")
# a fork's site/build.py has these; upstream's flasher always asks the build service, which the local server is
if python3 site/build.py --help | grep -q -- --own-images; then args+=(--own-images); fi
python3 site/build.py "${args[@]}" >&2

# the source as a clean checkout: no build output, and git on Windows mustn't call it changed (file modes, line ends)
rm -rf build
git config core.fileMode false
git config core.autocrlf false
# the submodules as plain folders: the build reads their files only (platform/third_party.mk checks pins of a shared
# checkout, not of these), and their histories are most of the size
find third_party -mindepth 2 -maxdepth 2 -name .git -exec rm -rf {} +
rm -rf .git/modules
if [ -n "$(git status --porcelain --ignore-submodules=all)" ]; then
	echo "package-core: the tree isn't clean after the build:" >&2
	git status --short >&2
	exit 1
fi

mkdir -p "$W/app"
cp "$HERE/rfoundry_offline.py" "$HERE/inject.html" "$HERE/app.html" "$HERE/smoke_test.py" "$W/app/"
python3 - "$W/core.json" "$ID" "$VERSION" "$COMMIT" "$CH" "$URL" <<'PY'
import json, sys, time
out, id_, version, commit, ch, repo = sys.argv[1:]
json.dump({"id": id_, "version": version, "commit": commit, "channel": ch, "repo": repo, "time": int(time.time())},
	  open(out, "w"), indent=1)
PY
cd "$W"
Z="$OUT/core-$ID.zip"
rm -f "$Z"
zip -qr -9 -X "$Z" src site app core.json
ls -l "$Z" >&2
echo "$Z"
