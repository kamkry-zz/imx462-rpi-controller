# Configuration Specification

## Purpose

Centralize non-secret configuration and secrets, with templates for every
configurable file.
## Requirements
### Requirement: Load non-secret configuration
The system SHALL load non-secret configuration values (server, cameras, MQTT
topics, OTel endpoint, capture output paths and formats) from a dedicated
`config.yaml` file. The default video format SHALL be MP4. Each configured camera
SHALL declare its device-tree overlay and an optional per-camera default mode.

#### Scenario: Valid config loaded
- **WHEN** the system starts with a valid `config.yaml`
- **THEN** the configured values are applied

#### Scenario: Heterogeneous cameras configured
- **WHEN** the config declares cameras with different overlays (e.g. `imx290` and
  `imx708`)
- **THEN** each camera is driven by its own overlay and defaults to its own mode

#### Scenario: Missing or invalid config
- **WHEN** the `config.yaml` is missing or malformed
- **THEN** the system reports a clear error at startup and does not run with
  partial configuration

### Requirement: Load secrets from environment
The system SHALL load secrets (e.g. MQTT credentials, tokens) from a local
`.env` file, which is git-ignored.

#### Scenario: Secrets loaded
- **WHEN** the system starts with a valid `.env`
- **THEN** secrets are available to the running application

### Requirement: Templates for all configurable files
The repository SHALL contain a committed template/example for every configurable
file (`config.example.yaml`, `.env.example`, Ansible inventory/host_vars
examples, systemd unit template).

#### Scenario: Templates present
- **WHEN** a new configurable file or config key is added
- **THEN** a corresponding committed example/template exists

### Requirement: Per-host OpenTelemetry identity configuration
The system SHALL support configuring per-host OpenTelemetry resource attributes
via the `OTEL_RESOURCE_ATTRIBUTES` key in `.env`, and SHALL document the key in
committed templates and examples.

#### Scenario: Identity configured via .env
- **WHEN** `.env` sets
  `OTEL_RESOURCE_ATTRIBUTES=host.name=...,service.instance.id=...`
- **THEN** the exported telemetry carries those resource attributes

#### Scenario: Configurator emits identity
- **WHEN** the setup configurator generates host_vars for a target host
- **THEN** the generated `imx462_env` includes `OTEL_RESOURCE_ATTRIBUTES`
  derived from the target hostname

#### Scenario: Templates document the key
- **WHEN** the repository is inspected
- **THEN** `.env.example` and `ansible/host_vars/pi.example.yml` document the
  `OTEL_RESOURCE_ATTRIBUTES` key

