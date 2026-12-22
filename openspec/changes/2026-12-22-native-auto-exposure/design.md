## Context

Tracked in krysdom-api #2469. Verified by reading the Raspberry Pi libcamera sources
(`raspberrypi/libcamera` tags `v0.5.2+rpt20250903` and `v0.7.2+rpt20260817`) and
picamera2 `v0.3.31`. vc4 (Pi 3/4/Zero 2 W) and pisp (Pi 5) share the control handling
(`src/ipa/rpi/common/ipa_base.cpp`) and the AE algorithm
(`controller/rpi/agc_channel.cpp`), so the controls behave the same on both.

| Need | Control | Finding |
|---|---|---|
| Run AE | `AeEnable` | Both versions. Since 0.5 it is a wrapper: `Camera::patchControlList` turns it into `ExposureTimeMode` + `AnalogueGainMode` |
| Cap the shutter | `FrameDurationLimits` (max) | Works. `applyFrameDurations()` passes the longest shutter that fits to `agc->setMaxExposureTime()`. It cannot go below the mode's own frame time |
| Cap the gain | none | **No such control.** `AnalogueGain` only fixes the gain. AE's ceiling is the last `gain` entry of the tuning file's exposure mode: 8 (imx290), 16 (imx708), 6 on vc4 / 8 on pisp (imx415) |
| `AeExposureMode` | not used | Profiles differ per file: imx290 `short` goes up to 120 ms, longer than `normal`; imx415 on vc4 has no `long` |
| Brightness trim | `ExposureValue` | -8..8 EV, both versions, only while AE is on |
| Anti-flicker | `AeFlickerMode` + `AeFlickerPeriod` | The period is ignored unless the mode is `FlickerManual` (1). AE only applies it when shutter and gain are both automatic |
| Light level | `Lux` metadata | Both versions, every tuning file has `rpi.lux`. 0.5 derives it from the histogram mean, 0.7 from the full-image statistics and mode sensitivity |

AE also cannot do the night: `computeTargetExposure()` limits the shutter to the
tuning file's exposure mode (60-120 ms), whatever `FrameDurationLimits` allows.

## Goals / Non-Goals

**Goals:** react within about 1-2 s by day; no restart for ordinary changes; exact
shutter and gain limits in steady state; testable without hardware.

**Non-Goals:** changing the external (`/controls`) path; a web UI for the mode;
persisting runtime changes; exposures over 1 s (use the external mode).

## Decisions

1. **Day = libcamera AE, night = manual shutter and gain.** The gain limit is the
   hand-over signal: AE prefers shutter over gain at the top of its range, so gain at
   the limit means the day range is used up. The gain can therefore exceed a limit
   that is set below AE's own ceiling, for the 0.6 s dwell only.
   *Alternative:* long manual shutter with automatic gain. Smooth, but AE then still
   needs 5-10 slow frames to react to a light, and the gain stays limited to 6-8 on
   the IMX290/IMX415.
   *Alternative:* a custom tuning file with other gain limits. Rejected: per sensor,
   per platform, and `AGENTS.md` records that `LIBCAMERA_RPI_TUNING_FILE` is ignored.
2. **Night exposure comes from `Lux`, not from pictures.** `Lux` is brightness divided
   by the frame's real shutter and gain, so `shutter * gain * lux` is constant for a
   correct exposure. The target is not a feedback step, so in-flight frames cannot
   make it overshoot. The constant is learned while AE is in range and starts from the
   tuning file (`rpi.lux` reference values and `y_target`).
3. **Restarts are the exception.** Runtime controls lag ~10 frames: 0.3 s by day, but
   5 s at a 500 ms shutter. Only a picture that is at least 1 EV too bright while the
   shutter is over 100 ms triggers a reconfigure, at most once a minute. Entering the
   night, dusk and dawn use runtime controls.
4. **Hysteresis.** Enter night after 0.6 s at the gain limit; leave when the day range
   would do with 0.7 EV to spare for 2 s. After leaving, AE gets 2 s to converge. At
   the hand-over the constant is raised to what AE evidently needs, so a stale
   calibration cannot bounce the camera back.
5. **Night shutter is limited to 1 s, 500 ms by default.** Longer frames would pause the
   metadata poll and make a light change invisible for seconds.
6. **One owner.** While the mode is on, exposure writes get a 409. This also protects a
   pilot from a cat-watcher that does not know the mode yet.
7. **The step never waits for the camera lock.** The AF assist holds it for seconds and
   needs the metadata thread to see the focus result. The assist itself is unchanged: it
   saves and restores the stored controls, which include the night exposure.

## Risks / Trade-offs

- `Lux` is used relative to itself, but noise and black level could bias it in a very
  dark room. → Measured in the pilot; EV trim is available.
- libcamera's AE raises dim scenes with bright spots above the plain target
  (`constraint_modes`), the night loop does not. → The night may look slightly darker.
- Night limits (500 ms x 16) are below today's worst case (1.7 s and more). → Very dark
  rooms may be darker than now; `night_max_*` can be raised to 1 s and the sensor's gain.
- A mode slower than 30 fps cannot honour a 33 ms cap. → The API reports the effective
  limits.
- State changes pause during a recording (a reconfigure would end it).
