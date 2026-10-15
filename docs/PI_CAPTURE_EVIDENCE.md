# Pi capture evidence - Phase 2A

Updated 2026-10-15 (Asia/Calcutta). **The manual transfer completed, all 14
transferred files match the recorded Pi-before/Windows/Pi-after SHA-256 values,
and the preferred real recording was inspected successfully.** All 2,995 AVI
frames decode and match its 2,995 camera records. TFmini contains 14 explicitly
invalid readings; a finalized recording does not make every sample valid.

This document supersedes the earlier access-blocked status. The user ran the
provided password-based transfer helper in their own VS Code terminal. Codex
then inspected only the local copies in `A:/adas/bike-adas-integrated`. The
senior's clone, external `A:/adas/main.py`, and Pi recorder/service were not
modified. No new recording or service-control command was executed for this
phase; no packages, weights, remote or push were added.

## Baseline and evidence chain

- Existing local baseline: `f71be7923a4e8e15c27dbace0f29fd13ada7e052`,
  `Establish integrated scaffold and preserve upstream audit baseline`.
  It was not repeated. All 12 analysis files still match the byte lengths and
  SHA-256 inventory in [SOURCE_PROVENANCE.md](SOURCE_PROVENANCE.md).
- Actual connection target: `bikepi@10.119.93.159`; reported hostname `bikepi`,
  UID 1000, installation `/home/bikepi/bike_adas`.
- The user authenticated interactively. No password was placed in chat, source,
  arguments or evidence files. Initial hostname resolution and unattended-auth
  failures were overcome by this manual transfer; they do not invalidate the
  subsequent inspected reports.
- The endpoint's first-use ED25519 fingerprint was
  `SHA256:/xHhzGdSfDyR1dgkZuMoAiqhx8r0r6dmf9E2a+ANpTE`, kept in this repo's
  private `.git/pi_known_hosts`. This identifies the observed endpoint and is
  not an independently vouched hardware identity.
- Raw read-only reports are ignored local artifacts under
  `outputs/pi_capture_transfer/`: `inventory.json`, `remote_before.json`,
  `local_hashes.json`, `remote_after.json`, and `inspection.json`.
- Remote before/after reports contain matching path, size, mtime and SHA-256 for
  each selected file. Windows bytes were independently rehashed before and after
  inspection and still match. **Zero differences across all 14 files.**
  No source or recording file was edited while inspecting it.

## Verified recorder, launcher and service

The actual copied entry point is `pi_recorder/main.py` (595 lines, SHA-256 below).
It is distinct from the external candidate discussed in the Phase 1 audit.
No local candidate or backup script was substituted. The entry starts independent
camera, RPLIDAR, TFmini and MPU6050 threads, records UTC/elapsed time and finalizes
its manifest on shutdown (`pi_recorder/main.py:L485-L595`).

The installed unit `/etc/systemd/system/bike-adas.service` was copied to
`pi_recorder/systemd/bike-adas.service`. Its bytes equal the installation's
`bike-adas.service` template. The read-only `systemctl show` result reported:

```text
Id=bike-adas.service
FragmentPath=/etc/systemd/system/bike-adas.service
User=bikepi
WorkingDirectory=/home/bikepi/bike_adas
ExecStart=/bin/bash /home/bikepi/bike_adas/record.sh 600
ActiveState=inactive
MainPID=0
```

No associated live recorder process was found in the saved inventory. The source
README says an ended bounded run normally becomes inactive; this snapshot is
not evidence of a currently running capture or its historical exit status
(`pi_recorder/RUNNER_README.md:L29-L42`). No unit was restarted, enabled, edited
or reinstalled. The unit's `Restart=on-failure`, 5-second delay, 30-second stop
limit and 3-start/120-second limit are preserved
(`pi_recorder/systemd/bike-adas.service:L1-L17`).

Launch chain verified from the actual files:

1. `record.sh` uses `${BIKE_PYTHON:-/home/bikepi/bike-venv/bin/python}`, validates a
   positive duration, required model/source files, device paths, separate serial
   ports, at least 1 GiB free space and a nonblocking recording lock
   (`pi_recorder/record.sh:L5-L70`). It detects CP2102 `10c4:ea60` for RPLIDAR and
   CH340 `1a86:7523` for TFmini, with environment overrides and fallback ports.
