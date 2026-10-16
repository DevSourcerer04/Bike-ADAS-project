# Phase 2D report: installed-path stationary capture

**Capture and sampled raw/annotated separation pass. The repeated USB shutdown
timeout remains unresolved, and positive person boxes/labels were not tested.**

Run `20261016_051035_715323`, test-only transaction
`20261015_234009_322527`, reviewed on 2026-10-16. This report completes the
evidence review for Phase 2D; it does not declare every reliability or mounting
check complete. This review used saved local files only: no SSH, Pi changes,
rerun, service operation, deployment, ride or push was performed.

## Installed source and execution

Read-only reconciliation established that installed `main.py` already matched
the Phase 2C implementation and `record.sh` already matched the desired raw-on
launcher. Deployment was skipped; the inspection does not establish why/how
those bytes changed. See [baseline reconciliation](PHASE2D_BASELINE_RECONCILIATION.md).

The operator ran `Invoke-Phase2DDeploy.ps1 -TestInstalledOnly`, confirmed the
official power supply and stationary setup, and authenticated at terminal prompts.
The resulting Pi command was:

```bash
BIKE_PYTHON=/home/bikepi/bike-venv/bin/python bash /home/bikepi/bike_adas/record.sh 60
```

No raw flag was added by the runner: both manifest flags being true verifies
the installed launcher's default. The manifest folder is the installed path
`/home/bikepi/bike_adas`. The existing environment/model were used. The service
remained inactive, MainPID 0, disabled, with its original 600-second command
before/after; it was not started for this foreground test. Installed hashes:

| File | SHA-256 |
| --- | --- |
| `main.py` | `c05f5f5c619c70e40c8a99cb9f8cb2b2bab9b54655dcb2de8ff4ab4265dbb69a` |
| `record.sh` | `c8a92e986d90b142173b32f1586e3e17713ef61dbba6ad3627377ccd06024fba` |
| `run_recording.py` | `8b794bed88d855b1edfa303a20bf64595de078c7807ef6e265c5ff260782813a` |
| Each service unit copy | `ba2039630bb49a7f07d80e77a7b6eba7494d25115dec5e60c55829e42a1ce049` |

All nine protected source/config/unit/model identities passed the remote audit;
64 prior capture files retained their recorded sizes/mtimes. This is full SHA-256
verification for protected source/unit/model files, but metadata preservation
checks for historical recordings, not a rehash of all historical video. The
local transfer inventories before/after are identical, with no missing artifacts.
All eleven copied originals/diagnostics were independently rehashed locally
during this review and match their recorded Pi hashes and sizes.

## Capture and four sensor streams

Manifest start/end: `2026-10-15T23:40:35.715+00:00` to
`2026-10-15T23:41:39.528+00:00` (63.813 s including cleanup). Run IDs use the Pi's
UTC+05:30 local time. Requested duration was 60 s; final samples extend to
elapsed 60.762 s because stopping is polled. Recorder exit is **0**, without a
runner timeout. All four final statuses are `ok`, errors null, and last UTC
stamps agree with the logs. RPLIDAR health in the console is `Good`.

| Stream | Records | First/last elapsed_s | Observed Hz | Maximum interval, s |
| --- | ---: | --- | ---: | ---: |
| Camera | 297 | 1.531 / 60.713 | 5.002 | 0.201 |
| RPLIDAR | 471 | 1.886 / 60.756 | 7.984 | 0.134 |
| TFmini | 5937 | 0.781 / 60.762 | 98.965 | 0.021 |
| MPU6050 | 1195 | 0.866 / 60.752 | 19.938 | 0.054 |

Camera indices are exactly **1–297**. Both raw and annotated AVI headers, chunk
counts and every decoded MJPG frame agree with **297 camera records at 640×480**.
Both manifest attempt counters are 297. Phase 2C had 283 frames at 4.978 Hz;
this run has earlier camera startup and different stop timing, with no observed
cadence loss. A requested 60-second recording need not contain exactly 300 frames.

All four logs are nonempty, without malformed records, blank lines, missing
fields, decreasing timestamps or intervals exceeding 0.5 s. TFmini has one equal
rounded elapsed/UTC timestamp interval; record order is preserved. All 5937
TFmini readings are valid and consistently report 0.86 m; a constant target does
not establish dynamic response. RPLIDAR has 55,336 planar points, no empty scans,
invalid points or inconsistent counts/ranges. Closest range is 0.229–0.234 m and
is not interpreted as a camera object's distance.

MPU vectors are finite, without samples near configured limits. Still-run mean
gyro is approximately `[1.342, 2.296, -2.190]` deg/s and mean acceleration
magnitude 1.063 g. These uncalibrated readings are not a zero-bias/orientation
validation, speed estimate or safety score. Mount orientation and a still
baseline need to be recorded after mounting.

