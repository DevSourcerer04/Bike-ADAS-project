# Code audit

Static inspection of source commit `f51005ce6a6d9efef3e5ef0f3cd82856797ab44a`,
completed 2026-10-15. The 12 tracked upstream files are preserved byte-for-byte
under `analysis/`; this audit changes no analysis code. See
[SOURCE_PROVENANCE](SOURCE_PROVENANCE.md) for URL, attribution and hashes and
[INTEGRATION_PLAN](INTEGRATION_PLAN.md) for follow-up work.

Citations use repository-relative paths and 1-based line numbers in the copied
snapshot, for example `analysis/run.py:L158-L180`. Comma-separated ranges refer
to the same file. `A:/adas/main.py` citations refer to an external local candidate,
not a copied/tracked analysis file or verified Pi installation. Findings below
are observed source behavior or explicitly identified static consequences;
none are performance, model-quality or hardware test results. No dependency
installation, model download, source-module import, full pipeline execution or
network fetch was performed.

## Principal integration blockers

| Finding | Evidence and implication |
| --- | --- |
| Pi recorder identity and input format | No tracked `main.py`; the external candidate writes AVI/JSONL, while the loader expects images/CSV/binary XYZ. Verify the tested `/home/bikepi/bike_adas` source before implementing adapters (`A:/adas/main.py:L482-L502`; `analysis/device_loader.py:L203-L238,L257-L310`). |
| Timing is inconsistent | Device numbered frames assume 10 Hz, IMU windows can be cumulative, fusion uses 30 Hz, and estimator batches are processed twice (`analysis/device_loader.py:L326-L347`; `analysis/fusion_updated.py:L390-L405`; `analysis/run.py:L187,L237`). |
| Motion and depth are not established metric measurements | Graph uses image-space tracker velocity as metric velocity; depth is unscaled, and neural inference is skipped when any cloud exists (`analysis/scene_graph.py:L104-L151`; `analysis/perception.py:L457-L478`; `analysis/run.py:L203-L209`). |
| Sensor absence may look valid/safe | Missing device IMU becomes an unmarked dummy; empty clouds can retain cached old points; absent scene report defaults to score 100 (`analysis/device_loader.py:L345-L347`; `analysis/run.py:L173-L178`; `analysis/fusion_updated.py:L234-L235`; `analysis/imu_rider_safety.py:L666-L681`). |
| GPS parsing and speed | Valid GPS rows append to an undefined attribute; without GPS the estimator integrates uncorrected acceleration from zero, with no validated absolute-speed fallback (`analysis/device_loader.py:L300-L310`; `analysis/imu_rider_safety.py:L332-L346`). |
| Calibration and 2D geometry | Device dimensions remain KITTI defaults, fusion caches geometry, and road logic requires 3D ground samples unavailable from a horizontal A1 plane (`analysis/fusion_updated.py:L208-L212`; `analysis/imu_rider_safety.py:L490-L503`). |
| Score dynamics differ from the summary | Actual clean recovery is 0.15 points/frame after EMA, several rules/exemptions differ from simplified claims, and missing inputs are not availability-gated (`analysis/safety_engine_updated.py:L227-L264,L343-L379`). |

## Traced files

- [run.py](../analysis/run.py), [device_loader.py](../analysis/device_loader.py),
  [config.py](../analysis/config.py), and [kitti_loader.py](../analysis/kitti_loader.py):
  entry points, schemas, timing, calibration and output contracts.
- [perception.py](../analysis/perception.py) and
  [fusion_updated.py](../analysis/fusion_updated.py): images, tracking, depth and geometry.
- [scene_graph.py](../analysis/scene_graph.py),
  [safety_engine_updated.py](../analysis/safety_engine_updated.py), and
  [imu_rider_safety.py](../analysis/imu_rider_safety.py): motion, rules, rider and road state.
- External `A:/adas/main.py`: candidate recorder and all five capture artifacts,
  audited separately at the end; its source was not copied.

## Entry point, loaders, configuration, and timestamp audit

This section is a static inspection of the preserved source files. No source modules were imported, no inference or self-test was run, and no dependency or weight was installed. Statements labelled **inference** describe consequences of the observed code; they are not runtime test results. `main.py` is absent from the copied tracked analysis project; it must not be treated as an alternative tracked analysis entry point. The separately located external candidate recorder requires its own provenance and audit.

### `run.py`: actual call flow and execution contract

`main()` requires exactly one of `--session/-s FOLDER` and `--kitti/-k PATH`. Device-only options are `--gyro-degs`, `--accel-mg`, and `--lidar-suffix` (default `_rotating`). KITTI supports `--sequence`; common options are `--save-video OUTPUT.mp4`, `--max-frames N`, and `--no-gpu`. There is no input-video/AVI argument, JSONL argument, headless switch, live sensor capture, export-JSON/CSV switch, recorder transfer, or bridge implementation in this entry point (`analysis/run.py:L807-L869`). `--no-gpu` changes only `config.PERFORMANCE['use_gpu']` (`analysis/run.py:L862-L864`). A supplied `--max-frames 0` is treated as the whole dataset because of `args.max_frames or len(loader)`; negative values are not rejected (`analysis/run.py:L650-L658`, `analysis/run.py:L720-L727`).

Device mode constructs `DeviceDataLoader`, pushes four intrinsic values and the 4x4 extrinsic into the shared `config` module, and only then constructs `EgoRiderPipeline` (`analysis/run.py:L83-L91`, `analysis/run.py:L634-L644`). KITTI mode constructs `KittiDataLoader(dataset_type='raw')` and then the same pipeline; the CLI cannot select the Object loader despite that loader class supporting it (`analysis/run.py:L709-L715`, `analysis/kitti_loader.py:L150-L157`).

Pipeline construction creates detector, tracker, depth estimator, ego-motion estimator, fusion, graph manager, and scene evaluator; separately it creates the rider state estimator, road analyser, and rider advisor. The ego-motion object is **constructed but never called by `process_packet()`**, so no optical-flow speed estimate is used in this entry point (`analysis/run.py:L115-L138`, `analysis/run.py:L158-L275`). Both OpenCV windows are created unconditionally, even if optional analysis modules are unavailable, requiring GUI/display capability (`analysis/run.py:L140-L150`). Construction may load/download models through the model constructors and occurs outside the processing loops' `try/finally` blocks (`analysis/run.py:L119-L125`, `analysis/run.py:L644-L654`, `analysis/run.py:L715-L725`; `analysis/perception.py:L433-L446`).

The per-frame sequence is:

