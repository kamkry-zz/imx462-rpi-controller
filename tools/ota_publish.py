#!/usr/bin/env python3
"""Build, sign and publish a controller OTA release to iot-registry.

    python3 tools/ota_publish.py --notes "what changed"             # dry run
    python3 tools/ota_publish.py --notes "what changed" --upload    # publish
    python3 tools/ota_publish.py --register                         # once: create the app

Publishing offers the release; a Pi installs it only when somebody starts the
update there (iot-registry "Check for update"). Publish only when asked to.

- The release is `src/imx462_controller/` at `origin/main`, so only merged code
  ships. `--ref` packs another commit, for a rollback test on the spare camera.
- `manifest.json` (schema 1) is signed with HMAC-SHA256. Key (hex): `$OTA_HMAC_KEY`
  or OpenBao `kv/infra/ota/imx462-controller` field `hmac_key` (`bao login` token).
- `target.requires_sha256` fingerprints the dependencies in `pyproject.toml`; a Pi
  whose venv was built for others refuses the release (deploy with Ansible first).
- `build` = highest build ever published (withdrawn ones included) + 1.
- Auth: Keycloak client credentials in `~/.config/krysdom/iot-registry-publisher.env`
  or the same `IOT_REGISTRY_*` names in the environment.
- TLS: `$IOT_REGISTRY_CA_FILE` or `~/.config/krysdom/k3s-ca.crt` when present.
Stdlib only, Python 3.11+.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parent.parent
APP = "imx462-controller"
KIND = "python-systemd"
PACKAGE = "imx462_controller"
SHIPPED = (".py", ".js", ".css", ".html")
ENV_FILE = Path.home() / ".config" / "krysdom" / "iot-registry-publisher.env"
DEFAULT_CA = Path.home() / ".config" / "krysdom" / "k3s-ca.crt"


def git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True).stdout


def bundle_files(ref: str) -> list[tuple[str, bytes]]:
    """[(bundle path, bytes)] of the package at ``ref``, sorted by path."""
    prefix = f"src/{PACKAGE}/"
    names = git("ls-tree", "-r", "--name-only", ref, prefix).decode().splitlines()
    files = [
        (name.removeprefix("src/"), git("show", f"{ref}:{name}"))
        for name in sorted(names)
        if name.endswith(SHIPPED)
    ]
    if not files:
        sys.exit(f"no files under {prefix} at {ref}")
    # A release cannot carry empty files (size > 0 in the registry).
    return [(path, data or b"\n") for path, data in files]


def requires_fingerprint(pyproject: bytes) -> str:
    """sha256 over the dependency list and the minimum Python version."""
    project = tomllib.loads(pyproject.decode())["project"]
    wanted = {"requires-python": project["requires-python"],
              "dependencies": sorted(project["dependencies"])}
    return hashlib.sha256(json.dumps(wanted, sort_keys=True).encode()).hexdigest()


def version_of(files: list[tuple[str, bytes]]) -> str:
    init = dict(files)[f"{PACKAGE}/__init__.py"].decode()
    found = re.search(r'^__version__ = "([^"]+)"', init, re.MULTILINE)
    if not found:
        sys.exit(f"__version__ not found in {PACKAGE}/__init__.py")
    return found.group(1)


def make_manifest(files, build: int, commit: str, requires: str, notes: str) -> bytes:
    manifest = {
        "schema": 1,
        "app": APP,
        "version": f"{version_of(files)}+{commit[:7]}",
        "build": build,
        "target": {"commit": commit, "requires_sha256": requires},
        "files": [
            {"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for path, data in files
        ],
    }
    if notes:
        manifest["notes"] = notes[:512]
    return json.dumps(manifest, indent=1, sort_keys=True).encode()


def sign(manifest: bytes, key_hex: str) -> str:
    return hmac.new(bytes.fromhex(key_hex), manifest, hashlib.sha256).hexdigest()


def load_key() -> str:
    key = os.environ.get("OTA_HMAC_KEY", "").strip()
    if not key:
        try:
            key = subprocess.run(
                ["bao", "kv", "get", "-mount=kv", "-field=hmac_key", f"infra/ota/{APP}"],
                check=True, capture_output=True, text=True,
                env={**os.environ, "BAO_ADDR": os.environ.get("BAO_ADDR", "https://bao.krysdom")},
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError) as exc:
            sys.exit(f"no signing key: set OTA_HMAC_KEY or `bao login -method=oidc role=admin` for kv/infra/ota/{APP} ({exc.__class__.__name__})")
    try:
        if len(bytes.fromhex(key)) < 16:
            raise ValueError
    except ValueError:
        sys.exit("signing key must be hex, at least 16 bytes (32 recommended)")
    return key


# Publisher settings: the laptop env file, overridden key by key by the process
# environment (TeamCity sets them from OpenBao kv/ci/teamcity/iot-registry-publisher).
ENV_KEYS = ("IOT_REGISTRY_TOKEN_URL", "IOT_REGISTRY_OTA_URL",
            "IOT_REGISTRY_PUBLISHER_CLIENT_ID", "IOT_REGISTRY_PUBLISHER_CLIENT_SECRET")


def load_env() -> dict[str, str]:
    env = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip("\"'")
    env.update({k: os.environ[k].strip() for k in ENV_KEYS if os.environ.get(k, "").strip()})
    missing = [k for k in ENV_KEYS if not env.get(k)]
    if missing:
        sys.exit(f"missing {', '.join(missing)}: set them in the environment (CI) or in {ENV_FILE}")
    return env


def _context() -> ssl.SSLContext:
    """System trust (public Keycloak) plus the cluster CA (iot-registry.k3s)."""
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    try:  # pyenv/python.org builds on macOS may ship without system roots
        import certifi
        ctx.load_verify_locations(cafile=certifi.where())
    except ImportError:
        pass
    ca = os.environ.get("IOT_REGISTRY_CA_FILE") or (str(DEFAULT_CA) if DEFAULT_CA.exists() else None)
    if ca:
        ctx.load_verify_locations(cafile=ca)
    return ctx


def call(method: str, url: str, token: str | None = None, body=None, form=None):
    headers = {"Accept": "application/json"}
    data = None
    if token:
        headers["Authorization"] = "Bearer " + token
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    if form is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = urllib.parse.urlencode(form).encode()
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60, context=_context()) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw.decode(errors="replace")[:300]


def token(env: dict[str, str]) -> str:
    status, data = call("POST", env["IOT_REGISTRY_TOKEN_URL"], form={
        "grant_type": "client_credentials",
        "client_id": env["IOT_REGISTRY_PUBLISHER_CLIENT_ID"],
        "client_secret": env["IOT_REGISTRY_PUBLISHER_CLIENT_SECRET"],
    })
    if status != 200:
        sys.exit(f"token request failed: {status} {data}")
    return data["access_token"]


def latest_build(env: dict[str, str], access: str) -> int:
    status, data = call("GET", f"{env['IOT_REGISTRY_OTA_URL']}/apps/{APP}/releases", token=access)
    if status == 404:
        sys.exit(f"app {APP} is not registered in iot-registry (run with --register once)")
    if status != 200:
        sys.exit(f"listing releases failed: {status} {data}")
    return max((r["build"] for r in data), default=0)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--notes", default="", help="short changelog line")
    parser.add_argument("--ref", default="origin/main", help="commit to pack (default: %(default)s)")
    parser.add_argument("--upload", action="store_true", help="publish (default: dry run)")
    parser.add_argument("--register", action="store_true", help=f"create the {APP} app once")
    parser.add_argument("--print-requires", action="store_true",
                        help="print the dependency fingerprint of this checkout and stop")
    args = parser.parse_args(argv)

    if args.print_requires:
        print(requires_fingerprint((ROOT / "pyproject.toml").read_bytes()))
        return 0

    env = load_env()
    access = token(env)
    if args.register:
        status, data = call("POST", f"{env['IOT_REGISTRY_OTA_URL']}/apps", token=access, body={
            "app": APP, "kind": KIND, "description": "Camera controller on the Raspberry Pis"})
        print("register:", status, data)
        return 0 if status in (201, 409) else 1

    if args.ref.startswith("origin/"):
        git("fetch", "--quiet", "origin")
    commit = git("rev-parse", "--verify", f"{args.ref}^{{commit}}").decode().strip()
    files = bundle_files(commit)
    requires = requires_fingerprint(git("show", f"{commit}:pyproject.toml"))
    build = latest_build(env, access) + 1
    manifest = make_manifest(files, build, commit, requires, args.notes)
    size = sum(len(data) for _, data in files)
    print(f"{APP} {json.loads(manifest)['version']} build {build}: {len(files)} files, {size} bytes")
    if not args.upload:
        print("dry run; add --upload to publish")
        return 0
    status, data = call("POST", f"{env['IOT_REGISTRY_OTA_URL']}/apps/{APP}/releases", token=access,
                        body={
        "manifest": base64.b64encode(manifest).decode(),
        "signature": sign(manifest, load_key()),
        "files": {hashlib.sha256(d).hexdigest(): base64.b64encode(d).decode() for _, d in files},
    })
    print("publish:", status, data)
    return 0 if status == 201 else 1


if __name__ == "__main__":
    sys.exit(main())
