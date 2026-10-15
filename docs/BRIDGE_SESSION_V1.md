# Session index v1

The standard-library bridge builds source-record references for offline review.
It reads the completed capture and the original file/hash inventory in
[PI_CAPTURE_EVIDENCE.md](PI_CAPTURE_EVIDENCE.md). Its associations use logged
host timestamps; they do not prove exposure-level or per-beam synchronization.
No recorder, analysis module or sensor service is executed.

From `A:\adas\bike-adas-integrated`, run:

```powershell
python bridge/build_session_index.py --run-dir data/real_runs/20261015_172011_118055 --out-dir outputs/session_index/20261015_172011_118055
```

The two generated files are ignored by Git:

```text
outputs/session_index/20261015_172011_118055/session_summary.json
outputs/session_index/20261015_172011_118055/session_index.jsonl
```

Both declare integer `schema_version: 1`. Summary also declares
`schema: "bike_adas.session_summary"` and `bridge_version: "1.0.0"`.
Output contains exactly one index object per camera JSONL record, in original
order. Source files are read-only; outputs must be under this repo's `outputs/`
and outside the original run. No packages/models are needed.

## Association rules

- Camera original `frame_index`, `ts_utc` text, numeric `elapsed_s`, `width_px`
  and `height_px` are preserved. `annotated_video` is true because the verified
  manifest declares annotated video; no raw-frame claim is made.
- RPLIDAR and TFmini each use the last source record with
  `sensor.elapsed_s <= camera.elapsed_s`. Equal-time sensor ties use the last
  physical source line. A missing prior sample produces null, not a future
  match. The latest invalid TFmini observation remains selected; no search for
  an older valid value is performed.
- Original sensor UTC and elapsed timestamps accompany each selected range
  record reference. `age_ms = 1000 * (camera.elapsed_s - sensor.elapsed_s)`.
  Decimal arithmetic determines comparisons and ages, avoiding binary-float
  boundary errors. Output timestamps retain original numeric values; no
  synthetic nanosecond precision, UTC alignment or camera-clock conversion is
  introduced.
- First MPU window is explicitly **[0, first_camera_time]**, inclusive at zero.
  It takes every logged session-start sample through that camera time. Later
  windows are **(previous_camera_time, current_camera_time]**. A monotonically
  advancing cursor assigns every eligible source line at most once, including
  all samples sharing a boundary timestamp. Samples after the last camera stay
  unassigned. Empty windows have count zero and null range/endpoints.
- There is no age cutoff or stale-data replacement in v1. Ages are observations,
  not claims about suitability for fusion. A scan completion/receipt timestamp
  is not each laser return's acquisition time. Sensor latency, exposure,
  scan duration, calibration and motion compensation remain unverified.

## Frame-record format

Every `file` is the original basename relative to `--run-dir`. Every `line`
is a **1-based physical JSONL line number**. Blank/corrupt input lines fail;
records are never silently skipped or renumbered.

| Field | Meaning |
| --- | --- |
| `schema_version` | Integer 1 |
| `frame_index`, `ts_utc`, `elapsed_s`, `width_px`, `height_px` | Original camera values |
| `annotated_video` | True for this verified capture |
| `camera_source` | Original camera `file` and `line` |
| `video_source` | Original `file` and zero-based ordinal `frame_offset_zero_based`; ordinal association is supported by Phase 2A's matching camera/video counts |
| `rplidar` | Null, or `{file,line,ts_utc,elapsed_s,age_ms}`; no range/points payload copied |
| `tfmini` | Null, or the same reference/time/age fields plus original `valid` and `distance_m` |
| `mpu6050` | Source file, inclusive `line_start`/`line_end`, `sample_count`, window endpoints/inclusivity, and first/last sample references with original timestamps/ages |
| `unavailable` | Explicit nulls for GPS, absolute speed, camera-to-person distance, 3D road geometry and overall safety score |

