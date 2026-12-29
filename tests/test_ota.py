"""OTA updater and publisher tests against an in-memory registry and controller."""

import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name, path):
    import sys

    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ota = _load("imx462_ota", "ota/imx462_ota.py")
publish = _load("imx462_ota_publish", "tools/ota_publish.py")

KEY = "11" * 32
REQUIRES = "ab" * 32
COMMIT = "c" * 40
FILES = [
    ("imx462_controller/__init__.py", b'__version__ = "0.2.0"\n'),
    ("imx462_controller/main.py", b"print('hi')\n"),
    ("imx462_controller/static/app.js", b"// js\n"),
]


class World:
    """One Pi: registry, controller and systemd as far as the updater sees them."""

    def __init__(self, tmp_path):
        self.cfg = ota.Config(
            base_url="http://registry/ota/v1",
            local_url="http://pi",
            key_file=tmp_path / "ota.key",
            requires_file=tmp_path / "requires",
            state_dir=tmp_path / "state",
            runtime_env=tmp_path / "run" / "env",
            boot_id_file=tmp_path / "boot_id",
        )
        self.cfg.key_file.write_text(KEY)
        self.cfg.requires_file.write_text(REQUIRES + "\n")
        self.cfg.boot_id_file.write_text("boot-1\n")
        self.now = 0.0
        self.restarts = 0
        self.running = 0  # build the fake controller reports
        self.broken_builds = set()
        self.cameras = {0: True, 1: True}
        self.recording = False
        self.registry_up = True
        self.reports = []
        self.release(1)

    def release(self, build, files=FILES, key=KEY, change=None):
        manifest = json.loads(publish.make_manifest(files, build, COMMIT, REQUIRES, "test"))
        if change:
            change(manifest)
        self.raw = json.dumps(manifest).encode()
        self.sig = publish.sign(self.raw, key).encode()
        self.blobs = {hashlib.sha256(d).hexdigest(): d for _, d in files}

    # -- what the updater calls
    def request(self, method, url, headers=None, body=None):
        if url.startswith("http://pi"):
            return self._controller(url.removeprefix("http://pi"))
        if not self.registry_up:
            raise OSError("no route")
        if method == "POST":
            self.reports.append(json.loads(body))
            return 204, b""
        if url.endswith("/manifest"):
            return 200, self.raw
        if url.endswith("/manifest.sig"):
            return 200, self.sig
        return 200, self.blobs[url.rsplit("/", 1)[1]]

    def _controller(self, path):
        if self.running in self.broken_builds:
            raise OSError("connection refused")
        if path == "/api/version":
            return 200, json.dumps({"build": self.running}).encode()
        if path.endswith("/status"):
            return 200, json.dumps({"recording": self.recording}).encode()
        return 200, json.dumps({"cameras": [{"id": i} for i in self.cameras]}).encode()

    def first_bytes(self, url, size=0):
        camera = int(url.split("/")[-2])
        if self.running in self.broken_builds or not self.cameras[camera]:
            raise OSError("HTTP 503")
        return b"--frame\r\n\r\n\xff\xd8\xff"

    def restart(self):
        self.restarts += 1
        ota.write_runtime_env(self.cfg)
        self.running = self.env_build()

    def env_build(self):
        env = self.env()
        return int(env.get("IMX462_BUILD", 0))

    def env(self):
        if not self.cfg.runtime_env.exists():
            return {}
        return dict(x.split("=", 1) for x in self.cfg.runtime_env.read_text().splitlines())

    def sleep(self, seconds):
        self.now += seconds

    def check(self):
        return ota.Updater(
            self.cfg, http=self, mac="aa:bb:cc:dd:ee:ff", restart=self.restart,
            sleep=self.sleep, clock=lambda: self.now,
        ).check()

    def state(self):
        with ota.locked_state(self.cfg) as state:
            return dict(state)

    def events(self):
        return [(r["build"], r["event"]) for r in self.reports]


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_healthy_release_is_kept(world):
    assert world.check() == (True, "installed build 1 (0.2.0+ccccccc)")
    assert world.events() == [(1, "downloaded"), (1, "installed"), (1, "committed")]
    assert world.state()["active"] == 1
    release = world.cfg.state_dir / "releases" / "1"
    assert (release / "imx462_controller/static/app.js").read_bytes() == b"// js\n"
    ota.write_runtime_env(world.cfg)  # next boot
    assert world.env()["PYTHONPATH"] == str(release)
    assert world.env()["IMX462_BUILD_STATE"] == "active"
    assert world.env()["IMX462_COMMIT"] == COMMIT
    assert world.check() == (True, "up to date")
    assert world.restarts == 1


def test_broken_release_returns_to_the_previous_build(world):
    world.check()
    world.release(2)
    world.broken_builds = {2}
    assert world.check() == (False, "build 2 rolled back")
    assert world.running == 1
    assert world.events()[-1] == (2, "rolled_back")
    # Not tried again until a newer build is published.
    restarts = world.restarts
    assert world.check() == (True, "up to date")
    assert world.restarts == restarts
    world.release(3)
    assert world.check()[0] is True
    assert world.running == 3


def test_broken_first_release_returns_to_the_factory_copy(world):
    world.broken_builds = {1}
    assert world.check()[0] is False
    assert world.running == 0
    assert not world.cfg.runtime_env.exists()


def test_camera_lost_by_the_new_build_rolls_back(world, monkeypatch):
    original = world.first_bytes

    def first_bytes(url, size=0):
        if world.running == 1 and "/1/" in url:
            raise OSError("HTTP 503")
        return original(url, size)

    monkeypatch.setattr(world, "first_bytes", first_bytes)
    assert world.check() == (False, "build 1 rolled back")


