# AGENTS.md

Directives for AI coding sessions in this repo. GitHub Issues own what is planned and its status;
OpenSpec (`openspec/`) owns the specs and designs; `openspec/project.md` holds the full stack/domain context.

## Delivery in this repo: pull requests (HARD RULE)

Every change goes through a pull request (decision 2026-12-16, kamkry-zz/krysdom-api#2386).
This overrides the "direct commit" default in the section below. The ruleset asks for one
approval and five green checks; pushes by the repo owner's account **bypass it
without an error**, so never `git push origin HEAD:main`. Branch
`<kind>/<issue>-slug`, `gh pr create`, wait for the checks, then leave the merge to
Kamil or Ewa. Deploy to the Pis only what is merged.

## Work tracking in GitHub Issues (HARD RULE)

GitHub Issues are the **source of truth** for what is planned, running and
finished in this repo. No AI session works without a tracked issue. Helper
(stdlib + `gh`): `GT="$HOME/gitRepos/repo-settings/tools/gh_track.py"`
(set it in the same command that uses it; "permission denied" means repo-settings needs a `git pull`);
protocol and stats reference: `~/gitRepos/repo-settings/docs/ISSUE-TRACKING.md`.

**Once per machine and developer (also Ewa):** make sure the helper exists
(`gh repo clone kamkry-zz/repo-settings ~/gitRepos/repo-settings` if missing), run `$GT doctor`, and when it
reports gaps run `$GT install` (hooks and shared subagent models; it also removes the old usage-recorder
status line and its files), then restart the session.

1. **Start:** `$GT status` (also lists UNTRACKED issues: `$GT adopt N --model … --effort …`);
   continue the matching issue or create one:
   `$GT open --title … --kind feature|fix|chore|experiment|task --model <id> --effort <level> [--repos other-repo,…]`
   (`--epic` for a parent, `--parent N` for a child = native GitHub sub-issue). Bot PRs (Renovate) are exempt.
   **Titles are `[type] [repo, repo…] text`** — the second bracket lists every repo the work touches
   (this repo first; `open` adds it, `--repos` adds more, `retitle N --repos a,b` fixes it later;
   `[all repos]` for work touching every repo). `adopt` and `audit` enforce it.
2. **Model / effort:** recorded at `open`; on every switch run
   `$GT model N --model <id> --effort <level> --reason "…"`.
3. **Delivery: local CI + direct commit to the default branch (HARD RULE).** Implement and deploy an
   issue's outcome by running the repo's gates locally (its `AGENTS.md` names them; wrap them in
   `$GT run N --label local-ci -- <command>`), then commit straight to `main`/`master` with `Refs #N` in
   the message, push, and `$GT link N --commit SHA`. Do not ask "PR or local": local is the default.
   Add `[skip ci]` only when the local run already did everything the push pipeline would (krysdom-api
   `tools.local_ci` does). Isolated or parallel work: `$GT branch N slug --prefix feat|fix|chore|exp --worktree`,
   then rebase on the default branch and land with `git push origin HEAD:<default>` (fast-forward only).
   **A PR is the absolute last resort:** only when the repo requires one (curriculumV, ha-blueprints and
   imx462-rpi-controller keep PR-only rulesets; in repo-settings only the owner may push to `main`), when the local gates cannot run, or when the user asks; record why with
   `$GT ref N --kind decision`. PR branches are `<kind>/<N>-slug` (the hook blocks pushes / `gh pr create`
   from other non-default branches); PR descriptions say `Refs #N` (CI check `issue-link`), or
   `Part of #N` when several PRs share one issue (it never auto-closes).
4. **Parallel work:** each extra session or worktree runs `$GT session N --branch <b> --role <what>`
   (adds the `parallel` label). Several sessions never share one branch.
5. **Milestones:** `$GT milestone N "…"` at plan agreed, first green tests (local CI),
   landed on the default branch (or PR opened), CI result, hand-off. It refreshes CI and delivery stats in the issue's summary table.
6. **CI:** local gates are the primary CI: wrap them in `$GT run N --label local-ci -- <command>`
   (records time and exit code). GitHub Actions runs are collected automatically per branch/PR.
7. **Artifacts:** every deliverable (Claude Design, Docs, Artifact, diagram, screenshot,
   report) goes in with `$GT artifact N --title … (--file PATH | --url URL) [--source-url URL]`;
   text and images are embedded, anything else is linked.
8. **References:** `$GT ref N --kind decision|incident|deploy|doc --text … [--url …]` for design
   decisions, `TROUBLESHOOTING` entries, deploy outcomes (ArgoCD sync/health).
9. **Link & close:** commits say `Refs #N` and are linked with `$GT link N --commit SHA`; a direct landing
   never auto-closes, so close the issue yourself (below). A PR is linked with `$GT link N --pr P`, and the
   `issue-close` workflow closes its issue on merge (epics never, openspec issues only once the change is archived). Finish with `$GT refresh N --final` then `$GT close N` — it refuses while a
   PR is open or the openspec change is unarchived.
10. **openspec** (if `openspec/` exists): one issue per change — `$GT open … --openspec <name>`
   *before* writing the proposal; `$GT adopt-openspec --model … --effort …` backfills active
   changes. Archive the change, land it (or merge the PR), then close the issue.
11. **Plain `gh` fallback** if the helper is missing: keep the same data by hand (model/effort
   table, CI stats, links) in one comment; never skip the issue. Weekly `digest`/`audit` (repo-settings workflow) flags stale
   issues, branches without an issue and openspec changes without one.

## Subagent models

Subagents default to Sonnet (`CLAUDE_CODE_SUBAGENT_MODEL`), Explore to Haiku.
When delegating design trade-offs, open-ended incident or hardware debugging,
changes that risk data loss or lockout, or code review, pass the model `opus`
and effort `high` explicitly. Everything else uses the defaults (no model, no
effort), including scoped checks of one service or diff and rollout checks;
retry on `opus` only if the default model gets stuck. Name models by alias
(`opus`, `sonnet`, `haiku`), not by version, so new releases apply by themselves.
`gh_track install` sets the defaults on every developer machine; `doctor`
checks them and that Claude Code is new enough for the current models.

## Hardware (hard-won — do not re-derive)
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
  low-framerate sensors (imx415 ~15 fps) the manual-exposure/snapshot paths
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

## Architecture constraints
- Camera access is via **Picamera2** in a **single process**, one instance per camera
  in its own thread (blocking capture releases the GIL). Never share one camera
  across processes.
- **REST-first**: every operation is exposed via FastAPI (JSON). The web frontend is
  a thin client only. SOAP/gRPC are rejected; MQTT is telemetry-only.
- Live view = **MJPEG** (`multipart/x-mixed-replace`) now; WebRTC is a later
  follow-up. Status/control push = WebSocket.
- Per-camera Picamera2 stream layout: `main` (YUV420, full-res) for stills +
  H.264 recording; `lores` (downscaled) for always-on MJPEG via the hardware
  `MJPEGEncoder`. This keeps live view and recording/photo independent. Video
  records raw H.264 then **remuxes to `.mp4`** via `ffmpeg`
  (`/usr/bin/ffmpeg`, `-c copy`); falls back to `.h264` if ffmpeg is absent. The
  app role installs the `ffmpeg` package (Lite images such as the Zero 2 W lack it).
- **`create_video_configuration` must be called with `raw=None`.** picamera2
  defaults to adding a `raw` stream, and a `main`+`lores`+`raw` config aborts
  the vc4 pipeline (`stl_vector.h operator[]` assertion, SIGABRT, on
  Pi 3/4/Zero 2W — verified on `raspberrypi-zero-2w-1`); the live path never
  uses raw (JPEG comes from `main`, MJPEG from `lores`).
- Capabilities are read via `Picamera2.sensor_modes`, which **reconfigures the
  camera internally** and raises if the camera is running — the full read runs on
  the worker executor under the camera lock and caches its result. While the
  camera **is** started, exposure/gain bounds are read from `camera_controls`
  (valid at runtime) and merged onto the static per-model catalog, so clients get
  real per-sensor bounds instead of the approximations even after the camera
  starts (the frontend starts the stream before/concurrently with the
  capabilities request).
- Live view uses a **persistent MJPEG encoder** + **one feed thread for the
  worker's lifetime** that fans frames out to per-client subscriber queues (the
  stream is never torn down on control changes). Encoder teardown only clears the
  output; do **not** recreate the feed thread per reconfigure — that leaked one
  thread per control change (every manual shutter/ISO update reconfigures via
  `FrameDurationLimits`). `set_controls` applies at **runtime** (no reconfigure);
  only `configure_mode` (mode change) and `set_flip` reconfigure (aborting the
  in-flight frame).
