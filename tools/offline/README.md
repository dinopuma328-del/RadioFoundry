<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The RadioFoundry Authors -->

# Offline app (fork only, not for upstream)

The whole web site on the user's computer, with no outside service: custom builds are compiled there, and flashing,
backups, the codeplug editor and the docs work as on the web site. Nothing is sent anywhere (no flash log, no error
reports, no sample uploads); the only thing that goes online is the update, when the user asks for it.

## Pieces

| File | What it is |
|---|---|
| `rfoundry_offline.py` | The local server: the built site, plus the build API the flasher calls (`POST /v1/builds`, `GET /v1/builds/<id>`, manifest, image), answered by `make` + `tools/release.py` like `.github/fork-build/custom_build.sh`. A build that matches an image the site has is answered with it; every build is kept, so asking again is instant. `/v1/flashes`, `samples`, `reports` stay here. `data/site.json` and any page naming `https://api.radiofoundry.org/v1/` get this server instead. |
| `inject.html`, `app.html` | The button on every page and the app's own page `/_offline/` (version, channel, update). |
| `smoke_test.py` | Asks a running server for real builds and checks them (the workflow runs it on Windows). |
| `package-core.sh` | The "core" of a channel: source (shallow git clone), site with every radio's image, server. |
| `windows/` | The Windows app: `build-csky-win.sh` (csky-elf GCC as Windows programs, a Canadian cross), `arm-win.sh` (Arm's Windows toolchain, trimmed), `assemble.sh`, `launcher.c` (`RadioFoundry.exe`), `boot.pyw`, `LEGGIMI.txt`. |
| `.github/workflows/offline-windows.yml` | Builds and checks it all and publishes the pre-releases `offline-fork` and `offline-upstream`. |

## Channels

- `fork`: this fork's `main` (upstream, synced every day, with the fork's own features).
- `upstream`: RadioFoundry/RadioFoundry `main`.

The app's update reads `latest.json` of its channel's pre-release, downloads the core (tens of MB) and, only when the
pinned compiler version changed, the new compilers; checks every SHA-256, unpacks next to the running version and switches
at the next start (the previous version stays until the one after).

## From a source tree (Linux, macOS)

```sh
python3 site/build.py --own-images --out build/site      # once per change of the site
tools/offline/rfoundry_offline.py                        # http://localhost:8417/, compilers where the Makefile looks
```

## The Windows app's layout

```
RadioFoundry.exe   app\boot.pyw   LEGGIMI.txt
core\<id>\{src,site,app,core.json}
toolchains\csky-elf-<v>\   toolchains\arm-none-eabi-<v>\
runtime\python\   runtime\git\ (MinGit)   runtime\msys64\ (make, sh and the Makefile's tools)
tools\Zadig.exe   data\{state.json,builds\,browser\,server.log}
```

`RadioFoundry.exe` starts the server (hidden) and opens the site in its own window (Edge or Chrome `--app`, profile in
`data\browser`); the server stops a little after the last window closes.
