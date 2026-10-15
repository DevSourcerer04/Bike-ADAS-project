# Pi integration plan

## Phase boundary and evidence

This phase establishes a separate repository and audits the unchanged copied analysis. `pi_recorder/` and `bridge/` intentionally contain no recorder or conversion implementation yet. The tested recorder is said to live at `/home/bikepi/bike_adas`; its exact source files and representative outputs must be copied and verified in a later phase. The local `A:/adas/main.py` was read only as an unverified candidate reference; it was not copied and must not be described as tested Pi code. Its schema descriptions below are provisional until the actual Pi files and sample logs are inspected. No packages were installed, weights downloaded, full pipeline run, remote created, or push performed. See [CODE_AUDIT](CODE_AUDIT.md) and [SOURCE_PROVENANCE](SOURCE_PROVENANCE.md) for the inspected snapshot and evidence.

## Proposed mapping

| Pi artifact | Planned bridge representation | Analysis entry and required checks |
| --- | --- | --- |
| Annotated MJPG AVI | Decode frames and retain original video plus frame-index/time association outside Git. Mark all extracted images `annotated=true`. Obtain a parallel raw capture for reliable perception. | Legacy device loader accepts JPG/JPEG/PNG, not AVI (`analysis/device_loader.py:L203-L238`). It converts OpenCV BGR reads to packet RGB (`L320-L324`). Candidate AVI is already painted with detector boxes and unrelated latest sensor text (`A:/adas/main.py:L364-L369`, `L401-L425`). Use camera JSONL timing, not AVI nominal playback FPS. |
| Camera JSONL | Frame table with original 1-based index, exact original UTC string and elapsed seconds, normalized timestamp in ns, dimensions, raw-image path if available, and annotation flag; preserve detections as a separate baseline. | `SensorPacket.image` is RGB and `timestamp_ns` is integer ns (`analysis/imu_rider_safety.py:L95-L104`). Current analysis runs its own detector (`analysis/run.py:L200-L209`); recorder detections are not a drop-in tracker/depth input. Candidate default classes are person-only, with VOC labels under `--all-objects` (`A:/adas/main.py:L341-L365`, `L462-L464`). |
| RPLIDAR A1 JSONL | Preserve scan-level polar returns and quality. Convert mm to m, angles to radians, then apply measured angle zero/sign and sensor-to-bike rotation/translation to generate planar XYZ only where needed. Keep scan timing and source identity. | Never treat this as KITTI 3D Velodyne. Existing binary loader expects float32 groups of four (`analysis/device_loader.py:L364-L376`) but identical array shape does not establish compatible geometry. Use a dedicated 2D obstacle/sector module first; volumetric road/ground features remain unavailable. |
| TFmini JSONL | Independent beam measurement with time, raw centimetres, metres/null, validity and strength; calibrated beam origin/direction, age and uncertainty. | No TFmini field exists in current `SensorPacket` (`analysis/imu_rider_safety.py:L95-L104`). Design a later explicit extension/side channel. Do not merge a scalar range with an arbitrary detected object or append it as a made-up 3D cloud. Candidate invalid distance is null and must remain unavailable (`A:/adas/main.py:L212-L222`). |
| MPU6050 JSONL | Ordered IMU samples; SI acceleration and angular velocity, temperature, original timestamps, calibrated mounting axes and bias metadata. | Convert `accel_g × 9.81` to m/s² and `gyro_dps × π/180` to rad/s once; map axes with measured mounting calibration. Headered legacy CSV is `timestamp_ns,ax,ay,az,gx,gy,gz` (`analysis/device_loader.py:L17-L19`, `L257-L285`). Optional magnetic axes are absent and should not be presented as measured. |
| Run manifest | Session identifier, recorder source hash/revision, original file hashes/paths, schema version, enabled sensors, actual dimensions, rate statistics, calibration references, timestamp normalization/latency assumptions, failure/missingness report. | Candidate manifest includes settings/file names/start/end/final status but not calibration/revision/hash/frame counts (`A:/adas/main.py:L488-L502`, `L551-L576`). Preserve original manifest and add a bridge manifest separately. |
| GPS/speed | Explicitly absent until a separately validated measurement source is added. | Keep `gps=None`. Current acceleration-integrated speed is a drifting estimate initialized at zero, not GPS or ground truth (`analysis/imu_rider_safety.py:L265-L280`, `L300-L307`, `L331-L346`). Do not create fake GPS fixes or assume zero speed means stopped. |

## Raw frames are a prerequisite for clean perception

The candidate saves frames only after both detector annotation and overlay text. Its browser JPEGs contain the same annotation (`A:/adas/main.py:L393-L430`). Historical annotated AVI can establish file/schema compatibility and replay alignment, with a visible limitation on perception results. It cannot reconstruct raw pixels. After copying and verifying the tested Pi source, add a separately tested raw-output option that saves each captured frame before drawing; retain annotated review video and a frame table that maps the same captured frame to both outputs. Do not modify the recorder during this phase.