## First, middle and last paired-frame review

All six PNGs were opened and visually compared at camera indices **1, 149, 297**
(AVI ordinals 0, 148, 296). Corresponding raw and annotated images show matching
room/ceiling framing. The first pair is darker; later pairs have a bright lamp
near the top-left. In every reviewed raw image there are **no recorder-drawn
boxes, labels or status text**. Annotated images have the expected status text:

| Camera index | Annotated status | Raw counterpart |
| --- | --- | --- |
| 1 | `Detected: 0`, `360 LIDAR waiting`, `TFmini 0.86m` | Clean scene, no status text |
| 149 | Detection count, closest-LiDAR and TFmini text | Matching scene without overlays |
| 297 | Detection count, closest-LiDAR and TFmini text | Matching scene without overlays |

The initial LiDAR waiting message is consistent with the first camera stamp
1.531 s preceding the first LiDAR stamp 1.886 s. Later closest-LiDAR text shows
about 0.23 m. White overlay text has poor contrast against the lamp in the later
pairs; its presence is verified, but readability is limited.

**No person is visible in these three pairs.** Every one of the 297 camera
records has an empty detections list. Therefore no real positive person box or
class label was validated. An empty detector log does not establish that no
person appeared anywhere in unreviewed video. This was a three-pair visual
review; all video frames were decoded/counted, not visually screened. The local
mocked tests check raw-before-box drawing, which is separate evidence from a
real person trial. Sensor/camera stamps remain host stamps, not proven exposure
synchronization.

## Power, kernel and repeated USB timeout

All **73** power samples report `throttled=0x0`: no observed current or historical
warning bits, and no newly set history. Recorded SoC temperatures are
**51.0–59.3 °C** (51.0 °C first, 53.2 °C last). The official supply/stationary
confirmation is the operator's report; SSH cannot identify the physical supply.
One-second samples cannot exclude every shorter transient or identify a USB
device/cable fault.

Kernel queries succeeded with empty stderr. Before capture there were no entries
in the queried interval. The complete final interval contains exactly one line:

```text
2026-10-16T05:11:41.857354+05:30 bikepi kernel: cp210x ttyUSB1: failed set request 0x12 status: -110
```

There are no logged disconnect/reconnect/reset or undervoltage/throttling events
in this interval. There is **a repeated request failure**, not a wholly clean
kernel result. This run records kernel
`6.18.50+rpt-rpi-2712` (Debian `1:6.18.50-1+rpt1`, aarch64). The earlier bench
did not record its kernel build, so equivalence of the driver build is unproven.

All comparison times below are local UTC+05:30 on 2026-10-16:

| Event | Earlier Phase 2C | Installed Phase 2D |
| --- | --- | --- |
| Last camera sample | 04:19:47.576 | 05:11:36.428 |
| Last RPLIDAR sample | 04:19:47.756 | 05:11:36.471 |
| Last TFmini sample | 04:19:47.771 | 05:11:36.477 |
| Last MPU sample | 04:19:47.725 | 05:11:36.467 |
| Manifest `ended_utc` | 04:19:50.837 | 05:11:39.528 |
| Logged CP210x error | 04:19:52 (seconds precision) | 05:11:41.857354 |
| Delay after manifest | About 1.163 s at displayed precision | 2.329354 s |
| Request / status / port | `0x12` / `-110` / `ttyUSB1` | Same |
| Child exit code | 0 | 0 |

The new kernel event is 5.380–5.429 s after the last sensor records. Recorded Pi
file mtimes for all seven artifacts also precede the event: log/video writes
finish by local 05:11:36.586732 and manifest mtime is 05:11:39.528492. The runner
observed the child exit at 05:11:41.932993, **75.639 ms after** the kernel error,
then observed another five seconds. The final kernel query was taken after that
window; no additional entries appeared. Both saved captures remained complete.

This recurrence supports treating it as a repeatable shutdown-path issue in the
observed runs. It does **not** establish its root cause or harmlessness for later
reopening. The code's three-second worker joins can finish before all driver
cleanup ends. As documented in [deployment investigation](PHASE2D_DEPLOYMENT.md),
upstream request `0x12` is compatible with purge-on-close, but no exact installed
driver call trace was captured. Kernel error time is not the request start time.
No cleanup code was changed; no subsequent restart was attempted in this review.

## Preserved artifacts and reproducibility

Local originals: `data/installed_bench/20261016_051035_715323/` (ignored).
Original Pi captures: `/home/bikepi/bike_adas/<run_id>_*`.
Pi diagnostics: `/home/bikepi/bike_adas_phase2d/20261015_234009_322527/`.
Transfer inventories: `outputs/phase2d_deploy/20261015_234009_322527/`.
Machine/visual reports and preview PNGs:
`outputs/raw_video_bench/20261016_051035_715323/` (ignored).
The original transaction still says `bench_finished_review_pending`; it is
preserved unchanged. This document and derived `visual_review.json` supply the
completed review. The generic machine report's visual field stays pending by
design; it cannot perform the manual visual check.

