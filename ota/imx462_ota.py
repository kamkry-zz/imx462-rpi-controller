#!/usr/bin/env python3
"""Boot selector and OTA updater of the camera controller (the "firmware" layer).

Installed by the Ansible `app` role and NEVER part of a release, so the code that
decides what runs, the HMAC key and the rollback only change through Ansible.
Releases come from iot-registry (`/ota/v1`, app `imx462-controller`).

  imx462_ota.py select   ExecStartPre: write the runtime env for the chosen build
  imx462_ota.py check    install a newer release, test the cameras, keep or roll back
  imx462_ota.py reset    forget all releases, run the factory copy (Ansible deploys)
  imx462_ota.py status   print the state

There is deliberately no timer: an update installs only when somebody starts
`imx462-ota.service` (iot-registry "Check for update").

A release holds only the Python package. It runs from <STATE_DIR>/releases/<build>
through PYTHONPATH, on top of the Ansible-installed venv; without a release the
package inside the venv (the factory copy) runs. A release that needs other
dependencies than the installed ones is refused (`requires_sha256`).

`check` supervises the whole trial. A trial that outlives its supervisor (power
cut, reboot, crash loop) is rolled back by `select`. Rolled-back builds are not
tried again. Stdlib only, Python 3.11+.
"""

from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("imx462_ota")

APP = "imx462-controller"
PACKAGE = "imx462_controller"
MAX_ATTEMPTS = 3
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_FILES = 64
PATH_RE = re.compile(r"^imx462_controller/(?:\w+/)*\w+\.(?:py|js|css|html)$", re.ASCII)
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")
VERSION_RE = re.compile(r"^[A-Za-z0-9.+_-]{1,64}$")
REQUIRED = (f"{PACKAGE}/__init__.py", f"{PACKAGE}/main.py")
JPEG_START = b"\xff\xd8"


@dataclass(frozen=True)
class Config:
    # LAN-only device API; integrity comes from the HMAC signature, not from TLS.
    base_url: str = "http://iot-registry.k3s/ota/v1"  # NOSONAR
    app: str = APP
    key_file: Path = Path("/etc/imx462-ota/ota.key")
    requires_file: Path = Path("/etc/imx462-ota/requires.sha256")
    state_dir: Path = Path("/var/lib/imx462-ota")
    runtime_env: Path = Path("/run/imx462-ota/env")
    boot_id_file: Path = Path("/proc/sys/kernel/random/boot_id")
    iface: str = "wlan0"
    service: str = "imx462-controller.service"
    local_url: str = "http://127.0.0.1:8000"
    timeout_s: float = 30.0
    # Shorter than cat-watcher's patience: it cuts the power of a Pi without pictures.
    trial_timeout_s: float = 180.0

    @classmethod
    def from_env(cls, env=None) -> Config:
        get = (os.environ if env is None else env).get
        return cls(
            base_url=get("OTA_BASE_URL", cls.base_url).rstrip("/"),
            iface=get("OTA_IFACE", cls.iface),
            local_url=get("OTA_LOCAL_URL", cls.local_url).rstrip("/"),
        )


# ------------------------------------------------------------------ state
def _empty() -> dict:
    return {
        "active": None,
        "previous": None,
        "trial": None,
        "trial_boot": None,
        "attempts": 0,
        "blacklist": [],
        "reports": [],
        "releases": {},
    }


