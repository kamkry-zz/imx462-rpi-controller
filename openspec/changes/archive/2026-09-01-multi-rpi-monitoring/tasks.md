## 1. Finalize tracked code changes

- [x] 1.1 Commit `.env.example`, `ansible/host_vars/pi.example.yml`,
  `scripts/configure.py`, and `tests/test_configure.py` with a message
  describing per-host OTel identity support
- [x] 1.2 Run the test suite (`pytest`) and linter (`ruff`) and confirm all
  pass, including `tests/test_configure.py` covering
  `OTEL_RESOURCE_ATTRIBUTES` generation

## 2. Documentation

- [x] 2.1 Add a short AGENTS.md note: `OTEL_RESOURCE_ATTRIBUTES`
  (host.name/service.instance.id per Pi) and that node_exporter on all Pis is
  scraped via the observability collector job `imx462-rpi`

## 3. Verification (already applied live — re-confirm)

- [x] 3.1 Confirm `up{job="imx462-rpi"}` reports one target per Pi (5 hosts now; 3 at the time of the change)
  (`raspberrypi-5-2`, `raspberrypi-zero-2w-1`, `raspberrypi-zero-2w-2`, all on
  :9100)
- [x] 3.2 Confirm app OTel metrics carry `instance="<fqdn>.example.lan"` per Pi and
  Loki log streams carry `host_name` per Pi
