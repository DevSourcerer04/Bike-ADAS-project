# Stationary person and USB reopen result

Transaction `20261016_010920_637340`, reviewed from preserved local files.
**Saved capture integrity and sampled person/raw overlay checks passed.**
The second capture reopened the same RPLIDAR adapter after the first shutdown
timeout. USB shutdown is still faulty, and camera startup needed fallback on
the second capture. This is not a clean hardware/reliability sign-off.

No new capture, SSH connection, deployment, USB reset, service operation or
recorder change was performed during this local review. The existing Phase 2D
commit is `c01424e09515d22179f60aedabcaff54cc65271b`; these follow-up helpers
and reports are separate local changes. Nothing was pushed.

## Inputs and integrity

Original transferred inputs are under ignored
`data/person_restart/20261016_010920_637340/`: `sequence.json` and two run
directories, each containing a manifest, four JSONL logs, both AVIs, Pi checksum
file, console log, bench evidence and transaction record. The manifest folder
is the installed `/home/bikepi/bike_adas`. Each foreground command was:

```bash
BIKE_PYTHON=/home/bikepi/bike-venv/bin/python bash /home/bikepi/bike_adas/record.sh 30
```

The sequence records exit code 0 twice and two finished captures. The saved
Pi-before and Pi-after transfer inventories agree exactly; all **23 selected
files** were rehashed locally and match their recorded SHA-256 and byte counts.
The inventories are
`outputs/phase2d_deploy/20261016_010920_637340/remote_{before,after}_copy.json`.
No originals were edited, including their pending-review status fields.

## Videos, logs and visual review

| Check | First run `20261016_064029_100288` | Reopen run `20261016_064110_550691` |
| --- | ---: | ---: |
| Raw AVI / annotated AVI / camera JSONL frames | 135 / 135 / 135 | 97 / 97 / 97 |
| Camera indices | 1-135 contiguous | 1-97 contiguous |
| Decoded dimensions, both videos and camera log | 640x480 | 640x480 |
| Raw / annotated manifest attempts | 135 / 135 | 97 / 97 |
| Camera elapsed span, seconds | 3.138-30.172 | 11.485-30.654 |
| Camera observed rate within saved span | 4.957 Hz | 5.008 Hz |
| RPLIDAR scans / observed rate | 209 / 7.775 Hz | 224 / 7.777 Hz |
| TFmini records / observed rate | 2,757 / 98.629 Hz | 2,958 / 98.655 Hz |
| MPU6050 records / observed rate | 556 / 19.912 Hz | 597 / 19.957 Hz |
| Frames logging a person detection | 135 | 97 |
| Matching frame pairs opened visually | 1, 68, 135 | 1, 49, 97 |

All video frames decoded; AVI headers, MJPEG chunks and decoded frame counts
match the corresponding camera JSONL. Both manifests finalized with all four
statuses `ok` and null errors; each last timestamp matches its manifest status.
No blank/malformed records, missing required fields, backward timestamps,
invalid LiDAR points, inconsistent TFmini values or nonfinite MPU readings were
found. TFmini readings were all valid and constant at 0.73 m; range response to
moving targets was not tested. TFmini elapsed timestamps have two equal rounded
intervals in the first run and one in the second; none move backward.

All **six actual raw/annotated pairs** were opened and compared. A real person
is visible, with green person boxes and labels only in annotated frames. Labels
read `person 67%`, `person 93%`, `person 94%` in the first run and `person 100%`
in all three reopened-run samples. White detection/LiDAR/TFmini status text
appears only in annotated video. Matching raw frames contain no boxes, labels
or status text. Scenes and person poses agree within each corresponding pair.

The first run shows only part of the person's head at the right edge. The second
shows a closer, more centered head/face, initially dark. This demonstrates actual
person overlay rendering, but does not validate full-body detection, road scenes,
distance estimation or detection accuracy. `100%` is the displayed rounded model
confidence, not an accuracy guarantee. Visual inspection sampled first/middle/last
frames; it did not inspect every decoded frame for overlays.

Derived PNGs and machine comparisons are in
`outputs/raw_video_bench/<run_id>/`. The companion
`outputs/person_restart/20261016_010920_637340/visual_review.json` records the
manual findings and preview hashes. Machine reports intentionally retain their
automatic visual-review-pending field; this document and the companion record
supply the human-readable completed visual review.

## Reopened camera startup warning

The second console log contains:

```text
[ WARN:0@10.236] global cap_v4l.cpp:1136 tryIoctl VIDEOIO(V4L2:/dev/video0): select() timeout.
USB camera: 640x480 (YUYV 640x480)
```