Every suffix below uses the run ID prefix:

| Original suffix | Bytes | SHA-256 |
| --- | ---: | --- |
| `run_info.json` | 1767 | `1c47f53026ced67ddd7ddef35ce68879e9fe86c8411771c591d9706e2e43d3c6` |
| `camera.jsonl` | 37525 | `c126527012a211634dd57117f3dc5c2410b718ac2011bb63997f34ff6143250f` |
| `rplidar.jsonl` | 1059695 | `52e56e3a2857eaf65a6721dd2a0da68538a341fa51e83374c103e62c39646c53` |
| `tfmini.jsonl` | 770258 | `14d4f69b1853d28de645d29d32ba7a14739d76638e8e487618cbacdd531939e2` |
| `mpu6050.jsonl` | 185239 | `1c7ee2f038c24a0de2dc9e8fdfcaba11682ed8b1c73b55b251fb0b0d38753efd` |
| `annotated.avi` | 5130992 | `51312b008e986ff66b338e9dbefb841c99724e92ce801d018e3a0e6357a9c1c8` |
| `raw.avi` | 4668964 | `ad6b8b99faf862896a5f57562fd7e56f5ffa17d74c192f02ea9edeab273be1df` |

Other preserved originals:

| File | SHA-256 |
| --- | --- |
| `<run_id>_sha256.txt` | `0ab963cccf05fceec82f8362aae0afdd0f21f5fba20e8ff0aa7625073bfd6b08` |
| `bench_evidence.json` | `5a667994f200517cd31642c35b99c376e9c7998a1818f1f68ec8c44be8dbe123` |
| `bench_console.log` | `f66fb2c5c5a28bf64b6a0c7a8456c936f5a9c694ef64f074a617837468ee6a3e` |
| `transaction.json` | `2d1e51b9557069cb3c1a80c8c087d19d4152d7c6ad02e587a2c6b1074acd05f6` |

The machine checker already ran on the transferred files with exit 0 and all
video/log/power/protected-file checks true. Its kernel power-warning filter does
not classify this CP210x message as a power warning; the manual kernel review
above is necessary. The following is a **local reproducibility command**, not
a request to rerun capture, and was not needed again for this review:

```powershell
python -B scripts/Inspect-RawVideoBench.py --run-dir data/installed_bench/20261016_051035_715323 --pi-hashes data/installed_bench/20261016_051035_715323/20261016_051035_715323_sha256.txt
```

The unchanged normal 600-second workflow remains
`python3 /home/bikepi/bike_adas/run_recording.py`. Its service start and a full
10-minute raw-on recording were **not exercised** by this foreground 60-second
test. No source, service, model or capture was changed during this local review.
Phase 2D source and this curated report are included in the local Phase 2D
commit. Resolve its identity with `git log -1 --format=%H -- docs/PHASE2D_REPORT.md`.
Recordings, credentials and generated outputs are excluded; nothing was pushed.

## What remains for the stationary bike-mounted test

Follow-up: the later [person/reopen result](PERSON_REOPEN_RESULT.md) verifies
actual person overlays, clean sampled raw frames, and one successful next
capture after the CP210x timeout. It also records a recovered camera startup
timeout and recurring CP210x shutdown errors. The historical results above
refer only to the original 60-second Phase 2D run.

1. Fit and document the camera and sensor mounts, viewing directions and cable
   routing. This bench camera viewed a room/ceiling; set a useful forward scene,
   establish sensor clearances and retain the stationary setup. Confirm the
   intended power connection and available storage for the planned capture.
2. Include an actual visible person in a well-lit part of the frame so detection,
   boxes and labels can be checked on annotated video and remain absent from
   the raw counterpart. Use visible/reference targets to exercise TFmini range
   changes and RPLIDAR returns; the constant room ranges did not test response.
3. Investigate the repeated CP210x shutdown error and plan a controlled close/
   reopen check before relying on repeated captures. This run proves completion
   of one capture, not that the next open after the timeout will be reliable.
   Carry the issue explicitly; no fix/restart verification is claimed.
4. Record mounted MPU axis directions and a still baseline, plus sensor/camera
   orientation and approximate reference geometry. Extrinsic calibration, time
   alignment and exposure-level synchronization remain unproven; host timestamps
   alone do not establish them. Full fusion is not required merely to collect
   a stationary mounted sample.
5. Check the existing one-command service workflow and longer-duration storage/
   thermal behavior in a later controlled stationary test. They were not run
   here. A bike ride or overall safety-score validation is outside this result.
