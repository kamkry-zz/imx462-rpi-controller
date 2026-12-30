# Hardware facts (hard-won, do not re-derive)

Read before overlay, sensor, boot, memory, logging or recording-format work.

- The Inno Maker IMX462 is driven via the **`imx290`** overlay, not `imx462`:
  `dtoverlay=imx290,clock-frequency=74250000,cam0`. Append to
  `/boot/firmware/config.txt` on Pi 5 (`/boot/config.txt` on legacy), then
  `sudo reboot`. Verify with `rpicam-hello --list-cameras`.
  **Platform-dependent `camN` suffix**: on the csi platform (Pi 2/3B+/Zero 2W)
  the `imx290` overlay defaults to **Unicam 1 — the standard camera connector**,
  and `cam0` would select the Compute Module CSI0 layout instead (empty bus →
  `Error writing reg 0x3000: -5`; verified on `raspberrypi-zero-2w-1`). The
  Ansible `camera-overlay` role emits the suffix only on Pi 5 (pisp), where
  `cam0`/`cam1` select the RP1 CSI ports.
- Sensor modes: RAW10/RAW12 at `1280x720@60` and `1920x1080@60`.
- **Heterogeneous cameras** are supported: each configured camera declares its own
  device-tree overlay in `config.yaml` (`imx290` for the IMX462, `imx708` for the
  Camera Module 3 / 3 Wide, plus `imx219`/`imx477`/`ov5647`/`imx296`/`imx415`). The
  Ansible `camera-overlay` role writes one `dtoverlay=...,camN` line per camera and removes
  stale lines for unconfigured slots, so switching cam1 from `imx290` to `imx708` is
  handled by a re-run + reboot.
- **IMX415 rides on mainline support** — the `imx415` overlay + `sony,imx415`
  driver ship in the Raspberry Pi kernel (rpi-6.6.y Bookworm onwards) and stock
  libcamera ships `imx415.json` tuning for both vc4 and pisp; no vendor
  driver/tuning install (unlike the IMX462). Sensor facts: full-array
  **3864x2192 RAW10-only** readout at every output size, gain 0–100 × 0.3 dB
  (≈ ISO 100–3160), 20-bit VMAX (long exposures). **2-lane csi boards (Pi 3/4,
  Zero 2 W) are bandwidth-bound to ~15–17 fps**; only a 4-lane port (Pi 5 CAM1)
  with `overlay_params: 4lane` reaches ~30 fps. The configurator exposes
  `imx415` (4K@15) and `imx415-4lane` (4K@30) choices. The vendor requires
  `camera_auto_detect=0` — the role sets it only when an imx415 is configured —
  and the role preflights kernel/libcamera support (fails fast with an upgrade
  hint on outdated OSes).
- **Sensor switches remove the old overlay line** — the camera-overlay role
  deletes stale `camN`-suffixed lines (Pi 5) and, on csi platforms, any stale
  *bare* line of a known camera overlay no longer configured (verified on
  `raspberrypi-zero-2w-1`, imx290 → imx415): without this the two overlays
  would fight over Unicam 1. The known-overlay list lives in the role and must
  stay in sync with `OVERLAYS` in `scripts/configure.py`.
- **Min frame duration is per-mode** (`1/framerate`), not a fixed 1/60 s: on
  low-framerate sensors (imx415 ~15 fps, imx708 4K ~14 fps) the manual-exposure/snapshot paths
  would otherwise request an out-of-range `FrameDurationLimits`. Do not reintroduce
  a hard-coded 60 fps floor for snapshot/control frame durations. Stored limits are
  re-floored when the mode changes (`configure_mode`) and malformed limits are
  dropped by `_sanitize_controls` (never crash control application).
- Supported modes and exposure/gain bounds are **read from libcamera at runtime**
  (`Picamera2.sensor_modes` / `camera_controls`) and surfaced via
  `GET /api/cameras/{id}/capabilities`; a static per-model catalog is only a fallback
  for no-hardware/test environments. `bit_depth` is only passed to the sensor for
  multi-bit-depth RAW sensors (imx290); the IMX708 (10-bit only) omits it.
- Target: Raspberry Pi OS **Bookworm (Debian 12) / Trixie (Debian 13)** (libcamera +
  Picamera2). Supports Pi 3/4/5. Bullseye/legacy `picamera` stack is out of scope.
- Raspberry Pi OS ships no system `pip` (externally-managed env): run the app in a
  venv created with `--system-site-packages` so the apt-installed `picamera2` is
  importable. Newer images may not have a `pi` user — the default login user is
  `user` (uid 1000); use it as the systemd service user.
