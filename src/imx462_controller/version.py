"""Which build of the controller is running.

`ota/imx462_ota.py` sets the build and commit of an OTA release in the
environment; the Ansible role writes the commit of the factory copy to `.env`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import __version__

# Written by the updater; world-readable.
OTA_STATE_FILE = Path("/var/lib/imx462-ota/state.json")


def _release_state(build: int) -> str:
    """trial or active. The environment only knows the state at the last start."""
    try:
        trial = json.loads(OTA_STATE_FILE.read_text())["trial"]
    except (OSError, ValueError, KeyError, TypeError):
        return os.environ.get("IMX462_BUILD_STATE", "")
    return "trial" if trial == build else "active"


def build_info() -> dict[str, str | int]:
    """Version, OTA build (0 = installed by Ansible), git commit and state."""
    raw_build = os.environ.get("IMX462_BUILD", "")
    build = int(raw_build) if raw_build.isdigit() else 0
    commit_var = "IMX462_COMMIT" if build else "IMX462_FACTORY_COMMIT"
    return {
        "version": __version__,
        "build": build,
        "commit": os.environ.get(commit_var, "") or "unknown",
        "state": _release_state(build) if build else "factory",
    }