Actual image dimensions must come from each record/captured frame: candidate tries native resolution first and may never apply requested 640x480 (`A:/adas/main.py:L316-L338`, `L395-L397`). Calibrate exactly that camera mode and account for any later crop/resize before applying intrinsic matrices.

## Time alignment design

1. Inspect real Pi files and capture samples first; verify source hashes, field names, units, integer indices, run pairing and whether all sensors share one monotonic start. Do not infer cross-run synchronization from filename similarity.
2. For the candidate schema, preserve `elapsed_s` and `ts_utc` verbatim. Use the shared monotonic elapsed clock for within-run ordering/alignment because UTC can step. Both are rounded to milliseconds; multiplying into ns changes units, not measurement resolution (`A:/adas/main.py:L37-L42`). Anchor any required epoch timestamp once using a documented relation between UTC and elapsed time, detect wall-clock discontinuities, and retain the anchor's uncertainty. Candidate `started_utc` is sampled after the monotonic start, so it is not a perfectly simultaneous epoch anchor (`A:/adas/main.py:L488-L494`).
3. Verify decoded video count against camera `frame_index`, continuity and actual dimensions. Candidate records camera JSONL before AVI write, so crashes may leave a trailing unmatched record (`A:/adas/main.py:L395-L425`). Use index association only after validation; do not silently shift every later frame when one entry is missing.
4. Camera time is host read completion, IMU time is after I2C read, TFmini time after serial decode, and RPLIDAR time after a full scan yield (`A:/adas/main.py:L247-L263`, `L277-L288`, `L306-L313`, `L389-L398`). Measure latency/clock behavior before claiming precise fusion. A scan spans a rotation; absent beam timing, record the interval/uncertainty rather than assuming every point was acquired at its end timestamp. Motion correction requires timing and motion information not currently logged.
5. For each camera time, collect each IMU sample exactly once in `(previous_camera_time, current_camera_time]`; handle the initial interval explicitly. Select range observations with a configured maximum age and documented offline-nearest versus causal policy. Record source time and residual delta for every match; flag or omit stale/absent observations. Select thresholds from measured rates/latencies and test results, not the UI's 3/4-second stale display thresholds (`A:/adas/main.py:L34`, `L84-L105`).
6. Prefer an explicit manifest-aware adapter in the later bridge phase. If exporting a legacy session, use integer ns timestamp image names with at least 16 digits plus matching CSV timebase; ordinary six-digit indices trigger the copied loader's assumed 10Hz clock and a previous-frame zero-timestamp bug (`analysis/device_loader.py:L247-L253`, `L326-L347`). Keep a sequence-to-filename table and detect timestamp collisions; do not invent timestamp precision to resolve them silently. A later loader fix should be reviewed and tested independently.
7. Replay timing must also drive object motion estimates and score smoothing. Passing true `packet.timestamp_ns` alone will not repair components that use nominal FPS or processing wall time; the audit identifies fixed 30 Hz range derivatives/Kalman defaults (`analysis/fusion_updated.py:L163-L189,L390-L405`), image-space velocity used as metric velocity (`analysis/scene_graph.py:L104-L151`), and frame-based score recovery (`analysis/safety_engine_updated.py:L255-L264`). Each needs an explicit time/frame contract before score validation.

## Calibration and the 2D range boundary

The candidate does no sensor fusion or mounting/orientation calibration and explicitly says that the nearest 360-degree return is not a detection's distance (`A:/adas/main.py:L13-L14`, `L498-L500`). Required calibration records are camera intrinsics/distortion at actual resolution, camera-to-bike pose, RPLIDAR plane pose/angle zero/angular sign, TFmini origin and beam direction, and MPU axis rotation/bias/scale/temperature context. Store calibration version, measurement method and residual errors in `configs/`/session metadata; do not use the loader's arbitrary 600px intrinsics/identity transform as measurements (`analysis/device_loader.py:L84-L96`).

For a verified polar convention, compute sensor-plane position `r = distance_mm / 1000`, `theta = verified_sign * radians(angle_deg) + measured_zero`, `p_scan = [r*cos(theta), r*sin(theta), 0]`, then `p_bike = R_scan_to_bike*p_scan + t_scan_to_bike`. This provides a planar return in 3D coordinates, **not** a 3D scanning LiDAR or a measured ground surface. Record RPLIDAR quality separately; a fourth compatibility column may be zero/declared placeholder but must not be described as measured Velodyne intensity. Points need visibility/occlusion checks and calibrated camera projection before even considering object association. A scan plane intersects only some parts of some objects; absence of a return is not free space outside that plane.

Use measured signs and explicit frame definitions: `RoadContextAnalyser` states +X forward/+Y left/+Z up, whereas IMU documentation states +Y right and inconsistently calls the resulting axes right-handed (`analysis/imu_rider_safety.py:L67-L75`, `L451`). Check the implementation's signs against known static gravity, forward acceleration and roll/pitch/yaw tests rather than blindly copying either comment.

