#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
"""Fork only: asks a running rfoundry_offline.py for real builds, the way the flasher does, and checks what comes back.

  tools/offline/smoke_test.py --url http://localhost:8417 --core <core dir> dm32 md380

For each board it asks for the switches of the image the site has (firmware/<board>/), so the build is one the CI already
made: it must finish, its manifest must describe the image, and it says whether the image is byte for byte the CI's.
Start the server with RFOUNDRY_OFFLINE_NO_PREBUILT=1, or it answers with the site's own image without compiling.
"""
import argparse
import glob
import hashlib
import json
import os
import re
import sys
import time
import urllib.request


def call(url, body=None):
	req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
				     headers={"Content-Type": "application/json"} if body is not None else {})
	with urllib.request.urlopen(req, timeout=60) as r:
		data = r.read()
	return data


def main():
	ap = argparse.ArgumentParser()
	ap.add_argument("--url", required=True)
	ap.add_argument("--core", required=True, help="the core folder (src/, site/)")
	ap.add_argument("--timeout", type=int, default=3600)
	ap.add_argument("boards", nargs="+")
	a = ap.parse_args()
	with open(os.path.join(a.core, "src", "config", "features.mk"), encoding="utf-8") as f:
		m = re.search(r"^FEATURES\s*:=\s*((?:.*\\\n)*.*)$", f.read(), re.M)
	names = set(m.group(1).replace("\\\n", " ").split())
	bad = 0
	for board in a.boards:
		mans = sorted(glob.glob(os.path.join(a.core, "site", "firmware", board, "rfoundry-*.json")),
			      key=lambda p: bool(json.load(open(p, encoding="utf-8")).get("build_options")))
		if not mans:
			print("%s: no image of the site to compare with" % board)
			bad += 1
			continue
		ref = json.load(open(mans[0], encoding="utf-8"))
		feats = sorted(set(ref["features"].split(",")) & names)
		t0 = time.time()
		b = json.loads(call(a.url + "/v1/builds", {"board": board, "features": feats, "options": ref.get("build_options") or {}}))
		while b.get("status") in ("queued", "running") and time.time() - t0 < a.timeout:
			time.sleep(10)
			b = json.loads(call("%s/v1/builds/%s" % (a.url, b["id"])))
		dt = time.time() - t0
		if b.get("status") != "done":
			print("%s: FAILED after %d s: %s" % (board, dt, b.get("error") or b))
			try:
				text = call("%s/v1/builds/%s/log" % (a.url, b["id"])).decode("utf-8", "replace")
				lines = text.splitlines()
				# the first problems, then how it ended (compiler command lines are long: the tail alone hides the cause)
				hits = [i for i, ln in enumerate(lines) if re.search(r"Traceback|[Ee]rror|No such file|not found|\*\*\*", ln)]
				for i in hits[:12]:
					print("  log %d: %s" % (i + 1, lines[i][:400]))
				print("  ...", "\n  ".join(ln[:300] for ln in lines[-15:]))
			except OSError:
				pass
			bad += 1
			continue
		man = json.loads(call("%s/v1/%s" % (a.url, b["manifest"])))
		img = call("%s/v1/%s" % (a.url, b["image"]))
		ok = hashlib.sha256(img).hexdigest() == man["image"]["sha256"] and man["board"] == board
		same = hashlib.sha256(img).hexdigest() == ref["image"]["sha256"]
		if b"-dirty" in img:
			print("%s: the image says -dirty: git saw the source tree as changed" % board)
			ok = False
		print("%s: built in %d s, %d bytes, manifest %s, %s the CI's image" % (board, dt, len(img), "ok" if ok else "WRONG",
										 "same as" if same else "differs from"))
		bad += not ok
	return 1 if bad else 0


if __name__ == "__main__":
	sys.exit(main())
