# Live View Specification

## Purpose

Stream a live view of a camera and push status/control updates to clients.
## Requirements
### Requirement: MJPEG live view

The system SHALL expose a continuous MJPEG stream of the selected camera via
HTTP multipart/x-mixed-replace.

#### Scenario: Client subscribes to live view
- **WHEN** a client requests the live-view stream for a selected camera
- **THEN** the system responds with a continuous MJPEG stream of frames from that
  camera

#### Scenario: Live view for unavailable camera
- **WHEN** a client requests live view for a camera that is not connected
- **THEN** the system returns an error instead of a stream


### Requirement: Live view stream configuration

The camera SHALL be configured with a `main` stream (full resolution, for stills
and recording) and a `lores` stream (downscaled, for MJPEG) only — the stream
configuration SHALL NOT include a raw stream, since picamera2's default raw
stream crashes the previous-generation (vc4) camera pipeline.

#### Scenario: Stream starts on a previous-gen board
- **WHEN** a client requests live view on a previous-generation (vc4) platform
  board (e.g. Raspberry Pi Zero 2 W)
- **THEN** the camera starts with `main` and `lores` streams only and the MJPEG
  stream runs without a pipeline crash


### Requirement: Fixed MJPEG bitrate

The MJPEG encoding bitrate SHALL be fixed and independent of the sensor mode and
its frame rate, so live-view quality does not degrade in low-framerate modes
(e.g. the 4K mode of the Camera Module 3 Wide).

#### Scenario: Live view quality stable across modes
- **WHEN** a client watches live view in a low-framerate sensor mode (e.g.
  4608x2592 at ~14 fps)
- **THEN** the MJPEG stream uses the same fixed bitrate as in other modes and
  does not show bitrate-driven compression artifacts


### Requirement: Persistent MJPEG feed path

Each camera SHALL use a single persistent MJPEG feed path for the worker's
lifetime: tearing the encoder down (e.g. while reconfiguring the camera) SHALL
NOT create additional feed workers, and the feed SHALL resume when the encoder
is recreated.

#### Scenario: Stream continues across reconfigurations
- **WHEN** a client is watching live view and the camera is reconfigured (mode,
  flip, or control change)
- **THEN** the stream resumes without the client reconnecting and no additional
  feed worker is created per reconfigure


### Requirement: Stream subscription does not stall requests

Subscribing to and unsubscribing from a stream SHALL NOT stall the application's
request handling while camera operations are in progress, so one busy camera
cannot freeze other streams, status pushes, or requests.

#### Scenario: Busy camera does not stall other clients
- **WHEN** one camera is busy with a long capture or recording finalization
- **THEN** other cameras' streams, status pushes, and requests continue to be
  served

### Requirement: WebSocket status and control push
The system SHALL provide a WebSocket endpoint that pushes live status (camera
state, capture state, health, current gain/exposure, and connected client
addresses) to connected clients.

#### Scenario: Client receives status updates
- **WHEN** a client connects to the WebSocket endpoint and camera state changes
- **THEN** the client receives a status update over the socket

#### Scenario: Multiple simultaneous clients
- **WHEN** more than one client is connected to the WebSocket endpoint
- **THEN** every connected client receives status updates

### Requirement: Fullscreen live view
The system SHALL allow a client to expand the live view to fullscreen.

#### Scenario: Toggle fullscreen
- **WHEN** a client activates fullscreen on the live view
- **THEN** the live view expands to fill the screen and can be exited back to the
  embedded view

### Requirement: Single-frame capture mode
The system SHALL allow a client to switch the live view between continuous
streaming and an at-rest single-frame mode, showing a single captured frame in
place of the continuous feed.

#### Scenario: Enter single-frame mode
- **WHEN** a client enables single-frame mode
- **THEN** the continuous feed is stopped and the camera is left at rest

#### Scenario: Capture a single frame
- **WHEN** a client triggers a capture in single-frame mode
- **THEN** the system takes one still and displays it in the live-view window

#### Scenario: Return to continuous feed
- **WHEN** a client disables single-frame mode
- **THEN** the continuous live view is restored

#### Scenario: Auto-enter for long exposures
- **WHEN** a client selects a shutter speed longer than 2 seconds
- **THEN** the system automatically switches to single-frame mode

