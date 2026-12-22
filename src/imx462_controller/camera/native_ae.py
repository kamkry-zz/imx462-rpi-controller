"""Opt-in native auto-exposure: libcamera's AE by day, a long-exposure loop by night.

Pure decision logic (no camera, no threads, no clock), so mode changes, limits
and the night hand-over are testable without hardware. ``CameraWorker`` feeds it
one metadata sample at a time and applies the returned controls.

Day: libcamera's AE runs per frame. The shutter is capped by the upper
``FrameDurationLimits`` entry. libcamera has **no control that caps the gain**,
so reaching the gain limit is the signal to hand over to the night loop.

Night: manual shutter and gain, so both limits are exact. The exposure comes from
the ``Lux`` metadata: libcamera derives it from the image brightness divided by
the frame's real shutter and gain, so ``shutter * gain * lux`` is constant for a
correctly exposed picture. That constant is learned while AE is in range.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from ..config import NativeAutoExposureConfig

STATE_DAY = "day"
STATE_NIGHT = "night"

# Controls owned by the native mode; clients may not write them while it is on.
EXPOSURE_CONTROLS = frozenset(
    {
        "AeEnable",
        "ExposureTime",
        "ExposureTimeMode",
        "AnalogueGain",
        "AnalogueGainMode",
        "FrameDurationLimits",
        "FrameRate",
    }
)
REQUIRED_CONTROLS = frozenset({"AeEnable", "ExposureTime", "AnalogueGain", "FrameDurationLimits"})

FLICKER_OFF = 0  # libcamera AeFlickerMode values
FLICKER_MANUAL = 1

# The sensor quantises gain (0.3 dB steps, ~3.5 %), so "at the limit" is a bit below it.
GAIN_AT_LIMIT = 0.97
ENTER_NIGHT_S = 0.6
EXIT_NIGHT_S = 2.0
# After a night AE starts from the long exposure and sits at its limits until it
# has converged; that must not read as "still dark".
DAY_SETTLE_S = 2.0
# Leave the night only when the day limits would do with this much to spare (0.7 EV).
EXIT_MARGIN = 0.6
# Night changes smaller than this (EV) are ignored; larger ones need two samples.
DEADBAND_EV = 0.25
CONFIRM_SAMPLES = 2
# Runtime controls lag ~10 in-flight frames. Above this frame time that is over a
# second, so a clearly too bright picture is worth one camera restart...
SLOW_FRAME_US = 100_000
FAST_RATIO = 2.0
# ...but never more often than this.
RESTART_INTERVAL_S = 60.0
# This far above the target the picture is clipping and Lux is only a lower
# bound: let AE find the exposure instead of trusting the estimate.
CLIPPED_RATIO = 3.0
# Samples further apart than this (recording, autofocus assist) are not consecutive.
STALE_SAMPLE_S = 3.0
STABLE_CHANGE = 0.05
LEARN_RATE = 0.3
MIN_LUX = 1e-6  # Lux is 0 in complete darkness


@dataclass(frozen=True)
class AeTuning:
    """What libcamera's AE can reach on its own, from the sensor's tuning file."""

    max_gain: float
    max_exposure_us: float
    lux_product: float  # shutter (us) * gain * lux of a correctly exposed picture


@dataclass(frozen=True)
class AeBounds:
    """Limits of the running sensor mode."""

    min_frame_us: int
    gain_min: float
    gain_max: float
    exposure_max_us: int
    optional_controls: frozenset[str] = frozenset()
    tuning: AeTuning | None = None


@dataclass(frozen=True)
class AeDecision:
    """Controls to apply; ``restart`` asks for a reconfigure instead of runtime controls."""

    state: str
    controls: dict[str, Any]
    restart: bool = False


def parse_tuning(tuning: dict[str, Any]) -> AeTuning:
    """Extract AE ceilings and the Lux calibration from a libcamera tuning file.

    Raises ``KeyError``/``IndexError``/``TypeError``/... on an unexpected layout.
    """
    algorithms = {name: params for entry in tuning["algorithms"] for name, params in entry.items()}
    agc = algorithms["rpi.agc"]
    channel = agc["channels"][0] if "channels" in agc else agc
    profile = channel["exposure_modes"]["normal"]
    lux = algorithms["rpi.lux"]
    target = float(channel["y_target"][1])  # the target at the dark end of the curve
    return AeTuning(
        max_gain=float(profile["gain"][-1]),
        max_exposure_us=float(profile["shutter"][-1]),
        lux_product=float(lux["reference_shutter_speed"])
        * float(lux["reference_gain"])
        * float(lux["reference_lux"])
        * target
        * 65536.0
        / float(lux["reference_Y"]),
    )


class NativeAutoExposure:
    """Day/night exposure state machine for one camera."""

    def __init__(self, config: NativeAutoExposureConfig, bounds: AeBounds) -> None:
        self.config = config
        self._last_restart: float | None = None
        self._restarts = 0
        self._transitions = 0
        self._calibration = "none"
        self._lux: float | None = None
        self.rebase(bounds)

    # -- limits ---------------------------------------------------------------

    def rebase(self, bounds: AeBounds) -> None:
        """Adopt a new sensor mode's bounds and start again from the day state."""
        cfg = self.config
        tuning = bounds.tuning
        self._bounds = bounds
        # libcamera cannot cap the shutter below the mode's own frame time.
        self._day_frame_us = max(cfg.day_max_exposure_us, bounds.min_frame_us)
        self._day_exposure_us = self._day_frame_us
        self._day_gain = min(cfg.day_max_gain, bounds.gain_max)
        if tuning is not None:
            self._day_exposure_us = int(min(self._day_exposure_us, tuning.max_exposure_us))
            self._day_gain = min(self._day_gain, tuning.max_gain)
        self._night_exposure_us = max(
            self._day_exposure_us, min(cfg.night_max_exposure_us, bounds.exposure_max_us)
        )
        self._night_gain = max(self._day_gain, min(cfg.night_max_gain, bounds.gain_max))
        if self._calibration != "learned":
            self._calibration = "none" if tuning is None else "tuning"
            # EV compensation scales the exposure target, so it applies here too.
            self._lux_product = (
                0.0 if tuning is None else tuning.lux_product * 2.0**cfg.exposure_value
            )
        self._state = STATE_DAY
        self._exposure_us, self._gain = self._allocate(0.0)
        self._last_sample: float | None = None
        self._settle_until: float | None = None
        self._clear_pending()

    def _clear_pending(self) -> None:
        self._since: float | None = None
        self._last_product: float | None = None
        self._fast_count = 0
        self._step_count = 0
        self._step_brighter = False

    def _allocate(self, product: float) -> tuple[int, float]:
        """Split ``shutter * gain``: shutter up to its night limit, then more gain."""
        exposure = product / self._day_gain
        exposure = int(max(self._day_exposure_us, min(exposure, self._night_exposure_us)))
        period = self.config.flicker_period_us
        if period and exposure >= period:
            exposure -= exposure % period
        gain = max(self._bounds.gain_min, min(product / exposure, self._night_gain))
        return exposure, gain

    # -- outputs --------------------------------------------------------------

    @property
    def state(self) -> str:
        return self._state

    def controls(self) -> dict[str, Any]:
        """The full control set for the current state."""
        if self._state == STATE_NIGHT:
            frame = max(self._exposure_us, self._bounds.min_frame_us)
            return {
                "AeEnable": False,
                "ExposureTime": self._exposure_us,
                "AnalogueGain": self._gain,
                "FrameDurationLimits": (frame, frame),
            }
        controls: dict[str, Any] = {
            "AeEnable": True,
            "FrameDurationLimits": (self._bounds.min_frame_us, self._day_frame_us),
        }
        optional = self._bounds.optional_controls
        if "ExposureValue" in optional:
            controls["ExposureValue"] = self.config.exposure_value
        if "AeFlickerMode" in optional and "AeFlickerPeriod" in optional:
            # AeFlickerPeriod has no effect unless the mode is "manual".
            period = self.config.flicker_period_us
            controls["AeFlickerMode"] = FLICKER_MANUAL if period else FLICKER_OFF
            if period:
                controls["AeFlickerPeriod"] = period
        return controls

    def describe(self) -> dict[str, Any]:
        """State, effective limits and counters for the API."""
        return {
            "state": self._state,
            "lux": self._lux,
            # Where the night exposure target comes from. "none": no tuning file and
            # never well exposed so far, so the night stays near the day limits.
            "calibration": self._calibration,
            "effective": {
                "day_max_exposure_us": self._day_exposure_us,
                "day_max_gain": self._day_gain,
                "night_max_exposure_us": self._night_exposure_us,
                "night_max_gain": self._night_gain,
            },
            "transitions": self._transitions,
            "restarts": self._restarts,
        }

    # -- decisions ------------------------------------------------------------

    def observe(self, metadata: dict[str, Any], now: float) -> AeDecision | None:
        """Feed one frame's metadata; returns the change to apply, if any."""
        if self._last_sample is not None and now - self._last_sample > STALE_SAMPLE_S:
            self._clear_pending()
        self._last_sample = now
        exposure = float(metadata.get("ExposureTime") or 0.0)
        gain = float(metadata.get("AnalogueGain") or 0.0)
        lux = metadata.get("Lux")
        if lux is None or not math.isfinite(lux) or exposure <= 0 or gain <= 0:
            # Without a light estimate the camera stays where it is.
            self._lux = None
            return None
        self._lux = float(lux)
        lux = max(self._lux, MIN_LUX)
        if self._state == STATE_DAY:
            product = exposure * gain * max(1.0, float(metadata.get("DigitalGain") or 1.0))
            return self._observe_day(product, gain, lux, now)
        return self._observe_night(lux, now)

    def _observe_day(self, product: float, gain: float, lux: float, now: float) -> AeDecision | None:
        if gain < GAIN_AT_LIMIT * self._day_gain:
            self._since = None
            self._learn(product, lux)
            return None
        self._last_product = None
        if self._settle_until is not None and now < self._settle_until:
            return None
        if self._since is None:
            self._since = now
        if now - self._since < ENTER_NIGHT_S:
            return None
        # AE at its limit needs at least the current exposure. Using that as a
        # floor keeps a stale calibration from bouncing straight back to day.
        self._lux_product = max(self._lux_product, product * lux)
        return self._enter_night(self._lux_product / lux)

    def _learn(self, product: float, lux: float) -> None:
        """Track the well-exposed ``shutter * gain * lux`` while AE is settled."""
        previous, self._last_product = self._last_product, product
        if previous is None or abs(product / previous - 1.0) > STABLE_CHANGE:
            return
        sample = product * lux
        if self._calibration == "learned":
            sample = (1.0 - LEARN_RATE) * self._lux_product + LEARN_RATE * sample
        self._lux_product = sample
        self._calibration = "learned"

    def _observe_night(self, lux: float, now: float) -> AeDecision | None:
        needed = self._lux_product / lux
        max_exposure, max_gain = self._allocate(math.inf)
        excess = self._exposure_us * self._gain / min(needed, max_exposure * max_gain)
        day_is_enough = needed <= EXIT_MARGIN * self._day_exposure_us * self._day_gain
        slow = self._exposure_us > SLOW_FRAME_US

        if slow and excess >= FAST_RATIO:
            # A light was switched on during a long exposure.
            self._fast_count += 1
            if self._fast_count < CONFIRM_SAMPLES:
                return None
            restart = self._restart_allowed(now)
            if restart and (day_is_enough or excess >= CLIPPED_RATIO):
                return self._enter_day(now, restart=True)
            return self._step_night(needed, now, restart=restart)
        self._fast_count = 0

        if not day_is_enough:
            self._since = None
        elif self._since is None:
            self._since = now
        elif now - self._since >= EXIT_NIGHT_S:
            return self._enter_day(now, restart=slow and self._restart_allowed(now))

        if abs(math.log2(excess)) < DEADBAND_EV:
            self._step_count = 0
            return None
        brighter = excess > 1.0
        self._step_count = self._step_count + 1 if brighter == self._step_brighter else 1
        self._step_brighter = brighter
        if self._step_count < CONFIRM_SAMPLES:
            return None
        return self._step_night(needed, now, restart=False)

    def _restart_allowed(self, now: float) -> bool:
        return self._last_restart is None or now - self._last_restart >= RESTART_INTERVAL_S

    def _enter_night(self, product: float) -> AeDecision:
        self._clear_pending()
        self._state = STATE_NIGHT
        self._transitions += 1
        self._exposure_us, self._gain = self._allocate(product)
        return AeDecision(self._state, self.controls())

    def _enter_day(self, now: float, *, restart: bool) -> AeDecision:
        self._clear_pending()
        self._state = STATE_DAY
        self._settle_until = now + DAY_SETTLE_S
        self._transitions += 1
        return self._decide(now, restart)

    def _step_night(self, product: float, now: float, *, restart: bool) -> AeDecision | None:
        self._fast_count = 0
        self._step_count = 0
        current = (self._exposure_us, self._gain)
        self._exposure_us, self._gain = self._allocate(product)
        if (self._exposure_us, self._gain) == current:
            return None  # already at a limit
        return self._decide(now, restart)

    def _decide(self, now: float, restart: bool) -> AeDecision:
        if restart:
            self._last_restart = now
            self._restarts += 1
        return AeDecision(self._state, self.controls(), restart)