The MPU line range references every original sample in that window; first/last
references describe its endpoints, not a downsampling to two samples. Full
IMU vectors, RPLIDAR arrays, camera detections and sensor raw payloads remain in
their original files. TFmini validity and its single logged range are the only
repeated sensor measurement/status fields, so invalid `false`/null remains
explicit. A valid TFmini metre value is independent beam range and is **never**
labelled a detected person's distance.

Example excerpt from real frame 531 (other frame fields omitted here):

```json
{
  "frame_index": 531,
  "tfmini": {
    "file": "20261015_172011_118055_tfmini.jsonl",
    "line": 10581,
    "ts_utc": "2026-10-15T11:51:58.921+00:00",
    "elapsed_s": 107.803,
    "age_ms": 7.0,
    "valid": false,
    "distance_m": null
  }
}
```

See the generated index for the full real values. GPS, speed, person distance,
road geometry and score have no computed substitutes. Neither
`closest_m_360` nor IMU acceleration is used to manufacture these outputs.

## Summary format and counts

`session_summary.json` includes:

- The run ID, schema/bridge version, frame count and source manifest dates.
- The authoritative evidence file's path/hash and all six original input
  basenames, byte lengths and SHA-256 values. Hashes are checked before parsing
  and again after building associations. The original video is hashed, not
  decoded again; decode evidence remains the Phase 2A inspection.
- Per-stream record counts and original first/last UTC/elapsed timestamps.
- Association policy, per-stream usage, age distributions, MPU batch sizes,
  source TFmini invalid count and frames selecting an invalid reading.
- Explicit unavailable quantities and limitations.
- Output index filename, record count and SHA-256. Consumers can check this
  digest to detect incomplete/mixed output pairs.

Age distributions give `count`, `min`, `median`, `p95`, `p99`, `max`, `mean` in
milliseconds; percentiles use linear interpolation. For RPLIDAR/TFmini they
cover matched **frames**, including TFmini invalid matches. For MPU they cover
all assigned **samples**, each aged relative to its assigned camera frame.
An empty distribution has count zero and null statistics.

Usage partitions refer to unique **source records**, not frame count:

- `unmatched_startup_records`: unreferenced records at/before the first camera.
- `unmatched_end_records`: unreferenced records after the last camera.
- `unreferenced_between_camera_frames`: remaining source records never chosen.
  Faster range streams naturally have these intermediate unused records; their
  presence is not evidence of hardware packet loss.

For every stream, referenced unique records plus the three unused categories
sum to source records. `unmatched_frames` separately counts camera frames with
no causal range record. MPU reports zero-sample frame windows instead.

## Complete real-run results

Run `20261015_172011_118055` produced exactly **2,995** frame records, preserving
camera indices 1-2,995 at 640x480. Independent validation re-read every original
source and output reference, checked the latest causal sample and its original
time/age on every frame, and confirmed no MPU source line was reused.

| Stream | Original records | Matched camera frames / assigned samples | Unmatched frames / empty MPU windows |
| --- | ---: | ---: | ---: |
| RPLIDAR | 4,684 | 2,994 frames | 1 frame |
| TFmini | 59,323 | 2,995 frames | 0 frames |
| MPU6050 | 11,962 | 11,962 samples | 0 windows |

RPLIDAR is null on camera frame 1 (elapsed 1.807 s); its first scan is at 1.949 s.
TFmini's first match is source line 100 at 1.799 s, age 8 ms. All selected
RPLIDAR/TFmini records are unique in this run, although reusing a causal range
record on multiple frames is allowed in general.

| Stream | Age min ms | Median ms | P95 ms | P99 ms | Max ms | Mean ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| RPLIDAR | 0 | 64 | 121 | 126.07 | 130 | 63.778223 |
| TFmini | 0 | 5 | 9 | 10 | 11 | 4.904841 |
| MPU6050 samples | 0 | 100 | 189 | 199 | 936 | 96.862816 |