2. It executes the interpreter with `main.py --seconds <duration> --save-video
   --stop-on-sensor-error --device <camera> --lidar-port <port> --tfmini-port <port>`
   (`pi_recorder/record.sh:L72-L77`). The observed service duration is 600 seconds.
3. `run_recording.py` is an additional convenience launcher: it starts the service,
   waits up to 15 minutes, checks service result and new manifest/file existence,
   then prints output paths. It does not itself capture sensors
   (`pi_recorder/run_recording.py:L16-L124`). It was copied, not executed here.
4. `install-service.sh` copies the unit and starts a capture; it was copied as
   supporting source and **was not run** (`pi_recorder/install-service.sh:L10-L22`).

The exact installed service command is verified above. Copied documentation
lists `sudo systemctl start bike-adas`, foreground `bash ~/bike_adas/record.sh 60`,
and the convenience script documents `./run_recording.py`. These are recorded
entry points, not proof of which exact historical shell command the user typed
for this run. No shell history or journal was collected, and no invocation was
re-run to manufacture evidence.

### Source/configuration inventory

Pi root files retain their relative paths under `pi_recorder/`; the installed
unit is separately retained under `systemd/`. Original comments/documentation
and bytes are preserved. No model weights, virtual environment, backup script,
credential file, recording or cache was copied into this directory.

| Copied path | Bytes | SHA-256 (Pi before = Windows = Pi after) |
| --- | ---: | --- |
| `pi_recorder/main.py` | 25270 | `bca0a6e7472332e08ed13048768e4786bd4c5838c97357abd332da1fa12ade3e` |
| `pi_recorder/record.sh` | 2788 | `e7bb015609391c6412ee54f1ac4b6e329b97be2eebd409b27d56f599baeb9e3a` |
| `pi_recorder/run_recording.py` | 5196 | `8b794bed88d855b1edfa303a20bf64595de078c7807ef6e265c5ff260782813a` |
| `pi_recorder/RUNNER_README.md` | 2476 | `cf9a50b3b9c42fb88a1cb697d00735a0b55989f48adacd17c3b8486d72af1611` |
| `pi_recorder/install-service.sh` | 797 | `df549166c185493b70bc9089336e5c9452fa04e9097c2ec2dd86089a634d11e2` |
| `pi_recorder/bike-adas.service` | 349 | `ba2039630bb49a7f07d80e77a7b6eba7494d25115dec5e60c55829e42a1ce049` |
| `pi_recorder/deploy.prototxt` | 44667 | `2d180f723b3109e21f8287f6b3c691390d07b60eed998327cd3259ffa0e50608` |
| `pi_recorder/systemd/bike-adas.service` | 349 | `ba2039630bb49a7f07d80e77a7b6eba7494d25115dec5e60c55829e42a1ce049` |

Remote modes were 0664 for the installation source/text files except
`run_recording.py` (0775); the installed service was 0644. Those original modes
are recorded in the transfer reports. Windows executable-bit preservation is
not being claimed; `record.sh` is explicitly invoked with bash by the unit.

### Dependencies and model boundary

The launcher selects the existing `/home/bikepi/bike-venv/bin/python`, unless
`BIKE_PYTHON` overrides it (`pi_recorder/record.sh:L6`). Required non-stdlib imports
are OpenCV (`cv2`), `rplidar`, pyserial (`serial`), and `smbus2`, with a fallback
to `smbus` (`pi_recorder/main.py:L239-L245,L275-L298,L374-L384`). Other imported
modules are Python standard library. No frozen package-version inventory was
provided, and no packages/environment were copied or installed here.

The camera uses OpenCV Caffe DNN with `deploy.prototxt` and
`mobilenet_iter_73000.caffemodel` beside the script
(`pi_recorder/main.py:L375-L384`). The copied architecture declares MobileNet-SSD
with 1x3x300x300 input (`pi_recorder/deploy.prototxt:L1-L9`). The model weights
were deliberately not transferred or downloaded; their exact revision/hash
remains unrecorded. This successful camera stream is evidence that the run's
camera/model path produced output, not a new model-quality evaluation.