@contextmanager
def locked_state(cfg: Config):
    """Load, yield and atomically save state.json under an exclusive lock."""
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    with open(cfg.state_dir / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = cfg.state_dir / "state.json"
        try:
            state = {**_empty(), **json.loads(path.read_text())}
        except (OSError, ValueError):
            state = _empty()
        yield state
        _write_durable(path, json.dumps(state, indent=1).encode())


def _write_durable(path: Path, data: bytes) -> None:
    """Replace a file so that a power cut leaves the old or the new content."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def boot_id(cfg: Config) -> str:
    return cfg.boot_id_file.read_text().strip()


def release_dir(cfg: Config, build: int) -> Path:
    return cfg.state_dir / "releases" / str(build)


def queue_report(state: dict, build, event: str, detail=None) -> None:
    report = {"build": build, "event": event, "detail": detail}
    state["reports"] = (state["reports"] + [report])[-50:]


def _rollback(state: dict, reason: str) -> None:
    trial = state["trial"]
    log.warning("rolling back build %s: %s", trial, reason)
    if trial not in state["blacklist"]:
        state["blacklist"].append(trial)
    queue_report(state, trial, "rolled_back", reason)
    state.update(trial=None, trial_boot=None, attempts=0)


# ------------------------------------------------------------ boot select
def select(cfg: Config) -> tuple[int | None, str]:
    """(build, factory|active|trial) to run; counts trial starts first."""
    with locked_state(cfg) as state:
        trial = state["trial"]
        if trial is not None:
            state["attempts"] += 1
            if state["trial_boot"] != boot_id(cfg):
                _rollback(state, "the Pi restarted during the trial")
            elif state["attempts"] > MAX_ATTEMPTS:
                _rollback(state, f"{MAX_ATTEMPTS} starts without a healthy camera service")
            elif not release_dir(cfg, trial).is_dir():
                _rollback(state, "release files are missing")
            else:
                return trial, "trial"
        active = state["active"]
        if active is not None and release_dir(cfg, active).is_dir():
            return active, "active"
    return None, "factory"


def write_runtime_env(cfg: Config) -> None:
    """Write the env file the service unit reads just before it starts the app."""
    cfg.runtime_env.parent.mkdir(parents=True, exist_ok=True)
    # Removed first: if anything below fails, the factory copy starts.
    cfg.runtime_env.unlink(missing_ok=True)
    build, mode = select(cfg)
    log.info("starting build %s (%s)", build or "factory", mode)
    if build is None:
        return
    with locked_state(cfg) as state:
        meta = state["releases"].get(str(build), {})
    lines = [
        f"PYTHONPATH={release_dir(cfg, build)}",
        "PYTHONDONTWRITEBYTECODE=1",
        f"IMX462_BUILD={build}",
        f"IMX462_BUILD_STATE={mode}",
        f"IMX462_COMMIT={meta.get('commit') or ''}",
    ]
    cfg.runtime_env.write_text("\n".join(lines) + "\n")


def reset(cfg: Config) -> None:
    """Back to the factory copy. An Ansible deploy must not stay hidden by a release."""
    with locked_state(cfg) as state:
        state.update(active=None, previous=None, trial=None, trial_boot=None, attempts=0)
        state["releases"] = {}
    shutil.rmtree(cfg.state_dir / "releases", ignore_errors=True)


# ---------------------------------------------------------------- updater
class Http:
    def __init__(self, timeout_s: float):
        self.timeout_s = timeout_s

    def request(self, method: str, url: str, headers=None, body=None):
        req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
        try:
            # Fixed http base URLs from the unit, never user input.
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return resp.status, resp.read(MAX_FILE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    def first_bytes(self, url: str, size: int = 65536) -> bytes:
        """The start of an endless response (MJPEG stream)."""
        with urllib.request.urlopen(url, timeout=self.timeout_s) as resp:
            return resp.read(size)


class CheckFailed(Exception):
    """A release that must not be installed; the message goes to the registry."""


def device_id(cfg: Config) -> str:
    return Path(f"/sys/class/net/{cfg.iface}/address").read_text().strip().lower()


def restart_service(cfg: Config) -> None:
    # Stopping may take minutes: the app finishes a recording first.
    subprocess.run(["systemctl", "restart", cfg.service], check=False, timeout=240)


class Updater:
    def __init__(self, cfg: Config, http=None, mac=None, restart=None, sleep=time.sleep,
                 clock=time.monotonic):
        self.cfg = cfg
        self.http = http or Http(cfg.timeout_s)
        self.mac = mac
        self.restart = restart or (lambda: restart_service(cfg))
        self.sleep = sleep
        self.clock = clock

    # -- reports ---------------------------------------------------------
    def flush_reports(self) -> None:
        with locked_state(self.cfg) as state:
            pending, state["reports"] = state["reports"], []
        kept = [report for report in pending if not self._send(report)]
        if kept:
            with locked_state(self.cfg) as state:
                state["reports"] = (kept + state["reports"])[-50:]

    def _send(self, report: dict) -> bool:
        body = json.dumps({"device": self.mac, "app": self.cfg.app, **report}).encode()
        headers = {"Content-Type": "application/json"}
        try:
            status, _ = self.http.request("POST", f"{self.cfg.base_url}/report", headers, body)
        except OSError as exc:
            log.warning("report %s not sent: %s", report["event"], exc)
            return False
        if 300 <= status < 500:
            log.warning("report %s rejected: HTTP %s", report["event"], status)
        return status < 500

    # -- the cameras -------------------------------------------------------
    def _local_json(self, path: str) -> dict:
        status, raw = self.http.request("GET", f"{self.cfg.local_url}{path}")
        if status != 200:
            raise OSError(f"{path}: HTTP {status}")
        return json.loads(raw)

    def _camera_ids(self) -> list[int]:
        return [camera["id"] for camera in self._local_json("/api/cameras")["cameras"]]

    def _delivers_picture(self, camera_id: int) -> bool:
        url = f"{self.cfg.local_url}/api/cameras/{camera_id}/stream"
        try:
            return JPEG_START in self.http.first_bytes(url)
        except OSError as exc:
            log.warning("camera %s gives no picture: %s", camera_id, exc)
            return False

    def _recording(self, camera_ids: list[int]) -> bool:
        return any(
            self._local_json(f"/api/cameras/{i}/status").get("recording") for i in camera_ids
        )

    def working_cameras(self) -> set[int]:
        return {i for i in self._camera_ids() if self._delivers_picture(i)}

    def _trial_healthy(self, build: int, expected: set[int]) -> bool:
        try:
            if self._local_json("/api/version").get("build") != build:
                return False
            return expected <= self.working_cameras()
        except (OSError, ValueError, KeyError) as exc:
            log.info("not healthy yet: %s", exc)
            return False

    # -- check ---------------------------------------------------------------
    def check(self) -> tuple[bool, str]:
        """(ok, message). Not ok = nothing new runs although something was tried."""
        self.mac = self.mac or device_id(self.cfg)
        self._end_stale_trial()
        self.flush_reports()
        manifest = None
        try:
            manifest = self._newer_release()
            if manifest is None:
                return True, "up to date"
            baseline = self._baseline()
            self._install(manifest)
        except OSError as exc:  # registry not reachable: nothing was changed
            return False, f"registry not reachable: {exc}"
        except CheckFailed as exc:
            build = manifest["build"] if manifest else None
            with locked_state(self.cfg) as state:
                queue_report(state, build, "failed", str(exc))
            self.flush_reports()
            return False, f"failed: {exc}"
        return self._trial(manifest, baseline)

    def _end_stale_trial(self) -> None:
        """A trial whose supervisor died must not stay on the board."""
        with locked_state(self.cfg) as state:
            stale = state["trial"] is not None
            if stale:
                _rollback(state, "the trial was interrupted")
        if stale:
            self.restart()

    def _baseline(self) -> set[int]:
        try:
            camera_ids = self._camera_ids()
            if self._recording(camera_ids):
                raise CheckFailed("a camera is recording; try again later")
            return {i for i in camera_ids if self._delivers_picture(i)}
        except (OSError, ValueError, KeyError) as exc:
            # A broken controller must stay updatable: the new build may be its fix.
            log.warning("the running controller does not answer: %s", exc)
            return set()

    def _get(self, path: str, headers=None):
        return self.http.request("GET", f"{self.cfg.base_url}{path}", headers)

    def _newer_release(self):
        status, raw = self._get(f"/apps/{self.cfg.app}/manifest", {"X-Device-Id": self.mac})
        if status == 404:
            return None
        if status != 200:
            raise CheckFailed(f"manifest HTTP {status}")
        self._verify_signature(raw)
        try:
            manifest = json.loads(raw)
        except ValueError:
            raise CheckFailed("manifest is not valid JSON") from None
        self._verify_header(manifest)
        with locked_state(self.cfg) as state:
            skip = manifest["build"] <= (state["active"] or 0)
            if manifest["build"] in state["blacklist"]:
                log.warning("build %s was rolled back here before", manifest["build"])
                skip = True
        if skip:
            return None
        self._verify_target(manifest)
        self._verify_files(manifest.get("files"))
        return manifest

    def _verify_signature(self, raw: bytes) -> None:
        status, sig = self._get(f"/apps/{self.cfg.app}/manifest.sig")
        try:
            key = bytes.fromhex(self.cfg.key_file.read_text().strip())
        except (OSError, ValueError):
            key = b""
        if len(key) < 16:
            raise CheckFailed(f"no usable key in {self.cfg.key_file}")
        expected = hmac.new(key, raw, hashlib.sha256).hexdigest().encode()
        if status != 200 or not hmac.compare_digest(expected, sig.strip()):
            raise CheckFailed("bad_signature")

    def _verify_header(self, manifest) -> None:
        ok = (
            isinstance(manifest, dict)
            and manifest.get("schema") == 1
            and manifest.get("app") == self.cfg.app
            and type(manifest.get("build")) is int
            and manifest["build"] > 0
            and VERSION_RE.match(str(manifest.get("version")))
        )
        if not ok:
            raise CheckFailed("bad manifest header")

    def _verify_target(self, manifest: dict) -> None:
        target = manifest.get("target") or {}
        try:
            installed = self.cfg.requires_file.read_text().strip()
        except OSError:
            installed = ""
        if not installed or target.get("requires_sha256") != installed:
            raise CheckFailed("needs other Python dependencies; deploy with Ansible first")
        if not COMMIT_RE.match(str(target.get("commit"))):
            raise CheckFailed("release without a commit")

    @staticmethod
    def _verify_files(files) -> None:
        if not isinstance(files, list) or not 0 < len(files) <= MAX_FILES:
            raise CheckFailed("bad file list")
        paths = set()
        for entry in files:
            ok = (
                isinstance(entry, dict)
                and isinstance(entry.get("path"), str)
                and PATH_RE.match(entry["path"])
                and type(entry.get("size")) is int
                and 0 < entry["size"] <= MAX_FILE_BYTES
                and isinstance(entry.get("sha256"), str)
                and SHA_RE.match(entry["sha256"])
            )
            if not ok:
                raise CheckFailed(f"bad file entry {str(entry)[:80]}")
            paths.add(entry["path"])
        if not paths.issuperset(REQUIRED):
            raise CheckFailed("release lacks the package entry point")

    def _install(self, manifest: dict) -> None:
        build = manifest["build"]
        final = release_dir(self.cfg, build)
        tmp = final.with_name(f".tmp-{build}")
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            for entry in manifest["files"]:
                self._download(entry, tmp / entry["path"])
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        shutil.rmtree(final, ignore_errors=True)
        os.replace(tmp, final)
        os.sync()
        with locked_state(self.cfg) as state:
            state["releases"][str(build)] = {
                "version": manifest["version"],
                "commit": manifest["target"]["commit"],
            }
            state.update(trial=build, trial_boot=boot_id(self.cfg), attempts=0)
            queue_report(state, build, "downloaded", manifest["version"])
            queue_report(state, build, "installed", manifest["version"])

    def _download(self, entry: dict, dest: Path) -> None:
        try:
            status, data = self._get(f"/files/{entry['sha256']}", {"X-Device-Id": self.mac})
        except OSError as exc:
            raise CheckFailed(f"download failed: {exc}") from exc
        intact = len(data) == entry["size"] and hashlib.sha256(data).hexdigest() == entry["sha256"]
        if status != 200 or not intact:
            raise CheckFailed(f"hash_mismatch {entry['path']}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

    def _trial(self, manifest: dict, baseline: set[int]) -> tuple[bool, str]:
        build = manifest["build"]
        self.flush_reports()
        self.restart()
        deadline = self.clock() + self.cfg.trial_timeout_s
        while self.clock() < deadline:
            with locked_state(self.cfg) as state:
                if state["trial"] != build:  # `select` gave up after a crash loop
                    break
            if self._trial_healthy(build, baseline):
                return self._commit(manifest)
            self.sleep(5)
        with locked_state(self.cfg) as state:
            if state["trial"] == build:
                _rollback(state, f"cameras not back within {self.cfg.trial_timeout_s:.0f} s")
        self.restart()
        self.flush_reports()
        self.prune()
        return False, f"build {build} rolled back"

    def _commit(self, manifest: dict) -> tuple[bool, str]:
        build = manifest["build"]
        with locked_state(self.cfg) as state:
            if state["trial"] != build:
                return False, f"build {build} rolled back"
            state.update(previous=state["active"], active=build, trial=None, trial_boot=None,
                         attempts=0)
            queue_report(state, build, "committed", manifest["version"])
        self.flush_reports()
        self.prune()
        return True, f"installed build {build} ({manifest['version']})"

    def prune(self) -> None:
        with locked_state(self.cfg) as state:
            keep = {str(state[k]) for k in ("active", "previous", "trial") if state[k] is not None}
            state["releases"] = {k: v for k, v in state["releases"].items() if k in keep}
        releases = self.cfg.state_dir / "releases"
        for path in releases.iterdir() if releases.is_dir() else ():
            if path.name not in keep:
                shutil.rmtree(path, ignore_errors=True)


def main(argv: list[str]) -> int:
    logging.basicConfig(level="INFO", format="%(levelname)s %(name)s: %(message)s")
    cfg = Config.from_env()
    command = argv[1] if len(argv) > 1 else "status"
    if command == "select":
        write_runtime_env(cfg)
        return 0
    if command == "check":
        ok, message = Updater(cfg).check()
        print(message)
        return 0 if ok else 1
    if command == "reset":
        reset(cfg)
        return 0
    if command == "status":
        with locked_state(cfg) as state:
            print(json.dumps(state, indent=1))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
