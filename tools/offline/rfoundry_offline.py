#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
"""Fork only: the whole web site on this computer, with no outside service (docs: tools/offline/README.md).

Serves a built site (site/build.py --own-images --firmware dist) on localhost and answers the calls its pages make to
the project's backend here instead:

  POST /v1/builds, GET /v1/builds/<id>[/manifest|/image]   custom builds, compiled on this computer (make + tools/release.py,
                                                          like .github/fork-build/custom_build.sh); a request that
                                                          matches an image the site already has is answered with it
  /v1/flashes..., /v1/samples, /v1/reports                 usage reports and uploads: nothing leaves the computer
  /data/site.json                                         rewritten: the build API is this server, no error reporting

and adds the offline app's own page, /_offline/ (version, update, channel), with a small button on every page.

Two ways to run it:

  tools/offline/rfoundry_offline.py --src . --site build/site          from a source tree, compilers on PATH or where
                                                                       the Makefile looks (Linux, macOS)
  tools/offline/rfoundry_offline.py --root <bundle>                    the Windows bundle (tools/offline/README.md):
                                                                       core/<version>/{src,site}, toolchains/, data/

Only the standard library: the bundle's Python is the embeddable one.
"""
import argparse
import hashlib
import http.server
import json
import os
import queue
import re
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
WIN = os.name == "nt"
EXE = ".exe" if WIN else ""
# where the update button looks: the fork's pre-releases offline-<channel>, each with a latest.json
RELEASES = os.environ.get("RFOUNDRY_OFFLINE_RELEASES", "https://github.com/dinopuma328-del/RadioFoundry/releases/download")
CHANNELS = ("fork", "upstream")
BOARD_RE = re.compile(r"^[a-z0-9_-]{1,40}$")
FEATURE_RE = re.compile(r"^[A-Z0-9_]{1,40}$")
OPTION_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,30}$")
OPTION_VALUE_RE = re.compile(r"^[a-z0-9_]{1,30}$")
API_LITERAL = b'"https://api.radiofoundry.org/v1/"'
ID_RE = re.compile(r"^[a-f0-9]{16}$")
IDLE_EXIT = 90		# --exit-when-idle: seconds without a page's heartbeat (and no build running) before the server stops


def log(*a):
	print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------------------------------------------------------------------------------------------------------------------
# Layout