1. Read `SensorPacket.image` as RGB, LiDAR points, IMU buffer (falling back to the packet's single IMU), and GPS. Convert RGB to OpenCV BGR (`analysis/run.py:L171-L180`).
2. Integrate IMU and choose rider speed; pass that speed, or 0 on estimator absence/error, to both scene graph and safety evaluator (`analysis/run.py:L182-L191`, `analysis/run.py:L212-L216`).
3. Detect, track, and estimate a dense depth map **only if the LiDAR array is absent or empty**. Project LiDAR, fuse object ranges, update the graph, score the scene, render a separate graph window, and periodically log scene score/risk (`analysis/run.py:L198-L231`). Thus a nonempty sparse/poorly projected 2D scan prevents dense-depth inference even for image objects with no associated range; initialization still loads the depth model (`analysis/run.py:L121`, `analysis/run.py:L203-L209`).
4. **Integrate the same IMU batch a second time**, then analyse LiDAR road context and produce a rider verdict using the scene report (`analysis/run.py:L233-L249`). This is an observed duplicate call, not a proposed design. With one sample, the duplicate has `dt=0` but repeats tilt-filter, wobble-buffer, and history updates. With a multi-sample batch, replay starts with a negative interval clipped to zero, then re-integrates positive intervals between later samples; speed/orientation can advance twice over much of that batch (**inference** from `analysis/imu_rider_safety.py:L295-L307`, `analysis/imu_rider_safety.py:L332-L367`).
5. Draw boxes, dashboard, optional rider telemetry, and an average of the last 30 processing-FPS measurements; return `(BGR vis, scene_report, verdict)` (`analysis/run.py:L251-L275`). `has_real_imu` gates only rider display, not estimator/advisor execution (`analysis/run.py:L178`, `analysis/run.py:L185`, `analysis/run.py:L235`, `analysis/run.py:L259-L265`).

Perception import failures disable the whole scene branch; IMU and loader imports have separate availability flags. Only `ImportError` is handled at those imports; per-frame scene and rider stages catch broad exceptions and print warnings, allowing potentially incomplete outputs to continue. Model-construction, input-loading, window-creation and drawing failures are not all protected by those per-stage catches (`analysis/run.py:L36-L76`, `analysis/run.py:L115-L150`, `analysis/run.py:L182-L275`). An apparently displayed frame therefore does not establish a fully functioning score pipeline.

### `device_loader.py`: accepted file formats and selection

The loader expects a session directory containing the first existing camera subdirectory among `frames`, `images`, `image`, `camera`; first LiDAR subdirectory among `lidar`, `velodyne`, `pointcloud`; root `imu.csv`, optional root `gps.csv`, and optional root `calib.txt` (`analysis/device_loader.py:L149-L178`, `analysis/device_loader.py:L194-L199`). Images must be `.jpg`, `.jpeg`, or `.png`; frames are sorted by an integer formed from digits in the part of the stem before the first underscore, not by EXIF, video PTS, a camera sidecar or a timestamp manifest (`analysis/device_loader.py:L203-L244`). No camera JSONL or video file is read. No images raises `FileNotFoundError`; unreadable images raise `IOError` (`analysis/device_loader.py:L184-L188`, `analysis/device_loader.py:L320-L324`).

For each image the first existing cloud candidate is `<stem><suffix>.bin`, `<stem>.bin`, `<fid:06d><suffix>.bin`, or `<fid:06d>.bin`; this is filename association, with no measured LiDAR acquisition timestamp, nearest-time matching, interpolation, scan deskew, or freshness check (`analysis/device_loader.py:L218-L236`). One cloud is associated per frame, not two simultaneous RPLIDAR and TFmini streams. `--lidar-suffix _point` selects that name pattern, but the plain-name fallbacks remain active. Merely calling a file `_rotating.bin` does not establish its sensor type or convert polar scan data.

Clouds are native `float32` binary arrays interpreted as Nx4 `[x,y,z,intensity]`; if the float count is not divisible by 4 but is divisible by 3, the loader treats it as Nx3 and appends zero intensity. A missing cloud or invalid float count produces an empty `(0,4)` array. **Ambiguity:** an Nx3 file with a total float count divisible by 4 is instead silently interpreted as Nx4. There is no schema metadata, endian marker, axis/unit conversion, polar-to-Cartesian conversion, quality-field mapping or range filter here (`analysis/device_loader.py:L364-L376`). Downstream projection expects metres and a calibrated Cartesian sensor frame, not millimetre RPLIDAR polar ranges or a KITTI-equivalent 3D sensor merely by repacking numbers (`analysis/fusion_updated.py:L243-L260`, `analysis/config.py:L162-L168`).

CSV parsing always discards the first row as a header; header names are never checked. Each remaining nonempty/non-`#` row is converted wholly to floats, and malformed numeric or short rows are silently skipped. Extra textual fields therefore reject the row too. IMU requires seven positional values: `timestamp_ns, ax, ay, az, gx, gy, gz`. It optionally reads `mx,my,mz,temp` as columns 8-11. It divides timestamp by 1e9, keeps acceleration in m/s² and angular rates in rad/s, or applies `9.81/1000` for milli-g and `pi/180` for deg/s when flags are set. Magnetometer and temperature have no scaling in this loader; defaults are zeros and 25 °C (`analysis/device_loader.py:L157-L158`, `analysis/device_loader.py:L257-L285`). The dataclass documents magnetometer µT, raw accelerations including gravity, and body axes +X forward, +Y right, +Z up; actual sensor-to-bike axis rotation, bias correction, tilt compensation or calibration is not done by the loader (`analysis/imu_rider_safety.py:L59-L79`). That documented axis/sign convention must be resolved physically, rather than assumed from the MPU6050 board orientation.

GPS positional fields are `timestamp_ns, latitude, longitude[, altitude, speed_mps, heading_deg, hdop]`; defaults are altitude 0, speed 0, heading 0, HDOP 99. The dataclass describes ground speed m/s and heading 0° North/90° East (`analysis/device_loader.py:L287-L310`, `analysis/imu_rider_safety.py:L82-L91`). **Blocking bug:** initialization creates `self._gps_frames`, but the parser calls `self.gps_frames.append(...)`. A numeric GPS row reaches an undefined attribute and raises `AttributeError`, which is not caught by its `(ValueError, IndexError)` handler. A normal nonempty valid `gps.csv` therefore prevents construction (**static inference**, `analysis/device_loader.py:L172-L175`, `analysis/device_loader.py:L298-L310`).

### Device timestamps, IMU counts, GPS limits, and missing data

* A camera stem containing at least 16 digits is interpreted directly as an integer **nanosecond** timestamp, using all digits in the stem; otherwise its stored timestamp is zero. Microsecond values with 16 digits would also be interpreted as ns, and stems containing additional index digits can be misinterpreted. No unit or epoch detection occurs (`analysis/device_loader.py:L246-L253`).
* For non-timestamp names, an IMU stream permits a synthetic timestamp `first_imu_timestamp + frame_index * 0.1 s`, irrespective of actual camera cadence/dropouts. Without IMU and without timestamp names every packet timestamp remains zero (`analysis/device_loader.py:L326-L333`). CSV timestamps first pass through binary float, so exact integer epoch-nanosecond precision is not retained (**inference**, `analysis/device_loader.py:L270-L272`).
* For genuinely timestamp-named frames, the IMU buffer contains **all** samples satisfying `(previous_image_time, current_image_time]`; the first frame uses a fixed 0.1 s lookback. Its count is variable: zero, one, or many samples according to the real rates; it is not a fixed 40 Hz/one-sample assumption. For synthetic timestamps the previous bound erroneously comes from the unchanged stored zero timestamp. On later frames, positive epoch/relative IMU samples from time zero up to the current frame are repeatedly included, making the buffers cumulative (**inference**, `analysis/device_loader.py:L338-L342`). CSV rows are not sorted/deduplicated, so returned sample order is input row order (`analysis/device_loader.py:L266-L283`, `analysis/device_loader.py:L341-L342`).
* Empty buffers fall back to the nearest IMU sample anywhere in the session, including future/out-of-range samples, without a maximum age. `run.py` then uses that fallback because an empty `imu_buffer` is false (`analysis/device_loader.py:L344-L348`, `analysis/run.py:L173`).
* Missing/empty `imu.csv` prints “IMU features disabled” but creates a gravity-at-rest `IMUFrame` for each packet. `IMUFrame` has no `real` field, and `run.py` defaults missing `real` to `True`; the synthetic sample is therefore processed and may display rider telemetry as real (**static inference**, `analysis/device_loader.py:L259-L261`, `analysis/device_loader.py:L345-L347`, `analysis/imu_rider_safety.py:L69-L79`, `analysis/run.py:L173-L178`). This differs from KITTI's explicitly marked dummy (`analysis/run.py:L748-L759`).
* If the GPS append bug is later repaired, the existing selection code chooses the nearest GPS fix across the **entire** recording, including future fixes and fixes outside the recording's overlap interval, without interpolation, maximum age, or timestamp validity. The rider estimator accepts GPS solely when HDOP < 5, never compares GPS age to IMU/image time, and directly overwrites its integrated speed. A three-column GPS row defaults to HDOP 99, so it would not supply speed (`analysis/device_loader.py:L300-L307`, `analysis/device_loader.py:L350-L353`, `analysis/imu_rider_safety.py:L300-L307`).
* Missing GPS is `None`; speed is simply forward-acceleration integration starting from 0, clipped nonnegative. There is no actual optical-flow, RPLIDAR or TFmini speed fallback; the estimator docstring calls optical-flow fallback a future TODO (`analysis/imu_rider_safety.py:L245-L250`, `analysis/imu_rider_safety.py:L265-L268`, `analysis/imu_rider_safety.py:L300-L307`, `analysis/imu_rider_safety.py:L341-L346`). No GPS does **not** establish that the bike is stationary. Sensor quality/absence must be explicit in future scoring.
* IMU `dt` is `current.timestamp - last.timestamp`, with first sample `dt=0` and every difference clipped to `[0,0.1]` seconds; `_last_ts` is still overwritten when time goes backward. Gaps > 100 ms lose elapsed integration time, repeated samples still update non-`dt` filters, and cumulative/reordered buffers can re-integrate the same data (`analysis/imu_rider_safety.py:L332-L367`).
* Missing LiDAR is an empty cloud: `run.py` attempts monocular depth and still calls projection. Empty projection returns without clearing existing cached projections, so a previous frame's scan can remain available to fusion (**static inference**, `analysis/run.py:L203-L209`, `analysis/fusion_updated.py:L214-L217`, `analysis/fusion_updated.py:L230-L235`). Missing data is not a calibrated range observation.

### Calibration and image geometry

`DeviceCalibration` accepts whitespace-separated numeric `key: values` lines, skipping blanks and full-line comments. Supported flat intrinsics are `fx`, `fy`, `cx`, `cy`; `lidar_to_camera`, `Tr_velo_to_cam`, or `Tr_velo_cam` takes the first 12 values as row-major 3x4 and leaves homogeneous last row `[0,0,0,1]`; `P2` takes 12 values and extracts the four pinhole parameters. It does not parse distortion, resolution, rectification, sensor timing offsets, intrinsics for cropping/rescaling or sensor-to-IMU extrinsics. Malformed floats/insufficient matrices are not caught (`analysis/device_loader.py:L98-L126`). Missing calibration defaults to `fx=fy=600`, `cx=640`, `cy=360`, identity transform, which is an assumption rather than measured calibration (`analysis/device_loader.py:L84-L96`).

Only the four intrinsics and transform are copied to `config`; device image width/height are never updated. `config.CAMERA` retains its KITTI defaults 1242x375, and fusion caches that size and the intrinsics/transform at construction. A 1280x720 device image can therefore be projected against a 1242x375 bounds check even when `cx=640,cy=360` is supplied (**inference**, `analysis/run.py:L83-L91`, `analysis/device_loader.py:L317-L324`, `analysis/config.py:L44-L66`, `analysis/fusion_updated.py:L208-L212`, `analysis/fusion_updated.py:L273-L275`). KITTI updates `config.CAMERA.width/height` only when loading its first image, after pipeline/fusion construction, so a non-default image size similarly does not update the cached `img_size` (`analysis/run.py:L709-L729`, `analysis/kitti_loader.py:L295-L298`).

Fusion uses homogeneous sensor-to-camera transform, camera coordinates with positive Z in front, image coordinates `u=fx*X/Z+cx`, `v=fy*Y/Z+cy`, range filter on camera **Z** of 1-80 m and a camera **Y** height filter of -3 to 2 m. This height/range convention must be reconciled with the bike mounting and 2D scan plane (`analysis/fusion_updated.py:L243-L275`, `analysis/config.py:L162-L168`).

### KITTI loader details that must not be assigned to the Pi sensors

Raw paths are `<root>/<date>/<sequence>/image_02/data/*.png`, matching `velodyne_points/data/<stem>.bin`, with optional `oxts/data/<stem>.txt`. Auto-selection chooses the first sorted `2011_*` date and `_sync` sequence. Image frames without matching LiDAR files are **omitted** at scanning rather than passed to the monocular fallback (`analysis/kitti_loader.py:L159-L192`, `analysis/kitti_loader.py:L211-L218`, `analysis/kitti_loader.py:L240-L270`). KITTI binary clouds are strictly float32 Nx4 `[x,y,z,intensity]`; malformed counts cause reshape errors. Loading filters Euclidean sensor XYZ range to `config.LIDAR.min_range/max_range`, 1-80 m (`analysis/kitti_loader.py:L430-L452`, `analysis/config.py:L162-L168`). The Pi's RPLIDAR A1 is not this volumetric Velodyne input.

KITTI calibration searches sequence `calib_cam_to_cam.txt`, sequence `calib.txt`, then parent `calib_cam_to_cam.txt`. It reads `P2` or `P_rect_02`; absent projection returns identity. `Tr_velo_to_cam` or `Tr_velo_cam` is used only if in that selected file; otherwise the shared default transform is retained. `calib_velo_to_cam.txt` is not loaded, and the exposed `R0_rect` is not applied by `run.py` or fusion (`analysis/kitti_loader.py:L66-L106`, `analysis/kitti_loader.py:L183-L192`, `analysis/kitti_loader.py:L220-L238`, `analysis/fusion_updated.py:L246-L247`).

OXTS parsing requires at least 20 space-separated floats. It maps columns 11-13 to body acceleration m/s² and 17-19 to gyro rad/s, sets `imu.real=True`, and creates GPS from latitude/longitude/altitude columns 0-2, speed **abs(forward velocity column 8)** rather than horizontal `sqrt(vn²+ve²)`, heading `(90 - degrees(yaw column 5)) % 360`, and hardcoded HDOP 1 (`analysis/kitti_loader.py:L362-L402`). OXTS comments call Y “left”, whereas `IMUFrame` documents Y “right”; physical axes/signs are not converted before reuse (`analysis/kitti_loader.py:L376-L381`, `analysis/imu_rider_safety.py:L67-L75`). `run.py` supplies **one** OXTS IMU sample per camera frame rather than the high-rate stream (`analysis/run.py:L731-L747`).

Timestamp lookup reads `oxts/timestamps.txt` anew for each call and indexes by the loader's frame-list index. It uses naive `datetime.strptime(...,'%Y-%m-%d %H:%M:%S.%f').timestamp()`, falls back to `idx/10.0` on any parse/read error, and ignores camera/LiDAR timestamps. A typical 9-digit fractional timestamp like its own documented example exceeds Python `%f`'s microsecond width and falls back; successful naive datetimes also depend on host timezone. Omitting image frames with missing LiDAR shifts list index away from source frame ID, potentially selecting the wrong OXTS timestamp (**static inference**, `analysis/kitti_loader.py:L264-L270`, `analysis/kitti_loader.py:L319`, `analysis/kitti_loader.py:L404-L428`). No OXTS yields wall-clock dummy packets and zero initial integrated speed; the dummy is marked `real=False` to suppress overlay, but still passed through rider processing (`analysis/run.py:L173-L178`, `analysis/run.py:L748-L759`).

### Configuration that is live, partially live, or inert

`config.py` is code, not a runtime YAML/JSON config. The active paths consume detector backbone, detection thresholds/classes, tracker thresholds/ages/hit count, camera parameters, LiDAR range/height filters, class dimensions, fusion validation enable/tolerances, initial safety score, penalty tables, risk class/direction weights, risk levels, GUI dimensions/name, colours, and GPU enable flag (`analysis/perception.py:L141-L185`, `analysis/perception.py:L294-L340`, `analysis/fusion_updated.py:L208-L223`, `analysis/fusion_updated.py:L254-L260`, `analysis/safety_engine_updated.py:L108-L122`, `analysis/safety_engine_updated.py:L322-L328`, `analysis/safety_engine_updated.py:L493`; `analysis/run.py:L140-L150`, `analysis/run.py:L281`, `analysis/run.py:L862-L864`).

Many apparently meaningful settings are inert: all `SCENE_GRAPH`, `SPATIAL_ZONES`, `MOTION`, `TEMPORAL`, `SAFETY_THRESHOLDS`, `EGO_VEHICLE`, `OUTPUT`, and `KITTI` settings have no consumers in copied Python code. Their definitions are at `analysis/config.py:L174-L208`, `analysis/config.py:L252-L281`, `analysis/config.py:L328-L335`, `analysis/config.py:L415-L433`; the original README already acknowledges this at `analysis/README.md:L267-L269`. Consequently changing `OUTPUT.save_logs=True`, `KITTI.use_kitti=False`, GNN/transformer settings or generic safety thresholds does not enable those behaviours.

Partial consumers also matter: `MODEL.detector_backbone` is read, but depth architecture is hardcoded to the HuggingFace Large model rather than `MODEL.depth_model`/`DEPTH.encoder`; `DEPTH.max_depth` feeds the artificial fallback, while `scale_recovery` has no consumer. `FUSION.lidar_weight/depth_weight`, `method`, `temporal_smoothing` and configured Kalman noise are not used; fusion validation uses `enable_validation`, `distance_tolerance` and `dimension_tolerance` (`analysis/config.py:L19-L36`, `analysis/config.py:L134-L160`, `analysis/perception.py:L141-L143`, `analysis/perception.py:L439-L476`, `analysis/fusion_updated.py:L71-L80`, `analysis/fusion_updated.py:L142`, `analysis/fusion_updated.py:L223`). `PERFORMANCE.use_gpu` is read, while FP16, TensorRT, target FPS, batch size, GPU ID and worker count do not implement those execution modes in this entry point. `EGO_MOTION` initializes a model that `run.py` never updates (`analysis/config.py:L401-L409`, `analysis/perception.py:L143`, `analysis/perception.py:L428-L445`, `analysis/run.py:L122`, `analysis/run.py:L158-L275`).

### Outputs and README/code differences requiring integration work

The actual persistent outputs from `run.py` are optional annotated MP4, lowercase-`s` screenshots in the **process current directory** named `screenshot_<frame_count>.png`, plus console messages. The video writer is hardcoded `mp4v` at **10 FPS**, independent of camera timestamps/source FPS or processing FPS; its parent directory is not created. A failed writer returns `None` and is retried on subsequent frames. No structured per-frame score, aligned sensor record, scene graph or final summary file is exported. Cleanup releases the writer and destroys windows; final score statistics are printed only (`analysis/run.py:L94-L102`, `analysis/run.py:L602-L616`, `analysis/run.py:L662-L690`, `analysis/run.py:L772-L800`). `OUTPUT` does not govern these locations/settings (`analysis/config.py:L415-L421`).

The original README's descriptions should be retained as authors' claims, with these qualifications:

| README claim | Static code finding |
| --- | --- |
| Device loader “time-aligns” streams (`analysis/README.md:L106`); numbered images shown as normal layout (`analysis/README.md:L187-L188`). | LiDAR matches names, camera times are synthetic 10 Hz unless embedded in names, synthetic IMU bounds are cumulative, no freshness/interpolation contract (`analysis/device_loader.py:L218-L236`, `analysis/device_loader.py:L326-L353`). |
| Optional GPS CSV supported (`analysis/README.md:L203-L207`). | Undefined `self.gps_frames` breaks valid rows (`analysis/device_loader.py:L300-L310`). |
| Rider overlay shown only with real IMU (`analysis/README.md:L289`). | Missing device IMU still generates an unmarked dummy interpreted as real (`analysis/device_loader.py:L345-L347`, `analysis/run.py:L173-L178`). |
| Ego speed may come from OXTS/IMU/optical flow (`analysis/README.md:L25`). | `run.py` uses rider GPS/IMU speed or 0; optical flow instance is unused (`analysis/run.py:L122`, `analysis/run.py:L182-L216`). |
| Dense depth is scale-recovered against LiDAR and fusion merges sensors (`analysis/README.md:L34-L36`). | Dense depth is not even estimated when any nonempty LiDAR array exists, `scale_recovery` is unused, and model `result['depth']` is returned without an explicit metric conversion (`analysis/run.py:L203-L209`, `analysis/config.py:L140`, `analysis/perception.py:L457-L465`). |
| Score/closing-speed physics treated as a real-time stream (`analysis/README.md:L5`, `analysis/README.md:L37`). | Source packet timestamp is not passed into graph/fusion motion computations; fusion Kalman default is 1/30 s and range derivative multiplies by 30, independent of synthesized 10 Hz frames or real camera intervals (`analysis/run.py:L198-L216`, `analysis/fusion_updated.py:L163-L167`, `analysis/fusion_updated.py:L390-L405`). |
| Loaders mutate calibration before pipeline creation (`analysis/README.md:L285`). | Intrinsics/extrinsics do precede construction, but device dimensions never update and KITTI actual dimensions update after fusion caches them (`analysis/run.py:L634-L644`, `analysis/run.py:L709-L729`, `analysis/kitti_loader.py:L295-L298`, `analysis/fusion_updated.py:L208-L212`). |
| GPU results refer to FP16 (`analysis/README.md:L279`). | This is an unverified evaluation claim; `PERFORMANCE.use_fp16` exists but is not used to set inference precision in current copied code (`analysis/config.py:L401-L409`, `analysis/perception.py:L141-L166`, `analysis/perception.py:L439-L446`). |

These issues are documented without repairing or refactoring the copied source in Phase 1. They define later bridge and targeted-test requirements; a new sensor schema alone will not resolve timestamp, missing-data, geometry and scoring assumptions.

## Perception and metric fusion

### `perception.py`: images, detections, tracks, depth, and optical flow

The detector expects an OpenCV BGR image. `run.py` converts `SensorPacket.image`
from RGB back to BGR before inference (`analysis/run.py:L171-L180,198-209`). A
`Detection` contains pixel `[x1,y1,x2,y2]`, confidence, class ID/name and center;
`TrackedObject` adds pixel motion, distance, confidence, camera-frame position,
relative velocity, and history (`analysis/perception.py:L32-L82`). These data
structures do not carry a measurement timestamp in seconds; track history's
`timestamp` is the object's `age`, not a sensor timestamp
(`analysis/perception.py:L124-L131`).

`Detector()` selects `config.MODEL.detector_backbone`, default `yolov8x`, and
calls `YOLO("yolov8x.pt")`, which can obtain weights at construction. CUDA is
selected from `use_gpu` and whether torch imported, without checking
`torch.cuda.is_available()`. Load/move exceptions are printed. When `self.model`
is absent, inference returns two fixed synthetic detections (Car and Pedestrian),
rather than an unavailable result (`analysis/perception.py:L140-L202`). This is a
material distinction when interpreting a successful-looking GUI; no such
construction or inference was performed for this audit.

Inference uses confidence 0.35, NMS IoU 0.5, at most 100 detections, rejects boxes
below 100 pixels squared, and keeps COCO IDs 0/1/2/3/5/7, mapped to
Pedestrian/Bicycle/Car/Motorcycle/Bus/Truck (`analysis/config.py:L91-L114`;
`analysis/perception.py:L161-L188`). The module heading mentions RT-DETR, but the
implemented constructor only calls `YOLO` (`analysis/perception.py:L134-L154`).

The tracker uses an eight-component Kalman box state
`[cx,cy,w,h,vx,vy,vw,vh]`. Prediction adds velocity once per frame; no elapsed
time enters its transition (`analysis/perception.py:L213-L284`). Association is
greedy maximum IoU, not the full reference ByteTrack implementation. High/low
detection thresholds are 0.6/0.1, association IoU 0.3, new-track threshold 0.7,
confirmation at 3 object hits, and expiry after more than 30 missed frames.
Only confirmed tracks updated on the current frame are returned
(`analysis/config.py:L120-L127`; `analysis/perception.py:L294-L379`). Because detection
already filters below 0.35, the tracker's nominal 0.1 lower band receives no
detections below 0.35 on this path. No class-compatibility gate is present in
IoU association (`analysis/perception.py:L360-L379`).

`TrackedObject.update` computes displacement divided by a default `dt=1/30`,
but `_update_track_object` then replaces that velocity with the box filter's
pixels-per-frame velocity; its saved history was populated before that
replacement and before current fusion. Object age is incremented by
`TrackedObject.predict`, which `ByteTracker.update` does not call; it predicts
`KalmanBoxTracker` instead (`analysis/perception.py:L84-L131,298-300,407-417`).
Consequently the fields called velocity/timestamp mix conventions; they are not
reliable metric speed or capture-time records. Dead Kalman trackers are removed,
but `track_objects` and fusion's per-ID filter dictionary have no corresponding
cleanup in these update paths (`analysis/perception.py:L339-L350`;
`analysis/fusion_updated.py:L386-L410`).

`DepthEstimator` requests the fixed Hugging Face model
`depth-anything/Depth-Anything-V2-Large-hf`. It converts BGR to RGB/PIL, reads
`result["depth"]` into an array, and resizes it to the input image. It neither
uses a metric-depth output nor performs LiDAR scale fitting. The configured
`DEPTH['scale_recovery']=True` is a declaration without an implementation in this
path (`analysis/config.py:L134-L141`; `analysis/perception.py:L433-L467`). **The
numeric values consumed as distance therefore have no established metre scale.**
This conclusion follows directly from the absence of any scale conversion in
the inspected estimator/fusion call path; no model output was sampled here.

Missing torch/model or inference failure yields a fabricated row gradient,
`80 * (1-y/h)` for every pixel in a row, using `DEPTH['max_depth']`, with no
failure/uncertainty marker propagated to fusion
(`analysis/perception.py:L433-L478`). That fallback is a scene heuristic, not a
measurement. Its inline comment about increasing with image y disagrees with
the decreasing formula (`analysis/perception.py:L474-L476`). The estimator also
offers a median/std box helper, but fusion uses its own helper instead
(`analysis/perception.py:L480-L503`; `analysis/fusion_updated.py:L430-L452`).

`EgoMotionEstimator` estimates median Lucas-Kanade background flow in pixels per
frame and a lower-image median flow magnitude called `ego_speed`; there is no
metric conversion or timestamp/dt argument. `compensate_motion` compares flow
with the object's pixel velocity and a 2-pixel static threshold
(`analysis/perception.py:L509-L615`; `analysis/config.py:L341-L354`). `run.py`
constructs the estimator but never calls `update` or `compensate_motion` in
`process_packet`; it gets ego speed from the rider estimator
(`analysis/run.py:L119-L125,182-216`). Optical flow is therefore not a working
GPS/speed fallback in the actual entry point.

### `fusion_updated.py`: geometry and distances

Construction snapshots the camera intrinsic matrix and image width/height and
retains a reference to the current extrinsic array. They must be correct before
pipeline construction. Later intrinsic/size edits or replacing the config's
extrinsic array do not refresh them; in-place edits to the same extrinsic array
can affect the retained reference (`analysis/fusion_updated.py:L208-L223`).
Projection accepts `N x 3` or `N x 4` XYZ with the fourth column discarded.
Intended units are metres, and the supplied LiDAR frame must match the calibrated
4x4 `LIDAR_TO_CAMERA`. It transforms homogeneous XYZ into camera coordinates,
where +X is right, +Y down and +Z forward (as implied by the pinhole projection
and backprojection formulas). It keeps camera Z > 0.1 and 1-80 m, camera Y in
[-3,2] m, then image-bounded `u=fx*X/Z+cx`, `v=fy*Y/Z+cy`
(`analysis/fusion_updated.py:L230-L286,488-500`; `analysis/config.py:L163-L167`).
No distortion correction, rectification rotation, time alignment, motion
compensation, or voxelization is applied in this projection method. The 4x4
extrinsic does rotate and translate the LiDAR origin into the camera frame;
there is no separate bike/body-frame transform. The height filter is actually camera Y, not a LiDAR ground
height (`analysis/fusion_updated.py:L246-L280`).

**Missing scans can reuse old geometry:** `project_lidar_to_image(None/empty)`
returns early without clearing `projected_points`, `projected_depths` or
`valid_mask`. The next `get_lidar_distance` consults that cached state
(`analysis/fusion_updated.py:L234-L235,282-285,288-304`). A missing scan after a
valid scan can therefore contribute stale ranges to a new image. This is a
static control-flow finding, not a runtime experiment.

Per-box LiDAR support is restricted to x in [15%,85%] and y in [30%,85%] of
the box. It requires at least three projected points, sorts camera Z depths,
trims at least one from each end, and uses the remaining **median** (despite a
"trimmed mean" comment). Confidence is `0.9 * min(1, point_count/30)`;
standard deviation is reported (`analysis/fusion_updated.py:L288-L326`). This is
optical-axis depth, not the sensor's Euclidean beam range. A planar scan need
not intersect a box's retained vertical region and cannot supply arbitrary
object height coverage.

The depth-map measurement uses the median of the central half of a box ROI,
confidence 0.6, and its standard deviation. Geometric distance is always added
when box height >=10 pixels: `fy * nominal_class_height / bbox_height`, clamped
to [1,80] m, confidence 0.3 (`analysis/fusion_updated.py:L430-L467`). Nominal
heights are Pedestrian 1.75, Bicycle 1.2, Car 1.52, Motorcycle 1.4, Bus 3.44,
Truck 3.0 m (`analysis/config.py:L99-L106`). Assumed dimensions, truncation,
viewpoint, lean and camera calibration all affect this estimate.

Fusion keeps positive values, computes
`sum(value * confidence) / sum(confidence)`, and returns the maximum component
confidence, not a calibrated joint probability. Standard deviations do not
weight the mean (`analysis/fusion_updated.py:L469-L486`). Under `run.py`, depth
inference only happens if the **entire** scan is missing/empty, not when a
specific object has no LiDAR support (`analysis/run.py:L203-L209`). Thus ordinary
frames with any LiDAR use LiDAR plus geometric distance, or geometric distance
alone for unsupported objects. They do not combine all three modalities as
the README overview suggests (`analysis/README.md:L34-L36`).

The validator's configured distance tolerance is 2 m. Disagreement above that
sets `distance_match=max(0,1-diff/4)` and multiplies confidence by 0.7. Point
density outside its heuristic band would multiply by 0.8 or 0.9; dimension
match below 0.5 would multiply by 0.75. Validity requires dimension match >0.3,
distance match >0.4, and fewer than three warnings
(`analysis/fusion_updated.py:L68-L115`). However `_get_lidar_points_in_bbox`
**always returns an empty `(0,3)` array**, even after finding points. Density
and dimension checks are consequently bypassed in current fusion
(`analysis/fusion_updated.py:L359-L384,412-428`). The unused dimension routine
also labels X lateral, Y depth, Z height, another convention requiring review
before enabling it (`analysis/fusion_updated.py:L132-L149`). Validation adjusts
confidence after the weighted mean and records statistics; even an invalid
result does not reject or recompute the fused distance
(`analysis/fusion_updated.py:L355-L405`).

Each track then uses a distance filter: prediction default `dt=1/30`; distance
innovation smooths velocity as `0.8*v + 0.2*innovation*30`; measurement noise is
`1-fused_confidence` (`analysis/fusion_updated.py:L155-L195,386-399`). Separately,
`relative_velocity=(history[-2].distance-current_distance)*30`, where the
history distance was saved before current fusion. No real sensor timestamps
are used; missing frames and 10 Hz/variable-rate capture invalidate these
derivatives (`analysis/perception.py:L124-L131`;
`analysis/fusion_updated.py:L401-L405`). Backprojection assigns the smoothed
distance as camera Z and calculates X/Y from the box center
(`analysis/fusion_updated.py:L407-L408,488-500`). The resulting `position_3d` is
not a directly measured 3D object center. Fusion does not populate
`velocity_3d`. The graph reads `obj.velocity`, lifts tracker image velocity
`[vx,vy]` into `[vx,0,vy]`, then subtracts metric ego velocity to compute closing
speed/TTC. It neither derives metric motion from these positions nor consumes
fusion's separate `relative_velocity`, mixing pixels/frame with m/s
(`analysis/scene_graph.py:L104-L116,142-151`).

Visualization exposes valid pixel/depth/color arrays; validation statistics
expose rate, counts and recent warnings. These are in-memory results, not a
persistent sensor-quality audit log (`analysis/fusion_updated.py:L502-L538`).

### README claims requiring qualification

| Claim | Observed implementation |
| --- | --- |
| LiDAR scale recovery for dense depth (`analysis/README.md:L34`) | No scale fitting, and depth inference is skipped whenever any LiDAR is present (`analysis/perception.py:L452-L478`; `analysis/run.py:L203-L209`). |
| LiDAR/neural/geometric fusion for each object (`analysis/README.md:L36`) | Geometric cue is always considered; neural cue is global scan-absence only; stale cached scan can survive absence (`analysis/fusion_updated.py:L234-L235,336-353`). |
| Point-density and object-dimension validation (`analysis/README.md:L36`) | Actual point retrieval is an empty-array stub, disabling both (`analysis/fusion_updated.py:L412-L428`). |
| Optical flow as ego-speed source (diagram, `analysis/README.md:L25`) | Pixel-flow estimator is constructed but unused by `run.py`; no metric fallback is wired (`analysis/run.py:L119-L125,182-216`). |
| Tracker low threshold 0.1 (`analysis/README.md:L35`) | Detector floor 0.35 removes the bottom part of that band before association (`analysis/perception.py:L161-L167,302-304`). |
| GPU FP16 performance (`analysis/README.md:L113-L115,279`) | This phase did not benchmark; no explicit FP16 inference setting is passed in the detector/depth calls (`analysis/perception.py:L161-L168,442-446`). |


## Scene graph: coordinate and risk contracts

- `SceneGraphManager.update(tracked_objects, ego_speed_mps=0, ego_heading_rate_dps=0)` creates a new directed graph every call. An ego node sits at `[0,0,0]` and has velocity `[0,0,ego_speed_mps]`; the intended object coordinate convention is camera style, X lateral/right and Z forward. Two-component positions/velocities are reinterpreted as `[x,0,z]`. `ego_heading_rate_dps` is accepted but never used. There is no sensor timestamp or elapsed time argument (`analysis/scene_graph.py:L65-L117`). The IMU body frame and road analyser use different conventions; a bridge must transform each stream for its consumer.
- For each object with distance `d=norm(position)>=0.1`, horizontal bearing is `atan2(X,Z)` degrees. Zones are front [-30,30], front_right (30,90], right (90,150], rear above 150 or below -150, left [-150,-90), front_left [-90,-30). Any zone whose name contains `front` receives front treatment in risk/violation gates (`analysis/scene_graph.py:L127-L153`, `analysis/scene_graph.py:L345-L366`).
- The ego edge computes `closing=-dot(position/d, object.velocity-[0,0,ego_speed])` and considers approach only if `closing>0.3 m/s`; TTC is `d/closing` seconds on approach, otherwise infinity. This requires **metric velocity in the same reference frame**. The current tracker writes image-space Kalman velocity into `obj.velocity`, while fusion writes a separate `obj.relative_velocity` and backprojected `position_3d`; the graph uses the former, not the fused distance derivative. Thus its nominal m/s closing speed/TTC contract is not fulfilled by the current run path (`analysis/scene_graph.py:L104-L153`; `analysis/perception.py:L413-L417`; `analysis/fusion_updated.py:L401-L408`).
- Travel direction uses `closing/max(ego_speed,1)`: front/front_left/front_right objects with ratio >1.6 are `oncoming`; other objects in front or rear are always `same_dir`; side objects are `crossing`. This is a heuristic, not heading estimation, and becomes unreliable with absent/biased speed or image-space object velocity (`analysis/scene_graph.py:L155-L179`).
- For non-encroaching objects, `D=max(0,1-d/15)*q`, `T=max(0,1-min(TTC,5)/4)*q` (infinite TTC is replaced with 5), where `q=0.3` for oncoming and 1 otherwise. Risk is `clip(zone_weight*(0.55*D+0.45*T),0,1)`; zone weights are front=1.3, rear=0.5, side=0.85. Levels use strict greater-than thresholds: critical >0.80, high >0.60, medium >0.35, low >0.15, safe otherwise. Consequently exact boundaries stay in the lower band (`analysis/scene_graph.py:L181-L204`, `analysis/scene_graph.py:L229-L234`). These graph risk levels are separate from score-derived safe/caution/warning/danger/critical.
- Lane geometry is assumed, not detected: half lane width=1.75 m, encroachment threshold=0.20 of full 3.5 m lane width. Class half-widths are Pedestrian/Bicycle .30, Car .815, Motorcycle .40, Bus 1.42, Truck 1.25 m, default .40 (`analysis/scene_graph.py:L28-L44`). Only `oncoming` objects are evaluated. An object whose centre is already inside the ego lane gets zero encroachment; otherwise overlap of its class-based lateral interval with [-1.75,1.75] divided by 3.5 determines encroachment. An encroacher loses its oncoming risk discount and gets risk at least 0.40 (`analysis/scene_graph.py:L206-L227`, `analysis/scene_graph.py:L368-L409`). This static lane-centre approximation has no detected lanes, road curvature or motorcycle lean compensation.
- Ego edges expose distance, TTC, closing speed (`relative_velocity`), zone, approach flag, risk score/level, temporal label, travel direction, encroachment and raw lateral offset. Temporal is exclusively `approaching` or `moving_away`, so no current graph edge can activate the engine's `cutting_in` rule (`analysis/scene_graph.py:L236-L262`).
- Object-to-object edges are one direction for each pair, only within `max_distance` (default 50 m); their approach threshold is >0.5 m/s and TTC uses total relative speed rather than projected closing speed. The 50 m cap does **not** limit ego edges (`analysis/scene_graph.py:L53-L60`, `analysis/scene_graph.py:L264-L329`). `relations` contains ego edges only. Summary approach count instead checks `dot(position,velocity)<0` without subtracting ego velocity, so it can disagree with ego edges; summary density is simply object count /1500 m² (`analysis/scene_graph.py:L411-L467`). `get_closest_objects` includes ego at distance zero, and `get_objects_in_zone('front')` can include ego (`analysis/scene_graph.py:L473-L492`, `analysis/scene_graph.py:L512-L531`).

## Scene safety evaluator: actual rules and score dynamics

`ReactiveSafetyEvaluator.evaluate` consumes only directed edges whose source is `ego`. `SafetyReport.timestamp` is its incremented **frame count**, not packet time. It returns score/delta, violations, threat counts, closest distance, minimum TTC, risk level, up to four recommendations and supplied scene summary; unavailable closest distance/TTC become -1. The score starts at `config.SAFETY['initial_score']` (100). Other score limits/recovery/smoothing values in `SAFETY` are not used (`analysis/safety_engine_updated.py:L106-L129`, `analysis/safety_engine_updated.py:L139-L175`, `analysis/safety_engine_updated.py:L279-L296`; `analysis/config.py:L287-L293`).

For object rules below, define `W=min(2,class_weight*direction_weight)`, with class weights Pedestrian 1.5, Bicycle 1.3, Motorcycle 1.2, Car 1, Truck/Bus 1.1 (default 1); direction front 1.5, side 1, rear .5. `front` includes front_left/right. `safe_dist=clip(2*ego_speed,4,25)` m (`analysis/safety_engine_updated.py:L311-L332`; `analysis/config.py:L231-L244`). Multiple applicable object penalties accumulate.

Before every rule, any object with `abs(lateral_m)>=1.75` and `not is_encroaching`, and classified either oncoming or same_dir, returns no violations. This also exempts critical proximity/TTC and pedestrians, despite comments saying critical proximity always fires. The early-return block's inner `if is_encroaching` can never execute, because the exemption requires its negation (`analysis/safety_engine_updated.py:L343-L379`). There is no general zone-dependent distance horizon in the implementation despite the module's Gate 1 description (`analysis/safety_engine_updated.py:L13-L20`, `analysis/safety_engine_updated.py:L331-L490`).

| Rule | Exact gates after exemption | Severity `s` | Penalty points before frame EMA |
| --- | --- | --- | --- |
| Critical proximity | `0<d<2 m` | `min(1,(2-d)/2)` | `20*s*W` |
| Critical TTC (`LOW_TTC`, not `IMMINENT_COLLISION`) | `0<TTC<1.5 s`, any zone, no distance bound | `min(1,exp(-TTC/.5))` | `20*s*1.5*W` |
| Warning TTC (alternative to critical TTC) | front, `1.5<=TTC<2.5 s`, `0<d<safe_dist` | `min(.6,(2.5-TTC)/2.5)` | `20*s*.35*W` |
| Tailgating | front, `0<d<4 m`, temporal=`approaching`, `0<TTC<2.5 s` | `min(.8,(4-d)/4)` | `5*s*W` |
| High closing speed | `closing>ego_speed+8 m/s`, no distance/TTC bound | `min(1,(closing-ego_speed)/20)` | `10*s*W` |
| Pedestrian | exact class `Pedestrian`, `0<d<6 m`, any zone | `min(1,(6-d)/6)` | `12*s*W` |
| Cut-in | temporal=`cutting_in` (not emitted by current graph) | .7 | `12*W` (severity is not multiplied) |
| Lane encroachment | `is_encroaching` and front | `max(.3,clip((fraction-.2)/.8,0,1))` | `4*s*W` |

Rule references in order: `analysis/safety_engine_updated.py:L381-L434`, `analysis/safety_engine_updated.py:L436-L488`; base values `analysis/config.py:L296-L305`. Critical TTC severity **decreases** exponentially with TTC; at 1.5 s warning/critical branches switch. No branch emits `IMMINENT_COLLISION`, `LANE_DEPARTURE`, or `ERRATIC_BEHAVIOR` even though enums exist (`analysis/safety_engine_updated.py:L35-L47`). `PENALTY_MULTIPLIERS` is copied to an instance property but never applied (`analysis/safety_engine_updated.py:L121-L122`). `critical_collision` base penalty is unused. Lane rule comments say same-direction/oncoming handled elsewhere, but the graph actually flags only oncoming encroachers and these reach the final rule, not the unreachable early-return subbranch (`analysis/scene_graph.py:L210-L216`; `analysis/safety_engine_updated.py:L363-L379`, `analysis/safety_engine_updated.py:L473-L488`).

Threat count includes graph high/critical objects plus medium objects with risk>0.45. Both high and critical increment `critical_count`, so the reported `critical_threats` is not critical-only. If count>=3, an additional multiple-threat violation has severity `min(.8,count*.15)` and penalty `4*(count-2)` (`analysis/safety_engine_updated.py:L165-L187`).

Density counts **all** ego-edge objects (not vehicles only) at `0<d<=max(15,2*ego_speed)` m. If more than 3, `extra=min(count-3,3)`, severity=`extra/3`, speed factor=`clip(ego_speed/14,.5,2)` and penalty=`clip(1.5*extra*speed_factor,0,8)` (`analysis/safety_engine_updated.py:L189-L225`). With density alone, floor=`max(60,100-density_penalty/.20)`. Target pulls down by at most the density penalty toward that floor, or recovers by up to 1.5 toward it from below. With any other violation, target is current minus **all** penalties. Fully clean frames with zero threats recover target by 1.5; threats without violations prevent recovery. Actual score is `.60*old+.40*target` on decline and `.90*old+.10*target` on increase, clipped 0–100. Thus full clean recovery is at most **.15 actual points per frame**, not 1.5 actual points; all these dynamics are frame-rate dependent (`analysis/safety_engine_updated.py:L227-L265`). Density alone does not pull below 60, but cannot repair concurrent genuine violations.

Scene score levels use inclusive ranges in dictionary insertion order: safe [85,100], caution [70,85], warning [50,70], danger [25,50], critical [0,25]. Boundaries 85/70/50/25 select safe/caution/warning/danger respectively; fractional scores between integer labels are possible. Recommendations are suppressed at safe/caution, then rule-specific instructions plus emergency/proximity/high-risk guidance are capped at four (`analysis/config.py:L316-L322`; `analysis/safety_engine_updated.py:L492-L545`). Session summary returns frames, current score, average of the **last 300 scores**, minimum score, max violation risk, cumulative violation count/breakdown, rating based on that rolling average, and average of the **last 30** threat counts. It is not a full-session mean (`analysis/safety_engine_updated.py:L111-L113`, `analysis/safety_engine_updated.py:L547-L567`).

## IMU, speed, rider state and combined verdict

- `IMUFrame` requires timestamps as **seconds** in estimator use, acceleration m/s² including gravity and gyros rad/s. Its declared bike body axes are +X forward, +Y right, +Z up, gyro X roll, Y pitch, Z yaw; mag µT and temperature °C are optional. Although its docstring says seconds/nanoseconds are auto-detected, the dataclass has no conversion; `IMUReader` instead explicitly divides timestamps by its configured `time_unit` (default ns). This axis tuple is also labelled right-handed even though forward/right/up is inconsistent with that label; physical mounting/signs must be checked (`analysis/imu_rider_safety.py:L54-L79`, `analysis/imu_rider_safety.py:L123-L137`, `analysis/imu_rider_safety.py:L156-L170`). `SensorPacket.timestamp_ns` is separate from IMU seconds, and image contract is H×W×3 RGB, LiDAR N×4 x/y/z/intensity (`analysis/imu_rider_safety.py:L94-L102`).
- Standalone `IMUReader` is a positional CSV reader: first row is always discarded as a header, required order `timestamp,ax,ay,az,gx,gy,gz`, optional `mx,my,mz,temp`. It loads all rows, silently drops malformed rows and returns successive frames whose timestamps are <= requested seconds. No JSONL, serial or binary reader is actually implemented despite comments (`analysis/imu_rider_safety.py:L109-L121`, `analysis/imu_rider_safety.py:L145-L185`). `from_numpy` assumes already-normalized seconds and SI units (`analysis/imu_rider_safety.py:L188-L201`).
- Speed starts at zero, integrates **raw accel_x** with `dt=clip(current_seconds-last_seconds,0,.1)`, and clips speed below at zero. There is no accelerometer/gyro bias correction, orientation-aware gravity removal, pitch correction, initial-speed estimate, stationary detection, wheel speed or optical-flow speed fallback. Large time gaps are truncated and reversed timestamps set dt=0 but still overwrite last timestamp (`analysis/imu_rider_safety.py:L247-L248`, `analysis/imu_rider_safety.py:L265-L282`, `analysis/imu_rider_safety.py:L332-L346`). Without GPS a constant-speed recording can report 0 m/s; drift also changes scene TTC, direction, density, following and moving-only road gates.
- GPS overrides speed and stored integrated speed only when `gps is not None and hdop<5`; GPS timestamp age, fix status, heading and position are not validated or used. Empty IMU batches return `_build_state(time.time())` immediately, ignoring GPS and skipping normal flag/wobble recomputation. This return has host wall-clock time rather than sensor time and flag defaults even when cached lean/braking values persist (`analysis/imu_rider_safety.py:L285-L329`, `analysis/imu_rider_safety.py:L380-L424`).
- Acceleration filter uses `.05*old+.95*new` (mostly the latest sample, despite low-pass wording). Roll uses `.98*(old+gyro_x*dt)+.02*atan2(filtered_ay,sqrt(filtered_ax²+filtered_az²))`; pitch uses corresponding gyro_y and `atan2(-filtered_ax,sqrt(filtered_ay²+filtered_az²))`. Gyro X buffer is last 20 samples; wobble is RMS after subtracting its sample mean, zero before five samples. It is not a time-normalized spectral filter (`analysis/imu_rider_safety.py:L348-L377`). Dynamic acceleration can contaminate gravity-based lean.
- **Heading-rate bug:** `_build_state` labels a gyro-Z heading rate but actually converts the latest **gyro_x** roll-rate sample to deg/s. `gyro_z` is never used in estimator integration (`analysis/imu_rider_safety.py:L398-L401`). Turning radius is `speed²/(9.81*tan(abs(roll)))` only for speed>1 and abs(roll)>.05 rad. Lateral g=`max(abs(filtered_ay/9.81),.5*tan(abs(roll)))`, braking g=`max(0,-filtered_ax/9.81)`, longitudinal acceleration is filtered accel_x (`analysis/imu_rider_safety.py:L385-L423`).
- Flags: cornering if |lean|>8°, critical lean >42°, hard brake >.6 g, hard accel >.4*9.81 m/s², wobble RMS>.12 rad/s; too-fast-corner requires cornering and speed>15 m/s. The separate high lean threshold is >32° (`analysis/imu_rider_safety.py:L254-L263`, `analysis/imu_rider_safety.py:L316-L327`). Thresholds are strict; equality does not trigger.

| Rider penalty | Exact activation | Points |
| --- | --- | --- |
| Lean | `abs(lean)>42°`, otherwise `>32°` | 40 or 15 |
| Fast corner | `is_too_fast_for_corner` (>8° lean and >15 m/s) | 20 |
| Hard brake / acceleration | Corresponding estimator flags | 10 / 8 |
| Wobble | Estimator flag | 18 |
| Very high / urban speed | >25 m/s, otherwise >60/3.6 m/s | 25 or 12 |

These sum; the urban speed rule has **no urban/clutter gate** despite its comment. `SAFE_LEAN_DEG=30` is unused (`analysis/imu_rider_safety.py:L618-L642`, `analysis/imu_rider_safety.py:L707-L741`).

Road penalties are obstacle ahead=20 when speed>1 m/s; left/right clearance<1.2 m=12 each when speed>1; slope<-8°=10, else slope>12°=5 without speed gates. `ROAD_PENALTIES['lane_encroachment']=18` exists but is never used (`analysis/imu_rider_safety.py:L630-L637`, `analysis/imu_rider_safety.py:L744-L773`).

Final rider component is `max(0,100-rider_penalties-road_penalties)`. Raw combined=`clip(.55*scene_score+.45*rider_component,0,100)`; absent scene report is silently replaced with scene score 100. An EMA seeded at 100 uses `.5*previous+.5*raw` on decline and `.7*previous+.3*raw` otherwise. Both `RiderVerdict.score` and `combined_score` are this same smoothed combined value. Verdict boundaries are >=85 SAFE, >=70 CAUTION, >=50 WARNING, >=25 DANGER, else CRITICAL (`analysis/imu_rider_safety.py:L614-L616`, `analysis/imu_rider_safety.py:L644-L704`, `analysis/imu_rider_safety.py:L881-L887`). This optimistic default can hide perception failure; missing data needs explicit availability rather than replacement with a perfect score in a future bridge/UI.

Suggestions cap at four. Critical lean, wobble, fast-corner and obstacle messages can be generated at SAFE/CAUTION; the rest require WARNING or worse. Directional obstacle/encroachment/cut-in messages choose the side with greater clearance, not a verified safe manoeuvre or detected source direction. The renderer nevertheless suppresses both suggestion bar and primary alert at SAFE/CAUTION, including those generated critical messages (`analysis/imu_rider_safety.py:L788-L878`, `analysis/imu_rider_safety.py:L965-L991`). `RiderVerdict` exposes state/context, scene+combined scores, alerts, suggestions, penalty totals and flags; `render_rider_overlay` returns a copied BGR annotated image and no persistent telemetry file (`analysis/imu_rider_safety.py:L583-L600`, `analysis/imu_rider_safety.py:L904-L921`, `analysis/imu_rider_safety.py:L993`).

The current `run.py` calls the estimator twice on the same IMU batch (once to supply scene ego speed, then again for the rider verdict). A multi-sample batch replays positive intra-batch dt; even one sample repeats orientation/wobble filter updates. Its “Rider” HUD row reads `verdict.score`, which is already the combined score, so Rider/Safety bars duplicate the combined value (`analysis/run.py:L182-L191`, `analysis/run.py:L233-L240`, `analysis/run.py:L357-L370`; `analysis/imu_rider_safety.py:L332-L339`, `analysis/imu_rider_safety.py:L692-L698`). A genuinely empty packet IMU or an explicitly `real=False` sample suppresses displayed rider overlay; missing device `imu.csv` instead produces an unmarked dummy that may display as real. Estimator/advisor calls still occur; empty IMU means speed defaults/cached state rather than a validated missing-speed policy (`analysis/run.py:L173-L191`, `analysis/run.py:L233-L265`).

## Road-context 3D assumptions and legacy API

`RoadContextAnalyser` expects N×4 points in **Velodyne/sensor axes +X forward, +Y left, +Z up**, metres. It immediately returns default road context unless there are >=50 total points **and >=50 forward ground points** with `2<X<20` and `-2.5<Z<-.3` m (`analysis/imu_rider_safety.py:L447-L455`, `analysis/imu_rider_safety.py:L480-L503`). Defaults are road width 6 m, left/right clearance 3 m, no obstacle, zero slope, without an unknown/unavailable flag (`analysis/imu_rider_safety.py:L431-L444`).

It checks five forward strips for >=5 returns, but only uses existence of strip medians, not the medians to fit its plane. Slope is a least-squares fit of all ground Z versus X; ground Z median sets the obstacle height threshold. Lateral clearance uses returns in `2<X<15`, above median ground+.3, with Y>.4 (left) or Y<-.4 (right). If obstacle returns exist, missing-side clearance is 5 m; otherwise the original 3 m defaults remain. Obstacle corridor is `1<X<10`, |Y|<.6, Z>ground_median+.4; at least eight returns must confirm for three updates. This confirmation counter is only updated inside `if any(obs_mask)`; early returns/no obs do not reset it, so “consecutive” evidence is not enforced across missing/empty updates. Road width is 95th–5th percentile of ground Y, clipped 2–12 m (`analysis/imu_rider_safety.py:L505-L568`).

**RPLIDAR A1 is a 2D scanner, not a KITTI 3D Velodyne.** A level scan with Z=0 will never satisfy the required ground-height band; adding a zero Z/intensity column does not create road-surface, vertical extent or ground-slope evidence. Sensor height/pose calibration cannot recover unobserved vertical structure. Keep planar sectors/clearance/obstacle evidence in a dedicated adapter and mark 3D ground/slope/road-width outputs unavailable until their assumptions are met. The current road analyser does not meaningfully support A1 planar scans or a single TFmini beam as-is; defaults must not be interpreted as measured safe road geometry. Surface roughness and pothole risk are explicitly removed despite old module comments advertising surface quality (`analysis/imu_rider_safety.py:L439-L444`, `analysis/imu_rider_safety.py:L449-L455`, `analysis/imu_rider_safety.py:L490-L503`).

`RealDevicePipeline` remains legacy: it constructs `Detector(config)`, `ByteTracker(config)`, `DepthEstimator(config)`, and `EgoMotionEstimator(config)` against different current signatures. Constructor exceptions are broadly caught and demote to IMU-only mode; per-frame errors are also caught, leave `scene_report=None`, and therefore feed scene score 100 into blending. It additionally calls tracker with `(detections,frame)` and does not pass rider speed to graph/evaluator (`analysis/imu_rider_safety.py:L1025-L1047`, `analysis/imu_rider_safety.py:L1077-L1094`; current signatures `analysis/perception.py:L140`, `analysis/perception.py:L289-L294`, `analysis/perception.py:L426`, `analysis/perception.py:L512`). Use the `run.py` orchestration for future work after its contracts are repaired; no code was changed in this audit.

## README/code differences relevant to these modules

- README describes a per-frame recovery of 1.5 points; 1.5 applies to **target**, followed by .90 old/.10 target recovery, so actual clean-frame recovery is .15 points (`analysis/README.md:L44`; `analysis/safety_engine_updated.py:L255-L264`). README's single `base*severity*W` summary omits critical/warning TTC factors and cut-in/multiple-threat/density special cases (`analysis/README.md:L42-L45`; rule references above).
- README advertises cut-ins and optical-flow ego speed; current graph never emits cutting_in, tracker/fusion velocity is not consistently metric, and IMU estimator explicitly leaves optical-flow speed as TODO (`analysis/README.md:L14`, `analysis/README.md:L25`, `analysis/README.md:L42`; `analysis/scene_graph.py:L245`; `analysis/imu_rider_safety.py:L247-L248`).
- README lists `PENALTY_MULTIPLIERS` as read settings; the object is loaded but not applied, so editing it has no scoring effect. Most `RISK_FIELD` thresholds and all `SAFETY` values except initial score are similarly inactive; actual gates/EMA constants live in the engine (`analysis/README.md:L265-L269`; `analysis/config.py:L217-L229`, `analysis/config.py:L287-L313`; `analysis/safety_engine_updated.py:L81-L100`, `analysis/safety_engine_updated.py:L121-L122`, `analysis/safety_engine_updated.py:L321-L332`).
- README accurately warns that `RealDevicePipeline` is legacy (`analysis/README.md:L286`), but does not document duplicate IMU processing, gyro-X heading-rate bug, Rider HUD combined-score duplication or the missing-data optimistic scoring paths identified above.
- README includes lean-aware scoring/braking modifiers as future work, but rider penalties already include lean, fast corner and braking; the scene evaluator itself still has no lean-aware geometry (`analysis/README.md:L304`; `analysis/imu_rider_safety.py:L711-L728`). All thesis evaluation is stated as qualitative and KITTI-only; current score thresholds are not a validation of safety on the Pi rig (`analysis/README.md:L275-L277`, `analysis/README.md:L287`).

## External `main.py`: candidate recorder audit

### Identity and scope

This section audits the local **candidate reference** `A:/adas/main.py`, read without execution or modification. It is outside the original `motorcycle-safety-score` Git repository and is not among its tracked files. It has **not** been compared with, copied from, or verified identical to the tested recorder at `/home/bikepi/bike_adas`. No candidate recorder source is copied into this repository. All schemas below are established only for this local candidate; confirm them against the tested Pi files and representative recordings before implementing the bridge.

- SHA256 of candidate bytes: `1183D23ADBC0C4E80D2F72E627D48A2668A4672AB91BD1D461D43B9571B3631C`.
- The candidate has 580 lines. It describes itself as a USB camera/RPLIDAR A1/TFmini-S/MPU-6050 bench recorder and explicitly states that the sensors have no spatial calibration (`A:/adas/main.py:L2-L14`).
- It requires external `deploy.prototxt` and `mobilenet_iter_73000.caffemodel` beside the script to start the camera; those files are not provided or downloaded here (`A:/adas/main.py:L373-L384`).

### Entry point and session lifecycle

`main()` parses CLI arguments, enables independent sensor workers, records a shared `time.monotonic()` start, constructs filenames beside the script, writes a run manifest, starts threads, optionally serves HTTP on all interfaces, waits until duration/Ctrl+C/all worker exits, and updates the manifest with final statuses (`A:/adas/main.py:L448-L580`). A worker exception sets only that sensor's error state and prints the exception; other workers can continue (`A:/adas/main.py:L440-L445`). The duration is checked every two seconds rather than enforcing an exact capture boundary (`A:/adas/main.py:L538-L548`).

Run ID is local wall-clock `YYYYmmdd_HHMMSS_microseconds`; manifest timestamps are UTC. Output names are `<run_id>_camera.jsonl`, `_rplidar.jsonl`, `_tfmini.jsonl`, `_mpu6050.jsonl`, optional `_annotated.avi`, and `_run_info.json` (`A:/adas/main.py:L482-L502`). The manifest has `started_utc`, `folder`, `settings` containing all parsed CLI values, `files` mapping enabled sensor name to basename, `video` basename/null, and explanatory `notes`; on graceful finalization it adds `ended_utc` and `final_status` containing each sensor's `status`, `error`, `last_utc` (`A:/adas/main.py:L493-L502`, `L551-L576`). There is no recorder revision/hash, calibration identifier, sample count, video-frame count, per-file hash, hardware serial number, or stored clock-offset model in this manifest.

Every log is UTF-8 JSONL: one compact JSON object per line. A separate writer belongs to each sensor thread. Buffers are flushed when a write happens at least one second after the previous flush and closed on context exit; it is not an independent periodic flush/fsync guarantee (`A:/adas/main.py:L45-L63`). Abrupt interruption may leave truncated final lines or buffered records missing; importer should report these without silently renumbering frames.

### Timestamps and rates

Every sensor record contains `ts_utc` (timezone-aware ISO 8601 string with millisecond precision) and `elapsed_s` (seconds since the common monotonic start, rounded to 3 decimal places). The two values are sampled sequentially and are not device hardware timestamps (`A:/adas/main.py:L37-L42`, `L488-L494`).

- Camera stamp is after `cap.read()` succeeds and before inference. It approximates host delivery, not exposure time (`A:/adas/main.py:L387-L398`).
- RPLIDAR stamp is after a scan has been yielded and filtered; it has no scan-start/end pair or per-beam timestamps (`A:/adas/main.py:L247-L263`). Treat it as host scan receipt/completion time, not an instantaneous 360-degree snapshot.
- TFmini stamp is after a full serial frame has been read and decoded (`A:/adas/main.py:L277-L288`). Serial buffering can add latency; acquisition time is not recorded.
- MPU6050 stamp is after the 14-byte I2C read and before formatting (`A:/adas/main.py:L306-L313`).

Defaults: camera target/AVI nominal rate 5 Hz; MPU6050 target rate 20 Hz; camera width/height requests 640x480; confidence threshold 0.45 (`A:/adas/main.py:L448-L469`). Camera and IMU sleeps account for work duration, so actual rates can be slower and irregular (`A:/adas/main.py:L306-L313`, `L387-L431`). Neither RPLIDAR rotation/sample rate nor TFmini sample frequency is configured or persisted by this code; consume actual timestamps instead of assuming rates (`A:/adas/main.py:L238-L288`).

The camera tries native/default format first; if successful it never applies the requested dimensions. Later alternatives request YUYV, MJPG, or 320x240. It does not request a hardware capture FPS. One successful probe frame is consumed before the logged loop (`A:/adas/main.py:L316-L338`). Actual `width_px` and `height_px` in each camera record are authoritative.

### Exact candidate payload schemas

| Stream | Payload in addition to `ts_utc`, `elapsed_s` | Interpretation and limits |
| --- | --- | --- |
| Camera JSONL | `frame_index` integer starting at 1; `width_px`, `height_px`; `detections` list of objects `{class, confidence, box_xyxy_px:[x1,y1,x2,y2]}` | Pixel bounds are clipped to image extent; confidence rounded to 3 decimals. Default detections are person-only; `--all-objects` enables the candidate's VOC class vocabulary. No track ID, range, segmentation, depth, camera intrinsics, exposure timestamp, or raw-image filename (`A:/adas/main.py:L28-L33`, `L341-L370`, `L385-L399`). |
| RPLIDAR JSONL | `point_count`; `closest_m_360`; `point_fields:["quality","angle_deg","distance_mm"]`; `points:[[q,a,d], ...]` | Quality integer; angle degrees rounded to 2 decimals; range millimetres rounded to 1 decimal. Rejects nonpositive distances/nonfinite angle/range; does not threshold quality. Closest value is minimum distance over all directions divided by 1000 and rounded to 3 decimals (`A:/adas/main.py:L238-L264`). |
| TFmini JSONL | `distance_cm_raw` integer; `strength` integer; `valid` boolean; `distance_m` number/null | Reads nine-byte `0x59 0x59` frames with checksum. Little-endian centimetres and strength; `valid = 10 <= cm <= 1200 and strength >= 100`. Valid metres are `cm/100`, rounded to 3 decimals; checksum-valid invalid/weak records are retained with null metres. Malformed/checksum-invalid frames are discarded, not logged. No beam direction/extrinsics (`A:/adas/main.py:L212-L222`, `L274-L288`). |
| MPU6050 JSONL | `accel_g:[x,y,z]`; `gyro_dps:[x,y,z]`; `chip_temperature_c` | Signed 16-bit raw axes; acceleration divisor 8192, rounded to 4 decimals in g; gyro divisor 65.5, rounded to 3 decimals in degrees/s; temperature `raw/340+36.53`, rounded to 2 decimals. No mounting rotation, bias, gravity removal, orientation or speed (`A:/adas/main.py:L207-L209`, `L225-L235`). |

The MPU code verifies `WHO_AM_I==0x68`, wakes the chip, and writes range settings ±4g and ±500 degrees/s. It reads I2C bus 1/address 0x68 by default; no sample-rate divider or digital filter register is configured here (`A:/adas/main.py:L291-L313`, `L456-L459`). The output remains in the uncalibrated chip axes. The candidate manifest explicitly says there is no orientation calibration (`A:/adas/main.py:L498-L500`).

### Annotated video and browser outputs

Detection draws green rectangles/labels onto the original camera frame in place. The camera loop then draws detected-count, latest LiDAR closest value/status and TFmini value/status. Optional AVI is MJPG at nominal `args.camera_fps` using those already annotated pixels (`A:/adas/main.py:L364-L369`, `L393-L425`). JPEG browser frames are also encoded after annotation at quality 75 (`A:/adas/main.py:L427-L430`). **The candidate does not save raw/unannotated images or raw video.** Removing burned-in annotations cannot restore the original pixels.

Each successful camera iteration logs a 1-based frame record before creating/writing its AVI frame. On a complete healthy run this suggests AVI decoded frame 0 corresponds to JSONL `frame_index=1`, but a late writer failure or truncation can leave unmatched records; verify counts/indices and report mismatches rather than assuming them (`A:/adas/main.py:L385-L425`). AVI stores fixed-rate playback timing, not the per-frame JSONL times; deriving capture time as frame_index/FPS would lose latency and irregular cadence.

Video overlay distances are latest-state snapshots taken after inference. They are neither synchronized to camera exposure nor associated with detections (`A:/adas/main.py:L401-L415`). The recorder's own opening note and manifest warn that `closest_m_360` may be from any direction and is not a person's distance (`A:/adas/main.py:L13-L14`, `L498-L500`).

HTTP exposes `/stream.mjpg`, `/snapshot.jpg`, `/status.json`, and `/lidar.json`. The status response strips the large `points` list by default while `/lidar.json` includes it (`A:/adas/main.py:L84-L105`, `L157-L197`). States have `status`, `age_s`, `last_utc`, `error`, `reading`; stale thresholds are 4 seconds for camera/RPLIDAR and 3 seconds for TFmini/MPU (`A:/adas/main.py:L34`, `L66-L105`). These are live UI summaries, not extra JSONL fields or a historical synchronization record.

### Compatibility with copied analysis

The copied loader consumes image files, binary point arrays and headered CSV, not candidate AVI/JSONL (`analysis/device_loader.py:L4-L26`, `L203-L238`, `L257-L310`, `L364-L376`). `SensorPacket` expects RGB image, timestamp integer ns, XYZ/intensity-style points, IMU in m/s²/rad/s and optional GPS (`analysis/imu_rider_safety.py:L55-L104`). Therefore a bridge is required; renaming files is insufficient.

Do not use the loader's `accel_in_mg` switch on candidate `accel_g`: it scales by 9.81/1000 rather than 9.81 (`analysis/device_loader.py:L157-L158`). Convert g to m/s² in the bridge, convert degrees/s to rad/s once, and keep the legacy loader's conversion flags false for SI CSV.

The loader derives missing frame times from first IMU timestamp plus **0.1 seconds per frame**, although the candidate defaults to 0.2 seconds per frame. It also computes the previous interval from the previous frame's stored timestamp, which remains zero for ordinary index names. Timestamped image names or a later manifest-aware adapter are required to avoid assumed 10Hz/cumulative IMU windows (`analysis/device_loader.py:L247-L253`, `L326-L347`; `A:/adas/main.py:L458-L459`).

**RPLIDAR A1 is 2D polar ranging.** `quality,angle,distance` is not `x,y,z,intensity`, and quality is not automatically calibrated optical intensity. A measured sensor-angle sign/zero plus mounting transform can locate a return in its scan plane; it does not manufacture volumetric 3D ground samples. The road analyser expects Velodyne-style XYZ with +X forward/+Y left/+Z up, at least 50 points in a ground band between -2.5 and -0.3 metres, and returns default geometry before obstacle analysis if that ground patch is absent (`analysis/imu_rider_safety.py:L447-L503`). A horizontal 2D scan with z=0 therefore cannot validate this analyser by merely packing points into an N×4 array.

Also resolve frame conventions explicitly: the IMU documentation calls +X forward/+Y right/+Z up "right-hand," which is inconsistent as stated, while the road analyser uses +Y left (`analysis/imu_rider_safety.py:L67-L75`, `L451`). Determine sensor-to-bike rotations with physical static/rotation tests; do not guess signs from these comments.

No candidate stream supplies GPS, wheel speed or reliable absolute speed. The copied estimator starts speed at zero and integrates raw forward acceleration; GPS can override when HDOP<5, while the documented optical-flow fallback is a TODO (`analysis/imu_rider_safety.py:L241-L248`, `L265-L280`, `L300-L307`, `L331-L346`). This is not a measured speed source. Speed-dependent scoring and road/scene interpretation need explicit availability/uncertainty handling before claiming an integrated safety score. The loader's GPS branch also appends to nonexistent `self.gps_frames` instead of `_gps_frames`; do not invent a dummy GPS CSV (`analysis/device_loader.py:L172-L175`, `L287-L310`).