- **Any reconfigure auto-finalizes an active recording** (`configure_mode` is the
  single choke point): the H.264 encoder is stopped under the camera lock and the
  raw path is remuxed **off-lock** — asynchronously for a reconfigure, synchronously
  for `stop_recording`/shutdown (which must report the final path). Never drop the
  raw path in teardown: before this, any mode/flip/controls change silently lost
  the recording (`stop_recording` returned `None` and the file was never remuxed).
  ffmpeg must not run while holding the camera lock — that froze live-view fan-out
  and every control op on that camera.
- MQTT (paho-mqtt) publishes operation events, heartbeat/status, and metrics to an
  external broker. Use `connect_async()` + `loop_start()` (not a synchronous
  `connect()`): a broker that is down at startup must not permanently disable
  telemetry — paho's network loop retries with the configured backoff.
- OTel exports OTLP (metrics + traces + correlated logs) to the k3s observability
  stack; the endpoint is configurable. NOTE: the cluster collector is
  `otel-collector.observability.svc` (cluster-internal) — the external Pi needs a
  reachable endpoint (Gateway/NodePort), not a `*.svc` name.

## Camera controls & hardware limits (hard-won — do not re-derive)
- **IMX462-specific ranges.** The ~115 s native exposure and ISO 100–3200 figures
  below apply to the IMX290/IMX462 only; other sensors (e.g. the Camera Module 3
  IMX708) expose their own bounds, read from libcamera via `/api/cameras/{id}/capabilities`.