- **Trixie camera stack leaks native memory** (picamera2 0.3.37/0.3.38 +
  libcamera 0.7.2, Python 3.13): under ~1,200 photos/h the controller grows
  without bound (Pi 5: 3.1 GB RSS+swap after 9.5 days; a Zero 2 W thrashed and
  hung after ~3.5 days). Bookworm hosts (picamera2 0.3.31, libcamera 0.5) under
  the same load stay flat, and the app's Python layer (FastAPI/OTel/logging) is
  flat in a no-hardware repro. A standalone single-threaded picamera2 loop on a
  Trixie Pi 5 (500× `capture_file`, 500× `capture_metadata`, 100× flip
  reconfigure, MJPEG encoder running) is also flat, so the growth needs the
  app's multi-threaded use of the stack (suspect: glibc malloc arena
  fragmentation). **Experiment 2026-11-15 to 2026-12-16:**
  `MALLOC_ARENA_MAX=2` on `raspberrypi-5-2`, control `raspberrypi-5-1`. Over the
  last 7 days without a restart, anonymous memory plus swap went 158 -> 184 MB
  (flat in the second half) with the cap and 154 -> 365 MB without it. One pair
  of Pis, so a strong hint, not proof. Since then it is the app role's default
  (`imx462_malloc_arena_max`) on every Pi; keep watching
  `node_memory_AnonPages_bytes` plus swap used. Mitigated
  meanwhile by the service memory guard below; do not remove it. Alerts:
  `pi-swap-exhausted` and `controller-oom-killed` (krysdom-api `camera-fleet`).
- **Service memory guard**: the unit sets `MemoryHigh`/`MemoryMax`/
  `MemorySwapMax` (role defaults 40%/50%/25% of RAM) so a leak OOM-kills and
  restarts the service instead of thrashing the board. The Pi firmware passes
  `cgroup_disable=memory`, which silently no-ops these limits — the app role
  appends `cgroup_enable=memory` to `cmdline.txt` (reboot required; verify with
  `cat /sys/fs/cgroup/cgroup.controllers` listing `memory`).
- **CMA on ≤512 MB boards** (Zero 2 W): `vc4-kms-v3d` reserves 256 MB of
  contiguous memory by default (60% of usable RAM). The camera holds ~77 MB of
  DMA buffers (IMX290 1080p), so the camera-overlay role sets `cma-192`
  (`imx462_cma_mb`, reboot required); larger boards are left untouched.
- **Pi OS keeps the journal in RAM** (`40-rpi-volatile-storage.conf`) to spare
  SD cards, so logs of a crashed boot are lost. Keep log volume low: a camera
  that fails to open is a `CameraUnavailableError` → **503 + one log line**,
  retried after a 30 s backoff (`CAMERA_RETRY_BACKOFF_S`), never a traceback
  per request. A failing SD card can silently return bit-flipped reads
  (`dpkg --verify` mismatches, e.g. a corrupted numpy → `UnicodeDecodeError` on
  import); reflash on a new card rather than repairing.
- **Log volume (krysdom-api #2379):** on our Pis the journal is persistent but
  capped at 64 MB (ansible-playbooks), and cat-watcher polls ~4,500 requests/h.
  Writing each request three times used the whole cap in ~5 h. Uvicorn loggers
  therefore have no own handlers (the root logger handles each record once), the
  console drops access records with status < 400 (all are still exported over
  OTLP), and routine photos log at DEBUG. Never log a successful routine request
  at INFO to the console.
- **Hardware H.264 is limited to ~1080p** on vc4 boards (Pi 3/4/Zero 2 W): level
  4.2 allows 8192 macroblocks/frame. The IMX708's default **2304x1296** mode
  (11664) cannot be recorded: picamera2 fails setting the level control
  (`0x00990a67`, `bcm2835-codec: Failed enabling i/p port`), while **1536x864@60**
  records (verified on `raspberrypi-zero-2w-2`, `.mp4` after remux). A failed
  start is a **409** with a hint, no traceback and no leftover file.
- **Pi 5 bootloader (EEPROM) updates must not be interrupted.**
  `rpi-eeprom-update -a` stages the update and the flash runs on the next boot.
  If the Pi never comes back (red LED, green LED never lit), read the SD card's
  boot partition (FAT, readable on a Mac): `recovery.bin` renamed to
  `RECOVERY.000` with `pieeprom.upd` still present (no `pieeprom.bak`) means the
  flash started and did not finish. Copy `RECOVERY.000` back to `recovery.bin`,
  reinsert the card and power on (fallback: Raspberry Pi Imager → Misc utility
  images → Bootloader (Pi 5 family) → SD Card Boot on a spare card).
  `raspberrypi-5-1` (bootloader 2025-05-08) failed to return from a software
  reboot on 2026-11-12 (cause unknown) and again on 2026-11-13 from the reboot
  that applied the bootloader update (an automatic socket cut interrupted the
  flash). After the update to the 2026-09-25 build it came back from **3
  consecutive software reboots in ~25 s each** (2026-11-15, both cameras
  working). That is encouraging, not proof (one unexplained hang beforehand):
  pause its cat-watcher socket and stay near it for any reboot until it has
  rebooted cleanly for a while.