## Real recording and original manifest

Run `20261015_172011_118055` is preserved under:

```text
data/real_runs/20261015_172011_118055/
```

All six original files exist, are nonempty, total **149,221,793 bytes**, and match
the Pi hashes before/after transfer and Windows before/after inspection.
`.gitignore:2:**/data/*` excludes even the original JSON manifest, not just video
or JSONL extensions. `git ls-files -- data outputs` lists only the two baseline
`.gitkeep` files. Model weights are also excluded by `*.caffemodel`. No capture
was force-added to Git.

| Original filename | Bytes | SHA-256 |
| --- | ---: | --- |
| `20261015_172011_118055_run_info.json` | 1621 | `2b8db740ac1814a5b4258c47dbe25b781b8afb046d2d56d67e55202a8738da98` |
| `20261015_172011_118055_camera.jsonl` | 689728 | `7d01a8ec7818594fa4d53d771c4368e3ab299d03d02ecc3a836cc7855d0f953d` |
| `20261015_172011_118055_rplidar.jsonl` | 9662033 | `87153b2e1306103e797fe677c5b2ddfa31327926701fca29073165c375a9a72f` |
| `20261015_172011_118055_tfmini.jsonl` | 7752355 | `5ddffe91bfb5e0a140b4191f91baa666de3da65ba7a427ad93b610146a126ef8` |
| `20261015_172011_118055_mpu6050.jsonl` | 1865090 | `7817b77a3765e1289015ff875a1e81adacb74e872373b720788e37c3066b38e3` |
| `20261015_172011_118055_annotated.avi` | 129250966 | `f843ec53af4e58a824909086168190fc21bbc068b84d7813e524416413191edc` |

Manifest field names are exactly `started_utc`, `folder`, `settings`, `files`,
`video`, `notes`, `ended_utc`, `final_status`. The complete field values are:

```json
{
  "started_utc": "2026-10-15T11:50:11.118+00:00",
  "folder": "/home/bikepi/bike_adas",
  "settings": {
    "seconds": 600.0,
    "device": "/dev/video0",
    "lidar_port": "/dev/ttyUSB1",
    "tfmini_port": "/dev/ttyUSB0",
    "i2c_bus": 1,
    "imu_address": 104,
    "imu_hz": 20.0,
    "camera_fps": 5.0,
    "width": 640,
    "height": 480,
    "confidence": 0.45,
    "all_objects": false,
    "save_video": true,
    "stop_on_sensor_error": true,
    "http_port": 8000,
    "no_camera": false,
    "no_lidar": false,
    "no_tfmini": false,
    "no_imu": false
  },
  "files": {
    "camera": "20261015_172011_118055_camera.jsonl",
    "mpu6050": "20261015_172011_118055_mpu6050.jsonl",
    "rplidar": "20261015_172011_118055_rplidar.jsonl",
    "tfmini": "20261015_172011_118055_tfmini.jsonl"
  },
  "video": "20261015_172011_118055_annotated.avi",
  "notes": [
    "All distances are independent readings, not camera-to-LiDAR fusion.",
    "RPLIDAR closest_m_360 can come from any direction.",
    "MPU-6050 uses +/-4g and +/-500 deg/s; no orientation calibration."
  ],
  "ended_utc": "2026-10-15T12:00:15.062+00:00",
  "final_status": {
    "camera": {
      "status": "ok",
      "error": null,
      "last_utc": "2026-10-15T12:00:11.906+00:00"
    },
    "rplidar": {
      "status": "ok",
      "error": null,
      "last_utc": "2026-10-15T12:00:11.914+00:00"
    },
    "tfmini": {
      "status": "ok",
      "error": null,
      "last_utc": "2026-10-15T12:00:11.937+00:00"
    },
    "mpu6050": {
      "status": "ok",
      "error": null,
      "last_utc": "2026-10-15T12:00:11.904+00:00"
    }
  }
}
```

