# Native auto-exposure: pilot plan

One camera, reversible at any point, no reboot. Background and design:
`openspec/changes/2026-12-22-native-auto-exposure/`. **Needs the owner's approval before
anything is deployed.**

## Camera

The spare camera, on a Pi Zero 2 W. No
room depends on it, it is alone on its Pi, and it flip-flopped 17 times in 81 minutes in
the review (another camera: 7), so an improvement shows. It covers vc4 only; a Pi 5 (pisp)
camera is the next step, not part of this pilot.

## Before (at least 24 h)

1. Note the deployed commit and keep a copy of `/opt/imx462-controller/config.yaml`.
2. Record `GET /api/cameras/0/capabilities` (sensor, gain range, `min_frame_duration_us`)
   and `GET /api/cameras/0/settings` every 5 s.
3. Do the light tests below once with today's control, as the baseline.

## Switch on

1. Deploy the merged change to this Pi only (`--limit`, `--start-at-task "Sync
   application source"`, see `AGENTS.md`). The mode is still off; check that photos and
   the stream work as before.
2. cat-watcher: turn **auto exposure off for this camera only** (existing per-camera
   setting). Without it nothing breaks, its writes just get a 409.
3. `GET /api/cameras/0/auto-exposure`: `supported` must be `true`.
4. Switch on (50 Hz mains):

   ```sh
   curl -X PUT http://<pi>:8000/api/cameras/0/auto-exposure \
     -H 'Content-Type: application/json' \
     -d '{"enabled": true, "flicker_period_us": 10000}'
   ```

5. Check `effective` in the response, and that `calibration` becomes `learned` within a
   minute of daylight and `lux` is not `null`.

A restart of the service turns it off again. Put it into `config.yaml` only after the
first good day.

## Measure

Poll `/auto-exposure` and `/settings` every second during the light tests, every 5 s
otherwise.

| Measure | How | Target |
|---|---|---|
| Lamp on/off by day | time until the picture settles | about 1-2 s |
| Lamp off, room dark | same | under 4 s |
| Lamp on during a long exposure | same | under 4 s, `restarts` +1 |
| Stability | `transitions`, `restarts` over 24 h | under 10 and under 5 without lamp use |
| Dusk and dawn | brightness of snapshots, one per minute | no visible jumps or oscillation |
| Night picture | compare with a baseline night photo | cat still recognisable |
| Limits | highest shutter and gain in `/settings` | within `effective` (gain may pass the day limit for under 1 s) |
| Live view by day | frames per second | about 30, never below 25 |
| Memory | anonymous memory + swap over 48 h | no faster growth than before |
| Mains flicker | live view under LED light | no banding |

## Roll back

Each step is enough on its own; go further only if the previous one did not help.

1. `PUT /api/cameras/0/auto-exposure` with `{"enabled": false}`: one camera restart, then
   the previous exposure is back.
2. Turn auto exposure for this camera on again in cat-watcher.
3. If `config.yaml` was changed: restore it and `sudo systemctl restart imx462-controller`.
4. Redeploy the noted commit with the same playbook command.

Roll back at once if snapshots stop, the service restarts by itself, `restarts` grows by
more than 5 in an hour, or the picture stays black or white for over 30 s.
