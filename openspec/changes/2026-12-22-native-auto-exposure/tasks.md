## 1. Implementation

- [x] 1.1 Decision logic without camera access in `camera/native_ae.py`; verify: `python -m pytest -q tests/test_native_ae.py`
- [x] 1.2 `native_auto_exposure` per camera in `config.py`, `config.example.yaml` and `ansible/host_vars/pi.example.yml`, off by default
- [x] 1.3 `CameraWorker`: enable/disable, metadata step, ownership checks, mode change; verify: worker tests in the same file
- [x] 1.4 `GET`/`PUT /api/cameras/{id}/auto-exposure`; verify: API tests in the same file
- [x] 1.5 Full gates: `python -m pytest -q` and `ruff check .`

## 2. Documentation

- [x] 2.1 `AGENTS.md`, `docs/architecture.md`, pilot plan in `docs/native-auto-exposure-pilot.md`

## 3. Pilot (needs the owner's approval)

- [ ] 3.1 Deploy the merged change to one Pi and check `supported`, `calibration` and the effective limits
- [ ] 3.2 Run the measurements in `docs/native-auto-exposure-pilot.md` and record them on krysdom-api #2469
- [ ] 3.3 Decide: keep, adjust the limits, or roll back
