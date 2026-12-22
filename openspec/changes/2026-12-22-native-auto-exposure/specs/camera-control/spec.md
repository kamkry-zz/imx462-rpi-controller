## ADDED Requirements

### Requirement: Opt-in native auto-exposure
The system SHALL offer a per-camera native auto-exposure mode that is off by default
and is enabled in `config.yaml` or through the REST API. While it is off, exposure
control SHALL behave exactly as without the feature. A camera without the required
controls SHALL report the mode as unsupported and keep working.

#### Scenario: Mode not configured
- **WHEN** a camera has no `native_auto_exposure` configuration
- **THEN** no additional control is sent and `/settings` has no additional field

#### Scenario: Switched on at runtime
- **WHEN** a client sends `PUT /api/cameras/{id}/auto-exposure` with `enabled: true`
- **THEN** the camera is reconfigured once and the response reports the state and the
  effective limits

#### Scenario: Switched off again
- **WHEN** a client disables the mode
- **THEN** the exposure controls from before it was enabled are restored, or plain auto
  exposure when there were none

### Requirement: Daytime exposure limits
In the day state the system SHALL let libcamera's auto-exposure run with a configurable
shutter cap, and SHALL treat the configured gain limit as the end of the day range. The
limits in effect SHALL take the sensor mode's frame time, the sensor's gain range and
the tuning file into account and SHALL be reported by the API.

#### Scenario: Light changes within the day range
- **WHEN** the light changes and the day limits are sufficient
- **THEN** libcamera adapts the exposure without any control write or camera restart

#### Scenario: Mode slower than the shutter cap
- **WHEN** the sensor mode runs at 15 fps and the cap is 33 ms
- **THEN** the cap is raised to the mode's frame time and reported as such

### Requirement: Night hand-over
When auto-exposure stays at the day gain limit, the system SHALL switch to manual long
exposures within configurable night limits, and SHALL return to the day state when the
day range is clearly sufficient again. The hand-over SHALL use hysteresis so light near
the boundary does not toggle the state.

#### Scenario: Light switched off
- **WHEN** the room becomes too dark for the day limits
- **THEN** the shutter is lengthened first, then the gain is raised, never beyond the
  night limits

#### Scenario: Light near the boundary
- **WHEN** the light varies by a quarter stop around the day limit
- **THEN** the camera stays in the night state

#### Scenario: Recording in progress
- **WHEN** a recording is running
- **THEN** no hand-over happens until it has stopped

### Requirement: Bounded camera restarts
Native auto-exposure SHALL apply its changes with runtime controls. It SHALL restart the
camera only to leave a long exposure that is clearly too bright, and at most once per
minute.

#### Scenario: Light switched on at night
- **WHEN** a light is switched on during a 500 ms exposure
- **THEN** the camera restarts once and returns to the day state

#### Scenario: Light switched on and off repeatedly
- **WHEN** a light toggles every few seconds
- **THEN** consecutive restarts are at least one minute apart

### Requirement: Exposure ownership
While native auto-exposure is on, the system SHALL report `exposure_owner: "controller"`
in the camera settings and SHALL reject exposure changes through the controls and
snapshot endpoints with HTTP 409. Other controls SHALL still be accepted, and an
autofocus assist SHALL restore the exposure in effect before it.

#### Scenario: External tuner writes an exposure
- **WHEN** a client sends `ExposureTime` to `/controls` while the mode is on
- **THEN** the response is 409, names the endpoint that turns the mode off, and the
  exposure is unchanged

#### Scenario: Autofocus assist at night
- **WHEN** an autofocus trigger needs the assist during a long night exposure
- **THEN** the sweep runs with auto exposure and the night exposure is restored after it