class Layout:
	"""Where everything is: a source tree run (--src/--site) or the bundle (--root)."""

	def __init__(self, args):
		self.root = os.path.abspath(args.root) if args.root else None
		if self.root:
			self.state_file = os.path.join(self.root, "data", "state.json")
			self.state = read_json(self.state_file, {})
			core = self.state.get("core") or newest_dir(os.path.join(self.root, "core"))
			if not core:
				raise SystemExit("rfoundry_offline: no core/<version> in %s" % self.root)
			self.core_dir = os.path.join(self.root, "core", core)	# app/ (this server), src/, site/, core.json
			self.src = os.path.join(self.core_dir, "src")
			self.site = os.path.join(self.core_dir, "site")
			self.data = os.path.join(self.root, "data")
			self.info = read_json(os.path.join(self.core_dir, "core.json"), {})
		else:
			self.state_file = None
			self.state = {}
			self.core_dir = None
			self.src = os.path.abspath(args.src)
			self.site = os.path.abspath(args.site or os.path.join(self.src, "build", "site"))
			self.data = os.path.abspath(args.data or os.path.join(self.src, "build", "offline"))
			self.info = {}
		os.makedirs(self.data, exist_ok=True)
		if not os.path.isfile(os.path.join(self.site, "data", "site.json")):
			raise SystemExit("rfoundry_offline: %s is not a built site (no data/site.json): run site/build.py" % self.site)
		if not os.path.isfile(os.path.join(self.src, "Makefile")):
			raise SystemExit("rfoundry_offline: %s is not a source tree (no Makefile)" % self.src)
		self.toolchains = self.find_toolchains()
		self.env = self.build_env()
		# by full path: on Windows a child is looked up on this process's PATH, not the one given to it, and another
		# make there (a native one) can't run the Makefile's long shell lines
		self.make = shutil.which("make", path=self.env["PATH"]) or "make"
		self.git = shutil.which("git", path=self.env["PATH"]) or "git"

	def pinned(self, platform):
		"""platform/<platform>/platform.toml [toolchain] version: the compiler this source wants"""
		try:
			with open(os.path.join(self.src, "platform", platform, "platform.toml"), encoding="utf-8") as f:
				text = f.read()
		except OSError:
			return ""
		m = re.search(r'^\[toolchain\]\s*$(.*?)(?=^\[|\Z)', text, re.M | re.S)
		v = re.search(r'^version\s*=\s*"([^"]+)"', m.group(1), re.M) if m else None
		return v.group(1) if v else ""

	def find_toolchains(self):
		"""{"csky": bin dir, "arm": bin dir} of the compilers in toolchains/ (the bundle's) or RFOUNDRY_TOOLCHAINS: the
		folder named for the version platform.toml pins when there is one (toolchains/csky-elf-14.2.0), else any"""
		want = {"csky": self.pinned("hrc7000"), "arm": self.pinned("stm32f4")}
		found = {}
		dirs = []
		if self.root:
			dirs.append(os.path.join(self.root, "toolchains"))
		if os.environ.get("RFOUNDRY_TOOLCHAINS"):
			dirs.append(os.environ["RFOUNDRY_TOOLCHAINS"])
		for base in dirs:
			if not os.path.isdir(base):
				continue
			names = sorted(os.listdir(base))
			for key, cc in (("csky", "csky-elf-gcc"), ("arm", "arm-none-eabi-gcc")):
				if key in found:
					continue
				ok = [n for n in names if os.path.isfile(os.path.join(base, n, "bin", cc + EXE))]
				best = [n for n in ok if want[key] and n.endswith("-" + want[key])] or ok
				if best:
					found[key] = os.path.join(base, best[-1], "bin")
		return found

	def build_env(self):
		env = dict(os.environ)
		paths = []
		if self.root:
			# the bundle's runtime: Python (python3 for the Makefile), then the POSIX tools and make (MSYS2), git
			rt = os.path.join(self.root, "runtime")
			paths += [p for p in (os.path.join(rt, "python"), os.path.join(rt, "git", "cmd"), os.path.join(rt, "msys64", "usr", "bin"))
				  if os.path.isdir(p)]
			env["MSYS2_PATH_TYPE"] = "inherit"
			env.setdefault("LC_ALL", "C")
			env["HOME"] = os.path.join(self.data, "home")
			os.makedirs(env["HOME"], exist_ok=True)
		for key, b in self.toolchains.items():
			paths.append(b)
			# platform/*/platform.mk: ARM_GCC_DIR ?= and CSKY_GCC_DIR ?= take the environment's
			env["CSKY_GCC_DIR" if key == "csky" else "ARM_GCC_DIR"] = slash(b) + "/"
		env["PATH"] = os.pathsep.join(paths + [env.get("PATH", "")])
		env["PYTHONUTF8"] = "1"
		if WIN:
			env["RFOUNDRY_POSIX_PY"] = "1"	# the bundle's sitecustomize.py: "/" paths and "\n" lines for MSYS2's make
		return env

	def save_state(self):
		if self.state_file:
			write_json(self.state_file, self.state)


def slash(p):
	return p.replace("\\", "/")


def read_json(path, default=None):
	try:
		with open(path, encoding="utf-8") as f:
			return json.load(f)
	except (OSError, ValueError):
		return default


def write_json(path, value):
	os.makedirs(os.path.dirname(path), exist_ok=True)
	tmp = path + ".tmp"
	with open(tmp, "w", encoding="utf-8") as f:
		json.dump(value, f, indent=1, sort_keys=True)
	os.replace(tmp, path)


def newest_dir(base):
	try:
		ds = [d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))]
	except OSError:
		return None
	return max(ds, key=lambda d: os.path.getmtime(os.path.join(base, d))) if ds else None


def sha256_file(path):
	h = hashlib.sha256()
	with open(path, "rb") as f:
		for chunk in iter(lambda: f.read(1 << 20), b""):
			h.update(chunk)
	return h.hexdigest()


# ---------------------------------------------------------------------------------------------------------------------
# Builds


