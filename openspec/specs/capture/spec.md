# Capture Specification

## Purpose

Capture still photos and record video from a selected camera.
## Requirements
### Requirement: Capture a still photo
The system SHALL capture a single still image from the selected camera and
return the encoded image file.

#### Scenario: Successful photo capture
- **WHEN** a client requests a photo from a selected camera
- **THEN** the system returns an image file (e.g. JPEG) captured from that camera

#### Scenario: Photo capture with no camera
- **WHEN** a client requests a photo but no camera is selected or available
- **THEN** the system returns an error

### Requirement: Start and stop video recording
The system SHALL start recording video from the selected camera and stop it on
demand, producing a playable video file.

#### Scenario: Start recording
- **WHEN** a client starts recording on a selected camera
- **THEN** recording begins and the system reports the recording as active

#### Scenario: Stop recording
- **WHEN** a client stops recording
- **THEN** recording stops and the system returns the path or identifier of the
  produced video file

#### Scenario: Stop when not recording
- **WHEN** a client requests to stop recording while none is active
- **THEN** the system returns an error or an idempotent no-op response

### Requirement: Persist captured media
The system SHALL store captured photos and videos in a configurable output
directory with deterministic, unique filenames.

#### Scenario: Media written to output directory
- **WHEN** a photo or video is captured
- **THEN** the media file is written to the configured output directory with a
  unique filename

### Requirement: MP4 video container
The system SHALL produce video in the MP4 container format when a remuxer is
available, falling back to raw H.264 otherwise.

#### Scenario: Video remuxed to MP4
- **WHEN** recording stops and a remuxer (ffmpeg) is available
- **THEN** the recorded video is delivered as an MP4 file and the raw stream is
  removed

#### Scenario: Fallback to raw H.264
- **WHEN** recording stops and no remuxer is available
- **THEN** the recorded video is delivered as a raw H.264 file

### Requirement: Asset gallery
The system SHALL expose captured media through an asset listing with download and
delete operations and per-file metadata.

#### Scenario: List assets
- **WHEN** a client requests the asset list
- **THEN** the system returns the captured files with filename, kind, size, and
  modification time

#### Scenario: Download an asset
- **WHEN** a client downloads an asset by filename
- **THEN** the system returns the file with a download disposition

#### Scenario: Delete an asset
- **WHEN** a client deletes an asset by filename
- **THEN** the file is removed from the output directory

#### Scenario: Path traversal blocked
- **WHEN** a client requests a filename that escapes the media directory
- **THEN** the system rejects the request

### Requirement: Single-frame snapshot
The system SHALL capture a single still with a requested total exposure time,
applying the exposure via a camera reconfigure so the result reflects the
requested exposure, and save it to the gallery. The requested exposure and gain
SHALL be positive and SHALL be clamped to the sensor's reported bounds (using
the capabilities read from libcamera when available) before being applied.

#### Scenario: Snapshot with short exposure
- **WHEN** a client requests a snapshot with a short exposure
- **THEN** the system captures a single frame at that exposure and saves it as an
  image file

#### Scenario: Snapshot with long exposure
- **WHEN** a client requests a snapshot with an exposure up to 30 s
- **THEN** the system captures a single frame at that exposure and saves it as an
  image file

#### Scenario: Snapshot outside the sensor bounds
- **WHEN** a client requests a snapshot with an exposure or gain outside the
  sensor's reported range
- **THEN** the request is clamped to the sensor's range before capture

#### Scenario: Non-positive snapshot request
- **WHEN** a client requests a snapshot with zero or negative exposure or gain
- **THEN** the system rejects the request with a validation error

### Requirement: Recording finalized on reconfiguration
The system SHALL finalize an active recording when the camera is reconfigured
(mode change, orientation flip, a control change that rebuilds the camera
configuration, return to continuous stream mode, or a snapshot) instead of
discarding it: the encoder SHALL be stopped and the recorded stream remuxed to
the configured container, falling back to the raw stream when no remuxer is
available.

#### Scenario: Mode change while recording
- **WHEN** a recording is active and a client changes the camera mode
- **THEN** the recording is stopped and finalized (MP4 when the remuxer is
  available) and the mode change proceeds

#### Scenario: Control change while recording
- **WHEN** a recording is active and a client updates controls in a way that
  reconfigures the camera (e.g. `FrameDurationLimits`)
- **THEN** the recording is finalized rather than silently dropped

### Requirement: Recording finalized on failed reconfigure and shutdown
Finalization SHALL also occur when a reconfigure fails after the encoder was
stopped, and when the application shuts down. Stop-recording and shutdown SHALL
report the final path.

#### Scenario: Failed reconfigure while recording
- **WHEN** a recording is active and the reconfigure fails (e.g. the requested
  mode cannot be configured)
- **THEN** the recording is still finalized and the raw stream is not orphaned

#### Scenario: Shutdown while recording
- **WHEN** the application shuts down while a recording is active
- **THEN** the recording is finalized and the final path is logged

### Requirement: Remux does not block the camera
Remuxing SHALL NOT hold the camera lock, so live view and control operations
continue while a recording is finalized.

#### Scenario: Live view during finalization
- **WHEN** a recording is finalized after a reconfigure
- **THEN** live-view frames continue to be delivered while the remux runs

### Requirement: Recording start failure
The system SHALL report a recording that cannot start as a conflict (HTTP 409)
with a short message naming the cause, SHALL log it as a single line without a
traceback, and SHALL leave no empty recording file and no half-started encoder
behind. The live view, photo capture and later recording attempts SHALL be
unaffected.

#### Scenario: Recording in a mode the hardware encoder cannot handle
- **WHEN** a client starts a recording while the camera runs 2304x1296 on a
  board with a hardware-only H.264 encoder
- **THEN** the response is 409 whose message names the resolution and suggests
  a smaller mode
- **AND** no empty `.h264` file remains and the camera keeps working

#### Scenario: Recording after a failed start
- **WHEN** the cause is removed (for example a smaller mode is selected) and the
  client starts a recording again
- **THEN** the recording starts and is finalized normally

### Requirement: Recording start failure message for unsupported encoder mode
When the current sensor mode exceeds what the hardware H.264 encoder supports
(more than 8192 macroblocks per frame, about 1920x1080), the HTTP 409 message
for a recording that cannot start SHALL say so and suggest a smaller mode.

#### Scenario: Mode exceeds hardware encoder limit
- **WHEN** a recording cannot start because the current sensor mode exceeds 8192
  macroblocks per frame
- **THEN** the message says so and suggests a smaller mode

