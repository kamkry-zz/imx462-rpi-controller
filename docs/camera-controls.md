# Camera controls and hardware limits (hard-won, do not re-derive)

Read before changing exposure, gain, white balance, snapshot, autofocus or auto-exposure code.
Components and concurrency: [architecture.md](architecture.md).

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
  `camera/native_ae.py`, pilot in `docs/native-auto-exposure-pilot.md`).
  **Off on every Pi since 2026-12-24** (owner decision, krysdom-api #2559:
  cat-watcher owns exposure); do not enable it without asking Kamil. Facts read from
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
  (see "Min frame duration is per-mode" in `docs/hardware.md`; 1/60 s only on 60 fps modes).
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
