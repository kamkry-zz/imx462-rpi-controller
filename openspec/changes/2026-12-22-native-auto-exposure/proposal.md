## Why

Room exposure is driven from outside: cat-watcher takes a snapshot every few
seconds, analyses it, waits for a poll and a cooldown, then sends `AeEnable=false`
with a shutter, a gain and `FrameDurationLimits` (a snapshot about every 8.5 s, a 5 s
poll, a 15 s cooldown). Every adjustment restarts the camera because a `FrameDurationLimits` change is a full
reconfigure (184 adjustments in 81 minutes, krysdom-api #2462). libcamera's own
auto-exposure reacts within frames and needs no restart, but on its own it cannot
expose a dark room: its shutter ends at 60-120 ms (tuning file).

## What Changes

- New **opt-in** per-camera mode, `native_auto_exposure` in `config.yaml`, off by
  default. By day libcamera's AE runs with a shutter cap and a gain limit; when the
  gain limit is reached the controller takes over with long exposures and hands
  back when there is light again.
- `GET`/`PUT /api/cameras/{id}/auto-exposure` read and switch it at runtime (not
  persisted).
- `GET /settings` and the status payload carry `exposure_owner: "controller"` while
  it is on, so external tuners can leave the camera alone. Exposure writes through
  `/controls` and `/snapshot` are answered 409 meanwhile.
- Off means unchanged behaviour: no new controls are sent and no field is added to
  `/settings`.

## Impact

- Code: `camera/native_ae.py` (new, decision logic), `camera/service.py`,
  `api/routes.py`, `config.py`.
- Tests: `tests/test_native_ae.py`.
- Docs: `AGENTS.md`, `docs/architecture.md`, `docs/native-auto-exposure-pilot.md`,
  `config.example.yaml`, `ansible/host_vars/pi.example.yml`.
- Not in this change: cat-watcher (it needs to honour `exposure_owner`), the web UI,
  and any deployment. The pilot covers one camera and needs the owner's approval.