class Builds:
	"""One build at a time, in the order asked; every finished build is kept by its key (board, switches, options and
	source), so asking again is instant."""

	def __init__(self, lay, jobs):
		self.lay = lay
		self.jobs = jobs
		self.dir = os.path.join(lay.data, "builds")
		os.makedirs(self.dir, exist_ok=True)
		self.q = queue.Queue()
		self.lock = threading.Lock()
		self.state = {}		# id -> {"status", "error", "log"}
		self.order = []		# ids queued or running, in order
		self.running = None
		self._names = None
		self._version = None
		self._commit = None
		threading.Thread(target=self.worker, daemon=True).start()

	# what the source is
	def git(self, *a):
		try:
			return subprocess.run([self.lay.git, "-C", self.lay.src, *a], capture_output=True, text=True, env=self.lay.env,
					      check=True).stdout.strip()
		except (OSError, subprocess.CalledProcessError):
			return ""

	def commit(self):
		if self._commit is None:
			self._commit = self.lay.info.get("commit") or self.git("rev-parse", "HEAD") or "unknown"
		return self._commit

	def version(self):
		"""The version a custom build is packaged as: the core's (a release tag or dev-<commit>), else dev-<commit>"""
		if self._version is None:
			self._version = self.lay.info.get("version") or "dev-" + self.commit()[:8]
		return self._version

	def names(self):
		"""Every switch of config/features.mk (custom_build.sh sets each one, y or n)"""
		if self._names is None:
			with open(os.path.join(self.lay.src, "config", "features.mk"), encoding="utf-8") as f:
				text = f.read()
			m = re.search(r"^FEATURES\s*:=\s*((?:.*\\\n)*.*)$", text, re.M)
			self._names = m.group(1).replace("\\\n", " ").split() if m else []
		return self._names

	def key(self, board, features, options):
		text = json.dumps([board, sorted(features), sorted(options.items()), self.commit(), sorted(self.lay.toolchains)])
		return hashlib.sha256(text.encode()).hexdigest()[:16]

	def files(self, bid):
		d = os.path.join(self.dir, bid)
		try:
			names = os.listdir(d)
		except OSError:
			return None, None
		js = [n for n in names if n.startswith("rfoundry-") and n.endswith(".json")]
		bins = [n for n in names if n.startswith("rfoundry-") and n.endswith(".bin")]
		if len(js) != 1 or len(bins) != 1:
			return None, None
		return os.path.join(d, js[0]), os.path.join(d, bins[0])

	def check(self, body):
		if not isinstance(body, dict):
			raise ValueError("bad request")
		board = body.get("board")
		feats = body.get("features")
		opts = body.get("options") or {}
		if not isinstance(board, str) or not BOARD_RE.match(board) or not os.path.isfile(os.path.join(self.lay.src, "boards", board, "board.mk")):
			raise ValueError("unknown board %r" % board)
		if not isinstance(feats, list) or len(feats) > 300 or not all(isinstance(f, str) and FEATURE_RE.match(f) for f in feats):
			raise ValueError("bad features")
		names = set(self.names())
		unknown = [f for f in feats if f not in names]
		if unknown:
			raise ValueError("unknown feature %s" % unknown[0])
		if not isinstance(opts, dict) or len(opts) > 8 or not all(isinstance(k, str) and OPTION_NAME_RE.match(k) and isinstance(v, str)
									 and OPTION_VALUE_RE.match(v) for k, v in opts.items()):
			raise ValueError("unknown option")
		return board, sorted(set(feats)), dict(opts)

	def prebuilt(self, board, feats, opts):
		"""An image the site already has (site/build.py --firmware) with exactly this choice: copied as the build"""
		d = os.path.join(self.lay.site, "firmware", board)
		if not os.path.isdir(d):
			return None
		names = set(self.names())
		for n in sorted(os.listdir(d)):
			if not (n.startswith("rfoundry-") and n.endswith(".json")):
				continue
			m = read_json(os.path.join(d, n), {})
			img = os.path.join(d, n[:-5] + ".bin")
			if m.get("board") != board or (m.get("variant") or "full") != "full" or not os.path.isfile(img):
				continue
			have = m.get("features")
			have = set(have.split(",") if isinstance(have, str) else have or [])
			if have & names != set(feats) or (m.get("build_options") or {}) != opts:
				continue
			return os.path.join(d, n), img
		return None

	def start(self, body):
		board, feats, opts = self.check(body)
		bid = self.key(board, feats, opts)
		with self.lock:
			if bid in self.state and self.state[bid]["status"] in ("queued", "running"):
				return self.status(bid)
			if self.files(bid)[0]:
				self.state[bid] = {"status": "done"}
				return self.status(bid)
			pre = None if os.environ.get("RFOUNDRY_OFFLINE_NO_PREBUILT") else self.prebuilt(board, feats, opts)
			if pre:
				d = os.path.join(self.dir, bid)
				os.makedirs(d, exist_ok=True)
				for p in pre:
					shutil.copy2(p, d)
				self.state[bid] = {"status": "done"}
				log("build %s: %s, the site's own image" % (bid, board))
				return self.status(bid)
			if not self.toolchain_for(board):
				raise ValueError("no compiler for %s here: the toolchains/ folder misses it (tools/offline/README.md)" % board)
			self.state[bid] = {"status": "queued"}
			self.order.append(bid)
			self.q.put((bid, board, feats, opts))
		return self.status(bid)

	def toolchain_for(self, board):
		try:
			with open(os.path.join(self.lay.src, "boards", board, "board.mk"), encoding="utf-8") as f:
				plat = re.search(r"^PLATFORM\s*:?=\s*(\S+)", f.read(), re.M).group(1)
		except (OSError, AttributeError):
			return None
		key = {"hrc7000": "csky", "stm32f4": "arm"}.get(plat)
		if key in self.lay.toolchains:
			return key
		# a source tree run: the Makefile's own search (~/toolchains, ~/opt, PATH)
		if not self.lay.root:
			r = subprocess.run(self.make_cmd(board, ["-s", "print-cc"]), capture_output=True, text=True, env=self.lay.env)
			cc = r.stdout.strip()
			if cc and (shutil.which(cc) or os.path.isfile(cc)):
				return key or "host"
		return None

	def status(self, bid):
		s = self.state.get(bid)
		if s is None:
			if self.files(bid)[0]:
				s = self.state[bid] = {"status": "done"}
			else:
				return None
		out = {"id": bid, "status": s["status"]}
		if s["status"] == "queued":
			out["position"] = self.order.index(bid) + 1 if bid in self.order else 1
		if s["status"] == "failed":
			out["error"] = s.get("error") or "the build failed"
		if s["status"] == "done":
			out["manifest"] = "builds/%s/manifest" % bid
			out["image"] = "builds/%s/image" % bid
		return out

	def busy(self):
		return bool(self.order)

	def make_cmd(self, board, extra):
		return [self.lay.make, "-C", self.lay.src, "--no-print-directory", "BOARD=" + board] + extra

	def worker(self):
		while True:
			bid, board, feats, opts = self.q.get()
			with self.lock:
				self.state[bid]["status"] = "running"
			t0 = time.time()
			try:
				self.build(bid, board, feats, opts)
				st = {"status": "done"}
				log("build %s: %s done in %d s" % (bid, board, time.time() - t0))
			except Exception as e:	# noqa: BLE001 - any failure is the build's answer
				st = {"status": "failed", "error": str(e)}
				log("build %s: %s failed: %s" % (bid, board, e))
			with self.lock:
				self.state[bid] = st
				if bid in self.order:
					self.order.remove(bid)

	def build(self, bid, board, feats, opts):
		on = set(feats)
		args = ["CONFIG_%s=%s" % (n, "y" if n in on else "n") for n in self.names()]
		args += ["%s=%s" % kv for kv in sorted(opts.items())]
		work = os.path.join(self.dir, bid + ".work")
		shutil.rmtree(work, ignore_errors=True)
		os.makedirs(work)
		logf = os.path.join(self.dir, bid + ".log")
		with open(logf, "w", encoding="utf-8", errors="replace") as lf:
			def run(cmd):
				lf.write("$ %s\n" % " ".join(cmd))
				lf.flush()
				p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
						   env=self.lay.env, cwd=self.lay.src)
				lf.write(p.stdout)
				lf.flush()
				if p.returncode:
					tail = "\n".join(p.stdout.strip().splitlines()[-25:])
					raise RuntimeError("%s\n(full log: %s)" % (tail or "exit status %d" % p.returncode, logf))
				return p.stdout
			run(self.make_cmd(board, args + ["-j%d" % self.jobs]))
			# the manifest names the switches the image really has: make's resolved list, not the request
			conf = run(self.make_cmd(board, args + ["-s", "print-config"]))
			have = ",".join(ln[:-2] for ln in conf.split() if ln.endswith("=y"))
			py = sys.executable or "python3"
			cmd = [py, os.path.join(self.lay.src, "tools", "release.py"), "--board", board, "--version", self.version(),
			       "--features", have, "--out", work]
			for kv in sorted(opts.items()):
				cmd += ["--build-option", "%s=%s" % kv]
			if self.lay.info.get("commit"):
				cmd += ["--git", self.lay.info["commit"]]
			run(cmd)
		final = os.path.join(self.dir, bid)
		shutil.rmtree(final, ignore_errors=True)
		os.replace(work, final)