The first run used `native/default`. On reopening, camera startup waited and
then selected the existing YUYV 640x480 fallback. The first saved camera frame
is at elapsed 11.485 s, versus 3.138 s in the first run. The run duration includes
startup; there is no promise of 150 saved frames for a requested 30 seconds.
After startup the second saved sequence is contiguous at approximately 5 Hz.
This explains fewer recorded camera frames without evidence of missing frame
indices or a raw/annotated mismatch. It is a real startup warning, not a fully
clean camera result. The warning alone does not establish its underlying cause
or a connection to the separate CP210x error.

The fallback is present in `pi_recorder/main.py:317-339`: open native/default,
try a frame, release on failure, then try YUYV before other alternatives. No
fallback, timeout or recording code was changed for this review.

## USB identity, shutdown and next-run outcome

Both new kernel windows contain the same request failure as the earlier Phase
2C and Phase 2D benches:

```text
2026-10-16T06:41:04.849345+05:30 bikepi kernel: cp210x ttyUSB1: failed set request 0x12 status: -110
2026-10-16T06:41:46.577332+05:30 bikepi kernel: cp210x ttyUSB1: failed set request 0x12 status: -110
```

Before/after sysfs identity in both runs consistently identifies `ttyUSB1` as
Silicon Labs **CP2102 USB to UART Bridge Controller**, vendor/product
`10c4:ea60`, serial `0001`, physical USB device
`/sys/devices/platform/axi/1000120000.pcie/1f00200000.usb/xhci-hcd.0/usb1/1-2`.
Both manifests map RPLIDAR to `/dev/ttyUSB1` and TFmini to `/dev/ttyUSB0`.
Thus the reporting device is the **RPLIDAR USB serial adapter**; the V4L2 camera
startup warning is a distinct event. This identifies the link, not the cause.

| Event, local UTC+05:30 on 2026-10-16 | First | Reopen |
| --- | --- | --- |
| Manifest finalized | 06:41:02.424 | 06:41:44.339 |
| CP210x error | 06:41:04.849345 | 06:41:46.577332 |
| Delay after manifest | 2.425345 s | 2.238332 s |
| Child exit observed | 06:41:05.184518 | 06:41:46.608515 |
| Last sensor records before error | 5.452-5.577 s earlier | 5.271-5.373 s earlier |

All seven original artifact Pi mtimes also precede each error. Sensor streams,
paired videos and final manifest were saved before the displayed error time.
No disconnect/reset or power-warning entries appear in these bounded kernel
windows. Five seconds of post-exit observation followed each capture.

The second manifest starts at **06:41:10.550**, about 5.7 s after the first
timeout and 5.4 s after its observed exit. The same identified RPLIDAR device
then produced 224 scans, with health `('Good', 0)` in the console, and finalized
successfully. **One subsequent capture after the timeout is now demonstrated.**
No reset/replug/reboot is part of the helper sequence. This is not an immediate
restart test, not proof of a repaired fault, and not long-term reliability
evidence. The second shutdown still timed out; there is no third-run check.
Driver call tracing/root cause remain unresolved; do not infer an exact
purge-on-close cause solely from request `0x12`.

## Power, preservation and remaining work

Each capture has **43 power samples**, all `throttled=0x0`, no historical bits
and no newly set warnings. SoC temperatures were **41.1-48.3 C** first and
**43.3-49.9 C** on reopen. Official supply and stationary setup were confirmed
by the operator. Roughly one-second polling cannot exclude shorter events.

Protected source/unit/model identities and prior recording metadata passed the
helper's preservation checks. Old recording metadata preservation is not a
claim of rehashing every old video. Service observations before/after both runs
show `inactive`, MainPID 0, `disabled`; no service operation was performed.

Before a stationary bike-mounted test, document secure mounts/cables, camera and
sensor axes/orientation, usable forward/person framing, actual power source and
storage. Exercise known range changes and an MPU still baseline; the present
constant TFmini readings do not establish range response. Carry the unresolved
CP210x close timeout and recovered camera-startup delay explicitly. Longer
stationary operation and the 600-second service workflow remain untested here.
Calibration, exposure-level synchronization, fusion and any safety score remain
outside this result. No ride test is authorized or started by this review.

## Local verification command

Executed successfully against the saved inputs; this does not contact the Pi:

```powershell
python -B scripts/Inspect-PersonRestartTest.py --sequence-dir data/person_restart/20261016_010920_637340
```

Both machine checks passed. A separate local SHA-256 comparison verified all
23 transfer entries against both saved inventories. Data and generated outputs
remain ignored; the Git index is empty. No new commit was made during review.
