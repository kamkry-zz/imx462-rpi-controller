## ADDED Requirements

### Requirement: Running build is visible
The system SHALL report the version, OTA build number, git commit and state
(factory, trial or active) of the running controller in its API and metrics.

#### Scenario: Ansible-installed copy
- **WHEN** no OTA release is installed
- **THEN** `GET /api/version` reports build 0, state `factory` and the deployed commit

### Requirement: Updates on request with rollback
The system SHALL install a release only when an update is requested, only when its
signature is valid and only when the installed Python dependencies match it. It
SHALL keep the release only if every camera that delivered a picture before the
update delivers one afterwards, and SHALL otherwise return to the previous build.

#### Scenario: Healthy release
- **WHEN** the new build answers and all previously working cameras deliver a picture
- **THEN** it stays installed and is reported as committed

#### Scenario: Camera missing after the update
- **WHEN** a camera that worked before gives no picture within the trial time
- **THEN** the previous build runs again and the release is not tried again

#### Scenario: Restart during the trial
- **WHEN** the Pi restarts before the trial is confirmed
- **THEN** the previous build runs

#### Scenario: Active recording
- **WHEN** an update is requested while a camera records
- **THEN** nothing is installed and the running service is not restarted