def test_camera_broken_before_does_not_block_the_update(world):
    world.cameras[1] = False
    assert world.check()[0] is True


def test_dead_controller_can_be_repaired_by_a_release(world):
    world.broken_builds = {0}
    assert world.check()[0] is True


def test_recording_postpones_the_update(world):
    world.recording = True
    ok, message = world.check()
    assert not ok
    assert "recording" in message
    assert world.restarts == 0
    assert world.running == 0


def test_crash_loop_ends_in_rollback(world):
    with ota.locked_state(world.cfg) as state:
        state.update(trial=1, trial_boot="boot-1")
    ota.release_dir(world.cfg, 1).mkdir(parents=True)
    modes = [ota.select(world.cfg) for _ in range(ota.MAX_ATTEMPTS + 1)]
    assert modes == [(1, "trial")] * ota.MAX_ATTEMPTS + [(None, "factory")]
    assert world.state()["blacklist"] == [1]


def test_reboot_during_the_trial_rolls_back(world):
    with ota.locked_state(world.cfg) as state:
        state.update(trial=1, trial_boot="boot-0")
    ota.release_dir(world.cfg, 1).mkdir(parents=True)
    assert ota.select(world.cfg) == (None, "factory")


def test_trial_without_its_supervisor_is_ended_by_the_next_check(world):
    ota.release_dir(world.cfg, 1).mkdir(parents=True)
    with ota.locked_state(world.cfg) as state:
        state.update(trial=1, trial_boot="boot-1")
    world.running = 1
    assert world.check() == (True, "up to date")
    assert world.running == 0
    assert world.events() == [(1, "rolled_back")]


def test_damaged_state_file_starts_the_factory_copy(world):
    world.check()
    (world.cfg.state_dir / "state.json").write_text("{broken")
    ota.write_runtime_env(world.cfg)
    assert not world.cfg.runtime_env.exists()


def test_reset_returns_to_the_factory_copy(world):
    world.check()
    ota.reset(world.cfg)
    ota.write_runtime_env(world.cfg)
    assert not world.cfg.runtime_env.exists()
    assert not (world.cfg.state_dir / "releases").exists()


def test_only_two_releases_stay_on_the_card(world):
    for build in (1, 2, 3):
        world.release(build)
        assert world.check()[0] is True
    releases = world.cfg.state_dir / "releases"
    assert sorted(p.name for p in releases.iterdir()) == ["2", "3"]


def _set(key, value):
    return lambda manifest: manifest.__setitem__(key, value)


def _target(key, value):
    return lambda manifest: manifest["target"].__setitem__(key, value)


def _path(value):
    return lambda manifest: manifest["files"][0].__setitem__("path", value)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (_set("app", "other"), "bad manifest header"),
        (_set("build", True), "bad manifest header"),
        (_set("version", "1\nPYTHONPATH=/tmp"), "bad manifest header"),
        (_target("requires_sha256", "0" * 64), "other Python dependencies"),
        (_target("commit", "x\ny"), "without a commit"),
        (_set("files", []), "bad file list"),
        (_path("imx462_controller/../../etc/passwd.py"), "bad file entry"),
        (_path("other_package/__init__.py"), "bad file entry"),
        (_path("imx462_controller/other.py"), "entry point"),
    ],
)
def test_unfit_release_is_refused(world, change, reason):
    world.release(1, change=change)
    ok, message = world.check()
    assert not ok
    assert reason in message
    assert world.restarts == 0
    assert world.reports[-1]["event"] == "failed"


def test_wrong_signature_is_refused(world):
    world.release(1, key="22" * 32)
    assert world.check() == (False, "failed: bad_signature")
    assert world.restarts == 0


def test_missing_key_is_refused(world):
    world.cfg.key_file.unlink()
    ok, message = world.check()
    assert not ok
    assert "no usable key" in message


def test_damaged_download_is_refused(world):
    sha = hashlib.sha256(FILES[1][1]).hexdigest()
    world.blobs[sha] = b"print('no')\n"
    ok, message = world.check()
    assert not ok
    assert "hash_mismatch" in message
    assert list((world.cfg.state_dir / "releases").glob("*")) == []


def test_reports_wait_for_the_registry(world):
    with ota.locked_state(world.cfg) as state:
        ota.queue_report(state, 1, "rolled_back", "x")
    world.registry_up = False
    ok, message = world.check()
    assert not ok
    assert "not reachable" in message
    world.registry_up = True
    world.check()
    assert world.events()[0] == (1, "rolled_back")


# ---------------------------------------------------------------- publisher
def test_bundle_of_this_repo_is_accepted_by_the_updater():
    files = publish.bundle_files("HEAD")
    paths = {path for path, _ in files}
    assert {"imx462_controller/main.py", "imx462_controller/static/index.html"} <= paths
    manifest = json.loads(publish.make_manifest(files, 1, COMMIT, REQUIRES, ""))
    ota.Updater._verify_files(manifest["files"])


def test_everything_in_the_package_is_shipped():
    names = subprocess.run(
        ["git", "ls-files", "src/imx462_controller"], cwd=ROOT, capture_output=True, text=True,
        check=True,
    ).stdout.split()
    assert [n for n in names if not n.endswith(publish.SHIPPED)] == []


def test_dependency_change_changes_the_fingerprint():
    pyproject = (ROOT / "pyproject.toml").read_bytes()
    before = publish.requires_fingerprint(pyproject)
    assert publish.requires_fingerprint(pyproject.replace(b'"Pillow>=9.0"', b'"Pillow>=99.0"')) != before
    assert publish.requires_fingerprint(pyproject.replace(b'version = "0.1.0"', b'version = "9"')) == before