The manifest spans **603.944 seconds**, including startup/finalization:
2026-10-15 **17:20:11.118 to 17:30:15.062 Asia/Calcutta**
(11:50:11.118 to 12:00:15.062 UTC). The first valid sensor records arrive later,
and the last samples precede `ended_utc` by about 3.125-3.158 seconds. Main's
2-second duration checks and cleanup/thread joins explain why nominal duration,
recorded sample spans and final manifest duration are different concepts
(`pi_recorder/main.py:L547-L583`). This is a finalized capture, not a guarantee
of every hardware sample or the exact historical process exit code.

Actual serial ports in this run are **RPLIDAR `/dev/ttyUSB1` and TFmini
`/dev/ttyUSB0`**, opposite the launcher's hardcoded fallback assignments.
The manifest records the chosen ports; use these as this run's evidence instead
of assuming USB numbering is stable.

## JSONL counts, schemas, timestamps and rates

Every physical line is nonempty and parses as a JSON object: no malformed or
truncated JSONL records, blank lines or missing top-level fields were found.
Each stream has a single consistent top-level key set. All last UTC timestamps
match that sensor's `final_status.last_utc`. No backward or duplicate timestamps
were observed in either the UTC or elapsed clock within any stream.

Observed rate is `(record_count - 1) / (last_elapsed - first_elapsed)`, not a
configured rate or a sample count divided by the whole manifest duration.
Elapsed values are seconds after the shared recorder start:

| Stream | Records | First elapsed s | Last elapsed s | Span s | Observed Hz |
| --- | ---: | ---: | ---: | ---: | ---: |
| camera | 2,995 | 1.807 | 600.788 | 598.981 | 4.998489 |
| rplidar | 4,684 | 1.949 | 600.797 | 598.848 | 7.820014 |
| tfmini | 59,323 | 0.799 | 600.820 | 600.021 | 98.866540 |
| mpu6050 | 11,962 | 0.871 | 600.787 | 599.916 | 19.937791 |

| Stream | Interval min ms | Median ms | P95 ms | Max ms |
| --- | ---: | ---: | ---: | ---: |
| camera | 165.000 | 200.000 | 201.000 | 201.000 |
| rplidar | 119.000 | 128.000 | 130.000 | 136.000 |
| tfmini | 4.000 | 10.000 | 11.000 | 16.000 |
| mpu6050 | 46.000 | 50.000 | 51.000 | 56.000 |

None of the four streams has a >0.5-second logged interval. This does not prove
zero hardware-level drops: camera/sensor buffering and pre-log filtering are
not observed by these logs. The shared elapsed overlap is 1.949-600.787 s
(598.838 s); startup availability differs between sensors.

| Stream | Actual top-level field names |
| --- | --- |
| camera | `detections`, `elapsed_s`, `frame_index`, `height_px`, `ts_utc`, `width_px` |
| rplidar | `closest_m_360`, `elapsed_s`, `point_count`, `point_fields`, `points`, `ts_utc` |
| tfmini | `distance_cm_raw`, `distance_m`, `elapsed_s`, `strength`, `ts_utc`, `valid` |
| mpu6050 | `accel_g`, `chip_temperature_c`, `elapsed_s`, `gyro_dps`, `ts_utc` |

`ts_utc` is a timezone-aware ISO 8601 string at millisecond precision;
`elapsed_s` is a numeric monotonic elapsed timestamp rounded to milliseconds
(`pi_recorder/main.py:L38-L43`). In this run UTC-minus-manifest-start-minus-elapsed
residuals lie roughly in [-1,0] ms for camera/RPLIDAR/IMU and [-3,0] ms for
TFmini. These host receipt stamps are not hardware/exposure/per-beam timestamps.
Millisecond rounding/sequential clock calls constrain alignment precision; no
cross-sensor alignment, interpolation, calibration or conversion was performed.

### Camera

- Exactly **2,995** records with indices **1 through 2,995**, no gaps, duplicates
  or reordered steps; dimensions are **640x480 in every record**.
- Each `detections` entry has `class`, `confidence`, `box_xyxy_px`. There are
  **4,475** detections, all class `person`; **481** frames contain no detections.
  Counts range 0-16 per frame. Confidence range 0.45-1.0. All stored boxes have
  ordered, image-bounded coordinates. These are detector outputs, not labels
  or proof that every detection is correct.
- First/last UTC: `2026-10-15T11:50:12.925+00:00` to
  `2026-10-15T12:00:11.906+00:00`.
