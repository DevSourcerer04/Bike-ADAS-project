# Stationary person overlay and USB reopen test

Status: **run and visually reviewed** for transaction
`20261016_010920_637340`; see [actual results](PERSON_REOPEN_RESULT.md).
Person overlays and clean sampled raw frames passed; both captures completed.
The repeated CP210x shutdown timeout and a recovered camera startup timeout
remain open. The instructions below describe the executed test, not a request
to repeat it. Phase 2D was reviewed and committed locally as
`c01424e09515d22179f60aedabcaff54cc65271b`, including source/scripts/tests and
curated reports only. Recordings, model weights, credentials and generated
evidence were excluded; nothing was pushed. The helper changes for this next
test are separate local changes; the result document identifies its real inputs.

## What the saved USB evidence already identifies

Both earlier error lines name **`cp210x ttyUSB1`**, request `0x12`, status `-110`.
The stored `/dev/serial/by-id/` listing maps the Silicon Labs **CP2102 USB-to-UART
bridge** to `ttyUSB1`. Each run's manifest/launcher output records RPLIDAR on
`/dev/ttyUSB1` and TFmini on `/dev/ttyUSB0`; the latter by-id link is the CH340
adapter. The camera is `/dev/video0`. Thus the logged failure is on the USB
serial bridge used for the RPLIDAR link, not a camera timeout or the recorded
TFmini port. This identifies the reporting driver/device link; it does not
prove whether the cause is the adapter, sensor, cable, power, or driver cleanup.
Port numbers can change, so the new test maps the actual ports again.

Phase 2D proved a complete saved capture despite a shutdown timeout, but did
not reopen after it. This test adds **two consecutive 30-second captures** to
observe one next-run outcome. It does not reset/replug USB, reboot, modify the
recorder, alter a service, lower detection thresholds or download anything.

## Exact command and physical setup

Point the USB camera at a **well-lit person**, with a useful head/torso/legs view.
Avoid the previous ceiling view and lamp in the lens. Set the framing before
starting; have the person remain clearly visible during both captures. If alone,
arrange the camera so you are already in view at the terminal. Keep the bike
stationary, all sensors connected and the official Raspberry Pi supply attached.
Do not start another recorder. Optional browser preview during each capture:
`http://10.119.93.159:8000/` (it goes away between/after foreground runs).

Run in Windows VS Code PowerShell:

```powershell
Set-Location -LiteralPath 'A:\adas\bike-adas-integrated'
.\scripts\Invoke-Phase2DDeploy.ps1 -PersonRestartTest
```

If SSH reports `Connection timed out`, the capture has not started. Check that
the Pi is powered and on the same hotspot as Windows, then read its current IP
from the hotspot's device list or `hostname -I` on the Pi. Retry with that address:

```powershell
.\scripts\Invoke-Phase2DDeploy.ps1 -PersonRestartTest -PiHost '<current-Pi-IP>'
```

Replace the placeholder with the actual address; do not type the angle brackets.
The helper uses the saved Pi host key under its original `10.119.93.159` alias
for SSH and SCP even when the IP changes. A different host key stops the
connection for inspection. The preview URL uses the supplied address too.
For collection after a later transfer failure, pass the same `-PiHost` with
`-CollectOnly -TransactionId '<new_transaction_id>'`. A timeout at the initial
transaction-creation step does not justify collection or a deployment retry;
start a fresh person test after connectivity is restored.

Enter `PERSON-STATIONARY-OFFICIAL` only when those conditions hold. Enter SSH/SCP
passwords at native terminal prompts, never in chat. Preserve the **new** printed
transaction ID. Expect several password prompts and roughly 80–100 seconds for
capture/cleanup/checks, plus hashing/transfer time; duration depends on startup.

Only management helpers are staged into a new separate transaction. All eight
reviewed source/unit hashes are verified from the existing inspection snapshot
and checked on the Pi. Any source drift stops the test for review. The installed
sources, service units, models and prior recordings stay intact. The service is
only inspected; no `start`, `stop`, `enable`, `restart` or `daemon-reload` is used.
The following foreground command is executed **twice**, with distinct run IDs:

```bash
BIKE_PYTHON=/home/bikepi/bike-venv/bin/python bash /home/bikepi/bike_adas/record.sh 30
```

Each run has five seconds of post-exit power/kernel observation. The second
opens the devices after that observation and the next preflight; this is not
an instantaneous restart test. A first-run failure, unhealthy sensor, changed
protected file, unknown/current power warning or newly set warning history
stops the follow-up. A CP210x shutdown timeout alone does not skip the follow-up
when the capture and other checks succeeded. No failed capture is retried.

USB sysfs identity and `udevadm info` are read before/after each capture,
including vendor/product IDs, descriptors, serial, physical USB path and tty
mapping. Kernel messages use precise timestamps. Missing identity tools/data
are reported as pending attribution, not silently installed. The helper never
writes sysfs attributes or issues USB reset/unbind commands.

## Verification and preserved results

Files return to ignored `data/person_restart/<transaction_id>/<run_id>/`, with
`sequence.json` at the transaction folder's top. Original manifest, four sensor
JSONL logs, both AVIs, checksums and diagnostics are preserved. Every selected
file's Pi-before/Windows/Pi-after hash and size is checked. No file is staged or
committed by the helper. If copying is interrupted, **collect only**:

```powershell
.\scripts\Invoke-Phase2DDeploy.ps1 -CollectOnly -TransactionId '<new_transaction_id>'
```

The local checker verifies each capture using the existing AVI/log/hash/power
checks: contiguous camera indices, matching raw/annotated decoded counts and
dimensions, both attempt counters, all four nonempty/ordered logs, invalid-value
handling, final sensor statuses, source/model/unit preservation and power masks.
It requires a person detection in the first capture; keeping a person in the
second also helps verify the reopened camera. It exports the first/middle/last
**person-detection** frames in addition to generic first/middle/last frames.
No box is synthesized: these PNGs decode the original AVI frames.

Machine report: `outputs/person_restart/<transaction_id>/person_restart_summary.json`.
Run comparisons and actual raw/annotated PNG pairs:
`outputs/raw_video_bench/<run_id>/`. Input files remain unchanged. A local recheck
of transferred files is:

```powershell
python -B scripts/Inspect-PersonRestartTest.py --sequence-dir data/person_restart/<transaction_id>
```

Tell Codex **"person/reopen test finished"** and the transaction ID (or exact
error). Codex must open the selected pairs to verify that a real person is
visible, a green box and `person <confidence>%` label appear only in annotated
video, and the corresponding raw frame has no box/label/status overlay. Logged
person detections alone do not prove visual correctness or exclude false positives.
Visual review is always pending until that step; no new person verification is
claimed when preparing this command.

The USB analysis associates each error with that run's manifest port and captured
USB identity. If the first timeout recurs and the second complete capture uses
the same mapped RPLIDAR device, it demonstrates that **this next run succeeded**
after the error. If the first timeout does not recur, recovery from that specific
error was not reproduced. Failure of the next run is preserved and reported,
not retried or described as fixed. A timeout on the second shutdown still has
no third-run recovery check. Two successful runs do not establish long-term
reliability or identify the root cause.

Seven focused offline tests cover two bounded captures despite a shutdown error,
stopping on first failure/power warning, preserving source, USB role/identity
attribution, read-only identity collection, detected-frame selection, and reporting
a failed reopen without a false success. They do not replace the actual test.
