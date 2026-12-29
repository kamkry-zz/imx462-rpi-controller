"""Which build of the controller is running.

`ota/imx462_ota.py` sets the build and commit of an OTA release in the
environment; the Ansible role writes the commit of the factory copy to `.env`.
"""

from __future__ import annotations

import os

from . import __version__


def build_info() -> dict[str, str | int]:
    """Version, OTA build (0 = installed by Ansible), git commit and state."""
    raw_build = os.environ.get("IMX462_BUILD", "")
    build = int(raw_build) if raw_build.isdigit() else 0
    commit_var = "IMX462_COMMIT" if build else "IMX462_FACTORY_COMMIT"
    return {
        "version": __version__,
        "build": build,
        "commit": os.environ.get(commit_var, "") or "unknown",
        "state": os.environ.get("IMX462_BUILD_STATE", "") if build else "factory",
    }