# ---------------------------------------------------------------------------------------------------------------------
# Update (the only thing that goes online, and only when asked)


class Updater:
	def __init__(self, lay):
		self.lay = lay
		self.lock = threading.Lock()
		self.job = {"state": "idle"}	# idle | checking | downloading | ready | error, with text and progress

	def channel(self):
		c = self.lay.state.get("channel") or self.lay.info.get("channel") or "fork"
		return c if c in CHANNELS else "fork"

	def status(self):
		return {"version": self.lay.info.get("version") or "", "commit": self.lay.info.get("commit") or "",
			"core": os.path.basename(self.lay.core_dir) if self.lay.core_dir else "",
			"channel": self.channel(), "channels": list(CHANNELS), "bundle": bool(self.lay.root),
			"toolchains": {k: os.path.basename(os.path.dirname(v)) for k, v in self.lay.toolchains.items()},
			"job": dict(self.job)}

	def set_channel(self, c):
		if c not in CHANNELS:
			raise ValueError("unknown channel")
		self.lay.state["channel"] = c
		self.lay.save_state()

	def fetch_json(self, url):
		req = urllib.request.Request(url, headers={"User-Agent": "rfoundry-offline", "Cache-Control": "no-cache"})
		with urllib.request.urlopen(req, timeout=30) as r:
			return json.loads(r.read().decode("utf-8"))

	def latest(self):
		return self.fetch_json("%s/offline-%s/latest.json" % (RELEASES, self.channel()))

	def check(self):
		"""What an update would bring: {"version", "core": bool, "toolchains": [names], "size"}"""
		if not self.lay.root:
			raise ValueError("the update is for the Windows app (--root); a source tree updates with git")
		lat = self.latest()
		need = [t for t in lat.get("toolchains", []) if not os.path.isdir(os.path.join(self.lay.root, "toolchains", t["name"]))]
		core_new = lat["core"]["version"] != self.lay.info.get("version") or lat["core"].get("commit") != self.lay.info.get("commit")
		size = (lat["core"]["size"] if core_new else 0) + sum(t["size"] for t in need)
		return {"version": lat["core"]["version"], "commit": lat["core"].get("commit", ""), "core": core_new,
			"toolchains": [t["name"] for t in need], "size": size, "channel": self.channel()}

	def start(self):
		with self.lock:
			if self.job["state"] in ("checking", "downloading"):
				return
			self.job = {"state": "checking", "text": ""}
		threading.Thread(target=self.run, daemon=True).start()

	def download(self, name, sha, size, dest_dir, label):
		url = "%s/offline-%s/%s" % (RELEASES, self.channel(), name)
		os.makedirs(dest_dir, exist_ok=True)
		part = os.path.join(dest_dir, name + ".part")
		h = hashlib.sha256()
		got = 0
		req = urllib.request.Request(url, headers={"User-Agent": "rfoundry-offline"})
		with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
			while True:
				chunk = r.read(1 << 20)
				if not chunk:
					break
				f.write(chunk)
				h.update(chunk)
				got += len(chunk)
				self.job.update(progress=got, total=size, text=label)
		if h.hexdigest() != sha:
			os.remove(part)
			raise RuntimeError("%s: the download doesn't match its checksum" % name)
		return part

	def unpack(self, zpath, dest):
		"""Unzips into dest, which appears only once complete"""
		tmp = dest + ".new"
		shutil.rmtree(tmp, ignore_errors=True)
		with zipfile.ZipFile(zpath) as z:
			for m in z.infolist():
				p = os.path.normpath(os.path.join(tmp, m.filename))
				if not p.startswith(os.path.normpath(tmp) + os.sep):
					raise RuntimeError("%s: a path outside the folder" % os.path.basename(zpath))
			z.extractall(tmp)
		shutil.rmtree(dest, ignore_errors=True)
		os.replace(tmp, dest)
		os.remove(zpath)

	def run(self):
		try:
			lat = self.latest()
			dl = os.path.join(self.lay.root, "data", "download")
			for t in lat.get("toolchains", []):
				dest = os.path.join(self.lay.root, "toolchains", t["name"])
				if os.path.isdir(dest):
					continue
				self.job["state"] = "downloading"
				z = self.download(t["file"], t["sha256"], t["size"], dl, t["name"])
				self.job["text"] = "%s: unpacking" % t["name"]
				self.unpack(z, dest)
			c = lat["core"]
			dest = os.path.join(self.lay.root, "core", c.get("id") or c["version"])
			if os.path.normcase(os.path.abspath(dest)) == os.path.normcase(os.path.abspath(self.lay.core_dir)):
				# the folder in use can't be replaced (Windows keeps its files open): the new one goes next to it
				dest += "-" + time.strftime("%Y%m%d%H%M%S")
			if c["version"] != self.lay.info.get("version") or c.get("commit") != self.lay.info.get("commit"):
				self.job["state"] = "downloading"
				z = self.download(c["file"], c["sha256"], c["size"], dl, c["version"])
				self.job["text"] = "%s: unpacking" % c["version"]
				self.unpack(z, dest)
				self.lay.state["core"] = os.path.basename(dest)
				self.lay.state["previous"] = os.path.basename(self.lay.core_dir)
				self.lay.save_state()
				self.prune(keep={os.path.basename(dest), os.path.basename(self.lay.core_dir)})
				self.job = {"state": "ready", "text": c["version"]}
			else:
				self.job = {"state": "current", "text": c["version"]}
		except Exception as e:	# noqa: BLE001 - shown on the page
			self.job = {"state": "error", "text": str(e)}

	def prune(self, keep):
		"""Keeps the new core and the one running (to go back to), drops older ones and unused toolchains"""
		base = os.path.join(self.lay.root, "core")
		for d in os.listdir(base):
			if d not in keep:
				shutil.rmtree(os.path.join(base, d), ignore_errors=True)


