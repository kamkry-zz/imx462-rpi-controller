"""Native auto-exposure: limits, mode changes and the night hand-over, no hardware.

``Scene`` is a small closed-loop model of libcamera's AE (raspberrypi/libcamera
``agc_channel.cpp``): 20 % of the error per frame, shutter before gain, limits
from the tuning file and ``FrameDurationLimits``, control changes that lag the
in-flight frames, and a ``Lux`` estimate that saturates with the picture.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_camera_service import AutofocusPicamera2, FakePicamera2, _focus_worker

from imx462_controller.api.app import create_app
from imx462_controller.camera.native_ae import (
    RESTART_INTERVAL_S,
    AeBounds,
    AeDecision,
    AeTuning,
    NativeAutoExposure,
    parse_tuning,
)
from imx462_controller.camera.service import CameraMode, CameraWorker
from imx462_controller.config import (
    AppConfig,
    CameraConfig,
    CaptureConfig,
    NativeAutoExposureConfig,
    Secrets,
    load_config,
)

TARGET_Y = 0.16
LUX_PRODUCT = 4.93e6  # imx290: 6813 us * 1.0 * 890 lux * 0.16 * 65536 / 12900
MODE_60 = CameraMode(width=1920, height=1080, bit_depth=12, framerate=60)
MODE_15 = CameraMode(width=1920, height=1080, bit_depth=12, framerate=15)
IN_FLIGHT = 8
RESTART_S = 0.4


def _bounds(**overrides):
    values = {
        "min_frame_us": 16_667,
        "gain_min": 1.0,
        "gain_max": 31.6,
        "exposure_max_us": 115_000_000,
        "optional_controls": frozenset({"ExposureValue", "AeFlickerMode", "AeFlickerPeriod"}),
        "tuning": AeTuning(max_gain=8.0, max_exposure_us=60_000, lux_product=LUX_PRODUCT),
    }
    return AeBounds(**{**values, **overrides})


def _native(bounds=None, **config):
    return NativeAutoExposure(NativeAutoExposureConfig(enabled=True, **config), bounds or _bounds())


class Scene:
    def __init__(self, ae: NativeAutoExposure, lux: float) -> None:
        self.ae = ae
        self.lux = lux
        self.now = 0.0
        self.exposure, self.gain = 20_000.0, 1.0
        self.total = self.exposure * self.gain
        self.active = ae.controls()
        self.queue: list[dict] = []
        self.decisions: list[tuple[float, AeDecision]] = []
        self.next_sample = 0.0
        self.reported_lux = lux

    @property
    def brightness(self) -> float:
        """Mean picture level; 1.0 is fully clipped, ``TARGET_Y`` is well exposed."""
        return min(1.0, self.lux * self.exposure * self.gain * TARGET_Y / LUX_PRODUCT)

    def _expose(self) -> None:
        if self.queue:
            self.active = {**self.active, **self.queue.pop(0)}
        if self.active["AeEnable"]:
            limit = min(60_000, self.active["FrameDurationLimits"][1])
            target = min(self.exposure * self.gain * TARGET_Y / self.brightness, limit * 8.0)
            self.total = min(self.total, limit * 8.0)
            self.total += 0.2 * (target - self.total)
            self.exposure = min(self.total, limit)
            self.gain = max(1.0, self.total / self.exposure)
        else:
            self.exposure = float(self.active["ExposureTime"])
            self.gain = self.active["AnalogueGain"]
            self.total = self.exposure * self.gain

    def run(self, seconds: float) -> None:
        end = self.now + seconds
        while self.now < end:
            self.now += max(self.exposure, self.active["FrameDurationLimits"][0]) / 1e6
            # libcamera reports the Lux of the previously processed frame.
            lux, self.reported_lux = self.reported_lux, (
                self.brightness / TARGET_Y * LUX_PRODUCT / (self.exposure * self.gain)
            )
            metadata = {"ExposureTime": self.exposure, "AnalogueGain": self.gain, "Lux": lux}
            self._expose()
            if self.now < self.next_sample:
                continue
            self.next_sample = self.now + 0.2
            decision = self.ae.observe(metadata, self.now)
            if decision is None:
                continue
            self.decisions.append((self.now, decision))
            if decision.restart:
                self.queue = []
                self.active = {**self.active, **decision.controls}
                self.now += RESTART_S
                self._expose()
            else:
                self.queue += [{}] * (IN_FLIGHT - len(self.queue)) + [decision.controls]

    def seconds_until_exposed(self, timeout: float = 30.0) -> float:
        """Time until the picture stays within 0.5 EV of the target for a second."""
        start, good_since = self.now, None
        while self.now - start < timeout:
            self.run(0.01)
            if 0.7 < self.brightness / TARGET_Y < 1.42:
                good_since = self.now if good_since is None else good_since
                if self.now - good_since >= 1.0:
                    return good_since - start
            else:
                good_since = None
        raise AssertionError("never well exposed")

    @property
    def restarts(self) -> int:
        return sum(decision.restart for _, decision in self.decisions)

    @property
    def states(self) -> list[str]:
        """States in order, without the steps inside one state."""
        states: list[str] = ["day"]
        for _, decision in self.decisions:
            if decision.state != states[-1]:
                states.append(decision.state)
        return states


# Light levels for the imx290 constant above: the day limits (33 ms x 8) reach
# down to ~18 lux, the night limits (500 ms x 16) to ~0.6 lux.
BRIGHT, DAY_DIM, DUSK, DARK = 400.0, 40.0, 8.0, 1.2


# -- closed-loop behaviour ----------------------------------------------------


def test_daylight_changes_need_no_control_change():
    scene = Scene(_native(), BRIGHT)
    scene.run(5)
    scene.lux = DAY_DIM
    assert scene.seconds_until_exposed() < 1.0
    scene.lux = BRIGHT
    assert scene.seconds_until_exposed() < 1.0
    assert scene.decisions == []  # libcamera did all of it


def test_night_handover_keeps_brightness_and_does_not_restart():
    scene = Scene(_native(), DAY_DIM)
    scene.run(5)
    scene.lux = DARK
    assert scene.seconds_until_exposed() < 3.0
    scene.run(60)
    assert scene.states == ["day", "night"]
    assert scene.restarts == 0
    assert scene.brightness == pytest.approx(TARGET_Y, rel=0.2)
    assert scene.exposure <= 500_000
    assert scene.gain <= 16.0


def test_light_switched_on_at_night_recovers_with_one_restart():
    scene = Scene(_native(), DAY_DIM)
    scene.run(5)
    scene.lux = DARK
    scene.run(60)
    assert scene.exposure > 400_000
    scene.lux = BRIGHT
    assert scene.seconds_until_exposed() < 4.0
    scene.run(60)
    assert scene.states == ["day", "night", "day"]
    assert scene.restarts == 1


def test_gradual_dawn_leaves_the_night_without_a_restart():
    scene = Scene(_native(), DAY_DIM)
    scene.run(5)
    scene.lux = DARK
    scene.run(30)
    while scene.lux < BRIGHT:
        scene.lux *= 1.02
        scene.run(2)
        assert 0.6 < scene.brightness / TARGET_Y < 1.7
    assert scene.states == ["day", "night", "day"]
    assert scene.restarts == 0


def test_light_hovering_at_the_boundary_does_not_flip_flop():
    scene = Scene(_native(), DAY_DIM)
    scene.run(5)
    for step in range(120):
        scene.lux = 18.0 * (1.2 if step % 2 else 0.85)  # +-0.25 EV around the day limit
        scene.run(5)
    assert scene.states == ["day", "night"]
    assert scene.restarts == 0


def test_flickering_light_cannot_restart_the_camera_repeatedly():
    scene = Scene(_native(), DAY_DIM)
    scene.run(5)
    for step in range(60):
        scene.lux = BRIGHT if step % 2 else DARK
        scene.run(5)
    times = [at for at, decision in scene.decisions if decision.restart]
    assert times
    assert all(b - a >= RESTART_INTERVAL_S for a, b in zip(times, times[1:]))


def test_brighter_but_still_dark_room_stays_in_the_night_state():
    scene = Scene(_native(), DAY_DIM)
    scene.run(5)
    scene.lux = DARK
    scene.run(30)
    scene.lux = DARK * 2.5
    scene.seconds_until_exposed()
    scene.run(30)
    assert scene.states == ["day", "night"]
    assert scene.brightness == pytest.approx(TARGET_Y, rel=0.2)


def test_starting_in_the_dark_uses_the_tuning_calibration():
    scene = Scene(_native(), DUSK)
    scene.run(20)
    assert scene.states == ["day", "night"]
    assert scene.brightness == pytest.approx(TARGET_Y, rel=0.2)
    assert scene.ae.describe()["calibration"] == "tuning"


def test_calibration_is_learned_by_day():
    scene = Scene(_native(_bounds(tuning=None), day_max_gain=8.0), DAY_DIM)
    assert scene.ae.describe()["calibration"] == "none"
    scene.run(5)
    assert scene.ae.describe()["calibration"] == "learned"
    scene.lux = DUSK
    scene.run(20)
    assert scene.brightness == pytest.approx(TARGET_Y, rel=0.2)


def test_complete_darkness_goes_to_the_night_limits():
    scene = Scene(_native(), DAY_DIM)
    scene.run(5)
    scene.lux = 1e-9
    scene.run(20)
    assert (scene.exposure, scene.gain) == (500_000, 16.0)
    assert scene.decisions[-1][0] < 15  # at the limit, no further control writes


def test_stale_calibration_does_not_bounce_between_states():
    # The tuning says far less light is needed than AE actually wants here.
    low = AeTuning(max_gain=8.0, max_exposure_us=60_000, lux_product=LUX_PRODUCT / 5)
    scene = Scene(_native(_bounds(tuning=low)), DUSK)
    scene.run(60)
    assert scene.states == ["day", "night"]


# -- limits and controls --------------------------------------------------------


def _sample(exposure=30_000, gain=2.0, lux=100.0, **extra):
    return {"ExposureTime": exposure, "AnalogueGain": gain, "Lux": lux, **extra}


def _at_night(ae, lux=DUSK):
    decision = None
    for i in range(6):
        decision = decision or ae.observe(_sample(33_333, ae.describe()["effective"]["day_max_gain"], lux), i * 0.2)
    assert decision is not None
    assert decision.state == "night"
    return decision


def test_day_controls_cap_the_shutter_with_frame_duration_limits():
    controls = _native(day_max_exposure_us=25_000, exposure_value=0.5).controls()
    assert controls == {
        "AeEnable": True,
        "FrameDurationLimits": (16_667, 25_000),
        "ExposureValue": 0.5,
        "AeFlickerMode": 0,
    }


def test_controls_that_libcamera_does_not_advertise_are_not_sent():
    controls = _native(_bounds(optional_controls=frozenset()), flicker_period_us=10_000).controls()
    assert set(controls) == {"AeEnable", "FrameDurationLimits"}


def test_anti_flicker_needs_the_manual_flicker_mode():
    ae = _native(flicker_period_us=10_000)
    assert ae.controls()["AeFlickerMode"] == 1
    assert ae.controls()["AeFlickerPeriod"] == 10_000
    assert _at_night(ae).controls["ExposureTime"] % 10_000 == 0


def test_slow_mode_raises_the_shutter_cap_to_its_frame_time():
    ae = _native(_bounds(min_frame_us=66_667))
    assert ae.controls()["FrameDurationLimits"] == (66_667, 66_667)
    # ...and the tuning file still ends AE's own shutter range at 60 ms.
    assert ae.describe()["effective"]["day_max_exposure_us"] == 60_000


def test_effective_limits_respect_sensor_and_tuning():
    tuning = AeTuning(max_gain=6.0, max_exposure_us=120_000, lux_product=LUX_PRODUCT)
    ae = _native(_bounds(gain_max=10.0, exposure_max_us=100_000, tuning=tuning), night_max_gain=40)
    assert ae.describe()["effective"] == {
        "day_max_exposure_us": 33_333,
        "day_max_gain": 6.0,
        "night_max_exposure_us": 100_000,
        "night_max_gain": 10.0,
    }


def test_night_uses_longer_shutter_before_more_gain():
    ae = _native()
    assert _at_night(ae, lux=10.0).controls["AnalogueGain"] == pytest.approx(8.0, rel=0.01)
    ae = _native()
    controls = _at_night(ae, lux=0.8).controls
    assert controls["ExposureTime"] == 500_000
    assert controls["FrameDurationLimits"] == (500_000, 500_000)
    assert 8.0 < controls["AnalogueGain"] <= 16.0


def test_night_limits_equal_to_day_give_a_strict_cap():
    ae = _native(night_max_exposure_us=1_000, night_max_gain=1.0)
    controls = _at_night(ae, lux=0.1).controls
    assert controls["ExposureTime"] == 33_333
    assert controls["AnalogueGain"] == 8.0


def test_short_gain_peak_does_not_enter_the_night():
    ae = _native()
    assert ae.observe(_sample(33_333, 8.0, 20.0), 0.0) is None
    assert ae.observe(_sample(33_333, 8.0, 20.0), 0.4) is None
    assert ae.observe(_sample(33_333, 5.0, 40.0), 0.6) is None
    assert ae.observe(_sample(33_333, 8.0, 20.0), 0.8) is None
    assert ae.state == "day"


def test_gap_between_samples_restarts_the_dwell():
    ae = _native()
    assert ae.observe(_sample(33_333, 8.0, 20.0), 0.0) is None
    assert ae.observe(_sample(33_333, 8.0, 20.0), 30.0) is None  # e.g. after a recording


@pytest.mark.parametrize("lux", [None, float("nan"), float("inf")])
def test_without_a_light_estimate_nothing_changes(lux):
    ae = _native()
    for i in range(20):
        assert ae.observe(_sample(33_333, 8.0, lux), i * 0.2) is None
    assert ae.describe()["lux"] is None
    json.dumps(ae.describe(), allow_nan=False)


def test_parse_tuning_reads_single_and_multi_channel_files():
    agc = {
        "exposure_modes": {"normal": {"shutter": [10, 60000], "gain": [1.0, 8.0]}},
        "y_target": [0, 0.16, 1000, 0.17],
    }
    lux = {
        "reference_shutter_speed": 6813,
        "reference_gain": 1.0,
        "reference_lux": 890,
        "reference_Y": 12900,
    }
    for section in (agc, {"channels": [agc, {}]}):
        parsed = parse_tuning({"algorithms": [{"rpi.lux": lux}, {"rpi.agc": section}]})
        assert (parsed.max_gain, parsed.max_exposure_us) == (8.0, 60_000)
        assert parsed.lux_product == pytest.approx(LUX_PRODUCT, rel=0.01)


def test_parse_tuning_reads_the_shipped_vendor_file():
    path = Path(__file__).parents[1] / "ansible/roles/app/files/innomakerpi5_imx290.json"
    parsed = parse_tuning(json.loads(path.read_text()))
    assert (parsed.max_gain, parsed.max_exposure_us) == (8.0, 66_666)


# -- worker -------------------------------------------------------------------


class NativePicamera2(FakePicamera2):
    def __init__(self, camera_num=None):
        super().__init__(camera_num)
        self.configure_count = 0
        self.camera_controls = {
            **self.camera_controls,
            "AeEnable": (False, True, True),
            "FrameDurationLimits": (16_666, 115_000_000, 33_333),
            "ExposureValue": (-8.0, 8.0, 0.0),
            "AeFlickerMode": (0, 1, 0),
            "AeFlickerPeriod": (100, 1_000_000, None),
        }
        self.metadata = _sample()
        self.camera_properties = {"Model": "imx290"}
        self.tuning_names = []

    def load_tuning_file(self, name):
        self.tuning_names.append(name)
        path = Path(__file__).parents[1] / "ansible/roles/app/files/innomakerpi5_imx290.json"
        return json.loads(path.read_text())

    def configure(self, config):
        super().configure(config)
        self.configure_count += 1


class NativeAutofocusPicamera2(NativePicamera2):
    def __init__(self, camera_num=None):
        super().__init__(camera_num)
        self.camera_controls.update(AutofocusPicamera2().camera_controls)
        self.metadata = {**_sample(), "AfState": 2, "LensPosition": 3.0}


@pytest.fixture
def capture_config(tmp_path):
    return CaptureConfig(output_dir=str(tmp_path / "media"), video_format="h264")


@pytest.fixture
def make_worker(capture_config, monkeypatch):
    # The tests feed frames by hand; keep the real metadata thread out of the way.
    monkeypatch.setattr(CameraWorker, "_metadata_loop", lambda self: None)
    workers = []

    def _make(fake=None, *, enabled=True, mode=MODE_60, **config):
        fake = fake or NativePicamera2()
        worker = CameraWorker(
            0,
            "cam0",
            fake,
            capture_config,
            default_mode=mode,
            native_auto_exposure=NativeAutoExposureConfig(enabled=enabled, **config),
        )
        workers.append(worker)
        return worker, fake

    yield _make
    for worker in workers:
        worker.close()


def _go_night(worker, lux=1.2):
    ae = worker._native_ae
    now = time.monotonic()
    for i in range(5):
        real = ae.observe
        ae.observe = lambda md, _now, real=real, t=now + i * 0.2: real(md, t)
        try:
            worker._native_ae_step(_sample(33_333, ae.describe()["effective"]["day_max_gain"], lux))
        finally:
            del ae.observe
    assert ae.state == "night"


def test_off_by_default_changes_nothing(make_worker):
    worker, fake = make_worker(enabled=False)
    worker.configure_mode(MODE_60)
    assert fake.config["controls"] == {"FrameRate": 60}
    worker._native_ae_step(_sample(33_333, 31.0, 0.1))
    assert fake.control_calls == []
    assert worker.current_settings() == {}
    assert worker.native_ae_state()["state"] == "off"
    worker.set_controls({"AeEnable": False, "ExposureTime": 20_000})
    assert fake.controls == {"AeEnable": False, "ExposureTime": 20_000}


def test_enabled_in_config_starts_with_day_controls(make_worker):
    worker, fake = make_worker()
    worker.configure_mode(MODE_60)
    controls = fake.config["controls"]
    assert controls["AeEnable"] is True
    assert controls["FrameDurationLimits"] == (16_667, 33_333)
    assert "FrameRate" not in controls
    assert "ExposureTime" not in controls


class PlaceholderLimitsPicamera2(NativePicamera2):
    """Like the real imx290: the true shutter maximum appears only after configure."""

    def __init__(self, camera_num=None):
        super().__init__(camera_num)
        self.camera_controls["ExposureTime"] = (14, 66_666, 20_000)

    def configure(self, config):
        super().configure(config)
        self.camera_controls["ExposureTime"] = (14, 115_686_258, 20_000)


def test_enabled_in_config_uses_the_running_cameras_shutter_limit(make_worker):
    worker, fake = make_worker(PlaceholderLimitsPicamera2())
    worker.configure_mode(MODE_60)
    state = worker.native_ae_state()
    assert state["effective"]["night_max_exposure_us"] == 500_000
    assert state["state"] == "day"
    _go_night(worker, lux=0.1)
    assert worker._controls["ExposureTime"] > 66_666
    assert fake.configure_count >= 1


def test_unsupported_camera_leaves_the_mode_off(make_worker):
    worker, _fake = make_worker(FakePicamera2())
    assert worker.native_ae_state()["enabled"] is False
    with pytest.raises(RuntimeError, match="does not support"):
        worker.set_native_ae({"enabled": True})


def test_night_handover_uses_runtime_controls(make_worker):
    worker, fake = make_worker()
    worker.configure_mode(MODE_60)
    _go_night(worker)
    assert fake.configure_count == 1
    assert fake.controls["AeEnable"] is False
    settings = worker.current_settings()
    assert settings["exposure_owner"] == "controller"
    assert settings["auto_exposure_state"] == "night"
    assert settings["exposure_time"] == fake.controls["ExposureTime"]
    # A later reconfigure (flip) keeps the night exposure.
    worker.set_flip(True, False)
    assert fake.config["controls"]["ExposureTime"] == fake.controls["ExposureTime"]


def test_light_on_at_night_reconfigures_once(make_worker):
    worker, fake = make_worker()
    worker.configure_mode(MODE_60)
    _go_night(worker)
    for _ in range(4):
        worker._native_ae_step(_sample(500_000, 8.0, 500.0))
    assert fake.configure_count == 2
    assert fake.config["controls"]["AeEnable"] is True
    assert "ExposureTime" not in fake.config["controls"]


def test_external_exposure_writes_are_rejected_other_controls_pass(make_worker):
    worker, fake = make_worker()
    worker.configure_mode(MODE_60)
    with pytest.raises(RuntimeError, match="/api/cameras/0/auto-exposure"):
        worker.set_controls({"AeEnable": False, "ExposureTime": 20_000, "AnalogueGain": 2.0})
    with pytest.raises(RuntimeError):
        worker.capture_snapshot(1_000_000)
    assert fake.configure_count == 1
    worker.set_controls({"AwbEnable": True})
    assert fake.controls == {"AwbEnable": True}


def test_disabling_restores_the_previous_exposure(make_worker):
    worker, fake = make_worker(enabled=False)
    manual = {
        "AeEnable": False,
        "ExposureTime": 40_000,
        "AnalogueGain": 3.0,
        "FrameDurationLimits": (40_000, 40_000),
    }
    worker.set_controls(manual)
    before = fake.config["controls"]
    state = worker.set_native_ae({"enabled": True, "exposure_value": 1.0, "flicker_period_us": 10_000})
    assert (state["enabled"], state["state"]) == (True, "day")
    assert fake.config["controls"]["AeEnable"] is True
    state = worker.set_native_ae({"enabled": False})
    assert (state["enabled"], state["state"]) == (False, "off")
    after = fake.config["controls"]
    # libcamera keeps its AE state, so the trims are reset explicitly.
    assert after == {**before, "ExposureValue": 0.0, "AeFlickerMode": 0}
    assert "exposure_owner" not in worker.current_settings()


def test_disabling_at_night_returns_to_auto_exposure(make_worker):
    worker, fake = make_worker()
    worker.configure_mode(MODE_60)
    _go_night(worker)
    worker.set_native_ae({"enabled": False})
    controls = fake.config["controls"]
    assert controls["AeEnable"] is True
    assert controls["FrameRate"] == 60
    assert not {"ExposureTime", "AnalogueGain", "FrameDurationLimits"} & set(controls)


def test_repeating_the_same_request_does_not_restart_the_camera(make_worker):
    worker, fake = make_worker(enabled=False)
    worker.set_native_ae({"enabled": True})
    count = fake.configure_count
    worker.set_native_ae({"enabled": True})
    assert fake.configure_count == count
    worker.set_native_ae({"enabled": True, "day_max_gain": 4.0})
    assert fake.configure_count == count + 1


def test_invalid_limits_leave_the_mode_unchanged(make_worker):
    worker, _fake = make_worker(enabled=False)
    with pytest.raises(ValueError):
        worker.set_native_ae({"enabled": True, "night_max_exposure_us": 5_000_000})
    assert worker.native_ae_state()["enabled"] is False


def test_mode_change_starts_again_from_day_with_the_new_floor(make_worker):
    worker, fake = make_worker()
    worker.configure_mode(MODE_60)
    _go_night(worker)
    worker.configure_mode(MODE_15)
    assert worker._native_ae.state == "day"
    assert fake.config["controls"]["AeEnable"] is True
    assert fake.config["controls"]["FrameDurationLimits"] == (66_667, 66_667)


def test_recording_blocks_state_changes(make_worker):
    worker, fake = make_worker()
    worker.configure_mode(MODE_60)
    worker._recording = True
    for _ in range(10):
        worker._native_ae_step(_sample(33_333, 8.0, 1.0))
    assert fake.control_calls == []
    with pytest.raises(RuntimeError, match="recording"):
        worker.set_native_ae({"enabled": False})
    worker._recording = False


def test_failing_control_write_does_not_escape(make_worker, caplog):
    worker, fake = make_worker()
    worker.configure_mode(MODE_60)

    def _fail(_controls):
        raise RuntimeError("camera went away")

    fake.set_controls = _fail
    _go_night(worker)
    assert "auto-exposure step failed" in caplog.text


def test_tuning_file_limits_are_read_through_picamera2(make_worker):
    worker, fake = make_worker(day_max_gain=16.0)
    assert fake.tuning_names == ["imx290.json"]
    assert worker.native_ae_state()["effective"]["day_max_gain"] == 8.0


def _native_focus_worker(capture_config):
    fake = NativeAutofocusPicamera2()
    worker = _focus_worker(fake, capture_config)  # real metadata thread
    worker.set_native_ae({"enabled": True})
    return worker, fake


def test_autofocus_by_day_needs_no_assist(capture_config):
    worker, fake = _native_focus_worker(capture_config)
    count = fake.configure_count
    assert worker.trigger_autofocus(wait=True, timeout_ms=1000)["assisted"] is False
    assert fake.configure_count == count
    worker.close()


def test_autofocus_assist_at_night_restores_the_night_exposure(capture_config):
    worker, fake = _native_focus_worker(capture_config)
    night = {"ExposureTime": 500_000, "AnalogueGain": 8.0, "Lux": 1.2}
    fake.metadata = {**fake.metadata, **night, "ExposureTime": 33_333}
    deadline = time.monotonic() + 5
    while worker.native_ae_state()["state"] != "night" and time.monotonic() < deadline:
        time.sleep(0.05)
    fake.metadata = {**fake.metadata, **night}
    stored = dict(worker._controls)
    assert stored["AeEnable"] is False
    count, configs = fake.configure_count, []
    original = fake.configure

    def _record(config):
        configs.append(config["controls"])
        original(config)

    fake.configure = _record

    state = worker.trigger_autofocus(timeout_ms=1000)

    assert (state["assisted"], state["af_state"]) == (True, "focused")
    assert fake.configure_count == count + 2
    assert configs[0]["AeEnable"] is True
    assert "ExposureTime" not in configs[0]
    assert configs[1]["ExposureTime"] == stored["ExposureTime"]
    assert worker._controls == stored
    assert worker.native_ae_state()["state"] == "night"
    worker.close()


# -- configuration and API ------------------------------------------------------


def test_config_is_opt_in_and_validated(tmp_path):
    assert CameraConfig(id=0, name="cam0").native_auto_exposure.enabled is False
    path = tmp_path / "config.yaml"
    path.write_text(
        "cameras:\n  - id: 0\n    name: cam0\n    native_auto_exposure:\n"
        "      enabled: true\n      day_max_exposure_us: 20000\n"
    )
    native = load_config(path).cameras[0].native_auto_exposure
    assert (native.enabled, native.day_max_exposure_us) == (True, 20_000)
    with pytest.raises(ValidationError):
        NativeAutoExposureConfig(day_max_gain=0.5)


def test_example_config_documents_the_mode_switched_off():
    path = Path(__file__).parents[1] / "config.example.yaml"
    assert "native_auto_exposure:" in path.read_text()
    example = load_config(path)
    assert example.cameras[0].native_auto_exposure == NativeAutoExposureConfig()


@pytest.fixture
def client(tmp_path):
    config = AppConfig(
        cameras=[CameraConfig(id=0, name="cam0")],
        capture=CaptureConfig(output_dir=str(tmp_path / "media")),
    )
    app = create_app(config, Secrets(), picam2_factory=NativePicamera2)
    with TestClient(app) as test_client:
        yield test_client


def test_auto_exposure_endpoints(client):
    url = "/api/cameras/0/auto-exposure"
    off = client.get(url).json()
    assert (off["supported"], off["enabled"], off["state"]) == (True, False, "off")
    assert "exposure_owner" not in client.get("/api/cameras/0/settings").json()

    on = client.put(url, json={"enabled": True, "day_max_exposure_us": 20_000})
    assert on.status_code == 200
    assert on.json()["effective"]["day_max_exposure_us"] == 20_000
    assert client.get("/api/cameras/0/settings").json()["exposure_owner"] == "controller"

    controls = {"AeEnable": False, "ExposureTime": 20_000}
    rejected = client.put("/api/cameras/0/controls", json={"controls": controls})
    assert rejected.status_code == 409
    assert client.put(url, json={"enabled": True, "day_max_gain": 0}).status_code == 422
    assert client.put(url, json={"enabled": False}).json()["state"] == "off"
    assert client.put("/api/cameras/0/controls", json={"controls": controls}).status_code == 200


def test_auto_exposure_unknown_camera(client):
    assert client.get("/api/cameras/9/auto-exposure").status_code == 404
    assert client.put("/api/cameras/9/auto-exposure", json={"enabled": True}).status_code == 404