- **Native exposure range up to ~115 s** — the IMX290/IMX462 24-bit `VMAX`
  register plus adjustable `HMAX` lets libcamera expose a single-frame exposure
  of ~115 s (verified: `ExposureTime` control max ≈ 115686258 µs at 1080p). The
  UI's 1–30 s shutter ladder is captured natively; no software stacking needed.
- **`set_controls` changes lag ~10 in-flight frames** — libcamera applies runtime
  control changes only after the buffered requests drain; at long exposures
  (e.g. 30 s/frame) that is *minutes*, so `capture_snapshot` applies the exposure
  via a **reconfigure** (`configure_mode` bakes controls into the config, applied
  on the first frame). The UI's manual-exposure changes still use runtime
  `set_controls` (fine at 60 fps, ~160 ms lag).
- **ISO = gain × 100** (`AnalogueGain` 1.0–31.6 → ISO 100–3200). `AnalogueGain`
  min is 1.0, so ISO < 100 (e.g. 50) is not achievable.
- Shutter and ISO use **0.3 EV (1/3-stop) ladders**; an **anti-flicker** selector
  (Off / 50 Hz / 60 Hz) filters the shutter list to mains-safe speeds (multiples
  of 1/100 s for 50 Hz, 1/120 s for 60 Hz) AND sets the real
  `AeFlickerPeriod` control (0 / 10000 / 8333 µs).
- **Native auto-exposure** (opt-in, `native_auto_exposure`, off by default; logic in
  `camera/native_ae.py`, pilot in `docs/native-auto-exposure-pilot.md`). Facts read from
  the Raspberry Pi libcamera sources (0.5.2 and 0.7.2, same on vc4 and pisp):
  - The upper `FrameDurationLimits` entry caps AE's shutter. **No control caps the gain**;
    AE's own ceilings are in the tuning file's exposure mode (imx290: 60 ms, gain 8), so AE
    alone can never do long exposures.
  - Do not use `AeExposureMode` as a shutter cap: imx290's `short` allows 120 ms.
  - `AeFlickerPeriod` does nothing unless `AeFlickerMode` is 1 (manual).
  - libcamera keeps its AE state across a reconfigure: leaving a manual exposure needs an
    explicit `AeEnable: true`, dropping the key is not enough.
  - Before the first configure libcamera reports a placeholder `ExposureTime` maximum
    (66.7 ms on a real imx290; 115 s afterwards), so the limits are read again once the
    camera runs. Seen on `raspberrypi-zero-2w-1`, 2026-12-22.
  - Set `day_max_gain: 16.0` for the IMX708 **wide** in dim rooms (its tuning allows 16).
    With the default 8 it enters night before it has learned the scene and falls back to
    the tuning file's Lux calibration, which is too bright for `imx708_wide`: mean
    brightness 164 instead of 121 on `raspberrypi-5-2`, 2026-12-22.
  - `_native_ae_step` must never block on the camera lock (it would stall the AF-assist).
- White balance: `AwbEnable` toggle + `ColourTemperature` (Kelvin). `ColourGains`
  is ignored while AWB is on — always set `AwbEnable` alongside manual WB.
- `ExposureTime` must be paired with `FrameDurationLimits = (max(shutter, min_frame),
  max(shutter, min_frame))`, reset to `(min_frame, min_frame)` when Auto Exposure is
  re-enabled. `min_frame` is the active mode's minimum frame duration
  (see "Min frame duration is per-mode" above; 1/60 s only on 60 fps modes).