# ---------------------------------------------------------------------------------------------------------------------
# HTTP

MIME = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".html": "text/html; charset=utf-8",
	".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp",
	".gif": "image/gif", ".ico": "image/x-icon", ".wasm": "application/wasm", ".txt": "text/plain; charset=utf-8",
	".xml": "application/xml", ".woff2": "font/woff2", ".woff": "font/woff", ".bin": "application/octet-stream",
	".webmanifest": "application/manifest+json", ".pdf": "application/pdf", ".zip": "application/zip"}

with open(os.path.join(HERE, "inject.html"), encoding="utf-8") as _f:
	INJECT = _f.read().encode("utf-8")
with open(os.path.join(HERE, "app.html"), encoding="utf-8") as _f:
	APP_PAGE = _f.read().encode("utf-8")


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
	daemon_threads = True
	allow_reuse_address = False


class Handler(http.server.BaseHTTPRequestHandler):
	server_version = "rfoundry-offline"
	protocol_version = "HTTP/1.1"

	def log_message(self, fmt, *a):
		if self.server.verbose:
			log(self.address_string(), fmt % a)

	# answers
	def send(self, code, body=b"", ctype="application/json", extra=None):
		self.send_response(code)
		self.send_header("Content-Type", ctype)
		self.send_header("Content-Length", str(len(body)))
		self.send_header("Cache-Control", "no-store" if ctype == "application/json" else "no-cache")
		for k, v in (extra or {}).items():
			self.send_header(k, v)
		self.end_headers()
		if self.command != "HEAD":
			self.wfile.write(body)

	def json(self, value, code=200):
		self.send(code, json.dumps(value).encode("utf-8"))

	def fail(self, code, detail):
		self.json({"detail": detail}, code)

	def body(self):
		n = int(self.headers.get("Content-Length") or 0)
		if n > 64 << 20:
			raise ValueError("too big")
		return self.rfile.read(n) if n else b""

	def local_origin(self):
		"""Only pages from this server may call it (no other web site the browser has open)"""
		o = self.headers.get("Origin")
		if not o:
			return True
		host = urllib.parse.urlparse(o).hostname
		return host in ("localhost", "127.0.0.1", "::1")

	def do_OPTIONS(self):
		self.send(204, b"", "text/plain")

	def do_HEAD(self):
		self.do_GET()

	def do_GET(self):
		self.route("GET")

	def do_POST(self):
		self.route("POST")

	def do_PATCH(self):
		self.route("PATCH")

	def route(self, method):
		srv = self.server
		srv.seen = time.time()
		path = urllib.parse.urlparse(self.path).path
		try:
			if path.startswith("/v1/") or path.startswith("/_offline/api/"):
				if not self.local_origin():
					return self.fail(403, "not from this computer")
				if path.startswith("/v1/"):
					return self.api(method, path[4:])
				return self.app_api(method, path[len("/_offline/api/"):])
			if method not in ("GET", "HEAD"):
				return self.fail(405, "method not allowed")
			if path in ("/_offline", "/_offline/"):
				return self.send(200, APP_PAGE, "text/html; charset=utf-8")
			if path == "/data/site.json":
				return self.site_json()
			if path == "/api/amsat-tle":
				return self.fail(503, "not available offline")
			return self.static(path)
		except ValueError as e:
			return self.fail(400, str(e))
		except (BrokenPipeError, ConnectionResetError):
			return None
		except Exception as e:	# noqa: BLE001
			log("error on %s %s: %r" % (method, path, e))
			return self.fail(500, str(e))

	def api(self, method, p):
		b = self.server.builds
		if method == "POST" and p == "builds":
			return self.json(b.start(json.loads(self.body() or b"null")))
		m = re.match(r"^builds/([^/]+)(?:/(manifest|image|log))?$", p)
		if method == "GET" and m and ID_RE.match(m.group(1)):
			bid, kind = m.group(1), m.group(2)
			if not kind:
				s = b.status(bid)
				return self.json(s) if s else self.fail(404, "unknown build")
			if kind == "log":
				try:
					with open(os.path.join(b.dir, bid + ".log"), "rb") as f:
						return self.send(200, f.read(), "text/plain; charset=utf-8")
				except OSError:
					return self.fail(404, "no log")
			man, img = b.files(bid)
			if not man:
				return self.fail(404, "unknown build")
			with open(man if kind == "manifest" else img, "rb") as f:
				return self.send(200, f.read(), "application/json" if kind == "manifest" else "application/octet-stream")
		# usage reports (flash log), file uploads and problem reports: kept on this computer, never sent
		if re.match(r"^(flashes|samples|reports)", p) and method != "GET":
			self.body()
			if p.startswith(("samples", "reports")):
				return self.fail(503, "not available offline: nothing is sent from this app")
			return self.json({})
		return self.fail(404, "not found")

	def app_api(self, method, p):
		u = self.server.updater
		if p == "ping":
			return self.json({"ok": True, "busy": self.server.builds.busy()})
		if p == "status" and method == "GET":
			return self.json(u.status())
		if p == "channel" and method == "POST":
			u.set_channel(json.loads(self.body() or b"{}").get("channel"))
			return self.json(u.status())
		if p == "check" and method == "POST":
			try:
				return self.json(u.check())
			except (OSError, KeyError) as e:
				return self.fail(502, "can't reach the update: %s" % e)
		if p == "update" and method == "POST":
			u.start()
			return self.json(u.status())
		if p == "quit" and method == "POST":
			self.json({"ok": True})
			threading.Thread(target=self.server.shutdown, daemon=True).start()
			return None
		return self.fail(404, "not found")

	def site_json(self):
		with open(os.path.join(self.server.lay.site, "data", "site.json"), encoding="utf-8") as f:
			site = json.load(f)
		host = self.headers.get("Host") or "localhost:%d" % self.server.server_port
		site["build_api"] = "http://%s/v1/" % host
		site["own_images"] = True
		site["reports"] = {"sentry_dsn": ""}
		site["offline"] = True
		return self.send(200, json.dumps(site).encode("utf-8"))

	def static(self, path):
		root = self.server.lay.site
		rel = urllib.parse.unquote(path).lstrip("/")
		full = os.path.normpath(os.path.join(root, rel))
		if full != root and not full.startswith(root + os.sep):
			return self.fail(404, "not found")
		if os.path.isdir(full):
			if not path.endswith("/"):
				return self.send(301, b"", "text/plain", {"Location": path + "/"})
			full = os.path.join(full, "index.html")
		if not os.path.isfile(full) and os.path.isfile(full + ".html"):
			full += ".html"
		if not os.path.isfile(full):
			nf = os.path.join(root, "404.html")
			if os.path.isfile(nf):
				with open(nf, "rb") as f:
					return self.send(404, self.inject(f.read()), "text/html; charset=utf-8")
			return self.fail(404, "not found")
		ext = os.path.splitext(full)[1].lower()
		with open(full, "rb") as f:
			data = f.read()
		ctype = MIME.get(ext, "application/octet-stream")
		if ext == ".html":
			data = self.inject(data)
		elif ext in (".js", ".mjs") and API_LITERAL in data:
			# the project's backend, wherever a page names it (upstream's flasher has it as a constant): this server
			data = data.replace(API_LITERAL, b'(location.origin + "/v1/")')
		return self.send(200, data, ctype)

	@staticmethod
	def inject(html):
		i = html.rfind(b"</body>")
		return html[:i] + INJECT + html[i:] if i >= 0 else html + INJECT


