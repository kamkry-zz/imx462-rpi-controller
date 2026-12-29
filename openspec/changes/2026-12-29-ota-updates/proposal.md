## Why

Every camera Pi reports version 0.1.0 and the software is deployed by hand, so
nobody can see which code a Pi runs or update it from iot-registry
(kamkry-zz/krysdom-api#2630).

## What Changes

- The API, metrics and telemetry resource report the running build and commit.
- A Pi can install signed releases from iot-registry, on request only, and
  returns to the previous build when its cameras do not come back.
- A script publishes merged code as a release.

## Impact

- Affected specs: deployment
- Affected code: `ota/`, `tools/`, `version.py`, the `app` Ansible role
- Outside this repo: signing key in OpenBao, `ansible_ota_check.yml`
  (ansible-playbooks), `management.ota_app` (iot-registry)
