# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
#
# RadioFoundry offline for Windows: what RadioFoundry.exe runs (with the bundle's pythonw.exe, so no console window).
# Starts the local server of the installed core (data/state.json "core") unless it already runs, then opens the site in
# its own app window (Edge or Chrome --app, with a profile of its own in data/browser). The server stops by itself a
# little after the last window closes (rfoundry_offline.py --exit-when-idle). Kept small and stable: the update replaces
# core/, never this file.
import json
import os
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))	# the bundle: this file is app/boot.pyw
DATA = os.path.join(ROOT, "data")
STATE = os.path.join(DATA, "state.json")
PORT_FILE = os.path.join(DATA, "port")
LOG = os.path.join(DATA, "server.log")
NO_WINDOW = 0x08000000		# CREATE_NO_WINDOW
DETACHED = 0x00000008		# DETACHED_PROCESS (not for the server: with it CREATE_NO_WINDOW is ignored and every make/git child opens its own console)


def message(text):
	try:
		import ctypes
		ctypes.windll.user32.MessageBoxW(None, text, "RadioFoundry offline", 0x10)
	except Exception:
		sys.stderr.write(text + "\n")


def read_json(path):
	try:
		with open(path, encoding="utf-8") as f:
			return json.load(f)
	except (OSError, ValueError):
		return {}


def get(url, timeout=1.5):
	with urllib.request.urlopen(url, timeout=timeout) as r:
		return json.loads(r.read().decode("utf-8"))


def running():
	"""The port of a server that answers, with the core it runs, or (None, None)"""
	try:
		with open(PORT_FILE, encoding="ascii") as f:
			port = int(f.read().strip())
		s = get("http://127.0.0.1:%d/_offline/api/status" % port)
		return port, s.get("core")
	except (OSError, ValueError):
		return None, None


def core_dir():
	core = read_json(STATE).get("core")
	base = os.path.join(ROOT, "core")
	if not core or not os.path.isdir(os.path.join(base, core)):
		ds = sorted(d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))) if os.path.isdir(base) else []
		core = ds[-1] if ds else None
	return core


def start_server(core):
	py = os.path.join(ROOT, "runtime", "python", "pythonw.exe")
	if not os.path.isfile(py):
		py = os.path.join(ROOT, "runtime", "python", "python.exe")
	script = os.path.join(ROOT, "core", core, "app", "rfoundry_offline.py")
	try:
		os.remove(PORT_FILE)
	except OSError:
		pass
	os.makedirs(DATA, exist_ok=True)
	log = open(LOG, "a", encoding="utf-8")
	subprocess.Popen([py, script, "--root", ROOT, "--exit-when-idle", "--port-file", PORT_FILE], cwd=ROOT, stdout=log,
			 stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, close_fds=True)
	for _ in range(150):
		time.sleep(0.2)
		port, _c = running()
		if port:
			return port
	return None


def browser():
	"""Edge (every Windows 10/11 has it) or Chrome: both have Web Serial and WebUSB, which the flasher needs"""
	cands = []
	for env in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
		base = os.environ.get(env)
		if base:
			cands += [os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
				  os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")]
	for c in cands:
		if os.path.isfile(c):
			return c
	return None


def main():
	core = core_dir()
	if not core:
		message("Non trovo nessuna versione installata in %s\\core.\nNo version installed in %s\\core." % (ROOT, ROOT))
		return 1
	port, running_core = running()
	if port and running_core != core:
		# an update was installed while it ran: the new version takes over
		try:
			urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:%d/_offline/api/quit" % port, data=b"{}",
								 headers={"Content-Type": "application/json"}), timeout=3)
		except OSError:
			pass
		time.sleep(1.5)
		port = None
	if not port:
		port = start_server(core)
	if not port:
		message("Il server locale non è partito: guarda %s\nThe local server didn't start: see %s" % (LOG, LOG))
		return 1
	url = "http://localhost:%d/%s" % (port, " ".join(sys.argv[1:]).lstrip("/"))
	b = browser()
	if b:
		prof = os.path.join(DATA, "browser")
		subprocess.Popen([b, "--app=" + url, "--user-data-dir=" + prof, "--no-first-run", "--no-default-browser-check",
				  "--disable-features=Translate", "--window-size=1280,860"], creationflags=DETACHED, close_fds=True)
	else:
		os.startfile(url)
	return 0


if __name__ == "__main__":
	sys.exit(main())
