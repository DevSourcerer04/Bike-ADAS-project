# Phase 2C isolated bench evidence

**PASS for the isolated raw-video bench**, reviewed on 2026-10-16. Run
`20261016_041847_466392` has matching raw/annotated/camera counts, clean sampled
raw frames, healthy finalized sensor logs, verified original hashes, and no
observed power warning. This permits the local Phase 2C code commit. It does
not deploy the candidate to the installed recorder or service.

## Command and source identity

The operator ran `scripts/Invoke-Phase2CBench.ps1`, confirmed the official supply
was physically connected, and entered SSH/SCP passwords in the terminal. The
isolated Pi command was:

```bash
BIKE_PYTHON=/home/bikepi/bike-venv/bin/python bash /home/bikepi/bike_adas_phase2c_review/record.sh 60 --save-raw-video
```

The existing venv and model were used, without installing/downloading anything.
The staging model is a symlink to the installed model. Tested source hashes
match the current Windows files and the Pi before/after capture:

| Candidate file | Bytes | SHA-256 |
| --- | ---: | --- |
| `pi_recorder/main.py` | 27920 | `c05f5f5c619c70e40c8a99cb9f8cb2b2bab9b54655dcb2de8ff4ab4265dbb69a` |
| `pi_recorder/record.sh` | 2992 | `fa982de436e04db33c3f71ffefa37710434c1e10b94475b2ee3255bc8d294cfb` |
| `pi_recorder/deploy.prototxt` | 44667 | `2d180f723b3109e21f8287f6b3c691390d07b60eed998327cd3259ffa0e50608` |

Immediately before/after capture the installed service reported inactive,
MainPID 0, UnitFileState disabled, and no recorder processes/unreadable command
lines. Its existing disabled state was not changed. Its command remained
`/bin/bash /home/bikepi/bike_adas/record.sh 600`. The helper held its existing
launcher lock read only during capture. Installed source/unit hashes, sizes and
modification times are identical before/after. Installed hashes remain:

| Installed file | SHA-256 |
| --- | --- |
| `/home/bikepi/bike_adas/main.py` | `bca0a6e7472332e08ed13048768e4786bd4c5838c97357abd332da1fa12ade3e` |
| `/home/bikepi/bike_adas/record.sh` | `e7bb015609391c6412ee54f1ac4b6e329b97be2eebd409b27d56f599baeb9e3a` |
| Both installed service unit copies | `ba2039630bb49a7f07d80e77a7b6eba7494d25115dec5e60c55829e42a1ce049` |

Installed `deploy.prototxt` matches the unchanged architecture hash above.
No SSH command or service operation was needed for this subsequent local review.

## Capture, logs and decoded videos

Manifest started at `2026-10-15T22:48:47.466+00:00` and finalized at
`2026-10-15T22:49:50.837+00:00` (63.371 s including cleanup). The run ID uses the
Pi's UTC+05:30 local date/time. Requested capture duration was 60 s; recorder
exit code was **0**, without a runner timeout. Camera `/dev/video0`, RPLIDAR
`/dev/ttyUSB1`, TFmini `/dev/ttyUSB0`, I2C bus 1/address `0x68` were used. All
four final statuses are `ok`, without errors, and last UTC stamps match logs.

| Stream | Records | First–last elapsed_s | Observed Hz | Largest interval, s |
| --- | ---: | --- | ---: | ---: |
| Camera | 283 | 3.460–60.110 | 4.978 | 0.430 |
| RPLIDAR | 453 | 3.541–60.290 | 7.965 | 0.134 |
| TFmini | 5751 | 2.360–60.306 | 99.230 | 0.035 |
| MPU6050 | 1154 | 2.408–60.259 | 19.931 | 0.092 |

Both MJPG AVI headers, chunk counts and **every decoded frame** agree with the
283 camera JSONL records at **640×480**. Both manifest attempt counters are 283.
Camera indices are exactly 1–283, without gaps/duplicates. The camera startup
delay explains fewer than 300 frames. Its 4.978 Hz rate is close to Phase 2A's
4.998 Hz (about 0.4% lower); the bench shows no sustained camera throughput loss
after startup. Other rates are close to the prior 7.82/98.87/19.94 Hz. This short
stationary run does not establish sustained storage or thermal performance.

All logs are nonempty and parse without malformed records, blank lines, missing
fields or decreasing elapsed/UTC timestamps. No stream gap exceeds 0.5 s.
TFmini has two equal rounded elapsed intervals; original order is preserved.
All 5751 TFmini readings are valid and internally consistent. RPLIDAR has no
empty scans, invalid points, point-count or closest-range inconsistencies.
MPU samples are finite three-axis vectors, with no readings near the configured
acceleration/gyro limits. No camera-to-person distance, speed, calibration or
safety score was derived.

## Visual review

