# AGENTS.md

Directives for AI coding sessions in this repo. GitHub Issues own what is planned and its status;
OpenSpec (`openspec/`) owns the specs and designs; `openspec/project.md` holds the full stack/domain context.

## Delivery in this repo: pull requests (HARD RULE)

Every change goes through a pull request (decision 2026-12-16, kamkry-zz/krysdom-api#2386).
This overrides the "direct commit" default in the section below. The ruleset asks for one
approval and five green checks; pushes by the repo owner's account **bypass it
without an error**, so never `git push origin HEAD:main`. Branch
`<kind>/<issue>-slug`, `gh pr create`, wait for the checks, then leave the merge to
Kamil or Ewa. Deploy to the Pis only what is merged.

## Work tracking in GitHub Issues (HARD RULE)

GitHub Issues are the **source of truth** for planned, running and finished work: no AI session works without
a tracked issue (bot PRs, e.g. Renovate, are exempt). `GT="$HOME/gitRepos/repo-settings/tools/gh_track.py"`,
set in the same command that uses it ("permission denied": `git pull` repo-settings). Details:
`~/gitRepos/repo-settings/docs/ISSUE-TRACKING.md`. New machine or developer (also Ewa): clone
`kamkry-zz/repo-settings` there, run `$GT doctor`, then `$GT install` if it reports gaps, and restart.

- **Start:** `$GT status`; continue the matching issue, adopt an UNTRACKED one
  (`$GT adopt N --model <id> --effort <level>`), or
  `$GT open --title … --kind feature|fix|chore|experiment|task --model <id> --effort <level> [--repos a,b]`
  (`--epic`, `--parent N`). Titles: `[type] [repo, repo…] text`, every repo the work touches, this one first,
  or `[all repos]` (`$GT retitle N --repos a,b` fixes it).
- **On every model/effort switch:** `$GT model N --model <id> --effort <level> --reason "…"`.
- **Delivery (HARD RULE), don't ask "PR or local":** run the repo's local gates (named in its `AGENTS.md`) as
  `$GT run N --label local-ci -- <command>`, commit to the default branch with `Refs #N`, push,
  `$GT link N --commit SHA`. `[skip ci]` only if the local run did everything the push pipeline would.
  Isolated or parallel work: `$GT branch N slug --prefix feat|fix|chore|exp --worktree`, rebase, then
  `git push origin HEAD:<default>` (fast-forward only).
- **A PR is the absolute last resort:** only if the repo requires it (curriculumV, ha-blueprints,
  imx462-rpi-controller; repo-settings for non-owners), the local gates cannot run, or the user asks; record
  why (`$GT ref N --kind decision`). Branch `<kind>/<N>-slug`, `Refs #N` in the description (`Part of #N` if
  several PRs share the issue), `$GT link N --pr P`.
- **Parallel sessions:** each extra session or worktree runs `$GT session N --branch <b> --role <what>`;
  sessions never share a branch.
- **Record:** `$GT milestone N "…"` (plan agreed, tests green, landed or PR opened, CI result, hand-off);
  every deliverable (design, doc, diagram, screenshot, report):
  `$GT artifact N --title … (--file PATH | --url URL)`; decisions, incidents, deploy outcomes:
  `$GT ref N --kind decision|incident|deploy|doc --text …`.
- **openspec repos:** one issue per change, `$GT open … --openspec <name>` before writing the proposal
  (`$GT adopt-openspec --model … --effort …` backfills); archive the change before closing.
- **Finish:** `$GT refresh N --final`, then `$GT close N` (a direct commit never closes it; a merged PR does,
  except epics and unarchived openspec changes).
- **No helper:** keep model/effort, CI results and links by hand in one comment with `gh`; never skip the issue.

## Subagent models

Subagents default to Sonnet (`CLAUDE_CODE_SUBAGENT_MODEL`), Explore to Haiku.
When delegating design trade-offs, open-ended incident or hardware debugging,
changes that risk data loss or lockout, or code review, pass the model `opus`
and effort `high` explicitly. Everything else uses the defaults (no model, no
effort), including scoped checks of one service or diff and rollout checks;
retry on `opus` only if the default model gets stuck. Name models by alias
(`opus`, `sonnet`, `haiku`), not by version, so new releases apply by themselves.
`gh_track install` sets the defaults on every developer machine; `doctor`
checks them and that Claude Code is new enough for the current models.

## Hardware
Before overlay, sensor, boot, memory, logging or recording work read
`docs/hardware.md` (facts that are hard-won; do not re-derive them). Always:
- The IMX462 uses the **`imx290`** overlay, not `imx462`. The `camN` suffix is
  **Pi 5 (pisp) only**; on csi boards `cam0` selects an empty bus.
- Min frame duration is per-mode (`1/framerate`): never hard-code a 60 fps floor.
- Keep log volume low: never log a successful routine request at INFO to the
  console; a camera that fails to open is a 503 and one log line, no traceback.
- Do not remove the service memory guard (`MemoryHigh`/`MemoryMax`/`MemorySwapMax`).
- **Never interrupt a Pi 5 bootloader (EEPROM) update**, and pause cat-watcher's
  power-cycling before any reboot (see Commands).

## Architecture constraints
Read `docs/architecture.md` ("Constraints and pitfalls") before changing camera,
streaming, recording or telemetry code. Always:
- One process owns all cameras, one Picamera2 instance and thread per camera.
- REST-first; the frontend is a thin client. SOAP/gRPC are rejected; MQTT is
  telemetry-only.
- `create_video_configuration` must be called with `raw=None` (vc4 SIGABRT).
- Never recreate the MJPEG feed thread per reconfigure.
- Never drop the raw recording path in teardown, and never run ffmpeg while
  holding the camera lock.
- MQTT uses `connect_async()` + `loop_start()`.
- The OTLP endpoint must be reachable from the Pi, not a `*.svc` name.

## Camera controls & hardware limits
Before changing exposure, gain, white balance, snapshot, autofocus or
auto-exposure code read `docs/camera-controls.md`. Always:
- ISO = gain x 100; `ExposureTime` is paired with `FrameDurationLimits`.
- `AfTrigger` is a transient command: never store or re-bake it.
- Never block on the camera lock in the metadata thread (`_native_ae_step`).
- **Native auto-exposure is off on every Pi since 2026-12-24** (owner decision,
  krysdom-api #2559; cat-watcher owns exposure). Do not enable it without asking
  Kamil.

## Configuration & secrets
- **Per-host observability identity:** every Pi sets `OTEL_RESOURCE_ATTRIBUTES`
  (`host.name=<fqdn>,service.instance.id=<fqdn>`) under `imx462_env` (the
  configurator derives it from the hostname). `service.name` stays
  `imx462-rpi-controller` on all hosts (the Grafana dashboard queries it); the
  per-host split shows as Prometheus `instance` and Loki `host_name`.
  `node_exporter` (:9100) on every Pi is scraped by the observability
  collector job `imx462-rpi` (krysdom-api chart).
- **App only:** the Ansible playbook deploys the controller (overlay, packages
  it needs, venv, config, unit). Never add host-level firewall, sshd or
  OS-wide policy tasks here; those are owned by the separate infrastructure
  repo, so two repos never write the same host files.
- Non-secret values → `config.yaml`. Secrets → local `.env` (git-ignored).
- Every configurable file must have a committed template/example
  (`config.example.yaml`, `.env.example`, Ansible inventory/host_vars examples,
  systemd unit template). Add a template whenever you add a config key.
- Captured media lives in `capture.output_dir` (`/var/lib/imx462-controller/media`
  by default) and is exposed via `/api/assets` (list / download / delete, with
  filename+kind+size+modified metadata, traversal-safe).
- For a fresh Pi, generate the local (git-ignored) Ansible inventory + host_vars
  with `python3 scripts/configure.py` (interactive, masked secrets; JSON answers
  file + `--yes` for scripting).
- License: Apache-2.0 (see LICENSE). Never commit secrets, `config.yaml`,
  `.env`, `ansible/inventory.ini`, or `ansible/host_vars/*` (except `*.example.yml`).

## Commands
- Setup configurator: `python3 scripts/configure.py`
  (stdlib-only; writes git-ignored `ansible/inventory.ini` +
  `ansible/host_vars/<hostname>.yml`; run on the deploy machine before Ansible).
- Deploy: `ansible-playbook -i ansible/inventory.ini ansible/playbook.yml` (SSH by
  IP, keys pre-exchanged). **The home Pis** accept only OpenBao SSH certificates
  for `admin` (sudo) since 2026-12-16: set `ansible_user=admin` in your
  `inventory.ini` and sign a certificate first (ansible-playbooks `docs/host-hardening.md`,
  "Workstation login for IoT runs"). A deploy also needs that `bao login`: `ansible/roles/app/tasks/ota.yml`
  reads the OTA signing key from OpenBao. To ship only app code, without the apt
  upgrades and boot files: `--start-at-task "Sync application source"`, one Pi at
  a time with `--limit`. Inventory/host_vars are git-ignored; use the `*.example`
  files as templates.
- **Pause cat-watcher's auto power-cycling before anything that reboots a Pi or
  touches its firmware, bootloader or SD card.** cat-watcher (krysdom-api)
  power-cycles a camera's Tuya socket when its snapshots stop, so a reboot that
  takes more than a few minutes gets the power cut (it interrupted the Pi 5
  bootloader update above). On the cat-watcher **Devices** page press
  *Pause 30 min* on the Pi's socket (or `POST /api/power/<id>/pause` with
  `{"minutes": 30}`; ids `u15` = raspberrypi-5-1, `u12` = raspberrypi-zero-2w-2);
  it expires by itself. Procedure and incident notes: cat-watcher
  `TROUBLESHOOTING.md` APP-06.
- Frontend design: use the `ui-ux-pro-max` skill; run its search scripts with
  `python3 ~/.agents/skills/ui-ux-pro-max/scripts/search.py ...` (user-global
  skill, not in this repo; see the skill).

## Version and OTA updates (krysdom-api#2630)
- `GET /api/version`, the metric `imx462.build.info` and the OTel resource
  `service.version` name the running build and commit. `build` 0 = the factory
  copy (installed by Ansible).
- **Releases** (iot-registry app `imx462-controller`) hold only
  `src/imx462_controller/`. `ota/imx462_ota.py` runs them through `PYTHONPATH` on
  top of the Ansible venv. `config.yaml`, `.env`, overlays, dependencies, the unit
  and the updater itself never ship in one: change those with Ansible.
- **No timer, on purpose** (decision Kamil, 2026-12-29): a Pi updates only when
  somebody starts `imx462-ota.service` (iot-registry "Check for update"). It takes
  the newest release, restarts the app and keeps the build only if every camera
  that delivered a picture before does so again within 3 minutes; otherwise the
  previous build returns and the bad one is not tried again.
- **Publish** (only when asked, only merged code):
  `python3 tools/ota_publish.py --notes "…"` (dry run), then `--upload`.
- **A dependency change in `pyproject.toml`** changes the release fingerprint; the
  Pis refuse it until Ansible has rebuilt their venv.
- **An Ansible deploy returns the Pi to the factory copy** (`imx462_ota.py reset`),
  so publish the same commit afterwards if the Pis should follow releases again.
  Otherwise the next check installs the newest, possibly older, release.
- New file types in the package must be added to `PATH_RE` (updater, by Ansible
  first) and `SHIPPED` (publisher); a test guards this.
- On a Pi: `sudo python3 /opt/imx462-ota/imx462_ota.py status`,
  `journalctl -u imx462-ota`.

## Development workflow
- All work is planned via OpenSpec (`spec-driven`): propose → specs → design → tasks,
  then apply. Start changes with `/openspec-propose`, implement with
  `/openspec-apply-change`, finalize with `/openspec-archive-change`.
- The OpenSpec 2.x skills (`openspec`, `openspec-propose`, `-explore`,
  `-apply-change`, `-update-change`, `-sync-specs`, `-archive-change`) are
  generated for Claude Code into `.agents/skills/` (linked from
  `.claude/skills/`). They need OpenSpec CLI >= 2.4.1 (Node >= 22.20); regenerate with `openspec update`,
  never edit by hand.