The first MPU window contains 19 startup samples, source lines 1-19, elapsed
0.871-1.772 s, at camera time 1.807 s. Its oldest sample explains the 936 ms
maximum age. All later windows contain 3 or 4 samples. The mean batch size is
3.993990; every one of the 11,962 original MPU samples is assigned once.

**936 ms is the age of retained startup history, not a fresh measurement.**
Specifically, `1000 * (1.807 - 0.871) = 936` ms for the oldest MPU sample
assigned to frame 1. The newest sample in that same window is 35 ms old.
The summary's `associations.mpu6050.first_frame_window` exposes the count,
window bounds, oldest/newest ages and this interpretation explicitly. Consumers
must retain each source timestamp; they must not relabel the whole batch as an
instantaneous IMU measurement at the camera time.

| Stream | Referenced unique | Unmatched startup | Unmatched end | Unreferenced intermediate |
| --- | ---: | ---: | ---: | ---: |
| RPLIDAR | 2,994 | 0 | 1 | 1,689 |
| TFmini | 2,995 | 99 | 4 | 56,225 |
| MPU6050 | 11,962 | 0 | 0 | 0 |

TFmini has 14 invalid original records. Two are selected: frame **531** references
source line **10581**, age **7 ms**; frame **612** references line **12183**, age
**5 ms**. Both retain `valid=false`, `distance_m=null`. The other invalid records
remain in the original log and are not forced onto a camera frame.

The index is deterministic for unchanged inputs/evidence/bridge version. No
wall-clock build timestamp, machine-specific absolute input path or random value
is included. Generated summary/index are left ignored and unstaged.

## Validation and failure behavior

The bridge fails with exit code 2 and a clear error before publishing outputs
when validation fails. It validates the exact six file names/hashes recorded for
this run in the authoritative Markdown inventory; unknown runs need their own
verified inventory there. It does not trust mutable generated transfer reports
or bootstrap hashes from the files it is supposed to verify.

Checks include manifest filename mapping, positive-duration finalized status,
annotated-video declaration, last sensor UTC/status agreement; all log schemas
and field types; finite numbers (booleans are not numbers), timezone-aware UTC,
nonnegative ordered elapsed times, ordered UTC, strictly increasing camera
times and contiguous integer camera indices starting at 1. Camera detections,
dimensions/boxes, RPLIDAR point fields/counts, TFmini validity/null/range rules
and MPU vector/temperature types are checked. Unknown fields are rejected in
this v1 recorder schema. No malformed line, duplicate JSON key, NaN or infinity
is silently accepted. Sensor equal-time rows are retained and handled by the
stated tie/window policies.

Input and output path constraints prevent writing into original run/source
directories. Validated results are written to temporary files in the output
directory, then replaced; summary is published last and includes index digest.
Validation failures leave existing outputs intact. A process interruption between
the two replacements can leave a mixed pair; verify the summary's index digest
before consuming it. No cross-file transaction or continuous live-file lock is
claimed. This command expects completed immutable captures.

Focused standard-library tests:

```powershell
python -B -m unittest discover -s bridge -p test_build_session_index.py -v
```

Eight tests cover causal/equal-time boundaries, no future range match, invalid
TFmini propagation, exclusive MPU windows including elapsed zero, empty windows,
deterministic rebuilds, source tampering, path traversal, bad indices/types,
malformed JSON, reversed times, non-finite/duplicate keys, protected output paths
and preservation of existing outputs on validation errors. Test fixtures live
only in isolated ignored temporary output directories and are removed afterward.

## Git boundary

Phase 2A was reviewed and committed locally as
`6ebc6f18bbd6faf0f373422b3a7cdaf81cd15bab` with the verified source/docs/scripts.
The exact 14-file staged allowlist contained no recording, weight, output or
analysis change; Pi source blobs matched their original bytes. A transfer-helper
guard was adjusted to accept descendants of the original scaffold baseline.
No push/remote was created. The bridge, tests and this document are subsequent
local changes for review; original `pi_recorder/`, `analysis/` and capture bytes
remain unchanged.