- **Single-frame capture mode** (`PUT /api/cameras/{id}/stream-mode`): switches
  between continuous MJPEG live view and an at-rest single-shot mode (MJPEG
  encoder torn down). `POST /api/cameras/{id}/snapshot` takes one still at the
  requested exposure and saves it to the gallery. The UI auto-enters single-frame
  mode when the selected shutter exceeds 2 s. **Entering continuous mode
  reconfigures the camera** so any pending exposure change (e.g. leaving a long
  single-frame exposure) applies immediately instead of lagging ~10 in-flight
  frames; the UI resets to auto exposure when the single-frame button is
  toggled off. Snapshot requests are clamped to the sensor's read bounds
  (server-side against cached capabilities, client-side against `capsBounds()`)
  and must be positive (`SnapshotRequest` field constraints).
- Vendor tuning file `innomakerpi5_imx290.json` is installed as
  `/usr/share/libcamera/ipa/rpi/pisp/imx290.json` (original backed up to
  `imx290.json.rpi-default`) to correct the IMX462 colour cast. The env var
  `LIBCAMERA_RPI_TUNING_FILE` is NOT honored by this libcamera build. The
  vendor tuning is **Pi 5 (pisp) specific**; on previous-gen pipelines (vc4,
  e.g. Pi 3/4/Zero 2W) the role detects the device model (not the IPA dir —
  both `pisp` and `vc4` dirs exist on every install) and keeps the stock
  `imx290.json` (no vendor colour fix there), restoring it if previously
  installed.
- Current settings (gain/exposure) are read back via `capture_metadata()` from a
  background poll thread and surfaced in the WebSocket status payload (skipped
  while recording). The read runs **outside** the camera lock (with a timeout) so
  a stalled sensor can never freeze the feed thread or control operations.
- **Autofocus is IMX708-only** (Camera Module 3 VCM); the IMX462/IMX290 and the
  other supported sensors have no actuator and report focus unsupported. Support
  is detected at runtime from `camera_controls` (`AfMode`/`AfTrigger` →
  `supports_autofocus`, `LensPosition` → `supports_manual_focus` + dioptre bounds)
  with an `imx708` static fallback. Focus mode defaults to single (`AfMode=Auto`)
  on start. `AfMode`/`LensPosition`/`AfRange`/`AfSpeed` are persistent controls
  re-baked by `configure_mode`, but **`AfTrigger` is a transient command and must
  never be stored/re-baked** (a reconfigure would otherwise start a spurious focus
  cycle). Periodic refocus is a runtime-only API interval, driven by the settings
  poll and skipped for slow frames (a stored frame > 1 s). An explicit
  `POST /focus/trigger` always works: in a long-exposure/manual state it runs an
  **AF-assist** (temporarily auto exposure at the mode frame rate, sweep, lock
  focus at the achieved position, restore exposure); `assist:false` opts out and
  a capture/recording in progress is rejected (409). An explicit trigger
  **preserves the pre-trigger mode** (manual re-locks at the achieved position,
  continuous resumes), and **manual disables periodic refocus** so a lock is
  never overridden. When a stored frame > 1 s pauses the metadata poll, report
  `af_state:null` + `focus_stale:true` (never a stale `failed`). The 2 s status
  broadcast must NOT overwrite focus-mode/range/interval/lens UI controls — they
  sync only from `GET /focus` and explicit responses (a stale broadcast reverting
  the dropdown to `auto` made "manual fall back to AF"). Endpoints: `GET /focus`,
  `POST /focus/trigger` (optional wait), `PUT /focus`; `LensPosition` in dioptres
  (0 = infinity).

## Configuration & secrets
- **Per-host observability identity:** every Pi sets `OTEL_RESOURCE_ATTRIBUTES`
  (`host.name=<fqdn>,service.instance.id=<fqdn>`) under `imx462_env` (the
  configurator derives it from the hostname). `service.name` stays
  `imx462-rpi-controller` on all hosts (the Grafana dashboard queries it); the
  per-host split shows as Prometheus `instance` and Loki `host_name`.
  `node_exporter` (:9100) on every Pi is scraped by the observability
  collector job `imx462-rpi` (krysdom-api chart).
- **App only:** the Ansible playbook deploys the controller (overlay, packages
  it needs, venv, config, unit). Never add host-level firewall, sshd or
  OS-wide policy tasks here; those are owned by the separate infrastructure
  repo, so two repos never write the same host files.
- Non-secret values → `config.yaml`. Secrets → local `.env` (git-ignored).
- Every configurable file must have a committed template/example
  (`config.example.yaml`, `.env.example`, Ansible inventory/host_vars examples,
  systemd unit template). Add a template whenever you add a config key.