Keep 2D sector range/obstacle logic separate from unsupported ground-plane logic. The copied road analyser requires at least 50 ground points below the sensor and returns before computing obstacle/clearance outputs if that condition fails (`analysis/imu_rider_safety.py:L490-L503`). Horizontal z=0 A1 scans will fail that prerequisite. Do not report its default road width/slope/clearance as observed data. Road slope, ground shape, volumetric clearance and surface assessment must remain unavailable until a suitable sensor/validated method exists. TFmini adds one calibrated ray, not a replacement ground point cloud.

## Missing GPS/speed and scoring availability

The candidate has no GPS/speed channel (`A:/adas/main.py:L484-L500`). Keep absence explicit throughout bridge metadata, reports and UI. Never synthesize stationary GPS/speed, use closest range as speed, or assume acceleration integration yields trustworthy absolute speed. The existing estimator integrates forward acceleration with a zero initial speed and no full gravity compensation, and the comment's optical-flow fallback is unimplemented (`analysis/imu_rider_safety.py:L241-L248`, `L331-L346`). It is unsuitable as unqualified ground truth for speed thresholds, turning radius, TTC, or an overall safety claim.

Plan a later availability-aware report: distinguish measured, estimated and unavailable inputs; suppress or clearly qualify speed-dependent rules until validated speed is available, and expose which score components could actually run. Missing geometry should also be unknown, rather than silently safe. Investigate speed measurement options only in a later authorized phase; this phase neither invents hardware nor implements a placeholder.

The existing pipeline calls `RiderStateEstimator.update` for scene speed and again for the rider verdict; each IMU batch must not be integrated twice (`analysis/run.py:L182-L191`, `L233-L240`). Its GPS loader appends to nonexistent `self.gps_frames` rather than `_gps_frames`, so adding a real `gps.csv` later also needs a separate fix (`analysis/device_loader.py:L172-L175`, `L287-L310`). These findings are audit items now; copied code remains unchanged.

## Later implementation sequence and acceptance evidence

1. Copy only the specific tested Pi source files after inspecting `/home/bikepi/bike_adas`, preserve authorship and dependencies, record hashes/revision and which command/environment was proven on hardware. Keep weights/logs/video outside Git.
2. Acquire a short representative recording and its manifest plus raw frames if available. Validate all schema versions, clock behavior, sample/frame counts, corruption handling, disabled/error sensors, actual rates and units before creating converters.
3. Implement a small bridge independently of model loading, with a versioned normalized session manifest, deterministic conversion, source hashes and matching/availability report. Preserve original recording files read-only under ignored `data/` paths; generate derived sessions under ignored `outputs/` or documented ignored data paths.
4. Use focused lightweight fixtures for index offsets, irregular/dropped frames, timestamp jumps/duplicate rounded times, scan age, invalid TFmini/null ranges, missing sensors/GPS, g-to-SI and degrees-to-radians conversions, calibration transforms and annotation flags. Verify these without installing models or running the full pipeline.
5. Review and separately fix the audited loader/timing/calibration/pipeline-interface defects in the new repository. Add direct tests for the observed failure modes rather than broad refactoring. Introduce explicit 2D range logic and availability handling; leave unsupported 3D road outputs unavailable.
6. Only after data/bridge validation, install agreed dependencies/weights and perform bounded offline replay plus static bench checks, comparing alignment and calibrated distances/axes to known references. Validate scores against labelled scenarios before interpreting them as safety evidence. No pipeline execution, model download, remote or push happens in Phase 1.


## Analysis readiness before sensor fusion

Bridge conversion alone cannot repair the copied analysis. Resolve true image
size before fusion construction, use measured intrinsics with distortion/crop
handling, and consistently transform scan points, IMU axes and camera positions
for their different consumers (`analysis/run.py:L83-L91`;
`analysis/fusion_updated.py:L208-L212,L246-L280`). Clear cached projections on
missing scans and make sensor validity explicit. The current point-retrieval
stub prevents dimensional/density validation, and neural values are consumed
without metric scale fitting (`analysis/fusion_updated.py:L412-L428`;
`analysis/perception.py:L457-L478`). Sparse planar LiDAR must not globally
disable visual depth fallback for unsupported objects.

Before any score interpretation, define whether object velocities are absolute
or ego-relative, in which frame, in m/s, and how timestamped positions support
them. Current graph closing speed combines image velocity with metric ego speed
(`analysis/scene_graph.py:L104-L151`). Define unknown speed and geometry paths,
prevent synthetic IMU/absent scene defaults from appearing as measured safety,
and verify scene, rider-only and combined scores separately. Plan separate
structured outputs for scores, matched timestamps/residuals and availability;
the present entry point saves annotated video/screenshots and prints summaries,
not a machine-readable per-frame result (`analysis/run.py:L94-L102,L602-L616,L662-L690`).
All of these remain documented follow-up changes; Phase 1 preserves source bytes.
