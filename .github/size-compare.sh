#!/bin/sh
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
# Temporary (size measurement for a pull request, not for merging): every board of one toolchain built three ways,
# the base commit (HEAD^1 of the pull request's merge commit), this branch, and this branch with CONFIG_ONE_KEY=n.
# Prints the image bytes and the RAM (data + bss) of each.
set -eu
TC=$1
J=${JOBS:-4}
[ -f up/Makefile ] || { echo "no base tree in up/"; exit 1; }
rm -rf up/third_party && ln -s ../third_party up/third_party
echo "SIZE| board | build | image bytes | text | data | bss | RAM (data+bss) | warnings |"
for f in boards/*/board.mk; do
	b=${f#boards/}; b=${b%/board.mk}
	p=$(sed -n 's/^PLATFORM *:= *//p' "$f")
	grep -q "^id = \"$TC\"" "platform/$p/platform.toml" || continue
	cc=$(sed -n 's/^cc = "\(.*\)"/\1/p' "platform/$p/platform.toml")
	size=${cc%gcc}size
	command -v "$size" > /dev/null || size=$(ls /home/runner/opt/*/bin/"$size" 2> /dev/null | head -1)
	for k in up on off; do
		case $k in
		up) dir=up/build/sz/$b; (cd up && make -s -j"$J" BOARD="$b" BUILD=build/sz/$b) > "sz-$k-$b.log" 2>&1 || { echo "SIZE| $b | $k | FAILED"; tail -5 "sz-$k-$b.log"; continue; } ;;
		on) dir=build/sz/on-$b; make -s -j"$J" BOARD="$b" BUILD="$dir" > "sz-$k-$b.log" 2>&1 || { echo "SIZE| $b | $k | FAILED"; tail -5 "sz-$k-$b.log"; continue; } ;;
		off) dir=build/sz/off-$b; make -s -j"$J" BOARD="$b" CONFIG_ONE_KEY=n BUILD="$dir" > "sz-$k-$b.log" 2>&1 || { echo "SIZE| $b | $k | FAILED"; tail -5 "sz-$k-$b.log"; continue; } ;;
		esac
		elf=$(ls "$dir"/*.elf | head -1)
		bin=$(ls "$dir"/rfoundry_"$b".bin | head -1)
		w=$(grep -c 'warning:' "sz-$k-$b.log" || true)
		$size -B "$elf" | awk -v b="$b" -v k="$k" -v n="$(wc -c < "$bin")" -v w="$w" 'NR==2{print "SIZE| " b " | " k " | " n " | " $1 " | " $2 " | " $3 " | " $2+$3 " | " w " |"}'
	done
done
