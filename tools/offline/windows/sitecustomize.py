# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
#
# RadioFoundry offline for Windows (tools/offline): the bundle's Python, as the Makefile's scripts expect it under MSYS2's
# make and sh. Only when rfoundry_offline.py runs a build (RFOUNDRY_POSIX_PY=1), never otherwise:
#
#   - os.path.join and normpath give "/" paths: the scripts print paths for make, whose sh takes "\" as an escape
#     (build/dm32/gen/webctl\keys.json would reach the next script as build/dm32/gen/webctlkeys.json). Windows takes "/".
#   - text written to files, stdout and stderr ends lines with "\n", as on Linux: a generated file the build compares, or
#     a file git tracks (a regenerated registry), stays byte for byte the same.
import os

if os.name == "nt" and os.environ.get("RFOUNDRY_POSIX_PY") == "1":
	import builtins
	import ntpath
	import sys

	def _forward(f):
		def g(*a, **k):
			r = f(*a, **k)
			return r.replace("\\", "/") if isinstance(r, str) else r
		g.__wrapped__ = f
		return g

	ntpath.join = _forward(ntpath.join)
	ntpath.normpath = _forward(ntpath.normpath)

	_open = builtins.open

	def open(file, mode="r", buffering=-1, encoding=None, errors=None, newline=None, closefd=True, opener=None):	# noqa: A001
		if newline is None and "b" not in mode and any(c in mode for c in "wax+"):
			newline = "\n"
		return _open(file, mode, buffering, encoding, errors, newline, closefd, opener)

	builtins.open = open
	for _s in (sys.stdout, sys.stderr):
		try:
			_s.reconfigure(newline="\n")
		except (AttributeError, ValueError):
			pass