- Camera JSONL is written after successful read/inference and before annotated
  AVI write. Source draws detections and latest independent range/status text
  onto frames; no raw/unannotated output exists in these six artifacts
  (`pi_recorder/main.py:L342-L369,L390-L432`).

### RPLIDAR A1

- **4,684 2D scans**, **496,387 returns**, 7-191 returns/scan (mean 105.975,
  median 103). No empty scans, `point_count` mismatches or malformed/nonfinite/
  nonpositive-range returns were found among stored points.
- `point_fields` is always `["quality", "angle_deg", "distance_mm"]`.
  Angle range 0-359.98 degrees, distance range 101.8-7010.0 mm. Stored quality
  ranges 0-15, including **four quality-zero returns**. No quality threshold is
  imposed by the recorder; low quality must not automatically become reliable
  obstacle evidence (`pi_recorder/main.py:L248-L264`).
- `closest_m_360` is 0.102-0.592 m; every value matches the rounded minimum of
  that scan's stored distances. It can be from any direction, not necessarily
  the camera view or a detected person. No cause of these close returns is
  inferred from the log alone.
- First/last UTC: `2026-10-15T11:50:13.067+00:00` to
  `2026-10-15T12:00:11.914+00:00`.
- These are polar returns in a single plane, **not KITTI 3D Velodyne data**.
  No extrinsics, per-beam timing or scan-start/end pair are recorded.

### TFmini

- **59,323** readings: **59,309 valid**, **14 invalid** (0.023600%). All 14
  invalid records preserve `valid=false` and `distance_m=null`; there are no
  other top-level nulls in the inspected logs.
- Seven invalid readings have strength <100; seven have raw distance >1200 cm.
  None is below 10 cm. The recomputed `10<=cm<=1200 and strength>=100` validity
  gate and metres/null values match every record
  (`pi_recorder/main.py:L213-L223`).
- Valid metres range 0.10-3.99 m, median 0.89 m; raw centimetres reach 65535
  in invalid observations. Preserve raw values/validity instead of treating
  invalid sentinels as physical distance.
- First/last UTC: `2026-10-15T11:50:11.916+00:00` to
  `2026-10-15T12:00:11.937+00:00`.
- `final_status="ok"` records receipt/freshness, not that every measurement is
  valid: the recorder updates sensor state even for checksum-valid weak/out-of-
  range packets. Malformed/checksum-invalid serial frames are discarded before
  JSONL, so their historical count is unknown (`pi_recorder/main.py:L275-L289`).

### MPU6050

- **11,962** readings, each with three-element finite `accel_g` and `gyro_dps`
  vectors and finite `chip_temperature_c`; no malformed vectors, null readings
  or near-limit samples (|accel axis|>=3.99 g or |gyro axis|>=499 deg/s).
- Acceleration magnitude range 0.8044-1.4265 g, mean 1.0496 g. Temperature
  range 41.66-42.98 C. Mean chip-axis gyro values are approximately
  `[1.3504,2.2812,-2.1772]` deg/s; these are observed means, not calibrated bias
  estimates because this recording has no labelled stationary reference.
- First/last UTC: `2026-10-15T11:50:11.989+00:00` to
  `2026-10-15T12:00:11.904+00:00`.
- Source configures +/-4 g and +/-500 deg/s, uses divisors 8192 and 65.5, and
  logs chip temperature. Data remain in chip axes without mounting/bias/gravity
  correction (`pi_recorder/main.py:L226-L235,L292-L314`).

## Annotated AVI validation

The existing environment has Pillow 10.4.0 with JPEG decoding. A read-only RIFF
walker inspected chunk boundaries/header/stream metadata and decoded **every
MJPEG frame payload** using Pillow. No frames were exported, edited or rewritten.
No video package was installed. Results:

| Check | Result |
| --- | --- |
| Container / codec | RIFF AVI / MJPG, one video stream |
| Dimensions | 640x480 in header and all 2,995 decoded images |
| Nominal playback | 5 Hz (scale 1, rate 5; 200000 microseconds/frame) |
| AVI declared frame count / stream length | 2,995 / 2,995 |
| Video frame chunks | 2,995 |
| Successfully decoded JPEG frames | 2,995 |
| Chunk-boundary/truncation/decode errors | 0 / 0 / 0 |
| Camera JSONL records | 2,995; exact match |