- Captured media lives in `capture.output_dir` (`/var/lib/imx462-controller/media`
  by default) and is exposed via `/api/assets` (list / download / delete, with
  filename+kind+size+modified metadata, traversal-safe).
- For a fresh Pi, generate the local (git-ignored) Ansible inventory + host_vars
  with `python3 scripts/configure.py` (interactive, masked secrets; JSON answers
  file + `--yes` for scripting).
- License: Apache-2.0 (see LICENSE). Never commit secrets, `config.yaml`,
  `.env`, `ansible/inventory.ini`, or `ansible/host_vars/*` (except `*.example.yml`).

## Commands
- Setup configurator: `python3 scripts/configure.py`
  (stdlib-only; writes git-ignored `ansible/inventory.ini` +
  `ansible/host_vars/<hostname>.yml`; run on the deploy machine before Ansible).
- Deploy: `ansible-playbook -i ansible/inventory.ini ansible/playbook.yml` (SSH by
  IP, keys pre-exchanged). **The home Pis** accept only OpenBao SSH certificates
  for `admin` (sudo) since 2026-12-16: set `ansible_user=admin` in your
  `inventory.ini` and sign a certificate first (ansible-playbooks `README.md`,
  "Workstation login for IoT runs"). To ship only app code, without the apt
  upgrades and boot files: `--start-at-task "Sync application source"`, one Pi at
  a time with `--limit`. Inventory/host_vars are git-ignored; use the `*.example`
  files as templates.
- **Pause cat-watcher's auto power-cycling before anything that reboots a Pi or
  touches its firmware, bootloader or SD card.** cat-watcher (krysdom-api)
  power-cycles a camera's Tuya socket when its snapshots stop, so a reboot that
  takes more than a few minutes gets the power cut (it interrupted the Pi 5
  bootloader update above). On the cat-watcher **Devices** page press
  *Pause 30 min* on the Pi's socket (or `POST /api/power/<id>/pause` with
  `{"minutes": 30}`; ids `u15` = raspberrypi-5-1, `u12` = raspberrypi-zero-2w-2);
  it expires by itself. Procedure and incident notes: cat-watcher
  `TROUBLESHOOTING.md` APP-06.
- Frontend design: use the `ui-ux-pro-max` skill; run its search scripts with
  `python3 ~/.agents/skills/ui-ux-pro-max/scripts/search.py ...` (user-global
  skill, not in this repo; see the skill).

## Version and OTA updates (krysdom-api#2630)
- `GET /api/version`, the metric `imx462.build.info` and the OTel resource
  `service.version` name the running build and commit. `build` 0 = the factory
  copy (installed by Ansible).
- **Releases** (iot-registry app `imx462-controller`) hold only
  `src/imx462_controller/`. `ota/imx462_ota.py` runs them through `PYTHONPATH` on
  top of the Ansible venv. `config.yaml`, `.env`, overlays, dependencies, the unit
  and the updater itself never ship in one: change those with Ansible.
- **No timer, on purpose** (decision Kamil, 2026-12-29): a Pi updates only when
  somebody starts `imx462-ota.service` (iot-registry "Check for update"). It takes
  the newest release, restarts the app and keeps the build only if every camera
  that delivered a picture before does so again within 3 minutes; otherwise the
  previous build returns and the bad one is not tried again.
- **Publish** (only when asked, only merged code):
  `python3 tools/ota_publish.py --notes "…"` (dry run), then `--upload`.
- **A dependency change in `pyproject.toml`** changes the release fingerprint; the
  Pis refuse it until Ansible has rebuilt their venv.
- **An Ansible deploy returns the Pi to the factory copy** (`imx462_ota.py reset`),
  so publish the same commit afterwards if the Pis should follow releases again.
  Otherwise the next check installs the newest, possibly older, release.
- New file types in the package must be added to `PATH_RE` (updater, by Ansible
  first) and `SHIPPED` (publisher); a test guards this.
- On a Pi: `sudo python3 /opt/imx462-ota/imx462_ota.py status`,
  `journalctl -u imx462-ota`.

## Development workflow
- All work is planned via OpenSpec (`spec-driven`): propose → specs → design → tasks,
  then apply. Start changes with `/openspec-propose`, implement with
  `/openspec-apply-change`, finalize with `/openspec-archive-change`.
- The OpenSpec 2.x skills (`openspec`, `openspec-propose`, `-explore`,
  `-apply-change`, `-update-change`, `-sync-specs`, `-archive-change`) are
  generated for Claude Code into `.agents/skills/` (linked from
  `.claude/skills/`). They need OpenSpec CLI >= 2.4.1 (Node >= 22.20); regenerate with `openspec update`,
  never edit by hand.
