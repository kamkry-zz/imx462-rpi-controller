# Deployment

## Prerequisites

- Target Raspberry Pi (3/4/5, Pi Zero 2 W) running Raspberry Pi OS **Bookworm
  (Debian 12) or Trixie (Debian 13)**.
- SSH access by IP with passwordless sudo. The home Pis accept only `admin` with
  an OpenBao SSH certificate (`ansible_user=admin`; see `AGENTS.md`, "Commands").
- Host-level configuration (firewall, SSH hardening, OS update policy) is **out
  of scope** for this playbook: manage it with your infrastructure tooling. If
  the host runs a default-deny firewall, allow TCP **8000** (web UI / API) from
  the clients that use it (e.g. cat-watcher).
- A reachable MQTT broker and an externally-reachable OTLP endpoint (the k3s
  collector `otel-collector.observability.svc` is cluster-internal; expose it via
  Gateway/NodePort before deploying).

> **Platform-aware overlays:** the playbook detects the camera platform from the
> device model. On Pi 5 (pisp) each overlay line carries the `camN` suffix; on
> previous-gen boards (Pi 3/4, Zero 2 W) the suffix is omitted so the overlay's
> default (Unicam 1, the standard camera connector) applies — `cam0` on those
> boards would select the Compute Module CSI0 layout instead. The vendor IMX462
> tuning file is installed only on Pi 5.

### IMX415 (4K) notes

- The Inno Maker **CAM-MIPI-IMX415** is driven by the mainline **`imx415`**
  overlay and stock libcamera tuning — no vendor driver or tuning files.
  Requires a current OS: the kernel must ship `imx415.dtbo` (rpi-6.6.y /
  Bookworm or newer) and libcamera must ship `imx415.json` for the host's
  pipeline. The playbook **fails fast** with an upgrade hint when these are
  missing.
- The sensor reads out its full 3864x2192 array (RAW10) at every output size,
  so 2-lane boards (Pi 3/4, Zero 2 W) are bandwidth-bound to **~15 fps**. The
  UI offers 4K profiles at 15 and 30 fps; the 30 fps profile only reaches its
  rate on a 4-lane port (Pi 5 CAM1) with `overlay_params: "4lane"` — elsewhere
  libcamera silently clamps it to the 2-lane ~15 fps ceiling.
- When an imx415 camera is configured the playbook sets `camera_auto_detect=0`
  in `config.txt` (vendor requirement). Deployments without an imx415 are not
  touched.
- Switching the sensor on a board (e.g. imx290 → imx415) is handled by editing
  host_vars and re-running the playbook + reboot: the role replaces the overlay
  line and removes the stale bare overlay of the previous sensor.

## Deploy

1. Generate the local Ansible inventory and host_vars (recommended):

   ```sh
   python3 scripts/configure.py
   ```

   This interactive, stdlib-only tool walks through the target, camera count,
   application, MQTT, and OpenTelemetry questions (secrets are masked during
   input) and writes the git-ignored `ansible/inventory.ini` and
   `ansible/host_vars/<hostname>.yml`. For scripting/CI, provide a JSON answers
   file:

   ```sh
   python3 scripts/configure.py --answers-file answers.json --yes
   ```

   Alternatively, copy the templates manually and edit:

   ```sh
   cp ansible/inventory.ini.example ansible/inventory.ini
   cp ansible/host_vars/pi.example.yml ansible/host_vars/<hostname>.yml
   ```

   Edit the target IP, camera count, config values, and secrets. For
   production, encrypt the secrets in host_vars:

   ```sh
   ansible-vault encrypt ansible/host_vars/<hostname>.yml
   ```

2. Run the playbook:
   ```sh
   ansible-playbook -i ansible/inventory.ini ansible/playbook.yml
   ```
   This installs `python3-picamera2`, creates the app venv
   (`--system-site-packages` so picamera2 is importable), renders `config.yaml`
   and `.env`, installs the systemd unit, and applies the per-camera dtoverlay
   (e.g. `imx290` for the IMX462, `imx708` for a Camera Module 3, `imx415` for
   a 4K IMX415 module).

3. Reboot to activate the dtoverlay. First pause cat-watcher's auto
   power-cycling for the Pi's socket, or a slow reboot gets the power cut
   (`AGENTS.md`, "Commands"):
   ```sh
   ssh <host> sudo reboot
   ```

4. Verify:
   ```sh
   ssh <host> rpicam-hello --list-cameras        # shows cam0 (and cam1)
   ssh <host> systemctl status imx462-controller
   ```
   The web UI is served on `http://<host>:8000/`.

> **Secrets:** `config.yaml`, `.env`, `ansible/inventory.ini`, and
> `ansible/host_vars/<hostname>.yml` are git-ignored. Never commit them. Only
> the `*.example` templates belong in the repository.

## Over-the-air updates

After the first Ansible deploy, code-only releases install from iot-registry
("Check for update" on the device page) and roll back by themselves when a camera
does not come back. Rules and commands: `AGENTS.md`, "Version and OTA updates".
The deploy needs the signing key from OpenBao, so run `bao login` first.

## Rollback

1. Stop and disable the service:
   ```sh
   ssh <host> sudo systemctl disable --now imx462-controller
   ```
2. Remove the dtoverlay lines from `/boot/firmware/config.txt` (or
   `/boot/config.txt` on legacy) and reboot.
3. Optionally remove `/opt/imx462-controller` and the systemd unit file.

The systemd unit has `Restart=on-failure`, so a crashed service restarts
automatically; check `journalctl -u imx462-controller` for logs.