def idle_watch(srv):
	while True:
		time.sleep(5)
		if time.time() - srv.seen > IDLE_EXIT and not srv.builds.busy():
			log("no page open for %d s: stopping" % IDLE_EXIT)
			srv.shutdown()
			return


def make_server(args):
	lay = Layout(args)
	srv = None
	for port in ([args.port] if args.port else []) + list(range(8417, 8437)):
		try:
			srv = Server((args.host, port), Handler)
			break
		except OSError:
			continue
	if srv is None:
		raise SystemExit("rfoundry_offline: no free port")
	srv.lay = lay
	srv.verbose = args.verbose
	srv.seen = time.time()
	srv.builds = Builds(lay, args.jobs or os.cpu_count() or 4)
	srv.updater = Updater(lay)
	return srv


def main(argv=None):
	ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
	ap.add_argument("--root", help="the Windows bundle's folder (core/, toolchains/, runtime/, data/)")
	ap.add_argument("--src", default=os.path.normpath(os.path.join(HERE, "..", "..")), help="source tree (default: the one this file is in)")
	ap.add_argument("--site", help="built site (default: <src>/build/site)")
	ap.add_argument("--data", help="builds and state (default: <src>/build/offline)")
	ap.add_argument("--host", default="127.0.0.1")
	ap.add_argument("--port", type=int, default=0, help="default: the first free one from 8417")
	ap.add_argument("--jobs", type=int, default=0, help="make -j (default: the number of processors)")
	ap.add_argument("--exit-when-idle", action="store_true", help="stop when no page has been open for a while (the app)")
	ap.add_argument("--port-file", help="write the port chosen here once listening (the launcher reads it)")
	ap.add_argument("--verbose", action="store_true")
	args = ap.parse_args(argv)
	srv = make_server(args)
	port = srv.server_port
	log("RadioFoundry offline: http://localhost:%d/  (site %s, source %s, make %s, compilers: %s)"
	    % (port, srv.lay.site, srv.lay.src, srv.lay.make, ", ".join("%s %s" % kv for kv in sorted(srv.lay.toolchains.items())) or "Makefile's own"))
	if args.port_file:
		with open(args.port_file, "w", encoding="ascii") as f:
			f.write(str(port))
	if args.exit_when_idle:
		threading.Thread(target=idle_watch, args=(srv,), daemon=True).start()
	try:
		srv.serve_forever(poll_interval=0.5)
	except KeyboardInterrupt:
		pass
	srv.server_close()
	return 0


if __name__ == "__main__":
	sys.exit(main())