The nominal duration is 599.0 s, while first-to-last camera capture stamps span
598.981 s. Fixed-rate AVI playback timestamps are not the original camera clock.
Counts/ordering support one-to-one ordinal association with camera indices,
consistent with source control flow; the video does not embed independently
verified per-frame capture timestamps. All-frame decode proves readable images,
not calibration, detection accuracy or safety validity. General `cv2`, `av`,
`imageio_ffmpeg`, `ffmpeg` and `ffprobe` are absent, but **decoded-frame count is
no longer pending** because MJPEG decoding was completed with existing Pillow.

## Remaining evidence limits and next-phase boundary

- The exact historical interactive command used to start this run is not logged.
  Installed service command and documented launcher paths are verified; do not
  claim shell history or a successful historical exit code was recovered.
- The original run manifest has no source revision/hash or model hash. Current
  Pi files are hash-verified, and the run matches their schema, but no immutable
  capture-time linkage proves these precise bytes/weights generated this run.
- Model-weight SHA/version and installed Pi package versions were not collected.
  No weights/environment were copied and no speculative requirements freeze was
  invented. Model architecture, filename dependencies and interpreter path are
  known from source.
- No raw frames, camera intrinsics/distortion, LiDAR/TFmini/IMU mounting calibration,
  GPS, wheel speed or validated absolute speed exist in these artifacts. No
  ground-truth sensor accuracy or hardware-level drop count was measured.
- Raw acquisition, conversion, fusion, time-alignment, scoring and bridge work
  remain for later phases. The Phase 1 audit/plan are historical and are not
  claims that the Pi artifacts already feed the analysis correctly.

## Verification commands used

The user executed:

```powershell
Set-Location -LiteralPath 'A:\adas\bike-adas-integrated'
.\scripts\Collect-PiCaptureEvidence.ps1
```

That helper issued password-prompted SSH and explicit per-file SCP using
`bikepi@10.119.93.159`. The read-only Python helper was sent on stdin with
`python3 -B - <base64-path-request>`; no helper was installed on the Pi. Original
files were hashed on the Pi before/after transfer. Exact command construction
and manual instructions are preserved in [PI_MANUAL_TRANSFER.md](PI_MANUAL_TRANSFER.md).

Codex's reproducible local session inspection command:

```powershell
python scripts\Inspect-PiCaptureEvidence.py
```

It reads the saved transfer reports, rehashes all copied files, scans JSONL,
checks and decodes MJPEG/AVI, rehashes the original inputs again, and writes only
ignored `outputs/pi_capture_transfer/inspection.json`. It does not import or
run the copied recorder, analysis, launcher or installer. Supporting checks:

```powershell
git status --short --branch --untracked-files=all
git log -1 --format='%H%n%s'
git remote -v
git ls-files -- data outputs
git check-ignore -v --no-index data/real_runs/20261015_172011_118055/20261015_172011_118055_run_info.json data/real_runs/20261015_172011_118055/20261015_172011_118055_annotated.avi outputs/pi_capture_transfer/inspection.json pi_recorder/mobilenet_iter_73000.caffemodel
```

A standard-library hash check also re-compared all 12 analysis files against
`SOURCE_PROVENANCE.md`; zero differences. The README status was updated, while
all original analysis and Pi source/configuration bytes remain unchanged.
No new phase commit was made. Final Git status (recordings/reports are ignored):

```text
## main
 M README.md
?? docs/PI_CAPTURE_EVIDENCE.md
?? docs/PI_MANUAL_TRANSFER.md
?? pi_recorder/RUNNER_README.md
?? pi_recorder/bike-adas.service
?? pi_recorder/deploy.prototxt
?? pi_recorder/install-service.sh
?? pi_recorder/main.py
?? pi_recorder/record.sh
?? pi_recorder/run_recording.py
?? pi_recorder/systemd/bike-adas.service
?? scripts/Collect-PiCaptureEvidence.ps1
?? scripts/Inspect-PiCaptureEvidence.py
?? scripts/pi_capture_inventory.py
```