The reviewer opened all six decoded PNGs at first/middle/last camera indices
**1, 142 and 283**. Each pair shows the same room scene and framing. The first
scene is darker than later scenes in both videos. All three raw frames have
**no recorder-drawn boxes or text**. Annotated counterparts show top-left
`Detected: 0`, 360-degree LiDAR and TFmini text, absent from raw. Images remain
under ignored `outputs/raw_video_bench/<run_id>/frame_<index>_<role>.png`.

No person detections/boxes appear in the reviewed pairs, so this visual check
demonstrates removal of status text but does not exercise positive detection.
The local mocked detector test separately verifies raw writing before in-place
box drawing. Only three pairs were visually reviewed; all frames were decoded
and counted, not watched. AVI ordinal 0 maps to camera index 1. The shared camera
log supplies timestamps; no exposure-level sensor synchronization is claimed.

## Power and kernel diagnostics

The operator's official-supply confirmation is in `bench_evidence.json`; SSH
cannot independently identify the physical supply. All **68** before/during/
after samples report `throttled=0x0`, with no current or historical warning bits.
Temperatures range **49.4–58.2 °C** (49.9 °C first, 53.2 °C last). Kernel access
succeeded with empty stderr; no undervoltage/throttling/power warning appears.
One-second polls cannot prove the absence of every shorter transient.

The interval kernel log contains one **non-power USB driver message**:

```text
2026-10-16T04:19:52+05:30 bikepi kernel: cp210x ttyUSB1: failed set request 0x12 status: -110
```

This is after manifest finalization at local 04:19:50.837. RPLIDAR reported
`Good`, all 453 scans were intact, and final statuses/exit were successful.
The request failure's cause is unresolved; preserve it as a shutdown observation
for later repeat/start-stop testing. It does not establish undervoltage; the
kernel log is not described as entirely clean.

## Preserved inventory and verification

Originals remain on the Pi at `/home/bikepi/bike_adas_phase2c_review` and locally
under ignored `data/raw_bench/20261016_041847_466392/`. Each original suffix below
has the run ID prefix. Pi/Windows hashes/sizes match, and remote inventories
before/after copy are identical. Local hashes were rechecked during this review;
no original recording or diagnostic was edited.

| Original suffix | Bytes | SHA-256 |
| --- | ---: | --- |
| `run_info.json` | 1782 | `a25a7a224ebea6342fcefc734ad5ee11ae4ec1e370a98bf9ed7629a8df992434` |
| `camera.jsonl` | 35762 | `05a87cb366950f564c80cd42a9afeac1dcf180cfdf1a001176dbf9c1a6dbad62` |
| `rplidar.jsonl` | 983509 | `e4f057d27af45d48aa41a0367c28287bd09834d78601704999a0821535e4edb6` |
| `tfmini.jsonl` | 751988 | `c098c8190dcb004b03dab69f7509d9e9859fa8515d58b402f5728499753a3da4` |
| `mpu6050.jsonl` | 178884 | `42ce26c9118f74e0d610bbafcabda970d8ee618646cb489114193b2a5b738cd7` |
| `annotated.avi` | 6156134 | `5b02182e0b4a21d3d9a17e75df7380748552fe0e3ea5161c998fe7e390c4f59c` |
| `raw.avi` | 4723328 | `d3da80e19f56784a420d7e2bd0db0ed2c8757c91538f8ed743bb0268a458a35a` |

Additional preserved diagnostics (no prefix except the checksum sidecar):

| Diagnostic | Bytes | SHA-256 |
| --- | ---: | --- |
| `bench_evidence.json` | 37832 | `6a3063c630886aee9afe760e204c997dd141d33f694e78a92e54f26adda4702e` |
| `bench_console.log` | 2104 | `5b5962bb567ae4ef50945978419ca8ebd19f86e5bae6efbdd62c3cc66ee24548` |
| `<run_id>_sha256.txt` | 713 | `f7c1f3c69ab12efd5dcc935866a70a901d7b0ee7d9adf3fde8eb008cced989a9` |

Reproduce machine checks without modifying inputs:

```powershell
python -B scripts/Inspect-RawVideoBench.py --run-dir data/raw_bench/20261016_041847_466392 --pi-hashes data/raw_bench/20261016_041847_466392/20261016_041847_466392_sha256.txt
python -B -m unittest discover -s tests -v
python -B -m unittest discover -s bridge -p test_build_session_index.py -v
```

Comparison returns 0; all 17 recorder/comparison/helper and eight bridge tests
pass. Bash syntax, PowerShell AST parsing and `git diff --check` pass. Machine
report: ignored `outputs/raw_video_bench/<run_id>/comparison.json`. Its visual
field starts pending on each rerun because the checker cannot do the manual
review documented above. A separate ignored `visual_review.json` records it.
No recording, weight, diagnostic capture or generated output belongs in the
code commit. Resolve the commit adding this result with
`git log -1 --format=%H -- docs/PHASE2C_BENCH_RESULT.md`. No deployment or push.
